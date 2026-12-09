"""看护程序的判断（ADR-0023 第 6 条）。纯函数：不读文件、不动进程，那些在 __main__.py。

看护程序不属于任何一份 Kernel：只用 Python 标准库，不导入 kernel。它装在 <主目录>/kernel/guard/，
由系统的定时任务每分钟运行一次 `tick`，只由人或 SIA 之外的会话安装和更新。

它管四件事：
- 试用期：当前那份 Kernel 换了，新的那份进入试用期；
- “最近一份过了试用期的”（good）：自动回退只回它，不回“上一份”；
- 试用期里出事（换过去派活进程没起来、心跳断了、头几次 Run 全失败）：回到 good、重启派活、告诉人；
- 不经任何 Kernel 代码的停机：按进程号直接结束这个主目录的派活、总控和智能体。
"""

from __future__ import annotations

import re
from datetime import datetime

DEFAULTS = {
    "grace_seconds": 180,            # 派活进程换成新 Kernel 之后，多久没起来算出事
    "heartbeat_stale_seconds": 600,  # 心跳多久没更新算出事（有心跳文件才看）
    "fail_runs": 3,                  # 试用期里头几次结束的 Run 全失败、一次没成：算出事
    "pass_runs": 5,                  # 成功这么多次 Run，过试用期
    "pass_seconds": 24 * 3600,       # 或者过了这么久、且至少成功过一次
}

ENDED_OK, ENDED_BAD = "succeeded", "failed"


def new_state() -> dict:
    return {"seen": None, "good": None, "probation": None, "tripped": None}


def _log(text: str) -> dict:
    return {"do": "log", "text": text}


def tick(state: dict, obs: dict, now: float, cfg: dict = DEFAULTS) -> tuple[dict, list[dict]]:
    """看一眼。返回（新的状态, 要做的事）。要做的事按顺序做：
    log / rollback（from、to、why）/ restart_dispatcher（kernel）/ alert（text）。

    obs：current（当前那份 Kernel 的编号，没用 Kernel 存储时是 None）、stored（存储里有哪些）、
    dispatcher_alive、reexec_pending_age（派活进程换成当前这份之后还没报到，过了几秒；否则 None）、
    heartbeat_age（心跳文件多久没更新；没有心跳文件是 None）、runs（number、kernel、status、phase）。"""
    state = {**new_state(), **state}
    current = obs.get("current")
    if not current:
        return state, []
    actions: list[dict] = []
    last_number = max((r["number"] for r in obs["runs"]), default=0)
    if state["good"] is None and state["probation"] is None:
        state.update(seen=current, good=current)
        return state, [_log(f"第一次看：把正在运行的 {current} 记成“最近一份好的”")]
    if current != state["seen"]:
        state["seen"] = current
        if current == state["good"]:
            state["probation"] = None
            return state, [_log(f"当前又是 {current}（最近一份好的），试用期结束")]
        state["probation"] = {"kernel": current, "fallback": state["good"], "since": now, "after": last_number}
        actions.append(_log(f"换上了 {current}，进入试用期；出事就回到 {state['good']}"))
    if not state["probation"] or state["probation"]["kernel"] != current:
        return state, actions
    p = state["probation"] = dict(state["probation"])  # 不改调用方手里的那份
    mine = [r for r in obs["runs"] if r.get("kernel") == current and r["number"] > p["after"]]
    ok = sum(1 for r in mine if r["status"] == ENDED_OK and r.get("phase") == "done")
    bad = sum(1 for r in mine if r["status"] == ENDED_BAD)
    why = _trouble(obs, ok, bad, cfg)
    if why:
        if p.get("alerted"):
            return state, actions
        fallback = p["fallback"]
        if not fallback or fallback not in obs["stored"]:
            p["alerted"] = True
            return state, actions + [{"do": "alert", "text": (
                f"试用期里的 Kernel {current} 出事了：{why}。但回不去：没有记下“最近一份好的”，"
                f"或者它（{fallback}）已经不在 Kernel 存储里。请人来处理（`sia switch-kernel --back` 或指定版本）。")}]
        restart = bool(obs["dispatcher_alive"] or obs.get("reexec_pending_age") is not None
                       or obs.get("heartbeat_age") is not None)
        actions.append({"do": "rollback", "from": current, "to": fallback, "why": why})
        if restart:
            actions.append({"do": "restart_dispatcher", "kernel": fallback})
        actions.append({"do": "alert", "text": (
            f"试用期里的 Kernel {current} 出事了：{why}。看护程序已经把当前那份指回 {fallback}"
            + ("，并从它重新启动了派活" if restart else "（派活本来就没在跑，没有启动）")
            + f"。{current} 开工的 Run 没有动；请人看一下它为什么坏，再决定要不要撤掉那次合并。")})
        state.update(seen=fallback, probation=None, tripped={"kernel": current, "at": now, "why": why})
        return state, actions
    elapsed = now - p["since"]
    if ok >= cfg["pass_runs"] or (elapsed >= cfg["pass_seconds"] and ok >= 1):
        state.update(good=current, probation=None)
        actions.append(_log(f"{current} 过了试用期（成功 {ok} 次 Run，{int(elapsed)} 秒），记成“最近一份好的”"))
    return state, actions


def _trouble(obs: dict, ok: int, bad: int, cfg: dict) -> str:
    pending = obs.get("reexec_pending_age")
    if pending is not None and pending >= cfg["grace_seconds"] and not obs["dispatcher_alive"]:
        return f"派活进程换成它之后 {int(pending)} 秒了还没有起来"
    beat = obs.get("heartbeat_age")
    if beat is not None and beat >= cfg["heartbeat_stale_seconds"]:
        return f"派活进程的心跳 {int(beat)} 秒没有更新（" + ("进程还在，像是卡住了" if obs["dispatcher_alive"] else "进程没了") + "）"
    if ok == 0 and bad >= cfg["fail_runs"]:
        return f"它开工的头 {bad} 次 Run 全部失败，一次都没成"
    return ""


def _ts(text) -> float:
    try:
        return datetime.fromisoformat(str(text)).timestamp()
    except ValueError:
        return 0.0


def reexec_pending_age(events: list[dict], kernel: str, now: float) -> float | None:
    """派活进程换成 kernel（dispatcher_reexec）之后，还没有报到（serve_started）：过了几秒。否则 None。"""
    last = None
    for i, e in enumerate(events):
        if e.get("event") == "dispatcher_reexec":
            last = i if e.get("kernel") == kernel else None
    if last is None or any(e.get("event") == "serve_started" for e in events[last + 1:]):
        return None
    return now - _ts(events[last].get("time"))


def parse_ps(lines: list[str]) -> list[tuple[int, str]]:
    """`ps -axo pid=,command=` 的输出：[(进程号, 命令行)]。"""
    out = []
    for line in lines:
        m = re.match(r"\s*(\d+)\s+(.*)", line)
        if m:
            out.append((int(m.group(1)), m.group(2)))
    return out


def _of_home(command: str, home: str) -> bool:
    """命令行里有没有这个主目录（它自己，或它下面的路径）。/h 不算 /h2。"""
    return re.search(re.escape(home) + r"(?![\w.-])", command) is not None


def _is_guard(command: str) -> bool:
    return re.search(r"/guard(/__main__\.py)?\s", command + " ") is not None


def dispatcher_pids(rows: list[tuple[int, str]], home: str, self_pid: int) -> list[int]:
    return sorted(pid for pid, cmd in rows if pid != self_pid and not _is_guard(cmd) and _of_home(cmd, home)
                  and "bin/sia" in cmd and re.search(r"\sserve(\s|$)", cmd))


def stop_targets(attempts: list[dict], rows: list[tuple[int, str]], home: str, self_pid: int) -> dict:
    """硬停机要结束谁：{"pids": […], "pgids": […]}。

    只认命令行里带这个主目录的进程（派活、总控的命令行都带；智能体的沙箱规则里有它的工作目录）：
    状态文件里记的进程号可能已经被别的程序占用，命令行对不上的不动。看护程序自己不动。"""
    mine = {pid for pid, cmd in rows if pid != self_pid and not _is_guard(cmd) and _of_home(cmd, home)}
    pids = {pid for pid, cmd in rows if pid in mine and "bin/sia" in cmd}
    pgids = set()
    for a in attempts:
        if a.get("status") != "running":
            continue
        for key in ("supervisor_pid", "starter_pid"):
            if a.get(key) in mine:
                pids.add(a[key])
        if a.get("agent_pgid") in mine:
            pgids.add(a["agent_pgid"])
    return {"pids": sorted(pids), "pgids": sorted(pgids - pids)}
