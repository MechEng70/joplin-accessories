"""v2.3: no undated or ownerless checkboxes (meeting_core.actions and its use). All text is made up.

Since v2.1 the prompts left the due date out when none was said and made an unclear owner Jason;
Task Sync and the dashboard turn every checkbox into a task. Now a checkbox needs a stated owner
and a date on or after the meeting date, checked in code after the model replies; anything else
is a plain bullet under "## Proposed (needs a date or owner)". Nothing is dropped.
"""
import re
import sys
import types
from pathlib import Path

import pytest

from meeting_core import actions, pipeline
from meeting_core import summarize as sm
from meeting_core.profiles import ACTION_ITEM_RULES, BUILTIN_PROFILES

FIX = Path(__file__).parent / "fixtures"
BY_ID = {p["id"]: p for p in BUILTIN_PROFILES}
MED, CLIENT, IP = BY_ID["medical_device_meeting"], BY_ID["client_call"], BY_ID["ip_assessment"]
ENFORCED = {"medical_device_meeting", "general_meeting", "client_call", "ip_assessment"}
DAY = "2026-12-16"


def body_of(lines: str) -> str:
    return f"## Summary\nTalked.\n\n## Action Items\n{lines}\n\n## Open Questions\n- One?\n"


def items(body: str) -> list[str]:
    return [l for l in body.splitlines() if re.match(r"^\s*[-*+] ", l)]


# -- enforce ---------------------------------------------------------------------------

def test_a_full_item_stays():
    line = "- [ ] Send the deck (Owner: Dana, due: 2026-12-18)"
    new, c = actions.enforce(body_of(line), DAY)
    assert line in new and actions.PROPOSED_HEADING not in new
    assert c == {"tasks": 1, "proposed": 0}


@pytest.mark.parametrize("line, want", [
    ("- [ ] Book a room (Owner: Dana)", "- Book a room (Owner: Dana)"),
    ("- [ ] Book a room", "- Book a room (Owner: not stated)"),
    ("- [ ] Book a room (Owner: Not identified, due: 2026-12-18)", "- Book a room (Owner: not stated, due: 2026-12-18)"),
    ("- [ ] Book a room (Owner: Speaker 2, due: 2026-12-18)", "- Book a room (Owner: not stated, due: 2026-12-18)"),
    ("- [ ] Book a room (Owner: TBD, due: 2026-12-18)", "- Book a room (Owner: not stated, due: 2026-12-18)"),
    ("- [ ] Book a room (Owner: Dana, due: 2026-12-15)", "- Book a room (Owner: Dana, due: 2026-12-15)"),   # before the meeting
    ("- [ ] Book a room (Owner: Dana, due: 2026-13-45)", "- Book a room (Owner: Dana, due: 2026-13-45)"),
    ("- [ ] Book a room (Owner: Dana, due: next week)", "- Book a room (Owner: Dana, due: next week)"),
    ("- [ ] Plan Phase 2 by late January (Owner: Jason)", "- Plan Phase 2 by late January (Owner: Jason)"),
])
def test_an_item_without_a_valid_owner_and_date_moves_to_proposed(line, want):
    new, c = actions.enforce(body_of(line), DAY)
    assert "- [ ]" not in new
    head = new.index(actions.PROPOSED_HEADING)
    assert new.index("## Action Items") < head < new.index("## Open Questions")
    assert want in new[head:]
    assert c == {"tasks": 0, "proposed": 1}


def test_meeting_day_itself_is_a_valid_due_date():
    new, c = actions.enforce(body_of("- [ ] Call back (Owner: Dana, due: 2026-12-16)"), DAY)
    assert c["tasks"] == 1


def test_an_emptied_section_says_none():
    new, _ = actions.enforce(body_of("- [ ] Book a room (Owner: Dana)"), DAY)
    assert "## Action Items\nNone\n" in new


def test_nothing_is_dropped_and_the_order_is_kept():
    lines = ["- [ ] One (Owner: Dana, due: 2026-12-18)", "- [ ] Two (Owner: Dana)",
             "- [ ] Three (Owner: Sam, due: 2026-12-19)", "- [ ] Four", "- [ ] Five (Owner: Jason)"]
    new, c = actions.enforce(body_of("\n".join(lines)), DAY)
    assert c == {"tasks": 2, "proposed": 3}
    texts = [re.sub(r"^- (\[ \] )?| \(.*$", "", l) for l in items(new) if "One?" not in l]
    assert texts == ["One", "Three", "Two", "Four", "Five"]


def test_owner_is_never_set_to_jason():
    new, _ = actions.enforce(body_of("- [ ] Do the thing"), DAY)
    assert "Jason" not in new


def test_the_models_own_proposed_section_is_used_and_loses_checkboxes():
    body = (body_of("- [ ] Book a room (Owner: Dana)")
            + "\n## Proposed (needs a date or owner)\n- [ ] Check stock (Owner: not stated)\n- Ask Sam\n")
    new, c = actions.enforce(body, DAY)
    assert new.count(actions.PROPOSED_HEADING) == 1
    tail = new[new.index(actions.PROPOSED_HEADING):]
    assert "- Check stock (Owner: not stated)" in tail and "- Ask Sam" in tail and "- Book a room (Owner: Dana)" in tail
    assert c == {"tasks": 0, "proposed": 3}


def test_a_body_with_no_checkboxes_is_unchanged():
    body = body_of("None")
    assert actions.enforce(body, DAY) == (body, {"tasks": 0, "proposed": 0})


def test_labels():
    assert actions.counts_label({"tasks": 4, "proposed": 6}) == "4 tasks, 6 proposed"
    assert actions.counts_label({"tasks": 1, "proposed": 1}) == "1 task, 1 proposed"
    assert actions.save_step_label("Just a transcript.") is None
    assert actions.save_step_label(body_of("None")) == "0 tasks, 0 proposed"


# -- profiles --------------------------------------------------------------------------

def test_the_profiles_with_items_are_checked_and_beekeeping_is_not():
    flagged = {p["id"] for p in BUILTIN_PROFILES if p.get("enforce_actions")}
    assert flagged == ENFORCED
    for pid in ENFORCED:
        assert "{action_item_rules}" in BY_ID[pid]["prompt"], pid
    bee = BY_ID["beekeeping_inspection"]
    assert "- [ ] Follow-up item (Due: date if mentioned)" in bee["prompt"]      # left alone


def test_no_builtin_prompt_defaults_the_owner_to_jason():
    for p in BUILTIN_PROFILES:
        text = sm.build_prompt(p, "t", DAY, "") if p.get("prompt") else ""
        assert "the owner is Jason" not in text, p["id"]
        assert "Owner: Name if identifiable, Due: date if mentioned" not in text or p["id"] == "beekeeping_inspection"


def test_rules_explain_dates_and_proposed():
    p = sm.build_prompt(CLIENT, "t", DAY, "")
    assert "Work out the date from the meeting date (2026-12-16)" in p
    assert "Mon 2026-12-14, Tue 2026-12-15, Wed 2026-12-16 (meeting)" in p
    assert "Sun 2027-01-03" in p                                   # three weeks
    assert '"next week" is the Friday of the week after' in p
    assert "never a date before the meeting date" in p
    assert "## Proposed (needs a date or owner)" in p
    assert "{" not in ACTION_ITEM_RULES.format(date=DAY, date_table="x")


# -- fixture transcripts through summarize_note, the pipeline and the resume path --------

@pytest.fixture
def fake_api(monkeypatch):
    class Api:
        calls = []
        reply = ""

        class Anthropic:
            def __init__(self, api_key):
                self.messages = types.SimpleNamespace(create=self._create)

            def _create(self, **kw):
                Api.calls.append(kw)
                return types.SimpleNamespace(content=[types.SimpleNamespace(text=Api.reply)])
    monkeypatch.setitem(sys.modules, "anthropic", Api)
    return Api


def test_vendor_call_fixture(fake_api):
    fake_api.reply = (FIX / "reply_vendor_call.md").read_text()
    title, body = sm.summarize_note((FIX / "transcript_vendor_call.txt").read_text(), profile=MED,
                                    meeting_date=DAY)
    assert title == "2026-12-16 - Dana, Sam - Sample shipment plan"
    assert "Sam: I can send the revised drawings by Friday." in fake_api.calls[0]["messages"][0]["content"]
    assert actions.counts(body) == {"tasks": 2, "proposed": 4}
    assert actions.save_step_label(body) == "2 tasks, 4 proposed"
    assert "- [ ] Send the revised drawings (Owner: Sam, due: 2026-12-18)" in body
    assert "- Book the lab for the week after next (Owner: not stated, due: 2027-01-01)" in body
    assert "- Reorder the old part (Owner: Sam, due: 2026-12-01)" in body
    assert sm.action_section_problems(body) == []


def test_ip_review_fixture_next_steps(fake_api):
    fake_api.reply = (FIX / "reply_ip_review.md").read_text()
    _, body = sm.summarize_note((FIX / "transcript_ip_review.txt").read_text(), profile=IP, meeting_date=DAY)
    assert actions.counts(body) == {"tasks": 1, "proposed": 2}
    assert body.count(actions.PROPOSED_HEADING) == 1
    assert "- Start licensing talks in Q1 (Owner: Lee)" in body


def test_profile_without_the_flag_is_untouched(fake_api):
    fake_api.reply = "## Notes\n- [ ] Feed the bees\n"
    bee = BY_ID["beekeeping_inspection"]
    _, body = sm.summarize_note("t", profile=bee, meeting_date=DAY)
    assert body == fake_api.reply.strip()


class Reporter(pipeline.Reporter):
    log_file = "/tmp/fake.log"

    def __init__(self):
        self.notes = []

    def status(self, *a, **k): pass
    def notify(self, *a, **k): pass
    def note_ready(self, body, title): self.notes.append((body, title))
    def error(self, title, message): raise AssertionError(message)


def test_resume_path_enforces_and_counts(fake_api, tmp_path):
    from meeting_core import recorder
    wav = recorder.pending_dir() / "recording_20261216_100000.wav"
    wav.write_bytes(b"not audio")
    fake_api.reply = (FIX / "reply_vendor_call.md").read_text()
    r = Reporter()
    pipeline.resume_job(str(wav), (FIX / "transcript_vendor_call.txt").read_text(), MED, "Dana",
                        r, "2026-12-16T10:00:00")
    (body, title), = r.notes
    assert actions.save_step_label(body) == "2 tasks, 4 proposed"
    assert "Owner: Speaker 2" not in body


def test_resummarize_uses_the_stored_meeting_date(fake_api):
    """A re-summarize months later still judges due dates against the meeting date."""
    fake_api.reply = body_of("- [ ] Book a room (Owner: Dana, due: 2026-12-18)")
    _, body = pipeline.resummarize("t", MED, "", "2026-12-16")
    assert actions.counts(body)["tasks"] == 1
    _, body = pipeline.resummarize("t", MED, "", "2026-12-20")
    assert actions.counts(body)["tasks"] == 0


# -- profiles made from the profile form ------------------------------------------------

from meeting_core.profiles import form_enforces_actions, form_to_prompts, profile_from_form

FORM = {"name": "Vendor Sync", "focus": "supplier calls", "transcribe_only": False,
        "include_attendees": True, "include_location": False,
        "sections": ["summary", "decisions", "action_items", "open_questions"]}
# The section lists of the two custom beekeeping profiles in use (no item sections).
BEE_CLUB = ["summary", "practices_recommendations", "treatments_products_equipment", "seasonal_timing",
            "qa_highlights", "club_business", "takeaways"]
BEE_LEARN = ["learning_objectives", "topics_covered", "core_concepts", "lecturer_insights",
             "student_questions", "glossary", "references", "self_study", "key_takeaways"]


@pytest.mark.parametrize("section", ["action_items", "next_steps"])
def test_form_profile_gets_the_rules_and_the_check(section, fake_api):
    form = dict(FORM, sections=["summary", section])
    system, prompt = form_to_prompts(form)
    assert "{action_item_rules}" in prompt and "Owner: Name if identifiable" not in prompt
    prof = profile_from_form(form, None, system, prompt)
    assert prof["enforce_actions"] is True and prof["id"] == "custom_vendor_sync"
    built = sm.build_prompt(prof, "t", DAY, "")
    assert "## Proposed (needs a date or owner)" in built and "Mon 2026-12-14" in built
    fake_api.reply = body_of("- [ ] Book a room (Owner: Dana)\n- [ ] Send the deck (Owner: Dana, due: 2026-12-18)")
    _, body = sm.summarize_note("t", profile=prof, meeting_date=DAY)
    assert actions.counts(body) == {"tasks": 1, "proposed": 1}


def test_advanced_mode_form_profile_still_gets_the_check():
    prof = profile_from_form(FORM, "custom_x", "my system", "my prompt {transcript}")
    assert prof["enforce_actions"] is True and prof["prompt"] == "my prompt {transcript}"


@pytest.mark.parametrize("sections", [BEE_CLUB, BEE_LEARN, ["summary", "decisions"]])
def test_form_profile_without_item_sections_is_not_checked(sections):
    form = dict(FORM, sections=sections)
    assert not form_enforces_actions(form)
    assert "enforce_actions" not in profile_from_form(form, "beekeeping_club_meeting", "s", "p")


def test_saved_custom_profiles_are_not_changed(tmp_path, monkeypatch):
    import json
    from meeting_core import profiles
    f = tmp_path / "profiles.json"
    monkeypatch.setattr(profiles, "PROFILES_FILE", f)
    mine = {"id": "beekeeping_club_meeting", "name": "BeeKeeping - Club Meeting", "builtin": False,
            "sections": BEE_CLUB, "system": "s", "prompt": "- [ ] x (Due: date if mentioned)\n{transcript}"}
    f.write_text(json.dumps([mine]))
    loaded = next(p for p in profiles.load_profiles() if p["id"] == mine["id"])
    assert loaded == mine
