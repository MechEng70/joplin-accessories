"""Source notes in Joplin's trash (or deleted): their tasks leave the 00 notes, and come back
with the same tids if the note is restored. Found 2026-12-11: Joplin's notes listing leaves
trashed notes out, so the sweep never re-read them and their tasks stayed on the lists forever.

Guards: gone-detection runs only on a complete live-note listing; a pass that would hide tasks
from more than GONE_MAX_NOTES notes or more than GONE_MAX_SHARE of the active tasks hides
nothing and says so in the status file. A trashed 00 note is rebuilt fresh.

Run: python3 -m unittest  (from joplin-task-sync/)
"""

import unittest
from datetime import datetime

import joplin_task_sync as jts
from test_views_sync import ALL, KB, TL, WB, ViewsCase


class GoneCase(ViewsCase):
    def setUp(self):
        super().setUp()
        # Enough active tasks that one note's worth is well under the 10% share cap.
        self.backlog = self.j.add("Backlog", "".join(f"- [ ] backlog item {i} (Owner: Jason)\n"
                                                     for i in range(60)), self.fm)
        self.settle({self.fm: {**ALL, "include_subnotebooks": True}})
        self.fm_tl = self.note(TL, self.fm)
        self.t_md = self.tid_of(self.md_note)

    def shown(self, tid: str) -> bool:
        return any(f"tid:{tid}" in self.j.body(self.note(t, self.fm)) for t in (TL, KB, WB))


class TrashTests(GoneCase):
    def test_trashed_source_note_leaves_the_00_notes_not_completed(self):
        self.assertTrue(self.shown(self.t_md))
        self.j.trash(self.md_note)
        state = self.run_sync()
        self.assertFalse(self.shown(self.t_md))
        rec = state["tasks"][self.t_md]
        self.assertTrue(rec.get("source_gone"))
        self.assertFalse(rec.get("completed"), "hidden, not completed: a restore must bring it back")
        self.assertNotIn(self.md_note, self.j.written_ids(), "a trashed note is never written")
        self.assertEqual(self.summary["gone"], [{"tid": self.t_md, "note_id": self.md_note,
                                                 "note_title": "Medara kickoff",
                                                 "text": f"Send the SOW (Owner: Jason, due: {self.d5})"}])
        # Other tasks stay.
        self.assertTrue(self.shown(self.tid_of(self.ae_note)))

    def test_restored_note_brings_its_tasks_back_with_the_same_tids(self):
        self.j.trash(self.md_note)
        self.run_sync()
        self.assertFalse(self.shown(self.t_md))
        self.j.restore(self.md_note)          # updated_time unchanged: the sweep would not see it
        state = self.run_sync()
        self.assertTrue(self.shown(self.t_md))
        self.assertEqual(self.tid_of(self.md_note), self.t_md)
        rec = state["tasks"][self.t_md]
        self.assertFalse(rec.get("source_gone"))
        self.assertFalse(rec.get("completed"))
        lines = self.lines_with(self.fm_tl, self.t_md)
        self.assertEqual(len(lines), 1)
        self.assertTrue(lines[0].startswith("- [ ] Send the SOW"), lines[0])

    def test_a_check_in_a_list_copy_of_a_hidden_task_writes_nothing(self):
        self.j.trash(self.md_note)
        before = self.j.body(self.md_note)
        # The user ticks the (still drawn) copy before the pass that hides it.
        self.j.edit(self.fm_tl, self.j.body(self.fm_tl).replace(
            f"- [ ] Send the SOW", "- [x] Send the SOW"))
        self.run_sync()
        self.assertEqual(self.j.body(self.md_note), before)
        self.assertNotIn(self.md_note, self.j.written_ids())

    def test_permanently_deleted_source_note_is_hidden_too(self):
        del self.j.notes[self.md_note]
        state = self.run_sync()
        self.assertFalse(self.shown(self.t_md))
        self.assertTrue(state["tasks"][self.t_md].get("source_gone"))

    def test_dry_run_lists_the_tasks_to_hide_and_changes_nothing(self):
        self.j.trash(self.md_note)
        state = self.run_sync(dry_run=True)
        self.assertIn("Tasks to hide (source note in the trash or deleted): 1", self.summary["plan"])
        self.assertIn(f"[{self.t_md}] 'Medara kickoff'", self.summary["plan"])
        self.assertEqual(self.j.writes, [])
        self.assertFalse(jts.load_state()["tasks"][self.t_md].get("source_gone"))
        self.assertTrue(state["tasks"][self.t_md].get("source_gone"), "planned in memory")


class GuardTests(GoneCase):
    def test_an_incomplete_listing_skips_gone_detection_for_that_pass(self):
        self.j.trash(self.md_note)
        self.j.fail_listing = True
        state = self.run_sync()
        self.assertTrue(self.shown(self.t_md), "nothing hidden on a partial listing")
        self.assertFalse(state["tasks"][self.t_md].get("source_gone"))
        self.assertIn("listing incomplete", self.summary["warning"])
        self.j.fail_listing = False
        self.run_sync()
        self.assertFalse(self.shown(self.t_md))

    def test_more_than_five_source_notes_hides_nothing_and_warns(self):
        extra = [self.j.add(f"Note {i}", f"- [ ] one task {i} (Owner: Jason)\n", self.fm) for i in range(6)]
        self.run_sync()
        tids = [self.tid_of(n) for n in extra]
        for n in extra:
            self.j.trash(n)
        state = self.run_sync()
        self.assertTrue(all(self.shown(t) for t in tids))
        self.assertFalse(any(state["tasks"][t].get("source_gone") for t in tids))
        self.assertIn("6 source notes", self.summary["warning"])
        status = jts.status_from(self.summary, datetime.now().astimezone(), True, None, 900)
        self.assertEqual(status["warning"], self.summary["warning"])
        self.assertEqual(status["gone_hidden"], 0)

    def test_more_than_ten_percent_of_active_tasks_hides_nothing_and_warns(self):
        self.j.trash(self.backlog)            # 60 of 64 active tasks, one note
        state = self.run_sync()
        backlog_tids = [t for t, r in state["tasks"].items() if r["source_note_id"] == self.backlog]
        self.assertEqual(len(backlog_tids), 60)
        self.assertFalse(any(state["tasks"][t].get("source_gone") for t in backlog_tids))
        self.assertTrue(self.shown(backlog_tids[0]))
        self.assertIn("60 of 64 active tasks", self.summary["warning"])

    def test_a_normal_pass_has_no_warning(self):
        self.run_sync()
        self.assertIsNone(self.summary.get("warning"))
        status = jts.status_from(self.summary, datetime.now().astimezone(), True, None, 900)
        self.assertIsNone(status["warning"])


class TrashedViewNoteTests(GoneCase):
    def test_a_trashed_00_note_is_rebuilt_fresh(self):
        self.j.trash(self.fm_tl)
        old_body = self.j.body(self.fm_tl)
        state = self.run_sync()
        new_tl = state["notebook_task_lists"][self.fm]
        self.assertNotEqual(new_tl, self.fm_tl)
        self.assertFalse(self.j.notes[new_tl].get("deleted_time"))
        self.assertIn(f"tid:{self.t_md}", self.j.body(new_tl))
        self.assertEqual(self.j.body(self.fm_tl), old_body, "the trashed copy is left alone")
        self.assertNotIn(self.fm_tl, self.j.written_ids())


if __name__ == "__main__":
    unittest.main()
