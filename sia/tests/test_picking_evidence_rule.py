"""#754: rule 10 of the picking-work page: every claim about the repo's current state in a draft carries
the command and output run in the running version (the practice comes from pstack's interrogate). Only the
picking half of B7.3 is built."""

import unittest
from pathlib import Path

from sia import order
from sia.tests.test_order_picking import PICKING, judge, with_

ROOT = Path(__file__).resolve().parents[2]


class DraftWithEvidence(unittest.TestCase):
    EVIDENCE = {"ref": "Evidence 1",
                "content": "命令：grep -c \"pstack\" docs/agents/picking-work.md\n输出：0\n"
                           "说明：运行版本里选活的规矩一处都没提 pstack。"}

    def draft(self, content=None):
        entry = dict(self.EVIDENCE, **({} if content is None else {"content": content}))
        return with_(PICKING, deliverable=PICKING["deliverable"] + "（现状见 Evidence 1）", references=[entry])

    def test_draft_written_per_rule_10_passes_judge(self):
        content = self.EVIDENCE["content"]
        self.assertLess(content.index("命令："), content.index("输出："))
        self.assertLess(content.index("输出："), content.index("说明："))
        j = judge(self.draft())
        self.assertTrue(j.ok, j.explain())

    def test_placeholder_evidence_is_caught(self):
        j = judge(self.draft("见原文"))
        self.assertFalse(j.ok)
        self.assertIn(order.PLACEHOLDER_REFERENCE, j.codes())


if __name__ == "__main__":
    unittest.main()
