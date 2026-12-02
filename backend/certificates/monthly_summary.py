"""
Monthly summary email: sent on the first reminders run on or after the 1st
of each month (and on demand with `manage.py send_monthly_summary --force`).
It proves to the recipients that alerts are still working, even in months
with nothing expiring. The month already covered is kept in
DATA_DIR/status/monthly_summary.json (no database).
"""
import logging
from datetime import timedelta

from django.db.models import F
from django.utils import timezone
from django.utils.html import escape

from .alerts import format_dmy, status_label
from .emails import send_to_each
from .models import Certificate, EmailRecipient
from .status_files import MONTHLY_SUMMARY, read_status, write_status

logger = logging.getLogger('certiwatch.reminders')

UPCOMING_DAYS = 90
CLOSING_LINE = 'This monthly email confirms that CertiWatch alerts are working.'


def _table_html(headers, rows):
    if not rows:
        return '<p style="margin:0 0 16px;color:#6b7280;">None.</p>'
    head = ''.join(
        f'<th style="text-align:left;padding:6px 10px;background:#0b4d3b;color:#ffffff;">{escape(h)}</th>'
        for h in headers
    )
    body = ''.join(
        '<tr>' + ''.join(
            f'<td style="padding:6px 10px;border-bottom:1px solid #e5e7eb;">{escape(str(v))}</td>' for v in row
        ) + '</tr>'
        for row in rows
    )
    return f'<table style="border-collapse:collapse;margin:0 0 16px;font-size:13px;"><tr>{head}</tr>{body}</table>'


def _table_text(rows):
    if not rows:
        return ['  None.']
    return ['  - ' + ' | '.join(str(v) for v in row) for row in rows]


def build_summary(today=None):
    """(subject, text_body, html_body) for the month of `today`."""
    today = today or timezone.localdate()
    month_name = today.strftime('%B %Y')
    certificates = list(
        Certificate.objects.select_related('branch').order_by(F('expiry_date').asc(nulls_last=True), 'name')
    )

    counts = {key: 0 for key, _ in Certificate.STATUS_CHOICES}
    for cert in certificates:
        counts[cert.live_status(today)] += 1
    lifetime = sum(1 for cert in certificates if cert.is_lifetime)

    upcoming = [
        [c.name, c.branch.name, format_dmy(c.expiry_date), status_label(c, today)]
        for c in certificates
        if c.expiry_date and 0 < (c.expiry_date - today).days <= UPCOMING_DAYS
    ]
    expired = [
        [c.name, c.branch.name, format_dmy(c.expiry_date), status_label(c, today)]
        for c in certificates
        if c.expiry_date and (c.expiry_date - today).days <= 0
    ]
    headers = ['Certificate', 'Branch', 'Expiry Date', 'Status']
    count_lines = [
        ('Total certificates', len(certificates)),
        ('Active', f"{counts[Certificate.STATUS_ACTIVE]} (of which {lifetime} lifetime)"),
        ('Expiring Soon', counts[Certificate.STATUS_EXPIRING_SOON]),
        ('Expired', counts[Certificate.STATUS_EXPIRED]),
    ]

    subject = f'CertiWatch Monthly Summary - {month_name}'

    text = [subject, f'Date: {format_dmy(today)}', '']
    text += [f'{label}: {value}' for label, value in count_lines]
    text += ['', f'Expiring in the next {UPCOMING_DAYS} days:'] + _table_text(upcoming)
    text += ['', 'Expired and not yet renewed:'] + _table_text(expired)
    text += ['', CLOSING_LINE]

    counts_html = ''.join(
        f'<tr><td style="padding:4px 16px 4px 0;color:#6b7280;">{escape(label)}</td>'
        f'<td style="padding:4px 0;font-weight:bold;">{escape(str(value))}</td></tr>'
        for label, value in count_lines
    )
    html = (
        '<!DOCTYPE html><html><body style="margin:0;padding:24px;background:#f9fafb;'
        'font-family:Arial,Helvetica,sans-serif;font-size:14px;line-height:1.5;color:#111827;">'
        '<div style="max-width:680px;margin:0 auto;background:#ffffff;border:1px solid #e5e7eb;'
        'border-radius:8px;padding:24px;">'
        f'<h1 style="margin:0 0 4px;font-size:22px;color:#0b4d3b;">{escape(subject)}</h1>'
        f'<p style="margin:0 0 16px;color:#6b7280;">Date: {format_dmy(today)}</p>'
        f'<table style="border-collapse:collapse;margin:0 0 20px;">{counts_html}</table>'
        f'<h2 style="margin:0 0 8px;font-size:16px;">Expiring in the next {UPCOMING_DAYS} days</h2>'
        f'{_table_html(headers, upcoming)}'
        '<h2 style="margin:0 0 8px;font-size:16px;">Expired and not yet renewed</h2>'
        f'{_table_html(headers, expired)}'
        f'<p style="margin:16px 0 0;font-weight:bold;">{escape(CLOSING_LINE)}</p>'
        '</div></body></html>'
    )
    return subject, '\n'.join(text), html


def send_monthly_summary(today=None, force=False):
    """Send this month's summary unless it already went out (force=True
    sends anyway). The month is only marked as done when at least one
    recipient received it, so a failure is retried on the next run.
    Returns {'sent': bool, 'month': 'YYYY-MM', 'reason': str, 'results': [...]}."""
    today = today or timezone.localdate()
    month = today.strftime('%Y-%m')
    state = read_status(MONTHLY_SUMMARY) or {}
    if not force and state.get('month') == month:
        return {'sent': False, 'month': month, 'reason': 'already sent', 'results': []}

    recipients = list(EmailRecipient.objects.filter(is_active=True).values_list('email', flat=True))
    if not recipients:
        logger.warning('Monthly summary for %s not sent: no active alert recipients', month)
        return {'sent': False, 'month': month, 'reason': 'no active alert recipients', 'results': []}

    subject, text, html = build_summary(today)
    results = send_to_each(recipients, subject, text, html)
    delivered = [email for email, error in results if error is None]
    for email, error in results:
        if error is not None:
            logger.warning('Monthly summary to %s failed: %s: %s', email, type(error).__name__, error)
    if not delivered:
        return {'sent': False, 'month': month, 'reason': 'no recipient could be reached', 'results': results}

    write_status(MONTHLY_SUMMARY, {
        'month': month,
        'sent_at': timezone.now().isoformat(),
        'recipients': len(delivered),
    })
    logger.info('Monthly summary for %s sent to %s recipient(s)', month, len(delivered))
    return {'sent': True, 'month': month, 'reason': '', 'results': results}
