from io import StringIO

from django.core.management import call_command
from django.test import TestCase

from certificates.models import Branch, Certificate, CertificateCategory, EmailRecipient


class SeedDataTests(TestCase):
    def seed(self, *args):
        call_command('seed_data', *args, stdout=StringIO())

    def test_default_seed_has_reference_data_and_only_mahmood(self):
        self.seed()
        self.assertEqual(Branch.objects.count(), 6)
        self.assertEqual(CertificateCategory.objects.count(), 10)
        self.assertEqual(Certificate.objects.count(), 0)
        self.assertEqual(list(EmailRecipient.objects.values_list('name', 'email', 'is_active')),
                         [('Mahmood', 'gm@arkichem.com', True)])

    def test_seed_twice_creates_no_duplicates(self):
        self.seed()
        self.seed()
        self.assertEqual(Branch.objects.count(), 6)
        self.assertEqual(CertificateCategory.objects.count(), 10)
        self.assertEqual(EmailRecipient.objects.count(), 1)

    def test_demo_adds_certificates(self):
        self.seed('--demo')
        self.assertGreater(Certificate.objects.count(), 0)
        self.assertEqual(EmailRecipient.objects.count(), 1)
