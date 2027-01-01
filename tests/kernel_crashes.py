"""A change of SIA's Kernel goes in while the process that carries it is killed at any moment (tests/crashes.py says how).

It is frozen, waits for a person's yes, is checked, merged and put in use. The Kernel here is small: the program files, without the tests.
What the home and master hold then must be what they hold without the crash.

    python3 -m tests.kernel_crashes [ways …] [--jobs 40]
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

from kernel import desks, kernel_approval, kernel_checks, kernel_flow, kernel_gate, kernels, landing, order_ops, review_copy, runs
from tests import crashes
from tests.crashes import MINE, TITLE, put, text

REPO = Path(kernels.__file__).resolve().parents[1]
BASE, NEXT = "k1", "The next one"
A_FILE = "kernel/status.py"


def git(cwd: Path, *args: str) -> str:
    who = {f"GIT_{x}_{y}": "t@t" for x in ("AUTHOR", "COMMITTER") for y in ("NAME", "EMAIL")}
    return subprocess.run(["git", "-c", "init.defaultBranch=master", "-c", "maintenance.auto=false", *args], cwd=cwd, check=True,
                          capture_output=True, text=True, env={**os.environ, **who, "GIT_CONFIG_GLOBAL": "/dev/null"}).stdout


@dataclass(frozen=True)
class Way(crashes.Way):
    says: str = "approve"  # the person
    checks: str = ""


def small_kernel(at: Path) -> None:
    for rel in ("kernel", "guard"):
        shutil.copytree(REPO / rel, at / rel, ignore=shutil.ignore_patterns("__pycache__", "vendor", "*.md"))
    (at / "bin").mkdir()
    shutil.copy2(REPO / "bin" / "sia", at / "bin" / "sia")
    put(at, {"tests/__init__.py": "", "tests/added/test_one.py": "import unittest\n"})


CHANGED = {A_FILE: (REPO / A_FILE).read_text() + "\n\nMINE = 1\n"}


class Trial(crashes.Trial):
    PLACES = ("kernel_flow.py", "kernel_pr.py", "kernels.py", "kernel_approval.py")
    MORE = {"docs/more.md": "MORE\n"}
    WAYS = {
        "approved": Way(CHANGED, mine={A_FILE: "MINE = 1"}, same=True),
        "merges": Way(CHANGED, theirs={"docs/theirs.md": "THEIRS\n"}, mine={A_FILE: "MINE = 1"}),
        "turned down": Way(CHANGED, says="reject", ends="failed", told="did not approve", refused_by="approver"),
        "its checks fail": Way(CHANGED, checks="test_status failed", ends="failed", told="test_status failed"),
        "not allowed": Way({"guard/logic.py": "x = 1\n"}, ends="failed", told="static gate failed"),
        "nothing": Way({}, nothing=True),
    }

    def build(self) -> None:
        k = super().build(kernel_line={"enabled": True, "scope": "all"})
        kernels.install_tree(k, BASE, small_kernel, {"ref": BASE, "from": None, "repo": None})
        kernels.save_state(k, {"current": BASE})
        guard = self.home / "kernel" / "guard" / "state.json"
        guard.parent.mkdir(parents=True)
        guard.write_text(json.dumps({"good": BASE}))
        self.master, self.remote = self.root / "master", desks.sia(k).gh._repo() if hasattr(desks.sia(k).gh, "_repo") else self._far(k)
        shutil.copytree(kernels.path_of(k, BASE), self.master, ignore=shutil.ignore_patterns(".sia-kernel.json"))
        git(self.master, "init", "-q")
        self.push({}, "k1")
        for title in (TITLE, NEXT):
            n = desks.sia(k).gh.create_issue(title, "Acceptance: it is there.", labels=("kernel-line",))
            done, said = order_ops.approve(k, [str(n)])
            assert done, said

    def _far(self, k) -> Path:
        gh = desks.sia(k).gh
        while not hasattr(gh, "_repo"):
            gh = getattr(gh, "inner", None) or gh._chan
        return gh._repo()

    def push(self, files: dict, title: str) -> None:
        put(self.master, files)
        git(self.master, "add", "-A")
        git(self.master, "commit", "-q", "-m", title)
        git(self.master, "push", "-q", str(self.remote), "HEAD:refs/heads/master")

    def lands(self, title: str, files: dict) -> None:
        """Somebody else's change comes into master, once."""
        if title not in git(self.master, "log", "--format=%s", "--all").splitlines():
            git(self.master, "pull", "-q", "--ff-only", str(self.remote), "master")
            self.push(files, title)

    def stand_in(self) -> None:
        super().stand_in()
        kernel_gate.not_here = lambda: ""
        kernel_checks.checks = self.own(lambda *_, **__: ("finished", self.way.checks, {
            "evidence": {"old_tests": True, "new_tests": True, "roundtrip": True}, "counts": {}}))

    def works(self, k, a, impl: Path) -> None:
        base = review_copy.baseline_dir(k, a)
        if kernel_approval.fingerprint(base) != kernel_approval.fingerprint(kernels.path_of(k, a["kernel_line"]["base"])):
            self.say("the start on record is not the Kernel in use")
        put(impl, self.way.first)
        if self.way.theirs:
            self.lands("theirs", self.way.theirs)

    def order(self, n: int = 1, title: str = TITLE) -> dict:
        return {"number": n, "title": title, "body": "Acceptance: it is there.", "labels": ["kernel-line"]}

    def asks_for(self, k, a: dict) -> None:
        if not runs.is_waiting(a):
            return super().asks_for(k, a)
        self.own(self.decides)(k, a)
        assert not kernel_flow.holding(k, a), f"it still waits: {a['reason'][:300]}"

    def decides(self, k, a: dict) -> None:
        d, fp = kernel_gate.state_dir(k), a["kernel_line"]["fingerprint"]
        if self.way.theirs:  # while it waits, too: then it is merged as another commit than the one it was opened with
            self.lands("more", self.MORE)
        if kernel_approval.verdict_for(d, MINE, fp) is None:
            kernel_approval.give_verdict(d, run=MINE, fingerprint=fp, verdict=self.way.says, note="I read it")

    def comes_later(self, k) -> None:
        self.lands("later", self.on_top("docs/later.md", "LATER\n", self.show))

    def show(self, rel: str) -> str:
        """A file of master as it is now."""
        return subprocess.run(["git", "--git-dir", str(self.remote), "show", f"master:{rel}"], capture_output=True, text=True).stdout

    def next_one(self, k, cfg, team) -> None:
        a = landing.start(k, NEXT, cfg, self.order(2, NEXT))
        if a["kernel_line"].get("base") != kernels.current(k):
            self.say(f"the next Run starts from {a['kernel_line']}, not from {kernels.current(k)}")

    def wrong(self, k, a: dict, later: bool, over: bool) -> list[str]:
        out, comes_in, now, show = [], self.way.ends == "succeeded" and not self.way.nothing, kernels.state(k), self.show
        line = a.get("kernel_line") or {}
        if (now.get("current") != BASE) != comes_in or comes_in and (now["current"] != line.get("installed") or now.get("previous") != BASE):
            out.append(f"in use is {now.get('current')}, before it {now.get('previous')}, and the Run put in {line.get('installed')}")
        for rel, want in self.way.mine.items():
            if want not in text(kernels.path_of(k, now.get("current")), rel) or want not in show(rel):
                out.append(f"{rel} of the Kernel in use or of master lacks {want!r}")
        for rel in [*self.way.theirs, *(self.MORE if self.way.theirs else []), *(["docs/later.md"] if later else [])]:
            if not show(rel):
                out.append(f"{rel} of somebody else is gone from master")
        titles = git(self.home, "--git-dir", str(self.remote), "log", "--first-parent", "--format=%s", "master").splitlines()
        if sum(TITLE in t for t in titles) != self.comes_in():
            out.append(f"commits of this Run: {titles}")
        prs = [p["state"] for p in json.loads((self.remote.parent / "fake-github.json").read_text())["prs"].values() if p["head"].endswith(MINE)]
        if prs not in ([["merged"]] if self.comes_in() else [[], ["closed"]]):
            out.append(f"its pull requests: {prs}")
        d = kernel_gate.state_dir(k)
        left = [x["run"] for x in kernel_approval.pending(d)] + [p.name for p in [*(d / "candidates").glob("*"), *kernels.store(k).glob(".tmp-*")]]
        if left and not over:
            out.append(f"left behind: {left}")
        stored = sorted(p.name for p in kernels.store(k).iterdir() if p.is_dir() and not p.name.startswith("."))
        if stored != sorted({BASE, now.get("current")}):
            out.append(f"the store holds {stored}")
        switched = len(self.on_record("kernel_switched"))
        if switched != comes_in:
            out.append(f"the switch is on record {switched} times")
        return out


if __name__ == "__main__":
    sys.exit(crashes.main(Trial, sys.argv[1:]))
