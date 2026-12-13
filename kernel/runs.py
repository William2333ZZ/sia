"""The Run record (protected Kernel): the store of `kernel/state/attempts/<id>.json` and its transitions.

A Run is its attempt JSON document, read and written whole: another Kernel version may serve the same home
(kernels.STATE_FORMAT), so keys this one does not know go back to disk untouched. Here: listing, reading, saving
and creating Runs, how one segment of a Run ends (`end_segment`: its status, its event, the summary rewrite),
recovering Runs whose process died, finding paused Runs, and the exit codes the commands return.

`k.runs` is the store of one home. It keeps the Kernel handle for what still lives there: the stop switch and
signals that tell a service stop from a person's, the guard's mark, and the leftover-process cleanup recovery does.
It is given `interrupted` (landing.interrupted): how a Run whose process died part-way through landing is paused.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from kernel import desks, filelock
from kernel.records import COST_BASIS

EXIT_OK, EXIT_FAILED, EXIT_REFUSED, EXIT_PAUSED = 0, 1, 2, 3
# 停在半路、等决定方的状态：叫停或到上限的，等决定方选"续做"还是"放弃"；waiting 是等决定方回答
# 问题或批准（kernel/decision.py），答完后续做。停着的时候没有进程在跑，不计时长、不花钱。
PENDING = ("stopped", "limit_reached", "waiting")
STOPPED_REASON = "决定方叫停。所有智能体已结束，现场保留。"
SEAT_REASON = "这次 Run 现在没有席位：内核停下等着，现场和批准都保留；有席位空出来，正在运行的 SIA 会自己接着做。"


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

    def __post_init__(self) -> None:
        if self.status not in PENDING or (self.stop_kind and self.status != "stopped") \
                or (self.plan_wait is None) == (self.stop_kind == "plan"):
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
    def for_login(cls, reason: str) -> Paused:
        """A program's login broke: the dispatcher carries the Run on once the login works again (#22)."""
        return cls("stopped", reason, "login")

    @classmethod
    def for_seat(cls) -> Paused:
        """No seat for this Run right now: the dispatcher carries it on when one frees up (ADR-0027)."""
        return cls("stopped", SEAT_REASON, "seat")

    @classmethod
    def for_github(cls, reason: str) -> Paused:
        """GitHub did not answer a step that can be done again: carried on once it answers (ADR-0033)."""
        return cls("stopped", reason, "github")

    @classmethod
    def crashed(cls, reason: str) -> Paused:
        """The process driving the Run is gone: carried on by itself, a limited number of times (ADR-0033)."""
        return cls("stopped", reason, "crash")


@dataclass(frozen=True)
class Finished:
    """How a segment ended when the Run has its result. With `more` (end_segment) another segment follows."""
    status: str
    reason: str
    refused_by: str = ""  # "approver" / "gate": a review refused the candidate; the failure pause skips it (#780)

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
    """命令被拒绝；str() 是给人看的大白话说明。"""


def ctx(a: dict) -> dict:
    """这一段用哪份需求、历史、现场和代码：防砖化检查时是检查用的那份（kernel/version_flow.py）。"""
    return a["check"] if a.get("phase") == "check" else a


def state_dir(kernel_dir: Path) -> Path:
    """Where the Runs' records are: one `<id>.json` per Run. The handle keeps it as k.state_dir."""
    return kernel_dir / "state" / "attempts"


def pid_alive(pid: int | None) -> bool:
    if not pid:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


# What a Run's status says. Outside this module the Kernel asks these instead of comparing the status to a string
# (tests/test_boundaries.py checks that). `a` is a Run, or an event that carries one's status (attempt_ended).

def is_running(a: dict) -> bool:
    return a.get("status") == "running"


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
    """这次 Run 还没结束：除了失败、放弃、成功且换上（或没有要换上的）之外都算——包括等决定方、停在半路、
    过了审在发布或排队换上的。一张工作项同一时刻最多一个没结束的 Run（正式运行 a-0114 的教训）。"""
    if a["status"] in ("failed", "abandoned"):
        return False
    return not (a["status"] == "succeeded" and a.get("phase", "done") == "done")


class RunStore:
    def __init__(self, k, interrupted: Callable[[dict], Paused | None]) -> None:
        self.k = k
        self.interrupted = interrupted

    def all(self) -> list[dict]:
        if not self.k.state_dir.exists():
            return []
        out = [json.loads(p.read_text()) for p in self.k.state_dir.glob("*.json")]
        return sorted(out, key=lambda a: a["number"])

    def get(self, attempt_id: str) -> dict:
        return json.loads((self.k.state_dir / f"{attempt_id}.json").read_text())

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
        a["supervisor_pid"] = os.getpid()
        if in_line:
            a["in_line"] = True
        a.pop("starter_pid", None)
        self.save(a)

    def resumed(self, a: dict) -> None:
        """The Run carries on where it paused: what stopped it no longer holds, and it counts one more resume.
        Not saved here: the transition that follows (entering running, or ending the segment) saves it, so a
        process that dies before then leaves the Run as it stopped, stop_kind and all."""
        a["resumes"] += 1
        a.pop("stop_kind", None)
        a.pop("plan_wait", None)
        self.k.record.event("attempt_resumed", a["id"], spent_so_far_usd=a["spent_usd"])

    def end_segment(self, a: dict, ending: Paused | Finished, *, more: bool = False) -> None:
        """记下这一段的结局。每次尝试只有一条 attempt_ended：停在半路记 attempt_paused；
        后面还有段落（more：换版本流程接着做，见 kernel/version_flow.py）记 segment_ended。"""
        from kernel import resuming
        status, reason, paused = ending.status, ending.reason, isinstance(ending, Paused)
        if paused and ending.stop_kind:
            a["stop_kind"] = ending.stop_kind
            if ending.plan_wait is not None:
                a["plan_wait"] = dict(ending.plan_wait)
        # 后面还有段落时，这个进程还要接着处理（换版本流程）：记着它，别的进程才认得出它还活着。
        owner = os.getpid() if (more and not paused) else None
        if status == "stopped" and reason == STOPPED_REASON and not a.get("stop_kind") and self.k.stopped_by_service():
            a["stop_kind"] = "service"  # 系统结束了派活进程（服务重启、关机），不是人叫停：会自己接着做（ADR-0033）
        elif status == "stopped" and not ending.stop_kind and resuming.person_reason(reason):
            # A person's stop is marked by kind, not only by its words, and a kind left from an earlier stop is
            # replaced: no leftover kind can make it carry on by itself (ADR-0038).
            a["stop_kind"] = "person"
            a.pop("plan_wait", None)
        if status == "stopped" and a.get("stop_kind") not in resuming.WAITS and resuming.ended_by_guard(self.k, a):
            # The guard's hard stop ended it, whenever it started: a person's stop, decided now (ADR-0033).
            a["stop_kind"] = "guard"
        a.update(status=status, reason=reason, supervisor_pid=owner, agent_pgid=None)
        self.save(a)
        kind = "attempt_paused" if paused else ("segment_ended" if more else "attempt_ended")
        cause = {"refused_by": ending.refused_by} if not paused and ending.refused_by else {}
        self.k.record.event(kind, a["id"], status=status, reason=reason, phase=a.get("phase"),
                            spent_usd=a["spent_usd"], active_seconds=round(a["active_seconds"], 2), **cause)
        self.k.record.write_summary(self.all())

    def recover(self) -> None:
        """总控进程意外退出时，它留下的"运行中"尝试按叫停处理：结束残留进程，保留现场。
        A Run its Line says was interrupted part-way through landing is paused the Line's way (`interrupted`)."""
        for a in self.all():
            paused = self.interrupted(a)
            if paused is not None and not pid_alive(a.get("supervisor_pid")):
                # 内核进程没了：派活进程会自己接着做（ADR-0033）
                self.end_segment(a, paused)
            elif a["status"] == "running" and not pid_alive(a.get("supervisor_pid")):
                self.k.kill_run(a)
                self.end_segment(a, Paused.crashed("SIA 的内核进程意外退出，内核已结束残留的智能体并按叫停处理。"))

    def pending(self, number: int | None = None, one: bool = False) -> dict:
        """停在半路的尝试。number：指定第几次；one：不指定时只许有一次（并行时可能停着好几次）。"""
        pending = [a for a in self.all() if a["status"] in PENDING]
        if number is not None:
            pending = [a for a in pending if a["number"] == number]
            if not pending:
                raise Refused(f"第 {number} 次尝试没有停在半路，没有可以续做或放弃的。")
        if not pending:
            raise Refused("现在没有停在半路的尝试，没有可以续做或放弃的。")
        if one and len(pending) > 1:
            listed = "、".join(f"第 {a['number']} 次" for a in pending)
            raise Refused(f"现在有 {len(pending)} 次尝试停在半路（{listed}）。请写明放弃哪一次，例如 "
                          f"`sia abandon {pending[0]['number']}`。")
        return pending[0]

    def create(self, request: str, item: dict | None = None) -> dict:
        """A new Run record, numbered and its start recorded; not saved yet (landing.start prepares its workspace, then
        saves it). Called by one process only, so numbers do not repeat."""
        number = len(self.all()) + 1
        attempt_id = f"a-{number:04d}"
        a = {"id": attempt_id, "number": number, "request": request, "status": "running",
             "reason": "", "spent_usd": "0", "cost_basis": COST_BASIS, "active_seconds": 0.0, "resumes": 0,
             "calls": [], "session_totals": {},
             "history": [], "supervisor_pid": os.getpid(), "starter_pid": os.getpid(), "agent_pgid": None, "item": item,
             **({"item": None, "order": item} if item and "desk" in item else {}),  # 项目自己队列的单（ADR-0027）
             "workspace": str(self.k.home / "work" / attempt_id), "log_dir": str(self.k.runs_dir / attempt_id)}
        self.k.record.event("attempt_started", a["id"], request=request, workspace=a["workspace"],
                            item=item["number"] if a["item"] else None,
                            **({"ref": desks.show(a)} if a.get("order") else {}))
        return a
