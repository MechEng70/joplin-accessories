"""
Tests for the pure text helpers in meeting_core.summarize.
Run: python3 -m pytest meeting-recorder/tests
"""
import pytest

from meeting_core.summarize import action_item_problems, action_section_problems, split_title


# split_title
def test_valid_title_line_is_parsed_and_stripped():
    title, body = split_title("TITLE: 2026-12-15 - Acme Medical - FDA 510(k) timeline\n\n**Date:** x")
    assert title == "2026-12-15 - Acme Medical - FDA 510(k) timeline"
    assert body == "**Date:** x"


def test_bold_title_form():
    title, body = split_title("**TITLE:** 2026-12-15 - Dana Lee - Design review\n\nbody")
    assert title == "2026-12-15 - Dana Lee - Design review"
    assert body == "body"


def test_missing_title_line_returns_none_and_keeps_body():
    text = "**Date:** 2026-12-15\n\n## Summary\nText"
    assert split_title(text) == (None, text)


def test_malformed_title_line_returns_none_and_is_stripped():
    title, body = split_title("TITLE: Acme meeting notes\n\n**Date:** x")
    assert title is None
    assert body == "**Date:** x"


def test_bad_date_returns_none():
    title, body = split_title("TITLE: 2026-13-45 - Acme - Topic here\n\nbody")
    assert title is None
    assert body == "body"


# action item format
@pytest.mark.parametrize("line", [
    "- [ ] Send samples to Kessel (Owner: Jason, due: 2027-01-09)",
    "- [ ] Send the catalog links (Owner: Jonathan, due: 2026-12-18)",
])
def test_good_action_items(line):
    assert action_item_problems(line) == []


@pytest.mark.parametrize("line, problem", [
    ("- [ ] Send samples; confirm size (Owner: Jason)", "semicolon"),
    ("- [ ] Send samples (Owner: Not identified)", "Not identified"),
    ("- [ ] Send samples (Owner: TBD)", "TBD"),
    ("- [ ] Send samples (Owner: Jason, due: 2027-13-45)", "bad date"),
    ("- [ ] Send samples (Owner: Jason, due: next week)", "format"),
    ("- [ ] Send samples", "format"),
    # v2.3: a checkbox needs a due date; undated items belong under Proposed.
    ("- [ ] Send the catalog links (Owner: Jonathan)", "format"),
    ("- [ ] Define Phase 2 requirements by late January (Owner: Jason)", "format"),
])
def test_bad_action_items(line, problem):
    assert problem in action_item_problems(line)


# a reply that skips the TITLE line (seen on a casual-conversation recording)
REFUSAL = (
    "The transcript contains only small talk about a made up documentary, with no meeting content.\n\n"
    "I cannot produce accurate structured meeting notes from this transcript."
)


def test_reply_that_opens_with_prose_has_no_title_and_is_kept_whole():
    title, body = split_title(REFUSAL)
    assert title is None
    assert body == REFUSAL


def test_prose_first_even_if_a_title_line_comes_later_is_not_a_title():
    text = "Here are your notes.\nTITLE: 2026-12-15 - Acme - Topic here\n\nbody"
    assert split_title(text) == (None, text)


def test_small_talk_title_is_accepted():
    title, _ = split_title("TITLE: 2026-12-15 - Unknown - Casual conversation\n\n**Date:** x")
    assert title == "2026-12-15 - Unknown - Casual conversation"


@pytest.mark.parametrize("who", ["Jason Glithero", "jason", "GLITHERO", "Jason's team", "Dana and Jason"])
def test_title_naming_the_user_is_rejected_and_stripped(who):
    title, body = split_title(f"TITLE: 2026-12-15 - {who} - Design review\n\nbody")
    assert title is None and body == "body"


@pytest.mark.parametrize("who", ["Jasonville Clinic", "Dana", "Dana, Sam", "Acme Medical"])
def test_title_with_other_names_is_accepted(who):
    assert split_title(f"TITLE: 2026-12-15 - {who} - Design review\n\nbody")[0] == f"2026-12-15 - {who} - Design review"


def test_the_user_can_appear_in_the_topic():
    assert split_title("TITLE: 2026-12-15 - Acme - Jason onboarding plan\n\nb")[0] is not None


# the Action Items section as a whole
NOTE = "## Summary\nx\n\n## Action Items\n{items}\n\n## Open Questions\n- q\n"


def test_action_section_none_is_fine():
    assert action_section_problems(NOTE.format(items="None")) == []


def test_action_section_with_good_items():
    items = "- [ ] Send the notes (Owner: Dana, due: 2026-12-19)\n- [ ] Book a room (Owner: Jason, due: 2026-12-18)"
    assert action_section_problems(NOTE.format(items=items)) == []


def test_action_section_flags_filler_and_mixed_none():
    assert action_section_problems(NOTE.format(items="- [ ] Think about it; later (Owner: Not identified)"))
    assert action_section_problems(NOTE.format(items="None\n- [ ] Send notes (Owner: Dana)"))
    assert action_section_problems(NOTE.format(items="Nothing was agreed"))


def test_action_section_missing_or_empty():
    assert action_section_problems("## Summary\nx") == ["no Action Items section"]
    assert action_section_problems(NOTE.format(items="")) == ["empty Action Items section"]
