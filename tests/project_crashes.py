"""The finished work of a project is delivered while the process that carries it is killed at any moment (tests/crashes.py says how).

Each way is gone twice: for a project whose repository is on GitHub (a stand-in), and for one that is a folder of the person's on this
computer. What the project holds then must be what it is without the crash, and the person must hear the same.

    python3 -m tests.project_crashes [ways …] [--jobs 40]
"""

from __future__ import annotations

import contextlib
import json
import os
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from kernel import candidate_checks, changes, desks, github_channel, order_ops, own_folder, project_tree, projects, review_copy
from kernel.limits import ConfigError
from tests import crashes
from tests.crashes import LINES, MINE, TITLE, line, put, text

NAME, NEXT = "shop", "The next one"
A_FILE = "shared.txt"


def git(cwd: Path, *args: str) -> str:
    who = {f"GIT_{x}_{y}": "t@t" for x in ("AUTHOR", "COMMITTER") for y in ("NAME", "EMAIL")}
    return subprocess.run(["git", "-c", "init.defaultBranch=main", "-c", "maintenance.auto=false", *args], cwd=cwd, check=True,
                          capture_output=True, text=True, env={**os.environ, **who, "GIT_CONFIG_GLOBAL": "/dev/null"}).stdout


@dataclass(frozen=True)
class Way(crashes.Way):
    check: Callable[[Path], str] = lambda tree: ""
    here: bool = False  # the project is a folder of the person's
    refusals: int = 0  # how often GitHub does not merge it, -1 for always. Then its check passes the first time, whatever it finds
    silent: int = 0  # how often GitHub does not answer when its pull request is to be closed, and then when the comment is to be left


def fits(tree: Path) -> str:
    return "test_shop failed: NEEDS is old" if "NEEDS = old" in text(tree, "mine.txt") else ""


BOTH = line(line(LINES, 3, "L3 = 'theirs'\nM3 = 'mine'"), 13, "L12 = 'theirs'")
_WAYS = {
    "alone": dict(first={"mine.txt": "M = 1\n"}, mine={"mine.txt": "M = 1"}, same=True),
    "merges": dict(first={"mine.txt": "M = 1\n", A_FILE: line(LINES, 3, "L3 = 'mine'")}, theirs={A_FILE: line(LINES, 12, "L12 = 'theirs'")},
                   mine={"mine.txt": "M = 1", A_FILE: "L3 = 'mine'"}),
    "same change": dict(first={A_FILE: line(LINES, 3, "L3 = 'theirs'")}, theirs={A_FILE: line(LINES, 3, "L3 = 'theirs'")}, nothing=True),
    "conflict": dict(first={"mine.txt": "M = 1\n", A_FILE: line(LINES, 3, "L3 = 'mine'")}, again=({A_FILE: BOTH},),
                     theirs={A_FILE: line(line(LINES, 3, "L3 = 'theirs'"), 12, "L12 = 'theirs'")},
                     mine={"mine.txt": "M = 1", A_FILE: "M3 = 'mine'"}),
    "fails once": dict(first={"mine.txt": "NEEDS = old\n"}, again=({"mine.txt": "NEEDS = new\n"},), check=fits,
                       mine={"mine.txt": "NEEDS = new"}),
    "fails once merged": dict(first={"mine.txt": "NEEDS = old\n"}, again=({"mine.txt": "NEEDS = new\n"},), theirs={"theirs.txt": "API = new\n"},
                              check=lambda tree: fits(tree) if text(tree, "theirs.txt") else "", mine={"mine.txt": "NEEDS = new"}),
    "may not hold": dict(first={"mine.txt": "M = 1\n", ".github/workflows/x.yml": "on: push\n"}, again=({".github/workflows/x.yml": None},),
                         mine={"mine.txt": "M = 1"}),
    "its tests fail": dict(first={"mine.txt": "M = 1\n"}, check=lambda tree: "test_mine failed" if text(tree, "mine.txt") else "",
                           ends="failed", told="test_mine failed"),
    "never merges": dict(first={"mine.txt": "M = 1\n"}, check=lambda tree: "test_mine failed" if text(tree, "mine.txt") else "", refusals=-1,
                         ends="failed", told="test_mine failed"),
    "a person merges it": dict(first={"mine.txt": "NEEDS = old\n"}, again=({"mine.txt": "NEEDS = new\n"},), check=fits, refusals=1,
                               mine={"mine.txt": "NEEDS = new"}),
    "does not pass again": dict(first={"mine.txt": "M = 1\n"}, check=lambda tree: "test_mine failed" if text(tree, "mine.txt") else "", refusals=-1,
                                silent=1, passes=False, ends="failed", told="Review did not pass it"),
    "nothing": dict(first={}, nothing=True),
}


class Trial(crashes.Trial):
    PLACES = ("project_flow.py", "project_tree.py", "own_folder.py")
    WAYS = {f"{name}, {'in a folder' if here else 'on GitHub'}": Way(**way, here=here)
            for here in (True, False) for name, way in _WAYS.items() if not (here and ("refusals" in way or name == "may not hold"))}

    def __init__(self, way: str, root: Path) -> None:
        super().__init__(way, root)
        self.far = not self.way.here
        self.folder = root / "person" / NAME  # the person's own, or the one from which somebody else pushes

    def build(self) -> None:
        here = self.way.here
        k = super().build(
            github={"kind": "local" if here else "fake"}, self_resume={"backoff_seconds": 0, "max_per_run": 6},
            projects={NAME: {"repo": f"local/{NAME}" if here else f"someone/{NAME}", "branch": "main", "check": ["true"],
                             **({"folder": str(self.folder)} if here else {})}})
        channel = project_tree.channel(k, projects.registered(k)[NAME])
        while not hasattr(channel, "_repo"):
            channel = getattr(channel, "inner", None) or channel._chan
        self.github, self.remote = channel, channel._repo()
        self.folder.mkdir(parents=True)
        git(self.folder, "init", "-q")
        self.commit({A_FILE: LINES, "README.md": "A shop.\n"}, "what the project had")
        self.push()
        for title in (TITLE, NEXT):
            n = desks.sia(k).gh.create_issue(title, "Acceptance: it is there.", labels=(f"project:{NAME}",))
            done, said = order_ops.approve(k, [str(n)])
            assert done, said
        if self.way.refusals:
            self.github._write({**self.github._load(), "fail": {"merge_pr": self.way.refusals, "close_pr": self.way.silent,
                                                                "pr_comment": self.way.silent}})

    def commit(self, files: dict[str, str | None], title: str) -> None:
        put(self.folder, files)
        git(self.folder, "add", "-A")
        git(self.folder, "commit", "-q", "-m", title)

    def push(self) -> None:
        git(self.folder, "push", "-q", str(self.remote), "HEAD:refs/heads/main")

    def lands(self, title: str, files: dict[str, str]) -> None:
        """Somebody else's work comes in, once: a commit in the person's folder, or a push to the repository on GitHub."""
        if title in git(self.folder, "log", "--format=%s").splitlines():
            return
        if self.way.here:
            return self.commit(files, title)
        git(self.folder, "pull", "-q", "--ff-only", str(self.remote), "main")
        self.commit(files, title)
        self.push()

    def stand_in(self) -> None:
        super().stand_in()
        candidate_checks.run = self.own(self.checks)
        github_channel.READ_RETRY_DELAYS = ()

    def checks(self, k, a, tree, timeout, time_left, keep=None):
        failure = self.way.check(tree) if a["id"] == MINE else ""
        if self.way.refusals and a["id"] == MINE:
            passed = self.root / "passed"
            failure = failure if passed.exists() else ""
            passed.touch()
            if failure and self.way.passes:
                self.a_person_merges()
        if failure and keep is not None:
            keep.update(code=1, output=failure, missed=None)
        return "finished", failure

    def works(self, k, a, impl: Path) -> None:
        if a["id"] != MINE:
            return put(impl, {"next.txt": "NEXT = 1\n"})
        rounds = a.get("merge_rounds", 0)
        self.whole(k, a, impl, rounds)
        if not rounds:
            put(impl, self.way.first)
            if self.way.theirs:
                self.lands("theirs", self.way.theirs)
        else:
            if self.way.again:
                put(impl, self.way.again[min(rounds, len(self.way.again)) - 1])

    def a_person_merges(self) -> None:
        """What the Run handed in before, while its check fails: its pull request, if one is open and GitHub lets them."""
        pr = self.github.get_pr(self.github.find_pr(f"{projects.BRANCH_PREFIX}{MINE}") or 0)
        if pr and pr["state"] == "open":
            with contextlib.suppress(ConfigError):
                self.github.merge_pr(pr["number"], pr["sha"], f"Merge pull request #{pr['number']}", "")

    def whole(self, k, a, impl: Path, rounds: int) -> None:
        """What a station is given: a work area that is whole, with where it started on record."""
        base, start = review_copy.baseline_dir(k, a), a["project"]["base_commit"]
        want = set(git(self.home, "--git-dir", str(project_tree.mirror(k, project_tree.project(a))), "ls-tree", "-r", "--name-only", start).split())
        have = {str(p.relative_to(base)) for p in base.rglob("*") if p.is_file()}
        if have != want:
            self.say(f"the start on record of round {rounds} is not {start[:8]}: {sorted(want ^ have)[:4]}")
        if subprocess.run(["git", "-C", str(impl), "rev-parse", "--verify", "-q", "start^{commit}"], capture_output=True).returncode:
            self.say(f"the work area of round {rounds} has no commit that it starts from")
        if rounds and not any(text(impl, rel).strip() != text(base, rel).strip() for rel in self.way.first):
            self.say(f"the work area of round {rounds} does not hold this Run's change")

    def order(self, n: int = 1, title: str = TITLE) -> dict:
        return {"number": n, "title": title, "body": "Acceptance: it is there.", "labels": [f"project:{NAME}"], "project": NAME}

    def comes_later(self, k) -> None:
        files = self.on_top("later.txt", "LATER = 1\n", self.show)
        if self.way.here and not self.same:  # the person's folder does not have this Run's work before they bring it in
            files = {"later.txt": files["later.txt"]}
            if A_FILE in (self.way.again or ({},))[-1] and not self.over():
                files[A_FILE] = line(text(self.folder, A_FILE), 3, "L3 = 'theirs again'")
        self.lands("later", files)

    def show(self, rel: str) -> str:
        """A file of the project as it is now: on GitHub, or in SIA's copy of the person's folder."""
        return subprocess.run(["git", "--git-dir", str(self.remote), "show", f"main:{rel}"], capture_output=True, text=True).stdout

    def next_one(self, k, cfg, team) -> None:
        if self.way.refusals:
            self.github._write({**self.github._load(), "fail": {}})
        self.to_its_end(k, cfg, team, "a-0002", NEXT, self.order(2, NEXT))

    def wrong(self, k, a: dict, later: bool, over: bool) -> list[str]:
        out, comes_in, show = [], self.comes_in(), self.show
        waits = own_folder.to_bring_in(k) if self.way.here else []
        fits, stuck = [run for x in waits for run in (*x["runs"], *x["along"])], [s["run"] for x in waits for s in x["stuck"]]
        aside = later and MINE in stuck  # it was in, and then the person changed the same lines
        store = self.remote.parent / "fake-github.json"  # that of a folder is only a note in SIA's own file
        handed_in = [p for p in json.loads(store.read_text())["prs"].values() if p["head"].endswith(MINE)] if store.exists() else []
        prs = [p["state"] for p in handed_in]
        titles = git(self.home, "--git-dir", str(self.remote), "log", "--first-parent", "--format=%s", "main").splitlines()
        # Killed right after a person merged it: that is their word, and it is done.
        by_hand = self.way.refusals == 1 and prs == ["merged"] and not any(TITLE in t for t in titles)
        for rel, want in (self.way.first if by_hand else self.way.mine).items():
            if want.strip() not in show(rel) and not aside:
                out.append(f"{rel} of the project lacks {want!r}")
        if "L12 = 'theirs'" in self.way.theirs.get(A_FILE, "") and "L12 = 'theirs'" not in show(A_FILE):
            out.append("the change of somebody else is gone")
        if later and "LATER" not in show("later.txt"):
            out.append("the later change of somebody else is gone")
        if sum(TITLE in t for t in titles) != (comes_in and not aside and not by_hand):
            out.append(f"commits of this Run: {titles}")
        twice = [["merged", "merged"], ["closed", "merged"]] if self.way.refusals == 1 else []  # the first by the person, or closed as the work went back
        if not self.way.here and prs not in ([["merged"], *twice] if comes_in else [[], ["closed"]]):
            out.append(f"its pull requests: {prs}")
        if any(len(p["comments"]) > 1 for p in handed_in):
            out.append(f"what is written on its pull requests: {[p['comments'] for p in handed_in]}")
        if bool(merged := len(self.on_record("project_pr_merged"))) != comes_in:
            out.append(f"its merge is on record {merged} times")
        if a["status"] == "succeeded" and bool(changes._stands(k, a)) != comes_in:
            out.append(f"`sia changes` says of it {changes._stands(k, a)}")
        if comes_in and ("sia project bring" if self.way.here else "Merged into") not in a["reason"]:
            out.append(f"the person does not hear where it is: {a['reason'][:200]}")
        if self.way.here and [*fits, *stuck].count(MINE) != comes_in:
            out.append(f"its work is offered to the person {[*fits, *stuck].count(MINE)} times: {waits}")
        for x in k.runs.all():
            if x["id"] != MINE and (x["status"] != "succeeded" or "NEXT" not in show("next.txt")):
                out.append(f"the next Run is {x['status']}: {x['reason'][:200]}")
        return out


class TakenOut(Trial):
    """After the crash the person brings the work into their folder and takes it out again, before SIA goes on."""

    def comes_later(self, k) -> None:
        code, said = own_folder.command(k, "bring", NAME, False, ())
        assert code == 0, said
        git(self.folder, "reset", "-q", "--hard", "HEAD~1")

    def wrong(self, k, a: dict, later: bool, over: bool) -> list[str]:
        (waits,) = own_folder.to_bring_in(k)
        return [] if (waits["left_out"], waits["runs"]) == ([MINE], ["a-0002"]) else [f"SIA offers the person: {waits}"]


class WrittenAnew(Trial):
    """After the crash the person brings the work in and gives its commit other words, SIA's copy takes that, and they change its line."""

    def comes_later(self, k) -> None:
        code, said = own_folder.command(k, "bring", NAME, False, ())
        assert code == 0, said
        git(self.folder, "commit", "-q", "--amend", "-m", "my own words")
        own_folder.take_newer(k, projects.registered(k)[NAME], "a-0002")
        self.commit({"mine.txt": "M = 2\n"}, "the same line")

    def wrong(self, k, a: dict, later: bool, over: bool) -> list[str]:
        return [] if self.show("mine.txt") == "M = 2\n" else [f"the person's line is gone: {self.show('mine.txt')!r}"]


if __name__ == "__main__":
    sys.exit(crashes.main(Trial, sys.argv[1:]))
