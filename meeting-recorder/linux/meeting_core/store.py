"""meeting_core.store: moved verbatim from meeting_gui.py (Phase 1.1). No GTK, no GLib."""

import datetime
import json
import logging
import os
import re
import shutil
from pathlib import Path

log = logging.getLogger("meeting_recorder")


# Settings (theme, etc.)
SETTINGS_FILE = Path.home() / ".local" / "share" / "meeting-recorder" / "settings.json"

DEFAULT_MODEL = "claude-sonnet-4-6"
# reprocess --retitle: notes under these top-level notebooks are never retitled, and these notebook
# names are containers that must not become a title's "who". Both are editable in settings.json.
DEFAULT_RETITLE_EXCLUDE = ["Beekeeping", "Personal"]
DEFAULT_RETITLE_GENERIC = ["00 - fractional MedTech", "01 Active Engagements", "Random Engagements", "Inbox"]
DEFAULT_SETTINGS = {"theme": "dark", "model": DEFAULT_MODEL}

def load_settings() -> dict:
    """Load app settings, filling in defaults for any missing keys."""
    SETTINGS_FILE.parent.mkdir(parents=True, exist_ok=True)
    if not SETTINGS_FILE.exists():
        _write_settings(DEFAULT_SETTINGS)
        return dict(DEFAULT_SETTINGS)
    try:
        saved = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
    except Exception:
        saved = {}
    merged = dict(DEFAULT_SETTINGS)
    merged.update(saved)
    return merged

def save_settings(settings: dict):
    _write_settings(settings)


def update_settings(**changes) -> dict:
    """Change some settings and keep the rest (the file may hold keys this caller does not know)."""
    settings = load_settings()
    settings.update(changes)
    _write_settings(settings)
    return settings


def _read_list_setting(key: str, default: list[str]) -> list[str]:
    """A list of non-empty strings from settings.json, read-only. The default when missing or not a list."""
    try:
        value = json.loads(SETTINGS_FILE.read_text(encoding="utf-8")).get(key)
    except Exception:
        return list(default)
    if not isinstance(value, list):
        return list(default)
    return [v.strip() for v in value if isinstance(v, str) and v.strip()]


def get_retitle_excludes() -> list[str]:
    """Top-level notebook titles that reprocess --retitle must leave alone (an empty list means none)."""
    return _read_list_setting("retitle_exclude_notebooks", DEFAULT_RETITLE_EXCLUDE)


def get_retitle_generics() -> list[str]:
    """Container notebook names that never count as a title's "who"."""
    return _read_list_setting("retitle_generic_notebooks", DEFAULT_RETITLE_GENERIC)


def get_model() -> str:
    """
    The Anthropic model id for summaries: settings.json key "model", else DEFAULT_MODEL.
    Read-only (never creates the settings file). A blank or odd value falls back to the default.
    """
    try:
        value = json.loads(SETTINGS_FILE.read_text(encoding="utf-8")).get("model")
    except Exception:
        return DEFAULT_MODEL
    if isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,99}", value.strip()):
        return value.strip()
    return DEFAULT_MODEL

def _write_settings(settings: dict):
    SETTINGS_FILE.parent.mkdir(parents=True, exist_ok=True)
    SETTINGS_FILE.write_text(json.dumps(settings, indent=2), encoding="utf-8")

HISTORY_FILE        = Path.home() / ".local" / "share" / "meeting-recorder" / "transcript_history.jsonl"

HISTORY_MAX_ENTRIES = 50

def _history_backup() -> Path:
    """The one backup of the history file, made just before any rewrite (only the last is kept)."""
    return HISTORY_FILE.with_name(HISTORY_FILE.name + ".bak")


def _read_history() -> tuple[list[dict], int]:
    """
    (valid entries, number of lines skipped). A line that is not valid UTF-8, not JSON or not an
    object is skipped, so one bad line never hides the others. The warning names the line number
    only: the line may hold transcript text. Raises OSError when the file cannot be read.
    """
    entries, skipped = [], 0
    for n, raw in enumerate(HISTORY_FILE.read_bytes().split(b"\n"), 1):
        if not raw.strip():
            continue
        try:
            entry = json.loads(raw.decode("utf-8"))
            if not isinstance(entry, dict):
                raise ValueError("not an object")
        except ValueError:   # includes UnicodeDecodeError and JSONDecodeError
            skipped += 1
            log.warning("Transcript history line %d is not valid and was skipped.", n)
            continue
        entries.append(entry)
    return entries, skipped


def load_history() -> list[dict]:
    """Load transcript history entries, oldest first. Bad lines are skipped; [] if missing or unreadable."""
    if not HISTORY_FILE.exists():
        return []
    try:
        return _read_history()[0]
    except OSError as e:
        log.warning("Could not read history file: %s", e)
        return []


def append_history_entry(audio_name: str, transcript: str, meeting_start: str | None = None,
                         attendees: str = ""):
    """
    Add a transcript to the history, keeping the newest HISTORY_MAX_ENTRIES.
    Normally this only appends a line. The file is rewritten only to trim it or to drop a bad
    line, and then the current file is first copied to transcript_history.jsonl.bak and the new
    file is swapped in atomically. If the file cannot be read, nothing is written and OSError is raised.
    """
    HISTORY_FILE.parent.mkdir(parents=True, exist_ok=True)
    entry = {
        "timestamp":  datetime.datetime.now().isoformat(timespec="seconds"),
        "audio_name": audio_name,
        "transcript": transcript,
    }
    if meeting_start:    # schema v2; older entries have neither key
        entry.update(v=2, meeting_start=meeting_start, attendees=attendees or "")
    line = json.dumps(entry) + "\n"
    if not HISTORY_FILE.exists():
        HISTORY_FILE.write_text(line, encoding="utf-8")
        return

    entries, skipped = _read_history()
    if skipped == 0 and len(entries) + 1 <= HISTORY_MAX_ENTRIES:
        with HISTORY_FILE.open("ab") as f:
            if f.tell() > 0:
                with HISTORY_FILE.open("rb") as r:
                    r.seek(-1, os.SEEK_END)
                    if r.read(1) != b"\n":       # an earlier write stopped mid-line: do not join onto it
                        f.write(b"\n")
            f.write(line.encode("utf-8"))
        return

    kept = (entries + [entry])[-HISTORY_MAX_ENTRIES:]
    shutil.copy2(HISTORY_FILE, _history_backup())
    tmp = HISTORY_FILE.with_name(HISTORY_FILE.name + ".tmp")
    with tmp.open("w", encoding="utf-8") as f:
        for e in kept:
            f.write(json.dumps(e) + "\n")
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, HISTORY_FILE)


def clear_history():
    """Delete all stored transcripts, including the backup (a backup would defeat clearing)."""
    HISTORY_FILE.write_text("", encoding="utf-8")
    _history_backup().unlink(missing_ok=True)


def _format_history_label(entry: dict) -> str:
    """Format a history entry as a dropdown label, e.g. '2026-08-13 14:32:05 — meeting_042.wav'."""
    ts = entry.get("timestamp", "")
    try:
        dt = datetime.datetime.fromisoformat(ts)
        ts_display = dt.strftime("%Y-%m-%d %H:%M:%S")
    except Exception:
        ts_display = ts
    return f"{ts_display} — {entry.get('audio_name', '')}"
