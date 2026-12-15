import sys
import types

import pytest

from meeting_core import summarize as sm
from meeting_core.profiles import BUILTIN_PROFILES

MED = next(p for p in BUILTIN_PROFILES if p["id"] == "medical_device_meeting")
BEE = next(p for p in BUILTIN_PROFILES if p["id"] == "beekeeping_inspection")


def test_prompt_unknown_attendees_wording_when_empty():
    p = sm.build_prompt(MED, "made up transcript", "2026-12-01", "")
    assert "Attendees are unknown. Do not guess them" in p
    assert "Known attendees" not in p


def test_prompt_known_attendees_collapses_whitespace():
    p = sm.build_prompt(MED, "t", "2026-12-01", "  Dana   Lee,\n Sam ")
    assert "Known attendees (use these names; do not guess locations, employers or backgrounds): Dana Lee, Sam" in p


def test_prompt_has_context_title_and_action_rules():
    p = sm.build_prompt(MED, "made up transcript", "2026-12-01", "")
    assert "The user is Jason Glithero" in p
    assert "TITLE: YYYY-MM-DD" in p and "Use 2026-12-01 as the date" in p
    assert "- [ ] Text (Owner: Name, due: YYYY-MM-DD)" in p
    assert "made up transcript" in p


def test_profile_without_placeholders_still_formats():
    assert sm.build_prompt({"prompt": "just {transcript}"}, "abc", "2026-12-01") == "just abc"


class _FakeAnthropic:
    """Stands in for the anthropic package; records the request."""
    calls = []

    class Anthropic:
        def __init__(self, api_key):
            self.messages = types.SimpleNamespace(create=self._create)

        def _create(self, **kw):
            _FakeAnthropic.calls.append(kw)
            text = _FakeAnthropic.reply
            return types.SimpleNamespace(content=[types.SimpleNamespace(text=text)])


@pytest.fixture
def fake_api(monkeypatch):
    _FakeAnthropic.calls = []
    _FakeAnthropic.reply = "TITLE: 2026-12-01 - Acme - Test topic\n\n**Date:** 2026-12-01"
    monkeypatch.setitem(sys.modules, "anthropic", _FakeAnthropic)
    return _FakeAnthropic


def test_summarize_sends_system_and_user_prompt(fake_api):
    out = sm.summarize("made up transcript", profile=MED, attendees="Dana")
    call = fake_api.calls[0]
    assert call["model"] == "claude-sonnet-4-6"
    assert call["system"] == MED["system"]
    assert "Known attendees" in call["messages"][0]["content"]
    assert out.startswith("TITLE:")


def test_summarize_note_splits_title_for_flagged_profiles(fake_api):
    title, body = sm.summarize_note("t", profile=MED)
    assert title == "2026-12-01 - Acme - Test topic"
    assert body.startswith("**Date:**")


def test_summarize_note_leaves_other_profiles_alone(fake_api):
    title, body = sm.summarize_note("t", profile=BEE)
    assert title is None and body.startswith("TITLE:")


def test_transcribe_only_note_format():
    note = sm._format_transcript_note("/x/recording_1.wav", "one two three")
    assert "**Source:** recording_1.wav" in note and "**Words:** 3" in note and note.rstrip().endswith("one two three")


def test_summarize_uses_the_model_setting(fake_api):
    from meeting_core import store
    store.save_settings({"theme": "dark", "model": "claude-test-1"})
    sm.summarize("t", profile=MED)
    assert fake_api.calls[0]["model"] == "claude-test-1"


def test_prompt_uses_the_meeting_date_wording():
    p = sm.build_prompt(MED, "t", "2026-11-03", "")
    assert "The meeting date is 2026-11-03." in p and "current date" not in p
    assert "forward from the meeting date" in p


def test_summarize_passes_the_meeting_date_into_the_prompt(fake_api):
    sm.summarize("t", profile=MED, meeting_date="2026-11-03")
    assert "Use 2026-11-03 as the date" in fake_api.calls[0]["messages"][0]["content"]


def test_summarize_defaults_to_today():
    import datetime
    p = sm.build_prompt(MED, "t", datetime.datetime.now().strftime("%Y-%m-%d"), "")
    assert "The meeting date is" in p


def test_transcribe_only_note_uses_the_meeting_time():
    import datetime
    note = sm._format_transcript_note("/x/a.wav", "one", datetime.datetime(2026, 11, 3, 9, 5))
    assert "**Date:** 2026-11-03" in note and "**Time:** 09:05" in note
