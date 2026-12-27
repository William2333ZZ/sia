"""Order #1288: SIA's advice on a project's matter goes by that project's goal.

For a thing that comes from a Run of an outside project, the keeper is given the project's name and the goal its Run
recorded, quoted like the other texts, or that nobody wrote one down. A thing of SIA's own gets what it got before.
The rule about a yes in advice_policy.md names the project's goal for such a thing and SIA's own goal for the others.
No instance, no network: the materials are made here and read back.
"""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from kernel import advice, decision, keeper
from kernel.supervisor import Kernel

GOAL = "Visitors understand the home page at a glance.\nThey reach every page by keyboard."
GOAL_LINES = ("> Visitors understand the home page at a glance.", "> They reach every page by keyboard.")
PROJECT_LINE = "It comes from a Run of the outside project front. What its owner wants from it:"
NO_GOAL_LINE = ("It comes from a Run of the outside project front. Nobody wrote down what its owner wants from it.")
# What the keeper is given for this item today, when the Run asking is SIA's own (pinned from the Kernel before #1288).
TODAY = (
    "What the person reads about it:",
    "",
    "> Why you are asked: Run 712 is working on this Order and asks to change its text. An approved Order changes only "
    "after a yes.",
    "> If you accept: the new text replaces the old one, with your note if you add one, and the work is reviewed against "
    "it.",
    "> If you reject: the Order stays as it was. Your reason goes to Run 712.",
    "> After that: The running SIA carries on by itself once Run 712 has all its answers; if SIA is not running, use "
    "`sia resume`.",
    "> ",
    "> What changes in the approved text, as the Kernel compared the two:",
    "> " + "    " + "\u2502 One.",
    "> out \u2502 Two.",
    ">  in \u2502 Two, and three.",
    "> ",
    "> Why the text should change. The text with a border was written by AI, not by the Kernel.",
    "> \u2502 Because.",
    "> ",
    "> The whole Order after the change:",
    "> \u2502 One.",
    "> \u2502 Two, and three.",
    "",
)


class Case(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.d = Path(tmp.name)
        home = self.d / "home"
        (home / "kernel").mkdir(parents=True)
        (home / "kernel" / "config.json").write_text(json.dumps({"decision_maker": {"kind": "cli"}}))
        self.k = Kernel(home)

    def handed(self, **run_fields) -> tuple[tuple[str, ...], str]:
        """What the keeper is given for one change request asked by Run a-0712, and waiting.md: the Run's record holds
        run_fields."""
        k, dm = self.k, decision.CommandLineDecisionMaker(self.k.kernel_dir)
        made = k.runs.create("x", None)
        k.runs.save({**made, "id": "a-0712", "number": 712, "status": "waiting", **run_fields})
        try:
            dm.approve(decision.CHANGE, "#5 reason: Because.\n\nAfter the change:\nOne.\nTwo, and three.",
                       "a-0712:work:2:amend",
                       change={"reason": "Because.", "approved": "One.\nTwo.", "after": "One.\nTwo, and three.",
                               "again": None}, issue=5)
        except decision.Waiting:
            pass
        things = advice.waiting(k, dm.waiting(), [])
        told = advice.handed(k, keeper.Settings(), things, [])
        materials = self.d / "materials"
        self.assertTrue(advice.write(materials, told, {}, True))
        return told[0].lines, (materials / advice.MATERIAL).read_text(encoding="utf-8")


class AProjectsMatter(Case):
    def test_the_keeper_is_given_the_project_and_its_goal_quoted(self):
        lines, waiting_md = self.handed(project={"name": "front", "goal": GOAL})
        self.assertEqual(lines[:5], (PROJECT_LINE, "", *GOAL_LINES, ""))
        self.assertEqual(lines[5:], TODAY, "the rest is what the keeper was given before")
        self.assertLess(waiting_md.index(PROJECT_LINE), waiting_md.index("What the person reads about it:"))
        self.assertIn(PROJECT_LINE + "\n\n" + "\n".join(GOAL_LINES) + "\n", waiting_md)

    def test_without_a_goal_it_says_nobody_wrote_one_down(self):
        lines, waiting_md = self.handed(project={"name": "front"})
        self.assertEqual(lines, (NO_GOAL_LINE, "", *TODAY))
        self.assertIn(NO_GOAL_LINE + "\n", waiting_md)
        self.assertNotIn("What its owner wants from it", waiting_md)

    def test_a_projects_own_queue_is_still_not_looked_at(self):
        """An item of a project's own queue (ref set) stays out of what waits for an advice (ADR-0027)."""
        k, dm = self.k, decision.CommandLineDecisionMaker(self.k.kernel_dir)
        made = k.runs.create("x", None)
        k.runs.save({**made, "id": "a-0712", "number": 712, "status": "waiting",
                     "project": {"name": "front", "goal": GOAL}})
        with self.assertRaises(decision.Waiting):
            dm.approve(decision.CHANGE, "#5 reason: Because.\n\nAfter the change:\nOne.",
                       "a-0712:work:2:amend", ref="front#5",
                       change={"reason": "Because.", "approved": "One.", "after": "One.", "again": None}, issue=5)
        self.assertEqual(advice.waiting(k, dm.waiting(), []), [])


class SIAsOwnMatter(Case):
    def test_sia_itself_is_given_what_it_was_given_today(self):
        for run_fields in ({}, {"project": None}):
            with self.subTest(run_fields=run_fields):
                lines, waiting_md = self.handed(**run_fields)
                self.assertEqual(lines, TODAY)
                self.assertNotIn("outside project", waiting_md)
                self.assertNotIn("What its owner wants from it:", waiting_md)


class TheRuleForAYes(unittest.TestCase):
    def test_it_names_the_projects_goal_for_such_a_thing_and_sias_own_for_all_others(self):
        policy = advice.POLICY_FILE.read_text(encoding="utf-8")
        block, inside = [], False
        for line in policy.splitlines():
            if line.startswith("- "):
                inside = line.startswith("- yes:")
            if inside:
                block.append(line)
        rule = " ".join(block)
        self.assertIn("outside project", rule)
        self.assertIn("project's goal", rule)
        self.assertIn("SIA's own goal", rule)
        self.assertIn("waiting.md", rule)


if __name__ == "__main__":
    unittest.main()
