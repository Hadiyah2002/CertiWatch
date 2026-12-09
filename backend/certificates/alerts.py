"""
Shared alert-lifecycle helpers used by the API, the reminder command, the
monthly summary, reports and exports. "Today" is always the date in
settings.TIME_ZONE (Asia/Riyadh) via timezone.localdate(), unless a caller
(tests, check_reminders --date) passes it in.

Day counting: raw = expiry_date - today. Today is not counted, the expiry
date is. raw <= 0 is Expired, raw <= alert_days_before is Expiring Soon.

Fixed alert calendar (never shifts, whatever day a run happens):
  Expiring Soon phase: starts S = expiry_date - alert_days_before (only if
      alert_days_before > 0); alert days S, S+7, S+14, ... before expiry_date.
  Expired phase: starts E = expiry_date; alert days E, E+7, E+14, ... until
      renewed.
  Lifetime certificates (no expiry_date) never alert.
"""
import logging
from datetime import timedelta

from django.core.cache import cache
from django.utils import timezone

from .models import Certificate

logger = logging.getLogger('certiwatch.alerts')

STATUS_REFRESH_CACHE_KEY = 'certiwatch:statuses_refreshed_on'
ALERT_INTERVAL_DAYS = 7
LIFETIME_LABEL = 'No Expiry (Lifetime)'


# ---------------------------------------------------------------------------
# Dates as people see them: always dd/mm/yyyy
# ---------------------------------------------------------------------------

def format_dmy(value, lifetime_text='Lifetime'):
    """date -> 'dd/mm/yyyy'; None (lifetime expiry) -> 'Lifetime'."""
    if value is None:
        return lifetime_text
    return value.strftime('%d/%m/%Y')


def format_long(value):
    """date -> '02 July 2031' (unambiguous, used by the import dry run)."""
    return value.strftime('%d %B %Y')


# ---------------------------------------------------------------------------
# Wording: ONE function for every screen, email, report and export
# ---------------------------------------------------------------------------

def label_for(expiry_date, alert_days_before, today=None):
    if expiry_date is None:
        return LIFETIME_LABEL
    today = today or timezone.localdate()
    raw = (expiry_date - today).days
    if raw == 1:
        return 'Expires Tomorrow'
    if raw == 0:
        return 'Expired Today'
    if raw == -1:
        return 'Expired 1 Day Ago'
    if raw <= -2:
        return f'Expired {abs(raw)} Days Ago'
    if raw <= alert_days_before:
        return f'Expiring Soon in {raw} Days'
    return f'Expires in {raw} Days'


def status_label(certificate, today=None):
    """e.g. "Expires in 6 Days", "Expiring Soon in 5 Days", "Expires
    Tomorrow", "Expired Today", "Expired 7 Days Ago", "No Expiry (Lifetime)"."""
    return label_for(certificate.expiry_date, certificate.alert_days_before, today)


# ---------------------------------------------------------------------------
# Fixed alert calendar
# ---------------------------------------------------------------------------

def phase_start(certificate, today=None):
    """First alert day of the phase the certificate is in today, or None
    when it isn't alerting (Active outside its window, or lifetime)."""
    if certificate.expiry_date is None:
        return None
    today = today or timezone.localdate()
    raw = (certificate.expiry_date - today).days
    if raw <= 0:
        return certificate.expiry_date
    if certificate.alert_days_before > 0 and raw <= certificate.alert_days_before:
        return certificate.expiry_date - timedelta(days=certificate.alert_days_before)
    return None


def latest_alert_day(certificate, today=None):
    """D = the latest scheduled alert day <= today in the current phase."""
    today = today or timezone.localdate()
    start = phase_start(certificate, today)
    if start is None:
        return None
    steps = (today - start).days // ALERT_INTERVAL_DAYS
    return start + timedelta(days=steps * ALERT_INTERVAL_DAYS)


def alert_starts(certificate):
    """The day the first alert is scheduled ("Alert Starts")."""
    if certificate.expiry_date is None:
        return None
    return certificate.expiry_date - timedelta(days=certificate.alert_days_before)


def channel_is_due(log, certificate, today=None):
    """Due if never sent this cycle, the status changed since the last send,
    or the last send was before the latest scheduled alert day D. A missed
    day (PC off) is therefore sent once on the next run, and the calendar
    never shifts. Dates are compared in Asia/Riyadh."""
    today = today or timezone.localdate()
    due_day = latest_alert_day(certificate, today)
    if due_day is None:
        return False
    if log is None:
        return True
    if log.alerted_status != certificate.live_status(today):
        return True
    return timezone.localtime(log.last_sent_at).date() < due_day


def next_alert_date(certificate, today=None, logs=None):
    """The next day a reminder will go out (today if one is due now), or None
    for lifetime certificates and Active certificates outside their window."""
    today = today or timezone.localdate()
    due_day = latest_alert_day(certificate, today)
    if due_day is None:
        return None
    if logs is None:
        logs = list(certificate.reminder_logs.all())
    email_log = next((log for log in logs if log.channel == 'email'), None)
    if channel_is_due(email_log, certificate, today):
        return today
    following = due_day + timedelta(days=ALERT_INTERVAL_DAYS)
    expiry = certificate.expiry_date
    if today < expiry and following >= expiry:
        return expiry  # the Expired phase starts on the expiry date
    return following


# ---------------------------------------------------------------------------
# Status refresh and alert-cycle reset
# ---------------------------------------------------------------------------

def ensure_statuses_fresh(today=None):
    """Run Certificate.refresh_statuses() at most once per calendar day
    (Asia/Riyadh). Views that filter on the STORED status (dashboard,
    reports, notification counts, search) call this first, so a status
    that changed overnight is correct even before check_reminders runs.
    Returns the number of rows changed, or None if already refreshed today."""
    today = today or timezone.localdate()
    marker = today.isoformat()
    # The cache is only a "done today" marker. On Windows the file cache can
    # raise PermissionError when parallel requests (e.g. the dashboard's first
    # load of the day) touch the same file at once; that must never fail the
    # request. Refreshing twice is harmless.
    try:
        if cache.get(STATUS_REFRESH_CACHE_KEY) == marker:
            return None
    except OSError:
        pass
    changed = Certificate.refresh_statuses(today)
    try:
        cache.set(STATUS_REFRESH_CACHE_KEY, marker, timeout=2 * 24 * 60 * 60)
    except OSError as exc:
        logger.warning('Could not save the status-refresh marker (will retry): %s', exc)
    return changed


def reset_alert_cycle(certificate, today=None):
    """Call after a renewal, or after an edit that changed expiry_date or
    alert_days_before. Recalculates the status, then:

    - Active (incl. lifetime): alerts stop, the certificate's Notification
      and ReminderLog rows are deleted. It starts fresh when it re-enters
      its window.
    - Still Expiring Soon / Expired: ReminderLog rows are deleted but its
      single Notification stays, so the next check_reminders run sends a
      brand-new first email + in-app alert (marking it unread).
    """
    new_status = certificate.live_status(today)
    if certificate.status != new_status:
        Certificate.objects.filter(pk=certificate.pk).update(status=new_status)
        certificate.status = new_status

    certificate.reminder_logs.all().delete()
    if new_status == Certificate.STATUS_ACTIVE:
        certificate.notifications.all().delete()
    return new_status
