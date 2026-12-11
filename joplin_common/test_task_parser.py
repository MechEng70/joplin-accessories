"""Tests for the shared task-line parser (joplin_common/task_parser.py).

The same fixture (fixtures/task_lines.json) is read by the dashboard's and Task Sync's
own tests, through each tool's code path.
"""

import json
import unittest
from datetime import date
from pathlib import Path

from joplin_common import task_edit as te
from joplin_common import task_parser as tp

FIXTURE = json.loads((Path(__file__).parent / "fixtures" / "task_lines.json").read_text())["lines"]

HOME_ID = "0123456789abcdef0123456789abcdef"


class FixtureTests(unittest.TestCase):
    def test_lines_parse_as_the_fixture_says(self):
        for case in FIXTURE:
            with self.subTest(line=case["line"]):
                tasks = tp.parse_tasks(case["line"])
                self.assertEqual(len(tasks), 1)
                t = tasks[0]
                self.assertEqual((t["text"], t["checked"], t["tid"]),
                                 (case["text"], case["checked"], case["tid"]))
                self.assertEqual(tp.extract_owners(t["text"]), case["owners"])
                self.assertEqual(tp.extract_due(t["text"]), case["due"])
                self.assertEqual(tp._normalize_date(tp.extract_due(t["text"])), case["due_iso"])

    def test_extract_due_and_parse_due_agree_on_the_date(self):
        for case in FIXTURE:
            with self.subTest(line=case["line"]):
                d = te.parse_due(case["text"])[0]
                self.assertEqual(d.isoformat() if d else None, case["due_iso"])


class DueCommaTests(unittest.TestCase):
    def test_comma_inside_the_date_is_kept(self):
        self.assertEqual(tp.extract_due("A (Owner: Jason, due: May 14, 2026)"), "May 14, 2026")
        self.assertEqual(tp._normalize_date("May 14, 2026"), "2026-05-14")

    def test_value_ends_at_the_next_key_or_semicolon(self):
        self.assertEqual(tp.extract_due("A (due: May 14, 2026, owner: Bob)"), "May 14, 2026")
        self.assertEqual(tp.extract_due("A (Owner: Bob; Due: 2026-12-16)"), "2026-12-16")

    def test_placeholders_are_no_due(self):
        for v in ("Not specified", "not identified", "N/A", "TBD", "none."):
            self.assertEqual(tp.extract_due(f"A (Owner: Bob, due: {v})"), "", v)


class RollupSuffixTests(unittest.TestCase):
    def test_strips_the_suffix_in_every_form_the_editors_leave(self):
        for suffix in (f" _(from [Active Engagements](:/{HOME_ID}))_",
                       f" *(from [Active Engagements](:/{HOME_ID}))*",
                       f" (from [Active Engagements](:/{HOME_ID}))",
                       f" \\(from \\[Active Engagements\\](:/{HOME_ID})\\)"):
            with self.subTest(suffix=suffix):
                self.assertEqual(tp.strip_rollup_suffix("Do it (Owner: Bob, due: 2026-12-16)" + suffix),
                                 "Do it (Owner: Bob, due: 2026-12-16)")

    def test_leaves_other_text_alone(self):
        for text in ("Read (from the book)", "Ask (from [Bob](https://x.y))", "Link [a](:/abc)"):
            self.assertEqual(tp.strip_rollup_suffix(text), text)


if __name__ == "__main__":
    unittest.main()
