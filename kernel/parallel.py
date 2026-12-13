"""同时进行几次尝试（受保护的内核，ADR-0016；任务单 #25）。

只在内核配置 parallel_attempts 大于 1 时用；不写或写 1，`sia serve`、`sia resume` 照旧一次一次做
（kernel/dispatch.serve、kernel/supervisor.Kernel.resume），这里的代码一行都不走。

- 派活的进程（`sia serve` / `sia resume`）拿着运行锁，自己不跑尝试：它给每次尝试开一个单独的
  总控进程（下面的 worker_main），同时最多 parallel_attempts 个，然后等它们结束、再派新的。
- 每次尝试照旧是一对动手方加把关方做一个工作项；一个工作项有尝试在做（或停在半路）就不再派。
- 一次尝试等决定方时，别的照常做；决定方答完，派活的进程把那一次接着做（同一次、同一会话）。
- 因内核进程没了、被系统结束、GitHub 连不上而停下的 Run，能不能自己接着做、什么时候，只由 kernel/resuming.decide
  定（ADR-0033），这里照办。等套餐、等席位、等登录的照旧由下面各自的循环接着做。
- 叫停一次停下全部：每个总控都看同一个叫停开关；派活的进程等它们都停下了才清开关。
- 换版本排队、合并、累计上限的共用预留，在 kernel/version_flow.py 和 kernel/supervisor.py。
- 看护 Agent（ADR-0026，kernel/keeper.py）也由这里的循环叫起：到了间隔、有新的事可看才另开一个进程跑一轮，
  不占工位；内核配置里没写 keeper 时每一圈只问一句，什么都不做。
"""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from kernel import (agents, desks, dispatch, filelock, gates, keeper, kernel_flow, kernels, landing, limits,
                    login_check, order_queue, picking, project_queues, publish, resuming, runs, seats, workflow_host)
from kernel.records import attempt_text

REPO = Path(__file__).resolve().parent.parent
WORKER_BOOT = ("import sys; sys.path.insert(0, sys.argv[1]); from kernel import parallel; "
               "sys.exit(parallel.worker_main(*sys.argv[2:]))")
POLL_SECONDS = 0.2
# 工位空着时多久再去 GitHub 看一次有没有新工作（秒）。有工位刚空出来、决定方刚批准了新的工作项
# （批准记录变了）时马上看；其余时候不必每一轮都问 GitHub。
ITEM_POLL_SECONDS = 60
# GitHub 重试几次仍连不上时，隔多久再试（秒）。这期间正在做的工位照常做。
GITHUB_RETRY_SECONDS = 30


# ---------------------------------------------------------------- 一次尝试的总控进程

def worker_main(home: str, attempt_id: str, action: str) -> int:
    """推进一次尝试直到它有结局或停下；工作项的尝试有了结局就照 serve 的做法关掉或标失败。"""
    from kernel.supervisor import Kernel
    k = Kernel(Path(home))
    k.worker = True
    if not seats.claim(k, attempt_id):
        return runs.EXIT_PAUSED  # 已经另起了一个总控：什么都不动
    k.config.follow_last_good = True
    cfg, adapter = k.config.startable(k)
    a = k.runs.get(attempt_id)
    k.record.event("worker_code", attempt_id, kernel=a.get("kernel"), code=str(REPO))
    # 派活的进程读到的状态可能已经过时（例如这期间被放弃、被叫停）：以此刻的为准。
    if (action == "start" and not runs.is_running(a)) or (action == "resume" and not runs.is_pending(a)):
        return runs.EXIT_PAUSED
    if action == "resume":
        k.runs.resumed(a)
    code, text = landing.drive(k, a, cfg, adapter)
    dispatch.settle(k, a, text)
    return code


def _spawn(k, attempt_id: str, action: str, token: str | None = None) -> subprocess.Popen:
    """token：按席位派时（ADR-0027）给总控的令牌。"""
    log_dir = k.runs_dir / attempt_id
    log_dir.mkdir(parents=True, exist_ok=True)
    seq = len(list(log_dir.glob("worker-*.log"))) + 1
    log = open(log_dir / f"worker-{seq}.log", "w")
    # 总控进程从这次 Run 开工时记下的那份内核启动（换内核不影响已开工的 Run，#88）。
    code = kernels.code_root(k, k.runs.get(attempt_id))
    k.record.event("worker_started", attempt_id, action=action, code=str(code))
    with log:
        return subprocess.Popen([sys.executable, "-I", "-c", WORKER_BOOT, str(code), str(k.home), attempt_id,
                                 action], stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                                env={**os.environ, seats.TOKEN: token} if token else None)


# ---------------------------------------------------------------- 派活

def serve(k, until_idle: bool = False) -> tuple[int, str]:
    """派活。已批准的工作项就是队列：哪个工位空了就接走下一项。队列空了、工位也都空了时，
    常驻等新的批准（`sia stop` 或 Ctrl-C 让它停下）；until_idle 时照旧停下报告（#39）。"""
    target = kernels.should_reexec(k)
    if target is not None:  # 决定方换过内核：派活进程直接从当前那一份启动（#88）
        kernels.reexec(k, target, "serve_start")
    try:
        cfg, _ = k.config.startable(k)
        desk, dm = desks.sia(k), workflow_host.decision_maker(k)
        _ = desk.gh  # 配置写错了在这里就拒绝
        k.lock()
        k.preflight(cfg)
    except (limits.ConfigError, runs.Refused) as e:
        k.record.event("start_refused", None, request="持续运行", reason=str(e))
        return runs.EXIT_REFUSED, str(e)
    k.record.event("serve_started", None, parallel=cfg.parallel_attempts)
    out = Pool.open(k, cfg, desk, dm, resume=[], resident=not until_idle).run()
    InUse.over(k)
    _heartbeat(k).unlink(missing_ok=True)  # 正常停下：不留心跳。崩掉、被杀时走不到这里，文件留着给看护程序看
    return out


def _heartbeat(k) -> Path:
    """派活循环的心跳文件：看护程序（guard/）看它的修改时间判断派活是不是卡住了（ADR-0023 第 6 条）。"""
    return k.kernel_dir / "state" / "dispatcher-heartbeat"


def _beat(k) -> None:
    try:
        f = _heartbeat(k)
        f.parent.mkdir(parents=True, exist_ok=True)
        f.touch()
    except OSError:
        pass  # 心跳写不了不该拖垮派活


def resume(k, cfg, number: int | None) -> tuple[int, str]:
    """续做停在半路的尝试：写了第几次就只续那一次，没写就续所有能续的（同时最多 parallel_attempts 个）。
    调用方已经拿着运行锁。"""
    try:
        dm = workflow_host.decision_maker(k)
        chosen = [k.runs.pending(number)] if number is not None else \
            [a for a in k.runs.all() if runs.is_pending(a)]
        if not chosen:
            raise runs.Refused("现在没有停在半路的尝试，没有可以续做或放弃的。")
        ready = [a for a in chosen if runs.ready_to_resume(a, dm.open_items)]
        if not ready:
            a = chosen[0]
            raise runs.Refused(f"第 {a['number']} 次尝试还在等决定方回答 {len(dm.open_items(a['id']))} 项，"
                            "请先用 `sia inbox` 查看并回答，再续做。")
    except (limits.ConfigError, runs.Refused) as e:
        return runs.EXIT_REFUSED, str(e)
    for a in ready:  # 决定方敲的 `sia resume`（SIA 没在运行时）：和运行中敲的记同一种事件
        k.record.event("resume_requested", a["id"], by="decision_maker")
    out = Pool.open(k, cfg, None, dm, resume=[a["id"] for a in ready]).run()
    InUse.over(k)
    _heartbeat(k).unlink(missing_ok=True)
    return out


@dataclass
class Pool:
    """The parallel serve loop's state. Each pass of `run` (`tick`) takes the steps below in this order: reap the
    workers that ended, stop, switch the Kernel, carry on paused Runs, start new ones, then the keeper and idling.
    desk None: `sia resume`, which carries on only the Runs in `resume` and takes no new Order."""
    k: Any
    desk: Any
    dm: Any
    resume: list[str]
    resident: bool  # 常驻：队列空了也不停，等新的批准
    cfg: Any
    conf: InUse
    queues: project_queues.Queues  # 项目自己的队列（ADR-0027）
    keeping: keeper.Watch  # 看护 Agent（ADR-0026）：没开时每一圈只问一句，什么都不做
    resumer: resuming.Resumer  # 因内核进程没了、被系统结束、GitHub 连不上而停下的 Run（ADR-0033）
    adopted: dict[str, int]
    touched: list[str]
    workers: dict[str, subprocess.Popen] = field(default_factory=dict)
    team: Any = None
    room: Any = None  # 这一圈的席位
    stopping: bool = False
    next_look: float = 0.0
    seen_approvals: list | None = None
    github_error: str = ""
    github_fails: int = 0  # 取工作项时连着几次连不上 GitHub
    idle_since: int | None = 0  # 常驻时：上一次空闲报告之后，touched 从第几项算起；None 表示正空闲着（已报告过）
    drain_told: bool = False
    login_told: bool = False
    told_waiting: str = ""  # 换 Kernel 在等配置改好：说过是哪一份了
    asked_new: tuple = ()  # switch_first: (the Kernel asked, the config's stamp then, whether it reads that config)
    unsure: tuple = ()  # switch_first: (the Kernel, the stamp, asks in a row that gave no answer, not asked before)
    held: int = 0  # 按席位派时：上一圈有几次 Run 占着席位

    @classmethod
    def open(cls, k, cfg, desk, dm, resume: list[str], resident: bool = False) -> Pool:
        k.catch_stop_signals()
        if not any(runs.is_running(a) for a in k.runs.all()):
            k.stop_switch.unlink(missing_ok=True)  # 之前没人接的叫停不作用于这一次
        # 上一个派活进程意外退出时留下、仍在跑的总控进程：接管下来，照样占着工位，做完空出来再补（#39）。
        k.runs.recover()
        adopted = {a["id"]: a["supervisor_pid"] for a in k.runs.all() if runs.is_running(a)}
        if adopted:
            k.record.event("workers_adopted", None, attempts=sorted(adopted))
        return cls(k, desk, dm, resume, resident, cfg, conf=InUse(k, cfg), queues=project_queues.Queues(k),
                   keeping=keeper.Watch(k), resumer=resuming.Resumer(k), adopted=adopted, touched=list(adopted))

    def run(self) -> tuple[int, str]:
        """派活直到没有可做的（resident 时不停，等新的批准）。"""
        while self.tick():
            pass
        if self.github_error and not self.workers and not self.adopted and not self.stopping:
            code, text = _report(self.k, self.dm, self.touched, serving=False, stopped=False)
            return runs.EXIT_PAUSED, (self.github_error + "\n" + text).rstrip()
        return _report(self.k, self.dm, self.touched, serving=self.desk is not None, stopped=self.stopping)

    def tick(self) -> bool:
        """One pass of the loop. False: the pool is done."""
        _beat(self.k)
        self.reap()
        if self.stop():
            return self.wind_down()
        if not self.switch_kernel():
            return True
        self.resume_answered(self.count_seats())
        look = self.look_around()
        login_ok, can_spawn = self.check_login(look)
        self.resume_requested()
        closed, can_start = self.resume_paused(can_spawn) if self.desk is not None else (None, False)
        started = self.start_new(look and login_ok and can_start, closed)
        if started is None:
            return False
        return self.idle(look, started)

    def reap(self) -> None:
        """Workers that ended free their seat."""
        k = self.k
        for attempt_id, proc in list(self.workers.items()):
            if proc.poll() is not None:
                del self.workers[attempt_id]
                self.next_look = 0.0  # 工位空出来了：马上看有没有下一项
                _never_taken_over(k, attempt_id)
        for attempt_id, pid in list(self.adopted.items()):
            # 等它的总控进程退出才算空出来：尝试记成"已完成"之后它还要收尾工作项（关 issue），
            # 早放手会让同一项被再派一次。
            _reap(pid)  # 换内核重新启动后，之前派出的总控还是这个进程的子进程：退出后要收掉，否则一直像活着
            if not runs.pid_alive(pid):
                del self.adopted[attempt_id]
                self.next_look = 0.0
                _never_taken_over(k, attempt_id)
        k.runs.recover()  # 总控进程意外退出的，按叫停收尾

    def stop(self) -> bool:
        """A stop was asked for: every worker sees it through the stop switch. True: the pool is stopping."""
        k = self.k
        if k.stop_requested():
            from kernel import supervisor as S
            if k.signalled and not k.stop_switch.exists():
                k.stop_switch.parent.mkdir(parents=True, exist_ok=True)
                # Ctrl-C、SIGTERM：让每个总控都停下。SIGTERM 是系统结束的（服务重启、关机），总控据此把 Run 记成
                # 会自己接着做的（ADR-0033）；Ctrl-C、关掉终端是人做的，等人。
                k.stop_switch.write_text(S.SERVICE_STOP if k.signalled == signal.SIGTERM else "all")
            self.stopping = True
        return self.stopping

    def wind_down(self) -> bool:
        """Stopping: wait until every worker (and the keeper's round) has stopped, then clear the switch. False: done."""
        kept = self.desk is not None and self.keeping.wind_down()  # 看护 Agent 正跑着的一轮也一起停
        if not self.workers and not self.adopted and not kept:
            self.k.stop_switch.unlink(missing_ok=True)
            return False
        time.sleep(POLL_SECONDS)
        return True

    def switch_kernel(self) -> bool:
        """Reread a changed Kernel config, and switch Kernels (#88). False: draining, nothing new this round."""
        k, dm, conf = self.k, self.dm, self.conf
        if self.desk is not None and self.switch_first():
            return True
        # 改了内核配置（工位、并行数、上限）：派新 Run 前重读，已在跑的 Run 不受影响（#88）。
        conf.refresh(dm)
        self.cfg, self.team = conf.cfg, conf.team
        # 换内核（#88）：排空时不派新的；排空到底就换上；当前那份和自己不同就换成它（正在跑的工位由新进程接管）。
        if self.desk is not None:  # 只在派新活的 serve 里换；`sia resume` 只续做点名的那几次
            if kernels.draining(k):
                if not self.workers and not self.adopted and kernels.apply_pending(k):
                    self.drain_told = False
                elif not self.drain_told:
                    self.drain_told = True
                    k.record.event("kernel_draining", None, running=sorted([*self.workers, *self.adopted]))
            target = kernels.should_reexec(k)
            if target is not None and conf.why_not():
                # 配置坏着时不换：换上的那一份（可能是更早的）要按真的那份配置启动，会起不来，SIA 就没人派活了。
                if self.told_waiting != target.name:
                    self.told_waiting = target.name
                    k.record.event("kernel_switch_waiting", None, kernel=target.name, why=conf.why_not()[:300])
                    dm.report(f"要换成 Kernel {target.name}，但现在换上去会起不来，SIA 先不换、照常派活；"
                              f"改好之后自动换上。原因：{conf.why_not()}")
            elif target is not None and all(_taken_over(k, i, p) for i, p in self.workers.items()):
                kernels.reexec(k, target, "rolling")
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
        this code rereads as before while the ask is repeated every NEW_KERNEL_AGAIN seconds."""
        k, conf = self.k, self.conf
        target = kernels.should_reexec(k)
        stamp = _stamp(k.config.real)
        if target is None or (stamp == conf.stamp and not conf.bad):
            return False
        key = (target.name, stamp)
        if self.asked_new[:2] != key:
            tries, again = self.unsure[2:] if self.unsure[:2] == key else (0, 0.0)
            if time.monotonic() < again:
                return False
            reads = _new_kernel_reads(k, target)
            if reads is None:
                tries += 1
                wait = 0 if tries < NEW_KERNEL_TRIES else NEW_KERNEL_AGAIN
                self.unsure = (*key, tries, time.monotonic() + wait)
                if tries == 1:
                    k.record.event("kernel_switch_unsure", None, kernel=target.name)
                return tries < NEW_KERNEL_TRIES
            self.asked_new = (*key, reads)
        if not self.asked_new[2]:
            return False
        if all(_taken_over(k, i, p) for i, p in self.workers.items()):
            kernels.reexec(k, target, "rolling")
        return True

    def count_seats(self) -> list[dict]:
        """This round's seats (and workers an earlier dispatcher started that took over just now). Returns the Runs."""
        k = self.k
        if self.team.assigned:
            for aid, pid in seats.strays(k, {*self.workers, *self.adopted}).items():
                self.adopted[aid] = pid
                self.touched.append(aid)
        attempts = k.runs.all()
        self.room = seats.room(k, self.cfg, self.team, self.workers, self.adopted)
        if self.team.assigned:
            if len(self.room.runs) < self.held:
                self.next_look = 0.0  # 席位空出来了（也可能是等总控接手等过了时限）
            self.held = len(self.room.runs)
        return attempts

    def launch(self, attempt_id: str, action: str, seat: int, verdict: resuming.Verdict | None = None) -> bool:
        sat, token = self.room.sit(attempt_id, seat)
        if sat:
            if verdict is not None:
                self.resumer.note(attempt_id, verdict)  # 坐下了才记：没坐下的不算用掉一次
            self.workers[attempt_id] = _spawn(self.k, attempt_id, action, token)
            self.touched.append(attempt_id)
        return sat

    def resume_answered(self, attempts: list[dict]) -> None:
        """先接着做停下的（决定方答完了的；以及 `sia resume` 点名的）。"""
        for a in attempts:
            if self.room.full:
                break
            if a["id"] in self.workers or a["id"] in self.adopted:
                continue
            # A person's resume rule, for a wait only, and not while the Kernel Line holds it.
            answered = (runs.is_waiting(a) and runs.ready_to_resume(a, self.dm.open_items)
                        and not kernel_flow.holding(self.k, a))  # 等批准的 Kernel 改动：有了结论才接着做（ADR-0023）
            if a["id"] in self.resume or (self.desk is not None and answered):
                seat = self.room.resume_seat(a)
                if seat is None:
                    continue  # 它那个 Agency 的席位都有人：等空出来
                if self.launch(a["id"], "resume", seat) and a["id"] in self.resume:
                    self.resume.remove(a["id"])

    def look_around(self) -> bool:
        """Project queues and new approvals: whether to look for new work this round. Looking also sends what GitHub
        missed earlier."""
        k, desk = self.k, self.desk
        if desk is not None:
            self.queues.refresh()
            if self.queues.collect():
                self.next_look = 0.0  # 项目那边看到了可做的单
        stamp = [f.stat().st_mtime_ns if f.exists() else None
                 for f in (d.items.file for d in (desks.sia(k), *self.queues.desks.values()))]
        if stamp != self.seen_approvals:  # 决定方在运行期间批准了新的工作项（#39）
            self.seen_approvals, self.next_look = stamp, 0.0
        look = time.monotonic() >= self.next_look
        if look:
            publish.flush(k)  # 之前连不上 GitHub 没发出去的，常驻时定时补发
            desks.catch_up(desks.sia(k))  # 收尾时没做成的 GitHub 写操作（关单、标签），补成为止（ADR-0021）
            if desk is not None:
                picking.catch_up(k, desk, self.dm)  # 选活留在决定方待办里的草稿：答复了的照办（ADR-0024）
                kernel_flow.catch_up(k, self.dm)  # 撤掉没人等的 Kernel 候选；看护程序的告警转给决定方（ADR-0023）
        return look

    def check_login(self, look: bool) -> tuple[bool, bool]:
        """派新 Run 前的登录自检（#22）。Returns (login fine, a worker started now can start)."""
        k, dm, room = self.k, self.dm, self.room
        login_ok, can_spawn = True, False  # can_spawn：这一圈核对过，新起的总控起得来
        if self.desk is not None and not room.full and look:
            # 登录坏了就不派，告诉决定方一次；修好了把因登录停下的接着做。
            # 配置之外的毛病（Codex 登录没了、技能副本被改过）也在这里查：新起的总控一定起不来，一样不派。
            why, restored = self.conf.why_not_start(), False
            login_ok = not why
            if login_ok:
                login_ok, why, restored = login_check.gate(k, self.team)
            if not login_ok and not self.login_told:
                self.login_told = True
                dm.report(why)
            if login_ok:
                self.login_told = False
            if restored:
                dm.report("智能体的登录恢复了，SIA 接着派活；因登录停下的工作自动接着做。")
            can_spawn = login_ok
            if login_ok:  # 因登录停下的 Run：登录好了就接着做（同一次、同一会话）
                for a in k.runs.all():
                    if runs.is_stopped(a) and a.get("stop_kind") == "login" \
                            and a["id"] not in self.workers and a["id"] not in self.adopted:
                        seat = room.resume_seat(a)
                        if seat is not None:
                            self.launch(a["id"], "resume", seat)
            if not login_ok:
                self.next_look = time.monotonic() + login_check.RECHECK_SECONDS
        return login_ok, can_spawn

    def resume_requested(self) -> None:
        """决定方在 SIA 运行中敲的 `sia resume`：交给这里续做。"""
        for aid in _resumable(self.k, self.cfg, self.workers, self.adopted):
            seat = self.room.resume_seat(self.k.runs.get(aid))
            if seat is None:
                continue
            if self.launch(aid, "resume", seat):
                _take_request(self.k, aid)

    def resume_paused(self, can_spawn: bool) -> tuple[dict, bool]:
        """Runs paused for the plan, a seat, or a cause that passed, carry on; the dispatch gates are read and
        announced. Returns (the closed gates, a new Run can start)."""
        k, dm, room = self.k, self.dm, self.room
        # 因套餐撞限停下的 Run（#38）：到恢复时间就接着做（同一次、同一会话）。还在撞限会再停下等。
        # 开工时还没按席位派、没赶上分席位的 Run：有席位了就接着做（ADR-0027）。
        for a in k.runs.all():
            wait = a.get("plan_wait") or {}
            if runs.is_stopped(a) and a.get("stop_kind") in ("plan", "seat") and wait.get("until", 0) <= time.time() \
                    and a["id"] not in self.workers and a["id"] not in self.adopted:
                seat = room.resume_seat(a)
                if seat is not None:
                    self.launch(a["id"], "resume", seat)
        # 派活闸（ADR-0021）：被挡住的程序不派新活，别的照常；正在做的不打断。新挡住、恢复了各告诉决定方一次。
        closed = gates.paused(k, self.cfg, picking.gate(k))
        new, reopened = gates.announce(k, closed)
        for g in new:
            dm.report(gates.text(g))
            k.record.event("dispatch_paused", None, program=g.program, gate=g.kind, reason=g.why)
        for program in reopened:
            dm.report(gates.resumed_text(program))
            k.record.event("dispatch_resumed", None, program=program)
        # 因内核进程没了、被系统结束、GitHub 连不上而停下的 Run：原因过去了、接着做也不会更糟的，自己接着做
        # （同一次、同一会话），有次数上限。能不能、什么时候，只由 resuming.decide 定（ADR-0033）。
        busy = {*self.workers, *self.adopted, *_requests(k)}
        for a, v in self.resumer.verdicts(k.runs.all(), busy, can_spawn, closed):
            if v.used_up:
                self.resumer.hand_over(a, v, dm)
            if not v.resume or room.full:
                continue
            seat = room.resume_seat(a)
            if seat is not None:
                self.launch(a["id"], "resume", seat, v)
        return closed, room.can_start(closed)

    def start_new(self, now: bool, closed) -> bool | None:
        """The next Order, a project's Order, or a picking Run, on a free seat. Returns whether a Run was started;
        None: GitHub is down and nothing is running (`--until-idle`), the pool ends."""
        if self.desk is None or not now:
            return False
        k, cfg, dm, desk, room = self.k, self.cfg, self.dm, self.desk, self.room
        started = False
        # 一张工作项同一时刻最多一个没结束的 Run：在做的、停着的、等决定方的、过了审还没换上的都占着它。
        doing = dispatch.doing(k, {*self.workers, *self.adopted})
        taken = desks.on(desk, doing)
        seated = (lambda p: room.new_seat(p or seats.SIA, closed) is not None) if self.team.assigned else None
        try:
            item = order_queue.take_next(desk, taken, seated)
        except limits.ConfigError as e:
            # 重试几次仍连不上 GitHub（#39）：正在做的照常做完，过一会儿再试。常驻的一直试下去，
            # 连着两次都不行才告诉决定方一次（断一下就好的很常见）；--until-idle 的一个都没在做时停下。
            if not self.resident and not self.workers and not self.adopted:
                self.github_error = order_queue.github_down(k, e)
                return None
            if not self.github_error:
                k.record.event("github_unavailable", None, error=str(e)[:300])
            self.github_error, self.github_fails = str(e), self.github_fails + 1
            if self.resident and self.github_fails == 2:
                dm.report("GitHub 连不上，暂时看不到有没有新的工作可派。正在做的照常做，SIA 不停下，会一直自己再试，"
                          f"连上了再告诉你。原因：{self.github_error[:300]}")
            self.next_look = time.monotonic() + GITHUB_RETRY_SECONDS
            item = None
        else:
            if self.github_error:
                k.record.event("github_back", None)
            if self.github_fails >= 2:
                dm.report("GitHub 又连上了，SIA 接着派活。")
            self.github_error, self.github_fails = "", 0
            self.next_look = time.monotonic() + ITEM_POLL_SECONDS
        if item is None:
            item = self.queues.next(doing, seated)
        if item is None and not self.github_error and room.new_seat(seats.SIA, closed) is not None:
            # 队列空、又有空工位：该选活就起一次选活 Run，照样占一个工位（kernel/picking.py，ADR-0024）。
            a = picking.maybe_start(k, cfg, desk, dm, taken, room.has_own_seats)
            if a is not None:
                kernels.stamp(k, a)
                started = self.launch(a["id"], "start", room.new_seat(seats.SIA, closed)) \
                    or _wait_for_a_seat(k, a["id"])
                self.next_look = 0.0
        if item is not None:
            a = dispatch.begin(k, cfg, item)
            kernels.stamp(k, a)
            started = self.launch(a["id"], "start", room.new_seat(seats.agency_of(a), closed)) \
                or _wait_for_a_seat(k, a["id"])
            self.next_look = 0.0  # 可能还有空工位：接着看下一项
        return started

    def idle(self, look: bool, started: bool) -> bool:
        """Chores, the keeper's round, and the idle report; then sleep until the next round. False: done."""
        if look:
            self.queues.chores()
        # 看护 Agent：到了间隔、有新的事可看才另开一个进程跑一轮；不占工位，出什么错都不影响这里。
        kept = self.keeping.tick(self.cfg, {*self.workers, *self.adopted}) if self.desk is not None else ""
        if kept == "finished":
            self.next_look = 0.0  # 它可能恢复了派活、批了单：马上再看一遍
        if started or self.workers or self.adopted:
            if self.idle_since is None:
                self.idle_since = len(self.touched) - (1 if started else 0)
        if not self.workers and not self.adopted and not started and not self.resume and not kept \
                and not self.queues.pending:
            if not self.resident:
                return False
            if self.idle_since is not None and not self.github_error:  # 刚空下来（连不上 GitHub 时不知道队列空没空，不说）：报告一次，之后安静地等，不重复刷
                _idle_report(self.k, self.dm, self.touched[self.idle_since:])
                self.idle_since = None
        time.sleep(POLL_SECONDS if started else POLL_SECONDS * 2)
        return True


class InUse:
    """派活进程正在用的那一份内核配置：最近一次读得通、查得过的。派活期间一直存在 k.config.last_good：
    运行中把配置改坏了，这个进程和它起的总控都读那一份，改好了马上又读真的（k.config.file 每次现判）。"""

    def __init__(self, k, cfg) -> None:
        self.k, self.bad = k, ""  # bad：真的那份现在坏在哪
        self.cfg, self.team = cfg, agents.from_config(cfg.agent)
        k.config.drop_last_good()  # 上一个派活进程意外退出时留下的
        k.config.note_read()
        k.config.follow_last_good = True
        self.stamp = None
        for _ in range(3):  # 开头查过的那份和存下的要是同一份：读的当口又被改了就重来
            try:
                stamp, text, cfg, team = self._read()
            except Exception:  # noqa: BLE001 —— 刚被改坏：先按启动时的派，下一圈 refresh 会说
                return
            if stamp == _stamp(k.config.real):
                self.stamp, self.cfg, self.team = stamp, cfg, team
                self._keep(text)
                return

    def _read(self):
        """真的那一份：（改动时刻, 原文, 读出来的配置, 工位）。坏的就抛。"""
        k = self.k
        k.config.follow_last_good = False
        try:
            return _stamp(k.config.real), k.config.real.read_text(), *k.config.startable(k)
        finally:
            k.config.follow_last_good = True

    def _keep(self, text: str) -> None:
        try:
            self.k.config.keep_last_good(text)
        except OSError as e:  # 存不下（盘满）不该拖垮派活
            self.k.record.event("config_not_kept", None, error=str(e)[:200])

    def refresh(self, dm) -> None:
        stamp = _stamp(self.k.config.real)
        if stamp == self.stamp:
            return
        k = self.k
        try:
            _, text, cfg, team = self._read()
        except Exception as e:  # noqa: BLE001 —— 配置改成什么样都不许拖垮派活
            self.stamp, was, self.bad = stamp, self.bad, str(e) or type(e).__name__
            if self.bad == was:  # 同一个原因：恢复之前只记一条、只告警一次（#802）
                return
            k.record.event("config_reload_failed", None, reason=self.bad[:300])
            self._note(k.config.note_unread, self.bad)
            kernel_flow.alert(k, dm, f"{k.config.UNREAD}：派活进程继续按改之前的配置派活，改好之后自动读进来。原因：{self.bad}")
        else:
            self.stamp, self.bad, self.cfg, self.team = stamp, "", cfg, team
            self._keep(text)
            self._note(k.config.note_read)
            k.record.event("config_reloaded", None, parallel=cfg.parallel_attempts)

    def _note(self, write, *args) -> None:
        try:
            write(*args)
        except OSError as e:  # 记不下（盘满）不该拖垮派活
            self.k.record.event("config_not_kept", None, error=str(e)[:200])

    def why_not_start(self) -> str:
        """现在新起的总控起不起得来：起不来的原因（配置改坏不算，它们读最近一次好的那份）。"""
        try:
            self.k.config.startable(self.k)
        except limits.ConfigError as e:
            return str(e)
        return ""

    def why_not(self) -> str:
        """现在从头启动一个派活进程起不起得来（它只读真的那份配置）。"""
        return self.bad or self.why_not_start()

    @staticmethod
    def over(k) -> None:
        k.config.follow_last_good = False
        k.config.drop_last_good()
        k.config.note_read()


def _never_taken_over(k, attempt_id: str) -> None:
    """总控进程还没接手就退出了（例如配置在这期间被改坏）：按叫停收尾，现场保留。"""
    a = k.runs.get(attempt_id)
    if runs.is_running(a) and a.get("supervisor_pid") == os.getpid():
        # 自己接着做，有次数上限（ADR-0033）：起不来的原因没过去，几次之后归人
        k.runs.end_segment(a, runs.Paused.crashed("这次尝试的总控进程没能开始，内核按叫停处理；详情见过程记录里的 worker 日志。"))


def _wait_for_a_seat(k, attempt_id: str) -> bool:
    """新开工的 Run 没坐下（席位刚被占了）：停下等，有席位就自动接着做。"""
    a = k.runs.get(attempt_id)
    if runs.is_running(a) and a.get("supervisor_pid") == os.getpid():
        k.runs.end_segment(a, runs.Paused.for_seat())
    return False


def _requests_file(k) -> Path:
    return k.kernel_dir / "state" / "resume-requests.json"


def _requests(k) -> list[str]:
    try:
        data = json.loads(_requests_file(k).read_text())
    except (OSError, ValueError):
        return []
    return [x for x in data if isinstance(x, str)] if isinstance(data, list) else []


def _take_request(k, attempt_id: str) -> None:
    with filelock.rewriting(_requests_file(k), lambda: _requests(k)) as waiting:
        waiting[:] = [x for x in waiting if x != attempt_id]


def request_resume(k, number: int | None, by: str = "decision_maker") -> tuple[int, str]:
    """SIA 正在运行时的 `sia resume [第几次]`：不另起一摊，把要续做的 Run 交给正在运行的派活进程（占一个工位）。"""
    try:
        chosen = [k.runs.pending(number)] if number is not None else \
            [a for a in k.runs.all() if runs.is_pending(a)]
        if not chosen:
            raise runs.Refused("现在没有停在半路的尝试，没有可以续做的。")
        dm = workflow_host.decision_maker(k)
        ready = [a for a in chosen if runs.ready_to_resume(a, dm.open_items)]
        if not ready:
            a = chosen[0]
            raise runs.Refused(f"第 {a['number']} 次尝试还在等决定方回答 {len(dm.open_items(a['id']))} 项，"
                            "请先用 `sia inbox` 查看并回答，再续做。")
    except (limits.ConfigError, runs.Refused) as e:
        return runs.EXIT_REFUSED, str(e)
    with filelock.rewriting(_requests_file(k), lambda: _requests(k)) as waiting:
        waiting += [a["id"] for a in ready if a["id"] not in waiting]
    for a in ready:
        k.record.event("resume_requested", a["id"], by=by)
    names = "、".join(f"第 {a['number']} 次" for a in ready)
    return runs.EXIT_OK, (f"SIA 正在运行：{names}尝试已交给它续做（仍算同一次，占一个工位；工位都忙时排在前面，"
                       "空出来就接）。用 `sia status` 看进度。")


def _resumable(k, cfg, workers: dict, adopted: dict) -> list[str]:
    """决定方在 SIA 运行中要求续做的 Run（按要求的先后）。"""
    attempts = {a["id"]: a for a in k.runs.all()}
    out = [aid for aid in _requests(k) if aid in attempts and runs.is_pending(attempts[aid])]
    for aid in _requests(k):  # 已经不用续做的（做完、放弃了）从请求里拿掉
        if aid not in out:
            _take_request(k, aid)
    return [aid for aid in out if aid not in workers and aid not in adopted]


def _stamp(path: Path):
    try:
        st = path.stat()
        return st.st_mtime_ns, st.st_size
    except OSError:
        return None


def _reap(pid: int) -> None:
    try:
        os.waitpid(pid, os.WNOHANG)
    except (ChildProcessError, OSError):
        pass


def _taken_over(k, attempt_id: str, proc: subprocess.Popen) -> bool:
    """派出去的总控进程已经接手（或已经退出）：换内核重新启动前要等这一步，不然新进程认不出它。"""
    return proc.poll() is not None or k.runs.get(attempt_id).get("supervisor_pid") == proc.pid


NEW_KERNEL_READS = (
    "import sys; sys.path.insert(0, sys.argv[1]); from kernel.supervisor import Kernel; "
    "k = Kernel(sys.argv[2]); k.config.startable(k)")
NEW_KERNEL_SECONDS = 60
NEW_KERNEL_TRIES = 3  # asks in a row without an answer before this code rereads the config itself
NEW_KERNEL_AGAIN = 300  # seconds between asks after that


def _new_kernel_reads(k, target) -> bool | None:
    """Whether the Kernel stored at `target` would start on the Kernel config as it is now. Its own code checks it,
    in a process of its own (as a worker starts from its Kernel's code). This process loads none of it.
    None: no answer (timed out, the process did not start, or a signal ended it). False only when it exited non-zero."""
    try:
        argv = [sys.executable, "-I", "-c", NEW_KERNEL_READS, str(target), str(k.home)]
        quiet = subprocess.DEVNULL
        done = subprocess.run(argv, stdin=quiet, stdout=quiet, stderr=quiet, timeout=NEW_KERNEL_SECONDS)
    except (OSError, subprocess.SubprocessError):
        return None
    if done.returncode < 0:
        return None
    return done.returncode == 0


def _idle_report(k, dm, touched: list[str]) -> None:
    mine = [k.runs.get(i) for i in dict.fromkeys(touched)]
    done = [desks.where(a) for a in mine if desks.where(a) and runs.is_succeeded(a)]
    failed = [desks.where(a) for a in mine if desks.where(a) and runs.is_failed(a)]
    lines = ["队列空了，工位也都空着。SIA 留着等新的工作：用 `sia approve <编号>` 批准，空工位马上接走。"]
    if done:
        lines.append("上次空闲以来完成：" + order_queue.names(done))
    if failed:
        lines.append("上次空闲以来没做成：" + order_queue.names(failed))
    dm.report("\n".join(lines))
    k.record.event("idle_waiting", None, **order_queue.settled(done, failed))


def _report(k, dm, touched: list[str], serving: bool, stopped: bool) -> tuple[int, str]:
    k.record.write_summary(k.runs.all())
    mine = [k.runs.get(i) for i in dict.fromkeys(touched)]
    pending = [a for a in k.runs.all() if runs.is_pending(a)]
    done = [desks.where(a) for a in mine if desks.where(a) and runs.is_succeeded(a)]
    failed = [desks.where(a) for a in mine if desks.where(a) and runs.is_failed(a)]
    lines = []
    if stopped and pending:
        lines.append("已叫停：所有正在进行的尝试都已停下，现场保留。用 `sia resume` 全部接着做。")
    elif stopped:
        lines.append("已叫停：SIA 停下了，没有停在半路的尝试。")
    elif serving:
        lines.append("没有可做的已批准工作了。SIA 停下，等待决定方批准新的工作（`sia approve <编号>`）。")
    if done:
        lines.append("这一轮完成：" + order_queue.names(done))
    if failed:
        lines.append("这一轮没做成：" + order_queue.names(failed))
    if pending:
        lines.append("停在半路的尝试：" + "、".join(f"第 {a['number']} 次" for a in pending)
                     + "。等决定方的用 `sia inbox` 查看并回答；之后用 `sia resume`（或 `sia resume <第几次>`）接着做，"
                       "也可以用 `sia abandon <第几次>` 放弃。")
    report = "\n".join(lines + [""] + [attempt_text(a) for a in mine]).rstrip()
    if serving and not stopped and not pending:
        dm.report(report)
        k.record.event("idle", None, **order_queue.settled(done, failed))
    if pending:
        return runs.EXIT_PAUSED, report
    return (runs.EXIT_FAILED if any(runs.is_failed(a) for a in mine) and not serving else runs.EXIT_OK), report
