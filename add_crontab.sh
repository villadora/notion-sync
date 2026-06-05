#!/usr/bin/env bash
set -euo pipefail

PROJECT_DIR="$(pwd)"
SYNC_SCRIPT="$PROJECT_DIR/sync.py"
VENV_PYTHON="$PROJECT_DIR/.venv/bin/python"
LOG_FILE="$PROJECT_DIR/sync.log"
MARKER="# notion-sync"

# Pull a few values out of .env (without sourcing — that would export everything)
_env_value() {
    local key="$1"
    [ -f "$PROJECT_DIR/.env" ] || return 0
    grep -E "^${key}=" "$PROJECT_DIR/.env" 2>/dev/null \
        | head -n1 \
        | cut -d= -f2- \
        | sed -e 's/^["'\'']//' -e 's/["'\'']$//'
}

LOCAL_KB_DIR_DISPLAY=$(_env_value LOCAL_KB_DIR)
CHECK_PAST_HOURS_DISPLAY=$(_env_value CHECK_PAST_HOURS)

cat <<EOF
notion-sync — crontab installer
  Project dir : $PROJECT_DIR
  Sync script : $SYNC_SCRIPT
  Local KB    : ${LOCAL_KB_DIR_DISPLAY:-<not set in .env>}
  Check window: ${CHECK_PAST_HOURS_DISPLAY:-24}h (from .env)
EOF

if [ ! -f "$SYNC_SCRIPT" ]; then
    echo "" >&2
    echo "Error: $SYNC_SCRIPT does not exist. Run init.sh first." >&2
    exit 1
fi

if [ ! -x "$VENV_PYTHON" ]; then
    echo "" >&2
    echo "Note: $VENV_PYTHON not found, will fall back to system python3." >&2
    PYTHON_BIN="python3"
else
    PYTHON_BIN="$VENV_PYTHON"
fi

DEFAULT_SCHEDULE="0 3 * * *"
echo ""
read -r -p "Cron schedule (min hour dom mon dow) [default '$DEFAULT_SCHEDULE' = 03:00 daily]: " SCHEDULE
SCHEDULE="${SCHEDULE:-$DEFAULT_SCHEDULE}"

FIELD_COUNT=$(echo "$SCHEDULE" | awk '{print NF}')
if [ "$FIELD_COUNT" -ne 5 ]; then
    echo "Error: cron schedule must have exactly 5 space-separated fields." >&2
    exit 1
fi

CRON_DISPLAY="$SCHEDULE cd $PROJECT_DIR && $PYTHON_BIN $SYNC_SCRIPT >> $LOG_FILE 2>&1"
CRON_LINE="$CRON_DISPLAY  $MARKER"

EXISTING=$(crontab -l 2>/dev/null || true)
HAS_OLD=0
if printf '%s\n' "$EXISTING" | grep -qF "$MARKER"; then
    HAS_OLD=1
    echo ""
    echo "An existing notion-sync cron entry was found:"
    printf '%s\n' "$EXISTING" | grep -F "$MARKER" | sed 's/^/  /'
fi

echo ""
echo "About to install:"
echo "  $CRON_DISPLAY"
echo ""

if [ "$HAS_OLD" -eq 1 ]; then
    read -r -p "Replace the existing entry? [y/N] " ACTION
else
    read -r -p "Install this cron job? [y/N] " ACTION
fi
ACTION="${ACTION:-N}"

if [[ ! "$ACTION" =~ ^[Yy]$ ]]; then
    echo "Aborted, nothing changed."
    exit 0
fi

NEW_CRON="$EXISTING"
if [ "$HAS_OLD" -eq 1 ]; then
    NEW_CRON=$(printf '%s\n' "$EXISTING" | grep -vF "$MARKER")
fi

# Ensure exactly one trailing newline before append
NEW_CRON=$(printf '%s' "$NEW_CRON")
if [ -n "$NEW_CRON" ] && [ "${NEW_CRON: -1}" != $'\n' ]; then
    NEW_CRON="$NEW_CRON"$'\n'
fi
NEW_CRON="${NEW_CRON}${CRON_LINE}"$'\n'

printf '%s' "$NEW_CRON" | crontab -

echo ""
echo "Installed. Verify with: crontab -l"
echo "Logs will be appended to: $LOG_FILE"
