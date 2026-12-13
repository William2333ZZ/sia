"""对象说明的检查（工作项 #497）：没有 `project` 键时提示词与以往相同（旧测试守着），
有 `project` 键时两方的提示里只有项目的话，不出现 SIA 专有的文件名、命令和说法。
"""

import ast
import json
import unittest
from pathlib import Path

from sia import change_note, target, workflow
from sia.tests.test_workflow import IMPL, REV, call, kernel

PROJECT = {"name": "front", "repo": "someone/sia-front", "branch": "main",
           "check": ["npm", "test"], "check_text": "npm test", "empty": False}
SIA_ONLY = ("docs/agents/lessons.md", "CODING_STANDARDS.md", "python3 -m unittest", "防砖化", "换上新版本",
            "运行版本", "变更说明", "退回几次", "换上", "怎么收尾由你决定")
PASS_PROMPT_SIA = "把关方审查通过。怎么收尾由你决定（例如用 pr 技能写 PR 描述、开 PR），完成后写 {\"done\": \"结论\"}。"
SIA_NOTE = ("## 改了什么\n改了一处。\n\n## 跑了什么\npython3 -m unittest discover -s sia -t .：通过。\n\n"
            "## 没跑什么\n无：都跑了。\n\n## 退回几次\n0\n")
GOOD_NOTE = "## 做了什么\n做了一个登录页。\n\n## 怎么试\n运行 npm start，打开 http://localhost:3000。\n\n## 没做什么\n无：都做了。\n"


# #828：普通单（项目的也算）改用 sia/kickoff.py 的英文短说明，检查在 test_kickoff.py；对象说明里的话只发给带
# kernel-line 标签的单，所以这里默认用这样一张单（项目 Run 里它不附 kernel-line 的测试规矩，#611）。
KL = {"number": 497, "title": "t", "body": "b", "labels": ["kernel-line"]}


def decide(*history, project=PROJECT, item=KL):
    msg = {"mode": "work", "request": "做一个登录页", "item": item, "history": list(history)}
    if project is not None:
        msg["project"] = project
    return workflow.decide(msg)


def six_prompts(project):
    """首轮动手方、首次审查、复审、通过后给动手方、wrapup:ok、wrapup:fail 六条提示。"""
    note = SIA_NOTE if project is None else GOOD_NOTE
    hand, rc = call(IMPL, {"handoff": "review"}), kernel("review_copy")
    fail = call(REV, {"verdict": "fail", "report": "不行"}, step="review")
    ok = call(REV, {"verdict": "pass", "change_note": note}, step="review")
    d = lambda *h: decide(*h, project=project)["next"]["prompt"]
    return {"first": d(), "review": d(hand, rc),
            "rereview": d(hand, rc, fail, call(IMPL, {"handoff": "review"}, step="fix"), kernel("review_copy")),
            "pass": d(hand, rc, ok), "wrapup_ok": d(hand, rc, ok, call(IMPL, {"done": "好"})),
            "wrapup_fail": d(hand, rc, fail, call(IMPL, {"done": "好"}, step="fix"))}


def prompts(project):
    first = decide(project=project)["next"]
    review = decide(call(IMPL, {"handoff": "review"}), kernel("review_copy"), project=project)["next"]
    assert (first["role"], review["role"]) == (IMPL, REV)
    return first["prompt"], review["prompt"]


class ProjectPrompts(unittest.TestCase):
    def test_both_sides_see_the_project_and_never_the_sia_specifics(self):
        for empty in (False, True):
            for text in prompts({**PROJECT, "empty": empty}):
                for word in SIA_ONLY:
                    self.assertNotIn(word, text, f"empty={empty}")
                self.assertIn("npm test", text)
                self.assertIn("someone/sia-front", text)
                self.assertIn("front", text)

    def test_all_six_project_prompts_have_no_sia_specifics(self):
        self.assertIn("换上", SIA_ONLY)
        for empty in (False, True):
            for name, text in six_prompts({**PROJECT, "empty": empty}).items():
                for word in SIA_ONLY:
                    self.assertNotIn(word, text, f"empty={empty} {name}")

    def test_pass_prompt_forbids_opening_a_pr_but_still_asks_for_done(self):
        text = six_prompts(PROJECT)["pass"]
        self.assertIn("不要自己开 PR", text)
        self.assertIn("{\"done\": \"结论\"}", text)
        self.assertEqual(six_prompts(None)["pass"], PASS_PROMPT_SIA)

    def test_wrapup_reminds_about_sia_line_issues_only_for_projects(self):
        p, s = six_prompts(PROJECT), six_prompts(None)
        for k in ("wrapup_ok", "wrapup_fail"):
            self.assertIn("[SIA]", p[k])
            self.assertIn("正文第一句", p[k])
            self.assertNotIn("[SIA]", s[k])

    def test_reviewer_land_wording_follows_the_target(self):
        for k in ("review", "rereview"):
            self.assertIn("合并进项目后真的会出错", six_prompts(PROJECT)[k])
            self.assertNotIn("换上后", six_prompts(PROJECT)[k])
            self.assertIn("只把换上后真的会出错", six_prompts(None)[k])

    def test_empty_repo_tells_the_implementer_to_build_the_skeleton_first(self):
        impl, rev = prompts({**PROJECT, "empty": True})
        self.assertIn("空仓库", impl)
        self.assertIn("项目骨架和检查命令能跑通的最小内容", impl)
        self.assertNotIn("AGENTS.md", impl)

    def test_non_empty_repo_points_at_project_docs_only_if_present(self):
        impl, _ = prompts(PROJECT)
        self.assertIn("AGENTS.md、CLAUDE.md、README", impl)
        self.assertIn("没有就不用管", impl)
        self.assertNotIn("空仓库", impl)

    def test_implementer_rules(self):
        impl, _ = prompts(PROJECT)
        self.assertIn(".github/", impl)
        self.assertIn("符号链接和子模块", impl)
        self.assertIn("内核会把这样的改动交回", impl)
        self.assertIn("依赖清单", impl)

    def test_reviewer_is_told_to_treat_check_scripts_as_part_of_the_check(self):
        _, rev = prompts(PROJECT)
        self.assertIn("检查命令会执行仓库里的脚本", rev)
        self.assertIn("package.json 的 test 脚本、测试配置、CI 配置", rev)
        self.assertIn("要当成改了检查来审", rev)
        self.assertIn("会不会让检查变松", rev)

    def test_reviewer_asks_for_a_delivery_note_not_a_change_note(self):
        _, rev = prompts(PROJECT)
        for s in ("交付说明", "## 做了什么", "## 怎么试", "## 没做什么", "change_note", "PR 正文"):
            self.assertIn(s, rev)
        self.assertNotIn("## 退回几次", rev)

    def test_followup_rule_is_told_to_the_reviewer(self):
        _, rev = prompts(PROJECT)
        self.assertIn("[front]", rev)
        self.assertIn("不要提改进 SIA 自己的后续单", rev)

    def test_file_issue_destination_is_told_as_the_kernel_does_it(self):
        _, rev = prompts(PROJECT)
        self.assertIn("[SIA]", rev)
        self.assertIn("正文第一句", rev)
        self.assertNotIn("标题不加项目名", rev)
        doc = (Path(__file__).resolve().parents[2] / "docs" / "target.md").read_text(encoding="utf-8")
        self.assertNotIn("不加项目名", doc)
        self.assertIn("[SIA]", doc)

    def test_values_with_braces_are_not_substituted_twice(self):
        p = {**PROJECT, "name": "{check_text}", "check_text": "make {name}"}
        impl, _ = prompts(p)
        self.assertIn("make {name}", impl)

    def test_implementer_brief_follows_the_target_after_a_return_to_work(self):
        h = [call(IMPL, {"handoff": "review"}), kernel("review_copy"),
             call(REV, {"verdict": "fail", "report": "不行"}, step="review")]
        nxt = decide(*h)["next"]
        self.assertEqual(nxt["role"], IMPL)
        self.assertNotIn("CODING_STANDARDS.md", nxt["prompt"])


class SiaDefaultUnchanged(unittest.TestCase):
    def test_no_project_key_gives_the_sia_prompts(self):
        impl, rev = prompts(None)
        self.assertEqual(impl.count(workflow.LESSONS_DOC) >= 1, True)
        self.assertIn(workflow.ROLE_BRIEF[REV], rev)
        self.assertIn(change_note.TEMPLATE.strip(), rev)
        self.assertIn(workflow.ROLE_BRIEF[IMPL], impl)

    def test_a_null_project_is_an_error_not_sia(self):
        out = workflow.decide({"mode": "work", "request": "x", "item": None, "history": [], "project": None})
        self.assertFalse(out["done"]["ok"])
        self.assertIn("project", out["done"]["summary"])

    def test_a_project_missing_a_field_is_refused_with_the_field_name(self):
        bad = {k: v for k, v in PROJECT.items() if k != "check_text"}
        out = decide(project=bad)
        self.assertFalse(out["done"]["ok"])
        self.assertIn("check_text", out["done"]["summary"])

    def test_empty_must_be_a_boolean(self):
        self.assertFalse(decide(project={**PROJECT, "empty": "false"})["done"]["ok"])


class DeliveryNote(unittest.TestCase):
    NOTE = target.from_project(PROJECT)["note"]

    def test_good_note_passes(self):
        self.assertEqual(change_note.problems(GOOD_NOTE, self.NOTE), [])

    def test_missing_section_is_named(self):
        bad = GOOD_NOTE.replace("## 怎么试\n运行 npm start，打开 http://localhost:3000。\n\n", "")
        self.assertEqual(change_note.problems(bad, self.NOTE), ["缺少“怎么试”一节"])

    def test_does_not_require_the_sia_only_sections(self):
        self.assertFalse(any("退回几次" in p for p in change_note.problems(GOOD_NOTE, self.NOTE)))

    def test_template_copy_is_refused(self):
        self.assertTrue(change_note.problems(self.NOTE["template"], self.NOTE))

    def test_price_words_are_allowed_in_a_delivery_note(self):
        note = GOOD_NOTE.replace("做了一个登录页。", "做了一个登录页，会员价 12 元。")
        self.assertEqual(change_note.problems(note, self.NOTE), [])

    def test_sia_change_note_rules_are_unchanged_by_default(self):
        self.assertTrue(change_note.problems(GOOD_NOTE))

    def test_pass_with_bad_note_is_sent_back_by_name_and_good_note_goes_on(self):
        bad = call(REV, {"verdict": "pass", "change_note": "随便写写"}, step="review")
        nxt = decide(bad)["next"]
        self.assertEqual((nxt["role"], nxt["step"]), (REV, "review"))
        self.assertIn("交付说明不合格", nxt["prompt"])
        self.assertNotIn("变更说明", nxt["prompt"])
        ok = call(REV, {"verdict": "pass", "change_note": GOOD_NOTE}, step="review")
        self.assertEqual(decide(ok)["next"]["role"], IMPL)


class Followups(unittest.TestCase):
    def _history(self, title=None):
        res = {"verdict": "pass", "change_note": GOOD_NOTE, "followups": [{"title": "补测试", "body": "b"}]}
        if title:
            res["followups_title"] = title
        return [kernel("review_copy"), call(REV, res, step="review"), call(IMPL, {"done": "好"}),
                call(REV, {"done": True}, step="wrapup:ok")]

    def test_project_run_followup_title_carries_the_project_name(self):
        k = decide(*self._history())["kernel"]
        self.assertEqual(k["op"], "file_issue")
        self.assertEqual(k["title"], "[front] 补测试")

    def test_title_already_carrying_the_name_is_not_doubled(self):
        self.assertEqual(decide(*self._history("[front] 几件事"))["kernel"]["title"], "[front] 几件事")

    def test_sia_run_followup_title_is_unchanged(self):
        self.assertEqual(decide(*self._history(), project=None)["kernel"]["title"], "补测试")


class NoSiaLiteralsInWorkflow(unittest.TestCase):
    WORDS = ("lessons.md", "CODING_STANDARDS", "unittest", "防砖化", "换上新版本")

    @classmethod
    def _parts(cls, node):
        """把字符串字面量、隐式拼接、f-string、+ 链摊成片段列表；非字面量的位置放 None。"""
        if isinstance(node, ast.Constant):
            return [node.value] if isinstance(node.value, str) else [None]
        if isinstance(node, ast.JoinedStr):
            return [p for v in node.values for p in cls._parts(v)]
        if isinstance(node, ast.FormattedValue):
            return cls._parts(node.value)
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
            return cls._parts(node.left) + cls._parts(node.right)
        return [None]

    @classmethod
    def scanned(cls, src):
        """放行顶层 KERNEL_LINE_* 常量（任务单 #677），返回其余源码和其余处所有字符串拼出的整串。"""
        tree = ast.parse(src)
        skip_nodes, skip_lines = set(), set()
        for i, node in enumerate(tree.body):
            if not isinstance(node, (ast.Assign, ast.AnnAssign)):
                continue
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            if not all(isinstance(t, ast.Name) and t.id.startswith("KERNEL_LINE_") for t in targets):
                continue
            others = [n for j, n in enumerate(tree.body) if j != i]
            if any(n.lineno <= node.end_lineno and node.lineno <= n.end_lineno for n in others):
                continue
            skip_nodes.update(ast.walk(node))
            skip_lines.update(range(node.lineno, node.end_lineno + 1))
        rest = "\n".join(l for i, l in enumerate(src.splitlines(), 1) if i not in skip_lines)
        joined = []
        for n in ast.walk(tree):
            if n in skip_nodes or not isinstance(n, (ast.Constant, ast.JoinedStr, ast.BinOp)):
                continue
            run = ""
            for p in cls._parts(n) + [None]:
                if p is None:
                    joined.append(run)
                    run = ""
                else:
                    run += p
        return rest + "\n" + "\n".join(joined)

    def test_workflow_py_has_no_hardcoded_sia_files_or_commands(self):
        src = (Path(workflow.__file__)).read_text(encoding="utf-8")
        text = self.scanned(src)
        for word in self.WORDS:
            self.assertNotIn(word, text, f"workflow.py 里不应写死 {word}：这类话放在对象说明里（sia/targets/sia.json）")

    def test_guard_lets_kernel_line_constants_through_but_catches_split_words(self):
        ok = 'KERNEL_LINE_X = "python3 -m unittest a"\nY = 1\n'
        self.assertNotIn("unittest", self.scanned(ok))
        for bad in ('Z = "python3 -m unit" + "test a"\n', 'Z = "unittest"\n',
                    'KERNEL_LINE_X = 1\nZ = ("lessons" + ".md")\n',
                    'Z = ("unit" "test")\n', 'Z = "lessons" ".md"\n', 'Z = x + "unit" + "test"\n',
                    "Z = f\"unit{'test'}\"\n", 'KERNEL_LINE_X = 1; Y = "unittest"\n',
                    'KERNEL_LINE_X = Y = "unittest"\n'):
            text = self.scanned(bad)
            self.assertTrue(any(w in text for w in self.WORDS), bad)

    def test_sia_target_holds_what_used_to_be_hardcoded(self):
        raw = (Path(target.DIR) / "sia.json").read_text(encoding="utf-8")
        for word in ("docs/agents/lessons.md", "换上新版本"):
            self.assertIn(word, raw)
        self.assertEqual(json.loads(raw)["name"], "SIA")

    def test_default_role_file_has_no_sia_target_words(self):
        raw = (Path(workflow.__file__).parent / "definitions" / "default.roles.json").read_text(encoding="utf-8")
        for word in ("lessons.md", "你是 SIA 的", "运行版本", "换上"):
            self.assertNotIn(word, raw)


if __name__ == "__main__":
    unittest.main()
