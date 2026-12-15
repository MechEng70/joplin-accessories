"""
Tests for the pure text helpers in meeting_core.summarize.
Run: python3 -m pytest meeting-recorder/tests
"""
import pytest

from meeting_core.summarize import action_item_problems, split_title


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
    "- [ ] Send the catalog links (Owner: Jonathan)",
    "- [ ] Send samples to Kessel (Owner: Jason, due: 2027-01-09)",
    "- [ ] Define Phase 2 requirements by late January (Owner: Jason)",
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
])
def test_bad_action_items(line, problem):
    assert problem in action_item_problems(line)
