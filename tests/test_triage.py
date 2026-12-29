"""The triage agent (ADR-0022): off / shadow / on.

- off: as before; everything goes to the decision maker's inbox, and the triage agent takes no part;
- shadow: it first gives a decision, rules and a reason, shown beside that inbox item, and the decision maker still
  decides; the Kernel records whether they agree, and `sia triage` shows the agreement rate and disagreements;
- on: its decision takes effect directly, except the escalated kinds (categories the Kernel fixes, what it
  escalates, answers not in the form, Orders this Run did not file, answers past the cap, no decision rules); the
  decision maker can change it with `sia overrule`;
- the Kernel writes every decision as a comment on the Order; its usage is counted on this Run; it cannot write the
  work copy.

The fake triage agent answers in the Chinese form SIA's own part teaches today (the Kernel reads both).
Fake agents only. Rerun with one command: python3 -m unittest tests.test_triage -v
"""

from __future__ import annotations

import json
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from kernel.github_channel import FakeGitHub
from kernel.supervisor import Kernel
from tests.test_landing_rules import Case as LandingCase, reviewer_files_issue
from tests.test_parallel import impl_writes, reviewer_note

POLICY = ("# Decision maker's triage rules\n\n## Rules\n\n### A. Follow-ups come in two kinds\n\n"
          "### C. Merge the same place into the next one\n\n### G. A very small follow-up gets no Run of its own\n\n"
          "### L. Kinds that must go to a person\n")
ROLE = "# Triage agent role\n\nAnswer in three lines: Decision / Rules / Reason.\n"


def answers(decision: str = "批准", rules: str = "规则 A", reason: str = "范围小、验收清楚。") -> dict:
    text = "".join(f"{k}：{v}\n" for k, v in (("决定", decision), ("规则", rules), ("理由", reason)) if v)
    return {"turns": [{"write_files": {"answer.md": text}}]}


def suggests_ready(n: int, title: str = "Follow-up: make one hint clearer", note: str = "it can be done", issue: int = 2) -> dict:
    review = reviewer_files_issue(n, title)
    review["turns"].insert(2, {"result": {"suggest_label": {"issue": issue, "label": "ready-for-agent",
                                                             "note": note}}})
    return review


class Case(LandingCase):
    def triage(self, mode: str, behavior: dict | None, policy: str | None = POLICY, **spec) -> None:
        f = self.home.kernel / "config.json"
        cfg = json.loads(f.read_text())
        d = Path(tempfile.mkdtemp(prefix="sia-triage-docs-"))
        self.addCleanup(shutil.rmtree, d, True)
        (d / "role.md").write_text(ROLE)
        if policy is not None:
            (d / "policy.md").write_text(policy)
        cfg["decision_maker"] = {"kind": "cli", "triage": mode, "role": str(d / "role.md"),
                                 "policy": str(d / "policy.md"), "goal": str(d / "goal.md"), **spec}
        if behavior is not None:
            cfg["agent"]["behaviors"]["triage"] = behavior
        f.write_text(json.dumps(cfg, ensure_ascii=False))

    def follow_up(self, mode: str, behavior: dict | None, title: str = "Follow-up: make one hint clearer", **spec) -> None:
        self.home.setup({1: impl_writes({"sia/one.py": "X = 1\n"}), 2: impl_writes({"sia/two.py": "Y = 1\n"})},
                        reviewers={1: suggests_ready(1, title), 2: reviewer_note(2)}, parallel=2)
        self.triage(mode, behavior, **spec)
        self.approve(1)
        self.home.sia("serve", "--until-idle", timeout=300)

    def inbox(self) -> str:
        return self.home.sia("inbox").stdout

    def open_number(self) -> int:
        items = json.loads((self.home.kernel / "channel" / "inbox.json").read_text())["items"]
        return next(i["number"] for i in items if i["status"] == "open")

    def items(self) -> dict:
        return json.loads((self.home.kernel / "state" / "items.json").read_text())

    def triage_calls(self) -> list:
        return [c for a in self.home.attempts() for c in a["calls"] if c["role"] == "triage"]


class Off(Case):
    def test_off_is_todays_behaviour(self):
        self.follow_up("off", answers())
        self.assertEqual(self.home.attempts()[0]["status"], "waiting")
        self.assertNotIn("first opinion", self.inbox())
        self.assertEqual(self.triage_calls(), [])
        self.assertIn("SIA gives no first opinion now", self.home.sia("triage").stdout)


class Shadow(Case):
    def test_the_suggestion_sits_next_to_the_item_and_agreement_is_counted(self):
        self.follow_up("shadow", answers())
        a = self.home.attempts()[0]
        self.assertEqual(a["status"], "waiting")  # the decision maker still decides
        self.assertIn("\n│ SIA would say: 批准. 范围小、验收清楚。\n", self.inbox())
        [item] = json.loads(self.home.sia("inbox", "--json").stdout)["items"]
        self.assertEqual(item["order"], "#2")
        self.assertIn(f"\n│ {item['triage']}\n", self.inbox())
        self.assertIn("The Order, with its whole text:\n\n#2 ", item["text"])
        self.assertIn(item["text"], self.inbox())
        self.assertEqual(len(self.triage_calls()), 1)  # usage counted on this Run
        self.assertFalse((Path(a["workspace"]) / "impl" / "answer.md").exists())  # cannot write the work copy
        r = self.home.sia("accept", str(self.open_number()), "agreed, small and clear")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.serve()
        self.assertTrue(self.items()["2"]["approved"] or self.home.gh.get_issue(2)["state"] == "closed")
        # What the decision maker answered in the inbox is also written as a comment by the Kernel.
        comments = "\n".join(self.home.gh.get_issue(2)["comments"])
        self.assertIn("The decision maker's decision on \"label #2 ready-for-agent\": approved", comments)
        self.assertIn("Note: agreed, small and clear", comments)
        stats = self.home.sia("triage").stdout
        self.assertIn("1 agree with you (agreement 100%) and 0 do not", stats)

    def test_a_disagreement_is_listed(self):
        self.follow_up("shadow", answers())
        self.home.sia("reject", str(self.open_number()), "wait for now")
        stats = self.home.sia("triage").stdout
        self.assertIn("1 do not", stats)
        self.assertIn("#2 SIA: 批准 (规则 A); you: reject (wait for now)", stats)

    def test_a_question_gets_a_suggestion_and_the_answers_are_shown_side_by_side(self):
        self.home.setup({1: impl_writes({"sia/one.py": "X = 1\n"}, ask="Should the new function get a comment?")}, parallel=2)
        self.triage("shadow", answers(decision="add one short comment line", rules="规则 G", reason="a small thing"))
        self.approve(1)
        self.home.sia("serve", "--until-idle", timeout=300)
        self.assertIn("\n│ SIA would say: add one short comment line. A small thing\n", self.inbox())
        self.home.sia("answer", str(self.open_number()), "not needed")
        self.serve()
        self.assertEqual(self.home.attempts()[0]["status"], "succeeded")
        self.assertIn("SIA: add one short comment line; you: not needed", self.home.sia("triage").stdout)
        self.assertIn("Note: not needed", "\n".join(self.home.gh.get_issue(1)["comments"]))


class On(Case):
    def test_its_approval_takes_effect_leaves_a_trace_and_can_be_overruled(self):
        self.follow_up("on", answers(), )
        by_item = {a["item"]["number"]: a for a in self.home.attempts()}
        self.assertEqual(by_item[1]["status"], "succeeded")
        self.assertIn(2, by_item)  # no waiting for a person: after approval it still waits for the source to be swapped in (#100), then it is done
        ev = self.home.events()
        installed = next(i for i, e in enumerate(ev) if e["event"] == "version_installed")
        started = next(i for i, e in enumerate(ev) if e["event"] == "attempt_started" and e.get("item") == 2)
        self.assertLess(installed, started)
        comments = "\n".join(self.home.gh.get_issue(2)["comments"])
        self.assertIn("SIA decided on \"label #2 ready-for-agent\" without asking the decision maker: 批准", comments)
        self.assertIn("Rules: 规则 A", comments)
        self.assertIn("[triage 1] #2 “批准”: “", self.inbox())

    def turned_down(self) -> None:
        """The triage agent turns down #2, a follow-up of Run 1."""
        self.home.setup({1: impl_writes({"sia/one.py": "X = 1\n"})},
                        reviewers={1: suggests_ready(1)}, parallel=2)
        self.triage("on", answers(decision="不批准并攒着（等 #1）", rules="规则 A、规则 G", reason="too small"))
        self.approve(1)
        self.serve()

    def test_overrule(self):
        self.turned_down()
        self.assertFalse(self.items().get("2", {}).get("approved"))
        r = self.home.sia("overrule", "1", "this one is needed now")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertTrue(self.items()["2"]["approved"])
        self.assertIn("The decision maker overruled SIA, which had not approved this Order: it is approved now.", "\n".join(self.home.gh.get_issue(2)["comments"]))
        self.assertNotEqual(self.home.sia("overrule", "1", "change again").returncode, 0)

    def test_a_hold_while_an_overrule_looks_at_github_is_the_later_word(self):
        self.turned_down()
        get, waits = FakeGitHub.get_issue, [2]

        def held_first(gh, n):
            issue = get(gh, n)
            if waits:
                self.assertEqual(self.home.sia("order", "hold", str(waits.pop())).returncode, 0)
            return issue
        with mock.patch.object(FakeGitHub, "get_issue", held_first):
            code, out = Kernel(self.home.path).overrule(1, "this one is needed now")
        self.assertEqual((code, waits), (2, []), out)
        self.assertIn("took #2 back after that yes", out)
        self.assertFalse(self.items()["2"]["approved"])

    def test_close_closes_the_issue(self):
        self.home.setup({1: impl_writes({"sia/one.py": "X = 1\n"})},
                        reviewers={1: suggests_ready(1)}, parallel=2)
        self.triage("on", answers(decision="不批准并关掉", rules="规则 A、规则 G", reason="only wording"))
        self.approve(1)
        self.serve()
        self.assertEqual(self.home.gh.get_issue(2)["state"], "closed")

    def test_it_answers_a_question_directly(self):
        self.home.setup({1: impl_writes({"sia/one.py": "X = 1\n"}, ask="Should the new function get a comment?")}, parallel=2)
        self.triage("on", answers(decision="add one short comment line", rules="规则 G", reason="a small thing"))
        self.approve(1)
        self.serve()
        a = self.home.attempts()[0]
        self.assertEqual(a["status"], "succeeded", a["reason"])
        self.assertIn("add one short comment line", json.dumps(a["answers"], ensure_ascii=False))


class Materials(Case):
    def test_the_kernel_hands_in_the_facts(self):
        """Rehearsal (docs/research/triage-rehearsal.md): the title alone gets only half right; the Kernel must hand
        in all the material."""
        self.home.setup({1: impl_writes({"sia/one.py": "X = 1\n"})},
                        reviewers={1: suggests_ready(1, note="the source is swapped in; it can be done", issue=3)}, parallel=2)
        self.triage("shadow", answers())
        self.approve(1)
        other = self.home.gh.create_issue("another queued Order", "body")  # #2; the reviewer's follow-up is #3
        self.serve_until_idle()
        rec = json.loads((self.home.kernel / "channel" / "triage.json").read_text())["items"][0]
        m = rec["matter"]
        for part in ("Kind of matter: approve or not", "Body of #3", "The reviewer's suggestion as written:\nthe source "
                     "is swapped in; it can be done", "Source Run: Run 1 (a-0001), in progress (not landed yet)",
                     "Open Orders (number, title, state):", f"#{other} another queued Order (",
                     "Follow-ups the same source Run filed before:", "what the suggestion says about its source"):
            self.assertIn(part, m)

    def test_the_runs_in_progress_and_their_items_are_handed_in(self):
        """A real run: the triage agent said it cannot see the list of Orders in progress. The Kernel hands it in from
        its own records, even when GitHub cannot be reached."""
        self.home.setup({1: impl_writes({"sia/one.py": "X = 1\n"})},
                        reviewers={1: suggests_ready(1, issue=2)}, parallel=2)
        self.triage("shadow", answers())
        self.approve(1)
        self.serve_until_idle()
        m = json.loads((self.home.kernel / "channel" / "triage.json").read_text())["items"][0]["matter"]
        self.assertIn("Runs in progress (not ended, from the Kernel's records):", m)
        self.assertIn("- Run 1 (a-0001): on Order #1", m)

    def serve_until_idle(self):
        self.home.sia("serve", "--until-idle", timeout=300)


class MergeAndMissing(Case):
    def test_merge_into_an_open_item(self):
        self.home.setup({1: impl_writes({"sia/one.py": "X = 1\n"})},
                        reviewers={1: suggests_ready(1, issue=3)}, parallel=2)
        self.triage("on", answers(decision="并入 #2", rules="规则 C", reason="the same place"))
        self.approve(1)
        target = self.home.gh.create_issue("the target Order", "the original body")  # #2; the reviewer's follow-up is #3
        self.serve()
        self.assertIn("Merged from #3", self.home.gh.get_issue(target)["body"])
        self.assertIn("the original body", self.home.gh.get_issue(target)["body"])
        self.assertEqual(self.home.gh.get_issue(3)["state"], "closed")

    def test_merge_into_an_unknown_item_goes_to_a_person(self):
        self.follow_up("on", answers(decision="并入 #99", rules="规则 C", reason="the same place"))
        self.assertEqual(self.home.attempts()[0]["status"], "waiting")
        self.assertIn("#99, to merge into, is not in the list of Orders not closed", self.inbox())

    def test_missing_material_is_counted_apart(self):
        self.follow_up("shadow", answers(decision="缺材料：#2 的验收条件", rules="规则 A", reason="the body does not say"))
        self.assertRegex(self.inbox(), r"\n│ SIA leaves this one to you\. It would need this to decide: #2 [^.]+\. The body does not say\n")
        self.home.sia("reject", str(self.open_number()), "not now")
        stats = self.home.sia("triage").stdout
        self.assertIn("SIA left 0 to you, lacked something to decide 1", stats)  # the approval kind
        self.assertIn("#2 的验收条件", stats)


class OnStillGoesToAPerson(Case):
    def held(self, behavior, title: str = "Follow-up: make one hint clearer", **spec) -> str:
        self.follow_up("on", behavior, title, **spec)
        a = self.home.attempts()[0]
        self.assertEqual(a["status"], "waiting", a["reason"])
        return self.inbox()

    def test_when_it_hands_over(self):
        self.assertIn("\n│ SIA leaves this one to you. Unsure (a)\n",
                      self.held(answers(decision="上交给人", rules="规则 L", reason="unsure (a)")))

    def test_kernel_matters_by_the_title(self):
        self.assertIn(" (touches a Kernel change; a person decides this kind)", self.held(answers(), "后续：放宽内核的时长上限"))

    def test_kernel_files_named_in_the_suggestion(self):
        self.home.setup({1: impl_writes({"sia/one.py": "X = 1\n"}), 2: impl_writes({"sia/two.py": "Y = 1\n"})},
                        reviewers={1: suggests_ready(1, note="touches one place in kernel/workflow_host.py"),
                                   2: reviewer_note(2)}, parallel=2)
        self.triage("on", answers())
        self.approve(1)
        self.home.sia("serve", "--until-idle", timeout=300)
        self.assertEqual(self.home.attempts()[0]["status"], "waiting")
        self.assertIn("changes Kernel files (kernel/workflow_host.py)", self.inbox())

    def test_a_missing_reason(self):
        self.assertIn("not in the fixed three-line form", self.held(answers(reason="")))

    def test_a_rule_that_does_not_exist(self):
        self.assertIn("rules that are not in the decision rules: Z", self.held(answers(rules="规则 Z")))

    def test_without_a_policy(self):
        self.assertIn("lacks the role doc or the decision rules", self.held(answers(), policy=None))

    def test_the_per_run_cap(self):
        self.assertIn("the cap", self.held(answers(), max_per_run=0))
        self.assertEqual(self.triage_calls(), [])


class PerCategory(Case):
    def triage_split(self, labels: str, questions: str, behavior: dict) -> None:
        self.triage("off", behavior)
        f = self.home.kernel / "config.json"
        cfg = json.loads(f.read_text())
        cfg["decision_maker"]["triage"] = {"labels": labels, "questions": questions}
        f.write_text(json.dumps(cfg, ensure_ascii=False))

    def test_labels_on_questions_off(self):
        self.home.setup({1: impl_writes({"sia/one.py": "X = 1\n"}, ask="Should the new function get a comment?")},
                        reviewers={1: suggests_ready(1)}, parallel=2)
        self.triage_split("on", "off", answers())
        self.approve(1)
        self.home.sia("serve", "--until-idle", timeout=300)
        self.assertNotIn("SIA would say", self.inbox())  # questions still go straight to a person
        self.assertEqual(self.triage_calls(), [])
        self.home.sia("answer", str(self.open_number()), "not needed")
        self.serve()
        self.assertEqual(len(self.triage_calls()), 1)  # it decided the approval
        rec = json.loads((self.home.kernel / "channel" / "triage.json").read_text())["items"][0]
        self.assertEqual((rec["kind"], rec["final"]["by"], rec["final"]["decision"]), ("approval", "triage", "approve"))
        self.assertIn(2, {(a.get("item") or {}).get("number") for a in self.home.attempts()})

    def test_stats_are_split_and_questions_get_the_source_state(self):
        self.home.setup({1: impl_writes({"sia/one.py": "X = 1\n"}, ask="Should the new function get a comment?")}, parallel=2)
        self.triage_split("off", "shadow", answers(decision="缺材料：#1 的来源 Run 状态", rules="规则 A", reason="x"))
        self.approve(1)
        self.home.sia("serve", "--until-idle", timeout=300)
        rec = json.loads((self.home.kernel / "channel" / "triage.json").read_text())["items"][0]
        self.assertIn("Source Run: #1 is no Run's follow-up", rec["matter"])
        self.assertIn("Prerequisites (blocked_by): none.", rec["matter"])
        stats = self.home.sia("triage").stdout
        self.assertIn('Follow-up Orders (labels is "off": SIA says nothing, and you decide):\n- None handled yet.', stats)
        self.assertIn('Questions in the middle of a Run (questions is "shadow": SIA says what it would decide, and you decide)', stats)
        self.assertIn("lacked something to decide 1", stats)


class TonightsObservations(Case):
    """Observations after the real run of seed-launch-13: the Kernel's note reaches the triage agent, word screen hits
    keep samples, and comparisons can be corrected."""

    def test_the_kernel_reminder_is_handed_to_the_triage_agent(self):
        review = suggests_ready(1)
        review["turns"][1]["result"]["file_issue"]["body"] = ("Acceptance: change status in kernel/supervisor.py, and "
                                                              "update docs/adr/0022 to match.")
        self.home.setup({1: impl_writes({"sia/one.py": "X = 1\n"})}, reviewers={1: review}, parallel=2)
        self.triage("shadow", answers())
        self.approve(1)
        self.home.sia("serve", "--until-idle", timeout=300)
        rec = json.loads((self.home.kernel / "channel" / "triage.json").read_text())["items"][0]
        self.assertIn("Kernel note: the body asks to change protected paths (kernel/supervisor.py)", rec["matter"])
        self.assertIn("SIA's instances can neither change nor read these", rec["matter"])

    def test_each_literal_hit_keeps_the_word_and_its_sentence(self):
        self.follow_up("on", answers(), "后续：放宽内核的时长上限。别的不动")
        rec = json.loads((self.home.kernel / "channel" / "triage.json").read_text())["items"][0]
        self.assertEqual([(h["category"], h["word"]) for h in rec["screen_hits"]], [("kernel", "内核"), ("limits", "放宽")])
        self.assertEqual(rec["screen_hits"][0]["sentence"], "后续：放宽内核的时长上限。")
        stats = self.home.sia("triage").stdout
        self.assertIn("Word screen hits (1 in all", stats)
        self.assertIn("\"内核\" (kernel): 后续：放宽内核的时长上限。", stats)

    def test_the_decision_maker_can_correct_a_comparison(self):
        self.follow_up("shadow", answers())
        self.home.sia("reject", str(self.open_number()), "open a replacement Order")
        self.assertIn("1 do not", self.home.sia("triage").stdout)
        r = self.home.sia("triage-note", "1", "agree", "I opened a replacement Order; the decision is the same really")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        stats = self.home.sia("triage").stdout
        self.assertIn("1 agree with you (agreement 100%) (1 of them corrected by you)", stats)
        self.assertIn("[triage 1] now recorded as agreeing (it was recorded as not agreeing): I opened a replacement Order", stats)
        self.assertNotEqual(self.home.sia("triage-note", "9", "agree", "x").returncode, 0)
        self.assertNotEqual(self.home.sia("triage-note", "1", "disagree").returncode, 0)  # no reason written


class Config(unittest.TestCase):
    def test_a_wrong_mode_is_refused_plainly(self):
        from kernel import decision
        from kernel.limits import ConfigError
        with self.assertRaises(ConfigError) as e:
            decision.from_config({"decision_maker": {"kind": "cli", "triage": "yes"}}, Path("/tmp"))
        self.assertIn("shadow", str(e.exception))
        with self.assertRaises(ConfigError):
            decision.from_config({"decision_maker": {"kind": "cli", "triage": {"labels": "maybe"}}}, Path("/tmp"))
        decision.from_config({"decision_maker": {"kind": "cli", "triage": {"labels": "shadow"}}}, Path("/tmp"))


class AnswerFailsSafe(unittest.TestCase):
    """The kickoff invites English answers, so the reading only ever moves toward a person: decision lines that
    differ, or rule L anywhere in the rules however the letters are listed, go to a person; nothing refused before
    is read now."""

    policy = "### A. one\n### C. two\n### H. ask\n### L. people\n"

    def parse(self, text: str, kind: str = "approval") -> tuple[dict | None, str]:
        from kernel import triage
        return triage.parse_answer(text, kind, self.policy)

    def chinese(self, decision: str, rules: str) -> str:
        """The answer in the Chinese form triage-role.md teaches, built from the parser's own words."""
        from kernel import triage
        word, rule, reason = triage.FIELDS
        return f"{word}\uff1a{decision}\n{rule}\uff1a{rules}\n{reason}\uff1ar"

    def test_rule_l_listed_without_the_rule_word_escalates(self):
        from kernel import triage
        rule = list(triage.FIELDS)[1]
        approve = triage.DECISIONS["approve"][0]
        for text in ("Decision: approve\nRules: rule A, L\nReason: r", "Decision: approve\nRules: rule A and L\nReason: r",
                     "Decision: approve\nRules: rule A\nRules: rule L\nReason: r",
                     self.chinese(approve, f"{rule} A\u3001L"), self.chinese(approve, f"{rule}A\u548cL")):
            with self.subTest(text):
                self.assertEqual(self.parse(text)[0]["decision"], "escalate")

    def test_decision_lines_that_differ_go_to_a_person(self):
        from kernel import triage
        approve = triage.DECISIONS["approve"][0]
        for text, kind in (("Decision: approve\nRules: rule A\nReason: r\nDecision: escalate", "approval"),
                           (self.chinese(approve, "rule A") + "\nDecision: reject and close", "approval"),
                           ("Decision: use B\nDecision: use A\nRules: rule H\nReason: r", "question")):
            with self.subTest(text):
                d, problem = self.parse(text, kind)
                self.assertEqual((d["decision"], problem), ("escalate", ""))
                self.assertIn("different decision lines", d["note"])
        d, _ = self.parse("Decision: approve\nDecision:  approve\nRules: rule A\nReason: r")
        self.assertEqual(d["decision"], "approve", "the same decision written twice is one decision")

    def test_what_was_refused_before_is_still_refused(self):
        for text in ("Decision: approve\nRules: A, C\nReason: r", "Decision: approve\nRules: rule A, Q\nReason: r",
                     "Decision: approve\nRules: none\nReason: r"):
            with self.subTest(text):
                self.assertIsNone(self.parse(text)[0])


if __name__ == "__main__":
    unittest.main()
