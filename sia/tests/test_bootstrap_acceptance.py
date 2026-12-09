"""docs/bootstrap-acceptance.md：条件编号不重复，四条各 3–6 个条件，每条最后一个是端到端。"""

from collections import Counter
from pathlib import Path
import re
import unittest

ROOT = Path(__file__).resolve().parents[2]
TEXT = (ROOT / "docs" / "bootstrap-acceptance.md").read_text(encoding="utf-8")
ITEM = re.compile(r"^- \*\*(B(\d)\.(\d+)) ", re.MULTILINE)


def conditions():
    """[(编号, 条号, 序号, 该条件所在行)]"""
    out = []
    for m in ITEM.finditer(TEXT):
        line = TEXT[m.start():].split("\n", 1)[0]
        out.append((m.group(1), int(m.group(2)), int(m.group(3)), line))
    return out


class BootstrapAcceptance(unittest.TestCase):
    def test_ids_unique(self):
        dup = [i for i, n in Counter(c[0] for c in conditions()).items() if n > 1]
        self.assertEqual(dup, [])

    def test_each_of_four_has_3_to_6(self):
        by = Counter(c[1] for c in conditions())
        self.assertEqual(sorted(by), [1, 2, 3, 4])
        for g in (1, 2, 3, 4):
            self.assertGreaterEqual(by[g], 3, f"B{g}")
            self.assertLessEqual(by[g], 6, f"B{g}")

    def test_numbers_consecutive_and_last_is_end_to_end(self):
        for g in (1, 2, 3, 4):
            items = [c for c in conditions() if c[1] == g]
            self.assertEqual([c[2] for c in items], list(range(1, len(items) + 1)), f"B{g}")
            self.assertIn("端到端", items[-1][3], f"B{g} 最后一个条件")

    def test_every_condition_has_how_and_status(self):
        for cid, _, _, line in conditions():
            self.assertIn("现在：", line, cid)
            self.assertTrue("怎么查" in line or "认定" in line, cid)

    def test_overall_section(self):
        self.assertIn("## 整体闭合", TEXT)


if __name__ == "__main__":
    unittest.main()
