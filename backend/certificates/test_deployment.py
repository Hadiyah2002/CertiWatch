"""
Tests for the single-PC deployment / security changes: login limit,
case-insensitive emails, document endpoints and upload validation,
read-only renewal history, user deletion, query-param validation and
/api/health. Uses a temporary MEDIA_ROOT and file cache per test class.
"""
import io
import os
import shutil
import tempfile
from datetime import date, timedelta
from pathlib import Path

from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.utils import timezone
from PIL import Image
from rest_framework.test import APIClient

from accounts.models import User

from .documents import MISSING_FILE_MESSAGE
from .models import Branch, Certificate, CertificateCategory, EmailRecipient, RenewalRecord

PDF_BYTES = b'%PDF-1.4\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF\n'


def png_bytes():
    buffer = io.BytesIO()
    Image.new('RGB', (4, 4), (200, 0, 0)).save(buffer, format='PNG')
    return buffer.getvalue()


def pdf_upload(name='doc.pdf', content=PDF_BYTES):
    return SimpleUploadedFile(name, content, content_type='application/pdf')


class TempStorageTestCase(TestCase):
    """Temporary MEDIA_ROOT and file-based cache for every test."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix='certiwatch-test-')
        overrides = override_settings(
            MEDIA_ROOT=f'{self.tmp}/media',
            DATA_DIR=self.tmp,
            CACHES={'default': {
                'BACKEND': 'django.core.cache.backends.filebased.FileBasedCache',
                'LOCATION': f'{self.tmp}/cache',
            }},
        )
        overrides.enable()
        self.addCleanup(overrides.disable)
        self.addCleanup(shutil.rmtree, self.tmp, True)
        cache.clear()

        self.user = User.objects.create_user(email='Admin@Example.com', name='Admin', password='Str0ng-pass!')
        self.client = APIClient()
        self.category = CertificateCategory.objects.create(name='License')
        self.branch = Branch.objects.create(name='Riyadh')

    def login(self, user=None):
        self.client.force_authenticate(user or self.user)

    def create_certificate(self, reference='REF-1', upload=None, **extra):
        data = {
            'name': extra.pop('name', 'Commercial Registration'),
            'reference_number': reference,
            'category_id': self.category.id,
            'branch_id': self.branch.id,
            'issue_date': '2025-01-01',
            'expiry_date': (timezone.localdate() + timedelta(days=200)).isoformat(),
            'alert_days_before': 30,
            **extra,
        }
        if upload is not None:
            data['attached_file'] = upload
        return self.client.post('/api/certificates', data, format='multipart')


class LoginTests(TempStorageTestCase):
    def post_login(self, email, password):
        return self.client.post('/api/auth/login', {'email': email, 'password': password}, format='json')

    def test_email_is_stored_lowercase_and_login_is_case_insensitive(self):
        self.assertEqual(User.objects.get(pk=self.user.pk).email, 'admin@example.com')
        response = self.post_login('  ADMIN@example.COM ', 'Str0ng-pass!')
        self.assertEqual(response.status_code, 200, response.content)

    def test_same_generic_message_for_wrong_email_and_wrong_password(self):
        wrong_password = self.post_login('admin@example.com', 'nope')
        wrong_email = self.post_login('nobody@example.com', 'nope')
        self.assertEqual(wrong_password.status_code, 401)
        self.assertEqual(wrong_email.status_code, 401)
        self.assertEqual(wrong_password.json(), wrong_email.json())

    def test_lockout_after_five_failures_blocks_even_correct_password(self):
        for _ in range(4):
            self.assertEqual(self.post_login('admin@example.com', 'wrong').status_code, 401)
        fifth = self.post_login('Admin@Example.com', 'wrong')
        self.assertEqual(fifth.status_code, 429)
        self.assertEqual(fifth.json()['detail'], 'Too many failed login attempts. Try again in 15 minutes.')
        locked = self.post_login('admin@example.com', 'Str0ng-pass!')
        self.assertEqual(locked.status_code, 429)

    def test_success_resets_counter(self):
        for _ in range(4):
            self.post_login('admin@example.com', 'wrong')
        self.assertEqual(self.post_login('admin@example.com', 'Str0ng-pass!').status_code, 200)
        for _ in range(4):
            self.assertEqual(self.post_login('admin@example.com', 'wrong').status_code, 401)

    @override_settings(LOGIN_MAX_ATTEMPTS=2, LOGIN_LOCKOUT_MINUTES=1)
    def test_limits_come_from_settings(self):
        self.post_login('admin@example.com', 'wrong')
        response = self.post_login('admin@example.com', 'wrong')
        self.assertEqual(response.status_code, 429)
        self.assertEqual(response.json()['detail'], 'Too many failed login attempts. Try again in 1 minute.')


class DocumentTests(TempStorageTestCase):
    def test_upload_saved_under_certificate_id_with_random_ascii_name(self):
        self.login()
        response = self.create_certificate(upload=pdf_upload('شهادة.pdf'))
        self.assertEqual(response.status_code, 201, response.content)
        cert = Certificate.objects.get(pk=response.json()['id'])
        self.assertRegex(cert.attached_file.name, rf'^certificates/{cert.pk}/[0-9a-f]{{32}}\.pdf$')
        body = response.json()
        self.assertTrue(body['has_document'])
        self.assertEqual(body['document_url'], f'/api/certificates/{cert.pk}/document')
        self.assertNotIn('attached_file', body)
        self.assertNotIn('/media/', response.content.decode())

    def test_logged_out_is_refused(self):
        self.login()
        cert_id = self.create_certificate(upload=pdf_upload()).json()['id']
        self.client.force_authenticate(None)
        response = self.client.get(f'/api/certificates/{cert_id}/document')
        self.assertIn(response.status_code, (401, 403))

    def test_serves_inline_with_content_type_and_arabic_filename(self):
        self.login()
        cert_id = self.create_certificate(reference='R-1', upload=pdf_upload(), name='رخصة البلدية').json()['id']
        response = self.client.get(f'/api/certificates/{cert_id}/document')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response['Content-Type'], 'application/pdf')
        self.assertTrue(response['Content-Disposition'].startswith('inline'))
        self.assertIn('filename="document.pdf"', response['Content-Disposition'])  # ASCII fallback
        self.assertIn("filename*=UTF-8''%D8%B1%D8%AE%D8%B5%D8%A9", response['Content-Disposition'])
        self.assertEqual(b''.join(response.streaming_content), PDF_BYTES)

        png_id = self.create_certificate(
            reference='PNG-1', upload=SimpleUploadedFile('a.png', png_bytes()), name='Civil Defense: Jeddah/2026?',
        ).json()['id']
        png = self.client.get(f'/api/certificates/{png_id}/document')
        self.assertEqual(png['Content-Type'], 'image/png')
        self.assertIn('filename="Civil Defense Jeddah2026.png"', png['Content-Disposition'])

    def test_missing_file_gives_friendly_404(self):
        self.login()
        cert_id = self.create_certificate(upload=pdf_upload()).json()['id']
        cert = Certificate.objects.get(pk=cert_id)
        cert.attached_file.storage.delete(cert.attached_file.name)
        with self.assertLogs('certiwatch.documents', level='WARNING'):
            response = self.client.get(f'/api/certificates/{cert_id}/document')
        self.assertEqual(response.status_code, 404)
        self.assertEqual(response.json(), {'detail': MISSING_FILE_MESSAGE})

    def test_replacing_document_deletes_old_file_unless_renewal_keeps_it(self):
        self.login()
        cert_id = self.create_certificate(upload=pdf_upload()).json()['id']
        cert = Certificate.objects.get(pk=cert_id)
        storage, first = cert.attached_file.storage, cert.attached_file.name

        with self.captureOnCommitCallbacks(execute=True):
            response = self.client.patch(f'/api/certificates/{cert_id}', {'attached_file': pdf_upload('b.pdf')}, format='multipart')
        self.assertEqual(response.status_code, 200, response.content)
        self.assertFalse(storage.exists(first))
        cert.refresh_from_db()
        second = cert.attached_file.name

        # Renewal keeps `second` in history; replacing it afterwards must not delete it.
        new_expiry = (cert.expiry_date + timedelta(days=365)).isoformat()
        self.assertEqual(self.client.post('/api/renewals', {'certificate': cert_id, 'new_issue_date': '2025-06-01', 'new_expiry_date': new_expiry}).status_code, 201)
        with self.captureOnCommitCallbacks(execute=True):
            self.client.patch(f'/api/certificates/{cert_id}', {'attached_file': pdf_upload('c.pdf')}, format='multipart')
        self.assertTrue(storage.exists(second))

    def test_deleting_certificate_deletes_its_files_after_commit(self):
        self.login()
        cert_id = self.create_certificate(upload=pdf_upload()).json()['id']
        cert = Certificate.objects.get(pk=cert_id)
        storage, name = cert.attached_file.storage, cert.attached_file.name
        with self.captureOnCommitCallbacks(execute=True):
            self.assertEqual(self.client.delete(f'/api/certificates/{cert_id}').status_code, 204)
        self.assertFalse(storage.exists(name))

    def test_renewal_previous_document_endpoint(self):
        self.login()
        cert_id = self.create_certificate(upload=pdf_upload()).json()['id']
        cert = Certificate.objects.get(pk=cert_id)
        new_expiry = (cert.expiry_date + timedelta(days=365)).isoformat()
        renewal = self.client.post(
            '/api/renewals',
            {'certificate': cert_id, 'new_issue_date': '2025-06-01', 'new_expiry_date': new_expiry, 'new_attached_file': SimpleUploadedFile('n.png', png_bytes())},
            format='multipart',
        ).json()
        self.assertEqual(renewal['previous_document_url'], f'/api/renewals/{renewal["id"]}/document')
        previous = self.client.get(renewal['previous_document_url'])
        self.assertEqual(previous['Content-Type'], 'application/pdf')
        current = self.client.get(f'/api/certificates/{cert_id}/document')
        self.assertEqual(current['Content-Type'], 'image/png')
        cert.refresh_from_db()
        self.assertRegex(cert.attached_file.name, rf'^certificates/{cert_id}/[0-9a-f]{{32}}\.png$')


class UploadValidationTests(TempStorageTestCase):
    def setUp(self):
        super().setUp()
        self.login()

    def assert_rejected(self, upload, message_part):
        response = self.create_certificate(upload=upload)
        self.assertEqual(response.status_code, 400, response.content)
        self.assertIn(message_part, ' '.join(response.json()['attached_file']))
        self.assertFalse(Certificate.objects.exists())

    def test_wrong_type(self):
        self.assert_rejected(SimpleUploadedFile('virus.exe', b'MZ...'), 'Only PDF, JPG, JPEG and PNG')

    @override_settings(CERTIWATCH_MAX_UPLOAD_MB=1)
    def test_too_big(self):
        self.assert_rejected(pdf_upload(content=PDF_BYTES + b'0' * (1024 * 1024)), 'maximum size is 1 MB')

    def test_fake_pdf(self):
        self.assert_rejected(pdf_upload(content=b'this is not a pdf'), 'not a valid PDF')

    def test_fake_image(self):
        self.assert_rejected(SimpleUploadedFile('photo.jpg', b'not an image'), 'not a valid JPG or PNG')

    def test_png_named_jpg_is_rejected(self):
        self.assert_rejected(SimpleUploadedFile('photo.jpg', png_bytes()), 'not a valid JPG image')

    def test_renewal_upload_is_validated_too(self):
        cert_id = self.create_certificate().json()['id']
        cert = Certificate.objects.get(pk=cert_id)
        response = self.client.post(
            '/api/renewals',
            {'certificate': cert_id, 'new_issue_date': '2025-06-01',
             'new_expiry_date': (cert.expiry_date + timedelta(days=30)).isoformat(),
             'new_attached_file': pdf_upload(content=b'fake')},
            format='multipart',
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn('not a valid PDF', response.json()['detail'])
        self.assertFalse(RenewalRecord.objects.exists())


class RenewalHistoryTests(TempStorageTestCase):
    def setUp(self):
        super().setUp()
        self.login()
        self.cert = Certificate.objects.get(pk=self.create_certificate().json()['id'])

    def renew(self, cert, days_after_current):
        return self.client.post('/api/renewals', {
            'certificate': cert.id,
            'new_issue_date': cert.issue_date.isoformat(),
            'new_expiry_date': (cert.expiry_date + timedelta(days=days_after_current)).isoformat(),
        })

    def test_history_is_read_only(self):
        renewal_id = self.renew(self.cert, 30).json()['id']
        self.assertEqual(self.client.patch(f'/api/renewals/{renewal_id}', {'new_expiry_date': '2030-01-01'}).status_code, 405)
        self.assertEqual(self.client.put(f'/api/renewals/{renewal_id}', {}).status_code, 405)
        self.assertEqual(self.client.delete(f'/api/renewals/{renewal_id}').status_code, 405)

    def test_new_expiry_must_be_after_current(self):
        for days in (0, -1):
            response = self.renew(self.cert, days)
            self.assertEqual(response.status_code, 400)
            self.assertTrue(response.json()['detail'].startswith('The new expiry date must be after the current expiry date ('))
        self.assertFalse(RenewalRecord.objects.exists())

    def test_history_per_certificate_newest_first(self):
        other = Certificate.objects.get(pk=self.create_certificate(reference='REF-2').json()['id'])
        self.renew(self.cert, 30)
        self.cert.refresh_from_db()
        second = self.renew(self.cert, 30).json()['id']
        self.renew(other, 30)

        results = self.client.get(f'/api/renewals?certificate={self.cert.id}').json()['results']
        self.assertEqual(len(results), 2)
        self.assertEqual(results[0]['id'], second)
        self.assertTrue(all(r['certificate'] == self.cert.id for r in results))


class UserDeletionTests(TempStorageTestCase):
    def test_cannot_delete_self_or_last_user(self):
        self.login()
        response = self.client.delete(f'/api/auth/users/{self.user.pk}')
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()['detail'], "You can't delete the last remaining user.")

        User.objects.create_user(email='other@example.com', name='Other', password='Str0ng-pass!')
        response = self.client.delete(f'/api/auth/users/{self.user.pk}')
        self.assertEqual(response.status_code, 400)
        self.assertIn('your own account', response.json()['detail'])

    def test_delete_then_re_add_same_email_and_renewed_by_becomes_null(self):
        other = User.objects.create_user(email='other@example.com', name='Other', password='Str0ng-pass!')
        self.login(other)
        cert_id = self.create_certificate().json()['id']
        cert = Certificate.objects.get(pk=cert_id)
        renewal_id = self.client.post('/api/renewals', {
            'certificate': cert_id, 'new_issue_date': '2025-06-01',
            'new_expiry_date': (cert.expiry_date + timedelta(days=30)).isoformat(),
        }).json()['id']

        self.login(self.user)
        self.assertEqual(self.client.delete(f'/api/auth/users/{other.pk}').status_code, 204)
        self.assertFalse(User.objects.filter(pk=other.pk).exists())
        self.assertIsNone(RenewalRecord.objects.get(pk=renewal_id).renewed_by)
        self.assertIsNone(self.client.get(f'/api/renewals/{renewal_id}').json()['renewed_by'])

        response = self.client.post('/api/auth/users', {
            'name': 'Other again', 'email': 'OTHER@example.com', 'password': 'An0ther-pass!',
        }, format='json')
        self.assertEqual(response.status_code, 201, response.content)
        self.assertEqual(response.json()['email'], 'other@example.com')

    def test_no_reactivation_patch(self):
        self.login()
        other = User.objects.create_user(email='other@example.com', name='Other', password='Str0ng-pass!')
        response = self.client.patch(f'/api/auth/users/{other.pk}', {'is_active': 'false'}, format='json')
        self.assertEqual(response.status_code, 405)


class ValidationTests(TempStorageTestCase):
    def setUp(self):
        super().setUp()
        self.login()

    def test_invalid_query_params_are_400(self):
        for url in (
            '/api/certificates?category=abc',
            '/api/certificates?branch=abc',
            '/api/renewals?certificate=abc',
            '/api/notifications?is_read=maybe',
        ):
            response = self.client.get(url)
            self.assertEqual(response.status_code, 400, url)
            self.assertIn('detail', response.json())

    def test_case_insensitive_duplicate_reference_number(self):
        self.assertEqual(self.create_certificate(reference='ABC-1').status_code, 201)
        response = self.create_certificate(reference=' abc-1 ')
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()['reference_number'], ['A certificate with this reference number already exists.'])
        # Editing a certificate keeps its own reference number valid.
        cert_id = Certificate.objects.get().id
        self.assertEqual(self.client.patch(f'/api/certificates/{cert_id}', {'reference_number': 'abc-1'}, format='json').status_code, 200)

    def test_case_insensitive_duplicate_recipient_email(self):
        first = self.client.post('/api/email-recipients', {'name': 'A', 'email': ' Ops@Example.com '}, format='json')
        self.assertEqual(first.status_code, 201)
        self.assertEqual(EmailRecipient.objects.get().email, 'ops@example.com')
        response = self.client.post('/api/email-recipients', {'name': 'B', 'email': 'OPS@example.com'}, format='json')
        self.assertEqual(response.status_code, 400)
        self.assertIn('already on the recipient list', response.json()['email'][0])

    def test_case_insensitive_duplicate_user_email(self):
        response = self.client.post('/api/auth/users', {
            'name': 'Dup', 'email': 'ADMIN@example.com', 'password': 'An0ther-pass!',
        }, format='json')
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()['email'], ['A user with this email address already exists.'])


class HealthTests(TempStorageTestCase):
    def test_health_without_login(self):
        response = self.client.get('/api/health')
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body['status'], 'ok')
        self.assertTrue(body['database'])
        self.assertTrue(body['media_writable'])
        self.assertTrue(body['time'].endswith('+03:00'))
        self.assertEqual(set(body), {'status', 'database', 'media_writable', 'time'})


class ExpiryDayConsistencyTests(TempStorageTestCase):
    def test_expiry_day_is_expired_everywhere(self):
        self.login()
        today = timezone.localdate()
        cert = Certificate.objects.create(
            name='Due today', reference_number='DUE-0', category=self.category, branch=self.branch,
            issue_date=date(2025, 1, 1), expiry_date=today, alert_days_before=30,
        )
        self.assertEqual(self.client.get(f'/api/certificates/{cert.id}').json()['status'], 'expired')
        buckets = {b['label']: b['count'] for b in self.client.get('/api/dashboard/stats').json()['expiry_buckets']}
        self.assertEqual(buckets['Expired'], 1)
        self.assertEqual(buckets['1-30 days'], 0)


class ExpiredReportTests(TempStorageTestCase):
    """Reports -> "Certificates Expired" lists only certificates whose
    expiry date has already arrived (expiry day included), never ones that
    expire later in the selected period."""

    def make(self, ref, expiry):
        return Certificate.objects.create(
            name=ref, reference_number=ref, category=self.category, branch=self.branch,
            issue_date=date(2020, 1, 1), expiry_date=expiry, alert_days_before=30,
        )

    def test_only_expired_certificates_are_listed(self):
        from unittest import mock

        self.login()
        today = date(2026, 6, 15)
        self.make('PAST', date(2026, 3, 1))
        self.make('TODAY', today)
        self.make('LATER', date(2026, 11, 30))
        self.make('OTHER-YEAR', date(2025, 5, 5))
        Certificate.objects.create(
            name='Deed', reference_number='DEED', category=self.category, branch=self.branch,
            issue_date=date(2020, 1, 1), expiry_date=None, alert_days_before=30,
        )
        with mock.patch('certificates.report_views.timezone.localdate', return_value=today):
            body = self.client.get('/api/reports/expired-list?year=2026').json()
            june = self.client.get('/api/reports/expired-list?year=2026&month=6').json()
            november = self.client.get('/api/reports/expired-list?year=2026&month=11').json()
            pdf = self.client.get('/api/reports/expired-list?year=2026&export=pdf')
        self.assertEqual([c['reference_number'] for c in body['certificates']], ['PAST', 'TODAY'])
        self.assertEqual(body['count'], 2)
        self.assertEqual([c['reference_number'] for c in june['certificates']], ['TODAY'])
        self.assertEqual(november['count'], 0)
        self.assertEqual(pdf.status_code, 200)


class ArabicPdfTests(TempStorageTestCase):
    """PDF reports draw Arabic with joined letters, right-to-left, in an
    Arabic-capable font (Helvetica would print black boxes)."""

    def test_pdf_text_joins_and_reorders_arabic(self):
        from .report_exports import has_arabic, pdf_text

        self.assertEqual(pdf_text('Riyadh HQ'), 'Riyadh HQ')
        self.assertEqual(pdf_text(None), '')
        shaped = pdf_text('فرع جدة')
        self.assertNotEqual(shaped, 'فرع جدة')
        # Joined letters use Arabic Presentation Forms-B (U+FE70-U+FEFF).
        self.assertTrue(any('\ufe70' <= ch <= '\ufeff' for ch in shaped))
        self.assertTrue(has_arabic(shaped))

    def test_pdf_export_with_arabic_branch(self):
        from .report_exports import _pdf_fonts

        self.login()
        branch = Branch.objects.create(name='فرع جدة')
        Certificate.objects.create(
            name='رخصة البلدية', reference_number='AR-1', category=self.category, branch=branch,
            issue_date=date(2026, 1, 1), expiry_date=date(2031, 7, 2), alert_days_before=60,
        )
        response = self.client.get('/api/reports/by-branch?export=pdf')
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.content.startswith(b'%PDF'))
        if (Path(os.environ.get('WINDIR', r'C:\Windows')) / 'Fonts' / 'arial.ttf').is_file():
            self.assertEqual(_pdf_fonts()[0], 'CertiWatchSans')
