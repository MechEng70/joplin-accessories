#!/usr/bin/env bash
# Quality gate for the headless Joplin sync loop: syntax, shellcheck and Semgrep if installed, tests.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")"
echo "== bash -n"; bash -n joplin-sync-run
if command -v shellcheck >/dev/null; then echo "== shellcheck"; shellcheck joplin-sync-run; else echo "== shellcheck not installed, skipped"; fi
echo "== unittest"; python3 -m unittest -q
if command -v semgrep >/dev/null; then
  echo "== semgrep"; semgrep scan --config r/bash --config p/python --config p/secrets --error --quiet --metrics off joplin-sync-run test_sync_loop.py
else
  echo "== semgrep not installed, skipped"
fi
echo "all checks passed"
