"""第二条 Line（product-delivery）从 Order 走到 Deliverable（#199）：用可重放的假智能体历史，
经真实入口（python3 -m sia.orchestrate --definition）逐轮推进，不碰内核。"""

import dataclasses
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from sia import definition, role, workflow

ROOT = Path(__file__).resolve().parents[2]
PD_FILE = ROOT / "sia" / "definitions" / "product-delivery.json"
CLARIFY, DESIGN, REVIEW, DELIVER = "需求定型", "方案设计", "独立评审", "交付汇总"
ORDER = "做一份“会员积分”产品方案"


def art(**kw):
    return {"artifacts": kw}


PASS = {"verdict": "pass", "report": "没有阻断问题", "artifacts": {"review": "通过"}}
FAIL = {"verdict": "fail", "report": "缺少积分过期的边界场景", "artifacts": {"review": "不通过"}}
DELIVERY = "# 交付汇总\n验收结论：通过\n待确认问题：无\n已知限制：无\n交付物清单：requirement.md、design.md、review.md"


def replay(script, defn=None, max_turns=40):
    """假智能体：按站名从 script 里依次取答复（{站: [result, ...]}），用完最后一条重复。
    返回（最终的 done, 每轮的 (角色, 站, 提示词)）。"""
    defn = defn or definition.load(str(PD_FILE))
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
        self.assertIn("退回上限", done["summary"])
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
        self.roles = role.load(str(PD_FILE.with_name("product-delivery.roles.json")))
        _, turns = replay(HAPPY)
        self.prompts = {t[1]: t[2] for t in turns}
        self.defn = definition.load(str(PD_FILE))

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
        obj = json.loads(PD_FILE.read_text(encoding="utf-8"))
        obj["nodes"][1]["criteria"] = ["只写 B 端场景"]
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "x.json").write_text(json.dumps(obj), encoding="utf-8")
            (Path(d) / "x.roles.json").write_text(PD_FILE.with_name("product-delivery.roles.json").read_text(encoding="utf-8"),
                                                  encoding="utf-8")
            _, turns = replay(HAPPY, definition.load(str(Path(d) / "x.json")))
        self.assertIn("只写 B 端场景", {t[1]: t[2] for t in turns}["design"])
        self.assertNotIn("只写 B 端场景", self.prompts["design"])

    def test_node_brief_wins_over_the_roles_file(self):
        obj = json.loads(PD_FILE.read_text(encoding="utf-8"))
        obj["nodes"][0]["brief"] = "自己写的说明"
        _, turns = replay(HAPPY, definition.parse(obj))
        self.assertIn("自己写的说明", turns[0][2])

    def test_entry_runs_the_line_and_refuses_a_missing_role(self):
        def run(path):
            return subprocess.run([sys.executable, "-m", "sia.orchestrate", "--definition", str(path)],
                                  input=json.dumps({"request": ORDER, "history": []}),
                                  capture_output=True, text=True, cwd=ROOT)
        r = run(PD_FILE)
        self.assertEqual(r.returncode, 0, r.stderr)
        nxt = json.loads(r.stdout)["next"]
        self.assertEqual((nxt["role"], nxt["step"]), (CLARIFY, "clarify"))
        self.assertIn(self.roles[CLARIFY].prompt, nxt["prompt"])
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "p.json").write_text(PD_FILE.read_text(encoding="utf-8"), encoding="utf-8")
            (Path(d) / "p.roles.json").write_text(json.dumps({"roles": [{"name": CLARIFY, "prompt": "x"}]}), encoding="utf-8")
            r = run(Path(d) / "p.json")
        self.assertEqual(r.returncode, 2)
        self.assertIn("p.roles.json", r.stderr)
        self.assertIn(DESIGN, r.stderr)


class IdleCountAndMessages(unittest.TestCase):
    """#214：空转只数被催过的轮次；提示语分“缺判定”和“缺产物”。"""

    def test_verdict_given_but_artifact_missing_says_so(self):
        done, turns = replay({**HAPPY, "review": [{"verdict": "pass", "report": "ok"}, {}]})
        self.assertFalse(done["ok"])
        self.assertIn("已给出判定", done["summary"])
        self.assertIn("补交产物", done["summary"])
        self.assertNotIn("没有给出判定", done["summary"])

    def test_no_verdict_says_missing_verdict(self):
        done, _ = replay({**HAPPY, "review": [{}]})
        self.assertIn("没有给出判定", done["summary"])

    def test_skill_turns_do_not_count_as_idle(self):
        node = next(n for n in definition.load(str(PD_FILE)).nodes if n.id == "review")
        e = lambda step, r: {"role": node.role, "step": step, "ok": True, "result": r}
        # 评审首轮、请求技能、技能执行（步骤名 work）：没有一轮是回应催促的
        self.assertFalse(workflow._stalled([e("review", {}), e("review", {"skill": "tdd"}), e("work", {})], node))
        self.assertFalse(workflow._stalled([e("review", {}), e("review", {})], node))  # 只被催过一次
        self.assertTrue(workflow._stalled([e("review", {}), e("review", {}), e("review", {})], node))


class SkillTurnsDoNotResetIdle(unittest.TestCase):
    def drive(self, script, n=30):
        defn = definition.load(str(PD_FILE))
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
        self.assertIn("已给出判定", done["summary"])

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
            self.assertIn("连续请求技能超过", done["summary"], skill)

    def test_H_skill_cap_message_is_not_about_idle_turns(self):
        done, _ = self.drive(lambda i, nx: {} if i == 0 or nx["step"] != "review" else {"skill": "tdd", "args": "x"})
        self.assertIsNotNone(done)
        self.assertIn("连续请求技能超过", done["summary"])
        self.assertNotIn("没有给出判定", done["summary"])

    def test_one_skill_use_by_a_reviewer_is_not_idle(self):
        node = next(n for n in definition.load(str(PD_FILE)).nodes if n.id == "review")
        e = lambda step, r: {"role": node.role, "step": step, "ok": True, "result": r}
        self.assertFalse(workflow._stalled([e("review", {}), e("review", {"skill": "tdd"}), e("skill:tdd", {})], node))


class MessageDefinitionNeedsBriefOrRoles(unittest.TestCase):
    def run_entry(self, obj):
        return subprocess.run([sys.executable, "-m", "sia.orchestrate"],
                              input=json.dumps({"request": ORDER, "history": [], "definition": obj}),
                              capture_output=True, text=True, cwd=ROOT)

    def test_bare_nodes_without_roles_are_refused(self):
        r = self.run_entry(json.loads(PD_FILE.read_text(encoding="utf-8")))
        self.assertEqual(r.returncode, 2)
        self.assertIn("没写 brief", r.stderr)

    def test_nodes_with_brief_run(self):
        obj = {"name": "x", "nodes": [{"id": "a", "kind": "agent", "role": "甲", "brief": "说明", "produces": ["o"]}]}
        self.assertEqual(self.run_entry(obj).returncode, 0)


class DeliverableIsExplicit(unittest.TestCase):
    def test_product_delivery_names_deliver(self):
        self.assertEqual(definition.load(str(PD_FILE)).deliverable, "deliver")

    def test_line_without_deliverable_field_appends_nothing(self):
        done, _ = replay(HAPPY, dataclasses.replace(definition.load(str(PD_FILE)), deliverable=""))
        self.assertTrue(done["ok"])
        self.assertNotIn("Deliverable", done["summary"])
        done, _ = replay(HAPPY)
        self.assertIn("Deliverable", done["summary"])

    def test_deliverable_must_be_a_produced_tail(self):
        obj = json.loads(PD_FILE.read_text(encoding="utf-8"))
        for bad in ("review", "nope", 3):
            with self.assertRaises(definition.DefinitionError):
                definition.parse({**obj, "deliverable": bad})

    def test_intake_order_has_no_deliverable_suffix(self):
        d = definition.load(str(ROOT / "sia" / "definitions" / "intake-order.json"))
        self.assertEqual(d.deliverable, "")
        self.assertEqual(workflow._deliverable(d, {"review": {"verdict": "pass"}}), "")


class DefaultLineIsUntouched(unittest.TestCase):
    def test_default_line_has_no_roles_and_no_deliverable_suffix(self):
        self.assertEqual(workflow.DEFAULT_DEFINITION.roles, ())
        self.assertEqual(workflow._deliverable(workflow.DEFAULT_DEFINITION, {"work": {}}), "")


if __name__ == "__main__":
    unittest.main()
