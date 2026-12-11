"""v2.3.8: each task carries its notebook path as IDs and titles, root first, for Tasks > Notebook subgroups and the
sub-notebook chips. Hidden sub-notebooks never reach the page."""

import tempfile
import unittest
from datetime import date
from pathlib import Path

import joplin_dashboard as jd

jd.TASK_LOG = Path(tempfile.mkdtemp(prefix="dash-test-")) / "task_changes.jsonl"
jd.log.setLevel("WARNING")

FOLDERS = [
    {"id": "teach", "title": "Teaching", "parent_id": ""},
    {"id": "msm", "title": "MSM - MSBT", "parent_id": "teach"},
    {"id": "msbt", "title": "MSBT", "parent_id": "msm"},
    {"id": "uga", "title": "UGA", "parent_id": "teach"},
    {"id": "slash", "title": "A / B", "parent_id": "teach"},
]
NOTES = [
    {"id": "n0", "title": "Root", "parent_id": "teach", "body": "- [ ] in root"},
    {"id": "n1", "title": "Deep", "parent_id": "msbt", "body": "- [ ] deep one"},
    {"id": "n2", "title": "UGA", "parent_id": "uga", "body": "- [ ] uga one"},
    {"id": "n3", "title": "Slash", "parent_id": "slash", "body": "- [ ] slash one"},
]
NBS = {"teach": {"name": "Teaching", "color": "#1D9E75"}}
TODAY = date(2026, 12, 10)


def build(enabled):
    return {t["title"]: t for t in jd.build_tasks(jd.extract_tasks(NOTES, FOLDERS), NBS, enabled, TODAY, set())}


class TaskPaths(unittest.TestCase):
    def test_ids_and_titles_root_first(self):
        out = build({"teach", "msm", "msbt", "uga", "slash"})
        self.assertEqual(out["deep one"]["notebook_path_ids"], ["teach", "msm", "msbt"])
        self.assertEqual(out["deep one"]["notebook_path_titles"], ["Teaching", "MSM - MSBT", "MSBT"])
        self.assertEqual(out["in root"]["notebook_path_ids"], ["teach"])
        self.assertEqual(out["in root"]["notebook_path_titles"], ["Teaching"])
        self.assertEqual(out["uga one"]["notebook_path_ids"], ["teach", "uga"])
        self.assertEqual(out["deep one"]["notebook_id"], "teach")  # root filter unchanged

    def test_titles_with_a_slash_stay_whole(self):
        out = build({"teach", "slash"})
        self.assertEqual(out["slash one"]["notebook_path_titles"], ["Teaching", "A / B"])

    def test_hidden_sub_notebook_never_reaches_the_page(self):
        out = build({"teach", "msbt", "uga"})  # MSM - MSBT switched off: MSBT below it is hidden too
        self.assertNotIn("deep one", out)
        self.assertIn("uga one", out)
        for t in out.values():
            self.assertNotIn("msm", t["notebook_path_ids"])


if __name__ == "__main__":
    unittest.main()
