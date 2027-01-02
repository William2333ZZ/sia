"""A paused Run carries on by itself when what stopped it has gone away and carrying on cannot make things worse (ADR-0033).

One question, one place. `decide(run, now)` takes a Run record and what is true right now and says whether the Run
carries on now, later by itself, or only when a person says so, with a plain reason. It reads nothing and writes
nothing. The serve loop (kernel/parallel.py) acts on it for the causes in COUNTED; Runs waiting for a plan window,
a seat or a login keep their own loops there, unchanged since #38, ADR-0027 and #22, and `decide` only says so.
The keeper (ADR-0026) and `sia status` take their reasons from it.

Below `decide` sits everything that is not the decision: reading the facts it needs (the event log, the
guard's mark, whether GitHub answers) and writing down an automatic resume (one entry in the Run record, one event).
What stopped a Run is written at the moment it stops, as the record's `stop_kind`: the code that stops it is the
only code that knows.
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field, replace
from datetime import datetime
from typing import Mapping

from kernel import agents, decision, desks, gates, kernel_flow, kernels, plan_usage, project_tree, runs, supply, workflow_host
from kernel.limits import ConfigError
from kernel.records import Follower, follow


def person_reason(reason) -> bool:
    """Whether these are the words for a person's stop. What counts first is the Run's `stop_kind`."""
    return str(reason or "").startswith(runs.BY_PERSON)


def reason_text(a: dict) -> str:
    """A Run's reason as the person who decides reads it. An agent can have written it, unless the Run was stopped or given up."""
    reason, them = a.get("reason") or "", "The decision maker "
    if reason.startswith(runs.BY_PERSON):
        return f"You stopped it.{reason.removeprefix(runs.BY_PERSON)}"
    return f"You {reason.removeprefix(them)}" if runs.is_abandoned(a) and reason.startswith(them) else reason


# What stopped a Run (`stop_kind`), when the dispatcher may carry it on by itself.
# plan / seat / login: carried on by the dispatcher's own loops since #38, ADR-0027 and #22 (kernel/parallel.py);
#   they wait for a condition, not a fix, and nothing here changes when or how.
# crash / service / github / word / model / model_gone: ADR-0033, decided here. The last two are its model service's doing, which was not
#   there or did not have the model: these are tried again as often as it takes. Each other one uses up one of the Run's automatic resumes.
WAITS = ("plan", "seat", "login")
COUNTED = ("crash", "service", "github", "word", "model", "model_gone")
THE_SERVICE = ("model", "model_gone")
CAUSE_PLAIN = {
    "answered": "everything it waited for is answered",
    "plan": "waiting for the plan usage to reset",
    "seat": "waiting for a seat",
    "login": "waiting for the login to work again",
    "crash": "SIA's Kernel process exited by accident",
    "service": "the system ended the dispatcher (service restart, shutdown)",
    "github": "GitHub cannot be reached",
    "word": "the Kernel config was wrong or could not be read, so nobody could tell whether everyone may read what SIA writes",
    "model": "its model service was not available",
    "model_gone": "its model is not there",
}
PERSON_PLAIN = ("the decision-maker stopped it (`sia stop`, or Ctrl-C or closing the terminal of `sia serve`). "
                "A person decides whether to carry on: `sia resume` or `sia abandon`")
GUARD_PLAIN = "the guard's emergency stop (`guard stop`) ended it. A person decides whether to carry on: `sia resume` or `sia abandon`"
MOST_REST = 1800  # seconds between two automatic resumes, unless self_resume.backoff_seconds itself is longer
LEAST_REST = 60  # the same once there were self_resume.max_per_run of them, however short backoff_seconds is
# The same GitHub probe is not repeated for this long (seconds); a failed one is tried again after it.
PROBE_SECONDS = 30


# ====================================================================== settings (kernel config "self_resume")

@dataclass(frozen=True)
class Settings:
    enabled: bool = True
    max_per_run: int = 3
    backoff_seconds: float = 60


def settings(raw: dict) -> tuple[Settings, str]:
    """The kernel config's `self_resume`. Written wrong means off, with a plain hint on how to fix it."""
    spec = raw.get("self_resume") if isinstance(raw, dict) else None
    if spec is None:
        return Settings(), ""
    off, tail = Settings(enabled=False), "; self-resume is off now."
    if not isinstance(spec, dict):
        return off, "self_resume in the Kernel config must be an object, for example {\"enabled\": false}" + tail
    unknown = sorted(set(spec) - set(Settings.__dataclass_fields__))
    if unknown:
        return off, (f"self_resume in the Kernel config has unknown settings: {', '.join(unknown)}"
                     f" (known: {', '.join(Settings.__dataclass_fields__)})" + tail)
    enabled = spec.get("enabled", True)
    if not isinstance(enabled, bool):
        return off, f"self_resume.enabled in the Kernel config is {enabled!r}; it can only be true or false" + tail
    cap = spec.get("max_per_run", Settings.max_per_run)
    if isinstance(cap, bool) or not isinstance(cap, int) or cap < 0:
        return off, f"self_resume.max_per_run in the Kernel config is {cap!r}; it must be a whole number of 0 or more" + tail
    wait = spec.get("backoff_seconds", Settings.backoff_seconds)
    if isinstance(wait, bool) or not isinstance(wait, (int, float)) or wait < 0:
        return off, f"self_resume.backoff_seconds in the Kernel config is {wait!r}; it must be a number of 0 or more (seconds)" + tail
    return Settings(enabled, cap, float(wait)), ""


def backoff(done: int, s: Settings) -> float:
    """How long after the last automatic resume the next one may happen: none before the first, then backoff_seconds, then four
    times as long each time, up to MOST_REST (60 s, 4 min, 16 min, 30 min with the defaults)."""
    rest = 0.0 if done <= 0 else min(s.backoff_seconds * 4 ** min(done - 1, 9), max(MOST_REST, s.backoff_seconds))
    return rest if done < s.max_per_run else max(rest, LEAST_REST)


# ====================================================================== the decision

@dataclass(frozen=True)
class Now:
    """What is true right now, gathered by the caller."""
    time: float
    settings: Settings = Settings()
    can_start: bool = False                  # the dispatcher checked this round that a new worker would come up
    closed: frozenset = frozenset()          # programs a dispatch gate holds (ADR-0021)
    failing: frozenset = frozenset()         # those of closed held for failing in a row
    outage: frozenset = frozenset()          # those of failing that failed Runs alone would not have closed
    asked: frozenset = frozenset()           # Runs with open decision-maker items
    holding: frozenset = frozenset()         # Kernel Line Runs held for an approval or the guard (ADR-0023)
    person: frozenset = frozenset()          # Runs a person stopped with `sia stop` and did not have go on since
    requested: frozenset = frozenset()       # Runs somebody had go on (`sia resume`), which wait for a free seat
    baseless: frozenset = frozenset()        # Kernel Line Runs that change a Kernel which the guard took out of use
    halted: bool = False                     # the guard's "stopped" mark is there (`guard stop`, ADR-0023)
    gone: frozenset = frozenset()            # Runs whose missing model the Kernel config still asks for
    github: Mapping[str, bool] = field(default_factory=dict)  # probe_key -> did a probe just now succeed


@dataclass(frozen=True)
class Verdict:
    when: str            # "now"; "later" (by itself, once a condition holds); "check" (Resumer._probe first); "person"
    cause: str           # a CAUSE_PLAIN key, or person / guard / limit / waiting / other
    why: str             # plain words for the person and the keeper
    news: bool = False  # a person has to hear of it (Resumer.hand_over): it stopped again after its automatic resumes, or it reached a limit

    @property
    def resume(self) -> bool:
        return self.when == "now"

    @property
    def by_itself(self) -> bool:
        return self.when != "person"


def decide(a: dict, now: Now) -> Verdict:
    """Whether this paused Run carries on by itself, and why."""
    rid = a["id"]
    if runs.is_waiting(a):
        if rid in now.asked or rid in now.holding:
            return Verdict("person", "waiting", "it waits for the decision maker's answer or approval; once answered, the Kernel carries it on by itself")
        return Verdict("now", "answered", CAUSE_PLAIN["answered"])
    if rid in now.requested:
        return Verdict("later", "seat", CAUSE_PLAIN["seat"])
    if runs.is_limit_reached(a):
        return Verdict("person", "limit", "it reached its limit. A person raises the limit first, then runs `sia resume`", True)
    if not runs.is_stopped(a):
        return Verdict("person", "other", "it is not stopped part-way")
    kind = a.get("stop_kind") or ""
    if kind in WAITS:  # the dispatcher's own loops carry these on, as before ADR-0033
        return Verdict("later", kind, CAUSE_PLAIN[kind])
    if kind == "guard":
        return Verdict("person", "guard", GUARD_PLAIN)
    if rid in now.person or kind == "person" or (kind != "service" and person_reason(a.get("reason"))):
        return Verdict("person", "person", PERSON_PLAIN)
    if rid in now.baseless:
        return Verdict("person", "kernel", "it changes a Kernel that the guard took out of use, so its change could not be put in. "
                                           "`sia abandon` gives it up, and its Order can be done again", True)
    if kind not in COUNTED:
        return Verdict("person", "other", "the Kernel did not say why it stopped. A person reads the reason and decides: `sia resume` or `sia abandon`")
    plain, s = CAUSE_PLAIN[kind], now.settings
    if not s.enabled:
        return Verdict("person", kind, f"{plain}; self-resume is off (self_resume.enabled is false in the Kernel config), waiting for your `sia resume`")
    if now.halted:
        return Verdict("later", kind, f"{plain}; someone stopped all of SIA (`sia stop` or `guard stop`). It does not carry on by itself until "
                                      "that is lifted")
    # A Run its model service stopped goes on past the failure gate: such stops close it, and only a success opens it. Unless failed Runs
    # alone would have closed it, no interrupted Run waits for it: a restart may have stopped the very Runs that it counts, after their
    # service was back.
    closed = now.closed - (now.failing if kind in THE_SERVICE else now.outage)
    held = sorted(p for p in (a.get("programs") or {}).values() if p in closed)
    if held:
        return Verdict("later", kind, f"{plain}; dispatch to {supply.program(held[0]).plain} is paused now. It carries on when that gate opens")
    done = counted(a, kind)
    used_up = len(done) >= s.max_per_run
    if used_up and (kind not in THE_SERVICE or not s.max_per_run):
        return Verdict("person", kind, f"{plain}; the Kernel has resumed it {len(done)} times by itself. Stopped again, it goes to a person: "
                                       "`sia resume` or `sia abandon`", used_up)
    gone = a["gone_model"] if rid in now.gone else None
    due = float(done[-1].get("at") or 0) + backoff(len(done), s) if done and (gone or kind != "model_gone") else 0.0
    if due > now.time:
        return Verdict("later", kind, f"{plain}; at about {plan_usage.when(due).strip()} it carries on by itself (resume {len(done) + 1})"
                       + (f". {gone['fix']}, and it carries on at once" if gone else ""), used_up)
    if kind in ("github", "word"):
        answered = now.github.get(probe_key(a))
        if not answered:
            why = ("it carries on once that is put right and GitHub answers" if kind == "word" else
                   "first check whether GitHub can be reached" if answered is None else
                   "GitHub still cannot be reached. It carries on once it can")
            return Verdict("check" if answered is None else "later", kind, f"{plain}; {why}")
    if not now.can_start:
        return Verdict("later", kind, f"{plain}; it carries on once the dispatcher has checked it can start a new supervisor (login, config)", used_up)
    return Verdict("now", kind, plain, used_up)


def counted(a: dict, cause: str) -> list[dict]:
    """The Run's automatic resumes that count when this stopped it. For its model service those since its last call that went through: they have
    no cap unless it is 0, because another try costs nothing while the service is away. Else all the others together, which have one."""
    ours = cause in THE_SERVICE
    went = max((n for n, c in enumerate(a.get("calls") or [], 1) if c.get("outcome") == "ok"), default=0) if ours else 0
    return [x for x in a.get("self_resumed") or [] if isinstance(x, dict) and x.get("cause") in COUNTED
            and (x["cause"] in THE_SERVICE) == ours and x.get("calls", 0) >= went]


def unanswered(k, a: dict) -> bool:
    """Whether this stopped Run's model service gave it no answer in as many tries as another cause gets in all. SIA goes on trying."""
    return runs.is_stopped(a) and a.get("stop_kind") == "model" and len(counted(a, "model")) >= settings(k.config.raw())[0].max_per_run


def probe_key(a: dict) -> str:
    """Whose GitHub a GitHub stop waits for: an external project's repository, else the desk its work item is on."""
    project = a.get("project")
    if isinstance(project, dict):
        return f"project:{project.get('name')}"
    at = desks.where(a)
    return at[0] if at else desks.SIA


# ====================================================================== facts from the event log and the guard

def when(text) -> float:
    """A time written in an event or a guard mark, as seconds. Unreadable is +inf: counts as "just now", which
    holds Runs for a person rather than resuming them."""
    try:
        return datetime.fromisoformat(text).timestamp() if isinstance(text, str) else float("inf")
    except ValueError:
        return float("inf")


def guard_halted(k) -> bool:
    """Is the guard's "stopped" mark there? `guard stop`, and `sia stop` with the guard installed, leave it;
    `guard resume` removes it (ADR-0023)."""
    return (k.kernel_dir / "guard" / "stopped").exists()


def ended_by_guard(k, a: dict) -> bool:
    """Did the guard's hard stop end this Run? Asked when the Kernel records the Run as stopped
    (k.runs.end_segment), so the answer is a fact of that moment, not a comparison of when the Run started: yes while its mark is
    there. The same mark of a `sia stop` does not count: that ends the Runs itself.
    Also yes when the guard had to kill the Run's processes outright and nobody recorded the stop before
    `guard resume`: then the Run's record was last written before that resume, because nothing writes a Run's record
    while the guard holds everything stopped. An unreadable resume time counts as "just now" (a person decides)."""
    if guard_halted(k) and not k.stopped_by_sia():
        return True
    try:
        text = (k.kernel_dir / "guard" / "last-stop.json").read_text(encoding="utf-8")
        written = (k.state_dir / f"{a['id']}.json").stat().st_mtime
    except OSError:
        return False
    try:
        data = json.loads(text)
    except ValueError:
        data = None
    last = data if isinstance(data, dict) else {}
    return written <= when(last.get("resumed_at")) + 1  # guard times have one-second resolution


class History(Follower):
    """What people said of each Run, with `sia stop` and `sia resume`, and whether it still holds: by the order of the events, not
    their times. A word to go on stands nowhere else, so no process has to take it back, an older Kernel's either."""

    KINDS = ("attempt_started", "attempt_resumed", "attempt_paused", "attempt_ended", "resume_requested", "stop_requested",
             "abandon_requested")

    def forget(self) -> None:
        self.person: set[str] = set()   # a person stopped it and did not have it go on since
        self.at_work: set[str] = set()  # it went on, and its next pause or end is not in the log yet
        # Somebody had it go on, in the order asked. Over with its next pause or end; True: the log has yet to tell the pause that they
        # saw in its record, and that one does not count.
        self.requested: dict[str, bool] = {}

    def take(self, e: dict) -> None:
        kind, rid = e.get("event"), e.get("attempt")
        if not rid:
            return  # `sia stop` while no Run was at work
        if kind in ("stop_requested", "abandon_requested"):  # the second also when the command was cut off before it was done
            self.person.add(rid)
            self.requested.pop(rid, None)
        elif kind == "resume_requested":
            self.person.discard(rid)
            self.requested[rid] = rid in self.at_work
        elif kind in ("attempt_started", "attempt_resumed"):
            self.person.discard(rid)
            self.at_work.add(rid)
            if rid in self.requested:
                self.requested[rid] = False  # that pause is over, also when a killed process never told it
        else:
            self.at_work.discard(rid)
            if self.requested.get(rid):
                self.requested[rid] = False
            else:
                self.requested.pop(rid, None)


def _paused(attempts) -> list[dict]:
    return [a for a in attempts if runs.is_pending(a)]


def _now(k, paused: list[dict], asked, can_start: bool, closed, github) -> Now:
    raw = k.config.raw()
    s, _ = settings(raw)
    gone = frozenset(a["id"] for a in paused if a.get("gone_model") and agents.still_gone(raw, a["gone_model"]))
    person = follow(k, History).person & {a["id"] for a in paused}
    baseless = frozenset(a["id"] for a in paused if kernels.taken_out(k, (a.get("kernel_line") or {}).get("base")))
    holding = {a["id"] for a in paused if runs.is_waiting(a) and kernel_flow.holding(k, a)}
    failing = frozenset(p for p in closed if closed[p].kind == "failures")
    outage = frozenset(p for p in failing if closed[p].outage)
    return Now(time.time(), s, can_start, frozenset(closed), failing, outage, frozenset(asked), frozenset(holding),
               frozenset(person), frozenset(requested(k)), baseless, guard_halted(k), gone, dict(github))


def verdicts(k, attempts: list[dict], asked) -> dict[str, Verdict]:
    """Every paused Run's verdict, for a one-off look (`sia status`, the keeper).
    Whether a worker would start and whether GitHub answers are not checked: they only move a Run between
    "now" and "later", never to a person."""
    paused = _paused(attempts)
    if not paused:
        return {}
    now = _now(k, paused, set(asked), True, (), {})
    return {a["id"]: decide(a, now) for a in paused}


def shown(k, attempts: list[dict]) -> list[dict]:
    """These records as the person who decides reads them now: a stopped Run that carries on by itself says so (goes_on), not that it
    waits for them, and what they did themselves is told to them as "you"."""
    seen = verdicts(k, attempts, ())
    return [{**a, "goes_on": runs.is_stopped(a) and seen[a["id"]].by_itself, "reason": reason_text(a)} for a in attempts]


# ====================================================================== `sia resume`

def request(k, paused: list[dict], by: str = "decision_maker") -> None:
    """Have these Runs go on. That holds until the Run pauses or ends again, whatever ends before its new process has it."""
    for a in paused:
        if by == "decision_maker":  # first: the Run reads whether it is held as soon as it goes on
            desks.take_up(k, a)
        with k.runs.in_one_hand():
            if runs.is_pending(k.runs.get(a["id"])):  # else it went on by itself just now
                k.record.event("resume_requested", a["id"], by=by)


def stop(k, at_work: list[dict] = ()) -> None:
    """A person stops SIA, and with it these Runs and every one that somebody had go on. One that still waits for its place would else go
    on by itself at the next start, while the one that had got a place waits for their word."""
    for rid in dict.fromkeys([*(a["id"] for a in at_work), *requested(k)]):
        k.record.event("stop_requested", rid)


def requested(k) -> list[str]:
    """The Runs that somebody had go on, in the order asked. One that is still paused waits for a free seat or for its new process."""
    return list(follow(k, History).requested)


# ====================================================================== the dispatcher's side

class Resumer:
    """What the dispatcher keeps between rounds: the last GitHub probes."""

    def __init__(self, k) -> None:
        self.k = k
        self.probed: dict[str, tuple[float, bool]] = {}  # probe_key -> (monotonic time, answered)

    def verdicts(self, attempts: list[dict], busy, can_start: bool, closed) -> list[tuple[dict, Verdict]]:
        """This round's verdict, in Run order, for every Run nobody is working on that reached a limit or stopped for a cause this
        ADR added (COUNTED). Answered questions and plan, seat and login waits are not here: the
        dispatcher's own loops carry those on, as before."""
        paused = [a for a in attempts if a["id"] not in busy
                  and (runs.is_limit_reached(a) or runs.is_stopped(a) and a.get("stop_kind") in COUNTED)]
        if not paused:
            return []
        now = _now(self.k, paused, set(), can_start, closed, self._answers())
        out = [(a, decide(a, now)) for a in paused]
        unsure = [a for a, v in out if v.when == "check"]
        if unsure:
            for a in unsure:
                self._probe(a)
            now = replace(now, github=self._answers())
            out = [(a, decide(a, now)) for a in paused]
        return out

    def _answers(self) -> dict[str, bool]:
        fresh = time.monotonic() - PROBE_SECONDS
        return {d: ok for d, (at, ok) in self.probed.items() if at >= fresh}

    def _probe(self, a: dict) -> None:
        """Ask the GitHub this Run stopped on: an external project's repository (project_tree.reachable, ADR-0025), else
        the Run's own work item on its desk (the read the Run's check makes before each implementer call)."""
        key = probe_key(a)
        if key in self._answers():
            return
        if isinstance(a.get("project"), dict):
            ok = project_tree.reachable(self.k, a)
        else:
            at = desks.where(a)
            try:
                gh = desks.of_run(self.k, a).gh
                gh.get_issue(at[1]) if at else gh.list_issues()
            except Exception:  # noqa: BLE001 —— whatever went wrong, GitHub did not answer
                ok = False
            else:
                ok = True
        self.probed[key] = (time.monotonic(), ok)

    def note(self, attempt_id: str, v: Verdict) -> None:
        """Write an automatic resume down, after its seat is taken and before its worker starts. An answered
        question writes nothing new: the person's answer is the go-ahead, and the records already show it."""
        if v.cause == "answered":
            return
        k = self.k
        with k.runs.in_one_hand():
            a = k.runs.get(attempt_id)
            if not runs.is_pending(a):
                return  # a person ended it a moment ago; its worker will see that and leave
            a.setdefault("self_resumed", []).append({"at": round(time.time(), 3), "cause": v.cause, "calls": len(a.get("calls") or [])})
            k.runs.save(a)
        count = len(counted(a, v.cause))
        k.record.event("self_resumed", attempt_id, cause=v.cause, count=count if v.cause in COUNTED else None,
                       why=v.why)

    def hand_over(self, a: dict, v: Verdict, dm) -> None:
        """The Run goes no further without a person: write that on it and tell them, once. Of a round of picking they need not hear:
        picking ends it and begins a new one (picking._bury)."""
        if v.by_itself:
            return self._still_trying(a, v, dm)
        if a.get("given_up") == a.get("resumes", 0) or not runs.is_pending(a := self.k.runs.get(a["id"])):
            return
        a["given_up"] = a.get("resumes", 0)
        self.k.runs.save(a)
        done = len(counted(a, v.cause))
        if v.cause != "limit":
            self.k.record.event("self_resume_gave_up", a["id"], cause=v.cause, resumes=a["given_up"], count=done)
        if v.cause == "kernel":
            said = (f"changes a Kernel that the guard took out of use, so its change could not be put in. Run `sia abandon {a['number']}` to give "
                    "it up, and approve its Order again to have it done with the Kernel in use.")
        else:
            said = ("reached a limit and waits for you. Raise that limit first" if v.cause == "limit" else
                    f"stopped again ({CAUSE_PLAIN[v.cause]}). The Kernel has resumed it {done} times by itself, "
                    "so it does not resume it this time. Read the reason")
            said += f", then run `sia resume {a['number']}` to carry on, or `sia abandon {a['number']}` to abandon it."
        if a.get("kind") == gates.PICKING:
            return
        try:
            dm.report(f"Run {a['number']} {said} Reason: {a.get('reason', '')}")
        except (ConfigError, OSError):
            pass  # the event above is the record; a broken channel must not stop the dispatcher

    def _still_trying(self, a: dict, v: Verdict, dm) -> None:
        """The same of a Run that its model service stopped and that goes on trying. Such a service is away for all that call the same
        program, so the person hears of one Run. Of a missing model they heard when it closed its gate."""
        program = (a.get("calls") or [{}])[-1].get("program", "")
        if v.cause == "model_gone" or not gates.tell_of_silence(self.k, program):
            return
        done = len(counted(a, v.cause))
        self.k.record.event("self_resume_unanswered", a["id"], program=program, count=done)
        try:
            dm.report(f"Run {a['number']} got no answer from its model service again, after {done} more tries. SIA goes on trying by itself, "
                      "with rests of up to half an hour, so there is nothing to do while the service is only away. If this Run alone has the "
                      f"trouble, `sia abandon {a['number']}` ends it between two tries. Reason: {a.get('reason', '')}")
        except (ConfigError, OSError):
            pass  # as above


# ====================================================================== `sia status`

def status_line(k) -> str:
    """One line for `sia status` about Runs that stopped for a reason the Kernel carries on from by itself."""
    s, problem = settings(k.config.raw())
    if problem:
        return problem
    if not s.enabled:
        return ("Self-resume is off (self_resume.enabled is false in the Kernel config): Runs stopped because the Kernel process "
                "exited by accident, the system ended it, or GitHub or a model service could not be reached all wait for your `sia resume`.")
    attempts = k.runs.all()
    mine = [a for a in attempts if runs.is_stopped(a) and a.get("stop_kind") in (*COUNTED, "guard")]
    if not mine:
        return ""
    try:
        asked = {i.get("attempt") for i in workflow_host.decision_maker(k).open_items()}
    except ConfigError:
        asked = set()
    except decision.Damaged as e:  # `sia serve` stops at it, so nothing carries on
        return f"Self-resume: Run {', '.join(str(a['number']) for a in mine)} cannot carry on by itself now. {e}"
    seen = verdicts(k, attempts, asked)
    parts = [f"Run {a['number']} " + (f"carries on by itself while SIA runs ({seen[a['id']].why})" if seen[a["id"]].by_itself
                                          else seen[a["id"]].why) for a in mine]
    return "Self-resume: " + "; ".join(parts) + "."
