"""v2.4.2 Settings > Calendar: calendar_feed.py (pure) and the /api/calendar endpoints.

The calendar link is a secret. These tests pin down that it is never in a response, the page or a log line, which link
wins, the Test link guards, and that a replace or remove applies at the next fetch without a restart."""

import io
import json
import logging
import os
import stat
import tempfile
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path
from unittest import mock

import requests

import calendar_feed as cf
import joplin_dashboard as jd

SAVED = "https://calendar.google.com/calendar/ical/me%40example.com/private-SAVEDsecret123/basic.ics"
ENV = "https://calendar.google.com/calendar/ical/me%40example.com/private-ENVsecret456/basic.ics"
OTHER = "https://calendar.google.com/calendar/ical/team%40example.com/private-NEWsecret789/basic.ics"
SECRETS = ("SAVEDsecret123", "ENVsecret456", "NEWsecret789")


def ics(name, titles, day=None):
    day = day or datetime.now(jd.TZ).date()
    evs = "".join(
        f"BEGIN:VEVENT\r\nUID:{i}@x\r\nSUMMARY:{t}\r\nDTSTART:{day:%Y%m%d}T{14 + i:02d}0000Z\r\n"
        f"DTEND:{day:%Y%m%d}T{14 + i:02d}3000Z\r\nEND:VEVENT\r\n" for i, t in enumerate(titles))
    return (f"BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:x\r\nX-WR-CALNAME:{name}\r\n{evs}END:VCALENDAR\r\n").encode()


class FakeResp:
    def __init__(self, status=200, body=b"", headers=None, chunks=None, raise_mid=None):
        self.status_code = status
        self.headers = headers or {}
        self._chunks = chunks if chunks is not None else [body]
        self._raise_mid = raise_mid
        self.closed = False

    def iter_content(self, _size):
        for c in self._chunks:
            yield c
        if self._raise_mid:
            raise self._raise_mid

    def close(self):
        self.closed = True


def router(feeds):
    """requests.get stand-in: {url: body or FakeResp}. Unknown URLs fail the test."""
    calls = []

    def get(url, **kw):
        calls.append((url, kw))
        r = feeds[url]
        return r if isinstance(r, FakeResp) else FakeResp(200, r)
    get.calls = calls
    return get


# ── Pure module ─────────────────────────────────────────────────────────────

class CheckUrlTests(unittest.TestCase):
    def test_google_https_is_accepted(self):
        self.assertEqual(cf.check_url("  " + SAVED + "\n".strip()), SAVED)
        self.assertEqual(cf.check_url("https://calendar.google.com:443/calendar/ical/x/basic.ics"),
                         "https://calendar.google.com:443/calendar/ical/x/basic.ics")

    def test_refused(self):
        for url, why in [
            ("", "Paste"), (None, "Paste"),
            ("http://calendar.google.com/calendar/ical/x/basic.ics", "https"),
            ("https://evil.example.com/calendar/ical/x/basic.ics", "Google"),
            ("https://calendar.google.com.evil.com/x.ics", "Google"),
            ("https://127.0.0.1/x.ics", "Google"),
            ("https://user:pw@calendar.google.com/x.ics", "user name"),
            ("https://calendar.google.com:8443/x.ics", "port"),
            ("https://calendar.google.com/x .ics", "spaces"),
            ("https://calendar.google.com/x\x00.ics", "hidden"),
            ("https://calendar.google.com/" + "a" * 2100, "too long"),
            ("https://calendar.google.com:99999/x", "valid"),
            ("file:///etc/passwd", "https"),
        ]:
            with self.subTest(url=url):
                with self.assertRaises(cf.CalendarLinkError) as c:
                    cf.check_url(url)
                self.assertIn(why, str(c.exception))
                if url:
                    self.assertNotIn(url, str(c.exception))

    def test_allow_list_is_one_constant(self):
        self.assertEqual(cf.ALLOWED_HOSTS, frozenset({"calendar.google.com"}))
        cf.check_url("https://cal.example.org/x.ics", allowed_hosts={"cal.example.org"})


class SecretFileTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "secrets" / "calendar.json"

    def test_save_is_private_and_atomic(self):
        cf.save(self.path, SAVED)
        self.assertEqual(stat.S_IMODE(self.path.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(self.path.parent.stat().st_mode), 0o700)
        self.assertEqual(self.path.stat().st_uid, os.getuid())
        self.assertEqual(json.loads(self.path.read_text()), {"url": SAVED})
        cf.save(self.path, OTHER)
        self.assertEqual(cf.load_saved(self.path), OTHER)
        self.assertEqual(sorted(p.name for p in self.path.parent.iterdir()), ["calendar.json"])  # no temp left

    def test_failed_write_keeps_the_old_link(self):
        cf.save(self.path, SAVED)
        with mock.patch.object(cf.os, "replace", side_effect=OSError("disk full")), self.assertRaises(OSError):
            cf.save(self.path, OTHER)
        self.assertEqual(cf.load_saved(self.path), SAVED)
        self.assertEqual(sorted(p.name for p in self.path.parent.iterdir()), ["calendar.json"])

    def test_load_missing_broken_or_empty(self):
        self.assertIsNone(cf.load_saved(self.path))
        self.path.parent.mkdir()
        for text in ("not json", "[]", '{"url": ""}', '{"url": 5}', "{}"):
            self.path.write_text(text)
            self.assertIsNone(cf.load_saved(self.path), text)

    def test_remove(self):
        self.assertFalse(cf.remove(self.path))
        cf.save(self.path, SAVED)
        self.assertTrue(cf.remove(self.path))
        self.assertFalse(self.path.exists())

    def test_precedence(self):
        self.assertEqual(cf.resolve(SAVED, ENV), (SAVED, "file"))
        self.assertEqual(cf.resolve(None, ENV), (ENV, "env"))
        self.assertEqual(cf.resolve(None, ""), (None, None))


class FetchGuardTests(unittest.TestCase):
    def test_plain_download_without_auto_redirects(self):
        get = router({SAVED: ics("Work", ["A"])})
        self.assertIn(b"X-WR-CALNAME:Work", cf.fetch(SAVED, get=get))
        self.assertEqual(get.calls[0][1]["allow_redirects"], False)
        self.assertEqual(get.calls[0][1]["timeout"], 10)
        self.assertTrue(get.calls[0][1]["stream"])

    def test_redirect_on_allowed_host_is_followed(self):
        hop = "https://calendar.google.com/calendar/ical/moved/basic.ics"
        get = router({SAVED: FakeResp(302, headers={"Location": "/calendar/ical/moved/basic.ics"}),
                      hop: ics("Work", [])})
        self.assertIn(b"Work", cf.fetch(SAVED, get=get))

    def test_redirect_off_host_is_refused(self):
        for loc in ("https://evil.example.com/x.ics", "http://calendar.google.com/x.ics", "//evil.example.com/x"):
            with self.subTest(loc=loc):
                first = FakeResp(302, headers={"Location": loc})
                get = router({SAVED: first})
                with self.assertRaises(cf.CalendarFetchError) as c:
                    cf.fetch(SAVED, get=get)
                self.assertIn("redirects to another site", str(c.exception))
                self.assertEqual(len(get.calls), 1)
                self.assertTrue(first.closed)

    def test_redirect_loop_stops(self):
        get = router({SAVED: FakeResp(302, headers={"Location": SAVED})})
        with self.assertRaises(cf.CalendarFetchError):
            cf.fetch(SAVED, get=get)
        self.assertEqual(len(get.calls), cf.MAX_REDIRECTS + 1)

    def test_oversize_by_header_and_by_stream(self):
        big = FakeResp(200, headers={"Content-Length": str(cf.MAX_BYTES + 1)}, chunks=[b"x"])
        with self.assertRaises(cf.CalendarFetchError) as c:
            cf.fetch(SAVED, get=router({SAVED: big}))
        self.assertIn("larger than 20 MB", str(c.exception))
        sneaky = FakeResp(200, chunks=[b"x" * 1024] * 11)  # no Content-Length, 11 KB against a 10 KB cap
        with self.assertRaises(cf.CalendarFetchError):
            cf.fetch(SAVED, get=router({SAVED: sneaky}), max_bytes=10 * 1024)

    def test_timeout_connect_read_and_total(self):
        def slow(url, **kw):
            raise requests.ConnectTimeout("HTTPSConnectionPool(host='calendar.google.com'): " + url)
        with self.assertRaises(cf.CalendarFetchError) as c:
            cf.fetch(SAVED, get=slow)
        self.assertIn("within 10 s", str(c.exception))
        self.assertNotIn("SAVEDsecret", str(c.exception))
        mid = FakeResp(200, chunks=[b"BEGIN"], raise_mid=requests.ReadTimeout("read timed out"))
        with self.assertRaises(cf.CalendarFetchError):
            cf.fetch(SAVED, get=router({SAVED: mid}))
        # A server that trickles bytes forever: the whole download has a 10 s budget too.
        ticks = iter([0, 4, 8, 12, 16])
        trickle = FakeResp(200, chunks=[b"a", b"b", b"c", b"d"])
        with self.assertRaises(cf.CalendarFetchError) as c:
            cf.fetch(SAVED, get=router({SAVED: trickle}), clock=lambda: next(ticks))
        self.assertIn("No complete answer within 10 s", str(c.exception))

    def test_http_error_and_connection_error_hide_the_link(self):
        with self.assertRaises(cf.CalendarFetchError) as c:
            cf.fetch(SAVED, get=router({SAVED: FakeResp(404)}))
        self.assertEqual(str(c.exception), "The server answered HTTP 404.")

        def down(url, **kw):
            raise requests.ConnectionError(f"Max retries exceeded with url: {url}")
        with self.assertRaises(cf.CalendarFetchError) as c:
            cf.fetch(SAVED, get=down)
        self.assertNotIn("secret", str(c.exception))

    def test_env_link_may_redirect_on_its_own_host_only(self):
        self.assertEqual(cf.hosts_for("http://127.0.0.1:9/cal.ics"), cf.ALLOWED_HOSTS | {"127.0.0.1"})


class NameAndRedactTests(unittest.TestCase):
    def test_calendar_name(self):
        self.assertEqual(cf.calendar_name(ics("Jason Work", [])), "Jason Work")
        folded = b"BEGIN:VCALENDAR\r\nX-WR-CALNAME;VALUE=TEXT:Team\\, Ops \r\n and more\\nstuff\r\nEND:VCALENDAR\r\n"
        self.assertEqual(cf.calendar_name(folded), "Team, Ops and more stuff")
        self.assertIsNone(cf.calendar_name(b"BEGIN:VCALENDAR\r\nEND:VCALENDAR\r\n"))
        self.assertEqual(len(cf.calendar_name(b"X-WR-CALNAME:" + b"n" * 500)), cf.NAME_MAX_CHARS)

    def test_redact(self):
        text = (f"fail {SAVED} and {ENV} via GET /calendar/ical/me%40example.com/private-x/basic.ics HTTP/1.1 "
                f"and http://cal.example.org/feed?token=t")
        out = cf.redact(text, ["http://cal.example.org/feed?token=t"])
        for s in SECRETS + ("private-x", "token=t"):
            self.assertNotIn(s, out)
        self.assertEqual(out.count(cf.REDACTED), 4)


# ── Server ──────────────────────────────────────────────────────────────────

class CalendarApiBase(unittest.TestCase):
    ORIGIN = {"Origin": "http://localhost"}
    KEY = "cal-test-key"
    ENV_URL = ENV

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.secret = self.dir / "secrets" / "calendar.json"
        snap = {"folders": [], "notes": [], "at": 0, "fetched_at": datetime.now(jd.TZ)}
        self.feeds = {SAVED: ics("Saved cal", ["Saved standup"]), ENV: ics("Env cal", ["Env standup", "Env retro"]),
                      OTHER: ics("Other cal", ["Other planning"])}
        self.get = router(self.feeds)
        for target in (mock.patch.object(jd, "CALENDAR_SECRET_FILE", self.secret),
                       mock.patch.object(jd, "GCAL_ICAL_URL", self.ENV_URL),
                       mock.patch.object(jd, "DASHBOARD_KEY", self.KEY),
                       mock.patch.object(jd, "SETTINGS_FILE", self.dir / "settings.json"),
                       mock.patch.object(jd, "SHARED_DIR", self.dir / "shared"),
                       mock.patch.object(jd, "joplin_snapshot", return_value=snap),
                       mock.patch.object(jd.requests, "get", self.get),
                       mock.patch.dict(jd._cal_cache, {"at": None, "body": None, "digest": None}),
                       mock.patch.dict(jd._cal_parsed, {"digest": None, "cal": None, "window": None, "events": None}),
                       mock.patch.dict(jd._cal_status, {"ok_at": None, "name": None, "events": None, "error": None}),
                       mock.patch.object(jd, "_cal_tests", jd.deque()),
                       mock.patch.object(jd, "_seen_links", jd.deque(maxlen=20))):
            target.start()
            self.addCleanup(target.stop)
        jd._cal_cache.pop("url", None)
        self.client = jd.app.test_client()
        self.client.get(f"/login?key={self.KEY}")

    def status(self):
        r = self.client.get("/api/calendar")
        self.assertEqual(r.status_code, 200)
        return r.get_json()

    def save(self, url):
        return self.client.post("/api/calendar/link", json={"url": url}, headers=self.ORIGIN)

    def try_link(self, url):
        return self.client.post("/api/calendar/test", json={"url": url}, headers=self.ORIGIN)

    def today_titles(self):
        d = self.client.get("/api/data").get_json()
        return [e["title"] for e in d["calendar"]["today"]]


class CalendarPrecedenceTests(CalendarApiBase):
    def test_env_link_when_no_file(self):
        st = self.status()
        self.assertEqual((st["set"], st["source"], st["env_fallback"], st["name"], st["events"], st["connected"]),
                         (True, "env", True, "Env cal", 2, True))
        self.assertIsNotNone(st["last_ok_at"])
        self.assertEqual(self.today_titles(), ["Env standup", "Env retro"])

    def test_file_wins_over_env(self):
        cf.save(self.secret, SAVED)
        st = self.status()
        self.assertEqual((st["source"], st["name"], st["events"]), ("file", "Saved cal", 1))
        self.assertEqual(self.today_titles(), ["Saved standup"])

    def test_neither_means_off(self):
        with mock.patch.object(jd, "GCAL_ICAL_URL", ""):
            st = self.status()
            self.assertEqual((st["set"], st["source"], st["env_fallback"], st["connected"]), (False, None, False, False))
            d = self.client.get("/api/data").get_json()
            self.assertIs(d["calendar_configured"], False)
            self.assertEqual(d["calendar"]["today"], [])
            self.assertEqual(self.client.get("/api/status").get_json()["calendar_configured"], False)
        self.assertEqual(self.get.calls, [])

    def test_replace_takes_effect_without_restart(self):
        self.assertEqual(self.today_titles(), ["Env standup", "Env retro"])   # env link, now cached
        r = self.save(OTHER)
        self.assertEqual(r.status_code, 200)
        st = r.get_json()
        self.assertEqual((st["source"], st["name"], st["events"]), ("file", "Other cal", 1))
        self.assertEqual(self.today_titles(), ["Other planning"])  # same process, cache had the env feed
        self.assertEqual(stat.S_IMODE(self.secret.stat().st_mode), 0o600)

    def test_remove_falls_back_to_env(self):
        self.save(OTHER)
        self.assertEqual(self.today_titles(), ["Other planning"])
        r = self.client.delete("/api/calendar/link", headers=self.ORIGIN)
        self.assertEqual(r.status_code, 200)
        st = r.get_json()
        self.assertEqual((st["set"], st["source"], st["name"]), (True, "env", "Env cal"))
        self.assertFalse(self.secret.exists())
        self.assertEqual(self.today_titles(), ["Env standup", "Env retro"])

    def test_remove_without_env_turns_it_off(self):
        with mock.patch.object(jd, "GCAL_ICAL_URL", ""):
            self.save(SAVED)
            st = self.client.delete("/api/calendar/link", headers=self.ORIGIN).get_json()
            self.assertEqual((st["set"], st["source"]), (False, None))
            self.assertEqual(self.today_titles(), [])

    def test_failed_download_is_reported_redacted(self):
        def down(url, **kw):
            raise requests.ConnectionError(f"HTTPSConnectionPool: Max retries exceeded with url: {url}")
        with mock.patch.object(jd.requests, "get", down):
            st = self.status()
        self.assertEqual((st["connected"], st["set"]), (False, True))
        self.assertIn("Could not connect", st["error"])
        self.assertNotIn("secret", json.dumps(st))

    def test_summary_keeps_its_six_fields(self):
        d = self.client.get("/api/summary").get_json()
        self.assertEqual(set(d), {"overdue", "due_today", "due_week", "meetings_today", "first_meeting", "summary"})
        self.assertEqual(d["meetings_today"], 2)


class CalendarGuardTests(CalendarApiBase):
    def test_every_endpoint_needs_the_key(self):
        anon = jd.app.test_client()
        self.assertEqual(anon.get("/api/calendar").status_code, 403)
        self.assertEqual(anon.post("/api/calendar/test", json={"url": OTHER}, headers=self.ORIGIN).status_code, 403)
        self.assertEqual(anon.post("/api/calendar/link", json={"url": OTHER}, headers=self.ORIGIN).status_code, 403)
        self.assertEqual(anon.delete("/api/calendar/link", headers=self.ORIGIN).status_code, 403)
        # The cookie alone is not enough for writes: same-origin too, like every other write.
        self.assertEqual(self.client.post("/api/calendar/link", json={"url": OTHER}).status_code, 403)
        self.assertFalse(self.secret.exists())

    def test_link_is_checked_before_saving(self):
        for bad in ("http://calendar.google.com/calendar/ical/x/basic.ics", "https://evil.example.com/x.ics", ""):
            r = self.save(bad)
            self.assertEqual(r.status_code, 400, bad)
        self.assertFalse(self.secret.exists())

    def test_test_link_reports_without_saving(self):
        r = self.try_link(OTHER)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.get_json(), {"ok": True, "name": "Other cal", "events": 1, "window_days": 14})
        self.assertFalse(self.secret.exists())
        self.assertEqual(self.status()["source"], "env")

    def test_test_link_guards(self):
        cases = {
            "http": ("http://calendar.google.com/calendar/ical/x/basic.ics", 400, "https"),
            "wrong host": ("https://evil.example.com/calendar/ical/x/basic.ics", 400, "Google"),
        }
        for name, (url, code, why) in cases.items():
            with self.subTest(name):
                r = self.try_link(url)
                self.assertEqual(r.status_code, code)
                self.assertIn(why, r.get_json()["error"])
        self.assertEqual(self.get.calls, [])  # refused before any download
        self.feeds[OTHER] = FakeResp(302, headers={"Location": "https://evil.example.com/steal"})
        r = self.try_link(OTHER)
        self.assertEqual(r.status_code, 502)
        self.assertIn("redirects to another site", r.get_json()["error"])
        self.feeds[OTHER] = FakeResp(200, headers={"Content-Length": str(30 * 1024 * 1024)})
        r = self.try_link(OTHER)
        self.assertEqual((r.status_code, "larger than 20 MB" in r.get_json()["error"]), (502, True))

        def slow(url, **kw):
            self.assertEqual(kw["timeout"], 10)
            raise requests.ReadTimeout(f"timed out: {url}")
        with mock.patch.object(jd.requests, "get", slow):
            r = self.try_link(OTHER)
        self.assertEqual(r.status_code, 502)
        self.assertIn("within 10 s", r.get_json()["error"])
        self.feeds[OTHER] = b"<html>not a calendar</html>"
        self.assertEqual(self.try_link(OTHER).status_code, 422)

    def test_test_link_is_rate_limited(self):
        codes = [self.try_link(OTHER).status_code for _ in range(jd.CAL_TEST_LIMIT + 1)]
        self.assertEqual(codes, [200] * jd.CAL_TEST_LIMIT + [429])
        self.assertEqual(len(self.get.calls), jd.CAL_TEST_LIMIT)
        self.assertTrue(jd._cal_test_allowed(now=10 ** 9))  # a minute later it works again


class CalendarLinkNeverLeaksTests(CalendarApiBase):
    """The link is in no response body, no page and no log line, whichever source it comes from."""

    def setUp(self):
        super().setUp()
        self.logbuf = io.StringIO()
        handler = logging.StreamHandler(self.logbuf)
        handler.setFormatter(logging.Formatter("%(name)s %(message)s"))
        handler.setLevel(logging.DEBUG)
        loggers = [logging.getLogger(), *(logging.getLogger(n) for n in jd.REDACTED_LOGGERS)]
        olds = [(lg, lg.level) for lg in loggers]
        for lg in loggers:
            lg.addHandler(handler)
            lg.setLevel(logging.DEBUG)

        def undo():
            for lg, lvl in olds:
                lg.removeHandler(handler)
                lg.setLevel(lvl)
        self.addCleanup(undo)

    def assert_clean(self, text, where):
        for s in SECRETS:
            self.assertNotIn(s, text, f"{s} leaked in {where}")

    def every_response(self):
        out = []
        for path in ("/", "/api/settings", "/api/status", "/api/data", "/api/summary", "/api/calendar",
                     "/api/version", "/api/sync-status", "/api/task-sync/views", "/static/app.js",
                     "/static/index.html"):
            r = self.client.get(path)
            out.append((path, r.get_data(as_text=True)))
            r.close()
        return out

    def test_no_leak_from_any_source(self):
        cf.save(self.secret, SAVED)
        bodies = self.every_response()
        bodies.append(("test", self.try_link(OTHER).get_data(as_text=True)))
        bodies.append(("save", self.save(OTHER).get_data(as_text=True)))
        bodies += self.every_response()
        bodies.append(("delete", self.client.delete("/api/calendar/link", headers=self.ORIGIN).get_data(as_text=True)))
        bodies += self.every_response()   # env link now
        for where, body in bodies:
            self.assert_clean(body, where)
        settings = (self.dir / "settings.json")
        if settings.exists():
            self.assert_clean(settings.read_text(), "settings.json")
        self.assert_clean(self.logbuf.getvalue(), "log")
        self.assertIn("calendar link replaced", self.logbuf.getvalue())

    def test_errors_and_tracebacks_are_redacted(self):
        cf.save(self.secret, SAVED)

        def down(url, **kw):
            raise requests.ConnectionError(f"HTTPSConnectionPool(host='calendar.google.com'): url: {url}")
        with mock.patch.object(jd.requests, "get", down):
            bodies = self.every_response()
        for where, body in bodies:
            self.assert_clean(body, where)
        # Anything that logs a link, a urllib3-style path line, or a traceback holding the link is scrubbed.
        jd.log.warning("feed %s failed", SAVED)
        logging.getLogger("urllib3.connectionpool").debug(
            '%s://%s:%s "%s %s %s" %s', "https", "calendar.google.com", 443, "GET",
            "/calendar/ical/me%40example.com/private-NEWsecret789/basic.ics", "HTTP/1.1", 200)
        try:
            raise RuntimeError(f"boom {ENV}")
        except RuntimeError:
            jd.log.exception("unexpected")
        logging.getLogger("werkzeug").info('"GET /login?key=%s HTTP/1.1" 302', self.KEY)
        text = self.logbuf.getvalue()
        self.assert_clean(text, "log")
        self.assertNotIn(self.KEY, text)
        self.assertIn("<calendar feed>", text)
        self.assertIn("RuntimeError", text)

    def test_safe_err_scrubs_every_source(self):
        cf.save(self.secret, SAVED)
        jd.calendar_link()
        odd_env = "https://cal.example.org/feed.ics?token=ENVsecret456"
        with mock.patch.object(jd, "GCAL_ICAL_URL", odd_env):
            out = jd.safe_err(RuntimeError(f"a {SAVED} b {odd_env} c {OTHER}"))
        self.assert_clean(out, "safe_err")
        self.assertEqual(out.count("<calendar feed>"), 3)

    def test_page_html_has_no_link(self):
        cf.save(self.secret, SAVED)
        self.status()
        html = self.client.get("/").get_data(as_text=True)
        self.assert_clean(html, "page")
        self.assertNotIn("calendar.google.com/calendar/ical", html)


if __name__ == "__main__":
    unittest.main()
