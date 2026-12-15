"""
meeting_core.pipeline: the job orchestration that used to live inside the GTK window (Phase 1.2).

transcribe -> history -> summarize (with retries) -> hand the note to the front end.
The logic is moved from MeetingRecorderWindow._process, _resume_from_transcript and the worker loop
without changing what a user sees. Everything the front end must show or ask goes through a Reporter,
so this module has no GTK and no GLib and can be tested with a fake one.

Threading: these functions run on a worker thread. A Reporter's methods may be called from that thread,
so a GUI Reporter must hand work to its main loop itself. ask_* methods block until the user answers.
"""

import json
import logging
import time
import traceback
from pathlib import Path

from meeting_core.context import date_str, fallback_title, iso, resolve_meeting_start
from meeting_core.recorder import _update_sidecar_status, read_sidecar, save_pending, state, update_sidecar
from meeting_core.store import append_history_entry
from meeting_core.summarize import _format_transcript_note, summarize_note
from meeting_core.transcribe import is_cuda_oom, transcribe

log = logging.getLogger("meeting_recorder")

MAX_AUTO_RETRIES = 3

FUNDS_WORDS = ("credit balance", "too low", "billing", "payment", "402")
SERVER_ERROR_WORDS = (
    "500", "502", "503", "529",
    "internal server error", "overloaded",
    "service unavailable", "bad gateway",
)


class Reporter:
    """
    What the pipeline needs from a front end. The defaults do nothing, so a front end (or a test)
    overrides only what it cares about. ask_* return True to retry and False to stop.
    """

    log_file = ""   # shown in error texts ("Full details logged to: ...")

    def status(self, state: str, detail: str = "") -> None: ...
    def notify(self, title: str, body: str) -> None: ...
    def progress_start(self) -> None: ...                    # transcription began: show the bar, poll the GPU
    def progress(self, fraction: float, seg_end: float, duration: float) -> None: ...
    def progress_end(self) -> None: ...                      # transcription over or failed: hide it all
    def history_changed(self) -> None: ...                   # a transcript was added to the history
    def pending_changed(self) -> None: ...                   # the pending queue changed (Resume button)
    def note_ready(self, body: str, title: str | None) -> None: ...   # a finished note to file
    def ask_funds(self, audio_path: str) -> bool:
        return False
    def ask_server_retry(self, audio_path: str, transcript_path, error: str) -> bool:
        return False
    def error(self, title: str, message: str) -> None: ...
    def oom(self) -> None: ...                               # GPU out of memory, recording kept in pending


def unpack_job(job):
    """
    A queue job is (audio_path, profile, attendees, meeting_start); shorter tuples and a bare path
    are accepted. meeting_start is an ISO string or None (then the sidecar and file name decide).
    """
    if not isinstance(job, tuple):
        job = (job,)
    audio_path    = job[0]
    profile       = job[1] if len(job) > 1 else None
    attendees     = job[2] if len(job) > 2 else ""
    meeting_start = job[3] if len(job) > 3 else None
    return audio_path, profile, attendees, meeting_start


def run_job(job, reporter: Reporter) -> None:
    """One turn of the worker loop: process the job, then tell the front end if more are waiting."""
    audio_path, profile, attendees, meeting_start = unpack_job(job)
    try:
        process_job(audio_path, profile, attendees, reporter, meeting_start)
    except Exception as e:
        log.error("Worker loop unhandled exception: %s", e)
    finally:
        state.job_queue.task_done()
        remaining = state.job_queue.qsize()
        if remaining > 0:
            reporter.status("processing", f"Transcribing...  [{remaining} queued]")


def _take_transcript(transcript_cache) -> str:
    """Read and delete the cached transcript file, if there is one."""
    cached = ""
    if transcript_cache and Path(transcript_cache).exists():
        cached = Path(transcript_cache).read_text(encoding="utf-8")
        Path(transcript_cache).unlink(missing_ok=True)
    return cached


def _save_after_cancel(audio_path: str, transcript_cache, reporter: Reporter) -> None:
    """The user chose Save & Quit after a persistent API error: keep the transcript for Resume."""
    try:
        save_pending(audio_path, transcript=_take_transcript(transcript_cache))
        reporter.notify("Meeting Recorder", "Transcript saved. Use Resume when ready.")
        reporter.pending_changed()
    except Exception as ex:
        log.error("save_pending after API error: %s", ex)
        reporter.notify("Meeting Recorder", "Could not save pending. Check log.")


def _summarize_with_retries(transcript, profile, attendees, meeting_date, reporter, audio_path,
                            transcript_cache, *, retry_server_errors: bool):
    """
    Run summarize_note, handling insufficient funds (ask the user) and, for a fresh job, transient
    server errors (3 automatic retries, then ask). Returns (title, summary), or None when the user
    cancelled. Any other error is raised. Resume uses retry_server_errors=False, as before.
    """
    auto_retry_count = 0
    while True:
        try:
            return summarize_note(transcript, profile=profile, attendees=attendees, meeting_date=meeting_date)
        except Exception as e:
            err     = str(e).lower()
            err_str = str(e)

            if any(k in err for k in FUNDS_WORDS):
                if not reporter.ask_funds(audio_path):
                    reporter.notify("Meeting Recorder", "Summarization cancelled.")
                    reporter.status("idle")
                    return None
                reporter.status("processing", "Retrying...")
                auto_retry_count = 0
                continue

            if not retry_server_errors:
                raise

            is_server_error = any(k in err for k in SERVER_ERROR_WORDS)

            # Anthropic-side blips: retry with backoff before asking the user.
            if is_server_error and auto_retry_count < MAX_AUTO_RETRIES:
                auto_retry_count += 1
                wait = 10 * auto_retry_count   # 10s, 20s, 30s
                log.warning(
                    "Anthropic server error (attempt %d/%d), retrying in %ds: %s",
                    auto_retry_count, MAX_AUTO_RETRIES, wait, err_str
                )
                reporter.status(
                    "processing",
                    f"API error, retrying in {wait}s... ({auto_retry_count}/{MAX_AUTO_RETRIES})"
                )
                time.sleep(wait)
                continue

            if is_server_error:
                if not reporter.ask_server_retry(audio_path, transcript_cache, err_str):
                    _save_after_cancel(audio_path, transcript_cache, reporter)
                    reporter.status("idle")
                    return None
                auto_retry_count = 0
                reporter.status("processing", "Retrying...")
                continue

            raise


def process_job(audio_path: str, profile: dict | None, attendees: str, reporter: Reporter,
                meeting_start: str | None = None) -> None:
    """
    Transcribe an audio file in the pending folder, summarize it and hand the note over.
    The meeting date (not today's) goes into the prompt, the title fallback and the history entry.
    """
    transcript_cache = None   # defined here so the finally block can always reference it
    try:
        sidecar   = read_sidecar(audio_path)
        start     = resolve_meeting_start(meeting_start, sidecar, Path(audio_path).name)
        attendees = attendees or sidecar.get("attendees", "")

        queued = state.job_queue.qsize()
        label  = f"Transcribing...  [{queued} queued]" if queued > 0 else "Transcribing..."
        reporter.progress_start()
        reporter.status("processing", label)
        reporter.notify("Meeting Recorder", "Transcribing audio...")

        # Update sidecar: recording is now in transcription.
        _update_sidecar_status(audio_path, "transcribing")
        update_sidecar(audio_path, v=2, meeting_start=iso(start), attendees=attendees)

        transcript = transcribe(audio_path, progress_cb=reporter.progress)

        reporter.progress_end()

        if not transcript.strip():
            reporter.notify("Meeting Recorder", "Transcript was empty. Check audio routing.")
            reporter.status("idle")
            return

        # Persist the transcript right after Whisper completes. If summarization crashes the
        # process, the transcript is recoverable from the pending directory.
        transcript_cache = Path(audio_path).with_suffix(".transcript.txt")
        try:
            transcript_cache.write_text(transcript, encoding="utf-8")
            log.info("Transcript cached to %s", transcript_cache)
        except Exception as e:
            log.warning("Could not cache transcript: %s", e)
            transcript_cache = None

        try:
            append_history_entry(Path(audio_path).name, transcript, iso(start), attendees)
            reporter.history_changed()
        except Exception as e:
            log.warning("Could not append history entry: %s", e)

        # Transcribe-only profile: skip summarization entirely.
        if profile and profile.get("transcribe_only"):
            log.info("Transcribe-only profile — skipping summarization.")
            reporter.status("processing", "Filing transcript...")
            reporter.note_ready(_format_transcript_note(audio_path, transcript, start), fallback_title(start))
            return

        # Update sidecar: transcription done, moving to summarization.
        _update_sidecar_status(audio_path, "summarizing", str(transcript_cache) if transcript_cache else "")

        reporter.status("processing", "Summarizing...")
        reporter.notify("Meeting Recorder", "Summarizing with Claude...")

        result = _summarize_with_retries(
            transcript, profile, attendees, date_str(start), reporter, audio_path, transcript_cache,
            retry_server_errors=True,
        )
        if result is None:
            return
        title, summary = result
        reporter.note_ready(summary, title or fallback_title(start))

    except Exception as e:
        reporter.progress_end()

        # Always log the full traceback to the log file.
        log.error("Processing failed:\n%s", traceback.format_exc())

        if is_cuda_oom(e):
            try:
                # Keep the transcript, if we have it, so summarization can resume without Whisper.
                save_pending(audio_path, transcript=_take_transcript(transcript_cache))
                reporter.status("idle")
                reporter.oom()
                return
            except Exception as save_err:
                log.error("save_pending failed: %s", save_err)
                reporter.error(
                    "Save Failed",
                    f"GPU out of memory and recording could not be saved.\n\n"
                    f"See log for details:\n{reporter.log_file}",
                )
        else:
            # Save the transcript to pending before showing the error so nothing is lost.
            try:
                cached = _take_transcript(transcript_cache)
                if cached:
                    save_pending(audio_path, transcript=cached)
                    reporter.pending_changed()
                    log.info("Transcript saved to pending after error.")
            except Exception as save_err:
                log.error("Could not save pending after error: %s", save_err)

            short = str(e).split("\n")[0][:200]
            reporter.error(
                "Processing Error",
                f"{short}\n\n"
                "Your transcript has been saved to the pending queue.\n"
                "Use the Resume button when ready.\n\n"
                f"Full details logged to:\n{reporter.log_file}",
            )

        reporter.status("idle")
    finally:
        with state.lock:
            state.processing = False
        # Clean up all files for this job. The WAV and sidecar live in the pending dir: delete them
        # on success. Error paths call save_pending, which marks the sidecar "failed" and keeps them.
        try:
            wav = Path(audio_path)
            sidecar = wav.with_suffix(".json")
            if sidecar.exists():
                data = json.loads(sidecar.read_text())
                if data.get("status") not in ("failed",):
                    wav.unlink(missing_ok=True)
                    sidecar.unlink(missing_ok=True)
            else:
                wav.unlink(missing_ok=True)
        except Exception:
            pass
        try:
            if transcript_cache and transcript_cache.exists():
                transcript_cache.unlink(missing_ok=True)
        except Exception:
            pass
        # Only return to idle if no more jobs are waiting.
        if state.job_queue.empty():
            reporter.status("idle")


def resume_job(audio_path: str, transcript: str, profile: dict | None, attendees: str,
               reporter: Reporter, meeting_start: str | None = None) -> None:
    """Resume a pending recording from its saved transcript: straight to summarization, no Whisper."""
    try:
        start = resolve_meeting_start(meeting_start, None, Path(audio_path).name)
        reporter.notify("Meeting Recorder", "Resuming from saved transcript...")
        reporter.status("processing", "Summarizing...")

        result = _summarize_with_retries(
            transcript, profile, attendees, date_str(start), reporter, audio_path, None,
            retry_server_errors=False,
        )
        if result is None:
            return
        title, summary = result
        reporter.note_ready(summary, title or fallback_title(start))

    except Exception as e:
        log.error("Resume from transcript failed:\n%s", traceback.format_exc())
        short = str(e).split("\n")[0][:200]
        reporter.error("Resume Error", f"{short}\n\nFull details logged to:\n{reporter.log_file}")
        reporter.status("idle")
    finally:
        with state.lock:
            state.processing = False
        Path(audio_path).unlink(missing_ok=True)


def resummarize(transcript: str, profile: dict | None, attendees: str = "",
                meeting_date: str | None = None) -> tuple[str | None, str]:
    """Re-run the summary for a stored transcript with a chosen profile. Returns (title, body)."""
    return summarize_note(transcript, profile=profile, attendees=attendees, meeting_date=meeting_date)
