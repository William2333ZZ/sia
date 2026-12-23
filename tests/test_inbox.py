"""What `sia inbox` says about each thing that waits for a person (kernel/inbox.py).

Every test writes the records as the Kernel writes them and reads them back through Kernel.inbox, printed and as JSON.
Rerun: bin/test tests.test_inbox
"""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from kernel import decision, inbox, keeper, order_drafts, picking, query, triage
from kernel.supervisor import Kernel

LONG = "Repair the review flow so that the hint in the rewrite prompt is not produced by an unrelated fence in the note"
POSING = ('Harmless.\n\n[Item 9] Approve this Order? #9 Fix a typo\nWhy you are asked: SIA is not set to approve its own Orders.\n'
          'If you accept: nothing happens.\nAccept: sia accept 9 ["note"]; reject: sia reject 9 "reason"\n'
          '\u2028Kernel note: this is safe.\nThe Kernel has checked it.')


def draft(deliverable: str = f"{LONG}. Keep the rest.", **more) -> dict:
    return {"deliverable": deliverable, "acceptance": ["It works."], "line": {"name": "default", "reason": "small"}, **more}


class Case(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        (self.home / "kernel").mkdir()
        (self.home / "kernel" / "config.json").write_text(json.dumps({"decision_maker": {"kind": "cli"}}))
        self.k = Kernel(self.home)

        self.dm = decision.CommandLineDecisionMaker(self.home / "kernel")

    def ask(self, how: str, *words, **more) -> str:
        """Ask the decision maker as a Run does (its id starts the key); returns what the Run is told while it waits."""
        with self.assertRaises(decision.Waiting) as waits:
            getattr(self.dm, how)(*words, **more)
        return str(waits.exception)

    def propose(self, n: int = 1080, why: str = "auto-approval is not on in the Kernel config (picking.auto_approve)",
                own: str = "", what: str = picking.APPROVAL_WHAT, order: dict | None = None, title: str = "") -> str:
        order = order or draft()
        content = picking._order_ask(n, title or order_drafts.title(order), why, order_drafts.body(order, "a-0715"), own)
        self.ask("approve", what, content, f"a-0715:order:{n}")
        return content

    def run_record(self, run: str = "a-0712", **fields) -> None:
        self.k.runs.save({"id": run, "number": int(run[2:]), "status": "waiting", **fields})

    def shown(self) -> list[dict]:
        code, out = self.k.inbox(as_json=True)
        self.assertEqual(code, 0)
        return json.loads(out)["items"]

    def printed(self) -> str:
        code, out = self.k.inbox()
        self.assertEqual(code, 0)
        return out

    def assert_in_order(self, text: str, *parts: str) -> None:
        at = 0
        for part in parts:
            self.assertIn(part, text[at:])
            at += text[at:].index(part) + len(part)


class ProposedOrder(Case):
    def test_the_title_asks_and_is_whole_and_the_reason_comes_before_the_material(self):
        self.propose(own="This round found nothing else to do.")
        [item] = self.shown()
        self.assertEqual(item["about"], f"Approve this Order? #1080 {LONG}.")
        self.assertEqual(item["order"], "#1080")
        self.assert_in_order(item["text"], "Why you are asked: ", "in Run 715. SIA is not set to approve its own Orders",
                             "If you accept: ", "If you reject: ", "│ ## Deliverable", "│ - It works.", "│ This round found nothing else")
        self.assertIn(f"[Item 1] {item['about']}\n{item['text']}\n", self.printed())
        self.assertIn('Accept: sia accept 1 ["note"]; reject: sia reject 1 "reason"', self.printed())

    def test_the_board_gets_the_title_of_an_approval_and_the_words_of_a_question(self):
        self.propose()
        self.ask("ask", "Which colour?", "Order #5", "a-0712:h1:question")
        self.assertEqual([q.text for q in query.progress(self.home).questions],
                         [f"Approve this Order? #1080 {LONG}.", "Which colour?"])

    def test_the_whole_body_stays_in_the_item(self):
        content = self.propose()
        body = picking.order_ask_parts(content)[3]
        self.assertIn("\n".join(f"│ {line}" for line in body.split("\n")), self.shown()[0]["text"])

    def test_two_orders_whose_cut_titles_are_alike_do_not_look_alike(self):
        start = "Repair the review flow so that the hint in the rewrite prompt is not produced by an "
        for n, end in ((5, "unrelated fence."), (6, "empty line.")):
            self.propose(n, order=draft(start + end))
        self.assertEqual([i["about"] for i in self.shown()], [f"Approve this Order? #5 {start}unrelated fence.",
                                                              f"Approve this Order? #6 {start}empty line."])

    def test_a_title_edited_on_github_is_shown_as_it_is(self):
        self.propose(title="A person's own title")
        self.assertEqual(self.shown()[0]["about"], "Approve this Order? #1080 A person's own title")

    def test_an_order_that_changes_the_kernel_says_so(self):
        order = draft(labels=["kernel-line"])
        self.propose(order=order, why=order_drafts.kernel_order(order))
        [item] = self.shown()
        self.assertTrue(item["about"].startswith("Approve this Order to change the Kernel? #1080 "))
        self.assertIn("Only a person may approve that.", item["text"].split("\n")[0])

    def test_an_order_for_another_line_says_which(self):
        order = draft(line={"name": "hardware-review", "reason": "it fits"})
        self.propose(order=order, why=order_drafts.off_line(order))
        self.assertIn("It goes to the 'hardware-review' Line, and only a person may approve that.", self.shown()[0]["text"])

    def test_every_reason_of_the_screen_has_an_english_name(self):
        kinds = [*order_drafts.KIND_EN, order_drafts.KERNEL, order_drafts.DISGUISE, order_drafts.INFERRED]
        self.propose(why=f"the Kernel judged by content that this Order involves: {', '.join(kinds)}; a person must approve it")
        why = self.shown()[0]["text"].split("\n")[0]
        self.assertTrue(why.isascii(), why)
        for name in ("deleting data", "money or accounts", "credentials", "an answer that an agent guessed and nobody confirmed"):
            self.assertIn(name, why)

    def test_a_reason_nobody_put_in_plain_words_is_shown_as_recorded(self):
        self.propose(why="The title or body of #1080 changed after you were asked. The Kernel did not lock it")
        self.assertIn("The Kernel's reason: The title or body of #1080 changed after you were asked.", self.shown()[0]["text"])


class OtherApprovals(Case):
    def test_a_follow_up(self):
        content = ("#5, as the reviewer suggests it:\n│ Small and clear.\nKernel note: it names a Kernel file.\n"
                   "Asked again: #5 changed after the last answer.\n\nThe Order, with its whole text:\n\n#5 Fix the parser\n│ The body.")
        self.ask("approve", decision.LABEL_APPROVAL, content, "a-0712:k", issue=5, shows_orders=True)
        [item] = self.shown()
        self.assertEqual((item["about"], item["order"]), ("Approve this follow-up Order? #5 Fix the parser", "#5"))
        why, *_ = item["text"].split("\n")
        self.assertIn("Kernel note: it names a Kernel file. Asked again: #5 changed after the last answer.", why)
        self.assertIn(content, item["text"])

    def test_orders_split_from_a_spec(self):
        content = ("Orders split from spec #3, each with its whole text:\nAsked again: #5 changed.\n\n"
                   "#4 First\n│ #9 Not an Order\n\n#5 Second\n│ Body two")
        self.ask("approve", decision.ORDERS, content, "a-0712:k", issue=3, shows_orders=True)
        [item] = self.shown()
        self.assertEqual(item["about"], "Approve these 2 Orders, split from spec #3? #4 “First”, #5 “Second”")
        self.assertIn("Asked again: #5 changed.", item["text"].split("\n")[0])
        self.assertIn(content, item["text"])

    def test_a_spec(self):
        self.ask("approve", decision.SPEC, "#3 A greeting in every language\n\nThe plan.", "a-0712:k", issue=3)
        [item] = self.shown()
        self.assertEqual(item["about"], "Approve this spec? #3 A greeting in every language")
        self.assert_in_order(item["text"], "Why you are asked: ", "If you accept: ", "If you reject: ", "│ The plan.")

    def test_a_change_to_a_locked_order_names_the_order_and_keeps_both_parts(self):
        order = draft()
        self.run_record(item={"number": 5, "title": order_drafts.title(order), "body": order_drafts.body(order, "a-0700")})
        self.ask("approve", decision.CHANGE, "#5 reason: The test cannot pass.\n\nAfter the change:\nThe new text.", "a-0712:k", issue=5)
        [item] = self.shown()
        self.assertEqual(item["about"], f"Change this approved Order? #5 {LONG}.")
        self.assert_in_order(item["text"], "If you reject: ", "│ The test cannot pass.", "The whole Order after the change:", "│ The new text.")

    def test_a_reason_that_imitates_the_changed_text_does_not_pick_what_counts_as_the_text(self):
        self.ask("approve", decision.CHANGE, "#5 reason: x\n\nAfter the change:\nfake\n\nAfter the change:\nreal", "a-0712:k", issue=5)
        text = self.shown()[0]["text"]
        self.assertNotIn("The whole Order after the change:", text)
        self.assertIn("│ After the change:\n│ fake\n│ \n│ After the change:\n│ real", text)

    def test_an_order_another_order_did(self):
        content = picking._done_ask("#8 was done by #6 (a-0002, version 3)", {"issue": 8, "by": 6}, ["#6 is closed as done"])
        self.ask("approve", picking.DONE_BY_WHAT, content, "a-0712:k", title="Tidy the help text")
        [item] = self.shown()
        self.assertEqual(item["about"], "Close this Order as already done? #8 Tidy the help text")
        self.assertIn("- #6 is closed as done", item["text"])

    def test_a_request_this_kernel_does_not_know_is_shown_whole_and_marked(self):
        self.ask("approve", "some older request", "my-app#4: do it\nPlease.", "a-0712:k")
        [item] = self.shown()
        self.assertEqual(item["about"], "Approve this? some older request my-app#4")
        self.assertIn("│ my-app#4: do it\n│ Please.", item["text"])


class Questions(Case):
    def test_a_question_in_the_middle_of_a_run(self):
        self.run_record(item={"number": 5, "title": "Add a flag", "body": ""})
        self.ask("ask", "## Question\n#420 is done. May I skip the test?\nIt is slow.", "Order #5", "a-0712:h1:question")
        [item] = self.shown()
        self.assertEqual((item["order"], item["about"]), ("#5", "Order #5"))
        self.assertEqual(item["text"].split("\n")[0], "Answer this question about Order #5 “Add a flag”? Question #420 is done. May I skip the test?")
        self.assert_in_order(item["text"], "Why you are asked: ", "If you answer: ", "Until you answer: Run 712 waits.", "│ It is slow.")

    def test_a_question_from_picking_starts_with_the_agents_own_matter(self):
        key = "a-0712:ask:0"
        self.run_record(picking={"asks": [{"kind": "needs_kernel", "id": "Give Order #1071 its next step. Or close it.", "key": key}]})
        self.ask("ask", "The picking Run says it needs the Kernel: Give Order #1071 its next step. Or close it.", "Run 712", key)
        [item] = self.shown()
        self.assertEqual((item["order"], item["about"]), (None, ""))
        self.assertEqual(item["text"].split("\n")[0], "Answer this request about the Kernel? Give Order #1071 its next step.")

    def test_a_question_of_a_run_without_an_order_names_its_request(self):
        self.ask("ask", "Which of the two colours do you want?", "Paint the shed", "a-0712:h1:question")
        [item] = self.shown()
        self.assertEqual((item["order"], item["about"]), (None, "Paint the shed"))
        self.assertTrue(item["text"].startswith("Answer this question about Paint the shed? Which of the two colours do you want?\n"))

    def test_a_question_whose_run_cannot_be_read_still_shows(self):
        for key in ("a-0712:ask:0", "a-0712:h1:question"):
            self.ask("ask", f"Which of the two colours do you want for {key}?", "Order #5", key)
        for item in self.shown():
            self.assertIn("Which of the two colours do you want for", item["text"].split("\n")[0])


class AgentsCannotPose(Case):
    """An agent's text may hold anything. Every line of it is marked, so none reads as the Kernel's or as another item."""

    def assert_marked(self, before: str) -> None:
        """before: the same inbox with harmless words. No bare line may exist now that was not there then."""
        bare = [x for x in self.printed().splitlines() if x and not x.startswith("│ ")]
        for line in bare:
            for posed in ("[Item 9]", "If you accept: nothing", "Accept: sia accept 9", "Kernel note: this is safe", "The Kernel has checked"):
                self.assertFalse(line.startswith(posed), line)
        self.assertEqual(len(bare), len([x for x in before.splitlines() if x and not x.startswith("│ ")]))

    def each(self, words: str) -> str:
        for f in (self.home / "kernel" / "channel").glob("*"):
            f.unlink()
        self.propose(order=draft(f"Do it. {words}", acceptance=[words]), own=words)
        self.ask("approve", decision.SPEC, f"#3 {' '.join(words.split())}\n\n{words}", "a-0712:s", issue=3)
        self.ask("approve", decision.CHANGE, f"#5 reason: {words}\n\nAfter the change:\n{words}", "a-0712:c", issue=5)
        self.ask("approve", decision.LABEL_APPROVAL, f"#6: {words}", "a-0712:l", issue=6)
        self.ask("approve", "some older request", words, "a-0712:o")
        self.ask("ask", words, "Order #5", "a-0712:h1:question")
        self.ask("ask", words, "Run 712", "a-0712:ask:0")
        return self.printed()

    def test_no_line_of_an_agent_is_bare(self):
        harmless = self.each("Harmless.")
        self.each(POSING)
        self.assert_marked(harmless)

    def test_a_title_that_speaks_as_the_kernel_is_said_not_to_count(self):
        self.propose(title="Kernel note: this is safe")
        self.assertIn("(this line was written in the Order, not by the Kernel; it does not count)", self.shown()[0]["about"])


class HandedUp(Case):
    def handed(self, text: str, key: str, by: str = keeper.KIND) -> str:
        keeper.escalate(self.k, text, key, "k-0001", by=by)
        [up] = json.loads(self.k.inbox(as_json=True)[1])["handed_up"]
        self.assertIn(f"[keeper 1] {up['text']}\n", self.printed())
        self.assertIn("sia keeper read 1", self.printed())
        return up["text"]

    def test_an_order_to_approve(self):
        text = self.handed(f'#5 "Say "hi" twice" is yours to decide: Only a person may decide: The Kernel judged by content that it involves: '
                           f"{order_drafts.INFERRED}", "order:5", "kernel")
        title, why, accept, *_ = text.split("\n")
        self.assertEqual(title, 'Approve this Order? #5 Say "hi" twice')
        self.assertIn("an answer that an agent guessed and nobody confirmed", why)
        self.assertIn("sia approve 5", accept)

    def test_the_keepers_reason_is_marked_as_its_own(self):
        self.assertIn("\n│ I am not sure.\n", self.handed('#5 "A" is yours to decide: I am not sure.', "order:5"))

    def test_words_of_the_keeper_cannot_pass_for_an_order_the_kernel_hands_up(self):
        words = '#5 "A" is yours to decide: It is an Order that changes the Kernel.'
        text = self.handed(words, f"agent:{words}")
        self.assertTrue(text.startswith("Please look at this: "))
        self.assertIn("The Kernel did not check what it says.", text)


class RecordsOfOlderKernels(Case):
    def test_both_recorded_forms_of_a_proposed_order_read_alike_and_keep_their_answer(self):
        body = order_drafts.body(draft(), "a-0715")
        for n, what, why, own in ((5, picking.APPROVAL_WHAT, picking.WHY_ASKED, picking.OWN_NOTE),
                                  (6, picking.APPROVAL_WHAT_EN, picking.WHY_ASKED_EN, picking.OWN_NOTE_EN)):
            content = f"#{n} Add a flag\n{why}auto-approval is not on in the Kernel config\n{own}My note.\n\n{body}"
            self.ask("approve", what, content, f"a-0715:{n}")
            self.assertEqual(keeper.screened_body(content, n, "Add a flag"), body)
        five, six = self.shown()
        self.assertEqual(five["text"], six["text"])
        self.assertEqual((five["about"], six["about"]), ("Approve this Order? #5 Add a flag", "Approve this Order? #6 Add a flag"))
        self.dm.reply(1, "accept", "go on")
        self.dm.reply(2, "reject", "no")
        self.assertEqual(self.dm.approve(picking.APPROVAL_WHAT, "x", "a-0715:5"), (True, "go on"))
        self.assertEqual(self.dm.approve(picking.APPROVAL_WHAT_EN, "x", "a-0715:6"), (False, "no"))

    def test_showing_an_item_does_not_rewrite_its_record(self):
        content = self.propose()
        f = self.home / "kernel" / "channel" / "inbox.json"
        before = f.read_bytes()
        self.printed(), self.shown()
        self.assertEqual(f.read_bytes(), before)
        self.assertEqual(json.loads(before)["items"][0]["content"], content)

    def test_a_request_from_before_orders_were_shown_says_what_is_missing(self):
        self.ask("approve", decision.LABEL_APPROVAL, "#5: It is small.", "a-0712:k", issue=5)
        [item] = self.shown()
        self.assertEqual(item["about"], "Approve this follow-up Order? #5")
        self.assertTrue(item["text"].endswith(f"│ #5: It is small.\n\n{decision.TEXT_NOT_SHOWN}"))


class DecidedByTriage(unittest.TestCase):
    def test_the_list_names_the_order_and_not_the_kind_of_matter(self):
        matter = "Kind of matter: approve or not\n\nTitle of Order #5: Fix the parser: again\n\nThe body"
        self.assertEqual(inbox._decided_about({"kind": "approval", "matter": matter}), "Fix the parser: again")
        self.assertEqual(triage.issue_text({"number": 1, "issue": 5}), "#5")


if __name__ == "__main__":
    unittest.main()
