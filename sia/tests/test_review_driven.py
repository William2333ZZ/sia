"""Review verdicts and rejections are driven by the definition (#155): which node is the reviewer, where work goes back,
and the most times work may go back all come from the definition, not from role or node names.
Another custom Line lets the reviewer and a later station share one role (a connection the earlier code missed)."""

import unittest

from sia import definition, workflow
from sia.tests.test_line_package import run_line

GOOD_NOTE = ("## What changed\nDoes it.\n\n## What ran\n3 tests passed, 1 new.\n\n"
             "## How to try it\nRun true.\n\n## What was not done\nNone.\n")

PD_OBJ = {"nodes": [
    {"id": "clarify", "kind": "agent", "station": "requirement-clarify", "role": "clarifier",
     "produces": ["requirement"], "brief": "Set the requirements."},
    {"id": "design", "kind": "agent", "station": "solution-design", "role": "designer", "needs": ["clarify"],
     "produces": ["design"], "brief": "Write the plan."},
    {"id": "review", "kind": "agent", "station": "review", "role": "checker", "needs": ["design"],
     "produces": ["review"], "reject_to": "design", "max_reworks": 2, "brief": "Review."},
    {"id": "deliver", "kind": "agent", "station": "delivery-summary", "role": "summarizer", "needs": ["review"],
     "produces": ["delivery"], "brief": "Sum up."}]}
PD = definition.parse(PD_OBJ)


def entry(role, step, result=None, ok=True):
    return {"role": role, "step": step, "ok": ok, "output": "", "result": result or {}}


def nxt(out):
    n = out["next"]
    return n["role"], n["step"]


def upto_review(*, rounds=0):
    """clarify and design done (each rejection adds one more design pass)."""
    return [entry("implementer", "clarify", {"artifacts": {"requirement": "r"}}),
            entry("implementer", "design", {"artifacts": {"design": "d"}})]


def fail(report="missing boundary cases"):
    return entry("reviewer", "review", {"verdict": "fail", "report": report})


def redo_design():
    return entry("implementer", "design", {"artifacts": {"design": "d2"}})


def passed():
    return entry("reviewer", "review", {"verdict": "pass", "report": "ok", "change_note": GOOD_NOTE,
                                        "artifacts": {"review": "ok"}})


class RejectToTarget(unittest.TestCase):
    def test_review_station_is_read_from_the_definition(self):
        self.assertEqual([n.id for n in PD.nodes if n.reviews], ["review"])
        self.assertEqual([n.id for n in workflow.DEFAULT_DEFINITION.nodes if n.reviews], ["review"])

    def test_happy_path_reaches_the_end(self):
        h = upto_review()
        self.assertEqual(nxt(run_line(PD_OBJ, *h)), ("reviewer", "review"))
        h.append(passed())
        self.assertEqual(nxt(run_line(PD_OBJ, *h)), ("implementer", "deliver"))
        h.append(entry("implementer", "deliver", {"artifacts": {"delivery": "x"}}))
        self.assertEqual(run_line(PD_OBJ, *h)["done"]["ok"], True)

    def test_fail_goes_back_to_the_target_with_the_report_and_review_runs_again(self):
        h = upto_review() + [fail()]
        out = run_line(PD_OBJ, *h)
        self.assertEqual(nxt(out), ("implementer", "design"))
        self.assertIn("missing boundary cases", out["next"]["prompt"])
        h.append(redo_design())
        self.assertEqual(nxt(run_line(PD_OBJ, *h)), ("reviewer", "review"))  # downstream of the target (review) returns to todo; upstream is not redone

    def test_downstream_of_the_target_returns_to_todo(self):
        nodes = [{"id": "a", "kind": "agent", "station": "requirement-clarify", "produces": ["requirement"]},
                 {"id": "b", "kind": "agent", "station": "solution-design", "needs": ["a"], "produces": ["design"]},
                 {"id": "m", "kind": "agent", "role": "designer", "needs": ["b"], "produces": ["mid"]},
                 {"id": "r", "kind": "agent", "station": "review", "role": "checker", "needs": ["m"],
                  "reject_to": "b", "max_reworks": 1}]
        obj = {"nodes": nodes}
        h = [entry("implementer", "a", {"artifacts": {"requirement": "r"}}),
             entry("implementer", "b", {"artifacts": {"design": "d"}}),
             entry("implementer", "m", {"artifacts": {"mid": "m"}}),
             entry("reviewer", "r", {"verdict": "fail", "report": "x"})]
        self.assertEqual(nxt(run_line(obj, *h)), ("implementer", "b"))
        h.append(entry("implementer", "b", {"artifacts": {"design": "d2"}}))
        self.assertEqual(nxt(run_line(obj, *h)), ("implementer", "m"))  # intermediate stations return to todo too
        h.append(entry("implementer", "m", {"artifacts": {"mid": "m2"}}))
        self.assertEqual(nxt(run_line(obj, *h)), ("reviewer", "r"))

    def test_exceeding_max_reworks_ends_as_not_passed(self):
        h = upto_review() + [fail("one"), redo_design(), fail("two"), redo_design()]
        self.assertEqual(nxt(run_line(PD_OBJ, *h)), ("reviewer", "review"))  # two rejections are still within the limit
        h.append(fail("three"))
        out = run_line(PD_OBJ, *h)
        self.assertFalse(out["done"]["ok"])
        self.assertIn("three", out["done"]["summary"])

    def test_pass_after_a_rework_still_passes(self):
        h = upto_review() + [fail(), redo_design(), passed()]
        self.assertEqual(nxt(run_line(PD_OBJ, *h)), ("implementer", "deliver"))

    def test_failed_review_without_artifacts_is_enough_to_reject(self):
        self.assertEqual(nxt(run_line(PD_OBJ, *(upto_review() + [fail()]))), ("implementer", "design"))

    def test_missing_verdict_asks_for_it(self):
        out = run_line(PD_OBJ, *(upto_review() + [entry("reviewer", "review", {"artifacts": {"review": "ok"}})]))
        self.assertEqual(nxt(out), ("reviewer", "review"))
        self.assertIn("verdict", out["next"]["prompt"])

    def test_judgement_then_artifacts_later(self):
        h = upto_review() + [entry("reviewer", "review", {"verdict": "pass", "change_note": GOOD_NOTE})]
        out = run_line(PD_OBJ, *h)
        self.assertEqual(nxt(out), ("reviewer", "review"))  # verdict recorded, artifacts still missing
        h.append(entry("reviewer", "review", {"artifacts": {"review": "ok"}}))
        self.assertEqual(nxt(run_line(PD_OBJ, *h)), ("implementer", "deliver"))

    def test_judgement_pass_is_forgotten_after_a_rework(self):
        h = upto_review() + [entry("reviewer", "review", {"verdict": "pass", "change_note": GOOD_NOTE}),
                             fail(), redo_design(), entry("reviewer", "review", {"artifacts": {"review": "ok"}})]
        self.assertEqual(nxt(run_line(PD_OBJ, *h)), ("reviewer", "review"))  # the new review round has no verdict, so the old pass is not reused


class SameRoleJudgesThenContinues(unittest.TestCase):
    """The reviewer and a later station share a role, and the role name happens to be reviewer, which the old code matched."""

    D = {"nodes": [
        {"id": "design", "kind": "agent", "station": "implement", "role": "designer", "produces": ["design"]},
        {"id": "review", "kind": "agent", "station": "review", "needs": ["design"], "produces": ["review"],
         "reject_to": "design", "max_reworks": 1},
        {"id": "deliver", "kind": "agent", "station": "delivery-summary", "role": "reviewer", "needs": ["review"],
         "produces": ["delivery"]}]}

    def base(self):
        return [entry("implementer", "design", {"artifacts": {"design": "d"}})]

    def test_the_same_role_continues_at_an_ordinary_station(self):
        h = self.base() + [entry("reviewer", "review", {"verdict": "pass", "change_note": GOOD_NOTE,
                                                         "artifacts": {"review": "ok"}})]
        self.assertEqual(nxt(run_line(self.D, *h)), ("reviewer", "deliver"))
        h.append(entry("reviewer", "deliver", {"artifacts": {"delivery": "x"}}))
        out = run_line(self.D, *h)
        self.assertEqual(out, {"done": {"ok": True, "summary": out["done"]["summary"]}, "line": out["line"]})  # it does not enter the old wrap-up

    def test_judgement_then_artifacts_then_ordinary_station(self):
        h = self.base() + [entry("reviewer", "review", {"verdict": "pass", "change_note": GOOD_NOTE})]
        self.assertEqual(nxt(run_line(self.D, *h)), ("reviewer", "review"))
        h.append(entry("reviewer", "review", {"artifacts": {"review": "ok"}}))
        self.assertEqual(nxt(run_line(self.D, *h)), ("reviewer", "deliver"))
        h.append(entry("reviewer", "deliver", {"artifacts": {"delivery": "x"}}))
        self.assertTrue(run_line(self.D, *h)["done"]["ok"])

    def test_stray_verdict_at_the_ordinary_station_is_ignored(self):
        h = self.base() + [entry("reviewer", "review", {"verdict": "pass", "change_note": GOOD_NOTE,
                                                         "artifacts": {"review": "ok"}}),
                           entry("reviewer", "deliver", {"verdict": "fail", "artifacts": {"delivery": "x"}})]
        self.assertTrue(run_line(self.D, *h)["done"]["ok"])

    def test_fail_then_rework_then_the_same_role_judges_again(self):
        h = self.base() + [entry("reviewer", "review", {"verdict": "fail", "report": "problem"})]
        self.assertEqual(nxt(run_line(self.D, *h)), ("implementer", "design"))
        h.append(entry("implementer", "design", {"artifacts": {"design": "d2"}}))
        self.assertEqual(nxt(run_line(self.D, *h)), ("reviewer", "review"))
        h.append(entry("reviewer", "review", {"verdict": "fail", "report": "again no"}))
        self.assertFalse(run_line(self.D, *h)["done"]["ok"])


class ValidationAndDefault(unittest.TestCase):
    def test_reject_to_on_a_non_review_station_is_refused_at_runtime(self):
        obj = {"nodes": [
            {"id": "a", "kind": "agent", "station": "requirement-clarify", "produces": ["requirement"]},
            {"id": "b", "kind": "agent", "station": "solution-design", "needs": ["a"], "reject_to": "a",
             "max_reworks": 1}]}
        with self.assertRaises(definition.DefinitionError):
            run_line(obj)

    def test_default_line_keeps_its_own_verdict_path(self):
        h = [entry("implementer", "work", {"handoff": "review"}),
             {"step": "review-copy", "kernel": "review_copy", "ok": True, "data": {}, "output": ""},
             entry("reviewer", "review", {"verdict": "fail", "report": "no"})]
        out = workflow.decide({"request": "r", "history": h})
        self.assertEqual(nxt(out), ("implementer", "fix"))


if __name__ == "__main__":
    unittest.main()
