"""The checks an approved Kernel candidate passes before it is switched in (protected Kernel, ADR-0023).

`checks` makes two throwaway directories and runs there: the round trip between the old and the new Kernel (the
candidate does one full Run on the way), the existing tests on the old Kernel and on the candidate, compared with
each other (outside the sandbox: they start instances), and the candidate's new tests inside the outer box.
A process a check leaves behind fails the candidate.
"""

from __future__ import annotations

import json
import os
import subprocess
import tempfile
from pathlib import Path

from kernel import filelock, kernel_box, kernel_gate, kernel_line, survivors
from kernel.records import brief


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


# ====================================================================== Checks after approval and before the swap
# (the candidate's code runs outside the sandbox)

AFTER_APPROVAL = ("old_tests", "new_tests", "canary", "roundtrip")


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
    return [r for r in data if not r.get("fixture")] if ok else None


def _broken_by_candidate(base_rows: list[dict] | None, rows: list[dict]) -> tuple[list[str], list[str]]:
    """Split the candidate run's failures in two: (broken by the candidate, failing on the old Kernel too in this
    environment). With no base, all count as the candidate's."""
    old_bad = {r["id"] for r in base_rows or [] if r["status"] not in ("ok", "skip")}
    bad = sorted(r["id"] for r in rows if r["status"] not in ("ok", "skip"))
    return [i for i in bad if i not in old_bad], [i for i in bad if i in old_bad]


def _against_baseline(base_rows: list[dict] | None, rows: list[dict]) -> str:
    """Compare the candidate run with the base (old tests on the old Kernel): the same items must run and the same must
    be skipped. Empty string if so, else the reason.
    Pass or fail is not looked at here: that is _broken_by_candidate's job."""
    if not base_rows:
        return "the base did not come out (the existing checks on the old Kernel left no result), so what ran and what was skipped cannot be compared"

    def some(ids) -> str:
        ids = sorted(ids)
        return ", ".join(ids[:5]) + (f" and more, {len(ids)} in all" if len(ids) > 5 else "")
    old, new = {r["id"] for r in base_rows}, {r["id"] for r in rows}
    old_skip = {r["id"] for r in base_rows if r["status"] == "skip"}
    new_skip = {r["id"] for r in rows if r["status"] == "skip"}
    if old - new:
        return f"these items ran on the old Kernel but not on the candidate: {some(old - new)}"
    if new - old:
        return (f"the candidate ran items the old Kernel does not have: {some(new - old)} "
                "(the existing checks did not change one character, so there should be none)")
    if new_skip - old_skip:
        return f"these items ran on the old Kernel but were skipped on the candidate: {some(new_skip - old_skip)}"
    if old_skip - new_skip:
        return (f"these items were skipped on the old Kernel but ran on the candidate: {some(old_skip - new_skip)} "
                "(not the same as the base; a person should look)")
    return ""


def _newly_skipped(base_rows: list[dict] | None, rows: list[dict]) -> list[str]:
    """Items skipped on the candidate that were not skipped (or did not exist) on the old Kernel."""
    old = {r["id"] for r in base_rows or [] if r["status"] == "skip"}
    return sorted(r["id"] for r in rows if r["status"] == "skip" and r["id"] not in old)


LATE = "late"  # bin/test --start-within: items not yet reached when time ran out
BOXED = ("new_tests",)  # run in the outer sandbox
# they start instances (an inner sandbox), so they can only run outside the sandbox; the environment is written from
# nothing and the home is used once
UNBOXED = ("roundtrip", "old_tests")


def checks(k, a: dict, base: Path, cand: Path, st: kernel_gate.Settings, time_left) -> tuple[str, str, dict]:
    """Returns (ending, the reason it failed, {"evidence": ..., "counts": ...}). Ending: finished / stopped / time_limit.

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
        return _left_verdict(_checks_in(k, a, base, cand, st, time_left, out, box, left_behind), left_behind)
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
               left_behind: list[str]) -> tuple[str, str, dict]:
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
                                time_left, env_in_box if boxed else env)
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
    kind, tail, code = run("kernel-roundtrip", "old", "-m", "kernel.roundtrip_check", "--old", str(ws / "old"),
                           "--new", str(ws / "new"))
    stop = ended(kind, "there and back again")
    if stop:
        return stop
    if code != 0:
        return "finished", "there and back again failed: " + brief(tail, 800), {}

    # 2. The existing tests on the candidate: only those related to the change (kernel_line.pick_tests), and all must pass
    #    (with parallel runs, bin/test runs a failed group again on its own).
    if not (ws / "mix" / SUITE[0] / SUITE[1]).is_file():
        return "finished", "this Kernel has no bin/test, so \"existing checks on the new Kernel\" cannot run", {}
    within = () if st.suite_names else ("--start-within", str(st.tests_start_within_seconds))
    kind, tail, code = run("kernel-suite", "mix", "bin/test", "--json", str(ws / "mix.json"), *within, *suite)
    stop = ended(kind, "the existing checks on the candidate")
    if stop:
        return stop
    rows = result_rows(ws, "mix.json")
    late = sorted(r["id"] for r in rows or [] if r["status"] == LATE)
    rows = [r for r in rows or [] if r["status"] != LATE]
    bad = sorted(r["id"] for r in rows if r["status"] not in ("ok", "skip"))
    if not rows or (code != 0 and not bad):
        return "finished", f"the existing checks on the candidate failed: the check did not finish normally: {brief(tail, 400)}", {}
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
    broken, here = _broken_by_candidate(old_rows, rows)
    aside = f" ({len(here)} more fail on the old Kernel too in this check environment and were not counted)" if here else ""
    if broken:
        return "finished", ("the existing checks on the candidate failed: these did not pass: " + ", ".join(broken[:5])
                            + (f" and more, {len(broken)} in all" if len(broken) > 5 else "") + aside), {}
    skipped = _newly_skipped(old_rows, rows)
    if skipped:
        return "finished", ("the existing checks on the candidate failed: these were skipped on the candidate "
                            "(not on the old Kernel): " + ", ".join(skipped[:5])), {}
    a["kernel_line"].update(not_runnable_here=here, not_reached=late)
    if late:
        k.record.event("kernel_checks_not_reached", a["id"], tests=late, ran=len(rows))
    if here:
        k.record.event("kernel_checks_not_runnable_here", a["id"], tests=here, ran=len(rows))
    old_tests = True if not st.suite_names else f"only a part ran ({', '.join(st.suite_names)}, {len(rows)} items)"

    # 3. The candidate's new tests: they run in the outer sandbox. These files had no shape check; they are the least bound code in the candidate.
    added_count = 0
    if picked.boxed:
        if not os.access(kernel_box.SANDBOX_EXEC, os.X_OK):
            return "finished", (f"this machine has no {kernel_box.SANDBOX_EXEC}, so the outer sandbox cannot start; "
                                "new checks do not run outside the sandbox"), {}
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
    k.record.event("kernel_checks_passed", a["id"], ran=len(rows), added=added_count)
    return "finished", "", {"evidence": {"old_tests": old_tests, "new_tests": True, "canary": True, "roundtrip": True},
                            "counts": {"old_tests": len(rows), "new_tests": added_count}}
