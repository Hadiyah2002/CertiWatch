from django.core.management.base import BaseCommand, CommandError
from django.utils.dateparse import parse_date

from certificates.models import Certificate


class Command(BaseCommand):
    help = "Recalculate every certificate's stored status for today (Asia/Riyadh). check_reminders also does this first."

    def add_arguments(self, parser):
        parser.add_argument('--date', help='Run as if today were this date (YYYY-MM-DD). For testing.')

    def handle(self, *args, **options):
        today = None
        if options.get('date'):
            today = parse_date(options['date'])
            if today is None:
                raise CommandError('--date must be in YYYY-MM-DD format.')
        changed = Certificate.refresh_statuses(today)
        self.stdout.write(self.style.SUCCESS(f'{changed} certificate status(es) updated.'))
