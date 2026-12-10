"""看护程序的薄壳（ADR-0023 第 6 条）：读主目录里的文件、动进程。判断都在 logic.py。

    python3 <这个目录> tick    --home <SIA 主目录>   看一眼，该回退就回退（定时任务每分钟运行）
    python3 <这个目录> stop    --home <SIA 主目录>   硬停机：不经任何 Kernel 代码，直接结束这个主目录的全部进程，
                                                     并留下“已停”标记：有它在，看护不回退、不重启任何东西
    python3 <这个目录> resume  --home <SIA 主目录>   撤掉“已停”标记，恢复看护（只有人运行这条命令才撤）
                                                     停过之后（`stop` 或 `sia stop`），看护不再自动回退，要人运行它才恢复
    python3 <这个目录> status  --home <SIA 主目录>   看护程序现在记着什么、看到什么
    python3 <这个目录> install --home <SIA 主目录>   把自己复制到 <主目录>/kernel/guard/（人或外部会话运行）
    python3 <这个目录> launchd --home <SIA 主目录>   打印定时任务的配置（只打印，不安装）

装了看护程序之后，紧急停止只有 `stop` 这一种办法。试用期里自己动手 `kill -9` 派活进程，看护会当成新 Kernel
崩了：退回、并重新启动派活。（`sia stop` 也会留下同一个“已停”标记。）

只用 Python 标准库，不导入 kernel：哪一份 Kernel 坏了它都照样能跑。
它读写的 Kernel 文件只有这几个（格式变了要同步改这里，见 ADR-0023 的接入清单）：
  kernel/kernels/current.json（读、回退时写）、kernel/kernels.lock（回退时占）、kernel/supervisor.lock（只探）、
  kernel/state/attempts/*.json（读）、kernel/state/keeper.json（硬停机时读：看护 Agent 正在跑的一轮）、
  kernel/records/events.jsonl（读尾部、追加一条）、
  kernel/state/dispatcher-heartbeat（读修改时间；派活循环还没写它，没有这个文件就不看心跳）。
"""

from __future__ import annotations

import argparse
import fcntl
import json
import os
import shutil
import signal
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import logic  # noqa: E402  （同目录的 logic.py；装到主目录后也这样找）

EVENTS_TAIL_BYTES = 512 * 1024
TERM_WAIT_SECONDS = 5
PROGRAM_FILES = ("__init__.py", "__main__.py", "logic.py")


class Paths:
    def __init__(self, home: Path) -> None:
        self.home = Path(os.path.realpath(home))
        k = self.home / "kernel"
        self.kernel = k
        self.store = k / "kernels"
        self.current = self.store / "current.json"
        self.switch_lock = k / "kernels.lock"
        self.run_lock = k / "supervisor.lock"
        self.attempts = k / "state" / "attempts"
        self.events = k / "records" / "events.jsonl"
        self.heartbeat = k / "state" / "dispatcher-heartbeat"
        self.keeper = k / "state" / "keeper.json"  # 看护 Agent（ADR-0026）正在跑的一轮记在这里，不在尝试里
        self.dir = k / "guard"
        self.state = self.dir / "state.json"
        self.config = self.dir / "config.json"
        self.alert = self.dir / "ALERT.md"
        self.log = self.dir / "guard.log"
        self.own_lock = self.dir / "guard.lock"
        self.dispatcher_log = self.dir / "dispatcher.log"
        self.stopped = self.dir / "stopped"  # 硬停机留下的标记：有它在，看护不回退、不重启任何东西


def _json(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def _write(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(f".{os.getpid()}.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(path)


def _now_text() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _say(p: Paths, text: str) -> None:
    print(text, flush=True)
    p.dir.mkdir(parents=True, exist_ok=True)
    with open(p.log, "a", encoding="utf-8") as f:
        f.write(f"{_now_text()} {text}\n")


def _lock_held(path: Path) -> bool:
    if not path.exists():
        return False
    with open(path, "a") as probe:
        try:
            fcntl.flock(probe, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return True
        fcntl.flock(probe, fcntl.LOCK_UN)
    return False


def _ps() -> list[tuple[int, str]]:
    r = subprocess.run(["/bin/ps", "-axo", "pid=,command="], capture_output=True, text=True)
    return logic.parse_ps(r.stdout.splitlines())


def _pgids() -> dict[int, int]:
    r = subprocess.run(["/bin/ps", "-axo", "pid=,pgid="], capture_output=True, text=True)
    return logic.parse_pgids(r.stdout.splitlines())


def _attempts(p: Paths) -> list[dict]:
    out = []
    for f in sorted(p.attempts.glob("*.json")) if p.attempts.is_dir() else []:
        a = _json(f, None)
        if isinstance(a, dict) and isinstance(a.get("number"), int) and isinstance(a.get("status"), str):
            out.append(a)
    return out


def _keeper_round(p: Paths) -> list[dict]:
    """看护 Agent 正在跑的一轮，写成和尝试一样的样子，硬停机时一起结束。它是另开的内核进程，命令行里没有
    bin/sia，也不进尝试记录：不单独认，硬停机之后它和它的实例还活着。认谁、动不动，仍由 stop_targets 按命令行定。"""
    st = _json(p.keeper, None)
    r = st.get("running") if isinstance(st, dict) else None
    if not isinstance(r, dict):
        return []

    def number(v):
        return v if isinstance(v, int) and not isinstance(v, bool) else None
    return [{"status": "running", "supervisor_pid": number(r.get("pid")), "agent_pgid": number(r.get("agent_pgid"))}]


def _events_tail(p: Paths) -> list[dict]:
    try:
        with open(p.events, "rb") as f:
            f.seek(0, os.SEEK_END)
            f.seek(max(0, f.tell() - EVENTS_TAIL_BYTES))
            lines = f.read().decode("utf-8", errors="replace").splitlines()
    except OSError:
        return []
    out = []
    for line in lines:
        try:
            e = json.loads(line)
        except ValueError:
            continue  # 从半行开始读的第一行，或写坏的一行
        if isinstance(e, dict):
            out.append(e)
    return out


def observe(p: Paths, now: float) -> dict:
    cur = _json(p.current, {})
    current = cur.get("current") if isinstance(cur, dict) else None
    stored = sorted(d.name for d in p.store.iterdir() if (d / "bin" / "sia").is_file()) if p.store.is_dir() else []
    alive = _lock_held(p.run_lock) or bool(logic.dispatcher_pids(_ps(), str(p.home), os.getpid()))
    try:
        beat = now - p.heartbeat.stat().st_mtime
    except OSError:
        beat = None
    return {"current": current if isinstance(current, str) else None, "stored": stored, "dispatcher_alive": alive,
            "reexec_pending_age": logic.reexec_pending_age(_events_tail(p), current, now) if current else None,
            "heartbeat_age": beat, "stopped": p.stopped.exists(),
            "runs": [{"number": a["number"], "kernel": a.get("kernel"), "status": a["status"], "phase": a.get("phase")}
                     for a in _attempts(p)]}


def _config(p: Paths) -> dict:
    """阈值：默认值，加上 <主目录>/kernel/guard/config.json 里写的（只认大于 0 的数字）。"""
    raw = _json(p.config, {})
    cfg = dict(logic.DEFAULTS)
    for key in cfg:
        v = raw.get(key) if isinstance(raw, dict) else None
        if isinstance(v, (int, float)) and not isinstance(v, bool) and v > 0:
            cfg[key] = v
    return cfg


# ---------------------------------------------------------------- 动手的部分

def apply_rollback(p: Paths, action: dict) -> bool:
    """把当前那份指回 action["to"]。占着换 Kernel 的锁做；当前那份已经不是 action["from"]（有人刚换过）就不动。"""
    p.switch_lock.parent.mkdir(parents=True, exist_ok=True)
    with open(p.switch_lock, "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        st = _json(p.current, None)
        if not isinstance(st, dict) or st.get("current") != action["from"]:
            return False
        st.update(current=action["to"], previous=action["from"], pending=None, switched_at=time.time(),
                  guard={"rolled_back_from": action["from"], "why": action["why"], "at": _now_text()})
        _write(p.current, st)
    line = {"time": _now_text(), "event": "guard_rolled_back", "attempt": None, "kernel": action["to"],
            "previous": action["from"], "reason": action["why"]}
    p.events.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(p.events, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o644)
    try:
        os.write(fd, (json.dumps(line, ensure_ascii=False) + "\n").encode())
    finally:
        os.close(fd)
    return True


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    try:  # 已经退出、还没被父进程收走的不算活着
        return os.waitpid(pid, os.WNOHANG) == (0, 0)
    except ChildProcessError:
        r = subprocess.run(["/bin/ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True)
        return bool(r.stdout.strip()) and not r.stdout.strip().startswith("Z")


def end_processes(pids: list[int], pgids: list[int]) -> None:
    """先客气地请它们结束，等几秒，还在的直接结束。"""
    def send(sig) -> None:
        for g in pgids:
            try:
                os.killpg(g, sig)
            except (ProcessLookupError, PermissionError):
                pass
        for pid in pids:
            try:
                os.kill(pid, sig)
            except (ProcessLookupError, PermissionError):
                pass
    send(signal.SIGTERM)
    deadline = time.monotonic() + TERM_WAIT_SECONDS
    while time.monotonic() < deadline and any(_alive(x) for x in (*pids, *pgids)):
        time.sleep(0.1)
    send(signal.SIGKILL)


def apply_restart(p: Paths, kernel: str) -> bool:
    """结束还在跑的派活进程（它跑的可能是坏的那份），从 kernel 那一份重新启动派活。正在做的 Run 不动：
    新的派活进程会接管它们。启动之后立刻再看一次“已停”标记：就在这一小段里有人停了机的话，
    把刚启动的结束掉，返回 False。"""
    end_processes(logic.dispatcher_pids(_ps(), str(p.home), os.getpid()), [])
    p.dir.mkdir(parents=True, exist_ok=True)
    with open(p.dispatcher_log, "a") as log:
        proc = subprocess.Popen([sys.executable, str(p.store / kernel / "bin" / "sia"), "--home", str(p.home), "serve"],
                                stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT, start_new_session=True,
                                cwd=str(p.home))
    if p.stopped.exists():
        end_processes([proc.pid], [proc.pid])
        try:
            proc.wait(timeout=TERM_WAIT_SECONDS + 5)
        except subprocess.TimeoutExpired:
            pass
        return False
    return True


def apply_alert(p: Paths, text: str) -> None:
    p.dir.mkdir(parents=True, exist_ok=True)
    with open(p.alert, "a", encoding="utf-8") as f:
        f.write(f"## {_now_text()}\n\n{text}\n\n")


# ---------------------------------------------------------------- 命令

def cmd_tick(p: Paths) -> int:
    p.dir.mkdir(parents=True, exist_ok=True)
    with open(p.own_lock, "a") as own:
        try:
            fcntl.flock(own, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return 0  # 上一次还没看完
        state = _json(p.state, None)
        now = time.time()
        if not isinstance(state, dict):
            if p.state.exists():  # 有文件但读不懂：留着给人看，告警；下面按“没有记录”处理（不认任何一份是好的，不退回）
                broken = p.state.with_name(f"state.json.broken-{int(now)}")
                os.replace(p.state, broken)
                text = f"看护程序的状态文件读不懂，已经挪到 {broken.name}。它记下的“最近一份好的”Kernel 不能用了。"
                apply_alert(p, text)
                _say(p, text)
            state = {}
        state, actions = logic.tick(state, observe(p, now), now, _config(p))
        # 按实际结果说话、按实际结果记：did_roll 是真的退回了没有，restarted 是派活真的启动了没有。
        go, did_roll, restarted = True, False, None
        for a in actions:
            if a["do"] == "log":
                _say(p, a["text"])
            elif not go:
                continue  # 没退回成（或者还没退回就看到有人停了机）：后面的都不做；下一次按新的情况重新判断
            elif a["do"] == "rollback":
                if p.stopped.exists():
                    # 动手之前再看一次“已停”标记：这次检查开始之后有人停了机（stop 等不到这把锁也照停）。
                    _say(p, "这次检查开始之后有人停了机（“已停”标记在）：不退回、不重启派活")
                    go = False
                    continue
                go = did_roll = apply_rollback(p, a)
                _say(p, f"回退：{a['from']} → {a['to']}（{a['why']}）" if go
                     else f"没有回退：当前那份已经不是 {a['from']}，有人刚换过")
            elif a["do"] == "restart_dispatcher":
                if p.stopped.exists():
                    restarted = False
                    _say(p, "已经退回了，但有人停了机（“已停”标记在）：不重启派活")
                else:
                    restarted = apply_restart(p, a["kernel"])
                    _say(p, f"从 {a['kernel']} 重新启动了派活" if restarted
                         else "刚把派活启动起来就看到“已停”标记（有人停了机）：把它结束了，不重启")
            elif a["do"] == "alert":
                text = a["if_not_restarted"] if restarted is False and a.get("if_not_restarted") else a["text"]
                apply_alert(p, text)
                _say(p, text)
        if go:
            if did_roll and restarted is False and isinstance(state.get("tripped"), dict):
                state["tripped"] = {**state["tripped"], "restarted": False}  # 退回是真的，重启没有发生
            _write(p.state, state)
    return 0


STOP_LOCK_WAIT_SECONDS = 10


def cmd_stop(p: Paths) -> int:
    # 顺序：先留“已停”标记（之后的检查看到它就什么都不做；写不成也照停）→ 等看护自己的锁，最多约 10 秒
    # （让正在进行的那一次检查做完；等不到也照停，紧急停止不能卡在一把锁上）→ 结束进程、确认都没了 → 最后才拿掉心跳文件。
    marked = True
    try:
        p.dir.mkdir(parents=True, exist_ok=True)
        _write(p.stopped, {"at": _now_text(), "by": "guard stop"})
    except OSError:
        marked = False
    own = locked = None
    try:
        own = open(p.own_lock, "a")
        deadline = time.monotonic() + STOP_LOCK_WAIT_SECONDS
        while True:
            try:
                fcntl.flock(own, fcntl.LOCK_EX | fcntl.LOCK_NB)
                locked = True
                break
            except OSError:
                if time.monotonic() >= deadline:
                    break
                time.sleep(0.2)
    except OSError:
        pass
    try:
        t = logic.stop_targets(_attempts(p) + _keeper_round(p), _ps(), str(p.home), os.getpid(), _pgids())
        end_processes(t["pids"], t["pgids"])
        deadline = time.monotonic() + TERM_WAIT_SECONDS
        while time.monotonic() < deadline and any(_alive(x) for x in (*t["pids"], *t["pgids"])):
            time.sleep(0.1)
        p.heartbeat.unlink(missing_ok=True)
    finally:
        if own is not None:
            own.close()
    n = len(t["pids"]) + len(t["pgids"])
    text = (f"硬停机：结束了这个主目录的 {n} 个进程或进程组（进程 {t['pids']}，智能体进程组 {t['pgids']}）。"
            "尝试的现场都在；下次运行 sia 的任何命令时，它们会被记成“已叫停”，可以续做。" if n
            else "硬停机：这个主目录没有在跑的进程。")
    text += ("留下了“已停”标记：看护程序从现在起不回退、不重启任何东西，直到有人运行 resume。" if marked
             else "注意：“已停”标记没写成，看护程序下一次检查可能把派活重新启动；请查 " + str(p.stopped) + "。")
    if not locked:
        text += "（没等到看护自己的锁，没有等正在进行的那一次检查做完就停了。）"
    try:
        _say(p, text)
    except OSError:
        print(text, flush=True)
    return 0


def cmd_resume(p: Paths) -> int:
    with open(p.own_lock, "a") as own:
        fcntl.flock(own, fcntl.LOCK_EX)
        was = p.stopped.exists()
        p.stopped.unlink(missing_ok=True)
    _say(p, "撤掉了“已停”标记，看护恢复。" if was else "本来就没有“已停”标记。")
    return 0


def cmd_status(p: Paths) -> int:
    if p.stopped.exists():
        print("已停：紧急停止留下的标记还在，看护程序现在不回退、不重启任何东西（撤掉用 resume）。")
    print(json.dumps({"state": _json(p.state, logic.new_state()), "now": observe(p, time.time()),
                      "config": _config(p)}, ensure_ascii=False, indent=1))
    return 0


def cmd_install(p: Paths) -> int:
    if HERE == p.dir:
        print("已经是装好的那一份。")
        return 0
    p.dir.mkdir(parents=True, exist_ok=True)
    for name in PROGRAM_FILES:
        shutil.copy2(HERE / name, p.dir / name)
    print(f"看护程序已复制到 {p.dir}。\n"
          f"还要做一步（这一步改系统设置，由人或外部会话做）：把 `{sys.executable} {p.dir} launchd --home {p.home}` "
          "打印的内容存成 ~/Library/LaunchAgents/ 下的 .plist 并加载，让它每分钟运行一次。")
    return 0


def cmd_launchd(p: Paths) -> int:
    label = "sia.guard." + "".join(c if c.isalnum() else "-" for c in str(p.home)).strip("-")
    args = [sys.executable, str(p.dir), "tick", "--home", str(p.home)]
    items = "\n".join(f"    <string>{a.replace('&', '&amp;').replace('<', '&lt;')}</string>" for a in args)
    print(f"""<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key>
  <string>{label}</string>
  <key>ProgramArguments</key>
  <array>
{items}
  </array>
  <key>StartInterval</key>
  <integer>60</integer>
  <key>RunAtLoad</key>
  <true/>
</dict>
</plist>""")
    return 0


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(prog="sia-guard", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=("tick", "stop", "resume", "status", "install", "launchd"))
    ap.add_argument("--home", required=True, help="SIA 主目录")
    args = ap.parse_args(argv)
    return globals()["cmd_" + args.cmd](Paths(Path(args.home)))


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
