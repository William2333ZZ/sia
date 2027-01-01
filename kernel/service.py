"""The always-on dispatcher (ADR-0031): the operating system's service manager keeps `sia serve` running.

    sia service start       start SIA in the background and say whether it works. The job is written when there is none
    sia service install     the same, and write the job anew: a launchd agent on macOS, a systemd user unit on Linux
    sia service uninstall   stop SIA, unload the job and remove its file
    sia service status      what is installed, whether it runs, and what holds it back

The stop rule. The job restarts the dispatcher only after it failed: a non-zero exit or a signal (launchd
KeepAlive SuccessfulExit=false, systemd Restart=on-failure and RestartForceExitStatus), at most once a minute. A
deliberate stop is a mark on disk, not an exit code: `sia stop` and `sia service uninstall` write
<home>/kernel/service/stopped before they stop anything, and the guard's hard stop leaves
<home>/kernel/guard/stopped. A serve started by the job (SIA_SERVICE=1 in its environment) looks for either mark
before anything else and, if one is there, exits 0, so the manager leaves it down, across reboots too. It exits 0
for nothing else (its_end), so after any other end the manager starts it again.
`sia stop` leaves both when the guard is installed, and `sia service start` lifts both. The guard's emergency stop is
lifted only by a person's `guard resume`. A serve the operator starts by hand ignores both.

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
import shlex
import subprocess
import sys
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from kernel import filelock, gates, kernels, runs
from kernel.records import Follower, follow
from kernel.runs import EXIT_FAILED, EXIT_OK, EXIT_PAUSED, EXIT_REFUSED

ENV = "SIA_SERVICE"  # set to "1" in the job: this serve was started by the service manager
RESTART_SECONDS = 60
START_SECONDS = 30  # how long a person waits for the dispatcher to say how its start went
STOP_SECONDS = 20  # and for a stop that is still under way
# What a serve started by the service manager needs from the installing terminal: its PATH (git, gh) and proxy
# (GitHub). The same list as guard/__main__.py's JOB_ENV. A value that carries a user name and password is left out.
JOB_ENV = ("PATH", "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY",
           "http_proxy", "https_proxy", "all_proxy", "no_proxy")
LAUNCHCTL, SYSTEMCTL = "launchctl", "systemctl"
SYSTEMS = {"darwin": "launchd", "linux": "systemd"}


def marks(home: Path) -> tuple[tuple[Path, str, str], ...]:
    """Each deliberate-stop mark: (file, who left it, how to lift it). While one exists the job does not start serve."""
    guard, again = home / "kernel" / "guard", "run `sia service start`"
    return (
        (home / "kernel" / "service" / "stopped", "the \"stopped on purpose\" mark that `sia stop` left", again),
        (guard / "stopped", "the \"stopped\" mark that `sia stop` left for the guard", again) if kernels.stopped_by_sia(home) else
        (guard / "stopped", "the \"stopped\" mark of the guard's emergency stop",
         f"a person runs `python3 {guard} resume --home {home}` to lift it, then runs `sia service start`"),
    )


def starts(home: Path) -> str:
    """The command that has SIA work: the job's, where there is one, else the one that works in this terminal."""
    return "sia service start" if unit(home).file.exists() else "sia serve"


def held(home: Path) -> list[tuple[str, str]]:
    """The marks present now, as (who left it, how to lift it). Empty: the job may start serve."""
    return [(who, lift) for f, who, lift in marks(home) if f.exists()]


def by_the_job() -> bool:
    """Whether the system's service manager started this process, and not a person in a terminal."""
    return os.environ.get(ENV) == "1"


def held_back(argv: list[str]) -> str:
    """Called first thing by kernel/cli.py, before the hand-over to the current Kernel. For a serve started by the
    job while a deliberate-stop mark exists, returns what to print before exiting 0. Otherwise an empty string."""
    if not by_the_job():
        return ""
    pre = argparse.ArgumentParser(add_help=False)
    pre.add_argument("--home", default=os.environ.get("SIA_HOME"))
    pre.add_argument("cmd", nargs="?")
    known, _ = pre.parse_known_args(argv)
    if known.cmd != "serve" or not known.home:
        return ""
    why = held(Path(os.path.realpath(known.home)))
    return "; ".join(f"The service did not start dispatch: {who} is still there. To keep it running again: {lift}." for who, lift in why)


def its_end(home: Path, code: int) -> int:
    """The exit code of a serve. The job's one ends with 0 only while a mark is there. Without one it was ended by something that
    wants it back, or does not know of it: the guard for a moment, when it goes back to the Kernel before, or the system."""
    return EXIT_PAUSED if code == EXIT_OK and by_the_job() and not held(home) else code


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
    return ("SIA stays stopped, also after a restart of this computer. `sia service start` starts it again." if installed else "")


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
        file = user_home / "Library" / "LaunchAgents" / f"sia.serve.{slug}.plist"
        name = _label(file, f"sia.serve.{slug}", home)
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


def _label(file: Path, name: str, home: Path) -> str:
    """The name that launchd knows this home's job by. A Mac's disk does not tell capital letters from small ones, so a home has a name for
    each way to write its path, and finds this file by all of them. launchd goes by the one that the job was installed with."""
    try:
        job = plistlib.loads(file.read_bytes())
        return job["Label"] if os.path.samefile(job["ProgramArguments"][job["ProgramArguments"].index("--home") + 1], home) else name
    except Exception:  # noqa: BLE001 -- not there, or damaged: then it is written anew (_cannot_run)
        return name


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
        "RestartForceExitStatus=SIGHUP SIGINT SIGTERM SIGPIPE",  # fatal too, until serve catches them; systemd takes them for a clean exit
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


def resident(k) -> bool:
    """Whether the system keeps SIA running now."""
    u = unit(k.home)
    return state_of(u, *_run(query(u)))[0] == "running"


def uninstall_steps(u: Unit, state: str) -> list[list[str]]:
    if u.system == "linux":
        return [[SYSTEMCTL, "--user", "disable", "--now", f"{u.name}.service"]]
    return [] if state == "absent" else [[LAUNCHCTL, "bootout", f"{_domain()}/{u.name}"]]


# ---------------------------------------------------------------- the command (the shell around the above)

class _Starts(Follower):
    """What the dispatchers said of their starts: how many such words there are (`count`), `why` the last one was refused, and when
    one last worked (`began`)."""

    KINDS = ("serve_started", "start_refused")

    def forget(self) -> None:
        self.count, self.why, self.began = 0, "", 0.0

    def take(self, e: dict) -> None:
        if e["event"] == "serve_started":
            self.count, self.why, self.began = self.count + 1, "", datetime.fromisoformat(e["time"]).timestamp()
        elif e.get("request") == "serve":
            self.count, self.why = self.count + 1, str(e.get("reason") or "")


def _works(k) -> bool:
    """Whether the dispatcher that is there now has said that it works. The lock's file is as old as its hold on it, so an older word
    is that of one before it."""
    return k.run_lock_held() and follow(k, _Starts).began >= int((k.kernel_dir / "supervisor.lock").stat().st_mtime)


def _sees_a_stop(k) -> bool:
    """Whether something is there that a stop ends: a Run at work, or a dispatcher, which looks for one only once it works."""
    return _works(k) or any(runs.is_running(a) for a in k.runs.current())


def _left(k) -> int | None:
    """When the last `sia stop` was, by the mark that each one leaves."""
    try:
        return marks(k.home)[0][0].stat().st_mtime_ns
    except OSError:
        return None


WORKS, STARTS, DOWN = "works", "starts", "down"
STOPPED_AGAIN = "it was stopped again."


def _its_word(k, before: int) -> tuple[str, str]:
    """Wait for what the dispatcher says of its start, the first word after `before` of them: (WORKS, ""), (DOWN, why), or
    (STARTS, "") when it is still at it. It says nothing while it checks that the programs can log in, up to two minutes for each."""
    deadline = time.monotonic() + START_SECONDS
    while (starts := follow(k, _Starts)).count <= before and not held(k.home) and time.monotonic() < deadline:
        time.sleep(0.2)
    if held(k.home):
        return DOWN, STOPPED_AGAIN
    if starts.count > before:
        return (DOWN, starts.why.removeprefix("SIA did not start: ")) if starts.why else (WORKS, "")
    return (STARTS, "") if k.run_lock_held() else (DOWN, f"its dispatcher said nothing for {START_SECONDS} seconds.")


def _between(k, state: str) -> bool:
    """Whether what is there now is about to end or has just begun, so that nobody can say yet what a start has to do. The job's
    process holds the lock from its first second to its last. A `sia stop` is under way while its mark and what it ends are there.
    What was started by hand since then stays: no stop switch is there for it, or it began after the mark was left."""
    if state == "running" and not k.run_lock_held():
        return True
    left = _left(k)
    return left is not None and _sees_a_stop(k) and (
        state == "running" or k.stop_switch.exists() and follow(k, _Starts).began <= left // 10**9)


def _cannot_run(u: Unit) -> bool:
    """Whether the job's file is missing or damaged, or names a Python or a SIA that is not there any more."""
    try:
        text = u.file.read_text()
        argv = (plistlib.loads(text.encode())["ProgramArguments"] if u.system == "darwin" else
                [x.replace("$$", "$").replace("%%", "%") for x in shlex.split(re.search(r"^ExecStart=(.*)$", text, re.M)[1])])
        return not all(Path(x).is_file() for x in argv[:2])
    except Exception:  # noqa: BLE001 -- whatever is wrong with it, the service manager cannot start it
        return True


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
    """`sia service start|install|uninstall|status`. Returns (exit status, plain words)."""
    system = system or sys.platform
    if system not in SYSTEMS:
        return EXIT_REFUSED, "The service works only on macOS (launchd) and Linux (systemd user services)."
    u = unit(k.home, system, user_home, environ)
    kind = f"{SYSTEMS[system]}: {u.name}"
    if action in ("uninstall", "status") and not u.file.exists():
        return EXIT_OK, ("The service was not installed." if action == "uninstall" else
                         "Service: not installed. `sia service start` installs it: the system's service manager starts "
                         "dispatch, restarts it if it crashes, and starts it again when you log in.")
    if action in ("start", "install"):
        asked = _left(k)
        try:
            k.record.event("service_start_asked", None)  # by a person: a start without it is the system's own
            with filelock.hold(u.log.with_name("start.lock")):  # two at the same moment would unload each other's job
                return _start(k, u, kind, action == "install", run, asked)
        except OSError as e:
            return EXIT_FAILED, f"SIA did not start, because {e.filename or 'a file'} cannot be read or written ({e.strerror or e})."
    state, detail = state_of(u, *run(query(u)))
    if action == "status":
        return EXIT_OK, _status(k, u, kind, state, detail)
    if action == "uninstall":
        if state == "running":  # as `sia stop` does: its Runs wait for a person, not carry on at the next start (ADR-0033)
            mark_stopped(k)
            k.stop()
        failed = _apply(run, uninstall_steps(u, state))
        if failed:
            return EXIT_FAILED, "The service was not uninstalled: " + failed
        u.file.unlink(missing_ok=True)
        k.record.event("service_uninstalled", None, name=u.name)
        return EXIT_OK, (f"The service is uninstalled ({kind}). The service manager no longer starts dispatch. If the dispatch it "
                         "started was running, it has stopped too (a Run in progress stops part-way; `sia resume` carries it on).")


def _start(k, u: Unit, kind: str, anew: bool, run, asked: int | None) -> tuple[int, str]:
    """`sia service start`; anew: `sia service install`, which writes the job also when there is a good one. asked: when the last stop
    was (_left) at the moment the person asked for this. A newer one is their later word."""
    k.runs.recover()  # a Run whose process is gone is at work no more
    deadline = time.monotonic() + STOP_SECONDS
    while _between(k, (now := state_of(u, *run(query(u))))[0]) and time.monotonic() < deadline:
        time.sleep(0.2)  # started now, SIA would end with that stop
    if _left(k) not in (None, asked):
        return EXIT_FAILED, f"SIA did not start: {STOPPED_AGAIN}"
    if k.stop_switch.exists() and _sees_a_stop(k):
        return EXIT_FAILED, "SIA did not start: it is still stopping. What it does at this moment has to end first, so try again in a moment."
    state, detail = now
    by_hand, works, before = state != "running" and k.run_lock_held(), _works(k), follow(k, _Starts).count
    if kernels.stopped_by_sia(k.home):  # by the guard's own command, the only one that lifts its mark
        guard = k.kernel_dir / "guard"
        if failed := _apply(run, [[sys.executable, str(guard), "resume", "--home", str(k.home)]]):
            return EXIT_FAILED, "SIA did not start, because the guard's \"stopped\" mark is still there: " + failed
    marks(k.home)[0][0].unlink(missing_ok=True)  # a person wants it to run from now on
    k.stop_switch.unlink(missing_ok=True)  # and a dispatcher that is still at its start goes on
    if writes := anew or _cannot_run(u):
        u.log.parent.mkdir(parents=True, exist_ok=True)  # launchd does not create the log's folder
        u.file.parent.mkdir(parents=True, exist_ok=True)
        tmp = u.file.with_name(u.file.name + ".tmp")
        tmp.write_text(render(u))
        tmp.replace(u.file)
        k.record.event("service_installed", None, name=u.name, file=str(u.file))
    stopped = held(k.home)
    if failed := _apply(run, install_steps(u, state)):
        return EXIT_FAILED, "SIA did not start: " + failed
    if stopped:
        what = "SIA works, started by hand, and the service does not take over" if works else "SIA did not start"
        return EXIT_FAILED, "\n".join(f"{what}: {who} is still there. To start it, {lift}." for who, lift in stopped)
    went, why = (WORKS, "") if works or by_hand else _its_word(k, before)
    if went == DOWN:
        return EXIT_FAILED, f"SIA did not start: {why}" + (
            "" if held(k.home) else f"\nThe service tries again every {RESTART_SECONDS} seconds. Its log is {u.log}.")
    lines = ["SIA is starting. It still checks that its programs can log in, which can take some minutes. If it does not work then, run "
             "this again to read why." if went == STARTS else
             ("SIA works already, started by hand." if works else "Another command of SIA is at work in this home.")
             + f" The service tries every {RESTART_SECONDS} seconds and takes over when it ends." if by_hand else
             f"SIA works in the background already ({detail})." if works else "SIA works in the background now.",
             *(f"{gates.text(g)} SIA looks now too: if it is repaired already, that is all." for g in gates.logins(k).values()),
             "The system starts it again after a crash, and when you log in after a restart of this computer. After `sia stop` it stays "
             "stopped until `sia service start`."]
    if writes:
        lines.append(f"The service is written ({kind}, {u.file}) with the PATH and the proxy of the terminal that ran this "
                     "command." + (" It applies from the next start." if state == "running" else ""))
        if u.left_out:
            lines.append(f"Note: the values of {', '.join(u.left_out)} hold a user name or password, so they were not written "
                         "into the service definition. A person can add them if needed.")
        if u.system == "linux":
            lines.append("To run with no one logged in after the server restarts, a person runs once "
                         f"`loginctl enable-linger {os.environ.get('USER') or '<user name>'}` (a system setting; SIA does not change it for you).")
    return EXIT_OK, "\n".join(lines)


def _status(k, u: Unit, kind: str, state: str, detail: str) -> str:
    lines = [f"Service: installed ({kind}, definition file {u.file}).",
             {"running": f"Service manager: dispatch is running ({detail}).",
              "loaded": f"Service manager: loaded, dispatch is not running ({detail or 'no more information'}).",
              "absent": "Service manager: not loaded. Run `sia service start` to load it."}[state]]
    for who, lift in held(k.home):
        lines.append(f"Stopped on purpose: {who} is there, so the service will not bring dispatch back, not even after a "
                     f"restart. To keep it running again: {lift}.")
    if state != "running" and k.run_lock_held():
        lines.append("A dispatcher the service did not start is running (started by hand, or restarted by the guard).")
    lines.append(f"Log: {u.log}")
    return "\n".join(lines)
