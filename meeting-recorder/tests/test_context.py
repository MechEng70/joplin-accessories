import datetime
import os
import subprocess

import pytest

from meeting_core import context

D = datetime.datetime


def test_parse_iso():
    assert context.parse_iso("2026-12-01T09:30:00") == D(2026, 12, 1, 9, 30)
    assert context.parse_iso("") is None and context.parse_iso(None) is None and context.parse_iso("nope") is None


def test_parse_iso_converts_an_offset_to_local_naive():
    got = context.parse_iso("2026-12-01T14:30:00+00:00")
    want = datetime.datetime(2026, 12, 1, 14, 30, tzinfo=datetime.timezone.utc).astimezone().replace(tzinfo=None)
    assert got == want and got.tzinfo is None


def test_start_from_audio_name():
    assert context.start_from_audio_name("recording_20261201_093005.wav") == D(2026, 12, 1, 9, 30, 5)
    assert context.start_from_audio_name("recording_20261201_093005.transcript.txt") == D(2026, 12, 1, 9, 30, 5)
    assert context.start_from_audio_name("import_20261215_134800_talk.m4a") is None   # that stamp is the copy time
    assert context.start_from_audio_name("recording_20261340_999999.wav") is None


def test_resolve_order_explicit_sidecar_name_timestamp_now():
    now = D(2027, 1, 1, 12, 0)
    side = {"meeting_start": "2026-11-03T10:00:00", "timestamp": "2026-12-15T13:00:00.123"}
    assert context.resolve_meeting_start("2026-10-01T08:00:00", side, "recording_20261201_090000.wav", now) == D(2026, 10, 1, 8)
    assert context.resolve_meeting_start(None, side, "recording_20261201_090000.wav", now) == D(2026, 11, 3, 10)
    assert context.resolve_meeting_start(None, {"timestamp": "2026-12-15T13:00:00.5"}, "recording_20261201_090000.wav", now) == D(2026, 12, 1, 9)
    assert context.resolve_meeting_start(None, {"timestamp": "2026-12-15T13:00:00.5"}, "import_x.wav", now) == D(2026, 12, 15, 13)
    assert context.resolve_meeting_start(None, None, "x.wav", now) == now


def test_history_entry_start_old_and_new_entries():
    assert context.history_meeting_start({"meeting_start": "2026-11-03T10:00:00", "timestamp": "2026-12-15T13:00:00"}) == D(2026, 11, 3, 10)
    old_recording = {"audio_name": "recording_20261201_090000.wav", "timestamp": "2026-12-01T10:05:00"}
    assert context.history_meeting_start(old_recording) == D(2026, 12, 1, 9)
    old_import = {"audio_name": "import_20261215_134800_talk.m4a", "timestamp": "2026-12-15T13:50:00"}
    assert context.history_meeting_start(old_import) == D(2026, 12, 15, 13, 50)


def test_fallback_title_and_date_helpers():
    assert context.fallback_title(D(2026, 11, 3, 9, 5)) == "Meeting Notes - 2026-11-03 09:05"
    assert context.date_str(D(2026, 11, 3, 9, 5)) == "2026-11-03"
    assert context.iso(D(2026, 11, 3, 9, 5, 7, 999)) == "2026-11-03T09:05:07"


@pytest.mark.parametrize("text, want", [
    ("2026-11-03 14:30", D(2026, 11, 3, 14, 30)),
    ("  2026-11-03  ", D(2026, 11, 3, 9, 0)),
])
def test_parse_user_datetime(text, want):
    assert context.parse_user_datetime(text) == want


@pytest.mark.parametrize("text", ["", "tomorrow", "2026-13-01", "03/11/2026", "2026-11-03 25:00"])
def test_parse_user_datetime_rejects(text):
    with pytest.raises(ValueError):
        context.parse_user_datetime(text)


def test_file_start_uses_creation_tag_then_modified_time(tmp_path, monkeypatch):
    f = tmp_path / "talk.m4a"
    f.write_bytes(b"x")
    os.utime(f, (D(2026, 5, 6, 7, 8, 9).timestamp(),) * 2)
    monkeypatch.setattr(context, "probe_creation_time", lambda p: None)
    assert context.file_meeting_start(str(f)) == D(2026, 5, 6, 7, 8, 9)
    monkeypatch.setattr(context, "probe_creation_time", lambda p: D(2026, 4, 1, 15, 0, 0, 123))
    assert context.file_meeting_start(str(f)) == D(2026, 4, 1, 15, 0, 0)


def test_probe_creation_time_reads_ffprobe_json(monkeypatch):
    out = '{"format": {"tags": {"creation_time": "2026-04-01T15:00:00.000000Z"}}}'
    monkeypatch.setattr(context.subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a, 0, out, ""))
    want = datetime.datetime(2026, 4, 1, 15, 0, tzinfo=datetime.timezone.utc).astimezone().replace(tzinfo=None)
    assert context.probe_creation_time("x.m4a") == want


def test_probe_creation_time_is_none_without_ffprobe_or_tag(monkeypatch):
    def missing(*a, **k):
        raise FileNotFoundError("ffprobe")

    monkeypatch.setattr(context.subprocess, "run", missing)
    assert context.probe_creation_time("x.m4a") is None
    monkeypatch.setattr(context.subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a, 0, '{"format": {}}', ""))
    assert context.probe_creation_time("x.m4a") is None
