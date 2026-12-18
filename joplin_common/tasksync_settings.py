"""Task Sync timing settings and the trigger files. Pure rules plus small file helpers.
Shared by Task Sync (reads them every loop) and the dashboard (Settings > Task lists).

Settings file (server: /shared/tasksync-settings.json):

    {"interval_minutes": 5, "nudge_enabled": true, "min_gap_seconds": 30, "quiet_minutes": 10}

- interval_minutes: a pass at least this often (1 to 60, default 5).
- nudge_enabled: act on the trigger file (default true).
- min_gap_seconds: least pause between a pass and a nudged pass (10 to 600, default 30).
- quiet_minutes: Task Sync never writes a source note edited less than this long ago (0 to 120,
  default 10; 0 turns the check off). Its writes wait for a later pass. Stops conflict copies
  when the laptop edits a note again before it pulls Task Sync's write (T40).

A missing file, a missing key or an invalid value falls back to the default for that key.
`problems` says what was replaced, so the caller can log it. Nothing here raises on bad input.

Trigger file (server: /shared/tasksync-now): its existence is the request, its content is ignored.
Task Sync deletes it when it takes it. Writers use write_trigger().
"""

import json
import os
import tempfile
from pathlib import Path
from typing import Optional

DEFAULTS = {"interval_minutes": 5, "nudge_enabled": True, "min_gap_seconds": 30, "quiet_minutes": 10}
BOUNDS = {"interval_minutes": (1, 60), "min_gap_seconds": (10, 600), "quiet_minutes": (0, 120)}
MAX_FILE_BYTES = 16 * 1024
LAST_REASONS = ("timer", "nudge", "manual")


def _is_int(v) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def parse_settings(raw) -> tuple:
    """(settings, problems) from decoded JSON. raw None means no file (no problem).
    Every key of DEFAULTS is in settings; each bad key adds one line to problems."""
    out, problems = dict(DEFAULTS), []
    if raw is None:
        return out, problems
    if not isinstance(raw, dict):
        return out, ["settings file is not a JSON object; using defaults"]
    for key, default in DEFAULTS.items():
        if key not in raw:
            continue
        v = raw[key]
        if key in BOUNDS:
            lo, hi = BOUNDS[key]
            if not _is_int(v) or not lo <= v <= hi:
                problems.append(f"{key} must be a whole number from {lo} to {hi}; using {default}")
                continue
        elif not isinstance(v, bool):
            problems.append(f"{key} must be true or false; using {default}")
            continue
        out[key] = v
    return out, problems


def load_settings(path) -> tuple:
    """(settings, problems) from the file. Missing file: defaults, no problem."""
    try:
        p = Path(path)
        if p.stat().st_size > MAX_FILE_BYTES:
            return dict(DEFAULTS), ["settings file is too large; using defaults"]
        raw = json.loads(p.read_text())
    except FileNotFoundError:
        return dict(DEFAULTS), []
    except (OSError, ValueError) as e:
        return dict(DEFAULTS), [f"settings file cannot be read ({e.__class__.__name__}); using defaults"]
    return parse_settings(raw)


def validate_settings(raw) -> dict:
    """Strict version for a save: the clean settings, or ValueError saying what is wrong.
    Unknown keys are dropped; missing keys take the default."""
    if not isinstance(raw, dict):
        raise ValueError("Invalid JSON")
    out, problems = parse_settings({k: v for k, v in raw.items() if k in DEFAULTS})
    if problems:
        raise ValueError(problems[0].split(";")[0])
    return out


def save_settings(path, settings: dict, mode: int = 0o640) -> dict:
    """Validate, then write atomically (temp file, rename). Both containers run as uid 10001."""
    clean = validate_settings(settings)
    p = Path(path)
    fd, tmp = tempfile.mkstemp(prefix=f".{p.name}.", suffix=".tmp", dir=p.parent)
    try:
        with os.fdopen(fd, "w") as f:
            f.write(json.dumps(clean, indent=2, sort_keys=True) + "\n")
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
    return clean


def write_trigger(path, text: str = "", keep_existing: bool = False) -> bool:
    """Ask for something by creating the trigger file. True when it is there afterwards.
    keep_existing: leave a file that is already there as it is (a request is already waiting).
    Never raises: a missing or read-only shared folder must not fail the write that called it."""
    try:
        p = Path(path)
        if not p.parent.is_dir():
            return False
        if keep_existing and p.exists():
            return True
        p.write_text(text)
        return True
    except OSError:
        return False


def take_trigger_text(path) -> Optional[str]:
    """None if there was no trigger file; else its first line (stripped, at most 16 characters)
    after deleting it. A file that cannot be removed reads as no request (it would fire on every check)."""
    p = Path(path)
    try:
        with p.open() as f:
            text = f.readline(64).strip()[:16]
    except FileNotFoundError:
        return None
    except OSError:
        text = ""
    try:
        p.unlink()
    except FileNotFoundError:
        pass
    except OSError:
        return None
    return text


def take_trigger(path) -> bool:
    """True if the trigger file existed and is now gone."""
    return take_trigger_text(path) is not None


def clean_last(raw) -> Optional[dict]:
    """Task Sync's last-tasksync.json made safe to show: finished_at (ISO text), reason,
    ok, notes_written, error. None when it is not usable."""
    from datetime import datetime
    if not isinstance(raw, dict):
        return None
    fin = raw.get("finished_at")
    try:
        fin = datetime.fromisoformat(fin).isoformat() if isinstance(fin, str) else None
    except ValueError:
        fin = None
    if not fin:
        return None
    n = raw.get("notes_written")
    err = raw.get("error")
    return {"finished_at": fin,
            "reason": raw.get("reason") if raw.get("reason") in LAST_REASONS else "timer",
            "ok": raw.get("ok") is True,
            "notes_written": n if _is_int(n) and n >= 0 else 0,
            "error": err[:300] if isinstance(err, str) and err else None}
