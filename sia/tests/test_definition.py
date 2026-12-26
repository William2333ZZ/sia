"""编排方案定义（#64）：读取校验、默认定义推出下一步、自写定义经 workflow.decide 跑通。"""

import json
import subprocess
import sys
import unittest
from pathlib import Path

from sia import definition, workflow

ROOT = Path(__file__).resolve().parents[2]

# 一份小定义：两站，第一站交出 design，第二站接着做。规则测试共用。
SAMPLE = {"name": "两步", "nodes": [
    {"id": "design", "kind": "agent", "role": "设计员", "produces": ["design"], "brief": "写出设计。"},
    {"id": "analyze", "kind": "agent", "role": "分析员", "needs": ["design"], "produces": ["analysis"],
     "brief": "给出分析。"},
]}


def node(id, **kw):
    return {"id": id, "kind": "agent", "role": "甲", **kw}


def defn(*nodes):
    return {"nodes": list(nodes)}


def run_entry(msg, *args):
    return subprocess.run([sys.executable, "-m", "sia.orchestrate", *args], input=json.dumps(msg),
                          capture_output=True, text=True, cwd=ROOT)


class Validation(unittest.TestCase):
    def rejects(self, obj, fragment):
        with self.assertRaises(definition.DefinitionError) as cm:
            definition.parse(obj)
        self.assertIn(fragment, str(cm.exception))

    def test_accepts_a_sample_definition_and_default(self):
        self.assertEqual([n.id for n in definition.parse(SAMPLE).nodes], ["design", "analyze"])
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


class DefinitionThroughDecide(unittest.TestCase):
    def test_design_then_analysis_then_done(self):
        d = definition.parse(SAMPLE)
        msg = {"mode": "work", "request": "比较两种教学方法的效果", "history": []}
        first = workflow.decide(msg, d)["next"]
        self.assertEqual((first["role"], first["step"], first["continue"]), ("设计员", "design", False))
        self.assertIn("比较两种教学方法的效果", first["prompt"])

        msg["history"] = [{"role": "设计员", "step": "design", "ok": True,
                           "result": {"artifacts": {"design": "双盲对照，每组 30 人"}}}]
        second = workflow.decide(msg, d)["next"]
        self.assertEqual((second["role"], second["step"], second["continue"]), ("分析员", "analyze", False))
        self.assertIn("比较两种教学方法的效果", second["prompt"])
        self.assertIn("双盲对照，每组 30 人", second["prompt"])

        msg["history"].append({"role": "分析员", "step": "analyze", "ok": True,
                               "result": {"artifacts": {"analysis": "用双样本 t 检验"}}})
        end = workflow.decide(msg, d)
        self.assertTrue(end["done"]["ok"])

    def test_entry_does_not_take_a_line_from_arguments_or_input(self):
        msg = {"request": "r", "history": [], "definition": SAMPLE}
        out = run_entry(msg)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(json.loads(out.stdout)["next"]["role"], workflow.IMPLEMENTER)
        out = run_entry({"request": "r", "history": []}, "--definition", "x.json")
        self.assertEqual(out.returncode, 2)
        self.assertEqual(out.stdout, "")
        out = run_entry({"request": "r", "history": []}, "--line", "default")
        self.assertEqual(out.returncode, 2)
        out = run_entry({"request": "r", "history": []}, "--domain", "x")
        self.assertEqual(out.returncode, 2)

    def test_node_incomplete_artifacts_do_not_advance(self):
        d = definition.parse(SAMPLE)
        msg = {"request": "r", "history": [{"role": "设计员", "step": "design", "ok": True, "result": {}}]}
        got = workflow.decide(msg, d)["next"]
        self.assertEqual(got["role"], "设计员")
        self.assertTrue(got["continue"])

    def test_requests_inside_a_node_still_work(self):
        d = definition.parse(SAMPLE)
        msg = {"request": "r", "history": [{"role": "设计员", "step": "design", "ok": True,
               "result": {"skill": "tdd", "args": "x", "artifacts": {"design": "d"}}}]}
        got = workflow.decide(msg, d)["next"]
        self.assertEqual((got["role"], got["step"]), ("设计员", "skill:tdd"))

    def test_bad_definition_is_refused_by_parse_and_by_the_entry(self):
        with self.assertRaises(definition.DefinitionError) as cm:
            definition.parse(defn(node("a", needs=["a"])))
        self.assertIn("有环", str(cm.exception))
        with self.assertRaises(definition.DefinitionError):
            definition.parse({"nodes": []})
        # 输入里带的 definition 不再生效：照默认 Line 走
        out = run_entry({"request": "r", "history": [], "definition": {"nodes": []}})
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(json.loads(out.stdout)["next"]["role"], workflow.IMPLEMENTER)


class UnsupportedFieldsFailLoudly(unittest.TestCase):
    def test_definition_with_roles_file_runs_through_decide(self):
        # 定义里节点没写 brief 时，同目录角色文件按 role 取提示词（definition.check_roles_wired）
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "x.json").write_text(json.dumps(defn(node("a"))), encoding="utf-8")
            (Path(d) / "x.roles.json").write_text(
                json.dumps({"roles": [{"name": "甲", "prompt": "你是甲。"}]}), encoding="utf-8")
            defn_loaded = definition.load(str(Path(d) / "x.json"))
            definition.check_roles_wired(defn_loaded, str(Path(d) / "x.json"))
        got = workflow.decide({"request": "r", "history": []}, defn_loaded)["next"]
        self.assertEqual(got["role"], "甲")
        self.assertIn("你是甲。", got["prompt"])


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
