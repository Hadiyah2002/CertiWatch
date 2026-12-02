"""
python manage.py import_certificates <file.xlsx> --documents <folder> [--dry-run] [--skip-existing]

Loads certificates from the Excel template (deploy/import/certificates_template.xlsx).
All rows are checked first with the same rules as the website. If ANY row has
a problem, every problem is printed ("Row 7: ...") and NOTHING is imported.
The import itself sends no emails and creates no notifications.
"""
import re
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path

from django.core.files import File
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone
from openpyxl import load_workbook
from rest_framework import serializers

from certificates.alerts import format_long
from certificates.documents import validate_document
from certificates.models import Branch, Certificate, CertificateCategory

SHEET_NAME = 'Certificates'
DATE_RE = re.compile(r'^(\d{1,2})/(\d{1,2})/(\d{4})$')

# Normalised header text -> field. Headers may carry "*" and "(...)" hints.
COLUMNS = {
    'certificate name': 'name',
    'reference number': 'reference_number',
    'category': 'category',
    'branch': 'branch',
    'branch location': 'branch_location',
    'issue date': 'issue_date',
    'expiry date': 'expiry_date',
    'alert days before': 'alert_days_before',
    'description': 'description',
    'document file name': 'document',
}
REQUIRED = {'name': 'Certificate Name', 'reference_number': 'Reference Number', 'category': 'Category',
            'branch': 'Branch', 'issue_date': 'Issue Date'}


@dataclass
class Row:
    number: int
    name: str = ''
    reference_number: str = ''
    category: str = ''
    branch: str = ''
    branch_location: str = ''
    issue_date: date = None
    expiry_date: date = None  # None = lifetime
    alert_days_before: int = 30
    description: str = ''
    document_path: Path = None
    errors: list = field(default_factory=list)


def normalise_header(value):
    text = re.sub(r'\(.*?\)', '', str(value or '')).replace('*', '')
    return ' '.join(text.lower().split())


def cell_text(value):
    """Cell value as trimmed text; whole numbers without '.0'."""
    if value is None:
        return ''
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value).strip()


class Command(BaseCommand):
    help = 'Import certificates from the CertiWatch Excel template. Nothing is imported if any row has an error.'

    def add_arguments(self, parser):
        parser.add_argument('file', help='The filled-in Excel file (.xlsx).')
        parser.add_argument('--documents', help='Folder with the document files named in "Document File Name".')
        parser.add_argument('--dry-run', action='store_true', help='Only check the file and print every row; import nothing.')
        parser.add_argument('--skip-existing', action='store_true',
                            help='Skip rows whose Reference Number already exists (instead of an error).')

    # ------------------------------------------------------------------ parsing

    def parse_date(self, value, label, row, notes, allow_lifetime=False):
        if isinstance(value, datetime):
            value = value.date()
        if isinstance(value, date):
            notes.append(
                f'Row {row.number}: {label} was an Excel date cell (not text), read as {format_long(value)}. '
                'Please check it.'
            )
            return value
        text = cell_text(value)
        if allow_lifetime and text.lower() == 'lifetime':
            return None
        if not text:
            if allow_lifetime:
                row.errors.append(f'{label} is empty. Enter a date (dd/mm/yyyy) or the word Lifetime.')
            else:
                row.errors.append(f'{label} is required.')
            return None
        match = DATE_RE.match(text)
        if not match:
            hint = ' or the word Lifetime' if allow_lifetime else ''
            row.errors.append(f'{label} "{text}" is not in day/month/year format (dd/mm/yyyy){hint}.')
            return None
        day, month, year = (int(part) for part in match.groups())
        try:
            return date(year, month, day)
        except ValueError:
            row.errors.append(f'{label} "{text}" is not a real date (day/month/year).')
            return None

    def read_rows(self, path, documents_dir, notes):
        try:
            workbook = load_workbook(path, data_only=True)
        except (OSError, ValueError, KeyError) as exc:
            raise CommandError(f'Could not open {path}: {exc}')
        if SHEET_NAME not in workbook.sheetnames:
            raise CommandError(f'The workbook has no sheet named "{SHEET_NAME}".')
        sheet = workbook[SHEET_NAME]

        header_cells = next(sheet.iter_rows(min_row=1, max_row=1, values_only=True), ())
        positions = {}
        for index, header in enumerate(header_cells):
            key = COLUMNS.get(normalise_header(header))
            if key:
                positions[key] = index
        missing = [title for key, title in REQUIRED.items() if key not in positions]
        if 'expiry_date' not in positions:
            missing.append('Expiry Date')
        if missing:
            raise CommandError(f'Missing column(s) in row 1: {", ".join(missing)}.')

        rows = []
        for number, values in enumerate(sheet.iter_rows(min_row=2, values_only=True), start=2):
            def get(key):
                position = positions.get(key)
                return values[position] if position is not None and position < len(values) else None

            if all(cell_text(v) == '' for v in values):
                continue
            row = Row(number=number)
            row.name = cell_text(get('name'))
            row.reference_number = cell_text(get('reference_number'))
            if row.reference_number.upper().startswith('EXAMPLE'):
                notes.append(f'Row {number}: example row skipped.')
                continue
            row.category = cell_text(get('category'))
            row.branch = cell_text(get('branch'))
            row.branch_location = cell_text(get('branch_location'))
            row.description = cell_text(get('description'))

            for key in ('name', 'reference_number', 'category', 'branch'):
                if not getattr(row, key):
                    row.errors.append(f'{REQUIRED[key]} is required.')
            if len(row.name) > 255:
                row.errors.append('Certificate Name is longer than 255 characters.')
            if len(row.reference_number) > 100:
                row.errors.append('Reference Number is longer than 100 characters.')

            row.issue_date = self.parse_date(get('issue_date'), 'Issue Date', row, notes)
            row.expiry_date = self.parse_date(get('expiry_date'), 'Expiry Date', row, notes, allow_lifetime=True)
            if row.issue_date and row.expiry_date and row.expiry_date <= row.issue_date:
                row.errors.append('Expiry Date must be after the Issue Date.')

            alert_text = cell_text(get('alert_days_before'))
            if alert_text:
                try:
                    row.alert_days_before = int(alert_text)
                    if row.alert_days_before < 0:
                        raise ValueError
                except ValueError:
                    row.errors.append(f'Alert Days Before "{alert_text}" must be a whole number, 0 or more.')

            document = cell_text(get('document'))
            if document:
                self.check_document(row, document, documents_dir)
            rows.append(row)
        return rows

    def check_document(self, row, name, documents_dir):
        if documents_dir is None:
            row.errors.append(f'Document "{name}" is listed but no --documents folder was given.')
            return
        path = (documents_dir / name).resolve()
        if documents_dir.resolve() not in path.parents:
            row.errors.append(f'Document "{name}" must be inside the documents folder.')
            return
        if not path.is_file():
            row.errors.append(f'Document "{name}" was not found in {documents_dir}.')
            return
        try:
            with open(path, 'rb') as handle:
                validate_document(File(handle, name=path.name))
        except serializers.ValidationError as exc:
            row.errors.append(f'Document "{name}": ' + ' '.join(str(m) for m in exc.detail))
            return
        row.document_path = path

    def check_references(self, rows, skip_existing):
        seen = {}
        skipped = []
        for row in rows:
            ref = row.reference_number
            if not ref:
                continue
            key = ref.lower()
            if key in seen:
                row.errors.append(f'Reference Number "{ref}" is also used in row {seen[key]}.')
                continue
            seen[key] = row.number
            if Certificate.objects.filter(reference_number__iexact=ref).exists():
                if skip_existing:
                    skipped.append(row)
                else:
                    row.errors.append(
                        f'Reference Number "{ref}" already exists in CertiWatch (use --skip-existing to skip it).'
                    )
        return skipped

    # ------------------------------------------------------------------ main

    def handle(self, *args, **options):
        path = Path(options['file'])
        if not path.is_file():
            raise CommandError(f'File not found: {path}')
        documents_dir = Path(options['documents']) if options.get('documents') else None
        if documents_dir is not None and not documents_dir.is_dir():
            raise CommandError(f'Documents folder not found: {documents_dir}')

        notes = []
        rows = self.read_rows(path, documents_dir, notes)
        skipped = self.check_references(rows, options['skip_existing'])
        skipped_numbers = {row.number for row in skipped}
        to_import = [row for row in rows if row.number not in skipped_numbers]

        for note in notes:
            self.stdout.write(self.style.WARNING(note))
        for row in skipped:
            self.stdout.write(f'Row {row.number}: skipped, Reference Number "{row.reference_number}" already exists.')

        errors = [f'Row {row.number}: {message}' for row in rows for message in row.errors]
        if errors:
            for line in errors:
                self.stderr.write(self.style.ERROR(line))
            raise CommandError(f'{len(errors)} problem(s) found. Nothing was imported. Fix the file and run again.')
        if not to_import:
            self.stdout.write('No certificates to import.')
            return

        today = timezone.localdate()
        if options['dry_run']:
            for row in to_import:
                expires = format_long(row.expiry_date) if row.expiry_date else 'never (Lifetime)'
                status = dict(Certificate.STATUS_CHOICES)[
                    Certificate.compute_auto_status(row.expiry_date, row.alert_days_before, today)
                ]
                document = f' | document {row.document_path.name}' if row.document_path else ''
                self.stdout.write(
                    f'Row {row.number}: {row.name} | {row.branch} | issued {format_long(row.issue_date)} | '
                    f'expires {expires} | alert {row.alert_days_before} days | {status}{document}'
                )
            self.stdout.write(self.style.SUCCESS(
                f'Dry run OK: {len(to_import)} certificate(s) would be imported. Nothing was changed.'
            ))
            return

        created = self.import_rows(to_import)
        Certificate.refresh_statuses(today)

        counts = {key: 0 for key, _ in Certificate.STATUS_CHOICES}
        for cert in Certificate.objects.filter(pk__in=[c.pk for c in created]):
            counts[cert.status] += 1
        self.stdout.write(self.style.SUCCESS(f'Imported {len(created)} certificate(s).'))
        for key, label in Certificate.STATUS_CHOICES:
            self.stdout.write(f'  {label}: {counts[key]}')
        alerting = counts[Certificate.STATUS_EXPIRING_SOON] + counts[Certificate.STATUS_EXPIRED]
        self.stdout.write(
            f'The next reminder run will send alerts for {alerting} certificates that are already '
            'Expiring Soon or Expired.'
        )

    def import_rows(self, rows):
        """All rows in one transaction; documents saved through the FileField.
        If anything fails, the database is rolled back and saved files removed."""
        saved_files = []
        created = []
        branches = {}
        categories = {}
        try:
            with transaction.atomic():
                for row in rows:
                    branch = branches.get(row.branch.lower())
                    if branch is None:
                        branch = Branch.objects.filter(name__iexact=row.branch).first() or Branch.objects.create(
                            name=row.branch, location=row.branch_location
                        )
                        branches[row.branch.lower()] = branch
                    category = categories.get(row.category.lower())
                    if category is None:
                        category = (
                            CertificateCategory.objects.filter(name__iexact=row.category).first()
                            or CertificateCategory.objects.create(name=row.category)
                        )
                        categories[row.category.lower()] = category

                    cert = Certificate.objects.create(
                        name=row.name, reference_number=row.reference_number, category=category, branch=branch,
                        description=row.description, issue_date=row.issue_date, expiry_date=row.expiry_date,
                        alert_days_before=row.alert_days_before,
                    )
                    if row.document_path:
                        with open(row.document_path, 'rb') as handle:
                            cert.attached_file.save(row.document_path.name, File(handle), save=True)
                        saved_files.append((cert.attached_file.storage, cert.attached_file.name))
                    created.append(cert)
        except Exception:
            for storage, name in saved_files:
                try:
                    storage.delete(name)
                except OSError:
                    pass
            raise
        return created
