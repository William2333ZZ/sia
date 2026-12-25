"""#289：按选活演练的发现补的 judge 检查（来源、状态、条号、更多自由文本字段里的 #编号、占位内容、过短的交付/验收），
以及演练 5 张草稿用新 judge 重跑的结果。"""

import copy
import json
import re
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
        self.assertIn("作废", j.explain())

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
        self.assertEqual(sorted(k for k in items if k[0] == 3), [(3, i) for i in range(1, 7)])
        self.assertEqual(sorted(k for k in items if k[0] == "附录"), [("附录", i) for i in range(1, 7)])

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
        # 六条都引得到；B7 的端到端条件在“只能靠真实运行”一节里，第一类单引不了
        for n in range(1, 7):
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
    def test_picking_work_hand_back_section_documents_note_with_drafts(self):
        """“交回去的东西”一节要写明：交了草稿的那一轮 .sia/result.json 的 note 也会给决定方看。"""
        text = (ROOT / "docs" / "agents" / "picking-work.md").read_text(encoding="utf-8")
        section = text[text.index("### 交回去的东西"):]
        self.assertTrue("交了草稿" in section or "交回了草稿" in section)
        for needle in ("请批准", "1500", ".sia/result.json"):
            self.assertIn(needle, section)

    def test_confidence_lists_exactly_the_satisfied_conditions(self):
        """bootstrap-acceptance.md 的“把握”一段列的“满足”，要和各条“现在”一栏对得上。"""
        import re
        text = (ROOT / "docs" / "bootstrap-acceptance.md").read_text(encoding="utf-8")
        actual = {m.group(1) for m in re.finditer(r"^- \*\*(B\d+\.\d+) .*?现在：(?:满足|met)", text, re.MULTILINE)}
        para = re.search(r"\*\*把握\*\*：.*?现在能证实“满足”的只有([^（\n]*)", text).group(1)
        listed = set()
        for part in re.split(r"、", para):
            r = re.match(r"\s*(B\d+)\.(\d+)\s*到\s*B\d+\.(\d+)", part)
            if r:
                listed |= {f"{r.group(1)}.{i}" for i in range(int(r.group(2)), int(r.group(3)) + 1)}
            else:
                listed.add(part.strip())
        self.assertEqual(listed, actual)

    def read(self, *p):
        return (ROOT.joinpath(*p)).read_text(encoding="utf-8")

    def test_order_format_lists_every_new_code(self):
        t = self.read("docs", "order-format.md")
        for c in (order.THIN_DELIVERABLE, order.THIN_ACCEPTANCE, order.PLACEHOLDER_REFERENCE, order.STATUS_BLOCKED,
                  order.PICKING_NOT_DRAFT, order.NO_GOAL_REF, "source", "picking"):
            self.assertIn(c, t)

    def test_picking_rules_cover_decisions(self):
        t = self.read("docs", "agents", "picking-work.md")
        for s in ("选活 Run 自提：goal.md", "只能写 `draft`", "只依据这五份材料和仓库", "材料不全：缺 <哪份>", "标题被截断", "`next_time`",
                  "`needs_kernel`", "某个可检查条件由不满足变为满足", "全部测试通过", "新测试", "judge` 查不了",
                  "以仓库为准", "动到的文件数", "最多提 3 张"):
            self.assertIn(s, t)

    def test_341_rules_written(self):
        t = self.read("docs", "agents", "picking-work.md")
        for s in ("`serves` 必填", "goal_text_mismatch", "no_serves", "serves_void", "empty_out_of_scope",
                  "两层编号各管各的", "`needs_decision`", "`needs_kernel`", "与“需要内核”并列",
                  "不算“不满足”", "`needs_backfill`", "不为它提实现类的单"):
            self.assertIn(s, t)
        # 第 5 条里并列写了两种“不提成单”
        rule5 = [ln for ln in t.splitlines() if ln.startswith("5. ")][0]
        self.assertIn("需要决定方做设计取舍", rule5)
        self.assertIn("需要内核", rule5)
        rule8 = [ln for ln in t.splitlines() if ln.startswith("8. ")][0]
        self.assertIn("serves", rule8)
        self.assertIn("查不了", rule8)

    def test_353_material_bundle_format(self):
        t = self.read("docs", "agents", "picking-work.md")
        self.assertIn("## 材料包与交回格式", t)
        start = t.index("## 材料包与交回格式")
        nxt = t.find("\n## ", start + 1)
        section = t[start:nxt] if nxt != -1 else t[start:]
        body = t[:start]
        files = ("planning/open-items.md", "planning/in-progress.md", "planning/recent-runs.md",
                 "planning/followups.md", "planning/carry-over.md", "orders/*.json", "notes.json",
                 ".sia/result.json")
        keys = ("next_time", "needs_kernel", "needs_decision", "needs_backfill",
                "what", "why", "question", "options")
        for f in files:
            self.assertIn(f, section)
        for k in keys:
            self.assertIn(f'"{k}"', section)
        # 规矩正文里反引号中的路径，都要在这一节里
        # 反过来查：正文里每个反引号片段，要么在“这一节里扫出来的文件名和键”里，
        # 要么在下面明列的其他代码词里，否则报错（写错的名字不在清单里，必然失败）。
        # 新增合理的代码词时，把它加进 other。
        sect_files = set(files)
        sect_keys = set(re.findall(r'"(\w+)"', section))
        other = {
            "#编号", "<哪份>", "a-0174", "B1.3", "B2.3", "B2.8", "No module named 'sia'", "blocked", "content",
            "depends_on", "draft", "empty_out_of_scope", "evidence", "goal_text_mismatch", "judge",
            "line.reason", "no_priority", "no_serves", "out_of_scope", "picking", "python", "python3",
            "python3 -m sia.order 草稿.json", "raw_request", "ready", "references", "serves",
            "serves_void", "sia/", "sia/order.py", "source", "status",
            "kernel-line", "kernel_line.scope", "all", '"labels": ["kernel-line"]', "deliverable", "acceptance",
            "kernel_names_file", "sia.order.open_kernel_items(open-items.md 全文)",
            "planning/goal.md", "planning/owner.md", "docs/goal.md", "GOAL.md", "picking.goal_repo",
            "from-owner", "plan", "title", "why", "/", "\\", "_", "#",
            "Make state cleanup before an agent starts tolerate a folder whose removal the operating system denies with PermissionError",
            "SIA starts its work even when an old folder cannot be deleted",
            "Repair the stored mixed-language behaviour on a project's own Line package (see 实测1 and 实测2)",
            "On your own Lines SIA answers in one language",
            '{"note": "为什么不提"}', '{"note": "材料不全：缺 <哪份>"}',
        }
        self.assertTrue(set(keys) <= sect_keys, sect_keys)
        for frag in set(re.findall(r"`([^`]+)`", body)):
            self.assertTrue(frag in sect_files or frag in sect_keys or frag in other,
                            f"规矩正文里的 `{frag}` 不在材料包一节的文件名/键里，也不是已知代码词："
                            f"写错了就改回去；是新代码词就加进测试的 other 清单")
        # 具体规定落在该落的位置，不是随便哪里出现就算
        self.assertIn("材料不全：缺 <哪份>", body)
        self.assertIn("不算缺", body)
        self.assertIn("（没有）", body)
        self.assertNotIn("（无）", t)
        rule6 = [ln for ln in t.splitlines() if ln.startswith("6. ")][0]
        self.assertIn("当它可能动到任何文件", rule6)
        self.assertIn("所有文件都重叠", rule6)
        rule7 = [ln for ln in t.splitlines() if ln.startswith("7. ")][0]
        self.assertIn(".sia/result.json", rule7)
        self.assertIn('{"note"', rule7)
        rule9 = [ln for ln in t.splitlines() if ln.startswith("9. ")][0]
        self.assertIn("最多提 3 张", rule9)
        ip = [ln for ln in section.splitlines() if ln.startswith("- `planning/in-progress.md`")]
        self.assertEqual(len(ip), 1)
        self.assertIn("第 N 次 Run（a-", ip[0])
        for s in ("动到的文件", "最多 3 张", "每类最多 5 条", "2000 字", "只能是 `draft`",
                  "四个键都可省", "写法不对的条目", "（没有）", "第 6 条", "第 7 条"):
            self.assertIn(s, section)

    def test_410_waiting_on_rule(self):
        t = self.read("docs", "agents", "picking-work.md")
        start = t.index("## 材料包与交回格式")
        body, section = t[:start], t[start:]
        rule6 = [ln for ln in t.splitlines() if ln.startswith("6. ")][0]
        self.assertIn("waiting_on", rule6)
        self.assertIn("a-0174", rule6)
        self.assertIn("只列确有重叠的 Run", rule6)
        self.assertIn("别的、不重叠的单照常提", rule6)
        self.assertIn("一张都提不出时写", rule6)
        self.assertIn('"waiting_on": ["a-0174"]', section)
        self.assertIn("第 N 次 Run（a-0174）", section)
        self.assertIn("不算空轮", section)
        self.assertIn("照旧算空轮", section)
        self.assertIn("waiting_on", body)

    def test_422_waiting_on_for_condition_in_progress(self):
        t = self.read("docs", "agents", "picking-work.md")
        start = t.index("## 材料包与交回格式")
        section = t[start:]
        rule6 = [ln for ln in t.splitlines() if ln.startswith("6. ")][0]
        # 两种等都写到 waiting_on：文件被占、条件已有 Run 在做
        self.assertIn("确有重叠", rule6)
        self.assertIn("能推动的条件已经有进行中的 Run 在做", rule6)
        self.assertIn("在等哪个条件、哪张单", rule6)
        self.assertIn("能推动的条件已经有进行中的 Run 在做", section)
        self.assertEqual(section.count('"waiting_on": ["a-'), 2)
        # 没有 Run 在做的不写
        self.assertIn("还没有 Run 在做", rule6)
        self.assertIn("不写 `waiting_on`", rule6)
        self.assertIn("算空轮", rule6)
        self.assertIn("没有 Run 在做（等批准、排队中）的不写 `waiting_on`", section)

    def test_341_order_format_lists_new_codes(self):
        t = self.read("docs", "order-format.md")
        for c in (order.NO_SERVES, order.SERVES_VOID, order.EMPTY_OUT_OF_SCOPE, order.GOAL_TEXT_MISMATCH, "`serves`"):
            self.assertIn(c, t)

    def test_442_rule_9_first_class_before_second_class(self):
        t = self.read("docs", "agents", "picking-work.md")
        rule9 = [ln for ln in t.splitlines() if ln.startswith("9. ")][0]
        self.assertIn("第一类排在所有第二类前面", rule9)
        self.assertIn("条号排序只在同一类里用", rule9)
        self.assertLess(rule9.index("第一类排在所有第二类前面"), rule9.index("条号"))

    def test_491_priority_order_same_sentence_in_8_6_and_9(self):
        t = self.read("docs", "agents", "picking-work.md")
        s = ("第二类单的排序：先按所取工作项的优先级（p0 → p1 → p2，一张草稿取了几张单的按其中最高的算），"
             "同一档里再按现有的严重程度（“结果会错、检查能被骗过”的在前，再提其它）和后面几层"
             "（先提能让后面的单可验证的，再提小而独立的，仍分不出就先提改动范围小的）。")
        self.assertEqual(t.count(s), 2)
        for k in ("不许越过更高一档", "逐张写明每张更高档的单为什么这一轮提不了", "不为了占满空位而提单", "（p1）#452 …"):
            self.assertIn(k, t)

    def test_466_rule_8_6_and_rule_9_agree_on_second_class_order(self):
        t = self.read("docs", "agents", "picking-work.md")
        rule9 = [ln for ln in t.splitlines() if ln.startswith("9. ")][0]
        item6 = [ln for ln in t.splitlines() if ln.strip().startswith("6. 第一类还有能提的时")][0]
        self.assertIn("第 8 条第 6 点的严重程度", rule9)
        self.assertLess(rule9.index("严重程度"), rule9.index("能让后面的单可验证的"))
        for s in ("结果会错、检查能被骗过", "能让后面的单可验证的", "小而独立的", "改动范围小"):
            self.assertIn(s, item6)
        self.assertLess(item6.index("结果会错"), item6.index("能让后面的单可验证的"))

    def test_rule_6_splits_same_file_and_dependency(self):
        t = self.read("docs", "agents", "picking-work.md")
        for s in ("互不依赖的，按第 9 条的排序只提排在前面的一张", "只提被依赖的那张"):
            self.assertIn(s, t)
        self.assertNotIn("或一张依赖同一批里另一张草稿的，只提被依赖", t)

    def test_rule_8_point_7_excludes_already_drafted(self):
        t = self.read("docs", "agents", "picking-work.md")
        para = next(l for l in t.splitlines() if l.lstrip().startswith("7. **不许越过更高一档"))
        for s in ("已由选活草稿建成工作项", "写明是哪张"):
            self.assertIn(s, para)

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
                         {"B1.6", "B2.4", "B2.8", "B3.7", "B4.7", "B5.5", "B6.4", "B7.4", "B8.4", "B9.4"})

    def test_second_class_ok(self):
        j = judge(self.draft())
        self.assertTrue(j.ok, j.explain())

    def test_without_reference_blocked(self):
        for refs in ([], [{"ref": "docs/x.md", "content": "文档里的一段说明文字，够长了。"}]):
            self.assertIn(order.NO_PICKED_REFERENCE, judge(self.draft(references=refs)).codes())

    def test_priority_lead_required(self):
        body = "#300 某检查能被空输入绕过：正文要点抄在这里。"
        for lead in ("（p0）", "（p1）", "（p2）"):
            j = judge(self.draft(references=[{"ref": "#300", "content": lead + body}]))
            self.assertTrue(j.ok, j.explain())
        for content in (body, "(p1)" + body, "（p3）" + body, "取自 #300（p1）正文要点抄在这里"):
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
        t = (ROOT / "docs" / "agents" / "picking-work.md").read_text(encoding="utf-8")
        for k in ("第二类可提的单", "攒着的真实改进", "planning/followups.md", "B2.8", "两类为什么没有"):
            self.assertIn(k, t)
        f = (ROOT / "docs" / "order-format.md").read_text(encoding="utf-8")
        for k in (order.REAL_ONLY_NOT_B28, order.NO_PICKED_REFERENCE, order.NO_PRIORITY):
            self.assertIn(k, f)
        g = (ROOT / "docs" / "goal.md").read_text(encoding="utf-8")
        self.assertIn("“自我迭代就应该一直运行对吧”（2026-12-10）", g)


if __name__ == "__main__":
    unittest.main()
