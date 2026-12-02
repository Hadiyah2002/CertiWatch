import logging
from pathlib import Path

from django.conf import settings
from django.db import connection, transaction
from django.db.models import Count, F, ProtectedError, Q
from django.shortcuts import get_object_or_404
from django.utils import timezone
from django.utils.dateparse import parse_date
from rest_framework import mixins, permissions, serializers, status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import ParseError
from rest_framework.response import Response
from rest_framework.views import APIView

from .alerts import ensure_statuses_fresh, format_dmy, reset_alert_cycle
from .documents import (
    certificate_download_name,
    delete_files_on_commit,
    document_response,
    renewal_download_name,
    validate_document,
)
from .models import Branch, Certificate, CertificateCategory, EmailRecipient, Notification, RenewalRecord
from .serializers import (
    BranchSerializer,
    CertificateCategorySerializer,
    CertificateSerializer,
    EmailRecipientSerializer,
    NotificationSerializer,
    RenewalRecordSerializer,
)


logger = logging.getLogger('certiwatch.documents')

ALERTING_STATUSES = (Certificate.STATUS_EXPIRING_SOON, Certificate.STATUS_EXPIRED)


def int_param(request, name):
    """Optional whole-number query parameter. Anything else is a 400, never a 500."""
    raw = request.query_params.get(name)
    if raw in (None, ''):
        return None
    try:
        value = int(raw)
    except (TypeError, ValueError):
        raise ParseError(f'{name} must be a whole number (got "{raw}").')
    if value < 1:
        raise ParseError(f'{name} must be a positive whole number (got "{raw}").')
    return value


def bool_param(request, name):
    """Optional true/false query parameter (case-insensitive), else 400."""
    raw = request.query_params.get(name)
    if raw in (None, ''):
        return None
    value = raw.strip().lower()
    if value in ('true', '1'):
        return True
    if value in ('false', '0'):
        return False
    raise ParseError(f'{name} must be true or false (got "{raw}").')


class FreshStatusesMixin:
    """Makes sure stored certificate statuses are up to date for today
    (at most one refresh per day, see ensure_statuses_fresh) before any
    view that filters or counts on the stored status runs."""

    def initial(self, request, *args, **kwargs):
        super().initial(request, *args, **kwargs)
        ensure_statuses_fresh()


class BranchViewSet(viewsets.ModelViewSet):
    # Annotated so the frontend can show "N certificates" per branch
    # without a separate request per row (see BranchSerializer.get_certificate_count
    # for the fallback used right after a create/update).
    queryset = Branch.objects.annotate(certificate_count=Count('certificates')).order_by('name')
    serializer_class = BranchSerializer

    def destroy(self, request, *args, **kwargs):
        try:
            return super().destroy(request, *args, **kwargs)
        except ProtectedError:
            return Response(
                {'detail': 'This branch has certificates assigned to it and cannot be deleted. Reassign or remove those certificates first.'},
                status=status.HTTP_400_BAD_REQUEST,
            )


class CertificateCategoryViewSet(viewsets.ModelViewSet):
    # Annotated so the frontend can show "N certificates" per category
    # without a separate request per row. See
    # CertificateCategorySerializer.get_certificate_count for the
    # fallback used when an instance wasn't fetched from this queryset
    # (e.g. straight after a create/update).
    queryset = CertificateCategory.objects.annotate(certificate_count=Count('certificates')).order_by('name')
    serializer_class = CertificateCategorySerializer

    def destroy(self, request, *args, **kwargs):
        try:
            return super().destroy(request, *args, **kwargs)
        except ProtectedError:
            return Response(
                {'detail': 'This category has certificates assigned to it and cannot be deleted. Reassign or remove those certificates first.'},
                status=status.HTTP_400_BAD_REQUEST,
            )


class CertificateViewSet(FreshStatusesMixin, viewsets.ModelViewSet):
    # Soonest expiry first; lifetime certificates (no expiry date) last.
    queryset = (
        Certificate.objects.select_related('category', 'branch')
        .prefetch_related('reminder_logs')
        .order_by(F('expiry_date').asc(nulls_last=True), 'name')
    )
    serializer_class = CertificateSerializer

    def get_queryset(self):
        queryset = super().get_queryset()
        category_id = int_param(self.request, 'category')
        if category_id:
            queryset = queryset.filter(category_id=category_id)
        branch_id = int_param(self.request, 'branch')
        if branch_id:
            queryset = queryset.filter(branch_id=branch_id)
        return queryset

    def perform_update(self, serializer):
        """Changing expiry_date or alert_days_before starts a new alert
        cycle (same rules as a renewal, see reset_alert_cycle). Replacing
        the document deletes the old file, unless a renewal history entry
        still points at it."""
        instance = serializer.instance
        old_dates = (instance.expiry_date, instance.alert_days_before)
        old_file = instance.attached_file.name if instance.attached_file else ''
        with transaction.atomic():
            certificate = serializer.save()
            if (certificate.expiry_date, certificate.alert_days_before) != old_dates:
                reset_alert_cycle(certificate)
            new_file = certificate.attached_file.name if certificate.attached_file else ''
            if new_file != old_file:
                logger.info('Document uploaded for certificate %s: %s', certificate.pk, new_file)
                if old_file and not RenewalRecord.objects.filter(previous_attached_file=old_file).exists():
                    delete_files_on_commit(
                        certificate.attached_file.storage, [old_file], f'replaced on certificate {certificate.pk}'
                    )

    def perform_destroy(self, instance):
        """Delete the certificate, then (after commit) its document and the
        previous documents kept in its renewal history."""
        certificate_id = instance.pk
        storage = instance.attached_file.storage
        names = [instance.attached_file.name] if instance.attached_file else []
        names += [name for name in instance.renewal_records.values_list('previous_attached_file', flat=True) if name]
        with transaction.atomic():
            instance.delete()
            delete_files_on_commit(storage, names, f'certificate {certificate_id} deleted')

    @action(detail=True, methods=['get'])
    def document(self, request, pk=None):
        """GET /api/certificates/{id}/document (logged in only)."""
        certificate = self.get_object()
        field_file = certificate.attached_file
        return document_response(
            field_file, certificate_download_name(certificate, field_file.name if field_file else ''),
            f'certificate {certificate.pk}',
        )


class RenewalRecordViewSet(
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    mixins.CreateModelMixin,
    viewsets.GenericViewSet,
):
    """Renewal history is read-only: list (newest first, optional
    ?certificate=<id>), retrieve, and create (= renew). No edit/delete."""

    queryset = RenewalRecord.objects.select_related('certificate', 'renewed_by').order_by('-renewed_at', '-id')
    serializer_class = RenewalRecordSerializer

    def get_queryset(self):
        queryset = super().get_queryset()
        certificate_id = int_param(self.request, 'certificate')
        if certificate_id:
            queryset = queryset.filter(certificate_id=certificate_id)
        return queryset

    @action(detail=True, methods=['get'])
    def document(self, request, pk=None):
        """GET /api/renewals/{id}/document: the document the certificate had before this renewal."""
        renewal = self.get_object()
        field_file = renewal.previous_attached_file
        return document_response(
            field_file, renewal_download_name(renewal, field_file.name if field_file else ''), f'renewal {renewal.pk}'
        )

    def create(self, request, *args, **kwargs):
        """
        Renewing a certificate is an action, not something the client
        assembles a full RenewalRecord for. The client sends
        `certificate`, `new_issue_date` and `new_expiry_date` (required), plus optionally
        a new document under `new_attached_file` and/or a fresh
        `alert_days_before` for the new cycle. Everything else — the
        "previous" state being archived — is derived from the
        certificate's current values here, server-side, so it can't be
        spoofed or get out of sync.
        """
        certificate_id = request.data.get('certificate')
        new_expiry_date_raw = request.data.get('new_expiry_date')
        new_issue_date_raw = request.data.get('new_issue_date')
        if not certificate_id or not new_expiry_date_raw:
            return Response(
                {'detail': 'certificate and new_expiry_date are required.'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if not new_issue_date_raw:
            return Response({'detail': 'Please enter the new issue date.'}, status=status.HTTP_400_BAD_REQUEST)
        try:
            certificate_id = int(certificate_id)
        except (TypeError, ValueError):
            return Response({'detail': 'certificate must be a whole number.'}, status=status.HTTP_400_BAD_REQUEST)

        new_file = request.FILES.get('new_attached_file')
        if new_file:
            try:
                validate_document(new_file)
            except serializers.ValidationError as exc:
                return Response({'detail': ' '.join(str(m) for m in exc.detail)}, status=status.HTTP_400_BAD_REQUEST)

        try:
            new_expiry_date = parse_date(new_expiry_date_raw)
            new_issue_date = parse_date(new_issue_date_raw)
        except ValueError:
            new_expiry_date = new_issue_date = None
        if new_expiry_date is None or new_issue_date is None:
            return Response(
                {'detail': 'new_issue_date and new_expiry_date must be valid dates in YYYY-MM-DD format.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        # Optional: let the user set a fresh alert threshold for the new
        # expiry cycle. If omitted, the certificate keeps whatever it
        # already had.
        new_alert_days_before = None
        raw_alert_days_before = request.data.get('alert_days_before')
        if raw_alert_days_before not in (None, ''):
            try:
                new_alert_days_before = int(raw_alert_days_before)
                if new_alert_days_before < 0:
                    raise ValueError
            except (TypeError, ValueError):
                return Response(
                    {'detail': 'alert_days_before must be a non-negative whole number of days.'},
                    status=status.HTTP_400_BAD_REQUEST,
                )

        with transaction.atomic():
            return self._renew(
                request, certificate_id, new_issue_date, new_expiry_date, new_alert_days_before, new_file
            )

    def _renew(self, request, certificate_id, new_issue_date, new_expiry_date, new_alert_days_before, new_file):
        certificate = get_object_or_404(Certificate.objects.select_for_update(), pk=certificate_id)

        def bad(message):
            return Response({'detail': message}, status=status.HTTP_400_BAD_REQUEST)

        if certificate.expiry_date is None:
            return bad("Lifetime certificates never expire, so they can't be renewed.")
        if new_issue_date >= new_expiry_date:
            return bad('The new issue date must be before the new expiry date.')
        if new_issue_date < certificate.issue_date:
            return bad(
                f"The new issue date can't be before the current issue date ({format_dmy(certificate.issue_date)})."
            )
        if new_expiry_date <= certificate.expiry_date:
            return bad(
                f'The new expiry date must be after the current expiry date ({format_dmy(certificate.expiry_date)}).'
            )

        renewal = RenewalRecord.objects.create(
            certificate=certificate,
            previous_issue_date=certificate.issue_date,
            new_issue_date=new_issue_date,
            previous_expiry_date=certificate.expiry_date,
            new_expiry_date=new_expiry_date,
            previous_attached_file=certificate.attached_file or None,
            renewed_by=request.user,
        )

        certificate.issue_date = new_issue_date
        certificate.expiry_date = new_expiry_date
        if new_alert_days_before is not None:
            certificate.alert_days_before = new_alert_days_before
        if new_file:
            # The old file stays on disk: the renewal record above points at it.
            certificate.attached_file = new_file
        certificate.save()  # status recalculates automatically here
        if new_file:
            logger.info('Document uploaded for certificate %s (renewal): %s', certificate.pk, certificate.attached_file.name)

        # A renewal starts a fresh expiry cycle: if it is Active now, its
        # notification and reminder history are removed; if it is still
        # inside its alert window, only the reminder history is cleared so
        # the next check_reminders run sends a brand-new first alert.
        reset_alert_cycle(certificate)

        serializer = self.get_serializer(renewal)
        return Response(serializer.data, status=status.HTTP_201_CREATED)


class EmailRecipientViewSet(viewsets.ModelViewSet):
    queryset = EmailRecipient.objects.all()
    serializer_class = EmailRecipientSerializer


class NotificationViewSet(
    FreshStatusesMixin,
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    mixins.UpdateModelMixin,
    viewsets.GenericViewSet,
):
    """
    Read + mark-as-read only. Notifications are created exclusively by
    check_reminders (the website channel), never directly through this
    API, so create/destroy are deliberately not exposed here.
    """

    # Only certificates that are currently Expiring Soon or Expired appear
    # in the panel; an Active certificate never has a visible notification.
    queryset = Notification.objects.select_related(
        'certificate', 'certificate__branch', 'certificate__category'
    ).filter(certificate__status__in=ALERTING_STATUSES)
    serializer_class = NotificationSerializer

    def get_queryset(self):
        """Optional filters: ?is_read=true|false, ?status=expiring_soon|expired
        (the certificate's current status) and ?q= (certificate name or
        reference number). Mark-one-as-read is PATCH /notifications/{id}
        with {"is_read": true}."""
        queryset = super().get_queryset()
        params = self.request.query_params
        is_read = bool_param(self.request, 'is_read')
        if is_read is not None:
            queryset = queryset.filter(is_read=is_read)
        status_filter = params.get('status')
        if status_filter in (Certificate.STATUS_EXPIRING_SOON, Certificate.STATUS_EXPIRED):
            queryset = queryset.filter(certificate__status=status_filter)
        query = params.get('q', '').strip()
        if query:
            queryset = queryset.filter(
                Q(certificate__name__icontains=query) | Q(certificate__reference_number__icontains=query)
            )
        return queryset

    @action(detail=False, methods=['post'], url_path='mark-all-read')
    def mark_all_read(self, request):
        updated = self.get_queryset().filter(is_read=False).update(is_read=True)
        return Response({'updated': updated})

    @action(detail=False, methods=['get'], url_path='unread-count')
    def unread_count(self, request):
        return Response({'count': self.queryset.filter(is_read=False).count()})

    @action(detail=False, methods=['get'])
    def summary(self, request):
        """Counts for the Notifications page summary cards."""
        notifications = self.queryset
        return Response({
            'unread': notifications.filter(is_read=False).count(),
            'expiring_soon': notifications.filter(certificate__status=Certificate.STATUS_EXPIRING_SOON).count(),
            'expired': notifications.filter(certificate__status=Certificate.STATUS_EXPIRED).count(),
        })


class GlobalSearchView(FreshStatusesMixin, APIView):
    """
    Backs the topbar search box. Searches certificates (by name and
    reference_number), branches (by name), and categories (by name),
    each capped to a few results, done server-side via the database
    rather than fetching everything and filtering in the browser.
    """

    RESULT_LIMIT = 5

    def get(self, request):
        query = request.query_params.get('q', '').strip()
        if not query:
            return Response({'certificates': [], 'branches': [], 'categories': []})

        certificates = Certificate.objects.filter(
            Q(name__icontains=query) | Q(reference_number__icontains=query)
        ).order_by('name')[:self.RESULT_LIMIT]

        branches = Branch.objects.filter(name__icontains=query).order_by('name')[:self.RESULT_LIMIT]

        categories = CertificateCategory.objects.filter(
            name__icontains=query
        ).order_by('name')[:self.RESULT_LIMIT]

        return Response({
            'certificates': [
                {'id': c.id, 'name': c.name, 'reference_number': c.reference_number, 'status': c.live_status()}
                for c in certificates
            ],
            'branches': [{'id': b.id, 'name': b.name} for b in branches],
            'categories': [{'id': c.id, 'name': c.name} for c in categories],
        })


class DashboardStatsView(FreshStatusesMixin, APIView):
    """Aggregate counts + chart-ready data for the dashboard home page."""

    def get(self, request):
        certificates = Certificate.objects.all()

        totals = {
            'total': certificates.count(),
            'active': certificates.filter(status=Certificate.STATUS_ACTIVE).count(),
            'expiring_soon': certificates.filter(status=Certificate.STATUS_EXPIRING_SOON).count(),
            'expired': certificates.filter(status=Certificate.STATUS_EXPIRED).count(),
        }

        status_breakdown = [
            {'status': key, 'label': label, 'count': totals[key]}
            for key, label in Certificate.STATUS_CHOICES
        ]

        today = timezone.localdate()
        # The expiry day itself (0 days left) counts as expired.
        buckets = [
            {'label': 'Expired', 'min': None, 'max': 0, 'count': 0},
            {'label': '1-30 days', 'min': 1, 'max': 30, 'count': 0},
            {'label': '31-60 days', 'min': 31, 'max': 60, 'count': 0},
            {'label': '61-90 days', 'min': 61, 'max': 90, 'count': 0},
            {'label': '90+ days', 'min': 91, 'max': None, 'count': 0},
        ]
        # Lifetime certificates have no expiry date, so they are not charted
        # (they are counted as Active in the totals above).
        for cert in certificates.exclude(expiry_date__isnull=True):
            days = (cert.expiry_date - today).days
            for bucket in buckets:
                lo, hi = bucket['min'], bucket['max']
                if (lo is None or days >= lo) and (hi is None or days <= hi):
                    bucket['count'] += 1
                    break

        expiry_buckets = [{'label': b['label'], 'count': b['count']} for b in buckets]

        return Response({
            'totals': totals,
            'status_breakdown': status_breakdown,
            'expiry_buckets': expiry_buckets,
        })


class HealthView(APIView):
    """GET /api/health (no login). Used by update.ps1 and for
    troubleshooting. Contains no secrets."""

    permission_classes = [permissions.AllowAny]
    authentication_classes = []

    def get(self, request):
        database = True
        try:
            with connection.cursor() as cursor:
                cursor.execute('SELECT 1')
        except Exception:  # noqa: BLE001 - any DB failure means "not ok"
            database = False

        media_writable = False
        try:
            media_root = Path(settings.MEDIA_ROOT)
            media_root.mkdir(parents=True, exist_ok=True)
            probe = media_root / '.health-check'
            probe.write_text('ok', encoding='utf-8')
            probe.unlink()
            media_writable = True
        except OSError:
            pass

        healthy = database and media_writable
        return Response(
            {
                'status': 'ok' if healthy else 'error',
                'database': database,
                'media_writable': media_writable,
                'time': timezone.localtime().isoformat(),
            },
            status=status.HTTP_200_OK if healthy else status.HTTP_503_SERVICE_UNAVAILABLE,
        )


class SystemStatusView(APIView):
    """GET /api/system-status (login required): is the alert system healthy?
    Feeds the Dashboard "Alert system" card. Reads the small JSON status
    files written by check_reminders and backup.ps1 (no database)."""

    REMINDERS_MAX_AGE_HOURS = 26
    BACKUP_MAX_AGE_DAYS = 2

    def get(self, request):
        from datetime import datetime, timedelta

        from .status_files import BACKUP_LAST_RUN, MONTHLY_SUMMARY, REMINDERS_LAST_RUN, read_status

        now = timezone.now()

        def parse_time(value):
            try:
                parsed = datetime.fromisoformat(str(value))
            except (TypeError, ValueError):
                return None
            if timezone.is_naive(parsed):
                parsed = timezone.make_aware(parsed)
            return parsed

        reminders = read_status(REMINDERS_LAST_RUN)
        backup = read_status(BACKUP_LAST_RUN)
        monthly = read_status(MONTHLY_SUMMARY)
        recipients = EmailRecipient.objects.filter(is_active=True).count()

        warnings = []
        last_run = parse_time(reminders.get('run_at')) if reminders else None
        if last_run is None or now - last_run > timedelta(hours=self.REMINDERS_MAX_AGE_HOURS):
            warnings.append('Reminders have not run in the last 26 hours')
        if reminders and int(reminders.get('failed') or 0) > 0:
            warnings.append('Some emails failed on the last run')
        if recipients == 0:
            warnings.append('No alert recipients')
        last_backup = parse_time(backup.get('run_at')) if backup and backup.get('ok') else None
        if last_backup is None or now - last_backup > timedelta(days=self.BACKUP_MAX_AGE_DAYS):
            warnings.append('No backup in the last 2 days')

        return Response({
            'ok': not warnings,
            'warnings': warnings,
            'reminders_last_run': reminders,
            'active_recipients': recipients,
            'last_backup_at': backup.get('run_at') if backup and backup.get('ok') else None,
            'last_backup': backup,
            'last_monthly_summary': monthly.get('sent_at') if monthly else None,
            'last_monthly_summary_month': monthly.get('month') if monthly else None,
        })
