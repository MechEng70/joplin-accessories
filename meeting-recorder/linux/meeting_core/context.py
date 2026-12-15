"""
meeting_core.context: when a meeting happened (Phase 1.3). No GTK, no GLib.

The meeting date is what the notes and the title must use, not the day the summary is run. Times are
naive local times, written as ISO strings like 2026-12-01T09:00:00.
"""

import datetime
import json
import logging
import re
import subprocess
from pathlib import Path

log = logging.getLogger("meeting_recorder")

_NAME_STAMP_RE = re.compile(r"recording_(\d{8})_(\d{6})")
DIALOG_FORMATS = ("%Y-%m-%d %H:%M", "%Y-%m-%d")


def parse_iso(value) -> datetime.datetime | None:
    """A naive local datetime from an ISO string, or None when it is missing or not one."""
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        dt = datetime.datetime.fromisoformat(value.strip())
    except ValueError:
        return None
    return dt.astimezone().replace(tzinfo=None) if dt.tzinfo else dt


def start_from_audio_name(name: str) -> datetime.datetime | None:
    """The start time in a recording's own file name: recording_YYYYMMDD_HHMMSS(.wav)."""
    m = _NAME_STAMP_RE.search(name or "")
    if not m:
        return None
    try:
        return datetime.datetime.strptime(m.group(1) + m.group(2), "%Y%m%d%H%M%S")
    except ValueError:
        return None


def probe_creation_time(path: str) -> datetime.datetime | None:
    """The file's own creation_time tag (ffprobe), as local time, or None."""
    try:
        out = subprocess.run(
            ["ffprobe", "-v", "quiet", "-print_format", "json", "-show_entries", "format_tags=creation_time", path],
            capture_output=True, text=True, check=True, timeout=15,
        ).stdout
        tags = json.loads(out).get("format", {}).get("tags", {})
        value = tags.get("creation_time") or tags.get("CREATION_TIME")
    except Exception:
        return None
    if not isinstance(value, str):
        return None
    return parse_iso(value.replace("Z", "+00:00"))


def file_meeting_start(path: str) -> datetime.datetime:
    """For an imported file: its creation_time tag, else its modified time. Never the time of the copy."""
    dt = probe_creation_time(path)
    if dt is None:
        dt = datetime.datetime.fromtimestamp(Path(path).stat().st_mtime)
    return dt.replace(microsecond=0)


def resolve_meeting_start(explicit=None, sidecar: dict | None = None, audio_name: str = "",
                          now: datetime.datetime | None = None) -> datetime.datetime:
    """
    A job's meeting start. In order: the value passed in, the sidecar's meeting_start, the
    recording's file name, the sidecar's own timestamp, then now.
    """
    sidecar = sidecar or {}
    for candidate in (parse_iso(explicit), parse_iso(sidecar.get("meeting_start")),
                      start_from_audio_name(audio_name), parse_iso(sidecar.get("timestamp"))):
        if candidate is not None:
            return candidate.replace(microsecond=0)
    return (now or datetime.datetime.now()).replace(microsecond=0)


def history_meeting_start(entry: dict, now: datetime.datetime | None = None) -> datetime.datetime:
    """A history entry's meeting start: its meeting_start, else the file name, else its timestamp."""
    return resolve_meeting_start(entry.get("meeting_start"), {"timestamp": entry.get("timestamp")},
                                 entry.get("audio_name", ""), now)


def date_str(dt: datetime.datetime) -> str:
    return dt.strftime("%Y-%m-%d")


def iso(dt: datetime.datetime) -> str:
    return dt.replace(microsecond=0).isoformat()


def fallback_title(dt: datetime.datetime) -> str:
    """The title used when the model gave none: Meeting Notes - YYYY-MM-DD HH:MM (the meeting's time)."""
    return f"Meeting Notes - {dt.strftime('%Y-%m-%d %H:%M')}"


def parse_user_datetime(text: str) -> datetime.datetime:
    """A date typed in the import dialog: 'YYYY-MM-DD HH:MM' or 'YYYY-MM-DD' (then 09:00). Raises ValueError."""
    text = (text or "").strip()
    for fmt in DIALOG_FORMATS:
        try:
            dt = datetime.datetime.strptime(text, fmt)
        except ValueError:
            continue
        return dt if fmt == DIALOG_FORMATS[0] else dt.replace(hour=9)
    raise ValueError("Use YYYY-MM-DD HH:MM")
