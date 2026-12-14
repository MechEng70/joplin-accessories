"""Tests for joplin-sync-run with a fake joplin command, a scripted ETag
sequence and a fake curl. Run: python3 -m unittest (from headless-joplin/)."""

import json
import os
import stat
import subprocess
import tempfile
import textwrap
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPT = HERE / "joplin-sync-run"

SYNC_OUTPUT = (
    "Starting synchronisation to target 5...\n"
    "Fetched items: 2/2.\n"
    "Created local items: 1. Updated local items: 1. Fetched items: 2/2. Completed: 09/12/2026 18:38 (2s)\n"
)


def write_exe(path: Path, body: str) -> None:
    path.write_text("#!/usr/bin/env bash\n" + textwrap.dedent(body))
    path.chmod(path.stat().st_mode | stat.S_IXUSR)


class LoopCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        d = self.d = Path(self.tmp.name)
        self.shared = d / "shared"
        self.shared.mkdir()
        self.calls = d / "calls.log"          # one line per joplin invocation
        self.etags = d / "etags"              # ETag sequence, one per line; last repeats
        self.etag_n = d / "etag_n"
        self.config = d / "config.json"
        self.defaults = d / "defaults.json"
        self.defaults.write_text(json.dumps({"sync.interval": 0, "api.token": "mytoken"}))
        self.config.write_text(json.dumps({
            "sync.target": 5, "sync.5.path": "https://nc.example/remote.php/dav/files/u/Joplin",
            "sync.5.username": "jason", "sync.5.password": 's3cret"pa\\ss', "sync.interval": 300,
            "net.ignoreTlsErrors": True,
        }))
        write_exe(d / "joplin", f'''
            calls="{self.calls}"
            if [ "$1" = config ]; then echo "encryption.enabled = false"; exit 0; fi
            n=$(( $(wc -l < "$calls" 2>/dev/null || echo 0) + 1 ))
            echo "start $n $*" >> "$calls"
            [ -n "${{FAKE_TOUCH_DURING:-}}" ] && [ "$n" = "${{FAKE_TOUCH_AT:-1}}" ] && touch "$FAKE_TOUCH_DURING"
            if [ -n "${{FAKE_FAIL:-}}" ]; then echo "Error: Could not connect to https://jason:pw@nc/x?token=abc"; echo "end $n" >> "$calls"; exit 1; fi
            if [ -n "${{FAKE_NOTHING_FETCHED:-}}" ]; then printf '%s\n' "Starting synchronisation to target 5..." "Created remote items: 1. Completed: 09/12/2026 18:38 (1s)"; else
            printf '%s' "{SYNC_OUTPUT}"; fi
            echo "end $n" >> "$calls"
        ''')
        write_exe(d / "etag", f'''
            n=$(( $(cat "{self.etag_n}" 2>/dev/null || echo 0) + 1 )); echo $n > "{self.etag_n}"
            [ -n "${{FAKE_TRIGGER_AT_ETAG:-}}" ] && [ "$n" = "$FAKE_TRIGGER_AT_ETAG" ] && printf '%s' "${{FAKE_TRIGGER_TEXT:-}}" > "{self.shared}/sync-now"
            total=$(wc -l < "{self.etags}")
            [ "$n" -gt "$total" ] && n=$total
            sed -n "${{n}}p" "{self.etags}"
        ''')

    def tearDown(self):
        self.tmp.cleanup()

    def run_loop(self, etags, ticks=8, poll=2, safety=1000, extra_env=None, use_curl=False, timeout=30, bash_args=()):
        self.etags.write_text("\n".join(etags) + "\n")
        env = {
            "PATH": f"{self.d}:{os.environ['PATH']}",
            "JOPLIN_CONFIG_JSON": str(self.config),
            "JOPLIN_CONFIG_DEFAULTS_JSON": str(self.defaults),
            "SYNC_SHARED_DIR": str(self.shared),
            "SYNC_JOPLIN_CMD": str(self.d / "joplin"),
            "SYNC_TICK_SECONDS": "0.01",
            "SYNC_POLL_TICKS": str(poll),
            "SYNC_SAFETY_TICKS": "" if safety is None else str(safety),
            "SYNC_MAX_TICKS": str(ticks),
        }
        if not use_curl:
            env["SYNC_ETAG_CMD"] = str(self.d / "etag")
        env.update(extra_env or {})
        res = subprocess.run(["bash", *bash_args, str(SCRIPT)], env=env, capture_output=True, text=True, timeout=timeout)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.out = res.stdout + res.stderr
        return self.out

    def syncs(self) -> list[str]:
        if not self.calls.exists():
            return []
        return [l for l in self.calls.read_text().splitlines() if l.startswith("start")]

    def reasons(self) -> list[str]:
        return [l.split("starting (")[1].rstrip(")") for l in self.out.splitlines() if "starting (" in l]

    def status(self) -> dict:
        return json.loads((self.shared / "last-sync.json").read_text())


class TriggerTests(LoopCase):
    def test_no_change_means_only_the_startup_sync(self):
        self.run_loop(["A"], ticks=10)
        self.assertEqual(self.reasons(), ["startup"])

    def test_etag_change_triggers_one_sync(self):
        # calls: 1-2 startup before/after, 3 = first poll (A), 4 = second poll (B)
        self.run_loop(["A", "A", "A", "B"], ticks=10)
        self.assertEqual(self.reasons(), ["startup", "change"])
        self.assertEqual(self.status()["reason"], "change")

    def test_trigger_file_runs_a_manual_sync_and_is_removed(self):
        self.run_loop(["A"], ticks=10, extra_env={"FAKE_TRIGGER_AT_ETAG": "3"})
        self.assertEqual(self.reasons(), ["startup", "manual"])
        self.assertFalse((self.shared / "sync-now").exists())
        self.assertEqual(self.status()["reason"], "manual")

    def test_safety_net_syncs_without_changes(self):
        self.run_loop(["A"], ticks=7, safety=3)
        self.assertEqual(self.reasons(), ["startup", "timer", "timer"])

    def test_unreadable_etag_does_not_sync_and_warns_once(self):
        self.run_loop([""], ticks=10)
        self.assertEqual(self.reasons(), ["startup"])
        self.assertEqual(self.out.count("cannot read the sync folder ETag"), 1)


class TaskSyncNudgeTests(LoopCase):
    """/shared/tasksync-now: asks Task Sync to refresh the 00 lists, without ping-pong."""

    def nudge(self):
        return (self.shared / "tasksync-now").exists()

    def test_sync_that_fetched_items_nudges(self):
        self.run_loop(["A"], ticks=1)   # the startup sync fetched 2 items
        self.assertTrue(self.nudge())
        self.assertIn("asked Task Sync for a pass", self.out)

    def test_change_sync_with_nothing_fetched_does_not_nudge(self):
        self.run_loop(["A", "A", "A", "B"], ticks=10, extra_env={"FAKE_NOTHING_FETCHED": "1"})
        self.assertEqual(self.reasons(), ["startup", "change"])
        self.assertFalse(self.nudge())

    def test_task_sync_request_is_its_own_reason_and_does_not_nudge(self):
        """Task Sync wrote notes and asked for a sync: that sync uploads and fetches nothing."""
        self.run_loop(["A"], ticks=10, extra_env={"FAKE_NOTHING_FETCHED": "1", "FAKE_TRIGGER_AT_ETAG": "3",
                                                  "FAKE_TRIGGER_TEXT": "tasksync"})
        self.assertEqual(self.reasons(), ["startup", "tasksync"])
        self.assertEqual(self.status()["reason"], "tasksync")
        self.assertFalse((self.shared / "sync-now").exists())
        self.assertFalse(self.nudge())

    def test_task_sync_request_that_fetched_items_does_nudge(self):
        self.run_loop(["A"], ticks=10, extra_env={"FAKE_TRIGGER_AT_ETAG": "3", "FAKE_TRIGGER_TEXT": "tasksync"})
        self.assertEqual(self.reasons(), ["startup", "tasksync"])   # fetched 2: new items for Task Sync
        self.assertTrue(self.nudge())

    def test_sync_now_button_nudges_even_when_nothing_was_fetched(self):
        self.run_loop(["A"], ticks=10, extra_env={"FAKE_TRIGGER_AT_ETAG": "3", "FAKE_NOTHING_FETCHED": "1"})
        self.assertEqual(self.reasons(), ["startup", "manual"])
        self.assertTrue(self.nudge())

    def test_timer_sync_with_nothing_fetched_does_not_nudge(self):
        self.run_loop(["A"], ticks=7, safety=3, extra_env={"FAKE_NOTHING_FETCHED": "1"})
        self.assertEqual(self.reasons(), ["startup", "timer", "timer"])
        self.assertFalse(self.nudge())

    def test_failed_sync_does_not_nudge(self):
        self.run_loop(["A"], ticks=1, extra_env={"FAKE_FAIL": "1"})
        self.assertFalse(self.nudge())

    def test_unwritable_shared_folder_is_logged_not_fatal(self):
        self.shared.rmdir()
        self.run_loop(["A"], ticks=1)
        self.assertEqual(self.reasons(), ["startup"])


class ConfigTests(LoopCase):
    def test_config_overrides_image_defaults_for_the_safety_net(self):
        self.run_loop(["A"], ticks=1, safety=None)
        self.assertIn("safety net every 300x", self.out)   # config 300 s beats the image default 0

    def test_interval_zero_disables_sync_like_the_image(self):
        self.config.write_text(json.dumps({"sync.interval": 0}))
        with self.assertRaises(subprocess.TimeoutExpired) as cm:
            self.run_loop(["A"], ticks=1, timeout=2)
        self.assertIn(b'Disabled because "sync.interval" = 0', cm.exception.stdout or b"")
        self.assertEqual(self.syncs(), [])

    def test_no_propfind_for_other_sync_targets(self):
        self.config.write_text(json.dumps({"sync.target": 2, "sync.5.path": "https://x/", "sync.interval": 300}))
        write_exe(self.d / "curl", "echo called >> \"$0.called\"\n")
        self.run_loop([], ticks=4, poll=1, use_curl=True)
        self.assertFalse((self.d / "curl.called").exists())
        self.assertEqual(self.out.count("cannot read the sync folder ETag"), 1)


class OverlapTests(LoopCase):
    def test_syncs_never_overlap(self):
        self.run_loop(["A", "A", "B", "B", "C"], ticks=12, extra_env={"FAKE_TRIGGER_AT_ETAG": "6"})
        lines = self.calls.read_text().splitlines()
        for i in range(0, len(lines), 2):
            self.assertTrue(lines[i].startswith("start"), lines)
            self.assertTrue(lines[i + 1].startswith("end"), lines)

    def test_trigger_during_a_sync_runs_one_more_right_after(self):
        trig = self.shared / "sync-now"
        self.run_loop(["A"], ticks=6, extra_env={"FAKE_TOUCH_DURING": str(trig), "FAKE_TOUCH_AT": "1"})
        self.assertEqual(self.reasons(), ["startup", "manual"])
        self.assertFalse(trig.exists())

    def test_change_during_a_sync_runs_one_follow_up(self):
        # before=A, after=B: something changed while syncing -> one follow-up (B, B) -> stop
        self.run_loop(["A", "B", "B"], ticks=6)
        self.assertEqual(self.reasons(), ["startup", "change"])

    def test_follow_ups_are_capped(self):
        self.run_loop([str(i) for i in range(1, 40)], ticks=1, poll=1000)
        self.assertEqual(self.reasons(), ["startup", "change", "change", "change"])


class StatusTests(LoopCase):
    def test_status_file_after_a_good_sync(self):
        self.run_loop(["A"], ticks=1)
        st = self.status()
        self.assertEqual(st["reason"], "startup")
        self.assertIs(st["ok"], True)
        self.assertEqual(st["fetched"], 2)
        self.assertEqual(st["updated"], 1)
        self.assertEqual(st["counts"], {"created_local": 1, "updated_local": 1})
        self.assertIn("Completed:", st["summary"])
        self.assertIsNone(st["error"])
        self.assertRegex(st["finished_at"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d[+-]\d\d:\d\d$")

    def test_status_file_after_a_failed_sync_and_no_secrets_logged(self):
        self.run_loop(["A"], ticks=1, extra_env={"FAKE_FAIL": "1"})
        st = self.status()
        self.assertIs(st["ok"], False)
        self.assertIn("Could not connect", st["error"])
        for text in (st["error"], self.out):
            self.assertNotIn("token=abc", text)
            self.assertNotIn("jason:pw@", text)

    def test_missing_shared_dir_keeps_syncing_and_warns_once(self):
        self.shared.rmdir()
        self.run_loop(["A", "A", "A", "B"], ticks=10)
        self.assertEqual(self.reasons(), ["startup", "change"])
        self.assertEqual(self.out.count("status not written"), 1)


class PropfindTests(LoopCase):
    def setUp(self):
        super().setUp()
        self.curl_args = self.d / "curl_args"
        self.curl_stdin = self.d / "curl_stdin"
        write_exe(self.d / "curl", f'''
            printf '%s\\n' "$@" > "{self.curl_args}"
            cat > "{self.curl_stdin}"
            echo '<?xml version="1.0"?><d:multistatus xmlns:d="DAV:"><d:response><d:propstat><d:prop><d:getetag>&quot;6b19e5f76186b&quot;</d:getetag></d:prop></d:propstat></d:response></d:multistatus>'
        ''')

    def test_propfind_reads_the_etag_and_keeps_the_password_off_argv_and_logs(self):
        self.run_loop([], ticks=2, poll=1, use_curl=True)
        args = self.curl_args.read_text()
        self.assertIn("PROPFIND", args)
        self.assertIn("Depth: 0", args)
        self.assertIn("-k", args.splitlines())                     # net.ignoreTlsErrors
        self.assertIn("https://nc.example/remote.php/dav/files/u/Joplin/", args)
        self.assertNotIn("s3cret", args)
        self.assertNotIn("s3cret", self.out)
        self.assertEqual(self.curl_stdin.read_text(), 'user = "jason:s3cret\\"pa\\\\ss"\n')
        self.assertEqual(self.reasons(), ["startup"])                # same ETag every poll

    def test_password_never_shows_even_when_traced(self):
        out = self.run_loop([], ticks=2, poll=1, use_curl=True, bash_args=("-x",))
        self.assertNotIn("s3cret", out)


if __name__ == "__main__":
    unittest.main()
