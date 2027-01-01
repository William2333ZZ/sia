"""The version swap flow (protected Kernel, ADR-0005; Order #13).

A Run has four segments. The segment is kept in the Run state's phase, so a stopped Run resumes from where it stopped:

1. work: the work copy is a fresh copy of the current version, plus the read-only files the Kernel puts in, so it is a
   whole project (prepare; ADR-0014). The Workflow uses the current version's code. When the Workflow says "done,
   success", the Kernel copies the work copy into a candidate, outside the current version.
   - It touched a file the Kernel owns: the swap is refused.
   - It is the same as the current version: there is no candidate, and the current version stays.
   - The reviewer gave no change note, in change-note.md or in its passing verdict (blank does not count): the swap is
     refused, with no checks.
2. verify (deterministic checks, cheap, first): the Kernel's structure checks, and all the candidate's own checks
   run in the sandbox (kernel/candidate_checks.py). A fail refuses the swap.
3. check (the self-change check, costs plan usage, last): in another workspace (work/<Run>-check), the candidate's own
   Workflow calls agents as usual to do the Kernel's fixed standard self-change task (kernel/self_check.py), and the
   Kernel scores it. This segment's usage, time and stops count in the same Run, and the supervisor manages them as
   usual.
4. A pass swaps it in: the candidate is stored as a new version and becomes the current version. A fail drops the
   candidate, keeps the current version as it is, and explains the fail in plain words.

Its process can be killed at any moment, and then another one goes on from the record (tests/landing_crashes.py kills it
at each thing that it changes on the disk). So the record is saved only when all it speaks of is there, and nothing that
the record before it speaks of goes until then.

Roll back: one command switches the current version to any older version and keeps a record. No old version is deleted.

Two parts of spec #1's verification are not here: the reviewer's code review and the implementer's tests (the
Workflow, Order #14), and the decision maker's checks (A and B, Order #18).
The commands SIA writes come with a swap and go with a roll back: the Kernel always runs the current version's entry
(kernel/own_commands.py, ADR-0015).
Each Run's PR on GitHub (opened when it queues for the swap, merged on the swap, closed when not swapped in, noted on a
roll back) is published by kernel/publish.py (ADR-0018). A failed publish blocks no step here.
"""

from __future__ import annotations

import json
import re
import shutil
from contextlib import ExitStack, contextmanager
from pathlib import Path

import os
import time

from kernel import (candidate_checks, filelock, kernels, landing, merge, ownership, processes, publish, review_copy,
                    runs, sandbox_run, self_check, step, versions)
from kernel.records import brief

# "Someone else's change is gone" has its own count (lesson of a-0064): even when merge conflicts used up the hand-backs
# (landing.MAX_HAND_BACKS), it is handed back at least once, so the reviewer can confirm each line.
MAX_OVERWRITE_HAND_BACKS = 2
# A candidate that touches only these "inert paths" skips the self-change check (#90): research notes cannot break SIA.
# Docs the instances read as rules (GLOSSARY.md, CODING_STANDARDS.md, docs/agents/**) and all code and tests do not
# count.
INERT_PREFIXES = ("docs/research/",)


def hand_backs(a: dict) -> int:
    """How many times this Run was handed back in all (both kinds): new workspaces and history numbers are told apart
    by it."""
    return a.get("merge_rounds", 0) + a.get("overwrite_rounds", 0)

# The code of each check in candidate_checks.ORDINARY. This file makes them only through here, so the list is what runs.
CHECKS = {"ownership": candidate_checks.ownership_problems, "structure": candidate_checks.structure_problems,
          "own_tests": candidate_checks.run, "self_change": self_check.verify}
assert tuple(CHECKS) == tuple(c.name for c in candidate_checks.ORDINARY)  # one missing or extra and this module cannot be imported

CHANGE_NOTE = "change-note.md"  # the change note the reviewer writes at the review area's root (spec #1: the reviewer writes it)


def store(kernel) -> versions.VersionStore:
    return versions.VersionStore(kernel.kernel_dir)


@contextmanager
def _installing(kernel):
    """Whoever stores a version holds this lock. When the process that stored the newest one was killed before its Run's end was
    on record, whoever comes next puts that version in use and has it published. Else the next version would stand on the one
    before, or be published first."""
    with filelock.hold(kernel.kernel_dir / "state" / "install.lock"):
        st = store(kernel)
        newest = (st.numbers() or [0])[-1]
        left = next((a for a in kernel.runs.current() if runs.unfinished(a) and a["id"] == st.made_by(newest)), None)
        if left:
            st.set_current(newest)
            publish.installed(kernel, left, newest, send=False)
        yield


def prepare(kernel, a: dict, cfg) -> None:
    """Before a new Run starts: make sure the version store has a version, and the one of this Kernel when nobody changed it
    in this home. Then copy the current version into the work copy. Every Run starts here (landing.start). A project Run
    or a Kernel Line Run then has its Line replace the work copy."""
    st = store(kernel)
    def build(dest: Path) -> None:
        ownership.build_seed(dest, cfg.sia_code_dir)
    with _installing(kernel):  # another Run's version can come in at the same moment
        seed = st.bootstrap(build) or st.follow(build)
        if seed:
            kernel.record.event("seed_version_stored", None, version=seed, change_note=st.meta(seed)["change_note"])
            publish.came_with_the_kernel(kernel, seed, st.tree(seed))
    publish.flush(kernel)  # publish what could not reach GitHub before; a failed publish does not block the start
    ws = Path(a["workspace"])
    base = st.current()
    st.fresh_copy(ws / "impl", base)
    a["kernel_visible"] = ownership.overlay(ws / "impl")  # whether a candidate touched Kernel files is judged by this
    (ws / "review").mkdir(parents=True)
    a.update(phase="work", base_version=base, code_dir=str(st.tree(base) / "sia"))


def _kernel_visible(kernel, a: dict) -> dict[str, str]:
    """The Kernel's read-only files put into the work copy at the start. Older records did not keep them: use the ones
    in
    the work copy's starting point (the baseline) the Kernel keeps, which is what was put in at the start. If the
    baseline
    lacks one, use this Run's Kernel copy from its start (if #88 recorded it), and only then the current one."""
    if isinstance(a.get("kernel_visible"), dict):
        return a["kernel_visible"]
    base = review_copy.baseline_dir(kernel, a)
    return ownership.visible_of(base if base.is_dir() else kernels.code_root(kernel, a))


def advance(kernel, a: dict, cfg, team, turn: ExitStack) -> landing.Outcome:
    """Carry one of SIA's own Runs on from its phase (kernel/landing.py drives it and settles the outcome)."""
    if a.get("phase", "work") == "work":
        ended = landing.work(kernel, a, cfg, team)
        if not runs.is_pending(a) and not runs.is_succeeded(a) and a.get("published"):
            # The implementer's rework segment failed: this Run ends here, and its PR is closed with the reason.
            publish.closed(kernel, a, a["reason"])
            kernel.runs.save(a)
        if not runs.is_succeeded(a) or "base_version" not in a:
            return ended
        st = store(kernel)
        ws = Path(a["workspace"])
        try:
            candidate = st.stage(a["id"], ws / "impl")
        except versions.NotPlain as e:
            return landing.Rejected(str(e))
        unseen = review_copy.done_gate(kernel, a, candidate)  # this copy is what gets installed, not the work copy: check again
        if unseen:
            return landing.Rejected(unseen.rstrip("。."))
        baseline = _kernel_visible(kernel, a)
        owned = CHECKS["ownership"](candidate, baseline)
        if owned:
            # It touched a Kernel file: hand it back to the implementer first (the shared hand-back cap); refuse only
            # if it still does after one hand-back.
            if a.get("kernel_files_handed_back") or a.get("merge_rounds", 0) >= landing.MAX_HAND_BACKS:
                return landing.Rejected(owned + (" (sent back to Implement once already, and it still touched them)"
                                                 if a.get("kernel_files_handed_back") else ""))
            kernel.record.event("kernel_files_handed_back", a["id"], reason=brief(owned, 300))
            a["kernel_files_handed_back"] = True
            _hand_back(kernel, a, st, candidate, a["base_version"],
                       f"Kernel note: this change touches the Kernel's files. {owned.rstrip('.')}. SIA cannot change those. "
                       "The implementation area is as you handed it in. Undo the changes to these files (SIA's own decision "
                       "records are numbered from 1001, for example docs/adr/1001-my-decision.md), keep the rest, and hand it "
                       "to the reviewer again. If it happens once more, the Kernel refuses the change.", "merge")
            return landing.Again()
        ownership.strip(candidate, baseline)
        if st.same_as(candidate, a["base_version"]) and hand_backs(a):
            # After a merge conflict was handed back, none of this Run's own changes are left: the Order was not done,
            # so it must not show as a success (ADR-0016).
            return landing.Rejected("After the merge conflict was sent back to Implement, none of this Run's own "
                                    "changes are left. The Order was not done")
        if st.same_as(candidate, a["base_version"]):
            kernel.record.event("no_candidate", a["id"], version=a["base_version"])
            return landing.Done(runs.Finished.succeeded(a["reason"] or "Done"),
                                ended.text + f"\nThe work copy has no change from the current version, so there is no candidate. "
                                             f"The current version stays as it is: version {a['base_version']}.")
        pending = a.pop("overwrite_pending", None)
        if pending:  # the hand-back listed someone else's lost lines: the Kernel lets them go only after the reviewer confirmed each one
            check = _read_note(ws, f"review/{OVERWRITE_CHECK}")
            if check:
                confirmed = a.setdefault("overwrite_confirmed", {})
                for rel, lines in pending.items():
                    confirmed[rel] = sorted(set(confirmed.get(rel, [])) | set(lines))
                kernel.record.event("overwrite_confirmed", a["id"], paths=sorted(pending), note=brief(check, 300))
        note = review_copy.change_note(a)
        if not note:
            return landing.Rejected(f"No change note: the Review station left none in its {CHANGE_NOTE}, and its verdict carries none. "
                                    "The Kernel refuses to swap in a candidate with no change note")
        a.update(phase="verify", change_note=note, work_calls=len(a["calls"]))
        rounds = hand_backs(a)
        publish.candidate(kernel, a, f"It was sent back to Implement (time {rounds}) and passed Review again" if rounds
                          else "It passed Review and queues for the swap", reworked=bool(rounds))
        kernel.runs.save(a)
    if a["phase"] == "check" and (number := version_of(kernel, a)):  # its process was gone right after the swap, or in it
        with _installing(kernel):
            _installed(kernel, a, number)
        publish.flush(kernel)
        return landing.Recorded()
    if a["phase"] not in ("verify", "check"):
        return landing.Stuck()
    # merge -> candidate checks -> self-change check -> swap: one Run at a time goes through this; the rest queue in
    # order of arrival (#39 addendum).
    # Nobody else swaps the current version meanwhile, so each Run is checked at most once (except one a merge
    # conflict handed back).
    # The turn is held until the outcome is settled, and left before a hand back starts over.
    if not turn.enter_context(_landing_turn(kernel, a)):
        return landing.Parked(runs.Paused.stopped())
    return _land(kernel, a, cfg, team, turn)


def _land(kernel, a: dict, cfg, team, turn: ExitStack) -> landing.Outcome:
    """When this Run's turn comes: merge onto the current version of that moment, check again, then swap in.
    landing.Again means start over."""
    st = store(kernel)
    _take_merged(st.candidates / a["id"], a)
    with _installing(kernel):
        current = st.current()
    if current != a["base_version"]:
        outcome = _catch_up(kernel, a)
        if outcome is not None:
            return outcome
        if a["phase"] == "work":
            return landing.Again()
    if a["phase"] == "verify":
        outcome = _verify(kernel, a, cfg)
        if outcome is not None:  # stopped, refused, or the checks after the merge failed and it was handed back
            return outcome
    if a["phase"] != "check":
        return landing.Stuck()
    if a.get("inert"):  # only research notes changed (#90): no self-change check, swap it in straight away
        publish.note(kernel, a, "Self-change check: not done. This version changes only research notes (docs/research/) "
                                "since the version it started from, which cannot break SIA.")
        return _install_in_turn(kernel, a, turn)
    # The check segment is never the end of the Run: installing (or refusing) it writes the ending.
    ended = landing.close(kernel, a, step.run_segment(kernel, a, cfg, team), more=True)
    if runs.is_pending(a):
        return ended  # stopped or at a limit: resume carries on with the check
    if not runs.is_succeeded(a):
        failure = f"It did not finish: {a['reason']}"
    else:
        failure = CHECKS["self_change"](kernel, a)
        if failure is None:
            return landing.Parked(runs.Paused.stopped())
    if failure:
        why = f"The self-change check failed. The new version did the Kernel's standard self-change task. {failure.rstrip('。.')}" + _check_calls(a)
        if _hand_back_after_merge(kernel, a, why):
            return landing.Again()
        return landing.Rejected(why)
    publish.note(kernel, a, "Self-change check: passed (the new version called its programs as usual and finished the Kernel's standard self-change task).")
    return _install_in_turn(kernel, a, turn)


# ---------------------------------------------------------------- queue for the swap (ADR-0016)

@contextmanager
def _landing_turn(kernel, a: dict):
    """Queue until it is this Run's turn for "merge -> check -> swap". yield True means its turn came, False means it
    was
    stopped while queuing (the caller ends it as a stop; resume queues again). The queue is kept in
    kernel/state/landing.json in order of arrival. A process ahead in the queue that exited by accident is dropped, so
    it cannot block the queue. Time in the queue does not count in the Run's run time."""
    line_file = kernel.kernel_dir / "state" / "landing.json"
    me = processes.name({"attempt": a["id"]}, "pid", os.getpid())
    # One that a merge handed back and that passed review again goes to the front (after the one going through now and
    # after other priority ones), so the same file cannot keep cutting in and it never catches up (lesson of a-0064).
    # Limits stay.
    if a.get("landing_priority"):
        me["priority"] = True

    def update(add: bool = False, leave: bool = False) -> list[dict]:
        with filelock.rewriting(line_file,
                                lambda: json.loads(line_file.read_text()) if line_file.exists() else []) as line:
            line[:] = [e for e in line if e == me or (e["attempt"] != a["id"] and processes.there(e, "pid"))]
            if add and me not in line:
                if me.get("priority") and line:
                    at = 1  # do not push in front of the one going through now
                    while at < len(line) and line[at].get("priority"):
                        at += 1
                    line.insert(at, me)
                    kernel.record.event("landing_priority", a["id"], ahead=[e["attempt"] for e in line[:at]])
                else:
                    line.append(me)
            if leave:
                line[:] = [e for e in line if e != me]
            return line

    kernel.clear_stop()  # an earlier stop that nobody took does not apply to this one
    kernel.catch_stop_signals()
    line = update(add=True)
    try:
        if line[0] != me:
            kernel.runs.enter_running(a, in_line=True)
            kernel.record.event("landing_queued", a["id"], ahead=[e["attempt"] for e in line[:line.index(me)]])
            while line[0] != me and not kernel.stop_requested():
                time.sleep(sandbox_run.POLL_SECONDS)
                line = update()
            a.pop("in_line", None)
            if line[0] != me:
                kernel.clear_stop()
            else:
                kernel.runs.save(a)
                kernel.record.event("landing_turn", a["id"])
        yield line[0] == me
    finally:
        update(leave=True)

def _install_in_turn(kernel, a: dict, turn: ExitStack) -> landing.Outcome:
    """Swap in. Normally this Run was merged onto the current version when its turn came (_land), so it swaps in here.
    If
    the current version was rolled back during the checks (`sia rollback`), it merges again and restarts from the checks
    (landing.Again). If it overwrites a change another Run swapped in, the swap is refused."""
    st = store(kernel)
    staged = st.candidates / a["id"]
    candidate = staged / "tree"
    # The install lock is on the turn: a refusal found under it is settled before it is let go.
    installing = turn.enter_context(ExitStack())
    installing.enter_context(_installing(kernel))
    current = st.current()
    if current != a["base_version"]:
        installing.close()
        return _catch_up(kernel, a) or landing.Again()  # Again: merged, restart from the checks; or no merge, handed back to the implementer
    first = a.get("first_base", current)
    lost = {} if first == current else merge.lost_lines(
        st.tree(first), st.tree(current), staged / "original", candidate)
    unconfirmed = _not_confirmed(lost, a.get("overwrite_confirmed") or {})
    if unconfirmed:
        return _overwrite_found(kernel, a, st, candidate, current, unconfirmed) or landing.Again()
    if lost:  # the reviewer confirmed each of these lines was moved or rewritten on purpose (#39 addendum)
        kernel.record.event("overwrite_accepted", a["id"], paths=sorted(lost))
    number = st.install(candidate, a["change_note"], a["spent_usd"], a["id"], a["base_version"],
                        self_check=not a.get("inert"))
    _installed(kernel, a, number)
    installing.close()
    publish.flush(kernel)  # publish after leaving the swap lock, so a slow GitHub does not block other Runs' swaps
    return landing.Recorded()


def _installed(kernel, a: dict, number: int) -> None:
    """Version `number` is this Run's: record that, have it published, and record the Run's end."""
    a["phase"] = "done"
    publish.installed(kernel, a, number, send=False)
    kernel.record.event("version_installed", a["id"], version=number, parent=a["base_version"],
                        cost_usd=a["spent_usd"], change_note=a["change_note"])
    done = ("Only research notes changed, so there was no self-change check" if a.get("inert") else "The self-change check passed")
    kernel.runs.end_segment(a, runs.Finished.succeeded(f"{done}. Swapped in version {number}. Change note: {brief(a['change_note'])}"
                                                       + _check_calls(a).replace(" (", "\n(", 1)))


def _take_merged(staged: Path, a: dict) -> None:
    """The record says on which version this Run's change stands. When the tree that was merged onto that one still waits
    beside the candidate, it takes its place."""
    merged = staged / f"merged-{a['base_version']}"
    if merged.is_dir():
        shutil.rmtree(staged / "tree", ignore_errors=True)
        merged.rename(staged / "tree")


def _catch_up(kernel, a: dict) -> landing.Outcome | None:
    """Another Run already swapped the current version: merge this Run's changes onto the new current version. If they
    merge, go back to the deterministic checks (phase=verify, return None). If the merge equals the current version,
    end. If they do not merge, hand back to the implementer (phase=work, return None)."""
    st = store(kernel)
    staged = st.candidates / a["id"]
    candidate = staged / "tree"
    current = st.current()
    if "first_base" not in a:  # keep the first candidate handed in, to check before the swap that it overwrote nobody's changes
        shutil.rmtree(staged / "original", ignore_errors=True)
        shutil.copytree(candidate, staged / "original")
        a["first_base"] = a["base_version"]
        kernel.runs.save(a)
    merged = staged / "merged"
    for left in staged.glob("merged*"):
        shutil.rmtree(left, ignore_errors=True)
    conflicts = merge.merge_trees(st.tree(a["base_version"]), candidate, st.tree(current), merged)
    old = a["base_version"]
    if not conflicts:
        if st.same_as(merged, current):
            a["base_version"] = current
            kernel.record.event("no_candidate", a["id"], version=current)
            publish.closed(kernel, a, f"This Run's changes are all in version {current} already. There is nothing to swap in.")
            return landing.Done(runs.Finished.succeeded(f"This Run's changes are all in version {current} already. There is nothing to swap in. "
                                                        f"The current version stays as it is: version {current}."))
        merged.rename(staged / f"merged-{current}")
        a.update(base_version=current, phase="verify", rebases=a.get("rebases", 0) + 1, merged=True)
        kernel.runs.save(a)
        _take_merged(staged, a)
        kernel.record.event("candidate_rebased", a["id"], version_from=old, version_to=current)
        publish.candidate(kernel, a, f"Another Run swapped in version {current} first: the Kernel merged this Run's changes onto version {current}. "
                                     "They merge, so the checks run again")
        kernel.runs.save(a)
        return None
    kernel.record.event("merge_conflict", a["id"], version_from=old, version_to=current, paths=conflicts)
    if a.get("merge_rounds", 0) >= landing.MAX_HAND_BACKS:
        return landing.Rejected(f"It does not merge with the new current version ({', '.join(conflicts[:10])}). "
                                f"It was sent back to Implement {landing.MAX_HAND_BACKS} times, and is not sent back again")
    listed = "\n".join(f"- {p}" + _deleted_note(st, p, old, current) for p in conflicts)
    # Also check other Runs' swapped-in lines now (only a first check before the conflicts are solved), and list them
    # together, to solve both kinds in one round:
    # lines gone from the merge, plus others' lines in the conflicting files that your version would drop (solving
    # conflicts loses those most often).
    first, now_tree, original = st.tree(a["first_base"]), st.tree(current), staged / "original"
    lost = merge.lost_lines(first, now_tree, original, merged)
    for rel, lines in merge.lost_lines(first, now_tree, original, original).items():
        if rel in conflicts and rel not in lost:
            lost[rel] = lines
    lost = _not_confirmed(lost, a.get("overwrite_confirmed") or {})
    extra = ""
    if lost:
        extra = ("\n\nThe Kernel also took a first look at what other Runs brought in. These lines of theirs are gone from the "
                 f"merge, or would be lost with your files:\n{_lost_listing(lost)}\n"
                 "Implement: keep them, or say in the change note where each of them went.\n"
                 f"Review: check them one by one, and write what you find in {OVERWRITE_CHECK} at the root of the review area.")
        a["overwrite_pending"] = lost
    a["landing_priority"] = True  # swap it in first after it passes review again
    _hand_back(kernel, a, st, merged, current,
               f"Kernel note: merge conflict. While you worked, other Runs brought in version {current}. The implementation area "
               f"is now version {current} plus your changes. These files do not merge (text files hold <<<<<<< marks, the others "
               f"are as in version {current}):\n{listed}\nResolve them without losing a line of the other changes, or the Kernel "
               "refuses the change. Then hand it to the reviewer." + extra, "merge")
    return None


def _deleted_note(st, rel: str, old: int, current: int) -> str:
    """A conflicting file was deleted in the current version: say which version deleted it (just "does not merge"
    leaves people guessing)."""
    if (st.tree(current) / rel).exists() or not (st.tree(old) / rel).exists():
        return ""
    for v in range(old + 1, current + 1):
        try:
            gone = not (st.tree(v) / rel).exists()
        except Exception:
            continue
        if gone:
            return (f" (version {v} deleted this file, and you changed it. Move your change to where this is done now, or say "
                    "why the file is still needed)")
    return f" (deleted in version {current})"


def _lost_listing(lost: dict) -> str:
    shown, count = [], 0
    for rel in sorted(lost):
        shown.append(f"{rel}:")
        for line in lost[rel]:
            count += 1
            if count <= 40:
                shown.append(f"    {brief(line, 200)}")
    if count > 40:
        shown.append(f"({count - 40} more lines are not listed)")
    return "\n".join(shown)


def _not_confirmed(lost: dict, confirmed: dict) -> dict:
    """The lines in lost that the reviewer has not confirmed yet."""
    out = {}
    for rel, lines in lost.items():
        rest = [line for line in lines if not merge.same_line(line) & set(confirmed.get(rel) or [])]
        if rest:
            out[rel] = rest
    return out


OVERWRITE_CHECK = "overwrite-check.md"  # the note at the review area's root where the reviewer confirms where others' changes went


def _overwrite_found(kernel, a: dict, st, candidate: Path, current: int, lost: dict) -> landing.Rejected | None:
    """The candidate lacks some lines that other Runs swapped in (#39 addendum). Often they were moved or rewritten on
    purpose, which a line check cannot see. Hand it back to the implementer (on the new current version, with those
    lines listed), to keep them or say in the change note where each went. The reviewer confirms each line in the review
    area's overwrite-check.md. Confirmed lines are let through; without a confirmation others' changes are missing, so
    it
    is not swapped in."""
    paths = sorted(lost)
    if a.get("overwrite_rounds", 0) >= MAX_OVERWRITE_HAND_BACKS:  # its own count, not used up by merge conflicts
        return landing.Rejected("This candidate would overwrite changes other Runs swapped in ("
                                + ", ".join(paths[:10]) + (" and more" if len(paths) > 10 else "")
                                + f"). It was sent back to Implement {MAX_OVERWRITE_HAND_BACKS} times for this, "
                                  "Review did not confirm it, and it is not sent back again")
    count = sum(len(v) for v in lost.values())
    listed = _lost_listing(lost)
    kernel.record.event("overwrite_handed_back", a["id"], version=current, paths=paths, lines=count)
    a["overwrite_pending"] = lost
    _hand_back(kernel, a, st, candidate, current,
               f"Kernel note: changes of other Runs are gone. Other Runs brought in version {current}, and these lines of theirs "
               f"are not in your candidate:\n{listed}\n"
               f"Implement: the implementation area is now version {current} plus your changes. Keep each of these lines, or say "
               "in the change note why it moved or changed, and where it is now.\n"
               "Review: check one by one that each line is still there, or is kept somewhere else with the same effect, and write "
               f"it in {OVERWRITE_CHECK} at the root of the review area. Without it the Kernel does not bring the change in.", "overwrite")
    return None


def _hand_back_after_merge(kernel, a: dict, failure: str) -> bool:
    """The merge onto the new current version had no conflict, but the checks after it (the candidate's own checks or
    the self-change check) failed. Most likely another Run changed a behaviour and this change must follow the new
    version.
    Hand back to the implementer (on the new current version, with the failed checks' text). If it was never merged, or
    was handed back enough times, return False and the caller ends it as a failure."""
    if not a.get("merged") or a.get("merge_rounds", 0) >= landing.MAX_HAND_BACKS:
        return False
    st = store(kernel)
    candidate = st.candidates / a["id"] / "tree"
    current = a["base_version"]
    kernel.record.event("merged_checks_failed", a["id"], version=current, reason=brief(failure, 300))
    _hand_back(kernel, a, st, candidate, current,
               f"Kernel note: a check failed after the merge. While you worked, other Runs brought in version {current}. With both "
               f"together, a check did not pass:\n\n{failure}\n\nThe implementation area is now version {current} plus your changes. "
               f"Adjust your work to version {current} (for example an expectation that it changed) until the check passes, without "
               "losing a line of the other changes, or the Kernel refuses the change. Then hand it to the reviewer.", "merge")
    return True


def _hand_back(kernel, a: dict, st, merged: Path, current: int, note: str, kind: str) -> None:
    """Hand back to the implementer: open a new workspace on the new current version, put merged in (this Run's
    changes merged onto the new version, maybe with conflict marks), and run the work segment again (the implementer
    solves it, the reviewer reviews it). The baseline is the new current version, so the review copy holds all this
    Run's changes. The work segment then stages another candidate; until all of this is on record, the one of now stays."""
    rounds = hand_backs(a) + 1
    publish.note(kernel, a, f"Sent back to the Implement station (time {rounds}), with this note from the Kernel:\n\n{note}")
    ws = Path(a["workspace"]).parent / f"{a['id']}-merge{rounds}"
    counter = "overwrite_rounds" if kind == "overwrite" else "merge_rounds"
    b = {key: v for key, v in a.items() if key not in ("op_memo", "merged")}
    b.update({counter: a.get(counter, 0) + 1}, phase="work", base_version=current, code_dir=str(st.tree(current) / "sia"),
             workspace=str(ws), history=[], merge_note=note)
    shutil.rmtree(ws, ignore_errors=True)  # left by a hand back that was cut off, and so is its baseline
    shutil.rmtree(review_copy.baseline_dir(kernel, b), ignore_errors=True)
    st.fresh_copy(ws / "impl", current)
    b["kernel_visible"] = ownership.overlay(ws / "impl")
    (ws / "review").mkdir(parents=True)
    review_copy.ensure_workspace(kernel, b)  # baseline: the new current version
    base_files, merged_files = merge.files(st.tree(current)), merge.files(merged)
    for rel in merge.changed(base_files, merged_files):
        target = ws / "impl" / rel
        if rel in merged_files:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(merged_files[rel])
        else:
            target.unlink(missing_ok=True)
    a.clear()
    a.update(b)
    kernel.runs.save(a)


def _verify(kernel, a: dict, cfg) -> landing.Outcome | None:
    """Deterministic checks. A pass goes on to the self-change check (phase=check, return None). A fail refuses, or
    hands
    back to the implementer if it was merged. Stopped or at the time limit: stay in this segment (resume reruns it)."""
    candidate = store(kernel).candidates / a["id"] / "tree"
    timeout, failure = candidate_checks.timeout_from(kernel.config.raw())
    failure = failure or CHECKS["structure"](candidate)
    if not failure:
        kernel.clear_stop()  # an earlier stop that nobody took does not apply to this one
        kernel.catch_stop_signals()
        kernel.runs.enter_running(a)
        kernel.record.event("candidate_checks_started", a["id"])
        start, base = time.monotonic(), a["active_seconds"]
        lim = cfg.limits

        def time_left() -> float:
            return float(lim.per_attempt_seconds) - (base + time.monotonic() - start)

        kind, failure = ("time_limit", "") if time_left() <= 0 else \
            CHECKS["own_tests"](kernel, a, candidate, timeout, time_left)
        a["active_seconds"] = base + time.monotonic() - start
        kernel.clear_stop()
        if kind == "stopped":
            return landing.Parked(runs.Paused.stopped())
        if kind == "time_limit":
            return landing.Parked(runs.Paused.limit_reached(step.time_reason(lim)))
    if failure:
        return landing.Again() if _hand_back_after_merge(kernel, a, failure) else landing.Rejected(failure)
    kernel.record.event("candidate_checks_passed", a["id"])
    st = store(kernel)
    changed = merge.changed(merge.files(st.tree(a["base_version"])), merge.files(candidate))
    a["inert"] = bool(changed) and all(rel.startswith(INERT_PREFIXES) for rel in changed)
    publish.note(kernel, a, "The candidate's own checks: passed (the Kernel ran "
                 f"`{' '.join(candidate_checks.CHECK_COMMAND)}` in the sandbox; the structure checks passed too).")
    task, expect = self_check.new_task()
    if a["inert"]:  # only research notes changed (#90): no self-change check
        a.update(phase="check")
        kernel.record.event("self_check_skipped", a["id"], paths=sorted(changed)[:20])
        kernel.runs.save(a)
        return None
    again = hand_backs(a) + a.get("rebases", 0)  # checked again after a merge onto a new version: new workspace, new baseline
    check_ws = Path(a["workspace"]).parent / f"{a['id']}-check{again or ''}"
    shutil.rmtree(check_ws, ignore_errors=True)
    shutil.copytree(candidate, check_ws / "impl")
    ownership.overlay(check_ws / "impl")  # the self-change check also works on a whole project
    (check_ws / "review").mkdir()
    a.update(phase="check", check={"request": task, "history": [], "workspace": str(check_ws),
                                   "code_dir": str(candidate / "sia"), "expect": expect})
    kernel.runs.save(a)
    kernel.record.event("self_check_started", a["id"], workspace=str(check_ws))
    return None


def _check_calls(a: dict) -> str:
    first, total = a["work_calls"] + 1, len(a["calls"])
    if total < first:
        return ""
    which = f"call {first}" if total == first else f"calls {first}-{total}"
    return f" (of the calls listed below, {which}: the self-change check's task; their usage counts in this Run)"


_read_note = filelock.read_note


def _rejected(kernel, a: dict, why: str) -> str:
    """A refused candidate (landing.Rejected): close its PR. Returns the Run's reason."""
    base = a["base_version"]
    kernel.record.event("candidate_rejected", a["id"], reason=why, version=base)
    reason = f"{why}. So no new version was swapped in. The current version stays as it is: version {base}."
    publish.closed(kernel, a, reason)
    return reason


# ---------------------------------------------------------------- the roll back command

def rollback(kernel, target: str) -> tuple[int, str]:
    m = re.fullmatch(r"\s*(?:v-?)?0*(\d+)\s*", str(target), re.IGNORECASE)
    if not m:
        return runs.EXIT_REFUSED, f"Not rolled back: {target!r} is not a version number. Write a number, for example `sia rollback 1`."
    number = int(m.group(1))
    try:
        kernel.lock()
    except runs.Refused:
        return runs.EXIT_REFUSED, "Not rolled back: a Run is going on now (or `sia serve` is running). Wait for it to end, or stop it first with `sia stop`."
    kernel.runs.recover()
    paused = [a for a in kernel.runs.all() if runs.is_pending(a)]
    if paused:
        # A Run paused halfway was done on the old current version; resuming and swapping it in would quietly undo this
        # roll back, so the decision maker decides first.
        return runs.EXIT_REFUSED, (f"Not rolled back: Run {paused[0]['number']} is paused halfway. "
                                 "Finish it first with `sia resume`, or abandon it with `sia abandon`, then roll back.")
    st = store(kernel)
    have, current = st.numbers(), st.current()
    if number not in have:
        listed = ", ".join(f"version {n}" for n in have) or "no version yet"
        return runs.EXIT_REFUSED, f"Not rolled back: the version store has no version {number} (it has: {listed})."
    if number == current:
        return runs.EXIT_REFUSED, f"Not rolled back: version {number} is running already."
    st.set_current(number)
    kernel.record.event("rolled_back", None, version_from=current, version_to=number)
    publish.rolled_back(kernel, current, number)
    meta = st.meta(number)
    return runs.EXIT_OK, (f"Rolled back to version {number} (version {current} was running).\n"
                        f"- This version was swapped in at {meta['installed_at']}. Change note: {brief(meta['change_note'])}\n"
                        f"- Version {current} stays in the version store. Run `sia rollback {current}` to switch back to it.\n"
                        f"The next Run starts from a fresh copy of version {number}.")


def version_of(kernel, a: dict) -> int | None:
    """The version this Run swapped in; None when it did not."""
    st = store(kernel)
    return next((n for n in reversed(st.numbers()) if st.made_by(n) == a["id"]), None)


def _landed(kernel, a: dict) -> bool:
    return version_of(kernel, a) is not None


LINE = landing.Line(kind=None, prepare=prepare, advance=advance, rejected=_rejected, landed=_landed)
