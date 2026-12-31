"""Usage and limits by subscription plan (protected Kernel, locked Order #38).

SIA's instances run on the user's subscription plan. The dollar figure Claude Code reports is only a conversion at
public prices; the user does not pay by it. What the user wants to see is "how much plan usage is used, when it
resets, how many calls, how long it really ran". So:
- each call records both programs' own usage readings (the latest before the call, and this one after it) and tokens;
- limits are set by plan: stop and wait for the reset once a window reaches some percentage; at most this many
  percentage points of rise in one Run;
- what the user sees speaks only of plan usage, never dollars (the dollar figures stay in the internal records).

Where each program's readings come from (measured, see git show 1fb9759:docs/research/plan-usage-measurements.md):
- Claude Code: `--output-format stream-json` has a `rate_limit_event` every time; `rate_limit_info.unifiedWindows`
  holds each window's reading (utilization 0 to 1, resetsAt in seconds); a `status` other than allowed means the
  plan usage is used up. This call's tokens are in the result line's `model_usage_since_last_result` (per model,
  subagents included).
- Codex: the `codex exec --json` event stream has only tokens (usage of turn.completed, where cached_input_tokens is
  the part of input_tokens read from cache). The usage readings are in its own session records
  (token_count events in CODEX_HOME/sessions/.../rollout-*<session id>.jsonl, rate_limits.primary / secondary:
  used_percent 0 to 100, window_minutes, resets_at in seconds).

Readings cover the whole account (usage outside SIA, and others' usage while several Runs go on at once, count
too). So "how much one Run raised the usage" errs high: with several running at once, each counts the others' share.

Kernel store: kernel/state/plan.json, {program: latest reading}, written only by the Kernel.
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from kernel import filelock, supply
from kernel.limits import ConfigError

WINDOW_PLAIN = {"five_hour": "five-hour window", "seven_day": "seven-day window", "seven_day_opus": "seven-day window (Opus)",
                "seven_day_sonnet": "seven-day window (Sonnet)"}
CODEX_WINDOW = {300: "five_hour", 10080: "seven_day"}

# The per-Run limit (ADR-0021): how many calls each program may make in one Run at most. Used when the config leaves it
# out, so there is always a limit. In live use one Run made at most 36 calls (2026-12-09). Plan usage readings are
# only shown to a person; no decision uses them.
DEFAULT_PER_ATTEMPT_CALLS = 80
# With the plan usage used up and no known reset time, try again after this long (if still used up, it stops and waits again).
RETRY_SECONDS = 15 * 60
# The latest reset a reading may name: the longest real plan window is seven days (Claude Code's seven_day windows,
# Codex's 10080-minute one), so a real reset is at most that far ahead; the hour on top allows for clocks that
# disagree. A reading is not trusted past it: Codex's comes from files under its CODEX_HOME, which the agent in the
# sandbox can write, so without this bound an agent could pause Codex for good (ADR-0017, 2026-12-13 addendum).
LONGEST_WAIT_SECONDS = 7 * 24 * 3600 + 3600


def _family(call: dict) -> str:
    """The supplier a recorded call counts toward; "" for a call recorded without its program."""
    return supply.program(call["program"]).family if call.get("program") else ""


def call_program(call: dict) -> str:
    """The program a recorded call ran, as the reports count it: calls recorded before #95 name none and were Claude
    Code's. (The per-attempt cap counts only calls that name their program: _family.)"""
    return call.get("program") or "claude-code"


# ====================================================================== readings


def _windows_claude(info: dict) -> dict[str, dict]:
    out = {}
    for name, w in (info.get("unifiedWindows") or {}).items():
        if isinstance(w, dict) and isinstance(w.get("utilization"), (int, float)):
            out[str(name)] = {"used_percent": round(float(w["utilization"]) * 100, 2),
                              "resets_at": int(w["resetsAt"]) if isinstance(w.get("resetsAt"), (int, float)) else None}
    if not out and isinstance(info.get("utilization"), (int, float)):  # the older form: only one window
        out[str(info.get("rateLimitType") or "window")] = {
            "used_percent": round(float(info["utilization"]) * 100, 2),
            "resets_at": int(info["resetsAt"]) if isinstance(info.get("resetsAt"), (int, float)) else None}
    return out


def claude_reading(stdout: str) -> dict | None:
    """The reading of the last rate_limit_event of this Claude Code call: {"status", "windows": {name: {used_percent, resets_at}}}."""
    last = None
    for line in filelock.json_lines(stdout):
        if "rate_limit" not in line:
            continue
        try:
            ev = json.loads(line)
        except ValueError:
            continue
        if isinstance(ev, dict) and ev.get("type") == "rate_limit_event" and isinstance(ev.get("rate_limit_info"), dict):
            last = ev["rate_limit_info"]
    if last is None:
        return None
    resets = last.get("resetsAt")
    return {"status": str(last.get("status") or ""), "windows": _windows_claude(last),
            "resets_at": int(resets) if isinstance(resets, (int, float)) else None}


def codex_reading(codex_home: Path, session: str) -> dict | None:
    """The usage reading of the last token_count event in a Codex session record."""
    sessions = Path(codex_home) / "sessions"
    if not session or not sessions.is_dir() or sessions.is_symlink():
        return None
    last = None
    for f in sorted(sessions.rglob(f"*{session}*.jsonl")):
        if f.is_symlink() or not f.is_file():
            continue
        for line in filelock.json_lines(f.read_text(errors="replace")):
            if "rate_limits" not in line:
                continue
            try:
                ev = json.loads(line)
            except ValueError:
                continue
            pl = ev.get("payload") if isinstance(ev, dict) else None
            if isinstance(pl, dict) and pl.get("type") == "token_count" and isinstance(pl.get("rate_limits"), dict):
                last = pl["rate_limits"]
    if last is None:
        return None
    windows, soonest = {}, None
    for key in ("primary", "secondary"):
        w = last.get(key)
        if not isinstance(w, dict) or not isinstance(w.get("used_percent"), (int, float)):
            continue
        minutes = w.get("window_minutes")
        name = CODEX_WINDOW.get(minutes, f"{minutes}_minutes" if minutes else key)
        resets = w.get("resets_at")
        if not isinstance(resets, (int, float)) and isinstance(w.get("resets_in_seconds"), (int, float)):
            resets = time.time() + w["resets_in_seconds"]  # what older versions wrote
        windows[name] = {"used_percent": round(float(w["used_percent"]), 2),
                         "resets_at": int(resets) if isinstance(resets, (int, float)) else None}
        if windows[name]["resets_at"] and windows[name]["used_percent"] >= 100:
            soonest = min(soonest or windows[name]["resets_at"], windows[name]["resets_at"])
    reached = last.get("rate_limit_reached_type")
    return {"status": "rejected" if reached else "allowed", "windows": windows, "resets_at": soonest}


def claude_tokens(stdout: str) -> dict | None:
    """This call's tokens (subagents included), split into "input / cache read / cache write / output"."""
    final = None
    for line in filelock.json_lines(stdout):
        if '"result"' not in line:
            continue
        try:
            ev = json.loads(line)
        except ValueError:
            continue
        if isinstance(ev, dict) and ev.get("type") == "result":
            final = ev
    if final is None:
        return None
    by_model = final.get("model_usage_since_last_result")
    if isinstance(by_model, dict) and by_model:
        get = lambda key: sum(int(m.get(key) or 0) for m in by_model.values() if isinstance(m, dict))  # noqa: E731
        return {"input": get("inputTokens"), "cache_read": get("cacheReadInputTokens"),
                "cache_write": get("cacheCreationInputTokens"), "output": get("outputTokens")}
    u = final.get("usage")
    if isinstance(u, dict):
        return {"input": int(u.get("input_tokens") or 0), "cache_read": int(u.get("cache_read_input_tokens") or 0),
                "cache_write": int(u.get("cache_creation_input_tokens") or 0),
                "output": int(u.get("output_tokens") or 0)}
    return None


def codex_tokens(usage: dict | None) -> dict | None:
    """Codex's input_tokens include the part read from cache (cached_input_tokens): record it apart."""
    if not usage:
        return None
    total_in, cached = int(usage.get("input_tokens") or 0), int(usage.get("cached_input_tokens") or 0)
    return {"input": max(total_in - cached, 0), "cache_read": cached,
            "cache_write": int(usage.get("cache_write_input_tokens") or 0),
            "output": int(usage.get("output_tokens") or 0),
            "reasoning": int(usage.get("reasoning_output_tokens") or 0)}


def call_tokens(call: dict) -> dict | None:
    """A recorded call's tokens (#38: input / cache read / cache write / output, and reasoning); an older Codex call
    recorded only its own usage."""
    if call.get("tokens"):
        return call["tokens"]
    return codex_tokens(call.get("usage")) if call.get("usage") else None


def bounded(reading: dict | None, now: float | None = None) -> dict | None:
    """reading with every reset time it names at most LONGEST_WAIT_SECONDS from now (now: the time, else the clock)."""
    if not reading:
        return reading
    latest_reset = int((time.time() if now is None else now) + LONGEST_WAIT_SECONDS)

    def cut(w: dict) -> dict:
        t = w.get("resets_at")
        return {**w, "resets_at": latest_reset} if isinstance(t, (int, float)) and t > latest_reset else w
    windows = reading.get("windows")
    return {**cut(reading), **({"windows": {name: cut(w) if isinstance(w, dict) else w for name, w in windows.items()}}
                               if isinstance(windows, dict) else {})}


def exhausted(reading: dict | None) -> bool:
    """The reading says the plan usage is used up (this program takes no more work)."""
    if not reading:
        return False
    if reading.get("status") not in GOOD_STATUS:
        return True
    return any(w["used_percent"] >= 100 for w in reading.get("windows", {}).values())


# ====================================================================== Kernel store


def _file(kernel_dir: Path) -> Path:
    return Path(kernel_dir) / "state" / "plan.json"


def latest(kernel_dir: Path) -> dict[str, dict]:
    """{program: latest reading (with at: when it was recorded, in seconds)}."""
    try:
        data = json.loads(_file(kernel_dir).read_text())
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def save(kernel_dir: Path, program: str, reading: dict) -> None:
    with filelock.rewriting(_file(kernel_dir), lambda: latest(kernel_dir)) as data:
        data[program] = {**reading, "at": int(time.time())}


def now_windows(reading: dict | None, at: float | None = None) -> dict[str, dict]:
    """Each window of a reading as it is now: a window past its reset time counts as 0."""
    at = time.time() if at is None else at
    out = {}
    for name, w in ((reading or {}).get("windows") or {}).items():
        reset = w.get("resets_at")
        out[name] = {**w, "used_percent": 0.0 if reset and reset <= at else w["used_percent"]}
    return out


# ====================================================================== limits


@dataclass(frozen=True)
class PlanLimit:
    per_attempt_calls: int  # how many calls this program may make in one Run at most


# The earlier form (stop at a window percentage) is gone (ADR-0021): an old config that has these keys is no error; they are ignored.
RETIRED_KEYS = ("stop_at_percent", "per_attempt_points")


def load_limits(raw: dict) -> dict[str, PlanLimit]:
    """plan_limits in the Kernel config: {"claude-code": {"per_attempt_calls": 60}, "codex": {...}}. Left out, the defaults apply."""
    spec = raw.get("plan_limits", {}) if isinstance(raw, dict) else {}
    if not isinstance(spec, dict):
        raise ConfigError("SIA did not start: plan_limits in the Kernel config must be written as "
                          "{\"claude-code\": {\"per_attempt_calls\": 60}, \"codex\": {...}}.")
    out = {}
    for program in sorted({p.family for p in supply.PROGRAMS.values()}):  # every supplier family in the program table
        one = spec.get(program, {})
        if not isinstance(one, dict):
            raise ConfigError(f"SIA did not start: plan_limits.{program} in the Kernel config must be a set of settings.")
        v = one.get("per_attempt_calls", DEFAULT_PER_ATTEMPT_CALLS)
        if isinstance(v, bool) or not isinstance(v, int) or v < 1:
            raise ConfigError(f"SIA did not start: plan_limits.{program}.per_attempt_calls in the Kernel config is {v!r}. "
                              "It must be a whole number of 1 or more (how many calls this program may make in one Run at most).")
        out[program] = PlanLimit(v)
    return out


def attempt_rise(a: dict, program: str) -> float:
    """How many percentage points this Run raised this program's usage: the sum of reading differences before and
    after each call, for the window that rose most. A call with no reading before it (the first reading of this
    program) does not count; if a window reset between two readings, the reading after counts whole (errs high)."""
    rise: dict[str, float] = {}
    for c in a.get("calls", []):
        q = c.get("quota") or {}
        if _family(c) != program or not q.get("after"):
            continue
        before = (q.get("before") or {}).get("windows", {})
        for name, w in q["after"].get("windows", {}).items():
            b = before.get(name)
            if b is None:
                continue
            delta = w["used_percent"] - b["used_percent"] if b.get("resets_at") == w.get("resets_at") \
                else w["used_percent"]
            rise[name] = rise.get(name, 0.0) + max(delta, 0.0)
    return round(max(rise.values(), default=0.0), 2)


GOOD_STATUS = (None, "", "allowed", "allowed_warning")


def nothing_came(tokens: dict | None) -> bool:
    """Whether the model gave nothing in a call with these tokens: it was a wait for a service, not work. None: nobody knows."""
    return tokens is not None and not tokens.get("output")


def attempt_block(a: dict, program: str, limit: PlanLimit) -> str:
    """This program has reached its call limit in this Run: returns the reason in plain words, or an empty string if not. A failed
    call in which nothing came does not count: a Run that waits for its model service makes one now and then, for as long as it takes."""
    calls = sum(1 for c in a.get("calls", []) if _family(c) == program and (c.get("outcome") == "ok" or not nothing_came(c.get("tokens"))))
    if calls >= limit.per_attempt_calls:
        return (f"This Run has called {supply.program(program).family_plain} {calls} times, which is the per-Run limit "
                f"(Kernel config plan_limits.{program}.per_attempt_calls, now {limit.per_attempt_calls}).")
    return ""


# ====================================================================== words for a person


def when(ts: float | None) -> str:
    if not ts:
        return "the reset time"
    return datetime.fromtimestamp(ts).astimezone().strftime("%m-%d %H:%M ")


def window_text(reading: dict | None) -> str:
    windows = now_windows(reading)
    if not windows:
        return "no readings yet"
    return ", ".join(f"{WINDOW_PLAIN.get(n, n)} {w['used_percent']:.0f}% used"
                     + (f" (resets at {when(w['resets_at']).strip()})" if w.get("resets_at") else "")
                     for n, w in sorted(windows.items()))


def tokens_text(t: dict) -> str:
    parts = [f"input {t.get('input', 0)}"]
    if t.get("cache_read"):
        parts.append(f"cache read {t['cache_read']}")
    if t.get("cache_write"):
        parts.append(f"cache write {t['cache_write']}")
    parts.append(f"output {t.get('output', 0)}")
    if t.get("reasoning"):
        parts.append(f"of which reasoning {t['reasoning']}")
    return ", ".join(parts)


def add_tokens(total: dict, t: dict | None) -> dict:
    for k, v in (t or {}).items():
        total[k] = total.get(k, 0) + int(v)
    return total


def status_line(kernel_dir: Path) -> str:
    """One line of sia status: how much of each program's plan is used now, and when it resets."""
    data = latest(kernel_dir)
    if not data:
        return ""
    return "Plan usage (whole account): " + "; ".join(f"{supply.program(p).family_plain} {window_text(r)}"
                                       for p, r in sorted(data.items())) + "."
