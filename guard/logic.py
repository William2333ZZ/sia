"""The guard's judgment (ADR-0023 point 6). Pure functions: no file reads, no process actions; those are in __main__.py.

The guard belongs to no Kernel: it uses only the Python standard library and never imports kernel. It is installed in
<home>/kernel/guard/ and the system's scheduled job runs `tick` every minute. Only a person or a session outside SIA
installs and updates it.

It looks after four things:
- the trial period: when the current Kernel changes, the new one enters its trial period. The Runs that it started
  since the guard's last look at the Kernel before it count too;
- "the last one that passed its trial period" (good): a rollback by itself only goes back to it, never to "the one
  before";
- an infrastructure failure in the trial period (the dispatcher did not start after the switch, the heartbeat
  stopped): go back to good, restart dispatch, tell a person. The first few Runs all failing is only told to a person,
  with no rollback: whether a Run succeeds is up to the instance, which must not use the guard to throw out a new Kernel;
- with no record (first run, state file lost or broken), the running Kernel does not count as good: it goes through a
  trial period too, and a failure in that time only raises an alert;
- a stop without any Kernel code: end this home's dispatcher, supervisors and agents directly by process id.
"""

from __future__ import annotations

import re
from datetime import datetime

DEFAULTS = {
    "grace_seconds": 180,            # after the dispatcher switches to a new Kernel, not up within this long is a failure
    "heartbeat_stale_seconds": 600,  # a heartbeat not updated for this long is a failure (only with a heartbeat file)
    "fail_runs": 3,                  # the first Runs that end in the trial period all failed, none succeeded: alert (no rollback)
    "pass_runs": 5,                  # this many succeeded Runs pass the trial period
    "pass_seconds": 24 * 3600,       # or this long, with at least one success
    "max_tick_gap_seconds": 300,     # the guard's two checks this far apart (machine slept or restarted): no "failure" judged this time
}

ENDED_OK, ENDED_BAD = "succeeded", "failed"


def new_state() -> dict:
    return {"seen": None, "good": None, "probation": None, "tripped": None, "last_tick": None, "last_number": None, "stopped_alerted": False}


def _number(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def well_formed(state) -> bool:
    """Whether what was read from the state file looks like a state. If not (broken by hand, half written, written by
    another program), the shell treats it as "cannot be read": move it aside, alert, start over with a trial period.
    It must not crash every minute with no one knowing."""
    if not isinstance(state, dict):
        return False
    name = lambda v: v is None or isinstance(v, str)  # noqa: E731
    if not (name(state.get("seen")) and name(state.get("good"))):
        return False
    if not (state.get("last_tick") is None or _number(state["last_tick"])):
        return False
    if not (state.get("last_number") is None or type(state["last_number"]) is int):
        return False
    if not (state.get("tripped") is None or isinstance(state["tripped"], dict)):
        return False
    p = state.get("probation")
    if p is None:
        return True
    return (isinstance(p, dict) and isinstance(p.get("kernel"), str) and name(p.get("fallback"))
            and _number(p.get("since")) and isinstance(p.get("after"), int) and not isinstance(p.get("after"), bool))


def _log(text: str) -> dict:
    return {"do": "log", "text": text}


def tick(state: dict, obs: dict, now: float, cfg: dict = DEFAULTS) -> tuple[dict, list[dict]]:
    """Look once. Returns (the new state, the actions to take). Take them in order:
    log / rollback (from, to, why) / restart_dispatcher (kernel) / alert (text).

    obs: current (the current Kernel's id; None without a Kernel store), stored (what the store holds),
    dispatcher_alive, reexec_pending_age (seconds since the dispatcher switched to the current Kernel without reporting
    in; else None), heartbeat_age (how long the heartbeat file has not been updated; None without one), stopped (whether
    the "stopped" mark is there), began_after_stop (whether the dispatcher began after that mark was left; one that did not
    is still on its way out), runs (number, kernel, status, phase)."""
    state = {**new_state(), **state}
    gap = now - state["last_tick"] if isinstance(state.get("last_tick"), (int, float)) else None
    state["last_tick"] = now
    slept = gap is not None and gap > cfg["max_tick_gap_seconds"]
    current = obs.get("current")
    if not current:
        return state, []
    before, last_number = state["last_number"], max((r["number"] for r in obs["runs"]), default=0)
    if current == state["seen"] or not obs.get("stopped"):  # a switch under the mark is noticed once the mark is lifted
        state["last_number"] = last_number
    if obs.get("stopped"):
        # A person stopped SIA. While the "stopped" mark is there, nothing is judged and nothing started. Only a person's
        # command lifts the mark (guard resume), never the guard itself; if dispatch runs again, say once that no one is
        # guarding now.
        if state.get("probation"):
            state["probation"] = {**state["probation"], "stale_ticks": 0}
        if obs["dispatcher_alive"] and obs.get("began_after_stop") and not state.get("stopped_alerted"):
            state["stopped_alerted"] = True
            return state, [{"do": "alert", "text": (
                "The dispatcher is running again, but the \"stopped\" mark of the last stop is still there: the guard "
                "watches nothing now and rolls nothing back if something goes wrong. To resume guarding, a person runs "
                "`python3 <home>/kernel/guard resume --home <home>`.")}]
        return state, []
    state["stopped_alerted"] = False
    actions: list[dict] = []
    if state["good"] is None and state["probation"] is None:
        # No record (first run, or the state file is lost or broken): do not quietly take the running Kernel as good.
        # It goes through a trial period too; with nothing to go back to meanwhile, a failure only raises an alert.
        state.update(seen=current, probation={"kernel": current, "fallback": None, "since": now, "after": last_number})
        return state, [{"do": "alert", "text": (
            f"The guard has no \"last good\" Kernel on record (first run, or its state file is lost or broken). The running {current} "
            f"is on trial: it is recorded as good only after {cfg['pass_runs']} succeeded Runs. Until then a failure only raises an alert, "
            "with nothing to roll back to by itself.")}]
    if current != state["seen"]:
        state["seen"] = current
        if current == state["good"]:
            state["probation"] = None
            return state, [_log(f"The current Kernel is {current} again (the last good one); the trial period ends")]
        # The Runs since the last look belong to the trial, if this Kernel started them (mine)
        state["probation"] = {"kernel": current, "fallback": state["good"], "since": now, "after": last_number if before is None else before}
        actions.append(_log(f"Swapped in {current}; its trial period starts. On a failure it goes back to {state['good']}"))
    if not state["probation"] or state["probation"]["kernel"] != current:
        return state, actions
    p = state["probation"] = dict(state["probation"])  # the caller's copy is left as it is
    mine = [r for r in obs["runs"] if r.get("kernel") == current and r["number"] > p["after"]]
    ok = sum(1 for r in mine if r["status"] == ENDED_OK and r.get("phase") == "done")
    bad = sum(1 for r in mine if r["status"] == ENDED_BAD)
    if ok == 0 and bad >= cfg["fail_runs"] and not p.get("runs_alerted"):
        # Whether a Run succeeds is up to the instance and is no evidence that "the Kernel is broken" for a rollback: tell a person once.
        p["runs_alerted"] = True
        actions.append({"do": "alert", "text": (
            f"The first {bad} Runs that Kernel {current} started in its trial period all failed, none succeeded. The guard did not "
            "roll it back (a failed Run is not always the Kernel's fault, and an instance can fail on purpose). A person "
            "takes a look; to go back, use `sia switch-kernel --good`.")})
    if (not obs["dispatcher_alive"] and obs.get("reexec_pending_age") is None and obs.get("heartbeat_age") is None
            and now - p["since"] >= cfg["grace_seconds"] and not p.get("idle_alerted")):
        p["idle_alerted"] = True
        actions.append({"do": "alert", "text": (
            f"Kernel {current} is in its trial period, but the dispatcher is not running and there is no heartbeat file: the "
            "guard cannot tell whether it is good and will not roll it back. It can tell only after `sia serve` starts.")})
    beat = obs.get("heartbeat_age")
    stale = beat is not None and beat >= cfg["heartbeat_stale_seconds"]
    p["stale_ticks"] = 0 if (slept or not stale) else int(p.get("stale_ticks") or 0) + 1
    # The machine slept or restarted: the heartbeat is old and "no report after the switch" is long, of course. This
    # check does not count; the next one looks again.
    why = "" if slept else _trouble(obs, cfg, p["stale_ticks"])
    # Whether this check can tell if it is good: after a sleep, with an old heartbeat or before its dispatcher is up, it cannot
    judged = not slept and not stale and obs.get("reexec_pending_age") is None
    if why:
        if p.get("alerted"):
            return state, actions
        fallback = p["fallback"]
        if not fallback or fallback not in obs["stored"]:
            p["alerted"] = True
            return state, actions + [{"do": "alert", "text": (
                f"Kernel {current} failed in its trial period: {why}. But there is nothing to go back to: no \"last good\" one "
                f"is recorded, or it ({fallback}) is no longer in the Kernel store. A person handles it (`sia switch-kernel --back` "
                "or a named version).")}]
        restart = bool(obs["dispatcher_alive"] or obs.get("reexec_pending_age") is not None
                       or obs.get("heartbeat_age") is not None)
        actions.append({"do": "rollback", "from": current, "to": fallback, "why": why})
        if restart:
            actions.append({"do": "restart_dispatcher", "kernel": fallback})
        head = f"Kernel {current} failed in its trial period: {why}. The guard has pointed the current Kernel back at {fallback}"
        tail = f". Runs that {current} started were left alone. A person looks at why it broke, then decides whether to revert that merge."
        # The words are put together before acting, so there is one for each outcome: the shell picks by whether the restart happened (if_not_restarted).
        actions.append({"do": "alert",
                        "text": head + (", and restarted dispatch from it" if restart else " (dispatch was not running, so it was not started)") + tail,
                        "if_not_restarted": head + "; dispatch was **not** restarted: someone stopped everything (the \"stopped\" mark "
                                                   "is there). To resume guarding, run guard resume" + tail})
        state.update(seen=fallback, probation=None, tripped={"kernel": current, "at": now, "why": why})
        return state, actions
    elapsed = now - p["since"]
    # A check that cannot tell good from bad is not recorded as good: otherwise, after a day asleep, a Kernel whose
    # dispatcher is dead and whose heartbeat has not moved for a day could "pass its trial period" and become the one
    # to go back to on a later failure.
    if judged and (ok >= cfg["pass_runs"] or (elapsed >= cfg["pass_seconds"] and ok >= 1)):
        state.update(good=current, probation=None)
        actions.append(_log(f"{current} passed its trial period ({ok} succeeded Runs, {int(elapsed)} seconds); recorded as \"the last good one\""))
    return state, actions


def _trouble(obs: dict, cfg: dict, stale_ticks: int) -> str:
    """Only infrastructure failures count: the dispatcher not starting after the switch, or the heartbeat stopping
    (only when two checks in a row see it stale). An instance in the sandbox can fake neither."""
    pending = obs.get("reexec_pending_age")
    if pending is not None and pending >= cfg["grace_seconds"] and not obs["dispatcher_alive"]:
        return f"the dispatcher has not come up {int(pending)} seconds after switching to it"
    beat = obs.get("heartbeat_age")
    if beat is not None and beat >= cfg["heartbeat_stale_seconds"] and stale_ticks >= 2:
        return f"the dispatcher's heartbeat has not been updated for {int(beat)} seconds (" + (
            "the process is still there; it looks stuck" if obs["dispatcher_alive"] else "the process is gone") + ")"
    return ""


def _ts(text) -> float:
    try:
        return datetime.fromisoformat(str(text)).timestamp()
    except ValueError:
        return 0.0


def reexec_pending_age(events: list[dict], kernel: str, now: float) -> float | None:
    """Seconds since the dispatcher switched to kernel (dispatcher_reexec) without reporting in (serve_started). Else None."""
    last = None
    for i, e in enumerate(events):
        if e.get("event") == "dispatcher_reexec":
            last = i if e.get("kernel") == kernel else None
    if last is None or any(e.get("event") == "serve_started" for e in events[last + 1:]):
        return None
    return now - _ts(events[last].get("time"))


def parse_ps(lines: list[str]) -> list[tuple[int, str]]:
    """The output of `ps -axo pid=,command=`: [(process id, command line)]."""
    out = []
    for line in lines:
        m = re.match(r"\s*(\d+)\s+(.*)", line)
        if m:
            out.append((int(m.group(1)), m.group(2)))
    return out


def _of_home(command: str, home: str) -> bool:
    """Whether the command line holds this home (itself, or a path under it). /h does not count for /h2, nor for /backup/h."""
    return re.search(r"(?<![\w./-])" + re.escape(home) + r"(?![\w.-])", command) is not None


GUARD_COMMANDS = ("tick", "stop", "resume", "status", "install", "launchd", "systemd")


def _is_guard(command: str) -> bool:
    """Whether this is one of the guard's own processes (another check, another command). Only the start of the command
    line counts: the interpreter and its switches, then the guard's folder and a guard command. "/guard " elsewhere on
    the command line does not count: prompts are on agents' command lines, and an instance can put any text there."""
    return re.match(r"\S+(\s+-[A-Za-z]+)*\s+(-m\s+guard|\S*/guard(/__main__\.py)?)\s+(%s)(\s|$)"
                    % "|".join(GUARD_COMMANDS), command) is not None


def dispatcher_pids(rows: list[tuple[int, str]], home: str, self_pid: int) -> list[int]:
    return sorted(pid for pid, cmd in rows if pid != self_pid and not _is_guard(cmd) and _of_home(cmd, home)
                  and "bin/sia" in cmd and re.search(r"\sserve(\s|$)", cmd))


def parse_pgids(lines: list[str]) -> dict[int, int]:
    """The output of `ps -axo pid=,pgid=`: {process id: process group id}."""
    out = {}
    for line in lines:
        m = re.match(r"\s*(\d+)\s+(\d+)\s*$", line)
        if m:
            out[int(m.group(1))] = int(m.group(2))
    return out


def parse_folders(lines: list[str]) -> dict[int, str]:
    """The output of `lsof -a -d cwd -Fn`: {process id: the folder it works in}."""
    out, pid = {}, 0
    for line in lines:
        if line[:1] == "p" and line[1:].isdigit():
            pid = int(line[1:])
        elif line[:1] == "n" and pid:
            out[pid] = line[1:]
    return out


def stop_targets(attempts: list[dict], rows: list[tuple[int, str]], home: str, self_pid: int,
                 pgid_of: dict[int, int] | None = None, works_in: dict[int, str] | None = None) -> dict:
    """Whom a hard stop ends: {"pids": [...], "pgids": [...]}.

    Only processes whose command line holds this home (the dispatcher's and supervisors' do), and of an agent's also those
    that work in a folder of this home (works_in: process id -> that folder): on a Mac the agent's program takes the place
    of the one that sets up its sandbox, and its own command line need not say where it works. A process id recorded in a
    state file may belong to another program by now, so one that is neither is left alone. The guard's own processes are
    left alone.

    Agent process groups (pgid_of: process id -> process group id): if the leader is there and is this home's, the whole
    group is ended. If the leader has exited: when the group still has processes and at least one is this home's, the
    whole group is ended; if none is, it is left alone and put in unsure for a person to check (the group id was read
    from a state file and may belong to someone else by now). A leader that is there and not this home's is someone
    else's and is left alone."""
    mine = {pid for pid, cmd in rows if pid != self_pid and not _is_guard(cmd) and _of_home(cmd, home)}
    agents = mine | {pid for pid, cmd in rows if pid != self_pid and not _is_guard(cmd)
                     and ((works_in or {}).get(pid, "") + "/").startswith(home + "/")}
    pids = {pid for pid, cmd in rows if pid in mine and "bin/sia" in cmd}
    everyone = {pid for pid, _ in rows}
    pgids, unsure = set(), set()
    members: dict[int, set[int]] = {}
    for pid, g in (pgid_of or {}).items():
        members.setdefault(g, set()).add(pid)
    for a in attempts:
        if a.get("status") != "running":
            continue
        for key in ("supervisor_pid", "starter_pid"):
            if a.get(key) in mine:
                pids.add(a[key])
        g = a.get("agent_pgid")
        if g in agents:
            pgids.add(g)
        elif isinstance(g, int) and not isinstance(g, bool) and g not in everyone and members.get(g):
            (pgids if members[g] & agents else unsure).add(g)
    return {"pids": sorted(pids), "pgids": sorted(pgids - pids), "unsure": sorted(unsure - pgids)}
