"""第二条 Line（product-delivery）从 Order 走到 Deliverable（#199）：用可重放的假智能体历史，
经真实入口（python3 -m sia.orchestrate --definition）逐轮推进，不碰内核。"""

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
        self.assertLessEqual(len(turns), 2 + workflow.MAX_IDLE_TURNS)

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


class DefaultLineIsUntouched(unittest.TestCase):
    def test_default_line_has_no_roles_and_no_deliverable_suffix(self):
        self.assertEqual(workflow.DEFAULT_DEFINITION.roles, ())
        self.assertEqual(workflow._deliverable(workflow.DEFAULT_DEFINITION, {"work": {}}), "")


if __name__ == "__main__":
    unittest.main()
