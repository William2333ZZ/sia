"""#786: rule 2 of the picking-work page (where acceptance criteria are described) has a wording rule:
to say existing tests stay unchanged, write that all existing tests are kept and assertions are not changed,
without the word for delete; an issue that really deletes things still says what it deletes."""

import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
# Fixed phrases for each point of the rule: the recommended wording, three wordings to avoid, the reason, the limit
PHRASES = (
    "现有测试全部保留、断言不改",
    "现有测试一条不删", "没有删掉现有测试", "不删现有测试",
    "内容筛查见到“删”字就把整张单交给人批",
    "这条只管“测试保持不动”这一句",
    "真要删东西的单", "照旧写明要删什么", "不许为了躲筛查换说法",
)


def picking_text():
    return (ROOT / "docs" / "agents" / "picking-work.md").read_text(encoding="utf-8")


def rule2(text):
    """Full text of rule 2 (from "2. " up to "3. "); None if absent."""
    start, end = text.find("\n2. "), text.find("\n3. ")
    if start < 0 or end < start:
        return None
    return text[start:end]


def wording_bullet(text):
    """The one bullet under rule 2 that states this wording rule (one line); None if absent."""
    rule = rule2(text) or ""
    lines = [l for l in rule.splitlines() if l.startswith("   - ") and PHRASES[0] in l]
    return lines[0] if len(lines) == 1 else None


def problems(text):
    bullet = wording_bullet(text)
    if bullet is None:
        return ["第 2 条下面没有（或不止一个）写着“现有测试全部保留、断言不改”的小项"]
    return [f"这一小项里读不到：{p}" for p in PHRASES if p not in bullet]


class KeepTestsWordingRule(unittest.TestCase):
    def test_rule_present_in_acceptance_clause_with_limit(self):
        self.assertEqual(problems(picking_text()), [])

    def test_check_fails_when_rule_or_any_phrase_missing(self):
        text = picking_text()
        bullet = wording_bullet(text)
        self.assertEqual(len(problems(text.replace(bullet + "\n", "", 1))), 1)
        for phrase in PHRASES[1:]:
            broken = text.replace(bullet, bullet.replace(phrase, ""), 1)
            self.assertIn(f"这一小项里读不到：{phrase}", problems(broken), phrase)

    def test_rule_elsewhere_does_not_count(self):
        # Moving the bullet outside rule 2 (for example to the end of the file) does not count:
        # it must sit where acceptance criteria are described
        text = picking_text()
        bullet = wording_bullet(text)
        moved = text.replace(bullet + "\n", "", 1) + bullet + "\n"
        self.assertEqual(len(problems(moved)), 1)

    def test_bullet_sits_next_to_acceptance_wording(self):
        # It follows directly after the bullet requiring that acceptance criteria include that all tests pass
        lines = rule2(picking_text()).splitlines()
        i = lines.index(wording_bullet(picking_text()))
        self.assertIn("做成的条件必须含“全部测试通过”", lines[i - 1])


if __name__ == "__main__":
    unittest.main()
