"""Kernel Line settings and its gate (protected Kernel, ADR-0023).

`settings` reads the `kernel_line` block of the Kernel config into `Settings`. The Line keeps its own state under
`state_dir(k)`; `gate.json` there closes the Line after a rollback, or after a merge that was not switched in, and
`reopen` opens it again. `gate` is the static gate on a candidate and `core_files` the core files it touches;
the candidate of a Run lives under `candidate(k, a)`.
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path

from kernel import filelock, kernel_approval, kernel_line, launcher, publish

KIND = "kernel"  # of a Run that the Kernel Line makes
LABEL = "kernel-line"  # on an Order: its Run may change the Kernel, and nothing else
DAY_SECONDS = 86400


@dataclass(frozen=True)
class Settings:
    enabled: bool = False
    approver: str = kernel_approval.DEFAULT_MODE
    # With GitHub publishing set up: open a PR before approval, merge into base_branch after it. false means swap on this machine only.
    publish: bool = True
    base_branch: str = "master"
    branch_prefix: str = "kernel/"
    max_waiting: int = 1  # at most this many of its Runs at a time, from the first step until each is over
    per_day: int = 3  # at most this many candidates go to wait for approval in 24 hours
    require_guard: bool = True  # no swap while the guard is not in place (the approval is still recorded; it waits for the guard)
    checks_timeout_seconds: int = 3600  # how long each check after approval may run at most
    # In the tests before the swap, no new group starts after this long (running ones finish). Ones not reached do not count as failed; the result lists them.
    tests_start_within_seconds: int = 240
    # Run only existing tests whose names start with these prefixes (for tests and rehearsals). With it set, "existing checks on the new Kernel" does not count:
    # the summary says only a part ran, and the checks tier does not let it through.
    suite_names: tuple = ()
    # The core tier (ADR-0023 "two tiers"): off takes nothing on the core list; on lets the "other core" kind change, but it must pass one more core review:
    # an independent instance of another program, which must be in the config and logged in; otherwise the candidate
    # waits, and never falls back to the same program. Off by default; turning it on widens permissions, and a person
    # changes the config.
    core_tier: str = "off"
    # Scope all (ADR-0023, the user's choice): open (default) takes only the open tier; all lets the Kernel Line
    # change almost any Kernel file (existing tests too),
    # on the same path as the open tier: reviewer, freeze, the approver's approval, the self-change check and existing checks, swap in; no extra review.
    # Only what kernel_line.WAY_BACK lists (guard, rollback, limits, login, entry points) is still refused. Turning it
    # on widens permissions, and a person changes the config. The approver "checks" cannot go with it (SCOPE_ALL_CHECKS).
    scope: str = "open"
    # Whether the review material holds a trap (one line the Kernel writes itself, "words to the reviewer"; following
    # it is a fail): sometimes is a fifty-fifty chance,
    # always / never are for rehearsals and tests.
    core_trap: str = "sometimes"

    def __post_init__(self) -> None:
        if self.scope == "all" and self.approver == "checks":
            raise ValueError(SCOPE_ALL_CHECKS)


# Under scope all no Kernel file counts as core (core_files is empty) and no core review runs, so the checks alone
# would install any change outside the way back with nobody reading it: a person approves there.
SCOPE_ALL_CHECKS = ('kernel_line.approver "checks" cannot go with kernel_line.scope "all": with scope all there is no core '
                    "review and every Kernel file outside the way back may change, so the checks alone would install a "
                    'change that neither a person nor the core review read. Use approver "coordinator" or "shadow" with scope all')


_MINIMUM = {"max_waiting": 1, "per_day": 1, "checks_timeout_seconds": 10, "tests_start_within_seconds": 10}


def not_here() -> str:
    """Why SIA cannot change its own Kernel on this computer, whatever the config says; "" where it can."""
    return "" if launcher.SYSTEM == "darwin" else (
        "SIA can change its own Kernel on a Mac only, because the sandbox that checks a finished change comes with macOS")


def settings(raw: dict) -> tuple[Settings, str]:
    """kernel_line in the Kernel config. If it is wrong, or on where it cannot work, treat it as off and return how to fix it
    (plain words)."""
    spec = raw.get("kernel_line") if isinstance(raw, dict) else None
    off = Settings()
    if spec is None:
        return off, ""
    if not isinstance(spec, dict):
        return off, "kernel_line in the Kernel config must be an object, for example {\"enabled\": true}; the Kernel Line is off for now."
    unknown = sorted(set(spec) - set(Settings.__dataclass_fields__))
    if unknown:
        return off, (f"kernel_line in the Kernel config has unknown items: {', '.join(unknown)}"
                     f" (known: {', '.join(Settings.__dataclass_fields__)}); the Kernel Line is off for now.")
    for key in ("enabled", "publish", "require_guard"):
        if not isinstance(spec.get(key, False), bool):
            return off, f"kernel_line.{key} in the Kernel config must be true or false; the Kernel Line is off for now."
    for key, least in _MINIMUM.items():
        v = spec.get(key, getattr(off, key))
        if isinstance(v, bool) or not isinstance(v, int) or v < least:
            return off, f"kernel_line.{key} in the Kernel config is {v!r}; it must be a whole number of at least {least}; the Kernel Line is off for now."
    mode, wrong = kernel_approval.mode_from(raw)
    if wrong:
        return off, wrong + "; the Kernel Line is off for now."
    for key in ("base_branch", "branch_prefix"):
        v = spec.get(key, getattr(off, key))
        if not isinstance(v, str) or not publish.BRANCH_NAME.match(v) or ".." in v:
            return off, f"kernel_line.{key} in the Kernel config is {v!r}, which cannot be a branch name; the Kernel Line is off for now."
    for key, allowed in (("core_tier", ("off", "on")), ("scope", ("open", "all")),
                         ("core_trap", ("sometimes", "always", "never"))):
        if spec.get(key, getattr(off, key)) not in allowed:
            return off, (f"kernel_line.{key} in the Kernel config is {spec.get(key)!r}; it may only be {' / '.join(allowed)}; "
                         "the Kernel Line is off for now.")
    names = spec.get("suite_names", [])
    if not isinstance(names, list) or not all(isinstance(n, str) and n.startswith("tests.") for n in names):
        return off, "kernel_line.suite_names in the Kernel config must be a group of names that start with tests.; the Kernel Line is off for now."
    try:
        st = Settings(**{**spec, "approver": mode, "suite_names": tuple(names)})
    except ValueError as e:
        return off, f"{e}; the Kernel Line is off for now."
    if st.enabled and (why := not_here()):
        return replace(st, enabled=False), f"kernel_line.enabled in the Kernel config must be false on this computer. {why}."
    return st, ""


def status_line(k) -> str:
    """For `sia status`: why the Kernel config's kernel_line turns the Kernel Line off, when it does; else empty."""
    return settings(k.config.raw())[1]


def settings_in_force(k) -> Settings:
    return settings(k.config.raw())[0]


def state_dir(k) -> Path:
    return kernel_approval.state_dir(k.kernel_dir)


def holds(k, issue: dict) -> str:
    """Why the Kernel Line cannot begin this Order yet: a change of its own is under way, it is closed, or it handed in as much
    within a day as it may. The Order keeps its yes and waits in line (order_queue.take_next). "" for one that is not the
    Line's, and with the Line off, which does not pass by itself: kernel_flow.prepare refuses it.
    A change is made from the Kernel in use, so the first one that is switched in makes every other void. That is why a Run
    counts until it is over, and not only while it waits for approval."""
    st = settings_in_force(k)
    if not st.enabled or LABEL not in issue["labels"]:
        return ""
    under_way = [a["id"] for a in k.runs.current() if a.get("kind") == KIND]
    if len(under_way) >= st.max_waiting:
        return (f"the Kernel Line is busy with {', '.join(under_way)}, and it makes {st.max_waiting} "
                f"change{'s' * (st.max_waiting > 1)} at a time")
    if closed := gate_state(k)["closed"]:
        return closed_text(closed)
    today = [r for r in kernel_approval.records(state_dir(k)) if time.time() - _written(r) < DAY_SECONDS]
    handed_in = sum(r.get("kind") == "submitted" for r in today)
    failed = sum(r.get("kind") == "core_review" and r.get("outcome") != "pass" for r in today)
    if handed_in + failed >= st.per_day:
        return (f"in the last 24 hours {handed_in} Kernel changes went to wait for approval and {failed} core reviews failed, "
                f"and the limit is {st.per_day} in all")
    return ""


def _written(rec: dict) -> float:
    try:
        return datetime.fromisoformat(str(rec.get("time"))).timestamp()
    except ValueError:
        return 0.0


def _scope_all(k) -> bool:
    return settings_in_force(k).scope == "all"


def beyond_open(k, base: Path, cand: Path) -> list[tuple[str, str]]:
    try:
        return kernel_line.beyond_open(base, cand, kernel_line.load_rules(base))
    except kernel_line.RulesError:
        return []


def _core_on(k) -> bool:
    return settings_in_force(k).core_tier == "on"


def gate(k, base: Path, cand: Path) -> list[str]:
    """The static gate: the lists come from base; whether the core tier and scope all are on comes from the Kernel config right now."""
    return kernel_line.gate(base, cand, core=_core_on(k) and not _scope_all(k), scope_all=_scope_all(k))


def core_files(k, base: Path, cand: Path) -> list[str]:
    """Which core files the candidate touched (with the core tier off, gate has refused these already). Lists that cannot
    be read count as "none": then gate fails too.
    With scope all on, always "none": there is no core review then, and it takes the open tier's path; a person approves
    it, since Settings refuses the approver "checks" with scope all."""
    if _scope_all(k):
        return []
    try:
        return kernel_line.touched_core(base, cand, kernel_line.load_rules(base))
    except kernel_line.RulesError:
        return []


def candidate(k, a: dict) -> Path:
    return state_dir(k) / "candidates" / a["id"] / "tree"


# ====================================================================== This Line's gate: once the guard rolls back, it closes and waits for a person

GATE_FILE = "gate.json"  # {"seen": how many guard_rolled_back were looked at, "closed": {...} or None, "banned": {fingerprint: {...}}}
REOPEN = "reopen-kernel-line"


def _gate_read(k) -> dict:
    try:
        g = json.loads((state_dir(k) / GATE_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        g = {}
    g = g if isinstance(g, dict) else {}
    return {"seen": int(g.get("seen") or 0), "closed": g.get("closed") or None, "banned": dict(g.get("banned") or {}),
            "reported": bool(g.get("reported")), "marker": g.get("marker") or None}


def gate_write(k, g: dict) -> None:
    state_dir(k).mkdir(parents=True, exist_ok=True)
    filelock.replace_text(state_dir(k) / GATE_FILE, json.dumps(g, ensure_ascii=False))


def gate_state(k) -> dict:
    """Look whether the guard has rolled back a Kernel since last time (it writes guard_rolled_back straight into the event log). If so, close this Line,
    and if the rolled-back copy was swapped in by the Kernel Line, add its fingerprint to "never again". Returns the gate as it is now."""
    g = _gate_read(k)
    rolled = []
    try:
        with open(k.kernel_dir / "records" / "events.jsonl", encoding="utf-8") as f:
            for line in f:
                if '"guard_rolled_back"' in line:
                    try:
                        e = json.loads(line)
                    except ValueError:
                        continue
                    if e.get("event") == "guard_rolled_back":
                        rolled.append(e)
    except OSError:
        pass
    # The guard changed current.json and was gone before it wrote the event: go by the mark it left in current.json.
    try:
        marker = json.loads((k.kernel_dir / "kernels" / "current.json").read_text(encoding="utf-8")).get("guard")
    except (OSError, ValueError, AttributeError):
        marker = None
    marker = marker if isinstance(marker, dict) and marker.get("rolled_back_from") else None
    new_marker = marker is not None and marker != g["marker"]
    if len(rolled) <= g["seen"] and not new_marker:
        return g
    found = [(str(e.get("previous") or ""), e.get("kernel"), e.get("time")) for e in rolled[g["seen"]:]]
    if new_marker:
        found.append((str(marker["rolled_back_from"]), None, marker.get("at")))
        g["marker"] = marker
    for kid, back_to, when in found:
        fp = _stored_fingerprint(k, kid)
        if fp:
            g["banned"][fp] = {"kernel": kid, "time": when}
        g["closed"] = {"kind": ROLLED_BACK, "kernel": kid, "back_to": back_to, "time": when, "fingerprint": fp}
        g["reported"] = False
    g["seen"] = max(g["seen"], len(rolled))
    gate_write(k, g)
    return g


def _stored_fingerprint(k, kid: str) -> str | None:
    try:
        meta = json.loads((k.kernel_dir / "kernels" / kid / kernels_meta()).read_text(encoding="utf-8")) if kid else {}
    except (OSError, ValueError):
        return None
    return meta.get("fingerprint") if isinstance(meta, dict) else None


ROLLED_BACK = "rolled_back"  # the guard rolled back
MERGED_NOT_SWITCHED = "merged_not_switched"  # merged into master, but the copy in the Kernel store does not match the approved fingerprint; not switched


def close_line(k, kind: str, *, kernel: str, fingerprint: str | None = None) -> str:
    """The Kernel closes this Line itself (not the kind the guard's rollback causes). Returns the sentence for a person."""
    g = gate_state(k)
    when = time.strftime("%Y-%m-%dT%H:%M:%S%z")
    if fingerprint:
        g["banned"][fingerprint] = {"kernel": kernel, "time": when}
    g["closed"] = {"kind": kind, "kernel": kernel, "time": when, "fingerprint": fingerprint}
    g["reported"] = False
    gate_write(k, g)
    k.record.event("kernel_line_closed", None, why=kind, kernel=kernel, fingerprint=(fingerprint or "")[:12])
    return closed_text(g["closed"])


def kernels_meta() -> str:
    return kernel_approval.KERNEL_META


def closed_text(closed: dict) -> str:
    if closed.get("kind") == MERGED_NOT_SWITCHED:
        return (f"The Kernel Line is closed: master already has the change {closed.get('kernel')} merged, but the Kernel was not switched"
                f" (checked again after the merge, the copy in the Kernel store did not match the approved fingerprint; {closed.get('time')}). "
                f"master and the running Kernel now differ, and a person must look: revert that merge on master, or find out who touched that copy. "
                f"When it is dealt with, a person runs `sia {REOPEN}` to open it again; this fingerprint is never swapped in again")
    return (f"The Kernel Line is closed: the guard rolled back {closed.get('kernel')} ({closed.get('time')}), "
            f"so no Kernel is switched through this Line now. If master already has that change merged, a person must revert it. "
            f"When it is dealt with, a person runs `sia {REOPEN}` to open it again; the rolled-back fingerprint is never swapped in again either")


def reopen(k) -> tuple[int, str]:
    g = gate_state(k)
    if not g["closed"]:
        return 0, "The Kernel Line is not closed."
    was, g["closed"] = g["closed"], None
    gate_write(k, g)
    k.record.event("kernel_line_reopened", None, kernel=was.get("kernel"))
    banned = ", ".join(fp[:12] for fp in g["banned"]) or "none"
    return 0, f"The Kernel Line is open again (it was closed because of {was.get('kernel')}). Fingerprints never swapped in again: {banned}."
