"""Program checks of the boundaries: the rules between the protected Kernel and SIA's own part are guarded by programs, not
by written reminders (CODING_STANDARDS.md "rules sink down"; ADR-0004, ADR-0006, ADR-0007).

Four rules are guarded:
1. The Kernel never runs code of SIA's own part in its own process. The Kernel process is outside the sandbox; once it
   imports or runs code of SIA's own part, the sandbox is bypassed.
2. The Kernel files that can start processes are a fixed list; adding one needs a reason.
3. SIA's own part does not depend on the Kernel's internals; the two talk only through JSON on standard input and output.
4. Both use only the Python standard library.

Also here: inside the Kernel, a Run's record has one owner, kernel/runs.py (RunRecordOwner).
And the Kernel's layers: which module may import which (KernelLayers), and kernel imports at the top of the file
unless one would close a cycle (KernelImports). And only the supplier modules name a supplier program (SupplierNames).
And GitHub data comes in only through kernel/github_channel.py, which drops what untrusted accounts wrote
(GitHubThroughTheChannel, ADR-0036).
And the command that starts a sandbox of macOS is put together in two functions only (SandboxCommands).

It only scans the source and runs nothing. Each check says how to fix it when it fails.
The scan logic is in kernel/boundaries.py: before a swap, the Kernel checks the candidate with the same logic (Order #26).
"""

from __future__ import annotations

import ast
import re
import unittest
from pathlib import Path

from kernel import boundaries, supply
from kernel.boundaries import imported, parse

REPO = Path(__file__).resolve().parent.parent
KERNEL = REPO / "kernel"
# The skill copies the Kernel holds are not Kernel code; launcher's digest check guards them, so they are not scanned here.
VENDOR = KERNEL / "vendor"

# These modules and builtins exist to load or run code in the current process.
CODE_LOADING_MODULES = {"importlib", "runpy", "imp", "pkgutil", "zipimport", "code", "codeop"}
CODE_LOADING_BUILTINS = {"exec", "eval", "compile", "__import__"}

# The Kernel files that may start processes, and what they start.
PROCESS_STARTERS = {
    "kernel/launcher.py": "starts instances in the sandbox; the fixed probes before a start",
    "kernel/sandbox_run.py": "starts the Workflow and instances with launcher's sandbox arguments, and stops them",
    "kernel/own_commands.py": "runs SIA's own commands with launcher's sandbox arguments (ADR-0015)",
    "kernel/parallel.py": "in parallel, opens a supervisor process of the Kernel's own for each Run (ADR-0016), which starts "
                          "instances through launcher",
    "kernel/processes.py": "ps, which says since when a process runs, for a record that an older Kernel wrote",
    "kernel/keeper.py": "opens a process of the Kernel's own for each round of the keeper (ADR-0026), which starts instances "
                        "through calls.call "
                        "and launcher's sandbox; it takes no slot",
    "kernel/demo.py": "when a person runs `sia demo`: git on the sample project it just wrote, and bin/sia on the home it just "
                      "made, both in its own new folder",
    "kernel/console.py": "when a person runs `sia open`: git for the one pinned commit of SIA console, and Python on that commit "
                         "or on the copy the person names (ADR-0044)",
    "kernel/desktop.py": "when a person runs `sia open --app`: what the app will run, as far as that goes without the page, to see that "
                         "it can; after a click, the system's own program that shows a notification",
    "kernel/merge.py": "runs git merge-file only on files the Kernel wrote, in a temporary directory the Kernel made (ADR-0016)",
    "kernel/fake_agent.py": "the fake agent for tests, which itself runs in the sandbox",
    "kernel/command_tool.py": "an agent's commands, for a program that cannot run one in the sandbox; it runs there itself, started by "
                              "that program (ADR-0053)",
    "kernel/github_channel.py": "runs the logged-in gh of this machine outside the sandbox, only on the one repo the Kernel config "
                                "names (ADR-0010)",
    "kernel/publish.py": "runs git in the Kernel's own kernel/state/publish/repo.git, and pushes and fetches the publishing "
                         "branches of the one repo in the config"
                         " (ADR-0018); it touches no instance's directory",
    "kernel/project_tree.py": ("runs git in the Kernel's own kernel/state/projects/<name>/mirror.git (a candidate is first copied "
                               "into the Kernel's temporary directory), "
                           "and fetches the target branch from and pushes the sia/<Run> branch to the registered project repo (ADR-0025)"),
    "kernel/review_copy.py": "runs git only in a directory the Kernel just copied and no instance has touched (the baseline, the "
                             "review copy), "
                             "with no global config and hooks off",
    "kernel/kernels.py": "runs git outside the sandbox on the Kernel repo the decision maker names (takes a Kernel version into "
                         "the Kernel's storage), "
                         "and on a Kernel switch restarts the dispatcher from the new Kernel with the same command line (ADR-0019)",
    "kernel/sia_switch.py": "runs git and tar outside the sandbox on the repo the decision maker names, to take sia/ and the other "
                            "seed files from a given commit (sia switch-sia); "
                            "the files taken must pass all the checks of a normal swap before they are swapped in",
    "kernel/roundtrip_check.py": "runs bin/sia of the new and the old Kernel in turn in a one-off home (fake agents, fake GitHub); "
                                 "a sandbox cannot start inside a sandbox, so kernel_checks calls it only after a candidate Kernel "
                                 "is approved (ADR-0023)",
    "kernel/kernel_checks.py": "after a candidate Kernel is approved and before it is swapped in, runs three checks on it outside "
                               "the sandbox (there and back again, bin/test); "
                               "no code of the candidate runs before the approval (ADR-0023)",
    "kernel/kernel_box.py": "runs check commands for kernel_checks and the core review (in the outer sandbox, or outside it after "
                            "the approval), "
                            "and uses /bin/ps to find and end the processes those commands left (ADR-0023)",
    "kernel/claude_login.py": "when the user runs `sia claude-login`, runs claude setup-token in a pseudo terminal (#22)",
    "kernel/service.py": "when the decision maker runs `sia service start|install|uninstall|status`, runs launchctl or systemctl "
                         "--user outside the sandbox, touching only this home's one resident service, and the resume of this home's "
                         "guard (ADR-0031); dispatch, the keeper and Runs never call it",
    "kernel/login_check.py": "the login self-check before dispatch, and what is on record of it: one tiny Claude call with launcher's sandbox arguments, "
                             "and codex login status on SIA's own login outside the sandbox (#22); when the user runs "
                             "`sia mcode-login`, the CLI's own login on SIA's data directory",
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
    "stop_kind": "k.runs.end_segment(a, runs.Paused.for_plan/for_login/for_seat/for_github/for_word/for_model/for_gone_model/"
                 "crashed(…)) sets it, k.runs.resumed(a) clears it",
    "plan_wait": "k.runs.end_segment(a, runs.Paused.for_plan(…)) sets it, k.runs.resumed(a) clears it",
    "gone_model": "k.runs.end_segment(a, runs.Paused.for_gone_model(…)) sets it, any other ending clears it",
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
    string that is no Run status belongs to something else (a decision maker's item, a keeper report): not a Run.
    Writes are seen as a[...] = / del / pop / setdefault / update(...) (keywords, a dict, or pairs), a |= {...},
    a | {...}, {**a, ...} and dict(a, ...). Not seen: a status read into a name and compared later."""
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

    def merged(node: ast.AST, d: ast.AST) -> None:
        """A dict merged into a Run: its literal keys are written."""
        if isinstance(d, ast.Dict):
            for key, value in zip(d.keys, d.values):
                if isinstance(key, ast.Constant):
                    written(node, key.value, value)

    for n in ast.walk(tree):
        if isinstance(n, (ast.Assign, ast.AugAssign, ast.AnnAssign, ast.Delete)):
            for t in n.targets if isinstance(n, (ast.Assign, ast.Delete)) else [n.target]:
                if isinstance(t, ast.Subscript) and isinstance(t.slice, ast.Constant):
                    written(n, t.slice.value, n.value if isinstance(n, ast.Assign) else None)
            if isinstance(n, ast.AugAssign) and isinstance(n.op, ast.BitOr):  # a |= {...}
                merged(n, n.value)
        elif isinstance(n, ast.BinOp) and isinstance(n.op, ast.BitOr):  # a | {...}
            merged(n, n.right)
        elif isinstance(n, ast.Dict) and None in n.keys:  # {**a, ...}
            merged(n, n)
        elif isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id == "dict" and n.args:
            for kw in n.keywords:  # dict(a, status=...)
                written(n, kw.arg, kw.value)
        elif isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute):
            if n.func.attr in ("pop", "setdefault") and n.args and isinstance(n.args[0], ast.Constant):
                written(n, n.args[0].value, n.args[1] if n.func.attr == "setdefault" and len(n.args) > 1 else None)
            elif n.func.attr == "update":
                for kw in n.keywords:
                    written(n, kw.arg, kw.value)
                if n.args:
                    merged(n, n.args[0])
                if n.args and isinstance(n.args[0], (ast.List, ast.Tuple)):  # a.update([("status", ...)])
                    for pair in n.args[0].elts:
                        if (isinstance(pair, ast.Tuple) and len(pair.elts) == 2
                                and isinstance(pair.elts[0], ast.Constant)):
                            written(n, pair.elts[0].value, pair.elts[1])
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


# The Kernel's layers, from the layer table of the Kernel redesign (2026-12; kept outside this repository).
# A module may import any module of a lower layer; of its own layer or a higher one, only what its row names
# ("peers": every module of its own layer).
PEERS = "peers"
LAYERS = {
    # 0: files, records, the checked config, and code that needs no Kernel handle
    "filelock": (0, ()), "records": (0, ("filelock", "supply")), "limits": (0, ("supply",)),
    "supply": (0, ()),  # not in the table: the agent programs and the supplier each belongs to
    "egress": (0, ()),  # not in the table: the Linux sandbox's way out (ADR-0039); standard library only
    "gemini": (0, ("records",)),  # not in the table: how Google's Gemini service speaks; the gateway in agents asks it
    "boundaries": (0, (PEERS,)), "survivors": (0, (PEERS,)), "zone_copy": (0, (PEERS,)), "merge": (0, (PEERS,)),
    "ownership": (0, (PEERS,)), "versions": (0, (PEERS,)), "plan_usage": (0, (PEERS,)),
    "processes": (0, ()),  # not in the table: which process a recorded number stands for
    "kernel_line": (0, (PEERS,)),  # not in the table: the Kernel Line's lists; zone_copy and versions read them
    "fake_agent": (0, ()),  # not in the table: the test agent program, run as a process
    "command_tool": (0, ()),  # not in the table: a tool that an agent program runs in the sandbox, as a process
    # 1: the Run record and the config in force
    "runs": (1, ()), "config": (1, ("launcher", "agents")),
    "kernel_approval": (1, ()),  # not in the table: the person's approval of a Kernel change
    "core_review": (1, ()),  # not in the table: the core-review checklist
    # 2: processes, agents, login, gates, Orders, seats
    "launcher": (2, ("claude_login",)), "agents": (2, ("claude_login", "doing")), "claude_login": (2, ()),
    "login_check": (2, ()),
    "sandbox_run": (2, ("launcher", "agents")), "gates": (2, (PEERS,)),
    "desks": (2, (PEERS,)), "github_channel": (2, (PEERS,)), "decision": (2, (PEERS,)),
    "project_queues": (2, (PEERS,)), "order_drafts": (2, (PEERS,)),
    "order_changes": (2, ("order_drafts",)),  # not in the table: what a change takes out of an Order and puts in
    "seats": (2, ("agents", "desks", "gates")),
    "kernel_summary": (2, ()),  # not in the table: the plain-language summary of a Kernel change
    "questions": (2, ()),  # not in the table: questions to a person at a terminal
    # 3: one agent call, the orchestrator protocol and its ops, one segment's step loop
    "calls": (3, ()), "workflow_host": (3, ("calls",)), "ops": (3, (PEERS,)),
    "review_copy": (3, ("candidate_checks",)), "order_ops": (3, ("desks", "decision")),
    "step": (3, ("workflow_host", "ops", "calls", "gates", "seats", "runs")),
    "candidate_checks": (3, ()),  # not in the table: checks of a candidate tree; review_copy's row names it
    "tidy": (3, ()),  # not in the table: deletes what old Runs left, by itself and as `sia tidy`
    # 4: the Lines
    "landing": (4, ("step", "runs")),
    "version_flow": (4, ("landing", "publish", "versions", "candidate_checks", "self_check")),
    "kernel_flow": (4, ("landing", "kernel_gate", "kernel_box", "kernel_checks", "kernel_pr", "kernel_line", "kernels",
                        "kernel_approval", "core_review")),
    "kernel_gate": (4, ("kernel_approval",)), "kernel_box": (4, ()),
    "kernel_checks": (4, ("kernel_box", "roundtrip_check")), "kernel_pr": (4, ("publish", "github_channel")),
    "projects": (4, ("config", "desks")), "line_packages": (4, ()), "project_tree": (4, ("github_channel",)),
    "own_folder": (4, ("projects", "project_tree", "new_folder")),
    "new_folder": (4, ("project_tree",)),  # not in the table: the first commit of a person's folder, and the command that tests it
    "project_flow": (4, ("landing", "projects", "project_tree", "line_packages", "own_folder")),
    "self_check": (4, ()),  # not in the table: the SIA Line's self check; it imports calls, version_flow names it
    "model_login": (4, ()),  # not in the table: the model a gateway program works with; it imports calls
    # 5: dispatching Orders, and what runs beside it
    "order_queue": (5, ("desks", "runs")), "dispatch": (5, ("landing", "order_queue", "gates", "seats")),
    "order_moves": (5, ("order_queue", "picking", "resuming")),
    "parallel": (5, ("dispatch", "kernels", "keeper", "picking")),
    "picking": (5, ()), "keeper": (5, ("advice",)), "triage": (5, ()), "publish": (5, ()), "kernels": (5, ()),
    "sia_switch": (5, ()), "own_commands": (5, ()), "query": (5, ()),
    "inbox": (5, ("keeper", "picking", "triage")),  # not in the table: what `sia inbox` says about their records
    "advice": (5, ("inbox", "keeper", "picking")),  # not in the table: what the keeper would answer to what stands there
    "onboard": (5, ()), "service": (5, ()), "resuming": (5, ()),  # not in the table: verbs and the resume policy
    # 6: the handle and the command line
    "supervisor": (6, ("*",)), "cli": (6, ("supervisor", "doctor", "demo", "start", "console", "desktop", "status", "changes", "wish")),
    "status": (6, ()),  # not in the table: what `sia status` shows
    "changes": (6, ("status",)),  # not in the table: what `sia changes` shows
    "wish": (6, ()),  # not in the table: `sia order write`
    "doing": (2, ()),  # not in the table: what a program's output tells of its work, for status
    "doctor": (6, ()),  # not in the table: `sia init` and `sia doctor`
    "demo": (6, ("doctor", "console")),  # not in the table: `sia demo`
    "start": (6, ("doctor", "supervisor", "console", "desktop")),  # not in the table: `sia start`
    "console": (6, ("doctor",)),  # not in the table: `sia open`
    "desktop": (6, ("doctor", "console")),  # not in the table: `sia open --app`
    "__main__": (6, ("cli",)),  # not in the table: python3 -m kernel
    "roundtrip_check": (6, ()),  # not in the table: a program of its own (python3 -m kernel.roundtrip_check)
}
# Imports the layers do not allow today, each with where it is made. Untangle one, then drop its entry; the list only
# shrinks. "local import (cycle)" ones are also in LOCAL_IMPORTS.
LAYER_EXCEPTIONS = {
    ("kernel/agents.py", "launcher"):
        "L2 -> L2, same layer: module level, claude_argv, codex_argv, the launches and the adapters' launch",
    ("kernel/agents.py", "seats"): "L2 -> L2, local import (cycle): Team.agencies, Team.slots_of, Team.assign",
    ("kernel/calls.py", "projects"): "L3 -> L4, local import (cycle): call_agent, run_triage",
    ("kernel/calls.py", "triage"): "L3 -> L5, local import (cycle): run_triage.doc, run_triage",
    ("kernel/candidate_checks.py", "line_packages"): "L3 -> L4, upward: run",
    ("kernel/candidate_checks.py", "project_flow"): "L3 -> L4, local import (cycle): run",
    ("kernel/candidate_checks.py", "projects"): "L3 -> L4, upward: remote_status",
    ("kernel/config.py", "seats"): "L1 -> L2, upward: check",
    ("kernel/decision.py", "triage"): "L2 -> L5, local import (cycle): from_config",
    ("kernel/desks.py", "project_tree"): "L2 -> L4, local import (cycle): Desk.gh",
    ("kernel/desks.py", "projects"):
        "L2 -> L4, local import (cycle): Desk.project_of, _registered, label_of_project and 3 more",
    ("kernel/desks.py", "workflow_host"): "L2 -> L3, local import (cycle): Desk.gh",
    ("kernel/keeper.py", "kernels"): "L5 -> L5, same layer: kernels_draining",
    ("kernel/keeper.py", "parallel"): "L5 -> L5, local import (cycle): perform",
    ("kernel/keeper.py", "picking"): "L5 -> L5, same layer: module level, _is_order, write_materials and 1 more",
    ("kernel/keeper.py", "resuming"): "L5 -> L5, same layer: module level, resume_problem, _facts",
    ("kernel/keeper.py", "supervisor"): "L5 -> L6, local import (cycle): round_main",
    ("kernel/kernel_checks.py", "kernel_gate"): "L4 -> L4, same layer: checks, _checks_in",
    ("kernel/kernel_gate.py", "publish"): "L4 -> L5, upward: Settings, settings",
    ("kernel/kernel_pr.py", "kernel_gate"): "L4 -> L4, same layer: _publishing, _push_branch, open_pr and 2 more",
    ("kernel/landing.py", "kernel_flow"): "L4 -> L4, local import (cycle): lines",
    ("kernel/landing.py", "project_flow"): "L4 -> L4, local import (cycle): lines",
    ("kernel/landing.py", "version_flow"): "L4 -> L4, local import (cycle): lines",
    ("kernel/limits.py", "plan_usage"): "L0 -> L0, local import (cycle): _plan_limits",
    ("kernel/login_check.py", "agents"): "L2 -> L2, same layer: what_to_do, check, _check_claude and 10 more",
    ("kernel/login_check.py", "claude_login"): "L2 -> L2, same layer: what_to_do, _check_claude",
    ("kernel/login_check.py", "launcher"): "L2 -> L2, same layer: what_to_do, _check_claude, _check_codex, _codex_file",
    ("kernel/order_ops.py", "advice"): "L3 -> L5, local import (cycle): approve",
    ("kernel/order_ops.py", "keeper"): "L3 -> L5, local import (cycle): approve_and_lock, _approve_as_shown",
    ("kernel/order_ops.py", "projects"): "L3 -> L4, local import (cycle): _own_project",
    ("kernel/order_ops.py", "triage"): "L3 -> L5, upward: op_suggest_label.ask",
    ("kernel/order_ops.py", "workflow_host"):
        "L3 -> L3, same layer: approve_and_lock, _not_moved, op_submit_spec and 7 more",
    ("kernel/own_commands.py", "query"): "L5 -> L5, same layer: run",
    ("kernel/parallel.py", "order_queue"): "L5 -> L5, same layer: Pool.start_new, _idle_report, _report",
    ("kernel/parallel.py", "publish"): "L5 -> L5, same layer: Pool.look_around",
    ("kernel/parallel.py", "resuming"): "L5 -> L5, same layer: Pool, Pool.open, Pool.launch",
    ("kernel/parallel.py", "supervisor"): "L5 -> L6, local import (cycle): worker_main, Pool.stop",
    ("kernel/picking.py", "keeper"): "L5 -> L5, local import (cycle): _apply_verdict, _done_by, _done_check and 3 more",
    ("kernel/picking.py", "resuming"): "L5 -> L5, same layer: module level, _stuck",
    ("kernel/project_flow.py", "kernel_flow"): "L4 -> L4, same layer: prepare",
    ("kernel/project_flow.py", "publish"): "L4 -> L5, upward: _body",
    ("kernel/project_queues.py", "order_queue"): "L2 -> L5, upward: look",
    ("kernel/project_queues.py", "workflow_host"): "L2 -> L3, upward: _bad, _good",
    ("kernel/project_tree.py", "publish"): "L4 -> L5, upward: _env, git",
    ("kernel/projects.py", "line_packages"): "L4 -> L4, same layer: registry, line_problem, lines_text and 1 more",
    ("kernel/projects.py", "project_tree"): "L4 -> L4, same layer: registry, registered, add and 4 more",
    ("kernel/records.py", "plan_usage"): "L0 -> L0, same layer: program_usage, _quota_span, usage_lines and 2 more",
    ("kernel/records.py", "runs"): "L0 -> L1, local import (cycle): summary_text, attempt_text",
    ("kernel/resuming.py", "kernels"): "L5 -> L5, same layer: _now",
    ("kernel/review_copy.py", "project_flow"): "L3 -> L4, local import (cycle): op_run_checks",
    ("kernel/review_copy.py", "project_tree"): "L3 -> L4, upward: _seen, op_remote_check, build_review_copy and 1 more",
    ("kernel/review_copy.py", "projects"): "L3 -> L4, upward: _seen, op_remote_check, build_review_copy and 1 more",
    ("kernel/review_copy.py", "workflow_host"):
        "L3 -> L3, same layer: op_run_checks, op_remote_check, build_review_copy",
    ("kernel/runs.py", "desks"): "L1 -> L2, upward: RunStore.create",
    ("kernel/runs.py", "resuming"): "L1 -> L5, local import (cycle): RunStore.end_segment",
    ("kernel/seats.py", "line_packages"): "L2 -> L4, local import (cycle): check",
    ("kernel/service.py", "kernels"): "L5 -> L5, same layer: unit",
    ("kernel/sia_switch.py", "kernels"): "L5 -> L5, same layer: _repo_of, _forward",
    ("kernel/sia_switch.py", "publish"): "L5 -> L5, same layer: _back",
    ("kernel/step.py", "review_copy"): "L3 -> L3, same layer: run_segment, next_step",
    ("kernel/survivors.py", "launcher"): "L0 -> L2, upward: find, _look, blind and 1 more",
    ("kernel/version_flow.py", "kernels"): "L4 -> L5, upward: _kernel_visible",
    ("kernel/version_flow.py", "projects"): "L4 -> L4, same layer: _recover_interrupted",
    ("kernel/workflow_host.py", "line_packages"):
        "L3 -> L4, upward: orchestrator_input, sanitize_next, ask_orchestrator",
    ("kernel/workflow_host.py", "picking"): "L3 -> L5, local import (cycle): ask_orchestrator",
    ("kernel/workflow_host.py", "project_flow"): "L3 -> L4, local import (cycle): orchestrator_input",
    ("kernel/workflow_host.py", "projects"): "L3 -> L4, local import (cycle): decision_maker",
    ("kernel/workflow_host.py", "triage"): "L3 -> L5, local import (cycle): decision_maker, _ask",
}
# Function-local kernel imports. Each stays inside its function because at module level it would close an import
# cycle: the value is the module-level path that leads back. Once that path is gone, move the import to the top of
# the file and drop the entry. Any other kernel import goes at the top of the file.
LOCAL_IMPORTS = {
    ("kernel/agents.py", "Team.agencies", "seats"): "seats -> agents",
    ("kernel/agents.py", "Team.assign", "seats"): "seats -> agents",
    ("kernel/agents.py", "Team.slots_of", "seats"): "seats -> agents",
    ("kernel/calls.py", "call_agent", "projects"): "projects -> project_queues -> workflow_host -> calls",
    ("kernel/calls.py", "run_triage", "projects"): "projects -> project_queues -> workflow_host -> calls",
    ("kernel/calls.py", "run_triage", "triage"): "triage -> workflow_host -> calls",
    ("kernel/candidate_checks.py", "run", "project_flow"): "project_flow -> candidate_checks",
    ("kernel/decision.py", "from_config", "triage"): "triage -> decision",
    ("kernel/desks.py", "Desk.gh", "project_tree"): "project_tree -> desks",
    ("kernel/desks.py", "Desk.gh", "workflow_host"): "workflow_host -> desks",
    ("kernel/desks.py", "Desk.project_of", "projects"): "projects -> desks",
    ("kernel/desks.py", "label_of_project", "projects"): "projects -> desks",
    ("kernel/desks.py", "may_write", "projects"): "projects -> desks",
    ("kernel/desks.py", "wrong_projects", "projects"): "projects -> desks",
    ("kernel/desks.py", "_registered", "projects"): "projects -> desks",
    ("kernel/desks.py", "project_problem", "projects"): "projects -> desks",
    ("kernel/keeper.py", "Watch._waiting", "advice"): "advice -> keeper",
    ("kernel/keeper.py", "round_main", "advice"): "advice -> keeper",
    ("kernel/keeper.py", "perform", "parallel"): "parallel -> keeper",
    ("kernel/keeper.py", "round_main", "supervisor"): "supervisor -> keeper",
    ("kernel/landing.py", "lines", "kernel_flow"): "kernel_flow -> landing",
    ("kernel/landing.py", "lines", "project_flow"): "project_flow -> landing",
    ("kernel/landing.py", "lines", "version_flow"): "version_flow -> landing",
    ("kernel/limits.py", "_plan_limits", "plan_usage"): "plan_usage -> limits",
    ("kernel/order_ops.py", "approve", "advice"): "advice -> order_ops",
    ("kernel/order_ops.py", "_own_project", "projects"): "projects -> project_queues -> order_queue -> order_ops",
    ("kernel/order_ops.py", "approve_and_lock", "keeper"): "keeper -> order_ops",
    ("kernel/order_ops.py", "_approve_as_shown", "keeper"): "keeper -> order_ops",
    ("kernel/order_queue.py", "_once_more", "projects"): "projects -> project_queues -> order_queue",
    ("kernel/order_queue.py", "_once_more", "review_copy"): "review_copy -> projects -> project_queues -> order_queue",
    ("kernel/parallel.py", "Pool.stop", "supervisor"): "supervisor -> parallel",
    ("kernel/parallel.py", "worker_main", "supervisor"): "supervisor -> parallel",
    ("kernel/picking.py", "_apply_verdict", "keeper"): "keeper -> picking",
    ("kernel/picking.py", "_done_by", "keeper"): "keeper -> picking",
    ("kernel/picking.py", "_done_check", "keeper"): "keeper -> picking",
    ("kernel/picking.py", "_draft_answered", "keeper"): "keeper -> picking",
    ("kernel/picking.py", "edited", "keeper"): "keeper -> picking",
    ("kernel/picking.py", "order_asked", "keeper"): "keeper -> picking",
    ("kernel/publish.py", "_enqueue", "version_flow"): "version_flow -> publish",
    ("kernel/publish.py", "candidate", "version_flow"): "version_flow -> publish",
    ("kernel/publish.py", "installed", "version_flow"): "version_flow -> publish",
    ("kernel/publish.py", "rolled_back", "version_flow"): "version_flow -> publish",
    ("kernel/records.py", "attempt_text", "runs"): "runs -> records",
    ("kernel/records.py", "summary_text", "runs"): "runs -> records",
    ("kernel/review_copy.py", "op_run_checks", "project_flow"): "project_flow -> review_copy",
    ("kernel/runs.py", "RunStore.end_segment", "resuming"): "resuming -> runs",
    ("kernel/seats.py", "check", "line_packages"): "line_packages -> config -> seats",
    ("kernel/workflow_host.py", "_ask", "triage"): "triage -> workflow_host",
    ("kernel/workflow_host.py", "ask_orchestrator", "picking"): "picking -> workflow_host",
    ("kernel/workflow_host.py", "decision_maker", "projects"): "projects -> project_queues -> workflow_host",
    ("kernel/workflow_host.py", "decision_maker", "triage"): "triage -> workflow_host",
    ("kernel/workflow_host.py", "orchestrator_input", "project_flow"): "project_flow -> review_copy -> workflow_host",
}

# Supplier programs by name: Claude Code, Codex, OpenCode, however spelled. Only the modules that speak to a supplier
# name one; the rest of the Kernel asks kernel/supply.py and does not care who does the work.
# The names come from the program table, so a new supplier is counted from the day it is added.
SUPPLIER = re.compile("|".join(sorted({p.family.split("-")[0] for p in supply.PROGRAMS.values()})), re.IGNORECASE)
SUPPLIER_MODULES = {
    "kernel/supply.py": "the agent programs and the supplier each belongs to",
    "kernel/agents.py": "the adapters: each supplier's command line and output",
    "kernel/fake_agent.py": "the test programs that imitate each supplier",
    "kernel/launcher.py": "each supplier's sandbox rules and instance state",
    "kernel/claude_login.py": "Claude Code's own login",
    "kernel/login_check.py": "each supplier's login check",
    "kernel/plan_usage.py": "each supplier's quota and token readings",
}
# Lines that still name a supplier outside SUPPLIER_MODULES, by file. Move each behind kernel/supply.py or into a
# supplier module, then lower the count; it only shrinks. What is left names a file, a command or an example, not a
# decision about who works:
SUPPLIER_LEAKS = {
    "kernel/demo.py": 1,         # the scripted agent the demo runs, by its name in the Kernel config
    "kernel/core_review.py": 3,  # the test modules each core area's review runs (tests.test_claude_login, test_codex)
    "kernel/kernel_flow.py": 1,  # "for example Codex": an example of another family, in the words a person reads
    "kernel/kernel_line.py": 3,  # the path kernel/claude_login.py in the protected lists
    "kernel/ownership.py": 4,    # the paths of the ADRs and measurements written about each supplier
}


def supplier_lines(path: Path) -> list[int]:
    """Lines where a file's code names a supplier: a name, attribute, argument, import or string. Not a comment or a
    docstring."""
    tree = parse(path)
    docs = {id(n.body[0].value) for n in ast.walk(tree)
            if isinstance(n, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) and n.body
            and isinstance(n.body[0], ast.Expr) and isinstance(n.body[0].value, ast.Constant)}
    out = set()
    for n in ast.walk(tree):
        words = [n.value] if isinstance(n, ast.Constant) and isinstance(n.value, str) and id(n) not in docs else \
            [w for f in ("id", "attr", "arg", "name", "asname", "module") if isinstance(w := getattr(n, f, None), str)]
        if any(SUPPLIER.search(w) for w in words):
            out.add(n.lineno)
    return sorted(out)


def kernel_imports(path: Path) -> list[tuple[str, str, int]]:
    """(kernel module imported, the function it is imported in or "" at module level, line) for a file."""
    out, names = [], {p.stem for p in KERNEL.glob("*.py")}

    def visit(node: ast.AST, scope: list[str], in_function: bool) -> None:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                visit(child, scope + [child.name], in_function or not isinstance(child, ast.ClassDef))
                continue
            targets = []
            if isinstance(child, ast.ImportFrom) and child.level and path.parent == KERNEL:
                # `from . import x` / `from .x import y` inside kernel/ count like the spelled-out forms
                targets = [child.module.split(".")[0]] if child.module else [a.name for a in child.names if a.name in names]
            elif isinstance(child, ast.ImportFrom) and child.level == 0 and child.module == "kernel":
                targets = [a.name for a in child.names if a.name in names]
            elif isinstance(child, ast.ImportFrom) and child.level == 0 and (child.module or "").startswith("kernel."):
                targets = [child.module.split(".")[1]]
            elif isinstance(child, ast.Import):
                targets = [a.name.split(".")[1] for a in child.names if a.name.startswith("kernel.")]
            out.extend((t, ".".join(scope) if in_function else "", child.lineno) for t in targets if t != path.stem)
            visit(child, scope, in_function)
    visit(parse(path), [], False)
    return out


def may_import(module: str, target: str) -> bool:
    layer, named = LAYERS[module]
    return (LAYERS[target][0] < layer or target in named or "*" in named
            or PEERS in named and LAYERS[target][0] == layer)


def module_level_imports() -> dict[str, set[str]]:
    return {p.stem: {t for t, scope, _ in kernel_imports(p) if not scope} for p in KERNEL.glob("*.py")}


def leads_back(graph: dict[str, set[str]], start: str, goal: str) -> bool:
    seen, todo = {start}, [start]
    while todo:
        for nxt in graph.get(todo.pop(), ()):
            if nxt == goal:
                return True
            if nxt not in seen:
                seen.add(nxt)
                todo.append(nxt)
    return start == goal


class KernelBoundary(unittest.TestCase):
    def test_kernel_never_imports_modifiable_code(self):
        found = imports_of(KERNEL, {"sia"})
        self.assertEqual(found, [], "\nThe Kernel must not import code of SIA's own part: the Kernel process is outside the sandbox. "
                                    "To run code of SIA's own part, do as kernel/self_check.py does and "
                                    "start another process in the sandbox with sandbox_run.run.")

    def test_kernel_never_loads_code_into_its_own_process(self):
        found = imports_of(KERNEL, CODE_LOADING_MODULES)
        for p in sources(KERNEL):
            found += [f"{where(p, n.lineno)} calls {n.func.id}()" for n in ast.walk(parse(p))
                      if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)
                      and n.func.id in CODE_LOADING_BUILTINS]
        self.assertEqual(found, [], "\nThe Kernel does not load or run code in its own process. To run code from elsewhere, "
                                    "pass the start statement as an argument to a child process in the sandbox (see kernel/self_check.py).")

    def test_only_listed_kernel_files_start_processes(self):
        starters = {str(p.relative_to(REPO)) for p in sources(KERNEL) if starts_processes(parse(p))}
        unlisted = sorted(starters - set(PROCESS_STARTERS))
        self.assertEqual(unlisted, [], "\nThese Kernel files start processes but are not on the list. Code of instances and of "
                                       "SIA's own part "
                                       "may start only through kernel/launcher.py's sandbox; if what starts here is something else, "
                                       "add the file and what it starts to PROCESS_STARTERS in this file.")
        stale = sorted(set(PROCESS_STARTERS) - starters)
        self.assertEqual(stale, [], "\nThese files on the list no longer start processes (or no longer exist): "
                                    "remove them from PROCESS_STARTERS.")


class ModifiablePartBoundary(unittest.TestCase):
    def test_modifiable_code_never_imports_the_kernel_and_uses_only_the_standard_library(self):
        # The same function as the check the Kernel runs on a candidate before a swap.
        found = boundaries.modifiable_problems(REPO)
        self.assertEqual(found, [], "\nEach line above says how to fix it: SIA's own part does not import the Kernel (it asks the "
                                    "Kernel through the orchestration protocol's "
                                    "JSON), and uses only the Python standard library (it asks the decision maker before it needs "
                                    "a third-party package).")


class StandardLibraryOnly(unittest.TestCase):
    def test_kernel_uses_only_the_standard_library(self):
        found = boundaries.non_stdlib_imports(KERNEL, {"kernel"}, REPO, skip=(VENDOR,))
        self.assertEqual(found, [], "\nThe Kernel and SIA's own part use only the Python standard library. "
                                    "When a third-party package is really needed, ask the decision maker first; do not import it.")


class FieldsNamedOnce(unittest.TestCase):
    def test_no_class_in_the_kernel_names_a_field_twice(self):
        """Python keeps the last of the two and says nothing: two values then share one field."""
        fields = {(where(p, c.lineno), c.name): [n.target.id for n in c.body if isinstance(n, ast.AnnAssign)]
                  for p in sources(KERNEL) for c in ast.walk(ast.parse(p.read_text())) if isinstance(c, ast.ClassDef)}
        self.assertEqual([(*at, x) for at, names in fields.items() for x in sorted(set(names)) if names.count(x) > 1], [])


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


class KernelLayers(unittest.TestCase):
    """The Kernel's modules sit in layers (LAYERS): an import goes to a lower layer, or to what the row names."""

    def test_every_kernel_module_has_a_layer(self):
        modules = {p.stem for p in KERNEL.glob("*.py")} - {"__init__"}
        self.assertEqual(sorted(modules - set(LAYERS)), [], "\nGive each new kernel module its layer in LAYERS, and its place on the "
                         "Kernel Line's lists (tests.test_kernel_line and tests.test_core_review hold those).")
        self.assertEqual(sorted(set(LAYERS) - modules), [], "\nThese modules are gone: drop them from LAYERS.")

    def test_imports_follow_the_layers(self):
        found = {}
        for p in sorted(KERNEL.glob("*.py")):
            for target, _, line in kernel_imports(p):
                if p.stem in LAYERS and target in LAYERS and not may_import(p.stem, target):
                    found.setdefault((p.relative_to(REPO).as_posix(), target), where(p, line))
        new = [f"{place} imports {key[1]}" for key, place in found.items() if key not in LAYER_EXCEPTIONS]
        self.assertEqual(new, [], "\nThese imports go against LAYERS. Import from a lower layer, or move the code so "
                                  "the import goes down; LAYER_EXCEPTIONS only shrinks.")
        stale = sorted(key for key in LAYER_EXCEPTIONS if key not in found)
        self.assertEqual(stale, [], "\nThese imports are gone or allowed now: drop them from LAYER_EXCEPTIONS.")


class KernelImports(unittest.TestCase):
    """Kernel imports go at the top of the file. Only the ones in LOCAL_IMPORTS stay inside a function, each because
    at module level it would close an import cycle."""

    def test_no_kernel_file_imports_the_bare_package(self):
        # `import kernel` then `kernel.x.y` reaches a module by attribute, which the scans below cannot see
        bare = [f"{p.name}:{n.lineno}" for p in sorted(KERNEL.glob("*.py")) for n in ast.walk(parse(p))
                if isinstance(n, ast.Import) and any(a.name == "kernel" for a in n.names)]
        self.assertEqual(bare, [], "import the module you use: `from kernel import x`")


    def test_kernel_imports_are_at_the_top_of_the_file(self):
        found = {}
        for p in sorted(KERNEL.glob("*.py")):
            for target, scope, line in kernel_imports(p):
                if scope:
                    found.setdefault((p.relative_to(REPO).as_posix(), scope, target), where(p, line))
        new = [f"{place} imports {key[2]} inside {key[1]}" for key, place in found.items() if key not in LOCAL_IMPORTS]
        self.assertEqual(new, [], "\nMove these imports to the top of the file. Only an import that would close a "
                                  "cycle there stays inside a function, listed in LOCAL_IMPORTS with the path back.")
        stale = sorted(key for key in LOCAL_IMPORTS if key not in found)
        self.assertEqual(stale, [], "\nThese function-local imports are gone: drop them from LOCAL_IMPORTS.")

    def test_each_local_import_would_close_a_cycle(self):
        graph = module_level_imports()
        free = sorted(key for key in LOCAL_IMPORTS if not leads_back(graph, key[2], Path(key[0]).stem))
        self.assertEqual(free, [], "\nThese no longer close a cycle: move the import to the top of the file and drop "
                                   "the entry from LOCAL_IMPORTS.")


class SupplierNames(unittest.TestCase):
    """The Kernel does not care who does the work: outside SUPPLIER_MODULES no file names a supplier program."""

    def test_only_the_supplier_modules_name_a_supplier(self):
        found = {p.relative_to(REPO).as_posix(): supplier_lines(p) for p in sorted(KERNEL.glob("*.py"))}
        over = [where(REPO / f, line) for f, lines in found.items()
                if f not in SUPPLIER_MODULES and len(lines) > SUPPLIER_LEAKS.get(f, 0) for line in lines]
        self.assertEqual(over, [], "\nThese files name a supplier program (Claude Code, Codex, OpenCode) on more lines "
                                   "than SUPPLIER_LEAKS allows. Ask kernel/supply.py (supply.program(name)) instead, "
                                   "or move the supplier's own code into one of SUPPLIER_MODULES.")
        # A count that is now too high is not a failure: a Kernel Line Run that removes a leak cannot edit this
        # file (tests/ is pinned), so failing here would block the very change we want. Lower counts by hand.
        self.assertEqual(sorted(f for f in SUPPLIER_MODULES if f not in found), [], "\nGone: drop from SUPPLIER_MODULES.")


# Every method of GhGitHub that reads GitHub, with the gh commands it runs ("?" is an argument that is not a literal).
# tests/test_trusted_authors.py (RealChannel) calls each one with untrusted content in every answer.
GH_READS = {
    "visibility": {("repo", "view")}, "labels": {("label", "list")}, "get_issue": {("issue", "view")},
    "list_issues": {("issue", "list")}, "list_finished": {("issue", "list")}, "read_file": {("api", "?")}, "files": {("api", "?")},
    "find_pr": {("pr", "list"), ("api", "user")}, "get_pr": {("pr", "view")}, "open_prs": {("pr", "list")}, "pr_diff": {("pr", "diff")},
}
GH_WRITES = {("issue", "create"), ("issue", "edit"), ("issue", "comment"), ("issue", "close"), ("issue", "reopen"),
             ("label", "create"),
             ("pr", "create"), ("pr", "edit"), ("pr", "comment"), ("pr", "merge"), ("pr", "close")}


class SandboxCommands(unittest.TestCase):
    """launcher.sandboxed_argv and kernel_box.box_command put together what starts a sandbox of macOS. Both see to it that a crash in
    there opens no window on the person's screen (launcher.crash_in_silence)."""

    def test_no_other_place_puts_one_together(self):
        files = [*KERNEL.glob("*.py"), *(REPO / "guard").glob("*.py"), *(f for f in (REPO / "bin").iterdir() if f.is_file())]
        places = [f.name for f in files for _ in re.findall(r'(?:SANDBOX_EXEC|sandbox-exec"), "-p"', f.read_text(encoding="utf-8"))]
        # The second one in launcher.py asks with /usr/bin/true whether a sandbox starts at all (sandbox_problem)
        self.assertEqual(sorted(places), ["kernel_box.py", "launcher.py", "launcher.py"],
                         "Have the command built by launcher.sandboxed_argv or kernel_box.box_command")

    def test_python_has_the_path_there_that_the_sandbox_shows(self):
        """sys.executable can be a link in a home folder, which the sandbox hides."""
        for name in ("agents", "own_commands", "self_check", "workflow_host"):  # what these start runs in the sandbox
            self.assertNotIn("sys.executable", (KERNEL / f"{name}.py").read_text(encoding="utf-8"), "launcher.python() is the one to take")


class GitHubThroughTheChannel(unittest.TestCase):
    """GitHub data enters the Kernel only through kernel/github_channel.py, which drops what untrusted accounts wrote
    (ADR-0036).

    These scans catch honest mistakes: a new `gh` call or GitHub API URL written in the plain way, outside the channel.
    They are not proof against code written to slip past them (a name built from pieces, a call through a variable);
    the core review of every Kernel change is what stands in the way of that."""

    def test_no_kernel_file_but_the_channel_runs_gh_or_calls_githubs_api(self):
        found = []
        scripts = sorted(p for p in (REPO / "bin").iterdir() if p.is_file())  # Python scripts without the .py
        for p in [*boundaries.sources(KERNEL, skip=(VENDOR,)), *boundaries.sources(REPO / "guard"), *scripts]:
            rel = p.relative_to(REPO).as_posix()
            if rel == "kernel/github_channel.py":
                continue
            for node in ast.walk(parse(p)):
                if isinstance(node, ast.Constant) and isinstance(node.value, str) and (
                        "api.github.com" in node.value or "graphql" in node.value.lower()):
                    found.append(f"{rel}:{node.lineno} names GitHub's API")
                elif isinstance(node, (ast.List, ast.Tuple)) and node.elts and isinstance(node.elts[0], ast.Constant) \
                        and node.elts[0].value == "gh":
                    found.append(f"{rel}:{node.lineno} builds a gh command")
                elif isinstance(node, ast.Call) and node.args and isinstance(node.args[0], ast.Constant) \
                        and node.args[0].value == "gh" and rel != "kernel/launcher.py":
                    found.append(f"{rel}:{node.lineno} looks for gh")
                elif isinstance(node, (ast.Name, ast.Attribute)) and (getattr(node, "id", None) or
                                                                       getattr(node, "attr", None)) == "GH_BIN" \
                        and rel != "kernel/launcher.py":
                    found.append(f"{rel}:{node.lineno} uses GH_BIN")
        self.assertEqual(found, [], "\nOnly kernel/github_channel.py reads GitHub: it drops what untrusted accounts "
                                    "wrote (ADR-0036). Add the read there instead.")

    def test_every_gh_read_in_the_channel_is_pinned_and_swept(self):
        tree = parse(KERNEL / "github_channel.py")
        cls = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "GhGitHub")
        reads: dict[str, set] = {}
        for fn in (n for n in cls.body if isinstance(n, ast.FunctionDef)):
            lists = {t.id: n.value.elts for n in ast.walk(fn) if isinstance(n, ast.Assign) and isinstance(n.value, ast.List)
                     for t in n.targets if isinstance(t, ast.Name)}  # args = ["issue", "create", ...]; _run(*args)
            for call in (n for n in ast.walk(fn) if isinstance(n, ast.Call)):
                if not (isinstance(call.func, ast.Attribute) and call.func.attr == "_run" and fn.name != "_run"):
                    continue
                args = call.args
                if args and isinstance(args[0], ast.Starred) and isinstance(args[0].value, ast.Name):
                    args = lists.get(args[0].value.id, args)
                words = tuple(a.value if isinstance(a, ast.Constant) else "?" for a in args[:2])
                if "--comments" in [a.value for a in args if isinstance(a, ast.Constant)]:
                    reads.setdefault(fn.name, set()).add(("--comments",))
                if words not in GH_WRITES:
                    reads.setdefault(fn.name, set()).add(words)
        self.assertEqual(reads, GH_READS, "\nA gh read in GhGitHub changed. Pass what it returns through trusted_view "
                                          "(issues, comments) or trusts (pull requests), call it in tests/"
                                          "test_trusted_authors.py RealChannel.test_nothing_an_untrusted_account_wrote_"
                                          "comes_out_of_any_read, then pin it in GH_READS (ADR-0036).")
        fields = next(n.value.value for n in cls.body if isinstance(n, ast.Assign)
                      and [t.id for t in n.targets if isinstance(t, ast.Name)] == ["FIELDS"])
        self.assertIn("author", fields.split(","), "without the author every issue is untrusted")


if __name__ == "__main__":
    unittest.main()
