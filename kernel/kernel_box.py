"""The outer sandbox an approved Kernel candidate's code runs in (protected Kernel, ADR-0023).

`box_env` and `box_command` build the box's environment and its sandbox profile (`bin/test --added` uses them
too). `_run` runs one check command and ends every process it left behind, found by the mark in their environment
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


def _read_only(tree: Path) -> None:
    """把一棵树改成只读（目录也是）：冻结的候选谁都不该再动，包括批准之后跑起来的候选代码。"""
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


def _remove(tree: Path) -> None:
    if os.path.isdir(tree) and not os.path.islink(tree):
        _writable(tree)
    shutil.rmtree(tree, ignore_errors=True)


def _copy(src: Path, dest: Path) -> None:
    """照抄一棵树，抄出来的那份可写（源是只读的冻结候选时也一样）。"""
    shutil.copytree(src, dest, symlinks=True, dirs_exist_ok=True, ignore=shutil.ignore_patterns(*kernel_line.ownership.NOISE))
    _writable(dest)


SANDBOX_EXEC = "/usr/bin/sandbox-exec"
PS = "/bin/ps"


def _check_env(scratch: Path) -> dict[str, str]:
    """批准之后的检查用的环境：从零写起，不带派活进程环境里的任何东西（凭据、令牌、代理都进不来）。
    主目录和临时目录是一次性的，检查完连同整个目录删掉。"""
    import sys
    home, tmp = scratch / "home", scratch / "tmp"
    home.mkdir(parents=True, exist_ok=True)
    tmp.mkdir(parents=True, exist_ok=True)
    return {"PATH": f"{Path(sys.executable).parent}:/usr/bin:/bin:/usr/sbin:/sbin", "HOME": str(home),
            "TMPDIR": str(tmp), "LANG": "en_US.UTF-8", "LC_ALL": "en_US.UTF-8"}


BOX_MARK = "SIA_KBOX"  # 外层沙箱里的进程环境里有它：bin/test --added 看到它才直接跑，否则先把自己放进沙箱


def box_env(box: Path) -> dict[str, str]:
    # LOGNAME：沙箱里查不了用户库，getpass.getuser() 没有它就报错，一大片现有的检查会因此在沙箱里跑不了
    return {**_check_env(box), BOX_MARK: "1", "LOGNAME": "sia-box"}


def box_command(home: Path | None, box: Path, argv: list[str]) -> list[str]:
    """在外层沙箱里运行 argv 的完整命令。home 是 SIA 主目录（不许读）；没有主目录（人手跑 bin/test --added）给 None。"""
    class _K:
        pass
    k = _K()
    k.home = home if home is not None else box
    return [SANDBOX_EXEC, "-p", _box_profile(k, box), *argv]


def _box_profile(k, box: Path) -> str:
    """外层沙箱（新加的测试在里面跑）。盒子是它自己的一次性目录，里面只有候选的一份拷贝：
    - 写：只许写盒子。旧 Kernel 和“现有的检查”用的那几份拷贝在别的目录，盒子写不到、也读不到；
    - 读：不许读用户的主目录、SIA 的主目录（Kernel 存储、凭据、别的 Run 的现场）、别处的临时目录；
    - 不许联网；不许找系统服务（launchd、钥匙串、剪贴板……一个都不放行）；不许发苹果事件、不许叫系统打开东西；
      信号只能发给同一个盒子里的进程。这几条和给实例用的沙箱是同一套（kernel/launcher.py），只是更紧。
    规则是“默认放行、逐条拒绝”，不是“默认拒绝”：Python 自己要读的系统位置太散，默认拒绝在这台系统上起不来。
    在盒子里起不了内层沙箱（macOS 不让嵌套），所以要起实例的检查不能在这里跑。

    没有拒的：fork、另起会话、执行程序。盒子里的检查命令可以放出不停换进程号的进程，清理追不上（_run）；
    那样的进程仍然受上面这些规则管着，但会一直活着、占处理器和内存。"""
    import pwd
    import sys
    q, real = launcher._q, lambda x: os.path.realpath(str(x))
    box_ = real(box)
    deny = sorted({*launcher.READ_DENY_ROOTS, real(pwd.getpwuid(os.getuid()).pw_dir), real(k.home)})
    python = sorted({real(x) for x in (sys.prefix, sys.base_prefix, sys.exec_prefix, Path(sys.executable).parent)})
    python = [x for x in python if any(x.startswith(d.rstrip("/") + "/") for d in deny)]  # 解释器装在被拒的根里才要放行
    meta = sorted({a for x in (box_, *python) for a in launcher._ancestors(Path(x))})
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
        "(deny appleevent-send)",
        "(deny lsopen)",
        "(deny mach-lookup)",
        "(deny signal)",
        "(allow signal (target same-sandbox))",
        "(deny network*)",
        "(deny system-socket)",
    ]) + "\n"


def _snapshot() -> list[tuple[int, int, str, int, str]]:
    """此刻的进程：（进程号, 父进程号, 开始时间, 进程组号, 命令行）。看不了就是空的。"""
    import subprocess
    try:
        out = subprocess.run([PS, "-axo", "pid=,ppid=,pgid=,lstart=,command="], capture_output=True, text=True,
                             timeout=20, env={"LC_ALL": "C", "PATH": "/usr/bin:/bin"}).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    rows = []
    for line in out.splitlines():
        cols = line.split(None, 8)  # 开始时间固定是五段：Thu Dec 10 10:00:00 2026
        if len(cols) >= 8 and cols[0].isdigit() and cols[1].isdigit() and cols[2].isdigit():
            rows.append((int(cols[0]), int(cols[1]), " ".join(cols[3:8]), int(cols[2]), cols[8] if len(cols) > 8 else ""))
    return rows


def _started(lstart: str) -> float:
    try:
        return time.mktime(time.strptime(lstart, "%a %b %d %H:%M:%S %Y"))
    except ValueError:
        return 0.0


def _adopt(known: dict[int, str], groups: set[int], rows: list, since: float) -> None:
    """从一张进程快照里认出“我们的”进程，记进 known（进程号 → 开始时间）。只认两种：
    - 父进程是我们的，而且父进程此刻还在、开始时间和记下的一样（进程号被别的进程用了就对不上，不认）；
    - 所在的进程组是我们的进程带头建的，而且它是在这条检查命令开始之后才启动的
      （父进程已经没了、被系统收养的，靠这个找回来）。
    命令行里写着什么不作数：用户自己的进程（比如 tail 一份日志）可能碰巧带着同一个路径。"""
    now = {pid: when for pid, _, when, _, _ in rows}
    alive = {pgid for _, _, _, pgid, _ in rows}
    for gone in [g for g in groups if g not in alive or (g in now and now[g] != known.get(g))]:
        # 丢掉一个组，两种情况：没有任何进程还带着这个组号了；或者带头的那个号此刻是另一个进程
        # （开始时间对不上：组号被不相干的进程拿去用了）。带头的先退出、组里还有孤儿的，组留着，靠组号认孤儿。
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
                known[pid] = when  # 这个号此刻不在 known 里才走到这儿（上面 continue 了）：不会改掉已经记下的
                grew = True
    for pid, _, when, pgid, _ in rows:
        if known.get(pid) == when and pgid == pid and pid != os.getpgrp():
            groups.add(pid)  # 我们的进程自己带头建的组（另起会话、另起进程组）


MARK = "SIA_KCHECK"  # 检查命令环境里的一次性记号：子孙进程默认都带着它


def _tagged_rows(lines: list[str], token: str, argv_len: dict[int, int] | None = None) -> dict[int, str]:
    """`ps -E` 的输出里，环境带着这次记号的进程：{进程号: 开始时间}。记号必须是单独的一个词，
    而且出现在命令行参数之后（ps 把环境接在参数后面）：参数里碰巧写着它的不算。"""
    want, out = f"{MARK}={token}", {}
    for line in lines:
        cols = line.split()
        if len(cols) < 7 or not cols[0].isdigit():
            continue
        pid = int(cols[0])
        if want not in cols[6 + (argv_len or {}).get(pid, 0):]:
            continue  # 只出现在命令行参数里：不是环境
        out[pid] = " ".join(cols[1:6])
    return out


def _tagged(token: str) -> dict[int, str]:
    """此刻环境里带着这次记号的进程。两次 fork、另起会话、父进程已经退出的，父子和进程组都认不到，靠这个认。"""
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
    """把认出来的进程记进 known。一个进程号的开始时间只记一次，之后一直拿它核对：
    那个进程没了、号被别的进程占了，开始时间对不上，就不会被当成原来那个。"""
    for pid, when in found.items():
        known.setdefault(pid, when)


def _sweep(known: dict[int, str], skip: int | None = None) -> int:
    """结束记下的所有进程：进程号和开始时间都还对得上才动手。返回结束了几个。"""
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
    lib.proc_listallpids  # 没有这个函数（不是 macOS）就在这里出错，调用方退回用 ps
    return lib


def _all_pids(lib) -> list[int]:
    import ctypes
    n = lib.proc_listallpids(None, 0)
    buf = (ctypes.c_int * (max(n, 0) + 256))()
    n = lib.proc_listallpids(buf, ctypes.sizeof(buf))
    return [pid for pid in buf[:max(n, 0)] if pid > 0]


def _carries(lib, pid: int, buf, want: bytes) -> bool:
    """这个进程带不带记号 want（b"SIA_KCHECK=…"）。直接问系统（sysctl KERN_PROCARGS2），不起 ps：一次几十微秒。
    系统给的是一整块：参数个数、可执行文件路径、填充、各个参数、各个环境变量，都用 NUL 隔开。
    这里**不去分哪段是参数、哪段是环境**（空串参数和填充分不清，分错一项就会漏掉记号——第七轮审查）：
    整块里有一项正好等于记号就算。记号是每次随机的 32 位十六进制，只有这条检查命令的子孙知道，
    所以“参数里写着它”的也只会是它们自己。读不了（进程没了、不是我们的）算不带。

    **看不见的一类（实测，2026-12-10）：系统自带的程序。** 进程跑的是苹果签名的程序（/bin/sh、/bin/sleep，
    连它们的拷贝也是）时，系统不把环境给出来，这里和 `ps -E` 都看不到记号。带着记号的进程只要换成这样的
    程序（exec），记号这条路就认不到它了；它还在父子、进程组的认法里，两次 fork 之后就都认不到。"""
    import ctypes
    size = ctypes.c_size_t(len(buf))
    if lib.sysctl((ctypes.c_int * 3)(1, 49, pid), 3, buf, ctypes.byref(size), None, 0) != 0 or size.value < 4:
        return False
    return want in buf.raw[4:size.value].split(b"\0")


def _watch_marked(token: str, seconds: float) -> set[int] | None:
    """清理之后的“事后发现”：在 seconds 这段时间里不停地直接看进程表，带着这次记号的进程，
    看到一个记一个、当场结束一个。返回看到过的进程号；这台系统上做不了（不是 macOS）返回 None。
    每一轮都把所有进程重新读一遍，不记“看过、没记号”的：同一个进程号可能换了程序（exec 会换环境），
    也可能已经是另一个进程。
    比 ps 快得多（ps 看一遍几十毫秒，每几十毫秒就换一个进程号的，ps 根本看不见——实测）。
    仍然不是保证：把环境清空的看不见；每次都恰好躲在两次看之间的也看不见。"""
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


LOOK_SECONDS = 1.0        # 多久看一次进程表。看得再勤也追不上不停 fork 的进程（实测），所以不靠勤
AFTER_WATCH_SECONDS = 1.0  # 清理之后再盯多久，找带着记号还活着的
AFTER_LOOKS = 3            # 直接看进程表做不了（不是 macOS）时退回用 ps：看几次
AFTER_LOOK_SECONDS = 0.3   # 每次隔多久


def _run(k, argv: list[str], cwd: Path, log: Path, timeout: float, time_left,
         env: dict[str, str]) -> tuple[str, int, int]:
    """跑一条检查命令，输出写进 log。返回（结局, 退出码, 清理之后还看到几个带记号的进程活着）；
    结局：finished / timeout / stopped / time_limit。叫停（`sia stop`）和每 Run 的时长上限照常管着它。

    结束时清理它放出来的进程。**这是尽力而为，不是保证**，认的办法有三种：
    - 父子：父进程是我们的、而且此刻还在（每秒看一次进程表）；
    - 进程组：我们的进程带头建的组里、这条命令开始之后启动的；
    - 记号：环境里带着这次的一次性记号（MARK）的。
    **清不掉的**：任何重新 fork 得比“看一次进程表再动手”更快的进程（睡几毫秒、fork、父退出、子另起会话，
    如此不停），不需要清空环境——我们记下的进程号，等到动手时已经不是它了。把环境清空的，连看都看不见。
    所以清理之后再盯一秒（_watch_marked，直接看进程表）：带着记号还活着的，看到就结束，并数出来交给调用方——
    看到过就算“没清干净”，那次检查算没过、候选不换上。
    这只是把“悄悄留下”变成“多半会被看见”：清空了环境的，仍然看不见、也清不掉。
    留下的进程被什么关着，见 _box_profile 和 ADR-0023 剩余风险 19。"""
    import secrets
    import subprocess
    known: dict[int, str] = {}
    groups: set[int] = set()
    since = time.time() - 2  # 开始时间只精确到秒
    token = secrets.token_hex(16)

    def tagged() -> dict[int, str]:
        return {pid: when for pid, when in _tagged(token).items() if _started(when) >= since}

    def look() -> None:
        rows = _snapshot()
        if proc.pid not in known:  # 只记一次：它结束以后，占着同一个号的别的进程不是它
            _remember(known, {pid: when for pid, _, when, _, _ in rows if pid == proc.pid})
            groups.add(proc.pid)  # start_new_session：它自己带头的组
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
                if k._stop_requested():
                    kind = "stopped"
                elif time_left() <= 0:
                    kind = "time_limit"
                elif time.monotonic() >= deadline:
                    kind = "timeout"
                if kind != "finished":
                    break
                time.sleep(0.1)
        finally:
            look()
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                pass
            proc.wait()
            for _ in range(3):  # 进程组没了之后再看：刚被系统收养的、杀的时候刚生出来的，也认回来
                look()
                if not _sweep(known, skip=proc.pid):
                    break
            watched = _watch_marked(token, AFTER_WATCH_SECONDS)  # 事后发现：带着记号还活着的
            if watched is not None:
                left |= watched
            else:
                for _ in range(AFTER_LOOKS):  # 退回用 ps：几次看到的合在一起
                    time.sleep(AFTER_LOOK_SECONDS)
                    alive = tagged()
                    left |= set(alive)
                    _remember(known, alive)
                    _sweep(known, skip=proc.pid)  # 看到了就再试着结束一次；结束不掉也已经记下了
    return kind, proc.returncode, len(left)
