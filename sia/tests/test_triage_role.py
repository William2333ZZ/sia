"""triage-role.md must only cite rules that exist in decision-policy.md."""

import json
from pathlib import Path
import re
import unittest

ROOT = Path(__file__).resolve().parents[2]
ROLE = (ROOT / "docs/agents/triage-role.md").read_text(encoding="utf-8")
POLICY = (ROOT / "docs/agents/decision-policy.md").read_text(encoding="utf-8")
CASES = {
    c["id"]: c
    for c in json.loads(
        (Path(__file__).parent / "decision_cases.json").read_text(encoding="utf-8")
    )["cases"]
}


def policy_ids():
    return set(re.findall(r"^### ([A-Z])\. ", POLICY, flags=re.MULTILINE))


def policy_kinds():
    m = re.search(r"^\*\*决定种类\*\*[^：]*：(.*)$", POLICY, flags=re.MULTILINE)
    return [k.strip() for k in m.group(1).split("|")]


def cited_ids(text):
    return set(re.findall(r"规则 ([A-Z])\b", text))


class TriageRole(unittest.TestCase):
    def test_cited_rules_exist(self):
        cited = cited_ids(ROLE)
        self.assertTrue(cited)
        self.assertLessEqual(cited, policy_ids(), cited - policy_ids())

    def test_rule_lines_cite_only_existing_rules(self):
        lines = re.findall(r"^规则：(.*)$", ROLE, flags=re.MULTILINE)
        self.assertGreaterEqual(len(lines), 3)
        for line in lines:
            for r in cited_ids(line):
                self.assertIn(r, policy_ids(), line)

    def test_examples_match_real_cases(self):
        for case_id in (2, 7, 11, 12):
            section = ROLE.split(f"案例 {case_id}：", 1)[1].split("###")[0]
            self.assertEqual(
                cited_ids(section), set(CASES[case_id]["rules"]), case_id
            )

    def test_midrun_answer_format_documented(self):
        self.assertIn("任务单错了，新决定：", ROLE)
        section = ROLE.split("案例 7：", 1)[1]
        self.assertIn("决定：任务单错了，新决定：", section)

    def test_example_1_decision_line_is_plain(self):
        section = ROLE.split("案例 2：", 1)[1].split("###")[0]
        self.assertIn("决定：批准\n", section)

    def test_decision_kinds_match_policy(self):
        line = re.search(r"^决定：<(.*)>$", ROLE, flags=re.MULTILINE).group(1)
        kinds = [k.strip().split("（")[0] for k in line.split(" | ")]
        self.assertEqual(
            kinds,
            policy_kinds(),
        )
        self.assertGreaterEqual(len(kinds), 5)
        self.assertIn("### N. 先观察", POLICY)
        rule_g = POLICY.split("### G. ", 1)[1].split("###", 1)[0]
        self.assertIn("docs/goal.md", rule_g)
        self.assertIn("docs/goal.md", line)
        self.assertIn("规则 N", ROLE)
        self.assertIn("规则 O", ROLE)

    def test_rule_l_quoted_verbatim(self):
        body = POLICY.split("### L. ", 1)[1].split("###", 1)[0]
        conclusion = re.search(r"\*\*结论\*\*：(.*)", body).group(1)
        self.assertIn(conclusion, ROLE)


if __name__ == "__main__":
    unittest.main()
