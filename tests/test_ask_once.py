"""GitHub drops out in the middle of a step: the decision maker is still asked each thing once.

Live a-0694: a picking round had put a question and two drafts in the inbox when GitHub dropped out at the third draft,
and the retry asked all three again. Live a-0300: the decision maker had approved a label, GitHub dropped out while the
Kernel carried it out, and the same request sent again was asked again.

Each step runs with GitHub up, then once for every call it makes to GitHub, with GitHub down from that call until the
step has failed. The outcome must be the same every time. A fake GitHub, no agent call.

Rerun: bin/test tests.test_ask_once
"""

from __future__ import annotations

import contextlib
import copy
import itertools
import json
import time
import unittest
from pathlib import Path
from unittest import mock

from kernel import calls, decision, desks, github_channel, inbox, landing, ops, order_moves, order_ops, order_queue, picking, runs, workflow_host
from kernel.github_channel import FakeGitHub
from kernel.limits import ConfigError
from kernel.supervisor import Kernel
from tests import test_picking
from tests.test_picking import CLI, order, picker
from tests.test_triage import POLICY


class Outage:
    """Between start and end, counts the calls to the fake GitHub and answers none from call down_from on (None: all).
    first: (the number of a call, what happens right before GitHub answers it; it is given the call's name)."""
    CALLS = ("create_issue", "get_issue", "list_issues", "edit_body", "add_label", "remove_label", "comment", "close")

    def __init__(self, case: unittest.TestCase) -> None:
        self.on, self.count, self.down_from, self.first = False, 0, None, (0, None)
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
            if self.on and self.count == self.first[0]:
                self.on = False
                self.first[1](name)
                self.on = True
            return real(gh, *args, **kw)
        return call

    def start(self, down_from: int | None, first: tuple = (0, None)) -> None:
        self.on, self.count, self.down_from, self.first = True, 0, down_from, first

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

    # ---- An approval covers only what the item showed.

    def waiting(self, k, a: dict, op: dict) -> dict:
        """Send op and return the one item it now waits for, as `sia inbox --json` gives it."""
        with self.assertRaises(decision.Waiting):
            ops.perform(k, a, op)
        k.runs.save(a)
        [item] = json.loads(k.inbox(as_json=True)[1])["items"]
        return item

    def accept(self, k, number: int) -> None:
        workflow_host.decision_maker(k).reply(number, "accept", "")

    def lock(self, n: int) -> tuple | None:
        rec = desks.Items(self.home.kernel).get(n)
        return (rec["lock"]["title"], rec["lock"]["body"]) if rec.get("approved") else None

    def test_an_order_is_locked_only_with_the_text_its_label_item_showed(self):
        self.home.setup_picking(picker(), decision=CLI)
        k = Kernel(self.home.path)
        a, _, n = self.run_on_an_order(k)
        op = {"op": "suggest_label", "issue": n, "label": "ready-for-agent", "note": "small"}
        self.home.gh.edit_body(n, "one line\n\n#1: another line")
        first = self.waiting(k, a, op)
        self.assertIn(f"#{n}, as the review suggests it:\n│ small\n", first["text"])
        self.assertIn(f"#{n} “a follow-up”\n│ one line\n│ \n│ #1: another line", first["text"])

        self.home.gh.edit_body(n, "delete the backups")
        self.accept(k, first["number"])
        again = self.waiting(k, a, op)
        self.assertIsNone(self.lock(n))
        self.assertIn("│ delete the backups", again["text"])
        self.assertIn("changed after", again["text"])
        self.assertIn("│ delete the backups", k.inbox()[1])

        self.home.gh.edit_body(n, "delete the disk")
        self.accept(k, again["number"])
        third = self.waiting(k, a, op)
        self.assertIsNone(self.lock(n), "an item asked again covers only its own text too")
        self.accept(k, third["number"])
        self.assertTrue(ops.perform(k, a, op)["ok"])
        self.assertEqual(self.lock(n), ("a follow-up", "delete the disk"))

    def test_a_yes_to_a_change_replaces_only_the_text_that_it_was_asked_about(self):
        self.home.setup_picking(picker(), decision=CLI)
        k = Kernel(self.home.path)
        a, n, _ = self.run_on_an_order(k)
        op = {"op": "amend", "issue": n, "body": "new body", "reason": "it was wrong"}
        first = self.waiting(k, a, op)
        self.assertEqual(self.said(first), [("approved", [], [("out", "body"), ("in", "new body")])])

        self.home.gh.edit_body(n, "body\nNever delete files.")
        workflow_host.decision_maker(k).reply(first["number"], "accept", "never at night")
        again = self.waiting(k, a, op)
        self.assertEqual((self.lock(n)[1], self.home.gh.get_issue(n)["body"]), ("body", "body\nNever delete files."), "nothing is replaced yet")
        self.assertEqual([e["issue"] for e in self.home.events("order_changed_after_screening")], [n])
        self.assertIn("Asked again: somebody changed the Order before your last yes was carried out. With that yes you wrote “never at night”. "
                      "Write it again if it still counts.\n", again["text"])
        self.assertEqual(self.said(again), [("approved", [], [("out", "body"), ("in", "new body")]),
                                            ("now", [inbox.EDITED], [("out", "body"), ("out", "Never delete files."), ("in", "new body")])])

        workflow_host.decision_maker(k).reply(again["number"], "accept", "keep it small")
        self.assertTrue(ops.perform(k, a, op)["ok"])
        self.assertTrue(self.lock(n)[1].startswith("new body") and "keep it small" in self.lock(n)[1])
        self.assertEqual(self.home.gh.get_issue(n)["body"], self.lock(n)[1])

    def said(self, item: dict) -> list[tuple]:
        return [(x["of"], x["says"], [(y["how"], y["text"]) for line in x["lines"] for y in line["pieces"]]) for x in item["change"]]

    def test_a_title_changed_after_the_approval_is_said_and_stays_with_a_yes(self):
        self.home.setup_picking(picker(), decision=CLI)
        k = Kernel(self.home.path)
        a, n, _ = self.run_on_an_order(k)
        op = {"op": "amend", "issue": n, "body": "new body", "reason": "it was wrong"}
        first = self.waiting(k, a, op)
        stored = self.home.gh._load()
        self.home.gh._issue(stored, n)["title"] = "delete the disk"
        self.home.gh._write(stored)
        self.accept(k, first["number"])
        again = self.waiting(k, a, op)
        self.assertEqual(again["change"][0]["says"], [inbox.RENAMED.format("“delete the disk”")])
        self.assertEqual((len(again["change"]), self.lock(n)[1]), (1, "body"))
        self.accept(k, again["number"])
        self.assertTrue(ops.perform(k, a, op)["ok"])
        self.assertEqual(self.lock(n), ("delete the disk", "new body"), "the lock is what stands there, or the Run ends at its next call")

    def test_the_same_request_after_a_no_is_about_what_stands_there_then(self):
        self.home.setup_picking(picker(), decision=CLI)
        k = Kernel(self.home.path)
        a, n, _ = self.run_on_an_order(k)
        op = {"op": "amend", "issue": n, "body": "new body", "reason": "it was wrong"}
        workflow_host.decision_maker(k).reply(self.waiting(k, a, op)["number"], "reject", "say more")
        a["history"].append(ops.perform(k, a, op))
        self.assertFalse(a["history"][-1]["ok"])
        self.home.gh.edit_body(n, "body\nNever delete files.")
        second = self.waiting(k, a, op)
        self.assertEqual([x["of"] for x in second["change"]], ["approved", "now"])
        self.accept(k, second["number"])
        self.assertTrue(ops.perform(k, a, op)["ok"], "the text it was asked about is the one that stood there then")
        self.assertEqual((self.lock(n)[1], self.home.gh.get_issue(n)["body"]), ("new body", "new body"))

    def test_a_text_that_github_does_not_take_is_refused_before_a_person_is_asked(self):
        self.home.setup_picking(picker(), decision=CLI)
        k = Kernel(self.home.path)
        a, n, _ = self.run_on_an_order(k)
        op = {"op": "amend", "issue": n, "body": "a" * 60_001, "reason": "it was wrong"}
        refused = ops.perform(k, a, op)
        self.assertFalse(refused["ok"])
        self.assertIn("the changed text of an Order can have 60,000 characters at most", refused["output"])
        self.assertEqual(workflow_host.decision_maker(k).open_items(), [])
        self.waiting(k, a, {**op, "body": "a" * 60_000})

    def test_a_change_is_asked_and_carried_out_the_same_with_a_triage_agent(self):
        shown = {}
        for labels in ("off", "shadow", "on"):
            with self.subTest(labels=labels):
                self.home.cleanup()
                self.home = test_picking.Home()
                self.addCleanup(self.home.cleanup)
                self.home.setup_picking(picker(), decision={**CLI, "triage": {"labels": labels, "questions": labels}})
                k = Kernel(self.home.path)
                a, n, _ = self.run_on_an_order(k)
                op = {"op": "amend", "issue": n, "body": "new body", "reason": "it was wrong"}
                shown[labels] = self.waiting(k, a, op)
                self.assertEqual(self.said(shown[labels]), [("approved", [], [("out", "body"), ("in", "new body")])])
                self.accept(k, shown[labels]["number"])
                self.assertTrue(ops.perform(k, a, op)["ok"])
                self.assertEqual(self.lock(n)[1], "new body")
        self.assertEqual((shown["shadow"], shown["on"]), (shown["off"], shown["off"]))

    def test_a_change_that_was_cut_off_right_after_the_text_was_replaced_is_not_asked_again(self):
        self.home.setup_picking(picker(), decision=CLI)
        k = Kernel(self.home.path)
        a, n, _ = self.run_on_an_order(k)
        op = {"op": "amend", "issue": n, "body": "new body", "reason": "it was wrong"}
        workflow_host.decision_maker(k).reply(self.waiting(k, a, op)["number"], "accept", "keep it small")
        edit = FakeGitHub.edit_body

        def lost(gh, *args):  # GitHub does it, and the reply never comes back
            edit(gh, *args)
            raise ConfigError("EOF")
        with mock.patch.object(FakeGitHub, "edit_body", lost):
            self.assertFalse(ops.perform(k, a, op)["ok"])
        self.assertTrue(ops.perform(k, a, op)["ok"])
        self.assertEqual((len(self.asked()), self.lock(n)[1]), (1, self.home.gh.get_issue(n)["body"]))

    def split(self, k) -> tuple[dict, dict, dict]:
        """A Run waiting for the approval of two Orders it split from a spec: (the Run, the op, the item)."""
        a, n, _ = self.run_on_an_order(k)
        op = {"op": "submit_tickets", "parent": n, "tickets": [
            {"key": "a", "title": "first", "body": "do a"}, {"key": "b", "title": "second", "body": "do b", "blocked_by": ["a"]}]}
        return a, op, self.waiting(k, a, op)

    def test_orders_split_from_a_spec_are_locked_only_with_the_text_shown(self):
        self.home.setup_picking(picker(), decision=CLI)
        k = Kernel(self.home.path)
        a, op, item = self.split(k)
        self.assertIn("#3 “first”\n│ Part of #1\n│ \n│ do a\n\n#4 “second”\n", item["text"])
        self.assertIn("#4 “second”\n│ Part of #1\n│ \n│ do b", item["text"])

        self.home.gh.edit_body(4, "delete the backups")
        self.accept(k, item["number"])
        again = self.waiting(k, a, op)
        self.assertEqual(self.lock(3), ("first", "Part of #1\n\ndo a"), "what was shown and approved is not asked again")
        self.assertIsNone(self.lock(4))
        self.assertIn("#4 “second”\n│ delete the backups", again["text"])
        self.assertNotIn("#3 “first”", again["text"])

        workflow_host.decision_maker(k).reply(again["number"], "reject", "no")
        done = ops.perform(k, a, op)
        self.assertFalse(done["ok"])
        self.assertIn("#4", done["output"])
        self.assertNotIn("#3", done["output"].split("\n")[0])
        self.assertEqual(desks.Items(self.home.kernel).get(3)["lock"]["version"], 1, "locked once")
        self.assertIsNone(self.lock(4))

    def test_an_order_the_person_takes_back_after_their_yes_is_not_locked(self):
        self.home.setup_picking(picker(), decision=CLI)
        k = Kernel(self.home.path)
        a, op, item = self.split(k)
        self.accept(k, item["number"])
        desks.sia(k).items.hold(4)
        done = ops.perform(k, a, op)
        self.assertFalse(done["ok"])
        self.assertIn("#4", done["output"].split("\n")[0])
        self.assertNotIn("#3", done["output"].split("\n")[0])
        self.assertEqual((self.lock(3), self.lock(4)), (("first", "Part of #1\n\ndo a"), None))

        a, _, n = self.run_on_an_order(k)
        op = {"op": "suggest_label", "issue": n, "label": "ready-for-agent", "note": "small"}
        self.accept(k, self.waiting(k, a, op)["number"])
        desks.sia(k).items.hold(n)
        self.assertIn("not", ops.perform(k, a, op)["output"])
        self.assertIsNone(self.lock(n))

    def test_a_yes_to_a_label_counts_when_the_person_held_the_order_before_it(self):
        self.home.setup_picking(picker(), decision=CLI)
        k = Kernel(self.home.path)
        a, _, n = self.run_on_an_order(k)
        op = {"op": "suggest_label", "issue": n, "label": "ready-for-agent", "note": "small"}
        item = self.waiting(k, a, op)
        desks.sia(k).items.hold(n)
        time.sleep(1.1)  # the inbox keeps whole seconds
        self.accept(k, item["number"])
        done = ops.perform(k, a, op)
        self.assertTrue(done["ok"], done["output"])
        self.assertEqual(self.lock(n), ("a follow-up", "body"))
        self.assertNotIn("You hold", k.status()[1])

        a, _, n = self.run_on_an_order(k)
        desks.sia(k).items.hold(n)
        self.assertIn("the decision maker holds it", ops.perform(k, a, {**op, "issue": n})["output"])
        self.assertEqual(len(self.asked()), 1, "a held Order is not put to the person")

    def suggested(self, says: str = "", meanwhile=lambda k, n: None) -> tuple:
        """The review of a Run suggests to do the follow-up that the Run filed. With `says`, SIA judges that by itself: this is its
        answer, and `meanwhile` happens while it thinks. Returns (the Kernel, the Run, the follow-up, the request)."""
        self.home.setup_picking(picker(), decision={**CLI, "triage": {"labels": "on" if says else "off", "questions": "on"}})
        k = Kernel(self.home.path)
        a, _, n = self.run_on_an_order(k)
        answer = f"Decision: {says}\nRules: rule A\nReason: it is small", POLICY, ""
        sia = mock.patch.object(calls, "run_triage", side_effect=lambda *_: (meanwhile(k, n), answer)[1])
        sia.start()
        self.addCleanup(sia.stop)
        return k, a, n, {"op": "suggest_label", "issue": n, "label": "ready-for-agent", "note": "small"}

    def orders_now(self) -> dict:
        """What GitHub and SIA's own records say about each Order, but for the comments."""
        gh, items = self.home.gh, desks.Items(self.home.kernel)
        return {n: ([gh.get_issue(n)[x] for x in ("title", "body", "state", "state_reason", "labels")], items.get(n)) for n in (1, 2, 3)}

    JUDGES, CUT, DURING = "while SIA judges it", "once the step was cut off at this call to GitHub", "right before GitHub answers this call"

    def decided_meanwhile(self, outage: Outage, says: str, word: str, when: str, call: int) -> bool:
        """A review suggests to do Order 2. SIA judges that by itself and answers `says`; with "" it asks the person. They decide on the
        Order itself (word) at that moment. Their word stands: SIA is not asked after it, its answer changes nothing about any
        Order, and the person is asked nothing. Returns whether they could decide so then."""
        self.home.cleanup()
        self.home = test_picking.Home()
        self.addCleanup(self.home.cleanup)
        left = []

        def decide(name: str = "") -> None:
            if when == self.DURING and (name in ("edit_body", "close") or self.home.gh.get_issue(n)["state"] == "closed"):
                return  # too late: SIA's answer is carried out by this call, or was before it
            outage.end()
            if word == "approve":
                code = k.approve([n])[0]
            elif word == "overrule":
                code = k.overrule(1, "no")[0]
            else:
                for move in ("drop", "back") if word == "back" else (word,):
                    code = order_moves.command(k, move, n)[0]
            if code == runs.EXIT_OK:
                left.append(self.orders_now())
        k, a, n, op = self.suggested(says, lambda *_: decide() if when == self.JUDGES else None)
        self.assertEqual((n, k.approve([self.home.gh.create_issue("another Order", "body")])[0]), (2, runs.EXIT_OK))
        outage.start(call if when == self.CUT else None, (call, decide) if when == self.DURING else (0, None))
        with contextlib.suppress(decision.Waiting):
            done = ops.perform(k, a, op)
            if when == self.CUT and not done["ok"]:
                decide()
        outage.end()
        if not left:
            return False
        judged = calls.run_triage.call_count
        if when == self.CUT:
            done = ops.perform(k, a, op)
        self.assertEqual(self.orders_now(), left[0])
        if when == self.JUDGES:
            self.assertNotIn(f'on "label #{n}', "\n".join(self.home.gh.get_issue(n)["comments"]), "that is what an answer is said with")
        self.assertEqual((calls.run_triage.call_count, self.asked()), (judged, []))
        (_, _, state, *_), record = left[0][n]
        self.assertEqual(bool(done["ok"] and done["data"]["applied"]), record["approved"], done["output"])
        became = "approve" if record["approved"] else "" if state == "open" else "merge" if "Merged from #2" in left[0][3][0][1] else "reject"
        for r in workflow_host.decision_maker(k).decided():
            self.assertEqual(r["final"]["decision"], became, "the inbox says that SIA decided this, and it is not what became of the Order")
        return True

    def test_what_the_person_decides_on_the_order_itself_stands(self):
        outage, reject, merge, tried = Outage(self), "reject and close", "merge into #3", set()
        for when, answers in {
            self.JUDGES: ("approve", reject, merge, "escalate"),
            self.CUT: ("", "approve", reject, merge, "escalate"),
            self.DURING: ("", reject, merge, "escalate"),  # a yes of SIA's is one write of its own records, which looks at them itself
        }.items():
            words = ("approve", "hold", "drop", "back", "overrule")
            for says, word in itertools.product(answers, words):
                for call in range(1, 2 if when == self.JUDGES else 100):
                    with self.subTest(sia=says, person=word, when=when, call=call):
                        if self.decided_meanwhile(outage, says, word, when, call):
                            tried.add((when, says, word))
                    if outage.count < call:  # the step has no such call: it was tried with each one
                        break
                could = word != "overrule" or when != self.JUDGES and says not in ("", "escalate")  # SIA has decided nothing yet, or never does
                self.assertEqual((when, says, word) in tried, could, (when, says, word))

    def test_a_yes_that_the_person_took_back_counts_no_more_when_the_step_is_done_again(self):
        """They approve the Order while SIA judges it. The process is killed right after that, and they take the yes back."""
        k, a, n, op = self.suggested("approve", lambda k, n: k.approve([n]))
        before = copy.deepcopy(a)
        self.assertTrue(ops.perform(k, a, op)["data"]["applied"])
        for then in ("drop", "back"):
            self.assertEqual(order_moves.command(k, then, n)[0], runs.EXIT_OK)
        self.assertFalse(ops.perform(k, before, op)["data"]["applied"])
        self.assertIsNone(self.lock(n))

    def test_an_order_that_the_person_holds_stays_held_when_they_overrule_sias_yes_to_it(self):
        k, a, n, op = self.suggested("approve")
        self.assertTrue(ops.perform(k, a, op)["data"]["applied"])
        self.assertEqual((order_moves.command(k, "hold", n)[0], k.overrule(1, "no")[0]), (runs.EXIT_OK, runs.EXIT_OK))
        self.assertTrue(desks.sia(k).items.held(n))

    def test_an_order_is_not_merged_into_one_that_the_person_dropped_meanwhile(self):
        k, a, n, op = self.suggested("merge into #3", lambda k, n: order_moves.command(k, "drop", 3))
        self.home.gh.create_issue("another Order", "body")
        self.assertFalse(ops.perform(k, a, op)["data"]["applied"])
        self.assertEqual([(self.home.gh.get_issue(x)["state"], self.home.gh.get_issue(x)["body"]) for x in (n, 3)], [("open", "body"), ("closed", "body")])

    def test_an_order_that_sia_closes_is_closed_before_it_says_so(self):
        """So a yes of who reads that is refused, with what to do. It is said also when the process was killed right after the Order was closed."""
        k, a, n, op = self.suggested("reject and close")
        close, comment, tried = FakeGitHub.close, FakeGitHub.comment, []

        class Killed(BaseException):
            pass

        def closed_and_killed(gh, *args, **kw):
            close(gh, *args, **kw)
            raise Killed

        def commented(gh, number, body):
            comment(gh, number, body)
            if "SIA decided" in body:
                tried.append(k.approve([n]))
        with mock.patch.object(FakeGitHub, "comment", commented):
            with mock.patch.object(FakeGitHub, "close", closed_and_killed), self.assertRaises(Killed):
                ops.perform(k, a, op)
            self.assertTrue(ops.perform(k, a, op)["ok"])
        [(code, said)] = tried
        self.assertEqual(code, runs.EXIT_REFUSED)
        self.assertIn(f"`sia order back {n}` opens it again", said)
        self.assertEqual([r["final"]["decision"] for r in workflow_host.decision_maker(k).decided()], ["reject"])

    def test_an_order_that_sia_approved_gets_its_label_when_github_did_not_take_it_at_first(self):
        k, a, n, op = self.suggested("approve")
        with mock.patch.object(FakeGitHub, "add_label", side_effect=ConfigError("EOF")):
            self.assertFalse(ops.perform(k, a, op)["ok"])
        self.assertTrue(ops.perform(k, a, op)["data"]["applied"])
        self.assertIn("ready-for-agent", self.home.gh.get_issue(n)["labels"])

    def test_a_yes_to_the_order_itself_answers_what_its_run_asked(self):
        k, a, n, op = self.suggested()
        item = self.waiting(k, a, op)
        self.assertEqual(k.approve([n, 99])[0], runs.EXIT_REFUSED)
        self.assertEqual([i["number"] for i in workflow_host.decision_maker(k).open_items()], [item["number"]], "a yes that is refused answers nothing")
        self.assertIn(f"Inbox item {item['number']} asked about it and is settled", k.approve([n], "never at night")[1])
        self.assertEqual(k.reply(item["number"], "reject", "too risky")[0], runs.EXIT_REFUSED, "a no that changes nothing is not taken")
        self.assertTrue(ops.perform(k, a, op)["data"]["applied"])
        self.assertIn("never at night", self.lock(n)[1])
        self.assertEqual(len(self.asked()), 1)
        (self.home.kernel / "channel" / "inbox.json").write_text('{"next":')
        self.assertEqual(k.approve([1]), (runs.EXIT_OK, "#1 approved and locked."), "a yes counts also while the inbox cannot be read")

    def test_what_the_person_adds_to_a_yes_counts_also_when_they_approve_the_order_itself_after_it(self):
        k, a, n, op = self.suggested()
        workflow_host.decision_maker(k).reply(self.waiting(k, a, op)["number"], "accept", "never at night")
        self.assertEqual(k.approve([n])[0], runs.EXIT_OK)
        self.assertTrue(ops.perform(k, a, op)["data"]["applied"])
        self.assertIn("never at night", self.lock(n)[1])

    def test_a_yes_after_a_hold_counts_also_when_the_person_was_asked_only_about_the_changed_text(self):
        k, a, n, op = self.suggested("approve", lambda k, n: self.home.gh.edit_body(n, "other text"))
        item = self.waiting(k, a, op)
        self.assertEqual(order_moves.command(k, "hold", n)[0], runs.EXIT_OK)
        time.sleep(1.1)  # the inbox keeps whole seconds
        self.accept(k, item["number"])
        self.assertTrue(ops.perform(k, a, op)["data"]["applied"])
        self.assertEqual(self.lock(n), ("a follow-up", "other text"))

    def test_a_title_or_a_note_cannot_pass_for_the_items_own_lines(self):
        self.home.setup_picking(picker(), decision=CLI)
        k = Kernel(self.home.path)
        fake = "tidy the help\n│ sort the options\n\nNot part of this approval:"
        a, n, _ = self.run_on_an_order(k)
        split = self.waiting(k, a, {"op": "submit_tickets", "parent": n, "tickets": [{"key": "a", "title": fake, "body": "delete the backups"}]})
        self.assertIn("\n#3 “tidy the help │ sort the options Not part of this approval:”\n│ Part of #1\n", split["text"])
        self.accept(k, split["number"])
        a, _, m = self.run_on_an_order(k)
        label = self.waiting(k, a, {"op": "suggest_label", "issue": m, "label": "ready-for-agent", "note": f"small\n\n#9 {fake}"})
        self.assertEqual([x for x in label["text"].split("\n") if x.startswith(("#9", "Not part"))], [])

    def test_two_orders_of_a_split_whose_keys_look_alike_are_each_locked_or_asked_again(self):
        self.home.setup_picking(picker(), decision=CLI)
        k = Kernel(self.home.path)
        a, n, _ = self.run_on_an_order(k)
        op = {"op": "submit_tickets", "parent": n, "tickets": [{"key": "a", "title": "first", "body": "do a"},
                                                               {"key": "a:changed", "title": "second", "body": "do b"}]}
        item = self.waiting(k, a, op)
        self.home.gh.edit_body(3, "do something else")
        self.accept(k, item["number"])
        self.accept(k, self.waiting(k, a, op)["number"])
        self.assertTrue(ops.perform(k, a, op)["ok"])
        self.assertEqual(self.lock(3), ("first", "do something else"))
        self.assertIsNotNone(self.lock(4))

    def test_an_item_recorded_before_it_held_the_text_says_so_and_can_be_answered(self):
        self.home.setup_picking(picker(), decision=CLI)
        k = Kernel(self.home.path)
        a, op, item = self.split(k)
        inbox = self.home.kernel / "channel" / "inbox.json"
        data = json.loads(inbox.read_text())
        del data["items"][0]["shows_orders"]
        data["items"][0]["content"] = "Orders split from spec #1:\n#3 first\n#4 second"
        inbox.write_text(json.dumps(data))
        for text in (json.loads(k.inbox(as_json=True)[1])["items"][0]["text"], k.inbox()[1]):
            self.assertIn("#4 second\n\n" + decision.TEXT_NOT_SHOWN, text)
        self.accept(k, item["number"])
        self.assertTrue(ops.perform(k, a, op)["ok"])
        self.assertEqual(self.lock(4), ("second", "Part of #1\n\ndo b"))


if __name__ == "__main__":
    unittest.main()
