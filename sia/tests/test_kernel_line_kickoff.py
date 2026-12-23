"""#897: a Kernel Line Order (label kernel-line) on SIA's own target gets the short English kickoffs, and its
builder one paragraph more. The Kernel enforces the rest and says so in its replies, which reach the builder
through kickoff.kernel_reply.

The paragraph is written out here in full, not taken from the module, so a changed word fails.
"""

import json
import re
import unittest

from sia import kickoff, workflow
from sia.tests import test_kickoff as base
from sia.tests.test_workflow import IMPL, REV, call, kernel

PARAGRAPH = (
    "This Order changes the Kernel. At handoff the Kernel runs its static gate and replies with what fails and the "
    "command to run it yourself; fix each item and hand off again. Run only the tests you add, by name: python3 -m "
    "unittest tests.added.<module> for a new file in tests/added/, tests.test_x.Class.test_y for a new test in a "
    "changed file; the Kernel runs the rest outside your sandbox after approval. New tests in tests/added/ run again "
    "before the swap with no network, root, login or nested sandbox, and a skipped one counts as failed: do not "
    "depend on those.")
KL = {**base.ORDER, "labels": [{"name": "kernel-line"}, {"name": "p1"}]}
KL_BUG = {**base.ORDER, "labels": ["kernel-line", "bug"]}
REVIEW = [base.handoff(), base.COPY]
# One phrase from each rule the long instructions carried for these Orders.
OLD_RULES = ("这张单带 kernel-line 标签", "静态把关只收这些字符", "静态把关对新写或改动的每一行", "没有必跑的固定测试组",
             "换上前的检查环境", "内核不在自己的进程里加载或执行代码", "不另跑相关测试", "bin/test")
OLD_NAMES = ("KERNEL_LINE_TEST_RULE", "KERNEL_LINE_CHAR_RULE", "KERNEL_LINE_SHAPE_RULE", "KERNEL_LINE_EXTRA_RULE",
             "KERNEL_LINE_PUNCTUATION", "KERNEL_LINE_MAX_DIFF_LINES", "BUGFIX_STEP5_TAIL_KERNEL_LINE")
CHINESE = re.compile("[　-〿一-鿿＀-￯“”‘’—…]")


def prompt(*history, item=KL, **extra):
    return base.prompt(*history, item=item, **extra)


def instructions(text: str) -> str:
    """The prompt without the Order's own text and the one commit name the repository fixes."""
    return text.replace(base.TEXT, "").replace("基线", "")


class Builder(unittest.TestCase):
    def test_the_kickoff_is_the_ordinary_one_plus_the_paragraph(self):
        self.assertEqual(prompt(), base.BUILDER.replace("@@OPTIONAL@@", PARAGRAPH + "\n"))

    def test_either_way_of_writing_the_label_counts(self):
        for labels in (["kernel-line"], [{"name": "kernel-line"}], [{"name": "bug"}, {"name": "kernel-line"}]):
            self.assertIn(PARAGRAPH, prompt(item={**base.ORDER, "labels": labels}), labels)

    def test_a_bug_fix_order_gets_the_paragraph_and_then_the_repro_line(self):
        self.assertEqual(prompt(item=KL_BUG),
                         base.BUILDER.replace("@@OPTIONAL@@", PARAGRAPH + "\n" + base.BUILDER_REPRO))

    def test_orders_without_the_label_do_not_get_it(self):
        for item in (base.ORDER, base.BUG, None, {**base.ORDER, "labels": ["kernel-line-later"]}):
            self.assertNotIn("changes the Kernel", prompt(item=item))


class Reviewer(unittest.TestCase):
    def test_the_kickoff_gets_nothing_extra(self):
        self.assertEqual(prompt(*REVIEW),
                         base.REVIEWER.replace(base.REVIEWER_LESSONS, "").replace("@@OPTIONAL@@", ""))
        self.assertNotIn("Check command:", prompt(*REVIEW))

    def test_the_kickoff_omits_sia_lessons_references(self):
        p = prompt(*REVIEW)
        for ref in ("../impl/docs/agents/lessons.md", "copy/AGENTS.md", "./lessons.md",
                    "copy/docs/agents/lessons.md", "supplies the lessons to apply"):
            self.assertNotIn(ref, p)
        self.assertEqual(p, base.prompt(*REVIEW).replace(base.REVIEWER_LESSONS, ""))

    def test_a_re_review_and_a_bug_fix_review_get_nothing_extra_either(self):
        again = [*REVIEW, base.FAIL, base.handoff(step="fix"), base.COPY]
        self.assertEqual(prompt(*again),
                         base.prompt(*again, item=base.ORDER).replace(base.REVIEWER_LESSONS, ""))
        bug = [base.handoff(base.REPRO), base.COPY]
        self.assertEqual(prompt(*bug, item=KL_BUG),
                         base.prompt(*bug, item=base.BUG).replace(base.REVIEWER_LESSONS, ""))


class NothingOfTheLongInstructions(unittest.TestCase):
    def test_both_kickoffs_are_english(self):
        for p in (prompt(), prompt(*REVIEW), prompt(item=KL_BUG), prompt(base.handoff(base.REPRO), base.COPY, item=KL_BUG)):
            self.assertEqual(CHINESE.findall(instructions(p)), [])

    def test_no_deleted_rule_is_in_them(self):
        for p in (prompt(), prompt(*REVIEW), prompt(item=KL_BUG)):
            for phrase in OLD_RULES:
                self.assertNotIn(phrase, p)

    def test_the_rules_are_gone_from_the_module(self):
        for name in OLD_NAMES:
            self.assertFalse(hasattr(workflow, name), name)


class KernelReply(unittest.TestCase):
    REFUSED = kernel("review_copy", ok=False, data={"failed": ["tests/added/test_x.py:3 line too long"]},
                     output="static gate: 1 item failed")

    def test_a_refused_handoff_reaches_the_builder_through_kernel_reply(self):
        nxt = base.decide(base.handoff(), self.REFUSED, item=KL)["next"]
        self.assertEqual((nxt["role"], nxt["continue"]), (IMPL, True))
        self.assertEqual(nxt["prompt"], kickoff.kernel_reply(self.REFUSED["output"], self.REFUSED["data"]))
        self.assertEqual(nxt["prompt"], "Kernel reply: static gate: 1 item failed\n"
                         + json.dumps(self.REFUSED["data"]))
        self.assertNotIn("内核的答复", nxt["prompt"])

    def test_the_builder_hands_off_again_after_it(self):
        out = base.decide(base.handoff(), self.REFUSED, base.handoff(), item=KL)
        self.assertEqual(out["kernel"]["op"], "review_copy")

    def test_a_reply_to_another_request_is_relayed_the_same_way(self):
        refused = {"step": "amend", "kernel": "amend", "ok": False, "data": {"why": "no reason given"}, "output": "not sent"}
        asked = call(IMPL, {"amend": {"body": base.TEXT + " And more.", "reason": ""}})
        self.assertEqual(prompt(asked, refused), 'Kernel reply: not sent\n{"why": "no reason given"}')


class ResumedTurns(unittest.TestCase):
    def test_they_are_the_ordinary_short_turns(self):
        turns = ([*REVIEW, base.FAIL], [*REVIEW, base.passed()], [call(IMPL, {})],
                 [*REVIEW, base.passed(), call(IMPL, {"done": "done"})],
                 [*REVIEW, base.FAIL, call(IMPL, {"give_up": "cannot"}, step="fix")])
        for h in turns:
            self.assertEqual(prompt(*h), base.prompt(*h))
            self.assertEqual(CHINESE.findall(instructions(prompt(*h)).replace(base.FAIL["result"]["report"], "")), [])

    def test_the_change_note_is_the_english_one(self):
        self.assertEqual(base.decide(*REVIEW, base.passed(), item=KL)["next"]["role"], IMPL)
        nxt = base.decide(*REVIEW, base.passed(""), item=KL)["next"]
        self.assertEqual(nxt["role"], REV)
        self.assertEqual(nxt["prompt"], prompt(*REVIEW, base.passed(""), item=base.ORDER))
        self.assertIn("What changed", nxt["prompt"])

    def test_an_amend_gets_the_json_copy_back_like_any_order(self):
        body = base.TEXT.replace("prints a line", "prints two lines")
        sent = base.decide(call(IMPL, {"amend": {"body": body, "reason": "r"}}), item=KL)["kernel"]["body"]
        self.assertEqual(sent, body + "\n\n" + base.JSON_COPY + "\n")


class ProjectComesFirst(unittest.TestCase):
    """An Order that carries both a project and the label runs as the project's Order (ADR-0023, #611)."""

    def test_it_gets_the_project_lines_and_not_the_paragraph(self):
        for project in (base.PROJECT, base.EMPTY_PROJECT):
            for h in ([], REVIEW):
                self.assertEqual(prompt(*h, project=project), base.prompt(*h, project=project))
            self.assertIn("Check command: npm test", prompt(project=project))
            self.assertNotIn("changes the Kernel", prompt(project=project))


if __name__ == "__main__":
    unittest.main()
