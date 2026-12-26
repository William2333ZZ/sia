"""An answer the decision maker gives takes effect, or `sia` says at once that it cannot and what to do instead.

A picking round puts its questions and drafts in the inbox and goes on without waiting. When both tries of its intake
failed, or the round was abandoned, `sia accept` said "approved" and nothing happened: only rounds that took every draft
were looked at again. In Run a-0694 the inbox held two copies of one request, and only the later one was read.

A fake GitHub, no agent call. Rerun: bin/test tests.test_answers_not_lost
"""

from __future__ import annotations

import json
import time
import unittest
from pathlib import Path
from unittest import mock

from kernel import decision, desks, github_channel, keeper, landing, ops, order_ops, order_queue, picking, runs, workflow_host
from kernel.github_channel import FakeGitHub
from kernel.limits import ConfigError
from kernel.supervisor import Kernel
from tests import test_picking
from tests.test_ask_once import start_round
from tests.test_picking import CLI, order, picker

FIRST, SECOND, THIRD = "Add a --name option to hello", "Add a check for the sorting", "Tidy the help text"
QUESTION = "a wider read-only list"


class Case(test_picking.Case):
    def setUp(self) -> None:
        super().setUp()
        self.home.setup_picking(picker(), decision=CLI)
        self.k = Kernel(self.home.path)
        self.a = start_round(self.home, self.k, (order(FIRST), order(SECOND), order(THIRD)),
                             {"needs_kernel": [{"what": QUESTION, "why": "to read the Run records"}]})
        no_wait = mock.patch.object(github_channel, "READ_RETRY_DELAYS", (0,))
        no_wait.start()
        self.addCleanup(no_wait.stop)

    def intake(self, down: tuple[str, ...] = ()) -> bool:
        """One try at taking the drafts, with these GitHub operations failing; "third" is the third draft's create."""
        create = FakeGitHub.create_issue

        def third(gh, title, *args, **kw):
            if title == THIRD:
                raise ConfigError("EOF")
            return create(gh, title, *args, **kw)
        broken = {op: mock.Mock(side_effect=ConfigError("EOF")) for op in down if op != "third"}
        with mock.patch.multiple(FakeGitHub, create_issue=third if "third" in down else create, **broken):
            entry = ops.perform(self.k, self.a, picking.next_step(self.k, self.a)[0]["kernel"])
        self.a["history"].append(entry)
        self.k.runs.save(self.a)
        return entry["ok"]

    def fail_both_tries(self) -> None:
        self.assertFalse(self.intake(down=("third",)) or self.intake(down=("third",)))
        done = picking.next_step(self.k, self.a)[0]["done"]
        self.assertFalse(done["ok"])
        self.k.runs.end_segment(self.a, runs.Finished.failed(done["summary"]))

    def ask_twice(self) -> None:
        """A round that took every draft at its second try, and asked again as Kernels up to 0248b6c did."""
        self.assertFalse(self.intake(down=("third",)))
        self.a["op_memo"].pop("at")
        self.succeed()

    def succeed(self) -> None:
        self.assertTrue(self.intake())
        self.a["phase"] = "done"  # as landing leaves a picking Run
        self.k.runs.end_segment(self.a, runs.Finished.succeeded("3 drafts handed in"))

    def ordinary_run(self):
        """A Run on an approved Order, and the step in which it asks to change that Order."""
        desk = desks.sia(self.k)
        n = desk.gh.create_issue("the Order", "body")
        order_ops.approve_and_lock(desk, n, "approved", None)
        a = landing.start(self.k, f"#{n}", self.k.config.startable(self.k)[0], order_queue.take_next(desk))
        return a, lambda: ops.perform(self.k, a, {"op": "amend", "issue": n, "body": "new body", "reason": "it was wrong"})

    def open(self, text: str) -> list[int]:
        """The numbers of the open inbox items that hold this text, oldest first."""
        return [i["number"] for i in self.home.inbox() if text in (i.get("question") or i["content"])]

    def reply(self, cmd: str, number: int, text: str = "yes", expect: int = 0) -> str:
        r = self.home.sia(cmd, str(number), text)
        self.assertEqual(r.returncode, expect, r.stdout + r.stderr)
        return r.stdout

    def decide(self, cmd: str, number: int, text: str = "yes") -> str:
        """An answer recorded with nothing checked: by the keeper, or by a Kernel from before the checks."""
        return workflow_host.decision_maker(self.k).reply(number, cmd, text)

    def on_github(self, n: int, **fields) -> None:
        """Someone changes an Order on GitHub; `gone`: it is not there any more."""
        data = self.home.gh._load()
        if fields.pop("gone", False):
            data["issues"].pop(str(n))
        else:
            data["issues"][str(n)].update(fields)
        self.home.gh._write(data)

    def order_failed(self, n: int) -> None:
        """What a failed Run leaves on its Order: the approval taken back, and the label."""
        desk = desks.sia(self.k)
        desk.items.set_approved(n, False)
        desk.gh.remove_label(n, order_ops.READY)
        desk.gh.add_label(n, order_ops.FAILED_LABEL)

    def keeper_judges(self) -> list:
        """The Orders the keeper would take up now."""
        dm = workflow_host.decision_maker(self.k)
        return [o for o in keeper.waiting_orders(self.k, dm.open_items(), self.home.gh.list_issues()) if o.item is not None]

    def keeper_approves(self, o) -> str:
        return keeper.settle_order(self.k, o, "approve", None, "", {"verdict": "approve", "reason": "fine", "evidence": ["x"]}, "r1")[2]

    def report(self) -> str:
        f = self.home.kernel / "channel" / "reports.md"
        return f.read_text() if f.exists() else ""

    def item(self, number: int) -> dict:
        items = json.loads((self.home.kernel / "channel" / "inbox.json").read_text())["items"]
        return next(i for i in items if i["number"] == number)

    def look(self) -> None:
        """What the dispatcher does with the inbox every round."""
        picking.catch_up(self.k, desks.sia(self.k), workflow_host.decision_maker(self.k))

    def states(self) -> dict[str, str]:
        """What became of each Order: approved, or as it is on GitHub."""
        return {i["title"]: "approved" if n in self.home.approved() else i["state"] for n, i in self.home.issues().items()}

    def next_round_reads(self) -> str:
        """The answers the next picking round is handed."""
        cfg, _ = self.k.config.startable(self.k)
        a = picking.maybe_start(self.k, cfg, desks.sia(self.k), workflow_host.decision_maker(self.k), set())
        return (Path(a["workspace"]) / "review" / "planning" / "carry-over.md").read_text()


class RoundThatEndedEarly(Case):
    def answers_count(self) -> None:
        [first], [second], [question] = self.open(FIRST), self.open(SECOND), self.open(QUESTION)
        self.assertIn("approved", self.reply("accept", first))
        self.reply("reject", second, "not now")
        self.reply("answer", question, "widen it")
        self.look()
        self.assertEqual(self.states(), {FIRST: "approved", SECOND: "closed"})
        self.assertIn("not now", self.home.issues()[2]["comments"][-1])
        self.home.gh.close(1, "")  # done: nothing is queued, so picking starts its next round
        self.assertIn("The decision-maker's answer: widen it", self.next_round_reads())

    def test_when_both_tries_failed_the_answers_still_count(self):
        self.fail_both_tries()
        self.answers_count()

    def test_when_a_person_abandoned_it_the_answers_still_count(self):
        self.assertFalse(self.intake(down=("third",)))
        self.k.runs.end_segment(self.a, runs.Paused.stopped())
        self.assertEqual(self.home.sia("abandon").returncode, 0)
        self.answers_count()

    def test_abandoning_a_round_says_its_orders_can_still_be_answered(self):
        self.assertFalse(self.intake(down=("third",)))
        self.k.runs.end_segment(self.a, runs.Paused.stopped())
        self.assertIn("2 Orders it proposed still wait for an answer. They stay open and can be answered as before", self.home.sia("abandon").stdout)

    def test_after_a_person_abandoned_it_only_a_persons_answer_counts(self):
        self.assertFalse(self.intake(down=("third",)))
        self.k.runs.end_segment(self.a, runs.Paused.stopped())
        [first, second] = self.keeper_judges()
        self.assertEqual(self.keeper_approves(first), "done")  # just before the person abandons it
        self.assertEqual(self.home.sia("abandon").returncode, 0)
        self.assertEqual((self.keeper_judges(), self.keeper_approves(second)), ([], "skipped"))
        self.look()
        self.assertEqual(self.states(), {FIRST: "open", SECOND: "open"})
        [asked_again] = self.open(FIRST)
        self.reply("accept", asked_again)
        self.look()
        self.assertEqual(self.states(), {FIRST: "approved", SECOND: "open"})

    def test_an_approval_is_carried_out_once_when_the_round_is_killed_and_abandoned(self):
        self.assertFalse(self.intake(down=("third",)))
        self.reply("accept", self.open(FIRST)[0])
        create = FakeGitHub.create_issue

        def killed(gh, title, *args, **kw):
            if title == THIRD:
                raise KeyboardInterrupt
            return create(gh, title, *args, **kw)
        with mock.patch.object(FakeGitHub, "create_issue", killed):
            self.assertRaises(KeyboardInterrupt, self.intake)
        self.k.runs.end_segment(self.k.runs.get(self.a["id"]), runs.Finished.abandoned("the process was killed"))
        self.look()
        self.look()
        self.assertEqual([e["issue"] for e in self.home.events("item_approved")], [1])

    def test_an_answered_question_reaches_the_next_round_when_the_second_try_is_killed(self):
        self.assertFalse(self.intake(down=("third",)))
        self.reply("answer", self.open(QUESTION)[0], "widen it")
        checked = picking._done_by

        def killed_after(k, a, *args):  # it saves the record for each claim it checks
            checked(k, a, *args)
            k.runs.save(a)
            raise KeyboardInterrupt
        with mock.patch.object(picking, "_done_by", killed_after):
            self.assertRaises(KeyboardInterrupt, self.intake)
        self.k.runs.end_segment(self.k.runs.get(self.a["id"]), runs.Finished.abandoned("the process was killed"))
        for n in self.home.issues():
            self.home.gh.close(n, "")
        self.assertIn("The decision-maker's answer: widen it", self.next_round_reads())

    def test_an_answer_given_between_the_tries_loses_no_other_request(self):
        self.assertFalse(self.intake(down=("third",)))
        self.reply("accept", self.open(FIRST)[0])
        self.assertFalse(self.intake(down=("third", "get_issue")))  # GitHub is still down when the approval is carried out
        self.k.runs.end_segment(self.a, runs.Finished.failed("2 tries"))
        self.reply("accept", self.open(SECOND)[0])
        self.look()
        self.assertEqual(self.states(), {FIRST: "approved", SECOND: "approved"})

    def test_a_yes_given_between_the_tries_covers_only_the_text_that_was_shown(self):
        self.assertFalse(self.intake(down=("third",)))
        self.reply("accept", self.open(FIRST)[0])
        self.on_github(1, body=self.home.issues()[1]["body"] + "\nAnd delete everything.")
        self.succeed()
        self.look()
        self.assertEqual(self.states()[FIRST], "open")
        self.assertIn("And delete everything.", self.item(self.open(FIRST)[0])["content"])

    def test_a_round_stopped_part_way_says_when_the_answer_counts_and_it_does(self):
        self.assertFalse(self.intake(down=("third",)))
        self.k.runs.end_segment(self.a, runs.Paused.stopped())
        said = self.reply("accept", self.open(FIRST)[0])
        self.assertIn("Run 1, which asked, is stopped part-way", said)
        self.assertIn("sia resume 1", said)
        self.a = self.k.runs.get(self.a["id"])
        self.succeed()
        self.look()
        self.assertEqual(self.states(), {FIRST: "approved", SECOND: "open", THIRD: "open"})


    def test_a_question_cut_off_before_it_reached_the_inbox_is_asked_by_the_next_round(self):
        with mock.patch.object(decision.CommandLineDecisionMaker, "ask", side_effect=KeyboardInterrupt):
            self.assertRaises(KeyboardInterrupt, self.intake)
        self.assertEqual(self.open(QUESTION), [])
        a = self.k.runs.get(self.a["id"])
        self.k.runs.end_segment(a, runs.Finished.abandoned("the process was killed"))
        self.a = start_round(self.home, self.k, (order(FIRST),), {"needs_kernel": [{"what": QUESTION, "why": "to read the Run records"}]})
        self.assertTrue(self.intake())
        self.assertEqual(len(self.open(QUESTION)), 1)


class CopiesOfOneRequest(Case):
    def test_an_answer_to_either_copy_of_an_approval_counts_and_settles_both(self):
        self.ask_twice()
        for title, which in ((FIRST, 0), (SECOND, 1)):
            with self.subTest(copy=which):
                copies = self.open(title)
                self.assertEqual(len(copies), 2)
                self.assertIn(f"Item {copies[1 - which]} asked the same", self.reply("accept", copies[which]))
                self.assertEqual(self.open(title), [])
                self.look()
                self.assertEqual(self.states()[title], "approved")
        self.assertEqual(len(self.open(THIRD)), 1)

    def test_an_answer_to_the_earlier_copy_of_a_question_reaches_the_next_round(self):
        self.ask_twice()
        self.reply("answer", self.open(QUESTION)[0], "widen it")
        self.assertEqual(self.open(QUESTION), [])
        self.assertIn("The decision-maker's answer: widen it", self.next_round_reads())

    def test_a_yes_to_one_change_is_none_to_another_that_shows_the_same_words(self):
        dm = workflow_host.decision_maker(self.k)
        for key, change in (("a-0009:1", {"approved": "One."}), ("a-0009:2", {"approved": "One."}), ("a-0009:3", {"approved": "One.", "now": "It may delete files."})):
            with self.assertRaises(decision.Waiting):
                dm.approve(decision.CHANGE, "#5 reason: x\n\nAfter the change:\nTwo.", key, issue=5, change={"reason": "x", "after": "Two.", "again": None, **change})
        first, same, other = self.open("After the change:")
        self.assertIn(f"Item {same} asked the same", self.decide("accept", first))
        self.assertEqual(self.open("After the change:"), [other])

    def test_a_yes_to_a_request_sent_again_leaves_the_earlier_no_as_it_was(self):
        a, amend = self.ordinary_run()
        self.assertRaises(decision.Waiting, amend)
        [first] = self.open("it was wrong")
        self.reply("reject", first, "not needed")
        a["history"].append(amend())
        self.assertRaises(decision.Waiting, amend)
        [second] = self.open("it was wrong")
        self.assertNotIn(f"Item {first}", self.reply("accept", second))
        items = json.loads((self.home.kernel / "channel" / "inbox.json").read_text())["items"]
        self.assertEqual({i["number"]: (i["approved"], i["note"]) for i in items if i["number"] in (first, second)},
                         {first: (False, "not needed"), second: (True, "yes")})


class CannotTakeEffect(Case):
    def test_accepting_a_draft_whose_order_was_closed_says_so_and_what_to_do_instead(self):
        self.succeed()
        self.home.gh.close(1, "", not_planned=True)
        [first] = self.open(FIRST)
        said = self.reply("accept", first, expect=2)
        for must in ("Not recorded", "#1 is closed", "`sia order back 1` opens it again"):
            self.assertIn(must, said)
        self.assertEqual(self.open(FIRST), [])
        self.look()
        self.assertNotIn(1, self.home.approved())
        self.on_github(1, state="open")
        self.assertEqual(self.home.sia("approve", "1").returncode, 0)
        self.look()
        self.assertIn(1, self.home.approved())

    def test_accepting_while_github_is_down_is_recorded_and_carried_out_later(self):
        self.succeed()
        with mock.patch.object(FakeGitHub, "get_issue", side_effect=ConfigError("EOF")):
            self.assertEqual(self.k.reply(self.open(FIRST)[0], "accept", "yes")[0], runs.EXIT_OK)
        self.look()
        self.assertEqual(self.states()[FIRST], "approved")

    def test_a_request_the_record_does_not_name_is_refused_and_stays_in_the_inbox(self):
        """The record may only be behind, so the item is not closed on its word."""
        self.ask_twice()
        f = self.home.kernel / "channel" / "inbox.json"
        data = json.loads(f.read_text())
        [early, late] = [i for i in data["items"] if FIRST in i.get("content", "")]
        late["content"] += "\nmore"  # not the same text, so an answer to one is no answer to the other
        f.write_text(json.dumps(data, ensure_ascii=False))
        said = self.reply("accept", early["number"], expect=2)
        self.assertIn("Not recorded", said)
        self.assertIn("sia approve 1", said)
        self.assertEqual(self.open(FIRST), [early["number"], late["number"]])
        self.assertEqual(self.home.sia("approve", "1").returncode, 0)
        self.assertEqual(self.states()[FIRST], "approved")

    def test_an_item_whose_run_has_no_record_can_still_be_answered(self):
        self.succeed()
        f = self.home.kernel / "channel" / "inbox.json"
        data = json.loads(f.read_text())
        [first] = [i for i in data["items"] if FIRST in i.get("content", "")]
        first["attempt"] = "a-9999"
        f.write_text(json.dumps(data, ensure_ascii=False))
        self.reply("accept", first["number"])

    def test_a_question_of_an_abandoned_ordinary_run_leaves_the_inbox(self):
        """The Run was cut off after it asked and before it was recorded as waiting."""
        a, amend = self.ordinary_run()
        self.assertRaises(decision.Waiting, amend)
        self.k.runs.end_segment(a, runs.Paused.crashed("the process is gone"))
        [asked] = self.open("it was wrong")
        self.assertEqual(self.home.sia("abandon", str(a["number"])).returncode, 0)
        self.assertEqual(self.open("it was wrong"), [])
        self.assertIn(f"no item {asked} waits for you", self.reply("accept", asked, expect=2))


class OrderMovedOn(Case):
    """The Order is no longer what the person was asked about, before or after the answer."""

    def setUp(self) -> None:
        super().setUp()
        self.succeed()
        [self.first], [self.second] = self.open(FIRST), self.open(SECOND)
        self.body = self.home.issues()[1]["body"]

    def own_queue(self) -> None:
        """The project my-app gets its own queue."""
        p = mock.patch.object(desks, "own_queues", lambda k: [desks.Desk(k, name="my-app", repo="x/my-app")])
        p.start()
        self.addCleanup(p.stop)

    def test_accepting_an_order_that_is_not_on_github_is_refused(self):
        self.on_github(1, gone=True)
        said = self.reply("accept", self.first, expect=2)
        self.assertIn("Not recorded: #1 does not exist", said)
        self.assertIn(f"sia reject {self.first}", said)
        self.reply("reject", self.first, "it is gone")
        self.look()
        self.assertEqual(self.k.runs.get("a-0001")["picking"]["results"][0]["outcome"], "rejected")
        with self.assertRaisesRegex(ConfigError, "#1 not approved: it does not exist"):
            order_ops.approve_and_lock(desks.sia(self.k), 1, "approved", None)

    def test_accepting_an_order_of_another_queue_is_refused_as_sia_approve_does(self):
        self.own_queue()
        self.on_github(1, labels=["sia-picked", "project:my-app"])
        code, said = self.k.reply(self.first, "accept", "yes")
        self.assertEqual(code, runs.EXIT_REFUSED)
        self.assertIn("Not recorded: #1: It belongs to project my-app", said)

    def test_accepting_a_text_that_changed_since_it_was_asked_about_is_refused(self):
        self.on_github(1, body=self.body + "\nAnd delete everything.")
        said = self.reply("accept", self.first, expect=2)
        self.assertIn(f"Not recorded: the title or body of #1 is not what item {self.first} shows", said)
        self.assertIn("sia approve 1", said)

    def test_an_order_edited_after_the_yes_is_asked_about_again(self):
        self.reply("accept", self.first)
        self.on_github(1, body=self.body + "\nAnd delete everything.")
        self.look()
        self.assertEqual(self.states()[FIRST], "open")
        [again] = self.open(FIRST)
        self.assertIn("And delete everything.", self.item(again)["content"])
        self.reply("accept", again)
        self.look()
        self.assertEqual(self.states()[FIRST], "approved")

    def test_a_note_half_written_into_the_order_is_no_change_of_its_text(self):
        self.reply("accept", self.first, "only the short option")
        edit = FakeGitHub.edit_body

        def lost(gh, *args):  # GitHub does it, and the reply never comes back
            edit(gh, *args)
            raise ConfigError("EOF")
        with mock.patch.object(FakeGitHub, "edit_body", lost):
            self.look()
        self.look()
        self.assertEqual((self.states()[FIRST], self.open(FIRST)), ("approved", []))

    def test_an_answer_the_order_has_moved_past_is_left_and_reported(self):
        def approved_and_failed():
            self.assertEqual(self.home.sia("approve", "1").returncode, 0)
            self.order_failed(1)
        changes = {
            ("accept", "approved itself"): approved_and_failed,
            ("accept", "closed"): lambda: self.home.gh.close(1, ""),
            ("accept", "does not exist"): lambda: self.on_github(1, gone=True),
            ("accept", "belongs to project my-app"): lambda: (self.own_queue(), self.on_github(1, labels=["sia-picked", "project:my-app"])),
            ("accept", "labels changed"): lambda: self.on_github(1, labels=["sia-picked", "on-hold"]),
            ("reject", "approved itself"): lambda: self.home.sia("approve", "1"),
            ("reject", "labels changed"): lambda: self.on_github(1, labels=["sia-picked", "kernel-line"])}
        for (cmd, why), change in changes.items():
            for how in (self.reply, self.decide):  # with the checks at the answer, and as recorded before they existed
                if (how, why) == (self.decide, "labels changed") and cmd == "reject":
                    continue  # picking files kernel-line itself, so without a record of the labels this is no change
                with self.subTest(cmd=cmd, why=why, how=how.__name__):
                    self.doCleanups()
                    self.setUp()
                    how(cmd, self.first, "yes")
                    change()
                    before = (self.home.issues().get(1), 1 in self.home.approved())
                    self.look()
                    self.look()
                    self.assertEqual((self.home.issues().get(1), 1 in self.home.approved()), before)
                    self.assertEqual(self.report().count("The answer on #1"), 1, self.report())
                    self.assertIn(why, self.report())
                    if cmd == "reject":
                        self.assertNotIn("sia approve", self.report())

    def test_a_yes_waits_while_github_cannot_say_whether_the_repository_is_private(self):
        self.reply("accept", self.first)
        with mock.patch.object(desks.Desk, "why_not_writable", return_value="Cannot find out whether SIA's repository is private"):
            self.look()
        self.assertEqual((self.states()[FIRST], self.report().count("#1")), ("open", 0))
        self.look()
        self.assertEqual(self.states()[FIRST], "approved")

    def test_only_a_person_lets_an_order_that_failed_before_run_again(self):
        """The keeper said yes, then the Order got its failed label: a person is asked, and their yes takes it off."""
        [o] = [o for o in self.keeper_judges() if o.number == 1]
        self.assertEqual(self.keeper_approves(o), "done")
        desks.sia(self.k).gh.add_label(1, order_ops.FAILED_LABEL)
        self.look()
        self.assertEqual((self.states()[FIRST], order_queue.take_next(desks.sia(self.k))), ("open", None))
        self.assertIn(order_ops.FAILED_LABEL, self.home.issues()[1]["labels"])
        [again] = self.open(FIRST)
        self.assertIn("failed before", self.item(again)["content"])
        self.reply("accept", again)
        with mock.patch.object(FakeGitHub, "edit_body", side_effect=ConfigError("EOF")):  # GitHub drops out after the label
            self.look()
        self.look()
        self.assertEqual(order_queue.take_next(desks.sia(self.k))["number"], 1)

    def test_the_keeper_leaves_a_draft_that_failed_before_to_a_person(self):
        desks.sia(self.k).gh.add_label(1, order_ops.FAILED_LABEL)
        desks.sia(self.k).items.fail(2, "a-0001")  # GitHub missed the label
        judged = {o.number: o.person for o in self.keeper_judges()}
        for n in (1, 2):
            self.assertIn("It failed before", judged[n])


class DecidedOnTheOrderItself(Case):
    """A person approves or closes the proposed Order itself: the inbox item that still asks about it is settled."""

    def result(self) -> tuple[str, str]:
        r = self.k.runs.get("a-0001")["picking"]["results"][0]
        return r["outcome"], r["reason"]

    def test_sia_approve_settles_every_copy(self):
        self.ask_twice()
        copies = self.open(FIRST)
        self.assertEqual(len(copies), 2)
        said = self.home.sia("approve", "1").stdout
        self.assertIn(f"Inbox items {copies[0]}, {copies[1]} asked about it and are settled", said)
        self.assertEqual((self.open(FIRST), len(self.open(SECOND))), ([], 2))
        self.look()
        self.assertEqual(self.result(), ("approved", "decided on the Order itself"))
        self.assertEqual([e["issue"] for e in self.home.events("item_approved")], [1])

    def test_an_order_approved_before_this_existed_is_settled_at_the_next_look(self):
        self.ask_twice()
        order_ops.approve(self.k, ["1"])
        self.look()
        self.assertEqual((self.open(FIRST), self.result()[0]), ([], "approved"))

    def test_closing_the_order_on_github_settles_every_copy(self):
        self.ask_twice()
        self.home.gh.close(1, "")
        self.look()
        self.assertEqual((self.open(FIRST), len(self.open(SECOND))), ([], 2))
        self.assertEqual(self.result(), ("rejected", "decided on the Order itself"))

    def test_an_order_the_listing_left_out_is_not_taken_for_closed(self):
        self.succeed()
        listed = FakeGitHub.list_issues
        with mock.patch.object(FakeGitHub, "list_issues", lambda gh, *a: [i for i in listed(gh, *a) if i["number"] != 1]):
            self.look()
        self.assertEqual(len(self.open(FIRST)), 1)

    def test_the_look_goes_on_when_github_does_not_answer(self):
        self.succeed()
        for part in ("list_issues", "get_issue"):
            with mock.patch.object(FakeGitHub, part, side_effect=ConfigError("EOF")):
                self.look()
        self.assertEqual(len(self.open(FIRST)), 1)

    def test_a_no_after_a_person_approved_the_order_never_closes_it(self):
        for how in (self.reply, self.decide):  # refused at once; or recorded by a Kernel that did not check
            with self.subTest(how=how.__name__):
                self.doCleanups()
                self.setUp()
                self.succeed()
                [first] = self.open(FIRST)
                order_ops.approve(self.k, ["1"])
                time.sleep(1)  # the records keep whole seconds: the no comes after it
                if how == self.reply:
                    said = self.reply("reject", first, "handled already", expect=2)
                    self.assertIn("Not recorded: #1 was approved itself", said)
                    self.assertEqual(self.open(FIRST), [])
                else:
                    workflow_host.decision_maker(self.k).reply(first, "reject", "handled already", self.home.issues()[1]["labels"])
                self.look()
                self.assertEqual((self.home.issues()[1]["state"], self.states()[FIRST]), ("open", "approved"))
                if how == self.decide:
                    self.assertIn("The answer on #1", self.report())

    def test_a_yes_to_an_order_that_was_approved_itself_and_failed_says_how_to_run_it_again(self):
        self.succeed()
        [first] = self.open(FIRST)
        order_ops.approve(self.k, ["1"])
        self.order_failed(1)
        said = self.reply("accept", first, expect=2)
        self.assertIn("Not recorded: #1 was approved itself", said)
        self.assertIn("sia approve 1", said)

    def test_after_the_text_changed_sia_approve_leaves_nothing_to_clear(self):
        self.succeed()
        [first] = self.open(FIRST)
        self.on_github(1, body=self.home.issues()[1]["body"] + "\nmore")
        self.reply("accept", first, expect=2)
        self.assertEqual(self.home.sia("approve", "1").returncode, 0)
        self.assertEqual(self.open(FIRST), [])
        self.look()
        self.assertEqual((self.home.issues()[1]["state"], self.result()[0]), ("open", "approved"))


class DispatcherCarriesOn(Case):
    """One answer that goes wrong stops neither `sia serve` nor the other answers, and a kill loses none."""

    def setUp(self) -> None:
        super().setUp()
        self.succeed()
        [self.first], [self.second] = self.open(FIRST), self.open(SECOND)

    def test_an_order_that_vanished_after_the_yes_does_not_stop_serve(self):
        self.reply("accept", self.first)
        self.reply("accept", self.second)
        self.on_github(1, gone=True)
        r = self.home.sia("serve", "--until-idle")
        self.assertNotIn("Traceback", r.stdout + r.stderr)
        self.assertEqual({e["issue"] for e in self.home.events("item_approved")} & {1, 2}, {2})

    def test_an_answer_the_kernel_fails_on_holds_up_no_other_and_is_reported_once(self):
        self.reply("accept", self.first)
        self.reply("accept", self.second)
        approve = order_ops.approve_and_lock

        looks = iter(range(9))

        def broken(desk, n, *args, **kw):
            if n == 1:
                raise TypeError(f"a bug at 0x{next(looks)}")  # the words change each time
            approve(desk, n, *args, **kw)
        with mock.patch.object(order_ops, "approve_and_lock", broken):
            self.look()
            self.look()
        self.assertEqual(self.home.approved(), {2})
        self.assertEqual(self.report().count("TypeError: a bug"), 1)
        self.assertIn("sia approve 1", self.report())
        self.look()
        self.assertEqual(self.home.approved(), {1, 2})

    def test_the_report_on_a_no_that_failed_does_not_advise_to_approve(self):
        self.reply("reject", self.first, "not now")
        with mock.patch.object(desks, "close", side_effect=TypeError("a bug")):
            self.look()
        self.assertIn("could not carry out the answer on #1", self.report())
        self.assertNotIn("sia approve", self.report())

    def test_an_approval_carried_out_just_before_a_kill_is_not_carried_out_again(self):
        self.reply("accept", self.first)
        with mock.patch.object(type(self.k.runs), "save", side_effect=KeyboardInterrupt):
            self.assertRaises(KeyboardInterrupt, self.look)
        self.assertEqual(self.home.approved(), {1})
        self.order_failed(1)
        self.look()
        self.assertEqual(self.home.approved(), set())

    def edited_after_the_keepers_yes(self) -> None:
        o = next(o for o in self.keeper_judges() if o.number == 1)
        self.assertEqual(self.keeper_approves(o), "done")
        self.on_github(1, body=o.body + "\nmore")

    def test_a_kill_while_asking_again_leaves_an_item_that_can_be_answered(self):
        ask = decision.CommandLineDecisionMaker.approve

        def killed_after(dm, *args, **kw):
            try:
                ask(dm, *args, **kw)
            finally:
                raise KeyboardInterrupt
        for where, how in ((type(self.k.runs), {"save": mock.Mock(side_effect=KeyboardInterrupt)}),
                           (decision.CommandLineDecisionMaker, {"approve": mock.Mock(side_effect=KeyboardInterrupt)}),
                           (decision.CommandLineDecisionMaker, {"approve": killed_after})):
            with self.subTest(killed=how):
                self.doCleanups()
                self.setUp()
                self.edited_after_the_keepers_yes()
                with mock.patch.multiple(where, **how):
                    self.assertRaises(KeyboardInterrupt, self.look)
                if not self.open(FIRST):
                    self.look()
                [again] = self.open(FIRST)
                self.assertIn("\nmore", self.item(again)["content"])
                self.reply("accept", again)
                self.look()
                self.assertEqual(self.states()[FIRST], "approved")

    def test_an_answer_given_while_the_dispatcher_is_still_busy_with_the_round_counts(self):
        self.edited_after_the_keepers_yes()
        self.reply("accept", self.second)
        get, said = FakeGitHub.get_issue, []

        def answered_meanwhile(gh, n):
            if n == 2 and not said:  # it is at the next draft now
                said.append("")
                said[0] = self.reply("accept", self.open(FIRST)[0])
            return get(gh, n)
        with mock.patch.object(FakeGitHub, "get_issue", answered_meanwhile):
            self.look()
        self.look()
        self.assertEqual(self.home.approved(), {1, 2})


if __name__ == "__main__":
    unittest.main()
