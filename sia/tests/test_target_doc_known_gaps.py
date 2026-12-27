"""docs/target.md“已知的缺口”里写的现状与 project.json 一致（#546，#512 第 2 条）。"""

import json
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


class KnownGapsDoc(unittest.TestCase):
    def test_gap_section_states_not_first_order_limit(self):
        text = (ROOT / "docs/target.md").read_text(encoding="utf-8")
        m = re.search(r"^## Known gaps.*?(?=^## |\Z)", text, re.S | re.M)
        self.assertIsNotNone(m)
        sec = m.group(0)
        self.assertIn("AGENTS.md", sec)
        self.assertIn("README", sec)
        self.assertTrue("没有就不用管" in sec or "没有就不提" in sec)

    def test_project_json_matches_doc(self):
        data = json.loads((ROOT / "sia/targets/project.json").read_text(encoding="utf-8"))
        self.assertIn("没有就不用管", data["not_first_order"])


if __name__ == "__main__":
    unittest.main()
