"""Task Sync with the views config: tracking in every notebook, 00 notes only where
selected, home vs roll-up copies, write-back rules, removal and migration.

Fixture: fractional MedTech > Active Engagements > medara, a second root
OrthoPreserve > Design, and Personal (never selected).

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
from joplin_common import views as vc

logging.disable(logging.CRITICAL)

TID_RE = re.compile(r"<!-- tid:([a-z0-9]{6}) -->")
TL, KB, WB = jts.TASK_LIST_TITLE, jts.KANBAN_TITLE, jts.WEEKLY_BOARD_TITLE
ALL = {"task_list": True, "kanban": True, "weekly": True}


def due(days: int) -> str:
    return (date.today() + timedelta(days=days)).isoformat()


class ViewsCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        d = Path(self.tmp.name)
        self._saved = {k: getattr(jts, k) for k in
                       ("STATE_DIR", "STATE_FILE", "LOG_FILE", "CONFIG_FILE", "CONFLICTS_FILE", "VIEWS_FILE")}
        jts.STATE_DIR = d
        jts.STATE_FILE = d / "state.json"
        jts.LOG_FILE = d / "sync.log"
        jts.CONFIG_FILE = d / "config.json"
        jts.CONFLICTS_FILE = d / "conflicts.log"
        jts.VIEWS_FILE = d / "task-sync-views.json"
        jts.CONFIG_FILE.write_text(json.dumps({"excluded_notebooks": ["Personal"]}))
        # Notes here are made "now": no quiet period unless a test asks for one (T40).
        (d / "tasksync-settings.json").write_text(json.dumps({"quiet_minutes": 0}))

        j = self.j = FakeJoplin()
        j.notebooks.clear()
        self.fm = j.add_notebook("fractional MedTech")
        self.ae = j.add_notebook("Active Engagements", self.fm)
        self.md = j.add_notebook("medara", self.ae)
        self.op = j.add_notebook("OrthoPreserve")
        self.ds = j.add_notebook("Design", self.op)
        self.pe = j.add_notebook("Personal")
        self.d5 = due(5)
        self.md_note = j.add("Medara kickoff", f"- [ ] Send the SOW (Owner: Jason, due: {self.d5})\n", self.md)
        self.ae_note = j.add("Engagements", "- [ ] Weekly review (Owner: Katie)\n", self.ae)
        self.ds_note = j.add("Design review", "- [ ] Update drawings (Owner: Bob)\n", self.ds)
        self.pe_note = j.add("Groceries", "- [ ] Buy milk\n", self.pe)

    def tearDown(self):
        for k, v in self._saved.items():
            setattr(jts, k, v)
        self.tmp.cleanup()

    # -- helpers ------------------------------------------------------------
    def set_views(self, conf: dict) -> None:
        vc.save_views(jts.VIEWS_FILE, conf)

    def run_sync(self, **kw):
        state = jts.load_state()
        try:
            self.summary = jts.run_sync(self.j, state, **kw)
        finally:
            if not kw.get("dry_run"):
                jts.save_state(state)
        return state

    def settle(self, conf: dict) -> None:
        """Views as given, then the migration pass and one normal pass."""
        self.set_views(conf)
        self.run_sync()
        self.run_sync()
        self.j.writes.clear()

    def tid_of(self, nid: str) -> str:
        return TID_RE.search(self.j.body(nid)).group(1)

    def note(self, title: str, nb: str):
        return self.j.find(title, nb)

    def lines_with(self, nid: str, tid: str) -> list[str]:
        return [l for l in self.j.body(nid).splitlines() if f"tid:{tid}" in l]

    def conflicts(self) -> list[dict]:
        if not jts.CONFLICTS_FILE.exists():
            return []
        return [json.loads(l) for l in jts.CONFLICTS_FILE.read_text().splitlines() if l.strip()]

    def src_line(self, nid: str) -> str:
        return next(l for l in self.j.body(nid).splitlines() if "- [" in l)


class HomeTests(ViewsCase):
    def test_home_is_the_nearest_selected_notebook(self):
        self.settle({self.fm: {**ALL, "include_subnotebooks": True},
                     self.md: {**ALL, "include_subnotebooks": True}})
        t_md, t_ae = self.tid_of(self.md_note), self.tid_of(self.ae_note)
        md_tl, fm_tl = self.note(TL, self.md), self.note(TL, self.fm)
        # medara task: home medara (plain row), rolled up into fractional MedTech.
        self.assertEqual(len(self.lines_with(md_tl, t_md)), 1)
        self.assertNotIn("(from", self.lines_with(md_tl, t_md)[0])
        self.assertIn(f"_(from [medara](:/{md_tl}))_", self.lines_with(fm_tl, t_md)[0])
        # Active Engagements is not selected: its task's home is fractional MedTech.
        self.assertNotIn("(from", self.lines_with(fm_tl, t_ae)[0])
        self.assertEqual(self.lines_with(md_tl, t_ae), [])
        self.assertIsNone(self.note(TL, self.ae))
        state = jts.load_state()
        self.assertEqual(state["tasks"][t_md]["home_id"], self.md)
        self.assertEqual(state["tasks"][t_md]["shown_in"], [self.md, self.fm])

    def test_no_selected_ancestor_means_no_00_notes(self):
        self.settle({self.fm: {**ALL, "include_subnotebooks": True}})
        t_ds = self.tid_of(self.ds_note)          # tracked: it has a tid
        for nb in (self.op, self.ds, self.pe):
            for title in (TL, KB, WB):
                self.assertIsNone(self.note(title, nb), (title, nb))
        for nid in (self.note(TL, self.fm), self.note(KB, self.fm), self.note(WB, self.fm)):
            self.assertNotIn(t_ds, self.j.body(nid))
        self.assertIsNone(jts.load_state()["tasks"][t_ds]["home_id"])

    def test_tids_are_added_in_view_less_notebooks(self):
        self.settle({self.fm: {**ALL, "include_subnotebooks": True}})
        self.assertRegex(self.j.body(self.pe_note), r"- \[ \] Buy milk <!-- tid:[a-z0-9]{6} -->")
        self.assertRegex(self.j.body(self.ds_note), r"Update drawings \(Owner: Bob\) <!-- tid:[a-z0-9]{6} -->")

    def test_each_view_is_switchable(self):
        self.settle({self.fm: {"task_list": True, "kanban": False, "weekly": True,
                               "include_subnotebooks": True}})
        self.assertIsNotNone(self.note(TL, self.fm))
        self.assertIsNone(self.note(KB, self.fm))
        self.assertIsNotNone(self.note(WB, self.fm))

    def test_notes_in_trash_are_not_tracked(self):
        tr = self.j.add_notebook("Trash")
        old = self.j.add("Old note", "- [ ] Ancient task\n", tr)
        self.settle({self.fm: {**ALL, "include_subnotebooks": True}, tr: {**ALL}})
        self.assertNotIn("tid:", self.j.body(old))
        self.assertIsNone(self.note(TL, tr))


class RollupTests(ViewsCase):
    def test_rolls_up_into_every_selected_ancestor_with_include_on(self):
        self.settle({self.fm: {**ALL, "include_subnotebooks": True},
                     self.ae: {**ALL, "include_subnotebooks": True},
                     self.md: {**ALL, "include_subnotebooks": False}})
        t = self.tid_of(self.md_note)
        for nb in (self.md, self.ae, self.fm):
            for title in (TL, KB, WB):
                self.assertTrue(self.lines_with(self.note(title, nb), t), (title, nb))
        kb_fm = self.j.body(self.note(KB, self.fm))
        self.assertIn(f"**From:** [medara](:/{self.note(TL, self.md)})", kb_fm)

    def test_not_into_an_ancestor_with_include_off(self):
        self.settle({self.fm: {**ALL, "include_subnotebooks": True},
                     self.ae: {**ALL, "include_subnotebooks": False},
                     self.md: {**ALL, "include_subnotebooks": True}})
        t_md, t_ae = self.tid_of(self.md_note), self.tid_of(self.ae_note)
        ae_tl = self.note(TL, self.ae)
        self.assertEqual(self.lines_with(ae_tl, t_md), [])        # not its home, include off
        self.assertEqual(len(self.lines_with(ae_tl, t_ae)), 1)    # its own home task stays
        self.assertTrue(self.lines_with(self.note(TL, self.fm), t_md))   # skips ae, reaches fm


class WriteBackTests(ViewsCase):
    CONF = None

    def setUp(self):
        super().setUp()
        self.settle({self.fm: {**ALL, "include_subnotebooks": True},
                     self.md: {**ALL, "include_subnotebooks": True}})
        self.t = self.tid_of(self.md_note)
        self.home_tl, self.copy_tl = self.note(TL, self.md), self.note(TL, self.fm)
        self.home_kb, self.copy_kb = self.note(KB, self.md), self.note(KB, self.fm)
        self.copy_wb = self.note(WB, self.fm)

    def edit_note(self, nid: str, old: str, new: str) -> None:
        body = self.j.body(nid)
        self.assertIn(old, body)
        self.j.edit(nid, body.replace(old, new, 1))

    def test_completion_from_a_rollup_list_completes_the_source(self):
        line = self.lines_with(self.copy_tl, self.t)[0]
        self.edit_note(self.copy_tl, line, line.replace("- [ ]", "- [x]", 1))
        self.run_sync()
        self.assertTrue(self.src_line(self.md_note).startswith("- [x] Send the SOW"))
        self.assertEqual(self.lines_with(self.home_tl, self.t), [])
        self.assertEqual(self.conflicts(), [])

    def test_completion_from_a_rollup_board_done_column(self):
        body = self.j.body(self.copy_kb)
        card = body[body.index("## ", body.index("# 🔵 Jason")):body.index(f"tid:{self.t} -->") + 14]
        body = body.replace(card + "\n", "").replace("# ✅ Done\n", "# ✅ Done\n" + card + "\n")
        self.j.edit(self.copy_kb, body)
        self.run_sync()
        self.assertTrue(self.src_line(self.md_note).startswith("- [x]"))

    def test_text_edit_in_a_rollup_copy_is_not_written_but_logged_and_rebuilt(self):
        self.edit_note(self.copy_tl, "Send the SOW", "Send the revised SOW")
        self.run_sync()
        self.assertIn("Send the SOW", self.src_line(self.md_note))
        self.assertNotIn(self.md_note, self.j.written_ids())
        c = self.conflicts()
        self.assertEqual(len(c), 1)
        self.assertEqual((c[0]["tid"], c[0]["copy_notebook"], c[0]["home_notebook"]),
                         (self.t, "fractional MedTech", "medara"))
        self.assertEqual((c[0]["copy_notebook_id"], c[0]["home_notebook_id"]), (self.fm, self.md))
        self.assertIn("Send the revised SOW", c[0]["list_text"])
        self.assertEqual(c[0]["reason"], jts.ROLLUP_REASON)
        # The copy is rebuilt from the source on the same pass.
        self.assertIn("Send the SOW", self.lines_with(self.copy_tl, self.t)[0])
        self.assertNotIn("revised", self.j.body(self.copy_tl))

    def test_owner_and_due_edits_in_rollup_boards_are_not_written(self):
        body = self.j.body(self.copy_kb)
        self.j.edit(self.copy_kb, body.replace(f"**Due:** {self.d5}", f"**Due:** {due(9)}")
                    .replace("# 🔵 Jason", "# 🔵 Katie"))
        wb = self.j.body(self.copy_wb)
        self.run_sync()
        self.assertEqual(self.src_line(self.md_note),
                         f"- [ ] Send the SOW (Owner: Jason, due: {self.d5}) <!-- tid:{self.t} -->")
        self.assertEqual([c["copy_notebook"] for c in self.conflicts()], ["fractional MedTech"])
        self.assertIn("# 🔵 Jason", self.j.body(self.copy_kb))
        self.assertIn(f"**Due:** {self.d5}", self.j.body(self.copy_kb))
        self.assertTrue(wb)

    def test_weekly_date_move_in_a_rollup_copy_is_not_written(self):
        body = self.j.body(self.copy_wb)
        start = body.index("## ", body.index(f"# {date.fromisoformat(self.d5).strftime('%Y-%m-%d %a')}"))
        card = body[start:body.index(f"tid:{self.t} -->") + 14]
        target = f"# {(date.today() + timedelta(days=9)).strftime('%Y-%m-%d %a')}\n"
        self.j.edit(self.copy_wb, body.replace(card + "\n", "").replace(target, target + card + "\n"))
        self.run_sync()
        self.assertIn(f"due: {self.d5}", self.src_line(self.md_note))
        self.assertEqual(len(self.conflicts()), 1)

    def test_the_same_edit_in_the_home_list_is_written(self):
        self.edit_note(self.home_tl, "Send the SOW", "Send the revised SOW")
        self.run_sync()
        self.assertIn("Send the revised SOW", self.src_line(self.md_note))
        self.assertEqual(self.conflicts(), [])
        self.assertIn("Send the revised SOW", self.lines_with(self.copy_tl, self.t)[0])

    def test_owner_edit_on_the_home_board_is_written(self):
        self.j.edit(self.home_kb, self.j.body(self.home_kb).replace("# 🔵 Jason", "# 🔵 Katie"))
        self.run_sync()
        self.assertIn("Owner: Katie", self.src_line(self.md_note))

    def test_home_and_rollup_edits_together_home_wins_rollup_logged(self):
        self.edit_note(self.home_tl, "Send the SOW", "Send the SOW today")
        self.edit_note(self.copy_tl, "Send the SOW", "Skip the SOW")
        self.run_sync()
        self.assertIn("Send the SOW today", self.src_line(self.md_note))
        self.assertEqual([c["reason"] for c in self.conflicts()], [jts.ROLLUP_REASON])

    def _edit_suffixed_row_read_as_home(self, form) -> None:
        # A suffixed row read as a home copy (for example after its home moved up):
        # the edit is applied, the "(from ...)" link is not.
        state = json.loads(jts.STATE_FILE.read_text())
        state["tasks"][self.t]["home_id"] = self.fm
        jts.STATE_FILE.write_text(json.dumps(state))
        line = self.lines_with(self.copy_tl, self.t)[0]
        edited = form(line.replace("Send the SOW", "Send the SOW v2"))
        self.j.edit(self.copy_tl, self.j.body(self.copy_tl).replace(line, edited))
        self.run_sync()
        self.assertIn("Send the SOW v2", self.src_line(self.md_note))
        self.assertNotIn("(from", self.j.body(self.md_note))
        self.assertNotIn("from [", self.j.body(self.md_note))

    def test_suffix_never_reaches_a_source_line(self):
        self._edit_suffixed_row_read_as_home(lambda l: l)

    def test_rich_text_suffix_never_reaches_a_source_line(self):
        self._edit_suffixed_row_read_as_home(
            lambda l: l.replace("_(", "*\\(").replace(")_", "\\)*").replace("[medara]", "\\[medara\\]"))

    def test_rich_text_list_save_without_edits_writes_no_source(self):
        body = self.j.body(self.copy_tl)
        stripped = TID_RE.sub("", body).replace(")_", ")*").replace("_(", "*(")
        self.j.edit(self.copy_tl, stripped)
        self.run_sync()
        self.assertNotIn(self.md_note, self.j.written_ids())
        self.assertEqual(self.conflicts(), [])


class RemovalTests(ViewsCase):
    def test_removed_notebook_loses_its_notes_and_tasks_re_home(self):
        self.settle({self.fm: {**ALL, "include_subnotebooks": True},
                     self.ae: {**ALL, "include_subnotebooks": False},
                     self.md: {**ALL, "include_subnotebooks": True}})
        t = self.tid_of(self.md_note)
        md_notes = [self.note(x, self.md) for x in (TL, KB, WB)]
        self.assertTrue(all(md_notes))
        self.set_views({self.fm: {**ALL, "include_subnotebooks": True},
                        self.ae: {**ALL, "include_subnotebooks": False}})
        self.run_sync()
        for nid in md_notes:
            self.assertNotIn(nid, self.j.notes)
        state = jts.load_state()
        self.assertNotIn(self.md, state["notebook_task_lists"])
        # Next selected ancestor is Active Engagements: now home there (plain row),
        # rolled up into fractional MedTech with a link to Active Engagements.
        ae_tl, fm_tl = self.note(TL, self.ae), self.note(TL, self.fm)
        self.assertNotIn("(from", self.lines_with(ae_tl, t)[0])
        self.assertIn(f"(from [Active Engagements](:/{ae_tl}))", self.lines_with(fm_tl, t)[0])
        self.assertEqual(state["tasks"][t]["home_id"], self.ae)
        self.assertEqual(sorted(d["why"] for d in self.summary["deleted"]),
                         ["notebook not in the views config"] * 3)

    def test_turning_one_view_off_deletes_only_that_note(self):
        self.settle({self.fm: {**ALL, "include_subnotebooks": True}})
        kb = self.note(KB, self.fm)
        self.set_views({self.fm: {"task_list": True, "kanban": False, "weekly": True,
                                  "include_subnotebooks": True}})
        self.run_sync()
        self.assertNotIn(kb, self.j.notes)
        self.assertIsNotNone(self.note(TL, self.fm))
        self.assertIsNotNone(self.note(WB, self.fm))

    def test_dry_run_lists_deletions_and_deletes_nothing(self):
        self.settle({self.fm: {**ALL, "include_subnotebooks": True},
                     self.md: {**ALL, "include_subnotebooks": True}})
        before = set(self.j.notes)
        self.set_views({self.fm: {**ALL, "include_subnotebooks": True}})
        self.run_sync(dry_run=True)
        self.assertEqual(set(self.j.notes), before)
        self.assertEqual(self.j.writes, [])
        self.assertIn("Generated notes to delete: 3", self.summary["plan"])
        self.assertIn("in 'medara'", self.summary["plan"])

    def test_broken_views_file_stops_the_run_before_any_change(self):
        self.settle({self.fm: {**ALL, "include_subnotebooks": True}})
        before = {nid: n["body"] for nid, n in self.j.notes.items()}
        jts.VIEWS_FILE.write_text("{broken")
        with self.assertRaises(vc.ViewsConfigError):
            self.run_sync()
        self.assertEqual({nid: n["body"] for nid, n in self.j.notes.items()}, before)


class MigrationTests(ViewsCase):
    def test_missing_views_file_is_built_from_config_json(self):
        self.assertFalse(jts.VIEWS_FILE.exists())
        self.run_sync()
        conf = vc.load_views(jts.VIEWS_FILE)
        self.assertEqual(sorted(conf), sorted([self.fm, self.op]))   # roots, minus excluded Personal
        self.assertTrue(all(c["include_subnotebooks"] and c["task_list"] and c["kanban"] and c["weekly"]
                            for c in conf.values()))
        self.assertTrue(self.summary["views_migrated"])

    def test_dry_run_does_not_write_the_views_file(self):
        self.run_sync(dry_run=True)
        self.assertFalse(jts.VIEWS_FILE.exists())

    def test_upgrade_from_the_old_per_root_lists_changes_no_note(self):
        # Old state: lists per root, no views file, no routing fields, no sweep_scope.
        self.run_sync()
        self.run_sync()
        state = json.loads(jts.STATE_FILE.read_text())
        for rec in state["tasks"].values():
            for k in ("home_id", "shown_in", "card_due"):
                rec.pop(k, None)
        state.pop("sweep_scope")
        jts.STATE_FILE.write_text(json.dumps(state))
        jts.VIEWS_FILE.unlink()
        self.j.writes.clear()
        self.run_sync()
        self.assertEqual(self.j.writes, [])
        self.assertEqual(self.summary["deleted"], [])
        # Sub-notebook tasks still roll into their root list, labelled by sub-path.
        self.assertIn("Active Engagements > medara", self.j.body(self.note(TL, self.fm)))

    def test_first_pass_sweeps_every_note_once(self):
        # Old state: Personal was excluded, so its unedited notes were never swept and
        # last_run is newer than them. The upgrade pass sweeps every note once. (Since T37 the
        # per-note sweep times catch such a note on any pass.)
        self.run_sync()
        self.run_sync()
        old = self.j.add("Old list", "- [ ] Renew passport\n", self.pe)   # never swept
        state = json.loads(jts.STATE_FILE.read_text())
        state["last_run"] = "2099-01-01T00:00:00+00:00"
        jts.STATE_FILE.write_text(json.dumps(state))
        self.run_sync()                    # incremental: swept anyway, by its per-note time (T37)
        self.assertIn("tid:", self.j.body(old))
        state = json.loads(jts.STATE_FILE.read_text())
        state.pop("note_times")            # state from before T37: only last_run to go by
        state = json.loads(jts.STATE_FILE.read_text())
        state["last_run"] = "2099-01-01T00:00:00+00:00"
        state.pop("sweep_scope")
        jts.STATE_FILE.write_text(json.dumps(state))
        older = self.j.add("Older list", "- [ ] Renew licence\n", self.pe)   # never swept
        self.run_sync()                                               # upgrade: full sweep
        self.assertIn("tid:", self.j.body(older))
        self.assertEqual(json.loads(jts.STATE_FILE.read_text())["sweep_scope"], jts.SWEEP_SCOPE)


if __name__ == "__main__":
    unittest.main()
