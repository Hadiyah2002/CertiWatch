from io import StringIO
from unittest import mock

from django.core.management import call_command
from django.test import TestCase

from accounts.models import User
from certificates.models import EmailRecipient

PASSWORD = 'Strong-Pass-2026!'


class CreateAdminCommandTests(TestCase):
    def run_command(self, answers):
        with mock.patch('builtins.input', side_effect=answers), \
                mock.patch('getpass.getpass', side_effect=[PASSWORD, PASSWORD]):
            call_command('create_admin', stdout=StringIO(), stderr=StringIO())

    def test_first_user_is_also_alert_recipient_by_default(self):
        self.run_command(['Mahmood', 'Mahmood@Example.com', ''])
        user = User.objects.get()
        self.assertEqual(user.email, 'mahmood@example.com')
        self.assertTrue(user.is_superuser)
        recipient = EmailRecipient.objects.get()
        self.assertEqual((recipient.name, recipient.email, recipient.is_active),
                         ('Mahmood', 'mahmood@example.com', True))

    def test_answer_no_creates_user_without_recipient(self):
        self.run_command(['Mahmood', 'mahmood@example.com', 'n'])
        self.assertEqual(User.objects.count(), 1)
        self.assertFalse(EmailRecipient.objects.exists())

    def test_existing_recipient_is_not_duplicated(self):
        EmailRecipient.objects.create(name='Mahmood', email='mahmood@example.com')
        self.run_command(['Mahmood', 'mahmood@example.com', 'y'])
        self.assertEqual(EmailRecipient.objects.count(), 1)
