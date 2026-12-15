"""meeting_core.recorder: moved verbatim from meeting_gui.py (Phase 1.1). No GTK, no GLib."""

import datetime
import json
import os
import queue
import signal
import subprocess
import threading
import logging
from pathlib import Path
from meeting_core.notify import notify

log = logging.getLogger("meeting_recorder")


# Pending recordings store
PENDING_DIR = Path.home() / ".local" / "share" / "meeting-recorder" / "pending"

def pending_dir() -> Path:
    PENDING_DIR.mkdir(parents=True, exist_ok=True)
    return PENDING_DIR

_SIDECAR_CORE_KEYS = ("timestamp", "audio_path", "transcript_path", "status")


def write_sidecar(wav_path: Path, status: str, transcript_path: str = "", **extra) -> Path:
    """
    Write or overwrite a JSON sidecar for wav_path.
    status: "recording" | "transcribing" | "summarizing" | "failed"
    Other keys already in the sidecar (v, meeting_start, attendees) are kept, and extra adds or
    changes keys, so saving a failed job does not lose what the user typed.
    Returns the sidecar path.
    """
    sidecar = wav_path.with_suffix(".json")
    kept = {}
    try:
        old = json.loads(sidecar.read_text())
        if isinstance(old, dict):
            kept = {k: v for k, v in old.items() if k not in _SIDECAR_CORE_KEYS}
    except (OSError, ValueError):
        pass
    sidecar.write_text(json.dumps({
        "timestamp":       datetime.datetime.now().isoformat(),
        "audio_path":      str(wav_path),
        "transcript_path": transcript_path,
        "status":          status,
        **kept,
        **extra,
    }, indent=2))
    return sidecar


def read_sidecar(audio_path: str) -> dict:
    """The sidecar of an audio file as a dict, {} when there is none or it is unreadable."""
    try:
        data = json.loads(Path(audio_path).with_suffix(".json").read_text())
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def update_sidecar(audio_path: str, **fields):
    """Set keys in an audio file's sidecar, creating it when missing. Never raises."""
    try:
        sidecar = Path(audio_path).with_suffix(".json")
        data = read_sidecar(audio_path) or {"timestamp": datetime.datetime.now().isoformat(),
                                            "audio_path": audio_path}
        data.update(fields)
        sidecar.write_text(json.dumps(data, indent=2))
    except Exception as e:
        log.warning("Could not update sidecar: %s", e)

def pid_file_for(wav_path: Path) -> Path:
    """Return the PID file path for a given WAV."""
    return wav_path.with_suffix(".ffmpeg.pid")

def write_pid_file(wav_path: Path, pid: int):
    """Write ffmpeg PID alongside the WAV so a crash recovery can kill it."""
    pid_file_for(wav_path).write_text(str(pid))

def kill_orphan_ffmpeg(wav_path: Path):
    """
    If a PID file exists for wav_path, check if that process is still running
    and if so kill it. Cleans up the PID file regardless.
    """
    pid_file = pid_file_for(wav_path)
    if not pid_file.exists():
        return
    try:
        pid = int(pid_file.read_text().strip())
        # Check if process is still alive before killing.
        os.kill(pid, 0)          # raises OSError if not running
        os.kill(pid, signal.SIGINT)
        log.info("Killed orphan ffmpeg PID %d for %s", pid, wav_path.name)
    except (OSError, ProcessLookupError):
        pass   # process already dead
    except Exception as e:
        log.warning("Could not kill orphan ffmpeg: %s", e)
    finally:
        pid_file.unlink(missing_ok=True)

def kill_all_orphan_ffmpeg():
    """
    Scan the pending directory for any leftover PID files and kill them.
    Called at startup before the main window opens.
    """
    pd = pending_dir()
    for pid_file in pd.glob("*.ffmpeg.pid"):
        wav_path = pid_file.with_suffix("").with_suffix(".wav")
        kill_orphan_ffmpeg(wav_path)

def save_pending(audio_path: str, transcript: str = "") -> Path:
    """
    Move audio to pending dir and write a JSON sidecar with status=failed.
    Used when an error occurs mid-pipeline for an audio file not already
    in the pending directory.
    Returns the sidecar path.
    """
    pd       = pending_dir()
    src      = Path(audio_path)
    wav_dest = src if src.parent == pd else None

    # Only move if the file isn't already in the pending dir.
    if wav_dest is None:
        timestamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
        wav_dest  = pd / f"recording_{timestamp}.wav"
        src.rename(wav_dest)

    transcript_path = ""
    if transcript:
        t_dest = wav_dest.with_suffix(".txt")
        t_dest.write_text(transcript, encoding="utf-8")
        transcript_path = str(t_dest)

    return write_sidecar(wav_dest, "failed", transcript_path)

def list_pending() -> list[dict]:
    """
    Return list of pending recording metadata dicts, sorted oldest first.

    Handles three cases:
    1. Normal: .wav + .json sidecar exist.
    2. Transcript-only: .txt exists but no .wav (API failed after transcription).
       A synthetic sidecar is created on the fly so the item appears in the picker.
    3. Orphaned sidecar: .json exists but .wav is gone — cleaned up silently.

    Each dict has: timestamp, audio_path, transcript_path, status, sidecar_path.
    """
    pd      = pending_dir()
    records = []

    # ── Normal path: sidecar-driven records ──────────────────────────────────
    for sidecar in sorted(pd.glob("*.json")):
        try:
            data = json.loads(sidecar.read_text())
            data["sidecar_path"] = str(sidecar)
            if Path(data["audio_path"]).exists():
                records.append(data)
            else:
                # WAV is gone — check if a transcript txt survives.
                tp = data.get("transcript_path", "")
                if tp and Path(tp).exists():
                    # Promote to transcript-only record.
                    data["status"]       = "summarizing"
                    data["audio_path"]   = tp   # point at txt so discard works
                    records.append(data)
                else:
                    sidecar.unlink(missing_ok=True)
                    if tp:
                        Path(tp).unlink(missing_ok=True)
        except Exception:
            pass

    # ── Orphan path: .txt files with no matching .json sidecar ───────────────
    # This happens when the API fails after transcription and the error handler
    # saved only the transcript, not a sidecar (e.g. the recording_YYYYMMDD.txt
    # pattern used by the recovery script).
    sidecar_txts = {
        json.loads(Path(s).read_text()).get("transcript_path", "")
        for s in pd.glob("*.json")
        if (pd / s).exists()
    }
    for txt_file in sorted(pd.glob("*.txt")):
        if str(txt_file) in sidecar_txts:
            continue   # already covered by a sidecar
        # Also skip .transcript.txt files (mid-process cache, not standalone)
        if txt_file.name.endswith(".transcript.txt"):
            continue
        try:
            # Build a synthetic sidecar dict and write it to disk so subsequent
            # launches don't re-detect this as an orphan.
            ts       = datetime.datetime.fromtimestamp(txt_file.stat().st_mtime)
            ts_iso   = ts.isoformat()
            sidecar  = txt_file.with_suffix(".json")
            data     = {
                "timestamp":       ts_iso,
                "audio_path":      str(txt_file),   # no WAV; point at txt
                "transcript_path": str(txt_file),
                "status":          "summarizing",
                "sidecar_path":    str(sidecar),
            }
            sidecar.write_text(json.dumps(data, indent=2))
            records.append(data)
            log.info("Created synthetic sidecar for orphan transcript: %s", txt_file.name)
        except Exception as e:
            log.warning("Could not process orphan transcript %s: %s", txt_file.name, e)

    return records

def discard_pending(record: dict):
    """Delete a pending recording's WAV and sidecar."""
    Path(record["audio_path"]).unlink(missing_ok=True)
    Path(record["sidecar_path"]).unlink(missing_ok=True)

def _update_sidecar_status(audio_path: str, status: str, transcript_path: str = ""):
    """Update the status field in an existing sidecar, preserving other fields."""
    try:
        sidecar = Path(audio_path).with_suffix(".json")
        if sidecar.exists():
            data = json.loads(sidecar.read_text())
        else:
            data = {"timestamp": datetime.datetime.now().isoformat(), "audio_path": audio_path}
        data["status"] = status
        if transcript_path:
            data["transcript_path"] = transcript_path
        sidecar.write_text(json.dumps(data, indent=2))
    except Exception as e:
        log.warning("Could not update sidecar status: %s", e)

# App state
class AppState:
    def __init__(self):
        self.recording   = False
        self.processing  = False
        self.ffmpeg_proc = None
        self.audio_path  = None
        self.lock        = threading.Lock()
        self.job_queue   = queue.Queue()   # queued (audio_path,) tuples

state = AppState()

# Audio recording
def get_default_sink_monitor() -> str:
    result = subprocess.run(["pactl", "get-default-sink"], capture_output=True, text=True, check=True)
    return result.stdout.strip() + ".monitor"

def start_recording() -> bool:
    """
    Begin recording directly into the pending directory.
    Writing to a persistent location from the very start means the WAV
    survives a system crash, power cut, or kernel panic — not just
    controlled failures in the processing pipeline.
    A sidecar with status="recording" is written immediately so a crash
    recovery scan on next launch can find the file.
    """
    try:
        monitor = get_default_sink_monitor()
    except subprocess.CalledProcessError:
        notify("Recording Error", "Could not determine audio sink via pactl.")
        return False

    pd        = pending_dir()
    started   = datetime.datetime.now().replace(microsecond=0)
    timestamp = started.strftime("%Y%m%d_%H%M%S")
    wav_path  = pd / f"recording_{timestamp}.wav"

    # Write sidecar immediately — if we crash during recording this file
    # is how the recovery scan knows the WAV exists and is incomplete.
    write_sidecar(wav_path, "recording", v=2, meeting_start=started.isoformat())

    cmd = [
        "ffmpeg", "-y",
        "-f", "pulse", "-i", "default",
        "-f", "pulse", "-i", monitor,
        "-filter_complex", "[0][1]amerge=inputs=2,pan=stereo|c0<c0+c2|c1<c1+c3",
        "-ac", "2", "-ar", "16000",
        str(wav_path),
    ]
    proc = subprocess.Popen(cmd, stderr=subprocess.DEVNULL)

    # Write PID file immediately so a crash recovery can kill this ffmpeg.
    write_pid_file(wav_path, proc.pid)
    log.info("Recording started: %s (ffmpeg PID %d)", wav_path.name, proc.pid)

    with state.lock:
        state.recording   = True
        state.ffmpeg_proc = proc
        state.audio_path  = str(wav_path)
    return True

def stop_recording() -> str | None:
    with state.lock:
        if not state.recording:
            return None
        proc       = state.ffmpeg_proc
        audio_path = state.audio_path
        state.recording   = False
        state.ffmpeg_proc = None
        state.audio_path  = None

    proc.send_signal(signal.SIGINT)
    proc.wait()

    # Clean up PID file on normal stop.
    pid_file_for(Path(audio_path)).unlink(missing_ok=True)
    return audio_path

# Audio duration
def get_audio_duration(audio_path: str) -> float | None:
    try:
        result = subprocess.run(
            ["ffprobe", "-v", "quiet", "-print_format", "json", "-show_format", audio_path],
            capture_output=True, text=True, check=True,
        )
        return float(json.loads(result.stdout)["format"]["duration"])
    except Exception:
        return None
