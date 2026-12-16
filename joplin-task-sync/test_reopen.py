"""Reopen on untick, pending completions, and passes that lose Joplin (T34).

Found 2026-12-16: 10 tasks were unticked in their notes but completed in state. Cause: on
2026-09-08 desktop Joplin dropped mid-pass, every source read failed, and the old code took a
failed read as "note gone" and closed the tasks (117 that pass); the crashed pass still saved
state. Also: unticking a line never reopened its task.

Rules tested here:
- A line seen ticked and now unticked reopens its task.
- A completion from a list or board that has not reached the source note is done_pending:
  the tick is retried, never read as an untick. Only complete_from_view sets it.
- Old completed records (src_checked missing or False, like the 10) are never reopened by a
  pass, --reset or --full-reset, and never ticked into a note.
- 404 closes a task; 5xx leaves it as it was; a dropped connection ends the pass and saves no
  state, wherever it happens (sweep, re-check, writes).

Run: python3 -m unittest  (from joplin-task-sync/)
"""

import io
import unittest
from contextlib import redirect_stdout
from types import SimpleNamespace
from unittest import mock

import joplin_task_sync as jts
from test_views_sync import ALL, KB, TL, WB, ViewsCase


def ticked(body: str) -> str:
    return body.replace("- [ ]", "- [x]", 1)


def unticked(body: str) -> str:
    return body.replace("- [x]", "- [ ]", 1)


def strip_markers(body: str) -> str:
    """What a Rich Text save does: every tid marker gone."""
    return jts._TID_MARK.sub("", body)


class ReopenCase(ViewsCase):
    def setUp(self):
        super().setUp()
        self.settle({self.fm: {**ALL, "include_subnotebooks": True}})
        self.tl = self.note(TL, self.fm)
        self.t_md = self.tid_of(self.md_note)
        self.t_ae = self.tid_of(self.ae_note)
        self.run_sync()          # a quiet pass: the next sweep sees only notes edited after it
        self.j.writes.clear()

    def rec(self, tid: str) -> dict:
        return jts.load_state()["tasks"][tid]

    def on_list(self, tid: str) -> bool:
        return any(f"tid:{tid}" in self.j.body(self.note(t, self.fm)) for t in (TL, KB, WB))

    def tick_in_list(self, tid: str) -> None:
        lines = self.j.body(self.tl).splitlines()
        i = next(i for i, l in enumerate(lines) if f"tid:{tid}" in l)
        lines[i] = lines[i].replace("- [ ]", "- [x]", 1)
        self.j.edit(self.tl, "\n".join(lines) + "\n")

    def make_legacy(self, tid: str, src_checked=None) -> None:
        """A record as the old code left it: completed, no src_checked (or one given), and the
        one-time backfill not run yet."""
        state = jts.load_state()
        rec = state["tasks"][tid]
        rec["completed"] = True
        rec.pop("base", None)
        rec.pop("src_checked", None)
        if src_checked is not None:
            rec["src_checked"] = src_checked
        state.pop("src_checked_backfill", None)
        jts.save_state(state)

    def open_tasks_for(self, text: str) -> list[str]:
        return [t for t, r in jts.load_state()["tasks"].items()
                if not r.get("completed") and text in r.get("text", "")]

    def run_once(self, **kw) -> bool:
        args = SimpleNamespace(**{"dry_run": False, "reset": False, "full_reset": False,
                                  "note_id": None, "reopen": None, **kw})
        try:
            with mock.patch("joplin_task_sync.connect_joplin", return_value=self.j):
                return jts.run_once(args, "tok")
        finally:
            for name in ("update_note", "create_note", "delete_note"):   # a dry run stubs these
                self.j.__dict__.pop(name, None)


class UntickTests(ReopenCase):
    def test_tick_in_the_source_completes(self):
        self.j.edit(self.md_note, ticked(self.j.body(self.md_note)))
        self.run_sync()
        rec = self.rec(self.t_md)
        self.assertTrue(rec["completed"])
        self.assertTrue(rec["src_checked"])
        self.assertFalse(self.on_list(self.t_md))

    def test_untick_in_the_source_reopens(self):
        self.j.edit(self.md_note, ticked(self.j.body(self.md_note)))
        self.run_sync()
        self.j.edit(self.md_note, unticked(self.j.body(self.md_note)))
        self.run_sync()
        rec = self.rec(self.t_md)
        self.assertFalse(rec["completed"])
        self.assertFalse(rec["src_checked"])
        self.assertEqual(self.summary["reopened"], [self.t_md])
        self.assertEqual(len(self.lines_with(self.tl, self.t_md)), 1)
        self.assertTrue(self.lines_with(self.tl, self.t_md)[0].startswith("- [ ] Send the SOW"))
        self.assertTrue(self.on_list(self.t_md))

    def test_untick_after_an_edit_while_done_reopens_with_the_new_text(self):
        self.j.edit(self.md_note, ticked(self.j.body(self.md_note)))
        self.run_sync()
        self.j.edit(self.md_note, unticked(self.j.body(self.md_note)).replace("Send the SOW", "Send the new SOW"))
        self.run_sync()
        self.assertIn("Send the new SOW", self.rec(self.t_md)["text"])
        self.assertIn("Send the new SOW", self.lines_with(self.tl, self.t_md)[0])

    def test_untick_with_markers_stripped_gives_one_open_task(self):
        """Rich Text untick: markers gone, the unticked line cannot fold into the finished tid
        (match_lost_tids), so it comes back as one open task, never two."""
        self.j.edit(self.md_note, ticked(self.j.body(self.md_note)))
        self.run_sync()
        self.j.edit(self.md_note, strip_markers(unticked(self.j.body(self.md_note))))
        self.run_sync()
        self.run_sync()
        self.assertEqual(len(self.open_tasks_for("Send the SOW")), 1)
        self.assertEqual(sum("Send the SOW" in l for l in self.j.body(self.tl).splitlines()), 1)
        self.assertEqual(self.j.body(self.md_note).count("tid:"), 1)

    def test_dry_run_lists_the_reopen(self):
        self.j.edit(self.md_note, ticked(self.j.body(self.md_note)))
        self.run_sync()
        self.j.edit(self.md_note, unticked(self.j.body(self.md_note)))
        self.run_sync(dry_run=True)
        self.assertIn(f"Tasks reopened (unticked in the source note): 1\n  [{self.t_md}]", self.summary["plan"])
        self.assertTrue(self.rec(self.t_md)["completed"], "dry run saves nothing")


class PendingTests(ReopenCase):
    def test_tick_in_the_list_completes_and_lands_in_the_source(self):
        self.tick_in_list(self.t_md)
        self.run_sync()
        rec = self.rec(self.t_md)
        self.assertTrue(rec["completed"])
        self.assertNotIn("done_pending", rec)
        self.assertTrue(rec["src_checked"])
        self.assertIn("- [x] Send the SOW", self.j.body(self.md_note))

    def test_failed_source_write_is_retried_not_reopened(self):
        self.tick_in_list(self.t_md)
        self.j.fail_writes.add(self.md_note)
        self.run_sync()
        rec = self.rec(self.t_md)
        self.assertTrue(rec["completed"])
        self.assertTrue(rec["done_pending"])
        self.assertIn("- [ ] Send the SOW", self.j.body(self.md_note))
        # The user touches the note (the sweep sees the unticked line) before the retry lands.
        self.j.fail_writes.clear()
        self.j.edit(self.md_note, self.j.body(self.md_note) + "\nmore notes\n")
        self.run_sync()
        rec = self.rec(self.t_md)
        self.assertTrue(rec["completed"], "pending completion must not reopen")
        self.assertEqual(self.summary["reopened"], [])
        self.assertEqual(self.summary["retried"], [self.t_md])
        self.assertIn("- [x] Send the SOW", self.j.body(self.md_note))
        self.assertNotIn("done_pending", rec)
        self.assertTrue(rec["src_checked"])
        self.assertFalse(self.on_list(self.t_md))

    def test_retry_works_without_a_sweep_of_the_note(self):
        self.tick_in_list(self.t_md)
        self.j.fail_writes.add(self.md_note)
        self.run_sync()
        self.j.fail_writes.clear()
        self.run_sync()                       # nothing edited: the note is not swept
        self.assertIn("- [x] Send the SOW", self.j.body(self.md_note))
        self.assertNotIn("done_pending", self.rec(self.t_md))

    def test_pending_with_markers_stripped_keeps_its_tid(self):
        self.tick_in_list(self.t_md)
        self.j.fail_writes.add(self.md_note)
        self.run_sync()
        self.j.fail_writes.clear()
        self.j.edit(self.md_note, strip_markers(self.j.body(self.md_note)))
        self.run_sync()
        body = self.j.body(self.md_note)
        self.assertIn(f"- [x] Send the SOW (Owner: Jason, due: {self.d5}) <!-- tid:{self.t_md} -->", body)
        self.assertEqual(body.count("tid:"), 1, "no new tid for the line")
        self.assertEqual(self.open_tasks_for("Send the SOW"), [])

    def test_unreadable_source_marks_pending(self):
        self.tick_in_list(self.t_md)
        self.j.unreadable.add(self.md_note)
        self.run_sync()
        self.assertTrue(self.rec(self.t_md)["done_pending"])
        self.j.unreadable.clear()
        self.run_sync()
        self.assertIn("- [x] Send the SOW", self.j.body(self.md_note))
        self.assertNotIn("done_pending", self.rec(self.t_md))


class LegacyTests(ReopenCase):
    """The 10 tasks: completed in state, unticked in the note, never seen ticked."""

    def setUp(self):
        super().setUp()
        self.make_legacy(self.t_md)
        self.before = self.j.body(self.md_note)

    def assert_untouched(self):
        rec = self.rec(self.t_md)
        self.assertTrue(rec["completed"])
        self.assertNotIn("done_pending", rec)
        self.assertEqual(self.j.body(self.md_note), self.before)
        self.assertNotIn(self.md_note, self.j.written_ids())
        self.assertFalse(self.on_list(self.t_md))

    def test_backfill_records_the_tick_state_and_reopens_nothing(self):
        self.run_sync()
        self.assert_untouched()
        self.assertIs(self.rec(self.t_md)["src_checked"], False)
        self.assertEqual(jts.load_state()["src_checked_backfill"], jts.SRC_CHECKED_BACKFILL)
        self.assertEqual(self.summary["reopened"], [])
        self.assertEqual(self.summary["retried"], [])

    def test_an_edit_to_the_note_reopens_nothing(self):
        self.run_sync()
        self.j.edit(self.md_note, self.before + "\nmore\n")
        self.before = self.j.body(self.md_note)
        self.run_sync()
        self.assert_untouched()

    def test_reset_reopens_nothing(self):
        self.assertTrue(self.run_once(reset=True))
        self.assert_untouched()

    def test_full_reset_reopens_nothing(self):
        self.assertTrue(self.run_once(full_reset=True))
        self.assertTrue(self.run_once())
        rec = self.rec(self.t_md)
        self.assertTrue(rec["completed"])
        self.assertNotIn("done_pending", rec)
        self.assertEqual(self.j.body(self.md_note), self.before)
        self.assertFalse(self.on_list(self.t_md))
        self.assertNotIn("carry_completed", jts.load_state())

    def test_missing_src_checked_without_backfill_flag_is_never_pending(self):
        state = jts.load_state()
        state["src_checked_backfill"] = jts.SRC_CHECKED_BACKFILL    # backfill already done
        jts.save_state(state)
        for _ in range(3):
            self.run_sync()
        self.assert_untouched()

    def test_a_ticked_old_record_can_be_unticked_after_the_backfill(self):
        self.make_legacy(self.t_ae)
        self.j.notes[self.ae_note]["body"] = ticked(self.j.body(self.ae_note))   # ticked long ago
        self.run_sync()
        self.assertIs(self.rec(self.t_ae)["src_checked"], True)
        self.j.edit(self.ae_note, unticked(self.j.body(self.ae_note)))
        self.run_sync()
        self.assertFalse(self.rec(self.t_ae)["completed"])
        self.assert_untouched()

    def test_reopen_on_request(self):
        self.run_sync()
        with mock.patch("builtins.print"):
            self.assertTrue(self.run_once(reopen=[self.t_md], dry_run=True))
        self.assertTrue(self.rec(self.t_md)["completed"], "dry run")
        self.assertTrue(self.run_once(reopen=[self.t_md]))
        rec = self.rec(self.t_md)
        self.assertFalse(rec["completed"])
        self.assertTrue(self.on_list(self.t_md))
        self.assertEqual(self.j.body(self.md_note), self.before)

    def test_reopen_refuses_unknown_or_open_tids_and_changes_nothing(self):
        self.run_sync()
        self.assertFalse(self.run_once(reopen=[self.t_md, "zzzzzz"]))
        self.assertFalse(self.run_once(reopen=[self.t_md, self.t_ae]))     # t_ae is open
        self.assertTrue(self.rec(self.t_md)["completed"])


class ReportTests(ReopenCase):
    def test_note_side_report(self):
        self.make_legacy(self.t_md)
        # A line with no task yet (its note was not swept since): typed straight into the note.
        self.j.notes[self.ae_note]["body"] += "- [ ] Call the lab (Owner: Katie)\n"
        before = {n: dict(v) for n, v in self.j.notes.items()}
        text, counts = jts.unticked_report(self.j, jts.load_state())
        self.assertEqual(counts["completed in state"], 1)
        self.assertEqual(counts["no tid"], 1)
        self.assertEqual(counts["open task"], 3)        # Weekly review, Update drawings, Buy milk
        self.assertIn("1. Completed in state but unticked in the source note: 1\n", text)
        self.assertIn(f"  [{self.t_md}] fractional MedTech / Active Engagements / medara > Medara kickoff", text)
        self.assertIn("Send the SOW", text)
        self.assertIn(f"due: {self.d5}", text)
        self.assertIn("Call the lab", text)
        self.assertEqual(self.j.notes, before, "read only")
        self.assertEqual(self.j.writes, [])

    def test_report_names_an_earlier_tid_for_a_line_that_lost_it(self):
        self.make_legacy(self.t_md)
        self.j.notes[self.md_note]["body"] = strip_markers(self.j.body(self.md_note)) \
            .replace("- [ ] Send the SOW", "- [ ] Send the SOW today")
        text, counts = jts.unticked_report(self.j, jts.load_state())
        self.assertEqual(counts["no tid"], 1)
        self.assertIn(f"may be [{self.t_md}] (completed)", text)

    def test_report_flag_prints_and_writes_nothing(self):
        out = io.StringIO()
        with mock.patch("joplin_task_sync.connect_joplin", return_value=self.j), \
                mock.patch("joplin_task_sync.setup_logging"), redirect_stdout(out):
            jts.main(["--unticked-report", "--token", "tok"])
        self.assertIn("Unticked checkboxes vs open tasks", out.getvalue())
        self.assertEqual(self.j.writes, [])


class FailedReadTests(ReopenCase):
    def test_deleted_note_closes_its_tasks(self):
        """404 with no trash listing to go by: the note is gone, close its tasks as before."""
        del self.j.notes[self.md_note]
        self.j.fail_listing = True
        self.run_sync()
        self.assertTrue(self.rec(self.t_md)["completed"])

    def test_unreadable_note_changes_nothing_for_its_tasks(self):
        self.j.unreadable.add(self.md_note)
        self.run_sync()
        rec = self.rec(self.t_md)
        self.assertFalse(rec["completed"])
        self.assertTrue(self.on_list(self.t_md))
        self.assertNotIn(self.md_note, self.j.written_ids())

    def test_many_unreadable_notes_end_the_pass(self):
        for i in range(jts.UNREADABLE_MAX + 1):
            nid = self.j.add(f"Extra {i}", f"- [ ] extra {i}\n", self.ae)
            self.j.edit(nid, self.j.body(nid))    # newer than the last pass, even in the same ms
        self.run_sync()
        self.run_sync()          # quiet: the extra notes are not swept again
        self.j.unreadable |= {n for n in self.j.notes if self.j.notes[n]["title"].startswith("Extra")}
        with self.assertRaises(jts.JoplinUnreachable):
            jts.run_sync(self.j, jts.load_state())


class DropTests(ReopenCase):
    """Joplin stops answering mid-pass: the pass ends, no 00 note is rebuilt from partial reads,
    last_run stays, nothing inferred is saved, and the next pass starts from the saved state."""

    def setUp(self):
        super().setUp()
        self.saved = jts.STATE_FILE.read_text()
        self.lists = {n: self.j.body(n) for n in (self.tl, self.note(KB, self.fm), self.note(WB, self.fm))}

    def assert_pass_ended(self):
        self.assertEqual(jts.STATE_FILE.read_text(), self.saved, "state not saved")
        status = (jts.STATE_DIR / "task-sync-status.json").read_text()
        self.assertIn("Joplin unreachable", status)

    def assert_recovers(self):
        self.j.drop = None
        self.assertTrue(self.run_once())
        self.assertTrue(self.run_once())

    def test_drop_during_the_sweep(self):
        self.j.edit(self.md_note, ticked(self.j.body(self.md_note)))
        self.j.drop = lambda op, nid: op == "get_all_notes" or (op == "get_note" and nid == self.md_note)
        self.assertFalse(self.run_once())
        self.assert_pass_ended()
        self.assertEqual(self.j.writes, [])
        self.assert_recovers()
        self.assertTrue(self.rec(self.t_md)["completed"])

    def test_drop_during_the_recheck_closes_nothing(self):
        """The 2026-09-08 case: source reads fail after the sweep. Old code: every task closed."""
        self.j.drop = lambda op, nid: op == "get_note" and nid in (self.md_note, self.ae_note)
        self.assertFalse(self.run_once())
        self.assert_pass_ended()
        self.assertEqual(self.j.writes, [])
        for n, body in self.lists.items():
            self.assertEqual(self.j.body(n), body, "00 notes not rebuilt from partial reads")
        self.assert_recovers()
        self.assertFalse(self.rec(self.t_md)["completed"])
        self.assertFalse(self.rec(self.t_ae)["completed"])
        self.assertTrue(self.on_list(self.t_md))

    def test_drop_while_writing_a_source_note(self):
        """A tick from the list: the source write drops. No 00 note is written after it, so the
        list still shows the tick and the next pass applies it."""
        self.tick_in_list(self.t_md)
        self.j.drop = lambda op, nid: op == "update_note" and nid == self.md_note
        self.assertFalse(self.run_once())
        self.assert_pass_ended()
        managed = set(self.lists)
        self.assertFalse(managed & self.j.written_ids(), "no 00 note written after the drop")
        self.assertIn(f"- [x] Send the SOW", self.j.body(self.tl))
        self.assert_recovers()
        self.assertIn("- [x] Send the SOW", self.j.body(self.md_note))
        rec = self.rec(self.t_md)
        self.assertTrue(rec["completed"])
        self.assertNotIn("done_pending", rec)

    def test_drop_while_writing_the_00_notes(self):
        """Source writes landed (a tick from the list), then the drop: state not saved, the next
        pass reads the source note again (last_run not advanced) and finishes the job."""
        self.tick_in_list(self.t_md)
        self.j.drop = lambda op, nid: op == "update_note" and nid in self.lists
        self.assertFalse(self.run_once())
        self.assert_pass_ended()
        self.assertIn("- [x] Send the SOW", self.j.body(self.md_note))
        self.assert_recovers()
        rec = self.rec(self.t_md)
        self.assertTrue(rec["completed"])
        self.assertNotIn("done_pending", rec)
        self.assertFalse(self.on_list(self.t_md))
        self.assertEqual(len(self.open_tasks_for("Send the SOW")), 0)

    def test_drop_after_an_untick_reopens_on_the_next_pass(self):
        self.j.edit(self.md_note, ticked(self.j.body(self.md_note)))
        self.run_sync()
        self.saved = jts.STATE_FILE.read_text()
        self.lists = {n: self.j.body(n) for n in self.lists}
        self.j.edit(self.md_note, unticked(self.j.body(self.md_note)))
        self.j.drop = lambda op, nid: op == "update_note"
        self.assertFalse(self.run_once())
        self.assert_pass_ended()
        self.assert_recovers()
        self.assertFalse(self.rec(self.t_md)["completed"])
        self.assertTrue(self.on_list(self.t_md))


if __name__ == "__main__":
    unittest.main()
