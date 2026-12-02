"""
Tests for: Title Case wording, the fixed 7-day alert calendar, run status
files + /api/system-status, lifetime certificates, alert emails with the
document attached, the monthly summary, document download names, renewal
with a new issue date, and the Excel import.

"Today" is always passed in (check_reminders --date) or timezone.localdate
is patched. Emails use the locmem backend; files go to temporary folders.
"""
import io
import shutil
import tempfile
from contextlib import contextmanager
from datetime import date, datetime, timedelta
from io import StringIO
from pathlib import Path
from unittest import mock

from django.core import mail
from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase, override_settings
from django.utils import timezone
from openpyxl import Workbook, load_workbook
from rest_framework.test import APIClient

from accounts.models import User

from . import status_files
from .alerts import label_for, next_alert_date, status_label
from .management.commands import check_reminders as check_reminders_module
from .management.commands.check_reminders import NO_DOCUMENT_NOTE
from .models import Branch, Certificate, CertificateCategory, EmailRecipient, Notification, RenewalRecord, ReminderLog

PDF_BYTES = b'%PDF-1.4\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF\n'


@contextmanager
def on_day(day):
    with mock.patch('django.utils.timezone.localdate', return_value=day):
        yield


def days(start, end):
    d = start
    while d <= end:
        yield d
        d += timedelta(days=1)


@override_settings(EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend')
class AlertTestBase(TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix='certiwatch-alerts-')
        overrides = override_settings(
            DATA_DIR=self.tmp,
            MEDIA_ROOT=f'{self.tmp}/media',
            CACHES={'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache', 'LOCATION': self.tmp}},
        )
        overrides.enable()
        self.addCleanup(overrides.disable)
        self.addCleanup(shutil.rmtree, self.tmp, True)
        cache.clear()
        self.category = CertificateCategory.objects.create(name='Safety')
        self.branch = Branch.objects.create(name='Jeddah')
        self.recipient = EmailRecipient.objects.create(name='Ops', email='ops@example.com', is_active=True)
        self.user = User.objects.create_user(email='admin@example.com', name='Admin', password='x')
        self.client = APIClient()
        self.client.force_authenticate(self.user)
        self._ref = 0

    def make_cert(self, expiry, alert_days_before, name=None, issue=date(2025, 1, 1)):
        self._ref += 1
        with on_day(date(2025, 6, 1)):
            return Certificate.objects.create(
                name=name or f'Cert {self._ref}', reference_number=f'REF-{self._ref}',
                category=self.category, branch=self.branch,
                issue_date=issue, expiry_date=expiry, alert_days_before=alert_days_before,
            )

    def alert_emails(self):
        return [m for m in mail.outbox if m.subject.startswith('CertiWatch Alert')]

    def run_on(self, day, summary=False):
        """check_reminders for `day`; True if an alert email went out."""
        before = len(self.alert_emails())
        call_command('check_reminders', date=day.isoformat(), no_monthly_summary=not summary, stdout=StringIO())
        return len(self.alert_emails()) > before

    def alert_dates(self, start, end, skip=()):
        return [d for d in days(start, end) if d not in skip and self.run_on(d)]

    def api(self, method, url, day, **kwargs):
        with on_day(day):
            return getattr(self.client, method)(url, **kwargs)


class WordingTests(AlertTestBase):
    def test_section1_example(self):
        cert = self.make_cert(date(2026, 12, 20), 5)
        expected = {
            date(2026, 12, 14): ('Expires in 6 Days', Certificate.STATUS_ACTIVE),
            date(2026, 12, 15): ('Expiring Soon in 5 Days', Certificate.STATUS_EXPIRING_SOON),
            date(2026, 12, 19): ('Expires Tomorrow', Certificate.STATUS_EXPIRING_SOON),
            date(2026, 12, 20): ('Expired Today', Certificate.STATUS_EXPIRED),
            date(2026, 12, 21): ('Expired 1 Day Ago', Certificate.STATUS_EXPIRED),
            date(2026, 12, 27): ('Expired 7 Days Ago', Certificate.STATUS_EXPIRED),
        }
        for day, (label, status) in expected.items():
            self.assertEqual(status_label(cert, day), label, day)
            self.assertEqual(cert.live_status(day), status, day)
            body = self.api('get', f'/api/certificates/{cert.id}', day).json()
            self.assertEqual((body['status_text'], body['status']), (label, status), day)

    def test_lifetime_label(self):
        self.assertEqual(label_for(None, 30, date(2026, 1, 1)), 'No Expiry (Lifetime)')


class FixedScheduleTests(AlertTestBase):
    A_EMAILS = [date(2026, 10, 31), date(2026, 11, 7), date(2026, 11, 14), date(2026, 11, 21),
                date(2026, 11, 28), date(2026, 11, 30), date(2026, 12, 7), date(2026, 12, 14)]

    def test_A_daily_runs(self):
        cert = self.make_cert(date(2026, 11, 30), 30)
        sent, seen = [], {}
        for day in days(date(2026, 10, 25), date(2026, 12, 20)):
            if self.run_on(day):
                sent.append(day)
            cert.refresh_from_db()
            seen[day] = (cert.status, status_label(cert, day))
        self.assertEqual(sent, self.A_EMAILS)
        self.assertEqual(seen[date(2026, 10, 30)][0], Certificate.STATUS_ACTIVE)
        self.assertEqual(seen[date(2026, 10, 31)][0], Certificate.STATUS_EXPIRING_SOON)
        self.assertEqual(seen[date(2026, 11, 29)][1], 'Expires Tomorrow')
        self.assertEqual(seen[date(2026, 11, 30)], (Certificate.STATUS_EXPIRED, 'Expired Today'))
        self.assertEqual(seen[date(2026, 12, 7)][1], 'Expired 7 Days Ago')
        # One Notification for the whole cycle.
        self.assertEqual(Notification.objects.filter(certificate=cert).count(), 1)

    def test_B_short_window(self):
        self.make_cert(date(2026, 12, 20), 5)
        sent = self.alert_dates(date(2026, 12, 10), date(2026, 12, 30))
        self.assertEqual(sent, [date(2026, 12, 15), date(2026, 12, 20), date(2026, 12, 27)])
        self.assertNotIn(date(2026, 12, 19), sent)

    def test_C_missed_runs_are_caught_up_once_without_shifting(self):
        self.make_cert(date(2026, 11, 30), 30)
        sent = self.alert_dates(date(2026, 10, 25), date(2026, 11, 21), skip={date(2026, 11, 7)})
        self.assertEqual(sent[:4], [date(2026, 10, 31), date(2026, 11, 8), date(2026, 11, 14), date(2026, 11, 21)])

        self.make_cert(date(2026, 11, 30), 30, name='Second')
        mail.outbox.clear()
        Certificate.objects.filter(name='Cert 1').delete()
        sent = self.alert_dates(
            date(2026, 10, 25), date(2026, 11, 22),
            skip={date(2026, 11, 13), date(2026, 11, 14), date(2026, 11, 15)},
        )
        self.assertEqual(sent, [date(2026, 10, 31), date(2026, 11, 7), date(2026, 11, 16), date(2026, 11, 21)])

    def test_D_two_runs_same_day(self):
        self.make_cert(date(2026, 11, 30), 30)
        self.assertTrue(self.run_on(date(2026, 10, 31)))
        self.assertFalse(self.run_on(date(2026, 10, 31)))
        self.assertEqual(len(self.alert_emails()), 1)

    def test_E_renewal_stops_alerts_and_new_cycle_starts_on_schedule(self):
        cert = self.make_cert(date(2026, 11, 30), 30)
        self.alert_dates(date(2026, 10, 25), date(2026, 11, 20))
        response = self.api('post', '/api/renewals', date(2026, 11, 20), data={
            'certificate': cert.id, 'new_issue_date': '2026-11-20', 'new_expiry_date': '2027-11-30',
        })
        self.assertEqual(response.status_code, 201, response.content)
        self.assertEqual(self.alert_dates(date(2026, 11, 21), date(2026, 12, 31)), [])
        self.assertFalse(self.run_on(date(2027, 10, 30)))
        self.assertTrue(self.run_on(date(2027, 10, 31)))

    def test_F_smtp_failure_then_success_same_day(self):
        self.make_cert(date(2026, 11, 30), 30)
        self.run_on(date(2026, 10, 31))
        real_send = check_reminders_module.send_alert_email
        calls = {'n': 0}

        def flaky(*args, **kwargs):
            calls['n'] += 1
            if calls['n'] == 1:  # 08:00 run: SMTP down
                return [('ops@example.com', OSError('connection refused'))]
            return real_send(*args, **kwargs)

        with mock.patch.object(check_reminders_module, 'send_alert_email', side_effect=flaky):
            self.assertFalse(self.run_on(date(2026, 11, 7)))
            self.assertEqual(status_files.read_status(status_files.REMINDERS_LAST_RUN)['failed'], 1)
            self.assertTrue(self.run_on(date(2026, 11, 7)))   # 10:00 run
            self.assertFalse(self.run_on(date(2026, 11, 7)))  # 12:00 run: nothing
        on_day_7 = [m for m in self.alert_emails()[1:]]
        self.assertEqual(len(on_day_7), 1)
        log = ReminderLog.objects.get(channel='email')
        self.assertEqual(timezone.localtime(log.last_sent_at).date(), date(2026, 11, 7))
        self.assertEqual(status_files.read_status(status_files.REMINDERS_LAST_RUN)['failed'], 0)

    def test_next_alert_date(self):
        cert = self.make_cert(date(2026, 11, 30), 30)
        self.assertIsNone(next_alert_date(cert, date(2026, 10, 1)))  # Active, outside window
        self.assertEqual(next_alert_date(cert, date(2026, 10, 31)), date(2026, 10, 31))  # due now
        self.run_on(date(2026, 10, 31))
        self.assertEqual(next_alert_date(cert, date(2026, 11, 2)), date(2026, 11, 7))
        self.run_on(date(2026, 11, 28))
        self.assertEqual(next_alert_date(cert, date(2026, 11, 29)), date(2026, 11, 30))  # Expired phase starts
        body = self.api('get', f'/api/certificates/{cert.id}', date(2026, 11, 29)).json()
        self.assertEqual(body['next_alert_date'], '2026-11-30')
        lifetime = self.make_cert(None, 30)
        self.assertIsNone(next_alert_date(lifetime, date(2026, 11, 29)))


class StatusAndHealthTests(AlertTestBase):
    def test_reminders_last_run_file(self):
        self.make_cert(date(2026, 11, 30), 30)
        self.run_on(date(2026, 10, 31))
        data = status_files.read_status(status_files.REMINDERS_LAST_RUN)
        self.assertEqual(data['run_date'], '2026-10-31')
        self.assertEqual((data['certificates_alerting'], data['sent'], data['failed'], data['recipients']), (1, 2, 0, 1))
        self.assertIn('run_at', data)

    def test_system_status(self):
        self.client.force_authenticate(None)
        self.assertIn(self.client.get('/api/system-status').status_code, (401, 403))
        self.client.force_authenticate(self.user)

        body = self.client.get('/api/system-status').json()
        self.assertFalse(body['ok'])
        self.assertIn('Reminders have not run in the last 26 hours', body['warnings'])
        self.assertIn('No backup in the last 2 days', body['warnings'])

        call_command('check_reminders', no_monthly_summary=True, stdout=StringIO())
        status_files.write_status(status_files.BACKUP_LAST_RUN, {'run_at': timezone.now().isoformat(), 'ok': True})
        body = self.client.get('/api/system-status').json()
        self.assertEqual(body['warnings'], [])
        self.assertTrue(body['ok'])
        self.assertEqual(body['active_recipients'], 1)

        data = status_files.read_status(status_files.REMINDERS_LAST_RUN)
        data['failed'] = 2
        data['run_at'] = (timezone.now() - timedelta(hours=27)).isoformat()
        status_files.write_status(status_files.REMINDERS_LAST_RUN, data)
        status_files.write_status(status_files.BACKUP_LAST_RUN, {
            'run_at': (timezone.now() - timedelta(days=3)).isoformat(), 'ok': True,
        })
        self.recipient.delete()
        warnings = self.client.get('/api/system-status').json()['warnings']
        self.assertEqual(set(warnings), {
            'Reminders have not run in the last 26 hours', 'Some emails failed on the last run',
            'No alert recipients', 'No backup in the last 2 days',
        })


class LifetimeTests(AlertTestBase):
    def form(self, **overrides):
        data = {
            'name': 'Commercial Registration', 'reference_number': 'CR-1', 'category_id': self.category.id,
            'branch_id': self.branch.id, 'issue_date': '2020-01-01', 'expiry_date': '', 'alert_days_before': 30,
        }
        data.update(overrides)
        return data

    def test_create_and_edit_lifetime(self):
        response = self.client.post('/api/certificates', self.form(), format='multipart')
        self.assertEqual(response.status_code, 201, response.content)
        body = response.json()
        self.assertIsNone(body['expiry_date'])
        self.assertTrue(body['is_lifetime'])
        self.assertEqual((body['status'], body['status_text']), ('active', 'No Expiry (Lifetime)'))
        self.assertIsNone(body['days_until_expiry'])
        self.assertIsNone(body['next_alert_date'])

        # Expiring certificate edited into a lifetime one: alerts and panel entry go away.
        cert = self.make_cert(date(2026, 11, 30), 30)
        self.run_on(date(2026, 11, 1))
        self.assertTrue(Notification.objects.filter(certificate=cert).exists())
        response = self.api('patch', f'/api/certificates/{cert.id}', date(2026, 11, 1),
                            data={'expiry_date': ''}, format='multipart')
        self.assertEqual(response.status_code, 200, response.content)
        cert.refresh_from_db()
        self.assertIsNone(cert.expiry_date)
        self.assertEqual(cert.status, Certificate.STATUS_ACTIVE)
        self.assertFalse(Notification.objects.filter(certificate=cert).exists())

        # And back to a dated certificate.
        response = self.client.patch(f'/api/certificates/{cert.id}', {'expiry_date': '2030-01-01'}, format='json')
        self.assertEqual(response.json()['expiry_date'], '2030-01-01')

    def test_expiry_date_must_be_sent_on_create(self):
        data = self.form()
        del data['expiry_date']
        self.assertEqual(self.client.post('/api/certificates', data, format='multipart').status_code, 400)

    def test_excluded_from_alerts_charts_and_sorted_last(self):
        lifetime = self.make_cert(None, 30, name='Lifetime one')
        self.make_cert(date(2026, 11, 30), 30, name='Dated one')
        for day in (date(2026, 10, 31), date(2026, 11, 30), date(2027, 6, 1)):
            self.run_on(day)
        self.assertFalse(any('Lifetime one' in m.subject for m in mail.outbox))
        self.assertFalse(Notification.objects.filter(certificate=lifetime).exists())

        stats = self.api('get', '/api/dashboard/stats', date(2026, 11, 1)).json()
        self.assertEqual(stats['totals']['total'], 2)
        self.assertEqual(stats['totals']['active'], 1)  # the lifetime one
        self.assertEqual(sum(b['count'] for b in stats['expiry_buckets']), 1)

        names = [c['name'] for c in self.api('get', '/api/certificates', date(2026, 11, 1)).json()['results']]
        self.assertEqual(names, ['Dated one', 'Lifetime one'])

        by_branch = self.api('get', '/api/reports/by-branch', date(2026, 11, 1)).json()
        self.assertEqual((by_branch[0]['total'], by_branch[0]['active']), (2, 1))
        months = self.api('get', '/api/reports/expiring-by-month?year=2026', date(2026, 11, 1)).json()['months']
        self.assertEqual(sum(m['count'] for m in months), 1)

    def test_exports_show_lifetime_and_dmy_dates(self):
        self.make_cert(None, 30, name='Lifetime one')
        self.make_cert(date(2026, 11, 30), 30, name='Dated one')
        response = self.api('get', '/api/reports/certificates?export=xlsx', date(2026, 11, 1))
        self.assertEqual(response.status_code, 200)
        rows = list(load_workbook(io.BytesIO(response.content)).active.iter_rows(values_only=True))
        header = rows[0]
        by_name = {row[0]: dict(zip(header, row)) for row in rows[1:]}
        self.assertEqual(by_name['Lifetime one']['Expiry Date'], 'Lifetime')
        self.assertEqual(by_name['Lifetime one']['Status'], 'No Expiry (Lifetime)')
        self.assertEqual(by_name['Dated one']['Expiry Date'], '30/11/2026')
        self.assertEqual(by_name['Dated one']['Status'], 'Expiring Soon in 29 Days')
        pdf = self.api('get', '/api/reports/certificates?export=pdf', date(2026, 11, 1))
        self.assertEqual(pdf['Content-Type'], 'application/pdf')

    def test_lifetime_cannot_be_renewed(self):
        cert = self.make_cert(None, 30)
        response = self.client.post('/api/renewals', {
            'certificate': cert.id, 'new_issue_date': '2026-01-01', 'new_expiry_date': '2030-01-01',
        })
        self.assertEqual(response.status_code, 400)
        self.assertIn("can't be renewed", response.json()['detail'])


class AlertEmailTests(AlertTestBase):
    def with_document(self, cert, content=PDF_BYTES, name='scan.pdf'):
        cert.attached_file.save(name, SimpleUploadedFile(name, content), save=True)
        return cert

    def test_subject_headline_table_and_attachment(self):
        cert = self.with_document(self.make_cert(date(2026, 11, 30), 15, name='Civil Defense'))
        self.assertTrue(self.run_on(date(2026, 11, 15)))
        message = self.alert_emails()[-1]
        self.assertEqual(message.subject, 'CertiWatch Alert: Civil Defense - Expiring Soon in 15 Days')
        html = message.alternatives[0][0]
        self.assertIn('font-size:22px', html)
        self.assertIn('>Expiring Soon in 15 Days</h1>', html)
        self.assertIn('#d97706', html)  # amber
        for text in ('Issue Date', '01/01/2025', 'Expiry Date', '30/11/2026', 'Alert Starts', '15/11/2026'):
            self.assertIn(text, html)
            self.assertIn(text, message.body)
        self.assertIn('The certificate document is attached to this email.', message.body)
        self.assertNotIn('View certificate', html)
        self.assertNotIn('http', message.body)
        self.assertEqual(message.attachments, [('Civil Defense.pdf', PDF_BYTES, 'application/pdf')])

        self.assertTrue(self.run_on(date(2026, 11, 30)))
        expired = self.alert_emails()[-1]
        self.assertEqual(expired.subject, 'CertiWatch Alert: Civil Defense - Expired Today')
        self.assertIn('#dc2626', expired.alternatives[0][0])  # red

    def test_document_read_once_per_certificate(self):
        EmailRecipient.objects.create(name='Two', email='two@example.com')
        self.with_document(self.make_cert(date(2026, 11, 30), 15))
        with mock.patch.object(check_reminders_module, 'read_attachment',
                               wraps=check_reminders_module.read_attachment) as reader:
            self.run_on(date(2026, 11, 15))
        self.assertEqual(reader.call_count, 1)
        self.assertEqual(len(self.alert_emails()), 2)
        self.assertTrue(all(m.attachments for m in self.alert_emails()))

    def test_arabic_attachment_name(self):
        self.with_document(self.make_cert(date(2026, 11, 30), 15, name='رخصة الدفاع المدني: جدة'))
        self.run_on(date(2026, 11, 15))
        self.assertEqual(self.alert_emails()[-1].attachments[0][0], 'رخصة الدفاع المدني جدة.pdf')

    def test_missing_document_still_sends(self):
        no_doc = self.make_cert(date(2026, 11, 30), 15, name='No doc')
        gone = self.with_document(self.make_cert(date(2026, 11, 30), 15, name='Gone'))
        gone.attached_file.storage.delete(gone.attached_file.name)
        with self.assertLogs('certiwatch.documents', level='WARNING') as logs:
            self.run_on(date(2026, 11, 15))
        self.assertEqual(len(logs.records), 2)
        for message in self.alert_emails():
            self.assertEqual(message.attachments, [])
            self.assertIn(NO_DOCUMENT_NOTE, message.body)
            self.assertIn(NO_DOCUMENT_NOTE, message.alternatives[0][0])
        self.assertEqual(ReminderLog.objects.filter(channel='email').count(), 2)
        self.assertTrue(no_doc)

    def test_monthly_summary_once_per_month(self):
        self.make_cert(date(2026, 12, 20), 30, name='Soon')
        self.make_cert(date(2026, 11, 1), 30, name='Old')
        self.make_cert(None, 30, name='Forever')

        def summaries():
            return [m for m in mail.outbox if m.subject.startswith('CertiWatch Monthly Summary')]

        self.run_on(date(2026, 12, 1), summary=True)
        self.run_on(date(2026, 12, 1), summary=True)
        self.run_on(date(2026, 12, 15), summary=True)
        self.assertEqual(len(summaries()), 1)
        message = summaries()[0]
        self.assertEqual(message.subject, 'CertiWatch Monthly Summary - December 2026')
        self.assertIn('This monthly email confirms that CertiWatch alerts are working.', message.body)
        self.assertIn('Soon | Jeddah | 20/12/2026 | Expiring Soon in 19 Days', message.body)
        self.assertIn('Old | Jeddah | 01/11/2026 | Expired 30 Days Ago', message.body)
        self.assertNotIn('Forever |', message.body)
        self.assertEqual(message.attachments, [])

        self.run_on(date(2027, 1, 3), summary=True)
        self.assertEqual(len(summaries()), 2)
        self.assertEqual(summaries()[1].subject, 'CertiWatch Monthly Summary - January 2027')

        call_command('send_monthly_summary', '--force', date='2027-01-05', stdout=StringIO())
        self.assertEqual(len(summaries()), 3)
        state = status_files.read_status(status_files.MONTHLY_SUMMARY)
        self.assertEqual(state['month'], '2027-01')
        self.assertEqual(self.client.get('/api/system-status').json()['last_monthly_summary_month'], '2027-01')


class RenewalTests(AlertTestBase):
    def setUp(self):
        super().setUp()
        self.cert = self.make_cert(date(2026, 12, 31), 30, issue=date(2024, 1, 1))

    def renew(self, issue, expiry, **extra):
        return self.api('post', '/api/renewals', date(2026, 12, 1), data={
            'certificate': self.cert.id, 'new_issue_date': issue, 'new_expiry_date': expiry, **extra,
        })

    def test_rules(self):
        cases = [
            (None, '2027-12-31', 'Please enter the new issue date.'),
            ('2027-12-31', '2027-12-31', 'The new issue date must be before the new expiry date.'),
            ('2023-12-31', '2027-12-31', "The new issue date can't be before the current issue date (01/01/2024)."),
            ('2026-12-01', '2026-12-31', 'The new expiry date must be after the current expiry date (31/12/2026).'),
        ]
        for issue, expiry, message in cases:
            data = {'certificate': self.cert.id, 'new_expiry_date': expiry}
            if issue:
                data['new_issue_date'] = issue
            response = self.api('post', '/api/renewals', date(2026, 12, 1), data=data)
            self.assertEqual(response.status_code, 400, (issue, expiry))
            self.assertEqual(response.json()['detail'], message)
        self.assertFalse(RenewalRecord.objects.exists())

    def test_success_updates_issue_date_and_history(self):
        self.assertEqual(self.renew('2026-12-01', '2027-12-31').status_code, 201)
        self.cert.refresh_from_db()
        self.assertEqual((self.cert.issue_date, self.cert.expiry_date), (date(2026, 12, 1), date(2027, 12, 31)))
        record = self.client.get(f'/api/renewals?certificate={self.cert.id}').json()['results'][0]
        self.assertEqual(
            (record['previous_issue_date'], record['new_issue_date'], record['previous_expiry_date'], record['new_expiry_date']),
            ('2024-01-01', '2026-12-01', '2026-12-31', '2027-12-31'),
        )
        # Same issue date as before is allowed.
        self.assertEqual(self.renew('2026-12-01', '2028-12-31').status_code, 201)

    def test_previous_document_download_name(self):
        self.cert.attached_file.save('old.pdf', SimpleUploadedFile('old.pdf', PDF_BYTES), save=True)
        renewal_id = self.renew('2026-12-01', '2027-12-31').json()['id']
        response = self.client.get(f'/api/renewals/{renewal_id}/document')
        self.assertIn('filename="Cert 1 (previous until 31-12-2026).pdf"', response['Content-Disposition'])


HEADERS = ['Certificate Name*', 'Reference Number*', 'Category*', 'Branch*', 'Branch Location',
           'Issue Date* (dd/mm/yyyy)', 'Expiry Date (dd/mm/yyyy or Lifetime)', 'Alert Days Before',
           'Description', 'Document File Name']


class ImportTests(AlertTestBase):
    def setUp(self):
        super().setUp()
        self.docs = Path(self.tmp) / 'documents'
        self.docs.mkdir()
        (self.docs / 'good.pdf').write_bytes(PDF_BYTES)
        (self.docs / 'fake.pdf').write_bytes(b'not a pdf at all')

    def workbook(self, rows, name='certs.xlsx'):
        wb = Workbook()
        ws = wb.active
        ws.title = 'Certificates'
        ws.append(HEADERS)
        for row in rows:
            ws.append(row)
        path = Path(self.tmp) / name
        wb.save(path)
        return str(path)

    def run_import(self, path, **options):
        out, err = StringIO(), StringIO()
        call_command('import_certificates', path, documents=str(self.docs), stdout=out, stderr=err, **options)
        return out.getvalue(), err.getvalue()

    def import_fails(self, path, **options):
        err = StringIO()
        with self.assertRaises(CommandError):
            call_command('import_certificates', path, documents=str(self.docs), stdout=StringIO(), stderr=err, **options)
        return err.getvalue()

    GOOD = [
        ['Civil Defense', 'CD-1', 'Safety', 'Jeddah', '', '25/08/2026', '2/7/2031', 60, '', 'good.pdf'],
        ['رخصة البلدية', 'MUN-1', 'بلدية', 'الرياض', 'Riyadh', '01/01/2020', 'Lifetime', '', 'Arabic', ''],
        ['Fire Permit', 'FP-1', 'permits', 'JEDDAH', '', '1/2/2025', '28/02/2027', 30, '', ''],
    ]

    def test_valid_file(self):
        out, _ = self.run_import(self.workbook(self.GOOD))
        self.assertIn('Imported 3 certificate(s).', out)
        self.assertIn('The next reminder run will send alerts for', out)
        civil = Certificate.objects.get(reference_number='CD-1')
        self.assertEqual((civil.issue_date, civil.expiry_date), (date(2026, 8, 25), date(2031, 7, 2)))
        self.assertEqual(civil.alert_days_before, 60)
        self.assertTrue(civil.attached_file.storage.exists(civil.attached_file.name))
        arabic = Certificate.objects.get(reference_number='MUN-1')
        self.assertEqual((arabic.name, arabic.branch.name, arabic.category.name), ('رخصة البلدية', 'الرياض', 'بلدية'))
        self.assertIsNone(arabic.expiry_date)
        self.assertEqual(arabic.alert_days_before, 30)  # default
        fire = Certificate.objects.get(reference_number='FP-1')
        self.assertEqual(fire.issue_date, date(2025, 2, 1))
        self.assertEqual(fire.branch, civil.branch)  # "JEDDAH" matched "Jeddah"
        self.assertEqual(Branch.objects.count(), 2)
        self.assertEqual(mail.outbox, [])
        self.assertFalse(Notification.objects.exists())

    def test_dry_run_prints_rows_and_imports_nothing(self):
        out, _ = self.run_import(self.workbook(self.GOOD), dry_run=True)
        self.assertIn(
            'Row 2: Civil Defense | Jeddah | issued 25 August 2026 | expires 02 July 2031 | alert 60 days | Active', out
        )
        self.assertIn('Row 3: رخصة البلدية | الرياض | issued 01 January 2020 | expires never (Lifetime)', out)
        self.assertFalse(Certificate.objects.exists())

    def test_every_error_type_is_reported_and_nothing_imported(self):
        self.make_cert(date(2030, 1, 1), 30)  # REF-1 already exists
        rows = [
            ['', 'E-1', 'Safety', 'Jeddah', '', '01/01/2025', '01/01/2030', 30, '', ''],
            ['Bad date', 'E-2', 'Safety', 'Jeddah', '', '2025-01-01', '01/01/2030', 30, '', ''],
            ['Not real', 'E-3', 'Safety', 'Jeddah', '', '31/02/2025', '01/01/2030', 30, '', ''],
            ['Backwards', 'E-4', 'Safety', 'Jeddah', '', '01/01/2030', '01/01/2025', 30, '', ''],
            ['Dup A', 'DUP', 'Safety', 'Jeddah', '', '01/01/2025', '01/01/2030', 30, '', ''],
            ['Dup B', 'dup', 'Safety', 'Jeddah', '', '01/01/2025', '01/01/2030', 30, '', ''],
            ['Exists', 'ref-1', 'Safety', 'Jeddah', '', '01/01/2025', '01/01/2030', 30, '', ''],
            ['Negative', 'E-5', 'Safety', 'Jeddah', '', '01/01/2025', '01/01/2030', -5, '', ''],
            ['No file', 'E-6', 'Safety', 'Jeddah', '', '01/01/2025', '01/01/2030', 30, '', 'missing.pdf'],
            ['Fake file', 'E-7', 'Safety', 'Jeddah', '', '01/01/2025', '01/01/2030', 30, '', 'fake.pdf'],
            ['No expiry', 'E-8', 'Safety', 'Jeddah', '', '01/01/2025', '', 30, '', ''],
            ['Good one', 'G-1', 'Safety', 'Jeddah', '', '01/01/2025', '01/01/2030', 30, '', 'good.pdf'],
        ]
        err = self.import_fails(self.workbook(rows))
        for expected in (
            'Row 2: Certificate Name is required.',
            'Row 3: Issue Date "2025-01-01" is not in day/month/year format',
            'Row 4: Issue Date "31/02/2025" is not a real date',
            'Row 5: Expiry Date must be after the Issue Date.',
            'Row 7: Reference Number "dup" is also used in row 6.',
            'Row 8: Reference Number "ref-1" already exists',
            'Row 9: Alert Days Before "-5" must be a whole number',
            'Row 10: Document "missing.pdf" was not found',
            'Row 11: Document "fake.pdf": This file is not a valid PDF document.',
            'Row 12: Expiry Date is empty.',
        ):
            self.assertIn(expected, err)
        self.assertNotIn('Row 13', err)
        self.assertEqual(Certificate.objects.count(), 1)  # only the pre-existing one
        self.assertFalse((Path(self.tmp) / 'media').exists() and any((Path(self.tmp) / 'media').rglob('*.pdf')))

    def test_all_or_nothing(self):
        rows = [self.GOOD[0], ['Broken', 'B-1', 'Safety', 'Jeddah', '', 'yesterday', '01/01/2030', 30, '', '']]
        self.import_fails(self.workbook(rows))
        self.assertFalse(Certificate.objects.exists())

    def test_skip_existing(self):
        self.run_import(self.workbook(self.GOOD[:1]))
        out, _ = self.run_import(self.workbook(self.GOOD, name='again.xlsx'), skip_existing=True)
        self.assertIn('Row 2: skipped, Reference Number "CD-1" already exists.', out)
        self.assertIn('Imported 2 certificate(s).', out)
        self.assertEqual(Certificate.objects.count(), 3)

    def test_excel_date_cells_are_accepted_and_reported(self):
        rows = [['Excel dates', 'XD-1', 'Safety', 'Jeddah', '', datetime(2026, 8, 25), datetime(2031, 7, 2), 60, '', '']]
        out, _ = self.run_import(self.workbook(rows), dry_run=True)
        self.assertIn('Row 2: Issue Date was an Excel date cell (not text), read as 25 August 2026', out)
        self.assertIn('expires 02 July 2031', out)

    def test_template_example_row_is_skipped(self):
        template = Path(__file__).resolve().parents[2] / 'deploy' / 'import' / 'certificates_template.xlsx'
        self.assertTrue(template.exists())
        out, _ = self.run_import(str(template), dry_run=True)
        self.assertIn('example row skipped', out)
        self.assertIn('No certificates to import.', out)
