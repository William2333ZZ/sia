"""Order 字段与可派判据（#191）：每种“不能派”各有测试；真实案例来自 docs/research/order-intake.md 第 2、4 节。"""

import copy
import json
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
        self.assertEqual(bad.explain(), "It cannot be dispatched yet: 验收条件缺失：没写怎么算做成; 没有合适的 Line：没选 Line（能力缺口要如实显示）")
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
        self.assertTrue(str(cm.exception).startswith(f"Cannot read the Order file {missing}: "), str(cm.exception))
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
            self.assertIn("验收条件缺失", j.explain())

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
            self.assertIn("没写明", j.explain())

    def test_dependency_not_landed(self):
        self.only({**GOOD, "depends_on": [{"ref": "#10", "landed": False}]}, order.DEPENDENCY_NOT_LANDED)

    def test_no_suitable_line(self):
        for ln in (None, {"name": "", "reason": "x"}, {"name": "不存在的线", "reason": "x"}):
            j = self.only({**GOOD, "line": ln}, order.NO_LINE)
            self.assertIn("没有合适的 Line", j.explain())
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

    def test_doc_says_root_and_python3(self):
        text = (SIA.parent / "docs" / "agents" / "picking-work.md").read_text(encoding="utf-8")
        self.assertIn("python3 -m sia.order", text)
        self.assertNotIn("`python -m sia.order", text)
        self.assertIn("仓库根目录", text)
        self.assertNotIn(order.NOT_DISPATCHABLE_HEADER, text)  # 不再靠认输出头区分
        self.assertIn(f"{order.EXIT_NOT_DISPATCHABLE} 表示不能派", text)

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


class SourceLanguage(unittest.TestCase):
    """Names the files whose comments or docstrings still hold Chinese or a full-width sign; this list only gets shorter as files are translated."""

    STILL_CHINESE = [
        "__init__.py",
        "change_note.py",
        "definition.py",
        "kickoff.py",
        "target.py",
        "tests/test_absorbed_code.py",
        "tests/test_change_note.py",
        "tests/test_custom_done.py",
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
        "tests/test_protocol_tickets_rule.py",
        "tests/test_pstack_default_line.py",
        "tests/test_remote_check.py",
        "tests/test_second_line.py",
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
        "tests/test_wrapup_gates.py",
        "workflow.py",
    ]

    def test_no_chinese_or_fullwidth_sign_in_comments_and_docstrings(self):
        import ast
        import io
        import tokenize
        from sia.han import CJK

        allowed = set(self.STILL_CHINESE)
        found = []
        stale = []
        for path in sorted(SIA.rglob("*.py")):
            name = path.relative_to(SIA).as_posix()
            source = path.read_text(encoding="utf-8")
            hits = []
            for tok in tokenize.generate_tokens(io.StringIO(source).readline):
                if tok.type == tokenize.COMMENT and CJK.search(tok.string):
                    hits.append(f"sia/{name} line {tok.start[0]} comment: {tok.string}")
            tree = ast.parse(source)
            for node in ast.walk(tree):
                if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
                    doc = ast.get_docstring(node, clean=False)
                    if doc is not None and CJK.search(doc):
                        node_name = getattr(node, "name", "<module>")
                        hits.append(f"sia/{name} {node_name} docstring: {doc}")
            if name in allowed:
                if not hits:
                    stale.append(name)
            else:
                found.extend(hits)
        self.assertEqual(found, [], "Files have Chinese or full-width signs in comments or docstrings: " + " | ".join(found))
        self.assertEqual(stale, [], "These files have no Chinese or full-width signs left; take them off the list: " + ", ".join(stale))


if __name__ == "__main__":
    unittest.main()
