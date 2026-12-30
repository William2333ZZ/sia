"""对象说明的检查（工作项 #497）：编排输入里 `project` 键的形状，和项目那份对象说明（target.from_project）。

项目里按 Line 包走时，两方的提示词带着项目的名字、仓库和检查命令，审查范围、change note 和收尾的说法取自项目的对象说明；
这里就在 Line 包的提示词上查：两方只看到项目的话，不出现 SIA 专有的文件名、命令和说法。
默认 Line 上（项目的单也算）两方收到的是 sia/kickoff.py 的英文短说明，全文钉在 test_kickoff.py。
"""

import ast
import json
import tempfile
import unittest
from pathlib import Path

from sia import change_note, target, workflow
from sia.tests.test_line_package import ANALYZED, FAIL as LINE_FAIL, ITEM, PASS as LINE_PASS, TRANSPILED, make_pkg
from sia.tests.test_workflow import IMPL, REV, call, kernel

PROJECT = {"name": "front", "repo": "someone/sia-front", "branch": "main",
           "check": ["npm", "test"], "check_text": "npm test", "empty": False}
SIA_ONLY = ("docs/agents/lessons.md", "CODING_STANDARDS.md", "python3 -m unittest", "防砖化", "换上新版本",
            "运行版本", "变更说明", "退回几次", "换上", "怎么收尾由你决定")
GOOD_NOTE = ("## What changed\nAdds a login page.\n\n## What ran\n12 tests passed, 2 new.\n\n"
             "## How to try it\nRun npm start and open http://localhost:3000.\n\n"
             "## What was not done\nNone: everything was done.\n")
OLD_GOOD_NOTE = "## 做了什么\n做了一个登录页。\n\n## 怎么试\n运行 npm start，打开 http://localhost:3000。\n\n## 没做什么\n无：都做了。\n"


def decide(*history, project=PROJECT, item=None):
    msg = {"mode": "work", "request": "做一个登录页", "item": item, "history": list(history)}
    if project is not None:
        msg["project"] = project
    return workflow.decide(msg)


def line_prompts(project, *histories):
    """在项目里按 test_line_package 的 Line 包走，每段历史之后下一步的提示词。"""
    with tempfile.TemporaryDirectory() as root:
        line = {"name": "demo-line", "dir": str(make_pkg(root))}
        return [workflow.decide({"mode": "work", "request": "做一个登录页", "item": ITEM, "project": project,
                                 "history": list(h), "line": line})["next"]["prompt"] for h in histories]


def six_prompts(project):
    """Line 包的两个动手站、首次审查、复审、wrapup:ok、wrapup:fail（退回到上限）六条提示。"""
    done = [ANALYZED, TRANSPILED, kernel("review_copy")]
    fail = done + [LINE_FAIL, TRANSPILED, kernel("review_copy")]
    texts = line_prompts(project, [], [ANALYZED], done, fail, done + [LINE_PASS],
                         fail + [LINE_FAIL, TRANSPILED, kernel("review_copy"), LINE_FAIL])
    return dict(zip(("first", "second", "review", "rereview", "wrapup_ok", "wrapup_fail"), texts))


def prompts(project):
    """Line 包第一站（动手方）和审查站（把关方）的提示词。"""
    p = six_prompts(project)
    return p["first"], p["review"]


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

    def test_wrapup_reminds_about_sia_line_issues_only_for_projects(self):
        p = six_prompts(PROJECT)
        for k in ("wrapup_ok", "wrapup_fail"):
            self.assertIn("[SIA]", p[k])
            self.assertIn("正文第一句", p[k])
        # SIA 自己的对象下，按自定义定义走的收尾
        for ok, verdict in ((True, "通过"), (False, "不通过")):
            self.assertNotIn("[SIA]", workflow._wrapup_prompt(verdict, ok))

    def test_empty_repo_tells_the_implementer_to_build_the_skeleton_first(self):
        skeleton = ("The repository is empty and has no commits: "
                    "first build the smallest skeleton that makes the check command run.")
        impl, _ = prompts({**PROJECT, "empty": True})
        self.assertIn(skeleton, impl)
        self.assertIn("there is no start commit", impl)
        impl, _ = prompts(PROJECT)
        self.assertNotIn(skeleton, impl)
        self.assertIn('the start commit is "start"', impl)

    def test_implementer_rules(self):
        impl, _ = prompts(PROJECT)
        self.assertIn("Check command: npm test\n"
                      "The change must pass it. Do not weaken the scripts or settings it runs to get a pass.", impl)
        self.assertIn("Do not change files under .github/; such a change is handed back.", impl)

    def test_reviewer_is_told_to_treat_check_scripts_as_part_of_the_check(self):
        _, rev = prompts(PROJECT)
        self.assertIn("Check command: npm test\nA change to the scripts or settings it runs, or to .github/, "
                      "is a change to the check: review it as one and name it in the report.", rev)

    def test_reviewer_asks_for_the_projects_change_note_in_english(self):
        _, rev = prompts(PROJECT)
        for s in ("change note", "## What changed", "## What ran", "## How to try it", "## What was not done",
                  "change_note", "PR body"):
            self.assertIn(s, rev)
        self.assertNotIn("## 退回几次", rev)
        note_part = rev[rev.index("When you pass the change"):]
        self.assertTrue(all(ord(c) < 128 for c in note_part), note_part)

    def test_file_issue_destination_is_told_as_the_kernel_does_it(self):
        wrapup = six_prompts(PROJECT)["wrapup_ok"]  # file_issue 只在收尾里提
        self.assertIn("这种单标题以“[SIA]”开头，并在正文第一句写明问题出在 SIA 的 Line 本身", wrapup)
        self.assertNotIn("标题不加项目名", wrapup)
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


class ProjectKey(unittest.TestCase):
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
        bad = GOOD_NOTE.replace("## How to try it\nRun npm start and open http://localhost:3000.\n\n", "")
        self.assertEqual(change_note.problems(bad, self.NOTE), ['section "How to try it" is missing'])

    def test_does_not_require_the_sia_only_sections(self):
        self.assertFalse(any("退回几次" in p for p in change_note.problems(GOOD_NOTE, self.NOTE)))

    def test_template_copy_is_refused(self):
        self.assertTrue(change_note.problems(self.NOTE["template"], self.NOTE))

    def test_old_chinese_three_section_note_still_passes(self):
        self.assertEqual(change_note.problems(OLD_GOOD_NOTE, self.NOTE), [])

    def test_missing_section_in_old_chinese_note_is_named(self):
        bad = OLD_GOOD_NOTE.replace("## 怎么试\n运行 npm start，打开 http://localhost:3000。\n\n", "")
        self.assertEqual(change_note.problems(bad, self.NOTE), ['section "How to try it" is missing'])

    def test_price_words_are_allowed_in_a_project_note(self):
        note = GOOD_NOTE.replace("Adds a login page.", "Adds a login page, priced at 12 yuan.")
        self.assertEqual(change_note.problems(note, self.NOTE), [])

    def test_sia_change_note_rules_are_unchanged_by_default(self):
        self.assertTrue(change_note.problems(GOOD_NOTE))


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
        self.assertIn("换上新版本", raw)
        self.assertEqual(json.loads(raw)["name"], "SIA")


class TargetDescriptionShape(unittest.TestCase):
    def test_optional_string_fields_must_be_strings_when_present(self):
        for key in ("wrapup_extra", "source_close"):
            for bad in (["x"], None, 3):
                with self.assertRaises(target.TargetError):
                    target._validate({**target.SIA, key: bad}, "测试")
            target._validate({**target.SIA, key: "ok"}, "测试")
        target._validate({k: v for k, v in target.SIA.items() if k != "wrapup_extra"}, "测试")


class TargetErrorTexts(unittest.TestCase):
    def test_each_wrong_input_gives_its_english_text(self):
        cases = [
            (lambda: target._validate({k: v for k, v in target.SIA.items() if k != "review_range"}, "SIA"),
             "the target description of SIA has missing or wrong fields (review_range)"),
            (lambda: target._validate({**target.SIA, "wrapup_extra": 3, "note": "x"}, "SIA"),
             "the target description of SIA has missing or wrong fields (wrapup_extra, note)"),
            (lambda: target._validate({k: v for k, v in target._load("project.json").items() if k != "note"},
                                       f"the project {PROJECT['name']}"),
             "the target description of the project front has missing or wrong fields (note)"),
            (lambda: target._validate({**target.SIA, "review_range": 3}, "SIA"),
             "the target description of SIA has missing or wrong fields (review_range)"),
            (lambda: target.from_project(None), "project must be an object"),
            (lambda: target.from_project([PROJECT]), "project must be an object"),
            (lambda: target.from_project({k: v for k, v in PROJECT.items() if k != "check_text"}),
             "check_text of project is missing or wrong (it has to be text that is not empty)"),
            (lambda: target.from_project({**PROJECT, "name": ""}),
             "name of project is missing or wrong (it has to be text that is not empty)"),
            (lambda: target.from_project({**PROJECT, "check": "npm test"}),
             "check of project is missing or wrong (it has to be a list)"),
            (lambda: target.from_project({**PROJECT, "empty": "false"}),
             "empty of project is missing or wrong (it has to be true or false)"),
        ]
        for call, text in cases:
            with self.subTest(text=text):
                with self.assertRaises(target.TargetError) as cm:
                    call()
                self.assertEqual(str(cm.exception), text)


if __name__ == "__main__":
    unittest.main()
