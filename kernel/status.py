"""What `sia status` shows (protected Kernel): how SIA stands now, on one screen.

`gather` reads the facts, and `text` writes them, in the order in which a person needs them: what waits for them, what is at
work, what comes next, what is held up and what to do about it, and what ended last. A part that could not be read says so:
it never looks like one that has nothing.

`one` tells about one Order or Run. The whole record is `sia status --all` (supervisor.Kernel.status), which the keeper reads.
An agent's words stand between “ and ”, as in the inbox.
"""

from __future__ import annotations

import json
import re
import sys
import time
import unicodedata
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from datetime import datetime
from functools import cached_property

from kernel import (agents, candidate_checks, config, decision, desks, doing, gates, inbox, keeper, kernel_approval, kernel_gate, kernels,
                    limits, order_ops, order_queue, own_folder, picking, project_queues, project_tree, projects, publish, resuming, runs, service,
                    supply, workflow_host)
from kernel.records import attempt_text, brief

MOST = 30       # lines in all: what fits on a screen
WIDE = 100      # columns, also in a wider terminal and in a pipe
NEXT = LATELY = 3
COMMAND_LINES = 14  # a Held up row with a command gets this many lines, so the command fits; still bounded, as every row is
UNREADABLE = (limits.ConfigError, decision.Damaged, OSError, ValueError)
BY_ITSELF = "wait"      # stands where a command would, when SIA goes on without one
FIX_CONFIG = "edit config.json"
_LOGGED = tuple(f'"{x}"'.encode() for x in ("attempt_started", "attempt_resumed", "attempt_ended", "call_started", "no_candidate",
                                            "github_unavailable", "github_back", "serve_started", "work_picked"))


# ====================================================================== the facts

@dataclass(frozen=True)
class Row:
    name: str       # the command that settles it, or the Order or the Run that it is about
    words: str      # as much of it as there is room for
    note: str = ""  # always whole


@dataclass(frozen=True)
class Part:
    rows: tuple[Row, ...] = ()
    unknown: str = ""   # why the rest could not be read


@dataclass(frozen=True)
class Facts:
    waiting: Part   # for the person
    at_work: Part
    line: Part      # the next one first
    trouble: Part   # what is held up, and what to do about it
    lately: Part    # the latest first
    to_bring_in: Part  # finished, and not in the person's folder yet
    advice: str     # how to give SIA work
    allowed: str = ""  # what the person lets projects do that is closed otherwise, and how to end it
    running: bool = False


def screen(k, columns: int) -> str:
    if not k.config.file.is_file():
        return f"There is no SIA in {k.home}. `sia start` sets one up, and `sia --home <folder> status` tells about another one."
    return text(gather(k), columns)


def gather(k) -> Facts:
    k.runs.recover()
    home = _Home(k)
    return Facts(*(_part(read, home) for read in (_waiting, _at_work, _line, _trouble, _lately, _to_bring_in)), _advice(home),
                 projects.packages_said(k), home.running)


def _part(read: Callable[[_Home], Iterator[Row]], home: _Home) -> Part:
    rows: list[Row] = []
    try:
        for row in read(home):
            rows.append(row)
    except UNREADABLE as e:
        return Part(tuple(rows), _why(e))
    return Part(tuple(rows))


def _why(e: Exception) -> str:
    return brief(limits.refusal_reason(e) or type(e).__name__, 300)


@dataclass
class _Log:
    """What only the event log says."""
    began: dict[str, float] = field(default_factory=dict)   # when each Run last started or went on
    ended: dict[str, float] = field(default_factory=dict)
    station: dict[str, str] = field(default_factory=dict)   # where each Run's work stands, until its checks
    unchanged: set[str] = field(default_factory=set)        # the Runs that had nothing to change
    github_away: float | None = None                        # since when SIA cannot reach GitHub

    @classmethod
    def read(cls, k) -> _Log:
        log = cls()
        try:
            lines = k.record.events_file.read_bytes().splitlines()
        except FileNotFoundError:
            return log
        for line in lines:
            if any(kind in line[:120] for kind in _LOGGED):
                try:
                    log._take(json.loads(line))
                except (ValueError, KeyError, TypeError):
                    continue
        return log

    def _take(self, e: dict) -> None:
        kind, run, at = e["event"], e.get("attempt"), datetime.fromisoformat(e["time"]).timestamp()
        if kind in ("attempt_started", "attempt_resumed"):
            self.began[run] = at
            self.station.pop(run, None)
        elif kind == "attempt_ended":
            self.ended[run] = at
        elif kind == "no_candidate":
            self.unchanged.add(run)
        elif kind == "call_started":
            self.station[run] = e.get("station") or _STATIONS.get(e.get("role"), "")
        elif kind != "github_unavailable":
            self.github_away = None
        elif run is None and not e.get("project"):
            self.github_away = self.github_away or at


class _Home:
    """What several parts need, read once."""

    def __init__(self, k) -> None:
        self.k, self.raw, self.running = k, k.config.raw(), k.run_lock_held()
        self.attempts, self.log = k.runs.all(), _Log.read(k)
        self.on = {desks.where(a): a for a in self.attempts if desks.where(a) and runs.unfinished(a)}

    @property
    def local(self) -> bool:
        return (self.raw.get("github") or {}).get("kind") == "local"

    @cached_property
    def orders(self) -> dict[tuple[str, int], dict]:
        """The Kernel's record of each Order, in the order of the queues."""
        return {(d.name, int(n)): rec for d in desks.every(self.k) for n, rec in d.items.load().items()}

    @cached_property
    def queues(self) -> set[str]:
        """The projects with a queue of their own."""
        return {d.name for d in desks.own_queues(self.k)}

    @cached_property
    def closed(self) -> dict[str, tuple[desks.Desk, dict]]:
        """The projects that SIA takes no Orders for now, each with what the last look said (project_queues.trouble)."""
        return {d.name: (d, seen) for d in desks.of_projects(self.k) if (seen := project_queues.trouble(d))}

    @cached_property
    def held(self) -> set[tuple[str, int]]:
        return {at for at, rec in self.orders.items() if rec.get("held")}

    @cached_property
    def inbox(self):
        return workflow_host.decision_maker(self.k)

    @cached_property
    def paused(self) -> list[tuple[dict, resuming.Verdict]]:
        """The Runs that are stopped part-way, but for those whose Order the person holds, each with why."""
        if not any(map(runs.is_pending, self.attempts)):
            return []
        verdicts = resuming.verdicts(self.k, self.attempts, {i.get("attempt") for i in self.inbox.open_items()})
        return [(a, v) for a in self.attempts if (v := verdicts.get(a["id"])) and desks.where(a) not in self.held]


def _show(at: tuple[str, int]) -> str:
    return desks.Desk(None, name=at[0]).show(at[1])


def _title(a: dict) -> str:
    return inbox.quoted((desks.order_of(a) or {}).get("title") or a["request"])


def _order_title(rec: dict) -> str:
    return inbox.quoted((rec.get("lock") or {}).get("title") or "")


def about(a: dict) -> str:
    return " ".join(x for x in (desks.show(a), _title(a)) if x)


# ---------------------------------------------------------------- what waits for the person

def beside_the_inbox(k) -> list[tuple[str, str]]:
    """What waits for the person and is no item of the inbox, such as an Order without a yes: (the command that settles it, what
    it is)."""
    part = _part(lambda home: _beside_the_inbox(home, inbox.in_short(k, home.inbox)), _Home(k))
    return [*((row.name, row.words) for row in part.rows),
            *([("sia doctor", f"SIA cannot read its own records: {part.unknown}")] if part.unknown else [])]


def _waiting(home: _Home) -> Iterator[Row]:
    asked = inbox.in_short(home.k, home.inbox)
    yield from (Row(command, title) for command, title in asked)
    yield from _beside_the_inbox(home, asked)


def _beside_the_inbox(home: _Home, asked: list[tuple[str, str]]) -> Iterator[Row]:
    k = home.k
    for gate in gates.logins(k).values():  # only a person can repair a login
        yield Row(_opens(gate), _begins(gate.why))
    by_id = {a["id"]: a for a in home.attempts}
    for p in kernel_approval.pending(kernel_gate.state_dir(k)):
        yield Row("sia kernel-pending", f"Use this change to the Kernel? {about(by_id[p['run']]) if p['run'] in by_id else p['run']}")
    for a, v in home.paused:
        if v.by_itself or runs.is_waiting(a):  # what it waits for is above, or under "Held up" (_guard)
            continue
        yield Row(f"sia {'abandon' if v.cause == 'kernel' else 'resume'} {a['number']}", f"Run {a['number']} {_stopped(a, v)}: {about(a)}")
    settled_there = {(desks.SIA, picking.order_asked(i)) for i in home.inbox.open_items()}  # `sia accept` is above
    for at, title, failed in _without_yes(home):
        command = f"sia approve {_show(at).lstrip('#')}"
        if not {at} & {*home.on, *home.held, *settled_there} and command not in dict(asked):
            yield Row(command, f"{order_ops.asks_for_yes(failed)} {_show(at)} {title}")


def _without_yes(home: _Home) -> Iterator[tuple[tuple[str, int], str, bool]]:
    """The open Orders that need the person's yes: (which one, its title, whether it failed)."""
    for desk in desks.every(home.k):
        records = {n: rec for (queue, n), rec in home.orders.items() if queue == desk.name}
        for n, title, failed in order_ops.without_yes(desk, records, desk.gh.list_issues() if desk.here else None):
            yield (desk.name, n), inbox.quoted(title), failed


def _stopped(a: dict, v: resuming.Verdict) -> str:
    said = {"answered": "has its answers and can go on", "limit": "reached its limit, so raise the limit first",
            "person": "is stopped, as you asked", "guard": "is stopped by the guard",
            "kernel": "changes a Kernel that the guard went back from"}
    return said.get(v.cause) or (f"is stopped ({resuming.CAUSE_PLAIN[v.cause]})" if v.cause in resuming.CAUSE_PLAIN else
                                 f"is stopped (`sia status {a['id']}` says why)")


# ---------------------------------------------------------------- at work, in line, ended

_STATIONS = {"implementer": "Implement", "reviewer": "Review"}  # of SIA's own Line; the log names those of another one


def _at_work(home: _Home) -> Iterator[Row]:
    for a in home.attempts:
        if runs.in_work(a):
            began, order = home.log.began.get(a["id"]), desks.show(a)
            d = doing.now(a, agents.STEPS)
            yield Row(order or f"Run {a['number']}", _title(a), ", ".join(x for x in (
                f"Run {a['number']}" if order else "", _stands_at(a, home.log.station.get(a["id"], "")), _since(began) if began else "",
                f"now {_now(d)}" if d else "") if x))


# {what a step does: (while it goes on, when it is over)}, each without its subject and with it
STEP = {
    doing.READS: (("reads files", "reads {}"), ("read a file", "read {}")),
    doing.CHANGES: (("changes files", "changes {}"), ("changed a file", "changed {}")),
    doing.SEARCHES: (("searches", "looks for {}"), ("searched", "looked for {}")),
    doing.RUNS: (("runs a command", "runs {}"), ("ran a command", "ran {}")),
    doing.WAITS: (("waits for a command", "waits for a command"), ("waited for a command", "waited for a command")),
    doing.GUIDE: (("reads its guide", "reads its guide, {}"), ("read its guide", "read its guide, {}")),
    doing.OTHER: (("works", "uses {}"), ("worked", "used {}")),
}


def _step(s: doing.Step, over: bool) -> str:
    """A step with what the program says it is about, between quote marks: ran “Run the tests”."""
    bare, full = STEP[s.does][over]
    about = ", ".join(inbox.quoted(x) for x in s.about[:3]) + (f" and {len(s.about) - 3} more" if len(s.about) > 3 else "")
    return full.format(about) if about else bare


def _now(d: doing.Doing) -> str:
    """What goes on, and for how long, without a word of the program's own. Of several steps it is the one that has gone on for
    longest."""
    return STEP[d.going[0].does][False][0] + _for(d.going[0].at) if d.going else "thinks" + _for(d.since)


def _for(at: float | None) -> str:
    """How long that has gone on, when it is worth a word."""
    long = _since(at) if at else "1 min"
    return "" if long == "1 min" else f", {long}" if long.startswith("since") else f", for {long}"


def _stands_at(a: dict, station: str) -> str:
    phase = a.get("phase") or "work"
    if phase == "work":
        return f"at {station[0].upper()}{station[1:]}" if station else "starting"
    if a.get("in_line"):
        return "in line for Check"
    if phase in ("kernel_waiting", "done") or (a.get("project") or {}).get("pr"):
        return "at Deliver"
    return "at Check"


def _line(home: _Home) -> Iterator[Row]:
    for a, v in home.paused:
        if v.by_itself:
            yield Row(desks.show(a) or f"Run {a['number']}", _title(a), f"Run {a['number']} goes on by itself")
    waits = []
    for i, desk in enumerate(desks.every(home.k)):
        firsts, proposed = desk.items.firsts(), workflow_host.filed_by(home.k, desk.name)
        for at in _approved(home, desk.name):
            if not _undispatched(home, at):
                state, source = order_queue.source_state(home.k, at[1], home.orders[at], proposed)
                note = (f"after Run {source['number']}" if state == "waiting" else "you put it first" if at[1] in firsts else
                        f"once more, as Run {failed['number']} failed" if (failed := _tried_again(home, at)) else "")
                waits.append(((-firsts.get(at[1], 0.0), i, at[1]), Row(_show(at), _order_title(home.orders[at]), note)))
    yield from (row for _, row in sorted(waits, key=lambda x: x[0]))


def _approved(home: _Home, queue: str) -> Iterator[tuple[str, int]]:
    """The Orders in this queue that have the person's yes and still have to be done. One that is done can still have its
    yes, until SIA has closed it: only a later yes has it done again."""
    done = {desks.where(a): a["id"] for a in home.attempts if desks.where(a) and runs.is_succeeded(a)}
    for at, rec in home.orders.items():
        if at[0] == queue and rec.get("approved") and rec.get("lock") and at not in home.on:
            if at not in done or resuming.when(rec["lock"].get("locked_at")) > home.log.ended.get(done[at], float("inf")):
                yield at


def _tried_again(home: _Home, at: tuple[str, int]) -> dict | None:
    """The Run that failed at this approved Order, when SIA tries it once more by itself (desks.Items.again)."""
    last = home.orders[at].get("again")
    return next((a for a in home.attempts if a["id"] == last), None) if last else None


def _undispatched(home: _Home, at: tuple[str, int]) -> str:
    """Why SIA would not take this approved Order: its project or the Line that the project uses is not there, or SIA may not
    write in the project's repository."""
    name = home.orders[at]["lock"].get("project")
    desk, seen = home.closed.get(name, (None, {}))
    if problem := desks.project_problem(home.k, {"project": name}):
        return problem
    settle = desk and project_queues.settled_by(desk, seen)
    return f"SIA may not write in {desk.repo} now; `{settle}` allows it" if settle else ""


def _lately(home: _Home) -> Iterator[Row]:
    ended = [a for a in home.attempts if runs.is_finished(a) and not runs.unfinished(a) and a.get("kind") != picking.KIND]
    last: dict = {}  # of each Order only the last Run
    for a in sorted(ended, key=lambda a: (home.log.ended.get(a["id"], 0.0), a["number"]), reverse=True):
        last.setdefault(desks.where(a) or a["id"], a)
    for a in list(last.values())[:LATELY]:
        how = f"done{' without a change' if a['id'] in home.log.unchanged else ''}" if runs.is_succeeded(a) else runs.status_plain(a)
        project, at = a.get("project") or {}, home.log.ended.get(a["id"])
        pr = "repo" in project and not desks.is_here(project["repo"]) and project.get("pr")
        yield Row(desks.show(a) or f"Run {a['number']}", _title(a), ", ".join(
            x for x in (how, f"PR #{pr}" if pr and runs.is_succeeded(a) else "", _ago(at) if at else "") if x))


def _to_bring_in(home: _Home) -> Iterator[Row]:
    by_id = {a["id"]: a for a in home.attempts}
    for seen in own_folder.to_bring_in(home.k):
        if done := [by_id[run] for run in (*(seen["runs"] or ()), *seen["along"])]:
            yield Row(seen["command"], about(done[0]) if len(done) == 1 else ", ".join(desks.show(a) or a["id"] for a in done))
        elif seen["why"]:
            yield Row(seen["name"], seen["why"])
        for x in seen["stuck"]:
            a, under = by_id[x["run"]], [by_id[run] for run in x["builds_on"]]
            why = (f"builds on {' and '.join(desks.show(b) or b['id'] for b in under)}, which {'is' if len(under) == 1 else 'are'} not in your folder" if under else
                   f"does not fit {project_tree.listed(x['files'])} in your folder any more")
            yield Row(x["command"], f"{about(a)} {why}. This leaves it out, and `sia changes {(desks.show(a) or a['id']).lstrip('#')}` shows it")


# ---------------------------------------------------------------- what is held up

def _trouble(home: _Home) -> Iterator[Row]:
    for read in (_pause, _not_running, _room, _guard, _held_programs, _no_writes, _github, _damage, _tests, _not_dispatched, _settings,
                 _held_orders, _behind):
        try:
            yield from (Row(r.name, _begins(r.words)) for r in read(home))
        except UNREADABLE as e:
            yield Row("sia doctor", f"SIA cannot read its own records: {_why(e)}")


def _begins(words: str) -> str:
    """As a sentence begins. A name that it begins with, such as one of a setting, stays as it is."""
    return words[:1].upper() + words[1:] if words.partition(" ")[0].isalpha() else words


def _pause(home: _Home) -> Iterator[Row]:
    if was := gates.person_pause(home.k):
        since, why = resuming.when(was["since"]), was["why"].rstrip(".")
        yield Row("sia unpause", f"You paused new work{f' {_ago(since)}' if since < float('inf') else ''}{f' ({why})' if why else ''}")


def _room(home: _Home) -> Iterator[Row]:
    if little := gates.little_room(home.k):
        yield Row("sia tidy --days 1", f"{little} This deletes SIA's own copies of work that it finished more than a day ago")


def _not_running(home: _Home) -> Iterator[Row]:
    k, away = home.k, home.log.github_away
    try:
        config.check(k.config.file)
    except limits.ConfigError as e:
        yield Row(FIX_CONFIG, limits.refusal_reason(e))
        return
    head, why = k.config.why_unread()
    if head == k.config.NO_RUN and home.running:  # else the look below says it, or that it is over
        yield Row("sia doctor", f"{head}: {why}")
        return
    if head == k.config.UNREAD:
        yield Row(FIX_CONFIG, f"{head}. {why}")
    try:
        if not away and not any(map(runs.in_work, home.attempts)):  # it may ask GitHub
            k.config.startable(k)
    except limits.ConfigError as e:
        yield Row("sia doctor", f"{k.config.NO_RUN}: {limits.refusal_reason(e)}")
        return
    if not home.running:
        starts = "sia service start" if service.unit(k.home).file.exists() else "sia serve"
        yield Row(starts, f"SIA is not running{f': GitHub did not answer {_ago(away)}' if away else ''}. This starts it")


def _guard_looked(k) -> float | None:
    """When the guard last looked, from the time of its state file; None when it has no state file."""
    state = k.kernel_dir / "guard" / "state.json"
    try:
        return state.stat().st_mtime if state.is_file() else None
    except OSError:
        return None


def _guard(home: _Home) -> Iterator[Row]:
    # `sia service start`, which stands above then, starts the guard too when `sia stop` stopped both.
    with_sia = not home.running and home.k.stopped_by_sia() and service.unit(home.k.home).file.exists()
    halted = resuming.guard_halted(home.k)
    if halted and not with_sia:
        yield Row("the guard", f"It is stopped. To have it watch SIA again: `python3 {home.k.kernel_dir / 'guard'} resume --home {home.k.home}`")
    if renews := kernels.guard_renewal(home.k):
        yield Row("the guard", f"It is not the one that came with this Kernel. To renew it: `{renews}`")
    looked = _guard_looked(home.k)
    if home.running and not halted and looked is not None and time.time() - looked > kernel_approval.GUARD_MAX_SILENCE_SECONDS:
        job = "systemd" if sys.platform == "linux" else "launchd"
        yield Row("the guard", f"It last looked {_ago(looked)}. To start it again: `python3 {home.k.kernel_dir / 'guard'} {job} "
                                f"--home {home.k.home}` prints its job; \u201cKeep it running\u201d in docs/operator-guide.md says what to do with it")
    for a in home.attempts:  # a change to the Kernel that you approved: its reason names the guard and the command that installs it
        if a.get("kind") == kernel_gate.KIND and runs.is_waiting(a) and (kernel_approval.verdict_for(
                kernel_gate.state_dir(home.k), a["id"], (a.get("kernel_line") or {}).get("fingerprint", "")) or {}).get("verdict") == "approve":
            yield Row(about(a), a["reason"])


def _opens(g: gates.Gate) -> str | None:
    """The command with which a person opens this gate; "" for one that opens by itself; None when no command does, but the config."""
    if g.kind == "login":
        login = supply.program(g.program).login
        return f"sia {login}" if login else "sia doctor"
    if g.gone or g.kind == "picking-config":
        return None
    return "" if g.until or g.outage else "sia unpause"


def _held_programs(home: _Home) -> Iterator[Row]:
    try:
        closed = gates.paused(home.k, home.k.config.checked(), picking.gate(home.k, home.attempts))
    except limits.ConfigError:  # said above
        return
    for g in closed.values():
        if g.kind == "login":  # it is above, with what waits for the person
            continue
        # The Kernel's reason for this one repeats an agent's words, unmarked.
        why = "its last rounds proposed nothing that passes. `sia status --all` says why" if g.kind == "picking-empty" else g.why
        what = g.what or f"new work for {supply.program(g.program).plain}"
        if g.until:
            yield Row(BY_ITSELF, f"{supply.program(g.program).plain}'s plan is used up, or it is rate limited, until {_clock(g.until)}")
        else:
            opens = _opens(g)
            yield Row(FIX_CONFIG if opens is None else opens or BY_ITSELF, f"SIA paused {what}: {why}. {g.recover}")


def _no_writes(home: _Home) -> Iterator[Row]:
    """A program of this home whose own tools are let write no file. One file can be locked for a reason, so it takes the last
    three calls that were to write, of whatever Run. The first that can write takes this away."""
    try:
        programs = config.check(home.k.config.file)[1].programs
    except limits.ConfigError:  # said above
        return
    tried = [(datetime.fromisoformat(c["writes"]["at"]), a["id"], c) for a in home.attempts for c in a["calls"] if c.get("writes")]
    for program in sorted(programs):
        last = sorted((x for x in tried if x[2].get("program") == program), key=lambda x: x[0])[-3:]
        if len(last) == 3 and not any(c["writes"]["made"] for _, _, c in last):
            yield Row(f"sia status {last[-1][1]}", f"{supply.program(program).plain}'s own tools could write no file the last three times. The "
                                                   "work goes on another way, but can be lost")


def _github(home: _Home) -> Iterator[Row]:
    if home.running and home.log.github_away:
        yield Row(BY_ITSELF, f"GitHub does not answer since {_clock(home.log.github_away)}. SIA tries again by itself")
    for desk, seen in home.closed.values():
        if settle := project_queues.settled_by(desk, seen):
            yield Row(settle, f"SIA takes no Orders for {desk.name} since {_clock(seen['since'])}: {desk.repo} is a public repository. "
                              "This says that everyone may read what SIA writes there")
        else:
            yield Row(BY_ITSELF, f"The {'Orders' if desk.name in home.queues else 'repository'} of {desk.name} cannot be read since "
                                 f"{_clock(seen['since'])}: {seen.get('why')}")


def _tests(home: _Home) -> Iterator[Row]:
    for seen in projects.tests_to_pass(home.k):
        name, says = seen["name"], seen["says"].partition("\n")[0]
        yield Row(f"sia project try {name}", (
            f"The tests of {name} did not pass {_ago(seen['at'])}, so SIA merges nothing for it. This tries them again, on the newest commits" if seen["passed"] is False else
            f"Nobody knows whether the tests of {name} pass. {says.rstrip('.')}" if says else
            f"SIA has not tried the tests of {name} yet. It merges nothing for it until they pass"))


def _not_dispatched(home: _Home) -> Iterator[Row]:
    held_by: dict[str, list[str]] = {}
    for desk in desks.every(home.k):
        for at in _approved(home, desk.name):
            if why := _undispatched(home, at):
                held_by.setdefault(why, []).append(_show(at))
    for why, orders in held_by.items():
        yield Row(orders[0], (f"{len(orders)} Orders cannot start: " if len(orders) > 1 else "It cannot start: ") + why)
    if gone := projects.orphans(home.k):
        yield Row("sia project onboard", f"Approved, but their project's queue is not there any more: {', '.join(gone)}")


def _settings(home: _Home) -> Iterator[Row]:
    raw = home.raw
    wrong = projects.registry(raw)[1]
    asked = keeper.settings(raw)
    for why in (f"projects is written wrong: {wrong}" if wrong else "", resuming.settings(raw)[1], kernel_gate.settings(raw)[1],
                asked[1], keeper.cannot_run(home.k) if asked[0].mode != "off" else "",
                *(f"remote_checks.{name} is written wrong: {why}" for name, why in candidate_checks.remote_checks(raw)[1].items())):
        if why:
            yield Row(FIX_CONFIG, why)
    if kernel_gate.settings_in_force(home.k).enabled and (closed := kernel_gate.gate_state(home.k)["closed"]):
        yield Row(f"sia {kernel_gate.REOPEN}", kernel_gate.closed_text(closed))


def _damage(home: _Home) -> Iterator[Row]:
    try:
        waiting = home.inbox.waiting()
    except limits.ConfigError:  # said where the inbox is shown
        return
    if damage := next((why for i in waiting if (why := home.inbox.damage(i))), ""):
        yield Row("sia inbox", damage)


def _held_orders(home: _Home) -> Iterator[Row]:
    for at in sorted(home.held):
        a = home.on.get(at)
        yield Row(f"sia resume {a['number']}" if a else f"sia approve {_show(at).lstrip('#')}",
                  f"You hold {_show(at)} {_title(a) if a else _order_title(home.orders[at])}")


def _behind(home: _Home) -> Iterator[Row]:
    if left := sum(len(desks.todo_list(d)) for d in desks.every(home.k)):
        yield Row(BY_ITSELF, f"Comments, labels and closed Orders not yet written to GitHub: {left}. SIA tries again by itself")
    if left := publish.pending_text(home.k):
        yield Row("sia publish", left)


# ---------------------------------------------------------------- when nothing is going on

def _advice(home: _Home) -> str:
    connected, own, number = list(projects.registry(home.raw)[0].values()), "", "<number>"
    kept = [p.name for p in connected if desks.orders_of(home.k, p).here]
    if picking.settings(home.raw)[0].enabled and picking.gate(home.k, home.attempts) is None:
        own = ("SIA picks no work by itself now (`sia status --all` says why). " if picking.why_idle(home.k, home.attempts) else
               "SIA picks its next work by itself. ")
    of = f" --project {kept[0] if len(kept) == 1 else '<project>'}" if kept else ""
    add = f'`sia order add{of} --title "<title>" --body-file <file>`'
    if home.local and connected and not kept:  # each project's Orders are issues in its own repository
        name, repo = (connected[0].name, connected[0].repo) if len(connected) == 1 else ("<project>", "the repository of a project")
        order, number = f"Open an issue in {repo} on GitHub", f"{name}#<number>"
    elif home.local:
        order = f"Write an Order with {add}"
    else:
        order = (f"Open an issue in {(home.raw.get('github') or {}).get('repo') or 'the repository of your SIA'} on GitHub" +
                 (f", or write an Order for {kept[0] if len(kept) == 1 else 'a folder'} with {add}" if kept else ""))
    return f"{own}{order}, then say yes with `sia approve {number}`."


# ====================================================================== the text

def text(facts: Facts, columns: int = 0) -> str:
    """columns: how wide the terminal is; 0 for a pipe or a file."""
    wide = min(columns or WIDE, WIDE)
    last = [*(_wrapped(facts.allowed, wide, 2) if facts.allowed else []),
            *_wrapped("More: `sia status <Order or Run>` tells about one, `sia status --all` about everything.", wide)]
    head = _wrapped(_sentence(facts), wide, 5)
    parts = {title: _rows(part, wide, long, commands=title == HELD_UP) for title, part, long in (
        (WAITS, facts.waiting, 1), (TO_BRING_IN, facts.to_bring_in, MOST), (AT_WORK, facts.at_work, 1), (IN_LINE, facts.line, 1),
        (HELD_UP, facts.trouble, 3), (ENDED, facts.lately, 1))}
    parts = {title: rows for title, rows in parts.items() if rows}
    room = MOST - len(head) - len(last) - 1 - 2 * len(parts)
    shown = {title: parts[title][:most] for title, most in ((IN_LINE, NEXT), (ENDED, LATELY)) if title in parts}
    room -= sum(len(row) for rows in shown.values() for row in rows)
    shown |= _shared({title: rows for title, rows in parts.items() if title not in shown}, room)
    lines = list(head)
    for title, rows in parts.items():
        some, more = shown[title], len(rows) - len(shown[title])
        lines += ["", title + (f" ({len(some)} of {len(rows)})" if more else ""), *(line for row in some for line in row)]
    return "\n".join([*lines, "", *last])


WAITS, AT_WORK, IN_LINE = "Waits for you", "At work", "In line"
TO_BRING_IN = "Finished, and not in your folder yet"
HELD_UP, ENDED = "Held up, and what to do", "Lately"


def _shared(parts: dict[str, list[list[str]]], room: int) -> dict[str, list[list[str]]]:
    """The first rows of each part, as many as there is room for: each part gets one in turn."""
    shown: dict[str, list[list[str]]] = {title: [] for title in parts}
    going = list(parts)
    while going:
        for title in list(going):
            left = parts[title][len(shown[title]):]
            if not left or len(left[0]) > room:
                going.remove(title)
                continue
            shown[title].append(left[0])
            room -= len(left[0])
    return shown


def _sentence(facts: Facts) -> str:
    counted = (facts.waiting, facts.at_work, facts.line)
    if not any(p.rows or p.unknown for p in counted):
        idle = ("Nothing is going on" if not facts.running else
                "SIA is running, and nothing is at work" if facts.trouble.rows or facts.trouble.unknown else
                "SIA is running and has nothing to do")
        return f"{idle}. {facts.advice}".strip()
    said = [("at least " if part.unknown else "") + (one if len(part.rows) == 1 else many.format(len(part.rows))) if part.rows else
            unknown if part.unknown else none
            for part, unknown, none, one, many in zip(
                counted, ("it is not known what waits for you", "it is not known what is at work", "it is not known what is in line"),
                ("nothing waits for you", "no Run is at work", "no Order is in line"),
                ("1 thing waits for you", "1 Run is at work", "1 Order is in line"),
                ("{} things wait for you", "{} Runs are at work", "{} Orders are in line"))]
    return f"{said[0][0].upper()}{said[0][1:]}, {said[1]}, {said[2]}."


def _rows(part: Part, wide: int, most: int, commands: bool = False) -> list[list[str]]:
    """Each row in lines. Commands and words stand in columns; a row's words take at most this many lines. A row in Held up
    that holds a command gets up to COMMAND_LINES lines, and that command stands in one of them."""
    name_wide = max((_takes(r.name) for r in part.rows[:MOST]), default=0)
    note_wide = max((_takes(r.note) for r in part.rows[:MOST]), default=0)
    room = max(wide - name_wide - 4 - (note_wide + 2 if note_wide else 0), _takes("“…”"))
    laid = []
    for r in part.rows:
        has_command = commands and "`" in r.words
        laid.append((r, _wrapped(_clean(r.words), room, max(most, COMMAND_LINES) if has_command else most,
                                 whole=has_command)))
    words_wide = max((_looks(x) for _, lines in laid[:MOST] for x in lines), default=0)
    out = []
    for r, lines in laid:
        first = f"  {r.name}{' ' * (name_wide - _takes(r.name))}  {lines[0]}"
        out.append([(first + " " * (words_wide - _looks(lines[0]) + 2) + r.note if r.note else first).rstrip(),
                    *(" " * (name_wide + 4) + x for x in lines[1:])])
    return out + [[f"  {'And more' if out else 'Not known'}: {x}"] for x in _wrapped(_clean(part.unknown), wide - 13, 1) if x]


def _clean(words: str) -> str:
    return inbox.seen(" ".join(words.split()))


def _takes(words: str) -> int:
    """The columns that these words take at most: whatever is not ASCII counts double, as in the inbox."""
    return sum(1 if c.isascii() else 2 for c in words)


def _looks(words: str) -> int:
    """The columns that they take in most terminals, for what stands below each other."""
    return sum(2 if unicodedata.east_asian_width(c) in "WF" else 1 for c in words)


def _fit(words: str, room: int) -> int:
    """How many of these characters there is room for."""
    for i, c in enumerate(words):
        room -= _takes(c)
        if room < 0:
            return i
    return len(words)


def _wrapped(words: str, room: int, most: int = MOST, whole: bool = False) -> list[str]:
    """In lines of this width, at most so many: what is left over is cut. A command between ` and ` stays in one line if it can.
    whole: always, also when the line is then wider than the screen. The terminal breaks it there, and it can still be copied."""
    lines: list[str] = []
    while (end := _fit(words, room)) < len(words):
        if len(lines) == most - 1:
            cut = words[:_fit(words, room - _takes("…”"))].rstrip()
            return [*lines, cut + "…" + "”" * (cut.count("“") > cut.count("”"))]
        command = {i for m in re.finditer("`[^`]*`", words) for i in range(*m.span())}
        blanks = [i for i, c in enumerate(words) if i and c == " " and i not in command]
        blank = max((i for i in blanks if i <= end), default=0) or (
            min(blanks, default=len(words)) if whole else max(words.rfind(" ", 1, end + 1), 0) or end)
        lines.append(words[:blank])
        words = words[blank:].lstrip()
    return [*lines, words] if words or not lines else lines


def _clock(at: float) -> str:
    then = datetime.fromtimestamp(at)
    return then.strftime("%H:%M" if then.date() == datetime.now().date() else "%m-%d %H:%M")


def _minutes(at: float) -> str:
    """"12 min", for a time in the last hour."""
    gone = (time.time() - at) / 60
    return f"{max(int(gone), 1)} min" if gone < 60 else ""


def _since(at: float) -> str:
    return _minutes(at) or f"since {_clock(at)}"


def _ago(at: float) -> str:
    return f"{near} ago" if (near := _minutes(at)) else f"at {_clock(at)}"


# ====================================================================== one Order or Run

def one(k, which: str) -> tuple[int, str]:
    """An Order as its number is written everywhere (12, my-app#3), and the last Run on it. A Run by its name (a-0012), or by
    its number when no Run worked on an Order of that number."""
    k.runs.recover()
    home = _Home(k)
    if (a := next((a for a in home.attempts if a["id"] == which), None)) is not None:
        return runs.EXIT_OK, "\n\n".join([_run_text(home, a), *_waits_again(home, a)])
    try:
        at = desks.parse(which)
    except ValueError:
        return runs.EXIT_REFUSED, f"{which} is no Order and no Run. Write an Order as 12 or my-app#3, and a Run as a-0012."
    on_it = [a for a in home.attempts if desks.where(a) == at]
    same_number = next((a for a in home.attempts if at[0] == desks.SIA and a["number"] == at[1]), None)
    if on_it:
        more = [*_waits_again(home, on_it[-1]),
                *([f"Before it, on {_show(at)}: " + ", ".join(f"`sia status {a['id']}`" for a in on_it[:-1])] if on_it[1:] else [])]
        if same_number is not None and same_number not in on_it:
            more.append(f"Run {at[1]} is about something else: `sia status {same_number['id']}`")
        return runs.EXIT_OK, "\n\n".join([_run_text(home, on_it[-1]), *more])
    try:
        stands = _stands(home, at)
    except UNREADABLE as e:
        return runs.EXIT_REFUSED, _why(e)
    if stands or same_number is not None:
        return runs.EXIT_OK, "\n\n".join([*([_run_text(home, same_number)] if same_number is not None else []), *([stands] if stands else [])])
    return runs.EXIT_REFUSED, (f"SIA has no record of {_show(at)}: no Run worked on it, and you did not approve it. "
                               f"`sia approve {_show(at).lstrip('#')}` has SIA do it, if it is an open Order.")


def _waits_again(home: _Home, a: dict) -> list[str]:
    """Where the Order of this Run stands, when it has a yes that no Run has taken up yet."""
    at = desks.where(a)
    rec = home.orders.get(at, {}) if at and at not in home.on else {}
    said = of_order(home.k, at) if rec.get("approved") and not rec.get("run") else ""
    return [said] if said else []


def _run_text(home: _Home, a: dict) -> str:
    said = resuming.shown(home.k, [a])[0]
    if not runs.in_work(a):
        return attempt_text(said)
    began, stands, d = home.log.began.get(a["id"]), _stands_at(a, home.log.station.get(a["id"], "")), doing.now(a, agents.STEPS)
    return "\n".join([attempt_text(said, stands, time.time() - began if began else 0.0), *(_steps(d) if d else [])])


def _steps(d: doing.Doing) -> list[str]:
    out = [f"- Steps so far: {d.steps}. The last ones:" if d.last else "- What goes on:",
           *(f"  {datetime.fromtimestamp(s.at):%H:%M}  {_step(s, over=True)}" if s.at else f"  {_step(s, over=True)}" for s in d.last),
           *([f"  now    {_step(s, over=False)}{_for(s.at)}" for s in d.going] or [f"  now    {_now(d)}"])]
    if d.todo:
        mark = {doing.DONE: "x", doing.NOW: ">", doing.LATER: " "}
        out += [f"- Its own list, {sum(state == doing.DONE for _, state in d.todo)} of {len(d.todo)} done:",
                *(f"  [{mark[state]}] {inbox.quoted(text)}" for text, state in d.todo)]
    return out


def for_a_program(k) -> str:
    """`sia status --json`: each Run at work, with its station and what goes on there. `now` is null where the program's output
    tells nothing. Each project that SIA takes no Orders for now: since when, why, and the command that settles it
    (project_queues.settled_by). Each whose tests SIA has not seen pass (projects.tests_to_pass). And each program that gets no new
    work now, or whose login is on record as not working, with why and the command that changes it: "" when it changes by itself, null
    when the config has to be changed. Each project whose tests passed last time, and when, and each whose finished work is not in the
    person's folder (own_folder.to_bring_in)."""
    k.runs.recover()  # as for a person: a Run whose process died is not at work
    log = _Log.read(k)
    try:
        shut = {**gates.logins(k), **gates.paused(k, k.config.checked(), None)}.values()
    except limits.ConfigError:  # then nothing starts at all, and what a person types says why
        shut = gates.logins(k).values()
    return json.dumps({"at_work": [
        {"run": a["id"], "station": log.station.get(a["id"], ""), "now": (d := doing.now(a, agents.STEPS)) and {
            "steps": d.steps, "going": [vars(s) for s in d.going], "last": [vars(s) for s in d.last], "since": d.since,
            "todo": [{"text": text, "state": state} for text, state in d.todo]}}
        for a in k.runs.all() if runs.in_work(a)], "closed_projects": [
        {"name": d.name, "repo": d.repo, "since": seen["since"], "why": seen.get("why"), "settled_by": project_queues.settled_by(d, seen)}
        for d in desks.of_projects(k) if (seen := project_queues.trouble(d))], "tests_to_pass": projects.tests_to_pass(k),
        "tests_passed": projects.tests_passed(k), "to_bring_in": own_folder.to_bring_in(k), "held_programs": [
        {"name": g.program, "label": supply.program(g.program).plain, "kind": g.kind, "why": _begins(g.why), "until": g.until,
         "settled_by": _opens(g)} for g in shut]}, ensure_ascii=False)


def of_order(k, at: tuple[str, int]) -> str:
    """Where an Order stands that no Run works on; "" when this machine has no record of it that it can read."""
    try:
        return _stands(_Home(k), at)
    except UNREADABLE:
        return ""


def _stands(home: _Home, at: tuple[str, int]) -> str:
    """Where an Order stands that no Run works on; "" when this machine has no record of it."""
    desk, rec, order = desks.named(home.k, at[0]), home.orders.get(at, {}), _show(at)
    issue = desk.gh.get_issue(at[1]) if desk.here else None
    if not rec and issue is None:
        return ""
    title, yes = inbox.quoted(issue["title"]) if issue else _order_title(rec), f"`sia approve {order.lstrip('#')}`"
    if issue and issue["state"] != "open":
        return f"{order} {title}: it is closed. `sia order back {order.lstrip('#')}` opens it again."
    if rec.get("held"):
        return f"{order} {title}: you hold it. {yes} has it done."
    if not rec.get("approved"):
        return f"{order} {title}: it does not have your yes. {yes} has it done."
    if why := _undispatched(home, at):
        return f"{order} {title}: you approved it, but it cannot start. {why}."
    before = next((i for i, row in enumerate(_line(home)) if row.name == order), 0)
    said = "SIA tries it once more by itself" if _tried_again(home, at) else "you approved it"
    return f"{order} {title}: {said}, and it waits in line" + (f" behind {before} more." if before else ", next.")
