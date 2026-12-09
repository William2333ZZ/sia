"""#289：按选活演练的发现补的 judge 检查（来源、状态、条号、更多自由文本字段里的 #编号、占位内容、过短的交付/验收），
以及演练 5 张草稿用新 judge 重跑的结果。"""

import copy
import json
import unittest
from pathlib import Path

from sia import order
from sia.tests.test_order import GOOD, LINES

ROOT = Path(__file__).resolve().parents[2]
REHEARSAL = ROOT / "docs" / "research" / "picking-rehearsal"

PICKING = copy.deepcopy(GOOD)
PICKING.update({
    "source": "picking",
    "raw_request": "选活 Run 自提：goal.md 第三节第 2 条 “SIA 自己分诊后续单”",
    "status": "draft",
    "depends_on": [],
    "references": [],
})


def judge(o):
    return order.judge(o, LINES)


def with_(base, **kw):
    o = copy.deepcopy(base)
    o.update(kw)
    return o


class Source(unittest.TestCase):
    def test_picking_draft_ok(self):
        j = judge(PICKING)
        self.assertTrue(j.ok, j.explain())

    def test_source_is_optional_and_validated(self):
        self.assertTrue(judge(GOOD).ok)
        self.assertIn(order.BAD_FORMAT, judge(with_(GOOD, source="robot")).codes())

    def test_goal_ref_accepted_forms(self):
        for rr in ("选活 Run 自提：goal.md 第三节第 2 条 x", "选活 Run 自提：goal.md 附录第2条 x"):
            self.assertNotIn(order.NO_GOAL_REF, judge(with_(PICKING, raw_request=rr)).codes(), rr)

    def test_goal_ref_message_names_format(self):
        r = [x for x in judge(with_(PICKING, raw_request="x")).reasons if x.code == order.NO_GOAL_REF]
        self.assertIn("第三节第 2 条", r[0].text)

    def test_picking_raw_request_needs_goal_item(self):
        for rr in ("x", "选活 Run 自提", "选活 Run 自提：goal.md", "SIA 自己选下一件事",
                   "选活 Run 自提：goal.md 三.2 x", "选活 Run 自提：goal.md §3 第 2 项",
                   "选活 Run 自提：goal.md 附录", "选活 Run 自提：goal.md 某处 原文：见第 1 条"):
            self.assertIn(order.NO_GOAL_REF, judge(with_(PICKING, raw_request=rr)).codes(), rr)
        # 同样的话，来源是 requester 时不查
        self.assertTrue(judge(with_(PICKING, source="requester", raw_request="x")).ok)

    def test_picking_ready_is_blocked(self):
        self.assertIn(order.PICKING_NOT_DRAFT, judge(with_(PICKING, status="ready")).codes())
        self.assertNotIn(order.PICKING_NOT_DRAFT, judge(with_(GOOD, status="ready")).codes())

    def test_blocked_status_not_dispatchable(self):
        for o in (GOOD, PICKING):
            j = judge(with_(o, status="blocked"))
            self.assertIn(order.STATUS_BLOCKED, j.codes())
            self.assertFalse(j.ok)


class FreeText(unittest.TestCase):
    def test_ref_in_line_reason_and_evidence(self):
        o = with_(GOOD, line={"name": "default", "reason": "同 #77 的做法"})
        self.assertIn(order.UNCOPIED_REFERENCE, judge(o).codes())
        o = with_(GOOD, depends_on=[{"ref": "#10", "landed": True, "evidence": "见 #78 的换上记录"}])
        self.assertIn(order.UNCOPIED_REFERENCE, judge(o).codes())
        o["references"] = GOOD["references"] + [{"ref": "78", "content": "#78 换上了依赖项的改动。"}]
        self.assertTrue(judge(o).ok, judge(o).explain())

    def test_placeholder_reference_content(self):
        for c in ("略", "见原文", "同上", "123456789"):
            o = with_(GOOD, references=[{"ref": "#10", "content": c}])
            self.assertIn(order.PLACEHOLDER_REFERENCE, judge(o).codes(), c)
        o = with_(GOOD, references=[{"ref": "#10", "content": "一二三四五六七八九十"}])
        self.assertNotIn(order.PLACEHOLDER_REFERENCE, judge(o).codes())

    def test_thin_deliverable_and_acceptance(self):
        self.assertIn(order.THIN_DELIVERABLE, judge(with_(GOOD, deliverable="x")).codes())
        self.assertIn(order.THIN_DELIVERABLE, judge(with_(GOOD, deliverable="做好它就行了吧")).codes())
        self.assertNotIn(order.NO_DELIVERABLE, judge(with_(GOOD, deliverable="x")).codes())
        self.assertIn(order.THIN_ACCEPTANCE, judge(with_(GOOD, acceptance=["好"])).codes())
        self.assertIn(order.THIN_ACCEPTANCE,
                      judge(with_(GOOD, acceptance=["终端里能看到彩色输出", "做得好"])).codes())
        self.assertTrue(judge(with_(GOOD, deliverable="一二三四五六七八九十", acceptance=["一二三四五六"])).ok)

    def test_empty_still_reported_as_missing(self):
        self.assertEqual(judge(with_(GOOD, deliverable="")).codes(), [order.NO_DELIVERABLE])
        self.assertEqual(judge(with_(GOOD, acceptance=[])).codes(), [order.NO_ACCEPTANCE])


class Rehearsal(unittest.TestCase):
    """演练的 5 张草稿都是选活自提的；演练时还没有 source 字段，这里补上 picking 再用新 judge 判。"""

    EXPECTED = {
        "01-goal-appendix-stale.json": [],
        "02-cross-run-pause.json": [],
        "03-batch-picking-check.json": [],
        "04-quota-wait.json": [order.STATUS_BLOCKED, order.DEPENDENCY_NOT_LANDED],
        "05-kernel-picking-trigger.json": [order.NO_LINE],
    }

    def test_rerun(self):
        names = sorted(p.name for p in REHEARSAL.glob("*.json"))
        self.assertEqual(names, sorted(self.EXPECTED))
        known = order.known_lines()
        for name, codes in self.EXPECTED.items():
            o = json.loads((REHEARSAL / name).read_text(encoding="utf-8"))
            o["source"] = "picking"
            self.assertEqual(order.judge(o, known).codes(), codes, name)


class Docs(unittest.TestCase):
    def read(self, *p):
        return (ROOT.joinpath(*p)).read_text(encoding="utf-8")

    def test_order_format_lists_every_new_code(self):
        t = self.read("docs", "order-format.md")
        for c in (order.THIN_DELIVERABLE, order.THIN_ACCEPTANCE, order.PLACEHOLDER_REFERENCE, order.STATUS_BLOCKED,
                  order.PICKING_NOT_DRAFT, order.NO_GOAL_REF, "source", "picking"):
            self.assertIn(c, t)

    def test_picking_rules_cover_decisions(self):
        t = self.read("docs", "agents", "picking-work.md")
        for s in ("选活 Run 自提：goal.md", "只能写 `draft`", "只依据这份材料和仓库", "材料缺失", "下一次再提：",
                  "需要内核：", "某个可检查条件由不满足变为满足", "全部测试通过", "新测试", "judge` 查不了",
                  "以仓库为准", "动到的文件数", "最多提 3 张"):
            self.assertIn(s, t)

    def test_rule_6_splits_same_file_and_dependency(self):
        t = self.read("docs", "agents", "picking-work.md")
        for s in ("互不依赖的，按第 9 条的排序只提排在前面的一张", "只提被依赖的那张"):
            self.assertIn(s, t)
        self.assertNotIn("或一张依赖同一批里另一张草稿的，只提被依赖", t)

    def test_goal_appendix_no_longer_says_policy_missing(self):
        t = self.read("docs", "goal.md")
        self.assertNotIn("decision-policy.md` 不存在", t)
        self.assertTrue((ROOT / "docs" / "agents" / "decision-policy.md").exists())


if __name__ == "__main__":
    unittest.main()
