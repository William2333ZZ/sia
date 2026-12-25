"""Checks of the Workflow: given the Kernel's input, the next step the Workflow gives (sia/workflow.py).

They call only the pure function decide, with no Kernel, no network and no cost. The Kernel runs all these checks in
the sandbox before it swaps a version
(CODING_STANDARDS.md has the command); the integration tests that run the whole flow through the Kernel are on the
Kernel's side (tests/test_orchestration.py).
"""

import json
import subprocess
import sys
import unittest
from pathlib import Path

from sia import workflow

TOP = Path(__file__).resolve().parent.parent.parent


def call(role, result=None, ok=True, step="work", output=""):
    return {"step": step, "role": role, "ok": ok, "output": output, "result": result or {}}


def kernel(op, ok=True, data=None, output=""):
    return {"step": op, "kernel": op, "ok": ok, "data": data or {}, "output": output}


def decide(*history, item=None, request="add a command"):
    return workflow.decide({"mode": "work", "request": request, "item": item, "history": list(history)})


IMPL, REV = workflow.IMPLEMENTER, workflow.REVIEWER


class FirstStep(unittest.TestCase):
    def test_starts_with_the_implementer_and_hands_over_the_work(self):
        nxt = decide()["next"]
        self.assertEqual(nxt["role"], IMPL)
        self.assertIn("add a command", nxt["prompt"])
        self.assertFalse(nxt["continue"])

    def test_a_locked_work_item_is_handed_over_verbatim(self):
        item = {"number": 7, "title": "version list", "body": "Acceptance: list all versions"}
        self.assertIn("Acceptance: list all versions", decide(item=item)["next"]["prompt"])


class Skills(unittest.TestCase):
    def test_skill_request_becomes_a_slash_command_in_the_same_session(self):
        nxt = decide(call(IMPL, {"skill": "tdd", "args": "write the test first"}))["next"]
        self.assertEqual((nxt["role"], nxt["prompt"], nxt["continue"]),
                         (IMPL, "/mattpocock-skills:tdd write the test first", True))

    def test_skill_of_the_other_side_is_not_started(self):
        nxt = decide(call(IMPL, {"skill": "code-review"}))["next"]
        self.assertNotIn("/mattpocock-skills:", nxt["prompt"])
        self.assertIn("belongs to the reviewer", nxt["prompt"])

    def test_unknown_skill_is_not_started(self):
        self.assertIn("there is no skill nope", decide(call(IMPL, {"skill": "nope"}))["next"]["prompt"])


class Review(unittest.TestCase):
    def test_handoff_asks_the_kernel_for_a_review_copy_then_the_reviewer_reviews_it(self):
        self.assertEqual(decide(call(IMPL, {"handoff": "review"}))["kernel"]["op"], "review_copy")
        nxt = decide(call(IMPL, {"handoff": "review"}), kernel("review_copy"))["next"]
        self.assertEqual(nxt["role"], REV)
        self.assertTrue(nxt["prompt"].startswith("/mattpocock-skills:code-review"))
        self.assertIn("change-note.md", nxt["prompt"])

    def test_a_refused_review_copy_goes_back_to_the_implementer_with_the_kernels_reply(self):
        # The Kernel Line's static gate refuses a handoff it would refuse at the end (kernel/kernel_flow.py).
        nxt = decide(call(IMPL, {"handoff": "review"}),
                     kernel("review_copy", ok=False, output="The Kernel Line's static gate refuses this change"))["next"]
        self.assertEqual((nxt["role"], nxt["continue"]), (IMPL, True))
        self.assertIn("static gate refuses", nxt["prompt"])

    def test_reviewer_never_sees_the_implementers_words_or_the_round(self):
        secret = "my own note: this is the safest way"
        first = decide(call(IMPL, {"handoff": "review"}, output=secret), kernel("review_copy"))
        later = decide(call(IMPL, {"handoff": "review"}), kernel("review_copy"),
                       call(REV, {"verdict": "fail", "report": "missed an edge"}, step="review"),
                       call(IMPL, {"handoff": "review"}, step="fix", output=secret), kernel("review_copy"))
        self.assertNotIn(secret, first["next"]["prompt"])
        self.assertEqual(first["next"]["prompt"], later["next"]["prompt"])

    def test_failed_review_goes_back_to_the_implementer_with_the_report(self):
        nxt = decide(call(REV, {"verdict": "fail", "report": "missed an edge"}, step="review"))["next"]
        self.assertEqual((nxt["role"], nxt["step"]), (IMPL, "fix"))
        self.assertIn("missed an edge", nxt["prompt"])

    def test_too_many_failed_reviews_end_in_failure_wrapup(self):
        fails = [call(REV, {"verdict": "fail", "report": "no good"}, step="review")
                 for _ in range(workflow.MAX_RETURNS + 1)]
        nxt = decide(*fails)["next"]
        self.assertEqual((nxt["role"], nxt["step"]), (REV, "wrapup:fail"))

    def test_pass_then_done_then_reviewer_wraps_up_successfully(self):
        h = [call(REV, {"verdict": "pass"}, step="review"), call(IMPL, {"done": "done"})]
        nxt = decide(*h)["next"]
        self.assertEqual((nxt["role"], nxt["step"]), (REV, "wrapup:ok"))
        done = decide(*h, call(REV, {"done": True}, step="wrapup:ok"))["done"]
        self.assertTrue(done["ok"])


class Ending(unittest.TestCase):
    def test_done_without_any_review_ends_directly(self):
        self.assertEqual(decide(call(IMPL, {"done": "nothing to change"}))["done"]["ok"], True)

    def test_a_failed_call_ends_the_item_as_failed(self):
        self.assertFalse(decide(call(IMPL, ok=False, output="it failed"))["done"]["ok"])

    def test_idle_implementer_is_stopped_after_max_idle_turns(self):
        idle = [call(IMPL) for _ in range(workflow.MAX_IDLE_TURNS)]
        self.assertFalse(decide(*idle)["done"]["ok"])
        self.assertIn("next", decide(*idle[:-1]))

    def test_question_turns_do_not_count(self):
        asked = {**call(IMPL), "question": "Chinese or English?"}
        self.assertEqual(decide(asked)["next"]["role"], IMPL)
        self.assertFalse(decide(asked)["next"]["continue"])


class Entry(unittest.TestCase):
    def test_kernel_can_run_the_entry_and_read_one_json_line(self):
        msg = json.dumps({"mode": "work", "request": "add a command", "item": None, "history": []})
        out = subprocess.run([sys.executable, "-I", "-c",
                              "import runpy, sys; sys.path.insert(0, sys.argv[1]); "
                              "runpy.run_module('sia.orchestrate', run_name='__main__')", str(TOP)],
                             input=msg, capture_output=True, text=True, timeout=30)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(json.loads(out.stdout.strip().splitlines()[-1])["next"]["role"], IMPL)


if __name__ == "__main__":
    unittest.main()
