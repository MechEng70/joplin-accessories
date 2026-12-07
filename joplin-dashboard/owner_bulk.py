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
