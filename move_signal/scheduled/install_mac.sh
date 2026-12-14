#!/bin/bash
# Installs the launchd agent that runs nse_daily.sh at 20:00 every day and at
# login, or removes it with --uninstall. launchd runs a 20:00 missed while the
# Mac slept as soon as it wakes. 20:00 is the Mac's local time (IST on the
# owner's Mac). The plist is written to ~/Library/LaunchAgents with this
# checkout's paths, so no personal path is kept in the repo.
#
#   move_signal/scheduled/install_mac.sh               # install, and run once now
#   move_signal/scheduled/install_mac.sh --uninstall
#
# Not installed as of 2026-12-15: macOS doesn't let background jobs read
# ~/Desktop, where the project lives, so the first run failed with "Operation
# not permitted". The GitHub Action move-signal-nse.yml runs the job instead.
set -eu
LABEL="local.move-signal.nse-daily"
HERE="$(cd "$(dirname "$0")" && pwd)"
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
LOG_DIR="$HOME/Library/Logs/move_signal"
DOMAIN="gui/$(id -u)"

launchctl bootout "$DOMAIN/$LABEL" 2>/dev/null || true
if [ "${1:-}" = "--uninstall" ]; then
  rm -f "$PLIST"
  echo "removed $LABEL"
  exit 0
fi

mkdir -p "$LOG_DIR" "$HOME/Library/LaunchAgents"
cat > "$PLIST" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key>
  <string>$LABEL</string>
  <key>ProgramArguments</key>
  <array>
    <string>/bin/bash</string>
    <string>$HERE/nse_daily.sh</string>
  </array>
  <key>StartCalendarInterval</key>
  <dict>
    <key>Hour</key>
    <integer>20</integer>
    <key>Minute</key>
    <integer>0</integer>
  </dict>
  <key>RunAtLoad</key>
  <true/>
  <key>ProcessType</key>
  <string>Background</string>
  <key>StandardOutPath</key>
  <string>$LOG_DIR/launchd.log</string>
  <key>StandardErrorPath</key>
  <string>$LOG_DIR/launchd.log</string>
</dict>
</plist>
EOF
plutil -lint "$PLIST"
launchctl bootstrap "$DOMAIN" "$PLIST"
echo "installed $LABEL: 20:00 every day and at login; log in $LOG_DIR/nse_daily.log"
