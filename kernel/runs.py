"""The Run record (protected Kernel): the store of `kernel/state/attempts/<id>.json` and its transitions.

A Run is its attempt JSON document, read and written whole: another Kernel version may serve the same home
(kernels.STATE_FORMAT), so keys this one does not know go back to disk untouched. Here: listing, reading, saving
and creating Runs, how one segment of a Run ends (`end_segment`: its status, its event, the summary rewrite),
recovering Runs whose process died, finding paused Runs, and the exit codes the commands return.

`k.runs` is the store of one home. It keeps the Kernel handle for what still lives there: the stop switch and
signals that tell a service stop from a person's, the guard's mark, and the leftover-process cleanup recovery does.
It is given `ended` (calls.clean_ended): what is done once a Run has its result, last of all; and `seated`
(seats.promised): whether a supervisor may sit, or be about to, in a Run's seat.

Almost every Run in a home is over, and the dispatcher asks several times a second. So what it asks is `current` (all
but the Runs at rest) and `kept` (an answer that holds until a record changes): neither reads a Run at rest again.
"""

from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from kernel import desks, filelock, processes
from kernel.records import COST_BASIS, STATUS_PLAIN, brief

EXIT_OK, EXIT_FAILED, EXIT_REFUSED, EXIT_PAUSED = 0, 1, 2, 3
EXIT_SAID = 4  # `sia open --clicked`: no page, and it said why. An app that was made earlier goes by this number (kernel/desktop.py)
# Stopped part-way, waiting for the decision maker: a stopped Run or one at its limit waits for "resume" or
# "abandon"; waiting is for an answer to a question or an approval (kernel/decision.py), then it resumes. While
# stopped, no process runs: no time is counted and nothing is spent.
PENDING = ("stopped", "limit_reached", "waiting")
# Why a Run ended that somebody stopped. end_segment finds out who it was, and puts the others in the place of a person.
BY_PERSON = "Stopped by the decision maker."
STOPPED_REASON = f"{BY_PERSON} Everything it ran has ended, and the workspace is kept."
NO_ANSWER_REASON = f"{BY_PERSON} It did not answer in time, so SIA ended everything it ran, and the workspace is kept."
NOT_BY_PERSON = {"service": "The system ended SIA (a restart of its service, or a shutdown).",
                 "guard": "The guard's emergency stop ended it."}
ASKED_BEFORE = "决定方叫停"  # how a Kernel up to SIA 0.4.0 began each of these reasons, whoever had asked
SEAT_REASON = ("This Run has no seat now. The Kernel stopped to wait, keeping the workspace and the approval. "
               "When a seat frees up, the running SIA resumes it by itself.")


def by_whom(a: dict, reason: str) -> str:
    """The reason of a stop that somebody asked for, once the Run's `stop_kind` says who it was."""
    who = NOT_BY_PERSON.get(a.get("stop_kind"))
    return who + reason.removeprefix(BY_PERSON) if who and reason.startswith(BY_PERSON) else reason


def _read(record: str) -> dict:
    """A Run's record. A stop that a Kernel up to SIA 0.4.0 wrote down is in today's words for whoever reads it (ADR-0038)."""
    a = json.loads(record)
    reason = str(a.get("reason")) if isinstance(a, dict) else ""  # a damaged record goes on as it is
    if reason.startswith(ASKED_BEFORE):
        a["reason"] = by_whom(a, STOPPED_REASON if reason.startswith(f"{ASKED_BEFORE}\u3002") else NO_ANSWER_REASON)
    return a


@dataclass(frozen=True)
class Paused:
    """How a segment ended when the Run stopped part-way and can carry on: its status is one of PENDING.

    Each constructor names what stopped the Run and writes its own `stop_kind`, which kernel/resuming.py reads.
    Two kinds have no constructor: `end_segment` decides "service" and "guard" when it records a stop, because only
    then can it see the stop switch and the guard's mark (ADR-0033).
    """
    status: str
    reason: str
    stop_kind: str = ""  # "": nothing named the cause; a person decides
    plan_wait: dict | None = None  # {"program", "until"}: only with stop_kind "plan"
    login_of: str = ""  # the program whose login it waits for: only with stop_kind "login"
    gone_model: dict | None = None  # agents.Gone as a dict: only with stop_kind "model_gone"

    def __post_init__(self) -> None:
        if self.status not in PENDING or (self.stop_kind and self.status != "stopped") \
                or (self.plan_wait is None) == (self.stop_kind == "plan") \
                or (self.gone_model is None) == (self.stop_kind == "model_gone") \
                or bool(self.login_of) != (self.stop_kind == "login"):
            raise ValueError(f"not a pause: {self!r}")

    @classmethod
    def stopped(cls, reason: str = STOPPED_REASON) -> Paused:
        """Stopped for a person to decide: a stop that was asked for, or one the Kernel explains in `reason`."""
        return cls("stopped", reason)

    @classmethod
    def limit_reached(cls, reason: str) -> Paused:
        return cls("limit_reached", reason)

    @classmethod
    def waiting(cls, reason: str) -> Paused:
        """Waiting for the decision maker to answer or approve (kernel/decision.py)."""
        return cls("waiting", reason)

    @classmethod
    def for_plan(cls, program: str, until: float, reason: str) -> Paused:
        """A plan window is at its limit: the dispatcher carries the Run on once `until` has passed (#38)."""
        return cls("stopped", reason, "plan", {"program": program, "until": until})

    @classmethod
    def for_login(cls, program: str, reason: str) -> Paused:
        """A program's login broke: the dispatcher carries the Run on once the login works again (#22)."""
        return cls("stopped", reason, "login", login_of=program)

    @classmethod
    def for_seat(cls) -> Paused:
        """No seat for this Run right now: the dispatcher carries it on when one frees up (ADR-0027)."""
        return cls("stopped", SEAT_REASON, "seat")

    @classmethod
    def for_github(cls, reason: str) -> Paused:
        """GitHub did not answer a step that can be done again: carried on once it answers (ADR-0033)."""
        return cls("stopped", reason, "github")

    @classmethod
    def for_word(cls, reason: str) -> Paused:
        """Nobody can tell from the Kernel config whether everyone may read what the delivery writes: carried on once one can
        (ADR-0025)."""
        return cls("stopped", reason, "word")

    @classmethod
    def for_model(cls, reason: str) -> Paused:
        """An agent program's model service was not there: carried on by itself, as often as it takes (ADR-0033)."""
        return cls("stopped", reason, "model")

    @classmethod
    def for_gone_model(cls, reason: str, gone: dict) -> Paused:
        """An agent program's model endpoint does not have the model: tried again by itself like for_model, and at once when the
        Kernel config asks for another or at another address (ADR-0033)."""
        return cls("stopped", reason, "model_gone", gone_model=gone)

    @classmethod
    def crashed(cls, reason: str) -> Paused:
        """The process driving the Run is gone: carried on by itself, a limited number of times (ADR-0033)."""
        return cls("stopped", reason, "crash")


@dataclass(frozen=True)
class Finished:
    """How a segment ended when the Run has its result. With `more` (end_segment) another segment follows."""
    status: str
    reason: str
    # "approver" / "gate": a review refused the candidate. "picking": it ended a round of its own that only a person could carry on.
    refused_by: str = ""  # The failure pause skips these (#780)

    def __post_init__(self) -> None:
        if self.status not in ("succeeded", "failed", "abandoned") or (self.refused_by and self.status != "failed"):
            raise ValueError(f"not a result: {self!r}")

    @classmethod
    def succeeded(cls, reason: str) -> Finished:
        return cls("succeeded", reason)

    @classmethod
    def failed(cls, reason: str, refused_by: str = "") -> Finished:
        return cls("failed", reason, refused_by)

    @classmethod
    def abandoned(cls, reason: str) -> Finished:
        return cls("abandoned", reason)


class Refused(Exception):
    """A command was refused; str() is a plain explanation for a person."""


class Busy(Refused):
    """Another command is at work in this home, so this one did not begin."""


def ctx(a: dict) -> dict:
    """Which request, history, workspace and code this segment uses: the check's own copy during the self-change check (kernel/version_flow.py)."""
    return a["check"] if a.get("phase") == "check" else a


def state_dir(kernel_dir: Path) -> Path:
    """Where the Runs' records are: one `<id>.json` per Run. The handle keeps it as k.state_dir."""
    return kernel_dir / "state" / "attempts"


def driven(a: dict) -> bool:
    """Whether the process that drives this Run is there."""
    return processes.there(a, "supervisor_pid")


def driven_here(a: dict) -> bool:
    """Whether it is this one. After a restart this process can have the number of the one before."""
    return a.get("supervisor_pid") == os.getpid() and driven(a)


# What a Run's status says. Outside this module the Kernel asks these instead of comparing the status to a string
# (tests/test_boundaries.py checks that). `a` is a Run, or an event that carries one's status (attempt_ended).

def is_running(a: dict) -> bool:
    return a.get("status") == "running"


def _driven_till_over(a: dict) -> bool:
    """Whether a process has to be there for this Run, from its first step until its change is in."""
    return is_running(a) or is_succeeded(a) and unfinished(a)


def is_stopped(a: dict) -> bool:
    return a.get("status") == "stopped"


def is_limit_reached(a: dict) -> bool:
    return a.get("status") == "limit_reached"


def is_waiting(a: dict) -> bool:
    return a.get("status") == "waiting"


def is_pending(a: dict) -> bool:
    """Paused part-way (PENDING): stopped, at a limit, or waiting for the decision maker."""
    return a.get("status") in PENDING


def is_succeeded(a: dict) -> bool:
    return a.get("status") == "succeeded"


def is_failed(a: dict) -> bool:
    return a.get("status") == "failed"


def is_abandoned(a: dict) -> bool:
    return a.get("status") == "abandoned"


def is_finished(a: dict) -> bool:
    """Succeeded, failed or abandoned: a Finished ending was recorded. Not the opposite of `unfinished`, which also
    counts a succeeded Run that has not landed yet."""
    return a.get("status") in ("succeeded", "failed", "abandoned")


def ready_to_resume(a: dict, open_items) -> bool:
    """May a person's `sia resume` carry this paused Run on now? Yes, unless it is waiting and the decision maker
    still has items open for it. `open_items(run_id)` lists those; it is asked only for a waiting Run.
    The dispatcher carrying an answered wait on by itself asks one thing more (parallel.Pool): that the Kernel
    Line is not holding the Run for an approval or the guard (kernel_flow.holding)."""
    return a["status"] != "waiting" or not open_items(a["id"])


def unfinished(a: dict) -> bool:
    """This Run has not ended. Everything counts except failed, abandoned, and succeeded with its version swapped in
    (or nothing to swap in). That includes waiting for the decision maker, stopped part-way, and passed review while
    being published or queued to swap in. One Order has at most one unended Run at a time (lesson of live a-0114)."""
    if a["status"] in ("failed", "abandoned"):
        return False
    return not (a["status"] == "succeeded" and a.get("phase", "done") == "done")


def in_work(a: dict) -> bool:
    """A process is on this Run now, or should be: running, or landing."""
    return unfinished(a) and not is_pending(a)


def status_plain(a: dict) -> str:
    """How this Run stands, in words. One that Review passed is not done before it has landed, although its record says "succeeded"."""
    status = "running" if in_work(a) else a["status"]
    return STATUS_PLAIN.get(status, status)


# A folder's time as young as this may be the time of its next change too: file systems keep it to 2 s at the coarsest.
YOUNG_NS = 2 * 10**9
# A file that was written in place, by hand, leaves its folder's time as it was: it is found this many seconds later.
EVERY_FILE_SECONDS = 5


class RunStore:
    def __init__(self, k, ended: Callable[..., None], seated: Callable[[dict], bool]) -> None:
        self.k = k
        self.ended = ended
        self.seated = seated
        self._files: dict[str, tuple] = {}  # each Run's file, and which writing of it was there at the last look
        self._awake: set[str] = set()  # those of _files that were not read, or not found at rest, since they were written
        self._changes = 0  # how many looks found another writing of a file, a new file, or one gone
        self._folder = (None, 0.0)  # the folder's time at the last look, and until when it stands for every file's
        self._kept: dict = {}

    def all(self) -> list[dict]:
        if not self.k.state_dir.exists():
            return []
        out = [_read(p.read_text()) for p in self.k.state_dir.glob("*.json")]
        return sorted(out, key=lambda a: a["number"])

    def current(self, also=()) -> list[dict]:
        """The Runs that are not at rest, as all() gives them. At rest: over, with no supervisor in its seat any more
        (one may still be closing the Order). `also`: the ids of Runs to give at rest too."""
        self._look()
        also, out = {f"{x}.json" for x in also}, []
        for name in self._awake | (also & self._files.keys()):
            try:
                with open(self.k.state_dir / name, encoding="utf-8") as f:
                    read, a = filelock.identity(os.fstat(f.fileno())), _read(f.read())
            except FileNotFoundError:
                continue  # gone since the look
            if not unfinished(a) and not self.seated(a):
                if read == self._files[name]:  # else it was written since the look, and the next one finds that
                    self._awake.discard(name)
                if name not in also:
                    continue
            out.append(a)
        return sorted(out, key=lambda a: a["number"])

    def kept(self, what, rests_on, work_out: Callable):
        """work_out(), and the same answer again until a Run's record changes, or rests_on: all else it goes by.
        Everyone who asks gets the same one: read it, do not change it."""
        now = self.changes(), rests_on  # before the work: a change meanwhile makes it anew
        if what not in self._kept or self._kept[what][0] != now:
            self._kept[what] = now, work_out()
        return self._kept[what][1]

    def changes(self) -> int:
        """Another number than before once any Run's record has changed."""
        self._look()
        return self._changes

    def _look(self) -> None:
        """Find the files that were written since the last look. Each writing puts a new file into the folder
        (filelock.replace_text), which changes the folder's own time: while that is the same, no file is looked at."""
        began = time.time_ns()
        try:
            at = os.stat(self.k.state_dir).st_mtime_ns  # before the files: a writing meanwhile shows in the next look
        except FileNotFoundError:
            at = None
        if at == self._folder[0] and time.monotonic() < self._folder[1]:
            return
        files = {}
        if at is not None:
            with os.scandir(self.k.state_dir) as entries:
                for entry in entries:
                    if entry.name.endswith(".json"):
                        try:
                            files[entry.name] = filelock.identity(entry.stat())
                        except FileNotFoundError:
                            pass
        if files != self._files:
            self._awake = {name for name, st in files.items() if name in self._awake or st != self._files.get(name)}
            self._files, self._changes = files, self._changes + 1
        old = at is None or began - at > YOUNG_NS
        self._folder = at, time.monotonic() + EVERY_FILE_SECONDS if old else 0.0

    def get(self, attempt_id: str) -> dict:
        return _read((self.k.state_dir / f"{attempt_id}.json").read_text())

    def save(self, a: dict) -> None:
        self.k.state_dir.mkdir(parents=True, exist_ok=True)
        f = self.k.state_dir / f"{a['id']}.json"
        filelock.replace_text(f, json.dumps(a, ensure_ascii=False, indent=1))

    def enter_running(self, a: dict, *, in_line: bool = False, keep_reason: bool = False) -> None:
        """This process drives the Run from here: status running, its pid recorded so a stop and recovery find it,
        the dispatcher's claim from creating it (starter_pid) dropped, saved. The caller clears the stop switch and
        installs the stop signals itself: the places that start a segment differ there.
        in_line: waiting for its turn to land (version_flow). keep_reason: a project Run keeps its last reason while
        it checks out or waits for the landing lock (project_flow._done builds the final reason from it)."""
        a["status"] = "running"
        if not keep_reason:
            a["reason"] = ""
        processes.name(a, "supervisor_pid", os.getpid())
        if in_line:
            a["in_line"] = True
        a.pop("starter_pid", None)
        self.save(a)

    def take_up(self, attempt_id: str, action: str) -> dict | None:
        """This process drives the Run from here, if it is still there for the taking: a new one that nobody took up yet ("start"), or
        one that waits ("resume"). Else None. It is named in the record before it starts anything, so nobody takes the Run for a crash.
        A new one keeps starter_pid until its first step (enter_running): until then a process that ends has not begun.
        "give_up": one that waits, only so that nobody else has it meanwhile. Returned as it was before."""
        with self.in_one_hand():
            a = self.get(attempt_id)
            if action == "start" and is_running(a) and a["supervisor_pid"] == a.get("starter_pid"):
                processes.name(a, "supervisor_pid", os.getpid())
                self.save(a)
            elif action == "resume" and is_pending(a):
                self.resumed(a)
            elif action == "give_up" and is_pending(a):
                self.enter_running(dict(a))
            else:
                return None
        return a

    def in_one_hand(self):
        """Until the with block ends nobody else says who has a Run: gives it a seat, takes it up, puts it down because its process is gone
        or did not answer, or writes down that a person has it go on or holds its Order. Each of them reads the record first. The name of
        the file is an interface between Kernels."""
        return filelock.hold(self.k.kernel_dir / "state" / "seats.lock")

    def resumed(self, a: dict) -> None:
        """This process carries the Run on from where it paused: what stopped it no longer holds, and it counts one more resume.
        It is on record as running at once. Else a change that goes in would save it as stopped for no cause, and when this process
        is killed then, nobody takes it up and nobody is told."""
        a["resumes"] += 1
        for over in ("stop_kind", "plan_wait", "in_line"):
            a.pop(over, None)
        self.k.record.event("attempt_resumed", a["id"], spent_so_far_usd=a["spent_usd"])
        self.enter_running(a)

    def end_segment(self, a: dict, ending: Paused | Finished, *, more: bool = False) -> None:
        """Record how this segment ended. Each Run has one attempt_ended: a Run stopped part-way records attempt_paused;
        one with more segments to come (more: the version flow goes on, see kernel/version_flow.py) records segment_ended."""
        from kernel import resuming
        status, reason, paused = ending.status, ending.reason, isinstance(ending, Paused)
        a.pop("gone_model", None)  # kept while the Run tries again: only another ending says it is over (gates.failure_streak)
        a.pop("given_up", None)  # what a person was told of was the stop before this one (resuming.Resumer.hand_over)
        if paused and ending.stop_kind:
            a["stop_kind"] = ending.stop_kind
            a.pop("plan_wait", None)  # one left when a Run paused for its plan could not start again
            if ending.plan_wait is not None:
                a["plan_wait"] = dict(ending.plan_wait)
            if ending.gone_model is not None:
                a["gone_model"] = dict(ending.gone_model)
            if ending.login_of:
                a["login_of"] = ending.login_of
        # With more segments to come this process goes on (the version flow): record it, so other processes see it is alive.
        owner = os.getpid() if (more and not paused) else None
        if status == "stopped" and reason in (STOPPED_REASON, NO_ANSWER_REASON) and not a.get("stop_kind") and self.k.stopped_by_service():
            a["stop_kind"] = "service"  # the system ended the dispatcher (service restart, shutdown), not a person: it resumes by itself (ADR-0033)
        elif status == "stopped" and not ending.stop_kind and resuming.person_reason(reason):
            # A person's stop is marked by kind, not only by its words, and a kind left from an earlier stop is
            # replaced: no leftover kind can make it carry on by itself (ADR-0038).
            a["stop_kind"] = "person"
            a.pop("plan_wait", None)
        if status == "stopped" and a.get("stop_kind") not in resuming.WAITS and resuming.ended_by_guard(self.k, a):
            # The guard's hard stop ended it, whenever it started: a person's stop, decided now (ADR-0033).
            a["stop_kind"] = "guard"
        if status == "stopped":
            reason = by_whom(a, reason)
        a.update(status=status, reason=reason, supervisor_pid=owner, agent_pgid=None)
        if owner is None:
            a.pop("began", None)
        self.save(a)
        kind = "attempt_paused" if paused else ("segment_ended" if more else "attempt_ended")
        cause = {"refused_by": ending.refused_by} if not paused and ending.refused_by else {}
        if status == "stopped" and a.get("stop_kind"):
            cause = {"stop_kind": a["stop_kind"]}  # the failure pause counts the stops for a model service (gates.failure_streak)
        self.k.record.event(kind, a["id"], status=status, reason=reason, phase=a.get("phase"),
                            spent_usd=a["spent_usd"], active_seconds=round(a["active_seconds"], 2), **cause)
        self.k.record.write_summary(self.all())
        if kind == "attempt_ended":
            self.ended(self.k, a)

    def recover(self) -> None:
        """A Run whose supervisor process exited by accident counts as stopped, whatever phase it is in: one that was at work,
        once the processes left of it are ended, and one whose work was done and whose change was going in. Its workspace is
        kept, and the dispatcher resumes it by itself (ADR-0033): every Line can carry on from each of its phases."""
        for a in self.current():
            if driven(a) or not _driven_till_over(a):
                continue
            with self.in_one_hand():
                a = self._left(a)
                if a is None:
                    continue
                said = self.last_words(a["id"])
                said = f" It said last: {said}" if said else ""
                if is_running(a):
                    self.k.kill_run(a)
                    self.end_segment(a, Paused.crashed("SIA's Kernel process exited by accident. The Kernel ended what was "
                                                       f"still running and treated it as stopped.{said}"))
                else:
                    self.end_segment(a, Paused.crashed("SIA's Kernel process exited by accident while the finished change was going "
                                                       f"in. The Kernel treated it as stopped.{said}"))

    def last_words(self, attempt_id: str) -> str:
        """The last line that the Run's latest process wrote: the error, when it died of one."""
        logs = (self.k.runs_dir / attempt_id).glob("worker-*.log")
        try:
            text = max(logs, key=lambda f: f.stat().st_mtime_ns).read_text(errors="replace")
        except (OSError, ValueError):
            return ""
        return brief(next((x for x in reversed(text.splitlines()) if x.strip()), ""), 300)

    def _left(self, a: dict) -> dict | None:
        """This Run as its process left it, if it was at work until then. So it is read again until nothing was written since that
        process was found gone: by then it may have written how the Run ended, or another one may have taken the Run up."""
        while _driven_till_over(a) and not driven(a):
            read, a = a, self.get(a["id"])
            if a == read:
                return a
        return None

    def pending(self, number: int | None = None, one: bool = False) -> dict:
        """The Runs stopped part-way. number: which Run; one: without a number, only one may be stopped (in parallel several can be)."""
        pending = [a for a in self.all() if a["status"] in PENDING]
        if number is not None:
            pending = [a for a in pending if a["number"] == number]
            if not pending:
                raise Refused(f"Run {number} is not stopped part-way. There is nothing to resume or abandon.")
        if not pending:
            raise Refused("No Run is stopped part-way now. There is nothing to resume or abandon.")
        if one and len(pending) > 1:
            listed = ", ".join(f"Run {a['number']}" for a in pending)
            raise Refused(f"{len(pending)} Runs are stopped part-way now ({listed}). Say which one to abandon, for example "
                          f"`sia abandon {pending[0]['number']}`.")
        return pending[0]

    def next_number(self) -> int:
        """Above that of every Run with a record: when one is lost, no new Run may take the number of another."""
        return max((a["number"] for a in self.all()), default=0) + 1

    def create(self, request: str, item: dict | None = None) -> dict:
        """A new Run record, numbered and its start recorded; not saved yet (landing.start prepares its workspace, then
        saves it). Called by one process only, so numbers do not repeat, but for one: when SIA was killed in between,
        this Run gets the same number, and the workspace from then is put aside."""
        number = self.next_number()
        attempt_id = f"a-{number:04d}"
        workspace = self.k.home / "work" / attempt_id
        if workspace.exists():
            workspace.rename(workspace.with_name(f"{attempt_id}-before-{time.time_ns()}"))
        a = {"id": attempt_id, "number": number, "request": request, "status": "running",
             "reason": "", "spent_usd": "0", "cost_basis": COST_BASIS, "active_seconds": 0.0, "resumes": 0,
             "calls": [], "session_totals": {},
             "history": [], "starter_pid": os.getpid(), "agent_pgid": None, "item": item,
             **({"item": None, "order": item} if item and "desk" in item else {}),  # an Order from a project's own queue (ADR-0027)
             "workspace": str(workspace), "log_dir": str(self.k.runs_dir / attempt_id)}
        processes.name(a, "supervisor_pid", os.getpid())
        self.k.record.event("attempt_started", a["id"], request=request, workspace=a["workspace"],
                            item=item["number"] if a["item"] else None,
                            **({"ref": desks.show(a)} if a.get("order") else {}))
        return a
