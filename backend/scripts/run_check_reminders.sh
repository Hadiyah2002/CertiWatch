#!/usr/bin/env bash
# Runs `manage.py check_reminders` once and appends timestamped output to
# <data folder>/logs/reminders.log. Linux equivalent of deploy/windows/run-reminders.ps1. Meant for cron, daily at 08:00
# Asia/Riyadh (see README "Scheduling reminders").
# Exits with check_reminders' own exit code.
set -u

BACKEND_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$BACKEND_DIR" || exit 1

DATA_DIR="${CERTIWATCH_DATA_DIR:-$BACKEND_DIR/data}"
LOG_DIR="$DATA_DIR/logs"
LOG_FILE="$LOG_DIR/reminders.log"
PYTHON="$BACKEND_DIR/.venv/bin/python"
mkdir -p "$LOG_DIR"

log() {
    while IFS= read -r line; do
        printf '[%s] %s\n' "$(date '+%Y-%m-%d %H:%M:%S')" "$line"
    done >> "$LOG_FILE"
}

echo "=== check_reminders started ===" | log
if [ ! -x "$PYTHON" ]; then
    echo "ERROR: Python not found at $PYTHON" | log
    exit 1
fi

"$PYTHON" manage.py check_reminders 2>&1 | log
exit_code=${PIPESTATUS[0]}
echo "=== check_reminders finished (exit code $exit_code) ===" | log
exit "$exit_code"
