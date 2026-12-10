"""守住 PROTOCOL 里 submit_tickets 后面那句“验收条件要能交付”的规则（#146 第 1 条）。"""
import unittest

from sia import workflow

KEY = "申请已提交，附编号"


def rule_line(text: str) -> str:
    lines = [ln for ln in text.splitlines() if KEY in ln]
    assert len(lines) == 1, lines
    return lines[0]


class ProtocolTicketsRule(unittest.TestCase):
    def test_rule_once_between_submit_tickets_and_amend(self):
        p = workflow.PROTOCOL
        self.assertEqual(p.count(KEY), 1)
        pos = p.index(KEY)
        self.assertLess(p.index("submit_tickets"), pos)
        self.assertLess(pos, p.index('"amend"'))

    def test_rule_has_three_points(self):
        line = rule_line(workflow.PROTOCOL)
        for kw in ("一次尝试", "审查副本", "单独开一张任务单", KEY, "blocked_by"):
            self.assertEqual(line.count(kw), 1, kw)
        self.assertNotIn('{"', line)

    def test_implementer_brief_has_rule_once(self):
        brief = workflow.ROLE_BRIEF["implementer"]
        self.assertEqual(brief.count(KEY), 1)
        self.assertIn(rule_line(workflow.PROTOCOL), brief)


if __name__ == "__main__":
    unittest.main()
