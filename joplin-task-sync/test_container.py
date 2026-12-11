"""Task Sync as a server loop: env paths, SQLITE_BUSY retry, --loop, status file.

Run: python3 -m unittest  (from joplin-task-sync/)
"""

import json
import logging
import os
import stat
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import requests

import joplin_task_sync as jts
from fake_joplin import FakeJoplin

logging.disable(logging.CRITICAL)
HERE = Path(__file__).parent


class FakeResponse:
    def __init__(self, status: int, text: str = "", payload=None):
        self.status_code, self.text, self._payload = status, text, payload

    def json(self):
        return self._payload

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(f"{self.status_code} {self.text}", response=self)


class FakeSession:
    def __init__(self, answers):
        self.answers, self.calls = list(answers), []
        self.headers = {}

    def request(self, method, url, **kw):
        self.calls.append((method, url))
        a = self.answers.pop(0)
        if isinstance(a, Exception):
            raise a
        return a


class RetryTests(unittest.TestCase):
    def client(self, answers):
        c = jts.JoplinClient("http://joplin:80", "tok")
        c.session = FakeSession(answers)
        return c

    @mock.patch("joplin_task_sync.time.sleep")
    def test_busy_database_is_retried_then_succeeds(self, sleep):
        c = self.client([FakeResponse(500, "Error: SQLITE_BUSY: database is locked"),
                         FakeResponse(500, "database is locked"),
                         FakeResponse(200, payload={"id": "n1", "body": "x"})])
        self.assertEqual(c.get_note("n1")["id"], "n1")
        self.assertEqual([a.args[0] for a in sleep.call_args_list], [0.5, 1])

    @mock.patch("joplin_task_sync.time.sleep")
    def test_busy_on_a_write_is_retried(self, sleep):
        c = self.client([requests.ConnectionError("SQLITE_BUSY"), FakeResponse(200)])
        c.update_note("n1", "body")
        self.assertEqual(len(c.session.calls), 2)
        self.assertEqual(c.session.calls[0][0], "PUT")

    @mock.patch("joplin_task_sync.time.sleep")
    def test_gives_up_after_the_last_delay(self, sleep):
        c = self.client([FakeResponse(500, "SQLITE_BUSY")] * 4)
        with self.assertRaises(requests.HTTPError):
            c.get_note("n1")
        self.assertEqual(len(c.session.calls), 4)

    @mock.patch("joplin_task_sync.time.sleep")
    def test_other_errors_are_not_retried(self, sleep):
        c = self.client([FakeResponse(404, "Not found")])
        with self.assertRaises(requests.HTTPError):
            c.get_note("n1")
        sleep.assert_not_called()


class EnvTests(unittest.TestCase):
    def test_paths_and_url_come_from_the_environment(self):
        env = {**os.environ, "TASK_SYNC_DATA": "/data", "JOPLIN_URL": "http://joplin:80",
               "TASK_SYNC_VIEWS_FILE": "/shared/task-sync-views.json",
               "TASK_SYNC_STATUS_FILE": "/shared/task-sync-status.json"}
        out = subprocess.run(
            [sys.executable, "-c",
             "import joplin_task_sync as j; print(j.STATE_DIR, j.STATE_FILE, j.JOPLIN_BASE_URL, "
             "j.views_path(), j.status_path())"],
            cwd=HERE, env=env, capture_output=True, text=True, check=True).stdout.split()
        self.assertEqual(out, ["/data", "/data/state.json", "http://joplin:80",
                               "/shared/task-sync-views.json", "/shared/task-sync-status.json"])

    def test_loop_refuses_one_off_options(self):
        for extra in (["--dry-run"], ["--reset"], ["--once"]):
            with self.assertRaises(SystemExit), mock.patch("sys.stderr"):
                jts.main(["--loop", *extra])


class PassCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        d = Path(self.tmp.name)
        self._saved = {k: getattr(jts, k) for k in ("STATE_DIR", "STATE_FILE", "LOG_FILE", "CONFIG_FILE",
                                                     "CONFLICTS_FILE", "VIEWS_FILE", "STATUS_FILE")}
        jts.STATE_DIR = d
        jts.STATE_FILE = d / "state.json"
        jts.LOG_FILE = d / "sync.log"
        jts.CONFIG_FILE = d / "config.json"
        jts.CONFLICTS_FILE = d / "conflicts.log"
        jts.VIEWS_FILE = None
        jts.STATUS_FILE = d / "shared" / "task-sync-status.json"
        (d / "shared").mkdir()
        jts.CONFIG_FILE.write_text(json.dumps({"excluded_notebooks": []}))
        self.j = FakeJoplin()
        self.j.add("Note", "- [ ] Do it (Owner: Jason)\n")
        self.args = SimpleNamespace(dry_run=False, reset=False, full_reset=False, note_id=None)
        p = mock.patch("joplin_task_sync.connect_joplin", return_value=self.j)
        p.start()
        self.addCleanup(p.stop)

    def tearDown(self):
        for k, v in self._saved.items():
            setattr(jts, k, v)
        self.tmp.cleanup()

    def status(self) -> dict:
        return json.loads(jts.STATUS_FILE.read_text())


class StatusTests(PassCase):
    def test_a_pass_writes_a_group_readable_status(self):
        self.assertTrue(jts.run_once(self.args, "tok", 900))   # migration pass: no source writes
        self.assertTrue(jts.run_once(self.args, "tok", 900))   # injects the tid, builds the lists
        s = self.status()
        self.assertTrue(s["ok"])
        self.assertIsNone(s["error"])
        self.assertEqual(s["interval_seconds"], 900)
        self.assertGreater(s["notes_written"], 0)
        self.assertLessEqual(s["started_at"], s["finished_at"])
        self.assertEqual(stat.S_IMODE(os.stat(jts.STATUS_FILE).st_mode), 0o640)
        self.assertEqual(s["source_writes"], 1)
        self.assertTrue(jts.STATE_FILE.exists())
        self.assertTrue(list((jts.STATE_DIR / "backups").glob("state-*.json")))

    def test_dry_run_writes_no_status_and_no_state(self):
        self.args.dry_run = True
        with mock.patch("builtins.print"):
            self.assertTrue(jts.run_once(self.args, "tok"))
        self.assertFalse(jts.STATUS_FILE.exists())
        self.assertFalse(jts.STATE_FILE.exists())

    def test_broken_views_file_fails_the_pass_and_says_why(self):
        (jts.STATE_DIR / "task-sync-views.json").write_text("{broken")
        self.assertFalse(jts.run_once(self.args, "tok"))
        s = self.status()
        self.assertFalse(s["ok"])
        self.assertIn("views config", s["error"])
        self.assertEqual(self.j.writes, [])

    def test_unreachable_joplin_is_reported(self):
        with mock.patch("joplin_task_sync.connect_joplin", return_value=None):
            self.assertFalse(jts.run_once(self.args, "tok"))
        self.assertEqual(self.status()["error"], "cannot reach Joplin")

    def test_error_text_is_redacted(self):
        with mock.patch("joplin_task_sync.run_sync",
                        side_effect=RuntimeError("GET http://joplin/notes?token=secret123 failed")):
            self.assertFalse(jts.run_once(self.args, "tok"))
        self.assertNotIn("secret123", self.status()["error"])


class LoopTests(PassCase):
    def test_loop_runs_passes_until_stopped(self):
        stop = threading.Event()
        calls = []
        real = jts.run_once

        def counted(args, token, interval=None):
            calls.append(interval)
            ok = real(args, token, interval)
            if len(calls) == 2:
                stop.set()
            return ok

        with mock.patch("joplin_task_sync.run_once", side_effect=counted), \
                mock.patch.object(stop, "wait", side_effect=lambda t: stop.is_set()):
            jts.run_loop(self.args, "tok", 900, stop)
        self.assertEqual(calls, [900, 900])
        self.assertTrue(self.status()["ok"])

    def test_a_failing_pass_does_not_end_the_loop(self):
        stop = threading.Event()
        n = {"i": 0}

        def flaky(args, token, interval=None):
            n["i"] += 1
            if n["i"] == 1:
                raise RuntimeError("boom")
            stop.set()
            return True

        with mock.patch("joplin_task_sync.run_once", side_effect=flaky), \
                mock.patch.object(stop, "wait", return_value=False):
            jts.run_loop(self.args, "tok", 900, stop)
        self.assertEqual(n["i"], 2)


class DockerfileTests(unittest.TestCase):
    def test_image_copies_the_script_and_the_shared_package(self):
        lines = (HERE / "Dockerfile").read_text().splitlines()
        self.assertIn("COPY joplin-task-sync/joplin_task_sync.py ./", lines)
        self.assertIn("COPY joplin_common/*.py ./joplin_common/", lines)
        self.assertTrue(any("--loop" in l for l in lines if l.startswith("CMD")))
        self.assertIn("USER app", lines)


if __name__ == "__main__":
    unittest.main()
