"""The checks an approved Kernel candidate passes before it is switched in (protected Kernel, ADR-0023).

`checks` makes two throwaway directories and runs there: the round trip between the old and the new Kernel (the
candidate does one full Run on the way), the existing tests on the old Kernel and on the candidate, compared with
each other (outside the sandbox: they start instances), and the candidate's new tests inside the outer box.
A process a check leaves behind fails the candidate.

`KERNEL` lists every check a Kernel change gets, by name; `begin` and `end` keep in the Run how each ended for its
candidate, and `record_text` and `lists_text` show both to the approver.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import tempfile
from pathlib import Path

from kernel import filelock, kernel_box, kernel_gate, kernel_line, survivors
from kernel.candidate_checks import ORDINARY, Check
from kernel.records import brief, now


SUITE = ("bin", "test")


read_note = filelock.read_note


LOG_TAIL_BYTES = 64_000


def _read(path: Path) -> str:
    """Read the end of a file the Kernel opened itself (a log, a record waiting for approval). A log holds what a check command printed and may be very large.
    Files an instance wrote use read_note."""
    try:
        with open(path, "rb") as f:
            f.seek(0, os.SEEK_END)
            f.seek(max(0, f.tell() - LOG_TAIL_BYTES))
            return f.read(LOG_TAIL_BYTES).decode("utf-8", errors="replace").strip()
    except OSError:
        return ""


# ====================================================================== What a Kernel change is checked for, and how it went

BEFORE = (  # before approval (kernel_flow._verify)
    Check("ownership", "the same rule for the Kernel's side: a file of SIA's own part is refused", inside="gate"),
    Check("gate", "the static gate: only files the Kernel Line may change, within its size and visibility limits"),
    Check("tests_kept", "no existing test is gone, newly skipped, emptied or weakened; if one is, the approver decides"),
    Check("core_review", "a second review, by another program; only for a change that touches core files"),
)
AFTER = (  # after approval and before the swap (checks, and kernel_flow._remote_gate)
    Check("roundtrip", "the old Kernel, the candidate and the old Kernel again each do one Run in the same home"),
    Check("canary", "the candidate does one full Run", inside="roundtrip"),
    Check("self_change", "the same task, done in each of those Runs before it installs; the candidate's own code judges "
          "the candidate's, the old Kernel's the other two", inside="roundtrip"),
    Check("old_tests", "the rule tests and the existing tests related to the change, as the candidate's tree holds them"),
    Check("structure", "the same scan, of the candidate's whole tree, done by the candidate's own copy of the scan",
          inside="old_tests", test="tests.test_boundaries.ModifiablePartBoundary."
          "test_modifiable_code_never_imports_the_kernel_and_uses_only_the_standard_library"),
    Check("own_tests", "the same command, on the copy of SIA's own part the candidate holds, started by the candidate's "
          "own copy of the test", inside="old_tests",
          test="tests.test_seed_project.CheckCommand.test_command_runs_the_seeds_checks_without_the_kernel"),
    Check("new_tests", "the related tests in tests/added/, in the outer sandbox; only when there are any"),
    Check("leftovers", "no process that these checks started is still alive"),
    Check("remote", "the remote checks the Kernel config requires; only when it names one"),
)
KERNEL = BEFORE + AFTER
RECORD = "kernel_checks"  # in the Run: one entry per check on its candidate
# How a check ended. PART: every test that ran passed, and some did not run. NOT_RUN: nothing was checked, by choice or
# because something else ended the checks first. None of the last three is a pass.
PASSED, FAILED, PART, NOT_HERE, NOT_RUN = "passed", "failed", "incomplete", "not runnable here", "not run"
TEXTS = ("fingerprint", "start", "end", "inside", "outcome", "reason")  # an entry's fields, beside name and not_here
LINE_CHARS, REASONS, NAMES = 800, 8, 3  # the most a line of the screen holds, and the reasons and tests it names


def lacking(kernel: tuple[Check, ...]) -> list[str]:
    """The checks an ordinary change gets that this list of a Kernel change's checks does not have."""
    return [c.name for c in ORDINARY if c.name not in {x.name for x in kernel}]


def _unsaved() -> None:
    """For a record the caller saves with the rest of the Run."""


def _entries(a: dict) -> list:
    """The entries as they are in the Run's file, also those that cannot be read: the screen says so, and nothing stops
    for them."""
    return a[RECORD] if isinstance(a.get(RECORD), list) else []


def _name(entry) -> str:
    return entry["name"] if isinstance(entry, dict) and isinstance(entry.get("name"), str) else ""


def _keep(a: dict, name: str, save=_unsaved, **fields) -> dict:
    if name not in {c.name for c in KERNEL}:
        raise ValueError(f"{name!r} is not in the list of a Kernel change's checks (kernel_checks.KERNEL): add it there")
    rec = {"name": name, "fingerprint": a["kernel_line"].get("fingerprint", ""), **fields}
    a[RECORD] = [r for r in _entries(a) if _name(r) != name] + [rec]
    _live(save)
    return rec


def _live(save) -> None:
    """Save the Run's file while a check runs, for whoever looks now. A save that fails ends no check: the one checks does last counts."""
    try:
        save()
    except (OSError, ValueError):
        pass


def begin(a: dict, name: str, save=_unsaved) -> dict:
    """Open the entry of a check on this Run's candidate. Done again, it replaces the entry from before; one that end
    never closes was cut short. save: called after each change, so that the Run's file says it while the check runs."""
    return _keep(a, name, save, start=now())


def end(a: dict, rec: dict, why: str = "", outcome: str = "", save=_unsaved) -> None:
    """Close it. why: the reason it failed, or with an outcome given, what to say about that outcome."""
    rec.update(end=now(), outcome=outcome or (FAILED if why else PASSED), reason=_storable(brief(why, 1000)))
    for c in KERNEL:
        if c.inside == rec["name"] and not c.test:
            _keep(a, c.name, inside=c.inside)
    _live(save)


def not_run(a: dict, name: str, why: str) -> None:
    _keep(a, name, outcome=NOT_RUN, reason=why)


def _reason(row: dict) -> str:
    """Why a test failed or was skipped, in one line: the last error its output names (a test that runs a command holds
    the command's output, which ends in a count), else its last line."""
    lines = str(row.get("detail") or "").strip().splitlines() or ["no reason given"]
    return brief(next((x for x in reversed(lines) if re.match(r"[\w.]*(Error|Exception)\b", x)), lines[-1]), 300)


NO_RESULT = "gives no result on the old Kernel either: its class, module or process ends before the test does"


def _set_aside(rows: list[dict], old_rows: list[dict] | None, mute: list[str]) -> dict[str, str]:
    """{test: why it tells nothing about the candidate in this check environment}: the old Kernel fails or skips it here
    too, or (mute) gives no result for it either."""
    was, out = {r["id"]: r for r in old_rows or []}, dict.fromkeys(mute, NO_RESULT)
    for r in rows:
        old = was.get(r["id"])
        if old and "ok" not in (r["status"], old["status"]) and (r["status"] == "skip") == (old["status"] == "skip"):
            out[r["id"]] = f"{'is skipped' if old['status'] == 'skip' else 'fails'} on the old Kernel too: {_reason(old)}"
    return out


def _count(n: int, what: str) -> str:
    return f"{n} {what}{'' if n == 1 else 's'}"


def _end_old_tests(a: dict, rec: dict, good: int, aside: dict[str, str], late: list[str], part: tuple, save) -> None:
    """The existing tests ran and nothing stops the candidate: close their entry. What did not run is counted and, when
    it cannot run here, named with its reason; it is never counted as passed."""
    said = f"{_count(good, 'test')} passed"
    if aside or late:
        said += f", {len(aside) + len(late)} did not run: " + ", ".join(
            [f"{len(aside)} cannot run here"] * bool(aside) + [f"{len(late)} not reached in time"] * bool(late))
    if part:
        said += f"; only a part was asked for (kernel_line.suite_names: {brief(', '.join(part), 200)})"
    rec["not_here"] = [{"reason": why, "tests": sorted(t for t, w in aside.items() if w == why)} for why in sorted({*aside.values()})]
    end(a, rec, said, NOT_HERE if not good else PART if aside or late or part else PASSED, save)


def _tests_inside(a: dict, rows: list[dict], lost: list[str], late: list[str], aside: dict[str, str], part: tuple) -> None:
    """The entry of each check that one of the existing tests does, from that test's own result."""
    by_id = {r["id"]: r for r in rows}
    for c in KERNEL:
        if not c.test:
            continue
        outcome, why = NOT_HERE, aside.get(c.test, "")
        if c.test in lost:
            outcome, why = FAILED, "the test that does it gave no result"
        elif c.test in late:
            why = "the test that does it was not reached in time"
        elif c.test not in by_id and not why:
            why = "the test that does it is not among those asked for" + (" (kernel_line.suite_names)" if part else "")
        elif not why:
            outcome, why = (PASSED, "") if by_id[c.test]["status"] == "ok" else (FAILED, _reason(by_id[c.test]))
        _keep(a, c.name, inside=c.inside, outcome=outcome, reason=why)


# ---- the screen (`sia kernel-pending`)

def one_line(text: str, limit: int = LINE_CHARS) -> str:
    """Every line of the screen that holds anything from a Run passes here. A test's name, a reason and a file's name
    are the candidate's words: no line break or invisible character of theirs may make a line or hide one."""
    return brief(kernel_line.clean(text, False), limit)


def _readable(rec: dict) -> bool:
    blocked = rec.get("not_here", [])
    return "fingerprint" in rec and any(f in rec for f in ("outcome", "start", "inside")) \
        and all(isinstance(rec.get(f, ""), str) for f in TEXTS) and isinstance(blocked, list) \
        and all(isinstance(x, dict) and isinstance(x.get("reason"), str) and isinstance(x.get("tests"), list)
                and all(isinstance(t, str) for t in x["tests"]) for x in blocked)


def _said(c: Check, found: list[dict], fp: str, ended: bool, live: bool) -> str:
    """What the screen says of one check. found: its entries (one, unless something else wrote the Run's file)."""
    if not found:
        return f"{NOT_RUN}: the Run ended before its turn" if ended else \
            f"{NOT_RUN} yet" + (": its turn is after approval" if c in AFTER else "")
    rec = found[-1]
    if not _readable(rec):
        return "its entry cannot be read"
    if rec["fingerprint"] != fp:
        return f"its entry is about another candidate ({rec['fingerprint'][:12]})"
    inside, times = rec.get("inside"), f" ({rec.get('start')} to {rec.get('end')})" if "start" in rec else ""
    if "outcome" not in rec:
        return f"inside {inside}, with no result or times of its own" if inside else \
            f"running since {rec['start']}" if live else f"cut short: it started at {rec['start']} and has no result"
    return rec["outcome"] + (f", inside {inside}" if inside else times) + (f": {rec['reason']}" if rec.get("reason") else "")


def record_text(a: dict, ended: bool, live: bool = False) -> str:
    """How each check ended for this Run's candidate, one line a check. ended: the Run has its result. live: its process
    is at work now."""
    if RECORD not in a:
        return one_line(f"Run {a.get('id')} has no record of single checks: its candidate never got as far as the checks, "
                        "or an older Kernel handled it.")
    fp = str((a.get("kernel_line") or {}).get("fingerprint", ""))
    lines, strange = [("", f"Checks on candidate {fp[:12]} (Run {a.get('id')}):")], 0 if isinstance(a[RECORD], list) else 1
    for c in KERNEL:
        found = [r for r in _entries(a) if _name(r) == c.name]
        lines.append(("- ", f"{c.name}: {_said(c, found, fp, ended, live)}"))
        blocked = found[-1].get("not_here", []) if found and _readable(found[-1]) else []
        for x in blocked[:REASONS]:
            more = f" and {len(x['tests']) - NAMES} more" if len(x["tests"]) > NAMES else ""
            lines.append(("  ", f"{_count(len(x['tests']), 'test')}{', each' * (len(x['tests']) > 1)} {brief(x['reason'], 300)}: "
                                f"{', '.join(brief(t, 160) for t in x['tests'][:NAMES])}{more}"))
        if len(blocked) > REASONS:
            lines.append(("  ", f"and {_count(len(blocked) - REASONS, 'more reason')}"))
        if any(len(x["tests"]) > NAMES for x in blocked) or len(blocked) > REASONS:
            lines.append(("  ", f"every test and its reason: {RECORD} in the home's kernel/state/attempts/{a.get('id')}.json"))
    strange += sum(_name(r) not in {c.name for c in KERNEL} for r in _entries(a))
    if strange:
        lines.append(("- ", f"{_count(strange, 'part')} of the record cannot be read, or {'is' if strange == 1 else 'are'} about "
                            "a check this Kernel does not have"))
    return "\n".join(mark + one_line(text) for mark, text in lines)


def lists_text() -> str:
    """Both lists, and whether the Kernel change's has every check of the ordinary change's."""
    both, gone = {c.name for c in ORDINARY}, lacking(KERNEL)
    return "\n".join([
        "What an ordinary change, to SIA's own part, is checked for, by the running Kernel's own code:",
        *(f"- {c.name}: {c.what}" for c in ORDINARY), "",
        "What a Kernel change is checked for (*: an ordinary change too):",
        *(f"- {c.name}{'*' if c.name in both else ''}: {c.what}"
          + (f" (inside {c.inside}{', by ' + c.test if c.test else ''})" if c.inside else "") for c in KERNEL), "",
        f"NOT among the Kernel change's checks: {', '.join(gone)}." if gone else
        f"All {len(ORDINARY)} checks of an ordinary change are among the Kernel change's, under the same names.",
        "Where the candidate's own copy or code does a check, a candidate that changes that copy changes the check: read "
        "those lines of its diff.",
        "An ordinary change is also refused without a change note, and a Kernel change is not. The change note is asked "
        "for at delivery; it is not one of these checks."])


# ====================================================================== Checks after approval and before the swap
# (the candidate's code runs outside the sandbox)

AFTER_APPROVAL = ("old_tests", "new_tests", "canary", "roundtrip")


def _storable(text: str) -> str:
    """Half a character (a lone surrogate) written out, as no file can hold one."""
    return text.encode("utf-8", "backslashreplace").decode()


def result_rows(root: Path, name: str) -> list[dict] | None:
    """Read the results a check command wrote (bin/test --json). The candidate's code writes them, so they are read as
    hostile data: no links followed, regular files only,
    size capped (filelock.read_note), and each item's id and status must be short strings. One thing wrong and the whole file is not taken."""
    try:
        data = json.loads(read_note(root, name))
    except (ValueError, RecursionError, MemoryError):  # very deep or very large content: counts as "cannot read", so the process does not die here
        return None
    ok = isinstance(data, list) and all(
        isinstance(r, dict) and isinstance(r.get("id"), str) and isinstance(r.get("status"), str)
        and 0 < len(r["id"]) <= 300 and len(r["status"]) <= 40 for r in data)
    return [{**r, "id": _storable(r["id"]), "detail": _storable(str(r.get("detail") or ""))}
            for r in data if not r.get("fixture")] if ok else None


def _broken_by_candidate(base_rows: list[dict] | None, rows: list[dict]) -> tuple[list[str], list[str]]:
    """Split the candidate run's failures in two: (broken by the candidate, failing on the old Kernel too in this
    environment). With no base, all count as the candidate's."""
    old_bad = {r["id"] for r in base_rows or [] if r["status"] not in ("ok", "skip")}
    bad = sorted(r["id"] for r in rows if r["status"] not in ("ok", "skip"))
    return [i for i in bad if i not in old_bad], [i for i in bad if i in old_bad]


def _newly_skipped(base_rows: list[dict] | None, rows: list[dict]) -> list[str]:
    """Items skipped on the candidate that were not skipped (or did not exist) on the old Kernel."""
    old = {r["id"] for r in base_rows or [] if r["status"] == "skip"}
    return sorted(r["id"] for r in rows if r["status"] == "skip" and r["id"] not in old)


LATE = "late"  # bin/test --start-within: items not yet reached when time ran out
NONE_FOUND = "No tests match:"  # bin/test says so and writes no results when not one of the names given is a test it can load


def _tests_of(root: Path) -> set[str] | None:
    """The tests the tree holds, read from its files: what its own bin/test reports back leaves out a module that does
    not import. None when they cannot be listed."""
    try:
        return set(kernel_line.test_inventory(root))
    except Exception:  # noqa: BLE001 - as in kernel_line.compare_tests: a strange file must not end the Run's process
        return None


def _file_of(name: str) -> str:
    """The test file of a name bin/test takes: a module's, a class's or a test's."""
    return "/".join(name.split(".")[:2]) + ".py"


def _missed(base: Path, silent: list[str], blank: list[str], gave: list[dict] | None) -> tuple[list[str], list[str]]:
    """(what gives no result here on either Kernel, what the candidate is to blame for). silent: tests the candidate's
    files show; blank: names asked for whose module gave nothing at all and shows no test. Its tests are made while it
    loads, so only the old Kernel's results (gave) can name them."""
    listed, gives = _tests_of(base) or set(), {r["id"] for r in gave or []}
    mute = [t for t in silent if gave is not None and t in listed and t not in gives]
    lost, old_files = set(silent) - set(mute), kernel_line.files(base)
    for name in blank:
        there = {t for t in gives if t == name or t.startswith(name + ".")}
        if gave is None or _file_of(name) not in old_files:
            lost.add(name)
        elif there:
            lost |= there - listed  # a listed one the candidate no longer has: tests_kept tells the approver
        elif name.count(".") == 1:  # else a class that is no test
            mute.append(name)
    return sorted(mute), sorted(lost)


WRITE_INSTEAD = ('. In a new test: one for another system goes in its own file in tests/added/ with ONLY_ON = "linux" (its '
                 "sys.platform), as an `if` around it or a skip is refused; a base class that is no test of its own goes "
                 "inside another class, or `del` it after its last use")


def _first(tests: list[str]) -> str:
    return ", ".join(tests[:5]) + (f" and more, {len(tests)} in all" if len(tests) > 5 else "")


# One path per line: the candidate's files the copy the existing checks run in holds back (tests/added/*.py, which run
# only in the outer sandbox). A check about which files exist reads it, so it means the same there as in the repository.
HELD_BACK_ENV = "SIA_KCHECK_HELD_BACK"
BOXED = ("new_tests",)  # run in the outer sandbox
# they start instances (an inner sandbox), so they can only run outside the sandbox; the environment is written from
# nothing and the home is used once
UNBOXED = ("roundtrip", "old_tests")


def checks(k, a: dict, base: Path, cand: Path, st: kernel_gate.Settings, time_left, save=_unsaved) -> tuple[str, str, dict]:
    """Returns (ending, the reason it failed, {"evidence": ..., "counts": ...}). Ending: finished / stopped / time_limit.
    save: writes the Run's file; called as each check starts and ends.

    Two throwaway folders, new each time, named with a random string, never reused (even a process left alive from last time cannot touch this time's):
    - out: the old Kernel, the candidate, and the candidate without its new tests, for the two checks outside the sandbox;
    - box: only a copy of the candidate, for the new tests in the outer sandbox; the sandbox may write only this folder.
    Both are deleted after use, pass or fail."""
    work = Path(a["workspace"]).parent
    for stale in [*work.glob(f"{a['id']}-kcheck*"), *work.glob(f"{a['id']}-kbox*")]:
        kernel_box.remove(stale)  # left by a last time that did not finish up
    out = Path(tempfile.mkdtemp(prefix=f"{a['id']}-kcheck-", dir=work))
    box = Path(tempfile.mkdtemp(prefix=f"{a['id']}-kbox-", dir=work))
    try:
        left_behind: list[str] = []
        after = {c.name for c in AFTER}
        a[RECORD] = [r for r in _entries(a) if _name(r) not in after]  # a time before was cut short
        leftovers = begin(a, "leftovers", save)
        result = _checks_in(k, a, base, cand, st, time_left, out, box, left_behind, save)
        if result[1]:  # the check it was in is the one that failed
            for rec in [r for r in _entries(a) if _name(r) in after and r is not leftovers and "start" in r and "end" not in r]:
                end(a, rec, result[1])
        if left_behind or result[0] == "finished":
            end(a, leftovers, ", ".join(left_behind))
        verdict = _left_verdict(result, left_behind)
        if verdict[1]:
            for name in sorted(after - {_name(r) for r in _entries(a)}):
                not_run(a, name, "the checks ended before its turn")
        save()
        return verdict
    finally:
        kernel_box.remove(out)
        kernel_box.remove(box)


def _left_verdict(result: tuple[str, str, dict], left_behind: list[str]) -> tuple[str, str, dict]:
    """Processes with the mark are still alive after the check command's cleanup: whatever the other results (passed, failed, stopped, out of time),
    this time counts as failed, the candidate is not swapped in and must be handed in again. This sentence goes first in the reason."""
    if not left_behind:
        return result
    return "finished", ("Processes were not cleaned up: processes the check command started are still alive after cleanup (" + ", ".join(left_behind)
                        + "). This candidate is not swapped in and must be handed in again; "
                        "a person should look at the processes left (`ps -axEww | grep SIA_KCHECK`). "
                        + (f"Also: {result[1]}" if result[1] else "")), {}


def _checks_in(k, a: dict, base: Path, cand: Path, st: kernel_gate.Settings, time_left, ws: Path, box: Path,
               left_behind: list[str], save) -> tuple[str, str, dict]:
    import sys
    old_files, new_files = kernel_line.files(base), kernel_line.files(cand)
    added_tests = sorted(r for r in new_files if r not in old_files and r.startswith("tests/") and r.endswith(".py"))
    # The tests in tests/added/ (added this time, and those added through the Kernel Line before and installed) only ever run in the outer sandbox:
    # that folder is not a package, so the two runs outside the sandbox (bin/test's normal discovery) do not import it.
    boxed_tests = sorted(r for r in new_files if r.startswith("tests/added/") and r.endswith(".py"))
    picked = kernel_line.pick_tests(base, cand)
    suite = list(st.suite_names) or [name for name, _ in picked.suite]
    for name, src in (("old", base), ("new", cand), ("mix", cand)):
        kernel_box.copy(src, ws / name)
    for rel in boxed_tests:  # while the existing tests run on the candidate, tests/added/ is absent (it runs apart, in the sandbox)
        (ws / "mix" / rel).unlink()
    kernel_box.copy(cand, box / "new")
    env, env_in_box = kernel_box.check_env(ws), kernel_box.box_env(box)
    if quiet := os.environ.get(survivors.QUIET_PASSES_ENV):  # tests only; the box keeps its bare environment
        env[survivors.QUIET_PASSES_ENV] = quiet
    envs = {"old": env, "mix": {**env, HELD_BACK_ENV: "\n".join(boxed_tests)}}
    # Many existing checks need "the running Kernel is a git repo" (kernels._store_running); on a bare copy they fail on any Kernel
    for name in ("old", "mix"):
        for argv in (("init", "-q", "-b", "master"), ("add", "-A"),
                     ("-c", "user.name=sia-check", "-c", "user.email=sia-check@localhost", "-c", "commit.gpgsign=false",
                      "commit", "-q", "-m", "kernel-check")):
            subprocess.run(["/usr/bin/git", *argv], cwd=ws / name, env=env, capture_output=True, check=False)
    logs = Path(a.get("log_dir") or k.runs_dir / a["id"])
    logs.mkdir(parents=True, exist_ok=True)
    k.record.event("kernel_checks_started", a["id"], added_tests=added_tests, suite_names=list(st.suite_names),
                   suite=suite, boxed_names=[name for name, _ in picked.boxed], elsewhere=list(picked.elsewhere),
                   boxed=list(BOXED), unboxed=list(UNBOXED))

    def run(label: str, cwd: str, *argv: str, boxed: bool = False) -> tuple[str, str, int]:
        log = logs / f"{len(list(logs.glob('*.out'))) + 1:03d}-{label}.out"
        command = [sys.executable, *argv]
        if boxed:
            command = [kernel_box.SANDBOX_EXEC, "-p", kernel_box.box_profile(k, box), *command]
        kind, code, left = kernel_box.run(k, command, (box if boxed else ws) / cwd, log, float(st.checks_timeout_seconds),
                                time_left, env_in_box if boxed else envs[cwd])
        if left:
            left_behind.append(f"{label} ({left}, {'in the outer sandbox' if boxed else 'outside the sandbox, with nothing holding it'})")
            k.record.event("kernel_check_left_processes", a["id"], check=label, count=left, boxed=boxed)
        return kind, " ".join(_read(log).splitlines()[-6:]), code

    def ended(kind: str, what: str) -> tuple[str, str, dict] | None:
        if kind in ("stopped", "time_limit"):
            return kind, "", {}
        if kind == "timeout":
            return "finished", f"{what} ran {st.checks_timeout_seconds} seconds without finishing; counted as failed", {}
        return None

    # 1. There and back again: the old Kernel, the candidate, then the old Kernel again, each does one full Run (fake
    # agents, fake GitHub). Checked with the old Kernel's code.
    rec = begin(a, "roundtrip", save)
    kind, tail, code = run("kernel-roundtrip", "old", "-m", "kernel.roundtrip_check", "--old", str(ws / "old"),
                           "--new", str(ws / "new"))
    stop = ended(kind, "there and back again")
    if stop:
        return stop
    if code != 0:
        return "finished", "there and back again failed: " + brief(tail, 800), {}
    end(a, rec, save=save)

    # 2. The existing tests on the candidate: only those related to the change (kernel_line.pick_tests), and all must pass
    #    (with parallel runs, bin/test runs a failed group again on its own).
    rec, held, unable = begin(a, "old_tests", save), _tests_of(cand), ""
    if not (ws / "mix" / SUITE[0] / SUITE[1]).is_file():
        unable = "this Kernel has no bin/test, so \"existing checks on the new Kernel\" cannot run"
    elif held is None:
        unable = "the candidate's tests could not be listed, so whether each gives a result cannot be told"
    if unable:
        end(a, rec, unable, NOT_HERE)
        return "finished", unable, {}
    within = () if st.suite_names else ("--start-within", str(st.tests_start_within_seconds))
    kind, tail, code = run("kernel-suite", "mix", "bin/test", "--json", str(ws / "mix.json"), *within, *suite)
    stop = ended(kind, "the existing checks on the candidate")
    if stop:
        return stop
    rows = result_rows(ws, "mix.json")
    late = sorted(r["id"] for r in rows or [] if r["status"] == LATE)
    rows = [r for r in rows or [] if r["status"] != LATE]
    bad = sorted(r["id"] for r in rows if r["status"] not in ("ok", "skip"))
    asked = {t for t in held for name in suite if t == name or t.startswith(name + ".")}
    seen = {r["id"] for r in rows} | set(late)
    silent = sorted(asked - seen)  # asked for, and no result
    if not rows or (code != 0 and not bad):  # refused whatever the old Kernel does: no failed test explains the exit code
        return "finished", ("the existing checks on the candidate failed: the check did not finish normally: "
                            + (f"these gave no result: {_first(silent)}; its last lines: " if silent else "") + brief(tail, 400)), {}
    # The failed and skipped items run on the old Kernel in the same environment, for comparison. Two uses:
    # 1. What is not skipped on the old Kernel may not be skipped on the candidate: without comparing, skipping a check on the candidate would switch it off.
    # 2. Items the old Kernel itself fails in this environment (throwaway home, no login) are not the candidate's
    # fault (a-0353: 8 items in the full run need a real login).
    #    These get an event of their own and go in the result: this step does not really check them, so they must run elsewhere with a login (ADR-0023).
    unsure, old_rows = [r for r in rows if r["status"] != "ok"], None
    if unsure:
        kind, tail, _ = run("kernel-suite-baseline", "old", "bin/test", "--json", str(ws / "old.json"),
                            *sorted({r["id"] for r in unsure}))
        stop = ended(kind, "the existing checks on the old Kernel (the base)")
        if stop:
            return stop
        old_rows = result_rows(ws, "old.json")
    # The items that gave no result are asked of the old Kernel after that and apart: run beside a failed item, they
    # could make it fail there too and so excuse it.
    mute, lost, known = [], [], {_file_of(t) for t in seen | asked}
    blank = sorted(n for n in set(suite) if _file_of(n) in new_files and _file_of(n) not in known)
    if silent or blank:
        kind, tail, _ = run("kernel-suite-no-result", "old", "bin/test", "--json", str(ws / "silent.json"), *silent, *blank)
        stop = ended(kind, "the existing checks on the old Kernel (the base)")
        if stop:
            return stop
        gave = result_rows(ws, "silent.json") if (ws / "silent.json").exists() or NONE_FOUND not in tail else []
        mute, lost = _missed(base, silent, blank, gave)
    set_aside = _set_aside(rows, old_rows, mute)
    _tests_inside(a, rows, lost, late, set_aside, st.suite_names)
    broken, here = _broken_by_candidate(old_rows, rows)
    here = sorted(here + mute)
    aside = f" ({len(here)} more fail on the old Kernel too in this check environment and were not counted)" if here else ""
    if broken:
        return "finished", f"the existing checks on the candidate failed: these did not pass: {_first(broken)}{aside}", {}
    if lost:
        return "finished", ("the existing checks on the candidate failed: these gave no result, and do on the old Kernel or "
                            f"are not in it: {_first(lost)}{aside}{WRITE_INSTEAD}"), {}
    skipped = _newly_skipped(old_rows, rows)
    if skipped:
        return "finished", ("the existing checks on the candidate failed: these were skipped on the candidate "
                            "(not on the old Kernel): " + ", ".join(skipped[:5])), {}
    a["kernel_line"].update(not_runnable_here=here, not_reached=late)
    passed = len({r["id"] for r in rows} - set(set_aside))
    _end_old_tests(a, rec, passed, set_aside, late, st.suite_names, save)
    if late:
        k.record.event("kernel_checks_not_reached", a["id"], tests=late, ran=len(rows))
    if here:
        k.record.event("kernel_checks_not_runnable_here", a["id"], tests=here, ran=len(rows))
    old_tests = True if not st.suite_names else f"only a part ran ({', '.join(st.suite_names)}, {len(rows)} items)"

    # 3. The candidate's new tests: they run in the outer sandbox. These files had no shape check; they are the least bound code in the candidate.
    added_count = 0
    there = f"for another system (ONLY_ON), so not run here: {_first(list(picked.elsewhere))}" if picked.elsewhere else ""
    if not picked.boxed:
        not_run(a, "new_tests", there or "no test in tests/added/ is related to this change")
    else:
        rec = begin(a, "new_tests", save)
        if not os.access(kernel_box.SANDBOX_EXEC, os.X_OK):
            unable = (f"this machine has no {kernel_box.SANDBOX_EXEC}, so the outer sandbox cannot start; "
                      "new checks do not run outside the sandbox")
            end(a, rec, unable, NOT_HERE)
            return "finished", unable, {}
        names = [name for name, _ in picked.boxed]  # the module names bin/test --added gives when loading by path, or those plus a class name
        kind, tail, code = run("kernel-new-tests", "new", "bin/test", "--added", "--json", str(box / "added.json"), *names,
                               boxed=True)
        stop = ended(kind, "the new checks")
        if stop:
            return stop
        # The box's processes wrote these results: read them only as data; any name that breaks the rules is not taken.
        mine = [r for r in (result_rows(box, "added.json") or [])
                if isinstance(r["id"], str) and r["id"].startswith(tuple(m + "." for m in names))
                and kernel_line.PLAIN_PATH.fullmatch(r["id"]) and len(r["id"]) <= 200]
        just = tuple(m + "." for m in picked.fresh)
        fresh = [r for r in mine if r["id"].startswith(just)]
        added_count = len(fresh)  # count only those added this time; ones installed earlier may run too but do not count
        # Added this time: a skip is not a pass. Installed earlier: skips as before
        bad = sorted({r["id"] for r in fresh if r["status"] != "ok"} | {r["id"] for r in mine if r["status"] not in ("ok", "skip")})
        silent = [m for m in names if m in picked.fresh and not any(r["id"].startswith(m + ".") for r in mine)]
        if code != 0 or bad or silent or not mine:
            why = ("these did not pass: " + ", ".join(bad[:5])) if bad else (
                f"not one item came out ({', '.join(silent[:5])})" if silent or not mine else "the check command did not end normally")
            return "finished", (f"the candidate's new checks failed: {why} (new checks run in the outer sandbox: "
                                "they may only write a throwaway folder, have no network, "
                                "and cannot start instances; checks that need these fail)"), {}
        good = sum(r["status"] == "ok" for r in mine)
        skipped = len(mine) - good
        end(a, rec, f"{_count(good, 'test')} passed" + (f", {skipped} did not run: installed earlier, and skipped here" if skipped else "")
            + (f"; {there}" if there else ""), NOT_HERE if not good else PART if skipped or there else PASSED, save)
    k.record.event("kernel_checks_passed", a["id"], ran=len(rows), added=added_count)
    return "finished", "", {"evidence": {"old_tests": old_tests, "new_tests": True, "canary": True, "roundtrip": True},
                            "counts": {"old_tests": passed, "new_tests": added_count}}
