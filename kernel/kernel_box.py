"""The outer sandbox an approved Kernel candidate's code runs in (protected Kernel, ADR-0023).

`box_env` and `box_command` build the box's environment and its sandbox profile (`bin/test --added` uses them
too). `run` runs one check command and ends every process it left behind, found by the mark in their environment
and told apart by their start time. Frozen trees are made read-only, copied writable and removed here.
"""

from __future__ import annotations

import os
import shutil
import signal
import stat
import time
from pathlib import Path

from kernel import kernel_line, launcher


def read_only(tree: Path) -> None:
    """Make a tree read-only (directories too): nobody should touch a frozen candidate again, not even the candidate's code running after approval."""
    for here, dirs, names in os.walk(tree, followlinks=False):
        for name in names:
            p = os.path.join(here, name)
            if not os.path.islink(p):
                os.chmod(p, stat.S_IMODE(os.lstat(p).st_mode) & ~0o222)
    for here, dirs, _ in os.walk(tree, topdown=False, followlinks=False):
        os.chmod(here, stat.S_IMODE(os.lstat(here).st_mode) & ~0o222)


def _writable(tree: Path) -> None:
    for here, dirs, names in os.walk(tree, followlinks=False):
        os.chmod(here, stat.S_IMODE(os.lstat(here).st_mode) | 0o700)
        for name in names:
            p = os.path.join(here, name)
            if not os.path.islink(p):
                os.chmod(p, stat.S_IMODE(os.lstat(p).st_mode) | 0o200)


def remove(tree: Path) -> None:
    if os.path.isdir(tree) and not os.path.islink(tree):
        _writable(tree)
    shutil.rmtree(tree, ignore_errors=True)


def copy(src: Path, dest: Path) -> None:
    """Copy a tree; the copy is writable (also when the source is a read-only frozen candidate)."""
    shutil.copytree(src, dest, symlinks=True, dirs_exist_ok=True, ignore=shutil.ignore_patterns(*kernel_line.ownership.NOISE))
    _writable(dest)


SANDBOX_EXEC = "/usr/bin/sandbox-exec"
PS = "/bin/ps"


def check_env(scratch: Path) -> dict[str, str]:
    """The environment for the checks after approval: written from nothing, it carries nothing from the dispatcher's
    environment (no credentials, tokens or proxies get in).
    The home and temp folders are used once and deleted with the whole folder after the checks."""
    import sys
    home, tmp = scratch / "home", scratch / "tmp"
    home.mkdir(parents=True, exist_ok=True)
    tmp.mkdir(parents=True, exist_ok=True)
    return {"PATH": f"{Path(sys.executable).parent}:/usr/bin:/bin:/usr/sbin:/sbin", "HOME": str(home),
            "TMPDIR": str(tmp), "LANG": "en_US.UTF-8", "LC_ALL": "en_US.UTF-8"}


# set in the environment of processes in the outer sandbox: bin/test --added runs directly only when it sees it, else
# it first puts itself in the sandbox
BOX_MARK = "SIA_KBOX"


def box_env(box: Path) -> dict[str, str]:
    # LOGNAME: the user database cannot be read in the sandbox, and getpass.getuser() fails without it, so many existing checks could not run in the sandbox
    return {**check_env(box), BOX_MARK: "1", "LOGNAME": "sia-box"}


def box_command(home: Path | None, box: Path, argv: list[str]) -> list[str]:
    """Run argv's full command in the outer sandbox. home is the SIA home (not readable); None when there is none (a
    person running bin/test --added by hand)."""
    class _K:
        pass
    k = _K()
    k.home = home if home is not None else box
    launcher.crash_in_silence()
    return [SANDBOX_EXEC, "-p", box_profile(k, box), *argv]


def box_profile(k, box: Path) -> str:
    """The outer sandbox (new tests run in it). The box is its own throwaway folder with only a copy of the candidate in it:
    - write: only the box. The old Kernel and the copies "the existing checks" use are in other folders; the box can neither write nor read them;
    - read: not the user's home, not the SIA home (Kernel store, credentials, other Runs' workspaces), not temp folders elsewhere;
    - no network; no system services (launchd, keychain, clipboard... none is let through); no Apple events, no asking the system to open things;
      signals only to processes in the same box. These rules are the same set as the instances' sandbox (kernel/launcher.py), only tighter.
    The rule is "allow by default, deny one by one", not "deny by default": the system places Python itself reads are
    too scattered, and deny-by-default does not start on this system.
    An inner sandbox cannot start in the box (macOS does not allow nesting), so checks that start instances cannot run here.

    Not denied: fork, new sessions, running programs. A check command in the box can start processes that keep
    changing their process ids, and the cleanup cannot keep up (run);
    such processes are still bound by the rules above, but they stay alive and use CPU and memory."""
    import pwd
    import sys
    q, real = launcher.q, lambda x: os.path.realpath(str(x))
    box_ = real(box)
    deny = sorted({*launcher.READ_DENY_ROOTS, real(pwd.getpwuid(os.getuid()).pw_dir), real(k.home)})
    python = sorted({real(x) for x in (sys.prefix, sys.base_prefix, sys.exec_prefix, Path(sys.executable).parent)})
    # the interpreter needs allowing only when it lives under a denied root
    python = [x for x in python if any(x.startswith(d.rstrip("/") + "/") for d in deny)]
    meta = sorted({a for x in (box_, *python) for a in launcher.ancestors(Path(x))})
    return "\n".join([
        "(version 1)",
        "(allow default)",
        "(deny file-read* " + " ".join(f"(subpath {q(d)})" for d in deny) + ")",
        "(allow file-read-metadata " + " ".join(f"(literal {q(m)})" for m in meta) + ")",
        "(allow file-read* " + " ".join(f"(subpath {q(x)})" for x in (box_, *python)) + ")",
        "(deny file-write*)",
        f"(allow file-write* (subpath {q(box_)}))",
        '(allow file-write* (literal "/dev/null") (literal "/dev/zero") (literal "/dev/dtracehelper")'
        ' (regex #"^/dev/fd/"))',
        launcher.NO_TERMINALS,
        launcher.NO_MOUNTS,
        "(deny appleevent-send)",
        "(deny lsopen)",
        "(deny mach-lookup)",
        "(deny signal)",
        "(allow signal (target same-sandbox))",
        "(deny network*)",
        "(deny system-socket)",
    ]) + "\n"


def _snapshot() -> list[tuple[int, int, str, int, str]]:
    """The processes right now: (pid, parent pid, start time, process group id, command line). Empty if they cannot be seen."""
    import subprocess
    try:
        out = subprocess.run([PS, "-axo", "pid=,ppid=,pgid=,lstart=,command="], capture_output=True, text=True,
                             timeout=20, env={"LC_ALL": "C", "PATH": "/usr/bin:/bin"}).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    rows = []
    for line in out.splitlines():
        cols = line.split(None, 8)  # the start time is always five parts: Thu Dec 10 10:00:00 2026
        if len(cols) >= 8 and cols[0].isdigit() and cols[1].isdigit() and cols[2].isdigit():
            rows.append((int(cols[0]), int(cols[1]), " ".join(cols[3:8]), int(cols[2]), cols[8] if len(cols) > 8 else ""))
    return rows


def _started(lstart: str) -> float:
    try:
        return time.mktime(time.strptime(lstart, "%a %b %d %H:%M:%S %Y"))
    except ValueError:
        return 0.0


def _adopt(known: dict[int, str], groups: set[int], rows: list, since: float) -> None:
    """Pick out "our" processes from a process snapshot and record them in known (pid -> start time). Only two kinds count:
    - the parent is ours, and the parent is still there with the recorded start time (if the pid went to another process it does not match and does not count);
    - it is in a process group one of our processes leads, and it started after this check command began
      (that finds those whose parent is gone and the system adopted).
    What the command line says does not count: a user's own process (say, a tail of a log) may happen to carry the same path."""
    now = {pid: when for pid, _, when, _, _ in rows}
    alive = {pgid for _, _, _, pgid, _ in rows}
    for gone in [g for g in groups if g not in alive or (g in now and now[g] != known.get(g))]:
        # Drop a group in two cases: no process carries that group id any more; or the id of the leader now belongs to another process
        # (the start time does not match: an unrelated process took the group id). If the leader exits first and
        # orphans remain, the group stays, and orphans are known by it.
        groups.discard(gone)
    grew = True
    while grew:
        grew = False
        for pid, ppid, when, pgid, _ in rows:
            if pid in known or pid == os.getpid():
                continue
            by_parent = ppid in known and now.get(ppid) == known[ppid]
            by_group = pgid in groups and _started(when) >= since
            if by_parent or by_group:
                known[pid] = when  # only reached when this pid is not in known right now (the continue above): it never changes one already recorded
                grew = True
    for pid, _, when, pgid, _ in rows:
        if known.get(pid) == when and pgid == pid and pid != os.getpgrp():
            groups.add(pid)  # a group our own process leads (new session, new process group)


MARK = "SIA_KCHECK"  # a one-time mark in the check command's environment: all descendants carry it by default


def _tagged_rows(lines: list[str], token: str, argv_len: dict[int, int] | None = None) -> dict[int, str]:
    """The processes whose environment carries this mark, from `ps -E` output: {pid: start time}. The mark must be a word on its own,
    and come after the command line arguments (ps puts the environment after the arguments): one that only appears in the arguments does not count."""
    want, out = f"{MARK}={token}", {}
    for line in lines:
        cols = line.split()
        if len(cols) < 7 or not cols[0].isdigit():
            continue
        pid = int(cols[0])
        if want not in cols[6 + (argv_len or {}).get(pid, 0):]:
            continue  # only in the command line arguments: not the environment
        out[pid] = " ".join(cols[1:6])
    return out


def _tagged(token: str) -> dict[int, str]:
    """The processes whose environment carries this mark right now. Those after two forks, a new session, or a parent
    that exited cannot be known by parent or group; this finds them."""
    import subprocess
    env = {"LC_ALL": "C", "PATH": "/usr/bin:/bin"}
    try:
        full = subprocess.run([PS, "-axEwwo", "pid=,lstart=,command="], capture_output=True, text=True,
                              timeout=20, env=env).stdout.splitlines()
        if not any(f"{MARK}={token}" in line for line in full):
            return {}
        bare = subprocess.run([PS, "-axwwo", "pid=,command="], capture_output=True, text=True,
                              timeout=20, env=env).stdout.splitlines()
    except (OSError, subprocess.SubprocessError):
        return {}
    argv_len = {}
    for line in bare:
        cols = line.split()
        if cols and cols[0].isdigit():
            argv_len[int(cols[0])] = len(cols) - 1
    return _tagged_rows(full, token, argv_len)


def _remember(known: dict[int, str], found: dict[int, str]) -> None:
    """Record the processes found in known. A pid's start time is recorded once and checked against from then on:
    if that process is gone and its pid taken by another, the start time does not match, so it is not taken for the old one."""
    for pid, when in found.items():
        known.setdefault(pid, when)


def _sweep(known: dict[int, str], skip: int | None = None) -> int:
    """End every recorded process, only while its pid and start time still match. Returns how many were ended."""
    killed = 0
    for pid, _, when, _, _ in _snapshot():
        if known.get(pid) == when and pid != os.getpid() and pid != skip:
            try:
                os.kill(pid, signal.SIGKILL)
                killed += 1
            except (ProcessLookupError, PermissionError):
                pass
    return killed


def _libc():
    import ctypes
    import ctypes.util
    lib = ctypes.CDLL(ctypes.util.find_library("c"), use_errno=True)
    lib.proc_listallpids  # without this function (not macOS) this fails here, and the caller falls back to ps
    return lib


def _all_pids(lib) -> list[int]:
    import ctypes
    n = lib.proc_listallpids(None, 0)
    buf = (ctypes.c_int * (max(n, 0) + 256))()
    n = lib.proc_listallpids(buf, ctypes.sizeof(buf))
    return [pid for pid in buf[:max(n, 0)] if pid > 0]


def _carries(lib, pid: int, buf, want: bytes) -> bool:
    """Whether this process carries the mark want (b"SIA_KCHECK=..."). Asks the system directly (sysctl KERN_PROCARGS2), no ps: tens of microseconds each.
    The system gives one block: argument count, executable path, padding, each argument, each environment variable, all separated by NUL.
    Here **we do not tell arguments from environment** (empty arguments and padding cannot be told apart; one wrong split misses the mark; review round seven):
    any item in the block equal to the mark counts. The mark is a random 32-digit hex each time, known only to this check command's descendants,
    so any "argument that holds it" can only be theirs. If it cannot be read (the process is gone, or not ours), it counts as no mark.

    **One kind it cannot see (measured, 2026-12-10): programs that ship with the system.** When a process runs a program Apple signed (/bin/sh, /bin/sleep,
    even copies of them), the system does not hand out its environment, so neither this nor `ps -E` sees the mark. A
    process with the mark that switches to such a
    program (exec) can no longer be found by the mark; it is still found by parent and group, and after two forks by neither."""
    import ctypes
    size = ctypes.c_size_t(len(buf))
    if lib.sysctl((ctypes.c_int * 3)(1, 49, pid), 3, buf, ctypes.byref(size), None, 0) != 0 or size.value < 4:
        return False
    return want in buf.raw[4:size.value].split(b"\0")


def _watch_marked(token: str, seconds: float) -> set[int] | None:
    """The "look afterwards" after cleanup: for seconds, keep reading the process table directly; each process with this mark
    is recorded and ended on sight. Returns the pids seen; None where this system cannot do it (not macOS).
    Each round reads all processes again and remembers none as "seen, no mark": the same pid may have switched programs (exec changes the environment),
    or may be another process by now.
    Much faster than ps (one look with ps takes tens of milliseconds; ps never sees one that changes pid every few tens of milliseconds, measured).
    Still no guarantee: one that clears its environment is not seen; one that always hides between two looks is not seen either."""
    import ctypes
    try:
        lib = _libc()
        buf = ctypes.create_string_buffer(1 << 20)
        want, me = f"{MARK}={token}".encode(), os.getpid()
        seen: set[int] = set()
        deadline = time.monotonic() + seconds
        while True:
            for pid in _all_pids(lib):
                if pid != me and _carries(lib, pid, buf, want):
                    seen.add(pid)
                    try:
                        os.kill(pid, signal.SIGKILL)
                    except (ProcessLookupError, PermissionError):
                        pass
            if time.monotonic() >= deadline:
                return seen
            time.sleep(0.002)
    except (OSError, AttributeError, ValueError, TypeError):
        return None


# how often to look at the process table. No rate of looking keeps up with a process that keeps forking (measured), so
# it does not rely on rate
LOOK_SECONDS = 1.0
AFTER_WATCH_SECONDS = 1.0  # how long to keep watching after cleanup for processes still alive with the mark
AFTER_LOOKS = 3  # when the process table cannot be read directly (not macOS), fall back to ps: how many looks
AFTER_LOOK_SECONDS = 0.3  # how long between looks


def run(k, argv: list[str], cwd: Path, log: Path, timeout: float, time_left,
         env: dict[str, str]) -> tuple[str, int, int]:
    """Run one check command, its output written to log. Returns (ending, exit code, how many processes with the mark were still seen alive after cleanup).
    Ending: finished / timeout / stopped / time_limit. A stop (`sia stop`) and the per-Run time limit apply to it as usual.

    At the end, clean up the processes it started. **This is best effort, not a guarantee.** There are three ways to know them:
    - parent: the parent is ours and still there (the process table is read every second);
    - process group: in a group one of our processes leads, started after this command began;
    - mark: the environment carries this one-time mark (MARK).
    **What cannot be cleaned up**: any process that forks again faster than "look at the process table, then act"
    (sleep a few milliseconds, fork, the parent exits, the child starts a new session,
    over and over) needs no cleared environment: by the time we act, the pid we recorded is no longer it. One that clears its environment is not even seen.
    So after cleanup, watch one more second (_watch_marked, reading the process table directly): ones still alive with
    the mark are ended on sight and counted for the caller;
    one seen at all means "not cleaned up", so that check fails and the candidate is not swapped in.
    This only turns "left behind quietly" into "most likely seen": one that cleared its environment is still neither seen nor cleaned up.
    What still holds a process left behind: see box_profile and ADR-0023 remaining risk 19."""
    import secrets
    import subprocess
    known: dict[int, str] = {}
    groups: set[int] = set()
    since = time.time() - 2  # start times are only exact to the second
    token = secrets.token_hex(16)

    def tagged() -> dict[int, str]:
        return {pid: when for pid, when in _tagged(token).items() if _started(when) >= since}

    def look() -> None:
        rows = _snapshot()
        if proc.pid not in known:  # record once only: after it ends, another process on the same pid is not it
            _remember(known, {pid: when for pid, _, when, _, _ in rows if pid == proc.pid})
            groups.add(proc.pid)  # start_new_session: a group it leads itself
        _remember(known, tagged())
        _adopt(known, groups, rows, since)

    with open(log, "w") as out:
        proc = subprocess.Popen(argv, cwd=str(cwd), env={**env, MARK: token}, stdin=subprocess.DEVNULL, stdout=out,
                                stderr=subprocess.STDOUT, start_new_session=True)
        deadline, kind, looked = time.monotonic() + timeout, "finished", 0.0
        left: set[int] = set()
        try:
            while proc.poll() is None:
                if time.monotonic() - looked >= LOOK_SECONDS:
                    look()
                    looked = time.monotonic()
                if k.stop_requested():
                    kind = "stopped"
                elif time_left() <= 0:
                    kind = "time_limit"
                elif time.monotonic() >= deadline:
                    kind = "timeout"
                if kind != "finished":
                    break
                time.sleep(0.1)
            if kind == "finished" and proc.returncode and k.stop_requested():
                kind = "stopped"  # as in sandbox_run
        finally:
            look()
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                pass
            proc.wait()
            for _ in range(3):  # look again after the group is gone: those just adopted by the system, or born as the kill happened, are found again
                look()
                if not _sweep(known, skip=proc.pid):
                    break
            watched = _watch_marked(token, AFTER_WATCH_SECONDS)  # look afterwards: ones still alive with the mark
            if watched is not None:
                left |= watched
            else:
                for _ in range(AFTER_LOOKS):  # fall back to ps: the looks are put together
                    time.sleep(AFTER_LOOK_SECONDS)
                    alive = tagged()
                    left |= set(alive)
                    _remember(known, alive)
                    _sweep(known, skip=proc.pid)  # seen, so try once more to end it; even if it cannot be ended, it is recorded
    return kind, proc.returncode, len(left)
