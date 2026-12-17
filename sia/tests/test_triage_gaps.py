"""#365: rule gaps found by the real triage benchmark are written down and pinned."""

import json
from pathlib import Path
import unittest

from sia.tests.test_decision_policy import policy_rules

ROOT = Path(__file__).resolve().parents[2]
ROLE = (ROOT / "docs/agents/triage-role.md").read_text(encoding="utf-8")
CASES = json.loads(
    (Path(__file__).parent / "decision_cases.json").read_text(encoding="utf-8")
)["cases"]
NAMED = (55, 80, 87, 233, 250, 269, 270, 293, 299, 303)


def cases_for(num):
    out = []
    for c in CASES:
        parts = c["items"].replace("、", "/").split("/")
        if f"#{num}" in [p.strip() for p in parts]:
            out.append(c)
    return out


def first_bullet(rule):
    return policy_rules()[rule].split("**为什么**", 1)[0]


class RuleAvsG(unittest.TestCase):
    def test_a_has_reachability_and_priority(self):
        a = first_bullet("A")
        for w in ("实际流程里到得了", "规则 G 不适用", "两种读法",
                  "等下次动到那个功能时一并改", "实际流程里到不了", "更严谨", "上交给人"):
            self.assertIn(w, a)

    def test_g_has_four_kinds_of_waiting(self):
        g = first_bullet("G")
        self.assertIn("只认四种", g)
        self.assertNotIn("只认两种", g)
        for w in ("一张已存在的工作项", "三、当前阶段的唯一优先",
                  "上交给人", "规则 L",
                  "docs/goal.md", "不影响正在做的事"):
            self.assertIn(w, g)

    def test_role_names_four_kinds(self):
        line = [l for l in ROLE.splitlines() if l.startswith("- “攒着”必须写明")]
        self.assertEqual(len(line), 1)
        for w in ("四种", "某个功能下次被改", "阶段结束", "一张工作项", "上交给人"):
            self.assertIn(w, line[0])
        fmt = ROLE.split("## 答复的固定格式", 1)[1].split("```", 2)[1]
        self.assertNotIn("等 <哪个功能下次被改>", fmt)
        self.assertNotIn("等 <阶段名> 结束", fmt)
        self.assertIn("不批准并攒着（等 #编号）", fmt)


class MergeLimits(unittest.TestCase):
    def test_merge_limits_in_role(self):
        line = [l for l in ROLE.splitlines() if l.startswith("- “并入 #N”")]
        self.assertEqual(len(line), 1)
        for w in ("已批准、还没开工", "不能并入自己的来源单", "没人排期", "还没批准",
                  "缺材料：当前未关闭工作项清单", "不许答并入"):
            self.assertIn(w, line[0])

    def test_opening_fact(self):
        head = ROLE.split("## 内核递给你的材料", 1)[0]
        for w in ("多用一个 Run", "把关和检查", "缺陷留着", "规则 L", "永远上交"):
            self.assertIn(w, head)


class Cases(unittest.TestCase):
    def test_every_named_issue_has_case(self):
        for n in NAMED:
            self.assertTrue(cases_for(n), f"#{n} 没有案例")

    def expect(self, n, *words):
        text = " ".join(c["decision"] + c.get("note", "") for c in cases_for(n))
        for w in words:
            self.assertIn(w, text, f"#{n}")

    def test_expected_conclusions(self):
        self.expect(303, "做", "两种读法")
        self.expect(55, "做", "两种读法")
        self.expect(269, "以规则为准，应做")
        self.expect(270, "攒着，等", "功能下次被改")
        self.expect(233, "关掉")
        self.expect(250, "攒着，等", "结束")
        self.expect(293, "缺材料：工作项状态")
        self.expect(299, "不能并入自己的来源单")
        self.expect(80, "决定方当时的做法与规则不符，以规则为准")
        self.expect(87, "决定方当时的做法与规则不符，以规则为准")

    def test_full_cases_agree_with_new_rules(self):
        full = {
            c["issue"]: c
            for c in json.loads(
                (Path(__file__).parent / "decision_cases_full.json").read_text(encoding="utf-8")
            )["cases"]
        }
        self.assertEqual(full[269]["verdict"], "不同")
        self.assertIn("以规则为准，应做", full[269]["note"])
        self.assertEqual(full[250]["verdict"], "一致")
        self.assertIn("等 <阶段名> 结束", full[250]["note"])
        self.assertEqual(full[270]["verdict"], "一致")
        self.assertIn("关掉", full[270]["decision"])
        self.assertIn("攒着，等 Line designer 工具下次被改", full[270]["note"])
        self.assertEqual((full[233]["verdict"], full[233]["decision"]), ("一致", "关掉"))

    def test_rules_cited_exist(self):
        for n in NAMED:
            for c in cases_for(n):
                for r in c["rules"]:
                    self.assertIn(r, policy_rules())


if __name__ == "__main__":
    unittest.main()
