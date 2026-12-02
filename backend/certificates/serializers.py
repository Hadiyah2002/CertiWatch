import logging

from django.db import transaction
from rest_framework import serializers

from accounts.serializers import UserSerializer

from .alerts import alert_starts, next_alert_date, status_label
from .documents import validate_document
from .models import Branch, Certificate, CertificateCategory, EmailRecipient, Notification, RenewalRecord


logger = logging.getLogger('certiwatch.documents')


def document_api_path(kind, pk):
    # Relative to the site, goes through the Next.js /api proxy.
    return f'/api/{kind}/{pk}/document'


class LiveStatusMixin:
    """status / status_display computed from the dates on every request,
    so the API never returns a stale stored status."""

    def get_status(self, obj):
        return obj.live_status()

    def get_status_display(self, obj):
        return dict(Certificate.STATUS_CHOICES)[obj.live_status()]


class BranchSerializer(serializers.ModelSerializer):
    certificate_count = serializers.SerializerMethodField()

    class Meta:
        model = Branch
        fields = ['id', 'name', 'location', 'certificate_count']

    def get_certificate_count(self, obj):
        count = getattr(obj, 'certificate_count', None)
        return count if count is not None else obj.certificates.count()


class CertificateCategorySerializer(serializers.ModelSerializer):
    certificate_count = serializers.SerializerMethodField()

    class Meta:
        model = CertificateCategory
        fields = ['id', 'name', 'description', 'certificate_count']

    def get_certificate_count(self, obj):
        # Present (and cheap) when this instance came from
        # CertificateCategoryViewSet's annotated queryset (list/retrieve).
        # Fall back to a live count otherwise (e.g. right after a
        # create/update, where the returned instance wasn't annotated).
        count = getattr(obj, 'certificate_count', None)
        return count if count is not None else obj.certificates.count()


class CertificateSerializer(LiveStatusMixin, serializers.ModelSerializer):
    category = CertificateCategorySerializer(read_only=True)
    category_id = serializers.PrimaryKeyRelatedField(
        source='category', queryset=CertificateCategory.objects.all(), write_only=True
    )
    branch = BranchSerializer(read_only=True)
    branch_id = serializers.PrimaryKeyRelatedField(source='branch', queryset=Branch.objects.all(), write_only=True)
    # null expiry_date = lifetime certificate. Must be sent on create (as a
    # date, or empty/null for lifetime) so it is never lifetime by accident.
    expiry_date = serializers.DateField(allow_null=True)
    days_until_expiry = serializers.IntegerField(read_only=True, allow_null=True)
    status = serializers.SerializerMethodField()
    status_display = serializers.SerializerMethodField()
    # Live wording from status_label(): the same text as emails and reports.
    status_text = serializers.SerializerMethodField()
    is_lifetime = serializers.BooleanField(read_only=True)
    next_alert_date = serializers.SerializerMethodField()
    alert_starts = serializers.SerializerMethodField()
    reference_number = serializers.CharField(max_length=100)
    # Upload only. Documents are read through document_url (a logged-in-only
    # API endpoint), never through a public /media/ URL.
    attached_file = serializers.FileField(write_only=True, required=False, allow_null=True)
    document_url = serializers.SerializerMethodField()
    has_document = serializers.SerializerMethodField()

    class Meta:
        model = Certificate
        fields = [
            'id', 'name', 'reference_number', 'category', 'category_id', 'branch', 'branch_id', 'description',
            'issue_date', 'expiry_date', 'alert_days_before',
            'status', 'status_display', 'status_text', 'is_lifetime', 'days_until_expiry',
            'next_alert_date', 'alert_starts', 'attached_file',
            'document_url', 'has_document', 'created_at', 'updated_at',
        ]
        read_only_fields = ['status', 'created_at', 'updated_at']

    def get_status_text(self, obj):
        return status_label(obj)

    def get_next_alert_date(self, obj):
        # reminder_logs is prefetched by CertificateViewSet.
        return next_alert_date(obj, logs=list(obj.reminder_logs.all()))

    def get_alert_starts(self, obj):
        return alert_starts(obj)

    def get_has_document(self, obj):
        return bool(obj.attached_file)

    def get_document_url(self, obj):
        return document_api_path('certificates', obj.pk) if obj.attached_file else None

    def validate_reference_number(self, value):
        value = value.strip()
        if not value:
            raise serializers.ValidationError('Reference number is required.')
        duplicates = Certificate.objects.filter(reference_number__iexact=value)
        if self.instance is not None:
            duplicates = duplicates.exclude(pk=self.instance.pk)
        if duplicates.exists():
            raise serializers.ValidationError('A certificate with this reference number already exists.')
        return value

    def validate_attached_file(self, value):
        return validate_document(value) if value else value

    def create(self, validated_data):
        # Save first so the upload path can use the new certificate's id
        # (certificates/<id>/<uuid>.<ext>).
        upload = validated_data.pop('attached_file', None)
        with transaction.atomic():
            certificate = super().create(validated_data)
            if upload:
                certificate.attached_file = upload
                certificate.save(update_fields=['attached_file', 'updated_at'])
                logger.info('Document uploaded for certificate %s: %s', certificate.pk, certificate.attached_file.name)
        return certificate

    def validate(self, attrs):
        # Falls back to the existing instance's value for whichever date
        # wasn't included in this request, so a PATCH that only changes
        # one of the two dates is still checked against the other's
        # current value rather than skipping validation entirely.
        issue_date = attrs.get('issue_date', getattr(self.instance, 'issue_date', None))
        expiry_date = attrs['expiry_date'] if 'expiry_date' in attrs else getattr(self.instance, 'expiry_date', None)
        if issue_date and expiry_date and expiry_date <= issue_date:
            raise serializers.ValidationError({'expiry_date': 'Expiry date must be after the issue date.'})
        return attrs


class RenewalRecordSerializer(serializers.ModelSerializer):
    # null once the user who renewed it has been deleted ("Deleted user").
    renewed_by = UserSerializer(read_only=True)
    previous_document_url = serializers.SerializerMethodField()
    has_previous_document = serializers.SerializerMethodField()

    class Meta:
        model = RenewalRecord
        fields = [
            'id', 'certificate', 'previous_issue_date', 'new_issue_date',
            'previous_expiry_date', 'new_expiry_date', 'previous_document_url', 'has_previous_document', 'renewed_by', 'renewed_at',
        ]
        read_only_fields = fields

    def get_has_previous_document(self, obj):
        return bool(obj.previous_attached_file)

    def get_previous_document_url(self, obj):
        return document_api_path('renewals', obj.pk) if obj.previous_attached_file else None


class EmailRecipientSerializer(serializers.ModelSerializer):
    email = serializers.EmailField(max_length=254)

    class Meta:
        model = EmailRecipient
        fields = ['id', 'name', 'email', 'is_active', 'created_at']
        read_only_fields = ['created_at']

    def validate_email(self, value):
        email = value.strip().lower()
        duplicates = EmailRecipient.objects.filter(email__iexact=email)
        if self.instance is not None:
            duplicates = duplicates.exclude(pk=self.instance.pk)
        if duplicates.exists():
            raise serializers.ValidationError('This email address is already on the recipient list.')
        return email


class NotificationCertificateSerializer(LiveStatusMixin, serializers.ModelSerializer):
    """The certificate details a notification card needs, nested so the
    frontend can show structured fields instead of just the message text.
    status_text ("Expiring Soon in 5 Days", "Expired Today", ...) is
    computed live on every request from status_label()."""

    days_until_expiry = serializers.IntegerField(read_only=True, allow_null=True)
    status = serializers.SerializerMethodField()
    status_text = serializers.SerializerMethodField()
    branch_name = serializers.CharField(source='branch.name', read_only=True)
    category_name = serializers.CharField(source='category.name', read_only=True)

    class Meta:
        model = Certificate
        fields = [
            'id', 'name', 'reference_number', 'expiry_date', 'status', 'status_text',
            'days_until_expiry', 'branch_name', 'category_name',
        ]
        read_only_fields = fields

    def get_status_text(self, obj):
        return status_label(obj)


class NotificationSerializer(serializers.ModelSerializer):
    certificate = NotificationCertificateSerializer(read_only=True)

    class Meta:
        model = Notification
        fields = ['id', 'certificate', 'message', 'created_at', 'is_read']
        read_only_fields = ['certificate', 'message', 'created_at']
