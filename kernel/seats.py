"""Seats: which slots each Agency (SIA itself, each registered project) gets (protected Kernel, ADR-0027 step 1b).

When no slot in the Kernel config's agent.slots names an agency, dispatch only counts free places (Counted), and each Run
picks its slot number at its first agent call. Every home needs `strays`, which finds the supervisors at work.

Once agencies are named:
- A slot with no agency (or "sia") is in the shared pool, for SIA. A slot with a project name is only for that
  project and is not lent out, even when free. A project that got no seat uses the shared pool.
- Seats only bound concurrency. They bind no program, session or folder: a new Run uses the programs written on
  its seat; a resumed Run takes any free seat of its own Agency.
- The dispatcher picks the seat and writes it into the Run state (slot, seat_holder) before it starts the
  supervisor. The supervisor first checks the token and writes its own process id. Whenever the dispatcher dies, a
  new dispatcher can still tell which seats are taken and does not give them to anyone else.
"""

from __future__ import annotations

import os
import time
import uuid

from kernel import agents, desks, processes, runs
from kernel.limits import ConfigError

SIA = "sia"
TOKEN = "SIA_SEAT_TOKEN"  # the token the dispatcher gives the supervisor, through an environment variable
# The dispatcher wrote the seat, started the supervisor, then died: if the supervisor has not taken over within this
# many seconds, treat it as never started.
TAKEOVER_SECONDS = 30


def agency_of(a: dict) -> str:
    """Which Agency this Run belongs to: a project's Run is the project name, everything else is SIA."""
    return (desks.order_of(a) or {}).get("project") or (a.get("project") or {}).get("name") or SIA


def check(cfg, team: agents.Team) -> None:
    """Refuse wrong seats (a dispatcher that meets this while running keeps the config from before the change)."""
    from kernel import line_packages
    for i, slot in enumerate(team.slots, 1):
        unknown = sorted(set(slot) - {*agents.ROLES, "agency"})
        if unknown:
            raise ConfigError(f"SIA did not start: slot {i} in the Kernel config's agent.slots has unknown {', '.join(unknown)} "
                              "(only implementer, reviewer and agency are known).")
        if not line_packages.NAME_RE.fullmatch(slot.get("agency", SIA)):
            raise ConfigError(f"SIA did not start: the agency of slot {i} in the Kernel config's agent.slots is {slot['agency']!r}. "
                              "Write a project name (lowercase letters, digits and hyphens), or sia.")
    if not team.assigned:
        return
    if len(team.slots) != cfg.parallel_attempts:
        raise ConfigError(f"SIA did not start: some slots in the Kernel config's agent.slots name an agency, so the slots must "
                          f"match exactly. There are {len(team.slots)}; parallel_attempts is {cfg.parallel_attempts}.")
    if not team.slots_of(SIA):
        raise ConfigError("SIA did not start: every slot in the Kernel config's agent.slots is given to a project. "
                          "Leave at least one for SIA itself (no agency).")


def handed_to(program: str, places: int, slots: list[dict], behind: list[dict]) -> list[dict]:
    """agent.slots once this program takes over all new work. A Run keeps the programs that it began with, so while one is not over that
    began with others (behind: others_of), these keep a slot behind the program's own, one for each place: a new Run takes the first that
    can work (Team.assign). Where Agencies have seats of their own, each keeps its number of them and no slot can be added (check)."""
    mine = dict.fromkeys(agents.ROLES, program)
    if any("agency" in s for s in slots):
        return [{**s, **mine} for s in slots]
    return slots if not behind and all(s == mine for s in slots) else [dict(mine) for _ in range(places)] + behind


def others_of(program: str, attempts: list[dict], slots: list[dict]) -> list[dict]:
    """The pairs of programs that those of these Runs began with that are not over, each once, but for this program alone. One that has
    none on record yet is about to take them from one of these slots, as its supervisor read them (Kernel.programs). One with a program
    that none of these slots names does not count: it cannot go on now either (agents.Team.adapter_for)."""
    named = {program, *(s[r] for s in slots for r in agents.ROLES)}
    pairs = [{r: began.get(r, program) for r in agents.ROLES} for a in attempts if runs.unfinished(a)
             for began in ([a["programs"]] if isinstance(a.get("programs"), dict) else slots)]
    return [pair for i, pair in enumerate(pairs) if {program} != {*pair.values()} <= named and pair not in pairs[:i]]


def room(k, cfg, team: agents.Team, workers, adopted):
    """The places left this round."""
    live = {*workers, *adopted}
    if not team.assigned:
        return Counted(k, cfg, team, live)
    return Assigned(k, cfg, team, live)


# ---------------------------------------------------------------- the supervisor takes over

def claim(k, attempt_id: str) -> bool:
    """The supervisor's first step once started: is the seat still mine? If so, write my process id. If another
    supervisor has started already, or the dispatcher that sent me died and I came too late (the seat may be someone
    else's now), return False and exit. Without a token (not dispatched by seat), check nothing."""
    token = os.environ.pop(TOKEN, None)
    if token is None:
        return True
    with k.runs.in_one_hand():
        a = k.runs.get(attempt_id)
        holder = a.get("seat_holder") or {}
        late = not _there(holder.get("dispatcher")) and time.time() - holder.get("at", 0) >= TAKEOVER_SECONDS
        if holder.get("token") != token or late:
            k.record.event("seat_lost", attempt_id, slot=a.get("slot"))
            return False
        holder["worker"] = _me()
        k.runs.save(a)
    return True


def claimed_by(a: dict) -> int | None:
    """The process id of the live supervisor that took this Run's seat."""
    worker = (a.get("seat_holder") or {}).get("worker")
    return worker["pid"] if _there(worker) else None


def occupied(a: dict, live: set[str]) -> bool:
    """This Run holds a seat now. live: this dispatcher's supervisors that have not exited."""
    return runs.is_running(a) or a["id"] in live or promised(a)


def promised(a: dict) -> bool:
    """A supervisor sits in the seat, or one another dispatcher just started may be about to sit."""
    if claimed_by(a) is not None:
        return True
    holder = a.get("seat_holder") or {}
    return bool(holder) and not holder.get("worker") \
        and 0 <= time.time() - holder.get("at", 0) < TAKEOVER_SECONDS and holder.get("dispatcher") != _me()


def _me() -> dict:
    """This process. A restart for a Kernel switch leaves it the same one."""
    return processes.name({}, "pid", os.getpid())


def _there(who) -> bool:
    return isinstance(who, dict) and processes.there(who, "pid")


# ---------------------------------------------------------------- the places this round

class Counted:
    """No slot names an agency: only count free places."""

    def __init__(self, k, cfg, team, live) -> None:
        self.k, self.cfg, self.team, self.live = k, cfg, team, live
        self.free = cfg.parallel_attempts - len(live)

    @property
    def full(self) -> bool:
        return self.free <= 0

    def resume_seat(self, a: dict) -> int | None:
        return None if self.full else 0

    def new_seat(self, agency: str, closed: dict) -> int | None:
        return 0 if self.can_start(closed) else None

    def can_start(self, closed: dict) -> bool:
        """Whether a place can take new work (one no dispatch gate holds back)."""
        if self.full:
            return False
        if not closed:
            return True
        busy = {a["slot"] for a in self.k.runs.current(also=self.live) if "slot" in a
                and (runs.is_running(a) or a["id"] in self.live)}
        spent = {p for p, g in closed.items() if g.kind in ("quota", "login")}
        return any(self.team.works(i, closed, spent) for i in self.team.free(busy))

    def has_own_seats(self, agency: str) -> bool:
        return False

    def sit(self, attempt_id: str, seat: int) -> tuple[bool, str | None]:
        """Sit down: returns (sat down or not, the supervisor's token -- none when not dispatched by seat)."""
        self.live.add(attempt_id)
        self.free -= 1
        return True, None


class Assigned:
    """Dispatch by seat: each Agency uses its own seats."""

    def __init__(self, k, cfg, team, live) -> None:
        self.k, self.team, self.live = k, team, set(live)
        holding = [a for a in k.runs.current(also=live) if occupied(a, live)]
        self.runs = {a["id"] for a in holding}
        self.taken = {a["slot"] for a in holding if "slot" in a}
        self.left = cfg.parallel_attempts - len(holding)  # just switched to seats, or just lowered: more may run than there are seats

    def _free(self, agency: str) -> list[int]:
        return [] if self.left <= 0 else [i for i in self.team.slots_of(agency) if i not in self.taken]

    @property
    def full(self) -> bool:
        return self.left <= 0 or all(i in self.taken for i in range(len(self.team.slots)))

    def resume_seat(self, a: dict) -> int | None:
        free = self._free(agency_of(a))
        if a["id"] in self.runs or not free:
            return None
        if a.get("slot") in free:
            return a["slot"]
        same = [i for i in free if self.team.programs_at(i) == a.get("programs")]
        return (same or free)[0]

    def new_seat(self, agency: str, closed: dict) -> int | None:
        return next((i for i in self._free(agency)
                     if not any(p in closed for p in self.team.programs_at(i).values())), None)

    def can_start(self, closed: dict) -> bool:
        return any(self.new_seat(x, closed) is not None for x in self.team.agencies)

    def has_own_seats(self, agency: str) -> bool:
        return agency != SIA and agency in self.team.agencies

    def sit(self, attempt_id: str, seat: int) -> tuple[bool, str | None]:
        """Look once more under the lock before sitting: since this round began, a supervisor the last dispatcher started may have just taken over."""
        token = uuid.uuid4().hex
        with self.k.runs.in_one_hand():
            everyone = self.k.runs.current(also={attempt_id, *self.live})
            a = next(x for x in everyone if x["id"] == attempt_id)
            running_elsewhere = runs.is_running(a) and not runs.driven_here(a)
            if running_elsewhere or a["id"] in self.live or promised(a):
                return False, None  # a supervisor works on this Run already (or is about to)
            if any(x.get("slot") == seat and occupied(x, self.live) for x in everyone if x["id"] != attempt_id):
                return False, None  # another Run just took the seat
            fresh = "programs" not in a
            if fresh:
                a["programs"] = self.team.programs_at(seat)
            a.update(slot=seat, seat_holder={"token": token, "dispatcher": _me(), "at": time.time(),
                                             "worker": None})
            self.k.runs.save(a)
        if fresh:
            self.k.record.event("programs_assigned", attempt_id, slot=seat, programs=a["programs"], notes=[])
        self.runs.add(attempt_id)
        self.taken.add(seat)
        self.left -= 1
        self.live.add(attempt_id)
        return True, token


def strays(k, live: set[str]) -> dict[str, int]:
    """The supervisors at work that an earlier dispatcher started and this one does not know yet: {Run: process id}. Some were there when it
    began, others took over since. live: the Runs of those that it knows."""
    out = {}
    for a in k.runs.current():
        if a["id"] in live:
            continue
        pid = a["supervisor_pid"] if runs.in_work(a) and not runs.driven_here(a) else claimed_by(a)
        if pid is not None:
            out[a["id"]] = pid
    return out


def status_line(team: agents.Team, registered) -> str:
    """`sia status`: who the seats are given to."""
    if not team.assigned:
        return ""
    parts = [f"{'SIA' if x == SIA else x} {len(team.slots_of(x))}"
             + (" (slots with no agency or with sia; projects with no seat use them too)" if x == SIA else
                "" if x in registered else " (this project is not registered; left empty)") for x in team.agencies]
    return "Seats: " + ", ".join(parts) + "."
