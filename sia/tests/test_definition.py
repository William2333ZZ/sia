"""编排方案定义（#64）：读取校验、默认定义推出下一步、Line 包里的定义经 workflow.decide 跑通。"""

import json
import re
import subprocess
import sys
import unittest
from pathlib import Path

from sia import definition, workflow
from sia.tests.test_line_package import run_line
from sia.han import CJK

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
        self.rejects(defn(node("a"), node("a")), 'two nodes with the id "a"')
        self.rejects(defn({"id": "a", "kind": "script", "role": "甲"}), "kind")
        self.rejects(defn({"id": "a", "kind": "agent"}), "role")
        self.rejects(defn(node("a", needs=["b"])), 'needs "b", which is not a node')
        self.rejects(defn(node("a", needs=["b"]), node("b", needs=["a"])), "form a cycle")
        self.rejects(defn(node("a", needs=["a"])), "form a cycle")
        self.rejects({"nodes": []}, "nodes")
        self.rejects(defn(node("a", args=["x"])), "unknown fields")

    def test_gates_only_take_known_ops_with_exactly_their_params(self):
        gate = {"id": "g", "kind": "gate", "role": "甲"}
        definition.parse(defn(node("a"), {**gate, "needs": ["a"], "op": "review_copy"}))
        for op in ("submit_spec", "amend", ""):
            self.rejects(defn(node("a"), {**gate, "needs": ["a"], "op": op}), "not supported")
        self.rejects(defn({**gate, "op": "review_copy", "args": {"x": 1}}), "unknown fields")
        self.rejects(defn(node("a"), {**gate, "needs": ["a"], "op": "open_pr"}), "must be exactly")
        self.rejects(defn(node("a"), {**gate, "needs": ["a"], "op": "review_copy", "params": {"x": "a.p"}}), "must be exactly")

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
        obj = {"nodes": [
            {"id": "design", "kind": "agent", "role": "designer", "produces": ["design"]},
            {"id": "analyze", "kind": "agent", "role": "analyst", "needs": ["design"], "produces": ["analysis"]}]}
        first = run_line(obj, request="Compare two teaching methods")["next"]
        self.assertEqual((first["role"], first["step"], first["continue"]), ("implementer", "design", False))
        self.assertIn("Compare two teaching methods", first["prompt"])

        h = [{"role": "implementer", "step": "design", "ok": True,
              "result": {"artifacts": {"design": "double-blind, 30 per group"}}}]
        second = run_line(obj, *h, request="Compare two teaching methods")["next"]
        self.assertEqual((second["role"], second["step"], second["continue"]), ("implementer", "analyze", False))
        self.assertIn("Compare two teaching methods", second["prompt"])
        self.assertIn("double-blind, 30 per group", second["prompt"])

        h.append({"role": "implementer", "step": "analyze", "ok": True,
                  "result": {"artifacts": {"analysis": "two-sample t-test"}}})
        end = run_line(obj, *h, request="Compare two teaching methods")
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
        obj = {"nodes": [
            {"id": "design", "kind": "agent", "role": "designer", "produces": ["design"]},
            {"id": "analyze", "kind": "agent", "role": "analyst", "needs": ["design"], "produces": ["analysis"]}]}
        got = run_line(obj, {"role": "implementer", "step": "design", "ok": True, "result": {}})["next"]
        self.assertEqual(got["role"], "implementer")
        self.assertTrue(got["continue"])

    def test_requests_inside_a_node_still_work(self):
        obj = {"nodes": [
            {"id": "design", "kind": "agent", "role": "designer", "produces": ["design"]},
            {"id": "analyze", "kind": "agent", "role": "analyst", "needs": ["design"], "produces": ["analysis"]}]}
        got = run_line(obj, {"role": "implementer", "step": "design", "ok": True,
                             "result": {"skill": "tdd", "args": "x", "artifacts": {"design": "d"}}})["next"]
        self.assertEqual((got["role"], got["step"]), ("implementer", "skill-tdd"))

    def test_bad_definition_is_refused_by_parse_and_by_the_entry(self):
        with self.assertRaises(definition.DefinitionError) as cm:
            definition.parse(defn(node("a", needs=["a"])))
        self.assertIn("form a cycle", str(cm.exception))
        with self.assertRaises(definition.DefinitionError):
            definition.parse({"nodes": []})
        # a definition in the input has no effect: it runs the default Line
        out = run_entry({"request": "r", "history": [], "definition": {"nodes": []}})
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(json.loads(out.stdout)["next"]["role"], workflow.IMPLEMENTER)


class UnsupportedFieldsFailLoudly(unittest.TestCase):
    def test_definition_with_roles_file_runs_through_decide(self):
        # when a node has no brief, the role file in the same folder gives the prompt by role (definition.check_roles_wired)
        obj = {"nodes": [{"id": "a", "kind": "agent", "role": "writer"}]}
        got = run_line(obj, roles={"writer": "You are the writer."})["next"]
        self.assertEqual(got["role"], "implementer")
        self.assertIn("You are the writer.", got["prompt"])


class BadNodeStopsParse(unittest.TestCase):
    """依赖坏节点的下游节点：parse 仍拒绝，报的是这份定义里确实有的一处问题。"""

    def refusal(self, obj):
        with self.assertRaises(definition.DefinitionError) as cm:
            definition.parse(obj)
        return str(cm.exception)

    def test_unknown_station_in_one_node_is_reported(self):
        d = {"name": "t", "nodes": [
            {"id": "work", "kind": "agent", "station": "nope", "produces": ["work_product"]},
            {"id": "rev", "kind": "agent", "station": "review", "needs": ["work"], "produces": ["verdict"],
             "reject_to": "zzz", "max_reworks": 2}], "after": ["check"]}
        self.assertIn("not in the station library", self.refusal(d))

    def test_missing_needs_target_is_reported(self):
        self.assertIn("which is not a node", self.refusal(defn(node("a"), node("b", needs=["ghost"], reject_to="b", max_reworks=1))))

    def test_gate_with_missing_needs_target_is_reported(self):
        gate = {"id": "g", "kind": "gate", "role": "甲", "op": "open_pr", "needs": ["ghost"],
                "params": {"title": "nowhere.t", "body": "a.p"}}
        self.assertIn("which is not a node", self.refusal(defn(node("a", produces=["p"]), gate)))

    def test_bad_node_field_is_reported(self):
        bad = node("bad", max_reworks="x")
        self.assertIn("max_reworks", self.refusal(defn(bad, node("b", needs=["ghost"], reject_to="bad", max_reworks=1))))
        gate = {"id": "g", "kind": "gate", "role": "甲", "op": "open_pr", "needs": ["ghost"],
                "params": {"title": "bad.t", "body": "bad.p"}}
        self.assertIn("max_reworks", self.refusal(defn(bad, gate)))

    def test_upstream_dependent_checks_still_skipped_for_tainted_node(self):
        gate = {"id": "g", "kind": "gate", "role": "甲", "op": "open_pr", "needs": ["ghost"],
                "params": {"title": "other.t", "body": "other.p"}}
        msg = self.refusal(defn(node("other", produces=["t", "p"]), node("c"),
                                 node("b", needs=["ghost"], reject_to="c", max_reworks=1), gate))
        self.assertIn("which is not a node", msg)

    def test_station_checks_skipped_for_tainted_node_but_reported_when_upstream_is_fine(self):
        def refusal_for(extra_needs):
            return self.refusal(defn(
                node("x", station="implement", produces=["work_product"]),
                node("w", station="review", needs=["x"], produces=["work_product", "verdict"]),
                node("r", station="review", needs=["w"] + extra_needs, produces=["work_product", "verdict"]),
                node("io", station="review", needs=extra_needs)))
        self.assertIn("cannot review what the same station made", refusal_for([]))
        self.assertIn("which is not a node", refusal_for(["ghost"]))

    def test_review_station_cannot_review_its_own_station(self):
        msg = self.refusal(defn(
            node("x", station="implement", produces=["work_product"]),
            node("w", station="review", needs=["x"], produces=["work_product", "verdict"]),
            node("r", station="review", needs=["w"], produces=["work_product", "verdict"])))
        self.assertIn("cannot review what the same station made", msg)


class FormatDoc(unittest.TestCase):
    """Order #1273: the format text at the top of sia/definition.py is plain English and names every field."""

    def test_definition_file_has_no_chinese_except_the_remark_key(self):
        text = Path(definition.__file__).read_text(encoding="utf-8")
        self.assertEqual(set(CJK.findall(text)), set("说明"),
                         "sia/definition.py contains Chinese characters other than the key 说明")
        self.assertIsNone(CJK.search(text.replace("说明", "")),
                          "sia/definition.py contains Chinese outside the key 说明")
        self.assertIn("说明", definition.TOP_KEYS)

    def test_format_doc_names_every_field_of_both_tables(self):
        doc = definition.__doc__ or ""
        fields = [k for k in definition.TOP_KEYS if k != "说明"]
        for kind, names in definition._FIELDS.items():
            fields += [f for f in names if f != "说明"]
        for field in fields:
            with self.subTest(field=field):
                self.assertRegex(doc, rf"(?<![A-Za-z0-9_]){re.escape(field)}(?![A-Za-z0-9_])",
                                 f"the format text does not name the field {field!r}")

    def test_format_doc_is_short_and_its_lines_fit(self):
        doc = definition.__doc__ or ""
        self.assertTrue(doc.strip(), "the format text is empty")
        self.assertLessEqual(len(doc.split()), 750, "the format text is longer than 750 words")
        long_lines = [line for line in doc.splitlines() if len(line) > 125]
        self.assertEqual(long_lines, [], "the format text has a line longer than 125 characters")


if __name__ == "__main__":
    unittest.main()
