"""Tests for the Joplin dashboard. Run: python3 -m unittest -v"""

import unittest
from datetime import date, datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo
from unittest import mock

import requests

import joplin_dashboard as jd
import tempfile as _tempfile
# Never write the task log next to the real settings.json during tests.
jd.TASK_LOG = Path(_tempfile.mkdtemp(prefix="dash-test-")) / "task_changes.jsonl"
jd.log.setLevel("WARNING")  # quiet the per-write INFO lines
from joplin_common import task_parser as tp


def fake_response(status, text="", json_data=None):
    resp = requests.Response()
    resp.status_code = status
    resp._content = text.encode()
    resp._content_consumed = True  # iter_content (streamed calendar downloads) then yields from _content
    resp.url = "http://joplin/notes?token=secret"
    if json_data is not None:
        resp.json = lambda: json_data
    return resp


class JoplinRetryTests(unittest.TestCase):
    def setUp(self):
        sleep = mock.patch.object(jd.time, "sleep")
        self.sleep = sleep.start()
        self.addCleanup(sleep.stop)
        # Port discovery would probe real local ports; it has its own tests (JoplinDiscoveryTests).
        nodisc = mock.patch.object(jd, "rediscover_joplin", return_value=False)
        nodisc.start()
        self.addCleanup(nodisc.stop)

    def test_retries_on_sqlite_busy_then_succeeds(self):
        busy = fake_response(500, '{"error":"SQLITE_BUSY: database is locked"}')
        ok = fake_response(200, "{}", {"items": [], "has_more": False})
        with mock.patch.object(jd.requests, "request", side_effect=[busy, busy, ok]) as req:
            self.assertEqual(jd.joplin_request("GET", "notes"), {"items": [], "has_more": False})
        self.assertEqual(req.call_count, 3)
        self.assertEqual([c.args[0] for c in self.sleep.call_args_list], [0.5, 1])

    def test_gives_up_after_three_retries(self):
        busy = fake_response(500, "database is locked")
        with mock.patch.object(jd.requests, "request", return_value=busy) as req:
            with self.assertRaises(requests.HTTPError):
                jd.joplin_request("GET", "notes")
        self.assertEqual(req.call_count, 4)  # first try + 3 retries
        self.assertEqual([c.args[0] for c in self.sleep.call_args_list], [0.5, 1, 2])

    def test_other_errors_are_not_retried(self):
        with mock.patch.object(jd.requests, "request", return_value=fake_response(403, "bad token")) as req:
            with self.assertRaises(requests.HTTPError):
                jd.joplin_request("GET", "notes")
        self.assertEqual(req.call_count, 1)
        self.sleep.assert_not_called()

    def test_pagination_follows_has_more(self):
        pages = [{"items": [{"id": "a"}], "has_more": True},
                 {"items": [{"id": "b"}], "has_more": False}]
        with mock.patch.object(jd, "joplin_request", side_effect=pages) as req:
            self.assertEqual(jd.joplin_paginated("notes"), [{"id": "a"}, {"id": "b"}])
        self.assertEqual([c.args[2]["page"] for c in req.call_args_list], [1, 2])


class SecretScrubbingTests(unittest.TestCase):
    def test_token_removed_from_error_text(self):
        with mock.patch.object(jd, "JOPLIN_TOKEN", "abc123secret"):
            msg = jd.safe_err(Exception("404 for url: http://x/notes?token=abc123secret&page=1"))
        self.assertNotIn("abc123secret", msg)


class WriteAuthTests(unittest.TestCase):
    ORIGIN = {"Origin": "http://localhost"}

    def setUp(self):
        key = mock.patch.object(jd, "DASHBOARD_KEY", "s3cret-key")
        key.start()
        self.addCleanup(key.stop)
        self.client = jd.app.test_client()

    def post_settings(self, **kw):
        with mock.patch.object(jd, "save_settings") as save:
            resp = self.client.post("/api/settings", json={"notebooks": {}}, **kw)
        return resp, save

    def login(self):
        return self.client.get("/login?key=s3cret-key")

    def test_write_refused_without_cookie(self):
        resp, save = self.post_settings(headers=self.ORIGIN)
        self.assertEqual(resp.status_code, 403)
        save.assert_not_called()

    def test_bad_key_sets_no_cookie(self):
        resp = self.client.get("/login?key=wrong")
        self.assertEqual(resp.status_code, 403)
        self.assertNotIn("Set-Cookie", resp.headers)

    def test_login_cookie_flags_and_value(self):
        resp = self.login()
        self.assertEqual(resp.status_code, 302)
        cookie = resp.headers["Set-Cookie"]
        self.assertIn("HttpOnly", cookie)
        self.assertIn("SameSite=Strict", cookie)
        self.assertNotIn("s3cret-key", cookie)

    def test_write_needs_cookie_and_same_origin(self):
        self.login()
        self.assertEqual(self.post_settings()[0].status_code, 403)  # no Origin
        bad = self.post_settings(headers={"Origin": "http://evil.example"})[0]
        self.assertEqual(bad.status_code, 403)
        ok, save = self.post_settings(headers=self.ORIGIN)
        self.assertEqual(ok.status_code, 200)
        save.assert_called_once()

    def test_task_complete_uses_same_guard(self):
        resp = self.client.post("/api/task/complete", json={"tid": "abcdef", "source_note_id": "x"},
                                headers=self.ORIGIN)
        self.assertEqual(resp.status_code, 403)

    def test_no_key_means_writable(self):
        with mock.patch.object(jd, "DASHBOARD_KEY", ""):
            resp, save = self.post_settings()
        self.assertEqual(resp.status_code, 200)

    def test_key_never_logged(self):
        with self.assertLogs("werkzeug") as logs:
            jd.logging.getLogger("werkzeug").info('"GET /login?key=%s HTTP/1.1" 302 -', "s3cret-key")
        self.assertNotIn("s3cret-key", "\n".join(logs.output))


class TaskExtractionTests(unittest.TestCase):
    FOLDERS = [
        {"id": "r1", "title": "Georgia Tech OTL", "parent_id": ""},
        {"id": "s1", "title": "Yeo", "parent_id": "r1"},
        {"id": "p1", "title": "Personal", "parent_id": ""},
        {"id": "t1", "title": "Trash", "parent_id": ""},
    ]

    def note(self, title, body, parent="s1", **kw):
        return {"id": title.replace(" ", "")[:32], "title": title, "body": body,
                "parent_id": parent, **kw}

    def test_paths_generated_notes_and_exclusions(self):
        notes = [
            self.note("Meeting", "- [ ] Send draft (Owner: Jason, due: 2026-11-03) <!-- tid:aaaaaa -->\n"
                                 "- [x] Done thing <!-- tid:bbbbbb -->\n- [ ] Untagged task"),
            self.note(tp.TASK_LIST_TITLE, "- [ ] Send draft <!-- tid:aaaaaa -->", parent="r1"),
            self.note("Binned", "- [ ] deleted", parent="t1"),
        ]
        with mock.patch.object(jd, "EXCLUDED_NOTEBOOKS", {"Trash"}):
            tasks = jd.extract_tasks(notes, self.FOLDERS)
        self.assertEqual(len(tasks), 3)
        self.assertEqual(tasks[0]["path_ids"], ["r1", "s1"])
        first = tasks[0]
        self.assertEqual(first["path"], "Georgia Tech OTL / Yeo")
        self.assertEqual(first["root_id"], "r1")
        self.assertEqual(str(first["due"]), "2026-11-03")
        self.assertEqual(tp.extract_owners(first["text"]), ["Jason"])
        self.assertTrue(tasks[1]["checked"])
        self.assertTrue(tasks[2]["tid"].startswith("line-"))

    def test_native_todo_included(self):
        # 2026-11-03 23:30 America/New_York == 2026-11-04 04:30 UTC
        notes = [self.note("Call bank", "", is_todo=1, todo_due=1793766600000, todo_completed=0)]
        with mock.patch.object(jd, "TZ", ZoneInfo("America/New_York")):
            [task] = jd.extract_tasks(notes, self.FOLDERS)
        self.assertEqual(task["tid"], "todo-Callbank")
        self.assertEqual(str(task["due"]), "2026-11-03")


class TimeZoneTests(unittest.TestCase):
    """Boundaries are computed in TZ (America/New_York), never UTC or server-local.
    Nov 2026 is EST (UTC-5)."""
    NY = ZoneInfo("America/New_York")
    FOLDERS = [{"id": "r1", "title": "Work", "parent_id": ""}]
    NOTEBOOKS = {"r1": {"name": "Work", "color": "#000", "icon": ""}}

    def setUp(self):
        tz = mock.patch.object(jd, "TZ", self.NY)
        tz.start()
        self.addCleanup(tz.stop)

    def ms(self, *args):
        return int(datetime(*args, tzinfo=self.NY).timestamp() * 1000)

    def todo(self, title, due_ms):
        return {"id": title, "title": title, "body": "", "parent_id": "r1",
                "is_todo": 1, "todo_due": due_ms, "todo_completed": 0}

    def classify(self, now_utc):
        notes = [self.todo("late", self.ms(2026, 11, 3, 23, 30)),    # 04:30 UTC Nov 4
                 self.todo("early", self.ms(2026, 11, 4, 0, 15))]    # 05:15 UTC Nov 4
        tasks = jd.extract_tasks(notes, self.FOLDERS)
        today = jd.local_today(now_utc)
        t, od, week, *_ = jd.classify_tasks(tasks, self.NOTEBOOKS, {"r1"}, today)
        return today, [x["tid"] for x in t], [x["tid"] for x in od], \
            {d: [x["tid"] for x in v] for d, v in week.items()}

    def test_due_dates_are_tz_calendar_days(self):
        self.assertEqual(jd.ms_to_local_date(self.ms(2026, 11, 3, 23, 30)), date(2026, 11, 3))
        self.assertEqual(jd.ms_to_local_date(self.ms(2026, 11, 4, 0, 15)), date(2026, 11, 4))

    def test_noon_on_the_3rd(self):
        today, t, od, week = self.classify(datetime(2026, 11, 3, 17, 0, tzinfo=timezone.utc))
        self.assertEqual(today, date(2026, 11, 3))
        self.assertEqual(t, ["todo-late"])
        self.assertEqual(od, [])
        self.assertEqual(week, {"2026-11-04": ["todo-early"]})

    def test_late_evening_on_the_3rd_is_still_the_3rd(self):
        # 23:59 NY is already Nov 4 in UTC.
        today, t, od, week = self.classify(datetime(2026, 11, 4, 4, 59, tzinfo=timezone.utc))
        self.assertEqual(today, date(2026, 11, 3))
        self.assertEqual(t, ["todo-late"])

    def test_just_after_midnight_on_the_4th(self):
        # 00:05 NY Nov 4: the 23:30 task became overdue, the 00:15 task is today.
        today, t, od, week = self.classify(datetime(2026, 11, 4, 5, 5, tzinfo=timezone.utc))
        self.assertEqual(today, date(2026, 11, 4))
        self.assertEqual(t, ["todo-early"])
        self.assertEqual(od, ["todo-late"])
        self.assertEqual(week, {})

    def test_week_boundary_uses_tz_sunday(self):
        # Sun Nov 8 23:30 NY == Mon Nov 9 04:30 UTC; "today" must still be Sunday.
        self.assertEqual(jd.local_today(datetime(2026, 11, 9, 4, 30, tzinfo=timezone.utc)),
                         date(2026, 11, 8))


class SummaryTests(unittest.TestCase):
    METRICS = {"overdue": 3, "due_today": 1, "due_week": 24, "completed_today": 0}

    def test_first_meeting_skips_all_day(self):
        events = [{"start_h": 0.0, "all_day": True}, {"start_h": 13.0, "all_day": False},
                  {"start_h": 9.5, "all_day": False}]
        out = jd.summarize(self.METRICS, events)
        self.assertEqual(out["meetings_today"], 3)
        self.assertEqual(out["first_meeting"], "09:30")
        self.assertEqual(out["summary"],
                         "3 overdue, 1 due today, 24 more this week; 3 meetings, first at 09:30.")
        self.assertEqual(set(out), {"overdue", "due_today", "due_week", "meetings_today",
                                    "first_meeting", "summary"})

    def test_no_meetings(self):
        out = jd.summarize(self.METRICS, [])
        self.assertEqual((out["meetings_today"], out["first_meeting"]), (0, None))
        self.assertTrue(out["summary"].endswith("; no meetings."))

    def test_calendar_failure_is_not_zero_meetings(self):
        out = jd.summarize(self.METRICS, [], "Calendar feed failed: 404")
        self.assertIsNone(out["meetings_today"])
        self.assertIn("calendar unavailable", out["summary"])

    def test_joplin_down_returns_503(self):
        with mock.patch.object(jd, "joplin_snapshot", side_effect=requests.ConnectionError()):
            resp = jd.app.test_client().get("/api/summary")
        self.assertEqual(resp.status_code, 503)
        self.assertIn("Cannot reach Joplin", resp.get_json()["error"])


class FakeJoplin:
    """In-memory notes behind a mocked joplin_request."""

    def __init__(self, notes):
        self.notes = {k: dict(v) for k, v in notes.items()}
        self.puts = []

    def __call__(self, method, path, params=None, json_body=None, timeout=15):
        nid = path.split("/")[1]
        if method == "GET":
            return dict(self.notes[nid])
        self.puts.append((nid, json_body))
        self.notes[nid].update(json_body)
        return {}


class TaskWriteTests(unittest.TestCase):
    ORIGIN = {"Origin": "http://localhost"}
    BODY = ("intro\n"
            "- [ ] Alpha (Owner: Jason, Due: May 14, 2026) <!-- tid:aaa111 -->\n"
            "- [ ] Beta (Owner: Jason) <!-- tid:bbb222 -->\n"
            "- [ ] Untagged\n")

    def setUp(self):
        self.joplin = FakeJoplin({"n1": {"id": "n1", "body": self.BODY, "is_todo": 0}})
        for target in (mock.patch.object(jd, "joplin_request", self.joplin),
                       mock.patch.object(jd, "DASHBOARD_KEY", "")):
            target.start()
            self.addCleanup(target.stop)
        self.client = jd.app.test_client()

    def post(self, path, **body):
        body.setdefault("source_note_id", "n1")
        return self.client.post(path, json=body, headers=self.ORIGIN)

    def test_set_due_rewrites_only_that_line(self):
        resp = self.post("/api/task/due", id="aaa111", due="2026-12-20",
                         text="Alpha (Owner: Jason, Due: May 14, 2026)")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.get_json()["due"], "2026-12-20")
        self.assertEqual(self.joplin.notes["n1"]["body"], self.BODY.replace(
            "Due: May 14, 2026", "due: 2026-12-20"))

    def test_clear_due_with_null_keeps_owner(self):
        resp = self.post("/api/task/due", id="aaa111", due=None)
        self.assertEqual(resp.status_code, 200)
        self.assertIn("- [ ] Alpha (Owner: Jason) <!-- tid:aaa111 -->", self.joplin.notes["n1"]["body"])

    def test_complete_ticks_the_box(self):
        resp = self.post("/api/task/complete", tid="bbb222", text="Beta (Owner: Jason)")
        self.assertEqual(resp.status_code, 200)
        self.assertIn("- [x] Beta (Owner: Jason) <!-- tid:bbb222 -->", self.joplin.notes["n1"]["body"])

    def test_untagged_found_by_text_after_it_moved(self):
        self.joplin.notes["n1"]["body"] = "new line\n" + self.BODY
        resp = self.post("/api/task/complete", id="line-n1-3", text="Untagged")
        self.assertEqual(resp.status_code, 200)
        self.assertIn("- [x] Untagged", self.joplin.notes["n1"]["body"])

    def test_409_when_line_edited_in_joplin_and_nothing_written(self):
        self.joplin.notes["n1"]["body"] = self.BODY.replace("Alpha", "Alpha EDITED")
        resp = self.post("/api/task/due", id="aaa111", due="2026-12-20",
                         text="Alpha (Owner: Jason, Due: May 14, 2026)")
        self.assertEqual(resp.status_code, 409)
        self.assertTrue(resp.get_json()["conflict"])
        self.assertEqual(self.joplin.puts, [])

    def test_409_when_tid_is_gone(self):
        self.joplin.notes["n1"]["body"] = "nothing here\n"
        self.assertEqual(self.post("/api/task/complete", tid="aaa111").status_code, 409)
        self.assertEqual(self.joplin.puts, [])

    def test_bad_due_is_400(self):
        self.assertEqual(self.post("/api/task/due", id="aaa111", due="soon").status_code, 400)
        self.assertEqual(self.post("/api/task/due", id="aaa111").status_code, 400)

    def test_due_endpoint_needs_auth_when_key_set(self):
        with mock.patch.object(jd, "DASHBOARD_KEY", "k"):
            resp = self.post("/api/task/due", id="aaa111", due="2026-12-20")
        self.assertEqual(resp.status_code, 403)
        self.assertEqual(self.joplin.puts, [])

    def test_write_updates_cached_snapshot(self):
        snap = {"at": 0.0, "fetched_at": None, "folders": [],
                "notes": [{"id": "n1", "body": self.BODY}]}
        with mock.patch.dict(jd._snapshot, snap, clear=True):
            self.post("/api/task/complete", tid="bbb222")
            self.assertIn("[x] Beta", jd._snapshot["notes"][0]["body"])


class TaskListTests(unittest.TestCase):
    TODAY = date(2026, 12, 7)

    def notes_and_folders(self, body):
        return ([{"id": "n1", "title": "Mtg", "parent_id": "f1", "body": body}],
                [{"id": "f1", "title": "Work", "parent_id": ""}])

    def build(self, body, snapshot_checked=()):
        notes, folders = self.notes_and_folders(body)
        tasks = jd.extract_tasks(notes, folders)
        nbs = {"f1": {"name": "Work", "color": "#111111", "enabled": True}}
        return jd.build_tasks(tasks, nbs, {"f1"}, self.TODAY, set(snapshot_checked))

    def test_aliases_apply_at_read_time_only(self):
        body = "- [ ] A (Owner: katie, due: 2026-05-14)\n- [ ] B (Owner: Jason & K Pitz)\n"
        notes, folders = self.notes_and_folders(body)
        tasks = jd.extract_tasks(notes, folders)
        nbs = {"f1": {"name": "Work", "color": "#111111", "enabled": True}}
        out = {t["title"]: t for t in jd.build_tasks(
            tasks, nbs, {"f1"}, self.TODAY, set(), aliases={"katie": "Katie Pitz", "k pitz": "Katie Pitz"})}
        self.assertEqual(out["A"]["owners"], ["Katie Pitz"])
        self.assertEqual(out["B"]["owners"], ["Jason", "Katie Pitz"])
        self.assertIn("katie", out["A"]["text"])  # the note text itself is untouched

    def test_owner_settings_are_cleaned(self):
        s = {"hidden_owners": ["Claude", " ", 5, "claude"], "owner_aliases": {"Katie": "Katie Pitz", "x": 3, "": "y"}}
        self.assertEqual(jd.hidden_owners(s), ["Claude"])
        self.assertEqual(jd.owner_aliases(s), {"katie": "Katie Pitz"})
        self.assertEqual(jd.hidden_owners({}), [])
        self.assertEqual(jd.owner_aliases({"owner_aliases": "no"}), {})

    def test_due_forms_free_text_and_owner_rule(self):
        out = {t["title"]: t for t in self.build(
            "- [ ] A (Owner: Jason & Eduardo, Due: May 14, 2026)\n"
            "- [ ] B (Owner: Laura, Due: before next meeting)\n"
            "- [ ] C (Owner: Laura)\n")}
        self.assertEqual(out["A"]["due"], "2026-05-14")
        self.assertEqual(out["A"]["owners"], ["Jason", "Eduardo"])
        self.assertIsNone(out["B"]["due"])
        self.assertEqual(out["B"]["due_text"], "before next meeting")
        self.assertIsNone(out["C"]["due"])

    def test_done_today_is_checked_now_but_not_in_snapshot(self):
        body = ("- [x] Old done (Owner: Jason) <!-- tid:old111 -->\n"
                "- [x] Just done (Owner: Jason) <!-- tid:new222 -->\n"
                "- [ ] Open (Owner: Jason) <!-- tid:opn333 -->\n")
        out = {t["title"]: t for t in self.build(body, snapshot_checked={"old111"})}
        self.assertNotIn("Old done", out)
        self.assertTrue(out["Just done"]["done"])
        self.assertFalse(out["Open"]["done"])

    def test_native_todo_done_today_only(self):
        ms = lambda d: int(datetime(d.year, d.month, d.day, 12, tzinfo=jd.TZ).timestamp() * 1000)
        notes = [{"id": "t1", "title": "Native today", "parent_id": "f1", "is_todo": 1,
                  "todo_completed": ms(self.TODAY), "todo_due": 0, "body": ""},
                 {"id": "t2", "title": "Native old", "parent_id": "f1", "is_todo": 1,
                  "todo_completed": ms(date(2026, 12, 1)), "todo_due": 0, "body": ""}]
        folders = [{"id": "f1", "title": "Work", "parent_id": ""}]
        nbs = {"f1": {"name": "Work", "color": "#111111", "enabled": True}}
        out = jd.build_tasks(jd.extract_tasks(notes, folders), nbs, {"f1"}, self.TODAY, set())
        self.assertEqual([t["title"] for t in out], ["Native today"])
        self.assertTrue(out[0]["done"])


class DoneSnapshotTests(unittest.TestCase):
    def setUp(self):
        import tempfile
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.path = Path(self.dir.name) / "done_snapshot.json"

    def test_first_read_of_the_day_takes_the_snapshot(self):
        import done_snapshot as ds
        self.assertTrue(ds.needs_snapshot(self.path, "2026-12-07"))
        snap = ds.snapshot_for_today(self.path, "2026-12-07", {"a", "b"})
        self.assertEqual(snap, {"a", "b"})
        self.assertFalse(ds.needs_snapshot(self.path, "2026-12-07"))

    def test_later_reads_keep_the_morning_snapshot(self):
        import done_snapshot as ds
        ds.snapshot_for_today(self.path, "2026-12-07", {"a"})
        snap = ds.snapshot_for_today(self.path, "2026-12-07", {"a", "b", "c"})
        self.assertEqual(snap, {"a"})
        self.assertEqual(ds.done_today(snap, {"a", "b", "c"}), {"b", "c"})

    def test_new_day_replaces_the_snapshot(self):
        import done_snapshot as ds
        ds.snapshot_for_today(self.path, "2026-12-07", {"a"})
        snap = ds.snapshot_for_today(self.path, "2026-12-08", {"a", "b"})
        self.assertEqual(snap, {"a", "b"})
        self.assertEqual(ds.done_today(snap, {"a", "b"}), set())

    def test_survives_unwritable_dir(self):
        import done_snapshot as ds
        bad = Path(self.dir.name) / "file" / "done_snapshot.json"
        (Path(self.dir.name) / "file").write_text("x")  # a file where a dir is needed
        self.assertEqual(ds.snapshot_for_today(bad, "2026-12-07", {"a"}), {"a"})
        self.assertEqual(ds.snapshot_for_today(bad, "2026-12-07", {"a", "b"}), {"a"})


class SummaryShapeTests(unittest.TestCase):
    def test_keys_are_unchanged(self):
        metrics = {"overdue": 1, "due_today": 2, "due_week": 3, "completed_today": 9}
        out = jd.summarize(metrics, [])
        self.assertEqual(set(out), {"overdue", "due_today", "due_week", "meetings_today",
                                    "first_meeting", "summary"})
        out = jd.summarize(metrics, [], "boom")
        self.assertEqual(set(out), {"overdue", "due_today", "due_week", "meetings_today",
                                    "first_meeting", "summary", "calendar_error"})


class SharedParserTests(unittest.TestCase):
    """The parser is one shared module now (joplin_common), imported by Task Sync too.
    Replaces the old parity test against the laptop copy of joplin_task_sync.py."""

    def test_dashboard_uses_the_shared_modules(self):
        self.assertEqual(tp.__name__, "joplin_common.task_parser")
        self.assertEqual(jd.te.__name__, "joplin_common.task_edit")


class RichTextTaskLineTests(unittest.TestCase):
    """Same task line rule as Task Sync: "-", "*" or "+" bullets, "x" or "X" marks."""

    def test_star_plus_and_capital_x_are_tasks(self):
        tasks = tp.parse_tasks("* [ ] one <!-- tid:aaaaaa -->\n+ [X] two\n- [x] three\n-[ ] not a task\n")
        self.assertEqual([(t["text"], t["checked"], t["tid"]) for t in tasks],
                         [("one", False, "aaaaaa"), ("two", True, None), ("three", True, None)])

    def test_merge_counts_done_lines_with_any_bullet(self):
        for line in ("- [x] a", "* [x] a", "+ [X] a", "  - [x] a"):
            self.assertTrue(jd._DONE_LINE_RE.match(line), line)
        self.assertFalse(jd._DONE_LINE_RE.match("- [ ] a"))



class FakeClipper:
    """A tiny Web Clipper: /ping answers `ping`, /folders and /notes need `token`."""

    def __init__(self, ping="JoplinClipperServer", token="x"):
        import threading
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        from urllib.parse import parse_qs, urlsplit
        self.hits = []
        outer = self

        class H(BaseHTTPRequestHandler):
            def do_GET(self):
                u = urlsplit(self.path)
                outer.hits.append(u.path)
                if u.path == "/ping":
                    return self._send(200, ping)
                ok = parse_qs(u.query).get("token") == [token]
                self._send(200 if ok else 403, '{"items": [], "has_more": false}' if ok else "Invalid token")

            def _send(self, code, text):
                body = text.encode()
                self.send_response(code)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *a):
                pass

        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.port = self.srv.server_address[1]
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def close(self):
        self.srv.shutdown()
        self.srv.server_close()


def closed_port():
    import socket
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class JoplinDiscoveryTests(unittest.TestCase):
    """Laptop only: a localhost Joplin that moved port is found; the server's http://joplin:80 never scans.
    Fake servers on free ports, never 41184-41194."""

    def setUp(self):
        self.servers = []
        self.addCleanup(lambda: [s.close() for s in self.servers])
        for name, value in (("JOPLIN_TOKEN", "x"), ("_last_discover", 0.0)):
            patch = mock.patch.object(jd, name, value)
            patch.start()
            self.addCleanup(patch.stop)

    def server(self, **kw):
        s = FakeClipper(**kw)
        self.servers.append(s)
        return s

    def configure(self, base, ports):
        for name, value in (("JOPLIN_URL_CONFIGURED", base), ("JOPLIN_BASE", base), ("CLIPPER_PORTS", ports)):
            patch = mock.patch.object(jd, name, value)
            patch.start()
            self.addCleanup(patch.stop)

    def test_moved_port_is_found_and_the_call_retried(self):
        dead = closed_port()
        other_profile, mine = self.server(token="someone-else"), self.server()
        self.configure(f"http://localhost:{dead}", [dead, other_profile.port, mine.port])
        self.assertEqual(jd.joplin_request("GET", "notes", {"limit": 1}), {"items": [], "has_more": False})
        self.assertEqual(jd.JOPLIN_BASE, f"http://localhost:{mine.port}")

    def test_rejected_token_on_the_configured_port_also_rediscovers(self):
        wrong, mine = self.server(token="someone-else"), self.server()
        self.configure(f"http://localhost:{wrong.port}", [wrong.port, mine.port])
        jd.joplin_request("GET", "notes")
        self.assertEqual(jd.JOPLIN_BASE, f"http://localhost:{mine.port}")

    def test_server_host_never_scans(self):
        mine = self.server()
        self.configure("http://joplin.invalid:80", [mine.port])
        with self.assertRaises(requests.RequestException):
            jd.joplin_request("GET", "notes")
        self.assertEqual(mine.hits, [])

    def test_rediscovery_is_rate_limited(self):
        dead = closed_port()
        self.configure(f"http://localhost:{dead}", [dead])
        with self.assertRaises(requests.ConnectionError):
            jd.joplin_request("GET", "notes")
        mine = self.server()
        jd.CLIPPER_PORTS = [dead, mine.port]
        with self.assertRaises(requests.ConnectionError):
            jd.joplin_request("GET", "notes")          # within 30 s of the last scan: no new scan
        self.assertEqual(mine.hits, [])

    def test_default_ports_and_server_default(self):
        self.assertEqual(list(jd.CLIPPER_PORTS), list(range(41184, 41195)))


class VersionTests(unittest.TestCase):
    def setUp(self):
        import tempfile
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "version.json"
        patch = mock.patch.object(jd, "VERSION_FILE", self.path)
        patch.start()
        self.addCleanup(patch.stop)

    def write(self, **kw):
        import json
        self.path.write_text(json.dumps(kw))

    def test_tagged_build(self):
        self.write(version="v2.3.2", commit="84584d9", built="2026-12-10T00:36:00+00:00")
        v = jd.app.test_client().get("/api/version").get_json()
        self.assertEqual(v, {"version": "v2.3.2", "commit": "84584d9", "built": "2026-12-09T19:36:00-05:00",
                             "label": "v2.3.2 · 84584d9 · built 2026-12-09 19:36"})

    def test_build_without_tag_is_dev_plus_commit(self):
        self.write(version="dev", commit="84584d9", built="2026-12-10T00:36:00+00:00")
        self.assertEqual(jd.load_version()["label"], "dev · 84584d9 · built 2026-12-09 19:36")
        self.write(version="", commit="84584d9", built="")
        self.assertEqual(jd.load_version()["label"], "dev · 84584d9")

    def test_no_file_or_junk_is_dev(self):
        self.assertEqual(jd.load_version(), {"version": "dev", "commit": None, "built": None, "label": "dev"})
        self.write(version="<b>v9</b>", commit="not-a-sha!", built="yesterday")
        self.assertEqual(jd.load_version()["label"], "dev")

    def test_only_version_fields_are_exposed(self):
        self.write(version="v2.3.2", commit="84584d9", built="2026-12-10T00:36:00+00:00", token="secret")
        v = jd.app.test_client().get("/api/version").get_json()
        self.assertEqual(set(v), {"version", "commit", "built", "label"})
        self.assertNotIn("secret", str(v))

class CacheTests(unittest.TestCase):
    """A deploy shows on a normal reload: HTML revalidates, our scripts and styles carry the build in their URL."""
    def setUp(self):
        import tempfile
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "version.json"
        patch = mock.patch.object(jd, "VERSION_FILE", self.path)
        patch.start()
        self.addCleanup(patch.stop)
        self.c = jd.app.test_client()

    def build(self, commit="84584d9"):
        import json
        self.path.write_text(json.dumps({"version": "v2.8.0", "commit": commit, "built": "2026-12-10T00:36:00+00:00"}))

    def test_html_is_no_cache(self):
        self.build()
        for url in ("/", "/static/index.html"):
            r = self.c.get(url)
            self.assertEqual(r.headers["Cache-Control"], "no-cache", url)

    def test_page_urls_carry_the_commit(self):
        self.build()
        page = self.c.get("/").get_data(as_text=True)
        for f in ("app.js", "logic.js", "theme.js", "app.css", "vendor/Sortable.min.js"):
            self.assertIn(f'/static/{f}?v=84584d9"', page, f)
        self.assertNotIn('app.js"', page)
        self.assertIn('<meta name="app-build" content="84584d9">', page)
        self.assertIn('/static/fonts/inter-latin-wght-normal.woff2"', page)   # fonts are not versioned

    def test_next_build_changes_every_url(self):
        self.build("1111111")
        a = self.c.get("/").get_data(as_text=True)
        self.build("2222222")
        b = self.c.get("/").get_data(as_text=True)
        self.assertIn("app.js?v=1111111", a)
        self.assertIn("app.js?v=2222222", b)
        self.assertNotIn("1111111", b.replace("app-build", ""))

    def test_versioned_assets_are_immutable_everything_else_revalidates(self):
        self.build()
        for f in ("app.js", "logic.js", "theme.js", "app.css"):
            r = self.c.get(f"/static/{f}?v=84584d9")
            self.assertEqual(r.status_code, 200, f)
            self.assertEqual(r.headers["Cache-Control"], "public, max-age=31536000, immutable", f)
        for url in ("/static/app.js", "/static/app.js?v=0000000", "/static/themes/frost.json?v=84584d9", "/static/index.html?v=84584d9"):
            self.assertEqual(self.c.get(url).headers["Cache-Control"], "no-cache", url)

    def test_dev_build_is_never_cached_hard(self):
        page = self.c.get("/").get_data(as_text=True)    # no version.json
        self.assertIn('/static/app.js"', page)
        self.assertIn('content="dev"', page)
        self.assertEqual(self.c.get("/static/app.js?v=dev").headers["Cache-Control"], "no-cache")

    def test_no_service_worker(self):
        self.assertEqual(self.c.get("/sw.js").status_code, 404)
        self.assertNotIn("serviceWorker", self.c.get("/static/app.js").get_data(as_text=True))


class SyncStatusTests(unittest.TestCase):
    """Server sync status (last-sync.json) and the Sync now trigger on the shared volume."""
    ORIGIN = {"Origin": "http://localhost"}
    GOOD = {"finished_at": "2026-12-09T18:38:01-05:00", "started_at": "2026-12-09T18:37:58-05:00",
            "reason": "change", "ok": True, "fetched": 2, "updated": 1,
            "counts": {"updated_local": 1}, "summary": "Completed", "error": None}

    def setUp(self):
        import json, tempfile
        self.json = json
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.shared = Path(tmp.name)
        for name, value in (("SHARED_DIR", self.shared), ("DASHBOARD_KEY", "s3cret-key")):
            patch = mock.patch.object(jd, name, value)
            patch.start()
            self.addCleanup(patch.stop)
        self.client = jd.app.test_client()

    def write_status(self, data):
        (self.shared / "last-sync.json").write_text(data if isinstance(data, str) else self.json.dumps(data))

    def status(self):
        resp = self.client.get("/api/sync-status")
        self.assertEqual(resp.status_code, 200)
        self.assertIn("no-cache", resp.headers.get("Cache-Control", ""))
        return resp.get_json()

    def test_missing_file_means_not_available(self):
        self.assertEqual(self.status(), {"available": False, "pending": False, "tasksync": None})

    def test_tasksync_last_pass_rides_along(self):
        (self.shared / "last-tasksync.json").write_text(self.json.dumps(
            {"finished_at": "2026-12-09T18:37:00-05:00", "ok": True, "reason": "timer", "notes_written": 3}))
        ts = self.status()["tasksync"]
        self.assertEqual((ts["finished_at"], ts["ok"], ts["notes_written"]), ("2026-12-09T18:37:00-05:00", True, 3))

    def test_good_status_is_passed_through_cleaned(self):
        self.write_status(self.GOOD)
        st = self.status()
        self.assertTrue(st["available"])
        self.assertEqual(st["finished_at"], "2026-12-09T18:38:01-05:00")
        self.assertEqual((st["reason"], st["ok"], st["fetched"], st["updated"], st["error"]),
                         ("change", True, 2, 1, None))
        self.assertNotIn("summary", st)

    def test_error_status(self):
        self.write_status({**self.GOOD, "ok": False, "error": "x" * 900})
        st = self.status()
        self.assertIs(st["ok"], False)
        self.assertEqual(len(st["error"]), 300)

    def test_bad_files_are_ignored(self):
        for bad in ("not json", "[]", self.json.dumps({**self.GOOD, "finished_at": "yesterday"}),
                    self.json.dumps({**self.GOOD, "finished_at": None}), "{" + " " * 20000 + "}"):
            self.write_status(bad)
            self.assertFalse(self.status()["available"], bad[:30])

    def test_odd_values_are_cleaned(self):
        self.write_status({**self.GOOD, "reason": "<script>", "ok": "yes", "fetched": -3, "updated": True})
        st = self.status()
        self.assertEqual((st["reason"], st["ok"], st["fetched"], st["updated"]), ("unknown", False, 0, 0))

    def test_status_is_readable_without_login(self):
        self.write_status(self.GOOD)
        self.assertTrue(self.status()["available"])

    def test_sync_now_needs_login(self):
        resp = self.client.post("/api/sync-now", headers=self.ORIGIN)
        self.assertEqual(resp.status_code, 403)
        self.assertFalse((self.shared / "sync-now").exists())

    def test_sync_now_writes_the_trigger(self):
        self.client.get("/login?key=s3cret-key")
        resp = self.client.post("/api/sync-now", headers=self.ORIGIN)
        self.assertEqual(resp.status_code, 200)
        body = resp.get_json()
        self.assertTrue(body["ok"])
        self.assertEqual((self.shared / "sync-now").read_text().strip(), body["requested_at"])
        datetime.fromisoformat(body["requested_at"])
        self.assertTrue(self.status()["pending"])

    def test_sync_now_without_shared_volume(self):
        self.client.get("/login?key=s3cret-key")
        with mock.patch.object(jd, "SHARED_DIR", self.shared / "missing"):
            resp = self.client.post("/api/sync-now", headers=self.ORIGIN)
        self.assertEqual(resp.status_code, 503)
        self.assertIn("not set up", resp.get_json()["error"])


if __name__ == "__main__":
    unittest.main()


class SessionFactsTests(unittest.TestCase):
    """Item 0 (v2.3.3): a failed Joplin read never makes the page read-only or 'no calendar'."""

    ORIGIN = {"Origin": "http://localhost"}

    def setUp(self):
        for target in (mock.patch.object(jd, "DASHBOARD_KEY", "s3cret-key"),
                       mock.patch.object(jd, "GCAL_ICAL_URL", "https://calendar.google.com/calendar/ical/x/private-abc/basic.ics")):
            target.start()
            self.addCleanup(target.stop)
        self.client = jd.app.test_client()
        self.client.get("/login?key=s3cret-key")

    def test_failed_data_keeps_write_access_and_calendar(self):
        with mock.patch.object(jd, "joplin_snapshot", side_effect=requests.Timeout()):
            d = self.client.get("/api/data").get_json()
        self.assertFalse(d["connected"])
        self.assertEqual(d["error"], "Joplin API timed out.")
        self.assertIs(d["can_write"], True)
        self.assertIs(d["calendar_configured"], True)
        self.assertEqual(d["calendar_source"], "Google Calendar (iCal)")

    def test_failed_data_without_cookie_is_read_only(self):
        anon = jd.app.test_client()
        with mock.patch.object(jd, "joplin_snapshot", side_effect=requests.ConnectionError()):
            d = anon.get("/api/data").get_json()
        self.assertIs(d["can_write"], False)

    def test_status_needs_no_joplin_and_no_calendar(self):
        with mock.patch.object(jd, "joplin_request", side_effect=AssertionError("no Joplin call")), \
                mock.patch.object(jd.requests, "get", side_effect=AssertionError("no calendar call")):
            resp = self.client.get("/api/status")
        self.assertEqual(resp.status_code, 200)
        d = resp.get_json()
        self.assertEqual((d["can_write"], d["auth_required"], d["calendar_configured"]), (True, True, True))
        self.assertEqual(resp.headers["Cache-Control"], "no-cache")

    def test_calendar_source_never_shows_the_private_url(self):
        self.assertNotIn("private", jd.calendar_source())
        with mock.patch.object(jd, "GCAL_ICAL_URL", "https://cal.example.org/feed.ics?token=abc"):
            self.assertEqual(jd.calendar_source(), "iCal feed (cal.example.org)")
        with mock.patch.object(jd, "GCAL_ICAL_URL", ""):
            self.assertIsNone(jd.calendar_source())


class CalendarCacheTests(unittest.TestCase):
    ICS = (b"BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:x\r\nBEGIN:VEVENT\r\nUID:1\r\nSUMMARY:Standup\r\n"
           b"DTSTART:20261209T150000Z\r\nDTEND:20261209T153000Z\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n")

    def setUp(self):
        for target in (mock.patch.object(jd, "GCAL_ICAL_URL", "https://calendar.google.com/x.ics"),
                       mock.patch.dict(jd._cal_cache, {"at": None, "body": None, "digest": None}),
                       mock.patch.dict(jd._cal_parsed, {"digest": None, "cal": None, "window": None, "events": None})):
            target.start()
            self.addCleanup(target.stop)

    def expire_download(self):
        jd._cal_cache["at"] = -1e9   # older than CAL_CACHE_SECONDS: the next read downloads again

    def test_parse_cache_hit_same_feed(self):
        """Warm cache: no download, no parse, no expansion; the result is the same."""
        ok = fake_response(200, self.ICS.decode())
        with mock.patch.object(jd.requests, "get", return_value=ok), \
                mock.patch.object(jd.icalendar.Calendar, "from_ical", wraps=jd.icalendar.Calendar.from_ical) as parse, \
                mock.patch.object(jd.recurring_ical_events, "of", wraps=jd.recurring_ical_events.of) as expand:
            a = jd.fetch_calendar(date(2026, 12, 9), {}, {})
            b = jd.fetch_calendar(date(2026, 12, 9), {}, {})
        self.assertEqual((parse.call_count, expand.call_count), (1, 1))
        self.assertEqual(a, b)
        self.assertEqual([e["title"] for e in a["today"]], ["Standup"])

    def test_redownload_with_same_bytes_does_not_reparse(self):
        ok = fake_response(200, self.ICS.decode())
        with mock.patch.object(jd.requests, "get", return_value=ok) as get, \
                mock.patch.object(jd.icalendar.Calendar, "from_ical", wraps=jd.icalendar.Calendar.from_ical) as parse:
            jd.fetch_calendar(date(2026, 12, 9), {}, {})
            self.expire_download()
            jd.fetch_calendar(date(2026, 12, 9), {}, {})
        self.assertEqual(get.call_count, 2)
        self.assertEqual(parse.call_count, 1)

    def test_reordered_feed_with_fresh_stamps_does_not_reparse(self):
        """Google re-sends the same calendar with events reordered and new DTSTAMP/LAST-MODIFIED each time."""
        def feed(order, stamp):
            ev = {n: (f"BEGIN:VEVENT\r\nUID:{n}\r\nSUMMARY:E{n}\r\nDTSTAMP:{stamp}\r\nCREATED:{stamp}\r\n"
                      f"LAST-MODIFIED:{stamp}\r\nDTSTART:20261209T1{n}0000Z\r\nDTEND:20261209T1{n}3000Z\r\n"
                      f"END:VEVENT\r\n") for n in "123"}
            return ("BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:x\r\n" + "".join(ev[n] for n in order)
                    + "END:VCALENDAR\r\n")
        one, two = feed("123", "20261209T100000Z"), feed("312", "20261209T100100Z")
        self.assertNotEqual(one, two)
        self.assertEqual(jd._feed_digest(one.encode()), jd._feed_digest(two.encode()))
        with mock.patch.object(jd.requests, "get", side_effect=[fake_response(200, one), fake_response(200, two)]), \
                mock.patch.object(jd.icalendar.Calendar, "from_ical", wraps=jd.icalendar.Calendar.from_ical) as parse:
            a = jd.fetch_calendar(date(2026, 12, 9), {}, {})
            self.expire_download()
            b = jd.fetch_calendar(date(2026, 12, 9), {}, {})
        self.assertEqual(parse.call_count, 1)
        self.assertEqual([e["title"] for e in a["today"]], [e["title"] for e in b["today"]])
        self.assertEqual(len(a["today"]), 3)

    def test_digest_changes_when_an_event_changes(self):
        base = self.ICS
        for changed in (base.replace(b"Standup", b"Retro"), base.replace(b"T150000Z", b"T160000Z"),
                        base.replace(b"END:VEVENT", b"LOCATION:Room 2\r\nEND:VEVENT")):
            self.assertNotEqual(jd._feed_digest(base), jd._feed_digest(changed))
        extra = base.replace(b"END:VCALENDAR", b"BEGIN:VEVENT\r\nUID:2\r\nSUMMARY:New\r\nEND:VEVENT\r\nEND:VCALENDAR")
        self.assertNotEqual(jd._feed_digest(base), jd._feed_digest(extra))

    def test_changed_feed_is_parsed_again(self):
        """Cache miss: the download changed, so the new events show."""
        v2 = self.ICS.replace(b"Standup", b"Retro")
        with mock.patch.object(jd.requests, "get", side_effect=[fake_response(200, self.ICS.decode()),
                                                                 fake_response(200, v2.decode())]), \
                mock.patch.object(jd.icalendar.Calendar, "from_ical", wraps=jd.icalendar.Calendar.from_ical) as parse:
            a = jd.fetch_calendar(date(2026, 12, 9), {}, {})
            self.expire_download()
            b = jd.fetch_calendar(date(2026, 12, 9), {}, {})
        self.assertEqual(parse.call_count, 2)
        self.assertEqual([e["title"] for e in a["today"]], ["Standup"])
        self.assertEqual([e["title"] for e in b["today"]], ["Retro"])

    def test_new_day_expands_again_without_parsing(self):
        ok = fake_response(200, self.ICS.decode())
        with mock.patch.object(jd.requests, "get", return_value=ok), \
                mock.patch.object(jd.icalendar.Calendar, "from_ical", wraps=jd.icalendar.Calendar.from_ical) as parse, \
                mock.patch.object(jd.recurring_ical_events, "of", wraps=jd.recurring_ical_events.of) as expand:
            a = jd.fetch_calendar(date(2026, 12, 9), {}, {})
            b = jd.fetch_calendar(date(2026, 12, 10), {}, {})
        self.assertEqual((parse.call_count, expand.call_count), (1, 2))
        self.assertEqual(len(a["today"]), 1)
        self.assertEqual(b["today"], [])

    def test_colors_follow_settings_on_a_cached_feed(self):
        """Only download, parse and expansion are cached: notebook color rules still apply on every read."""
        ok = fake_response(200, self.ICS.decode())
        with mock.patch.object(jd.requests, "get", return_value=ok), \
                mock.patch.object(jd, "match_event_color", side_effect=[("#111111", "a"), ("#222222", "b")]):
            a = jd.fetch_calendar(date(2026, 12, 9), {}, {})
            b = jd.fetch_calendar(date(2026, 12, 9), {}, {})
        self.assertEqual((a["today"][0]["color"], b["today"][0]["color"]), ("#111111", "#222222"))

    def test_feed_downloaded_once_within_cache_time(self):
        ok = fake_response(200, self.ICS.decode())
        with mock.patch.object(jd.requests, "get", return_value=ok) as get:
            a = jd.fetch_calendar(date(2026, 12, 9), {}, {})
            b = jd.fetch_calendar(date(2026, 12, 9), {}, {})
        self.assertEqual(get.call_count, 1)
        self.assertEqual(len(a["today"]), 1)
        self.assertEqual(a, b)

    def test_failed_download_is_not_cached(self):
        ok = fake_response(200, self.ICS.decode())
        with mock.patch.object(jd.requests, "get", side_effect=[requests.Timeout(), ok]) as get:
            a = jd.fetch_calendar(date(2026, 12, 9), {}, {})
            b = jd.fetch_calendar(date(2026, 12, 9), {}, {})
        self.assertIn("error", a)
        self.assertNotIn("error", b)
        self.assertEqual(get.call_count, 2)


class TaskRevertTests(unittest.TestCase):
    """Item 1 (v2.3.3): every committed change can be undone by its change id, and only that change."""

    ORIGIN = {"Origin": "http://localhost"}
    BODY = ("intro\n"
            "- [ ] Alpha (Owner: Jason, due: 2026-12-14) <!-- tid:aaa111 -->\n"
            "- [ ] Beta (Owner: Jason) <!-- tid:bbb222 -->\n")

    def setUp(self):
        self.joplin = FakeJoplin({"n1": {"id": "n1", "body": self.BODY, "is_todo": 0}})
        tmp = Path(_tempfile.mkdtemp(prefix="dash-test-"))
        self.log = tmp / "task_changes.jsonl"
        for target in (mock.patch.object(jd, "joplin_request", self.joplin),
                       mock.patch.object(jd, "DASHBOARD_KEY", ""),
                       mock.patch.object(jd, "TASK_LOG", self.log),
                       mock.patch.object(jd, "OWNER_LOG", tmp / "owner_changes.jsonl")):
            target.start()
            self.addCleanup(target.stop)
        self.client = jd.app.test_client()

    def post(self, path, **body):
        return self.client.post(path, json=body, headers=self.ORIGIN)

    def plus_one(self, cid="c-plus-one-1"):
        return self.post("/api/task/due", id="aaa111", source_note_id="n1", due="2026-12-15",
                         text="Alpha (Owner: Jason, due: 2026-12-14)", change_id=cid)

    def test_write_echoes_change_id_and_logs_both_lines(self):
        resp = self.plus_one()
        self.assertEqual(resp.get_json()["change_id"], "c-plus-one-1")
        rows = jd.owner_bulk.read_log(self.log)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["op"], "due")
        self.assertIn("due: 2026-12-14", rows[0]["old_line"])
        self.assertIn("due: 2026-12-15", rows[0]["new_line"])

    def test_revert_puts_the_old_line_back(self):
        self.plus_one()
        resp = self.post("/api/task/revert", change_id="c-plus-one-1")
        self.assertEqual(resp.status_code, 200)
        d = resp.get_json()
        self.assertEqual(self.joplin.notes["n1"]["body"], self.BODY)
        self.assertEqual((d["due"], d["done"]), ("2026-12-14", False))
        self.assertEqual(d["text"], "Alpha (Owner: Jason, due: 2026-12-14)")

    def test_revert_twice_writes_once(self):
        self.plus_one()
        self.post("/api/task/revert", change_id="c-plus-one-1")
        puts = len(self.joplin.puts)
        again = self.post("/api/task/revert", change_id="c-plus-one-1")
        self.assertEqual(again.status_code, 200)
        self.assertTrue(again.get_json()["already"])
        self.assertEqual(len(self.joplin.puts), puts)

    def test_revert_refused_when_line_edited_since(self):
        self.plus_one()
        self.joplin.notes["n1"]["body"] = self.joplin.notes["n1"]["body"].replace("Alpha", "Alpha edited")
        puts = len(self.joplin.puts)
        resp = self.post("/api/task/revert", change_id="c-plus-one-1")
        self.assertEqual(resp.status_code, 409)
        self.assertEqual(len(self.joplin.puts), puts)

    def test_revert_done(self):
        self.post("/api/task/complete", tid="bbb222", source_note_id="n1", text="Beta (Owner: Jason)", change_id="c-done-001")
        self.assertIn("[x] Beta", self.joplin.notes["n1"]["body"])
        d = self.post("/api/task/revert", change_id="c-done-001").get_json()
        self.assertEqual(self.joplin.notes["n1"]["body"], self.BODY)
        self.assertFalse(d["done"])

    def test_revert_owner(self):
        self.post("/api/task/owner", id="bbb222", source_note_id="n1", text="Beta (Owner: Jason)", owner="Katie",
                  change_id="c-owner-01")
        self.assertIn("Owner: Katie", self.joplin.notes["n1"]["body"])
        d = self.post("/api/task/revert", change_id="c-owner-01").get_json()
        self.assertEqual(self.joplin.notes["n1"]["body"], self.BODY)
        self.assertEqual(d["owners"], ["Jason"])

    def test_unknown_and_bad_ids(self):
        self.assertEqual(self.post("/api/task/revert", change_id="never-sent").status_code, 404)
        self.assertEqual(self.post("/api/task/revert", change_id="x y").status_code, 400)
        self.assertEqual(self.post("/api/task/due", id="aaa111", source_note_id="n1", due="2026-12-15",
                                   change_id="../bad").status_code, 400)
        self.assertEqual(self.joplin.puts, [])

    def test_revert_needs_auth(self):
        self.plus_one()
        with mock.patch.object(jd, "DASHBOARD_KEY", "k"):
            self.assertEqual(self.post("/api/task/revert", change_id="c-plus-one-1").status_code, 403)

    def test_native_todo_revert(self):
        self.joplin.notes["t1"] = {"id": "t1", "is_todo": 1, "todo_due": 111, "todo_completed": 0}
        self.post("/api/task/due", id="todo-t1", source_note_id="t1", due="2026-12-15", change_id="c-todo-01")
        self.assertNotEqual(self.joplin.notes["t1"]["todo_due"], 111)
        self.assertEqual(self.post("/api/task/revert", change_id="c-todo-01").status_code, 200)
        self.assertEqual(self.joplin.notes["t1"]["todo_due"], 111)


class LocalTodayBucketTests(unittest.TestCase):
    """Moved from test_task_edit.py when task_edit went to joplin_common: it needs the dashboard."""
    NY = ZoneInfo("America/New_York")

    def test_new_york_midnight_decides_today(self):
        from joplin_common import task_edit as te
        # 23:30 on Dec 6 in New York is already Dec 7 in UTC: still Dec 6 here.
        late = datetime(2026, 12, 6, 23, 30, tzinfo=self.NY)
        self.assertEqual(jd.local_today(late), date(2026, 12, 6))
        # 00:10 on Dec 7 in New York is still Dec 7 05:10 UTC.
        early = datetime(2026, 12, 7, 0, 10, tzinfo=self.NY)
        self.assertEqual(jd.local_today(early), date(2026, 12, 7))
        self.assertEqual(te.bucket_for(date(2026, 12, 6), jd.local_today(early)), "overdue")
        self.assertEqual(te.bucket_for(date(2026, 12, 7), jd.local_today(late)), "tomorrow")


class SharedFixtureTests(unittest.TestCase):
    """joplin_common/fixtures/task_lines.json through the dashboard's read path.
    Task Sync's tests read the same file through its own path."""

    def test_extract_tasks_reads_the_fixture(self):
        import json
        cases = json.loads((Path(__file__).parent / "joplin_common" / "fixtures" / "task_lines.json")
                           .read_text())["lines"]
        notes = [{"id": "n1", "title": "Fixture", "parent_id": "f1",
                  "body": "\n".join(c["line"] for c in cases) + "\n"}]
        tasks = jd.extract_tasks(notes, [{"id": "f1", "title": "Work", "parent_id": ""}])
        self.assertEqual(len(tasks), len(cases))
        for t, c in zip(tasks, cases):
            with self.subTest(line=c["line"]):
                self.assertEqual((t["text"], t["checked"]), (c["text"], c["checked"]))
                self.assertEqual(t["due"].isoformat() if t["due"] else None, c["due_iso"])
                self.assertEqual(tp.extract_owners(t["text"]), c["owners"])
