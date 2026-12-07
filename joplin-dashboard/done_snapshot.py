"""Daily snapshot of checked task ids, to answer "what did I finish today".

A checkbox line has no completion time. So on the first read after local
midnight we remember which task ids were already checked. Done today is then
the tasks checked now that were not checked in that snapshot. The note format
is not touched. Storage is one small JSON file next to settings.json.
"""

import json
import logging
import os
import threading
from pathlib import Path

log = logging.getLogger(__name__)
_lock = threading.Lock()
_memory = {}  # fallback when the file cannot be written: path -> snapshot dict


def _load(path):
    try:
        with open(path) as f:
            data = json.load(f)
        if isinstance(data, dict) and isinstance(data.get("checked"), list):
            return data
    except (OSError, ValueError):
        pass
    return None


def needs_snapshot(path, today_iso):
    """True when no snapshot exists yet for today (the next read must take it)."""
    path = Path(path)
    with _lock:
        data = _load(path) or _memory.get(str(path))
    return not (data and data.get("date") == today_iso)


def snapshot_for_today(path, today_iso, checked_ids):
    """The set of ids that were checked at today's snapshot. Takes the snapshot
    from checked_ids if there is none for today yet."""
    path = Path(path)
    with _lock:
        data = _load(path) or _memory.get(str(path))
        if data and data.get("date") == today_iso:
            return set(data["checked"])
        data = {"date": today_iso, "checked": sorted(checked_ids)}
        _memory[str(path)] = data
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_name(path.name + ".tmp")
            with open(tmp, "w") as f:
                json.dump(data, f)
            os.replace(tmp, path)
        except OSError as e:
            log.warning("could not write %s: %s (keeping it in memory)", path, e)
        return set(data["checked"])


def done_today(snapshot_checked, checked_now):
    """Ids checked now that were not checked in today's snapshot."""
    return set(checked_now) - set(snapshot_checked)
