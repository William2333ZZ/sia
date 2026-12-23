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
        self.rejects(defn(node("a", args=["x"])), "不认识的字段")

    def test_gates_only_take_known_ops_with_exactly_their_params(self):
        gate = {"id": "g", "kind": "gate", "role": "甲"}
        definition.parse(defn(node("a"), {**gate, "needs": ["a"], "op": "review_copy"}))
        for op in ("submit_spec", "amend", ""):
            self.rejects(defn(node("a"), {**gate, "needs": ["a"], "op": op}), "不支持")
        self.rejects(defn({**gate, "op": "review_copy", "args": {"x": 1}}), "不认识的字段")
        self.rejects(defn(node("a"), {**gate, "needs": ["a"], "op": "open_pr"}), "参数必须正好")
        self.rejects(defn(node("a"), {**gate, "needs": ["a"], "op": "review_copy", "params": {"x": "a.p"}}), "参数必须正好")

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
    def test_product_delivery_runs_with_its_roles_file(self):
        path = ROOT / "sia" / "definitions" / "product-delivery.json"
        definition.check_executable(definition.load(str(path)))  # reject_to 现在能执行
        r = run_entry({"request": "r", "history": []}, str(path))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("需求定型", r.stdout)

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


class TaintedNodeIndependentChecks(unittest.TestCase):
    """#452 第 1 条：依赖坏节点的下游节点，与上游无关的引用检查照常报；依赖上游结构的检查仍跳过。"""

    def texts(self, obj):
        return [str(e) for e in definition.collect(obj)[0]]

    def test_repro_station_and_missing_reject_target_both_reported(self):
        d = {"name": "t", "nodes": [
            {"id": "work", "kind": "agent", "station": "nope", "produces": ["work_product"]},
            {"id": "rev", "kind": "agent", "station": "review", "needs": ["work"], "produces": ["verdict"],
             "reject_to": "zzz", "max_reworks": 2}], "after": ["check"]}
        texts = self.texts(d)
        self.assertTrue(any("不存在的 Station" in t for t in texts), texts)
        self.assertTrue(any("退回目标“zzz”不存在" in t for t in texts), texts)

    def test_tainted_node_rejecting_to_itself_is_reported(self):
        texts = self.texts(defn(node("a"), node("b", needs=["ghost"], reject_to="b", max_reworks=1)))
        self.assertTrue(any("不能退回到自己" in t for t in texts), texts)

    def test_tainted_gate_param_source_missing_is_reported(self):
        gate = {"id": "g", "kind": "gate", "role": "甲", "op": "open_pr", "needs": ["ghost"],
                "params": {"title": "nowhere.t", "body": "a.p"}}
        texts = self.texts(defn(node("a", produces=["p"]), gate))
        self.assertEqual(len([t for t in texts if "nowhere" in t and "没有这个节点" in t]), 1, texts)

    def test_no_extra_report_for_reference_to_bad_node(self):
        bad = node("bad", max_reworks="x")
        texts = self.texts(defn(bad, node("b", needs=["ghost"], reject_to="bad", max_reworks=1)))
        self.assertFalse(any("退回目标" in t for t in texts), texts)
        gate = {"id": "g", "kind": "gate", "role": "甲", "op": "open_pr", "needs": ["ghost"],
                "params": {"title": "bad.t", "body": "bad.p"}}
        texts = self.texts(defn(bad, gate))
        self.assertFalse(any("参数" in t for t in texts), texts)

    def test_upstream_dependent_checks_still_skipped_for_tainted_node(self):
        gate = {"id": "g", "kind": "gate", "role": "甲", "op": "open_pr", "needs": ["ghost"],
                "params": {"title": "other.t", "body": "other.p"}}
        texts = self.texts(defn(node("other", produces=["t", "p"]), node("c"),
                                node("b", needs=["ghost"], reject_to="c", max_reworks=1), gate))
        self.assertEqual(len([t for t in texts if "不存在" in t]), 2, texts)  # 两个节点各一条 ghost
        for frag in ("不在它的上游", "不在闸门的上游", "进出对不上", "不能审同一个"):
            self.assertFalse(any(frag in t for t in texts), (frag, texts))

    def test_station_checks_skipped_for_tainted_node_but_reported_when_upstream_is_fine(self):
        """#507：节点配了 Station 才会走进出/审查对象检查，所以对照组要证明这两类确实能报出来。"""
        def texts_for(extra_needs):
            return self.texts(defn(
                node("x", station="implement", produces=["work_product"]),
                node("w", station="review", needs=["x"], produces=["work_product", "verdict"]),
                # r 审的是同一个 Station（review）做出来的东西
                node("r", station="review", needs=["w"] + extra_needs, produces=["work_product", "verdict"]),
                # io 排在最前，只拿得到“需求”，review 要 work_product：进出对不上
                node("io", station="review", needs=extra_needs)))
        control = texts_for([])
        self.assertTrue(any("进出对不上" in t for t in control), control)
        self.assertTrue(any("不能审同一个" in t for t in control), control)
        tainted = texts_for(["ghost"])
        self.assertEqual(len([t for t in tainted if "ghost" in t and "不存在" in t]), 2, tainted)
        for frag in ("进出对不上", "不能审同一个"):
            self.assertFalse(any(frag in t for t in tainted), (frag, tainted))


if __name__ == "__main__":
    unittest.main()
