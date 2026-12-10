"""看护 Agent（受保护的内核，ADR-0026）：内核定时叫起一个实例，替决定方做例行事。

不要和看护程序（guard/，ADR-0023）混：那是装在 Kernel 之外、Kernel 坏了负责退回的小程序，不调用智能体。
这里的看护 Agent 是一个 Claude Code 实例，做的是决定方平时手动做的例行事：

- unpause：一家程序因为连续没做成被暂停派活，看过原因、是一时的毛病，就恢复；
- resume：被内核停在半路、又没有待答问题的 Run，接着做；
- close_issue：已经做完的工作项，关掉；
- approve_order：批准选活提出的 Order（默认只记不做，见下）；
- escalate：拿不准的，写一句话上交给人（进 `sia inbox`）。

分工：实例只提议（写一个 actions.json），每个动作由内核逐条核对后自己执行。核对写死在这里（check），
不看实例怎么说；规矩文字（kernel/keeper_policy.md）也在内核里，SIA 的 Run 改不了自己的看护规矩。
改配置、上限、凭据、Kernel、登记项目、回答开放式问题，这里根本没有对应的动作。
外部项目（ADR-0025）的 Run、工作项、Order 一概不碰：续做、关单、批准都在核对里拒掉。

内核配置（不写就是不开，和以前完全一样）：
    "keeper": {"mode": "off" | "shadow" | "on",          # 默认 off
               "interval_minutes": 30,                   # 两轮之间最少隔多久
               "allow": ["unpause", "resume", "close_issue"],   # on 档下真做哪几类；别的只记不做
               "max_actions_per_round": 5}               # 每轮最多看几条提议，多出来的记成拒绝
approve_order 只有明写进 allow 才真做。shadow 档什么都不做，只记下它会提议什么，`sia keeper report` 里和
决定方后来实际做的对照。

什么时候起一轮：只在并行的 `sia serve` 的派活循环里（kernel/parallel.py）。到了间隔、又有新的事可看
（有程序因连续没做成被暂停、有能续做的 Run、待办里有等批准的 Order），才另开一个内核进程跑一轮
（round_main）。它不是一次 Run：不占工位、不进尝试记录，所以也不可能算进哪家程序的连续失败。
没有事可看、或者要看的事和上一轮一模一样，就不起实例，不花套餐用量。

一轮跑坏了（实例报错、输出读不懂、进程崩了）只记一条、往后退避，连着三轮坏就上交给人；派活循环里
对它的每次调用都包着，不影响派活和别的 Run。

记录：事件 keeper_round（每轮一条：结局、用时、词元）、keeper_action（每条提议一条：executed / refused /
shadow 和原因）。状态在 kernel/state/keeper.json（只有内核写）。
"""

from __future__ import annotations

import json
import os
import re
import shutil
import signal
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path

from kernel import (agents, filelock, gates, kernel_flow, launcher, order_drafts, picking, plan_usage, projects,
                    workflow_host)
from kernel.limits import ConfigError
from kernel.records import STATUS_PLAIN, brief, duration, now

REPO = Path(__file__).resolve().parent.parent
POLICY_FILE = Path(__file__).with_name("keeper_policy.md")
KIND = "keeper"
MARK = "【看护】"
MODES = ("off", "shadow", "on")
ACTIONS = ("unpause", "resume", "close_issue", "approve_order", "escalate")
ALLOWABLE = ("unpause", "resume", "close_issue", "approve_order")
DEFAULT_ALLOW = ("unpause", "resume", "close_issue")
PLAIN = {"unpause": "恢复派活", "resume": "续做", "close_issue": "关单", "approve_order": "批准 Order",
         "escalate": "上交给人"}
MODE_PLAIN = {"shadow": "shadow 档（只记下它会提议什么，什么都不做）", "on": "on 档（它的提议经内核核对后执行）"}
OUTPUT = "actions.json"
# 看护 Agent 只可能批准这些 Line 上的 Order：SIA 自己可改部分的活。Kernel Line 和别的项目的 Line 一律留给人。
ORDER_LINES = ("default",)
CHECK_SECONDS = 2          # 派活循环隔多久细看一次要不要起一轮
MAX_FAILED_ROUNDS = 3      # 连着几轮跑坏就不再对同一批事重试，上交给人
BACKOFF_CAP = 16           # 跑坏后的退避最多是间隔的几倍
STOP_GRACE_SECONDS = 10    # 叫停时等这一轮自己收尾多久，之后直接结束它
OWN_NOTE_SHOWN = 4000     # 选活那一轮自己的说明，给看护 Agent 看多少字
KEEP_ROUNDS = 20           # 留最近几轮的材料目录
RECENT_RUNS = 40
BOOT = ("import sys; sys.path.insert(0, sys.argv[1]); from kernel import keeper; "
        "sys.exit(keeper.round_main(*sys.argv[2:]))")
USED_UP = "看护 Agent 恢复过它一次，之后它还没有做成过一次 Run 就又停了；不能再由看护 Agent 恢复"


# ====================================================================== 配置

@dataclass(frozen=True)
class Settings:
    mode: str = "off"
    interval_minutes: float = 30
    allow: tuple = DEFAULT_ALLOW
    max_actions_per_round: int = 5


def settings(raw: dict) -> tuple[Settings, str]:
    """内核配置里的 keeper。写得不对就当没开，并返回该怎么改（大白话）。"""
    spec = raw.get("keeper") if isinstance(raw, dict) else None
    if spec is None:
        return Settings(), ""
    off, tail = Settings(), "；现在看护 Agent 没有开。"
    if not isinstance(spec, dict):
        return off, "内核配置里的 keeper 要写成一个对象，例如 {\"mode\": \"shadow\"}" + tail
    unknown = sorted(set(spec) - set(Settings.__dataclass_fields__))
    if unknown:
        return off, (f"内核配置里的 keeper 有不认识的项：{'、'.join(unknown)}"
                     f"（认识的有 {'、'.join(Settings.__dataclass_fields__)}）" + tail)
    mode = spec.get("mode", "off")
    if mode not in MODES:
        return off, f"内核配置里的 keeper.mode 写的是 {mode!r}，只能是 \"off\"、\"shadow\" 或 \"on\"" + tail
    minutes = spec.get("interval_minutes", off.interval_minutes)
    if isinstance(minutes, bool) or not isinstance(minutes, (int, float)) or not minutes > 0:
        return off, f"内核配置里的 keeper.interval_minutes 写的是 {minutes!r}，必须是大于 0 的数（分钟）" + tail
    allow = spec.get("allow", list(DEFAULT_ALLOW))
    if not isinstance(allow, list) or any(x not in ALLOWABLE for x in allow):
        return off, (f"内核配置里的 keeper.allow 写的是 {allow!r}，要写成一组动作名，"
                     f"只能从 {'、'.join(ALLOWABLE)} 里选" + tail)
    cap = spec.get("max_actions_per_round", off.max_actions_per_round)
    if isinstance(cap, bool) or not isinstance(cap, int) or cap < 1:
        return off, f"内核配置里的 keeper.max_actions_per_round 写的是 {cap!r}，必须是不小于 1 的整数" + tail
    return Settings(mode, float(minutes), tuple(allow), cap), ""


# ====================================================================== 状态（kernel/state/keeper.json）

def _state_file(k) -> Path:
    return k.kernel_dir / "state" / "keeper.json"


def _load(k) -> dict:
    try:
        data = json.loads(_state_file(k).read_text())
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _update(k, change) -> dict:
    f = _state_file(k)
    f.parent.mkdir(parents=True, exist_ok=True)
    with filelock.hold(f.with_suffix(".lock")):
        st = _load(k)
        change(st)
        filelock.replace_text(f, json.dumps(st, ensure_ascii=False, indent=1))
    return st


def _events(k, kinds: tuple[str, ...]) -> list[dict]:
    f = k.kernel_dir / "records" / "events.jsonl"
    if not f.is_file():
        return []
    marks = tuple(f'"{x}"' for x in kinds)
    out = []
    for line in f.read_text(errors="replace").splitlines():
        if not any(m in line for m in marks):
            continue
        try:
            e = json.loads(line)
        except ValueError:
            continue
        if isinstance(e, dict) and e.get("event") in kinds:
            out.append(e)
    return out


def _dm(k):
    try:
        return workflow_host.decision_maker(k)
    except ConfigError:
        return None


# ====================================================================== 上交给人的事

def escalate(k, text: str, key: str, round_id: str | None, by: str = KIND) -> int | None:
    """记一件要人看的事（进 `sia inbox`）。同一个 key 还没看过的不重复记。返回编号；重复的返回 None。"""
    made: list[int] = []

    def change(st: dict) -> None:
        items = st.setdefault("escalations", [])
        if any(x.get("key") == key and x.get("status") == "open" for x in items):
            return
        n = st.get("next_escalation", 1)
        st["next_escalation"] = n + 1
        items.append({"number": n, "at": now(), "text": text, "key": key, "round": round_id, "by": by,
                      "status": "open"})
        made.append(n)
    _update(k, change)
    if made:
        k.record.event("keeper_escalated", None, number=made[0], round=round_id, by=by, text=brief(text, 500))
    return made[0] if made else None


def open_escalations(k) -> list[dict]:
    return [x for x in _load(k).get("escalations") or [] if isinstance(x, dict) and x.get("status") == "open"]


def inbox_text(k) -> str:
    """`sia inbox` 末尾的一段：看护 Agent（或内核替它）上交、还没看过的事。没有就什么都不写。"""
    items = open_escalations(k)
    if not items:
        return ""
    lines = [f"看护 Agent 上交给你的事（{len(items)} 件，要你看）："]
    for x in items:
        who = "看护 Agent" if x.get("by") == KIND else "内核"
        lines.append(f"【看护 {x['number']}】{x.get('at', '')} {who}：{x['text']}")
    lines.append("看过之后：sia keeper read <编号>（或 sia keeper read all）")
    return "\n".join(lines)


def mark_read(k, which: str) -> tuple[int, str]:
    done: list[int] = []

    def change(st: dict) -> None:
        for x in st.get("escalations") or []:
            if x.get("status") == "open" and (which == "all" or str(x.get("number")) == which):
                x.update(status="read", read_at=now())
                done.append(x["number"])
    if which != "all" and not which.isdigit():
        return 2, "没有记下：请写上交的编号（`sia inbox` 里的【看护 N】），或写 all。"
    _update(k, change)
    if not done:
        return 2, "没有记下：没有这一件还没看的上交（`sia inbox` 查看）。"
    k.record.event("keeper_escalation_read", None, numbers=done)
    return 0, "已记为看过：" + "、".join(f"【看护 {n}】" for n in done)


# ====================================================================== 有没有事可看

@dataclass(frozen=True)
class Look:
    paused: dict        # {程序: 连着没做成的那几次 Run 的序号}
    resumable: tuple    # 能由看护 Agent 续做的 Run
    orders: tuple       # 待办里等批准的 Order（项号）

    @property
    def things(self) -> list[str]:
        """可看的事，一件一个名字。暂停带着那几次 Run 的序号：同一家再停一回是新的一件。"""
        return sorted([f"paused:{p}:{','.join(map(str, n))}" for p, n in self.paused.items()]
                      + [f"resume:{a}" for a in self.resumable] + [f"order:{n}" for n in self.orders])


def _human_stopped(k) -> set[str]:
    """决定方用 `sia stop` 叫停、之后没有再续做过的 Run（看事件的先后，不看原因的文字）。"""
    last: dict[str, str] = {}
    for e in _events(k, ("attempt_started", "attempt_resumed", "stop_requested")):
        if e.get("attempt"):
            last[e["attempt"]] = e["event"]
    return {a for a, kind in last.items() if kind == "stop_requested"}


def _resume_requests(k) -> set[str]:
    try:
        data = json.loads((k.kernel_dir / "state" / "resume-requests.json").read_text())
    except (OSError, ValueError):
        return set()
    return {x for x in data if isinstance(x, str)} if isinstance(data, list) else set()


def resume_problem(a: dict, used, asked: set, human: set, taken) -> str:
    """看护 Agent 为什么不能续做这次 Run（大白话）；能续做返回空串。"""
    if a["status"] == "waiting":
        return "它在等决定方答复；答完了内核自己会接着做" if a["id"] in asked else "要等的都答完了，内核自己会接着做"
    if a["status"] == "limit_reached":
        return "它到了上限，要人先调高上限"
    if a["status"] != "stopped":
        return "它没有停在半路"
    if a.get("project"):
        return "它是外部项目的 Run（ADR-0025），项目的事都留给人"
    if a.get("stop_kind") in ("plan", "login"):
        return "它在等套餐额度或登录恢复，到时内核自己接着做"
    if a["id"] in human:
        return "它是决定方用 `sia stop` 叫停的，由人决定要不要接着做"
    if a["id"] in asked:
        return "它还有没回答的问题"
    if a["id"] in used:
        return "看护 Agent 已经续做过它一次，再停下就归人看"
    if a["id"] in taken:
        return "已经有人要它接着做了"
    return ""


def _facts(k, busy=()) -> dict:
    dm = _dm(k)
    items = dm.open_items() if dm is not None else []
    return {"attempts": k._attempts(), "items": items, "asked": {i.get("attempt") for i in items},
            "human": _human_stopped(k), "taken": set(busy) | _resume_requests(k),
            "used": set(_load(k).get("resumed") or [])}


def look(k, cfg, busy=(), facts: dict | None = None) -> Look:
    f = facts or _facts(k, busy)
    paused = gates.failure_streak(k, cfg.pause_after_failures, f["attempts"])
    resumable = tuple(a["id"] for a in f["attempts"]
                      if not resume_problem(a, f["used"], f["asked"], f["human"], f["taken"]))
    orders = tuple(i["number"] for i in f["items"] if _is_order(i))
    return Look(paused, resumable, orders)


def _is_order(item: dict) -> bool:
    return item.get("kind") == "approval" and item.get("what") == picking.APPROVAL_WHAT


def _adapter_name(cfg) -> str | None:
    """看护 Agent 用哪个程序：内核配置的智能体里属于 Claude 那一家的第一个（测试里是假 Claude）。"""
    try:
        team = agents.from_config(cfg.agent)
    except ConfigError:
        return None
    return next((n for n in team.adapters if plan_usage.program_of(n) == "claude-code"), None)


# ====================================================================== 派活循环里的那一头

def _alive(pid) -> bool:
    if not pid:
        return False
    try:
        os.waitpid(pid, os.WNOHANG)  # 是自己的子进程就顺手收掉，免得退出后一直像活着
    except (ChildProcessError, OSError):
        pass
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _kill_group(pgid) -> None:
    if pgid:
        try:
            os.killpg(pgid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass


class Watch:
    """派活循环手里的看护：每一圈问一次 tick。里面出什么错都不往外抛。"""

    def __init__(self, k) -> None:
        self.k = k
        self.next_check = 0.0
        self.said = ""
        self.asked_to_stop = 0.0
        self.was_busy = False    # 上一圈有 Run 在做
        self.in_flight = False   # 上一圈看到有一轮在跑
        self.pid = None          # 那一轮的进程（退出后要收掉）

    def _guarded(self, fn, *args) -> str:
        try:
            return fn(*args)
        except Exception as e:  # 看护出错不许拖垮派活：记一条（同样的话不重复记），过一会儿再看
            self.next_check = time.monotonic() + 60
            text = f"{e.__class__.__name__}: {brief(str(e), 300)}"
            if text != self.said:
                self.said = text
                try:
                    self.k.record.event("keeper_error", None, error=text)
                except Exception:
                    pass
            return ""

    def tick(self, cfg, busy) -> str:
        """返回 ""（没有看护的事）/ "running"（有一轮在跑）/ "finished"（一轮刚跑完，派活循环该马上再看一遍）。"""
        return self._guarded(self._tick, cfg, busy)

    def wind_down(self) -> str:
        """叫停时：让正在跑的一轮停下。返回 "running" 表示还没停好。"""
        return self._guarded(self._wind_down)

    def _tick(self, cfg, busy) -> str:
        k = self.k
        if self.pid and not _alive(self.pid):
            self.pid = None
        running = _load(k).get("running") if _state_file(k).exists() else None
        if running:
            self.in_flight, self.pid = True, running.get("pid") or self.pid
            if "pid" not in running or _alive(running["pid"]):
                return "running"
            _crashed(k, running)  # 进程没了、却没有收尾（它自己收过尾的话，这里什么都不会改）
        if self.in_flight:
            self.in_flight, self.next_check = False, 0.0
            return "finished"
        raw = workflow_host._raw_config(k)
        if "keeper" not in raw:
            return ""
        s, _ = settings(raw)
        if s.mode == "off":
            return ""
        # 隔几秒才细看一次（要读一遍交付记录）；工位刚全空下来的那一圈一定看：做完就停的 serve 不会漏看。
        just_idle, self.was_busy = self.was_busy and not busy, bool(busy)
        if not just_idle and time.monotonic() < self.next_check:
            return ""
        self.next_check = time.monotonic() + CHECK_SECONDS
        st, at = _load(k), time.time()
        if at < st.get("backoff_until", 0) or at < st.get("last_started", 0) + s.interval_minutes * 60:
            return ""
        if k._stop_requested() or kernels_draining(k):
            return ""
        name = _adapter_name(cfg)
        if name is None or name in k._exhausted_until():
            return ""  # 没有 Claude 这一家，或它正撞着套餐上限：先不看
        seen = look(k, cfg, busy)
        if not set(seen.things) - set(st.get("seen") or []):
            return ""  # 没有事可看，或者每一件上一轮都看过了
        self._start(seen, busy)
        return "running"

    def _start(self, seen: Look, busy) -> None:
        k = self.k
        f = _state_file(k)
        f.parent.mkdir(parents=True, exist_ok=True)
        with filelock.hold(f.with_suffix(".lock")):  # 这一轮的进程要改状态得等这里放手：先记下它，再让它跑
            st = _load(k)
            n = st.get("next", 1)
            round_id = f"k-{n:04d}"
            st.update(next=n + 1, last_started=time.time(),
                      running={"round": round_id, "started": now(), "things": seen.things})
            filelock.replace_text(f, json.dumps(st, ensure_ascii=False, indent=1))
            log_dir = k.runs_dir / KIND / round_id
            log_dir.mkdir(parents=True, exist_ok=True)
            given = json.dumps({"busy": sorted(busy)})
            with open(log_dir / "worker.log", "w") as log:
                proc = subprocess.Popen([sys.executable, "-I", "-c", BOOT, str(REPO), str(k.home), round_id, given],
                                        stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT)
            st["running"]["pid"] = proc.pid
            self.in_flight, self.pid = True, proc.pid
            filelock.replace_text(f, json.dumps(st, ensure_ascii=False, indent=1))

    def _wind_down(self) -> str:
        k = self.k
        running = _load(k).get("running") if _state_file(k).exists() else None
        if not running or not _alive(running.get("pid")):
            if running:
                _crashed(k, running, stopped=True)
            return ""
        if not self.asked_to_stop:
            self.asked_to_stop = time.monotonic()
            os.kill(running["pid"], signal.SIGTERM)  # 它的总控照叫停处理：结束实例，记一条，退出
        elif time.monotonic() - self.asked_to_stop > STOP_GRACE_SECONDS:
            _kill_group(running.get("agent_pgid"))
            try:
                os.kill(running["pid"], signal.SIGKILL)
            except ProcessLookupError:
                pass
        return "running"


def kernels_draining(k) -> bool:
    from kernel import kernels
    return kernels.draining(k)


def _crashed(k, running: dict, stopped: bool = False) -> None:
    """这一轮的进程没了、却没有收尾：结束可能留下的实例，按跑坏（或被叫停）记一条。"""
    _kill_group(running.get("agent_pgid"))
    _end_round(k, running.get("round"), "stopped" if stopped else "failed",
               "这一轮的进程意外退出了（详情见过程记录里的 worker.log）", {})


# ====================================================================== 一轮（单独的内核进程）

def round_main(home: str, round_id: str, given: str = "{}") -> int:
    """跑一轮：递材料 → 起实例 → 读提议 → 逐条核对、执行或只记。出什么错都收在这里，按跑坏记一条。"""
    from kernel.supervisor import Kernel

    class RoundKernel(Kernel):
        """这一轮借用总控的 _run_process（沙箱、叫停、超时都是同一套）。它不是尝试：状态记在看护自己的状态里。"""

        def _save(self, a: dict) -> None:
            if a.get("kind") != KIND:
                return super()._save(a)

            def change(st: dict) -> None:
                if (st.get("running") or {}).get("round") == a["id"]:
                    st["running"]["agent_pgid"] = a.get("agent_pgid")
            _update(self, change)

    k = RoundKernel(Path(home))
    k.worker = True  # 叫停开关由派活进程清，这里只看
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, k._on_signal)
    try:
        info = json.loads(given)
        outcome, why, extra = _round(k, round_id, info if isinstance(info, dict) else {})
    except Exception as e:  # 这一轮里出的任何错都只算这一轮跑坏了
        outcome, why, extra = "failed", f"内核这一头出错了（{e.__class__.__name__}：{brief(str(e), 300)}）", {}
    try:
        _end_round(k, round_id, outcome, why, extra)
    except Exception:
        return 1
    return 0 if outcome == "ok" else 1


def _round(k, round_id: str, given: dict) -> tuple[str, str, dict]:
    raw = workflow_host._raw_config(k)
    s, problem = settings(raw)
    if problem or s.mode == "off":
        return "stopped", "看护 Agent 在这一轮开始前被关掉了", {}
    cfg, _ = k._config()
    team = agents.from_config(cfg.agent)
    name = _adapter_name(cfg)
    if name is None:
        return "failed", "内核配置的智能体里没有 Claude 这一家，看护 Agent 起不来", {}
    adapter = team.adapters[name]
    busy = [x for x in given.get("busy") or [] if isinstance(x, str)]
    facts = _facts(k, busy)
    seen = look(k, cfg, busy, facts)
    extra = {"mode": s.mode, "program": name}

    ws = k.home / "work" / KIND / round_id
    state = k.home / "run" / KIND / round_id / "001-keeper"
    _prune(ws.parent)
    _prune(state.parent.parent)
    shutil.rmtree(ws, ignore_errors=True)
    (ws / "review").mkdir(parents=True)
    write_materials(k, cfg, s, facts, seen, ws / "materials")
    inst = launcher.Instance(launcher.KEEPER, Path(os.path.realpath(ws)), Path(os.path.realpath(state)),
                             agents.INSTANCE_PROGRAM[adapter.name], None, k.keychain)
    launcher.prepare_state(inst, (k.kernel_dir,))
    a = {"id": round_id, "kind": KIND, "agent_pgid": None, "log_dir": str(k.runs_dir / KIND / round_id)}
    started = time.monotonic()
    limit = float(cfg.limits.per_attempt_seconds)  # 每个 Run 的时长、花费上限、单次超时，看护的一轮同样受着
    argv = adapter.argv(inst, prompt(s), cfg.limits.per_attempt_usd, None)
    ending, stdout, code = k._run_process(a, inst, argv, None, cfg.call_timeout_seconds,
                                          lambda: limit - (time.monotonic() - started), agent_login=True)
    result = adapter.parse(stdout, code)
    reading = plan_usage.claude_reading(stdout)
    if reading:
        plan_usage.save(k.kernel_dir, plan_usage.program_of(name), reading)
    extra.update(seconds=round(time.monotonic() - started, 2), tokens=plan_usage.claude_tokens(stdout),
                 session=result.session_id)
    if ending == "stopped":
        return "stopped", "被叫停了", extra
    if ending != "finished":
        return "failed", f"实例没有按时做完（{ending}），内核已结束它", extra
    if not result.ok:
        return "failed", f"实例报错了（它最后说：{brief(result.output, 200)}）", extra
    proposals, problem = read_proposals(ws / "review")
    if proposals is None:
        return "failed", problem, extra
    extra["counts"] = apply(k, cfg, s, round_id, proposals)
    _kernel_escalations(k, cfg, s, round_id)
    return "ok", "", extra


def _end_round(k, round_id: str | None, outcome: str, why: str, extra: dict) -> None:
    """一轮的收尾，只做一次：记事件；更新状态（跑坏了退避，连着坏就上交；跑成了记下看过什么）。"""
    raw = workflow_host._raw_config(k)
    s, _ = settings(raw)
    wrote: list[int] = []

    def change(st: dict) -> None:
        if (st.get("running") or {}).get("round") != round_id:
            return  # 已经收过尾了
        wrote.append(1)
        seen = st["running"].get("things") or []
        st["running"] = None
        st["last"] = {"round": round_id, "at": now(), "outcome": outcome, "why": why,
                      "counts": extra.get("counts") or {}}
        if outcome == "ok":
            st.update(failures=0, backoff_until=0, seen=seen)
        elif outcome == "failed":
            n = st.get("failures", 0) + 1
            st["failures"] = n
            st["backoff_until"] = time.time() + s.interval_minutes * 60 * min(2 ** n, BACKOFF_CAP)
            if n >= MAX_FAILED_ROUNDS:
                st.update(seen=seen, failures=0)  # 这批事不再重试；有新的事再起
                wrote.append(n)
    _update(k, change)
    if not wrote:
        return
    k.record.event("keeper_round", None, round=round_id, outcome=outcome, why=why,
                   **{x: extra[x] for x in ("mode", "program", "seconds", "tokens", "counts", "session")
                      if extra.get(x) is not None})
    if len(wrote) > 1:
        escalate(k, f"看护 Agent 连着 {wrote[1]} 轮没跑成（最近一次：{why}）。这批事它不再看了，请你自己看一眼 "
                    "`sia status`；过程记录在内核存储的 runs/keeper/ 下。", "rounds-failed", round_id, by="kernel")


def _prune(parent: Path) -> None:
    try:
        old = sorted(p for p in parent.iterdir() if p.is_dir() and p.name.startswith("k-"))[:-KEEP_ROUNDS]
    except OSError:
        return
    for p in old:
        shutil.rmtree(p, ignore_errors=True)


def prompt(s: Settings) -> str:
    return f"""{MARK}你是 SIA 的看护 Agent：替决定方看一眼现在有哪些例行事可以办。你只提议，办不办由内核逐条核对后决定。

材料在上一级目录的 materials/ 里（只读，内核递进来的；别的都看不到，也不要去找）：
- policy.md：你的规矩。能提议什么、什么时候该上交给人，以它为准；
- status.md：SIA 现在的状况；
- paused.md：因为连续没做成被暂停派活的程序，和那几次没做成的 Run 各自的原因；
- stopped.md：停在半路的 Run 和原因，哪些你可以提议续做；
- inbox.md：决定方待办里还没处理的每一项（原文）；
- runs.md：最近的 Run 各自的结局、做的是哪张工作项、提过哪些后续单；现在开着的工作项。

把提议写进当前目录的 {OUTPUT}（只写这一个文件）：一个 JSON 数组，每条是
{{"action": 动作, "target": 对象, "reason": 一句大白话的理由, "evidence": 依据}}。
没有该办的就写 []。最多 {s.max_actions_per_round} 条，多出来的内核不看。
写完就结束，最后说一句“写好了”。"""


# ====================================================================== 材料

def write_materials(k, cfg, s: Settings, facts: dict, seen: Look, dest: Path) -> None:
    dest.mkdir(parents=True, exist_ok=True)
    st = _load(k)
    attempts = facts["attempts"]
    by_number = {a["number"]: a for a in attempts}
    by_id = {a["id"]: a for a in attempts}
    installed = {e.get("attempt"): e.get("version") for e in _events(k, ("version_installed",))}
    (dest / "policy.md").write_text(POLICY_FILE.read_text(encoding="utf-8"))

    # 现在的状况：`sia status` 的开头，加最近十来次 Run（全部历史太长，也用不上）。
    head, *runs = k.status()[1].split("\n## 第 ")
    (dest / "status.md").write_text("\n## 第 ".join([head, *runs[-12:]]) + "\n")

    lines = ["# 因为连续没做成被暂停派活的程序", ""]
    for program, numbers in sorted(seen.paused.items()):
        lines += [f"## {program}（{agents.plain(program)}）", "",
                  f"最近 {len(numbers)} 次算数的 Run 全都没做成，内核暂停给它派新活。恢复的动作："
                  f"{{\"action\": \"unpause\", \"target\": \"{program}\"}}。"]
        at = (st.get("unpaused") or {}).get(program)
        if at and not _succeeded_since(k, program, at):
            lines.append(f"注意：{USED_UP}（上次恢复在 {at}）。这一家只能上交给人。")
        lines.append("")
        for n in numbers:
            a = by_number.get(n)
            if a:
                calls = "、".join(f"{c['role']} {c['outcome']}" for c in a.get("calls", [])[-6:]) or "没有调用过"
                lines += [f"- 第 {n} 次 Run（{a['id']}）：{brief(a.get('request', ''), 120)}",
                          f"  没做成的原因：{brief(a.get('reason', ''), 800)}",
                          f"  最后几次调用：{calls}"]
        lines.append("")
    if not seen.paused:
        lines.append("（现在没有。撞套餐上限、登录出问题、选活停下，都不在这里，也不归你恢复。）")
    (dest / "paused.md").write_text("\n".join(lines) + "\n")

    lines = ["# 停在半路的 Run", ""]
    for a in [a for a in attempts if a["status"] in ("stopped", "limit_reached", "waiting")]:
        why_not = resume_problem(a, facts["used"], facts["asked"], facts["human"], facts["taken"])
        can = (f"你可以提议续做：{{\"action\": \"resume\", \"target\": \"{a['id']}\"}}" if not why_not
               else f"不归你续做：{why_not}")
        item = a.get("item")
        lines += [f"- 第 {a['number']} 次 Run（{a['id']}）"
                  + (f"，做工作项 #{item['number']}「{brief(item.get('title', ''), 80)}」" if item else "")
                  + f"：{STATUS_PLAIN.get(a['status'], a['status'])}",
                  f"  停下的原因：{brief(a.get('reason', ''), 600)}",
                  f"  {can}"]
    if len(lines) == 2:
        lines.append("（现在没有。）")
    (dest / "stopped.md").write_text("\n".join(lines) + "\n")

    lines = ["# 决定方待办里还没处理的事（原文）", ""]
    for i in facts["items"]:
        if i.get("kind") == "question":
            lines += [f"## 第 {i['number']} 项：问题（{i.get('context', '')}；Run {i.get('attempt')}）", "",
                      str(i.get("question", "")), "", "这是开放式的问题，只能由人回答；你不能代答。", ""]
            continue
        lines += [f"## 第 {i['number']} 项：请批准——{i.get('what')}（Run {i.get('attempt')}）", "",
                  str(i.get("content", "")), ""]
        if i.get("triage_note"):
            lines += [f"（{i['triage_note']}）", ""]
        note = picking._own_note(by_id.get(i.get("attempt")) or {}) if _is_order(i) else ""
        if note:
            lines += [f"选活那一轮（{i.get('attempt')}）自己的说明：", "", brief(note, OWN_NOTE_SHOWN), ""]
        why_not = ((order_problem(i) or _order_project_problem(k, i)) if _is_order(i)
                   else "它不是选活提出的 Order")
        lines += [(f"内核的筛查：没看出必须由人批准的理由。你可以提议："
                   f"{{\"action\": \"approve_order\", \"target\": {i['number']}}}"
                   + ("" if "approve_order" in s.allow and s.mode == "on" else "（现在只记不做，用来和决定方对照）"))
                  if not why_not else f"内核的筛查：这一项只能由人批准——{why_not}。", ""]
    if not facts["items"]:
        lines.append("（现在没有。）")
    (dest / "inbox.md").write_text("\n".join(lines) + "\n")

    filed: dict[str, list[int]] = {}
    for n, src in workflow_host.filed_by(k).items():
        filed.setdefault(src, []).append(n)
    lines = ["# 最近的 Run（新的在后）", "",
             "关单（close_issue）的依据只能用“换上了新版本”的 Run，而且每一次都要和那张单对得上："
             "它做的就是那张单，或者它做的工作项批准时的标题、正文里写着那张单的编号（#N）。"
             "外部项目的 Run 和工作项都不归你。", ""]
    for a in attempts[-RECENT_RUNS:]:
        item = a.get("item")
        lines.append(f"- 第 {a['number']} 次 Run（{a['id']}）：{_run_outcome(a, installed)}"
                     + (f"；外部项目 {brief(str((a['project'] or {}).get('name', '')), 40)} 的 Run" if a.get("project")
                        else "")
                     + (f"；做的是工作项 #{item['number']}「{brief(item.get('title', ''), 80)}」" if item else
                        "；自己选活" if a.get("kind") == picking.KIND else f"；需求「{brief(a.get('request', ''), 80)}」")
                     + (f"；它提过后续单：{'、'.join(f'#{n}' for n in sorted(filed[a['id']]))}" if a["id"] in filed else ""))
    lines += ["", "# 现在开着的工作项", ""]
    try:
        issues = [i for i in workflow_host.channel(k).list_issues() if i["state"] == "open"]
    except ConfigError as e:
        issues, note = [], f"（读不到：GitHub 暂时连不上，{brief(str(e), 100)}。这一轮不要提议关单。）"
    else:
        note = "（没有。）"
    approvals = workflow_host.Items(k.kernel_dir).load()
    for i in issues[:80]:
        why_not = _issue_problem(i, approvals.get(str(i["number"]), {}), attempts)
        lines.append(f"- #{i['number']} {brief(i['title'], 100)}（标签：{'、'.join(i['labels']) or '无'}）："
                     + ("开着、没批准、没有 Run 在做——确实已经做完、依据对得上时你可以提议关掉" if not why_not
                        else f"不归你关：{why_not}"))
    if not issues:
        lines.append(note)
    (dest / "runs.md").write_text("\n".join(lines) + "\n")


def _run_outcome(a: dict, installed: dict) -> str:
    if a["id"] in installed and a["status"] == "succeeded":
        return f"换上了新版本（第 {installed[a['id']]} 版）"
    if a["status"] == "succeeded":
        return "做完了，但没有换上新版本" if not workflow_host.unfinished(a) else "过了审，还没换上"
    return {"failed": "没做成", "abandoned": "被放弃了", "running": "进行中"}.get(a["status"], "停在半路")


def _succeeded_since(k, program: str, at: str) -> bool:
    """这一家在 at 之后有没有做成过（换上了新版本的）Run。"""
    ended, installed = gates._ended(k)
    by_id = {a["id"]: a for a in k._attempts()}
    return any(e.get("status") == "succeeded" and e.get("attempt") in installed and str(e.get("time", "")) > at
               and ((by_id.get(e.get("attempt")) or {}).get("programs") or {}).get("implementer") == program
               for e in ended)


def _project_of(labels, rec: dict) -> str | None:
    """这张工作项属于哪个外部项目：现在的标签或锁定时记下的，有一处指向项目就算（ADR-0025）。"""
    name = projects.label_of(labels)
    return name if name is not None else (rec.get("lock") or {}).get("project")


def _mentions(text, n: int) -> bool:
    return re.search(rf"(?<![\w#])#{n}(?!\d)", str(text or "")) is not None


def run_did(a: dict, n: int, approvals: dict) -> bool:
    """这次 Run 和 #n 有没有关系：它做的工作项就是 #n，或者它做的工作项锁定时的标题、正文里提到了 #n。"""
    item = a.get("item") or {}
    if item.get("number") == n:
        return True
    lock = (approvals.get(str(item.get("number"))) or {}).get("lock") or {}
    return bool(item) and (_mentions(lock.get("title"), n) or _mentions(lock.get("body"), n))


def _issue_problem(issue: dict, rec: dict, attempts: list[dict], done_here: bool = False) -> str:
    """看护 Agent 为什么不能关这张工作项；能关返回空串。done_here：依据里有一次换上了新版本的 Run 做的就是这一张。"""
    n = issue["number"]
    if issue["state"] != "open":
        return "它已经关了"
    if _project_of(issue.get("labels"), rec) is not None:
        return "它是外部项目的工作项（ADR-0025），项目的事都留给人"
    busy = next((a for a in attempts if (a.get("item") or {}).get("number") == n and workflow_host.unfinished(a)),
                None)
    if busy:
        return f"第 {busy['number']} 次 Run 还在做它（没结束）"
    if rec.get("approved"):
        return "它已经批准、排着队"
    if rec.get("lock") and not done_here:
        return "它锁定过（决定方批准过的内容），由人决定"
    return ""


def order_problem(item: dict) -> str:
    """待办里的这张 Order 为什么只能由人批准；内核没看出理由返回空串。"""
    content = str(item.get("content", ""))
    head, sep, tail = content.partition("## Order 草稿原文\n```json\n")
    order = order_drafts.parse(tail.rsplit("\n```", 1)[0]) if sep else None
    if order is None:
        return "内核读不出这张单的 Order 草稿"
    kinds = order_drafts.sensitive({**order, order_drafts.SOURCE_FIELD: order_drafts.SOURCE})
    if kinds:
        return f"内核按内容判定它涉及：{'、'.join(kinds)}"
    if "内核按内容判定这张单涉及" in head:
        return "建单时内核就判定它必须由人批准"
    line = order.get("line") if isinstance(order.get("line"), dict) else {}
    if line.get("name") not in ORDER_LINES:
        return f"它走的是 {brief(repr(line.get('name')), 40)} 这条 Line（Kernel Line 和别的项目的单都留给人）"
    return ""


# ====================================================================== 读提议、核对、执行

def read_proposals(zone: Path) -> tuple[list | None, str]:
    text = filelock.read_note(zone, OUTPUT)
    if not text:
        return None, f"实例没有写出 {OUTPUT}（或写的不是普通文件）"
    try:
        data = json.loads(text)
    except (ValueError, RecursionError):
        return None, f"实例写的 {OUTPUT} 不是 JSON，读不懂"
    if not isinstance(data, list):
        return None, f"实例写的 {OUTPUT} 不是一个数组"
    return data, ""


def _number(v) -> int | None:
    if isinstance(v, bool):
        return None
    if isinstance(v, int):
        return v if v > 0 else None
    if isinstance(v, str) and v.strip().lstrip("#").isdigit():
        return int(v.strip().lstrip("#")) or None
    return None


def normalize(x) -> tuple[dict | None, str]:
    """一条提议读成固定的样子；读不成返回（None, 大白话原因）。"""
    if not isinstance(x, dict):
        return None, "这一条不是一个对象"
    action = x.get("action")
    if action not in ACTIONS:
        return None, f"不认识的动作 {brief(repr(action), 40)}（只有 {'、'.join(ACTIONS)}）"
    reason = x.get("reason")
    if not isinstance(reason, str) or not reason.strip():
        return None, "没写理由"
    target, ev = x.get("target"), x.get("evidence")
    evidence = [brief(e, 200) for e in (ev if isinstance(ev, list) else [ev] if isinstance(ev, str) else [])
                if isinstance(e, str) and e.strip()][:20]
    if action in ("close_issue", "approve_order"):
        target = _number(target)
    elif action == "resume":
        if isinstance(target, str) and target.strip().startswith("a-"):
            target = target.strip()
        else:
            n = _number(target)
            target = f"a-{n:04d}" if n is not None else None
    if action == "escalate" and not (isinstance(target, str) and target.strip()):
        target = reason
    if target is None or (not isinstance(target, int) and not (isinstance(target, str) and target.strip())):
        return None, "对象（target）没写，或写的不是这类动作要的样子"
    return {"action": action, "target": target if isinstance(target, int) else brief(target, 1000),
            "reason": brief(reason, 500), "evidence": evidence}, ""


def check(k, cfg, p: dict) -> str:
    """内核自己的核对：这条提议为什么不能办（大白话）；能办返回空串。只读，不改任何东西。"""
    action, target = p["action"], p["target"]
    if action == "unpause":
        if target not in gates.failure_streak(k, cfg.pause_after_failures):
            return (f"{target} 现在不是因为连续没做成而暂停的（撞套餐上限、登录出问题、选活停下、人叫停，"
                    "都不归看护 Agent 恢复）")
        at = (_load(k).get("unpaused") or {}).get(target)
        return USED_UP if at and not _succeeded_since(k, target, at) else ""
    if action == "resume":
        f = _facts(k)
        a = next((a for a in f["attempts"] if a["id"] == target), None)
        if a is None:
            return f"没有 {target} 这次 Run"
        return resume_problem(a, f["used"], f["asked"], f["human"], f["taken"])
    if action == "close_issue":
        attempts = k._attempts()
        by_id = {a["id"]: a for a in attempts}
        installed = {e.get("attempt") for e in _events(k, ("version_installed",))}
        if not p["evidence"]:
            return "没有给依据（要写上哪几次 Run 做完了它）"
        try:
            issue = workflow_host.channel(k).get_issue(target)
        except ConfigError as e:
            return f"GitHub 暂时连不上，核对不了 #{target}（{brief(str(e), 100)}）"
        if issue is None:
            return f"没有 #{target} 这张工作项"
        approvals = workflow_host.Items(k.kernel_dir).load()
        good = lambda run: run in by_id and by_id[run]["status"] == "succeeded" and run in installed
        done_here = any(good(run) and (by_id[run].get("item") or {}).get("number") == target for run in p["evidence"])
        problem = _issue_problem(issue, approvals.get(str(target), {}), attempts, done_here)
        if problem:
            return problem
        for run in p["evidence"]:
            if run not in by_id:
                return f"依据里的 {run} 不是内核记录里的 Run"
            if not good(run):
                return f"依据里的 {run} 没有换上新版本"
            if not run_did(by_id[run], target, approvals):
                return (f"依据里的 {run} 和 #{target} 对不上：它做的不是这一张，"
                        f"它做的工作项批准时的标题和正文里也没有提到 #{target}")
        return ""
    if action == "approve_order":
        dm = _dm(k)
        item = next((i for i in (dm.open_items() if dm is not None else []) if i["number"] == target), None)
        if item is None:
            return f"待办里没有还开着的第 {target} 项"
        if not _is_order(item):
            return f"第 {target} 项不是选活提出的 Order（别的批准和所有问题都留给人）"
        return order_problem(item) or _order_project_problem(k, item)
    return ""


def order_issue(item: dict) -> int | None:
    """待办里这张 Order 对应的工作项编号（选活写在第一行开头的 #N）。"""
    m = re.match(r"#(\d+) ", str(item.get("content", "")))
    return int(m.group(1)) if m else None


def _order_project_problem(k, item: dict) -> str:
    """这张 Order 的工作项要是指向外部项目（标签或锁定记录），只能由人批准。要问 GitHub，所以只在核对时做。"""
    n = order_issue(item)
    if n is None:
        return "内核读不出这张单对应的工作项编号"
    try:
        issue = workflow_host.channel(k).get_issue(n)
    except ConfigError as e:
        return f"GitHub 暂时连不上，核对不了 #{n}（{brief(str(e), 100)}）"
    if issue is None:
        return f"没有 #{n} 这张工作项"
    if _project_of(issue.get("labels"), workflow_host.Items(k.kernel_dir).get(n)) is not None:
        return f"#{n} 是外部项目的工作项（ADR-0025），项目的事都留给人"
    return ""


def perform(k, p: dict, round_id: str) -> str:
    """执行一条已经核对过的提议。没做成返回原因，做成返回空串。"""
    action, target, reason = p["action"], p["target"], p["reason"]
    if action == "unpause":
        gates.clear(k, [target])
        _update(k, lambda st: st.setdefault("unpaused", {}).update({target: now()}))
        k.record.event("dispatch_unpaused", None, program=target, by=KIND, round=round_id)
        said = f"看护 Agent 恢复了 {agents.plain(target)} 的派活（连续没做成的次数从现在起重新数）。它的理由：{reason}"
    elif action == "resume":
        from kernel import parallel
        number = next(a["number"] for a in k._attempts() if a["id"] == target)
        code, text = parallel.request_resume(k, number)
        if code != 0:
            return brief(text, 300)
        _update(k, lambda st: st.setdefault("resumed", []).append(target))
        said = f"看护 Agent 让第 {number} 次 Run 接着做了。它的理由：{reason}"
    elif action == "close_issue":
        runs = "、".join(p["evidence"])
        try:
            workflow_host.channel(k).close(target, f"看护 Agent（替决定方做例行事，第 {round_id} 轮）关掉了这张单。"
                                                   f"理由：{reason}\n依据：{runs}（内核核对过：都已换上新版本）。"
                                                   "不同意的话重开这张单就行。")
        except ConfigError as e:
            return f"GitHub 暂时没能关掉它（{brief(str(e), 150)}）"
        said = f"看护 Agent 关掉了 #{target}（依据：{runs}）。它的理由：{reason}"
    elif action == "approve_order":
        dm = _dm(k)
        try:
            dm.reply(target, "accept", f"看护 Agent 代批（第 {round_id} 轮）：{reason}")
        except (ConfigError, AttributeError) as e:
            return brief(str(e), 200)
        said = f"看护 Agent 批准了待办第 {target} 项（选活提出的 Order）。它的理由：{reason}"
    else:
        escalate(k, target, f"agent:{target}", round_id)
        return ""
    dm = _dm(k)
    if dm is not None:
        dm.report(said + "（`sia keeper report` 里有全部记录。）")
    return ""


def apply(k, cfg, s: Settings, round_id: str, proposals: list) -> dict:
    """逐条处理提议，每条记一个 keeper_action 事件。返回各种结局的条数。"""
    counts = {"proposed": len(proposals), "executed": 0, "refused": 0, "shadow": 0}
    for index, raw in enumerate(proposals):
        p, why = normalize(raw)
        if index >= s.max_actions_per_round:
            why = f"超过了每轮最多 {s.max_actions_per_round} 条的上限，内核没有看这一条"
        if p is not None and not why:
            why = check(k, cfg, p)
        if why:
            outcome = "refused"
        elif s.mode != "on" or (p["action"] != "escalate" and p["action"] not in s.allow):
            outcome = "shadow"
            why = ("shadow 档：只记不做" if s.mode != "on" else
                   f"内核配置的 keeper.allow 里没有 {p['action']}：只记不做")
        else:
            why = perform(k, p, round_id)
            outcome = "refused" if why else "executed"
        counts[outcome] += 1
        shown = p or {"action": brief(repr(raw.get("action") if isinstance(raw, dict) else None), 40),
                      "target": brief(repr(raw.get("target") if isinstance(raw, dict) else raw), 200),
                      "reason": "", "evidence": []}
        k.record.event("keeper_action", None, round=round_id, index=index, mode=s.mode, outcome=outcome, why=why,
                       **shown)
        if outcome == "refused" and why == USED_UP and s.mode == "on":
            _escalate_used_up(k, shown["target"], round_id)
    return counts


def _escalate_used_up(k, program: str, round_id: str) -> None:
    at = (_load(k).get("unpaused") or {}).get(program, "")
    escalate(k, f"{agents.plain(program)} 又因为连续没做成被暂停派活了。{USED_UP}（上次恢复在 {at}）。"
                "请你看过原因再决定要不要 `sia unpause`。", f"unpause-used:{program}:{at}", round_id, by="kernel")


def _kernel_escalations(k, cfg, s: Settings, round_id: str) -> None:
    """不看实例提没提：看护 Agent 恢复过、又停下的程序，由内核上交给人。"""
    if s.mode != "on":
        return
    unpaused = _load(k).get("unpaused") or {}
    for program in gates.failure_streak(k, cfg.pause_after_failures):
        if program in unpaused and not _succeeded_since(k, program, unpaused[program]):
            _escalate_used_up(k, program, round_id)


# ====================================================================== 给人看：status、report

def status_line(k) -> str:
    """`sia status` 里关于看护 Agent 的一行（没开时不写），和还没看的上交。"""
    raw = workflow_host._raw_config(k)
    s, problem = settings(raw)
    lines = []
    if problem:
        lines.append(problem)
    elif s.mode != "off":
        head = f"看护 Agent：{MODE_PLAIN[s.mode]}；最少隔 {s.interval_minutes:g} 分钟、有新的事才起一轮"
        if raw.get("parallel_attempts", 1) == 1:
            head += "；但只在并行（内核配置 parallel_attempts 大于 1）的 `sia serve` 里起作用"
        st = _load(k)
        last = st.get("last")
        if st.get("running"):
            head += f"；第 {st['running'].get('round')} 轮正在跑"
        elif last:
            c = last.get("counts") or {}
            what = (f"提了 {c.get('proposed', 0)} 条（执行 {c.get('executed', 0)}、拒绝 {c.get('refused', 0)}、"
                    f"只记不做 {c.get('shadow', 0)}）" if last.get("outcome") == "ok" else
                    f"{'被叫停' if last.get('outcome') == 'stopped' else '没跑成'}：{brief(last.get('why', ''), 120)}")
            head += f"；上一轮（{last.get('round')}，{last.get('at')}）{what}"
        else:
            head += "；还没有跑过"
        lines.append(head + "。")
    items = open_escalations(k)
    if items:
        lines.append(f"看护 Agent 上交、你还没看的 {len(items)} 件（`sia inbox` 看全文）：" + "；".join(
            f"【看护 {x['number']}】{brief(x['text'], 80)}" for x in items))
    return "\n".join(lines)


AGREE_PLAIN = {"same": "你后来做了同样的事", "different": "你后来做了相反的事", "open": "你还没定",
               "unknown": "查不到"}


def _later(k) -> dict:
    return {"events": _events(k, ("dispatch_unpaused", "resume_requested", "attempt_resumed", "abandon_requested")),
            "inbox": None, "issues": {}}


def agreement(k, e: dict, later: dict) -> str:
    """shadow 档下只记不做的一条提议，决定方后来有没有做同样的事。"""
    action, target, at = e.get("action"), e.get("target"), str(e.get("time", ""))
    after = [x for x in later["events"] if str(x.get("time", "")) >= at]
    if action == "unpause":
        return "same" if any(x["event"] == "dispatch_unpaused" and x.get("program") == target
                             and x.get("by") != KIND for x in after) else "open"
    if action == "resume":
        mine = [x["event"] for x in after if x.get("attempt") == target]
        if "resume_requested" in mine or "attempt_resumed" in mine:
            return "same"
        return "different" if "abandon_requested" in mine else "open"
    if action == "approve_order":
        if later["inbox"] is None:
            try:
                data = json.loads((k.kernel_dir / "channel" / "inbox.json").read_text())
                later["inbox"] = {i["number"]: i for i in data["items"]}
            except (OSError, ValueError, KeyError, TypeError):
                later["inbox"] = {}
        item = later["inbox"].get(target)
        if not item:
            return "unknown"
        if item.get("status") != "answered":
            return "open"
        return "same" if item.get("approved") else "different"
    if action == "close_issue":
        if target not in later["issues"]:
            try:
                later["issues"][target] = workflow_host.channel(k).get_issue(target)
            except ConfigError:
                later["issues"][target] = "unknown"
        issue = later["issues"][target]
        if issue == "unknown" or issue is None:
            return "unknown"
        return "same" if issue["state"] != "open" else "open"
    return ""


def report_text(k) -> str:
    """`sia keeper report`：每类动作提了几次、执行、拒绝、只记不做各几次；只记不做的和决定方后来做的对照；用量。"""
    raw = workflow_host._raw_config(k)
    s, problem = settings(raw)
    rounds, actions = _events(k, ("keeper_round",)), _events(k, ("keeper_action",))
    head = problem or ("看护 Agent 现在没开（内核配置 keeper.mode 是 \"off\" 或没写）。"
                       "写 \"shadow\" 让它只记下会提议什么，写 \"on\" 让提议经内核核对后执行。"
                       if s.mode == "off" else f"看护 Agent：现在是 {MODE_PLAIN[s.mode]}。")
    if not rounds and not actions:
        return head + "\n还没有跑过一轮。"
    by = {o: sum(1 for r in rounds if r.get("outcome") == o) for o in ("ok", "failed", "stopped")}
    tokens: dict = {}
    for r in rounds:
        plan_usage.add_tokens(tokens, r.get("tokens"))
    seconds = sum(float(r.get("seconds") or 0) for r in rounds)
    lines = [head, "",
             f"一共起了 {len(rounds)} 轮：跑成 {by['ok']} 轮、没跑成 {by['failed']} 轮、被叫停 {by['stopped']} 轮。",
             f"用量（按套餐算，不折美元）：{len(rounds)} 轮共用时 {duration(seconds)}"
             + (f"、词元 {plan_usage.tokens_text(tokens)}" if tokens else "")
             + (f"；平均每轮用时 {duration(seconds / len(rounds))}"
                + (f"、输出词元 {tokens.get('output', 0) // len(rounds)}" if tokens else "") if rounds else "") + "。",
             "", "各类动作（提出 / 执行 / 拒绝 / 只记不做）："]
    later = _later(k)
    compared: dict[int, str] = {}
    for i, e in enumerate(actions):
        if e.get("outcome") == "shadow" and e.get("action") in ALLOWABLE:
            compared[i] = agreement(k, e, later)
    for action in ACTIONS:
        mine = [(i, e) for i, e in enumerate(actions) if e.get("action") == action]
        n = {o: sum(1 for _, e in mine if e.get("outcome") == o) for o in ("executed", "refused", "shadow")}
        line = (f"- {PLAIN[action]}（{action}）：提出 {len(mine)} 次；执行 {n['executed']}、拒绝 {n['refused']}、"
                f"只记不做 {n['shadow']}。")
        seen = [compared[i] for i, _ in mine if i in compared]
        if seen:
            c = {x: seen.count(x) for x in AGREE_PLAIN}
            decided = c["same"] + c["different"]
            line += (f"只记不做的里：{AGREE_PLAIN['same']} {c['same']} 次、{AGREE_PLAIN['different']} {c['different']} 次、"
                     f"{AGREE_PLAIN['open']} {c['open']} 次" + (f"、{AGREE_PLAIN['unknown']} {c['unknown']} 次" if c["unknown"] else "")
                     + (f"（已定的里一致率 {c['same'] * 100 // decided}%）" if decided else "") + "。")
        lines.append(line)
    other = [e for e in actions if e.get("action") not in ACTIONS]
    if other:
        lines.append(f"- 读不懂或不认识的提议：{len(other)} 次，都拒绝了。")

    def one(i: int, e: dict) -> str:
        target = e.get("target")
        what = PLAIN.get(e.get("action"), f"读不懂的提议 {e.get('action')}")
        text = f"  【{e.get('round')}】{what} {brief(str(target), 80)}"
        if e.get("outcome") == "refused":
            return text + f"——内核拒绝：{brief(e.get('why', ''), 160)}"
        return text + (f"；它的理由：{brief(e.get('reason', ''), 120)}" if e.get("reason") else "") \
            + (f" → {AGREE_PLAIN[compared[i]]}" if compared.get(i) else "")
    refused = [(i, e) for i, e in enumerate(actions) if e.get("outcome") == "refused"]
    if refused:
        lines += ["", f"内核拒绝的（共 {len(refused)} 条，最近 10 条）："] + [one(i, e) for i, e in refused[-10:]]
    shadow = [(i, e) for i, e in enumerate(actions) if e.get("outcome") == "shadow"]
    if shadow:
        lines += ["", f"只记不做的（共 {len(shadow)} 条，最近 15 条）："] + [one(i, e) for i, e in shadow[-15:]]
    done = [(i, e) for i, e in enumerate(actions) if e.get("outcome") == "executed"]
    if done:
        lines += ["", f"执行了的（共 {len(done)} 条，最近 10 条）："] + [one(i, e) for i, e in done[-10:]]
    bad = [r for r in rounds if r.get("outcome") == "failed"]
    if bad:
        lines += ["", f"没跑成的轮（最近 5 轮）："] + [f"  【{r.get('round')}】{brief(r.get('why', ''), 160)}"
                                                  for r in bad[-5:]]
    held = inbox_text(k)
    return "\n".join(lines + (["", held] if held else []))


def command(k, what: str, number: str | None) -> tuple[int, str]:
    """决定方的 `sia keeper report` 和 `sia keeper read <编号|all>`。"""
    if what == "read":
        return mark_read(k, (number or "").strip())
    return 0, report_text(k)
