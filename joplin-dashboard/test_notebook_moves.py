"""v2.3.7: settings follow notebooks that move between root and sub-notebook.

The bug: PapEasy was a root when settings.json first saw it and was later moved under 99 Past Engagements. Its
root entry stayed in settings["notebooks"], so the Settings sheet showed it twice: as a root with its own color and
again as a sub-notebook.
"""

import copy
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import joplin_dashboard as jd
import notebook_visibility as nv

jd.TASK_LOG = Path(tempfile.mkdtemp(prefix="dash-test-")) / "task_changes.jsonl"
jd.log.setLevel("WARNING")

PAST = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaa99"
PAPEASY = "dc84066f7d0843298044e3b9727a7c10"
WORK = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa1"

# PapEasy now sits under 99 Past Engagements.
FOLDERS = [
    {"id": WORK, "title": "Work", "parent_id": ""},
    {"id": PAST, "title": "99 Past Engagements", "parent_id": ""},
    {"id": PAPEASY, "title": "PapEasy", "parent_id": PAST},
    {"id": "pe-notes", "title": "Notes", "parent_id": PAPEASY},
]

# settings.json as it was: PapEasy saved as a root with its own color, and v2.3.6 also gave it a sub entry.
SETTINGS = {
    "notebooks": {
        WORK: {"enabled": True, "color": "#1D9E75", "label": "Work"},
        PAST: {"enabled": True, "color": "#D85A30", "label": "99 Past Engagements"},
        PAPEASY: {"enabled": False, "color": "#7F77DD", "label": "PapEasy"},
    },
    "subnotebooks": {
        PAPEASY: {"enabled": True, "label": "PapEasy", "path": "99 Past Engagements / PapEasy", "root": PAST},
    },
    "calendar_keywords": {PAPEASY: ["papeasy"]},
    "calendar_domains": {PAPEASY: ["papeasy.com"]},
}


def chains(folders=FOLDERS):
    return jd.folder_chains(folders)


def run_get_notebooks(settings, folders=FOLDERS):
    """get_notebooks against a temp settings.json; returns (notebooks, saved settings or None)."""
    with tempfile.TemporaryDirectory() as d:
        f = Path(d) / "settings.json"
        with mock.patch.object(jd, "SETTINGS_FILE", f):
            nbs = jd.get_notebooks(settings, folders)
            saved = json.loads(f.read_text()) if f.exists() else None
    return nbs, saved


class Demote(unittest.TestCase):
    def setUp(self):
        self.s = copy.deepcopy(SETTINGS)

    def test_papeasy_is_no_longer_a_root(self):
        nbs, saved = run_get_notebooks(self.s)
        self.assertNotIn(PAPEASY, saved["notebooks"])
        self.assertNotIn(PAPEASY, nbs)
        self.assertEqual(saved["subnotebooks"][PAPEASY]["root"], PAST)

    def test_existing_sub_entry_keeps_its_enabled_and_gets_former_color(self):
        nv.reconcile_root_moves(self.s, chains())
        sub = self.s["subnotebooks"][PAPEASY]
        self.assertTrue(sub["enabled"])  # the sub switch is what v2.3.6 used; the root's False does not win
        self.assertEqual(sub["former_color"], "#7F77DD")

    def test_no_sub_entry_takes_the_roots_enabled(self):
        del self.s["subnotebooks"][PAPEASY]
        self.assertTrue(nv.reconcile_root_moves(self.s, chains()))
        self.assertFalse(self.s["subnotebooks"][PAPEASY]["enabled"])
        self.assertEqual(self.s["subnotebooks"][PAPEASY]["former_color"], "#7F77DD")
        jd_saved = run_get_notebooks(self.s)[1]
        self.assertFalse(jd_saved["subnotebooks"][PAPEASY]["enabled"])
        self.assertEqual(jd_saved["subnotebooks"][PAPEASY]["path"], "99 Past Engagements / PapEasy")

    def test_no_subnotebooks_key_at_all(self):
        del self.s["subnotebooks"]
        nv.reconcile_root_moves(self.s, chains())
        self.assertFalse(self.s["subnotebooks"][PAPEASY]["enabled"])

    def test_calendar_matching_stays_in_settings(self):
        _, saved = run_get_notebooks(self.s)
        self.assertEqual(saved["calendar_keywords"], {PAPEASY: ["papeasy"]})
        self.assertEqual(saved["calendar_domains"], {PAPEASY: ["papeasy.com"]})

    def test_visibility_does_not_change(self):
        before = nv.enabled_folder_ids(copy.deepcopy(self.s), chains())
        run_get_notebooks(self.s)
        self.assertEqual(nv.enabled_folder_ids(self.s, chains()), before)

    def test_second_run_changes_nothing(self):
        run_get_notebooks(self.s)
        self.assertFalse(nv.reconcile_root_moves(self.s, chains()))
        _, saved = run_get_notebooks(self.s)
        self.assertIsNone(saved)  # nothing to save

    def test_same_title_root_elsewhere_does_not_take_its_color(self):
        # Without the move, reconcile_stale_notebooks would see PapEasy as a vanished root and copy it by title.
        folders = FOLDERS + [{"id": "other-papeasy", "title": "PapEasy", "parent_id": ""}]
        self.s["notebooks"]["other-papeasy"] = {"enabled": True, "color": "#E8A838", "label": "PapEasy"}
        _, saved = run_get_notebooks(self.s, folders)
        self.assertEqual(saved["notebooks"]["other-papeasy"]["color"], "#E8A838")
        self.assertNotIn(PAPEASY, saved["notebooks"])


class Promote(unittest.TestCase):
    FOLDERS = [
        {"id": WORK, "title": "Work", "parent_id": ""},
        {"id": "w-proj", "title": "Projects", "parent_id": ""},  # was under Work
        {"id": "w-old", "title": "Archive", "parent_id": "w-proj"},
    ]

    def settings(self, **sub):
        return {
            "notebooks": {WORK: {"enabled": True, "color": "#1D9E75", "label": "Work"}},
            "subnotebooks": {
                "w-proj": {"enabled": False, "label": "Projects", "path": "Work / Projects", "root": WORK, **sub},
                "w-old": {"enabled": False, "label": "Archive", "path": "Work / Projects / Archive", "root": WORK},
            },
        }

    def test_promoted_keeps_enabled_and_gets_a_color(self):
        s = self.settings()
        nbs, saved = run_get_notebooks(s, self.FOLDERS)
        root = saved["notebooks"]["w-proj"]
        self.assertFalse(root["enabled"])
        self.assertEqual(root["label"], "Projects")
        self.assertIn(root["color"], jd.DEFAULT_COLORS)
        self.assertNotEqual(root["color"], "#1D9E75")
        self.assertNotIn("w-proj", saved["subnotebooks"])
        self.assertFalse(nbs["w-proj"]["enabled"])
        # its child follows the new root and keeps its switch
        self.assertEqual(saved["subnotebooks"]["w-old"]["root"], "w-proj")
        self.assertFalse(saved["subnotebooks"]["w-old"]["enabled"])

    def test_promoted_gets_back_its_former_color(self):
        s = self.settings(former_color="#A26AB0")
        _, saved = run_get_notebooks(s, self.FOLDERS)
        self.assertEqual(saved["notebooks"]["w-proj"]["color"], "#A26AB0")

    def test_round_trip_demote_then_promote_keeps_color(self):
        s = {"notebooks": {WORK: {"enabled": True, "color": "#1D9E75", "label": "Work"},
                           "w-proj": {"enabled": True, "color": "#A26AB0", "label": "Projects"}}}
        under = [self.FOLDERS[0], {**self.FOLDERS[1], "parent_id": WORK}, self.FOLDERS[2]]
        run_get_notebooks(s, under)
        self.assertNotIn("w-proj", s["notebooks"])
        run_get_notebooks(s, self.FOLDERS)
        self.assertEqual(s["notebooks"]["w-proj"]["color"], "#A26AB0")
        self.assertNotIn("w-proj", s["subnotebooks"])

    def test_existing_root_entry_wins_over_the_sub_entry(self):
        s = self.settings()
        s["notebooks"]["w-proj"] = {"enabled": True, "color": "#E24B4A", "label": "Projects"}
        nv.reconcile_root_moves(s, jd.folder_chains(self.FOLDERS))
        self.assertEqual(s["notebooks"]["w-proj"], {"enabled": True, "color": "#E24B4A", "label": "Projects"})
        self.assertNotIn("w-proj", s["subnotebooks"])


class Deleted(unittest.TestCase):
    def test_deleted_entries_stay_in_settings(self):
        s = copy.deepcopy(SETTINGS)
        s["notebooks"]["gone"] = {"enabled": True, "color": "#E24B4A", "label": "Gone"}
        s["subnotebooks"]["gone-sub"] = {"enabled": False, "label": "X", "path": "Gone / X", "root": "gone"}
        self.assertFalse(nv.reconcile_root_moves({"notebooks": {"gone": dict(s["notebooks"]["gone"])}}, chains()))
        _, saved = run_get_notebooks(s)
        self.assertIn("gone", saved["notebooks"])
        self.assertIn("gone-sub", saved["subnotebooks"])

    def test_live_ids_leave_out_deleted_notebooks(self):
        live = nv.live_ids(chains())
        self.assertEqual(live, {"roots": sorted([WORK, PAST]), "subs": sorted([PAPEASY, "pe-notes"])})


class IdReassign(unittest.TestCase):
    """The existing migration: Joplin gives the same notebooks new IDs."""

    def test_root_config_moves_to_the_new_id(self):
        s = {"notebooks": {"old-work": {"enabled": False, "color": "#A26AB0", "label": "Work"}},
             "calendar_keywords": {"old-work": ["standup"]}}
        nbs, saved = run_get_notebooks(s, [{"id": WORK, "title": "Work", "parent_id": ""}])
        self.assertEqual(saved["notebooks"], {WORK: {"enabled": False, "color": "#A26AB0", "label": "Work"}})
        self.assertEqual(saved["calendar_keywords"], {WORK: ["standup"]})
        self.assertFalse(nbs[WORK]["enabled"])

    def test_reassign_and_demote_in_one_run(self):
        s = copy.deepcopy(SETTINGS)
        s["notebooks"]["old-work"] = s["notebooks"].pop(WORK)
        _, saved = run_get_notebooks(s)
        self.assertEqual(saved["notebooks"][WORK]["color"], "#1D9E75")
        self.assertNotIn("old-work", saved["notebooks"])
        self.assertNotIn(PAPEASY, saved["notebooks"])
        self.assertEqual(set(saved["notebooks"]), {WORK, PAST})


class SettingsApi(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.file = Path(self.tmp.name) / "settings.json"
        self.file.write_text(json.dumps(SETTINGS))
        self.patches = [mock.patch.object(jd, "SETTINGS_FILE", self.file),
                        mock.patch.object(jd, "DASHBOARD_KEY", "")]
        for p in self.patches:
            p.start()
        self.client = jd.app.test_client()

    def tearDown(self):
        for p in self.patches:
            p.stop()
        self.tmp.cleanup()

    def test_get_heals_settings_and_lists_live_ids(self):
        with mock.patch.object(jd, "joplin_snapshot", return_value={"folders": FOLDERS}):
            body = self.client.get("/api/settings").get_json()
        self.assertNotIn(PAPEASY, body["notebooks"])
        self.assertEqual(body["_live"], {"roots": sorted([WORK, PAST]), "subs": sorted([PAPEASY, "pe-notes"])})
        self.assertNotIn(PAPEASY, json.loads(self.file.read_text())["notebooks"])

    def test_get_without_joplin_has_no_live_list(self):
        with mock.patch.object(jd, "joplin_snapshot", side_effect=jd.requests.exceptions.ConnectionError()):
            body = self.client.get("/api/settings").get_json()
        self.assertIsNone(body["_live"])
        self.assertIn(PAPEASY, body["notebooks"])  # untouched when Joplin can't be read

    def test_post_does_not_save_the_live_list(self):
        body = copy.deepcopy(SETTINGS)
        body["_live"] = {"roots": [WORK], "subs": []}
        self.assertTrue(self.client.post("/api/settings", json=body).get_json()["ok"])
        self.assertNotIn("_live", json.loads(self.file.read_text()))


if __name__ == "__main__":
    unittest.main()
