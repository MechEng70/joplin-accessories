"""Quiet period for source-note writes, and the write audit in sync.log (T40).

Found 2026-12-18: about 5 Joplin conflict copies a day. A note made on the laptop (recorder or
a Claude chat) synced up; Task Sync injected tids within a minute; the laptop edited the note
again before it pulled that write, and Joplin made a conflict copy (cb2e82ed, 72c353be,
e88cfc1d). The laptop pulled only every 30 minutes.

Rules tested here:
- A source note edited less than quiet_minutes ago gets no write from Task Sync. Its tasks
  show on the 00 notes at once (tids in memory, tid_pending), matched by text each pass.
- The first pass after the quiet period writes the same tids the lists already show, once.
- A completion or an edit from a list or board on a young note is held, not lost: the task
  stays closed (or edited) on the lists and the write lands after the quiet period.
- A pending line rewritten in the note stays on the lists as a new task; the pending tid is
  dropped, never marked completed.
- No Rich Text churn: markers the editor strips after they landed are never written back.
- Every source write is logged with the note id and the reason; held writes too.

Run: python3 -m unittest  (from joplin-task-sync/)
"""

import json
import logging
import time
import unittest
from types import SimpleNamespace
from unittest import mock

import joplin_task_sync as jts
from test_later_column import column_of, move_card
from test_reopen import ReopenCase, strip_markers
from test_views_sync import KB

MIN = 60_000


class QuietCase(ReopenCase):
    def run_at(self, minutes_later: float = 0, quiet: int = 10, **kw):
        """A pass with the quiet period on, `minutes_later` after now. Notes made or edited
        in the test are "now", so they are young until minutes_later reaches `quiet`."""
        now = int(time.time() * 1000) + int(minutes_later * MIN)
        logging.disable(logging.NOTSET)                 # the shared test modules silence logging
        self.addCleanup(logging.disable, logging.CRITICAL)
        with self.assertLogs(jts.log, "INFO") as cm:
            state = self.run_sync(quiet_minutes=quiet, now_ms=now, **kw)
        self.logged = getattr(self, "logged", []) + cm.output
        return state

    def writes_to(self, nid: str) -> int:
        return sum(1 for n, _ in self.j.writes if n == nid)

    def log_text(self) -> str:
        """Everything run_at passes logged."""
        return "\n".join(getattr(self, "logged", []))

    def open_on_list(self, text: str) -> list[str]:
        """Open tids whose text has `text`, each checked to be on the 00 notes."""
        tids = self.open_tasks_for(text)
        for tid in tids:
            self.assertTrue(self.on_list(tid), tid)
        return tids


class HeldInjectionTests(QuietCase):
    def setUp(self):
        super().setUp()
        self.nid = self.j.add("Lab call", "- [ ] Call the lab (Owner: Jason)\n", self.ae)

    def test_young_note_gets_no_write_but_its_task_shows(self):
        self.run_at()
        self.assertEqual(self.writes_to(self.nid), 0)
        self.assertNotIn("tid:", self.j.body(self.nid))
        [tid] = self.open_on_list("Call the lab")
        self.assertTrue(self.rec(tid)["tid_pending"])
        self.assertIn(self.nid, self.summary["held"])
        self.assertIn(f"tid injection [{tid}]", self.summary["held"][self.nid][0])
        self.assertIn(self.nid, jts.load_state()["held_notes"])

    def test_first_pass_after_the_quiet_period_writes_the_same_tid_once(self):
        self.run_at()
        [tid] = self.open_on_list("Call the lab")
        self.run_at(5)                                  # still young: held again, same task
        self.assertEqual(self.writes_to(self.nid), 0)
        self.assertEqual(self.open_on_list("Call the lab"), [tid])
        self.run_at(11)
        self.assertEqual(self.writes_to(self.nid), 1)
        self.assertEqual(self.tid_of(self.nid), tid)
        self.assertNotIn("tid_pending", self.rec(tid))
        self.assertEqual(jts.load_state()["held_notes"], {})
        self.assertIn(f"Source write {self.nid} 'Lab call': tid injection [{tid}]", self.log_text())
        for later in (12, 30, 60):                      # nothing more to write
            self.run_at(later)
        self.assertEqual(self.writes_to(self.nid), 1)
        self.assertEqual(self.open_on_list("Call the lab"), [tid])

    def test_held_note_is_read_again_though_its_time_is_unchanged(self):
        self.run_at()
        self.j.reads.clear()
        self.run_at(11)
        self.assertIn(self.nid, self.j.reads)
        self.assertEqual(self.writes_to(self.nid), 1)

    def test_quiet_zero_writes_at_once(self):
        self.run_at(quiet=0)
        self.assertEqual(self.writes_to(self.nid), 1)
        self.assertNotIn("tid_pending", self.rec(self.tid_of(self.nid)))
        self.assertEqual(self.summary["held"], {})

    def test_dry_run_lists_the_held_note_and_writes_nothing(self):
        self.run_at(dry_run=True)
        self.assertEqual(self.j.writes, [])
        self.assertIn("Source notes held (edited within the quiet period, written by a later pass): 1",
                      self.summary["plan"])
        self.assertIn("'Lab call'", self.summary["plan"])
        self.assertIn("tid injection [", self.summary["plan"])


class RewrittenPendingLineTests(QuietCase):
    def test_rewritten_line_stays_on_the_lists_as_a_new_task(self):
        nid = self.j.add("Vendor call", "- [ ] Call the lab (Owner: Jason)\n", self.ae)
        self.run_at()
        [old] = self.open_on_list("Call the lab")
        # The laptop rewrites the line before the tid was ever written.
        self.j.edit(nid, "- [ ] Email the vendor about the March pricing sheet (Owner: Katie)\n")
        self.run_at(1)
        self.assertNotIn(old, jts.load_state()["tasks"])          # dropped, not completed
        self.assertEqual(self.open_tasks_for("Call the lab"), [])
        [new] = self.open_on_list("Email the vendor")
        self.assertNotEqual(new, old)
        self.assertTrue(self.rec(new)["tid_pending"])
        self.assertEqual(self.writes_to(nid), 0)
        self.run_at(12)
        self.assertEqual(self.writes_to(nid), 1)
        self.assertEqual(self.tid_of(nid), new)
        self.assertEqual(self.open_on_list("Email the vendor"), [new])
        self.assertNotIn("tid_pending", self.rec(new))

    def test_lightly_edited_line_keeps_its_pending_tid(self):
        nid = self.j.add("Vendor call", "- [ ] Call the lab about the sample results (Owner: Jason)\n", self.ae)
        self.run_at()
        [tid] = self.open_on_list("Call the lab")
        self.j.edit(nid, "- [ ] Call the lab about the sample results today (Owner: Jason)\n")
        self.run_at(1)
        self.assertEqual(self.open_on_list("Call the lab"), [tid])
        self.run_at(12)
        self.assertEqual(self.tid_of(nid), tid)

    def test_unticked_lines_are_never_hidden_while_held(self):
        nid = self.j.add("Two items", "- [ ] Call the lab (Owner: Jason)\n- [ ] Book the room (Owner: Katie)\n",
                         self.ae)
        self.run_at()
        self.j.edit(nid, "- [ ] Phone the histology lab instead (Owner: Jason)\n- [ ] Book the room (Owner: Katie)\n")
        self.run_at(2)
        self.assertEqual(len(self.open_on_list("Phone the histology lab")), 1)
        self.assertEqual(len(self.open_on_list("Book the room")), 1)
        self.assertEqual(self.writes_to(nid), 0)


class HeldViewWriteTests(QuietCase):
    """md_note was made in setUp, so it is young at minutes_later 0."""

    def test_completion_on_a_young_note_is_retried_later_not_lost(self):
        self.tick_in_list(self.t_md)
        self.run_at()
        self.assertEqual(self.writes_to(self.md_note), 0)
        rec = self.rec(self.t_md)
        self.assertTrue(rec["completed"] and rec["done_pending"])
        self.assertFalse(self.on_list(self.t_md))
        self.assertIn("completion [", self.summary["held"][self.md_note][0])
        self.run_at(5)                                   # still young: held, still closed
        self.assertEqual(self.writes_to(self.md_note), 0)
        self.assertTrue(self.rec(self.t_md)["completed"])
        self.assertFalse(self.on_list(self.t_md))
        self.assertEqual(self.summary["reopened"], [])
        self.run_at(11)
        self.assertTrue(self.src_line(self.md_note).startswith("- [x] Send the SOW"))
        self.assertNotIn("done_pending", self.rec(self.t_md))
        self.assertIn(f"Source write {self.md_note} 'Medara kickoff': completion retry [{self.t_md}]",
                      self.log_text())

    def test_list_edit_on_a_young_note_waits_then_lands(self):
        lines = self.j.body(self.tl).splitlines()
        i = next(i for i, l in enumerate(lines) if f"tid:{self.t_md}" in l)
        lines[i] = lines[i].replace("Send the SOW", "Send the signed SOW")
        self.j.edit(self.tl, "\n".join(lines) + "\n")
        self.run_at()
        self.assertEqual(self.writes_to(self.md_note), 0)
        self.assertIn("Send the signed SOW", self.lines_with(self.tl, self.t_md)[0])   # lists show it
        self.run_at(5)
        self.assertEqual(self.writes_to(self.md_note), 0)
        self.assertIn("Send the signed SOW", self.lines_with(self.tl, self.t_md)[0])
        self.run_at(11)
        self.assertIn("Send the signed SOW", self.src_line(self.md_note))
        self.assertEqual(self.conflicts(), [])
        self.assertIn(f"Source write {self.md_note} 'Medara kickoff': edit [{self.t_md}] from", self.log_text())

    def test_kanban_move_on_a_young_note_waits_then_lands(self):
        kb = self.note(KB, self.fm)
        cols = [c for c in jts.parse_kanban_columns(self.j.body(kb))
                if c != column_of(self.j.body(kb), self.t_md) and c.lower() != "done"]
        target = cols[0]
        self.j.edit(kb, move_card(self.j.body(kb), self.t_md, target))
        before = self.src_line(self.md_note)
        self.run_at()
        self.assertEqual(self.src_line(self.md_note), before)
        self.assertEqual(column_of(self.j.body(kb), self.t_md), target)
        self.run_at(11)
        self.assertNotEqual(self.src_line(self.md_note), before)
        self.assertEqual(column_of(self.j.body(kb), self.t_md), target)
        self.assertEqual(self.conflicts(), [])

    def test_completion_on_a_quiet_note_is_written_and_logged(self):
        self.tick_in_list(self.t_md)
        self.run_at(11)
        self.assertTrue(self.src_line(self.md_note).startswith("- [x] Send the SOW"))
        self.assertIn(f"Source write {self.md_note} 'Medara kickoff': completion [{self.t_md}] from task list",
                      self.log_text())


class NoRichTextChurnTests(QuietCase):
    def test_markers_stripped_after_they_landed_are_never_written_back(self):
        self.j.edit(self.md_note, strip_markers(self.j.body(self.md_note)))
        for later in (0, 5, 11, 30, 60):
            self.run_at(later)
        self.assertEqual(self.writes_to(self.md_note), 0)
        self.assertEqual(self.open_on_list("Send the SOW"), [self.t_md])
        self.assertNotIn("tid_pending", self.rec(self.t_md))

    def test_injection_lands_once_even_if_the_editor_strips_it_after(self):
        nid = self.j.add("Lab call", "- [ ] Call the lab (Owner: Jason)\n", self.ae)
        self.run_at()
        self.run_at(11)
        [tid] = self.open_on_list("Call the lab")
        self.j.edit(nid, strip_markers(self.j.body(nid)))       # Rich Text save on the laptop
        for later in (12, 25, 40):
            self.run_at(later)
        self.assertEqual(self.writes_to(nid), 1)
        self.assertEqual(self.open_on_list("Call the lab"), [tid])


class RunOnceSettingTests(QuietCase):
    def run_once_with(self, quiet: int) -> bool:
        (jts.STATE_DIR / "tasksync-settings.json").write_text(json.dumps({"quiet_minutes": quiet}))
        args = SimpleNamespace(dry_run=False, reset=False, full_reset=False, note_id=None, reopen=None)
        with mock.patch("joplin_task_sync.connect_joplin", return_value=self.j):
            return jts.run_once(args, "tok")

    def test_run_once_reads_quiet_minutes_from_the_settings_file(self):
        nid = self.j.add("Lab call", "- [ ] Call the lab (Owner: Jason)\n", self.ae)
        self.assertTrue(self.run_once_with(10))
        self.assertEqual(self.writes_to(nid), 0)
        self.assertIn(nid, jts.load_state()["held_notes"])
        self.assertTrue(self.run_once_with(0))
        self.assertEqual(self.writes_to(nid), 1)


if __name__ == "__main__":
    unittest.main()
