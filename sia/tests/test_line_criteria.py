"""#190：Station 的要求分两层（通用层在 Station，Line 加的在 Line）；#185、#188 的边角情形。"""

import dataclasses
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from sia import definition, lines, role, station, workflow
from sia.tests.test_commands import run_entry

SPECIFIC = ("followups", "amend", "复审", "会让结果出错")
LIB = station.default_library()
DEFS = Path(workflow.__file__).parent / "definitions"


def specific_in(text):
    return [w for w in SPECIFIC if w in text]


class TwoLayers(unittest.TestCase):
    def test_station_definitions_hold_only_the_generic_layer(self):
        for name in ("review", "implement"):
            text = " ".join(LIB[name].criteria) + LIB[name].purpose
            self.assertEqual(specific_in(text), [], name)

    def test_default_line_adds_its_own_requirements(self):
        nodes = {n.id: n for n in workflow.DEFAULT_DEFINITION.nodes}
        merged = definition.effective_criteria(LIB["review"], nodes["review"].criteria)
        text = " ".join(c for c, _ in merged)
        for w in SPECIFIC:
            self.assertIn(w, text)
        self.assertEqual([m for _, m in merged], [False, False, True, True, True, True])
        self.assertTrue(any("git" in c for c, _ in definition.effective_criteria(LIB["implement"], nodes["work"].criteria)))

    def test_sia_lines_default_marks_line_additions(self):
        r = run_entry("lines", "default")
        self.assertIn("这条 Line 加的要求：", r.stdout)
        self.assertIn("followups", r.stdout)

    def test_sia_lines_other_lines_have_no_default_specific_text(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "other.json").write_text(json.dumps({"name": "别的", "nodes": [
                {"id": "a", "kind": "agent", "station": "implement", "produces": ["work_product"]},
                {"id": "b", "kind": "agent", "station": "review", "needs": ["a"], "produces": ["review"]}]}),
                encoding="utf-8")
            with mock.patch.object(lines, "DEFINITIONS_DIR", Path(d)):
                out = run_entry("lines", "other").stdout
                listing = run_entry("lines").stdout
        self.assertEqual(specific_in(out), [])
        self.assertNotIn("这条 Line 加的要求", out)
        self.assertEqual(specific_in(listing), [])

    def test_other_line_prompt_has_no_default_specific_text(self):
        other = definition.parse({"name": "别的", "nodes": [
            {"id": "a", "kind": "agent", "station": "implement", "produces": ["work_product"]},
            {"id": "b", "kind": "agent", "station": "review", "needs": ["a"], "produces": ["review"]}]})
        node = next(n for n in other.nodes if n.station == "review")
        p = workflow._enter(other, node, None, "需求", [], {})["next"]["prompt"]
        self.assertIn("验收条件都满足", p)
        self.assertEqual(specific_in(p), [])

    def test_line_additions_reach_the_prompt_of_other_lines(self):
        obj = {"name": "x", "nodes": [{"id": "a", "kind": "agent", "station": "requirement-clarify",
                                       "criteria": ["只对这条 Line 成立的话"]}]}
        d = definition.parse(obj)
        p = workflow._enter(d, d.nodes[0], None, "需求", [], {})["next"]["prompt"]
        self.assertIn("只对这条 Line 成立的话", p)
        self.assertIn("目标、范围、业务边界明确", p)

    def test_default_line_agents_prompt_is_not_extended(self):
        d = workflow.DEFAULT_DEFINITION
        p = workflow._enter(d, d.nodes[0], None, "r", [], {})["next"]["prompt"]
        self.assertNotIn("这一站的合格标准", p)

    def test_errors_are_clear(self):
        for node, frag in (
                ({"id": "a", "kind": "agent", "role": "r", "criteria": ["x"]}, "没引用 Station"),
                ({"id": "a", "kind": "agent", "station": "不存在", "criteria": ["x"]}, "不存在的 Station"),
                ({"id": "a", "kind": "agent", "station": "implement", "criteria": "x"}, "criteria 必须是"),
                ({"id": "a", "kind": "agent", "station": "implement", "criteria": [""]}, "criteria 必须是"),
                ({"id": "a", "kind": "gate", "role": "r", "op": "review_copy", "criteria": ["x"]}, "不认识的字段")):
            with self.assertRaises(definition.DefinitionError) as cm:
                definition.parse({"nodes": [node]})
            self.assertIn(frag, str(cm.exception))


class RoleFileEncoding(unittest.TestCase):
    def test_bad_utf8_role_file_is_a_role_error(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "x.roles.json"
            f.write_bytes(b'{"roles": "\xff\xfe"}')
            with self.assertRaises(role.RoleError):
                role.load(str(f))

    def test_sia_lines_survives_it(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "x.json").write_text(json.dumps(
                {"name": "x", "nodes": [{"id": "a", "kind": "agent", "station": "requirement-clarify"}]}), encoding="utf-8")
            (Path(d) / "x.roles.json").write_bytes(b'{"roles": "\xff\xfe"}')
            with mock.patch.object(lines, "DEFINITIONS_DIR", Path(d)):
                text, code = lines.render_one("x")
                self.assertEqual(code, 0)
                self.assertIn("角色文件 x.roles.json 读不了或不合格", text)
                self.assertIn("读不了或不合格", lines.render_all())


class DefaultLineWithoutImplementer(unittest.TestCase):
    def test_says_why_and_still_shows_nodes(self):
        d = workflow.DEFAULT_DEFINITION
        nodes = tuple(dataclasses.replace(n, role="别的") if n.role == workflow.IMPLEMENTER else n for n in d.nodes)
        renamed = dataclasses.replace(d, nodes=nodes)
        with mock.patch.object(workflow, "DEFAULT_DEFINITION", renamed):
            text, code = lines.render_one("default")
        self.assertEqual(code, 0)
        self.assertIn("默认 Line 里找不到动手方节点，退回目标无法确定", text)
        self.assertIn("第 1 站：implement", text)
        self.assertIn("第 2 站：review", text)


class AfterFlow(unittest.TestCase):
    def test_flow_values(self):
        items = [("a", (), "requirement-clarify", "agent")]
        self.assertEqual(definition.after_flow(items, ["check"], LIB), [("check", {"requirement"}, ["work_product"])])
        items = [("a", (), "implement", "agent"), ("g", ("a",), "", "gate"), ("b", ("g",), "review", "agent")]
        flow = definition.after_flow(items, ["check", "install"], LIB)
        self.assertEqual([(s, m) for s, _, m in flow], [("check", []), ("install", [])])
        self.assertEqual(flow[1][1], {"work_product", "check_report"})

    def test_unknown_cases_give_none_and_no_missing(self):
        self.assertEqual(definition.after_flow([("a", (), "", "agent")], ["check"], LIB), [("check", None, [])])
        self.assertEqual(definition.after_flow([("a", (), "implement", "agent")], ["没有", "install"], LIB),
                         [("没有", {"work_product"}, []), ("install", None, [])])

    def test_parse_and_lines_agree_on_a_mismatch(self):
        nodes = [{"id": "a", "kind": "agent", "station": "requirement-clarify"}]
        with self.assertRaises(definition.DefinitionError) as cm:
            definition.parse({"nodes": nodes, "after": ["check"]})
        self.assertIn("进出对不上", str(cm.exception))
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "bad.json").write_text(json.dumps({"name": "b", "nodes": nodes, "after": ["check"]}), encoding="utf-8")
            with mock.patch.object(lines, "DEFINITIONS_DIR", Path(d)):
                text, _ = lines.render_one("bad")
        self.assertIn("进出对不上：需要「成果」", text)

    def test_lines_has_no_own_tail_computation(self):
        self.assertFalse(hasattr(lines, "_tail_outputs"))


if __name__ == "__main__":
    unittest.main()
