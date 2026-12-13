"""Run one process in the sandbox (protected Kernel), watching the stop switch, the Run's time limit and a timeout.

`run(k, a, inst, launch, ...)` starts one launch (launcher.Launch: an agent program's, or PLAIN for any other
process) through launcher's sandbox arguments, with the secret it names handed over, copies its output into the
Run's process record as it comes, ends its whole process group when it is stopped, out of time or past its timeout,
clears what the instance left behind (k.clear) and returns (ending, stdout, exit code). An agent call that goes
through the Kernel's model gateway (calls.call hands it in as relay) has it served here for the length of the call,
and so has a launch with a way out of the Linux sandbox its egress relay (launcher.serving_egress, ADR-0039).
"""

from __future__ import annotations

import os
import select
import signal
import subprocess
import threading
import time
from pathlib import Path

from kernel import agents, launcher

POLL_SECONDS = 0.1
KILL_GRACE_SECONDS = 2
PUMP_POLL_SECONDS = 0.2
PUMP_JOIN_SECONDS = 1.5  # 进程组杀掉以后，等输出抄完最多几秒（两路合计；要远小于叫停的时限）


def _pump(src, dst, quit: threading.Event) -> None:
    """把进程的一路输出抄进记录文件，边来边写。quit 置位后不再等：有后代逃出进程组、还攥着管道时，
    读永远到不了头，不能让抄写线程（和内核的收尾）陪它等。"""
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
    except (OSError, ValueError):  # 记录文件已关、或管道已关：不影响这次运行的结局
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
        timeout: float, time_left, label: str = "", relay: agents.Gateway | None = None) -> tuple[str, str, int]:
    """在沙箱里运行一个进程（_sandboxed）。With a model gateway (relay, ADR-0030) it serves the call, and a call the
    gateway cuts (its token cap, or the upstream refusing for quota: agents.Gateway._heard) ends as quota, unless the
    Run's time ran out."""
    if relay is None:
        return _sandboxed(k, a, inst, launch, stdin, timeout, time_left, label)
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
        kind, stdout, code = _sandboxed(k, a, inst, launch, stdin, timeout, left, label)
    finally:
        gw.stop()
    if gw.refused:  # the upstream's 429s (#715): their status, how many, and when to try again; nothing they said
        k.record.event("gateway_refused", a["id"], http_status=429, count=gw.refused, until=gw.refused_until)
    return "quota" if gateway_ended else kind, stdout, code


def _sandboxed(k, a: dict, inst: launcher.Instance, launch: launcher.Launch, stdin: str | None,
               timeout: float, time_left, label: str) -> tuple[str, str, int]:
    """在沙箱里运行一个进程，边等边看叫停、时长上限和超时。
    过程记录的文件名用 label（默认是实例的角色），例如内核自己跑的检查记成 NNN-checks.out。

    返回 (结局, 标准输出, 退出码)；结局是 finished / stopped / time_limit / timeout。"""
    log_dir = Path(a.get("log_dir") or k.runs_dir / a["id"])  # 早于过程记录的尝试没有 log_dir
    log_dir.mkdir(parents=True, exist_ok=True)
    seq = len(list(log_dir.glob("*.out"))) + 1
    out_file = log_dir / f"{seq:03d}-{label or inst.role}.out"
    env = launcher.build_env(inst, launch)
    with launcher.serving_egress(inst, launch) as relay:  # before the token's pipe: a relay that fails leaves none open
        handed, fds = launcher.handed_over(inst, launch, k.kernel_dir)  # a token goes in a pipe, never in the env
        env.update(handed)
        kind, code = _watched(k, a, inst, launch, stdin, timeout, time_left, env, fds, out_file)
    if relay is not None and relay.refused:  # how many connections it refused; nothing they asked for or said
        k.record.event("egress_refused", a["id"], count=relay.refused)
    return kind, out_file.read_text(), code


def _watched(k, a: dict, inst: launcher.Instance, launch: launcher.Launch, stdin: str | None, timeout: float,
             time_left, env: dict, fds: tuple[int, ...], out_file: Path) -> tuple[str, int]:
    """Start the process, copy its output into the record as it comes, and end it at the stop switch, the time limit
    or the timeout: (its ending, its exit code)."""
    with open(out_file, "wb") as out, open(out_file.with_suffix(".err"), "wb") as err:
        try:
            proc = subprocess.Popen(
                launcher.sandboxed_argv(inst, list(launch.argv), (k.kernel_dir,), launch=launch), env=env, pass_fds=fds,
                cwd=str(inst.write_zone), stdin=subprocess.PIPE if stdin is not None else subprocess.DEVNULL,
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True)
        finally:
            for fd in fds:
                os.close(fd)
        # 输出经管道由内核抄进记录文件，不把记录文件本身交给沙箱里的进程：记录在内核目录里，
        # 沙箱不许碰那里，连 fstat 都不行——node 启动时会对标准输出做 fstat，失败就直接崩
        # （第 277 次 Run，项目检查 `npm test` 退出码 -6）。
        quit = threading.Event()
        pumps = [threading.Thread(target=_pump, args=(src, dst, quit), daemon=True)
                 for src, dst in ((proc.stdout, out), (proc.stderr, err))]
        for t in pumps:
            t.start()
        a["agent_pgid"] = proc.pid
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
        # 智能体自己结束了，它拉起的子进程也不许留下：不然审查之后它还能接着改实现区。
        kill_group(proc.pid, signal.SIGKILL)
        k.clear(a, inst.attempt_dir)
        # 进程组都没了，管道随即读到头；等抄完再关记录文件。两路合用一个期限：有后代另起会话
        # 逃出进程组、还攥着管道时，不能让每次收尾都多等，更不能拖过叫停的时限。到点就关掉
        # 内核这一头，抄写线程随即结束，逃掉的后代再写会收到 EPIPE。
        deadline = time.monotonic() + PUMP_JOIN_SECONDS
        for t in pumps:
            t.join(max(0.0, deadline - time.monotonic()))
        quit.set()
        for t in pumps:
            t.join()  # 置位后最多再等一个轮询间隔
        for pipe in (proc.stdout, proc.stderr):
            pipe.close()
    a["agent_pgid"] = None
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
