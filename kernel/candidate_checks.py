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


# 远程检查的那头：执行程序（ADR-0030 第 5 节）。只用标准库，Python 3.10 能跑，将来经 python3 -I -c 起。
# 标准输入：一行 JSON 配置，接着 tar_size 字节的 tar，此后每 20 秒一个字节。标准输出：一行 JSON 结果。
EXECUTOR_SOURCE = r'''
import fcntl, io, json, os, posixpath, shutil, signal, stat, subprocess, sys, tarfile, tempfile, threading, time

HEAD, TAIL = 16 * 1024, 48 * 1024
MIB = 1024 * 1024


def force_rm(path):
    try:
        st = os.lstat(path)
    except OSError:
        return
    try:
        if stat.S_ISDIR(st.st_mode):
            os.chmod(path, 0o700)
            for name in os.listdir(path):
                force_rm(os.path.join(path, name))
            os.rmdir(path)
        else:
            os.unlink(path)
    except Exception:
        pass


def tree_bytes(path):
    total = 0
    stack = [path]
    while stack:
        try:
            with os.scandir(stack.pop()) as it:
                for e in it:
                    st = e.stat(follow_symlinks=False)
                    total += st.st_blocks * 512
                    if e.is_dir(follow_symlinks=False):
                        stack.append(e.path)
        except OSError:
            pass
    return total


def check_root(root):
    if not os.path.isabs(root):
        return "root is not absolute"
    if not os.path.lexists(root):
        os.makedirs(root, mode=0o700)
    st = os.lstat(root)
    if stat.S_ISLNK(st.st_mode) or not stat.S_ISDIR(st.st_mode):
        return "root is a link or not a directory"
    if os.path.realpath(root) != root:
        return "root is not its own real path"
    if st.st_uid != os.getuid():
        return "root belongs to someone else"
    if stat.S_IMODE(st.st_mode) != 0o700:
        return "root mode is not 700"
    return ""


def unpack(data, rc, tree_mb):
    tf = tarfile.open(fileobj=io.BytesIO(data))
    members = tf.getmembers()
    total = sum(m.size for m in members if m.isreg())
    if total > tree_mb * MIB:
        return "tree too big"
    seen = set()
    links = set()
    for m in members:
        name = posixpath.normpath(m.name)
        parts = name.split("/")
        if name.startswith("/") or ".." in parts:
            return "bad path: " + m.name
        if not (m.isreg() or m.isdir() or m.issym()):
            return "bad member type: " + m.name
        if name == "." or name in seen:
            if name == "." and m.isdir():
                continue
            return "duplicate or bad name: " + m.name
        seen.add(name)
        if any("/".join(parts[:i]) in links for i in range(1, len(parts))):
            return "member under a link: " + m.name
        target = os.path.join(rc, name)
        if m.isdir():
            os.makedirs(target, exist_ok=True)
            os.chmod(target, (m.mode & 0o755) | 0o700)
        elif m.issym():
            os.makedirs(os.path.dirname(target), exist_ok=True)
            os.symlink(m.linkname, target)
            links.add(name)
        else:
            os.makedirs(os.path.dirname(target), exist_ok=True)
            fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, (m.mode & 0o755) | 0o600)
            with os.fdopen(fd, "wb") as out:
                shutil.copyfileobj(tf.extractfile(m), out)
    return ""


def bwrap_args(cmd, rc, read=()):
    args = ["bwrap", "--unshare-all", "--die-with-parent", "--new-session", "--proc", "/proc", "--dev", "/dev"]
    args += ["--tmpfs", "/tmp"]
    for d in ("/usr", "/bin", "/sbin", "/lib", "/lib64", "/etc"):
        args += ["--ro-bind-try", d, d]
    for d in read:
        args += ["--ro-bind", d, d]
    args += ["--bind", rc, rc, "--chdir", rc, "--clearenv"]
    env = (("PATH", "/usr/local/bin:/usr/bin:/bin"), ("HOME", rc), ("TMPDIR", "/tmp"), ("LANG", "C.UTF-8"))
    for k, v in env:
        args += ["--setenv", k, v]
    return args + ["--"] + list(cmd)


def read_log(f):
    size = f.seek(0, 2)
    f.seek(0)
    head = f.read(HEAD)
    cut = max(0, size - HEAD - TAIL)
    if size > HEAD:
        f.seek(max(HEAD, size - TAIL))
        tail = f.read()
    else:
        tail = b""
    return head.decode("utf-8", "replace"), tail.decode("utf-8", "replace"), cut


def execute(cfg, inp, rc):
    data_len = cfg["tar_size"]
    if data_len > cfg["tree_mb"] * MIB * 2 + MIB:
        return {"outcome": "bad_tar", "detail": "tar too big"}
    data = inp.read(data_len)
    if len(data) < data_len:
        return {"outcome": "stdin_closed", "detail": "short tar"}
    try:
        problem = unpack(data, rc, cfg["tree_mb"])
    except Exception as e:
        problem = "unpack failed: %s" % e
    if problem:
        return {"outcome": "bad_tar", "detail": problem}
    state = {"last": time.monotonic(), "eof": False}

    def watch():
        while True:
            if not inp.read(1):
                state["eof"] = True
                return
            state["last"] = time.monotonic()

    threading.Thread(target=watch, daemon=True).start()
    log = tempfile.TemporaryFile()
    argv = bwrap_args(cfg["cmd"], rc, cfg.get("read", ()))
    argv[0] = cfg["bwrap"]
    proc = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
    start = last_disk = time.monotonic()
    outcome = ""
    while not outcome:
        now = time.monotonic()
        if proc.poll() is not None:
            outcome = "pass" if proc.returncode == 0 else "fail"
        elif state["eof"]:
            outcome = "stdin_closed"
        elif now - state["last"] > cfg.get("stall", 60):
            outcome = "stalled"
        elif now - start > cfg["timeout"]:
            outcome = "timeout"
        elif now - last_disk >= 0.5:
            last_disk = now
            if tree_bytes(rc) > cfg["disk_mb"] * MIB:
                outcome = "disk"
        if not outcome:
            time.sleep(0.05)
    if proc.poll() is None:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except OSError:
            pass
        proc.wait()
    head, tail, cut = read_log(log)
    return {"outcome": outcome, "exit": proc.returncode, "log_head": head, "log_tail": tail, "truncated": cut}


def run(cfg, inp):
    root = cfg["root"]
    problem = check_root(root)
    if problem:
        return {"outcome": "env", "detail": problem}
    if not shutil.which("bwrap"):
        return {"outcome": "env", "detail": "no bwrap"}
    cfg["bwrap"] = shutil.which("bwrap")
    lock = open(os.path.join(root, ".lock"), "w")
    rc = None
    try:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            return {"outcome": "env", "detail": "root is locked by another run"}
        for name in os.listdir(root):
            if name.startswith("rc-"):
                force_rm(os.path.join(root, name))
        if shutil.disk_usage(root).free < cfg["disk_mb"] * MIB:
            return {"outcome": "env", "detail": "not enough free space"}
        rc = tempfile.mkdtemp(prefix="rc-", dir=root)
        res = execute(cfg, inp, rc)
        force_rm(rc)
        if os.path.lexists(rc):
            res["cleanup_error"] = "could not remove " + rc
        return res
    finally:
        if rc:
            force_rm(rc)
        lock.close()


def main():
    inp = sys.stdin.buffer
    cfg = json.loads(inp.readline())
    try:
        res = run(cfg, inp)
    except Exception as e:
        res = {"outcome": "env", "detail": "executor error: %s" % e}
    sys.stdout.write(json.dumps(res) + "\n")
    sys.stdout.flush()
    os._exit(0)


main()
'''


def bwrap_args(cmd, rc, read=()):
    """拼 bwrap 参数的纯函数，不碰系统。与 EXECUTOR_SOURCE 里的同名函数是同一份逻辑。"""
    scope: dict = {}
    source = EXECUTOR_SOURCE.rsplit("\nmain()", 1)[0]
    exec(compile(source, "executor", "exec"), scope)  # noqa: S102 只定义函数，不执行 main
    return scope["bwrap_args"](cmd, rc, read)
