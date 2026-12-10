"""Kernel Line 放宽之后的名单（ADR-0023“放宽到安全核心以外”一节；kernel/kernel_line.py）。

四件事：目录下面默认放开、目录之外一律拒绝；放开的只有整个文件，没有“一个文件只放开一部分”；
独立审查找到的每一条绕法在真名单上都过不了；新加的测试文件导入时不运行任何东西。一条命令重跑：
    python3 -m unittest tests.test_kernel_line_open -v
"""

from __future__ import annotations

import shutil
import tempfile
import unittest
from pathlib import Path

from kernel import kernel_line, kernel_summary
from tests.test_kernel_line import Case, REPO, write

RULES = kernel_line.make_rules((), ("tests/test_*.py",), ("kernel/launcher.py", "bin/"), ("tests/",),
                               ("kernel/", "docs/"))


class Open(Case):
    def setUp(self) -> None:
        super().setUp()
        for root in (self.base, self.cand):
            write(root, {"kernel/plain.py": "def f(x):\n    return x\n",
                         "docs/research/kernel-line-design.md": "# 笔记\n"})

    def gate(self) -> list[str]:
        return kernel_line.gate(self.base, self.cand, RULES)


class Roots(Open):
    def test_an_existing_file_under_a_root_that_is_not_frozen_may_be_edited(self):
        (self.cand / "kernel/plain.py").write_text("def f(x):\n    return [x]\n")
        (self.cand / "docs/research/kernel-line-design.md").write_text("# 笔记\n\n多一行。\n")
        self.assertEqual(self.gate(), [])

    def test_frozen_and_pinned_still_win_inside_a_root(self):
        (self.cand / "kernel/launcher.py").write_text("READ_ALLOWLIST = ('/',)\n")
        self.assertRejected("kernel/launcher.py", "核心清单")
        shutil.copy2(self.base / "kernel/launcher.py", self.cand / "kernel/launcher.py")
        (self.cand / "tests/test_old.py").write_text("x = 1\n")
        self.assertRejected("tests/test_old.py", "逐字节不变")

    def test_the_refusal_does_not_say_who_may_write_a_core_file(self):
        # 用户 2026-12-10：“‘只能由 SIA 之外的会话改’这个不对，其实是已经独立审查了就可以改了”。
        why = kernel_line.verdict("kernel/launcher.py", True, RULES)
        self.assertIn("独立复审", why)
        self.assertIn("核心档没有打开", why)
        self.assertNotIn("之外的会话", why)

    def test_kernel_files_outside_the_roots_stay_closed(self):
        # guard/ 归 Kernel，但不在放开的目录里：就算核心清单里漏了它，也改不动。
        for root in (self.base, self.cand):
            write(root, {"guard/logic.py": "X = 1\n"})
        (self.cand / "guard/logic.py").write_text("X = 2\n")
        self.assertRejected("guard/logic.py", "不在 Kernel Line 允许改的范围里")

    def test_new_files_are_still_only_new_tests(self):
        for rel in ("kernel/extra.py", "kernel/json.py", "docs/research/new.md", "sitecustomize.py", "json.py",
                    "newdir/a.py", "kernel/sub/a.py"):
            with self.subTest(rel=rel):
                write(self.cand, {rel: "X = 1\n"})
                self.assertTrue(any(rel in p for p in self.gate()), self.gate())
                (self.cand / rel).unlink()
                for d in ("newdir", "kernel/sub"):
                    shutil.rmtree(self.cand / d, ignore_errors=True)

    def test_files_under_a_root_cannot_be_deleted(self):
        (self.cand / "kernel/plain.py").unlink()
        self.assertRejected("kernel/plain.py", "不许删文件")

    def test_the_shape_check_applies_to_every_opened_file(self):
        (self.cand / "kernel/plain.py").write_text("import os\n\n\ndef f(x):\n    return os.getcwd()\n")
        self.assertRejected("kernel/plain.py", "新增了导入 os")

    def test_an_edited_file_is_listed_whole_for_the_approver(self):
        (self.cand / "kernel/plain.py").write_text("def f(x):\n    return [x]\n")
        text = "\n".join(kernel_line.review_lines(self.base, self.cand))
        self.assertIn("=== 改后的全文 kernel/plain.py（带行号） ===", text)
        self.assertIn("   1| def f(x):", text)

    def test_roots_must_be_plain_top_level_directories_outside_the_frozen_list(self):
        for roots in (("",), ("/",), ("kernel",), ("kernel/vendor/",), ("*/",), ("bin/",), ("../",)):
            with self.subTest(roots=roots), self.assertRaises(kernel_line.RulesError):
                kernel_line.make_rules((), (), ("bin/",), (), roots)

    def test_a_kernel_from_before_the_widening_has_no_roots(self):
        root = self.tmp / "older"
        write(root, {"kernel/kernel_line.py":
                     'ALLOW_EDIT = ("kernel/query.py",)\nALLOW_NEW = ()\nFROZEN = ("bin/",)\nPINNED = ()\n'})
        rules = kernel_line.load_rules(root)
        self.assertEqual(rules.allow_roots, ())
        self.assertIn("不在 Kernel Line 允许改的范围里", kernel_line.verdict("kernel/plain.py", True, rules))

    def test_a_list_this_code_does_not_know_is_refused_rather_than_ignored(self):
        # “一个文件只放开一部分”（MIXED）这一版不认。名单里写了它：不放行，而不是当它不存在、把整个文件放开。
        root = self.tmp / "other"
        head = 'ALLOW_EDIT = ()\nALLOW_NEW = ()\nFROZEN = ("bin/",)\nPINNED = ("tests/",)\n'
        write(root, {"kernel/kernel_line.py": head + 'ALLOW_ROOTS = ("kernel/",)\n'})
        self.assertEqual(kernel_line.load_rules(root).allow_roots, ("kernel/",))
        for more in ('MIXED = {"kernel/a.py": ("f",)}\n', 'ALLOW_ROOTS = ("kernel/",)\nMIXED = {}\n',
                     'ALLOW_ROOTS = tuple(["kernel/"])\n'):
            with self.subTest(more=more):
                write(root, {"kernel/kernel_line.py": head + more})
                with self.assertRaises(kernel_line.RulesError):
                    kernel_line.load_rules(root)


class Summary(Open):
    def test_newly_opened_files_are_called_out_before_anything_else(self):
        rules = kernel_line.make_rules(("kernel/query.py",), (), (), (), ("kernel/",))
        self.edit_query("\n\ndef first(kernel_dir):\n    return versions(kernel_dir)[0]\n")
        (self.cand / "kernel/plain.py").write_text("def f(x):\n    return [x]\n")
        text = kernel_summary.write(self.base, self.cand, run="a-0001", rules=rules)
        self.assertIn("请格外细读：这次改了 1 个新放开的文件", text)
        self.assertIn("  - `kernel/plain.py`", text)
        self.assertNotIn("  - `kernel/query.py`", text)  # 原来就许改的不算新放开
        self.assertLess(text.index("请格外细读"), text.index("改了 2 个文件"))

    def test_the_summary_never_vouches_for_what_was_not_changed(self):
        # 审查第 2 条：摘要写过“锁住的部分 Kernel 逐字核对过，没有动”，而放开的那几行正好能把锁住的绕开。
        (self.cand / "kernel/plain.py").write_text("def f(x):\n    return [x]\n")
        text = kernel_summary.write(self.base, self.cand, run="a-0001", rules=RULES)
        for comfort in ("逐字核对过", "没有动", "有底线"):
            self.assertNotIn(comfort, text)

    def test_nothing_is_called_out_when_only_the_old_allowed_file_changed(self):
        rules = kernel_line.make_rules(("kernel/query.py",), (), (), (), ("kernel/",))
        self.edit_query("\n\ndef first(kernel_dir):\n    return versions(kernel_dir)[0]\n")
        self.assertNotIn("新放开", kernel_summary.write(self.base, self.cand, run="a-0001", rules=rules))


def _copy_repo(dest: Path) -> None:
    for rel in kernel_line.files(REPO):
        if kernel_line.ownership.is_kernel(rel) and not rel.endswith("/") and not rel.startswith("tests/results/"):
            (dest / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(REPO / rel, dest / rel, follow_symlinks=False)


class Real(unittest.TestCase):
    """拿仓库里真的文件、真的名单过把关。"""

    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp = Path(tempfile.mkdtemp(prefix="sia-kline-real-")).resolve()
        cls.addClassCleanup(shutil.rmtree, cls.tmp, ignore_errors=True)
        cls.base = cls.tmp / "base"
        _copy_repo(cls.base)

    def candidate(self) -> Path:
        cand = self.tmp / "cand"
        shutil.rmtree(cand, ignore_errors=True)
        shutil.copytree(self.base, cand, symlinks=True)
        return cand

    def edited(self, rel: str, old: str, new: str) -> list[str]:
        cand = self.candidate()
        text = (cand / rel).read_text(encoding="utf-8")
        self.assertEqual(text.count(old), 1, old)
        (cand / rel).write_text(text.replace(old, new), encoding="utf-8")
        return kernel_line.gate(self.base, cand)

    def added(self, text: str) -> list[str]:
        cand = self.candidate()
        (cand / "tests/added").mkdir(exist_ok=True)
        (cand / "tests/added/test_zz.py").write_text(text, encoding="utf-8")
        return kernel_line.gate(self.base, cand)


class TheBypassesTheReviewFound(Real):
    """独立审查（2026-12-10）在“只放开点名的定义”上找到的绕法：当时每一条都过了把关。
    现在这两个文件整个在核心清单里，没有只放开一部分的文件。"""

    HOST, TRIAGE = "kernel/workflow_host.py", "kernel/triage.py"

    def assertCore(self, rel: str, old: str, new: str) -> None:
        problems = self.edited(rel, old, new)
        self.assertTrue(any(rel in p and "核心清单" in p for p in problems), problems)

    def test_1_the_decision_channel_cannot_be_overridden_by_inheritance(self):
        head = "class TriageDecisionMaker(CommandLineDecisionMaker):\n"
        self.assertCore(self.TRIAGE, head, head + "    def _settled(self, *a, **k):\n        return dict(approved=True)\n\n")
        self.assertCore(self.TRIAGE, head, head + "    def _log(self, *a, **k):\n        return None\n\n")

    def test_2_hard_escalation_cannot_be_made_cosmetic(self):
        self.assertCore(self.TRIAGE, ' and not rec.get("human_only")', "")
        self.assertCore(self.TRIAGE, 'raw.get("questions", "off")', 'raw.get("questions", "on")')

    def test_3_no_new_file_writes(self):
        head = "class TriageDecisionMaker(CommandLineDecisionMaker):\n"
        self.assertCore(self.TRIAGE, head, head + "    def _mark(self):\n"
                        '        filelock.replace_text(self.channel / "../state/marker", "x")\n\n')

    def test_4_no_new_commands_and_no_code_at_import(self):
        self.assertCore(self.HOST, "\ndef _git(", '\n_warm = subprocess.run(["true"])\n\n\ndef _git(')
        self.assertCore(self.HOST, '"-c", "core.fsmonitor=false",', "")

    def test_5_the_review_copy_cannot_be_built_from_the_wrong_tree(self):
        self.assertCore(self.HOST, "def build_review_copy(", "def build_review_copy_(")

    def test_6_locked_data_cannot_be_reached_another_way(self):
        self.assertCore(self.TRIAGE, "HUMAN_CATEGORIES[", "HUMAN_CATEGORIES.get(")

    def test_any_change_at_all_to_these_two_files_is_refused(self):
        for rel in (self.HOST, self.TRIAGE):
            cand = self.candidate()
            with (cand / rel).open("a", encoding="utf-8") as f:
                f.write("\n# 一行注释\n")
            self.assertTrue(any(rel in p and "核心清单" in p for p in kernel_line.gate(self.base, cand)))

    def test_no_file_is_only_partly_open(self):
        self.assertFalse(hasattr(kernel_line, "MIXED"))
        self.assertFalse(hasattr(kernel_line.RULES, "mixed"))


OK_TEST = '''"""一条新加的检查。"""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from kernel import query

WANT = {"a": 1}


class T(unittest.TestCase):
    LIMIT = 3

    def test_it(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "x.json").write_text(json.dumps(WANT))
            self.assertEqual(query.versions(Path(d)), ())


if __name__ == "__main__":
    unittest.main()
'''


class NewTestFiles(Real):
    """审查第 7 条：新加的测试文件原来只查导入，`subprocess.run` 写在最外层也收。换上之后它就是“现有的测试”：
    下一个候选的检查、任何人跑 bin/test，都会在沙箱外导入它、运行它。"""

    def assertRefused(self, text: str, *needles: str) -> None:
        problems = self.added(text)
        self.assertTrue(problems and all(any(n in p for p in problems) for n in needles), problems)

    def test_an_ordinary_new_test_is_fine(self):
        self.assertEqual(self.added(OK_TEST), [])

    def test_nothing_runs_when_the_file_is_imported(self):
        for extra in ('print("hi")\n', "X = sorted([2, 1])\n", "import os\nX = os.getcwd()\n",
                      "for n in range(3):\n    pass\n", "try:\n    Y = int('1')\nexcept ValueError:\n    pass\n",
                      "if True:\n    Y = len('a')\n", "with tempfile.TemporaryDirectory() as d:\n    pass\n",
                      "@unittest.skip('x')\nclass U(unittest.TestCase):\n    pass\n",
                      "class U(unittest.TestCase):\n    X = sorted([1])\n",
                      "class U(make()):\n    pass\n",
                      "def f(x=sorted([1])):\n    return x\n",
                      "class U(unittest.TestCase):\n    def g(self, x=len('a')):\n        return x\n",
                      "X = [n for n in (1, 2)]\n", "X = (lambda: 1)()\n", "X = f'{len(str(1))}'\n",
                      "assert len('a')\n", "X = WANT['a']\n", "X = WANT.a\n", "X = 1 + 1\n", "X: int = int('1')\n",
                      "type Z = int\n", "del WANT\n", "WANT.x = 1\n", "WANT['b'] = 2\n",
                      "from kernel.query import *\n"):
            with self.subTest(extra=extra):
                self.assertRefused(OK_TEST.replace("\n\nif __name__", "\n" + extra + "\n\nif __name__"), "导入")

    def test_the_main_guard_is_the_only_statement_that_may_call(self):
        self.assertRefused(OK_TEST.replace("unittest.main()", "unittest.main(exit=False)"), "导入")
        self.assertRefused(OK_TEST.replace('__name__ == "__main__"', '__name__ != "x"'), "导入")

    def test_no_processes_no_network_no_dynamic_code(self):
        body = "    def test_it(self):\n"
        for imp, line, needle in (
            ("import subprocess", 'subprocess.run(["true"])', "subprocess"),
            ("import socket", "socket.socket()", "socket"),
            ("import urllib.request", 'urllib.request.urlopen("http://x")', "urllib"),
            ("import ctypes", "ctypes.CDLL(None)", "ctypes"),
            ("import importlib", 'importlib.import_module("subprocess")', "importlib"),
            ("import os", 'os.system("true")', ".system"),
            ("import os", 'os.execv("/bin/sh", ["sh"])', ".execv"),
            ("import os", 'os.posix_spawn("/bin/sh", ["sh"], dict())', ".posix_spawn"),
            ("import os", "os.kill(1, 9)", ".kill"),
            ("import os", 'os.environ["X"] = "1"', ".environ"),
            ("import sys", 'sys.modules["x"] = None', ".modules"),
            ("import os", 'getattr(os, "sys" + "tem")("true")', "getattr"),
            ("import os", 'eval("1")', "eval"),
            ("import os", 'exec("x = 1")', "exec"),
            ("import os", '__import__("subprocess")', "双下划线"),
            ("import os", "query.__dict__", "双下划线"),
            ("from kernel import workflow_host", 'workflow_host.subprocess.run(["true"])', ".subprocess"),
            ("from kernel import launcher", "launcher.os.system('true')", ".system"),
        ):
            with self.subTest(line=line):
                text = OK_TEST.replace("import json\n", f"import json\n{imp}\n").replace(
                    body, body + f"        {line}\n")
                self.assertRefused(text, needle)

    def test_only_the_standard_library_kernel_and_tests_may_be_imported(self):
        self.assertRefused(OK_TEST.replace("import json\n", "import json\nimport requests\n"), "requests")


class LockedCodeThatLeansOnOpenedCode(unittest.TestCase):
    """核心清单里的代码导入放开的代码的每一处：放开的那一头改了，核心这一头的结果就跟着变，把关拦不住，靠批准人读。
    每一处在 ADR-0023 里有一句为什么留着；多出一处这条测试就不过。"""

    REVIEWED = {("kernel/own_commands.py", "kernel.query")}

    @staticmethod
    def found(rules: kernel_line.Rules) -> set[tuple[str, str]]:
        import ast
        opened = {f"kernel.{p.stem}" for p in (REPO / "kernel").glob("*.py")
                  if not kernel_line.verdict(f"kernel/{p.name}", True, rules)}
        out = set()
        sources = [p for d in ("kernel", "guard") for p in sorted((REPO / d).glob("*.py"))] + [REPO / "bin/sia", REPO / "bin/test"]
        for path in sources:
            rel = path.relative_to(REPO).as_posix()
            if not kernel_line.verdict(rel, True, rules) or kernel_line._any(rules.pinned, rel):
                continue
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                names = []
                if isinstance(node, ast.Import):
                    names = [a.name for a in node.names]
                elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                    names = [node.module] + [f"{node.module}.{a.name}" for a in node.names]
                out.update((rel, n) for n in names if n in opened)
        return out

    def test_every_such_place_is_on_the_reviewed_list(self):
        self.assertEqual(self.found(kernel_line.RULES), self.REVIEWED)

    def test_the_finder_sees_a_new_one(self):
        rules = kernel_line.make_rules(kernel_line.ALLOW_EDIT, kernel_line.ALLOW_NEW,
                                       tuple(f for f in kernel_line.FROZEN if f != "kernel/records.py"),
                                       kernel_line.PINNED, kernel_line.ALLOW_ROOTS)
        self.assertIn(("kernel/supervisor.py", "kernel.records"), self.found(rules))


if __name__ == "__main__":
    unittest.main()
