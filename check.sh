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
  snyk test --all-projects --severity-threshold=high
  snyk code test --severity-threshold=high
else
  echo "=== snyk not installed, skipped"
fi
echo "=== all repo checks passed"
