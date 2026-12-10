"""替换之前对候选版本做的确定性检查（受保护的内核，ADR-0013 第 2 条、ADR-0014；任务单 #26）。

便宜的先做，要花钱的防砖化检查（kernel/self_check.py）在这之后：
1. 归属：候选版本没碰归内核的路径（kernel/ownership.py）。
2. 结构：可改部分不导入内核、只用 Python 标准库（kernel/boundaries.py，与 tests/test_boundaries.py 共用）。
3. 候选版本自带的全部检查：在沙箱里运行可改部分的那条固定命令 CHECK_COMMAND。
   一项检查都没有，也算不通过。

第 3 项以"动手方"的沙箱身份、在候选版本的一份专用副本里运行（写得了那份副本，碰不到别处），
所以动手方在实现区里自己运行同一条命令，结果应当一样。耗时算进这次尝试的时长上限，
叫停照常有效（由总控的 _run_process 守着）。单次超时默认 10 分钟，内核配置 checks_timeout_seconds 可改。
"""

from __future__ import annotations

import inspect
import re
import shutil
from decimal import Decimal, InvalidOperation
from pathlib import Path

from kernel import boundaries, launcher, ownership, versions, zone_copy

# 可改部分运行自己全部检查的那条命令（在版本文件树的根目录运行；CODING_STANDARDS.md 写明同一条）。
CHECK_COMMAND = ("python3", "-m", "unittest", "discover", "-s", "sia", "-t", ".")
DEFAULT_TIMEOUT_SECONDS = 10 * 60
NO_TESTS_EXIT = 5  # unittest：一个测试都没找到


def timeout_from(raw: dict) -> tuple[float, str]:
    """内核配置里的 checks_timeout_seconds：没写用默认值；写了就必须是大于 0 的数字。
    返回（秒数, 不能用时的大白话原因）。"""
    value = raw.get("checks_timeout_seconds")
    if value is None:
        return float(DEFAULT_TIMEOUT_SECONDS), ""
    try:
        d = Decimal(str(value)) if not isinstance(value, bool) else Decimal("nan")
    except InvalidOperation:
        d = Decimal("nan")
    if not d.is_finite() or d <= 0:
        return 0.0, f"内核配置里的 checks_timeout_seconds 是 {value!r}，必须是大于 0 的秒数；内核没法运行候选版本的检查"
    return float(d), ""


def ownership_problems(impl: Path, baseline: dict | None = None) -> str:
    """实现区（带着内核只读文件）碰没碰归内核的路径。通过返回空串，否则返回大白话原因。
    baseline：开工时放进实现区的内核只读文件（ownership.overlay 的返回值）。"""
    owned = ownership.problems(impl, baseline)
    if owned:
        return ("候选版本碰了归受保护的内核的文件：" + "；".join(owned)
                + "。这些只能走内核变更申请，由 SIA 之外的人修改")
    return ""


def structure_problems(tree: Path) -> str:
    """结构检查（只解析源码，不运行）。通过返回空串，否则返回大白话原因。"""
    found = boundaries.modifiable_problems(tree)
    if found:
        return "候选版本违反了内核的结构检查：" + "；".join(found[:5]) + ("等" if len(found) > 5 else "")
    return ""


def run(kernel, a: dict, tree: Path, timeout: float, time_left, keep: dict | None = None,
        where: str = "verify") -> tuple[str, str]:
    """在沙箱里，对候选版本 tree 的一份完整副本（加上内核只读文件）运行 CHECK_COMMAND。

    返回（结局, 原因）：结局是 finished / stopped / time_limit；finished 时原因为空串表示通过。
    keep：给了就把检查的完整输出放进 keep["output"]。where：副本放在哪个现场（"verify" 或 "precheck"）。"""
    from kernel import projects
    project_check = projects.check_command(a)  # 外部项目的 Run：跑登记的那条命令，只看退出码（ADR-0025）
    ws = Path(a["workspace"]).parent / f"{a['id']}-{where}"
    if ws.exists():
        shutil.rmtree(ws)
    if project_check is not None:
        try:
            zone_copy.copy_tree(tree, ws / "impl")
        except zone_copy.CopyFailed as e:
            return "finished", f"实现区内核收不下来：{e}"
    else:
        try:  # 交审前那次拷的是动手方手里的实现区：不跟着链接走，有链接就不跑（#598）
            versions.copy_plain(tree, ws / "impl")
        except versions.NotPlain as e:
            return "finished", str(e)
        ownership.overlay(ws / "impl")
    (ws / "review").mkdir()
    run_dir = kernel.home / "run" / a["id"]
    seq = len(list(run_dir.glob("*"))) + 1 if run_dir.exists() else 1
    inst = launcher.Instance("implementer", ws, run_dir / f"{seq:03d}-checks", keychain=kernel.keychain)
    launcher.prepare_state(inst)
    # 沙箱里的 python3 就是内核自己的解释器（launcher 把它排在实例 PATH 的最前面），和实例自己跑测试时
    # 用的是同一个。stderr 并进输出。
    argv = ["/bin/sh", "-c", 'exec "$0" "$@" 2>&1', *(project_check or CHECK_COMMAND)]
    kind, out, code = kernel._run_process(a, inst, argv, None, timeout, time_left, label="checks")
    if keep is not None:
        keep["output"] = out
    shutil.rmtree(ws, ignore_errors=True) if where != "verify" else None
    if kind in ("stopped", "time_limit"):
        return kind, ""
    if kind == "timeout":
        return "finished", (f"候选版本自带的检查跑了 {int(timeout)} 秒还没跑完，内核按不通过处理"
                            "（检查要能在沙箱里、不联网、不花钱地很快跑完）")
    if project_check is not None:
        if code == 0:
            return "finished", ""
        tail = " ".join(out.strip().splitlines()[-5:])[-400:]
        return "finished", (f"项目的检查（`{' '.join(project_check)}`）没通过，退出码 {code}，"
                            f"最后的输出是：{tail or '（没有输出）'}")
    ran = re.search(r"^Ran (\d+) tests?", out, re.MULTILINE)
    if code == 0 and not ran:
        # 退出码是 0 却没有跑测试的那一行（例如导入时直接退出了进程）：不能算"检查通过"。
        return "finished", "候选版本自带的检查没有正常跑完（没有看到 unittest 报告跑了几项），内核按不通过处理"
    if code == NO_TESTS_EXIT or (ran and ran.group(1) == "0"):
        return "finished", "候选版本里一项检查都没有（sia/ 下找不到任何 test_*.py 测试）"
    if code != 0:
        failed = re.findall(r"^(?:FAIL|ERROR): (\S+) \(([^)]+)\)", out, re.MULTILINE)
        if failed:
            names = "、".join(f"{where}.{name}" if not where.endswith(name) else where
                             for name, where in failed[:5])
            detail = f"没通过的有 {len(failed)} 项：{names}" + ("等" if len(failed) > 5 else "")
        else:
            tail = " ".join(out.strip().splitlines()[-3:])[:300]
            detail = f"检查命令以退出码 {code} 结束，最后的输出是：{tail}"
        return "finished", f"候选版本自带的检查没通过，{detail}"
    return "finished", ""


# ---- 远程检查的那头：执行程序（ADR-0030 第 5 节）----
# 源码是一个字符串，将来经 python3 -I -c 在另一台 Linux 机器上起；只用标准库，Python 3.10 能跑。


def bwrap_args(workdir, command, read=()):
    """拼 bwrap 参数：纯函数，不碰系统。workdir 是这次的目录，树在 workdir/tree。"""
    args = ["bwrap", "--unshare-all", "--die-with-parent", "--new-session"]
    args += ["--proc", "/proc", "--dev", "/dev", "--tmpfs", "/tmp"]
    system = ("/usr", "/bin", "/sbin", "/lib", "/lib32", "/lib64")
    system += ("/etc/alternatives", "/etc/ssl", "/etc/ld.so.cache")
    for path in system:
        args += ["--ro-bind-try", path, path]
    for path in read:
        args += ["--ro-bind", path, path]
    args += ["--bind", workdir, workdir, "--chdir", workdir + "/tree", "--clearenv"]
    args += ["--setenv", "PATH", "/usr/local/bin:/usr/bin:/bin"]
    args += ["--setenv", "HOME", workdir + "/home"]
    args += ["--setenv", "TMPDIR", "/tmp"]
    args += ["--setenv", "LANG", "C.UTF-8"]
    return args + ["--"] + list(command)


_EXECUTOR_HEAD = """\
import fcntl, io, json, os, shutil, signal, subprocess, sys, tarfile, threading, time, uuid
"""

_EXECUTOR_BODY = r'''
HEAD_BYTES = 16 * 1024
TAIL_BYTES = 48 * 1024
MB = 1024 * 1024


class Env(Exception):
    pass


def read_exact(raw, n):
    chunks = []
    while n > 0:
        part = raw.read(min(n, 1 << 20))
        if not part:
            raise Env("stdin closed before the tar was complete")
        chunks.append(part)
        n -= len(part)
    return b"".join(chunks)


def check_root(root):
    if not os.path.isabs(root) or os.path.realpath(root) != root:
        raise Env("root is not an absolute real path")
    st = os.lstat(root)
    if not os.path.isdir(root) or os.path.islink(root):
        raise Env("root is not a directory")
    if st.st_uid != os.getuid():
        raise Env("root is not owned by this user")
    if (st.st_mode & 0o777) != 0o700:
        raise Env("root mode is not 700")


def clean_old(root):
    for name in os.listdir(root):
        if not name.startswith("rc-"):
            continue
        path = os.path.join(root, name)
        if os.path.islink(path) or not os.path.isdir(path):
            os.unlink(path)
        else:
            shutil.rmtree(path, ignore_errors=True)


def safe_members(data, tree_mb):
    tar = tarfile.open(fileobj=io.BytesIO(data))
    members = tar.getmembers()
    total = 0
    links = [m.name.rstrip("/") for m in members if m.issym()]
    for m in members:
        if not (m.isreg() or m.isdir() or m.issym()):
            raise Env("tar member type not allowed: " + m.name)
        parts = m.name.split("/")
        if m.name.startswith("/") or ".." in parts:
            raise Env("tar path not allowed: " + m.name)
        for link in links:
            if m.name.startswith(link + "/"):
                raise Env("tar path goes through a link: " + m.name)
        if m.isreg():
            total += m.size
        m.mode = m.mode & 0o755
    if total > tree_mb * MB:
        raise Env("tree is larger than tree_mb")
    return tar, members


def dir_bytes(path):
    total = 0
    for base, dirs, files in os.walk(path):
        for name in files:
            try:
                total += os.lstat(os.path.join(base, name)).st_size
            except OSError:
                pass
    return total


class Log:
    def __init__(self):
        self.head = bytearray()
        self.tail = bytearray()
        self.cut = 0

    def feed(self, chunk):
        room = HEAD_BYTES - len(self.head)
        if room > 0:
            self.head += chunk[:room]
            chunk = chunk[room:]
        self.tail += chunk
        extra = len(self.tail) - TAIL_BYTES
        if extra > 0:
            del self.tail[:extra]
            self.cut += extra

    def pump(self, pipe):
        while True:
            chunk = os.read(pipe.fileno(), 65536)
            if not chunk:
                return
            self.feed(chunk)


class Watch:
    def __init__(self, fd, seconds):
        self.fd = fd
        self.seconds = seconds
        self.last = time.monotonic()
        self.lost = False

    def run(self):
        import select
        while True:
            ready = select.select([self.fd], [], [], 0.5)[0]
            if ready:
                if not os.read(self.fd, 4096):
                    self.lost = True
                    return
                self.last = time.monotonic()
            elif time.monotonic() - self.last > self.seconds:
                self.lost = True
                return


def kill_all(proc):
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except OSError:
        pass
    try:
        proc.kill()
    except OSError:
        pass


def supervise(proc, cfg, rc, watch):
    limit = time.monotonic() + float(cfg["minutes"]) * 60
    cap = cfg["disk_mb"] * MB
    last_scan = 0.0
    while True:
        code = proc.poll()
        if code is not None:
            return "ok" if code == 0 else "failed", code
        now = time.monotonic()
        if watch.lost:
            return "lost", None
        if now > limit:
            return "timeout", None
        if now - last_scan > 0.5:
            last_scan = now
            if dir_bytes(rc) > cap:
                return "disk_over", None
        time.sleep(0.1)


def execute(cfg, raw, watch_fd):
    root = cfg["root"]
    check_root(root)
    lock = open(os.path.join(root, ".lock"), "a")
    try:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise Env("root is locked by another run")
        clean_old(root)
        if shutil.disk_usage(root).free < cfg["disk_mb"] * MB:
            raise Env("not enough free disk")
        if shutil.which("bwrap") is None:
            raise Env("no bwrap")
        data = read_exact(raw, cfg["tar_bytes"])
        tar, members = safe_members(data, cfg["tree_mb"])
        rc = os.path.join(root, "rc-" + uuid.uuid4().hex)
        os.mkdir(rc, 0o700)
        try:
            return run_in(cfg, tar, members, rc, watch_fd)
        finally:
            shutil.rmtree(rc, ignore_errors=True)
    finally:
        lock.close()


def run_in(cfg, tar, members, rc, watch_fd):
    os.mkdir(os.path.join(rc, "tree"), 0o700)
    os.mkdir(os.path.join(rc, "home"), 0o700)
    tar.extractall(os.path.join(rc, "tree"), members=members)
    args = bwrap_args(rc, cfg["command"], cfg.get("read", []))
    watch = Watch(watch_fd, cfg.get("keepalive", 60))
    threading.Thread(target=watch.run, daemon=True).start()
    proc = subprocess.Popen(
        args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT, start_new_session=True,
        env={"PATH": os.environ.get("PATH", "/usr/bin:/bin")})
    log = Log()
    pump = threading.Thread(target=log.pump, args=(proc.stdout,), daemon=True)
    pump.start()
    try:
        outcome, code = supervise(proc, cfg, rc, watch)
    finally:
        kill_all(proc)
    proc.wait()
    pump.join(5)
    return {
        "outcome": outcome, "exit": code,
        "head": bytes(log.head).decode("utf-8", "replace"),
        "tail": bytes(log.tail).decode("utf-8", "replace"),
        "cut": log.cut,
    }


def main():
    raw = open(0, "rb", buffering=0)
    line = b""
    while not line.endswith(b"\n"):
        byte = raw.read(1)
        if not byte:
            break
        line += byte
    try:
        cfg = json.loads(line.decode("utf-8"))
        result = execute(cfg, raw, 0)
    except Env as err:
        result = {"outcome": "env", "reason": str(err)}
    except Exception as err:
        result = {"outcome": "env", "reason": "executor error: %r" % (err,)}
    sys.stdout.write(json.dumps(result) + "\n")
    sys.stdout.flush()
    os._exit(0)


main()
'''

EXECUTOR_SOURCE = _EXECUTOR_HEAD + "\n\n" + inspect.getsource(bwrap_args) + _EXECUTOR_BODY
