"""GitHub drops out in the middle of a step: the decision maker is still asked each thing once.

Live a-0694: a picking round had put a question and two drafts in the inbox when GitHub dropped out at the third draft,
and the retry asked all three again. Live a-0300: the decision maker had approved a label, GitHub dropped out while the
Kernel carried it out, and the same request sent again was asked again.

Each step runs with GitHub up, then once for every call it makes to GitHub, with GitHub down from that call until the
step has failed. The outcome must be the same every time. A fake GitHub, no agent call.

Rerun: bin/test tests.test_ask_once
"""

from __future__ import annotations

import json
import unittest
from pathlib import Path
from unittest import mock

from kernel import decision, desks, github_channel, landing, ops, order_ops, order_queue, picking, runs, workflow_host
from kernel.github_channel import FakeGitHub
from kernel.limits import ConfigError
from kernel.supervisor import Kernel
from tests import test_picking
from tests.test_picking import CLI, order, picker


class Outage:
    """Between start and end, counts the calls to the fake GitHub and answers none from call down_from on (None: all)."""
    CALLS = ("create_issue", "get_issue", "list_issues", "edit_body", "add_label", "remove_label", "comment", "close")

    def __init__(self, case: unittest.TestCase) -> None:
        self.on, self.count, self.down_from = False, 0, None
        for name in self.CALLS:
            patch = mock.patch.object(FakeGitHub, name, self._counted(name, getattr(FakeGitHub, name)))
            patch.start()
            case.addCleanup(patch.stop)
        no_wait = mock.patch.object(github_channel, "READ_RETRY_DELAYS", (0,))
        no_wait.start()
        case.addCleanup(no_wait.stop)

    def _counted(self, name: str, real):
        def call(gh, *args, **kw):
            self.count += self.on
            if self.on and self.down_from and self.count >= self.down_from:
                raise ConfigError(f"GitHub operation did not succeed ({name}): EOF")
            return real(gh, *args, **kw)
        return call

    def start(self, down_from: int | None) -> None:
        self.on, self.count, self.down_from = True, 0, down_from

    def end(self) -> None:
        self.on = False


def start_round(home, k, drafts=(), notes: dict | None = None) -> dict:
    """A picking Run whose agent has just handed in these drafts and notes: the Kernel takes them next."""
    cfg, _ = k.config.startable(k)
    a = picking.maybe_start(k, cfg, desks.sia(k), workflow_host.decision_maker(k), set())
    zone = Path(a["workspace"]) / "review"
    for name, value in {**{f"orders/{i}.json": d for i, d in enumerate(drafts, 1)}, "notes.json": notes or {}}.items():
        (zone / name).parent.mkdir(exist_ok=True)
        (zone / name).write_text(json.dumps(value, ensure_ascii=False))
    a["history"].append({"step": "pick", "role": picking.ROLE, "ok": True})
    return a


def take_the_drafts(k, a: dict, outage: Outage) -> dict:
    """Take the round's drafts as kernel/step.py does, again after a failure, and end the round. Returns how it ended."""
    while "kernel" in (step := picking.next_step(k, a)[0]):
        a["history"].append(ops.perform(k, a, step["kernel"]))
        k.runs.save(a)
        outage.end()
    k.runs.end_segment(a, runs.Finished.succeeded(step["done"]["summary"]))
    return step["done"]


class Case(test_picking.Case):
    def asked(self) -> list[str]:
        """Everything put to the decision maker so far, answered or not."""
        f = self.home.kernel / "channel" / "inbox.json"
        return [i.get("question") or i["content"] for i in json.loads(f.read_text())["items"]] if f.exists() else []

    def same_outcome_wherever_github_drops_out(self, step) -> tuple:
        """step(outage, down_from) does the step to its end, trying again after a failure, and returns its outcome.
        Returns the outcome with GitHub up."""
        outage = Outage(self)

        def outcome(down_from: int | None):
            self.home.cleanup()
            self.home = test_picking.Home()
            self.addCleanup(self.home.cleanup)
            self.home.setup_picking(picker(), decision=CLI)
            return step(outage, down_from)
        usual = outcome(None)
        calls = outage.count
        self.assertGreater(calls, 2)
        for n in range(1, calls + 1):
            with self.subTest(down_from_call=n, of=calls):
                self.assertEqual(outcome(n), usual)
                self.assertIn(False, [e["ok"] for e in self.home.events("kernel_op")], "the outage failed no step")
        return usual


class PickingRound(Case):
    def test_a_question_and_every_draft_are_asked_once_and_an_answer_still_counts(self):
        def round_(outage: Outage, down_from: int | None):
            k = Kernel(self.home.path)
            a = start_round(self.home, k, (order("Add a --name option to hello"), order("Add a check for the sorting"),
                                           order("Tidy the help text")),
                            {"needs_kernel": [{"what": "a wider read-only list", "why": "to read the Run records"}]})
            outage.start(down_from)
            self.assertTrue(take_the_drafts(k, a, outage)["ok"])
            asked, dm = self.asked(), workflow_host.decision_maker(k)
            for i in dm.open_items():
                dm.reply(i["number"], "answer" if i["kind"] == "question" else "accept", "yes")
            picking.catch_up(k, desks.sia(k), dm)
            return asked, self.home.approved()

        asked, approved = self.same_outcome_wherever_github_drops_out(round_)
        self.assertEqual(len(asked), 4)
        self.assertIn("a wider read-only list", asked[0])
        self.assertEqual([text.split()[0] for text in asked[1:]], ["#1", "#2", "#3"])
        self.assertEqual(approved, {1, 2, 3})


class RequestsOfOrdinaryRuns(Case):
    """A Run's request that needs an approval: the Workflow sends it again as it was when the Kernel says it failed."""

    def run_on_an_order(self, k) -> tuple[dict, int, int]:
        """A Run at work on an approved Order, and a follow-up it filed: (the Run, the Order, the follow-up)."""
        desk, cfg = desks.sia(k), k.config.startable(k)[0]
        n = desk.gh.create_issue("the Order", "body")
        order_ops.approve_and_lock(desk, n, "approved", None)
        a = landing.start(k, f"#{n}", cfg, order_queue.take_next(desk))
        followup = desk.gh.create_issue("a follow-up", "body", labels=("needs-triage",))
        desk.items.set_source(followup, a["id"])
        return a, n, followup

    def send(self, k, a: dict, op: dict, reply: str = "accept") -> dict:
        """Carry op out as kernel/step.py does; the decision maker answers when the Run waits. Returns its entry."""
        dm = workflow_host.decision_maker(k)
        while True:
            try:
                a["history"].append(ops.perform(k, a, op))
                return a["history"][-1]
            except decision.Waiting:
                for i in dm.open_items(a["id"]):
                    dm.reply(i["number"], reply, "p2")
            finally:
                k.runs.save(a)

    def asked_once(self, request) -> None:
        """request(the Order, the follow-up): the op the Run sends."""
        def sent(outage: Outage, down_from: int | None):
            k = Kernel(self.home.path)
            a, n, followup = self.run_on_an_order(k)
            op = request(n, followup)
            outage.start(down_from)
            done = self.send(k, a, op)["ok"]
            outage.end()
            self.assertTrue(done or self.send(k, a, op)["ok"])
            return self.asked(), {x: (i["body"], i["labels"]) for x, i in self.home.issues().items()}, self.home.approved()

        self.assertEqual(len(self.same_outcome_wherever_github_drops_out(sent)[0]), 1)

    def test_a_label_the_decision_maker_approved(self):
        self.asked_once(lambda n, followup: {"op": "suggest_label", "issue": followup, "label": "ready-for-agent", "note": "small"})

    def test_a_change_to_a_locked_order(self):
        self.asked_once(lambda n, followup: {"op": "amend", "issue": n, "body": "new body", "reason": "it was wrong"})

    def test_orders_split_from_a_spec(self):
        self.asked_once(lambda n, followup: {"op": "submit_tickets", "parent": n, "tickets": [
            {"key": "a", "title": "first", "body": "do a"}, {"key": "b", "title": "second", "body": "do b", "blocked_by": ["a"]}]})

    def test_a_request_sent_again_after_a_no_is_a_new_request(self):
        self.home.setup_picking(picker(), decision=CLI)
        k = Kernel(self.home.path)
        a, n, _ = self.run_on_an_order(k)
        op = {"op": "amend", "issue": n, "body": "new body", "reason": "it was wrong"}
        self.assertFalse(self.send(k, a, op, reply="reject")["ok"])
        self.assertTrue(self.send(k, a, op)["ok"])
        self.assertEqual(len(self.asked()), 2)


if __name__ == "__main__":
    unittest.main()
