"""#610：kernel-line 的单，动手方和把关方的说明里写明不跑全量测试；其他单不出现。#796：只跑新增的测试，没有必跑的固定组。"""
import importlib.util
import pathlib
import unittest
from unittest import mock

from sia import workflow
from sia.tests.test_workflow import IMPL, call, kernel

PROJECT = {"name": "front", "repo": "someone/sia-front", "branch": "main",
           "check": ["npm", "test"], "check_text": "npm test", "empty": False}

MARK = "不跑全量测试"
WHY = "30 分钟上限"
# 静态把关收的十五个标点，在这里另抄一份：内核的文档归内核改写，不拿它的措辞来对。
PUNCTUATION = "、。，：；（）“”‘’—…《》"


def decide(*history, item=None):
    return workflow.decide({"mode": "work", "request": "加一条命令", "item": item, "history": list(history)})


def item(labels):
    return {"number": 610, "title": "t", "body": "b", "labels": labels}


def implementer_prompt(it):
    return decide(item=it)["next"]["prompt"]


def reviewer_prompt(it):
    return workflow._review_prompt(it, "work")


class KernelLineTestScope(unittest.TestCase):
    def test_kernel_line_item_gets_rule_in_both_roles(self):
        for labels in (["kernel-line"], [{"name": "kernel-line"}, {"name": "x"}]):
            it = item(labels)
            for p in (implementer_prompt(it), reviewer_prompt(it)):
                self.assertIn(MARK, p)
                self.assertIn(WHY, p)
        self.assertIn("没跑哪些", reviewer_prompt(item(["kernel-line"])))
        self.assertIn("不在基线上跑全量", reviewer_prompt(item(["kernel-line"])))

    def test_other_items_do_not_get_it(self):
        for it in (None, {"number": 1, "title": "t", "body": "b"}, item([]), item(["bug"]), item([{"name": "bug"}])):
            for p in (implementer_prompt(it), reviewer_prompt(it)):
                self.assertNotIn(MARK, p)
                self.assertNotIn(WHY, p)

    def test_other_items_brief_is_unchanged(self):
        self.assertEqual(workflow._role_brief(workflow.REVIEWER, item(["bug"])), workflow.ROLE_BRIEF[workflow.REVIEWER])
        self.assertEqual(workflow._role_brief(workflow.IMPLEMENTER), workflow.ROLE_BRIEF[workflow.IMPLEMENTER])

    def test_project_run_never_gets_rule(self):
        # #611 第 2 条：外部项目那份对象说明下，即使带 kernel-line 标签也不加
        for labels in (["kernel-line", "project:x"], [{"name": "kernel-line"}, {"name": "project:x"}],
                       [{"name": "kernel-line"}]):
            it = item(labels)
            msg = {"mode": "work", "request": "做一个登录页", "item": it, "project": PROJECT}
            hand, rc = call(IMPL, {"handoff": "review"}), kernel("review_copy")
            first = workflow.decide({**msg, "history": []})["next"]["prompt"]
            review = workflow.decide({**msg, "history": [hand, rc]})["next"]["prompt"]
            for p in (first, review):
                self.assertNotIn(MARK, p)
                self.assertNotIn(WHY, p)


class KernelLineCharRule(unittest.TestCase):
    """#624：静态把关收哪些字符，写进两个角色的说明；名单和 kernel/kernel_line.py 一致。"""

    def test_list_matches_kernel_constant(self):
        self.assertEqual(len(workflow.KERNEL_LINE_PUNCTUATION), 15)
        self.assertEqual(len(workflow._PUNCT_NAMES), 15)
        self.assertEqual(workflow.KERNEL_LINE_PUNCTUATION, PUNCTUATION)
        src = pathlib.Path(__file__).resolve().parents[2] / "kernel" / "kernel_line.py"
        if not src.exists():
            self.skipTest("没有 kernel/kernel_line.py，未和内核常量 ALLOWED_PUNCTUATION 比对")
        spec = importlib.util.spec_from_file_location("kernel_line_for_624", src)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        self.assertEqual(set(mod.ALLOWED_PUNCTUATION), set(workflow.KERNEL_LINE_PUNCTUATION))

    def test_one_wrong_character_in_the_list_is_caught(self):
        with mock.patch.object(workflow, "KERNEL_LINE_PUNCTUATION", PUNCTUATION[:-1] + "〉"):
            result = unittest.TestResult()
            KernelLineCharRule("test_list_matches_kernel_constant").run(result)
        self.assertEqual((len(result.failures), len(result.errors)), (1, 0))
        self.assertIn(PUNCTUATION, result.failures[0][1])

    def test_implementer_brief(self):
        p = implementer_prompt(item(["kernel-line"]))
        for c in workflow.KERNEL_LINE_PUNCTUATION:
            self.assertIn(c, p)
        for n in workflow._PUNCT_NAMES:
            self.assertIn(n, p)
        for w in ("方头括号", "直角引号", "全角问号和感叹号", "制表符", "别的一律拒", "每一行都算", "自查"):
            self.assertIn(w, p)

    def test_reviewer_brief(self):
        p = reviewer_prompt(item(["kernel-line"]))
        for c in workflow.KERNEL_LINE_PUNCTUATION:
            self.assertIn(c, p)
        for w in ("方头括号", "直角引号", "新加的行", "名单外的字符", "退回"):
            self.assertIn(w, p)

    def test_other_items_do_not_get_char_rule(self):
        for it in (None, item([]), item(["bug"])):
            for p in (implementer_prompt(it), reviewer_prompt(it)):
                self.assertNotIn("静态把关只收", p)
                self.assertNotIn("方头括号", p)


class KernelLineShapeRule(unittest.TestCase):
    """#629：静态把关的其余规矩写进两个角色的说明；数字和内核常量一致（文件在就比）。"""

    NUMS = {
        "KERNEL_LINE_MAX_LEADING_SPACES": ("MAX_LEADING_SPACES", 40),
        "KERNEL_LINE_MAX_INNER_SPACES": ("MAX_INNER_SPACES", 4),
        "KERNEL_LINE_MAX_LINE_CHARS": ("MAX_REVIEW_LINE_CHARS", 160),
        "KERNEL_LINE_MAX_CHANGED_FILES": ("MAX_CHANGED_FILES", 20),
        "KERNEL_LINE_MAX_DIFF_LINES": ("MAX_CORE_REVIEW_LINES", 900),
    }

    def test_numbers(self):
        for ours, (_, value) in self.NUMS.items():
            self.assertEqual(getattr(workflow, ours), value)

    def test_numbers_match_kernel_when_present(self):
        src = pathlib.Path(__file__).resolve().parents[2] / "kernel" / "kernel_line.py"
        if not src.exists():
            self.skipTest("实例里没有 kernel/kernel_line.py，没和内核常量比对")
        spec = importlib.util.spec_from_file_location("kernel_line_for_629", src)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        for ours, (theirs, _) in self.NUMS.items():
            self.assertEqual(getattr(workflow, ours), getattr(mod, theirs))

    def test_both_roles_get_every_rule(self):
        words = ("40 个", "悬挂缩进", "局部变量", "4 个", "4 或 8 格", "160 格", "中文字算两格",
                 "一行只写一条语句", "不用分号连写", "20 个", "符号链接", "空目录",
                 "可执行权限", "BOM", "coding", "900 行", "tests/added/", "标准库", "相对导入", "import *")
        for p in (implementer_prompt(item(["kernel-line"])), reviewer_prompt(item(["kernel-line"]))):
            for w in words:
                self.assertIn(w, p)
        self.assertIn("git diff", implementer_prompt(item(["kernel-line"])))
        self.assertIn("逐条查", reviewer_prompt(item(["kernel-line"])))

    def test_both_roles_get_env_and_forbidden_rules(self):
        # #796：原来这里还认必跑三组的命令、“必须再跑”、“结果写进说明”，那条规矩已去掉
        words = ("外层沙箱", "只能写一次性目录", "不能联网", "不能起实例", "不能按进程组杀进程", "不是 root",
                 "被跳过的新测试不算通过", "不许依赖 root、真实登录、网络、固定的系统目录归属",
                 "替换掉读它的那个调用",
                 "exec(", "eval(", "compile(", "importlib", "__import__", "不在自己的进程里加载或执行代码")
        for p in (implementer_prompt(item(["kernel-line"])), reviewer_prompt(item(["kernel-line"]))):
            for w in words:
                self.assertIn(w, p)

    def test_deleting_any_extra_rule_is_caught(self):
        for part in (workflow.KERNEL_LINE_OWN_TESTS_RULE, workflow.KERNEL_LINE_ENV_RULE,
                     workflow.KERNEL_LINE_FORBIDDEN_RULE):
            for role in (workflow.IMPLEMENTER, workflow.REVIEWER):
                self.assertIn(part, workflow.KERNEL_LINE_TEST_RULE[role])
        for it in (None, item([]), item(["bug"])):
            for p in (implementer_prompt(it), reviewer_prompt(it)):
                self.assertNotIn("必跑的三组测试", p)
                self.assertNotIn("没有必跑的固定测试组", p)
                self.assertNotIn("__import__", p)

    def test_deleting_statement_rule_is_caught(self):
        # 删掉第 4 条后，字符规矩里仍有“分号”，所以检查必须认完整的规矩句
        stripped = workflow.KERNEL_LINE_SHAPE_RULE.replace("4. 一行只写一条语句，不用分号连写。\n", "")
        self.assertNotEqual(stripped, workflow.KERNEL_LINE_SHAPE_RULE)
        self.assertIn("分号", workflow.KERNEL_LINE_CHAR_RULE)
        self.assertNotIn("一行只写一条语句", stripped)
        self.assertNotIn("不用分号连写", stripped)

    def test_other_items_unchanged(self):
        for it in (None, item([]), item(["bug"])):
            for p in (implementer_prompt(it), reviewer_prompt(it)):
                self.assertNotIn("悬挂缩进", p)
                self.assertNotIn("900 行", p)

    def test_rule_text_obeys_its_own_rules(self):
        text = workflow.KERNEL_LINE_SHAPE_RULE
        bad = chr(0x300c) + chr(0x300d) + chr(0x3010) + chr(0x3011) + chr(0xff1f) + chr(0xff01) + chr(9)
        for c in bad:
            self.assertNotIn(c, text)


class KernelLineEnvFailures(unittest.TestCase):
    """#760：说明写明哪类失败是实例环境造成的、该怎么办。#796 去掉必跑三组后，只留和三组无关的那一类。"""

    def prompts(self):
        it = item(["kernel-line"])
        return implementer_prompt(it), reviewer_prompt(it)

    def test_env_failures_are_named_and_no_false_claim_about_speed(self):
        # #796：原来还认 .sia-kernel.json（tests.test_seed_project 专有的那一类），随三组一起去掉
        for p in self.prompts():
            self.assertNotIn("都很快", p)
            for w in ("退出码 71", "本环境跑不了", "基线上重跑", "别的失败照旧算数"):
                self.assertIn(w, p)

    def test_other_items_do_not_get_env_failure_text(self):
        for it in (None, item([]), item(["bug"])):
            for p in (implementer_prompt(it), reviewer_prompt(it)):
                self.assertNotIn("退出码 71", p)
                self.assertNotIn("本环境跑不了", p)


class KernelLineNoFixedGroups(unittest.TestCase):
    """#796：交给 Kernel 改动的动手方和把关方的文字里，没有哪一句要求再跑固定的三组测试；改说只跑新增的测试。"""

    GROUPS = ("tests.test_boundaries", "tests.test_seed_project", "tests.test_kernel_line")
    OLD_WORDS = ("必跑的三组", "必须再跑", "这三组", "改了哪个模块跑哪个模块的测试")

    def texts(self):
        it = item(["kernel-line"])
        hand, rc = call(IMPL, {"handoff": "review"}), kernel("review_copy")
        review = decide(hand, rc, item=it)["next"]["prompt"]
        return {
            "动手方第一轮": implementer_prompt(it),
            "把关方（_review_prompt）": reviewer_prompt(it),
            "把关方（decide）": review,
            "动手方角色说明": workflow._role_brief(workflow.IMPLEMENTER, it),
            "把关方角色说明": workflow._role_brief(workflow.REVIEWER, it),
        }

    def test_review_prompt_from_decide_is_the_kernel_line_one(self):
        self.assertIn(MARK, self.texts()["把关方（decide）"])

    def test_no_text_asks_for_the_three_groups(self):
        for name, p in self.texts().items():
            for w in self.GROUPS + self.OLD_WORDS:
                self.assertNotIn(w, p, f"{name} 里还有 {w}")

    def test_no_constant_names_the_three_groups(self):
        for name in dir(workflow):
            value = getattr(workflow, name)
            if name.startswith("KERNEL_LINE_") and isinstance(value, str):
                for g in self.GROUPS:
                    self.assertNotIn(g, value, f"workflow.{name} 里还有 {g}")
        self.assertFalse(hasattr(workflow, "KERNEL_LINE_MUST_RUN"))
        self.assertFalse(hasattr(workflow, "KERNEL_LINE_MUST_RUN_RULE"))

    def test_both_roles_are_told_what_to_run_instead(self):
        for name, p in self.texts().items():
            for w in ("只跑这次改动新增的测试", "tests/added/ 下的文件", "改动过的测试文件里新加的测试",
                      "单跑一个测试", "没有必跑的固定测试组", "审查通过之后的检查", "才是关口"):
                self.assertIn(w, p, f"{name} 里没有 {w}")

    def test_reviewer_is_pointed_at_the_kernels_note(self):
        p = reviewer_prompt(item(["kernel-line"]))
        self.assertIn("内核在审查前已经跑过", p)
        self.assertIn("写在它给你的说明里", p)


class KernelLineBugfixStep5(unittest.TestCase):
    """#798：kernel-line 的修毛病单，第 5 步不再叫动手方另跑相关测试；别的单逐字不变。"""

    OLD_STEP5 = "5. 再跑同一条命令，确认通过，把输出原样留下；然后跑相关测试。"
    NEW_STEP5 = "5. 再跑同一条命令，确认通过，把输出原样留下；别的测试照上面 kernel-line 的规矩跑，不另跑相关测试。"
    BUGFIX_HEAD = "这张单是修毛病的单"

    def test_kernel_line_bugfix_item_gets_one_story_about_tests(self):
        for labels in (["kernel-line", "bug"], [{"name": "bug"}, {"name": "kernel-line"}]):
            p = implementer_prompt(item(labels))
            self.assertNotIn("然后跑相关测试", p)
            self.assertIn("不另跑相关测试", p)
            self.assertIn("不用再跑别的", p)
            self.assertIn("再跑同一条命令，确认通过，把输出原样留下", p)
            self.assertEqual(p.count("\n5. 再跑同一条命令"), 1)
            self.assertIn("\n" + self.NEW_STEP5 + "\n", p)

    def test_kernel_line_bugfix_marked_in_body_gets_the_same(self):
        it = {"number": 798, "title": "t", "body": "b\n类型：修毛病\n", "labels": ["kernel-line"]}
        p = implementer_prompt(it)
        self.assertNotIn("然后跑相关测试", p)
        self.assertIn("\n" + self.NEW_STEP5 + "\n", p)

    def test_kernel_line_bugfix_only_step5_differs(self):
        brief = workflow._role_brief(workflow.IMPLEMENTER, item(["kernel-line", "bug"]))
        self.assertEqual(brief, workflow.ROLE_BRIEF[workflow.IMPLEMENTER]
                         + "\n" + workflow.KERNEL_LINE_TEST_RULE[workflow.IMPLEMENTER]
                         + "\n" + workflow.BUGFIX_IMPLEMENTER_RULE.replace(self.OLD_STEP5, self.NEW_STEP5))

    def test_plain_bugfix_item_is_unchanged(self):
        self.assertEqual(workflow.BUGFIX_IMPLEMENTER_RULE.count("\n" + self.OLD_STEP5 + "\n"), 1)
        for labels in (["bug"], [{"name": "bug"}]):
            # #828：不带 kernel-line 的修毛病单改用英文短说明，长说明的这一段只由 _role_brief 给出
            self.assertNotIn("不另跑相关测试", implementer_prompt(item(labels)))
            self.assertEqual(workflow._role_brief(workflow.IMPLEMENTER, item(labels)),
                             workflow.ROLE_BRIEF[workflow.IMPLEMENTER] + "\n" + workflow.BUGFIX_IMPLEMENTER_RULE)

    def test_kernel_line_item_that_is_not_a_bugfix_is_unchanged(self):
        it = item(["kernel-line"])
        p = implementer_prompt(it)
        self.assertNotIn(self.BUGFIX_HEAD, p)
        self.assertNotIn("跑相关测试", p)
        self.assertEqual(workflow._role_brief(workflow.IMPLEMENTER, it),
                         workflow.ROLE_BRIEF[workflow.IMPLEMENTER]
                         + "\n" + workflow.KERNEL_LINE_TEST_RULE[workflow.IMPLEMENTER])

    def test_project_run_keeps_the_old_step5(self):
        # 同时标了外部项目和 kernel-line 的单不附 kernel-line 的测试规矩，第 5 步也不变
        it = item(["kernel-line", "project:x", "bug"])
        msg = {"mode": "work", "request": "做一个登录页", "item": it, "project": PROJECT, "history": []}
        p = workflow.decide(msg)["next"]["prompt"]
        self.assertNotIn(MARK, p)
        self.assertIn(workflow.BUGFIX_IMPLEMENTER_RULE, p)
        self.assertNotIn("不另跑相关测试", p)


if __name__ == "__main__":
    unittest.main()
