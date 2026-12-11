"""Notebook visibility: Trash-only hard exclusion, path-based GUI toggles, settings.json migration."""

import copy
import json
import re
import shutil
import tempfile
import unittest
from datetime import date, datetime, timezone
from pathlib import Path
from unittest import mock

import joplin_dashboard as jd
import notebook_visibility as nv

jd.TASK_LOG = Path(tempfile.mkdtemp(prefix="dash-test-")) / "task_changes.jsonl"
jd.log.setLevel("WARNING")

HERE = Path(__file__).parent
FIXTURE = HERE / "jstests" / "fixtures" / "settings_pre_redesign.json"

# Roots: Work (a1 in the fixture), Personal (a2 in the fixture, saved as disabled there), Trash.
FOLDERS = [
    {"id": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa1", "title": "Work", "parent_id": ""},
    {"id": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa2", "title": "Personal", "parent_id": ""},
    {"id": "trash", "title": "Trash", "parent_id": ""},
    {"id": "w-proj", "title": "Projects", "parent_id": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa1"},
    {"id": "w-old", "title": "Archive", "parent_id": "w-proj"},
    {"id": "p-health", "title": "Health", "parent_id": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa2"},
    {"id": "p-dent", "title": "Dentist", "parent_id": "p-health"},
    {"id": "p-fin", "title": "Finance", "parent_id": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa2"},
    {"id": "p-home", "title": "Home", "parent_id": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa2"},
]
W, P = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa1", "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa2"


def chains(folders=FOLDERS):
    return jd.folder_chains(folders)


class TrashOnlyDefault(unittest.TestCase):
    def test_unset_env_means_trash_only(self):
        self.assertEqual(nv.parse_excluded(None), {"Trash"})

    def test_dashboard_no_longer_borrows_task_syncs_list(self):
        src = (HERE / "joplin_dashboard.py").read_text()
        self.assertNotIn("EXCLUDED_ROOT_NOTEBOOKS", src)
        self.assertNotIn("Personal", nv.DEFAULT_EXCLUDED_NOTEBOOKS)

    def test_env_override_still_works(self):
        self.assertEqual(nv.parse_excluded(" Personal , Trash,"), {"Personal", "Trash"})
        self.assertEqual(nv.parse_excluded(""), set())

    def test_personal_tasks_are_read_trash_tasks_are_not(self):
        notes = [{"id": "n1", "title": "Groceries", "body": "- [ ] milk", "parent_id": "p-home"},
                 {"id": "n2", "title": "Old", "body": "- [ ] gone", "parent_id": "trash"}]
        with mock.patch.object(jd, "EXCLUDED_NOTEBOOKS", nv.parse_excluded(None)):
            tasks = jd.extract_tasks(notes, FOLDERS)
        self.assertEqual([t["text"] for t in tasks], ["milk"])
        self.assertEqual(tasks[0]["path_ids"], [P, "p-home"])

    def test_env_documented(self):
        self.assertIn("EXCLUDED_NOTEBOOKS", (HERE / ".env.example").read_text())
        self.assertIn("EXCLUDED_NOTEBOOKS", (HERE / "docs" / "DEPLOY.md").read_text())


class DefaultEnabled(unittest.TestCase):
    def test_health_and_finance_under_personal_start_off(self):
        self.assertFalse(nv.default_enabled(["Personal", "Health"]))
        self.assertFalse(nv.default_enabled(["Personal", "Health", "Dentist"]))
        self.assertFalse(nv.default_enabled(["personal", "FINANCE"]))
        self.assertTrue(nv.default_enabled(["Personal", "Home"]))
        self.assertTrue(nv.default_enabled(["Personal", "Healthcare"]))
        self.assertTrue(nv.default_enabled(["Work", "Health"]))


class PathFilter(unittest.TestCase):
    def task(self, *ids):
        return {"root_id": ids[0] if ids else "", "path_ids": list(ids)}

    def test_every_notebook_on_the_path_must_be_on(self):
        on = {"r", "a", "b"}
        self.assertTrue(nv.is_visible(self.task("r", "a", "b"), on))
        self.assertFalse(nv.is_visible(self.task("r", "a", "b"), {"r", "b"}))  # middle off
        self.assertFalse(nv.is_visible(self.task("r", "a"), {"a"}))           # root off, sub on
        self.assertFalse(nv.is_visible(self.task("r", "a"), {"r"}))           # sub off
        self.assertTrue(nv.is_visible(self.task("r"), {"r"}))                 # task in the root itself
        self.assertFalse(nv.is_visible(self.task(), on))                      # no notebook

    def test_old_task_dicts_fall_back_to_root(self):
        self.assertTrue(nv.is_visible({"root_id": "r"}, {"r"}))
        self.assertFalse(nv.is_visible({"root_id": "r"}, set()))

    def test_enabled_ids_from_settings(self):
        s = {"notebooks": {W: {"enabled": True}, P: {"enabled": True}},
             "subnotebooks": {"w-proj": {"enabled": False}}}
        ids = nv.enabled_folder_ids(s, chains())
        self.assertIn(W, ids)
        self.assertNotIn("w-proj", ids)
        self.assertIn("w-old", ids)          # its own flag is on (default), but its parent is off:
        self.assertFalse(nv.is_visible({"path_ids": [W, "w-proj", "w-old"]}, ids))
        self.assertNotIn("p-health", ids)    # no entry yet: default rule
        self.assertIn("p-home", ids)


class Migration(unittest.TestCase):
    def setUp(self):
        self.settings = json.loads(FIXTURE.read_text())
        self.before = copy.deepcopy(self.settings)

    def test_old_settings_gain_subnotebooks_and_keep_everything_else(self):
        self.assertTrue(nv.sync_subnotebooks(self.settings, chains()))
        subs = self.settings["subnotebooks"]
        self.assertEqual(set(subs), {"w-proj", "w-old", "p-health", "p-dent", "p-fin", "p-home"})
        self.assertEqual({k: v["enabled"] for k, v in subs.items()},
                         {"w-proj": True, "w-old": True, "p-health": False, "p-dent": False,
                          "p-fin": False, "p-home": True})
        self.assertEqual(subs["p-dent"], {"enabled": False, "label": "Dentist",
                                          "path": "Personal / Health / Dentist", "root": P})
        for k in self.before:
            self.assertEqual(self.settings[k], self.before[k], k)  # colors, root flags, calendar maps, unknown keys

    def test_second_run_changes_nothing(self):
        nv.sync_subnotebooks(self.settings, chains())
        snap = copy.deepcopy(self.settings)
        self.assertFalse(nv.sync_subnotebooks(self.settings, chains()))
        self.assertEqual(self.settings, snap)

    def test_user_choice_survives_and_follows_a_rename(self):
        nv.sync_subnotebooks(self.settings, chains())
        self.settings["subnotebooks"]["p-health"]["enabled"] = True
        self.settings["subnotebooks"]["w-proj"]["enabled"] = False
        renamed = [dict(f, title="Clients") if f["id"] == "w-proj" else f for f in FOLDERS]
        self.assertTrue(nv.sync_subnotebooks(self.settings, chains(renamed)))
        subs = self.settings["subnotebooks"]
        self.assertTrue(subs["p-health"]["enabled"])
        self.assertFalse(subs["w-proj"]["enabled"])
        self.assertEqual(subs["w-old"]["path"], "Work / Clients / Archive")

    def test_new_ids_after_resync_keep_flags_by_path(self):
        nv.sync_subnotebooks(self.settings, chains())
        self.settings["subnotebooks"]["p-home"]["enabled"] = False
        moved = [dict(f, id="p-home-2") if f["id"] == "p-home" else f for f in FOLDERS]
        nv.sync_subnotebooks(self.settings, chains(moved))
        subs = self.settings["subnotebooks"]
        self.assertNotIn("p-home", subs)
        self.assertFalse(subs["p-home-2"]["enabled"])

    def test_bad_subnotebooks_value_is_rebuilt(self):
        self.settings["subnotebooks"] = ["junk"]
        nv.sync_subnotebooks(self.settings, chains())
        self.assertIsInstance(self.settings["subnotebooks"], dict)
        self.settings["subnotebooks"]["p-fin"]["enabled"] = "yes"
        nv.sync_subnotebooks(self.settings, chains())
        self.assertFalse(self.settings["subnotebooks"]["p-fin"]["enabled"])

    def test_get_notebooks_saves_the_migration_and_keeps_colors(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "settings.json"
            shutil.copy(FIXTURE, f)
            with mock.patch.object(jd, "SETTINGS_FILE", f):
                nbs = jd.get_notebooks(jd.load_settings(), FOLDERS)
                saved = json.loads(f.read_text())
        self.assertEqual(saved["notebooks"][W]["color"], "#336699")
        self.assertEqual(saved["notebooks"][P]["color"], "#996633")
        self.assertFalse(saved["notebooks"][P]["enabled"])
        self.assertEqual(saved["calendar_keywords"], self.before["calendar_keywords"])
        self.assertFalse(saved["subnotebooks"]["p-health"]["enabled"])
        self.assertEqual(set(nbs), {W, P, "trash"})  # roots only; sub-notebooks are not colored


class DashboardUsesThePathRule(unittest.TestCase):
    """End to end through build_dashboard and the merge scope, with a fake snapshot."""

    NOTES = [
        {"id": "n1", "title": "Plan", "parent_id": "w-proj", "is_todo": 0,
         "body": "- [ ] Ship it (Owner: Katie, due: 2026-12-10) <!-- tid:aaa111 -->"},
        {"id": "n2", "title": "Groceries", "parent_id": "p-home", "is_todo": 0,
         "body": "- [ ] Buy milk (Owner: Jason, due: 2026-12-10) <!-- tid:bbb222 -->"},
        {"id": "n3", "title": "Checkup", "parent_id": "p-dent", "is_todo": 0,
         "body": "- [ ] Book cleaning (Owner: Doctor Who, due: 2026-12-10) <!-- tid:ccc333 -->"},
        {"id": "n4", "title": "Taxes", "parent_id": "p-fin", "is_todo": 0,
         "body": "- [ ] File return (Owner: Accountant, due: 2026-12-10) <!-- tid:ddd444 -->"},
    ]

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.file = Path(self.tmp.name) / "settings.json"
        s = json.loads(FIXTURE.read_text())
        s["notebooks"][P]["enabled"] = True  # Personal switched on in the GUI
        self.file.write_text(json.dumps(s))
        snap = {"notes": self.NOTES, "folders": FOLDERS,
                "fetched_at": datetime(2026, 12, 10, 15, 0, tzinfo=timezone.utc)}
        for p in (mock.patch.object(jd, "SETTINGS_FILE", self.file),
                  mock.patch.object(jd, "EXCLUDED_NOTEBOOKS", {"Trash"}),
                  mock.patch.object(jd, "joplin_snapshot", lambda force=False: snap),
                  mock.patch.object(jd, "fetch_calendar", lambda *a, **k: []),
                  mock.patch.object(jd, "local_today", lambda: date(2026, 12, 10))):
            p.start()
            self.addCleanup(p.stop)

    def shown(self):
        d = jd.build_dashboard()
        return d, sorted(t["title"] for t in d["tasks"])

    def test_health_and_finance_hidden_by_default_rest_of_personal_shown(self):
        d, titles = self.shown()
        self.assertEqual(titles, ["Buy milk", "Ship it"])
        self.assertEqual(sorted(t["title"] for t in d["todos_today"]), ["Buy milk", "Ship it"])
        self.assertNotIn("Doctor Who", d["owner_stats"])
        self.assertNotIn("Accountant", d["owner_stats"])

    def test_switching_a_sub_notebook_on_and_its_parent_off(self):
        self.shown()  # migrates
        s = json.loads(self.file.read_text())
        s["subnotebooks"]["p-dent"]["enabled"] = True  # Dentist on, but Health still off
        s["subnotebooks"]["w-proj"]["enabled"] = False
        self.file.write_text(json.dumps(s))
        self.assertEqual(self.shown()[1], ["Buy milk"])
        s["subnotebooks"]["p-health"]["enabled"] = True
        self.file.write_text(json.dumps(s))
        self.assertEqual(self.shown()[1], ["Book cleaning", "Buy milk"])

    def test_root_off_hides_its_subs(self):
        s = json.loads(self.file.read_text())
        s["notebooks"][P]["enabled"] = False
        self.file.write_text(json.dumps(s))
        self.assertEqual(self.shown()[1], ["Ship it"])

    def test_merge_scope_follows_the_toggles(self):
        snap = jd.joplin_snapshot()
        ids = [n["id"] for n, _, _ in jd._scope_notes(snap)]
        self.assertEqual(ids, ["n1", "n2"])


class DockerfileCopiesModules(unittest.TestCase):
    def test_every_local_import_is_copied(self):
        src = (HERE / "joplin_dashboard.py").read_text()
        mods = set(re.findall(r"^import (\w+)", src, re.M)) | set(re.findall(r"^from (\w+) import", src, re.M))
        local = {m for m in mods if (HERE / f"{m}.py").exists()}
        lines = (HERE / "Dockerfile").read_text().splitlines()
        copy_line = next(l for l in lines if "joplin_dashboard.py" in l)
        for m in sorted(local):
            self.assertIn(f"joplin-dashboard/{m}.py", copy_line, m)
        self.assertIn("notebook_visibility", local)

    def test_shared_package_is_copied(self):
        src = (HERE / "joplin_dashboard.py").read_text()
        self.assertIn("from joplin_common import", src)
        lines = (HERE / "Dockerfile").read_text().splitlines()
        self.assertIn("COPY joplin_common/*.py ./joplin_common/", lines)

    def test_build_context_is_the_repo_root(self):
        root = HERE.parent
        ignore = (root / ".dockerignore").read_text().splitlines()
        for keep in ("!joplin-dashboard/", "!joplin_common/"):
            self.assertIn(keep, ignore)
        for secret in ("**/.env", "**/settings.json", "**/*.jsonl"):
            self.assertIn(secret, ignore)
        self.assertFalse((HERE / ".dockerignore").exists(), "a .dockerignore here is ignored by the root-context build")


if __name__ == "__main__":
    unittest.main()
