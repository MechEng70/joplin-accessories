"""Assign owner: single endpoint, bulk plan/apply, change log. Fake Joplin only."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import joplin_dashboard as jd
import owner_bulk as ob
from test_dashboard import FakeJoplin


BODY1 = ("# ZZ Dashboard test\n"
         "- [ ] Test A (Owner: Jason, due: 2026-12-08) <!-- tid:aaa111 -->\n"
         "- [ ] Test B (due: 2026-12-09) <!-- tid:bbb222 -->\n"
         "- [ ] Test C <!-- tid:ccc333 -->\n"
         "- [ ] Untagged one\n")
BODY2 = "- [ ] Other note task (Owner: Unassigned) <!-- tid:ddd444 -->\n"
ORIGIN = {"Origin": "http://localhost"}


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.log = Path(self.tmp.name) / "owner_changes.jsonl"
        self.joplin = FakeJoplin({
            "n1": {"id": "n1", "title": "ZZ Dashboard test", "body": BODY1, "is_todo": 0},
            "n2": {"id": "n2", "title": "Second", "body": BODY2, "is_todo": 0},
        })
        snap = {"notes": [dict(v) for v in self.joplin.notes.values()], "folders": [], "fetched_at": None}
        for p in (mock.patch.object(jd, "joplin_request", self.joplin),
                  mock.patch.object(jd, "joplin_snapshot", lambda force=False: snap),
                  mock.patch.object(jd, "DASHBOARD_KEY", ""),
                  mock.patch.object(jd, "OWNER_LOG", self.log),
                  mock.patch.object(jd, "SETTINGS_FILE", Path(self.tmp.name) / "settings.json")):
            p.start()
            self.addCleanup(p.stop)
        ob.PLANS.clear()
        self.c = jd.app.test_client()

    def post(self, path, **body):
        return self.c.post(path, json=body, headers=ORIGIN)

    def log_rows(self):
        return [json.loads(x) for x in self.log.read_text().splitlines()] if self.log.exists() else []


class SingleAssignTests(Base):
    def test_assign_writes_owner_keeps_due_and_tid_and_logs(self):
        r = self.post("/api/task/owner", id="bbb222", source_note_id="n1", text="Test B (due: 2026-12-09)", owner="Laura")
        self.assertEqual(r.status_code, 200)
        j = r.get_json()
        self.assertEqual(j["owners"], ["Laura"])
        self.assertEqual(j["due"], "2026-12-09")
        self.assertIn("- [ ] Test B (Owner: Laura, due: 2026-12-09) <!-- tid:bbb222 -->", self.joplin.notes["n1"]["body"])
        self.assertEqual(len(self.joplin.puts), 1)
        row = self.log_rows()[0]
        self.assertEqual((row["kind"], row["note_id"]), ("assign", "n1"))
        self.assertEqual(row["old_line"], "- [ ] Test B (due: 2026-12-09) <!-- tid:bbb222 -->")
        self.assertEqual(row["new_line"], "- [ ] Test B (Owner: Laura, due: 2026-12-09) <!-- tid:bbb222 -->")
        self.assertTrue(row["ts"])

    def test_only_that_line_changes(self):
        self.post("/api/task/owner", id="ccc333", source_note_id="n1", text="Test C", owner="Laura")
        self.assertEqual(self.joplin.notes["n1"]["body"], BODY1.replace("Test C <!--", "Test C (Owner: Laura) <!--"))

    def test_untagged_line(self):
        r = self.post("/api/task/owner", id="line-n1-4", source_note_id="n1", text="Untagged one", owner="Laura")
        self.assertEqual(r.status_code, 200)
        self.assertIn("- [ ] Untagged one (Owner: Laura)", self.joplin.notes["n1"]["body"])

    def test_409_when_line_changed_and_nothing_written(self):
        self.joplin.notes["n1"]["body"] = BODY1.replace("Test B", "Test B edited")
        r = self.post("/api/task/owner", id="bbb222", source_note_id="n1", text="Test B (due: 2026-12-09)", owner="Laura")
        self.assertEqual(r.status_code, 409)
        self.assertTrue(r.get_json()["conflict"])
        self.assertEqual(self.joplin.puts, [])
        self.assertEqual(self.log_rows(), [])

    def test_bad_names_are_400(self):
        for bad in ("", "A, B", "Unassigned", "x" * 61, None):
            r = self.post("/api/task/owner", id="bbb222", source_note_id="n1", owner=bad)
            self.assertEqual(r.status_code, 400, bad)
        self.assertEqual(self.joplin.puts, [])

    def test_native_todo_has_no_owner(self):
        r = self.post("/api/task/owner", id="todo-n1", source_note_id="n1", owner="Laura")
        self.assertEqual(r.status_code, 400)
        self.assertEqual(self.joplin.puts, [])

    def test_read_only_is_403(self):
        with mock.patch.object(jd, "DASHBOARD_KEY", "k"):
            r = self.post("/api/task/owner", id="bbb222", source_note_id="n1", owner="Laura")
        self.assertEqual(r.status_code, 403)
        self.assertEqual(self.joplin.puts, [])

    def test_returned_owners_go_through_the_alias_map(self):
        (Path(self.tmp.name) / "settings.json").write_text(json.dumps({"owner_aliases": {"laura": "Laura Williams"}}))
        r = self.post("/api/task/owner", id="bbb222", source_note_id="n1", text="Test B (due: 2026-12-09)", owner="Laura")
        self.assertEqual(r.get_json()["owners"], ["Laura Williams"])


SHARED = ("- [ ] Shared (Owner: Jason & Katie, due: 2026-12-10) <!-- tid:sss777 -->\n")


class ReassignEndpointTests(Base):
    def setUp(self):
        super().setUp()
        self.joplin.notes["n1"]["body"] = BODY1 + SHARED

    def go(self, **kw):
        return self.post("/api/task/owner", id="sss777", source_note_id="n1",
                         text="Shared (Owner: Jason & Katie, due: 2026-12-10)", **kw)

    def test_replace_one_name_only(self):
        r = self.go(mode="replace", old="Katie", owner="Katie Pitz")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.get_json()["owners"], ["Jason", "Katie Pitz"])
        self.assertIn("- [ ] Shared (Owner: Jason & Katie Pitz, due: 2026-12-10) <!-- tid:sss777 -->", self.joplin.notes["n1"]["body"])
        self.assertEqual(len(self.joplin.puts), 1)
        row = self.log_rows()[0]
        self.assertEqual(row["kind"], "reassign")
        self.assertIn("Jason & Katie,", row["old_line"])
        self.assertIn("Jason & Katie Pitz,", row["new_line"])

    def test_add_a_person(self):
        r = self.go(mode="add", owner="Mary")
        self.assertEqual(r.get_json()["owners"], ["Jason", "Katie", "Mary"])
        self.assertIn("(Owner: Jason & Katie & Mary, due: 2026-12-10)", self.joplin.notes["n1"]["body"])

    def test_replace_through_the_alias_map(self):
        (Path(self.tmp.name) / "settings.json").write_text(json.dumps({"owner_aliases": {"katie": "Katie Pitz"}}))
        r = self.go(mode="replace", old="Katie Pitz", owner="Mary")
        self.assertEqual(r.status_code, 200)
        self.assertIn("(Owner: Jason & Mary,", self.joplin.notes["n1"]["body"])

    def test_409_when_the_name_is_no_longer_on_the_line_and_nothing_written(self):
        self.joplin.notes["n1"]["body"] = self.joplin.notes["n1"]["body"].replace("Jason & Katie", "Jason & Zed")
        r = self.go(mode="replace", old="Katie", owner="Mary")
        self.assertEqual(r.status_code, 409)
        self.assertEqual(self.joplin.puts, [])

    def test_409_when_the_line_text_changed(self):
        self.joplin.notes["n1"]["body"] = self.joplin.notes["n1"]["body"].replace("Shared", "Shared edited")
        self.assertEqual(self.go(mode="add", owner="Mary").status_code, 409)
        self.assertEqual(self.joplin.puts, [])

    def test_bad_input_is_400(self):
        self.assertEqual(self.go(mode="replace", owner="Mary").status_code, 400)           # no old name
        self.assertEqual(self.go(mode="replace", old="", owner="Mary").status_code, 400)
        self.assertEqual(self.go(mode="add", owner="A, B").status_code, 400)
        self.assertEqual(self.go(mode="swap", owner="Mary").status_code, 400)
        self.assertEqual(self.joplin.puts, [])

    def test_no_change_means_no_write_and_no_log(self):
        self.assertEqual(self.go(mode="add", owner="katie").status_code, 200)
        self.assertEqual(self.joplin.puts, [])
        self.assertEqual(self.log_rows(), [])

    def test_read_only_is_403(self):
        with mock.patch.object(jd, "DASHBOARD_KEY", "k"):
            self.assertEqual(self.go(mode="add", owner="Mary").status_code, 403)
        self.assertEqual(self.joplin.puts, [])


TASKS = [
    {"id": "bbb222", "note_id": "n1", "text": "Test B (due: 2026-12-09)"},
    {"id": "ccc333", "note_id": "n1", "text": "Test C"},
    {"id": "ddd444", "note_id": "n2", "text": "Other note task (Owner: Unassigned)"},
]


class BulkAssignTests(Base):
    def plan(self, tasks=TASKS, owner="Laura"):
        return self.post("/api/owners/plan", assign_to=owner, tasks=tasks)

    def test_plan_counts_lines_and_notes_and_writes_nothing(self):
        j = self.plan().get_json()
        self.assertEqual(j["lines"], 3)
        self.assertEqual({n["title"]: n["count"] for n in j["notes"]}, {"ZZ Dashboard test": 2, "Second": 1})
        self.assertEqual(len(j["examples"]), 3)
        self.assertEqual(j["examples"][0]["new"], "- [ ] Test B (Owner: Laura, due: 2026-12-09) <!-- tid:bbb222 -->")
        self.assertEqual(self.joplin.puts, [])
        self.assertEqual(self.log_rows(), [])

    def test_mixed_selection_is_previewed_and_logged_as_assign_and_reassign(self):
        mixed = TASKS[:2] + [{"id": "aaa111", "note_id": "n1", "text": "Test A (Owner: Jason, due: 2026-12-08)"}]
        j = self.plan(tasks=mixed).get_json()
        self.assertEqual((j["assigned"], j["reassigned"]), (2, 1))
        pid = j["plan_id"]
        self.post("/api/owners/apply", plan_id=pid, note_id="n1")
        kinds = {r["old_line"].split("<!--")[0].strip(): r["kind"] for r in self.log_rows()}
        self.assertEqual(kinds["- [ ] Test A (Owner: Jason, due: 2026-12-08)"], "reassign")
        self.assertEqual(kinds["- [ ] Test C"], "assign")
        self.assertIn("Test A (Owner: Laura, due: 2026-12-08)", self.joplin.notes["n1"]["body"])

    def test_plan_rejects_bad_input(self):
        self.assertEqual(self.plan(owner="A, B").status_code, 400)
        self.assertEqual(self.plan(tasks=[]).status_code, 400)
        self.assertEqual(self.plan(tasks="x").status_code, 400)
        self.assertEqual(self.plan(tasks=[{"id": 1}]).status_code, 400)
        self.assertEqual(self.plan(tasks=TASKS * 200).status_code, 400)  # over the limit

    def test_native_todos_are_listed_as_unsupported_not_counted(self):
        j = self.plan(tasks=TASKS + [{"id": "todo-n1", "note_id": "n1", "text": "x"}]).get_json()
        self.assertEqual(j["lines"], 3)
        self.assertEqual(len(j["skipped"]), 1)

    def test_apply_one_note_at_a_time_with_one_put_per_note(self):
        pid = self.plan().get_json()["plan_id"]
        r1 = self.post("/api/owners/apply", plan_id=pid, note_id="n1").get_json()
        self.assertEqual((r1["changed"], r1["skipped"]), (2, []))
        self.assertEqual(len(self.joplin.puts), 1)
        self.assertEqual(self.joplin.puts[0][0], "n1")
        body = self.joplin.notes["n1"]["body"]
        self.assertIn("Test B (Owner: Laura, due: 2026-12-09)", body)
        self.assertIn("Test C (Owner: Laura) <!-- tid:ccc333 -->", body)
        self.assertIn("Test A (Owner: Jason, due: 2026-12-08)", body)   # not in the plan: untouched
        self.assertIn("Untagged one\n", body)
        self.assertEqual(self.joplin.notes["n2"]["body"], BODY2)         # second note not applied yet
        r2 = self.post("/api/owners/apply", plan_id=pid, note_id="n2").get_json()
        self.assertEqual(r2["changed"], 1)
        self.assertIn("(Owner: Laura)", self.joplin.notes["n2"]["body"])
        self.assertNotIn("Unassigned", self.joplin.notes["n2"]["body"])
        self.assertEqual(len(self.joplin.puts), 2)

    def test_changed_line_is_skipped_and_listed_never_overwritten(self):
        pid = self.plan().get_json()["plan_id"]
        self.joplin.notes["n1"]["body"] = BODY1.replace("Test C", "Test C edited in Joplin")
        r = self.post("/api/owners/apply", plan_id=pid, note_id="n1").get_json()
        self.assertEqual(r["changed"], 1)
        self.assertEqual(len(r["skipped"]), 1)
        self.assertIn("Test C", r["skipped"][0]["text"])
        self.assertIn("changed", r["skipped"][0]["reason"].lower())
        self.assertIn("Test C edited in Joplin <!--", self.joplin.notes["n1"]["body"])
        self.assertNotIn("Owner: Laura) <!-- tid:ccc333", self.joplin.notes["n1"]["body"])

    def test_nothing_changes_means_no_put(self):
        pid = self.plan().get_json()["plan_id"]
        self.joplin.notes["n1"]["body"] = "gone\n"
        r = self.post("/api/owners/apply", plan_id=pid, note_id="n1").get_json()
        self.assertEqual((r["changed"], len(r["skipped"])), (0, 2))
        self.assertEqual(self.joplin.puts, [])

    def test_applying_the_same_note_twice_is_a_no_op(self):
        pid = self.plan().get_json()["plan_id"]
        self.post("/api/owners/apply", plan_id=pid, note_id="n1")
        again = self.post("/api/owners/apply", plan_id=pid, note_id="n1").get_json()
        self.assertEqual((again["changed"], again["skipped"]), (0, []))
        self.assertEqual(len(self.joplin.puts), 1)

    def test_unknown_plan_or_note(self):
        self.assertEqual(self.post("/api/owners/apply", plan_id="nope", note_id="n1").status_code, 404)
        pid = self.plan().get_json()["plan_id"]
        self.assertEqual(self.post("/api/owners/apply", plan_id=pid, note_id="zzz").status_code, 404)
        self.assertEqual(self.joplin.puts, [])

    def test_every_change_is_logged_with_the_plan_id(self):
        pid = self.plan().get_json()["plan_id"]
        self.post("/api/owners/apply", plan_id=pid, note_id="n1")
        rows = self.log_rows()
        self.assertEqual(len(rows), 2)
        self.assertTrue(all(r["merge_id"] == pid and r["kind"] == "assign" and r["note_id"] == "n1" for r in rows))
        self.assertIn("Test C", rows[1]["old_line"])
        self.assertIn("(Owner: Laura)", rows[1]["new_line"])

    def test_client_cannot_make_the_server_write_other_lines(self):
        # text from the client only verifies the line; the new line is built from the note itself
        evil = [{"id": "ccc333", "note_id": "n1", "text": "Test C"}]
        pid = self.plan(tasks=evil).get_json()["plan_id"]
        self.post("/api/owners/apply", plan_id=pid, note_id="n1")
        self.assertEqual(self.joplin.notes["n1"]["body"], BODY1.replace("Test C <!--", "Test C (Owner: Laura) <!--"))

    def test_apply_needs_edit_access(self):
        pid = self.plan().get_json()["plan_id"]
        with mock.patch.object(jd, "DASHBOARD_KEY", "k"):
            self.assertEqual(self.post("/api/owners/apply", plan_id=pid, note_id="n1").status_code, 403)
            self.assertEqual(self.post("/api/owners/plan", assign_to="L", tasks=TASKS).status_code, 403)
        self.assertEqual(self.joplin.puts, [])

    def test_plans_expire(self):
        pid = self.plan().get_json()["plan_id"]
        ob.PLANS.expire_all()
        self.assertEqual(self.post("/api/owners/apply", plan_id=pid, note_id="n1").status_code, 404)


class LogTests(unittest.TestCase):
    def test_append_and_read_round_trip_and_ignores_bad_lines(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "sub" / "log.jsonl"
            ob.append_log(p, [{"a": 1}, {"b": 2}])
            ob.append_log(p, [{"c": 3}])
            with open(p, "a") as f:
                f.write("not json\n")
            self.assertEqual(ob.read_log(p), [{"a": 1}, {"b": 2}, {"c": 3}])
            self.assertEqual(ob.read_log(Path(d) / "missing.jsonl"), [])


if __name__ == "__main__":
    unittest.main()


class NoteViewTests(Base):
    def setUp(self):
        super().setUp()
        self.client = jd.app.test_client()

    def test_returns_title_body_line_and_link(self):
        j = self.client.get("/api/note/n1?tid=bbb222").get_json()
        self.assertEqual((j["title"], j["line"]), ("ZZ Dashboard test", 3))
        self.assertEqual(j["link"], "joplin://x-callback-url/openNote?id=n1")
        self.assertIn("Test C", j["body"])

    def test_line_by_text_when_no_tid_and_null_when_missing(self):
        self.assertEqual(self.client.get("/api/note/n1?tid=line-n1-4&text=Untagged one").get_json()["line"], 5)
        self.assertEqual(self.client.get("/api/note/n1?tid=bbb222&text=old wording").get_json()["line"], 3)
        self.assertIsNone(self.client.get("/api/note/n1?tid=nope").get_json()["line"])
        self.assertIsNone(self.client.get("/api/note/n1?tid=todo-n1").get_json()["line"])

    def test_bad_id_is_400_and_key_required_when_set(self):
        self.assertEqual(self.client.get("/api/note/..%2Fx").status_code, 404)
        self.assertEqual(self.client.get("/api/note/a-b").status_code, 400)
        with mock.patch.object(jd, "DASHBOARD_KEY", "secret"):
            self.assertEqual(self.client.get("/api/note/n1").status_code, 403)
