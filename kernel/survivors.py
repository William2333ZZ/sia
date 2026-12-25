"""Processes of this instance still alive after a call ends (protected Kernel, Order #598).

Ending the process group misses descendants in a new session (setsid works in the sandbox too), and they would keep
changing the work copy. They cannot shed the sandbox, so the Kernel asks from outside it, process by process: "does
this process's sandbox let it read this workspace folder, and the folder above?" (the system function sandbox_check).
Only an instance of this workspace may read the workspace but not the folder above (launcher.build_profile): a process
outside any sandbox may read both, a gone one neither, and other instances only their own workspace.
The Kernel asks about the workspace folder it made, which the instance cannot delete; the writable impl and review the
instance can delete, and then they can no longer be asked about.
On Linux (ADR-0030) the instance has its own process space, so no sandbox is asked: /proc shows whose mounts hold this
workspace. When the outermost bwrap dies, everything inside dies, so usually none is found there.
Known and left alone: another program whose own sandbox happens to allow just one workspace folder is taken for this
instance and ended; no program has a reason to allow that.
"""

from __future__ import annotations

import ctypes
import os
import re
import signal
import time
from collections.abc import Iterator
from pathlib import Path

from kernel import launcher

CLEAR_SECONDS = 5.0
QUIET_PASSES = 20
# Tests only (tests/__init__.py): fewer quiet passes. Every pass asks the sandbox about each process of this user,
# which costs about 30 ms on a busy Mac, and every agent call ends with a clear().
QUIET_PASSES_ENV = "SIA_TEST_QUIET_PASSES"
_PROC_UID_ONLY = 4
_PATH = 1 | 0x40000000  # SANDBOX_FILTER_PATH; the second bit keeps it out of the system log
PROC = Path("/proc")  # where Linux shows processes
_lib = None  # loaded only the first time a question is really asked


def _system_lib():
    global _lib
    if _lib is None:
        lib = ctypes.CDLL("/usr/lib/libSystem.B.dylib")
        lib.sandbox_check.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int]  # variadic after these
        lib.proc_listpids.argtypes = [ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p, ctypes.c_int]
        _lib = lib
    return _lib


def _may_read(pid: int, path: str) -> bool:
    return _system_lib().sandbox_check(pid, b"file-read-data", _PATH, ctypes.c_char_p(os.fsencode(path))) == 0


def _own_pids() -> list[int]:
    lib = _system_lib()
    size = lib.proc_listpids(_PROC_UID_ONLY, os.getuid(), None, 0)
    buf = (ctypes.c_int * (size // 4 + 256))()
    n = lib.proc_listpids(_PROC_UID_ONLY, os.getuid(), buf, ctypes.sizeof(buf)) // 4
    return [p for p in buf[:n] if p > 0]


def find(attempt_dir: Path) -> list[int]:
    """The live processes of the instance whose workspace is attempt_dir."""
    launcher.require_supported_system()
    return list(_look(attempt_dir))


def _mounts(pid_dir: Path) -> Iterator[str]:
    for line in (pid_dir / "mountinfo").read_text(errors="surrogateescape").splitlines():
        fields = line.split(" ")
        if len(fields) > 4:  # the fifth field is the mount point; spaces and such are written as \\040
            yield re.sub(r"\\([0-7]{3})", lambda m: chr(int(m.group(1), 8)), fields[4])


def _look_linux(attempt_dir: Path) -> Iterator[int]:
    """Linux: the instance is in its own process space with its workspace among its mounts. Unreadable processes are
    skipped, not counted as a match, so the wrong one is never killed."""
    here = os.path.realpath(attempt_dir)
    ours = os.readlink(PROC / "self" / "ns" / "pid")
    for d in PROC.iterdir():
        if not d.name.isdecimal():
            continue
        try:
            if d.stat().st_uid != os.getuid() or os.readlink(d / "ns" / "pid") == ours:
                continue
            if any(m == here or m.startswith(here + "/") for m in _mounts(d)):
                yield int(d.name)
        except OSError:
            continue


def _look(attempt_dir: Path) -> Iterator[int]:
    if launcher.SYSTEM == "linux":
        yield from _look_linux(attempt_dir)
        return
    here = os.path.realpath(attempt_dir)
    # Ask "may not read the level above" first, then "may read the workspace"; the order matters, since a sandbox only
    # gets tighter. Asked the other way, a program entering its own sandbox between the two questions would answer
    # "yes" then "no" and be killed as this instance.
    yield from (p for p in _own_pids() if not _may_read(p, os.path.dirname(here)) and _may_read(p, here))


def blind(home: Path) -> str:
    """Whether the processes instances leave can be recognized with SIA's home here. "" when they can, else why (plain words)."""
    if launcher.SYSTEM == "linux":
        return ""
    if any(home.is_relative_to(root) for root in launcher.READ_DENY_ROOTS):
        return ""
    return (f"SIA did not start: its home {home} is not inside a place the sandbox denies reading ({', '.join(launcher.READ_DENY_ROOTS)}), "
            "so the Kernel cannot recognize processes that a program leaves behind here, and they could keep changing things after "
            "review. Move SIA's home under your home folder.")


def clear(attempt_dir: Path) -> tuple[int, int]:
    """End them all. Returns (how many were ended, how many were left at the deadline). It searches round by round: each
    one found is stopped at once (a stopped process cannot start new ones) and killed. One that keeps starting a new
    process as each dies may be missed in some round: only QUIET_PASSES rounds in a row with none count as clean."""
    launcher.require_supported_system()
    killed: set[int] = set()
    deadline = time.monotonic() + CLEAR_SECONDS
    asked = os.environ.get(QUIET_PASSES_ENV, "")
    quiet, passes = 0, max(1, int(asked)) if asked.isdigit() else QUIET_PASSES  # never zero passes, never a crash
    while quiet < passes:
        quiet += 1
        for pid in _look(attempt_dir):
            quiet = 0
            for sig in (signal.SIGSTOP, signal.SIGKILL):
                try:
                    os.kill(pid, sig)
                    killed.add(pid)
                except ProcessLookupError:
                    pass
        if quiet:
            time.sleep(0.003)
        elif time.monotonic() > deadline:
            return len(killed), max(1, len(find(attempt_dir)))
    return len(killed), 0
