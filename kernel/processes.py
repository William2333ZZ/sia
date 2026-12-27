"""Which process a number in SIA's records stands for.

The system gives a number out again once its process is over, and after a restart it counts from the start. By then the number can be that of
a program of the person's. So a record that names a process says too when that one began: under "began", by its number.

The system itself is asked. What `ps` answers depends on the language and the time zone of whoever asks, and those differ between a terminal
and the background service. A Kernel from before this file asked `ps` all the same, for the keeper's rounds and the seats, and wrote down its
words. For a Run it wrote down the number alone, which stands for itself.
"""

from __future__ import annotations

import ctypes
import os
import signal
import struct
import subprocess
import sys
from pathlib import Path

PROC = Path("/proc")
IN_WORDS = {"pid": "born", "agent_pgid": "agent_born"}  # where an older record has them: what it names, and since when, as `ps` said
KERN_PROC_PID = (1, 14, 1)  # what sysctl(3) calls CTL_KERN, KERN_PROC, KERN_PROC_PID. It answers for every user's processes
KINFO, ZOMBIE = 648, 5  # struct kinfo_proc of <sys/sysctl.h>, and what it says of a process that is over and not reaped
_lib = None


def began(pid) -> str | None:
    """When the process with this number began, in the same words whoever asks. "": it is over, or there is none.
    None: the system does not say."""
    if not isinstance(pid, int) or isinstance(pid, bool) or pid < 1:
        return ""
    try:
        os.kill(pid, 0)
    except (ProcessLookupError, OverflowError):
        return ""
    except PermissionError:  # somebody else's. Or whoever asks may signal nobody, as in the sandbox of another program
        pass
    return _on_linux(pid) if sys.platform.startswith("linux") else _on_macos(pid)


def _on_linux(pid: int) -> str | None:
    try:
        state, *more = (PROC / str(pid) / "stat").read_text(errors="replace").rpartition(")")[2].split()
        return "" if state in ("Z", "X") else f"{_boot()} {more[18]}"
    except (OSError, ValueError, IndexError):
        return None


def _boot() -> str:
    """Which start of the computer Linux counts from. Some containers do not say."""
    try:
        return (PROC / "sys/kernel/random/boot_id").read_text().strip()
    except (FileNotFoundError, PermissionError):
        return ""


def _on_macos(pid: int) -> str | None:
    global _lib
    info, size = ctypes.create_string_buffer(KINFO), ctypes.c_size_t(KINFO)
    try:
        _lib = _lib or ctypes.CDLL("/usr/lib/libSystem.B.dylib")
        failed = _lib.sysctl((ctypes.c_int * 4)(*KERN_PROC_PID, pid), 4, info, ctypes.byref(size), None, ctypes.c_size_t(0))
    except (OSError, AttributeError):
        return None
    if failed or size.value not in (0, KINFO):
        return None
    seconds, micro, state = struct.unpack_from("=qi24xb", info)
    return "" if not size.value or state == ZOMBIE else f"{seconds}.{micro:06}"


def _in_words(pid: int) -> str | None:
    """When it began, as `ps` says it here and now. None: it does not say."""
    try:
        return subprocess.run(["/bin/ps", "-o", "lstart=", "-p", str(pid)], capture_output=True, text=True, timeout=5).stdout.strip() or None
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


def name(record: dict, key: str, pid: int | None) -> dict:
    """The record, which names this process under key now, in place of the one before. None: it names none there."""
    said = record.setdefault("began", {})
    said.pop(str(record.get(key)), None)
    record[key] = pid
    if pid is not None:
        said[str(pid)] = began(pid)
    return record


def _is_there(record: dict, key: str) -> bool | None:
    """Whether the process that the record names under key is there. None: the system does not say."""
    pid = record.get(key)
    now, then = began(pid), (record.get("began") or {}).get(str(pid))
    if now and then is None and IN_WORDS.get(key) in record:
        now, then = _in_words(pid), record[IN_WORDS[key]]
    return None if now is None else bool(now) and then in (None, now)


def there(record: dict, key: str) -> bool:
    """Whether it is there, or nobody can tell just now."""
    return _is_there(record, key) is not False


def end(record: dict, key: str, sig: int = signal.SIGKILL, group: bool = False) -> bool:
    """Send this signal to it, or to the group that it leads. False: nothing was sent, as it is not surely there."""
    if not _is_there(record, key):
        return False
    try:
        (os.killpg if group else os.kill)(record[key], sig)
    except (ProcessLookupError, PermissionError):
        return False
    return True


def over(pid: int) -> bool:
    """Whether nobody has this number any more. The system keeps a child of this process until its end is taken note of: that is done here."""
    try:
        os.waitpid(pid, os.WNOHANG)
    except OSError:
        pass
    return began(pid) == ""
