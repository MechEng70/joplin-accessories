#!/usr/bin/env python3
"""Joplin Dashboard — Flask server."""

import functools
import hashlib
import hmac
import html
import json
import logging
import os
import re
import secrets
import threading
import time
from collections import deque
from datetime import date, datetime, timedelta
from pathlib import Path
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

import requests
from dotenv import load_dotenv
from flask import Flask, Response, g, jsonify, redirect, request, send_from_directory

import done_snapshot
import notebook_visibility as nv
import owner_bulk
import owner_merge
import branding
import calendar_feed as cf
import cf_access as cfa
from joplin_common import task_edit as te
import themes
from joplin_common import task_parser as tp
from joplin_common import tasksync_settings as tss
from joplin_common import views as tsv

try:
    import icalendar
    import recurring_ical_events
    HAS_ICAL = True
except ImportError:
    HAS_ICAL = False

load_dotenv(Path(__file__).parent / ".env")

# static_folder=None: never expose the project dir (.env, settings.json) over HTTP.
app = Flask(__name__, static_folder=None)

JOPLIN_TOKEN = os.getenv("JOPLIN_TOKEN", "")
JOPLIN_URL_CONFIGURED = os.getenv("JOPLIN_URL", "http://localhost:41184").rstrip("/")
# The address in use. On a laptop (localhost) it can move to another Web Clipper port, see rediscover_joplin;
# the server's http://joplin:80 never moves.
JOPLIN_BASE = JOPLIN_URL_CONFIGURED
CLIPPER_PORTS = range(41184, 41195)
_LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}
REDISCOVER_MIN_SECONDS = 30
# Fallback calendar link. The link saved in Settings > Calendar (CALENDAR_SECRET_FILE) wins over it; see calendar_link().
GCAL_ICAL_URL = os.getenv("GCAL_ICAL_URL", "")
# The iCal download takes about 5 s from the server; meetings rarely change faster than this.
CAL_CACHE_SECONDS = int(os.getenv("CAL_CACHE_SECONDS", "300"))
CAL_FETCH_TIMEOUT = 15
CAL_WINDOW_DAYS = 14
# Settings > Calendar > Test link: at most this many downloads per this many seconds (whole server).
CAL_TEST_LIMIT, CAL_TEST_WINDOW = 5, 60
TZ_NAME = os.getenv("TZ") or "America/New_York"
BIND_HOST = os.getenv("BIND_HOST", "127.0.0.1")
PORT = int(os.getenv("PORT", "5050"))
TZ = ZoneInfo(TZ_NAME)
TASK_CACHE_SECONDS = int(os.getenv("TASK_CACHE_SECONDS", "300"))
# Root notebooks whose notes are never read (comma-separated titles). Default "Trash" only: which other notebooks
# show is set in the GUI (settings.json, see notebook_visibility.py). Documented in .env.example and docs/DEPLOY.md.
# Task Sync has its own, separate list.
EXCLUDED_NOTEBOOKS = nv.parse_excluded(os.getenv("EXCLUDED_NOTEBOOKS"))

# Optional. When set, write endpoints need the cookie that /login?key=<key> sets.
DASHBOARD_KEY = os.getenv("DASHBOARD_KEY", "")
AUTH_COOKIE = "dashboard_auth"
AUTH_COOKIE_MAX_AGE = 400 * 24 * 3600  # browsers cap cookie lifetime at 400 days

# Optional second way to log in: a Cloudflare Access login (dashboard.medtechcto.com). See cf_access.py.
# A valid token whose email is in settings.json "access_allowed_emails" may write, like the key cookie;
# any other email is read-only. Off unless CF_ACCESS_ENABLED is true and both values are set. Not secrets.
CF_ACCESS_ENABLED = cfa.parse_enabled(os.getenv("CF_ACCESS_ENABLED"))
CF_ACCESS_TEAM_DOMAIN = os.getenv("CF_ACCESS_TEAM_DOMAIN", "")
CF_ACCESS_AUD = os.getenv("CF_ACCESS_AUD", "")
ACCESS_EMAILS_KEY = "access_allowed_emails"
DEFAULT_ACCESS_EMAILS = ["jason@medtechcto.com"]

SETTINGS_FILE = Path(os.getenv("SETTINGS_FILE") or Path(__file__).parent / "settings.json")
# Custom themes and uploaded backgrounds live next to settings.json (/data/themes in Docker).
# Every owner change written to Joplin is logged here, one JSON object per line (undo reads it).
OWNER_LOG = Path(os.getenv("OWNER_LOG") or SETTINGS_FILE.parent / "owner_changes.jsonl")
# Every single-task write (done, due, owner) and every revert of one, one JSON object per line. Undo reads it.
TASK_LOG = Path(os.getenv("TASK_LOG") or SETTINGS_FILE.parent / "task_changes.jsonl")
BRANDING_DIR = Path(os.getenv("BRANDING_DIR") or SETTINGS_FILE.parent / "branding")
THEMES_DIR = Path(os.getenv("THEMES_DIR") or SETTINGS_FILE.parent / "themes")
# The calendar link saved from Settings > Calendar (a secret: mode 600 in a 700 folder, never sent to the browser).
CALENDAR_SECRET_FILE = Path(os.getenv("CALENDAR_SECRET_FILE") or SETTINGS_FILE.parent / "secrets" / "calendar.json")
# Small volume shared with the headless Joplin container (see headless-joplin/joplin-sync-run):
# the dashboard drops sync-now there to ask for a sync; the loop writes last-sync.json after each one.
SHARED_DIR = Path(os.getenv("SHARED_DIR") or "/shared")
SYNC_STATUS_MAX_BYTES = 16 * 1024
# Written at docker build (see Dockerfile): {"version": "v2.3.2", "commit": "84584d9", "built": ISO time}.
VERSION_FILE = Path(os.getenv("VERSION_FILE") or Path(__file__).parent / "version.json")

DEFAULT_COLORS = [
    "#1D9E75", "#D85A30", "#378ADD", "#7F77DD", "#BA7517",
    "#E24B4A", "#4EAB7B", "#5C9BD6", "#A26AB0", "#E8A838",
]

CAL_DEFAULT_COLOR = "#378ADD"

_META_PAREN_RE = re.compile(r'\s*\([^)]*(?:Owner:|Due:)[^)]*\)\s*$', re.IGNORECASE)

# Notes joplin_task_sync.py generates from the source notes (task lists, kanban
# and weekly boards). Their checkboxes duplicate source tasks, so skip them.
GENERATED_NOTE_TITLES = (
    {tp.TASK_LIST_TITLE, tp.KANBAN_TITLE, tp.WEEKLY_BOARD_TITLE} | tp.EXCLUDED_NOTE_TITLES
)
NOTE_FIELDS = "id,title,body,parent_id,updated_time,is_todo,todo_due,todo_completed"


# ── Error scrubbing ──────────────────────────────────────────────────────────

_TOKEN_PARAM_RE = re.compile(r'token=[^&\s]+')


# Every calendar link this process has used or been sent (saved, env, tested), so text can be scrubbed of them
# without reading the secret file on each log line. Google iCal links are also caught by pattern (cf.redact).
_seen_links = deque(maxlen=20)


def _redact_urls():
    return (GCAL_ICAL_URL, *_seen_links)


def _remember_link(url):
    if url and url not in _seen_links:
        _seen_links.append(url)


def safe_err(e):
    """Exception text safe to send to the browser: no Joplin token, no calendar link."""
    msg = cf.redact(str(e), _redact_urls())  # first: a calendar link may hold "token=" itself
    msg = _TOKEN_PARAM_RE.sub("token=***", msg)
    if JOPLIN_TOKEN:
        msg = msg.replace(JOPLIN_TOKEN, "***")
    return msg


class _RedactSecrets(logging.Filter):
    """Keep /login?key=... and every calendar link out of the logs, in the message, its args and any traceback."""
    _re = re.compile(r'([?&]key=)[^&\s"]*')

    def filter(self, record):
        urls = _redact_urls()
        try:
            msg = record.getMessage()
        except Exception:  # bad format args: let logging report it, never break the caller
            return True
        clean = cf.redact(self._re.sub(r"\1***", msg) if "key=" in msg else msg, urls)
        if clean != msg:
            record.msg, record.args = clean, ()
        if record.exc_info and not record.exc_text:
            record.exc_text = logging.Formatter().formatException(record.exc_info)
        if record.exc_text:
            record.exc_text = cf.redact(record.exc_text, urls)
        return True


# Filters on a logger only see records logged on that logger (not its children), so each source is named.
REDACTED_LOGGERS = ("werkzeug", "joplin_dashboard", "urllib3", "urllib3.connectionpool", "requests",
                    "gunicorn.error", "gunicorn.access")
_redact_filter = _RedactSecrets()
for _name in REDACTED_LOGGERS:
    logging.getLogger(_name).addFilter(_redact_filter)
log = logging.getLogger("joplin_dashboard")
# Under gunicorn nothing configures logging, so INFO lines (writes, Joplin address changes) would be dropped.
if not log.handlers:
    _h = logging.StreamHandler()
    _h.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    log.addHandler(_h)
    log.setLevel(logging.INFO)
    log.propagate = False


# ── Write authorization ──────────────────────────────────────────────────────

def _auth_cookie_value():
    # Derived from the key, so the cookie never contains the key itself;
    # changing DASHBOARD_KEY logs every device out.
    return hmac.new(DASHBOARD_KEY.encode(), b"joplin-dashboard-auth-v1", hashlib.sha256).hexdigest()


def _make_access_verifier():
    if not CF_ACCESS_ENABLED:
        return None
    try:
        return cfa.AccessVerifier(CF_ACCESS_TEAM_DOMAIN, CF_ACCESS_AUD)
    except ValueError:
        log.warning("CF_ACCESS_ENABLED is set but CF_ACCESS_TEAM_DOMAIN or CF_ACCESS_AUD is missing: Access login off")
        return None


access_verifier = _make_access_verifier()
_access_log_at = {}


def _log_access_reject(reason):
    # At most one line per reason per minute: a spoofed header on the LAN must not flood the log.
    now = time.monotonic()
    if now - _access_log_at.get(reason, -60) >= 60:
        _access_log_at[reason] = now
        log.info("Cloudflare Access login rejected: %s", reason)


def access_identity():
    """{"email", "allowed"} for a request with a valid Cloudflare Access token, else None. Once per request."""
    if "access_identity" in g:
        return g.access_identity
    ident = None
    token = cfa.token_from(request.headers, request.cookies) if access_verifier else ""
    if token:
        try:
            claims = access_verifier.verify(token)
        except cfa.AccessError as e:
            _log_access_reject(str(e))
        else:
            email = cfa.email_of(claims)
            allow = cfa.allowed_emails(load_settings().get(ACCESS_EMAILS_KEY), DEFAULT_ACCESS_EMAILS)
            ident = {"email": email, "allowed": email is not None and email in allow}
    g.access_identity = ident
    return ident


def has_key_cookie():
    return bool(DASHBOARD_KEY) and hmac.compare_digest(request.cookies.get(AUTH_COOKIE, ""), _auth_cookie_value())


def can_write():
    """True if this request may change data. Always true when DASHBOARD_KEY is unset.
    Otherwise: the key cookie, or a valid Cloudflare Access login with an allowed email."""
    if not DASHBOARD_KEY or has_key_cookie():
        return True
    ident = access_identity()
    return bool(ident and ident["allowed"])


def _same_origin():
    origin = request.headers.get("Origin", "")
    return origin != "" and urlsplit(origin).netloc == request.host


def require_write_auth(view):
    """Guard for every endpoint that changes data (Joplin notes or settings).
    With DASHBOARD_KEY set: needs the auth cookie and a same-host Origin header."""
    @functools.wraps(view)
    def wrapper(*args, **kwargs):
        if DASHBOARD_KEY and not (can_write() and _same_origin()):
            return jsonify({"ok": False, "error": "Not authorized (read-only)"}), 403
        return view(*args, **kwargs)
    return wrapper


# ── Settings ──────────────────────────────────────────────────────────────────

def load_settings():
    if SETTINGS_FILE.exists():
        try:
            with open(SETTINGS_FILE) as f:
                data = json.load(f)
        except (OSError, ValueError):
            log.warning("settings file unreadable, using defaults: %s", SETTINGS_FILE)
            return {"notebooks": {}}
        if isinstance(data, dict):
            return data
        log.warning("settings file is not a JSON object, using defaults: %s", SETTINGS_FILE)
    return {"notebooks": {}}


def save_settings(data):
    SETTINGS_FILE.parent.mkdir(parents=True, exist_ok=True)
    with open(SETTINGS_FILE, "w") as f:
        json.dump(data, f, indent=2)


def hidden_owners(settings):
    """Owners kept off the chips (display only). Cleaned: strings, no blanks, no case duplicates."""
    raw = settings.get("hidden_owners")
    seen, out = set(), []
    for n in raw if isinstance(raw, list) else []:
        if isinstance(n, str) and n.strip() and n.strip().lower() not in seen:
            seen.add(n.strip().lower())
            out.append(n.strip())
    return out


REFRESH_DEFAULT, REFRESH_MIN, REFRESH_MAX = 300, 30, 3600


def refresh_seconds(settings):
    """How often the page re-fetches on its own. settings.json "refresh_seconds": 0 turns it off, otherwise
    kept between 30 s and 1 h; anything unusable (missing, text, negative, True) is the 300 s default."""
    raw = settings.get("refresh_seconds")
    if isinstance(raw, bool) or not isinstance(raw, (int, float)) or raw != raw or raw < 0:
        return REFRESH_DEFAULT
    return 0 if raw == 0 else int(min(REFRESH_MAX, max(REFRESH_MIN, raw)))


def owner_aliases(settings):
    """{lowercase name: canonical name} for names that keep coming back in new meeting notes."""
    raw = settings.get("owner_aliases")
    out = {}
    for k, v in (raw.items() if isinstance(raw, dict) else []):
        if isinstance(k, str) and isinstance(v, str) and k.strip() and v.strip():
            out[k.strip().lower()] = v.strip()
    return out


# ── Task text helpers ─────────────────────────────────────────────────────────

def clean_task_text(text):
    """Strip trailing (Owner: X, Due: Y) metadata from task text."""
    return _META_PAREN_RE.sub('', text).strip() or text.strip()


def due_from_text(text):
    """Due date (a calendar date, no time) from task text, or None."""
    return te.parse_due(text)[0]


def local_today(now=None):
    """Today's date in TZ (never the server's local zone or UTC)."""
    return (now or datetime.now(TZ)).astimezone(TZ).date()


def ms_to_local_date(ms):
    """Joplin timestamps are Unix ms; the calendar date they fall on in TZ."""
    return datetime.fromtimestamp(ms / 1000, TZ).date()


# ── Joplin helpers ────────────────────────────────────────────────────────────

RETRY_DELAYS = (0.5, 1, 2)  # seconds between retries while Joplin's DB is locked


def _db_locked(text):
    t = text.lower()
    return "sqlite_busy" in t or "database is locked" in t


def _clipper_ok(base):
    """True if `base` is a Joplin Web Clipper that accepts our token. The token is sent only after /ping
    answered "JoplinClipperServer"."""
    try:
        r = requests.get(f"{base}/ping", timeout=2)
        if r.status_code != 200 or r.text.strip() != "JoplinClipperServer":
            return False
        r = requests.get(f"{base}/folders", params={"token": JOPLIN_TOKEN, "limit": 1, "fields": "id"}, timeout=5)
        return r.status_code == 200
    except requests.RequestException:
        return False


def find_joplin(configured, ports=None):
    """configured when it answers and accepts the token; else, for a localhost URL only, the first port in
    `ports` (default CLIPPER_PORTS) that does; else None."""
    if _clipper_ok(configured):
        return configured
    u = urlsplit(configured)
    if u.hostname not in _LOCAL_HOSTS:
        return None
    host = f"[{u.hostname}]" if ":" in u.hostname else u.hostname
    for port in (CLIPPER_PORTS if ports is None else ports):
        if port != u.port and _clipper_ok(f"{u.scheme}://{host}:{port}"):
            return f"{u.scheme}://{host}:{port}"
    return None


_discover_lock = threading.Lock()
_last_discover = 0.0


def rediscover_joplin():
    """Laptop only: after a failed call to a localhost Joplin, look for the Web Clipper on the other ports
    (extra Joplin instances push it up from 41184). At most once per REDISCOVER_MIN_SECONDS. True when the
    address changed and the call is worth retrying."""
    global JOPLIN_BASE, _last_discover
    if urlsplit(JOPLIN_URL_CONFIGURED).hostname not in _LOCAL_HOSTS:
        return False
    with _discover_lock:
        if time.monotonic() - _last_discover < REDISCOVER_MIN_SECONDS:
            return False
        _last_discover = time.monotonic()
        found = find_joplin(JOPLIN_URL_CONFIGURED)
        if not found or found == JOPLIN_BASE:
            return False
        log.info("Joplin Web Clipper found at %s (was %s)", found, JOPLIN_BASE)
        JOPLIN_BASE = found
        return True


def joplin_request(method, path, params=None, json_body=None, timeout=15):
    """Call the Joplin data API. On a laptop, a refused connection or a rejected token (another Joplin on the
    port) first looks for the Web Clipper on the other local ports, then retries once."""
    try:
        return _joplin_request(method, path, params, json_body, timeout)
    except requests.RequestException as e:
        moved = isinstance(e, requests.ConnectionError) or (
            isinstance(e, requests.HTTPError) and e.response is not None and e.response.status_code == 403)
        if moved and rediscover_joplin():
            return _joplin_request(method, path, params, json_body, timeout)
        raise


def _joplin_request(method, path, params=None, json_body=None, timeout=15):
    """One call. Retries with short backoff on SQLITE_BUSY / "database is locked" (a headless Joplin CLI's
    sync briefly locks its DB)."""
    params = {**(params or {}), "token": JOPLIN_TOKEN}
    for delay in (*RETRY_DELAYS, None):
        try:
            resp = requests.request(method, f"{JOPLIN_BASE}/{path}", params=params,
                                    json=json_body, timeout=timeout)
            resp.raise_for_status()
            return resp.json() if resp.content else None
        except requests.RequestException as e:
            detail = f"{e} {getattr(e.response, 'text', '') or ''}"
            if delay is None or not _db_locked(detail):
                raise
            time.sleep(delay)


def joplin_check():
    """Connectivity + token check (/ping is unauthenticated, so it proves less)."""
    joplin_request("GET", "notes", {"limit": 1, "fields": "id"}, timeout=5)


def joplin_paginated(endpoint, extra=None):
    items, page = [], 1
    while True:
        data = joplin_request("GET", endpoint, {**(extra or {}), "limit": 100, "page": page})
        if isinstance(data, list):
            items.extend(data)
            break
        items.extend(data.get("items", []))
        if not data.get("has_more", False):
            break
        page += 1
    return items


_snapshot = {"at": 0.0, "fetched_at": None, "folders": None, "notes": None}
_snapshot_lock = threading.Lock()


def joplin_snapshot(force=False):
    """All folders and notes (with bodies), cached for TASK_CACHE_SECONDS."""
    with _snapshot_lock:
        fresh = time.monotonic() - _snapshot["at"] < TASK_CACHE_SECONDS
        if force or _snapshot["notes"] is None or not fresh:
            joplin_check()
            folders = joplin_paginated("folders", {"fields": "id,title,parent_id"})
            notes = joplin_paginated("notes", {"fields": NOTE_FIELDS})
            _snapshot.update(at=time.monotonic(), fetched_at=datetime.now(TZ),
                             folders=folders, notes=notes)
        return dict(_snapshot)


def invalidate_snapshot():
    with _snapshot_lock:
        _snapshot["notes"] = None


def folder_chains(folders):
    """folder id → list of folders from the root down to that folder."""
    by_id = {f["id"]: f for f in folders}
    chains = {}

    def chain(fid, seen):
        if fid in chains:
            return chains[fid]
        f = by_id.get(fid)
        if f is None or fid in seen:  # missing parent, or a cycle
            return []
        seen.add(fid)
        chains[fid] = chain(f.get("parent_id") or "", seen) + [f]
        return chains[fid]

    for fid in by_id:
        chain(fid, set())
    return chains


def extract_tasks(notes, folders):
    """Checkbox tasks from note bodies, plus native Joplin to-dos (is_todo=1)."""
    chains = folder_chains(folders)
    tasks, seen_tids = [], set()
    for note in notes:
        if note.get("title") in GENERATED_NOTE_TITLES:
            continue
        chain = chains.get(note.get("parent_id") or "", [])
        if chain and chain[0]["title"] in EXCLUDED_NOTEBOOKS:
            continue
        base = {
            "note_id":    note["id"],
            "note_title": note.get("title", ""),
            "root_id":    chain[0]["id"] if chain else "",
            "path_ids":   [f["id"] for f in chain],
            "path_titles": [f["title"] for f in chain],
            "path":       " / ".join(f["title"] for f in chain),
        }
        if note.get("is_todo"):
            tasks.append({**base,
                "tid":     f"todo-{note['id']}",
                "text":    note.get("title", ""),
                "checked": bool(note.get("todo_completed")),
                "due":     ms_to_local_date(note["todo_due"]) if note.get("todo_due") else None,
                "due_text": None,
                "native":  True,
                "completed_on": ms_to_local_date(note["todo_completed"]) if note.get("todo_completed") else None,
            })
        for t in tp.parse_tasks(note.get("body") or ""):
            tid = t["tid"]
            if tid in seen_tids:
                continue  # same task copied into another note: count once
            if tid:
                seen_tids.add(tid)
            else:  # not yet tagged by joplin_task_sync.py
                tid = f"line-{note['id']}-{t['line_index']}"
            due, due_text = te.parse_due(t["text"])
            tasks.append({**base,
                "tid":        tid,
                "text":       t["text"],
                "checked":    t["checked"],
                "line_index": t["line_index"],
                "due":        due,
                "due_text":   due_text,
                "native":     False,
                "completed_on": None,
            })
    return tasks


def reconcile_stale_notebooks(settings, live_ids_by_title):
    """Heal settings after Joplin reassigns notebook IDs (e.g. a reinstall/resync
    that keeps notebook names but changes their IDs).

    For each settings entry whose ID no longer exists in Joplin but whose label
    matches a current live notebook, migrate its config (color, enabled, and any
    calendar_keywords / calendar_domains) onto the live ID, then drop the orphan.
    The orphan is treated as the pre-change source of truth, so its color wins.
    Orphans with no live title match (a genuinely deleted notebook) are left
    untouched. Returns True if anything changed.
    """
    nb_settings = settings.setdefault("notebooks", {})
    live_ids = set(live_ids_by_title.values())
    changed = False

    for nid in [n for n in nb_settings if n not in live_ids]:
        conf = nb_settings[nid]
        live_id = live_ids_by_title.get(conf.get("label"))
        if not live_id or live_id == nid:
            continue  # notebook truly deleted, or ambiguous title → leave as-is

        live_conf = nb_settings.setdefault(live_id, {})
        if "color" in conf:
            live_conf["color"] = conf["color"]
        live_conf.setdefault("enabled", conf.get("enabled", True))
        live_conf["label"] = conf.get("label", live_conf.get("label"))

        for mapname in ("calendar_keywords", "calendar_domains"):
            m = settings.get(mapname)
            if m and nid in m:
                m.setdefault(live_id, m.pop(nid))

        del nb_settings[nid]
        changed = True

    return changed


def get_notebooks(settings, folders_raw):
    by_id = {f["id"]: f for f in folders_raw}

    # True roots: parent_id empty or not in folder set
    roots = [f for f in folders_raw if not (f.get("parent_id") or "").strip() or f.get("parent_id") not in by_id]

    nb_settings = settings.setdefault("notebooks", {})

    # Map live titles → IDs, dropping any title held by >1 live root (ambiguous,
    # unsafe to auto-merge). Then migrate stale settings entries onto live IDs
    # before we assign default colors, so migrated config isn't overwritten.
    live_ids_by_title, dup_titles = {}, set()
    for root in roots:
        title = root["title"]
        if title in live_ids_by_title:
            dup_titles.add(title)
        live_ids_by_title[title] = root["id"]
    for title in dup_titles:
        live_ids_by_title.pop(title, None)

    # Notebooks that moved between root and sub-notebook first, so a demoted root is not taken for a vanished one.
    chains = folder_chains(folders_raw)
    changed = nv.reconcile_root_moves(settings, chains)
    changed = reconcile_stale_notebooks(settings, live_ids_by_title) or changed
    changed = nv.sync_subnotebooks(settings, chains) or changed
    color_idx = len([v for v in nb_settings.values() if "color" in v])

    notebooks = {}
    for root in roots:
        rid = root["id"]
        if rid not in nb_settings:
            nb_settings[rid] = {
                "enabled": True,
                "color": DEFAULT_COLORS[color_idx % len(DEFAULT_COLORS)],
                "label": root["title"],
            }
            color_idx += 1
            changed = True

        conf = nb_settings[rid]
        if "color" not in conf:  # promoted from sub-notebook with no former color
            conf["color"] = DEFAULT_COLORS[color_idx % len(DEFAULT_COLORS)]
            color_idx += 1
            changed = True
        if conf.get("label") != root["title"]:
            conf["label"] = root["title"]
            changed = True

        notebooks[rid] = {
            "name":    root["title"],
            "color":   conf.get("color", DEFAULT_COLORS[0]),
            "icon":    "",
            "enabled": conf.get("enabled", True),
        }

    if changed:
        save_settings(settings)

    return notebooks


# ── Task classification ───────────────────────────────────────────────────────

def classify_tasks(tasks, notebooks, enabled_ids, today):
    """enabled_ids: notebook IDs switched on (roots and sub-notebooks), see nv.is_visible."""
    # End of the current calendar week (Sunday); if today is Sunday, show through next Sunday
    days_to_sunday = (6 - today.weekday()) % 7 or 7
    w_end = today + timedelta(days=days_to_sunday)
    nw_start = w_end + timedelta(days=1)   # Next Monday
    nw_end   = nw_start + timedelta(days=6)  # Next Sunday
    look_back = today - timedelta(days=today.weekday())  # Monday of current week
    completed_w_end = w_end  # Sunday of current week

    today_list, overdue_list, week_map, next_week_map, future_map = [], [], {}, {}, {}
    completed_by_nb: dict[str, int] = {}  # nb_name → completed count

    for task in tasks:
        root_nb_id = task["root_id"]
        if not nv.is_visible(task, enabled_ids):
            continue
        due_date = task["due"]
        if not due_date:
            continue

        nb = notebooks.get(root_nb_id, {"name": "Other", "color": "#888780", "icon": ""})

        if task["checked"]:
            if look_back <= due_date <= completed_w_end:
                nb_name = nb.get("name", "Other")
                completed_by_nb[nb_name] = completed_by_nb.get(nb_name, 0) + 1
            continue

        raw_text = task["text"]
        task_obj = {
            "id":             task["note_id"],
            "tid":            task["tid"],
            "title":          clean_task_text(raw_text),
            "priority":       0,
            "notebook_id":    root_nb_id,
            "notebook_name":  nb.get("name", "Other"),
            "notebook_path":  task["path"] or nb.get("name", "Other"),
            "notebook_color": nb.get("color", "#888780"),
            "notebook_icon":  nb.get("icon", ""),
            "owners":         tp.extract_owners(raw_text),
            "overdue":        False,
            "overdue_days":   0,
        }

        if due_date < today:
            task_obj["overdue"] = True
            task_obj["overdue_days"] = (today - due_date).days
            overdue_list.append(task_obj)
        elif due_date == today:
            today_list.append(task_obj)
        elif today < due_date <= w_end:
            ds = due_date.strftime("%Y-%m-%d")
            week_map.setdefault(ds, []).append(task_obj)
        elif nw_start <= due_date <= nw_end:
            ds = due_date.strftime("%Y-%m-%d")
            next_week_map.setdefault(ds, []).append(task_obj)
        else:  # beyond next Sunday
            ds = due_date.strftime("%Y-%m-%d")
            future_map.setdefault(ds, []).append(task_obj)

    overdue_list.sort(key=lambda t: -t["overdue_days"])
    return today_list, overdue_list, week_map, next_week_map, future_map, 0, completed_by_nb


def build_chart(today_list, overdue_list, week_map, completed_by_nb=None, notebooks=None):
    all_tasks = today_list + overdue_list + [t for tasks in week_map.values() for t in tasks]
    pending, colors = {}, {}
    for task in all_tasks:
        nb = task["notebook_name"]
        pending[nb] = pending.get(nb, 0) + 1
        colors[nb] = task["notebook_color"]

    completed = completed_by_nb or {}

    # Fill colors for notebooks that only appear in completed
    if notebooks:
        for nb_id, nb in notebooks.items():
            nb_name = nb.get("name", "Other")
            if nb_name not in colors:
                colors[nb_name] = nb.get("color", "#888780")

    all_nbs = set(pending.keys()) | set(completed.keys())
    ordered = sorted(all_nbs, key=lambda nb: -(pending.get(nb, 0) + completed.get(nb, 0)))
    return {
        "labels":    [nb for nb in ordered],
        "values":    [pending.get(nb, 0) for nb in ordered],
        "completed": [completed.get(nb, 0) for nb in ordered],
        "colors":    [colors.get(nb, "#888780") for nb in ordered],
    }


# ── Flat task list for the dashboard views ───────────────────────────────────

def done_snapshot_path():
    return SETTINGS_FILE.parent / "done_snapshot.json"


def build_tasks(tasks, notebooks, enabled_ids, today, snapshot_checked, aliases=None):
    """Every open task, plus tasks finished today, as plain dicts for the UI.
    Due dates are ISO strings; free-text dues are no date with due_text kept.
    enabled_ids: notebook IDs switched on (roots and sub-notebooks), see nv.is_visible."""
    out = []
    for task in tasks:
        if not nv.is_visible(task, enabled_ids):
            continue
        if task["native"]:
            done = task["checked"] and task["completed_on"] == today
        else:
            done = task["checked"] and task["tid"] not in snapshot_checked
        if task["checked"] and not done:
            continue
        nb = notebooks.get(task["root_id"], {"name": "Other", "color": "#888780"})
        out.append({
            "id":             task["tid"],
            "note_id":        task["note_id"],
            "text":           task["text"],
            "title":          clean_task_text(task["text"]),
            "due":            task["due"].isoformat() if task["due"] else None,
            "due_text":       task["due_text"],
            "done":           done,
            "notebook_id":    task["root_id"],
            "notebook_name":  nb.get("name", "Other"),
            "notebook_path":  task["path"] or nb.get("name", "Other"),
            # Root first, down to the notebook the task sits in (Tasks > Notebook subgroups, sub-notebook chips).
            "notebook_path_ids":    list(task.get("path_ids") or ([task["root_id"]] if task.get("root_id") else [])),
            "notebook_path_titles": list(task.get("path_titles") or [nb.get("name", "Other")]),
            "notebook_color": nb.get("color", "#888780"),
            "owners":         te.apply_aliases(te.normalize_owners(tp.extract_owners(task["text"])), aliases),
        })
    return out


# ── Calendar ─────────────────────────────────────────────────────────────────

def event_email_domains(event):
    """Return set of lowercase domains from attendees + organizer."""
    domains = set()
    addresses = list(event.attendees)
    org = event.get("ORGANIZER")
    if org:
        addresses.append(org)
    for addr in addresses:
        s = str(addr).lower()
        if s.startswith("mailto:"):
            s = s[7:]
        if "@" in s:
            domains.add(s.split("@")[1].split(">")[0].strip())
    return domains


def match_event_color(summary, email_domains, settings, notebooks):
    s = summary.lower()
    # Title keyword match (first wins)
    for nb_id, keywords in settings.get("calendar_keywords", {}).items():
        for kw in keywords:
            if kw.lower() in s:
                color = notebooks.get(nb_id, {}).get("color") or CAL_DEFAULT_COLOR
                return color, nb_id
    # Email domain match (first wins)
    for nb_id, domains in settings.get("calendar_domains", {}).items():
        for domain in domains:
            if any(domain.lower() in ed for ed in email_domains):
                color = notebooks.get(nb_id, {}).get("color") or CAL_DEFAULT_COLOR
                return color, nb_id
    return CAL_DEFAULT_COLOR, ""


_cal_cache = {"at": None, "body": None, "digest": None}
# What Settings > Calendar shows: the last good download (time, calendar name), the event count in the window at the
# last expansion, the last error (redacted). Reset when the link in use changes.
_cal_status = {"ok_at": None, "name": None, "events": None, "error": None}
# The live feed is about 6 MB: parsing takes about 2.8 s and expanding recurring events about 0.3 s. Both are kept
# until the downloaded bytes change (parse) or the bytes or the day change (expansion).
_cal_parsed = {"digest": None, "cal": None, "window": None, "events": None}
_cal_lock = threading.Lock()


_VEVENT_RE = re.compile(rb"BEGIN:VEVENT\r?\n.*?END:VEVENT\r?\n?", re.S)
_VOLATILE_RE = re.compile(rb"^(?:DTSTAMP|CREATED|LAST-MODIFIED)[:;][^\n]*\n?", re.M)


def _feed_digest(body):
    """Fingerprint of what the feed says, not of how Google serialized it. Google re-sends the same calendar with the
    events in a different order and fresh DTSTAMP/CREATED/LAST-MODIFIED lines on every download, so a hash of the raw
    bytes never matches. Hash the events with those lines removed, sorted, plus everything outside the events."""
    events = sorted(_VOLATILE_RE.sub(b"", m) for m in _VEVENT_RE.findall(body))
    rest = _VOLATILE_RE.sub(b"", _VEVENT_RE.sub(b"", body))
    h = hashlib.sha256(rest)
    for e in events:
        h.update(e)
    return h.hexdigest()


def calendar_link():
    """(url, source) of the calendar in use, read on every call so a change from Settings > Calendar applies at the
    next fetch without a restart: the saved link ("file") wins over GCAL_ICAL_URL ("env"); (None, None) is off."""
    url, source = cf.resolve(cf.load_saved(CALENDAR_SECRET_FILE), GCAL_ICAL_URL)
    _remember_link(url)
    return url, source


def _calendar_bytes(url):
    """(body, sha256) of the iCal feed, downloaded at most every CAL_CACHE_SECONDS. A failed download raises and
    keeps no cache entry, so the next read tries again. A different link than last time drops every cache."""
    with _cal_lock:
        if _cal_cache.get("url") != url:
            _cal_cache.update(url=url, at=None, body=None, digest=None)
            _cal_parsed.update(digest=None, cal=None, window=None, events=None)
            _cal_status.update(ok_at=None, name=None, events=None, error=None)
        fresh = _cal_cache["at"] is not None and time.monotonic() - _cal_cache["at"] < CAL_CACHE_SECONDS
        if not fresh:
            body = cf.fetch(url, allowed_hosts=cf.hosts_for(url), timeout=CAL_FETCH_TIMEOUT)
            _cal_cache.update(at=time.monotonic(), body=body, digest=_feed_digest(body))
            _cal_status.update(ok_at=datetime.now(TZ).isoformat(timespec="seconds"), name=cf.calendar_name(body))
        return _cal_cache["body"], _cal_cache["digest"]


def _calendar_events(url, window_start, window_end):
    """Expanded events in the window. Re-parses only when the downloaded feed changed, re-expands only when the
    feed or the window changed. Records the outcome for Settings > Calendar."""
    try:
        body, digest = _calendar_bytes(url)
        window = (window_start.isoformat(), window_end.isoformat())
        with _cal_lock:
            if _cal_parsed["digest"] != digest:
                _cal_parsed.update(digest=digest, cal=icalendar.Calendar.from_ical(body), window=None, events=None)
            if _cal_parsed["window"] != window:
                _cal_parsed.update(window=window, events=recurring_ical_events.of(_cal_parsed["cal"]).between(
                    window_start, window_end))
            _cal_status.update(events=len(_cal_parsed["events"]), error=None)
            return _cal_parsed["events"]
    except Exception as e:
        with _cal_lock:
            _cal_status["error"] = safe_err(e)[:300]
        raise


def _calendar_window(today):
    start = datetime.combine(today, datetime.min.time(), TZ)  # midnight in TZ
    return start, start + timedelta(days=CAL_WINDOW_DAYS)


def calendar_source():
    """What the Settings row names: the feed's host, never the private URL."""
    url, _source = calendar_link()
    if not url:
        return None
    host = urlsplit(url).hostname or "iCal feed"
    return "Google Calendar (iCal)" if host == "calendar.google.com" else f"iCal feed ({host})"


def fetch_calendar(today, settings, notebooks):
    url, _source = calendar_link()
    if not url:
        return {"today": [], "week_counts": {}, "week_events": {}}
    if not HAS_ICAL:
        return {"today": [], "week_counts": {}, "week_events": {},
                "error": "Calendar libraries not installed (icalendar, recurring_ical_events)."}
    try:
        events = _calendar_events(url, *_calendar_window(today))

        week_counts: dict = {}
        week_events: dict = {}

        for event in events:
            dtstart_prop = event.get("DTSTART")
            if not dtstart_prop:
                continue
            dtstart = dtstart_prop.dt
            dtend_prop = event.get("DTEND")
            summary = str(event.get("SUMMARY", "Untitled"))

            if isinstance(dtstart, datetime):
                try:
                    dtstart = dtstart.astimezone(TZ) if dtstart.tzinfo else dtstart
                except Exception:
                    pass
                event_date = dtstart.date()
                start_h = dtstart.hour + dtstart.minute / 60
                if dtend_prop:
                    dtend = dtend_prop.dt
                    if isinstance(dtend, datetime):
                        try:
                            dtend = dtend.astimezone(TZ) if dtend.tzinfo else dtend
                        except Exception:
                            pass
                        end_h = dtend.hour + dtend.minute / 60
                    else:
                        end_h = 24.0
                else:
                    end_h = min(start_h + 1.0, 24.0)
            else:
                event_date = dtstart
                start_h, end_h = 0.0, 24.0

            ds = event_date.strftime("%Y-%m-%d")
            week_counts[ds] = week_counts.get(ds, 0) + 1
            domains = event_email_domains(event)
            color, color_key = match_event_color(summary, domains, settings, notebooks)
            week_events.setdefault(ds, []).append({
                "title":     summary,
                "start_h":   round(start_h, 4),
                "end_h":     round(end_h, 4),
                "color":     color,
                "color_key": color_key,
                "all_day":   not isinstance(dtstart, datetime),
            })

        for ds in week_events:
            week_events[ds].sort(key=lambda e: e["start_h"])

        today_ds = today.strftime("%Y-%m-%d")
        return {
            "today":       week_events.get(today_ds, []),
            "week_counts": week_counts,
            "week_events": week_events,
        }

    except Exception as e:
        return {"today": [], "week_counts": {}, "week_events": {},
                "error": f"Calendar feed failed: {safe_err(e)}"}


# ── Routes ────────────────────────────────────────────────────────────────────

STATIC_DIR = Path(__file__).parent / "static"


def _no_cache(resp):
    # Revalidate every time (ETag keeps it cheap), so a deploy shows at once.
    resp.headers["Cache-Control"] = "no-cache"
    return resp


_ASSET_RE = re.compile(r'(src|href)="(/static/[A-Za-z0-9_./-]+\.(?:js|css))"')


def build_token():
    """Who is running: the git commit baked into the image, or "dev" outside one."""
    return load_version()["commit"] or "dev"


def versioned_page(page):
    """index.html with ?v=<commit> on every script and stylesheet of ours, so a deploy changes their URLs.
    Without a commit (a dev run) the URLs stay plain: those files are always revalidated."""
    commit = load_version()["commit"]
    if commit:
        page = _ASSET_RE.sub(lambda m: f'{m.group(1)}="{m.group(2)}?v={commit}"', page)
    return page.replace("<!--BUILD-->", f'<meta name="app-build" content="{build_token()}">', 1)


@app.route("/")
def index():
    b = brand_info()
    page = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
    # Title is escaped HTML; the JSON blob escapes "<" so it can never close its script tag.
    blob = json.dumps(b).replace("<", "\\u003c")
    page = page.replace("<title>Joplin tasks</title>", f"<title>{html.escape(b['title'])}</title>", 1)
    page = page.replace("<!--BRAND-->", f'<script type="application/json" id="brand">{blob}</script>', 1)
    return _no_cache(Response(versioned_page(page), mimetype="text/html"))


@app.route("/static/<path:filename>")
def static_files(filename):
    # send_from_directory refuses paths that climb out of STATIC_DIR.
    resp = send_from_directory(str(STATIC_DIR), filename)
    # A URL carrying the running build's commit never changes content: cache it for good. Anything else
    # (HTML, themes, a stale or missing ?v=) is revalidated every time.
    commit = load_version()["commit"]
    if commit and request.args.get("v") == commit and filename.rsplit(".", 1)[-1] in ("js", "css"):
        resp.headers["Cache-Control"] = "public, max-age=31536000, immutable"
        return resp
    return _no_cache(resp)


# ── Branding ──────────────────────────────────────────────────────────────────

def brand_info():
    b = load_settings().get("branding") or {}
    logo = b.get("logo")
    url = None
    if isinstance(logo, dict) and logo.get("file") and (BRANDING_DIR / logo["file"]).is_file():
        url = f"/api/branding/logo?v={logo.get('v', '')}"
    return {"title": b.get("title") or branding.DEFAULT_TITLE, "subtitle": b.get("subtitle") or "", "logo": url}


def _save_branding(**changes):
    s = load_settings()
    b = dict(s.get("branding") or {})
    b.update(changes)
    s["branding"] = b
    save_settings(s)


@app.route("/api/branding", methods=["GET"])
def get_branding():
    return _no_cache(jsonify(brand_info()))


@app.route("/api/branding", methods=["POST"])
@require_write_auth
def post_branding():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({"ok": False, "error": "Invalid JSON"}), 400
    try:
        title, subtitle = branding.validate_texts(data.get("title"), data.get("subtitle"))
    except branding.BrandingError as e:
        return jsonify({"ok": False, "error": str(e)}), 400
    _save_branding(title=title, subtitle=subtitle)
    return jsonify({"ok": True, **brand_info()})


@app.route("/api/branding/logo", methods=["GET"])
def get_logo():
    logo = (load_settings().get("branding") or {}).get("logo")
    name = logo.get("file") if isinstance(logo, dict) else None
    if name not in {f"logo.{e}" for e in branding.LOGO_TYPES}:
        return jsonify({"ok": False, "error": "No logo"}), 404
    path = BRANDING_DIR / name
    if not path.is_file():
        return jsonify({"ok": False, "error": "No logo"}), 404
    resp = Response(path.read_bytes(), mimetype=branding.LOGO_TYPES[name.rsplit(".", 1)[1]])
    resp.headers["X-Content-Type-Options"] = "nosniff"
    resp.headers["Content-Security-Policy"] = "default-src 'none'; style-src 'unsafe-inline'; sandbox"
    resp.headers["Cache-Control"] = "public, max-age=31536000, immutable"
    return resp


def _remove_logo_files():
    for e in branding.LOGO_TYPES:
        (BRANDING_DIR / f"logo.{e}").unlink(missing_ok=True)


@app.route("/api/branding/logo", methods=["POST"])
@require_write_auth
def post_logo():
    if (request.content_length or 0) > branding.MAX_LOGO_BYTES + 4096:
        return jsonify({"ok": False, "error": "Logo is too large (max 200 KB)"}), 413
    f = request.files.get("file")
    data = f.read(branding.MAX_LOGO_BYTES + 1) if f else b""
    if len(data) > branding.MAX_LOGO_BYTES:
        return jsonify({"ok": False, "error": "Logo is too large (max 200 KB)"}), 413
    try:
        kind, data = branding.validate_logo(data)
    except branding.BrandingError as e:
        return jsonify({"ok": False, "error": str(e)}), 400
    BRANDING_DIR.mkdir(parents=True, exist_ok=True)
    _remove_logo_files()
    (BRANDING_DIR / f"logo.{kind}").write_bytes(data)
    _save_branding(logo={"file": f"logo.{kind}", "v": hashlib.sha256(data).hexdigest()[:12]})
    return jsonify({"ok": True, **brand_info()})


@app.route("/api/branding/logo", methods=["DELETE"])
@require_write_auth
def delete_logo():
    _remove_logo_files()
    _save_branding(logo=None)
    return jsonify({"ok": True, **brand_info()})


@app.route("/api/themes")
def api_themes():
    found, warns = themes.load_themes(STATIC_DIR / "themes", THEMES_DIR)
    for w in warns:
        if w["problem"].startswith("unknown token"):
            continue
        app.logger.warning("theme %s skipped: %s", w["file"], w["problem"])
    return _no_cache(jsonify({"themes": found, "warnings": warns}))


@app.route("/api/themes/backgrounds")
def api_backgrounds():
    files = []
    if THEMES_DIR.is_dir():
        files = [f for f in THEMES_DIR.iterdir() if themes.BG_NAME_RE.match(f.name) and f.is_file()]
    files.sort(key=lambda f: f.stat().st_mtime, reverse=True)
    return _no_cache(jsonify({"backgrounds": [{"name": f.name, "url": f"/api/themes/bg/{f.name}"} for f in files]}))


@app.route("/api/themes/bg/<name>")
def api_background_file(name):
    path = THEMES_DIR / name
    if not themes.BG_NAME_RE.match(name) or not path.is_file():
        return jsonify({"ok": False, "error": "No such image"}), 404
    resp = Response(path.read_bytes(), mimetype=themes.BG_TYPES[name.rsplit(".", 1)[1]])
    resp.headers["X-Content-Type-Options"] = "nosniff"
    resp.headers["Content-Security-Policy"] = "default-src 'none'; sandbox"
    resp.headers["Cache-Control"] = "public, max-age=31536000, immutable"
    return resp


@app.route("/api/themes/background", methods=["POST"])
@require_write_auth
def api_background_upload():
    if (request.content_length or 0) > themes.MAX_BG_BYTES + 8192:
        return jsonify({"ok": False, "error": "Image is too large (max 3 MB)"}), 413
    f = request.files.get("file")
    data = f.read(themes.MAX_BG_BYTES + 1) if f else b""
    if len(data) > themes.MAX_BG_BYTES:
        return jsonify({"ok": False, "error": "Image is too large (max 3 MB)"}), 413
    try:
        name, _ = themes.background_name(data)
    except themes.BackgroundError as e:
        return jsonify({"ok": False, "error": str(e)}), 400
    THEMES_DIR.mkdir(parents=True, exist_ok=True)
    (THEMES_DIR / name).write_bytes(data)
    return jsonify({"ok": True, "name": name, "url": f"/api/themes/bg/{name}"})


@app.route("/api/themes/background/<name>", methods=["DELETE"])
@require_write_auth
def api_background_delete(name):
    path = THEMES_DIR / name
    if not themes.BG_NAME_RE.match(name) or not path.is_file():
        return jsonify({"ok": False, "error": "No such image"}), 404
    path.unlink()
    return jsonify({"ok": True})


@app.route("/login")
def login():
    if not DASHBOARD_KEY:
        return redirect("/")
    if not hmac.compare_digest(request.args.get("key", "").encode(), DASHBOARD_KEY.encode()):
        return "Invalid key", 403, {"Referrer-Policy": "no-referrer"}
    resp = redirect("/")
    resp.headers["Referrer-Policy"] = "no-referrer"
    resp.set_cookie(AUTH_COOKIE, _auth_cookie_value(), max_age=AUTH_COOKIE_MAX_AGE,
                    httponly=True, samesite="Strict", secure=request.is_secure)
    return resp


@app.route("/api/settings", methods=["GET"])
def get_settings():
    """settings.json, healed against Joplin's notebooks, plus "_live": the notebook IDs Joplin has now
    (see nv.live_ids), or None when Joplin can't be read. The Settings sheet lists only live notebooks."""
    settings = load_settings()
    live = None
    try:
        folders = joplin_snapshot()["folders"] or []
    except Exception as e:  # Joplin down: serve settings as saved, the sheet says it can't list notebooks
        log.warning("settings: could not read notebooks: %s", safe_err(e))
    else:
        get_notebooks(settings, folders)  # saves any healing
        live = nv.live_ids(folder_chains(folders))
    settings.pop(ACCESS_EMAILS_KEY, None)  # who may log in is not for every reader
    return jsonify({**settings, "_live": live})


@app.route("/api/settings", methods=["POST"])
@require_write_auth
def post_settings():
    data = request.get_json(force=True)
    if not isinstance(data, dict):
        return jsonify({"ok": False, "error": "Invalid JSON"}), 400
    data.pop("_live", None)  # read-only, from GET
    # The Access allowlist is edited in settings.json only (README: Single sign-on), never from the page.
    allow = load_settings().get(ACCESS_EMAILS_KEY)
    if allow is None:
        data.pop(ACCESS_EMAILS_KEY, None)
    else:
        data[ACCESS_EMAILS_KEY] = allow
    # Branding has its own endpoints; a stale copy of settings must not wipe it.
    keep = load_settings().get("branding")
    if keep is None:
        data.pop("branding", None)
    else:
        data["branding"] = keep
    save_settings(data)
    return jsonify({"ok": True})


def joplin_error_message(e):
    if isinstance(e, requests.exceptions.ConnectionError):
        return f"Cannot reach Joplin at {JOPLIN_BASE}. Is it running?"
    if isinstance(e, requests.exceptions.Timeout):
        return "Joplin API timed out."
    if isinstance(e, requests.exceptions.HTTPError) and e.response is not None \
            and e.response.status_code == 403:
        return "Joplin rejected the API token (check JOPLIN_TOKEN)."
    return f"Joplin error: {safe_err(e)}"


def owner_stats(tasks, aliases):
    """{display name: {open, total}} over every checkbox task read from the notes, done ones included.
    Native Joplin to-dos have no owner field and are left out."""
    out = {}
    for t in tasks:
        if t.get("native"):
            continue
        for name in te.apply_aliases(te.normalize_owners(tp.extract_owners(t["text"])), aliases):
            e = out.setdefault(name, {"open": 0, "total": 0})
            e["total"] += 1
            if not t["checked"]:
                e["open"] += 1
    return out


def owner_stats_by_notebook(tasks, aliases):
    """{root notebook id: {display name: {open, total}}}, done tasks included, Unassigned left out."""
    out = {}
    for t in tasks:
        if t.get("native"):
            continue
        for name in te.apply_aliases(te.normalize_owners(tp.extract_owners(t["text"])), aliases):
            if name == "Unassigned":
                continue
            e = out.setdefault(t.get("root_id") or "", {}).setdefault(name, {"open": 0, "total": 0})
            e["total"] += 1
            if not t["checked"]:
                e["open"] += 1
    return out


def build_dashboard(force_refresh=False):
    """Everything the dashboard shows. Raises if Joplin can't be read."""
    today = local_today()
    snap = joplin_snapshot(force=force_refresh)
    # The first read of a new day takes the done-today snapshot: make sure the
    # data behind it was read today, not cached from before midnight.
    if done_snapshot.needs_snapshot(done_snapshot_path(), today.isoformat()) \
            and snap["fetched_at"].astimezone(TZ).date() != today:
        snap = joplin_snapshot(force=True)
    settings = load_settings()
    notebooks = get_notebooks(settings, snap["folders"])

    tasks = extract_tasks(snap["notes"], snap["folders"])
    enabled_ids = nv.enabled_folder_ids(settings, folder_chains(snap["folders"]))
    # Done-today snapshot over every task, so switching a notebook on later in the day does not
    # make its old done tasks look done today. Everything shown uses visible tasks only.
    checked_now = {t["tid"] for t in tasks if t["checked"] and not t["native"]}
    visible = [t for t in tasks if nv.is_visible(t, enabled_ids)]
    snapshot_checked = done_snapshot.snapshot_for_today(
        done_snapshot_path(), today.isoformat(), checked_now)
    flat_tasks = build_tasks(visible, notebooks, enabled_ids, today, snapshot_checked,
                             aliases=owner_aliases(settings))
    today_list, overdue_list, week_map, next_week_map, future_map, completed_today, completed_by_nb = \
        classify_tasks(visible, notebooks, enabled_ids, today)
    cal = fetch_calendar(today, settings, notebooks)
    chart = build_chart(today_list, overdue_list, week_map, completed_by_nb, notebooks)

    nb_info = {
        nb_id: {"name": nb["name"], "color": nb["color"], "enabled": nb["enabled"]}
        for nb_id, nb in notebooks.items()
    }

    return {
        "connected":          True,
        "todos_today":        today_list,
        "todos_overdue":      overdue_list,
        "todos_week":         week_map,
        "todos_next_week":    next_week_map,
        "todos_future":       future_map,
        "metrics": {
            "due_today":       len(today_list),
            "due_week":        sum(len(v) for v in week_map.values()),
            "overdue":         len(overdue_list),
            "completed_today": sum(1 for t in flat_tasks if t["done"]),
        },
        "tasks":      flat_tasks,
        "hidden_owners": hidden_owners(settings),
        "refresh_seconds": refresh_seconds(settings),
        "owner_stats": owner_stats(visible, owner_aliases(settings)),
        "owner_stats_nb": owner_stats_by_notebook(visible, owner_aliases(settings)),
        "joplin_host":         urlsplit(JOPLIN_BASE).netloc,
        "calendar_configured": bool(calendar_link()[0]),
        "notebooks":  nb_info,
        "calendar":   cal,
        "chart":      chart,
        "fetched_at": snap["fetched_at"].isoformat(),
        "joplin_url": JOPLIN_BASE,
        "tz":         TZ_NAME,
        "today":      today.isoformat(),
    }


_NOTE_ID_RE = re.compile(r"^[A-Za-z0-9]{1,64}$")
NOTE_BODY_MAX = 200_000


@app.route("/api/note/<note_id>")
def api_note(note_id):
    """Read-only view of one note for phones, which cannot open joplin:// links.

    Needs the same key as writing: it exposes whole note bodies, not just task lines.
    The page shows the body as text, never as HTML. `line` is the 1-based task line
    (found by tid, or by exact text), or null when it cannot be found."""
    if DASHBOARD_KEY and not can_write():
        return jsonify({"ok": False, "error": "Open your key link on this device first"}), 403
    if not _NOTE_ID_RE.match(note_id):
        return jsonify({"ok": False, "error": "Bad note id"}), 400
    try:
        note = joplin_request("GET", f"notes/{note_id}", {"fields": "id,title,body"})
    except Exception as e:
        return jsonify({"ok": False, "error": joplin_error_message(e)}), 502
    body = note.get("body") or ""
    line = None
    tid = (request.args.get("tid") or "").strip()
    if tid and not tid.startswith("todo-"):
        try:
            # Tagged tasks are found by tid alone: a line edited in Joplin is still worth showing.
            text = (request.args.get("text") or "").strip() or None if tid.startswith("line-") else None
            line = te.locate_line(body, tid, text) + 1
        except te.TaskLineError:
            pass
    return jsonify({"ok": True, "id": note_id, "title": note.get("title", ""), "body": body[:NOTE_BODY_MAX],
                    "truncated": len(body) > NOTE_BODY_MAX, "line": line,
                    "link": f"joplin://x-callback-url/openNote?id={note_id}"})


@app.route("/api/data")
def api_data():
    try:
        data = build_dashboard(force_refresh=request.args.get("refresh") == "1")
    except Exception as e:
        msg = joplin_error_message(e)
        log.warning("/api/data failed: %s", msg)
        # A failed read says nothing about who may write or which calendar is set: report those as they are,
        # so the page never turns read-only or "no calendar" because Joplin had a bad moment.
        return jsonify({"connected": False, "error": msg, **session_facts()})
    data.update(session_facts())
    return jsonify(data)


def session_facts():
    """Facts that need no Joplin call: write access for this request, the Joplin address, the calendar source."""
    ident = access_identity()
    access = ident and {"email": ident["email"], "allowed": ident["allowed"], "logout": cfa.LOGOUT_PATH}
    return {"can_write": can_write(), "auth_required": bool(DASHBOARD_KEY), "access": access or None,
            "joplin_host": urlsplit(JOPLIN_BASE).netloc,
            "calendar_configured": bool(calendar_link()[0]), "calendar_source": calendar_source()}


@app.route("/api/status")
def api_status():
    """Fast (no Joplin, no calendar): the page asks this first, so Settings is right while /api/data loads."""
    return _no_cache(jsonify(session_facts()))


def read_sync_status():
    """The headless Joplin loop's last-sync.json, cleaned, or {"available": False}.
    "pending": a Sync now request is waiting for the loop to pick it up."""
    path = SHARED_DIR / "last-sync.json"
    out = {"available": False, "pending": (SHARED_DIR / "sync-now").exists()}
    try:
        if path.stat().st_size > SYNC_STATUS_MAX_BYTES:
            return out
        raw = json.loads(path.read_text())
    except (OSError, ValueError):
        return out
    if not isinstance(raw, dict):
        return out

    def when(key):
        v = raw.get(key)
        try:
            return datetime.fromisoformat(v).isoformat() if isinstance(v, str) else None
        except ValueError:
            return None

    def count(key):
        v = raw.get(key)
        return v if isinstance(v, int) and not isinstance(v, bool) and v >= 0 else 0

    finished = when("finished_at")
    if not finished:
        return out
    err = raw.get("error")
    out.update(
        available=True,
        finished_at=finished,
        started_at=when("started_at"),
        reason=raw.get("reason") if raw.get("reason") in ("change", "timer", "manual", "startup", "tasksync") else "unknown",
        ok=raw.get("ok") is True,
        fetched=count("fetched"),
        updated=count("updated"),
        error=err[:300] if isinstance(err, str) and err else None,
    )
    return out


_TAG_RE = re.compile(r"^v\d+\.\d+\.\d+$")
_COMMIT_RE = re.compile(r"^[0-9a-f]{7,40}$")


def load_version(path=None):
    """{"version", "commit", "built", "label"} from the version.json baked into the image. version is the
    git tag, or "dev" when the image was built without one (or outside Docker); commit and built are None
    when unknown. label: "v2.3.2 · 84584d9 · built 2026-12-09 19:36" (build time in TZ)."""
    raw = {}
    try:
        raw = json.loads((path or VERSION_FILE).read_text())
    except (OSError, ValueError):
        pass
    if not isinstance(raw, dict):
        raw = {}
    tag, commit, built = raw.get("version"), raw.get("commit"), raw.get("built")
    version = tag if isinstance(tag, str) and _TAG_RE.match(tag) else "dev"
    commit = commit[:12] if isinstance(commit, str) and _COMMIT_RE.match(commit) else None
    try:
        when = datetime.fromisoformat(built).astimezone(TZ) if isinstance(built, str) and built else None
    except ValueError:
        when = None
    parts = [version] + ([commit] if commit else []) + ([f"built {when:%Y-%m-%d %H:%M}"] if when else [])
    return {"version": version, "commit": commit, "built": when.isoformat() if when else None,
            "label": " · ".join(parts)}


@app.route("/api/version")
def api_version():
    return _no_cache(jsonify(load_version()))


@app.route("/api/sync-status")
def api_sync_status():
    """The server sync (headless Joplin) plus Task Sync's last pass ("tasksync": null when it reported none),
    so the header status shows both from one small poll."""
    return _no_cache(jsonify({**read_sync_status(), "tasksync": read_task_sync_last()}))


@app.route("/api/sync-now", methods=["POST"])
@require_write_auth
def api_sync_now():
    """Ask the headless Joplin to sync now: write the trigger file it checks every 5 s."""
    if not SHARED_DIR.is_dir():
        return jsonify({"ok": False, "error": "Sync now is not set up on this server"}), 503
    requested = datetime.now(TZ).replace(microsecond=0)
    try:
        (SHARED_DIR / "sync-now").write_text(requested.isoformat() + "\n")
    except OSError as e:
        log.warning("cannot write the sync-now trigger: %s", e.strerror)
        return jsonify({"ok": False, "error": "Cannot ask the server to sync (shared folder not writable)"}), 503
    return jsonify({"ok": True, "requested_at": requested.isoformat()})


# ── Settings > Calendar (the link is write-only: never in a response or a log) ──

_cal_tests = deque()
_cal_tests_lock = threading.Lock()


def _cal_test_allowed(now=None):
    """Rate limit for Test link: CAL_TEST_LIMIT downloads per CAL_TEST_WINDOW seconds."""
    now = time.monotonic() if now is None else now
    with _cal_tests_lock:
        while _cal_tests and now - _cal_tests[0] >= CAL_TEST_WINDOW:
            _cal_tests.popleft()
        if len(_cal_tests) >= CAL_TEST_LIMIT:
            return False
        _cal_tests.append(now)
        return True


def calendar_status(refresh=True):
    """What Settings > Calendar shows. Never the link: only whether one is set, where from, and what the last
    download said. refresh=True downloads first if the cache is stale, so the sheet is current when opened."""
    url, source = calendar_link()
    out = {"ok": True, "set": bool(url), "source": source, "env_fallback": bool(GCAL_ICAL_URL),
           "label": calendar_source(), "window_days": CAL_WINDOW_DAYS, "allowed_hosts": sorted(cf.ALLOWED_HOSTS),
           "connected": False, "name": None, "last_ok_at": None, "events": None, "error": None}
    if not url:
        return out
    if not HAS_ICAL:
        out["error"] = "Calendar libraries not installed (icalendar, recurring_ical_events)."
        return out
    if refresh:
        try:
            _calendar_events(url, *_calendar_window(datetime.now(TZ).date()))
        except Exception:  # recorded in _cal_status by _calendar_events
            pass
    with _cal_lock:
        st = dict(_cal_status) if _cal_cache.get("url") == url else {}
    out.update(name=st.get("name"), last_ok_at=st.get("ok_at"), events=st.get("events"), error=st.get("error"),
               connected=bool(st.get("ok_at")) and not st.get("error"))
    return out


def _calendar_read_guard():
    if DASHBOARD_KEY and not can_write():
        return jsonify({"ok": False, "error": "Open your key link on this device first"}), 403
    return None


@app.route("/api/calendar", methods=["GET"])
def get_calendar():
    denied = _calendar_read_guard()
    return denied or _no_cache(jsonify(calendar_status()))


@app.route("/api/calendar/test", methods=["POST"])
@require_write_auth
def post_calendar_test():
    """Download a pasted link and report its name and event count. Nothing is saved."""
    data = request.get_json(silent=True)
    try:
        url = cf.check_url(data.get("url") if isinstance(data, dict) else None)
    except cf.CalendarLinkError as e:
        return jsonify({"ok": False, "error": str(e)}), 400
    _remember_link(url)
    if not _cal_test_allowed():
        return jsonify({"ok": False, "error": "Too many tests. Wait a minute and try again."}), 429
    if not HAS_ICAL:
        return jsonify({"ok": False, "error": "Calendar libraries not installed."}), 503
    try:
        body = cf.fetch(url)
    except cf.CalendarFetchError as e:
        return jsonify({"ok": False, "error": f"Test failed: {safe_err(e)}"}), 502
    try:
        events = recurring_ical_events.of(icalendar.Calendar.from_ical(body)).between(
            *_calendar_window(datetime.now(TZ).date()))
    except Exception:
        return jsonify({"ok": False, "error": "Test failed: that link did not return a calendar."}), 422
    log.info("calendar link tested: ok, %d event(s) in %d days", len(events), CAL_WINDOW_DAYS)
    return jsonify({"ok": True, "name": cf.calendar_name(body), "events": len(events),
                    "window_days": CAL_WINDOW_DAYS})


@app.route("/api/calendar/link", methods=["POST"])
@require_write_auth
def post_calendar_link():
    """Replace the calendar link (stored in CALENDAR_SECRET_FILE). Used from the next fetch on."""
    data = request.get_json(silent=True)
    try:
        url = cf.check_url(data.get("url") if isinstance(data, dict) else None)
    except cf.CalendarLinkError as e:
        return jsonify({"ok": False, "error": str(e)}), 400
    _remember_link(url)
    try:
        cf.save(CALENDAR_SECRET_FILE, url)
    except OSError as e:
        log.warning("cannot save the calendar link: %s", e.strerror)
        return jsonify({"ok": False, "error": "Cannot save (data folder not writable)"}), 503
    log.info("calendar link replaced (saved in the data folder)")
    return jsonify(calendar_status())


@app.route("/api/calendar/link", methods=["DELETE"])
@require_write_auth
def delete_calendar_link():
    """Remove the saved link: the env link applies if there is one, else the calendar is off."""
    try:
        removed = cf.remove(CALENDAR_SECRET_FILE)
    except OSError as e:
        log.warning("cannot remove the calendar link: %s", e.strerror)
        return jsonify({"ok": False, "error": "Cannot remove (data folder not writable)"}), 503
    if removed:
        log.info("calendar link removed; %s", "the env link applies" if GCAL_ICAL_URL else "calendar off")
    return jsonify(calendar_status())


# ── Joplin: 00 notes (Kanban): Task Sync's views config in /shared ──────────
# Task Sync (joplin-task-sync, its own container) reads task-sync-views.json each pass to decide which
# notebooks get the 00 - Task List / Kanban Board / Weekly Board notes, and writes task-sync-status.json
# after each pass. Separate from the dashboard's own notebook switches (settings.json).
TASK_SYNC_VIEWS_NAME = "task-sync-views.json"
TASK_SYNC_STATUS_NAME = "task-sync-status.json"


def read_task_sync_status():
    """Task Sync's last pass from /shared, cleaned, or {"available": False}."""
    out = {"available": False}
    try:
        path = SHARED_DIR / TASK_SYNC_STATUS_NAME
        if path.stat().st_size > SYNC_STATUS_MAX_BYTES:
            return out
        raw = json.loads(path.read_text())
    except (OSError, ValueError):
        return out
    if not isinstance(raw, dict):
        return out

    def when(key):
        v = raw.get(key)
        try:
            return datetime.fromisoformat(v).isoformat() if isinstance(v, str) else None
        except ValueError:
            return None

    finished = when("finished_at")
    if not finished:
        return out
    err = raw.get("error")
    interval = raw.get("interval_seconds")
    out.update(available=True, finished_at=finished, next_run_at=when("next_run_at"), ok=raw.get("ok") is True,
               error=err[:300] if isinstance(err, str) and err else None,
               interval_seconds=interval if isinstance(interval, int) and not isinstance(interval, bool) else None)
    return out


# ── Settings > Task lists: when Task Sync rebuilds the 00 notes ─────────────
# Task Sync reads tasksync-settings.json every loop and takes tasksync-now (a trigger file) to run a pass
# at once. The dashboard writes the trigger after every successful task write, so the 00 notes follow a
# change in seconds instead of waiting for the timer. Task Sync writes last-tasksync.json after each pass.
TASKSYNC_SETTINGS_NAME = "tasksync-settings.json"
TASKSYNC_TRIGGER_NAME = "tasksync-now"
TASKSYNC_LAST_NAME = "last-tasksync.json"


def nudge_task_sync():
    """Ask Task Sync for a pass: after a task write that reached Joplin (the browser held it for the undo
    window first; an undo is a write too and nudges again). Skipped when nudging is off. A trigger already
    waiting (a person's "manual") is kept. Never raises: the write that called it has already succeeded."""
    try:
        settings, _ = tss.load_settings(SHARED_DIR / TASKSYNC_SETTINGS_NAME)
        if settings["nudge_enabled"]:
            tss.write_trigger(SHARED_DIR / TASKSYNC_TRIGGER_NAME, keep_existing=True)
    except Exception as e:   # a nudge is a courtesy
        log.warning("cannot nudge Task Sync: %s", e.__class__.__name__)


def read_task_sync_last():
    """Task Sync's last-tasksync.json, cleaned, or None."""
    try:
        path = SHARED_DIR / TASKSYNC_LAST_NAME
        if path.stat().st_size > SYNC_STATUS_MAX_BYTES:
            return None
        return tss.clean_last(json.loads(path.read_text()))
    except (OSError, ValueError):
        return None


@app.route("/api/task-sync/lists", methods=["GET"])
def get_task_sync_lists():
    """Settings > Task lists: the timing settings, the last pass and whether a request is waiting."""
    if DASHBOARD_KEY and not can_write():
        return jsonify({"ok": False, "error": "Open your key link on this device first"}), 403
    settings, problems = tss.load_settings(SHARED_DIR / TASKSYNC_SETTINGS_NAME)
    return _no_cache(jsonify({
        "ok": True, "shared": SHARED_DIR.is_dir(), "settings": settings, "problems": problems,
        "bounds": {k: list(v) for k, v in tss.BOUNDS.items()}, "last": read_task_sync_last(),
        "pending": (SHARED_DIR / TASKSYNC_TRIGGER_NAME).exists()}))


@app.route("/api/task-sync/lists", methods=["POST"])
@require_write_auth
def post_task_sync_lists():
    """Save the timing settings (atomic). Task Sync re-reads the file every loop: no restart."""
    if not SHARED_DIR.is_dir():
        return jsonify({"ok": False, "error": "The shared folder is not set up on this server"}), 503
    data = request.get_json(silent=True)
    try:
        clean = tss.save_settings(SHARED_DIR / TASKSYNC_SETTINGS_NAME, data)
    except ValueError as e:
        return jsonify({"ok": False, "error": str(e)}), 400
    except OSError as e:
        log.warning("cannot write the task lists settings: %s", e.strerror)
        return jsonify({"ok": False, "error": "Cannot save (shared folder not writable)"}), 503
    log.info("task lists settings saved: %s", clean)
    return jsonify({"ok": True, "settings": clean})


@app.route("/api/task-sync/update-now", methods=["POST"])
@require_write_auth
def post_task_sync_update_now():
    """Update lists now: write the trigger Task Sync checks every 5 s. "manual" in it makes the pass run
    even with nudging off (the person asked); it still waits out the minimum gap."""
    if not tss.write_trigger(SHARED_DIR / TASKSYNC_TRIGGER_NAME, "manual\n"):
        return jsonify({"ok": False, "error": "Cannot ask Task Sync (shared folder not set up or not writable)"}), 503
    return jsonify({"ok": True, "requested_at": datetime.now(TZ).replace(microsecond=0).isoformat()})


def notebook_tree(folders):
    """Notebooks in tree order (each root, then its children depth-first, by title), without Trash.
    Each: id, title, parent_id, depth (0 = root), path ("Root / Child")."""
    chains = folder_chains(folders)
    kids = {}
    for f in folders:
        kids.setdefault(f.get("parent_id") or "", []).append(f)
    rows = []

    def walk(parent, depth, seen):
        for f in sorted(kids.get(parent, []), key=lambda x: (x.get("title") or "").lower()):
            if f["id"] in seen:
                continue
            chain = chains.get(f["id"]) or []
            if chain and chain[0].get("title") in tsv.TRASH_TITLES:
                continue
            rows.append({"id": f["id"], "title": f.get("title", ""), "parent_id": f.get("parent_id") or "",
                         "depth": depth, "path": " / ".join(c.get("title", "") for c in chain)})
            walk(f["id"], depth + 1, seen | {f["id"]})

    walk("", 0, frozenset())
    return rows


def _views_path():
    return SHARED_DIR / TASK_SYNC_VIEWS_NAME


@app.route("/api/task-sync/views", methods=["GET"])
def get_task_sync_views():
    """The notebook tree, Task Sync's views config and its last pass. Needs the key, like writing."""
    if DASHBOARD_KEY and not can_write():
        return jsonify({"ok": False, "error": "Open your key link on this device first"}), 403
    try:
        folders = joplin_snapshot()["folders"] or []
    except Exception as e:
        return jsonify({"ok": False, "error": joplin_error_message(e)}), 502
    error = None
    try:
        conf = tsv.load_views(_views_path())
        exists = conf is not None
    except tsv.ViewsConfigError as e:
        conf, exists, error = None, True, str(e)
    return _no_cache(jsonify({
        "ok": True, "notebooks": notebook_tree(folders), "views": conf or {}, "exists": exists, "error": error,
        "shared": SHARED_DIR.is_dir(), "status": read_task_sync_status()}))


@app.route("/api/task-sync/views", methods=["POST"])
@require_write_auth
def post_task_sync_views():
    """Replace Task Sync's views config (atomic: temp file, then rename). Only live notebook ids are kept.
    Refused until Task Sync has written the file once (its first pass builds it from the old exclusion
    list); saving before that would replace that migration with whatever the page showed."""
    if not SHARED_DIR.is_dir():
        return jsonify({"ok": False, "error": "The shared folder is not set up on this server"}), 503
    data = request.get_json(silent=True)
    if not isinstance(data, dict) or not isinstance(data.get("views"), dict):
        return jsonify({"ok": False, "error": "Invalid JSON"}), 400
    try:
        clean = tsv.normalize_views(data["views"])
    except tsv.ViewsConfigError as e:
        return jsonify({"ok": False, "error": str(e)}), 400
    path = _views_path()
    if not path.exists():
        return jsonify({"ok": False, "error": "Task Sync has not run yet. Try again after its first pass."}), 409
    try:
        live = {f["id"] for f in joplin_snapshot()["folders"] or []}
    except Exception as e:
        return jsonify({"ok": False, "error": joplin_error_message(e)}), 502
    clean = {k: v for k, v in clean.items() if k in live}
    try:
        tsv.save_views(path, clean)
    except OSError as e:
        log.warning("cannot write the task sync views config: %s", e.strerror)
        return jsonify({"ok": False, "error": "Cannot save (shared folder not writable)"}), 503
    log.info("task sync views saved: %d notebook(s) selected", len(clean))
    return jsonify({"ok": True, "views": clean})


def _plural(n, word):
    return f"{n} {word}{'' if n == 1 else 's'}"


def summarize(metrics, today_events, calendar_error=None):
    """Compact counts + one-line summary (for widgets, Home Assistant, etc.)."""
    timed = sorted((e for e in today_events if not e.get("all_day")), key=lambda e: e["start_h"])
    first = None
    if timed:
        mins = round(timed[0]["start_h"] * 60)
        first = f"{mins // 60:02d}:{mins % 60:02d}"
    overdue, due_today, due_week = metrics["overdue"], metrics["due_today"], metrics["due_week"]

    parts = [f"{overdue} overdue", f"{due_today} due today", f"{due_week} more this week"]
    if calendar_error:
        meetings = "calendar unavailable"
    elif today_events:
        meetings = _plural(len(today_events), "meeting") + (f", first at {first}" if first else "")
    else:
        meetings = "no meetings"
    out = {
        "overdue":        overdue,
        "due_today":      due_today,
        "due_week":       due_week,
        "meetings_today": None if calendar_error else len(today_events),
        "first_meeting":  first,
        "summary":        ", ".join(parts) + "; " + meetings + ".",
    }
    if calendar_error:
        out["calendar_error"] = calendar_error
    return out


@app.route("/api/summary")
def api_summary():
    try:
        data = build_dashboard()
    except Exception as e:
        return jsonify({"error": joplin_error_message(e)}), 503
    cal = data["calendar"]
    return jsonify(summarize(data["metrics"], cal.get("today", []), cal.get("error")))


def snapshot_set_body(note_id, body):
    """Keep the cached snapshot in step with what we just wrote to Joplin."""
    with _snapshot_lock:
        for n in _snapshot["notes"] or []:
            if n["id"] == note_id:
                n["body"] = body
                break


def _conflict(msg="Task changed in Joplin"):
    return jsonify({"ok": False, "conflict": True, "error": msg}), 409


def _local_noon_ms(d):
    """Joplin to-do due stamp for a calendar day: noon in TZ, safe from midnight edges."""
    return int(datetime.combine(d, datetime.min.time(), TZ).replace(hour=12).timestamp() * 1000)


_write_lock = threading.Lock()  # one read-modify-write on a note at a time


def _task_write(op):
    with _write_lock:
        return _task_write_locked(op)


def _task_write_locked(op):
    """Shared write path for /api/task/complete and /api/task/due.

    Re-reads the note, confirms the task line is still the one the UI showed
    (tid marker, or note id + exact text), changes that one line, and PUTs the
    body. A line that moved or was edited in Joplin is a 409, never an overwrite."""
    data = request.get_json(force=True, silent=True) or {}
    tid = (data.get("id") or data.get("tid") or "").strip()
    note_id = (data.get("source_note_id") or data.get("note_id") or "").strip()
    text = data.get("text")
    if text is not None:
        text = str(text).strip()
    if not tid or not note_id:
        return jsonify({"ok": False, "error": "Missing id or note id"}), 400
    change_id = data.get("change_id")
    if change_id is not None and not (isinstance(change_id, str) and _CHANGE_ID_RE.match(change_id)):
        return jsonify({"ok": False, "error": "Bad change id"}), 400
    change_id = change_id or f"srv-{secrets.token_hex(6)}"

    owner = old_name = None
    if op == "owner":
        mode = data.get("mode", "set")
        if mode not in ("set", "replace", "add"):
            return jsonify({"ok": False, "error": "mode must be set, replace or add"}), 400
        try:
            owner = te.clean_owner_name(data.get("owner"))
        except ValueError as e:
            return jsonify({"ok": False, "error": str(e)}), 400
        if mode == "replace":
            old_name = data.get("old")
            if not isinstance(old_name, str) or not old_name.strip() or len(old_name) > te.MAX_OWNER_NAME:
                return jsonify({"ok": False, "error": "Say which name to replace"}), 400
            op = "owner_replace"
        elif mode == "add":
            op = "owner_add"
        if tid.startswith("todo-"):
            return jsonify({"ok": False, "error": "A to-do note has no owner field"}), 400

    iso = None
    if op == "due":
        if "due" not in data:
            return jsonify({"ok": False, "error": "Missing due"}), 400
        if data["due"] is None:
            op = "clear"
        else:
            try:
                iso = date.fromisoformat(str(data["due"])).isoformat()
            except ValueError:
                return jsonify({"ok": False, "error": "due must be YYYY-MM-DD or null"}), 400

    if tid.startswith("todo-"):  # native Joplin to-do
        try:
            note = joplin_request("GET", f"notes/{note_id}", {"fields": "id,is_todo,todo_due,todo_completed"})
            if not note.get("is_todo"):
                return _conflict()
            fields = {"done": {"todo_completed": int(time.time() * 1000)},
                      "clear": {"todo_due": 0},
                      "due": {"todo_due": _local_noon_ms(date.fromisoformat(iso)) if iso else 0}}[op]
            joplin_request("PUT", f"notes/{note_id}", json_body=fields)
        except Exception as e:
            return jsonify({"ok": False, "error": f"Joplin update failed: {safe_err(e)}"}), 502
        invalidate_snapshot()
        nudge_task_sync()
        _log_task_change({"change_id": change_id, "kind": "change", "op": op, "note_id": note_id, "tid": tid,
                          "old_fields": {k: note.get(k) for k in fields}, "new_fields": fields})
        return jsonify({"ok": True, "text": text or "", "due": iso, "change_id": change_id})

    try:
        note = joplin_request("GET", f"notes/{note_id}", {"fields": "id,body"})
    except Exception as e:
        return jsonify({"ok": False, "error": f"Joplin fetch failed: {safe_err(e)}"}), 502

    body = note.get("body", "")
    try:
        idx = te.locate_line(body, tid, text)
        new_body, new_text = te.edit_body(body, tid, text, op, iso, owner=owner, old=old_name,
                                          aliases=owner_aliases(load_settings()))
    except te.TaskLineError as e:
        return _conflict(str(e))

    if new_body != body:
        try:
            joplin_request("PUT", f"notes/{note_id}", json_body={"body": new_body})
        except Exception as e:
            return jsonify({"ok": False, "error": f"Joplin update failed: {safe_err(e)}"}), 502
        snapshot_set_body(note_id, new_body)
        nudge_task_sync()
        if op.startswith("owner"):
            _log_owner_changes(f"single-{secrets.token_hex(4)}", note_id,
                               [(body.splitlines()[idx], new_body.splitlines()[idx])], force_kind=None if op == "owner" else "reassign")
    _log_task_change({"change_id": change_id, "kind": "change", "op": op, "note_id": note_id, "tid": tid,
                      "old_line": body.splitlines()[idx], "new_line": new_body.splitlines()[idx]})

    due, due_text = te.parse_due(new_text)
    out = {"ok": True, "text": new_text, "change_id": change_id,
           "due": due.isoformat() if due else None, "due_text": due_text}
    if op.startswith("owner"):
        out["owners"] = _owners_for(new_text)
    return jsonify(out)


def _owners_for(text):
    """Owners a task line reads as, after the alias map (what the UI shows)."""
    return te.apply_aliases(te.normalize_owners(tp.extract_owners(text)), owner_aliases(load_settings()))


def _owner_change_kind(old_line):
    """'assign' when the line had no owner before, else 'reassign'."""
    m = te.split_line(old_line)[2]
    return "assign" if m and tp.extract_owners(m.group("body")) == ["Unassigned"] else "reassign"


def _log_owner_changes(merge_id, note_id, pairs, force_kind=None, extra=None):
    """Record written lines. A failing log never undoes the write; it is reported in the server log."""
    try:
        owner_bulk.append_log(OWNER_LOG, [
            {"merge_id": merge_id, "kind": force_kind or _owner_change_kind(old), "ts": owner_bulk.now_iso(),
             "note_id": note_id, "old_line": old, "new_line": new, **(extra or {})} for old, new in pairs])
    except OSError as e:
        app.logger.error("could not write %s: %s", OWNER_LOG, e)


_CHANGE_ID_RE = re.compile(r"^[A-Za-z0-9_-]{6,40}$")


def _log_task_change(record):
    """Append one write or revert to TASK_LOG. A failing log never undoes the write; it is reported in the
    server log. Also logged (without line text) to the server log, so `docker logs` shows every write."""
    record = {"ts": owner_bulk.now_iso(), **record}
    log.info("task %s %s note=%s tid=%s change=%s", record.get("kind"), record.get("op", ""),
             record.get("note_id"), record.get("tid"), record.get("change_id"))
    try:
        owner_bulk.append_log(TASK_LOG, [record])
    except OSError as e:
        log.error("could not write %s: %s", TASK_LOG, e)


def _line_view(line):
    """What the page shows for a task line: text, done, due, due text, owners."""
    _, _, m = te.split_line(line or "")
    if not m:
        return {}
    text = m.group("body").strip()
    due, due_text = te.parse_due(text)
    return {"text": text, "done": m.group("mark") in "xX",
            "due": due.isoformat() if due else None, "due_text": due_text, "owners": _owners_for(text)}


@app.route("/api/task/revert", methods=["POST"])
@require_write_auth
def api_task_revert():
    """Undo one committed task change by its change id: put the old line back, but only where the line still
    reads as the change left it (else 409, nothing written). Reverting twice is a no-op."""
    data = request.get_json(force=True, silent=True) or {}
    cid = data.get("change_id")
    if not (isinstance(cid, str) and _CHANGE_ID_RE.match(cid)):
        return jsonify({"ok": False, "error": "Bad change id"}), 400
    with _write_lock:
        rows = owner_bulk.read_log(TASK_LOG)
        rec = next((r for r in reversed(rows) if r.get("change_id") == cid and r.get("kind") == "change"), None)
        if rec is None:
            return jsonify({"ok": False, "error": "That change has not reached the server"}), 404
        if any(r.get("kind") == "revert" and r.get("change_id") == cid for r in rows):
            return jsonify({"ok": True, "already": True, **_line_view(rec.get("old_line"))})
        note_id = rec["note_id"]
        if "old_fields" in rec:  # native to-do
            try:
                note = joplin_request("GET", f"notes/{note_id}", {"fields": "id,todo_due,todo_completed"})
                if any(note.get(k) != v for k, v in rec["new_fields"].items()):
                    return _conflict("Changed in Joplin since; not undone")
                joplin_request("PUT", f"notes/{note_id}", json_body=rec["old_fields"])
            except Exception as e:
                return jsonify({"ok": False, "error": f"Joplin update failed: {safe_err(e)}"}), 502
            invalidate_snapshot()
            nudge_task_sync()
            _log_task_change({"change_id": cid, "kind": "revert", "op": rec.get("op"), "note_id": note_id,
                              "tid": rec.get("tid"), "old_fields": rec["new_fields"], "new_fields": rec["old_fields"]})
            return jsonify({"ok": True})
        try:
            note = joplin_request("GET", f"notes/{note_id}", {"fields": "id,body"})
        except Exception as e:
            return jsonify({"ok": False, "error": f"Joplin fetch failed: {safe_err(e)}"}), 502
        body = note.get("body", "")
        if rec["old_line"] != rec["new_line"]:
            new_body, done, _ = owner_merge.undo_body(body, [rec])
            if not done:
                return _conflict("Changed in Joplin since; not undone")
            try:
                joplin_request("PUT", f"notes/{note_id}", json_body={"body": new_body})
            except Exception as e:
                return jsonify({"ok": False, "error": f"Joplin update failed: {safe_err(e)}"}), 502
            snapshot_set_body(note_id, new_body)
            nudge_task_sync()
        _log_task_change({"change_id": cid, "kind": "revert", "op": rec.get("op"), "note_id": note_id,
                          "tid": rec.get("tid"), "old_line": rec["new_line"], "new_line": rec["old_line"]})
    return jsonify({"ok": True, **_line_view(rec["old_line"])})


@app.route("/api/task/complete", methods=["POST"])
@require_write_auth
def api_task_complete():
    return _task_write("done")


@app.route("/api/task/due", methods=["POST"])
@require_write_auth
def api_task_due():
    return _task_write("due")


@app.route("/api/task/owner", methods=["POST"])
@require_write_auth
def api_task_owner():
    return _task_write("owner")


# ── Bulk owner changes: plan (no writes), then apply one note at a time ───────

def _bulk_tasks(data):
    """Validated [{tid, note_id, text}] from a request, or an error string."""
    raw = data.get("tasks")
    if not isinstance(raw, list) or not raw:
        return None, "No tasks given"
    if len(raw) > owner_bulk.MAX_TASKS:
        return None, f"Too many tasks (max {owner_bulk.MAX_TASKS})"
    out, seen = [], set()
    for t in raw:
        if not isinstance(t, dict) or not all(isinstance(t.get(k), str) and t.get(k) for k in ("id", "note_id")):
            return None, "Each task needs an id and a note id"
        text = t.get("text")
        if text is not None and not isinstance(text, str):
            return None, "Task text must be text"
        key = (t["note_id"], t["id"])
        if key not in seen:
            seen.add(key)
            out.append({"tid": t["id"].strip(), "note_id": t["note_id"].strip(), "text": (text or "").strip() or None})
    return out, None


@app.route("/api/owners/plan", methods=["POST"])
@require_write_auth
def api_owners_plan():
    data = request.get_json(force=True, silent=True) or {}
    try:
        owner = te.clean_owner_name(data.get("assign_to"))
    except ValueError as e:
        return jsonify({"ok": False, "error": str(e)}), 400
    tasks, err = _bulk_tasks(data)
    if err:
        return jsonify({"ok": False, "error": err}), 400
    try:
        notes = {n["id"]: n for n in (joplin_snapshot()["notes"] or [])}
    except Exception as e:
        return jsonify({"ok": False, "error": f"Joplin fetch failed: {safe_err(e)}"}), 502
    items, skipped, per_note, examples, unassigned = [], [], {}, [], []
    kinds = {"assign": 0, "reassign": 0}
    for t in tasks:
        if t["tid"].startswith("todo-"):
            skipped.append({"text": t["text"] or t["tid"], "reason": "A to-do note has no owner field"})
            continue
        items.append(t)
        note = notes.get(t["note_id"]) or {}
        per_note.setdefault(t["note_id"], {"note_id": t["note_id"], "title": note.get("title") or t["note_id"], "count": 0})
        per_note[t["note_id"]]["count"] += 1
        if note:
            try:
                lines = (note.get("body") or "").splitlines()
                idx = te.locate_line(note.get("body") or "", t["tid"], t["text"])
                kind = _owner_change_kind(lines[idx])
                kinds[kind] += 1
                if kind == "assign":
                    m = te.split_line(lines[idx])[2]
                    unassigned.append({"key": owner_bulk.line_key(t["note_id"], t["tid"]),
                                       "note": per_note[t["note_id"]]["title"],
                                       "text": clean_task_text(m.group("body")) if m else "",
                                       "from": te.owner_text(lines[idx])})
                new_line = te.set_owner_line(lines[idx], owner)
                if len(examples) < 3 and new_line != lines[idx]:
                    examples.append({"note": per_note[t["note_id"]]["title"], "old": lines[idx], "new": new_line})
            except te.TaskLineError:
                pass
    if not items:
        return jsonify({"ok": False, "error": "Nothing to assign"}), 400
    pid = owner_bulk.PLANS.put({"kind": "assign", "owner": owner, "items": items})
    return jsonify({"ok": True, "plan_id": pid, "owner": owner, "lines": len(items),
                    "assigned": kinds["assign"], "reassigned": kinds["reassign"],
                    "notes": list(per_note.values()), "examples": examples, "skipped": skipped,
                    "placeholders": owner_bulk.group_placeholders(unassigned)})


@app.route("/api/owners/apply", methods=["POST"])
@require_write_auth
def api_owners_apply():
    data = request.get_json(force=True, silent=True) or {}
    plan = owner_bulk.PLANS.get(str(data.get("plan_id") or ""))
    if not plan:
        return jsonify({"ok": False, "error": "This plan expired. Start again."}), 404
    note_id = str(data.get("note_id") or "")
    if plan.get("kind") == "merge":
        return _apply_merge_note(data["plan_id"], plan, note_id)
    exclude = data.get("exclude")
    if exclude is not None and (not isinstance(exclude, list) or not all(isinstance(x, str) for x in exclude)
                                or len(exclude) > owner_bulk.MAX_TASKS):
        return jsonify({"ok": False, "error": "exclude must be a list of line keys"}), 400
    left_out = set(exclude or [])   # the client can only leave planned lines out, never add any
    items = [i for i in plan["items"] if i["note_id"] == note_id]
    if not items:
        return jsonify({"ok": False, "error": "That note is not part of the plan"}), 404
    with _write_lock:
        if note_id in plan["applied"]:
            return jsonify({"ok": True, "changed": 0, "skipped": [], "already": True})
        try:
            note = joplin_request("GET", f"notes/{note_id}", {"fields": "id,body"})
        except Exception as e:
            return jsonify({"ok": False, "error": f"Joplin fetch failed: {safe_err(e)}"}), 502
        body = note.get("body", "")
        cur, pairs, skipped = body, [], []
        for it in items:
            if owner_bulk.line_key(note_id, it["tid"]) in left_out:
                continue
            try:
                idx = te.locate_line(cur, it["tid"], it["text"])
                old = cur.splitlines()[idx]
                cur, _ = te.edit_body(cur, it["tid"], it["text"], "owner", owner=plan["owner"])
                new = cur.splitlines()[idx]
                if new != old:
                    pairs.append((old, new))
            except te.TaskLineError as e:
                skipped.append({"text": it["text"] or it["tid"], "reason": f"Changed in Joplin ({e})"})
        if cur != body:
            try:
                joplin_request("PUT", f"notes/{note_id}", json_body={"body": cur})
            except Exception as e:
                return jsonify({"ok": False, "error": f"Joplin update failed: {safe_err(e)}"}), 502
            snapshot_set_body(note_id, cur)
            nudge_task_sync()
            _log_owner_changes(data["plan_id"], note_id, pairs)
        plan["applied"].add(note_id)
    return jsonify({"ok": True, "changed": len(pairs), "skipped": skipped})


# ── Merge names: same plan/apply flow, plus undo from the log ─────────────────

def _scope_notes(snap):
    """Notes a merge may touch: the ones the task list shows (same exclusions, same GUI visibility).
    [(note, root_notebook_id, root_notebook_name)]."""
    folders = snap["folders"] or []
    chains = folder_chains(folders)
    settings = load_settings()
    get_notebooks(settings, folders)  # adds settings for notebooks seen for the first time
    enabled_ids = nv.enabled_folder_ids(settings, chains)
    out = []
    for note in snap["notes"] or []:
        if note.get("title") in GENERATED_NOTE_TITLES:
            continue
        chain = chains.get(note.get("parent_id") or "", [])
        if chain and chain[0]["title"] in EXCLUDED_NOTEBOOKS:
            continue
        if chain and not nv.is_visible({"path_ids": [f["id"] for f in chain]}, enabled_ids):
            continue  # switched off in Settings > Dashboard: notebooks and colors (notes with no notebook stay in scope, as before)
        out.append((note, chain[0]["id"] if chain else "", chain[0]["title"] if chain else "Other"))
    return out


_DONE_LINE_RE = re.compile(r"^\s*[-*+] \[[xX]\]")


@app.route("/api/owners/merge/plan", methods=["POST"])
@require_write_auth
def api_owners_merge_plan():
    data = request.get_json(force=True, silent=True) or {}
    try:
        froms, to = owner_merge.clean_names(data.get("from"), data.get("to"))
    except ValueError as e:
        return jsonify({"ok": False, "error": str(e)}), 400
    scope = data.get("notebooks")
    if scope is not None and (not isinstance(scope, list) or not scope or not all(isinstance(x, str) for x in scope)):
        return jsonify({"ok": False, "error": "Pick at least one notebook, or merge in all notebooks"}), 400
    try:
        snap = joplin_snapshot(force=True)  # the preview must show what the notes say now
        notes = _scope_notes(snap)
    except Exception as e:
        return jsonify({"ok": False, "error": f"Joplin fetch failed: {safe_err(e)}"}), 502
    aliases = owner_aliases(load_settings())
    per_note, examples, prefix = {}, [], 0
    for n, root_id, root_name in notes:
        if scope is not None and root_id not in scope:
            continue
        body = n.get("body") or ""
        hits = owner_merge.matching_lines(body, froms, to, aliases)
        prefix += owner_merge.prefix_only_count(body, froms)
        if not hits:
            continue
        done = sum(1 for _, old, _ in hits if _DONE_LINE_RE.match(old))
        per_note[n["id"]] = {"note_id": n["id"], "title": n.get("title") or n["id"], "count": len(hits),
                             "open": len(hits) - done, "done": done,
                             "notebook_id": root_id, "notebook_name": root_name,
                             "lines": [old for _, old, _ in hits]}
        for _, old, new in hits:
            if len(examples) < 3:
                examples.append({"note": n.get("title") or n["id"], "old": old, "new": new})
    if not per_note:
        return jsonify({"ok": False, "error": "No task has any of those names in its Owner field"}), 400
    pid = owner_bulk.PLANS.put({"kind": "merge", "froms": froms, "to": to,
                                "per_note": {k: v["lines"] for k, v in per_note.items()}})
    rows = sorted(({k: v for k, v in x.items() if k != "lines"} for x in per_note.values()),
                  key=lambda x: (x["notebook_name"].lower(), x["title"].lower()))
    return jsonify({"ok": True, "plan_id": pid, "from": froms, "owner": to,
                    "lines": sum(v["count"] for v in per_note.values()),
                    "open": sum(v["open"] for v in per_note.values()),
                    "done": sum(v["done"] for v in per_note.values()),
                    "prefix_only": prefix, "notes": rows, "examples": examples, "skipped": []})


def _apply_merge_note(plan_id, plan, note_id):
    """Apply a merge plan to one note. Only the lines the plan showed are touched."""
    planned = plan["per_note"].get(note_id)
    if not planned:
        return jsonify({"ok": False, "error": "That note is not part of the plan"}), 404
    with _write_lock:
        if note_id in plan["applied"]:
            return jsonify({"ok": True, "changed": 0, "skipped": [], "already": True})
        try:
            note = joplin_request("GET", f"notes/{note_id}", {"fields": "id,title,body"})
        except Exception as e:
            return jsonify({"ok": False, "error": f"Joplin fetch failed: {safe_err(e)}"}), 502
        body = note.get("body", "")
        new_body, pairs, skipped = owner_merge.apply_to_body(
            body, planned, plan["froms"], plan["to"], owner_aliases(load_settings()))
        if new_body != body:
            try:
                joplin_request("PUT", f"notes/{note_id}", json_body={"body": new_body})
            except Exception as e:
                return jsonify({"ok": False, "error": f"Joplin update failed: {safe_err(e)}"}), 502
            snapshot_set_body(note_id, new_body)
            nudge_task_sync()
            _log_owner_changes(plan_id, note_id, pairs, force_kind="merge",
                               extra={"label": " & ".join(plan["froms"]) + " -> " + plan["to"]})
        plan["applied"].add(note_id)
    return jsonify({"ok": True, "changed": len(pairs),
                    "skipped": [{"text": x, "reason": "Changed in Joplin since the preview"} for x in skipped]})


def _last_merge(rows, merge_id=None):
    """The newest merge (or the one named) with the lines not yet undone: {merge_id, ts, label, records}."""
    merges = [r for r in rows if r.get("kind") == "merge"]
    if merge_id:
        merges = [r for r in merges if r.get("merge_id") == merge_id]
    if not merges:
        return None
    mid = merges[-1]["merge_id"]
    handled = {r.get("note_id") for r in rows if r.get("kind") == "undo" and r.get("undoes") == mid}
    recs = [r for r in merges if r["merge_id"] == mid and r.get("note_id") not in handled]
    if not recs:
        return None
    return {"merge_id": mid, "ts": recs[0].get("ts"), "label": recs[0].get("label", ""), "records": recs}


@app.route("/api/owners/last-merge", methods=["GET"])
def api_owners_last_merge():
    last = _last_merge(owner_bulk.read_log(OWNER_LOG))
    if not last:
        return jsonify({"merge": None})
    titles = {}
    try:
        titles = {n["id"]: n.get("title") for n in (joplin_snapshot()["notes"] or [])}
    except Exception:
        pass
    per = {}
    for r in last["records"]:
        e = per.setdefault(r["note_id"], {"note_id": r["note_id"], "title": titles.get(r["note_id"]) or r["note_id"], "count": 0})
        e["count"] += 1
    return jsonify({"merge": {"merge_id": last["merge_id"], "ts": last["ts"], "label": last["label"],
                              "lines": len(last["records"]), "notes": list(per.values())}})


@app.route("/api/owners/undo", methods=["POST"])
@require_write_auth
def api_owners_undo():
    data = request.get_json(force=True, silent=True) or {}
    note_id = str(data.get("note_id") or "")
    with _write_lock:
        rows = owner_bulk.read_log(OWNER_LOG)
        last = _last_merge(rows, str(data.get("merge_id") or "") or None)
        if not last:
            return jsonify({"ok": False, "error": "Nothing to undo"}), 404
        recs = [r for r in last["records"] if r.get("note_id") == note_id]
        if not recs:
            return jsonify({"ok": False, "error": "That note is not part of the merge, or is already undone"}), 404
        try:
            note = joplin_request("GET", f"notes/{note_id}", {"fields": "id,body"})
        except Exception as e:
            return jsonify({"ok": False, "error": f"Joplin fetch failed: {safe_err(e)}"}), 502
        body = note.get("body", "")
        new_body, done, skipped = owner_merge.undo_body(body, recs)
        if new_body != body:
            try:
                joplin_request("PUT", f"notes/{note_id}", json_body={"body": new_body})
            except Exception as e:
                return jsonify({"ok": False, "error": f"Joplin update failed: {safe_err(e)}"}), 502
            snapshot_set_body(note_id, new_body)
            nudge_task_sync()
        uid = f"undo-{secrets.token_hex(4)}"
        skipped_set = set(skipped)
        restored = [r for r in reversed(recs) if r["new_line"] not in skipped_set] if skipped else list(reversed(recs))
        rows_out = [{"merge_id": uid, "undoes": last["merge_id"], "kind": "undo", "ts": owner_bulk.now_iso(),
                     "note_id": note_id, "old_line": r["new_line"], "new_line": r["old_line"]} for r in restored]
        if not rows_out:
            rows_out = [{"merge_id": uid, "undoes": last["merge_id"], "kind": "undo", "ts": owner_bulk.now_iso(),
                         "note_id": note_id, "old_line": None, "new_line": None}]
        try:
            owner_bulk.append_log(OWNER_LOG, rows_out)
        except OSError as e:
            app.logger.error("could not write %s: %s", OWNER_LOG, e)
    return jsonify({"ok": True, "restored": done,
                    "skipped": [{"text": x, "reason": "Changed in Joplin since the merge"} for x in skipped]})


if __name__ == "__main__":
    print(f"Dashboard → http://{BIND_HOST}:{PORT}  (Joplin: {JOPLIN_BASE}, TZ: {TZ_NAME})")
    app.run(host=BIND_HOST, port=PORT, debug=False)
