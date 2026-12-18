#!/usr/bin/env python3
"""
joplin_task_sync.py

Standalone Joplin task synchronization script.
Does NOT modify or depend on record_meeting.py.

Design philosophy:
  The "00 - Task List" note is a DERIVED VIEW rebuilt from scratch on every
  sync. This eliminates all issues caused by Joplin's editors stripping
  HTML comments (<!-- tid:xxx -->) when a checkbox is toggled.

Tracking vs views:
  Tracking (sweep, tids, task records, merge) covers every notebook except a
  root titled Trash. The 00 notes are views, built only for notebooks selected
  in the views config (joplin_common/views.py; server: /shared/task-sync-views.json,
  set in the dashboard's Kanban configuration panel), at any depth, each view
  switchable per notebook. A task's home is the nearest selected notebook at or
  above its note; it also shows, with a "(from <home>)" link, in every selected
  ancestor above that with include_subnotebooks on. No selected ancestor: no
  00 notes (the dashboard still shows it). No views file: one is built from
  config.json's excluded_notebooks (every other root, all views), which
  reproduces the old per-root notes.

Workflow:
  1. Sweep recently-updated source notes (every note once after an upgrade).
     Inject stable task IDs into any task line that lacks one. Register new
     tasks in state.
  2. Read every task list, kanban board and weekly board. Checks and Done
     columns complete the task in its source note, from any copy. Text, owner
     and due edits are collected per notebook copy.
  3. Three-way merge per tid against rec["base"], the line as of the last
     successful run (see merge_line), with the home copies as the list side:
       source changed only  -> source wins, generated notes rebuilt
       lists changed only   -> list edit written to the source note
       both changed         -> source wins, list version to conflicts.log
       neither              -> nothing written
     Whitespace-only differences are not changes. No base = source wins.
     An edit in a roll-up copy is never written: it goes to conflicts.log with
     the copy's and the home's notebook, and the copy is rebuilt.
  4. Rebuild the generated notes of every selected notebook from scratch;
     delete the ones of notebooks (or views) no longer selected.
  5. Write only notes whose content changed, then advance bases for tasks
     whose notes all landed.

Done and reopened (T34): a task completes when its source line is ticked, its line is
removed, its note is deleted (404), or a list or board ticks it (done_pending until the tick
is in the source; retried every pass, never read as an untick). It reopens when a line seen
ticked (src_checked) is unticked. A task closed before tick tracking with its line unticked
is never reopened by a pass: --unticked-report lists it, --reopen opens it on request.

Failed reads (T34): 404 = deleted; 5xx = unknown, the note's tasks stay as they were; a
connection that fails, resets or times out (or a refused token) ends the pass: no more
writes, state not saved, last_run not advanced. Source notes are written before the 00
notes, so a drop never leaves a rebuilt list hiding a tick that did not reach its source.

Sweep (T37): a pass sweeps every note that is new or whose updated_time differs from the
one it had at its last sweep (state["note_times"], saved only by a pass that finished), so
a note that syncs in late with an old edit time is not missed. Our own writes record their
new time, so they cause no repeat sweep.

Weekly board (T35): Overdue | No Due Date (no usable date) | the next NUM_DAYS_LOOKAHEAD days
| Later (dated after that, soonest first) | Done. A drag into Later changes no date.

tid recovery: the Rich Text editor drops every <!-- tid --> marker in a note
it saves. Before a source note's lines count as new or removed, bare lines
are matched back to the tids that note had (exact normalized text first,
then a one-to-one best match by similarity); matched lines get their marker
back and go through the merge as edits. Same for 00 - Task List lines.
Completed tasks keep their tids. Each re-match is logged.

Comparisons ignore Rich Text escapes (\\_ \\* \\[), smart quotes, '* * *' rules,
'*' bullets, whitespace and the form
of the Owner/due parenthetical. Lines written to a source from a list are
put in the standard form "(Owner: Name, due: YYYY-MM-DD)".

Migration: a state.json without "base_version" (written before bases
existed) gets one run that seeds bases from the source notes and writes no
source note. List-side edits it drops go to conflicts.log.

Data folder   : TASK_SYNC_DATA (default ~/.local/share/joplin-task-sync; /data in Docker)
State file    : ~/.local/share/joplin-task-sync/state.json
Log file      : ~/.local/share/joplin-task-sync/sync.log
Conflicts log : ~/.local/share/joplin-task-sync/conflicts.log (JSON lines)
Backups       : ~/.local/share/joplin-task-sync/backups/ (before each real run)

Usage:
  python3 joplin_task_sync.py                    # one pass (timer default)
  python3 joplin_task_sync.py --loop             # timed passes plus nudges, settings from a file (Docker)
  python3 joplin_task_sync.py --once --dry-run   # print planned writes only
  python3 joplin_task_sync.py --reset            # clear last_run and note times, rescan everything
  python3 joplin_task_sync.py --note-id X        # targeted sync for one note
  python3 joplin_task_sync.py --unticked-report  # read only: unticked lines with no open task
  python3 joplin_task_sync.py --once --reopen a1b2c3,d4e5f6 [--dry-run]   # reopen chosen tasks

Environment:
  JOPLIN_TOKEN           Joplin Web Clipper API token (must be exported)
  JOPLIN_URL             Joplin API address (default http://localhost:41184)
  TASK_SYNC_DATA         state, config, logs, backups (default ~/.local/share/joplin-task-sync)
  TASK_SYNC_VIEWS_FILE   views config (default TASK_SYNC_DATA/task-sync-views.json)
  TASK_SYNC_STATUS_FILE  last-run status (default TASK_SYNC_DATA/task-sync-status.json)
  TASK_SYNC_SETTINGS_FILE   --loop timing: interval_minutes, nudge_enabled, min_gap_seconds;
                            every pass: quiet_minutes (no source write to a note edited sooner)
                            (default TASK_SYNC_DATA/tasksync-settings.json; server /shared/...)
  TASK_SYNC_TRIGGER_FILE    --loop nudge: a pass now when this file exists (default TASK_SYNC_DATA/tasksync-now)
  TASK_SYNC_LAST_FILE       --loop: what the last pass was and why (default TASK_SYNC_DATA/last-tasksync.json)
  TASK_SYNC_SYNC_TRIGGER_FILE  --loop: asks headless Joplin to sync after a pass that wrote notes
                            (default TASK_SYNC_DATA/sync-now; server /shared/sync-now)
"""

import argparse
import difflib
import fcntl
import json
import logging
import os
import random
import re
import shutil
import signal
import stat
import string
import sys
import tempfile
import threading
import time
from datetime import date, datetime, timedelta, timezone
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Optional
from urllib.parse import urlsplit

import requests

from joplin_common import task_edit as te
from joplin_common import task_parser as tp
from joplin_common import tasksync_settings as tss
from joplin_common import views as vc

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

# Laptop: desktop Joplin's Web Clipper. Server (Docker): JOPLIN_URL=http://joplin:80.
JOPLIN_BASE_URL = os.environ.get("JOPLIN_URL") or "http://localhost:41184"
# When JOPLIN_BASE_URL is on this machine and does not answer, the Web Clipper is looked for on these
# ports (extra Joplin instances push it up from 41184).
CLIPPER_PORTS = range(41184, 41195)
_LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}
JOPLIN_TOKEN    = os.environ.get("JOPLIN_TOKEN", "")

# State, config, logs and backups. Server (Docker): TASK_SYNC_DATA=/data.
STATE_DIR  = Path(os.environ.get("TASK_SYNC_DATA") or Path.home() / ".local" / "share" / "joplin-task-sync")
STATE_FILE = STATE_DIR / "state.json"
LOG_FILE   = STATE_DIR / "sync.log"
CONFIG_FILE = STATE_DIR / "config.json"
CONFLICTS_FILE = STATE_DIR / "conflicts.log"   # JSON lines, one per losing list edit

TASK_LIST_TITLE = "00 - Task List"
KANBAN_TITLE    = "00 - Kanban Board"
KANBAN_DONE_COLUMN = "Done"          # Cards dragged here are marked complete
NUM_DAYS_LOOKAHEAD = 21                # Number of days to show in weekly board

WEEKLY_BOARD_TITLE    = "00 - Weekly Board"
NO_DUE_COLUMN = "No Due Date"   # weekly board: tasks with no usable date
LATER_COLUMN  = "Later"         # weekly board: dated after the last day column (since T35)

# The three generated views: (views-config key, state map, note title).
VIEW_KINDS = (
    ("task_list", "notebook_task_lists",    TASK_LIST_TITLE),
    ("kanban",    "notebook_kanban_boards", KANBAN_TITLE),
    ("weekly",    "notebook_weekly_boards", WEEKLY_BOARD_TITLE),
)

# Which notebooks get the 00 notes: the views config (joplin_common/views.py), keyed by
# notebook id. Server: /shared/task-sync-views.json (TASK_SYNC_VIEWS_FILE), written by
# the dashboard's Kanban configuration panel. Default: next to state.json.
VIEWS_FILE: Optional[Path] = (Path(os.environ["TASK_SYNC_VIEWS_FILE"])
                              if os.environ.get("TASK_SYNC_VIEWS_FILE") else None)

# After every real pass: when it ran and what it did, for the dashboard's Kanban
# configuration panel. Server: /shared/task-sync-status.json (TASK_SYNC_STATUS_FILE).
STATUS_FILE: Optional[Path] = (Path(os.environ["TASK_SYNC_STATUS_FILE"])
                               if os.environ.get("TASK_SYNC_STATUS_FILE") else None)

# --loop: timing comes from the settings file (joplin_common/tasksync_settings.py), re-read
# every tick. LOOP_TICK: seconds between checks of the settings and the trigger file.
LOOP_TICK = 5


def _shared_file(env: str, name: str) -> Path:
    return Path(os.environ[env]) if os.environ.get(env) else STATE_DIR / name


def settings_path() -> Path:
    return _shared_file("TASK_SYNC_SETTINGS_FILE", "tasksync-settings.json")


def trigger_path() -> Path:
    return _shared_file("TASK_SYNC_TRIGGER_FILE", "tasksync-now")


def last_path() -> Path:
    return _shared_file("TASK_SYNC_LAST_FILE", "last-tasksync.json")


def sync_trigger_path() -> Path:
    return _shared_file("TASK_SYNC_SYNC_TRIGGER_FILE", "sync-now")

# Joplin answers SQLITE_BUSY while a sync holds its database (headless Joplin on the
# server syncs often): retry after these pauses, like the dashboard.
RETRY_DELAYS = (0.5, 1, 2)

# state["sweep_scope"]: 2 = tracking covers every notebook except Trash. A state without
# it (excluded_notebooks used to limit the sweep) gets one full sweep.
SWEEP_SCOPE = 2

# state["src_checked_backfill"]: 1 = every completed task's src_checked (source line seen
# ticked) has been recorded once. Without it a pass reads them first (no writes).
SRC_CHECKED_BACKFILL = 1

# Source notes in Joplin's trash (or deleted) hide their tasks from the 00 notes. Safety cap: a pass
# that would hide tasks from more notes than this, or more than this share of the active tasks, hides
# nothing and puts a warning in the status file (a bad listing must never empty the lists).
GONE_MAX_NOTES = 5
GONE_MAX_SHARE = 0.10

# Old default of config.json's excluded_notebooks. Since the views config it only seeds
# the first views config (see load_views_config); tracking skips Trash alone.
EXCLUDED_ROOT_NOTEBOOKS = {"Personal", "Trash"}
EXCLUDED_NOTE_TITLES    = {"Todo", "To Do List", "00 - To Do List"}

# The task-line parser is shared with the dashboard (joplin_common/task_parser.py),
# so the lists, the boards and the dashboard read a line the same way.
TASK_RE             = tp.TASK_RE
OWNER_EXPLICIT_RE   = tp.OWNER_EXPLICIT_RE
OWNER_REPLACE_RE    = tp.OWNER_REPLACE_RE
_UNASSIGNED_OWNERS  = tp._UNASSIGNED_OWNERS
_is_unassigned_name = tp._is_unassigned_name
parse_tasks         = tp.parse_tasks
extract_owners      = tp.extract_owners
extract_due         = tp.extract_due
_normalize_date     = tp._normalize_date
strip_rollup_suffix = tp.strip_rollup_suffix

# ---------------------------------------------------------------------------
# Logging
# ---------------------------------------------------------------------------

_TOKEN_RE = re.compile(r'(token=)[^&\s\'"]+', re.I)

def redact(text: str) -> str:
    """Hide API token values (token=...) in any text bound for a log."""
    return _TOKEN_RE.sub(r'\1REDACTED', text)


class RedactingFormatter(logging.Formatter):
    """Formats as usual, then redacts tokens, tracebacks included
    (requests puts the full URL, token and all, in its exceptions)."""
    def format(self, record: logging.LogRecord) -> str:
        return redact(super().format(record))


def secure_files() -> None:
    """Owner-only access to Task Sync's data, and an empty conflicts.log if
    there is none, so a missing file never means "not wired up"."""
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    if not CONFLICTS_FILE.exists():
        CONFLICTS_FILE.touch()
    files = [STATE_FILE, CONFIG_FILE, LOG_FILE, CONFLICTS_FILE,
             *STATE_DIR.glob("state.bak-*.json")]
    bdir = STATE_DIR / "backups"
    if bdir.is_dir():
        os.chmod(bdir, stat.S_IRWXU)   # owner-only directory (rwx------)
        files += [f for f in bdir.iterdir() if f.is_file()]
    for f in files:
        try:
            if f.exists():
                os.chmod(f, 0o600)
        except OSError as e:
            log.warning(f"Could not restrict {f}: {e}")


def setup_logging() -> None:
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    fmt = RedactingFormatter("%(asctime)s [%(levelname)s] %(message)s", "%Y-%m-%d %H:%M:%S")
    handlers = [RotatingFileHandler(LOG_FILE, maxBytes=5_000_000, backupCount=3),
                logging.StreamHandler(sys.stdout)]
    for h in handlers:
        h.setFormatter(fmt)
    logging.basicConfig(level=logging.INFO, handlers=handlers)
    secure_files()

log = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# State
# ---------------------------------------------------------------------------

def load_state() -> dict:
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    if STATE_FILE.exists():
        try:
            with open(STATE_FILE) as f:
                return json.load(f)
        except (json.JSONDecodeError, OSError) as e:
            log.error(f"State load failed: {e}. Starting fresh.")
    return {
        "last_run": None,
        "notebook_task_lists":    {},
        "notebook_kanban_boards": {},
        "notebook_weekly_boards": {},
        "tasks":     {},
        "conflicts": [],
    }

def save_state(state: dict) -> None:
    try:
        with open(STATE_FILE, "w") as f:
            json.dump(state, f, indent=2)
        os.chmod(STATE_FILE, 0o600)
    except OSError as e:
        log.error(f"State save failed: {e}")


def load_config() -> dict:
    """Load runtime config (exclusion list) written by the GUI."""
    if CONFIG_FILE.exists():
        try:
            with open(CONFIG_FILE) as f:
                return json.load(f)
        except Exception:
            pass
    return {"excluded_notebooks": sorted(EXCLUDED_ROOT_NOTEBOOKS)}


def save_config(config: dict) -> None:
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    with open(CONFIG_FILE, "w") as f:
        json.dump(config, f, indent=2)
    os.chmod(CONFIG_FILE, 0o600)

def views_path() -> Path:
    return VIEWS_FILE or STATE_DIR / "task-sync-views.json"


def load_views_config(notebooks: list[dict]) -> tuple[dict, bool]:
    """(views config, migrated). No views file: build one from config.json's
    excluded_notebooks that reproduces the old per-root 00 notes (migrated=True;
    a real run then writes it). A broken file raises vc.ViewsConfigError."""
    loaded = vc.load_views(views_path())
    if loaded is not None:
        return loaded, False
    excluded = load_config().get("excluded_notebooks", sorted(EXCLUDED_ROOT_NOTEBOOKS))
    return vc.migrate_from_config(notebooks, excluded), True


# ---------------------------------------------------------------------------
# Finding the Joplin Web Clipper
# ---------------------------------------------------------------------------

def _clipper_ok(session: requests.Session, base: str, token: str) -> bool:
    """True if `base` is a Joplin Web Clipper that accepts the token. The token is sent only after
    /ping answered "JoplinClipperServer", and it is never logged."""
    try:
        r = session.get(f"{base}/ping", timeout=2)
        if r.status_code != 200 or r.text.strip() != "JoplinClipperServer":
            return False
        r = session.get(f"{base}/folders", params={"token": token, "limit": 1, "fields": "id"}, timeout=5)
        return r.status_code == 200
    except requests.RequestException:
        return False


def find_joplin(base_url: str, token: str, ports=None, session: Optional[requests.Session] = None) -> Optional[str]:
    """The Web Clipper base URL to use: base_url when it answers /ping and accepts the token; else, only
    when base_url is on this machine, the first port in `ports` (default CLIPPER_PORTS) that does.
    None when nothing does."""
    s = session or requests.Session()
    base_url = base_url.rstrip("/")
    if _clipper_ok(s, base_url, token):
        return base_url
    u = urlsplit(base_url)
    if u.hostname not in _LOCAL_HOSTS:
        return None
    host = f"[{u.hostname}]" if ":" in u.hostname else u.hostname
    for port in (CLIPPER_PORTS if ports is None else ports):
        if port == u.port:
            continue
        cand = f"{u.scheme}://{host}:{port}"
        if _clipper_ok(s, cand, token):
            return cand
    return None


def connect_joplin(token: str, base_url: str = JOPLIN_BASE_URL, ports=None) -> Optional["JoplinClient"]:
    """A client for the Joplin that answers (see find_joplin), logging which address it uses; None if none."""
    found = find_joplin(base_url, token, ports)
    if found is None:
        if urlsplit(base_url).hostname in _LOCAL_HOSTS:
            scanned = CLIPPER_PORTS if ports is None else ports
            span = f"{min(scanned)}-{max(scanned)}" if len(scanned) else "none"
            log.error(f"Cannot reach Joplin at {base_url} or on localhost ports {span}. "
                      "Ensure Joplin is running with Web Clipper enabled.")
        else:
            log.error(f"Cannot reach Joplin at {base_url}, or it refused the token.")
        return None
    if found == base_url.rstrip("/"):
        log.info(f"Joplin Web Clipper at {found}")
    else:
        log.info(f"Joplin Web Clipper at {found} ({base_url} did not answer or refused the token)")
    return JoplinClient(found, token)


# ---------------------------------------------------------------------------
# Joplin REST API client
# ---------------------------------------------------------------------------

def db_locked(text: str) -> bool:
    t = (text or "").lower()
    return "sqlite_busy" in t or "database is locked" in t


class JoplinUnreachable(Exception):
    """Joplin stopped answering (connection refused or reset, timeout) or refused the token.
    Nothing read in this pass can be trusted: the pass ends, writes nothing more and saves
    no state (run_once). Found 2026-12-16: on 2026-09-08 desktop Joplin dropped mid-pass and
    every source read failed, which the old code took as "note gone" and closed 117 tasks."""


class NoteNotFound(Exception):
    """Joplin answered 404 for a note: it was deleted. Its tasks may be closed."""


class NoteUnreadable(Exception):
    """Joplin answered for a note, but not with the note (5xx, other 4xx). The note's state is
    unknown: nothing about its tasks changes this pass."""


# A pass that meets more unreadable notes than this treats Joplin as unreachable and ends.
UNREADABLE_MAX = 3
# More new-or-changed notes than this: one full listing (bodies included) instead of a read each.
SWEEP_FETCH_ALL = 40


class JoplinClient:
    def __init__(self, base_url: str, token: str):
        self.base_url = base_url.rstrip("/")
        self.token    = token
        self.session  = requests.Session()
        self.session.headers.update({"Content-Type": "application/json"})

    def _p(self, extra: dict = None) -> dict:
        p = {"token": self.token}
        if extra:
            p.update(extra)
        return p

    def ping(self) -> bool:
        try:
            return self.session.get(f"{self.base_url}/ping", params=self._p(), timeout=5).status_code == 200
        except requests.RequestException:
            return False

    def _call(self, method: str, path: str, **kw) -> requests.Response:
        """One API call. Retries after RETRY_DELAYS while Joplin reports its database
        busy (SQLITE_BUSY / "database is locked"). A connection that fails, resets or times
        out raises JoplinUnreachable; any answer is returned as is."""
        kw.setdefault("timeout", 30)
        for delay in (*RETRY_DELAYS, None):
            try:
                r = self.session.request(method, f"{self.base_url}/{path}", **kw)
            except requests.RequestException as e:
                if delay is None or not db_locked(str(e)):
                    if isinstance(e, (requests.ConnectionError, requests.Timeout)):
                        raise JoplinUnreachable(
                            f"{method} /{path.split('/')[0]}: {e.__class__.__name__}") from e
                    raise
            else:
                if r.status_code < 400 or delay is None or not db_locked(r.text or ""):
                    return r
            log.info(f"Joplin database busy; retrying {method} /{path.split('/')[0]} in {delay}s.")
            time.sleep(delay)
        raise AssertionError("unreachable")

    def get_note(self, nid: str) -> dict:
        """The note. 404 raises NoteNotFound (deleted); 401/403 JoplinUnreachable (token refused:
        nothing can be read); any other error answer NoteUnreadable (state unknown)."""
        r = self._call("GET", f"notes/{nid}",
                       params=self._p({"fields": "id,title,body,parent_id,updated_time,deleted_time"}))
        if r.status_code == 404:
            raise NoteNotFound(nid)
        if r.status_code in (401, 403):
            raise JoplinUnreachable(f"GET /notes: HTTP {r.status_code}")
        if r.status_code >= 400:
            raise NoteUnreadable(f"{nid}: HTTP {r.status_code}")
        return r.json()

    def update_note(self, nid: str, body: str) -> Optional[int]:
        """Write the body. Returns the note's new updated_time when Joplin's answer has it
        (it answers with the saved note), else None."""
        r = self._call("PUT", f"notes/{nid}", params=self._p(), json={"body": body})
        r.raise_for_status()
        try:
            t = r.json().get("updated_time")
        except (ValueError, AttributeError):
            t = None
        return t if isinstance(t, int) else None

    def create_note(self, title: str, body: str, parent_id: str) -> dict:
        r = self._call("POST", "notes", params=self._p(),
                       json={"title": title, "body": body, "parent_id": parent_id})
        r.raise_for_status()
        return r.json()

    def get_all_notebooks(self) -> list[dict]:
        results, page = [], 1
        while True:
            r = self._call("GET", "folders", params=self._p({"page": page, "fields": "id,title,parent_id"}))
            r.raise_for_status()
            data = r.json()
            results.extend(data.get("items", []))
            if not data.get("has_more"):
                break
            page += 1
        return results

    def get_live_notes(self) -> dict:
        """{note id: updated_time} for every note outside the trash (Joplin's listing leaves
        trashed notes out), all pages. Raises if any page fails: a partial listing must never
        count as the truth."""
        times, page = {}, 1
        while True:
            r = self._call("GET", "notes", params=self._p({"page": page, "limit": 100,
                                                           "fields": "id,updated_time"}))
            r.raise_for_status()
            data = r.json()
            times.update({n["id"]: n.get("updated_time") for n in data.get("items", [])})
            if not data.get("has_more"):
                return times
            page += 1

    def get_live_note_ids(self) -> set:
        return set(self.get_live_notes())

    def get_all_notes(self, since_ms: Optional[int] = None) -> list[dict]:
        results, page = [], 1
        while True:
            r = self._call(
                "GET", "notes",
                params=self._p({"page": page, "fields": "id,title,body,parent_id,updated_time",
                                "order_by": "updated_time", "order_dir": "DESC"}))
            r.raise_for_status()
            data  = r.json()
            items = data.get("items", [])
            if since_ms is not None:
                fresh = [n for n in items if n.get("updated_time", 0) > since_ms]
                results.extend(fresh)
                if len(fresh) < len(items):
                    break
            else:
                results.extend(items)
            if not data.get("has_more"):
                break
            page += 1
        return results

    def delete_note(self, nid: str) -> None:
        self._call("DELETE", f"notes/{nid}", params=self._p()).raise_for_status()

    def search_notes_by_title(self, title: str) -> list[dict]:
        r = self._call("GET", "search",
                       params=self._p({"query": f'title:"{title}"',
                                            "fields": "id,title,parent_id,body,deleted_time"}))
        r.raise_for_status()
        return r.json().get("items", [])

# ---------------------------------------------------------------------------
# Notebook helpers
# ---------------------------------------------------------------------------

def build_notebook_map(client: JoplinClient) -> dict:
    return {nb["id"]: nb for nb in client.get_all_notebooks()}

def delete_ghost_mgmt_notes(client: JoplinClient) -> int:
    """
    Delete management notes (Task List / Kanban / Weekly Board) whose parent
    notebook no longer exists — orphans left behind when Joplin is reloaded or
    a new profile reassigns notebook IDs. These render as the mysterious
    'Unknown' notebook. Returns the number of notes deleted.
    """
    live    = set(build_notebook_map(client))
    deleted = 0
    for title in (TASK_LIST_TITLE, KANBAN_TITLE, WEEKLY_BOARD_TITLE):
        for n in client.search_notes_by_title(title):
            if n.get("parent_id") not in live:
                try:
                    client.delete_note(n["id"])
                    deleted += 1
                    log.info(f"Deleted ghost '{title}' ({n['id'][:8]}) — dead parent notebook.")
                except Exception as e:
                    log.warning(f"Could not delete ghost {n['id'][:8]}: {e}")
    if deleted:
        log.info(f"Ghost cleanup: removed {deleted} orphaned management note(s).")
    return deleted

def get_root_notebook(nb_id: str, nb_map: dict) -> dict:
    cur = nb_map.get(nb_id)
    if cur is None:
        return {}
    while cur.get("parent_id"):
        parent = nb_map.get(cur["parent_id"])
        if parent is None:
            break
        cur = parent
    return cur

def get_sub_path(nb_id: str, root_id: str, nb_map: dict) -> str:
    path, cur = [], nb_id
    while cur and cur != root_id:
        nb = nb_map.get(cur)
        if nb is None:
            break
        path.append(nb["title"])
        cur = nb.get("parent_id", "")
    path.reverse()
    return " > ".join(path)

# ---------------------------------------------------------------------------
# Task ID generation
# ---------------------------------------------------------------------------

_TID_CHARS = string.ascii_lowercase + string.digits

def gen_tid(existing: set) -> str:
    while True:
        tid = "".join(random.choices(_TID_CHARS, k=6))
        if tid not in existing:
            existing.add(tid)
            return tid

# ---------------------------------------------------------------------------
# Task parsing and manipulation
# ---------------------------------------------------------------------------

def _norm(text: str) -> str:
    """Normalize for fuzzy text matching (strip bold markers, lower, strip)."""
    return re.sub(r'\*+', '', text).strip().lower()

def _norm_ws(text: str) -> str:
    """Collapse whitespace only — used to detect real content edits while
    ignoring the reflow/whitespace changes a WYSIWYG editor introduces."""
    return re.sub(r'\s+', ' ', text).strip()

def _desc_anchor(text: str) -> str:
    """
    Stable description of a task with the volatile Owner/Due metadata and any
    owner name-prefix removed. Used to re-match a task-list line to its task
    when the <!-- tid --> comment was stripped by the WYSIWYG editor and the
    only thing that changed is the owner or due date (the description stays put).
    """
    t = re.sub(r'\s*\(Owner:[^)]*\)', '', text, flags=re.I)   # (Owner: ... [, Due: ...])
    t = re.sub(r'\s*\(Due:[^)]*\)', '', t, flags=re.I)        # standalone (Due: ...)
    t = re.sub(r'^\*\*[^*]+\*\*\s*', '', t)              # **Name:** prefix
    t = re.sub(r'^[A-Z][a-zA-Z]+(?:\s+[A-Z][a-zA-Z]+)?\s*:\s*', '', t)  # Name: prefix
    return _norm(t)


# Rich Text editor artifacts: backslash-escaped Markdown punctuation and
# non-breaking spaces. Undone before comparing or copying list text.
_MD_ESCAPE_RE = re.compile(r'\\([\\`*_{}\[\]()#+\-.!|<>~])')

_QUOTES = str.maketrans({"\u2018": "'", "\u2019": "'", "\u201a": "'", "\u201b": "'",
                         "\u201c": '"', "\u201d": '"', "\u201e": '"', "\u201f": '"',
                         "\u00a0": " "})

def _unescape_md(text: str) -> str:
    """Undo Rich Text artifacts: escapes, smart quotes, non-breaking spaces."""
    return _MD_ESCAPE_RE.sub(r'\1', text.translate(_QUOTES))


# Jason's metadata standard: "(Owner: Name, due: YYYY-MM-DD)".
_META_RE       = re.compile(r'\((?P<inner>\s*(?:owner|due)\s*:[^()]*)\)(?P<tail>[\s.]*)$', re.I)
_META_OWNER_RE = re.compile(
    r'^\s*owner\s*:\s*(?P<o>.*?)\s*(?:[,;]\s*due\s*:\s*(?P<d>.*?))?\s*$', re.I | re.S)
_META_DUE_RE   = re.compile(r'^\s*due\s*:\s*(?P<d>.*?)\s*$', re.I)

def canonical_meta(text: str) -> str:
    """
    Rewrite a trailing (Owner: X; Due: Y) parenthetical in the standard form
    "(Owner: X, due: Y)". Anything else in the line, or a parenthetical with
    other fields or nested brackets, is left as it is.
    """
    m = _META_RE.search(text)
    if not m:
        return text
    om = _META_OWNER_RE.match(m.group("inner"))
    if om and om.group("o"):
        o, d = om.group("o"), om.group("d")
        new = f"(Owner: {o}, due: {d})" if d else f"(Owner: {o})"
    else:
        dm = _META_DUE_RE.match(m.group("inner"))
        if not dm or not dm.group("d"):
            return text
        new = f"(due: {dm.group('d')})"
    return text[:m.start()] + new + m.group("tail")


def _norm_cmp(text: str) -> str:
    """Text as compared between base, source and list: Rich Text escapes
    undone, Owner/due written one way, whitespace collapsed."""
    return _norm_ws(canonical_meta(_unescape_md(text)))


# ---------------------------------------------------------------------------
# tid recovery: the Rich Text editor drops every <!-- tid --> marker in a
# note it saves. Match the bare lines back to the tids the note had.
# ---------------------------------------------------------------------------

SIM_THRESHOLD = 0.6    # minimum similarity for a non-exact re-match
ORDER_BONUS   = 0.1    # added when the line sits at the same rank as the tid

def _match_key(text: str) -> str:
    return _norm(_norm_cmp(text))

def text_similarity(a: str, b: str) -> float:
    """0..1. Best of whole-line similarity and description-only similarity
    (so an owner or due change alone still scores high)."""
    full = difflib.SequenceMatcher(None, _match_key(a), _match_key(b)).ratio()
    da, db = _desc_anchor(_unescape_md(a)), _desc_anchor(_unescape_md(b))
    desc = difflib.SequenceMatcher(None, da, db).ratio() if da and db else 0.0
    return max(full, desc)


def match_lost_tids(lines: list[dict], known: list[dict]) -> dict[int, tuple[str, float, str]]:
    """
    One-to-one match of tid-less task lines to tids that went missing.

    lines: [{"text", "checked"}] in note order.
    known: [{"tid", "text", "completed"}] in their previous order.
    A completed tid only matches a checked line (completed tasks keep their
    tids; an unchecked line is never folded into a finished task).

    Exact matches on normalized text first, in order. Then the best
    remaining pairs by similarity (plus ORDER_BONUS at the same rank),
    accepted at SIM_THRESHOLD or above.
    Returns {line_position: (tid, similarity, "exact" | "similar")}.
    """
    def compatible(line: dict, k: dict) -> bool:
        return line["checked"] or not k["completed"]

    result: dict[int, tuple[str, float, str]] = {}
    used: set[str] = set()
    for i, line in enumerate(lines):
        key = _match_key(line["text"])
        for k in known:
            if k["tid"] not in used and compatible(line, k) and _match_key(k["text"]) == key:
                result[i] = (k["tid"], 1.0, "exact")
                used.add(k["tid"])
                break

    rest_lines = [i for i in range(len(lines)) if i not in result]
    rest_known = [k for k in known if k["tid"] not in used]
    pairs = []
    for l_rank, i in enumerate(rest_lines):
        for k_rank, k in enumerate(rest_known):
            if not compatible(lines[i], k):
                continue
            sim   = text_similarity(lines[i]["text"], k["text"])
            score = sim + (ORDER_BONUS if l_rank == k_rank else 0.0)
            if score >= SIM_THRESHOLD:
                pairs.append((score, -abs(l_rank - k_rank), i, k["tid"], sim))
    for score, _, i, tid, sim in sorted(pairs, key=lambda p: (p[0], p[1]), reverse=True):
        if i in result or tid in used:
            continue
        result[i] = (tid, round(sim, 3), "similar")
        used.add(tid)
    return result


def recover_tids_in_body(body: str, known: list[dict]) -> tuple[str, list[dict]]:
    """
    Put lost tid markers back on the matching tid-less lines of a note.
    Only the marker is appended; the line is otherwise left as written.
    Returns (new_body, rematches) where each rematch is
    {"tid", "similarity", "how", "before", "after"}.
    """
    lines   = body.splitlines()
    tidless = [(idx, m) for idx, line in enumerate(lines)
               if (m := TASK_RE.match(line)) and m.group("tid") is None]
    if not tidless or not known:
        return body, []
    cands = [{"text": m.group("text").strip(), "checked": m.group("checked") in "xX"}
             for _, m in tidless]
    by_tid = {k["tid"]: k for k in known}
    rematches = []
    for pos, (tid, sim, how) in sorted(match_lost_tids(cands, known).items()):
        idx = tidless[pos][0]
        lines[idx] = _with_marker(lines[idx], tid)
        rematches.append({"tid": tid, "similarity": sim, "how": how,
                          "before": by_tid[tid]["text"], "after": cands[pos]["text"]})
    return _join(lines, body), rematches

def _task_line(indent: str, checked: bool, text: str, tid: str, bullet: str = "-") -> str:
    return f"{indent}{bullet} [{'x' if checked else ' '}] {text} <!-- tid:{tid} -->"

def _join(lines: list[str], original: str) -> str:
    """Rejoin lines, keeping the original note's final newline (or not)."""
    return "\n".join(lines) + ("\n" if original.endswith("\n") else "")

def _with_marker(line: str, tid: str) -> str:
    """Append a tid marker, leaving the rest of the line exactly as written."""
    return f"{line.rstrip()} <!-- tid:{tid} -->"

def inject_tids(body: str, existing: set) -> tuple[str, bool]:
    """Give every untagged task line a new tid. Only the marker is added."""
    lines, changed = body.splitlines(), False
    for i, line in enumerate(lines):
        m = TASK_RE.match(line)
        if m and m.group("tid") is None:
            lines[i] = _with_marker(line, gen_tid(existing))
            changed = True
    return (_join(lines, body), changed)

def mark_checked_in_body(body: str, tid: str, fallback_text: str = "") -> tuple[str, bool]:
    """Mark a task [x] in body, by tid first, then by text. Only the
    checkbox changes (plus the marker if the line had lost it)."""
    lines, changed = body.splitlines(), False
    for i, line in enumerate(lines):
        m = TASK_RE.match(line)
        if m and m.group("checked") not in "xX":
            match = (m.group("tid") == tid) if tid else False
            if not match and fallback_text:
                match = _norm(m.group("text")) == _norm(fallback_text)
            if match:
                box = m.start("checked")
                new = line[:box] + "x" + line[box + 1:]
                lines[i] = new if m.group("tid") or not tid else _with_marker(new, tid)
                changed = True
                break
    return (_join(lines, body), changed)


def update_task_line_in_body(body: str, tid: str, new_text: str, new_checked: bool) -> tuple[str, bool]:
    """
    Replace the text and checked state of the task line with the given tid.
    Only that line changes; its indent and bullet are kept.
    Returns (updated_body, was_modified).
    """
    lines, changed = body.splitlines(), False
    for i, line in enumerate(lines):
        m = TASK_RE.match(line)
        if m and m.group("tid") == tid:
            new_line = _task_line(m.group("indent"), new_checked, new_text, tid, m.group("bullet"))
            if new_line != line:
                lines[i] = new_line
                changed   = True
            break
    return (_join(lines, body), changed)

# ---------------------------------------------------------------------------
# Task list note helpers
# ---------------------------------------------------------------------------

def _empty_task_list(nb_name: str) -> str:
    return f"# {nb_name} — Task List\n\n---\n\n*No active tasks.*\n"


def get_or_create_view_note(client: JoplinClient, kind: str, nb_id: str, nb_name: str,
                            state: dict, dry_run: bool = False) -> str:
    """The id of this notebook's generated note of one kind (task_list, kanban,
    weekly): the one in the state map, else one with the title directly in the
    notebook, else a new one. Dry run: a placeholder id, nothing created."""
    map_key, title = next((m, t) for k, m, t in VIEW_KINDS if k == kind)
    notes  = state.setdefault(map_key, {})
    cached = notes.get(nb_id)
    if cached:
        try:
            if not client.get_note(cached).get("deleted_time"):
                return cached
            log.info(f"'{title}' for '{nb_name}' is in the trash: building a new one.")
        except JoplinUnreachable:
            raise
        except Exception:
            log.warning(f"Cached '{title}' {cached} for '{nb_name}' gone. Searching...")
    for c in client.search_notes_by_title(title):
        if c.get("parent_id") == nb_id and c.get("title") == title and not c.get("deleted_time"):
            notes[nb_id] = c["id"]
            log.info(f"Found existing '{title}' in '{nb_name}'.")
            return c["id"]
    if dry_run:
        notes[nb_id] = f"new-{kind}-{nb_id}"
        return notes[nb_id]
    empty = {"task_list": _empty_task_list, "kanban": _empty_kanban,
             "weekly": _empty_weekly_board}[kind](nb_name)
    note = client.create_note(title, empty, nb_id)
    notes[nb_id] = note["id"]
    log.info(f"Created '{title}' in '{nb_name}'.")
    return note["id"]


def _link_title(title: str) -> str:
    """A notebook title safe inside [...] of a Markdown link."""
    return title.replace("[", "(").replace("]", ")")


def rollup_suffix(task: dict) -> str:
    """' _(from [Home](:/id))_' for a roll-up row, '' for a home row. Kept outside the
    task text: strip_rollup_suffix removes it whenever a list line is read."""
    frm = task.get("from")
    if not frm:
        return ""
    return f" _(from [{_link_title(frm[0])}](:/{frm[1]}))_"


def from_line(card: dict) -> list[str]:
    frm = card.get("from")
    return [f"**From:** [{_link_title(frm[0])}](:/{frm[1]})"] if frm else []


def build_task_list_body(root_nb_name: str, source_groups: dict, now_str: str) -> str:
    """
    Build the task list note body from scratch.

    source_groups: {source_note_id: {title, sub_path, tasks: [{tid, text, from?}]}}
    Sections are sorted by source note title DESCENDING (newest date first).
    A task with "from" (home title, home note id) is a roll-up row: it gets the
    "(from <home>)" link after its text.
    """
    body = (
        f"# {root_nb_name} — Task List\n\n"
        "---\n"
    )
    date_str = datetime.now().strftime("%Y-%m-%d")
    for src_nid, group in sorted(source_groups.items(), key=lambda x: x[1]["title"], reverse=True):
        sub_part = f" — {group['sub_path']}" if group["sub_path"] else ""
        body += f"\n## [{group['title']}](:/{src_nid}){sub_part} — {date_str}\n"
        for task in group["tasks"]:
            body += f"- [ ] {task['text']}{rollup_suffix(task)} <!-- tid:{task['tid']} -->\n"
    return body

# ---------------------------------------------------------------------------
# Kanban read-back helpers
# ---------------------------------------------------------------------------

_KANBAN_TID_RE = re.compile(r'<!-- tid:([a-z0-9]{6}) -->')
_KANBAN_DUE_RE = re.compile(r'^\*\*Due:\*\*\s*(.+)$')


def parse_kanban_columns(body: str) -> dict[str, list[dict]]:
    """
    Parse a YesYouKan kanban body into a column → cards mapping.

    Returns:
        {column_name: [{"tid": str|None, "due": str}, ...]}

    H1 headings = columns.  H2 headings = card titles.
    Card description lines carry <!-- tid:xxx --> and **Due:** fields.
    Lines before the first real H1 (board title, last-synced) are skipped.
    The kanban-settings code block at the end is ignored.
    """
    columns: dict[str, list[dict]] = {}
    current_col:  str | None       = None
    current_card: dict | None      = None
    in_code_block                  = False

    for line in body.splitlines():
        stripped = line.strip()

        # Ignore the ```kanban-settings``` block
        if stripped.startswith("```"):
            in_code_block = not in_code_block
            continue
        if in_code_block:
            continue

        # H1 = column
        if stripped.startswith("# ") and not stripped.startswith("## "):
            col_name = stripped[2:].strip()
            # Skip any old-format board-title H1 that slipped through
            if "kanban board" in col_name.lower():
                continue
            # Strip leading emoji + space added by _column_label()
            # e.g. "🔵 Jason" → "Jason", "📥 Unassigned" → "Unassigned"
            col_name = re.sub(r'^[^\w\s]+\s+', '', col_name).strip()
            current_col  = col_name
            current_card = None
            if current_col not in columns:
                columns[current_col] = []

        # H2 = card title
        elif stripped.startswith("## ") and current_col is not None:
            current_card = {"tid": None, "due": ""}
            columns[current_col].append(current_card)

        # Card description lines
        elif current_card is not None:
            m = _KANBAN_TID_RE.search(stripped)
            if m:
                current_card["tid"] = m.group(1)
            m = _KANBAN_DUE_RE.match(stripped)
            if m:
                current_card["due"] = m.group(1).strip()

    return columns


# The due reader before the shared parser: stopped at the first comma. Only used to
# recognise cards built by that code (see shown_card_due).
_LEGACY_DUE_RE = re.compile(r'Due:\s*([^,;)\n]+)', re.IGNORECASE)


def legacy_card_due(text: str) -> str:
    """The **Due:** value the pre-fix code put on a card ("May 14" for "May 14, 2026")."""
    m = _LEGACY_DUE_RE.search(text)
    if not m:
        return ""
    due = m.group(1).strip()
    return "" if due.lower() in _UNASSIGNED_OWNERS else due


def shown_card_due(rec: dict, ref: str) -> str:
    """The **Due:** value the kanban card showed when it was last built. Records from
    before the comma fix have no card_due: their cards show the old, truncated value."""
    if "card_due" in rec:
        return rec["card_due"]
    return legacy_card_due(ref)


def update_owner_in_text(text: str, new_owner: str) -> str:
    """
    Replace the owner specification in task text with new_owner.

    Uses OWNER_REPLACE_RE which captures the full owner portion up to
    ", Due:" or ")" — handles single owners, slash-separated owners, and
    comma-separated multi-owner fields like:
        (Owner: Speaker 2 drafts, Speaker 1 structures, Due: Not identified)
        → (Owner: Jonathan, Due: Not identified)

    If no explicit (Owner: ...) field exists, appends one.
    """
    if OWNER_REPLACE_RE.search(text):
        return OWNER_REPLACE_RE.sub(f"(Owner: {new_owner}", text, count=1)
    return f"{text.rstrip()} (Owner: {new_owner})"


def update_due_in_text(text: str, new_due: str) -> str:
    """
    Replace the due value in task text with new_due, written "due: <new_due>".
    The whole value is replaced, commas included ("due: May 14, 2026"), using the
    shared due reader. No due yet: added inside the (Owner: ...) parenthetical,
    else as a standalone "(due: ...)" suffix.
    """
    span = te._find_due(text)
    if span:
        s, e, _ = span
        return f"{text[:s]}due: {new_due}{text[e:]}"
    m = re.search(r'\(Owner:[^)]+\)', text, re.I)
    if m:
        end = m.end()
        return text[:end - 1] + f", due: {new_due})" + text[end:]
    return f"{text.rstrip()} (due: {new_due})"


def _card_title(text: str) -> str:
    """
    Produce a concise Kanban card title from full task text.
    Strips owner prefix and trailing (Owner: X, Due: Y) metadata, caps at 80 chars.
    """
    t = text
    t = re.sub(r'^\*\*[^*]+\*\*\s*', '', t)                        # **Name:** prefix (colon inside or after)
    t = re.sub(r'^[A-Z][a-zA-Z]+(?:\s+[A-Z][a-zA-Z]+)?\s*:\s*', '', t)  # Name: prefix
    t = re.sub(r'\s*\(Owner:[^)]*\)', '', t)                         # (Owner: ...) suffix
    t = t.strip()
    return (t[:77] + "...") if len(t) > 80 else (t or text[:80])


# ---------------------------------------------------------------------------
# Kanban board note helpers  (YesYouKan format)
# ---------------------------------------------------------------------------

_KANBAN_SETTINGS_RE = re.compile(r'```kanban-settings.*?```', re.DOTALL)

# Emojis assigned to each person column on first encounter, cycling through
# this list so every owner gets a visually distinct colour indicator.
_OWNER_EMOJIS = ["🔵", "🟢", "🟡", "🟠", "🟣", "🔴", "⚪", "🟤"]


def extract_kanban_settings(body: str) -> str:
    """
    Extract the ```kanban-settings``` block verbatim from an existing kanban body.
    Returns the full block (including fences) so user-assigned column and card
    colours survive each rebuild.  Falls back to the default empty block if not found.
    """
    m = _KANBAN_SETTINGS_RE.search(body)
    if m:
        return m.group(0)
    return "```kanban-settings\n# Do not remove this block\n```"


def _urgency_prefix(due_str: str) -> str:
    """
    Return an emoji prefix based on how soon the due date is.
      ⚠️  overdue
      🔥  due within 3 days
      📅  due within 7 days
      (empty string) further out or unparseable
    """
    due_n = _normalize_date(due_str)
    if not due_n:
        return ""
    delta = (date.fromisoformat(due_n) - date.today()).days
    if delta < 0:
        return "⚠️ "
    if delta <= 3:
        return "🔥 "
    if delta <= 7:
        return "📅 "
    return ""


def _column_label(owner: str, emoji_map: dict) -> str:
    """
    Return a column heading with a consistent person emoji for each unique owner.
    Special columns get fixed emojis; person columns cycle through _OWNER_EMOJIS.
    """
    if owner == "Unassigned":
        return f"📥 {owner}"
    if owner.lower() == KANBAN_DONE_COLUMN.lower():
        return f"✅ {owner}"
    if owner not in emoji_map:
        emoji_map[owner] = _OWNER_EMOJIS[len(emoji_map) % len(_OWNER_EMOJIS)]
    return f"{emoji_map[owner]} {owner}"



def _empty_kanban(root_nb_name: str) -> str:
    return (
        f"**{root_nb_name} — Kanban Board**\n\n"
        "*No active tasks.*\n\n"
        "```kanban-settings\n"
        "# Do not remove this block\n"
        "```\n"
    )


def build_kanban_body(
    root_nb_name: str,
    source_groups: dict,
    now_str: str,
    existing_settings: str = None,
) -> str:
    """
    Build a YesYouKan-compatible Kanban board body from active task data.

    Visual improvements:
      - Column headers include a consistent emoji per owner (🔵 Jason, 🟢 Harish…)
        with fixed emojis for special columns (📥 Unassigned, ✅ Done).
      - Card titles are prefixed with an urgency indicator:
          ⚠️  overdue  |  🔥 due ≤3 days  |  📅 due ≤7 days
      - existing_settings: the raw ```kanban-settings``` block extracted from the
        previous kanban body so user-assigned colours survive the rebuild.
    """
    owner_cards: dict[str, list] = {}

    for src_nid, group in source_groups.items():
        for task in group["tasks"]:
            owners = extract_owners(task["text"])
            due    = extract_due(task["text"])
            card   = {
                "title":        _card_title(task["text"]),
                "due":          due,
                "urgency":      _urgency_prefix(due),
                "source_title": group["title"],
                "source_nid":   src_nid,
                "sub_path":     group.get("sub_path", ""),
                "tid":          task["tid"],
                "from":         task.get("from"),
            }
            for owner in owners:
                owner_cards.setdefault(owner, []).append(card)

    if not owner_cards:
        return _empty_kanban(root_nb_name)

    sorted_owners = sorted(
        owner_cards.keys(),
        key=lambda x: ("\xff" + x) if x == "Unassigned" else x.lower(),
    )

    # Stable emoji assignment: build map in sorted order so same owner always
    # gets the same emoji across rebuilds.
    emoji_map: dict[str, str] = {}

    lines = [
        f"**{root_nb_name} — Kanban Board**",
        "",
    ]

    for owner in sorted_owners:
        col_label = _column_label(owner, emoji_map)
        lines.append(f"# {col_label}")
        cards = sorted(owner_cards[owner], key=lambda c: c["source_title"], reverse=True)
        for card in cards:
            sub_part   = f" — {card['sub_path']}" if card["sub_path"] else ""
            card_title = f"{card['urgency']}{card['title']}"
            lines.append(f"## {card_title}")
            if card["due"]:
                lines.append(f"**Due:** {card['due']}")
            lines.append(
                f"**Source:** [{card['source_title']}](:/{card['source_nid']}){sub_part}"
            )
            lines += from_line(card)
            lines.append(f"<!-- tid:{card['tid']} -->")
            lines.append("")

    # Done column — always present as a drag target for completion
    lines += ["", f"# ✅ {KANBAN_DONE_COLUMN}", ""]

    # Preserve user-assigned colours from the previous build
    settings = existing_settings or "```kanban-settings\n# Do not remove this block\n```"
    lines += [settings, ""]
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Weekly board helpers  (00 - Weekly Board, one global note)
# ---------------------------------------------------------------------------

def _date_column_name(d: date) -> str:
    """Format a date as a YesYouKan column name, e.g. '2026-05-07 Wed'."""
    return d.strftime("%Y-%m-%d %a")


def _parse_column_date(col_name: str) -> Optional[str]:
    """
    Extract the YYYY-MM-DD portion from a weekly board column name.
    Returns None for non-date columns (No Due Date, Done, etc.).
    """
    m = re.match(r'(\d{4}-\d{2}-\d{2})', col_name.strip())
    return m.group(1) if m else None


def _weekly_card_lines(card: dict) -> list[str]:
    """Render card lines for the weekly board."""
    sub_part = f" — {card['sub_path']}" if card["sub_path"] else ""
    lines    = [f"## {card['urgency']}{card['title']}"]
    if card["due"]:
        lines.append(f"**Due:** {card['due']}")
    if card["owner"]:
        lines.append(f"**Owner:** {card['owner']}")
    lines.append(
        f"**Source:** [{card['source_title']}](:/{card['source_nid']}){sub_part}"
    )
    lines += from_line(card)
    lines.append(f"<!-- tid:{card['tid']} -->")
    lines.append("")
    return lines


def _empty_weekly_board(root_nb_name: str) -> str:
    return (
        f"**{root_nb_name} — Weekly Board**\n\n"
        "*No active tasks.*\n\n"
        "```kanban-settings\n"
        "# Do not remove this block\n"
        "```\n"
    )


def build_weekly_board_body(
    root_nb_name: str,
    source_groups: dict,
    now_str: str,
    existing_settings: str = None,
) -> str:
    """
    Build a per-notebook weekly board body from active task data.

    Column layout (left → right):
      ⚠️ Overdue       — past due
      📥 No Due Date   — tasks with no usable date only
      YYYY-MM-DD ddd   — one column per day for the rolling NUM_DAYS_LOOKAHEAD-day window
      ⏩ Later          — dated after the last day column, sorted by due date
      ✅ Done          — drag target for completion

    Mirrors build_kanban_body but organises by due date instead of owner.
    Within each day column and No Due Date, cards are sorted by source note title.
    Drags (run_sync phase 2c): into a day sets that date, into No Due Date clears it, into
    Later changes nothing.
    """
    today      = date.today()
    window     = [today + timedelta(days=i) for i in range(NUM_DAYS_LOOKAHEAD)]
    window_set = {d.strftime("%Y-%m-%d") for d in window}

    dated:   dict[str, list] = {_date_column_name(d): [] for d in window}
    overdue: list             = []
    no_date: list             = []
    later:   list             = []

    for src_nid, group in source_groups.items():
        for task in group["tasks"]:
            due    = extract_due(task["text"])
            due_n  = _normalize_date(due)
            owners = extract_owners(task["text"])
            owner  = owners[0] if owners and owners[0] != "Unassigned" else ""

            card = {
                "tid":          task["tid"],
                "title":        _card_title(task["text"]),
                "due":          due,
                "urgency":      _urgency_prefix(due),
                "owner":        owner,
                "source_title": group["title"],
                "source_nid":   src_nid,
                "sub_path":     group.get("sub_path", ""),
                "from":         task.get("from"),
            }

            if due_n:
                due_date = date.fromisoformat(due_n)
                if due_date < today:
                    overdue.append(card)
                elif due_n in window_set:
                    dated[_date_column_name(due_date)].append(card)
                else:
                    card["due_n"] = due_n
                    later.append(card)     # after the last day column
            else:
                no_date.append(card)

    if not any(dated.values()) and not overdue and not no_date and not later:
        return _empty_weekly_board(root_nb_name)

    lines = [
        f"**{root_nb_name} — Weekly Board**",
        "",
    ]

    # Overdue column — past-due tasks, always leftmost so they're impossible to miss
    lines.append("# ⚠️ Overdue")
    for card in sorted(overdue, key=lambda c: (c["due"], c["source_title"])):
        lines += _weekly_card_lines(card)
    lines.append("")

    # No Due Date holding area — tasks with no usable date
    lines.append(f"# 📥 {NO_DUE_COLUMN}")
    for card in sorted(no_date, key=lambda c: c["source_title"]):
        lines += _weekly_card_lines(card)
    lines.append("")

    # NUM_DAYS_LOOKAHEAD-day date columns
    for d in window:
        col = _date_column_name(d)
        lines.append(f"# {col}")
        for card in sorted(dated.get(col, []), key=lambda c: c["source_title"]):
            lines += _weekly_card_lines(card)
        lines.append("")

    # Later — dated after the last day column, soonest first
    lines.append(f"# ⏩ {LATER_COLUMN}")
    for card in sorted(later, key=lambda c: (c["due_n"], c["source_title"])):
        lines += _weekly_card_lines(card)
    lines.append("")

    lines += [f"# ✅ {KANBAN_DONE_COLUMN}", ""]

    settings = existing_settings or "```kanban-settings\n# Do not remove this block\n```"
    lines += [settings, ""]
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Three-way merge between source notes and the generated notes
# ---------------------------------------------------------------------------
#
# Each active task keeps rec["base"]: the task text as of the last successful
# run, i.e. what the source note and all three generated notes held when that
# run finished. Direction is decided per tid by comparing both sides to it:
#
#   source changed, lists unchanged -> source wins, lists are rebuilt
#   lists changed,  source unchanged -> the list edit is written to the source
#   both changed                     -> source wins; the list version is logged
#                                       to conflicts.log
#   neither                          -> nothing is written
#
# A missing base (first run, new task) means source wins. Differences in
# whitespace alone never count as a change.

BASE_VERSION = 1   # state["base_version"]; absent => migration run
BACKUP_KEEP  = 40  # dated state/config copies kept in STATE_DIR/backups


def merge_line(base: Optional[str], src: str, cand: Optional[str]) -> tuple[str, str]:
    """
    Decide the task text from the stored base, the current source line and
    the version implied by the generated notes (cand, None if none seen).

    Returns (final_text, outcome), outcome one of:
      "new"      no base: source wins
      "none"     neither side changed (final is the base text)
      "source"   only the source changed (or both made the same change)
      "list"     only the generated notes changed: final is their version
      "conflict" both changed differently: source wins
    """
    if base is None:
        return src, "new"
    src_changed  = _norm_cmp(src) != _norm_cmp(base)
    list_changed = cand is not None and _norm_cmp(cand) != _norm_cmp(base)
    if src_changed:
        if list_changed and _norm_cmp(cand) != _norm_cmp(src):
            return src, "conflict"
        return src, "source"
    if list_changed:
        return cand.strip(), "list"
    return base, "none"


def compose_list_version(
    ref: str,
    tl_text: Optional[str] = None,
    owner_col: Optional[str] = None,
    card_due: Optional[str] = None,
    weekly_due: Optional[str] = None,
) -> tuple[str, list[str]]:
    """
    Apply the edits seen in the generated notes to the reference text.
    Returns (candidate_text, origins) where origins names the notes that
    contributed an edit. candidate == ref when nothing was edited.
    """
    cand, origins = ref, []
    if tl_text is not None and _norm_cmp(tl_text) != _norm_cmp(ref):
        cand = _unescape_md(tl_text).strip()
        origins.append(TASK_LIST_TITLE)
    if owner_col is not None:
        cand = update_owner_in_text(
            cand, "Not specified" if owner_col == "Unassigned" else owner_col)
        origins.append(KANBAN_TITLE)
    if card_due is not None:
        cand = update_due_in_text(cand, card_due)
        origins.append(KANBAN_TITLE)
    if weekly_due is not None:
        cand = update_due_in_text(cand, weekly_due)
        origins.append(WEEKLY_BOARD_TITLE)
    return cand, list(dict.fromkeys(origins))


def calendar_columns_for(text: str, today: Optional[date] = None) -> list[str]:
    """The weekly-board column a task with this text is rendered in."""
    today = today or date.today()
    due_n = _normalize_date(extract_due(text))
    if not due_n:
        return [NO_DUE_COLUMN]
    due_date = date.fromisoformat(due_n)
    if due_date < today:
        return ["Overdue"]
    if (due_date - today).days < NUM_DAYS_LOOKAHEAD:
        return [due_n]
    return [LATER_COLUMN]


def _same_content(old: Optional[str], new: str, loose: bool) -> bool:
    """True when writing `new` over `old` would not change the note.
    loose (generated notes only): ignore whitespace runs and blank lines."""
    if old is None:
        return False
    if old == new:
        return True
    if not loose:
        return False
    return _loose_lines(old) == _loose_lines(new)


_HR_RE     = re.compile(r'^\s*([-*_])(?:\s*\1){2,}\s*$')
_BULLET_RE = re.compile(r'^(\s*)[*+] \[')
_TID_MARK  = re.compile(r'\s*<!-- tid:[a-z0-9]{6} -->')

def _loose_lines(body: str) -> list[str]:
    """A generated note's lines with Rich Text differences removed: tid
    markers, '* * *' rules, '*' bullets, escapes, quotes, whitespace."""
    out = []
    for line in body.splitlines():
        if not line.strip():
            continue
        if _HR_RE.match(line):
            out.append("---")
            continue
        line = _BULLET_RE.sub(r'\1- [', _TID_MARK.sub("", line))
        out.append(_norm_ws(_unescape_md(line)))
    return out


def append_conflicts(conflicts: list[dict]) -> None:
    if not conflicts:
        return
    try:
        with open(CONFLICTS_FILE, "a") as f:
            for c in conflicts:
                f.write(json.dumps(c, ensure_ascii=False) + "\n")
        os.chmod(CONFLICTS_FILE, 0o600)
    except OSError as e:
        log.error(f"Could not write conflicts log: {e}")


def backup_state_files(keep: int = BACKUP_KEEP) -> Optional[Path]:
    """Copy state.json and config.json to STATE_DIR/backups with a timestamp,
    keeping the newest `keep` copies of each. Returns the backup dir."""
    bdir  = STATE_DIR / "backups"
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    try:
        bdir.mkdir(parents=True, exist_ok=True)
        os.chmod(bdir, stat.S_IRWXU)   # owner-only directory (rwx------)
        for f in (STATE_FILE, CONFIG_FILE):
            if f.exists():
                dest = bdir / f"{f.stem}-{stamp}{f.suffix}"
                shutil.copy2(f, dest)
                os.chmod(dest, 0o600)
        for stem in (STATE_FILE.stem, CONFIG_FILE.stem):
            old = sorted(bdir.glob(f"{stem}-*.json"))
            for p in old[:-keep] if keep > 0 else old:
                p.unlink()
    except OSError as e:
        log.error(f"Backup failed: {e}")
        return None
    return bdir


def format_plan(planned: list[str], baseline: dict, bodies: dict, titles: dict,
                managed: set, conflicts: list[dict], deletes: Optional[list[dict]] = None,
                gone: Optional[list[dict]] = None, warning: Optional[str] = None,
                reopened: Optional[list[str]] = None, retried: Optional[list[str]] = None,
                reasons: Optional[dict] = None, held: Optional[dict] = None) -> str:
    """Human-readable list of the writes a run would make."""
    out = ["", "=== DRY RUN: planned writes (nothing was written) ==="]
    sources   = [n for n in planned if n not in managed]
    generated = [n for n in planned if n in managed]
    deletes   = deletes or []

    def diff(nid: str, limit: int) -> list[str]:
        old = (baseline.get(nid) or "").splitlines()
        new = bodies[nid].splitlines()
        lines = [l for l in difflib.unified_diff(old, new, lineterm="", n=0)
                 if not l.startswith(("---", "+++", "@@"))]
        if len(lines) > limit:
            lines = lines[:limit] + [f"... {len(lines) - limit} more changed line(s)"]
        return ["      " + l for l in lines]

    out.append(f"Source notes to write: {len(sources)}")
    for nid in sources:
        why = "; ".join((reasons or {}).get(nid) or [])
        out.append(f"  '{titles.get(nid, '?')}' ({nid[:8]}){': ' + why if why else ''}")
        out += diff(nid, 200)
    held = held or {}
    out.append(f"Source notes held (edited within the quiet period, written by a later pass): {len(held)}")
    for nid, why in sorted(held.items()):
        out.append(f"  '{titles.get(nid, '?')}' ({nid[:8]}): {'; '.join(why)}")
    out.append(f"Generated notes to write: {len(generated)}")
    for nid in generated:
        label = titles.get(nid) or ("(new note)" if baseline.get(nid) is None else "?")
        new = " (new note)" if baseline.get(nid) is None else ""
        out.append(f"  '{label}' ({nid[:8]}){new}")
        out += diff(nid, 30)
    out.append(f"Generated notes to delete: {len(deletes)}")
    for d in deletes:
        out.append(f"  '{d['title']}' in '{d['notebook']}' ({d['note_id'][:8]}): "
                   f"{d['why']}")
    out.append(f"Conflicts to log: {len(conflicts)}")
    for c in conflicts:
        out.append(f"  [{c['tid']}] '{c['note_title']}' ({c['reason']})")
        if c.get("copy_notebook"):
            out.append(f"      copy in '{c['copy_notebook']}', home '{c.get('home_notebook') or '-'}'")
        out.append(f"      source (kept): {c['source_text']}")
        out.append(f"      {c['list_origin'] or 'lists'} (dropped): {c['list_text']}")
    gone = gone or []
    out.append(f"Tasks to hide (source note in the trash or deleted): {len(gone)}")
    for g in gone:
        out.append(f"  [{g['tid']}] '{g['note_title']}' ({g['note_id'][:8]}): {g['text'][:90]}")
    out.append(f"Tasks reopened (unticked in the source note): {len(reopened or [])}")
    for tid in reopened or []:
        out.append(f"  [{tid}]")
    out.append(f"Completions ticked again in the source note: {len(retried or [])}")
    for tid in retried or []:
        out.append(f"  [{tid}]")
    if warning:
        out.append(f"WARNING: {warning}")
    if not planned and not conflicts and not deletes and not gone and not reopened:
        out.append("Nothing to write.")
    return "\n".join(out)


# ---------------------------------------------------------------------------
# Core sync
# ---------------------------------------------------------------------------

ROLLUP_REASON = "edit in a roll-up copy: not applied (edit it in the home list or board)"


def run_sync(client: JoplinClient, state: dict, target_note_id: Optional[str] = None,
             dry_run: bool = False, quiet_minutes: int = 0, now_ms: Optional[int] = None) -> dict:
    """
    One sync pass. Returns a summary:
      {"planned": [note ids], "source_writes": [note ids], "failed": [note ids],
       "held": {note id: [reasons]},
       "conflicts": [dict], "deleted": [dict], "rollup_rejected": int,
       "migration": bool, "views_migrated": bool, "plan": str}
    With dry_run nothing is written to Joplin, the conflicts log, the views file or bases.

    Tracking (sweep, tids, merge) covers every notebook except Trash. The 00 notes
    follow the views config: home = nearest selected notebook at or above the task's
    notebook; roll-up copies in selected ancestors with include_subnotebooks. Text,
    owner and due edits count only from the home copies; completion from any copy.

    Quiet period (T40): a source note whose updated_time is less than quiet_minutes old is
    never written. Its writes (tid injection, a tick from a view, an edit from a view) are
    held and done by the first pass after the note goes quiet; the 00 notes show the change
    at once. Stops Joplin conflict copies when the laptop edits a note again before it has
    pulled Task Sync's write. 0 turns the check off. now_ms: the clock (tests).
    """
    now_iso   = datetime.now(timezone.utc).isoformat()
    if now_ms is None:
        now_ms = int(datetime.now(timezone.utc).timestamp() * 1000)
    quiet_ms = max(0, int(quiet_minutes or 0)) * 60_000
    now_str   = datetime.now().strftime("%Y-%m-%d %H:%M")
    now_local = datetime.now().astimezone().isoformat(timespec="seconds")

    nb_map    = build_notebook_map(client)
    parents   = {i: nb.get("parent_id") or "" for i, nb in nb_map.items()}
    nb_titles = {i: nb.get("title", "") for i, nb in nb_map.items()}

    # A broken views file stops the run here, before anything is written or deleted.
    view_conf, views_migrated = load_views_config(list(nb_map.values()))
    eff = vc.effective(view_conf, parents, nb_titles)
    if views_migrated:
        log.info(f"No views config at {views_path()}: built one from config.json "
                 f"({len(eff)} root notebook(s) with all three views).")

    def nb_name(nb_id: Optional[str]) -> str:
        return nb_map.get(nb_id or "", {}).get("title", "Unknown")

    def in_trash(nb_id: str) -> bool:
        return vc.in_trash(nb_id, parents, nb_titles)

    def routing(nb_id: str) -> tuple:
        return vc.route(nb_id, parents, eff)

    # Migration: state written before per-line bases existed. Seed bases from
    # the source notes and write nothing to any source note this run.
    migrating = state.get("base_version") != BASE_VERSION
    if migrating:
        log.info("MIGRATION: no stored line bases yet. Seeding them from the "
                 "source notes; no source note is written this run.")
    full_sweep = state.get("sweep_scope") != SWEEP_SCOPE

    body_cache:  dict[str, str]           = {}
    baseline:    dict[str, Optional[str]] = {}   # note body as Joplin holds it now
    titles:      dict[str, str]           = {}
    note_parent: dict[str, str]           = {}   # note id -> notebook id, as read this run
    dirty:       set[str]                 = set()
    conflicts:   list[dict]               = []

    def managed_ids() -> set:
        out = set()
        for _, map_key, _ in VIEW_KINDS:
            out |= set(state.get(map_key, {}).values())
        return out

    unreadable: set[str] = set()
    note_upd:      dict[str, int] = {}   # note id -> updated_time as read this pass (quiet check)
    reasons:       dict[str, list] = {}  # source note id -> why it is written this pass
    held:          dict[str, list] = {}  # source note id -> writes held for the quiet period
    held_edits:    set[str] = set()      # tids whose list edit waits: base not advanced
    seen_times:    dict[str, int] = {}   # note id -> updated_time it was swept at
    written_times: dict[str, int] = {}   # note id -> updated_time after our own write

    def read_body(nid: str) -> str:
        """The note body (cached for the pass). NoteNotFound: deleted. NoteUnreadable: state
        unknown, counted; past UNREADABLE_MAX notes Joplin counts as unreachable.
        JoplinUnreachable always ends the pass (run_once saves nothing)."""
        if nid not in body_cache:
            try:
                note = client.get_note(nid)
            except NoteUnreadable:
                unreadable.add(nid)
                if len(unreadable) > UNREADABLE_MAX:
                    raise JoplinUnreachable(f"{len(unreadable)} notes could not be read")
                raise
            body_cache[nid] = note["body"]
            baseline.setdefault(nid, note["body"])
            titles.setdefault(nid, note.get("title", ""))
            if note.get("parent_id") is not None:
                note_parent[nid] = note["parent_id"]
            if isinstance(note.get("updated_time"), int):
                note_upd.setdefault(nid, note["updated_time"])
        return body_cache[nid]

    def age_min(nid: str) -> Optional[float]:
        t = note_upd.get(nid)
        return None if t is None else (now_ms - t) / 60_000

    def is_young(nid: str) -> bool:
        """Edited (by anyone, Task Sync included) less than the quiet period ago."""
        return quiet_ms > 0 and isinstance(note_upd.get(nid), int) and now_ms - note_upd[nid] < quiet_ms

    def write_body(nid: str, body: str, reason: Optional[str] = None) -> bool:
        """Queue a write for Phase 5. False when it is not queued: a source note in its quiet
        period (held: the body is kept in memory for this pass, the write is done by a later
        pass) or the migration pass. True when queued, or when there is nothing to write."""
        if migrating and nid not in managed_ids():
            # Kept in memory (restored tids still count this run), never written.
            body_cache[nid] = body
            log.info(f"  Migration: not writing source note '{titles.get(nid, nid)}'.")
            return False
        # Skip the write when it would not change the note. Rewriting an
        # unchanged note bumps its revision and makes every client re-sync it.
        if nid not in baseline:
            try:
                note = client.get_note(nid)
                baseline[nid] = note["body"]
                titles.setdefault(nid, note.get("title", ""))
                if isinstance(note.get("updated_time"), int):
                    note_upd.setdefault(nid, note["updated_time"])
            except JoplinUnreachable:
                raise
            except Exception:
                baseline[nid] = None
        managed = nid in managed_ids()
        body_cache[nid] = body
        if _same_content(baseline.get(nid), body, loose=managed):
            dirty.discard(nid)
            reasons.pop(nid, None)
            held.pop(nid, None)
            return True
        if not managed and is_young(nid):
            dirty.discard(nid)
            held.setdefault(nid, []).append(reason or "unspecified")
            return False
        dirty.add(nid)
        if not managed:
            reasons.setdefault(nid, []).append(reason or "unspecified")
        return True

    def add_conflict(tid: str, src_text: str, list_text: str,
                     origins: list[str], reason: str, extra: Optional[dict] = None) -> None:
        rec = state["tasks"].get(tid, {})
        conflicts.append({
            "time":        now_local,
            "note_id":     rec.get("source_note_id"),
            "note_title":  rec.get("source_note_title"),
            "tid":         tid,
            "source_text": src_text,
            "list_text":   list_text,
            "list_origin": ", ".join(origins),
            "reason":      reason,
            **(extra or {}),
        })
        where = f" in the copy in '{extra['copy_notebook']}'" if extra and extra.get("copy_notebook") else ""
        log.warning(f"  Conflict [{tid}] in '{rec.get('source_note_title')}'{where}: {reason}. "
                    f"Kept source, dropped {', '.join(origins) or 'list'} version.")

    existing_tids: set = set(state["tasks"].keys())

    # Text each task had before this run touched state. With a stored base
    # this is the base; during migration it is the last-known text.
    prev_text: dict[str, str] = {tid: rec.get("text", "") for tid, rec in state["tasks"].items()}

    def ref_text(tid: str) -> Optional[str]:
        rec = state["tasks"].get(tid, {})
        if rec.get("base") is not None:
            return rec["base"]
        return prev_text.get(tid)

    def prev_home(tid: str) -> Optional[str]:
        """Where the task was home when its copies were last built (the copies read
        this run were built then). Records from before views: today's routing."""
        rec = state["tasks"][tid]
        if "home_id" in rec:
            return rec["home_id"]
        return routing(rec.get("source_notebook_id", ""))[0]

    def shown_before(rec: dict) -> list:
        if rec.get("shown_in") is not None:
            return rec["shown_in"]
        return [rec["root_notebook_id"]] if rec.get("root_notebook_id") else []

    def log_rematch(r: dict, where: str) -> None:
        log.info(f"  Re-matched [{r['tid']}] in '{where}' ({r['how']}, similarity "
                 f"{r['similarity']:.2f}): '{r['before'][:70]}' -> '{r['after'][:70]}'")

    recovered: set[str] = set()

    def ensure_recovered(nid: str) -> None:
        """Once per source note: put back tid markers the editor dropped,
        before anything decides a task is new or removed."""
        if nid in recovered:
            return
        recovered.add(nid)
        try:
            body = read_body(nid)
        except JoplinUnreachable:
            raise
        except Exception:
            return
        tasks   = parse_tasks(body)
        present = {t["tid"] for t in tasks if t["tid"]}
        if all(t["tid"] for t in tasks):
            return
        # A completion still on its way to the source counts as open here, so its unticked
        # line keeps its tid instead of getting a new one (and a duplicate task).
        known = [{"tid": tid, "text": ref_text(tid) or rec.get("text", ""),
                  "completed": bool(rec.get("completed")) and not rec.get("done_pending")}
                 for tid, rec in state["tasks"].items()
                 if rec.get("source_note_id") == nid and tid not in present]
        new_body, rematches = recover_tids_in_body(body, known)
        for r in rematches:
            log_rematch(r, titles.get(nid, nid))
        # In memory only: a note is never written just to put markers back.
        # They ride along when the note is written for a real change.
        if rematches:
            body_cache[nid] = new_body

    def complete_from_view(tid: str, view: str, view_text: str) -> None:
        """A view (home or roll-up copy) marked the task done: check it in the
        source note. Until that write has landed the task is done_pending: an
        unticked source line then means "retry the tick", never "reopen"."""
        rec = state["tasks"][tid]
        if migrating:
            add_conflict(tid, rec.get("text", ""), f"[x] {view_text}", [view],
                         "migration: completion not applied, re-check it")
            return
        src_nid = rec["source_note_id"]
        rec["completed"] = True
        log.info(f"Task [{tid}] completed via {view}.")
        try:
            ensure_recovered(src_nid)
            src_body = read_body(src_nid)
        except NoteNotFound:
            log.info(f"  Source note for [{tid}] was deleted: nothing to tick.")
            return
        except NoteUnreadable as e:
            rec["done_pending"] = True
            log.warning(f"  Could not read the source note for [{tid}] ({e}): tick retried next pass.")
            return
        new_src, changed = mark_checked_in_body(src_body, tid, ref_text(tid) or rec["text"])
        if changed:
            rec["done_pending"] = True      # cleared in Phase 5 once the write lands
            if write_body(src_nid, new_src, f"completion [{tid}] from {view}"):
                log.info(f"  Propagated completion to source note for [{tid}].")
            else:
                log.info(f"  Completion of [{tid}] held: the source note is in its quiet period.")
        else:
            line = next((t for t in parse_tasks(src_body) if t["tid"] == tid), None)
            if line is not None and line["checked"]:
                rec["src_checked"] = True

    # -----------------------------------------------------------------------
    # Phase 1: Sweep updated source notes in every notebook except Trash:
    # inject tids, register new tasks.
    # -----------------------------------------------------------------------
    # -----------------------------------------------------------------------
    # Phase 0: which notes are live. Joplin's listing leaves trashed notes out, so a
    # trashed source note is never swept again: its tasks are hidden after Phase 1
    # (flag source_gone, not completed) and come back, same tids, if it is restored.
    # Only a complete listing counts; a targeted run skips this.
    # -----------------------------------------------------------------------
    gone_list: list[dict] = []
    warning:   Optional[str] = None
    live:      Optional[set] = None
    live_times: Optional[dict] = None
    returned:  list[str] = []
    if not target_note_id:
        try:
            live_times = client.get_live_notes()
            live = set(live_times)
        except JoplinUnreachable:
            raise
        except Exception as e:
            warning = (f"Note listing incomplete ({redact(str(e))[:120]}): trash detection "
                       f"skipped this pass.")
            log.warning(warning)
    if live is not None:
        for _, map_key, view_title in VIEW_KINDS:
            view_map = state.get(map_key, {})
            for vnb, vnid in list(view_map.items()):
                if vnid not in live:
                    log.info(f"'{view_title}' in '{nb_name(vnb)}' is in the trash or deleted: "
                             f"building a new one.")
                    del view_map[vnb]
        back: dict[str, list] = {}
        for tid, rec in state["tasks"].items():
            if rec.get("source_gone") and rec.get("source_note_id") in live:
                back.setdefault(rec["source_note_id"], []).append(rec)
        for nid, recs in back.items():
            for rec in recs:
                rec.pop("source_gone", None)
            log.info(f"Source note '{recs[0].get('source_note_title', nid)}' is back from the "
                     f"trash: {len(recs)} task(s) shown again.")
            returned.append(nid)

    # One time (state["src_checked_backfill"]): record, for every completed task, whether its
    # source line is ticked now. Only a line seen ticked can be unticked into a reopen; a task
    # whose line is unticked already (closed by mistake earlier) is never reopened by a pass.
    # Reads only; never writes a note.
    if live is not None and state.get("src_checked_backfill") != SRC_CHECKED_BACKFILL and not migrating:
        need: dict[str, list] = {}
        for tid, rec in state["tasks"].items():
            if (rec.get("completed") and "src_checked" not in rec and not rec.get("source_gone")
                    and rec.get("source_note_id") in live):
                need.setdefault(rec["source_note_id"], []).append(tid)
        seen = 0
        for nid, tids in need.items():
            try:
                ensure_recovered(nid)
                body = read_body(nid)
            except (NoteNotFound, NoteUnreadable):
                continue
            ticks = {t["tid"]: t["checked"] for t in parse_tasks(body) if t["tid"]}
            for tid in tids:
                if tid in ticks:
                    state["tasks"][tid]["src_checked"] = ticks[tid]
                    seen += 1
        state["src_checked_backfill"] = SRC_CHECKED_BACKFILL
        log.info(f"Recorded the source tick state of {seen} completed task(s) in {len(need)} "
                 f"note(s) (one time).")

    carry_done = set(state.pop("carry_completed", None) or [])
    reopened: list[str] = []

    # Source notes with writes held by the quiet period (T40): read again every pass, even when
    # their updated_time has not changed, until the write lands.
    hold_notes = set(state.get("held_notes") or {})
    hold_notes |= {r.get("source_note_id") for r in state["tasks"].values()
                   if r.get("tid_pending") and not r.get("source_gone")}
    hold_notes.discard(None)
    pending_drop: list[str] = []

    saved_times = state.get("note_times")
    if target_note_id:
        raw_notes = [client.get_note(target_note_id)]
        log.info(f"Targeted sync for note {target_note_id}.")
    elif live_times is not None and saved_times is not None and not full_sweep and not migrating:
        # Late-sync fix: sweep every note that is new or whose updated_time differs (older or
        # newer) from the one it had when it was last swept. A note that reaches headless
        # Joplin late keeps its desktop edit time, often older than last_run, so "updated since
        # last_run" missed it. The 00 notes are never swept.
        skip = {vnid for _, map_key, _ in VIEW_KINDS for vnid in state.get(map_key, {}).values()}
        changed = [nid for nid, t in live_times.items()
                   if nid not in skip and saved_times.get(nid) != t]
        changed += [nid for nid in returned if nid not in changed]
        changed += [nid for nid in sorted(hold_notes) if nid in live_times and nid not in changed]
        if len(changed) > SWEEP_FETCH_ALL:
            want = set(changed)
            raw_notes = [n for n in client.get_all_notes() if n["id"] in want]
        else:
            raw_notes = []
            for nid in changed:
                try:
                    raw_notes.append(client.get_note(nid))
                except NoteNotFound:
                    continue
                except NoteUnreadable as e:
                    unreadable.add(nid)
                    if len(unreadable) > UNREADABLE_MAX:
                        raise JoplinUnreachable(f"{len(unreadable)} notes could not be read")
                    log.warning(f"Could not read note {nid} ({e}): swept next pass.")
            raw_notes.sort(key=lambda n: n.get("updated_time") or 0, reverse=True)
        log.info(f"Sweep: {len(raw_notes)} note(s) new or changed since their last sweep.")
    else:
        since_ms = None
        if state["last_run"] and not full_sweep and (saved_times is not None or live_times is None):
            since_ms = int(datetime.fromisoformat(state["last_run"]).timestamp() * 1000)
        if full_sweep:
            log.info("Full sweep: tracking now covers every notebook except Trash.")
        elif since_ms is None and live_times is not None and saved_times is None:
            log.info("First pass with per-note sweep times: sweeping every note.")
        raw_notes = client.get_all_notes(since_ms=since_ms)
        swept = {n["id"] for n in raw_notes}
        for nid in returned + sorted(hold_notes - set(returned)):
            # a restore need not change updated_time; a held note must be read again
            if nid not in swept:
                try:
                    raw_notes.append(client.get_note(nid))
                except JoplinUnreachable:
                    raise
                except Exception as e:
                    log.warning(f"Could not read restored note {nid}: {e}")
        log.info(f"Sweep: {len(raw_notes)} notes to process.")

    for note in raw_notes:
        nid        = note["id"]
        title      = note.get("title", "Untitled")
        nb_id      = note.get("parent_id", "")
        if isinstance(note.get("updated_time"), int):
            seen_times[nid] = note["updated_time"]

        if title in {TASK_LIST_TITLE, KANBAN_TITLE, WEEKLY_BOARD_TITLE} or title in EXCLUDED_NOTE_TITLES:
            continue
        if in_trash(nb_id):
            continue

        root_id = get_root_notebook(nb_id, nb_map).get("id", "")

        body_cache[nid] = note.get("body", "")
        baseline.setdefault(nid, body_cache[nid])
        recovered.discard(nid)      # the listing's body is fresh: recover its markers again
        titles[nid] = title
        note_parent[nid] = nb_id
        if isinstance(note.get("updated_time"), int):
            note_upd[nid] = note["updated_time"]

        # Put back tids the editor dropped (pending ones included: matched by text), then mint
        # tids only for lines that are really new (a source write, so not during migration).
        # Markers are written only for new or pending tids; a marker the editor dropped from a
        # task whose tid already reached the note is never written back on its own.
        ensure_recovered(nid)
        if not migrating:
            new_body, _ = inject_tids(body_cache[nid], existing_tids)
            in_joplin = {t["tid"] for t in parse_tasks(baseline.get(nid) or "") if t["tid"]}
            to_write = [t["tid"] for t in parse_tasks(new_body)
                        if t["tid"] and t["tid"] not in in_joplin
                        and (t["tid"] not in state["tasks"] or state["tasks"][t["tid"]].get("tid_pending"))]
            if to_write:
                if write_body(nid, new_body, f"tid injection [{', '.join(to_write)}]"):
                    log.info(f"Injected task IDs into '{title}'.")
                else:
                    log.info(f"Task IDs for '{title}' held: edited {age_min(nid):.0f} min ago "
                             f"(quiet period {quiet_ms // 60_000} min). Lists show the tasks now.")
            else:
                body_cache[nid] = new_body

        sub_path = get_sub_path(nb_id, root_id, nb_map)

        for task in parse_tasks(body_cache[nid]):
            tid = task["tid"]
            if tid is None:
                continue

            if tid not in state["tasks"]:
                # --full-reset: a task the old state had completed stays completed (its line
                # unticked or not), so a reset never reopens old tasks in bulk.
                carried = tid in carry_done and not task["checked"]
                state["tasks"][tid] = {
                    "source_note_id":    nid,
                    "source_note_title": title,
                    "source_notebook_id": nb_id,
                    "sub_notebook_path": sub_path,
                    "root_notebook_id":  root_id,
                    "text":              task["text"],
                    "completed":         task["checked"] or carried,
                    "src_checked":       task["checked"],
                    # Its marker is not in the note yet (cleared in Phase 5 when it lands). Until
                    # then the line is matched by text; if it no longer matches, this record is
                    # dropped and the line gets a tid of its own.
                    "tid_pending":       True,
                }
                if task["checked"]:
                    log.info(f"  Skipping already-completed [{tid}]: {task['text'][:60]}")
                elif carried:
                    log.info(f"  Kept [{tid}] completed from the state before the reset.")
                else:
                    log.info(f"  New task [{tid}]: {task['text'][:70]}")
            else:
                rec = state["tasks"][tid]
                rec["source_notebook_id"] = nb_id   # keep current; handles re-parenting
                if task["checked"]:
                    rec["src_checked"] = True
                    rec.pop("done_pending", None)
                    if not rec.get("completed"):
                        log.info(f"  Task [{tid}] checked in source note. Marking completed.")
                        rec["completed"] = True
                elif not rec.get("completed"):
                    rec["src_checked"] = False
                elif rec.get("done_pending"):
                    pass        # a completion from a view not in the source yet: retried below
                elif rec.get("src_checked") is True and not migrating:
                    # Seen ticked before, unticked now: the user reopened it.
                    rec["completed"]   = False
                    rec["src_checked"] = False
                    rec.pop("base", None)
                    reopened.append(tid)
                    log.info(f"  Task [{tid}] unticked in source note. Reopened.")
                else:
                    # Never seen ticked (closed by mistake before tick tracking): not reopened
                    # by a pass; --unticked-report lists it, --reopen opens it on request.
                    rec["src_checked"] = False

        # Detect deleted tasks: tids in state from this note no longer present
        note_tids = {t["tid"] for t in parse_tasks(body_cache[nid]) if t["tid"]}
        for tid, rec in state["tasks"].items():
            if rec.get("source_note_id") == nid and tid not in note_tids:
                if rec.get("tid_pending"):
                    # Never written to the note, and its line no longer matches (rewritten or
                    # removed): drop the tid. A rewritten line got its own tid above.
                    pending_drop.append(tid)
                    log.info(f"  Pending task [{tid}] matches no line in '{title}' now: dropped "
                             f"(a rewritten line is tracked as a new task).")
                elif not rec.get("completed"):
                    log.info(f"  Task [{tid}] removed from source note. Marking completed.")
                    rec["completed"] = True

    for tid in pending_drop:
        state["tasks"].pop(tid, None)
    pending_drop.clear()

    # Hide the tasks of source notes that are no longer live, within the safety cap.
    if live is not None:
        cand = {tid: rec for tid, rec in state["tasks"].items()
                if not rec.get("completed") and not rec.get("source_gone")
                and rec.get("source_note_id") not in live}
        if cand:
            active = sum(1 for r in state["tasks"].values()
                         if not r.get("completed") and not r.get("source_gone"))
            gone_notes = {r["source_note_id"] for r in cand.values()}
            if len(gone_notes) > GONE_MAX_NOTES or len(cand) > GONE_MAX_SHARE * active:
                warning = (f"Not hiding {len(cand)} of {active} active tasks from {len(gone_notes)} "
                           f"source notes in the trash or deleted: over the safety cap "
                           f"({GONE_MAX_NOTES} notes, {GONE_MAX_SHARE:.0%} of active tasks). "
                           f"Nothing hidden this pass; check Joplin.")
                log.warning(warning)
            else:
                for tid, rec in sorted(cand.items()):
                    rec["source_gone"] = True
                    gone_list.append({"tid": tid, "note_id": rec["source_note_id"],
                                      "note_title": rec.get("source_note_title", ""),
                                      "text": rec.get("text", "")})
                for nid in sorted(gone_notes):
                    n = sum(1 for g in gone_list if g["note_id"] == nid)
                    title = next(g["note_title"] for g in gone_list if g["note_id"] == nid)
                    log.info(f"Source note '{title}' is in the trash or deleted: {n} task(s) "
                             f"hidden from the 00 notes.")

    # Completions from a list or board whose tick has not reached the source note yet (a write
    # failed, or the note could not be read): tick it again. Only complete_from_view sets
    # done_pending, so an old completed record is never ticked into a note here.
    retried: list[str] = []
    for tid, rec in state["tasks"].items():
        if migrating or not rec.get("done_pending") or not rec.get("completed") or rec.get("source_gone"):
            continue
        nid = rec["source_note_id"]
        try:
            ensure_recovered(nid)
            body = read_body(nid)
        except NoteNotFound:
            rec.pop("done_pending", None)
            continue
        except NoteUnreadable:
            continue
        line = next((t for t in parse_tasks(body) if t["tid"] == tid), None)
        if line is None:
            rec.pop("done_pending", None)          # line removed: nothing left to tick
            continue
        if line["checked"]:
            rec.pop("done_pending", None)
            rec["src_checked"] = True
            continue
        new_body, changed = mark_checked_in_body(body, tid)
        if changed:
            if write_body(nid, new_body, f"completion retry [{tid}]"):
                retried.append(tid)
                log.info(f"  Completion of [{tid}] not in the source note yet: ticking it again.")
            else:
                log.info(f"  Completion of [{tid}] still held: the source note is in its quiet period.")

    # -----------------------------------------------------------------------
    # Phase 2: Read every generated note, per notebook. Checks and Done columns
    # complete the task (any copy). Text, owner and due as each copy shows them
    # are collected per notebook; Phase 3 decides which copy may change a task.
    # -----------------------------------------------------------------------
    copy_edits: dict[str, dict[str, dict]] = {}   # tid -> notebook -> {tl, owner, kdue, wdue}

    def note_edit(tid: str, nb: str, key: str, value: str, first: bool = False) -> None:
        e = copy_edits.setdefault(tid, {}).setdefault(nb, {})
        if first:
            e.setdefault(key, value)
        else:
            e[key] = value

    # 2a: task lists. Roll-up rows carry "(from <home>)": stripped on read.
    for tl_nb, tl_nid in list(state.get("notebook_task_lists", {}).items()):
        try:
            tl_body = read_body(tl_nid)
        except JoplinUnreachable:
            raise
        except Exception:
            continue

        tl_tasks = parse_tasks(tl_body)
        for t in tl_tasks:
            t["text"] = strip_rollup_suffix(t["text"]).strip()
        present  = {t["tid"] for t in tl_tasks if t["tid"] in state["tasks"]}
        bare     = [t for t in tl_tasks if t["tid"] not in state["tasks"]]

        # Lines whose tid marker was dropped (Rich Text save): match them to
        # the tasks this list showed at the last successful run.
        if bare:
            known = [{"tid": tid, "text": ref_text(tid) or rec["text"], "completed": False}
                     for tid, rec in state["tasks"].items()
                     if tl_nb in shown_before(rec) and tid not in present
                     and (not rec.get("completed") if migrating else rec.get("base") is not None)]
            matches = match_lost_tids(
                [{"text": t["text"], "checked": t["checked"]} for t in bare], known)
            by_tid = {k["tid"]: k for k in known}
            for pos, (tid, sim, how) in sorted(matches.items()):
                bare[pos]["tid"] = tid
                log_rematch({"tid": tid, "similarity": sim, "how": how,
                             "before": by_tid[tid]["text"], "after": bare[pos]["text"]},
                            f"{TASK_LIST_TITLE} ({nb_name(tl_nb)})")
            unmatched = [t for t in bare if t["tid"] not in state["tasks"]]
            if unmatched:
                log.info(f"  {len(unmatched)} task-list line(s) in '{nb_name(tl_nb)}' match no "
                         f"task; ignored (the list is rebuilt from the source notes).")

        for t in tl_tasks:
            tid = t["tid"]
            if tid not in state["tasks"] or state["tasks"][tid].get("source_gone"):
                continue
            if t["checked"]:
                if not state["tasks"][tid].get("completed"):
                    complete_from_view(tid, f"task list check in '{nb_name(tl_nb)}'", t["text"])
            else:
                note_edit(tid, tl_nb, "tl", t["text"], first=True)

    # 2b: kanban boards. Done column completes; a card in a different owner
    # column or with an edited **Due:** line is an edit, compared with the board
    # as last built (kanban_columns, card_due), never with the current source.
    for kb_nb, kb_nid in list(state.get("notebook_kanban_boards", {}).items()):
        try:
            kb_body = read_body(kb_nid)
        except JoplinUnreachable:
            raise
        except Exception as e:
            log.warning(f"Cannot read kanban note {kb_nid}: {e}")
            continue

        for col_name, cards in parse_kanban_columns(kb_body).items():
            for card in cards:
                tid = card.get("tid")
                if not tid or tid not in state["tasks"]:
                    continue
                rec = state["tasks"][tid]
                if rec.get("completed") or rec.get("source_gone"):
                    continue
                ref = ref_text(tid) or rec["text"]

                if col_name.lower() == KANBAN_DONE_COLUMN.lower():
                    complete_from_view(tid, f"kanban '{KANBAN_DONE_COLUMN}' column in "
                                            f"'{nb_name(kb_nb)}'", ref)
                    continue

                last_cols = rec.get("kanban_columns") or extract_owners(ref)
                if col_name not in last_cols:
                    note_edit(tid, kb_nb, "owner", col_name)

                card_due = card.get("due", "")
                if card_due and card_due.lower() not in {
                    "not specified", "not identified", "n/a",
                } and card_due != shown_card_due(rec, ref):
                    note_edit(tid, kb_nb, "kdue", card_due)

    # 2c: weekly boards. Done completes; a card moved to a different date
    # column (vs calendar_columns as last built) is an edit.
    for wb_nb, wb_nid in list(state.get("notebook_weekly_boards", {}).items()):
        try:
            wb_columns = parse_kanban_columns(read_body(wb_nid))
        except JoplinUnreachable:
            raise
        except Exception as e:
            log.warning(f"Cannot scan weekly board {wb_nid}: {e}")
            continue

        for col_name, cards in wb_columns.items():
            for card in cards:
                tid = card.get("tid")
                if not tid or tid not in state["tasks"]:
                    continue
                rec = state["tasks"][tid]
                if rec.get("completed") or rec.get("source_gone"):
                    continue
                ref = ref_text(tid) or rec["text"]

                if col_name.lower() == KANBAN_DONE_COLUMN.lower():
                    complete_from_view(tid, f"weekly board in '{nb_name(wb_nb)}'", ref)
                    continue

                last_cols = rec.get("calendar_columns", [])
                col_date  = _parse_column_date(col_name)
                ref_due   = _normalize_date(extract_due(ref))

                if col_name == LATER_COLUMN:
                    continue    # Later never changes a date (a dated card there keeps its date)
                if col_name == NO_DUE_COLUMN:
                    if last_cols and NO_DUE_COLUMN not in last_cols and extract_due(ref):
                        note_edit(tid, wb_nb, "wdue", "Not specified")
                elif col_date and col_date != ref_due and (not last_cols or col_date not in last_cols):
                    note_edit(tid, wb_nb, "wdue", col_date)

    # -----------------------------------------------------------------------
    # Phase 3: Three-way merge per active task (see merge_line). Only the home
    # copies count as the list side; an edit in a roll-up copy is logged and
    # dropped (the copy is rebuilt from the source in Phase 4).
    # -----------------------------------------------------------------------
    rollup_rejected = 0
    for tid, rec in state["tasks"].items():
        if rec.get("completed") or rec.get("source_gone"):
            continue
        src_nid = rec["source_note_id"]
        try:
            ensure_recovered(src_nid)
            src_body = read_body(src_nid)
        except NoteNotFound:
            log.info(f"Source note {src_nid} for [{tid}] was deleted. Marking completed.")
            rec["completed"] = True
            continue
        except NoteUnreadable as e:
            # State unknown (5xx, odd answer): change nothing for this task this pass.
            log.warning(f"Source note {src_nid} for [{tid}] could not be read ({e}): left as it was.")
            continue
        if note_parent.get(src_nid):
            rec["source_notebook_id"] = note_parent[src_nid]   # note moved since the sweep

        task_map = {t["tid"]: t for t in parse_tasks(src_body) if t["tid"]}
        if tid not in task_map and rec.get("tid_pending"):
            pending_drop.append(tid)
            log.info(f"Pending task [{tid}] matches no line in its source note now: dropped.")
            continue
        if tid not in task_map:
            log.info(f"Task [{tid}] no longer in source note. Marking completed.")
            rec["completed"] = True
            continue
        if task_map[tid]["checked"]:
            log.info(f"Task [{tid}] is checked in source note. Marking completed.")
            rec["completed"] = True
            rec["src_checked"] = True
            continue
        rec["src_checked"] = False

        src = task_map[tid]["text"]
        ref = ref_text(tid)
        cand, origins = (None, [])
        if ref is not None:
            home_p = prev_home(tid)
            for nb, e in copy_edits.get(tid, {}).items():
                if nb == home_p:
                    continue
                c_r, o_r = compose_list_version(ref, e.get("tl"), e.get("owner"),
                                                e.get("kdue"), e.get("wdue"))
                if o_r and _norm_cmp(c_r) != _norm_cmp(ref):
                    rollup_rejected += 1
                    add_conflict(tid, src, c_r, o_r, ROLLUP_REASON, {
                        "copy_notebook": nb_name(nb), "copy_notebook_id": nb,
                        "home_notebook": nb_name(home_p) if home_p else None,
                        "home_notebook_id": home_p})
            e = copy_edits.get(tid, {}).get(home_p, {}) if home_p else {}
            cand, origins = compose_list_version(
                ref, e.get("tl"), e.get("owner"), e.get("kdue"), e.get("wdue"))

        if migrating:
            if origins and _norm_ws(cand) != _norm_ws(ref) and _norm_ws(cand) != _norm_ws(src):
                add_conflict(tid, src, cand, origins,
                             "migration: base seeded from source, list edit not applied")
            rec["text"] = src
            continue

        final, outcome = merge_line(rec.get("base"), src, cand)
        if outcome == "list":
            final = canonical_meta(strip_rollup_suffix(final).strip())
            new_src, changed = update_task_line_in_body(src_body, tid, final, False)
            if changed:
                if write_body(src_nid, new_src, f"edit [{tid}] from {', '.join(origins)}"):
                    log.info(f"  Task [{tid}] edited in {', '.join(origins)}: source note "
                             f"updated: '{final[:60]}'")
                else:
                    # The lists show the edit now; the base stays, so the next pass sees the
                    # same edit and writes it once the note is quiet.
                    held_edits.add(tid)
                    log.info(f"  Task [{tid}] edited in {', '.join(origins)}: held, the source "
                             f"note is in its quiet period: '{final[:60]}'")
        elif outcome == "conflict":
            add_conflict(tid, src, cand, origins, "both changed: source wins")
        rec["text"] = final

    for tid in pending_drop:
        state["tasks"].pop(tid, None)

    # -----------------------------------------------------------------------
    # Phase 4: Rebuild the generated notes of every selected notebook from
    # scratch; plan deletion of the ones no longer selected.
    # -----------------------------------------------------------------------
    # Backfill source_notebook_id for any tasks registered before this field
    # existed. A metadata fetch per affected task.
    for tid, rec in state["tasks"].items():
        if rec.get("completed") or rec.get("source_gone"):
            continue
        if not rec.get("source_notebook_id"):
            try:
                note_meta = client.get_note(rec["source_note_id"])
                nb_id = note_meta.get("parent_id", "")
                if nb_id:
                    rec["source_notebook_id"] = nb_id
                    log.info(f"Backfilled source_notebook_id for [{tid}]: {nb_id}")
            except JoplinUnreachable:
                raise
            except Exception as e:
                log.warning(f"Could not fetch note metadata for [{tid}]: {e}")

    groups:  dict[str, dict] = {}     # notebook -> source note -> group
    pending: dict[str, dict] = {}     # tid -> routing and board positions, committed with the base
    for tid, rec in state["tasks"].items():
        if rec.get("completed") or rec.get("source_gone"):
            continue
        nb_id   = rec.get("source_notebook_id", "")
        home, shown = routing(nb_id)
        root = get_root_notebook(nb_id, nb_map)
        if root:
            rec["root_notebook_id"] = root["id"]
        old_home = rec.get("home_id", prev_home(tid))
        if home != old_home:
            log.info(f"Task [{tid}] home: '{nb_name(old_home) if old_home else '-'}' -> "
                     f"'{nb_name(home) if home else 'no 00 notes'}'.")
        src_nid = rec["source_note_id"]
        for target in shown:
            groups.setdefault(target, {}).setdefault(src_nid, {
                "title":    rec["source_note_title"],
                "sub_path": get_sub_path(nb_id, target, nb_map),
                "tasks":    [],
            })["tasks"].append({"tid": tid, "text": rec["text"],
                                "home": None if target == home else home})
        # Where this task will appear after the rebuild; the next run compares
        # board positions with these to detect drags.
        pending[tid] = {"home": home, "shown": shown,
                        "kanban": extract_owners(rec["text"]),
                        "calendar": calendar_columns_for(rec["text"])}

    view_notes: dict[tuple, str] = {}
    for nb in sorted(eff):
        for kind, _, title in VIEW_KINDS:
            if eff[nb][kind]:
                nid = get_or_create_view_note(client, kind, nb, nb_name(nb), state, dry_run)
                view_notes[(kind, nb)] = nid
                titles.setdefault(nid, title)
    home_link = {nb: next(view_notes[(k, nb)] for k, _, _ in VIEW_KINDS if (k, nb) in view_notes)
                 for nb in eff}

    for nb in sorted(eff):
        name = nb_name(nb)
        source_groups = groups.get(nb, {})
        for g in source_groups.values():
            for t in g["tasks"]:
                if t["home"]:
                    t["from"] = (nb_name(t["home"]), home_link[t["home"]])
        count = sum(len(g["tasks"]) for g in source_groups.values())
        for kind, _, _ in VIEW_KINDS:
            nid = view_notes.get((kind, nb))
            if nid is None:
                continue
            if kind == "task_list":
                body = build_task_list_body(name, source_groups, now_str) if source_groups \
                    else _empty_task_list(name)
            else:
                # Keep colours assigned in the YesYouKan UI.
                try:
                    settings = extract_kanban_settings(read_body(nid))
                except JoplinUnreachable:
                    raise
                except Exception:
                    settings = None
                if kind == "kanban":
                    body = build_kanban_body(name, source_groups, now_str, settings) if source_groups \
                        else _empty_kanban(name)
                else:
                    body = build_weekly_board_body(name, source_groups, now_str, settings) \
                        if source_groups else _empty_weekly_board(name)
            write_body(nid, body)
        if source_groups:
            log.info(f"Rebuilding views for '{name}': {count} active task(s).")

    # Generated notes of notebooks (or views) no longer selected: the mapped note,
    # plus any other note with that title directly in the notebook.
    deletes: list[dict] = []
    for kind, map_key, title in VIEW_KINDS:
        for nb, nid in list(state.get(map_key, {}).items()):
            if nb in eff and eff[nb][kind]:
                continue
            why = ("notebook gone" if nb not in nb_map else
                   f"{kind} view off" if nb in eff else "notebook not in the views config")
            deletes.append({"kind": kind, "map_key": map_key, "notebook_id": nb,
                            "notebook": nb_name(nb), "note_id": nid, "title": title, "why": why})
            if nb in nb_map:
                try:
                    extra = [c["id"] for c in client.search_notes_by_title(title)
                             if c.get("parent_id") == nb and c.get("title") == title and c["id"] != nid
                             and not c.get("deleted_time")]
                except JoplinUnreachable:
                    raise
                except Exception:
                    extra = []
                for x in extra:
                    deletes.append({"kind": kind, "map_key": None, "notebook_id": nb,
                                    "notebook": nb_name(nb), "note_id": x, "title": title,
                                    "why": "duplicate of a removed view"})

    # -----------------------------------------------------------------------
    # Phase 5: Flush dirty notes, delete removed views, then commit bases for
    # tasks whose notes all landed. A failed write keeps the old base, so the
    # next run still sees which side changed.
    # -----------------------------------------------------------------------
    planned  = sorted(dirty)
    managed  = managed_ids()
    failed:  set[str] = set()
    summary = {
        "planned":         planned,
        "source_writes":   [n for n in planned if n not in managed],
        "failed":          [],
        "conflicts":       conflicts,
        "deleted":         [{k: d[k] for k in ("title", "notebook", "note_id", "why")} for d in deletes],
        "rollup_rejected": rollup_rejected,
        "migration":       migrating,
        "views_migrated":  views_migrated,
        "gone":            gone_list,
        "warning":         warning,
        "reopened":        reopened,
        "swept":           sorted(seen_times),
        "retried":         retried,
        "held":            {nid: list(r) for nid, r in sorted(held.items())},
        "plan":            "",
    }
    for nid, why in sorted(held.items()):
        age = age_min(nid)
        log.info(f"Held source write {nid} '{titles.get(nid, '?')}': {'; '.join(why)} (edited "
                 f"{age:.0f} min ago, quiet period {quiet_ms // 60_000} min).")

    if dry_run:
        summary["plan"] = format_plan(planned, baseline, body_cache, titles, managed,
                                      conflicts, deletes, gone_list, warning,
                                      reopened=reopened, retried=retried,
                                      reasons=reasons, held=held)
        log.info(f"DRY RUN: {len(planned)} note(s) would be written, {len(deletes)} "
                 f"deleted, {len(conflicts)} conflict(s) would be logged, "
                 f"{len(gone_list)} task(s) hidden.")
        return summary

    if planned:
        log.info(f"Writing {len(planned)} modified note(s) to Joplin.")
    else:
        log.info("No note bodies changed: nothing written.")
    # Source notes first, then the 00 notes. If Joplin drops mid-way the pass ends (run_once
    # saves no state): every change already in a source note is read again by the next pass
    # (last_run is not advanced), and no 00 note has been rebuilt yet while a source write
    # (a tick from a list, say) is still missing, so the list still shows what to redo.
    for nid in sorted(planned, key=lambda n: n in managed):
        try:
            t = client.update_note(nid, body_cache[nid])
        except JoplinUnreachable:
            raise
        except Exception as e:
            failed.add(nid)
            why = f" ({'; '.join(reasons[nid])})" if nid in reasons else ""
            log.error(f"Failed to write note {nid}{why}: {e}")
            continue
        if nid not in managed:
            log.info(f"Source write {nid} '{titles.get(nid, '?')}': "
                     f"{'; '.join(reasons.get(nid) or ['unspecified'])}")
        if t is None and nid not in managed:
            try:
                t = client.get_note(nid).get("updated_time")
            except JoplinUnreachable:
                raise
            except Exception:
                t = None
        if isinstance(t, int):
            written_times[nid] = t      # our own write: the next pass need not sweep it
    summary["failed"] = sorted(failed)

    for d in deletes:
        gone = False
        try:
            client.delete_note(d["note_id"])
            gone = True
            log.info(f"Deleted '{d['title']}' in '{d['notebook']}' ({d['why']}).")
        except JoplinUnreachable:
            raise
        except Exception as e:
            try:
                client.get_note(d["note_id"])
                log.warning(f"Could not delete '{d['title']}' in '{d['notebook']}': {e}")
            except JoplinUnreachable:
                raise
            except NoteUnreadable:
                log.warning(f"Could not delete '{d['title']}' in '{d['notebook']}': {e}")
            except Exception:
                gone = True   # already gone (NoteNotFound)
        if gone and d["map_key"] and state.get(d["map_key"], {}).get(d["notebook_id"]) == d["note_id"]:
            del state[d["map_key"]][d["notebook_id"]]

    landed = {nid: body_cache[nid] for nid in planned if nid not in failed}
    for tid, rec in state["tasks"].items():
        if rec.get("done_pending") and rec["source_note_id"] in planned \
                and rec["source_note_id"] not in failed:
            rec.pop("done_pending", None)          # the tick is in the source note now
            rec["src_checked"] = True
        if rec.get("tid_pending"):
            in_note = landed.get(rec["source_note_id"], baseline.get(rec["source_note_id"]))
            if in_note is not None and f"tid:{tid}" in in_note:
                rec.pop("tid_pending", None)       # the marker is in the note now
        if rec.get("completed"):
            rec.pop("base", None)
            continue
        p = pending.get(tid)
        if p is None:
            continue
        touched = {rec["source_note_id"]} | {view_notes[(k, nb)] for nb in p["shown"]
                                             for k, _, _ in VIEW_KINDS if (k, nb) in view_notes}
        if touched & failed:
            log.warning(f"  Base for [{tid}] not advanced: a write failed.")
            continue
        if tid in held_edits:
            continue                               # the edit waits for the quiet period
        rec["base"]             = rec["text"]
        rec["kanban_columns"]   = p["kanban"]
        rec["calendar_columns"] = p["calendar"]
        rec["card_due"]         = extract_due(rec["text"])
        rec["home_id"]          = p["home"]
        rec["shown_in"]         = p["shown"]

    state["base_version"] = BASE_VERSION
    state["held_notes"] = {nid: list(r) for nid, r in sorted(held.items())}
    append_conflicts(conflicts)
    if views_migrated:
        try:
            vc.save_views(views_path(), view_conf)
            log.info(f"Wrote the views config to {views_path()}.")
        except OSError as e:
            log.warning(f"Could not write the views config to {views_path()}: {e}")
    # The migration run skipped tid injection, so keep last_run where it was:
    # the next run re-sweeps the same notes and injects the missing tids.
    if not migrating:
        state["last_run"] = now_iso
        state["sweep_scope"] = SWEEP_SCOPE
        # Per-note sweep times, only here, at the end of a pass that finished: a pass that
        # ends early raises before this and run_once saves no state, so no note counts as
        # swept. A failed write is swept again next pass.
        times = dict(state.get("note_times") or {})
        times.update(seen_times)
        times.update(written_times)
        for nid in failed:
            times.pop(nid, None)
        if live is not None:
            times = {nid: t for nid, t in times.items() if nid in live}
        state["note_times"] = times
    log.info("Sync complete.")
    return summary

def status_path() -> Path:
    return STATUS_FILE or STATE_DIR / "task-sync-status.json"


def write_status(status: dict) -> None:
    """Write the last-run status atomically, mode 0640 (the dashboard, same group,
    reads it). Never raises: a status file problem must not fail the pass."""
    path = status_path()
    try:
        fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
        with os.fdopen(fd, "w") as f:
            json.dump(status, f, indent=2)
        os.chmod(tmp, 0o640)
        os.replace(tmp, path)
    except OSError as e:
        log.warning(f"Could not write the status file {path}: {e}")


def status_from(summary: Optional[dict], started: datetime, ok: bool, error: Optional[str],
                interval: Optional[int]) -> dict:
    finished = datetime.now().astimezone()
    s = summary or {}
    failed = set(s.get("failed", []))
    out = {
        "started_at":      started.isoformat(timespec="seconds"),
        "finished_at":     finished.isoformat(timespec="seconds"),
        "ok":              ok,
        "error":           redact(error)[:300] if error else None,
        "notes_written":   len([n for n in s.get("planned", []) if n not in failed]),
        "source_writes":   len([n for n in s.get("source_writes", []) if n not in failed]),
        "failed_writes":   len(failed),
        "conflicts":       len(s.get("conflicts", [])),
        "rollup_rejected": s.get("rollup_rejected", 0),
        "views_deleted":   len(s.get("deleted", [])),
        "gone_hidden":     len(s.get("gone", [])),
        "warning":         s.get("warning"),
        "interval_seconds": interval,
        "next_run_at":     ((started + timedelta(seconds=interval)).isoformat(timespec="seconds")
                            if interval else None),
    }
    return out


def reopen_tasks(state: dict, tids: list[str]) -> list[str]:
    """--reopen: open these completed tasks (picked from --unticked-report). All or nothing:
    returns the problems and changes nothing if any tid is unknown, open or hidden. The next
    pass reads each source line fresh (no base: the source wins) and lists the task again."""
    problems = []
    for tid in tids:
        rec = state.get("tasks", {}).get(tid)
        if rec is None:
            problems.append(f"--reopen: no task [{tid}] in state.")
        elif not rec.get("completed"):
            problems.append(f"--reopen: [{tid}] is open already.")
        elif rec.get("source_gone"):
            problems.append(f"--reopen: [{tid}]: its source note is in the trash or deleted.")
    if problems:
        return problems
    for tid in tids:
        rec = state["tasks"][tid]
        rec["completed"] = False
        rec["src_checked"] = False
        rec.pop("done_pending", None)
        rec.pop("base", None)
        log.info(f"Reopened [{tid}] on request (--reopen).")
    return []


REPORT_SIMILAR = 0.8   # an earlier completed tid "may be" this line at this similarity or above


def unticked_report(client, state: dict) -> tuple[str, dict]:
    """--unticked-report: read only, printed, never logged (it holds task text).
    From the note side: every unticked checkbox in every note Task Sync covers (all live notes
    outside Trash, not the 00 notes), after putting back stripped tid markers in memory the way
    a pass does, should be an open task in state. Returns (text, counts).
      completed in state  the tid is completed: closed by mistake (or unticked before tick
                          tracking). Not reopened by a pass; --reopen opens chosen ones.
      no tid / unknown    no task for the line yet (the next pass that sweeps the note adds it);
                          "may be" names a completed tid of the same note with similar text."""
    nb_map  = build_notebook_map(client)
    parents = {i: nb.get("parent_id") or "" for i, nb in nb_map.items()}
    nb_t    = {i: nb.get("title", "") for i, nb in nb_map.items()}
    tasks   = state.get("tasks", {})
    by_note: dict[str, list] = {}
    for tid, rec in tasks.items():
        by_note.setdefault(rec.get("source_note_id"), []).append(tid)

    def path(nb_id: str) -> str:
        parts, cur = [], nb_id
        while cur and cur in nb_map and len(parts) < 20:
            parts.append(nb_t[cur])
            cur = parents.get(cur)
        return " / ".join(reversed(parts))

    counts = {k: 0 for k in ("notes", "unticked lines", "open task", "open task in another note",
                             "completed in state", "hidden (note was in the trash)",
                             "tid not in state", "no tid")}
    closed, other = [], []
    for note in sorted(client.get_all_notes(), key=lambda n: n.get("title", "")):
        title, nb_id = note.get("title", ""), note.get("parent_id", "")
        if title in {TASK_LIST_TITLE, KANBAN_TITLE, WEEKLY_BOARD_TITLE} or title in EXCLUDED_NOTE_TITLES:
            continue
        if vc.in_trash(nb_id, parents, nb_t):
            continue
        counts["notes"] += 1
        nid, body = note["id"], note.get("body", "")
        present = {t["tid"] for t in parse_tasks(body) if t["tid"]}
        mine = [t for t in by_note.get(nid, []) if t not in present]
        known = [{"tid": t, "text": tasks[t].get("base") or tasks[t].get("text", ""),
                  "completed": bool(tasks[t].get("completed")) and not tasks[t].get("done_pending")}
                 for t in mine]
        body, _ = recover_tids_in_body(body, known)
        present = {t["tid"] for t in parse_tasks(body) if t["tid"]}
        for t in parse_tasks(body):
            if t["checked"]:
                continue
            counts["unticked lines"] += 1
            tid, rec = t["tid"], tasks.get(t["tid"] or "")
            row = {"note": title, "note_id": nid, "notebook": path(nb_id), "tid": tid or "-",
                   "text": t["text"], "due": extract_due(t["text"]) or "-"}
            if rec is None:
                key = "no tid" if not tid else "tid not in state"
                counts[key] += 1
                guess = [(text_similarity(t["text"], tasks[o].get("text", "")), o) for o in by_note.get(nid, [])
                         if tasks[o].get("completed") and o not in present]
                best = max(guess, default=(0, None))
                row["why"] = key + (f", may be [{best[1]}] (completed)" if best[0] >= REPORT_SIMILAR else "")
                other.append(row)
            elif rec.get("source_gone"):
                counts["hidden (note was in the trash)"] += 1
                row["why"] = "hidden: note was in the trash (shown again next pass)"
                other.append(row)
            elif rec.get("completed"):
                counts["completed in state"] += 1
                closed.append(row)
            elif rec.get("source_note_id") != nid:
                counts["open task in another note"] += 1
                row["why"] = f"open, but state has it in note {rec.get('source_note_id', '')[:8]}"
                other.append(row)
            else:
                counts["open task"] += 1

    def table(rows: list[dict], why: bool) -> list[str]:
        out = []
        for r in rows:
            out.append(f"  [{r['tid']}] {r['notebook']} > {r['note']} ({r['note_id'][:8]})")
            out.append(f"      {r['text']}")
            out.append(f"      due: {r['due']}" + (f"   ({r['why']})" if why else ""))
        return out

    out = ["", "=== Unticked checkboxes vs open tasks (read only, nothing changed) ===",
           f"Notes read: {counts['notes']}. Unticked lines: {counts['unticked lines']}."]
    for k in ("open task", "open task in another note", "completed in state",
              "hidden (note was in the trash)", "tid not in state", "no tid"):
        out.append(f"  {k}: {counts[k]}")
    out += ["", f"1. Completed in state but unticked in the source note: {len(closed)}",
            "   Not reopened by any pass. To reopen chosen ones: --once --reopen tid1,tid2 "
            "(try with --dry-run first)."]
    out += table(closed, False)
    out += ["", f"2. Other unticked lines with no open task: {len(other)}"]
    out += table(other, True)
    return "\n".join(out), counts


def run_once(args, token: str, interval: Optional[int] = None, report: Optional[dict] = None) -> bool:
    """One pass, exactly as the timer ran it: connect, lock, back up, load state,
    run, save state; then the status file (not on a dry run). True when it worked.
    report (optional): filled with that status (ok, error, notes_written) for the loop."""
    started = datetime.now().astimezone()
    summary, error = None, None

    def finish_status(status: dict) -> None:
        write_status(status)
        if report is not None:
            report.update(status)

    client = connect_joplin(token, JOPLIN_BASE_URL)
    if client is None:
        if not args.dry_run:
            finish_status(status_from(None, started, False, "cannot reach Joplin", interval))
        return False

    # One run at a time: the timer and the GUI's manual sync could overlap and
    # the last one to save state would leave bases out of step with the notes.
    with open(STATE_DIR / "sync.lock", "w") as lock_file:
        try:
            fcntl.flock(lock_file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            log.warning("Another sync is running. Skipping this run.")
            if report is not None:
                report.update(ok=False, error="another sync is running", notes_written=0)
            return False

        if not args.dry_run:
            bdir = backup_state_files()
            if bdir is None:
                log.error("Could not back up state.json and config.json. Not running.")
                finish_status(status_from(None, started, False, "backup failed", interval))
                return False
            log.info(f"Backed up state.json and config.json to {bdir}")

        state = load_state()

        if getattr(args, "full_reset", False):
            carry = sorted(t for t, r in state.get("tasks", {}).items() if r.get("completed"))
            # Back up the stale state, then wipe every derived field so the sync
            # re-registers all tasks against the CURRENT note/notebook IDs.
            try:
                if STATE_FILE.exists():
                    stamp  = datetime.now().strftime("%Y%m%d-%H%M%S")
                    backup = STATE_FILE.with_suffix(f".bak-{stamp}.json")
                    backup.write_text(STATE_FILE.read_text())
                    log.info(f"Backed up old state to {backup}")
            except OSError as e:
                log.warning(f"Could not back up state: {e}")
            state = {
                "last_run": None,
                "notebook_task_lists":    {},
                "notebook_kanban_boards": {},
                "notebook_weekly_boards": {},
                "tasks":     {},
                "conflicts": [],
                # Completed tasks stay completed when their tid is found again, so a reset never
                # reopens old tasks in bulk (see run_sync).
                "carry_completed": carry,
            }
            log.info("FULL RESET: all derived state cleared. Rebuilding from notes.")
            if not args.dry_run:
                delete_ghost_mgmt_notes(client)

        if getattr(args, "reset", False):
            state["last_run"] = None
            state.pop("note_times", None)
            log.info("last_run and note sweep times cleared. Next sweep will reprocess all notes.")

        if getattr(args, "reopen", None):
            problems = reopen_tasks(state, args.reopen)
            if problems:
                for pr in problems:
                    log.error(pr)
                if report is not None:
                    report.update(ok=False, error="reopen refused", notes_written=0)
                return False

        if args.dry_run:
            log.info("DRY RUN: nothing will be written.")
            # run_sync never writes in dry-run; these guard the helpers it calls.
            client.update_note = lambda *a, **kw: None
            client.create_note = lambda *a, **kw: {"id": "dryrun"}
            client.delete_note = lambda *a, **kw: None

        # Quiet period (T40) from the shared settings file, read for every pass.
        settings, problems = tss.load_settings(settings_path())
        for pr in problems:
            log.warning(f"Task Sync settings: {pr}")
        try:
            summary = run_sync(client, state, target_note_id=getattr(args, "note_id", None),
                               dry_run=args.dry_run, quiet_minutes=settings["quiet_minutes"])
            if args.dry_run:
                print(summary["plan"])
        except KeyboardInterrupt:
            error = "interrupted"
            log.info("Interrupted.")
        except vc.ViewsConfigError as e:
            error = f"views config: {e}"
            log.error(f"Views config {views_path()} is not valid ({e}). Nothing was "
                      "written; fix or remove the file.")
        except JoplinUnreachable as e:
            error = f"Joplin unreachable: {redact(str(e))}"
            log.error(f"Joplin stopped answering during the pass ({redact(str(e))}). Pass ended: "
                      "no more writes, state not saved; the next pass starts again from the "
                      "last saved state.")
        except Exception as e:
            error = f"{e.__class__.__name__}: {e}"
            log.exception(f"Unhandled error: {e}")
        # Only a pass that finished is saved. A pass that ended early may have read some notes
        # and not others; anything it inferred (a completion, a removal) is dropped, and the
        # changes it already wrote into source notes are read again next pass (last_run is not
        # advanced either). Found 2026-12-16 (see JoplinUnreachable).
        if not args.dry_run:
            if error is None:
                save_state(state)
                log.info("State saved.")
            else:
                log.info("State not saved (the pass did not finish).")

    ok = error is None and not (summary or {}).get("failed")
    if not args.dry_run:
        finish_status(status_from(summary, started, ok, error, interval))
    return ok


def write_last_pass(reason: str, report: dict, started: datetime) -> None:
    """/shared/last-tasksync.json after each pass: when, why (timer, nudge, manual), notes written,
    ok or error. The dashboard shows it. Never raises."""
    path = last_path()
    out = {
        "started_at":    started.isoformat(timespec="seconds"),
        "finished_at":   datetime.now().astimezone().isoformat(timespec="seconds"),
        "reason":        reason,
        "ok":            report.get("ok") is True,
        "notes_written": report.get("notes_written", 0) or 0,
        "error":         report.get("error"),
    }
    try:
        fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
        with os.fdopen(fd, "w") as f:
            json.dump(out, f, indent=2)
        os.chmod(tmp, 0o640)
        os.replace(tmp, path)
    except OSError as e:
        log.warning(f"Could not write {path}: {e}")


class LoopTimer:
    """The loop's decisions, with no clock, files or sleeping of its own (the loop feeds it `now`
    in seconds), so they can be tested. One pass at a time: the loop runs a pass to its end
    before it asks again.

    - timer: a pass once interval_minutes have passed since the last pass started.
    - nudge: a trigger taken while nudging is on makes one pass pending. It runs when
      min_gap_seconds have passed since the last pass ended. Triggers that arrive during a pass are
      taken at the next tick, after it, and collapse into one more pass.
    - manual: the dashboard's "Update lists now" writes "manual" in the trigger. It works with
      nudging off (a person asked), and waits for the same gap.
    - A pass that starts for any reason answers the pending request: it began after the trigger.
    """

    def __init__(self):
        self.pending: Optional[str] = None   # None, "nudge" or "manual"
        self.last_start: Optional[float] = None
        self.last_end: Optional[float] = None

    def trigger(self, text: str = "") -> None:
        self.pending = "manual" if text == "manual" or self.pending == "manual" else "nudge"

    def due(self, now: float, settings: dict) -> Optional[str]:
        """'timer', 'nudge', 'manual' or None. Nudges are ignored (and forgotten) while switched off."""
        if self.pending == "nudge" and not settings["nudge_enabled"]:
            self.pending = None
        if self.last_start is None or now - self.last_start >= settings["interval_minutes"] * 60:
            return "timer"
        if self.pending and now - (self.last_end if self.last_end is not None else self.last_start) \
                >= settings["min_gap_seconds"]:
            return self.pending
        return None

    def started(self, now: float) -> None:
        self.pending = None
        self.last_start = now

    def ended(self, now: float) -> None:
        self.last_end = now


def run_loop(args, token: str, stop: Optional[threading.Event] = None, tick: float = LOOP_TICK,
             clock=time.monotonic) -> None:
    """--loop: timed passes plus nudges. Every `tick` seconds: re-read the settings file, take the
    trigger file, and run a pass when LoopTimer says so. After a pass that wrote notes, ask headless
    Joplin to sync (sync-now) so the 00 notes reach Nextcloud; that sync fetches nothing from remote,
    so it does not nudge back. SIGTERM/SIGINT (docker stop) let the running pass finish, then exit."""
    stop = stop or threading.Event()
    if threading.current_thread() is threading.main_thread():
        def _stop(signum, _frame):
            log.info(f"Signal {signum}: stopping after the current pass.")
            stop.set()
        signal.signal(signal.SIGTERM, _stop)
        signal.signal(signal.SIGINT, _stop)
    log.info(f"Loop: settings {settings_path()}, trigger {trigger_path()}, checked every {tick:g}s. "
             f"Joplin at {JOPLIN_BASE_URL}, data in {STATE_DIR}.")
    timer, shown = LoopTimer(), None
    while not stop.is_set():
        settings, problems = tss.load_settings(settings_path())
        if problems != shown:   # log a problem once, and again if it changes
            for pr in problems:
                log.warning(f"Task Sync settings: {pr}")
            shown = problems
        got = tss.take_trigger_text(trigger_path())
        if got is not None and (settings["nudge_enabled"] or got == "manual"):
            timer.trigger(got)
        reason = timer.due(clock(), settings)
        if reason:
            interval = settings["interval_minutes"] * 60
            started_at = datetime.now().astimezone()
            timer.started(clock())
            report: dict = {}
            log.info(f"Pass ({reason}).")
            try:
                run_once(args, token, interval, report)
            except Exception as e:   # never let one bad pass end the loop
                log.exception(f"Pass failed: {e}")
                report = {"ok": False, "error": f"{e.__class__.__name__}", "notes_written": 0}
            timer.ended(clock())
            write_last_pass(reason, report, started_at)
            if (report.get("notes_written") or 0) > 0:
                if tss.write_trigger(sync_trigger_path(), "tasksync\n", keep_existing=True):
                    log.info(f"Wrote {report['notes_written']} note(s): asked Joplin to sync.")
                else:
                    log.warning(f"Could not write {sync_trigger_path()}; Joplin syncs on its own timer.")
            continue   # look at the trigger file again at once: one that came during the pass runs next
        stop.wait(tick)
    log.info("Loop stopped.")


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def main(argv: Optional[list[str]] = None) -> None:
    p = argparse.ArgumentParser(description="Joplin Task Sync")
    p.add_argument("--note-id", metavar="ID",    default=None)
    p.add_argument("--token",   metavar="TOKEN", default=None)
    p.add_argument("--reset",   action="store_true",
                   help="clear last_run only; rescan all notes (keeps task records)")
    p.add_argument("--full-reset", action="store_true",
                   help="wipe ALL derived state (tasks + notebook maps + last_run) and "
                        "rebuild from scratch. Use after reloading Joplin / creating a new "
                        "profile, which reassigns note and notebook IDs.")
    p.add_argument("--once", action="store_true",
                   help="run one pass and exit (the default)")
    p.add_argument("--loop", action="store_true",
                   help="run timed passes and nudges (settings file, trigger file) until stopped")
    p.add_argument("--dry-run", action="store_true",
                   help="print the planned writes; write nothing (notes, state, logs of conflicts)")
    p.add_argument("--unticked-report", action="store_true",
                   help="read only: print every unticked checkbox that has no open task (completed "
                        "in state, or no task yet); changes nothing, takes no lock")
    p.add_argument("--reopen", metavar="TIDS", default=None,
                   type=lambda v: [t.strip() for t in v.split(",") if t.strip()],
                   help="reopen these completed tasks (comma-separated tids from --unticked-report), "
                        "then run the pass; with --dry-run only show it")
    args = p.parse_args(argv)
    if args.loop and (args.once or args.dry_run or args.reset or args.full_reset or args.note_id
                      or args.reopen or args.unticked_report):
        p.error("--loop runs plain passes: use --once for --dry-run, --reset, --full-reset, "
                "--note-id, --reopen; --unticked-report runs alone")

    setup_logging()

    token = args.token or JOPLIN_TOKEN
    if not token:
        log.error("No JOPLIN_TOKEN found. Export it in your environment.")
        sys.exit(1)

    if args.unticked_report:
        client = connect_joplin(token, JOPLIN_BASE_URL)
        if client is None:
            sys.exit(1)
        text, _ = unticked_report(client, load_state())
        print(text)
        return

    if args.loop:
        if os.environ.get("TASK_SYNC_INTERVAL"):
            log.warning("TASK_SYNC_INTERVAL is no longer used: set interval_minutes in the settings file.")
        run_loop(args, token)
        return

    if not run_once(args, token):
        sys.exit(1)

if __name__ == "__main__":
    main()
