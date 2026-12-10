"""workflow-backlog.md 的 #106 一节必须与 sia.workflow 的实际封顶一致。"""

import re
from pathlib import Path
import unittest

from sia.workflow import MAX_RETURNS

DOC = Path(__file__).resolve().parents[2] / "docs" / "research" / "workflow-backlog.md"


def section_106() -> str:
    text = DOC.read_text(encoding="utf-8")
    m = re.search(r"^### #106 .*?(?=^### )", text, re.S | re.M)
    assert m, "找不到 #106 一节"
    return m.group(0)


class Backlog106(unittest.TestCase):
    def test_no_stale_claims(self):
        s = section_106()
        self.assertNotIn("循环确实无上限", s)
        self.assertNotIn("需要内核的维护者说明失败条件", s)

    def test_cites_source(self):
        s = section_106()
        self.assertIn("MAX_RETURNS", s)
        self.assertIn("#467", s)

    def test_cap_number_matches_code(self):
        nums = re.findall(r"MAX_RETURNS\s*=\s*(\d+)", section_106())
        self.assertTrue(nums)
        for n in nums:
            self.assertEqual(int(n), MAX_RETURNS)

    def test_three_refusal_cases(self):
        s = section_106()
        for k in ("1.", "2.", "3.", "ok:false", "不会因为“忙”"):
            self.assertIn(k, s)


if __name__ == "__main__":
    unittest.main()
