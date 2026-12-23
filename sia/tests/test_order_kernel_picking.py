"""#676：选活能把 Kernel 侧的活提成带 kernel-line 标签的草稿；同一时间只提一张。"""

import unittest
from pathlib import Path

from sia import order
from sia.tests.test_order_picking import PICKING, judge, with_

ROOT = Path(__file__).resolve().parents[2]

KERNEL = with_(
    PICKING,
    labels=["kernel-line"],
    serves="B4.1",
    deliverable="Kernel 在候选失败时给出可读的失败原因，并写进这一轮的结果里",
    acceptance=["候选检查失败后，结果里能看到失败的那一项和原因", "全部测试通过"],
)

OPEN_NONE = "- #10 某个普通单（还没批准；标签：p1）\n- #11 另一个（已批准，排队中）\n"
OPEN_ONE = OPEN_NONE + "- #12 Kernel 侧的单（第 3 次 Run 正在做；标签：p1, kernel-line）\n"


def can_pick_kernel(open_items_md: str, draft: dict) -> bool:
    """选活的决定：已有开着的 Kernel 单就不提；否则草稿要过 judge。"""
    return not order.open_kernel_items(open_items_md) and judge(draft).ok


class KernelDraft(unittest.TestCase):
    def test_qualified_kernel_draft_passes(self):
        j = judge(KERNEL)
        self.assertTrue(j.ok, j.explain())

    def test_labels_validated(self):
        self.assertIn(order.BAD_FORMAT, judge(with_(KERNEL, labels=["other"])).codes())
        self.assertIn(order.BAD_FORMAT, judge(with_(KERNEL, labels="kernel-line")).codes())

    def test_draft_naming_a_file_is_rejected(self):
        for d in ({"deliverable": "在 kernel/keeper.py 里加上失败原因的输出"},
                  {"acceptance": ["改 kernel/runner 目录下的 run.py 后能看到原因", "全部测试通过"]}):
            self.assertIn(order.NO_KERNEL_FILES, judge(with_(KERNEL, **d)).codes(), d)

    def test_file_inside_chinese_without_spaces_is_rejected(self):
        for d in ({"deliverable": "在kernel/keeper.py里加上失败原因的输出"},
                  {"acceptance": ["让keeper.py输出原因并写进结果", "全部测试通过"]},
                  {"deliverable": "改kernel/keeper.py。"}):
            self.assertIn(order.NO_KERNEL_FILES, judge(with_(KERNEL, **d)).codes(), d)

    def test_plain_behavior_text_not_flagged(self):
        for d in ({"deliverable": "失败时输出原因，版本号 1.2 也要显示"},
                  {"acceptance": ["结果里写明失败的是哪一步/哪一项", "全部测试通过"]}):
            self.assertNotIn(order.NO_KERNEL_FILES, judge(with_(KERNEL, **d)).codes(), d)

    def test_file_rule_only_for_kernel_label(self):
        o = with_(PICKING, deliverable="在 sia/order.py 里加一个检查，让它报错更清楚")
        self.assertNotIn(order.NO_KERNEL_FILES, judge(o).codes())

    def test_kernel_draft_still_a_draft(self):
        self.assertIn(order.PICKING_NOT_DRAFT, judge(with_(KERNEL, status="ready")).codes())


class OnlyOneAtATime(unittest.TestCase):
    def test_picks_when_no_open_kernel_item(self):
        self.assertEqual(order.open_kernel_items(OPEN_NONE), [])
        self.assertTrue(can_pick_kernel(OPEN_NONE, KERNEL))
        self.assertTrue(can_pick_kernel("（没有）\n", KERNEL))

    def test_does_not_pick_when_one_is_open(self):
        self.assertEqual(order.open_kernel_items(OPEN_ONE), [12])
        self.assertFalse(can_pick_kernel(OPEN_ONE, KERNEL))

    def test_waiting_and_unapproved_count_as_open(self):
        for st in ("已批准，排队中", "还没批准", "上次没做成，等决定方决定"):
            md = f"- #20 x（{st}；标签：kernel-line）\n"
            self.assertEqual(order.open_kernel_items(md), [20], st)


class Docs(unittest.TestCase):
    def test_rules_written(self):
        t = (ROOT / "docs" / "agents" / "picking-work.md").read_text(encoding="utf-8")
        for s in ("kernel-line", "同一时间只提一张 Kernel 单", "open_kernel_items", "不写改哪个文件", "要决定方批准才派"):
            self.assertIn(s, t)
        f = (ROOT / "docs" / "order-format.md").read_text(encoding="utf-8")
        self.assertIn("kernel_names_file", f)
        self.assertIn("`labels`", f)


if __name__ == "__main__":
    unittest.main()
