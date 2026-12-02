"""
Certificate / renewal documents: upload validation, serving through
logged-in-only API endpoints, and file clean-up.

Files live in MEDIA_ROOT (DATA_DIR/media) and are never served at a public
/media/ URL.
"""
import logging
import mimetypes
import os
import unicodedata
from urllib.parse import quote

from django.conf import settings
from django.db import transaction
from django.http import FileResponse
from PIL import Image, UnidentifiedImageError
from rest_framework import serializers, status
from rest_framework.response import Response

logger = logging.getLogger('certiwatch.documents')

ALLOWED_EXTENSIONS = ('pdf', 'jpg', 'jpeg', 'png')
IMAGE_FORMATS = {'jpg': 'JPEG', 'jpeg': 'JPEG', 'png': 'PNG'}
MISSING_FILE_MESSAGE = 'The document file is missing on the server. Please upload it again via Edit.'


def file_extension(name):
    return os.path.splitext(name or '')[1].lower().lstrip('.')


def validate_document(upload):
    """Raise serializers.ValidationError unless `upload` is a real PDF/JPG/PNG
    within the size limit. Leaves the file position at 0."""
    ext = file_extension(upload.name)
    if ext not in ALLOWED_EXTENSIONS:
        raise serializers.ValidationError('Only PDF, JPG, JPEG and PNG files can be uploaded.')

    max_mb = settings.CERTIWATCH_MAX_UPLOAD_MB
    if upload.size > max_mb * 1024 * 1024:
        raise serializers.ValidationError(f'The file is too large. The maximum size is {max_mb} MB.')
    if upload.size == 0:
        raise serializers.ValidationError('The file is empty.')

    upload.seek(0)
    try:
        if ext == 'pdf':
            if not upload.read(5).startswith(b'%PDF'):
                raise serializers.ValidationError('This file is not a valid PDF document.')
        else:
            try:
                with Image.open(upload) as image:
                    detected = image.format
                    image.verify()
            except (UnidentifiedImageError, OSError, SyntaxError, ValueError):
                raise serializers.ValidationError('This file is not a valid JPG or PNG image.')
            if detected != IMAGE_FORMATS[ext]:
                raise serializers.ValidationError(
                    f'This file is not a valid {ext.upper()} image (its content is {detected or "unknown"}).'
                )
    finally:
        upload.seek(0)
    return upload


WINDOWS_FORBIDDEN = '\\/:*?"<>|'
MAX_NAME_LENGTH = 120


def safe_filename(base, stored_name):
    """'<base>.<ext>' that Windows accepts: forbidden characters (\\ / : * ? " < > |)
    and control characters removed, trimmed, at most 120 characters before
    the extension. Arabic and other letters are kept."""
    ext = file_extension(stored_name) or 'bin'
    cleaned = ''.join(
        ch for ch in (base or '') if ch not in WINDOWS_FORBIDDEN and unicodedata.category(ch)[0] != 'C'
    )
    cleaned = ' '.join(cleaned.split())[:MAX_NAME_LENGTH].strip().rstrip('.').strip()
    return f'{cleaned or "document"}.{ext}'


def ascii_fallback(filename):
    """Plain-ASCII version of a filename for old clients ("document.pdf" if
    nothing ASCII is left, e.g. an all-Arabic name)."""
    base, dot, ext = filename.rpartition('.')
    ascii_base = unicodedata.normalize('NFKD', base).encode('ascii', 'ignore').decode('ascii')
    ascii_base = ' '.join(ascii_base.replace('"', '').split()).strip(' .')
    return f'{ascii_base or "document"}{dot}{ext}'


def content_disposition(filename, disposition='inline'):
    """RFC 5987/6266 header: ASCII fallback filename= plus filename*=UTF-8''..."""
    return (
        f'{disposition}; filename="{ascii_fallback(filename)}"; '
        f"filename*=UTF-8''{quote(filename, safe='')}"
    )


def certificate_download_name(certificate, stored_name):
    return safe_filename(certificate.name, stored_name)


def renewal_download_name(renewal, stored_name):
    # dd-mm-yyyy here only because "/" is not allowed in Windows file names.
    until = renewal.previous_expiry_date.strftime('%d-%m-%Y')
    return safe_filename(f'{renewal.certificate.name} (previous until {until})', stored_name)


def document_response(field_file, download_name, owner_label):
    """Inline FileResponse for a stored document, or a friendly 404 JSON
    if the database has a path but the file is gone. `download_name` is
    the name the browser shows/saves (files on disk keep random names)."""
    if not field_file or not field_file.name:
        return Response({'detail': 'No document has been uploaded.'}, status=status.HTTP_404_NOT_FOUND)

    storage = field_file.storage
    if not storage.exists(field_file.name):
        logger.warning('Document missing on disk for %s: %s', owner_label, field_file.name)
        return Response({'detail': MISSING_FILE_MESSAGE}, status=status.HTTP_404_NOT_FOUND)

    content_type = mimetypes.guess_type(field_file.name)[0] or 'application/octet-stream'
    response = FileResponse(storage.open(field_file.name, 'rb'), content_type=content_type)
    response['Content-Disposition'] = content_disposition(download_name)
    # Private documents: never keep them in a shared cache.
    response['Cache-Control'] = 'private, no-store'
    return response


def read_attachment(certificate):
    """(filename, bytes, mimetype) of the certificate's current document for
    alert emails, or None if there is none or the file is missing on disk
    (a warning is logged either way)."""
    field_file = certificate.attached_file
    if not field_file or not field_file.name:
        logger.warning('Alert email for certificate %s sent without attachment: no document uploaded', certificate.pk)
        return None
    try:
        with field_file.storage.open(field_file.name, 'rb') as handle:
            content = handle.read()
    except (FileNotFoundError, OSError) as exc:
        logger.warning(
            'Alert email for certificate %s sent without attachment: file %s missing (%s)',
            certificate.pk, field_file.name, exc,
        )
        return None
    mimetype = mimetypes.guess_type(field_file.name)[0] or 'application/octet-stream'
    return certificate_download_name(certificate, field_file.name), content, mimetype


def delete_files_on_commit(storage, names, reason):
    """Delete stored files once the surrounding transaction commits (so a
    rolled-back change never loses a file)."""
    names = [name for name in set(names) if name]
    if not names:
        return

    def _delete():
        for name in names:
            try:
                if storage.exists(name):
                    storage.delete(name)
                    logger.info('Deleted document file %s (%s)', name, reason)
            except OSError as exc:
                logger.warning('Could not delete document file %s (%s): %s', name, reason, exc)

    transaction.on_commit(_delete)
