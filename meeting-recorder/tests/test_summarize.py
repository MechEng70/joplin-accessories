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
    assert "Work out the date from the meeting date (2026-11-03)" in p
    assert "Mon 2026-11-02, Tue 2026-11-03 (meeting)" in p          # the date table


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


def test_title_line_is_required_even_for_non_meetings():
    p = sm.build_prompt(MED, "t", "2026-12-15", "")
    for phrase in ("must always be exactly", "small talk", "Never answer with an explanation, a refusal",
                   "Never put the user, Jason Glithero, in <who>",
                   "Write Unknown only when no outside person or organization is named", "Casual conversation"):
        assert phrase in p, phrase


def test_who_rule_is_in_both_title_profiles():
    for pid in ("medical_device_meeting", "general_meeting"):
        prof = next(x for x in BUILTIN_PROFILES if x["id"] == pid)
        assert "{title_instruction}" in prof["prompt"]
        p = sm.build_prompt(prof, "t", "2026-12-15", "")
        assert "main outside person or organization" in p and "other attendees' first names" in p


def test_no_commitment_means_none_and_no_owner_defaults_to_jason():
    p = sm.build_prompt(MED, "t", "2026-12-15", "")
    assert "If nobody committed to anything, write None under this section" in p
    assert "write None when nobody committed" in p                 # the Medical Device header sentence
    assert "Omit Decisions, Action Items" not in p
    assert "If no owner is clear, the owner is Jason" not in p
    # v2.3: an unclear owner no longer becomes Jason.
    assert "the owner is Jason" not in p
    assert "Do not make Jason the owner unless the transcript says he took it on" in p
    assert "## Proposed (needs a date or owner)" in p


def test_reply_that_skips_the_title_gives_no_title(fake_api):
    fake_api.reply = "The transcript contains only small talk.\n\nI cannot produce notes."
    title, body = sm.summarize_note("t", profile=MED)
    assert title is None and body.startswith("The transcript contains only small talk.")


def test_reply_naming_the_user_in_the_title_gives_no_title(fake_api):
    fake_api.reply = "TITLE: 2026-12-15 - Jason Glithero - Casual conversation\n\n**Date:** x"
    assert sm.summarize_note("t", profile=MED) == (None, "**Date:** x")
