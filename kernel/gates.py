"""派活闸（ADR-0021）：无人值守时只在真出问题时暂停派新活，从不打断正在做的 Run。

按程序（一条 Line 一家程序：Claude Code、Codex）分开，一家停了不影响另一家。两道闸：

- 连续没做成（kind "failures"）：这一家最近结束的 N 次 Run（内核配置 pause_after_failures，默认 5）
  全都没做成（失败，含候选被拒绝）。决定方放弃的、做成但没有候选要换上的不算，也不打断计数。
  Nor does a Kernel Line Run whose candidate the approver or the static gate refused (#780).
  等决定方 `sia unpause` 恢复；恢复之后从头数。
- 套餐撞限（kind "quota"）：调用返回额度用尽 / 限速。那次 Run 按叫停处理（kernel.supervisor），
  这一家到重置时间（不知道就十五分钟后）自动恢复，因撞限停下的 Run 由派活进程接着做。

同一张单反复没做成不在这里：没做成一次内核就撤下批准、加 sia-failed，不会自动重派（order_queue.settle_item）。
套餐读数只给人看，不参与这里的任何判断。

SIA 自己选活（ADR-0024）停下等人也是这里的一道闸，名字是 "picking" 而不是哪家程序：该不该停由
kernel/picking.py 判，怎么告诉决定方、怎么恢复（`sia unpause`）和上面两道一样。它不挡任何工位。
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass

from kernel import agents, filelock, limits, plan_usage, supply
from kernel.records import brief, now

DEFAULT_PAUSE_AFTER_FAILURES = 5
# The gate of SIA picking its own work (kernel/picking.py, whose Runs carry the same kind).
PICKING = "picking"


@dataclass(frozen=True)
class Gate:
    program: str          # 适配名（"claude-code"、"codex"，测试里是 "fake"、"fake-codex"）
    kind: str             # "failures" / "quota"
    why: str              # 大白话：哪道闸、依据的数字
    recover: str          # 大白话：怎样恢复
    until: float | None   # 到这个时间自动恢复；None 表示等决定方
    what: str = ""        # 暂停的是什么；空着就是"给这家程序派新活"


def _file(k):
    return k.kernel_dir / "state" / "gates.json"


def _programs_file(k):
    return k.kernel_dir / "state" / "programs.json"


def _load(k) -> dict:
    try:
        data = json.loads(_file(k).read_text())
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _cleared(k) -> dict:
    return _load(k).get("cleared", {})


def _update(k, key: str, change) -> None:
    with filelock.rewriting(_file(k), lambda: _load(k)) as data:
        data[key] = change(dict(data.get(key, {})))


def ended_before_clear(k, name: str) -> set[str]:
    """决定方上次恢复 name 这道闸之前就结束了的 Run：恢复之后不再算数。"""
    unpaused: dict[str, int] = {}
    ended = ended_runs(k, unpaused)[0]
    if name in unpaused:
        # 和 failure_streak 一样看记录里谁先谁后，不比时间：时间只到秒，恢复和下一次结束会落在同一秒（#779）
        return {e.get("attempt") for e in ended[:unpaused[name]]}
    # 记录里没有这道闸的恢复事件（只有状态里的时间）：照旧按时间
    at = _cleared(k).get(name, "")
    return {e.get("attempt") for e in ended if str(e.get("time", "")) <= at} if at else set()


def clear(k, programs: list[str]) -> None:
    """Write the time of an unpause into gates.json, after its dispatch_unpaused event is in the record (#775).

    A program's failure streak counts from that event alone (failure_streak): nothing in this Kernel reads this time
    for a streak, so an unpause cut short between the two writes still holds. The time is still read by picking's
    gate (ended_before_clear, under "picking") and by older Kernels' failure_streak: keep writing it."""
    _update(k, "cleared", lambda c: {**c, **{p: now() for p in programs}})


def announce(k, closed: dict) -> tuple[list[Gate], list[str]]:
    """和上次告诉决定方的比：（新关上的闸, 恢复了的程序）。记在状态里，派活进程重启（换内核）也不重复说。"""
    told = _load(k).get("told", {})
    new = [g for p, g in closed.items() if told.get(p) != g.kind]
    reopened = [p for p in told if p not in closed]
    if new or reopened:
        _update(k, "told", lambda _: {p: g.kind for p, g in closed.items()})
    return new, reopened


def ended_runs(k, unpaused: dict[str, int] | None = None) -> tuple[list[dict], set[str]]:
    """交付记录里按先后的结束事件，和换上过版本的 Run。

    给了 unpaused 就顺手填上 {程序: 它最近一次恢复派活时，前面已经有几条结束事件}：
    ended 里下标小于这个数的，都记在那次恢复之前。"""
    ended, installed = [], set()
    f = k.kernel_dir / "records" / "events.jsonl"
    if not f.is_file():
        return ended, installed
    kinds = ('"attempt_ended"', '"version_installed"', '"dispatch_unpaused"')
    for line in f.read_text(errors="replace").splitlines():
        if not any(kind in line for kind in kinds):
            continue
        try:
            e = json.loads(line)
        except ValueError:
            continue
        if e.get("event") == "attempt_ended":
            ended.append(e)
        elif e.get("event") == "version_installed":
            installed.add(e.get("attempt"))
        elif e.get("event") == "dispatch_unpaused" and unpaused is not None and isinstance(e.get("program"), str):
            unpaused[e["program"]] = len(ended)
    return ended, installed


def failure_streak(k, n: int, attempts: list[dict] | None = None) -> dict[str, list[int]]:
    """{程序: 连着没做成的那几次 Run 的序号}，只列最近 n 次算数的 Run 全都没做成的程序。"""
    attempts = k.runs.all() if attempts is None else attempts
    by_id = {a["id"]: a for a in attempts}
    unpaused: dict[str, int] = {}
    ended, installed = ended_runs(k, unpaused)
    runs: dict[str, list[tuple[bool, int]]] = {}
    for i, e in enumerate(ended):
        a = by_id.get(e.get("attempt"))
        program = ((a or {}).get("programs") or {}).get("implementer")
        # 恢复之前还是之后，看记录里谁先谁后，不比时间：时间只到秒，恢复和下一次没做成会落在同一秒（#766）。
        # Only the dispatch_unpaused event counts as the unpause, not gates.json's time (#775, see clear).
        if not program or i < unpaused.get(program, 0):
            continue
        status = e.get("status")
        if status == "failed" and not e.get("refused_by"):
            runs.setdefault(program, []).append((False, a["number"]))
        elif status == "succeeded" and (a["id"] in installed or (a.get("project") or {}).get("merged")):
            # 换上了新版本，或者外部项目的 Run 合并进了项目仓库（ADR-0025）：都算做成
            runs.setdefault(program, []).append((True, a["number"]))
        # 放弃的、做成但没有候选的：不算数。
        # Nor a failed Run whose candidate a review refused (refused_by: the Kernel Line's approver or static gate):
        # that is the review working, not the program failing (#780).
    out = {}
    for program, seq in runs.items():
        last = seq[-n:]
        if len(last) >= n and not any(ok for ok, _ in last):
            out[program] = [num for _, num in last]
    return out


# ---------------------------------------------------------------- plan quota hits (state/programs.json), the check before a call

def exhausted_until(k) -> dict[str, float]:
    """套餐撞限、还没到恢复时间的程序：{适配名: 什么时候恢复}（ADR-0021 的第二道闸）。"""
    now_ = time.time()
    return {name: v["until"] for name, v in _quota_marks(k).items()
            if isinstance(v, dict) and isinstance(v.get("until"), (int, float)) and v["until"] > now_}


def paused_programs(k) -> set[str]:
    """派活闸挡着的程序（撞限的、连续没做成的）：新 Run 不排给它们的工位。"""
    try:
        n = k.config.checked().pause_after_failures
    except limits.ConfigError:
        n = DEFAULT_PAUSE_AFTER_FAILURES
    return set(exhausted_until(k)) | set(failure_streak(k, n))


def _quota_marks(k) -> dict:
    try:
        return json.loads(_programs_file(k).read_text())
    except (OSError, ValueError):
        return {}


def mark_exhausted(k, program: str, a: dict, text: str, until: float) -> None:
    with filelock.rewriting(_programs_file(k), lambda: _quota_marks(k)) as data:
        data[program] = {"until": until, "attempt": a["id"]}
    k.record.event("program_exhausted", a["id"], program=program, output=brief(text, 300))


def plan_gate(k, a: dict, team, role: str, cfg: limits.KernelConfig) -> tuple[agents.Unready, str] | None:
    """The check before each call (#38, ADR-0021): None when the call may go ahead; else (why not, the program's
    family). With until, wait for it: the program said its quota is used up and it has not reset yet, or it reached a
    daily cap; a call now would only fail at once. Without, a cap of this attempt or this Run is reached and fix says
    which one the decision maker raises. Plan readings do not count."""
    if not isinstance(team, agents.Team):
        team = agents.Team.single(team)
    k.programs(a, team)
    try:
        adapter = team.adapter_for(a, role)
    except limits.ConfigError:
        return None
    name, program = adapter.name, supply.program(adapter.name).family
    until = exhausted_until(k).get(name)
    if until:
        return agents.Unready(f"{supply.program(name).plain} 刚报过套餐额度用完（或被限速），约 "
                              f"{plan_usage.when(until).strip()}恢复。", until=until), program
    if capped := adapter.capped(k, a["id"]):
        return capped, program
    limit = k.config.live(cfg).plan_limits or plan_usage.load_limits({})
    why = plan_usage.attempt_block(a, program, limit[program]) if program in limit else ""
    return (agents.Unready(why, fix="先调高内核配置里的 plan_limits"), program) if why else None


# ---------------------------------------------------------------- the dispatch gates

def paused(k, cfg, picking_gate: Gate | None) -> dict[str, Gate]:
    """现在暂停派活的程序和原因。The caller passes the picking gate (kernel/picking.py's gate, or None to leave it out)."""
    out: dict[str, Gate] = {}
    for program, until in exhausted_until(k).items():
        out[program] = Gate(program, "quota", f"{supply.program(program).plain} 报套餐额度用完了（或被限速）",
                            f"约 {_when(until)} 自动恢复，因此停下的工作到时自动接着做", until)
    n = getattr(cfg, "pause_after_failures", DEFAULT_PAUSE_AFTER_FAILURES)
    for program, numbers in failure_streak(k, n).items():
        out.setdefault(program, Gate(
            program, "failures",
            f"用 {supply.program(program).plain} 的最近 {n} 次 Run（第 {'、'.join(map(str, numbers))} 次）全都没做成",
            "看过原因后用 `sia unpause` 恢复派活", None))
    if picking_gate is not None:
        out[picking_gate.program] = picking_gate
    return out


def blocked_slots(team, busy: set[int], capacity: int, gates: dict[str, Gate]) -> tuple[list[int], list[int]]:
    """空着的工位里（能用的, 被闸挡住的）。"""
    usable, held = [], []
    for i in range(capacity):
        if i in busy:
            continue
        pair = team.slots[i % len(team.slots)]
        (held if any(pair[r] in gates for r in agents.ROLES) else usable).append(i)
    return usable, held


def text(g: Gate) -> str:
    what = g.what or f"给 {supply.program(g.program).plain} 派新活"
    return f"SIA 暂停{what}：{g.why}。正在做的照常做完。{g.recover}。"


def resumed_text(program: str) -> str:
    return "SIA 恢复自己选活了。" if program == PICKING else f"{supply.program(program).plain} 恢复派活了。"


def status_lines(k, cfg, picking_gate: Gate | None) -> str:
    gates = paused(k, cfg, picking_gate)
    return "\n".join(text(g) for g in gates.values())


def _when(ts: float) -> str:
    return plan_usage.when(ts).strip() if ts > time.time() else "现在"
