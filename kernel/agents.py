"""Agent adapters (the test seam): how the Kernel starts an agent, and how it reads the result and cost from its output.

This file belongs to the Kernel: the Kernel works out the per-call budget and passes it in; the adapter only puts it on
the command line. How cost is read lives here too, and SIA cannot change it, so SIA cannot under-report its cost.
Spec #1 gives "how to hand out work, how to read results" to SIA's own part. For now only "read results and cost" is
here; that part moves out when the Workflow (locked Order #14) really needs to read more.

Adapters:
- claude-code: the real Claude Code; its arguments and model are fixed here (claude_argv), always with --max-budget-usd;
- codex: the real Codex (#95, ADR-0017); its arguments and model are fixed here too (codex_argv);
- opencode: OpenCode (ADR-0030); which program and model it uses are in the Kernel config's "opencode"; Linux only for now;
- mcode: MiniMax Code's CLI, headless; which Node.js, program file, data directory and model it uses are in the Kernel
  config's "mcode"; macOS only for now;
- fake / fake-codex / fake-opencode: free fake agents (kernel/fake_agent.py). They run the behavior the Kernel config
  writes for each role, and print the same format as Claude Code, Codex and OpenCode, so the same code reads them.

Each adapter's launch() writes one start as data (launcher.Launch): the command line, plus what it needs beyond the base
sandbox, picked by name only from launcher's GRANTS and SECRETS; launcher writes the rules themselves. The Kernel runs it
in the same sandbox (kernel/sandbox_run.py) and always keeps the credentials. A Run's implementer and reviewer may come
from different programs: the Kernel config says, per slot, which program each role uses (Team).

Whether a program can start now each adapter answers the same way (Unready: why not, what a person does, until when):
unready() for its set-up and stored login on this machine (config.startable, the core review), capped() for what a Run
may still use of it (gates.plan_gate). The Kernel's own holds (a used-up quota, a failure streak, a broken login) stay
in kernel/gates.py and kernel/login_check.py.
"""

from __future__ import annotations

import contextlib
import dataclasses
import email.utils
import http.client
import json
import os
import re
import shlex
import socket
import socketserver
import ssl
import stat
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal
from http.server import BaseHTTPRequestHandler
from typing import Callable, Iterator, Protocol
from pathlib import Path
from urllib.parse import urlsplit

from kernel import claude_login, doing, egress, filelock, gemini, kernel_line, launcher, plan_usage, supply
from kernel.limits import ConfigError
from kernel.records import brief, now, once, wiped

FAKE_AGENT_SOURCE = Path(__file__).with_name("fake_agent.py")


@dataclass(frozen=True)
class Writes:
    """How often a program's own tools wrote a file where the call may write, how often they were not let, and why not the last
    time. Nobody else says so when it is each time: the agent gets by with a shell, and now and then its work is lost."""
    made: int = 0
    refused: int = 0
    why: str = ""


@dataclass(frozen=True)
class CallOutcome:
    ok: bool
    # total_cost_usd in the result line: the whole session's cost so far (sub-agents included), not this call's.
    # On a resumed session Claude Code reports the running total (measured and pinned by tests/test_live_claude.py
    # item 4); SessionLedger works out what this call cost. None: no result line (stopped, timed out), cost unknown.
    session_total_usd: Decimal | None
    output: str
    session_id: str = ""  # the session id; the question channel hands the answer back to that session (locked Order #14)
    model: str = ""       # the model this call really used (the modelUsage Claude Code reports, sub-agents included)
    usage: dict | None = None  # the usage Codex reports (input, cached and output tokens); Claude Code's is not here
    # Plan usage (#38, kernel/plan_usage.py): this call's tokens (input / cache read / cache write / output / reasoning),
    # and the quota readings before and after the call {"before": ..., "after": ...}. The Kernel adds them after the call.
    tokens: dict | None = None
    quota: dict | None = None
    # What the Kernel needs to know without knowing the supplier (the adapter's outcome and calls.call set them):
    # what stopped a call that was not the work's fault, and the program's plan reading after the call.
    stop: Quota | Login | Cap | Unavailable | Gone | None = None
    # What a person can do about a failed call, in plain words, when its cause is known; "" when it is not.
    fix: str = ""
    # The program itself said what ended the call, and it was not its model service: the gateway's count of answers
    # does not overrule it (Gateway.ended_by). turned_down: the service was there and refused the request, or gave something that is no
    # answer, for no reason that SIA knows.
    own_cause: bool = False
    turned_down: bool = False
    reading: dict | None = None
    # What the program itself reported as the error (Claude Code's error result, a Codex or OpenCode error event),
    # never the agent's own words: the only text a stop is read from.
    error: str = ""
    # How many of the agent's tool calls named a file of the pstack copy (claude_tool_calls_under); None when the
    # program's output does not show its tool calls.
    pstack_reads: int | None = None
    # Why the pstack guide the prompt names could not be read in the call's sandbox (calls.closed_guide); "" when it was.
    pstack_unreadable: str = ""
    # None when none of its tools was to write a file, or the program's output does not show it.
    writes: Writes | None = None
    # What cut the call short while its session is sound and can go on from there (step.once_more): "reply", the model's last one
    # grew too long and is lost, or "turns", it had used up those of one call. "" when nothing did.
    cut: str = ""

    def __post_init__(self) -> None:
        if self.ok and self.stop is not None:
            raise ValueError("a call that went through has no stop")

    def seen(self) -> dict:
        """What the call's record says of what its agent did: pstack_reads when they were counted, pstack_unreadable when it
        was, writes when there were any, with the time, because the calls of two Runs go on side by side."""
        return {**({} if self.pstack_reads is None else {"pstack_reads": self.pstack_reads}),
                **({"pstack_unreadable": self.pstack_unreadable} if self.pstack_unreadable else {}),
                **({"writes": {**dataclasses.asdict(self.writes), "at": now()}} if self.writes else {})}


@dataclass(frozen=True)
class Quota:
    """The program's plan quota is used up (#95, #38), or the model gateway's daily cap or its upstream's quota refusal
    (ADR-0030, ADR-0035): wait, then carry on. until: when to try again, if the program or the gateway said."""
    until: float | None = None
    ending = "quota"


@dataclass(frozen=True)
class Login:
    """The program's login or credentials failed (#22): carry on once its login works again."""
    ending = "login"


@dataclass(frozen=True)
class Cap:
    """The model gateway's token cap for this call or this Run (ADR-0030) ended it: waiting does not help."""
    ending = "quota"


@dataclass(frozen=True)
class Unavailable:
    """The program's model service did not serve it until the program gave up: carry on by itself, as often as it takes
    (ADR-0033). It ends as "error", a word every Kernel this one may be rolled back to can read in a record."""
    ending = "error"


@dataclass(frozen=True)
class Gone:
    """The model this call asks for is not there: the program's endpoint answered so (says_gone), or the program itself does
    not know it (AntigravityAdapter). Another model or address helps, or the model being there again: some gateways say so also while
    what offers it is switched off. As a dict it is the Run's record of it (runs.Paused.for_gone_model), which still_gone reads."""
    program: str   # the gateway program, whose section of the Kernel config names the model and the address
    role: str
    model: str
    base_url: str
    fix: str       # what a person changes, in plain words
    ending = "error"


@dataclass(frozen=True)
class Unready:
    """Why a program cannot start now, the same for every supplier (Adapter.unready, Adapter.capped): what stops it, in
    plain words; what a person does about it ("" when only waiting helps); until when it lasts, when it ends by itself
    then."""
    why: str
    fix: str = ""
    until: float | None = None


usd_arg = launcher.usd_arg


def parse_claude_json(stdout: str, exit_code: int) -> CallOutcome:
    """Read the last result event in Claude Code's `--output-format stream-json` (or json) output.
    With no result event, the session id comes from the init event at the start (a later resume of that session can
    still make up its cost)."""
    final, session = None, ""
    for line in filelock.json_lines(stdout):
        try:
            ev = json.loads(line, parse_float=Decimal)
        except (ValueError, RecursionError):  # not JSON, or a number or a nesting without an end
            continue
        if not isinstance(ev, dict):
            continue
        if ev.get("type") == "result":
            final = ev
        elif ev.get("type") == "system" and ev.get("subtype") == "init" and not session:
            session = str(ev.get("session_id") or "")
    if final is None:
        return CallOutcome(False, None, f"The program gave no result (it exited with code {exit_code}).", session)
    cost = final.get("total_cost_usd", 0)
    cost = cost if isinstance(cost, Decimal) else Decimal(str(cost or 0))
    ok = exit_code == 0 and not final.get("is_error", False)
    usage = final.get("modelUsage")
    model = ",".join(sorted(usage)) if isinstance(usage, dict) else ""
    said = str(final.get("result") or "")  # an error result is Claude Code's own report; otherwise the agent's answer
    return CallOutcome(ok, cost, said, str(final.get("session_id") or session), model,
                       error=said if final.get("is_error") else "")


@dataclass(frozen=True)
class Charge:
    cost_usd: Decimal  # what this call is charged
    note: str = ""     # a plain note when unsure (handled so nothing is under-counted); "" when the count is certain


class SessionLedger:
    """The running total each session of a Run last reported {session id: dollar string} (kept in the Run state;
    only the Kernel writes it).

    This call's cost = this result line's total - the same session's previous result line's total; for a new session,
    the result line's number. When unsure, count more: if the session's earlier total is unknown, or the total went
    down, the result line's whole number counts.
    With no result line the cost is unknown and counts as 0 for now; if the session id is known, a later resume of that
    session makes it up in the difference."""

    def __init__(self, totals: dict[str, str]) -> None:
        self.totals = totals

    def charge(self, outcome: CallOutcome, resumed: str | None) -> Charge:
        total, sid = outcome.session_total_usd, outcome.session_id
        if total is None:
            return Charge(Decimal("0"), "This call gave no result line, so its cost is unknown and counts as 0 for now"
                          + ("; a later resume of this session makes it up in the difference." if sid
                             else ". It may be under-counted."))
        prev = self.totals.get(sid) if sid else None
        note = ""
        if resumed and sid != resumed:
            note = f"Resuming session {resumed[:8]}, Claude Code opened a new session {sid[:8] or '(no id)'}; " \
                   "counted in full as a new session."
        elif resumed and prev is None:
            note = ("This session's earlier total is unknown (an old record, or no result line last time); the result line's "
                    "total counts in full and may be over-counted.")
        if prev is None:
            cost = total
        elif total < Decimal(prev):
            cost = total
            note = f"The session's total ({total}) is smaller than last time ({prev}); this report counts in full and " \
                   "may be over-counted."
        else:
            cost = total - Decimal(prev)
        if sid:
            self.totals[sid] = str(total)
        return Charge(cost, note)


# Where Codex words an HTTP status: "unexpected status 404 Not Found: ...", "HTTP error: 403", "client error (404 ...".
CODEX_STATUS = re.compile(r"(?:\bstatus:? |\bHTTP error: |\bstatus (?:client|server) error \()(\d{3})\b")
CODEX_RECONNECTING = re.compile(r"Reconnecting\.\.\. (\d+)/(\d+) \((.+)\)\Z", re.S)
CUT_OFF_FIX = ("If it keeps happening, check that this machine reaches the internet, and that the proxy the Kernel "
               "config's network names is running.")


def parse_codex_json(stdout: str, exit_code: int) -> CallOutcome:
    """Read the event stream of `codex exec --json`: thread.started gives the session id, the last agent_message is
    the answer, turn.completed carries usage, turn.failed / error mean failure. Codex does not charge in dollars: the
    session's running cost counts as 0 ("unknown" when no session opened).
    A call was cut off from its service when it failed for the same reason as the last try to reconnect Codex allows
    itself. HTTP 4xx is an answer, not an outage: a wrong model name, a request turned down. The first status in the
    reason counts: what follows it is the server's own text."""
    sid, answer, errors, usage, completed, failed, cut_off = "", "", [], {}, False, False, ""
    for line in filelock.json_lines(stdout):
        try:
            ev = json.loads(line)
        except (ValueError, RecursionError):  # not JSON, or a number or a nesting without an end
            continue
        if not isinstance(ev, dict):
            continue
        kind = ev.get("type")
        if kind == "thread.started":
            sid = str(ev.get("thread_id") or "")
        elif kind == "item.completed" and isinstance(ev.get("item"), dict):
            if ev["item"].get("type") != "error":
                cut_off = ""  # it did something: it was connected again
            if ev["item"].get("type") == "agent_message":
                answer = str(ev["item"].get("text") or "")
        elif kind == "turn.completed":
            completed = True
            for key, n in (ev.get("usage") or {}).items():
                if isinstance(n, int):
                    usage[key] = usage.get(key, 0) + n
        elif kind == "turn.failed":
            failed = True
            errors.append(str((ev.get("error") or {}).get("message") or ""))
        elif kind == "error":
            errors.append(str(ev.get("message") or ""))
            if tried := CODEX_RECONNECTING.match(errors[-1]):
                cut_off = tried[3] if tried[1] == tried[2] else ""
    ok = exit_code == 0 and completed and not failed
    error = errors[-1] if errors else ""  # Codex's own error events; the agent's message is not one
    status = CODEX_STATUS.search(cut_off)
    refused = status is not None and status[1].startswith("4")
    stop = Unavailable() if not ok and cut_off and cut_off == error and not refused else None
    if not sid:
        return CallOutcome(False, None, error or "Codex gave no result.", "", "", None, stop=stop, error=error)
    output = answer if ok else (error or answer or "Codex gave no result.")
    return CallOutcome(ok, Decimal("0"), output, sid, "", usage or None, stop=stop, error=error)


def parse_opencode_json(stdout: str, exit_code: int) -> CallOutcome:
    """Read the output of `opencode run --format json`: one {"type", "sessionID", "part"} per line.

    Success needs all three: exit code 0, no error, and reason stop on the last step_finish. The answer is that step's
    text. Tokens are summed over the steps (the main session only). OpenCode does not charge in dollars: cost counts
    as 0."""
    sid, texts, answer, reason, errors, tokens = "", [], "", "", [], {}
    for line in filelock.json_lines(stdout):
        try:
            ev = json.loads(line)
        except (ValueError, RecursionError):
            continue
        if not isinstance(ev, dict):
            continue
        if not sid and isinstance(ev.get("sessionID"), str):
            sid = ev["sessionID"]
        kind, part = ev.get("type"), ev.get("part") if isinstance(ev.get("part"), dict) else {}
        if kind == "step_start":
            texts, reason = [], "unfinished"
        elif kind == "text":
            texts.append(str(part.get("text") or ""))
        elif kind == "step_finish":
            answer, texts, reason = "".join(texts), [], str(part.get("reason") or "")
            for key, n in _opencode_tokens(part.get("tokens")).items():
                tokens[key] = tokens.get(key, 0) + n
        elif kind == "error":
            errors.append(_opencode_error(ev.get("error")))
    ok = exit_code == 0 and not errors and reason == "stop"
    if errors:
        problem = errors[-1]
    elif reason in ("", "unfinished"):
        problem = "OpenCode stopped before it finished (" + (
            "it gave no step's result" if not reason else "its last step did not finish") + ")."
    elif reason != "stop":
        problem = f"OpenCode did not finish (its last step ended with {reason[:40]}, not stop)."
    else:
        problem = f"OpenCode exited with code {exit_code}."
    error = errors[-1] if errors else ""  # OpenCode's own error events
    if not sid:
        return CallOutcome(False, None, problem, tokens=tokens or None, error=error)
    own_cause = not errors and reason in ("length", "content-filter")  # the model answered, and said so itself
    return CallOutcome(ok, Decimal("0"), answer if ok else problem, sid, tokens=tokens or None, error=error, own_cause=own_cause)


def _opencode_tokens(raw) -> dict:
    raw = raw if isinstance(raw, dict) else {}
    cache = raw.get("cache") if isinstance(raw.get("cache"), dict) else {}
    found = {"input": raw.get("input"), "cache_read": cache.get("read"), "cache_write": cache.get("write"),
             "output": raw.get("output"), "reasoning": raw.get("reasoning")}
    return {key: int(n) for key, n in found.items() if isinstance(n, (int, float)) and not isinstance(n, bool)}


def _opencode_error(raw) -> str:
    if isinstance(raw, dict):
        data = raw.get("data") if isinstance(raw.get("data"), dict) else {}
        raw = data.get("message") or raw.get("message") or raw.get("name") or json.dumps(raw, ensure_ascii=False)
    return str(raw or "OpenCode reported an error and gave no reason.")


# How each program says its quota is used up (read only when a call failed, and only in the program's own error
# report: CallOutcome.error). The program that ran out is noted, and new Runs use the other one for now (#95).
QUOTA_EXHAUSTED = re.compile(r"usage limit|hit your (?:[\w-]+ ){0,3}limit|limit reached|out of credits|quota", re.I)


# How each program says its login or credentials failed (likewise only when a call failed, and only in the program's
# own error report, #22). Such a failure is not this Run's fault: the Kernel treats it as a stop (it can be resumed, the
# approval stays) and stops dispatching new work until the login is fixed.
LOGIN_FAILED = re.compile(
    r"Failed to authenticate|Not logged in|Please run /login|OAuth (?:access )?token|can't save to the Keychain"
    r"|setup-token|refresh token|token_revoked|authentication_error|invalid_grant|401 Unauthorized"
    r"|Please log ?in|not logged in|access token could not be refreshed", re.I)
# How Claude Code says that its model service was not there for it, or had no room (likewise).
CLAUDE_CUT_OFF = re.compile(r"Unable to connect|Connection error|timed out|overloaded|temporarily limiting|API Error: (?:5\d\d|429)\b", re.I)
CLAUDE_CUT = re.compile(r"response exceeded the \d+ output token maximum")  # that its model's reply was cut (CallOutcome.cut)
CUT_FIX = "Split the Order into smaller ones."


def can_go_on(session: str, cut: str) -> str:
    """cut, or "" when no session of this name can be asked again: the name goes into a command line and a file name."""
    return cut if launcher.SESSION_ID.fullmatch(session or "") else ""


def _said(out: CallOutcome, reading: dict | None, tokens: dict | None) -> CallOutcome:
    """out with the program's plan reading and tokens, and what the program itself says stopped a failed call: its
    plan quota (the reading says so, or its error report does; the reading's reset time is when to try again) or its
    login; else the stop the parser saw. Only the program's error report counts (out.error): an agent that writes
    "quota" in its answer stops nothing. The reading is bounded first (plan_usage.bounded): it may come from files
    the agent can write."""
    reading = plan_usage.bounded(reading)
    stop = out.stop
    if not out.ok and (plan_usage.exhausted(reading) or QUOTA_EXHAUSTED.search(out.error)):
        stop = Quota((reading or {}).get("resets_at"))
    elif not out.ok and LOGIN_FAILED.search(out.error):
        stop = Login()
    return dataclasses.replace(out, reading=reading, tokens=tokens, stop=stop)


def claude_outcome(stdout: str, exit_code: int) -> CallOutcome:
    """Claude Code's output: its result line, the plan reading and tokens it prints (#38), and how many of its tool
    calls opened the pstack copy."""
    out = _said(parse_claude_json(stdout, exit_code), plan_usage.claude_reading(stdout),
                plan_usage.claude_tokens(stdout))
    if out.stop is None and CLAUDE_CUT_OFF.search(out.error):
        out = dataclasses.replace(out, stop=Unavailable(), fix=CUT_OFF_FIX)
    if out.stop is None and CLAUDE_CUT.search(out.error):
        out = dataclasses.replace(out, fix=CUT_FIX, cut=can_go_on(out.session_id, "reply"))
    return dataclasses.replace(out, pstack_reads=claude_tool_calls_under(stdout, launcher.PLUGINS["pstack"].copy))


def claude_tool_calls_under(stdout: str, root: Path) -> int:
    """How many tool calls in Claude Code's stream name a path under root, in any argument (Read's file_path, a Bash
    command, a Grep or Glob path). Every assistant tool call in the stream counts: a sub-agent's too, when the stream
    carries it (parent_tool_use_id). An indicator, not a proof: an agent can name the path without reading the file,
    or read it by a path that does not name the copy (after a cd, through a link)."""
    n = 0
    for line in filelock.json_lines(stdout):
        if '"tool_use"' not in line:
            continue
        try:
            ev = json.loads(line)
        except (ValueError, RecursionError):  # not JSON, or a number or a nesting without an end
            continue
        content = (ev.get("message") or {}).get("content") if isinstance(ev, dict) and ev.get("type") == "assistant" \
            else None
        n += sum(1 for c in content if isinstance(c, dict) and c.get("type") == "tool_use"
                 and str(root) in json.dumps(c.get("input"), ensure_ascii=False)) if isinstance(content, list) else 0
    return n


def codex_outcome(inst: launcher.Instance, stdout: str, exit_code: int) -> CallOutcome:
    """Codex's output; its plan reading is in the session it wrote under its CODEX_HOME (#38)."""
    out = parse_codex_json(stdout, exit_code)
    out = _said(out, plan_usage.codex_reading(codex_home(inst), out.session_id), plan_usage.codex_tokens(out.usage))
    if isinstance(out.stop, Unavailable):
        out = dataclasses.replace(out, output=f"Its last try to reconnect failed: {out.output}.", fix=CUT_OFF_FIX)
    return out


def opencode_outcome(stdout: str, exit_code: int) -> CallOutcome:
    """OpenCode's output. It prints no plan reading; its tokens are the main session's (calls.call counts the
    gateway's instead: sub-agents included)."""
    out = parse_opencode_json(stdout, exit_code)
    return _said(out, None, out.tokens)


def parse_mcode_json(stdout: str, exit_code: int) -> CallOutcome:
    """Read the one ExecResult that mcode exec --output-format json prints: a call went through only with exit code 0
    and status succeeded; its output is the answer, its sessionId the session, its usage this call's tokens
    (totalTokens counts the cache reads again, so it is not used). MiniMax Code does not charge in dollars: the cost
    counts as 0 ("unknown" when no session opened). A failure says the status and the exit code; why it failed is on
    standard error (mcode_outcome)."""
    result = None
    for line in filelock.json_lines(stdout):
        if not line.startswith("{"):
            continue
        try:
            ev = json.loads(line)
        except (ValueError, RecursionError):
            continue
        if isinstance(ev, dict) and ev.get("type") == "exec.result":
            result = ev
    if result is None:
        return CallOutcome(False, None, f"MiniMax Code gave no result (it exited with code {exit_code}).")
    status = str(result.get("status") or "")
    ok = exit_code == 0 and status == "succeeded"
    sid = str(result.get("sessionId") or "")
    model = result.get("model") if isinstance(result.get("model"), dict) else {}
    usage = result.get("usage") if isinstance(result.get("usage"), dict) else {}
    tokens = {key: int(n) for key, n in (("input", usage.get("inputTokens")), ("cache_read", usage.get("cacheReadTokens")),
                                         ("output", usage.get("outputTokens")))
              if isinstance(n, (int, float)) and not isinstance(n, bool)}
    said = str(result.get("output") or "")
    if not ok:
        said = (f"MiniMax Code did not finish (status {status or 'unknown'}, exit code {exit_code})."
                + (f" Its last words: {said}" if said else ""))
    return CallOutcome(ok, Decimal("0") if sid else None, said, sid, str(model.get("modelId") or ""),
                       tokens=tokens or None)


MCODE_FAILED = "mcode exec failed:"
MCODE_FAILURE_MAX = 500  # characters of its reason kept in the record


def mcode_failure(stderr: str) -> str:
    """Why MiniMax Code says a call failed, as it wrote it: the last line of its standard error when that line is its
    own report, `mcode exec failed: <why>` (#929); else "". Only the last line counts: it is the program's last word as
    it exits, after anything a command it ran may have printed."""
    lines = stderr.strip().splitlines()
    last = lines[-1].strip() if lines else ""
    return last[len(MCODE_FAILED):].strip() if last.startswith(MCODE_FAILED) else ""


def mcode_outcome(stdout: str, exit_code: int, stderr: str = "") -> CallOutcome:
    """MiniMax Code's output. It prints no plan reading. A failed call's reason is its own report on standard error
    (mcode_failure): the record says it, and it is the error a quota or login stop is read from. Exit code 3 is its own
    "configuration error" (no login, a login it cannot use, a wrong model name): a person must put it right before any
    Run can go on, so it is read as a login stop whatever the reason says."""
    out = parse_mcode_json(stdout, exit_code)
    if not out.ok and (why := mcode_failure(stderr)):
        out = dataclasses.replace(out, output=f"{out.output} It said: {wiped(why, MCODE_FAILURE_MAX)}",
                                  error=why[:MCODE_FAILURE_MAX])
    out = _said(out, None, out.tokens)
    if not out.ok and exit_code == 3 and out.stop is None:
        out = dataclasses.replace(out, stop=Login())
    return out


# Wording in the orchestration protocol that holds only for Claude Code; a Codex instance's prompt converts it (#95
# item 4).
SKILL_PREFIX = "/mattpocock-skills:"
MATTPOCOCK_SKILLS = launcher.PLUGINS["mattpocock-skills"].copy / "skills"
_SKILLS_NOTE = (f"Where they start a skill with /mattpocock-skills:<skill>, read that skill's file and follow it; the files "
                f"are {MATTPOCOCK_SKILLS}/<category>/<skill>/SKILL.md, read-only.)\n\n")
CODEX_PREAMBLE = ("(Kernel note: you are Codex; the instructions below were written for Claude Code too. Where they mention "
                  "the Agent tool or subagents, you have none: do those steps yourself, one after another. " + _SKILLS_NOTE)
OPENCODE_PREAMBLE = ("(Kernel note: you are OpenCode; the instructions below were written for Claude Code too. Where they "
                     "mention the Agent tool or subagents, use your own task tool. " + _SKILLS_NOTE)
MCODE_PREAMBLE = ("(Kernel note: you are MiniMax Code; the instructions below were written for Claude Code too. Where they "
                  "mention the Agent tool or subagents, use your own task tool, in the foreground: this headless run ends "
                  "when your turn ends and nothing notifies you afterwards, so never end a turn while a subagent or a "
                  "command you started is still running in the background. Wait for it in this turn, then write what the "
                  "instructions ask you to write. " + _SKILLS_NOTE)


# A program whose instances get a pstack copy of their own, and the folder under the instance's home it is written to.
# The Kernel's copy opens in every sandbox, but the macOS sandbox does not let an instance look up the folders above it,
# so a file reader that resolves a path before it opens it is refused there: Cursor's is (measured 2026-12-22 on
# cursor-agent 2.0.21), MiniMax Code's has not been measured. Every folder above an instance's home can be looked up.
# Claude Code and Codex open the path as it is and read the Kernel's copy, which no instance can change.
CURSOR_PLUGIN_DIR = "pstack-0f15c51a"  # where cursor-agent finds the copy as a plugin too (cursor_plugin_files)
OWN_PSTACK = {"cursor": f".grok/installed-plugins/{CURSOR_PLUGIN_DIR}", "mcode": "pstack",
              "antigravity": ".gemini/config/plugins/pstack"}


def pstack_dir(inst: launcher.Instance) -> Path:
    """The pstack folder this instance is told to read: what {pstack} in its prompt stands for (calls.with_paths)."""
    own = OWN_PSTACK.get(inst.program)
    return inst.home / own if own else launcher.PLUGINS["pstack"].copy


def own_pstack_files(inst: launcher.Instance) -> tuple[tuple[tuple[str, str], ...], tuple[str, ...]]:
    """Launch.files and Launch.executable that write the instance's own pstack copy (OWN_PSTACK): every file of the
    Kernel's copy, and those it ships executable, which a skill runs by path. The home is wiped before each call, so each
    launch writes them again. A .DS_Store Finder made in the copy is left out: it is not skill content and not text."""
    copy, folder = launcher.PLUGINS["pstack"].copy, OWN_PSTACK[inst.program]
    held = [(f"{folder}/{p.relative_to(copy).as_posix()}", p) for p in sorted(copy.rglob("*"))
            if p.is_file() and p.name not in launcher.PLUGIN_COPY_IGNORED]
    return (tuple((rel, p.read_text(encoding="utf-8")) for rel, p in held),
            tuple(rel for rel, p in held if p.stat().st_mode & 0o111))


def codex_prompt(prompt: str, resumed: bool, preamble: str = CODEX_PREAMBLE) -> str:
    """Turn `/mattpocock-skills:<skill> args` into "read this skill's instruction file and follow it"; a new session gets
    the Kernel's note in front."""
    if prompt.startswith(SKILL_PREFIX):
        rest = prompt[len(SKILL_PREFIX):].split(None, 1)
        skill, args = (rest[0], rest[1] if len(rest) > 1 else "") if rest else ("", "")
        found = sorted(MATTPOCOCK_SKILLS.glob(f"*/{skill}/SKILL.md")) if skill else []
        if found:
            prompt = (f"Use skill {skill}: read {found[0]} in full and follow it (the other files it names are in "
                      f"{found[0].parent}).\nThe skill's arguments: {args}").rstrip()
    return prompt if resumed else preamble + prompt


# ====================================================================== command lines and models (fixed here)



def codex_binary() -> Path:
    """Codex itself (launcher.find; supply.Program.known names the ChatGPT app's copy: its codex-cli/bin/codex is only
    a shell script that forwards there, so the Kernel starts the binary directly)."""
    return launcher.program_file("codex")


# The implementer and the reviewer use different model tiers (spec #1 "reduce same-model blind spots", item 5).
MODELS = {
    "implementer": "sonnet",
    "reviewer": "opus",
    launcher.TRIAGE: "opus",
    launcher.KEEPER: "opus",
}
# As with Claude, the implementer uses the fast tier and the reviewer the strongest (the plan's model notes:
# "go-to model for coding" and "most capable model for complex coding").
CODEX_MODELS = {
    "implementer": "gpt-6.2-sol",
    "reviewer": "gpt-6.2-astra",
    launcher.TRIAGE: "gpt-6.2-astra",
    launcher.KEEPER: "gpt-6.2-astra",
}
# The Kernel config's models replaces the tiers above (checked_models checks it, use_models records it). An instance
# cannot change it: this table lives only in the Kernel process.
MODEL_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/@+-]{0,99}")
_configured_models: dict = {}


def checked_models(value) -> dict:
    """The Kernel config's models: the model each Claude Code instance runs, by role and by Station. Raises
    ConfigError when it is written wrong.

    {"implementer": "name", "reviewer": "name", "triage": "name", "keeper": "name", "stations": {"station": "name"}},
    all optional; a role not written uses its tier in MODELS. Station names are in the Line; an entry for a Station
    wins over one for a role."""
    if value is None:
        return {}
    hint = "must look like {\"implementer\": \"model\", \"reviewer\": \"model\", \"stations\": {\"station\": \"model\"}}"
    if not isinstance(value, dict):
        raise ConfigError(f"SIA did not start: the Kernel config's models {hint}.")
    stations = value.get("stations", {})
    if not isinstance(stations, dict):
        raise ConfigError(f"SIA did not start: the Kernel config's models.stations {hint}.")
    codex = value.get("codex", {})
    if not isinstance(codex, dict):
        raise ConfigError(f"SIA did not start: the Kernel config's models.codex must look like "
                          f"{{\"implementer\": \"model\", \"reviewer\": \"model\"}}.")
    roles = {k: v for k, v in value.items() if k not in ("stations", "codex")}
    for where, table in (("models", roles), ("models.stations", stations), ("models.codex", codex)):
        for key, name in table.items():
            if where != "models.stations" and key not in MODELS:
                raise ConfigError(f"SIA did not start: the Kernel config's {where} has {key!r}, which it does not know; it knows "
                                  f"only {sorted(MODELS)}{', stations and codex' if where == 'models' else ''}.")
            if not isinstance(name, str) or not MODEL_NAME.fullmatch(name):
                raise ConfigError(f"SIA did not start: in the Kernel config's {where}, the model name of {key!r} is {name!r}; it "
                                  f"{hint}.")
    return {"roles": roles, "stations": dict(stations), "codex": dict(codex)}


def use_models(checked: dict) -> None:
    _configured_models.clear()
    _configured_models.update(checked)


def model_for(role: str, station: str = "") -> str:
    """Which model this call uses: the config's entry for the Station, then its entry for the role, then the tier in
    MODELS."""
    by_station = _configured_models.get("stations", {})
    if station and station in by_station:
        return by_station[station]
    return _configured_models.get("roles", {}).get(role) or MODELS[role]


def codex_model_for(role: str) -> str:
    """Which model a Codex instance uses this call: the role's entry in the Kernel config's models.codex, else the one
    in CODEX_MODELS."""
    return _configured_models.get("codex", {}).get(role) or CODEX_MODELS[role]


def claude_argv(inst: launcher.Instance, prompt: str | None, max_budget_usd: Decimal | float,
                resume_session: str | None = None) -> list[str]:
    """max_budget_usd: this call's budget, which the Kernel passes in from what is left; written as is, not rounded.

    resume_session: the session id to resume (session_id in the last round's result event); prompt is the text handed
    back. The session record is in the instance's own config folder (.claude/projects in the fake home folder).

    The tool list comes from launcher.TOOLS_BY_ROLE by role (the keeper only reads material and writes one JSON). Each
    time it first checks every plugin copy the Kernel holds; if one was changed it raises PluginCopyChanged and does
    not start.

    prompt None: the program reads it from its standard input (Linux, ClaudeCodeAdapter.launch)."""
    launcher.verify_plugin_copies()
    return [
        str(launcher.claude_binary()),
        "-p", *((prompt,) if prompt is not None else ()),
        "--output-format", "stream-json", "--verbose",
        "--model", model_for(inst.role, inst.station),
        "--max-budget-usd", usd_arg(max_budget_usd),
        "--permission-mode", "dontAsk",
        "--allowedTools", launcher.TOOLS_BY_ROLE.get(inst.role, launcher.ALLOWED_TOOLS),
        "--setting-sources", "user",
        "--strict-mcp-config",
        "--add-dir", str(inst.attempt_dir),
        *(a for plugin in launcher.PLUGINS.values() for a in ("--plugin-dir", str(plugin.copy))),
        *(("--resume", launcher.checked_session_id(resume_session)) if resume_session else ()),
    ]


def codex_argv(inst: launcher.Instance, prompt: str, resume_session: str | None = None) -> list[str]:
    """Codex's command line (fixed).

    - --ignore-user-config, --ignore-rules: read no settings or rules in CODEX_HOME (not even ones the instance wrote);
    - -s danger-full-access: turns off Codex's own sandbox. On macOS it also uses sandbox-exec, and a process already in
      a sandbox cannot nest another (measured: sandbox_apply: Operation not permitted), so with it on every Codex
      command fails. The instance still runs wholly in the Kernel's sandbox, whose rules decide what it can reach; this
      widens nothing (ADR-0017);
    - approval_policy=never: unattended, it never stops to wait for a person's approval;
    - no per-call budget argument: Codex does not charge in dollars (how usage is counted: #38); the Kernel handles
      timeouts, the time limit and stops."""
    opts = ["--json", "--skip-git-repo-check", "--ignore-user-config", "--ignore-rules",
            "-s", "danger-full-access", "-c", 'approval_policy="never"',
            "-m", codex_model_for(inst.role), "-C", str(inst.write_zone)]
    if resume_session:
        return [str(codex_binary()), "exec", *opts, "resume", launcher.checked_session_id(resume_session), prompt]
    return [str(codex_binary()), "exec", *opts, prompt]


def codex_logged_in(login_dir: Path) -> bool:
    """SIA's own Codex login is there (launcher.login_stored: a regular file, nothing an instance left in its place)."""
    return launcher.login_stored(login_dir, CODEX_LOGIN)


def codex_login_command(login_dir: Path) -> str:
    return f"CODEX_HOME={login_dir} {codex_binary()} login"


# ====================================================================== one start of each program (launcher.Launch)

CLAUDE_TOKEN = "claude-token"  # launcher.SECRETS
CODEX_LOGIN = "codex-login"    # launcher.SECRETS: SIA's own Codex login, linked into CODEX_HOME
CODEX_GRANTS = ("codex-preferences", "security-server")  # launcher.GRANTS


def codex_home(inst: launcher.Instance) -> Path:
    """The instance's CODEX_HOME: the Kernel's empty config.toml and the links to SIA's own Codex login."""
    return inst.home / launcher.SECRETS[CODEX_LOGIN].at


# Where each program family keeps its conversations: a path under the instance's home. None: MiniMax Code keeps them in
# its own data directory (mcode.data_dir).
SESSIONS = {"claude-code": ".claude/projects", "codex": ".codex/sessions", "opencode": ".local/share/opencode",
            "cursor": ".grok/agent-host/sessions", "mcode": None, "antigravity": ".gemini/antigravity-cli/conversations"}
CODEX_INDEX = "state*.sqlite*"  # in CODEX_HOME, the database by which Codex finds a conversation
ANTIGRAVITY_NOTES = ".gemini/antigravity-cli/brain"  # a folder for each conversation, with what the agent wrote down in it


def conversations(program: str | None, home: Path) -> list[str]:
    """What stays of an instance's home when its call is over (calls.call_agent), as paths under it: all that resuming a
    session there may keep (Launch.keep). "." is the whole home, for a program that is not known."""
    if program not in SESSIONS:
        return ["."]
    beside = [ANTIGRAVITY_NOTES] if program == "antigravity" else []
    if program == "codex":
        beside = [p.relative_to(home).as_posix() for p in (home / ".codex").glob(CODEX_INDEX)]
    return [x for x in (SESSIONS[program], *beside) if x]


def _claude_sessions(inst: launcher.Instance, resume: str) -> list[Path]:
    """What resuming a Claude Code session keeps: that session's record (.claude/projects/<work folder>/<id>.jsonl and
    the folder of the same name). Everything else (settings and memory files the instance changed, the auto memory
    memory/ under projects included) is cleared as usual."""
    sid = launcher.checked_session_id(resume)
    projects = inst.home / SESSIONS["claude-code"]
    if not projects.is_dir() or any(p.is_symlink() for p in (inst.home, projects.parent, projects)):
        return []
    return [p for d in projects.iterdir() if d.is_dir() and not d.is_symlink()
            for p in (d / f"{sid}.jsonl", d / sid) if p.exists() or p.is_symlink()]


def _codex_sessions(inst: launcher.Instance, resume: str) -> list[Path]:
    """What resuming a Codex session keeps: the session's record files (under sessions/, with the session id in the
    file name), and the state database Codex uses to find records by session id (state*.sqlite*). Everything else
    (settings, memories, skills the instance wrote) is cleared as usual."""
    sid = launcher.checked_session_id(resume)
    home = codex_home(inst)
    if not home.is_dir() or any(p.is_symlink() for p in (inst.home, home)):
        return []
    sessions = inst.home / SESSIONS["codex"]
    keep = [p for p in sessions.rglob(f"*{sid}*") if p.is_file() and not p.is_symlink()] \
        if sessions.is_dir() and not sessions.is_symlink() else []
    keep += [p for p in home.glob(CODEX_INDEX) if p.is_file() and not p.is_symlink()]
    return keep


def _opencode_sessions(inst: launcher.Instance, resume: str) -> list[Path]:
    """Resuming an OpenCode session keeps only the folder where it stores sessions; settings, plugins and caches are
    elsewhere and are cleared as usual."""
    launcher.checked_session_id(resume)
    chain = [inst.home]
    for name in Path(SESSIONS["opencode"]).parts:
        chain.append(chain[-1] / name)
    return [chain[-1]] if all(p.is_dir() and not p.is_symlink() for p in chain) else []


def _kept(inst: launcher.Instance, paths: list[Path]) -> tuple[str, ...]:
    """Launch.keep: the paths under the instance's home."""
    return tuple(p.relative_to(inst.home).as_posix() for p in paths)


def claude_launch(inst: launcher.Instance, argv: list[str], resume: str | None) -> launcher.Launch:
    """Claude Code, and the fake that imitates it: the Kernel's own login token when it holds one."""
    return launcher.Launch(tuple(argv), secret=CLAUDE_TOKEN,
                           keep=_kept(inst, _claude_sessions(inst, resume)) if resume else ())


def launch_claude(inst: launcher.Instance, prompt: str, max_budget_usd: Decimal | float,
                  protected: tuple[Path, ...] = (), timeout: float = 600,
                  resume_session: str | None = None) -> dict:
    """Run Claude Code once, unattended, in the sandbox with the fixed arguments (for tests of real calls to use
    directly, not through calls).

    resume_session: resume the last round's session of the same instance (same state_dir, same write zone); prompt is
    the answer handed back.

    Returns the last result event (cost, usage, answer), with every event (tool calls and their results) in _events,
    for records and checks."""
    launch = ClaudeCodeAdapter().launch(inst, prompt, Decimal(str(max_budget_usd)), resume_session)
    launcher.prepare_state(inst, protected, launch)
    proc = launcher.run_sandboxed(inst, list(launch.argv), protected, cwd=inst.write_zone, timeout=timeout,
                                  launch=launch)
    events = []
    for line in filelock.json_lines(proc.stdout):
        try:
            events.append(json.loads(line))
        except (ValueError, RecursionError):  # not JSON, or a number or a nesting without an end
            pass
    finals = [e for e in events if e.get("type") == "result"]
    result = dict(finals[-1]) if finals else {"is_error": True, "result": None}
    result["_events"] = events
    result["_exit_code"] = proc.returncode
    result["_stderr"] = proc.stderr[-4000:]
    if result.get("result") is None:
        result["_stdout"] = proc.stdout[-4000:]
    return result


def codex_launch(inst: launcher.Instance, argv: list[str], resume: str | None) -> launcher.Launch:
    """Codex, and its fake: its own CODEX_HOME with an empty config, SIA's own Codex login linked in, the preferences
    and security services it needs (ADR-0017)."""
    return launcher.Launch(tuple(argv), env=(("CODEX_HOME", str(codex_home(inst))),), grants=CODEX_GRANTS,
                           secret=CODEX_LOGIN, files=((f"{launcher.SECRETS[CODEX_LOGIN].at}/config.toml", ""),),
                           keep=_kept(inst, _codex_sessions(inst, resume)) if resume else ())


def opencode_launch(inst: launcher.Instance, argv: list[str], resume: str | None, relay: bool) -> launcher.Launch:
    """OpenCode, and its fake: no credential in the sandbox; the real one reaches its model only through the Kernel's
    gateway (ADR-0030)."""
    return launcher.Launch(tuple(argv), relay=relay,
                           keep=_kept(inst, _opencode_sessions(inst, resume)) if resume else ())


class Adapter(Protocol):
    name: str

    def launch(self, inst: launcher.Instance, prompt: str, max_budget_usd: Decimal,
               resume: str | None = None) -> launcher.Launch:
        """How to start this program for one call, as data: its command line, and what it needs beyond the base
        sandbox, by name only (launcher.GRANTS, launcher.SECRETS). Raises ConfigError when it will not start this call
        (a skill copy changed, a prompt too long)."""

    def outcome(self, inst: launcher.Instance, stdout: str, exit_code: int, stderr: str = "") -> CallOutcome:
        """What the call came to, in the Kernel's terms (CallOutcome): its result, cost, tokens, plan reading and stop.
        Everything a supplier prints in its own way is read here, not by the Kernel. stderr: the tail of what the
        program wrote on standard error (sandbox_run.STDERR_TAIL; the whole of it is kept beside the record as
        <seq>-<role>.err), for a program that reports why it failed only there."""

    def unready(self, k) -> Unready | None:
        """Can this program start on this machine now? None when it can. Read without starting it: its own set-up and
        its stored login. Whether that login still works is login_check's live check; the Kernel's own holds (quota,
        failures, a broken login) are kernel/gates.py's and login_check's."""

    def capped(self, k, run: str) -> Unready | None:
        """May this Run start one more call of it? None when it may; else the cap it reached (the model gateway's
        token caps, ADR-0030), with until when the cap resets by itself."""


def install_fix(program: str) -> str:
    how = supply.program(program).install
    return (f"Install it ({how}), " if how else "Install it, ") + "or name its file in the Kernel config: " \
        f'"tools": {{"{program}": "/absolute/path"}}.'


def not_installed(program: str) -> Unready | None:
    """None when the program is on this machine (launcher.find) in a form an instance can run; else that it is not
    installed, where the Kernel looked and how to tell it where it is, or that the sandbox cannot read the install
    found (launcher.unreadable_in_sandbox) and to install the native build."""
    found = launcher.find(program)
    if not found.path:
        return Unready(found.missing(), install_fix(program) + " `sia doctor` checks this machine.")
    if why := launcher.unreadable_in_sandbox(found):
        how = supply.program(program).install
        return Unready(why, (f"Install the native build ({how}); the Kernel looks there first. " if how else
                             f"Install it as one native program, or {launcher.OUTSIDE_HIDDEN}, "
                             "and name its file in the Kernel config: "
                             f'"tools": {{"{program}": "/absolute/path"}}. ') + "`sia doctor` checks this machine.")
    return None


class ClaudeCodeAdapter:
    name = "claude-code"

    def launch(self, inst: launcher.Instance, prompt: str, max_budget_usd: Decimal,
               resume: str | None = None) -> launcher.Launch:
        if launcher.SYSTEM != "linux":
            return claude_launch(inst, claude_argv(inst, prompt, max_budget_usd, resume), resume)
        # Linux (ADR-0039): the prompt on standard input, as one argument there holds at most 128 KiB; the Claude API
        # only through the Kernel's egress relay
        launch = through_egress(inst, claude_launch(inst, claude_argv(inst, None, max_budget_usd, resume), resume))
        return dataclasses.replace(launch, stdin=prompt)

    def outcome(self, inst: launcher.Instance, stdout: str, exit_code: int, stderr: str = "") -> CallOutcome:
        return claude_outcome(stdout, exit_code)

    def unready(self, k) -> Unready | None:
        """Claude Code is installed where an instance can run it; on Linux, which has no keychain, SIA's own login is
        stored too (kernel/claude_login.py): instances log in only with it there."""
        if missing := not_installed(self.name):
            return missing
        if launcher.SYSTEM == "linux" and not claude_login.has_token(k.kernel_dir):
            return Unready(f"SIA's own {supply.program(self.name).plain} login is not stored yet; on Linux instances "
                           "log in only with it",
                           f"Run once in a terminal: sia --home {k.home} {supply.program(self.name).login}")
        return None

    def capped(self, k, run: str) -> Unready | None:
        return None


class FakeAdapter:
    """Prints the same format as Claude Code, so the same parse_claude_json reads its results."""
    name = "fake"

    def __init__(self, behaviors: dict) -> None:
        self.behaviors = behaviors

    def fake_argv(self, inst: launcher.Instance, prompt: str, max_budget_usd: Decimal,
                  resume: str | None = None) -> list[str]:
        # The sandbox cannot read the repository folder, so the fake agent's source goes to Python as the -c argument.
        return [launcher.python(), "-I", "-c", FAKE_AGENT_SOURCE.read_text(),
                json.dumps(self.behaviors.get(inst.role, {})),
                "--role", inst.role, "--max-budget-usd", usd_arg(max_budget_usd), "-p", prompt,
                *(("--resume", resume) if resume else ())]

    def launch(self, inst: launcher.Instance, prompt: str, max_budget_usd: Decimal,
               resume: str | None = None) -> launcher.Launch:
        return claude_launch(inst, self.fake_argv(inst, prompt, max_budget_usd, resume), resume)

    def outcome(self, inst: launcher.Instance, stdout: str, exit_code: int, stderr: str = "") -> CallOutcome:
        return claude_outcome(stdout, exit_code)

    def unready(self, k) -> Unready | None:
        return None

    def capped(self, k, run: str) -> Unready | None:
        return None


class CodexAdapter:
    name = "codex"

    def launch(self, inst: launcher.Instance, prompt: str, max_budget_usd: Decimal,
               resume: str | None = None) -> launcher.Launch:
        return codex_launch(inst, codex_argv(inst, codex_prompt(prompt, bool(resume)), resume), resume)

    def outcome(self, inst: launcher.Instance, stdout: str, exit_code: int, stderr: str = "") -> CallOutcome:
        """Codex does not say which model it used: the one its launch runs for this role."""
        model = codex_model_for(inst.role) if inst.role in CODEX_MODELS else ""
        return dataclasses.replace(codex_outcome(inst, stdout, exit_code), model=model)

    def unready(self, k) -> Unready | None:
        """Codex is installed, and SIA's own Codex login is stored (ADR-0017)."""
        if missing := not_installed(self.name):
            return missing
        login = k.login_dir("codex")
        if codex_logged_in(login):
            return None
        return Unready("SIA's own Codex login is not stored yet",
                       f"Run this once in a terminal:\n  {codex_login_command(login)}\nIt opens a browser to log in with "
                       "your ChatGPT account; run SIA again after you log in.")

    def capped(self, k, run: str) -> Unready | None:
        return None


class FakeCodexAdapter(FakeAdapter):
    """Fake Codex: the same fake agent, printing Codex's format; the prompt still goes through Codex's conversion, and
    the sandbox is the same as Codex's."""
    name = "fake-codex"

    def launch(self, inst: launcher.Instance, prompt: str, max_budget_usd: Decimal,
               resume: str | None = None) -> launcher.Launch:
        argv = [*self.fake_argv(inst, codex_prompt(prompt, bool(resume)), max_budget_usd, resume), "--format", "codex"]
        return codex_launch(inst, argv, resume)

    def outcome(self, inst: launcher.Instance, stdout: str, exit_code: int, stderr: str = "") -> CallOutcome:
        return codex_outcome(inst, stdout, exit_code)


class Chat:
    """How a model service speaks that takes OpenAI's requests, Chat Completions and Responses: OpenCode's and Cursor's do. The
    gateway asks this about every request and every answer, or gemini.Gemini for a service that takes Google's own requests."""

    only = "SIA only passes on POST /responses and POST /chat/completions"
    quota_by_model = False  # whether the service counts what each model may do by itself, so that a refusal says nothing of another one
    listing = "/models"  # where the service says which models it has

    def takes(self, target: str) -> bool:
        return target in PATHS

    def headers(self, key: str) -> dict:
        return {"Authorization": f"Bearer {key}"}

    def sent(self, body: bytes) -> bytes:
        return without_empty_turns(body)

    def asks_for(self, model: str, target: str, body: bytes) -> bool:
        return _json_object(body).get("model") == model

    def refusal(self, status: int, text: str) -> dict:
        return {"error": {"message": text, "type": "sia"}}

    def key_refused(self, status: int, body: bytes) -> bool:
        return status == 401

    def gone(self, status: int, body: bytes) -> bool:
        return says_gone(body)

    def used_up(self, status: int, body: bytes, now: float) -> tuple[float | None, str] | None:
        """When to ask again, None for as long as the answer itself says, and why not before: of an answer that needs no repeat to be
        believed. What is left there does not pay for this request, while a small one may still go through."""
        return (None, "the credit there does not cover this request, and somebody has to add some") \
            if status == 402 or error_code(body) in NO_CREDIT else None

    def worth_reading(self, line: bytes) -> bool:
        return b'"usage"' in line or b'"delta"' in line

    def usage(self, data) -> dict | None:
        return usage_of(data)

    def written(self, data) -> int:
        return written_in(data)

    def question(self, model: str, messages: list[dict]) -> tuple[str, dict]:
        return "/chat/completions", {"model": model, "messages": messages}

    def listed(self, data: dict) -> list[str]:
        found = data.get("data") if isinstance(data.get("data"), list) else []
        return [m["id"] for m in found if isinstance(m, dict) and isinstance(m.get("id"), str)]

    def answer(self, status: int, body: bytes) -> tuple[str | None, str, str]:
        return chat_answer(status, body)

    def replied(self, body: bytes) -> bool:
        """Whether the model said something in it, in however odd a form, and not the service in its place."""
        data = _json_object(body)
        return bool(data.get("choices")) and not data.get("error")


@dataclass(frozen=True)
class OpenCode:
    """The Kernel config's "opencode"."""
    section = "opencode"  # the Kernel config's section these settings are read from (the name the gateway's table keys it by)
    wire = Chat()
    by_proxy = False
    binary: Path
    provider: str
    model: str
    base_url: str
    key_file: Path
    limits: dict            # {"per_call", "per_run", "per_day"}: tokens
    api: str = "responses"  # which interface of the gateway: responses or chat


# The address OpenCode connects to in the sandbox: the gateway's port, which on Linux lies in the sandbox's own network
# and on macOS the sandbox opens for a relay launch alone (ADR-0042). The key is fake; the real one never enters it.
OPENCODE_PORT = launcher.GATEWAY_PORT
OPENCODE_URL = f"http://127.0.0.1:{OPENCODE_PORT}"
OPENCODE_KEY = "not-a-key"
OPENCODE_NPM = {"responses": "@ai-sdk/openai", "chat": "@ai-sdk/openai-compatible"}
# The last two: never read opencode.json or .opencode/ in the workspace. The implementer writes the reviewer's review
# copy; a plugin put there would run the implementer's code inside the reviewer's program.
OPENCODE_OFF = ("AUTOUPDATE", "MODELS_FETCH", "LSP_DOWNLOAD", "DEFAULT_PLUGINS", "CLAUDE_CODE", "PROJECT_CONFIG")
# On Linux one argument holds at most 128 KB (fixed in the Linux kernel), and the prompt is one argument.
LONGEST_PROMPT = 120_000


def opencode_settings(raw) -> OpenCode:
    """Read the Kernel config's "opencode"; raise ConfigError when it is written wrong. Whether its files exist and can
    be read is for opencode_problem to check before work starts."""
    if not isinstance(raw, dict):
        raise ConfigError("SIA did not start: a seat uses OpenCode, but the Kernel config has no \"opencode\" section. "
                          "Write: {\"binary\": \"/absolute/path\", \"provider\": \"name\", \"model\": \"model\"}.")
    binary, provider, model, api = (raw.get("binary"), raw.get("provider"), raw.get("model"), raw.get("api", "responses"))
    if not isinstance(binary, str) or not Path(binary).is_absolute():
        raise ConfigError("SIA did not start: the Kernel config's opencode.binary must be the OpenCode program's absolute path.")
    if not isinstance(provider, str) or not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,39}", provider):
        raise ConfigError("SIA did not start: the Kernel config's opencode.provider must be a name (lowercase letters, digits "
                          "and hyphens).")
    if not isinstance(model, str) or not re.fullmatch(r"[A-Za-z0-9][\w.:/@+-]{0,199}", model):
        raise ConfigError("SIA did not start: the Kernel config's opencode.model must be a model name.")
    _base_url(raw.get("base_url"), "opencode.base_url")
    if not isinstance(raw.get("key_file"), str) or not Path(raw["key_file"]).is_absolute():
        raise ConfigError("SIA did not start: the Kernel config's opencode.key_file must be the absolute path of the file "
                          "that holds the model key.")
    caps = raw.get("limits") if isinstance(raw.get("limits"), dict) else {}
    for key in CAPS:
        n = caps.get(key)
        if isinstance(n, bool) or not isinstance(n, int) or n < 1:
            raise ConfigError(f"SIA did not start: the Kernel config's opencode.limits must give the token limits "
                              f"{', '.join(CAPS.values())} ({', '.join(CAPS)}; each a whole number above 0).")
    if api not in OPENCODE_NPM:
        raise ConfigError("SIA did not start: the Kernel config's opencode.api can only be \"responses\" or \"chat\".")
    return OpenCode(Path(binary), provider, model, raw["base_url"], Path(raw["key_file"]),
                    {key: caps[key] for key in CAPS}, api)


def _base_url(value, node):
    """The gateway address, split; raises ConfigError when it is not a clean https address."""
    try:
        u = urlsplit(value) if isinstance(value, str) else None
        good = u and u.scheme == "https" and u.hostname and (u.port or 1) and not (u.username or u.password or u.query or u.fragment)
    except ValueError:
        good = False
    if not good:
        raise ConfigError(f"SIA did not start: the Kernel config's {node} must be the gateway's address, starting "
                          "with https://.")
    return u


def opencode_problem(settings: OpenCode, read: tuple[Path, ...], sia_home: Path) -> str:
    """Checked before work starts: the program is there and the sandbox can see it; the key file the other way round:
    the sandbox must not see it."""
    if launcher.SYSTEM != "linux":
        return "OpenCode runs only on Linux for now"
    if not settings.binary.is_file():
        return f"Cannot find the OpenCode program {settings.binary}"
    real = Path(os.path.realpath(settings.binary))
    seen = [*(Path(x) for x in launcher.LINUX_SYSTEM), *read]
    if not all(any(x == p or x in p.parents for x in seen) for p in (settings.binary, real)):
        return f"The sandbox cannot see the OpenCode program {settings.binary}: add its folder to the Kernel config's sandbox_read"
    key = settings.key_file
    visible = [*seen, *launcher.python_roots(), *(plugin.copy for plugin in launcher.PLUGINS.values())]
    in_home = sia_home in key.parents and sia_home / "kernel" not in key.parents
    if os.path.realpath(key) != str(key) or in_home or any(x == key or x in key.parents for x in visible):
        return (f"The model key file {key} is in the wrong place: it must not go through a symbolic link or be in a folder "
                "that the sandbox shows to a program (in the SIA home folder only under kernel/)")
    try:
        read_key(key)
    except ConfigError as e:
        return str(e).rstrip("。.")
    return ""


def opencode_config(settings: OpenCode) -> str:
    """The config handed to OpenCode (the environment variable OPENCODE_CONFIG_CONTENT). It allows every permission: the
    boundary is the sandbox, not its own questions."""
    name = f"{settings.provider}/{settings.model}"
    return json.dumps({
        "model": name, "small_model": name, "share": "disabled", "autoupdate": False,
        "provider": {settings.provider: {
            "npm": OPENCODE_NPM[settings.api], "name": settings.provider,
            "options": {"baseURL": OPENCODE_URL, "apiKey": OPENCODE_KEY},
            "models": {settings.model: {"name": settings.model}}}},
        "permission": {"*": "allow", "webfetch": "deny", "websearch": "deny"},
    }, sort_keys=True)


class OpenCodeAdapter:
    name = "opencode"

    def __init__(self, settings: OpenCode) -> None:
        self.settings = settings

    def launch(self, inst: launcher.Instance, prompt: str, max_budget_usd: Decimal,
               resume: str | None = None) -> launcher.Launch:
        prompt = codex_prompt(prompt, bool(resume), OPENCODE_PREAMBLE)
        if len(prompt.encode()) > LONGEST_PROMPT:
            raise ConfigError(f"The prompt for OpenCode is too long ({len(prompt.encode())} bytes, at most {LONGEST_PROMPT}); "
                              "it did not start.")
        s = self.settings
        argv = [launcher.python(), "-I", "-c", GATEWAY_BOOT, str(inst.state_dir / GATEWAY_SOCKET), str(OPENCODE_PORT),
                "/usr/bin/env", f"OPENCODE_CONFIG_CONTENT={opencode_config(s)}",
                *(f"OPENCODE_DISABLE_{x}=true" for x in OPENCODE_OFF),
                str(s.binary), "run", "--format", "json", "--model", f"{s.provider}/{s.model}",
                *(("--session", launcher.checked_session_id(resume)) if resume else ()), prompt]
        return opencode_launch(inst, argv, resume, relay=True)

    def outcome(self, inst: launcher.Instance, stdout: str, exit_code: int, stderr: str = "") -> CallOutcome:
        return dataclasses.replace(opencode_outcome(stdout, exit_code), model=self.settings.model)

    def unready(self, k) -> Unready | None:
        """Its program is there and the sandbox sees it; its model key is not where the sandbox reads (ADR-0030)."""
        why = opencode_problem(self.settings, k.sandbox_read, k.home)
        return Unready(why) if why else None

    def capped(self, k, run: str) -> Unready | None:
        """The gateway's tokens for today (until the next midnight) or for this Run (until a person raises the cap)."""
        cap, why = token_gate(self.settings, k.kernel_dir, run)
        if cap == "per_day":
            return Unready(why, until=tomorrow())
        return Unready(why, fix="raise this limit in the Kernel config first") if cap else None



# ====================================================================== MiniMax Code (mcode)

MCODE_DATA = "mcode-data"  # launcher.SECRETS: SIA's own MiniMax Code data directory, readable and writable as a folder


@dataclass(frozen=True)
class Mcode:
    """The Kernel config's "mcode"."""
    node: Path       # the Node.js the CLI runs on (the sandbox reads it where it is)
    cli: Path        # the CLI's entry file (cli.js of @minimax-ai/code)
    data_dir: Path   # SIA's own MiniMax Code data directory: its login, sessions, caches and logs
    model: str       # "provider/model" every call runs
    max_steps: int   # the most assistant steps one call may take


def mcode_settings(raw) -> Mcode:
    """Read the Kernel config's "mcode"; raise ConfigError when it is written wrong. Whether its files exist and hold a
    login is for mcode_problem to check before work starts."""
    if not isinstance(raw, dict):
        raise ConfigError("SIA did not start: a seat uses MiniMax Code, but the Kernel config has no \"mcode\" section. "
                          "Write: {\"node\": \"/absolute/path/node\", \"cli\": \"/absolute/path/cli.js\", "
                          "\"data_dir\": \"/absolute/path\", \"model\": \"provider/model\"}.")

    def path_of(key: str, what: str) -> Path:
        value = raw.get(key)
        if not isinstance(value, str) or not Path(value).is_absolute():
            raise ConfigError(f"SIA did not start: the Kernel config's mcode.{key} must be the absolute path of {what}.")
        return Path(value)

    node = path_of("node", "the Node.js program MiniMax Code runs on")
    cli = path_of("cli", "the MiniMax Code CLI's cli.js")
    data_dir = path_of("data_dir", "MiniMax Code's own data directory")
    model = raw.get("model")
    if not isinstance(model, str) or not MODEL_NAME.fullmatch(model):
        raise ConfigError("SIA did not start: the Kernel config's mcode.model must be a model name, such as "
                          "\"minimax/MiniMax-M4\".")
    steps = raw.get("max_steps", 60)
    if isinstance(steps, bool) or not isinstance(steps, int) or steps < 1:
        raise ConfigError("SIA did not start: the Kernel config's mcode.max_steps must be a whole number of 1 or more "
                          "(the most steps one call may take).")
    return Mcode(node, cli, data_dir, model, steps)


def mcode_logged_in(data_dir: Path) -> bool:
    """SIA's own MiniMax Code login is in its data directory: the state file the CLI writes when it signs in."""
    try:
        return any(p.is_file() for p in (data_dir / "auth" / "prod").glob("*/mcode-public/auth-state.json"))
    except OSError:
        return False


_NATIVE_DELETE = re.compile(r"^\s*nativeDelete:\s*true\s*(?:#.*)?$", re.M)


def mcode_native_delete(data_dir: Path) -> bool:
    """The data directory's config.yaml asks for native deletes (permission.nativeDelete). Without it MiniMax Code
    hands every agent an rm that moves files into $HOME/.Trash, and macOS gives that folder an ACL that denies
    deleting it: the Kernel could not wipe the instance's home before its next call (measured 2026-12-14)."""
    try:
        return bool(_NATIVE_DELETE.search((data_dir / "config.yaml").read_text(errors="replace")))
    except OSError:
        return False


def login_dir(k, program: str) -> Path:
    """The directory a program's own login is kept in (the Kernel handle asks here, supervisor.login_dir): SIA's home
    <program>-login, or for MiniMax Code the data directory its Kernel config section names. That directory has to stay
    at one path: a MiniMax Code login does not work when its directory is copied elsewhere."""
    if program == "mcode":
        section = k.config.raw().get("mcode")
        named = section.get("data_dir") if isinstance(section, dict) else None
        if isinstance(named, str) and named:
            return Path(os.path.realpath(named))
    return Path(os.path.realpath(k.home / f"{program}-login"))


def mcode_problem(settings: Mcode, sia_home: Path) -> str:
    """Checked before work starts: the two programs are there and the sandbox reads them where they are; the data
    directory is a folder of its own, outside the Kernel store, and holds a login."""
    for path, what in ((settings.node, "the Node.js program"), (settings.cli, "the MiniMax Code CLI")):
        if not path.is_file():
            return f"Cannot find {what} at {path}"
        if launcher.hidden(str(path)) or launcher.hidden(os.path.realpath(path)):
            return f"{what} at {path} is installed where the sandbox cannot read it; install it {launcher.OUTSIDE_HIDDEN}"
    data = settings.data_dir
    if not data.exists():
        return f"MiniMax Code's data directory {data} does not exist yet"
    if not data.is_dir() or os.path.realpath(data) != str(data):
        return f"MiniMax Code's data directory {data} is not a folder at its own path (no symbolic link on the way)"
    kernel = sia_home / "kernel"
    if data in (sia_home, kernel) or kernel in data.parents or data in kernel.parents:
        return f"MiniMax Code's data directory {data} may not be SIA's home or inside its Kernel store"
    if not mcode_logged_in(data):
        return f"SIA's own MiniMax Code login is not in {data} yet"
    if not mcode_native_delete(data):
        return (f"{data}/config.yaml does not set permission.nativeDelete: true; without it MiniMax Code moves "
                "what a Run deletes into a .Trash in the sandbox that the Kernel cannot remove")
    return ""


def mcode_argv(settings: Mcode, inst: launcher.Instance, resume_session: str | None = None) -> list[str]:
    """MiniMax Code's command line (fixed).

    - the prompt goes on standard input (--input -), never in an argument: a long prompt does not fit one;
    - --permission full: the boundary is the Kernel's sandbox, not its own questions (headless it has no one to ask);
    - --prompt-mode coding on every call, a resumed session included (a session keeps the mode it started with);
    - no budget or timeout argument: MiniMax Code does not charge in dollars; the Kernel handles timeouts, the time
      limit and stops, as it does for Codex.

    Each time it first checks every plugin copy the Kernel holds, as a Claude Code start does: the instance reads the
    skills from those copies (the prompt says where), and a changed copy must stop the call.
    """
    launcher.verify_plugin_copies()
    return [
        str(settings.node), str(settings.cli), "exec",
        "--cwd", str(inst.write_zone),
        "--input", "-",
        "--output-format", "json",
        "--permission", "full",
        "--prompt-mode", "coding",
        "--model", settings.model,
        "--max-steps", str(settings.max_steps),
        *(("--session", launcher.checked_session_id(resume_session)) if resume_session else ()),
    ]


def mcode_launch(inst: launcher.Instance, settings: Mcode, argv: list[str], prompt: str) -> launcher.Launch:
    """MiniMax Code: SIA's own data directory (its login, which it refreshes there), its own pstack copy, the prompt on
    standard input."""
    files, executable = own_pstack_files(inst)
    return launcher.Launch(tuple(argv), env=(("MINIMAX_DATA_DIR", str(settings.data_dir)),), secret=MCODE_DATA,
                           files=files, executable=executable, stdin=prompt)


class McodeAdapter:
    name = "mcode"

    def __init__(self, settings: Mcode) -> None:
        self.settings = settings

    def launch(self, inst: launcher.Instance, prompt: str, max_budget_usd: Decimal,
               resume: str | None = None) -> launcher.Launch:
        return mcode_launch(inst, self.settings, mcode_argv(self.settings, inst, resume),
                            codex_prompt(prompt, bool(resume), MCODE_PREAMBLE))

    def outcome(self, inst: launcher.Instance, stdout: str, exit_code: int, stderr: str = "") -> CallOutcome:
        return mcode_outcome(stdout, exit_code, stderr)

    def unready(self, k) -> Unready | None:
        why = mcode_problem(self.settings, k.home)
        return Unready(why, f"Fix the Kernel config's mcode section, or run once in a terminal: "
                            f"sia --home {k.home} {supply.program(self.name).login}") if why else None

    def capped(self, k, run: str) -> Unready | None:
        return None


# ====================================================================== Cursor (cursor-agent), headless
# It holds no login: its model requests go through the Kernel's gateway to the OpenAI-compatible endpoint cursor.base_url
# names, which the Kernel reaches with the real key. The instance's config.toml names the gateway's address inside the
# sandbox, a key that is none and the model this role asks for (cursor.models for the role, else cursor.model, which is
# MiniMax-M4 unless the Kernel config names another model of that endpoint). The prompt goes on standard input behind
# EGRESS_BOOT, the boot that keeps it (OpenCode's gives none).
# -m selects the model table the Kernel writes in the instance's own GROK_HOME (its .grok); --max-turns caps the turns of
# one call; --sandbox disabled and --permission-mode bypassPermissions leave the boundary to the Kernel's sandbox;
# --no-memory, --no-auto-update and --disable-web-search keep it from reading memory, updating itself and searching the web;
# --no-wait-for-background ends the call with the agent's turn. Without it a command that the agent left running (a browser
# that hangs) holds the call for ten minutes and then takes its result line with it, and in 799 turns no work ever came of the
# wait. When that command is over just before the last word, the end of the call cuts off the turn that Cursor begins about
# it. That turn stays in the talk as a message without a word (without_empty_turns).
# The table -m names, the model cursor.model defaults to, and the most turns one call may take.
CURSOR_MODEL, CURSOR_MODEL_NAME, CURSOR_MAX_TURNS = "minimax-m4", "MiniMax-M4", 200
CURSOR_MODEL_MAX = 128  # the longest cursor.model may be
# The plugin cursor loads from its own GROK_HOME (cursor_plugin_files): launcher.PLUGINS[CURSOR_PLUGIN], in the folder
# CURSOR_PLUGIN_DIR, which the registry names.
CURSOR_PLUGIN = "pstack"
CURSOR_PREAMBLE = ("(Kernel note: you are Cursor; the instructions below were written for Claude Code too. Where they mention "
                   "the Agent tool or subagents, do those steps yourself, one after another. The pstack plugin is "
                   "installed; read its poteto-mode guide at "
                   "{pstack}/skills/poteto-mode/SKILL.md and work that way.)\n\n")  # calls.call fills in {pstack}


@dataclass(frozen=True)
class Cursor:
    """The Kernel config's "cursor", and the form of "antigravity": the endpoint and the key file only the Kernel's gateway uses,
    its token limits, the model that endpoint is asked for, and the model each role asks for when models names one (the
    keeper's: asked_model)."""
    section = "cursor"  # the section these settings are read from (the name the gateway's table keys it by)
    wire = Chat()  # how the endpoint speaks
    by_proxy = False  # whether the gateway takes the proxy that the config's "network" names, if it names one, to the endpoint
    first = CURSOR_MODEL_NAME  # the model of a section that names none
    base_url: str
    key_file: Path
    limits: dict
    model: str
    models: dict = dataclasses.field(default_factory=dict)  # role -> model; a role not written uses model

    @staticmethod
    def model_name(name, where: str) -> str:
        """A model name that goes into a TOML string as it is: one line of printable text. where names the config field."""
        bad = (not isinstance(name, str) or not 1 <= len(name) <= CURSOR_MODEL_MAX
               or any(c.isspace() or c in "\"\\'" or not c.isprintable() for c in name))
        if bad:
            raise ConfigError(f"SIA did not start: the Kernel config's {where} must be the name of a model the endpoint "
                              f"serves: 1 to {CURSOR_MODEL_MAX} characters, with no spaces, quotes, backslashes or control "
                              "characters.")
        return name


@dataclass(frozen=True)
class Antigravity(Cursor):
    """The Kernel config's "antigravity": the same for Google's Gemini service, which speaks in its own way."""
    section = "antigravity"
    wire = gemini.Gemini()
    by_proxy = True  # some machines reach Google through a proxy alone
    first = supply.program("antigravity").models[0]

    @staticmethod
    def model_name(name, where: str) -> str:
        if not isinstance(name, str) or not gemini.MODEL.fullmatch(name):
            raise ConfigError(f"SIA did not start: the Kernel config's {where} must be the name of a model as Google's Gemini "
                              f"service lists it, such as {Antigravity.first}.")
        return name


class NoModel(ConfigError):
    """A seat uses this program, and the Kernel config has no section that says which model it works with."""

    def __init__(self, program: str) -> None:
        p = supply.program(program)
        super().__init__(f"SIA did not start: a seat uses {p.plain}, but the Kernel config has no \"{p.settings}\" section "
                         f"to say which model it works with. `sia {p.login}` asks for it.")
        self.program = program


def cursor_settings(raw, kind: type[Cursor] = Cursor) -> Cursor:
    """Read the section of the Kernel config that kind is; raise ConfigError when it is written wrong. Where the key file is
    and whether it can be read is for cursor_problem to check before work starts. models, when written, names the model of a
    role (the roles MODELS knows); a role it leaves out uses model, except the keeper (asked_model)."""
    section = kind.section
    if not isinstance(raw, dict):
        raise NoModel(section)
    _base_url(raw.get("base_url"), f"{section}.base_url")
    if not isinstance(raw.get("key_file"), str) or not Path(raw["key_file"]).is_absolute():
        raise ConfigError(f"SIA did not start: the Kernel config's {section}.key_file must be the absolute path of the file that "
                          "holds the model key.")
    caps = raw.get("limits") if isinstance(raw.get("limits"), dict) else {}
    if any(isinstance(caps.get(key), bool) or not isinstance(caps.get(key), int) or caps[key] < 1 for key in CAPS):
        raise ConfigError(f"SIA did not start: the Kernel config's {section}.limits must give the token limits "
                          f"{', '.join(CAPS.values())} ({', '.join(CAPS)}; each a whole number above 0).")
    model = kind.model_name(raw.get("model", kind.first), f"{section}.model")
    written = raw.get("models", {})  # omitted: every role uses the one model
    if not isinstance(written, dict):
        raise ConfigError(f"SIA did not start: the Kernel config's {section}.models must be an object of role to model name, "
                          "for example {\"implementer\": \"model\", \"reviewer\": \"model\"}.")
    models = {}
    for role, name in written.items():
        if role not in MODELS:
            raise ConfigError(f"SIA did not start: the Kernel config's {section}.models has {role!r}, which it does not know; "
                              f"it knows only {sorted(MODELS)}.")
        models[role] = kind.model_name(name, f"{section}.models.{role}")
    return kind(raw["base_url"], Path(raw["key_file"]), {key: caps[key] for key in CAPS}, model, models)


def antigravity_settings(raw) -> Antigravity:
    return cursor_settings(raw, Antigravity)


def asked_for(settings: OpenCode | Cursor, role: str) -> tuple[str, str]:
    """The model this role's calls ask the endpoint for, and the Kernel config's setting that names it."""
    models = getattr(settings, "models", {})
    if role in models:
        return models[role], f"{settings.section}.models.{role}"
    return settings.model, f"{settings.section}.model"


def cursor_model_for(settings: Cursor, role: str) -> str:
    """The model this call asks the endpoint for: the role's entry in cursor.models, else cursor.model."""
    return asked_for(settings, role)[0]


def asked_model(adapter: Adapter, role: str) -> str | None:
    """The model the Kernel may ask itself for this role (calls.ask): the one the settings' models name, "" when they name none.
    Never their model: whoever judges for a person is named by one. None: this program's model cannot be asked so."""
    settings = getattr(adapter, "settings", None)
    return settings.models.get(role, "") if isinstance(settings, Cursor) else None


def model_to_ask(adapter: Adapter, role: str) -> str | None:
    """The model that this role's calls go to, for a question that the Kernel puts to it itself (calls.ask) and that judges
    nothing. None: only the program can be asked."""
    settings = getattr(adapter, "settings", None)
    return cursor_model_for(settings, role) if isinstance(settings, Cursor) else None


def cursor_config(settings: Cursor, port: int, role: str = "") -> str:
    """The config.toml of the instance's own GROK_HOME: the model table -m names, whose model is the one this role asks
    for (cursor_model_for; the name the gateway passes on to the endpoint), and the plugin cursor loads
    (cursor_plugin_files)."""
    model = cursor_model_for(settings, role)
    return (f"[model.{CURSOR_MODEL}]\nmodel = \"{model}\"\nbase_url = \"http://127.0.0.1:{port}\"\n"
            f"api_key = \"{OPENCODE_KEY}\"\napi_backend = \"chat_completions\"\ncontext_window = 1000000\n"
            f"[plugins]\nenabled = [\"{CURSOR_PLUGIN}\"]\n")


def cursor_plugin_files(inst: launcher.Instance) -> tuple[tuple[tuple[str, str], ...], tuple[str, ...]]:
    """The instance's own pstack copy (own_pstack_files), written where cursor-agent finds plugins by itself, then the
    registry.json that names its folder a local plugin. Nothing is downloaded. Measured 2026-12-16 (grok 2.0.21): the
    copy is found, trusted and enabled without `cursor-agent plugin install`, and a plugin the config does not enable is
    put on the disabled list. Claude Code gets the Kernel's copy as --plugin-dir; cursor-agent has no such flag."""
    plugin = launcher.PLUGINS[CURSOR_PLUGIN]
    files, executable = own_pstack_files(inst)
    now = datetime.now().astimezone().isoformat(timespec="seconds")
    registry = {"version": 1, "repos": {CURSOR_PLUGIN_DIR: {
        "kind": {"type": "Local", "source_path": str(plugin.copy)}, "installed_at": now, "updated_at": now,
        "path": str(pstack_dir(inst)), "plugins": {plugin.name: {"version": plugin.version}}}}}
    files = (*files, (".grok/installed-plugins/registry.json", json.dumps(registry, indent=2) + "\n"))
    return files, executable


def cursor_problem(settings: Cursor, sia_home: Path) -> str:
    """Checked before work starts: the key file is where no instance can read it; the endpoint is a clean https address."""
    key = settings.key_file
    in_home = sia_home in key.parents and sia_home / "kernel" not in key.parents  # an instance's state is in run/
    if os.path.realpath(key) != str(key) or not launcher.hidden(str(key)) or in_home or any(
            p.copy == key or p.copy in key.parents for p in launcher.PLUGINS.values()):
        return (f"The model key file {key} is in the wrong place: it must not go through a symbolic link or be in a folder "
                "that the sandbox shows to a program (in the SIA home folder only under kernel/)")
    try:
        read_key(key)
    except ConfigError as e:
        return str(e).rstrip(".")
    try:
        _base_url(settings.base_url, f"{settings.section}.base_url")
    except ConfigError as e:
        return str(e)
    return ""


CURSOR_REPORT = "Error: "
CURSOR_REPORT_MAX = 500  # characters of its report kept in the record
CURSOR_CUT = "max_tokens_truncation"  # its error_kind when the model's reply was cut at its greatest length
# How EGRESS_BOOT ends when it cannot listen on the call's port: cursor-agent never started.
PORT_IN_USE = re.compile(r"OSError: \[Errno \d+\] Address already in use \(while attempting to bind on address "
                         r"\('127\.0\.0\.1', (\d+)\)\)\Z")


def endpoint_settings(section: str) -> str:
    """What to look at when a relaying program's model endpoint turns it down, by the name of its config section."""
    return f"{section}.base_url and the model names in the Kernel config's {section} section"


def no_port(plain: str, session: str, stderr: str) -> dict | None:
    """The same as cursor_failure for a program that never started, because its boot could not listen on the call's port."""
    port = PORT_IN_USE.search(stderr.strip()) if not session else None
    return port and {
        "output": f"{plain} did not start: port {port[1]}, its way to the model gateway, was in use by another program on this machine.",
        "fix": f"Approve the Order again: a new Run takes another port. `lsof -nP -i :{port[1]}` shows who uses this one.",
        "own_cause": True}


def cursor_failure(stderr: str, session: str, exit_code: int) -> dict:
    """What the outcome of a call with no result line says (fields of CallOutcome): why it failed (output) and what a person
    can do (fix), with own_cause and cut where they hold. cursor-agent prints no result line then: its reason is its last
    report on standard error, `Error: <why>` on one line or `Error: ... {"message", "http_status", "error_kind"}`. Only a
    report that ends the text counts, so what a command printed after one is not taken for the program's words."""
    if taken := no_port("Cursor", session, stderr):
        return taken
    lines = filelock.json_lines(stderr.strip())
    at = max((i for i, line in enumerate(lines) if line.startswith(CURSOR_REPORT)), default=None)
    report = "" if at is None else "\n".join(lines[at:])[len(CURSOR_REPORT):]
    said = report if at == len(lines) - 1 else ""
    if not said and "{" in report:
        try:
            refused = json.loads(report[report.index("{"):])
        except (ValueError, RecursionError):
            refused = {}
        if refused.get("error_kind") == CURSOR_CUT:
            return {"output": "The model's reply grew longer than it can give in one piece, so it was cut off and lost.",
                    "fix": CUT_FIX, "own_cause": True, "cut": can_go_on(session, "reply")}
        if refused.get("message"):
            status = refused.get("http_status")
            turned_down = isinstance(status, int) and status < 500
            return {"output": f"Cursor said: {wiped(str(refused['message']), CURSOR_REPORT_MAX)}.",
                    "fix": f"Check {endpoint_settings(Cursor.section)}.", "turned_down": turned_down}
    if said == "max turns reached":
        return {"output": f"Cursor reached its cap of {CURSOR_MAX_TURNS} turns for one call before it finished.",
                "fix": "What it wrote is kept in the workspace; the Kernel takes no result from it, because nothing says a call "
                       f"that was cut off had finished its work. {CUT_FIX}", "own_cause": True, "cut": can_go_on(session, "turns")}
    return {"output": f"Cursor said: {wiped(said, CURSOR_REPORT_MAX)}." if said else
                      f"Cursor gave no result (it exited with code {exit_code}).",
            "fix": "Read its full output in this Run's process log."}


def cursor_outcome(stdout: str, exit_code: int, stderr: str = "") -> CallOutcome:
    """cursor-agent's output: its result line, read as Claude Code's is. It reports neither dollars (total_cost_usd) nor the
    model (modelUsage): the cost is unknown (None) and the model name stays empty. Its usage (camelCase) is this call's tokens.
    With no result line, why it failed is on standard error (cursor_failure): words for the record, never a stop, which
    only the gateway decides for a program that relays (ADR-0035)."""
    out, usage = parse_claude_json(stdout, exit_code), {}
    if out.session_total_usd is None:
        out = dataclasses.replace(out, **cursor_failure(stderr, out.session_id or "", exit_code))
    for line in filelock.json_lines(stdout):
        try:
            ev = json.loads(line)
        except (ValueError, RecursionError):
            continue
        if isinstance(ev, dict) and ev.get("type") == "result" and isinstance(ev.get("usage"), dict):
            usage = ev["usage"]
    found = (("input", usage.get("inputTokens")), ("cache_read", usage.get("cacheReadTokens")),
             ("cache_write", usage.get("cacheWriteTokens")), ("output", usage.get("outputTokens")))
    tokens = {key: int(n) for key, n in found if isinstance(n, (int, float)) and not isinstance(n, bool)}
    return _said(dataclasses.replace(out, session_total_usd=None, model=""), None, tokens or None)


_CURSOR_WRITE_TOOLS = ("write", "search_replace")
_NOT_LET = re.compile(r"(?:permission|access) denied|operation not permitted|read-only file system", re.IGNORECASE)


def cursor_writes(stdout: str, zone: Path) -> Writes | None:
    """How often cursor-agent's own tools wrote a file in zone, by its output. A call starts there, so a relative path begins
    there. A write that failed for another reason, such as words that are not in the file, counts as neither."""
    made, refused, why, zone = 0, 0, "", os.path.realpath(zone)
    for line in stdout.split("\n"):
        if '"tool_call"' not in line:
            continue
        try:
            tool = json.loads(line)["tool_call"]["function"]
            result, path = tool["result"], os.path.realpath(os.path.join(zone, json.loads(tool["arguments"])["file_path"]))
            if tool["name"] not in _CURSOR_WRITE_TOOLS or not path.startswith(zone + os.sep):
                continue
            wrote = "success" in result.keys()
            said = "" if wrote else next((x for x in _texts(result) if _NOT_LET.search(x)), "")
        except (ValueError, KeyError, TypeError, AttributeError, RecursionError):  # a line of another shape, or not a call's end
            continue
        made += wrote
        refused, why = (refused + 1, said) if said else (refused, why)
    return Writes(made, refused, kernel_line.visible(brief(why))) if made or refused else None


def _texts(x) -> Iterator[str]:
    if isinstance(x, str):
        yield x
    elif isinstance(x, (dict, list)):
        for y in x.values() if isinstance(x, dict) else x:
            yield from _texts(y)


# What a step with each tool of a program does, and which of its arguments is the subject (kernel/doing.py). A tool that is
# not here is doing.OTHER, with its name as the subject.
_CURSOR_STEPS = {
    "readToolCall": (doing.READS, "path"), "grep": (doing.SEARCHES, "pattern"), "glob": (doing.SEARCHES, "glob_pattern"),
    "search_replace": (doing.CHANGES, "file_path"), "write": (doing.CHANGES, "file_path"), "Delete": (doing.CHANGES, "path"),
    "shellToolCall": (doing.RUNS, "description"), "Execute": (doing.RUNS, ""),
    "get_command_or_subagent_output": (doing.WAITS, ""), "web_search": (doing.SEARCHES, "query"),
}
_CLAUDE_STEPS = {
    "Read": (doing.READS, "file_path"), "Grep": (doing.SEARCHES, "pattern"), "Glob": (doing.SEARCHES, "pattern"),
    "Edit": (doing.CHANGES, "file_path"), "Write": (doing.CHANGES, "file_path"), "NotebookEdit": (doing.CHANGES, "notebook_path"),
    "Bash": (doing.RUNS, "description"), "TaskOutput": (doing.WAITS, ""), "WebSearch": (doing.SEARCHES, "query"),
}


def cursor_steps(out: bytes) -> Iterator[doing.Event]:
    """What cursor-agent did so far, by its output, which may end in the middle of a line."""
    for line in _output_lines(out, b'{"type":"tool_call"'):
        call, ms, given = str(line.get("call_id")), line.get("timestamp_ms"), line.get("tool_call")
        at = ms / 1000 if type(ms) is int and 0 < ms < 10**13 else None  # to the year 2286: a time that a calendar can show
        if line.get("subtype") != "started":
            yield doing.Ended(call, at)
        elif isinstance(given, dict):
            for name, x in given.items():
                if name == "function" and isinstance(x, dict):
                    yield _step(call, _CURSOR_STEPS, str(x.get("name")), _arguments(x.get("arguments")), at)
                elif isinstance(x, dict):
                    yield _step(call, _CURSOR_STEPS, name, _arguments(x.get("args")), at)


def claude_steps(out: bytes) -> Iterator[doing.Event]:
    """What Claude Code did so far, by its output, which may end in the middle of a line."""
    tasks = set()  # calls that go on as a task, such as a command in the background: their result can come long before their end
    for line in _output_lines(out, b'{"type":"assistant"', b'{"type":"user"', b'{"type":"system","subtype":"task_'):
        at, task = _written(line.get("timestamp") or line.get("written_at")), str(line.get("tool_use_id"))
        if line.get("subtype") == "task_started":
            tasks.add(task)
        elif line.get("subtype") == "task_notification":
            tasks.discard(task)
            yield doing.Ended(task, at)
        content = line["message"].get("content") if isinstance(line.get("message"), dict) else None
        for x in content if isinstance(content, list) else ():
            if isinstance(x, dict) and x.get("type") == "tool_use":
                yield _step(str(x.get("id")), _CLAUDE_STEPS, str(x.get("name")), _arguments(x.get("input")), at)
            elif isinstance(x, dict) and x.get("type") == "tool_result" and str(x.get("tool_use_id")) not in tasks:
                yield doing.Ended(str(x.get("tool_use_id")), at)


def _written(at) -> float | None:
    """The time in a line of Claude Code's: 2026-12-26T08:00:00.123Z. None also for one that no clock here can show."""
    try:
        when = datetime.fromisoformat(at.replace("Z", "+00:00")).timestamp() if isinstance(at, str) else 0
    except (ValueError, OverflowError):
        return None
    return when if 0 < when < 10**10 else None


def _output_lines(out: bytes, *begins: bytes) -> Iterator[dict]:
    """The whole lines that begin so. Most of the output is something else, and an hour of it can be tens of megabytes."""
    for line in out.split(b"\n")[:-1]:
        if line.startswith(begins):
            try:
                yield json.loads(line)
            except (ValueError, RecursionError):  # not JSON, or a number or a nesting without an end
                continue


def _arguments(given) -> dict:
    if isinstance(given, str):
        try:
            given = json.loads(given)
        except (ValueError, RecursionError):
            return {}
    return given if isinstance(given, dict) else {}


def _step(call: str, steps: dict[str, tuple[str, str]], tool: str, args: dict, at: float | None = None) -> doing.Event:
    if tool in ("todo_write", "TodoWrite"):  # the program's own list, not a step of the work
        states = {"completed": doing.DONE, "in_progress": doing.NOW, "cancelled": ""}
        entries = [x for x in args["todos"] if isinstance(x, dict)] if isinstance(args.get("todos"), list) else []
        return doing.Listed({str(x.get("id", i)): (x["content"] if isinstance(x.get("content"), str) else "",
                                                   states.get(str(x.get("status")), doing.LATER))
                             for i, x in enumerate(entries)}, args.get("merge") is True, at)
    does, key = steps.get(tool, (doing.OTHER, None))
    subject = tool if key is None else args.get(key)
    return doing.Began(call, does, subject if isinstance(subject, str) else "", at)


def cursor_argv(resume_session: str | None = None) -> list[str]:
    """cursor-agent's command line (fixed; the flags are explained above). It checks the plugin copies first, as a Claude Code
    start does: the prompt names the skills there."""
    launcher.verify_plugin_copies()
    return [str(launcher.program_file("cursor")), "-p", "--output-format", "stream-json", "-m", CURSOR_MODEL,
            "--max-turns", str(CURSOR_MAX_TURNS), "--permission-mode", "bypassPermissions", "--sandbox", "disabled",
            "--no-memory", "--no-auto-update", "--disable-web-search", "--no-wait-for-background",
            *(("-r", launcher.checked_session_id(resume_session)) if resume_session else ())]


_CURSOR_SKILL_COMMAND = re.compile(r"^" + re.escape(SKILL_PREFIX) + r"\S+[ \t]*")
_CURSOR_SKILLS_CONTINUATION = re.compile(
    r"^\s*to-tickets\s*" "\u2192" r".*(?:implement|tdd|diagnosing-bugs|grill-with-docs|to-spec|\bpr\b)")
_CURSOR_SKILLS_GUIDE_PREFIX = SKILL_PREFIX.lstrip("/").rstrip(":") + " \u7684"
_CURSOR_ASK_SKILLS_PREFIXES = ("\u4f60\u53ef\u4ee5\u8bf7\u6c42\u7684\u6280\u80fd\uff1a",
                               "\u4f60\u53ef\u4ee5\u8bf7\u6c42\u7684\u6280\u80fd:")
_CURSOR_CLAUDE_CODE_KICKOFF = re.compile(
    r"(?P<skills>(?:[^\s,;:()\[\]{}<>]*/)?skills/poteto-mode/SKILL\.md)"
    r"[ \t]+and[ \t]+(?:[^\s,;:()\[\]{}<>]*/)?docs/harness/claude-code\.md"
    r"(?=,[ \t]+and[ \t]+work[ \t]+that[ \t]+way\.)")


def _cursor_split_ending(line: str) -> tuple[str, str]:
    body = line.rstrip("\r\n")
    return body, line[len(body):]


def _cursor_cleanup_lines(prompt: str) -> str:
    # Drop only the known kickoff boilerplate: the ask-skills line, the mattpocock guidance line and the one
    # continuation that follows it. Everything else, including the order body, stays verbatim.
    kept: list[str] = []
    drop_continuation = False
    inside_order = False
    for line in prompt.splitlines(keepends=True):
        body, _ = _cursor_split_ending(line)
        if inside_order:
            kept.append(line)
            if "</order>" in body:
                inside_order = False
            continue
        if "<order>" in body:
            kept.append(line)
            drop_continuation = False
            inside_order = "</order>" not in body
            continue
        if drop_continuation:
            drop_continuation = False
            if _CURSOR_SKILLS_CONTINUATION.match(body):
                continue
        if body.startswith(_CURSOR_ASK_SKILLS_PREFIXES):
            continue
        if body.startswith(_CURSOR_SKILLS_GUIDE_PREFIX):
            drop_continuation = True
            continue
        kept.append(line)
    return "".join(kept)


def _cursor_drop_claude_code_paths(prompt: str) -> str:
    # Drop only the Claude Code adapter from the opening kickoff sentence, keeping the rest of the sentence and
    # leaving every other mention, including the order body, untouched.
    out: list[str] = []
    inside_order = False
    replaced = False
    for line in prompt.splitlines(keepends=True):
        body, ending = _cursor_split_ending(line)
        if inside_order:
            out.append(line)
            if "</order>" in body:
                inside_order = False
            continue
        if "<order>" in body:
            out.append(line)
            inside_order = "</order>" not in body
            continue
        if not replaced and _CURSOR_CLAUDE_CODE_KICKOFF.search(body):
            body = _CURSOR_CLAUDE_CODE_KICKOFF.sub(r"\g<skills>", body, count=1)
            replaced = True
        out.append(body + ending)
    return "".join(out)


def cursor_prompt(prompt: str, resumed: bool = False, preamble: str = CURSOR_PREAMBLE) -> str:
    # Convert a prompt for Cursor: remove a leading mattpocock slash command, drop the kickoff boilerplate
    # lines and Claude Code adapter path, and put the pstack note in front of a new session (not a resumed one).
    prompt = _CURSOR_SKILL_COMMAND.sub("", prompt, count=1)
    prompt = _cursor_cleanup_lines(prompt)
    prompt = _cursor_drop_claude_code_paths(prompt)
    return prompt if resumed else preamble + prompt


def _cursor_sessions(inst: launcher.Instance, resume: str) -> list[Path]:
    """What resuming keeps: the folder its sessions are stored in (GROK_HOME/agent-host/sessions; GROK_HOME/sessions holds
    the prompt history alone, and without the folder -r finds no session; measured 2026-12-16). The rest is cleared."""
    launcher.checked_session_id(resume)
    chain = [inst.home]
    for name in Path(SESSIONS["cursor"]).parts:
        chain.append(chain[-1] / name)
    return [chain[-1]] if all(p.is_dir() and not p.is_symlink() for p in chain) else []


class CursorAdapter:
    name = "cursor"

    def __init__(self, settings: Cursor) -> None:
        self.settings = settings

    @staticmethod
    def typed(prompt: str) -> str:
        """A prompt as the program reads it from its standard input."""
        return prompt

    def launch(self, inst: launcher.Instance, prompt: str, max_budget_usd: Decimal,
               resume: str | None = None) -> launcher.Launch:
        """The prompt on standard input behind the boot; the instance's own GROK_HOME with the Kernel's config and the
        pstack copy as a plugin; the model through the gateway."""
        port = launcher.cursor_port(inst.state_dir)
        boot = (launcher.python(), "-I", "-c", EGRESS_BOOT, str(inst.state_dir / GATEWAY_SOCKET), str(port))
        argv = (*boot, *cursor_argv(resume))  # first: it checks the plugin copies before cursor_plugin_files reads one
        plugin_files, executable = cursor_plugin_files(inst)
        return launcher.Launch(argv, env=(("GROK_HOME", str(inst.home / ".grok")),), relay=True, port=port,
                               files=((".grok/config.toml", cursor_config(self.settings, port, inst.role)), *plugin_files),
                               executable=executable,
                               keep=_kept(inst, _cursor_sessions(inst, resume)) if resume else (),
                               stdin=cursor_prompt(prompt, bool(resume)))

    def outcome(self, inst: launcher.Instance, stdout: str, exit_code: int, stderr: str = "") -> CallOutcome:
        return dataclasses.replace(cursor_outcome(stdout, exit_code, stderr), writes=cursor_writes(stdout, inst.write_zone))

    def unready(self, k) -> Unready | None:
        """Its program is where an instance can run it; its model key is where no instance can read it and the Kernel can."""
        if missing := not_installed(self.name):
            return missing
        why = cursor_problem(self.settings, k.home)
        return Unready(why, fix=cursor_what_to_do(k, type(self.settings)).strip()) if why else None

    def capped(self, k, run: str) -> Unready | None:
        cap, why = token_gate(self.settings, k.kernel_dir, run)
        if cap == "per_day":
            return Unready(why, until=tomorrow())
        return Unready(why, fix="raise this limit in the Kernel config first") if cap else None


# ====================================================================== Antigravity (agy), headless (ADR-0053)
# Google's program. It holds no login either, and what it needs from the Kernel is what Cursor needs: the gateway behind
# EGRESS_BOOT, which puts the real key in, and settings of the same form (Antigravity). What is its own:
# modelProvider "gemini" and GOOGLE_GEMINI_BASE_URL send its model requests to the gateway. GEMINI_API_KEY must not be empty,
# so it holds a key that is none.
# It takes its prompt and gives its answers as lines of JSON.
# It opens a terminal for every command, and the macOS sandbox closes terminals (launcher.NO_TERMINALS). Its own tool for
# commands is therefore denied, and it gets one that needs no terminal (kernel/command_tool.py).
# --dangerously-skip-permissions leaves the boundary to the Kernel's sandbox: what is denied by name stays denied.
# --disable-slash-commands takes a prompt that begins with "/" for a prompt.
# It reports how it is used to Google and has no setting against that for work with a key. It needs no address but its model's, so
# on macOS its proxy leads nowhere, and only the tool for commands gets the real one. The Linux sandbox has no network anyway.
ANTIGRAVITY_PROXIES = ("HTTPS_PROXY", "HTTP_PROXY")
ANTIGRAVITY_ALONE = ("/usr/bin/env", *(f"{name}=http://127.0.0.1:1" for name in ANTIGRAVITY_PROXIES))
ANTIGRAVITY_LONGEST = 190_000  # bytes of a prompt: it cuts a message off at 192,000, with a few words of its own in it
ANTIGRAVITY_HOME = ".gemini/antigravity-cli"  # its settings and its conversations, under the instance's home
COMMAND_TOOL = "sia/command_tool.py"  # where the instance finds the tool for commands, under its home
ANTIGRAVITY_COMMANDS = "mcp_sia_run"  # its name there: mcp_<the server>_<the tool>
ANTIGRAVITY_PREAMBLE = ("(Kernel note: you are Antigravity; the instructions below were written for Claude Code too. Where they "
                        "mention the Agent tool or subagents, do those steps yourself, one after another. Run every command with "
                        f"{ANTIGRAVITY_COMMANDS}: run_command does not work here, and nobody answers ask_question. The pstack plugin is "
                        "installed; read its poteto-mode guide at {pstack}/skills/poteto-mode/SKILL.md and work that way.)\n\n")
ANTIGRAVITY_SETTINGS = {
    "modelProvider": "gemini", "artifactReviewPolicy": "always-proceed", "allowNonWorkspaceAccess": True, "enableTerminalSandbox": False,
    "permissions": {"deny": ["command(*)"]}, "sharedServer": "off", "useG1Credits": False, "notifications": False,
    "showFeedbackSurvey": False, "showTips": False}
ANTIGRAVITY_REPORT = "AGY_ERROR: "  # on standard error, in front of what ended a turn, as JSON
ANTIGRAVITY_CUT = "exceeded the output token limit"  # its words when the model's reply was cut at its greatest length, five times
ANTIGRAVITY_UNKNOWN = re.compile(r"\binvalid model selection [^\n]*\nAvailable models:\n((?: +\S[^\n]*\n?)+)")  # there too


def antigravity_files(inst: launcher.Instance) -> tuple[tuple[tuple[str, str], ...], tuple[str, ...]]:
    """Launch.files and Launch.executable: its settings, the tool for commands and who starts it, and the pstack copy as a
    plugin, whose list of contents agy looks for in the plugin's own folder."""
    plugin, executable = own_pstack_files(inst)
    about = launcher.PLUGINS["pstack"].copy / ".claude-plugin" / "plugin.json"
    real = {} if launcher.SYSTEM == "linux" else launcher.build_env(inst)
    proxies = {name: real[name] for name in ANTIGRAVITY_PROXIES if name in real}
    left_out = [*launcher.LAUNCH_ENV["antigravity"], *(name for name in ANTIGRAVITY_PROXIES if real and name not in proxies)]
    tool = {"command": launcher.python(), "args": ["-I", str(inst.home / COMMAND_TOOL), *left_out], "env": proxies,
            "cwd": str(inst.write_zone), "timeoutSeconds": -1,  # the tool has a time limit of its own
            "tools": {"run": {"eager": True, "background": "off"}}}
    return ((f"{ANTIGRAVITY_HOME}/settings.json", json.dumps(ANTIGRAVITY_SETTINGS, indent=2) + "\n"),
            (".gemini/config/mcp_config.json", json.dumps({"mcpServers": {"sia": tool}}, indent=2) + "\n"),
            (COMMAND_TOOL, Path(__file__).with_name("command_tool.py").read_text(encoding="utf-8")),
            (f"{OWN_PSTACK['antigravity']}/plugin.json", about.read_text(encoding="utf-8")), *plugin), executable


def antigravity_argv(model: str, resume_session: str | None = None) -> list[str]:
    """agy's command line. A model named without a level of effort works at the level that Google chose for it."""
    launcher.verify_plugin_copies()
    return [str(launcher.program_file("antigravity")), "--input-format", "stream-json", "--output-format", "stream-json",
            "--model", model, "--dangerously-skip-permissions", "--disable-slash-commands",
            *(("--conversation", launcher.checked_session_id(resume_session)) if resume_session else ())]


def _antigravity_sessions(inst: launcher.Instance, resume: str) -> list[Path]:
    """What resuming keeps: that conversation's database and its folder of notes. The rest is cleared."""
    sid = launcher.checked_session_id(resume)
    talks, notes = inst.home / SESSIONS["antigravity"], inst.home / ANTIGRAVITY_NOTES
    if any(p.is_symlink() for p in (inst.home, talks.parent.parent, talks.parent, talks, notes)):
        return []
    return [p for p in (*sorted(talks.glob(f"{sid}*")), notes / sid) if p.exists() or p.is_symlink()]


def antigravity_outcome(stdout: str, exit_code: int, stderr: str = "") -> CallOutcome:
    """agy's output: its result line. A call went through only with the status SUCCESS, no reason for an early end and exit code 0,
    because after a turn that failed agy can exit with 0. Its response holds all that the agent said in between too, so the last
    words come from the last step that has any. It reports no dollars, and the tokens of the whole conversation: the gateway counts
    this call's."""
    session, result, said = "", {}, {}
    for line in filelock.json_lines(stdout):
        try:
            ev = json.loads(line)
        except (ValueError, RecursionError):
            continue
        if isinstance(ev, dict):
            session = session or str(ev.get("conversation_id") or "")
            result = ev["result"] if ev.get("event") == "result" and isinstance(ev.get("result"), dict) else result
            step = _arguments(ev.get("step_update"))
            if step.get("step_type") == "agent_response":  # one with the state ERROR was thrown away
                at, more = str(step.get("step_index")), str(step.get("text_delta") or "")
                said[at] = said.get(at, "") + more if step.get("state") != "ERROR" else ""
    session = str(result.get("conversation_id") or session)
    if exit_code == 0 and result.get("status") == "SUCCESS" and not result.get("finished_reason"):
        return CallOutcome(True, None, [str(result.get("response") or ""), *filter(None, said.values())][-1], session)
    return dataclasses.replace(CallOutcome(False, None, "", session), **antigravity_failure(result, stderr, session, exit_code))


def antigravity_failure(result: dict, stderr: str, session: str, exit_code: int) -> dict:
    """Why a call failed and what a person can do, as fields of CallOutcome: agy says it in the result line, or in a line of its
    own on standard error. Words for the record, never a stop, as for Cursor (cursor_outcome)."""
    if taken := no_port("Antigravity", session, stderr):
        return taken
    lines = [x for x in filelock.json_lines(stderr) if x.strip()]
    said = str(result.get("error") or "")
    for line in lines:
        if not said and line.startswith(ANTIGRAVITY_REPORT):
            said = str(_arguments(line[len(ANTIGRAVITY_REPORT):]).get("short_error") or "")
    fix = "Read its full output in this Run's process log."
    if ANTIGRAVITY_CUT in said:
        return {"output": "The model's reply grew longer than it can give in one piece, so it was cut off and lost.",
                "fix": CUT_FIX, "own_cause": True, "cut": can_go_on(session, "reply")}
    if not session and (said or lines):  # it never began
        return {"output": f"Antigravity did not start: {wiped((said or lines[0]).splitlines()[0], CURSOR_REPORT_MAX).rstrip('.')}.",
                "fix": fix, "own_cause": True}
    return {"output": f"Antigravity said: {wiped(said, CURSOR_REPORT_MAX).rstrip('.')}." if said else
                      f"Antigravity gave no result (it exited with code {exit_code}).", "fix": fix}


_ANTIGRAVITY_STEPS = {
    "read_file": (doing.READS, "Path"), "write_file": (doing.CHANGES, "Path"), "edit_file": (doing.CHANGES, "Path"),
    ANTIGRAVITY_COMMANDS: (doing.RUNS, "description"), "search_web": (doing.SEARCHES, "query"), "manage_task": (doing.WAITS, ""),
}


def antigravity_steps(out: bytes) -> Iterator[doing.Event]:
    """What agy did so far, by its output, which may end in the middle of a line. It says no times."""
    for line in _output_lines(out, b'{"event":"step_update"'):
        step = line.get("step_update")
        if isinstance(step, dict) and step.get("step_type") == "tool":
            told, call = _arguments(step.get("tool_info")), f"{step.get('conversation_id')} {step.get('step_index')}"
            yield _step(call, _ANTIGRAVITY_STEPS, str(step.get("tool_name")), _arguments(told.get("parameters")))
            if step.get("state") != "ACTIVE":
                yield doing.Ended(call)


class AntigravityAdapter(CursorAdapter):
    name = "antigravity"

    @staticmethod
    def typed(prompt: str) -> str:
        return json.dumps({"event": "user", "message": {"content": prompt}}, ensure_ascii=False) + "\n"

    def launch(self, inst: launcher.Instance, prompt: str, max_budget_usd: Decimal,
               resume: str | None = None) -> launcher.Launch:
        port = launcher.cursor_port(inst.state_dir)
        boot = (launcher.python(), "-I", "-c", EGRESS_BOOT, str(inst.state_dir / GATEWAY_SOCKET), str(port))
        alone = () if launcher.SYSTEM == "linux" else ANTIGRAVITY_ALONE
        argv = (*boot, *alone, *antigravity_argv(asked_for(self.settings, inst.role)[0], resume))  # first: it checks the plugin copies
        files, executable = antigravity_files(inst)
        env = ("GEMINI_API_KEY", OPENCODE_KEY), ("GOOGLE_GEMINI_BASE_URL", f"http://127.0.0.1:{port}"), ("AGY_CLI_DISABLE_AUTO_UPDATE", "true")
        note = ANTIGRAVITY_PREAMBLE.replace("{pstack}", str(pstack_dir(inst)))  # here, before it becomes a string of JSON
        prompt = cursor_prompt(prompt, bool(resume), note)
        if len(prompt.encode()) > ANTIGRAVITY_LONGEST:
            raise ConfigError(f"The prompt for Antigravity is too long ({len(prompt.encode())} bytes, at most {ANTIGRAVITY_LONGEST}); "
                              "it did not start.")
        return launcher.Launch(argv, env=env, relay=True, port=port, files=files, executable=executable, stdin=self.typed(prompt),
                               keep=_kept(inst, _antigravity_sessions(inst, resume)) if resume else ())

    def outcome(self, inst: launcher.Instance, stdout: str, exit_code: int, stderr: str = "") -> CallOutcome:
        out = antigravity_outcome(stdout, exit_code, stderr)
        if out.session_id or not (unknown := ANTIGRAVITY_UNKNOWN.search(stderr)):
            return out
        model, where = asked_for(self.settings, inst.role)
        known = ", ".join(gemini.choices(unknown[1], model))
        return CallOutcome(
            False, None, f"Antigravity does not know the model {model}, only {known}. After `agy update` it may know more",
            stop=Gone(self.settings.section, inst.role, model, self.settings.base_url,
                      f"In the Kernel config, name one that Antigravity knows in {where}"))


STEPS = {"cursor": cursor_steps, "claude-code": claude_steps, "antigravity": antigravity_steps}  # by the program's family (supply.Program)
# The settings each program that may relay reads from the Kernel config: by program name, the section is its own. A new one is added here.
GATEWAY_SETTINGS = {"opencode": opencode_settings, "cursor": cursor_settings, "antigravity": antigravity_settings}


def gateway(kernel_dir: Path, run: str, config: dict, program: str, role: str = "", model: str = "") -> Gateway:
    """The model gateway of one call whose launch relays, with the settings of the relaying program in force now (config):
    a cap raised during a Run counts from its next call. role and model: whose call it is and the model it asks for.
    Raises ConfigError when it cannot be set up."""
    if program not in GATEWAY_SETTINGS:
        raise ConfigError(f"SIA did not start the call: {program} relays to the model gateway, which has no settings for it.")
    return Gateway(GATEWAY_SETTINGS[program](config.get(program)), kernel_dir, run, role, model)


def still_gone(config: dict, gone: dict) -> bool:
    """Whether the Kernel config still asks the same address for the model a Run found gone (Gone, as a dict): asking
    again would end the same. A section that cannot be read has not been put right."""
    try:
        settings = GATEWAY_SETTINGS[gone["program"]](config.get(gone["program"]))
    except ConfigError:
        return True
    return (asked_for(settings, gone["role"])[0], settings.base_url) == (gone["model"], gone["base_url"])


# ====================================================================== the model gateway (ADR-0030)
#
# The sandbox has no network and no model key. Before each call the Kernel puts a local socket in this instance's state
# folder; OpenCode in the sandbox connects to a port in its own sandbox, and GATEWAY_BOOT joins that port to the
# socket. The Kernel puts in the real key, passes the request to the gateway, counts tokens on the way, and stops
# passing requests once a cap is reached.

GATEWAY_SOCKET = launcher.GATEWAY_SOCKET
SOCKET_PATH_MAX = 100  # bytes; macOS takes 104 and Linux 108
# Runs in the sandbox: listens on the port, joins it to the socket, then starts the command after it; it exits when the
# command exits, with the same exit code.
GATEWAY_BOOT = """
import os, socket, subprocess, sys, threading
path, port, command = sys.argv[1], int(sys.argv[2]), sys.argv[3:]

def copy(a, b):
    try:
        while data := a.recv(65536):
            b.sendall(data)
    except OSError:
        pass
    try:
        b.shutdown(socket.SHUT_WR)
    except OSError:
        pass

def serve(client):
    with client, socket.socket(socket.AF_UNIX) as up:
        try:
            up.connect(path)
        except OSError:
            return
        back = threading.Thread(target=copy, args=(up, client), daemon=True)
        back.start()
        copy(client, up)
        back.join()

def listen(server):
    while True:
        threading.Thread(target=serve, args=(server.accept()[0],), daemon=True).start()

server = socket.create_server(("127.0.0.1", port))
threading.Thread(target=listen, args=(server,), daemon=True).start()
code = subprocess.Popen(command, stdin=subprocess.DEVNULL).wait()
sys.stdout.flush()
os._exit(code if code >= 0 else 128 - code)
"""
# The same boot in front of a program with a way out of the Linux sandbox (launcher.Launch, ADR-0039): the port
# is its proxy and the socket the Kernel's egress relay (kernel/egress.py), not the model gateway. Its program keeps
# its standard input (the prompt) and the descriptors the Kernel handed over (a login token's pipe), which the boot
# above gives OpenCode none of; the boot's own sockets are never inherited (Python makes them non-inheritable).
EGRESS_BOOT = GATEWAY_BOOT.replace("subprocess.Popen(command, stdin=subprocess.DEVNULL)",
                                   "subprocess.Popen(command, close_fds=False)")
if EGRESS_BOOT == GATEWAY_BOOT:
    raise ImportError("agents.EGRESS_BOOT: the line it changes in GATEWAY_BOOT is gone")


def through_egress(inst: launcher.Instance, launch: launcher.Launch) -> launcher.Launch:
    """On Linux, launch behind EGRESS_BOOT with its way out (launcher.serving_egress opens the program's own hosts);
    elsewhere launch as it is (on macOS the sandbox's own network rules apply)."""
    if launcher.SYSTEM != "linux":
        return launch
    return dataclasses.replace(launch, argv=(*_egress_boot(inst), *launch.argv), egress=True)


def with_packages(inst: launcher.Instance, launch: launcher.Launch, hosts: tuple[str, ...]) -> launcher.Launch:
    """launch with a way out to hosts too, which projects.packages names (none off Linux). It stands behind one EGRESS_BOOT: its own
    way out's, or one more in front of whatever it starts with, which can be the boot of a model gateway."""
    if not hosts:
        return launch
    boot = () if launch.egress else _egress_boot(inst)
    return dataclasses.replace(launch, argv=(*boot, *launch.argv), packages=hosts)


def _egress_boot(inst: launcher.Instance) -> tuple[str, ...]:
    return (launcher.python(), "-I", "-c", EGRESS_BOOT, str(inst.state_dir / launcher.EGRESS_SOCKET), str(launcher.EGRESS_PORT))
PATHS = ("/responses", "/chat/completions")
CAPS = {"per_call": "per call", "per_run": "per Run", "per_day": "per day"}
MAX_HEADERS = 32 * 1024
MAX_BODY = 64 * 1024 * 1024
UPSTREAM_TIMEOUT_SECONDS = 600
STOP_WAIT_SECONDS = 5
# Tokens that a request can use without a byte of them in it or in its answer: a conversation the service kept, a picture
# it fetched, reasoning it does not show. No model reads or writes more than this at once. An honest count is never cut.
UNSEEN_TOKENS = 2_000_000
LINE_MAX = 1024 * 1024  # bytes of one line of an answer that _Scrub holds back
AFTER_CAP_SECONDS = 5  # time left for the program to wrap up after a cap; OpenCode retries a 429 forever: no waiting
KEEP_RUNS = 300
KEEP_DAYS = 8  # files of the token log, one for each day with an answer
TELL_SECONDS = 10  # how often a long answer says in that log how far it is
CHARACTERS_OF_A_TOKEN = 3.3  # thought, said and meant for tools: the middle of 393 calls of one model, 2.6 to 3.7 for most
# The upstream's own quota refusal (#715, ADR-0035): this many 429s with no success between, the first and the last
# at least REFUSAL_SPAN_SECONDS apart (a short burst is rate limiting that OpenCode rides out by itself).
REFUSALS_IN_A_ROW = 3
REFUSAL_SPAN_SECONDS = 10
# Any one pause lasts at least a minute (a Run carried on at once only meets the refusal again) and at most a day
# (a wait still in force then simply pauses again).
REFUSAL_WAIT = (60, 86400)
# When nothing in the refusal says when. The gateway passes OpenCode only Content-Type, so OpenCode backs off blindly
# and a per-minute rate limit can outlast ten seconds: an hour would idle all OpenCode work for a passing limit.
# A quota that is really used up pauses again after ten minutes, at the cost of three requests.
REFUSAL_FALLBACK_SECONDS = 600
REFUSAL_BODY_BYTES = 64 * 1024  # the most of a refusal's body that is read and passed on
LIST_MAX = 8 << 20  # the most of a service's list of its models that is read
MODEL_GONE = "model_not_found"  # the code of an endpoint's error when it does not have the model asked for
# The codes by which OpenAI (HTTP 429) and the gateways one-api and new-api (HTTP 403) say that a balance, or what a key may use of it, is
# used up or does not cover a request.
NO_CREDIT = ("insufficient_quota", "insufficient_user_quota", "pre_consume_token_quota_failed")
GONE_IN_A_ROW = 2  # such answers that end the call: the first, and one repeat in case it was a slip
# Body fields read for the reset time: the key without case, "_" and "-" is one of these, optionally ending in
# s / sec / seconds, or ms / millis / milliseconds (the number is then milliseconds). retry_after, retry_in,
# resets_in, reset_after are a time from now; resets_at, reset_at, reset_time are a point in time.
_WAIT_KEY = re.compile(r"(?:retryafter|retryin|retrydelay|resetsin|resetin|resetafter|(?P<at>resetsat|resetat|resettime))"
                       r"(?P<unit>s|sec|seconds|ms|millis|milliseconds)?")
_WAIT_ISO = re.compile(r"(?P<day>[0-9]{4}-[0-9]{2}-[0-9]{2})[T ](?P<minute>[0-9]{2}:[0-9]{2})"
                       r"(?::(?P<second>[0-9]{2})(?:\.(?P<fraction>[0-9]{1,9}))?)?"
                       r"(?:(?P<utc>Z)|(?P<zone>[+-][0-9]{2}):?(?P<zone_minutes>[0-9]{2}))")


def refusal_until(headers: dict, body: bytes, now: float) -> float:
    """When to try the gateway again after it refused for quota (ADR-0035): the first of these that names a time,
    clamped to REFUSAL_WAIT from now. A Retry-After header (_retry_after), then a
    retry-after-ms header, then the named fields of a JSON body (_body_wait), else REFUSAL_FALLBACK_SECONDS.
    headers have lower-case names. Free text is never read: echoed model output cannot set the pause."""
    until = _retry_after(str(headers.get("retry-after", "")).strip(), now)
    ms = _number(str(headers.get("retry-after-ms", "")).strip())
    if until is None:
        until = now + ms / 1000 if ms else _body_wait(body, now)
    if until is None:
        until = now + REFUSAL_FALLBACK_SECONDS
    least, most = REFUSAL_WAIT
    return min(max(until, now + least), now + most)


def _number(value) -> float | None:
    """A positive number, or a string of digits that is one. Past 1e15 it only needs to be far: it counts as 1e15."""
    if isinstance(value, str) and re.fullmatch(r"[0-9]+(?:\.[0-9]+)?", value):
        value = float(value)
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not value > 0:
        return None
    return float(min(value, 1e15))


def _retry_after(text: str, now: float) -> float | None:
    """RFC 9110 Retry-After: whole seconds from now (0 is now), or an HTTP-date with its zone after now. A non-integer
    such as 1.5 is not RFC but plainly means very soon: now. The clamp makes now a minute. None for anything else:
    no header, a negative number, words, a date already past."""
    if re.fullmatch(r"[0-9]+", text):
        return now + (_number(text) or 0)
    if re.fullmatch(r"[0-9]+\.[0-9]+", text):
        return now
    try:
        at = email.utils.parsedate_to_datetime(text)
    except (TypeError, ValueError, IndexError, OverflowError):
        return None
    return at.timestamp() if at.tzinfo and at.timestamp() > now else None


def _body_wait(body: bytes, now: float) -> float | None:
    """The earliest time after now that the named fields (_WAIT_KEY) of a JSON body give, at most eight levels deep."""
    try:
        data = json.loads(body[:REFUSAL_BODY_BYTES].decode("utf-8"))
    except (ValueError, RecursionError):
        return None
    found, todo = [], [(data, 0)]
    while todo:
        node, depth = todo.pop()
        for key, value in node.items() if isinstance(node, dict) else enumerate(node) if isinstance(node, list) else ():
            if isinstance(value, (dict, list)):
                if depth < 8:
                    todo.append((value, depth + 1))
                continue
            named = _WAIT_KEY.fullmatch(re.sub(r"[_-]", "", key.lower())) if isinstance(key, str) else None
            when = _field_time(named, value, now) if named else None
            if when is not None and when > now:
                found.append(when)
    return min(found, default=None)


def _field_time(named: re.Match, value, now: float) -> float | None:
    """One named field as a time: an ISO 8601 time with its zone, or a number of seconds (milliseconds when the key
    says so). A point-in-time key without a unit takes a number past 1e11 for epoch milliseconds."""
    if isinstance(value, str) and (iso := _WAIT_ISO.fullmatch(value)):
        # Written out in the one form Python 3.10's fromisoformat reads (no Z, 3 or 6 digits of fraction).
        zone = "+00:00" if iso["utc"] else f"{iso['zone']}:{iso['zone_minutes']}"
        fraction = (iso["fraction"] or "").ljust(6, "0")[:6]
        try:
            return datetime.fromisoformat(f"{iso['day']}T{iso['minute']}:{iso['second'] or '00'}.{fraction}{zone}"
                                          ).timestamp()
        except (ValueError, OverflowError):
            return None
    unit = named["unit"] or ""
    n = _number(value.removesuffix("s") if isinstance(value, str) and not unit and not named["at"] else value)  # Google's "36s"
    if n is None:
        return None
    n = n / 1000 if unit.startswith("m") or (named["at"] and not unit and n > 1e11) else n
    return n if named["at"] else now + n


KEY = re.compile(rb"[!-~]{8,4096}")


def read_key(path: Path) -> str:
    """Read the model key. No error ever carries its content."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError as e:
        raise ConfigError(f"The model key file {path} cannot be opened ({e.strerror}).") from None
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_uid != os.getuid() or stat.S_IMODE(st.st_mode) != 0o600:
            raise ConfigError(f"The model key file {path} must be a regular file you own, with mode 600.")
        raw = os.read(fd, 8192).strip()
    finally:
        os.close(fd)
    if not KEY.fullmatch(raw):
        raise ConfigError(f"The model key file {path} does not hold what looks like a key (one line, no spaces).")
    return raw.decode("ascii")


class TokenLedger:
    """The tokens the gateway programs spent: today, and per Run. Kept in the Kernel's storage, so a Kernel restart does not reset
    them; today's count starts from zero on a new day (this machine's date). Each program has a limit of its own for the day, so
    today is counted for each too: program is the one that this ledger asks and adds for, "" for all of them together."""

    def __init__(self, kernel_dir: Path, program: str = "") -> None:
        self.file, self.program = Path(kernel_dir) / "state" / "tokens.json", program

    def _load(self) -> dict:
        today = time.strftime("%Y-%m-%d")
        try:
            data = json.loads(self.file.read_text())
            kept = {"day": data["day"], "used": int(data["used"]), "runs": {str(k): int(v) for k, v in data["runs"].items()},
                    "by": {str(k): int(v) for k, v in data.get("by", {}).items()}}
        except FileNotFoundError:
            kept = {"day": today, "used": 0, "runs": {}, "by": {}}
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            raise ConfigError(f"The token record {self.file} is broken: today's usage is unknown, so a program that "
                              "counts by it does not run for now. Fix it, or delete it to count from zero.") from None
        return kept if kept["day"] == today else {**kept, "day": today, "used": 0, "by": {}}

    def used(self, run: str) -> tuple[int, int]:
        """(tokens this Run used, tokens this program used today). What was booked today for no program, as by a Kernel from
        before there was a count for each, stands against every one."""
        data = self._load()
        others = sum(n for name, n in data["by"].items() if self.program and name != self.program)
        return data["runs"].get(run, 0), data["used"] - others

    def add(self, run: str, n: int) -> None:
        with filelock.rewriting(self.file, self._load) as data:
            data["used"] += n
            if self.program:
                data["by"][self.program] = data["by"].get(self.program, 0) + n
            total = data["runs"].pop(run, 0) + n
            data["runs"] = dict([*data["runs"].items(), (run, total)][-KEEP_RUNS:])


class TokenLog:
    """What each answer of a model took, for whoever shows SIA at work: a line each, in a file for each day. An answer can take
    minutes, so meanwhile a line now and then says how far it is, with nothing but its `output`; of the lines with one `from` the last
    one counts. No limit goes by this log, so a line that cannot be written is left out."""

    def __init__(self, kernel_dir: Path, run: str, role: str) -> None:
        self.folder, self.who = Path(kernel_dir) / "state" / "token-log", {"run": run, "role": role}

    def add(self, since: float, tokens: dict) -> None:
        file = self.folder / f"{datetime.fromtimestamp(since):%Y-%m-%d}.jsonl"
        # Two answers to one Run can begin in the same millisecond, and `from` tells them apart
        line = json.dumps({"from": round(since, 6), "to": round(time.time(), 6), **self.who, **tokens})
        try:
            self.folder.mkdir(parents=True, exist_ok=True)
            begun = file.exists()
            with open(file, "a") as f:
                f.write(line + "\n")
            for old in [] if begun else sorted(self.folder.glob("*.jsonl"))[:-KEEP_DAYS]:
                old.unlink(missing_ok=True)
        except OSError:
            pass


def token_gate(settings: OpenCode, kernel_dir: Path, run: str) -> tuple[str, str]:
    """Whether the per-Run or the daily token limit is reached: (which one, in plain words), both empty when not."""
    of_run, today = TokenLedger(kernel_dir, settings.section).used(run)
    if today >= settings.limits["per_day"]:
        return "per_day", _cap_text(settings, "per_day", today)
    if of_run >= settings.limits["per_run"]:
        return "per_run", _cap_text(settings, "per_run", of_run)
    return "", ""


def _cap_text(settings: OpenCode, cap: str, used: int) -> str:
    return (f"{type(settings).__name__} used {used} tokens and reached the {CAPS[cap]} limit "
            f"(the Kernel config's {settings.section}.limits.{cap}, now {settings.limits[cap]}).")


def cursor_login_problem(k, kind: type[Cursor] = Cursor) -> str:
    """What stops a program with these settings before a Run: its Kernel config section and its key file. No call is made."""
    try:
        settings = cursor_settings(k.config.raw().get(kind.section), kind)
    except ConfigError as e:
        return str(e)
    return cursor_problem(settings, k.home)


def cursor_what_to_do(k, kind: type[Cursor] = Cursor) -> str:
    """What a person does when it cannot start: its login is the endpoint, the model and the key of its section."""
    p, s = supply.program(kind.section), kind.section
    asks, named = (("the key and the model again, and for an HTTP proxy where it cannot connect", f"{s}.model") if p.service else
                   ("the service's base URL, the key and the model again", f"{s}.base_url, {s}.model"))
    return (f"Run `sia --home {shlex.quote(str(k.home))} {p.login}` in a terminal: it asks for {asks}, and "
            f"tries them. Or correct them in the Kernel config: {named} and the file that {s}.key_file names.\n")


RELAY_LOGIN = {kind.section: kind for kind in (Cursor, Antigravity)}


def relay_login(k, program: str, what: str) -> str | None:
    """The login problem or the fix for a program in RELAY_LOGIN, None for any other program. what is "problem" or
    "fix"."""
    kind = RELAY_LOGIN.get(supply.program(program).settings)
    if kind is None:
        return None
    return cursor_login_problem(k, kind) if what == "problem" else cursor_what_to_do(k, kind)


def _usage_line(read, name: str, kernel_dir: Path, raw) -> str:
    try:
        settings = read(raw)
        (_, today), cap = TokenLedger(kernel_dir, settings.section).used(""), settings.limits["per_day"]
        return f"{name} used {today} tokens today (daily limit {cap})" + (
            "; limit reached, it carries on tomorrow." if today >= cap else ".")
    except ConfigError as e:
        return str(e)


def token_status(kernel_dir: Path, raw: dict) -> str:
    """The token lines of `sia status`: one per gateway program the Kernel config names, joined by a newline.
    An empty string when it names none."""
    if not isinstance(raw, dict):
        return ""
    return "\n".join(_usage_line(read, supply.program(name).plain, kernel_dir, raw[name])
                     for name, read in GATEWAY_SETTINGS.items() if isinstance(raw.get(name), dict))


def tomorrow() -> float:
    """The next midnight on this machine."""
    day = datetime.now().astimezone().date() + timedelta(days=1)
    return datetime(day.year, day.month, day.day).timestamp()


def usage_of(data) -> dict | None:
    """The usage one gateway response (or one item of a stream) reports, in the Kernel's terms; None when there is
    none."""
    if not isinstance(data, dict):
        return None
    inner = data.get("response") if isinstance(data.get("response"), dict) else {}
    u = data.get("usage") or inner.get("usage")
    if not isinstance(u, dict):
        return None

    def num(where, *names) -> int:
        found = [where.get(x) for x in names] if isinstance(where, dict) else []
        return max([x for x in found if isinstance(x, int) and not isinstance(x, bool) and x > 0], default=0)
    total_in, out = num(u, "input_tokens", "prompt_tokens"), num(u, "output_tokens", "completion_tokens")
    out = max(out, num(u, "total_tokens") - total_in)
    if not total_in and not out:
        return None
    cached = min(total_in, max(num(u.get(x), "cached_tokens") for x in ("input_tokens_details", "prompt_tokens_details")))
    reasoning = max(num(u.get(x), "reasoning_tokens") for x in ("output_tokens_details", "completion_tokens_details"))
    return {"input": total_in - cached, "cache_read": cached, "cache_write": 0, "output": out, "reasoning": reasoning}


def written_in(data) -> int:
    """How many characters of the model's own one item of a stream brings: what it thinks, says and gives to a tool, by
    whatever name the service calls it."""
    if not isinstance(data, dict):
        return 0
    choices = data.get("choices") if isinstance(data.get("choices"), list) else []

    def size(x) -> int:
        if isinstance(x, dict):
            return sum(size(v) for key, v in x.items() if key not in ("role", "type", "id", "name"))
        return sum(map(size, x)) if isinstance(x, list) else len(x) if isinstance(x, str) else 0
    return sum(size(x.get("delta")) for x in (data, *choices) if isinstance(x, dict))


def answered(wire: Chat | gemini.Gemini, status: int, body: bytes) -> CallOutcome:
    """What a reply says to a question asked with no tools (calls.ask). ok only for one text the model finished by itself, in
    a reply that says nothing against it; else output is the Kernel's words for what was wrong, and error the endpoint's own:
    those can name an account, an address or a path, so they stay in local records."""
    text, why, said = wire.answer(status, body)
    return CallOutcome(False, None, why, error=wiped(said, CURSOR_REPORT_MAX)) if text is None else CallOutcome(True, None, text)


def chat_answer(status: int, body: bytes) -> tuple[str | None, str, str]:
    """A Chat Completions reply: its text, or None, what was wrong with it, and the endpoint's words for that (answered)."""
    try:
        data = json.loads(body, object_pairs_hook=once)
    except (ValueError, RecursionError):
        data = None
    data = data if isinstance(data, dict) else {}
    error, choices = data.get("error"), data.get("choices")
    choice = choices[0] if isinstance(choices, list) and len(choices) == 1 and isinstance(choices[0], dict) else {}
    message = choice.get("message") if isinstance(choice.get("message"), dict) else {}
    end, said = choice.get("finish_reason"), error.get("message") if isinstance(error, dict) else error
    if status != 200 or error:
        why = f"HTTP {status}" + (" and an error" if status == 200 else "")
    elif message.get("role") != "assistant":
        why = "HTTP 200 and a reply that is not one whole answer"
    elif message.get("refusal"):
        why, said = "the model refused to answer", message["refusal"]
    elif message.get("tool_calls") or message.get("function_call"):
        why = "the model asked for a tool, and it was offered none"
    elif end != "stop":
        why, said = "the model's answer was cut off", f"finish_reason {end}"
    elif not isinstance(message.get("content"), str) or not message["content"].strip():
        why = "the model's answer is empty"
    else:
        return message["content"], "", ""
    return None, why, str(said or "")


def spent(t: dict) -> int:
    """How many tokens one usage holds in all (reasoning is already in the output)."""
    return t["input"] + t["cache_read"] + t["cache_write"] + t["output"]


def _json_object(body: bytes) -> dict:
    try:
        data = json.loads(body)
    except (ValueError, RecursionError):
        return {}
    return data if isinstance(data, dict) else {}


def error_code(body: bytes):
    """The code of the error in an endpoint's answer, None when it names none. Its words are never read."""
    error = _json_object(body).get("error")
    return error.get("code") if isinstance(error, dict) else None


def says_gone(body: bytes) -> bool:
    """Whether an endpoint's answer says it does not have the model."""
    return error_code(body) == MODEL_GONE


class _UsageReader:
    """Finds the usage in a response as it passes: a stream line by line, anything else once it is all in. Of several,
    it takes the largest. Of a stream it also counts the characters that the model wrote so far."""

    def __init__(self, stream: bool, wire: Chat | gemini.Gemini) -> None:
        self.stream, self.wire = stream, wire
        self.rest, self.best, self.size, self.characters = b"", None, 0, 0

    def feed(self, chunk: bytes) -> None:
        self.size += len(chunk)
        if self.rest is None:
            return
        self.rest += chunk
        if self.stream:
            *lines, self.rest = self.rest.split(b"\n")
            for line in lines:
                self._line(line)
        if len(self.rest) > MAX_BODY:
            self.rest = None  # too big: stop looking, estimate by size

    def end(self) -> dict | None:
        if self.rest:
            self._line(self.rest) if self.stream else self._take(self.rest)
        return self.best

    def about(self) -> int:
        """How many tokens the model wrote so far, going by its text."""
        return round(self.characters / CHARACTERS_OF_A_TOKEN)

    def _line(self, line: bytes) -> None:
        if line.startswith(b"data:") and self.wire.worth_reading(line):
            self._take(line[5:])

    def _take(self, text: bytes) -> None:
        try:
            data = json.loads(text)
            found = self.wire.usage(data)
            if found and (self.best is None or spent(found) > spent(self.best)):
                self.best = found
            self.characters += self.wire.written(data)
        except (ValueError, RecursionError):
            pass


def keyless(key: str, body: bytes) -> bytes:
    """body, whole lines of JSON, without the key however JSON spells it, also in JSON inside one of its strings: as it
    is, with escaped slashes, or in \\u escapes."""
    if b"\\" not in body:
        return body.replace(key.encode(), b"[key]")
    spelled = "".join(rf"(?:\\*{re.escape(c)}|\\+u(?i:{ord(c):04x}))" for c in key)
    return re.sub(rf"(?<!\\){spelled}".encode(), b"[key]", body)


class _Scrub:
    """Takes the key out of the bytes passing through (keyless), however they are cut. JSON has no line break inside a
    text, so a line is passed on once it is whole, which is also the first moment a reader of a stream can use it. Of a
    line without an end only the last part is held back: more than the longest way to spell the key."""

    def __init__(self, key: str) -> None:
        self.key, self.held, self.most = key, bytearray(), 64 * len(key)

    def feed(self, chunk: bytes) -> bytes:
        whole = chunk.rfind(b"\n") + 1
        if whole:
            out = keyless(self.key, bytes(self.held) + chunk[:whole])
            self.held = bytearray(chunk[whole:])
            return out
        self.held += chunk
        if len(self.held) <= LINE_MAX + self.most:
            return b""
        data = keyless(self.key, bytes(self.held))
        self.held = bytearray(data[-self.most:])
        return data[:-self.most]

    def end(self) -> bytes:
        return keyless(self.key, bytes(self.held))


LEFT_OUT = "[its words are left out: they show a part of the model key]"
# What moves a terminal's cursor or colours its text: ANSI control sequences, whole.
_ESCAPES = re.compile(r"(?:\x1b\[|\x9b)[0-?]*[ -/]*[@-~]|(?:\x1b\]|\x9d)[^\x07\x1b\x9c]*(?:\x07|\x1b\\|\x9c)?|\x1b.", re.S)


def service_words(text: str, key: str) -> str:
    """What a model service said, or a program that worked with it: fit for a terminal and for a record. On one line,
    without a sign that prints nothing (a terminal's codes, one that turns the writing around), and LEFT_OUT in its place
    when it shows a part of the key. Every such text that leaves a call comes through here."""
    text = _ESCAPES.sub("", str(text)[:REFUSAL_BODY_BYTES])
    text = " ".join("".join(c if c.isprintable() else " " if c.isspace() else "" for c in text).split())
    return LEFT_OUT if text and _shows_key(text, key) else text


def _shows_key(text: str, key: str) -> bool:
    """Whether letters and digits of the key stand in text, whatever is between them: six in a row anywhere, or its first
    or last four in one word, which is how a service shows a key that it masks."""
    def bare(x: str) -> str:
        return "".join(c for c in x if c.isalnum()).casefold()
    whole, said = bare(key), bare(text)
    return any(whole[i:i + 6] in said for i in range(max(1, len(whole) - 5))) \
        or any(end in bare(word) for word in text.split() for end in (whole[:4], whole[-4:]))


def _turned_down(body: bytes, key: str) -> bytes:
    """The body of an answer that is no success, as the agent and its log get it: the service's own, unless a text in it
    shows a part of the key. Then only the error's code stays, which says what went wrong."""
    body = keyless(key, body)
    try:
        todo, texts = [json.loads(body)], []
        while todo:
            x = todo.pop()
            todo += [*x, *x.values()] if isinstance(x, dict) else x if isinstance(x, list) else []
            texts += [x] if isinstance(x, str) else []
    except (ValueError, RecursionError):
        texts = [body.decode("utf-8", "replace")]
    if not any(service_words(x, key) == LEFT_OUT for x in texts):
        return body
    error = _json_object(body).get("error")
    kept = {name: error[name] for name in ("code", "status") if isinstance(error, dict)
            and type(error.get(name)) in (str, int) and service_words(error[name], key) == str(error[name])}
    return json.dumps({"error": {"message": LEFT_OUT, **kept}}).encode()


def without_empty_turns(body: bytes) -> bytes:
    """A Chat Completions request without the messages in which the assistant says nothing and calls no tool, whatever it
    thought; the same bytes when there is none. Cursor keeps such a message when a turn is cut off, and sends one when the model
    only thought. Some services refuse the whole talk for it (HTTP 400), so that no later call could go on with that talk."""
    asked = _json_object(body)
    talk = asked.get("messages")
    if not isinstance(talk, list):
        return body
    said = [m for m in talk if not _says_nothing(m)]
    return body if len(said) == len(talk) else json.dumps({**asked, "messages": said}).encode()


def _says_nothing(m) -> bool:
    if not isinstance(m, dict) or m.get("role") != "assistant" or any(
            v for key, v in m.items() if key not in ("role", "content", "id", "name") and not key.startswith("reasoning")):
        return False
    parts = m["content"] if isinstance(m.get("content"), list) else [{"type": "text", "text": m.get("content")}]
    return all(isinstance(x, dict) and x.get("type") == "text" and not str(x.get("text") or "").strip() for x in parts)


@dataclass
class Reply:
    status: int
    kind: str                  # Content-Type
    chunks: Iterator[bytes]
    done: Callable[[], None]   # call it once at the end, whether or not all was sent: the tokens are booked here


def _refusal(status: int, said: dict) -> Reply:
    return Reply(status, "application/json", iter([json.dumps(said, ensure_ascii=False).encode()]), lambda: None)


# The gateway's own words for an answer that it does not pass on.
POINTS_ELSEWHERE = ("The service's address redirects to another one, which SIA does not follow. Its settings have to name "
                    "the final address")
COMPRESSED = "The service sends its answers compressed, though SIA asks for them plain, so SIA cannot read them"


class NoProxy(OSError):
    """Nothing answers at the proxy that the config names."""


class ProxyRefused(OSError):
    """The proxy did not connect to the service, so nothing was sent there."""


class NeverThere(TimeoutError):
    """No connection to the service was made in time, so nothing was sent there."""


# Sends upstream: (path, headers, body) -> (status, response headers, the response body in chunks)
Send = Callable[[str, dict, bytes], "tuple[int, dict, Iterator[bytes]]"]


@dataclass(frozen=True)
class Listed:
    """What came of asking a service which models it has. Nothing at all when it only does not say: some have no such list."""
    names: tuple[str, ...] = ()
    refused: int = 0  # the HTTP status by which it refused the key, and its own words for that
    said: str = ""
    lost: str = ""  # the name of the error by which the connection failed


class Gateway:
    """The model gateway of one call. handle touches no socket: given a request and a function that sends upstream, it
    returns the response."""

    def __init__(self, settings: OpenCode, kernel_dir: Path, run: str, role: str = "", model: str = "") -> None:
        self.settings, self.kernel_dir, self.run, self.role, self.model = settings, kernel_dir, run, role, model
        self.wire = settings.wire
        self.key = read_key(settings.key_file)
        self.ledger = TokenLedger(kernel_dir, settings.section)
        self.ledger.used(run)  # a broken record is reported before the program starts
        self.log = TokenLog(kernel_dir, run, role)
        self.tokens = {"input": 0, "cache_read": 0, "cache_write": 0, "output": 0, "reasoning": 0}
        self.hit, self.hit_text, self.hit_at = "", "", 0.0
        # Upstream 429s in this call; the streak since the last success and when it began; once they read as the
        # quota used up (_heard), when to try again. hit_text then says why the call ended.
        self.refused, self.streak, self.streak_at, self.refused_until = 0, 0, 0.0, None
        self.again_at = 0.0  # when the last refusal of the streak says to ask again
        self.quota_last = False  # whether the service's last answer refused this call's model for a quota
        # Answers of 500 and up or broken off, or no connection at all, since the service last answered anything else; and the last one.
        self.unserved, self.unserved_last = 0, ""
        self.gone = 0  # answers in a row that the endpoint does not have this call's model
        self.unseen = UNSEEN_TOKENS
        self.left_out = False  # whether a request went on without a message that says nothing
        self.closed, self.server = False, None
        self._lock, self._idle = threading.Lock(), threading.Condition()
        self._busy, self._socks = 0, set()  # connections upstream

    # ---- one request

    def handle(self, method: str, target: str, body: bytes, send: Send) -> Reply:
        """No header the instance sent goes upstream (its key's included)."""
        if method != "POST" or not self.wire.takes(target):
            return self.refuse(403, self.wire.only)
        if self._over():
            return self.refuse(429, self.hit_text)
        came, body = body, self.wire.sent(body)
        self.left_out = self.left_out or body is not came
        headers = {**self.wire.headers(self.key), "Content-Type": "application/json", "Accept": "*/*",
                   "Accept-Encoding": "identity", "User-Agent": "sia"}
        since = time.time()
        try:
            status, got, chunks = send(target, headers, body)
        except Exception as e:  # noqa: BLE001 - say only which kind, never its words
            if not isinstance(e, (ConnectionRefusedError, socket.gaierror, ssl.SSLCertVerificationError, NoProxy, ProxyRefused, NeverThere)):
                sent = _estimate(len(body), 0)  # already sent, so it may be billed: count more, not less
                self._charge(sent)
                self.log.add(since, sent)
            if not self.closed:  # closed: the Kernel cut this connection itself
                with self._lock:
                    self.unserved, self.unserved_last = self.unserved + 1, f"could not be reached ({type(e).__name__})"
            return self.refuse(502, f"Cannot reach the model gateway ({type(e).__name__})")
        got = {k.lower(): v for k, v in got.items()}
        if 300 <= status < 400:
            return self.refuse(502, POINTS_ELSEWHERE)
        if got.get("content-encoding", "identity").lower() != "identity":
            return self.refuse(502, COMPRESSED)
        kind = got.get("content-type", "application/json").replace(self.key, "[key]")
        reader, scrub = _UsageReader("event-stream" in kind, self.wire), _Scrub(self.key)
        head = bytearray()  # the start of the answer, read for a 429's reset time and an error's code only: never kept or written

        broke: list[bool] = []

        def relay() -> Iterator[bytes]:
            told = since
            try:
                for chunk in chunks:
                    reader.feed(chunk)
                    if status < 300 and time.time() - told >= TELL_SECONDS:
                        told = time.time()
                        self.log.add(since, {"output": reader.about()})
                    head.extend(chunk[:REFUSAL_BODY_BYTES - len(head)])
                    if status < 300:
                        yield scrub.feed(chunk)
                    elif len(head) >= REFUSAL_BODY_BYTES:
                        break
            except (OSError, http.client.HTTPException):
                broke.append(not self.closed)  # closed: the Kernel cut this connection itself
                raise
            yield scrub.end() if status < 300 else _turned_down(bytes(head), self.key)

        charged: list[int] = []

        def done() -> None:
            if charged:
                return
            charged.append(1)
            self._heard(status, got, bytes(head), target, body, any(broke))
            if status < 300:  # what the gateway turned down does not count
                said, by_size = _possible(reader.end(), len(body), reader.size, self.unseen), _estimate(len(body), reader.size)
                self._charge(said or by_size)
                # The size of a stream is mostly its wrapping: right for a cap, far too much for a picture of the work
                self.log.add(since, said or {**by_size, "output": reader.about() or by_size["output"]})
        return Reply(status, re.sub(r"[^ -~]", "", kind)[:200], relay(), done)

    def refuse(self, status: int, text: str) -> Reply:
        """The gateway's own no, in the form in which the program reads one of the service."""
        return _refusal(status, self.wire.refusal(status, text))

    def _heard(self, status: int, headers: dict, body: bytes, target: str, asked: bytes, broke: bool) -> None:
        """One answer from upstream to the request asked. A success ends a streak of 429s; other failures neither count
        nor end it. REFUSALS_IN_A_ROW 429s over REFUSAL_SPAN_SECONDS read as the quota used up, and so does one answer that
        says it by itself (used_up): the call ends (cut) and the Run waits until refused_until. Only the status, the count
        and that time are kept.
        An answer that the model is not there comes from a service that is, whatever its status. It counts only of the
        model this call asks for: the agent can ask for any other itself, and some programs ask a small one for a title. So
        does a key that may not (HTTP 403), which may hold for one model alone, one answer that says it by itself, and every
        refusal of a service in which each model has a quota of its own."""
        with self._lock:
            absent = self.wire.gone(status, body)
            lost = f"answered HTTP {status}" if status >= 500 and not absent else "broke off in the middle of an answer" if broke else ""
            self.unserved, self.unserved_last = (self.unserved + 1, lost) if lost else (0, "")
            if not absent:
                self.gone = 0
            elif self.wire.asks_for(self.model, target, asked):
                self.gone += 1
                if not self.hit:
                    self.hit_text = f"The endpoint answered HTTP {status}, that it does not have the model {self.model}"
            if status < 300:
                self.streak = 0
            if not self.hit and self.wire.key_refused(status, body) and (
                    status != 403 or self.wire.asks_for(self.model, target, asked)):
                # a login problem, nothing more goes upstream (ADR-0042)
                self._mark("login", f"The model service refused the key (HTTP {status})")
            alone = self.wire.used_up(status, body, time.time())
            self.quota_last = (status == 429 or alone is not None) and self.wire.asks_for(self.model, target, asked)
            if not self.quota_last:
                alone = None
                if status != 429 or self.wire.quota_by_model:
                    return
            now = time.monotonic()
            self.refused += status == 429
            if not self.streak:
                self.streak_at = now
            self.streak += 1
            self.again_at = alone and alone[0] or refusal_until(headers, body, time.time())
            if self.refused_until is None and (alone or self.streak >= REFUSALS_IN_A_ROW
                                               and now - self.streak_at >= REFUSAL_SPAN_SECONDS):
                self.refused_until = self.again_at
                if not self.hit:  # the gateway's own token cap came first: it stays the reason
                    self.hit_text = (f"The model service answered HTTP {status}: {alone[1]}" if alone else
                                     f"The model gateway answered HTTP 429 {self.streak} times in a row: the plan usage is used up")

    def _over(self) -> bool:
        with self._lock:
            if self.hit:
                return True
            limits = self.settings.limits
            try:
                of_run, today = self.ledger.used(self.run)
            except ConfigError as e:
                self._mark("per_day", str(e))
                return True
            for cap, used in (("per_day", today), ("per_run", of_run), ("per_call", spent(self.tokens))):
                if used >= limits[cap]:
                    self._mark(cap, _cap_text(self.settings, cap, used))
                    return True
        return False

    def _mark(self, cap: str, text: str) -> None:
        self.hit, self.hit_text, self.hit_at = cap, text, time.monotonic()

    def _charge(self, t: dict) -> None:
        with self._lock:
            for key, n in t.items():
                self.tokens[key] += n
            try:
                self.ledger.add(self.run, spent(t))
            except (ConfigError, OSError) as e:
                self._mark("per_day", f"Cannot record the tokens used ({e})")

    def cut(self) -> bool:
        """A cap was reached a while ago: time to end this call.
        The upstream refusing for quota, or not having the model, ends it at once: the program would only retry."""
        return self.refused_until is not None or self.gone >= GONE_IN_A_ROW or (bool(self.hit) and time.monotonic() - self.hit_at >= AFTER_CAP_SECONDS)

    def ended_by(self) -> Quota | Cap | Login | Gone | Unavailable | None:
        """What of the gateway's stops the call: its cap for the call or the Run, its daily cap (try again tomorrow), the
        upstream's quota refusal (try again when it said), a refused model key (a login problem), or an endpoint that does
        not have the model: hit_text says which.
        Else a service that was not there for the program's last request: not_served says so. That one cuts nothing: the
        program retries for as long as it does, and it counts only when the call then failed and the program named no
        cause of its own. A request the agent makes itself (curl to this port) cannot be told from the program's: both
        come through one port, with a key and a model name the agent can read."""
        if self.hit in ("per_call", "per_run"):
            return Cap()
        if self.hit == "login":
            return Login()
        if self.hit:
            return Quota(tomorrow())
        if self.refused_until is not None:
            return Quota(self.refused_until)
        if self.gone:
            section = self.settings.section
            return Gone(section, self.role, self.model, self.settings.base_url,
                        f"In the Kernel config, name a model the endpoint offers in {asked_for(self.settings, self.role)[1]}, "
                        f"or change {section}.base_url")
        return Unavailable() if self.unserved else None

    def not_served(self, out: CallOutcome) -> CallOutcome:
        """out, a failed call, with ended_by's Unavailable as its stop: what the service did, then the program's words."""
        times = f"{self.unserved} times in a row" if self.unserved > 1 else "once, and the program gave up"
        return dataclasses.replace(out, stop=Unavailable(), output=f"Its endpoint {self.unserved_last} {times}. {out.output}",
                                   fix=f"If it keeps happening, check {endpoint_settings(self.settings.section)}.")

    def turned_away(self, out: CallOutcome) -> CallOutcome:
        """out, a failed call. When the service refused the program's last request for a quota and the program gave up by itself, the work
        is not at fault: the call waits as for a quota, and the program's own words say what it is. Antigravity does so at a limit on the
        spending, whose answer SIA cannot tell from that of a minute's quota."""
        return dataclasses.replace(out, stop=Quota(self.again_at), fix="") if self.quota_last else out

    # ---- the socket side

    def start(self, path: Path) -> None:
        if len(str(path).encode()) > SOCKET_PATH_MAX:
            raise ConfigError(f"The model gateway cannot start: the path {path} is too long (at most {SOCKET_PATH_MAX} bytes). "
                              "Move the SIA home folder higher up.")
        self.server = _GatewayServer(str(path), _GatewayRequest)
        os.chmod(path, 0o600)
        self.server.gateway = self
        threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()

    def stop(self) -> None:
        """Stop passing requests on, and wait until the ones in flight are booked."""
        self.closed = True
        if self.server is not None:  # none when the Kernel itself asks (calls.ask)
            self.server.shutdown()
            self.server.server_close()
        for sock in list(self._socks):
            with contextlib.suppress(OSError):
                socket.socket.shutdown(sock, socket.SHUT_RDWR)  # ssl's own would have the reader fail in another way
        with self._idle:
            self._idle.wait_for(lambda: self._busy == 0, STOP_WAIT_SECONDS)

    def models(self, seconds: float) -> Listed:
        """The models that the service says it has, in about so many seconds, for SIA's own question: a program's never comes here. No
        tokens are used."""
        until, said = time.monotonic() + seconds, bytearray()
        try:
            status, _, chunks = self.upstream(self.wire.listing, {**self.wire.headers(self.key), "Accept": "application/json",
                                                                  "Accept-Encoding": "identity", "User-Agent": "sia"}, None, "GET", seconds)
        except Exception as e:  # noqa: BLE001 - as in handle: no address can have some host names (UnicodeError)
            return Listed(lost="" if type(e) is TimeoutError else type(e).__name__)
        try:
            with contextlib.closing(chunks):
                for chunk in chunks:
                    said += chunk
                    if len(said) > LIST_MAX or time.monotonic() > until:
                        return Listed()
        except (OSError, http.client.HTTPException):
            return Listed()
        if status == 200:
            return Listed(tuple(self.wire.listed(_json_object(bytes(said)))))
        return Listed(refused=status, said=answered(self.wire, status, bytes(said)).error) if self.wire.key_refused(status, bytes(said)) else Listed()

    def upstream(self, path: str, headers: dict, body: bytes | None, method: str = "POST",
                 seconds: float = UPSTREAM_TIMEOUT_SECONDS) -> tuple[int, dict, Iterator[bytes]]:
        """Connect to the real gateway: HTTPS, certificate checked, no redirect followed. Through a proxy only for settings that
        say so (by_proxy), and then inside a tunnel: the proxy learns the service's name, and neither the key nor the talk."""
        u = _base_url(self.settings.base_url, f"{self.settings.section}.base_url")
        there, proxy = (u.hostname, u.port or 443), launcher.network().proxy if self.settings.by_proxy else None
        conn = http.client.HTTPSConnection(*((proxy.host, proxy.port) if proxy else there), timeout=seconds,
                                           context=ssl.create_default_context())
        if proxy:
            conn.set_tunnel(*there)
        sock = None
        try:
            try:
                conn.connect()
            except OSError as e:
                if proxy and isinstance(e, (ConnectionRefusedError, socket.gaierror)):
                    raise NoProxy from e
                if str(e).startswith("Tunnel connection failed"):
                    raise ProxyRefused from e
                if isinstance(e, TimeoutError):
                    raise NeverThere from e
                raise
            sock = egress.watched(conn.sock)  # conn forgets it when the service says it will close after its answer
            self._socks.add(sock)
            if self.closed:
                raise OSError("closed")
            conn.request(method, u.path.rstrip("/") + path, body, headers)
            r = conn.getresponse()
        except BaseException:
            self._socks.discard(sock)
            conn.close()
            raise

        def chunks() -> Iterator[bytes]:
            try:
                while not self.closed and (data := r.read1(65536)):  # what already arrived is still there after a stop
                    yield data
                if r.length:  # read1 says nothing about an answer that ends before its length
                    raise http.client.IncompleteRead(b"", r.length)
            finally:
                self._socks.discard(sock)
                r.close()
                conn.close()
        return r.status, dict(r.getheaders()), chunks()

    def serving(self, n: int) -> None:
        with self._idle:
            self._busy += n
            self._idle.notify_all()


def _possible(reported: dict | None, asked: int, answered: int, unseen: int) -> dict | None:
    """The usage a service reported, and no more than one request of asked bytes, answered in answered bytes, can have
    used: a token is a byte or more, and unseen is what may be in neither."""
    if reported is None:
        return None
    cached = min(reported["cache_read"], asked + unseen)
    out = min(reported["output"], answered + unseen)
    return {**reported, "cache_read": cached, "input": min(reported["input"], asked + unseen - cached), "output": out,
            "reasoning": min(reported["reasoning"], out)}


def _estimate(asked: int, answered: int) -> dict:
    """With no usage reported: estimate it as the bytes divided by 3, counting more rather than less."""
    return {"input": -(-asked // 3), "cache_read": 0, "cache_write": 0, "output": -(-answered // 3), "reasoning": 0}


class _GatewayServer(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
    daemon_threads = True
    block_on_close = False
    request_queue_size = 64
    gateway: Gateway

    def handle_error(self, request, client_address) -> None:  # write no stack trace to the Kernel's output
        pass


class _GatewayRequest(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    timeout = UPSTREAM_TIMEOUT_SECONDS

    def log_message(self, *args) -> None:
        pass

    def _go(self) -> None:
        self.close_connection = True
        gw = self.server.gateway
        gw.serving(1)
        try:
            reply = self._answer(gw)
            try:
                self.send_response_only(reply.status)
                self.send_header("Content-Type", reply.kind)
                self.send_header("Connection", "close")
                # In pieces, whose end is marked: some programs take an answer that breaks off for a whole one otherwise.
                self.send_header("Transfer-Encoding", "chunked")
                self.end_headers()
                for chunk in filter(None, reply.chunks):
                    self.wfile.write(b"%x\r\n%b\r\n" % (len(chunk), chunk))
                self.wfile.write(b"0\r\n\r\n")
            finally:
                reply.done()
        except (OSError, http.client.HTTPException):
            pass
        finally:
            gw.serving(-1)

    def _answer(self, gw: Gateway) -> Reply:
        if sum(len(k) + len(v) for k, v in self.headers.items()) > MAX_HEADERS:
            return gw.refuse(431, "Request headers too large")
        length = self.headers.get("Content-Length", "0" if self.command != "POST" else "")
        if "Transfer-Encoding" in self.headers or not re.fullmatch(r"[0-9]{1,9}", length):
            return gw.refuse(411, "The request must give Content-Length")
        if int(length) > MAX_BODY:
            return gw.refuse(413, "Request too large")
        body = self.rfile.read(int(length))
        if len(body) != int(length):
            raise OSError("short")
        return gw.handle(self.command, self.path, body, gw.upstream)

    do_POST = do_GET = do_HEAD = do_PUT = do_PATCH = do_DELETE = do_OPTIONS = _go


class FakeOpenCodeAdapter(FakeAdapter):
    """Fake OpenCode: the same fake agent, printing OpenCode's format."""
    name = "fake-opencode"

    def launch(self, inst: launcher.Instance, prompt: str, max_budget_usd: Decimal,
               resume: str | None = None) -> launcher.Launch:
        argv = [*self.fake_argv(inst, codex_prompt(prompt, bool(resume), OPENCODE_PREAMBLE), max_budget_usd, resume),
                "--format", "opencode"]
        return opencode_launch(inst, argv, resume, relay=False)

    def outcome(self, inst: launcher.Instance, stdout: str, exit_code: int, stderr: str = "") -> CallOutcome:
        return opencode_outcome(stdout, exit_code)


# The other program that stands in when one's quota is used up. OpenCode has no stand-in.
OTHER = {"claude-code": "codex", "codex": "claude-code", "fake": "fake-codex", "fake-codex": "fake"}
ROLES = ("implementer", "reviewer")


class Team:
    """Gives each role an agent program, per slot (#95).

    How the Kernel config's agent is written:
    - the old form {"adapter": "claude-code"} (or "codex", or "fake" for tests): every slot and every role uses it;
    - {"slots": [{"implementer": "claude-code", "reviewer": "codex"}, ...]}: the pair each slot uses, taken in turn
      when there are fewer slots than parallel Runs; a slot that also says "agency": "<project name>" serves only
      that project (kernel/seats.py, ADR-0027). Tests write the fake programs "fake" / "fake-codex" here, with their
      behaviors in "behaviors".
    A Run fixes its slot and pair of programs when it starts (the Run state's slot and programs) and keeps them when
    resumed."""

    def __init__(self, slots: list[dict], adapters: dict[str, Adapter]) -> None:
        self.slots, self.adapters = slots, adapters

    @classmethod
    def single(cls, adapter: Adapter) -> "Team":
        """Every role uses this one adapter (where code calls the Kernel with an adapter directly, such as tests)."""
        return cls([{r: adapter.name for r in ROLES}], {adapter.name: adapter})

    @property
    def name(self) -> str:
        return "+".join(sorted(self.adapters))

    @property
    def programs(self) -> set[str]:
        return set(self.adapters)

    # ---- who gets the seats (kernel/seats.py): unused when no slot names an agency

    @property
    def assigned(self) -> bool:
        return any("agency" in s for s in self.slots)

    @property
    def agencies(self) -> list[str]:
        """The Agencies that got seats, SIA first."""
        from kernel import seats
        return sorted({s.get("agency", seats.SIA) for s in self.slots}, key=lambda x: (x != seats.SIA, x))

    def slots_of(self, agency: str) -> list[int]:
        """The slots this Agency uses; the shared pool when it got none."""
        from kernel import seats
        mine = [i for i, s in enumerate(self.slots) if s.get("agency", seats.SIA) == agency]
        return mine or [i for i, s in enumerate(self.slots) if s.get("agency", seats.SIA) == seats.SIA]

    def first(self, places: int) -> set[str]:
        """The programs that new work takes before any other: those of as many slots as there are places, in the order they stand. One
        behind them gets new work only while they can do none (assign). With slots for Agencies there is none behind (seats.check)."""
        return {s[r] for s in self.slots[:places] for r in ROLES}

    def programs_at(self, i: int) -> dict[str, str]:
        return {r: self.slots[i % len(self.slots)][r] for r in ROLES}

    def free(self, busy) -> list[int]:
        """The slots that no Run at work holds. A new Run may take any of them: there can be more than places, and a number
        past the last slot starts over at the first."""
        return [i for i in range(len(busy) + len(self.slots) + 1) if i not in busy]

    def works(self, i: int, held, spent) -> bool:
        """Whether slot i can take a new Run. held: the programs that the dispatch gates hold back (ADR-0021). For one in
        spent, whose quota is used up or whose login does not work, the other program that the slot names stands in."""
        pair = set(self.programs_at(i).values())
        return all(p not in held or (p in spent and OTHER.get(p) in pair.difference(held)) for p in pair)

    def assign(self, a: dict, busy: set[int], exhausted: set[str]) -> list[str]:
        """Fix a new Run's slot and programs: the first slot that no running Run holds and whose programs the dispatch
        gate does not block (exhausted, ADR-0021); else the first that works with one of its two. When none does (the Run
        started outside the dispatcher): the first free slot, with the blocked program swapped for the other one (unchanged
        when that one is blocked too; the call will stop). Returns the swap notes in plain words; an empty list for none."""
        free = self.free(busy)
        if self.assigned:  # no seat from the dispatcher (`sia run`): only its Agency's too; all taken: as before
            from kernel import seats
            free = [i for i in self.slots_of(seats.agency_of(a)) if i not in busy] or free
        open_ = [i for i in free if not any(self.slots[i % len(self.slots)][r] in exhausted for r in ROLES)]
        index = (open_ or [i for i in free if self.works(i, exhausted, exhausted)] or free)[0]
        pair = self.programs_at(index)
        notes = []
        for role in ROLES:
            program = pair[role]
            other = OTHER.get(program)
            if program in exhausted and other in self.adapters and other not in exhausted:
                pair[role] = other
                notes.append(f"{supply.program(program).plain}, set for {_station(role)}, is paused from new work; this Run uses "
                             f"{supply.program(other).plain} there instead")
        a.update(slot=index, programs=pair)
        return notes

    def adapter_for(self, a: dict, role: str) -> Adapter:
        program = (a.get("programs") or {}).get(role) or self.slots[0][role]  # an old Run has no programs
        if program not in self.adapters:
            raise ConfigError(f"This Run uses {supply.program(program).plain} for {_station(role)}, but the Kernel config no "
                              "longer has it. Add it back under agent, or abandon this Run.")
        return self.adapters[program]


def _station(role: str) -> str:
    return "Implement" if role == "implementer" else "Review"


def _adapter(kind, behaviors: dict, sections: dict) -> Adapter:
    if kind == "claude-code":
        return ClaudeCodeAdapter()
    if kind == "codex":
        return CodexAdapter()
    if kind == "fake":
        return FakeAdapter(behaviors)
    if kind == "fake-codex":
        return FakeCodexAdapter(behaviors)
    if kind == "opencode":
        return OpenCodeAdapter(opencode_settings(sections.get("opencode")))
    if kind == "fake-opencode":
        return FakeOpenCodeAdapter(behaviors)
    if kind == "mcode":
        return McodeAdapter(mcode_settings(sections.get("mcode")))
    if kind == "cursor":
        return CursorAdapter(cursor_settings(sections.get("cursor")))
    if kind == "antigravity":
        return AntigravityAdapter(antigravity_settings(sections.get("antigravity")))
    known, fakes = ([f'"{p.name}"' for p in supply.PROGRAMS.values() if p.fake == fake] for fake in (False, True))
    raise ConfigError(f"SIA did not start: the Kernel config names a program under agent, {kind!r}, that it does not know "
                      f"(only {', '.join(known)}, or for tests {', '.join(fakes)}).")


def slots_of(agent) -> list[dict]:
    """The slots that the Kernel config's agent names, each with a program for both roles (Team); ConfigError when it is written wrong."""
    if not isinstance(agent, dict) or "slots" not in agent:
        name = agent.get("adapter") if isinstance(agent, dict) else None
        return [dict.fromkeys(ROLES, name if name is None else str(name))]  # _adapter says that it knows none of that name
    slots = agent["slots"]
    if not isinstance(slots, list) or not slots or not all(
            isinstance(x, dict) and all(isinstance(x.get(r), str) for r in ROLES)
            and ("agency" not in x or (isinstance(x["agency"], str) and x["agency"])) for x in slots):
        raise ConfigError("SIA did not start: the Kernel config's agent.slots must be a list of slots, each naming the program "
                          "for Implement (implementer) and for Review (reviewer), for example [{\"implementer\": \"claude-code\", \"reviewer\": \"codex\"}].")
    return slots


def from_config(agent) -> Team:
    slots = slots_of(agent)
    agent = agent if isinstance(agent, dict) else {}
    behaviors, adapters = agent.get("behaviors") or {}, {}
    for slot in slots:
        for role in ROLES:
            if slot[role] not in adapters:
                adapters[slot[role]] = _adapter(slot[role], behaviors, agent)
    return Team(slots, adapters)
