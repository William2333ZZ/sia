"""边界的程序检查：受保护的内核与 SIA 可改部分之间的规矩，由程序把守，不靠文字提醒
（CODING_STANDARDS.md"规矩往下沉"；ADR-0004、ADR-0006、ADR-0007）。

把守四条：
1. 内核不在自己的进程里运行 SIA 可改部分的代码。内核进程在沙箱之外，可改部分的代码一旦被它
   导入或执行，就绕过了沙箱。
2. 内核里能启动进程的文件是一份固定名单，新增要说明理由。
3. SIA 可改部分不依赖内核的内部实现；两边只通过标准输入输出上的 JSON 往来。
4. 两边都只用 Python 标准库。

Also here: inside the Kernel, a Run's record has one owner, kernel/runs.py (RunRecordOwner).

只扫描源码，不运行任何东西。每条检查失败时的提示都写明该怎么改。
扫描逻辑在 kernel/boundaries.py：替换之前，内核用同一份逻辑检查候选版本（任务单 #26）。
"""

from __future__ import annotations

import ast
import unittest
from pathlib import Path

from kernel import boundaries
from kernel.boundaries import imported, parse

REPO = Path(__file__).resolve().parent.parent
KERNEL = REPO / "kernel"
# 内核持有的技能副本不是内核代码，由 launcher 的摘要校验把守，不在这里扫描。
VENDOR = KERNEL / "vendor"

# 这些模块和内置函数的用途就是在当前进程里加载或执行代码。
CODE_LOADING_MODULES = {"importlib", "runpy", "imp", "pkgutil", "zipimport", "code", "codeop"}
CODE_LOADING_BUILTINS = {"exec", "eval", "compile", "__import__"}

# 内核里可以启动进程的文件，以及它启动的是什么。
PROCESS_STARTERS = {
    "kernel/launcher.py": "在沙箱里启动实例；启动前的固定探测",
    "kernel/sandbox_run.py": "经 launcher 的沙箱参数启动编排方案和实例，并负责叫停",
    "kernel/own_commands.py": "经 launcher 的沙箱参数运行 SIA 自己的命令（ADR-0015）",
    "kernel/parallel.py": "并行时给每次尝试开一个内核自己的总控进程（ADR-0016），它再经 launcher 启动实例",
    "kernel/keeper.py": "给看护 Agent 的每一轮开一个内核自己的进程（ADR-0026），它再经 sandbox_run.run、"
                        "launcher 的沙箱启动实例；不占工位",
    "kernel/merge.py": "只在内核自己新建的临时目录里对内核写的文件运行 git merge-file（ADR-0016）",
    "kernel/fake_agent.py": "测试用的假智能体，本身就在沙箱里运行",
    "kernel/github_channel.py": "在沙箱外运行本机已登录的 gh，只操作内核配置里写明的那一个仓库（ADR-0010）",
    "kernel/publish.py": "在内核自己的 kernel/state/publish/repo.git 里运行 git，并向配置里那一个仓库推送、取回发布用的分支"
                         "（ADR-0018）；不碰任何实例的目录",
    "kernel/project_tree.py": ("在内核自己的 kernel/state/projects/<名字>/mirror.git 里运行 git（候选先复制进内核的临时目录再存），"
                           "并向登记的项目仓库取回目标分支、推送 sia/<Run> 分支（ADR-0025）"),
    "kernel/workflow_host.py": "只在内核自己刚复制出来、还没有任何实例碰过的目录里运行 git（建基线、做审查副本），"
                               "不读全局配置，关掉钩子",
    "kernel/kernels.py": "在沙箱外对决定方指定的内核仓库运行 git（取出内核版本存进内核存储），"
                         "换内核时用同一条命令行从新内核重新启动派活进程（ADR-0019）",
    "kernel/sia_switch.py": "在沙箱外对决定方指定的仓库运行 git 和 tar，取出指定提交里的 sia/ 等种子文件（sia switch-sia）；"
                            "取出的文件要过普通换版的全部检查才换上",
    "kernel/roundtrip_check.py": "在一次性的主目录里轮流运行新旧两份 Kernel 的 bin/sia（假智能体、假 GitHub）；"
                                 "沙箱里起不了沙箱，所以只在候选 Kernel 被批准之后由 kernel_flow 调用（ADR-0023）",
    "kernel/kernel_checks.py": "候选 Kernel 被批准之后、换上之前，在沙箱外对它跑三项检查（走过去再走回来、bin/test）；"
                               "批准之前不运行候选的任何代码（ADR-0023）",
    "kernel/kernel_box.py": "替 kernel_checks 和核心复审运行检查命令（外层沙箱里，或批准之后在沙箱外），"
                            "用 /bin/ps 找出这些命令留下的进程并结束它们（ADR-0023）",
    "kernel/claude_login.py": "用户本人运行 `sia claude-login` 时，在伪终端里运行 claude setup-token（#22）",
    "kernel/service.py": "决定方运行 `sia service install|uninstall|status` 时，在沙箱外运行 launchctl 或 systemctl --user，"
                         "只动这个主目录自己的那一个常驻服务（ADR-0031）；派活、看护 Agent、Run 都不调用它",
    "kernel/login_check.py": "派活前的登录自检：经 launcher 的沙箱参数做一次极小的 Claude 调用，"
                             "在沙箱外对 SIA 专用登录运行 codex login status（#22）",
}
PROCESS_MODULES = {"subprocess", "multiprocessing", "pty"}
PROCESS_OS_CALLS = ("system", "popen", "fork", "exec", "spawn", "posix_spawn")


def sources(root: Path) -> list[Path]:
    return boundaries.sources(root, skip=(VENDOR,))


def where(path: Path, line: int) -> str:
    return boundaries.where(path, line, REPO)


def imports_of(root: Path, banned: set[str]) -> list[str]:
    return boundaries.imports_of(root, banned, REPO, skip=(VENDOR,))


def starts_processes(tree: ast.AST) -> bool:
    if any(name in PROCESS_MODULES for name, _ in imported(tree)):
        return True
    for node in ast.walk(tree):
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                and isinstance(node.func.value, ast.Name) and node.func.value.id == "os"
                and node.func.attr.startswith(PROCESS_OS_CALLS)):
            return True
    return False


RUNS = KERNEL / "runs.py"
RUN_STATUSES = ("running", "stopped", "limit_reached", "waiting", "succeeded", "failed", "abandoned")
PENDING = ("stopped", "limit_reached", "waiting")
FINISHED = ("succeeded", "failed", "abandoned")
# A Run's lifecycle fields, and what to call instead of writing one: only kernel/runs.py writes them.
RUN_FIELDS = {
    "status": "k.runs.enter_running(a) starts a segment, k.runs.end_segment(a, runs.Paused.… or runs.Finished.…) "
              "ends one",
    "stop_kind": "k.runs.end_segment(a, runs.Paused.for_plan/for_login/for_seat/for_github/crashed(…)) sets it, "
                 "k.runs.resumed(a) clears it",
    "plan_wait": "k.runs.end_segment(a, runs.Paused.for_plan(…)) sets it, k.runs.resumed(a) clears it",
    "supervisor_pid": "k.runs.enter_running(a) sets it, k.runs.end_segment(a, …) clears it",
}

# Kernel files that still build a Run record by hand, and why. Move the record into k.runs.create, then drop the entry.
RUNS_MADE_ELSEWHERE = {
    "kernel/sia_switch.py": "_forward builds the switch-sia Run (phase verify, no starter_pid) itself",
}


def is_status_of(node: ast.AST) -> bool:
    """X["status"] or X.get("status")."""
    if isinstance(node, ast.Subscript):
        return isinstance(node.slice, ast.Constant) and node.slice.value == "status"
    return (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "get"
            and bool(node.args) and isinstance(node.args[0], ast.Constant) and node.args[0].value == "status")


def statuses_in(node: ast.AST, constants: dict[str, list[str]]) -> list[str]:
    """The Run statuses a comparand names: a literal, a tuple, list or set of them, runs.PENDING, or a constant
    this file assigns from them."""
    if isinstance(node, ast.Constant):
        return [node.value] if node.value in RUN_STATUSES else []
    if isinstance(node, (ast.Tuple, ast.List, ast.Set)):
        return [x for e in node.elts for x in statuses_in(e.value if isinstance(e, ast.Starred) else e, constants)]
    name = node.id if isinstance(node, ast.Name) else node.attr if isinstance(node, ast.Attribute) else None
    return list(PENDING) if name == "PENDING" else constants.get(name, [])


def ask_runs(named: set[str]) -> str:
    if len(named) == 1:
        return f"runs.is_{next(iter(named))}(a)"
    for name, group in (("is_pending", PENDING), ("is_finished", FINISHED)):
        if named == set(group):
            return f"runs.{name}(a)"
    return "runs.is_<status>(a) for each, joined with or"


def run_record_problems(path: Path) -> list[str]:
    """Where a file writes a Run's lifecycle fields or compares a Run's status to a string. A status written as a
    string that is no Run status belongs to something else (a decision maker's item, a keeper report): not a Run."""
    tree, out = parse(path), []
    constants = {t.id: found for n in ast.walk(tree) if isinstance(n, ast.Assign)
                 for t in n.targets if isinstance(t, ast.Name) and (found := statuses_in(n.value, {}))}

    def written(node: ast.AST, field, value: ast.AST | None) -> None:
        if field not in RUN_FIELDS:
            return
        if (field == "status" and isinstance(value, ast.Constant) and isinstance(value.value, str)
                and value.value not in RUN_STATUSES):
            return
        out.append(f"{where(path, node.lineno)} writes {field} on a Run: {RUN_FIELDS[field]}")

    for n in ast.walk(tree):
        if isinstance(n, (ast.Assign, ast.AugAssign, ast.AnnAssign, ast.Delete)):
            for t in n.targets if isinstance(n, (ast.Assign, ast.Delete)) else [n.target]:
                if isinstance(t, ast.Subscript) and isinstance(t.slice, ast.Constant):
                    written(n, t.slice.value, n.value if isinstance(n, ast.Assign) else None)
        elif isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute):
            if n.func.attr in ("pop", "setdefault") and n.args and isinstance(n.args[0], ast.Constant):
                written(n, n.args[0].value, n.args[1] if n.func.attr == "setdefault" and len(n.args) > 1 else None)
            elif n.func.attr == "update":
                for kw in n.keywords:
                    written(n, kw.arg, kw.value)
                if n.args and isinstance(n.args[0], ast.Dict):
                    for key, value in zip(n.args[0].keys, n.args[0].values):
                        if isinstance(key, ast.Constant):
                            written(n, key.value, value)
        if isinstance(n, ast.Compare):
            operands = [n.left, *n.comparators]
            if any(is_status_of(o) for o in operands):
                named = {x for o in operands if not is_status_of(o) for x in statuses_in(o, constants)}
                if named:
                    shown = ", ".join(sorted(named, key=RUN_STATUSES.index))
                    out.append(f"{where(path, n.lineno)} compares a Run's status to {shown}: call {ask_runs(named)}")
    return out


def runs_made_by_hand(path: Path) -> list[int]:
    """Lines where a file builds a Run record itself: a dict holding a Run's status as a literal, or holding
    stop_kind, plan_wait or supervisor_pid."""
    out = []
    for n in ast.walk(parse(path)):
        if isinstance(n, ast.Dict):
            keys = {k.value: v for k, v in zip(n.keys, n.values) if isinstance(k, ast.Constant)}
            status = keys.get("status")
            if (set(keys) & (set(RUN_FIELDS) - {"status"})
                    or isinstance(status, ast.Constant) and status.value in RUN_STATUSES):
                out.append(n.lineno)
    return out


def names_attempts_directory(path: Path) -> list[int]:
    """Lines where a file joins the attempts directory into a path (`... / "attempts"`)."""
    return [n.lineno for n in ast.walk(parse(path))
            if isinstance(n, ast.BinOp) and isinstance(n.op, ast.Div)
            and any(isinstance(x, ast.Constant) and isinstance(x.value, str) and "attempts" in x.value.split("/")
                    for x in (n.left, n.right))]


class KernelBoundary(unittest.TestCase):
    def test_kernel_never_imports_modifiable_code(self):
        found = imports_of(KERNEL, {"sia"})
        self.assertEqual(found, [], "\n内核不能导入 SIA 可改部分的代码：内核进程在沙箱之外。"
                                    "要运行可改部分的代码，照 kernel/self_check.py 的做法，"
                                    "用 sandbox_run.run 在沙箱里另起进程。")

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
    def test_modifiable_code_never_imports_the_kernel_and_uses_only_the_standard_library(self):
        # 与替换之前内核对候选版本做的检查是同一个函数。
        found = boundaries.modifiable_problems(REPO)
        self.assertEqual(found, [], "\n上面每一条都写明了该怎么改：可改部分不导入内核（需要内核做的事经编排协议的 "
                                    "JSON 提出），只用 Python 标准库（需要第三方包先向决定方提出）。")


class StandardLibraryOnly(unittest.TestCase):
    def test_kernel_uses_only_the_standard_library(self):
        found = boundaries.non_stdlib_imports(KERNEL, {"kernel"}, REPO, skip=(VENDOR,))
        self.assertEqual(found, [], "\n内核和 SIA 可改部分只用 Python 标准库。"
                                    "确实需要第三方包时，先向决定方提出，不要直接导入。")


class RunRecordOwner(unittest.TestCase):
    """A Run's record has one owner, kernel/runs.py: it alone writes the lifecycle fields, says what a status means,
    and knows where the records are. Everyone else asks it."""

    def test_only_runs_writes_lifecycle_fields_or_compares_a_status(self):
        found = [x for p in sources(KERNEL) if p != RUNS for x in run_record_problems(p)]
        self.assertEqual(found, [], "\nA Run's status, stop_kind, plan_wait and supervisor_pid change only inside "
                                    "kernel/runs.py, and only it compares a status to a string. Each line above "
                                    "names the runs function to call instead.")

    def test_only_runs_names_the_attempts_directory(self):
        self.assertTrue(names_attempts_directory(RUNS), "kernel/runs.py should say where the Runs' records are")
        found = [where(p, line) for p in sources(KERNEL) if p != RUNS for line in names_attempts_directory(p)]
        self.assertEqual(found, [], "\nOnly kernel/runs.py knows where the Runs' records are: call "
                                    "runs.state_dir(kernel_dir), or read and write Runs through k.runs.")

    def test_only_runs_makes_a_run(self):
        made = {str(p.relative_to(REPO)): runs_made_by_hand(p) for p in sources(KERNEL) if p != RUNS}
        unlisted = [where(REPO / f, line) for f, lines in made.items() if f not in RUNS_MADE_ELSEWHERE
                    for line in lines]
        self.assertEqual(unlisted, [], "\nA Run record is made by k.runs.create (kernel/runs.py), which sets its "
                                       "status and supervisor_pid. Make it there, not by hand.")
        stale = sorted(f for f in RUNS_MADE_ELSEWHERE if not made.get(f))
        self.assertEqual(stale, [], "\nThese files no longer build a Run by hand: drop them from RUNS_MADE_ELSEWHERE.")


if __name__ == "__main__":
    unittest.main()
