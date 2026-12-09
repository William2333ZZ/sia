"""边界的程序检查：受保护的内核与 SIA 可改部分之间的规矩，由程序把守，不靠文字提醒
（CODING_STANDARDS.md"规矩往下沉"；ADR-0004、ADR-0006、ADR-0007）。

把守四条：
1. 内核不在自己的进程里运行 SIA 可改部分的代码。内核进程在沙箱之外，可改部分的代码一旦被它
   导入或执行，就绕过了沙箱。
2. 内核里能启动进程的文件是一份固定名单，新增要说明理由。
3. SIA 可改部分不依赖内核的内部实现；两边只通过标准输入输出上的 JSON 往来。
4. 两边都只用 Python 标准库。

只扫描源码，不运行任何东西。每条检查失败时的提示都写明该怎么改。
"""

from __future__ import annotations

import ast
import sys
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
KERNEL, SIA = REPO / "kernel", REPO / "sia"
# 内核持有的技能副本不是内核代码，由 launcher 的摘要校验把守，不在这里扫描。
VENDOR = KERNEL / "vendor"

# 这些模块和内置函数的用途就是在当前进程里加载或执行代码。
CODE_LOADING_MODULES = {"importlib", "runpy", "imp", "pkgutil", "zipimport", "code", "codeop"}
CODE_LOADING_BUILTINS = {"exec", "eval", "compile", "__import__"}

# 内核里可以启动进程的文件，以及它启动的是什么。
PROCESS_STARTERS = {
    "kernel/launcher.py": "在沙箱里启动实例；启动前的固定探测",
    "kernel/supervisor.py": "经 launcher 的沙箱参数启动编排方案和实例，并负责叫停",
    "kernel/fake_agent.py": "测试用的假智能体，本身就在沙箱里运行",
    "kernel/github_channel.py": "在沙箱外运行本机已登录的 gh，只操作内核配置里写明的那一个仓库（ADR-0010）",
    "kernel/workflow_host.py": "只在内核自己刚复制出来、还没有任何实例碰过的目录里运行 git（建基线、做审查副本），"
                               "不读全局配置，关掉钩子",
}
PROCESS_MODULES = {"subprocess", "multiprocessing", "pty"}
PROCESS_OS_CALLS = ("system", "popen", "fork", "exec", "spawn", "posix_spawn")


def sources(root: Path) -> list[Path]:
    return sorted(p for p in root.rglob("*.py") if VENDOR not in p.parents)


def parse(path: Path) -> ast.AST:
    return ast.parse(path.read_text(encoding="utf-8"), filename=str(path))


def imported(tree: ast.AST):
    """文件里每一处绝对导入：（顶层包名，行号）。包内的相对导入不算。"""
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                yield alias.name.split(".")[0], node.lineno
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            yield node.module.split(".")[0], node.lineno


def where(path: Path, line: int) -> str:
    return f"{path.relative_to(REPO)}:{line}"


def imports_of(root: Path, banned: set[str]) -> list[str]:
    return [f"{where(p, line)} 导入了 {name}"
            for p in sources(root) for name, line in imported(parse(p)) if name in banned]


def starts_processes(tree: ast.AST) -> bool:
    if any(name in PROCESS_MODULES for name, _ in imported(tree)):
        return True
    for node in ast.walk(tree):
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                and isinstance(node.func.value, ast.Name) and node.func.value.id == "os"
                and node.func.attr.startswith(PROCESS_OS_CALLS)):
            return True
    return False


class KernelBoundary(unittest.TestCase):
    def test_kernel_never_imports_modifiable_code(self):
        found = imports_of(KERNEL, {"sia"})
        self.assertEqual(found, [], "\n内核不能导入 SIA 可改部分的代码：内核进程在沙箱之外。"
                                    "要运行可改部分的代码，照 kernel/self_check.py 的做法，"
                                    "用总控的 _run_process 在沙箱里另起进程。")

    def test_kernel_never_loads_code_into_its_own_process(self):
        found = imports_of(KERNEL, CODE_LOADING_MODULES)
        for p in sources(KERNEL):
            found += [f"{where(p, n.lineno)} 调用了 {n.func.id}()" for n in ast.walk(parse(p))
                      if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)
                      and n.func.id in CODE_LOADING_BUILTINS]
        self.assertEqual(found, [], "\n内核不在自己的进程里加载或执行代码。要运行别处的代码，"
                                    "把启动语句作为参数交给沙箱里的子进程（见 kernel/self_check.py）。")

    def test_only_listed_kernel_files_start_processes(self):
        starters = {str(p.relative_to(REPO)) for p in sources(KERNEL) if starts_processes(parse(p))}
        unlisted = sorted(starters - set(PROCESS_STARTERS))
        self.assertEqual(unlisted, [], "\n这些内核文件启动了进程，却不在名单里。实例和可改部分的代码"
                                       "只能经 kernel/launcher.py 的沙箱启动；如果这里启动的是别的东西，"
                                       "把文件和它启动的是什么加进本文件的 PROCESS_STARTERS。")
        stale = sorted(set(PROCESS_STARTERS) - starters)
        self.assertEqual(stale, [], "\n名单里的这些文件已经不启动进程了（或已不存在），"
                                    "请从 PROCESS_STARTERS 里删掉。")


class ModifiablePartBoundary(unittest.TestCase):
    def test_modifiable_code_never_imports_the_kernel(self):
        found = imports_of(SIA, {"kernel"})
        self.assertEqual(found, [], "\nSIA 可改部分不能导入内核模块：内核的内部实现 SIA 改不了，也不该依赖。"
                                    "需要内核做的事，通过编排方案与内核之间的 JSON 请求提出。")


class StandardLibraryOnly(unittest.TestCase):
    def test_kernel_and_modifiable_part_use_only_the_standard_library(self):
        allowed = set(sys.stdlib_module_names) | {"kernel", "sia"}
        found = [f"{where(p, line)} 导入了 {name}" for root in (KERNEL, SIA) for p in sources(root)
                 for name, line in imported(parse(p)) if name not in allowed]
        self.assertEqual(found, [], "\n内核和 SIA 可改部分只用 Python 标准库。"
                                    "确实需要第三方包时，先向决定方提出，不要直接导入。")


if __name__ == "__main__":
    unittest.main()
