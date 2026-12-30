"""Test helper: on a machine that is not Linux (and in the outer sandbox), make `sia` act as if it ran on Linux (ADR-0030).

The fake bwrap knows only the arguments kernel/launcher.py uses and fails on any other, then runs the command after
them directly: it isolates nothing. So the port that a real sandbox has for itself is one of this machine's here."""

import atexit
import os
import shutil
import socket
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tests import test_kernel_skeleton, test_orchestration, test_parallel
from tests.test_kernel_skeleton import REPO

FAKE_BWRAP = """#!{python} -I
import os, sys
if sys.argv[1:] == ["--version"]:
    print("bubblewrap 0.9.0")
    sys.exit(0)
TAKES = {{"--ro-bind": 2, "--bind": 2, "--symlink": 2, "--proc": 1, "--dev": 1, "--tmpfs": 1, "--chdir": 1,
         "--cap-drop": 1, "--unshare-all": 0, "--unshare-user": 0, "--disable-userns": 0, "--die-with-parent": 0,
         "--new-session": 0}}
argv, where = sys.argv[1:], None
while argv[0] != "--":
    n = TAKES[argv[0]]
    if argv[0] in ("--ro-bind", "--bind"):
        assert os.path.exists(argv[1]), argv[1]
    if argv[0] == "--chdir":
        where = argv[1]
    del argv[:n + 1]
if where:
    os.chdir(where)
os.execvp(argv[1], argv[1:])
"""

# Like bin/sia, except that the system is first taken for Linux and bwrap is faked. `sia serve` starts a process of its own
# for each Run. It gets the lines above the mark too.
MARK = "# ---- the command"
ENTRY = """
import sys
from pathlib import Path
sys.path.insert(0, {repo!r})
from kernel import launcher, survivors
launcher.SYSTEM, launcher.BWRAP, survivors.PROC = "linux", {bwrap!r}, Path({proc!r})
launcher.PTRACE_RULE = {ptrace!r}  # a file saying 1, as on Ubuntu: commands cannot read their parent's memory
launcher.EGRESS_PORT = {port}
{more}
{mark}
from kernel import cli
from kernel import parallel
parallel.WORKER_BOOT = open({entry!r}).read().split({mark!r})[0] + parallel.WORKER_BOOT
sys.exit(cli.main(sys.argv[1:]))
"""


def pretend_linux(case: unittest.TestCase, more: str = "") -> Path:
    """Every sia run in this test acts as if on Linux. more: Python that each of its processes runs first. Returns the folder
    holding the fakes."""
    tmp = Path(os.path.realpath(tempfile.mkdtemp(prefix="sia-linux-")))
    atexit.register(shutil.rmtree, tmp, True)  # not with the test: what it started may still need the fakes
    bwrap, entry, proc = tmp / "bwrap", tmp / "entry.py", tmp / "proc"
    bwrap.write_text(FAKE_BWRAP.format(python=os.path.realpath(sys.executable)))
    bwrap.chmod(0o755)
    (proc / "self" / "ns").mkdir(parents=True)
    (proc / "self" / "ns" / "pid").symlink_to("pid:[1]")
    (tmp / "ptrace_scope").write_text("1\n")
    with socket.create_server(("127.0.0.1", 0)) as free:
        port = free.getsockname()[1]
    entry.write_text(ENTRY.format(repo=str(REPO), bwrap=str(bwrap), proc=str(proc), ptrace=str(tmp / "ptrace_scope"),
                                  port=port, more=more, entry=str(entry), mark=MARK))
    for module in (test_kernel_skeleton, test_orchestration, test_parallel):
        patch = mock.patch.object(module, "SIA", [sys.executable, str(entry)])
        patch.start()
        case.addCleanup(patch.stop)
    return tmp
