"""Pass `snyk code test --json` output on stdin; exit 1 if a finding is not in a SECURITY-EXCEPTIONS.md.

Snyk Code has no local ignore file, so a reviewed false positive would keep the gate red forever.
An entry counts when its finding ID (fingerprints.identity) appears in one of the exceptions files.
"""
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
FILES = [ROOT / "docs/design/SECURITY-EXCEPTIONS.md", ROOT / "joplin-dashboard/docs/design/SECURITY-EXCEPTIONS.md"]
ID_RE = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")


def main():
    raw = sys.stdin.read()
    try:
        data = json.loads(raw)
    except ValueError:
        print("snyk code: no JSON output (scan failed?)", file=sys.stderr)
        print(raw[-2000:], file=sys.stderr)
        return 1
    accepted = set()
    for f in FILES:
        if f.exists():
            accepted |= set(ID_RE.findall(f.read_text()))
    open_ = []
    for run in data.get("runs", []):
        for r in run.get("results", []):
            fid = (r.get("fingerprints") or {}).get("identity", "?")
            loc = r["locations"][0]["physicalLocation"]
            where = f'{loc["artifactLocation"]["uri"]}:{loc["region"]["startLine"]}'
            line = f'{r.get("level")} {r["ruleId"]} {where} {fid}: {r["message"]["text"]}'
            if fid in accepted:
                print("accepted (SECURITY-EXCEPTIONS.md):", line)
            else:
                open_.append(line)
    for line in open_:
        print("OPEN:", line)
    print(f"snyk code: {len(open_)} open high finding(s)")
    return 1 if open_ else 0


if __name__ == "__main__":
    sys.exit(main())
