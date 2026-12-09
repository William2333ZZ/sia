"""`sia lines check` / `sia lines new` 和 docs/line-designer.md 的检查（工作项 #204）。"""

import json
import os
import re
import tempfile
import unittest
from pathlib import Path

from sia import linedesign, lines
from sia.tests.test_commands import TOP, run_entry

GOOD = {"name": "t", "purpose": "试",
        "nodes": [{"id": "work", "kind": "agent", "station": "implement", "produces": ["work_product"]},
                  {"id": "rev", "kind": "agent", "station": "review", "needs": ["work"], "produces": ["verdict"],
                   "reject_to": "work", "max_reworks": 2}],
        "after": ["check"]}


def variant(**changes):
    d = json.loads(json.dumps(GOOD))
    for k, v in changes.items():
        d[k] = v
    return d


def node(d, i, **kw):
    d["nodes"][i].update(kw)
    return d


def run_check(obj, name="x.json", roles=None):
    with tempfile.TemporaryDirectory() as t:
        p = Path(t) / name
        p.write_text(obj if isinstance(obj, str) else json.dumps(obj, ensure_ascii=False), encoding="utf-8")
        if roles is not None:
            (Path(t) / (p.stem + ".roles.json")).write_text(roles, encoding="utf-8")
        return linedesign.check(str(p))


class CheckGood(unittest.TestCase):
    def test_good_definition_is_explained_like_sia_lines(self):
        text, code = run_check(GOOD)
        self.assertEqual(code, 0, text)
        self.assertIn("能用", text)
        for s in ("第 1 站：implement", "第 2 站：review", "第 3 站：check", "最多退 2 次"):
            self.assertIn(s, text)

    def test_existing_lines(self):
        d = TOP / "sia" / "definitions"
        for name in ("experiment-analysis", "intake-order"):
            text, code = linedesign.check(str(d / f"{name}.json"))
            with self.subTest(name):
                self.assertEqual(code, 0, text)
        # product-delivery 有角色文件而节点没写 brief：运行时确实会拒绝，check 照实说
        text, code = linedesign.check(str(d / "product-delivery.json"))
        self.assertEqual(code, 1)
        self.assertIn("没写 brief", text)
        self.assertIn("怎么改", text)


class CheckBad(unittest.TestCase):
    def assertProblem(self, obj, *words, **kw):
        text, code = run_check(obj, **kw)
        self.assertEqual(code, 1, text)
        self.assertIn("不能用", text)
        self.assertIn("怎么改", text)
        for w in words:
            self.assertIn(w, text)
        return text

    def test_unknown_station_with_suggestion(self):
        d = node(variant(), 1, station="reviw")
        self.assertProblem(d, "第 2 站", "rev", "reviw", "库里没有", "相近的有 review")

    def test_reject_to_without_max_reworks(self):
        d = variant()
        del d["nodes"][1]["max_reworks"]
        self.assertProblem(d, "第 2 站", "写了退回目标但没写最多退几次", "max_reworks")

    def test_max_reworks_without_reject_to(self):
        d = variant()
        del d["nodes"][1]["reject_to"]
        self.assertProblem(d, "第 2 站", "没写退回到哪一站", "reject_to")

    def test_input_not_produced_upstream(self):
        d = node(variant(), 0, station="review")  # review 要 work_product，第一站只有“需求”
        self.assertProblem(d, "第 1 站", "需要“成果”", "上游没有哪一站交出它", "implement")

    def test_missing_requirement_names_the_kind(self):
        d = {"name": "t", "nodes": [{"id": "a", "kind": "agent", "station": "implement", "produces": ["work_product"]},
                                    {"id": "b", "kind": "agent", "station": "solution-design", "needs": ["a"]}]}
        self.assertProblem(d, "第 2 站", "需要“需求定稿”", "上游没有哪一站交出它", "requirement-clarify")

    def test_reject_target_not_upstream(self):
        d = node(variant(), 1, reject_to="ghost")
        self.assertProblem(d, "第 2 站", "退回目标“ghost”不存在")
        d = node(variant(), 1, reject_to="rev")
        self.assertProblem(d, "退回目标是它自己")

    def test_reject_target_not_in_upstream(self):
        d = variant()
        d["nodes"].append({"id": "other", "kind": "agent", "station": "implement", "produces": ["work_product"]})
        node(d, 1, needs=["work"], reject_to="other")
        self.assertProblem(d, "不在它的上游")

    def test_needs_missing_node_and_cycle(self):
        self.assertProblem(node(variant(), 1, needs=["nowhere"]), "依赖的“nowhere”不存在")
        d = node(node(variant(), 0, needs=["rev"]), 1, reject_to="")
        del d["nodes"][1]["reject_to"], d["nodes"][1]["max_reworks"]
        self.assertProblem(d, "依赖绕成了圈", "work", "rev")

    def test_criteria_without_station(self):
        d = {"name": "t", "nodes": [{"id": "a", "kind": "agent", "role": "r", "criteria": ["x"]}]}
        self.assertProblem(d, "第 1 站", "criteria", "没引用 Station")

    def test_after_problems(self):
        self.assertProblem(variant(after=["chek"]), "after 里的“chek”", "相近的有 check")
        self.assertProblem(variant(after=["implement"]), "after 里的“implement”", "不是内核做的站")
        self.assertProblem(variant(after=["install"]), "内核第 1 站", "需要“检查报告”", "check")

    def test_review_reject_on_non_review_station(self):
        d = node(variant(), 0, reject_to="rev", max_reworks=1)
        self.assertProblem(d, "第 1 站", "不是审查站")

    def test_reviewer_reviews_same_station(self):
        d = {"name": "t", "nodes": [{"id": "a", "kind": "agent", "station": "review"}]}
        # review 需要成果，第一站没有；换成：implement 之后接 implement 再审不构成，直接构造同站互审
        d = {"name": "t", "nodes": [{"id": "r1", "kind": "agent", "station": "implement", "produces": ["work_product"]},
                                    {"id": "r2", "kind": "agent", "station": "review", "needs": ["r1"]},
                                    {"id": "r3", "kind": "agent", "station": "review", "needs": ["r2"]}]}
        self.assertProblem(d, "第 3 站", "审同一个 Station")

    def test_unknown_field_and_kind(self):
        self.assertProblem(node(variant(), 0, color="red"), "不认识的字段", "color")
        self.assertProblem(node(variant(), 0, kind="robot"), "kind", "robot")

    def test_duplicate_id(self):
        d = node(variant(), 1, id="work")
        self.assertProblem(d, "同一个 id", "work")

    def test_all_problems_listed_not_just_first(self):
        d = node(node(variant(), 1, station="reviw"), 0, color=1)
        text = self.assertProblem(d)
        self.assertIn("2 个问题", text)

    def test_wrapup_node_not_a_string_is_reported_not_crash(self):
        for bad in (["work"], {"id": "work"}, 3, None):
            d = variant(wrapup={"node": bad})
            text = self.assertProblem(d, "wrapup", "智能体节点的 id")
            self.assertNotIn("整份定义", text)
        d = variant(wrapup={"node": "work", "requests": [["skill"]]})
        self.assertProblem(d, "wrapup", "requests")

    def test_gate_op_unhashable_does_not_crash(self):
        d = variant(after=[])
        d["nodes"].append({"id": "g", "kind": "gate", "role": "x", "needs": ["rev"], "op": ["open_pr"]})
        self.assertProblem(d, "闸门操作", "op")

    def test_parse_errors_never_fall_into_the_generic_bucket(self):
        # 每条 parse 规则都带位置和改法：check 的输出里不再出现“整份定义：节点 …”
        cases = [
            node(variant(), 0, brief=3),
            node(variant(), 0, produces=["a", "a"]),
            variant(name=3),
            variant(purpose=3),
            node(variant(), 0, id=None),
            node(variant(), 0, kind="gate", op="open_pr", params=[1]),
            node(variant(), 0, kind="gate", op="open_pr", params={"title": "x"}),
            node(variant(), 0, kind="gate", op="review_copy", params={"a": "b.c"}),
            variant(wrapup=[1]),
            variant(wrapup={"node": "work", "role": 3}),
            variant(wrapup={"node": "work", "skills": [1]}),
            variant(wrapup={"node": "work", "skills": ["nope"]}),
            node(variant(), 0, station=3),
            node(variant(), 0, needs="x"),
        ]
        for d in cases:
            text, code = run_check(d)
            self.assertEqual(code, 1, text)
            self.assertNotRegex(text, r"整份定义：节点")
            self.assertNotIn("照这句话改", text)

    def test_every_definition_error_carries_where_and_fix(self):
        from sia import definition
        for d in (node(variant(), 0, brief=3), variant(name=3), variant(wrapup={"node": ["work"]}),
                  node(variant(), 0, max_reworks=-1)):
            with self.assertRaises(definition.DefinitionError) as cm:
                definition.parse(d)
            self.assertTrue((cm.exception.where or cm.exception.node) and cm.exception.fix, str(cm.exception))

    def test_not_json_and_missing_file(self):
        text, code = run_check("{oops")
        self.assertEqual(code, 1)
        self.assertIn("不是合法的 JSON", text)
        text, code = linedesign.check("/no/such/file.json")
        self.assertEqual(code, 2)
        self.assertIn("找不到", text)

    def test_wrong_shape(self):
        self.assertProblem([1, 2], "nodes")
        self.assertProblem({"nodes": [3]}, "不是一个对象")

    def test_roles_file_problems(self):
        text = self.assertProblem(GOOD, "角色文件", roles="{bad")
        self.assertIn("x.roles.json", text)
        d = node(variant(), 0, role="ghost")
        roles = json.dumps({"roles": [{"name": "real", "prompt": "p"}]})
        self.assertProblem(d, "第 1 站（work", "role 写的“ghost”", "real", roles=roles)

    def test_parse_rejection_not_caught_by_own_checks_is_still_reported(self):
        d = variant(purpose=5)  # 自己的检查没覆盖的问题：parse 的话原样当一条问题报，不会误报“能用”
        self.assertProblem(d, "purpose")

    def test_check_is_read_only(self):
        with tempfile.TemporaryDirectory() as t:
            p = Path(t) / "a.json"
            p.write_text(json.dumps(GOOD), encoding="utf-8")
            before = sorted(os.listdir(t))
            linedesign.check(str(p))
            self.assertEqual(sorted(os.listdir(t)), before)


class New(unittest.TestCase):
    def test_new_file_passes_check_and_has_notes(self):
        with tempfile.TemporaryDirectory() as t:
            text, code = linedesign.new("my-line", t)
            self.assertEqual(code, 0, text)
            p = Path(t) / "my-line.json"
            obj = json.loads(p.read_text(encoding="utf-8"))
            self.assertTrue(obj["说明"])
            out, code = linedesign.check(str(p))
            self.assertEqual(code, 0, out)
            self.assertIn("my-line", out)

    def test_new_does_not_overwrite_and_rejects_bad_names(self):
        with tempfile.TemporaryDirectory() as t:
            linedesign.new("a", t)
            before = (Path(t) / "a.json").read_text(encoding="utf-8")
            text, code = linedesign.new("a", t)
            self.assertEqual(code, 1)
            self.assertIn("已经存在", text)
            self.assertEqual((Path(t) / "a.json").read_text(encoding="utf-8"), before)
            for bad in ("", "../x", "a/b", "a.json", "a.roles", ".hidden"):
                self.assertEqual(linedesign.new(bad, t)[1], 2, bad)
            self.assertEqual(sorted(os.listdir(t)), ["a.json"])

    def test_default_lines_and_definitions_dir_untouched(self):
        before = sorted(p.name for p in lines.DEFINITIONS_DIR.iterdir())
        with tempfile.TemporaryDirectory() as t:
            linedesign.new("z", t)
        self.assertEqual(sorted(p.name for p in lines.DEFINITIONS_DIR.iterdir()), before)


class ThroughEntry(unittest.TestCase):
    def test_check_and_new_via_command(self):
        with tempfile.TemporaryDirectory() as t:
            cwd = os.getcwd()
            os.chdir(t)
            try:
                r = run_entry("lines", "new", "demo")
                self.assertEqual(r.returncode, 0, r.stderr)
                r = run_entry("lines", "check", "demo.json")
                self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
                self.assertIn("能用", r.stdout)
                Path("bad.json").write_text(json.dumps(node(variant(), 1, station="reviw")), encoding="utf-8")
                r = run_entry("lines", "check", "bad.json")
                self.assertEqual(r.returncode, 1)
                self.assertIn("相近的有 review", r.stdout)
                self.assertEqual(run_entry("lines", "check").returncode, 2)
            finally:
                os.chdir(cwd)


class Doc(unittest.TestCase):
    """docs/line-designer.md 里每个 ```json 块都是一份完整的定义，必须能通过 check（需要时配着角色文件）。"""
    DOC = TOP / "docs" / "line-designer.md"

    def blocks(self):
        return re.findall(r"```json\n(.*?)```", self.DOC.read_text(encoding="utf-8"), re.S)

    def test_doc_exists_with_examples(self):
        self.assertGreaterEqual(len(self.blocks()), 2)

    def test_every_json_example_passes_check(self):
        for i, b in enumerate(self.blocks(), 1):
            with self.subTest(example=i):
                text, code = run_check(b)
                self.assertEqual(code, 0, text)

    def test_doc_mentions_the_tools(self):
        doc = self.DOC.read_text(encoding="utf-8")
        for w in ("sia lines check", "sia lines new", "Station", "退回", "criteria"):
            self.assertIn(w, doc)


class ParseFallbackIsLocated(unittest.TestCase):
    """parse 才拒绝的问题：check 也要说哪一站（或哪个位置）、什么问题、怎么改（#217）。"""

    def assertLocated(self, obj, where, what, fix):
        text, code = run_check(obj)
        self.assertEqual(code, 1, text)
        self.assertNotIn("整份定义", text)
        self.assertIn(where, text)
        self.assertIn(what, text)
        self.assertIn("怎么改：" + fix, text)

    def test_gate_with_wrong_op(self):
        d = variant()
        d["nodes"].insert(1, {"id": "g1", "kind": "gate", "needs": ["work"], "op": "open_prr", "role": "甲"})
        d["nodes"][2]["needs"] = ["g1"]
        self.assertLocated(d, "闸门（g1）", "闸门操作", "把 op 改成")
        text, _ = run_check(d)
        self.assertNotIn("缺 role", text)
        self.assertIn("open_pr", text)

    def test_gate_with_wrong_op_and_no_role_still_blames_op(self):
        d = variant()
        d["nodes"].insert(1, {"id": "g1", "kind": "gate", "needs": ["work"], "op": "oops"})
        d["nodes"][2]["needs"] = ["g1"]
        text, code = run_check(d)
        self.assertEqual(code, 1)
        self.assertIn("闸门操作", text)
        self.assertNotIn("缺 role", text)

    def test_duplicate_produces(self):
        d = node(variant(), 0, produces=["work_product", "work_product"])
        self.assertLocated(d, "第 1 站（work", "重复的产物名", "produces 里每个名字只留一个")

    def test_bad_wrapup(self):
        d = variant(wrapup={"node": "nope"})
        self.assertLocated(d, "wrapup", "必须是一个智能体节点", "把 wrapup 的 node 改成")
        text, _ = run_check(d)
        self.assertIn("work", text)

    def test_bad_wrapup_requests(self):
        self.assertLocated(variant(wrapup={"node": "work", "requests": ["x"]}), "wrapup", "requests", "requests 写成列表")


class TopLevelKeyTypo(unittest.TestCase):
    def test_runtime_parse_rejects_unknown_top_key(self):
        from sia import definition
        with self.assertRaises(definition.DefinitionError) as c:
            definition.parse(variant(afterr=["check"]))
        self.assertIn("afterr", str(c.exception))
        self.assertEqual(c.exception.where, "最外层")
        definition.parse(variant(**{"说明": ["x"]}))

    def test_same_node_reports_review_same_station_with_self_reject(self):
        d = {"name": "t", "nodes": [{"id": "a", "kind": "agent", "station": "review",
                                     "reject_to": "a", "max_reworks": 1}]}
        text, _ = run_check(d)
        self.assertIn("退回目标是它自己", text)
        self.assertIn("审同一个 Station", text)

    def test_duplicate_id_uses_station_label(self):
        text, _ = run_check(node(variant(), 1, id="work"))
        self.assertIn("第 1 站（work", text)
        self.assertNotIn("节点 work：", text)

    def test_unregistered_line_in_definitions_dir_is_reported(self):
        from sia import domain
        p = domain.DEFINITIONS_DIR / "zz-unregistered-test.json"
        p.write_text(json.dumps(GOOD), encoding="utf-8")
        try:
            text, code = linedesign.check(str(p))
        finally:
            p.unlink()
        self.assertEqual(code, 1, text)
        self.assertIn("还没有在任何领域里登记", text)
        self.assertIn("sia/domains/", text)
        text, code = linedesign.check(str(domain.DEFINITIONS_DIR / "product-delivery.json"))
        self.assertNotIn("登记", text)

    def test_typo_is_reported_not_usable(self):
        d = {"name": "t", "nodes": [{"id": "work", "kind": "agent", "station": "implement",
                                     "produces": ["work_product"]}], "afterr": ["check"]}
        text, code = run_check(d)
        self.assertEqual(code, 1, text)
        self.assertIn("现在不能用", text)
        self.assertIn("afterr", text)
        self.assertIn("应该是 after", text)
        self.assertIn("name、purpose、nodes、after、wrapup、deliverable、说明", text)

    def test_unrelated_key_says_delete(self):
        text, code = run_check(variant(zzzzzz=1))
        self.assertEqual(code, 1)
        self.assertIn("删掉它", text)

    def test_known_keys_and_starter_pass(self):
        text, code = run_check(variant(**{"说明": ["x"], "wrapup": {"node": "work"}}))
        self.assertEqual(code, 0, text)
        with tempfile.TemporaryDirectory() as t:
            linedesign.new("mine", t)
            text, code = linedesign.check(str(Path(t) / "mine.json"))
            self.assertEqual(code, 0, text)


if __name__ == "__main__":
    unittest.main()
