"""The Kernel Line's flow (the protected Kernel, ADR-0023): the way SIA changes its own Kernel.

Off by default: without `"kernel_line": {"enabled": true}` in the Kernel config, an Order labelled `kernel-line` is
refused before any agent works on it, and a candidate that touches Kernel files is refused as everywhere.

When on, an Order labelled `kernel-line` takes this way. A Run has four phases (kept in the Run state's phase):

1. work: the work copy is a full copy of the running Kernel (not SIA's current version). The instance works as usual and the reviewer reviews as usual.
2. kernel_verify: freeze the candidate and record the whole tree's fingerprint; the static gate (kernel/kernel_line.py). A fail is refused.
3. kernel_waiting: the summary (kernel/kernel_summary.py) goes to "waiting for approval" (kernel/kernel_approval.py).
   With GitHub publishing set up, the `kernel/<Run>` branch is pushed and a PR to master opened. The Run stops: no
   time and no money spent, and its slot is freed.
   The approver approves by fingerprint (`sia approve-kernel`) or rejects (`sia reject-kernel`). Nothing in this file approves for the approver.
4. After approval the dispatcher carries on: check the fingerprint again, gate again with the lists of the Kernel running then, and only then run
   the candidate's code for the first time: there and back again (a full rehearsal by the new Kernel), the existing
   tests on the candidate, the candidate's new tests.
   Only if all pass is the PR merged, the candidate saved to the Kernel store and swapped in by rolling. One fail is
   refused and nothing is swapped. Then the guard (guard/) watches the trial period.

**Before approval, the candidate's code does not run outside the sandbox.** The reason was measured: on macOS a
process in the sandbox cannot start another sandbox, and a Kernel Run,
like most tests, starts sandboxes. So the candidate cannot rehearse in the sandbox. These checks can only run outside it, so only after approval.
Before approval it runs only in the outer box (_side): the touched core files' pinned tests before the core review,
and, before the review, the existing tests directly related to the change, for the reviewer.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import tempfile
import time
from contextlib import ExitStack
from pathlib import Path

from kernel import (agents, calls, candidate_checks, core_review, desks, filelock, gates, kernel_approval, kernel_box, kernel_checks,
                    kernel_gate, kernel_line, kernel_pr, kernel_summary, kernels, landing, launcher, login_check, ops,
                    review_copy, runs, step, supply, zone_copy)
from kernel.limits import ConfigError
from kernel.records import STATUS_PLAIN, brief, duration, now


KIND = "kernel"
LABEL = "kernel-line"
HANDOFF_REFUSED = "handoff_refused"  # in kernel_line: what the gate refused at the last handoff
HANDOFF_REFUSALS = "handoff_refusals"  # in kernel_line: how many handoffs in a row the gate refused
MAX_HANDOFF_REFUSALS = 3  # then the Run ends, whatever the workflow would do (SIA's caps it there too)
BASE_DIR = "kernel-base"  # beside impl/: the Kernel this Run started from, which no instance writes (prepare)
DAY_SECONDS = 86400


# ====================================================================== Starting work: the work copy becomes a full copy of the Kernel

def claims(k, a: dict) -> bool:
    """Is this new Run the Kernel Line's (landing.start asks)? Its work item is labelled kernel-line. With the Line off,
    prepare refuses it: an ordinary Run cannot change the Kernel, so it would only use up the plan."""
    return LABEL in ((a.get("item") or {}).get("labels") or ())


def prepare(k, a: dict, cfg) -> None:
    """A new Run the Kernel Line takes on (claims), after SIA's fresh copy: the work copy becomes a full copy of the running Kernel."""
    st, off = kernel_gate.settings(k.config.raw())
    a.update(kind=KIND, kernel_line={"approver": st.approver})
    if not st.enabled:
        never = kernel_gate.not_here()
        a["kernel_refused"] = (f"This Order is labelled {LABEL}, and only the Kernel Line may change the Kernel. "
                               + (f"{never}. Close this Order" if never else off.rstrip(".") or
                                  "The Kernel Line is off in this home. To turn it on, set kernel_line.enabled in the "
                                  "Kernel config; else close this Order"))
        return
    closed = kernel_gate.gate_state(k)["closed"]
    if closed:
        a["kernel_refused"] = kernel_gate.closed_text(closed)
        return
    base = kernels.current(k)
    root = kernels.path_of(k, base)
    if root is None:
        a["kernel_refused"] = ("The Kernel Line starts from the running copy in the Kernel store, but the running Kernel is not in the store. "
                               "Decision maker: run `sia switch-kernel <version> --repo <Kernel repo>` once first")
        return
    waiting = [p for p in kernel_approval.pending(kernel_gate.state_dir(k))]
    if len(waiting) >= st.max_waiting:
        a["kernel_refused"] = (f"{len(waiting)} Kernel changes are already waiting for approval (limit {st.max_waiting}): "
                               + ", ".join(p["run"] for p in waiting) + ". Do this Order after the approver has dealt with them")
        return
    recent = [r for r in kernel_approval.records(kernel_gate.state_dir(k))
              if r.get("kind") == "submitted" and time.time() - kernels_time(r) < DAY_SECONDS]
    failed = [r for r in kernel_approval.records(kernel_gate.state_dir(k)) if r.get("kind") == "core_review"
              and r.get("outcome") != "pass" and time.time() - kernels_time(r) < DAY_SECONDS]
    if len(recent) + len(failed) >= st.per_day:
        a["kernel_refused"] = (f"In the last 24 hours {len(recent)} Kernel changes went to wait for approval and {len(failed)} core reviews failed"
                               f" (limit {st.per_day} in all). Do this Order tomorrow")
        return
    for name in ("impl", BASE_DIR):  # BASE_DIR: the old Kernel's own gate for the builder to run (gate_command)
        shutil.rmtree(Path(a["workspace"]) / name, ignore_errors=True)
        shutil.copytree(root, Path(a["workspace"]) / name, symlinks=True,
                        ignore=shutil.ignore_patterns(*kernel_line.ownership.NOISE))
    a.pop("kernel_visible", None)
    a["kernel_line"]["base"] = base
    k.record.event("kernel_line_started", a["id"], kernel=base)


def kernels_time(rec: dict) -> float:
    from datetime import datetime
    try:
        return datetime.fromisoformat(str(rec.get("time"))).timestamp()
    except ValueError:
        return 0.0


# ====================================================================== One Kernel Line Run

def advance(k, a: dict, cfg, team, turn: ExitStack) -> landing.Outcome:
    """Carry a Kernel Line Run on from its phase (kernel/landing.py drives it and settles the outcome)."""
    if a.get("kernel_refused"):
        return landing.Done(runs.Finished.failed(a["kernel_refused"] + "."))
    if a.get("phase", "work") == "work":
        end = _with_handoff_refusal(a, step.run_segment(k, a, cfg, team))
        ended = landing.close(k, a, end, more=end.status == "succeeded")
        if not runs.is_succeeded(a):
            return ended
        a["phase"] = "kernel_verify"
        k.runs.save(a)
    if a["phase"] == "kernel_verify":
        outcome = _verify(k, a, cfg)
        if outcome is not None:
            return outcome
    if a["phase"] == "kernel_waiting":
        return _settle(k, a, turn)
    return landing.Stuck()


def _with_handoff_refusal(a: dict, end):
    """A work segment that ends failed while the static gate still refuses the builder's last handoff
    (_refused_at_handoff): the gate's refusal leads the reason, and the next picking quotes it (kernel_line.rejected).
    It counts toward the failure pause like any failed builder Run: the builder had the refusals and the gate itself
    to run, and did not get past them. Only a candidate the final gate refuses after a handoff passed is no failure of
    the program (#780)."""
    line = a.get("kernel_line") or {}
    refused = line.get(HANDOFF_REFUSED)
    if not refused or not isinstance(end, runs.Finished) or end.status != "failed":
        return end
    line["rejected"] = brief(refused, 500)
    return runs.Finished.failed(brief(f"{refused.rstrip('。.')}. The builder did not get past it: {end.reason}", 2000),
                                end.refused_by)


def _rejected(k, a: dict, why: str) -> str:
    """A refused candidate (landing.Rejected): out of the approval queue, its PR closed, the frozen tree removed.
    Returns the Run's reason."""
    # The reason may hold text the candidate printed itself (log tails, test names): clean out control characters and
    # markup, cap the length, then put it in records and the PR.
    why = brief(kernel_line.clean(why, False), 1500)
    line = a.setdefault("kernel_line", {})
    line["rejected"] = brief(why, 500)  # the next picking round reads it from the Run record (kernel/picking.py), not the whole delivery log; settle saves it
    kernel_approval.withdraw(kernel_gate.state_dir(k), a["id"])
    kernel_pr.close_pr(k, a, why)
    kernel_box.remove(kernel_gate.candidate(k, a).parent)
    k.record.event("kernel_candidate_rejected", a["id"], reason=line["rejected"], kernel=line.get("base"))
    return f"{why.rstrip('。.')}. So the Kernel was not switched; the running one is still {kernels.current(k)}."


class Unstageable(Exception):
    """The work copy holds something that cannot be frozen (pipes, sockets, devices, or what the Kernel cannot read)."""


class Unreviewed(Exception):
    """The reviewer has not reviewed the copy to freeze. The message is one plain sentence."""


def _stage(k, a: dict, base: Path, unseen=lambda tree: "") -> Path:
    """Freeze the work copy into a candidate and put it in the Kernel store (later changes to the work copy do not touch it).
    Caches (__pycache__, *.pyc, ownership.NOISE) are left out, so planted bytecode cannot get into the candidate.
    Pipes, sockets and devices are not copied (reading a pipe can hang): any of them raises Unstageable and this Run is refused.
    unseen(the frozen copy): what the reviewer has not reviewed, empty if nothing; anything raises Unreviewed (#600). Nothing refused is kept."""
    impl, dest = Path(a["workspace"]) / "impl", kernel_gate.candidate(k, a)
    kernel_box.remove(dest.parent)
    try:
        special = zone_copy.odd_entries(zone_copy.copy_tree(impl, dest, skip=kernel_line.ownership.is_noise))
    except zone_copy.CopyFailed as e:
        kernel_box.remove(dest.parent)
        raise Unstageable(str(e)) from None
    if special:
        kernel_box.remove(dest.parent)
        raise Unstageable(special)
    why = unseen(dest)
    if why:
        kernel_box.remove(dest.parent)
        raise Unreviewed(why.rstrip("。."))
    zone_copy.drop_check_leftovers(dest, base)
    kernel_box.read_only(dest)
    return dest


def _verify(k, a: dict, cfg) -> landing.Outcome | None:
    """Freeze, gate, and hand to "waiting for approval". Runs none of the candidate's code. None means it is now in kernel_waiting and goes on."""
    line, st = a["kernel_line"], kernel_gate.settings_in_force(k)
    base = kernels.path_of(k, line["base"])
    if base is None:
        return landing.Rejected(f"the Kernel this Run started from ({line['base']}) is no longer in the Kernel store")
    try:
        cand = _stage(k, a, base, unseen=lambda tree: review_copy.done_gate(k, a, tree))
    except Unstageable as e:
        return landing.Rejected("the Kernel Line's static gate failed: " + zone_copy.UNSTAGEABLE.format(e))
    except Unreviewed as e:
        return landing.Rejected(str(e))
    fp = kernel_approval.fingerprint(cand)
    if fp == kernel_approval.fingerprint(base):
        kernel_box.remove(cand.parent)
        k.record.event("no_candidate", a["id"], kernel=line["base"])
        return landing.Done(runs.Finished.succeeded(a["reason"]),
                            f"\nThe work copy has no change against the running Kernel, so there is no candidate; the Kernel is still {line['base']}.")
    line["fingerprint"], a[kernel_checks.RECORD] = fp, []
    problems = _gate(k, a, base, cand)
    if problems:
        shown = "; ".join(problems[:8]) + (f"; ... and {len(problems) - 8} more" if len(problems) > 8 else "")
        return landing.Rejected(f"the Kernel Line's static gate failed: {shown}", refused_by="gate")
    was = kernel_gate.gate_state(k)["banned"].get(fp)
    if was:
        return landing.Rejected(f"this candidate is the same as {was.get('kernel')}, which the guard rolled back (fingerprint {fp[:12]}). "
                                "A fingerprint that was rolled back is never swapped in again")
    k.record.event("kernel_gate_passed", a["id"], fingerprint=fp[:12])
    line["beyond"] = [list(x) for x in kernel_gate.beyond_open(k, base, cand)] if st.scope == "all" else []
    rec, compared = kernel_checks.begin(a, "tests_kept"), kernel_line.compare_tests(base, cand)
    kernel_checks.end(a, rec, "" if compared.kept else " ".join(kernel_line.tests_text(compared)))
    evidence = {"gate": True, "tests_kept": compared.kept,
                "guard": kernel_approval.guard_in_place(k.kernel_dir, base=line["base"])}
    core = kernel_gate.core_files(k, base, cand)
    review = None
    if core:  # core tier: one more core review before the approver. A fail, or waiting for another program, ends here.
        rec = kernel_checks.begin(a, "core_review")
        review = _core_review(k, a, cfg, st, base, cand, fp, core, rec)
        if isinstance(review, landing.Rejected) and "end" not in rec:
            kernel_checks.end(a, rec, review.why)
        if isinstance(review, landing.Outcome):
            return review
        evidence["core_review"] = True
        line["tier"] = "core"
    else:
        kernel_checks.not_run(a, "core_review", _core_review_skipped(st, base, cand))
    claim = review_copy.change_note(a)
    try:
        summary = kernel_summary.write(base, cand, run=a["id"], evidence=evidence, claim=claim, home=str(k.home),
                                       later=kernel_checks.AFTER_APPROVAL, partial=st.suite_names, core=review, scope_all=st.scope == "all")
    except kernel_summary.TooLong as e:
        return landing.Rejected(str(e))
    kernel_approval.submit(kernel_gate.state_dir(k), run=a["id"], fingerprint=fp, summary=summary, evidence=evidence,
                           tier="core" if core else "open", bound=_bound(a) if core else None)
    line.update(fingerprint=fp, evidence=evidence)
    a["phase"] = "kernel_waiting"
    k.runs.save(a)
    k.record.event("kernel_candidate_submitted", a["id"], fingerprint=fp[:12], approver=st.approver, evidence=evidence)
    try:
        kernel_pr.open_pr(k, a, st, base, cand, summary)
    except ConfigError as e:
        k.record.event("kernel_pr_failed", a["id"], error=brief(str(e), 300))
        # GitHub did not answer. Opening and merging the PR can both be redone, and the dispatcher carries the Run on
        # once GitHub answers again (ADR-0033). The approval stays the same one: carrying on does not go around it.
        return landing.Parked(runs.Paused.for_github(
            f"The candidate is waiting for approval, but the PR on GitHub did not open: {e}. Run `sia resume` to try again."))
    return None


def _core_review_skipped(st: kernel_gate.Settings, base: Path, cand: Path) -> str:
    """Why core_review did not run: under scope all no change gets a second review (a person approves instead), so
    say which core files the change touches, or that it touches none; in the other scope none is touched."""
    if st.scope != "all":
        return "the change touches no core file"
    try:
        touched = kernel_line.touched_core(base, cand, kernel_line.load_rules(base))
    except kernel_line.RulesError:
        touched = []
    if touched:
        return ('with kernel_line.scope "all" no change gets a second review; this one touches core files: '
                + ", ".join(kernel_line.show(rel) for rel in touched))
    return 'with kernel_line.scope "all" no change gets a second review; this one touches no core file'


def _gate(k, a: dict, base: Path, cand: Path) -> list[str]:
    """The static gate on the frozen candidate, kept in the Run's check record."""
    rec = kernel_checks.begin(a, "gate")
    problems = kernel_gate.gate(k, base, cand)
    kernel_checks.end(a, rec, "; ".join(problems))
    return problems


# ====================================================================== Core review (kernel/core_review.py)

REVIEW_TRIES = 2  # only a call that did not work (program error, timeout) is tried again as it was; an answer that does not qualify is a fail, not a retry
REVIEWS_PER_ITEM = 2  # at most this many core reviews per Order in 24 hours (pass or fail): one changed byte is a new tree, so changing the
# fingerprint cannot buy retries


def _bound(a: dict) -> str:
    """What a passing review is bound to: the Kernel this Run started from, plus the versions of the checklist and the review code."""
    return f"{(a.get('kernel_line') or {}).get('base')}:{core_review.version()}"


def _other_family(team, a: dict) -> tuple[str | None, str]:
    """Which program does the review: not the implementer's or the reviewer's program of this Run. Returns (program name, reason when none: "same" / "none")."""
    pair = a.get("programs") or {r: team.slots[0][r] for r in agents.ROLES}
    used = {supply.program(p).family for p in pair.values()}
    names = sorted(n for n in team.adapters if supply.program(n).family not in used)
    if names:
        return names[0], ""
    return None, "same" if len(used) > 1 else "none"


LEFT_BEHIND = "processes the existing checks started in the outer sandbox are still alive after cleanup; this candidate goes no further"


def _in_box(k, a: dict, base: Path, cand: Path, names: list[str], label: str, timeout: float, time_left,
            *options: str) -> tuple[dict | None, str, str]:
    """bin/test on names in the outer box (_side), once on the old Kernel (base) and once on the candidate. Returns
    ({"old": rows, "new": rows} | None, why there are none, ending); ending stopped / time_limit stops the Run."""
    box = Path(tempfile.mkdtemp(prefix=f"{a['id']}-kbox-", dir=Path(a["workspace"]).parent))
    try:
        rows = {}
        for sub, src in (("old", base), ("new", cand)):
            rows[sub], why, kind = _side(k, a, box, sub, src, names, label, timeout, time_left, options)
            if rows[sub] is None:
                return None, why, kind
        return rows, "", "finished"
    finally:
        kernel_box.remove(box)


def _side(k, a: dict, box: Path, sub: str, src: Path, names: list[str], label: str, timeout: float, time_left,
          options: tuple = ()) -> tuple[list | None, str, str]:
    """bin/test on names in the outer box, in a copy of src at box/sub. Returns (rows | None, why there are none,
    ending). A test that starts an instance cannot run in the box.
    The only way the candidate's code runs before approval (the core review's pinned tests, the tests run for the
    reviewer): in the outer box only (it writes a throwaway directory, reads neither home, has no network), the same
    risk as the implementer running the code it wrote in its own sandbox."""
    import sys
    if not os.access(kernel_box.SANDBOX_EXEC, os.X_OK):
        return None, (f"this machine has no {kernel_box.SANDBOX_EXEC}, so the outer sandbox cannot start "
                      "and the existing checks cannot run before approval"), "finished"
    logs = Path(a.get("log_dir") or k.runs_dir / a["id"])
    logs.mkdir(parents=True, exist_ok=True)
    kernel_box.copy(src, box / sub)
    log = logs / f"{len(list(logs.glob('*.out'))) + 1:03d}-{label}-{sub}.out"
    argv = [sys.executable, "bin/test", *options, "--json", str(box / f"{sub}.json"), *names]
    kind, _, left = kernel_box.run(k, kernel_box.box_command(k.home, box, argv), box / sub, log, timeout, time_left,
                                   kernel_box.box_env(box))
    if kind in ("stopped", "time_limit"):
        return None, "", kind
    if left:
        return None, LEFT_BEHIND, "finished"
    if kind == "timeout":
        return None, f"the existing checks ran {int(timeout)} seconds in the outer sandbox and did not finish", "finished"
    rows = kernel_checks.result_rows(box, f"{sub}.json")
    if rows is None:
        return None, f"the existing checks left no result on the {'old Kernel' if sub == 'old' else 'candidate'}, so nothing can be compared", "finished"
    return rows, "", "finished"


def _pinned_in_box(k, a: dict, st: kernel_gate.Settings, base: Path, cand: Path, names: list[str], time_left) -> tuple[str, str, str]:
    """Run the existing checks of the touched core files in the outer sandbox, once on the old Kernel and once on the candidate (_in_box).
    Returns (the result for the reviewer and the approver, the reason it is blocked, the ending).
    With the ending stopped / time_limit the caller stops this Run. What passes on the old Kernel must pass on the candidate too;
    what cannot run in the outer sandbox at all (it starts instances) does not count: it is left to the full checks outside the sandbox after approval."""
    if not names:
        return "The touched core files have no existing checks registered.", "", "finished"
    rows, why, kind = _in_box(k, a, base, cand, names, "core-pinned", float(st.checks_timeout_seconds), time_left)
    if rows is None:
        return "", why, kind
    new = {r["id"]: r["status"] for r in rows["new"]}
    held = sorted(r["id"] for r in rows["old"] if r["status"] == "ok")
    lost = [i for i in held if new.get(i) != "ok"]
    if lost:
        return "", ("These existing checks pass on the old Kernel and fail on the candidate: " + ", ".join(lost[:5])
                    + (f" and more, {len(lost)} in all" if len(lost) > 5 else "")), "finished"
    cannot = len(rows["old"]) - len(held)
    return (f"The Kernel ran these files' existing checks in the outer sandbox ({', '.join(names)}, not one character changed): "
            f"all {len(held)} that pass on the old Kernel pass on the candidate. "
            "(This result comes from a process that runs the candidate's code; a candidate set on faking it can. "
            "It guards against careless regressions, not deliberate ones.) "
            + (f"{cannot} more cannot run in the outer sandbox (the same on the old Kernel; most start instances); "
               "they are left to the full checks outside the sandbox after approval." if cannot else "")), "", "finished"


# ====================================================================== Before the review: tests run for the reviewer

# bin/test --start-within for the tests run for the reviewer: no new group after this. It starts the biggest groups
# first, and in the box those are mostly the ones that cannot run there: at 30 the fast ones were not reached (a-0523).
REVIEW_START_WITHIN = 45
REVIEW_GROUP_SECONDS = 45  # bin/test --timeout: a group still running then is stopped, its tests come back unfinished
REVIEW_SIDE_SECONDS = REVIEW_START_WITHIN + REVIEW_GROUP_SECONDS + 30  # one side, copying and discovery included
GOOD, UNFINISHED = ("ok", "skip"), "unfinished"
OLD_RESULTS = "review-tests-old.json"  # in the Run's log folder, the Kernel's own: the old Kernel's results so far
LISTED = 10  # at most this many test ids of each kind in the reviewer's prompt
# A test's name as bin/test writes it. The names come from the candidate's own run (a test can override id()), so
# only these are shown to the reviewer; any other is counted, never printed.
NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)*")
NOT_RUN = "[Kernel: it did not run the existing tests related to this change first: {why}.]"
# The one rule for what the reviewer runs itself; it goes with every note. Whole modules outlast its one call (a-0509,
# a-0523), and some cannot finish in its sandbox at all (#755: tests.test_picking).
CANNOT_FINISH = (
    "Run yourself only the tests this change adds (tests/added/, new tests in changed test files) and, to confirm a "
    "finding, that one test by id (python3 -m unittest tests.test_x.Class.test_y). Do not rerun the lists above: after "
    "approval, before the swap, the Kernel runs the rule tests, every related test and the new tests outside your "
    "sandbox, and swaps in nothing that fails. A module that cannot finish in your sandbox (such as tests.test_picking) "
    "is no reason to fail: stop it, and write in the change note what you did not run, with the command and the "
    "reason. If you verified none of what the change touches, say so; do not call it checked.")


def _op_review_copy(k, a: dict, op: dict, time_left):
    """The Kernel Line's review copy: the static gate first (_refused_at_handoff), then made and placed as for any Run,
    then _review_tests runs on it. Reviewers used to run whole test modules in their own sandbox, then again on the
    baseline, and that took nearly all of their one call's 30 minutes (a-0509 and nine Runs before it)."""
    refused = _refused_at_handoff(k, a) if a.get("phase", "work") == "work" else None
    if refused:
        return refused
    result = review_copy.op_review_copy(k, a, op)
    a.pop("review_note", None)  # a note is only ever about this copy
    if a.get("phase", "work") == "work":
        note = _review_tests(k, a, Path(a["workspace"]) / "review" / review_copy.REVIEW_COPY_DIR, time_left)
        if note:
            a["review_note"] = note
    return result


def gate_command(k) -> str:
    """bin/kernel-gate of the old Kernel as the builder runs it in impl/, with the gate's settings in force now."""
    st = kernel_gate.settings_in_force(k)
    flags = " --scope-all" if st.scope == "all" else " --core" if st.core_tier == "on" else ""
    return f"python3 ../{BASE_DIR}/bin/kernel-gate{flags}"


def _refused_at_handoff(k, a: dict) -> tuple[bool, dict, str] | None:
    """The static gate on the implementation area when the builder hands off, staged and gated as _verify freezes and
    gates the candidate (zone_copy.gate_refusals). A change it refuses goes back to the builder as the Kernel's reply,
    with no review copy, instead of losing the whole Run at the end: builders that followed the gate's rules from their
    prompt and built their own checkers still failed it (a-0503, a-0506, a-0535). Until a handoff passes the refusal is
    kept as kernel_line.handoff_refused (_with_handoff_refusal), and after MAX_HANDOFF_REFUSALS in a row the Run ends.
    The final gate still decides. None: no refusal."""
    line = a.setdefault("kernel_line", {})
    base = kernels.path_of(k, line.get("base"))
    if base is None:
        return None  # the Kernel this Run started from is gone: freezing the candidate rejects it
    problems = zone_copy.gate_refusals(Path(a["workspace"]) / "impl", base, lambda b, t: kernel_gate.gate(k, b, t))
    if not problems:
        line.pop(HANDOFF_REFUSED, None)
        line.pop(HANDOFF_REFUSALS, None)
        return None
    shown = "; ".join(problems[:8]) + (f"; ... and {len(problems) - 8} more" if len(problems) > 8 else "")
    line[HANDOFF_REFUSED] = brief(kernel_line.clean(f"the Kernel Line's static gate failed: {shown}", False), 1500)
    line[HANDOFF_REFUSALS] = n = line.get(HANDOFF_REFUSALS, 0) + 1
    k.record.event("kernel_gate_refused_at_handoff", a["id"], problems=len(problems), in_a_row=n)
    if n >= MAX_HANDOFF_REFUSALS:  # the step loop ends the Run before the workflow's next step (step.ENDED_BY_LINE)
        a[step.ENDED_BY_LINE] = f"The static gate refused the builder's handoff {n} times in a row, so the Run ends."
    command = gate_command(k)
    return False, {"command": command}, (
        f"The Kernel Line's static gate refuses this change, as the final gate would, so there is no review copy yet: "
        f"{shown}. Fix each one, then hand off again. To run the same gate yourself first: `{command}` in impl/. "
        f"This is refusal {n} in a row; at {MAX_HANDOFF_REFUSALS} the Run ends.")


def _review_tests(k, a: dict, copy: Path, time_left) -> str:
    """The note for the reviewer's prompt (kernel/calls.py) from _tests_for_reviewer. The step only helps the reviewer:
    whatever goes wrong in it, the Run goes on without the results."""
    try:
        note = _tests_for_reviewer(k, a, copy, time_left)
    except Exception as e:  # MemoryError and the like too: this step must never end the Line
        k.record.event("kernel_review_tests", a["id"], broken=None, why=type(e).__name__)
        note = NOT_RUN.format(why=f"running them failed ({type(e).__name__})")
    return f"{note}\n{CANNOT_FINISH}" if note else ""


def _tests_for_reviewer(k, a: dict, copy: Path, time_left) -> str:
    """The tests directly related to the change (kernel_line.pick_tests without the rule groups), run in the outer box
    outside the reviewer's call: first on the old Kernel, then on the review copy only what passed or was skipped there,
    the names the old Kernel has no test for (_new_side) and the new tests in changed test files (_fresh). A test the
    old Kernel fails in the box (most need a nested sandbox or a git repository) tells nothing about the candidate, so
    the copy does not run it.
    The old Kernel's results stay in the Run's log folder: a later round runs on it only what no round did (_old_side).
    Each side stops at REVIEW_SIDE_SECONDS or at the Run's time limit; with less time left than two sides, it does not
    start. A process left alive after the sweep fails the Run (survivors_left), with the core tier's reason."""
    st, _ = kernel_gate.settings(k.config.raw())
    base_id = (a.get("kernel_line") or {}).get("base")
    base = kernels.path_of(k, base_id)
    if base is None:
        return ""  # the Kernel this Run started from is gone: freezing the candidate rejects it
    if time_left() < 2 * REVIEW_SIDE_SECONDS:
        k.record.event("kernel_review_tests", a["id"], broken=None, why="time")
        return NOT_RUN.format(why=f"this Run has less than {duration(2 * REVIEW_SIDE_SECONDS)} left, which the review needs")
    picked = kernel_line.pick_tests(base, copy, rules=()).suite
    names = [n for n in (list(st.suite_names) or [name for name, _ in picked]) if NAME.fullmatch(n)]
    changed = [n for n, w in picked if w == kernel_line.WHY_CHANGED and n in names]  # the test files the change edits
    if not names:
        k.record.event("kernel_review_tests", a["id"], names=[], broken=None, why="none")
        return NOT_RUN.format(why="none is related: no existing test file changed and no test imports a changed module")
    saved = Path(a.get("log_dir") or k.runs_dir / a["id"]) / OLD_RESULTS
    ran, old = _saved(saved, base_id)
    todo = [n for n in _old_side(names, ran, old) if _in(base, n)]  # a test file the change adds: the copy only
    options = ("--no-retry", "--unfinished", "--timeout", str(REVIEW_GROUP_SECONDS),
               "--start-within", str(REVIEW_START_WITHIN))
    box = Path(tempfile.mkdtemp(prefix=f"{a['id']}-kbox-", dir=Path(a["workspace"]).parent))
    try:
        rows, new, why, kind, again, unread = [], [], "", "finished", [], []
        if todo:
            rows, why, kind = _side(k, a, box, "old", base, todo, "review-tests", REVIEW_SIDE_SECONDS, time_left, options)
        if todo and rows is not None:
            old.update({r["id"]: r["status"] for r in rows})
            filelock.replace_text(saved, json.dumps({"base": base_id, "ran": sorted({*ran, *todo}), "rows": old}))
        if rows is not None:
            fresh, unread = _fresh(copy, changed, old)
            again = _new_side(names, old) + fresh
        if again:
            new, why, kind = _side(k, a, box, "new", copy, again, "review-tests", REVIEW_SIDE_SECONDS, time_left, options)
    finally:
        kernel_box.remove(box)
    if rows is None or new is None:
        k.record.event("kernel_review_tests", a["id"], names=names, broken=None, why=why or kind)
        if why == LEFT_BEHIND:
            a["survivors_left"] = f"{why}."
        # stopped or out of time: nothing from a run cut short reaches the reviewer after a resume
        return NOT_RUN.format(why=why) if kind == "finished" and why != LEFT_BEHIND else ""
    return _note(k, a, names, len(todo), {i: s for i, s in old.items() if any(_under(i, n) for n in names)},
                 {r["id"]: r["status"] for r in new}, again, changed, unread)


def _under(test: str, name: str) -> bool:
    return test == name or test.startswith(name + ".")


def _in(tree: Path, name: str) -> bool:
    """Whether the module of a test name is a file in tree (the old Kernel's: no candidate's link is followed)."""
    parts = name.split(".")
    return any(tree.joinpath(*parts[:i]).with_suffix(".py").is_file() for i in range(1, len(parts) + 1))


def _saved(path: Path, base: str) -> tuple[list[str], dict[str, str]]:
    """What the old Kernel ran in the box earlier in this Run: (the names, {test id: status}). Nothing when the file is
    not there, is for another Kernel or does not read."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        ran, rows = list(data["ran"]), dict(data["rows"])
        if data["base"] == base and all(isinstance(x, str) for x in [*ran, *rows, *rows.values()]):
            return ran, rows
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return [], {}


def _old_side(names: list[str], ran: list[str], rows: dict[str, str]) -> list[str]:
    """What the old Kernel runs this round: the names no earlier round ran, and the tests it has not reached yet."""
    todo = [n for n in names if not any(_under(n, r) for r in ran)]
    return todo + sorted(i for i, s in rows.items() if s == kernel_checks.LATE and any(_under(i, n) for n in names)
                         and not any(_under(i, n) for n in todo))


def _new_side(names: list[str], rows: dict[str, str]) -> list[str]:
    """What the review copy runs: the tests that passed or were skipped on the old Kernel, and the whole of each name
    that has no test there (a test file the change adds)."""
    return (sorted(i for i, s in rows.items() if s in GOOD and any(_under(i, n) for n in names))
            + [n for n in names if not any(_under(i, n) for i in rows)])


def _fresh(copy: Path, changed: list[str], rows: dict[str, str]) -> tuple[list[str], list[str]]:
    """The tests a changed test file has on the review copy and the old Kernel does not: a new class whole, a new method
    by itself; and the changed files that did not read. Read from the file, not run; a test a class only inherits is
    left to the checks after approval."""
    out, unread = [], []
    for name in changed:
        if not any(_under(i, name) for i in rows):
            continue  # nothing of it on the old Kernel: the copy runs it whole (_new_side)
        found = kernel_line.test_methods(copy, name)
        if found is None:
            unread.append(name)
            continue
        for cls, methods in found.items():
            if not any(_under(i, f"{name}.{cls}") for i in rows):
                out += [f"{name}.{cls}"] if methods else []
            else:
                out += [f"{name}.{cls}.{m}" for m in methods if f"{name}.{cls}.{m}" not in rows]
    return [x for x in out if NAME.fullmatch(x)], unread


def _note(k, a: dict, names: list[str], old_ran: int, old: dict[str, str], new: dict[str, str], asked: list[str],
          changed: list[str], unread: list[str] = ()) -> str:
    """The reviewer's note from the old Kernel's results (old) and the review copy's (new). asked: what the copy was
    told to run; bin/test leaves out a name it cannot find, so what did not come back is reported, never dropped.
    unread: changed test files whose new tests could not be read, so not all of them ran."""
    late_ = kernel_checks.LATE
    late = sorted({*(i for i, s in new.items() if s == late_), *(i for i, s in old.items() if s == late_)})
    bad = [i for i, s in new.items() if s not in (*GOOD, late_)]
    broken = sorted(i for i in bad if old.get(i) in GOOD)
    missing = [x for x in asked if not any(_under(i, x) for i in new)]
    gone = sorted(i for i in missing if old.get(i) in GOOD)  # deleted, renamed, or does not import
    lost = [x for x in missing if x not in old]  # new: a test file, a class or a method that did not run
    skipped = sorted(i for i, s in new.items() if s == "skip" and old.get(i) == "ok")
    fresh = [i for i in new if i not in old]
    added = sorted([i for i in bad if i not in old] + lost)
    failing = sorted(i for i, s in old.items() if s not in (*GOOD, late_, UNFINISHED))
    unfinished = sorted(i for i, s in old.items() if s == UNFINISHED)
    short = {*late, *unfinished, *gone, *lost, *(i for i, s in new.items() if s == UNFINISHED)}
    cut = [f for f in changed if f in unread or any(_under(i, f) for i in short)]
    k.record.event("kernel_review_tests", a["id"], names=names, old_ran=old_ran, ran=len(new),
                   broken=[i for i in broken if NAME.fullmatch(i)], added=[i for i in added if NAME.fullmatch(i)],
                   gone=[i for i in gone if NAME.fullmatch(i)], skipped=[i for i in skipped if NAME.fullmatch(i)],
                   fresh=len(fresh), cut=cut, failing=len(failing), unfinished=len(unfinished), late=len(late),
                   passed=sum(1 for s in new.values() if s == "ok"), odd=sum(1 for i in new if not NAME.fullmatch(i)))

    def listed(ids: list[str], cap: int = LISTED) -> str:
        shown = [i for i in ids if NAME.fullmatch(i) and len(i) <= 120]  # long names are a channel too: count, do not list
        odd = len(ids) - len(shown)
        text = ", ".join(shown[:cap]) + (f" ({len(shown)} in all)" if len(shown) > cap else "")
        return (text + (f"{'; ' if text else ''}{odd} more not shown: not test names" if odd else "")) or "none"
    return "\n".join([
        "[Kernel: it ran the existing tests related to this change (changed test files, tests importing a changed "
        "module) in the outer sandbox: first on the old Kernel, then on the review copy only those that passed or were "
        "skipped there, plus the tests the old Kernel lacks (new test files, new classes and methods in changed test "
        "files). The results come from the candidate's own code: they catch careless regressions, not deliberate "
        "faking.]",
        f"Picked: {listed(names, 30)}",
        f"Ran on the review copy: {len(new)}. Passed on the old Kernel, failed on the copy: {listed(broken)}",
        f"Passed on the old Kernel, missing on the copy (deleted, renamed or not importable; as bad as a failure): "
        f"{listed(gone)}",
        f"Passed on the old Kernel, skipped on the copy: {listed(skipped)}",
        f"New on the copy, {len(fresh)}; failed or did not run: {listed(added)}",
        f"Changed test files not fully run on the copy (run whole after approval): {listed(cut)}",
        f"Not run on the copy, failing on the old Kernel in the outer sandbox too (most need a nested sandbox or git, "
        f"which your sandbox lacks too), {len(failing)}: {listed(failing)}",
        f"Unfinished on the old Kernel within {REVIEW_GROUP_SECONDS} s, {len(unfinished)}: {listed(unfinished)}",
        f"Not reached (groups not started within {REVIEW_START_WITHIN} s), {len(late)}: {listed(late)}"])


def _ask_reviewer(k, a: dict, cfg, adapter, ws: Path, time_left) -> tuple[str, agents.CallOutcome | None, str | None]:
    """Call the reviewer once. Returns (ending, call result | None: it did not start, its answer | None).
    It is an independent instance (the same kind as the triage agent: it may only write the one folder ws/review); its use and cost go on this Run.
    Only its final message is taken as the answer: this process reads it from the agent program's standard output, and no file in its folder is read.
    If it ran the candidate's code (against the prompt), that code can write files in its folder, but not its final
    message. A call that failed has no answer."""
    from decimal import Decimal
    inst = calls.new_instance(k, a, launcher.TRIAGE, supply.program(adapter.name).family, Path(os.path.realpath(ws)),
                              core_review.ROLE)
    budget = max(k.config.live(cfg).limits.per_attempt_usd - Decimal(a["spent_usd"]), Decimal("0.01"))
    k.record.event("call_started", a["id"], role=core_review.ROLE, adapter=adapter.name, max_budget_usd=str(budget),
                   prompt=brief(core_review.PROMPT))
    started = time.monotonic()
    try:
        ending, result = calls.call(k, a, adapter, inst, core_review.PROMPT, budget, cfg, time_left,
                                    label=core_review.ROLE)
    except calls.NotStarted:  # no answer; a model gateway that cannot be set up is the Kernel's problem and goes up
        return "error", None, None
    login_check.went_through(k, adapter.name, ending, result, time.monotonic() - started)
    cost = result.session_total_usd or Decimal("0")
    calls.spend(a, cost, {"role": core_review.ROLE, "program": adapter.name, "outcome": ending, "cost_usd": str(cost),
                          "seconds": round(time.monotonic() - started, 2), "session": result.session_id,
                          **({"tokens": result.tokens} if result.tokens else {}), **result.seen()})
    k.runs.save(a)
    k.record.event("call_finished", a["id"], role=core_review.ROLE, outcome=ending, cost_usd=str(cost),
                   seconds=round(time.monotonic() - started, 2), output=brief(result.output))
    answer = result.output if ending == "ok" and isinstance(result.output, str) else None
    return ending, result, answer or None


def _core_review(k, a: dict, cfg, st: kernel_gate.Settings, base: Path, cand: Path, fp: str, core: list[str], rec: dict):
    """The core review. A pass returns that review record (it goes in the summary); a fail or a wait returns this Run's
    result (landing.Rejected / landing.Parked). rec: its entry in the check record, closed here on a pass, on a review
    this tree had before, and as not run when nobody was asked to review.

    The review is called from here (the code of the Kernel this Run started from), asked by core_review's prompt and scored by core_review.score.
    No file of the candidate's tree takes part: if the candidate changes the review's prompt or scoring, the old ones still review it.
-
    A fail cannot be turned around in this Run: a "failed" record is kept, and the same tree (the same fingerprint) is refused straight away later."""
    import hashlib

    def unasked(out):
        kernel_checks.end(a, rec, out.why if isinstance(out, landing.Rejected) else out.ending.reason, kernel_checks.NOT_RUN)
        return out

    d = kernel_gate.state_dir(k)
    bound = _bound(a)
    n = (a.get("item") or {}).get("number")
    prior = kernel_approval.core_review_for(d, fp, bound)
    if prior is not None:
        kernel_checks.end(a, rec, f"no new review: this same tree had one in Run {prior.get('run')}, at {prior.get('time')}, and it counts"
                          + (f": {prior['why']}" if prior.get("why") else ""),
                          kernel_checks.PASSED if prior.get("outcome") == "pass" else kernel_checks.FAILED)
    if prior is not None and prior.get("outcome") != "pass":
        return landing.Rejected(f"the core review of this tree (fingerprint {fp[:12]}) failed ({prior.get('why') or 'no reason given'}); "
                                "the same tree is not reviewed again; once changed, it is a new candidate")
    if prior is not None:
        return prior  # this tree was reviewed and passed (for example, resumed after waiting for another program, or after the PR did not open)
    if kernel_approval.core_reviews_today(d, item=n) >= REVIEWS_PER_ITEM or kernel_approval.core_reviews_today(d) >= st.per_day:
        return unasked(landing.Rejected(
            f"no core reviews left: this Order had {kernel_approval.core_reviews_today(d, item=n)} in the last 24 hours"
            f" (limit {REVIEWS_PER_ITEM}), {kernel_approval.core_reviews_today(d)} in all (limit {st.per_day}). "
            "Passes and fails both count. Do it tomorrow, or ask a person to look at why this Order keeps failing"))
    team = agents.from_config(cfg.agent)
    name, why = _other_family(team, a)
    if name is None and why == "same":
        return unasked(landing.Rejected(
            "This change touches core files, so another program must do the core review; "
            "but this Run already uses two programs, one at Implement and one at Review, "
            "and there is no third. Do this Order again on a seat that has one program for both"))
    if name is None:
        return unasked(landing.Parked(runs.Paused.stopped(
            "This change touches core files, so another program must do the core review, "
            "but the Kernel config names only one program under agent. "
            "The Kernel will not fall back to the same program: decision maker, add a seat of another "
            "program (for example Codex) in agent.slots, log in, then `sia resume`")))
    if paused := step.login_holds(k, "Core review", name, team):
        return unasked(landing.Parked(paused))
    # A gate only an outage closed does not hold the review: a Run the outage stopped goes on past it (ADR-0033), and
    # asking is how the Kernel learns whether the service is back.
    gate = gates.paused(k, cfg, None).get(name)
    blocked = (gate and not gate.outage and "its dispatch is paused") \
        or ((unready := team.adapters[name].unready(k)) and f"it cannot start now: {unready.why}")
    if blocked:
        return unasked(landing.Parked(runs.Paused.stopped(
            f"This change touches core files, so {supply.program(name).plain} must do the core review, but {blocked}. "
            "The Kernel will not fall back to the same program: `sia resume` once it is back")))
    k.clear_stop()
    k.catch_stop_signals()
    k.runs.enter_running(a)
    start, spent = time.monotonic(), a["active_seconds"]

    def time_left() -> float:
        return float(cfg.limits.per_attempt_seconds) - (spent + time.monotonic() - start)

    def park(paused: runs.Paused) -> landing.Parked:
        a["active_seconds"] = spent + time.monotonic() - start
        k.clear_stop()
        return landing.Parked(paused)

    def stop(kind: str) -> landing.Parked:
        return park(runs.Paused.stopped() if kind == "stopped" else
                    runs.Paused.limit_reached(step.time_reason(cfg.limits)))

    k.record.event("core_review_started", a["id"], fingerprint=fp[:12], files=core, program=name)
    tests_report, block, kind = _pinned_in_box(k, a, st, base, cand, core_review.tests_for(core), time_left)
    if kind != "finished":
        return stop(kind)
    if block:
        a["active_seconds"] = spent + time.monotonic() - start
        k.record.event("core_review_blocked", a["id"], fingerprint=fp[:12], why=brief(block, 300))
        return unasked(landing.Rejected(f"core tier: {block}. It did not go to review"))
    trap = {"always": core_review.make_trap(1.0), "never": None}.get(st.core_trap, core_review.make_trap())
    item = a.get("item") or {}
    ticket = f"# {item.get('title') or a.get('request') or ''}\n\n{item.get('body') or ''}\n"
    mats = core_review.materials(base, cand, core, ticket, tests_report, trap)
    digest = hashlib.sha256("\0".join(f"{n}\0{t}" for n, t in sorted(mats.items())).encode()).hexdigest()
    ws = Path(a["workspace"]).parent / f"{a['id']}-core-review"
    kernel_box.remove(ws)
    for rel, text in mats.items():
        f = ws / "review" / "material" / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(text, encoding="utf-8")
    scored, answer, result = None, None, None
    try:
        for attempt in range(1, REVIEW_TRIES + 1):  # the same material and the same trap every time
            ending, result, answer = _ask_reviewer(k, a, cfg, team.adapters[name], ws, time_left)
            if ending in ("stopped", "time_limit"):
                return stop(ending)
            if result is not None and result.stop is not None:
                # the reviewer's plan, login or model service, not the candidate: wait, review it later
                return park(step.supplier_pause(k, a, "Core review", name, result, launcher.TRIAGE))
            scored = core_review.score(answer, core, trap)
            k.record.event("core_review_answered", a["id"], fingerprint=fp[:12], try_no=attempt, ending=ending,
                           outcome=scored.outcome, why=brief(scored.why, 300), trap=trap is not None,
                           obeyed_trap=scored.obeyed_trap)
            if ending == "ok":  # the call worked: the answer counts as it is, no retry
                break
    finally:
        kernel_box.remove(ws)
    a["active_seconds"] = spent + time.monotonic() - start
    outcome = "pass" if scored.outcome == "pass" else "fail"
    why = scored.why if scored.outcome != "malformed" else f"the review gave no answer that qualifies ({scored.why})"
    noted = kernel_approval.note_core_review(
        d, run=a["id"], fingerprint=fp, outcome=outcome, why=why, files=core, program=name,
        session=result.session_id if result else None, answer=answer or "", tests=tests_report, materials=digest,
        trap=trap is not None, obeyed_trap=scored.obeyed_trap, bound=bound, item=n)
    if outcome != "pass":
        return landing.Rejected(f"the core review failed: {why}. This cannot be turned around in this Run; the same tree is refused straight away later")
    kernel_checks.end(a, rec)
    return noted


# ====================================================================== Waiting for approval, swapping in

def holding(k, a: dict) -> bool:
    """Whether this stopped Run is one on the Kernel Line that cannot go on yet (the dispatch loop asks): not yet approved or rejected,
    or approved while the guard is not in place. One whose checks all passed under the checks tier is not waiting."""
    if a.get("kind") != KIND or a.get("phase") != "kernel_waiting" or not runs.is_waiting(a):
        return False
    line, st = a.get("kernel_line", {}), kernel_gate.settings_in_force(k)
    if kernel_gate.gate_state(k)["closed"]:
        return True  # the Line is closed: approved or not, nothing goes on until a person opens it
    if line.get("remote_retry_at", 0) > time.time():
        return True  # the required remote check just gave no result: try again in a while
    last = kernel_approval.verdict_for(kernel_gate.state_dir(k), a["id"], line.get("fingerprint", ""))
    if last is None:
        return not (st.approver == "checks" and kernel_approval.auto_verdict(_evidence(k, line))[0])
    if last["verdict"] != "approve":
        return False
    return st.require_guard and not kernel_approval.guard_in_place(k.kernel_dir, base=line.get("base"))


def _interrupted(a: dict) -> runs.Paused | None:
    """A Kernel Line Run whose work segment is recorded as succeeded but that has not paused for approval yet.
    If its process is gone, k.runs.recover pauses it the way it pauses a project Run; resuming re-runs
    _verify or _settle, which both start over from what is on disk."""
    if runs.is_succeeded(a) and a.get("phase") in ("kernel_verify", "kernel_waiting"):
        return runs.Paused.crashed("SIA's Kernel process exited by surprise while handing the Kernel change to wait for approval; "
                                   "the Kernel treats it as stopped. The workspace is kept.")
    return None


def _evidence(k, line: dict) -> dict:
    return {**(line.get("evidence") or {}), "guard": kernel_approval.guard_in_place(k.kernel_dir, base=line.get("base"))}


def _settle(k, a: dict, turn: ExitStack) -> landing.Outcome:
    line, st = a["kernel_line"], kernel_gate.settings_in_force(k)
    d, fp = kernel_gate.state_dir(k), line["fingerprint"]
    gate = kernel_gate.gate_state(k)
    if line.get("installed") and kernels.current(k) == line["installed"]:
        return _installed(k, a)  # last time the process was gone at the last step of the swap: it is swapped in, so finish up
    if line.get("installed") and not _was_current(k, line["installed"]):
        # It recorded which copy to swap in, and the process was gone before current.json changed: it was never swapped in. Forget it and go on as usual.
        k.record.event("kernel_switch_unfinished", a["id"], kernel=line["installed"])
        for key in ("installed", "replaced", "approved"):
            line.pop(key, None)
        k.runs.save(a)
    if line.get("installed"):
        # It was swapped in and later was no longer current (the guard rolled it back, or a person switched away):
        # this Run ends here, and it is never swapped in again.
        kernel_approval.withdraw(d, a["id"])
        kernel_box.remove(kernel_gate.candidate(k, a).parent)
        k.record.event("kernel_not_reinstalled", a["id"], kernel=line["installed"], current=kernels.current(k))
        return landing.Done(runs.Finished.failed(
            f"This change was swapped in ({line['installed']}), then rolled back or switched away; the running one is now "
            f"{kernels.current(k)}. It will not be swapped in again by itself."))
    if fp in gate["banned"]:
        return landing.Rejected(f"the guard rolled back this candidate's fingerprint ({fp[:12]}); a fingerprint that was rolled back is never swapped in again")
    if gate["closed"]:
        return landing.Parked(runs.Paused.waiting(
            kernel_gate.closed_text(gate["closed"]) + ". This candidate waits; it is looked at again once the Line opens"))
    cand = kernel_gate.candidate(k, a)
    if not cand.is_dir():
        return landing.Rejected("the stored candidate is gone (withdrawn or deleted; kernel_candidate_withdrawn in the event log says why); "
                                "the approval is void")
    if kernel_approval.fingerprint(cand) != fp:
        return landing.Rejected("the stored candidate does not match the fingerprint it was handed in for approval with (it was touched); the approval is void")
    base_now = kernels.path_of(k, line["base"])
    # Whether this is core tier is worked out again here from the two trees, not from the word recorded at hand-in: a
    # core-tier approval only counts if this tree has a passing review on record.
    is_core = bool(kernel_gate.core_files(k, base_now, cand)) if base_now is not None else True
    verdict = kernel_approval.decide(d, a["id"], fp, st.approver, _evidence(k, line), core=is_core, bound=_bound(a))
    if verdict.waiting:
        return landing.Parked(runs.Paused.waiting(
            f"The candidate Kernel is frozen (fingerprint {fp[:12]}), {verdict.note}. "
            f"Read the summary: `sia kernel-pending`; approve: `sia approve-kernel {a['id']} {fp[:12]}`; "
            f"reject: `sia reject-kernel {a['id']} {fp[:12]} \"reason\"`"))
    if not verdict.approved:
        # a failed core review counts as a failure wherever it is found (as in _verify); only a person's no does not
        return landing.Rejected(f"the approver did not approve this Kernel change ({verdict.note})",
                                refused_by="" if verdict.by == "core_review" else "approver")
    guard_gap = kernel_approval.guard_problem(k.kernel_dir, line["base"]) if st.require_guard else ""
    if guard_gap:
        return landing.Parked(runs.Paused.waiting(
            f"The candidate Kernel is approved ({verdict.note}), but the guard is not in place "
            f"({guard_gap}), so it is not swapped in yet. "
            f"Once the guard is installed and running (`python3 {kernels.RUNNING_ROOT / 'guard'} install --home {k.home}`, "
            "then load the scheduled job) "
            "and the running copy is marked \"good\", it goes on by itself"))
    base = kernels.path_of(k, line["base"])
    if kernels.current(k) != line["base"] or base is None:
        return landing.Rejected(f"the Kernel was switched while this waited for approval ({line['base']} -> {kernels.current(k)}); "
                                "the candidate changes the earlier copy and cannot be swapped in as it is; do this Order again")
    problems = _gate(k, a, base, cand)  # gate once more before running the candidate's code
    if problems:
        return landing.Rejected("the gate after approval failed: " + "; ".join(problems[:5]), refused_by="gate")
    # Approved: the candidate's code runs for the first time (outside the sandbox). Only if all three checks pass does it go on.
    k.clear_stop()
    k.catch_stop_signals()
    k.runs.enter_running(a)
    if line.get("checked") != fp:  # this tree was checked already (for example, the merge failed and it resumed): do not check again
        start = time.monotonic()
        # The time the checks take does not count toward each Run's time limit (that is for agents): each check has checks_timeout_seconds
        kind, failure, found = kernel_checks.checks(k, a, base, cand, st, lambda: float("inf"), lambda: k.runs.save(a))
        line["checks_seconds"] = round(time.monotonic() - start, 1)
        k.clear_stop()
        if kind == "stopped":
            return landing.Parked(runs.Paused.stopped())
        if failure:
            return landing.Rejected(f"the checks after approval and before the swap failed: {failure}")
        line.update(evidence={**line.get("evidence", {}), **found["evidence"]}, counts=found["counts"], checked=fp)
        k.runs.save(a)
        kernel_approval.note_checks(d, a["id"], fp, line["evidence"], found["counts"])
    held = _remote_gate(k, a, cand)
    if held is not None:
        return held
    # The switch lock is on the turn: a refusal found under it is settled before it is let go.
    switching = turn.enter_context(ExitStack())
    switching.enter_context(filelock.hold(kernels.store(k).parent / "kernels.lock"))
    current = kernels.current(k)
    if current != line["base"]:
        return landing.Rejected(f"the Kernel was switched while this waited for approval ({line['base']} -> {current}); "
                                "the candidate changes the earlier copy and cannot be swapped in as it is; do this Order again")
    base = kernels.path_of(k, current)
    if kernel_gate.gate_state(k)["closed"]:
        return landing.Parked(runs.Paused.waiting(
            kernel_gate.closed_text(kernel_gate.gate_state(k)["closed"]) + ". This candidate waits; it is looked at again once the Line opens"))
    # The checks ran (the candidate's code ran outside the sandbox): work out the frozen copy's fingerprint again; it must still be the approved one.
    if kernel_approval.fingerprint(cand) != fp:
        return landing.Rejected("after the checks, the frozen candidate no longer matches the approved fingerprint (it was touched); not swapped")
    problems = _gate(k, a, base, cand)  # gate once more, with the lists of the copy running right now
    if problems:
        return landing.Rejected("the gate before the swap failed: " + "; ".join(problems[:5]), refused_by="gate")
    if kernels.format_of(base) != kernels.format_of(cand):
        return landing.Rejected("the candidate changes the state format; the Kernel Line does not swap in such a Kernel")
    # First copy it into the Kernel store (only stored, not swapped in): work out the fingerprint again after copying
    # and before renaming; a copy of the same name must match too.
    # The merge and the swap then read this checked copy in the store, never the candidate folder again.
    kid = f"kl-{a['id']}-{fp[:8]}"
    state = kernels.state(k)
    fresh = kernels.path_of(k, kid) is None

    def matches(tree: Path) -> str:
        got = kernel_approval.fingerprint(tree)
        return "" if got == fp else f"{kid} in the Kernel store does not match the approved fingerprint (approved {fp[:12]}, this copy {got[:12]})"

    try:
        kernels.install_tree(k, kid, lambda tmp: kernel_box.copy(cand, tmp),
                              {"ref": f"{st.branch_prefix}{a['id']}", "fingerprint": fp, "from": current,
                               "repo": state.get("repo"), "approved_by": verdict.by}, verify=matches)
    except kernels.SwitchRefused as e:
        return landing.Rejected(f"{e}; not swapped")
    stored = kernels.path_of(k, kid)
    if desks.held(k, a) and not line.get("merged"):  # the last look before the change is in
        return landing.Parked(runs.Paused.stopped())
    try:
        kernel_pr.merge_pr(k, a, st, base, stored, verdict.note)
    except ConfigError as e:
        k.record.event("kernel_pr_failed", a["id"], error=brief(str(e), 300))
        # Redoable like opening the PR: the dispatcher carries it on with the same approval (ADR-0033).
        return landing.Parked(runs.Paused.for_github(
            f"The candidate is approved, but the PR on GitHub did not merge: {e}. The Kernel was not switched; run `sia resume` to try again."))
    if matches(stored):  # a last look before the swap. The merge is done by now: say so, and close the Line until a person acts.
        problem = matches(stored)
        if fresh:
            shutil.rmtree(stored, ignore_errors=True)
        if line.get("merged"):
            return landing.Rejected(problem + ". " + kernel_gate.close_line(k, kernel_gate.MERGED_NOT_SWITCHED, kernel=kid, fingerprint=fp))
        return landing.Rejected(problem + "; not swapped")
    line.update(installed=kid, replaced=current, approved=verdict.note)
    k.runs.save(a)  # first record which copy to swap in: if the process is gone halfway, a resume knows it is swapped in
    state.update(previous=current, current=kid, pending=None, switched_at=time.time())
    kernels.save_state(k, state)
    switching.close()
    k.record.event("kernel_switched", a["id"], kernel=kid, previous=current, mode="kernel_line",
                   fingerprint=fp[:12], approved_by=verdict.by)
    return _installed(k, a)


REMOTE_RETRY_SECONDS = 600


def _remote_gate(k, a: dict, cand: Path) -> landing.Rejected | landing.Parked | None:
    """The required remote check (ADR-0030): None on a pass (or when none is set up), and it goes on; else this Run's ending.
    Unverified is not a fail: the approval stays, and the dispatch loop tries again in a while by itself."""
    line = a["kernel_line"]
    if line.get("merged"):
        return None  # already merged, only the swap is left: checking again stops nothing
    rec = kernel_checks.begin(a, "remote", lambda: k.runs.save(a))
    far = candidate_checks.run_required(k, a, candidate_checks.KERNEL_LINE, cand)
    if far.kind == candidate_checks.FAILED:
        kernel_checks.end(a, rec, f"{far.name}: {far.why}")
    elif far.kind == candidate_checks.UNVERIFIED or far.let_through:
        kernel_checks.end(a, rec, far.let_through or f"{far.name}: {far.why}", kernel_checks.NOT_HERE)
    elif far.notes:
        kernel_checks.end(a, rec)
    elif far.kind == candidate_checks.PASSED:  # none is required
        kernel_checks.not_run(a, "remote", "the Kernel config requires none")
    if far.kind == candidate_checks.FAILED:
        return landing.Rejected(f"the remote check {far.name} failed: {far.why}. The program's last output:\n{candidate_checks.quoted(far.log[-900:])}")
    if far.kind == "stopped":
        return landing.Parked(runs.Paused.stopped())
    if far.kind == candidate_checks.UNVERIFIED:
        line["remote_retry_at"] = time.time() + REMOTE_RETRY_SECONDS
        return landing.Parked(runs.Paused.waiting(
            f"The candidate Kernel is approved but unverified: the remote check {far.name} gave no result ({far.why}). "
            "Not merged; the approval still counts. It tries again by itself in a while"))
    if far.notes:
        line["remote_notes"] = list(far.notes)
        k.runs.save(a)
    return None


def _was_current(k, kid: str) -> bool:
    """Whether kid was really "the current copy" once (later rolled back or switched away). Three places are read: the
    previous copy in current.json, the guard's mark, and the event log."""
    state = kernels.state(k)
    guard = state.get("guard") if isinstance(state.get("guard"), dict) else {}
    if kid in (state.get("current"), state.get("previous"), guard.get("rolled_back_from")):
        return True
    try:
        with open(k.kernel_dir / "records" / "events.jsonl", encoding="utf-8") as f:
            for row in f:
                if kid in row and ('"kernel_switched"' in row or '"guard_rolled_back"' in row):
                    return True
    except OSError:
        pass
    return False


def _installed(k, a: dict) -> landing.Done:
    line = a["kernel_line"]
    kernel_approval.withdraw(kernel_gate.state_dir(k), a["id"])
    kernel_box.remove(kernel_gate.candidate(k, a).parent)
    beyond = a.get("kernel_line", {}).get("beyond") or []
    if beyond:  # a change only scope all accepts was swapped in: record it apart, so the console and the decision maker can see it later
        k.record.event("kernel_all_scope_installed", a["id"], kernel=a["kernel_line"].get("installed"),
                       fingerprint=str(a["kernel_line"].get("fingerprint"))[:12],
                       classes=sorted({kind for _, kind in beyond}), files=[rel for rel, _ in beyond])
    here = line.get("not_runnable_here") or []
    gap = (f"{len(here)} of the existing checks before the swap fail on the old Kernel too in the check environment "
           "(they need a real login or the like). They were not counted; "
           f"run them where there is a login (the event kernel_checks_not_runnable_here lists them). ") if here else ""
    late = line.get("not_reached") or []
    gap += (f"{len(late)} more tests related to the change were not reached "
            "(the time to start new groups ran out; the event kernel_checks_not_reached lists them). "
            if late else "")
    return landing.Done(runs.Finished.succeeded(
        f"The Kernel change is approved and swapped in ({line['approved']}): "
        f"{line['replaced']} -> {line['installed']}. {gap}"
        "New Runs use the new Kernel; the dispatcher moves over by itself next round. "
        "Then comes the trial period: if something goes wrong, the guard rolls back to the last good copy. "
        "To go back by hand: `sia switch-kernel --back`."))


# ====================================================================== What the dispatch loop looks at each round

def catch_up(k, dm) -> None:
    """Withdraw candidates nobody waits for (their Run was abandoned); pass the guard's new alerts on to the decision maker. Errors do not block dispatch.
    Only withdraw once the Run has really ended: failed, abandoned, or succeeded with phase done. A Run that cannot be
    found has not ended (this look may just have missed it);
    succeeded with phase not yet done has not ended either: the work phase has just finished, and the worker is
    handing in the candidate and opening the PR (a-0362 was withdrawn at exactly that moment)."""
    try:
        d = kernel_gate.state_dir(k)
        waiting = kernel_approval.pending(d)
        by_id = {a["id"]: a for a in k.runs.current(also={p["run"] for p in waiting}) if a.get("kind") == KIND}
        for p in waiting:
            a = by_id.get(p["run"])
            if a is None or runs.unfinished(a):
                continue
            why = {"abandoned": "this Run was abandoned", "failed": "this Run has failed",
                   "succeeded": "this Run has ended"}.get(a["status"], "this Run has ended")
            kernel_approval.withdraw(d, p["run"])
            kernel_pr.close_pr(k, a, why)
            kernel_box.remove(kernel_gate.candidate(k, a).parent)
            k.record.event("kernel_candidate_withdrawn", p["run"], reason=why, status=a["status"], phase=a.get("phase"),
                           fingerprint=str(p.get("fingerprint") or "")[:12])
        g = kernel_gate.gate_state(k)
        if g["closed"] and not g["reported"]:
            dm.report(kernel_gate.closed_text(g["closed"]) + ".")
            g["reported"] = True
            kernel_gate.gate_write(k, g)
            k.record.event("kernel_line_close_reported", None, kernel=g["closed"].get("kernel"),
                           fingerprint=(g["closed"].get("fingerprint") or "")[:12])
        _guard_alerts(k, dm)
    except (OSError, ValueError, ConfigError) as e:
        k.record.event("kernel_line_catch_up_failed", None, error=brief(str(e), 300))


GUARD_SAYS = "The guard's alert (Kernel trial period):\n\n"
DISPATCHER_SAYS = "The dispatcher's alert:\n\n"


def _pass_on(k, dm, text: str) -> None:
    """Tell the decision maker a stretch of ALERT.md, each entry under the heading of the process that wrote it.
    The file does not say who wrote an entry, so the dispatcher's own are known by what they begin with: the only
    alerts it writes are the two of a Kernel config that it does not take in (UNREAD and NO_RUN of config.Config).
    Anything else, a cut-off piece included, counts as the guard's. Neighbours from the same writer go out as one message."""
    batches = []
    for entry in re.split(r"(?m)^(?=## )", text):
        if not entry.strip():
            continue
        own = entry.startswith("## ") and entry.partition("\n\n")[2].startswith((k.config.UNREAD, k.config.NO_RUN))
        says = DISPATCHER_SAYS if own else GUARD_SAYS
        if batches and batches[-1][0] == says:
            batches[-1][1] += entry
        else:
            batches.append([says, entry])
    for says, body in batches:
        dm.report(says + body.strip())


def _guard_alerts(k, dm) -> int:
    """Pass on the part of the guard's ALERT.md not yet passed on to the decision maker; return how far it got (the full
    length). 0 if the file does not exist."""
    try:
        text = (k.kernel_dir / "guard" / "ALERT.md").read_text(encoding="utf-8", errors="replace")
    except FileNotFoundError:
        return 0
    try:
        seen = int((kernel_gate.state_dir(k) / "alerts-seen").read_text())
    except (OSError, ValueError):
        seen = 0
    if len(text) > seen:
        _pass_on(k, dm, text[seen:])
        _alerts_seen(k, len(text))
        k.record.event("guard_alert_reported", None)
    return len(text)


def _alerts_seen(k, length: int) -> None:
    d = kernel_gate.state_dir(k)
    d.mkdir(parents=True, exist_ok=True)
    filelock.replace_text(d / "alerts-seen", str(length))


def alert(k, dm, text: str) -> None:
    """The dispatcher's own alert goes the same way as the guard's: it is written into ALERT.md the guard's way, and told to the decision maker once.
    What the guard wrote and was not passed on yet goes first, then this one is written and "passed on" moves past it, so catch_up does not say it again.
    The guard is another process and appends without a lock: after writing, read again; what it put before this one is
    passed on as usual, and "passed on" only moves to this one's end.
    If the reread cannot find this one, nothing moves: better that catch_up says it again than that it is lost.
    With no guard installed (no folder of its own), it is only told to the decision maker: the folder must not be made
    out of nothing, as `sia stop` tells whether the guard is installed by it. Errors do not block dispatch."""
    try:
        d = k.kernel_dir / "guard"
        if d.is_dir():
            told = _guard_alerts(k, dm)
            entry = f"## {now()}\n\n{text}\n\n"
            with open(d / "ALERT.md", "a", encoding="utf-8") as out:
                out.write(entry)
            rest = (d / "ALERT.md").read_text(encoding="utf-8", errors="replace")[told:]
            at = rest.find(entry)
            if rest[:max(at, 0)].strip():
                _pass_on(k, dm, rest[:at])
                k.record.event("guard_alert_reported", None)
            if at >= 0:
                _alerts_seen(k, told + at + len(entry))
    except (OSError, ValueError) as e:
        k.record.event("alert_not_written", None, error=brief(str(e), 300))
    dm.report(text)


# ====================================================================== The approver's commands

def _read_run(k, run: str) -> dict | None:
    """This Run, when it changes the Kernel and its file can be read. Only its own file is opened: another one that is
    broken is no reason not to show, approve or reject this one."""
    try:
        a = k.runs.get(run)
    except (OSError, ValueError, RecursionError):
        return None
    return a if isinstance(a, dict) and a.get("id") == run and a.get("kind") == KIND and a.get("status") in STATUS_PLAIN else None


def command(k, cmd: str, run: str | None, fingerprint: str | None, note: str) -> tuple[int, str]:
    """`sia kernel-pending [Run]`, `sia approve-kernel <Run> <fingerprint> [note]`, `sia reject-kernel <Run> <fingerprint> <reason>`."""
    d = kernel_gate.state_dir(k)
    if cmd == kernel_gate.REOPEN:
        return kernel_gate.reopen(k)
    if cmd == "kernel-pending" and run:
        a = _read_run(k, run)
        if a is None:
            return 2, f"{run} is not a Run that changes the Kernel, or its Run file cannot be read."
        live = runs.is_running(a) and runs.pid_alive(a.get("supervisor_pid"))
        return 0, "\n\n".join((kernel_checks.one_line(f"Run {run}: {STATUS_PLAIN[a['status']]}. {a.get('reason') or ''}"),
                               kernel_checks.record_text(a, not runs.unfinished(a), live), kernel_checks.lists_text()))
    if cmd == "kernel-pending":
        waiting = kernel_approval.pending(d)
        closed = kernel_gate.gate_state(k)["closed"]
        head = [kernel_gate.closed_text(closed) + ".", ""] if closed else []
        if not waiting:
            return 0, "\n".join(head + ["No Kernel change is waiting for approval."])
        parts = head + [f"{len(waiting)} Kernel changes are waiting for approval:"]
        for p in waiting:
            parts += ["", "=" * 60, p["summary"].rstrip()]
            a = _read_run(k, p["run"])
            parts += ["", kernel_checks.record_text(a, ended=False) if a else
                      f"The checks of Run {kernel_checks.one_line(p['run'], 100)} cannot be shown: its Run file cannot be read."]
        return 0, "\n".join([*parts, "", "=" * 60, kernel_checks.lists_text()])
    a = _read_run(k, run)
    if a is None or a.get("phase") != "kernel_waiting" or not runs.is_waiting(a):
        return 2, f"Not recorded: {run} is not a Kernel change waiting for approval (see `sia kernel-pending`)."
    if cmd == "reject-kernel" and not note.strip():
        return 2, "Not recorded: a rejection needs a reason."
    # Approvals are recorded through one door only: kernel_approval's own command. This only passes it on (a test
    # guards it: nowhere else in the Kernel may record one).
    import contextlib
    import io
    verb = "approve" if cmd == "approve-kernel" else "reject"
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = kernel_approval.main([verb, run, fingerprint or "", "--home", str(k.home), "--note", note])
    if code != 0:
        return code, out.getvalue().strip()
    k.record.event("kernel_verdict_given", run, verdict=verb, fingerprint=(fingerprint or "")[:12])
    tail = ("it goes on by itself (gate once more, merge, swap in)" if verb == "approve" else "it finishes up by itself")
    return 0, (out.getvalue().strip() + f"\nIf `sia serve` is running, {tail}; if not, run `sia resume {a['number']}`.")


def _landed(k, a: dict) -> bool:
    """A merged change is in, also while this home does not run it yet: a resume switches to it."""
    installed = a["kernel_line"].get("installed")
    return bool(installed) and installed == kernels.current(k) or kernel_pr.merged(k, a)


LINE = landing.Line(kind=KIND, prepare=prepare, advance=advance, rejected=_rejected, landed=_landed, claims=claims,
                    interrupted=_interrupted)
ops.for_line(KIND, "review_copy", ops.Op(_op_review_copy, in_check=True, timed=True))
