from django.core.management.base import BaseCommand

from certificates.models import Certificate, RenewalRecord


class Command(BaseCommand):
    help = (
        'Lists certificates and renewal history entries whose document file is '
        'recorded in the database but missing on disk. Exit code 1 if any are missing.'
    )

    def handle(self, *args, **options):
        missing = []
        checked = 0

        for cert in Certificate.objects.exclude(attached_file='').exclude(attached_file__isnull=True).order_by('id'):
            checked += 1
            if not cert.attached_file.storage.exists(cert.attached_file.name):
                missing.append(
                    f'Certificate #{cert.pk} "{cert.name}" (ref {cert.reference_number}): {cert.attached_file.name}'
                )

        renewals = (
            RenewalRecord.objects.exclude(previous_attached_file='')
            .exclude(previous_attached_file__isnull=True)
            .select_related('certificate')
            .order_by('id')
        )
        for renewal in renewals:
            checked += 1
            field = renewal.previous_attached_file
            if not field.storage.exists(field.name):
                missing.append(
                    f'Renewal #{renewal.pk} of certificate #{renewal.certificate_id} '
                    f'"{renewal.certificate.name}" (previous document): {field.name}'
                )

        if not missing:
            self.stdout.write(self.style.SUCCESS(f'All {checked} document file(s) are present.'))
            return

        self.stdout.write(self.style.ERROR(f'{len(missing)} of {checked} document file(s) are missing:'))
        for line in missing:
            self.stdout.write(f'  - {line}')
        self.stdout.write(
            'Copy the media folder into place (see DEPLOYMENT.md), or re-upload these documents via Edit.'
        )
        raise SystemExit(1)
