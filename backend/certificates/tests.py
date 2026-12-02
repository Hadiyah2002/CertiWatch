"""
Alert lifecycle tests. "Today" is always passed in explicitly (check_reminders
--date, refresh_statuses(today), ensure_statuses_fresh(today)), or, for API
calls, django.utils.timezone.localdate is patched to a fixed date. Nothing
here depends on the real current date.

Test names start with the scenario letter (A-G) from the spec.
"""
import shutil
import tempfile
from contextlib import contextmanager
from datetime import date, timedelta
from io import StringIO
from unittest import mock

from django.core import mail
from django.core.cache import cache
from django.core.management import call_command
from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from accounts.models import User

from .alerts import ensure_statuses_fresh, label_for
from .models import Branch, Certificate, CertificateCategory, EmailRecipient, Notification, ReminderLog

EXPIRY = date(2026, 12, 31)


@contextmanager
def on_day(day):
    """Make timezone.localdate() (used by the API, save() and serializers) return `day`."""
    with mock.patch('django.utils.timezone.localdate', return_value=day):
        yield


def days(start, end):
    d = start
    while d <= end:
        yield d
        d += timedelta(days=1)


@override_settings(EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend')
class LifecycleTestBase(TestCase):
    def setUp(self):
        # Status files (reminders_last_run.json...) go to a temporary folder.
        tmp = tempfile.mkdtemp(prefix='certiwatch-lifecycle-')
        overrides = override_settings(DATA_DIR=tmp)
        overrides.enable()
        self.addCleanup(overrides.disable)
        self.addCleanup(shutil.rmtree, tmp, True)
        cache.clear()
        self.category = CertificateCategory.objects.create(name='Municipal')
        self.branch = Branch.objects.create(name='Riyadh HQ')
        EmailRecipient.objects.create(name='Ops', email='ops@example.com', is_active=True)
        self.user = User.objects.create_user(email='admin@example.com', name='Admin', password='x')
        self.client = APIClient()
        self.client.force_authenticate(self.user)
        self._ref = 0

    def make_cert(self, alert_days_before, expiry=EXPIRY, created_on=date(2026, 1, 1)):
        self._ref += 1
        with on_day(created_on):
            return Certificate.objects.create(
                name=f'Cert {self._ref}', reference_number=f'REF-{self._ref}',
                category=self.category, branch=self.branch,
                issue_date=date(2025, 1, 1), expiry_date=expiry, alert_days_before=alert_days_before,
            )

    def run_on(self, day):
        """Run check_reminders for `day`; return True if an alert email went out."""
        before = len(mail.outbox)
        call_command('check_reminders', date=day.isoformat(), no_monthly_summary=True, stdout=StringIO())
        return len(mail.outbox) > before

    def alert_dates(self, start, end):
        return [d for d in days(start, end) if self.run_on(d)]

    def status_of(self, cert):
        cert.refresh_from_db()
        return cert.status

    def panel(self, day):
        with on_day(day):
            return self.client.get('/api/notifications').json()['results']

    def status_text(self, cert, day):
        entries = [n for n in self.panel(day) if n['certificate']['id'] == cert.id]
        self.assertEqual(len(entries), 1)
        return entries[0]['certificate']['status_text']

    def renew(self, cert, day, new_expiry):
        with on_day(day):
            response = self.client.post('/api/renewals', {
                'certificate': cert.id, 'new_issue_date': day.isoformat(), 'new_expiry_date': new_expiry.isoformat(),
            })
        self.assertEqual(response.status_code, 201, response.content)
        cert.refresh_from_db()

    def notification(self, cert):
        rows = list(Notification.objects.filter(certificate=cert))
        self.assertLessEqual(len(rows), 1, 'more than one Notification row for a certificate')
        return rows[0] if rows else None


class LifecycleTests(LifecycleTestBase):
    def test_A_main_lifecycle(self):
        cert = self.make_cert(30)

        # 2026-11-30: still Active, nothing sent.
        self.assertFalse(self.run_on(date(2026, 11, 30)))
        self.assertEqual(self.status_of(cert), Certificate.STATUS_ACTIVE)
        self.assertIsNone(self.notification(cert))

        # 2026-12-01: Expiring Soon + first email + first notification.
        self.assertTrue(self.run_on(date(2026, 12, 1)))
        self.assertEqual(self.status_of(cert), Certificate.STATUS_EXPIRING_SOON)
        self.assertFalse(self.notification(cert).is_read)
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].subject, 'CertiWatch Alert: Cert 1 - Expiring Soon in 30 Days')

        Notification.objects.filter(certificate=cert).update(is_read=True)

        # 12-02 .. 12-07: nothing new.
        self.assertEqual(self.alert_dates(date(2026, 12, 2), date(2026, 12, 7)), [])
        self.assertTrue(self.notification(cert).is_read)

        # 12-08: second alert, notification unread again, still one row.
        self.assertTrue(self.run_on(date(2026, 12, 8)))
        self.assertFalse(self.notification(cert).is_read)
        self.assertEqual(Notification.objects.filter(certificate=cert).count(), 1)

        # Weekly repeats, then the expiry day override on 12-31.
        self.assertEqual(
            self.alert_dates(date(2026, 12, 9), date(2026, 12, 31)),
            [date(2026, 12, 15), date(2026, 12, 22), date(2026, 12, 29), date(2026, 12, 31)],
        )
        self.assertEqual(self.status_of(cert), Certificate.STATUS_EXPIRED)
        self.assertEqual(self.status_text(cert, date(2026, 12, 31)), 'Expired Today')
        self.assertEqual(mail.outbox[-1].subject, 'CertiWatch Alert: Cert 1 - Expired Today')

        self.assertFalse(self.run_on(date(2027, 1, 1)))
        self.assertEqual(self.status_text(cert, date(2027, 1, 1)), 'Expired 1 Day Ago')
        self.assertFalse(self.run_on(date(2027, 1, 2)))
        self.assertEqual(self.status_text(cert, date(2027, 1, 2)), 'Expired 2 Days Ago')
        self.assertEqual(self.alert_dates(date(2027, 1, 3), date(2027, 1, 7)), [date(2027, 1, 7)])
        self.assertEqual(Notification.objects.filter(certificate=cert).count(), 1)

        # Renew while Expired -> Active, gone from the panel, logs cleared.
        self.renew(cert, date(2027, 1, 7), date(2027, 12, 31))
        self.assertEqual(cert.status, Certificate.STATUS_ACTIVE)
        self.assertEqual(self.panel(date(2027, 1, 7)), [])
        self.assertIsNone(self.notification(cert))
        self.assertFalse(ReminderLog.objects.filter(certificate=cert).exists())
        self.assertFalse(self.run_on(date(2027, 1, 8)))

        # Re-enters the window: fresh first alert as Expiring Soon.
        self.assertFalse(self.run_on(date(2027, 11, 30)))
        self.assertTrue(self.run_on(date(2027, 12, 1)))
        self.assertEqual(self.status_of(cert), Certificate.STATUS_EXPIRING_SOON)
        self.assertEqual(len(self.panel(date(2027, 12, 1))), 1)

        # Renew again -> Active, gone from the panel.
        self.renew(cert, date(2027, 12, 1), date(2028, 12, 31))
        self.assertEqual(cert.status, Certificate.STATUS_ACTIVE)
        self.assertEqual(self.panel(date(2027, 12, 1)), [])
        self.assertFalse(ReminderLog.objects.filter(certificate=cert).exists())

    def test_B_renewal_still_inside_window(self):
        cert = self.make_cert(30)
        self.alert_dates(date(2026, 12, 1), date(2027, 1, 2))
        self.assertEqual(self.status_of(cert), Certificate.STATUS_EXPIRED)
        Notification.objects.filter(certificate=cert).update(is_read=True)
        emails_before = len(mail.outbox)

        # Renew to 18 days ahead: still within alert_days_before=30.
        self.renew(cert, date(2027, 1, 2), date(2027, 1, 20))
        self.assertEqual(cert.status, Certificate.STATUS_EXPIRING_SOON)
        self.assertEqual(len(self.panel(date(2027, 1, 2))), 1)
        self.assertFalse(ReminderLog.objects.filter(certificate=cert).exists())

        # Next run: brand-new first alert, notification unread again.
        self.assertTrue(self.run_on(date(2027, 1, 2)))
        self.assertEqual(len(mail.outbox), emails_before + 1)
        self.assertEqual(mail.outbox[-1].subject, 'CertiWatch Alert: Cert 1 - Expiring Soon in 18 Days')
        self.assertFalse(self.notification(cert).is_read)
        self.assertEqual(self.status_text(cert, date(2027, 1, 2)), 'Expiring Soon in 18 Days')
        # Then the fixed calendar of the new cycle: it started on 21/12/2026
        # (20/01/2027 - 30 days), so alert days are 28/12, 04/01, 11/01, 18/01.
        self.assertEqual(self.alert_dates(date(2027, 1, 3), date(2027, 1, 9)), [date(2027, 1, 4)])

    def test_B_edit_expiry_date_resets_cycle(self):
        cert = self.make_cert(30)
        self.run_on(date(2026, 12, 1))
        with on_day(date(2026, 12, 1)):
            response = self.client.patch(f'/api/certificates/{cert.id}', {'expiry_date': '2027-06-30'}, format='json')
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.json()['status'], Certificate.STATUS_ACTIVE)
        self.assertIsNone(self.notification(cert))
        self.assertFalse(ReminderLog.objects.filter(certificate=cert).exists())

    def test_C_alert_days_before_6(self):
        cert = self.make_cert(6)
        self.assertEqual(
            self.alert_dates(date(2026, 12, 20), date(2027, 1, 10)),
            [date(2026, 12, 25), date(2026, 12, 31), date(2027, 1, 7)],
        )
        self.assertEqual(self.status_of(cert), Certificate.STATUS_EXPIRED)

    def test_C_alert_days_before_1(self):
        cert = self.make_cert(1)
        self.assertEqual(self.alert_dates(date(2026, 12, 20), date(2026, 12, 30)), [date(2026, 12, 30)])
        self.assertEqual(self.status_of(cert), Certificate.STATUS_EXPIRING_SOON)
        self.assertEqual(self.alert_dates(date(2026, 12, 31), date(2027, 1, 10)), [date(2026, 12, 31), date(2027, 1, 7)])
        self.assertEqual(self.status_of(cert), Certificate.STATUS_EXPIRED)

    def test_C_alert_days_before_0(self):
        cert = self.make_cert(0)
        for d in days(date(2026, 12, 20), date(2026, 12, 30)):
            self.assertFalse(self.run_on(d))
            self.assertEqual(self.status_of(cert), Certificate.STATUS_ACTIVE)
        self.assertEqual(self.alert_dates(date(2026, 12, 31), date(2027, 1, 10)), [date(2026, 12, 31), date(2027, 1, 7)])
        self.assertEqual(self.status_of(cert), Certificate.STATUS_EXPIRED)

    def test_D_override_survives_earlier_status_refresh(self):
        cert = self.make_cert(30)
        self.alert_dates(date(2026, 12, 1), date(2026, 12, 30))  # last weekly alert 12-29
        # Someone opens the app on the expiry day before the scheduled run.
        self.assertEqual(ensure_statuses_fresh(date(2026, 12, 31)), 1)
        self.assertEqual(self.status_of(cert), Certificate.STATUS_EXPIRED)
        self.assertTrue(self.run_on(date(2026, 12, 31)))
        self.assertEqual(mail.outbox[-1].subject, 'CertiWatch Alert: Cert 1 - Expired Today')
        self.assertFalse(self.notification(cert).is_read)

    def test_E_wording(self):
        expiry = date(2026, 12, 31)
        self.assertEqual(label_for(expiry, 30, date(2026, 12, 26)), 'Expiring Soon in 5 Days')
        self.assertEqual(label_for(expiry, 30, date(2026, 12, 29)), 'Expiring Soon in 2 Days')
        self.assertEqual(label_for(expiry, 30, date(2026, 12, 30)), 'Expires Tomorrow')
        self.assertEqual(label_for(expiry, 30, date(2026, 12, 31)), 'Expired Today')
        self.assertEqual(label_for(expiry, 30, date(2027, 1, 1)), 'Expired 1 Day Ago')
        self.assertEqual(label_for(expiry, 30, date(2027, 1, 2)), 'Expired 2 Days Ago')
        self.assertEqual(label_for(expiry, 30, date(2027, 1, 10)), 'Expired 10 Days Ago')
        self.assertEqual(label_for(expiry, 3, date(2026, 12, 26)), 'Expires in 5 Days')
        self.assertEqual(label_for(None, 30, date(2026, 12, 26)), 'No Expiry (Lifetime)')

    def test_F_panel_excludes_active(self):
        today = date(2026, 12, 1)
        active = self.make_cert(30, expiry=date(2027, 6, 1), created_on=today)
        expiring = self.make_cert(30, expiry=date(2026, 12, 10), created_on=today)
        # A leftover notification for an Active certificate must stay hidden.
        Notification.objects.create(certificate=active, message='stale')
        Notification.objects.create(certificate=expiring, message='x')

        ids = [n['certificate']['id'] for n in self.panel(today)]
        self.assertEqual(ids, [expiring.id])
        with on_day(today):
            self.assertEqual(self.client.get('/api/notifications/unread-count').json()['count'], 1)
            summary = self.client.get('/api/notifications/summary').json()
        self.assertEqual(summary, {'unread': 1, 'expiring_soon': 1, 'expired': 0})

    def test_G_ensure_statuses_fresh_once_per_day(self):
        cert = self.make_cert(30)
        day = date(2026, 12, 5)
        Certificate.objects.filter(pk=cert.pk).update(status=Certificate.STATUS_ACTIVE)
        self.assertEqual(ensure_statuses_fresh(day), 1)
        self.assertEqual(self.status_of(cert), Certificate.STATUS_EXPIRING_SOON)

        # Same day again: no refresh, the (deliberately) stale value stays.
        Certificate.objects.filter(pk=cert.pk).update(status=Certificate.STATUS_ACTIVE)
        self.assertIsNone(ensure_statuses_fresh(day))
        self.assertEqual(self.status_of(cert), Certificate.STATUS_ACTIVE)

        # Next day: refreshes again.
        self.assertEqual(ensure_statuses_fresh(day + timedelta(days=1)), 1)
        self.assertEqual(self.status_of(cert), Certificate.STATUS_EXPIRING_SOON)
