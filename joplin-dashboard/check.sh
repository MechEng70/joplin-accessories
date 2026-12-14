#!/usr/bin/env bash
# Quality gate: Python tests, JS tests, Semgrep if installed. No npm needed.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")"
PY=python3; [ -x .venv/bin/python ] && PY=.venv/bin/python

echo "== no hard-coded colors outside tokens"
# Colors live in static/themes/*.json and the :root fallback block in app.css only.
bad=$(awk '/tokens:fallback \*\//{f=!f; next} !f' static/app.css | grep -nE '#[0-9a-fA-F]{3,8}\b|rgba?\(|hsla?\(' || true)
bad="$bad$(grep -nE '#[0-9a-fA-F]{3,8}\b|rgba?\(' static/app.js static/index.html static/theme.js | grep -v 'allow-color' || true)"
if [ -n "$bad" ]; then echo "$bad"; echo "hard-coded color found: use a token"; exit 1; fi

echo "== unittest"; "$PY" -m unittest
echo "== node --test"; node --test jstests/*.test.js
if command -v semgrep >/dev/null; then
  echo "== semgrep"; semgrep scan --config p/python --config p/javascript --error --quiet --metrics off \
    joplin_dashboard.py joplin_common/*.py done_snapshot.py themes.py branding.py notebook_visibility.py calendar_feed.py cf_access.py static/app.js static/logic.js static/theme.js
else
  echo "== semgrep not installed, skipped"
fi
echo "all checks passed"
