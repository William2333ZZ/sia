"""docs/line-designer.md 里写的技能请求上限要和 workflow.MAX_SKILL_REQUESTS 一致。"""

import re
import unittest
from pathlib import Path

from sia import workflow

DOC = (Path(__file__).resolve().parents[2] / "docs" / "line-designer.md").read_text(encoding="utf-8")


class SkillCapDocTest(unittest.TestCase):
    def test_max_count_matches_code(self):
        m = re.search(r"同一节点连续请求技能最多\s*(\d+)\s*次", DOC)
        self.assertIsNotNone(m, "说明里没写“同一节点连续请求技能最多 N 次”")
        self.assertEqual(int(m.group(1)), workflow.MAX_SKILL_REQUESTS)

    def test_failing_request_number_matches_code(self):
        m = re.search(r"第\s*(\d+)\s*次按不通过收尾", DOC)
        self.assertIsNotNone(m, "说明里没写“第 M 次按不通过收尾”")
        self.assertEqual(int(m.group(1)), workflow.MAX_SKILL_REQUESTS + 1)

    def test_default_line_has_no_cap(self):
        self.assertIn("默认 Line 的动手方没有这个上限", DOC)


class RejectToDocTest(unittest.TestCase):
    def test_review_station_must_write_reject_to(self):
        self.assertNotIn("是审查站，可以退回", DOC)
        self.assertIn("必须写 `reject_to` 和 `max_reworks`", DOC)

    def test_error_list_has_linepackage_message(self):
        self.assertIn("审查站 X 没写 reject_to：审不过没有地方可退", DOC)
        src = (Path(__file__).resolve().parents[1] / "linepackage.py").read_text(encoding="utf-8")
        self.assertIn("审查站 {n.id} 没写 reject_to：审不过没有地方可退", src)


if __name__ == "__main__":
    unittest.main()
