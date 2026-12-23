"""There and back again: the old and new Kernels can read each other's state (the protected Kernel, ADR-0023 point 6).

Whether we can go back after swapping in a new Kernel depends on whether the old Kernel can read the state the new one wrote. This check uses a throwaway
home with fake agents and a fake GitHub (no network, no cost) and lets the two Kernels take turns, each doing one full Run:

    the old Kernel does one -> the new Kernel does one next -> back to the old Kernel for one more

Each step must: approve an Order, finish it, swap in a new version, and `sia status` must work. If any step fails, there is no way back (or no way over).
Different state formats (STATE_FORMAT) of the two Kernels also fail: such a switch can only drain, and a rollback is not assured.

Run on its own:
    python3 -m kernel.roundtrip_check --old <old Kernel's repo root> --new <new Kernel's repo root>
Exit status 0 passes, 1 fails (the problems printed one by one).

It runs both Kernels' code and cannot go in a sandbox (a Kernel Run starts sandboxes, and a sandbox cannot start
inside one): do not call it before the candidate Kernel is approved.
"""

from __future__ import annotations

import argparse
import json
import os
import signal
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from kernel import kernels
from kernel.github_channel import FakeGitHub

STEP_TIMEOUT_SECONDS = 300
LIMITS = {"per_attempt_usd": 5.0, "per_attempt_minutes": 10, "total_usd": 50.0}
STEPS = (("old", "the old Kernel does a Run first"), ("new", "the new Kernel does a Run next"), ("old", "back to the old Kernel for one more Run"))

_NOTE = ("## What changed\nAdded a file, for the there-and-back-again check.\n\n## What ran\nThe checks.\n\n"
         "## What did not run\nNothing.\n\n## Returns\n0\n")
_REVIEWER = {"turns": [{"result": {"verdict": "pass", "report": "found no reason it should not pass", "change_note": _NOTE},
                        "write_files": {"change-note.md": _NOTE}},
                       {"result": {"done": True}}]}
# The self-change check part: the script the fake agent uses (the prompt has no Order number).
_SELF_CHECK = {
    "implementer": {"turns": [{"result": {"skill": "implement"}},
                              {"follow_self_check": True, "commit": "do the self-change task", "result": {"handoff": "review"}},
                              {"result": {"done": "done"}}]},
    "reviewer": _REVIEWER,
}


def _implementer(n: int) -> dict:
    # Each Order writes a different file: each step really swaps in a new version.
    return {"turns": [{"result": {"skill": "implement", "args": "do the Order"}},
                      {"write_files": {f"sia/roundtrip_{n}.py": f"VALUE = {n}\n", ".sia/plan.md": "Plan: add a file."},
                       "commit": f"add roundtrip_{n}", "result": {"handoff": "review"}},
                      {"result": {"done": "done"}}]}


def _config() -> dict:
    numbers = range(1, len(STEPS) + 1)
    return {"limits": LIMITS,
            "agent": {"adapter": "fake", "behaviors": {
                "implementer": {**_SELF_CHECK["implementer"], "items": {str(n): _implementer(n) for n in numbers}},
                "reviewer": {**_SELF_CHECK["reviewer"], "items": {str(n): _REVIEWER for n in numbers}}}},
            "github": {"kind": "fake"}, "decision_maker": {"kind": "fake"}}


def _sia(python: str, root: Path, home: Path, *args: str) -> tuple[int, str]:
    proc = subprocess.Popen([python, str(root / "bin" / "sia"), "--home", str(home), *args], stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, text=True, stdin=subprocess.DEVNULL, start_new_session=True)
    try:
        out, _ = proc.communicate(timeout=STEP_TIMEOUT_SECONDS)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(proc.pid, signal.SIGKILL)  # the whole process group, not only the one started directly
        except (ProcessLookupError, PermissionError):
            pass
        proc.communicate()
        return -1, f"did not end within {STEP_TIMEOUT_SECONDS} seconds"
    return proc.returncode, out


def _tail(text: str) -> str:
    return " / ".join(text.strip().splitlines()[-4:])[:500]


def check(old: Path, new: Path, python: str = sys.executable) -> list[str]:
    """An empty list on a pass, else the problems in plain words. old and new are the two Kernels' repo roots (each with bin/sia)."""
    roots = {"old": Path(os.path.realpath(old)), "new": Path(os.path.realpath(new))}
    for which, root in roots.items():
        if not (root / "bin" / "sia").is_file():
            return [f"{root} does not look like a Kernel (no bin/sia)"]
    problems = []
    formats = {which: kernels.format_of(root) for which, root in roots.items()}
    if formats["old"] != formats["new"]:
        problems.append(f"the two Kernels' state formats differ (old {formats['old']}, new {formats['new']}): it can only switch by draining, "
                        "and a rollback after the swap is not assured")
    home = Path(os.path.realpath(tempfile.mkdtemp(prefix="sia-roundtrip-")))
    try:
        (home / "kernel").mkdir()
        (home / "kernel" / "config.json").write_text(json.dumps(_config(), ensure_ascii=False))
        gh = FakeGitHub(home / "kernel" / "state" / "fake-github.json")
        for i, (which, name) in enumerate(STEPS, start=1):
            why = _step(python, roots[which], home, gh, i)
            if why:
                problems.append(f"step {i} ({name}) failed: {why}")
                break
    finally:
        shutil.rmtree(home, ignore_errors=True)
    return problems


def _step(python: str, root: Path, home: Path, gh: FakeGitHub, i: int) -> str:
    number = gh.create_issue(f"there and back again {i}", f"Acceptance: sia/roundtrip_{i}.py exists.")
    for args in (("approve", str(number)), ("serve", "--until-idle"), ("status",)):
        code, out = _sia(python, root, home, *args)
        if code != 0 or "Traceback" in out:
            return f"`sia {' '.join(args)}` exit code {code}, last output: {_tail(out)}"
    # Success is judged only by the Kernel's own exit code and whether a new version was swapped in: how the Run state
    # is written is each Kernel's own business, not read here.
    try:
        current = int((home / "kernel" / "versions" / "current").read_text().strip())
    except (OSError, ValueError):
        return "cannot read the current version's number"
    if current != i + 1:
        said = " / ".join(x for x in out.strip().splitlines() if x.strip())[:1500]
        return f"the current version should be version {i + 1}, but it is version {current}. `sia status` says: {said}"
    return ""


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(prog="python3 -m kernel.roundtrip_check", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--old", required=True, help="the old Kernel's repo root")
    ap.add_argument("--new", required=True, help="the new Kernel's repo root")
    args = ap.parse_args(argv)
    problems = check(Path(args.old), Path(args.new))
    for p in problems:
        print(p)
    if not problems:
        print(f"Passed: the two Kernels took turns doing {len(STEPS)} Runs, and each reads the other's state.")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
