"""Tests for joplin_task_sync: direction of line edits between source notes
and the generated notes (00 - Task List, Kanban Board, Weekly Board).

Run: python3 -m unittest  (from joplin-task-sync/)
"""

import json
import logging
import re
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

import joplin_task_sync as jts
from fake_joplin import FakeJoplin

logging.disable(logging.CRITICAL)

TID_RE = re.compile(r"<!-- tid:([a-z0-9]{6}) -->")


def due(days: int) -> str:
    return (date.today() + timedelta(days=days)).isoformat()


class SyncTestCase(unittest.TestCase):
    """One Joplin, one notebook, one source note with one task."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        d = Path(self.tmp.name)
        self._saved = {k: getattr(jts, k) for k in
                       ("STATE_DIR", "STATE_FILE", "LOG_FILE", "CONFIG_FILE")}
        jts.STATE_DIR = d
        jts.STATE_FILE = d / "state.json"
        jts.LOG_FILE = d / "sync.log"
        jts.CONFIG_FILE = d / "config.json"
        if hasattr(jts, "CONFLICTS_FILE"):
            self._saved["CONFLICTS_FILE"] = jts.CONFLICTS_FILE
            jts.CONFLICTS_FILE = d / "conflicts.log"
        jts.CONFIG_FILE.write_text(json.dumps({"excluded_notebooks": []}))

        self.j = FakeJoplin()
        self.d5 = due(5)
        self.src = self.j.add(
            "ZZ Dashboard test",
            f"# ZZ Dashboard test\n\n- [ ] Send the draft (Owner: Jasn, Due: {self.d5})\n",
        )
        self.run_sync()   # fresh state = migration run: seeds bases, no source writes
        self.run_sync()   # normal run: injects the tid, builds the lists
        self.tid = TID_RE.search(self.j.body(self.src)).group(1)
        self.tl = self.j.by_title(jts.TASK_LIST_TITLE)
        self.kb = self.j.by_title(jts.KANBAN_TITLE)
        self.wb = self.j.by_title(jts.WEEKLY_BOARD_TITLE)
        self.j.writes.clear()

    def tearDown(self):
        for k, v in self._saved.items():
            setattr(jts, k, v)
        self.tmp.cleanup()

    def run_sync(self, **kw):
        """Same load / run / save sequence as main(), minus the CLI."""
        state = jts.load_state()
        try:
            self.summary = jts.run_sync(self.j, state, **kw)
        finally:
            if not kw.get("dry_run"):
                jts.save_state(state)
        return state

    def src_line(self) -> str:
        return next(l for l in self.j.body(self.src).splitlines() if "- [" in l)

    def edit_src_line(self, new_text: str, keep_tid: bool = True) -> None:
        tid_part = f" <!-- tid:{self.tid} -->" if keep_tid else ""
        self.j.edit(self.src, f"# ZZ Dashboard test\n\n- [ ] {new_text}{tid_part}\n")

    def edit_list_line(self, old_text: str, new_text: str) -> None:
        body = self.j.body(self.tl)
        self.assertIn(old_text, body)
        self.j.edit(self.tl, body.replace(old_text, new_text))


class ReproTests(SyncTestCase):
    """The reported bug: a source edit is overwritten with the old text."""

    def test_source_due_edit_is_not_reverted_by_kanban_card(self):
        # Kanban card still shows **Due:** d5. The old code compared the card
        # against the freshly read source and wrote the card's due back.
        d9 = due(9)
        self.edit_src_line(f"Send the draft (Owner: Jasn, Due: {d9})")
        self.run_sync()
        self.assertIn(f"Due: {d9}", self.src_line())
        self.assertNotIn(self.d5, self.src_line())

    def test_source_owner_fix_survives_a_failed_list_write(self):
        # Run picks up the source fix but the list write fails. State used to
        # record the new text anyway, so the next run saw the (old) list as
        # "edited" and copied it back into the source.
        self.edit_src_line(f"Send the draft (Owner: Jason, Due: {self.d5})")
        self.j.fail_writes = {self.tl}
        self.run_sync()
        self.j.fail_writes = set()
        self.run_sync()
        self.assertIn("Owner: Jason", self.src_line())
        self.assertIn("Owner: Jason", self.j.body(self.tl))



class MergeLineTests(unittest.TestCase):
    def test_missing_base_means_source_wins(self):
        self.assertEqual(jts.merge_line(None, "src", "list"), ("src", "new"))

    def test_four_cases(self):
        m = jts.merge_line
        self.assertEqual(m("a", "b", "a"), ("b", "source"))
        self.assertEqual(m("a", "a", "c"), ("c", "list"))
        self.assertEqual(m("a", "b", "c"), ("b", "conflict"))
        self.assertEqual(m("a", "a", "a"), ("a", "none"))

    def test_same_edit_on_both_sides_is_not_a_conflict(self):
        self.assertEqual(jts.merge_line("a", "b", "b"), ("b", "source"))

    def test_whitespace_only_differences_are_no_change(self):
        self.assertEqual(jts.merge_line("a b", "a  b ", " a b"), ("a  b ", "none"))


class FourCasesTests(SyncTestCase):
    def conflicts(self) -> list[dict]:
        if not jts.CONFLICTS_FILE.exists():
            return []
        return [json.loads(l) for l in jts.CONFLICTS_FILE.read_text().splitlines()]

    def test_source_changed_list_unchanged_source_wins(self):
        self.edit_src_line(f"Send the draft (Owner: Jason, Due: {self.d5})")
        self.run_sync()
        self.assertIn("Owner: Jason", self.src_line())
        self.assertNotIn(self.src, self.j.written_ids())
        self.assertIn("Send the draft (Owner: Jason", self.j.body(self.tl))
        self.assertIn("Jason", self.j.body(self.kb))
        self.assertEqual(self.conflicts(), [])

    def test_list_changed_source_unchanged_list_edit_goes_to_source(self):
        self.edit_list_line("Owner: Jasn", "Owner: Jason")
        self.run_sync()
        self.assertEqual(self.src_line(),
                         f"- [ ] Send the draft (Owner: Jason, Due: {self.d5}) <!-- tid:{self.tid} -->")
        self.assertEqual(self.conflicts(), [])

    def test_both_changed_source_wins_and_list_version_is_logged(self):
        self.edit_src_line(f"Send the draft (Owner: Jason, Due: {self.d5})")
        self.edit_list_line("Owner: Jasn", "Owner: Jayson")
        self.run_sync()
        self.assertIn("Owner: Jason", self.src_line())
        self.assertNotIn(self.src, self.j.written_ids())
        self.assertIn("Owner: Jason", self.j.body(self.tl))
        self.assertNotIn("Jayson", self.j.body(self.tl))
        [c] = self.conflicts()
        self.assertEqual(c["tid"], self.tid)
        self.assertEqual(c["note_id"], self.src)
        self.assertEqual(c["note_title"], "ZZ Dashboard test")
        self.assertIn("Owner: Jason", c["source_text"])
        self.assertIn("Owner: Jayson", c["list_text"])
        self.assertEqual(c["list_origin"], jts.TASK_LIST_TITLE)
        self.assertTrue(c["time"])

    def test_both_changed_source_wins_even_when_list_note_is_newer(self):
        self.edit_src_line(f"Send the draft (Owner: Jason, Due: {self.d5})")
        self.edit_list_line("Owner: Jasn", "Owner: Jayson")
        self.j.notes[self.tl]["updated_time"] += 60_000   # list saved later
        self.run_sync()
        self.assertIn("Owner: Jason", self.src_line())

    def test_neither_changed_writes_nothing(self):
        self.run_sync()
        self.assertEqual(self.j.writes, [])

    def test_whitespace_only_list_edit_writes_nothing(self):
        self.edit_list_line("Send the draft (Owner", "Send   the draft  (Owner")
        self.run_sync()
        self.assertEqual(self.j.writes, [])

    def test_whitespace_only_source_edit_writes_nothing(self):
        self.edit_src_line(f"Send  the draft   (Owner: Jasn, Due: {self.d5})  ")
        self.run_sync()
        self.assertEqual(self.j.writes, [])

    def test_failed_source_write_is_retried_next_run(self):
        self.edit_list_line("Owner: Jasn", "Owner: Jason")
        self.j.fail_writes = {self.src}
        self.run_sync()
        self.assertIn("Owner: Jasn", self.src_line())
        self.j.fail_writes = set()
        self.run_sync()
        self.assertIn("Owner: Jason", self.src_line())

    def test_list_check_completes_task_in_source(self):
        self.edit_list_line("- [ ] Send the draft", "- [x] Send the draft")
        self.run_sync()
        self.assertTrue(self.src_line().startswith("- [x] Send the draft (Owner: Jasn"))
        self.assertNotIn("Send the draft", self.j.body(self.tl))


class BoardTests(SyncTestCase):
    def test_kanban_owner_move_goes_to_source(self):
        body = self.j.body(self.kb)
        header = next(l for l in body.splitlines() if l.startswith("# ") and "Jasn" in l)
        self.j.edit(self.kb, body.replace(header, "# 🟢 Harish"))
        self.run_sync()
        self.assertIn("(Owner: Harish, Due:", self.src_line())

    def test_kanban_due_edit_goes_to_source(self):
        d9 = due(9)
        self.j.edit(self.kb, self.j.body(self.kb).replace(f"**Due:** {self.d5}", f"**Due:** {d9}"))
        self.run_sync()
        self.assertIn(f"Due: {d9}", self.src_line())

    def test_kanban_due_and_source_due_both_changed_source_wins(self):
        d9, d11 = due(9), due(11)
        self.edit_src_line(f"Send the draft (Owner: Jasn, Due: {d11})")
        self.j.edit(self.kb, self.j.body(self.kb).replace(f"**Due:** {self.d5}", f"**Due:** {d9}"))
        self.run_sync()
        self.assertIn(f"Due: {d11}", self.src_line())
        [c] = [json.loads(l) for l in jts.CONFLICTS_FILE.read_text().splitlines()]
        self.assertEqual(c["list_origin"], jts.KANBAN_TITLE)
        self.assertIn(d9, c["list_text"])

    def test_weekly_board_date_move_goes_to_source(self):
        d7 = due(7)
        lines = self.j.body(self.wb).splitlines()
        start = next(i for i, l in enumerate(lines) if l.startswith("## ") and "Send the draft" in l)
        end = next(i for i in range(start, len(lines)) if self.tid in lines[i])
        card = lines[start:end + 1]
        del lines[start:end + 1]
        target = next(i for i, l in enumerate(lines) if l.startswith(f"# {d7}"))
        lines[target + 1:target + 1] = card
        self.j.edit(self.wb, "\n".join(lines))
        self.run_sync()
        self.assertIn(f"Due: {d7}", self.src_line())


class TaskLifecycleTests(SyncTestCase):
    def test_tidless_source_line_gets_tid_and_appears_in_list(self):
        body = self.j.body(self.src).rstrip("\n") + "\n- [ ] Book the room (Owner: Jason)\n"
        self.j.edit(self.src, body)
        self.run_sync()
        new_line = next(l for l in self.j.body(self.src).splitlines() if "Book the room" in l)
        self.assertRegex(new_line, r"<!-- tid:[a-z0-9]{6} -->$")
        self.assertIn("Book the room (Owner: Jason)", self.j.body(self.tl))

    def test_new_task_has_no_base_and_source_wins(self):
        self.j.edit(self.src, self.j.body(self.src).rstrip("\n") + "\n- [ ] Book the room <!-- tid:abc123 -->\n")
        state = self.run_sync()
        self.assertEqual(state["tasks"]["abc123"]["base"], "Book the room")
        self.assertNotIn(self.src, self.j.written_ids())

    def test_tid_stripped_list_line_edit_goes_to_source(self):
        # Rich text editor dropped the tid comment, then the line was edited.
        body = self.j.body(self.tl)
        old = next(l for l in body.splitlines() if self.tid in l)
        self.j.edit(self.tl, body.replace(
            old, f"- [ ] Send the draft (Owner: Jason, Due: {self.d5})"))
        self.run_sync()
        self.assertIn("Owner: Jason", self.src_line())
        self.assertIn(f"tid:{self.tid}", self.src_line())

    def test_deleted_task_leaves_lists_and_source_is_not_written(self):
        self.j.edit(self.src, "# ZZ Dashboard test\n\nNo tasks left.\n")
        state = self.run_sync()
        self.assertTrue(state["tasks"][self.tid]["completed"])
        self.assertNotIn("Send the draft", self.j.body(self.tl))
        self.assertNotIn(self.src, self.j.written_ids())


class MigrationTests(SyncTestCase):
    def make_old_state(self):
        state = json.loads(jts.STATE_FILE.read_text())
        state.pop("base_version")
        for rec in state["tasks"].values():
            rec.pop("base", None)
        jts.STATE_FILE.write_text(json.dumps(state))

    def test_first_run_seeds_bases_from_source_and_writes_no_source(self):
        self.make_old_state()
        self.edit_src_line(f"Send the draft (Owner: Jason, Due: {self.d5})")
        self.edit_list_line("Owner: Jasn", "Owner: Jayson")
        self.j.edit(self.src, self.j.body(self.src).rstrip("\n") + "\n- [ ] Untagged new task\n")
        state = self.run_sync()

        self.assertNotIn(self.src, self.j.written_ids())
        self.assertEqual(state["base_version"], jts.BASE_VERSION)
        self.assertEqual(state["tasks"][self.tid]["base"],
                         f"Send the draft (Owner: Jason, Due: {self.d5})")
        self.assertIn("Owner: Jason", self.j.body(self.tl))
        [c] = [json.loads(l) for l in jts.CONFLICTS_FILE.read_text().splitlines()]
        self.assertIn("migration", c["reason"])
        self.assertIn("Jayson", c["list_text"])

        # Next run is normal: the untagged line gets its tid then.
        self.run_sync()
        self.assertRegex(next(l for l in self.j.body(self.src).splitlines()
                              if "Untagged" in l), r"tid:[a-z0-9]{6}")

    def test_migration_does_not_apply_list_checks_but_logs_them(self):
        self.make_old_state()
        self.edit_list_line("- [ ] Send the draft", "- [x] Send the draft")
        state = self.run_sync()
        self.assertNotIn(self.src, self.j.written_ids())
        self.assertFalse(state["tasks"][self.tid]["completed"])
        [c] = [json.loads(l) for l in jts.CONFLICTS_FILE.read_text().splitlines()]
        self.assertIn("completion", c["reason"])


class DryRunAndBackupTests(SyncTestCase):
    def test_dry_run_plans_but_writes_nothing(self):
        self.edit_list_line("Owner: Jasn", "Owner: Jason")
        before_state = jts.STATE_FILE.read_text()
        before_src = self.j.body(self.src)
        self.run_sync(dry_run=True)
        summary = self.summary
        self.assertEqual(self.j.writes, [])
        self.assertEqual(self.j.body(self.src), before_src)
        self.assertEqual(jts.STATE_FILE.read_text(), before_state)
        self.assertFalse(jts.CONFLICTS_FILE.exists())
        self.assertEqual(summary["source_writes"], [self.src])
        self.assertIn("'ZZ Dashboard test'", summary["plan"])
        self.assertIn(f"-- [ ] Send the draft (Owner: Jasn", summary["plan"])
        self.assertIn(f"+- [ ] Send the draft (Owner: Jason", summary["plan"])

    def test_backup_makes_dated_copies_and_prunes(self):
        bdir = jts.STATE_DIR / "backups"
        bdir.mkdir()
        for i in range(5):
            (bdir / f"state-2026010{i}-000000.json").write_text("{}")
        out = jts.backup_state_files(keep=3)
        self.assertEqual(out, bdir)
        states = sorted(p.name for p in bdir.glob("state-*.json"))
        self.assertEqual(len(states), 3)
        self.assertNotIn("state-20260100-000000.json", states)
        newest = bdir / states[-1]
        self.assertEqual(newest.read_text(), jts.STATE_FILE.read_text())
        self.assertEqual(len(list(bdir.glob("config-*.json"))), 1)


if __name__ == "__main__":
    unittest.main()
