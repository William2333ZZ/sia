"""The serve loop (protected Kernel, ADR-0016; locked Order #25): the one behind `sia serve` and `sia resume` in every home.

- The dispatching process (`sia serve` / `sia resume`) holds the run lock and runs no Run itself: it opens a separate
  supervisor process for each Run (worker_main below), at most parallel_attempts at once, 1 or more, then waits for them
  to end and dispatches new ones.
- A dispatcher starts a Run of an older Kernel from that Kernel's own code (WORKER_BOOT). So the name of this module and
  worker_main with its arguments are an interface between Kernels: they stay as they are.
- Each Run is still one implementer plus one reviewer on one Order; an Order with a Run in progress (or stopped
  part-way) is not dispatched again.
- While one Run waits for the decision maker, the others go on; once answered, the dispatcher carries that Run on (the
  same Run, the same session).
- Whether and when a Run stopped because the Kernel process was gone, the system ended it, or GitHub could not be
  reached carries on by itself is decided only by kernel/resuming.decide (ADR-0033); this code follows it. Runs
  waiting for plan usage, a seat or a login are carried on by their own loops below. Whatever a Run waited
  for, a supervisor that dies before it takes the Run over makes it a crash (_never_taken_over), which decide caps.
- One stop stops everything: every supervisor watches the same stop switch, and the dispatcher clears the switch only
  after they have all stopped.
- The version swap queue, merges and the shared reservation of the total limit are in kernel/version_flow.py and
  kernel/supervisor.py.
- The keeper (ADR-0026, kernel/keeper.py) is also started by this loop: when its interval is up and there is something
  new to look at, it runs a round in a separate process, taking no slot. With no keeper in the Kernel config, each
  round only asks once and does nothing.
"""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from kernel import (agents, decision, desks, dispatch, gates, keeper, kernel_flow, kernels, landing, limits,
                    login_check, order_queue, picking, processes, project_queues, publish, questions, resuming, runs, seats, tidy,
                    workflow_host)
from kernel.records import attempt_text, brief

REPO = Path(__file__).resolve().parent.parent
WORKER_BOOT = ("import sys; sys.path.insert(0, sys.argv[1]); from kernel import parallel; "
               "sys.exit(parallel.worker_main(*sys.argv[2:]))")
POLL_SECONDS = 0.2
# How long to wait (seconds) before looking at GitHub again for new work while slots are free. Look at once when a
# slot just freed up or the decision maker just approved a new Order (the approval record changed); otherwise there is
# no need to ask GitHub every round.
ITEM_POLL_SECONDS = 60
# How long to wait (seconds) before trying again when GitHub is still unreachable after a few retries. Slots at work go on meanwhile.
GITHUB_RETRY_SECONDS = 30


# ---------------------------------------------------------------- a Run's supervisor process

def worker_main(home: str, attempt_id: str, action: str) -> int:
    """Drive a Run until it has an outcome or stops; once an Order's Run has an outcome, close it or mark it failed. Then
    delete what old Runs left."""
    # A Run gives way to the person's own programs: all that it starts inherits this. os.nice(10) fails from the last place
    os.setpriority(os.PRIO_PROCESS, 0, os.getpriority(os.PRIO_PROCESS, 0) + 10)
    from kernel.supervisor import Kernel
    k = Kernel(Path(home))
    k.worker = True
    if not seats.claim(k, attempt_id):
        return runs.EXIT_PAUSED  # another supervisor has started already: touch nothing
    k.config.follow_last_good = True
    cfg, adapter = k.config.startable(k)
    a = k.runs.get(attempt_id)
    k.record.event("worker_code", attempt_id, kernel=a.get("kernel"), code=str(REPO))
    # What the dispatcher read may be out of date (say, abandoned or stopped meanwhile): go by what it is now.
    if (action == "start" and not runs.is_running(a)) or (action == "resume" and not runs.is_pending(a)):
        return runs.EXIT_PAUSED
    if action == "resume":
        k.runs.resumed(a)
    code, text = landing.drive(k, a, cfg, adapter)
    order_queue.settle_item(k, k.runs.get(attempt_id), text)
    tidy.by_itself(k)
    return code


def _spawn(k, attempt_id: str, action: str, token: str | None = None) -> subprocess.Popen:
    """token: the supervisor's token when dispatching by seat (ADR-0027)."""
    log_dir = k.runs_dir / attempt_id
    log_dir.mkdir(parents=True, exist_ok=True)
    seq = len(list(log_dir.glob("worker-*.log"))) + 1
    log = open(log_dir / f"worker-{seq}.log", "w")
    # The supervisor starts from the Kernel recorded when this Run began (a Kernel switch does not touch Runs already started, #88).
    a = k.runs.get(attempt_id)
    if kernels.taken_out(k, a.get("kernel")):
        kernels.stamp(k, a)
    code = kernels.code_root(k, a)
    k.record.event("worker_started", attempt_id, action=action, code=str(code))
    with log:
        return subprocess.Popen([sys.executable, "-I", "-c", WORKER_BOOT, str(code), str(k.home), attempt_id,
                                 action], stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                                env={**os.environ, seats.TOKEN: token} if token else None)


# ---------------------------------------------------------------- dispatch

def serve(k, until_idle: bool = False, held_back: Callable[[], str] = lambda: "", by_the_job: bool = False) -> tuple[int, str]:
    """Dispatch. The approved Orders are the queue: whichever slot frees up takes the next one. When the queue is empty
    and all slots are free, it stays and waits for new approvals (`sia stop` or Ctrl-C stops it); with until_idle it
    stops and reports (#39). held_back: whether the service has to leave SIA stopped, and what to say then. by_the_job: the
    service started this, so the record says it."""
    target = kernels.should_reexec(k)
    if target is not None:  # the decision maker switched Kernels: the dispatcher starts straight from the current one (#88)
        kernels.reexec(k, target, "serve_start")
    try:
        cfg, _ = k.config.startable(k)
        desk, dm = desks.sia(k), workflow_host.decision_maker(k)
        _ = desk.gh  # a wrong config is refused here
        dm.open_items()  # and a damaged record of the inbox or of the Orders, which would end the first round
        for d in desks.every(k):
            d.items.readable()
        k.lock(dispatches=True)
        k.runs.recover()  # a Run whose dispatcher is gone is at work no more, so a stop that was meant for it is over
        if held := held_back():  # a stop came since this process looked for one
            return runs.EXIT_OK, held
        _forget_old_stop(k)
        k.preflight()
    except runs.Busy as e:  # SIA works. That is no word on how its start went
        return runs.EXIT_REFUSED, str(e)
    except (limits.ConfigError, runs.Refused, decision.Damaged) as e:
        k.record.event("start_refused", None, request="serve", reason=str(e))
        return runs.EXIT_REFUSED, str(e)
    k.record.event("serve_started", None, parallel=cfg.parallel_attempts, **({"by": "service"} if by_the_job else {}))
    out = Pool.open(k, cfg, desk, dm, resume=[], resident=not until_idle).run()
    InUse.over(k)
    _heartbeat(k).unlink(missing_ok=True)  # a normal stop leaves no heartbeat. A crash or a kill does not get here, so the file stays for the guard
    return out


def _forget_old_stop(k) -> None:
    """A stop that no one took up before does not apply to the dispatcher that has just taken the lock. One that comes from now on
    does, also while it still checks that the programs can log in, and so does one that came while this dispatcher changed to
    another Kernel. A stop by the service was for the dispatcher before this one. When that one had to end before its Runs did, as
    the guard gives it a few seconds only, they stop first and then go on here."""
    if os.environ.pop(kernels.CHANGED_OVER, "") == str(os.getpid()):
        return
    if k.stopped_by_service():
        k.see_stopped([a for a in k.runs.current() if runs.is_running(a)], runs.is_running)
        if not k.stopped_by_service():
            return  # `sia stop` came meanwhile
    if not any(runs.is_running(a) for a in k.runs.current()):
        k.stop_switch.unlink(missing_ok=True)


def _heartbeat(k) -> Path:
    """The dispatch loop's heartbeat file: the guard (guard/) reads its change time to tell whether dispatch is stuck (ADR-0023 point 6)."""
    return k.kernel_dir / "state" / "dispatcher-heartbeat"


def was_there_lately(k, seconds: float) -> bool:
    """Whether a dispatcher gave its heartbeat in the last `seconds`. One that stopped leaves none."""
    try:
        return 0 <= time.time() - _heartbeat(k).stat().st_mtime < seconds
    except OSError:
        return False


def _beat(k) -> None:
    try:
        f = _heartbeat(k)
        f.parent.mkdir(parents=True, exist_ok=True)
        f.touch()
    except OSError:
        pass  # a heartbeat that cannot be written must not bring dispatch down


def _to_resume(k, dm, number: int | None) -> list[dict]:
    """The Run of this number; without one, every Run that can resume, except those the person holds. runs.Refused
    when there is none."""
    paused = [k.runs.pending(number)] if number is not None else [a for a in k.runs.all() if runs.is_pending(a)]
    if not paused:
        raise runs.Refused("No Run is stopped part-way now. There is nothing to resume or abandon.")
    chosen = [a for a in paused if number is not None or not desks.held(k, a)]
    if not chosen:
        raise runs.Refused("You hold every Run that is stopped part-way ("
                           + ", ".join(f"Run {a['number']}" for a in paused) + "). `sia resume <number>` goes on with one.")
    ready = [a for a in chosen if runs.ready_to_resume(a, dm.open_items)]
    if not ready:
        a = chosen[0]
        raise runs.Refused(f"Run {a['number']} still waits for the decision maker to answer {len(dm.open_items(a['id']))} items. "
                           "Read and answer them with `sia inbox` first, then resume.")
    return ready


def resume(k, cfg, number: int | None) -> tuple[int, str]:
    """Resume Runs stopped part-way: with a number, only that Run; without one, every Run that can resume (at most
    parallel_attempts at once). The caller holds the run lock."""
    _forget_old_stop(k)
    try:
        # `sia run` works in a home that names no decision maker, so carrying its Run on does too: only a question needs one.
        dm = workflow_host.decision_maker(k) if k.config.raw().get("decision_maker") else decision.CommandLineDecisionMaker(k.kernel_dir)
        ready = _to_resume(k, dm, number)
    except (limits.ConfigError, runs.Refused) as e:
        return runs.EXIT_REFUSED, str(e)
    for a in ready:  # a `sia resume` the decision maker typed (with SIA not running): the same event as one typed while it runs
        desks.take_up(k, a)
        k.record.event("resume_requested", a["id"], by="decision_maker")
    for program in sorted({p for a in ready for p in (a.get("programs") or {}).values()} & login_check.held(k).keys()):
        questions.say(login_check.looks_at(program))  # each Run looks before it calls that program
    out = Pool.open(k, cfg, None, dm, resume=[a["id"] for a in ready]).run()
    InUse.over(k)
    _heartbeat(k).unlink(missing_ok=True)
    return out


@dataclass
class Pool:
    """The serve loop's state. Each pass of `run` (`tick`) takes the steps below in this order: reap the
    workers that ended, stop, switch the Kernel, carry on paused Runs, start new ones, then the keeper and idling.
    desk None: `sia resume`, which carries on only the Runs in `resume` and takes no new Order."""
    k: Any
    desk: Any
    dm: Any
    resume: list[str]
    resident: bool  # stays running: does not stop when the queue is empty, waits for new approvals
    cfg: Any
    conf: InUse
    queues: project_queues.Queues  # the projects: their own queues, and whether SIA may write there (ADR-0027)
    keeping: keeper.Watch  # the keeper (ADR-0026): when off, each round only asks once and does nothing
    resumer: resuming.Resumer  # Runs stopped because the Kernel process was gone, the system ended it, or GitHub was unreachable (ADR-0033)
    adopted: dict[str, int]
    touched: list[str]
    workers: dict[str, subprocess.Popen] = field(default_factory=dict)
    paused_at: dict[str, int] = field(default_factory=dict)  # for each of workers sent to a paused Run: that Run's resumes then
    team: Any = None
    room: Any = None  # this round's seats
    stopping: bool = False
    next_look: float = 0.0
    seen_approvals: list | None = None
    github_error: str = ""
    github_fails: int = 0  # how many times in a row GitHub was unreachable when taking Orders
    said_idle: tuple = ()  # the last idle report: (the gates {program: kind} that held new work then, None: nothing did). (): none yet
    said_upto: int = 0  # while resident: how many entries touched had at the last idle report
    idle_now: bool = False  # nothing is at work, and that was reported
    drain_told: bool = False
    no_start: str = ""  # why no worker could start, when that was last looked at
    looks: dict[str, threading.Thread] = field(default_factory=dict)  # under way: a look at a login that is on record as broken
    closed: dict[str, gates.Gate] = field(default_factory=dict)  # this round's closed dispatch gates
    told_waiting: str = ""  # the Kernel switch waits for the config to be fixed: which Kernel was already told
    asked_new: tuple = ()  # switch_first: (the Kernel asked, the config's stamp then, whether it reads that config)
    unsure: tuple = ()  # switch_first: (the Kernel, the stamp, asks in a row that gave no answer, not asked before)
    asking: tuple = ()  # switch_first: the ask still open: ((the Kernel, the stamp), its check process, when to give up)
    held: int = 0  # when dispatching by seat: how many Runs held a seat last round

    @classmethod
    def open(cls, k, cfg, desk, dm, resume: list[str], resident: bool = False) -> Pool:
        k.catch_stop_signals()
        # Supervisors still running that the last dispatcher left when it exited by accident: adopt them; they keep
        # their slots, which are refilled when they finish (#39).
        k.runs.recover()
        adopted = {a["id"]: a["supervisor_pid"] for a in k.runs.current() if runs.is_running(a)}
        if adopted:
            k.record.event("workers_adopted", None, attempts=sorted(adopted))
        return cls(k, desk, dm, resume, resident, cfg, conf=InUse(k, cfg), queues=project_queues.Queues(k),
                   keeping=keeper.Watch(k), resumer=resuming.Resumer(k), adopted=adopted, touched=list(adopted))

    def run(self) -> tuple[int, str]:
        """Dispatch until nothing is left to do (resident: does not stop, waits for new approvals)."""
        try:
            while self.tick():
                pass
        finally:
            self.end_ask()  # however the loop ends, no check process is left behind
        if self.github_error and not self.workers and not self.adopted and not self.stopping:
            code, text = _report(self.k, self.dm, self.touched, serving=False, stopped=False)
            return runs.EXIT_PAUSED, (self.github_error + "\n" + text).rstrip()
        kept_from = None if self.stopping or gates.person_pause(self.k) or not dispatch.in_line(self.k) else self.kept_from()
        return _report(self.k, self.dm, self.touched, serving=self.desk is not None, stopped=self.stopping,
                       kept_from=kept_from)

    def tick(self) -> bool:
        """One pass of the loop. False: the pool is done."""
        _beat(self.k)
        self.reap()
        if self.stop():
            self.end_ask()
            return self.wind_down()
        if not self.switch_kernel():
            return True
        self.resume_answered(self.count_seats())
        look = self.look_around()
        can_spawn = self.desk is not None and look and not self.room.full and self.check_start()
        self.look_at_logins(can_spawn)
        self.resume_requested()
        if self.desk is not None:
            self.resume_paused(can_spawn)
        can_start = self.room.can_start(self.closed)
        if can_spawn and not can_start:
            self.next_look = time.monotonic() + ITEM_POLL_SECONDS  # a gate that opens before then has it look at once
        started = self.start_new(can_spawn and can_start, self.closed)
        if started is None:
            return False
        return self.idle(look, started)

    def reap(self) -> None:
        """Workers that ended free their seat."""
        k = self.k
        for attempt_id, proc in list(self.workers.items()):
            if proc.poll() is not None:
                del self.workers[attempt_id]
                self.next_look = 0.0  # a slot freed up: look for the next Order at once
                _never_taken_over(k, attempt_id, self.paused_at.pop(attempt_id, None))
        for attempt_id, pid in list(self.adopted.items()):
            # A slot is free only once its supervisor exits: after the Run is recorded "done" it still wraps up the
            # Order (closes the issue), and letting go early would dispatch the same Order again.
            # after a Kernel switch restart, supervisors sent out before are still this process's children: reap them
            # when they exit, or they look alive for good
            if processes.over(pid):
                del self.adopted[attempt_id]
                self.next_look = 0.0
                _never_taken_over(k, attempt_id)
        k.runs.recover()  # a supervisor that exited by accident: wrapped up as stopped

    def stop(self) -> bool:
        """A stop was asked for: every worker sees it through the stop switch. True: the pool is stopping."""
        k = self.k
        if k.stop_requested():
            from kernel import supervisor as S
            if k.signalled and not k.stop_switch.exists():
                k.stop_switch.parent.mkdir(parents=True, exist_ok=True)
                # Ctrl-C, SIGTERM: stop every supervisor. SIGTERM comes from the system (service restart, shutdown),
                # so the supervisor records the Run as one that carries on by itself (ADR-0033); Ctrl-C or closing the
                # terminal is a person, so it waits for one.
                k.stop_switch.write_text(S.SERVICE_STOP if k.signalled == signal.SIGTERM else "all")
            self.stopping = True
        return self.stopping

    def wind_down(self) -> bool:
        """Stopping: wait until every worker (and the keeper's round, and a look at a login) has stopped, then clear the
        switch. False: done."""
        kept = self.desk is not None and self.keeping.wind_down()  # the keeper's round in progress stops too
        if not self.workers and not self.adopted and not kept and not any(x.is_alive() for x in self.looks.values()):
            self.k.stop_switch.unlink(missing_ok=True)
            return False
        time.sleep(POLL_SECONDS)
        return True

    def switch_kernel(self) -> bool:
        """Reread a changed Kernel config, and switch Kernels (#88). False: draining, nothing new this round."""
        k, dm, conf = self.k, self.dm, self.conf
        if self.desk is not None and self.switch_first():
            return not k.stop_requested()
        # The Kernel config changed (slots, places, limits): reread it before dispatching new Runs; Runs already going are not touched (#88).
        conf.refresh(dm)
        self.cfg, self.team = conf.cfg, conf.team
        # Kernel switch (#88): while draining, dispatch nothing new; when fully drained, swap in; if the current Kernel
        # is not this one, switch to it (the new process takes over the slots at work).
        if self.desk is not None:  # only in the serve that dispatches new work; `sia resume` only resumes the Runs it names
            if kernels.draining(k):
                if not self.workers and not self.adopted and kernels.apply_pending(k):
                    self.drain_told = False
                elif not self.drain_told:
                    self.drain_told = True
                    k.record.event("kernel_draining", None, running=sorted([*self.workers, *self.adopted]))
            target = kernels.should_reexec(k)
            if target is not None and conf.why_not():
                # No switch while the config is broken: the Kernel swapped in (maybe an older one) would start with the
                # real config and fail, leaving SIA with no dispatch.
                if self.told_waiting != target.name:
                    self.told_waiting = target.name
                    k.record.event("kernel_switch_waiting", None, kernel=target.name, why=conf.why_not()[:300])
                    dm.report(f"SIA should switch to Kernel {target.name}, but it would not start now, so SIA does not switch yet and "
                              f"goes on dispatching. It switches by itself once this is fixed. Reason: {conf.why_not()}")
            elif target is not None and all(_taken_over(k, i, p) for i, p in self.workers.items()):
                self.change_over(target)
                return False
        if self.desk is not None and kernels.draining(k):
            time.sleep(POLL_SECONDS * 2)
            return False
        return True

    def switch_first(self) -> bool:
        """The Kernel was switched and the config is one this code has not read, or could not read: the new Kernel's
        code checks it. When it reads there, switch before rereading, so a key only the new Kernel knows does not
        leave the dispatcher on the old Kernel and the old config (#792). True: switching, do not reread with this code.
        Answered once for each Kernel and each change of the config. A config the new Kernel cannot read either:
        False, and everything goes on as before. An ask that gave no answer (timed out, no process) is not kept as
        "cannot read" (#800): the next rounds ask again without rereading here, and after NEW_KERNEL_TRIES in a row
        this code rereads as before while the ask is repeated every NEW_KERNEL_AGAIN seconds.
        The ask does not hold the loop (#878): the check process is started, and each round looks once whether it
        has ended. While it is open this returns as after an ask with no answer. One process at a time, ended when
        it runs past kernels.WOULD_START_SECONDS.
        A yes is exit status 0 and the process's own line naming this Kernel and this stamp (#881): status 0 without
        that line is no answer, handled as a timeout."""
        k, conf = self.k, self.conf
        target = kernels.should_reexec(k)
        stamp = _stamp(k.config.real)
        key = (target.name if target else None, stamp)
        if self.asking[:1] != (key,):
            self.end_ask()  # the Kernel or the config is not the one asked about any more
        if target is None or (stamp == conf.stamp and not conf.bad):
            self.end_ask()
            return False
        if self.asked_new[:2] != key:
            tries, again = self.unsure[2:] if self.unsure[:2] == key else (0, 0.0)
            if not self.asking:
                if time.monotonic() < again:
                    return False
                self.asking = (key, _new_kernel_reads(k, target), time.monotonic() + kernels.WOULD_START_SECONDS)
            proc, until = self.asking[1:]
            code = proc.poll() if proc is not None else -1  # one look, no waiting
            if code is None and time.monotonic() < until:
                return tries < NEW_KERNEL_TRIES  # still open: the round goes on and a later round looks again
            said = _said(proc) if code == 0 else ""
            self.end_ask()
            if code == 0 and said != _answer(target, stamp):
                code = None  # status 0 alone is not a yes (#881): the process itself must have said it, for this ask
            if code is None or code < 0:  # out of time, not started, ended by a signal, or 0 without its answer: no answer
                tries += 1
                wait = 0 if tries < NEW_KERNEL_TRIES else NEW_KERNEL_AGAIN
                self.unsure = (*key, tries, time.monotonic() + wait)
                if tries == 1:
                    k.record.event("kernel_switch_unsure", None, kernel=target.name)
                return tries < NEW_KERNEL_TRIES
            self.asked_new = (*key, code == 0)
        if not self.asked_new[2]:
            return False
        if all(_taken_over(k, i, p) for i, p in self.workers.items()):
            self.change_over(target)
        return True

    def change_over(self, target: Path) -> None:
        """Go on as Kernel `target` in this process. It comes back from here only when a stop was asked for, which the next round sees.
        One that comes later is not lost either: a signal ends this process at once, and the word of `sia stop` waits for the new
        code (_forget_old_stop)."""
        k = self.k
        self.end_ask()
        k.catch_stop_signals(False)
        if not k.stop_requested():
            os.environ[kernels.CHANGED_OVER] = str(os.getpid())
            kernels.reexec(k, target, "rolling")
        k.catch_stop_signals()

    def end_ask(self) -> None:
        """End and reap the check process of switch_first when one is still there, so none is left behind (#878)."""
        proc = self.asking[1] if self.asking else None
        self.asking = ()
        if proc is not None:
            proc.kill()  # does nothing when it has ended already
            proc.wait()
            if proc.stdout is not None:
                proc.stdout.close()

    def count_seats(self) -> list[dict]:
        """This round's seats (and workers an earlier dispatcher started that took over just now). Returns the Runs that
        may carry on."""
        k = self.k
        if self.team.assigned:
            for aid, pid in seats.strays(k, {*self.workers, *self.adopted}).items():
                self.adopted[aid] = pid
                self.touched.append(aid)
        attempts = k.runs.current(also=self.resume)
        self.room = seats.room(k, self.cfg, self.team, self.workers, self.adopted)
        if self.team.assigned:
            if len(self.room.runs) < self.held:
                self.next_look = 0.0  # a seat freed up (or a wait for a supervisor to take over ran out)
            self.held = len(self.room.runs)
        return attempts

    def launch(self, attempt_id: str, action: str, seat: int, verdict: resuming.Verdict | None = None) -> bool:
        sat, token = self.room.sit(attempt_id, seat)
        if sat:
            if verdict is not None:
                self.resumer.note(attempt_id, verdict)  # noted only once seated: one that did not sit uses up no try
            if action == "resume":
                self.paused_at[attempt_id] = self.k.runs.get(attempt_id)["resumes"]
            self.workers[attempt_id] = _spawn(self.k, attempt_id, action, token)
            self.touched.append(attempt_id)
        return sat

    def resume_answered(self, attempts: list[dict]) -> None:
        """Carry on stopped Runs first (those the decision maker has answered, and those `sia resume` names)."""
        for a in attempts:
            if self.room.full:
                break
            if a["id"] in self.workers or a["id"] in self.adopted:
                continue
            # A person's resume rule, for a wait only, and not while the Kernel Line holds it.
            answered = (runs.is_waiting(a) and runs.ready_to_resume(a, self.dm.open_items)
                        and not kernel_flow.holding(self.k, a))  # a Kernel change waiting for approval: carry on only once decided (ADR-0023)
            if a["id"] in self.resume or (self.desk is not None and answered):
                seat = self.room.resume_seat(a)
                if seat is None:
                    continue  # every seat of its Agency is taken: wait for one to free up
                if self.launch(a["id"], "resume", seat) and a["id"] in self.resume:
                    self.resume.remove(a["id"])

    def look_around(self) -> bool:
        """Project queues and new approvals: whether to look for new work this round. Looking also sends what GitHub
        missed earlier."""
        k, desk = self.k, self.desk
        if desk is not None:
            self.queues.refresh()
            if self.queues.collect():
                self.next_look = 0.0  # a project has an Order that can be done
        stamp = [gates.person_pause(k), *(d.items.stamp() for d in (desks.sia(k), *self.queues.desks.values()))]
        if stamp != self.seen_approvals:  # while SIA runs, the person approved or moved an Order (#39), or ended their pause
            self.seen_approvals, self.next_look = stamp, 0.0
            self.queues.forget()
        look = time.monotonic() >= self.next_look
        if look:
            publish.flush(k)  # what was not sent earlier because GitHub was unreachable is resent at intervals while resident
            desks.catch_up(desks.sia(k))  # GitHub writes left undone at the end (closes, labels): retried until done (ADR-0021)
            if desk is not None:
                picking.catch_up(k, desk, self.dm)  # picking's Order drafts in the decision maker's inbox: act on the answered ones (ADR-0024)
                self.keeping.settle_closed()
                kernel_flow.catch_up(k, self.dm)  # withdraw Kernel candidates no one waits for; pass the guard's alerts to the decision maker (ADR-0023)
        return look

    def check_start(self) -> bool:
        """Whether a new worker would come up, and has room to work. Problems outside the config (a Codex login gone, a changed skill
        copy) are looked for here: it would surely fail to start, so nothing is dispatched, and the decision maker is told once."""
        why = self.conf.why_not_start()
        if not why and gates.little_room(self.k):
            tidy.by_itself(self.k)  # nothing starts, so no Run ends whose process would do it
            if little := gates.little_room(self.k):
                why = f"{little} `sia tidy --days 1` deletes SIA's own copies of work that it finished more than a day ago."
        if why:
            self.next_look = time.monotonic() + login_check.RECHECK_SECONDS
            if not self.no_start:
                self.dm.report(why)
        self.no_start = why
        return not why

    def look_at_logins(self, before_new_work: bool) -> None:
        """The looks that are due (#22). One on record as broken is looked at beside this loop: its model service may take the
        question and say nothing, and the other programs get their work meanwhile. What is found goes on record, where the
        dispatch gates read it."""
        if self.desk is None:
            return
        self.looks = {name: x for name, x in self.looks.items() if x.is_alive()}
        say = None if self.resident or self.workers or self.adopted else questions.say  # else the person waits for this alone
        on_record = login_check.broken(self.k)
        for name in login_check.due(self.k, self.team):
            adapter = self.team.adapters[name]
            if name not in on_record:
                if before_new_work:
                    self.k.login_works(adapter)
            elif name not in self.looks:
                self.looks[name] = threading.Thread(target=self.k.login_works, args=(adapter, say), daemon=True)
                self.looks[name].start()

    def resume_requested(self) -> None:
        """A `sia resume` the decision maker typed while SIA runs: resumed here."""
        for aid in _resumable(self.k, self.cfg, self.workers, self.adopted):
            seat = self.room.resume_seat(self.k.runs.get(aid))
            if seat is None:
                continue
            if self.launch(aid, "resume", seat):
                resuming.withdraw(self.k, aid)

    def resume_paused(self, can_spawn: bool) -> None:
        """Runs paused for the plan, a seat, a login, or a cause that passed, carry on; the dispatch gates are read and
        announced."""
        k, dm, room = self.k, self.dm, self.room
        for a in k.runs.current():
            if runs.is_stopped(a) and self.wait_is_over(a) and a["id"] not in self.workers and a["id"] not in self.adopted:
                seat = room.resume_seat(a)
                if seat is not None:
                    self.launch(a["id"], "resume", seat)
        # Dispatch gates (ADR-0021): a held-back program gets no new work, others go on; work in progress is not cut
        # off. Newly held back and reopened are each told to the decision maker once.
        was, closed = self.closed, gates.paused(k, self.cfg, picking.gate(k))
        self.closed = closed
        new, reopened = gates.announce(k, closed)
        if was.keys() - closed.keys():
            self.next_look = 0.0
        for g in new:
            dm.report(gates.text(g))
            k.record.event("dispatch_paused", None, program=g.program, gate=g.kind, reason=g.why)
        for program in reopened:
            dm.report(gates.resumed_text(program))
            k.record.event("dispatch_resumed", None, program=program)
        # Runs stopped because the Kernel process was gone, the system ended it, or GitHub was unreachable: once the
        # cause has passed and carrying on cannot make it worse, carry on by themselves (the same Run, the same
        # session), with a cap on the count. Whether and when is decided only by resuming.decide (ADR-0033).
        busy = {*self.workers, *self.adopted, *resuming.requested(k)}
        for a, v in self.resumer.verdicts(k.runs.current(), busy, can_spawn, closed):
            if v.news:
                self.resumer.hand_over(a, v, dm)
            if not v.resume or room.full:
                continue
            seat = room.resume_seat(a)
            if seat is not None:
                self.launch(a["id"], "resume", seat, v)

    def wait_is_over(self, a: dict) -> bool:
        """Whether what this stopped Run waited for is there again, for the waits that this loop decides (the same Run, the same
        session, goes on): the reset of its plan (#38; still at the limit, it stops and waits again), a seat, for one started
        before dispatch went by seat (ADR-0027), or the login of every program that it needs (#22)."""
        if a.get("stop_kind") == "login":
            needs = {a.get("login_of"), *(a.get("programs") or {}).values()}
            return not self.no_start and not needs & login_check.held(self.k).keys()
        return a.get("stop_kind") in ("plan", "seat") and (a.get("plan_wait") or {}).get("until", 0) <= time.time()

    def kept_from(self) -> tuple[int, str] | None:
        """What keeps free seats from new work, as (exit status, words): a set-up with which nothing starts, or dispatch gates
        that close every seat, or every one of an Agency whose approved Orders are in line. None: nothing."""
        if self.no_start:
            return runs.EXIT_REFUSED, self.no_start
        closed = {p: g for p, g in self.closed.items() if p != gates.PICKING}
        if not closed or self.room.can_start(closed) and all(
                self.room.new_seat(x, closed) is not None for x in dispatch.in_line(self.k)):
            return None
        return runs.EXIT_PAUSED, "\n".join(map(gates.text, closed.values()))

    def start_new(self, now: bool, closed) -> bool | None:
        """The next Order, a project's Order, or a picking Run, on a free seat. Returns whether a Run was started;
        None: GitHub is down and nothing is running (`--until-idle`), the pool ends."""
        if self.desk is None or not now:
            return False
        k, cfg, dm, desk, room = self.k, self.cfg, self.dm, self.desk, self.room
        started = False
        # One Order has at most one unended Run at a time: Runs at work, stopped, waiting for the decision maker, or
        # passed review and not yet swapped in all hold it.
        at_work = {*self.workers, *self.adopted}
        doing = dispatch.doing(k, at_work)
        taken = desks.on(desk, doing)
        seated = (lambda p: room.new_seat(p or seats.SIA, closed) is not None) if self.team.assigned else None
        try:
            item = order_queue.take_next(desk, taken, lambda p: (seated is None or seated(p)) and self.queues.takes(p))
        except limits.ConfigError as e:
            # Still no GitHub after a few retries (#39): work in progress finishes as usual; try again a little later.
            # A resident dispatcher keeps trying and tells the decision maker once only after two failures in a row (a
            # short outage is common); with --until-idle and nothing at work, it stops.
            if not self.resident and not self.workers and not self.adopted:
                self.github_error = order_queue.github_down(k, e)
                return None
            if not self.github_error:
                k.record.event("github_unavailable", None, error=str(e)[:300])
            self.github_error, self.github_fails = str(e), self.github_fails + 1
            if self.resident and self.github_fails == 2:
                dm.report("GitHub cannot be reached, so SIA cannot see whether there is new work to dispatch for now. Work in progress goes on. "
                          f"SIA does not stop; it keeps trying by itself and tells you once GitHub is back. Reason: {self.github_error[:300]}")
            self.next_look = time.monotonic() + GITHUB_RETRY_SECONDS
            item = None
        else:
            if self.github_error:
                k.record.event("github_back", None)
            if self.github_fails >= 2:
                dm.report("GitHub can be reached again. SIA dispatches again.")
            self.github_error, self.github_fails = "", 0
            self.next_look = time.monotonic() + ITEM_POLL_SECONDS
        item = self.queues.next(doing, seated, item)
        if k.stop_requested() or gates.person_pause(k):  # one that came during the look, which can take long, counts too
            return False
        if item is None and not self.github_error and room.new_seat(seats.SIA, closed) is not None:
            # The queue is empty and a slot is free: start a picking Run if it is time, which takes a slot too (kernel/picking.py, ADR-0024).
            a = picking.maybe_start(k, cfg, desk, dm, taken, room.has_own_seats, at_work)
            if a is not None:
                kernels.stamp(k, a)
                started = self.launch(a["id"], "start", room.new_seat(seats.SIA, closed)) \
                    or _wait_for_a_seat(k, a["id"])
                self.next_look = 0.0
        if item is not None:
            a = dispatch.begin(k, cfg, item)
            if a is not None:
                kernels.stamp(k, a)
                started = self.launch(a["id"], "start", room.new_seat(seats.agency_of(a), closed)) \
                    or _wait_for_a_seat(k, a["id"])
            self.next_look = 0.0  # there may be free slots left: look at the next Order
        return started

    def idle(self, look: bool, started: bool) -> bool:
        """Chores, the keeper's round, and the idle report; then sleep until the next round. False: done."""
        if look:
            self.queues.chores()
        # The keeper: a round in a separate process, only when its interval is up and there is something new to look at;
        # it takes no slot, and none of its errors touch this loop.
        kept = self.keeping.tick(self.cfg, {*self.workers, *self.adopted}) if self.desk is not None else ""
        if kept == "finished":
            self.next_look = 0.0  # it may have reopened dispatch or approved an Order: look again at once
        if started or self.workers or self.adopted:
            self.idle_now = False
        if not self.workers and not self.adopted and not started and not self.resume and not kept \
                and not self.queues.pending and not self.looks:
            if not self.resident:
                return self.desk is not None and time.monotonic() >= self.next_look  # a gate opened just now: look for its Orders first
            # just went idle (with GitHub unreachable it is unknown whether the queue is empty, so say nothing): report
            # once, then wait quietly without repeating
            if not self.idle_now and not self.github_error:
                self.say_idle(self.touched[self.said_upto:])
                self.idle_now, self.said_upto = True, len(self.touched)
        time.sleep(POLL_SECONDS if started else POLL_SECONDS * 2)
        return True


    def say_idle(self, touched: list[str]) -> None:
        """The idle report. While the same gates hold and no Run ended, the last one still says it all: a Run that waits for its login or
        its model service is tried again and again, and SIA is idle after each try."""
        held = {p: g.kind for p, g in self.closed.items()} if self.kept_from() else None
        if (held,) != self.said_idle or not all(runs.is_pending(self.k.runs.get(i)) for i in touched):
            _idle_report(self.k, self.dm, touched, held is not None)
        self.said_idle = (held,)


class InUse:
    """The Kernel config the dispatcher is using: the last one that read and passed the check. It stays in
    k.config.last_good while dispatch runs: if the config is broken while SIA runs, this process and the supervisors it
    starts read that one, and the real one again as soon as it is fixed (k.config.file decides at each read)."""

    def __init__(self, k, cfg) -> None:
        self.k, self.bad = k, ""  # bad: what is wrong with the real one now, or why no Run may start with it (outside)
        self.outside = False  # limits.NoRunMayStart: it can go away while the file stays as it is, so each round looks again
        self.cfg, self.team = cfg, agents.from_config(cfg.agent)
        k.config.drop_last_good()  # left by the last dispatcher when it exited by accident
        k.config.note_read()
        k.config.follow_last_good = True
        self.stamp = None
        for _ in range(3):  # the one checked at the start and the one kept must be the same: if it changed while being read, try again
            try:
                stamp, text, cfg, team = self._read()
            except Exception:  # noqa: BLE001 -- just broken: dispatch as at the start; the next round's refresh says so
                return
            if stamp == _stamp(k.config.real):
                self.stamp, self.cfg, self.team = stamp, cfg, team
                self._keep(text)
                return

    def _read(self):
        """The real one: (change time, text, the config read, slots). Raises if broken."""
        k = self.k
        k.config.follow_last_good = False
        try:
            return _stamp(k.config.real), k.config.real.read_text(), *k.config.startable(k)
        finally:
            k.config.follow_last_good = True

    def _keep(self, text: str) -> None:
        try:
            self.k.config.keep_last_good(text)
        except OSError as e:  # failing to keep it (disk full) must not bring dispatch down
            self.k.record.event("config_not_kept", None, error=str(e)[:200])

    def refresh(self, dm) -> None:
        stamp = _stamp(self.k.config.real)
        if stamp == self.stamp and not self.outside:
            return
        k = self.k
        try:
            _, text, cfg, team = self._read()
        except Exception as e:  # noqa: BLE001 -- whatever the config is changed to, it must not bring dispatch down
            self.outside = isinstance(e, limits.NoRunMayStart)
            self.stamp, was, self.bad = stamp, self.bad, (limits.refusal_reason(e) if self.outside else str(e)) or type(e).__name__
            if self.bad == was:  # the same reason: until it recovers, one record and one alert only (#802)
                return
            k.record.event("config_reload_failed", None, reason=self.bad[:300])
            head, then = (k.config.NO_RUN, "it starts them again by itself once this is put right") if self.outside else (
                k.config.UNREAD, "the dispatcher goes on with the config from before the change, and reads it in by itself once it is fixed")
            self._note(k.config.note_unread, head, self.bad)
            kernel_flow.alert(k, dm, f"{head}: {then}. Reason: {self.bad}")
        else:
            self.stamp, self.bad, self.outside, self.cfg, self.team = stamp, "", False, cfg, team
            self._keep(text)
            self._note(k.config.note_read)
            k.record.event("config_reloaded", None, parallel=cfg.parallel_attempts)

    def _note(self, write, *args) -> None:
        try:
            write(*args)
        except OSError as e:  # failing to record it (disk full) must not bring dispatch down
            self.k.record.event("config_not_kept", None, error=str(e)[:200])

    def why_not_start(self) -> str:
        """Whether a new supervisor can start now: why not, if it cannot (a broken config does not count; they read the last good one)."""
        try:
            self.k.config.startable(self.k)
        except limits.ConfigError as e:
            return str(e)
        return ""

    def why_not(self) -> str:
        """Whether a dispatcher started from scratch now could start (it reads only the real config)."""
        return self.bad or self.why_not_start()

    @staticmethod
    def over(k) -> None:
        k.config.follow_last_good = False
        k.config.drop_last_good()
        k.config.note_read()


def _never_taken_over(k, attempt_id: str, resumes: int | None = None) -> None:
    """The supervisor exited before it took over (say, the Run's own Kernel cannot read the config): recorded as a
    crash with the last thing it said, workspace kept. A new Run then still has this dispatcher's process id. A paused
    one still counts `resumes`, what it had when the supervisor was sent to it (None: it was not paused then)."""
    a = k.runs.get(attempt_id)
    if not (runs.driven_here(a) if runs.is_running(a)
            else runs.is_pending(a) and a["resumes"] == resumes):
        return
    # Written now, because resuming.ended_by_guard goes by when the record was last written: a Run paused since before
    # the guard's last stop was not ended by it.
    k.runs.save(a)
    said = _last_words(k, attempt_id)
    # Carries on by itself, with a cap on the count (ADR-0033): if what stops it from starting does not pass, it goes to a person after a few tries
    k.runs.end_segment(a, runs.Paused.crashed("This Run's supervisor could not start, so the Kernel treated it as stopped. "
                                              + (f"It said last: {said}" if said else "See the worker log in the process log.")))


def _last_words(k, attempt_id: str) -> str:
    """The last line the Run's latest supervisor wrote: the error, when it died of one."""
    logs = (k.runs_dir / attempt_id).glob("worker-*.log")
    try:
        text = max(logs, key=lambda f: f.stat().st_mtime_ns).read_text(errors="replace")
    except (OSError, ValueError):
        return ""
    return brief(next((x for x in reversed(text.splitlines()) if x.strip()), ""), 300)


def _wait_for_a_seat(k, attempt_id: str) -> bool:
    """A new Run that did not sit down (the seat was just taken): stop and wait; it carries on by itself once there is a seat."""
    a = k.runs.get(attempt_id)
    if runs.is_running(a) and runs.driven_here(a):
        k.runs.end_segment(a, runs.Paused.for_seat())
    return False


def request_resume(k, number: int | None, by: str = "decision_maker") -> tuple[int, str]:
    """`sia resume [number]` while SIA runs: no second dispatcher; the Runs to resume are handed to the running dispatcher (each takes a slot)."""
    try:
        ready = _to_resume(k, workflow_host.decision_maker(k), number)
    except (limits.ConfigError, runs.Refused) as e:
        return runs.EXIT_REFUSED, str(e)
    if by == "decision_maker":  # first: the Run reads whether it is held as soon as it goes on
        for a in ready:
            desks.take_up(k, a)
    resuming.request(k, [a["id"] for a in ready])
    for a in ready:
        k.record.event("resume_requested", a["id"], by=by)
    names = ", ".join(f"Run {a['number']}" for a in ready)
    return runs.EXIT_OK, (f"SIA is running: {names} handed to it to resume (still the same Run, taking a slot; when every slot is "
                       "busy it is first in line and starts when one frees up). See progress with `sia status`.")


def _resumable(k, cfg, workers: dict, adopted: dict) -> list[str]:
    """Runs the decision maker asked to resume while SIA runs (in the order asked)."""
    attempts = {a["id"]: a for a in k.runs.current()}
    out = [aid for aid in resuming.requested(k) if aid in attempts and runs.is_pending(attempts[aid])]
    for aid in resuming.requested(k):  # ones that need no resume any more (done, abandoned) are dropped from the requests
        if aid not in out:
            resuming.withdraw(k, aid)
    return [aid for aid in out if aid not in workers and aid not in adopted]


def _stamp(path: Path):
    try:
        st = path.stat()
        return st.st_mtime_ns, st.st_size
    except OSError:
        return None


def _taken_over(k, attempt_id: str, proc: subprocess.Popen) -> bool:
    """The supervisor sent out has taken over (or exited): a Kernel switch restart waits for this, or the new process would not know it."""
    return proc.poll() is not None or k.runs.get(attempt_id).get("supervisor_pid") == proc.pid


NEW_KERNEL_TRIES = 3  # asks in a row without an answer before this code rereads the config itself
NEW_KERNEL_AGAIN = 300  # seconds between asks after that


def _new_kernel_reads(k, target) -> subprocess.Popen | None:
    """Ask whether the Kernel stored at `target` would start on the Kernel config as it is now: the check process of
    kernels.would_start, started here and not waited for (#878). It ends 0 when it would start, non-zero when not.
    When it would start it also writes _answer as its last line, on a pipe only it writes (#881): exit status 0 is
    also what Python reports for a child another wait collected. None: it could not be started."""
    try:
        return subprocess.Popen(
            [sys.executable, "-I", "-c", kernels.WOULD_START + "; print(sys.argv[3])", str(target), str(k.home),
             _answer(target, _stamp(k.config.real))],
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError):
        return None


def _answer(target, stamp) -> str:
    """The one line a check process writes when the Kernel at `target` reads the config that had this stamp."""
    return f"reads {target.name} {stamp}"


def _said(proc) -> str:
    """The last line an ended check process wrote, read without waiting. "" when it wrote nothing."""
    try:
        os.set_blocking(proc.stdout.fileno(), False)
        lines = os.read(proc.stdout.fileno(), 65536).decode(errors="replace").splitlines()
    except (OSError, ValueError, AttributeError):
        return ""
    return lines[-1] if lines else ""


def _came_of(mine: list[dict]) -> tuple[list, list]:
    """The Orders of these Runs that were done, and those that were not. An Order that was tried twice counts by its last Run."""
    last = {at: a for a in mine if (at := desks.where(a))}
    return [at for at, a in last.items() if runs.is_succeeded(a)], [at for at, a in last.items() if runs.is_failed(a)]


def _idle_report(k, dm, touched: list[str], held: bool) -> None:
    """held: no free slot may take new work now (Pool.kept_from). Why was told when that began."""
    done, failed = _came_of([k.runs.get(i) for i in dict.fromkeys(touched)])
    lines = [gates.pause_text(k) or ("SIA can start no new work now, so what you approve waits. `sia status` says why, and what to do." if held else
             f"{dispatch.HELD} Every slot is free, so other work that you approve starts at once." if dispatch.in_line(k) else
             "The queue is empty and every slot is free. SIA stays and waits for new work: approve it with "
             "`sia approve <number>`, and a free slot takes it at once.")]
    if done:
        lines.append("Done since the last idle: " + order_queue.names(done))
    if failed:
        lines.append("Not done since the last idle: " + order_queue.names(failed))
    dm.report("\n".join(lines))
    k.record.event("idle_waiting", None, **order_queue.settled(done, failed))


def _report(k, dm, touched: list[str], serving: bool, stopped: bool,
            kept_from: tuple[int, str] | None = None) -> tuple[int, str]:
    k.record.write_summary(k.runs.all())
    mine = [k.runs.get(i) for i in dict.fromkeys(touched)]
    pending = [a for a in k.runs.all() if runs.is_pending(a)]
    done, failed = _came_of(mine)
    lines = []
    if stopped and pending:
        lines.append("Stopped: every Run in progress has stopped, workspaces kept. `sia resume` carries them all on.")
    elif stopped:
        lines.append("Stopped: SIA has stopped, and no Run is stopped part-way.")
    elif serving:
        lines.append(kept_from[1] if kept_from else dispatch.nothing_to_do(k))
    if done:
        lines.append("Done this round: " + order_queue.names(done))
    if failed:
        lines.append("Not done this round: " + order_queue.names(failed))
    if pending:
        lines.append("Runs stopped part-way: " + ", ".join(f"Run {a['number']}" for a in pending)
                     + ". For those waiting for the decision maker, read and answer with `sia inbox`; then `sia resume` (or "
                       "`sia resume <number>`) carries them on, or `sia abandon <number>` abandons one.")
        verdicts = resuming.verdicts(k, pending, {a["id"] for a in pending if not runs.ready_to_resume(a, dm.open_items)})
        if later := [f"Run {a['number']}" for a in pending if verdicts[a["id"]].by_itself and not desks.held(k, a)]:
            lines[-1] += f" `sia serve` carries on by itself: {', '.join(later)}."
    report = "\n".join(lines + [""] + [attempt_text(a) for a in mine]).rstrip()
    if serving and not stopped and not pending and not kept_from:
        dm.report(report)
        k.record.event("idle", None, **order_queue.settled(done, failed))
    if pending or kept_from:
        return runs.EXIT_PAUSED if pending else kept_from[0], report
    return (runs.EXIT_FAILED if any(runs.is_failed(a) for a in mine) and not serving else runs.EXIT_OK), report
