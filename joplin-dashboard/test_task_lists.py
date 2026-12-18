"""Settings > Task lists: the settings round trip, "Update lists now", and the nudge the dashboard
writes after every task write that reached Joplin (done, due, owner, undo, bulk, merge)."""

import json
import stat
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import joplin_dashboard as jd
from joplin_common import tasksync_settings as tss
from test_owner_assign import Base, BODY1, ORIGIN, TASKS
from test_owner_merge import M1, M2


class SharedCase(Base):
    """Base (fake Joplin, owner log) plus a temp /shared."""

    def setUp(self):
        super().setUp()
        self.shared = Path(tempfile.mkdtemp(prefix="dash-shared-"))
        p = mock.patch.object(jd, "SHARED_DIR", self.shared)
        p.start()
        self.addCleanup(p.stop)
        self.trigger = self.shared / "tasksync-now"
        self.settings = self.shared / "tasksync-settings.json"

    def nudged(self):
        had = self.trigger.exists()
        if had:
            self.trigger.unlink()
        return had


class NudgeOnWriteTests(SharedCase):
    def test_done_due_and_owner_each_nudge(self):
        for path, tid, text, kw in (
                ("/api/task/complete", "ccc333", "Test C", {}),
                ("/api/task/due", "bbb222", "Test B (due: 2026-12-09)", {"due": "2026-12-20"}),
                ("/api/task/owner", "aaa111", "Test A (Owner: Jason, due: 2026-12-08)", {"owner": "Laura"})):
            r = self.post(path, id=tid, source_note_id="n1", text=text, **kw)
            self.assertEqual(r.status_code, 200, path)
            self.assertTrue(self.nudged(), path)

    def test_undo_nudges_too(self):
        self.post("/api/task/complete", id="ccc333", source_note_id="n1", text="Test C", change_id="c-nudge-001")
        self.nudged()
        r = self.post("/api/task/revert", change_id="c-nudge-001")
        self.assertEqual(r.status_code, 200)
        self.assertTrue(self.nudged())

    def test_bulk_apply_nudges(self):
        pid = self.post("/api/owners/plan", assign_to="Laura", tasks=TASKS).get_json()["plan_id"]
        self.assertFalse(self.nudged())   # a plan writes nothing
        self.post("/api/owners/apply", plan_id=pid, note_id="n1")
        self.assertTrue(self.nudged())

    def test_merge_and_its_undo_nudge(self):
        self.joplin.notes["n1"]["body"] = M1
        self.joplin.notes["n2"]["body"] = M2
        snap = {"notes": [dict(v) for v in self.joplin.notes.values()], "folders": [], "fetched_at": None}
        p = mock.patch.object(jd, "joplin_snapshot", lambda force=False: snap)
        p.start()
        self.addCleanup(p.stop)
        pid = self.post("/api/owners/merge/plan", **{"from": ["Katie", "Katie P"], "to": "Katie Pitz"}).get_json()["plan_id"]
        self.assertFalse(self.nudged())
        self.post("/api/owners/apply", plan_id=pid, note_id="n1")
        self.assertTrue(self.nudged())
        self.post("/api/owners/undo", merge_id=pid, note_id="n1")
        self.assertTrue(self.nudged())

    def test_a_refused_write_does_not_nudge(self):
        self.joplin.notes["n1"]["body"] = BODY1.replace("Test C", "Test C edited")
        r = self.post("/api/task/complete", id="ccc333", source_note_id="n1", text="Test C")
        self.assertEqual(r.status_code, 409)
        self.assertFalse(self.nudged())

    def test_a_failed_joplin_write_does_not_nudge(self):
        with mock.patch.object(jd, "joplin_request", side_effect=[{"id": "n1", "body": BODY1}, RuntimeError("down")]):
            r = self.post("/api/task/complete", id="ccc333", source_note_id="n1", text="Test C")
        self.assertEqual(r.status_code, 502)
        self.assertFalse(self.nudged())

    def test_nudge_off_writes_no_trigger(self):
        tss.save_settings(self.settings, {"nudge_enabled": False})
        self.post("/api/task/complete", id="ccc333", source_note_id="n1", text="Test C")
        self.assertFalse(self.nudged())

    def test_a_waiting_manual_request_is_kept(self):
        self.trigger.write_text("manual\n")
        self.post("/api/task/complete", id="ccc333", source_note_id="n1", text="Test C")
        self.assertEqual(self.trigger.read_text(), "manual\n")

    def test_a_missing_shared_folder_never_fails_the_write(self):
        with mock.patch.object(jd, "SHARED_DIR", self.shared / "nope"):
            r = self.post("/api/task/complete", id="ccc333", source_note_id="n1", text="Test C")
        self.assertEqual(r.status_code, 200)


class SettingsEndpointTests(SharedCase):
    def setUp(self):
        super().setUp()
        p = mock.patch.object(jd, "DASHBOARD_KEY", "s3cret-key")
        p.start()
        self.addCleanup(p.stop)

    def login(self):
        self.c.get("/login?key=s3cret-key")

    def test_reading_and_saving_need_the_key(self):
        self.assertEqual(self.c.get("/api/task-sync/lists").status_code, 403)
        self.assertEqual(self.post("/api/task-sync/lists", interval_minutes=3).status_code, 403)
        self.assertEqual(self.post("/api/task-sync/update-now").status_code, 403)
        self.assertFalse(self.settings.exists() or self.trigger.exists())

    def test_defaults_when_no_file(self):
        self.login()
        d = self.c.get("/api/task-sync/lists").get_json()
        self.assertEqual(d["settings"], {"interval_minutes": 5, "nudge_enabled": True, "min_gap_seconds": 30,
                                         "quiet_minutes": 10})
        self.assertEqual(d["bounds"], {"interval_minutes": [1, 60], "min_gap_seconds": [10, 600],
                                       "quiet_minutes": [0, 120]})
        self.assertEqual((d["problems"], d["last"], d["pending"], d["shared"]), ([], None, False, True))

    def test_round_trip_and_the_file_task_sync_reads(self):
        self.login()
        want = {"interval_minutes": 12, "nudge_enabled": False, "min_gap_seconds": 90, "quiet_minutes": 0}
        r = self.post("/api/task-sync/lists", **want)
        self.assertEqual((r.status_code, r.get_json()["settings"]), (200, want))
        self.assertEqual(self.c.get("/api/task-sync/lists").get_json()["settings"], want)
        self.assertEqual(tss.load_settings(self.settings), (want, []))   # what Task Sync's loop would read
        self.assertEqual(stat.S_IMODE(self.settings.stat().st_mode), 0o640)

    def test_out_of_range_or_wrong_type_is_refused_and_nothing_is_written(self):
        self.login()
        for bad in ({"interval_minutes": 0}, {"interval_minutes": 61}, {"interval_minutes": "5"},
                    {"interval_minutes": True}, {"min_gap_seconds": 9}, {"min_gap_seconds": 601},
                    {"nudge_enabled": "yes"}, {"quiet_minutes": 121}, {"quiet_minutes": -1}):
            r = self.post("/api/task-sync/lists", **{**{"interval_minutes": 5}, **bad})
            self.assertEqual(r.status_code, 400, bad)
        self.assertFalse(self.settings.exists())

    def test_unknown_keys_are_dropped(self):
        self.login()
        r = self.post("/api/task-sync/lists", interval_minutes=7, evil="x")
        self.assertEqual(sorted(r.get_json()["settings"]), ["interval_minutes", "min_gap_seconds", "nudge_enabled",
                                                              "quiet_minutes"])
        self.assertNotIn("evil", self.settings.read_text())

    def test_bad_saved_file_is_shown_with_the_problems(self):
        self.login()
        self.settings.write_text(json.dumps({"interval_minutes": 500, "min_gap_seconds": 60}))
        d = self.c.get("/api/task-sync/lists").get_json()
        self.assertEqual(d["settings"], {"interval_minutes": 5, "nudge_enabled": True, "min_gap_seconds": 60,
                                         "quiet_minutes": 10})
        self.assertEqual(len(d["problems"]), 1)

    def test_no_shared_folder(self):
        self.login()
        with mock.patch.object(jd, "SHARED_DIR", self.shared / "nope"):
            self.assertEqual(self.post("/api/task-sync/lists", interval_minutes=5).status_code, 503)
            self.assertEqual(self.post("/api/task-sync/update-now").status_code, 503)
            self.assertFalse(self.c.get("/api/task-sync/lists").get_json()["shared"])

    def test_update_now_writes_the_manual_trigger(self):
        self.login()
        self.assertEqual(self.post("/api/task-sync/update-now").status_code, 200)
        self.assertEqual(self.trigger.read_text().strip(), "manual")
        self.assertTrue(self.c.get("/api/task-sync/lists").get_json()["pending"])

    def test_update_now_works_even_with_nudge_off(self):
        self.login()
        tss.save_settings(self.settings, {"nudge_enabled": False})
        self.assertEqual(self.post("/api/task-sync/update-now").status_code, 200)
        self.assertTrue(self.trigger.exists())

    def test_last_pass_is_cleaned(self):
        self.login()
        (self.shared / "last-tasksync.json").write_text(json.dumps(
            {"finished_at": "2026-12-14T12:27:25-05:00", "reason": "nudge", "ok": True, "notes_written": 3,
             "error": None, "secret": "x"}))
        d = self.c.get("/api/task-sync/lists").get_json()
        self.assertEqual(d["last"], {"finished_at": "2026-12-14T12:27:25-05:00", "reason": "nudge", "ok": True,
                                     "notes_written": 3, "error": None})

    def test_garbage_last_pass_reads_as_none(self):
        self.login()
        for junk in ("{broken", "[]", json.dumps({"finished_at": "not a time"})):
            (self.shared / "last-tasksync.json").write_text(junk)
            self.assertIsNone(self.c.get("/api/task-sync/lists").get_json()["last"], junk)

    def test_sync_status_accepts_the_tasksync_reason(self):
        (self.shared / "last-sync.json").write_text(json.dumps(
            {"finished_at": "2026-12-14T12:27:25-05:00", "reason": "tasksync", "ok": True}))
        self.assertEqual(jd.read_sync_status()["reason"], "tasksync")


if __name__ == "__main__":
    unittest.main()
