"""The delivery record (protected Kernel, spec #1 "delivery record").

Only the Kernel writes it: the record sits in the Kernel store (<SIA home>/kernel/records). Agents and the Workflow
run in the sandbox, where this place is read-only (see kernel.launcher and tests/test_kernel_skeleton).

Two layers:
- events.jsonl: one event per line, append only, never changed or deleted;
- summary.md: a plain summary, rebuilt by the Kernel from all Runs whenever a Run's state changes.
Every Run (succeeded, failed, stopped, at its limit, abandoned) stays in both layers.
"""

from __future__ import annotations

import json
import os
import re
import threading
from datetime import datetime
from decimal import Decimal
from pathlib import Path

from kernel import filelock, plan_usage, supply

STATUS_PLAIN = {
    "running": "in progress",
    "stopped": "stopped, waiting for you to resume or abandon it",
    "limit_reached": "reached a resource limit and stopped, waiting for you to resume or abandon it",
    "succeeded": "done",
    "failed": "failed",
    "abandoned": "abandoned",
    "waiting": "waiting for the decision maker's answer or approval (see `sia inbox`); no time is counted and nothing is spent while it waits",
}

# Which segment a Run has reached (kernel/version_flow.py).
PHASE_PLAIN = {
    "work": "working",
    "verify": "checking the candidate",
    "check": "self-change check",
    "done": "wrapping up",
}


def phase_plain(a: dict) -> str:
    if a.get("in_line"):  # review done, queued for "merge -> check -> swap in" (#39 follow-up)
        return "queued to swap versions"
    return PHASE_PLAIN.get(a.get("phase"), a.get("phase") or "working")

SENTENCE_SHOWN = 160  # a longer sentence is cut to this many characters around the hit


def sentence_span(text: str, start: int, end: int) -> tuple[int, int]:
    """Where the sentence of text around [start, end) begins and ends (split at full-width or ASCII sentence ends, semicolons and newlines)."""
    import re as _re
    left = max((m.end() for m in _re.finditer(r"[。\uff01\uff1f；;\n]|[.!?](?=\s)", text[:start])), default=0)
    m = _re.search(r"[。\uff01\uff1f；;\n]|[.!?](?=\s)", text[end:])
    return left, end + m.start() + 1 if m else len(text)


def sentence_around(text: str, start: int, end: int, limit: int = SENTENCE_SHOWN) -> str:
    """That sentence (sentence_span), cut near the hit when too long."""
    return cut_near(text, *sentence_span(text, start, end), start, limit)


def cut_near(text: str, left: int, right: int, start: int, limit: int = SENTENCE_SHOWN) -> str:
    """The sentence [left, right) of text, cut near start when too long."""
    s = text[left:right].strip()
    if len(s) > limit:
        a = max(0, start - left - limit // 2)
        s = ("…" if a else "") + s[a:a + limit] + "…"
    return s


STATIONS = {"implementer": "implement", "reviewer": "review", "core-review": "core review"}  # where a call in a role works


def station(a: dict, call: dict) -> str:
    """The station where a call of this Run works, as a person reads it: its Line's own name for it, else the usual one."""
    name = call.get("station") or ("pick" if "picking" in a else STATIONS.get(call["role"], call["role"]))
    return name[:1].upper() + name[1:]


OUTCOME_PLAIN = {
    "ok": "done",
    "error": "error",
    "timeout": "timed out, stopped by the Kernel",
    "stopped": "stopped",
    "time_limit": "reached the time limit, stopped by the Kernel",
    "quota": "this program's plan usage is used up, stopped by the Kernel",
    "login": "the login has a problem, treated as stopped by the Kernel",
}


def now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def exactly_now() -> str:
    """For two words of a person that may fall within one second: the later one counts."""
    return datetime.now().astimezone().isoformat()


def usd(amount) -> str:
    return f"${Decimal(str(amount)):.2f}"


def duration(seconds: float) -> str:
    s = int(round(seconds))
    return f"{s // 60} min {s % 60} s" if s >= 60 else f"{s} s"


class KeyTwice(ValueError):
    """A JSON object names the same key twice."""


def once(pairs: list) -> dict:
    """A JSON object whose keys all differ (json's object_pairs_hook). With a key written twice, which copy counts is up
    to the reader (Python's json keeps the last), so an answer could say one thing and be read as another."""
    keys = [key for key, _ in pairs]
    if len(set(keys)) < len(keys):
        raise KeyTwice(next(key for key in keys if keys.count(key) > 1))
    return dict(pairs)


# What looks like a key or a login in words a program printed. Wiped before those words reach a record or an agent.
_SECRET = re.compile(
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(?:-----END [A-Z ]*PRIVATE KEY-----|\Z)"
    r"|\b(?:sk|pk|rk)-[A-Za-z0-9_-]{12,}|\bgh[pousr]_[A-Za-z0-9]{16,}|\bgithub_pat_\w{16,}|\bAKIA[0-9A-Z]{12,}"
    r"|\bAIza[A-Za-z0-9_-]{20,}|\bxox[a-z]-[A-Za-z0-9-]{10,}"  # Google's and Slack's
    r"|\beyJ[\w-]{8,}\.[\w-]{8,}\.[\w-]{4,}|(?i:\bbearer\s+)[A-Za-z0-9._~+/-]{12,}"
    r"|(?i:\bauthorization[\"']?\s*[:=]\s*[\"']?basic\s+)(?=[a-z/+]*[A-Z0-9=])[A-Za-z0-9+/=]{4,}"
    r"|(?<=://)[^\s/:@?#]+:[^\s/@?#]+(?=@)"  # user:password@ in a URL
    r"|(?i:(?:api[_-]?key|secret|token|passw(?:or)?d)[\"']?\s*[:=]\s*[\"']?)[^\s\"']{6,}", re.S)


def wiped(text: str, limit: int | None = None) -> str:
    """text with every string that looks like a key or a login taken out, and this machine's home folder, which names
    its owner, written ~. Then cut to limit characters: in that order, so no half of a key is left at the cut."""
    if limit is not None:  # the patterns are slow on a very long word; a key cut here ends far past the limit
        text = text[:limit + 16_000]
    text = _SECRET.sub("[looks like a key, wiped]", text)
    if len(home := os.path.expanduser("~")) > 1:
        text = re.sub(re.escape(home) + r"(?![\w-]|\.\w)", "~", text)
    return text[:limit]


def brief(text: str, limit: int = 200) -> str:
    text = " ".join(str(text).split())
    return text if len(text) <= limit else text[:limit] + "…"


def events_file(kernel_dir: Path) -> Path:
    return kernel_dir / "records" / "events.jsonl"


class Record:
    def __init__(self, kernel_dir: Path) -> None:
        self.dir = kernel_dir / "records"
        self.events_file = events_file(kernel_dir)
        self.summary_file = self.dir / "summary.md"

    def event(self, kind: str, attempt: str | None = None, **details) -> None:
        self.dir.mkdir(parents=True, exist_ok=True)
        line = {"time": now(), "event": kind, "attempt": attempt, **details}
        data = (json.dumps(line, ensure_ascii=False, default=str) + "\n").encode()
        fd = os.open(self.events_file, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o644)
        try:
            os.write(fd, data)
        finally:
            os.close(fd)

    def write_summary(self, attempts: list[dict]) -> None:
        self.dir.mkdir(parents=True, exist_ok=True)
        filelock.replace_text(self.summary_file, summary_text(attempts))


class Follower:
    """What the events say about one matter, kept up to date: the whole log is read once, then only what was added.
    A subclass names the KINDS of events it goes by and takes them one by one."""

    KINDS: tuple[str, ...] = ()

    def __init__(self, file: Path) -> None:
        self.file, self._lock = file, threading.Lock()  # projects' queues are read on threads of their own
        self._marks = tuple(f'"{kind}"'.encode() for kind in self.KINDS)
        self.changes = 0  # another number than before once there is something new to know
        self._start_over()

    def _start_over(self) -> None:
        self._end, self._last = 0, b""  # where the last whole line ends, and that line
        self.changes += 1
        self.forget()

    def forget(self) -> None:
        """Know nothing: no event was taken yet, or another log is in this one's place."""
        raise NotImplementedError

    def take(self, e: dict) -> None:
        raise NotImplementedError

    def read(self):
        """Take the events that were added since the last time. A line still being written waits for the next."""
        with self._lock:
            try:
                with open(self.file, "rb") as f:
                    f.seek(self._end - len(self._last))
                    data = f.read()
                    if not data.startswith(self._last):  # not the log read so far: a home was restored
                        self._start_over()
                        f.seek(0)
                        data = f.read()
            except FileNotFoundError:
                self._start_over()
                return self
            start, end = len(self._last), data.rfind(b"\n") + 1
            if end > start:
                self._end += end - start
                self._last = data[data.rfind(b"\n", 0, end - 1) + 1:end]
            for line in data[start:end].split(b"\n"):
                if any(mark in line for mark in self._marks):
                    try:
                        e = json.loads(line.decode(errors="replace"))
                    except ValueError:
                        continue
                    if isinstance(e, dict) and e.get("event") in self.KINDS:
                        self.changes += 1
                        self.take(e)
            return self


def follow(k, what: type[Follower]):
    """This process's `what`, up to the last event. Everyone who asks gets the same one: read it, do not change it."""
    followed = k.__dict__.setdefault("followed", {})
    if what not in followed:
        followed.setdefault(what, what(events_file(k.kernel_dir)))
    return followed[what].read()


def summary_text(attempts: list[dict]) -> str:
    from kernel import runs
    calls = sum(len(a["calls"]) for a in attempts)
    seconds = sum(float(a.get("active_seconds") or 0) for a in attempts)
    parts = ["# SIA delivery record: plain summary", "",
             f"{len(attempts)} Runs in all, {calls} calls of a program, {duration(seconds)} of real running time. "
             "Every event is in events.jsonl in the same folder.", ""]
    running = [a for a in attempts if runs.is_running(a)]
    if len(running) > 1:  # several Runs at once (ADR-0016)
        parts[-1:-1] = [f"{len(running)} Runs are in progress at once: " + ", ".join(
            f"Run {a['number']} ({phase_plain(a)})" for a in running) + "."]
    for a in attempts:
        parts += [attempt_text(a), ""]
    return "\n".join(parts)


# How costs in a Run state are booked. A newer Kernel writes "per_call": each call books its own cost (on a resumed
# session, the difference from the last running total). A state without this field was written by an older Kernel: a
# resumed session's call booked the whole session's earlier cost again, so the figures are high (#35); they stay as they are.
COST_BASIS = "per_call"
OLD_COST_NOTE = " (booked the old way: a resumed session's call booked the whole session's earlier cost again; too high)"


def program_usage(a: dict) -> dict[str, tuple[int, float, dict]]:
    """{program: (calls, seconds used, tokens)}; calls from before #95 did not record a program and count as Claude Code."""
    out: dict[str, tuple[int, float, dict]] = {}
    for c in a["calls"]:
        p = plan_usage.call_program(c)
        n, secs, tokens = out.get(p, (0, 0.0, {}))
        out[p] = (n + 1, secs + float(c.get("seconds") or 0), plan_usage.add_tokens(tokens, plan_usage.call_tokens(c)))
    return out


def _quota_span(a: dict, program: str) -> str:
    """How this program's plan usage went in this Run (before the first call -> after the last call, per window)."""
    calls = [c for c in a["calls"] if supply.program(plan_usage.call_program(c)).family == program
             and (c.get("quota") or {}).get("after")]
    if not calls:
        return ""
    first = calls[0]["quota"].get("before") or calls[0]["quota"]["after"]
    last = calls[-1]["quota"]["after"]
    parts = []
    for name, w in sorted(last.get("windows", {}).items()):
        b = (first.get("windows") or {}).get(name)
        start = f"{b['used_percent']:.0f}% -> " if b else ""
        parts.append(f"{plan_usage.WINDOW_PLAIN.get(name, name)} {start}{w['used_percent']:.0f}%"
                     + (f" (resets at {plan_usage.when(w['resets_at']).strip()})" if w.get("resets_at") else ""))
    rise = plan_usage.attempt_rise(a, program)
    return "plan usage (whole account) " + ", ".join(parts) + (f"; this Run raised it about {rise:.0f} percentage points" if rise else "")


def usage_lines(a: dict) -> list[str]:
    """Usage for a person (#38), told by plan: how many calls, time used, tokens, how much plan usage. Never dollars."""
    lines = []
    for p, (n, secs, tokens) in usage_by_family(a).items():
        text = f"{supply.program(p).family_plain}: {n} calls, {duration(secs)} used"
        if tokens:
            text += f", tokens {plan_usage.tokens_text(tokens)}"
        span = _quota_span(a, p)
        lines.append(f"  - {text}" + (f"; {span}" if span else ""))
    return lines


def usage_by_family(a: dict) -> dict[str, tuple[int, float, dict]]:
    """Both programs (Claude / Codex) added up: a fake agent counts as the program it imitates."""
    out: dict[str, tuple[int, float, dict]] = {}
    for p, (n, secs, tokens) in program_usage(a).items():
        fam = supply.program(p).family
        n0, s0, t0 = out.get(fam, (0, 0.0, {}))
        out[fam] = (n0 + n, s0 + secs, plan_usage.add_tokens(dict(t0), tokens))
    return out


def run_heading(a: dict) -> str:
    """The heading of a Run's section in `sia status` and summary.md."""
    return f"## Run {a['number']} ({a['id']})"


def warnings(a: dict) -> list[str]:
    """What went wrong in a Run without ending it: its agents got by, and nobody else says so. The Kernel's own words."""
    closed = [c["pstack_unreadable"] for c in a["calls"] if c.get("pstack_unreadable")]
    out = [f"calls that could not be shown to read the pstack guide they were told to: {len(closed)} ({closed[-1]})"] if closed else []
    writes = [c["writes"] for c in a["calls"] if c.get("writes")]
    if refused := sum(w["refused"] for w in writes):
        out.append(f"with its own tools a program was not let write a file {refused} of {refused + sum(w['made'] for w in writes)} times")
    return out


def given_pull_request(a: dict) -> list[str]:
    """The line on the pull request that this Run began with (review_copy.pull_request); [] without one. In the text of the pull request
    that SIA opens it has GitHub show on that one that the two belong together."""
    return [f"- It was given pull request #{a['pull_request']['number']} to begin with"] if a.get("pull_request") else []


def attempt_text(a: dict, stands: str = "", going: float = 0.0) -> str:
    """stands, going: at which station a Run at work is, and how many seconds ago it started or went on (0: not known). Its
    own record counts its time only when it stops."""
    from kernel import runs
    result = "stopped, and goes on by itself while SIA runs" if a.get("goes_on") else runs.status_plain(a)  # resuming.shown
    lines = [run_heading(a),
             f"- Improvement asked for: {a['request']}",
             *([f"- Belongs to an external project: {a['project']['name']}" + (f" ({a['project']['repo']})" if a['project'].get('repo') else "")]
               if a.get("project") else []),
             *([f"- It was given the change of Run {a['last_try']['run']}, which failed at this Order"] if a.get("last_try") else []),
             *given_pull_request(a),
             f"- Result: {result}" + (f", {stands}" if stands else "")]
    if runs.is_running(a) and a.get("phase") and not stands:
        lines.append(f"- Reached: {phase_plain(a)}")
    if a.get("reason"):
        lines.append(f"- Note: {a['reason']}")
    again = f"; stopped and resumed {a['resumes']} times" if a.get("resumes") else ""
    if not stands:
        lines.append(f"- Ran for {duration(a['active_seconds'])}" + (f"{again} (usage added up)" if again else ""))
    elif going:
        lines.append(f"- At work for {duration(going)}" + (f" since it went on{again}" if again else ""))
    if a["calls"]:
        lines.append("- Usage (by plan, per program):")
        lines += usage_lines(a)
        counted = [c["pstack_reads"] for c in a["calls"] if isinstance(c.get("pstack_reads"), int)]
        if counted:  # calls of programs whose tool calls the Kernel reads (agents.claude_tool_calls_under)
            lines.append(f"- Tool calls that named a pstack file: {sum(counted)}")
        lines += [f"- WARNING: {x}" for x in warnings(a)]
        if why := next((c["writes"]["why"] for c in reversed(a["calls"]) if c.get("writes") and c["writes"]["refused"]), ""):
            lines.append(f"- What it said of the last of these files: “{why}”")
        lines.append(f"- A program was called {len(a['calls'])} times, at these stations:")
        by_program = program_usage(a)
        for i, c in enumerate(a["calls"], 1):
            program = c.get("program", "")
            named = program and (len(by_program) > 1 or not supply.program(program).dollars)  # with only Claude, not written, as before
            who = station(a, c) + (f" ({supply.program(program).plain})" if named else "")
            spent = f"took {duration(c['seconds'])}"
            tokens = plan_usage.call_tokens(c)
            if tokens:
                spent += f", tokens {plan_usage.tokens_text(tokens)}"
            lines.append(f"  {i}. {who}: {OUTCOME_PLAIN[c['outcome']]}, {spent}"
                         + (f", model {c['model']}" if c.get("model") else ""))
    elif not (runs.is_running(a) and a.get("agent_pgid")):  # a call is in the record once it is over
        lines.append("- No program has been called yet.")
    if os.path.isdir(a["workspace"]):  # those of finished work are deleted in the end (tidy.py)
        lines.append(f"- Workspace kept at: {a['workspace']}")
    if a.get("log_dir"):
        lines.append(f"- Process log (each run's full output, tool calls included) at: {a['log_dir']}")
    return "\n".join(lines)
