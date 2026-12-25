"""Dispatch gates (ADR-0021): with no one watching, pause new work only on a real problem; never cut off a Run in progress.

Kept per program (one Line, one program: Claude Code, Codex); one program paused does not touch the other. Two gates:

- Failed in a row (kind "failures"): the last N Runs this program ended (Kernel config pause_after_failures,
  default 5) all failed (a refused candidate counts). Runs the decision maker abandoned, and Runs that succeeded with
  no candidate to swap in, do not count and do not break the count.
  A Run paused because its model service was not there counts too, once however often it tries again, until it ends:
  an outage must not run through the whole queue. This gate does not hold such Runs back (kernel/resuming.py): each
  tries again a few times by itself, and the first that succeeds breaks the count, which reopens dispatch.
  A Run paused because its model is gone closes the gate alone: the next one would end the same. It holds the program
  whose model it is, until a Run succeeds or the Kernel config asks for another model or at another address.
  Nor does a Kernel Line Run whose candidate the approver or the static gate refused (#780).
  The decision maker runs `sia unpause` to reopen it; the count starts over after that.
- Plan limit hit (kind "quota"): a call reports its plan usage used up or rate limited. That Run is treated as
  stopped (kernel.supervisor). The program reopens by itself at the reset time (fifteen minutes later if unknown),
  and the dispatcher carries on the Runs that stopped for it.

One Order failing again and again is not handled here: after one failure the Kernel withdraws its approval and adds
sia-failed, and it is not dispatched again by itself (order_queue.settle_item). Plan usage readings are only shown
to a person; no decision here uses them.

SIA's own picking (ADR-0024) stopping to wait for a person is a gate here too, named "picking" rather than a program.
kernel/picking.py decides whether it stops; how the decision maker is told and how it reopens (`sia unpause`) are the
same as for the two gates above. It holds back no slot.

`sia pause` is the person's own pause of new work, for every program (`person_pause`). It is no Gate: a Gate also holds
back Runs that would carry on by themselves, and this one leaves everything in work alone.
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
    program: str          # adapter name ("claude-code", "codex"; in tests "fake", "fake-codex")
    kind: str             # "failures" / "quota"
    why: str              # plain words: which gate, and the numbers behind it
    recover: str          # plain words: how it reopens
    until: float | None   # reopens by itself at this time; None means it waits for the decision maker
    what: str = ""        # what is paused; empty means "new work for this program"
    outage: bool = False  # "failures" only: open but for the Runs whose model service, or model, was not there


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
    """Runs that ended before the decision maker last reopened gate name: they no longer count after the reopening."""
    unpaused: dict[str, int] = {}
    ended = ended_runs(k, unpaused)[0]
    if name in unpaused:
        # As in failure_streak, the order in the record decides, not the time: times are to the second, and a
        # reopening and the next end can fall in the same second (#779)
        return {e.get("attempt") for e in ended[:unpaused[name]]}
    # No reopening event for this gate in the record (only the time in the state): go by the time, as before
    at = _cleared(k).get(name, "")
    return {e.get("attempt") for e in ended if str(e.get("time", "")) <= at} if at else set()


def clear(k, programs: list[str]) -> None:
    """Write the time of an unpause into gates.json, after its dispatch_unpaused event is in the record (#775).

    A program's failure streak counts from that event alone (failure_streak): nothing in this Kernel reads this time
    for a streak, so an unpause cut short between the two writes still holds. The time is still read by picking's
    gate (ended_before_clear, under "picking") and by older Kernels' failure_streak: keep writing it."""
    _update(k, "cleared", lambda c: {**c, **{p: now() for p in programs}})


def announce(k, closed: dict) -> tuple[list[Gate], list[str]]:
    """Compare with what the decision maker was last told: (newly closed gates, programs reopened). Kept in the
    state, so a dispatcher restart (a Kernel switch) does not repeat it."""
    told = _load(k).get("told", {})
    new = [g for p, g in closed.items() if told.get(p) != g.kind]
    reopened = [p for p in told if p not in closed]
    if new or reopened:
        _update(k, "told", lambda _: {p: g.kind for p, g in closed.items()})
    return new, reopened


def ended_runs(k, unpaused: dict[str, int] | None = None, unserved: bool = False) -> tuple[list[dict], set[str]]:
    """End events in the delivery record in order, and the Runs whose version was swapped in. With unserved, the
    pauses for a model service that was not there are among them.

    With unpaused given, also fill in {program: how many end events came before its last reopening}: entries of
    ended with a lower index were all recorded before that reopening."""
    ended, installed = [], set()
    f = k.kernel_dir / "records" / "events.jsonl"
    if not f.is_file():
        return ended, installed
    kinds = ('"attempt_ended"', '"version_installed"', '"dispatch_unpaused"', *(('"attempt_paused"',) if unserved else ()))
    for line in f.read_text(errors="replace").splitlines():
        if not any(kind in line for kind in kinds):
            continue
        try:
            e = json.loads(line)
        except ValueError:
            continue
        if e.get("event") == "attempt_ended" or (
                unserved and e.get("event") == "attempt_paused" and e.get("stop_kind") in ("model", "model_gone")):
            ended.append(e)
        elif e.get("event") == "version_installed":
            installed.add(e.get("attempt"))
        elif e.get("event") == "dispatch_unpaused" and unpaused is not None and isinstance(e.get("program"), str):
            unpaused[e["program"]] = len(ended)
    return ended, installed


def _gone(k, a: dict) -> dict | None:
    """The model that is not there which this Run stopped for last, while the Kernel config still asks for it."""
    gone = a.get("gone_model")
    return gone if gone and agents.still_gone(k.config.raw(), gone) else None


def failure_streak(k, n: int, attempts: list[dict] | None = None, unserved: bool = True) -> dict[str, list[int]]:
    """{program: numbers of the Runs that failed in a row}, listing only programs whose last n counted Runs all failed
    or, with unserved, are paused because their model service was not there; or one of those since the last success
    because its model is gone. A Run counts by the last of these it recorded."""
    attempts = k.runs.all() if attempts is None else attempts
    by_id = {a["id"]: a for a in attempts}
    unpaused: dict[str, int] = {}
    ended, installed = ended_runs(k, unpaused, unserved)
    runs: dict[str, dict[str, tuple[bool, int]]] = {}
    for i, e in enumerate(ended):
        a = by_id.get(e.get("attempt")) or {}
        # The reviewer's model may be the one that is gone: that program is held, not the implementer's.
        program = (a.get("gone_model") or {}).get("program") or (a.get("programs") or {}).get("implementer")
        # Before or after the reopening: the order in the record decides, not the time. Times are to the second,
        # and a reopening and the next failure can fall in the same second (#766).
        # Only the dispatch_unpaused event counts as the unpause, not gates.json's time (#775, see clear).
        if not program or i < unpaused.get(program, 0):
            continue
        status, seq = e.get("status"), runs.setdefault(program, {})
        seq.pop(a["id"], None)
        if status in ("failed", "stopped") and not e.get("refused_by"):
            seq[a["id"]] = (False, a["number"])
        elif status == "succeeded" and (a["id"] in installed or (a.get("project") or {}).get("pr")):
            # A new version swapped in, or an external project's Run delivered its pull request, merged or left open
            # for a person (ADR-0025, merge_projects): both count as success
            seq[a["id"]] = (True, a["number"])
        # Abandoned, or succeeded with no candidate: does not count.
        # Nor a failed Run whose candidate a review refused (refused_by: the Kernel Line's approver or static gate):
        # that is the review working, not the program failing (#780).
    out = {}
    for program, seq in runs.items():
        last = []  # since the last success
        for rid, (ok, num) in seq.items():
            last = [] if ok else [*last, (rid, num)]
        if gone := [num for rid, num in last if _gone(k, by_id[rid])]:
            out[program] = gone
        elif len(last) >= n:
            out[program] = [num for _, num in last[-n:]]
    return out


# ---------------------------------------------------------------- plan quota hits (state/programs.json), the check before a call

def exhausted_until(k) -> dict[str, float]:
    """Programs that hit their plan limit and have not reached their reset time: {adapter name: when it reopens} (ADR-0021's second gate)."""
    now_ = time.time()
    return {name: v["until"] for name, v in _quota_marks(k).items()
            if isinstance(v, dict) and isinstance(v.get("until"), (int, float)) and v["until"] > now_}


def paused_programs(k) -> set[str]:
    """Programs the dispatch gates hold back (limit hit, failed in a row): new Runs are not put on their slots."""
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
        return agents.Unready(f"{supply.program(name).plain} just reported its plan usage used up (or rate limited). It is "
                              f"back at about {plan_usage.when(until).strip()}.", until=until), program
    if capped := adapter.capped(k, a["id"]):
        return capped, program
    limit = k.config.live(cfg).plan_limits or plan_usage.load_limits({})
    why = plan_usage.attempt_block(a, program, limit[program]) if program in limit else ""
    return (agents.Unready(why, fix="raise plan_limits in the Kernel config first"), program) if why else None


# ---------------------------------------------------------------- the person's own pause

def _pause_file(k):
    return k.kernel_dir / "state" / "paused.json"


def person_pause(k) -> dict | None:
    """{"since", "why"} while `sia pause` lasts. A file that cannot be read is a pause too."""
    try:
        data = json.loads(_pause_file(k).read_text())
    except FileNotFoundError:
        return None
    except (OSError, ValueError):
        data = {}
    return {key: str(data.get(key) or "") if isinstance(data, dict) else "" for key in ("since", "why")}


def pause(k, why: str) -> None:
    """Asked for again, it keeps its start and takes the new reason, if there is one."""
    was = person_pause(k) or {}
    _pause_file(k).parent.mkdir(parents=True, exist_ok=True)
    filelock.replace_text(_pause_file(k), json.dumps({"since": was.get("since") or now(), "why": why or was.get("why", "")},
                                                     ensure_ascii=False))
    k.record.event("new_work_paused", None, why=why)


def end_pause(k) -> bool:
    """Whether there was a pause to end."""
    if person_pause(k) is None:
        return False
    _pause_file(k).unlink(missing_ok=True)
    k.record.event("new_work_unpaused", None)
    return True


def pause_text(k) -> str:
    """"" when the person has not paused new work."""
    was = person_pause(k)
    if was is None:
        return ""
    since, why = was["since"][:16].replace("T", " "), was["why"].rstrip(".")
    return (f"You paused new work{f' at {since}' if since else ''}{f' ({why})' if why else ''}: SIA starts nothing new. "
            "`sia unpause` ends it.")


# ---------------------------------------------------------------- the dispatch gates

def paused(k, cfg, picking_gate: Gate | None) -> dict[str, Gate]:
    """Programs whose dispatch is paused now, and why. The caller passes the picking gate (kernel/picking.py's gate, or None to leave it out)."""
    out: dict[str, Gate] = {}
    for program, until in exhausted_until(k).items():
        out[program] = Gate(program, "quota", f"{supply.program(program).plain} reported its plan usage used up (or rate limited)",
                            f"It reopens by itself at about {_when(until)}, and work that stopped for it carries on then", until)
    n = getattr(cfg, "pause_after_failures", DEFAULT_PAUSE_AFTER_FAILURES)
    attempts = k.runs.all()
    failing = failure_streak(k, n, attempts)
    without_outages = failure_streak(k, n, attempts, unserved=False) if failing else {}
    for program, numbers in failing.items():
        why = (f"the last {n} Runs with {supply.program(program).plain} (Runs {', '.join(map(str, numbers))}) all failed "
               "or stopped without their model service")
        recover = "Read the reasons, then run `sia unpause` to reopen dispatch"
        if gone := next((_gone(k, a) for a in attempts if a["number"] == numbers[-1]), None):
            why = f"the model {gone['model']} is not there, as its endpoint itself answered (Run {numbers[-1]})"
            recover = (f"{gone['fix']}, and it reopens by itself. If the endpoint offers this model again, run `sia resume "
                       f"{numbers[-1]}`, and `sia unpause` to reopen it before that Run is done")
        out.setdefault(program, Gate(program, "failures", why, recover, None, outage=program not in without_outages))
    if picking_gate is not None:
        out[picking_gate.program] = picking_gate
    return out


def blocked_slots(team, busy: set[int], capacity: int, gates: dict[str, Gate]) -> tuple[list[int], list[int]]:
    """The free slots, as (usable, held back by a gate)."""
    usable, held = [], []
    for i in range(capacity):
        if i in busy:
            continue
        pair = team.slots[i % len(team.slots)]
        (held if any(pair[r] in gates for r in agents.ROLES) else usable).append(i)
    return usable, held


def text(g: Gate) -> str:
    what = g.what or f"new work for {supply.program(g.program).plain}"
    return f"SIA paused {what}: {g.why}. Work in progress finishes as usual. {g.recover}."


def resumed_text(program: str) -> str:
    return "SIA picks its own work again." if program == PICKING else f"Dispatch to {supply.program(program).plain} reopened."


def status_lines(k, cfg, picking_gate: Gate | None) -> str:
    gates = paused(k, cfg, picking_gate)
    return "\n".join(text(g) for g in gates.values())


def _when(ts: float) -> str:
    return plan_usage.when(ts).strip() if ts > time.time() else "now"
