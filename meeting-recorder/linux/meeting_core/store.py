"""meeting_core.store: moved verbatim from meeting_gui.py (Phase 1.1). No GTK, no GLib."""

import datetime
import json
import logging
import re
from pathlib import Path

log = logging.getLogger("meeting_recorder")


# Settings (theme, etc.)
SETTINGS_FILE = Path.home() / ".local" / "share" / "meeting-recorder" / "settings.json"

DEFAULT_MODEL = "claude-sonnet-4-6"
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

def load_history() -> list[dict]:
    """Load transcript history entries, oldest first. Returns [] if missing/corrupt."""
    if not HISTORY_FILE.exists():
        return []
    try:
        lines = HISTORY_FILE.read_text(encoding="utf-8").splitlines()
        return [json.loads(line) for line in lines if line.strip()]
    except Exception as e:
        log.warning("Could not read history file: %s", e)
        return []

def append_history_entry(audio_name: str, transcript: str):
    """Append a transcript to history, trimming to HISTORY_MAX_ENTRIES (oldest dropped)."""
    HISTORY_FILE.parent.mkdir(parents=True, exist_ok=True)
    entry = {
        "timestamp":  datetime.datetime.now().isoformat(timespec="seconds"),
        "audio_name": audio_name,
        "transcript": transcript,
    }
    entries = load_history()
    entries.append(entry)
    entries = entries[-HISTORY_MAX_ENTRIES:]
    with HISTORY_FILE.open("w", encoding="utf-8") as f:
        for e in entries:
            f.write(json.dumps(e) + "\n")

def _format_history_label(entry: dict) -> str:
    """Format a history entry as a dropdown label, e.g. '2026-08-13 14:32:05 — meeting_042.wav'."""
    ts = entry.get("timestamp", "")
    try:
        dt = datetime.datetime.fromisoformat(ts)
        ts_display = dt.strftime("%Y-%m-%d %H:%M:%S")
    except Exception:
        ts_display = ts
    return f"{ts_display} — {entry.get('audio_name', '')}"
