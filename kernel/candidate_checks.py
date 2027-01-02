"""Deterministic checks on a candidate before a swap (protected Kernel, ADR-0013 item 2, ADR-0014; Order #26).

The cheap ones come first; the self-change check that costs plan usage (kernel/self_check.py) comes after:
1. Ownership: the candidate did not touch paths the Kernel owns (kernel/ownership.py).
2. Structure: SIA's own part does not import the Kernel and uses only the Python standard library
(kernel/boundaries.py, shared with tests/test_boundaries.py).
3. All the candidate's own checks: run SIA's own part's one fixed command CHECK_COMMAND in the sandbox.
   Having no check at all is a fail too.

Item 3 runs as the "implementer" sandbox identity, in a copy of the candidate kept for it (it can write that copy and
nothing else), so the implementer running the same command in the work copy should get the same result. Its time
counts in the Run's time limit, and a stop works as usual (sandbox_run.run watches it). One run times out after 10
minutes by default; the Kernel config's checks_timeout_seconds changes it.
"""

from __future__ import annotations

import contextlib
import fcntl
import hashlib
import inspect
import json
import os
import posixpath
import re
import shlex
import shutil
import signal
import tarfile
import tempfile
import threading
import time
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from pathlib import Path

from kernel import agents, boundaries, filelock, launcher, line_packages, ownership, projects, sandbox_run, versions, zone_copy
from kernel.records import brief, now, wiped

# The command SIA's own part runs all its checks with (run at the version's file tree root; CODING_STANDARDS.md names
# the same one).
CHECK_COMMAND = ("python3", "-m", "unittest", "discover", "-s", "sia", "-t", ".")
DEFAULT_TIMEOUT_SECONDS = 10 * 60
NO_TESTS_EXIT = 5  # unittest: it found no test at all


@dataclass(frozen=True)
class Check:
    """One check a change gets before it is installed. Records and people refer to it by its name, so a name stays."""
    name: str
    what: str
    inside: str = ""  # not a step of its own: this larger check does it
    test: str = ""  # with inside: the one test that does it, so it has a result of its own, but no times


# What an ordinary change (to SIA's own part) is checked for. version_flow.CHECKS holds the code of each; what does
# each on a Kernel change is in kernel_checks.KERNEL.
ORDINARY = (
    Check("ownership", "it touches only files its own side owns"),
    Check("structure", "SIA's own part imports no Kernel module and uses only the standard library"),
    Check("own_tests", f"`{' '.join(CHECK_COMMAND)}` passes"),
    Check("self_change", "SIA can still change itself: the standard self-change task comes out right"),
)


def bwrap_args(bwrap, rc, reads, command):
    """Pure: build the bwrap command line. Nothing is touched. Must stay self-contained and ASCII only."""
    args = [bwrap, "--unshare-all", "--die-with-parent", "--new-session", "--cap-drop", "ALL", "--proc", "/proc", "--dev", "/dev", "--tmpfs", "/tmp"]
    etc = ("ssl", "ca-certificates", "passwd", "group", "alternatives", "ld.so.cache", "localtime")
    for d in ("/usr", "/bin", "/sbin", "/lib", "/lib32", "/lib64") + tuple("/etc/" + name for name in etc):
        args += ["--ro-bind-try", d, d]
    for d in reads:
        args += ["--ro-bind", d, d]
    args += ["--bind", rc, rc, "--chdir", rc, "--clearenv"]
    for key, value in (("PATH", "/usr/local/bin:/usr/bin:/bin"), ("HOME", rc), ("TMPDIR", "/tmp"), ("LANG", "C.UTF-8")):
        args += ["--setenv", key, value]
    return args + ["--"] + list(command)


# The executor on the remote side (ADR-0030 section 5): standard library only, runs on Python 3.10, started with
# `python3 -I -c`.
# Standard input: one JSON line (command root read size minutes tree_mb disk_mb, optional lock_seconds beat_seconds,
# and bwrap for tests),
# a tar of size bytes, then one byte every 20 seconds. Standard output: one JSON line however it ends (outcome code
# reason head tail cut
# leftover, and names: the remote user name, home directory and host name, which this side wipes from the log).
# outcome: exit (see code), timeout, disk, lost (the heartbeat broke or standard input closed), refused (a bad tar),
# env (an unfit environment).
_EXECUTOR_BODY = r'''
import fcntl, io, json, os, platform, posixpath, pwd, secrets, select, shutil, signal, stat, subprocess, sys, tarfile, threading, time
MB = 1048576
HEAD = 16 * 1024
TAIL = 48 * 1024


def result(outcome, reason="", code=None, log=None):
    log = log or Log()
    return {"outcome": outcome, "code": code, "reason": reason, "cut": log.cut,
        "head": bytes(log.head).decode("utf-8", "replace"), "tail": bytes(log.tail).decode("utf-8", "replace")}


class Log:
    def __init__(self):
        self.head = bytearray()
        self.tail = bytearray()
        self.cut = 0

    def add(self, chunk):
        room = HEAD - len(self.head)
        if room > 0:
            self.head += chunk[:room]
            chunk = chunk[room:]
        self.tail += chunk
        extra = len(self.tail) - TAIL
        if extra > 0:
            del self.tail[:extra]
            self.cut += extra


class Beat:
    def __init__(self):
        self.last = time.time()
        self.closed = False


class Lost(Exception):
    pass


class Stopped(BaseException):
    pass


class Input:
    """Standard input, read with a limit on silence: no byte for that many seconds is the same as a closed pipe."""
    def __init__(self):
        self.silence = 60
        self.buf = b""

    def more(self):
        ready, _, _ = select.select([0], [], [], self.silence)
        got = os.read(0, 1 << 20) if ready else b""
        if not got:
            raise Lost("standard input closed or went silent")
        return got

    def line(self):
        while b"\n" not in self.buf:
            if len(self.buf) > MB:
                raise ValueError("request line is too long")
            self.buf += self.more()
        line, _, self.buf = self.buf.partition(b"\n")
        return line

    def take(self, size):
        out = bytearray(self.buf[:size])
        self.buf = self.buf[size:]
        while len(out) < size:
            got = self.more()
            self.buf = got[size - len(out):]
            out += got[:size - len(out)]
        return bytes(out)


def watch(beat):
    while True:
        try:
            got = os.read(0, 4096)
        except OSError:
            got = b""
        if not got:
            beat.closed = True
            return
        beat.last = time.time()


def check_root(root):
    if not os.path.isabs(root):
        return "root is not an absolute path"
    try:
        st = os.lstat(root)
    except OSError as e:
        return "root is not usable: %s" % e
    if stat.S_ISLNK(st.st_mode) or not stat.S_ISDIR(st.st_mode):
        return "root is a link or not a directory"
    if st.st_uid != os.getuid():
        return "root is not owned by this user"
    if stat.S_IMODE(st.st_mode) != 0o700:
        return "root permissions are not 700"
    if os.path.realpath(root) != root:
        return "root is not its own resolved path"
    return ""


def force_rm(path, bad):
    try:
        st = os.lstat(path)
        if stat.S_ISDIR(st.st_mode):
            os.chmod(path, 0o700)
            for name in os.listdir(path):
                force_rm(os.path.join(path, name), bad)
            os.rmdir(path)
        else:
            os.unlink(path)
    except OSError as e:
        bad.append("%s: %s" % (os.path.basename(path), e))


def tree_size(path):
    total = 0
    for d, dirs, files in os.walk(path):
        for name in dirs + files:
            try:
                total += os.lstat(os.path.join(d, name)).st_blocks * 512
            except OSError:
                pass
    return total


def unpack(data, rc, limit):
    try:
        tf = tarfile.open(fileobj=io.BytesIO(data), mode="r:")
    except (tarfile.TarError, EOFError) as e:
        return "bad tar: %s" % e
    seen = set()
    links = set()
    dirs = []
    total = 0
    with tf:
        for m in tf:
            name = posixpath.normpath(m.name)
            if m.name.startswith("/") or ".." in m.name.split("/") or name in ("", ".."):
                return "path not allowed: %r" % m.name
            if name == "." and m.isdir():
                continue
            if name == "." or name in seen:
                return "path not allowed or repeated: %r" % m.name
            seen.add(name)
            parts = name.split("/")
            for i in range(1, len(parts)):
                if "/".join(parts[:i]) in links:
                    return "member goes through a link: %r" % m.name
            target = os.path.join(rc, name)
            os.makedirs(os.path.dirname(target), mode=0o700, exist_ok=True)
            if m.isdir():
                os.makedirs(target, mode=0o700, exist_ok=True)
                dirs.append((target, (m.mode & 0o755) | 0o500))
            elif m.issym():
                os.symlink(m.linkname, target)
                links.add(name)
            elif m.isreg():
                total += m.size
                if total > limit:
                    return "tree is larger than the limit"
                fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
                with os.fdopen(fd, "wb") as out:
                    shutil.copyfileobj(tf.extractfile(m), out)
                    os.fchmod(out.fileno(), 0o600 | (m.mode & 0o755))
            else:
                return "member type not allowed: %r" % m.name
    for target, mode in reversed(dirs):
        os.chmod(target, mode)
    return ""


def supervise(proc, rc, req, beat):
    deadline = time.time() + req["minutes"] * 60
    sized = 0
    while True:
        if proc.poll() is not None:
            return "exit"
        now = time.time()
        if beat.closed or now - beat.last > req.get("beat_seconds", 60):
            return "lost"
        if now > deadline:
            return "timeout"
        if now - sized > 2:
            if tree_size(rc) > req["disk_mb"] * MB:
                return "disk"
            sized = time.time()
        time.sleep(0.2)


def pump(fd, log):
    while True:
        try:
            chunk = os.read(fd, 65536)
        except OSError:
            return
        if not chunk:
            return
        log.add(chunk)


def run_in_box(req, rc, bwrap, beat):
    args = bwrap_args(bwrap, rc, req.get("read", []), req["command"])
    env = {"PATH": "/usr/local/bin:/usr/bin:/bin", "HOME": rc, "TMPDIR": "/tmp", "LANG": "C.UTF-8"}
    probe = subprocess.run(bwrap_args(bwrap, rc, req.get("read", []), ["true"]), stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=env, timeout=60)
    if probe.returncode:
        return result("env", "bwrap cannot start: %s" % probe.stdout.decode("utf-8", "replace")[-300:])
    log = Log()
    proc = subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        env=env, start_new_session=True)
    reader = threading.Thread(target=pump, args=(proc.stdout.fileno(), log), daemon=True)
    reader.start()
    try:
        outcome = supervise(proc, rc, req, beat)
    finally:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except OSError:
            pass
        proc.wait()
        reader.join(5)
    code = proc.returncode if outcome == "exit" else None
    return result(outcome, "", code, log)


def work(req, data, root, rc, bwrap, beat):
    for name in os.listdir(root):
        if name.startswith("rc-"):
            force_rm(os.path.join(root, name), [])
    if shutil.disk_usage(root).free < req["disk_mb"] * MB:
        return result("env", "not enough free disk space under root")
    os.mkdir(rc, 0o700)
    try:
        why = unpack(data, rc, req["tree_mb"] * MB)
    except OSError as e:
        why = "cannot unpack: %s" % e
    if why:
        return result("refused", why)
    return run_in_box(req, rc, bwrap, beat)


def find_bwrap(wanted):
    if wanted is None:
        return shutil.which("bwrap", path="/usr/bin:/bin:/usr/local/bin")
    if os.path.isabs(wanted) and os.path.basename(wanted) == "bwrap":
        return shutil.which(wanted)
    return None


def take_lock(lock, seconds, beat):
    deadline = time.time() + seconds
    while True:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return True
        except BlockingIOError:
            if time.time() >= deadline:
                return False
        if beat.closed:
            raise Lost("standard input closed")
        time.sleep(0.2)


def session(inp):
    req = json.loads(inp.line())
    root = req["root"]
    inp.silence = req.get("beat_seconds", 60)
    bad = check_root(root)
    bwrap = find_bwrap(req.get("bwrap"))
    if not bad and bwrap is None:
        bad = "bwrap is not available"
    if bad:
        return result("env", bad)
    data = inp.take(req["size"])
    beat = Beat()
    threading.Thread(target=watch, args=(beat,), daemon=True).start()
    lock = os.open(os.path.join(root, ".lock"), os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    rc = os.path.join(root, "rc-" + secrets.token_hex(8))
    left = []
    try:
        if not take_lock(lock, req.get("lock_seconds", 0), beat):
            return result("env", "root is locked by another run")
        res = work(req, data, root, rc, bwrap, beat)
    finally:
        for sig in (signal.SIGTERM, signal.SIGHUP):
            signal.signal(sig, signal.SIG_IGN)
        if os.path.lexists(rc):
            force_rm(rc, left)
        os.close(lock)
    res["leftover"] = left[:5]
    return res


def stop(*a):
    raise Stopped()


def main():
    for sig in (signal.SIGTERM, signal.SIGHUP):
        signal.signal(sig, stop)
    try:
        res = session(Input())
    except Stopped:
        res = result("lost", "stopped by a signal")
    except Lost as e:
        res = result("lost", str(e))
    except Exception as e:
        res = result("env", "executor error: %r" % (e,))
    res.setdefault("leftover", [])
    emit(res)


def emit(res):
    try:
        me = pwd.getpwuid(os.getuid())
        res["names"] = [me.pw_name, me.pw_dir, platform.node()]
    except (KeyError, OSError):
        res["names"] = []
    try:
        sys.stdout.write(json.dumps(res) + "\n")
        sys.stdout.flush()
    except OSError:
        pass
    if res["outcome"] != "lost":
        time.sleep(1)  # a last heartbeat may still be on its way: do not let it hit a closed pipe
    os._exit(0)


main()
'''

EXECUTOR_SOURCE = _EXECUTOR_BODY.replace("\nMB = 1048576", "\n" + inspect.getsource(bwrap_args) + "\n\nMB = 1048576", 1)


# ====================================================================== remote checks: the Kernel's side (ADR-0030
# section 5)
#
# Send a tree over ssh to another machine, run the one registered command in bwrap there, and get the result. Three
# results:
# passed, failed, unverified. Only a whole JSON line can be a pass; no connection, an unfit remote environment, or a
# break halfway are all unverified.

PASSED, FAILED, UNVERIFIED = "passed", "failed", "unverified"
BEAT_SECONDS = 20
LOCK_SECONDS = 600        # how long to wait while someone holds the remote side
TRANSFER_SECONDS = 600    # at most this long to connect and send
RESULT_BYTES = 1 << 20
REMOTE_ASKS = 3           # at most this many runs agents may ask for in one Run
REQUEST_EXTRA: dict = {}  # tests only: more fields added to the request (a fake bwrap)

_REMOTE_NAME = re.compile(r"[a-z][a-z0-9-]{0,39}")


@dataclass(frozen=True)
class RemoteCheck:
    name: str
    host: str
    root: str
    command: tuple[str, ...]
    read: tuple[str, ...]
    minutes: float
    tree_mb: int
    disk_mb: int
    required_for: tuple[str, ...] = ()
    block: bool = True  # when unverified: True stops halfway, False lets it through

    @property
    def key(self) -> str:
        """This config's fingerprint: which host, what to run, the executor. When any of them changes, earlier passes
        no longer count."""
        what = (self.host, self.root, self.command, self.read, self.minutes, self.tree_mb, self.disk_mb, EXECUTOR_SOURCE)
        return hashlib.sha256(json.dumps(what).encode()).hexdigest()


@dataclass(frozen=True)
class RemoteResult:
    kind: str            # PASSED / FAILED / UNVERIFIED / "stopped"
    why: str = ""        # in plain words
    log: str = ""        # the log, wiped clean
    tree: str = ""       # fingerprint of the tree sent


def _plain_path(x, least: int) -> bool:
    return (isinstance(x, str) and x.isprintable() and x.startswith("/") and posixpath.normpath(x) == x
            and not x.startswith("//") and len(x.split("/")) - 1 >= least)


def remote_checks(raw: dict) -> tuple[dict[str, RemoteCheck], dict[str, str]]:
    """remote_checks in the Kernel config: (the ones written right, {wrong name: what is wrong}). A wrong one turns
    off only that one."""
    given = raw.get("remote_checks") if isinstance(raw, dict) else None
    if given is None:
        return {}, {}
    if not isinstance(given, dict):
        return {}, {"remote_checks": "write it as {\"name\": {...}}"}
    good, bad = {}, {}
    for name, one in given.items():
        why = _remote_problem(name, one)
        if why:
            bad[name] = why
            continue
        good[name] = RemoteCheck(name, one["host"], one["root"], tuple(one["command"]), tuple(one.get("read", [])),
                                 one["minutes"], one["tree_mb"], one["disk_mb"], tuple(one.get("required_for", [])),
                                 one.get("unreachable", "block") == "block")
    return good, bad


def _remote_problem(name, one) -> str:
    if not _REMOTE_NAME.fullmatch(name):
        return "a name may have only lowercase letters, digits and hyphens, and starts with a letter"
    if not isinstance(one, dict):
        return "write it as a set of settings"
    odd = sorted(set(one) - {"host", "root", "command", "read", "minutes", "tree_mb", "disk_mb", "required_for", "unreachable"})
    if odd:
        return f"unknown: {', '.join(map(str, odd))}"
    if not isinstance(one.get("host"), str) or not _REMOTE_NAME.fullmatch(one["host"]):
        return "host must be an alias in ~/.ssh/config (lowercase letters, digits and hyphens, starting with a letter)"
    if not _plain_path(one.get("root"), 2):
        return "root must be a clean absolute path, at least two levels deep"
    command, read = one.get("command"), one.get("read", [])
    if not isinstance(command, list) or not command or not all(isinstance(x, str) and x and "\0" not in x for x in command):
        return "command must be the command's argument list"
    if not isinstance(read, list) or not all(_plain_path(x, 1) for x in read):
        return "read must be a list of clean absolute paths"
    for key, most in (("minutes", 600), ("tree_mb", 1024), ("disk_mb", 1 << 20)):
        n = one.get(key)
        if isinstance(n, bool) or not isinstance(n, (int, float) if key == "minutes" else int) or not 0 < n <= most:
            return f"{key} must be a number above 0 and at most {most}"
    if not isinstance(one.get("required_for", []), list) or not all(isinstance(x, str) for x in one.get("required_for", [])):
        return "required_for must be a list of names"
    if one.get("unreachable", "block") not in ("block", "allow"):
        return "unreachable may be only block or allow"
    return ""


def pack(tree: Path, out) -> str:
    """Pack a tree as a tar into out and return its fingerprint. Only plain files, directories and symbolic links;
    no times or owners, so the same tree always packs the same."""
    with tarfile.open(fileobj=out, mode="w", format=tarfile.PAX_FORMAT) as tar:
        for p in sorted(tree.rglob("*"), key=lambda x: x.relative_to(tree).as_posix()):
            info = tarfile.TarInfo(p.relative_to(tree).as_posix())
            if p.is_symlink():
                info.type, info.linkname = tarfile.SYMTYPE, os.readlink(p)
                tar.addfile(info)
            elif p.is_dir():
                info.type, info.mode = tarfile.DIRTYPE, 0o755
                tar.addfile(info)
            elif p.is_file():
                st = p.stat()
                info.size, info.mode = st.st_size, 0o755 if st.st_mode & 0o100 else 0o644
                with open(p, "rb") as f:
                    tar.addfile(info, f)
    out.seek(0)
    h = hashlib.sha256()
    while chunk := out.read(1 << 20):
        h.update(chunk)
    return h.hexdigest()


@contextlib.contextmanager
def _one_at_a_time(k, host: str):
    """One at a time on the same machine, watching for a stop while it waits. True means its turn came, False that it
    was stopped while waiting."""
    f = k.kernel_dir / "state" / f"remote-{host}.lock"
    f.parent.mkdir(parents=True, exist_ok=True)
    with open(f, "a") as lock:
        while not k.stop_requested():
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                time.sleep(0.2)
                continue
            yield True
            return
    yield False


def remote_run(k, a: dict, check: RemoteCheck, tree: Path, reuse: bool = False) -> RemoteResult:
    """Send tree over and run it once. Any accident ends as unverified and is not raised.
    reuse: the same tree with the same config that passed before is not run again."""
    began = time.monotonic()
    with tempfile.TemporaryFile() as packed:
        fingerprint = pack(tree, packed)
        size = packed.tell()
        if reuse and f"{check.key}:{fingerprint}" in _remembered(k)["passed"]:
            k.record.event("remote_check", a["id"], check=check.name, result=PASSED, tree=fingerprint[:12], seconds=0,
                           why="this tree passed before")
            return RemoteResult(PASSED, "", "", fingerprint)
        packed.seek(0)
        with _one_at_a_time(k, check.host) as turn:
            got = _over_ssh(k, check, packed, size) if turn else RemoteResult("stopped")
    result = RemoteResult(got.kind, got.why, got.log, fingerprint)
    k.record.event("remote_check", a["id"], check=check.name, result=result.kind, tree=fingerprint[:12],
                   seconds=round(time.monotonic() - began, 1), why=result.why[:300])
    if result.kind != "stopped":
        _remember(k, check, result)
    return result


@dataclass(frozen=True)
class Required:
    """How the required remote checks ended. kind: PASSED (all passed, or unverified but the config lets it through)
    / FAILED / UNVERIFIED (stops) / "stopped"."""
    kind: str
    name: str = ""
    why: str = ""
    log: str = ""
    notes: tuple[str, ...] = ()  # one sentence each, written into the PR description
    let_through: str = ""  # with PASSED: why one of them gave no result, though the config lets that through


KERNEL_LINE = "kernel-line"


def run_required(k, a: dict, who: str, tree: Path) -> Required:
    """Run the required remote checks of who (a project name, or KERNEL_LINE) on the tree to merge. None configured is
    a pass.
    A required one written wrong counts as unverified: one wrong character must not turn the check off."""
    raw = k.config.raw()
    good, bad = remote_checks(raw)
    notes, let_through = [], ""
    for name, why in sorted(bad.items()):
        one = (raw.get("remote_checks") or {}).get(name) if isinstance(raw.get("remote_checks"), dict) else None
        if isinstance(one, dict) and one.get("required_for") and _names(one["required_for"], who):
            if one.get("unreachable") != "allow":
                return Required(UNVERIFIED, name, f"Kernel config remote_checks.{name} is written wrong: {why}")
            notes.append(f"Remote check {name}: unverified (the config is written wrong)")
            let_through = f"{name}: the config is written wrong"
    for name in sorted(good):
        check = good[name]
        if who not in check.required_for:
            continue
        r = remote_run(k, a, check, tree, reuse=True)
        if r.kind in ("stopped", FAILED) or (r.kind == UNVERIFIED and check.block):
            return Required(r.kind, name, r.why, r.log)
        if r.kind == UNVERIFIED:
            let_through = f"{name}: {r.why}"
        notes.append(f"Remote check {name}: {r.kind}" + (f" ({r.why})" if r.why else "") + f", tree {r.tree[:12]}")
    return Required(PASSED, notes=tuple(notes), let_through=let_through)


def _names(required_for, who: str) -> bool:
    return who in required_for if isinstance(required_for, list) else True


def _over_ssh(k, check: RemoteCheck, packed, size: int) -> RemoteResult:
    request = {"command": list(check.command), "root": check.root, "read": list(check.read), "size": size,
               "minutes": check.minutes, "tree_mb": check.tree_mb, "disk_mb": check.disk_mb,
               "lock_seconds": LOCK_SECONDS, **REQUEST_EXTRA}
    try:
        proc = launcher.start_ssh(check.host, "python3 -I -c " + shlex.quote(EXECUTOR_SOURCE))
    except OSError as e:
        return RemoteResult(UNVERIFIED, f"ssh did not start ({e.strerror})")
    over = threading.Event()
    out, err = bytearray(), bytearray()

    def feed() -> None:
        try:
            _send(proc.stdin, json.dumps(request).encode() + b"\n")
            while chunk := packed.read(1 << 16):
                _send(proc.stdin, chunk)
            while not over.wait(BEAT_SECONDS):
                _send(proc.stdin, b".")
        except (OSError, ValueError):
            pass  # the remote side left first: the result is the line it printed

    def collect(pipe, into: bytearray, most: int) -> None:
        try:
            while chunk := pipe.read(1 << 16):
                into += chunk[:max(0, most + 1 - len(into))]
        except (OSError, ValueError):
            pass
    threads = [threading.Thread(target=feed, daemon=True),
               threading.Thread(target=collect, args=(proc.stdout, out, RESULT_BYTES), daemon=True),
               threading.Thread(target=collect, args=(proc.stderr, err, 1 << 16), daemon=True)]
    for t in threads:
        t.start()
    deadline = time.monotonic() + check.minutes * 60 + LOCK_SECONDS + TRANSFER_SECONDS
    ended = ""
    try:
        while proc.poll() is None and not ended:
            if k.stop_requested():
                ended = "stopped"
            elif time.monotonic() > deadline:
                ended = "late"
            time.sleep(0.1)
    finally:  # close ssh and go: the remote side sees the hang-up, kills everything and cleans up itself
        over.set()
        if proc.poll() is None:
            with contextlib.suppress(OSError):
                os.killpg(proc.pid, signal.SIGTERM)
            for _ in range(20):
                if proc.poll() is None:
                    time.sleep(0.1)
        with contextlib.suppress(OSError):
            os.killpg(proc.pid, signal.SIGKILL)
        proc.wait()
        for t in threads:
            t.join(5)
        for pipe in (proc.stdin, proc.stdout, proc.stderr):
            with contextlib.suppress(OSError):
                pipe.close()
    if ended == "stopped":
        return RemoteResult("stopped")
    if ended == "late":
        return RemoteResult(UNVERIFIED, "the remote side gave no result")
    return read_result(bytes(out), bytes(err), proc.returncode, check)


def _send(pipe, data: bytes) -> None:
    view = memoryview(data)
    while view:
        view = view[pipe.write(view):]


def read_result(out: bytes, err: bytes, code: int, check: RemoteCheck) -> RemoteResult:
    """What the remote side printed, as a result."""
    try:
        (line,) = out.decode("utf-8").splitlines() if out.endswith(b"\n") and len(out) <= RESULT_BYTES else ()
        got = json.loads(line)
        outcome, exit_code = got["outcome"], got.get("code")
        head, tail = str(got.get("head", "")), str(got.get("tail", ""))
        cut, reason = int(got.get("cut") or 0), str(got.get("reason") or "")
        names = [x for x in got.get("names") or [] if isinstance(x, str)]
    except (ValueError, KeyError, TypeError, AttributeError, RecursionError):
        return RemoteResult(UNVERIFIED, _ssh_problem(err.decode("utf-8", "replace"), code))
    clean = scrubber(check, names)
    log = clean(head + (f"\n...({cut} bytes cut here)...\n" if cut else "") + tail)
    if outcome == "exit" and isinstance(exit_code, int) and not isinstance(exit_code, bool):
        if exit_code == 0:
            return RemoteResult(PASSED, "", log)
        return RemoteResult(FAILED, f"the command's exit code was {exit_code}", log)
    if outcome == "timeout":
        return RemoteResult(FAILED, f"it ran {check.minutes:g} minutes and had not finished", log)
    if outcome == "disk":
        return RemoteResult(FAILED, f"it took more than {check.disk_mb} MB of disk", log)
    said = clean(reason).replace("\n", " ")[:300]
    plain = {"lost": "it broke halfway", "refused": "the remote side refused this code",
             "env": "the remote environment is unfit"}.get(outcome, "the remote side's reply cannot be read")
    return RemoteResult(UNVERIFIED, plain + (f" ({said})" if said else ""), log)


def _ssh_problem(err: str, code: int) -> str:
    """Why no result came. ssh's own words hold the address and user name, so they are not passed on as is."""
    for pattern, plain in ((r"Host key verification failed|IDENTIFICATION HAS CHANGED", "the host key is wrong, so it did not connect"),
                           (r"Permission denied", "the login was not accepted"),
                           (r"Could not resolve|Connection refused|timed out|No route|Network is unreachable",
                            "cannot connect"),
                           (r"python3: (?:command )?not found", "the remote side has no python3")):
        if re.search(pattern, err):
            return plain
    return f"the connection broke and gave no result (ssh exit code {code})"


def scrubber(check: RemoteCheck, names: list[str]):
    """Wipe the alias, user name, home directory, root and key-like strings from the log, and drop control
    characters."""
    words = sorted({x for x in (check.root, check.host, *names, *(posixpath.dirname(x) for x in names if x.count("/") > 2))
                    if len(x) > 1 and x != "/"}, key=len, reverse=True)
    hidden = re.compile("|".join(rf"(?<![A-Za-z0-9]){re.escape(x)}(?![A-Za-z0-9])" for x in words))

    def clean(text: str) -> str:
        return hidden.sub("[…]", wiped(readable(text)))
    return clean


def quoted(text: str) -> str:
    """The log shown to agents: each line starts with a bar mark, so it reads as material, not words."""
    return "\n".join(f"│ {x}" for x in text.strip().split("\n")) if text.strip() else "│ (no output)"


# ---------------------------------------------------------------- remember what passed, and the latest result

def _remote_file(k) -> Path:
    return k.kernel_dir / "state" / "remote-checks.json"


def _remembered(k) -> dict:
    try:
        data = json.loads(_remote_file(k).read_text())
        return {"passed": [str(x) for x in data["passed"]], "last": dict(data["last"])}
    except (OSError, ValueError, KeyError, TypeError):
        return {"passed": [], "last": {}}  # a lost file only means checking once more


def _remember(k, check: RemoteCheck, result: RemoteResult) -> None:
    with filelock.rewriting(_remote_file(k), lambda: _remembered(k)) as data:
        if result.kind == PASSED:
            mark = f"{check.key}:{result.tree}"
            data["passed"] = [x for x in data["passed"] if x != mark][-199:] + [mark]
        data["last"][check.name] = {"result": result.kind, "why": result.why, "tree": result.tree[:12], "at": now()}


def remote_status(k) -> str:
    """The lines in `sia status`; an empty string when remote_checks is not configured."""
    raw = k.config.raw()
    good, bad = remote_checks(raw)
    lines = [f"Kernel config remote_checks.{name} is written wrong, so it is not used: {why}." for name, why in sorted(bad.items())]
    last = _remembered(k)["last"] if good else {}
    known = {KERNEL_LINE, *projects.registered(k)} if any(c.required_for for c in good.values()) else set()
    for name in sorted(good):
        for who in good[name].required_for:
            if who not in known:
                lines.append(f"Kernel config remote_checks.{name} names a project in required_for that is not registered: {who}.")
        x = last.get(name)
        if x:
            lines.append(f"Remote check {name}: latest ({x['at']}, tree {x['tree']}) {x['result']}"
                         + (f", {x['why']}" if x.get("why") else "") + ".")
    return "\n".join(lines)


def timeout_from(raw: dict) -> tuple[float, str]:
    """checks_timeout_seconds in the Kernel config: the default when it is not written; when written, a number above 0.
    Return (seconds, the reason in plain words when it cannot be used)."""
    value = raw.get("checks_timeout_seconds")
    if value is None:
        return float(DEFAULT_TIMEOUT_SECONDS), ""
    try:
        d = Decimal(str(value)) if not isinstance(value, bool) else Decimal("nan")
    except InvalidOperation:
        d = Decimal("nan")
    if not d.is_finite() or d <= 0:
        return 0.0, f"checks_timeout_seconds in the Kernel config is {value!r}. It must be seconds above 0; the Kernel cannot run the candidate's checks"
    return float(d), ""


def ownership_problems(impl: Path, baseline: dict | None = None) -> str:
    """Whether the work copy (with the Kernel's read-only files) touched paths the Kernel owns. An empty string on a
    pass, otherwise the reason in plain words.
    baseline: the Kernel's read-only files put into the work copy at the start (what ownership.overlay returned)."""
    owned = ownership.problems(impl, baseline)
    if owned:
        return ("The candidate touched files owned by the protected Kernel: " + "; ".join(owned)
                + ". Only a Kernel change request can change them, made by people outside SIA")
    return ""


def structure_problems(tree: Path) -> str:
    """Structure checks (they only parse the source and never run it). An empty string on a pass, otherwise the reason
    in plain words."""
    found = boundaries.modifiable_problems(tree)
    if found:
        return "The candidate breaks the Kernel's structure checks: " + "; ".join(found[:5]) + (" and more" if len(found) > 5 else "")
    return ""


def readable(text: str) -> str:
    """The text without colours and control characters."""
    return "".join(c for c in re.sub(r"\x1b\[[0-9;?]*[ -/]*[@-~]", "", text) if c in "\n\t" or c.isprintable())


def last_words(out: str, folder: Path, most: int = 600) -> str:
    """The end of what a check printed, for the reason that a person reads: as many of its last lines as fit, a long one
    cut, without those that say nothing. Most programs say which test failed and why above their last few lines. Paths
    begin at folder, the copy that the check ran in, which is gone by then. Python's line above a failure is left out
    too: among SIA's own words it looks as if SIA had crashed."""
    end = "\n".join(line[:1_000] for line in out.splitlines()[-200:])  # a key that is cut here ends far past what is kept
    for copy in {str(folder), os.path.realpath(folder)}:
        end = end.replace(f"{copy}/", "")
    said: list[str] = []
    for line in reversed(wiped(readable(end)).splitlines()):
        if not any(c.isalnum() for c in line) or line.strip() == "Traceback (most recent call last):":
            continue
        line = brief(line, 160)
        if said and len(" ".join([line, *said])) > most:
            break
        said.insert(0, line)
    return " ".join(said)


def run(kernel, a: dict, tree: Path, timeout: float, time_left, keep: dict | None = None,
        where: str = "verify") -> tuple[str, str]:
    """Run CHECK_COMMAND in the sandbox on a whole copy of the candidate tree (plus the Kernel's read-only files).

    Return (outcome, reason): the outcome is finished / stopped / time_limit; finished with an empty reason is a pass.
    keep: when given, put the checks' whole output in keep["output"], the exit code in keep["code"] when it ran to its end, and
    in keep["missed"] the hosts that a project's check asked for in vain (projects.about_packages).
    where: the workspace the copy goes in ("verify" or "precheck")."""
    from kernel import project_flow
    project_check = project_flow.check_command(a)  # an outside project's Run: run its registered command and look only at the exit code (ADR-0025)
    ws = Path(a["workspace"]).parent / f"{a['id']}-{where}"
    if ws.exists():
        shutil.rmtree(ws)
    if project_check is not None:
        try:
            zone_copy.copy_tree(tree, ws / "impl")
        except zone_copy.CopyFailed as e:
            return "finished", f"The Kernel cannot take in the work copy: {e}"
        line_packages.put_line(kernel, a, ws)  # the check command may use the tools in ../line/
    else:
        try:  # the copy before review is the work copy in the implementer's hands: links are not followed, and with a link it does not run (#598)
            versions.copy_plain(tree, ws / "impl")
        except versions.NotPlain as e:
            return "finished", str(e)
        ownership.overlay(ws / "impl")
    (ws / "review").mkdir()
    run_dir = kernel.home / "run" / a["id"]
    seq = len(list(run_dir.glob("*"))) + 1 if run_dir.exists() else 1
    inst = launcher.Instance("implementer", ws, run_dir / f"{seq:03d}-checks", keychain=kernel.keychain,
                             read=kernel.sandbox_read)
    launcher.prepare_state(inst)
    # python3 in the sandbox is the Kernel's own interpreter (launcher puts it first on the instance's PATH), the same
    # one
    # the instance uses when it runs its own tests. stderr goes into the output.
    argv = ["/bin/sh", "-c", 'exec "$0" "$@" 2>&1', *(project_check or CHECK_COMMAND)]
    hosts = projects.packages(kernel, a["project"]["name"]) if project_check else ()  # SIA's own checks get no way out
    ran: dict = {}
    kind, out, code = sandbox_run.run(kernel, a, inst, agents.with_packages(inst, launcher.Launch(tuple(argv)), hosts), None, timeout,
                                      time_left, label="checks", keep=ran)
    if keep is not None:
        keep["output"] = out
        keep["missed"] = ran["missed"]
        if kind == "finished":
            keep["code"] = code
    shutil.rmtree(ws, ignore_errors=True) if where != "verify" else None
    if kind in ("stopped", "time_limit"):
        return kind, ""
    if kind == "timeout" and project_check is not None:
        return "finished", (f"The project's check (`{' '.join(project_check)}`) ran {int(timeout)} seconds and had not finished, so the "
                            "Kernel counts it as a fail")
    if kind == "timeout":
        return "finished", (f"The candidate's own checks ran {int(timeout)} seconds and had not finished, so the Kernel counts it as a fail "
                            "(the checks must finish quickly in the sandbox, offline and at no cost)")
    if project_check is not None:
        if code == 0:
            return "finished", ""
        return "finished", (f"The project's check (`{' '.join(project_check)}`) failed with exit code {code}. "
                            f"Its last output: {last_words(out, ws / 'impl') or '(no output)'}")
    ran = re.search(r"^Ran (\d+) tests?", out, re.MULTILINE)
    if code == 0 and not ran:
        # Exit code 0 but no line that tests ran (for example the process exited while importing): not "the checks
        # passed".
        return "finished", "The candidate's own checks did not run to their end (no unittest report of how many ran), so the Kernel counts it as a fail"
    if code == NO_TESTS_EXIT or (ran and ran.group(1) == "0"):
        return "finished", "The candidate has no checks at all (no test_*.py test under sia/)"
    if code != 0:
        failed = re.findall(r"^(?:FAIL|ERROR): (\S+) \(([^)]+)\)", out, re.MULTILINE)
        if failed:
            names = ", ".join(f"{where}.{name}" if not where.endswith(name) else where
                             for name, where in failed[:5])
            detail = f"{len(failed)} failed: {names}" + (" and more" if len(failed) > 5 else "")
        else:
            tail = " ".join(out.strip().splitlines()[-3:])[:300]
            detail = f"the check command ended with exit code {code}, and its last output is: {tail}"
        return "finished", f"The candidate's own checks failed: {detail}"
    return "finished", ""
