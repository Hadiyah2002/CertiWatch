"""
Rebuilds certificates_template.xlsx (the Excel template for
`manage.py import_certificates`). Run with the backend's Python:

    backend\\.venv\\Scripts\\python.exe deploy\\import\\make_template.py
"""
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

OUT = Path(__file__).with_name('certificates_template.xlsx')

HEADERS = [
    ('Certificate Name*', 34),
    ('Reference Number*', 22),
    ('Category*', 22),
    ('Branch*', 22),
    ('Branch Location', 22),
    ('Issue Date* (dd/mm/yyyy)', 24),
    ('Expiry Date (dd/mm/yyyy or Lifetime)', 32),
    ('Alert Days Before', 18),
    ('Description', 34),
    ('Document File Name', 30),
]
EXAMPLE = [
    'Civil Defense Safety Certificate', 'EXAMPLE-001', 'Safety/Compliance Document', 'Jeddah Branch',
    'Jeddah, Saudi Arabia', '25/08/2026', '02/07/2031', 60, 'Example row - delete it (it is skipped anyway).',
    'civil-defense-jeddah.pdf',
]
DATE_COLUMNS = (6, 7)  # Issue Date, Expiry Date: stored as TEXT, never as Excel dates

INSTRUCTIONS = [
    'How to fill in the Certificates sheet',
    '',
    '1. One row per certificate. Row 1 (the titles) must stay as it is.',
    '2. Columns marked * must be filled in.',
    '3. DATES ARE DAY/MONTH/YEAR: write 02/07/2031 for 2 July 2031 (never month/day/year).',
    '   The date columns are formatted as text so Excel does not change them. 2/7/2031 also works.',
    '4. Expiry Date: write the date, or the word Lifetime for a certificate that never expires.',
    '5. Alert Days Before: how many days before the expiry date the reminders start.',
    '   Leave it empty for 30 days. Government licences usually need 60-90 days.',
    '6. Category and Branch: use the same spelling for the same one. New ones are created automatically.',
    '7. Reference Number must be different for every certificate.',
    '8. Document File Name: the exact file name (for example licence.pdf) of the scanned document',
    '   in the documents folder. PDF, JPG or PNG only. Leave it empty if there is no document.',
    '9. The grey example row (Reference Number EXAMPLE-001) is ignored. You can delete it.',
    '',
    'Before importing, CertiWatch checks every row. If any row has a problem, it lists all',
    'problems with their row numbers and imports nothing, so you can fix the file and try again.',
]


def main():
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = 'Certificates'

    header_fill = PatternFill(start_color='0B4D3B', end_color='0B4D3B', fill_type='solid')
    example_fill = PatternFill(start_color='D9D9D9', end_color='D9D9D9', fill_type='solid')

    for col, (title, width) in enumerate(HEADERS, start=1):
        cell = sheet.cell(row=1, column=col, value=title)
        cell.font = Font(bold=True, color='FFFFFF')
        cell.fill = header_fill
        cell.alignment = Alignment(vertical='center', wrap_text=True)
        sheet.column_dimensions[get_column_letter(col)].width = width
    sheet.row_dimensions[1].height = 32
    sheet.freeze_panes = 'A2'

    for col, value in enumerate(EXAMPLE, start=1):
        cell = sheet.cell(row=2, column=col, value=value)
        cell.fill = example_fill
        cell.font = Font(italic=True, color='555555')

    # Text format for the whole of both date columns (rows 2-1000).
    for col in DATE_COLUMNS:
        for row in range(2, 1001):
            sheet.cell(row=row, column=col).number_format = '@'

    info = workbook.create_sheet('Instructions')
    info.column_dimensions['A'].width = 110
    for row, line in enumerate(INSTRUCTIONS, start=1):
        cell = info.cell(row=row, column=1, value=line)
        if row == 1:
            cell.font = Font(bold=True, size=14)
        elif 'DAY/MONTH/YEAR' in line:
            cell.font = Font(bold=True, color='C00000')

    workbook.save(OUT)
    print(f'Wrote {OUT}')


if __name__ == '__main__':
    main()
