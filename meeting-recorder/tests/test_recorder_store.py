import json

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


def test_history_with_a_corrupt_line_loads_as_empty(tmp_path, monkeypatch):
    # Characterization of v2.1: one bad line makes load_history return [] (and the next append
    # would rewrite the file from that). Kept as is in Phase 1 (no behavior change); see CHANGELOG.
    hf = tmp_path / "h.jsonl"
    monkeypatch.setattr(store, "HISTORY_FILE", hf)
    store.append_history_entry("a.wav", "text")
    with hf.open("a", encoding="utf-8") as f:
        f.write("{broken\n")
    assert store.load_history() == []


def test_settings_defaults_merge_and_round_trip(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "SETTINGS_FILE", tmp_path / "s.json")
    assert store.load_settings()["theme"] == "dark"
    store.save_settings({"theme": "light"})
    assert store.load_settings()["theme"] == "light"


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
