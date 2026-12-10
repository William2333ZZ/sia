"""Kernel Line 放宽之后的名单（ADR-0023“放宽到安全核心以外”一节；kernel/kernel_line.py）。

三件事：目录下面默认放开、目录之外一律拒绝；只放开一部分的文件（MIXED）里锁住的定义动不了；
仓库里这份真名单锁住了该锁的。一条命令重跑：
    python3 -m unittest tests.test_kernel_line_open -v
"""

from __future__ import annotations

import ast
import shutil
import unittest
from pathlib import Path

from kernel import kernel_line, kernel_summary
from tests.test_kernel_line import BASE, Case, REPO, write

HOST = '''"""一个底线和别的东西写在一起的文件。"""
import json

LIMIT = 3
WORDS = ["a", "b"]


def locked(x):
    return helper(x) + LIMIT + len(WORDS)


def helper(x):
    return sorted(x)[0]


def free(x):
    return json.dumps(x)
'''

RULES = kernel_line.make_rules((), ("tests/test_*.py",), ("kernel/launcher.py", "bin/"), ("tests/",),
                               ("kernel/", "docs/"), {"kernel/host.py": ("free",)})


class Open(Case):
    def setUp(self) -> None:
        super().setUp()
        for root in (self.base, self.cand):
            write(root, {"kernel/host.py": HOST, "kernel/plain.py": "def f(x):\n    return x\n",
                         "docs/research/kernel-line-design.md": "# 笔记\n"})

    def gate(self) -> list[str]:
        return kernel_line.gate(self.base, self.cand, RULES)

    def host(self, text: str) -> None:
        (self.cand / "kernel/host.py").write_text(text, encoding="utf-8")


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
        self.assertIn("还没有接通", why)
        self.assertNotIn("之外的会话", why)

    def test_kernel_files_outside_the_roots_stay_closed(self):
        # guard/ 归 Kernel，但不在放开的目录里：就算核心清单里漏了它，也改不动。
        for root in (self.base, self.cand):
            write(root, {"guard/logic.py": "x = 1\n"})
        (self.cand / "guard/logic.py").write_text("x = 2\n")
        self.assertRejected("guard/logic.py", "不在 Kernel Line 允许改的范围里")

    def test_new_files_are_still_only_new_tests(self):
        for rel in ("kernel/extra.py", "kernel/json.py", "docs/research/new.md", "docs/adr/0099-x.md", "newdir/x.py",
                    "json.py", "sitecustomize.py", "kernel/sub/x.py"):
            with self.subTest(rel=rel):
                write(self.cand, {rel: "x = 1\n"})
                self.assertRejected(rel)
                (self.cand / rel).unlink()
                for d in ("newdir", "kernel/sub"):
                    shutil.rmtree(self.cand / d, ignore_errors=True)

    def test_files_under_a_root_cannot_be_deleted(self):
        (self.cand / "kernel/plain.py").unlink()
        self.assertRejected("kernel/plain.py", "不许删")

    def test_the_shape_check_applies_to_every_opened_file(self):
        (self.cand / "kernel/plain.py").write_text("import os\n\n\ndef f(x):\n    return os.getcwd()\n")
        self.assertRejected("kernel/plain.py", "新增了导入 os")

    def test_odd_characters_already_in_a_file_do_not_block_edits_elsewhere_in_it(self):
        old = 'ARROW = "a \u2192 b"\n\n\ndef f(x):\n    return x\n'
        for root in (self.base, self.cand):
            (root / "kernel/plain.py").write_text(old, encoding="utf-8")
        (self.cand / "kernel/plain.py").write_text(old.replace("return x", "return [x]"), encoding="utf-8")
        self.assertEqual(self.gate(), [])
        # 新写的行里照旧不许有；把原来那一行改一个字，它也算新写的。
        (self.cand / "kernel/plain.py").write_text(old.replace("return x", "return 'x \u2192 y'"), encoding="utf-8")
        self.assertRejected("kernel/plain.py:5", "U+2192")
        (self.cand / "kernel/plain.py").write_text(old.replace("a \u2192 b", "a \u2192 c"), encoding="utf-8")
        self.assertRejected("kernel/plain.py:1", "U+2192")
        (self.cand / "kernel/plain.py").write_text(old + "\u0430 = 1\n", encoding="utf-8")  # 西里尔字母当变量名
        self.assertRejected("kernel/plain.py:6")

    def test_roots_must_be_plain_top_level_directories_outside_the_frozen_list(self):
        for roots in (("",), ("/",), ("kernel",), ("kernel/vendor/",), ("*/",), ("bin/",), ("../",)):
            with self.subTest(roots=roots), self.assertRaises(kernel_line.RulesError):
                kernel_line.make_rules((), (), ("bin/",), (), roots)

    def test_a_kernel_from_before_the_widening_has_no_roots(self):
        root = self.tmp / "older"
        write(root, {"kernel/kernel_line.py":
                     'ALLOW_EDIT = ("kernel/query.py",)\nALLOW_NEW = ()\nFROZEN = ("bin/",)\nPINNED = ()\n'})
        rules = kernel_line.load_rules(root)
        self.assertEqual((rules.allow_roots, rules.mixed), ((), ()))
        self.assertIn("不在 Kernel Line 允许改的范围里", kernel_line.verdict("kernel/plain.py", True, rules))

    def test_the_new_lists_are_read_as_literals_too(self):
        root = self.tmp / "newer"
        head = 'ALLOW_EDIT = ()\nALLOW_NEW = ()\nFROZEN = ("bin/",)\nPINNED = ("tests/",)\nALLOW_ROOTS = ("kernel/",)\n'
        write(root, {"kernel/kernel_line.py": head + 'MIXED = {"kernel/a.py": ("f",)}\n'})
        self.assertEqual(kernel_line.load_rules(root).open_names("kernel/a.py"), ("f",))
        for bad in ('MIXED = {"bin/sia.py": ("f",)}\n', 'MIXED = {"tests/test_a.py": ("f",)}\n',
                    'MIXED = {"guard/a.py": ("f",)}\n', 'MIXED = {"kernel/a.py": ("not a name",)}\n',
                    'MIXED = {"kernel/a.md": ("f",)}\n', 'MIXED = dict(a=1)\n', 'MIXED = ("kernel/a.py",)\n'):
            with self.subTest(bad=bad):
                write(root, {"kernel/kernel_line.py": head + bad})
                with self.assertRaises(kernel_line.RulesError):
                    kernel_line.load_rules(root)


class Mixed(Open):
    def test_the_opened_definition_may_change_and_new_helpers_may_be_added(self):
        self.host(HOST.replace("return json.dumps(x)", "return json.dumps(extra(x))")
                  + "\n\ndef extra(x):\n    return [x, locked(x)]\n")
        self.assertEqual(self.gate(), [])

    def test_every_way_of_changing_a_locked_definition_is_refused(self):
        cases = {
            "改锁住的函数": HOST.replace("return helper(x) + LIMIT", "return LIMIT"),
            "改它用到的函数": HOST.replace("return sorted(x)[0]", "return sorted(x)[1]"),
            "改它用到的数": HOST.replace("LIMIT = 3", "LIMIT = 4"),
            "去掉它": HOST.replace("def helper(x):\n    return sorted(x)[0]\n\n\n", ""),
            "在后面重新定义": HOST + "\n\ndef locked(x):\n    return 0\n",
            "在后面重新赋值": HOST + "\n\nlocked = free\n",
            "在放开的函数里声明 global": HOST.replace("    return json.dumps(x)",
                                               "    global LIMIT\n    LIMIT = x\n    return json.dumps(x)"),
            "del": HOST + "\n\ndel helper\n",
            "套一层 if 再绑定": HOST + "\n\nif LIMIT:\n    helper = free\n",
            "加装饰器": HOST.replace("def locked(x):", "@free\ndef locked(x):"),
            "调换顺序": HOST.replace('LIMIT = 3\nWORDS = ["a", "b"]', 'WORDS = ["a", "b"]\nLIMIT = 3'),
            "加一条不绑定名字的顶层语句": HOST + "\n\nfree(locked)\n",
            "改文件开头的说明": HOST.replace("写在一起的文件", "写在一起的 文件"),
        }
        for what, text in cases.items():
            with self.subTest(what=what):
                self.host(text)
                self.assertRejected("kernel/host.py", "只放开了 free")

    def test_a_new_top_level_name_may_not_shadow_what_locked_code_uses(self):
        for name in ("len", "sorted", "print", "x"):
            with self.subTest(name=name):
                self.host(HOST + f"\n\ndef {name}(v):\n    return v\n")
                self.assertRejected(f"新加的顶层名字 {name}", "盖住")

    def test_opened_code_may_not_start_using_locked_data(self):
        self.host(HOST.replace("return json.dumps(x)", "return json.dumps(WORDS)"))
        self.assertRejected("新用到了锁住的数据 WORDS")

    def test_calling_a_locked_function_from_opened_code_is_fine(self):
        self.host(HOST.replace("return json.dumps(x)", "return json.dumps(locked(x))"))
        self.assertEqual(self.gate(), [])

    def test_a_base_that_cannot_be_parsed_refuses(self):
        (self.base / "kernel/host.py").write_text("def (\n")
        self.host(HOST)
        self.assertRejected("kernel/host.py", "没法核对锁住的部分")

    def test_a_statement_binding_a_locked_and_an_opened_name_together_is_locked(self):
        both = HOST + "\n\nfree2, LIMIT2 = 1, 2\n"
        (self.base / "kernel/host.py").write_text(both)
        rules = kernel_line.make_rules((), (), (), (), ("kernel/",), {"kernel/host.py": ("free", "free2")})
        self.host(both.replace("free2, LIMIT2 = 1, 2", "free2, LIMIT2 = 1, 3"))
        self.assertTrue(any("只放开了" in p for p in kernel_line.gate(self.base, self.cand, rules)))


class WhatTheApproverReads(Open):
    def lines(self) -> list[str]:
        return kernel_line.review_lines(self.base, self.cand, RULES)

    def test_a_partly_opened_file_lists_only_the_definitions_that_moved_in_full(self):
        self.host(HOST.replace("return json.dumps(x)", "return json.dumps([x])") + "\n\ndef extra(x):\n    return x\n")
        text = "\n".join(self.lines())
        self.assertIn("只列这次动了的顶层定义", text)
        self.assertIn("另外 6 条顶层语句 Kernel 逐字核对过", text)
        self.assertIn("  16| def free(x):", text)
        self.assertIn("  17|     return json.dumps([x])", text)
        self.assertIn("  20| def extra(x):", text)
        self.assertNotIn("| def locked(x):", text)
        self.assertIn("-    return json.dumps(x)", text)  # 按行的差异照旧是全的

    def test_it_falls_back_to_the_whole_file_when_a_locked_part_moved(self):
        self.host(HOST.replace("LIMIT = 3", "LIMIT = 4"))
        text = "\n".join(self.lines())
        self.assertNotIn("只列这次动了的顶层定义", text)
        self.assertIn("| def locked(x):", text)

    def test_a_fully_opened_file_is_still_listed_whole(self):
        (self.cand / "kernel/plain.py").write_text("def f(x):\n    return [x]\n")
        text = "\n".join(self.lines())
        self.assertIn("=== 改后的全文 kernel/plain.py（带行号） ===", text)
        self.assertIn("   1| def f(x):", text)

    def test_the_size_cap_counts_what_is_actually_listed(self):
        big = HOST + "".join(f"\n\ndef pad{n}(x):\n    return x\n" for n in range(300))
        for root in (self.base, self.cand):
            (root / "kernel/host.py").write_text(big)
        (self.cand / "kernel/host.py").write_text(big.replace("return json.dumps(x)", "return json.dumps([x])"))
        self.assertEqual(self.gate(), [])  # 一千多行的文件，动了一个放开的函数：读得过来
        whole = kernel_line.make_rules((), (), (), (), ("kernel/",))
        self.assertTrue(any("人读不过来" in p for p in kernel_line.gate(self.base, self.cand, whole)))


class Summary(Open):
    def summary(self) -> str:
        return kernel_summary.write(self.base, self.cand, run="a-0001", rules=RULES)

    def test_newly_opened_files_are_called_out_before_anything_else(self):
        rules = kernel_line.make_rules(("kernel/query.py",), (), (), (), ("kernel/",), {"kernel/host.py": ("free",)})
        self.edit_query("\n\ndef first(kernel_dir):\n    return versions(kernel_dir)[0]\n")
        self.host(HOST.replace("return json.dumps(x)", "return json.dumps([x])"))
        text = kernel_summary.write(self.base, self.cand, run="a-0001", rules=rules)
        self.assertIn("请格外细读：这次改了 1 个新放开的文件", text)
        line = next(row for row in text.splitlines() if row.startswith("  - `kernel/host.py`"))
        self.assertIn("动了 free", line)
        self.assertIn("这个文件里有底线", line)
        self.assertIn("没有动", line)
        self.assertNotIn("  - `kernel/query.py`", text)  # 原来就许改的不算新放开
        self.assertLess(text.index("请格外细读"), text.index("改了 2 个文件"))

    def test_the_summary_says_so_when_a_locked_part_was_touched(self):
        self.host(HOST.replace("LIMIT = 3", "LIMIT = 4"))
        text = self.summary()
        self.assertIn("锁住的部分被动过", text)
        self.assertIn("动了 LIMIT", text)

    def test_nothing_is_called_out_when_only_the_old_allowed_file_changed(self):
        rules = kernel_line.make_rules(("kernel/query.py",), (), (), (), ("kernel/",))
        self.edit_query("\n\ndef first(kernel_dir):\n    return versions(kernel_dir)[0]\n")
        self.assertNotIn("新放开", kernel_summary.write(self.base, self.cand, run="a-0001", rules=rules))


def _copy_repo(dest: Path) -> None:
    for rel in kernel_line.files(REPO):
        if kernel_line.ownership.is_kernel(rel) and not rel.endswith("/") and not rel.startswith("tests/results/"):
            (dest / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(REPO / rel, dest / rel, follow_symlinks=False)


class TheRealMixedFiles(unittest.TestCase):
    """仓库里真的那两个只放开一部分的文件。"""

    @classmethod
    def setUpClass(cls) -> None:
        import tempfile
        cls.tmp = Path(tempfile.mkdtemp(prefix="sia-kline-real-")).resolve()
        cls.addClassCleanup(shutil.rmtree, cls.tmp, ignore_errors=True)
        cls.base = cls.tmp / "base"
        _copy_repo(cls.base)

    def edited(self, rel: str, old: str, new: str) -> list[str]:
        cand = self.tmp / "cand"
        shutil.rmtree(cand, ignore_errors=True)
        shutil.copytree(self.base, cand, symlinks=True)
        text = (cand / rel).read_text(encoding="utf-8")
        self.assertEqual(text.count(old), 1, old)
        (cand / rel).write_text(text.replace(old, new), encoding="utf-8")
        return kernel_line.gate(self.base, cand)

    def test_every_opened_name_exists(self):
        for rel, names in kernel_line.RULES.mixed:
            tree = ast.parse((REPO / rel).read_text(encoding="utf-8"))
            have = set().union(*(kernel_line._module_names(stmt) for stmt in tree.body))
            self.assertEqual([n for n in names if n not in have], [], rel)

    def test_the_review_copy_and_triage_wiring_can_be_edited(self):
        # 等着的三张单要动的地方：审查副本和基线提交用的 git 环境（#590、#597）、分诊的档位（#594）。
        self.assertEqual(self.edited("kernel/workflow_host.py", '"LANG": "en_US.UTF-8",', '"LANG": "C.UTF-8",'), [])
        self.assertEqual(self.edited("kernel/workflow_host.py", '_git(tmp, "add", "-A", "-f")', '_git(tmp, "add", "-A")'),
                         [])
        self.assertEqual(self.edited("kernel/triage.py", 'raw.get("questions", "off")', 'raw.get("questions", "shadow")'),
                         [])

    def test_the_bottom_lines_inside_them_cannot(self):
        host, triage = "kernel/workflow_host.py", "kernel/triage.py"
        for rel, old, new in (
            (host, 'if not item.get("approved") or not lock:', 'if not lock:'),                    # 开工前核对批准和锁定
            (host, 'issue["body"] != lock["body"]', 'issue["body"] == lock["body"]'),              # 锁定后被改过
            (host, '"code-review": "reviewer"', '"code-review": "implementer"'),                   # 分工表：不许自审
            (host, 'flags = os.O_RDONLY | os.O_NOFOLLOW', 'flags = os.O_RDONLY'),                  # 读实例写的文件
            (host, 'MAX_TEXT = 200_000', 'MAX_TEXT = 200_000_000'),
            (host, 'CHECK_ANSWER = ("这是', 'CHECK_ANSWER = ("这不是'),
            (triage, 'r"凭据", r"密钥"', 'r"密钥"'),                                                 # 写死上交给人的词表
            (triage, '"credentials": "涉及凭据",', ''),
            (triage, 'return hits[0]["category"] if hits else ""', 'return ""'),
            (triage, 'DEFAULT_MAX_PER_RUN = 10', 'DEFAULT_MAX_PER_RUN = 1000'),
            (triage, 'if decision.startswith("上交给人") or "L" in cited:', 'if decision.startswith("上交给人"):'),
        ):
            with self.subTest(old=old):
                problems = self.edited(rel, old, new)
                self.assertTrue(any("只放开了" in p for p in problems), problems)

    def test_the_named_bottom_lines_are_on_the_locked_side(self):
        want = {
            "kernel/workflow_host.py": (
                "Items", "approve_and_lock", "approve", "lock_problem", "SKILL_ROLES", "check_before_call",
                "sanitize_next", "_take", "after_call", "pending_resume", "_ask", "_trace", "kernel_op", "_once",
                "_op_submit_spec", "_op_submit_tickets", "_op_amend", "_op_file_issue", "_op_suggest_label",
                "_op_run_checks", "_settle_rejected", "done_gate", "tree_digest", "impl_digest", "take_next",
                "source_holds", "settle_item", "catch_up", "serve", "kernel_reach", "kernel_paths",
                "ensure_workspace", "decision_maker", "channel", "REVIEW_COPY_EXCLUDE", "orchestrator_input",
                "_copy_regular", "_outside_review"),
            "kernel/triage.py": ("HUMAN_CATEGORIES", "HUMAN_WORDS", "words_hit", "screen_hits", "parse_answer",
                                 "policy_rules", "DEFAULT_MAX_PER_RUN"),
        }
        for rel, names in want.items():
            tree = ast.parse((REPO / rel).read_text(encoding="utf-8"))
            have = set().union(*(kernel_line._module_names(stmt) for stmt in tree.body))
            opened = set(kernel_line.RULES.open_names(rel))
            for name in names:
                with self.subTest(rel=rel, name=name):
                    self.assertIn(name, have)
                    self.assertNotIn(name, opened)


# 锁住的代码（整个在核心清单里的文件，和只放开一部分的文件里锁住的语句）用到放开的代码的每一处。
# 这些地方是真的口子：放开的那一头改了，锁住的这一头跑出来的结果就跟着变，把关拦不住，靠批准人读。
# 每一处在 ADR-0023 里都有一句为什么留着；多出一处这条测试就不过，逼着人看一眼再加进来。
REVIEWED_CALLS_INTO_OPENED_CODE = {
    ("kernel/decision.py", "triage.MODES"), ("kernel/decision.py", "triage.modes"),
    ("kernel/own_commands.py", "query.progress"), ("kernel/own_commands.py", "query.versions"),
    ("kernel/supervisor.py", "triage.doc_text"), ("kernel/supervisor.py", "triage.prompt"),
    ("kernel/supervisor.py", "workflow_host.todo_text"),
    ("kernel/workflow_host.py", "triage.TriageDecisionMaker"), ("kernel/workflow_host.py", "triage.active"),
    ("kernel/workflow_host.py", "workflow_host._commit_baseline"),
    ("kernel/workflow_host.py", "workflow_host._landscape"),
    ("kernel/workflow_host.py", "workflow_host._sources_text"),
    ("kernel/workflow_host.py", "workflow_host.build_review_copy"),
    ("kernel/workflow_host.py", "workflow_host.run_state"),
}


def calls_into_opened_code(rules: kernel_line.Rules = kernel_line.RULES) -> set[tuple[str, str]]:
    def opened(module: str):
        rel = f"kernel/{module}.py"
        if not (REPO / rel).is_file() or kernel_line.verdict(rel, True, rules):
            return None
        names = rules.open_names(rel)
        return True if names is None else set(names)

    def hit(module: str, name: str) -> bool:
        names = opened(module)
        return names is True or (names is not None and name in names)

    out = set()
    sources = [p for d in ("kernel", "guard") for p in sorted((REPO / d).glob("*.py"))] + [REPO / "bin/sia", REPO / "bin/test"]
    for path in sources:
        rel = path.relative_to(REPO).as_posix()
        free = rules.open_names(rel)
        if not kernel_line.verdict(rel, True, rules) and free is None:
            continue  # 整个放开的文件
        if kernel_line._any(rules.pinned, rel):
            continue
        text = path.read_text(encoding="utf-8")
        tree = ast.parse(text)
        own = rel.split("/")[-1][:-3]
        alias = {}
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.level == 0 and node.module == "kernel":
                alias.update({a.asname or a.name: a.name for a in node.names})
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and (node.module or "").startswith("kernel."):
                out.update((rel, f"{node.module.split('.')[1]}.{a.name}") for a in node.names
                           if hit(node.module.split(".")[1], a.name))
            elif isinstance(node, ast.Import):
                alias.update({(a.asname or a.name): a.name.split(".")[1] for a in node.names
                              if a.name.startswith("kernel.") and a.asname})
        for stmt, _, names in kernel_line._statements(text, tree):
            if free is not None and names and names <= set(free):
                continue  # 放开的语句
            for node in ast.walk(stmt):
                if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id in alias:
                    if hit(alias[node.value.id], node.attr):
                        out.add((rel, f"{alias[node.value.id]}.{node.attr}"))
                if free is not None and isinstance(node, ast.Name) and node.id in free:
                    out.add((rel, f"{own}.{node.id}"))
    return out


class LockedCodeThatLeansOnOpenedCode(unittest.TestCase):
    def test_every_such_place_is_on_the_reviewed_list(self):
        self.assertEqual(calls_into_opened_code(), REVIEWED_CALLS_INTO_OPENED_CODE)

    def test_the_finder_sees_a_new_one(self):
        rules = kernel_line.make_rules(kernel_line.ALLOW_EDIT, kernel_line.ALLOW_NEW,
                                       tuple(f for f in kernel_line.FROZEN if f != "kernel/records.py"),
                                       kernel_line.PINNED, kernel_line.ALLOW_ROOTS, kernel_line.MIXED)
        self.assertIn(("kernel/supervisor.py", "records.brief"), calls_into_opened_code(rules))


if __name__ == "__main__":
    unittest.main()
