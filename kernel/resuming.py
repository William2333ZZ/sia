"""A paused Run carries on by itself when what stopped it has gone away and carrying on cannot make things worse (ADR-0033).

One question, one place. `decide(run, now)` takes a Run record and what is true right now and says whether the Run
carries on now, later by itself, or only when a person says so, with a plain reason. It reads nothing and writes
nothing. The parallel dispatcher (kernel/parallel.py) acts on it for the causes this ADR added (crash, service,
github); Runs waiting for a plan window, a seat or a login keep their own loops there, unchanged since #38,
ADR-0027 and #22, and `decide` only says so. The keeper (ADR-0026) and `sia status` take their reasons from it.

Below `decide` sits everything that is not the decision: reading the facts it needs (the event log, the
deliberate-stop marks, whether GitHub answers) and writing down an automatic resume (one entry in the Run record, one event).
What stopped a Run is written at the moment it stops, as the record's `stop_kind`: the code that stops it is the
only code that knows.
"""

from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass, field, replace
from datetime import datetime
from typing import Mapping

from kernel import agents, desks, kernel_flow, plan_usage, projects, workflow_host
from kernel.limits import ConfigError

# Every reason the Kernel writes for a person's stop starts with this (supervisor.STOPPED_REASON and the stop that
# timed out). A SIGTERM stop keeps that reason but is marked `stop_kind: service`.
PERSON_STOP = "决定方叫停"

# What stopped a Run (`stop_kind`), when the dispatcher may carry it on by itself.
# plan / seat / login: carried on by the dispatcher's own loops since #38, ADR-0027 and #22 (kernel/parallel.py);
#   they wait for a condition, not a fix, and nothing here changes when or how.
# crash / service / github: ADR-0033, decided here. Each one uses up one of the Run's automatic resumes.
WAITS = ("plan", "seat", "login")
COUNTED = ("crash", "service", "github")
CAUSE_PLAIN = {
    "answered": "要等的都答完了",
    "plan": "等套餐额度重置",
    "seat": "等席位",
    "login": "等登录恢复",
    "crash": "SIA 的内核进程意外退出",
    "service": "派活进程被系统结束（服务重启、关机）",
    "github": "GitHub 连不上",
}
PERSON_PLAIN = ("它是决定方叫停的（`sia stop`、`guard stop`，或在 `sia serve` 的终端里按 Ctrl-C），"
                "由人决定要不要接着做：`sia resume` 或 `sia abandon`")
# The same GitHub probe is not repeated for this long (seconds); a failed one is tried again after it.
PROBE_SECONDS = 30
NEVER = float("-inf")


# ====================================================================== settings (kernel config "self_resume")

@dataclass(frozen=True)
class Settings:
    enabled: bool = True
    max_per_run: int = 3
    backoff_seconds: float = 60


def settings(raw: dict) -> tuple[Settings, str]:
    """The kernel config's `self_resume`. Written wrong means off, with a plain hint on how to fix it."""
    spec = raw.get("self_resume") if isinstance(raw, dict) else None
    if spec is None:
        return Settings(), ""
    off, tail = Settings(enabled=False), "；现在自动续做关着。"
    if not isinstance(spec, dict):
        return off, "内核配置里的 self_resume 要写成一个对象，例如 {\"enabled\": false}" + tail
    unknown = sorted(set(spec) - set(Settings.__dataclass_fields__))
    if unknown:
        return off, (f"内核配置里的 self_resume 有不认识的项：{'、'.join(unknown)}"
                     f"（认识的有 {'、'.join(Settings.__dataclass_fields__)}）" + tail)
    enabled = spec.get("enabled", True)
    if not isinstance(enabled, bool):
        return off, f"内核配置里的 self_resume.enabled 写的是 {enabled!r}，只能是 true 或 false" + tail
    cap = spec.get("max_per_run", Settings.max_per_run)
    if isinstance(cap, bool) or not isinstance(cap, int) or cap < 0:
        return off, f"内核配置里的 self_resume.max_per_run 写的是 {cap!r}，必须是不小于 0 的整数" + tail
    wait = spec.get("backoff_seconds", Settings.backoff_seconds)
    if isinstance(wait, bool) or not isinstance(wait, (int, float)) or wait < 0:
        return off, f"内核配置里的 self_resume.backoff_seconds 写的是 {wait!r}，必须是不小于 0 的数（秒）" + tail
    return Settings(enabled, cap, float(wait)), ""


def backoff(done: int, s: Settings) -> float:
    """How long after the last automatic resume the next one may happen: none before the first, then
    backoff_seconds, then four times as long each time (60 s, 4 min, 16 min with the defaults)."""
    return 0.0 if done <= 0 else s.backoff_seconds * 4 ** (done - 1)


# ====================================================================== the decision

@dataclass(frozen=True)
class Now:
    """What is true right now, gathered by the caller."""
    time: float
    settings: Settings = Settings()
    can_start: bool = False                  # the dispatcher checked this round that a new worker would come up
    closed: frozenset = frozenset()          # programs a dispatch gate holds (ADR-0021)
    asked: frozenset = frozenset()           # Runs with open decision-maker items
    holding: frozenset = frozenset()         # Kernel Line Runs held for an approval or the guard (ADR-0023)
    person: frozenset = frozenset()          # Runs a person stopped: `sia stop` after they last started, or a hard stop
    rolled_back: frozenset = frozenset()     # Runs that had started when the guard last rolled the Kernel back
    github: Mapping[str, bool] = field(default_factory=dict)  # probe_key -> did GitHub answer a probe just now


@dataclass(frozen=True)
class Verdict:
    when: str            # "now"; "later" (by itself, once a condition holds); "check" (ask GitHub first); "person"
    cause: str           # a CAUSE_PLAIN key, or person / guard / limit / waiting / other
    why: str             # plain words for the person and the keeper
    used_up: bool = False  # held because the Run's automatic resumes are used up

    @property
    def resume(self) -> bool:
        return self.when == "now"

    @property
    def by_itself(self) -> bool:
        return self.when != "person"


def decide(a: dict, now: Now) -> Verdict:
    """Whether this paused Run carries on by itself, and why."""
    rid, status = a["id"], a.get("status")
    if status == "waiting":
        if rid in now.asked or rid in now.holding:
            return Verdict("person", "waiting", "它在等决定方答复或批准；答完了内核自己接着做")
        return Verdict("now", "answered", CAUSE_PLAIN["answered"])
    if status == "limit_reached":
        return Verdict("person", "limit", "它到了上限，要人先调高上限，再用 `sia resume`")
    if status != "stopped":
        return Verdict("person", "other", "它没有停在半路")
    kind = a.get("stop_kind") or ""
    if kind in WAITS:  # the dispatcher's own loops carry these on, as before ADR-0033
        return Verdict("later", kind, CAUSE_PLAIN[kind])
    if rid in now.person or (kind != "service" and str(a.get("reason", "")).startswith(PERSON_STOP)):
        return Verdict("person", "person", PERSON_PLAIN)
    if rid in now.rolled_back:
        return Verdict("person", "guard", "看护程序回退 Kernel 时它已经开工了（可能跑的就是出事的那一份），由人决定要不要接着做")
    if kind not in COUNTED:
        return Verdict("person", "other", "内核没有标明它为什么停下，由人看过原因再定：`sia resume` 或 `sia abandon`")
    plain, s = CAUSE_PLAIN[kind], now.settings
    if not s.enabled:
        return Verdict("person", kind, f"{plain}；自动续做关着（内核配置 self_resume.enabled 是 false），等你 `sia resume`")
    held = sorted(p for p in (a.get("programs") or {}).values() if p in now.closed)
    if held:
        return Verdict("later", kind, f"{plain}；{agents.plain(held[0])} 现在暂停派活，开闸后接着做")
    done = [x for x in a.get("self_resumed") or [] if isinstance(x, dict) and x.get("cause") in COUNTED]
    if len(done) >= s.max_per_run:
        return Verdict("person", kind, f"{plain}；内核已经自己续做过它 {len(done)} 次，再停下就归人看："
                                       "`sia resume` 或 `sia abandon`", used_up=True)
    due = float(done[-1].get("at") or 0) + backoff(len(done), s) if done else 0.0
    if due > now.time:
        return Verdict("later", kind, f"{plain}；约 {plan_usage.when(due).strip()} 第 {len(done) + 1} 次自己接着做")
    if kind == "github":
        answered = now.github.get(probe_key(a))
        if answered is None:
            return Verdict("check", kind, f"{plain}；先看 GitHub 连上了没有")
        if not answered:
            return Verdict("later", kind, f"{plain}；GitHub 还连不上，连上了接着做")
    if not now.can_start:
        return Verdict("later", kind, f"{plain}；派活进程核对过能起新的总控（登录、配置）就接着做")
    return Verdict("now", kind, plain)


def probe_key(a: dict) -> str:
    """Whose GitHub a GitHub stop waits for: an external project's repository, else the desk its work item is on."""
    project = a.get("project")
    if isinstance(project, dict):
        return f"project:{project.get('name')}"
    at = desks.where(a)
    return at[0] if at else desks.SIA


# ====================================================================== facts from the event log and the guard

def when(text) -> float:
    """A time written in an event or a guard mark, as seconds. Unreadable is +inf: counts as "just now", which
    holds Runs for a person rather than resuming them."""
    try:
        return datetime.fromisoformat(text).timestamp() if isinstance(text, str) else float("inf")
    except ValueError:
        return float("inf")


def stop_marks(k) -> tuple[bool, float]:
    """(is the guard's "stopped" mark there, when the last deliberate stop was; 0 if never).

    `sia stop` always leaves kernel/service/stopped (ADR-0031; `sia service install` lifts it). `guard stop`, and
    `sia stop` with the guard installed, leave guard/stopped (ADR-0023); `guard resume` removes it and keeps the time
    in last-stop.json. Read here by path: kernel/service.py stays outside the Kernel Line's trusted base."""
    d = k.kernel_dir / "guard"
    halted, at = (d / "stopped").exists(), 0.0
    for f in (d / "stopped", d / "last-stop.json", k.kernel_dir / "service" / "stopped"):
        try:
            data = json.loads(f.read_text(encoding="utf-8"))
        except OSError:
            continue
        except ValueError:
            data = None
        at = max(at, when(data.get("at") if isinstance(data, dict) else None))
    return halted, at


class History:
    """What the event log says about stops: read whole the first time, then only what was appended."""

    MARKS = (b'"attempt_started"', b'"attempt_resumed"', b'"stop_requested"', b'"guard_rolled_back"',
             b'"self_resume_gave_up"')

    def __init__(self, k) -> None:
        self.file = k.record.events_file
        self._reset()

    def _reset(self) -> None:
        self.offset = 0
        self.started: dict[str, float] = {}      # Run -> when it last started or resumed
        self.person: set[str] = set()            # a person stopped it (`sia stop`) after it last started
        self.rolled_back_at = 0.0                # the guard's last rollback
        self.told: set[tuple[str, int]] = set()  # (Run, resumes) already handed to a person

    def read(self) -> History:
        try:
            with open(self.file, "rb") as f:
                size = os.fstat(f.fileno()).st_size
                if size < self.offset:  # the log was replaced: read it again from the start
                    self._reset()
                f.seek(self.offset)
                data = f.read(size - self.offset)
        except OSError:
            return self
        end = data.rfind(b"\n") + 1  # a line still being written is read next time
        self.offset += end
        for line in data[:end].splitlines():
            if not any(m in line for m in self.MARKS):
                continue
            try:
                e = json.loads(line)
            except ValueError:
                continue
            if isinstance(e, dict):
                self._take(e)
        return self

    def _take(self, e: dict) -> None:
        kind, rid = e.get("event"), e.get("attempt")
        if kind in ("attempt_started", "attempt_resumed") and rid:
            self.started[rid] = when(e.get("time"))
            self.person.discard(rid)
        elif kind == "stop_requested" and rid:
            self.person.add(rid)
        elif kind == "guard_rolled_back":
            self.rolled_back_at = max(self.rolled_back_at, when(e.get("time")))
        elif kind == "self_resume_gave_up" and rid:
            self.told.add((rid, e.get("resumes")))

    def stopped_by(self, runs, hard_stop_at: float) -> tuple[set[str], set[str]]:
        """(stopped by a person, started before the last rollback) among these Runs. A Run that last started at or
        before the last deliberate stop (`sia stop`, `guard stop`) counts as stopped by a person: `sia stop` names
        only the Runs still running, `guard stop` names none, and a Run either one killed looks like a crash."""
        person = {r for r in runs if r in self.person or (hard_stop_at and self.started.get(r, NEVER) <= hard_stop_at)}
        rolled = {r for r in runs if self.rolled_back_at and self.started.get(r, NEVER) <= self.rolled_back_at}
        return person, rolled


def _paused(attempts) -> list[dict]:
    return [a for a in attempts if a.get("status") in ("stopped", "limit_reached", "waiting")]


def _now(k, history: History, paused: list[dict], asked, can_start: bool, closed, github) -> Now:
    s, _ = settings(workflow_host._raw_config(k))
    person, rolled = history.read().stopped_by([a["id"] for a in paused], stop_marks(k)[1])
    holding = {a["id"] for a in paused if a["status"] == "waiting" and kernel_flow.holding(k, a)}
    return Now(time.time(), s, can_start, frozenset(closed), frozenset(asked), frozenset(holding),
               frozenset(person), frozenset(rolled), dict(github))


def verdicts(k, attempts: list[dict], asked) -> dict[str, Verdict]:
    """Every paused Run's verdict, for a one-off look (`sia status`, the keeper). Reads the whole event log.
    Whether a worker would start and whether GitHub answers are not checked: they only move a Run between
    "now" and "later", never to a person."""
    paused = _paused(attempts)
    if not paused:
        return {}
    now = _now(k, History(k), paused, set(asked), True, (), {})
    return {a["id"]: decide(a, now) for a in paused}


# ====================================================================== the dispatcher's side

class Resumer:
    """What the dispatcher keeps between rounds: the event log read so far and the last GitHub probes."""

    def __init__(self, k) -> None:
        self.k, self.history = k, History(k)
        self.probed: dict[str, tuple[float, bool]] = {}  # probe_key -> (monotonic time, answered)

    def verdicts(self, attempts: list[dict], busy, can_start: bool, closed) -> list[tuple[dict, Verdict]]:
        """This round's verdict, in Run order, for every Run nobody is working on that stopped for a cause this ADR
        added (crash, service, github). Answered questions and plan, seat and login waits are not here: the
        dispatcher's own loops carry those on, as before."""
        paused = [a for a in attempts if a.get("status") == "stopped" and a.get("stop_kind") in COUNTED
                  and a["id"] not in busy]
        if not paused:
            return []
        now = _now(self.k, self.history, paused, set(), can_start, closed, self._answers())
        out = [(a, decide(a, now)) for a in paused]
        unsure = [a for a, v in out if v.when == "check"]
        if unsure:
            for a in unsure:
                self._probe(a)
            now = replace(now, github=self._answers())
            out = [(a, decide(a, now)) for a in paused]
        return out

    def _answers(self) -> dict[str, bool]:
        fresh = time.monotonic() - PROBE_SECONDS
        return {d: ok for d, (at, ok) in self.probed.items() if at >= fresh}

    def _probe(self, a: dict) -> None:
        """Ask the GitHub this Run stopped on: an external project's repository (git and the API, ADR-0025), else
        the Run's own work item on its desk (the read the Run's check makes before each implementer call)."""
        key = probe_key(a)
        if key in self._answers():
            return
        if isinstance(a.get("project"), dict):
            ok = projects.reachable(self.k, a)
        else:
            at = desks.where(a)
            try:
                gh = desks.of_run(self.k, a).gh
                gh.get_issue(at[1]) if at else gh.list_issues()
            except Exception:  # noqa: BLE001 —— whatever went wrong, GitHub did not answer
                ok = False
            else:
                ok = True
        self.probed[key] = (time.monotonic(), ok)

    def note(self, attempt_id: str, v: Verdict) -> None:
        """Write an automatic resume down, after its seat is taken and before its worker starts. An answered
        question writes nothing new: the person's answer is the go-ahead, and the records already show it."""
        if v.cause == "answered":
            return
        k = self.k
        a = k._attempt(attempt_id)
        if a.get("status") not in ("stopped", "limit_reached", "waiting"):
            return  # a person ended it a moment ago; its worker will see that and leave
        a.setdefault("self_resumed", []).append({"at": round(time.time(), 3), "cause": v.cause})
        k._save(a)
        count = sum(1 for x in a["self_resumed"] if x.get("cause") in COUNTED)
        k.record.event("self_resumed", attempt_id, cause=v.cause, count=count if v.cause in COUNTED else None,
                       why=v.why)

    def hand_over(self, a: dict, v: Verdict, dm) -> None:
        """The Run stopped again with its automatic resumes used up: tell the person once."""
        key = (a["id"], a.get("resumes", 0))
        if key in self.history.told:
            return
        self.history.told.add(key)
        done = sum(1 for x in a.get("self_resumed") or [] if isinstance(x, dict) and x.get("cause") in COUNTED)
        self.k.record.event("self_resume_gave_up", a["id"], cause=v.cause, resumes=key[1], count=done)
        try:
            dm.report(f"第 {a['number']} 次 Run 又停下了（{CAUSE_PLAIN[v.cause]}）。内核已经自己续做过它 {done} 次，"
                      f"这次不再自己续做：看过原因后用 `sia resume {a['number']}` 接着做，或 `sia abandon {a['number']}` 放弃。")
        except (ConfigError, OSError):
            pass  # the event above is the record; a broken channel must not stop the dispatcher


# ====================================================================== `sia status`

def status_line(k) -> str:
    """One line for `sia status` about Runs that stopped for a reason the Kernel carries on from by itself."""
    raw = workflow_host._raw_config(k)
    s, problem = settings(raw)
    if problem:
        return problem
    if not s.enabled:
        return ("自动续做关着（内核配置 self_resume.enabled 是 false）：内核进程意外退出、被系统结束、"
                "GitHub 连不上而停下的 Run，都等你 `sia resume`。")
    attempts = k._attempts()
    mine = [a for a in attempts if a.get("status") == "stopped" and a.get("stop_kind") in COUNTED]
    if not mine:
        return ""
    try:
        asked = {i.get("attempt") for i in workflow_host.decision_maker(k).open_items()}
    except ConfigError:
        asked = set()
    seen = verdicts(k, attempts, asked)
    parts = [f"第 {a['number']} 次 Run " + (f"SIA 运行着就会自己接着做（{seen[a['id']].why}）" if seen[a["id"]].by_itself
                                          else seen[a["id"]].why) for a in mine]
    head = "自动续做" + ("（只在并行的 `sia serve` 里起作用）" if raw.get("parallel_attempts", 1) in (None, 1) else "")
    return f"{head}：" + "；".join(parts) + "。"
