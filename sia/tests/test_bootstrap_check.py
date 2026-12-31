"""sia bootstrap-check: three states, void conditions skipped, a new id in the list reports "cannot check", exit codes."""

import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from sia import bootstrap_check as bc

DOC = """# x
- **B1.1 甲。** 正文
- **B1.2 乙。** 正文
- **B1.3 作废：丙。** 正文
- **B1.4 端到端：丁。** 正文
"""


def fake(status):
    return lambda root: (status, "备注")


class BootstrapCheck(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.dir = Path(d.name)
        self.doc = self.dir / "doc.md"

    def write(self, text):
        self.doc.write_text(text, encoding="utf-8")

    def run_check(self, checks, **kw):
        return bc.run(doc=self.doc, root=self.dir, checks=checks, **kw)

    def test_three_states_and_void_skipped(self):
        self.write(DOC)
        out, code = self.run_check({"B1.1": fake(bc.OK), "B1.2": fake(bc.FAIL), "B1.3": fake(bc.OK)})
        self.assertIn("B1.1: met", out)
        self.assertIn("B1.2: not met", out)
        self.assertIn("B1.4: cannot check — There is no automatic check yet", out)
        self.assertNotIn("B1.3", out)
        self.assertIn("B1: 3 conditions, 1 met found automatically, 0 met recorded in the list, 2 not met or cannot check", out)
        self.assertEqual(out.splitlines()[-1], "Of 3 conditions, 1 is met (1 found automatically, 0 recorded in the list)")
        self.assertEqual(code, 1)

    def test_new_id_without_check_is_unknown_not_ok(self):
        self.write(DOC + "- **B1.5 新增。** 正文\n")
        out, code = self.run_check({"B1.1": fake(bc.OK), "B1.2": fake(bc.OK), "B1.4": fake(bc.OK)})
        self.assertIn("B1.5: cannot check — There is no automatic check yet", out)
        self.assertEqual(code, 1)

    def test_all_ok_exits_zero(self):
        self.write(DOC)
        _, code = self.run_check({k: fake(bc.OK) for k in ("B1.1", "B1.2", "B1.4")})
        self.assertEqual(code, 0)

    def test_crashing_check_is_not_ok(self):
        self.write(DOC)

        def boom(root):
            raise RuntimeError
        out, code = self.run_check({"B1.1": boom})
        self.assertIn("B1.1: cannot check — The check raised an error", out)
        self.assertEqual(code, 1)

    def test_unreadable_doc_exits_two(self):
        out, code = bc.run(doc=self.dir / "没有.md", root=self.dir)
        self.assertEqual(code, 2)
        self.assertEqual(out, f"Cannot read the list of conditions “{self.dir / '没有.md'}”.")
        self.write("没有条件")
        out, code = self.run_check({})
        self.assertEqual(code, 2)
        self.assertEqual(out, f"The list {self.doc} holds no condition.")

    def test_json_output(self):
        self.write(DOC)
        out, code = self.run_check({"B1.1": fake(bc.OK)}, as_json=True)
        data = json.loads(out)
        self.assertEqual(data["steps"]["B1"], {"met": 1, "not met": 0, "cannot check": 2, "total": 3,
                                               "met_found_automatically": 1, "met_recorded_in_list": 0,
                                               "not_met_or_cannot_check": 2})
        self.assertEqual(data["total"], {"met": 1, "found_automatically": 1, "recorded_in_list": 0, "total": 3})
        self.assertEqual([c["id"] for c in data["conditions"]], ["B1.1", "B1.2", "B1.4"])
        self.assertFalse(data["all_ok"])

    def test_registered_and_runs_on_real_doc(self):
        from sia import commands
        self.assertIn("bootstrap-check", commands.COMMANDS)
        out, code = bc.run()
        self.assertEqual(code, 1)  # the repo still has conditions that cannot be checked
        for cid in ("B1.1", "B1.2", "B2.1", "B2.7", "B3.1", "B3.2"):
            self.assertIn(f"{cid}: met", out)
        self.assertNotIn("B2.2", out)  # void (#341), no longer checked
        self.assertIn("B2.6: cannot check — There is no automatic check yet; the list records Now: met (recorded in the list, not an automatic check)", out)
        self.assertIn("B2.8: cannot check — There is no automatic check yet; the list records Now: met (recorded in the list, not an automatic check)", out)
        self.assertIn("B1.6: cannot check — There is no automatic check yet; the list records Now: not met (recorded in the list, not an automatic check)", out)
        self.assertIn("B8.4: cannot check — There is no automatic check yet; the list records Now: met (recorded in the list, not an automatic check)", out)
        self.assertIn("B3.3: cannot check — There is no automatic check yet; the list records Now: met", out)
        self.assertNotIn("B3.5", out)  # the old end-to-end condition is void
        self.assertIn("B1.3: cannot check — There is no automatic check yet; the list records Now: met (recorded in the list, not an automatic check)", out)
        self.assertNotIn("回填", out)
        self.assertNotIn("写的是", out)

    def test_b2_7_checks_repo_and_reports_missing(self):
        bench = self.dir / "sia" / "tests" / "triage_bench"
        self.assertEqual(bc.CHECKS["B2.7"](self.dir)[0], bc.FAIL)
        bench.mkdir(parents=True)
        (bench / "p.json").write_text("{}", encoding="utf-8")
        self.assertEqual(bc.CHECKS["B2.7"](self.dir)[0], bc.UNKNOWN)  # only sia/ is on site, so it says it cannot tell, not that the condition is not met
        (self.dir / "docs").mkdir()
        self.assertEqual(bc.CHECKS["B2.7"](self.dir)[0], bc.FAIL)  # in a full repository all of docs/research/ was deleted
        (self.dir / "docs" / "research").mkdir()
        self.assertEqual(bc.CHECKS["B2.7"](self.dir)[0], bc.FAIL)  # no report
        report = self.dir / "docs" / "research" / "triage-bench-1.md"
        report.write_text("没有口径", encoding="utf-8")
        self.assertEqual(bc.CHECKS["B2.7"](self.dir)[0], bc.FAIL)
        report.write_text("一致率 80%", encoding="utf-8")
        self.assertEqual(bc.CHECKS["B2.7"](self.dir)[0], bc.OK)

    def test_new_conditions_report_fail_not_unknown_on_real_doc(self):
        out, _ = bc.run()
        self.assertIn("B1.7: met", out)
        self.assertIn("B2.9: met", out)  # the benchmark data and report are in, so B2.9 is no longer "not met"

    def test_b2_9_data_and_report(self):
        check = bc.CHECKS["B2.9"]
        data = self.dir / bc.RUNSTATE_DATA
        report = self.dir / bc.RUNSTATE_REPORT
        self.assertEqual(check(self.dir)[0], bc.FAIL)  # no data
        data.parent.mkdir(parents=True)
        data.write_text("[]", encoding="utf-8")
        self.assertEqual(check(self.dir)[0], bc.FAIL)  # empty
        data.write_text(json.dumps([{"source_run_status": "done", "blocked_by": [{"key": "a", "status": None}]}]), encoding="utf-8")
        self.assertEqual(check(self.dir)[0], bc.FAIL)  # a premise has no status
        data.write_text(json.dumps([{"source_run_status": "done"}]), encoding="utf-8")
        self.assertEqual(check(self.dir)[0], bc.FAIL)  # no blocked_by
        good = [{"source_run_status": "done", "blocked_by": [{"key": "a", "status": "merged"}]}]
        data.write_text(json.dumps(good), encoding="utf-8")
        self.assertEqual(check(self.dir)[0], bc.UNKNOWN)  # only sia/ is on site
        (self.dir / "docs" / "research").mkdir(parents=True)
        self.assertEqual(check(self.dir)[0], bc.FAIL)  # no report
        base = "对比 triage-bench-questions.md\n"
        line = "本轮独立答对：5 条（36%）\n"
        report.write_text(line, encoding="utf-8")
        self.assertEqual(check(self.dir)[0], bc.FAIL)  # no side-by-side comparison
        report.write_text(base + line, encoding="utf-8")
        self.assertEqual(check(self.dir)[0], bc.OK)
        # only last round's figure and not this round's line: must not report met
        for bad in ("上一轮 triage-bench-questions.md：独立答对 1 条（7%）\n",
                    base + "上一轮独立答对：1 条（7%）\n",
                    base + "上一轮 本轮独立答对：1 条（7%）\n",  # not at the start of the line
                    base + "独立答对 5/14（36%）\n",  # not the fixed format
                    base + "本轮独立答对：5 条\n",  # no percentage
                    base + "本轮独立答对：5 条\n比例 36%\n",  # percentage not on the same line
                    base + line + "本轮独立答对：1 条（7%）\n",  # several lines, ambiguous
                    base + "本轮独立答对：若干（P%）\n"):
            report.write_text(bad, encoding="utf-8")
            self.assertEqual(check(self.dir)[0], bc.FAIL, bad)
        report.write_text(base + "上一轮独立答对：1 条（7%）\n" + line, encoding="utf-8")
        self.assertEqual(check(self.dir)[0], bc.OK)

    def test_b2_10_four_fixtures(self):
        check = bc.CHECKS["B2.10"]
        self.assertEqual(check(self.dir)[0], bc.UNKNOWN)  # only sia/ is on site
        (self.dir / "docs" / "research").mkdir(parents=True)
        data = self.dir / bc.RUNSTATE2_DATA
        report = self.dir / bc.RUNSTATE2_REPORT
        (self.dir / bc.RUNSTATE2_PREV).write_text("本轮独立答对：4 条（28.6%）\n", encoding="utf-8")
        self.assertEqual(check(self.dir)[0], bc.FAIL)  # no new data and no new report
        data.parent.mkdir(parents=True)
        good = [{"source_run_status": "done", "blocked_by": [{"key": "a", "status": "merged"}]}]
        data.write_text(json.dumps(good), encoding="utf-8")
        self.assertEqual(check(self.dir)[0], bc.FAIL)  # data present, no new report
        tail = "自信地答错方向：0 条\n新加示例里是基准题原案的：0 条\n原案答对（不计入）：1 条\n"
        for n in ("4 条（28.6%）", "3 条（21.4%）"):  # N not above 4
            report.write_text("本轮独立答对：" + n + "\n" + tail, encoding="utf-8")
            self.assertEqual(check(self.dir)[0], bc.FAIL, n)
        fresh0 = "新加示例里是基准题原案的：0 条\n"
        report.write_text("本轮独立答对：7 条（50%）\n自信地答错方向：2 条\n" + fresh0 + "原案答对（不计入）：0 条\n", encoding="utf-8")
        self.assertEqual(check(self.dir)[0], bc.FAIL)  # count of confidently wrong answers is not 0
        report.write_text("本轮独立答对：7 条（50%）\n自信地答错方向：0 条\n" + fresh0, encoding="utf-8")
        self.assertEqual(check(self.dir)[0], bc.FAIL)  # original cases answered correctly not listed on its own line
        report.write_text("本轮独立答对：7 条（50%）\n自信地答错方向：0 条\n原案答对（不计入）：0 条\n", encoding="utf-8")
        self.assertEqual(check(self.dir)[0], bc.FAIL)  # does not say whether a new example is an original case
        report.write_text("本轮独立答对：7 条（50%）\n自信地答错方向：0 条\n新加示例里是基准题原案的：1 条\n原案答对（不计入）：0 条\n", encoding="utf-8")
        self.assertEqual(check(self.dir)[0], bc.FAIL)  # a new example is an original case
        report.write_text("本轮独立答对：7 条（50%）\n" + tail, encoding="utf-8")
        self.assertEqual(check(self.dir)[0], bc.OK)  # all met
        report.write_text("本轮独立答对：7 条（50%）\n本轮独立答对：8 条（57%）\n" + tail, encoding="utf-8")
        self.assertEqual(check(self.dir)[0], bc.FAIL)  # several lines, ambiguous
        report.write_text("本轮独立答对：7 条（50%）\n" + tail, encoding="utf-8")
        prev = self.dir / bc.RUNSTATE2_PREV
        for bad_prev in ("", "本轮独立答对：4 条\n", "本轮独立答对：1 条（7%）\n本轮独立答对：4 条（28.6%）\n"):
            prev.write_text(bad_prev, encoding="utf-8")  # last round unreadable or ambiguous: do not fall back to a constant
            self.assertEqual(check(self.dir)[0], bc.FAIL, bad_prev)
        prev.unlink()
        self.assertEqual(check(self.dir)[0], bc.FAIL)  # last round's report does not exist
        prev.write_text("本轮独立答对：4 条（28.6%）\n", encoding="utf-8")
        for bad_data in ("[]", "不是 JSON", "{}", json.dumps([{"blocked_by": []}]),
                         json.dumps([{"source_run_status": "done"}]),
                         json.dumps([{"source_run_status": "done", "blocked_by": [{"key": "a"}]}])):
            data.write_text(bad_data, encoding="utf-8")  # new data empty, broken or missing a status
            self.assertEqual(check(self.dir)[0], bc.FAIL, bad_data)
        data.write_text(json.dumps(good), encoding="utf-8")
        self.assertEqual(check(self.dir)[0], bc.OK)

    def test_b2_10_real_repo_is_satisfied(self):
        out, _ = bc.run()
        self.assertIn("B2.10: met", out)

    def test_b1_7_checks_own_output_format(self):
        self.assertEqual(bc.CHECKS["B1.7"](self.dir)[0], bc.OK)
        conforming = lambda *a: ("B9: 3 conditions, 1 met found automatically, 1 met recorded in the list, 1 not met or cannot check\n\n" + bc.FIXTURE_TOTAL, 1)
        self.assertEqual(bc._b1_7(self.dir, conforming)[0], bc.OK)
        no_total = lambda *a: ("B9: 3 conditions, 1 met found automatically, 1 met recorded in the list, 1 not met or cannot check", 1)
        self.assertEqual(bc._b1_7(self.dir, no_total)[0], bc.FAIL)
        no_split = lambda *a: ("B9: 3 conditions, 2 met, 1 not met\n" + bc.FIXTURE_TOTAL, 1)
        self.assertEqual(bc._b1_7(self.dir, no_split)[0], bc.FAIL)

    def test_summary_splits_three_kinds_and_total_line(self):
        checks = {"B9.1": lambda r: (bc.OK, "good")}
        out, code = bc.run_text(bc.FIXTURE_DOC, "fixture", checks=checks)
        lines = [x for x in out.splitlines() if x.strip()]
        self.assertEqual(lines[-1], "Of 3 conditions, 2 are met (1 found automatically, 1 recorded in the list)")
        self.assertEqual(lines[-2], "B9: 3 conditions, 1 met found automatically, 1 met recorded in the list, 1 not met or cannot check")
        # a check exists but says not met while the list records "now: met": count the check, not the recorded state
        out, _ = bc.run_text(bc.FIXTURE_DOC, "fixture",
                             checks={"B9.1": lambda r: (bc.OK, "good"), "B9.2": lambda r: (bc.FAIL, "bad")})
        lines = [x for x in out.splitlines() if x.strip()]
        self.assertEqual(lines[-2], "B9: 3 conditions, 1 met found automatically, 0 met recorded in the list, 2 not met or cannot check")
        self.assertEqual(lines[-1], "Of 3 conditions, 1 is met (1 found automatically, 0 recorded in the list)")

    def test_json_totals_on_fixture(self):
        out, _ = bc.run_text(bc.FIXTURE_DOC, "fixture", as_json=True,
                             checks={"B9.1": lambda r: (bc.OK, "good")})
        data = json.loads(out)
        step = data["steps"]["B9"]
        self.assertEqual((step["met_found_automatically"], step["met_recorded_in_list"],
                          step["not_met_or_cannot_check"]), (1, 1, 1))
        self.assertEqual(data["total"], {"met": 2, "found_automatically": 1, "recorded_in_list": 1, "total": 3})

    def test_recorded_satisfied_does_not_change_exit_code(self):
        doc = "- **B9.1 甲。** 现在：满足\n- **B9.2 乙。** 现在：满足\n"
        _, code = bc.run_text(doc, "fixture", checks={"B9.1": lambda r: (bc.OK, "好")})
        self.assertEqual(code, 1)

    def test_b2_7_git_marker_means_full_repo(self):
        bench = self.dir / "sia" / "tests" / "triage_bench"
        bench.mkdir(parents=True)
        (bench / "p.json").write_text("{}", encoding="utf-8")
        (self.dir / ".git").mkdir()
        self.assertEqual(bc.CHECKS["B2.7"](self.dir)[0], bc.FAIL)

    def test_unknown_recorded_state_is_not_echoed(self):
        out, _ = bc.run_text("- **B1.1 甲。** 现在：查不了（缺）\n", "t", checks={})
        self.assertNotIn("写的是", out)
        self.assertNotIn("回填", out)
        self.assertIn("B1.1: cannot check — There is no automatic check yet", out)

    def test_recorded_now_only_for_unchecked(self):
        self.assertEqual(bc.recorded_now("- **B1.1 甲。** 现在：满足（x）\n- **B1.2 乙。** 无\n"), {"B1.1": bc.OK})
        text = "- **B1.1 甲。** 现在：不满足\n"
        out, _ = bc.run_text(text, "t", checks={"B1.1": lambda root: (bc.OK, "good")})
        self.assertIn("B1.1: met — good", out)
        self.assertNotIn("回填", out)

    def test_missing_file_is_unknown_but_missing_token_is_fail(self):
        status, note = bc.CHECKS["B3.2"](self.dir)
        self.assertEqual(status, bc.UNKNOWN)
        self.assertIn("The site has no", note)
        (self.dir / "sia" / "tests").mkdir(parents=True)
        (self.dir / "sia" / "order.py").write_text("x = 1\n", encoding="utf-8")
        (self.dir / "sia" / "tests" / "test_order.py").write_text("def test_a(): pass\n", encoding="utf-8")
        self.assertEqual(bc.CHECKS["B3.2"](self.dir)[0], bc.FAIL)


ZH_DOC = """- **B9.1 甲。** 现在：满足
- **B9.2 乙。** 现在：满足（有证据）
- **B9.3 丙。** 现在：不满足
- **B9.4 作废：丁。** 现在：作废
- **B9.5 戊。** 现在：查不了：缺记录
- **B9.6 己。** 现在：满足
"""
EN_DOC = """- **B9.1 A.** Now: met
- **B9.2 B.** Now: met (with evidence)
- **B9.3 C.** Now: not met
- **B9.4 Void: D.** Now: void
- **B9.5 E.** Now: cannot check: no record
- **B9.6 F.** Now: met
"""
ZH_REPORT = "本轮独立答对：7 条（50%）\n自信地答错方向：0 条\n新加示例里是基准题原案的：0 条\n原案答对（不计入）：1 条\n"
EN_REPORT = ("Correct on its own this round: 7 (50%)\nConfidently wrong direction: 0\n"
             "New examples that are original benchmark cases: 0\nOriginal cases answered correctly (not counted): 1\n")
GOOD_CASES = json.dumps([{"source_run_status": "done", "blocked_by": [{"key": "a", "status": "merged"}]}])


class Bilingual(unittest.TestCase):
    """#883: every marker reader accepts the Chinese and the English form, and both give the same count."""

    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.dir = Path(d.name)

    def put(self, rel, text):
        path = self.dir / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def test_state_word_reader(self):
        for state, (zh, en) in {bc.OK: ("满足", "met"), bc.FAIL: ("不满足", "not met"),
                                bc.UNKNOWN: ("查不了", "cannot check"), bc.VOID: ("作废", "void")}.items():
            for marker in (f"现在：{zh}", f"现在：{zh}（注）", f"Now: {en}", f"Now: {en} (note)", f"Now: {en.capitalize()}."):
                self.assertEqual(bc.recorded_now(f"- **B1.1 x.** how. {marker}\n"), {"B1.1": state}, marker)
        for unreadable in ("Now: unmet", "Now: method", "now: met", "Known: met", "Now: satisfied"):
            self.assertEqual(bc.recorded_now(f"- **B1.1 x.** {unreadable}\n"), {}, unreadable)

    def test_last_marker_in_the_line_is_the_recorded_state(self):
        for line, want in (("- **B1.1 x.** how: Now: met is wanted. 现在：不满足\n", {"B1.1": bc.FAIL}),
                           ("- **B1.2 x.** The record said 'Now: met' on 2026-12-13. Now: not met\n", {"B1.2": bc.FAIL}),
                           ("- **B1.3 x.** 旧记录写着“现在：满足”。现在：查不了\n", {"B1.3": bc.UNKNOWN})):
            self.assertEqual(bc.recorded_now(line), want, line)

    def test_one_marker_reads_as_itself_and_no_marker_gives_no_entry(self):
        self.assertEqual(bc.recorded_now("- **B1.1 甲。** 怎么查。现在：不满足\n"
                                         "- **B1.2 B.** How to check. Now: not met\n"
                                         "- **B1.3 C.** How to check; nothing recorded.\n"
                                         "- **B1.4 D.** Now: met\n"),
                         {"B1.1": bc.FAIL, "B1.2": bc.FAIL, "B1.4": bc.OK})

    def test_void_title_reader(self):
        for title in ("作废：甲。", "端到端（旧），作废。", "Void: A.", "Voided: A.", "void：A."):
            self.assertEqual(bc.parse(f"- **B1.1 {title}** text\n"), [], title)
        for title in ("甲。", "Avoid: A.", "A void: B.", "Void checks are skipped."):
            self.assertEqual(bc.parse(f"- **B1.1 {title}** text\n"), [("B1.1", title)], title)

    def test_b2_7_reader(self):
        self.put("sia/tests/triage_bench/p.json", "{}")
        for text, want in (("一致率 80%", bc.OK), ("Agreement rate: 80%", bc.OK),
                           ("the agreement rate is 80%", bc.OK), ("no figure", bc.FAIL)):
            self.put("docs/research/triage-bench-1.md", text)
            self.assertEqual(bc.CHECKS["B2.7"](self.dir)[0], want, text)

    def test_b2_9_reader(self):
        self.put(bc.RUNSTATE_DATA, GOOD_CASES)
        base = "against triage-bench-questions.md\n"
        zh, en = "本轮独立答对：5 条（36%）\n", "Correct on its own this round: 5 (36%)\n"
        for text, want in ((base + zh, bc.OK), (base + en, bc.OK),
                           (base + zh + en, bc.FAIL),  # one line in each language is still two lines
                           (base + "Correct on its own last round: 5 (36%)\n", bc.FAIL),
                           (base + "Last round. Correct on its own this round: 5 (36%)\n", bc.FAIL)):
            self.put(bc.RUNSTATE_REPORT, text)
            self.assertEqual(bc.CHECKS["B2.9"](self.dir)[0], want, text)

    def test_b2_10_reader(self):
        self.put(bc.RUNSTATE2_DATA, GOOD_CASES)
        prevs = ("本轮独立答对：4 条（28.6%）\n", "Correct on its own this round: 4 (28.6%)\n")
        notes = set()
        for prev in prevs:
            for report in (ZH_REPORT, EN_REPORT):
                self.put(bc.RUNSTATE2_PREV, prev)
                self.put(bc.RUNSTATE2_REPORT, report)
                status, note = bc.CHECKS["B2.10"](self.dir)
                self.assertEqual(status, bc.OK, (prev, report))
                notes.add(note)
        self.assertEqual(len(notes), 1)  # the same numbers are read in every combination
        for zh_line, en_line in zip(ZH_REPORT.splitlines(), EN_REPORT.splitlines()):
            for bad in (EN_REPORT.replace(en_line + "\n", ""),  # the English line is missing
                        EN_REPORT + zh_line + "\n"):  # the same fact once in each language: two lines
                self.put(bc.RUNSTATE2_REPORT, bad)
                self.assertEqual(bc.CHECKS["B2.10"](self.dir)[0], bc.FAIL, bad)
        self.put(bc.RUNSTATE2_REPORT, EN_REPORT.replace("this round: 7 (50%)", "this round: 4 (28.6%)"))
        self.assertEqual(bc.CHECKS["B2.10"](self.dir)[0], bc.FAIL)  # not above the previous round
        self.put(bc.RUNSTATE2_REPORT, EN_REPORT.replace("wrong direction: 0", "wrong direction: 2"))
        self.assertEqual(bc.CHECKS["B2.10"](self.dir)[0], bc.FAIL)

    def test_b1_7_fixture_in_both_languages(self):
        checks = {"B9.1": lambda r: (bc.OK, "好")}
        for doc in (bc.FIXTURE_DOC, bc.FIXTURE_DOC_EN):
            out, _ = bc.run_text(doc, "fixture", checks=checks)
            self.assertEqual(out.splitlines()[-1], bc.FIXTURE_TOTAL, doc)
        chinese_only = lambda doc, *a: bc.run_text(doc.replace("Now: ", "Maintenant : "), *a)
        self.assertEqual(bc._b1_7(self.dir, chinese_only)[0], bc.FAIL)  # B1.7 itself runs the English fixture

    def test_same_count_on_a_fixture_in_either_language(self):
        checks = {"B9.1": lambda r: (bc.OK, "ok"), "B9.6": lambda r: (bc.FAIL, "no")}
        tail = "Of 5 conditions, 2 are met (1 found automatically, 1 recorded in the list)"
        results = []
        for doc in (ZH_DOC, EN_DOC):
            out, code = bc.run_text(doc, "fixture", checks=checks, as_json=True)
            data = json.loads(out)
            for condition in data["conditions"]:
                del condition["title"]
            results.append((data, code))
            self.assertEqual(bc.run_text(doc, "fixture", checks=checks)[0].splitlines()[-1], tail)
        self.assertEqual(results[0], results[1])
        self.assertEqual(results[0][0]["total"], {"met": 2, "found_automatically": 1, "recorded_in_list": 1, "total": 5})
        self.assertEqual([c["id"] for c in results[0][0]["conditions"]], ["B9.1", "B9.2", "B9.3", "B9.5", "B9.6"])

    def test_real_checklist_has_a_readable_state_on_every_condition(self):
        """A translation that uses a word no reader knows fails here instead of lowering the count."""
        text = bc.DOC.read_text(encoding="utf-8")
        every = [m.group(1) for m in bc.ITEM.finditer(text)]
        recorded = bc.recorded_now(text)
        self.assertEqual([cid for cid in every if cid not in recorded], [])
        live = [cid for cid, _ in bc.parse(text)]
        self.assertEqual([cid for cid in every if recorded[cid] == bc.VOID], [cid for cid in every if cid not in live])


class RealEntry(unittest.TestCase):
    """Like the Kernel: only a copy of sia/ is on site, the list comes in through data.files, and the entry runs with python -I."""

    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.site = Path(d.name) / "commands" / "1"
        shutil.copytree(Path(bc.ROOT) / "sia", self.site / "sia",
                        ignore=shutil.ignore_patterns("__pycache__"))

    def call(self, argv, files, cwd="/repo"):
        message = {"protocol": 1, "argv": argv, "data": {"versions": [], "cwd": cwd, "files": files}}
        return subprocess.run([sys.executable, "-I", "-c",
                               "import runpy, sys; sys.path.insert(0, sys.argv[1]); "
                               "runpy.run_module('sia.commands', run_name='__main__')", str(self.site)],
                              cwd=self.site,
                              input=json.dumps(message, ensure_ascii=False),
                              capture_output=True, text=True, timeout=60)

    NAME = "docs/bootstrap-acceptance.md"
    DP = "docs/agents/decision-policy.md"

    def _files(self, cwd="/repo", **extra):
        """Like the Kernel: the key is the path the user typed, the value is {"path": absolute path, "text": ...}."""
        files = {self.NAME: {"path": cwd + "/" + self.NAME, "text": bc.DOC.read_text(encoding="utf-8")}}
        files.update(extra)
        return files

    def _named(self, argv_extra, files_extra, cwd="/repo", name=None):
        files = self._files(cwd, **files_extra)
        return self.call(["bootstrap-check", name or self.NAME] + argv_extra, files, cwd)

    def test_manifest_from_data_files_and_missing_repo_files_are_unknown(self):
        r = self.call(["bootstrap-check", self.NAME], self._files())
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("B1: 9 conditions", r.stdout)
        self.assertIn("B1.1: met", r.stdout)      # what sia/ can prove
        self.assertIn("B2.1: cannot check — The site has no", r.stdout)  # docs/ is not on site
        self.assertNotIn("B2.1: not met", r.stdout)
        self.assertNotIn("读不了", r.stdout)
        self.assertNotIn("Cannot read the list", r.stdout)

    def test_named_files_make_b2_1_b3_1_checkable(self):
        r = self.call(["bootstrap-check", self.NAME], self._files())
        self.assertIn("--file=" + self.DP, r.stdout)  # shows how to name a file
        files = self._files(**{rel: {"path": "/repo/" + rel, "text": "规矩\n"} for rel in bc.NAMEABLE})
        r = self.call(["bootstrap-check", self.NAME] + ["--file=" + n for n in bc.NAMEABLE], files)
        self.assertNotIn("B2.1: cannot check", r.stdout, r.stdout)
        self.assertNotIn("B3.1: cannot check", r.stdout, r.stdout)
        self.assertNotIn("The site has no docs/", r.stdout)

    def test_named_at_repo_root_satisfies_b2_1(self):
        r = self._named(["--file=" + self.DP], {self.DP: {"path": "/repo/" + self.DP, "text": "规矩\n"}})
        self.assertNotIn("读不了", r.stdout, r.stdout)
        self.assertNotIn("Cannot read the file", r.stdout, r.stdout)
        self.assertIn("B2.1: met", r.stdout, r.stdout)

    def test_other_spellings_are_errors(self):
        cases = (("/tmp/other/" + self.DP, "/tmp/other/" + self.DP, "/repo"),
                 ("sub/" + self.DP, "/repo/sub/" + self.DP, "/repo"),
                 ("./" + self.DP, "/repo/" + self.DP, "/repo"),
                 ("../../" + self.DP, "/repo/" + self.DP, "/repo/sub/dir"),
                 ("other/" + self.DP, "/repo/other/" + self.DP, "/repo"))
        for word, path, cwd in cases:
            r = self._named(["--file=" + word], {word: {"path": path, "text": "规矩\n"}}, cwd)
            self.assertEqual(r.returncode, 2, word + r.stdout)
            self.assertNotIn("B2.1：满足", r.stdout, word)
            self.assertIn("--file=" + self.DP, r.stdout, word)
            self.assertIn("Run this at the top of the repository", r.stdout, word)

    def test_entry_path_must_equal_cwd_relative_path(self):
        r = self._named(["--file=" + self.DP], {self.DP: {"path": "/elsewhere/" + self.DP, "text": "规矩\n"}})
        self.assertEqual(r.returncode, 2, r.stdout)
        self.assertIn("The path " + self.DP + " does not lead to the file from here.", r.stdout)
        self.assertIn("Run this at the top of the repository", r.stdout)
        self.assertNotIn("B2.1：满足", r.stdout)
        r = self._named(["--file=" + self.DP], {self.DP: {"text": "规矩\n"}})  # no path
        self.assertEqual(r.returncode, 2, r.stdout)
        self.assertIn("The path " + self.DP + " does not lead to the file from here.", r.stdout)

    def test_sia_files_need_no_naming(self):
        rel = "sia/workflow.py"
        r = self._named(["--file=" + rel], {rel: {"path": "/repo/" + rel, "text": "x"}})
        self.assertEqual(r.returncode, 2, r.stdout)
        self.assertIn("--file=sia/workflow.py is not needed: the files in sia/ are there without it.", r.stdout)

    def test_manifest_with_absolute_path_or_in_subdir_is_an_error(self):
        absolute = "/repo/" + self.NAME
        r = self.call(["bootstrap-check", absolute], {absolute: {"path": absolute, "text": "- **B1.1 甲。** x\n"}})
        self.assertEqual(r.returncode, 2, r.stdout)
        self.assertIn("The path /repo/docs/bootstrap-acceptance.md does not lead to the list of conditions from here.", r.stdout)
        self.assertIn("Run this at the top of the repository", r.stdout)
        up = "../" + self.NAME
        r = self.call(["bootstrap-check", up], {up: {"path": "/repo/" + self.NAME, "text": "- **B1.1 甲。** x\n"}},
                      "/repo/sub")
        self.assertEqual(r.returncode, 2, r.stdout)
        self.assertNotIn("B1.1", r.stdout)

    def test_nameable_matches_what_checks_read(self):
        read = {rel for _, needs in bc.NEEDS.values() for rel, _ in needs}
        self.assertEqual(set(bc.NAMEABLE), {rel for rel in read if not rel.startswith("sia/")})
        self.assertEqual(set(bc.CHECKS) - set(bc.NEEDS), {"B2.7", "B2.9", "B2.10", "B1.7"})  # these read a directory or their own output, not a file that can be named
        self.assertTrue(bc.NAMEABLE)

    def test_every_naming_hint_path_is_nameable(self):
        hinted = set()
        for _, needs in bc.NEEDS.values():
            for rel, _ in needs:
                _, note = bc._verdict(self.site / "nowhere", [(rel, None)], "")
                if "name it with --file=" in note:
                    hinted.add(note.split("name it with --file=")[1].split(")")[0])
        self.assertEqual(hinted, set(bc.NAMEABLE))  # every hinted path can be named, and every nameable path is hinted

    def test_named_file_unreadable_exits_two(self):
        r = self._named(["--file=" + self.DP], {self.DP: {"path": "/repo/" + self.DP, "error": "太大"}})
        self.assertEqual(r.returncode, 2, r.stdout)
        self.assertIn("Cannot read the file " + self.DP, r.stdout)

    def test_unreadable_named_file_hint_has_reason_and_root_advice(self):
        r = self._named(["--file=" + self.DP], {self.DP: {"path": "/repo/" + self.DP, "error": "太大"}})
        self.assertIn("(“太大”)", r.stdout)
        self.assertIn("Run this at the top of the repository", r.stdout)
        r = self._named(["--file=" + self.DP], {})  # the Kernel did not give this file
        self.assertEqual(r.returncode, 2, r.stdout)
        self.assertIn("Cannot read the file " + self.DP, r.stdout)
        self.assertIn("(there is no such file)", r.stdout)
        self.assertIn("Run this at the top of the repository", r.stdout)

    def test_unnormalized_cwd_is_normalized_before_comparing(self):
        for cwd in ("/repo/", "/repo/.", "/repo/sub/.."):
            r = self._named(["--file=" + self.DP], {self.DP: {"path": "/repo/" + self.DP, "text": "规矩\n"}}, cwd)
            self.assertIn("B2.1: met", r.stdout, cwd)
            self.assertNotIn("does not lead", r.stdout, cwd)

    def test_subdir_cwd_with_file_flag_is_rejected_with_advice(self):
        cwd = "/repo/docs"
        files = {"bootstrap-acceptance.md": {"path": cwd + "/bootstrap-acceptance.md",
                                             "text": bc.DOC.read_text(encoding="utf-8")},
                 self.DP: {"path": cwd + "/" + self.DP, "error": "没有这个文件"}}
        r = self.call(["bootstrap-check", "bootstrap-acceptance.md", "--file=" + self.DP], files, cwd)
        self.assertEqual(r.returncode, 2, r.stdout)
        self.assertIn("Run this at the top of the repository", r.stdout)
        self.assertIn("没有这个文件", r.stdout)

    def test_unused_named_file_is_an_error_with_right_spelling(self):
        r = self._named(["--file=README.md"], {"README.md": {"path": "/repo/README.md", "text": "x"}})
        self.assertEqual(r.returncode, 2, r.stdout)
        self.assertIn("--file=README.md is not a file that a condition needs. These are: ", r.stdout)
        self.assertIn("--file=" + self.DP, r.stdout)
        self.assertIn("Run this at the top of the repository", r.stdout)

    def test_extra_overrides_and_does_not_leak(self):
        text = "- **B2.1 甲。** x\n"
        out, _ = bc.run_text(text, "d", root=bc.ROOT / "nonexistent", extra={"docs/agents/decision-policy.md": "a"},
                             checks={"B2.1": lambda root: bc._verdict(root, [("docs/agents/decision-policy.md", "a")], "good")})
        self.assertIn("B2.1: met", out)
        self.assertEqual(bc.EXTRA, {})

    def test_no_name_or_unreadable_file_exits_two_with_usage(self):
        for argv, files in ((["bootstrap-check"], {}), (["bootstrap-check", "没有.md"], {}),
                            (["bootstrap-check", "a.md"], {"a.md": {"path": "/a.md", "error": "太大"}})):
            r = self.call(argv, files)
            self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
            self.assertIn("Usage: sia bootstrap-check", r.stdout)

    def test_unreadable_checklist_advises_running_from_repo_root(self):
        r = self.call(["bootstrap-check", "docs/bootstrap-acceptance.md"],
                      {"docs/bootstrap-acceptance.md": {"path": "/repo/docs/docs/bootstrap-acceptance.md",
                                                        "error": "没有这个文件"}}, "/repo/docs")
        self.assertEqual(r.returncode, 2, r.stdout)
        self.assertIn("Cannot read the list of conditions docs/bootstrap-acceptance.md", r.stdout)
        self.assertIn("没有这个文件", r.stdout)
        self.assertIn("Run this at the top of the repository", r.stdout)


FIXTURE = """# list
- **B9.1 A.** How to check: x. Now: met
- **B9.2 B.** How to check: x. Now: met
- **B9.3 C.** How to check: x. Now: not met
- **B9.4 D.** How to check: x. Now: cannot check: no record
- **B9.5 Void: E.** Now: void
"""


class EnglishOutput(unittest.TestCase):
    """Order #1432 / B10.9: what python3 -m sia.bootstrap_check prints and its JSON mode are in English; statuses, keys and counts stay fixed."""

    def run_module(self, *args):
        import subprocess
        import sys
        return subprocess.run([sys.executable, "-m", "sia.bootstrap_check", *args], capture_output=True, text=True,
                              cwd=bc.ROOT, timeout=120)

    def test_module_prints_english_status_notes_and_summary(self):
        from sia.han import CJK
        r = self.run_module()
        self.assertEqual(r.returncode, 1, r.stderr)
        self.assertEqual(r.stderr, "")
        self.assertIn("B1.1: met — ", r.stdout)
        self.assertIn("B1.6: cannot check — There is no automatic check yet; the list records Now: not met (recorded in the list, not an automatic check)", r.stdout)
        self.assertIn("B2.7: met — ", r.stdout)
        self.assertIn("B10.9: cannot check — ", r.stdout)
        self.assertIn("B1: 9 conditions, 3 met found automatically, 4 met recorded in the list, 2 not met or cannot check", r.stdout)
        self.assertIn("Of 59 conditions, 53 are met (9 found automatically, 44 recorded in the list)", r.stdout)
        # Generated text is English; the only Chinese that may remain is quoted from the list (e.g. the one Chinese section heading).
        self.assertIsNone(CJK.search(r.stdout.replace("只能靠真实运行满足的条件", "")), r.stdout)

    def test_module_json_mode_is_english_with_unchanged_exit_and_counts(self):
        from sia.han import CJK
        r = self.run_module("--json")
        self.assertEqual(r.returncode, 1, r.stderr)
        self.assertEqual(r.stderr, "")
        data = json.loads(r.stdout)
        self.assertEqual(data["total"], {"met": 53, "found_automatically": 9, "recorded_in_list": 44, "total": 59})
        self.assertEqual(data["steps"]["B1"], {"met": 3, "not met": 0, "cannot check": 6, "total": 9,
                                               "met_found_automatically": 3, "met_recorded_in_list": 4,
                                               "not_met_or_cannot_check": 2})
        by_id = {c["id"]: c for c in data["conditions"]}
        self.assertEqual(by_id["B1.1"]["status"], "met")
        self.assertEqual(by_id["B1.6"]["status"], "cannot check")
        self.assertTrue(by_id["B1.6"]["note"].endswith("the list records Now: not met (recorded in the list, not an automatic check)"))
        self.assertEqual(by_id["B1.6"]["recorded_ok"], False)
        self.assertEqual(by_id["B2.8"]["recorded_ok"], True)
        self.assertEqual(by_id["B1.7"]["status"], "met")
        # No generated Chinese: remove the one Chinese section heading, the listed titles and any quoted Now markers
        text = r.stdout
        for c in data["conditions"]:
            text = text.replace(c["title"], "")
        self.assertIsNone(CJK.search(text), text[:500])

    def _site(self, d):
        """A small repository root with a copy of sia/ so the real module entry checks real files there."""
        import shutil
        site = Path(d) / "repo"
        shutil.copytree(Path(bc.ROOT) / "sia", site / "sia", ignore=shutil.ignore_patterns("__pycache__"))
        return site

    def run_module_at(self, site, *args):
        import subprocess
        import sys
        return subprocess.run([sys.executable, "-m", "sia.bootstrap_check", *args], capture_output=True, text=True,
                              cwd=site, timeout=120)

    def test_met_not_met_and_cannot_check_conditions_through_the_real_command(self):
        import tempfile
        from sia.han import CJK
        states_list = ("# list\n"
                       "- **B1.1 A.** How to check: x. Now: met\n"
                       "- **B3.2 B.** How to check: x. Now: met\n"
                       "- **B1.6 C.** How to check: x. Now: not met\n"
                       "- **B9.5 Void: E.** Now: void\n")
        with tempfile.TemporaryDirectory() as d:
            site = self._site(d)
            # make B3.2 not met in this repository copy: its order.py has no def judge
            (site / "sia" / "order.py").write_text("x = 1\n", encoding="utf-8")
            path = Path(d) / "states.md"
            path.write_text(states_list, encoding="utf-8")
            r = self.run_module_at(site, str(path))
            self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
            self.assertEqual(r.stderr, "")
            self.assertIn("B1.1: met — ", r.stdout)
            self.assertIn("B3.2: not met — ", r.stdout)
            self.assertIn("B1.6: cannot check — There is no automatic check yet; the list records Now: not met (recorded in the list, not an automatic check)", r.stdout)
            self.assertIn("B1: 2 conditions, 1 met found automatically, 0 met recorded in the list, 1 not met or cannot check", r.stdout)
            self.assertIn("B3: 1 conditions, 0 met found automatically, 0 met recorded in the list, 1 not met or cannot check", r.stdout)
            self.assertIn("Of 3 conditions, 1 is met (1 found automatically, 0 recorded in the list)", r.stdout)
            self.assertIsNone(CJK.search(r.stdout), r.stdout)
            r = self.run_module_at(site, "--json", str(path))
            self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
            data = json.loads(r.stdout)
            self.assertEqual(data["total"], {"met": 1, "found_automatically": 1, "recorded_in_list": 0, "total": 3})
            self.assertEqual(data["steps"]["B1"], {"met": 1, "not met": 0, "cannot check": 1, "total": 2,
                                                   "met_found_automatically": 1, "met_recorded_in_list": 0,
                                                   "not_met_or_cannot_check": 1})
            by_id = {c["id"]: c for c in data["conditions"]}
            self.assertEqual(by_id["B1.1"]["status"], "met")
            self.assertEqual(by_id["B3.2"]["status"], "not met")
            self.assertEqual(by_id["B1.6"]["status"], "cannot check")
            self.assertEqual([c["id"] for c in data["conditions"]], ["B1.1", "B3.2", "B1.6"])
            self.assertIsNone(CJK.search(r.stdout), r.stdout)

    def test_met_and_recorded_met_in_text_and_json(self):
        import tempfile
        from sia.han import CJK
        with tempfile.TemporaryDirectory() as d:
            site = self._site(d)
            path = Path(d) / "list.md"
            path.write_text(FIXTURE, encoding="utf-8")
            checks = {"B9.1": lambda root: (bc.OK, "found it"),
                      "B9.3": lambda root: (bc.FAIL, "it is missing")}
            # In-process checks with a synthetic check function set, then the real command on the same list semantics.
            out, code = bc.run(path, root=Path(d), checks=checks)
            self.assertEqual(code, 1)
            self.assertIn("B9.1: met — found it", out)
            self.assertIn("B9.2: cannot check — There is no automatic check yet; the list records Now: met (recorded in the list, not an automatic check)", out)
            self.assertIn("B9.3: not met — it is missing", out)
            self.assertIn("B9.4: cannot check — There is no automatic check yet", out)
            self.assertIn("B9: 4 conditions, 1 met found automatically, 1 met recorded in the list, 2 not met or cannot check", out)
            self.assertIn("Of 4 conditions, 2 are met (1 found automatically, 1 recorded in the list)", out)
            self.assertIsNone(CJK.search(out), out)
            data = json.loads(bc.run(path, root=Path(d), checks=checks, as_json=True)[0])
            self.assertEqual(data["steps"]["B9"], {"met": 1, "not met": 1, "cannot check": 2, "total": 4,
                                                   "met_found_automatically": 1, "met_recorded_in_list": 1,
                                                   "not_met_or_cannot_check": 2})
            self.assertEqual(data["total"], {"met": 2, "found_automatically": 1, "recorded_in_list": 1, "total": 4})
            self.assertEqual([c["status"] for c in data["conditions"]], ["met", "cannot check", "not met", "cannot check"])
            # The real command on a malformed list and an unreadable list, in text and JSON modes.
            malformed = Path(d) / "没有条件.md"
            malformed.write_text("没有条件\n", encoding="utf-8")
            missing = Path(d) / "没有.md"
            for extra_args in ((), ("--json",)):
                with self.subTest(args=extra_args):
                    r = self.run_module_at(site, str(malformed), *extra_args)
                    self.assertEqual(r.returncode, 2)
                    self.assertIn(f"The list “{malformed}” holds no condition.", r.stdout)
                    self.assertIsNone(CJK.search(r.stdout.replace(f"“{malformed}”", "")), r.stdout)
                    r = self.run_module_at(site, str(missing), *extra_args)
                    self.assertEqual(r.returncode, 2)
                    self.assertIn(f"Cannot read the list of conditions “{missing}”.", r.stdout)
                    self.assertIsNone(CJK.search(r.stdout.replace(f"“{missing}”", "")), r.stdout)
                    self.assertEqual(r.stderr, "")

    def test_error_states_are_english_and_keep_exit_two(self):
        import tempfile
        from sia.han import CJK
        with tempfile.TemporaryDirectory() as d:
            missing = Path(d) / "没有.md"
            out, code = bc.run(missing, root=Path(d))
            self.assertEqual(code, 2)
            self.assertEqual(out, f"Cannot read the list of conditions “{missing}”.")
            self.assertIsNone(CJK.search(out.replace(f"“{missing}”", "")), out)
            path = Path(d) / "empty.md"
            path.write_text("没有条件\n", encoding="utf-8")
            out, code = bc.run(path, root=Path(d))
            self.assertEqual(code, 2)
            self.assertEqual(out, f"The list {path} holds no condition.")
            self.assertIsNone(CJK.search(out.replace("没有条件", "")), out)
            # module entry on an unreadable, malformed and empty list, in text and JSON modes
            for extra_args in ((), ("--json",)):
                with self.subTest(args=extra_args):
                    r = self.run_module(str(missing), *extra_args)
                    self.assertEqual(r.returncode, 2)
                    self.assertIn(f"Cannot read the list of conditions “{missing}”.", r.stdout)
                    self.assertEqual(CJK.search(r.stdout.replace(f"“{missing}”", "")), None, r.stdout)
                    r = self.run_module(str(path), *extra_args)
                    self.assertEqual(r.returncode, 2)
                    self.assertIn(f"The list {path} holds no condition.", r.stdout)
                    self.assertEqual(CJK.search(r.stdout.replace("没有条件", "")), None, r.stdout)
            # module entry with too many arguments
            r = self.run_module("a.md", "b.md")
            self.assertEqual(r.returncode, 2)
            self.assertIn("Usage: python3 -m sia.bootstrap_check", r.stdout)

    def test_crashing_and_missing_checks_are_english(self):
        import tempfile
        from sia.han import CJK
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "list.md"
            path.write_text(FIXTURE, encoding="utf-8")

            def boom(root):
                raise RuntimeError("boom")
            out, code = bc.run(path, root=Path(d), checks={"B9.1": boom})
            self.assertEqual(code, 1)
            self.assertIn("B9.1: cannot check — The check raised an error: RuntimeError", out)
            self.assertIsNone(CJK.search(out), out)

    def test_real_checks_notes_are_english_for_met_not_met_and_cannot_check(self):
        import tempfile
        from sia.han import CJK
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            self.assertEqual(bc.CHECKS["B3.2"](root), (bc.UNKNOWN, "The site has no sia/order.py"))
            (root / "sia").mkdir()
            (root / "sia" / "order.py").write_text("x = 1\n", encoding="utf-8")
            status, note = bc.CHECKS["B3.2"](root)
            self.assertEqual(status, bc.FAIL)
            self.assertEqual(note, "sia/order.py has no def judge")
            (root / "sia" / "order.py").write_text("def judge(o): pass\n", encoding="utf-8")
            (root / "sia" / "tests").mkdir()
            (root / "sia" / "tests" / "test_order.py").write_text("def test_a(): pass\n", encoding="utf-8")
            self.assertEqual(bc.CHECKS["B3.2"](root), (bc.OK, "judge and the test file are there"))
            for status, note in (bc.CHECKS["B3.2"](root), bc._verdict(root, [("docs/x.md", None)], "")):
                self.assertIsNone(CJK.search(note), note)
            self.assertEqual(bc.CHECKS["B2.7"](root)[0], bc.FAIL)
            self.assertIsNone(CJK.search(bc.CHECKS["B2.7"](root)[1]))


if __name__ == "__main__":
    unittest.main()
