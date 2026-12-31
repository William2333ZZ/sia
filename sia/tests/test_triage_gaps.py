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
    return policy_rules()[rule].split("**Why**", 1)[0]


class RuleAvsG(unittest.TestCase):
    def test_a_has_reachability_and_priority(self):
        a = first_bullet("A")
        for w in ("reachable in the real workflow", "rule G does not apply", "read in two ways",
                  "changed together the next time that feature is touched",
                  "unreachable in the real workflow", "more rigorous", "escalate"):
            self.assertIn(w, a)

    def test_g_has_four_kinds_of_waiting(self):
        g = first_bullet("G")
        self.assertIn("recognises only four kinds", g)
        self.assertNotIn("recognises only two kinds", g)
        for w in ("an existing work item", "三、当前阶段的唯一优先",
                  "escalate", "rule L",
                  "docs/goal.md", "does not affect what is being done"):
            self.assertIn(w, g)

    def test_opening_fact(self):
        head = ROLE.split("## The answer", 1)[0]
        for w in ("costs one Run", "review and checks", "leaves a fault in place",
                  "goes to a person"):
            self.assertIn(w, head)
        self.assertIn("Rule L", ROLE)


class Cases(unittest.TestCase):
    def test_every_named_issue_has_case(self):
        for n in NAMED:
            self.assertTrue(cases_for(n), f"#{n} has no case")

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
