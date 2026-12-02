"""
Small JSON status files in DATA_DIR/status (no database tables):

  reminders_last_run.json  written by check_reminders after every run
  monthly_summary.json     month of the last monthly summary sent
  backup_last_run.json     written by deploy/windows/backup.ps1

Read by GET /api/system-status and the Dashboard "Alert system" card.
"""
import json
import logging
import os
from pathlib import Path

from django.conf import settings

logger = logging.getLogger('certiwatch.status')

REMINDERS_LAST_RUN = 'reminders_last_run.json'
MONTHLY_SUMMARY = 'monthly_summary.json'
BACKUP_LAST_RUN = 'backup_last_run.json'


def status_dir():
    folder = Path(settings.DATA_DIR) / 'status'
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def read_status(name):
    """The file's JSON as a dict, or None if missing/unreadable."""
    path = status_dir() / name
    try:
        # utf-8-sig: PowerShell may write a BOM.
        with open(path, encoding='utf-8-sig') as handle:
            data = json.load(handle)
        return data if isinstance(data, dict) else None
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as exc:
        logger.warning('Could not read status file %s: %s', path, exc)
        return None


def write_status(name, data):
    """Write atomically (temp file + rename) so a reader never sees half a file."""
    path = status_dir() / name
    tmp = path.with_suffix('.tmp')
    with open(tmp, 'w', encoding='utf-8') as handle:
        json.dump(data, handle, ensure_ascii=False, indent=2)
    os.replace(tmp, path)
