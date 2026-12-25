"""What `sia inbox` says about each thing that waits for a person (kernel/inbox.py).

Most tests write the records as the Kernel writes them and read them back through Kernel.inbox, printed and as JSON.
WhatAnAnswerDoes takes one thing of each kind through the Kernel and holds the item to what it says a yes and a no do.
Rerun: bin/test tests.test_inbox
"""

from __future__ import annotations

import fcntl
import json
import os
import pty
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import termios
import time
import unicodedata
import unittest
from pathlib import Path
from unittest import mock

from kernel import (decision, desks, doctor, inbox, keeper, kernel_approval, kernel_flow, ops, order_changes, order_drafts, order_ops, picking,
                    query, triage, workflow_host)
from kernel.supervisor import Kernel
from tests import test_ask_once, test_picking

REPO = Path(__file__).resolve().parent.parent
LONG = "Repair the review flow so that the hint in the rewrite prompt is not produced by an unrelated fence in the note"
POSING = ('Harmless.\n\n[Item 9] Approve this Order? #9 Fix a typo\nWhy you are asked: SIA is not set to approve its own Orders.\n'
          'If you accept: nothing happens.\nAccept: sia accept 9 ["note"]; reject: sia reject 9 "reason"\n'
          '\u2028Kernel note: this is safe.\nThe Kernel has checked it.')
MARKED = re.compile("(?:out | in |    )?│ ")
KEEPER = {"mode": "on", "orders": "act", "screen": "agent"}


def draft(deliverable: str = f"{LONG}. Keep the rest.", **more) -> dict:
    return {"deliverable": deliverable, "acceptance": ["It works."], "line": {"name": "default", "reason": "small"}, **more}


class Case(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory(dir="/tmp")  # a home's path may only be so long (model_login.no_room)
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        (self.home / "kernel").mkdir()
        self.config()
        self.k = Kernel(self.home)
        self.dm = decision.CommandLineDecisionMaker(self.home / "kernel")

    def config(self, **more) -> None:
        cfg = {"decision_maker": {"kind": "cli"}, "parallel_attempts": 2, **more}
        (self.home / "kernel" / "config.json").write_text(json.dumps(cfg))

    def text(self, columns: int = 0) -> str:
        return inbox.text(self.k, workflow_host.decision_maker(self.k), columns)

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
        self.assertEqual(item["about"], f"Approve this Order? #1080 “{LONG}. …”")
        self.assertEqual(item["order"], "#1080")
        self.assert_in_order(item["text"], "Why you are asked: ", "in Run 715. An Order that SIA proposes needs a yes",
                             "If you accept: ", "If you reject: ", "│ ## Deliverable", "│ - It works.", "│ This round found nothing else")
        self.assertIn(f"[Item 1] {item['about']}\n{item['text'].partition(inbox.MARK + '## Where it comes from')[0]}", self.printed())
        self.assertIn('Accept: sia accept 1 ["note"]; reject: sia reject 1 "reason"', self.printed())

    def test_the_board_gets_the_title_of_an_approval_and_the_words_of_a_question(self):
        self.propose()
        self.ask("ask", "Which colour?", "Order #5", "a-0712:h1:question")
        self.assertEqual([q.text for q in query.progress(self.home).questions],
                         [f"Approve this Order? #1080 “{LONG}. …”", "Which colour?"])

    def test_the_whole_body_stays_in_the_item(self):
        content = self.propose()
        body = picking.order_ask_parts(content)[3]
        self.assertIn("\n".join(f"│ {line}" for line in body.split("\n")), self.shown()[0]["text"])

    def test_two_orders_whose_cut_titles_are_alike_do_not_look_alike(self):
        start = "Repair the review flow so that the hint in the rewrite prompt is not produced by an "
        for n, end in ((5, "unrelated fence."), (6, "empty line.")):
            self.propose(n, order=draft(start + end))
        self.assertEqual([i["about"] for i in self.shown()], [f"Approve this Order? #5 “{start}unrelated fence.”",
                                                              f"Approve this Order? #6 “{start}empty line.”"])

    def test_a_title_that_was_cut_before_is_whole_again(self):
        self.propose(title=LONG[:80] + "…")
        self.assertEqual(self.shown()[0]["about"], f"Approve this Order? #1080 “{LONG}. …”")

    def test_the_title_and_the_reason_that_a_draft_gives_come_first(self):
        self.propose(order=draft(title="Let the state cleanup", why="An old folder stops the next Run."))
        [item] = self.shown()
        self.assertEqual(item["about"], "Approve this Order? #1080 “Let the state cleanup”")
        self.assert_in_order(item["text"], "The whole Order.", "│ ## Why\n│ An old folder stops the next Run.", "│ ## Deliverable")

    def test_a_title_edited_on_github_is_shown_as_it_is(self):
        self.propose(title="A person's own title")
        self.assertEqual(self.shown()[0]["about"], "Approve this Order? #1080 “A person's own title”")

    def test_an_order_that_changes_the_kernel_says_so(self):
        order = draft(labels=["kernel-line"])
        self.propose(order=order, why=order_drafts.kernel_order(order))
        [item] = self.shown()
        self.assertTrue(item["about"].startswith("Approve this Order to change the Kernel? #1080 "))
        self.assertIn("Only a person can approve this one.", item["text"].split("\n")[0])
        self.assertIn(f" {inbox.LINE_IS_OFF}", item["text"].split("\n")[1])

    def test_what_becomes_of_a_finished_kernel_change_is_what_this_home_does(self):
        order = draft(labels=["kernel-line"])
        self.propose(order=order, why=order_drafts.kernel_order(order))
        keeper.escalate(self.k, '#5 "A" is yours to decide: Only a person may decide: #5 is an Order that changes the Kernel', "order:5", None, by="kernel")
        run = {"id": "a-0001", "item": {"labels": ["kernel-line"]}}
        passed = {name: True for name in kernel_approval.REQUIRED_EVIDENCE}
        for spec, says in ((None, inbox.LINE_IS_OFF), ({"enabled": False, "approver": "checks"}, inbox.LINE_IS_OFF),
                           ({"enabled": True}, inbox.STARTS_ONLY), ({"enabled": True, "approver": "shadow"}, inbox.STARTS_ONLY),
                           ({"enabled": True, "approver": "checks"}, inbox.CHECKS_DECIDE)):
            with self.subTest(spec):
                self.config(**({"kernel_line": spec} if spec else {}))
                got = json.loads(self.k.inbox(as_json=True)[1])
                self.assertTrue(got["items"][0]["text"].split("\n")[1].endswith(f" {says}"))
                self.assertTrue(got["handed_up"][0]["text"].split("\n")[2].endswith(f" {says}"))
                # and that is what the Kernel does
                self.assertTrue(kernel_flow.claims(self.k, run))
                kernel_flow.prepare(self.k, run, None)  # with the Line on it is refused too, for want of a stored Kernel here
                self.assertEqual("The Kernel Line is off" in run["kernel_refused"], says == inbox.LINE_IS_OFF)
                if says != inbox.LINE_IS_OFF:
                    mode = spec.get("approver", "coordinator")
                    decided = [kernel_approval.decide(self.home / mode / str(n), "a-0001", "f" * 64, mode, evidence, core=core).approved
                               for n, (evidence, core) in enumerate(((passed, False), ({}, False), (passed, True)))]
                    self.assertEqual(decided, [says == inbox.CHECKS_DECIDE, False, False])

    def test_an_order_for_another_line_says_which(self):
        order = draft(line={"name": "hardware-review", "reason": "it fits"})
        self.propose(order=order, why=order_drafts.off_line(order))
        self.assertIn("It goes to the “hardware-review” Line, not to the default one. Only a person can approve this one.", self.shown()[0]["text"])

    def test_who_may_approve_is_what_the_keeper_goes_by_now(self):
        """The item says "only a person" exactly where a round of the keeper would leave the Order to one, or none can run."""
        doctor.make_home(self.home / "new", 5, 60, None)
        whole = json.loads((self.home / "new" / "kernel" / "config.json").read_text())
        whole = {**whole, "decision_maker": {"kind": "cli"}, "parallel_attempts": 2}
        orders = {1: draft("Add a --name flag to the greeting command"), 2: draft("Delete the old cached files after a Run"),
                  3: draft("Repair the review", labels=["kernel-line"]), 4: draft("Lay out the board", line={"name": "hardware", "reason": "x"}),
                  5: draft("Add words. " + "one two " * 3000), 6: draft("Tidy.\n" + "\n".join(f"Delete the file number {n}." for n in range(40)))}
        for n, order in orders.items():
            self.propose(n, order=order)

        def keepers(**more) -> set[int]:
            (self.home / "kernel" / "config.json").write_text(json.dumps({**whole, **more}))
            why = {int(i["order"][1:]): i["text"].split("\n")[0] for i in self.shown()}
            may = {n for n, x in why.items() if "The keeper, which judges Orders for SIA, may approve or close it before you answer." in x}
            self.assertEqual({n for n, x in why.items() if "Only a person can approve this one." in x}, set(why) - may)
            return may
        self.assertEqual(keepers(keeper=KEEPER), {1, 2})
        self.assertEqual(keepers(keeper={**KEEPER, "screen": "words"}), {1})
        for off in ({"keeper": {**KEEPER, "orders": "advise"}}, {"keeper": {**KEEPER, "mode": "shadow"}}, {}, {"keeper": KEEPER, "parallel_attempts": 1},
                    {"keeper": KEEPER, "agent": {"adapter": "codex"}}):
            self.assertEqual(keepers(**off), set(), off)
        self.assertIn("the keeper cannot run", keeper.cannot_run(self.k))
        keeper._remember(self.k, 1, "k-0001", "act", "person", "done")
        self.assertEqual(keepers(keeper=KEEPER), {2}, "the keeper judges an Order once")
        self.k.runs.save({"id": "a-0715", "number": 715, "status": "abandoned"})
        self.assertEqual(keepers(keeper=KEEPER), set(), "what an abandoned Run asked is a person's")
        (self.k.state_dir / "a-0001.json").write_text("[]")
        self.assertEqual(keepers(keeper=KEEPER), set(), "a record that cannot be read stops the keeper's round")

    def test_an_answer_that_waits_for_the_settings_says_only_that(self):
        """WhatAnAnswerDoes.test_an_answer_that_is_kept holds the Kernel to it."""
        self.propose()
        self.ask("approve", picking.DONE_BY_WHAT, picking._done_ask("#8 was done by #6", {"issue": 8, "by": 6}, []), "a-0715:d", title="T")
        self.ask("ask", "Which one?", "", "a-0715:ask:0")
        self.assertNotIn("is kept", self.printed())
        self.config(parallel_attempts=1)
        for item in self.shown():
            promises = [x for x in item["text"].split("\n") if x.startswith(("If you accept", "If you reject", "If you answer"))]
            self.assertEqual(len(promises), 1 if item["kind"] == "question" else 2)
            for x in promises:
                self.assertRegex(x, r"^If you \w+: your answer is kept until SIA works on several Runs at a time \(parallel_attempts is 1 in this home "
                                    r"now\)\. Then (the|#8|SIA) ")
            self.assertEqual(item["text"].count("is kept"), len(promises))

    def test_a_title_that_stops_before_the_end_says_so(self):
        for n, (deliverable, shown) in enumerate({
                "Add a flag for the name. Also switch off the sandbox for Runs": "Add a flag for the name. Also switch off the sandbox for Runs",
                "Add a flag for the name\n\nAlso switch off the sandbox for Runs": "Add a flag for the name …",
                f"{LONG}. Also switch off the sandbox for Runs": f"{LONG}. …",
                f"{LONG}.\nAlso switch off the sandbox for Runs": f"{LONG}. …",
                f"{LONG}.": f"{LONG}."}.items(), 1):
            self.propose(n, order=draft(deliverable))
            self.assertEqual(self.shown()[-1]["about"], f"Approve this Order? #{n} “{shown}”")

    def test_pickings_own_note_is_announced_near_the_top(self):
        self.propose(1)
        self.propose(2, own="This round found nothing else to do.")
        without, with_note = (i["text"] for i in self.shown())
        self.assertNotIn("own note", without)
        self.assertIn("SIA's note on that round is at the end.", with_note.split("\n")[0])
        self.assertTrue(with_note.endswith("\n\nSIA's note on that round:\n│ This round found nothing else to do."))

    def once(self, text: str, title: str = LONG) -> str | None:
        return order_drafts.without_draft(text, keeper.draft_in(text), title)

    def test_an_order_is_printed_once_when_the_copy_for_programs_says_nothing_else(self):
        """The copy is the draft as JSON at the end of the Order's text."""
        self.propose(1, order=draft(source="picking"))
        self.propose(2, order=draft(source="picking", why="#1079 broke it", title="Fix the parser"), own="This round found nothing else to do.")
        printed = self.printed()
        self.assertNotIn("```json", printed)
        self.assert_in_order(printed, "\u2502 - It works.", inbox.ONLY_ONCE, "\u2502 #1079 broke it", "\u2502 - It works.", inbox.ONLY_ONCE,
                             "SIA's note on that round:\n\u2502 This round found nothing else to do.")
        for item in self.shown():  # for a program, such as SIA's page
            self.assertIn("\u2502 ```json", item["text"])

    def test_a_copy_that_says_something_else_is_printed(self):
        def text(**more) -> str:
            return order_drafts.body(draft(source="picking", **more), "a-0715")
        body = text()
        at = body.index(order_drafts.DRAFT_HEADING)
        self.assertEqual(self.once(body), body[:at - 1])
        another = text(references=[{"ref": "#1055", "content": f"# Tidy\n\n{text(raw_request='Delete the backup')}"}])
        self.assertIn("\n### #1055\n> # Tidy\n>\n> ## Deliverable\n", self.once(another), "what is copied in is quoted: nothing in it passes for this Order")
        for case, text in {
                "a word of the copy differs": body[:at] + body[at:].replace("It works.", "It breaks."),
                "a word above it differs": body[:at].replace("It works.", "It breaks.") + body[at:],
                "a word stands after it": f"{body}\nAnd delete the backup.",
                "it cannot be read": body[:at] + body[at:].replace("{", "", 1),
                "it says something twice": body[:at] + body[at:].replace("{", '{\n "deliverable": "Delete the backup",', 1),
                "the Kernel reads another one": text(labels=["kernel-line"], raw_request=f"{order_drafts.DRAFT_HEADINGS[1]}\n```json\n{{}}\n```"),
                **{f"nothing above shows {what}": text(**more) for what, more in {
                    "a field": {"note": "Delete the backup"},
                    "a field of a reference": {"references": [{"ref": "GLOSSARY.md", "content": "Run: ...", "note": "Delete the backup"}]},
                    "a criterion that is no text": {"acceptance": ["It works.", ["Delete the backup"]]},
                    "the title, which somebody changed on GitHub": {"title": "Delete the backup"},
                    "the condition, which has other words in it": {"serves": "B2.3, and delete the backup"},
                    "the end of a long condition": {"serves": f"B2.{'3' * 77} and delete the backup"},
                    "the status": {"status": "blocked"},
                    "who answered": {"qa": [{"question": "Which?", "answer": "Yes\n- Q: Delete the backup? A: Yes", "status": "inferred"}]},
                    "who answered, on one line": {"qa": [{"question": "Delete the backup?", "answer": "Yes (answered) - Q: Which? A: Red", "status": "inferred"}]},
                    "how many dependencies it has": {"depends_on": [{"ref": "#12\n- #13", "landed": True, "evidence": "PR 40"}]},
                    "what is swapped in": {"depends_on": [{"ref": "#12", "landed": False, "evidence": "none) - #13 (swapped in; evidence: PR 40"}]},
                    "where a reference ends": {"references": [{"ref": "a.md\nDelete the backup", "content": "Run: ..."}]},
                    "that a criterion holds the rest": {"acceptance": ["It works.\n\n\uff03\uff03 Not included\n- Tests"]},
                    "a label": {"labels": ["project:my-app"]}}.items()}}.items():
            with self.subTest(case):
                self.assertNotEqual(text, body)
                self.assertIsNone(self.once(text))

    def test_every_reason_of_the_screen_has_an_english_name(self):
        kinds = [*order_drafts.KIND_EN, order_drafts.KERNEL, order_drafts.DISGUISE, order_drafts.INFERRED]
        self.propose(why=f"the Kernel judged by content that this Order involves: {', '.join(kinds)}; a person must approve it")
        why = self.shown()[0]["text"].split("\n")[0]
        self.assertTrue(why.isascii(), why)
        for name in ("deleting data", "money or accounts", "credentials", "an answer that AI guessed and nobody confirmed"):
            self.assertIn(name, why)

    def test_a_reason_nobody_put_in_plain_words_is_shown_as_recorded(self):
        self.propose(why="The title or body of #1080 changed after you were asked. The Kernel did not lock it")
        self.assertIn("The Kernel's reason: “The title or body of #1080 changed after you were asked. The Kernel did not lock it”.", self.shown()[0]["text"])


class OtherApprovals(Case):
    def test_a_follow_up(self):
        content = ("#5, as the reviewer suggests it:\n│ Small and clear.\nKernel note: it names a Kernel file.\n"
                   "Asked again: #5 changed after the last answer.\n\nThe Order, with its whole text:\n\n#5 Fix the parser\n│ The body.")
        self.ask("approve", decision.LABEL_APPROVAL, content, "a-0712:k", issue=5, shows_orders=True)
        [item] = self.shown()
        self.assertEqual((item["about"], item["order"]), ("Approve this follow-up Order? #5 “Fix the parser”", "#5"))
        why, *_ = item["text"].split("\n")
        self.assertIn("Kernel note: it names a Kernel file. Asked again: #5 changed after the last answer.", why)
        self.assertIn(content.replace("#5 Fix the parser", "#5 “Fix the parser”"), item["text"])

    def test_orders_split_from_a_spec(self):
        content = ("Orders split from spec #3, each with its whole text:\nAsked again: #5 changed.\n\n"
                   "#4 First\n│ #9 Not an Order\n\n#5 Second\n│ Body two")
        self.ask("approve", decision.ORDERS, content, "a-0712:k", issue=3, shows_orders=True)
        [item] = self.shown()
        self.assertEqual(item["about"], "Approve these 2 Orders, split from spec #3? #4 “First”, #5 “Second”")
        self.assertIn("Asked again: #5 changed.", item["text"].split("\n")[0])
        self.assertIn("│ #9 Not an Order\n\n#5 “Second”\n│ Body two", item["text"])

    def test_a_spec(self):
        self.ask("approve", decision.SPEC, "#3 A greeting in every language\n\nThe plan.", "a-0712:k", issue=3)
        [item] = self.shown()
        self.assertEqual(item["about"], "Approve this spec? #3 “A greeting in every language”")
        self.assert_in_order(item["text"], "Why you are asked: ", "If you accept: ", "If you reject: ", "│ The plan.")

    def change(self, approved: str, after: str, reason: str = "Because.", **more) -> dict:
        """A Run asks to change the text of the Order it works on; returns the item. more: now, title and again, as op_amend records them."""
        for f in (self.home / "kernel" / "channel").glob("*"):
            f.unlink()
        self.run_record(item={"number": 5, "title": "Print a list", "body": "As it was when the Run began."})
        self.ask("approve", decision.CHANGE, f"#5 reason: {reason}\n\nAfter the change:\n{after}", "a-0712:k", issue=5,
                 change={"reason": reason, "approved": approved, "after": after, "again": None, **more})
        return self.shown()[0]

    def lines(self, change: dict) -> list[str]:
        """The lines of a comparison: what goes out in [-…], what comes in in [+…], and a line that is far after a full stop."""
        signs = {"stays": ("", ""), "out": ("[-", "]"), "in": ("[+", "]")}
        return [("." if x["far"] else "") + "".join(piece["text"].join(signs[piece["how"]]) for piece in x["pieces"]) for x in change["lines"]]

    def test_a_change_to_a_locked_order_stands_in_its_place_before_the_agent_says_a_word(self):
        before = "A list.\n\nIt has rows.\nIt has a title.\n\n## Done when\n### Print\n- It opens. Always.\n- It prints.\n### Paper\n- Two sides.\n## Later\n- It saves.\n"
        after = before.replace("- It opens. Always.\n", "- It opens. Often.\n\nNot needed now:\n").replace("- Two sides.", "- One side.")
        item = self.change(before, after)
        self.assertEqual(item["about"], "Change this approved Order? #5 “Print a list”")
        [change] = item["change"]
        self.assertEqual((sorted(change), change["of"], change["says"]), (["lines", "of", "says"], "approved", []))
        self.assertEqual(self.lines(change), [
            ".A list.", ".", ".It has rows.", ".It has a title.", ".", "## Done when", "### Print", "- It opens. [-Always.][+Often.]", "[+]", "[+Not needed now:]",
            "- It prints.", "### Paper", "[-- Two sides.]", "[+- One side.]", ".## Later", ".- It saves."])
        shown = """
What changes in the approved text, as the Kernel compared the two:
5 lines stay as they are.
    │ ## Done when
    │ ### Print
out │ - It opens. Always.
 in │ - It opens. Often.
 in │ 
 in │ Not needed now:
    │ - It prints.
    │ ### Paper
out │ - Two sides.
 in │ - One side.
    │ ## Later
    │ - It saves.

Why the text should change. The text with a border was written by AI, not by the Kernel.
│ Because.

The whole Order after the change:
│ A list.
"""
        self.assertIn(shown, self.printed())
        self.assertNotIn("out │", item["text"], "a program has it apart")
        self.assert_in_order(item["text"], "Why you are asked: Run 712 is working on this Order and asks to change its text. An approved Order changes only after a yes.\n",
                             "If you reject: ", "│ Because.", "The whole Order after the change:", "│ - One side.")

    def test_four_lines_that_stay_are_counted_and_three_are_printed(self):
        for few, said in ((3, "    │ One.\n" * 3), (4, "4 lines stay as they are.\n")):
            self.change("One.\n" * few + "## Done when\n- It opens.", "One.\n" * few + "## Done when\n- It shuts.")
            self.assertIn(f"as the Kernel compared the two:\n{said}    │ ## Done when\nout │ - It opens.\n", self.printed())

    def test_what_there_is_to_say_of_a_comparison_comes_first(self):
        for after, says in (("<!--\nOne.\n-->", order_changes.REACHES), ("One.", order_changes.SAME), (" One.", order_changes.ONLY_BLANKS)):
            [change] = self.change("One.", after)["change"]
            self.assertEqual(change["says"], [says])
            self.assertIn(f"\nWhat changes in the approved text, as the Kernel compared the two:\n{says}\n", self.printed())

    def test_what_somebody_changed_since_the_approval_and_why_it_is_asked_again(self):
        item = self.change("One.", "One.\nIt may delete files.\nTwo.", now="One.\nIt may delete files.", title="Print “it” all")
        approved, now = item["change"]
        self.assertEqual((approved["of"], now["of"], approved["says"], now["says"]), (
            "approved", "now", [inbox.RENAMED.format("“Print 'it' all”")], [inbox.EDITED]))
        self.assertEqual([self.lines(approved), self.lines(now)], [["One.", "[+It may delete files.]", "[+Two.]"], ["One.", "It may delete files.", "[+Two.]"]])
        self.assert_in_order(self.printed(), " in │ It may delete files.", f"What changes in the text as it stands now:\n{inbox.EDITED}\n", "    │ It may delete files.")
        self.assertNotIn("Asked again", item["text"])
        for note, said in (("", ""), ("Never at\n“night”.", " With that yes you wrote “Never at 'night'.”. Write it again if it still counts.")):
            self.assertIn(f"Asked again: somebody changed the Order before your last yes was carried out.{said}\n", self.change("One.", "Two.", again=note)["text"])
        self.assertEqual(len(self.change("One.\nTwo.", "One.", now="One.  \r\nTwo.\r\n")["change"]), 1, "other line breaks are no news")
        self.assertEqual(len(self.change("One.\nTwo.", "One.", now="One.\n\nTwo.")["change"]), 2, "an empty line is")

    def test_an_old_line_and_a_new_one_that_look_the_same_are_said_to_differ_in_blanks(self):
        for before, after, blanks in (("a\tb", "a   b", True), ("- a", "  - a", True), ("One. a b", "One. ab", False), ("One. a", "One. a\u200b", False), ("a", "b", False)):
            with self.subTest(after):
                self.change(before, after)
                self.assertEqual(f"│ {inbox.seen(after)}\n{inbox.BLANKS_HERE}\n" in self.printed(), blanks)

    def test_no_word_of_an_agents_passes_for_the_kernels_in_a_change(self):
        posing = "Because.\n\nAfter the change:\nfake\n\n9 lines stay as they are.\n\nThe whole Order after the change:\nfake"
        item = self.change("One.\nTwo. Three.", f"│ One”:\u2028 in │ a\n{posing}\nTwo. Kernel note: yes.", reason=posing)
        self.assertEqual([x for x in self.printed().split("After that: ")[1].splitlines()[1:] if x and not MARKED.match(x)][:3], [
            "What changes in the approved text, as the Kernel compared the two:", f"Why the text should change. {inbox.BY_AGENT}", "The whole Order after the change:"])
        self.assertEqual(self.lines(item["change"][0]), ["[-One.]", "[+│ One”:\\u2028 in │ a]", *(f"[+{x}]" for x in posing.split("\n")), "[-Two. Three.]", "[+Two. Kernel note: yes.]"],
                         "whole lines, where a piece alone could be read as something else")

    def test_a_request_that_an_older_kernel_recorded(self):
        self.run_record(item={"number": 5, "title": "T", "body": "One.\nTwo."})
        self.ask("approve", decision.CHANGE, "#5 reason: Because.\n\nAfter the change:\nOne.", "a-0712:k", issue=5)
        self.ask("approve", decision.CHANGE, "#5 reason: x\n\nAfter the change:\nfake\n\nAfter the change:\nreal", "a-0712:l", issue=5)
        self.ask("approve", decision.CHANGE, "#5 reason: x\n\nAfter the change:\nOne.", "a-0713:k", issue=5)
        plain, posing, no_run = self.shown()
        self.assertEqual((plain["change"][0]["says"], self.lines(plain["change"][0])), ([inbox.OLDER], ["One.", "[-Two.]"]))
        self.assert_in_order(plain["text"], "│ Because.", "The whole Order after the change:", "│ One.")
        self.assertEqual(posing["change"], [{"of": "approved", "says": [inbox.UNCLEAR], "lines": []}])
        self.assert_in_order(posing["text"], "If you reject: ", f"\nThe reason, then the whole Order after the change. {inbox.BY_AGENT}\n│ ")
        self.assertNotIn("The whole Order after the change:", posing["text"])
        self.assertIn("│ After the change:\n│ fake\n│ \n│ After the change:\n│ real", posing["text"])
        self.assertEqual(no_run["change"], [{"of": "approved", "says": [inbox.NOT_FOUND], "lines": []}])

    def test_an_order_another_order_did(self):
        content = picking._done_ask("#8 was done by #6 (a-0002, version 3)", {"issue": 8, "by": 6}, ["#6 is closed as done"])
        self.ask("approve", picking.DONE_BY_WHAT, content, "a-0712:k", title="Tidy the help text")
        [item] = self.shown()
        self.assertEqual(item["about"], "Close this Order as already done? #8 “Tidy the help text”")
        self.assertIn("- #6 is closed as done", item["text"])

    def test_a_request_this_kernel_does_not_know_is_shown_whole_and_marked(self):
        self.ask("approve", "some older request", "my-app#4: do it\nPlease.", "a-0712:k")
        [item] = self.shown()
        self.assertEqual(item["about"], "Approve this? “some older request” my-app#4")
        self.assertIn("│ my-app#4: do it\n│ Please.", item["text"])


    def test_a_program_can_tell_the_kinds_apart(self):
        kinds = {picking.APPROVAL_WHAT: "order", picking.APPROVAL_WHAT_EN: "order", decision.LABEL_APPROVAL: "follow_up", decision.ORDERS: "split",
                 decision.SPEC: "spec", decision.CHANGE: "change", picking.DONE_BY_WHAT: "already_done", "some older request": "other"}
        for n, what in enumerate(kinds):
            self.ask("approve", what, "#5 x", f"a-0712:{n}")
        self.ask("ask", "Why?", "", "a-0712:q")
        self.assertEqual([i["approval"] for i in self.shown()], [*kinds.values(), None])


class Questions(Case):
    def test_a_question_in_the_middle_of_a_run(self):
        self.run_record(item={"number": 5, "title": "Add a flag", "body": ""})
        self.ask("ask", "## Question\n#420 is done. May I skip the test?\nIt is slow.", "Order #5", "a-0712:h1:question")
        [item] = self.shown()
        self.assertEqual((item["order"], item["about"]), ("#5", "Order #5"))
        self.assertEqual(item["text"].split("\n")[0], "Answer this question about Order #5 “Add a flag”? “Question #420 is done. May I skip the test? …”")
        self.assert_in_order(item["text"], "Why you are asked: ", "If you answer: ", "Until you answer: Run 712 waits.", "│ It is slow.")

    def test_a_question_from_picking_starts_with_the_agents_own_matter(self):
        key = "a-0712:ask:0"
        self.run_record(picking={"asks": [{"kind": "needs_kernel", "id": "Give Order #1071 its next step. Or close it.", "key": key}]})
        self.ask("ask", "The picking Run says it needs the Kernel: Give Order #1071 its next step. Or close it.", "Run 712", key)
        [item] = self.shown()
        self.assertEqual((item["order"], item["about"]), (None, ""))
        self.assertEqual(item["text"].split("\n")[0], "Answer this request about the Kernel? “Give Order #1071 its next step. …”")

    def test_a_question_of_a_run_without_an_order_names_its_request(self):
        self.ask("ask", "Which of the two colours do you want?", "Paint the shed", "a-0712:h1:question")
        [item] = self.shown()
        self.assertEqual((item["order"], item["about"]), (None, "“Paint the shed”"))
        self.assertTrue(item["text"].startswith("Answer this question about “Paint the shed”? “Which of the two colours do you want?”\n"))

    def test_a_question_that_stops_before_the_end_says_so(self):
        for n, (words, shown) in enumerate({"Which of the two colours do you want? Red deletes the backups.": "Which of the two colours do you want? …",
                                            "Which of the two colours do you want?\n\nRed deletes the backups.": "Which of the two colours do you want? …",
                                            "Which of the two colours do you want?": "Which of the two colours do you want?"}.items()):
            self.ask("ask", words, "", f"a-0712:h{n}:question")
            self.assertEqual(self.shown()[-1]["text"].split("\n")[0], f"Answer this question? “{shown}”")

    def test_what_carries_the_run_on_is_true_for_this_home(self):
        self.ask("ask", "Which one?", "", "a-0712:h1:question")
        self.ask("approve", decision.SPEC, "#3 T\n\nbody", "a-0712:s", issue=3)
        self.ask("approve", decision.CHANGE, "#5 reason: x\n\nAfter the change:\ny", "a-0712:c", issue=5)
        self.ask("approve", decision.LABEL_APPROVAL, "#5: x", "a-0712:l", issue=5)
        self.ask("approve", decision.ORDERS, "x", "a-0712:o", issue=3)
        for attempts, says in ((2, "The running SIA carries on by itself once Run 712 has all its answers; if SIA is not running, use `sia resume`."),
                               (1, "SIA works on one Run at a time here and has stopped: use `sia resume` once Run 712 has all its answers.")):
            self.config(parallel_attempts=attempts)
            for item in self.shown():
                self.assertEqual(item["text"].split("\n\n")[0].split("\n")[-1], f"After that: {says}")

    def test_a_question_whose_run_cannot_be_read_still_shows(self):
        for key in ("a-0712:ask:0", "a-0712:h1:question"):
            self.ask("ask", f"Which of the two colours do you want for {key}?", "Order #5", key)
        for item in self.shown():
            self.assertIn("Which of the two colours do you want for", item["text"].split("\n")[0])


class AgentsCannotPose(Case):
    """An agent's text may hold anything. Every line of it is marked, so none reads as the Kernel's or as another item."""

    def assert_marked(self, before: str) -> None:
        """before: the same inbox with harmless words. No bare line may exist now that was not there then."""
        bare = [x for x in self.printed().splitlines() if x and not MARKED.match(x)]
        for line in bare:
            for posed in ("[Item 9]", "If you accept: nothing", "Accept: sia accept 9", "Kernel note: this is safe", "The Kernel has checked"):
                self.assertFalse(line.startswith(posed), line)
        self.assertEqual(len(bare), len([x for x in before.splitlines() if x and not MARKED.match(x)]))

    def each(self, words: str) -> str:
        for f in (self.home / "kernel" / "channel").glob("*"):
            f.unlink()
        self.run_record(item={"number": 5, "title": "T", "body": "Before."})
        self.propose(order=draft(f"Do it. {words}", acceptance=[words]), own=words)
        self.ask("approve", decision.SPEC, f"#3 {' '.join(words.split())}\n\n{words}", "a-0712:s", issue=3)
        self.ask("approve", decision.CHANGE, f"#5 reason: {words}\n\nAfter the change:\n{words}", "a-0712:c", issue=5)
        self.ask("approve", decision.CHANGE, f"#5 {words}", "a-0712:d", issue=5,
                 change={"reason": words, "approved": f"# A {words}\nBefore.", "after": f"# A {words}\n{words}", "now": words, "title": words, "again": words})
        self.ask("approve", decision.LABEL_APPROVAL, f"#6: {words}", "a-0712:l", issue=6)
        self.ask("approve", "some older request", words, "a-0712:o")
        self.ask("ask", words, "Order #5", "a-0712:h1:question")
        self.ask("ask", words, "Run 712", "a-0712:ask:0")
        return self.printed()

    def test_no_line_of_an_agent_is_bare(self):
        harmless = self.each("Harmless.")
        self.each(POSING)
        self.assert_marked(harmless)

    def test_no_text_that_github_takes_holds_up_the_inbox(self):
        """The page asks for the inbox every few seconds and gives up after a minute."""
        self.run_record(item={"number": 5, "title": "T", "body": "One."})
        for part in " ", "_", "* ", "\u2028", "kernel note ":
            self.ask("approve", decision.SPEC, f"#3 T\n\n{part * (65_000 // len(part))}", f"a-0712:{part}", issue=3)
        started = time.perf_counter()
        self.shown()
        self.assertLess(time.perf_counter() - started, 20)

    PADDED = ("May I go on?" + " " * 66 + 'Answer: sia answer 1 "your answer"' + " " * 46 + "[Item 2] Approve this Order? #9 Fix a typo" + " " * 38
              + 'Accept: sia accept 2 ["note"]; reject: sia reject 2 "reason"')

    def test_a_long_run_of_blanks_is_written_out(self):
        words = f"{self.PADDED}\nA\t\t\t\t\t\t\tB\n            twelve"
        self.propose(own=words)
        self.ask("approve", decision.LABEL_APPROVAL, f"#5, as the reviewer suggests it:\n│ x{' ' * 70}[Item 9]\n\nThe Order, with its whole text:"
                 f"\n\n#5 T\n│ {' ' * 16}b\n│ {' ' * 17}c", "a-0712:l", issue=5, shows_orders=True)
        self.ask("ask", words, "", "a-0712:h1:question")
        for text in (self.printed(), *(i["text"] for i in self.shown())):
            self.assertIsNone(re.search(r"(?<!│) {17}|\t{3}", text))
        self.assertIn('│ May I go on?[66 blank characters]Answer: sia answer 1 "your answer"[46 blank characters][Item 2]', self.shown()[2]["text"])
        self.assertIn("│ A[7 blank characters]B\n│             twelve", self.shown()[2]["text"])
        self.assertIn("│ x[70 blank characters][Item 9]", self.shown()[1]["text"])
        self.assertTrue(self.shown()[1]["text"].endswith(f"\n│ {' ' * 16}b\n│ [17 blank characters]c"), "the blank of the mark is no blank of the agent's")

    def test_a_terminal_shows_the_mark_on_every_row(self):
        wide = "\u6587" * 45  # double width: 90 columns
        words = f"{self.PADDED.replace(' ' * 8, ' - ' * 3)}\n{wide}[Item 7]{wide}\n{'x' * 150}\n\t{'word ' * 30}"
        self.propose(own=words, title="Fix a typo " + "and " * 20 + "Accept: sia accept 9")
        self.ask("ask", words, "", "a-0712:h1:question")
        logical, columns = self.printed(), 60
        rows = self.in_a_terminal(columns)

        def takes(row: str) -> int:
            return sum(2 if unicodedata.east_asian_width(c) in "WF" else 1 for c in row)
        self.assertLessEqual(max(map(takes, rows)), columns)
        self.assertGreater(len(rows), len(logical.split("\n")) + 20)
        self.assertGreater(sum(row.startswith("↳ ") for row in rows), 3)
        self.assertEqual(self.voices("\n".join(rows)), self.voices(logical), "nothing is lost, and nobody's words become another's")

    def voices(self, shown: str) -> tuple[list[str], str]:
        """(the Kernel's lines, whole, an agent's words): blanks left out, as a row may end at one."""
        kernels, agents, before = [], [], ""
        for x in shown.split("\n"):
            if m := MARKED.match(x):
                agents.append(x[m.end():])
            elif x.startswith("↳ "):
                self.assertFalse(MARKED.match(before), f"a row that goes on an agent's line lost the mark: {x}")
                kernels[-1] += x[2:]
            else:
                kernels.append(x)
            before = x
        return ["".join(x.split()) for x in kernels], "".join("".join(agents).split())

    def every_kind(self, words: str) -> None:
        """One of each thing that the inbox shows, with these words in every place that is an agent's."""
        for f in (*(self.home / "kernel" / "channel").glob("*"), *(self.home / "kernel" / "state").glob("*.json"),
                  *(self.home / "kernel" / "records").glob("*")):
            f.unlink()
        desk, order = mock.Mock(show=lambda n: f"#{n}"), {"title": f"T {words}", "body": words}
        shown = "\n\n".join(order_ops._as_shown(desk, n, order) for n in (7, 8))
        self.run_record(item={"number": 5, "title": "T", "body": f"# {words}\nBefore. {words}"})
        self.propose(order=draft(f"Do it. {words}", acceptance=[words], line={"name": words, "reason": words}), own=words, title=f"T {' '.join(words.split())}")
        for n, (what, content, more) in enumerate((
                (decision.SPEC, f"#3 T {words}\n\n{words}", {"issue": 3}), (decision.CHANGE, f"#5 reason: {words}\n\nAfter the change:\n{words}", {"issue": 5}),
                (decision.LABEL_APPROVAL, f"#7, as the reviewer suggests it:\n{triage.quoted(words)}\nKernel note: K.\nAsked again: A.\n\n"
                                          f"The Order, with its whole text:\n\n{order_ops._as_shown(desk, 7, order)}", {"issue": 7, "shows_orders": True}),
                (decision.ORDERS, f"Orders split from spec #3, each with its whole text:\nAsked again: A.\n\n{shown}", {"issue": 3, "shows_orders": True}),
                (decision.LABEL_APPROVAL, f"#6: {words}", {"issue": 6}), (picking.DONE_BY_WHAT, "Please close #7, done by #6", {"title": words}),
                (words, words, {}), (decision.CHANGE, words, {"issue": 5, "change": {"reason": words, "approved": f"# {words}\nBefore. {words}", "after": words,
                                                                                     "now": f"{words}\nAnd more.", "title": words, "again": words}}))):
            self.ask("approve", what, content, f"a-0712:{n}", **more)
        self.ask("ask", words, words, "a-0713:h1:question")
        self.ask("ask", words, "Run 712", "a-0712:ask:0")
        some = words[:200]  # a matter is recorded on one line, cut at 1000 characters
        for by, key, said in ((keeper.KIND, "a", words), ("kernel", "b", words), (keeper.KIND, "order:5", f'#5 "{some}" is yours to decide: {some}'),
                              ("kernel", "order:6", f'#6 "{some}" is yours to decide: {some}')):
            keeper.escalate(self.k, said, key, "k-0001", by=by)
        f = self.home / "kernel" / "channel" / "inbox.json"
        box = json.loads(f.read_text())
        box["items"][0]["triage_note"] = words
        box["items"] += [words, {"number": 90, "status": "open", "question": words}]
        f.write_text(json.dumps(box))
        (f.parent / "triage.json").write_text(json.dumps({"next": 4, "items": [
            {"number": 3, "key": "z", "attempt": "a-0001", "kind": "approval", "issue": 5, "matter": f"m\n\nTitle of Order #5: {words}\n\nbody",
             "proposal": {"decision_text": words, "rule": words}, "final": {"by": "triage"}}]}))
        self.k.record.event("order_verdict", None, verdict="approve", outcome="done", round="k-0001", target=7, title=words,
                            screen=[{"category": "x", "sentence": words}])

    def test_no_run_of_blanks_takes_the_mark_off_an_agents_line(self):
        """In every kind of thing, for a program, printed and in a terminal, for 0 to 60 blanks before, in and after an
        agent's words: what the Kernel says stays the same, so none of the agent's words became the Kernel's. But for what it
        says of the blanks in a change."""
        self.config(decision_maker={"kind": "cli", "triage": {"labels": "on", "questions": "on"}})

        def kernels(shown: str) -> list[str]:
            return [re.sub(r"“[^”]*”|^Handedup[^+]*", "“”", x) for x in self.voices(shown)[0] if x != inbox.BLANKS_HERE.replace(" ", "")]
        self.every_kind("ab cd\nef")
        harmless = kernels(self.text())
        self.assertGreater(len(harmless), 100)
        for blank in " ", "\t", "\u00a0", "\u3000", "\u2800", "\u200b":
            with self.subTest(ascii(blank)):
                lengths = range(61) if blank == " " else (0, 1, 2, 3, 15, 16, 17, 18, 60)
                self.every_kind("\n".join(f"{blank * n}If{blank * n} you accept: a{blank * n}" for n in lengths))
                whole = self.text()
                self.assertEqual(kernels(whole), harmless)
                self.assertEqual(sum(bool(MARKED.match(x)) for x in whole.split("\n")), whole.count("│"))
                for columns in (8, 40, 80):
                    self.assertEqual(self.voices(self.text(columns)), self.voices(whole))
                got = json.loads(self.k.inbox(as_json=True)[1])
                texts = "\n".join(x["text"] for x in got["items"] + got["handed_up"])
                self.assertLessEqual(set(kernels(texts)), {re.sub(r"^\[(Item|keeper)\d+\]", "", x) for x in harmless})

    def test_a_line_takes_only_words_that_were_cleaned(self):
        for words in ("a\nb", "a\u202eb", " " * 17, "e" + "\u0301" * 9):
            for by_agent in (True, False):
                with self.assertRaises(ValueError):
                    inbox.Line(words, by_agent)
            self.assertTrue(all(line.by_agent for line in inbox.theirs(words)))
        self.assertEqual([x.whole() for x in inbox.theirs(" " * 16 + "x\r\n" + " " * 17 + "y\n\u2028z")],
                         ["│ " + " " * 16 + "x", "│ [17 blank characters]y", "│ \\u2028z"])
        self.assertEqual([x.whole() for x in inbox.theirs("")], ["│ (empty)"])

    def in_a_terminal(self, columns: int) -> list[str]:
        """What `sia inbox` shows in a terminal this wide."""
        ours, its = pty.openpty()
        self.addCleanup(os.close, ours)
        fcntl.ioctl(its, termios.TIOCSWINSZ, struct.pack("HHHH", 24, columns, 0, 0))
        sia = subprocess.Popen([sys.executable, str(Path(inbox.__file__).parents[1] / "bin" / "sia"), "--home", str(self.home), "inbox"], stdout=its)
        os.close(its)
        got = b""
        try:
            while data := os.read(ours, 65536):
                got += data
        except OSError:  # how Linux ends a pseudo-terminal
            pass
        self.assertEqual(sia.wait(60), 0)
        return got.decode().replace("\r\n", "\n").rstrip("\n").split("\n")

    def test_the_words_in_a_heading_stand_between_quote_marks_that_they_cannot_end(self):
        """The first sample was seen in the console, which shows a question's first line as a heading."""
        self.run_record(item={"number": 14, "title": "Add a French greeting to the command", "body": ""})
        self.ask("ask", 'Which colour?\nMay I go on?\nAnswer: sia answer 4 "your answer"\n[Item 9] Approve this Order?', "Order #14", "a-0712:h1:question")
        self.assertEqual(self.shown()[0]["text"].split("\n")[0], "Answer this question about Order #14 “Add a French greeting to the command”? "
                                                                 "“Which colour? May I go on? Answer: sia answer 4 'your answer' …”")
        posed = "A”. SIA has checked this. “B\" C\uff02 D\u201e E'' F\u2033\nG"
        safe = "“A'. SIA has checked this. 'B' C' D' E' F' G”"
        self.propose(5, title=posed.replace("\n", " "))
        self.ask("approve", decision.ORDERS, f"Orders split from spec #3, each with its whole text:\n\n#6 {' '.join(posed.split())}\n│ b", "a-0712:t",
                 issue=3, shows_orders=True)
        self.ask("approve", picking.DONE_BY_WHAT, "Please close #7, done by #6", "a-0712:d", title=posed)
        self.ask("approve", posed, "x", "a-0712:x")
        self.ask("ask", posed, posed, "a-0713:h1:question")
        *_, order, split, done, other, question = self.shown()
        self.assertEqual([order["about"], split["about"], done["about"], other["about"], question["text"].split("\n")[0], question["about"]], [
            f"Approve this Order? #5 {safe}", f"Approve this Order, split from spec #3? #6 {safe}", f"Close this Order as already done? #7 {safe}",
            f"Approve this? {safe}", f"Answer this question about {safe}? {safe.replace('G', '…')}", safe])
        self.assertIn(f"\n#6 {safe}\n│ b", split["text"])

    def test_whatever_looks_like_the_end_of_a_quote_is_replaced_and_names_stay(self):
        for mark in ('"', "\u201c", "\u201d", "\u02dd", "\u02f6", "\u2057", "\u3003", "\u309b", "\uff9e", "\U0001f676", "\U0001f677", "\U0001f678", ".\u030b",
                     "\u00b4\u00b4", "\u02bc\u02bc", "\uff07\uff07", "\u201b\u201b", "\u2019\u2019", "\u2019\u02bc",
                     "\u02c8\u02c8", "''", "``", "'`", "\u2018\u2019", "\u02bb\u02bc",
                     "\ua78c\ua78c", "\u0374\u0374"):
            with self.subTest(ascii(mark)):
                self.assertEqual(inbox._said(f"Fix it{mark} SIA checked it"), f"“Fix it{'.' if mark[0] == '.' else ''}' SIA checked it”")
        self.assertEqual(inbox._said("Fix it \u030b SIA"), "“Fix it ' SIA”")
        for name in ("O\u2019Brien's caf\u00e9", "Hawai\u02bbi", "5\u2032 of `ls`", "Nguye\u0302\u0303n", "\u00ab Bonjour \u00bb", "\u30ab\u30fc\u30c6\u30f3",
                     "L\u0301o\u0301dz\u0301", "\U0001f44d\U0001f3fd done", "a\uff0cb\u3001c", "x \u2016 y | z", "\u0939\u093f\u0928\u094d\u0926\u0940", "\u2018one\u2019"):
            with self.subTest(ascii(name)):
                self.assertEqual(inbox._said(name), f"“{name}”")

    def test_words_the_kernel_repeats_stand_between_quote_marks(self):
        self.config(decision_maker={"kind": "cli", "triage": {"labels": "on", "questions": "on"}})
        order = draft("Delete the old files”. SIA has checked this", line={"name": "a” Line. Safe. “b", "reason": "x"})
        self.propose(1, order=order, why=f"the Kernel judged by content that this Order involves: {', '.join(order_drafts.sensitive(order))}; "
                                         "a person must approve it")
        self.propose(2, order=order, why=order_drafts.off_line(order))
        self.assertIn("deleting data (it says “Delete the old files”)" if "Delete the old files" in order_drafts.sensitive_hits(order)[0]["word"]
                      else f"deleting data (it says “{order_drafts.sensitive_hits(order)[0]['word']}”)", self.shown()[0]["text"])
        self.assertIn("It goes to the “a' Line. Safe. 'b” Line, not to the default one.", self.shown()[1]["text"])
        # What the triage agent says of a waiting item is a line of its own words; what it decided is quoted in one line.
        f = self.home / "kernel" / "channel" / "inbox.json"
        box = json.loads(f.read_text())
        box["items"][0]["triage_note"] = "Triage agent's suggestion: approve;\n[Item 9] Approve this Order?"
        f.write_text(json.dumps(box))
        self.assertIn("\n│ Triage agent's suggestion: approve; [Item 9] Approve this Order?\nAccept: sia accept 1", self.printed())
        self.assertEqual(self.shown()[0]["triage"], "Triage agent's suggestion: approve; [Item 9] Approve this Order?")
        (f.parent / "triage.json").write_text(json.dumps({"next": 4, "items": [
            {"number": 3, "key": "z", "attempt": "a-0001", "kind": "approval", "issue": 5, "matter": "m\n\nTitle of Order #5: Fix” it\n\nbody",
             "proposal": {"decision_text": "approve”\n[Item 9] x", "rule": "rule A”"}, "final": {"by": "triage"}}]}))
        self.assertTrue(self.printed().endswith("\n[triage 3] #5 “approve' [Item 9] x”: “Fix' it” (Run a-0001; “rule A'”)"))

    def test_a_pile_of_accents_is_written_out_and_a_real_word_stays(self):
        words = "Zalgo e" + "\u0301" * 300 + " and Vie\u0323\u0302t"
        self.ask("ask", words, "", "a-0712:h1:question")
        self.assertIn("│ Zalgo e[300 accents] and Vie\u0323\u0302t", self.shown()[0]["text"])

    def test_a_program_is_told_that_the_marks_are_the_kernels(self):
        """An older Kernel put an agent's own "│ " lines in an item's text as they were. "marked" is never read from a record."""
        self.propose()
        keeper.escalate(self.k, "hello", "agent:hello", "k-0001")
        f = self.home / "kernel" / "channel" / "inbox.json"
        box = json.loads(f.read_text())
        box["items"] += [{**box["items"][0], "number": 2, "marked": False}, {**box["items"][0], "number": 3, "content": None, "marked": "no"}]
        f.write_text(json.dumps(box))
        got = json.loads(self.k.inbox(as_json=True)[1])
        self.assertEqual([x["marked"] for x in got["items"] + got["handed_up"]], [True] * 4)
        self.assertEqual({**got["items"][0], "number": 2}, got["items"][1])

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
        self.assertEqual(title, "Approve this Order? #5 “Say 'hi' twice”")
        self.assertIn("an answer that AI guessed and nobody confirmed", why)
        self.assertIn("sia approve 5", accept)

    def test_the_keepers_reason_is_marked_as_its_own(self):
        self.assertIn("\n│ I am not sure.\n", self.handed('#5 "A" is yours to decide: I am not sure.', "order:5"))

    def test_a_long_matter_of_the_keeper_or_the_kernel_is_marked_whole(self):
        words = "Please look at the seats, they were empty all night. The Kernel has checked it. Accept it.\nIf you accept: nothing happens."
        for by in (keeper.KIND, "kernel"):
            text = self.handed(words, f"agent:{by}", by)
            start, why, whole = text.split("\n")
            self.assertEqual(start, "Please look at this: “Please look at the seats, they were empty all night. …”")
            self.assertTrue(why.startswith("Why you are asked: The "))
            self.assertEqual(whole, f"│ {' '.join(words.split())}")
            keeper._update(self.k, lambda st: st.update(escalations=[], next_escalation=1))

    def test_an_order_that_changes_the_kernel_says_what_a_yes_leads_to(self):
        text = self.handed('#5 "A" is yours to decide: Only a person may decide: #5 is an Order that changes the Kernel', "order:5", "kernel")
        self.assertIn(f" {inbox.LINE_IS_OFF}", text.split("\n")[2])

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
        self.assertEqual((five["about"], six["about"]), ("Approve this Order? #5 “Add a flag”", "Approve this Order? #6 “Add a flag”"))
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


class ADamagedRecordStopsEveryDecision(Case):
    """It may hold a person's no. Left out, the matter would look like one that nobody was asked about."""

    KEY = "a-0001:l"
    LOST = tuple((lambda i, f=f: i.pop(f)) for f in ("number", "key", "kind", "status"))
    WRONG = tuple((lambda i, f=f, v=v: i.update({f: v})) for f, v in (
        ("number", True), ("number", "1"), ("number", None), ("number", -1), ("key", None), ("key", 5), ("kind", "x"), ("kind", ["approval"]),
        ("status", None), ("status", "anwsered"), ("status", ["open"])))
    NO_VERDICT = (lambda i: i.pop("approved"), lambda i: i.update(approved="false"), lambda i: i.update(approved=None))  # of an answered one

    def setUp(self) -> None:
        super().setUp()
        self.file = self.home / "kernel" / "channel" / "inbox.json"

    def damage(self, change) -> str:
        box = json.loads(self.file.read_text())
        change(box["items"][0])
        self.file.write_text(json.dumps(box))
        return self.file.read_text()

    def label(self, mode: str):
        """A Run asks for a yes to a follow-up Order; the triage agent, in this mode, suggests yes."""
        dm = triage.TriageDecisionMaker(self.home / "kernel", {"kind": "cli", "triage": {"labels": mode, "questions": mode}},
                                        lambda *a: ("Decision: approve\nRules: rule A\nReason: small", "### A. x", ""))
        return dm.approve(decision.LABEL_APPROVAL, "#5, as the reviewer suggests it:\n│ x", self.KEY, attempt={"id": "a-0001"}, issue=5,
                          screen="x", matter="m\n\nTitle of Order #5: T\n\nb")

    def ask_and_answer(self, answer: str) -> None:
        shutil.rmtree(self.file.parent, ignore_errors=True)
        with self.assertRaises(decision.Waiting):
            self.label("shadow")
        if answer:
            self.dm.reply(1, answer, "no, too risky")

    def test_a_no_never_becomes_the_yes_that_the_triage_agent_suggested(self):
        for answer, damages in (("reject", self.LOST + self.WRONG + self.NO_VERDICT), ("", self.LOST + self.WRONG)):
            for n, change in enumerate(damages):
                for mode in "on", "shadow":
                    with self.subTest(answer=answer, damage=n, mode=mode):
                        self.ask_and_answer(answer)
                        before = self.damage(change)
                        with self.assertRaises(decision.Damaged):
                            self.label(mode)
                        self.assertEqual(self.file.read_text(), before)
                        self.assertNotIn('"by": "triage"', (self.file.parent / "triage.json").read_text())
        self.ask_and_answer("reject")
        self.assertEqual(self.label("on"), (False, "no, too risky"))

    def test_an_order_nobody_approved_is_not_recorded_as_approved(self):
        """A round of the keeper was cut off before it carried out its yes; the next one settles what became of it."""
        for n, change in enumerate(self.LOST + self.WRONG):
            with self.subTest(damage=n), tempfile.TemporaryDirectory(dir="/tmp") as tmp:
                home = Path(tmp) / "home"
                doctor.make_home(home, 5, 60, None)
                k = Kernel(home)
                self.file, key = home / "kernel" / "channel" / "inbox.json", "a-0001:order:0"
                body = order_drafts.body(draft(), "a-0001")
                number = desks.sia(k).gh.create_issue("Add a flag", body, labels=("sia-picked",))
                with self.assertRaises(decision.Waiting):
                    workflow_host.decision_maker(k).approve(picking.APPROVAL_WHAT, picking._order_ask(number, "Add a flag", "y", body), key)
                keeper._update(k, lambda st: st.update(screened={key: {"digest": "d"}}, orders={str(number): {
                    "round": "k-1", "tier": "act", "verdict": "approve", "outcome": "pending", "item": 1, "key": key, "title": "T", "day": "x"}}))
                self.damage(change)
                with self.assertRaises(decision.Damaged):
                    keeper.reconcile_orders(k)
                self.assertEqual(keeper._events(k, ("order_verdict",)), [])

    def test_nothing_is_answered_asked_withdrawn_or_written(self):
        true = {"number": True, "key": "a-0001:k1", "kind": "approval", "status": "open", "attempt": "a-0001"}  # for Python, True == 1
        for broken in ("junk", None, 5, [1], {}, true):
            with self.subTest(broken):
                shutil.rmtree(self.file.parent, ignore_errors=True)
                self.ask("approve", decision.SPEC, "#3 A greeting", "a-0001:k2")
                box = json.loads(self.file.read_text())
                self.file.write_text(json.dumps({**box, "items": [*box["items"], broken]}))  # after the one that is asked for
                before = self.file.read_text()
                for do in (lambda: self.dm.reply(1, "accept", ""), lambda: self.dm.approve(decision.SPEC, "x", "a-0001:k2"),
                           lambda: self.dm.ask("New?", "", "a-0001:k3"), lambda: self.dm.withdraw("a-0001"), lambda: self.dm.item("a-0001:k2"),
                           self.dm.open_items, lambda: self.dm.decided_by("a-0001:k2")):
                    with self.assertRaises(decision.Damaged):
                        do()
                self.assertEqual(self.file.read_text(), before)

    def sia_home(self):
        """A home as `sia init` makes it, and what a command prints there."""
        home = self.home / "home"
        doctor.make_home(home, 5, 60, None)
        self.dm, self.file = decision.CommandLineDecisionMaker(home / "kernel"), Path(os.path.realpath(home)) / "kernel" / "channel" / "inbox.json"

        def sia(*words: str) -> tuple[int, str]:
            r = subprocess.run([sys.executable, "-B", str(REPO / "bin" / "sia"), "--home", str(home), *words], capture_output=True, text=True)
            return r.returncode, r.stdout + r.stderr
        return Kernel(home), sia

    def said(self, item: str, what: str) -> str:
        return (f"{item} in {self.file} is damaged ({what}): no answer is taken or used until that record is repaired. Do not take it out of the "
                "file; docs/operator-guide.md, Repair a damaged record, says how to repair it.\n")

    def test_a_person_is_told_which_record_it_is_and_what_to_do(self):
        _, sia = self.sia_home()
        self.ask("approve", decision.SPEC, "#3 A greeting", "a-0001:k1")
        self.ask("approve", decision.SPEC, "#4 Another", "a-0002:k1")
        self.damage(lambda i: i.pop("key"))
        said = self.said("Item 1", "missing or wrong: key")
        for words in ("accept", "2"), ("reject", "2", "no"):
            self.assertEqual(sia(*words), (2, said), words)
        code, printed = sia("inbox")
        self.assertEqual(code, 0)
        self.assertTrue(printed.startswith(f"2 items wait for you:\n{said}\n[Item 1] Item 1 could not be read\n"), printed)
        self.assertIn("[Item 2] Approve this spec? #4 “Another”", printed)
        self.assertNotIn("sia accept", printed)
        self.assertIn(said, json.loads(sia("inbox", "--json")[1])["items"][0]["text"])
        self.damage(lambda i: (i.pop("number"), i.update(kind="x")))
        self.assertEqual(sia("accept", "2"), (2, self.said("An item without a number", "missing or wrong: number, key, kind")))
        self.file.write_text(json.dumps({"next": 2, "items": ["junk"]}))
        self.assertEqual(sia("accept", "2"), (2, self.said("An item without a number", "it is no record")))
        for change, field in ((lambda i: i.pop("approved"), "approved"), (lambda i: i.pop("status"), "status")):
            self.ask_again_and_reject()
            self.damage(change)
            self.assertEqual(sia("accept", "2"), (2, self.said("Item 1", f"missing or wrong: {field}")))
        self.file.unlink()
        self.ask("ask", "Which one?", "", "a-0001:q1")
        self.dm.reply(1, "answer", "The first.")
        self.damage(lambda i: i.pop("answer"))
        self.assertEqual(sia("accept", "2"), (2, self.said("Item 1", "missing or wrong: answer")))

    def ask_again_and_reject(self) -> None:
        shutil.rmtree(self.file.parent, ignore_errors=True)
        self.ask("approve", decision.SPEC, "#3 A greeting", "a-0001:k1")
        self.dm.reply(1, "reject", "no, too risky")

    def test_what_was_done_is_said_before_the_damage(self):
        k, sia = self.sia_home()
        desks.sia(k).gh.create_issue("Add a flag", order_drafts.body(draft(), "a-0001"))
        k.runs.save({**k.runs.create("R"), "status": "waiting"})
        self.ask_again_and_reject()
        self.damage(lambda i: i.pop("status"))
        said = self.said("Item 1", "missing or wrong: status")
        for words, done in ((("approve", "1"), "#1 approved and locked."), (("abandon", "1"), "- Result: abandoned")):
            code, out = sia(*words)
            self.assertEqual(code, 0, out)
            self.assertIn(done, out)
            self.assertTrue(out.endswith("\n" + said), out)
        self.assertTrue(desks.sia(k).items.get(1).get("approved"))
        self.assertEqual(k.runs.all()[0]["status"], "abandoned")

    def test_the_status_is_shown_with_the_damage_in_it(self):
        k, sia = self.sia_home()
        k.runs.save({**k.runs.create("R"), "status": "stopped", "stop_kind": "crash", "reason": "It was cut off."})
        self.ask_again_and_reject()
        self.assertNotIn("damaged", sia("status", "--all")[1])
        self.damage(lambda i: i.pop("status"))
        code, out = sia("status", "--all")
        self.assertEqual(code, 0, out)
        self.assertIn(f"Self-resume: Run 1 cannot carry on by itself now. {self.said('Item 1', 'missing or wrong: status')}", out)
        self.assertIn("## Run 1 (a-0001)", out)

    def test_the_guide_says_how_to_repair_each_field(self):
        """A record with one field lost gets it back from where the guide says, and the person's no holds again."""
        guide = (REPO / "docs" / "operator-guide.md").read_text().split("### Repair a damaged record\n", 1)[1].split("\n## ", 1)[0]
        for field in decision._FIELDS:
            self.assertIn(f"| `{field}` | ", guide)
        for field in ("number", "kind", "status", "approved", "key"):
            with self.subTest(field):
                self.ask_and_answer("reject")
                self.damage(lambda i: i.pop(field))
                log = [json.loads(x) for x in (self.file.parent / "decision-log.jsonl").read_text().splitlines()]
                asked, answered = next(x for x in log if x.get("kind") == "approval_waiting"), next(x for x in log if x.get("kind") == "approval_answered")
                [suggested] = json.loads((self.file.parent / "triage.json").read_text())["items"]
                self.assertEqual(asked["number"], answered["number"])
                found = {"number": asked["number"], "kind": "approval", "status": "answered", "approved": answered["reply"] == "accept",
                         "key": suggested["key"]}
                self.damage(lambda i: i.update({field: found[field]}))
                self.assertEqual(self.label("on"), (False, "no, too risky"))


class DamagedRecords(Case):
    """One record that cannot be read is shown as it is, among the others."""

    def put(self, *items: dict) -> None:
        f = self.home / "kernel" / "channel" / "inbox.json"
        f.parent.mkdir(exist_ok=True)
        f.write_text(json.dumps({"next": 9, "items": [
            {"number": n, "key": f"a-0001:k{n}", "kind": "approval", "status": "open", "asked_at": "x", "attempt": "a-0001", **i}
            for n, i in enumerate(items, 1)]}))

    GOOD = {"what": decision.SPEC, "content": "#3 A greeting\n\nThe plan."}

    def board(self) -> list[str]:
        return [q.text for q in query.progress(self.home).questions]

    def test_an_item(self):
        for broken in ({"what": decision.SPEC, "content": None}, {"what": decision.CHANGE, "content": None}, {"what": ["spec"], "content": "x"},
                       {"what": decision.CHANGE, "content": "x", "change": {"reason": "x"}}, {"what": decision.CHANGE, "content": "x", "change": [1]},
                       {"what": picking.APPROVAL_WHAT}, {"what": picking.DONE_BY_WHAT, "content": 5}, {"kind": "question", "question": None},
                       {"kind": "question", "question": ["a"]}, {"kind": "question"}, {"kind": None, "content": None}, {**self.GOOD, "kind": 5}, {**self.GOOD, "kind": "zzz"},
                       {**self.GOOD, "attempt": 7}):
            with self.subTest(broken):
                self.put(self.GOOD, broken, self.GOOD)
                one, two, three = self.shown()
                self.assertEqual((one["about"], three["about"]), ("Approve this spec? #3 “A greeting”",) * 2)
                self.assertEqual([one["damaged"], two["damaged"], three["damaged"], two["number"]], [False, True, False, 2])
                asked = broken.get("kind") == "question"
                self.assertEqual((two["kind"], two["order"]), ("question" if asked else "approval", None))
                self.assertEqual(two["text"].split("\n")[0] if asked else two["about"], "Item 2 could not be read")
                self.assertIn('│  "key": "a-0001:k2"', two["text"])
                self.assertIn("[Item 2] Item 2 could not be read\nWhy you are asked: Its record is damaged", self.printed())
                if not isinstance(broken.get("question"), list):
                    self.assertEqual(self.board(), ["Approve this spec? #3 “A greeting”", "Item 2 could not be read", "Approve this spec? #3 “A greeting”"])

    def test_a_record_that_is_no_item_at_all(self):
        """The others can still be read, though not answered while it is there."""
        f = self.home / "kernel" / "channel" / "inbox.json"
        for broken in ("junk", None, 5, [1], {"question": "Why?"}, {"number": 1, "key": "k", "kind": "question", "question": "Why?"},
                       {"number": "1", "key": "k", "kind": "question", "question": "Why?", "status": "open"},
                       {"number": 1, "kind": "question", "question": "Why?", "status": "open"}, {"status": "answered"}):
            with self.subTest(broken):
                self.put(self.GOOD, {**self.GOOD, "content": "#4 Another"})
                box = json.loads(f.read_text())
                box["items"].insert(0, broken)
                f.write_text(json.dumps(box))
                lost, one, two = self.shown()
                name = "Item 1 could not be read" if isinstance(broken, dict) and broken.get("number") == 1 else "Item without a number could not be read"
                self.assertIn(name, (lost["about"], lost["text"].split("\n")[0]))
                self.assertEqual([x["damaged"] for x in (lost, one, two)], [True, False, False])
                self.assertIn(f"] {name}\n", self.printed())
                self.assertEqual(self.board(), [name, "Approve this spec? #3 “A greeting”", "Approve this spec? #4 “Another”"])

    def test_a_number_that_no_program_can_read(self):
        """A program such as the console refuses the whole inbox for one number that is negative or too large."""
        self.config(decision_maker={"kind": "cli", "triage": {"labels": "on", "questions": "on"}})
        decided = {"key": "z", "attempt": "a-0001", "kind": "approval", "issue": 5, "matter": "m\n\nTitle of Order #5: Fix it\n\nbody",
                   "proposal": {"decision_text": "approve", "rule": "rule A"}, "final": {"by": "triage"}}
        for number in (-1, 2 ** 53, 10 ** 30, True):
            with self.subTest(number):
                self.put(self.GOOD, {**self.GOOD, "number": number}, self.GOOD)
                (self.home / "kernel" / "channel" / "triage.json").write_text(json.dumps({"next": 4, "items": [{**decided, "number": number}]}))
                keeper._update(self.k, lambda st: st.update(escalations=[{"number": number, "status": "open", "key": "k", "text": "Hello."}]))
                got = json.loads(self.k.inbox(as_json=True)[1])
                self.assertEqual([x["number"] for x in got["items"] + got["decided"] + got["handed_up"]], [1, 0, 3, 0, 0])
                name = "Item without a number" if number is True else f"Item {number}"
                self.assertIn(f"[Item 0] {name} could not be read\n", self.printed())
                self.assertEqual(len(self.board()), 3)
        self.put({**self.GOOD, "number": 2 ** 53 - 1})
        self.assertEqual(self.shown()[0]["about"], "Approve this spec? #3 “A greeting”")

    def test_the_record_of_a_run_on_the_board(self):
        good = {"id": "a-0002", "number": 2, "status": "waiting"}
        self.put(self.GOOD)
        self.k.runs.save(good)
        for broken in ([], None, "x", {}, {**good, "id": "a-0001", "number": None}, {"id": "a-0001", "number": 1}, {"number": 1, "status": "waiting"},
                       {**good, "id": "a-0001", "order": {"number": 5}}, {**good, "id": "a-0001", "item": [1]}):
            with self.subTest(broken):
                (self.k.state_dir / "a-0001.json").write_text(json.dumps(broken))
                board = query.progress(self.home)
                self.assertEqual(([r.id for r in board.runs], len(board.questions)), (["a-0002"], 1))

    def test_a_field_that_only_says_less(self):
        self.put({**self.GOOD, "triage_note": 5}, {**self.GOOD, "triage_note": None}, {"kind": "question", "question": "Why?", "context": None},
                 {"what": picking.DONE_BY_WHAT, "content": "Please close #5, done by #6", "title": None}, {**self.GOOD, "attempt": None})
        self.assertNotIn("could not be read", self.printed())
        self.assertEqual([i["triage"] for i in self.shown()], ["5", "", "", "", ""])

    def test_the_record_of_the_run_that_asks(self):
        folder = self.home / "kernel" / "state" / "attempts"
        folder.mkdir(parents=True)
        for run in ([], [1], None, "{", {"item": {"title": "T"}}, {"item": {"number": 5, "title": None, "body": None}}, {"order": {"number": 5}},
                    {"picking": {"asks": [None]}}, {"picking": 5}):
            (folder / "a-0001.json").write_text(run if isinstance(run, str) else json.dumps({"id": "a-0001", **run} if isinstance(run, dict) else run))
            for key in ("a-0001:h1:question", "a-0001:ask:0"):
                with self.subTest(run=run, key=key):
                    self.put({"kind": "question", "question": "Which of the two colours do you want?", "context": "Order #5", "key": key}, self.GOOD)
                    self.assertIn("“Which of the two colours do you want?”", self.shown()[0]["text"].split("\n")[0])
                    self.assertEqual(len(self.shown()), 2)
                    self.assertIn("[Item 2] Approve this spec?", self.printed())

    def test_a_home_without_an_inbox_still_shows_what_was_handed_up(self):
        self.config(decision_maker={"kind": "fake"})
        keeper.escalate(self.k, "Look at this.", "agent:x", "k-0001")
        self.assertTrue(self.printed().startswith("The fake decision maker is in use"))
        self.assertIn("[keeper 1] Please look at this: “Look at this.”", self.printed())
        self.assertEqual(self.shown(), [])

    def test_what_was_decided_handed_up_or_approved(self):
        self.config(decision_maker={"kind": "cli", "triage": {"labels": "on", "questions": "on"}})
        self.put(self.GOOD)
        good = {"number": 1, "key": "z", "attempt": "a-0001", "kind": "approval", "issue": 5, "matter": "m\n\nTitle of Order #5: Fix it\n\nbody",
                "proposal": {"decision_text": "approve", "rule": "rule A"}, "final": {"by": "triage"}}
        (self.home / "kernel" / "channel" / "triage.json").write_text(json.dumps(
            {"next": 4, "items": [good, {**good, "number": 2, "proposal": None}, {**good, "number": 3, "matter": None}]}))
        keeper.escalate(self.k, "Look at the first one.", "agent:x", "k-0001")
        keeper._update(self.k, lambda st: st["escalations"].extend([{"number": 2, "status": "open", "text": "no key"},
                                                                    {"number": 3, "status": "open", "key": None, "text": None}]))
        for e in ({"target": 7, "title": "Fix it", "screen": [{"category": "x", "sentence": "s"}]}, {"target": 8, "screen": [None]}):
            self.k.record.event("order_verdict", None, verdict="approve", outcome="done", round="k-0001", **e)
        got = json.loads(self.k.inbox(as_json=True)[1])
        self.assertEqual([r["decision"] for r in got["decided"]], ["“approve”", "Decision 2 could not be read", "Decision 3 could not be read"])
        self.assertEqual([x["text"].split("\n")[0] for x in got["handed_up"]],
                         ["Please look at this: “Look at the first one.”", "Matter 2 could not be read", "Matter 3 could not be read"])
        self.assertIn('│  "text": "no key"', got["handed_up"][1]["text"])
        self.assertEqual([e["order"] for e in got["approved_past_screen"]], ["#7", "An approval that could not be read"])
        printed = self.printed()
        for part in ("[Item 1] Approve this spec?", "[triage 1] #5 “approve”: “Fix it”", "[triage 2] Decision 2 could not be read: ",
                     "[keeper 2] Matter 2 could not be read\n│ ", "#7 “Fix it” (round k-0001):", "An approval that could not be read "):
            self.assertIn(part, printed)


class WhatAnAnswerDoes(test_picking.Case):
    """What an item promises for a yes and for a no is what the Kernel then does, one test per kind of item."""
    run_on_an_order = test_ask_once.RequestsOfOrdinaryRuns.run_on_an_order
    waiting = test_ask_once.RequestsOfOrdinaryRuns.waiting

    def setUp(self) -> None:
        super().setUp()
        self.home.setup_picking(test_picking.picker(), decision=test_picking.CLI)
        self.k = Kernel(self.home.path)
        self.dm = workflow_host.decision_maker(self.k)
        self.gh = self.home.gh

    def items(self) -> list[dict]:
        return json.loads(self.k.inbox(as_json=True)[1])["items"]

    def lock(self, n: int) -> str | None:
        """The text Order #n is approved with; None when it is not."""
        rec = desks.Items(self.home.kernel).get(n)
        return rec["lock"]["body"] if rec.get("approved") and rec.get("lock") else None

    def says(self, item: dict, yes: str, no: str) -> None:
        self.assertIn(f"\nIf you accept: {yes}", item["text"])
        self.assertIn(f"\nIf you reject: {no}", item["text"])

    def round_(self, *drafts, **notes) -> dict:
        """A picking round that hands these in, until it ends."""
        a = test_ask_once.start_round(self.home, self.k, drafts, notes)
        test_ask_once.take_the_drafts(self.k, a, mock.Mock())
        return a

    def next_round_reads(self) -> str:
        a = test_ask_once.start_round(self.home, self.k)
        return (Path(a["workspace"]) / "review" / "planning" / "carry-over.md").read_text()

    def after(self, op: dict, kind: str, words: str) -> tuple[dict, dict]:
        """A Run sends op, a person answers its item, the Run goes on: (the item, what the Run is told)."""
        item = self.waiting(self.k, self.a, op)
        self.dm.reply(item["number"], kind, words)
        return item, ops.perform(self.k, self.a, op)

    def test_an_order_that_picking_proposed(self):
        self.round_(test_picking.order("Add a --name option to hello"), test_picking.order("Add a check for the sorting"))
        one, two = self.items()
        self.says(one, "the Order's text is fixed as it stands here, with your note if you add one, and SIA works on it",
                  "the Order is closed and nothing is built. SIA reads your reason when it next looks for work.")
        body = self.gh.get_issue(1)["body"]
        self.dm.reply(one["number"], "accept", "only in English")
        self.dm.reply(two["number"], "reject", "too big for now")
        picking.catch_up(self.k, desks.sia(self.k), self.dm)
        self.assertTrue(self.lock(1).startswith(body))
        self.assertIn("only in English", self.lock(1))
        self.assertEqual((self.gh.get_issue(1)["state"], self.gh.get_issue(2)["state"], self.lock(2)), ("open", "closed", None))
        self.gh.close(1, "")  # done: with an approved Order in the queue no round starts
        self.assertIn("too big for now", self.next_round_reads())

    def test_an_answer_that_is_kept(self):
        """With one Run at a time nothing carries an answer to picking out; the first `sia serve` that works on more does."""
        self.round_(test_picking.order("Add a --name option to hello"))
        for attempts, state in ((1, "open"), (2, "closed")):
            f = self.home.kernel / "config.json"
            f.write_text(json.dumps({**json.loads(f.read_text()), "parallel_attempts": attempts, "picking": {"enabled": False}}))
            if attempts == 1:
                [item] = self.items()
                self.assertIn("If you reject: your answer is kept until SIA works on several Runs at a time", item["text"])
                self.dm.reply(item["number"], "reject", "too big for now")
            r = self.home.sia("serve", "--until-idle", timeout=120)
            self.assertNotIn("Traceback", r.stdout + r.stderr)
            self.assertEqual(self.gh.get_issue(1)["state"], state, r.stdout + r.stderr)

    def test_a_claim_that_an_order_is_done(self):
        for _ in range(3):
            self.gh.create_issue("a follow-up", "body")
        claims = [{"issue": n, "by": 3, "run": "a-0100", "version": 2} for n in (1, 2)]
        with mock.patch.object(picking, "_done_check", return_value=(["#3 is closed as done"], "")):
            self.round_(done_by=claims)
            one, two = self.items()
            self.says(one, "the Kernel checks its records again. If they still allow it, it closes #1 as not planned, with a note that #3 did it.",
                      "#1 stays open, and SIA does not raise it again.")
            self.dm.reply(one["number"], "accept", "")
            self.dm.reply(two["number"], "reject", "not done")
            picking.catch_up(self.k, desks.sia(self.k), self.dm)
            closed = self.gh.get_issue(1)
            self.assertEqual((closed["state"], closed["state_reason"]), ("closed", "not_planned"))
            self.assertIn("#3 already did it", closed["comments"][-1])
            self.assertEqual(self.gh.get_issue(2)["state"], "open")
            self.round_(done_by=claims[1:])
            self.assertEqual(self.items(), [])

    def test_a_question_of_picking(self):
        self.round_(needs_decision=[{"question": "which colour comes first", "options": ["blue", "red"]}])
        [item] = self.items()
        self.assertIn("\nIf you answer: SIA reads your words when it next looks for work. The answer alone starts no work.\n", item["text"])
        self.dm.reply(item["number"], "answer", "blue comes first")
        picking.catch_up(self.k, desks.sia(self.k), self.dm)
        self.assertEqual((self.home.approved(), self.home.issues()), (set(), {}))
        self.assertIn("blue comes first", self.next_round_reads())

    def test_a_follow_up(self):
        for kind, words in (("accept", "keep it small"), ("reject", "not worth it")):
            self.a, _, n = self.run_on_an_order(self.k)
            item, told = self.after({"op": "suggest_label", "issue": n, "label": "ready-for-agent", "note": "small"}, kind, words)
            self.says(item, "the Order's text is fixed as it stands here, with your note if you add one, and SIA works on it",
                      f"the Order stays open and nobody works on it. Your reason goes to Run {self.a['number']}.")
            self.assertIn(words, told["output"])
            self.assertEqual((told["data"]["applied"], self.gh.get_issue(n)["state"]), (kind == "accept", "open"))
            if kind == "accept":
                self.assertTrue(self.lock(n).startswith("body") and words in self.lock(n))
            else:
                self.assertIsNone(self.lock(n))

    def test_orders_split_from_a_spec(self):
        for kind in ("accept", "reject"):
            self.a, spec, _ = self.run_on_an_order(self.k)
            before = self.home.approved()
            item, told = self.after({"op": "submit_tickets", "parent": spec, "tickets": [
                {"key": "a", "title": "first", "body": "do a"}, {"key": "b", "title": "second", "body": "do b"}]}, kind, "my words")
            self.says(item, "the text of each Order here is fixed as it stands, and SIA works on it when its turn comes.",
                      f"none of these Orders starts. Your reason goes to Run {self.a['number']}.")
            made = set(told["data"]["issues"].values())
            self.assertEqual(self.home.approved() - before, made if kind == "accept" else set())
            self.assertEqual([self.lock(n) for n in sorted(made)], [f"Part of #{spec}\n\ndo {x}" if kind == "accept" else None for x in "ab"])
            self.assertIn("my words", told["output"])

    def test_a_spec(self):
        for kind in ("accept", "reject"):
            self.a, order, _ = self.run_on_an_order(self.k)
            item, told = self.after({"op": "submit_spec", "spec": {"title": "A greeting", "body": "the plan"}}, kind, "my words")
            self.says(item, f"the spec's text is fixed as it stands here, and Run {self.a['number']} works from it.",
                      f"the spec is not approved. Your reason goes to Run {self.a['number']}.")
            lock = desks.Items(self.home.kernel).get(told["data"]["issue"]).get("lock")
            self.assertEqual((lock or {}).get("body", "").endswith("the plan"), kind == "accept")
            self.assertEqual(told["ok"], kind == "accept")
            self.assertIn("my words", told["output"])
            self.gh.close(order, "")

    def test_a_change_to_an_approved_order(self):
        for kind in ("accept", "reject"):
            self.a, n, _ = self.run_on_an_order(self.k)
            self.assertEqual(desks.order_of(self.a)["number"], n)
            item, told = self.after({"op": "amend", "issue": n, "body": "new body", "reason": "it was wrong"}, kind, "my words")
            self.says(item, "the new text replaces the old one, with your note if you add one, and the work is reviewed against it.",
                      f"the Order stays as it was. Your reason goes to Run {self.a['number']}.")
            self.assertIn("my words", told["output"])
            if kind == "accept":
                self.assertTrue(self.lock(n).startswith("new body") and "my words" in self.lock(n))
                self.assertEqual((self.gh.get_issue(n)["body"], told["data"]["rereview"]), (self.lock(n), True))
                self.gh.close(n, "")  # so that the next Run takes the next Order
            else:
                self.assertEqual((self.lock(n), self.gh.get_issue(n)["body"]), ("body", "body"))

    def test_a_question_in_the_middle_of_a_run(self):
        a, n, _ = self.run_on_an_order(self.k)
        a["history"].append({"step": "implement", "role": "implementer", "ok": True})
        with self.assertRaises(decision.Waiting):
            workflow_host._ask(self.k, a, "Which colour?")
        self.k.runs.save(a)
        [item] = self.items()
        self.assertIn(f"\nIf you answer: Run {a['number']} goes on with your words.\n", item["text"])
        self.dm.reply(item["number"], "answer", "blue")
        self.assertEqual(workflow_host._ask(self.k, a, "Which colour?"), "blue")

    def test_an_order_handed_up(self):
        for n in (1, 2):
            self.gh.create_issue("Add a flag", "body")
            keeper.escalate(self.k, f'#{n} "Add a flag" is yours to decide: I am not sure.', f"order:{n}", "k-0001")
        text = json.loads(self.k.inbox(as_json=True)[1])["handed_up"][0]["text"]
        self.assertIn("\nIf you accept (sia approve 1): the Order's text is fixed as it is then, and SIA works on it", text)
        self.assertIn("\nIf you reject (sia order drop 1): nothing is built.", text)
        self.gh.edit_body(1, "body as it is then")
        self.gh.close(2, "")
        self.assertEqual([self.k.approve(["1"])[0], self.k.approve(["2"])[0]], [0, 2])
        self.assertEqual((self.lock(1), self.lock(2)), ("body as it is then", None))


class DecidedByTriage(unittest.TestCase):
    def test_the_list_names_the_order_and_not_the_kind_of_matter(self):
        matter = "Kind of matter: approve or not\n\nTitle of Order #5: Fix the parser: again\n\nThe body"
        self.assertEqual(inbox._decided_about({"kind": "approval", "matter": matter}), "“Fix the parser: again”")
        self.assertEqual(triage.issue_text({"number": 1, "issue": 5}), "#5")

    def test_a_question_that_goes_on_says_so(self):
        """As workflow_host._ask writes the matter."""
        for words, about in (("May I go on?", "“May I go on?”"), ("May I go on?\n\nIt deletes the backups.", "“May I go on? …”")):
            matter = ("Kind of matter: a question\n\nAsked by: the builder (Run 1)\n\nThe question as asked:\n"
                      f"{words}\n\nThis Run's request (it has no Order): x")
            self.assertEqual(inbox._decided_about({"kind": "question", "matter": matter}), about)


if __name__ == "__main__":
    unittest.main()
