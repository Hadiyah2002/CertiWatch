"""
Alert lifecycle changes:

- ReminderLog.alerted_status: the certificate status at the time of the
  last send, so a status change (Expiring Soon -> Expired) triggers an
  immediate alert even within 7 days.
- ReminderLog.last_sent_at / Notification.created_at: no longer auto_now /
  auto_now_add, check_reminders sets them explicitly.
- Data: recompute stored statuses for today (Asia/Riyadh), backfill
  alerted_status on existing logs with the current status (so deploying
  this doesn't resend every alert at once), merge duplicate notifications
  down to the newest row per certificate (keeping its is_read), and remove
  notifications + reminder logs of certificates that are currently Active.

Safe to re-run: every step is idempotent.
The unique constraint itself is added in 0016, in its own transaction.
"""
import django.utils.timezone
from django.db import migrations, models
from django.utils import timezone


def compute_status(expiry_date, alert_days_before, today):
    days_left = (expiry_date - today).days
    if days_left <= 0:
        return 'expired'
    if days_left <= alert_days_before:
        return 'expiring_soon'
    return 'active'


def forwards(apps, schema_editor):
    Certificate = apps.get_model('certificates', 'Certificate')
    Notification = apps.get_model('certificates', 'Notification')
    ReminderLog = apps.get_model('certificates', 'ReminderLog')
    today = timezone.localdate()

    # 1. Stored statuses up to date for today.
    for cert in Certificate.objects.all():
        new_status = compute_status(cert.expiry_date, cert.alert_days_before, today)
        if cert.status != new_status:
            Certificate.objects.filter(pk=cert.pk).update(status=new_status)

    # 2. Merge duplicates: keep the newest notification per certificate.
    seen = set()
    duplicate_ids = []
    for notification_id, certificate_id in (
        Notification.objects.order_by('certificate_id', '-created_at', '-id').values_list('id', 'certificate_id')
    ):
        if certificate_id in seen:
            duplicate_ids.append(notification_id)
        else:
            seen.add(certificate_id)
    if duplicate_ids:
        Notification.objects.filter(id__in=duplicate_ids).delete()

    # 3. Active certificates have no notifications and no reminder history.
    Notification.objects.filter(certificate__status='active').delete()
    ReminderLog.objects.filter(certificate__status='active').delete()

    # 4. Backfill alerted_status for existing logs.
    for log in ReminderLog.objects.filter(alerted_status='').select_related('certificate'):
        ReminderLog.objects.filter(pk=log.pk).update(alerted_status=log.certificate.status)


class Migration(migrations.Migration):

    dependencies = [
        ('certificates', '0014_remove_whatsapp'),
    ]

    operations = [
        migrations.AddField(
            model_name='reminderlog',
            name='alerted_status',
            field=models.CharField(blank=True, choices=[('active', 'Active'), ('expiring_soon', 'Expiring Soon'), ('expired', 'Expired')], default='', max_length=20),
        ),
        migrations.AlterField(
            model_name='notification',
            name='created_at',
            field=models.DateTimeField(default=django.utils.timezone.now),
        ),
        migrations.AlterField(
            model_name='reminderlog',
            name='last_sent_at',
            field=models.DateTimeField(default=django.utils.timezone.now),
        ),
        migrations.RunPython(forwards, migrations.RunPython.noop),
    ]
