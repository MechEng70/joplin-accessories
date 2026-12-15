"""meeting_core.pipeline with a scripted Reporter and fake transcribe/summarize. All text is made up."""
import json

import pytest

from meeting_core import pipeline, recorder
from meeting_core.profiles import BUILTIN_PROFILES
from meeting_core.recorder import state

MED = next(p for p in BUILTIN_PROFILES if p["id"] == "medical_device_meeting")
TRANSCRIBE_ONLY = next(p for p in BUILTIN_PROFILES if p.get("transcribe_only"))


class FakeReporter(pipeline.Reporter):
    log_file = "/tmp/fake.log"

    def __init__(self, funds=(), server=()):
        self.events = []
        self.funds = list(funds)       # answers for ask_funds, True = retry
        self.server = list(server)     # answers for ask_server_retry

    def _rec(self, *e):
        self.events.append(e)

    def status(self, state, detail=""): self._rec("status", state, detail)
    def notify(self, title, body): self._rec("notify", body)
    def progress_start(self): self._rec("progress_start")
    def progress(self, fraction, seg_end, duration): self._rec("progress", fraction)
    def progress_end(self): self._rec("progress_end")
    def history_changed(self): self._rec("history_changed")
    def pending_changed(self): self._rec("pending_changed")
    def note_ready(self, body, title): self._rec("note_ready", body, title)
    def error(self, title, message): self._rec("error", title, message)
    def oom(self): self._rec("oom")

    def ask_funds(self, audio_path):
        self._rec("ask_funds")
        return self.funds.pop(0)

    def ask_server_retry(self, audio_path, transcript_path, error):
        self._rec("ask_server_retry")
        return self.server.pop(0)

    def kinds(self):
        return [e[0] for e in self.events]

    def of(self, kind):
        return [e for e in self.events if e[0] == kind]

    def statuses(self):
        return [(e[1], e[2]) for e in self.events if e[0] == "status"]


@pytest.fixture
def job(tmp_path):
    """A WAV and sidecar in the (isolated) pending folder, like a finished recording."""
    pd = recorder.pending_dir()
    wav = pd / "recording_20261201_090000.wav"
    wav.write_bytes(b"not really audio")
    recorder.write_sidecar(wav, "transcribing")
    while not state.job_queue.empty():
        state.job_queue.get_nowait()
    state.processing = True
    return wav


@pytest.fixture
def fakes(monkeypatch):
    """Replace Whisper, the summary call and sleeping. Tests set .transcript / .summarize."""
    class F:
        transcript = "made up words about a made up product"
        calls = []

        @staticmethod
        def summarize(transcript, profile=None, attendees="", meeting_date=None):
            F.calls.append((transcript, profile, attendees))
            F.dates.append(meeting_date)
            return ("2026-12-01 - Acme - Test topic", "## Summary\nBody")

        sleeps = []

    def fake_transcribe(path, progress_cb=None):
        if progress_cb:
            progress_cb(0.5, 1.0, 2.0)
        if isinstance(F.transcript, Exception):
            raise F.transcript
        return F.transcript

    F.calls, F.sleeps, F.dates = [], [], []
    monkeypatch.setattr(pipeline, "transcribe", fake_transcribe)
    monkeypatch.setattr(pipeline, "summarize_note", lambda *a, **k: F.summarize(*a, **k))
    monkeypatch.setattr(pipeline.time, "sleep", lambda s: F.sleeps.append(s))
    return F


def sidecar_status(wav):
    sc = wav.with_suffix(".json")
    return json.loads(sc.read_text())["status"] if sc.exists() else None


# a normal job
def test_happy_path(job, fakes):
    r = FakeReporter()
    pipeline.process_job(str(job), MED, "Dana, Sam", r)
    assert r.kinds()[:3] == ["progress_start", "status", "notify"]
    assert r.of("progress")[0][1] == 0.5
    assert ("processing", "Summarizing...") in r.statuses()
    assert r.of("note_ready") == [("note_ready", "## Summary\nBody", "2026-12-01 - Acme - Test topic")]
    assert fakes.calls[0] == (fakes.transcript, MED, "Dana, Sam")
    assert r.of("history_changed")
    assert not job.exists() and not job.with_suffix(".json").exists()
    assert not job.with_suffix(".transcript.txt").exists()
    assert state.processing is False
    assert r.statuses()[-1] == ("idle", "")


def test_history_entry_is_written(job, fakes):
    from meeting_core import store
    pipeline.process_job(str(job), MED, "", FakeReporter())
    assert [e["audio_name"] for e in store.load_history()] == [job.name]


def test_empty_transcript_stops_quietly(job, fakes):
    fakes.transcript = "   "
    r = FakeReporter()
    pipeline.process_job(str(job), MED, "", r)
    assert not r.of("note_ready") and not fakes.calls
    assert any("empty" in e[1] for e in r.of("notify"))
    assert not job.exists()
    assert r.statuses()[-1] == ("idle", "")


def test_transcribe_only_profile_files_the_transcript(job, fakes):
    r = FakeReporter()
    pipeline.process_job(str(job), TRANSCRIBE_ONLY, "", r)
    (_, body, title), = r.of("note_ready")
    assert title == "Meeting Notes - 2026-12-01 09:00"     # the meeting's own time, from the file name
    assert "## Transcript" in body and fakes.transcript in body and "**Date:** 2026-12-01" in body
    assert not fakes.calls


# funds
def test_funds_error_then_retry_succeeds(job, fakes):
    outcomes = [RuntimeError("Your credit balance is too low"), None]

    def summarize(*a, **k):
        o = outcomes.pop(0)
        if o:
            raise o
        return ("2026-12-01 - Acme - T", "body")

    fakes.summarize = staticmethod(summarize)
    r = FakeReporter(funds=[True])
    pipeline.process_job(str(job), MED, "", r)
    assert r.of("ask_funds") and ("processing", "Retrying...") in r.statuses()
    assert r.of("note_ready")


def test_funds_cancel_stops_without_a_note(job, fakes):
    fakes.summarize = staticmethod(lambda *a, **k: (_ for _ in ()).throw(RuntimeError("billing problem")))
    r = FakeReporter(funds=[False])
    pipeline.process_job(str(job), MED, "", r)
    assert not r.of("note_ready")
    assert any("cancelled" in e[1] for e in r.of("notify"))
    assert r.statuses()[-1] == ("idle", "")


# server errors
def _always_503(*a, **k):
    raise RuntimeError("Error code: 503 service unavailable")


def test_server_error_retries_three_times_with_backoff_then_asks(job, fakes):
    fakes.summarize = staticmethod(_always_503)
    r = FakeReporter(server=[False])
    pipeline.process_job(str(job), MED, "", r)
    assert fakes.sleeps == [10, 20, 30]
    assert [d for s, d in r.statuses() if d.startswith("API error")] == [
        "API error, retrying in 10s... (1/3)", "API error, retrying in 20s... (2/3)", "API error, retrying in 30s... (3/3)"]
    assert len(r.of("ask_server_retry")) == 1


def test_server_error_save_and_quit_keeps_wav_and_transcript(job, fakes):
    fakes.summarize = staticmethod(_always_503)
    pipeline.process_job(str(job), MED, "", FakeReporter(server=[False]))
    assert job.exists() and sidecar_status(job) == "failed"
    assert job.with_suffix(".txt").read_text(encoding="utf-8") == fakes.transcript
    assert not job.with_suffix(".transcript.txt").exists()


def test_server_error_user_retry_then_success(job, fakes):
    n = {"calls": 0}

    def summarize(*a, **k):
        n["calls"] += 1
        if n["calls"] <= 4:       # 1 try + 3 automatic retries fail, the user's retry works
            raise RuntimeError("503 overloaded")
        return ("2026-12-01 - Acme - T", "body")

    fakes.summarize = staticmethod(summarize)
    r = FakeReporter(server=[True])
    pipeline.process_job(str(job), MED, "", r)
    assert r.of("note_ready") and len(r.of("ask_server_retry")) == 1


# other errors
def test_other_error_saves_transcript_to_pending_and_reports(job, fakes):
    fakes.summarize = staticmethod(lambda *a, **k: (_ for _ in ()).throw(ValueError("bad thing happened")))
    r = FakeReporter()
    pipeline.process_job(str(job), MED, "", r)
    (_, title, message), = r.of("error")
    assert title == "Processing Error" and "bad thing happened" in message and "/tmp/fake.log" in message
    assert job.exists() and sidecar_status(job) == "failed"
    assert r.of("pending_changed")
    assert r.statuses()[-1] == ("idle", "")


def test_gpu_oom_during_transcription_keeps_the_recording(job, fakes):
    fakes.transcript = RuntimeError("CUDA out of memory")
    r = FakeReporter()
    pipeline.process_job(str(job), MED, "", r)
    assert r.of("oom") and not r.of("error")
    assert job.exists() and sidecar_status(job) == "failed"
    assert r.of("progress_end")


# resume
def test_resume_goes_straight_to_the_summary_and_removes_the_audio(job, fakes):
    r = FakeReporter()
    pipeline.resume_job(str(job), "saved made up transcript", MED, "Dana", r)
    assert fakes.calls == [("saved made up transcript", MED, "Dana")]
    assert r.of("note_ready") and not job.exists()
    assert state.processing is False


def test_resume_does_not_auto_retry_server_errors(job, fakes):
    fakes.summarize = staticmethod(_always_503)
    r = FakeReporter()
    pipeline.resume_job(str(job), "t", MED, "", r)
    assert fakes.sleeps == [] and not r.of("ask_server_retry")
    (_, title, message), = r.of("error")
    assert title == "Resume Error" and "503" in message


def test_resume_funds_cancel(job, fakes):
    fakes.summarize = staticmethod(lambda *a, **k: (_ for _ in ()).throw(RuntimeError("payment required 402")))
    r = FakeReporter(funds=[False])
    pipeline.resume_job(str(job), "t", MED, "", r)
    assert not r.of("note_ready") and r.statuses()[-1] == ("idle", "")


# queue
@pytest.mark.parametrize("job_shape, want", [
    ("a.wav", ("a.wav", None, "", None)),
    (("a.wav",), ("a.wav", None, "", None)),
    (("a.wav", {"id": "p"}), ("a.wav", {"id": "p"}, "", None)),
    (("a.wav", {"id": "p"}, "Dana"), ("a.wav", {"id": "p"}, "Dana", None)),
    (("a.wav", {"id": "p"}, "Dana", "2026-11-03T10:00:00"), ("a.wav", {"id": "p"}, "Dana", "2026-11-03T10:00:00")),
])
def test_unpack_job_accepts_every_shape(job_shape, want):
    assert pipeline.unpack_job(job_shape) == want


def test_run_job_reports_waiting_jobs(job, fakes):
    state.job_queue.put("x")
    state.job_queue.put("y")
    state.job_queue.get()                # the job being run was taken off the queue
    r = FakeReporter()
    pipeline.run_job((str(job), MED, ""), r)
    assert ("processing", "Transcribing...  [1 queued]") in r.statuses()


def test_resummarize_passes_attendees(fakes):
    assert pipeline.resummarize("t", MED, "Dana") == ("2026-12-01 - Acme - Test topic", "## Summary\nBody")
    assert fakes.calls[0][2] == "Dana"


# meeting date and sidecar fields (Phase 1.3)
def test_summary_uses_the_meeting_date_not_today(job, fakes):
    pipeline.process_job(str(job), MED, "", FakeReporter())          # recording_20261201_090000
    assert fakes.dates == ["2026-12-01"]


def test_sidecar_meeting_start_beats_the_file_name(job, fakes):
    recorder.update_sidecar(str(job), meeting_start="2026-11-03T10:30:00")   # e.g. an import with its own date
    r = FakeReporter()
    pipeline.process_job(str(job), MED, "", r)
    assert fakes.dates == ["2026-11-03"]
    assert r.of("note_ready")[0][2] == "2026-12-01 - Acme - Test topic"      # the model's title is kept


def test_job_meeting_start_beats_everything(job, fakes):
    recorder.update_sidecar(str(job), meeting_start="2026-11-03T10:30:00")
    pipeline.process_job(str(job), MED, "", FakeReporter(), "2026-10-02T08:00:00")
    assert fakes.dates == ["2026-10-02"]


def test_fallback_title_uses_the_meeting_time(job, fakes):
    fakes.summarize = staticmethod(lambda *a, **k: (None, "body"))
    r = FakeReporter()
    pipeline.process_job(str(job), MED, "", r, "2026-11-03T10:30:00")
    assert r.of("note_ready")[0][2] == "Meeting Notes - 2026-11-03 10:30"


def test_attendees_and_date_are_kept_in_history_and_sidecar_after_a_failure(job, fakes):
    from meeting_core import store
    fakes.summarize = staticmethod(lambda *a, **k: (_ for _ in ()).throw(ValueError("boom")))
    pipeline.process_job(str(job), MED, "Dana, Sam", FakeReporter(), "2026-11-03T10:30:00")
    side = json.loads(job.with_suffix(".json").read_text())
    assert side["status"] == "failed" and side["attendees"] == "Dana, Sam" and side["meeting_start"] == "2026-11-03T10:30:00"
    (rec,) = recorder.list_pending()
    assert rec["attendees"] == "Dana, Sam" and rec["meeting_start"] == "2026-11-03T10:30:00"
    (entry,) = store.load_history()
    assert entry["attendees"] == "Dana, Sam" and entry["meeting_start"] == "2026-11-03T10:30:00" and entry["v"] == 2


def test_attendees_typed_at_stop_are_used_when_the_job_has_none(job, fakes):
    recorder.update_sidecar(str(job), attendees="Dana")
    pipeline.process_job(str(job), MED, "", FakeReporter())
    assert fakes.calls[0][2] == "Dana"


def test_resume_uses_the_meeting_date_and_attendees(job, fakes):
    r = FakeReporter()
    pipeline.resume_job(str(job), "t", MED, "Dana", r, "2026-11-03T10:30:00")
    assert fakes.dates == ["2026-11-03"] and fakes.calls[0][2] == "Dana"
    pipeline.resume_job(str(job), "t", MED, "", FakeReporter())      # no date given: the file name's
    assert fakes.dates[-1] == "2026-12-01"


def test_run_job_passes_the_fourth_element(job, fakes):
    state.job_queue.put("x"); state.job_queue.get()
    pipeline.run_job((str(job), MED, "Dana", "2026-11-03T10:30:00"), FakeReporter())
    assert fakes.dates == ["2026-11-03"]


def test_resummarize_passes_the_meeting_date(fakes):
    pipeline.resummarize("t", MED, "Dana", "2026-11-03")
    assert fakes.dates == ["2026-11-03"]


def test_prose_reply_without_a_title_is_filed_with_the_meeting_time_title(job, monkeypatch):
    """Whole path with the real summarize_note: a model reply that opens with prose, no TITLE line."""
    import sys, types
    prose = "The transcript contains only small talk, so I cannot produce notes."

    class Client:
        def __init__(self, api_key):
            self.messages = types.SimpleNamespace(create=lambda **kw: types.SimpleNamespace(
                content=[types.SimpleNamespace(text=prose)]))

    monkeypatch.setitem(sys.modules, "anthropic", types.SimpleNamespace(Anthropic=Client))
    monkeypatch.setattr(pipeline, "transcribe", lambda path, progress_cb=None: "made up small talk")
    r = FakeReporter()
    pipeline.process_job(str(job), MED, "", r)
    assert r.of("note_ready") == [("note_ready", prose, "Meeting Notes - 2026-12-01 09:00")]
