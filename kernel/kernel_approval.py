"""Kernel Line approval: where it is recorded, who may approve, the three approver tiers (the protected Kernel, ADR-0023 point 5).

An approval is for the fingerprint of the candidate's tree: the tree that passed the checks and was frozen is the tree
approved. If the tree changes, the approval is void.

Approvals are recorded in <home>/kernel/state/kernel_line/ (the Kernel store: instances can neither read nor write it):
- pending/<Run>.json: a candidate waiting for approval: fingerprint, the summary the Kernel wrote, each check's result. The version flow hands it in (submit).
- approvals.jsonl: append only. Each entry says who, when, for which fingerprint, after reading which summary.

The approver is a seat that can change, set in the Kernel config as "kernel_line": {"approver": ...} (out of
instances' reach; moving up a tier widens permissions):
- coordinator (default): only a command the decision maker's agent runs on purpose approves.
      python3 -m kernel.kernel_approval approve <Run> <first 12 or more characters of the fingerprint> --home <SIA home> [--note note]
  The fingerprint must be written by hand: what is approved is the tree that was read, not "whatever is newest on this Run".
- shadow: the decision maker's agent still approves; "would the checks alone approve" is recorded beside it, to count later how often the two agree (agreement).
- checks: when every check in REQUIRED_EVIDENCE passes, that counts as approval, recorded the same way. One missing or
failed drops back to the coordinator tier and waits for a person.
  The static gate (kernel_line.gate) is one of them: a change outside the allowlist or in FROZEN is never approved by itself.
  So is "tests kept": a candidate that loses a test of the running Kernel waits for a person.
  It is refused with kernel_line.scope "all" (kernel_gate.Settings): there every Kernel file may change and only the
  Kernel Line's own checks get a core review.

The dispatcher never makes a coordinator approval itself: only this file's command line calls give_verdict (tests/test_kernel_approval.py guards it).
"""

from __future__ import annotations

import argparse
import getpass
import hashlib
import json
import os
import sys
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from kernel import filelock, kernel_line

MODES = ("coordinator", "shadow", "checks")
DEFAULT_MODE = "coordinator"
# Under the checks tier all must be True to count as approval. One missing drops back to the coordinator tier.
REQUIRED_EVIDENCE = (
    "gate",  # the static gate passed (kernel_line.gate: the path rules of the scope in force, size and visibility limits)
    "tests_kept",  # every test the running Kernel has is still collected on the candidate, not newly skipped, emptied or weakened (kernel_line.compare_tests)
    "old_tests",  # the related existing tests (kernel_line.pick_tests) on the candidate: all pass, none skipped that the old Kernel runs
    "new_tests",  # the candidate's new tests: all pass
    "canary",  # the candidate Kernel finishes one fake Run in full
    "roundtrip",  # there and back again (kernel/roundtrip_check.py)
    "guard",  # the guard is in place (guard_in_place)
)
EVIDENCE_PLAIN = {"gate": "static gate", "tests_kept": "existing tests kept", "old_tests": "old tests on the candidate",
                  "new_tests": "new tests", "canary": "the candidate finished a rehearsal", "roundtrip": "there and back again",
                  "guard": "guard in place"}
MIN_FINGERPRINT_CHARS = 12
GUARD_MAX_SILENCE_SECONDS = 300


class Refused(Exception):
    """This approval or rejection was not recorded. str() is the reason in plain words."""


@dataclass(frozen=True)
class Decision:
    approved: bool
    waiting: bool  # still waiting for the decision maker's agent (neither approved nor rejected)
    by: str | None     # coordinator / checks
    note: str


def state_dir(kernel_dir: Path) -> Path:
    return Path(kernel_dir) / "state" / "kernel_line"


def mode_from(raw: dict) -> tuple[str, str]:
    """The approver tier in the Kernel config. Unset means coordinator; a wrong value also means coordinator (the
    strictest), and returns the problem in plain words."""
    section = raw.get("kernel_line") if isinstance(raw, dict) else None
    if section is None:
        return DEFAULT_MODE, ""
    value = section.get("approver", DEFAULT_MODE) if isinstance(section, dict) else section
    if isinstance(section, dict) and isinstance(value, str) and value in MODES:
        return value, ""
    return DEFAULT_MODE, (f"the Kernel config sets kernel_line's approver to {value!r}; it may only be "
                          + " / ".join(MODES) + ". Treated as coordinator for now (the decision maker's agent must approve on purpose)")


KERNEL_META = ".sia-kernel.json"  # the label the Kernel store puts on each copy (written by kernels.install_tree); not part of the Kernel


def fingerprint(tree: Path) -> str:
    """A file tree's fingerprint: the path and content of each file count (not ownership.NOISE, and not the label the Kernel store puts on,
    so a candidate in the Kernel store can be checked against the same fingerprint; a candidate that touches that label is refused by the static gate)."""
    h = hashlib.sha256()
    for rel, sha in sorted(kernel_line.files(tree).items()):
        if rel == KERNEL_META:
            continue
        h.update(f"{rel}\0{sha}\n".encode())
    return h.hexdigest()


def guard_problem(kernel_dir: Path, base: str | None, now: float | None = None) -> str:
    """Whether the guard can watch now: empty if it can, else one sentence why.

    Both are needed: it is running (it writes its own state file every minute; a few minutes without a write means it is not there), and its "last good"
    is base (the copy running now); otherwise there is nowhere to go back to if the new Kernel goes wrong. With base None only the first is checked."""
    f = Path(kernel_dir) / "guard" / "state.json"
    try:
        age = (time.time() if now is None else now) - f.stat().st_mtime
    except OSError:
        return "the guard is not installed (or has never run)"
    if age > GUARD_MAX_SILENCE_SECONDS:
        return f"the guard is not running (its state file has not changed for {int(age)} seconds)"
    if f.with_name("stopped").exists():
        return "the guard is \"stopped\" (after an emergency stop nobody has run guard resume yet), so it is not watching"
    if base is None:
        return ""
    try:
        state = json.loads(f.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return "the guard's state file cannot be read"
    good = state.get("good") if isinstance(state, dict) else None
    if good != base:
        return (f"the guard's \"last good\" Kernel is {good or '(none yet)'}, not the running {base} "
                "(this copy is still on trial, or the guard was just installed): there is nowhere to go back to if something goes wrong")
    return ""


def guard_in_place(kernel_dir: Path, now: float | None = None, base: str | None = None) -> bool:
    return not guard_problem(kernel_dir, base, now)


def auto_verdict(evidence: dict | None) -> tuple[bool, list[str]]:
    """By the checks alone: would it approve. Returns (would, the items missing or failed). Only True counts; any other value is a fail."""
    evidence = evidence if isinstance(evidence, dict) else {}
    lacking = [name for name in REQUIRED_EVIDENCE if evidence.get(name) is not True]
    return not lacking, lacking


# ---------------------------------------------------------------- Records

def _pending_file(d: Path, run: str) -> Path:
    if not run or any(c in run for c in "/\\\0") or run.startswith("."):
        raise Refused(f"the Run id is wrong: {run!r}")
    return Path(d) / "pending" / f"{run}.json"


CORRUPT_NOTE = ("{n} lines in the approval record (approvals.jsonl) cannot be read; it may have been touched or written badly. "
                "Until someone has looked and fixed it, "
                "no approval in it counts (rejections still do), and no new approval is taken")


def _lines(d: Path) -> tuple[list[dict], int]:
    """(the readable entries, the count of unreadable lines). Unreadable: not JSON, not an object, bytes that do not decode."""
    try:
        lines = (Path(d) / "approvals.jsonl").read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return [], 0
    good, bad = [], 0
    for x in lines:
        if not x.strip():
            continue
        try:
            r = json.loads(x)
        except (ValueError, RecursionError):
            r = None
        if isinstance(r, dict):
            good.append(r)
        else:
            bad += 1
    return good, bad


def records(d: Path) -> list[dict]:
    """The readable entries. Unreadable lines do not raise (one bad line must not keep the Kernel from starting), but see corrupt: then no approval counts."""
    return _lines(d)[0]


def corrupt(d: Path) -> int:
    """The count of unreadable lines in the approval record. When it is not 0, no approval in the record counts."""
    return _lines(d)[1]


def _append(d: Path, rec: dict) -> dict:
    d = Path(d)
    d.mkdir(parents=True, exist_ok=True)
    rec = {"time": datetime.now().astimezone().isoformat(timespec="seconds"), **rec}
    with filelock.hold(d / "approvals.lock"):
        fd = os.open(d / "approvals.jsonl", os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o644)
        try:
            os.write(fd, (json.dumps(rec, ensure_ascii=False) + "\n").encode())
        finally:
            os.close(fd)
    return rec


def submit(d: Path, *, run: str, fingerprint: str, summary: str, evidence: dict, tier: str = "open",
           bound: str | None = None) -> None:
    """The version flow hands in a candidate waiting for approval (the same Run handing in again replaces it with the new tree).
    tier: open (only open-tier files touched) or core (files on the core list touched; it needs a passing core review on record).
    The same Run handing in the same tree again (resumed after its process died before recording the hand-in)
    refreshes what waits but is not a new submission: the daily limit counts submissions."""
    f = _pending_file(d, run)
    f.parent.mkdir(parents=True, exist_ok=True)
    again = any(r.get("kind") == "submitted" and r.get("run") == run and r.get("fingerprint") == fingerprint
                for r in records(d))
    filelock.replace_text(f, json.dumps({"run": run, "fingerprint": fingerprint, "summary": summary,
                                         "evidence": evidence, "tier": tier, "bound": bound},
                                        ensure_ascii=False, indent=1))
    if not again:
        _append(d, {"kind": "submitted", "run": run, "fingerprint": fingerprint, "tier": tier})


def note_core_review(d: Path, **fields) -> dict:
    """Record a core review's verdict (append only). outcome is pass or fail; the answer text, who reviewed, and the material's hash are recorded with it."""
    return _append(d, {"kind": "core_review", **fields})


def core_review_for(d: Path, fp: str, bound: str | None = None) -> dict | None:
    """The core review verdict on this tree (known by fingerprint, whichever Run). One "fail" ever means fail: a pass
    recorded later does not count, whatever it was bound to.
    Otherwise it is the last pass **whose binding matches**; None if there is none.
    bound: what the pass was earned under: "the Kernel running then:the version of the checklist and the review code" (core_review.version).
    If the Kernel was switched, or the checklist or the review code changed, an old pass does not count and it is
    reviewed again: the same tree against a new Kernel is another diff.
    With unreadable lines in the record, a pass does not count (the bad line may be a "fail")."""
    good, bad = _lines(d)
    found = None
    for r in good:
        if r.get("kind") == "core_review" and r.get("fingerprint") == fp and fp:
            if r.get("outcome") != "pass":
                return r
            if r.get("bound") == bound:
                found = r
    return None if bad else found


def core_reviews_today(d: Path, item=None) -> int:
    """How many core reviews in the last 24 hours (pass or fail); with item, only this Order's. A review costs money and can be retried:
    one changed byte is a new tree, so the count goes by tries and Orders, not by fingerprint."""
    from datetime import datetime, timedelta
    since = datetime.now().astimezone() - timedelta(days=1)
    n = 0
    for r in _lines(d)[0]:
        if r.get("kind") != "core_review" or (item is not None and r.get("item") != item):
            continue
        try:
            n += datetime.fromisoformat(str(r.get("time"))) >= since
        except (ValueError, TypeError):
            n += 1
    return n


CORE_NO_PASS = "this candidate touches core files (core tier), and this tree has no passing core review on record"


def withdraw(d: Path, run: str) -> None:
    """This candidate no longer waits for approval (swapped in, refused, or its Run abandoned): take it out of "waiting". The approval record stays as it is."""
    _pending_file(d, run).unlink(missing_ok=True)


def note_checks(d: Path, run: str, fp: str, evidence: dict, counts: dict) -> None:
    """The results of the checks run after approval and before the swap, recorded in the same append-only record."""
    _append(d, {"kind": "checked", "run": run, "fingerprint": fp, "evidence": evidence, "counts": counts})


def verdict_for(d: Path, run: str, fp: str) -> dict | None:
    """Whether this Run's tree has a verdict; if so, the last one."""
    return _verdict(d, run, fp) if fp else None


def pending(d: Path) -> list[dict]:
    out = []
    for f in sorted((Path(d) / "pending").glob("*.json")):
        try:
            p = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not (isinstance(p, dict) and isinstance(p.get("run"), str) and isinstance(p.get("fingerprint"), str)):
            continue
        if _verdict(d, p["run"], p["fingerprint"]) is None:
            out.append(p)
    return out


def _verdict(d: Path, run: str, fp: str) -> dict | None:
    """The verdict on this Run's tree. A rejection ever means rejected (the first one; an approval recorded after it does not count); otherwise the last one.
    With unreadable lines in the record, an approval does not count (None, wait for a person): the bad line may be a rejection."""
    good, bad = _lines(d)
    found = None
    for r in good:
        if r.get("kind") == "verdict" and r.get("run") == run and r.get("fingerprint") == fp:
            if r.get("verdict") == "reject":
                return r
            if r.get("verdict") == "approve" and isinstance(r.get("by"), str) and isinstance(r.get("time"), str):
                found = r
    return None if bad else found


def give_verdict(d: Path, *, run: str, fingerprint: str, verdict: str, note: str = "") -> dict:
    """The decision maker's agent approves or rejects a waiting candidate. The fingerprint must be given by hand (at
    least the first 12 characters); if it does not match, nothing is recorded."""
    if verdict not in ("approve", "reject"):
        raise Refused(f"a verdict can only be approve or reject: {verdict!r}")
    if verdict == "approve" and corrupt(d):
        raise Refused(CORRUPT_NOTE.format(n=corrupt(d)) + ".")
    try:
        p = json.loads(_pending_file(d, run).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise Refused(f"no {run} waits for approval.") from None
    if len(fingerprint) < MIN_FINGERPRINT_CHARS or not p["fingerprint"].startswith(fingerprint):
        raise Refused(f"the fingerprint does not match: the tree {run} has waiting for approval is {p['fingerprint'][:MIN_FINGERPRINT_CHARS]}... "
                      f"(write at least the first {MIN_FINGERPRINT_CHARS} characters). If the tree changed, read the summary again before approving.")
    if verdict == "approve" and p.get("tier", "open") != "open":
        review = core_review_for(d, p["fingerprint"], p.get("bound"))
        if review is None or review.get("outcome") != "pass":
            raise Refused(CORE_NO_PASS + "; the approval is not taken.")
    earlier = _verdict(d, run, p["fingerprint"])
    if earlier and earlier.get("verdict") == "reject" and verdict == "approve":
        raise Refused(f"this tree of {run} was rejected already; an approval after a rejection does not count. "
                      "To swap it in, go through again (a new Run, a new fingerprint).")
    ok, lacking = auto_verdict(p.get("evidence"))
    return _append(d, {"kind": "verdict", "run": run, "fingerprint": p["fingerprint"], "verdict": verdict,
                       "by": "coordinator", "os_user": getpass.getuser(), "note": note, "summary": p["summary"],
                       "evidence": p.get("evidence"), "checks_would_approve": ok, "checks_lacking": lacking})


def decide(d: Path, run: str, fp: str, mode: str, evidence: dict | None = None, core: bool = False,
           bound: str | None = None) -> Decision:
    """Whether this Run's tree (fingerprint fp) counts as approved now.

    Under the coordinator and shadow tiers this function never writes an approval; under the checks tier it records one with by=checks when all checks pass.
    core: this candidate touches core files (the caller works it out from the two trees). The core tier has two hard rules, both here:
    - if this tree has no passing core review on record, the approver's approval does not count (one with a "fail" counts as rejected);
    - the checks tier never approves the core tier by itself; it always waits for the approver."""
    if mode not in MODES:
        mode = DEFAULT_MODE
    if core:
        review = core_review_for(d, fp, bound)
        if review is not None and review.get("outcome") != "pass":
            return Decision(False, False, "core_review", f"the core review failed: {review.get('why') or 'no reason given'}")
        if review is None:
            return Decision(False, True, None, CORE_NO_PASS + ": the approver's approval does not count; waiting for the review")
        if mode == "checks":
            mode = DEFAULT_MODE
    last = _verdict(d, run, fp)
    if last:
        if last["verdict"] == "approve":
            return Decision(True, False, last["by"], f"{last['by']} approved at {last['time']}")
        return Decision(False, False, last.get("by"),
                        f"{last.get('by')} rejected at {last.get('time')}: {last.get('note') or 'no reason given'}")
    broken = corrupt(d)
    if broken:
        return Decision(False, True, None, CORRUPT_NOTE.format(n=broken))
    stale = [r for r in records(d) if r.get("kind") == "verdict" and r.get("run") == run
             and r.get("verdict") == "approve"]
    note = "the earlier approval was for another tree; the tree changed, so the approval is void; " if stale else ""
    ok, lacking = auto_verdict(evidence)
    if mode == "checks":
        if ok:
            _append(d, {"kind": "verdict", "run": run, "fingerprint": fp, "verdict": "approve", "by": "checks",
                        "evidence": evidence, "note": "all checks passed; under the checks tier this counts as approval"})
            return Decision(True, False, "checks", note + "all checks passed; under the checks tier this counts as approval")
        return Decision(False, True, None, note + "back to the coordinator tier, waiting for the decision maker's agent to approve: "
                        "these checks are missing or failed: "
                        + ", ".join(f"{EVIDENCE_PLAIN[n]} ({n})" for n in lacking))
    if mode == "shadow" and not any(r.get("kind") == "shadow" and r.get("run") == run and r.get("fingerprint") == fp
                                    for r in records(d)):
        _append(d, {"kind": "shadow", "run": run, "fingerprint": fp, "would_approve": ok, "lacking": lacking})
    return Decision(False, True, None, note + "waiting for the decision maker's agent to approve")


def agreement(d: Path) -> dict:
    """The shadow tier's record: the checks' verdict against the decision maker's agent's: how many compared, how many agreed, how many agreed in a row lately,
    and how many of those both said "no" (a check that only ever says "yes" proves nothing by agreeing)."""
    shadows = {(r.get("run"), r.get("fingerprint")): r.get("would_approve") for r in records(d)
               if r.get("kind") == "shadow"}
    compared = agreed = streak = rejections = 0
    for r in records(d):
        key = (r.get("run"), r.get("fingerprint"))
        if r.get("kind") != "verdict" or r.get("by") != "coordinator" or key not in shadows:
            continue
        same = shadows.pop(key) == (r.get("verdict") == "approve")
        compared += 1
        agreed += same
        streak = streak + 1 if same else 0
        rejections += same and r.get("verdict") == "reject"
    return {"compared": compared, "agreed": agreed, "streak": streak, "agreed_rejections": rejections}


# ---------------------------------------------------------------- The decision maker's agent's commands

def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(prog="python3 -m kernel.kernel_approval", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=("pending", "approve", "reject", "agreement"))
    ap.add_argument("run", nargs="?")
    ap.add_argument("fingerprint", nargs="?", default="")
    ap.add_argument("--home", required=True, help="SIA home folder")
    ap.add_argument("--note", default="")
    args = ap.parse_args(argv)
    d = state_dir(Path(os.path.realpath(args.home)) / "kernel")
    if args.cmd == "pending":
        waiting = pending(d)
        for p in waiting:
            ok, lacking = auto_verdict(p.get("evidence"))
            print(f"{p['run']}  fingerprint {p['fingerprint'][:MIN_FINGERPRINT_CHARS]}  "
                  + ("all checks passed" if ok else "failed or missing: " + ", ".join(lacking)) + f"\n{p['summary']}\n")
        if not waiting:
            print("No Kernel change is waiting for approval.")
        return 0
    if args.cmd == "agreement":
        print(json.dumps(agreement(d), ensure_ascii=False))
        return 0
    try:
        rec = give_verdict(d, run=args.run or "", fingerprint=args.fingerprint, verdict=args.cmd, note=args.note)
    except Refused as e:
        print(f"Not recorded: {e}")
        return 2
    print(f"Recorded: {rec['run']} (fingerprint {rec['fingerprint'][:MIN_FINGERPRINT_CHARS]}) "
          + ("approved." if args.cmd == "approve" else "rejected."))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
