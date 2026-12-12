"""总控（受保护的内核）：带着资源上限、叫停开关和单次超时跑完一次尝试。

一次尝试的循环：
1. 问编排方案（SIA 可改部分，在沙箱里单独运行）"下一步让谁做什么"；
2. 内核算出剩余额度 = min(本次尝试剩余, 累计剩余)，作为单次预算交给智能体适配；
3. 在沙箱里启动智能体，边等边看：叫停开关、时长上限、单次超时，任一触发就结束它的
   整个进程组；
4. 读出花费，记账，写交付记录；超支、报错、超时、叫停都在这里收尾。

内核与 SIA 可改部分之间的边界就是第 1 步的这道进程边界：编排方案只能经标准输入/输出
收发一段 JSON，拿不到内核的任何对象，也写不到内核存储。
协议（任务单 #14 扩充，详见 kernel/workflow_host.py）：
  输入  {"mode": "work", "request": 改进需求, "item": 工作项, "history": [{"role", "ok", "output", ...}, ...]}
  输出  {"next": {"role": "implementer"|"reviewer", "prompt": "...", "step": "..."}}
     或 {"kernel": {"op": ..., ...}}（内核操作：审查副本、提交批准、GitHub 通道）
     或 {"done": {"ok": true|false, "summary": "..."}}
提问通道、锁定核对、审查副本、持续运行（`sia serve`）都在 kernel/workflow_host.py。

主目录布局（<home>）：
  kernel/config.json         用户本人填写的内核配置（含三项资源上限）
  kernel/records/            交付记录（只有内核写）
  kernel/state/attempts/     每次尝试的状态
  kernel/state/stop          叫停开关
  kernel/runs/<尝试>/         过程记录：这次尝试里每次运行（智能体和编排方案）的完整原始输出，
                             按先后编号（stream-json，含工具调用；Claude Code 输出思考时也在内），长期保留
  kernel/channel/            与决定方的往来（kernel/decision.py）
  work/<尝试>/impl|review     现场：本次尝试的实现区与把关区
  run/<尝试>/<序号>-<角色>    每次启动时内核新建的实例状态目录
"""

from __future__ import annotations

import fcntl
import os
import signal
import time
from decimal import Decimal
from pathlib import Path

from kernel import agents, claude_login, config, login_check, desks, gates, launcher, limits, publish, seats, version_flow, workflow_host, plan_usage
from kernel import keeper, picking, resuming, runs, sandbox_run, survivors
from kernel.records import now as records_now
from kernel.records import Record, attempt_text, duration, summary_text

STOP_ACK_SECONDS = 8  # 叫停命令等总控确认的时间；加上结束进程的宽限，总共不超过 10 秒

# 派活进程收到 SIGTERM 时写进叫停开关的内容（别的叫停写 Run 编号或 "all"）：这样停下的 Run 记成 stop_kind "service"（ADR-0033）。
SERVICE_STOP = "SIGTERM"


class Kernel:
    def __init__(self, home: Path) -> None:
        self.home = Path(os.path.realpath(home))
        self.kernel_dir = self.home / "kernel"
        self.config = config.Config(self.kernel_dir)
        self.state_dir = runs.state_dir(self.kernel_dir)
        self.stop_switch = self.kernel_dir / "state" / "stop"
        self.runs_dir = self.kernel_dir / "runs"
        self.record = Record(self.kernel_dir)
        self.runs = runs.RunStore(self)
        self._signalled = False
        # 并行时每次尝试由一个单独的总控进程推进（kernel/parallel.py，ADR-0016）。这样的进程不清叫停开关：
        # 叫停一次要停下全部，开关由派活的进程在所有尝试都停下之后再清。
        self.worker = False

    def _clear_stop(self) -> None:
        if not self.worker:
            self.stop_switch.unlink(missing_ok=True)

    def _kill_run(self, a: dict) -> None:
        sandbox_run.kill_group(a.get("agent_pgid"), signal.SIGKILL)
        if a.get("workspace"):
            self._clear(a, Path(a["workspace"]))

    def _clear(self, a: dict, attempt_dir: Path) -> None:
        """结束这个现场的实例留下的进程（另起了会话、进程组管不到的）。清不掉的，这次 Run 就不能成：现场还有谁在写说不准。"""
        killed, left = survivors.clear(attempt_dir)
        if killed:
            self.record.event("survivors_killed", a["id"], killed=killed, left=left)
        if left:
            a["survivors_left"] = f"有 {left} 个智能体留下的进程结束不掉，它们还可能在改实现区，这次 Run 按失败收尾。"

    @property
    def keychain(self) -> bool:
        """实例要不要读钥匙串：内核存着 Claude Code 的专用长期登录时不要（#22）。Linux 上没有钥匙串。"""
        if launcher.SYSTEM == "linux":
            return False
        return not claude_login.has_token(self.kernel_dir)

    @property
    def sandbox_read(self) -> tuple[Path, ...]:
        """内核配置 sandbox_read：Linux 的实例另外读得到的目录（launcher.checked_read）。macOS 上不用。"""
        if launcher.SYSTEM != "linux":
            return ()
        return launcher.checked_read(self.config.raw().get("sandbox_read"), self.home)

    @property
    def codex_login_dir(self) -> Path:
        """SIA 专用的 Codex 登录（ADR-0017）：在主目录下、内核存储之外，Codex 实例能读写其中的登录文件。"""
        return Path(os.path.realpath(self.home / "codex-login"))

    # ---------------------------------------------------------------- 两种智能体程序（#95）

    def _programs(self, a: dict, team) -> None:
        """新尝试第一次调用智能体前，定下它的工位和每个角色用的程序。"""
        if "programs" in a:
            return
        busy = {o["slot"] for o in self.runs.all() if o["id"] != a["id"] and runs.is_running(o)
                and "slot" in o}
        notes = team.assign(a, busy, gates.paused_programs(self))
        self.runs.save(a)
        self.record.event("programs_assigned", a["id"], slot=a["slot"], programs=a["programs"], notes=notes)

    def _total_spent(self) -> Decimal:
        return sum((Decimal(a["spent_usd"]) for a in self.runs.all()), Decimal("0"))

    # ------------------------------------------------------------ 命令

    def _lock(self, busy: str = "SIA 没有开始：已经有一次尝试在进行。") -> None:
        """同一时刻只能有一个命令改 SIA 的状态（跑尝试、批准、回答）；锁随进程退出自动释放。"""
        self.kernel_dir.mkdir(parents=True, exist_ok=True)
        self._lock_file = open(self.kernel_dir / "supervisor.lock", "w")
        try:
            fcntl.flock(self._lock_file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise runs.Refused(busy) from None

    def run(self, request: str) -> tuple[int, str]:
        try:
            cfg, adapter = self.config.startable(self)
            self._lock()
            self._preflight(cfg)
        except (limits.ConfigError, runs.Refused) as e:
            self.record.event("start_refused", None, request=request, reason=str(e))
            return runs.EXIT_REFUSED, str(e)
        return self._start(request, cfg, adapter)

    def serve(self, until_idle: bool = False) -> tuple[int, str]:
        """持续运行：按依赖关系一项接一项做决定方批准的工作，没有可做的就停下报告（任务单 #14）。"""
        try:
            parallel = self.config.checked().parallel_attempts
        except limits.ConfigError:
            parallel = 1  # 配置有问题时照旧走下面，由它用大白话拒绝
        if parallel > 1:
            from kernel import parallel as pool
            return pool.serve(self, until_idle)
        return workflow_host.serve(self)

    def approve(self, numbers: list) -> tuple[int, str]:
        """决定方批准并锁定工作项。SIA 运行期间也可以批准（任务单 #39）：锁定记录的读改写自带文件锁，
        不会和正在运行的 serve 互相覆盖；serve 下一次取工作项时就能拿到，空出来的工位随即补上。"""
        try:
            ok, text = workflow_host.approve(self, numbers)
        except (limits.ConfigError, runs.Refused) as e:
            return runs.EXIT_REFUSED, str(e)
        return (runs.EXIT_OK if ok else runs.EXIT_REFUSED), text

    def inbox(self) -> tuple[int, str]:
        """决定方的待办：所有等着回答或批准的事项。"""
        try:
            text = workflow_host.decision_maker(self).inbox_text()
        except limits.ConfigError as e:
            return runs.EXIT_REFUSED, str(e)
        held = keeper.inbox_text(self)  # 看护 Agent 上交、还没看的事（ADR-0026）
        return runs.EXIT_OK, text + ("\n\n" + held if held else "")

    def triage(self) -> tuple[int, str]:
        """决定方的 `sia triage`：分诊 Agent 和你的累计一致率、分歧清单（ADR-0022）。"""
        try:
            dm = workflow_host.decision_maker(self)
        except limits.ConfigError as e:
            return runs.EXIT_REFUSED, str(e)
        if not hasattr(dm, "stats_text"):
            return runs.EXIT_OK, ("分诊 Agent 现在没开（内核配置 decision_maker.triage 是 \"off\"）。"
                             "开 \"shadow\" 让它只给建议，开 \"on\" 让它的决定直接生效。")
        return runs.EXIT_OK, dm.stats_text()

    def project(self, action: str, name: str | None, repo: str | None, check: str, branch: str) -> tuple[int, str]:
        """决定方的 `sia project add <名字> <所有者/仓库> --check "<命令>"` / `sia project list`（ADR-0025）。"""
        from kernel import projects
        if action == "list":
            return runs.EXIT_OK, projects.list_text(self)
        if action == "queue":
            if not name or repo not in ("own", desks.SIA):
                return runs.EXIT_REFUSED, "没有改：要写 `sia project queue <名字> own`（单提在项目自己的仓库）或 `… sia`（提在 SIA 的仓库）。"
            ok, text = projects.set_queue(self, name, repo)
            return (runs.EXIT_OK if ok else runs.EXIT_REFUSED), text
        if action == "goal":
            if not (name and (repo or "").strip()):
                return runs.EXIT_REFUSED, "没有改：要写 `sia project goal <名字> \"这个项目要做成什么样\"`。"
            ok, text = projects.set_goal(self, name, repo)
            return (runs.EXIT_OK if ok else runs.EXIT_REFUSED), text
        if action == "line":
            if not name:
                return runs.EXIT_REFUSED, "没有改：要写 `sia project line <名字> <Line>`（不写 Line 就回到主目录默认的）。"
            ok, text = projects.set_line(self, name, repo)
            return (runs.EXIT_OK if ok else runs.EXIT_REFUSED), text
        if not (name and repo and check.strip()):
            return runs.EXIT_REFUSED, "没有登记：要写 `sia project add <名字> <所有者/仓库> --check \"<命令>\"`。"
        ok, text = projects.add(self, name, repo, check, branch or "main")
        return (runs.EXIT_OK if ok else runs.EXIT_REFUSED), text

    def onboard(self, target: str | None, **how) -> tuple[int, str]:
        """决定方的 `sia project onboard <所有者/仓库 或 目录>`：一条命令把一个项目接上 SIA（kernel/onboard.py）。"""
        from kernel import onboard
        return onboard.command(self, target, **how)

    def line(self, action: str, name: str | None) -> tuple[int, str]:
        """决定方的 `sia line install <目录> / list / back <名字>`（ADR-0030）。"""
        from kernel import projects
        if action == "list":
            return runs.EXIT_OK, projects.lines_text(self)
        if not name:
            return runs.EXIT_REFUSED, "没有改：要写 `sia line install <目录>` 或 `sia line back <名字>`。"
        ok, text = projects.install_line(self, name) if action == "install" else projects.line_back(self, name)
        return (runs.EXIT_OK if ok else runs.EXIT_REFUSED), text

    def order(self, action: str, project: str | None, title: str, body_file: str | None) -> tuple[int, str]:
        """决定方的 `sia order add / list`：本地队列（github.kind 是 local）开单、看单。开出来的没有批准（ADR-0030）。"""
        from kernel import projects
        raw = self.config.raw()
        if (raw.get("github") or {}).get("kind") != "local":
            return runs.EXIT_REFUSED, "这个 SIA 的单在 GitHub 上，请去那里开、去那里看；`sia order` 只给本地队列用。"
        try:
            if action == "list":
                lines = [f"{d.show(i['number'])}　{'开着' if i['state'] == 'open' else '关了'}　"
                         f"{'已批准　' if (d.items.load().get(str(i['number'])) or {}).get('approved') else ''}{i['title']}"
                         for d in desks.every(self) for i in d.gh.list_issues()]
                return runs.EXIT_OK, "\n".join(lines) or "还没有单。"
            p = projects.registered(self).get(project) if project else None
            if project and p is None:
                raise runs.Refused(f"没有开单：项目 {project} 没有登记（先 `sia project add`）。")
            if not (title or "").strip() or not body_file:
                raise runs.Refused("没有开单：要写 `sia order add --title \"标题\" --body-file 文件`。")
            try:
                body = Path(body_file).read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError) as e:
                raise runs.Refused(f"没有开单：正文文件读不了（{e}）。") from None
            desk = desks.named(self, project) if p and p.own_queue else desks.sia(self)
            labels = (f"{projects.LABEL_PREFIX}{project}",) if p and not p.own_queue else ()
            n = desk.gh.create_issue(title.strip(), body, labels=labels)
        except (limits.ConfigError, runs.Refused) as e:
            return runs.EXIT_REFUSED, str(e)
        self.record.event("order_opened", None, **desk.ref(n))
        return runs.EXIT_OK, f"开好了：{desk.show(n)}。还没有批准，批准写 `sia approve {desk.show(n).lstrip('#')}`。"

    def triage_note(self, number: int, agree: bool, text: str) -> tuple[int, str]:
        """决定方的 `sia triage-note <编号> agree|disagree "原因"`：更正某一件的对照结果，统计以更正为准。"""
        text = (text or "").strip()
        try:
            dm = workflow_host.decision_maker(self)
            if not hasattr(dm, "correct"):
                raise runs.Refused("分诊 Agent 现在没开，没有对照结果可更正。")
            if not text:
                raise runs.Refused("没有更正：请写上原因。")
            dm.correct(number, agree, text)
        except (limits.ConfigError, runs.Refused) as e:
            return runs.EXIT_REFUSED, str(e)
        self.record.event("triage_corrected", None, number=number, agree=agree, note=text)
        return runs.EXIT_OK, f"已把分诊第 {number} 件改记为{'一致' if agree else '不一致'}（`sia triage` 里标着更正过）。"

    def overrule(self, number: int | str, text: str) -> tuple[int, str]:
        """决定方的 `sia overrule <编号> "原因"`：改判分诊 Agent 直接定了的一件（ADR-0022）。
        编号是分诊记录的；项目自己队列的单也可以写 console#3，指它最近直接定了、还没改判的那一件。
        它批准的：撤下批准、去掉 ready-for-agent；它不批的：批准并锁定。都在单上留言。"""
        from kernel import triage
        text = (text or "").strip()
        try:
            dm = workflow_host.decision_maker(self)
            if not hasattr(dm, "record_for"):
                raise runs.Refused("分诊 Agent 现在没开，没有可以改判的。")
            if not text:
                raise runs.Refused("没有改判：请写上原因（会写成工作项上的评论）。")
            if isinstance(number, str):
                mine = [r for r in dm.records() if r.get("ref") == number
                        and (r.get("final") or {}).get("by") == "triage" and not r.get("overruled")]
                if not mine:
                    raise runs.Refused(f"{number} 没有分诊 Agent 直接定了、还没改判的决定（`sia inbox` 末尾有一览）。")
                number = mine[-1]["number"]
            rec = next((r for r in dm.records() if r["number"] == number), None)
            if rec is None or (rec.get("final") or {}).get("by") != "triage":
                raise runs.Refused(f"没有分诊 Agent 直接定了的第 {number} 件（`sia inbox` 末尾有一览）。")
            if rec.get("overruled"):
                raise runs.Refused(f"第 {number} 件已经改判过了。")
            if rec["kind"] != "approval" or not triage.issue_text(rec):
                raise runs.Refused(f"第 {number} 件是对提问的回答，已经交给实例用了，改判不了；"
                              "要改方向请在那张工作项上另提要求。")
            # 项目的单：认分诊定它的那时候的仓库（和 desks.of_run 一样），登记之后改指到别处也不会动错单。
            desk = desks.Desk(self, name=rec["project"], repo=rec["repo"]) if rec.get("ref") else desks.sia(self)
            n, gh = desk.number(rec), desk.gh
            issue = gh.get_issue(n)
            if rec["final"]["decision"] == "approve":
                desk.items.set_approved(n, False)
                done = f"{desk.show(n)} 的批准已撤下。"
                try:
                    gh.remove_label(n, workflow_host.READY)
                    gh.comment(n, f"决定方改判：撤下分诊 Agent 的批准。原因：{text}")
                except desks.NotPrivate as e:  # 项目仓库这会儿不许写：批准已经撤了，不会派
                    done += f"标签和留言没写上：{e}"
            else:
                if not desk.is_sia and desks.named(self, desk.name).repo.lower() != desk.repo.lower():
                    raise runs.Refused(f"{desk.show(n)} 在 {desk.repo}，项目 {desk.name} 现在的队列不在那里，没有改判。")
                if issue is None or issue["state"] != "open":
                    again = n if desk.is_sia else desk.show(n)
                    raise runs.Refused(f"{desk.show(n)} 已经关掉了：请先在 GitHub 上重开它，再用 `sia approve {again}` 批准。")
                workflow_host.approve_and_lock(desk, n, "决定方改判分诊 Agent 的不批", rec["attempt"], note=text)
                gh.comment(n, f"决定方改判：批准（分诊 Agent 原来不批）。原因：{text}")
                done = f"{desk.show(n)} 已批准并锁定。"
        except (limits.ConfigError, runs.Refused) as e:
            return runs.EXIT_REFUSED, str(e)
        dm.update(number, overruled={"note": text, "at": records_now()})
        self.record.event("triage_overruled", rec["attempt"], number=number, **desk.ref(n), note=text)
        return runs.EXIT_OK, f"已改判第 {number} 件：{done}"

    def reply(self, number: int, kind: str, text: str) -> tuple[int, str]:
        """决定方回答一个问题（kind="answer"），或批准 / 不批准一个请求（"accept" / "reject"）。"""
        try:
            if self.config.checked().parallel_attempts == 1:
                # 并行时不拿运行锁：别的尝试照常在跑，答复只改决定方的待办（自带互斥）。
                self._lock(busy="没有记下：SIA 正在运行。请等它停下再回答。")
            dm = workflow_host.decision_maker(self)
            reply = dm.reply(number, kind, text)
        except (limits.ConfigError, runs.Refused) as e:
            return runs.EXIT_REFUSED, str(e)
        waiting = [a for a in self.runs.all() if runs.is_waiting(a)]
        if len(waiting) > 1:  # 并行时：说的是这一项来自的那一次尝试
            mine = [a for a in waiting if not dm.open_items(a["id"])]
            for a in mine:
                reply += (f"\n第 {a['number']} 次尝试要等的事都答完了。`sia serve` 正在运行的话它会自动接着做；"
                          f"否则用 `sia resume {a['number']}`。")
            return runs.EXIT_OK, reply
        left = dm.open_items(waiting[0]["id"]) if waiting else []
        if waiting and not left:
            reply += f"\n第 {waiting[0]['number']} 次尝试要等的事都答完了。用 `sia resume` 让它接着做。"
        elif left:
            reply += f"\n第 {waiting[0]['number']} 次尝试还在等 {len(left)} 项（`sia inbox` 查看）。"
        return runs.EXIT_OK, reply

    def _preflight(self, cfg: limits.KernelConfig) -> None:
        self.runs.recover()
        for a in self.runs.all():
            if cfg.parallel_attempts > 1:
                # 并行时别的尝试不挡新的（ADR-0016）：等决定方的、停在半路的各占着自己的工作项；
                # 还在跑的（上一个派活进程意外退出留下的）由新的派活进程接管（#39）。
                continue
            if runs.is_running(a):
                raise runs.Refused(f"SIA 没有开始新的尝试：第 {a['number']} 次尝试还在进行。")
            if runs.is_pending(a):
                raise runs.Refused(f"SIA 没有开始新的尝试：第 {a['number']} 次尝试停在半路，"
                              "请先用 `sia resume` 续做，或用 `sia abandon` 放弃。")
        ok, why, _ = login_check.gate(self, self.config.startable(self)[1])  # 开工前的登录自检（#22）
        if not ok:
            raise runs.Refused(why)

    def _start(self, request: str, cfg: limits.KernelConfig, adapter, item: dict | None = None) -> tuple[int, str]:
        return version_flow.drive(self, self.runs.create(request, cfg, item), cfg, adapter)

    def resume(self, number: int | None = None) -> tuple[int, str]:
        try:
            cfg, adapter = self.config.startable(self)
            try:
                self._lock()
            except runs.Refused:
                if cfg.parallel_attempts > 1:  # SIA 正在运行（常驻 serve）：交给它的派活进程续做
                    from kernel import parallel as pool
                    return pool.request_resume(self, number)
                raise
            self.runs.recover()
            if cfg.parallel_attempts > 1:
                from kernel import parallel as pool
                return pool.resume(self, cfg, number)
            a = self.runs.pending(number)

            def asked(run_id: str) -> list[dict]:  # the decision maker is read only for a waiting Run
                return workflow_host.decision_maker(self).open_items(run_id)
            if not runs.ready_to_resume(a, asked):
                raise runs.Refused(f"第 {a['number']} 次尝试还在等决定方回答 {len(asked(a['id']))} 项，"
                                   "请先用 `sia inbox` 查看并回答，再续做。")
        except (limits.ConfigError, runs.Refused) as e:
            return runs.EXIT_REFUSED, str(e)
        self.record.event("resume_requested", a["id"], by="decision_maker")  # 决定方敲的 `sia resume`
        self.runs.resumed(a)
        code, text = version_flow.drive(self, a, cfg, adapter)
        if desks.where(a):  # serve 开始的工作项：做完了就像 serve 一样关掉或标失败
            text += workflow_host.settle_item(self, self.runs.get(a["id"]), text)
        return code, text

    def abandon(self, number: int | None = None) -> tuple[int, str]:
        self.runs.recover()
        try:
            a = self.runs.pending(number, one=True)
        except runs.Refused as e:
            return runs.EXIT_REFUSED, str(e)
        self.record.event("abandon_requested", a["id"])
        was_waiting = runs.is_waiting(a)
        # 先记成放弃，再撤待办：并行时派活的进程看到"待办都答完了"会把它接着做（ADR-0016）。
        publish.closed(self, a, "决定方放弃了这次尝试（`sia abandon`）。")
        self.runs.end_segment(a, runs.Finished.abandoned("决定方选择放弃这次尝试；现场原样保留，没有删除。"))
        if was_waiting:
            try:
                workflow_host.decision_maker(self).withdraw(a["id"])
            except limits.ConfigError:
                pass  # 决定方通道配置坏了也照样放弃；没有通道就没有待办
        return runs.EXIT_OK, attempt_text(a)

    def stop(self) -> tuple[int, str]:
        """叫停正在进行的全部尝试（并行时不止一次，ADR-0016）。"""
        self.runs.recover()
        running = [a for a in self.runs.all() if runs.is_running(a)]
        if not running:
            return self._stop_idle_serve()
        for a in running:
            self.record.event("stop_requested", a["id"])
        self.stop_switch.parent.mkdir(parents=True, exist_ok=True)
        self.stop_switch.write_text(" ".join(a["id"] for a in running))
        deadline = time.monotonic() + STOP_ACK_SECONDS
        while time.monotonic() < deadline:
            running = [self.runs.get(a["id"]) for a in running]
            if all(not runs.is_running(a) for a in running):
                return runs.EXIT_OK, "\n\n".join(attempt_text(a) for a in running)
            time.sleep(sandbox_run.POLL_SECONDS)
        # 总控没有按时回应：内核直接结束智能体进程组，并按叫停收尾。
        for a in running:
            if not runs.is_running(a):
                continue
            self._kill_run(a)
            if runs.pid_alive(a.get("supervisor_pid")) and a.get("supervisor_pid") != a.get("starter_pid"):
                # starter_pid：派活的进程刚建好这次尝试、总控还没接手；它拿着运行锁，不能杀。
                try:
                    os.kill(a["supervisor_pid"], signal.SIGKILL)  # 总控不是进程组组长，只能按进程结束
                except ProcessLookupError:
                    pass
            self.runs.end_segment(a, runs.Paused.stopped("决定方叫停；内核进程没有按时回应，内核直接结束了所有智能体。"))
        self.stop_switch.unlink(missing_ok=True)
        return runs.EXIT_OK, "\n\n".join(attempt_text(self.runs.get(a["id"])) for a in running)

    def _stop_idle_serve(self) -> tuple[int, str]:
        """没有正在进行的尝试时，叫停的是常驻等新工作的派活进程（并行时，#39）。"""
        nothing = "现在没有正在进行的尝试，不需要叫停。"
        try:
            parallel = self.config.checked().parallel_attempts
        except limits.ConfigError:
            return runs.EXIT_REFUSED, nothing
        if parallel <= 1 or not self._run_lock_held():
            return runs.EXIT_REFUSED, nothing
        self.record.event("stop_requested", None)
        self.stop_switch.parent.mkdir(parents=True, exist_ok=True)
        self.stop_switch.write_text("all")
        deadline = time.monotonic() + STOP_ACK_SECONDS
        while time.monotonic() < deadline:
            if not self._run_lock_held():
                return runs.EXIT_OK, "SIA 已停下：等新工作的 `sia serve` 已经退出。"
            time.sleep(sandbox_run.POLL_SECONDS)
        return runs.EXIT_REFUSED, "已经叫停，但等新工作的 `sia serve` 没有按时退出；请在它的终端里按 Ctrl-C。"

    def _run_lock_held(self) -> bool:
        """有别的进程拿着运行锁（例如正在等新工作的 serve）。只看不拿。"""
        f = self.kernel_dir / "supervisor.lock"
        if not f.exists():
            return False
        with open(f, "a") as probe:
            try:
                fcntl.flock(probe, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return True
            fcntl.flock(probe, fcntl.LOCK_UN)
            return False

    def status(self) -> tuple[int, str]:
        self.runs.recover()
        attempts = self.runs.all()
        from kernel import candidate_checks, projects, triage
        queue = "\n".join(x for x in (self._config_text(), self._queue_text(attempts), picking.status_line(self), projects.status_line(self),
                                      triage.status_line(self), resuming.status_line(self),
                                      keeper.status_line(self)) if x)
        if not attempts:
            return runs.EXIT_OK, "\n\n".join(x for x in (
                "还没有任何尝试。", queue, self._gates_text(), candidate_checks.remote_status(self)) if x).strip()
        # 按尝试状态现场写出（不读 summary.md）：旧内核写的摘要里没有"旧算法，偏多"的说明（#35）。
        text = summary_text(attempts)
        plan = plan_usage.status_line(self.kernel_dir)  # 两家套餐现在各用了多少（#38，只给人看）
        head = "\n".join(x for x in (queue, self._gates_text(), *(workflow_host.todo_text(d) for d in desks.every(self)), plan,
                                     candidate_checks.remote_status(self),
                                     agents.token_status(self.kernel_dir, self.config.raw())) if x)
        if head:
            text = text.replace("\n\n", "\n\n" + head + "\n\n", 1)  # 放在开头的总数后面
        unpublished = publish.pending_text(self)
        return runs.EXIT_OK, (text + ("\n\n" + unpublished if unpublished else "")).rstrip()

    def _config_text(self) -> str:
        """内核配置现在是坏的就说一句。"""
        try:
            config.check(self.config.file)
        except limits.ConfigError as e:
            why = str(e).removeprefix("SIA 没有启动：")
            return (f"内核配置现在有错：{why}正在运行的 SIA 沿用改之前的配置；停下之后，改好才能再启动。"
                    "换 Kernel 也在等它改好：改好之前，正在运行的 SIA 不会换成新的 Kernel。")
        return ""

    def _gates_text(self) -> str:
        """派活闸（ADR-0021）现在挡着谁，以及旧配置里已经不用的项。"""
        try:
            cfg = self.config.checked()
        except limits.ConfigError:
            return ""
        return "\n".join(x for x in (gates.status_lines(self, cfg, picking.gate(self)), *cfg.retired) if x)

    def unpause(self) -> tuple[int, str]:
        """决定方的 `sia unpause`：连续没做成而暂停的程序恢复派活（从现在起重新数）。撞限的到时自动恢复，不用它。"""
        try:
            cfg = self.config.checked()
        except limits.ConfigError as e:
            return runs.EXIT_REFUSED, str(e)
        held = sorted(gates.failure_streak(self, cfg.pause_after_failures))
        picking_held = picking.waiting_for_a_person(self)  # 选活停下等人也是一道闸（ADR-0024）
        if not held and not picking_held:
            return runs.EXIT_OK, "没有因为连续没做成而暂停的程序，不用恢复。"
        gates.clear(self, held + ([picking.KIND] if picking_held else []))
        for program in held + ([picking.KIND] if picking_held else []):
            self.record.event("dispatch_unpaused", None, program=program)
        said = []
        if held:
            names = "、".join(agents.plain(p) for p in held)
            said.append(f"{names} 恢复派活了（连续没做成的次数从现在起重新数）。正在运行的 SIA 下一轮就会派。")
        if picking_held:
            said.append("SIA 恢复自己选活了（之前的几轮不再算）。队列空、又有空工位时会再起选活 Run。")
        return runs.EXIT_OK, "\n".join(said)

    def _queue_text(self, attempts: list[dict]) -> str:
        """并行时（#39）：几个工位在忙，已批准、还没有工位接走的工作项排着几项。并行数为 1 时不写。"""
        try:
            cfg = self.config.checked()
        except limits.ConfigError:
            return ""
        parallel = cfg.parallel_attempts
        if parallel <= 1:
            return ""
        busy = sum(1 for a in attempts if runs.is_running(a))
        # 有尝试在做、停着或已经做成的，不算排队（做成的 issue 已关掉，但批准记录还在）。
        desk = desks.sia(self)
        taken = desks.on(desk, [a for a in attempts if runs.unfinished(a) or runs.is_succeeded(a)])
        items = desk.items.load()
        queued, held = [], []
        filed = workflow_host.filed_by(self)
        for n, item in sorted(items.items(), key=lambda kv: int(kv[0])):
            if not item.get("approved") or int(n) in taken:
                continue
            state, src = workflow_host.source_state(self, int(n), item, filed)
            (held if state == "waiting" else queued).append((int(n), src))
        line = f"工位：{busy} 个在忙，共 {parallel} 个。"
        from kernel import projects
        try:
            line += seats.status_line(agents.from_config(cfg.agent), projects.registry(self.config.raw())[0])
        except limits.ConfigError:
            pass
        if queued:
            line += f"排队等工位的已批准工作项 {len(queued)} 项：" + "、".join(f"#{n}" for n, _ in queued) + "。"
        elif not held:
            line += "队列里没有排着的工作项。"
        if held:  # 后续工作项：等提出它的那次 Run 换上再派（#100）
            line += "等来源 Run 换上的：" + "、".join(f"#{n}（等第 {src['number']} 次尝试换上）" for n, src in held) + "。"
        for desk in desks.own_queues(self):  # 项目自己的队列（ADR-0027）
            doing = desks.on(desk, [a for a in attempts if runs.unfinished(a)])
            mine = [desk.show(n) for n, rec in sorted((int(x), r) for x, r in desk.items.load().items())
                    if rec.get("approved") and n not in doing]
            line += f"\n{desk.name} 的队列（{desk.repo}）：" + (f"已批准、排着 {len(mine)} 项：" + "、".join(mine) if mine
                                                             else "没有排着的") + "。"
        return line

    # ------------------------------------------------------------ 跑一次尝试

    def _on_signal(self, signum=None, *_):
        self._signalled = signum or True  # Ctrl-C / 关掉终端 / SIGTERM 与叫停开关效果相同；记下是哪一个（ADR-0033）

    def catch_stop_signals(self) -> None:
        """Stop the way `sia stop` does on Ctrl-C (SIGINT), the terminal closing (SIGHUP) and the system ending the
        process (SIGTERM). Only SIGTERM is not a person (ADR-0033). A SIGHUP that is ignored (`nohup`) stays ignored."""
        for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
            if sig != signal.SIGHUP or signal.getsignal(sig) != signal.SIG_IGN:
                signal.signal(sig, self._on_signal)

    def _stop_requested(self) -> bool:
        return bool(self._signalled) or self.stop_switch.exists()

    def _stopped_by_service(self) -> bool:
        """这次叫停来自 SIGTERM（服务管理器重启、关机），不是人（`sia stop`、Ctrl-C）。派活进程收到 SIGTERM 时
        在叫停开关里写 SERVICE_STOP；总控自己收到的信号优先。"""
        if self._signalled:
            return self._signalled == signal.SIGTERM
        try:
            return self.stop_switch.read_text().strip() == SERVICE_STOP
        except OSError:
            return False

    @staticmethod
    def _time_reason(lim) -> str:
        return (f"到了每次尝试的时长上限（{duration(float(lim.per_attempt_seconds))}），内核已停下所有智能体，"
                "现场保留。")

    # ------------------------------------------------------------ 进程

    gateway: agents.Gateway | None = None  # 最近一次 sandbox_run.run 的模型转发（ADR-0030）；不经转发的是 None


def _next_steps(status: str) -> str:
    if status == "waiting":
        return ("接下来你可以：用 `sia inbox` 看等你回答的事，用 `sia answer`、`sia accept` 或 `sia reject` "
                "逐项回答；都答完后用 `sia resume` 让它接着做（同一会话、同一次尝试）。也可以用 `sia abandon` 放弃。")
    if status in runs.PENDING:
        return ("接下来你可以：用 `sia resume` 接着做（仍算同一次尝试，用量合并计算；如果是上限挡住的，"
                "要先调高上限），或用 `sia abandon` 放弃（现场保留）。")
    return ""
