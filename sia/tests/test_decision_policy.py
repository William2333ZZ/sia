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
RULE_IDS = set("ABCDEFGHIJKLMNOP")


def policy_rules():
    """Map rule id to its section text."""
    body = POLICY.split("## Rules", 1)[1].split("## Pending decision maker confirmation", 1)[0]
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
                rid in cited or "No case yet" in text, f"rule {rid} has no case"
            )

    def test_each_rule_has_conclusion_reason_example(self):
        for rid, text in policy_rules().items():
            for label in ("**Conclusion**", "**Why**", "**Example**"):
                self.assertIn(label, text, f"rule {rid} lacks {label}")

    def test_all_rule_identifiers_are_retained(self):
        self.assertEqual(set(policy_rules()), RULE_IDS)

    def test_new_rules_in_body(self):
        self.assertIn("**Scope boundary**", POLICY)
        self.assertIn("A decision that leaves no reason is invalid", POLICY)
        rules = policy_rules()
        for rid, words in (("N", ("what is watched", "close it if it does not happen again by then")),
                           ("O", ("Small fixes in an idle seat", "does not count as a small fix"))):
            for w in words:
                self.assertIn(w, rules[rid])
        self.assertNotIn("in the owner's words", rules["O"])
        self.assertNotIn("the owner said", rules["O"])
        self.assertNotIn("in the owner's own words", rules["O"])
        self.assertNotIn("original words", rules["O"])
        self.assertNotIn("if it is the serial kind", rules["O"])
        self.assertNotIn("do not waste the main line", rules["O"])
        self.assertNotIn("don't waste the main line", rules["O"])
        self.assertIn("When you cannot tell which, treat it as internal", rules["F"])
        self.assertIn("三、当前阶段的唯一优先", rules["G"])
        self.assertIn("the one priority of the current stage", rules["G"])
        goal = (Path(__file__).resolve().parents[2] / "docs/goal.md").read_text(encoding="utf-8")
        self.assertRegex(goal, r"(?m)^## 三、当前阶段的唯一优先")
        self.assertIn("#214", rules["L"])
        case1 = next(c for c in CASES if c["id"] == 1)
        self.assertIn("#190", case1["decision"])

    def test_rule_o_has_no_han_or_quoted_personal_speech(self):
        from sia.han import CJK
        o = policy_rules()["O"]
        self.assertEqual(CJK.findall(o), [], "rule O still holds Chinese text")
        for phrase in ("in the owner's words", "the owner said", "the owner's own words"):
            self.assertNotIn(phrase, o)
        for quoted in re.findall(r'"([^"]*)"', o):
            self.assertNotRegex(quoted, r"[,.;:!?]",
                                f"rule O has a quoted sentence: {quoted}")

    def test_case_1_crash_split_out_and_marked_historical(self):
        case1 = next(c for c in CASES if c["id"] == 1)
        self.assertNotIn("指不出等哪一张", case1["decision"])
        self.assertIn("会崩", case1["situation"])
        self.assertIn("应当做", case1["situation"])
        self.assertIn("实际记录", case1["decision"])
        self.assertIn("不是按新规则重判", case1["decision"])
        a = policy_rules()["A"]
        self.assertNotIn("指不出等哪一张", a)
        self.assertIn("historical record, not judged again by this rule", a)
        self.assertIn("would be done today", a)

    def test_example_236_and_case_18_use_agent_doc_wording(self):
        a = policy_rules()["A"]
        self.assertIn("a document read by Agents does not match the facts", a)
        self.assertNotIn("would make a reader reach a wrong conclusion", a)
        case = next(c for c in CASES if c["id"] == 18)
        self.assertIn("给 Agent 读的文档", case["decision"])
        self.assertNotIn("读的人", case["decision"])

    def test_agent_doc_list_files_exist(self):
        a = policy_rules()["A"]
        seg = a.split("How to tell: ", 1)[1].split("counts as read by Agents", 1)[0]
        for name in ("docs/goal.md", "docs/agents/",
                     "docs/order-format.md", "docs/bootstrap-acceptance.md",
                     "docs/agents/lessons.md", "CODING_STANDARDS.md"):
            self.assertIn(name, seg)
        self.assertNotIn("docs/CODING_STANDARDS.md", seg)
        self.assertIn("at the repository root (not under docs/)", seg)
        for rel in ("docs/goal.md", "docs/order-format.md",
                    "docs/bootstrap-acceptance.md", "CODING_STANDARDS.md",
                    "docs/agents/lessons.md", "docs/agents", "docs/research"):
            self.assertTrue((ROOT / rel).exists(), rel)

    def test_every_precedence_statement_is_retained(self):
        rules = policy_rules()
        precedence = (
            ("A", 'hold only when it fits a "what to wait for" in rule G'),
            ("A", "A beats G when they conflict"),
            ("A", "look at rule A first"),
            ("A", "rule G does not apply"),
            ("A", "otherwise rule G applies, and it is changed together the next time that feature is touched"),
            ("B", 'If the second occurrence is only "more rigorous", rule A decides (do not do)'),
            ("B", "when it appears a third time, change the structure under B"),
            ("C", 'waits for both "its own source" and "the source of the merged follow-up" to land before dispatch (see D)'),
            ("D", "can be dispatched only after the Run that raised it has landed"),
            ("E", "first verify whether it still holds, then decide"),
            ("F", "When you cannot tell which, treat it as internal"),
            ("H", "prefer a way that changes no engine and only adds data"),
            ("I", "I before L"),
            ("I", "first use I to tell whether all that would be changed is protected or only a part is"),
            ("J", "follows A and J"),
            ("L", "In all other cases you must decide yourself, and must not push it to a person by \"cannot be sure\""),
            ("M", "triage looks at a follow-up with the same measure (consistent with rule A)"),
            ("N", "judge under A"),
            ("O", "When running serially, after G"),
            ("O", "the main line's work goes ahead of it as it arrives"),
            ("P", "ranks before the other points on the same item"),
            ("P", "takes precedence over G"),
        )
        for rid, phrase in precedence:
            self.assertIn(phrase, rules[rid], f"rule {rid} lost precedence statement: {phrase!r}")

    def test_policy_is_linked_from_domain_doc(self):
        domain = (ROOT / "docs/agents/domain.md").read_text(encoding="utf-8")
        self.assertIn("decision-policy.md", domain)


if __name__ == "__main__":
    unittest.main()
