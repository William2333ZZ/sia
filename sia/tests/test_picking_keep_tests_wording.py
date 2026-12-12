"""#786：选活的规矩第 2 条（讲验收条件怎么写的地方）里有一条措辞规矩——
说现有测试保持不动时写“现有测试全部保留、断言不改”，不用“删”字；真要删东西的单照旧写明。"""

import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
# 规矩里每件事的固定短语：推荐说法、三种不要的说法、原因、限定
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
    """第 2 条全文（从“2. ”到“3. ”之前）；没有就返回 None。"""
    start, end = text.find("\n2. "), text.find("\n3. ")
    if start < 0 or end < start:
        return None
    return text[start:end]


def wording_bullet(text):
    """第 2 条下面讲这条措辞规矩的那一个小项（一行）；没有就返回 None。"""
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
        # 挪到第 2 条之外（例如文末）不算：必须在讲验收条件怎么写的地方
        text = picking_text()
        bullet = wording_bullet(text)
        moved = text.replace(bullet + "\n", "", 1) + bullet + "\n"
        self.assertEqual(len(problems(moved)), 1)

    def test_bullet_sits_next_to_acceptance_wording(self):
        # 紧跟在“做成的条件必须含‘全部测试通过’”那一小项后面
        lines = rule2(picking_text()).splitlines()
        i = lines.index(wording_bullet(picking_text()))
        self.assertIn("做成的条件必须含“全部测试通过”", lines[i - 1])


if __name__ == "__main__":
    unittest.main()
