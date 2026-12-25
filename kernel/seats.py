"""Seats: which slots each Agency (SIA itself, each registered project) gets (protected Kernel, ADR-0027 step 1b).

Used only when some slot in the Kernel config's agent.slots names an agency. When none does, only the Counted path is
left: dispatch counts free places as before, and each Run picks its slot number at its first agent call.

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

from kernel import agents, desks, filelock, gates, runs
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
    if cfg.parallel_attempts <= 1 or len(team.slots) != cfg.parallel_attempts:
        raise ConfigError(f"SIA did not start: some slots in the Kernel config's agent.slots name an agency, so the slots must "
                          f"match exactly. There are {len(team.slots)}; parallel_attempts is {cfg.parallel_attempts} (it must be more than 1).")
    if not team.slots_of(SIA):
        raise ConfigError("SIA did not start: every slot in the Kernel config's agent.slots is given to a project. "
                          "Leave at least one for SIA itself (no agency).")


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
    with filelock.hold(_lock(k)):
        a = k.runs.get(attempt_id)
        holder = a.get("seat_holder") or {}
        late = not _alive(holder.get("dispatcher")) and time.time() - holder.get("at", 0) >= TAKEOVER_SECONDS
        if holder.get("token") != token or late:
            k.record.event("seat_lost", attempt_id, slot=a.get("slot"))
            return False
        holder["worker"] = _me()
        k.runs.save(a)
    return True


def claimed_by(a: dict) -> int | None:
    """The process id of the live supervisor that took this Run's seat."""
    worker = (a.get("seat_holder") or {}).get("worker")
    return worker["pid"] if _alive(worker) else None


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


def perhaps_seated(a: dict) -> bool:
    """promised(a), or nobody can tell just now whether its supervisor is still there. A Run without one is put to rest
    and not asked about again (runs.RunStore.current), so one ps that gives no answer must not do that."""
    from kernel import keeper
    worker = (a.get("seat_holder") or {}).get("worker")
    return promised(a) or isinstance(worker, dict) and keeper.perhaps_same_process(worker.get("pid"), worker.get("born"))


def _me() -> dict:
    """This process. The system reuses process ids, so only the id plus its start time tells it is the same one
    (a restart for a Kernel switch keeps the start time)."""
    from kernel import keeper
    return {"pid": os.getpid(), "born": keeper.born_at(os.getpid())}


def _alive(who) -> bool:
    from kernel import keeper
    return isinstance(who, dict) and keeper.same_process(who.get("pid"), who.get("born"))


def _lock(k):
    return k.kernel_dir / "state" / "seats.lock"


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
        return None if self.full else 0

    def can_start(self, closed: dict) -> bool:
        """Whether a place can take new work (one no dispatch gate holds back)."""
        if self.full:
            return False
        if not closed:
            return True
        busy = {a["slot"] for a in self.k.runs.current(also=self.live) if "slot" in a
                and (runs.is_running(a) or a["id"] in self.live)}
        usable, _ = gates.blocked_slots(self.team, busy, self.cfg.parallel_attempts, closed)
        return bool(usable)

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
        with filelock.hold(_lock(self.k)):
            everyone = self.k.runs.current(also={attempt_id, *self.live})
            a = next(x for x in everyone if x["id"] == attempt_id)
            running_elsewhere = runs.is_running(a) and a.get("supervisor_pid") != os.getpid()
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
    """Supervisors the last dispatcher started that only just took over: {Run: process id}. A new dispatcher cannot see them at start; it adopts them later."""
    out = {}
    for a in k.runs.current():
        pid = claimed_by(a) if a["id"] not in live else None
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
