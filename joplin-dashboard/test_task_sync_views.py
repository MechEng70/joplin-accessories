"""Settings > Joplin: 00 notes (Kanban): GET/POST /api/task-sync/views and the Task Sync status.

The views config itself (task-sync-views.json in /shared) is Task Sync's: see
joplin_common/views.py. These tests cover the dashboard's read/write endpoint.
"""

import json
import os
import stat
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import joplin_dashboard as jd
from joplin_common import views as tsv

FIX = json.loads((Path(__file__).parent / "joplin_common" / "fixtures" / "routing.json").read_text())
FOLDERS = [{"id": nb["id"], "title": nb["title"], "parent_id": nb["parent_id"]} for nb in FIX["notebooks"]]
ON = {"task_list": True, "kanban": True, "weekly": True, "include_subnotebooks": True}


class ViewsEndpointTests(unittest.TestCase):
    ORIGIN = {"Origin": "http://localhost"}

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.shared = Path(tmp.name)
        self.path = self.shared / "task-sync-views.json"
        snap = {"folders": FOLDERS, "notes": [], "at": 0, "fetched_at": None}
        for target in (mock.patch.object(jd, "SHARED_DIR", self.shared),
                       mock.patch.object(jd, "DASHBOARD_KEY", "s3cret-key"),
                       mock.patch.object(jd, "joplin_snapshot", return_value=snap)):
            target.start()
            self.addCleanup(target.stop)
        self.client = jd.app.test_client()

    def login(self):
        self.client.get("/login?key=s3cret-key")

    def get(self):
        resp = self.client.get("/api/task-sync/views")
        return resp.status_code, resp.get_json()

    def post(self, views):
        resp = self.client.post("/api/task-sync/views", json={"views": views}, headers=self.ORIGIN)
        return resp.status_code, resp.get_json()

    # -- reading ------------------------------------------------------------
    def test_needs_the_key_to_read(self):
        self.assertEqual(self.get()[0], 403)

    def test_tree_in_order_without_trash(self):
        self.login()
        code, body = self.get()
        self.assertEqual(code, 200)
        rows = [(r["id"], r["depth"]) for r in body["notebooks"]]
        self.assertEqual(rows, [("fm", 0), ("ae", 1), ("ar", 2), ("md", 2), ("op", 0), ("ds", 1), ("pe", 0)])
        self.assertEqual(body["notebooks"][3]["path"], "fractional MedTech / Active Engagements / medara")
        self.assertEqual((body["exists"], body["views"], body["shared"]), (False, {}, True))

    def test_reads_the_file_and_the_status(self):
        tsv.save_views(self.path, {"fm": ON})
        (self.shared / "task-sync-status.json").write_text(json.dumps(
            {"finished_at": "2026-12-10T21:00:00-05:00", "ok": True, "error": None,
             "next_run_at": "2026-12-10T21:15:00-05:00", "interval_seconds": 900}))
        self.login()
        body = self.get()[1]
        self.assertEqual((body["exists"], body["views"]), (True, {"fm": ON}))
        self.assertEqual(body["status"]["finished_at"], "2026-12-10T21:00:00-05:00")
        self.assertTrue(body["status"]["ok"])
        self.assertEqual(body["status"]["interval_seconds"], 900)

    def test_broken_file_is_reported_not_shown_as_empty(self):
        self.path.write_text("{broken")
        self.login()
        body = self.get()[1]
        self.assertTrue(body["exists"])
        self.assertIn("cannot read", body["error"])

    def test_missing_or_bad_status_is_not_available(self):
        self.login()
        self.assertEqual(self.get()[1]["status"], {"available": False})
        (self.shared / "task-sync-status.json").write_text('{"finished_at": "soon"}')
        self.assertEqual(self.get()[1]["status"], {"available": False})

    # -- writing ------------------------------------------------------------
    def test_needs_the_key_to_write(self):
        tsv.save_views(self.path, {"fm": ON})
        self.assertEqual(self.post({"op": ON})[0], 403)
        self.assertEqual(list(tsv.load_views(self.path)), ["fm"])

    def test_writes_atomically_clean_and_group_readable(self):
        tsv.save_views(self.path, {"fm": ON})
        self.login()
        code, body = self.post({"md": {"task_list": True, "kanban": "yes", "include_subnotebooks": True},
                                "ae": {"include_subnotebooks": True},       # no view: dropped
                                "gone": ON})                                 # not a live notebook: dropped
        self.assertEqual(code, 200)
        want = {"md": {"task_list": True, "kanban": False, "weekly": False, "include_subnotebooks": True}}
        self.assertEqual(body["views"], want)
        self.assertEqual(tsv.load_views(self.path), want)
        self.assertEqual(stat.S_IMODE(os.stat(self.path).st_mode), 0o640)
        self.assertEqual(sorted(p.name for p in self.shared.iterdir()), ["task-sync-views.json"])

    def test_refused_before_task_sync_has_written_the_file(self):
        self.login()
        code, body = self.post({"fm": ON})
        self.assertEqual(code, 409)
        self.assertFalse(self.path.exists())

    def test_bad_input_is_rejected_and_the_file_kept(self):
        tsv.save_views(self.path, {"fm": ON})
        self.login()
        for bad in ([], {"../x": ON}, {"fm": "on"}):
            self.assertEqual(self.post(bad)[0], 400, bad)
        resp = self.client.post("/api/task-sync/views", data="nope", headers=self.ORIGIN)
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(tsv.load_views(self.path), {"fm": ON})

    def test_no_shared_folder(self):
        self.login()
        with mock.patch.object(jd, "SHARED_DIR", self.shared / "missing"):
            self.assertEqual(self.post({"fm": ON})[0], 503)


if __name__ == "__main__":
    unittest.main()
