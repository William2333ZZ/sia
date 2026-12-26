"""The Kernel's read-only query interface (protected Kernel, spec #1 "the Kernel's read-only query interface"; Order
#13).

SIA's own part (including commands SIA writes later) cannot open the Kernel's storage itself; it gets data only here.
- The Kernel fixes the fields returned: version number, swap time, change note summary, usage, whether it is the
current version.
  Adding a field later goes through a Kernel change request.
- It returns only data: no file locations. The results are objects that cannot change (tuples and frozen data classes),
  so changing them cannot reach the version store.
- There is no write at all; reading creates no file either.
- The test tasks, scoring details (including the self-change check's task), limits config and allow lists are outside
the query.

SIA's code runs in the sandbox and cannot reach the Kernel's Python objects: when SIA's own command runs, the Kernel
writes these results as JSON to its standard input (kernel/own_commands.py, ADR-0015).
"""

from __future__ import annotations

import re as _re
from dataclasses import dataclass as _dataclass
from pathlib import Path as _Path

from kernel import (agents as _agents, decision as _decision, filelock as _filelock, inbox as _inbox, limits as _limits,
                    plan_usage as _plan, runs as _runs, supply as _supply, versions as _versions)
from kernel.records import STATUS_PLAIN as _STATUS, brief as _brief, phase_plain as _phase

# The heading that a change note begins with, in either language.
_WHAT_CHANGED = _re.compile(r"(?:What changed|\u6539\u4e86\u4ec0\u4e48)\s*[:\uff1a]?", _re.I)
_ROLE = {"implementer": "implementer", "reviewer": "reviewer", "triage": "triage agent", "keeper": "keeper"}  # RunInfo.role


@_dataclass(frozen=True)
class VersionInfo:
    version: int        # version number
    installed_at: str   # swap time (ISO 8601, with time zone)
    summary: str        # change note summary (what it says first under its heading, at most 200 characters)
    cost_usd: str       # dollars this version cost (with the self-change check), as a decimal string
    current: bool       # whether it is the current version
    self_check: bool = True  # whether the self-change check ran before the swap (not for a version that changes only research notes, #90)


def _summary(note: str) -> str:
    lines = (line.strip().lstrip("#").strip() for line in note.splitlines())
    return _brief(next((line for line in lines if line and not _WHAT_CHANGED.fullmatch(line)), ""))


def versions(home) -> tuple[VersionInfo, ...]:
    """List all of SIA's versions by version number, smallest first. home is the SIA home."""
    store = _versions.VersionStore(_Path(home) / "kernel")
    current = store.current()
    out = []
    for n in store.numbers():
        m = store.meta(n)
        out.append(VersionInfo(n, str(m["installed_at"]), _summary(str(m.get("change_note", ""))),
                               str(m.get("cost_usd", "0")), n == current, bool(m.get("self_check", True))))
    return tuple(out)



# ====================================================================== progress (for sia board, ADR-0015 addendum)
# The Kernel fixes the fields; adding one goes through a Kernel change request. Read only: reading creates no file.


@_dataclass(frozen=True)
class RunInfo:
    number: int            # the Run's number
    id: str                # the Run's id, for example a-0012
    item: int | None       # the Order it works on (issue number); None when it is not an Order
    title: str             # the improvement to make (one sentence)
    status: str            # running / stopped / limit_reached / waiting / succeeded / failed / abandoned
    status_plain: str      # the status in plain words
    station: str           # the station it has reached: work / candidate checks / self-change check / queued for the swap / wrap-up
    role: str              # which side is being called (implementer / reviewer); an empty string when none is
    slot: int | None       # the slot it holds (from 0)
    programs: tuple        # ((role, program), ...), for example (("implementer", "claude-code"), ("reviewer", "claude-code"))
    started_at: str        # start time (ISO 8601); an empty string when an old record does not know
    ended_at: str          # end time; an empty string when it has not ended
    ref: str = ""          # for an Order in a project's own queue, for example "my-app#3" (item is then None); otherwise empty


@_dataclass(frozen=True)
class QuestionInfo:
    number: int     # the decision maker's inbox item number (`sia answer <number>` uses it)
    run: str        # the Run that asked
    kind: str       # question (answer it) or approval (approve it)
    text: str       # the question, or the approval's title in `sia inbox` (at most 300 characters)
    asked_at: str


@_dataclass(frozen=True)
class SlotInfo:
    slot: int          # the slot number (from 0)
    implementer: str   # the implementer's program
    reviewer: str      # the reviewer's program
    run: int | None    # the number of the Run it works on; None when free


@_dataclass(frozen=True)
class LineInfo:
    name: str          # only one default Line ("default") now; each gets an entry when there are more
    capacity: int      # at most this many Runs at once (parallel_attempts)
    busy: int          # how many are going on
    slots: tuple       # (SlotInfo, ...)


@_dataclass(frozen=True)
class WindowInfo:
    name: str             # five_hour / seven_day and so on
    used_percent: float   # percent used (the whole account; 0 after the reset time)
    resets_at: int | None  # when it resets (Unix seconds)


@_dataclass(frozen=True)
class QuotaInfo:
    program: str        # claude-code / codex
    windows: tuple      # (WindowInfo, ...); empty before the first reading
    read_at: int | None  # when this reading was taken (Unix seconds)
    calls: int          # how many times SIA called this program in all
    seconds: float      # how many seconds it really ran
    tokens: tuple       # ((kind, token count), ...): input / cache_read / cache_write / output / reasoning


@_dataclass(frozen=True)
class Progress:
    runs: tuple        # (RunInfo, ...), by number, smallest first
    questions: tuple   # (QuestionInfo, ...): what waits for the decision maker's answer or approval
    lines: tuple       # (LineInfo, ...)
    quota: tuple       # (QuotaInfo, ...): one per program


def progress(home) -> Progress:
    """How far SIA is now: the station each Run has reached, its start and end time, what waits for the decision
    maker, the Line's capacity and use, and both programs' plan usage."""
    import json as _json

    kernel_dir = _Path(home) / "kernel"
    attempts = []
    state = _runs.state_dir(kernel_dir)
    if state.is_dir():
        for f in sorted(state.glob("a-*.json")):
            try:
                a = _json.loads(f.read_text())
            except (OSError, ValueError):
                continue
            if isinstance(a, dict) and isinstance(a.get("number"), int):  # a damaged record holds up none of the others
                attempts.append(a)
    attempts.sort(key=lambda a: a["number"])

    started, ended, calling = {}, {}, {}
    events = kernel_dir / "records" / "events.jsonl"
    if events.is_file():
        for line in _filelock.json_lines(events.read_text(errors="replace")):
            try:
                e = _json.loads(line)
            except ValueError:
                continue
            aid, kind = e.get("attempt"), e.get("event")
            if kind == "attempt_started":
                started.setdefault(aid, e.get("time", ""))
            elif kind == "attempt_ended":
                ended[aid] = e.get("time", "")
            elif kind == "call_started":
                calling[aid] = e.get("role", "")
            elif kind in ("call_finished", "attempt_paused", "attempt_ended"):
                calling.pop(aid, None)

    runs, read = [], []
    for a in attempts:
        try:
            item = a.get("item") or {}
            running = _runs.is_running(a)
            runs.append(RunInfo(
                a["number"], a["id"], item.get("number"), _brief(str(a.get("request", "")), 200), a["status"],
                _STATUS.get(a["status"], a["status"]), _phase(a) if not _runs.is_finished(a)
                else _STATUS.get(a["status"], a["status"]),
                _ROLE.get(calling.get(a["id"], ""), "") if running else "", a.get("slot"),
                tuple(sorted((a.get("programs") or {}).items())), started.get(a["id"], ""),
                "" if running or _runs.is_pending(a) else ended.get(a["id"], ""),
                f"{a['order']['desk']}#{a['order']['number']}" if a.get("order") else ""))
        except (AttributeError, KeyError, TypeError):
            continue
        read.append(a)
    attempts = read

    try:
        raw = _json.loads((kernel_dir / "config.json").read_text())
    except (OSError, ValueError):
        raw = {}
    raw = raw if isinstance(raw, dict) else {}
    try:
        waiting = _decision.from_config(raw, kernel_dir).waiting()
    except Exception:  # no decision maker channel configured: no inbox items
        waiting = []
    questions = tuple(QuestionInfo(*_inbox.in_a_list(i)) for i in waiting)

    capacity = raw.get("parallel_attempts", 1)
    capacity = capacity if isinstance(capacity, int) and not isinstance(capacity, bool) and capacity >= 1 else 1
    try:
        team_slots = _agents.from_config(_limits.agent_of(raw)).slots
    except Exception:
        team_slots = []
    busy = {a.get("slot"): a["number"] for a in attempts if _runs.is_running(a) and "slot" in a}
    slots = tuple(SlotInfo(i, team_slots[i % len(team_slots)]["implementer"] if team_slots else "",
                           team_slots[i % len(team_slots)]["reviewer"] if team_slots else "", busy.get(i))
                  for i in range(capacity))
    lines = (LineInfo("default", capacity, sum(1 for a in attempts if _runs.is_running(a)), slots),)

    readings = _plan.latest(kernel_dir)
    totals: dict = {}
    for a in attempts:
        for c in a.get("calls", []):
            fam = _supply.program(_plan.call_program(c)).family
            n, secs, tok = totals.get(fam, (0, 0.0, {}))
            totals[fam] = (n + 1, secs + float(c.get("seconds") or 0), _plan.add_tokens(tok, _plan.call_tokens(c)))
    quota = []
    for fam in sorted(set(readings) | set(totals)):
        r = readings.get(fam)
        n, secs, tok = totals.get(fam, (0, 0.0, {}))
        quota.append(QuotaInfo(fam, tuple(WindowInfo(name, float(w["used_percent"]), w.get("resets_at"))
                                          for name, w in sorted(_plan.now_windows(r).items())),
                               r.get("at") if r else None, n, round(secs, 2), tuple(sorted(tok.items()))))
    return Progress(tuple(runs), questions, lines, tuple(quota))
