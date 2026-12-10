"""A settings.json saved before the redesign still works: it loads, is served, round-trips unknown keys,
and a damaged file falls back to defaults instead of crashing."""

import json
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import joplin_dashboard as jd
import tempfile as _tempfile
# Never write the task log next to the real settings.json during tests.
jd.TASK_LOG = Path(_tempfile.mkdtemp(prefix="dash-test-")) / "task_changes.jsonl"
jd.log.setLevel("WARNING")  # quiet the per-write INFO lines

FIXTURE = Path(__file__).parent / "jstests" / "fixtures" / "settings_pre_redesign.json"


class PreRedesignSettings(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.file = self.dir / "settings.json"
        shutil.copy(FIXTURE, self.file)
        self.patches = [mock.patch.object(jd, "SETTINGS_FILE", self.file),
                        mock.patch.object(jd, "BRANDING_DIR", self.dir / "branding"),
                        mock.patch.object(jd, "DASHBOARD_KEY", "")]
        for p in self.patches:
            p.start()
        self.client = jd.app.test_client()

    def tearDown(self):
        for p in self.patches:
            p.stop()
        self.tmp.cleanup()

    def test_loads_all_old_keys(self):
        s = jd.load_settings()
        self.assertEqual(s["branding"]["title"], "Team tasks")
        self.assertFalse(s["notebooks"]["aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa2"]["enabled"])
        self.assertEqual(s["hidden_owners"], ["Nobody"])
        self.assertEqual(jd.owner_aliases(s), {})

    def test_served_and_branding(self):
        self.assertEqual(self.client.get("/api/settings").get_json()["task_folder_pattern"], r"^\d{2} - ")
        b = self.client.get("/api/branding").get_json()
        self.assertEqual((b["title"], b["subtitle"]), ("Team tasks", "example.org"))

    def test_themes_offer_frost_and_no_orbit(self):
        ids = [t["id"] for t in self.client.get("/api/themes").get_json()["themes"]]
        self.assertIn("frost", ids)
        self.assertNotIn("orbit", ids)

    def test_save_keeps_branding_and_unknown_keys(self):
        old = json.loads(self.file.read_text())
        body = dict(old)
        body.pop("branding")
        body["notebooks"]["aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa1"]["color"] = "#112233"
        self.assertTrue(self.client.post("/api/settings", json=body).get_json()["ok"])
        new = json.loads(self.file.read_text())
        self.assertEqual(new["branding"], old["branding"])
        self.assertEqual(new["legacy_plan_view"], "week")
        self.assertEqual(new["notebooks"]["aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa1"]["color"], "#112233")

    def test_damaged_file_falls_back_to_defaults(self):
        for text in ("{not json", "[1, 2]", ""):
            self.file.write_text(text)
            self.assertEqual(jd.load_settings(), {"notebooks": {}}, text)
            self.assertEqual(self.client.get("/api/settings").status_code, 200)


class RefreshSetting(unittest.TestCase):
    """settings.json "refresh_seconds": default 300, 0 is off, bounded, junk falls back."""

    def test_default_and_values(self):
        r = jd.refresh_seconds
        self.assertEqual(r({}), 300)
        self.assertEqual(r({"refresh_seconds": 120}), 120)
        self.assertEqual(r({"refresh_seconds": 0}), 0)
        self.assertEqual(r({"refresh_seconds": 90.7}), 90)
        self.assertEqual(r({"refresh_seconds": 5}), 30)        # too fast: the floor
        self.assertEqual(r({"refresh_seconds": 99999}), 3600)   # too slow: the ceiling

    def test_unusable_values_are_the_default(self):
        for bad in ("60", None, True, False, -1, [], {}, float("nan")):
            self.assertEqual(jd.refresh_seconds({"refresh_seconds": bad}), 300, repr(bad))

    def test_sent_with_the_data_and_kept_when_settings_are_saved(self):
        import datetime as dt
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "settings.json"
            f.write_text(json.dumps({"notebooks": {}, "refresh_seconds": 90}))
            snap = {"notes": [], "folders": [], "fetched_at": dt.datetime.now(dt.timezone.utc)}
            with mock.patch.object(jd, "SETTINGS_FILE", f), mock.patch.object(jd, "joplin_snapshot", lambda force=False: snap), \
                    mock.patch.object(jd, "fetch_calendar", lambda *a, **k: {"today": [], "week_counts": {}, "week_events": {}}), \
                    mock.patch.object(jd, "done_snapshot_path", lambda: Path(d) / "done.json"), mock.patch.object(jd, "DASHBOARD_KEY", ""):
                c = jd.app.test_client()
                self.assertEqual(c.get("/api/data").get_json()["refresh_seconds"], 90)
                body = c.get("/api/settings").get_json()
                self.assertEqual(body["refresh_seconds"], 90)                 # the notebook editor round-trips it
                c.post("/api/settings", json=body, headers={"Origin": "http://localhost"})
                self.assertEqual(json.loads(f.read_text())["refresh_seconds"], 90)
                f.write_text(json.dumps({"notebooks": {}}))
                self.assertEqual(c.get("/api/data").get_json()["refresh_seconds"], 300)


if __name__ == "__main__":
    unittest.main()
