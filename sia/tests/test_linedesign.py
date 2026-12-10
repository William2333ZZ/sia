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
        files = sorted(p for p in d.glob("*.json") if not p.name.endswith(".roles.json"))
        self.assertTrue(files)
        for p in files:  # SIA 自带的每一条 Line 定义都必须通过 check（逐个跑）
            text, code = linedesign.check(str(p))
            with self.subTest(p.name):
                self.assertEqual(code, 0, text)

    def test_every_line_in_every_domain_passes_check(self):
        from sia import domain
        for dname, dom in domain.all_domains().items():
            for key, p in dom.lines().items():
                if p is None:
                    continue
                text, code = linedesign.check(str(p))
                with self.subTest(f"{dname}/{key}"):
                    self.assertEqual(code, 0, text)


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
        self.assertIn("第 1 站（work", text)  # 角色文件问题也指到具体哪几站
        d = node(variant(), 0, role="ghost")
        roles = json.dumps({"roles": [{"name": "real", "prompt": "p"}]})
        self.assertProblem(d, "角色文件", "ghost", roles=roles)  # 没写 brief：按角色文件取，缺角色运行时拒绝
        d["nodes"][0]["brief"] = "做实现"
        d["nodes"][1]["brief"] = "审查"
        text, code = run_check(d, roles=roles)  # 写了 brief 就以 brief 为准，role 不在角色文件里也能用
        self.assertEqual(code, 0, text)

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


class NotCheckedOnFailure(unittest.TestCase):
    def _run(self, text, side):
        with tempfile.TemporaryDirectory() as t:
            p = Path(t) / "x.json"
            p.write_text(text, encoding="utf-8")
            return linedesign._check(p, text, side=side)

    def test_failing_output_says_roles_and_registry_not_checked(self):
        for text in (json.dumps(variant(zzzzzz=1), ensure_ascii=False), "{oops"):
            out, code = self._run(text, False)
            self.assertEqual(code, 1)
            self.assertIn(linedesign.NOT_CHECKED, out)

    def test_side_true_failure_has_no_such_note(self):
        out, _ = self._run("{oops", True)
        self.assertNotIn(linedesign.NOT_CHECKED, out)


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
            # 像内核那样：new 写进 output_dir；check 的内容来自 data.files
            r = run_entry("lines", "new", "demo", data={"output_dir": t})
            self.assertEqual(r.returncode, 0, r.stderr)
            text = (Path(t) / "demo.json").read_text(encoding="utf-8")
            r = run_entry("lines", "check", "demo.json", data={"files": {"demo.json": {"path": "/x/demo.json", "text": text}}})
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertIn("能用", r.stdout)
            bad = json.dumps(node(variant(), 1, station="reviw"))
            r = run_entry("lines", "check", "bad.json", data={"files": {"bad.json": {"path": "/x/bad.json", "text": bad}}})
            self.assertEqual(r.returncode, 1)
            self.assertIn("相近的有 review", r.stdout)
            self.assertEqual(run_entry("lines", "check", data={}).returncode, 2)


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


class DeliverableAndRoles(unittest.TestCase):
    def test_valid_deliverable_passes(self):
        text, code = run_check(variant(deliverable="rev"))
        self.assertEqual(code, 0, text)

    def test_invalid_deliverable_reports_parse_message_only(self):
        text, code = run_check(variant(deliverable="work"))  # work 不是尾节点
        self.assertEqual(code, 1)
        self.assertIn("deliverable", text)
        self.assertIn("尾节点", text)
        self.assertNotIn("不是认识的键", text)

    def test_role_file_present_does_not_require_brief(self):
        roles = json.dumps({"roles": [{"name": "implementer", "prompt": "p"}, {"name": "reviewer", "prompt": "q"}]})
        text, code = run_check(GOOD, roles=roles)
        self.assertEqual(code, 0, text)



class SingleSourceOfRules(unittest.TestCase):
    """规则只在 definition 里写一处：check 不另写一套（#237）。"""

    BAD = [node(variant(), 1, station="reviw"), node(variant(), 0, color=1), node(variant(), 0, kind="robot"),
           node(variant(), 1, reject_to="ghost"), node(variant(), 1, needs=["nowhere"]), node(variant(), 0, station="review"),
           variant(after=["chek"]), variant(after=["install"]), variant(deliverable="work"), variant(purpose=1),
           variant(wrapup={"node": "nope"}), node(variant(), 0, produces=["a", "a"]), node(variant(), 1, id="work")]

    def test_check_and_parse_agree_on_usable(self):
        from sia import definition
        for d in [GOOD] + self.BAD:
            try:
                definition.parse(d)
                ok = True
            except definition.DefinitionError:
                ok = False
            _, code = run_check(d)
            with self.subTest(d):
                self.assertEqual(code == 0, ok)

    def test_check_has_no_rule_tables_of_its_own(self):
        src = (TOP / "sia" / "linedesign.py").read_text(encoding="utf-8")
        for dup in ("_FIELDS", "GATE_OPS", "KINDS", "_agent_problems", "_flow_problems", "_after_problems"):
            self.assertNotIn(dup, src)

    def test_same_node_has_same_position_label_everywhere(self):
        d = variant(after=[])
        d["nodes"].append({"id": "g", "kind": "gate", "role": "x", "needs": ["rev"], "op": "open_pr",
                           "params": {"title": "x"}})  # 参数不对（节点 g 的问题）
        text1, _ = run_check(d)
        d["nodes"][-1]["params"] = {"title": "rev.verdict", "body": "rev.verdict"}
        d["nodes"][-1]["extra"] = 1  # 不认识的字段（同一个节点的另一类问题）
        text2, _ = run_check(d)
        self.assertIn("闸门（g）", text1)
        self.assertIn("闸门（g）", text2)
        self.assertNotIn("节点 g：", text1 + text2)

    def test_first_station_cannot_reject_to_itself_fix(self):
        d = node(variant(), 1, needs=[], reject_to="rev", station="review")
        d["nodes"][1]["needs"] = []
        text, code = run_check(d)
        self.assertEqual(code, 1, text)
        self.assertIn("第一站，没有上游可退：删掉 reject_to 和 max_reworks", text)

    def test_self_reject_with_upstream_suggests_upstream(self):
        text, _ = run_check(node(variant(), 1, reject_to="rev"))
        self.assertIn("改成它上游的某一站（work）", text)

    def test_missing_input_fix_depends_on_where_it_happens(self):
        first = node(variant(), 0, station="review")
        text, _ = run_check(first)
        self.assertIn("它排在最前，只能拿到“需求”", text)
        self.assertNotIn("在它前面（needs）放一个", text)
        mid = {"name": "t", "nodes": [{"id": "a", "kind": "agent", "station": "implement", "produces": ["work_product"]},
                                      {"id": "b", "kind": "agent", "station": "solution-design", "needs": ["a"]}]}
        text, _ = run_check(mid)
        self.assertIn("在它前面（needs）放一个交出“需求定稿”的站", text)
        text, _ = run_check(variant(after=["install"]))
        self.assertIn("after 里的第一站拿到的是最后一个 Agent 站交出的东西", text)
        text, _ = run_check(variant(after=["check", "install"]))  # check 在前就通
        self.assertIn("能用", text)


class BadNodeDoesNotCauseFalseReports(unittest.TestCase):
    def defn(self, **r_kw):
        return {"name": "t", "nodes": [
            {"id": "w", "kind": "agent", "station": "implement", "produces": ["work_product"]},
            {"id": "a", "kind": "robot", "needs": ["w"]},
            {"id": "r", "kind": "agent", "station": "review", "needs": r_kw.pop("needs", ["a"]), "max_reworks": 2,
             "reject_to": r_kw.pop("reject_to", "a")}]}

    def assertOnlyA(self, d):
        text, code = run_check(d)
        self.assertEqual(code, 1, text)
        self.assertIn("1 个问题", text)
        self.assertIn("robot", text)

    def test_reject_to_bad_node(self):
        self.assertOnlyA(self.defn())

    def test_reject_to_upstream_through_bad_node(self):
        self.assertOnlyA(self.defn(reject_to="w"))

    def test_reject_to_bad_node_not_in_needs(self):
        self.assertOnlyA(self.defn(needs=["w"]))

    def test_gate_param_from_bad_node(self):
        d = self.defn(reject_to="w")
        d["nodes"].append({"id": "g", "kind": "gate", "role": "x", "needs": ["w"], "op": "open_pr",
                           "params": {"title": "a.p", "body": "w.work_product"}})
        d["nodes"][2]["needs"] = ["w"]
        self.assertOnlyA(d)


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
        self.assertIn("缺 role", text)  # #452(c)：role 不依赖 op，两条都报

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
        self.assertEqual(c.exception.where, "顶层的“afterr”")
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

    def test_unregistered_line_in_definitions_dir_is_only_a_notice(self):
        from sia import domain
        with tempfile.TemporaryDirectory() as t:
            p = Path(t) / "zz-unregistered-test.json"
            p.write_text(json.dumps(GOOD), encoding="utf-8")
            notes = linedesign._registry_notice(p, Path(t), [])
            self.assertEqual(len(notes), 1)
            self.assertIn("还没有在任何领域里登记", notes[0])
            self.assertIn("sia/domains/", notes[0])
            reg = domain.Domain("d", {"z": p})
            self.assertEqual(linedesign._registry_notice(p, Path(t), [reg]), [])
            self.assertEqual(linedesign._registry_notice(p, Path(t) / "other", []), [])
        text, code = linedesign.check(str(domain.DEFINITIONS_DIR / "product-delivery.json"))
        self.assertNotIn("登记", text)

    def test_unregistered_notice_keeps_exit_zero_and_shape(self):
        from unittest import mock
        with tempfile.TemporaryDirectory() as t:
            p = Path(t) / "x.json"
            p.write_text(json.dumps(GOOD), encoding="utf-8")
            with mock.patch.object(linedesign.domain, "DEFINITIONS_DIR", Path(t)), \
                 mock.patch.object(linedesign.domain, "all_domains", return_value={}):
                text, code = linedesign.check(str(p))
        self.assertEqual(code, 0, text)
        self.assertIn("能用", text)
        self.assertNotIn("现在不能用", text)
        self.assertIn("还没有在任何领域里登记", text)

    def test_roles_label_only_names_stations_with_the_problem(self):
        d = variant()
        d["nodes"][0]["role"] = "real"
        d["nodes"][1]["role"] = "nosuch"
        roles = json.dumps({"roles": [{"name": "real", "prompt": "p"}]})
        text, code = run_check(d, roles=roles)
        self.assertEqual(code, 1, text)
        line = next(l for l in text.split("\n") if "角色文件" in l)
        self.assertIn("第 2 站", line)
        self.assertNotIn("第 1 站", line)

    def test_top_key_typo_reported_even_without_nodes(self):
        for obj in ({"name": "t", "afterr": ["check"]}, {"name": "t", "nodes": [], "afterr": []}):
            text, code = run_check(obj)
            self.assertEqual(code, 1, text)
            self.assertIn("afterr", text)
            self.assertIn("nodes", text)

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


class Issue258Followups(unittest.TestCase):
    """#258：check 与 parse 同一条规则、一个节点的问题报全、改法按每样缺的东西分别给、位置写法统一。"""

    def test_unknown_top_key_is_rejected_by_parse_too(self):
        from sia import definition
        d = variant(deliverabel="rev")
        with self.assertRaises(definition.DefinitionError) as cm:
            definition.parse(d)
        self.assertIn("deliverabel", str(cm.exception))
        errs, defn = definition.collect(d)
        self.assertIsNone(defn)
        self.assertTrue(any("deliverabel" in str(e) for e in errs))
        _, code = run_check(d)
        self.assertEqual(code, 1)

    def test_one_node_reports_all_its_problems(self):
        d = node(variant(), 1, station="nope", max_reworks=-1, reject_to=3)
        text, code = run_check(d)
        self.assertEqual(code, 1, text)
        self.assertIn("3 个问题", text)
        for s in ("不存在的 Station", "max_reworks", "reject_to"):
            self.assertIn(s, text)

    def test_downstream_of_bad_node_still_checked(self):
        d = node(variant(), 0, station="nope")
        d["nodes"][1]["max_reworks"] = -1
        text, _ = run_check(d)
        self.assertIn("不存在的 Station", text)
        self.assertIn("max_reworks", text)

    def test_check_executable_lists_every_bad_node(self):
        from sia import definition
        from dataclasses import replace
        base = definition.parse(GOOD)
        w = replace(base.nodes[0], reject_to="rev", max_reworks=1)
        w2 = replace(base.nodes[0], id="w2", reject_to="rev", max_reworks=1)
        defn = replace(base, nodes=(w, w2, base.nodes[1]))
        with self.assertRaises(definition.DefinitionError) as cm:
            definition.check_executable(defn)
        self.assertEqual(set(cm.exception.nodes), {"work", "w2"})
        self.assertIn("节点 work", str(cm.exception))
        self.assertIn("节点 w2", str(cm.exception))

    def test_452_station_not_string_does_not_claim_missing_station(self):
        from sia import definition
        errs, _ = definition.collect(node(variant(), 0, station=5, criteria=["x"]))
        texts = [str(e) for e in errs]
        self.assertEqual(len(errs), 1, texts)
        self.assertIn("station 必须写成站名", texts[0])

    def test_452_duplicate_id_reports_only_duplicate(self):
        # 选了“只报重复这一条”：重复节点的别的问题会被标到第一个同名节点上
        from sia import definition
        d = variant()
        d["nodes"].append(dict(d["nodes"][0], needs=[], station="nope"))
        errs, _ = definition.collect(d)
        self.assertEqual(len(errs), 1, [str(e) for e in errs])
        self.assertIn("重复的节点 id", str(errs[0]))
        self.assertNotIn("nope", str(errs[0]))

    def test_452_gate_bad_op_still_reports_missing_role(self):
        from sia import definition
        d = variant()
        d["nodes"].append({"id": "g1", "kind": "gate", "op": "zz", "needs": ["rev"]})
        texts = [str(e) for e in definition.collect(d)[0]]
        self.assertTrue(any("不支持" in t for t in texts), texts)
        self.assertTrue(any("g1缺 role" in t or "缺 role" in t and "g1" in t for t in texts), texts)

    def test_452_after_reports_every_bad_entry(self):
        from sia import definition
        texts = [str(e) for e in definition.collect(variant(after=["nope1", "nope2"]))[0]]
        self.assertTrue(any("nope1" in t for t in texts), texts)
        self.assertTrue(any("nope2" in t for t in texts), texts)

    def test_452_check_executable_fix_not_repeated(self):
        from sia import definition
        from dataclasses import replace
        base = definition.parse(GOOD)
        w = replace(base.nodes[0], reject_to="rev", max_reworks=1)
        w2 = replace(base.nodes[0], id="w2", reject_to="rev", max_reworks=1)
        w3 = replace(base.nodes[0], id="w3", reject_to="rev", max_reworks=1)
        defn = replace(base, nodes=(w, w2, w3, base.nodes[1]))
        with self.assertRaises(definition.DefinitionError) as cm:
            definition.check_executable(defn)
        fix = cm.exception.fix
        self.assertEqual(fix.count("只在审查类的站"), 1, fix)
        self.assertEqual(set(cm.exception.nodes), {"work", "w2", "w3"})

    def test_missing_inputs_each_get_their_own_makers(self):
        from dataclasses import replace
        from sia import definition, station
        lib = dict(station.default_library())
        lib["check"] = replace(lib["check"], outputs=("check_report",))  # 没有内核站交出“成果”
        errs, _ = definition.collect(variant(after=["check", "install"]), lib)
        self.assertEqual(len(errs), 1)
        fix = errs[0].fix
        self.assertIn("没有内核站交出“成果”", fix)
        self.assertIn("调整 after 的顺序", fix)
        self.assertIn("删掉 after 里的 install", fix)
        self.assertNotIn("交出“成果”、“检查报告”的内核站", fix)

    def test_each_missing_input_lists_who_makes_it(self):
        text, _ = run_check(variant(after=["install", "install"]))
        self.assertIn("“成果”库里交出它的有 check", text)
        self.assertIn("“检查报告”库里交出它的有 check", text)

    def test_duplicate_id_uses_the_same_position_label(self):
        d = variant()
        d["nodes"].append(dict(d["nodes"][0], needs=[]))
        text, _ = run_check(d)
        self.assertIn("第 1 站（work，Station implement）", text)
        self.assertNotIn("节点 work：", text)
        from sia import definition
        errs, _ = definition.collect(d)
        self.assertEqual(errs[0].node, "work")
        self.assertEqual(errs[0].where, "")


if __name__ == "__main__":
    unittest.main()
