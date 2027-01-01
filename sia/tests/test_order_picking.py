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
    "raw_request": "选活 Run 自提：goal.md 第三节第 2 条 “An Agent approves Orders; the owner is asked only for exceptions. "
                   "由一个 Agent 批准 Order，只有例外才问主人。”",
    "serves": "B2.3",
    "status": "draft",
    "depends_on": [],
    "references": [],
    "title": "SIA asks a person only for decisions that are theirs to make",
    "why": "Every Order waits for a person to approve it, even when nothing about it is an exception. The owner is asked for "
           "decisions that are not theirs to make.",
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
        self.assertIn("fixed form", r[0].text)
        self.assertIn("docs/order-format.md", r[0].text)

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
        # #341 之后：演练时没有 serves、没有照抄 goal.md 原文的核对，新 judge 一律拦下
        "01-goal-appendix-stale.json": [order.GOAL_TEXT_MISMATCH, order.NO_SERVES, order.NO_TITLE, order.NO_WHY],
        # #737 之后：这张照抄的是旧的第三节第 1 条，第三节改成主人的六条后原文对不上了
        "02-cross-run-pause.json": [order.GOAL_TEXT_MISMATCH, order.NO_SERVES, order.NO_TITLE, order.NO_WHY],
        "03-batch-picking-check.json": [order.GOAL_TEXT_MISMATCH, order.NO_SERVES, order.NO_TITLE, order.NO_WHY],
        "04-quota-wait.json": [order.STATUS_BLOCKED, order.GOAL_TEXT_MISMATCH, order.NO_SERVES,
                               order.NO_TITLE, order.NO_WHY, order.DEPENDENCY_NOT_LANDED],
        "05-kernel-picking-trigger.json": [order.GOAL_TEXT_MISMATCH, order.NO_SERVES, order.NO_TITLE, order.NO_WHY,
                                           order.NO_LINE],
    }

    def test_rerun(self):
        names = sorted(p.name for p in REHEARSAL.glob("*.json"))
        self.assertEqual(names, sorted(self.EXPECTED))
        known = order.known_lines()
        for name, codes in self.EXPECTED.items():
            o = json.loads((REHEARSAL / name).read_text(encoding="utf-8"))
            o["source"] = "picking"
            self.assertEqual(order.judge(o, known).codes(), codes, name)


COND = {"B2.2": True, "B2.3": False}


def judge_c(o, goal=None):
    return order.judge(o, LINES, goal=goal, conditions=COND)


class Serves(unittest.TestCase):
    """#341 一：选活来源必填 serves，编号要存在且未作废。"""

    def test_missing_serves(self):
        o = with_(PICKING)
        del o["serves"]
        self.assertEqual(judge_c(o).codes(), [order.NO_SERVES])
        self.assertEqual(judge_c(with_(PICKING, serves="  ")).codes()[:1], [order.BAD_FORMAT])

    def test_nonexistent_serves(self):
        j = judge_c(with_(PICKING, serves="B9.9"))
        self.assertEqual(j.codes(), [order.NO_SERVES])
        self.assertIn("B9.9", j.explain())

    def test_void_serves(self):
        j = judge_c(with_(PICKING, serves="B2.2"))
        self.assertEqual(j.codes(), [order.SERVES_VOID])
        self.assertIn("void", j.explain())

    def test_malformed_serves_is_bad_format(self):
        self.assertIn(order.BAD_FORMAT, judge_c(with_(PICKING, serves="三.2")).codes())
        self.assertIn(order.BAD_FORMAT, judge_c(with_(PICKING, serves=3)).codes())

    def test_requester_source_does_not_need_serves(self):
        self.assertTrue(judge(GOOD).ok)

    def test_real_acceptance_file(self):
        self.assertTrue(judge(PICKING).ok, judge(PICKING).explain())
        self.assertEqual(order.judge(with_(PICKING, serves="B2.2"), LINES).codes(), [order.SERVES_VOID])
        self.assertEqual(order.judge(with_(PICKING, serves="B2.99"), LINES).codes(), [order.NO_SERVES])


class OutOfScope(unittest.TestCase):
    """#341 四：选活来源的 out_of_scope 不许为空。"""

    def test_empty_blocked_for_picking(self):
        for v in ([], [""], ["  "]):
            self.assertEqual(judge(with_(PICKING, out_of_scope=v)).codes(), [order.EMPTY_OUT_OF_SCOPE], v)

    def test_requester_may_leave_empty(self):
        self.assertTrue(judge(with_(GOOD, out_of_scope=[])).ok)


class GoalText(unittest.TestCase):
    """#341 六：条号后面必须包含 goal.md 那一条的原文（去空白后比较）。"""

    GOAL = ("## 三、当前阶段\n\n共四条：\n\n1. 第一条原文：甲。\n2. 第二条 原文：乙，丙。\n\n"
            "## 附录：差什么\n\n### 1. 附录标题甲\n\n- 已有\n\n### 2. 附录标题乙\n")

    def rr(self, s):
        return judge_c(with_(PICKING, raw_request=s), goal=self.GOAL)

    def test_exact_copy_ok_and_whitespace_ignored(self):
        self.assertTrue(self.rr("选活 Run 自提：goal.md 第三节第 2 条 第二条原文：乙，丙。").ok)
        self.assertTrue(self.rr("选活 Run 自提：goal.md 第三节第 2 条 “第二条\n 原文： 乙，丙。”").ok)

    def test_wrong_or_partial_text_blocked(self):
        for s in ("选活 Run 自提：goal.md 第三节第 2 条 第二条原文：乙",
                  "选活 Run 自提：goal.md 第三节第 2 条 第一条原文：甲。",
                  "选活 Run 自提：goal.md 第三节第 2 条"):
            self.assertEqual(self.rr(s).codes(), [order.GOAL_TEXT_MISMATCH], s)

    def test_multiline_item_needs_every_line(self):
        goal = "## 三、阶段\n\n1. 第一行原文，\n   第二行原文。\n2. 单行条。\n\n## 附录：差\n"
        ok = "选活 Run 自提：goal.md 第三节第 1 条 第一行原文，第二行原文。"
        self.assertTrue(judge_c(with_(PICKING, raw_request=ok), goal=goal).ok)
        only_first = "选活 Run 自提：goal.md 第三节第 1 条 第一行原文，"
        self.assertEqual(judge_c(with_(PICKING, raw_request=only_first), goal=goal).codes(), [order.GOAL_TEXT_MISMATCH])
        self.assertEqual(order.goal_items(goal)[(3, 2)], "单行条。")

    def test_missing_item_blocked(self):
        self.assertEqual(self.rr("选活 Run 自提：goal.md 第三节第 9 条 乙").codes(), [order.GOAL_TEXT_MISMATCH])
        self.assertEqual(self.rr("选活 Run 自提：goal.md 第五节第 1 条 乙").codes(), [order.GOAL_TEXT_MISMATCH])

    def test_english_headings_and_references_match_the_chinese_ones(self):
        cn = ("## 三、当前阶段\n\n1. First item: A.\n2. Second item: B, C.\n\n"
              "## 附录：差什么\n\n### 1. Appendix title A\n\n### 2. Appendix title B\n")
        en = ("## 3. This stage\n\n1. First item: A.\n2. Second item: B, C.\n\n"
              "## Appendix: what is missing\n\n### 1. Appendix title A\n\n### 2. Appendix title B\n")
        self.assertEqual(order.goal_items(en), order.goal_items(cn))
        pairs = [
            ("选活 Run 自提：goal.md 第三节第 2 条 Second item: B, C.",
             "Picked by SIA: goal.md section 3 item 2 Second item: B, C.", True),
            ("选活 Run 自提：goal.md 第三节第 2 条 First item: A.",
             "Picked by SIA: goal.md section 3 item 2 First item: A.", False),
            ("选活 Run 自提：goal.md 第三节第 1、2 条 First item: A. Second item: B, C.",
             "Picked by SIA: goal.md section 3 items 1, 2 First item: A. Second item: B, C.", True),
            ("选活 Run 自提：goal.md 附录第 2 条 Appendix title B",
             "Picked by SIA: goal.md appendix item 2 Appendix title B", True),
        ]
        for cn_rr, en_rr, ok in pairs:
            cn_j = judge_c(with_(PICKING, raw_request=cn_rr), goal=cn)
            en_j = judge_c(with_(PICKING, raw_request=en_rr), goal=en)
            self.assertEqual(en_j.ok, ok, en_rr)
            self.assertEqual(en_j.codes(), cn_j.codes(), en_rr)
        for rr in ("Picked by SIA: goal.md 3.2 x", "Picked by SIA: goal.md section 3 x",
                   "Picked by SIA: goal.md appendix x"):
            self.assertEqual(judge_c(with_(PICKING, raw_request=rr), goal=en).codes(), [order.NO_GOAL_REF], rr)
        item2 = order.goal_items()[(3, 2)]
        item1 = order.goal_items()[(3, 1)]
        self.assertTrue(judge(with_(PICKING, raw_request="Picked by SIA: goal.md section 3 item 2 " + item2)).ok)
        self.assertEqual(judge(with_(PICKING, raw_request="Picked by SIA: goal.md section 3 item 2 " + item1)).codes(),
                         [order.GOAL_TEXT_MISMATCH])
        cn_acc = "## 只能靠真实运行满足的条件\n\nB1.6 and B2.8.\n\n## Other\n\nB2.9\n"
        en_acc = "## Conditions that only a real run can meet\n\nB1.6 and B2.8.\n\n## Other\n\nB2.9\n"
        self.assertEqual(order.real_run_only_conditions(en_acc), order.real_run_only_conditions(cn_acc))
        self.assertEqual(order.real_run_only_conditions(en_acc), {"B1.6", "B2.8"})
        # Legacy CRLF text, a BOM, leading spaces and legacy headings with trailing text keep every condition.
        self.assertEqual(order.real_run_only_conditions(cn_acc.replace("\n", "\r\n")), {"B1.6", "B2.8"})
        self.assertEqual(order.real_run_only_conditions("\ufeff" + cn_acc), {"B1.6", "B2.8"})
        for pad in (" ", "  ", "   "):
            self.assertEqual(order.real_run_only_conditions(cn_acc.replace("## 只能", pad + "## 只能")),
                             {"B1.6", "B2.8"}, pad)
            self.assertEqual(order.real_run_only_conditions(en_acc.replace("## Conditions", pad + "## Conditions")),
                             {"B1.6", "B2.8"}, pad)
        trailing = "## 只能靠真实运行满足的条件（旧）\n\nB1.6\n\n## Other\n\nB2.9\n"
        self.assertEqual(order.real_run_only_conditions(trailing), {"B1.6"})

    def test_multiple_numbers_each_checked(self):
        self.assertTrue(self.rr("选活 Run 自提：goal.md 第三节第 1、2 条 第一条原文：甲。 第二条原文：乙，丙。").ok)
        self.assertEqual(self.rr("选活 Run 自提：goal.md 第三节第 1、2 条 第一条原文：甲。").codes(),
                         [order.GOAL_TEXT_MISMATCH])

    def test_appendix_item_is_its_heading(self):
        self.assertTrue(self.rr("选活 Run 自提：goal.md 附录第 2 条 附录标题乙").ok)
        self.assertEqual(self.rr("选活 Run 自提：goal.md 附录第 2 条 附录标题甲").codes(), [order.GOAL_TEXT_MISMATCH])

    def test_real_goal_items(self):
        items = order.goal_items()
        self.assertTrue(items[(3, 2)].startswith("An Agent approves Orders; the owner is asked only for exceptions."))
        self.assertEqual(sorted(k for k in items if k[0] == 3), [(3, i) for i in range(1, 8)])
        self.assertEqual(sorted(k for k in items if k[0] == "附录"), [("附录", i) for i in range(1, 8)])

    def test_picking_can_cite_new_item_4_and_serve_b7(self):
        """#737 新测试七：选活能引第三节第 4 条、serves 写 B7 组里的编号，用仓库里的真实文档判可派。"""
        item4 = order.goal_items()[(3, 4)]
        self.assertTrue(item4.startswith("SIA's agents work with pstack skills."))
        conds, real = order.acceptance_conditions(), order.real_run_only_conditions()
        usable = [c for c, void in conds.items() if c.startswith("B7.") and not void and c not in real]
        self.assertTrue(usable)
        for serves in usable:
            draft = with_(PICKING, raw_request="选活 Run 自提：goal.md 第三节第 4 条 " + item4, serves=serves)
            j = judge(draft)
            self.assertTrue(j.ok, j.explain())
            half = with_(draft, raw_request="选活 Run 自提：goal.md 第三节第 4 条 " + item4[:len(item4) // 2])
            self.assertEqual(judge(half).codes(), [order.GOAL_TEXT_MISMATCH])
        # 七条都引得到；B7 的端到端条件在“只能靠真实运行”一节里，第一类单引不了
        for n in range(1, 8):
            rr = f"选活 Run 自提：goal.md 第三节第 {n} 条 " + order.goal_items()[(3, n)]
            self.assertTrue(judge(with_(PICKING, raw_request=rr)).ok, n)
        e2e = [c for c in conds if c.startswith("B7.") and c in real]
        self.assertEqual(len(e2e), 1)
        self.assertIn(order.REAL_ONLY_NOT_B28, judge(with_(PICKING, serves=e2e[0])).codes())

    def test_requester_source_not_checked(self):
        self.assertTrue(judge(with_(PICKING, source="requester", raw_request="x", serves="B9.9")).ok)


class Rehearsal2(unittest.TestCase):
    """#341：演练第二轮那张草稿用新 judge 重跑——它服务的 B2.2 已作废，被拦下。"""

    def test_triage_entry_draft_is_blocked(self):
        p = REHEARSAL.parent / "picking-rehearsal-2" / "01-triage-entry.json"
        o = json.loads(p.read_text(encoding="utf-8"))
        self.assertIn("B2.2", o["deliverable"])
        # 原稿没有 serves 字段：缺 serves（和结尾句号没照抄）被拦
        self.assertIn(order.NO_SERVES, order.judge(o, order.known_lines()).codes())
        # 补上它想服务的 B2.2，因 B2.2 已作废被拦
        self.assertIn(order.SERVES_VOID, order.judge(with_(o, serves="B2.2"), order.known_lines()).codes())


class Docs(unittest.TestCase):
    def read(self, *p):
        return (ROOT.joinpath(*p)).read_text(encoding="utf-8")

    def test_order_format_lists_every_new_code(self):
        t = self.read("docs", "order-format.md")
        for c in (order.THIN_DELIVERABLE, order.THIN_ACCEPTANCE, order.PLACEHOLDER_REFERENCE, order.STATUS_BLOCKED,
                  order.PICKING_NOT_DRAFT, order.NO_GOAL_REF, "source", "picking"):
            self.assertIn(c, t)

    def test_341_order_format_lists_new_codes(self):
        t = self.read("docs", "order-format.md")
        for c in (order.NO_SERVES, order.SERVES_VOID, order.EMPTY_OUT_OF_SCOPE, order.GOAL_TEXT_MISMATCH, "`serves`"):
            self.assertIn(c, t)

    def test_rehearsal_2_record_corrections(self):
        t = self.read("docs", "research", "picking-rehearsal-2.md")
        closed = next(l for l in t.splitlines() if l.startswith("- **已关闭的相关项**"))
        self.assertNotIn("#328", closed)
        sent = next(l for l in t.splitlines() if "标题还有被截断的" in l)
        self.assertIn("#142 的标题结尾", sent)
        self.assertNotIn("#144 的标题结尾", sent)

    def test_goal_appendix_no_longer_says_policy_missing(self):
        t = self.read("docs", "goal.md")
        self.assertNotIn("decision-policy.md` 不存在", t)
        self.assertTrue((ROOT / "docs" / "agents" / "decision-policy.md").exists())


class SecondClass(unittest.TestCase):
    """#441：攒着的真实改进（第二类单）：serves 指向“只能靠真实运行满足”的条件时的核对。"""
    REF = [{"ref": "#300", "content": "（p1）#300 某检查能被空输入绕过：正文要点抄在这里。"}]

    def draft(self, **kw):
        o = with_(PICKING, serves="B2.8", references=copy.deepcopy(self.REF))
        o.update(kw)
        return o

    def test_real_only_read_from_checklist(self):
        self.assertEqual(order.real_run_only_conditions(),
                         {"B1.6", "B2.4", "B2.8", "B3.7", "B4.7", "B5.5", "B6.4", "B7.4", "B8.4", "B9.4", "B10.1", "B10.5", "B10.6"})

    def test_second_class_ok(self):
        j = judge(self.draft())
        self.assertTrue(j.ok, j.explain())

    def test_without_reference_blocked(self):
        for refs in ([], [{"ref": "docs/x.md", "content": "文档里的一段说明文字，够长了。"}]):
            self.assertIn(order.NO_PICKED_REFERENCE, judge(self.draft(references=refs)).codes())

    def test_priority_lead_required(self):
        body = "#300 某检查能被空输入绕过：正文要点抄在这里。"
        for lead in ("(p0)", "(p1)", "(p2)", "（p0）", "（p1）", "（p2）"):
            j = judge(self.draft(references=[{"ref": "#300", "content": lead + body}]))
            self.assertTrue(j.ok, j.explain())
        for content in (body, "(p3)" + body, "（p3）" + body,
                        "取自 #300(p1)正文要点抄在这里", "取自 #300（p1）正文要点抄在这里"):
            c = judge(self.draft(references=[{"ref": "#300", "content": content}])).codes()
            self.assertEqual(c, [order.NO_PRIORITY], content)

    def test_priority_on_any_numbered_reference(self):
        refs = [{"ref": "#300", "content": "#300 某检查能被空输入绕过：正文要点抄在这里。"},
                {"ref": "#301", "content": "（p0）#301 同一文件上的另一件：正文要点抄在这里。"}]
        self.assertTrue(judge(self.draft(references=refs)).ok)

    def test_priority_not_asked_of_first_class_or_requester(self):
        refs = [{"ref": "#300", "content": "#300 没有优先级开头的引用，正文要点抄在这里。"}]
        self.assertNotIn(order.NO_PRIORITY, judge(with_(PICKING, serves="B2.9", references=refs)).codes())
        self.assertNotIn(order.NO_PRIORITY, judge(with_(GOOD, serves="B1.6", references=refs)).codes())

    def test_other_real_only_blocked(self):
        for s in ("B1.6", "B2.4"):
            c = judge(self.draft(serves=s)).codes()
            self.assertIn(order.REAL_ONLY_NOT_B28, c)
            self.assertNotIn(order.NO_PICKED_REFERENCE, c)

    def test_b37_b47_blocked_b28_ok(self):
        for s in ("B3.7", "B4.7", "B5.5", "B6.4", "B7.4", "B8.4", "B9.4"):
            self.assertIn(order.REAL_ONLY_NOT_B28, judge(self.draft(serves=s)).codes())
        self.assertNotIn(order.REAL_ONLY_NOT_B28, judge(self.draft(serves="B2.8")).codes())
        for s in ("B3.4", "B1.7", "B2.9", "B2.10"):
            self.assertNotIn(s, order.real_run_only_conditions())

    def test_first_class_unchanged(self):
        j = judge(PICKING)
        self.assertTrue(j.ok, j.explain())
        self.assertTrue(judge(with_(PICKING, serves="B2.9")).ok)

    def test_requester_source_not_checked(self):
        self.assertNotIn(order.REAL_ONLY_NOT_B28, judge(with_(GOOD, serves="B1.6")).codes())

    def test_docs_describe_second_class(self):
        f = (ROOT / "docs" / "order-format.md").read_text(encoding="utf-8")
        for k in (order.REAL_ONLY_NOT_B28, order.NO_PICKED_REFERENCE, order.NO_PRIORITY):
            self.assertIn(k, f)
        g = (ROOT / "docs" / "goal.md").read_text(encoding="utf-8")
        self.assertIn("“自我迭代就应该一直运行对吧”（2026-12-10）", g)


if __name__ == "__main__":
    unittest.main()
