from django.core.management.base import BaseCommand, CommandError
from django.utils.dateparse import parse_date

from certificates.monthly_summary import send_monthly_summary


class Command(BaseCommand):
    help = (
        "Send the 'CertiWatch Monthly Summary' email to all active alert recipients, if this "
        "month's hasn't been sent yet. check_reminders does this automatically; use --force "
        'to send it again now (e.g. to test email delivery).'
    )

    def add_arguments(self, parser):
        parser.add_argument('--force', action='store_true', help="Send even if this month's summary was already sent.")
        parser.add_argument('--date', help='Run as if today were this date (YYYY-MM-DD). For testing.')

    def handle(self, *args, **options):
        today = None
        if options.get('date'):
            today = parse_date(options['date'])
            if today is None:
                raise CommandError('--date must be in YYYY-MM-DD format.')

        result = send_monthly_summary(today=today, force=options['force'])
        for email, error in result['results']:
            if error is None:
                self.stdout.write(self.style.SUCCESS(f'Sent to {email}'))
            else:
                self.stdout.write(self.style.ERROR(f'FAILED for {email}: {type(error).__name__}: {error}'))
        if result['sent']:
            self.stdout.write(self.style.SUCCESS(f"Monthly summary for {result['month']} sent."))
        elif result['reason'] == 'already sent':
            self.stdout.write(f"The summary for {result['month']} was already sent. Use --force to send it again.")
        else:
            raise CommandError(f"Monthly summary not sent: {result['reason']}.")
