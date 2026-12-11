"""The Run record (protected Kernel): the store of `kernel/state/attempts/<id>.json` and its transitions.

A Run is its attempt JSON document, read and written whole: another Kernel version may serve the same home
(kernels.STATE_FORMAT), so keys this one does not know go back to disk untouched. Here: listing, reading, saving
and creating Runs, how one segment of a Run ends (`end_segment`: its status, its event, the summary rewrite),
recovering Runs whose process died, finding paused Runs, and the exit codes the commands return.

`k.runs` is the store of one home. It keeps the Kernel handle for what still lives there: the stop switch and
signals that tell a service stop from a person's, the guard's mark, and the leftover-process cleanup recovery does.
"""

from __future__ import annotations

import json
import os

from kernel import filelock, limits
from kernel.records import COST_BASIS

EXIT_OK, EXIT_FAILED, EXIT_REFUSED, EXIT_PAUSED = 0, 1, 2, 3
# 停在半路、等决定方的状态：叫停或到上限的，等决定方选"续做"还是"放弃"；waiting 是等决定方回答
# 问题或批准（kernel/decision.py），答完后续做。停着的时候没有进程在跑，不计时长、不花钱。
PENDING = ("stopped", "limit_reached", "waiting")
STOPPED_REASON = "决定方叫停。所有智能体已结束，现场保留。"


class Refused(Exception):
    """命令被拒绝；str() 是给人看的大白话说明。"""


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


class RunStore:
    def __init__(self, k) -> None:
        self.k = k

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

    def end_segment(self, a: dict, status: str, reason: str, final: bool = True) -> None:
        """记下这一段的结局。每次尝试只有一条 attempt_ended：停在半路记 attempt_paused；
        后面还有段落（换版本流程接着做，见 kernel/version_flow.py）记 segment_ended。"""
        from kernel import resuming
        # 后面还有段落时，这个进程还要接着处理（换版本流程）：记着它，别的进程才认得出它还活着。
        owner = os.getpid() if (not final and status not in PENDING) else None
        if status == "stopped" and reason == STOPPED_REASON and not a.get("stop_kind") and self.k._stopped_by_service():
            a["stop_kind"] = "service"  # 系统结束了派活进程（服务重启、关机），不是人叫停：会自己接着做（ADR-0033）
        if status == "stopped" and a.get("stop_kind") not in resuming.WAITS and resuming.ended_by_guard(self.k, a):
            # The guard's hard stop ended it, whenever it started: a person's stop, decided now (ADR-0033).
            a["stop_kind"] = "guard"
        a.update(status=status, reason=reason, supervisor_pid=owner, agent_pgid=None)
        self.save(a)
        kind = "attempt_paused" if status in PENDING else ("attempt_ended" if final else "segment_ended")
        self.k.record.event(kind, a["id"], status=status, reason=reason, phase=a.get("phase"),
                            spent_usd=a["spent_usd"], active_seconds=round(a["active_seconds"], 2))
        self.k.record.write_summary(self.all())

    def recover(self) -> None:
        """总控进程意外退出时，它留下的"运行中"尝试按叫停处理：结束残留进程，保留现场。"""
        from kernel import kernel_flow, projects
        for a in self.all():
            if projects.interrupted(a) and not pid_alive(a.get("supervisor_pid")):
                a["stop_kind"] = "crash"  # 内核进程没了：派活进程会自己接着做（ADR-0033）
                self.end_segment(a, "stopped", "SIA 的内核进程在交付到项目仓库的途中意外退出，内核按叫停处理；现场保留。")
            elif kernel_flow.interrupted(a) and not pid_alive(a.get("supervisor_pid")):
                a["stop_kind"] = "crash"
                self.end_segment(a, "stopped", "SIA 的内核进程在把 Kernel 改动交去等批准的途中意外退出，内核按叫停处理；现场保留。")
            elif a["status"] == "running" and not pid_alive(a.get("supervisor_pid")):
                self.k._kill_run(a)
                a["stop_kind"] = "crash"
                self.end_segment(a, "stopped", "SIA 的内核进程意外退出，内核已结束残留的智能体并按叫停处理。")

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

    def create(self, request: str, cfg: limits.KernelConfig, item: dict | None = None) -> dict:
        """编号、记下开始、把当前运行版本复制成实现区。只由一个进程调用（编号不会重）。"""
        from kernel import desks, version_flow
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
        version_flow.prepare(self.k, a, cfg)  # 实现区 = 当前运行版本的全新副本
        self.save(a)
        return a
