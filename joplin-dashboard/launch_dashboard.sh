#!/usr/bin/env bash
set -euo pipefail

DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$DIR"

PORT="${PORT:-5050}"
URL="http://localhost:${PORT}"
LOG="$DIR/dashboard.log"

up() { curl -sf -o /dev/null --max-time 2 "$URL/"; }

if up; then
  echo "Server already running."
else
  # Own virtualenv: create it and install requirements on first run.
  if [ ! -x .venv/bin/python ]; then
    echo "Creating .venv and installing requirements…"
    python3 -m venv .venv
    .venv/bin/python -m pip install --quiet -r requirements.txt
  fi
  # Fully detach so the server isn't killed when this shell exits.
  echo "Starting server (log: $LOG)…"
  setsid nohup .venv/bin/python joplin_dashboard.py >>"$LOG" 2>&1 < /dev/null &
fi

# Wait up to ~10 s for the server to answer before opening the browser.
for _ in $(seq 1 20); do
  up && break
  sleep 0.5
done

if ! up; then
  echo "Dashboard did not start. Check:" >&2
  echo "  $LOG" >&2
  exit 1
fi

xdg-open "$URL"
