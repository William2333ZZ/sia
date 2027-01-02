"""Dispatch gates (ADR-0021): with no one watching, pause new work only on a real problem; never cut off a Run in progress.

Kept per program (one Line, one program: Claude Code, Codex); one program paused does not touch the other. Three gates:

- Failed in a row (kind "failures"): the last N Runs this program ended (Kernel config pause_after_failures,
  default 5) all failed (a refused candidate counts). Runs the decision maker abandoned, and Runs that succeeded with
  no candidate to swap in, do not count and do not break the count.
  A Run paused because its model service was not there counts too, once however often it tries again, until it ends:
  an outage must not run through the whole queue. This gate does not hold such Runs back (kernel/resuming.py): each
  tries again by itself, and the first that succeeds breaks the count, which reopens dispatch. Nor does it hold back a Run
  that something else stopped since, unless failed Runs alone would have closed it.
  A Run paused because its model is gone closes the gate alone: the next one would end the same. It holds the program
  whose model it is, until a Run succeeds, that one maybe, or the Kernel config asks for another model or at another address.
  Nor does a Kernel Line Run whose candidate the approver or the static gate refused (#780).
  The decision maker runs `sia unpause` to reopen it; the count starts over after that.
- Plan limit hit (kind "quota"): a call reports its plan usage used up or rate limited. That Run is treated as
  stopped (kernel.supervisor). The program reopens by itself at the reset time (fifteen minutes later if unknown),
  and the dispatcher carries on the Runs that stopped for it. The decision maker is told that it reopened when a call has gone
  through: a time that nobody gave is a guess, and a used-up credit may last for days.
- Login not working (kind "login"): it is on record as that (kernel/login_check.py). The program reopens by itself once a look
  finds nothing wrong, and the dispatcher carries on the Runs that stopped for it. The decision maker is told that it works again
  when a call has gone through, or at once when they changed something themselves.

One Order failing again and again is not handled here: SIA tries it once more by itself at most, then the Kernel withdraws
its approval and adds sia-failed, and only a person's yes has it done again (order_queue.settle_item). Plan usage readings
are only shown to a person; no decision here uses them.

SIA's own picking (ADR-0024) stopping to wait for a person is a gate here too, named "picking" rather than a program.
kernel/picking.py decides whether it stops; how the decision maker is told and how it reopens (`sia unpause`) are the
same as for the gates above. It holds back no slot.

`sia pause` is the person's own pause of new work, for every program (`person_pause`). It is no Gate: a Gate also holds
back Runs that would carry on by themselves, and this one leaves everything in work alone.

Little room on the disk of the home (`little_room`) holds back new work of every program too, until there is more.
"""

from __future__ import annotations

import json
import shutil
import time
from dataclasses import dataclass

from kernel import agents, filelock, limits, login_check, plan_usage, supply
from kernel.records import Follower, brief, follow, now

DEFAULT_PAUSE_AFTER_FAILURES = 5
# The gate of SIA picking its own work (kernel/picking.py, whose Runs carry the same kind).
PICKING = "picking"
LIFTED = "picking-inputs"  # `by` in the event of a pause for empty rounds that lifted by itself (picking.maybe_start)


@dataclass(frozen=True)
class Gate:
    program: str          # adapter name ("claude-code", "codex"; in tests "fake", "fake-codex")
    kind: str             # "failures" / "quota" / "login"
    why: str              # plain words: which gate, and the numbers behind it
    recover: str          # plain words: how it reopens
    until: float | None   # reopens by itself at this time; None means it waits for the decision maker
    what: str = ""        # what is paused; empty means "new work for this program"
    outage: bool = False  # "failures" only: open but for the Runs whose model service, or model, was not there
    trying: bool = False  # "login" only: open, and the next call tells whether it works
    gone: bool = False    # "failures" only: for a model that is not there, which the Kernel config names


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


def cleared_at(k, name: str) -> str:
    """When gate name was last reopened, by the state (clear). "" if it never was."""
    return _load(k).get("cleared", {}).get(name, "")


def _update(k, key: str, change) -> None:
    with filelock.rewriting(_file(k), lambda: _load(k)) as data:
        data[key] = change(dict(data.get(key, {})))


def ended_before_clear(k, name: str, lifted: bool = True) -> set[str]:
    """Runs that ended before gate name was last reopened: they no longer count after the reopening. lifted=False: only a
    reopening that somebody decided on counts, not a pause that lifted by itself (picking.maybe_start)."""
    log = follow(k, Ended)
    ended = [(i, e) for i, e in enumerate(log.ends) if e["event"] == "attempt_ended"]
    if name in log.reopened:
        # As in failure_streak, the order in the record decides, not the time: times are to the second, and a
        # reopening and the next end can fall in the same second (#779)
        return {e.get("attempt") for i, e in ended if i < (log.reopened if lifted else log.decided).get(name, 0)}
    # No reopening event for this gate in the record (only the time in the state): go by the time, as before
    at = cleared_at(k, name)
    return {e.get("attempt") for _, e in ended if str(e.get("time", "")) <= at} if at else set()


def clear(k, programs: list[str]) -> None:
    """Write the time of an unpause into gates.json, after its dispatch_unpaused event is in the record (#775).

    A program's failure streak counts from that event alone (failure_streak): nothing in this Kernel reads this time
    for a streak, so an unpause cut short between the two writes still holds. The time is still read by picking's
    gate (ended_before_clear, under "picking") and by older Kernels' failure_streak: keep writing it."""
    _update(k, "cleared", lambda c: {**c, **{p: now() for p in programs}})


def _trouble(g: Gate) -> str:
    """The trouble behind a gate. A pause after failures that waits for a model service, or for a model, is another one than the same
    pause once it waits for the person, who has to do something else then."""
    return "gone" if g.gone else "outage" if g.outage else g.kind


def _troubles(k, closed: dict) -> dict[str, dict[str, float]]:
    """{program: {trouble: since}}: all that holds each program, also what stands behind the trouble that its gate names. A login or a
    quota lasts until a call has proved it. An outage and a missing model come and go in turns, so both last until the gate opens.
    since: when a quota was used up, which tells one from the next; 0 for the others."""
    quotas = {p: mark for p, mark in _quota_marks(k).items() if isinstance(mark, dict)}
    failing = failed_in_a_row(k)
    out = {p: {_trouble(g): 0} for p, g in closed.items()}
    for kind, programs in (("login", login_check.broken(k).keys() | login_check.unproved(k).keys()), ("quota", quotas),
                           ("failures", failed_in_a_row(k, unserved=False)), ("outage", failing), ("gone", failing)):
        for p in programs:
            out.setdefault(p, {})[kind] = quotas[p].get("since", 0) if kind == "quota" else 0
    return out


def announce(k, closed: dict) -> tuple[list[Gate], list[str]]:
    """Compare with what the decision maker was last told: (newly closed gates, programs reopened). Kept in the
    state, so a dispatcher restart (a Kernel switch) does not repeat it. A trouble that they were told of is no news until it is
    over, also when another one holds the program for a while."""
    state, lasts = _load(k), _troubles(k, closed)
    told, heard = state.get("told", {}), state.get("heard", {})  # {program: trouble}, which older Kernels read too, and as _troubles
    known = {p: {kind: lasts.get(p, {}).get(kind, "over"), **heard.get(p, {})} for p, kind in told.items()}
    still = {p: {kind: since for kind, since in kinds.items() if lasts.get(p, {}).get(kind) == since} for p, kinds in known.items()}
    new = [g for p, g in closed.items() if _trouble(g) not in still.get(p, {})]
    reopened = [p for p, kinds in still.items() if p not in closed and not kinds]
    for p, g in closed.items():
        still.setdefault(p, {})[_trouble(g)] = lasts[p][_trouble(g)]
    heard_now = {p: kinds for p, kinds in still.items() if kinds}
    shows = {p: _trouble(closed[p]) if p in closed else [*kinds][0] for p, kinds in heard_now.items()}
    if (shows, heard_now) != (told, heard):
        _update(k, "told", lambda _: shows)
        _update(k, "heard", lambda _: heard_now)
    return new, reopened


SILENCE_IS_NEWS = 86400  # seconds after which the person hears again that a model service gives no answer


def tell_of_silence(k, program: str) -> bool:
    """Whether the person is to hear now that this program's model service gives no answer. They do once a day at most, however
    many Runs wait for it and however often it comes and goes, because SIA goes on trying by itself."""
    since = time.time() - _load(k).get("silent", {}).get(program, 0)
    if 0 <= since < SILENCE_IS_NEWS:  # below 0 the clock was set back
        return False
    _update(k, "silent", lambda last: {**last, program: time.time()})  # not rounded: that can be later than now
    return True


class Ended(Follower):
    """The Runs that ended, and what a count of them goes by, in the order of the record."""

    KINDS = ("attempt_ended", "attempt_paused", "version_installed", "dispatch_unpaused")

    def forget(self) -> None:
        self.ends: list[dict] = []  # attempt_ended, and each attempt_paused for a model service that was not there
        self.installed: set[str] = set()  # the Runs whose version was swapped in
        self.reopened: dict[str, int] = {}  # {gate: how many of ends came before its last reopening}
        self.decided: dict[str, int] = {}  # the same, of the last one that somebody decided on

    def take(self, e: dict) -> None:
        kind = e["event"]
        if kind == "attempt_ended" or (kind == "attempt_paused" and e.get("stop_kind") in ("model", "model_gone")):
            self.ends.append(e)
        elif kind == "version_installed":
            self.installed.add(e.get("attempt"))
        elif kind == "dispatch_unpaused" and isinstance(e.get("program"), str):
            self.reopened[e["program"]] = len(self.ends)
            if e.get("by") != LIFTED:
                self.decided[e["program"]] = len(self.ends)


def _gone(k, a: dict) -> dict | None:
    """The model that is not there which this Run stopped for last, while the Kernel config still asks for it."""
    gone = a.get("gone_model")
    return gone if gone and agents.still_gone(k.config.raw(), gone) else None


def failure_streak(k, n: int, attempts: list[dict] | None = None, unserved: bool = True) -> dict[str, list[int]]:
    """{program: numbers of the Runs that failed in a row}, listing only programs whose last n counted Runs all failed
    or, with unserved, are paused because their model service was not there; or one of those since the last success
    because its model is gone. A Run counts by the last of these it recorded. attempts: every Run, when the caller has
    them; without, they are read only when a record changed."""
    if attempts is None:
        return k.runs.kept(("failure_streak", n, unserved), (follow(k, Ended).changes, k.config.raw()),
                           lambda: failure_streak(k, n, k.runs.all(), unserved))
    by_id = {a["id"]: a for a in attempts}
    log = follow(k, Ended)
    runs: dict[str, dict[str, tuple[bool, int]]] = {}
    for i, e in enumerate(log.ends):
        if e["event"] == "attempt_paused" and not unserved:
            continue
        a = by_id.get(e.get("attempt")) or {}
        # The reviewer's model may be the one that is gone: that program is held, not the implementer's.
        program = (a.get("gone_model") or {}).get("program") or (a.get("programs") or {}).get("implementer")
        # Before or after the reopening: the order in the record decides, not the time. Times are to the second,
        # and a reopening and the next failure can fall in the same second (#766).
        # Only the dispatch_unpaused event counts as the unpause, not gates.json's time (#775, see clear).
        if not program or i < log.reopened.get(program, 0):
            continue
        status, seq = e.get("status"), runs.setdefault(program, {})
        seq.pop(a["id"], None)
        if status in ("failed", "stopped") and not e.get("refused_by"):
            seq[a["id"]] = (False, a["number"])
        elif status == "succeeded" and (a["id"] in log.installed or (a.get("project") or {}).get("pr")):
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
    return {name: v["until"] for name, v in _used_up(_quota_marks(k)).items()}


def _used_up(marks: dict) -> dict[str, dict]:
    """The same programs, each with what mark_exhausted wrote."""
    now_ = time.time()
    return {name: v for name, v in marks.items()
            if isinstance(v, dict) and isinstance(v.get("until"), (int, float)) and v["until"] > now_}


def failed_in_a_row(k, unserved: bool = True) -> dict[str, list[int]]:
    """failure_streak, as many in a row as the Kernel config says, or as it would say if it can be read again."""
    try:
        n = k.config.checked().pause_after_failures
    except limits.ConfigError:
        n = DEFAULT_PAUSE_AFTER_FAILURES
    return failure_streak(k, n, unserved=unserved)


def paused_programs(k) -> set[str]:
    """Programs the dispatch gates hold back (limit hit, failed in a row, no login): new Runs are not put on their slots."""
    return set(exhausted_until(k)) | set(failed_in_a_row(k)) | set(login_check.held(k))


def _quota_marks(k) -> dict:
    try:
        return json.loads(_programs_file(k).read_text())
    except (OSError, ValueError):
        return {}


def mark_exhausted(k, program: str, a: dict, text: str, until: float) -> None:
    with filelock.rewriting(_programs_file(k), lambda: _quota_marks(k)) as data:
        was = data.get(program)
        data[program] = {"until": until, "attempt": a["id"], "said": brief(text, 300),
                         "since": was.get("since", 0) if isinstance(was, dict) else round(time.time(), 3)}
    k.record.event("program_exhausted", a["id"], program=program, output=brief(text, 300))


def call_ended(k, program: str, ending: str, result: agents.CallOutcome, seconds: float) -> None:
    """What the end of a call says of its program's login and quota. Everything that calls a program says so here. A quota whose time
    is over is there again once a call ended as it should, or brought something before it is used up anew. Before that call nobody
    knew it."""
    login_check.went_through(k, program, ending, result, seconds)

    def over(marks: dict) -> bool:
        return program in marks.keys() - _used_up(marks).keys()
    if (ending == "ok" or (result.tokens or {}).get("output")) and over(_quota_marks(k)):
        with filelock.rewriting(_programs_file(k), lambda: _quota_marks(k)) as data:
            if over(data):  # else another call was refused just now
                del data[program]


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


# ---------------------------------------------------------------- room on the disk

LEAST_FREE_BYTES = 2 * 1024 ** 3  # a few workspaces, each a copy of a repository, and what a program unpacks for its call


def little_room(k) -> str:
    """Why nothing new starts for want of room on the disk of the home; "" when there is enough, or nobody can say. Without it a Run
    ends in errors that do not name the disk, and SIA cannot write its own records."""
    try:
        free = shutil.disk_usage(k.home).free
    except OSError:
        return ""
    return "" if free >= LEAST_FREE_BYTES else (
        f"New work waits: only {free * 10 // 1024 ** 3 / 10} GB are free on the disk, and SIA starts nothing new under "
        f"{LEAST_FREE_BYTES // 1024 ** 3} GB.")


# ---------------------------------------------------------------- the dispatch gates

def paused(k, cfg, picking_gate: Gate | None) -> dict[str, Gate]:
    """Programs whose dispatch is paused now, and why. The caller passes the picking gate (kernel/picking.py's gate, or None to leave it out)."""
    out = {program: g for program, g in logins(k).items() if not g.trying}
    for program, mark in _used_up(_quota_marks(k)).items():
        said = str(mark.get("said") or "").rstrip(".")
        out.setdefault(program, Gate(
            program, "quota", f"{supply.program(program).plain} reported its plan usage used up (or rate limited)" + (f": {said}" if said else ""),
            f"It is asked again at about {_when(mark['until'])}, and once it answers, all of its work carries on by itself", mark["until"]))
    n = getattr(cfg, "pause_after_failures", DEFAULT_PAUSE_AFTER_FAILURES)
    rests_on = follow(k, Ended).changes, k.config.raw()
    for program, g in k.runs.kept(("failures", n), rests_on, lambda: _failures(k, n)).items():
        out.setdefault(program, g)
    if picking_gate is not None:
        out[picking_gate.program] = picking_gate
    return out


def logins(k) -> dict[str, Gate]:
    """The programs whose login is on record as not working. Before the other gates: only a person can repair it."""
    out = {}
    for program, note in sorted(login_check.broken(k).items()):
        fix, trying = " ".join(login_check.what_to_do(k, program).split()).rstrip("."), "tried" in note
        out[program] = Gate(
            program, "login", f"the login of {supply.program(program).plain} does not work: {login_check.said(k, program)}",
            fix if trying else f"{fix}. The running SIA looks again by itself, every five minutes at first and at least once an hour, "
                               "and work that stopped for it carries on once it works; if SIA is not running, `sia serve` starts it",
            None, trying=trying)
    return out


def _failures(k, n: int) -> dict[str, Gate]:
    """{program: its gate}, for the programs whose Runs failed in a row."""
    out, attempts = {}, k.runs.all()
    failing = failure_streak(k, n, attempts)
    without_outages = failure_streak(k, n, attempts, unserved=False) if failing else {}
    for program, numbers in failing.items():
        outage = program not in without_outages
        counted = numbers if outage else without_outages[program]
        why = (f"the last {n} Runs with {supply.program(program).plain} (Runs {', '.join(map(str, counted))}) all failed"
               f"{' or stopped without their model service' if outage else ''}")
        recover = ("Dispatch reopens by itself when one of the Runs that only lost their model service succeeds, or sooner by `sia unpause`"
                   if outage else "Read the reasons, then run `sia unpause` to reopen dispatch")
        gone = next((_gone(k, a) for a in attempts if a["number"] == numbers[-1]), None) if outage else None
        if gone:
            why = f"the model {gone['model']} is not there (Run {numbers[-1]})"
            recover = (f"{gone['fix']}, and it reopens by itself. SIA also asks for that model again now and then. If it comes back, this "
                       f"reopens when Run {numbers[-1]} is done, or sooner by `sia unpause`")
        out[program] = Gate(program, "failures", why, recover, None, outage=outage, gone=bool(gone))
    return out


def text(g: Gate) -> str:
    if g.trying:
        return f"{g.why[:1].upper()}{g.why[1:]}. {g.recover}."
    what = g.what or f"new work for {supply.program(g.program).plain}"
    return f"SIA paused {what}: {g.why}. Work in progress finishes as usual. {g.recover}."


def resumed_text(program: str) -> str:
    return "SIA picks its own work again." if program == PICKING else f"Dispatch to {supply.program(program).plain} reopened."


def status_lines(k, cfg, picking_gate: Gate | None) -> str:
    gates = {**logins(k), **paused(k, cfg, picking_gate)}
    return "\n".join(text(g) for g in gates.values())


def _when(ts: float) -> str:
    return plan_usage.when(ts).strip() if ts > time.time() else "now"
