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

import json
import os
import signal
import subprocess
import sys
import time
from decimal import Decimal
from pathlib import Path

from kernel import filelock, kernels, limits, login_check, publish, version_flow, workflow_host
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
    cfg, adapter = k._config()
    a = k._attempt(attempt_id)
    k.record.event("worker_code", attempt_id, kernel=a.get("kernel"), code=str(REPO))
    from kernel.supervisor import EXIT_PAUSED, PENDING
    # 派活的进程读到的状态可能已经过时（例如这期间被放弃、被叫停）：以此刻的为准。
    if (action == "start" and a["status"] != "running") or (action == "resume" and a["status"] not in PENDING):
        return EXIT_PAUSED
    if action == "resume":
        a.pop("stop_kind", None)
        a.pop("stop_total", None)
        a.pop("plan_wait", None)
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
    # 总控进程从这次 Run 开工时记下的那份内核启动（换内核不影响已开工的 Run，#88）。
    code = kernels.code_root(k, k._attempt(attempt_id))
    k.record.event("worker_started", attempt_id, action=action, code=str(code))
    with log:
        return subprocess.Popen([sys.executable, "-I", "-c", WORKER_BOOT, str(code), str(k.home), attempt_id,
                                 action], stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT)


# ---------------------------------------------------------------- 派活

def serve(k, until_idle: bool = False) -> tuple[int, str]:
    """派活。已批准的工作项就是队列：哪个工位空了就接走下一项。队列空了、工位也都空了时，
    常驻等新的批准（`sia stop` 或 Ctrl-C 让它停下）；until_idle 时照旧停下报告（#39）。"""
    from kernel import supervisor as S
    target = kernels.should_reexec(k)
    if target is not None:  # 决定方换过内核：派活进程直接从当前那一份启动（#88）
        kernels.reexec(k, target, "serve_start")
    try:
        cfg, _ = k._config()
        gh, dm = workflow_host.channel(k), workflow_host.decision_maker(k)
        k._lock()
        k._preflight(cfg)
    except (limits.ConfigError, S.Refused) as e:
        k.record.event("start_refused", None, request="持续运行", reason=str(e))
        return S.EXIT_REFUSED, str(e)
    k.record.event("serve_started", None, parallel=cfg.parallel_attempts)
    return _pool(k, cfg, gh, dm, resume=[], resident=not until_idle)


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


def _pool(k, cfg, gh, dm, resume: list[str], resident: bool = False) -> tuple[int, str]:
    """派活直到没有可做的（resident 时不停，等新的批准）。gh 为 None 时只续做 resume 里的尝试，不拿新的工作项。"""
    from kernel import supervisor as S
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, k._on_signal)
    if not any(a["status"] == "running" for a in k._attempts()):
        k.stop_switch.unlink(missing_ok=True)  # 之前没人接的叫停不作用于这一次
    workers: dict[str, subprocess.Popen] = {}
    # 上一个派活进程意外退出时留下、仍在跑的总控进程：接管下来，照样占着工位，做完空出来再补（#39）。
    k._recover()
    adopted = {a["id"]: a["supervisor_pid"] for a in k._attempts() if a["status"] == "running"}
    if adopted:
        k.record.event("workers_adopted", None, attempts=sorted(adopted))
    touched: list[str] = list(adopted)
    stopping = False
    approvals = workflow_host.Items(k.kernel_dir).file
    next_look, seen_approvals, github_error = 0.0, None, ""
    idle_since = 0  # 常驻时：上一次空闲报告之后，touched 从第几项算起；None 表示正空闲着（已报告过）
    config_stamp = _stamp(k.config_file)
    drain_told = login_told = plan_told = False
    while True:
        for attempt_id, proc in list(workers.items()):
            if proc.poll() is not None:
                del workers[attempt_id]
                next_look = 0.0  # 工位空出来了：马上看有没有下一项
        for attempt_id, pid in list(adopted.items()):
            # 等它的总控进程退出才算空出来：尝试记成"已完成"之后它还要收尾工作项（关 issue），
            # 早放手会让同一项被再派一次。
            _reap(pid)  # 换内核重新启动后，之前派出的总控还是这个进程的子进程：退出后要收掉，否则一直像活着
            if not S._pid_alive(pid):
                del adopted[attempt_id]
                next_look = 0.0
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
            if not workers and not adopted:
                k.stop_switch.unlink(missing_ok=True)
                break
            time.sleep(POLL_SECONDS)
            continue
        # 改了内核配置（工位、并行数、上限）：派新 Run 前重读，已在跑的 Run 不受影响（#88）。
        stamp_now = _stamp(k.config_file)
        if stamp_now != config_stamp:
            config_stamp = stamp_now
            try:
                cfg, _ = k._config()
            except limits.ConfigError as e:
                k.record.event("config_reload_failed", None, reason=str(e)[:300])
                dm.report(f"内核配置改坏了，派活进程继续按改之前的配置派活：{e}")
            else:
                k.record.event("config_reloaded", None, parallel=cfg.parallel_attempts)
        # 换内核（#88）：排空时不派新的；排空到底就换上；当前那份和自己不同就换成它（正在跑的工位由新进程接管）。
        if gh is not None:  # 只在派新活的 serve 里换；`sia resume` 只续做点名的那几次
            if kernels.draining(k):
                if not workers and not adopted and kernels.apply_pending(k):
                    drain_told = False
                elif not drain_told:
                    drain_told = True
                    k.record.event("kernel_draining", None, running=sorted([*workers, *adopted]))
            target = kernels.should_reexec(k)
            if target is not None and all(_taken_over(k, i, p) for i, p in workers.items()):
                kernels.reexec(k, target, "rolling")
        if gh is not None and kernels.draining(k):
            time.sleep(POLL_SECONDS * 2)
            continue
        attempts = k._attempts()
        free = cfg.parallel_attempts - len(workers) - len(adopted)
        # 先接着做停下的（决定方答完了的；以及 `sia resume` 点名的）。
        for a in attempts:
            if free <= 0:
                break
            if a["id"] in workers or a["id"] in adopted:
                continue
            answered = a["status"] == "waiting" and not dm.open_items(a["id"])
            if a["id"] in resume or (gh is not None and answered):
                if a["id"] in resume:
                    resume.remove(a["id"])
                workers[a["id"]] = _spawn(k, a["id"], "resume")
                touched.append(a["id"])
                free -= 1
        started = False
        stamp = approvals.stat().st_mtime_ns if approvals.exists() else None
        if stamp != seen_approvals:  # 决定方在运行期间批准了新的工作项（#39）
            seen_approvals, next_look = stamp, 0.0
        look = time.monotonic() >= next_look
        if look:
            publish.flush(k)  # 之前连不上 GitHub 没发出去的，常驻时定时补发
        login_ok = True
        if gh is not None and free > 0 and look:
            # 派新 Run 前的登录自检（#22）：登录坏了就不派，告诉决定方一次；修好了把因登录停下的接着做。
            login_ok, why, restored = login_check.gate(k, k._config()[1])
            if not login_ok and not login_told:
                login_told = True
                dm.report(why)
            if login_ok:
                login_told = False
            if restored:
                dm.report("智能体的登录恢复了，SIA 接着派活；因登录停下的工作自动接着做。")
            if login_ok:  # 因登录停下的 Run：登录好了就接着做（同一次、同一会话）
                for a in k._attempts():
                    if a["status"] == "stopped" and a.get("stop_kind") == "login" and free > 0 \
                            and a["id"] not in workers and a["id"] not in adopted:
                        workers[a["id"]] = _spawn(k, a["id"], "resume")
                        touched.append(a["id"])
                        free -= 1
            if not login_ok:
                next_look = time.monotonic() + login_check.RECHECK_SECONDS
        # 决定方在 SIA 运行中敲的 `sia resume`（交给这里续做），以及卡在累计上限、上限已经放宽的 Run。
        for aid in _resumable(k, cfg, workers, adopted):
            if free <= 0:
                break
            workers[aid] = _spawn(k, aid, "resume")
            touched.append(aid)
            free -= 1
            _take_request(k, aid)
        plan_ok = True
        if gh is not None:
            # 因套餐额度停下等重置的 Run（#38）：到点就接着做（同一次、同一会话）。
            for a in k._attempts():
                wait = a.get("plan_wait") or {}
                if free > 0 and a["status"] == "stopped" and a.get("stop_kind") == "plan" \
                        and wait.get("until", 0) <= time.time() and a["id"] not in workers and a["id"] not in adopted:
                    workers[a["id"]] = _spawn(k, a["id"], "resume")
                    touched.append(a["id"])
                    free -= 1
            # 这个工位能用的程序全都到了套餐上限：先不派新活（派了也只会马上停下），告诉决定方一次。
            blocked = _plan_blocked(k, cfg)
            plan_ok = not blocked
            if blocked and not plan_told:
                plan_told = True
                dm.report("SIA 暂停派新活：" + blocked + "正在做的照常做；额度重置后自动接着派。")
                k.record.event("dispatch_paused_for_plan", None, reason=blocked)
            if not blocked:
                plan_told = False
        if gh is not None and free > 0 and look and login_ok and plan_ok \
                and k._total_spent() < cfg.limits.total_usd:
            taken = {a["item"]["number"] for a in attempts if a.get("item")
                     and (a["status"] == "running" or a["status"] in S.PENDING
                          or a["id"] in workers or a["id"] in adopted)}
            try:
                item = workflow_host.next_item(k, gh, taken)
            except limits.ConfigError as e:
                # 重试几次仍连不上 GitHub（#39）：正在做的照常做完，过一会儿再试；一个都没在做时才停下。
                if not workers and not adopted:
                    github_error = workflow_host.github_down(k, e)
                    break
                if not github_error:
                    k.record.event("github_unavailable", None, error=str(e)[:300])
                github_error = str(e)
                next_look = time.monotonic() + GITHUB_RETRY_SECONDS
                item = None
            else:
                github_error = ""
                next_look = time.monotonic() + ITEM_POLL_SECONDS
            if item is not None:
                k.record.event("work_picked", None, issue=item["number"])
                a = k._new_attempt(f"#{item['number']} {item['title']}", cfg, item)
                kernels.stamp(k, a)
                workers[a["id"]] = _spawn(k, a["id"], "start")
                touched.append(a["id"])
                started = True
                next_look = 0.0  # 可能还有空工位：接着看下一项
        if started or workers or adopted:
            if idle_since is None:
                idle_since = len(touched) - (1 if started else 0)
        if not workers and not adopted and not started and not resume:
            if not resident:
                break
            if idle_since is not None:  # 刚空下来：报告一次，之后安静地等，不重复刷
                _idle_report(k, dm, touched[idle_since:])
                idle_since = None
        time.sleep(POLL_SECONDS if started else POLL_SECONDS * 2)
    if github_error and not workers and not adopted and not stopping:
        code, text = _report(k, dm, touched, serving=False, stopped=False)
        return S.EXIT_PAUSED, (github_error + "\n" + text).rstrip()
    return _report(k, dm, touched, serving=gh is not None, stopped=stopping)


def _requests_file(k) -> Path:
    return k.kernel_dir / "state" / "resume-requests.json"


def _requests(k) -> list[str]:
    try:
        data = json.loads(_requests_file(k).read_text())
    except (OSError, ValueError):
        return []
    return [x for x in data if isinstance(x, str)] if isinstance(data, list) else []


def _take_request(k, attempt_id: str) -> None:
    f = _requests_file(k)
    with filelock.hold(f.with_suffix(".lock")):
        left = [x for x in _requests(k) if x != attempt_id]
        filelock.replace_text(f, json.dumps(left))


def request_resume(k, number: int | None) -> tuple[int, str]:
    """SIA 正在运行时的 `sia resume [第几次]`：不另起一摊，把要续做的 Run 交给正在运行的派活进程（占一个工位）。"""
    from kernel import supervisor as S
    try:
        chosen = [k._pending(number)] if number is not None else \
            [a for a in k._attempts() if a["status"] in S.PENDING]
        if not chosen:
            raise S.Refused("现在没有停在半路的尝试，没有可以续做的。")
        dm = workflow_host.decision_maker(k)
        ready = [a for a in chosen if a["status"] != "waiting" or not dm.open_items(a["id"])]
        if not ready:
            a = chosen[0]
            raise S.Refused(f"第 {a['number']} 次尝试还在等决定方回答 {len(dm.open_items(a['id']))} 项，"
                            "请先用 `sia inbox` 查看并回答，再续做。")
    except (limits.ConfigError, S.Refused) as e:
        return S.EXIT_REFUSED, str(e)
    f = _requests_file(k)
    f.parent.mkdir(parents=True, exist_ok=True)
    with filelock.hold(f.with_suffix(".lock")):
        have = _requests(k)
        filelock.replace_text(f, json.dumps(have + [a["id"] for a in ready if a["id"] not in have]))
    for a in ready:
        k.record.event("resume_requested", a["id"])
    names = "、".join(f"第 {a['number']} 次" for a in ready)
    return S.EXIT_OK, (f"SIA 正在运行：{names}尝试已交给它续做（仍算同一次，占一个工位；工位都忙时排在前面，"
                       "空出来就接）。用 `sia status` 看进度。")


def _resumable(k, cfg, workers: dict, adopted: dict) -> list[str]:
    """现在该由派活进程接着做的 Run：决定方要求续做的（按要求的先后），卡在累计上限、上限已经放宽的。"""
    from kernel import supervisor as S
    attempts = {a["id"]: a for a in k._attempts()}
    out = [aid for aid in _requests(k) if aid in attempts and attempts[aid]["status"] in S.PENDING]
    for aid in _requests(k):  # 已经不用续做的（做完、放弃了）从请求里拿掉
        if aid not in out:
            _take_request(k, aid)
    try:
        total = limits.load(k.config_file).limits.total_usd
    except limits.ConfigError:
        total = cfg.limits.total_usd
    if k._total_spent() < total:  # 只接停下之后上限确实调高了的，免得反复续做、反复停
        out += [a["id"] for a in attempts.values() if a["status"] == "limit_reached"
                and a.get("stop_kind") == "total" and total > Decimal(a.get("stop_total", "0"))
                and a["id"] not in out]
    return [aid for aid in out if aid not in workers and aid not in adopted]


def _plan_blocked(k, cfg) -> str:
    """配置里用到的每一家都到了套餐上限（#38）：返回大白话原因；还有一家能用就返回空串。"""
    from kernel import agents, plan_usage
    try:
        team = agents.from_config(cfg.agent)
    except limits.ConfigError:
        return ""
    programs = {plan_usage.program_of(slot[r]) for slot in team.slots for r in agents.ROLES}
    limits_ = cfg.plan_limits or plan_usage.load_limits({})
    reasons = []
    for p in sorted(programs):
        why, _ = plan_usage.window_block(k.kernel_dir, p, limits_[p])
        if not why:
            return ""
        reasons.append(why)
    return "".join(reasons)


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
    return proc.poll() is not None or k._attempt(attempt_id).get("supervisor_pid") == proc.pid


def _idle_report(k, dm, touched: list[str]) -> None:
    mine = [k._attempt(i) for i in dict.fromkeys(touched)]
    done = [a["item"]["number"] for a in mine if a.get("item") and a["status"] == "succeeded"]
    failed = [a["item"]["number"] for a in mine if a.get("item") and a["status"] == "failed"]
    lines = ["队列空了，工位也都空着。SIA 留着等新的工作：用 `sia approve <编号>` 批准，空工位马上接走。"]
    if done:
        lines.append("上次空闲以来完成：" + "、".join(f"#{n}" for n in done))
    if failed:
        lines.append("上次空闲以来没做成：" + "、".join(f"#{n}" for n in failed))
    dm.report("\n".join(lines))
    k.record.event("idle_waiting", None, done=done, failed=failed)


def _report(k, dm, touched: list[str], serving: bool, stopped: bool) -> tuple[int, str]:
    from kernel import supervisor as S
    k.record.write_summary(k._attempts())
    mine = [k._attempt(i) for i in dict.fromkeys(touched)]
    pending = [a for a in k._attempts() if a["status"] in S.PENDING]
    done = [a["item"]["number"] for a in mine if a.get("item") and a["status"] == "succeeded"]
    failed = [a["item"]["number"] for a in mine if a.get("item") and a["status"] == "failed"]
    lines = []
    if stopped and pending:
        lines.append("已叫停：所有正在进行的尝试都已停下，现场保留。用 `sia resume` 全部接着做。")
    elif stopped:
        lines.append("已叫停：SIA 停下了，没有停在半路的尝试。")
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
    if pending:
        return S.EXIT_PAUSED, report
    return (S.EXIT_FAILED if any(a["status"] == "failed" for a in mine) and not serving else S.EXIT_OK), report
