#!/usr/bin/env bash
# Whole-repo quality gate: each tool's own check, then Snyk if installed.
# Run from anywhere: ./check.sh
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")"

for tool in headless-joplin joplin-dashboard joplin-task-sync; do
  echo "=== $tool"
  "./$tool/check.sh"
done

if command -v snyk >/dev/null; then
  echo "=== snyk"
  tmp=$(mktemp)
  trap 'rm -f "$tmp"' EXIT
  # The two server images' dependencies, resolved with the dashboard's venv (it has every package both
  # files name). `--all-projects` cannot resolve pip projects without their packages installed, and the
  # laptop-only tools (gmail-joplin-sync, meeting-recorder) have no venv here.
  for req in joplin-dashboard/requirements.txt joplin-task-sync/requirements-server.txt; do
    snyk test --file="$req" --package-manager=pip --command=joplin-dashboard/.venv/bin/python \
      --severity-threshold=high
  done
  # Snyk Code has no local ignore list: findings reviewed in a SECURITY-EXCEPTIONS.md pass, others fail.
  code_rc=0
  snyk code test --severity-threshold=high --json > "$tmp" || code_rc=$?
  if [ "$code_rc" -gt 1 ]; then cat "$tmp"; echo "snyk code test failed to run"; exit 1; fi
  python3 snyk_code_gate.py < "$tmp"
else
  echo "=== snyk not installed, skipped"
fi
echo "=== all repo checks passed"
