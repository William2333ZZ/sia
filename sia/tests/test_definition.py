"""编排方案定义（#64）：读取校验、默认定义推出下一步、示例定义经真实入口（python3 -m sia.orchestrate）跑通。"""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from sia import definition, workflow

ROOT = Path(__file__).resolve().parents[2]
EXAMPLE = ROOT / "sia" / "definitions" / "experiment-analysis.json"


def node(id, **kw):
    return {"id": id, "kind": "agent", "role": "甲", **kw}


def defn(*nodes):
    return {"nodes": list(nodes)}


def run_entry(msg, *args):
    flag = ["--definition", args[0]] if args else []
    return subprocess.run([sys.executable, "-m", "sia.orchestrate", *flag], input=json.dumps(msg),
                          capture_output=True, text=True, cwd=ROOT)


class Validation(unittest.TestCase):
    def rejects(self, obj, fragment):
        with self.assertRaises(definition.DefinitionError) as cm:
            definition.parse(obj)
        self.assertIn(fragment, str(cm.exception))

    def test_accepts_example_and_default(self):
        self.assertEqual([n.id for n in definition.load(str(EXAMPLE)).nodes], ["design", "analyze"])
        self.assertEqual([n.id for n in workflow.DEFAULT_DEFINITION.nodes], ["work", "review-copy", "review"])

    def test_rejects_bad_definitions(self):
        self.rejects(defn(node("a"), node("a")), "重复")
        self.rejects(defn({"id": "a", "kind": "script", "role": "甲"}), "kind")
        self.rejects(defn({"id": "a", "kind": "agent"}), "role")
        self.rejects(defn(node("a", needs=["b"])), "不存在")
        self.rejects(defn(node("a", needs=["b"]), node("b", needs=["a"])), "有环")
        self.rejects(defn(node("a", needs=["a"])), "有环")
        self.rejects({"nodes": []}, "nodes")
        self.rejects(defn(node("a", args=["x"])), "不支持的字段")

    def test_gates_only_take_argument_free_ops(self):
        gate = {"id": "g", "kind": "gate", "role": "甲"}
        definition.parse(defn(node("a"), {**gate, "needs": ["a"], "op": "review_copy"}))
        for op in ("open_pr", "submit_spec", "amend", ""):
            self.rejects(defn(node("a"), {**gate, "needs": ["a"], "op": op}), "不支持")
        self.rejects(defn({**gate, "op": "review_copy", "args": {"x": 1}}), "不支持的字段")

    def test_order_follows_dependencies(self):
        d = definition.parse(defn(node("b", needs=["a"]), node("a")))
        self.assertEqual([n.id for n in d.nodes], ["a", "b"])


class DefaultDefinition(unittest.TestCase):
    def test_front_half_comes_from_the_definition(self):
        decide = lambda *h: workflow.decide({"request": "x", "history": list(h)})
        impl = lambda r: {"role": workflow.IMPLEMENTER, "step": "work", "ok": True, "result": r}
        self.assertEqual(decide()["next"]["step"], "work")
        self.assertEqual(decide(impl({"handoff": "review"}))["kernel"],
                         {"op": "review_copy", "step": "review-copy"})
        got = decide(impl({"handoff": "review"}), {"kernel": "review_copy", "ok": True})
        self.assertEqual((got["next"]["role"], got["next"]["step"]), (workflow.REVIEWER, "review"))

    def test_requests_in_the_same_result_go_first(self):
        r = {"open_pr": {"title": "t", "body": "b"}, "handoff": "review"}
        got = workflow.decide({"request": "x", "history": [
            {"role": workflow.IMPLEMENTER, "step": "work", "ok": True, "result": r}]})
        self.assertEqual(got["kernel"]["op"], "open_pr")


class ExampleThroughRealEntry(unittest.TestCase):
    def test_design_then_analysis_then_done(self):
        msg = {"mode": "work", "request": "比较两种教学方法的效果", "history": []}
        out = run_entry(msg, str(EXAMPLE))
        self.assertEqual(out.returncode, 0, out.stderr)
        first = json.loads(out.stdout)["next"]
        self.assertEqual((first["role"], first["step"], first["continue"]), ("设计员", "design", False))
        self.assertIn("比较两种教学方法的效果", first["prompt"])

        msg["history"] = [{"role": "设计员", "step": "design", "ok": True,
                           "result": {"artifacts": {"design": "双盲对照，每组 30 人"}}}]
        second = json.loads(run_entry(msg, str(EXAMPLE)).stdout)["next"]
        self.assertEqual((second["role"], second["step"], second["continue"]), ("分析员", "analyze", False))
        self.assertIn("比较两种教学方法的效果", second["prompt"])
        self.assertIn("双盲对照，每组 30 人", second["prompt"])

        msg["history"].append({"role": "分析员", "step": "analyze", "ok": True,
                               "result": {"artifacts": {"analysis": "用双样本 t 检验"}}})
        end = json.loads(run_entry(msg, str(EXAMPLE)).stdout)
        self.assertTrue(end["done"]["ok"])

    def test_definition_can_also_arrive_in_the_message(self):
        msg = {"request": "r", "history": [], "definition": json.loads(EXAMPLE.read_text(encoding="utf-8"))}
        self.assertEqual(json.loads(run_entry(msg).stdout)["next"]["role"], "设计员")

    def test_node_incomplete_artifacts_do_not_advance(self):
        msg = {"request": "r", "history": [{"role": "设计员", "step": "design", "ok": True, "result": {}}]}
        got = json.loads(run_entry(msg, str(EXAMPLE)).stdout)
        self.assertEqual(got["next"]["role"], "设计员")
        self.assertTrue(got["next"]["continue"])

    def test_requests_inside_a_node_still_work(self):
        msg = {"request": "r", "history": [{"role": "设计员", "step": "design", "ok": True,
               "result": {"skill": "tdd", "args": "x", "artifacts": {"design": "d"}}}]}
        got = json.loads(run_entry(msg, str(EXAMPLE)).stdout)["next"]
        self.assertEqual((got["role"], got["step"]), ("设计员", "skill:tdd"))

    def test_bad_definition_stops_at_the_entry(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "bad.json"
            path.write_text(json.dumps(defn(node("a", needs=["a"]))), encoding="utf-8")
            out = run_entry({"request": "r", "history": []}, str(path))
        self.assertEqual(out.returncode, 2)
        self.assertEqual(out.stdout, "")
        self.assertIn("有环", out.stderr)
        self.assertEqual(run_entry({"request": "r", "definition": {"nodes": []}}).returncode, 2)


class UnsupportedFieldsFailLoudly(unittest.TestCase):
    def test_product_delivery_is_still_refused_at_the_entry_until_its_roles_file_is_wired(self):
        path = ROOT / "sia" / "definitions" / "product-delivery.json"
        definition.load(str(path))  # 格式合法；reject_to / max_reworks 已能执行（#155），不再因它们拒绝
        r = run_entry({"request": "r", "history": []}, str(path))
        self.assertEqual(r.returncode, 2)
        self.assertIn("roles.json", r.stderr)
        self.assertNotIn("reject_to", r.stderr)
        self.assertEqual(r.stdout, "")

    def test_reject_to_in_a_definition_sent_with_the_message_runs(self):
        obj = json.loads((ROOT / "sia" / "definitions" / "product-delivery.json").read_text(encoding="utf-8"))
        r = run_entry({"request": "r", "history": [], "definition": obj})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(json.loads(r.stdout)["next"]["step"], "clarify")

    def test_roles_file_without_brief_is_refused(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "x.json").write_text(json.dumps(defn(node("a"))), encoding="utf-8")
            (Path(d) / "x.roles.json").write_text("{}", encoding="utf-8")
            r = run_entry({"request": "r", "history": []}, str(Path(d) / "x.json"))
            self.assertEqual(r.returncode, 2)
            self.assertIn("roles.json", r.stderr)
            self.assertEqual(r.stdout, "")
            (Path(d) / "y.json").write_text(json.dumps(defn(node("a", brief="b"))), encoding="utf-8")
            (Path(d) / "y.roles.json").write_text("{}", encoding="utf-8")
            self.assertEqual(run_entry({"request": "r", "history": []}, str(Path(d) / "y.json")).returncode, 0)
            (Path(d) / "z.json").write_text(json.dumps(defn(node("a"))), encoding="utf-8")
            self.assertEqual(run_entry({"request": "r", "history": []}, str(Path(d) / "z.json")).returncode, 0)


if __name__ == "__main__":
    unittest.main()
