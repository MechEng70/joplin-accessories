"""Pieces shared by the bulk owner flows (assign now, merge and undo later).

A bulk change never happens in one request. The client asks for a PLAN (nothing is
written), shows it, and after the user confirms applies it one note at a time.
The plan lives in memory for a short time; the log of what was written lives in a
JSON-lines file so changes can be undone from it.
"""

import json
import os
import secrets
import threading
import time
from datetime import datetime, timezone

PLAN_TTL_SECONDS = 30 * 60
MAX_PLANS = 20
MAX_TASKS = 500


class PlanStore:
    def __init__(self, ttl=PLAN_TTL_SECONDS, cap=MAX_PLANS):
        self._ttl, self._cap = ttl, cap
        self._plans = {}
        self._lock = threading.Lock()

    def put(self, plan):
        pid = secrets.token_hex(8)
        with self._lock:
            self._sweep()
            while len(self._plans) >= self._cap:
                self._plans.pop(next(iter(self._plans)))
            self._plans[pid] = {**plan, "created": time.monotonic(), "applied": set()}
        return pid

    def get(self, pid):
        with self._lock:
            self._sweep()
            return self._plans.get(pid)

    def expire_all(self):
        with self._lock:
            for p in self._plans.values():
                p["created"] = time.monotonic() - self._ttl - 1

    def clear(self):
        with self._lock:
            self._plans.clear()

    def _sweep(self):
        now = time.monotonic()
        for k in [k for k, p in self._plans.items() if now - p["created"] > self._ttl]:
            del self._plans[k]


PLANS = PlanStore()

NO_OWNER_LABEL = "(no owner)"


def line_key(note_id, tid):
    """Key the client sends back to leave one planned line out."""
    return f"{note_id}:{tid}"


def group_placeholders(rows):
    """Lines that count as Unassigned, grouped by the owner text they have now.
    rows: [{key, note, text, from}] where from is the raw owner text or None.
    Returns [{label, lines: [{key, note, text}]}], largest group first, '(no owner)' last on ties.
    Groups ignore case: 'speaker 2' and 'Speaker 2' are one group, named as first seen."""
    groups = {}
    for r in rows:
        label = (r.get("from") or "").strip() or NO_OWNER_LABEL
        g = groups.setdefault(label.lower(), {"label": label, "lines": []})
        g["lines"].append({"key": r["key"], "note": r["note"], "text": r["text"]})
    return sorted(groups.values(), key=lambda g: (-len(g["lines"]), g["label"] == NO_OWNER_LABEL, g["label"].lower()))


def now_iso():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def append_log(path, records):
    """Append one JSON object per line and fsync, so a crash never loses a written change."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8") as f:
        for r in records:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
        f.flush()
        os.fsync(f.fileno())


def read_log(path):
    """All records, oldest first. Missing file is empty; damaged lines are skipped."""
    out = []
    try:
        with open(path, encoding="utf-8") as f:
            for line in f:
                try:
                    out.append(json.loads(line))
                except ValueError:
                    continue
    except OSError:
        pass
    return out
