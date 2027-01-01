"""A change of SIA's own part lands while the process that carries it is killed at any moment (tests/crashes.py says how).

What is in the home then must be what it is without the crash: the version in use, the versions before it, and what GitHub hears of them.

    python3 -m tests.landing_crashes                    # all ways, every point: six hours of one core
    python3 -m tests.landing_crashes merges conflict    # only these ways
    python3 -m tests.landing_crashes --jobs 40

tests/test_crashes.py takes a few of these trials.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
import types
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from kernel import landing, merge, ownership, processes, publish, review_copy, supervisor, version_flow
from tests import crashes
from tests.crashes import LINES, MINE, line, put, text

THEIRS, LATER = "a-9001", "a-9002"  # the Runs that land while it works and after the crash
A_FILE = "sia/shared.py"


@dataclass(frozen=True)
class Way(crashes.Way):
    own_tests: Callable[[Path], str] = lambda tree: ""
    self_change: str = ""
    stops: bool = False  # the system goes down while the new version tries its own command
    confirms: int = 99  # after how many hand backs Review writes where the lines of others went
    waits: bool = False  # the other Run is going in just then, and this one waits in line behind it


def both_fit(tree: Path) -> str:
    return "test_shared failed: NEEDS is old" if "NEEDS = 'old'" in text(tree, "sia/mine.py") and text(tree, "sia/theirs.py") else ""


BOTH = line(line(LINES, 3, "L3 = 'theirs'\nM3 = 'mine'"), 13, "L12 = 'theirs'")
KERNELS = ownership.KERNEL_VISIBLE[0]


class Trial(crashes.Trial):
    PLACES = ("version_flow.py", "landing.py", "step.py", "versions.py", "review_copy.py")
    WAYS = {
        "alone": Way({"sia/mine.py": "M = 1\n"}, mine={"sia/mine.py": "M = 1"}, same=True),
        "merges": Way({"sia/mine.py": "M = 1\n", A_FILE: line(LINES, 3, "L3 = 'mine'")}, theirs={A_FILE: line(LINES, 12, "L12 = 'theirs'")},
                      mine={"sia/mine.py": "M = 1", A_FILE: "L3 = 'mine'"}),
        "waits in line": Way({"sia/mine.py": "M = 1\n"}, theirs={A_FILE: line(LINES, 12, "L12 = 'theirs'")}, mine={"sia/mine.py": "M = 1"},
                             waits=True),
        "same change": Way({A_FILE: line(LINES, 3, "L3 = 'theirs'")}, theirs={A_FILE: line(LINES, 3, "L3 = 'theirs'")}, nothing=True),
        "conflict": Way({"sia/mine.py": "M = 1\n", A_FILE: line(LINES, 3, "L3 = 'mine'")}, ({A_FILE: BOTH},),
                        {A_FILE: line(line(LINES, 3, "L3 = 'theirs'"), 12, "L12 = 'theirs'")},
                        mine={"sia/mine.py": "M = 1", A_FILE: "M3 = 'mine'"}),
        "lines of others": Way({A_FILE: line(LINES, 3, "L3 = 'mine'")}, ({A_FILE: line(LINES, 3, "L3 = 'mine'")},) * 2,
                               {A_FILE: line(line(LINES, 3, "L3 = 'theirs'"), 12, "L12 = 'theirs'")}, mine={A_FILE: "L3 = 'mine'"}, confirms=2),
        "fails once merged": Way({"sia/mine.py": "NEEDS = 'old'\n"}, ({"sia/mine.py": "NEEDS = 'new'\n"},), {"sia/theirs.py": "API = 'new'\n"},
                                 mine={"sia/mine.py": "NEEDS = 'new'"}, own_tests=both_fit),
        "a file of the Kernel": Way({"sia/mine.py": "M = 1\n", KERNELS: "mine now\n"},
                                    ({KERNELS: ownership.KERNEL_SOURCE / KERNELS},), mine={"sia/mine.py": "M = 1"}),
        "research": Way({"docs/research/topic.md": "# A topic\n"}, mine={"docs/research/topic.md": "# A topic"}),
        "no note": Way({"sia/mine.py": "M = 1\n"}, note="", ends="failed", told="change note"),
        "its tests fail": Way({"sia/mine.py": "M = 1\n"}, own_tests=lambda tree: "test_mine failed", ends="failed", told="test_mine failed"),
        "cannot change itself": Way({"sia/mine.py": "M = 1\n"}, self_change="it did not do the task", ends="failed",
                                    told="it did not do the task"),
        "stopped at its last check": Way({"sia/mine.py": "M = 1\n"}, mine={"sia/mine.py": "M = 1"}, stops=True),
        "nothing": Way({}, nothing=True),
    }

    def __init__(self, way: str, root: Path) -> None:
        super().__init__(way, root)
        self.line = self.home / "kernel" / "state" / "landing.json"

    def build(self) -> None:
        self.lands(super().build(), "a-9000", {A_FILE: LINES})

    def lands(self, k, run: str, files: dict[str, str]) -> None:
        """Another Run brings a version in, once."""
        st = version_flow.store(k)
        with version_flow._installing(k):
            if any(st.meta(n).get("attempt") == run for n in st.numbers()):
                return
            tree = self.root / run / "tree"
            shutil.rmtree(tree.parent, ignore_errors=True)
            st.fresh_copy(tree)
            put(tree, files)
            a = {"id": run, "number": int(run[2:]), "change_note": f"The change of {run}"}
            publish.installed(k, a, st.install(tree, a["change_note"], "0", run, st.current()), send=False)

    def stand_in(self) -> None:
        super().stand_in()
        version_flow.CHECKS = {**version_flow.CHECKS,
                               "own_tests": self.own(lambda k, a, tree, *_: ("finished", self.way.own_tests(tree))),
                               "self_change": self.own(self.its_own_command)}
        version_flow.time = types.SimpleNamespace(**{**vars(time), "sleep": self.own(self.in_front)})

    def its_own_command(self, k, a) -> str | None:
        """What comes of the new version's own command. SIA is stopped once while it runs, if this way is so."""
        once = self.root / "stopped-once"
        if not self.way.stops or once.exists():
            return self.way.self_change
        once.touch()
        k.stop_switch.write_text(supervisor.SERVICE_STOP)
        return None

    def in_front(self, seconds: float) -> None:
        """While this Run waits in line, the one in front of it brings its version in and leaves."""
        self.lands(self.kernel(), THEIRS, self.way.theirs)
        self.line.write_text(json.dumps([x for x in json.loads(self.line.read_text()) if x["attempt"] != THEIRS]))

    def works(self, k, a, impl: Path) -> None:
        rounds = version_flow.hand_backs(a)
        self.whole(k, a, impl, rounds)
        if not rounds:
            put(impl, self.way.first)
            if self.way.waits:  # its process is the one that runs this trial
                self.line.write_text(json.dumps([processes.name({"attempt": THEIRS}, "pid", os.getppid())]))
            elif self.way.theirs:
                self.lands(k, THEIRS, self.way.theirs)
        elif self.way.again:  # else it leaves its work as it is
            put(impl, self.way.again[min(rounds, len(self.way.again)) - 1])

    def whole(self, k, a, impl: Path, rounds: int) -> None:
        """What a station is given: a work area that is whole, with where it started on record."""
        base, want = review_copy.baseline_dir(k, a), merge.files(version_flow.store(k).tree(a["base_version"]))
        have = {rel: b for rel, b in merge.files(base).items() if rel not in ownership.KERNEL_VISIBLE}
        if have != want:
            self.say(f"the start on record of round {rounds} is not version {a['base_version']}: {sorted(set(want) ^ set(have))[:3]}")
        if subprocess.run(["git", "-C", str(impl), "rev-parse", "--verify", "-q", "start^{commit}"], capture_output=True).returncode:
            self.say(f"the work area of round {rounds} has no commit that it starts from")
        if rounds and not any(text(impl, rel).strip() != (want.get(rel) or b"").decode().strip() for rel in self.way.first):
            self.say(f"the work area of round {rounds} does not hold this Run's change")

    def reviews(self, a, ws: Path) -> None:
        if a.get("overwrite_pending") and version_flow.hand_backs(a) >= self.way.confirms:
            (ws / "review" / version_flow.OVERWRITE_CHECK).write_text("Each of these lines was looked at, and it went on purpose.")

    def comes_later(self, k) -> None:
        st = version_flow.store(k)
        self.lands(k, LATER, self.on_top("sia/later.py", "LATER = 1\n", lambda rel: text(st.tree(st.numbers()[-1]), rel)))

    def next_one(self, k, cfg, team) -> None:
        landing.start(k, "The next one", cfg)

    def wrong(self, k, a: dict, later: bool, over: bool) -> list[str]:
        """Nobody takes a Run up again that was over when it was killed, so its candidate may stay."""
        out, st = [], version_flow.store(k)
        numbers = st.numbers()
        if st.current() != numbers[-1] or any(st.meta(n)["parent"] != n - 1 for n in numbers[1:]):
            out.append(f"the versions are no chain: {st.current()} is in use, " + ", ".join(f"{n} on {st.meta(n)['parent']}" for n in numbers))
        made = [n for n in numbers if st.meta(n)["attempt"] == MINE]
        if len(made) != self.comes_in():
            out.append(f"versions of this Run: {made}")
        tree = st.tree(st.current())
        for rel, want in (self.way.mine if self.way.ends == "succeeded" else {}).items():
            if want not in text(tree, rel):
                out.append(f"{rel} of the version in use lacks {want!r}")
        if self.way.confirms == 99 and "L12 = 'theirs'" in self.way.theirs.get(A_FILE, "") and "L12 = 'theirs'" not in text(tree, A_FILE):
            out.append("the change of the other Run is gone")
        if later and "LATER" not in text(tree, "sia/later.py"):
            out.append("the change of the later Run is gone")
        left = [p.name for p in [*st.candidates.glob("*"), *st.dir.glob("v-*.tmp")] if not (over and p.name == MINE)]
        if left:
            out.append(f"left behind: {left}")
        queue = json.loads((self.home / "kernel/state/publish/outbox.json").read_text())
        told = [o["version"] for o in queue if o["op"] in publish.SWAPPED_IN]
        if told != numbers[1:]:
            out.append(f"GitHub hears of the versions {told}, not of {numbers[1:]}")
        ops = [o["op"] for o in queue if o.get("attempt") == MINE]
        want = ("" if "candidate" not in ops else "install" if made else "close")
        if (ops or [""])[-1] != want:
            out.append(f"its pull request hears {(ops or ['nothing'])[-1]} last, not {want or 'nothing'}")
        return out


if __name__ == "__main__":
    sys.exit(crashes.main(Trial, sys.argv[1:]))
