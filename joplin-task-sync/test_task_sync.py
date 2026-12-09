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
            f"# ZZ Dashboard test\n\n- [ ] Send the draft (Owner: Jasn, due: {self.d5})\n",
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
        self.edit_src_line(f"Send the draft (Owner: Jasn, due: {d9})")
        self.run_sync()
        self.assertIn(f"due: {d9}", self.src_line())
        self.assertNotIn(self.d5, self.src_line())

    def test_source_owner_fix_survives_a_failed_list_write(self):
        # Run picks up the source fix but the list write fails. State used to
        # record the new text anyway, so the next run saw the (old) list as
        # "edited" and copied it back into the source.
        self.edit_src_line(f"Send the draft (Owner: Jason, due: {self.d5})")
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
        self.edit_src_line(f"Send the draft (Owner: Jason, due: {self.d5})")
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
                         f"- [ ] Send the draft (Owner: Jason, due: {self.d5}) <!-- tid:{self.tid} -->")
        self.assertEqual(self.conflicts(), [])

    def test_both_changed_source_wins_and_list_version_is_logged(self):
        self.edit_src_line(f"Send the draft (Owner: Jason, due: {self.d5})")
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
        self.edit_src_line(f"Send the draft (Owner: Jason, due: {self.d5})")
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
        self.edit_src_line(f"Send  the draft   (Owner: Jasn, due: {self.d5})  ")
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
        self.assertIn("(Owner: Harish, due:", self.src_line())

    def test_kanban_due_edit_goes_to_source(self):
        d9 = due(9)
        self.j.edit(self.kb, self.j.body(self.kb).replace(f"**Due:** {self.d5}", f"**Due:** {d9}"))
        self.run_sync()
        self.assertIn(f"due: {d9}", self.src_line())

    def test_kanban_due_and_source_due_both_changed_source_wins(self):
        d9, d11 = due(9), due(11)
        self.edit_src_line(f"Send the draft (Owner: Jasn, due: {d11})")
        self.j.edit(self.kb, self.j.body(self.kb).replace(f"**Due:** {self.d5}", f"**Due:** {d9}"))
        self.run_sync()
        self.assertIn(f"due: {d11}", self.src_line())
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
        self.assertIn(f"due: {d7}", self.src_line())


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
            old, f"- [ ] Send the draft (Owner: Jason, due: {self.d5})"))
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
        self.edit_src_line(f"Send the draft (Owner: Jason, due: {self.d5})")
        self.edit_list_line("Owner: Jasn", "Owner: Jayson")
        self.j.edit(self.src, self.j.body(self.src).rstrip("\n") + "\n- [ ] Untagged new task\n")
        state = self.run_sync()

        self.assertNotIn(self.src, self.j.written_ids())
        self.assertEqual(state["base_version"], jts.BASE_VERSION)
        self.assertEqual(state["tasks"][self.tid]["base"],
                         f"Send the draft (Owner: Jason, due: {self.d5})")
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



def rt_strip(body: str) -> str:
    """What a Rich Text editor save does to tid markers."""
    return re.sub(r"\s*<!-- tid:[a-z0-9]{6} -->", "", body)


def rt_list(body: str) -> str:
    """A Rich Text save of a generated list: markers gone, '* * *' rule,
    '*' bullets, escaped underscores."""
    body = rt_strip(body).replace("---", "* * *").replace("- [", "* [")
    return body.replace("_", "\\_")


class MatcherTests(unittest.TestCase):
    def k(self, tid, text, completed=False):
        return {"tid": tid, "text": text, "completed": completed}

    def l(self, text, checked=False):
        return {"text": text, "checked": checked}

    def test_exact_then_similar_one_to_one(self):
        known = [self.k("aaaaaa", "Send the draft to Bob (Owner: Jason)"),
                 self.k("bbbbbb", "Review the supplier quote (Owner: Katie)")]
        lines = [self.l("Review the supplier quote (Owner: Katie)"),
                 self.l("Send the draft to Bob (Owner: Jenn, due: 2026-12-20)")]
        got = jts.match_lost_tids(lines, known)
        self.assertEqual(got[0], ("bbbbbb", 1.0, "exact"))
        self.assertEqual(got[1][0], "aaaaaa")
        self.assertEqual(got[1][2], "similar")

    def test_dissimilar_line_is_not_matched(self):
        got = jts.match_lost_tids([self.l("Buy milk")], [self.k("aaaaaa", "Call the sterilization vendor")])
        self.assertEqual(got, {})

    def test_completed_tid_only_matches_checked_line(self):
        known = [self.k("aaaaaa", "Book the room", completed=True)]
        self.assertEqual(jts.match_lost_tids([self.l("Book the room")], known), {})
        self.assertEqual(jts.match_lost_tids([self.l("Book the room", True)], known)[0][0], "aaaaaa")

    def test_escapes_and_format_do_not_break_exact_match(self):
        known = [self.k("aaaaaa", "Update gap_matrix.csv (Owner: Jason, due: 2026-12-20)")]
        lines = [self.l("Update gap\\_matrix.csv (Owner: Jason; Due: 2026-12-20)")]
        self.assertEqual(jts.match_lost_tids(lines, known)[0], ("aaaaaa", 1.0, "exact"))


class FormatTests(unittest.TestCase):
    def test_canonical_meta(self):
        c = jts.canonical_meta
        self.assertEqual(c("Added F (Owner: Bob; Due: 2026-12-16)"), "Added F (Owner: Bob, due: 2026-12-16)")
        self.assertEqual(c("x (Owner: A / B, Due: not specified)."), "x (Owner: A / B, due: not specified).")
        self.assertEqual(c("x (Due: 2026-01-02)"), "x (due: 2026-01-02)")
        self.assertEqual(c("x (Owner: Jason)"), "x (Owner: Jason)")
        self.assertEqual(c("x (Owner: A (B))"), "x (Owner: A (B))")      # nested: untouched
        self.assertEqual(c("x (see notes)"), "x (see notes)")


class RichTextCase(SyncTestCase):
    """A source note with several tasks, one already done."""

    TEXTS = [
        "Book the conference room (Owner: Katie, due: 2026-12-01)",
        "Send the draft protocol to Bob (Owner: Jason, due: {d5})",
        "Review the supplier quote (Owner: Katie)",
        "Update gap_matrix.csv rows C-4 and C-7",
        "Call the sterilization vendor",
    ]

    def setUp(self):
        super().setUp()
        texts = [t.format(d5=self.d5) for t in self.TEXTS]
        lines = [f"- [x] {texts[0]}"] + [f"- [ ] {t}" for t in texts[1:]]
        self.zz = self.j.add("ZZ Dashboard", "")
        self.j.edit(self.zz, "# ZZ Dashboard\n\n" + "\n".join(lines) + "\n")
        self.run_sync()
        self.texts = texts
        self.tids = self.zz_tids()                          # text -> tid
        self.assertEqual(set(self.tids), set(texts))
        self.j.writes.clear()

    def zz_tids(self) -> dict:
        """text -> tid as the source note holds them now."""
        return {m.group(1): m.group(2) for m in re.finditer(
            r"\[[ x]\] (.+?) <!-- tid:([a-z0-9]{6}) -->", self.j.body(self.zz))}

    def task_count(self) -> int:
        return len(json.loads(jts.STATE_FILE.read_text())["tasks"])

    def conflicts(self) -> list[dict]:
        if not jts.CONFLICTS_FILE.exists():
            return []
        return [json.loads(l) for l in jts.CONFLICTS_FILE.read_text().splitlines()]


class SourceRecoveryTests(RichTextCase):
    def test_rich_text_save_without_edits_only_restores_markers(self):
        original, count = self.j.body(self.zz), self.task_count()
        self.j.edit(self.zz, rt_strip(original))
        self.run_sync()
        self.assertEqual(self.j.body(self.zz), original)
        self.assertEqual(self.j.written_ids(), {self.zz})
        self.assertEqual(self.task_count(), count)
        self.run_sync()                                  # and stays quiet
        self.assertEqual(self.task_count(), count)

    def test_completed_tasks_keep_their_tids_across_repeated_saves(self):
        done = self.tids[self.texts[0]]
        for _ in range(3):
            self.j.edit(self.zz, rt_strip(self.j.body(self.zz)))
            self.run_sync()
            self.assertEqual(self.zz_tids()[self.texts[0]], done)

    def test_strip_plus_owner_edit_is_an_edit_of_the_same_tid(self):
        tid = self.tids[self.texts[1]]
        new = f"Send the draft protocol to Bob (Owner: Jenn, due: {self.d5})"
        self.j.edit(self.zz, rt_strip(self.j.body(self.zz)).replace(self.texts[1], new))
        count = self.task_count()
        self.run_sync()
        self.assertEqual(self.zz_tids()[new], tid)
        self.assertEqual(self.task_count(), count)
        self.assertIn(f"{new} <!-- tid:{tid} -->", self.j.body(self.tl))

    def test_strip_plus_edits_on_both_sides_logs_a_conflict(self):
        tid = self.tids[self.texts[1]]
        src_new = f"Send the draft protocol to Bob (Owner: Jenn, due: {self.d5})"
        self.edit_list_line("to Bob (Owner: Jason", "to Bob (Owner: Bob")
        self.j.edit(self.zz, rt_strip(self.j.body(self.zz)).replace(self.texts[1], src_new))
        self.run_sync()
        self.assertEqual(self.zz_tids()[src_new], tid)
        [c] = self.conflicts()
        self.assertEqual(c["tid"], tid)
        self.assertIn("Owner: Bob", c["list_text"])
        self.assertIn("Owner: Jenn", c["source_text"])

    def test_strip_plus_reorder_keeps_each_tid_on_its_line(self):
        body = rt_strip(self.j.body(self.zz))
        lines = body.splitlines()
        tasks = [l for l in lines if l.startswith("- [")]
        reordered = "# ZZ Dashboard\n\n" + "\n".join(reversed(tasks)) + "\n"
        self.j.edit(self.zz, reordered)
        self.run_sync()
        self.assertEqual(self.zz_tids(), {t: self.tids[t] for t in self.texts})

    def test_strip_plus_one_deleted_and_one_added(self):
        body = (rt_strip(self.j.body(self.zz)).rstrip("\n") + "\n").replace(f"- [ ] {self.texts[4]}\n", "")
        self.assertNotIn(self.texts[4], body)
        body += "- [ ] Order more saline for the lab\n"
        self.j.edit(self.zz, body)
        state = self.run_sync()
        now = self.zz_tids()
        for t in self.texts[:4]:
            self.assertEqual(now[t], self.tids[t])
        self.assertTrue(state["tasks"][self.tids[self.texts[4]]]["completed"])
        added = now["Order more saline for the lab"]
        self.assertNotIn(added, self.tids.values())
        self.assertFalse(state["tasks"][added]["completed"])


class ListRecoveryTests(RichTextCase):
    def zz_list_line(self, text: str) -> str:
        return next(l for l in self.j.body(self.tl).splitlines() if text in l)

    def test_rich_text_list_save_without_edits_writes_no_source(self):
        self.j.edit(self.tl, rt_list(self.j.body(self.tl)))
        self.run_sync()
        self.assertNotIn(self.zz, self.j.written_ids())
        self.assertNotIn(self.src, self.j.written_ids())
        self.assertEqual(self.conflicts(), [])
        self.assertIn(f"<!-- tid:{self.tids[self.texts[1]]} -->", self.j.body(self.tl))

    def test_strip_plus_owner_edit_in_list_goes_to_same_tid(self):
        tid = self.tids[self.texts[2]]
        self.j.edit(self.tl, rt_list(self.j.body(self.tl)).replace(
            "Review the supplier quote (Owner: Katie)", "Review the supplier quote (Owner: Jenn)"))
        self.run_sync()
        self.assertEqual(self.zz_tids()["Review the supplier quote (Owner: Jenn)"], tid)

    def test_strip_plus_edits_on_both_sides_logs_a_conflict(self):
        tid = self.tids[self.texts[2]]
        self.j.edit(self.tl, rt_list(self.j.body(self.tl)).replace("quote (Owner: Katie)", "quote (Owner: Bob)"))
        self.j.edit(self.zz, self.j.body(self.zz).replace("quote (Owner: Katie)", "quote (Owner: Jenn)"))
        self.run_sync()
        self.assertIn("quote (Owner: Jenn)", self.j.body(self.zz))
        [c] = self.conflicts()
        self.assertEqual(c["tid"], tid)
        self.assertIn("Owner: Bob", c["list_text"])

    def test_strip_plus_reorder_in_list_writes_no_source(self):
        lines = rt_list(self.j.body(self.tl)).splitlines()
        idx = [i for i, l in enumerate(lines) if l.startswith("* [")]
        tasks = [lines[i] for i in idx]
        for i, l in zip(idx, reversed(tasks)):
            lines[i] = l
        self.j.edit(self.tl, "\n".join(lines))
        self.run_sync()
        self.assertNotIn(self.zz, self.j.written_ids())
        self.assertEqual(self.conflicts(), [])

    def test_strip_plus_line_deleted_and_added_in_list_writes_no_source(self):
        body = rt_list(self.j.body(self.tl))
        gone = next(l for l in body.splitlines() if "Call the sterilization vendor" in l)
        body = body.replace(gone + "\n", "") + "* [ ] Something typed into the list\n"
        self.j.edit(self.tl, body)
        state = self.run_sync()
        self.assertNotIn(self.zz, self.j.written_ids())
        self.assertFalse(state["tasks"][self.tids[self.texts[4]]]["completed"])
        self.assertIn("Call the sterilization vendor", self.j.body(self.tl))
        self.assertNotIn("Something typed into the list", self.j.body(self.tl))

    def test_check_in_rich_text_list_completes_the_task(self):
        self.j.edit(self.tl, rt_list(self.j.body(self.tl)).replace(
            "* [ ] Review the supplier quote", "* [x] Review the supplier quote"))
        self.run_sync()
        self.assertIn("- [x] Review the supplier quote", self.j.body(self.zz))

    def test_escaped_characters_in_list_are_not_an_edit(self):
        self.j.edit(self.tl, self.j.body(self.tl).replace("gap_matrix", "gap\\_matrix"))
        self.run_sync()
        self.assertNotIn(self.zz, self.j.written_ids())

    def test_list_edit_is_written_in_the_standard_format(self):
        d9 = due(9)
        self.j.edit(self.tl, self.j.body(self.tl).replace(
            "Review the supplier quote (Owner: Katie)",
            f"Review the supplier quote (Owner: Bob; Due: {d9})"))
        self.run_sync()
        self.assertIn(f"Review the supplier quote (Owner: Bob, due: {d9})", self.j.body(self.zz))


if __name__ == "__main__":
    unittest.main()
