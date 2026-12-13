"""One segment of a Run (protected Kernel): ask what comes next, gate the call, make it, record it, until it ends.

`run_segment(k, a, cfg, team)` drives the step loop of one segment and returns how it ended (a `runs.Paused` or
`runs.Finished`). Each turn of the loop:

1. `next_step`: the checks before anything (stop switch, survivors, a duplicate Run, the time limit), then the answer
   the decision maker gave (handed back to the same session) or the orchestrator's next step: a Kernel operation, a
   call, or done;
2. `gate_before_call`: the budget for the call, the Order check, the seat and the plan gate;
3. `calls.call_agent` runs the agent in the sandbox;
4. `record_call`: what it cost the Run and what the orchestrator sees of it;
5. `ending_after_call`: whether the call ended the segment.

The Line that drives the Run decides whether more of the Run follows the segment and hands that to `landing.close`,
which writes the segment's ending (kernel/landing.py).
"""

from __future__ import annotations

import time
from decimal import Decimal

from kernel import (agents, calls, decision, desks, gates, limits, login_check, ops, plan_usage,
                    review_copy, runs, supply, workflow_host)
from kernel.records import OUTCOME_PLAIN, ROLE_PLAIN, brief, duration

Ending = runs.Paused | runs.Finished

# A Line's own op ends the Run failed with this reason, before the orchestrator's next step: the Kernel bounds what the
# workflow might not (kernel_flow: the static gate refusing the builder's handoffs MAX_HANDOFF_REFUSALS times in a row).
ENDED_BY_LINE = "ended_by_line"

MONEY_REASON = ("到了每次尝试的花费上限（兜底用的，内核配置 per_attempt_usd，按公开价折算，你不按它付钱）。"
                "内核已停下所有智能体，现场保留。要接着做，先调高 per_attempt_usd，再用 `sia resume`。")


def run_segment(k, a: dict, cfg: limits.KernelConfig, team) -> Ending:
    k.clear_stop()  # 之前没人接的叫停不作用于这一次
    review_copy.ensure_workspace(k, a)  # 记下实现区的基线（审查副本与"完成"核对都以它为起点）
    k.catch_stop_signals()
    k.runs.enter_running(a)  # 从这里起由这个进程推进
    k.record.write_summary(k.runs.all())
    segment_start = time.monotonic()
    base_active = a["active_seconds"]

    def active() -> float:
        return base_active + (time.monotonic() - segment_start)

    def time_left() -> float:
        return float(k.config.live(cfg).limits.per_attempt_seconds) - active()

    def money_left() -> Decimal:
        # 每次核对都读当前配置：决定方运行中调高了，正在做的也立刻按新的算（ADR-0021）。
        return k.config.live(cfg).limits.per_attempt_usd - Decimal(a["spent_usd"])

    end: Ending | None
    while True:
        step = next_step(k, a, cfg, time_left)
        if isinstance(step, Ending):
            end = step
            break
        if "kernel" in step:
            try:
                runs.ctx(a)["history"].append(ops.perform(k, a, step["kernel"], time_left))
            except decision.Waiting as e:  # 要等决定方批准：这一步记下，答完续做时原样重做
                end = runs.Paused.waiting(str(e))
                break
            finally:
                k.runs.save(a)
            continue
        budget = gate_before_call(k, a, step["next"], cfg, team, money_left)
        if isinstance(budget, Ending):
            end = budget
            break
        nxt = step["next"]
        resume = nxt.get("_resume")
        station = {"station": nxt["station"]} if "station" in nxt else {}
        ending, result, seconds, inst_dir = calls.call_agent(k, a, team, nxt["role"], nxt["prompt"], budget, cfg,
                                                             time_left, resume, station)
        program = record_call(k, a, nxt, budget, ending, result, seconds, inst_dir)
        end = ending_after_call(k, a, cfg, nxt["role"], program, ending, result, money_left)
        if end is not None:
            break
    a["active_seconds"] = active()
    return end


def next_step(k, a: dict, cfg: limits.KernelConfig, time_left) -> dict | Ending:
    """How the segment ends before its next step, or that step: {"kernel": op} or {"next": call}."""
    if k.stop_requested():
        return runs.Paused.stopped()
    if a.get("survivors_left"):
        return runs.Finished.failed(a["survivors_left"])
    if a.get(ENDED_BY_LINE):
        return runs.Finished.failed(a[ENDED_BY_LINE])
    dup = workflow_host.duplicate_of(k, a)
    if dup:  # 重复派的（例如换内核接管时漏看了）：发现就收掉，不碰这张工作项的批准
        k.record.event("duplicate_closed", a["id"], other=dup["id"],
                       **desks.of_run(k, a).ref(desks.where(a)[1]))
        return runs.Finished.abandoned(f"{desks.show(a)} 已经有第 {dup['number']} 次 Run 在做，"
                                       "这次是重复派的，内核已收掉；那一次照常做。")
    if time_left() <= 0:
        return runs.Paused.limit_reached(time_reason(k.config.live(cfg).limits))
    try:
        # 提问通道：回答交回同一会话，不问编排方案；等决定方批准的内核操作原样重做。
        resumed = workflow_host.pending_resume(k, a)
    except decision.Waiting as e:
        return runs.Paused.waiting(str(e))
    if resumed and "kernel" in resumed:
        step, err = resumed, ""
    else:
        step, err = ({"next": resumed}, "") if resumed else workflow_host.ask_orchestrator(k, a, cfg, time_left)
    if err == "stopped":
        return runs.Paused.stopped()
    if err == "time_limit":
        return runs.Paused.limit_reached(time_reason(k.config.live(cfg).limits))
    if err:
        return runs.Finished.failed(f"SIA 的编排方案出了问题：{err}")
    if "done" in step:
        ok = bool(step["done"].get("ok"))
        summary = brief(step["done"].get("summary", ""), 500)
        end = runs.Finished.succeeded(summary) if ok else runs.Finished.failed(summary)
        gate = (a.get("survivors_left") or review_copy.done_gate(k, a)) if ok else ""  # 底线：有改动就必须审查通过
        if gate:
            end = runs.Finished.failed(gate)
            k.record.event("done_refused", a["id"], reason=gate)
        return end
    return step


def gate_before_call(k, a: dict, nxt: dict, cfg: limits.KernelConfig, team, money_left) -> Decimal | Ending:
    """The budget this call may spend, or how the segment ends instead of making it."""
    budget = _reserve(k, a, money_left)
    if budget <= 0 and k.stop_requested():
        return runs.Paused.stopped()
    if budget <= 0:
        return runs.Paused.limit_reached(MONEY_REASON)
    role = nxt["role"]
    try:
        refusal = workflow_host.check_before_call(k, a, nxt)
    except limits.ConfigError as e:  # GitHub 重试几次仍连不上：停在这里，续做时重来这一步（#39）
        k.record.event("github_unavailable", a["id"], error=brief(str(e), 300))
        # GitHub 又答话了，派活进程自己接着做（ADR-0033）
        return runs.Paused.for_github(f"GitHub 暂时连不上，内核核对工作项时重试了几次都没成功（{brief(str(e), 200)}）。"
                                      "现场保留，网络好了正在运行的 SIA 会自己接着做；没有在运行的话用 `sia resume`。")
    if refusal:
        return runs.Finished.failed(refusal)
    if _needs_a_seat(k, a, cfg):
        return runs.Paused.for_seat()
    gate = gates.plan_gate(k, a, team, role, cfg)  # 按套餐设的上限（#38）：到了就不调用
    if gate:
        held, pprog = gate
        k.record.event("plan_limit_reached", a["id"], program=pprog, limit="wait" if held.until else "limit",
                       reason=held.why)
        if held.until:  # 窗口到了上限：停下等重置，到点接着做（不算失败、批准保留）
            return runs.Paused.for_plan(pprog, held.until, f"{held.why}这不是这次工作做错了：内核停下等额度重置，现场和批准都保留；"
                                                           "正在运行的 SIA 到点会自己接着做，没有在运行的话用 `sia resume`。")
        return runs.Paused.limit_reached(f"{held.why}内核已停下，现场保留。要接着做，{held.fix}，再用 `sia resume`。")
    return budget


def record_call(k, a: dict, nxt: dict, budget: Decimal, ending: str, result, seconds: float, inst_dir) -> str:
    """Charge the call to the Run, add it to the history the orchestrator reads, record it; returns its program."""
    role, prompt = nxt["role"], nxt["prompt"]
    resume = nxt.get("_resume")
    station = {"station": nxt["station"]} if "station" in nxt else {}
    # 结果行报的是整个会话的累计数，这一次的花费是与同一会话上一次的差额（#35）。
    # 单次上限 budget 传的是这次尝试剩下的额度：续会话时 Claude Code 也只拿这一次的花费和它比（#35 实测）。
    charge = agents.SessionLedger(a.setdefault("session_totals", {})).charge(
        result, resume["session"] if resume else None)
    cost = charge.cost_usd
    program = (a.get("programs") or {}).get(role, "")
    calls.spend(a, cost, {"role": role, "program": program, "outcome": ending, "cost_usd": str(cost),
                          **({"usage": result.usage} if result.usage else {}),
                          **({"tokens": result.tokens} if result.tokens else {}),
                          **({"quota": result.quota} if result.quota else {}), **result.reads(),
                          "seconds": round(seconds, 2), "max_budget_usd": str(budget),
                          "model": result.model,
                          "session": result.session_id,
                          "session_total_usd": None if result.session_total_usd is None
                          else str(result.session_total_usd),
                          **({"cost_note": charge.note} if charge.note else {})})
    a["reserved_usd"] = "0"
    if charge.note:
        k.record.event("call_cost_uncertain", a["id"], role=role, session=result.session_id,
                       cost_usd=str(cost), note=charge.note)
    if cost > budget:
        # Claude Code 只在一轮结束时核对单次预算，子智能体在一轮之内花的钱可以超过它
        # （#15 实测，ADR-0012）。内核照实记账，超出部分也算进上限，并单独记一条。
        k.record.event("call_over_budget", a["id"], role=role, max_budget_usd=str(budget),
                       cost_usd=str(cost))
    if ending not in ("stopped", "time_limit", "quota", "login"):
        # 被叫停或被时长上限打断的调用只记账，不交给编排方案；续做时重做这一步。
        entry = {"step": nxt.get("step", ""), "role": role, "ok": ending == "ok",
                 "output": result.output, "skill": workflow_host.skill_of(prompt) or nxt.get("_skill", ""), **station}
        entry.update(workflow_host.after_call(k, a, role, ending, result.session_id, inst_dir))
        runs.ctx(a)["history"].append(entry)
    k.runs.save(a)
    k.record.event("call_finished", a["id"], role=role, outcome=ending,
                   cost_usd=str(cost), seconds=round(seconds, 2),
                   output=brief(result.output))
    return program


def ending_after_call(k, a: dict, cfg: limits.KernelConfig, role: str, program: str, ending: str, result,
                      money_left) -> Ending | None:
    """How the segment ends after this call, or None to go on to the next step."""
    if ending == "stopped":
        return runs.Paused.stopped()
    if ending == "time_limit":
        return runs.Paused.limit_reached(time_reason(k.config.live(cfg).limits))
    if ending in ("quota", "login"):
        return supplier_pause(k, a, _role(role), program, result)
    if money_left() < 0:
        return runs.Paused.limit_reached(MONEY_REASON)
    if ending == "timeout":
        return runs.Finished.failed(f"{OUTCOME_PLAIN['timeout']}：{_role(role)}一次调用超过了单次超时"
                                    f"（{duration(cfg.call_timeout_seconds)}）还没有结束，按失败处理。")
    if ending == "error":
        return runs.Finished.failed(f"{_role(role)}报错，这次尝试按失败收尾。它最后说：{brief(result.output)}")
    return None


def supplier_pause(k, a: dict, who: str, program: str, result) -> runs.Paused:
    """How a Run pauses when the program stopped the call (result.stop; the ending is quota or login), never failing
    it. who: the caller's role, as a person reads it."""
    if isinstance(result.stop, agents.Cap):
        # 这一次、这个 Run 的词元上限（ADR-0030）：等多久都一样，也不该连累别的 Run，所以不算套餐用完。
        return runs.Paused.limit_reached(f"{result.output}内核已停下，现场保留。要接着做，"
                                         "先调高这个上限，再用 `sia resume`。")
    until = hold(k, a, program, result)
    if isinstance(result.stop, agents.Quota):
        # 这一家的套餐额度用完了（#95、#38）：不算失败。停下等重置，到点接着做；这期间新的工作先改用另一家。
        return runs.Paused.for_plan(
            supply.program(program).family, until,
            f"{who}用的 {supply.program(program).plain} 套餐额度用完了（它说：{brief(result.output, 120)}）。"
            f"这不是这次工作做错了：内核停下等额度重置（约 {plan_usage.when(until).strip()}），现场和批准都保留；"
            "正在运行的 SIA 到点会自己接着做，没有在运行的话用 `sia resume`。这期间不给它派新活，另一家照常。")
    # 登录或凭据出问题（#22）：按叫停处理，可续做，不撤批准；停下派新活
    return runs.Paused.for_login(
        f"{who}用的 {supply.program(program).plain} 登录出了问题（它说：{brief(result.output, 160)}）。"
        "这不是这次工作做错了：内核按叫停处理，现场保留，批准也保留。"
        f"{login_check.what_to_do(k, program)}登录修好后，正在运行的 SIA 会自己接着做；"
        "没有在运行的话用 `sia resume`。")


def hold(k, a: dict, program: str, result) -> float | None:
    """Give the program no new work while what stopped its call lasts. A used-up quota: until it resets (returned),
    the time the program or the gateway gave (#38, ADR-0035), else RETRY_SECONDS from now. A broken login: until it
    works again (login_check). A gateway cap holds nothing: it is this call's or this Run's. Any other stop is refused,
    so a new kind cannot pass for one of these."""
    if isinstance(result.stop, agents.Quota):
        until = result.stop.until or time.time() + plan_usage.RETRY_SECONDS
        gates.mark_exhausted(k, program, a, result.output, until)
        return until
    if isinstance(result.stop, agents.Login):
        login_check.mark_broken(k, program, a, result.output)
        return None
    if isinstance(result.stop, agents.Cap):
        return None
    raise TypeError(f"not a stop the Kernel knows: {result.stop!r}")


def time_reason(lim: limits.Limits) -> str:
    """Why a Run stopped at its time limit (per_attempt_seconds), in plain language."""
    return (f"到了每次尝试的时长上限（{duration(float(lim.per_attempt_seconds))}），内核已停下所有智能体，"
            "现场保留。")


def _needs_a_seat(k, a: dict, cfg: limits.KernelConfig) -> bool:
    """派活进程起的 Run，开工时还没按席位派，现在改成按席位派了（ADR-0027）：不自己抢，停下来等派活进程给。"""
    if not k.worker or "programs" in a:
        return False
    try:
        return agents.from_config(k.config.live(cfg).agent).assigned
    except limits.ConfigError:
        return False


def _reserve(k, a: dict, money_left) -> Decimal:
    """算出这次调用的预算（每次尝试的兜底美元上限还剩多少）并记下。"""
    budget = money_left()
    a["reserved_usd"] = str(max(budget, Decimal("0")))
    k.runs.save(a)
    return budget


def _role(role: str) -> str:
    return ROLE_PLAIN.get(role, role)
