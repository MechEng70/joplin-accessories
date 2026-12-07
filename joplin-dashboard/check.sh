#!/usr/bin/env bash
# Quality gate: Python tests, JS tests, Semgrep if installed. No npm needed.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")"
PY=python3; [ -x .venv/bin/python ] && PY=.venv/bin/python

echo "== unittest"; "$PY" -m unittest
echo "== node --test"; node --test jstests/*.test.js
if command -v semgrep >/dev/null; then
  echo "== semgrep"; semgrep scan --config p/python --config p/javascript --error --quiet --metrics off \
    joplin_dashboard.py task_edit.py task_parser.py done_snapshot.py static/app.js static/logic.js
else
  echo "== semgrep not installed, skipped"
fi
echo "all checks passed"
