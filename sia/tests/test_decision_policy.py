"""Check decision cases and the decision policy doc stay in step."""

import json
from pathlib import Path
import re
import unittest

ROOT = Path(__file__).resolve().parents[2]
POLICY = (ROOT / "docs/agents/decision-policy.md").read_text(encoding="utf-8")
CASES = json.loads(
    (Path(__file__).parent / "decision_cases.json").read_text(encoding="utf-8")
)["cases"]


def policy_rules():
    """Map rule id to its section text."""
    body = POLICY.split("## 规则", 1)[1].split("## 待决定方确认", 1)[0]
    parts = re.split(r"^### ([A-Z])\. ", body, flags=re.MULTILINE)
    return {parts[i]: parts[i + 1] for i in range(1, len(parts), 2)}


class DecisionPolicy(unittest.TestCase):
    def test_cases_well_formed(self):
        self.assertTrue(CASES)
        for c in CASES:
            for key in ("id", "items", "situation", "options", "decision", "rules"):
                self.assertTrue(c.get(key), (c.get("id"), key))

    def test_every_cited_rule_exists(self):
        rules = policy_rules()
        self.assertTrue(rules)
        for c in CASES:
            for r in c["rules"]:
                self.assertIn(r, rules, f"case {c['id']} cites missing rule {r}")

    def test_every_rule_has_case_or_marked_none(self):
        cited = {r for c in CASES for r in c["rules"]}
        for rid, text in policy_rules().items():
            self.assertTrue(
                rid in cited or "暂无案例" in text, f"rule {rid} has no case"
            )

    def test_each_rule_has_conclusion_reason_example(self):
        for rid, text in policy_rules().items():
            for label in ("**结论**", "**为什么**", "**例子**"):
                self.assertIn(label, text, f"rule {rid} lacks {label}")

    def test_new_rules_in_body(self):
        self.assertIn("范围边界", POLICY)
        self.assertIn("没留理由的决定视为无效", POLICY)
        rules = policy_rules()
        for rid, words in (("N", ("观察什么", "到期没有复现就关掉")), ("O", ("空位小修", "不算小修"))):
            for w in words:
                self.assertIn(w, rules[rid])
        self.assertNotIn("原话", rules["O"])
        self.assertNotIn("如果串行那种", rules["O"])
        self.assertNotIn("不要浪费主线", rules["O"])
        self.assertIn("判不出是哪种 → 按内因办", rules["F"])
        self.assertIn("三、当前阶段的唯一优先", rules["G"])
        goal = (Path(__file__).resolve().parents[2] / "docs/goal.md").read_text(encoding="utf-8")
        self.assertRegex(goal, r"(?m)^## 三、当前阶段的唯一优先")
        self.assertIn("#214", rules["L"])
        case1 = next(c for c in CASES if c["id"] == 1)
        self.assertIn("#190", case1["decision"])

    def test_rule_o_has_no_han_quoted_personal_speech(self):
        o = policy_rules()["O"]
        self.assertNotIn("原话", o, "规则 O 里还有“原话”标记")
        for quoted in re.findall(r"“([^”]*)”", o):
            self.assertNotRegex(quoted, r"[，。；：！？]",
                                f"规则 O 里有用中文引号括起来的一句话：{quoted}")

    def test_case_1_crash_split_out_and_marked_historical(self):
        case1 = next(c for c in CASES if c["id"] == 1)
        self.assertNotIn("指不出等哪一张", case1["decision"])
        self.assertIn("会崩", case1["situation"])
        self.assertIn("应当做", case1["situation"])
        self.assertIn("实际记录", case1["decision"])
        self.assertIn("不是按新规则重判", case1["decision"])
        a = policy_rules()["A"]
        self.assertNotIn("指不出等哪一张", a)
        self.assertIn("历史记录，不是按本规则重判", a)
        self.assertIn("今天应当做", a)

    def test_example_236_and_case_18_use_agent_doc_wording(self):
        a = policy_rules()["A"]
        self.assertIn("给 Agent 读的文档与事实不符", a)
        self.assertNotIn("会让读的人得出错误结论", a)
        case = next(c for c in CASES if c["id"] == 18)
        self.assertIn("给 Agent 读的文档", case["decision"])
        self.assertNotIn("读的人", case["decision"])

    def test_agent_doc_list_files_exist(self):
        a = policy_rules()["A"]
        seg = a.split("怎么分辨：", 1)[1].split("算给 Agent 读的", 1)[0]
        for name in ("docs/goal.md", "docs/agents/",
                     "docs/order-format.md", "docs/bootstrap-acceptance.md",
                     "docs/agents/lessons.md", "CODING_STANDARDS.md"):
            self.assertIn(name, seg)
        self.assertNotIn("docs/CODING_STANDARDS.md", seg)
        self.assertNotIn("docs/ 下被", seg)
        for rel in ("docs/goal.md", "docs/order-format.md",
                    "docs/bootstrap-acceptance.md", "CODING_STANDARDS.md",
                    "docs/agents/lessons.md", "docs/agents", "docs/research"):
            self.assertTrue((ROOT / rel).exists(), rel)

    def test_policy_is_linked_from_domain_doc(self):
        domain = (ROOT / "docs/agents/domain.md").read_text(encoding="utf-8")
        self.assertIn("decision-policy.md", domain)


if __name__ == "__main__":
    unittest.main()
