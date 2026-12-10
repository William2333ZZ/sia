"""docs/goal.md 的“用户的原话”必须与决定方给的原话逐字一致；选活规矩文档必须存在。"""

import re
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[2]

QUOTES = [
    "不对，我的目标是自举形成sia超级智能部门",
    "它自己定、自己改",
    "我觉得编排不要太死板，就是把claude当作人来的这种信任",
    "我建议你再想想，可以懂技术来帮助部门设计流程，也可以不懂技术",
    "或者我制作成 产线，来产出结果，产线上 1 是流程 2 是智能体？",
    "你暂时不要做其他的吧，你先自举起来",
    "自我迭代就应该一直运行对吧",
]


class GoalDoc(unittest.TestCase):
    def test_quotes_verbatim(self):
        text = (ROOT / "docs" / "goal.md").read_text(encoding="utf-8")
        section = text.partition("## 一、用户的原话")[2].partition("\n## ")[0]
        found = [re.sub(r"（\d{4}-\d{2}-\d{2}）$", "", ln[2:].strip()).strip("“”") for ln in section.splitlines() if ln.startswith("- ")]
        self.assertEqual(found, QUOTES)

    def test_other_sections_and_appendix(self):
        text = (ROOT / "docs" / "goal.md").read_text(encoding="utf-8")
        for h in ("## 二、决定方对这些话的理解", "## 三、当前阶段的唯一优先", "## 附录：离闭环还差什么"):
            self.assertIn(h, text)

    def test_picking_work_numbered(self):
        text = (ROOT / "docs" / "agents" / "picking-work.md").read_text(encoding="utf-8")
        self.assertIn("sia/order.py", text)
        numbered = [ln for ln in text.splitlines() if ln[:2].rstrip(".").isdigit() and ln[1:3] == ". "]
        self.assertGreaterEqual(len(numbered), 8)

    NEW_ITEM3 = "附录与仓库对不上时，写进 `notes.json` 的 `needs_decision`，不提成单"
    OLD_ITEM3 = "附录与仓库对不上时，写进 `notes.json` 的 `needs_backfill` 或 `needs_decision`，不提成单"

    @staticmethod
    def item3_ok(text):
        m = re.search(r"^3\. .*?(?=^4\. )", text, re.MULTILINE | re.DOTALL)
        return bool(m) and GoalDoc.NEW_ITEM3 in m.group(0) and "needs_backfill" not in m.group(0)

    def test_picking_work_item3_no_appendix_orders(self):
        text = (ROOT / "docs" / "agents" / "picking-work.md").read_text(encoding="utf-8")
        self.assertNotIn("改正附录", text)
        self.assertTrue(self.item3_ok(text))
        self.assertIn("needs_backfill", text)  # 第 8 条和文末格式保留

    def test_item3_check_fails_on_old_sentence(self):
        text = (ROOT / "docs" / "agents" / "picking-work.md").read_text(encoding="utf-8")
        self.assertFalse(self.item3_ok(text.replace(self.NEW_ITEM3, self.OLD_ITEM3)))

    def test_appendix_backfilled_2026_12_10(self):
        text = (ROOT / "docs" / "goal.md").read_text(encoding="utf-8")
        appendix = text.partition("## 附录：离闭环还差什么")[2]
        parts = appendix.split("### ")
        one, two, three = parts[1], parts[2], parts[3]
        for k in ("连续失败暂停", "额度", "sia unpause", "已在内核换上"):
            self.assertIn(k, one)
        for k in ("sia/tests/triage_bench/", "docs/research/triage-bench-summary.md", "分诊 Agent 已换上", "只给建议"):
            self.assertIn(k, two)
        for k in ("serves", "goal 原文", "out_of_scope", "sia bootstrap-check", "选活 Run 已换上", "不自动批准"):
            self.assertIn(k, three)
        self.assertTrue((ROOT / "docs" / "research" / "triage-bench-summary.md").exists())


if __name__ == "__main__":
    unittest.main()
