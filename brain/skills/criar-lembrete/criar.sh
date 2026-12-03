#!/bin/sh
FRIDAY_TELEGRAM_CHAT={TELEGRAM_CHAT}
export FRIDAY_TELEGRAM_CHAT
exec python3 "$(dirname "$0")/criar.py" "$@"
