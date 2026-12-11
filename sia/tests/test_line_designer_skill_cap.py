"""docs/line-designer.md 里写的技能请求上限要和 workflow.MAX_SKILL_REQUESTS 一致。"""

import json
import re
import tempfile
import unittest
from pathlib import Path

from sia import linepackage, workflow
from sia.definition import DefinitionError
from sia.tests.test_line_package import ITEM, NODES, PROJECT, make_pkg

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

    def test_linepackage_rejects_review_station_without_reject_to(self):
        nodes = json.loads(json.dumps(NODES))
        del nodes[3]["reject_to"], nodes[3]["max_reworks"]
        with tempfile.TemporaryDirectory() as root:
            d = make_pkg(root, nodes)
            msg = {"mode": "work", "request": "r", "item": ITEM, "project": PROJECT, "history": [],
                   "line": {"name": "demo-line", "dir": str(d)}}
            with self.assertRaises(DefinitionError) as cm:
                linepackage.load(msg)
        doc_line = next(l for l in DOC.splitlines() if "Line 包里审查站没写 reject_to" in l)
        self.assertIn("审查站 X 没写 reject_to：审不过没有地方可退", doc_line)
        self.assertIn("审查站 check-it 没写 reject_to：审不过没有地方可退", str(cm.exception))

    def test_doc_says_check_does_not_catch_it(self):
        self.assertIn("`sia lines check` 查不出“审查站没写 reject_to”", DOC)


if __name__ == "__main__":
    unittest.main()
