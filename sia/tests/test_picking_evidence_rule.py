"""#754：选活的规矩第 13 条——草稿里每条关于仓库现状的说法都带在运行版本里跑出来的命令和输出
（做法取自 pstack 的 interrogate）。只做成 B7.3 的选活这一半，B7.3 仍是不满足。"""

import hashlib
import unittest
from pathlib import Path

from sia import order
from sia.tests import test_bootstrap_acceptance as acceptance
from sia.tests.test_goal_doc import RULE_12_SHA256
from sia.tests.test_order_picking import PICKING, judge, with_

ROOT = Path(__file__).resolve().parents[2]
SECTION = "\n## 材料包与交回格式"
# 第 13 条里每件事的固定短语
RULE_13_PHRASES = (
    "pstack", "interrogate", "没跑过的不写",
    "关于仓库现状的说法", "运行版本（../impl）",
    "实测1", "命令：", "输出：", "说明：", "只留了相关的行", "见实测N",
    "没有核对", "内核递进来的 planning 材料（第 3 条、第 12 条）里的记载",
    "写明出自哪份材料", "不当成自己核对过的事实",
    "复现不出来", "就不提这张单",
    "交之前把每条“实测”的命令重跑一遍",
    "运行版本只读", "不写进 ../impl", "/vendor/pstack",
    "skills/interrogate/SKILL.md", "不用斜杠命令", "推不出就不找",
)
POINTER = "草稿里关于仓库现状的说法要带“实测”条目（见第 13 条）"


def picking_text():
    return (ROOT / "docs" / "agents" / "picking-work.md").read_text(encoding="utf-8")


def rule13(text):
    """第 13 条全文（从“13. ”到“## 材料包与交回格式”之前）；位置不对或没有就返回 None。"""
    start, end = text.find("\n13. "), text.find(SECTION)
    if start < 0 or end < 0 or not text.find("\n12. ") < start < end:
        return None
    return text[start:end]


def rule13_problems(text):
    """第 13 条缺了什么；齐全就返回空列表。"""
    rule = rule13(text)
    if rule is None:
        return ["第 12 条之后、“## 材料包与交回格式”之前没有以“13. ”开头的一条"]
    return [f"第 13 条里读不到：{p}" for p in RULE_13_PHRASES if p not in rule]


class Rule13InPlace(unittest.TestCase):
    def test_rule_13_present_with_fixed_phrases(self):
        self.assertEqual(rule13_problems(picking_text()), [])

    def test_check_fails_when_rule_13_removed(self):
        text = picking_text()
        without = text.replace(rule13(text), "", 1)
        self.assertNotIn("\n13. ", without)
        self.assertEqual(len(rule13_problems(without)), 1)
        # 少一个短语也查得出
        for phrase in RULE_13_PHRASES:
            changed = text.replace(rule13(text), rule13(text).replace(phrase, ""), 1)
            self.assertTrue(rule13_problems(changed), phrase)

    def test_kernel_side_sources_include_rule_12_materials(self):
        # #756：可引的材料不只第 3 条的五份，还有第 12 条另递的两份
        rule = rule13(picking_text())
        self.assertNotIn("材料（第 3 条）里的记载", rule)
        narrowed = picking_text().replace("（第 3 条、第 12 条）里的记载", "（第 3 条）里的记载", 1)
        self.assertIn("第 13 条里读不到：内核递进来的 planning 材料（第 3 条、第 12 条）里的记载",
                      rule13_problems(narrowed))

    def test_blank_line_between_rule_12_and_13(self):
        text = picking_text()
        self.assertEqual(text.count("\n13. "), 1)
        self.assertEqual(text[text.index("\n13. ") - 1], "\n")

    def test_rule_12_untouched(self):
        text = picking_text()
        rule12 = text[text.index("\n12. "):text.index("\n13. ")]
        self.assertEqual(hashlib.sha256(rule12.encode("utf-8")).hexdigest(), RULE_12_SHA256)

    def test_hand_back_section_points_to_rule_13(self):
        text = picking_text()
        hand_back = text[text.index("### 交回去的东西"):]
        bullet = next(ln for ln in hand_back.splitlines() if ln.startswith("- `orders/*.json`"))
        self.assertIn(POINTER, bullet)


class DraftWithEvidence(unittest.TestCase):
    EVIDENCE = {"ref": "实测1",
                "content": "命令：grep -c \"pstack\" docs/agents/picking-work.md\n输出：0\n"
                           "说明：运行版本里选活的规矩一处都没提 pstack。"}

    def draft(self, content=None):
        entry = dict(self.EVIDENCE, **({} if content is None else {"content": content}))
        return with_(PICKING, deliverable=PICKING["deliverable"] + "（现状见实测1）", references=[entry])

    def test_draft_written_per_rule_13_passes_judge(self):
        content = self.EVIDENCE["content"]
        self.assertLess(content.index("命令："), content.index("输出："))
        self.assertLess(content.index("输出："), content.index("说明："))
        j = judge(self.draft())
        self.assertTrue(j.ok, j.explain())

    def test_placeholder_evidence_is_caught(self):
        j = judge(self.draft("见原文"))
        self.assertFalse(j.ok)
        self.assertIn(order.PLACEHOLDER_REFERENCE, j.codes())


class ChecklistAndGoalHonest(unittest.TestCase):
    def test_b73_now_says_which_half_is_done(self):
        line = [c[3] for c in acceptance.conditions() if c[0] == "B7.3"][0]
        now = line.rsplit("现在：", 1)[1]
        # #814：答复原文换成决定方 2026-12-13 的那一段；批准 Agent 那一半由“决定方直接做”改成“有没有做成没有核对”
        original = acceptance.BootstrapAcceptance.KEEPER_ANSWER_1
        self.assertTrue(now.startswith("不满足（"))
        self.assertTrue(now.endswith(original))
        before, sep, _ = now.partition("决定方答复原文：")
        self.assertTrue(sep)
        for part in ("选活这一半已做", "#754", "第 13 条", "2026-12-12",
                     "批准 Order 的 Agent 那一半在 Kernel", "有没有做成没有核对", "两半都做成才算满足"):
            self.assertIn(part, before, part)
        self.assertNotIn("由决定方直接做", before)
        # 选活那句在括号里的中文概括之后
        self.assertLess(before.index("决定方没有核对）"), before.index("选活这一半已做"))

    def test_goal_appendix_line_matches(self):
        text = (ROOT / "docs" / "goal.md").read_text(encoding="utf-8")
        four = text.partition("\n### 4. ")[2].partition("\n### ")[0]
        lines = [ln for ln in text.splitlines() if "（B7.3）" in ln]
        self.assertEqual(len(lines), 1)
        self.assertIn(lines[0], four)
        line = lines[0]
        self.assertNotIn("它们的提示还没有用", line)  # 旧说法：两个 Agent 的提示都没有用
        self.assertNotIn("选活 Run 的提示还没有用", line)
        self.assertNotIn("批准 Order 的 Agent 的提示还没有用", line)  # #814：决定方没有对着提示原文核对过
        for part in ("选活 Run 的规矩已写进", "第 13 条", "批准 Order 的 Agent 的提示有没有照 pstack 的做法办，决定方没有核对",
                     "仍是不满足"):
            self.assertIn(part, line, part)


if __name__ == "__main__":
    unittest.main()
