"""The always-on dispatcher (ADR-0031): the operating system's service manager keeps `sia serve` running.

    sia service install     write the job (launchd agent on macOS, systemd user unit on Linux) and start it
    sia service uninstall   unload it and remove the job file
    sia service status      what is installed, whether it runs, and what holds it back

The stop rule. The job restarts the dispatcher only after it failed: a non-zero exit or a signal (launchd
KeepAlive SuccessfulExit=false, systemd Restart=on-failure), at most once a minute. A deliberate stop is a mark
on disk, not an exit code: `sia stop` writes <home>/kernel/service/stopped before it stops anything, and the
guard's hard stop leaves <home>/kernel/guard/stopped. A serve started by the job (SIA_SERVICE=1 in its
environment) looks for either mark before anything else and, if one is there, exits 0, so the manager leaves it
down, across reboots too. Only `sia service install` lifts the first mark; only a person's `guard resume` lifts
the second. A serve the operator starts by hand ignores both.

The job runs the Kernel copy that installed it (bin/sia of this process's tree). That copy hands serve to the
current Kernel on every start (kernels.hand_over), and a running dispatcher re-executes itself in place on a
switch (kernels.reexec, same process id), so the job survives Kernel switches without being rewritten.
The hold is decided by that installing copy before the hand-over, so an older current Kernel cannot skip it.

Only the operator's command calls launchctl or systemctl, through one runner; serve, the keeper and Runs never do.
The functions that produce the job text and the commands are pure.
"""

from __future__ import annotations

import argparse
import json
import os
import plistlib
import re
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path

from kernel import kernels
from kernel.runs import EXIT_FAILED, EXIT_OK, EXIT_REFUSED

ENV = "SIA_SERVICE"  # set to "1" in the job: this serve was started by the service manager
RESTART_SECONDS = 60
# What a serve started by the service manager needs from the installing terminal: its PATH (git, gh) and proxy
# (GitHub). The same list as guard/__main__.py's JOB_ENV. A value that carries a user name and password is left out.
JOB_ENV = ("PATH", "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY",
           "http_proxy", "https_proxy", "all_proxy", "no_proxy")
LAUNCHCTL, SYSTEMCTL = "launchctl", "systemctl"
SYSTEMS = {"darwin": "launchd", "linux": "systemd"}


def marks(home: Path) -> tuple[tuple[Path, str, str], ...]:
    """Each deliberate-stop mark: (file, who left it, how to lift it). While one exists the job does not start serve."""
    return (
        (home / "kernel" / "service" / "stopped", "`sia stop` 留下的“有意停下”标记",
         "运行 `sia service install`"),
        (home / "kernel" / "guard" / "stopped", "看护的“已停”标记（`guard stop`，或装着看护时的 `sia stop` 留下的）",
         f"由人运行 `python3 {home / 'kernel' / 'guard'} resume --home {home}` 撤掉它，再运行 `sia service install`"),
    )


def held(home: Path) -> list[tuple[str, str]]:
    """The marks present now, as (who left it, how to lift it). Empty: the job may start serve."""
    return [(who, lift) for f, who, lift in marks(home) if f.exists()]


def held_back(argv: list[str]) -> str:
    """Called first thing by kernel/cli.py, before the hand-over to the current Kernel. For a serve started by the
    job while a deliberate-stop mark exists, returns what to print before exiting 0. Otherwise an empty string."""
    if os.environ.get(ENV) != "1":
        return ""
    pre = argparse.ArgumentParser(add_help=False)
    pre.add_argument("--home", default=os.environ.get("SIA_HOME"))
    pre.add_argument("cmd", nargs="?")
    known, _ = pre.parse_known_args(argv)
    if known.cmd != "serve" or not known.home:
        return ""
    why = held(Path(os.path.realpath(known.home)))
    return "；".join(f"常驻服务没有启动派活：{who}还在。要它重新常驻：{lift}。" for who, lift in why)


def mark_stopped(k) -> str:
    """`sia stop` calls this before it stops anything: the job must not bring serve back, even while it waits to
    restart a dispatcher that just died. Written whether or not the job is installed. Returns what to tell."""
    f, installed = marks(k.home)[0][0], unit(k.home).file.exists()
    try:
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(json.dumps({"at": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "by": "sia stop"}))
    except OSError as e:
        return (f"注意：“有意停下”标记没写成（{e.__class__.__name__}），常驻服务可能在一分钟后把派活重新拉起来。"
                if installed else "")
    return ("常驻服务装着：已经留下“有意停下”标记，它不会把派活重新拉起来，重启电脑之后也不会。"
            "要它重新常驻：运行 `sia service install`。" if installed else "")


# ---------------------------------------------------------------- the job (pure)

@dataclass(frozen=True)
class Unit:
    """What the service manager is told to run for one SIA home."""
    system: str                         # "darwin" (launchd) or "linux" (systemd --user)
    home: Path
    name: str                           # launchd Label, or the systemd unit name without ".service"
    file: Path                          # the plist or unit file
    argv: tuple[str, ...]               # python, the installing Kernel's bin/sia, --home, home, serve
    env: tuple[tuple[str, str], ...]
    log: Path
    left_out: tuple[str, ...] = ()      # environment variables not written because their value carries a secret


def unit(home: Path, system: str | None = None, user_home: Path | None = None, environ=None,
         python: str | None = None, entry: Path | None = None) -> Unit:
    system = system or sys.platform
    user_home = user_home or Path.home()
    environ = os.environ if environ is None else environ
    slug = "".join(c if c.isascii() and c.isalnum() else "-" for c in str(home)).strip("-")
    if system == "linux":
        name, file = f"sia-serve-{slug}", user_home / ".config" / "systemd" / "user" / f"sia-serve-{slug}.service"
    else:
        name, file = f"sia.serve.{slug}", user_home / "Library" / "LaunchAgents" / f"sia.serve.{slug}.plist"
    env, left_out = [], []
    for key in JOB_ENV:
        value = environ.get(key, "")
        if not value or any(ord(c) < 32 for c in value):
            continue
        if key != "PATH" and key.upper() != "NO_PROXY" and "@" in value:
            left_out.append(key)
            continue
        env.append((key, value))
    argv = (python or sys.executable, str(entry or kernels.RUNNING_ROOT / "bin" / "sia"), "--home", str(home), "serve")
    return Unit(system, home, name, file, argv, (*env, (ENV, "1")),
                home / "kernel" / "service" / "serve.log", tuple(left_out))


def render(u: Unit) -> str:
    """The job file's text."""
    if u.system == "darwin":
        return plistlib.dumps({
            "Label": u.name,
            "ProgramArguments": list(u.argv),
            "EnvironmentVariables": dict(u.env),
            "WorkingDirectory": str(u.home),
            "RunAtLoad": True,
            "KeepAlive": {"SuccessfulExit": False},  # restart after a failure only; exit 0 means stay down
            "ThrottleInterval": RESTART_SECONDS,
            "AbandonProcessGroup": True,  # the Runs' processes outlive a dying dispatcher; the next one adopts them
            "ProcessType": "Interactive",  # no background throttling: as fast as a serve started in a terminal
            "StandardOutPath": str(u.log),
            "StandardErrorPath": str(u.log),
        }).decode()

    def spec(text: str) -> str:  # systemd expands % specifiers in every setting
        return text.replace("%", "%%")

    def quoted(text: str) -> str:
        return '"' + spec(text.replace("\\", "\\\\").replace('"', '\\"')) + '"'
    return "\n".join((
        "[Unit]",
        f"Description=SIA dispatcher (sia serve) for {spec(str(u.home))}",
        "",
        "[Service]",
        "Type=simple",
        f"WorkingDirectory={spec(str(u.home))}",
        "ExecStart=" + " ".join(quoted(a).replace("$", "$$") for a in u.argv),  # ExecStart expands $VARS
        "Environment=" + " ".join(quoted(f"{k}={v}") for k, v in u.env),
        "Restart=on-failure",  # a non-zero exit or a fatal signal; exit 0 means stay down
        f"RestartSec={RESTART_SECONDS}",
        "KillMode=process",  # the Runs' processes outlive a dying dispatcher; the next one adopts them
        f"StandardOutput=append:{spec(str(u.log))}",
        f"StandardError=append:{spec(str(u.log))}",
        "",
        "[Install]",
        "WantedBy=default.target",
        "",
    ))


def _domain() -> str:
    return f"gui/{os.getuid()}"


def query(u: Unit) -> list[str]:
    """The one command that asks the manager about the job."""
    if u.system == "darwin":
        return [LAUNCHCTL, "print", f"{_domain()}/{u.name}"]
    return [SYSTEMCTL, "--user", "show", "--property=LoadState,ActiveState,MainPID,ExecMainStatus", f"{u.name}.service"]


def state_of(u: Unit, code: int, out: str) -> tuple[str, str]:
    """Read query()'s answer: ("absent" | "loaded" | "running", a detail for people). systemd says it as
    `systemctl show` properties: a unit it cannot find is absent, an active one runs as its MainPID."""
    if u.system == "darwin":
        if code != 0:
            return "absent", ""
        state = re.search(r"^\s*state = (.+)$", out, re.M)
        found = re.search(r"^\s*pid = (\d+)$", out, re.M)
        running, pid = bool(state and state.group(1).strip() == "running"), found and found.group(1)
        last = re.search(r"^\s*last exit code = (.+)$", out, re.M)
        last = last and last.group(1).strip()
    else:
        said = dict(line.strip().partition("=")[::2] for line in out.splitlines() if "=" in line)
        if code != 0 or said.get("LoadState", "not-found") == "not-found":
            return "absent", ""
        running = said.get("ActiveState") in ("active", "reloading")
        pid = said.get("MainPID") if said.get("MainPID", "0") != "0" else None
        last = said.get("ExecMainStatus") if not running else None
    if running:
        return "running", f"进程 {pid}" if pid else ""
    return "loaded", f"上次退出：{last}" if last else ""


def install_steps(u: Unit, state: str) -> list[list[str]]:
    """Commands that load the written job and start it. A dispatcher the job is running is left alone: reloading
    would stop it, and with it every Run in progress. The new job text then applies from its next start."""
    if u.system == "linux":  # `enable --now` does not restart an active unit
        return [[SYSTEMCTL, "--user", "daemon-reload"], [SYSTEMCTL, "--user", "enable", "--now", f"{u.name}.service"]]
    load = [LAUNCHCTL, "bootstrap", _domain(), str(u.file)]
    return {"absent": [load], "loaded": [[LAUNCHCTL, "bootout", f"{_domain()}/{u.name}"], load], "running": []}[state]


def uninstall_steps(u: Unit, state: str) -> list[list[str]]:
    if u.system == "linux":
        return [[SYSTEMCTL, "--user", "disable", "--now", f"{u.name}.service"]]
    return [] if state == "absent" else [[LAUNCHCTL, "bootout", f"{_domain()}/{u.name}"]]


# ---------------------------------------------------------------- the command (the shell around the above)

def _run(argv: list[str]) -> tuple[int, str]:
    try:
        r = subprocess.run(argv, capture_output=True, text=True, timeout=120, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError) as e:
        return 127, f"{e.__class__.__name__}: {e}"
    return r.returncode, (r.stdout + r.stderr).strip()


def _apply(run, steps: list[list[str]]) -> str:
    """Run the steps in order. Returns an empty string, or what failed with the command to run by hand."""
    for argv in steps:
        code, out = run(argv)
        if code != 0:
            return f"`{' '.join(argv)}` 没有照办（退出码 {code}）：{out[:500]}\n可以由人自己再运行这一条。"
    return ""


def command(k, action: str, run=_run, system: str | None = None, user_home: Path | None = None,
            environ=None) -> tuple[int, str]:
    """`sia service install|uninstall|status`. Returns (exit status, plain words)."""
    system = system or sys.platform
    if system not in SYSTEMS:
        return EXIT_REFUSED, "常驻服务只支持 macOS（launchd）和 Linux（systemd 用户服务）。"
    u = unit(k.home, system, user_home, environ)
    kind = f"{SYSTEMS[system]}：{u.name}"
    if action != "install" and not u.file.exists():
        return EXIT_OK, ("常驻服务本来就没装。" if action == "uninstall" else
                         "常驻服务：没装。装上用 `sia service install`：派活由系统的服务管理器拉起，崩了自己重启，"
                         "重新登录、重启电脑之后也自己起来。")
    state, detail = state_of(u, *run(query(u)))
    if action == "status":
        return EXIT_OK, _status(k, u, kind, state, detail)
    if action == "uninstall":
        if state == "running":
            k.stop()  # as `sia stop` does: its Runs wait for a person, not carry on at the next start (ADR-0033)
        failed = _apply(run, uninstall_steps(u, state))
        if failed:
            return EXIT_FAILED, "没有卸下常驻服务：" + failed
        u.file.unlink(missing_ok=True)
        k.record.event("service_uninstalled", None, name=u.name)
        return EXIT_OK, (f"已卸下常驻服务（{kind}）：服务管理器不再拉起派活。它起的派活如果正在运行，已经随之停下"
                         "（正在做的 Run 停在半路，用 `sia resume` 接着做）。")
    by_hand = state != "running" and k.run_lock_held()
    marks(k.home)[0][0].unlink(missing_ok=True)  # installing means: keep it running from now on
    u.log.parent.mkdir(parents=True, exist_ok=True)  # launchd does not create the log's folder
    u.file.parent.mkdir(parents=True, exist_ok=True)
    tmp = u.file.with_name(u.file.name + ".tmp")
    tmp.write_text(render(u))
    tmp.replace(u.file)
    failed = _apply(run, install_steps(u, state))
    if failed:
        return EXIT_FAILED, f"常驻服务的定义已经写好（{u.file}），但没有加载：" + failed
    k.record.event("service_installed", None, name=u.name, file=str(u.file), entry=u.argv[1])
    lines = [f"已装上常驻服务（{kind}，定义文件 {u.file}）。派活（sia serve）由服务管理器拉起：崩了 {RESTART_SECONDS} 秒后"
             "重启；重新登录、重启电脑之后自己起来；`sia stop` 叫停之后不再拉起，要它重新常驻就再运行一次 `sia service install`。"
             f"换 Kernel 不用重装：它每次启动都交给当前那份 Kernel。日志在 {u.log}。"]
    if state == "running":
        lines.append(f"派活已经在服务下运行（{detail}），没有重启它；新的定义从它下次启动起生效。")
    elif by_hand:
        lines.append(f"现在已经有一个不是服务起的派活进程在运行：服务每 {RESTART_SECONDS} 秒试一次，等它退出就接手。")
    for who, lift in held(k.home):
        lines.append(f"但{who}还在：服务起来也会马上退出，不派活。{lift}。")
    if u.left_out:
        lines.append(f"注意：{'、'.join(u.left_out)} 的值里带着用户名或密码，没有写进服务定义；需要的话请人自己加。")
    lines.append("服务定义里的 PATH 和代理变量取自运行这条命令的终端。")
    if system == "linux":
        lines.append("服务器重启后没有人登录也要跑：由人运行一次 "
                     f"`loginctl enable-linger {os.environ.get('USER') or '<用户名>'}`（这是系统设置，SIA 不替你改）。")
    return EXIT_OK, "\n".join(lines)


def _status(k, u: Unit, kind: str, state: str, detail: str) -> str:
    lines = [f"常驻服务：装着（{kind}，定义文件 {u.file}）。",
             {"running": f"服务管理器：派活在运行（{detail}）。",
              "loaded": f"服务管理器：加载着，派活没在运行（{detail or '没有更多信息'}）。",
              "absent": "服务管理器：没有加载它。运行 `sia service install` 加载。"}[state]]
    for who, lift in held(k.home):
        lines.append(f"有意停下：{who}在，服务不会把派活拉起来，重启电脑之后也不会。要它重新常驻：{lift}。")
    if state != "running" and k.run_lock_held():
        lines.append("有一个不是服务起的派活进程在运行（手动起的，或看护重启的）。")
    lines.append(f"日志：{u.log}")
    return "\n".join(lines)
