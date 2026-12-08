"""Owner merge: pure helpers."""

import unittest

import owner_merge as om
import task_edit as te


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
