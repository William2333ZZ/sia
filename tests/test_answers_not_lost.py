"""An answer the decision maker gives takes effect, or `sia` says at once that it cannot and what to do instead.

A picking round puts its questions and drafts in the inbox and goes on without waiting. When both tries of its intake
failed, or the round was abandoned, `sia accept` said "approved" and nothing happened: only rounds that took every draft
were looked at again. In Run a-0694 the inbox held two copies of one request, and only the later one was read.

A fake GitHub, no agent call. Rerun: bin/test tests.test_answers_not_lost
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

    def test_an_answer_given_between_the_tries_loses_no_other_request(self):
        self.assertFalse(self.intake(down=("third",)))
        self.reply("accept", self.open(FIRST)[0])
        self.assertFalse(self.intake(down=("third", "get_issue")))  # GitHub is still down when the approval is carried out
        self.k.runs.end_segment(self.a, runs.Finished.failed("2 tries"))
        self.reply("accept", self.open(SECOND)[0])
        self.look()
        self.assertEqual(self.states(), {FIRST: "approved", SECOND: "approved"})

    def test_a_round_stopped_part_way_says_when_the_answer_counts_and_it_does(self):
        self.assertFalse(self.intake(down=("third",)))
        self.k.runs.end_segment(self.a, runs.Paused.stopped())
        said = self.reply("accept", self.open(FIRST)[0])
        self.assertIn("Run 1, which asked, is stopped part-way", said)
        self.assertIn("sia resume 1", said)
        self.a = self.k.runs.get(self.a["id"])
        self.assertTrue(self.intake())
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
    def test_accepting_a_draft_whose_order_was_closed_says_so_and_works_once_it_is_reopened(self):
        self.succeed()
        self.home.gh.close(1, "")
        [first] = self.open(FIRST)
        said = self.reply("accept", first, expect=2)
        for must in ("Not recorded", "#1 is closed", "Reopen it", f"sia reject {first}"):
            self.assertIn(must, said)
        self.look()
        self.assertNotIn(1, self.home.approved())
        data = self.home.gh._load()
        data["issues"]["1"]["state"] = "open"
        self.home.gh._write(data)
        self.reply("accept", first)
        self.look()
        self.assertIn(1, self.home.approved())

    def test_accepting_while_github_is_down_is_recorded_and_carried_out_later(self):
        self.succeed()
        with mock.patch.object(FakeGitHub, "get_issue", side_effect=ConfigError("EOF")):
            self.assertEqual(self.k.reply(self.open(FIRST)[0], "accept", "yes")[0], runs.EXIT_OK)
        self.look()
        self.assertEqual(self.states()[FIRST], "approved")

    def test_a_request_nothing_reads_any_more_is_not_recorded_and_leaves_the_inbox(self):
        self.ask_twice()
        f = self.home.kernel / "channel" / "inbox.json"
        data = json.loads(f.read_text())
        [early, late] = [i for i in data["items"] if FIRST in i.get("content", "")]
        late["content"] += "\nmore"  # not the same text, so an answer to one is no answer to the other
        f.write_text(json.dumps(data, ensure_ascii=False))
        said = self.reply("accept", early["number"], expect=2)
        self.assertIn("Not recorded", said)
        self.assertIn("sia approve 1", said)
        self.assertEqual(self.open(FIRST), [late["number"]])
        self.assertEqual(self.home.sia("approve", "1").returncode, 0)
        self.assertEqual(self.states()[FIRST], "approved")

    def test_a_question_of_an_abandoned_ordinary_run_leaves_the_inbox(self):
        """The Run was cut off after it asked and before it was recorded as waiting."""
        a, amend = self.ordinary_run()
        self.assertRaises(decision.Waiting, amend)
        self.k.runs.end_segment(a, runs.Paused.crashed("the process is gone"))
        [asked] = self.open("it was wrong")
        self.assertEqual(self.home.sia("abandon", str(a["number"])).returncode, 0)
        self.assertEqual(self.open("it was wrong"), [])
        self.assertIn(f"no item {asked} waits for you", self.reply("accept", asked, expect=2))


if __name__ == "__main__":
    unittest.main()
