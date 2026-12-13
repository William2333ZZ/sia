"""登录自检，以及"登录坏了就停下派新活"（受保护的内核；任务单 #22）。

- 派新 Run 前先确认要用到的智能体程序都登录得上：Claude Code 在沙箱里用和实例一样的方式做一次
  极小的调用（最便宜的模型、回答一个字）；Codex 用 `codex login status` 查 SIA 专用登录。
  通过后 CHECK_EVERY_SECONDS 内不再查。
- 某次调用因为登录或凭据出错（调用结果的 stop 是 agents.Login），那次 Run 按叫停收尾（可续做、不撤批准），
  内核记下"登录坏了"，停下派新活，告诉决定方要做什么；之后每 RECHECK_SECONDS 再查一次，
  查通了就接着派，并把因登录停下的 Run 接着做。
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import time
from decimal import Decimal
from pathlib import Path

from kernel import agents, claude_login, filelock, launcher, supply

CHECK_EVERY_SECONDS = 3600
RECHECK_SECONDS = 300
CHECK_TIMEOUT_SECONDS = 120
REAL = ("claude-code", "codex")


def _file(k) -> Path:
    return k.kernel_dir / "state" / "login.json"


def _load(k) -> dict:
    try:
        return json.loads(_file(k).read_text())
    except (OSError, ValueError):
        return {}


def _update(k, fn) -> dict:
    with filelock.rewriting(_file(k), lambda: _load(k)) as st:
        fn(st)
    return st


def broken(k) -> dict:
    """{程序: 说明}：记着登录坏了的程序。"""
    return _load(k).get("broken") or {}


def mark_broken(k, program: str, a: dict, output: str) -> None:
    def fn(st):
        st.setdefault("broken", {})[program] = {"at": time.time(), "attempt": a["id"], "output": output[:300]}
        st.pop("ok_at", None)
    _update(k, fn)
    k.record.event("login_broken", a["id"], program=program, output=output[:300])


def what_to_do(k, program: str) -> str:
    if program in ("codex", "fake-codex"):
        return ("请在终端运行一次下面这条命令重新登录 SIA 专用的 Codex：\n"
                f"  {agents.codex_login_command(k.login_dir('codex'))}\n")
    if program in ("opencode", "fake-opencode"):
        return "请核对内核配置 opencode 里的网关和密钥文件（SIA 不碰密钥的内容）。\n"
    if not claude_login.has_token(k.kernel_dir):
        return (f"请在终端运行一次 `{_sia(k)} claude-login`：用 Claude 订阅账号登录一次，"
                "长期令牌直接存进内核，之后实例不再依赖钥匙串里会过期的登录。\n")
    return (f"SIA 专用的 Claude 长期登录可能已失效或被撤销：请在终端重新运行一次 `{_sia(k)} claude-login`。\n")


def keychain_fix(k) -> str:
    """What stops instances reading the keychain (and with it the owner's GitHub login): SIA's own Claude login."""
    return what_to_do(k, "claude-code")


def _sia(k) -> str:
    return f"sia --home {k.home}"


# ---------------------------------------------------------------- 自检

def check(k, program: str, root: Path | None = None) -> str:
    """One real program's live login check, as before dispatch: "" when it passes, else what is wrong. A program that
    is not installed says so, not that its login failed. root: where the Claude Code check makes its instance (another
    one than a serving Kernel's, for `sia doctor`)."""
    if missing := agents.not_installed(program):
        return f"{missing.why}. {missing.fix}"
    return _check_claude(k, root) if program == "claude-code" else _check_codex(k)


def _check_claude(k, root: Path | None = None) -> str:
    """在沙箱里用和实例一样的登录方式做一次极小的调用。通过返回空字符串。"""
    root = root or k.home / "run" / "login-check"
    shutil.rmtree(root, ignore_errors=True)
    (root / "ws" / "impl").mkdir(parents=True)
    (root / "ws" / "review").mkdir()
    inst = launcher.Instance("implementer", Path(os.path.realpath(root / "ws")),
                             Path(os.path.realpath(root / "state")), keychain=k.keychain)
    argv = [str(launcher.claude_binary()), "-p", "只回答一个字：好", "--output-format", "json",
            "--model", "haiku", "--max-budget-usd", "0.05", "--tools", ""]
    # its stored login handed over as for every Claude Code start; on Linux its way out of the sandbox too (ADR-0039)
    launch = agents.through_egress(inst, agents.claude_launch(inst, argv, None))
    launcher.prepare_state(inst, (k.kernel_dir,), launch)
    env = launcher.build_env(inst, launch)
    fds = ()
    try:
        with launcher.serving_egress(inst, launch):
            handed, fds = launcher.handed_over(inst, launch, k.kernel_dir)
            env.update(handed)
            p = subprocess.run(launcher.sandboxed_argv(inst, list(launch.argv), (k.kernel_dir,), launch=launch),
                               env=env, pass_fds=fds, cwd=str(inst.write_zone), capture_output=True, text=True,
                               timeout=CHECK_TIMEOUT_SECONDS, stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        return f"Claude Code 的登录自检 {CHECK_TIMEOUT_SECONDS} 秒没有结果（网络或代理可能不通）。"
    finally:
        for fd in fds:
            os.close(fd)
        shutil.rmtree(root, ignore_errors=True)
    out = agents.parse_claude_json(p.stdout, p.returncode)
    if out.ok:
        return ""
    return f"Claude Code 登录不上（它说：{(out.output or p.stderr).strip()[:200]}）。"


def _check_codex(k) -> str:
    login = k.login_dir("codex")
    if not agents.codex_logged_in(login):
        return "SIA 专用的 Codex 登录还没有做。"
    env = {"PATH": "/usr/bin:/bin", "HOME": str(login), "CODEX_HOME": str(login)}
    try:
        p = subprocess.run([str(agents.codex_binary()), "login", "status"], env=env, capture_output=True,
                           text=True, timeout=CHECK_TIMEOUT_SECONDS, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired) as e:
        return f"Codex 的登录自检没有结果（{e}）。"
    if p.returncode == 0:
        return ""
    return f"Codex 登录不上（它说：{(p.stdout + p.stderr).strip()[:200]}）。"


def _check(k, team) -> dict[str, str]:
    problems = {}
    for program in sorted(team.programs):
        if program in REAL:
            why = check(k, program)
        else:  # 假程序：测试用内核配置里的 behaviors.login_check 模拟登录坏了
            adapter = team.adapters[program]
            why = "假登录失败" if (getattr(adapter, "behaviors", {}) or {}).get("login_check") == "fail" else ""
        if why:
            problems[program] = why
    return problems


def gate(k, team, force: bool = False) -> tuple[bool, str, bool]:
    """派新 Run 前问一下：能派吗？返回（能不能派，不能时的大白话，是不是刚刚从"登录坏了"恢复）。"""
    st = _load(k)
    now = time.time()
    was_broken = bool(st.get("broken"))
    if not force and not was_broken and now - st.get("ok_at", 0) < CHECK_EVERY_SECONDS:
        return True, "", False
    if was_broken and not force and now - st.get("tried_at", 0) < RECHECK_SECONDS:
        return False, _blocked_text(k, st["broken"]), False
    problems = _check(k, team)
    if problems:
        def fn(s):
            s["tried_at"] = now
            for program, why in problems.items():
                s.setdefault("broken", {}).setdefault(program, {"at": now, "attempt": None, "output": why})
        st = _update(k, fn)
        k.record.event("login_check_failed", None, problems=problems)
        return False, _blocked_text(k, st["broken"]), False

    def ok(s):
        s.update(ok_at=now, broken={}, tried_at=now)
    _update(k, ok)
    k.record.event("login_check_passed", None, programs=sorted(team.programs & set(REAL)) or sorted(team.programs))
    if was_broken:
        k.record.event("login_restored", None)
    return True, "", was_broken


def _blocked_text(k, br: dict) -> str:
    lines = ["SIA 暂停派新的工作：智能体登录不上。正在做的照常做完；修好后自动接着派。"]
    for program, info in sorted(br.items()):
        lines.append(f"- {supply.program(program).plain}：{str(info.get('output', ''))[:200]}")
        lines.append("  " + what_to_do(k, program).strip())
    return "\n".join(lines)
