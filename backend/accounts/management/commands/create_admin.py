import getpass

from django.contrib.auth import password_validation
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError
from django.core.validators import validate_email

from accounts.models import User
from certificates.models import EmailRecipient


class Command(BaseCommand):
    help = ('Create a CertiWatch user (with Django admin access). Asks for name, email and password, '
            'and whether this person should also receive the alert emails.')

    def handle(self, *args, **options):
        try:
            name = self._ask('Name: ')
            email = self._ask('Email: ').strip().lower()
            try:
                validate_email(email)
            except ValidationError:
                raise CommandError(f'"{email}" is not a valid email address.')
            if User.objects.filter(email__iexact=email).exists():
                raise CommandError(f'A user with the email {email} already exists.')

            while True:
                password = getpass.getpass('Password: ')
                if password != getpass.getpass('Password (again): '):
                    self.stderr.write('Passwords do not match. Try again.')
                    continue
                try:
                    password_validation.validate_password(password, User(email=email, name=name))
                except ValidationError as exc:
                    self.stderr.write(' '.join(exc.messages))
                    continue
                break
            add_recipient = self._ask_yes_no('Also send the alert emails to this person? [Y/n]: ')
        except (KeyboardInterrupt, EOFError):
            raise CommandError('Cancelled.')

        User.objects.create_superuser(email=email, password=password, name=name)
        self.stdout.write(self.style.SUCCESS(f'User {email} created. You can now sign in at http://localhost:3000.'))
        if add_recipient:
            recipient, created = EmailRecipient.objects.get_or_create(
                email__iexact=email, defaults={'email': email, 'name': name, 'is_active': True})
            if created:
                self.stdout.write(self.style.SUCCESS(f'{email} added to Alert Recipients.'))
            else:
                self.stdout.write(f'{email} is already on Alert Recipients.')

    def _ask(self, prompt):
        while True:
            value = input(prompt).strip()
            if value:
                return value
            self.stderr.write('This is required.')

    def _ask_yes_no(self, prompt):
        while True:
            value = input(prompt).strip().lower()
            if value in ('', 'y', 'yes'):
                return True
            if value in ('n', 'no'):
                return False
            self.stderr.write('Please answer y or n.')
