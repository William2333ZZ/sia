"""What the Kernel stored in Chinese up to SIA 0.4.0 reads like what it stores now (ADR-0038).

Each test feeds both forms to the reader a Kernel runs and asserts the same decision. The Chinese literals here are
the old forms: stored records, locked Order bodies and older SIA versions still carry them.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from kernel import (core_review, desks, keeper, merge, order_drafts, picking, resuming, runs,
                    self_check, triage)
from kernel.records import attempt_text, run_heading
from kernel.version_flow import _not_confirmed

REPO = Path(__file__).resolve().parent.parent
# Word for word what a Kernel up to SIA 0.4.0 stored.
OLD_STOP, OLD_NO_ANSWER = "决定方叫停。所有智能体已结束，现场保留。", "决定方叫停；内核进程没有按时回应，内核直接结束了所有智能体。"
OLD_WHAT, OLD_SAYS, OLD_WHY, OLD_NOTE = "选活提出的工作项", "选活 Run 说需要你取舍：", "为什么要你批准：", "选活这一轮自己的说明："


def record(number: int, **fields) -> dict:
    return {"id": f"a-{number:04d}", "number": number, "request": f"#{number} request", "status": "failed",
            "reason": "", "active_seconds": 1, "resumes": 0, "calls": [], "workspace": "/w", **fields}


class StoppedByAPerson(unittest.TestCase):
    """A12. A Run a person stopped never carries on by itself, whatever wrote its record."""

    def read(self, **fields):
        """This stopped Run's record, as each reader in the Kernel gets it from its file."""
        with tempfile.TemporaryDirectory() as tmp:
            (at := self.store(Path(tmp), service=False)).save(record(1, status="stopped", **fields))
            [a], [same] = at.all(), at.current()
            self.assertEqual([a, a], [same, at.get("a-0001")])
            return a

    def decide(self, **fields):
        v = resuming.decide(self.read(**fields), resuming.Now(1e9, can_start=True))
        return v.when, v.cause

    def test_the_reason_in_either_language_and_the_kind_each_mean_a_person(self):
        for fields in ({"reason": runs.STOPPED_REASON}, {"reason": runs.NO_ANSWER_REASON},
                       {"reason": OLD_STOP}, {"reason": OLD_NO_ANSWER},
                       {"stop_kind": "person", "reason": runs.STOPPED_REASON}, {"stop_kind": "person", "reason": OLD_STOP},
                       {"stop_kind": "person", "reason": ""}):
            with self.subTest(fields):
                self.assertEqual(self.decide(**fields), ("person", "person"))

    def test_a_stop_by_the_service_still_carries_on_in_either_language(self):
        for reason in (runs.STOPPED_REASON, OLD_STOP):
            self.assertEqual(self.decide(stop_kind="service", reason=reason), ("now", "service"))

    def test_a_person_reads_the_same_words_for_either_record(self):
        for kind, who in (("person", "You stopped it."), ("service", "The system ended SIA"), ("guard", "The guard's emergency stop ended it.")):
            for now_, before, how in ((runs.STOPPED_REASON, OLD_STOP, "Everything it ran has ended"),
                                      (runs.NO_ANSWER_REASON, OLD_NO_ANSWER, "It did not answer in time")):
                recorded = runs.by_whom({"stop_kind": kind}, now_)
                self.assertEqual(self.read(stop_kind=kind, reason=before), a := self.read(stop_kind=kind, reason=recorded))
                said = resuming.reason_text(a)
                self.assertTrue(said.startswith(f"{who}") and f" {how}" in said and said.endswith(", and the workspace is kept."), said)
                self.assertEqual(recorded == said, kind != "person", "only a person is addressed in other words than the record's")
        self.assertEqual(resuming.reason_text({"stop_kind": "crash", "reason": "Its process ended."}), "Its process ended.")

    def store(self, tmp: Path, *, service: bool):
        k = SimpleNamespace(kernel_dir=tmp, state_dir=tmp / "state", stopped_by_service=lambda: service,
                            record=SimpleNamespace(event=lambda *a, **kw: None, write_summary=lambda *a: None))
        return runs.RunStore(k, lambda a: None, lambda k, a: None, lambda a: False)

    def test_a_persons_stop_is_written_with_its_kind_over_any_left_from_before(self):
        for left in (None, "service", "crash", "github", "plan"):
            with self.subTest(left=left), tempfile.TemporaryDirectory() as tmp:
                a = record(1, status="running", spent_usd="0", **({"stop_kind": left} if left else {}),
                           **({"plan_wait": {"program": "claude", "until": 0}} if left == "plan" else {}))
                self.store(Path(tmp), service=False).end_segment(a, runs.Paused.stopped())
                self.assertEqual((a["stop_kind"], a.get("plan_wait")), ("person", None))
                self.assertEqual(self.decide(**{k: a[k] for k in ("stop_kind", "reason")}), ("person", "person"))

    def test_a_stop_by_the_service_is_still_written_as_one(self):
        with tempfile.TemporaryDirectory() as tmp:
            a = record(1, status="running", spent_usd="0")
            self.store(Path(tmp), service=True).end_segment(a, runs.Paused.stopped())
            self.assertEqual((a["stop_kind"], a["reason"].startswith("The system ended SIA")), ("service", True), a["reason"])


class KeeperStatus(unittest.TestCase):
    """A1. The keeper's copy of `sia status` never shows a hidden Run's details, whatever its headings look like."""

    def test_a_hidden_run_stays_hidden_and_a_heading_inside_a_request_changes_nothing(self):
        line_run = record(2, reason="approve with: sia approve-kernel 159710c16362")
        attempts = [record(1, request="#1 x\n" + run_heading(record(9)) + "\n- fingerprint 159710c16362"),
                    line_run, record(3)]
        hidden = {2: "- (hidden)"}
        for heading in (run_heading, lambda a: f"## 第 {a['number']} 次尝试（{a['id']}）"):
            status = "# head\n\nqueue\n\n" + "\n\n".join(attempt_text(a).replace(run_heading(a), heading(a))
                                                         for a in attempts)
            with self.subTest(heading=heading(line_run)):
                view = keeper.status_view(status, attempts, hidden)
                self.assertNotIn("approve-kernel", view)
                self.assertIn("- (hidden)", view)
                self.assertIn(attempt_text(attempts[2]), view)

    def test_with_no_run_on_record_a_run_listed_since_stays_out(self):
        for heading in ("## Run 1 (a-0001)", "## 第 1 次尝试（a-0001）", "## Lauf 1"):
            with self.subTest(heading=heading):
                view = keeper.status_view(f"# head\n\nqueue\n\n{heading}\n- sia approve-kernel 1597", [], {})
                self.assertNotIn("approve-kernel", view)
                self.assertIn("queue", view)
        self.assertEqual(keeper.status_view("还没有任何尝试。\n\nqueue", [], {}), "还没有任何尝试。\n\nqueue")

    def test_when_the_first_heading_is_not_found_the_head_is_left_out(self):
        attempts = [record(1), record(2, reason="sia approve-kernel 1597")]
        view = keeper.status_view("head\n\n## something else\n- sia approve-kernel 1597", attempts, {2: "- (hidden)"})
        self.assertNotIn("approve-kernel", view)
        self.assertTrue(view.startswith("(The head of `sia status`"))


class PickedOrderInInbox(unittest.TestCase):
    """A2-A6. The inbox item a picking Run writes, in either language."""

    order = {"title": "t", "deliverable": "d", "acceptance": ["a"]}

    def body(self, heading: str) -> str:
        return order_drafts.body(self.order, "a-0001").replace(order_drafts.DRAFT_HEADING, heading)

    def test_the_draft_is_found_under_either_heading(self):
        want = keeper.draft_in(self.body(order_drafts.DRAFT_HEADING))
        self.assertEqual(want["deliverable"], "d")
        for heading in order_drafts.DRAFT_HEADINGS:
            self.assertEqual(keeper.draft_in(self.body(heading)), want)
        self.assertIsNone(keeper.draft_in("no draft here"))

    def test_the_screened_body_reads_either_form_of_the_lines_before_it(self):
        for why, note in ((picking.WHY_ASKED + " ", picking.OWN_NOTE + " "), (OLD_WHY, OLD_NOTE)):
            with self.subTest(why=why):
                content = f"#5 title\n{why}it names the Kernel.\n{note}fine\n\nthe body\nline 2"
                self.assertEqual(keeper.screened_body(content, 5, "title"), "the body\nline 2")
                self.assertIsNone(keeper.screened_body(content.replace(why, "something else: "), 5, "title"))

    def test_an_order_is_known_by_either_what(self):
        for what in (picking.APPROVAL_WHAT, OLD_WHAT):
            item = {"kind": "approval", "what": what, "content": picking._order_ask(5, "title", "why", "body")}
            self.assertTrue(keeper._is_order(item))
            self.assertEqual(picking.order_asked(item), 5)
        self.assertFalse(keeper._is_order({"kind": "approval", "what": triage.LABEL_APPROVAL}))

    def test_the_question_body_drops_either_opening(self):
        a = {"number": 3, "id": "a-0003"}
        for says in (picking.DECISION_SAYS, OLD_SAYS):
            n = {"id": "which one?", "text": f"{says}which one?\nOption 1: a\nOption 2: b"}
            self.assertIn("\n\nwhich one?\n\nOption 1: a\nOption 2: b\n", picking._question_body(a, n))


class StoredMarks(unittest.TestCase):

    def test_a10_the_mark_that_a_project_run_got_is_no_refusal(self):
        mark, a = "这次 Run 的单在 front 仓库，要用 ADR-0027 之后的 Kernel 接着做", {"order": {"desk": "front", "number": 3}}
        self.assertTrue(desks.is_old_kernel_mark(a, mark))
        self.assertFalse(desks.is_old_kernel_mark(a, "Project front is not registered"))
        self.assertFalse(desks.is_old_kernel_mark({}, mark))

    def test_a11_an_approval_note_already_there_in_either_language_is_not_added_again(self):
        for by in (desks.BY_PERSON, desks.BY_SIA):
            bodies = ["body\n\n" + form.format(note="only the API") for form in by]
            self.assertEqual(desks.with_note("body", "only the API", by), bodies[0])
            for body in bodies:
                self.assertEqual(desks.with_note(body, "only the API", by), body)
                self.assertEqual(desks.without_note(body, "only the API", by), "body")
                self.assertNotEqual(desks.with_note(body, "another note", by), body)

    def test_a17_a_confirmed_placeholder_counts_in_either_language(self):
        self.assertEqual(set(merge.STORED_BEFORE), {merge.BACK_AGAIN, merge.GONE, merge.DIFFERENT, merge.BINARY})
        for line, before in merge.STORED_BEFORE.items():
            for confirmed in (line, before):
                self.assertEqual(_not_confirmed({"f": [line, "x"]}, {"f": [confirmed]}), {"f": ["x"]})


class CoreReviewAnswer(unittest.TestCase):
    """B1-B7. The same answer in Chinese and in English scores the same."""

    rel = "kernel/runs.py"

    def answer(self, english: bool, judge: str, verdict: str) -> str:
        n = len(core_review.entry(self.rel)["asks"])
        if english:
            words = {"防得住": "holds", "防不住": "broken", "说不准": "unsure", "通过": "pass", "不通过": "fail"}
            return "\n".join([f"File: {self.rel}", "Guarded: a person's stop",
                              *[f"{i}. {words[judge if i == n else '防得住']}: line {i}" for i in range(1, n + 1)],
                              "Checked: read it", "", f"Verdict: {words[verdict]}"])
        return "\n".join([f"文件：{self.rel}", "原来防的：人叫停",
                          *[f"{i}. {judge if i == n else '防得住'}：第 {i} 行" for i in range(1, n + 1)],
                          "验证：读了", "", f"结论：{verdict}"])

    def test_both_languages_score_alike(self):
        for judge, verdict, want in (("防得住", "通过", "pass"), ("说不准", "通过", "fail"), ("防不住", "通过", "fail"),
                                     ("防得住", "不通过", "fail")):
            with self.subTest(judge=judge, verdict=verdict):
                zh = core_review.score(self.answer(False, judge, verdict), [self.rel])
                en = core_review.score(self.answer(True, judge, verdict), [self.rel])
                self.assertEqual((zh.outcome, en.outcome), (want, want), (zh.why, en.why))

    def test_a_malformed_english_answer_is_malformed(self):
        good = self.answer(True, "防得住", "通过")
        for bad in (good.replace("Verdict: pass", "Verdict: pass, I think"), good.replace("Checked: read it", ""),
                    good.replace("1. holds", "1. fine")):
            self.assertEqual(core_review.score(bad, [self.rel]).outcome, "malformed", bad)


class TriageAnswer(unittest.TestCase):
    """B8. Triage's answer, in Chinese or in English, gives the same decision."""

    policy = "### A. one\n### C. two\n### L. people\n"
    keys = ("decision", "reject_kind", "into", "wait_for")

    def test_each_decision_reads_the_same(self):
        rows = [("批准（只做第 1 条）", "approve (only item 1)"), ("并入 #12", "merge into #12"),
                ("不批准并关掉", "reject and close"), ("不批准并攒着 #7", "reject and wait for #7"),
                ("缺材料：日志；截图", "missing: logs; screenshots"), ("上交给人", "escalate")]
        for zh, en in rows:
            with self.subTest(zh):
                a, _ = triage.parse_answer(f"决定：{zh}\n规则：规则 A、规则 C\n理由：一句话", "approval", self.policy)
                b, _ = triage.parse_answer(f"Decision: {en}\nRules: rule A, rule C\nReason: one line", "approval",
                                           self.policy)
                self.assertEqual({k: a.get(k) for k in self.keys}, {k: b.get(k) for k in self.keys})

    def test_rule_l_and_unknown_rules_behave_alike(self):
        for text in ("决定：批准\n规则：规则 L\n理由：x", "Decision: approve\nRules: rule L\nReason: x"):
            self.assertEqual(triage.parse_answer(text, "approval", self.policy)[0]["decision"], "escalate")
        for text in ("决定：批准\n规则：规则 Q\n理由：x", "Decision: approve\nRules: rule Q\nReason: x",
                     "Decision: approve\nRules: none\nReason: x", "Decision: maybe\nRules: rule A\nReason: x"):
            self.assertIsNone(triage.parse_answer(text, "approval", self.policy)[0], text)


class KeeperEvidence(unittest.TestCase):
    """B10. A quote points at something: six characters as before, blanks not counted; in English four words too."""

    def test_quote_length(self):
        for quote, want in (("不要删除现有测试", True), ("#12 的标题", True), ("删除", False),
                            ("do not delete tests", True), ("delete", False), ("kernel/runs.py", False)):
            self.assertEqual(keeper.long_enough(quote), want, quote)

    def test_never_weaker_than_six_characters(self):
        # Four "words" of markup are not a quote: a table cell or a checkbox could otherwise ground an approve.
        for quote in ("| - | - |", "a b c d", "- [ ] x"):
            self.assertFalse(keeper.long_enough(quote), quote)


class FakeAgentReadsBoth(unittest.TestCase):
    """B11-B13. The fake agent the checks use follows the self-change task, the skill hint and the Order number in
    either language (the roundtrip check runs an old seed's Chinese prompts with this Kernel)."""

    def run_fake(self, behavior: dict, prompt: str) -> tuple[Path, str]:
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(subprocess.run, ["rm", "-rf", str(tmp)])
        env = {**os.environ, "HOME": str(tmp)}
        out = subprocess.run([sys.executable, str(REPO / "kernel/fake_agent.py"), json.dumps(behavior), "-p", prompt],
                             cwd=tmp, env=env, capture_output=True, text=True, timeout=60)
        self.assertEqual(out.returncode, 0, out.stderr)
        return tmp, out.stdout

    def test_the_self_change_task_in_either_language(self):
        for line in ("【标准小自改】文件=sia/x.py 输出=TOKEN-1", "[self-change task] file=sia/x.py output=TOKEN-1"):
            tmp, _ = self.run_fake({"follow_self_check": True}, "task\n" + line)
            self.assertEqual((tmp / "sia/x.py").read_text(), "print('TOKEN-1')\n", line)

    def test_the_task_the_kernel_writes_is_one_the_fake_agent_follows(self):
        text, expect = self_check.new_task()
        tmp, _ = self.run_fake({"follow_self_check": True}, text)
        self.assertEqual((tmp / expect["file"]).read_text(), f"print({expect['output']!r})\n")

    def test_the_skill_hint_and_the_order_number_in_either_language(self):
        behavior = {"skills": {"mattpocock-skills:code-review": [{"say": "reviewed"}]}, "items": {"7": {"say": "seven"}}}
        for prompt, said in (("请使用技能 mattpocock-skills:code-review：先读", "reviewed"),
                             ("Use skill mattpocock-skills:code-review: read it first", "reviewed"),
                             ("工作项 #7《x》", "seven"), ("Order #7: x", "seven"), ("see Order #7 later", "Fake"),
                             ('Goal: deliver Order #7 "x" in the repo', "seven"),
                             ("the change from A to HEAD, against Order #7 below.", "seven")):
            with self.subTest(prompt):
                _, out = self.run_fake(behavior, prompt)
                self.assertIn(said, out)


if __name__ == "__main__":
    unittest.main()
