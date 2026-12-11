from datetime import timedelta

from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone

from certificates.models import (
    Branch,
    Certificate,
    CertificateCategory,
    EmailRecipient,
)


class Command(BaseCommand):
    help = (
        'Load the default branches, categories and alert recipient (Mahmood). '
        'With --demo, also add demo certificates for local testing. Never creates '
        'users or passwords: use `python manage.py create_admin` for that.'
    )

    def add_arguments(self, parser):
        parser.add_argument(
            '--demo',
            action='store_true',
            help='Also create demo certificates (local testing only).',
        )

    @transaction.atomic
    def handle(self, *args, **options):
        today = timezone.localdate()
        branches, categories = self._seed_reference_data()
        if options['demo']:
            self._seed_demo(today, branches, categories)
        self._seed_recipients()
        self.stdout.write(self.style.SUCCESS(
            'Seed complete. Create a login with: python manage.py create_admin'
        ))

    def _seed_reference_data(self):
        # --- Branches ----------------------------------------------------
        branches_data = [
            {'name': 'Head Office (Riyadh)', 'location': 'Riyadh, Saudi Arabia'},
            {'name': 'Jeddah Branch', 'location': 'Jeddah, Saudi Arabia'},
            {'name': 'Dammam Branch', 'location': 'Dammam, Saudi Arabia'},
            {'name': 'Factory Malham', 'location': 'Malham, Saudi Arabia'},
            {'name': 'Khamis Mushait Branch', 'location': 'Khamis Mushait, Saudi Arabia'},
            {'name': 'Madinah Munawwarah Branch', 'location': 'Madinah, Saudi Arabia'},
        ]
        branches = {}
        for data in branches_data:
            branch, _ = Branch.objects.get_or_create(name=data['name'], defaults=data)
            branches[branch.name] = branch
        self.stdout.write(self.style.SUCCESS(f'Branches ready ({len(branches)}).'))

        # --- Categories --------------------------------------------------
        categories_data = [
            {'name': 'Government Certificate', 'description': 'General government-issued certificates.'},
            {'name': 'License', 'description': 'Operating and commercial licenses.'},
            {'name': 'Registration', 'description': 'Company, commercial, or asset registrations.'},
            {'name': 'Permit', 'description': 'Permits authorizing a specific activity.'},
            {'name': 'Municipal Certificate', 'description': 'Certificates issued by local municipalities.'},
            {'name': 'Safety/Compliance Document', 'description': 'Safety, health, and regulatory compliance documents.'},
            {'name': 'Other', 'description': 'Anything not covered by the categories above.'},
            {'name': 'Safety/Compliance', 'description': ''},
            {'name': 'Municipality', 'description': ''},
            {'name': 'Property', 'description': ''},
        ]
        categories = {}
        for data in categories_data:
            cat, _ = CertificateCategory.objects.get_or_create(name=data['name'], defaults=data)
            categories[cat.name] = cat
        self.stdout.write(self.style.SUCCESS(f'Categories ready ({len(categories)}).'))
        return branches, categories

    def _seed_demo(self, today, branches, categories):

        # --- Certificates --------------------------------------------------
        # (name, reference_number, category, branch, issue offset days, expiry offset days, alert_days_before)
        # Offsets are relative to today so the seeded data always lands in
        # a realistic mix of active / expiring_soon / expired, no matter
        # when this command is run.
        #
        # Status (active/expiring_soon/expired) uses THIS certificate's
        # own alert_days_before as its threshold — every certificate can
        # have a different window, and this same value also controls
        # when check_reminders starts sending reminders for it (one
        # unified threshold, not two separate concepts):
        #   - Municipality Operating License (4 days left, 30-day alert),
        #     Import Permit (2 days, 15-day alert), Chamber of Commerce
        #     Membership (50 days, 60-day alert), and Industrial
        #     Operating License (exactly 5 days left with a 7-day alert —
        #     right at its own boundary) all land in expiring_soon.
        #   - Fire Safety Inspection Certificate expires TODAY (offset 0)
        #     — demonstrating that the expiry date itself counts as
        #     expired, not expiring_soon, regardless of alert_days_before.
        certs_data = [
            ('Commercial Registration Certificate', 'CR-1010483920', 'Registration', 'Head Office (Riyadh)', -700, 120, 30),
            ('Municipality Operating License', 'MUN-RUH-2024-0456', 'Municipal Certificate', 'Head Office (Riyadh)', -300, 4, 30),
            ('Civil Defense Safety Certificate', 'CD-RUH-88213', 'Safety/Compliance Document', 'Head Office (Riyadh)', -400, -20, 30),
            ('Chamber of Commerce Membership', 'COC-JED-77341', 'License', 'Jeddah Branch', -200, 50, 60),
            ('Import Permit', 'IMP-2025-009981', 'Permit', 'Jeddah Branch', -150, 2, 15),
            ('Environmental Compliance Certificate', 'ENV-JED-66120', 'Government Certificate', 'Jeddah Branch', -500, -60, 30),
            ('Vehicle Fleet Registration', 'VFR-DMM-334521', 'Registration', 'Dammam Branch', -250, 300, 90),
            ('Fire Safety Inspection Certificate', 'FSI-DMM-2025-112', 'Safety/Compliance Document', 'Dammam Branch', -100, 0, 45),
            ('Zakat & Tax Certificate', 'ZATCA-70012345', 'Government Certificate', 'Dammam Branch', -600, -5, 30),
            ('ISO Quality Management Certificate', 'ISO9001-2023-8834', 'Other', 'Head Office (Riyadh)', -400, 500, 30),
            ('Industrial Operating License', 'IOL-JED-2024-556', 'License', 'Jeddah Branch', -300, 5, 7),
            ('Municipal Building Permit', 'MBP-DMM-2024-9012', 'Municipal Certificate', 'Dammam Branch', -350, 180, 60),
        ]

        created_count = 0
        for name, reference_number, cat_name, branch_name, issue_offset, expiry_offset, alert_days_before in certs_data:
            issue_date = today + timedelta(days=issue_offset)
            expiry_date = today + timedelta(days=expiry_offset)

            cert, created = Certificate.objects.get_or_create(
                name=name,
                branch=branches[branch_name],
                defaults={
                    'reference_number': reference_number,
                    'category': categories[cat_name],
                    'description': f'{name} for {branch_name}.',
                    'issue_date': issue_date,
                    'expiry_date': expiry_date,
                    'alert_days_before': alert_days_before,
                    # status is recalculated from expiry_date in Certificate.save()
                    # regardless of what's passed here.
                },
            )
            if created:
                created_count += 1

        self.stdout.write(self.style.SUCCESS(f'Certificates ready ({created_count} created, {len(certs_data) - created_count} already existed).'))

    def _seed_recipients(self):
        # --- Alert Recipients --------------------------------------------
        # The only default recipient. Every active recipient gets every
        # reminder; the client adds more people on the Alert Recipients page.
        email_recipients_data = [
            {'name': 'Mahmood', 'email': 'gm@arkichem.com'},
        ]
        for data in email_recipients_data:
            EmailRecipient.objects.get_or_create(email=data['email'], defaults=data)
        self.stdout.write(self.style.SUCCESS(f'Email recipients ready ({len(email_recipients_data)}).'))
