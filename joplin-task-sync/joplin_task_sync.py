#!/usr/bin/env python3
"""
joplin_task_sync.py

Standalone Joplin task synchronization script.
Does NOT modify or depend on record_meeting.py.

Design philosophy:
  The "00 - Task List" note is a DERIVED VIEW rebuilt from scratch on every
  sync. This eliminates all issues caused by Joplin's editors stripping
  HTML comments (<!-- tid:xxx -->) when a checkbox is toggled.

Workflow:
  1. Sweep recently-updated source notes. Inject stable task IDs into any
     task line that lacks one. Register new tasks in state.
  2. Read the task lists, kanban boards and weekly boards. Checks and Done
     columns complete the task in its source note. Text, owner and due
     edits are collected per tid as the generated notes' version.
  3. Three-way merge per tid against rec["base"], the line as of the last
     successful run (see merge_line):
       source changed only  -> source wins, generated notes rebuilt
       lists changed only   -> list edit written to the source note
       both changed         -> source wins, list version to conflicts.log
       neither              -> nothing written
     Whitespace-only differences are not changes. No base = source wins.
  4. Rebuild the three generated notes per root notebook from scratch.
  5. Write only notes whose content changed, then advance bases for tasks
     whose notes all landed.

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

State file    : ~/.local/share/joplin-task-sync/state.json
Log file      : ~/.local/share/joplin-task-sync/sync.log
Conflicts log : ~/.local/share/joplin-task-sync/conflicts.log (JSON lines)
Backups       : ~/.local/share/joplin-task-sync/backups/ (before each real run)

Usage:
  python3 joplin_task_sync.py                    # one pass (timer default)
  python3 joplin_task_sync.py --once --dry-run   # print planned writes only
  python3 joplin_task_sync.py --reset            # clear last_run, rescan everything
  python3 joplin_task_sync.py --note-id X        # targeted sync for one note

Environment:
  JOPLIN_TOKEN   Joplin Web Clipper API token (must be exported)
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
import stat
import string
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Optional
from urllib.parse import urlsplit

import requests

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

JOPLIN_BASE_URL = "http://localhost:41184"
# When JOPLIN_BASE_URL is on this machine and does not answer, the Web Clipper is looked for on these
# ports (extra Joplin instances push it up from 41184).
CLIPPER_PORTS = range(41184, 41195)
_LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}
JOPLIN_TOKEN    = os.environ.get("JOPLIN_TOKEN", "")

STATE_DIR  = Path.home() / ".local" / "share" / "joplin-task-sync"
STATE_FILE = STATE_DIR / "state.json"
LOG_FILE   = STATE_DIR / "sync.log"
CONFIG_FILE = STATE_DIR / "config.json"
CONFLICTS_FILE = STATE_DIR / "conflicts.log"   # JSON lines, one per losing list edit

TASK_LIST_TITLE = "00 - Task List"
KANBAN_TITLE    = "00 - Kanban Board"
KANBAN_DONE_COLUMN = "Done"          # Cards dragged here are marked complete
NUM_DAYS_LOOKAHEAD = 21                # Number of days to show in weekly board

WEEKLY_BOARD_TITLE    = "00 - Weekly Board"
TASK_LIST_AT_ROOT = True

EXCLUDED_ROOT_NOTEBOOKS = {"Personal", "Trash"}
EXCLUDED_NOTE_TITLES    = {"Todo", "To Do List", "00 - To Do List"}

TASK_RE = re.compile(
    r'^(?P<indent>\s*)(?P<bullet>[-*+]) \[(?P<checked>[ xX])\] (?P<text>.+?)(?:\s*<!-- tid:(?P<tid>[a-z0-9]{6}) -->)?$'
)

# Owner / due-date extraction patterns.
# Priority: explicit (Owner: X) field > **Name:** bold prefix > Name: plain prefix.
OWNER_EXPLICIT_RE = re.compile(r'\(Owner:\s*([^,;)\n]+)', re.IGNORECASE)
OWNER_BOLD_RE     = re.compile(r'^\*\*([^*]+?):?\*\*')   # handles **Name:** and **Name**:
OWNER_PLAIN_RE    = re.compile(r'^([A-Z][a-zA-Z]+(?:\s+[A-Z][a-zA-Z]+)?)\s*:')
DUE_RE            = re.compile(r'Due:\s*([^,;)\n]+)', re.IGNORECASE)

# Owner values that map to the "Unassigned" column
_UNASSIGNED_OWNERS = {
    "not specified", "not identified", "not mentioned", "n/a",
    "speaker 1", "speaker 2", "speaker 3", "participant",
    "team", "consultant", "not stated", "various",
}

# Regex to match the full owner specification inside a parenthetical,
# stopping before ", Due:" or the closing ")".
# Handles multi-owner fields: (Owner: Speaker 2 drafts, Speaker 1 structures, Due: ...)
OWNER_REPLACE_RE = re.compile(
    r'\(Owner:\s*.+?(?=,\s*[Dd]ue:|\))',
    re.DOTALL,
)


def _is_unassigned_name(name: str) -> bool:
    """
    Return True if this owner name should map to the 'Unassigned' column.
    Handles exact matches AND "Speaker N..." variants produced by meeting
    transcription (e.g. "Speaker 2 drafts", "Speaker 1 structures").
    """
    n = name.lower().strip()
    if n in _UNASSIGNED_OWNERS:
        return True
    # Catch "Speaker 1 something", "Speaker 2 drafts", etc.
    if re.match(r'^speaker\s+\d', n):
        return True
    return False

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
    handlers = [logging.FileHandler(LOG_FILE), logging.StreamHandler(sys.stdout)]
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
        scanned = CLIPPER_PORTS if ports is None else ports
        span = f"{min(scanned)}-{max(scanned)}" if len(scanned) else "none"
        log.error(f"Cannot reach Joplin at {base_url} or on localhost ports {span}. "
                  "Ensure Joplin is running with Web Clipper enabled.")
        return None
    if found == base_url.rstrip("/"):
        log.info(f"Joplin Web Clipper at {found}")
    else:
        log.info(f"Joplin Web Clipper at {found} ({base_url} did not answer or refused the token)")
    return JoplinClient(found, token)


# ---------------------------------------------------------------------------
# Joplin REST API client
# ---------------------------------------------------------------------------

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

    def get_note(self, nid: str) -> dict:
        r = self.session.get(f"{self.base_url}/notes/{nid}",
                             params=self._p({"fields": "id,title,body,parent_id,updated_time"}))
        r.raise_for_status()
        return r.json()

    def update_note(self, nid: str, body: str) -> None:
        self.session.put(f"{self.base_url}/notes/{nid}",
                         params=self._p(), json={"body": body}).raise_for_status()

    def create_note(self, title: str, body: str, parent_id: str) -> dict:
        r = self.session.post(f"{self.base_url}/notes",
                              params=self._p(), json={"title": title, "body": body, "parent_id": parent_id})
        r.raise_for_status()
        return r.json()

    def get_all_notebooks(self) -> list[dict]:
        results, page = [], 1
        while True:
            r = self.session.get(f"{self.base_url}/folders",
                                 params=self._p({"page": page, "fields": "id,title,parent_id"}))
            r.raise_for_status()
            data = r.json()
            results.extend(data.get("items", []))
            if not data.get("has_more"):
                break
            page += 1
        return results

    def get_all_notes(self, since_ms: Optional[int] = None) -> list[dict]:
        results, page = [], 1
        while True:
            r = self.session.get(
                f"{self.base_url}/notes",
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
        self.session.delete(f"{self.base_url}/notes/{nid}",
                            params=self._p()).raise_for_status()

    def search_notes_by_title(self, title: str) -> list[dict]:
        r = self.session.get(f"{self.base_url}/search",
                             params=self._p({"query": f'title:"{title}"',
                                            "fields": "id,title,parent_id,body"}))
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

def parse_tasks(body: str) -> list[dict]:
    out = []
    for i, line in enumerate(body.splitlines()):
        m = TASK_RE.match(line)
        if m:
            out.append({
                "line_index": i,
                "indent":     m.group("indent"),
                "checked":    m.group("checked") in "xX",
                "text":       m.group("text").strip(),
                "tid":        m.group("tid"),
                "raw":        line,
            })
    return out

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

def get_or_create_task_list(client: JoplinClient, root_nb_id: str,
                             root_nb_name: str, state: dict) -> str:
    """Return the note ID of the task list for this root notebook, creating if needed."""
    cached = state["notebook_task_lists"].get(root_nb_id)
    if cached:
        try:
            client.get_note(cached)
            return cached
        except Exception:
            log.warning(f"Cached task list {cached} for '{root_nb_name}' gone. Searching...")

    for c in client.search_notes_by_title(TASK_LIST_TITLE):
        if c.get("parent_id") == root_nb_id and c.get("title") == TASK_LIST_TITLE:
            state["notebook_task_lists"][root_nb_id] = c["id"]
            log.info(f"Found existing '{TASK_LIST_TITLE}' in '{root_nb_name}'.")
            return c["id"]

    note    = client.create_note(
        TASK_LIST_TITLE,
        f"# {root_nb_name} — Task List\n\n---\n",
        root_nb_id,
    )
    state["notebook_task_lists"][root_nb_id] = note["id"]
    log.info(f"Created '{TASK_LIST_TITLE}' in '{root_nb_name}'.")
    return note["id"]

def build_task_list_body(root_nb_name: str, source_groups: dict, now_str: str) -> str:
    """
    Build the task list note body from scratch.

    source_groups: {source_note_id: {title, sub_path, tasks: [{tid, text}]}}
    Sections are sorted by source note title DESCENDING (newest date first).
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
            body += f"- [ ] {task['text']} <!-- tid:{task['tid']} -->\n"
    return body

# ---------------------------------------------------------------------------
# Owner / due-date extraction
# ---------------------------------------------------------------------------

def extract_owners(text: str) -> list[str]:
    """
    Return a list of owner names parsed from task text.
    Falls back to ["Unassigned"] when no owner can be determined.
    Tasks with multiple owners ("Vipul / Jason") produce one entry per owner
    so the card appears in each person's kanban column.
    """
    # 1. Explicit (Owner: X, ...) field — most reliable source
    m = OWNER_EXPLICIT_RE.search(text)
    if m:
        raw = m.group(1).strip()
        if _is_unassigned_name(raw):
            return ["Unassigned"]
        parts = re.split(r'\s*/\s*|\s+and\s+', raw)
        owners = [
            p.strip() for p in parts
            if p.strip() and not _is_unassigned_name(p.strip())
        ]
        if owners:
            return owners
        return ["Unassigned"]

    # 2. **Name:** bold prefix at line start
    m = OWNER_BOLD_RE.match(text)
    if m:
        name = m.group(1).strip()
        if not _is_unassigned_name(name):
            return [name]

    # 3. Name: plain prefix (single or two-word proper name starting with uppercase)
    m = OWNER_PLAIN_RE.match(text)
    if m:
        name = m.group(1).strip()
        if not _is_unassigned_name(name):
            return [name]

    return ["Unassigned"]


def extract_due(text: str) -> str:
    """Return the Due value from task text, or empty string."""
    m = DUE_RE.search(text)
    if m:
        due = m.group(1).strip()
        if due.lower() not in _UNASSIGNED_OWNERS and due.lower() not in {
            "not specified", "not identified", "not mentioned", "n/a",
        }:
            return due
    return ""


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
    Replace the Due value in task text with new_due.
    If no Due field exists but an Owner field does, appends Due inside it.
    If neither exists, appends a standalone (Due: ...) suffix.
    """
    if DUE_RE.search(text):
        return DUE_RE.sub(f"Due: {new_due}", text, count=1)
    # Try to inject inside existing (Owner: ...) parenthetical
    m = re.search(r'\(Owner:[^)]+\)', text)
    if m:
        # Replace closing paren with ", Due: new_due)"
        span = m.span()
        return text[:span[1] - 1] + f", Due: {new_due})"+ text[span[1]:]
    return f"{text.rstrip()} (Due: {new_due})"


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

def get_or_create_kanban_note(
    client: JoplinClient,
    root_nb_id: str,
    root_nb_name: str,
    state: dict,
) -> str:
    """Return the note ID of '00 - Kanban Board' for this root notebook."""
    boards = state.setdefault("notebook_kanban_boards", {})
    cached = boards.get(root_nb_id)
    if cached:
        try:
            client.get_note(cached)
            return cached
        except Exception:
            log.warning(f"Cached kanban {cached} for '{root_nb_name}' gone. Searching...")

    for c in client.search_notes_by_title(KANBAN_TITLE):
        if c.get("parent_id") == root_nb_id and c.get("title") == KANBAN_TITLE:
            boards[root_nb_id] = c["id"]
            log.info(f"Found existing '{KANBAN_TITLE}' in '{root_nb_name}'.")
            return c["id"]

    note = client.create_note(KANBAN_TITLE, _empty_kanban(root_nb_name), root_nb_id)
    boards[root_nb_id] = note["id"]
    log.info(f"Created '{KANBAN_TITLE}' in '{root_nb_name}'.")
    return note["id"]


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
    if not due_str:
        return ""
    today = date.today()
    for fmt in ("%Y-%m-%d", "%m/%d/%Y", "%B %d, %Y", "%b %d, %Y",
                "%b. %d, %Y", "%d %B %Y", "%d %b %Y"):
        try:
            due = datetime.strptime(due_str.strip(), fmt).date()
            delta = (due - today).days
            if delta < 0:
                return "⚠️ "
            if delta <= 3:
                return "🔥 "
            if delta <= 7:
                return "📅 "
            return ""
        except ValueError:
            continue
    return ""


def _normalize_date(due_str: str) -> Optional[str]:
    """
    Parse a due date string in any supported format and return it as a
    canonical YYYY-MM-DD string.  Returns None if the string is empty,
    unparseable, or clearly not a real date ("Not specified", etc.).

    Handles formats produced by the meeting recorder and by manual entry:
        5/3/2026   (M/D/YYYY  — meeting recorder default)
        2026-05-03 (ISO)
        May 3, 2026 / May 3 2026 / May. 3, 2026
    """
    if not due_str:
        return None
    for fmt in (
        "%Y-%m-%d",
        "%m/%d/%Y",
        "%B %d, %Y",
        "%B %d %Y",
        "%b %d, %Y",
        "%b. %d, %Y",
        "%d %B %Y",
        "%d %b %Y",
    ):
        try:
            return datetime.strptime(due_str.strip(), fmt).strftime("%Y-%m-%d")
        except ValueError:
            continue
    return None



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


def get_or_create_weekly_board(
    client: JoplinClient, root_nb_id: str, root_nb_name: str, state: dict
) -> str:
    """
    Find or create the '00 - Weekly Board' note inside root_nb_id.
    Mirrors get_or_create_kanban_note — one board per root notebook.
    """
    boards = state.setdefault("notebook_weekly_boards", {})

    cached = boards.get(root_nb_id)
    if cached:
        try:
            client.get_note(cached)
            return cached
        except Exception:
            log.warning(f"Cached weekly board {cached} gone. Searching...")

    for c in client.search_notes_by_title(WEEKLY_BOARD_TITLE):
        if c.get("parent_id") == root_nb_id and c.get("title") == WEEKLY_BOARD_TITLE:
            boards[root_nb_id] = c["id"]
            log.info(f"Found existing '{WEEKLY_BOARD_TITLE}' in '{root_nb_name}'.")
            return c["id"]

    note = client.create_note(WEEKLY_BOARD_TITLE, _empty_weekly_board(root_nb_name), root_nb_id)
    boards[root_nb_id] = note["id"]
    log.info(f"Created '{WEEKLY_BOARD_TITLE}' in '{root_nb_name}'.")
    return note["id"]


def build_weekly_board_body(
    root_nb_name: str,
    source_groups: dict,
    now_str: str,
    existing_settings: str = None,
) -> str:
    """
    Build a per-notebook weekly board body from active task data.

    Column layout (left → right):
      📥 No Due Date   — undated tasks, overdue tasks, and tasks > NUM_DAYS_LOOKAHEAD days out
      YYYY-MM-DD ddd   — one column per day for the rolling NUM_DAYS_LOOKAHEAD-day window
      ✅ Done          — drag target for completion

    Mirrors build_kanban_body but organises by due date instead of owner.
    Within each column, cards are sorted by source note title.
    """
    today      = date.today()
    window     = [today + timedelta(days=i) for i in range(NUM_DAYS_LOOKAHEAD)]
    window_set = {d.strftime("%Y-%m-%d") for d in window}

    dated:   dict[str, list] = {_date_column_name(d): [] for d in window}
    overdue: list             = []
    no_date: list             = []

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
            }

            if due_n:
                due_date = date.fromisoformat(due_n)
                if due_date < today:
                    overdue.append(card)
                elif due_n in window_set:
                    dated[_date_column_name(due_date)].append(card)
                else:
                    no_date.append(card)   # far future (>NUM_DAYS_LOOKAHEAD days)
            else:
                no_date.append(card)

    if not any(dated.values()) and not overdue and not no_date:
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

    # No Due Date holding area — undated and far-future tasks
    lines.append("# 📥 No Due Date")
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
        return ["No Due Date"]
    due_date = date.fromisoformat(due_n)
    if due_date < today:
        return ["Overdue"]
    if (due_date - today).days < NUM_DAYS_LOOKAHEAD:
        return [due_n]
    return ["No Due Date"]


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
                managed: set, conflicts: list[dict]) -> str:
    """Human-readable list of the writes a run would make."""
    out = ["", "=== DRY RUN: planned writes (nothing was written) ==="]
    sources   = [n for n in planned if n not in managed]
    generated = [n for n in planned if n in managed]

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
        out.append(f"  '{titles.get(nid, '?')}' ({nid[:8]})")
        out += diff(nid, 200)
    out.append(f"Generated notes to write: {len(generated)}")
    for nid in generated:
        label = titles.get(nid) or ("(new note)" if baseline.get(nid) is None else "?")
        out.append(f"  '{label}' ({nid[:8]})")
        out += diff(nid, 30)
    out.append(f"Conflicts to log: {len(conflicts)}")
    for c in conflicts:
        out.append(f"  [{c['tid']}] '{c['note_title']}' ({c['reason']})")
        out.append(f"      source (kept): {c['source_text']}")
        out.append(f"      {c['list_origin'] or 'lists'} (dropped): {c['list_text']}")
    if not planned and not conflicts:
        out.append("Nothing to write.")
    return "\n".join(out)


# ---------------------------------------------------------------------------
# Core sync
# ---------------------------------------------------------------------------

def run_sync(client: JoplinClient, state: dict, target_note_id: Optional[str] = None,
             dry_run: bool = False) -> dict:
    """
    One sync pass. Returns a summary:
      {"planned": [note ids], "source_writes": [note ids], "failed": [note ids],
       "conflicts": [dict], "migration": bool, "plan": str}
    With dry_run nothing is written to Joplin, the conflicts log or bases.
    """
    now_iso   = datetime.now(timezone.utc).isoformat()
    now_str   = datetime.now().strftime("%Y-%m-%d %H:%M")
    now_local = datetime.now().astimezone().isoformat(timespec="seconds")

    # Read exclusion list from config file (may have been updated by GUI)
    config = load_config()
    excluded_root_nbs = set(config.get("excluded_notebooks", list(EXCLUDED_ROOT_NOTEBOOKS)))

    nb_map = build_notebook_map(client)
    excluded_root_ids = {
        nid for nid, nb in nb_map.items()
        if not nb.get("parent_id") and nb["title"] in excluded_root_nbs
    }

    # Migration: state written before per-line bases existed. Seed bases from
    # the source notes and write nothing to any source note this run.
    migrating = state.get("base_version") != BASE_VERSION
    if migrating:
        log.info("MIGRATION: no stored line bases yet. Seeding them from the "
                 "source notes; no source note is written this run.")

    body_cache: dict[str, str]           = {}
    baseline:   dict[str, Optional[str]] = {}   # note body as Joplin holds it now
    titles:     dict[str, str]           = {}
    dirty:      set[str]                 = set()
    conflicts:  list[dict]               = []

    def managed_ids() -> set:
        return (set(state["notebook_task_lists"].values())
                | set(state.get("notebook_kanban_boards", {}).values())
                | set(state.get("notebook_weekly_boards", {}).values()))

    def read_body(nid: str) -> str:
        if nid not in body_cache:
            note = client.get_note(nid)
            body_cache[nid] = note["body"]
            baseline.setdefault(nid, note["body"])
            titles.setdefault(nid, note.get("title", ""))
        return body_cache[nid]

    def write_body(nid: str, body: str) -> None:
        if migrating and nid not in managed_ids():
            # Kept in memory (restored tids still count this run), never written.
            body_cache[nid] = body
            log.info(f"  Migration: not writing source note '{titles.get(nid, nid)}'.")
            return
        # Skip the write when it would not change the note. Rewriting an
        # unchanged note bumps its revision and makes every client re-sync it.
        if nid not in baseline:
            try:
                note = client.get_note(nid)
                baseline[nid] = note["body"]
                titles.setdefault(nid, note.get("title", ""))
            except Exception:
                baseline[nid] = None
        body_cache[nid] = body
        if _same_content(baseline.get(nid), body, loose=nid in managed_ids()):
            dirty.discard(nid)
        else:
            dirty.add(nid)

    def add_conflict(tid: str, src_text: str, list_text: str,
                     origins: list[str], reason: str) -> None:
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
        })
        log.warning(f"  Conflict [{tid}] in '{rec.get('source_note_title')}': {reason}. "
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
        except Exception:
            return
        tasks   = parse_tasks(body)
        present = {t["tid"] for t in tasks if t["tid"]}
        if all(t["tid"] for t in tasks):
            return
        known = [{"tid": tid, "text": ref_text(tid) or rec.get("text", ""),
                  "completed": bool(rec.get("completed"))}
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
        """A view marked the task done: check it in the source note."""
        rec = state["tasks"][tid]
        if migrating:
            add_conflict(tid, rec.get("text", ""), f"[x] {view_text}", [view],
                         "migration: completion not applied, re-check it")
            return
        src_nid = rec["source_note_id"]
        try:
            ensure_recovered(src_nid)
            src_body = read_body(src_nid)
            new_src, changed = mark_checked_in_body(src_body, tid, ref_text(tid) or rec["text"])
            if changed:
                write_body(src_nid, new_src)
                log.info(f"  Propagated completion to source note for [{tid}].")
        except Exception as e:
            log.warning(f"  Could not update source note for [{tid}]: {e}")
        rec["completed"] = True
        log.info(f"Task [{tid}] completed via {view}.")

    # -----------------------------------------------------------------------
    # Phase 1: Sweep updated source notes: inject tids, register new tasks
    # -----------------------------------------------------------------------
    if target_note_id:
        raw_notes = [client.get_note(target_note_id)]
        log.info(f"Targeted sync for note {target_note_id}.")
    else:
        since_ms = None
        if state["last_run"]:
            since_ms = int(datetime.fromisoformat(state["last_run"]).timestamp() * 1000)
        raw_notes = client.get_all_notes(since_ms=since_ms)
        log.info(f"Sweep: {len(raw_notes)} notes to process.")

    for note in raw_notes:
        nid        = note["id"]
        title      = note.get("title", "Untitled")
        nb_id      = note.get("parent_id", "")

        if title in {TASK_LIST_TITLE, KANBAN_TITLE, WEEKLY_BOARD_TITLE} or title in EXCLUDED_NOTE_TITLES:
            continue

        root_nb = get_root_notebook(nb_id, nb_map)
        root_id = root_nb.get("id", "")
        if root_id in excluded_root_ids:
            continue

        body_cache[nid] = note.get("body", "")
        baseline.setdefault(nid, body_cache[nid])
        titles[nid] = title

        # Put back tids the editor dropped, then mint tids only for lines
        # that are really new (a source write, so not during migration)
        ensure_recovered(nid)
        if not migrating:
            new_body, modified = inject_tids(body_cache[nid], existing_tids)
            if modified:
                write_body(nid, new_body)
                log.info(f"Injected task IDs into '{title}'.")

        tl_nb_id = root_id if TASK_LIST_AT_ROOT else nb_id
        sub_path = get_sub_path(nb_id, root_id, nb_map)

        for task in parse_tasks(body_cache[nid]):
            tid = task["tid"]
            if tid is None:
                continue

            if tid not in state["tasks"]:
                state["tasks"][tid] = {
                    "source_note_id":    nid,
                    "source_note_title": title,
                    "source_notebook_id": nb_id,
                    "sub_notebook_path": sub_path,
                    "root_notebook_id":  tl_nb_id,
                    "text":              task["text"],
                    "completed":         task["checked"],
                }
                if task["checked"]:
                    log.info(f"  Skipping already-completed [{tid}]: {task['text'][:60]}")
                else:
                    log.info(f"  New task [{tid}]: {task['text'][:70]}")
            else:
                rec = state["tasks"][tid]
                rec["source_notebook_id"] = nb_id   # keep current; handles re-parenting
                if task["checked"] and not rec.get("completed"):
                    log.info(f"  Task [{tid}] checked in source note. Marking completed.")
                    rec["completed"] = True

        # Detect deleted tasks: tids in state from this note no longer present
        note_tids = {t["tid"] for t in parse_tasks(body_cache[nid]) if t["tid"]}
        for tid, rec in state["tasks"].items():
            if rec.get("source_note_id") == nid and tid not in note_tids:
                if not rec.get("completed"):
                    log.info(f"  Task [{tid}] removed from source note. Marking completed.")
                    rec["completed"] = True

    # -----------------------------------------------------------------------
    # Phase 2: Read the task lists. Checked items complete the task in its
    # source note; unchecked lines are collected as list-side text versions.
    # Matching is by tid, or by tid recovery when the editor dropped them.
    # -----------------------------------------------------------------------
    tl_texts: dict[str, str] = {}   # tid -> text as the task list shows it

    processed_tl_ids: set = set()
    for root_nb_id in set(r["root_notebook_id"] for r in state["tasks"].values()):
        tl_nid = state["notebook_task_lists"].get(root_nb_id)
        if not tl_nid or tl_nid in processed_tl_ids:
            continue
        processed_tl_ids.add(tl_nid)

        try:
            tl_body = read_body(tl_nid)
        except Exception:
            continue

        tl_tasks = parse_tasks(tl_body)
        present  = {t["tid"] for t in tl_tasks if t["tid"] in state["tasks"]}
        bare     = [t for t in tl_tasks if t["tid"] not in state["tasks"]]

        # Lines whose tid marker was dropped (Rich Text save): match them to
        # the tasks this list showed at the last successful run.
        if bare:
            known = [{"tid": tid, "text": ref_text(tid) or rec["text"], "completed": False}
                     for tid, rec in state["tasks"].items()
                     if rec.get("root_notebook_id") == root_nb_id and tid not in present
                     and (not rec.get("completed") if migrating else rec.get("base") is not None)]
            matches = match_lost_tids(
                [{"text": t["text"], "checked": t["checked"]} for t in bare], known)
            by_tid = {k["tid"]: k for k in known}
            for pos, (tid, sim, how) in sorted(matches.items()):
                bare[pos]["tid"] = tid
                log_rematch({"tid": tid, "similarity": sim, "how": how,
                             "before": by_tid[tid]["text"], "after": bare[pos]["text"]},
                            TASK_LIST_TITLE)
            unmatched = [t for t in bare if t["tid"] not in state["tasks"]]
            if unmatched:
                log.info(f"  {len(unmatched)} task-list line(s) match no task; ignored "
                         f"(the list is rebuilt from the source notes).")

        for t in tl_tasks:
            tid = t["tid"]
            if tid not in state["tasks"]:
                continue
            if t["checked"]:
                if not state["tasks"][tid].get("completed"):
                    complete_from_view(tid, "task list check", t["text"])
            else:
                tl_texts.setdefault(tid, t["text"])

    # -----------------------------------------------------------------------
    # Phase 2b: Read the kanban boards. Done column completes the task; a card
    # in a different owner column or with an edited **Due:** line is a
    # board-side edit. Compared with the board as last built (kanban_columns,
    # base), never with the current source text.
    # -----------------------------------------------------------------------
    owner_moves: dict[str, str] = {}
    kanban_dues: dict[str, str] = {}

    for root_nb_id, kb_nid in state.get("notebook_kanban_boards", {}).items():
        try:
            kb_body = read_body(kb_nid)
        except Exception as e:
            log.warning(f"Cannot read kanban note {kb_nid}: {e}")
            continue

        for col_name, cards in parse_kanban_columns(kb_body).items():
            for card in cards:
                tid = card.get("tid")
                if not tid or tid not in state["tasks"]:
                    continue
                rec = state["tasks"][tid]
                if rec.get("completed"):
                    continue
                ref = ref_text(tid) or rec["text"]

                if col_name.lower() == KANBAN_DONE_COLUMN.lower():
                    complete_from_view(tid, f"kanban '{KANBAN_DONE_COLUMN}' column", ref)
                    continue

                last_cols = rec.get("kanban_columns") or extract_owners(ref)
                if col_name not in last_cols:
                    owner_moves[tid] = col_name

                card_due = card.get("due", "")
                if card_due and card_due.lower() not in {
                    "not specified", "not identified", "n/a",
                } and card_due != extract_due(ref):
                    kanban_dues[tid] = card_due

    # -----------------------------------------------------------------------
    # Phase 2c: Read the weekly boards. Done completes; a card moved to a
    # different date column (vs calendar_columns as last built) is an edit.
    # -----------------------------------------------------------------------
    weekly_dues: dict[str, str] = {}

    for wb_nid in state.get("notebook_weekly_boards", {}).values():
        try:
            wb_columns = parse_kanban_columns(read_body(wb_nid))
        except Exception as e:
            log.warning(f"Cannot scan weekly board {wb_nid}: {e}")
            continue

        for col_name, cards in wb_columns.items():
            for card in cards:
                tid = card.get("tid")
                if not tid or tid not in state["tasks"]:
                    continue
                rec = state["tasks"][tid]
                if rec.get("completed"):
                    continue
                ref = ref_text(tid) or rec["text"]

                if col_name.lower() == KANBAN_DONE_COLUMN.lower():
                    complete_from_view(tid, "weekly board", ref)
                    continue

                last_cols = rec.get("calendar_columns", [])
                col_date  = _parse_column_date(col_name)
                ref_due   = _normalize_date(extract_due(ref))

                if col_name == "No Due Date":
                    if last_cols and "No Due Date" not in last_cols and extract_due(ref):
                        weekly_dues[tid] = "Not specified"
                elif col_date and col_date != ref_due and (not last_cols or col_date not in last_cols):
                    weekly_dues[tid] = col_date

    # -----------------------------------------------------------------------
    # Phase 3: Three-way merge per active task (see merge_line).
    # -----------------------------------------------------------------------
    for tid, rec in state["tasks"].items():
        if rec.get("completed"):
            continue
        src_nid = rec["source_note_id"]
        try:
            ensure_recovered(src_nid)
            src_body = read_body(src_nid)
        except Exception:
            log.warning(f"Source note {src_nid} for [{tid}] unreachable. Marking completed.")
            rec["completed"] = True
            continue

        task_map = {t["tid"]: t for t in parse_tasks(src_body) if t["tid"]}
        if tid not in task_map:
            log.info(f"Task [{tid}] no longer in source note. Marking completed.")
            rec["completed"] = True
            continue
        if task_map[tid]["checked"]:
            log.info(f"Task [{tid}] is checked in source note. Marking completed.")
            rec["completed"] = True
            continue

        src = task_map[tid]["text"]
        ref = ref_text(tid)
        cand, origins = (None, [])
        if ref is not None:
            cand, origins = compose_list_version(
                ref, tl_texts.get(tid), owner_moves.get(tid),
                kanban_dues.get(tid), weekly_dues.get(tid))

        if migrating:
            if origins and _norm_ws(cand) != _norm_ws(ref) and _norm_ws(cand) != _norm_ws(src):
                add_conflict(tid, src, cand, origins,
                             "migration: base seeded from source, list edit not applied")
            rec["text"] = src
            continue

        final, outcome = merge_line(rec.get("base"), src, cand)
        if outcome == "list":
            final = canonical_meta(final)
            new_src, changed = update_task_line_in_body(src_body, tid, final, False)
            if changed:
                write_body(src_nid, new_src)
                log.info(f"  Task [{tid}] edited in {', '.join(origins)}: source note "
                         f"updated: '{final[:60]}'")
        elif outcome == "conflict":
            add_conflict(tid, src, cand, origins, "both changed: source wins")
        rec["text"] = final

    # -----------------------------------------------------------------------
    # Phase 4: Rebuild task lists, kanban and weekly boards from scratch
    # -----------------------------------------------------------------------
    # Backfill source_notebook_id for any tasks registered before this field
    # existed. A metadata fetch per affected task.
    for tid, rec in state["tasks"].items():
        if rec.get("completed"):
            continue
        if not rec.get("source_notebook_id"):
            try:
                note_meta = client.get_note(rec["source_note_id"])
                nb_id = note_meta.get("parent_id", "")
                if nb_id:
                    rec["source_notebook_id"] = nb_id
                    log.info(f"Backfilled source_notebook_id for [{tid}]: {nb_id}")
            except Exception as e:
                log.warning(f"Could not fetch note metadata for [{tid}]: {e}")

    active_by_root: dict[str, dict] = {}
    pending_kanban:   dict[str, list] = {}   # committed with the base
    pending_calendar: dict[str, list] = {}
    for tid, rec in state["tasks"].items():
        if rec.get("completed"):
            continue

        # Re-resolve the root notebook live, so a re-parented notebook's tasks
        # land under the correct root.
        src_nb_id     = rec.get("source_notebook_id", "")
        resolved_root = get_root_notebook(src_nb_id, nb_map) if src_nb_id else None
        if resolved_root and resolved_root["id"] != rec.get("root_notebook_id"):
            log.info(
                f"Task [{tid}] root notebook changed: "
                f"'{rec.get('root_notebook_id')}' → '{resolved_root['id']}' "
                f"({resolved_root['title']}). Updating state."
            )
            rec["root_notebook_id"] = resolved_root["id"]

        root_nb_id = rec["root_notebook_id"]
        src_nid    = rec["source_note_id"]
        active_by_root.setdefault(root_nb_id, {})
        active_by_root[root_nb_id].setdefault(src_nid, {
            "title":    rec["source_note_title"],
            "sub_path": rec.get("sub_notebook_path", ""),
            "tasks":    [],
        })
        active_by_root[root_nb_id][src_nid]["tasks"].append({"tid": tid, "text": rec["text"]})

        # Where this task will appear after the rebuild; the next run compares
        # board positions with these to detect drags.
        pending_kanban[tid]   = extract_owners(rec["text"])
        pending_calendar[tid] = calendar_columns_for(rec["text"])

    # Every known root notebook gets its three generated notes written or
    # cleared, including newly promoted root notebooks.
    all_root_nb_ids = (
        set(nb_map[nid]["id"] for nid in nb_map
            if not nb_map[nid].get("parent_id")
            and nb_map[nid]["title"] not in excluded_root_nbs)
        | set(active_by_root.keys())
        | set(state["notebook_task_lists"].keys())
        | set(state.get("notebook_kanban_boards", {}).keys())
        | set(state.get("notebook_weekly_boards", {}).keys())
    )

    for root_nb_id in all_root_nb_ids:
        root_nb_name  = nb_map.get(root_nb_id, {}).get("title", "Unknown")
        tl_nid        = get_or_create_task_list(client, root_nb_id, root_nb_name, state)
        kb_nid        = get_or_create_kanban_note(client, root_nb_id, root_nb_name, state)
        source_groups = active_by_root.get(root_nb_id, {})

        if source_groups:
            task_count = sum(len(g["tasks"]) for g in source_groups.values())

            tl_body = build_task_list_body(root_nb_name, source_groups, now_str)
            log.info(f"Rebuilding task list for '{root_nb_name}': {task_count} active task(s).")

            # Keep colours assigned in the YesYouKan UI.
            try:
                kb_settings = extract_kanban_settings(read_body(kb_nid))
            except Exception:
                kb_settings = None
            kb_body = build_kanban_body(root_nb_name, source_groups, now_str, kb_settings)

            wb_nid = get_or_create_weekly_board(client, root_nb_id, root_nb_name, state)
            try:
                wb_settings = extract_kanban_settings(read_body(wb_nid))
            except Exception:
                wb_settings = None
            wb_body = build_weekly_board_body(root_nb_name, source_groups, now_str, wb_settings)
        else:
            tl_body = (
                f"# {root_nb_name} — Task List\n\n"
                "---\n\n"
                "*No active tasks.*\n"
            )
            kb_body = _empty_kanban(root_nb_name)
            wb_nid  = get_or_create_weekly_board(client, root_nb_id, root_nb_name, state)
            wb_body = _empty_weekly_board(root_nb_name)

        titles.setdefault(tl_nid, TASK_LIST_TITLE)
        titles.setdefault(kb_nid, KANBAN_TITLE)
        titles.setdefault(wb_nid, WEEKLY_BOARD_TITLE)
        write_body(tl_nid, tl_body)
        write_body(kb_nid, kb_body)
        write_body(wb_nid, wb_body)

    # -----------------------------------------------------------------------
    # Phase 5: Flush dirty notes, then commit bases for tasks whose notes
    # all landed. A failed write keeps the old base, so the next run still
    # sees which side changed.
    # -----------------------------------------------------------------------
    planned  = sorted(dirty)
    managed  = managed_ids()
    failed:  set[str] = set()
    summary = {
        "planned":       planned,
        "source_writes": [n for n in planned if n not in managed],
        "failed":        [],
        "conflicts":     conflicts,
        "migration":     migrating,
        "plan":          "",
    }

    if dry_run:
        summary["plan"] = format_plan(planned, baseline, body_cache, titles, managed, conflicts)
        log.info(f"DRY RUN: {len(planned)} note(s) would be written, "
                 f"{len(conflicts)} conflict(s) would be logged.")
        return summary

    if planned:
        log.info(f"Writing {len(planned)} modified note(s) to Joplin.")
    else:
        log.info("No note bodies changed: nothing written.")
    for nid in planned:
        try:
            client.update_note(nid, body_cache[nid])
        except Exception as e:
            failed.add(nid)
            log.error(f"Failed to write note {nid}: {e}")
    summary["failed"] = sorted(failed)

    boards_kb = state.get("notebook_kanban_boards", {})
    boards_wb = state.get("notebook_weekly_boards", {})
    for tid, rec in state["tasks"].items():
        if rec.get("completed"):
            rec.pop("base", None)
            continue
        root    = rec["root_notebook_id"]
        touched = {rec["source_note_id"], state["notebook_task_lists"].get(root),
                   boards_kb.get(root), boards_wb.get(root)}
        if touched & failed:
            log.warning(f"  Base for [{tid}] not advanced: a write failed.")
            continue
        rec["base"]             = rec["text"]
        rec["kanban_columns"]   = pending_kanban.get(tid, extract_owners(rec["text"]))
        rec["calendar_columns"] = pending_calendar.get(tid, calendar_columns_for(rec["text"]))

    state["base_version"] = BASE_VERSION
    append_conflicts(conflicts)
    # The migration run skipped tid injection, so keep last_run where it was:
    # the next run re-sweeps the same notes and injects the missing tids.
    if not migrating:
        state["last_run"] = now_iso
    log.info("Sync complete.")
    return summary

# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def main() -> None:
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
                   help="run one pass and exit (also the default; there is no loop yet)")
    p.add_argument("--dry-run", action="store_true",
                   help="print the planned writes; write nothing (notes, state, logs of conflicts)")
    args = p.parse_args()

    setup_logging()

    token = args.token or JOPLIN_TOKEN
    if not token:
        log.error("No JOPLIN_TOKEN found. Export it in your environment.")
        sys.exit(1)

    client = connect_joplin(token)
    if client is None:
        sys.exit(1)

    # One run at a time: the timer and the GUI's manual sync could overlap and
    # the last one to save state would leave bases out of step with the notes.
    lock_file = open(STATE_DIR / "sync.lock", "w")
    try:
        fcntl.flock(lock_file, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        log.warning("Another sync is running. Skipping this run.")
        return

    if not args.dry_run:
        bdir = backup_state_files()
        if bdir is None:
            log.error("Could not back up state.json and config.json. Not running.")
            sys.exit(1)
        log.info(f"Backed up state.json and config.json to {bdir}")

    state = load_state()

    if args.full_reset:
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
        }
        log.info("FULL RESET: all derived state cleared. Rebuilding from notes.")
        if not args.dry_run:
            delete_ghost_mgmt_notes(client)

    if args.reset:
        state["last_run"] = None
        log.info("last_run cleared. Next sweep will reprocess all notes.")

    if args.dry_run:
        log.info("DRY RUN: nothing will be written.")
        # run_sync never writes in dry-run; these guard the helpers it calls.
        client.update_note = lambda *a, **kw: None
        client.create_note = lambda *a, **kw: {"id": "dryrun"}
        client.delete_note = lambda *a, **kw: None

    try:
        summary = run_sync(client, state, target_note_id=args.note_id, dry_run=args.dry_run)
        if args.dry_run:
            print(summary["plan"])
    except KeyboardInterrupt:
        log.info("Interrupted.")
    except Exception as e:
        log.exception(f"Unhandled error: {e}")
    finally:
        if not args.dry_run:
            save_state(state)
            log.info("State saved.")

if __name__ == "__main__":
    main()
