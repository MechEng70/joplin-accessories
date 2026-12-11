"""Tests for joplin_common/views.py: routing, migration, file helpers."""

import json
import os
import stat
import tempfile
import unittest
from pathlib import Path

from joplin_common import views as v

FIX = json.loads((Path(__file__).parent / "fixtures" / "routing.json").read_text())
PARENTS = {nb["id"]: nb["parent_id"] for nb in FIX["notebooks"]}
TITLES = {nb["id"]: nb["title"] for nb in FIX["notebooks"]}


class RoutingFixtureTests(unittest.TestCase):
    def test_fixture_cases(self):
        for case in FIX["cases"]:
            eff = v.effective(v.normalize_views(case["views"]), PARENTS, TITLES)
            for nb, want in case["expect"].items():
                with self.subTest(case=case["name"], notebook=nb):
                    home, shown = v.route(nb, PARENTS, eff)
                    self.assertEqual(home, want["home"])
                    self.assertEqual(shown[1:], want["also"])

    def test_unknown_notebook_has_no_home(self):
        self.assertEqual(v.route("zz", PARENTS, {"fm": {"task_list": True}}), (None, []))

    def test_cycle_does_not_hang(self):
        self.assertEqual(v.chain_up("a", {"a": "b", "b": "a"}), ["a", "b"])


class NormalizeTests(unittest.TestCase):
    def test_flags_become_booleans_and_empty_entries_drop(self):
        out = v.normalize_views({"a1": {"task_list": 1, "kanban": True, "weekly": "yes"},
                                 "b2": {"include_subnotebooks": True}})
        self.assertEqual(out, {"a1": {"task_list": False, "kanban": True, "weekly": False,
                                      "include_subnotebooks": False}})

    def test_bad_shapes_raise(self):
        for raw in ([], "x", {"../etc": {"kanban": True}}, {"a": [True]}):
            with self.assertRaises(v.ViewsConfigError, msg=repr(raw)):
                v.normalize_views(raw)


class MigrationTests(unittest.TestCase):
    def test_every_root_not_excluded_gets_all_views(self):
        out = v.migrate_from_config(FIX["notebooks"], ["Personal"])
        self.assertEqual(sorted(out), ["fm", "op"])
        self.assertTrue(all(c == {"task_list": True, "kanban": True, "weekly": True,
                                  "include_subnotebooks": True} for c in out.values()))
        # Roots only: sub-notebook tasks roll into their root, as before.
        self.assertEqual(v.route("md", PARENTS, out), ("fm", ["fm"]))


class FileTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "task-sync-views.json"

    def tearDown(self):
        self.tmp.cleanup()

    def test_missing_file_is_none(self):
        self.assertIsNone(v.load_views(self.path))

    def test_save_is_atomic_group_readable_and_round_trips(self):
        conf = {"fm": {"task_list": True, "kanban": False, "weekly": False, "include_subnotebooks": True}}
        v.save_views(self.path, conf)
        self.assertEqual(v.load_views(self.path), conf)
        self.assertEqual(stat.S_IMODE(os.stat(self.path).st_mode), 0o640)
        self.assertEqual([p.name for p in Path(self.tmp.name).iterdir()], [self.path.name])

    def test_broken_file_raises_instead_of_reading_as_empty(self):
        for text in ("{not json", "[]", '{"a": 3}'):
            self.path.write_text(text)
            with self.assertRaises(v.ViewsConfigError, msg=text):
                v.load_views(self.path)

    def test_failed_save_leaves_the_old_file(self):
        v.save_views(self.path, {"fm": {"kanban": True}})
        with self.assertRaises(v.ViewsConfigError):
            v.save_views(self.path, {"../x": {"kanban": True}})
        self.assertEqual(list(v.load_views(self.path)), ["fm"])
        self.assertEqual(len(list(Path(self.tmp.name).iterdir())), 1)


if __name__ == "__main__":
    unittest.main()
