"""
Sending CertiWatch emails (alerts and the monthly summary).

One message per recipient over a single SMTP connection: a bad address
never blocks the others, and every recipient's result is reported so the
caller can decide whether anything was actually delivered.
"""
import smtplib
import socket
from email.utils import make_msgid

from django.conf import settings
from django.core.mail import EmailMultiAlternatives, get_connection

# Everything a single SMTP send can raise. OSError covers socket errors,
# connection refused and timeouts (socket.timeout is listed for clarity).
SEND_ERRORS = (
    smtplib.SMTPRecipientsRefused,
    smtplib.SMTPAuthenticationError,
    smtplib.SMTPException,
    socket.timeout,
    OSError,
)


def make_message_id():
    """Message-ID on the sending mailbox's domain (e.g. arkichem.com).
    Django's default uses this machine's hostname, which spam filters
    penalize."""
    user = settings.EMAIL_HOST_USER
    if '@' in user:
        return make_msgid(domain=user.rsplit('@', 1)[1])
    return make_msgid()


def send_to_each(recipients, subject, text_body, html_body, attachment=None):
    """Send the same email separately to every address.

    attachment: optional (filename, bytes, mimetype), read once by the
    caller and attached to every message.
    Returns [(email, error_or_None), ...]."""
    recipients = list(recipients)
    reply_to = [settings.EMAIL_HOST_USER] if settings.EMAIL_HOST_USER else None

    try:
        connection = get_connection(fail_silently=False)
        connection.open()
    except (ValueError, *SEND_ERRORS) as exc:
        # Couldn't connect or log in at all (or TLS and SSL are both on).
        return [(email, exc) for email in recipients]

    results = []
    try:
        for email in recipients:
            message = EmailMultiAlternatives(
                subject=subject,
                body=text_body,
                from_email=settings.DEFAULT_FROM_EMAIL,
                to=[email],
                reply_to=reply_to,
                headers={'Message-ID': make_message_id()},
                connection=connection,
            )
            message.attach_alternative(html_body, 'text/html')
            if attachment:
                message.attach(*attachment)
            try:
                message.send(fail_silently=False)
                results.append((email, None))
            except SEND_ERRORS as exc:
                results.append((email, exc))
                if isinstance(exc, smtplib.SMTPServerDisconnected) or not isinstance(exc, smtplib.SMTPException):
                    # The connection itself is gone; drop it so the next
                    # recipient's send opens a fresh one.
                    try:
                        connection.close()
                    except SEND_ERRORS:
                        pass
    finally:
        try:
            connection.close()
        except SEND_ERRORS:
            pass
    return results
