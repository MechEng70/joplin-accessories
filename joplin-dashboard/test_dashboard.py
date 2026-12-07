"""Tests for the Joplin dashboard. Run: python3 -m unittest -v"""

import importlib.util
import unittest
from datetime import date, datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo
from unittest import mock

import requests

import joplin_dashboard as jd
import task_parser as tp


def fake_response(status, text="", json_data=None):
    resp = requests.Response()
    resp.status_code = status
    resp._content = text.encode()
    resp.url = "http://joplin/notes?token=secret"
    if json_data is not None:
        resp.json = lambda: json_data
    return resp


class JoplinRetryTests(unittest.TestCase):
    def setUp(self):
        sleep = mock.patch.object(jd.time, "sleep")
        self.sleep = sleep.start()
        self.addCleanup(sleep.stop)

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
    ]

    def note(self, title, body, parent="s1", **kw):
        return {"id": title.replace(" ", "")[:32], "title": title, "body": body,
                "parent_id": parent, **kw}

    def test_paths_generated_notes_and_exclusions(self):
        notes = [
            self.note("Meeting", "- [ ] Send draft (Owner: Jason, due: 2026-11-03) <!-- tid:aaaaaa -->\n"
                                 "- [x] Done thing <!-- tid:bbbbbb -->\n- [ ] Untagged task"),
            self.note(tp.TASK_LIST_TITLE, "- [ ] Send draft <!-- tid:aaaaaa -->", parent="r1"),
            self.note("Diary", "- [ ] private", parent="p1"),
        ]
        tasks = jd.extract_tasks(notes, self.FOLDERS)
        self.assertEqual(len(tasks), 3)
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


class CompleteTaskTests(unittest.TestCase):
    def test_untagged_line_found_after_it_moved(self):
        cached_body = "intro\n- [ ] Call Neal\n"
        snap = {"notes": [{"id": "n1", "title": "Mtg", "body": cached_body, "parent_id": ""}],
                "folders": []}
        live_body = "intro\nnew line\n- [ ] Call Neal\n- [ ] Other\n"
        with mock.patch.object(jd, "joplin_snapshot", return_value=snap):
            new = jd.check_untagged_line(live_body, "n1", "line-n1-1")
        self.assertEqual(new, "intro\nnew line\n- [x] Call Neal\n- [ ] Other\n")


MEETINGGUI_SYNC =Path.home() / "Applications/MeetingGui/joplin_task_sync.py"


@unittest.skipUnless(MEETINGGUI_SYNC.exists(), "joplin_task_sync.py not present (e.g. in Docker)")
class ParserParityTests(unittest.TestCase):
    """task_parser.py is a verbatim extract; fail loudly if the original drifts."""

    def test_matches_original(self):
        spec = importlib.util.spec_from_file_location("joplin_task_sync", MEETINGGUI_SYNC)
        orig = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(orig)
        for name in ("TASK_RE", "OWNER_EXPLICIT_RE", "OWNER_BOLD_RE", "OWNER_PLAIN_RE", "DUE_RE"):
            self.assertEqual(getattr(tp, name).pattern, getattr(orig, name).pattern, name)
        for name in ("_UNASSIGNED_OWNERS", "EXCLUDED_NOTE_TITLES", "TASK_LIST_TITLE",
                     "KANBAN_TITLE", "WEEKLY_BOARD_TITLE"):
            self.assertEqual(getattr(tp, name), getattr(orig, name), name)
        samples = ["- [ ] Send it (Owner: Jason / Vipul, Due: 5/3/2026) <!-- tid:abc123 -->",
                   "  - [x] **Neal:** confirm title (due: May 3, 2026)",
                   "- [ ] Speaker 2 drafts (Owner: Speaker 2 drafts, Due: Not specified)"]
        for line in samples:
            self.assertEqual(tp.parse_tasks(line), orig.parse_tasks(line))
            text = tp.parse_tasks(line)[0]["text"]
            self.assertEqual(tp.extract_owners(text), orig.extract_owners(text))
            self.assertEqual(tp.extract_due(text), orig.extract_due(text))
            self.assertEqual(tp._normalize_date(tp.extract_due(text)),
                             orig._normalize_date(orig.extract_due(text)))


if __name__ == "__main__":
    unittest.main()
