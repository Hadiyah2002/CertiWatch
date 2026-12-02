"""
Shared PDF/Excel export helpers for the Reports page. Every report view
builds a plain (headers, rows) table and hands it to one of these two
functions rather than each view reinventing file generation.

reportlab is used for PDF (not weasyprint) specifically because it's
pure Python with no system-level dependencies (no Cairo/Pango/GTK), so
it installs cleanly on Windows via pip with nothing extra to configure
— important since this app is developed and run locally on Windows.

Arabic in PDFs: reportlab's built-in Helvetica has no Arabic letters
(they print as black boxes) and reportlab does not join Arabic letters or
lay them out right-to-left. So the PDF uses a Windows TrueType font that
has Arabic (Arial, Tahoma or Segoe UI, all standard on Windows), and every
piece of text containing Arabic is first joined (arabic_reshaper) and put
in visual right-to-left order (python-bidi). Excel needs none of this.
"""
import io
import logging
import os
import re
from pathlib import Path
from xml.sax.saxutils import escape

import arabic_reshaper
from bidi import get_display
from django.http import HttpResponse
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill
from openpyxl.utils import get_column_letter
from reportlab.lib import colors
from reportlab.lib.pagesizes import landscape, letter
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

logger = logging.getLogger('certiwatch.reports')

BRAND_GREEN = '0B4D3B'

# Arabic letters, presentation forms and Arabic supplements.
ARABIC_RE = re.compile('[\u0600-\u06FF\u0750-\u077F\u08A0-\u08FF\uFB50-\uFDFF\uFE70-\uFEFF]')

# (regular, bold) font files to try, in order. CERTIWATCH_PDF_FONT /
# CERTIWATCH_PDF_FONT_BOLD in .env can point at another .ttf if needed.
_WINDOWS_FONTS = Path(os.environ.get('WINDIR', r'C:\Windows')) / 'Fonts'
_FONT_CANDIDATES = [
    ('arial.ttf', 'arialbd.ttf'),
    ('tahoma.ttf', 'tahomabd.ttf'),
    ('segoeui.ttf', 'segoeuib.ttf'),
]
_fonts = None  # (regular name, bold name), resolved once


def _pdf_fonts():
    """Register an Arabic-capable TrueType font once and return the
    (regular, bold) font names. Falls back to Helvetica (Arabic then shows
    as boxes, but the export still works) if no such font is found."""
    global _fonts
    if _fonts is not None:
        return _fonts
    candidates = []
    custom = os.environ.get('CERTIWATCH_PDF_FONT', '').strip()
    if custom:
        candidates.append((Path(custom), Path(os.environ.get('CERTIWATCH_PDF_FONT_BOLD', '').strip() or custom)))
    candidates += [(_WINDOWS_FONTS / regular, _WINDOWS_FONTS / bold) for regular, bold in _FONT_CANDIDATES]
    for regular, bold in candidates:
        if not regular.is_file():
            continue
        try:
            pdfmetrics.registerFont(TTFont('CertiWatchSans', str(regular)))
            bold_path = bold if bold.is_file() else regular
            pdfmetrics.registerFont(TTFont('CertiWatchSans-Bold', str(bold_path)))
            _fonts = ('CertiWatchSans', 'CertiWatchSans-Bold')
            return _fonts
        except Exception as exc:  # a damaged or unsupported font file
            logger.warning('Could not use PDF font %s: %s', regular, exc)
    logger.warning('No Arabic-capable font found for PDF exports; Arabic text will not display in PDFs.')
    _fonts = ('Helvetica', 'Helvetica-Bold')
    return _fonts


def has_arabic(value):
    return bool(ARABIC_RE.search(str(value)))


def pdf_text(value):
    """Text as it must be drawn in the PDF: Arabic joined and in
    right-to-left visual order; anything else unchanged."""
    text = '' if value is None else str(value)
    if not has_arabic(text):
        return text
    return get_display(arabic_reshaper.reshape(text))


def build_xlsx_response(filename, title, headers, rows):
    """rows is a list of lists/tuples, same length/order as headers."""
    wb = Workbook()
    ws = wb.active
    ws.title = title[:31] if title else 'Report'  # Excel sheet name limit

    ws.append(headers)
    header_fill = PatternFill(start_color=BRAND_GREEN, end_color=BRAND_GREEN, fill_type='solid')
    for cell in ws[1]:
        cell.font = Font(bold=True, color='FFFFFF')
        cell.fill = header_fill

    for row in rows:
        ws.append(list(row))

    # Rough auto-width based on the longest value seen in each column.
    for col_idx, header in enumerate(headers, start=1):
        max_len = len(str(header))
        for row in rows:
            if col_idx - 1 < len(row):
                max_len = max(max_len, len(str(row[col_idx - 1])))
        ws.column_dimensions[get_column_letter(col_idx)].width = min(max_len + 4, 50)

    buffer = io.BytesIO()
    wb.save(buffer)
    buffer.seek(0)

    response = HttpResponse(
        buffer.read(),
        content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
    )
    response['Content-Disposition'] = f'attachment; filename="{filename}"'
    return response


def build_pdf_response(filename, title, headers, rows, subtitle=None):
    buffer = io.BytesIO()
    doc = SimpleDocTemplate(
        buffer,
        pagesize=landscape(letter),
        topMargin=36, bottomMargin=36, leftMargin=36, rightMargin=36,
    )
    styles = getSampleStyleSheet()
    regular, bold = _pdf_fonts()
    styles['Title'].fontName = bold
    styles['Normal'].fontName = regular

    # Paragraph text is markup, so escape &, < and > after shaping.
    elements = [Paragraph(escape(pdf_text(title)), styles['Title'])]
    if subtitle:
        elements.append(Paragraph(escape(pdf_text(subtitle)), styles['Normal']))
    elements.append(Spacer(1, 16))

    table_data = [[pdf_text(h) for h in headers]] + [[pdf_text(cell) for cell in row] for row in rows]
    table_style = [
        ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor(f'#{BRAND_GREEN}')),
        ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
        ('FONTNAME', (0, 0), (-1, -1), regular),
        ('FONTNAME', (0, 0), (-1, 0), bold),
        ('FONTSIZE', (0, 0), (-1, -1), 9),
        ('GRID', (0, 0), (-1, -1), 0.5, colors.HexColor('#D1D5DB')),
        ('ROWBACKGROUNDS', (0, 1), (-1, -1), [colors.white, colors.HexColor('#F3F4F6')]),
        ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
        ('TOPPADDING', (0, 0), (-1, -1), 6),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 6),
        ('LEFTPADDING', (0, 0), (-1, -1), 8),
    ]
    # Arabic reads right-to-left, so its cells are right-aligned.
    for row_idx, row in enumerate(rows, start=1):
        for col_idx, cell in enumerate(row):
            if has_arabic(cell):
                table_style.append(('ALIGN', (col_idx, row_idx), (col_idx, row_idx), 'RIGHT'))
    table = Table(table_data, repeatRows=1)
    table.setStyle(TableStyle(table_style))
    elements.append(table)

    if not rows:
        elements.append(Spacer(1, 12))
        elements.append(Paragraph('No data for this report.', styles['Normal']))

    doc.build(elements)
    pdf_bytes = buffer.getvalue()
    buffer.close()

    response = HttpResponse(pdf_bytes, content_type='application/pdf')
    response['Content-Disposition'] = f'attachment; filename="{filename}"'
    return response
