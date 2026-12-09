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
        # review 被好几条 Line 用：要求这几条在内（含 hardware-review），不写死全集（以后加 Line 不用改这条测试）
        used = [ln for ln in r.stdout.splitlines() if '被这些 Line 用到：' in ln]
        self.assertTrue(any(all(k in ln for k in ('default', 'hardware-review', 'intake-order', 'product-delivery')) for ln in used), used)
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


class FollowUps180(unittest.TestCase):
    """工作项 #180：退回目标按角色找、purpose 校验、角色文件坏了照实说、角色名用术语表。"""

    def test_rework_target_follows_role_not_order(self):
        from sia import definition, workflow
        d = workflow.DEFAULT_DEFINITION
        reordered = definition.Definition(d.name, tuple(reversed(d.nodes)), d.after, d.wrapup)
        with mock.patch.object(workflow, "DEFAULT_DEFINITION", reordered):
            text, _ = lines.render_one("default")
        self.assertIn("退回“implement”（交回动手方修复）", text)

    def test_default_roles_use_glossary_words(self):
        text, _ = lines.render_one("default")
        self.assertIn("角色 动手方", text)
        self.assertIn("角色 把关方", text)
        self.assertNotIn("角色 implementer", text)
        self.assertNotIn("角色 reviewer", text)

    def test_purpose_is_validated(self):
        from sia import definition
        node = {"id": "a", "kind": "agent", "station": "implement"}
        self.assertEqual(definition.parse({"nodes": [node], "purpose": "干活"}).purpose, "干活")
        with self.assertRaisesRegex(definition.DefinitionError, "purpose"):
            definition.parse({"nodes": [node], "purpose": 3})
        self.assertIn("purpose", definition.__doc__)

    def test_order_shared_with_parse(self):
        from sia import definition
        items = [{"id": "b", "needs": ["a"]}, {"id": "a", "needs": []}]
        ordered, left = definition.order_by_needs(items, lambda n: n["id"], lambda n: n["needs"])
        self.assertEqual([n["id"] for n in ordered], ["a", "b"])
        self.assertEqual(left, [])
        _, left = definition.order_by_needs([{"id": "x", "needs": ["x"]}], lambda n: n["id"], lambda n: n["needs"])
        self.assertEqual(len(left), 1)

    def test_broken_roles_file_is_reported(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "x.json").write_text(json.dumps({"name": "x", "nodes": [
                {"id": "a", "kind": "agent", "station": "implement"}]}), encoding="utf-8")
            (Path(d) / "x.roles.json").write_text("{坏的", encoding="utf-8")
            with mock.patch.object(lines, "DEFINITIONS_DIR", Path(d)):
                text, _ = lines.render_one("x")
        self.assertIn("x.roles.json", text)
        self.assertIn("定义有问题", text)
