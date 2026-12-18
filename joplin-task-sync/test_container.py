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
from datetime import datetime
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
        with self.assertRaises(jts.NoteUnreadable):     # 5xx: the note's state is unknown
            c.get_note("n1")
        self.assertEqual(len(c.session.calls), 4)

    @mock.patch("joplin_task_sync.time.sleep")
    def test_other_errors_are_not_retried(self, sleep):
        c = self.client([FakeResponse(404, "Not found")])
        with self.assertRaises(jts.NoteNotFound):
            c.get_note("n1")
        sleep.assert_not_called()


class FailureKindTests(unittest.TestCase):
    """Regression (2026-12-16): a dropped connection read as "note gone" closed 117 tasks on
    2026-09-08. The client now tells deleted (404) from unknown (5xx) from unreachable."""

    def client(self, answers):
        c = jts.JoplinClient("http://joplin:80", "tok")
        c.session = FakeSession(answers)
        return c

    def test_404_is_note_not_found(self):
        with self.assertRaises(jts.NoteNotFound):
            self.client([FakeResponse(404, "Not Found")]).get_note("n1")

    def test_5xx_is_note_unreadable(self):
        with self.assertRaises(jts.NoteUnreadable):
            self.client([FakeResponse(502, "Bad gateway")]).get_note("n1")

    def test_token_refused_is_unreachable(self):
        with self.assertRaises(jts.JoplinUnreachable):
            self.client([FakeResponse(403, "Forbidden")]).get_note("n1")

    @mock.patch("joplin_task_sync.time.sleep")
    def test_connection_reset_and_timeout_are_unreachable(self, sleep):
        for err in (requests.ConnectionError("Connection reset by peer"), requests.Timeout("read timed out")):
            with self.subTest(err=err):
                with self.assertRaises(jts.JoplinUnreachable):
                    self.client([err]).get_note("n1")
                with self.assertRaises(jts.JoplinUnreachable):
                    self.client([err]).update_note("n1", "x")
                with self.assertRaises(jts.JoplinUnreachable):
                    self.client([err]).get_all_notes()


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
        # Notes here are made "now": no quiet period unless a test asks for one (T40).
        (d / "tasksync-settings.json").write_text(json.dumps({"quiet_minutes": 0}))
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


SETTINGS = {"interval_minutes": 5, "nudge_enabled": True, "min_gap_seconds": 30}


class FakeClock:
    """A clock the loop's stop.wait advances, so a test runs minutes of loop in no time."""

    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


class LoopCase(PassCase):
    def setUp(self):
        super().setUp()
        d = jts.STATE_DIR
        self.env = mock.patch.dict(os.environ, {
            "TASK_SYNC_SETTINGS_FILE": str(d / "tasksync-settings.json"),
            "TASK_SYNC_TRIGGER_FILE": str(d / "tasksync-now"),
            "TASK_SYNC_LAST_FILE": str(d / "last-tasksync.json"),
            "TASK_SYNC_SYNC_TRIGGER_FILE": str(d / "sync-now")})
        self.env.start()
        self.addCleanup(self.env.stop)
        self.settings, self.trigger = d / "tasksync-settings.json", d / "tasksync-now"
        self.last, self.sync_trigger = d / "last-tasksync.json", d / "sync-now"
        self.clock, self.stop, self.passes = FakeClock(), threading.Event(), []

    def put_settings(self, **kw):
        self.settings.write_text(json.dumps({**SETTINGS, **kw}))

    def loop(self, ticks, on_tick=None, tick=5, notes=0, ok=True):
        """Run the loop for `ticks` ticks of fake time. on_tick(i, loop_now) may touch files."""
        n = {"i": 0}

        def fake_wait(t):
            n["i"] += 1
            self.clock.now += t
            if on_tick:
                on_tick(n["i"], self.clock.now)
            if n["i"] >= ticks:
                self.stop.set()
            return self.stop.is_set()

        def fake_once(args, token, interval=None, report=None):
            self.passes.append((self.clock.now, interval))
            self.clock.now += 1   # a pass takes about a second
            if report is not None:
                report.update(ok=ok, error=None if ok else "boom", notes_written=notes)
            return ok

        with mock.patch("joplin_task_sync.run_once", side_effect=fake_once), \
                mock.patch.object(self.stop, "wait", side_effect=fake_wait):
            jts.run_loop(self.args, "tok", self.stop, tick=tick, clock=self.clock)

    def times(self):
        return [round(t - 1000) for t, _ in self.passes]


class LoopTests(LoopCase):
    def test_first_pass_runs_at_once_then_every_interval_minutes(self):
        self.put_settings(interval_minutes=1)
        self.loop(ticks=30)   # 150 s
        self.assertEqual(self.times(), [0, 61, 122])
        self.assertEqual({i for _, i in self.passes}, {60})

    def test_missing_settings_file_uses_defaults(self):
        self.loop(ticks=65)   # 325 s, default 5 min
        self.assertEqual(self.times(), [0, 301])

    def test_settings_are_re_read_every_loop(self):
        self.put_settings(interval_minutes=10)

        def change(i, now):
            if i == 10:   # 50 s in
                self.put_settings(interval_minutes=1)
        self.loop(ticks=20, on_tick=change)
        self.assertEqual(self.times(), [0, 61])
        self.assertEqual([i for _, i in self.passes], [600, 60])

    def test_invalid_settings_fall_back_and_are_logged_once(self):
        self.settings.write_text(json.dumps({"interval_minutes": 0, "nudge_enabled": "yes", "min_gap_seconds": 5}))
        with self.assertLogs("joplin_task_sync", "WARNING") as cm:
            logging.disable(logging.NOTSET)
            try:
                self.loop(ticks=10)
            finally:
                logging.disable(logging.CRITICAL)
        warned = [m for m in cm.output if "Task Sync settings" in m]
        self.assertEqual(len(warned), 3)   # three bad keys, once each over ten ticks
        self.assertEqual(self.passes[0][1], 300)

    def test_a_failing_pass_does_not_end_the_loop(self):
        n = {"i": 0}

        def flaky(args, token, interval=None, report=None):
            n["i"] += 1
            if n["i"] == 1:
                raise RuntimeError("boom")
            self.stop.set()
            return True

        self.put_settings(interval_minutes=1)
        with mock.patch("joplin_task_sync.run_once", side_effect=flaky), \
                mock.patch.object(self.stop, "wait", side_effect=lambda t: setattr(self.clock, "now", self.clock.now + 61)):
            jts.run_loop(self.args, "tok", self.stop, clock=self.clock)
        self.assertEqual(n["i"], 2)


class NudgeTests(LoopCase):
    def test_trigger_runs_a_pass_within_a_tick_and_is_deleted(self):
        self.put_settings(min_gap_seconds=10)

        def drop(i, now):
            if i == 4:   # 20 s in; the first pass ended at 1 s
                self.trigger.write_text("")
        self.loop(ticks=8, on_tick=drop)
        self.assertEqual(self.times(), [0, 21])
        self.assertFalse(self.trigger.exists())

    def test_nudge_waits_for_the_min_gap_after_the_last_pass(self):
        self.put_settings(min_gap_seconds=60)

        def drop(i, now):
            if i == 2:
                self.trigger.write_text("")
        self.loop(ticks=20, on_tick=drop)
        # pass 1 ends at 1 s; the trigger is taken at 11 s; the gap ends at 61 s: one pass, no earlier
        self.assertEqual(self.times(), [0, 61])

    def test_nudge_off_ignores_and_removes_the_trigger(self):
        self.put_settings(nudge_enabled=False)

        def drop(i, now):
            if i == 2:
                self.trigger.write_text("")
        self.loop(ticks=20, on_tick=drop)
        self.assertEqual(self.times(), [0])
        self.assertFalse(self.trigger.exists())

    def test_update_lists_now_works_with_nudge_off_and_is_recorded_as_manual(self):
        self.put_settings(nudge_enabled=False, min_gap_seconds=10)

        def drop(i, now):
            if i == 4:
                self.trigger.write_text("manual\n")
        self.loop(ticks=8, on_tick=drop)
        self.assertEqual(self.times(), [0, 21])
        self.assertEqual(json.loads(self.last.read_text())["reason"], "manual")
        self.assertFalse(self.trigger.exists())

    def test_manual_request_is_not_downgraded_by_a_nudge(self):
        t = jts.LoopTimer(); t.started(0); t.ended(1)
        t.trigger("manual"); t.trigger("")
        self.assertEqual(t.due(100, SETTINGS), "manual")

    def test_nudge_switched_off_while_waiting_cancels_it(self):
        self.put_settings(min_gap_seconds=60)

        def go(i, now):
            if i == 2:
                self.trigger.write_text("")
            if i == 5:
                self.put_settings(min_gap_seconds=60, nudge_enabled=False)
        self.loop(ticks=20, on_tick=go)
        self.assertEqual(self.times(), [0])

    def test_triggers_during_a_pass_collapse_into_one_more_pass(self):
        self.put_settings(min_gap_seconds=10)
        n = {"once": 0}
        real_loop_pass = self.loop

        def drop(i, now):
            if i == 4:
                self.trigger.write_text("")

        # three triggers land while the nudged pass runs: written from inside the fake pass
        def fake_once(args, token, interval=None, report=None):
            self.passes.append((self.clock.now, interval))
            n["once"] += 1
            if n["once"] == 2:
                for _ in range(3):
                    self.trigger.write_text("")
            self.clock.now += 1
            report.update(ok=True, error=None, notes_written=0)
            return True

        def fake_wait(t):
            self.clock.now += t
            drop_i = int((self.clock.now - 1000) // 5)
            drop(drop_i, self.clock.now)
            if self.clock.now - 1000 >= 100:
                self.stop.set()
            return self.stop.is_set()

        with mock.patch("joplin_task_sync.run_once", side_effect=fake_once), \
                mock.patch.object(self.stop, "wait", side_effect=fake_wait):
            jts.run_loop(self.args, "tok", self.stop, tick=5, clock=self.clock)
        self.assertEqual(len(self.passes), 3)   # first, the nudge, one follow-up for the three triggers
        self.assertFalse(self.trigger.exists())

    def test_a_timer_pass_answers_a_pending_nudge(self):
        self.put_settings(interval_minutes=1, min_gap_seconds=600)

        def drop(i, now):
            if i == 2:
                self.trigger.write_text("")
        self.loop(ticks=40, on_tick=drop)   # the 600 s gap would outlast the run; the 60 s timer pass takes it
        self.assertEqual(self.times(), [0, 61, 122, 183])

    def test_pass_that_wrote_notes_asks_headless_joplin_to_sync(self):
        self.put_settings(interval_minutes=1)
        self.loop(ticks=2, notes=3)
        self.assertTrue(self.sync_trigger.exists())
        self.assertEqual(self.sync_trigger.read_text(), "tasksync\n")

    def test_pass_that_wrote_nothing_does_not_ask_for_a_sync(self):
        self.loop(ticks=2, notes=0)
        self.assertFalse(self.sync_trigger.exists())

    def test_no_ping_pong(self):
        """Task Sync's own sync request never comes back as a nudge: the loop never writes
        its own trigger, and a sync that fetched nothing does not write it (headless test)."""
        self.put_settings(interval_minutes=1, min_gap_seconds=10)
        self.loop(ticks=60, notes=2)   # every pass writes notes and asks for a sync
        self.assertEqual(self.times(), [0, 61, 122, 183, 244])   # only the timer, no extra passes
        self.assertFalse(self.trigger.exists())

    def test_last_pass_file_has_reason_notes_and_result(self):
        self.put_settings(min_gap_seconds=10)

        def drop(i, now):
            if i == 4:
                self.trigger.write_text("")
        self.loop(ticks=8, on_tick=drop, notes=2)
        d = json.loads(self.last.read_text())
        self.assertEqual((d["reason"], d["ok"], d["notes_written"], d["error"]), ("nudge", True, 2, None))
        self.assertTrue(d["finished_at"])

    def test_failed_pass_is_recorded(self):
        self.loop(ticks=1, ok=False)
        d = json.loads(self.last.read_text())
        self.assertEqual((d["reason"], d["ok"], d["error"]), ("timer", False, "boom"))


class LoopTimerTests(unittest.TestCase):
    def test_first_check_is_a_timer_pass(self):
        self.assertEqual(jts.LoopTimer().due(0, SETTINGS), "timer")

    def test_idle_until_the_interval(self):
        t = jts.LoopTimer(); t.started(0); t.ended(1)
        self.assertIsNone(t.due(299, SETTINGS))
        self.assertEqual(t.due(300, SETTINGS), "timer")

    def test_nudge_gap_counts_from_the_end_of_the_last_pass(self):
        t = jts.LoopTimer(); t.started(0); t.ended(10); t.trigger()
        self.assertIsNone(t.due(39, SETTINGS))
        self.assertEqual(t.due(40, SETTINGS), "nudge")


class LastPassWriteTests(LoopCase):
    def test_unwritable_last_file_does_not_raise(self):
        with mock.patch.dict(os.environ, {"TASK_SYNC_LAST_FILE": "/nonexistent-dir/x.json"}):
            jts.write_last_pass("timer", {"ok": True}, datetime.now().astimezone())


class DockerfileTests(unittest.TestCase):
    def test_image_copies_the_script_and_the_shared_package(self):
        lines = (HERE / "Dockerfile").read_text().splitlines()
        self.assertIn("COPY joplin-task-sync/joplin_task_sync.py ./", lines)
        self.assertIn("COPY joplin_common/*.py ./joplin_common/", lines)
        self.assertTrue(any("--loop" in l for l in lines if l.startswith("CMD")))
        self.assertIn("USER app", lines)


if __name__ == "__main__":
    unittest.main()
