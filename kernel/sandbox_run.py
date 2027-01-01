"""Run one process in the sandbox (protected Kernel), watching the stop switch, the Run's time limit and a timeout.

`run(k, a, inst, launch, ...)` starts one launch (launcher.Launch: an agent program's, or PLAIN for any other
process) through launcher's sandbox arguments, with the secret it names handed over, copies its output into the
Run's process record as it comes, ends its whole process group when it is stopped, out of time or past its timeout,
clears what the instance left behind (k.clear) and returns (ending, stdout, exit code). A caller that passes keep gets the
tail of its standard error in keep["stderr"], and the hosts it asked for in vain in keep["missed"]. An agent call that
goes through the Kernel's model gateway (calls.call hands it in as relay) has it served here for the length of the call,
and so has a launch with a way out of the Linux sandbox its egress relay (launcher.serving_egress, ADR-0039).
"""

from __future__ import annotations

import os
import select
import shutil
import signal
import subprocess
import threading
import time
from pathlib import Path
from types import SimpleNamespace

from kernel import agents, launcher, processes, survivors

POLL_SECONDS = 0.1
KILL_GRACE_SECONDS = 2
PUMP_POLL_SECONDS = 0.2
# After the process group is killed, at most this many seconds to finish copying output (both streams together;
# must be far below the stop deadline).
PUMP_JOIN_SECONDS = 1.5
STDERR_TAIL = 8192  # bytes of a process's standard error handed back in keep["stderr"]; the record keeps all of it


def _pump(src, dst, quit: threading.Event) -> None:
    """Copy one output stream of the process into the record file as it comes. Once quit is set it stops waiting: when a
    descendant escaped the process group and still holds the pipe, the read never ends, and the copying thread (and the
    Kernel's wrap-up) must not wait with it."""
    fd = src.fileno()
    try:
        while True:
            ready, _, _ = select.select([fd], [], [], PUMP_POLL_SECONDS)
            if not ready:
                if quit.is_set():
                    return
                continue
            chunk = os.read(fd, 65536)
            if not chunk:
                return
            dst.write(chunk)
            dst.flush()
    except (OSError, ValueError):  # the record file or the pipe is closed: no effect on how this run ends
        pass


def _feed(dst, data: bytes, quit: threading.Event) -> None:
    """Write data to the program's standard input as it reads, then close it. Linux puts a prompt there (ADR-0039),
    which can be larger than a pipe holds: a program that never reads must not hold the Kernel past the stop switch
    or the timeout, so the writes never block, and once quit is set nothing more is waited for."""
    fd = dst.fileno()
    view = memoryview(data)
    try:
        os.set_blocking(fd, False)
        while view:
            _, ready, _ = select.select([], [fd], [], PUMP_POLL_SECONDS)
            if not ready:
                if quit.is_set():
                    return
                continue
            try:
                view = view[os.write(fd, view[:65536]):]
            except BlockingIOError:
                continue
    except OSError:  # it ended, or closed its input, before reading all of it
        pass
    finally:
        try:
            dst.close()
        except OSError:
            pass


def kill_group(pgid: int | None, sig: int) -> None:
    if not pgid:
        return
    try:
        os.killpg(pgid, sig)
    except (ProcessLookupError, PermissionError):
        pass


def run(k, a: dict, inst: launcher.Instance, launch: launcher.Launch, stdin: str | None,
        timeout: float, time_left, label: str = "", relay: agents.Gateway | None = None,
        keep: dict | None = None) -> tuple[str, str, int]:
    """Run a process in the sandbox (_sandboxed). With a model gateway (relay, ADR-0030) it serves the call, and a call the
    gateway cuts (its token cap, or the upstream refusing for quota: agents.Gateway._heard) ends as quota, unless the
    Run's time ran out. keep: when given, keep["stderr"] gets the last STDERR_TAIL bytes of its standard error, and
    keep["missed"] the hosts it asked its way out for and did not reach, with the reasons (egress.Relay.missed)."""
    if relay is None:
        return _sandboxed(k, a, inst, launch, stdin, timeout, time_left, label, keep=keep)
    gw = relay
    gw.start(inst.state_dir / agents.GATEWAY_SOCKET)
    gateway_ended = []

    def left() -> float:
        """The Run's own time limit comes first; with time left, a call the gateway ends (gw.cut) ends as quota."""
        real = time_left()
        if real > 0 and gw.cut():
            gateway_ended.append(True)
            return 0.0
        return real
    try:
        kind, stdout, code = _sandboxed(k, a, inst, launch, stdin, timeout, left, label, keep=keep)
    finally:
        gw.stop()
    if gw.refused:  # the upstream's 429s (#715): their status, how many, and when to try again; nothing they said
        k.record.event("gateway_refused", a["id"], http_status=429, count=gw.refused, until=gw.refused_until)
    if gw.left_out:
        k.record.event("empty_message_left_out", a["id"], role=inst.role, program=inst.program)
    return "quota" if gateway_ended else kind, stdout, code


def _sandboxed(k, a: dict, inst: launcher.Instance, launch: launcher.Launch, stdin: str | None,
               timeout: float, time_left, label: str, keep: dict | None = None) -> tuple[str, str, int]:
    """Run a process in the sandbox, watching for a stop, the time limit and the timeout while it waits.
    The record file is named by label (the instance's role by default); the Kernel's own checks, for example, are
    recorded as NNN-checks.out.

    Returns (outcome, stdout, exit code); the outcome is finished / stopped / time_limit / timeout."""
    log_dir = Path(a.get("log_dir") or k.runs_dir / a["id"])  # Runs older than the process records have no log_dir
    log_dir.mkdir(parents=True, exist_ok=True)
    seq = len(list(log_dir.glob("*.out"))) + 1
    out_file = log_dir / f"{seq:03d}-{label or inst.role}.out"
    env = launcher.build_env(inst, launch)
    with launcher.serving_egress(inst, launch) as relay:  # before the token's pipe: a relay that fails leaves none open
        handed, fds = launcher.handed_over(inst, launch, k.kernel_dir)  # a token goes in a pipe, never in the env
        env.update(handed)
        with open(out_file, "wb") as out, open(out_file.with_suffix(".err"), "wb") as err:
            kind, code = _watched(k, a, inst, launch, stdin, timeout, time_left, env, fds, out, err)
    if relay is not None and relay.refused:  # how many connections it refused; nothing they asked for or said
        k.record.event("egress_refused", a["id"], count=relay.refused)
    if keep is not None:
        keep["missed"] = dict(relay.missed) if relay is not None else {}
        with open(out_file.with_suffix(".err"), "rb") as err:
            err.seek(max(0, err.seek(0, os.SEEK_END) - STDERR_TAIL))
            keep["stderr"] = err.read().decode("utf-8", "replace")
    return kind, out_file.read_text("utf-8", "replace"), code


def _watched(k, a: dict, inst: launcher.Instance, launch: launcher.Launch, stdin: str | None, timeout: float,
             time_left, env: dict, fds: tuple[int, ...], out, err) -> tuple[str, int]:
    """Start the process, copy its output into the record (the open files out and err) as it comes, and end it at the
    stop switch, the time limit or the timeout: (its ending, its exit code)."""
    try:
        proc = subprocess.Popen(
            launcher.sandboxed_argv(inst, list(launch.argv), (k.kernel_dir,), launch=launch), env=env, pass_fds=fds,
            cwd=str(inst.write_zone), stdin=subprocess.PIPE if stdin is not None else subprocess.DEVNULL,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True)
    finally:
        for fd in fds:
            os.close(fd)
    # The Kernel copies output through a pipe into the record file and never hands the file itself to the sandboxed
    # process: the record lives in the Kernel folder, which the sandbox may not touch, not even with fstat. node calls
    # fstat on stdout at start and crashes when it fails (Run 277, project check `npm test`, exit code -6).
    quit = threading.Event()
    pumps = [threading.Thread(target=_pump, args=(src, dst, quit), daemon=True)
             for src, dst in ((proc.stdout, out), (proc.stderr, err))]
    for t in pumps:
        t.start()
    processes.name(a, "agent_pgid", proc.pid)
    k.runs.save(a)
    if stdin is not None and launcher.SYSTEM == "linux":
        pumps.append(threading.Thread(target=_feed, args=(proc.stdin, stdin.encode(), quit), daemon=True))
        pumps[-1].start()
    elif stdin is not None:
        try:
            proc.stdin.write(stdin.encode())
            proc.stdin.close()
        except BrokenPipeError:
            pass
    deadline = time.monotonic() + timeout
    kind = "finished"
    while proc.poll() is None:
        if k.stop_requested():
            kind = "stopped"
        elif time_left() <= 0:
            kind = "time_limit"
        elif time.monotonic() >= deadline:
            kind = "timeout"
        if kind != "finished":
            _end(proc)
            break
        time.sleep(POLL_SECONDS)
    if kind == "finished" and proc.returncode and k.stop_requested():
        kind = "stopped"  # what stops SIA can end its programs at the same moment: the guard, or a computer that shuts down
    # The agent ended by itself; the child processes it started may not stay either, or it could keep changing
    # the work copy after review.
    kill_group(proc.pid, signal.SIGKILL)
    k.clear(a, inst.attempt_dir)
    # With the process group gone, the pipes reach their end at once; close the record file after copying ends.
    # Both streams share one deadline: when a descendant started a new session, escaped the process group and still
    # holds a pipe, no wrap-up may wait longer, let alone past the stop deadline. At the deadline the Kernel closes
    # its end; the copying thread ends, and an escaped descendant that writes again gets EPIPE.
    deadline = time.monotonic() + PUMP_JOIN_SECONDS
    for t in pumps:
        t.join(max(0.0, deadline - time.monotonic()))
    quit.set()
    for t in pumps:
        t.join()  # once quit is set, at most one more polling interval
    for pipe in (proc.stdout, proc.stderr):
        pipe.close()
    processes.name(a, "agent_pgid", None)
    k.runs.save(a)
    return kind, proc.returncode


def _end(proc: subprocess.Popen) -> None:
    kill_group(proc.pid, signal.SIGTERM)
    try:
        proc.wait(KILL_GRACE_SECONDS)
    except subprocess.TimeoutExpired:
        pass
    kill_group(proc.pid, signal.SIGKILL)
    proc.wait()


class _Tail:
    """What is left of an output nobody keeps: its last STDERR_TAIL bytes, however much came."""

    def __init__(self) -> None:
        self.kept = b""

    def write(self, chunk: bytes) -> None:
        self.kept = (self.kept + chunk)[-STDERR_TAIL:]

    def flush(self) -> None:
        pass


def has(k, program: str) -> bool:
    """Whether the sandbox finds this program: on an instance's PATH, or at the place that it names."""
    inst = launcher.Instance("implementer", k.home / "run", k.home / "run", read=k.sandbox_read)
    return program in launcher.PYTHON_NAMES or shutil.which(program, path=launcher.build_env(inst)["PATH"]) is not None


def try_once(k, command: tuple[str, ...], put, timeout: float, hosts: tuple[str, ...] = (),
             keep: dict | None = None) -> tuple[int | None, str]:
    """A project's check command, run as a Run's checks run it (candidate_checks.run) and ended by the same code, but for
    no Run: no record, no stop switch, and nothing left behind. No keychain either: a project's Run starts only where agents
    cannot read it. put(folder) lays the files out there. hosts: where it may install packages from (projects.packages); keep, when
    given, gets keep["missed"] as in run. Return (exit code, the end of what it printed); no code when it was not done in
    timeout seconds. One at a time: the caller holds the lock (doctor.try_tests)."""
    site = k.home / "run" / "try-once"
    shutil.rmtree(site, ignore_errors=True)
    inst = launcher.Instance("implementer", site / "ws", site / "state", keychain=False, read=k.sandbox_read)
    launch = agents.with_packages(inst, launcher.Launch(("/bin/sh", "-c", 'exec "$0" "$@" 2>&1', *command)), hosts)
    no_run = SimpleNamespace(kernel_dir=k.kernel_dir, stop_requested=lambda: False,
                             runs=SimpleNamespace(save=lambda a: None), clear=lambda a, ws: survivors.clear(ws))
    a, out = {}, _Tail()
    try:
        put(inst.write_zone)
        (inst.attempt_dir / "review").mkdir()
        launcher.prepare_state(inst)
        with launcher.serving_egress(inst, launch) as relay:
            kind, code = _watched(no_run, a, inst, launch, None, timeout, lambda: timeout, launcher.build_env(inst, launch),
                                  (), out, _Tail())
        if keep is not None:
            keep["missed"] = dict(relay.missed) if relay is not None else {}
        return code if kind == "finished" else None, out.kept.decode("utf-8", "replace")
    finally:
        kill_group(a.get("agent_pgid"), signal.SIGKILL)  # Ctrl-C came while it ran
        survivors.clear(inst.attempt_dir)
        shutil.rmtree(site, ignore_errors=True)
