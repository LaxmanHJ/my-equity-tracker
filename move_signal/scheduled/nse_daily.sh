#!/bin/bash
# The evening job for M3's NSE files (move_signal/nse_daily.py). macOS's
# launchd runs it at 20:00 every day and at login; install_mac.sh sets that up.
#
# NSE is asked only for files not yet saved in Turso, so an extra run costs
# nothing. Exit 2 means NSE refused (HTTP 403 or 429) and is not retried. Any
# other failure, usually no network yet just after login or wake, is retried
# twice, 2 minutes apart. The log keeps its last 2,000 lines.
set -u
REPO="$(cd "$(dirname "$0")/../.." && pwd)" || exit 1
PYTHON="${PYTHON:-/usr/bin/python3}"
LOG_DIR="$HOME/Library/Logs/move_signal"
LOG="$LOG_DIR/nse_daily.log"
mkdir -p "$LOG_DIR"
cd "$REPO" || exit 1

status=1
for attempt in 1 2 3; do
  echo "=== $(TZ=Asia/Kolkata date '+%Y-%m-%d %H:%M:%S') IST, attempt $attempt" >> "$LOG"
  "$PYTHON" -m move_signal.nse_daily --live 2>&1 | grep -v -E 'NotOpenSSLWarning|warnings\.warn\(' >> "$LOG"
  status=${PIPESTATUS[0]}
  echo "exit $status" >> "$LOG"
  if [ "$status" -eq 0 ] || [ "$status" -eq 2 ]; then
    break
  fi
  if [ "$attempt" -lt 3 ]; then
    sleep 120
  fi
done

tail -n 2000 "$LOG" > "$LOG.tmp" && mv "$LOG.tmp" "$LOG"
exit "$status"
