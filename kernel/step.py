"""One segment of a Run (protected Kernel): ask what comes next, gate the call, make it, record it, until it ends.

`run_segment(k, a, cfg, team)` drives the step loop of one segment and returns how it ended (a `runs.Paused` or
`runs.Finished`). Each turn of the loop:

1. `next_step`: the checks before anything (stop switch, survivors, a duplicate Run, the time limit), then the answer
   the decision maker gave (handed back to the same session) or the orchestrator's next step: a Kernel operation, a
   call, or done;
2. `gate_before_call`: the budget for the call, the Order check, the seat, the plan gate and a login on record as broken;
3. `calls.call_agent` runs the agent in the sandbox;
4. `record_call`: what it cost the Run and what the orchestrator sees of it;
5. `ending_after_call`: whether the call ended the segment.

The Line that drives the Run decides whether more of the Run follows the segment and hands that to `landing.close`,
which writes the segment's ending (kernel/landing.py).
"""

from __future__ import annotations

import dataclasses
import time
from decimal import Decimal

from kernel import (agents, calls, decision, desks, gates, limits, login_check, ops, plan_usage,
                    review_copy, runs, supply, workflow_host)
from kernel.records import OUTCOME_PLAIN, brief, duration, station as station_of

Ending = runs.Paused | runs.Finished

# A Line's own op ends the Run failed with this reason, before the orchestrator's next step: the Kernel bounds what the
# workflow might not (kernel_flow: the static gate refusing the builder's handoffs MAX_HANDOFF_REFUSALS times in a row).
ENDED_BY_LINE = "ended_by_line"

SAID_MAX = 300  # characters of what a failed call said in a Run's reason, when the Kernel knows the cause

# What a session hears whose call was cut short, by what did it (agents.CallOutcome.cut), and how often it goes on so at one step.
GO_ON = {
    "reply": "Your last reply grew longer than the model can give in one piece, so it was cut off and lost. Everything before it "
             "stands, also what you wrote into files. Carry on with the same work in smaller steps: put each part down with your "
             "tools as soon as you know it, instead of thinking all of it through in one reply.",
    "turns": "Your last call had used up the turns that one call may take, so it ended in the middle of the work. Everything you did "
             "stands. Carry on where you were and finish the work."}
MOST_CUTS = 3
MONEY_REASON = ("This Run reached its cost limit (a backstop: Kernel config per_attempt_usd, at public prices; you do not pay "
                "by it). The Kernel stopped the work and kept the workspace. To carry on, raise per_attempt_usd, then run `sia resume`.")


def run_segment(k, a: dict, cfg: limits.KernelConfig, team) -> Ending:
    k.clear_stop()  # a stop no one took up before does not apply to this one
    review_copy.ensure_workspace(k, a)  # record the work copy's baseline (the review copy and the "done" check start from it)
    k.catch_stop_signals()
    k.runs.enter_running(a)  # from here this process drives it
    review_copy.last_try(k, a)
    review_copy.pull_request(k, a)
    k.record.write_summary(k.runs.all())
    segment_start = time.monotonic()
    base_active = a["active_seconds"]
    waited = 0.0  # the seconds of calls that a stop ended before the model gave anything: the Run waited for it, and did no work

    def active() -> float:
        return base_active + (time.monotonic() - segment_start) - waited

    def time_left() -> float:
        return float(k.config.live(cfg).limits.per_attempt_seconds) - active()

    def money_left() -> Decimal:
        # Each check reads the current config: if the decision maker raised a limit while SIA runs, it applies at once (ADR-0021).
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
            except decision.Waiting as e:  # waits for the decision maker's approval: this step is kept and redone as is on resume
                end = runs.Paused.waiting(str(e))
                break
            finally:
                k.runs.save(a)
            continue
        budget = gate_before_call(k, a, step["next"], cfg, team, money_left)
        if isinstance(budget, Ending):
            end = budget
            break
        nxt, words = step["next"], step["next"]["prompt"]
        if cut := cut_session(a):
            session, words = cut
            nxt = {**nxt, "_resume": session}
        resume = nxt.get("_resume")
        station = {"station": nxt["station"]} if "station" in nxt else {}
        ending, result, seconds, inst_dir = calls.call_agent(k, a, team, nxt["role"], words, budget, cfg, time_left, resume,
                                                             station)
        if result.stop is not None and plan_usage.nothing_came(result.tokens):
            waited += seconds
        again = once_more(a, ending, result, inst_dir)
        if "_answers" in nxt and result.stop is None:  # else the same session gets the answer when the call is made again
            runs.ctx(a)["history"][-1]["resumed"] = True
        program = record_call(k, a, nxt, budget, ending, result, seconds, inst_dir, again)
        gates.call_ended(k, program, ending, result, seconds)
        end = ending_after_call(k, a, cfg, station_of(a, nxt), program, ending, result, money_left, again, nxt["role"])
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
    if dup:  # dispatched twice (say, missed during a Kernel switch takeover): close it once found; the Order's approval is untouched
        k.record.event("duplicate_closed", a["id"], other=dup["id"],
                       **desks.of_run(k, a).ref(desks.where(a)[1]))
        return runs.Finished.abandoned(f"Run {dup['number']} already works on {desks.show(a)}. "
                                       "This one was dispatched twice, and the Kernel closed it; that one goes on as usual.")
    if time_left() <= 0:
        return runs.Paused.limit_reached(time_reason(k.config.live(cfg).limits))
    try:
        # Question channel: the answer goes back to the same session, without asking the Workflow; a Kernel operation waiting for approval is redone as is.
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
        return runs.Finished.failed(f"SIA's Workflow has a problem: {err}")
    if "done" in step:
        ok = bool(step["done"].get("ok"))
        summary = brief(step["done"].get("summary", ""), 500)
        end = runs.Finished.succeeded(summary) if ok else runs.Finished.failed(summary)
        gate = (a.get("survivors_left") or review_copy.done_gate(k, a)) if ok else ""  # bottom line: any change must pass review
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
    except limits.ConfigError as e:  # still no GitHub after a few retries: stop here, redo this step on resume (#39)
        k.record.event("github_unavailable", a["id"], error=brief(str(e), 300))
        # When GitHub answers again, the dispatcher carries it on by itself (ADR-0033)
        return runs.Paused.for_github(f"GitHub cannot be reached for now. The Kernel retried a few times while checking "
                                      f"the Order, without success ({brief(str(e), 200)}). The workspace is kept. "
                                      + goes_on("once the network is back"))
    if refusal:  # taken back by a person after the check for a stop above: a stop, not a failure
        return runs.Paused.stopped() if k.stop_requested() else runs.Finished.failed(refusal)
    if _needs_a_seat(k, a, cfg):
        return runs.Paused.for_seat()
    gate = gates.plan_gate(k, a, team, role, cfg)  # limits by plan (#38): no call once reached
    if gate:
        held, pprog = gate
        k.record.event("plan_limit_reached", a["id"], program=pprog, limit="wait" if held.until else "limit",
                       reason=held.why)
        if held.until:  # a window reached its limit: stop and wait for the reset, carry on then (not a failure; the approval stays)
            return runs.Paused.for_plan(pprog, held.until, f"{held.why} This work did not go wrong: the Kernel stopped to "
                                                           "wait for the plan usage to reset, keeping the workspace and the "
                                                           f"approval. {goes_on('at that time')}")
        return runs.Paused.limit_reached(f"{held.why} The Kernel stopped and kept the workspace. To carry on, {held.fix}, then run `sia resume`.")
    return login_holds(k, station_of(a, nxt), a.get("programs", {}).get(role, ""), team) or budget


def once_more(a: dict, ending: str, result, state_dir) -> bool:
    """Whether this step is done again: its program broke off, which says little about the work. When it does so twice at the same
    step, the Run ends. A call that was cut short counts only after MOST_CUTS of them: until then its session goes on (cut_session),
    because all that the agent read and did in it is still there. A hand-back begins the history anew, and its steps are others."""
    c, here = runs.ctx(a), _here(a)
    if ending != "error" or result.stop is not None:
        return False  # a session that goes on outlives a stop
    cut = c.get("cut", {})
    times = cut["times"] if cut.get("at") == here else 0
    if result.cut and times < MOST_CUTS:
        c["cut"] = {"at": here, "times": times + 1, "by": result.cut,
                    "session": {"session": result.session_id, "state_dir": str(state_dir)}}
        return True
    cut.pop("session", None)  # the step begins anew
    if c.get("again") == here:
        return False
    c["again"] = here
    return True


def cut_session(a: dict) -> tuple[dict, str] | None:
    """The session at this step whose call was cut short (once_more) and what it hears, or None. The next call goes on there."""
    cut = runs.ctx(a).get("cut")
    if not cut or cut["at"] != _here(a) or "session" not in cut:
        return None
    return cut["session"], GO_ON[cut.get("by", "reply")]  # a Kernel that knew of no other cut wrote no "by"


def _here(a: dict) -> str:
    return workflow_host.key(a, "again", len(runs.ctx(a)["history"]))


def record_call(k, a: dict, nxt: dict, budget: Decimal, ending: str, result, seconds: float, inst_dir, again: bool = False) -> str:
    """Charge the call to the Run, add it to the history the orchestrator reads, record it; returns its program."""
    role, prompt = nxt["role"], nxt["prompt"]
    resume = nxt.get("_resume")
    station = {"station": nxt["station"]} if "station" in nxt else {}
    # The result line reports the whole session's totals; this call's cost is the difference from the session's last
    # call (#35). The single-call limit budget passes what is left of this Run's amount: on a resumed session Claude
    # Code also compares only this call's cost with it (#35, measured).
    charge = agents.SessionLedger(a.setdefault("session_totals", {})).charge(
        result, resume["session"] if resume else None)
    cost = charge.cost_usd
    program = (a.get("programs") or {}).get(role, "")
    calls.spend(a, cost, {"role": role, **station, "program": program, "outcome": ending, "cost_usd": str(cost),
                          **({"usage": result.usage} if result.usage else {}),
                          **({"tokens": result.tokens} if result.tokens else {}),
                          **({"quota": result.quota} if result.quota else {}), **result.seen(),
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
        # Claude Code checks the single-call budget only at the end of a turn, so subagents can spend more than it within
        # one turn (#15, measured; ADR-0012). The Kernel books it as it is, counts the excess toward the limit, and records it apart.
        k.record.event("call_over_budget", a["id"], role=role, max_budget_usd=str(budget),
                       cost_usd=str(cost))
    if again or result.stop is not None or ending in ("stopped", "time_limit"):
        # A call that broke off, or that a stop or the time limit cut off (result.stop: its plan, login, cap or model service), is
        # only booked, not passed to the Workflow, which then asks for this step once more. What it wrote goes with it, unless
        # its session goes on, which knows of it.
        if not cut_session(a):
            workflow_host.drop_replies(a, role)
    else:
        entry = {"step": nxt.get("step", ""), "role": role, "ok": ending == "ok",
                 "output": result.output, "skill": workflow_host.skill_of(prompt) or nxt.get("_skill", ""), **station}
        entry.update(workflow_host.after_call(k, a, role, ending, result.session_id, inst_dir, prompt, result.output))
        runs.ctx(a)["history"].append(entry)
    k.runs.save(a)
    k.record.event("call_finished", a["id"], role=role, outcome=ending,
                   cost_usd=str(cost), seconds=round(seconds, 2),
                   output=brief(result.output))
    return program


def ending_after_call(k, a: dict, cfg: limits.KernelConfig, station: str, program: str, ending: str, result,
                      money_left, again: bool = False, role: str = "implementer") -> Ending | None:
    """How the segment ends after this call, or None to go on to the next step."""
    if ending == "stopped":
        return runs.Paused.stopped()
    if ending == "time_limit":
        return runs.Paused.limit_reached(time_reason(k.config.live(cfg).limits))
    if result.stop is not None:
        return supplier_pause(k, a, station, program, result, role)
    if money_left() < 0:
        return runs.Paused.limit_reached(MONEY_REASON)
    if ending not in ("timeout", "error") or again or review_copy.had_passed(k, a):
        return None  # a program that breaks off loses no change that has passed: the Workflow says how the Run ends
    who = supply.program(program).plain if program else "The program"  # an old Run's record names none
    if ending == "timeout":
        return runs.Finished.failed(f"{OUTCOME_PLAIN['timeout']}: {who} ran past the single-call timeout at the {station} station "
                                    f"({duration(cfg.call_timeout_seconds)}) without ending, so it counts as failed. This Run's "
                                    "process log shows what it was doing; if the work was too much for one call, split the Order "
                                    "into smaller ones.")
    said = f"{brief(result.output, SAID_MAX)} {result.fix}" if result.fix else f"Its last words: {brief(result.output)}"
    return runs.Finished.failed(f"{who} reported an error more than once at the {station} station, so this Run ends as failed. {said}")


def goes_on(when: str) -> str:
    """Who carries a paused Run on, for its reason (ADR-0033)."""
    return f"The running SIA carries on by itself {when}; if SIA is not running, use `sia resume`."


def login_holds(k, station: str, program: str, team) -> runs.Paused | None:
    """How a Run pauses instead of calling a program whose login does not work. One that is on record as that is looked at
    first, so that a repaired login counts at once and no program is started in vain."""
    if program not in login_check.held(k) or program not in team.adapters or k.login_works(team.adapters[program]):
        return None
    return runs.Paused.stopped() if k.stop_requested() else _login_pause(k, station, program)


def _login_pause(k, station: str, program: str) -> runs.Paused:
    """A login or credentials problem (#22): treated as stopped, can resume, the approval stays; new work is paused."""
    return runs.Paused.for_login(program, (
        f"The login of {supply.program(program).plain}, which works at the {station} station, has a problem: {login_check.said(k, program)}. "
        "This work did not go wrong: the Kernel treated it as stopped and kept the workspace and the approval. "
        f"{login_check.what_to_do(k, program)} "
        f"{goes_on('once the login is fixed')}"))


def supplier_pause(k, a: dict, station: str, program: str, result, role: str = "implementer") -> runs.Paused:
    """How a Run pauses when something other than the work stopped the call (result.stop), never failing it. station: where
    it worked, as a person reads it. role: whose call it was."""
    if isinstance(result.stop, agents.Cap):
        # This call's or this Run's token cap (ADR-0030): waiting does not help and it must not hold back other Runs, so it is not a used-up plan.
        return runs.Paused.limit_reached(f"{result.output} The Kernel stopped and kept the workspace. To carry on, "
                                         "raise this limit first, then run `sia resume`.")
    until = hold(k, a, program, result, role)
    if isinstance(result.stop, agents.Quota):
        # This program's plan usage is used up (#95, #38): not a failure. Stop to wait for the reset and carry on then;
        # new work goes to the other program meanwhile.
        return runs.Paused.for_plan(
            supply.program(program).family, until,
            f"The plan usage of {supply.program(program).plain}, which works at the {station} station, is used up (it said: {brief(result.output, 120)}). "
            "This work did not go wrong: the Kernel stopped to wait for the reset "
            f"(at about {plan_usage.when(until).strip()}), keeping the workspace and the approval. "
            f"{goes_on('at that time')} Meanwhile it gets no new work; the other program goes on.")
    if isinstance(result.stop, agents.Unavailable):
        return runs.Paused.for_model(
            f"The model service of {supply.program(program).plain}, which works at the {station} station, was not available. "
            f"{brief(result.output, SAID_MAX)} This work did not go wrong: the Kernel stopped and kept the workspace and "
            f"the approval. {goes_on('with growing rests, as often as it takes')} {result.fix}")
    if isinstance(result.stop, agents.Gone):
        gone = result.stop
        return runs.Paused.for_gone_model(
            f"The model {gone.model} of {supply.program(program).plain}, which works at the {station} station, is not there. {result.output}. "
            f"This work did not go wrong: the Kernel stopped and kept the workspace and the approval. {gone.fix}. "
            + goes_on("once that is changed, and asks for this model again now and then, in case it comes back"),
            dataclasses.asdict(gone))
    return _login_pause(k, station, program)


def hold(k, a: dict, program: str, result, role: str = "implementer") -> float | None:
    """Give the program no new work while what stopped its call lasts. A used-up quota: until it resets (returned),
    the time the program or the gateway gave (#38, ADR-0035), else RETRY_SECONDS from now. A broken login, or a key that
    the model service refused: until it works again (login_check). A gateway cap holds nothing: it is this call's or this
    Run's. Nor does a model service that was not there: nothing says when it is back, and each Run tries again by itself
    (ADR-0033). Nor a model that is gone: the paused Run itself holds the program (gates.failure_streak).
    Any other stop is refused, so a new kind cannot pass for one of these."""
    if isinstance(result.stop, agents.Quota):
        until = result.stop.until or time.time() + plan_usage.RETRY_SECONDS
        gates.mark_exhausted(k, program, a, result.output, until)
        return until
    if isinstance(result.stop, agents.Login):
        login_check.mark_broken(k, program, a, result.output, role)
        return None
    if isinstance(result.stop, (agents.Cap, agents.Unavailable, agents.Gone)):
        return None
    raise TypeError(f"not a stop the Kernel knows: {result.stop!r}")


def time_reason(lim: limits.Limits) -> str:
    """Why a Run stopped at its time limit (per_attempt_seconds), in plain language."""
    return (f"This Run reached its time limit ({duration(float(lim.per_attempt_seconds))}). The Kernel stopped the work "
            "and kept the workspace.")


def _needs_a_seat(k, a: dict, cfg: limits.KernelConfig) -> bool:
    """A Run the dispatcher started before dispatch went by seat, now that it does (ADR-0027): it does not grab a
    seat; it stops and waits for the dispatcher to give it one."""
    if not k.worker or "programs" in a:
        return False
    try:
        return agents.from_config(k.config.live(cfg).agent).assigned
    except limits.ConfigError:
        return False


def _reserve(k, a: dict, money_left) -> Decimal:
    """Work out this call's budget (what is left of the Run's backstop dollar limit) and record it."""
    budget = money_left()
    a["reserved_usd"] = str(max(budget, Decimal("0")))
    k.runs.save(a)
    return budget
