import json

import pytest

from meeting_core import recorder, store


def test_sidecar_round_trip_and_status_update(tmp_path, monkeypatch):
    monkeypatch.setattr(recorder, "PENDING_DIR", tmp_path)
    wav = tmp_path / "recording_20261201_090000.wav"
    wav.write_bytes(b"x")
    sc = recorder.write_sidecar(wav, "recording")
    data = json.loads(sc.read_text())
    assert data["status"] == "recording" and data["audio_path"] == str(wav)
    recorder._update_sidecar_status(str(wav), "summarizing", "t.txt")
    data = json.loads(sc.read_text())
    assert data["status"] == "summarizing" and data["transcript_path"] == "t.txt"
    assert data["timestamp"]


def test_list_pending_normal_orphan_txt_and_orphan_sidecar(tmp_path, monkeypatch):
    monkeypatch.setattr(recorder, "PENDING_DIR", tmp_path)
    wav = tmp_path / "recording_a.wav"
    wav.write_bytes(b"x")
    recorder.write_sidecar(wav, "failed")
    (tmp_path / "loose.txt").write_text("made up words", encoding="utf-8")
    gone = tmp_path / "recording_gone.wav"
    recorder.write_sidecar(gone, "failed")          # sidecar only, no wav, no transcript
    records = recorder.list_pending()
    kinds = sorted(r["audio_path"].rsplit(".", 1)[1] for r in records)
    assert kinds == ["txt", "wav"]
    assert not gone.with_suffix(".json").exists()    # orphan sidecar cleaned up
    assert (tmp_path / "loose.json").exists()        # synthetic sidecar written once


def test_save_pending_keeps_transcript(tmp_path, monkeypatch):
    monkeypatch.setattr(recorder, "PENDING_DIR", tmp_path)
    wav = tmp_path / "recording_b.wav"
    wav.write_bytes(b"x")
    sc = recorder.save_pending(str(wav), transcript="made up transcript")
    data = json.loads(sc.read_text())
    assert data["status"] == "failed"
    assert (tmp_path / "recording_b.txt").read_text(encoding="utf-8") == "made up transcript"


def test_discard_pending_removes_both(tmp_path, monkeypatch):
    monkeypatch.setattr(recorder, "PENDING_DIR", tmp_path)
    wav = tmp_path / "recording_c.wav"
    wav.write_bytes(b"x")
    recorder.write_sidecar(wav, "failed")
    rec = recorder.list_pending()[0]
    recorder.discard_pending(rec)
    assert list(tmp_path.iterdir()) == []


def test_history_appends_and_trims(tmp_path, monkeypatch):
    hf = tmp_path / "h.jsonl"
    monkeypatch.setattr(store, "HISTORY_FILE", hf)
    monkeypatch.setattr(store, "HISTORY_MAX_ENTRIES", 3)
    assert store.load_history() == []
    for i in range(5):
        store.append_history_entry(f"a{i}.wav", f"text {i}")
    names = [e["audio_name"] for e in store.load_history()]
    assert names == ["a2.wav", "a3.wav", "a4.wav"]


def _hist_lines(path):
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]


def test_normal_append_does_not_rewrite_or_back_up(tmp_path):
    for i in range(3):
        store.append_history_entry(f"a{i}.wav", f"text {i}")
    assert not store._history_backup().exists()
    assert [e["audio_name"] for e in store.load_history()] == ["a0.wav", "a1.wav", "a2.wav"]


def test_trim_rewrite_backs_up_the_previous_file(monkeypatch):
    monkeypatch.setattr(store, "HISTORY_MAX_ENTRIES", 2)
    store.append_history_entry("a0.wav", "t0")
    store.append_history_entry("a1.wav", "t1")
    before = store.HISTORY_FILE.read_bytes()
    store.append_history_entry("a2.wav", "t2")
    assert store._history_backup().read_bytes() == before
    assert [e["audio_name"] for e in store.load_history()] == ["a1.wav", "a2.wav"]
    assert not store.HISTORY_FILE.with_name(store.HISTORY_FILE.name + ".tmp").exists()


def test_only_the_last_backup_is_kept(monkeypatch):
    monkeypatch.setattr(store, "HISTORY_MAX_ENTRIES", 1)
    store.append_history_entry("a0.wav", "t0")
    store.append_history_entry("a1.wav", "t1")      # rewrite 1: backup holds a0
    second_before = store.HISTORY_FILE.read_bytes()
    store.append_history_entry("a2.wav", "t2")      # rewrite 2: backup now holds a1
    assert store._history_backup().read_bytes() == second_before
    assert len(list(store.HISTORY_FILE.parent.glob("transcript*"))) + len(list(store.HISTORY_FILE.parent.glob("history*"))) == 2


def _write_with_bad_lines():
    good1 = json.dumps({"timestamp": "t", "audio_name": "g1.wav", "transcript": "first made up text"})
    good2 = json.dumps({"timestamp": "t", "audio_name": "g2.wav", "transcript": "second made up text"})
    raw = (good1 + "\n{broken json SECRET-MARKER\n" + good2 + "\n[1, 2]\n").encode() + b"\xff\xfe bad bytes\n"
    store.HISTORY_FILE.parent.mkdir(parents=True, exist_ok=True)
    store.HISTORY_FILE.write_bytes(raw)
    return raw


def test_corrupt_lines_are_skipped_not_fatal(caplog):
    _write_with_bad_lines()
    with caplog.at_level("WARNING"):
        entries = store.load_history()
    assert [e["audio_name"] for e in entries] == ["g1.wav", "g2.wav"]
    assert len([r for r in caplog.records if "was skipped" in r.message]) == 3
    assert "SECRET-MARKER" not in caplog.text and "made up text" not in caplog.text   # line numbers only


def test_corrupt_line_never_causes_data_loss_on_append():
    raw = _write_with_bad_lines()
    store.append_history_entry("new.wav", "new made up text")
    names = [e["audio_name"] for e in store.load_history()]
    assert names == ["g1.wav", "g2.wav", "new.wav"]                 # every good entry survived
    assert store._history_backup().read_bytes() == raw              # the original, bad lines included
    assert b"broken json" not in store.HISTORY_FILE.read_bytes()    # the live file is clean again


def test_unreadable_history_is_never_overwritten(monkeypatch):
    store.append_history_entry("a0.wav", "t0")
    before = store.HISTORY_FILE.read_bytes()

    def boom(self):
        raise PermissionError("denied")

    with monkeypatch.context() as m:      # (not monkeypatch.undo(): that would also undo the data-folder isolation)
        m.setattr(store.Path, "read_bytes", boom)
        assert store.load_history() == []
        with pytest.raises(OSError):
            store.append_history_entry("a1.wav", "t1")
    assert store.HISTORY_FILE.read_bytes() == before


def test_append_after_a_half_written_line_does_not_join_onto_it():
    store.append_history_entry("a0.wav", "t0")
    with store.HISTORY_FILE.open("ab") as f:
        f.write(json.dumps({"timestamp": "t", "audio_name": "a1.wav", "transcript": "t1"}).encode())   # no newline
    store.append_history_entry("a2.wav", "t2")
    assert [e["audio_name"] for e in store.load_history()] == ["a0.wav", "a1.wav", "a2.wav"]


def test_empty_history_file_and_missing_file():
    assert store.load_history() == []
    store.HISTORY_FILE.parent.mkdir(parents=True, exist_ok=True)
    store.HISTORY_FILE.write_text("", encoding="utf-8")
    store.append_history_entry("a.wav", "t")
    assert len(store.load_history()) == 1


def test_clear_history_removes_the_backup_too(monkeypatch):
    monkeypatch.setattr(store, "HISTORY_MAX_ENTRIES", 1)
    store.append_history_entry("a0.wav", "t0")
    store.append_history_entry("a1.wav", "t1")
    assert store._history_backup().exists()
    store.clear_history()
    assert store.load_history() == [] and not store._history_backup().exists()


def test_model_defaults_without_creating_the_settings_file(tmp_path):
    assert store.get_model() == "claude-sonnet-4-6"
    assert not store.SETTINGS_FILE.exists()


def test_model_setting_is_used_and_bad_values_fall_back(tmp_path):
    store.SETTINGS_FILE.parent.mkdir(parents=True, exist_ok=True)
    for raw, want in [("claude-test-1", "claude-test-1"), ("  claude-test-2 ", "claude-test-2"),
                      ("", "claude-sonnet-4-6"), ("bad model; rm", "claude-sonnet-4-6"), (5, "claude-sonnet-4-6")]:
        store.SETTINGS_FILE.write_text(json.dumps({"model": raw}), encoding="utf-8")
        assert store.get_model() == want


def test_existing_settings_file_without_model_gets_the_default():
    store.save_settings({"theme": "light"})
    assert store.load_settings() == {"theme": "light", "model": "claude-sonnet-4-6"}
    assert store.get_model() == "claude-sonnet-4-6"


def test_update_settings_keeps_other_keys():
    store.save_settings({"theme": "dark", "model": "claude-test-1", "future_key": 1})
    store.update_settings(theme="light")
    saved = json.loads(store.SETTINGS_FILE.read_text(encoding="utf-8"))
    assert saved == {"theme": "light", "model": "claude-test-1", "future_key": 1}


# sidecar fields (Phase 1.3)
def test_write_sidecar_keeps_extra_fields_across_rewrites(tmp_path):
    wav = recorder.pending_dir() / "recording_20261201_090000.wav"
    wav.write_bytes(b"x")
    recorder.write_sidecar(wav, "recording", v=2, meeting_start="2026-12-01T09:00:00")
    recorder.update_sidecar(str(wav), attendees="Dana, Sam")
    sc = recorder.save_pending(str(wav), transcript="made up")      # rewrites the sidecar as "failed"
    data = json.loads(sc.read_text())
    assert data["status"] == "failed"
    assert (data["v"], data["meeting_start"], data["attendees"]) == (2, "2026-12-01T09:00:00", "Dana, Sam")


def test_update_sidecar_creates_a_missing_one_and_read_sidecar_is_forgiving(tmp_path):
    wav = recorder.pending_dir() / "x.wav"
    assert recorder.read_sidecar(str(wav)) == {}
    recorder.update_sidecar(str(wav), attendees="Dana")
    assert recorder.read_sidecar(str(wav))["attendees"] == "Dana"
    wav.with_suffix(".json").write_text("[1]")
    assert recorder.read_sidecar(str(wav)) == {}


def test_start_recording_writes_the_start_time_into_the_sidecar(monkeypatch):
    class FakeProc:
        pid = 4242

    monkeypatch.setattr(recorder, "get_default_sink_monitor", lambda: "sink.monitor")
    monkeypatch.setattr(recorder.subprocess, "Popen", lambda *a, **k: FakeProc())
    try:
        assert recorder.start_recording() is True
        (wav,) = recorder.state.audio_path,
        data = recorder.read_sidecar(wav)
    finally:
        recorder.state.recording, recorder.state.ffmpeg_proc, recorder.state.audio_path = False, None, None
    assert data["v"] == 2 and data["status"] == "recording"
    stamp = wav.rsplit("recording_", 1)[1].removesuffix(".wav")
    assert data["meeting_start"].replace("-", "").replace(":", "").replace("T", "_") == stamp


def test_history_entry_v2_fields_only_when_given():
    store.append_history_entry("a.wav", "t")
    store.append_history_entry("b.wav", "t", "2026-12-01T09:00:00", "Dana")
    old, new = store.load_history()
    assert "meeting_start" not in old and "v" not in old
    assert (new["v"], new["meeting_start"], new["attendees"]) == (2, "2026-12-01T09:00:00", "Dana")
