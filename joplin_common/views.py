"""Which notebooks get Task Sync's 00 notes, and where each task shows. Pure rules plus
two small file helpers. Shared by Task Sync (builds the notes) and the dashboard
(the Kanban configuration panel, which mirrors the rules in static/logic.js).

Views config (server: /shared/task-sync-views.json), keyed by notebook id:

    {"<id>": {"task_list": true, "kanban": true, "weekly": false, "include_subnotebooks": true}}

- A notebook is selected when at least one of task_list, kanban, weekly is on.
- Home of a task: the nearest selected notebook at or above the task's notebook.
  No selected ancestor: no home and no 00 notes.
- Roll-up: the task also shows in every selected ancestor above its home whose
  include_subnotebooks is on. A notebook with include_subnotebooks off shows only
  the tasks whose home it is.
- Notebooks under a root titled Trash never get views.
"""

import json
import os
import re
import tempfile
from pathlib import Path
from typing import Iterable, Optional

VIEW_KEYS = ("task_list", "kanban", "weekly")
FLAG_KEYS = VIEW_KEYS + ("include_subnotebooks",)
TRASH_TITLES = frozenset({"Trash"})
MAX_FILE_BYTES = 256 * 1024
_ID_RE = re.compile(r"^[A-Za-z0-9]{1,64}$")


class ViewsConfigError(ValueError):
    """The views file exists but is not a valid views config. Nothing may be built or
    deleted from it: a broken file must never read as "no notebooks selected"."""


def normalize_views(raw) -> dict:
    """A clean config: notebook id -> the four flags as booleans (anything but true is
    false). Entries with no view on are dropped. Raises ViewsConfigError on bad shape."""
    if not isinstance(raw, dict):
        raise ViewsConfigError("views config must be a JSON object")
    out = {}
    for nb_id, conf in raw.items():
        if not isinstance(nb_id, str) or not _ID_RE.match(nb_id):
            raise ViewsConfigError(f"bad notebook id: {str(nb_id)[:70]!r}")
        if not isinstance(conf, dict):
            raise ViewsConfigError(f"entry for {nb_id} must be an object")
        flags = {k: conf.get(k) is True for k in FLAG_KEYS}
        if any(flags[k] for k in VIEW_KEYS):
            out[nb_id] = flags
    return out


def is_selected(conf) -> bool:
    return isinstance(conf, dict) and any(conf.get(k) is True for k in VIEW_KEYS)


def chain_up(nb_id: str, parents: dict) -> list:
    """[nb_id, parent, ..., root] for a live notebook; [] when nb_id is unknown.
    parents: notebook id -> parent id ("" for a root). Stops at a cycle or a missing parent."""
    out, seen, cur = [], set(), nb_id
    while cur and cur in parents and cur not in seen:
        out.append(cur)
        seen.add(cur)
        cur = parents.get(cur) or ""
    return out


def in_trash(nb_id: str, parents: dict, titles: dict) -> bool:
    chain = chain_up(nb_id, parents)
    return bool(chain) and titles.get(chain[-1]) in TRASH_TITLES


def effective(views: dict, parents: dict, titles: dict) -> dict:
    """The selected notebooks that exist and are not in Trash."""
    return {i: c for i, c in views.items()
            if is_selected(c) and i in parents and not in_trash(i, parents, titles)}


def home_of(nb_id: str, parents: dict, views: dict) -> Optional[str]:
    for i in chain_up(nb_id, parents):
        if is_selected(views.get(i)):
            return i
    return None


def rollup_targets(home: Optional[str], parents: dict, views: dict) -> list:
    """Selected ancestors above home with include_subnotebooks on, nearest first."""
    if not home:
        return []
    return [i for i in chain_up(home, parents)[1:]
            if is_selected(views.get(i)) and views[i].get("include_subnotebooks") is True]


def route(nb_id: str, parents: dict, views: dict) -> tuple:
    """(home or None, [every notebook the task shows in, home first])."""
    home = home_of(nb_id, parents, views)
    return home, ([home] + rollup_targets(home, parents, views)) if home else []


def migrate_from_config(notebooks: Iterable[dict], excluded_titles: Iterable[str]) -> dict:
    """The views config that reproduces the 00 notes the old Task Sync built: all three
    views on every root not in excluded_notebooks (and not Trash), sub-notebooks rolled up."""
    skip = set(excluded_titles) | set(TRASH_TITLES)
    return {nb["id"]: {"task_list": True, "kanban": True, "weekly": True, "include_subnotebooks": True}
            for nb in notebooks if not nb.get("parent_id") and nb.get("title") not in skip}


def load_views(path) -> Optional[dict]:
    """The config in the file, normalized; None when there is no file.
    Raises ViewsConfigError when the file is unreadable, too big or not valid."""
    p = Path(path)
    try:
        if p.stat().st_size > MAX_FILE_BYTES:
            raise ViewsConfigError(f"{p.name} is larger than {MAX_FILE_BYTES} bytes")
        raw = json.loads(p.read_text())
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as e:
        if isinstance(e, ViewsConfigError):
            raise
        raise ViewsConfigError(f"cannot read {p.name}: {e.__class__.__name__}") from e
    return normalize_views(raw)


def save_views(path, views: dict, mode: int = 0o640) -> None:
    """Write the config atomically: a temp file in the same folder, then rename. Mode
    0640: both containers run as uid 10001; owner writes, group reads."""
    p = Path(path)
    data = json.dumps(normalize_views(views), indent=2, sort_keys=True) + "\n"
    fd, tmp = tempfile.mkstemp(prefix=f".{p.name}.", suffix=".tmp", dir=p.parent)
    try:
        with os.fdopen(fd, "w") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.chmod(tmp, mode)
        os.replace(tmp, p)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
