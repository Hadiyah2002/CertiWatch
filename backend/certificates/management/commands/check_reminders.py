import logging
from datetime import datetime

from django.core.management.base import BaseCommand, CommandError
from django.db import connection as db_connection
from django.utils import timezone
from django.utils.dateparse import parse_date
from django.utils.html import escape

from certificates.alerts import alert_starts, channel_is_due, format_dmy, status_label
from certificates.documents import read_attachment
from certificates.emails import SEND_ERRORS, make_message_id, send_to_each  # noqa: F401 (send_test_email imports these)
from certificates.models import Certificate, EmailRecipient, Notification, ReminderLog
from certificates.monthly_summary import send_monthly_summary
from certificates.status_files import REMINDERS_LAST_RUN, write_status

logger = logging.getLogger('certiwatch.reminders')

# Arbitrary constant key for pg_try_advisory_lock, so two overlapping runs
# (e.g. a slow run plus the next scheduled one) never double-send.
ADVISORY_LOCK_KEY = 74230115
ALERTING_STATUSES = (Certificate.STATUS_EXPIRING_SOON, Certificate.STATUS_EXPIRED)

ATTACHED_NOTE = (
    'The certificate document is attached to this email. '
    'To renew or update it, open CertiWatch on the CertiWatch computer.'
)
NO_DOCUMENT_NOTE = 'No document is uploaded for this certificate.'

AMBER = '#d97706'
RED = '#dc2626'


def alert_rows(certificate):
    """The details table of an alert email (label, value). Dates dd/mm/yyyy."""
    return [
        ('Certificate', certificate.name),
        ('Reference Number', certificate.reference_number),
        ('Category', certificate.category.name),
        ('Branch', certificate.branch.name),
        ('Issue Date', format_dmy(certificate.issue_date)),
        ('Expiry Date', format_dmy(certificate.expiry_date)),
        ('Alert Starts', format_dmy(alert_starts(certificate))),
    ]


def build_reminder_message(certificate, today=None, has_attachment=False):
    """Plain-text version of the alert email (same content as the HTML)."""
    lines = [status_label(certificate, today), '']
    lines += [f'{label}: {value}' for label, value in alert_rows(certificate)]
    lines += ['', ATTACHED_NOTE if has_attachment else NO_DOCUMENT_NOTE]
    return '\n'.join(lines)


def _build_alert_html(certificate, today=None, has_attachment=False):
    """Simple HTML: the status as a big headline (amber = Expiring Soon,
    red = Expired), then the details table. Inline styles only, no images,
    no links (localhost links don't work on other devices)."""
    label = status_label(certificate, today)
    color = RED if certificate.days_until_expiry(today) <= 0 else AMBER
    rows_html = ''.join(
        '<tr>'
        f'<td style="padding:6px 16px 6px 0;color:#6b7280;white-space:nowrap;vertical-align:top;">{escape(name)}</td>'
        f'<td style="padding:6px 0;color:#111827;">{escape(value)}</td>'
        '</tr>'
        for name, value in alert_rows(certificate)
    )
    note = ATTACHED_NOTE if has_attachment else NO_DOCUMENT_NOTE
    return (
        '<!DOCTYPE html><html><body style="margin:0;padding:24px;background:#f9fafb;'
        'font-family:Arial,Helvetica,sans-serif;font-size:14px;line-height:1.5;color:#111827;">'
        '<div style="max-width:560px;margin:0 auto;background:#ffffff;border:1px solid #e5e7eb;'
        'border-radius:8px;padding:24px;">'
        '<p style="margin:0 0 4px;font-size:12px;letter-spacing:0.05em;text-transform:uppercase;'
        'color:#0b4d3b;font-weight:bold;">CertiWatch Alert</p>'
        f'<h1 style="margin:0 0 6px;font-size:22px;line-height:1.3;font-weight:bold;color:{color};">{escape(label)}</h1>'
        f'<p style="margin:0 0 16px;font-size:16px;color:#111827;">{escape(certificate.name)}</p>'
        f'<table style="border-collapse:collapse;margin:0 0 16px;">{rows_html}</table>'
        f'<p style="margin:0;color:#374151;">{escape(note)}</p>'
        '</div></body></html>'
    )


def send_alert_email(certificate, recipients, today=None, attachment=None):
    """Send one certificate's alert to every recipient (separate messages,
    one SMTP connection). `attachment` is (filename, bytes, mimetype) read
    once per certificate per run, or None. Returns [(email, error), ...]."""
    subject = f'CertiWatch Alert: {certificate.name} - {status_label(certificate, today)}'
    has_attachment = attachment is not None
    return send_to_each(
        recipients,
        subject,
        build_reminder_message(certificate, today, has_attachment),
        _build_alert_html(certificate, today, has_attachment),
        attachment=attachment,
    )


class Command(BaseCommand):
    help = (
        "Daily reminder run. First refreshes every certificate's stored status, then "
        "for each Expiring Soon / Expired certificate sends an email + website alert on a "
        "fixed 7-day calendar: Expiring Soon alerts start alert_days_before days before "
        "expiry, Expired alerts start on the expiry date, both repeat every 7 days. A day "
        "missed while the PC was off is sent once on the next run. Safe to run several "
        "times a day. Then sends the monthly summary if this month's hasn't gone out. "
        "Use --date YYYY-MM-DD to simulate a different day."
    )

    def add_arguments(self, parser):
        parser.add_argument('--date', help='Run as if today were this date (YYYY-MM-DD). For testing.')
        parser.add_argument(
            '--no-monthly-summary', action='store_true',
            help='Skip the monthly summary check for this run.',
        )

    def handle(self, *args, **options):
        today = None
        if options.get('date'):
            today = parse_date(options['date'])
            if today is None:
                raise CommandError('--date must be in YYYY-MM-DD format.')

        if not self._acquire_lock():
            self.stdout.write(self.style.WARNING(
                'Another check_reminders run is already in progress - exiting without doing anything.'
            ))
            return
        try:
            self._run(today)
            if not options.get('no_monthly_summary'):
                result = send_monthly_summary(today=today)
                if result['sent']:
                    self.stdout.write(self.style.SUCCESS(f"Monthly summary sent ({result['month']})."))
                elif result['reason'] != 'already sent':
                    self.stdout.write(self.style.WARNING(f"Monthly summary not sent: {result['reason']}."))
        finally:
            self._release_lock()

    def _acquire_lock(self):
        if db_connection.vendor != 'postgresql':
            return True
        with db_connection.cursor() as cursor:
            cursor.execute('SELECT pg_try_advisory_lock(%s)', [ADVISORY_LOCK_KEY])
            return cursor.fetchone()[0]

    def _release_lock(self):
        if db_connection.vendor != 'postgresql':
            return
        with db_connection.cursor() as cursor:
            cursor.execute('SELECT pg_advisory_unlock(%s)', [ADVISORY_LOCK_KEY])

    def _run(self, today):
        real_today = timezone.localdate()
        today = today or real_today
        # Time recorded for this run's sends. With --date, keep the current
        # time of day but on the simulated date.
        if today == real_today:
            sent_at = timezone.now()
        else:
            sent_at = timezone.make_aware(datetime.combine(today, timezone.localtime().time().replace(tzinfo=None)))

        # Status first, so a status change and its first alert happen in
        # the same run.
        changed = Certificate.refresh_statuses(today)
        self.stdout.write(f'Run date {format_dmy(today)}: {changed} certificate status(es) updated.')

        recipients = list(EmailRecipient.objects.filter(is_active=True).values_list('email', flat=True))
        channels = [ReminderLog.CHANNEL_EMAIL, ReminderLog.CHANNEL_WEBSITE]
        alerting = sent = skipped = failed = 0

        certificates = (
            Certificate.objects.select_related('category', 'branch')
            .prefetch_related('reminder_logs')
            .filter(status__in=ALERTING_STATUSES, expiry_date__isnull=False)
            .order_by('expiry_date', 'name')
        )
        for certificate in certificates:
            alerting += 1
            logs = {log.channel: log for log in certificate.reminder_logs.all()}

            for channel in channels:
                if not channel_is_due(logs.get(channel), certificate, today):
                    skipped += 1
                    continue

                if channel == ReminderLog.CHANNEL_WEBSITE:
                    self._send_website(certificate, today, sent_at)
                elif channel == ReminderLog.CHANNEL_EMAIL:
                    if not self._send_email(certificate, recipients, today):
                        # Nobody received it, so leave ReminderLog alone and
                        # the next run retries instead of marking it as sent.
                        failed += 1
                        continue

                ReminderLog.objects.update_or_create(
                    certificate=certificate,
                    channel=channel,
                    defaults={'last_sent_at': sent_at, 'alerted_status': certificate.status},
                )
                sent += 1

        summary = (
            f'Done. {alerting} certificate(s) Expiring Soon or Expired, '
            f'{sent} reminder(s) sent, {skipped} not due yet, '
            f'{failed} email reminder(s) not delivered to anyone (will retry next run).'
        )
        self.stdout.write(self.style.SUCCESS(summary))
        logger.info('check_reminders %s: %s', today.isoformat(), summary)

        write_status(REMINDERS_LAST_RUN, {
            'run_at': timezone.now().isoformat(),
            'run_date': today.isoformat(),
            'certificates_alerting': alerting,
            'sent': sent,
            'failed': failed,
            'recipients': len(recipients),
        })

    def _send_website(self, certificate, today, sent_at):
        """One Notification per certificate: bring it back to the top of
        the panel as unread. The UI wording is computed live by the API
        (status_text); `message` is only a snapshot."""
        text = status_label(certificate, today)
        Notification.objects.update_or_create(
            certificate=certificate,
            defaults={
                'message': f'{certificate.name} - {text}'[:255],
                'created_at': sent_at,
                'is_read': False,
            },
        )
        self.stdout.write(self.style.SUCCESS(f'[website] Notification updated for "{certificate.name}" ({text}).'))

    def _send_email(self, certificate, recipients, today):
        """Returns True if at least one recipient was sent the email."""
        if not recipients:
            self.stdout.write(self.style.WARNING(
                f'[email] No active email recipients configured - nothing to send for "{certificate.name}".'
            ))
            return False

        # Read the document once for this certificate, not once per recipient.
        attachment = read_attachment(certificate)
        if attachment is None:
            self.stdout.write(self.style.WARNING(
                f'[email] "{certificate.name}": no document file to attach - sending without it.'
            ))

        any_sent = False
        for email, error in send_alert_email(certificate, recipients, today, attachment):
            if error is None:
                any_sent = True
                self.stdout.write(self.style.SUCCESS(f'[email] Sent to {email} for "{certificate.name}".'))
            else:
                self.stdout.write(self.style.ERROR(
                    f'[email] FAILED for {email} ("{certificate.name}"): {type(error).__name__}: {error}'
                ))
                logger.warning(
                    'Failed to send reminder email to %s for certificate %s: %s: %s',
                    email, certificate.id, type(error).__name__, error,
                )
        return any_sent
