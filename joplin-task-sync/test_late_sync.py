"""Notes that reach headless Joplin late (T37).

Found 2026-12-16 by the --unticked-report: two lines in a note edited at 18:30 UTC had no tid,
though passes ran until 21:42. The note reached the server after a pass; Joplin sync keeps the
desktop's edit time, and the sweep only read notes with updated_time > last_run, so it was
never swept. Now each note's updated_time from its last sweep is kept in state["note_times"],
and a pass sweeps every note that is new or whose time differs, older or newer.

Rules tested here:
- A late note with a new task gets a tid and shows on the lists.
- A late untick (older time than the last run) reopens its task.
- The times are saved only by a pass that finished: a dropped connection marks nothing swept.
- Task Sync's own writes do not make the next pass sweep or write anything.
- The first pass with no saved times sweeps every note, reopens no old completed task
  and clears no date.

Run: python3 -m unittest  (from joplin-task-sync/)
"""

import json
import unittest
from unittest import mock

import joplin_task_sync as jts
from test_reopen import ReopenCase, ticked, unticked
from test_views_sync import WB


class LateCase(ReopenCase):
    def setUp(self):
        super().setUp()
        self.assertIn("note_times", jts.load_state())

    def count_listings(self):
        """Counts full listings (get_all_notes) during the next calls."""
        calls = []
        real = self.j.get_all_notes

        def wrapped(*a, **k):
            calls.append(1)
            return real(*a, **k)
        self.j.get_all_notes = wrapped
        self.addCleanup(lambda: self.j.__dict__.pop("get_all_notes", None))
        return calls


class LateArrivalTests(LateCase):
    def test_late_note_with_a_new_task_is_swept(self):
        nid = self.j.add_late("Late call notes", "- [ ] Call the lab (Owner: Jason)\n", self.ae)
        self.run_sync()
        self.assertIn("tid:", self.j.body(nid))
        tid = self.tid_of(nid)
        self.assertFalse(self.rec(tid)["completed"])
        self.assertTrue(self.on_list(tid))

    def test_late_untick_reopens(self):
        self.j.edit(self.md_note, ticked(self.j.body(self.md_note)))
        self.run_sync()
        self.assertTrue(self.rec(self.t_md)["completed"])
        self.j.arrive_late(self.md_note, unticked(self.j.body(self.md_note)))
        self.run_sync()
        self.assertFalse(self.rec(self.t_md)["completed"])
        self.assertEqual(self.summary["reopened"], [self.t_md])
        self.assertTrue(self.on_list(self.t_md))

    def test_late_tick_completes(self):
        self.j.arrive_late(self.md_note, ticked(self.j.body(self.md_note)))
        self.run_sync()
        self.assertTrue(self.rec(self.t_md)["completed"])

    def test_old_and_unchanged_notes_are_not_read(self):
        self.j.arrive_late(self.ae_note, self.j.body(self.ae_note) + "- [ ] Book a room (Owner: Katie)\n")
        listings = self.count_listings()
        self.run_sync()
        self.assertEqual(self.summary["swept"], [self.ae_note])
        self.assertEqual(listings, [])

    def test_many_changed_notes_use_one_listing(self):
        for i in range(jts.SWEEP_FETCH_ALL + 1):
            self.j.add_late(f"Late {i}", f"- [ ] late item {i}\n", self.ae)
        listings = self.count_listings()
        self.run_sync()
        self.assertEqual(len(listings), 1)
        self.assertEqual(len(self.summary["swept"]), jts.SWEEP_FETCH_ALL + 1)
        late = [n for n in self.j.notes.values() if n["title"].startswith("Late ")]
        self.assertTrue(all("tid:" in n["body"] for n in late))


class QuietPassTests(LateCase):
    def test_a_pass_with_no_changes_sweeps_and_writes_nothing(self):
        listings = self.count_listings()
        self.run_sync()
        self.assertEqual(self.summary["swept"], [])
        self.run_sync()
        self.assertEqual(self.summary["swept"], [])
        self.assertEqual(self.j.writes, [])
        self.assertEqual(listings, [])

    def test_our_own_writes_are_not_swept_again(self):
        nid = self.j.add("New notes", "- [ ] Draft the plan (Owner: Jason)\n", self.ae)
        self.run_sync()                                   # injects the tid: a source write
        self.assertIn(nid, self.j.written_ids())
        self.j.writes.clear()
        self.run_sync()
        self.assertEqual(self.j.writes, [])
        self.assertEqual(self.summary["swept"], [])

    def test_a_tick_from_the_list_is_not_swept_again(self):
        self.tick_in_list(self.t_md)
        self.run_sync()                                   # writes the source note and the 00 notes
        self.assertIn(self.md_note, self.j.written_ids())
        self.j.writes.clear()
        self.run_sync()
        self.assertEqual(self.j.writes, [])
        self.assertEqual(self.summary["swept"], [])

    def test_write_answer_without_a_time_reads_it_back(self):
        self.j.write_answers_no_time = True
        nid = self.j.add("New notes", "- [ ] Draft the plan (Owner: Jason)\n", self.ae)
        self.run_sync()
        self.j.writes.clear()
        self.run_sync()
        self.assertEqual(self.j.writes, [])
        self.assertEqual(self.summary["swept"], [])
        self.assertIn("tid:", self.j.body(nid))

    def test_failed_write_is_swept_again(self):
        nid = self.j.add("New notes", "- [ ] Draft the plan (Owner: Jason)\n", self.ae)
        self.j.fail_writes.add(nid)
        self.run_sync()
        self.assertNotIn(nid, jts.load_state()["note_times"])
        self.j.fail_writes.clear()
        self.run_sync()
        self.assertEqual(self.summary["swept"], [nid])
        # Same task, no duplicate. Its marker is put back in memory only (never a write just
        # for that) and rides along with the next real change.
        self.assertEqual(len(self.open_tasks_for("Draft the plan")), 1)
        self.assertTrue(self.on_list(self.open_tasks_for("Draft the plan")[0]))
        self.assertIn(nid, jts.load_state()["note_times"])

    def test_deleted_notes_leave_the_saved_times(self):
        self.j.delete_note(self.ds_note)
        self.run_sync()
        self.assertNotIn(self.ds_note, jts.load_state()["note_times"])

    def test_reset_clears_the_times(self):
        self.run_once(reset=True)
        st = jts.load_state()
        self.assertIn("note_times", st)                    # the reset pass saved fresh ones
        self.run_sync()
        self.assertEqual(self.summary["swept"], [])


class DropTests(LateCase):
    def test_drop_while_reading_a_late_note_marks_nothing_swept(self):
        nid = self.j.add_late("Late call notes", "- [ ] Call the lab (Owner: Jason)\n", self.ae)
        before = jts.STATE_FILE.read_text()
        self.j.drop = lambda op, n: op == "get_note" and n == nid
        self.assertFalse(self.run_once())
        self.assertEqual(jts.STATE_FILE.read_text(), before)
        self.assertNotIn(nid, jts.load_state()["note_times"])
        self.j.drop = None
        self.assertTrue(self.run_once())
        self.assertIn("tid:", self.j.body(nid))
        self.assertIn(nid, jts.load_state()["note_times"])

    def test_drop_while_writing_marks_nothing_swept(self):
        nid = self.j.add_late("Late call notes", "- [ ] Call the lab (Owner: Jason)\n", self.ae)
        before = json.loads(jts.STATE_FILE.read_text())["note_times"]
        self.j.drop = lambda op, n: op == "update_note" and n != nid   # source lands, 00 notes drop
        self.assertFalse(self.run_once())
        self.assertEqual(json.loads(jts.STATE_FILE.read_text())["note_times"], before)
        self.assertIn("tid:", self.j.body(nid))            # the source write landed
        self.j.drop = None
        self.assertTrue(self.run_once())
        tid = self.tid_of(nid)
        self.assertTrue(self.on_list(tid))
        self.assertEqual(sum(f"tid:{tid}" in l for l in self.j.body(nid).splitlines()), 1)

    def test_drop_in_the_listing_marks_nothing_swept(self):
        nid = self.j.add_late("Late call notes", "- [ ] Call the lab (Owner: Jason)\n", self.ae)
        before = jts.STATE_FILE.read_text()
        self.j.drop = lambda op, n: op == "get_live_note_ids"
        self.assertFalse(self.run_once())
        self.assertEqual(jts.STATE_FILE.read_text(), before)
        self.j.drop = None
        self.assertTrue(self.run_once())
        self.assertIn("tid:", self.j.body(nid))


class FirstPassTests(LateCase):
    """The deploy: state from before T37 has last_run but no note_times."""

    def old_state(self, **edit):
        st = jts.load_state()
        st.pop("note_times")
        st.update(edit)
        jts.save_state(st)

    def test_first_pass_sweeps_every_note(self):
        nid = self.j.add_late("Missed note", "- [ ] Renew the cert (Owner: Jason)\n", self.ae)
        self.old_state()
        listings = self.count_listings()
        self.run_sync()
        self.assertEqual(len(listings), 1)
        self.assertIn("tid:", self.j.body(nid))
        times = jts.load_state()["note_times"]
        self.assertTrue({self.md_note, self.ae_note, self.ds_note, self.pe_note, nid} <= set(times))

    def test_first_pass_reopens_no_old_completed_task(self):
        """Like the 10: completed in state, unticked in the note, never seen ticked."""
        self.make_legacy(self.t_md)
        self.old_state()
        self.run_sync()
        self.assertTrue(self.rec(self.t_md)["completed"])
        self.assertEqual(self.summary["reopened"], [])
        self.assertNotIn(self.md_note, self.j.written_ids())
        self.assertIn("- [ ] Send the SOW", self.j.body(self.md_note))

    def test_first_pass_clears_no_date_and_writes_no_source(self):
        before = {n: self.j.body(n) for n in (self.md_note, self.ae_note, self.ds_note, self.pe_note)}
        self.old_state()
        self.run_sync()
        self.assertEqual({n: self.j.body(n) for n in before}, before)
        self.assertIn(self.d5, self.rec(self.t_md)["text"])
        wb = self.j.body(self.note(WB, self.fm))
        self.assertIn(f"tid:{self.t_md}", wb)
        self.run_sync()
        self.assertEqual({n: self.j.body(n) for n in before}, before)

    def test_first_pass_then_a_quiet_pass_writes_nothing(self):
        self.old_state()
        self.run_sync()
        self.j.writes.clear()
        self.run_sync()
        self.assertEqual(self.j.writes, [])
        self.assertEqual(self.summary["swept"], [])

    def test_dry_run_saves_no_times(self):
        self.old_state()
        before = jts.STATE_FILE.read_text()
        self.assertTrue(self.run_once(dry_run=True))
        self.assertEqual(jts.STATE_FILE.read_text(), before)


if __name__ == "__main__":
    unittest.main()
