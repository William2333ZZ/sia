"""同时进行几次尝试（受保护的内核，ADR-0016；任务单 #25）。

只在内核配置 parallel_attempts 大于 1 时用；不写或写 1，`sia serve`、`sia resume` 照旧一次一次做
（kernel/workflow_host.serve、kernel/supervisor.Kernel.resume），这里的代码一行都不走。

- 派活的进程（`sia serve` / `sia resume`）拿着运行锁，自己不跑尝试：它给每次尝试开一个单独的
  总控进程（下面的 worker_main），同时最多 parallel_attempts 个，然后等它们结束、再派新的。
- 每次尝试照旧是一对动手方加把关方做一个工作项；一个工作项有尝试在做（或停在半路）就不再派。
- 一次尝试等决定方时，别的照常做；决定方答完，派活的进程把那一次接着做（同一次、同一会话）。
- 叫停一次停下全部：每个总控都看同一个叫停开关；派活的进程等它们都停下了才清开关。
- 换版本排队、合并、累计上限的共用预留，在 kernel/version_flow.py 和 kernel/supervisor.py。
"""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import time
from pathlib import Path

from kernel import limits, version_flow, workflow_host
from kernel.records import attempt_text

REPO = Path(__file__).resolve().parent.parent
WORKER_BOOT = ("import sys; sys.path.insert(0, sys.argv[1]); from kernel import parallel; "
               "sys.exit(parallel.worker_main(*sys.argv[2:]))")
POLL_SECONDS = 0.2


# ---------------------------------------------------------------- 一次尝试的总控进程

def worker_main(home: str, attempt_id: str, action: str) -> int:
    """推进一次尝试直到它有结局或停下；工作项的尝试有了结局就照 serve 的做法关掉或标失败。"""
    from kernel.supervisor import Kernel
    k = Kernel(Path(home))
    k.worker = True
    cfg, adapter = k._config()
    a = k._attempt(attempt_id)
    from kernel.supervisor import EXIT_PAUSED, PENDING
    # 派活的进程读到的状态可能已经过时（例如这期间被放弃、被叫停）：以此刻的为准。
    if (action == "start" and a["status"] != "running") or (action == "resume" and a["status"] not in PENDING):
        return EXIT_PAUSED
    if action == "resume":
        a["resumes"] += 1
        k.record.event("attempt_resumed", a["id"], spent_so_far_usd=a["spent_usd"])
    code, text = version_flow.drive(k, a, cfg, adapter)
    if a.get("item"):
        workflow_host.settle_item(k, k._attempt(attempt_id), text)
    return code


def _spawn(k, attempt_id: str, action: str) -> subprocess.Popen:
    log_dir = k.runs_dir / attempt_id
    log_dir.mkdir(parents=True, exist_ok=True)
    seq = len(list(log_dir.glob("worker-*.log"))) + 1
    log = open(log_dir / f"worker-{seq}.log", "w")
    k.record.event("worker_started", attempt_id, action=action)
    with log:
        return subprocess.Popen([sys.executable, "-I", "-c", WORKER_BOOT, str(REPO), str(k.home), attempt_id,
                                 action], stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT)


# ---------------------------------------------------------------- 派活

def serve(k) -> tuple[int, str]:
    from kernel import supervisor as S
    try:
        cfg, _ = k._config()
        gh, dm = workflow_host.channel(k), workflow_host.decision_maker(k)
        k._lock()
        k._preflight(cfg)
    except (limits.ConfigError, S.Refused) as e:
        k.record.event("start_refused", None, request="持续运行", reason=str(e))
        return S.EXIT_REFUSED, str(e)
    k.record.event("serve_started", None, parallel=cfg.parallel_attempts)
    return _pool(k, cfg, gh, dm, resume=[])


def resume(k, cfg, number: int | None) -> tuple[int, str]:
    """续做停在半路的尝试：写了第几次就只续那一次，没写就续所有能续的（同时最多 parallel_attempts 个）。
    调用方已经拿着运行锁。"""
    from kernel import supervisor as S
    try:
        dm = workflow_host.decision_maker(k)
        chosen = [k._pending(number)] if number is not None else \
            [a for a in k._attempts() if a["status"] in S.PENDING]
        if not chosen:
            raise S.Refused("现在没有停在半路的尝试，没有可以续做或放弃的。")
        ready = [a for a in chosen if a["status"] != "waiting" or not dm.open_items(a["id"])]
        if not ready:
            a = chosen[0]
            raise S.Refused(f"第 {a['number']} 次尝试还在等决定方回答 {len(dm.open_items(a['id']))} 项，"
                            "请先用 `sia inbox` 查看并回答，再续做。")
    except (limits.ConfigError, S.Refused) as e:
        return S.EXIT_REFUSED, str(e)
    return _pool(k, cfg, None, dm, resume=[a["id"] for a in ready])


def _pool(k, cfg, gh, dm, resume: list[str]) -> tuple[int, str]:
    """派活直到没有可做的。gh 为 None 时只续做 resume 里的尝试，不拿新的工作项。"""
    from kernel import supervisor as S
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, k._on_signal)
    if not any(a["status"] == "running" for a in k._attempts()):
        k.stop_switch.unlink(missing_ok=True)  # 之前没人接的叫停不作用于这一次
    workers: dict[str, subprocess.Popen] = {}
    touched: list[str] = []
    stopping = False
    while True:
        for attempt_id, proc in list(workers.items()):
            if proc.poll() is not None:
                del workers[attempt_id]
                a = k._attempt(attempt_id)
                if a["status"] == "running" and a.get("supervisor_pid") == os.getpid():
                    # 总控进程还没接手就退出了（例如配置在这期间被改坏）：按叫停收尾，现场保留。
                    k._finish(a, "stopped", "这次尝试的总控进程没能开始，内核按叫停处理；详情见过程记录里的 worker 日志。")
        k._recover()  # 总控进程意外退出的，按叫停收尾
        if k._stop_requested():
            if k._signalled and not k.stop_switch.exists():
                k.stop_switch.parent.mkdir(parents=True, exist_ok=True)
                k.stop_switch.write_text("all")  # Ctrl-C：让每个总控都停下
            stopping = True
        if stopping:
            if not workers:
                k.stop_switch.unlink(missing_ok=True)
                break
            time.sleep(POLL_SECONDS)
            continue
        attempts = k._attempts()
        free = cfg.parallel_attempts - len(workers)
        # 先接着做停下的（决定方答完了的；以及 `sia resume` 点名的）。
        for a in attempts:
            if free <= 0:
                break
            if a["id"] in workers:
                continue
            answered = a["status"] == "waiting" and not dm.open_items(a["id"])
            if a["id"] in resume or (gh is not None and answered):
                if a["id"] in resume:
                    resume.remove(a["id"])
                workers[a["id"]] = _spawn(k, a["id"], "resume")
                touched.append(a["id"])
                free -= 1
        started = False
        if gh is not None and free > 0 and k._total_spent() < cfg.limits.total_usd:
            taken = {a["item"]["number"] for a in attempts if a.get("item")
                     and (a["status"] == "running" or a["status"] in S.PENDING or a["id"] in workers)}
            item = workflow_host.next_item(k, gh, taken)
            if item is not None:
                k.record.event("work_picked", None, issue=item["number"])
                a = k._new_attempt(f"#{item['number']} {item['title']}", cfg, item)
                workers[a["id"]] = _spawn(k, a["id"], "start")
                touched.append(a["id"])
                started = True
        if not workers and not started and not resume:
            break
        time.sleep(POLL_SECONDS if started else POLL_SECONDS * 2)
    return _report(k, dm, touched, serving=gh is not None, stopped=stopping)


def _report(k, dm, touched: list[str], serving: bool, stopped: bool) -> tuple[int, str]:
    from kernel import supervisor as S
    k.record.write_summary(k._attempts())
    mine = [k._attempt(i) for i in dict.fromkeys(touched)]
    pending = [a for a in k._attempts() if a["status"] in S.PENDING]
    done = [a["item"]["number"] for a in mine if a.get("item") and a["status"] == "succeeded"]
    failed = [a["item"]["number"] for a in mine if a.get("item") and a["status"] == "failed"]
    lines = []
    if stopped:
        lines.append("已叫停：所有正在进行的尝试都已停下，现场保留。用 `sia resume` 全部接着做。")
    elif serving:
        lines.append("没有可做的已批准工作了。SIA 停下，等待决定方批准新的工作（`sia approve <编号>`）。")
    if done:
        lines.append("这一轮完成：" + "、".join(f"#{n}" for n in done))
    if failed:
        lines.append("这一轮没做成：" + "、".join(f"#{n}" for n in failed))
    if pending:
        lines.append("停在半路的尝试：" + "、".join(f"第 {a['number']} 次" for a in pending)
                     + "。等决定方的用 `sia inbox` 查看并回答；之后用 `sia resume`（或 `sia resume <第几次>`）接着做，"
                       "也可以用 `sia abandon <第几次>` 放弃。")
    report = "\n".join(lines + [""] + [attempt_text(a) for a in mine]).rstrip()
    if serving and not stopped and not pending:
        dm.report(report)
        k.record.event("idle", None, done=done, failed=failed)
    if stopped or pending:
        return S.EXIT_PAUSED, report
    return (S.EXIT_FAILED if any(a["status"] == "failed" for a in mine) and not serving else S.EXIT_OK), report
