"""The process that carries a Run is killed at any moment, and another one takes the Run up again.

Each way is one course that a Run can take: nobody else came first, somebody else's change came and merges, it does not merge, and so on
(tests/landing_crashes.py for SIA's own part, project_crashes.py for a project, kernel_crashes.py for the Kernel). A process carries one
Run along it and is killed just before the n-th thing that it changes on the disk (or when it has only opened a file to write). Then
another process takes the Run up again, as the dispatcher does, and brings it to its end. What is there then must be what it is without
the crash. Each point is tried four times: as it is, with a change of somebody else that came in before the Run was taken up again, and
with a second crash, somewhere on the way or right after the record of the Run was saved.

Agents, checks and GitHub are stand-ins in the same process, so one trial takes about a second. What lands a Run is the Kernel's own
code: landing.start and landing.drive.
"""

from __future__ import annotations

import collections
import itertools
import json
import multiprocessing
import os
import random
import sys
import tempfile
import time
import traceback
import uuid
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from typing import Callable

from kernel import agents, landing, publish, resuming, review_copy, runs, step, supervisor, version_flow, workflow_host
from tests.test_orchestration import LIMITS, SMALL_WORKFLOW

KILLED = 137
MINE = "a-0001"  # the Run on trial
TITLE = "Do it"
LINES = "".join(f"L{i} = {i}\n" for i in range(1, 21))


def line(text: str, n: int, new: str) -> str:
    """`text` with another line n."""
    lines = text.splitlines()
    lines[n - 1] = new
    return "\n".join(lines) + "\n"


def text(tree: Path, rel: str) -> str:
    f = tree / rel
    return f.read_text() if f.is_file() else ""


def put(tree: Path, files: dict[str, str | Path | None]) -> None:
    """None: the file goes. A path: it is as that one."""
    for rel, new in files.items():
        new = new.read_text() if isinstance(new, Path) else new
        if new is None:
            (tree / rel).unlink(missing_ok=True)
            continue
        (tree / rel).parent.mkdir(parents=True, exist_ok=True)
        (tree / rel).write_text(new)


@dataclass(frozen=True)
class Way:
    """first: what Implement writes. again: what it makes of the work area after each hand back. theirs: what somebody else brings in
    meanwhile. ends: how the Run ends, told and refused_by: what it says then. mine: what must be there of it then. nothing: it succeeds
    and brings nothing in, as nothing of it is left to bring. same: what somebody else brings in after the crash holds its change too.
    passes: whether Review passes it also after it went back."""
    first: dict[str, str]
    again: tuple[dict[str, str | None], ...] = ()
    theirs: dict[str, str] = field(default_factory=dict)
    ends: str = "succeeded"
    mine: dict[str, str] = field(default_factory=dict)
    note: str = "What changed: a line. Why: it was asked for. Evidence: the tests pass."
    nothing: bool = False
    same: bool = False
    passes: bool = True
    told: str = ""
    refused_by: str = ""


class Trial:
    """One Run along one way. A subclass says what is landed, and what must be true at the end."""
    WAYS: dict[str, Way]
    PLACES: tuple[str, ...]  # the files of the Kernel whose lines are the steps of this landing

    def __init__(self, way: str, root: Path) -> None:
        self.way, self.root, self.home = self.WAYS[way], root, root / "home"
        self.standing_in = False  # what a stand-in writes is no step of the Kernel
        self.far = True  # GitHub is the stand-in for the real one, which does its part at once whatever happens here

    def say(self, what: str) -> None:
        with open(self.root / "said.txt", "a") as f:
            f.write(what + "\n")

    def said(self) -> list[str]:
        f = self.root / "said.txt"
        return f.read_text().splitlines() if f.exists() else []

    def kernel(self) -> supervisor.Kernel:
        k = supervisor.Kernel(self.home)
        k.worker = True
        return k

    def build(self, **config) -> supervisor.Kernel:
        (self.home / "kernel").mkdir(parents=True)
        (self.home / "kernel" / "config.json").write_text(json.dumps({
            "limits": LIMITS, "sia_code_dir": str(SMALL_WORKFLOW), "parallel_attempts": 2, "github": {"kind": "fake"},
            "self_resume": {"backoff_seconds": 0}, "decision_maker": {"kind": "fake"},
            "agent": {"adapter": "fake", "behaviors": {"implementer": {}, "reviewer": {}}}, **config}))
        self.stand_in()
        k = self.kernel()
        version_flow.prepare(k, {"workspace": str(self.root / "first")}, k.config.startable(k)[0])
        return k

    def own(self, stand_in: Callable) -> Callable:
        def call(*args, **kw):
            self.standing_in = True
            try:
                return stand_in(*args, **kw)
            finally:
                self.standing_in = False
        return call

    def stand_in(self) -> None:
        step.calls.call_agent = self.own(self.agent)
        workflow_host.ask_orchestrator = self.own(self.workflow)
        publish.flush = lambda k, force=False: ""  # what is to be sent stays in the queue
        review_copy._GIT_ENV["TMPDIR"] = tempfile.gettempdir()  # without it, each git of macOS takes seconds in the Kernel's closed box

    def workflow(self, k, a, cfg, time_left):
        c = runs.ctx(a)
        if not Path(c["code_dir"]).is_dir():
            return None, "the code of the Workflow is gone"
        if a["phase"] == "check":
            return {"done": {"ok": True, "summary": "The task is done."}}, ""
        last = (c["history"] or [{}])[-1]
        if not last:
            return {"next": {"role": "implementer", "prompt": "Work.", "step": "work"}}, ""
        if last.get("role") == "implementer" and (self.way.first or a.get("merge_note") or a["id"] != MINE):
            return {"kernel": {"op": "review_copy", "step": "copy"}}, ""
        if last.get("kernel") and last["ok"]:
            if a.get("merge_rounds") and not self.way.passes:
                return {"done": {"ok": False, "summary": "Review did not pass it."}}, ""
            return {"next": {"role": "reviewer", "prompt": "/mattpocock-skills:code-review Review it.", "step": "review"}}, ""
        return {"done": {"ok": last["ok"], "summary": last.get("output") or "It is done."}}, ""

    def agent(self, k, a, team, role, words, budget, cfg, time_left, resume=None, station=None):
        k.programs(a, team)
        ws = Path(a["workspace"])
        if role == "implementer":
            self.works(k, a, ws / "impl")
            result = {"handoff": "review"}
        else:
            self.reviews(a, ws)
            result = {"verdict": "pass", "report": "good", **({"change_note": self.way.note} if self.way.note else {})}
        zone = ws / ("impl" if role == "implementer" else "review") / ".sia"
        zone.mkdir(exist_ok=True)
        (zone / "result.json").write_text(json.dumps(result))
        state = self.home / "run" / a["id"] / f"{len(a['calls'])}-{role}"
        state.mkdir(parents=True, exist_ok=True)
        return "ok", agents.CallOutcome(True, Decimal("0"), "done", session_id=str(uuid.uuid4())), 0.1, state

    def works(self, k, a, impl: Path) -> None:
        raise NotImplementedError

    def reviews(self, a, ws: Path) -> None:
        pass

    # ------------------------------------------------------------ what the two processes do

    def order(self) -> dict | None:
        return None

    def goes(self) -> None:
        k = self.kernel()
        cfg, team = k.config.startable(k)
        self.to_its_end(k, cfg, team, MINE, TITLE, self.order())

    def taken_up(self, later: bool) -> None:
        """Another process does what the dispatcher does. later: somebody else's change comes in before that."""
        k = self.kernel()
        cfg, team = k.config.startable(k)
        k.runs.recover()
        if later:
            self.comes_later(k)
        self.to_its_end(k, cfg, team, MINE, TITLE, self.order())
        self.next_one(k, cfg, team)

    def to_its_end(self, k, cfg, team, run: str, title: str, order: dict | None) -> None:
        """A Run without a process gets another one, if that is what the dispatcher gives it by itself."""
        for _ in range(6):
            k.stop_switch.unlink(missing_ok=True)  # the next dispatcher forgets what stopped the one before it
            k.runs.recover()
            a = next((x for x in k.runs.all() if x["id"] == run), None)
            if a is None:  # new, or killed before it was on record: the Order is handed out
                a = landing.start(k, title, cfg, order)
            elif not runs.is_pending(a):
                return
            else:
                self.asks_for(k, a)
                a = k.runs.get(run)
                k.runs.resumed(a)
            landing.drive(k, a, cfg, team)

    def asks_for(self, k, a: dict) -> None:
        """What the dispatcher looks at before it has a Run go on."""
        by = resuming.Resumer(k)
        v = next((v for _, v in by.verdicts([a], (), True, {})), None)
        assert v and v.when == "now", f"nobody takes it up: it is {a['status']} ({a.get('stop_kind')}), {v and v.why}, {a['reason'][:200]}"
        by.note(a["id"], v)

    def comes_later(self, k) -> None:
        raise NotImplementedError

    def on_top(self, rel: str, text: str, there: Callable[[str], str]) -> dict[str, str]:
        """What somebody else brings in after the crash: a file of their own, and more on the lines of this Run where they are in already.
        there: the text of a file as it is now."""
        more = {mine: there(mine).replace(want, f"{want}  # and more") for mine, want in self.way.mine.items() if want in there(mine)}
        if self.way.same and not more:
            (self.root / "same").touch()
            more = self.way.first
        return {rel: text, **more}

    @property
    def same(self) -> bool:
        """Has somebody else brought this Run's change in?"""
        return (self.root / "same").exists()

    def comes_in(self) -> bool:
        """Is it this Run that brings its change in?"""
        return self.way.ends == "succeeded" and not self.way.nothing and not self.same

    def next_one(self, k, cfg, team) -> None:
        """The next Run is handed out: what it starts from has to be whole as well."""
        raise NotImplementedError

    # ------------------------------------------------------------ what must be true at the end

    def over(self) -> bool:
        """Is the Run's end on record?"""
        f = self.home / "kernel/state/attempts" / f"{MINE}.json"
        return f.exists() and not runs.unfinished(json.loads(f.read_text()))

    def on_record(self, event: str) -> list[dict]:
        """What the event log says of this kind about the Run."""
        return [e for x in (self.home / "kernel/records/events.jsonl").read_text().splitlines()
                if (e := json.loads(x))["event"] == event and e.get("attempt") == MINE]

    def faults(self, later: bool, over: bool = False) -> list[str]:
        """over: its end was on record when it was killed. Then nobody takes it up again, and its end may be missing in the event log."""
        k, out = self.kernel(), self.said()
        a = next((x for x in k.runs.all() if x["id"] == MINE), None)
        if a is None:
            return [*out, "the Run has no record"]
        if a["status"] != self.way.ends or runs.unfinished(a):
            out.append(f"the Run is {a['status']} at {a.get('phase')}: {a['reason'][:200]}")
        if waits := {x: a[x] for x in ("in_line", "stop_kind", "plan_wait") if a.get(x)}:
            out.append(f"it still says why it waited: {waits}")
        if "by accident" in a["reason"] or not a["reason"]:
            out.append(f"it ends with these words: {a['reason'][:200]!r}")
        ended = self.on_record("attempt_ended")
        if len(ended) != 1 and not (over and not ended):
            out.append(f"its end is on record {len(ended)} times")
        if self.way.told not in a["reason"] or ended and ended[-1].get("refused_by", "") != self.way.refused_by:
            out.append(f"it says it was refused by {ended and ended[-1].get('refused_by')}: {a['reason'][:200]}")
        return out + self.wrong(k, a, later, over)

    def wrong(self, k, a: dict, later: bool, over: bool) -> list[str]:
        """The same, of what was landed."""
        raise NotImplementedError


# ====================================================================== where it is killed

CHANGES = {"os.rename", "os.remove", "os.rmdir", "os.mkdir", "os.symlink", "os.link", "os.chmod", "os.truncate", "subprocess.Popen"}
WRITES = os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND
HERE = str(Path(version_flow.__file__).parent) + os.sep


@dataclass(frozen=True)
class Point:
    at: str        # the lines of the Kernel that do it, innermost first, and what it is
    time: int      # the how manieth time that they do
    torn: bool = False  # the file is open and empty: nothing of its text is written yet. Or the git that it starts is killed as well

    def step(self, places: tuple[str, ...]) -> str:
        """The line of the landing itself that it belongs to, if it does."""
        return next((x for x in self.at.split(" | ")[0].split(" < ") if x.startswith(places)), "")


def watch(trial: Trial, heard: Callable[[str, str, int], None]) -> None:
    """Call heard(where, path, flags) before each change on the disk that the Kernel's code makes in this process. The path and
    the flags are those of a file that is opened to write, or the Kernel's own repository that a git is started for."""
    busy = False

    def hook(event: str, args) -> None:
        nonlocal busy
        if busy or trial.standing_in:
            return
        path, flags = "", 0
        if event == "open":
            path, _, flags = args
            if not isinstance(path, (str, os.PathLike)) or not (flags or 0) & WRITES or str(path).endswith(".lock"):
                return
        elif event not in CHANGES:
            return
        elif event == "subprocess.Popen" and "--git-dir" in args[1]:
            repo = str(args[1][args[1].index("--git-dir") + 1])
            path, flags = (repo, os.O_EXCL) if repo.startswith(str(trial.home)) else ("", 0)
        busy = True
        try:
            frames, f = [], sys._getframe(1)
            while f is not None:
                name = f.f_code.co_filename
                if name.startswith(HERE):
                    frames.append(f"{name[len(HERE):]}:{f.f_lineno}")
                f = f.f_back
            if not trial.far or not any(x.startswith("github_channel.py") for x in frames):
                heard(" < ".join(frames[:6]) + " | " + event, str(path), flags)
        finally:
            busy = False
    sys.addaudithook(hook)


def torn(path: str, flags: int) -> None:
    """What is left there. A git leaves the locks of all that it may write, and an hour goes by before anybody looks."""
    if not os.path.isdir(path):
        return os.close(os.open(path, flags))
    refs = [p for p in Path(path, "refs").rglob("*") if p.is_file()]
    for lock in [Path(path, name) for name in ("config", "packed-refs", "shallow")] + refs:
        lock = lock.with_name(lock.name + ".lock")
        lock.touch()
        os.utime(lock, (time.time() - 3600,) * 2)


def in_child(go: Callable[[], None]) -> int:
    """Run go in a process of its own and give its exit code."""
    sys.stdout.flush(), sys.stderr.flush()
    pid = os.fork()
    if pid == 0:
        code = 1
        try:
            go()
            code = 0
        except BaseException:
            traceback.print_exc()
        finally:
            sys.stderr.flush()
            os._exit(code)
    return os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1])


def points(kind: type[Trial], way: str) -> tuple[list[Point], int]:
    """The points of this way at which to kill it, and how many changes it makes in all. Of a loop that does the same many times in
    a row, only the first two, the middle and the last time are taken."""
    with tempfile.TemporaryDirectory(prefix="sia-land-") as tmp:
        trial, seen = kind(way, Path(os.path.realpath(tmp))), Path(tmp) / "seen.jsonl"
        trial.build()

        def go() -> None:
            out = os.open(seen, os.O_WRONLY | os.O_CREAT | os.O_APPEND)
            watch(trial, lambda where, path, flags: os.write(out, (json.dumps([where, flags]) + "\n").encode()))
            trial.goes()
        assert in_child(go) == 0
        found = trial.faults(later=False)
        assert not found, f"{way}, without a crash: {found}"
        told = [json.loads(x) for x in seen.read_text().splitlines()]
    times, out = collections.defaultdict(list), []
    for i, (where, _) in enumerate(told):
        times[where].append(i)
    for where, at in times.items():
        bursts, start = [], 0
        for i in range(1, len(at) + 1):
            if i == len(at) or at[i] - at[i - 1] > 30:
                bursts.append(range(start, i))
                start = i
        for b in bursts:
            for i in sorted({b[0], b[min(1, len(b) - 1)], b[len(b) // 2], b[-1]}):
                out.append((at[i], Point(where, i + 1)))
                if told[at[i]][1] & (os.O_TRUNC | os.O_EXCL):
                    out.append((at[i], Point(where, i + 1, torn=True)))
    return [p for _, p in sorted(out, key=lambda x: (x[0], x[1].torn))], len(told)


AFTERWARDS = ("", "another lands first", "killed again", "killed again after a save")


def crashed(kind: type[Trial], way: str, point: Point, then: str, left: int = 0) -> list[str]:
    """What is wrong in the end when the Run is killed there and taken up again. then: what happens besides (AFTERWARDS). left: with
    which change, or after which save, the second process is killed. 0: one that goes by the point."""
    later = then == "another lands first"
    with tempfile.TemporaryDirectory(prefix="sia-land-") as tmp:
        trial, log = kind(way, Path(os.path.realpath(tmp))), Path(tmp) / "log.txt"
        trial.build()
        count = 0

        def heard(where: str, path: str, flags: int) -> None:
            nonlocal count
            count += where == point.at
            if where == point.at and count == point.time:
                if point.torn:
                    torn(path, flags)
                os._exit(KILLED)

        def logged(go: Callable[[], None]) -> Callable[[], None]:
            def run() -> None:
                fd = os.open(log, os.O_WRONLY | os.O_CREAT | os.O_APPEND)
                os.dup2(fd, 1), os.dup2(fd, 2)
                go()
            return run
        code = in_child(logged(lambda: (watch(trial, heard), trial.goes())))
        if code != KILLED:
            return [f"it was not killed there (exit code {code})"]
        if then.startswith("killed again"):
            save = runs.RunStore.save if then.endswith("save") else None
            left = left or random.Random(repr(point)).randrange(1, 12 if save else 1200)

            def counted(*args) -> None:
                nonlocal left
                if save:
                    save(*args)
                left -= 1
                if not left:
                    os._exit(KILLED)

            def again() -> None:
                if save:
                    runs.RunStore.save = counted
                else:
                    watch(trial, counted)
                trial.taken_up(False)
            in_child(logged(again))
        over = trial.over()
        code = in_child(logged(lambda: trial.taken_up(later)))
        out = [f"taking it up again ended with {code}: " + (log.read_text().strip().splitlines() or [""])[-1][:300]] if code else []
        try:
            return out + trial.faults(later, over)
        except Exception as e:  # noqa: BLE001
            return [*out, f"its record cannot be read: {type(e).__name__}: {e}"]


Job = tuple  # what crashed is given


def tried(job: Job) -> tuple[Job, list[str]]:
    try:
        return job, crashed(*job)
    except Exception as e:  # noqa: BLE001
        return job, [f"the trial broke off: {type(e).__name__}: {e}"]


def one_for_each_step(kind: type[Trial], pool) -> list[Job]:
    """Killed at the last thing that the step changes: all but that is done."""
    last = {}
    for way, (found, _) in zip(kind.WAYS, pool.starmap(points, [(kind, w) for w in kind.WAYS], chunksize=1)):
        last |= {step: (way, p) for p in found if (step := p.step(kind.PLACES))}
    return [(kind, *at, then) for at, then in zip(last.values(), itertools.cycle(AFTERWARDS))]


def main(kind: type[Trial], argv: list[str]) -> int:
    jobs = int(argv[argv.index("--jobs") + 1]) if "--jobs" in argv else os.cpu_count() or 2
    ways = [w for w in kind.WAYS if w in argv] or list(kind.WAYS)
    with multiprocessing.get_context("fork").Pool(jobs) as pool:
        todo = []
        for way, (found, changes) in zip(ways, pool.starmap(points, [(kind, w) for w in ways], chunksize=1)):
            print(f"{way}: {changes} changes on the disk, {len(found)} points")
            todo += [(kind, way, p, then) for p in found for then in AFTERWARDS]
        bad = collections.defaultdict(list)
        for (_, way, point, then), faults in pool.imap_unordered(tried, todo):
            if faults:
                bad[way].append((point, then, faults))
    for way, found in bad.items():
        print(f"\n=== {way}: {len(found)}")
        for point, then, faults in sorted(found, key=lambda x: (x[0].at, x[0].time))[:400]:
            print(f"{point.at} #{point.time}{' (torn)' if point.torn else ''}{then and f' ({then})'}\n    " + "\n    ".join(faults))
    print(f"\n{len(todo)} trials, {sum(map(len, bad.values()))} with a fault")
    return 1 if bad else 0
