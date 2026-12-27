"""从 Orca / LoopForge 拷进来改写的代码（工作项 #85）的检查。来源表在 docs/research/orca-loopforge-absorption.md。

测试用例大多改写自对方的测试：LoopForge workflow_reject_test.go（退回目标）、workflow_validate_split_test.go（校验）。
"""

import unittest
from pathlib import Path

from sia import definition, role

ROOT = Path(__file__).resolve().parents[2]
DEFS = ROOT / "sia" / "definitions"


def n(id, needs=(), **kw):
    return {"id": id, "kind": "agent", "role": "甲", "needs": list(needs), **kw}


class RejectTarget(unittest.TestCase):
    def rejects(self, nodes, fragment):
        with self.assertRaises(definition.DefinitionError) as cm:
            definition.parse({"nodes": nodes})
        self.assertIn(fragment, str(cm.exception))

    def chain(self, target):  # a -> g -> b，旁路 x
        return [n("a"), n("g", ["a"]), n("b", ["g"], reject_to=target, max_reworks=2), n("x")]

    def test_strict_ancestor_is_accepted(self):
        d = definition.parse({"nodes": self.chain("a")})
        b = next(x for x in d.nodes if x.id == "b")
        self.assertEqual((b.reject_to, b.max_reworks), ("a", 2))
        definition.parse({"nodes": self.chain("g")})

    def test_non_ancestors_are_rejected(self):
        self.rejects(self.chain("b"), "sends an issue back to itself")
        self.rejects(self.chain("x"), "which is no node before it")
        self.rejects(self.chain("ghost"), "which is no node before it")
        self.rejects([n("a", reject_to="b", max_reworks=1), n("b", ["a"])], "which is no node before it")  # 下游也不行

    def test_diamond_may_reject_to_the_source(self):
        definition.parse({"nodes": [n("s"), n("l", ["s"]), n("r", ["s"]),
                                    n("j", ["l", "r"], reject_to="s", max_reworks=1)]})

    def test_reject_to_needs_max_reworks_of_at_least_one(self):
        self.rejects([n("a"), n("b", ["a"], reject_to="a")], 'sets "reject_to" without "max_reworks"')
        self.rejects([n("a"), n("b", ["a"], reject_to="a", max_reworks=0)], 'sets "reject_to" without "max_reworks"')

    def test_field_shapes(self):
        self.rejects([n("a"), n("b", ["a"], max_reworks=1)], 'without "reject_to"')
        self.rejects([n("a"), n("b", ["a"], reject_to="a", max_reworks=-1)], "max_reworks")
        self.rejects([n("a"), n("b", ["a"], reject_to="a", max_reworks=True)], "max_reworks")
        self.rejects([n("a", produces=["x", "x"])], "lists the same artifact twice")
        self.rejects([{"id": "g", "kind": "gate", "role": "甲", "op": "review_copy", "reject_to": "g"}], "unknown fields")


class ShippedRoles(unittest.TestCase):
    def test_roles_file_flow_and_roles_agree(self):
        obj = {"name": "角色样例", "nodes": [
            {"id": "design", "kind": "agent", "role": "方案设计", "produces": ["design"]}]}
        d = definition.parse(obj)
        roles = role.parse({"roles": [{"name": "方案设计", "prompt": "x", "artifacts": ["design"]}]})
        self.assertEqual(role.missing_roles(d, roles), [])
        for node in d.nodes:  # 角色期望的产物和节点声明的产物一致
            self.assertEqual(tuple(roles[node.role].artifacts), node.produces, node.id)

    def test_missing_role_is_reported(self):
        obj = {"name": "角色样例", "nodes": [
            {"id": "a", "kind": "agent", "role": "需求定型"},
            {"id": "b", "kind": "agent", "role": "方案设计", "needs": ["a"]},
            {"id": "c", "kind": "agent", "role": "独立评审", "needs": ["b"]}]}
        d = definition.parse(obj)
        roles = role.parse({"roles": [{"name": "需求定型", "prompt": "x"}]})
        self.assertEqual(role.missing_roles(d, roles), sorted(["独立评审", "方案设计"]))


class RoleFormat(unittest.TestCase):
    def rejects(self, obj, fragment):
        with self.assertRaises(role.RoleError) as cm:
            role.parse(obj)
        self.assertIn(fragment, str(cm.exception))

    def test_bad_roles(self):
        self.rejects({"roles": []}, "roles")
        self.rejects({"roles": [{"prompt": "x"}]}, "missing its name")
        self.rejects({"roles": [{"name": "甲"}]}, "missing its prompt")
        self.rejects({"roles": [{"name": "甲", "prompt": " "}]}, "missing its prompt")
        self.rejects({"roles": [{"name": "甲", "prompt": "x"}, {"name": "甲", "prompt": "y"}]}, "two roles named")
        self.rejects({"roles": [{"name": "甲", "prompt": "x", "model": "m"}]}, "unknown fields")
        self.rejects({"roles": [{"name": "甲", "prompt": "x", "skills": "tdd"}]}, "skills")

    def test_good_role(self):
        r = role.parse({"roles": [{"name": "甲", "prompt": "x", "skills": ["tdd"], "artifacts": ["a"]}]})["甲"]
        self.assertEqual((r.skills, r.artifacts, r.description), (("tdd",), ("a",), ""))


if __name__ == "__main__":
    unittest.main()
