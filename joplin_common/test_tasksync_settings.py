"""Tests for joplin_common/tasksync_settings.py: parsing, bounds, files, triggers."""

import json
import stat
import tempfile
import unittest
from pathlib import Path

from joplin_common import tasksync_settings as t

D = {"interval_minutes": 5, "nudge_enabled": True, "min_gap_seconds": 30, "quiet_minutes": 10}


class ParseTests(unittest.TestCase):
    def test_defaults(self):
        self.assertEqual(t.parse_settings(None), (D, []))
        self.assertEqual(t.parse_settings({}), (D, []))

    def test_valid_values_are_kept_including_the_bounds(self):
        for iv in (1, 60):
            for gap in (10, 600):
                for quiet in (0, 120):
                    raw = {"interval_minutes": iv, "nudge_enabled": False, "min_gap_seconds": gap,
                           "quiet_minutes": quiet}
                    self.assertEqual(t.parse_settings(raw), (raw, []))

    def test_each_invalid_value_falls_back_alone_and_is_reported(self):
        for key, bad in (("interval_minutes", 0), ("interval_minutes", 61), ("interval_minutes", -3),
                         ("interval_minutes", "5"), ("interval_minutes", 2.5), ("interval_minutes", True),
                         ("interval_minutes", None), ("min_gap_seconds", 9), ("min_gap_seconds", 601),
                         ("min_gap_seconds", "30"), ("nudge_enabled", "true"), ("nudge_enabled", 1),
                         ("nudge_enabled", None), ("quiet_minutes", -1), ("quiet_minutes", 121),
                         ("quiet_minutes", "10"), ("quiet_minutes", 2.5), ("quiet_minutes", False)):
            other = "min_gap_seconds" if key != "min_gap_seconds" else "interval_minutes"
            s, p = t.parse_settings({key: bad, other: 20})
            self.assertEqual(s[key], D[key], (key, bad))
            self.assertEqual(s[other], 20)
            self.assertEqual(len(p), 1, (key, bad))
            self.assertIn(key, p[0])

    def test_not_an_object_uses_defaults(self):
        for raw in ([], "x", 5, True):
            s, p = t.parse_settings(raw)
            self.assertEqual(s, D)
            self.assertEqual(len(p), 1)

    def test_quiet_minutes_zero_means_off_and_is_valid(self):
        self.assertEqual(t.parse_settings({"quiet_minutes": 0}), ({**D, "quiet_minutes": 0}, []))

    def test_unknown_keys_are_ignored(self):
        self.assertEqual(t.parse_settings({"other": 1}), (D, []))


class FileTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.f = self.dir / "tasksync-settings.json"

    def test_missing_file_is_defaults_without_a_problem(self):
        self.assertEqual(t.load_settings(self.f), (D, []))

    def test_unreadable_or_huge_file_is_defaults_with_a_problem(self):
        self.f.write_text("{broken")
        s, p = t.load_settings(self.f)
        self.assertEqual((s, len(p)), (D, 1))
        self.f.write_text(" " * (t.MAX_FILE_BYTES + 1))
        self.assertEqual(len(t.load_settings(self.f)[1]), 1)

    def test_live_re_read_sees_the_new_file_every_time(self):
        self.f.write_text(json.dumps({"interval_minutes": 10}))
        self.assertEqual(t.load_settings(self.f)[0]["interval_minutes"], 10)
        self.f.write_text(json.dumps({"interval_minutes": 2}))
        self.assertEqual(t.load_settings(self.f)[0]["interval_minutes"], 2)
        self.f.unlink()
        self.assertEqual(t.load_settings(self.f)[0]["interval_minutes"], 5)

    def test_save_is_atomic_mode_640_and_reads_back(self):
        out = t.save_settings(self.f, {"interval_minutes": 15, "nudge_enabled": False})
        self.assertEqual(out, {"interval_minutes": 15, "nudge_enabled": False, "min_gap_seconds": 30,
                               "quiet_minutes": 10})
        self.assertEqual(t.load_settings(self.f), (out, []))
        self.assertEqual(stat.S_IMODE(self.f.stat().st_mode), 0o640)
        self.assertEqual([p.name for p in self.dir.iterdir()], [self.f.name])   # no temp file left

    def test_save_refuses_bad_values_and_keeps_the_old_file(self):
        t.save_settings(self.f, {"interval_minutes": 15})
        for bad in ({"interval_minutes": 0}, {"min_gap_seconds": 5}, {"nudge_enabled": "no"}, {"quiet_minutes": 121},
                    [], "x", None):
            with self.assertRaises(ValueError, msg=bad):
                t.save_settings(self.f, bad)
        self.assertEqual(t.load_settings(self.f)[0]["interval_minutes"], 15)

    def test_save_to_a_missing_folder_raises_oserror_and_leaves_nothing(self):
        with self.assertRaises(OSError):
            t.save_settings(self.dir / "nope" / "s.json", {})


class TriggerTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.trig = Path(tmp.name) / "tasksync-now"

    def test_take_removes_the_file_once(self):
        self.assertFalse(t.take_trigger(self.trig))
        self.assertTrue(t.write_trigger(self.trig))
        self.assertTrue(t.take_trigger(self.trig))
        self.assertFalse(self.trig.exists())
        self.assertFalse(t.take_trigger(self.trig))

    def test_take_returns_the_first_line(self):
        t.write_trigger(self.trig, "manual\nignored\n")
        self.assertEqual(t.take_trigger_text(self.trig), "manual")
        t.write_trigger(self.trig)
        self.assertEqual(t.take_trigger_text(self.trig), "")
        self.assertIsNone(t.take_trigger_text(self.trig))

    def test_many_writes_are_one_request(self):
        for _ in range(5):
            t.write_trigger(self.trig)
        self.assertTrue(t.take_trigger(self.trig))
        self.assertFalse(t.take_trigger(self.trig))

    def test_keep_existing_leaves_a_waiting_request_alone(self):
        t.write_trigger(self.trig, "manual\n")
        self.assertTrue(t.write_trigger(self.trig, "", keep_existing=True))
        self.assertEqual(self.trig.read_text(), "manual\n")

    def test_write_never_raises(self):
        self.assertFalse(t.write_trigger(self.trig.parent / "nope" / "x"))


class LastTests(unittest.TestCase):
    def test_clean(self):
        raw = {"finished_at": "2026-12-14T12:27:25-05:00", "reason": "manual", "ok": True, "notes_written": 2,
               "error": None, "x": 1}
        self.assertEqual(t.clean_last(raw), {"finished_at": "2026-12-14T12:27:25-05:00", "reason": "manual",
                                             "ok": True, "notes_written": 2, "error": None})

    def test_odd_values_are_neutralised(self):
        c = t.clean_last({"finished_at": "2026-12-14T12:27:25-05:00", "reason": "hack", "ok": "yes",
                          "notes_written": -1, "error": "e" * 1000})
        self.assertEqual((c["reason"], c["ok"], c["notes_written"], len(c["error"])), ("timer", False, 0, 300))

    def test_unusable(self):
        for raw in (None, [], {}, {"finished_at": "nope"}, {"finished_at": 5}):
            self.assertIsNone(t.clean_last(raw))


if __name__ == "__main__":
    unittest.main()
