"""Weekly board: Later column (T35).

No Due Date used to hold dated tasks due after the board's last day too. Now:
- No Due Date: tasks with no usable date only.
- Later (after the last day column): dated after the window, soonest first.
- A drag into Later never changes a date; Later to a day sets that date; Later to No Due Date
  clears it. The first pass after the upgrade reads the old layout as no drag at all.

Run: python3 -m unittest  (from joplin-task-sync/)
"""

import unittest

import joplin_task_sync as jts
from test_views_sync import ALL, WB, ViewsCase, due

SETTINGS = "```kanban-settings\n# Do not remove this block\nlane-colors: {\"Later\": \"#336699\"}\n```"


def column_of(body: str, tid: str) -> str:
    for col, cards in jts.parse_kanban_columns(body).items():
        if any(c["tid"] == tid for c in cards):
            return col
    return ""


def move_card(body: str, tid: str, to_col: str, drop_header: str = "") -> str:
    """A YesYouKan drag: the card's block (## title .. tid line) goes under another column."""
    lines = body.split("\n")
    end = next(i for i, l in enumerate(lines) if f"tid:{tid}" in l)
    start = max(i for i in range(end + 1) if lines[i].startswith("## "))
    block = lines[start:end + 1]
    del lines[start:end + 1]
    if drop_header:
        lines = [l for l in lines if not (l.startswith("# ") and drop_header in l)]
    at = next(i for i, l in enumerate(lines) if l.startswith("# ") and l.rstrip().endswith(to_col))
    lines[at + 1:at + 1] = block
    return "\n".join(lines)


class LaterCase(ViewsCase):
    def setUp(self):
        super().setUp()
        self.d40, self.d30 = due(40), due(30)
        # Titles in reverse date order, so a title sort would show the wrong order.
        self.far1 = self.j.add("Alpha plan", f"- [ ] File the 510k (Owner: Jason, due: {self.d40})\n", self.md)
        self.far2 = self.j.add("Zulu plan", f"- [ ] Book the audit (Owner: Jason, due: {self.d30})\n", self.md)
        self.undated = self.j.add("Ideas", "- [ ] Think about pricing (Owner: Jason)\n", self.md)
        self.settle({self.fm: {**ALL, "include_subnotebooks": True}})
        self.run_sync()
        self.j.writes.clear()
        self.wb = self.note(WB, self.fm)
        self.t40, self.t30 = self.tid_of(self.far1), self.tid_of(self.far2)
        self.t_none, self.t5 = self.tid_of(self.undated), self.tid_of(self.md_note)

    def board(self) -> str:
        return self.j.body(self.wb)

    def drag(self, tid: str, to_col: str) -> None:
        self.j.edit(self.wb, move_card(self.board(), tid, to_col))


class LayoutTests(LaterCase):
    def test_no_due_date_holds_only_undated_and_later_the_rest(self):
        body = self.board()
        self.assertEqual(column_of(body, self.t_none), "No Due Date")
        self.assertEqual(column_of(body, self.t40), "Later")
        self.assertEqual(column_of(body, self.t30), "Later")
        self.assertEqual(column_of(body, self.t5), f"{self.d5[:10]} " + jts.date.fromisoformat(self.d5).strftime("%a"))

    def test_later_sits_after_the_last_day_and_sorts_by_due_date(self):
        cols = list(jts.parse_kanban_columns(self.board()))
        self.assertEqual(cols[-2:], ["Later", "Done"])
        last_day = jts._date_column_name(jts.date.today() + jts.timedelta(days=jts.NUM_DAYS_LOOKAHEAD - 1))
        self.assertEqual(cols[-3], last_day)
        cards = [c["tid"] for c in jts.parse_kanban_columns(self.board())["Later"]]
        self.assertEqual(cards, [self.t30, self.t40])

    def test_kanban_settings_and_column_colors_are_kept(self):
        self.j.edit(self.wb, jts._KANBAN_SETTINGS_RE.sub(SETTINGS, self.board()))
        self.run_sync()
        self.assertIn(SETTINGS, self.board())
        self.assertEqual(column_of(self.board(), self.t40), "Later")


class UpgradeTests(LaterCase):
    def test_first_pass_after_the_upgrade_reads_no_drag(self):
        """Old code: far-future cards in No Due Date, no Later column, state says No Due Date."""
        old = move_card(move_card(self.board(), self.t40, "No Due Date"), self.t30, "No Due Date",
                        drop_header="Later")
        self.assertNotIn("Later", list(jts.parse_kanban_columns(old)))
        self.j.notes[self.wb]["body"] = old
        state = jts.load_state()
        for t in (self.t40, self.t30):
            state["tasks"][t]["calendar_columns"] = ["No Due Date"]
        jts.save_state(state)
        before = {n: self.j.body(n) for n in (self.far1, self.far2, self.undated, self.md_note)}

        self.run_sync()
        for n, body in before.items():
            self.assertEqual(self.j.body(n), body, "no date read as dragged or cleared")
        self.assertEqual(self.summary["source_writes"], [])
        self.assertEqual(column_of(self.board(), self.t40), "Later")
        self.assertEqual(jts.load_state()["tasks"][self.t40]["calendar_columns"], ["Later"])
        self.run_sync()                                  # and the pass after reads the new layout
        self.assertEqual(self.summary["source_writes"], [])

    def test_a_board_left_in_the_old_layout_after_a_failed_write_reads_no_drag(self):
        state = jts.load_state()
        state["tasks"][self.t40]["calendar_columns"] = ["No Due Date"]   # base not advanced
        jts.save_state(state)
        self.run_sync()
        self.assertEqual(self.summary["source_writes"], [])


class DragTests(LaterCase):
    def test_into_later_never_changes_the_date(self):
        for tid, nid in ((self.t5, self.md_note), (self.t_none, self.undated)):
            with self.subTest(tid=tid):
                before = self.j.body(nid)
                self.drag(tid, "Later")
                self.run_sync()
                self.assertEqual(self.j.body(nid), before)
        self.assertEqual(column_of(self.board(), self.t_none), "No Due Date")

    def test_later_to_a_day_sets_that_date(self):
        day = jts.date.fromisoformat(due(3))
        self.drag(self.t40, jts._date_column_name(day))
        self.run_sync()
        self.assertIn(f"File the 510k (Owner: Jason, due: {day.isoformat()})", self.j.body(self.far1))
        self.assertEqual(column_of(self.board(), self.t40), jts._date_column_name(day))

    def test_later_to_no_due_date_clears_it(self):
        self.drag(self.t40, "No Due Date")
        self.run_sync()
        src = self.j.body(self.far1)
        self.assertNotIn(self.d40, src)
        self.assertEqual(jts._normalize_date(jts.extract_due(jts.parse_tasks(src)[0]["text"])), None)
        self.assertEqual(column_of(self.board(), self.t40), "No Due Date")


if __name__ == "__main__":
    unittest.main()
