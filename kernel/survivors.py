"""一次调用结束之后，还活着的、这个实例的进程（受保护的内核，工作项 #598）。

结束进程组管不到另起会话的后代（setsid 在沙箱里照样成功），它会接着改实现区。沙箱是它脱不掉的：所以内核从沙箱外
逐个问"这个进程的沙箱许不许它读这个现场目录、许不许读上一层"（系统函数 sandbox_check）。许读现场、不许读上一层的，
只有这个现场的实例（launcher.build_profile）：不在沙箱里的两样都许，已经没了的两样都不许，别的实例只许读自己的现场。
问的是内核建的现场目录本身，实例删不掉它；可写的 impl、review 它删得掉，删掉之后就问不出来了。
已知、不管：别的程序给自己的沙箱恰好只放行某个现场目录的，会被当成这个实例的结束掉；没有程序有理由这么放行。
"""

from __future__ import annotations

import ctypes
import os
import signal
import time
from collections.abc import Iterator
from pathlib import Path

from kernel import launcher
from kernel.limits import ConfigError

CLEAR_SECONDS = 5.0
QUIET_PASSES = 20
_PROC_UID_ONLY = 4
_PATH = 1 | 0x40000000  # SANDBOX_FILTER_PATH；后一位是不往系统日志里记
_lib = None  # 系统库推迟到第一次真的要问的时候才载入（导入时不碰 macOS 才有的东西）


def _check_system() -> None:
    if launcher.SYSTEM != "darwin":
        raise ConfigError(f"SIA 还不能在这个系统上跑（{launcher.SYSTEM}）")


def _syslib():
    global _lib
    if _lib is None:
        lib = ctypes.CDLL("/usr/lib/libSystem.B.dylib")
        lib.sandbox_check.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int]  # 后面是变参
        lib.proc_listpids.argtypes = [ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p, ctypes.c_int]
        _lib = lib
    return _lib


def _may_read(pid: int, path: str) -> bool:
    return _syslib().sandbox_check(pid, b"file-read-data", _PATH, ctypes.c_char_p(os.fsencode(path))) == 0


def _own_pids() -> list[int]:
    lib = _syslib()
    size = lib.proc_listpids(_PROC_UID_ONLY, os.getuid(), None, 0)
    buf = (ctypes.c_int * (size // 4 + 256))()
    n = lib.proc_listpids(_PROC_UID_ONLY, os.getuid(), buf, ctypes.sizeof(buf)) // 4
    return [p for p in buf[:n] if p > 0]


def find(attempt_dir: Path) -> list[int]:
    """现场是 attempt_dir 的实例，现在还活着的进程。"""
    _check_system()
    return list(_look(attempt_dir))


def _look(attempt_dir: Path) -> Iterator[int]:
    here = os.path.realpath(attempt_dir)
    # 先问"不许读上一层"，再问"许读现场"，顺序不能换：沙箱只会越收越紧。反过来问，别的程序正好在两问之间
    # 进了它自己的沙箱，就会先答"许"、后答"不许"，被当成这个实例的杀掉。
    yield from (p for p in _own_pids() if not _may_read(p, os.path.dirname(here)) and _may_read(p, here))


def blind(home: Path) -> str:
    """SIA 主目录放在这里，认不认得出实例留下的进程。认得出返回空串，认不出返回为什么（大白话）。"""
    if any(home.is_relative_to(root) for root in launcher.READ_DENY_ROOTS):
        return ""
    return (f"SIA 没有开始：它的主目录 {home} 不在沙箱禁读的位置里（{'、'.join(launcher.READ_DENY_ROOTS)}），"
            "智能体结束后还留着的进程，内核在这里认不出来，它们能在审查之后接着改东西。请把主目录搬到你的用户目录下面。")


def clear(attempt_dir: Path) -> tuple[int, int]:
    """全部结束掉。返回（结束了几个, 到点还剩几个）。一轮一轮找：找到一个当场停住（停住的生不出新的）、杀掉。
    不停地生一个、死一个的，某一轮会正好看不见：连着 QUIET_PASSES 轮都没有，才算干净。"""
    _check_system()
    killed: set[int] = set()
    deadline = time.monotonic() + CLEAR_SECONDS
    quiet = 0
    while quiet < QUIET_PASSES:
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
