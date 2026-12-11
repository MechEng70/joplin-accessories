"""Owner merge: pure helpers."""

import unittest

import owner_merge as om
from joplin_common import task_edit as te


class MergeLineTests(unittest.TestCase):
    def test_replaces_every_from_name_and_keeps_the_rest(self):
        line = "- [ ] A (Owner: Katie, due: 2026-12-09) <!-- tid:aaa111 -->"
        self.assertEqual(om.merge_line(line, ["Katie", "Katie P"], "Katie Pitz"),
                         "- [ ] A (Owner: Katie Pitz, due: 2026-12-09) <!-- tid:aaa111 -->")

    def test_shared_owner_keeps_other_name_and_separator(self):
        self.assertEqual(om.merge_line("- [ ] A (Owner: Jason / Katie)", ["Katie"], "Katie Pitz"),
                         "- [ ] A (Owner: Jason / Katie Pitz)")

    def test_two_from_names_on_one_line_collapse_to_one(self):
        self.assertEqual(om.merge_line("- [ ] A (Owner: Katie & Katie P)", ["Katie", "Katie P"], "Katie Pitz"),
                         "- [ ] A (Owner: Katie Pitz)")

    def test_name_already_the_target_is_kept_once(self):
        self.assertEqual(om.merge_line("- [ ] A (Owner: Katie & Katie Pitz)", ["Katie"], "Katie Pitz"),
                         "- [ ] A (Owner: Katie Pitz)")

    def test_case_insensitive_and_done_lines(self):
        self.assertEqual(om.merge_line("- [x] A (Owner: KATIE)", ["katie"], "Katie Pitz"),
                         "- [x] A (Owner: Katie Pitz)")

    def test_no_match_raises(self):
        with self.assertRaises(te.TaskLineError):
            om.merge_line("- [ ] A (Owner: Laura)", ["Katie"], "Katie Pitz")

    def test_alias_map_counts_as_the_name(self):
        self.assertEqual(om.merge_line("- [ ] A (Owner: Kate)", ["Katie"], "Katie Pitz", {"kate": "Katie"}),
                         "- [ ] A (Owner: Katie Pitz)")


class CleanNamesTests(unittest.TestCase):
    def test_target_is_removed_from_sources(self):
        self.assertEqual(om.clean_names(["Katie", "katie pitz", "Katie"], "Katie Pitz"), (["Katie"], "Katie Pitz"))

    def test_bad_input(self):
        for froms, to in ((["Katie"], ""), (["Katie"], "A, B"), ([], "X"), (["Unassigned"], "X"), (["X"], "X"), ("Katie", "X")):
            with self.assertRaises(ValueError):
                om.clean_names(froms, to)


BODY = ("# Notes\n"
        "- [ ] One (Owner: Katie) <!-- tid:aaa111 -->\n"
        "- [x] Two (Owner: Jason & Katie P, due: 2026-12-01) <!-- tid:bbb222 -->\n"
        "- [ ] Three (Owner: Laura) <!-- tid:ccc333 -->\n"
        "- [ ] **Katie:** four <!-- tid:ddd444 -->\n")


class BodyTests(unittest.TestCase):
    def test_matching_lines_open_and_done_only_owner_field(self):
        m = om.matching_lines(BODY, ["Katie", "Katie P"], "Katie Pitz")
        self.assertEqual([i for i, _, _ in m], [1, 2])
        self.assertIn("(Owner: Jason & Katie Pitz, due: 2026-12-01)", m[1][2])

    def test_prefix_only_lines_are_counted_apart(self):
        self.assertEqual(om.prefix_only_count(BODY, ["Katie"]), 1)

    def test_apply_rewrites_only_planned_lines(self):
        planned = [l for _, l, _ in om.matching_lines(BODY, ["Katie"], "Katie Pitz")]
        new, pairs, skipped = om.apply_to_body(BODY, planned, ["Katie"], "Katie Pitz")
        self.assertEqual(len(pairs), 1)
        self.assertEqual(skipped, [])
        self.assertIn("(Owner: Katie Pitz) <!-- tid:aaa111", new)
        self.assertIn("Katie P,", new)                       # not a from name: untouched
        self.assertTrue(new.endswith("four <!-- tid:ddd444 -->\n"))

    def test_apply_skips_a_line_that_changed_since_the_plan(self):
        planned = [l for _, l, _ in om.matching_lines(BODY, ["Katie"], "Katie Pitz")]
        edited = BODY.replace("One (", "One edited (")
        new, pairs, skipped = om.apply_to_body(edited, planned, ["Katie"], "Katie Pitz")
        self.assertEqual(pairs, [])
        self.assertEqual(len(skipped), 1)
        self.assertEqual(new, edited)

    def test_apply_keeps_crlf(self):
        body = "- [ ] One (Owner: Katie)\r\n- [ ] Two\r\n"
        new, pairs, _ = om.apply_to_body(body, ["- [ ] One (Owner: Katie)"], ["Katie"], "Katie Pitz")
        self.assertEqual(new, "- [ ] One (Owner: Katie Pitz)\r\n- [ ] Two\r\n")

    def test_undo_restores_where_the_line_is_unchanged_and_skips_the_rest(self):
        planned = [l for _, l, _ in om.matching_lines(BODY, ["Katie", "Katie P"], "Katie Pitz")]
        merged, pairs, _ = om.apply_to_body(BODY, planned, ["Katie", "Katie P"], "Katie Pitz")
        recs = [{"old_line": o, "new_line": n} for o, n in pairs]
        back, done, skipped = om.undo_body(merged, recs)
        self.assertEqual((back, done, skipped), (BODY, 2, []))
        edited = merged.replace("One", "One edited").replace("Owner: Katie Pitz)", "Owner: Katie Pitz)", 1)
        back, done, skipped = om.undo_body(edited, recs)
        self.assertEqual(done, 1)
        self.assertEqual(len(skipped), 1)
        self.assertIn("One edited", back)


if __name__ == "__main__":
    unittest.main()


# ── Endpoints (fake Joplin) ──────────────────────────────────────────────────
from unittest import mock  # noqa: E402
import joplin_dashboard as jd  # noqa: E402
import tempfile as _tempfile  # noqa: E402
from pathlib import Path as _Path  # noqa: E402
# Never write the task log next to the real settings.json during tests.
jd.TASK_LOG = _Path(_tempfile.mkdtemp(prefix="dash-test-")) / "task_changes.jsonl"
jd.log.setLevel("WARNING")  # quiet the per-write INFO lines
from test_owner_assign import Base  # noqa: E402

M1 = ("- [ ] One (Owner: Katie, due: 2026-12-08) <!-- tid:aaa111 -->\n"
      "- [x] Two (Owner: Jason & Katie P) <!-- tid:bbb222 -->\n"
      "- [ ] Three (Owner: Laura) <!-- tid:ccc333 -->\n"
      "- [ ] **Katie:** four <!-- tid:ddd444 -->\n")
M2 = "- [ ] Other (Owner: Katie) <!-- tid:eee555 -->\n"


class MergeEndpointTests(Base):
    def setUp(self):
        super().setUp()
        self.joplin.notes["n1"]["body"] = M1
        self.joplin.notes["n2"]["body"] = M2

    def plan(self, **kw):
        body = {"from": ["Katie", "Katie P"], "to": "Katie Pitz"}
        body.update(kw)
        return self.post("/api/owners/merge/plan", **body)

    def _refresh_snapshot(self):
        # Base builds the snapshot from the notes at setUp: rebuild it with the merge bodies.
        import joplin_dashboard as jd
        from unittest import mock
        snap = {"notes": [dict(v) for v in self.joplin.notes.values()], "folders": [], "fetched_at": None}
        p = mock.patch.object(jd, "joplin_snapshot", lambda force=False: snap)
        p.start()
        self.addCleanup(p.stop)

    def test_plan_counts_lines_notes_and_flags_prefix_only(self):
        self._refresh_snapshot()
        j = self.plan().get_json()
        self.assertEqual((j["lines"], len(j["notes"]), j["prefix_only"]), (3, 2, 1))
        self.assertEqual(len(j["examples"]), 3)
        self.assertEqual(self.joplin.puts, [])
        j2 = self.plan(**{"from": ["Katie"]}).get_json()
        self.assertEqual((j2["lines"], j2["prefix_only"]), (2, 1))

    def test_plan_rejects_bad_names_and_empty_result(self):
        self._refresh_snapshot()
        self.assertEqual(self.plan(to="").status_code, 400)
        self.assertEqual(self.plan(**{"from": []}).status_code, 400)
        self.assertEqual(self.plan(**{"from": ["Nobody"]}).status_code, 400)

    def test_apply_one_note_at_a_time_logs_and_leaves_others(self):
        self._refresh_snapshot()
        pid = self.plan().get_json()["plan_id"]
        r = self.post("/api/owners/apply", plan_id=pid, note_id="n1").get_json()
        self.assertEqual((r["changed"], r["skipped"]), (2, []))
        body = self.joplin.notes["n1"]["body"]
        self.assertIn("(Owner: Katie Pitz, due: 2026-12-08)", body)
        self.assertIn("(Owner: Jason & Katie Pitz)", body)
        self.assertIn("(Owner: Laura)", body)
        self.assertIn("**Katie:** four", body)
        self.assertEqual(self.joplin.notes["n2"]["body"], M2)
        rows = self.log_rows()
        self.assertEqual({x["kind"] for x in rows}, {"merge"})
        self.assertEqual(len(rows), 2)
        self.assertEqual(len({x["merge_id"] for x in rows}), 1)

    def test_apply_twice_is_a_no_op(self):
        self._refresh_snapshot()
        pid = self.plan().get_json()["plan_id"]
        self.post("/api/owners/apply", plan_id=pid, note_id="n1")
        again = self.post("/api/owners/apply", plan_id=pid, note_id="n1").get_json()
        self.assertEqual(again["changed"], 0)
        self.assertEqual(len(self.joplin.puts), 1)

    def test_changed_line_is_skipped_and_listed(self):
        self._refresh_snapshot()
        pid = self.plan().get_json()["plan_id"]
        self.joplin.notes["n1"]["body"] = M1.replace("One (", "One edited (")
        r = self.post("/api/owners/apply", plan_id=pid, note_id="n1").get_json()
        self.assertEqual(r["changed"], 1)
        self.assertEqual(len(r["skipped"]), 1)
        self.assertIn("One (Owner: Katie", r["skipped"][0]["text"])
        self.assertIn("One edited (Owner: Katie,", self.joplin.notes["n1"]["body"])

    def test_apply_needs_edit_access_and_plan(self):
        from unittest import mock
        import joplin_dashboard as jd
        self._refresh_snapshot()
        pid = self.plan().get_json()["plan_id"]
        with mock.patch.object(jd, "DASHBOARD_KEY", "k"):
            self.assertEqual(self.post("/api/owners/apply", plan_id=pid, note_id="n1").status_code, 403)
            self.assertEqual(self.post("/api/owners/undo", note_id="n1").status_code, 403)
            self.assertEqual(self.post("/api/owners/merge/plan", **{"from": ["Katie"], "to": "K"}).status_code, 403)
        self.assertEqual(self.post("/api/owners/apply", plan_id="nope", note_id="n1").status_code, 404)
        self.assertEqual(self.joplin.puts, [])

    def merged(self):
        self._refresh_snapshot()
        pid = self.plan().get_json()["plan_id"]
        for n in ("n1", "n2"):
            self.post("/api/owners/apply", plan_id=pid, note_id=n)
        return pid

    def test_last_merge_reports_lines_and_notes(self):
        self.assertIsNone(self.c.get("/api/owners/last-merge").get_json()["merge"])
        pid = self.merged()
        m = self.c.get("/api/owners/last-merge").get_json()["merge"]
        self.assertEqual((m["merge_id"], m["lines"], len(m["notes"])), (pid, 3, 2))
        self.assertIn("Katie Pitz", m["label"])

    def test_undo_restores_each_note_from_the_log(self):
        pid = self.merged()
        for n in ("n1", "n2"):
            r = self.post("/api/owners/undo", merge_id=pid, note_id=n).get_json()
            self.assertEqual(r["skipped"], [])
        self.assertEqual(self.joplin.notes["n1"]["body"], M1)
        self.assertEqual(self.joplin.notes["n2"]["body"], M2)
        self.assertIsNone(self.c.get("/api/owners/last-merge").get_json()["merge"])
        self.assertEqual(self.post("/api/owners/undo", merge_id=pid, note_id="n1").status_code, 404)
        self.assertEqual({x["kind"] for x in self.log_rows()}, {"merge", "undo"})

    def test_undo_skips_a_line_edited_since_the_merge(self):
        pid = self.merged()
        self.joplin.notes["n1"]["body"] = self.joplin.notes["n1"]["body"].replace("One (", "One edited (")
        r = self.post("/api/owners/undo", merge_id=pid, note_id="n1").get_json()
        self.assertEqual(r["restored"], 1)
        self.assertEqual(len(r["skipped"]), 1)
        self.assertIn("(Owner: Jason & Katie P)", self.joplin.notes["n1"]["body"])
        self.assertIn("One edited (Owner: Katie Pitz", self.joplin.notes["n1"]["body"])

    def test_undo_with_nothing_is_404(self):
        self.assertEqual(self.post("/api/owners/undo", note_id="n1").status_code, 404)


class MixedAndWhitespaceTests(unittest.TestCase):
    def test_mixed_separators_replace_only_the_named_person(self):
        line = "- [ ] Do it (Owner: Core engineering team / Jonathan, Lexi, Katie) <!-- tid:aaa111 -->"
        self.assertEqual(om.merge_line(line, ["Katie"], "Katie Pitz"),
                         "- [ ] Do it (Owner: Core engineering team / Jonathan, Lexi, Katie Pitz) <!-- tid:aaa111 -->")

    def test_undo_still_restores_when_joplin_added_a_trailing_nbsp(self):
        old = "- [ ] Test A (Owner: Jason & Katie Pitz, due: 2026-12-08)"
        new = "- [ ] Test A (Owner: Jason & Katie, due: 2026-12-08)"
        back, done, skipped = om.undo_body(new + "\xa0\nnext\n", [{"old_line": old, "new_line": new}])
        self.assertEqual((done, skipped), (1, []))
        self.assertEqual(back, old + "\xa0\nnext\n")

    def test_undo_still_skips_a_real_edit(self):
        old, new = "- [ ] Test A (Owner: Katie Pitz)", "- [ ] Test A (Owner: Katie)"
        back, done, skipped = om.undo_body("- [ ] Test A EDited (Owner: Katie)\n", [{"old_line": old, "new_line": new}])
        self.assertEqual((done, len(skipped)), (0, 1))
        self.assertEqual(back, "- [ ] Test A EDited (Owner: Katie)\n")

    def test_apply_matches_a_planned_line_that_gained_an_nbsp(self):
        planned = ["- [ ] One (Owner: Katie)"]
        new, pairs, skipped = om.apply_to_body("- [ ] One (Owner: Katie)\xa0\n", planned, ["Katie"], "Katie Pitz")
        self.assertEqual(skipped, [])
        self.assertEqual(new, "- [ ] One (Owner: Katie Pitz)\xa0\n")


class ScopeAndPickTests(Base):
    """Three notebooks' worth of notes, to test names, scope and excluded notes."""
    A = ("- [ ] a1 (Owner: Katie) <!-- tid:a11111 -->\n"
         "- [x] a2 (Owner: Katy) <!-- tid:a22222 -->\n"
         "- [ ] a3 (Owner: Kate P) <!-- tid:a33333 -->\n")
    B = "- [ ] b1 (Owner: Katie) <!-- tid:b11111 -->\n"
    C = "- [ ] c1 (Owner: Katy & Jason) <!-- tid:c11111 -->\n"

    def setUp(self):
        super().setUp()
        j = self.joplin
        j.notes = {"n1": {"id": "n1", "title": "A note", "body": self.A, "parent_id": "fa", "is_todo": 0},
                   "n2": {"id": "n2", "title": "B note", "body": self.B, "parent_id": "fb", "is_todo": 0},
                   "n3": {"id": "n3", "title": "C note", "body": self.C, "parent_id": "fb", "is_todo": 0}}
        self.folders = [{"id": "fa", "title": "Alpha", "parent_id": ""}, {"id": "fb", "title": "Beta", "parent_id": ""}]
        snap = {"notes": [dict(v) for v in j.notes.values()], "folders": self.folders, "fetched_at": None}
        p = mock.patch.object(jd, "joplin_snapshot", lambda force=False: snap)
        p.start()
        self.addCleanup(p.stop)

    def plan(self, **kw):
        body = {"from": ["Katie", "Katy", "Kate P"], "to": "Katie"}
        body.update(kw)
        return self.post("/api/owners/merge/plan", **body)

    def test_three_names_into_one_of_them_counts_open_and_done(self):
        j = self.plan().get_json()
        self.assertEqual(j["from"], ["Katy", "Kate P"])         # the target is not a source
        self.assertEqual((j["lines"], j["open"], j["done"], len(j["notes"])), (3, 2, 1, 2))
        self.assertEqual({n["notebook_name"] for n in j["notes"]}, {"Alpha", "Beta"})
        self.assertEqual(self.joplin.puts, [])

    def test_merge_into_a_name_nobody_has_yet(self):
        j = self.plan(to="Katie Pitz", **{"from": ["Katie", "Katy", "Kate P"]}).get_json()
        self.assertEqual(j["lines"], 5)
        for n in j["notes"]:
            self.post("/api/owners/apply", plan_id=j["plan_id"], note_id=n["note_id"])
        self.assertEqual(self.joplin.notes["n1"]["body"].count("Owner: Katie Pitz"), 3)
        self.assertIn("(Owner: Katie Pitz & Jason)", self.joplin.notes["n3"]["body"])

    def test_scope_limits_to_the_chosen_root_notebooks(self):
        j = self.plan(notebooks=["fa"]).get_json()
        self.assertEqual({n["note_id"] for n in j["notes"]}, {"n1"})
        self.assertEqual(j["lines"], 2)
        j = self.plan(notebooks=["fb"]).get_json()
        self.assertEqual({n["note_id"] for n in j["notes"]}, {"n3"})

    def test_bad_scope_is_400(self):
        for bad in ([], "fa", [1]):
            self.assertEqual(self.plan(notebooks=bad).status_code, 400)

    def test_a_note_left_out_is_never_touched(self):
        j = self.plan(to="Katie Pitz").get_json()
        self.assertIn("n2", {n["note_id"] for n in j["notes"]})
        for n in j["notes"]:
            if n["note_id"] != "n2":
                self.post("/api/owners/apply", plan_id=j["plan_id"], note_id=n["note_id"])
        self.assertEqual(self.joplin.notes["n2"]["body"], self.B)
        self.assertEqual([p[0] for p in self.joplin.puts].count("n2"), 0)

    def test_undo_right_after_a_merge_restores_everything(self):
        j = self.plan().get_json()
        for n in j["notes"]:
            self.post("/api/owners/apply", plan_id=j["plan_id"], note_id=n["note_id"])
        m = self.c.get("/api/owners/last-merge").get_json()["merge"]
        self.assertEqual(m["lines"], 3)
        for n in m["notes"]:
            r = self.post("/api/owners/undo", merge_id=m["merge_id"], note_id=n["note_id"]).get_json()
            self.assertEqual(r["skipped"], [])
        self.assertEqual(self.joplin.notes["n1"]["body"], self.A)
        self.assertEqual(self.joplin.notes["n3"]["body"], self.C)

    def test_undo_works_after_joplin_added_an_nbsp(self):
        j = self.plan().get_json()
        for n in j["notes"]:
            self.post("/api/owners/apply", plan_id=j["plan_id"], note_id=n["note_id"])
        b = self.joplin.notes["n3"]["body"]
        self.joplin.notes["n3"]["body"] = b.rstrip("\n") + "\xa0\n"
        m = self.c.get("/api/owners/last-merge").get_json()["merge"]
        r = self.post("/api/owners/undo", merge_id=m["merge_id"], note_id="n3").get_json()
        self.assertEqual((r["restored"], r["skipped"]), (1, []))
        self.assertIn("Owner: Katy & Jason)", self.joplin.notes["n3"]["body"])


class OwnerStatsTests(unittest.TestCase):
    def test_counts_open_and_total_including_done_and_aliases(self):
        tasks = [{"text": "a (Owner: Katie)", "checked": False}, {"text": "b (Owner: Katie)", "checked": True},
                 {"text": "c (Owner: Jason & Kate)", "checked": True}, {"text": "d", "checked": False},
                 {"text": "native", "checked": False, "native": True}]
        r = jd.owner_stats(tasks, {"kate": "Katie"})
        self.assertEqual(r["Katie"], {"open": 1, "total": 3})
        self.assertEqual(r["Jason"], {"open": 0, "total": 1})
        self.assertEqual(r["Unassigned"], {"open": 1, "total": 1})
