"""按现场里的 Line 包走（工作项 #667）：从包里读定义，身份和站分开，历史按站认。
包是测试里造的：分析 → 转译 → review_copy → 审查（不过退回转译）→ 收尾。"""

import io
import json
import re
import tempfile
import unittest
from pathlib import Path

from sia import definition, linepackage, orchestrate, workflow

PROJECT = {"name": "demo", "repo": "o/demo", "branch": "main", "check": ["true"], "check_text": "true", "empty": False}
ITEM = {"number": 7, "title": "做点事", "body": "验收：能转译。"}
CR = "/mattpocock-skills:code-review"

STATIONS = {
    "analyze": {"name": "analyze", "purpose": "分析需求", "criteria": ["写清分析"], "runner": "agent",
                "agents": [{"role": "analyst", "skills": []}], "inputs": ["request"], "outputs": ["analysis"]},
    "transpile": {"name": "transpile", "purpose": "转译", "criteria": ["转译完整"], "runner": "agent",
                  "agents": [{"role": "transpiler", "skills": []}], "inputs": ["analysis"], "outputs": ["work_product"]},
}
NODES = [
    {"id": "analysis", "kind": "agent", "station": "analyze", "produces": ["analysis"]},
    {"id": "transpile", "kind": "agent", "station": "transpile", "needs": ["analysis"], "criteria": ["保持行为"]},
    {"id": "review-copy", "kind": "gate", "role": "implementer", "needs": ["transpile"], "op": "review_copy"},
    {"id": "check-it", "kind": "agent", "station": "review", "needs": ["review-copy"],
     "reject_to": "transpile", "max_reworks": 2},
]
ROLES = {"roles": [{"name": "analyst", "prompt": "分析员的话"}, {"name": "transpiler", "prompt": "转译员的话"},
                   {"name": "reviewer", "prompt": "审查员的话"}]}


def write(p: Path, obj):
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(obj, ensure_ascii=False), encoding="utf-8")


def make_pkg(root, nodes=None, name="demo-line", extra=None, tools=("a.sh", "sub/b.sh")):
    d = Path(root) / "line"
    defn = {"name": name, "nodes": nodes or NODES, "wrapup": {"node": "check-it"}}
    defn.update(extra or {})
    write(d / "definition.json", defn)
    write(d / "definition.roles.json", ROLES)
    for s in STATIONS.values():
        write(d / "stations" / f"{s['name']}.json", s)
    for t in tools:
        (d / "tools" / t).parent.mkdir(parents=True, exist_ok=True)
        (d / "tools" / t).write_text("#!/bin/sh\n", encoding="utf-8")
    return d


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = tmp.name
        self.dir = make_pkg(self.root)

    def msg(self, *history, item=ITEM, d=None, name="demo-line"):
        return {"mode": "work", "request": "r", "item": item, "project": PROJECT, "history": list(history),
                "line": {"name": name, "dir": str(d or self.dir)}}

    def decide(self, *history, **kw):
        return workflow.decide(self.msg(*history, **kw))


def ent(role, station, result=None, ok=True, output=""):
    return {"role": role, "station": station, "ok": ok, "output": output, "result": result or {}}


def kern(op="review_copy", ok=True):
    return {"kernel": op, "step": op, "ok": ok, "data": {}, "output": ""}


ANALYZED = ent("implementer", "analysis", {"artifacts": {"analysis": "分析结果"}})
TRANSPILED = ent("implementer", "transpile", {"done": "转好了"})
FAIL = ent("reviewer", "check-it", {"verdict": "fail", "report": "第一处不对"})
PASS = ent("reviewer", "check-it", {"verdict": "pass", "report": "好"})


class Reading(Base):
    def test_loads_definition_roles_and_stations_from_the_package(self):
        pkg = linepackage.load(self.msg())
        self.assertEqual([n.id for n in pkg.defn.nodes], ["analysis", "transpile", "review-copy", "check-it"])
        self.assertEqual(pkg.role_prompts["analyst"], "分析员的话")
        self.assertIn("analyze", pkg.library)
        self.assertEqual(pkg.tools, ("a.sh", "sub/b.sh"))

    def test_package_station_wins_over_the_same_name_in_sia(self):
        st = {**STATIONS["analyze"], "name": "implement", "purpose": "包里的 implement"}
        write(self.dir / "stations" / "implement.json", st)
        self.assertEqual(linepackage.load(self.msg()).library["implement"].purpose, "包里的 implement")
        self.assertNotEqual(workflow.station.default_library()["implement"].purpose, "包里的 implement")

    def test_station_falls_back_to_sia_stations(self):
        self.assertIn("review", linepackage.load(self.msg()).library)  # 包里没有 review，用 sia/stations/ 的

    def test_unreadable_or_bad_packages_are_errors(self):
        for case in ("missing_dir", "no_definition", "bad_json", "wrong_name", "relative", "no_project", "bad_station",
                     "bad_id", "reserved_id", "bad_seat", "review_without_reject"):
            with self.subTest(case):
                m = self.msg()
                if case == "missing_dir":
                    m["line"]["dir"] = str(Path(self.root) / "nope")
                elif case == "no_definition":
                    (self.dir / "definition.json").unlink()
                elif case == "bad_json":
                    (self.dir / "definition.json").write_text("{", encoding="utf-8")
                elif case == "wrong_name":
                    m["line"]["name"] = "other"
                elif case == "relative":
                    m["line"]["dir"] = "line"
                elif case == "no_project":
                    del m["project"]
                elif case == "bad_station":
                    (self.dir / "stations" / "analyze.json").write_text("[]", encoding="utf-8")
                elif case in ("bad_id", "reserved_id", "bad_seat", "review_without_reject"):
                    nodes = json.loads(json.dumps(NODES))
                    if case == "bad_id":
                        nodes[0]["id"] = "Analysis"
                        nodes[1]["needs"] = ["Analysis"]
                    elif case == "reserved_id":
                        nodes[0]["id"] = "skill-x"
                        nodes[1]["needs"] = ["skill-x"]
                    elif case == "bad_seat":
                        nodes[0]["seat"] = "boss"
                    else:
                        del nodes[3]["reject_to"], nodes[3]["max_reworks"]
                    make_pkg(self.root, nodes)
                with self.assertRaises(definition.DefinitionError):
                    workflow.decide(m)
                # 同一份输入走入口：报错、退出码 2、不输出任何下一步
                out, err = io.StringIO(), io.StringIO()
                code = orchestrate.main(["orchestrate.py"], io.StringIO(json.dumps(m)), out, err)
                self.assertEqual(code, 2)
                self.assertEqual(out.getvalue(), "")

    def test_format_doc_states_the_review_station_constraint_the_package_enforces(self):
        doc = definition.__doc__ or ""
        sentences = re.split(r"[。\n]", doc)
        self.assertTrue(any(all(w in s for w in ("reject_to", "Line 包", "审查站", "必须")) for s in sentences),
                        "格式说明里没写明 Line 包里审查站必须写 reject_to")
        nodes = json.loads(json.dumps(NODES))
        del nodes[3]["reject_to"], nodes[3]["max_reworks"]
        d = make_pkg(self.root, nodes)
        m = self.msg(d=d)
        with self.assertRaises(definition.DefinitionError):
            workflow.decide(m)
        out, err = io.StringIO(), io.StringIO()
        self.assertEqual(orchestrate.main(["orchestrate.py"], io.StringIO(json.dumps(m)), out, err), 2)
        self.assertEqual(out.getvalue(), "")

    def test_station_id_shape(self):
        for ok in ("a", "0x", "a-b-1", "a" * 40):
            linepackage.check_station_id(ok)
        for bad in ("", "-a", "A", "a_b", "a" * 41, "a:b", "分析", "wrapup-ok", "skill-x", "work"):
            with self.assertRaises(definition.DefinitionError):
                linepackage.check_station_id(bad)


class Seats(Base):
    def seats(self, nodes, extra=None):
        d = make_pkg(self.root, nodes, extra=extra)
        return {n.id: n.role for n in linepackage.load(self.msg(d=d)).defn.nodes}

    def test_derivation_without_seat(self):
        nodes = json.loads(json.dumps(NODES))
        s = self.seats(nodes)
        self.assertEqual(s, {"analysis": "implementer", "transpile": "implementer", "review-copy": "implementer",
                             "check-it": "reviewer"})

    def test_role_that_is_already_a_seat_is_kept(self):
        nodes = json.loads(json.dumps(NODES))
        nodes[0]["role"] = "reviewer"  # 站不是审查类，但 role 本来就是 reviewer
        self.assertEqual(self.seats(nodes)["analysis"], "reviewer")

    def test_explicit_seat_wins(self):
        nodes = json.loads(json.dumps(NODES))
        nodes[0]["seat"] = "reviewer"
        nodes[3]["seat"] = "implementer"
        s = self.seats(nodes)
        self.assertEqual((s["analysis"], s["check-it"]), ("reviewer", "implementer"))

    def test_seat_must_be_one_of_the_two(self):
        with self.assertRaises(definition.DefinitionError):
            definition.parse({"nodes": [{"id": "a", "kind": "agent", "role": "x", "seat": "boss"}]})
        d = definition.parse({"nodes": [{"id": "a", "kind": "agent", "role": "x", "seat": "reviewer"}]})
        self.assertEqual(d.nodes[0].seat, "reviewer")

    def test_gate_role_becomes_a_seat_and_the_original_role_gets_the_prompt(self):
        nodes = json.loads(json.dumps(NODES))
        nodes[2]["role"] = "gatekeeper"
        self.assertEqual(self.seats(nodes)["review-copy"], "implementer")
        out = self.decide(ANALYZED)
        self.assertEqual(out["next"]["role"], "implementer")
        self.assertEqual(out["next"]["station"], "transpile")
        self.assertIn("转译员的话", out["next"]["prompt"])
        self.assertNotIn("\"role\": \"transpiler\"", json.dumps(out))


class Prompts(Base):
    def test_first_station_has_project_text_tools_and_the_work(self):
        out = self.decide()
        p = out["next"]["prompt"]
        self.assertEqual(out["line"], "demo-line")
        self.assertEqual((out["next"]["role"], out["next"]["station"], out["next"]["continue"]),
                         ("implementer", "analysis", False))
        self.assertIn("你是 SIA 的动手方，正在为外部项目「demo」干活", p)
        self.assertIn("这个项目的检查命令是：true", p)
        self.assertIn("../line/tools/a.sh", p)
        self.assertIn("../line/tools/sub/b.sh", p)
        self.assertIn("分析员的话", p)
        self.assertIn("验收：能转译。", p)
        self.assertIn("- 写清分析", p)

    def test_every_station_prompt_has_the_project_text_and_tools(self):
        prompts = [self.decide(ANALYZED)["next"]["prompt"], self.decide(ANALYZED, TRANSPILED, kern())["next"]["prompt"]]
        for p in prompts:
            self.assertIn("外部项目「demo」", p)
            self.assertIn("../line/tools/a.sh", p)
        self.assertIn("检查命令是：true", prompts[1])
        self.assertIn("- 保持行为", prompts[0])

    def test_no_tools_is_stated(self):
        d = make_pkg(Path(self.root) / "other", tools=())
        self.assertIn("没有脚本", self.decide(d=d)["next"]["prompt"])

    def test_review_prompt_shape(self):
        out = self.decide(ANALYZED, TRANSPILED, kern())
        p = out["next"]["prompt"]
        self.assertTrue(p.startswith(CR))
        self.assertEqual((out["next"]["role"], out["next"]["station"], out["next"]["continue"]),
                         ("reviewer", "check-it", False))
        for s in ("copy/", "验收：能转译。", "这一站的合格标准", "验收条件都满足", "change-note.md", "## 做了什么",
                  "## 怎么试", "## 没做什么", "../line/tools/a.sh", "外部项目「demo」", "审查员的话"):
            self.assertIn(s, p)

    def test_review_after_a_fail_carries_the_previous_conclusion_verbatim(self):
        h = [ANALYZED, TRANSPILED, kern(), FAIL, TRANSPILED, kern()]
        p = self.decide(*h)["next"]["prompt"]
        self.assertTrue(p.startswith(CR))
        self.assertIn("第一处不对", p)

    def test_kernel_redo_note_reaches_the_first_station(self):
        item = {**ITEM, "body": ITEM["body"] + "\n\nKernel：检查没过，原因 xyz。"}
        self.assertIn("Kernel：检查没过，原因 xyz。", self.decide(item=item)["next"]["prompt"])


class Run(Base):
    def test_full_run_with_one_rework_and_fresh_review_copies(self):
        h = []
        out = self.decide(*h)
        self.assertEqual(out["next"]["station"], "analysis")
        h.append(ANALYZED)
        out = self.decide(*h)
        self.assertEqual((out["next"]["role"], out["next"]["station"], out["next"]["continue"]),
                         ("implementer", "transpile", False))  # 新的一站，同一个身份也开新会话
        self.assertIn("分析结果", out["next"]["prompt"])
        h.append(TRANSPILED)
        out = self.decide(*h)
        self.assertEqual(out["kernel"]["op"], "review_copy")
        self.assertEqual(out["line"], "demo-line")
        h.append(kern())
        out = self.decide(*h)
        self.assertEqual((out["next"]["role"], out["next"]["station"]), ("reviewer", "check-it"))
        h.append(FAIL)
        out = self.decide(*h)
        self.assertEqual((out["next"]["role"], out["next"]["station"], out["next"]["continue"]),
                         ("implementer", "transpile", False))
        self.assertIn("第一处不对", out["next"]["prompt"])
        h.append(TRANSPILED)
        out = self.decide(*h)
        self.assertEqual(out["kernel"]["op"], "review_copy")  # 退回之后重新建审查副本
        h.append(kern())
        out = self.decide(*h)
        self.assertTrue(out["next"]["prompt"].startswith(CR))
        self.assertFalse(out["next"]["continue"])
        h.append(PASS)
        out = self.decide(*h)
        self.assertEqual((out["next"]["role"], out["next"]["station"]), ("reviewer", "wrapup-ok"))
        self.assertFalse(out["next"]["continue"])  # 收尾是新的一站
        self.assertEqual(out["line"], "demo-line")
        h.append(ent("reviewer", "wrapup-ok", {"done": True}))
        out = self.decide(*h)
        self.assertEqual(out["done"]["ok"], True)
        self.assertEqual(out["line"], "demo-line")

    def test_exceeding_max_reworks_closes_as_failure_with_the_name(self):
        h = [ANALYZED]
        for _ in range(3):
            h += [TRANSPILED, kern(), FAIL]
        out = self.decide(*h)
        self.assertEqual((out["next"]["role"], out["next"]["station"]), ("reviewer", "wrapup-fail"))
        self.assertEqual(out["line"], "demo-line")
        h.append(ent("reviewer", "wrapup-fail", {"done": True}))
        out = self.decide(*h)
        self.assertEqual(out["done"]["ok"], False)
        self.assertEqual(out["line"], "demo-line")

    def test_failure_close_without_wrapup_still_carries_the_name(self):
        d = make_pkg(Path(self.root) / "nw")
        data = json.loads((d / "definition.json").read_text(encoding="utf-8"))
        del data["wrapup"]
        write(d / "definition.json", data)
        h = [ANALYZED]
        for _ in range(3):
            h += [TRANSPILED, kern(), FAIL]
        out = self.decide(*h, d=d)
        self.assertEqual(out["done"]["ok"], False)
        self.assertEqual(out["line"], "demo-line")

    def test_bad_project_still_carries_the_name(self):
        m = self.msg()
        m["project"] = {"name": "x"}
        out = workflow.decide(m)
        self.assertEqual((out["done"]["ok"], out["line"]), (False, "demo-line"))

    def test_nudges_of_the_reviewer_keep_the_review_prefix_and_the_session(self):
        h = [ANALYZED, TRANSPILED, kern(), ent("reviewer", "check-it", {})]
        out = self.decide(*h)
        self.assertEqual((out["next"]["station"], out["next"]["continue"]), ("check-it", True))
        self.assertTrue(out["next"]["prompt"].startswith(CR))
        self.assertIn("copy/", out["next"]["prompt"])
        h.append(ent("reviewer", "check-it", {"verdict": "pass"}))  # 判定先记下、缺产物不适用：直接通过
        self.assertEqual(self.decide(*h)["next"]["station"], "wrapup-ok")

    def test_kernel_answer_in_the_review_station_is_prefixed_too(self):
        h = [ANALYZED, TRANSPILED, kern(), ent("reviewer", "check-it", {"amend": {"body": "x", "reason": "y"}}),
             {"kernel": "amend", "step": "amend", "ok": False, "data": {}, "output": "没批"}]
        out = self.decide(*h)
        self.assertTrue(out["next"]["prompt"].startswith(CR))
        self.assertTrue(out["next"]["continue"])

    def test_same_station_followups_continue_but_new_stations_do_not(self):
        out = self.decide(ent("implementer", "analysis", {}))  # 空手而归，催一次
        self.assertEqual((out["next"]["station"], out["next"]["continue"]), ("work", True))
        out = self.decide(ent("implementer", "analysis", {"skill": "tdd", "args": "x"}))
        self.assertEqual((out["next"]["station"], out["next"]["continue"]), ("skill-tdd", True))
        out = self.decide(ent("implementer", "analysis", {"skill": "tdd"}), ent("implementer", "skill-tdd", {"artifacts": {"analysis": "a"}}))
        self.assertEqual((out["next"]["station"], out["next"]["continue"]), ("transpile", False))

    def _in_skill_round(self, result):
        return [ANALYZED, TRANSPILED, kern(), ent("reviewer", "check-it", {"skill": "triage"}),
                ent("reviewer", "skill-triage", result)]

    def test_verdict_in_a_skill_round_is_not_a_verdict_and_reviewer_is_sent_back(self):
        out = self.decide(*self._in_skill_round({"verdict": "pass"}))
        n = out["next"]
        self.assertNotIn("done", out)
        self.assertEqual((n["role"], n["station"], n["continue"]), ("reviewer", "check-it", True))
        self.assertTrue(n["prompt"].startswith(CR))
        self.assertIn("重新下判定", n["prompt"])

    def test_verdict_in_the_review_round_after_a_skill_round_goes_on_as_usual(self):
        h = self._in_skill_round({"verdict": "pass"}) + [PASS]
        self.assertEqual(self.decide(*h)["next"]["station"], "wrapup-ok")
        h = self._in_skill_round({"verdict": "pass"}) + [FAIL]
        out = self.decide(*h)
        self.assertEqual((out["next"]["role"], out["next"]["station"]), ("implementer", "transpile"))
        self.assertIn("第一处不对", out["next"]["prompt"])

    def test_fail_in_a_skill_round_is_not_a_rework(self):
        out = self.decide(*self._in_skill_round({"verdict": "fail", "report": "技能轮里的意见"}))
        n = out["next"]
        self.assertEqual((n["role"], n["station"]), ("reviewer", "check-it"))
        self.assertTrue(n["prompt"].startswith(CR))
        self.assertNotIn("技能轮里的意见", n["prompt"])
        # 不算退回：三次这样的技能轮之后，仍能退回两次、第三次才到上限
        h = [ANALYZED]
        for _ in range(3):
            h += [TRANSPILED, kern(), ent("reviewer", "check-it", {"skill": "triage"}),
                  ent("reviewer", "skill-triage", {"verdict": "fail", "report": "x"}), FAIL]
        self.assertEqual(self.decide(*h)["next"]["station"], "wrapup-fail")
        self.assertEqual(self.decide(*h[:-1])["next"]["station"], "check-it")

    def test_station_names_in_output_never_contain_a_colon(self):
        h = [ANALYZED, TRANSPILED, kern(), FAIL, TRANSPILED, kern(), PASS]
        for i in range(len(h) + 1):
            out = self.decide(*h[:i])
            if "next" in out:
                self.assertRegex(out["next"]["station"], r"^[a-z0-9][a-z0-9-]{0,39}$")

    def test_adjacent_stations_with_the_same_seat_are_told_apart(self):
        # 分析、转译同一个身份相邻：转译的第一次空手而归不会被当成分析的催促
        out = self.decide(ANALYZED, ent("implementer", "transpile", {}))
        self.assertEqual(out["next"]["station"], "work")
        self.assertTrue(out["next"]["continue"])
        out = self.decide(ANALYZED, ent("implementer", "transpile", {}), ent("implementer", "work", {}))
        self.assertEqual(out["next"]["station"], "wrapup-fail")  # 连续两轮空手：按失败收尾
        self.assertIn("没有说明下一步", out["next"]["prompt"])
        out = self.decide(ent("implementer", "analysis", {}), ANALYZED)
        self.assertEqual((out["next"]["station"], out["next"]["continue"]), ("transpile", False))


class Unchanged(unittest.TestCase):
    def test_without_line_the_output_has_no_line_key_and_keeps_step(self):
        out = workflow.decide({"request": "r", "history": [], "project": PROJECT})
        self.assertNotIn("line", out)
        self.assertIn("step", out["next"])
        self.assertNotIn("station", out["next"])

    def test_orchestrate_runs_a_package_end_to_end(self):
        with tempfile.TemporaryDirectory() as root:
            d = make_pkg(root)
            m = {"request": "r", "item": ITEM, "project": PROJECT, "history": [], "line": {"name": "demo-line", "dir": str(d)}}
            out, err = io.StringIO(), io.StringIO()
            self.assertEqual(orchestrate.main(["o.py", "--domain", "x"], io.StringIO(json.dumps(m)), out, err), 0)
            got = json.loads(out.getvalue())
            self.assertEqual((got["line"], got["next"]["station"]), ("demo-line", "analysis"))


if __name__ == "__main__":
    unittest.main()
