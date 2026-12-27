"""Station 库（#142）：四站各有定义，Line 引用它们并共用站；三条校验各有检查。"""

import json
import unittest
from pathlib import Path

from sia import definition, station, workflow
from sia.han import CJK

DEFS = Path(__file__).resolve().parents[1] / "definitions"


def st(name, inputs, outputs, **kw):
    base = {"name": name, "purpose": "p", "criteria": ["c"], "runner": "agent",
            "agents": [{"role": f"r-{name}", "skills": []}], "inputs": inputs, "outputs": outputs}
    return station.parse_station({**base, **kw})


def lib(*stations):
    return {s.name: s for s in stations}


def line(*nodes, **kw):
    return {"nodes": [{"kind": "agent", **n} for n in nodes], **kw}


class Library(unittest.TestCase):
    def test_the_four_stations_exist_with_all_four_parts(self):
        L = station.default_library()
        for name in ("implement", "review", "check", "install"):
            s = L[name]
            self.assertTrue(s.purpose and s.criteria and s.inputs and s.outputs, name)
        self.assertEqual((L["implement"].role, L["review"].role), (workflow.IMPLEMENTER, workflow.REVIEWER))
        self.assertTrue(L["review"].reviews)
        self.assertEqual((L["check"].runner, L["install"].runner), ("kernel", "kernel"))
        self.assertIn("python3", " ".join(L["check"].tools))

    def test_station_skills_match_role_skills(self):
        L = station.default_library()
        for name, role in (("implement", workflow.IMPLEMENTER), ("review", workflow.REVIEWER)):
            self.assertEqual(set(L[name].skills), set(workflow.ROLES[role].skills), name)

    def test_bad_station_files_are_rejected(self):
        ok = {"name": "x", "purpose": "p", "criteria": ["c"], "runner": "agent",
              "agents": [{"role": "r"}], "inputs": ["a"], "outputs": ["b"]}
        station.parse_station(ok)
        for bad, frag in (({**ok, "agents": []}, "exactly one agent"),
                          ({**ok, "agents": [{"role": "r"}, {"role": "s"}]}, "exactly one agent"),
                          ({**ok, "runner": "kernel"}, '"agents" must be empty'),
                          ({**ok, "criteria": []}, "criteria"),
                          ({**ok, "inputs": []}, "inputs"),
                          ({**ok, "extra": 1}, "unknown fields"),
                          ({**ok, "environment": {"net": []}}, "environment")):
            with self.assertRaises(station.StationError) as cm:
                station.parse_station(bad)
            self.assertIn(frag, str(cm.exception))

    def test_every_shipped_file_loads_and_names_match_files(self):
        for p in station.STATIONS_DIR.glob("*.json"):
            self.assertEqual(json.loads(p.read_text(encoding="utf-8"))["name"], p.stem)

    def test_no_shipped_station_file_holds_chinese_text(self):
        for p in sorted(station.STATIONS_DIR.iterdir()):
            if p.is_file():
                with self.subTest(file=p.name):
                    self.assertIsNone(CJK.search(p.read_text(encoding="utf-8")), p.name)


class Lines(unittest.TestCase):
    def test_default_line_references_the_four_stations_and_behaves_as_before(self):
        d = workflow.DEFAULT_DEFINITION
        self.assertEqual([(n.id, n.station) for n in d.nodes],
                         [("work", "implement"), ("review-copy", ""), ("review", "review")])
        self.assertEqual(d.after, ("check", "install"))
        self.assertEqual([n.role for n in d.nodes], [workflow.IMPLEMENTER, workflow.IMPLEMENTER, workflow.REVIEWER])

    def test_two_lines_share_a_station(self):
        pd = definition.parse({"name": "x", "nodes": [
            {"id": "clarify", "kind": "agent", "station": "requirement-clarify", "produces": ["requirement"]},
            {"id": "design", "kind": "agent", "station": "solution-design", "needs": ["clarify"], "produces": ["design"]},
            {"id": "review", "kind": "agent", "station": "review", "needs": ["design"], "produces": ["review"]}]})
        shared = {n.station for n in workflow.DEFAULT_DEFINITION.nodes} & {n.station for n in pd.nodes}
        self.assertIn("review", shared)
        self.assertTrue(all(n.station for n in pd.nodes))


class Validation(unittest.TestCase):
    def rejects(self, obj, frag, library):
        with self.assertRaises(definition.DefinitionError) as cm:
            definition.parse(obj, library)
        self.assertIn(frag, str(cm.exception))

    def test_adjacent_stations_must_match_in_and_out(self):
        L = lib(st("a", ["request"], ["x"]), st("b", ["y"], ["z"]), st("c", ["x"], ["z"]))
        self.rejects(line({"id": "1", "station": "a"}, {"id": "2", "station": "b", "needs": ["1"]}), "needs \"y\" as input", L)
        definition.parse(line({"id": "1", "station": "a"}, {"id": "2", "station": "c", "needs": ["1"]}), L)

    def test_first_station_may_only_need_the_request(self):
        L = lib(st("b", ["y"], ["z"]))
        self.rejects(line({"id": "1", "station": "b"}), "needs \"y\" as input", L)

    def test_after_stations_are_checked_too(self):
        L = lib(st("a", ["request"], ["x"]), st("k", ["q"], ["z"], runner="kernel", agents=[]))
        self.rejects(line({"id": "1", "station": "a"}, after=["k"]), "needs \"q\" as input", L)

    def test_unknown_station_is_rejected(self):
        self.rejects(line({"id": "1", "station": "nope"}), "not in the station library", {})
        self.rejects(line({"id": "1", "role": "r"}, after=["nope"]), "not in the station library", {})

    def test_review_station_cannot_review_its_own_station(self):
        L = lib(st("rv", ["request"], ["request"], reviews=True))
        self.rejects(line({"id": "1", "station": "rv"}, {"id": "2", "station": "rv", "needs": ["1"]}),
                     "cannot review what the same station made", L)
        definition.parse(line({"id": "1", "station": "a"}, {"id": "2", "station": "rv", "needs": ["1"]}),
                         lib(st("a", ["request"], ["x"]), st("rv", ["x"], ["x"], reviews=True)))

    def test_line_may_replace_the_station_role(self):
        d = definition.parse(line({"id": "1", "station": "a", "role": "别的"}), lib(st("a", ["request"], ["x"])))
        self.assertEqual(d.nodes[0].role, "别的")


class SharedStationDoesNotLeakIntoSiaFlow(unittest.TestCase):
    def test_other_line_review_is_not_routed_to_the_sia_verdict(self):
        d = definition.parse({"name": "方案", "nodes": [
            {"id": "clarify", "kind": "agent", "station": "requirement-clarify", "produces": ["requirement"],
             "role": "需求定型"},
            {"id": "design", "kind": "agent", "station": "solution-design", "needs": ["clarify"], "produces": ["design"],
             "role": "方案设计"},
            {"id": "review", "kind": "agent", "station": "review", "needs": ["design"], "produces": ["review"],
             "role": "独立评审"},
            {"id": "deliver", "kind": "agent", "station": "delivery-summary", "needs": ["review"],
             "produces": ["delivery"], "role": "交付汇总"}]})
        h = []
        for step, role, arts in (("clarify", "需求定型", {"requirement": "r"}), ("design", "方案设计", {"design": "d"}),
                                 ("review", "独立评审", {"review": "ok"})):
            h.append({"role": role, "step": step, "ok": True, "result": {"artifacts": arts}})
        out = workflow.decide({"request": "x", "history": h}, d)
        self.assertNotEqual(out["next"]["step"], "fix")  # 不被当作 SIA 把关方的不通过判定退给动手方
        self.assertEqual(out["next"]["step"], "deliver")  # 评审之后进入 deliver，进度没被清零

    def test_reused_review_station_without_role_is_not_the_sia_gate(self):
        d = definition.parse({"name": "x", "nodes": [
            {"id": "requirement-clarify", "kind": "agent", "station": "requirement-clarify"},
            {"id": "solution-design", "kind": "agent", "station": "solution-design", "role": "设计", "needs": ["requirement-clarify"]},
            {"id": "review", "kind": "agent", "station": "review", "needs": ["solution-design"]},
            {"id": "delivery-summary", "kind": "agent", "station": "delivery-summary", "needs": ["review"]}]})
        roles = {n.id: n.role for n in d.nodes}
        h = [{"role": roles[i], "step": i, "ok": True, "result": {"handoff": "review"}}
             for i in ("requirement-clarify", "solution-design", "review")]
        out = workflow.decide({"request": "x", "history": h}, d)
        self.assertEqual(out["next"]["step"], "delivery-summary")


if __name__ == "__main__":
    unittest.main()
