#!/usr/bin/env python3
"""Tests for context_budget_report.py.

This check reads eight mutable paths in production (both CLAUDE.md files, MEMORY.md, the three
other user-scope rule homes, the ledger, and the history CSV) and writes one (the history CSV).
None of these tests may touch the real files -- every test below builds its own fixture text or
its own tmpdir and passes it in explicitly. A test that read the real ~/.claude/CLAUDE.md would
drift red as that file's Provisional-tag count and byte size change (a function grows a repo-data
read and its existing tests start reading live data silently).

Date-dependent logic (candidate age, the history delta) never calls date.today() inside a test
or inside the functions under test without an explicit `today` argument -- fixtures and the
assertions that check them share one pinned reference date, so nothing here can drift as the
calendar advances.
"""
import os
import tempfile
import unittest
from datetime import date

import context_budget_report as cbr


# ---------------------------------------------------------------------------
# split_top_level_bullets / count_marked_bullets
# ---------------------------------------------------------------------------

class TestSplitTopLevelBullets(unittest.TestCase):
    def test_splits_on_column_zero_dash_only(self):
        text = (
            "# Heading\n"
            "\n"
            "- First bullet, line one.\n"
            "  continuation, indented, not a new bullet.\n"
            "- Second bullet.\n"
        )
        bullets = cbr.split_top_level_bullets(text)
        self.assertEqual(len(bullets), 2)
        self.assertIn("continuation, indented", bullets[0])
        self.assertTrue(bullets[1].startswith("- Second bullet."))

    def test_indented_dash_is_not_a_new_bullet(self):
        text = "- Outer bullet.\n  - indented sub-item, not top-level.\n- Next outer bullet.\n"
        bullets = cbr.split_top_level_bullets(text)
        self.assertEqual(len(bullets), 2)
        self.assertIn("indented sub-item", bullets[0])

    def test_no_bullets_returns_empty_list(self):
        self.assertEqual(cbr.split_top_level_bullets("# Just a heading\n\nSome prose.\n"), [])

    def test_text_before_first_bullet_is_dropped(self):
        text = "# Heading\nIntro prose that is not a bullet.\n- Only bullet.\n"
        bullets = cbr.split_top_level_bullets(text)
        self.assertEqual(len(bullets), 1)
        self.assertNotIn("Intro prose", bullets[0])

    def test_bare_dash_without_space_is_not_a_bullet_start(self):
        # A markdown horizontal rule ("---") or a bare "-" line must not be mistaken for a new
        # top-level bullet -- only "- " (dash, then space) starts one.
        text = "- Real bullet, continues here.\n---\nstill part of the same bullet.\n"
        bullets = cbr.split_top_level_bullets(text)
        self.assertEqual(len(bullets), 1)
        self.assertIn("---", bullets[0])
        self.assertIn("still part of the same bullet", bullets[0])


class TestExtractSection(unittest.TestCase):
    def test_extracts_between_heading_and_next_boundary(self):
        text = (
            "# User scope\n"
            "- router bullet, must not be counted\n"
            "\n"
            "# Working rules\n"
            "\n"
            "- rule one\n"
            "- rule two\n"
        )
        section = cbr.extract_section(text, "# Working rules", "# ")
        self.assertNotIn("router bullet", section)
        self.assertIn("rule one", section)
        self.assertIn("rule two", section)

    def test_stops_at_next_matching_boundary_not_eof(self):
        text = "## Checklist\n- kept bullet\n## Origin log\n- excluded bullet\n"
        section = cbr.extract_section(text, "## Checklist", "## ")
        self.assertIn("kept bullet", section)
        self.assertNotIn("excluded bullet", section)

    def test_missing_heading_returns_empty_string(self):
        self.assertEqual(cbr.extract_section("# Something else\n- a bullet\n",
                                              "# Working rules", "# "), "")

    def test_heading_match_is_exact_not_substring(self):
        # A prose line that merely MENTIONS "# Working rules" (e.g. quoting it inside a bullet)
        # must not be mistaken for the real heading line.
        text = (
            "- a bullet that quotes \"# Working rules\" in its own text, decoy\n"
            "\n"
            "# Working rules\n"
            "- the real rule\n"
        )
        section = cbr.extract_section(text, "# Working rules", "# ")
        self.assertIn("the real rule", section)
        self.assertNotIn("decoy", section)


class TestCountMarkedBullets(unittest.TestCase):
    def test_counts_bullets_containing_marker(self):
        text = (
            "- Clean rule, no marker at all.\n"
            "- Tagged rule. (2026-08-01: a case. Provisional -- one case.)\n"
        )
        n_rules, n_marked = cbr.count_marked_bullets(text)
        self.assertEqual(n_rules, 2)
        self.assertEqual(n_marked, 1)

    def test_bullet_with_several_internal_markers_counts_once(self):
        text = (
            "- Multi-part rule.\n"
            "  **Sub-rule A.** (Provisional -- case A.)\n"
            "  **Sub-rule B.** (Provisional -- case B.)\n"
            "  **Sub-rule C.** (Provisional -- case C.)\n"
        )
        n_rules, n_marked = cbr.count_marked_bullets(text)
        self.assertEqual(n_rules, 1)
        self.assertEqual(n_marked, 1)

    def test_empty_text_counts_zero_of_zero(self):
        self.assertEqual(cbr.count_marked_bullets(""), (0, 0))


# ---------------------------------------------------------------------------
# split_h3_entries / count_candidates_awaiting
# ---------------------------------------------------------------------------

class TestSplitH3Entries(unittest.TestCase):
    def test_column_zero_h3_is_an_entry(self):
        text = "## Origin logs\n\n### Rule opening words\n\n- Home: somewhere\n"
        entries = cbr.split_h3_entries(text)
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0][0], "Rule opening words")
        self.assertIn("Home: somewhere", entries[0][1])

    def test_indented_schema_template_is_not_an_entry(self):
        # Mirrors the ledger's "## Schema" block: template lines are indented four spaces,
        # so they render as a markdown code block and must never be mistaken for a real entry.
        text = (
            "## Schema\n\n"
            "### Candidate\n\n"
            "    ### <one-line claim, imperative>\n"
            "    - First observed: <absolute date> - <project/task>\n"
        )
        entries = cbr.split_h3_entries(text)
        # Only the real (column-0) "### Candidate" heading is an entry; the indented template
        # line inside its body is not a second entry.
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0][0], "Candidate")

    def test_h2_boundary_closes_an_open_entry(self):
        text = "### Entry one\n- Home: x\n## Next section\nsome prose, not an entry body\n"
        entries = cbr.split_h3_entries(text)
        self.assertEqual(len(entries), 1)
        self.assertNotIn("Next section", entries[0][1])
        self.assertNotIn("some prose", entries[0][1])


class TestCountCandidatesAwaiting(unittest.TestCase):
    TODAY = date(2026, 8, 18)

    def test_populated_ledger_returns_nonzero_count_and_oldest_age(self):
        # The load-bearing case: a parser that silently returns
        # 0 on every input would pass the empty-ledger test below but must fail THIS one.
        text = (
            "## Candidates\n\n"
            "### First claim\n"
            "- First observed: 2026-08-01 - example-project\n"
            "- Case: something happened\n"
            "- Would live in: CLAUDE.md Working rules\n"
            "- Status: awaiting a second contrasting case\n\n"
            "### Second claim\n"
            "- First observed: 2026-08-10 - example-project\n"
            "- Case: something else happened\n"
            "- Would live in: prompt-lessons\n"
            "- Status: awaiting a second contrasting case\n"
        )
        count, oldest_age = cbr.count_candidates_awaiting(text, self.TODAY)
        self.assertEqual(count, 2)
        # Oldest is 2026-08-01; 17 days before 2026-08-18.
        self.assertEqual(oldest_age, 17)

    def test_empty_ledger_returns_zero_and_no_age(self):
        count, oldest_age = cbr.count_candidates_awaiting("", self.TODAY)
        self.assertEqual(count, 0)
        self.assertIsNone(oldest_age)

    def test_ledger_with_only_origin_logs_returns_zero(self):
        # A ledger holding two origin logs and no candidates. An
        # origin-log entry has "Home:"/"Promoted:" fields, never "First observed:", so it must
        # not be miscounted as a candidate.
        text = (
            "## Origin logs\n\n"
            "### A rule's opening words\n"
            "- Home: `~/.claude/CLAUDE.md` section Working rules\n"
            "- Promoted: pre-dates the ledger (externalised 2026-08-18)\n"
            "- Cases:\n"
            "  - a narrative\n"
            "- Boundary: not recorded\n"
        )
        count, oldest_age = cbr.count_candidates_awaiting(text, self.TODAY)
        self.assertEqual(count, 0)
        self.assertIsNone(oldest_age)

    def test_origin_log_with_a_bare_promoted_date_is_still_not_a_candidate(self):
        # A promotion's "Promoted:" field is usually a bare date, so this is not a contrived
        # edge case -- a detector keyed on
        # "any field with a date" rather than specifically "First observed:" would wrongly count
        # every future origin log as a candidate too.
        text = (
            "### A promoted rule's opening words\n"
            "- Home: somewhere\n"
            "- Promoted: 2026-09-01\n"
            "- Cases: a narrative\n"
        )
        count, oldest_age = cbr.count_candidates_awaiting(text, self.TODAY)
        self.assertEqual(count, 0)
        self.assertIsNone(oldest_age)

    def test_promoted_and_held_entries_are_not_counted_and_do_not_set_the_oldest_age(self):
        # An entry keeps its "First observed:" line after promotion or a deliberate
        # hold, so a detector that ignores Status counts it forever and lets it set the age.
        text = (
            "### Promoted, bold status\n"
            "- First observed: 2026-07-01 - example-project\n"
            "- Status: **PROMOTED 2026-08-26** to CLAUDE.md\n\n"
            "### Promoted, plain status\n"
            "- First observed: 2026-07-02 - example-project\n"
            "- Status: promoted\n\n"
            "### Held\n"
            "- First observed: 2026-07-03 - example-project\n"
            "- Status: HELD UN-PROMOTED DELIBERATELY\n\n"
            "### Waiting, long form\n"
            "- First observed: 2026-08-10 - example-project\n"
            "- Status: awaiting a second (opposite-direction) case\n\n"
            "### Waiting, no status line\n"
            "- First observed: 2026-08-12 - example-project\n"
        )
        count, oldest_age = cbr.count_candidates_awaiting(text, self.TODAY)
        self.assertEqual(count, 2)
        self.assertEqual(oldest_age, 8)  # 2026-08-10, not the promoted 2026-07-01

    def test_ledger_of_only_promoted_entries_reads_as_zero(self):
        text = "### Done\n- First observed: 2026-07-01 - p\n- Status: promoted\n"
        count, oldest_age = cbr.count_candidates_awaiting(text, self.TODAY)
        self.assertEqual((count, oldest_age), (0, None))

    def test_age_is_computed_against_the_injected_today_not_the_real_clock(self):
        text = "### Claim\n- First observed: 2026-01-01 - example-project\n- Status: awaiting\n"
        count, age_far = cbr.count_candidates_awaiting(text, date(2026, 1, 11))
        self.assertEqual((count, age_far), (1, 10))
        count, age_near = cbr.count_candidates_awaiting(text, date(2026, 1, 2))
        self.assertEqual((count, age_near), (1, 1))


# ---------------------------------------------------------------------------
# history CSV: read / previous_reading / upsert
# ---------------------------------------------------------------------------

class TestHistoryCsv(unittest.TestCase):
    def test_read_history_missing_file_returns_empty_list(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(cbr.read_history(os.path.join(tmp, "nope.csv")), [])

    def test_upsert_creates_file_on_first_write(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "log.csv")
            row = {"date": "2026-08-18", "global_claude_bytes": "100",
                   "project_claude_bytes": "200", "memory_index_bytes": "300",
                   "total_bytes": "600", "global_claude_lines": "10"}
            cbr.upsert_reading(path, row)
            rows = cbr.read_history(path)
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["date"], "2026-08-18")
            self.assertEqual(rows[0]["total_bytes"], "600")

    def test_same_day_rerun_replaces_not_duplicates(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "log.csv")
            row1 = {"date": "2026-08-18", "global_claude_bytes": "100",
                    "project_claude_bytes": "200", "memory_index_bytes": "300",
                    "total_bytes": "600", "global_claude_lines": "10"}
            row2 = dict(row1, total_bytes="700", global_claude_bytes="200")
            cbr.upsert_reading(path, row1)
            cbr.upsert_reading(path, row2)
            rows = cbr.read_history(path)
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["total_bytes"], "700")

    def test_new_day_appends(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "log.csv")
            row1 = {"date": "2026-08-17", "global_claude_bytes": "100",
                    "project_claude_bytes": "200", "memory_index_bytes": "300",
                    "total_bytes": "600", "global_claude_lines": "10"}
            row2 = dict(row1, date="2026-08-18", total_bytes="650")
            cbr.upsert_reading(path, row1)
            cbr.upsert_reading(path, row2)
            rows = cbr.read_history(path)
            self.assertEqual(len(rows), 2)
            self.assertEqual({r["date"] for r in rows}, {"2026-08-17", "2026-08-18"})


class TestPreviousReading(unittest.TestCase):
    ROWS = [
        {"date": "2026-08-10", "total_bytes": "500"},
        {"date": "2026-08-15", "total_bytes": "550"},
        {"date": "2026-08-16", "total_bytes": "560"},
    ]

    def test_returns_most_recent_row_before_today(self):
        prev = cbr.previous_reading(self.ROWS, "2026-08-18")
        self.assertEqual(prev["date"], "2026-08-16")

    def test_ignores_a_row_dated_today_itself(self):
        rows = self.ROWS + [{"date": "2026-08-18", "total_bytes": "999"}]
        prev = cbr.previous_reading(rows, "2026-08-18")
        self.assertEqual(prev["date"], "2026-08-16")

    def test_no_rows_returns_none(self):
        self.assertIsNone(cbr.previous_reading([], "2026-08-18"))

    def test_all_rows_on_or_after_today_returns_none(self):
        rows = [{"date": "2026-08-18", "total_bytes": "1"},
                {"date": "2026-08-19", "total_bytes": "2"}]
        self.assertIsNone(cbr.previous_reading(rows, "2026-08-18"))

    def test_out_of_order_rows_still_pick_the_latest(self):
        rows = [{"date": "2026-08-16", "total_bytes": "1"},
                {"date": "2026-08-05", "total_bytes": "2"},
                {"date": "2026-08-12", "total_bytes": "3"}]
        prev = cbr.previous_reading(rows, "2026-08-18")
        self.assertEqual(prev["date"], "2026-08-16")


# ---------------------------------------------------------------------------
# End-to-end: build_report / main, entirely on injected tmpdir fixtures
# ---------------------------------------------------------------------------

class TestBuildReportEndToEnd(unittest.TestCase):
    def _write(self, tmp, name, text):
        path = os.path.join(tmp, name)
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
        return path

    def test_full_report_over_injected_fixtures(self):
        with tempfile.TemporaryDirectory() as tmp:
            global_claude = self._write(tmp, "global.md", (
                "# User scope\n"
                "- a router bullet\n"
                "\n"
                "# Working rules\n"
                "- clean rule\n"
                "- tagged rule (Provisional -- one case.)\n"
            ))
            project_claude = self._write(tmp, "project.md", "# Example Project\nsome project text\n")
            memory_index = self._write(tmp, "MEMORY.md", "# Memory index\n- one line\n")
            writing_standing_docs = self._write(tmp, "wsd.md", "- one clean rule\n")
            writing_executor_briefs = self._write(tmp, "web.md", (
                "- rule one (Provisional -- case.)\n- rule two\n"
            ))
            ledger = self._write(tmp, "ledger.md", (
                "## Candidates\n\n### Only claim\n"
                "- First observed: 2026-08-08 - example-project\n"
                "- Status: awaiting a second contrasting case\n"
            ))
            history = os.path.join(tmp, "history.csv")
            existing_row = {"date": "2026-08-16",
                             "global_claude_bytes": "10",
                             "project_claude_bytes": "10",
                             "memory_index_bytes": "10",
                             "total_bytes": "30",
                             "global_claude_lines": "3"}
            cbr.upsert_reading(history, existing_row)

            paths = {
                "global_claude": global_claude,
                "project_claude": project_claude,
                "memory_index": memory_index,
                "writing_standing_docs": writing_standing_docs,
                "writing_executor_briefs": writing_executor_briefs,
                "ledger": ledger,
                "history": history,
            }
            report = cbr.build_report(paths, date(2026, 8, 18))

            # Candidates: one entry, 10 days old (2026-08-08 -> 2026-08-18).
            self.assertEqual(report["n_candidates"], 1)
            self.assertEqual(report["oldest_age_days"], 10)

            # Marker counts across the three homes: global (1/2 in Working rules, router bullet
            # excluded), writing-standing-docs (0/1), writing-executor-briefs (1/2). Total 2/5.
            self.assertEqual(report["total_rules"], 5)
            self.assertEqual(report["total_marked"], 2)
            counts_by_label = {label: (n, m) for label, n, m in report["home_counts"]}
            self.assertEqual(set(counts_by_label), {"~/.claude/CLAUDE.md § Working rules",
                                                    "writing-standing-docs.md",
                                                    "writing-executor-briefs.md"})
            self.assertEqual(counts_by_label["~/.claude/CLAUDE.md § Working rules"], (2, 1))

            # Bytes: computed from the actual fixture file contents, not hardcoded.
            with open(global_claude, encoding="utf-8") as f:
                expected_global_bytes = len(f.read().encode("utf-8"))
            self.assertEqual(report["global_bytes"], expected_global_bytes)
            self.assertEqual(
                report["total_bytes"],
                report["global_bytes"] + report["project_bytes"] + report["memory_bytes"])

            # Delta against the pre-seeded 2026-08-16 row.
            self.assertIsNotNone(report["previous_reading"])
            self.assertEqual(report["previous_reading"]["date"], "2026-08-16")

            text_report = cbr.format_report(report)
            self.assertIn("2026-08-16", text_report)
            self.assertIn("1 candidate(s), oldest 10 day(s) old", text_report)
            # Delta must be CURRENT minus PREVIOUS (growth is positive), not the other way
            # round -- the previous reading's total_bytes was seeded at 30, well below any
            # real file's size, so the sign is unambiguous.
            expected_delta = report["total_bytes"] - 30
            self.assertGreater(expected_delta, 0)
            self.assertIn(f"+{expected_delta:,} since 2026-08-16", text_report)

    def test_missing_ledger_and_history_are_treated_as_empty_not_errors(self):
        with tempfile.TemporaryDirectory() as tmp:
            global_claude = self._write(tmp, "global.md", "# Working rules\n- a rule\n")
            paths = {
                "global_claude": global_claude,
                "project_claude": os.path.join(tmp, "does-not-exist-project.md"),
                "memory_index": os.path.join(tmp, "does-not-exist-memory.md"),
                "writing_standing_docs": os.path.join(tmp, "does-not-exist-wsd.md"),
                "writing_executor_briefs": os.path.join(tmp, "does-not-exist-web.md"),
                "ledger": os.path.join(tmp, "does-not-exist-ledger.md"),
                "history": os.path.join(tmp, "does-not-exist-history.csv"),
            }
            report = cbr.build_report(paths, date(2026, 8, 18))
            self.assertEqual(report["n_candidates"], 0)
            self.assertIsNone(report["oldest_age_days"])
            self.assertIsNone(report["previous_reading"])
            self.assertEqual(report["project_bytes"], 0)
            # Must not raise -- absence of the ledger/history is normal, not a fault.
            cbr.format_report(report)

    def test_main_writes_history_and_exits_zero_even_when_marked_rules_exist(self):
        # Exercises main()'s own argv wiring and confirms the report-never-gates contract: a
        # nonzero Provisional count must not turn into a nonzero exit code.
        with tempfile.TemporaryDirectory() as tmp:
            global_claude = self._write(tmp, "global.md", (
                "# Working rules\n- tagged rule (Provisional -- one case.)\n"))
            project_claude = self._write(tmp, "project.md", "text\n")
            memory_index = self._write(tmp, "mem.md", "text\n")
            # A /finalise kept from an older bundle still passes --prompt-lessons; it must be
            # accepted and ignored, not make the report fail.
            prompt_lessons = self._write(tmp, "pl.md", "## Checklist\n- rule\n")
            wsd = self._write(tmp, "wsd.md", "- rule\n")
            web = self._write(tmp, "web.md", "- rule\n")
            ledger = self._write(tmp, "ledger.md", "")
            history = os.path.join(tmp, "history.csv")

            argv = [
                "context_budget_report.py",
                "--global-claude", global_claude,
                "--project-claude", project_claude,
                "--memory-index", memory_index,
                "--prompt-lessons", prompt_lessons,
                "--writing-standing-docs", wsd,
                "--writing-executor-briefs", web,
                "--ledger", ledger,
                "--history", history,
                "--today", "2026-08-18",
            ]
            old_argv = cbr.sys.argv
            cbr.sys.argv = argv
            try:
                with self.assertRaises(SystemExit) as ctx:
                    cbr.main()
                self.assertEqual(ctx.exception.code, 0)
            finally:
                cbr.sys.argv = old_argv

            rows = cbr.read_history(history)
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["date"], "2026-08-18")


# ---------------------------------------------------------------------------
# Bookkeeping in always-loaded files: scan_bookkeeping, and its place in build_report/format
# ---------------------------------------------------------------------------

class TestScanBookkeeping(unittest.TestCase):
    def test_dated_note_on_one_line_is_listed_with_its_line_number(self):
        text = (
            "# Rules\n"
            "- A clean rule.\n"
            "- Keep the cache warm (2026-08-10, task 4: two deaths on one task.)\n"
        )
        found = cbr.scan_bookkeeping(text)
        self.assertEqual(len(found), 1)
        line, kind, matched = found[0]
        self.assertEqual((line, kind), (3, "dated note"))
        self.assertEqual(matched, "(2026-08-10, task 4: two deaths on one task.)")

    def test_dated_note_wrapped_across_lines_is_listed_at_the_opening_bracket(self):
        text = (
            "- A rule that runs long, and then the note opens here (the case\n"
            "  was seen on\n"
            "  2026-08-10, task 4: it wrapped\n"
            "  twice.) and the rule goes on.\n"
        )
        found = cbr.scan_bookkeeping(text)
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0][0], 1)
        self.assertEqual(found[0][1], "dated note")
        self.assertIn("2026-08-10, task 4: it wrapped twice.)", found[0][2])

    def test_a_note_with_a_bracket_inside_it_is_one_finding(self):
        text = "- A rule (2026-08-10, see the bullet (above) for why.) goes on.\n"
        found = cbr.scan_bookkeeping(text)
        self.assertEqual([f[1] for f in found], ["dated note"])
        self.assertEqual(found[0][2], "(2026-08-10, see the bullet (above) for why.)")

    def test_a_long_note_is_truncated(self):
        text = "- Rule (2026-08-10, " + "word " * 60 + ")\n"
        matched = cbr.scan_bookkeeping(text)[0][2]
        self.assertLessEqual(len(matched), cbr.SNIPPET_CHARS)
        self.assertTrue(matched.endswith("..."))

    def test_a_bracket_without_a_date_is_not_listed(self):
        text = "- A rule (for example, when the file is long) and a second (see below).\n"
        self.assertEqual(cbr.scan_bookkeeping(text), [])

    def test_a_bare_date_outside_brackets_is_not_listed(self):
        text = (
            "- Relocated 2026-08-17 from the old home; the rule is unchanged.\n"
            "- Another rule (no date here) that ends. Then on 2026-09-01 a sentence.\n"
        )
        self.assertEqual(cbr.scan_bookkeeping(text), [])

    def test_a_date_in_a_later_bracket_does_not_borrow_an_earlier_one(self):
        # The note is the span that holds the date, so the line reported is that span's own
        # opening bracket, not the first bracket in the bullet.
        text = (
            "- A rule (an undated aside) that goes on for a while\n"
            "  and then (2026-08-10: the note) ends.\n"
        )
        found = cbr.scan_bookkeeping(text)
        self.assertEqual([(f[0], f[2]) for f in found], [(2, "(2026-08-10: the note)")])

    def test_permission_bullet_skips_its_dated_note_but_not_its_tag(self):
        text = (
            "- **Routine commits and pushes are pre-authorized: push after each commit.**\n"
            "  Stage explicit paths. (the user,\n"
            "  2026-10-10.) Also (Provisional -- one case.)\n"
        )
        found = cbr.scan_bookkeeping(text)
        self.assertEqual([(f[0], f[1]) for f in found], [(3, "provisional")])

    def test_permission_wording_on_another_line_of_the_bullet_still_excuses_the_note(self):
        text = (
            "- Routine pushes are pre-authorized, and the user said so\n"
            "  at the time (the user, 2026-10-10.) Nothing else to add.\n"
        )
        self.assertEqual(cbr.scan_bookkeeping(text), [])

    def test_british_spelling_also_excuses_the_dated_note(self):
        text = "- The user authorised this (the user, 2026-10-10.)\n"
        self.assertEqual(cbr.scan_bookkeeping(text), [])

    def test_permission_wording_in_one_bullet_does_not_excuse_the_next(self):
        text = (
            "- Pushes are pre-authorized (the user, 2026-10-10.)\n"
            "- An unrelated rule (2026-08-10, task 4: a note.)\n"
        )
        found = cbr.scan_bookkeeping(text)
        self.assertEqual([(f[0], f[1]) for f in found], [(2, "dated note")])

    def test_permission_wording_in_a_paragraph_before_does_not_excuse_a_bullet(self):
        text = (
            "Pushes need no authorization here.\n"
            "\n"
            "- An unrelated rule (2026-08-10, task 4: a note.)\n"
        )
        found = cbr.scan_bookkeeping(text)
        self.assertEqual([(f[0], f[1]) for f in found], [(3, "dated note")])

    def test_provisional_is_listed_and_is_case_sensitive(self):
        text = (
            "- A rule (Provisional -- one case.)\n"
            "- A rule about provisional licences.\n"
        )
        found = cbr.scan_bookkeeping(text)
        self.assertEqual([(f[0], f[1]) for f in found], [(1, "provisional")])
        self.assertTrue(found[0][2].startswith("Provisional -- one case."))

    def test_cold_tested_is_listed_in_any_case(self):
        text = (
            "- A rule. Cold-tested 2026-08-19 on a fresh agent.\n"
            "- Another rule, cold-tested twice.\n"
            "- A third, COLD-TESTED.\n"
            "- A fourth, cold tested without a hyphen.\n"
        )
        found = cbr.scan_bookkeeping(text)
        self.assertEqual([(f[0], f[1]) for f in found],
                         [(1, "cold-tested"), (2, "cold-tested"), (3, "cold-tested")])
        self.assertEqual(found[0][2], "Cold-tested 2026-08-19 on a fresh agent.")

    def test_clean_text_has_no_findings(self):
        text = "# Rules\n\n- A clean rule.\n  Continued (with a bracket).\n"
        self.assertEqual(cbr.scan_bookkeeping(text), [])


class TestBookkeepingReport(unittest.TestCase):
    def _paths(self, tmp, global_text="", project_text="", memory_text=""):
        paths = {}
        for key, name, text in [("global_claude", "global.md", global_text),
                                ("project_claude", "project.md", project_text),
                                ("memory_index", "MEMORY.md", memory_text)]:
            paths[key] = os.path.join(tmp, name)
            with open(paths[key], "w", encoding="utf-8") as f:
                f.write(text)
        for key in ("writing_standing_docs", "writing_executor_briefs", "ledger", "history"):
            paths[key] = os.path.join(tmp, "absent-" + key)
        return paths

    def _report(self, **texts):
        with tempfile.TemporaryDirectory() as tmp:
            return cbr.build_report(self._paths(tmp, **texts), date(2026, 8, 18))

    @staticmethod
    def _lines(n):
        return "".join(f"line {i}\n" for i in range(1, n + 1))

    def test_clean_files_print_none_and_return_an_empty_list(self):
        report = self._report(global_text="- A clean rule.\n", project_text="# P\ntext\n",
                              memory_text="- [a](a.md) -- a hook\n")
        self.assertEqual(report["bookkeeping"], [])
        text = cbr.format_report(report)
        self.assertTrue(text.endswith("Bookkeeping in always-loaded files:\n  none"))

    def test_the_section_follows_the_always_loaded_surfaces(self):
        text = cbr.format_report(self._report())
        self.assertLess(text.index("Always-loaded surfaces:"),
                        text.index("Bookkeeping in always-loaded files:"))

    def test_findings_name_the_file_the_line_and_the_text(self):
        report = self._report(
            global_text="- One.\n- Two (2026-08-10, a note.)\n",
            project_text="- Rule. Cold-tested 2026-08-19.\n",
            memory_text="# Index\n\n- Entry (Provisional -- one case.)\n")
        found = [(f["file"], f["line"], f["kind"]) for f in report["bookkeeping"]]
        self.assertEqual(found, [("~/.claude/CLAUDE.md", 2, "dated note"),
                                 ("project CLAUDE.md", 1, "cold-tested"),
                                 ("MEMORY.md", 3, "provisional")])
        text = cbr.format_report(report)
        self.assertIn("  ~/.claude/CLAUDE.md:2  dated note: (2026-08-10, a note.)", text)
        self.assertIn("  project CLAUDE.md:1  cold-tested: Cold-tested 2026-08-19.", text)
        self.assertIn("  MEMORY.md:3  provisional: Provisional -- one case.)", text)
        self.assertNotIn("  none", text)

    def test_a_201_line_claude_md_is_listed_with_its_count_and_reason(self):
        report = self._report(global_text=self._lines(201), project_text=self._lines(201))
        lengths = [f for f in report["bookkeeping"] if f["kind"] == "length"]
        self.assertEqual([f["file"] for f in lengths],
                         ["~/.claude/CLAUDE.md", "project CLAUDE.md"])
        self.assertIn("201 lines", lengths[0]["text"])
        text = cbr.format_report(report)
        self.assertIn("~/.claude/CLAUDE.md  201 lines, over the 200", text)
        self.assertIn("reduce adherence", text)

    def test_a_200_line_claude_md_is_not_listed(self):
        report = self._report(global_text=self._lines(200), project_text=self._lines(200))
        self.assertEqual(report["bookkeeping"], [])

    def test_a_201_line_memory_index_is_not_listed(self):
        report = self._report(memory_text=self._lines(201))
        self.assertEqual(report["bookkeeping"], [])

    def test_findings_never_change_the_exit_code(self):
        with tempfile.TemporaryDirectory() as tmp:
            paths = self._paths(tmp, global_text="- Rule (2026-08-10, a note.)\n"
                                                 "- Rule (Provisional.)\n" + self._lines(250))
            argv = ["context_budget_report.py",
                    "--global-claude", paths["global_claude"],
                    "--project-claude", paths["project_claude"],
                    "--memory-index", paths["memory_index"],
                    "--history", paths["history"], "--today", "2026-08-18", "--no-write"]
            old_argv = cbr.sys.argv
            cbr.sys.argv = argv
            try:
                with self.assertRaises(SystemExit) as ctx:
                    cbr.main()
                self.assertEqual(ctx.exception.code, 0)
            finally:
                cbr.sys.argv = old_argv


if __name__ == "__main__":
    unittest.main()

