import os
import uuid
from datetime import timedelta

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import FileExtensionValidator
from django.db import models
from django.utils import timezone


class Branch(models.Model):
    name = models.CharField(max_length=255)
    location = models.CharField(max_length=255, blank=True)

    class Meta:
        ordering = ['name']

    def __str__(self):
        return self.name


class CertificateCategory(models.Model):
    name = models.CharField(max_length=255)
    description = models.TextField(blank=True)

    class Meta:
        ordering = ['name']
        verbose_name_plural = 'Certificate categories'

    def __str__(self):
        return self.name


def _random_name(filename):
    # ASCII-only random names avoid Windows Unicode/path-length problems
    # with Arabic or very long original file names.
    ext = os.path.splitext(filename)[1].lower()
    return f'{uuid.uuid4().hex}{ext}'


def certificate_upload_path(instance, filename):
    # certificates/<certificate id>/<uuid4>.<ext>. New certificates are saved
    # first and get their file afterwards (CertificateSerializer.create), so
    # the id is known here; "unassigned" is only a safety net.
    return f'certificates/{instance.pk or "unassigned"}/{_random_name(filename)}'


def renewal_upload_path(instance, filename):
    # renewals/<certificate id>/<uuid4>.<ext>
    return f'renewals/{instance.certificate_id}/{_random_name(filename)}'


ALLOWED_ATTACHMENT_EXTENSIONS = ['pdf', 'jpg', 'jpeg', 'png']


class Certificate(models.Model):
    STATUS_ACTIVE = 'active'
    STATUS_EXPIRING_SOON = 'expiring_soon'
    STATUS_EXPIRED = 'expired'

    STATUS_CHOICES = [
        (STATUS_ACTIVE, 'Active'),
        (STATUS_EXPIRING_SOON, 'Expiring Soon'),
        (STATUS_EXPIRED, 'Expired'),
    ]

    name = models.CharField(max_length=255)
    reference_number = models.CharField(
        max_length=100,
        unique=True,
        help_text='Government-issued registration/license/reference number for this certificate. Must be unique.',
    )
    category = models.ForeignKey(CertificateCategory, on_delete=models.PROTECT, related_name='certificates')
    branch = models.ForeignKey(Branch, on_delete=models.PROTECT, related_name='certificates')
    description = models.TextField(blank=True, help_text='Purpose / notes about this certificate.')

    issue_date = models.DateField()
    # null = lifetime certificate (never expires, never alerts, always Active).
    expiry_date = models.DateField(null=True, blank=True)
    alert_days_before = models.PositiveIntegerField(
        default=30,
        help_text=(
            'How many days before expiry this certificate should show as '
            '"Expiring Soon" and start triggering reminders (email/'
            'website). Fully editable per certificate. Renewing '
            'a certificate lets you set a fresh value for the new cycle.'
        ),
    )

    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default=STATUS_ACTIVE)

    attached_file = models.FileField(
        upload_to=certificate_upload_path,
        blank=True,
        null=True,
        validators=[FileExtensionValidator(ALLOWED_ATTACHMENT_EXTENSIONS)],
    )

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['expiry_date']

    def __str__(self):
        return self.name

    @staticmethod
    def compute_auto_status(expiry_date, alert_days_before, today=None):
        """Active / expiring_soon / expired, using THIS certificate's own
        alert_days_before as the expiring_soon threshold — every
        certificate can have a different window. An expiry_date of
        today counts as EXPIRED, not expiring_soon — as soon as the
        expiry date itself arrives, the certificate has expired.

        This is the ONLY way status is derived — there is no manual
        override. Renewing a certificate (see RenewalRecord) is an
        action that changes expiry_date (and can also update
        alert_days_before for the new cycle), which then flows through
        this same calculation.

        `today` defaults to the current date in settings.TIME_ZONE
        (Asia/Riyadh); tests and check_reminders --date pass it in."""
        if expiry_date is None:
            return Certificate.STATUS_ACTIVE  # lifetime
        today = today or timezone.localdate()
        days_left = (expiry_date - today).days
        if days_left <= 0:
            return Certificate.STATUS_EXPIRED
        if days_left <= alert_days_before:
            return Certificate.STATUS_EXPIRING_SOON
        return Certificate.STATUS_ACTIVE

    def live_status(self, today=None):
        """Status as of `today`, regardless of what is stored in the DB."""
        return self.compute_auto_status(self.expiry_date, self.alert_days_before, today)

    @property
    def is_lifetime(self):
        return self.expiry_date is None

    def days_until_expiry(self, today=None):
        """expiry_date - today (Asia/Riyadh): today not counted, the expiry
        date counted. 0 = expires today, negative = past, None = lifetime."""
        if self.expiry_date is None:
            return None
        return (self.expiry_date - (today or timezone.localdate())).days

    @classmethod
    def refresh_statuses(cls, today=None):
        """Recalculate every certificate's status and write only the rows
        whose stored status is stale. Returns the number of rows changed.
        Status depends on the date, so without this a certificate would
        only move to Expiring Soon / Expired when someone saved it."""
        today = today or timezone.localdate()
        changed = []
        for cert in cls.objects.only('id', 'expiry_date', 'alert_days_before', 'status'):
            new_status = cls.compute_auto_status(cert.expiry_date, cert.alert_days_before, today)
            if cert.status != new_status:
                cert.status = new_status
                changed.append(cert)
        if changed:
            cls.objects.bulk_update(changed, ['status'])
        return len(changed)

    def clean(self):
        super().clean()
        if self.issue_date and self.expiry_date and self.expiry_date <= self.issue_date:
            raise ValidationError({'expiry_date': 'Expiry date must be after the issue date.'})

    def save(self, *args, **kwargs):
        self.status = self.compute_auto_status(self.expiry_date, self.alert_days_before)
        super().save(*args, **kwargs)


class RenewalRecord(models.Model):
    """History entry created each time a certificate is renewed. The old
    file is retained here so the audit trail isn't lost when the
    certificate's attached_file is replaced."""

    certificate = models.ForeignKey(Certificate, on_delete=models.CASCADE, related_name='renewal_records')
    previous_expiry_date = models.DateField()
    new_expiry_date = models.DateField()
    # Issue dates before/after the renewal (empty for renewals made before
    # this was recorded).
    previous_issue_date = models.DateField(null=True, blank=True)
    new_issue_date = models.DateField(null=True, blank=True)
    previous_attached_file = models.FileField(
        upload_to=renewal_upload_path,
        blank=True,
        null=True,
        validators=[FileExtensionValidator(ALLOWED_ATTACHMENT_EXTENSIONS)],
    )
    renewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        related_name='renewals_performed',
    )
    renewed_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-renewed_at']

    def __str__(self):
        return f'{self.certificate.name}: {self.previous_expiry_date} -> {self.new_expiry_date}'


class ReminderLog(models.Model):
    """
    Tracks the last time a reminder was sent for a certificate on a
    given channel. Reminders repeat every 7 days while the certificate
    remains within its alert window — this is NOT a one-time
    "already sent, skip forever" flag. See check_reminders.py for the
    exact repeat logic (last_sent_at is updated, not just set once).

    IMPORTANT: when a certificate is renewed (or its expiry_date /
    alert_days_before is edited), its ReminderLog entries are deleted so
    the new cycle starts with a fresh first alert. See
    certificates.alerts.reset_alert_cycle().
    """

    CHANNEL_EMAIL = 'email'
    CHANNEL_WEBSITE = 'website'

    CHANNEL_CHOICES = [
        (CHANNEL_EMAIL, 'Email'),
        (CHANNEL_WEBSITE, 'Website'),
    ]

    certificate = models.ForeignKey(Certificate, on_delete=models.CASCADE, related_name='reminder_logs')
    channel = models.CharField(max_length=20, choices=CHANNEL_CHOICES)
    # Set explicitly by check_reminders on every send (not auto_now), so a
    # run with --date records the simulated day.
    last_sent_at = models.DateTimeField(default=timezone.now)
    # The certificate's status at the time of that send. If the status has
    # changed since (Expiring Soon -> Expired), the channel is due again
    # immediately, even if fewer than 7 days have passed.
    alerted_status = models.CharField(max_length=20, choices=Certificate.STATUS_CHOICES, blank=True, default='')

    class Meta:
        # At most one row per certificate per channel per expiry cycle.
        # check_reminders uses update_or_create against this, checking
        # whether 7+ days have passed since last_sent_at before repeating
        # a send. Renewal clears these rows to start a fresh cycle.
        unique_together = ('certificate', 'channel')
        ordering = ['-last_sent_at']

    def __str__(self):
        return f'{self.certificate.name} — {self.get_channel_display()} last sent {self.last_sent_at:%Y-%m-%d}'


class Notification(models.Model):
    """
    Company-wide notice-board entry for an expiring/expired certificate.
    Shared feed visible to all logged-in users — no per-user targeting,
    consistent with the no-roles design.

    Exactly ONE row per certificate. check_reminders (website channel)
    update_or_creates it on every alert, bumping created_at and setting
    is_read=False so it resurfaces as unread. The wording shown in the UI
    is computed live (status_text in the API); `message` is just a
    snapshot from the last alert and not the source of truth.
    """

    certificate = models.ForeignKey(Certificate, on_delete=models.CASCADE, related_name='notifications')
    message = models.CharField(max_length=255)
    # Time of the most recent alert (set explicitly by check_reminders).
    created_at = models.DateTimeField(default=timezone.now)
    is_read = models.BooleanField(default=False)

    class Meta:
        ordering = ['-created_at']
        constraints = [
            models.UniqueConstraint(fields=['certificate'], name='unique_notification_per_certificate'),
        ]

    def __str__(self):
        return self.message


class EmailRecipient(models.Model):
    """
    Who receives email reminders. This is deliberately NOT per-certificate
    — it's one shared list of recipients managed on the Alert Recipients
    page, replacing the old per-certificate 'responsible_user' targeting.
    """

    name = models.CharField(max_length=255)
    email = models.EmailField(unique=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['name']

    def __str__(self):
        return f'{self.name} <{self.email}>'

    def save(self, *args, **kwargs):
        self.email = (self.email or '').strip().lower()
        super().save(*args, **kwargs)
