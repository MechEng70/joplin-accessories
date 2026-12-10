"""Tests for task_edit: line rewrites, tid matching, owner rule, buckets."""

import unittest
from datetime import date, datetime
from zoneinfo import ZoneInfo

import task_edit as te


class SetDueTests(unittest.TestCase):
    def test_change_lowercase_iso(self):
        line = "- [ ] Do it (Owner: Jason, due: 2026-05-14) <!-- tid:abc123 -->\n"
        self.assertEqual(te.set_due_line(line, "2026-06-01"),
                         "- [ ] Do it (Owner: Jason, due: 2026-06-01) <!-- tid:abc123 -->\n")

    def test_capital_due_and_us_format_normalized(self):
        self.assertEqual(te.set_due_line("- [ ] A (Owner: Jason, Due: 5/14/2026)", "2026-06-01"),
                         "- [ ] A (Owner: Jason, due: 2026-06-01)")

    def test_long_date_with_comma_replaced_whole(self):
        self.assertEqual(te.set_due_line("- [ ] A (Owner: Jason, Due: May 14, 2026) <!-- tid:abc123 -->", "2026-06-01"),
                         "- [ ] A (Owner: Jason, due: 2026-06-01) <!-- tid:abc123 -->")

    def test_due_first_then_owner(self):
        self.assertEqual(te.set_due_line("- [ ] A (Due: May 14, 2026, Owner: Jason)", "2026-06-01"),
                         "- [ ] A (due: 2026-06-01, Owner: Jason)")

    def test_free_text_due_replaced(self):
        self.assertEqual(te.set_due_line("- [ ] A (Owner: Jason, Due: before next meeting)", "2026-06-01"),
                         "- [ ] A (Owner: Jason, due: 2026-06-01)")

    def test_missing_due_added_to_owner_paren(self):
        self.assertEqual(te.set_due_line("- [ ] A (Owner: Jason) <!-- tid:abc123 -->", "2026-06-01"),
                         "- [ ] A (Owner: Jason, due: 2026-06-01) <!-- tid:abc123 -->")

    def test_missing_meta_adds_paren_before_tid(self):
        self.assertEqual(te.set_due_line("- [ ] Plain task <!-- tid:abc123 -->", "2026-06-01"),
                         "- [ ] Plain task (due: 2026-06-01) <!-- tid:abc123 -->")
        self.assertEqual(te.set_due_line("- [ ] Plain task", "2026-06-01"),
                         "- [ ] Plain task (due: 2026-06-01)")

    def test_unrelated_paren_kept(self):
        self.assertEqual(te.set_due_line("- [ ] See (the doc) now", "2026-06-01"),
                         "- [ ] See (the doc) now (due: 2026-06-01)")

    def test_indent_and_crlf_preserved(self):
        self.assertEqual(te.set_due_line("   - [ ] A (Owner: J)\r\n", "2026-06-01"),
                         "   - [ ] A (Owner: J, due: 2026-06-01)\r\n")

    def test_word_overdue_is_not_a_due_key(self):
        self.assertEqual(te.set_due_line("- [ ] Fix overdue: invoices", "2026-06-01"),
                         "- [ ] Fix overdue: invoices (due: 2026-06-01)")


class ClearDueTests(unittest.TestCase):
    def test_keeps_owner(self):
        self.assertEqual(te.clear_due_line("- [ ] A (Owner: Jason, due: 2026-05-14) <!-- tid:abc123 -->"),
                         "- [ ] A (Owner: Jason) <!-- tid:abc123 -->")

    def test_long_date_removed_whole(self):
        self.assertEqual(te.clear_due_line("- [ ] A (Owner: Jason, Due: May 14, 2026)"),
                         "- [ ] A (Owner: Jason)")

    def test_due_first(self):
        self.assertEqual(te.clear_due_line("- [ ] A (Due: 5/14/2026, Owner: Jason)"),
                         "- [ ] A (Owner: Jason)")

    def test_only_due_drops_the_paren(self):
        self.assertEqual(te.clear_due_line("- [ ] A (due: 2026-05-14) <!-- tid:abc123 -->"),
                         "- [ ] A <!-- tid:abc123 -->")

    def test_no_due_unchanged(self):
        line = "- [ ] A (Owner: Jason)\n"
        self.assertEqual(te.clear_due_line(line), line)


class DoneAndReadTests(unittest.TestCase):
    def test_done_flips_box_only(self):
        self.assertEqual(te.set_done_line("  - [ ] A (Owner: J, due: x) <!-- tid:abc123 -->\n"),
                         "  - [x] A (Owner: J, due: x) <!-- tid:abc123 -->\n")

    def test_parse_all_date_forms(self):
        for txt in ("2026-05-14", "5/14/2026", "05/14/2026", "May 14, 2026", "May 14 2026",
                    "14 May 2026", "Sept 14, 2026"):
            d, free = te.parse_due(f"A (Owner: J, Due: {txt})")
            self.assertIsNotNone(d, txt)
            self.assertIsNone(free)
        self.assertEqual(te.parse_due("A (Owner: J, Due: May 14, 2026)")[0], date(2026, 5, 14))
        self.assertEqual(te.parse_due("A (Owner: J, due: 2026-05-14)")[0], date(2026, 5, 14))

    def test_free_text_is_no_date_with_original_text(self):
        self.assertEqual(te.parse_due("A (Owner: J, Due: before next meeting)"),
                         (None, "before next meeting"))

    def test_date_anywhere_in_due_text_wins(self):
        def d(txt):
            return te.parse_due(f"A (Owner: J, Due: {txt})")
        self.assertEqual(d("Monday 2026-12-08"), (date(2026, 12, 8), None))   # wrong weekday ignored
        self.assertEqual(d("Week of 2026-09-30"), (date(2026, 9, 30), None))
        self.assertEqual(d("by 12/8/2026 at the latest"), (date(2026, 12, 8), None))
        self.assertEqual(d("Tue Dec 8, 2026"), (date(2026, 12, 8), None))
        self.assertEqual(d("end of day 8 December 2026"), (date(2026, 12, 8), None))
        self.assertEqual(d("2026-12-08 (maybe 2026-12-15)"), (date(2026, 12, 8), None))
        self.assertEqual(te.parse_due("A (Owner: J, due: Monday 2026-12-08, priority: high)"),
                         (date(2026, 12, 8), None))

    def test_impossible_date_in_text_is_free_text(self):
        self.assertEqual(te.parse_due("A (Owner: J, Due: 2026-13-45)"), (None, "2026-13-45"))

    def test_placeholder_dues_are_no_date_and_no_text(self):
        for txt in ("Not specified", "not mentioned", "NOT IDENTIFIED", "TBD", "tbd.", "N/A",
                    "n/a", "None", "Unknown", "  unknown  "):
            self.assertEqual(te.parse_due(f"A (Owner: J, Due: {txt})"), (None, None), txt)

    def test_placeholder_words_inside_real_text_are_kept(self):
        self.assertEqual(te.parse_due("A (Owner: J, Due: none before the board meeting)"),
                         (None, "none before the board meeting"))

    def test_no_due(self):
        self.assertEqual(te.parse_due("A (Owner: J)"), (None, None))

    def test_reading_does_not_rewrite(self):
        text = "A (Owner: J, Due: May 14, 2026)"
        te.parse_due(text)
        self.assertEqual(text, "A (Owner: J, Due: May 14, 2026)")


class OwnerRuleTests(unittest.TestCase):
    def test_jason_substring_counts_as_jason(self):
        self.assertEqual(te.normalize_owners(["Jason Glithero & Eduardo"]), ["Jason", "Eduardo"])
        self.assertEqual(te.normalize_owners(["Jason Glithero", "Jason"]), ["Jason"])
        self.assertEqual(te.normalize_owners(["jason"]), ["Jason"])

    def test_shared_owner_counts_for_each_named_person(self):
        self.assertEqual(te.normalize_owners(["Jason & Katie"]), ["Jason", "Katie"])
        self.assertEqual(te.normalize_owners(["Katie & Jason"]), ["Katie", "Jason"])
        self.assertEqual(te.normalize_owners(["Katie Pitz & Laura Williams & Jason"]),
                         ["Katie Pitz", "Laura Williams", "Jason"])
        self.assertEqual(te.normalize_owners(["Katie + Laura"]), ["Katie", "Laura"])
        self.assertEqual(te.normalize_owners(["Katie & Katie"]), ["Katie"])
        self.assertEqual(te.normalize_owners(["Katie &"]), ["Katie"])

    def test_and_splits_only_as_a_separate_word(self):
        for name in ("Andrea", "Sandy Anderson", "Rand", "Brandon", "Anderson & Sandy Rand"):
            self.assertEqual(te.owner_tokens(name), name.split(" & ") if "&" in name else [name], name)
        self.assertEqual(te.normalize_owners(["Andrea"]), ["Andrea"])
        self.assertEqual(te.normalize_owners(["Sandy Anderson"]), ["Sandy Anderson"])
        self.assertEqual(te.normalize_owners(["Rand"]), ["Rand"])
        self.assertEqual(te.normalize_owners(["Jason and Katie"]), ["Jason", "Katie"])
        self.assertEqual(te.normalize_owners(["Jason AND Katie"]), ["Jason", "Katie"])
        self.assertEqual(te.normalize_owners(["Sandy Anderson and Andrea & Rand"]),
                         ["Sandy Anderson", "Andrea", "Rand"])

    def test_shared_owner_from_a_real_line(self):
        import task_parser as tp
        owners = te.normalize_owners(tp.extract_owners("Draft plan (Owner: Jason & Katie, due: 2026-12-08)"))
        self.assertEqual(owners, ["Jason", "Katie"])

    def test_others_unchanged(self):
        self.assertEqual(te.normalize_owners(["Laura Williams", "Unassigned"]),
                         ["Laura Williams", "Unassigned"])


class SetOwnerTests(unittest.TestCase):
    def own(self, line, name="Laura"):
        return te.set_owner_line(line, name)

    def test_no_metadata_appends_owner_before_the_tid(self):
        self.assertEqual(self.own("- [ ] Test B <!-- tid:abc123 -->\n"),
                         "- [ ] Test B (Owner: Laura) <!-- tid:abc123 -->\n")
        self.assertEqual(self.own("- [ ] Test B"), "- [ ] Test B (Owner: Laura)")

    def test_due_only_paren_gets_owner_first_and_keeps_due(self):
        self.assertEqual(self.own("- [ ] A (due: 2026-12-08) <!-- tid:abc123 -->"),
                         "- [ ] A (Owner: Laura, due: 2026-12-08) <!-- tid:abc123 -->")
        self.assertEqual(self.own("- [ ] A (Due: May 14, 2026)"), "- [ ] A (Owner: Laura, Due: May 14, 2026)")

    def test_empty_or_placeholder_owner_is_replaced_and_due_kept(self):
        self.assertEqual(self.own("- [ ] A (Owner: , due: 2026-12-08)"), "- [ ] A (Owner: Laura, due: 2026-12-08)")
        self.assertEqual(self.own("- [ ] A (Owner: )"), "- [ ] A (Owner: Laura)")
        self.assertEqual(self.own("- [ ] A (Owner: Not specified, due: 2026-12-08)"), "- [ ] A (Owner: Laura, due: 2026-12-08)")
        self.assertEqual(self.own("- [ ] A (Owner: Speaker 2 drafts, Speaker 1 structures, Due: 5/3/2026)"),
                         "- [ ] A (Owner: Laura, Due: 5/3/2026)")

    def test_whole_owner_value_is_replaced(self):
        self.assertEqual(self.own("- [ ] A (Owner: Katie & Jason, due: 2026-12-08) <!-- tid:abc123 -->"),
                         "- [ ] A (Owner: Laura, due: 2026-12-08) <!-- tid:abc123 -->")
        self.assertEqual(self.own("- [ ] A (Owner: Jason)"), "- [ ] A (Owner: Laura)")

    def test_prefix_style_owner_gets_an_explicit_owner_that_wins(self):
        import task_parser as tp
        out = self.own("- [ ] **Katie:** call them <!-- tid:abc123 -->")
        self.assertEqual(out, "- [ ] **Katie:** call them (Owner: Laura) <!-- tid:abc123 -->")
        self.assertEqual(tp.extract_owners("**Katie:** call them (Owner: Laura)"), ["Laura"])

    def test_result_reads_back_with_the_same_due_and_owner(self):
        import task_parser as tp
        for line in ("- [ ] A", "- [ ] A (due: 2026-12-08)", "- [ ] A (Owner: , due: Monday 2026-12-08)",
                     "- [ ] A (Owner: Speaker 1, Due: not specified)"):
            new = self.own(line)
            body = te.split_line(new)[2].group("body")
            self.assertEqual(tp.extract_owners(body), ["Laura"], line)
            self.assertEqual(te.parse_due(body), te.parse_due(te.split_line(line)[2].group("body")), line)

    def test_eol_kept_and_other_lines_untouched(self):
        self.assertEqual(self.own("- [ ] A\r\n"), "- [ ] A (Owner: Laura)\r\n")
        body = "x\n- [ ] A <!-- tid:abc123 -->\n- [ ] B <!-- tid:def456 -->\n"
        new, text = te.edit_body(body, "abc123", None, "owner", owner="Laura")
        self.assertEqual(new, "x\n- [ ] A (Owner: Laura) <!-- tid:abc123 -->\n- [ ] B <!-- tid:def456 -->\n")
        self.assertEqual(text, "A (Owner: Laura)")

    def test_same_owner_again_changes_nothing(self):
        line = "- [ ] A (Owner: Laura, due: 2026-12-08) <!-- tid:abc123 -->"
        self.assertEqual(self.own(line), line)

    def test_not_a_task_line(self):
        with self.assertRaises(te.TaskLineError):
            self.own("just text")

    def test_name_rules(self):
        self.assertEqual(te.clean_owner_name("  Laura Williams "), "Laura Williams")
        for bad in ("", "  ", None, "x" * 61, "A, B", "A;B", "A (B)", "A<B", "a\nb", "a <!-- b", "Unassigned", "Speaker 2", "team", "not specified"):
            with self.assertRaises(ValueError, msg=repr(bad)):
                te.clean_owner_name(bad)
        self.assertEqual(te.clean_owner_name("x" * 60), "x" * 60)
        self.assertEqual(te.clean_owner_name("O'Brien-Smith"), "O'Brien-Smith")


class ReassignTests(unittest.TestCase):
    def rep(self, line, old, new, aliases=None):
        return te.replace_owner_line(line, old, new, aliases)

    def test_replace_one_name_in_a_shared_owner(self):
        line = "- [ ] A (Owner: Jason & Katie, due: 2026-12-08) <!-- tid:abc123 -->"
        self.assertEqual(self.rep(line, "Katie", "Katie Pitz"),
                         "- [ ] A (Owner: Jason & Katie Pitz, due: 2026-12-08) <!-- tid:abc123 -->")
        self.assertEqual(self.rep(line, "Jason", "Laura"),
                         "- [ ] A (Owner: Laura & Katie, due: 2026-12-08) <!-- tid:abc123 -->")

    def test_original_separators_are_kept(self):
        self.assertEqual(self.rep("- [ ] A (Owner: Jason and Katie)", "Katie", "Mary"), "- [ ] A (Owner: Jason and Mary)")
        self.assertEqual(self.rep("- [ ] A (Owner: Jason / Katie / Zed, due: 5/3/2026)", "Katie", "Mary"),
                         "- [ ] A (Owner: Jason / Mary / Zed, due: 5/3/2026)")

    def test_matching_is_case_insensitive_and_follows_the_jason_and_alias_rules(self):
        self.assertEqual(self.rep("- [ ] A (Owner: Jason Glithero & katie)", "Jason", "Laura"), "- [ ] A (Owner: Laura & katie)")
        self.assertEqual(self.rep("- [ ] A (Owner: Jason & KATIE)", "katie", "Mary"), "- [ ] A (Owner: Jason & Mary)")
        # the card shows the canonical name; the note has the old spelling
        self.assertEqual(self.rep("- [ ] A (Owner: Jason & katie)", "Katie Pitz", "Mary", {"katie": "Katie Pitz"}),
                         "- [ ] A (Owner: Jason & Mary)")

    def test_replacing_with_a_name_already_there_leaves_it_once(self):
        self.assertEqual(self.rep("- [ ] A (Owner: Jason & Katie)", "Katie", "Jason"), "- [ ] A (Owner: Jason)")
        self.assertEqual(self.rep("- [ ] A (Owner: Jason & Katie & Mary)", "Jason", "Mary"), "- [ ] A (Owner: Mary & Katie)")

    def test_replace_single_owner_and_same_name_is_a_no_op(self):
        self.assertEqual(self.rep("- [ ] A (Owner: Katie)", "Katie", "Mary"), "- [ ] A (Owner: Mary)")
        line = "- [ ] A (Owner: Jason & Katie)"
        self.assertEqual(self.rep(line, "Katie", "Katie"), line)

    def test_replace_other_text_untouched(self):
        line = "- [ ] Ask Katie to call Katie (Owner: Jason & Katie, due: 2026-12-08) <!-- tid:abc123 -->\r\n"
        self.assertEqual(self.rep(line, "Katie", "Mary"),
                         "- [ ] Ask Katie to call Katie (Owner: Jason & Mary, due: 2026-12-08) <!-- tid:abc123 -->\r\n")

    def test_replace_name_not_on_the_line_is_a_conflict(self):
        for line, old in (("- [ ] A (Owner: Jason & Katie)", "Zed"), ("- [ ] A (due: 2026-12-08)", "Katie"),
                          ("- [ ] A", "Katie"), ("- [ ] **Katie:** do it", "Katie")):
            with self.assertRaises(te.TaskLineError, msg=line):
                self.rep(line, old, "Mary")

    def test_add_a_person_to_a_shared_owner(self):
        line = "- [ ] A (Owner: Jason & Katie, due: 2026-12-08) <!-- tid:abc123 -->"
        self.assertEqual(te.add_owner_line(line, "Mary"),
                         "- [ ] A (Owner: Jason & Katie & Mary, due: 2026-12-08) <!-- tid:abc123 -->")
        self.assertEqual(te.add_owner_line("- [ ] A (Owner: Jason)", "Katie Pitz"), "- [ ] A (Owner: Jason & Katie Pitz)")

    def test_add_is_idempotent_and_never_duplicates(self):
        line = "- [ ] A (Owner: Jason & Katie)"
        self.assertEqual(te.add_owner_line(line, "katie"), line)
        self.assertEqual(te.add_owner_line(line, "Jason"), line)
        self.assertEqual(te.add_owner_line("- [ ] A (Owner: Jason Glithero)", "Jason"), "- [ ] A (Owner: Jason Glithero)")

    def test_add_needs_an_owner_field(self):
        for line in ("- [ ] A", "- [ ] A (due: 2026-12-08)", "- [ ] **Katie:** do it"):
            with self.assertRaises(te.TaskLineError, msg=line):
                te.add_owner_line(line, "Mary")

    def test_names_are_validated(self):
        with self.assertRaises(ValueError):
            self.rep("- [ ] A (Owner: Jason & Katie)", "Katie", "A, B")
        with self.assertRaises(ValueError):
            te.add_owner_line("- [ ] A (Owner: Jason)", "Unassigned")

    def test_edit_body_ops_and_reading_back(self):
        import task_parser as tp
        body = "x\n- [ ] A (Owner: Jason & Katie, due: 2026-12-08) <!-- tid:abc123 -->\n- [ ] B <!-- tid:def456 -->\n"
        new, text = te.edit_body(body, "abc123", None, "owner_replace", owner="Katie Pitz", old="Katie")
        self.assertEqual(tp.extract_owners(text), ["Jason & Katie Pitz"])
        self.assertEqual(te.normalize_owners(tp.extract_owners(text)), ["Jason", "Katie Pitz"])
        self.assertTrue(new.endswith("- [ ] B <!-- tid:def456 -->\n"))
        new2, text2 = te.edit_body(body, "abc123", None, "owner_add", owner="Mary")
        self.assertEqual(te.normalize_owners(tp.extract_owners(text2)), ["Jason", "Katie", "Mary"])
        self.assertEqual(te.parse_due(text2)[0].isoformat(), "2026-12-08")


class OwnerAliasTests(unittest.TestCase):
    A = {"katie": "Katie Pitz", "k pitz": "Katie Pitz"}

    def test_alias_applies_case_insensitively_per_name(self):
        self.assertEqual(te.apply_aliases(["Katie"], self.A), ["Katie Pitz"])
        self.assertEqual(te.apply_aliases(["KATIE", "Laura"], self.A), ["Katie Pitz", "Laura"])
        self.assertEqual(te.apply_aliases(["Jason", "katie"], self.A), ["Jason", "Katie Pitz"])

    def test_aliases_that_meet_collapse_to_one(self):
        self.assertEqual(te.apply_aliases(["Katie", "K Pitz", "Katie Pitz"], self.A), ["Katie Pitz"])

    def test_empty_and_bad_alias_maps_change_nothing(self):
        for a in (None, {}, [], "x", {"": "X"}, {"katie": ""}, {"katie": 5}):
            self.assertEqual(te.apply_aliases(["Katie"], a), ["Katie"], a)

    def test_alias_cannot_hide_a_task_as_unassigned_or_loop(self):
        self.assertEqual(te.apply_aliases(["Katie"], {"katie": "Unassigned"}), ["Katie"])
        self.assertEqual(te.apply_aliases(["a"], {"a": "b", "b": "c"}), ["b"])  # one pass, no chains


BODY = (
    "# Notes\r\n"
    "- [ ] First (Owner: Jason, due: 2026-12-07) <!-- tid:aaa111 -->\r\n"
    "- [ ] Second (Owner: Jason, Due: May 14, 2026) <!-- tid:bbb222 -->\r\n"
    "- [ ] Plain one\r\n"
    "text between\r\n"
    "- [ ] Plain one\r\n"
)


class LocateAndEditTests(unittest.TestCase):
    def test_tid_matches_line(self):
        self.assertEqual(te.locate_line(BODY, "bbb222"), 2)

    def test_tid_with_matching_text(self):
        self.assertEqual(te.locate_line(BODY, "aaa111", "First (Owner: Jason, due: 2026-12-07)"), 1)

    def test_tid_with_changed_text_is_a_conflict(self):
        with self.assertRaises(te.TaskLineError):
            te.locate_line(BODY, "aaa111", "First (Owner: Jason, due: 2026-12-09)")

    def test_missing_tid_is_a_conflict(self):
        with self.assertRaises(te.TaskLineError):
            te.locate_line(BODY, "zzz999")

    def test_untagged_prefers_index_then_unique(self):
        self.assertEqual(te.locate_line(BODY, "line-n-5", "Plain one"), 5)
        self.assertEqual(te.locate_line(BODY, "line-n-3", "Plain one"), 3)
        solo = "- [ ] Only\n"
        self.assertEqual(te.locate_line(solo, "line-n-9", "Only"), 0)

    def test_untagged_ambiguous_is_a_conflict(self):
        with self.assertRaises(te.TaskLineError):
            te.locate_line(BODY, "line-n-9", "Plain one")

    def test_untagged_needs_text(self):
        with self.assertRaises(te.TaskLineError):
            te.locate_line(BODY, "line-n-3")

    def test_edit_changes_one_line_only(self):
        new, text = te.edit_body(BODY, "bbb222", "Second (Owner: Jason, Due: May 14, 2026)", "due", "2026-12-20")
        old_lines, new_lines = BODY.splitlines(keepends=True), new.splitlines(keepends=True)
        diff = [i for i, (a, b) in enumerate(zip(old_lines, new_lines)) if a != b]
        self.assertEqual(diff, [2])
        self.assertEqual(len(old_lines), len(new_lines))
        self.assertEqual(new_lines[2], "- [ ] Second (Owner: Jason, due: 2026-12-20) <!-- tid:bbb222 -->\r\n")
        self.assertEqual(text, "Second (Owner: Jason, due: 2026-12-20)")

    def test_edit_done_and_clear(self):
        new, _ = te.edit_body(BODY, "aaa111", None, "done")
        self.assertIn("- [x] First", new)
        new, _ = te.edit_body(BODY, "aaa111", None, "clear")
        self.assertIn("- [ ] First (Owner: Jason) <!-- tid:aaa111 -->\r\n", new)


class BucketTests(unittest.TestCase):
    NY = ZoneInfo("America/New_York")
    TODAY = date(2026, 12, 7)

    def b(self, iso):
        return te.bucket_for(date.fromisoformat(iso) if iso else None, self.TODAY)

    def test_boundaries(self):
        self.assertEqual(self.b(None), "nodate")
        self.assertEqual(self.b("2026-12-06"), "overdue")
        self.assertEqual(self.b("2026-12-07"), "today")
        self.assertEqual(self.b("2026-12-08"), "tomorrow")
        self.assertEqual(self.b("2026-12-09"), "week")
        self.assertEqual(self.b("2026-12-13"), "week")
        self.assertEqual(self.b("2026-12-14"), "later")

    def test_new_york_midnight_decides_today(self):
        import joplin_dashboard as jd
        # 23:30 on Dec 6 in New York is already Dec 7 in UTC: still Dec 6 here.
        late = datetime(2026, 12, 6, 23, 30, tzinfo=self.NY)
        self.assertEqual(jd.local_today(late), date(2026, 12, 6))
        # 00:10 on Dec 7 in New York is still Dec 7 05:10 UTC.
        early = datetime(2026, 12, 7, 0, 10, tzinfo=self.NY)
        self.assertEqual(jd.local_today(early), date(2026, 12, 7))
        self.assertEqual(te.bucket_for(date(2026, 12, 6), jd.local_today(early)), "overdue")
        self.assertEqual(te.bucket_for(date(2026, 12, 7), jd.local_today(late)), "tomorrow")


if __name__ == "__main__":
    unittest.main()


class NormalizeDueParenTests(unittest.TestCase):
    def edit(self, line, op, **kw):
        body = line + "\n"
        new, _ = te.edit_body(body, "abc123", None, op, **kw)
        return new.rstrip("\n")

    def test_placeholder_paren_is_dropped_on_owner_write(self):
        line = "- [ ] Send deck (No due date specified.) (Owner: Unassigned) <!-- tid:abc123 -->"
        self.assertEqual(self.edit(line, "owner", owner="Jason"),
                         "- [ ] Send deck (Owner: Jason) <!-- tid:abc123 -->")

    def test_placeholder_paren_is_dropped_when_owner_is_added_to_a_line_without_parens(self):
        line = "- [ ] Send deck (No due date specified.) <!-- tid:abc123 -->"
        self.assertEqual(self.edit(line, "owner", owner="Jason"),
                         "- [ ] Send deck (Owner: Jason) <!-- tid:abc123 -->")

    def test_placeholder_dropped_on_due_write_too(self):
        line = "- [ ] Send deck (No due date specified.) (Owner: Jason) <!-- tid:abc123 -->"
        self.assertEqual(self.edit(line, "due", iso="2026-12-09"),
                         "- [ ] Send deck (Owner: Jason, due: 2026-12-09) <!-- tid:abc123 -->")

    def test_real_free_text_becomes_due_key(self):
        line = "- [ ] Send deck (Due before the meeting) (Owner: Unassigned) <!-- tid:abc123 -->"
        self.assertEqual(self.edit(line, "owner", owner="Jason"),
                         "- [ ] Send deck (Owner: Jason, due: before the meeting) <!-- tid:abc123 -->")

    def test_free_text_after_the_owner_paren_also_folds(self):
        line = "- [ ] Send deck (Owner: Jason) (Due next sprint) <!-- tid:abc123 -->"
        self.assertEqual(self.edit(line, "owner", owner="Laura"),
                         "- [ ] Send deck (Owner: Laura, due: next sprint) <!-- tid:abc123 -->")

    def test_ordinary_parenthetical_text_is_never_touched(self):
        line = "- [ ] Send deck (see the wiki) (Owner: Jason) <!-- tid:abc123 -->"
        self.assertEqual(self.edit(line, "owner", owner="Laura"),
                         "- [ ] Send deck (see the wiki) (Owner: Laura) <!-- tid:abc123 -->")

    def test_existing_due_key_keeps_free_text_paren(self):
        line = "- [ ] Send deck (Due soon) (Owner: Jason, due: 2026-12-09) <!-- tid:abc123 -->"
        self.assertEqual(self.edit(line, "owner", owner="Laura"),
                         "- [ ] Send deck (Due soon) (Owner: Laura, due: 2026-12-09) <!-- tid:abc123 -->")

    def test_done_does_not_rewrite_other_text(self):
        line = "- [ ] Send deck (No due date specified.) (Owner: Jason) <!-- tid:abc123 -->"
        self.assertEqual(self.edit(line, "done"),
                         "- [x] Send deck (No due date specified.) (Owner: Jason) <!-- tid:abc123 -->")


class RichTextBulletTests(unittest.TestCase):
    """Joplin's Rich Text editor may save "* [ ]" or "+ [ ]" and "[X]"; edits keep the bullet and mark."""

    def test_due_and_owner_keep_star_bullet(self):
        line = "* [ ] Do it (Owner: Jason, due: 2026-05-14) <!-- tid:abc123 -->\n"
        self.assertEqual(te.set_due_line(line, "2026-06-01"),
                         "* [ ] Do it (Owner: Jason, due: 2026-06-01) <!-- tid:abc123 -->\n")
        self.assertEqual(te.set_owner_line(line, "Bob"),
                         "* [ ] Do it (Owner: Bob, due: 2026-05-14) <!-- tid:abc123 -->\n")

    def test_done_keeps_plus_bullet(self):
        self.assertEqual(te.set_done_line("  + [ ] Ship <!-- tid:abc123 -->"), "  + [x] Ship <!-- tid:abc123 -->")

    def test_capital_x_is_a_task_line_and_kept(self):
        line = "- [X] Done thing (Owner: Jason, due: 2026-05-14)"
        self.assertEqual(te.set_due_line(line, "2026-06-01"), "- [X] Done thing (Owner: Jason, due: 2026-06-01)")

    def test_locate_finds_star_line_by_tid(self):
        body = "intro\n* [ ] A <!-- tid:aaaaaa -->\n* [ ] B <!-- tid:bbbbbb -->\n"
        self.assertEqual(te.locate_line(body, "bbbbbb", "B"), 2)
