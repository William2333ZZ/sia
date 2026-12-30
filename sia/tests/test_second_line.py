"""从 Order 走到 Deliverable（#199）：用可重放的假智能体历史，经 workflow.decide 逐轮推进，不碰内核。"""

import dataclasses
import json
import tempfile
import unittest
from pathlib import Path

from sia import definition, role, workflow

ORDER = "做一份“会员积分”产品方案"
CLARIFY, DESIGN, REVIEW, DELIVER = "甲", "乙", "丙", "丁"

SAMPLE = {"name": "四站方案", "deliverable": "deliver", "nodes": [
    {"id": "clarify", "kind": "agent", "station": "requirement-clarify", "role": CLARIFY,
     "produces": ["requirement"], "brief": "定需求。"},
    {"id": "design", "kind": "agent", "station": "solution-design", "role": DESIGN, "needs": ["clarify"],
     "produces": ["design"], "brief": "写方案。"},
    {"id": "review", "kind": "agent", "station": "review", "role": REVIEW, "needs": ["design"],
     "produces": ["review"], "reject_to": "design", "max_reworks": 2, "brief": "审查。"},
    {"id": "deliver", "kind": "agent", "station": "delivery-summary", "role": DELIVER, "needs": ["review"],
     "produces": ["delivery"], "brief": "汇总。"},
]}
ROLES_OBJ = {"roles": [{"name": CLARIFY, "prompt": "甲的话"}, {"name": DESIGN, "prompt": "乙的话"},
                       {"name": REVIEW, "prompt": "丙的话"}, {"name": DELIVER, "prompt": "丁的话"}]}


def sample(**changes):
    obj = json.loads(json.dumps(SAMPLE))
    obj.update(changes)
    return obj


def without_briefs():
    obj = sample()
    for n in obj["nodes"]:
        n.pop("brief", None)
    return obj


def art(**kw):
    return {"artifacts": kw}


PASS = {"verdict": "pass", "report": "没有阻断问题", "artifacts": {"review": "通过"}}
FAIL = {"verdict": "fail", "report": "缺少积分过期的边界场景", "artifacts": {"review": "不通过"}}
DELIVERY = "# 交付汇总\n验收结论：通过\n待确认问题：无\n已知限制：无\n交付物清单：requirement.md、design.md、review.md"


def replay(script, defn=None, max_turns=40):
    """假智能体：按站名从 script 里依次取答复（{站: [result, ...]}），用完最后一条重复。
    返回（最终的 done, 每轮的 (角色, 站, 提示词)）。"""
    defn = defn or definition.parse(SAMPLE)
    left = {k: list(v) for k, v in script.items()}
    history, turns = [], []
    for _ in range(max_turns):
        out = workflow.decide({"request": ORDER, "history": history}, defn)
        if "done" in out:
            return out["done"], turns
        n = out["next"]
        turns.append((n["role"], n["step"], n["prompt"]))
        queue = left.get(n["step"], [{}])
        result = queue.pop(0) if len(queue) > 1 else queue[0]
        history.append({"role": n["role"], "step": n["step"], "ok": True, "output": "", "result": result})
    raise AssertionError("没有收尾：" + str([t[:2] for t in turns]))


def steps(turns):
    return [t[1] for t in turns]


HAPPY = {"clarify": [art(requirement="需求定稿")], "design": [art(design="方案内容")],
         "review": [PASS], "deliver": [art(delivery=DELIVERY)]}


class OrderToDeliverable(unittest.TestCase):
    def test_four_stations_in_order_and_the_deliverable_comes_out(self):
        done, turns = replay(HAPPY)
        self.assertEqual([t[:2] for t in turns],
                         [(CLARIFY, "clarify"), (DESIGN, "design"), (REVIEW, "review"), (DELIVER, "deliver")])
        self.assertTrue(done["ok"])
        self.assertIn(DELIVERY, done["summary"])  # Deliverable 全文随结束摘要交出
        for middle in ("需求定稿", "方案内容", "没有阻断问题"):  # 中间产物不算 Deliverable
            self.assertNotIn(middle, done["summary"])

    def test_each_station_gets_upstream_artifacts(self):
        _, turns = replay(HAPPY)
        by = {t[1]: t[2] for t in turns}
        self.assertIn(ORDER, by["clarify"])
        self.assertIn("需求定稿", by["design"])
        self.assertIn("方案内容", by["review"])
        self.assertIn("通过", by["deliver"])

    def test_review_fail_goes_back_to_design_then_passes(self):
        done, turns = replay({**HAPPY, "review": [FAIL, PASS], "design": [art(design="方案一"), art(design="方案二")]})
        self.assertEqual(steps(turns), ["clarify", "design", "review", "design", "review", "deliver"])
        self.assertIn("缺少积分过期的边界场景", turns[3][2])  # 评审结论原文交回方案设计
        self.assertIn("方案二", turns[4][2])  # 复审看到的是改后的方案
        self.assertTrue(done["ok"])

    def test_over_the_rework_limit_ends_as_not_passed(self):
        done, turns = replay({**HAPPY, "review": [FAIL]})
        self.assertEqual(steps(turns).count("design"), 3)  # 首次 + 退回两次
        self.assertEqual(steps(turns).count("review"), 3)
        self.assertNotIn("deliver", steps(turns))
        self.assertFalse(done["ok"])
        self.assertIn('station "review" did not pass the work, and it had gone back as often as it may (2):',
                      done["summary"])
        self.assertNotIn("Deliverable", done["summary"])

    def test_a_station_giving_up_ends_the_run(self):
        done, turns = replay({**HAPPY, "design": [{"give_up": "信息不够，写不出方案"}]})
        self.assertEqual(steps(turns), ["clarify", "design"])
        self.assertFalse(done["ok"])
        self.assertIn("信息不够", done["summary"])

    def test_a_station_idling_ends_the_run(self):
        done, turns = replay({**HAPPY, "clarify": [{}]})
        self.assertFalse(done["ok"])
        self.assertEqual(steps(turns).count("clarify") + steps(turns).count("work"), workflow.MAX_IDLE_TURNS)
        self.assertNotIn("design", steps(turns))

    def test_a_reviewer_idling_ends_the_run(self):
        done, turns = replay({**HAPPY, "review": [{}]})
        self.assertFalse(done["ok"])
        self.assertNotIn("deliver", steps(turns))
        self.assertLessEqual(len(turns), 3 + workflow.MAX_IDLE_TURNS)  # 前两站 + 评审首轮 + 被催的轮次

    def test_a_reviewer_giving_up_ends_the_run(self):
        done, _ = replay({**HAPPY, "review": [{"give_up": "拿不到材料"}]})
        self.assertFalse(done["ok"])
        self.assertIn("拿不到材料", done["summary"])


class RoleDefinitionsAreWired(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "x.json"
        self.path.write_text(json.dumps(without_briefs(), ensure_ascii=False), encoding="utf-8")
        self.path.with_name("x.roles.json").write_text(json.dumps(ROLES_OBJ, ensure_ascii=False), encoding="utf-8")
        self.defn = definition.load(str(self.path))
        definition.check_roles_wired(self.defn, str(self.path))
        self.roles = role.load(str(self.path.with_name("x.roles.json")))
        _, turns = replay(HAPPY, self.defn)
        self.prompts = {t[1]: t[2] for t in turns}

    def test_every_node_role_is_defined_in_the_roles_file(self):
        self.assertEqual(role.missing_roles(self.defn, self.roles), [])
        self.assertEqual({n.role for n in self.defn.nodes}, {CLARIFY, DESIGN, REVIEW, DELIVER})

    def test_prompt_is_role_definition_plus_station_and_line_requirements(self):
        for node in self.defn.nodes:
            p = self.prompts[node.id]
            self.assertIn(self.roles[node.role].prompt, p, node.id)  # 角色定义
            self.assertIn(workflow.DATA_RULE, p, node.id)
            self.assertIn(ORDER, p, node.id)
            for c, _ in definition.effective_criteria(
                    workflow.station.default_library()[node.station], node.criteria):
                self.assertIn(c, p, node.id)  # Station 通用要求 + Line 加的要求

    def test_line_added_criteria_reach_the_prompt(self):
        obj = sample()
        obj["nodes"][1]["criteria"] = ["只写 B 端场景"]
        _, turns = replay(HAPPY, definition.parse(obj))
        self.assertIn("只写 B 端场景", {t[1]: t[2] for t in turns}["design"])
        self.assertNotIn("只写 B 端场景", self.prompts["design"])

    def test_node_brief_wins_over_the_roles_file(self):
        obj = sample()
        obj["nodes"][0]["brief"] = "自己写的说明"
        _, turns = replay(HAPPY, definition.parse(obj))
        self.assertIn("自己写的说明", turns[0][2])

    def test_missing_role_in_roles_file_is_refused(self):
        self.path.with_name("x.roles.json").write_text(
            json.dumps({"roles": [{"name": CLARIFY, "prompt": "x"}]}, ensure_ascii=False), encoding="utf-8")
        d = definition.load(str(self.path))
        with self.assertRaises(definition.DefinitionError) as cm:
            definition.check_roles_wired(d, str(self.path))
        self.assertIn("x.roles.json", str(cm.exception))
        self.assertIn(DESIGN, str(cm.exception))


class IdleCountAndMessages(unittest.TestCase):
    """#214：空转只数被催过的轮次；提示语分“缺判定”和“缺产物”。"""

    def test_verdict_given_but_artifact_missing_says_so(self):
        done, turns = replay({**HAPPY, "review": [{"verdict": "pass", "report": "ok"}, {}]})
        self.assertFalse(done["ok"])
        self.assertIn('station "review" gave its verdict, but did not hand over its artifacts (review).',
                      done["summary"])
        self.assertNotIn("gave no verdict", done["summary"])

    def test_no_verdict_says_missing_verdict(self):
        done, _ = replay({**HAPPY, "review": [{}]})
        self.assertIn('station "review" gave no verdict.', done["summary"])

    def test_skill_turns_do_not_count_as_idle(self):
        node = next(n for n in definition.parse(SAMPLE).nodes if n.id == "review")
        e = lambda step, r: {"role": node.role, "step": step, "ok": True, "result": r}
        # 评审首轮、请求技能、技能执行（步骤名 work）：没有一轮是回应催促的
        self.assertFalse(workflow._stalled([e("review", {}), e("review", {"skill": "tdd"}), e("work", {})], node))
        self.assertFalse(workflow._stalled([e("review", {}), e("review", {})], node))  # 只被催过一次
        self.assertTrue(workflow._stalled([e("review", {}), e("review", {}), e("review", {})], node))


class SkillTurnsDoNotResetIdle(unittest.TestCase):
    def drive(self, script, n=30):
        defn = definition.parse(SAMPLE)
        h = [{"role": CLARIFY, "step": "clarify", "ok": True, "result": art(requirement="r")},
             {"role": DESIGN, "step": "design", "ok": True, "result": art(design="d")}]
        for i in range(n):
            out = workflow.decide({"request": ORDER, "history": h}, defn)
            if "done" in out:
                return out["done"], i
            nx = out["next"]
            h.append({"role": nx["role"], "step": nx["step"], "ok": True, "result": script(i, nx)})
        return None, n

    def test_verdict_then_skill_then_idle_still_says_verdict_given(self):
        def script(i, nx):
            if i == 0:
                return {"verdict": "pass", "report": "ok"}
            if nx["step"].startswith("skill:"):
                return {}
            return {"skill": "tdd", "args": "x"} if i == 1 else {}
        done, _ = self.drive(script)
        self.assertIsNotNone(done)
        self.assertIn('station "review" gave its verdict, but did not hand over its artifacts',
                      done["summary"])

    def test_endless_skill_requests_still_end_as_idle(self):
        def script(i, nx):
            if nx["step"].startswith("skill:") or nx["step"] == "work":
                return {}
            return {} if i % 3 == 0 else {"skill": "tdd", "args": "x"}
        done, _ = self.drive(script)
        self.assertIsNotNone(done)
        self.assertFalse(done["ok"])

    def test_F_only_skill_requests_end_as_idle(self):
        def script(i, nx):
            return {"skill": "tdd", "args": "x"} if nx["step"] == "review" else {}
        done, i = self.drive(script)
        self.assertIsNotNone(done)
        self.assertFalse(done["ok"])
        self.assertLess(i, 15)

    def test_C_rejected_skill_then_idle_work_turns_end_as_idle(self):
        def script(i, nx):
            if nx["step"] == "review" and i % 2 == 1:
                return {"skill": "code-review", "args": "x"}  # 不归评审，会被拒
            return {}
        done, i = self.drive(script)
        self.assertIsNotNone(done)
        self.assertFalse(done["ok"])
        self.assertLess(i, 15)

    def test_G_every_turn_requesting_a_skill_ends(self):
        for skill in ("tdd", "code-review", "no-such-skill"):
            done, i = self.drive(lambda i, nx, skill=skill: {"skill": skill, "args": "x"})
            self.assertIsNotNone(done, skill)
            self.assertFalse(done["ok"], skill)
            self.assertLess(i, 20, skill)
            self.assertIn("asked for a skill more than 3 times in a row", done["summary"], skill)

    def test_H_skill_cap_message_is_not_about_idle_turns(self):
        done, _ = self.drive(lambda i, nx: {} if i == 0 or nx["step"] != "review" else {"skill": "tdd", "args": "x"})
        self.assertIsNotNone(done)
        self.assertIn("asked for a skill more than 3 times in a row", done["summary"])
        self.assertNotIn("gave no verdict", done["summary"])

    def test_one_skill_use_by_a_reviewer_is_not_idle(self):
        node = next(n for n in definition.parse(SAMPLE).nodes if n.id == "review")
        e = lambda step, r: {"role": node.role, "step": step, "ok": True, "result": r}
        self.assertFalse(workflow._stalled([e("review", {}), e("review", {"skill": "tdd"}), e("skill:tdd", {})], node))


class DeliverableIsExplicit(unittest.TestCase):
    def test_sample_names_deliver(self):
        self.assertEqual(definition.parse(SAMPLE).deliverable, "deliver")

    def test_line_without_deliverable_field_appends_nothing(self):
        done, _ = replay(HAPPY, dataclasses.replace(definition.parse(SAMPLE), deliverable=""))
        self.assertTrue(done["ok"])
        self.assertNotIn("Deliverable", done["summary"])
        done, _ = replay(HAPPY)
        self.assertIn("Deliverable", done["summary"])

    def test_deliverable_must_be_a_produced_tail(self):
        obj = sample()
        for bad in ("review", "nope", 3):
            with self.assertRaises(definition.DefinitionError):
                definition.parse({**obj, "deliverable": bad})

    def test_line_without_deliverable_has_no_suffix(self):
        d = definition.parse({"name": "x", "nodes": [
            {"id": "design", "kind": "agent", "station": "implement", "produces": ["work_product"]}]})
        self.assertEqual(d.deliverable, "")
        self.assertEqual(workflow._deliverable(d, {"review": {"verdict": "pass"}}), "")


class DeliverableSurvivesDone(unittest.TestCase):
    """最后一个节点写 done 结束的 Line，Deliverable 的文字跟着 done 的话一起交出。"""

    PARALLEL = {
        "name": "parallel-delivery",
        "deliverable": "deliver",
        "nodes": [
            {"id": "deliver", "kind": "agent", "role": "writer", "produces": ["document"]},
            {"id": "finish", "kind": "agent", "role": "checker"},
        ],
    }
    DONE = "DONE-SENTINEL"
    DELIVERY = "DELIVERY-SENTINEL"

    def history(self):
        return [
            {"role": "writer", "step": "deliver", "ok": True,
             "result": {"artifacts": {"document": self.DELIVERY}}},
            {"role": "checker", "step": "finish", "ok": True,
             "result": {"done": self.DONE}},
        ]

    def test_end_summary_starts_with_done_and_holds_the_deliverable(self):
        out = workflow.decide({"request": "r", "history": self.history()}, definition.parse(self.PARALLEL))
        summary = out["done"]["summary"]
        self.assertTrue(out["done"]["ok"])
        self.assertTrue(summary.startswith(self.DONE))
        self.assertIn(self.DELIVERY, summary)

    def test_wrapup_instruction_holds_done_and_the_deliverable(self):
        obj = {**self.PARALLEL, "wrapup": {"node": "finish", "role": "finisher"}}
        out = workflow.decide({"request": "r", "history": self.history()}, definition.parse(obj))
        self.assertEqual((out["next"]["role"], out["next"]["step"]), ("finisher", "wrapup:ok"))
        self.assertIn(self.DONE, out["next"]["prompt"])
        self.assertIn(self.DELIVERY, out["next"]["prompt"])


class DeliverableMustBeHandedOver(unittest.TestCase):
    """deliverable 指名的站写 done 却没交产物：再问一次，问过 MAX_IDLE_TURNS 轮仍不交就按不通过收尾。"""

    def test_deliver_writes_done_then_hands_over_the_artifact(self):
        done, turns = replay({**HAPPY, "deliver": [{"done": "写完了"}, art(delivery=DELIVERY)]})
        self.assertEqual(steps(turns), ["clarify", "design", "review", "deliver", "deliver"])
        self.assertIn("delivery", turns[-1][2])  # 追问里写明缺的是哪项产物
        self.assertTrue(done["ok"])
        self.assertIn(DELIVERY, done["summary"])

    def test_deliver_only_ever_writes_done_ends_as_not_passed(self):
        done, turns = replay({**HAPPY, "deliver": [{"done": "写完了"}]})
        self.assertFalse(done["ok"])
        self.assertEqual(steps(turns).count("deliver"), 1 + workflow.MAX_IDLE_TURNS)
        self.assertIn("deliver", done["summary"])
        self.assertIn("delivery", done["summary"])
        self.assertNotIn("写完了", done["summary"])

    def test_design_writing_done_without_its_artifact_still_goes_on(self):
        done, turns = replay({**HAPPY, "design": [{"done": "方案在心里"}]})
        self.assertEqual(steps(turns), ["clarify", "design", "review", "deliver"])
        self.assertIn("只写了 done、没有交", turns[2][2])
        self.assertTrue(done["ok"])
        self.assertIn(DELIVERY, done["summary"])


class DefaultLineIsUntouched(unittest.TestCase):
    def test_default_line_has_no_roles_and_no_deliverable_suffix(self):
        self.assertEqual(workflow.DEFAULT_DEFINITION.roles, ())
        self.assertEqual(workflow._deliverable(workflow.DEFAULT_DEFINITION, {"work": {}}), "")


if __name__ == "__main__":
    unittest.main()
