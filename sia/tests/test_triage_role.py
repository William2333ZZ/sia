"""Checks on triage-role.md and on the triage rules and labels it refers to."""

import ast
import json
from pathlib import Path
import re
import unittest

from sia.han import CJK

ROOT = Path(__file__).resolve().parents[2]
ROLE = (ROOT / "docs/agents/triage-role.md").read_text(encoding="utf-8")
POLICY = (ROOT / "docs/agents/decision-policy.md").read_text(encoding="utf-8")
LABELS = (ROOT / "docs/agents/triage-labels.md").read_text(encoding="utf-8")
CASES = {
    c["id"]: c
    for c in json.loads(
        (Path(__file__).parent / "decision_cases.json").read_text(encoding="utf-8")
    )["cases"]
}

# The six decision words the Kernel reads on a follow-up, in order.
ACCEPTED_KINDS = [
    "approve", "reject and close", "reject and wait for #N",
    "merge into #N", "missing: <what>; <what>", "escalate",
]

# Each item rule L's conclusion sends to a person, with a phrase its line under
# "What goes to a person" must contain.
RULE_L_LINES = {
    "A Kernel change": "Kernel",
    "loosening any limit or permission": "loosening a limit or a permission",
    "credentials": "money, an account or credentials",
    "publishing or pushing externally": "publishing, pushing",
    "deleting data": "deleting data",
    "a design-choice decision": "design choice",
    "re-queueing after a failure (rule F)": "rule F",
    "a record that contradicts itself": "contradicts itself",
    "a rule N observation with no work item to wait for": "rule N",
    "a rule G wait with no work item number": "rule G",
    "anything you cannot be sure of": "cannot be sure",
}


def policy_ids():
    return set(re.findall(r"^### ([A-Z])\. ", POLICY, flags=re.MULTILINE))


def policy_kinds_english():
    m = re.search(r"^\*\*Decision kinds\*\*: (.*)$", POLICY, flags=re.MULTILINE)
    if m is None:
        raise AssertionError("decision-policy has no **Decision kinds**: line; sync this test")
    return [k.strip() for k in m.group(1).split("|")]


def cited_ids(text):
    return set(re.findall(r"(?:规则|rule) ([A-Z])\b", text))


def section_of(text, title, end="\n## "):
    """Return the part of text after `title` up to `end`; fail with a clear message."""
    if title not in text:
        raise AssertionError(f"找不到小节标题“{title}”：标题被改名了？请同步测试")
    return text.split(title, 1)[1].split(end, 1)[0]


def rule_l_conclusion():
    body = section_of(POLICY, "### L. ", "###")
    m = re.search(r"\*\*Conclusion\*\*: (.*)", body)
    if m is None:
        raise AssertionError("rule L has no **Conclusion** line; sync this test")
    return m.group(1)


def rule_l_categories():
    head = rule_l_conclusion().split(": triage must not decide", 1)[0]
    return [c.strip() for c in head.split(";") if c.strip()]


class TriageRole(unittest.TestCase):
    def test_cited_rules_exist(self):
        cited = cited_ids(ROLE)
        self.assertTrue(cited)
        self.assertLessEqual(cited, policy_ids(), cited - policy_ids())


class NewRolePage(unittest.TestCase):
    """#1372: the short English role page is checked against the rules and labels."""

    def test_has_no_chinese(self):
        hits = [m.group(0) for m in CJK.finditer(ROLE)]
        self.assertEqual(hits, [], "triage-role.md 里还有中文字符")

    def test_size_at_most_7000_bytes(self):
        size = len(ROLE.encode("utf-8"))
        self.assertLessEqual(size, 7000, f"triage-role.md 有 {size} 字节，上限 7000")

    def test_decision_table_matches_policy_kinds(self):
        table = section_of(ROLE, "## The answer")
        words = re.findall(r"^\| `([^`]+)` \|", table, flags=re.MULTILINE)
        self.assertEqual(len(ACCEPTED_KINDS), 6)
        self.assertEqual(policy_kinds_english(), ACCEPTED_KINDS)
        self.assertEqual(words, ACCEPTED_KINDS)

    def test_what_goes_to_a_person_covers_rule_l(self):
        cats = rule_l_categories()
        self.assertEqual(set(cats), set(RULE_L_LINES), "规则 L 类别变了，请同步测试")
        section = section_of(ROLE, "## What goes to a person")
        bullets = [l for l in section.splitlines() if l.startswith("- ")]
        for cat, phrase in RULE_L_LINES.items():
            self.assertTrue(any(phrase in b for b in bullets),
                            f"“What goes to a person”缺规则 L 类别“{cat}”的对应行（应含“{phrase}”）")

    def test_examples_have_three_lines_and_cite_existing_rules(self):
        examples = section_of(ROLE, "\n## Examples")
        blocks = re.findall(r"```\n(.*?)```", examples, flags=re.DOTALL)
        self.assertGreaterEqual(len(blocks), 3, "示例少于 3 个，解析失败？")
        for block in blocks:
            lines = block.rstrip("\n").split("\n")
            self.assertEqual(len(lines), 3, lines)
            self.assertTrue(lines[0].startswith("Decision: "), lines[0])
            self.assertTrue(lines[1].startswith("Rules: "), lines[1])
            self.assertTrue(lines[2].startswith("Reason: "), lines[2])
            decision = lines[0][len("Decision: "):].strip()
            letters = cited_ids(lines[1])
            self.assertTrue(letters, lines[1])
            self.assertLessEqual(letters, policy_ids(), lines[1])
            speaks_escalate = decision.split(" ", 1)[0] == "escalate"
            self.assertEqual("L" in letters, speaks_escalate,
                             f"决定“{decision}”与是否引用规则 L 不一致")


class PolicyChecks(unittest.TestCase):
    """Checks of decision-policy.md and triage-labels.md that stay."""

    def test_policy_documents_scope_limit_wording(self):
        head = POLICY.split("## Rules", 1)[0]
        self.assertIn("**Scope limits**", head)
        self.assertIn("X belongs to #N, leave it alone", head)
        self.assertIn("do not do", head)
        self.assertNotIn("**Priority**", head)

    def test_rule_i_wording(self):
        i = section_of(POLICY, "### I. ", "###")
        self.assertIn('write "escalate" as the decision, put rule L on the Rules line, and begin the Reason line with "Category: protected path"', i)
        self.assertIn("the protected parts are left to the decision maker", i)
        self.assertIn("Only partly protected: approve, and write in the scope limits that the protected parts are left to the decision maker.", i)
        self.assertIn("I before L", POLICY)

    def test_rule_n_written_in_policy(self):
        self.assertIn("### N. Observe first", POLICY)
        n = section_of(POLICY, "### N. ", "###")
        self.assertIn('"reject and wait for #N"', n)
        self.assertIn('"escalate"', n)
        for banned in ("wait for <the feature next changed>", "wait for <stage name> to end"):
            for name, text in (("docs/agents/triage-role.md", ROLE),
                               ("docs/agents/decision-policy.md", POLICY)):
                self.assertNotIn(banned, text, f"{name} still teaches a wait without a number: {banned}")

    def test_rule_p_priority_over_g_written_in_policy(self):
        p = section_of(POLICY, "### P. ", "###")
        for w in ("whether a benchmark question was edited to fit its answers",
                  "whether the original answers are kept on record",
                  "whether the classifier is on the same side as the side judged",
                  "fooled by empty data", "ranks before the other points",
                  "takes precedence over G", "The decision maker uses these numbers"):
            self.assertIn(w, p)

    def test_rule_p_example_not_copied_from_431(self):
        body = section_of(POLICY, "### P. ", "\n## ")
        for phrase in ("four items", "benchmark question already explained as edited",
                       "original answers not kept", "prefix too wide"):
            self.assertNotIn(phrase, body)
        self.assertNotIn("前缀过宽", json.dumps(CASES[32], ensure_ascii=False))

    def test_escalation_categories_are_in_rule_l(self):
        concl = rule_l_conclusion()
        for cat in ("re-queueing after a failure", "a record that contradicts itself"):
            self.assertIn(cat, concl, f"rule L does not list escalation category {cat!r}")

    def test_new_cases_present(self):
        self.assertTrue({31, 32, 33} <= set(CASES))
        self.assertIn("上交给人", CASES[31]["decision"])
        self.assertEqual(set(CASES[32]["rules"]), {"P", "G"})
        self.assertIn("范围限定", CASES[33]["decision"])

    def test_triage_labels_priority_section_is_english(self):
        self.assertIn("## Priority labels", LABELS)
        for s in ("`p0`", "`p1`", "`p2`", "counts as `p2`", "one priority label",
                  "decision maker sets the priority"):
            self.assertIn(s, LABELS)
        self.assertNotIn("Triage may suggest one", LABELS)
        for s in ("## 优先级标签", "没标的按 `p2` 算", "优先级由决定方定"):
            self.assertNotIn(s, LABELS)

    def test_triage_labels_fault_section_is_english_and_keeps_both_markers(self):
        self.assertIn("## Issues about a fault", LABELS)
        for s in ("`bug`", "类型：修毛病", "Type: fix", "line of its own",
                  "fails because of the fault", "failure before the fix", "pass after it"):
            self.assertIn(s, LABELS)
        for s in ("## 修毛病的单", "大小写不论", "缺了把关方不放行"):
            self.assertNotIn(s, LABELS)

    def test_triage_labels_top_table_kept_with_two_columns(self):
        self.assertIn("| Label in mattpocock/skills | Label in our tracker | Meaning", LABELS)
        for label in ("needs-triage", "needs-info", "ready-for-agent", "ready-for-human", "wontfix"):
            self.assertIn(f"| `{label}`", LABELS)


class RefusedWord(unittest.TestCase):
    REFUSED = "不派，转决定方"

    def test_refused_decision_word_is_gone(self):
        for rel in ("docs/agents/triage-role.md", "docs/agents/decision-policy.md",
                    "sia/tests/decision_cases.json"):
            lines = (ROOT / rel).read_text(encoding="utf-8").splitlines()
            held = [i for i, line in enumerate(lines, 1) if self.REFUSED in line]
            self.assertEqual(held, [], f"{rel} 第 {held} 行还写着内核不认的“{self.REFUSED}”，改成“上交给人”")


class MainBlockLast(unittest.TestCase):
    """#502 point 3: no class/def may follow the if __name__ block, or running the file directly would silently skip those tests."""

    def test_nothing_defined_after_main_block(self):
        tree = ast.parse(Path(__file__).read_text(encoding="utf-8"))
        idx = [i for i, n in enumerate(tree.body)
               if isinstance(n, ast.If) and ast.unparse(n.test) == "__name__ == '__main__'"]
        self.assertEqual(len(idx), 1)
        after = tree.body[idx[0] + 1:]
        self.assertEqual([n for n in after if isinstance(n, (ast.ClassDef, ast.FunctionDef))], [])


if __name__ == "__main__":
    unittest.main()
