"""Review verdicts and rejections are driven by the definition (#155): which node is the reviewer, where work goes back,
and the most times work may go back all come from the definition, not from role or node names.
Another custom Line lets the reviewer and a later station share one role (a connection the earlier code missed)."""

import unittest

from sia import definition, workflow

CLARIFY, DESIGN, REVIEW, DELIVER = "clarifier", "designer", "独立评审", "summarizer"

PD_OBJ = {"name": "方案评审", "nodes": [
    {"id": "clarify", "kind": "agent", "station": "requirement-clarify", "role": CLARIFY,
     "produces": ["requirement"], "brief": "定需求。"},
    {"id": "design", "kind": "agent", "station": "solution-design", "role": DESIGN, "needs": ["clarify"],
     "produces": ["design"], "brief": "写方案。"},
    {"id": "review", "kind": "agent", "station": "review", "role": REVIEW, "needs": ["design"],
     "produces": ["review"], "reject_to": "design", "max_reworks": 2, "brief": "审查。"},
    {"id": "deliver", "kind": "agent", "station": "delivery-summary", "role": DELIVER, "needs": ["review"],
     "produces": ["delivery"], "brief": "汇总。"}]}
PD = definition.parse(PD_OBJ)


def entry(role, step, result=None, ok=True):
    return {"role": role, "step": step, "ok": ok, "output": "", "result": result or {}}


def decide(defn, *history):
    return workflow.decide({"request": "做方案", "history": list(history)}, defn)


def nxt(out):
    n = out["next"]
    return n["role"], n["step"]


def upto_review(*, rounds=0):
    """clarify and design done (each rejection adds one more design pass)."""
    h = [entry(CLARIFY, "clarify", {"artifacts": {"requirement": "r"}}),
         entry(DESIGN, "design", {"artifacts": {"design": "d"}})]
    return h


def fail(report="缺少边界场景"):
    return entry(REVIEW, "review", {"verdict": "fail", "report": report})


def redo_design():
    return entry(DESIGN, "design", {"artifacts": {"design": "d2"}})


class RejectToTarget(unittest.TestCase):
    def test_review_station_is_read_from_the_definition(self):
        self.assertEqual([n.id for n in PD.nodes if n.reviews], ["review"])
        self.assertEqual([n.id for n in workflow.DEFAULT_DEFINITION.nodes if n.reviews], ["review"])

    def test_happy_path_reaches_the_end(self):
        h = upto_review()
        self.assertEqual(nxt(decide(PD, *h)), (REVIEW, "review"))
        h.append(entry(REVIEW, "review", {"verdict": "pass", "artifacts": {"review": "ok"}}))
        self.assertEqual(nxt(decide(PD, *h)), (DELIVER, "deliver"))
        h.append(entry(DELIVER, "deliver", {"artifacts": {"delivery": "x"}}))
        self.assertEqual(decide(PD, *h)["done"]["ok"], True)

    def test_fail_goes_back_to_the_target_with_the_report_and_review_runs_again(self):
        h = upto_review() + [fail()]
        out = decide(PD, *h)
        self.assertEqual(nxt(out), (DESIGN, "design"))
        self.assertIn("缺少边界场景", out["next"]["prompt"])
        h.append(redo_design())
        self.assertEqual(nxt(decide(PD, *h)), (REVIEW, "review"))  # downstream of the target (review) returns to todo; upstream is not redone

    def test_downstream_of_the_target_returns_to_todo(self):
        nodes = [{"id": "a", "kind": "agent", "station": "requirement-clarify", "produces": ["requirement"]},
                 {"id": "b", "kind": "agent", "station": "solution-design", "needs": ["a"], "produces": ["design"]},
                 {"id": "m", "kind": "agent", "role": DESIGN, "needs": ["b"], "produces": ["mid"]},
                 {"id": "r", "kind": "agent", "station": "review", "role": REVIEW, "needs": ["m"],
                  "reject_to": "b", "max_reworks": 1}]
        d = definition.parse({"nodes": nodes})
        h = [entry(CLARIFY, "a", {"artifacts": {"requirement": "r"}}),
             entry(DESIGN, "b", {"artifacts": {"design": "d"}}),
             entry(DESIGN, "m", {"artifacts": {"mid": "m"}}),
             entry(REVIEW, "r", {"verdict": "fail", "report": "x"})]
        self.assertEqual(nxt(decide(d, *h)), (DESIGN, "b"))
        h.append(entry(DESIGN, "b", {"artifacts": {"design": "d2"}}))
        self.assertEqual(nxt(decide(d, *h)), (DESIGN, "m"))  # intermediate stations return to todo too
        h.append(entry(DESIGN, "m", {"artifacts": {"mid": "m2"}}))
        self.assertEqual(nxt(decide(d, *h)), (REVIEW, "r"))

    def test_exceeding_max_reworks_ends_as_not_passed(self):
        h = upto_review() + [fail("一"), redo_design(), fail("二"), redo_design()]
        self.assertEqual(nxt(decide(PD, *h)), (REVIEW, "review"))  # two rejections are still within the limit
        h.append(fail("三"))
        out = decide(PD, *h)
        self.assertFalse(out["done"]["ok"])
        self.assertIn("三", out["done"]["summary"])

    def test_pass_after_a_rework_still_passes(self):
        h = upto_review() + [fail(), redo_design(),
                             entry(REVIEW, "review", {"verdict": "pass", "artifacts": {"review": "ok"}})]
        self.assertEqual(nxt(decide(PD, *h)), (DELIVER, "deliver"))

    def test_failed_review_without_artifacts_is_enough_to_reject(self):
        self.assertEqual(nxt(decide(PD, *(upto_review() + [fail()]))), (DESIGN, "design"))

    def test_missing_verdict_asks_for_it(self):
        out = decide(PD, *(upto_review() + [entry(REVIEW, "review", {"artifacts": {"review": "ok"}})]))
        self.assertEqual(nxt(out), (REVIEW, "review"))
        self.assertIn("verdict", out["next"]["prompt"])

    def test_judgement_then_artifacts_later(self):
        h = upto_review() + [entry(REVIEW, "review", {"verdict": "pass"})]
        out = decide(PD, *h)
        self.assertEqual(nxt(out), (REVIEW, "review"))  # verdict recorded, artifacts still missing
        h.append(entry(REVIEW, "review", {"artifacts": {"review": "ok"}}))
        self.assertEqual(nxt(decide(PD, *h)), (DELIVER, "deliver"))

    def test_judgement_pass_is_forgotten_after_a_rework(self):
        h = upto_review() + [entry(REVIEW, "review", {"verdict": "pass"}), fail(), redo_design(),
                             entry(REVIEW, "review", {"artifacts": {"review": "ok"}})]
        self.assertEqual(nxt(decide(PD, *h)), (REVIEW, "review"))  # the new review round has no verdict, so the old pass is not reused


class SameRoleJudgesThenContinues(unittest.TestCase):
    """The reviewer and a later station share a role, and the role name happens to be reviewer, which the old code matched."""

    @classmethod
    def setUpClass(cls):
        cls.d = definition.parse({"nodes": [
            {"id": "design", "kind": "agent", "station": "implement", "role": "designer", "produces": ["design"]},
            {"id": "review", "kind": "agent", "station": "review", "needs": ["design"], "produces": ["review"],
             "reject_to": "design", "max_reworks": 1},
            {"id": "deliver", "kind": "agent", "station": "delivery-summary", "role": "reviewer", "needs": ["review"],
             "produces": ["delivery"]}]})

    def base(self):
        return [entry("designer", "design", {"artifacts": {"design": "d"}})]

    def test_the_same_role_continues_at_an_ordinary_station(self):
        h = self.base() + [entry("reviewer", "review", {"verdict": "pass", "artifacts": {"review": "ok"}})]
        self.assertEqual(nxt(decide(self.d, *h)), ("reviewer", "deliver"))
        h.append(entry("reviewer", "deliver", {"artifacts": {"delivery": "x"}}))
        out = decide(self.d, *h)
        self.assertEqual(out, {"done": {"ok": True, "summary": out["done"]["summary"]}})  # it does not enter the old wrap-up

    def test_judgement_then_artifacts_then_ordinary_station(self):
        h = self.base() + [entry("reviewer", "review", {"verdict": "pass"})]
        self.assertEqual(nxt(decide(self.d, *h)), ("reviewer", "review"))
        h.append(entry("reviewer", "review", {"artifacts": {"review": "ok"}}))
        self.assertEqual(nxt(decide(self.d, *h)), ("reviewer", "deliver"))
        h.append(entry("reviewer", "deliver", {"artifacts": {"delivery": "x"}}))
        self.assertTrue(decide(self.d, *h)["done"]["ok"])

    def test_stray_verdict_at_the_ordinary_station_is_ignored(self):
        h = self.base() + [entry("reviewer", "review", {"verdict": "pass", "artifacts": {"review": "ok"}}),
                           entry("reviewer", "deliver", {"verdict": "fail", "artifacts": {"delivery": "x"}})]
        self.assertTrue(decide(self.d, *h)["done"]["ok"])

    def test_fail_then_rework_then_the_same_role_judges_again(self):
        h = self.base() + [entry("reviewer", "review", {"verdict": "fail", "report": "问题"})]
        self.assertEqual(nxt(decide(self.d, *h)), ("designer", "design"))
        h.append(entry("designer", "design", {"artifacts": {"design": "d2"}}))
        self.assertEqual(nxt(decide(self.d, *h)), ("reviewer", "review"))
        h.append(entry("reviewer", "review", {"verdict": "fail", "report": "又不行"}))
        self.assertFalse(decide(self.d, *h)["done"]["ok"])


class ValidationAndDefault(unittest.TestCase):
    def test_reject_to_on_a_non_review_station_is_refused_at_runtime(self):
        d = definition.parse({"nodes": [
            {"id": "a", "kind": "agent", "station": "requirement-clarify", "produces": ["requirement"]},
            {"id": "b", "kind": "agent", "station": "solution-design", "needs": ["a"], "reject_to": "a",
             "max_reworks": 1}]})
        with self.assertRaises(definition.DefinitionError):
            workflow.decide({"request": "r", "history": []}, d)

    def test_default_line_keeps_its_own_verdict_path(self):
        h = [entry("implementer", "work", {"handoff": "review"}),
             {"step": "review-copy", "kernel": "review_copy", "ok": True, "data": {}, "output": ""},
             entry("reviewer", "review", {"verdict": "fail", "report": "不行"})]
        out = workflow.decide({"request": "r", "history": h})
        self.assertEqual(nxt(out), ("implementer", "fix"))


if __name__ == "__main__":
    unittest.main()
