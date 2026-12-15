#!/usr/bin/env bash
# Quality gate for the Meeting Recorder core: compile, pytest, Semgrep if installed.
# One-time setup:  python3 -m venv meeting-recorder/.venv && meeting-recorder/.venv/bin/pip install -r meeting-recorder/requirements-dev.txt
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")"
PY=python3; [ -x .venv/bin/python ] && PY=.venv/bin/python

echo "== compile"; "$PY" -m py_compile linux/meeting_gui.py linux/meeting_core/*.py
if ! "$PY" -c "import pytest" 2>/dev/null; then
  echo "pytest is not installed for $PY. Run:"
  echo "  python3 -m venv meeting-recorder/.venv && meeting-recorder/.venv/bin/pip install -r meeting-recorder/requirements-dev.txt"
  exit 1
fi
echo "== pytest"; "$PY" -m pytest -q -p no:cacheprovider tests
if command -v semgrep >/dev/null; then
  echo "== semgrep"; semgrep scan --config p/python --error --quiet --metrics off \
    linux/meeting_gui.py linux/meeting_core
else
  echo "== semgrep not installed, skipped"
fi
echo "all checks passed"
