"""`sia lines` 的检查（工作项 #174）：三条现有 Line 的关键内容、坏定义的两种情况、只读。"""

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from sia import lines
from sia.tests.test_commands import run_entry


def order(text, *names):
    """每个名字在文本里依次出现（按“第 N 站：名字”找）。"""
    pos = [text.index(f"站：{n}") for n in names]
    return pos == sorted(pos)


class ThroughEntry(unittest.TestCase):
    def test_list_shows_lines_and_stations(self):
        r = run_entry("lines")
        self.assertEqual(r.returncode, 0, r.stderr)
        for key in ("default", "product-delivery", "experiment-analysis"):
            self.assertIn(key, r.stdout)
        self.assertIn("没有 Agent，只跑程序", r.stdout)
        self.assertIn("被这些 Line 用到：default、product-delivery", r.stdout)  # review 被两条 Line 用
        self.assertNotIn("Traceback", r.stdout + r.stderr)

    def test_default_line(self):
        r = run_entry("lines", "default")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(order(r.stdout, "implement", "review", "check", "install"))
        self.assertIn("没有 Agent，只跑程序", r.stdout)
        self.assertIn("可请求的技能：grill-with-docs", r.stdout)
        from sia import workflow
        self.assertIn(f"退回“implement”（交回动手方修复），最多退 {workflow.MAX_RETURNS} 次", r.stdout)

    def test_product_delivery_line(self):
        r = run_entry("lines", "product-delivery")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(order(r.stdout, "requirement-clarify", "solution-design", "review", "delivery-summary"))
        self.assertIn("退回“solution-design”，最多退 2 次", r.stdout)

    def test_experiment_analysis_line(self):
        r = run_entry("lines", "experiment-analysis")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(order(r.stdout, "design", "analyze"))
        self.assertIn("角色 设计员", r.stdout)
        self.assertIn("一共 2 站", r.stdout)

    def test_unknown_name(self):
        r = run_entry("lines", "不存在")
        self.assertEqual(r.returncode, 2)
        self.assertIn("现有的 Line", r.stdout)


class BadDefinitions(unittest.TestCase):
    def render_bad(self, nodes, after=()):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "bad.json").write_text(json.dumps({"name": "坏的", "nodes": nodes, "after": list(after)}),
                                              encoding="utf-8")
            with mock.patch.object(lines, "DEFINITIONS_DIR", Path(d)):
                return lines.render_one("bad"), lines.render_all()

    def test_missing_station_is_reported(self):
        (text, code), listing = self.render_bad([
            {"id": "a", "kind": "agent", "station": "implement"},
            {"id": "b", "kind": "agent", "station": "没有这一站", "role": "某人", "needs": ["a"]}])
        self.assertEqual(code, 0)
        self.assertIn("引用了不存在的 Station：没有这一站", text)
        self.assertIn("第 1 站：implement", text)
        self.assertIn("定义有问题", listing)
        self.assertIn("没有这一站", listing)

    def test_mismatched_inputs_are_reported(self):
        # review 要 work_product，前面是 requirement-clarify（只交出 requirement）
        (text, code), listing = self.render_bad([
            {"id": "a", "kind": "agent", "station": "requirement-clarify"},
            {"id": "b", "kind": "agent", "station": "delivery-summary", "needs": ["a"]}])
        self.assertEqual(code, 0)
        self.assertIn("进出对不上", text)
        self.assertIn("第 2 站：delivery-summary", text)
        self.assertIn("定义有问题", listing)

    def test_mismatched_after_is_reported(self):
        (text, _), _ = self.render_bad([{"id": "a", "kind": "agent", "station": "requirement-clarify"}],
                                       after=["install"])
        self.assertIn("进出对不上", text)

    def test_cycle_and_garbage_do_not_crash(self):
        (text, code), _ = self.render_bad([
            {"id": "a", "kind": "agent", "role": "x", "needs": ["b"]},
            {"id": "b", "kind": "agent", "role": "x", "needs": ["a"]}, 7, {"id": 3}])
        self.assertEqual(code, 0)
        self.assertIn("定义有问题", text)


class Followups(unittest.TestCase):
    def test_default_rework_target_follows_role_not_order(self):
        from sia import workflow
        nodes = (workflow.DEFAULT_DEFINITION.nodes[1], workflow.DEFAULT_DEFINITION.nodes[0],
                 workflow.DEFAULT_DEFINITION.nodes[2])
        shuffled = workflow.DEFAULT_DEFINITION.__class__("默认", nodes, workflow.DEFAULT_DEFINITION.after)
        with mock.patch.object(workflow, "DEFAULT_DEFINITION", shuffled):
            self.assertEqual(lines._load_lines()["default"]["builtin_rework"]["to"], "work")

    def test_role_names_use_glossary_words(self):
        text, _ = lines.render_one("default")
        self.assertIn("角色 动手方", text)
        self.assertIn("角色 把关方", text)
        self.assertNotIn("implementer", text)
        self.assertNotIn("reviewer", text)

    def test_broken_role_file_is_reported(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "x.json").write_text(json.dumps(
                {"name": "x", "nodes": [{"id": "a", "kind": "agent", "station": "implement"}]}), encoding="utf-8")
            (Path(d) / "x.roles.json").write_text("{坏的", encoding="utf-8")
            with mock.patch.object(lines, "DEFINITIONS_DIR", Path(d)):
                text, _ = lines.render_one("x")
        self.assertIn("角色文件读不了", text)

    def test_cycle_order_comes_from_definition(self):
        from sia import definition
        self.assertEqual(definition.topo_order({"a": ["b"], "b": ["a"], "c": []}), (["c"], ["a", "b"]))
        self.assertEqual(definition.topo_order({"b": ["a"], "a": []}), (["a", "b"], []))


class ReadOnly(unittest.TestCase):
    def test_does_not_change_definitions(self):
        root = Path(lines.__file__).parent
        files = sorted(list((root / "definitions").glob("*")) + list((root / "stations").glob("*")))
        before = {f: f.read_bytes() for f in files}
        run_entry("lines")
        run_entry("lines", "default")
        self.assertEqual(before, {f: f.read_bytes() for f in files})


if __name__ == "__main__":
    unittest.main()
