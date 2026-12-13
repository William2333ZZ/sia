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
        (home / "kernel" / "service" / "stopped", "the \"stopped on purpose\" mark that `sia stop` left",
         "run `sia service install`"),
        (home / "kernel" / "guard" / "stopped", "the guard's \"stopped\" mark (left by `guard stop`, or by `sia stop` while the guard is installed)",
         f"a person runs `python3 {home / 'kernel' / 'guard'} resume --home {home}` to lift it, then runs `sia service install`"),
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
    return "; ".join(f"The service did not start dispatch: {who} is still there. To keep it running again: {lift}." for who, lift in why)


def mark_stopped(k) -> str:
    """`sia stop` calls this before it stops anything: the job must not bring serve back, even while it waits to
    restart a dispatcher that just died. Written whether or not the job is installed. Returns what to tell."""
    f, installed = marks(k.home)[0][0], unit(k.home).file.exists()
    try:
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(json.dumps({"at": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "by": "sia stop"}))
    except OSError as e:
        return (f"Note: the \"stopped on purpose\" mark was not written ({e.__class__.__name__}). The service may bring dispatch back within a minute."
                if installed else "")
    return ("The service is installed. It now has the \"stopped on purpose\" mark, so it will not bring dispatch back, "
            "not even after a restart. To keep it running again: run `sia service install`." if installed else "")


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
        return "running", f"process {pid}" if pid else ""
    return "loaded", f"last exit: {last}" if last else ""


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
            return f"`{' '.join(argv)}` did not succeed (exit code {code}): {out[:500]}\nA person can run this command again by hand."
    return ""


def command(k, action: str, run=_run, system: str | None = None, user_home: Path | None = None,
            environ=None) -> tuple[int, str]:
    """`sia service install|uninstall|status`. Returns (exit status, plain words)."""
    system = system or sys.platform
    if system not in SYSTEMS:
        return EXIT_REFUSED, "The service works only on macOS (launchd) and Linux (systemd user services)."
    u = unit(k.home, system, user_home, environ)
    kind = f"{SYSTEMS[system]}: {u.name}"
    if action != "install" and not u.file.exists():
        return EXIT_OK, ("The service was not installed." if action == "uninstall" else
                         "Service: not installed. Install it with `sia service install`: the system's service manager starts "
                         "dispatch, restarts it if it crashes, and starts it again after a new login or a restart.")
    state, detail = state_of(u, *run(query(u)))
    if action == "status":
        return EXIT_OK, _status(k, u, kind, state, detail)
    if action == "uninstall":
        if state == "running":
            k.stop()  # as `sia stop` does: its Runs wait for a person, not carry on at the next start (ADR-0033)
        failed = _apply(run, uninstall_steps(u, state))
        if failed:
            return EXIT_FAILED, "The service was not uninstalled: " + failed
        u.file.unlink(missing_ok=True)
        k.record.event("service_uninstalled", None, name=u.name)
        return EXIT_OK, (f"The service is uninstalled ({kind}). The service manager no longer starts dispatch. If the dispatch it "
                         "started was running, it has stopped too (a Run in progress stops part-way; `sia resume` carries it on).")
    by_hand = state != "running" and k.run_lock_held()
    marks(k.home)[0][0].unlink(missing_ok=True)  # installing means: keep it running from now on
    u.log.parent.mkdir(parents=True, exist_ok=True)  # launchd does not create the log's folder
    u.file.parent.mkdir(parents=True, exist_ok=True)
    tmp = u.file.with_name(u.file.name + ".tmp")
    tmp.write_text(render(u))
    tmp.replace(u.file)
    failed = _apply(run, install_steps(u, state))
    if failed:
        return EXIT_FAILED, f"The service definition is written ({u.file}) but was not loaded: " + failed
    k.record.event("service_installed", None, name=u.name, file=str(u.file), entry=u.argv[1])
    lines = [f"The service is installed ({kind}, definition file {u.file}). The service manager starts dispatch (sia serve). "
             f"It restarts it {RESTART_SECONDS} seconds after a crash, and starts it again after a new login or a restart. "
             "After `sia stop` it no longer starts it; to keep it running again, run `sia service install` once more. "
             f"A Kernel switch needs no reinstall: each start hands over to the current Kernel. The log is at {u.log}."]
    if state == "running":
        lines.append(f"Dispatch already runs under the service ({detail}). It was not restarted; the new definition applies from its next start.")
    elif by_hand:
        lines.append(f"A dispatcher the service did not start is running now. The service tries every {RESTART_SECONDS} seconds and takes over when it exits.")
    for who, lift in held(k.home):
        lines.append(f"But {who} is still there: the service would start and exit at once, without dispatching. {lift}.")
    if u.left_out:
        lines.append(f"Note: the values of {', '.join(u.left_out)} hold a user name or password, so they were not written "
                     "into the service definition. A person can add them if needed.")
    lines.append("PATH and the proxy variables in the service definition come from the terminal that ran this command.")
    if system == "linux":
        lines.append("To run with no one logged in after the server restarts, a person runs once "
                     f"`loginctl enable-linger {os.environ.get('USER') or '<user name>'}` (a system setting; SIA does not change it for you).")
    return EXIT_OK, "\n".join(lines)


def _status(k, u: Unit, kind: str, state: str, detail: str) -> str:
    lines = [f"Service: installed ({kind}, definition file {u.file}).",
             {"running": f"Service manager: dispatch is running ({detail}).",
              "loaded": f"Service manager: loaded, dispatch is not running ({detail or 'no more information'}).",
              "absent": "Service manager: not loaded. Run `sia service install` to load it."}[state]]
    for who, lift in held(k.home):
        lines.append(f"Stopped on purpose: {who} is there, so the service will not bring dispatch back, not even after a "
                     f"restart. To keep it running again: {lift}.")
    if state != "running" and k.run_lock_held():
        lines.append("A dispatcher the service did not start is running (started by hand, or restarted by the guard).")
    lines.append(f"Log: {u.log}")
    return "\n".join(lines)
