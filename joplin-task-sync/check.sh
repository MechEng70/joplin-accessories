#!/usr/bin/env bash
# Quality gate for Task Sync: unit tests, then Semgrep if installed.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")"
PY=python3; [ -x .venv/bin/python ] && PY=.venv/bin/python

echo "== compile"; "$PY" -m py_compile joplin_task_sync.py joplin_task_sync_gui.py fake_joplin.py joplin_common/*.py
echo "== unittest"; "$PY" -m unittest
if command -v semgrep >/dev/null; then
  echo "== semgrep"; semgrep scan --config p/python --error --quiet --metrics off \
    joplin_task_sync.py fake_joplin.py joplin_common/*.py
else
  echo "== semgrep not installed, skipped"
fi
echo "all checks passed"
