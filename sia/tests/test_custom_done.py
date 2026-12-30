"""done in a custom Line ends only its node, and requests and artifacts share one result (#91, #518)."""

import unittest
from pathlib import Path

from sia import definition, workflow
from sia.tests.test_line_package import run_line


def entry(role, step, result=None, ok=True):
    return {"role": role, "step": step, "ok": ok, "output": "", "result": result or {}}


def two(**extra):
    return {"nodes": [
        {"id": "design", "kind": "agent", "role": "designer", "produces": ["design"]},
        {"id": "analyze", "kind": "agent", "role": "analyst", "needs": ["design"], "produces": ["analysis"]}], **extra}


def who(out):
    return out["next"]["role"], out["next"]["step"]


DESIGN = {"artifacts": {"design": "double-blind control"}}
SRC = Path(definition.__file__).read_text(encoding="utf-8")


class DoneEndsOnlyTheNode(unittest.TestCase):
    def test_done_on_first_node_goes_to_the_next(self):
        out = run_line(two(), entry("implementer", "design", {"done": "designed"}))
        self.assertNotIn("done", out)
        self.assertEqual(who(out), ("implementer", "analyze"))
        self.assertIn("station design wrote only done and still owes its artifacts: design",
                      out["next"]["prompt"])  # declared artifacts not handed over: treated as done, and the prompt says so

    def test_done_on_last_node_ends_ok(self):
        out = run_line(two(), entry("implementer", "design", DESIGN), entry("implementer", "analyze", {"done": "done"}))
        self.assertEqual(out["done"], {"ok": True, "summary": "done"})

    def test_give_up_on_any_node_ends_not_ok(self):
        self.assertFalse(run_line(two(), entry("implementer", "design", {"give_up": "cannot"}))["done"]["ok"])
        out = run_line(two(), entry("implementer", "design", DESIGN), entry("implementer", "analyze", {"give_up": "no"}))
        self.assertFalse(out["done"]["ok"])

    def test_done_without_wrapup_does_not_skip_later_nodes_or_wrapup(self):
        d = two(wrapup={"node": "analyze", "role": "reviewer"})
        self.assertEqual(who(run_line(d, entry("implementer", "design", {"done": "x"}))), ("implementer", "analyze"))
        out = run_line(d, entry("implementer", "design", DESIGN), entry("implementer", "analyze", {"done": "done"}))
        self.assertEqual(who(out), ("reviewer", "wrapup-ok"))
        out = run_line(d, entry("implementer", "design", {"give_up": "x"}))
        self.assertEqual(who(out), ("reviewer", "wrapup-fail"))

    def test_default_line_is_unchanged(self):
        out = workflow.decide({"request": "r", "history": [entry("implementer", "work", {"done": "done"})]})
        self.assertTrue(out["done"]["ok"] if "done" in out else True)


class RequestWithArtifacts(unittest.TestCase):
    def test_skill_with_artifacts_keeps_them(self):
        h = [entry("implementer", "design", {"skill": "tdd", "artifacts": {"design": "double-blind control"}})]
        out = run_line(two(), *h)
        self.assertEqual(out["next"]["step"], "skill-tdd")
        out = run_line(two(), *h, entry("implementer", "skill-tdd"))  # skill done, no second hand-over needed
        self.assertEqual(who(out), ("implementer", "analyze"))
        self.assertIn("double-blind control", out["next"]["prompt"])

    def test_kernel_answer_returns_with_node_id_and_node_counts_done(self):
        h = [entry("implementer", "design", {"open_pr": {"title": "t", "body": "b"},
                                             "artifacts": {"design": "double-blind control"}}),
             {"kernel": "open_pr", "step": "open-pr", "ok": False, "output": "title is wrong", "data": {}}]
        out = run_line(two(), *h)
        self.assertEqual(who(out), ("implementer", "design"))  # not "work"
        self.assertIn("title is wrong", out["next"]["prompt"])
        out = run_line(two(), *h, entry("implementer", "design"))  # any content after the reply, no new artifacts
        self.assertEqual(who(out), ("implementer", "analyze"))
        self.assertIn("double-blind control", out["next"]["prompt"])

    def test_give_up_after_request_with_artifacts_ends_not_ok(self):
        first = entry("implementer", "design", {"skill": "tdd", "artifacts": {"design": "X"}})
        out = run_line(two(), first, entry("implementer", "skill-tdd", {"give_up": "cannot"}))
        self.assertEqual(out["done"], {"ok": False, "summary": "cannot"})
        ans = {"kernel": "open_pr", "step": "open-pr", "ok": True, "output": "", "data": {}}
        first = entry("implementer", "design", {"open_pr": {"title": "t", "body": "b"}, "artifacts": {"design": "X"}})
        out = run_line(two(), first, ans, entry("implementer", "design", {"give_up": "forget it"}))
        self.assertFalse(out["done"]["ok"])

    def test_request_without_artifacts_still_waits_for_them(self):
        h = [entry("implementer", "design", {"skill": "tdd"}), entry("implementer", "skill-tdd")]
        self.assertEqual(who(run_line(two(), *h)), ("implementer", "work"))  # nudged: old behaviour


class FormatNotes(unittest.TestCase):
    def test_doc_text(self):
        self.assertNotIn("\u7eed\u5355\u89c1 #36", SRC)
        self.assertNotIn("\u7eed\u5355\u89c1 #36", Path(workflow.__file__).read_text(encoding="utf-8"))
        self.assertIn("The node id `review` means nothing by itself, because a verdict is read where the Station has `reviews`", SRC)
        self.assertIn("says that this node is done, and does not end the Line", SRC)
        self.assertIn("A request such as `skill` or `open_pr` may stand beside the artifacts", SRC)
        self.assertIn("the next node is told that it wrote only `done` and handed over nothing", SRC)


if __name__ == "__main__":
    unittest.main()
