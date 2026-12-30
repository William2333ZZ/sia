"""#190: Station requirements have two layers (generic on the Station, added on the Line); #185, #188 edges."""

import json
import tempfile
import unittest
from pathlib import Path

from sia import definition, role, station, workflow

SPECIFIC = ("followups", "amend", "复审", "会让结果出错")
LIB = station.default_library()


def specific_in(text):
    return [w for w in SPECIFIC if w in text]


class TwoLayers(unittest.TestCase):
    def test_station_definitions_hold_only_the_generic_layer(self):
        for name in ("review", "implement"):
            text = " ".join(LIB[name].criteria) + LIB[name].purpose
            self.assertEqual(specific_in(text), [], name)

    def test_other_line_prompt_has_no_default_specific_text(self):
        other = definition.parse({"name": "别的", "nodes": [
            {"id": "a", "kind": "agent", "station": "implement", "produces": ["work_product"]},
            {"id": "b", "kind": "agent", "station": "review", "needs": ["a"], "produces": ["review"]}]})
        node = next(n for n in other.nodes if n.station == "review")
        p = workflow._enter(other, node, None, "需求", [], {})["next"]["prompt"]
        self.assertIn("Each acceptance criterion is met", p)
        self.assertEqual(specific_in(p), [])

    def test_line_additions_reach_the_prompt_of_other_lines(self):
        obj = {"name": "x", "nodes": [{"id": "a", "kind": "agent", "station": "requirement-clarify",
                                       "criteria": ["只对这条 Line 成立的话"]}]}
        d = definition.parse(obj)
        p = workflow._enter(d, d.nodes[0], None, "需求", [], {})["next"]["prompt"]
        self.assertIn("只对这条 Line 成立的话", p)
        self.assertIn("The goal, what is part of it and what is not are clear", p)

    def test_default_line_agents_prompt_is_not_extended(self):
        d = workflow.DEFAULT_DEFINITION
        p = workflow._enter(d, d.nodes[0], None, "r", [], {})["next"]["prompt"]
        self.assertNotIn("What this station has to meet:", p)

    def test_errors_are_clear(self):
        for node, frag in (
                ({"id": "a", "kind": "agent", "role": "r", "criteria": ["x"]}, "names no station"),
                ({"id": "a", "kind": "agent", "station": "不存在", "criteria": ["x"]}, "not in the station library"),
                ({"id": "a", "kind": "agent", "station": "implement", "criteria": "x"}, '"criteria" to be'),
                ({"id": "a", "kind": "agent", "station": "implement", "criteria": [""]}, '"criteria" to be'),
                ({"id": "a", "kind": "gate", "role": "r", "op": "review_copy", "criteria": ["x"]}, "unknown fields")):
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


if __name__ == "__main__":
    unittest.main()
