#!/usr/bin/env bash
set -euo pipefail

DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$DIR"

PORT="${PORT:-5050}"
URL="http://localhost:${PORT}"
SERVICE="joplin-dashboard.service"
LOG="$DIR/dashboard.log"

up() { curl -sf -o /dev/null --max-time 2 "$URL/"; }

if up; then
  echo "Server already running."
elif systemctl --user cat "$SERVICE" >/dev/null 2>&1; then
  # Preferred: the systemd user service survives closing this terminal.
  echo "Starting $SERVICE…"
  systemctl --user start "$SERVICE"
else
  # Fallback: fully detach so the server isn't killed when this shell exits.
  echo "Starting server (log: $LOG)…"
  setsid nohup python3 joplin_dashboard.py >>"$LOG" 2>&1 < /dev/null &
fi

# Wait up to ~10 s for the server to answer before opening the browser.
for _ in $(seq 1 20); do
  up && break
  sleep 0.5
done

if ! up; then
  echo "Dashboard did not start. Check:" >&2
  echo "  journalctl --user -u $SERVICE -n 30   (or $LOG)" >&2
  exit 1
fi

xdg-open "$URL"
