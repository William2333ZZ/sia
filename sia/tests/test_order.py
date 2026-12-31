"""Order 字段与可派判据（#191）：每种“不能派”各有测试；真实案例来自 docs/research/order-intake.md 第 2、4 节。"""

import copy
import json
import re
import tempfile
import unittest
from pathlib import Path

from sia import order, station
from sia.tests.test_commands import run_entry

CASES = Path(__file__).parent / "order_cases"
LINES = {"default"}
SIA = Path(__file__).resolve().parents[1]

GOOD = {
    "raw_request": "把 sia lines 的输出加上颜色",
    "qa": [{"question": "只在终端里加，还是也要用在网页上？", "answer": "只在终端", "status": "answered"}],
    "deliverable": "sia lines 的终端输出带颜色。",
    "out_of_scope": ["网页界面"],
    "acceptance": ["终端里运行 sia lines 能看到彩色输出"],
    "line": {"name": "default", "reason": "小改动，走默认 Line"},
    "depends_on": [{"ref": "#10", "landed": True, "evidence": "已换上"}],
    "references": [{"ref": "#10", "content": "#10 加了 sia lines 命令。"}],
    "status": "ready",
}


def judge(o):
    return order.judge(o, LINES)


def case(name):
    return order.load(str(CASES / name))


class Format(unittest.TestCase):
    def test_good_order_is_dispatchable(self):
        j = judge(GOOD)
        self.assertTrue(j.ok, j.explain())
        self.assertEqual(j.explain(), "It can be dispatched.")

    def test_missing_fields_are_reported_from_file(self):
        bad = {k: v for k, v in GOOD.items() if k not in ("acceptance", "line")}
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "o.json"
            p.write_text(json.dumps(bad, ensure_ascii=False), encoding="utf-8")
            with self.assertRaises(order.OrderError) as cm:
                order.load(str(p))
        self.assertIn("acceptance is missing", str(cm.exception))
        self.assertIn("line is missing", str(cm.exception))
        self.assertIn(order.BAD_FORMAT, judge(bad).codes())

    def test_unreadable_and_wrong_types(self):
        with self.assertRaises(order.OrderError):
            order.load("/不存在/o.json")
        self.assertTrue(order.check_format([]))
        for k, v in (("status", "done"), ("acceptance", "x"), ("raw_request", ""), ("line", "default"),
                     ("qa", [{"question": "q", "status": "answered", "answer": ""}]),
                     ("depends_on", [{"ref": "#1", "landed": "yes"}])):
            self.assertTrue(order.check_format({**GOOD, k: v}), k)
        self.assertEqual(order.check_format({**GOOD, "extra": 1}), ["extra is not a field of an Order"])
        self.assertEqual(order.check_format(GOOD), [])


class FormatTexts(unittest.TestCase):
    """Order #1318: the words about the form are in English; each row of the table holds over wrong drafts."""

    def test_dispatchable_and_header_texts(self):
        j = judge(GOOD)
        self.assertEqual(j.explain(), "It can be dispatched.")
        bad = judge({**GOOD, "acceptance": [], "line": None})
        self.assertEqual(bad.explain(), "It cannot be dispatched yet: Acceptance conditions are missing: how to tell the work is done is not written; No suitable Line: no Line chosen (a capability gap must be shown as it is)")
        self.assertEqual(order.NOT_DISPATCHABLE_HEADER, "It cannot be dispatched yet:")

    def test_wrong_draft_texts(self):
        cases = [
            ([], "An Order is one JSON object"),
            ({k: v for k, v in GOOD.items() if k != "status"}, "status is missing"),
            ({**GOOD, "extra": 1}, "extra is not a field of an Order"),
            ({**GOOD, "raw_request": ""}, "raw_request must be text that is not empty: the requester's own words"),
            ({**GOOD, "deliverable": 5}, "deliverable must be text"),
            ({**GOOD, "title": 5}, "title must be text"),
            ({**GOOD, "why": 5}, "why must be text"),
            ({**GOOD, "out_of_scope": "x"}, "out_of_scope must be a list of texts"),
            ({**GOOD, "acceptance": "x"}, "acceptance must be a list of texts"),
            ({**GOOD, "status": "done"}, "status must be one of draft, ready, blocked"),
            ({**GOOD, "source": "robot"}, "source must be one of requester, picking"),
            ({**GOOD, "serves": "三.2"}, "serves must be the number of a condition in docs/bootstrap-acceptance.md, such as B2.3"),
            ({**GOOD, "labels": ["other"]}, "labels must be a list, and may hold only kernel-line"),
            ({**GOOD, "qa": "x"}, "qa must be a list"),
            ({**GOOD, "qa": [{"question": "q", "status": "bogus", "answer": ""}]},
             "qa entry 1 needs a question, one of the statuses answered, inferred, pending, and an answer that is text"),
            ({**GOOD, "qa": [{"question": "q", "status": "answered", "answer": ""}]},
             "qa entry 1 is marked as answered and has no answer"),
            ({**GOOD, "line": "default"}, "line must be null or {name, reason}"),
            ({**GOOD, "depends_on": "x"}, "depends_on must be a list, and each entry needs a ref"),
            ({**GOOD, "references": "x"}, "references must be a list, and each entry needs a ref"),
            ({**GOOD, "depends_on": [{"ref": "#1", "landed": "yes"}]}, "depends_on needs true, false or null for landed"),
            ({**GOOD, "references": [{"ref": "#1", "content": 5}]}, "references needs text for content"),
        ]
        for draft, text in cases:
            self.assertIn(text, order.check_format(draft), draft)
            j = judge(draft)
            self.assertIn(order.BAD_FORMAT, j.codes(), draft)
            self.assertIn("The Order is written wrong: " + text, j.explain(), draft)

    def test_load_wrong_draft_text(self):
        bad = {k: v for k, v in GOOD.items() if k != "status"}
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "o.json"
            p.write_text(json.dumps(bad, ensure_ascii=False), encoding="utf-8")
            with self.assertRaises(order.OrderError) as cm:
                order.load(str(p))
        self.assertTrue(str(cm.exception).startswith("The Order is written wrong: "), str(cm.exception))
        self.assertIn("status is missing", str(cm.exception))

    def test_load_and_main_unreadable_text(self):
        missing = "/不存在/o.json"
        with self.assertRaises(order.OrderError) as cm:
            order.load(missing)
        self.assertTrue(str(cm.exception).startswith(f"Cannot read the Order file “{missing}”: "), str(cm.exception))
        self.assertEqual(order.main([missing, "extra"]), order.EXIT_UNREADABLE)
        self.assertEqual(order.main([missing]), order.EXIT_UNREADABLE)


class NotDispatchable(unittest.TestCase):
    def only(self, o, code):
        j = judge(o)
        self.assertFalse(j.ok)
        self.assertEqual(j.codes(), [code], j.explain())
        return j

    def test_missing_acceptance(self):
        for acc in ([], [" "]):
            j = self.only({**GOOD, "acceptance": acc}, order.NO_ACCEPTANCE)
            self.assertIn("Acceptance conditions are missing", j.explain())

    def test_missing_deliverable(self):
        self.only({**GOOD, "deliverable": ""}, order.NO_DELIVERABLE)

    def test_pending_question(self):
        qa = GOOD["qa"] + [{"question": "要交建议还是能力？", "answer": "", "status": "pending"}]
        j = self.only({**GOOD, "qa": qa}, order.PENDING_QUESTION)
        self.assertIn("要交建议还是能力？", j.explain())

    def test_inferred_answer_does_not_block(self):
        qa = [{"question": "q", "answer": "推断：只在终端", "status": "inferred"}]
        self.assertTrue(judge({**GOOD, "qa": qa}).ok)

    def test_reference_without_copied_content(self):
        for refs in ([], [{"ref": "#10", "content": ""}], [{"ref": "#99", "content": "别的"}]):
            o = {**GOOD, "references": refs, "depends_on": []}
            o["acceptance"] = ["行为与 #10 一致"]
            j = judge(o)
            self.assertIn(order.UNCOPIED_REFERENCE, j.codes(), refs)
            self.assertIn("#10", j.explain())

    def test_malformed_references_report_bad_format_not_crash(self):
        for bad in (None, 5, "x", {"ref": "#10"}):
            j = judge({**GOOD, "references": bad})
            self.assertIn(order.BAD_FORMAT, j.codes(), bad)

    def test_reference_number_matches_with_or_without_hash(self):
        o = {**GOOD, "references": [{"ref": "10", "content": "#10 的内容已经抄进来了。"}], "depends_on": []}
        o["acceptance"] = ["行为与 #10 一致"]
        self.assertTrue(judge(o).ok)

    def test_refs_in_raw_request_and_qa_are_checked(self):
        for o in ({**GOOD, "raw_request": "照 #77 做", "references": []},
                  {**GOOD, "qa": [{"question": "q", "answer": "按 #78", "status": "answered"}], "references": []}):
            o["depends_on"] = []
            self.assertEqual(judge(o).codes(), [order.UNCOPIED_REFERENCE])

    def test_reference_listed_but_unused_text_without_content(self):
        o = {**GOOD, "references": [{"ref": "#7", "content": ""}]}
        self.assertEqual(judge(o).codes(), [order.UNCOPIED_REFERENCE])

    def test_dependency_not_stated_whether_landed(self):
        for dep in ({"ref": "#10"}, {"ref": "#10", "landed": None}):
            j = self.only({**GOOD, "depends_on": [dep]}, order.DEPENDENCY_UNCONFIRMED)
            self.assertIn("whether it has landed is not stated", j.explain())

    def test_dependency_not_landed(self):
        self.only({**GOOD, "depends_on": [{"ref": "#10", "landed": False}]}, order.DEPENDENCY_NOT_LANDED)

    def test_no_suitable_line(self):
        for ln in (None, {"name": "", "reason": "x"}, {"name": "不存在的线", "reason": "x"}):
            j = self.only({**GOOD, "line": ln}, order.NO_LINE)
            self.assertIn("No suitable Line", j.explain())
        self.only({**GOOD, "line": {"name": "default", "reason": ""}}, order.NO_LINE)

    def test_all_reasons_are_listed_together(self):
        o = copy.deepcopy(GOOD)
        o.update(acceptance=[], line=None, depends_on=[{"ref": "#10"}], references=[])
        o["deliverable"] = "做 #10 里说的事"
        self.assertEqual(set(judge(o).codes()), {order.NO_ACCEPTANCE, order.NO_LINE, order.DEPENDENCY_UNCONFIRMED,
                                                  order.UNCOPIED_REFERENCE})

    def test_known_lines_returns_only_default(self):
        self.assertEqual(order.known_lines(), {"default"})
        self.assertTrue(order.judge(GOOD).ok)
        o = {**GOOD, "line": {"name": "no-such-line", "reason": "x"}}
        self.assertEqual(judge(o).codes(), [order.NO_LINE])


class RealCases(unittest.TestCase):
    def test_36_absorb_two_projects_is_not_ready(self):
        o = case("36-absorb-two-projects.json")
        self.assertEqual(o["raw_request"], "你需要让 sia 吸收两个项目")
        j = judge(o)
        self.assertFalse(j.ok)
        self.assertIn(order.PENDING_QUESTION, j.codes())
        self.assertIn("It cannot be dispatched yet", j.explain())
        self.assertIn("建议，还是希望 SIA 已经能用上其中的能力", j.explain())
        self.assertIn(order.NO_ACCEPTANCE, j.codes())
        self.assertIn(order.NO_LINE, j.codes())

    def test_84_orbis_ui_waits_for_research_or_page(self):
        j = judge(case("84-orbis-ui.json"))
        self.assertEqual(j.codes(), [order.PENDING_QUESTION])
        self.assertIn("研究，还是要交一页已经可以打开的界面", j.explain())

    def test_95_codex_answered_is_dispatchable(self):
        self.assertTrue(judge(case("95-codex-in-sia.json")).ok)

    def test_follow_up_that_points_at_an_unseen_ticket_is_blocked(self):
        j = judge(case("36-follow-up-unseen-reference.json"))
        self.assertEqual(j.codes(), [order.UNCOPIED_REFERENCE] * 1)
        self.assertIn("#85", j.explain())

    def test_cases_come_from_the_research_record(self):
        text = (SIA.parent / "docs/research/order-intake.md").read_text(encoding="utf-8")
        for n in ("#36", "#84", "#95"):
            self.assertIn(f"### {n} ", text)
        self.assertIn("你需要让 sia 吸收两个项目", text)

    def test_dependency_not_landed_case_from_section_4(self):
        """第 4 节“批得太早，依赖的改动还没换上”。"""
        o = {**GOOD, "depends_on": [{"ref": "#175", "landed": False, "evidence": ""}]}
        self.assertEqual(judge(o).codes(), [order.DEPENDENCY_NOT_LANDED])


class IntakeStation(unittest.TestCase):
    def test_station(self):
        st = station.default_library()["intake"]
        self.assertEqual(st.role, "intake")
        self.assertEqual(st.runner, "agent")
        self.assertFalse(st.reviews)
        self.assertEqual(set(st.skills), {"grill-with-docs", "to-spec", "to-tickets"})
        self.assertTrue(st.criteria and st.reads and st.writes)


class CliTest(unittest.TestCase):
    def _run(self, content):
        import subprocess
        import sys
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "draft.json"
            p.write_text(content, encoding="utf-8")
            return subprocess.run([sys.executable, "-m", "sia.order", str(p)], capture_output=True, text=True,
                                  cwd=SIA.parent)

    def test_not_dispatchable_lists_reasons(self):
        bad = copy.deepcopy(GOOD)
        bad["acceptance"] = []
        bad["line"] = {"name": "no-such-line", "reason": "x"}
        r = self._run(json.dumps(bad))
        self.assertEqual(r.returncode, order.EXIT_NOT_DISPATCHABLE)
        self.assertEqual(order.EXIT_NOT_DISPATCHABLE, 3)
        self.assertTrue(r.stdout.startswith(order.NOT_DISPATCHABLE_HEADER))
        self.assertIn(order.NO_ACCEPTANCE, r.stdout)
        self.assertIn(order.NO_LINE, r.stdout)

    def test_outside_root_has_no_not_dispatchable_marker(self):
        import os
        import subprocess
        import sys
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "draft.json"
            p.write_text("{}", encoding="utf-8")
            env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
            probe = subprocess.run([sys.executable, "-I", "-c", "import sia"], capture_output=True, cwd=d, env=env)
            if probe.returncode == 0:  # 解释器自己的 site-packages/.pth 装过 sia（如 pip install -e）：-I 挡不住，前提不成立
                self.skipTest("这个环境在目录外也能 import sia，无法构造“找不到模块”")
            # -I：隔离模式，忽略 PYTHONPATH、用户 site-packages；当前目录也不入 sys.path
            r = subprocess.run([sys.executable, "-I", "-m", "sia.order", str(p)], capture_output=True, text=True,
                               cwd=d, env=env)
        self.assertEqual(r.returncode, 1)
        self.assertNotEqual(r.returncode, order.EXIT_NOT_DISPATCHABLE)
        self.assertNotIn(order.NOT_DISPATCHABLE_HEADER, r.stdout)
        self.assertIn("No module named", r.stderr)

    def test_unreadable_file(self):
        self.assertEqual(self._run("{not json").returncode, 2)

    def test_dispatchable_exit_zero(self):
        good = copy.deepcopy(GOOD)
        good["line"]["name"] = "default"
        r = self._run(json.dumps(good))
        self.assertEqual(r.returncode, 0, r.stdout)


# A draft for every documented Order judgment fault (docs/order-format.md, "Dispatch check").
# Each case gives the reason code it must report and the Chinese value (if any) its explanation may quote verbatim.
GOAL_TEXT = ("## 三、阶段\n\n1. 第一条原文：甲。\n2. 第二条原文：乙。\n\n## 附录：差什么\n\n### 1. 附录标题甲\n")
PICKING_BASE = copy.deepcopy(GOOD)
PICKING_BASE.update({
    "source": "picking",
    "status": "draft",
    "raw_request": "选活 Run 自提：goal.md 第三节第 2 条 第二条原文：乙。",
    "serves": "B2.9",
    "depends_on": [],
    "references": [],
    "title": "SIA answers in one language on every Line",
    "why": "Today a draft is rejected with text that an English reader cannot follow.",
})
CONDITIONS = {"B2.2": True, "B2.3": False, "B2.8": False, "B2.9": False, "B10.6": False, "B10.9": False}
REAL_ONLY = {"B2.8", "B10.6"}


def _fault_drafts():
    """[(name, reason code, draft, permitted quoted text, judge keyword arguments)] covering every reason code."""
    base = PICKING_BASE

    def with_(**kw):
        o = copy.deepcopy(base)
        o.update(kw)
        return o

    def without(field):
        o = copy.deepcopy(base)
        del o[field]
        return o

    common = {"goal": GOAL_TEXT, "conditions": CONDITIONS, "real_only": REAL_ONLY}
    second = [{"ref": "#300", "content": "（p1）#300 A check can be fooled by empty input. Details are copied here."}]
    return [
        ("no_deliverable", order.NO_DELIVERABLE, {**GOOD, "deliverable": ""}, [], {}),
        ("no_acceptance", order.NO_ACCEPTANCE, {**GOOD, "acceptance": []}, [], {}),
        ("pending_question", order.PENDING_QUESTION,
         {**GOOD, "qa": [{"question": "要交建议还是能力？", "answer": "", "status": "pending"}]},
         ["要交建议还是能力？"], {}),
        ("uncopied_reference", order.UNCOPIED_REFERENCE,
         {**GOOD, "depends_on": [], "references": [], "acceptance": ["行为与 #10 一致"]}, [], {}),
        ("dependency_unconfirmed", order.DEPENDENCY_UNCONFIRMED,
         {**GOOD, "depends_on": [{"ref": "#10"}]}, [], {}),
        ("dependency_not_landed", order.DEPENDENCY_NOT_LANDED,
         {**GOOD, "depends_on": [{"ref": "#10", "landed": False}]}, [], {}),
        ("no_line", order.NO_LINE, {**GOOD, "line": None}, [], {}),
        ("thin_deliverable", order.THIN_DELIVERABLE, {**GOOD, "deliverable": "x"}, [], {}),
        ("thin_acceptance", order.THIN_ACCEPTANCE, {**GOOD, "acceptance": ["好"]}, ["好"], {}),
        ("placeholder_reference", order.PLACEHOLDER_REFERENCE,
         {**GOOD, "references": [{"ref": "#10", "content": "略"}]}, ["略"], {}),
        ("status_blocked", order.STATUS_BLOCKED, {**GOOD, "status": "blocked"}, [], {}),
        ("kernel_names_file", order.NO_KERNEL_FILES,
         with_(labels=["kernel-line"], deliverable="在 kernel/keeper.py 里加上失败原因的输出"), ["kernel/keeper.py"], common),
        ("picking_not_draft", order.PICKING_NOT_DRAFT, with_(status="ready"), [], common),
        ("no_goal_ref", order.NO_GOAL_REF, with_(raw_request="x"), [], common),
        ("no_serves", order.NO_SERVES, without("serves"), [], common),
        ("serves_void", order.SERVES_VOID, with_(serves="B2.2"), [], common),
        ("empty_out_of_scope", order.EMPTY_OUT_OF_SCOPE, with_(out_of_scope=[]), [], common),
        ("goal_text_mismatch", order.GOAL_TEXT_MISMATCH,
         with_(raw_request="选活 Run 自提：goal.md 第三节第 2 条 第二条原文：甲。"), ["第二条原文：乙。"], common),
        ("real_only_not_b28", order.REAL_ONLY_NOT_B28, with_(serves="B10.6"), [], common),
        ("no_picked_reference", order.NO_PICKED_REFERENCE, with_(serves="B2.8", references=[]), [], common),
        ("no_priority", order.NO_PRIORITY,
         with_(serves="B2.8", references=[{"ref": "#300", "content": "#300 A check can be fooled. Details are copied here."}]),
         [], common),
        ("no_title", order.NO_TITLE, without("title"), [], common),
        ("no_why", order.NO_WHY, without("why"), [], common),
        ("title_multiline", order.TITLE_MULTILINE, with_(title="SIA starts work\nwhen a folder is stuck"), [], common),
        ("title_too_long", order.TITLE_TOO_LONG, with_(title="a" * 71), [], common),
        ("title_ends_full_stop", order.TITLE_ENDS_FULL_STOP, with_(title="SIA starts work."), [], common),
        ("title_bad_char", order.TITLE_BAD_CHAR, with_(title="SIA starts work (today"), [], common),
        ("title_dot_in_word", order.TITLE_DOT_IN_WORD, with_(title="SIA starts work at 1.2"), [], common),
        ("title_has_evidence", order.TITLE_HAS_EVIDENCE, with_(title="SIA starts work as 实测 shows"), ["实测"], common),
        ("why_multiline", order.WHY_MULTILINE, with_(why="The Run stops.\nThe person waits."), [], common),
        ("why_too_long", order.WHY_TOO_LONG, with_(why="a" * 401), [], common),
        ("bad_format", order.BAD_FORMAT, {**GOOD, "extra": 1}, [], {}),
    ]


def _strip_quoted(text, permitted=None):
    """Remove quoted spans (“...”) and any permitted source values before looking for generated Chinese."""
    text = re.sub(r"“[^”]*”", "", text)
    for value in permitted or ():
        text = text.replace(value, "")
    return text


class EnglishExplanations(unittest.TestCase):
    """Order #1432 / B10.9: every Order judgment reason is explained in English; only verbatim quotes from the draft stay Chinese."""

    def documented_codes(self):
        documented = set()
        text = (SIA.parent / "docs" / "order-format.md").read_text(encoding="utf-8")
        section = text.partition("## Dispatch check")[2].partition("## What `judge` cannot check")[0]
        for line in section.splitlines():
            m = re.match(r"^\| `([a-z0-9_]+)` \|", line)
            if m:
                documented.add(m.group(1))
        return documented

    def test_every_reason_code_is_covered(self):
        covered = {code for _, code, _, _, _ in _fault_drafts()}
        self.assertEqual(covered, self.documented_codes())

    # The goal item the draft cites: the fixed form and the item's own text are quoted in explanations, so they may hold Chinese.
    def permitted(self, draft, values):
        cited = draft.get("raw_request") if isinstance(draft.get("raw_request"), str) else ""
        return list(values) + (["选活 Run 自提：goal.md 第三节第 2 条"] if cited.startswith("选活 Run 自提：goal.md") else [])

    def test_each_fault_is_explained_in_english_with_unchanged_code(self):
        from sia.han import CJK
        for name, code, draft, values, kw in _fault_drafts():
            with self.subTest(fault=name):
                j = order.judge(draft, LINES, **kw)
                self.assertFalse(j.ok)
                self.assertIn(code, j.codes())
                explanation = j.explain()
                self.assertTrue(explanation.startswith(order.NOT_DISPATCHABLE_HEADER + " "), explanation)
                rest = _strip_quoted(explanation, self.permitted(draft, values))
                self.assertIsNone(CJK.search(rest), f"{name}: generated Chinese in {explanation!r}")

    def test_cli_explains_every_fault_in_english_with_exit_code_three(self):
        from sia.han import CJK
        import subprocess
        import sys
        items = order.goal_items()
        good_picking = copy.deepcopy(PICKING_BASE)
        good_picking["raw_request"] = "选活 Run 自提：goal.md 第三节第 2 条 " + items[(3, 2)]
        good_picking["serves"] = "B2.9"

        def picking(**kw):
            o = copy.deepcopy(good_picking)
            o.update(kw)
            return o

        def picking_without(field):
            o = copy.deepcopy(good_picking)
            del o[field]
            return o

        picking_faults = {
            order.NO_SERVES: picking(serves="B99.9"),
            order.SERVES_VOID: picking(serves="B2.2"),
            order.REAL_ONLY_NOT_B28: picking(serves="B10.6"),
            order.NO_TITLE: picking_without("title"),
            order.NO_WHY: picking_without("why"),
            order.PICKING_NOT_DRAFT: picking(status="ready"),
            order.NO_GOAL_REF: picking(raw_request="x"),
            order.GOAL_TEXT_MISMATCH: picking(raw_request="选活 Run 自提：goal.md 第三节第 2 条 第二条原文：甲。"),
            order.EMPTY_OUT_OF_SCOPE: picking(out_of_scope=[]),
            order.NO_KERNEL_FILES: picking(labels=["kernel-line"], deliverable="在 kernel/keeper.py 里加上失败原因的输出"),
            order.NO_PICKED_REFERENCE: picking(serves="B2.8", references=[]),
            order.NO_PRIORITY: picking(serves="B2.8", references=[{"ref": "#300", "content": "#300 A check can be fooled by empty input."}]),
            order.TITLE_MULTILINE: picking(title="SIA starts work\nwhen a folder is stuck"),
            order.TITLE_TOO_LONG: picking(title="a" * 71),
            order.TITLE_ENDS_FULL_STOP: picking(title="SIA starts work."),
            order.TITLE_BAD_CHAR: picking(title="SIA starts work (today"),
            order.TITLE_DOT_IN_WORD: picking(title="SIA starts work at 1.2"),
            order.TITLE_HAS_EVIDENCE: picking(title="SIA starts work as 实测 shows"),
            order.WHY_MULTILINE: picking(why="The Run stops.\nThe person waits."),
            order.WHY_TOO_LONG: picking(why="a" * 401),
        }
        # Every documented reason code must be reached by a real python3 -m sia.order call in this test.
        documented = self.documented_codes()
        reached = set()
        with tempfile.TemporaryDirectory() as d:
            for name, code, draft, values, _ in _fault_drafts():
                if draft.get("source") == "picking":
                    continue  # picking faults need the real repository's goal.md and conditions; checked in picking_faults below
                with self.subTest(fault=name):
                    p = Path(d) / "draft.json"
                    p.write_text(json.dumps(draft, ensure_ascii=False), encoding="utf-8")
                    r = subprocess.run([sys.executable, "-m", "sia.order", str(p)], capture_output=True, text=True,
                                       cwd=SIA.parent)
                    self.assertEqual(r.returncode, order.EXIT_NOT_DISPATCHABLE, r.stdout + r.stderr)
                    self.assertTrue(r.stdout.startswith(order.NOT_DISPATCHABLE_HEADER + "\n"), r.stdout)
                    self.assertIn(f"- [{code}] ", r.stdout)
                    self.assertIsNone(CJK.search(_strip_quoted(r.stdout, self.permitted(draft, values))), f"{name}: {r.stdout!r}")
                    self.assertEqual(r.stderr, "")
                    reached.add(code)
            for code, draft in picking_faults.items():
                with self.subTest(code=code):
                    p = Path(d) / "draft.json"
                    p.write_text(json.dumps(draft, ensure_ascii=False), encoding="utf-8")
                    r = subprocess.run([sys.executable, "-m", "sia.order", str(p)], capture_output=True, text=True,
                                       cwd=SIA.parent)
                    self.assertEqual(r.returncode, order.EXIT_NOT_DISPATCHABLE, r.stdout + r.stderr)
                    self.assertTrue(r.stdout.startswith(order.NOT_DISPATCHABLE_HEADER + "\n"), r.stdout)
                    self.assertIn(f"- [{code}] ", r.stdout)
                    # the only Chinese allowed is the goal item's own text quoted back, the marker words quoted in explanations, or a quoted draft value
                    rest = _strip_quoted(r.stdout, [items[(3, 2)], "goal.md 第三节第 2 条"])
                    self.assertIsNone(CJK.search(rest), f"{code}: {r.stdout!r}")
                    self.assertEqual(r.stderr, "")
                    reached.add(code)
        self.assertEqual(reached, documented)

    def test_malformed_pending_question_is_reported_not_a_crash(self):
        from sia.han import CJK
        import subprocess
        import sys
        for question in (None, 7, ["x"], {"a": 1}):
            with self.subTest(question=question):
                draft = {**GOOD, "qa": [{"question": question, "answer": "", "status": "pending"}]}
                j = order.judge(draft, LINES)
                self.assertFalse(j.ok)
                self.assertIn(order.BAD_FORMAT, j.codes())
                self.assertIn(order.PENDING_QUESTION, j.codes())
                self.assertIsNone(CJK.search(j.explain()), j.explain())
        draft = {**GOOD, "qa": [{"question": None, "answer": "", "status": "pending"}]}
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "draft.json"
            p.write_text(json.dumps(draft, ensure_ascii=False), encoding="utf-8")
            r = subprocess.run([sys.executable, "-m", "sia.order", str(p)], capture_output=True, text=True,
                               cwd=SIA.parent)
        self.assertEqual(r.returncode, order.EXIT_NOT_DISPATCHABLE, r.stdout + r.stderr)
        self.assertIn(f"- [{order.BAD_FORMAT}] ", r.stdout)
        self.assertIn(f"- [{order.PENDING_QUESTION}] ", r.stdout)
        self.assertIsNone(CJK.search(r.stdout), r.stdout)
        self.assertEqual(r.stderr, "")


class SourceLanguage(unittest.TestCase):
    """Production comments and docstrings are English with no allowed file; tests keep their separate list of files not yet translated, which may only name files under tests/."""

    STILL_CHINESE = [
        "tests/test_absorbed_code.py",
        "tests/test_decision_cases_full.py",
        "tests/test_definition.py",
        "tests/test_goal_doc.py",
        "tests/test_lessons_premise.py",
        "tests/test_lessons_squash.py",
        "tests/test_line_package.py",
        "tests/test_orchestrate_args.py",
        "tests/test_order.py",
        "tests/test_order_kernel_picking.py",
        "tests/test_order_picking.py",
        "tests/test_order_title_why.py",
        "tests/test_pstack_default_line.py",
        "tests/test_remote_check.py",
        "tests/test_stations.py",
        "tests/test_target.py",
        "tests/test_triage_bench_1.py",
        "tests/test_triage_bench_2.py",
        "tests/test_triage_bench_3.py",
        "tests/test_triage_bench_archive.py",
        "tests/test_triage_bench_questions.py",
        "tests/test_triage_bench_questions_runstate.py",
        "tests/test_triage_bench_retired.py",
        "tests/test_triage_bench_runstate_2.py",
        "tests/test_triage_rehearsal_doc.py",
        "tests/test_workflow.py",
    ]

    @staticmethod
    def _hits(source: str, label: str) -> list[str]:
        import ast
        import io
        import tokenize
        from sia.han import CJK

        hits = []
        for tok in tokenize.generate_tokens(io.StringIO(source).readline):
            if tok.type == tokenize.COMMENT and CJK.search(tok.string):
                hits.append(f"{label} line {tok.start[0]} comment: {tok.string}")
        tree = ast.parse(source)
        for node in ast.walk(tree):
            if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
                doc = ast.get_docstring(node, clean=False)
                if doc is not None and CJK.search(doc):
                    node_name = getattr(node, "name", "<module>")
                    hits.append(f"{label} {node_name} docstring: {doc}")
        return hits

    @staticmethod
    def production_files(root: Path) -> list[Path]:
        """The production Python files directly under root (the sia/ directory); subdirectories are not production modules."""
        return sorted(Path(root).glob("*.py"))

    @classmethod
    def production_hits(cls, root: Path) -> list[str]:
        """Chinese or full-width signs in comments or docstrings of production *.py files directly under root."""
        hits = []
        for path in cls.production_files(root):
            hits.extend(cls._hits(path.read_text(encoding="utf-8"), path.name))
        return hits

    @classmethod
    def inventory_hits(cls, root: Path, allowed: list[str]) -> tuple[list[str], list[str]]:
        """Returns (unlisted test-file hits, stale allowed entries) for files under root/tests/."""
        allowed_set = set(allowed)
        found, stale = [], []
        tests = Path(root) / "tests"
        for path in sorted(tests.rglob("*.py")):
            name = path.relative_to(root).as_posix()
            hits = cls._hits(path.read_text(encoding="utf-8"), f"sia/{name}")
            if name in allowed_set:
                if not hits:
                    stale.append(name)
            else:
                found.extend(hits)
        return found, stale

    def test_production_files_have_no_chinese_or_fullwidth_sign_in_comments_and_docstrings(self):
        self.assertEqual([name for name in self.STILL_CHINESE if not name.startswith("tests/")], [],
                         "Production files must not be exempt through STILL_CHINESE: " + ", ".join(self.STILL_CHINESE))
        files = self.production_files(SIA)
        self.assertIn(SIA / "workflow.py", files)
        self.assertNotIn(SIA / "tests" / "test_order.py", files)
        found = self.production_hits(SIA)
        self.assertEqual(found, [], "Production files have Chinese or full-width signs in comments or docstrings: " + " | ".join(found))

    def test_no_chinese_or_fullwidth_sign_in_comments_and_docstrings(self):
        found, stale = self.inventory_hits(SIA, self.STILL_CHINESE)
        self.assertEqual(found, [], "Test files have Chinese or full-width signs in comments or docstrings but are not listed: " + " | ".join(found))
        self.assertEqual(stale, [], "These files have no Chinese or full-width signs left; take them off STILL_CHINESE: " + ", ".join(stale))
        production = self.production_hits(SIA)
        self.assertEqual(production, [], "Production files have Chinese or full-width signs in comments or docstrings: " + " | ".join(production))

    def test_stale_test_entry_is_reported_by_the_inventory(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / "tests").mkdir()
            (root / "tests" / "test_clean.py").write_text('"""English."""\n# English\n', encoding="utf-8")
            found, stale = self.inventory_hits(root, ["tests/test_clean.py"])
            self.assertEqual(found, [])
            self.assertEqual(stale, ["tests/test_clean.py"])

    def test_copy_probe_reports_planted_chinese_comment_while_real_tree_passes(self):
        import shutil
        self.assertEqual(self.production_hits(SIA), [])
        with tempfile.TemporaryDirectory() as d:
            copied = Path(d) / "sia"
            copied.mkdir()
            for path in self.production_files(SIA):
                shutil.copy2(path, copied / path.name)
            self.assertEqual(self.production_hits(copied), [])
            target = copied / "workflow.py"
            target.write_text(target.read_text(encoding="utf-8") + "\n# 故意加入的中文注释\n", encoding="utf-8")
            found = self.production_hits(copied)
            self.assertTrue(any(hit.startswith("workflow.py ") and "comment:" in hit for hit in found), found)


class LegacyLiterals(unittest.TestCase):
    """Compatibility behavior kept when production explanations moved to English: the schema remark key, the legacy
    Order-copy headings, and the Chinese and English inputs of the existing recognitions."""

    def test_remark_key_is_still_accepted_and_its_definition_is_english(self):
        from sia import definition
        self.assertIn("说明", definition.TOP_KEYS)
        obj = {"name": "line", "说明": "legacy note", "nodes": [{"id": "a", "kind": "agent", "role": "writer"}]}
        self.assertEqual([n.id for n in definition.parse(obj).nodes], ["a"])
        with self.assertRaises(definition.DefinitionError):
            definition.parse({**obj, "unknown": 1})
        self.assertEqual(SourceLanguage.production_hits(SIA), [])

    def test_legacy_chinese_and_english_order_copy_headings_are_still_accepted(self):
        from sia import kickoff
        for heading in ("## Order 草稿原文", "## Order draft (original)"):
            with self.subTest(heading=heading):
                copy = heading + '\n\n```json\n{"title": "t"}\n```'
                body = "Do it.\n\n" + copy
                self.assertEqual(kickoff.split_order(body), ("Do it.", copy))
                self.assertEqual(kickoff.with_json_copy("New text.", {"body": body}), "New text.\n\n" + copy + "\n")

    def test_source_issue_recognition_keeps_chinese_and_ignores_unmarked_text(self):
        from sia import kickoff
        named = {"number": 7, "title": "t", "body": "Work.\n取自 #502 第 1 条\n"}
        self.assertTrue(kickoff.SOURCE_ISSUE.search(kickoff.order_text(named)))
        self.assertIn(kickoff.REVIEWER_SOURCES, kickoff.reviewer(named))
        plain = {"number": 7, "title": "t", "body": "Work.\nfrom #502\n"}
        self.assertFalse(kickoff.SOURCE_ISSUE.search(kickoff.order_text(plain)))
        self.assertNotIn(kickoff.REVIEWER_SOURCES, kickoff.reviewer(plain))

    def test_bugfix_recognition_keeps_latin_and_chinese_inputs(self):
        from sia import workflow
        for item in ({"body": "背景\n类型：修毛病\n验收：x"}, {"body": "背景\nType: fix\n验收：x"},
                     {"body": "type:FIX"}, {"body": "  TYPE: Fix  "}, {"labels": ["bug"]}):
            with self.subTest(item=item):
                self.assertTrue(workflow.is_bugfix(item))
        for item in ({"body": "这句话里提到 类型：修毛病 但不是单独一行"}, {"body": "Type: fixture"},
                     {"labels": ["bugfix"]}, {}):
            with self.subTest(item=item):
                self.assertFalse(workflow.is_bugfix(item))

    def test_remote_check_name_recognition_keeps_chinese_marker_and_english_names(self):
        from sia import workflow
        body = "做点事\n远程检查：mac-full\n远程检查: linux-smoke\n正文里提到 远程检查：other 不算\n远程检查：Bad_Name\n"
        self.assertEqual(workflow._remote_check_names({"body": body}), ["mac-full", "linux-smoke"])
        self.assertEqual(workflow._remote_check_names({"body": "remote check: mac-full"}), [])


if __name__ == "__main__":
    unittest.main()
