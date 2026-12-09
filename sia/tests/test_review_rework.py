"""审查判定和退回由定义驱动（#155）：product-delivery 示例 Line 按 reject_to 退回、按 max_reworks 收尾；
哪个节点是审查站、退回到哪、最多几次都从定义读。重点钉住两种相接的情形：
同一角色先判定、再在普通站续做；判定通过后补交内容。默认 Line 的行为由 decide 特征表钉住（test_decide_golden）。"""

import copy
import json
import unittest
from pathlib import Path

from sia import definition, workflow

DEFS = Path(__file__).resolve().parents[1] / "definitions"
RAW = json.loads((DEFS / "product-delivery.json").read_text(encoding="utf-8"))
REVIEWER_ROLE = "独立评审"


def line(**changes):
    obj = copy.deepcopy(RAW)
    for nid, fields in changes.items():
        next(n for n in obj["nodes"] if n["id"] == nid).update(fields)
    return definition.parse(obj)


def entry(node, result, ok=True):
    return {"role": node.role, "step": node.id, "ok": ok, "output": "", "result": result}


class Run:
    """按 decide 的回答一步步驱动，记录历史。"""

    def __init__(self, defn):
        self.defn, self.h = defn, []
        self.nodes = {n.id: n for n in defn.nodes}

    def decide(self):
        return workflow.decide({"request": "做一个方案", "history": self.h}, self.defn)

    def give(self, nid, result):
        self.h.append(entry(self.nodes[nid], result))
        return self.decide()


def art(**kw):
    return {"artifacts": kw}


def to_review(run):
    run.give("clarify", art(requirement="r"))
    return run.give("design", art(design="d1"))


class ReworkByDefinition(unittest.TestCase):
    def test_fail_returns_to_the_target_with_the_report_and_review_comes_again_after_it(self):
        run = Run(line())
        out = to_review(run)
        self.assertEqual(out["next"]["step"], "review")
        out = run.give("review", {"verdict": "fail", "report": "边界场景缺失", "artifacts": {"review": "x"}})
        self.assertEqual((out["next"]["role"], out["next"]["step"]), ("方案设计", "design"))
        self.assertIn("边界场景缺失", out["next"]["prompt"])
        out = run.give("design", art(design="d2"))
        self.assertEqual(out["next"]["step"], "review")
        self.assertIn("d2", out["next"]["prompt"])
        self.assertNotIn("d1", out["next"]["prompt"])
        out = run.give("review", {"verdict": "pass", "artifacts": {"review": "ok"}})
        self.assertEqual(out["next"]["step"], "deliver")
        self.assertEqual(run.give("deliver", art(delivery="done"))["done"]["ok"], True)

    def test_target_and_downstream_go_back_to_todo_and_only_the_target_is_counted(self):
        run = Run(line())
        to_review(run)
        run.give("review", {"verdict": "fail", "report": "x"})
        st = workflow._walk(run.defn, run.h, None)
        self.assertEqual(st.done, {"clarify"})
        self.assertEqual(st.reworks, {"design": 1})

    def test_reject_target_can_be_further_upstream(self):
        run = Run(line(review={"reject_to": "clarify"}))
        to_review(run)
        out = run.give("review", {"verdict": "fail", "report": "需求没定清"})
        self.assertEqual(out["next"]["step"], "clarify")
        st = workflow._walk(run.defn, run.h, None)
        self.assertEqual((st.done, st.reworks), (set(), {"clarify": 1}))

    def test_beyond_max_reworks_ends_as_not_passed(self):
        run = Run(line())
        to_review(run)
        for _ in range(2):  # max_reworks 为 2：前两次退回
            out = run.give("review", {"verdict": "fail", "report": "不行"})
            self.assertEqual(out["next"]["step"], "design")
            run.give("design", art(design="again"))
        out = run.give("review", {"verdict": "fail", "report": "还是不行"})
        self.assertEqual(out["done"]["ok"], False)

    def test_limit_comes_from_the_definition(self):
        run = Run(line(review={"max_reworks": 1}))
        to_review(run)
        run.give("review", {"verdict": "fail", "report": "a"})
        run.give("design", art(design="again"))
        self.assertEqual(run.give("review", {"verdict": "fail", "report": "b"})["done"]["ok"], False)

    def test_review_without_reject_to_ends_as_not_passed_on_the_first_fail(self):
        obj = copy.deepcopy(RAW)
        for n in obj["nodes"]:
            n.pop("reject_to", None), n.pop("max_reworks", None)
        run = Run(definition.parse(obj))
        to_review(run)
        self.assertEqual(run.give("review", {"verdict": "fail", "report": "x"})["done"]["ok"], False)

    def test_artifacts_without_a_verdict_do_not_pass_the_review(self):
        run = Run(line())
        to_review(run)
        out = run.give("review", art(review="写了评审但没给判定"))
        self.assertEqual((out["next"]["role"], out["next"]["continue"]), (REVIEWER_ROLE, True))
        self.assertIn("verdict", out["next"]["prompt"])
        self.assertEqual(run.give("review", {"verdict": "pass"})["next"]["step"], "deliver")  # 之前交的产物算数

    def test_failed_turn_is_not_a_verdict(self):
        run = Run(line())
        to_review(run)
        run.h.append(entry(run.nodes["review"], {"verdict": "fail"}, ok=False))
        self.assertEqual(run.decide()["done"]["ok"], False)  # 实例这一步没完成：照旧按失败收尾，不记退回
        self.assertEqual(workflow._walk(run.defn, run.h, None).reworks, {})


class SeamCases(unittest.TestCase):
    """上次漏掉的两类相接情形。"""

    def test_same_role_judges_then_continues_at_an_ordinary_station(self):
        run = Run(line(deliver={"role": REVIEWER_ROLE}))
        to_review(run)
        out = run.give("review", {"verdict": "pass", "artifacts": {"review": "ok"}})
        self.assertEqual((out["next"]["role"], out["next"]["step"]), (REVIEWER_ROLE, "deliver"))
        # 同一角色在普通站交的内容，不能被当成判定处理；带着旧判定字样也一样
        out = run.give("deliver", {"verdict": "fail", "artifacts": {"delivery": "汇总"}})
        self.assertEqual(out["done"]["ok"], True)
        self.assertEqual(workflow._walk(run.defn, run.h, None).reworks, {})

    def test_same_role_judges_fail_then_after_rework_judges_again_then_continues(self):
        run = Run(line(deliver={"role": REVIEWER_ROLE}))
        to_review(run)
        run.give("review", {"verdict": "fail", "report": "补边界"})
        run.give("design", art(design="d2"))
        run.give("review", {"verdict": "pass", "artifacts": {"review": "ok"}})
        self.assertEqual(run.give("deliver", art(delivery="汇总"))["done"]["ok"], True)

    def test_same_role_ordinary_station_requests_are_not_verdicts(self):
        run = Run(line(deliver={"role": REVIEWER_ROLE}))
        to_review(run)
        run.give("review", {"verdict": "pass", "artifacts": {"review": "ok"}})
        out = run.give("deliver", {"skill": "tdd", "args": "x"})  # 普通站里请求技能：该怎么办就怎么办
        self.assertEqual(out["next"]["step"], "skill:tdd")

    def test_pass_first_then_hand_in_the_content_later(self):
        run = Run(line())
        to_review(run)
        out = run.give("review", {"verdict": "pass"})
        self.assertEqual((out["next"]["role"], out["next"]["continue"]), (REVIEWER_ROLE, True))
        self.assertIn("review", out["next"]["prompt"])  # 告诉它还缺哪个产物
        out = run.give("review", art(review="评审内容"))
        self.assertEqual(out["next"]["step"], "deliver")
        self.assertIn("评审内容", out["next"]["prompt"])

    def test_pass_then_content_then_a_later_fail_round_starts_clean(self):
        run = Run(line())
        to_review(run)
        run.give("review", {"verdict": "fail", "report": "x", "artifacts": {"review": "旧"}})
        run.give("design", art(design="d2"))
        out = run.give("review", {"verdict": "pass"})  # 上一轮交的产物不算：要重新补
        self.assertTrue(out["next"]["continue"])
        self.assertEqual(run.give("review", art(review="新"))["next"]["step"], "deliver")


class ReadFromTheDefinition(unittest.TestCase):
    def test_node_knows_whether_its_station_is_a_review_station(self):
        d = line()
        self.assertEqual({n.id: n.reviews for n in d.nodes},
                         {"clarify": False, "design": False, "review": True, "deliver": False})
        self.assertTrue(next(n for n in workflow.DEFAULT_DEFINITION.nodes if n.id == "review").reviews)

    def test_the_review_node_is_found_by_station_not_by_id_or_role(self):
        obj = copy.deepcopy(RAW)
        for n in obj["nodes"]:
            if n["id"] == "review":
                n["id"] = "gatekeeper"
            n["needs"] = ["gatekeeper" if x == "review" else x for x in n.get("needs", [])]
        d = definition.parse(obj)
        run = Run(d)
        run.give("clarify", art(requirement="r"))
        run.give("design", art(design="d"))
        out = run.give("gatekeeper", {"verdict": "fail", "report": "x"})
        self.assertEqual(out["next"]["step"], "design")

    def test_default_line_declares_its_return_target_and_limit(self):
        n = next(n for n in workflow.DEFAULT_DEFINITION.nodes if n.reviews)
        self.assertEqual((n.reject_to, n.max_reworks), ("work", workflow.MAX_RETURNS))

    def test_a_review_station_node_that_is_not_the_default_one_is_not_treated_as_the_software_review(self):
        run = Run(line())
        out = to_review(run)
        self.assertNotIn("change-note", out["next"]["prompt"])
        self.assertNotIn("code-review", out["next"]["prompt"])

    def test_done_cannot_bypass_a_failed_review(self):
        run = Run(line())
        to_review(run)
        run.give("review", {"verdict": "fail", "report": "bad"})
        out = run.give("design", {"done": "fixed"})
        self.assertEqual(out["done"]["ok"], False)

    def test_done_without_any_verdict_at_the_review_station_is_not_a_pass(self):
        run = Run(line())
        to_review(run)
        out = run.give("review", {"done": "ok"})
        self.assertEqual(out["done"]["ok"], False)

    def test_reject_to_on_a_non_review_node_is_rejected(self):
        with self.assertRaises(definition.DefinitionError):
            definition.check_executable(line(deliver={"reject_to": "design", "max_reworks": 1}))
        definition.check_executable(line())

    def test_decide_refuses_reject_to_on_a_non_review_node(self):
        with self.assertRaises(definition.DefinitionError):
            workflow.decide({"request": "x", "history": []}, line(deliver={"reject_to": "design", "max_reworks": 1}))

    def test_message_path_refuses_it_with_exit_code_2(self):
        import io
        from sia import orchestrate
        obj = copy.deepcopy(RAW)
        next(n for n in obj["nodes"] if n["id"] == "deliver").update({"reject_to": "design", "max_reworks": 1})
        err = io.StringIO()
        code = orchestrate.main(["x"], io.StringIO(json.dumps({"request": "r", "history": [], "definition": obj})),
                                io.StringIO(), err)
        self.assertEqual(code, 2)


if __name__ == "__main__":
    unittest.main()
