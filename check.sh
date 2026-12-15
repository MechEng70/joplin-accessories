#!/usr/bin/env bash
# Whole-repo quality gate: each tool's own check, then Snyk if installed.
# Run from anywhere: ./check.sh
# After a release or a push to main: ./check.sh --monitor (Snyk monitor only, no checks).
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")"

# The two server images' dependency files. Both snyk test and snyk monitor use these, resolved with the
# dashboard's venv (it has every package both files name). `--all-projects` cannot resolve pip projects
# without their packages installed, and the laptop-only tools (gmail-joplin-sync, meeting-recorder) have
# no venv here. (meeting-recorder has its own tests, run by its check.sh below; it is not part of the Snyk files.)
SNYK_REQS=(joplin-dashboard/requirements.txt joplin-task-sync/requirements-server.txt)
SNYK_PIP=(--package-manager=pip --command=joplin-dashboard/.venv/bin/python)

if [ "${1:-}" = "--monitor" ]; then
  command -v snyk >/dev/null || { echo "snyk not installed"; exit 1; }
  for req in "${SNYK_REQS[@]}"; do
    echo "=== snyk monitor $req"
    snyk monitor --file="$req" "${SNYK_PIP[@]}"
  done
  echo "=== snyk monitor done"
  exit 0
fi

for tool in headless-joplin joplin-dashboard joplin-task-sync meeting-recorder; do
  echo "=== $tool"
  "./$tool/check.sh"
done

if command -v snyk >/dev/null; then
  echo "=== snyk"
  tmp=$(mktemp)
  trap 'rm -f "$tmp"' EXIT
  for req in "${SNYK_REQS[@]}"; do
    snyk test --file="$req" "${SNYK_PIP[@]}" --severity-threshold=high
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
