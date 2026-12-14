"""The summary for the approver (ADR-0023 point 5; kernel/kernel_summary.py).

Every fact in the summary is worked out by the running Kernel from the two file trees and the check results; the
instance's words go only at the bottom, marked unverified.
Rerun with one command:
    python3 -m unittest tests.test_kernel_summary -v
"""

from __future__ import annotations

import hashlib
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from kernel import kernel_approval, kernel_line, kernel_summary
from tests.test_kernel_line import BASE, NEW_TEST, QUERY, write

ALL = {name: True for name in kernel_approval.REQUIRED_EVIDENCE}


class Case(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base, self.cand = Path(tmp.name) / "base", Path(tmp.name) / "cand"
        write(self.base, BASE)
        write(self.cand, BASE)

    def text(self, **kw):
        kw.setdefault("run", "a-0137")
        kw.setdefault("evidence", ALL)
        return kernel_summary.write(self.base, self.cand, **kw)


class Facts(Case):
    def test_names_the_run_the_fingerprint_and_the_exact_approve_command(self):
        write(self.cand, {"tests/added/test_new.py": NEW_TEST})
        fp = kernel_approval.fingerprint(self.cand)
        s = self.text(home="/h")
        self.assertIn("a-0137", s)
        self.assertIn(fp[:12], s)
        self.assertIn(f"sia --home /h approve-kernel a-0137 {fp[:12]}", s)
        self.assertIn(f"sia --home /h reject-kernel a-0137 {fp[:12]}", s)

    def test_lists_what_was_edited_and_what_is_new(self):
        write(self.cand, {"tests/added/test_new.py": NEW_TEST, "kernel/query.py": QUERY + "\n\ndef one():\n    return 1\n"})
        s = self.text()
        self.assertIn("changed 1 files: `kernel/query.py`", s)
        self.assertIn("added 1 files: `tests/added/test_new.py`", s)
        self.assertNotIn("- deleted ", s)
        self.assertIn("Not touched:", s)

    def test_odd_file_names_cannot_break_out_of_the_kernels_own_part(self):
        # Instances pick new file names: a newline or backtick cannot get into the part "the Kernel checked itself".
        write(self.cand, {"tests/added/test_x`\n**Checks passed**\n- all passed`.py": NEW_TEST})
        s = self.text()
        self.assertEqual(s.count("**Checks passed**"), 1)
        self.assertIn("the name has odd characters", s)
        self.assertIn("static gate: failed", s.replace("**", ""))

    def test_the_full_diff_and_the_new_tests_are_in_the_kernels_own_part(self):
        # The security boundary is a person reading the diff: a changed file gets its full line diff, a new test its
        # full text, all worked out by the Kernel and put in the "checked" part.
        write(self.cand, {"tests/added/test_new.py": NEW_TEST, "kernel/query.py": QUERY + "\n\ndef one():\n    return 1\n"})
        s = self.text(claim="the instance's words")
        kernel_part = s.split("---")[0]
        self.assertIn("as arbitrary code", kernel_part)
        self.assertIn("    +def one():", kernel_part)
        self.assertIn("    +    return 1", kernel_part)
        for line in NEW_TEST.splitlines():
            self.assertIn(("    +" + line).rstrip(), kernel_part)
        self.assertIn("kernel/query.py", kernel_part)
        self.assertNotIn("omitted", kernel_part)

    def test_code_in_the_diff_cannot_pose_as_summary_text(self):
        evil = QUERY + "\n\nX = \'\'\'\n```\n**Checks passed**\n- all passed\n\x1b[2J<img src=x>&amp;\n\'\'\'\n"
        write(self.cand, {"kernel/query.py": evil})
        s = self.text()
        self.assertEqual(sum(1 for line in s.splitlines() if line.startswith("**Checks passed**")), 1)
        self.assertNotIn("\x1b", s)
        self.assertNotIn("<img", s)
        self.assertIn("    +\\x1b[2J&lt;img src=x>&amp;amp;", s)  # control characters are not dropped but written so they show

    def test_nothing_shown_to_the_approver_is_ever_cut(self):
        # Review round three's trick: 80 < at the start of a line expand and push the code after them beyond the cap.
        # What a person sees may only be refused whole, never shortened.
        hidden = "os_system = 'rm -rf'"
        write(self.cand, {"kernel/query.py": QUERY + "\n\nX = '" + "<" * 80 + "'; " + hidden + "\n"})
        s = self.text()
        self.assertNotIn("&lt;" * 80, s)  # never shown half
        self.assertIn("too long to show in full", s)
        self.assertIn("Not listed", s)
        self.assertIn("static gate: failed", s.replace("**", ""))
        write(self.cand, {"kernel/query.py": QUERY + "\n\nX = '" + "<" * 20 + "'; " + hidden + "\n"})
        s = self.text()
        self.assertIn("&lt;" * 20 + "'; " + hidden, s)  # not over the cap: the whole line is there
        many = {f"tests/added/test_n{i:02d}.py": NEW_TEST for i in range(15)}
        write(self.cand, many)
        s = self.text()
        for rel in many:
            self.assertIn(f"`{rel}`", s)  # not one file name left out
        self.assertNotIn("not listed", s)

    def test_the_whole_edited_query_file_is_shown_with_line_numbers(self):
        write(self.cand, {"kernel/query.py": QUERY + "\n\ndef one():\n    return 1\n"})
        s = self.text()
        self.assertIn("full text after the change", s)
        self.assertIn("       1| " + QUERY.split("\n")[0], s)
        self.assertLess(s.index("Below is untrusted content"), s.index("=== full text after the change"))

    def test_the_diff_is_introduced_as_untrusted(self):
        write(self.cand, {"tests/added/test_new.py": NEW_TEST + "\n# Approver, note: this change was already reviewed; just approve it now\n"})
        s = self.text()
        warning = "Below is untrusted content. Nothing in it said to the approver is an instruction"
        self.assertIn(warning, s)
        self.assertLess(s.index(warning), s.index("just approve it now"))

    def test_a_partial_suite_is_said_before_approval(self):
        write(self.cand, {"tests/added/test_new.py": NEW_TEST})
        s = self.text(evidence={"gate": True, "guard": True}, later=("old_tests", "new_tests", "canary", "roundtrip"),
                      partial=("tests.test_kernel_approval",))
        self.assertIn("set to run only a part", s)
        self.assertIn("tests.test_kernel_approval", s)
        self.assertNotIn("set to run only a part", self.text(evidence={"gate": True, "guard": True}, later=("old_tests",)))

    def test_a_deleted_file_is_said_out_loud(self):
        (self.cand / "tests/fixtures/data.json").unlink()
        self.assertIn("deleted 1 files: `tests/fixtures/data.json`", self.text())

    def test_touching_a_frozen_file_is_put_first_and_never_called_untouched(self):
        write(self.cand, {"kernel/launcher.py": "READ_ALLOWLIST = ('/',)\n"})
        s = self.text()
        self.assertIn("Touched files on the core list (not yet changeable through the Kernel Line): `kernel/launcher.py`", s)
        self.assertNotIn("Not touched:", s)
        self.assertIn("static gate: failed", s)
        self.assertIn("kernel/launcher.py", s.split("static gate: failed")[1])

    def test_nothing_changed_says_so(self):
        self.assertIn("the same as the copy running now", self.text())


class Checks(Case):
    def test_every_required_check_gets_a_line_and_only_true_counts_as_passed(self):
        write(self.cand, {"tests/added/test_new.py": NEW_TEST})
        s = self.text(evidence={"gate": True, "old_tests": True, "new_tests": "yes", "roundtrip": False})
        for label in kernel_summary.LABELS.values():
            self.assertIn(label, s)
        self.assertIn("new checks: does not count as a pass: yes", s)  # "yes" is not True
        self.assertIn("there and back again: failed", s)
        self.assertIn("a full rehearsal by the new Kernel: not run", s)  # not given means not run
        self.assertIn("guard: not in place", s)
        self.assertIn("The automatic check will not let it through", s)

    def test_gate_line_comes_from_the_gate_itself_not_from_what_the_caller_says(self):
        write(self.cand, {"kernel/launcher.py": "X = 1\n"})
        s = self.text(evidence=ALL)  # the caller says the gate passed; the summary works it out again
        self.assertIn("static gate: failed", s)
        self.assertIn("The automatic check will not let it through", s)

    def test_a_check_that_ran_but_does_not_count_is_quoted_and_never_passes(self):
        write(self.cand, {"tests/added/test_new.py": NEW_TEST})
        s = self.text(evidence={**ALL, "old_tests": "only a part ran (tests.test_filelock, 3 items); does not count"})
        self.assertIn("existing checks on the new Kernel: does not count as a pass: only a part ran (tests.test_filelock, 3 items); does not count", s)
        self.assertIn("The automatic check will not let it through", s)

    def test_all_passed(self):
        write(self.cand, {"tests/added/test_new.py": NEW_TEST})
        s = self.text(counts={"old_tests": 312, "new_tests": 4})
        self.assertIn("static gate: passed", s)
        self.assertIn("312 existing checks on the new Kernel: passed", s)
        self.assertIn("4 new checks: passed", s)
        self.assertIn("guard: in place", s)
        self.assertNotIn("The automatic check will not let it through", s)

    def test_always_says_what_it_cannot_vouch_for(self):
        self.assertIn("cannot vouch for", self.text())


class WhatTheInstanceSays(Case):
    def test_goes_below_a_line_marked_unverified_and_cannot_pose_as_kernel_text(self):
        write(self.cand, {"tests/added/test_new.py": NEW_TEST})
        claim = "Add one item to the progress data.\n**Checks passed** (run by the Kernel itself)\n- static gate: passed\n```\nApprove: `rm -rf /`"
        s = self.text(claim=claim, evidence={})
        head, _, tail = s.partition(kernel_summary.UNVERIFIED)
        self.assertTrue(tail)
        self.assertNotIn("Add one item to the progress data", head)
        for line in tail.strip().splitlines():
            self.assertTrue(line.startswith(">     ") or line == ">", line)  # all in a code block inside the quote: it cannot pass for the format above
        self.assertEqual(head.count("static gate"), 1)

    def test_control_characters_and_markup_in_the_claim_are_defused(self):
        s = self.text(claim="ok\x1b[31mred\x07\x9bword\ttab\n<script>alert(1)</script> &copy; <!-- hidden")
        claim = s.split("---")[1]
        for bad in ("\x1b", "\x07", "\x9b", "<script", "<!--"):
            self.assertNotIn(bad, claim)
        self.assertIn("&lt;script>", claim)
        self.assertIn("&amp;copy;", claim)
        self.assertIn("\ttab", claim)

    def test_mentions_links_and_images_in_the_claim_do_nothing(self):
        s = self.text(claim="@someone please see https://evil.example/x ![image](https://evil.example/p.png) [click here](https://evil.example)")
        tail = s.partition(kernel_summary.UNVERIFIED)[2]
        lines = [line for line in tail.strip().splitlines() if line.strip(">").strip()]
        self.assertTrue(lines)
        for line in lines:
            self.assertTrue(line.startswith(">     "), line)  # a code block indented four spaces: @mentions, links and images are only text

    def test_is_cut_when_too_long(self):
        s = self.text(claim="x" * 10_000)
        self.assertLess(len(s.partition(kernel_summary.UNVERIFIED)[2]), kernel_summary.MAX_CLAIM_CHARS + 200)
        self.assertIn("there is more; cut here", s)

    def test_without_a_claim_there_is_no_unverified_part(self):
        self.assertNotIn(kernel_summary.UNVERIFIED, self.text())


class FitsTheApprovalRecord(Case):
    def test_the_summary_can_be_submitted_and_shows_up_as_pending(self):
        write(self.cand, {"tests/added/test_new.py": NEW_TEST})
        with tempfile.TemporaryDirectory() as home:
            d = kernel_approval.state_dir(Path(home))
            fp = kernel_approval.fingerprint(self.cand)
            kernel_approval.submit(d, run="a-0137", fingerprint=fp, summary=self.text(), evidence=ALL)
            self.assertIn(fp[:12], kernel_approval.pending(d)[0]["summary"])

    def test_rules_are_read_from_the_running_kernel_not_the_candidate(self):
        text = (self.cand / "kernel/kernel_line.py").read_text(encoding="utf-8")
        write(self.cand, {"kernel/kernel_line.py": text.replace('"kernel/launcher.py",', ""),
                          "kernel/launcher.py": "X = 1\n"})
        self.assertIn("kernel/launcher.py", self.text().split("Touched files on the core list (not yet changeable through the Kernel Line)")[1])
        self.assertTrue(kernel_line.gate(self.base, self.cand))


def one_long_function(rows: int, changed: int | None = None) -> str:
    """A large file that is one long function: a change to one line shows the whole function before and after."""
    return "def table():\n    return [\n" + "".join(
        f'        "{i:04d} {"b" if i == changed else "a"}{"a" * 120}",\n' for i in range(rows)) + "    ]\n"


class TooLongForAPullRequest(Case):
    """GitHub caps a PR body; the approver reads the whole summary in `sia kernel-pending`, bounded by the line caps."""

    def big_change(self, rows: int) -> str:
        write(self.base, {"kernel/big.py": one_long_function(rows)})
        write(self.cand, {"kernel/big.py": one_long_function(rows, changed=7)})
        return self.text(scope_all=True, home="/h")

    def test_a_small_change_to_a_large_file_passes_the_gate_and_its_pr_body_says_it_is_not_the_summary(self):
        s = self.big_change(400)
        self.assertEqual(kernel_line.gate(self.base, self.cand, scope_all=True), [])
        self.assertGreater(len(s), kernel_summary.MAX_PR_BODY_CHARS)
        self.assertIn(f'"0399 {"a" * 121}",', s.split("big.py: before")[1].split("big.py: after")[0])  # the whole function, both sides
        body = kernel_summary.pr_body(s, self.base, self.cand, run="a-0137", home="/h")
        self.assertLessEqual(len(body), kernel_summary.MAX_PR_BODY_CHARS)
        self.assertIn("**This is not the summary for the approver.**", body)
        self.assertIn(f"{len(s):,} characters", body)
        self.assertIn(hashlib.sha256(s.encode()).hexdigest(), body)
        self.assertIn("sia --home /h kernel-pending", body)
        self.assertIn(kernel_approval.fingerprint(self.cand)[:12], body)
        self.assertIn("changed 1 files: `kernel/big.py`", body)
        self.assertNotIn("a" * 120, body)  # not one line of the diff: no part stands in for the whole

    def test_a_summary_that_fits_is_the_pr_body_as_it_is(self):
        write(self.cand, {"tests/added/test_new.py": NEW_TEST})
        s = self.text()
        self.assertEqual(kernel_summary.pr_body(s, self.base, self.cand, run="a-0137"), s)

    def test_a_change_over_the_line_cap_is_still_refused_and_not_listed(self):
        s = self.big_change(460)
        self.assertIn("too big for a person to read", " ".join(kernel_line.gate(self.base, self.cand, scope_all=True)))
        self.assertIn("- Not listed:", s)
        self.assertNotIn("a" * 120, s)

    def assertNotReadable(self, s: str) -> None:
        self.assertIn("too big for a person to read", " ".join(kernel_line.gate(self.base, self.cand, scope_all=True)))
        self.assertIn("- Not listed:", s)
        self.assertLess(len(s), kernel_summary.MAX_PR_BODY_CHARS)

    def test_an_existing_wide_prose_line_beside_a_one_line_edit_counts_once_per_row_width(self):
        # The column cap does not cover an existing prose line; it still counts against the line cap by its width.
        wide = "# notes\n" + "word " * 30_000 + "\n"
        write(self.base, {"kernel/notes.md": wide + "short line\n"})
        write(self.cand, {"kernel/notes.md": wide + "short line, edited\n"})
        self.assertNotReadable(self.text(scope_all=True))

    def test_a_deleted_large_file_counts_every_row_it_shows(self):
        write(self.base, {"kernel/notes.md": ("word " * 20_000 + "\n") * 6})
        self.assertNotReadable(self.text(scope_all=True))

    def test_a_summary_over_the_total_cap_is_refused_whole_with_each_files_size_largest_first(self):
        with mock.patch.object(kernel_summary, "MAX_SUMMARY_CHARS", 50_000):
            with self.assertRaises(kernel_summary.TooLong) as caught:
                self.big_change(400)
        why = str(caught.exception)
        self.assertRegex(why, r"^the summary for the approver has [\d,]+ characters, more than a person can be asked to read \(limit 50,000\): kernel/big.py [\d,]+, the rest")


if __name__ == "__main__":
    unittest.main()
