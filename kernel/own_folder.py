"""What goes between SIA's copy of a project and the person's own folder of it, when that folder is what they connected (ADR-0048).

SIA works on a branch of a copy of its own (project_tree.local_copy). That branch is the person's own one, with the work on top that SIA
finished and their folder never had. `meet` looks at both. When the person's branch is at another commit than last time, forward or not,
SIA's copy goes there too, and that work is put on top anew (take): before each Run of the project (take_newer), when the folder is
connected again, and when the project's tests are tried. So a commit that they took out does not come back. Finished work goes into the
folder only when the person says so (`sia project bring`), and the folder only ever goes forward. Each finished change is tried by itself.
One that does not fit the folder any more holds up no other: it is set aside until it fits again, or the person leaves it out (`sia project
leave-out`). What they left out, or took out of the folder, SIA offers no more until they say so (`sia project offer`). No git command is
told to them that brings it in: only SIA looks first at what git would overwrite.

SIA goes by commits. Where the person makes none, it makes one itself of what they changed, before it takes what is new and before finished
work comes in (_save, ADR-0050).
"""

from __future__ import annotations

import dataclasses
import json
import os
import re
import shlex
from collections.abc import Collection, Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import NamedTuple

from kernel import desks, filelock, new_folder, project_tree, projects, runs
from kernel.limits import ConfigError
from kernel.records import brief


@dataclass(frozen=True)
class Stuck:
    """The finished work of a Run that does not fit the folder as it is now."""
    run: str
    commit: str
    files: tuple[str, ...]           # where the two do not go together
    builds_on: tuple[str, ...] = ()  # the Runs that it was made on and that the person left out, or took out of the folder. With them it would fit


@dataclass(frozen=True)
class Meeting:
    """The person's folder of a project beside SIA's copy. how:

    new    SIA has no copy yet
    same   both are at one commit
    ahead  only SIA has something new
    moved  the folder has something new, or something that it had is gone. SIA's copy can go there, and what waits goes on top
    ""     the two share no commit
    """
    folder: project_tree.Folder
    how: str
    tip: str = ""                                         # the commit that SIA's copy is at
    seen: str = ""                                        # the one that both had in common last, "" when that is not known
    waits: dict[str, str] = field(default_factory=dict)   # {commit: Run}, oldest first: finished, not in the folder, and it fits
    along: tuple[str, ...] = ()                           # the Runs whose work is in the folder once that is, as another one made the same
    stuck: tuple[Stuck, ...] = ()
    aside: dict[str, str] = field(default_factory=dict)   # {commit: Run}: finished, not in the folder, and not on SIA's branch by itself either
    settled: tuple[str, ...] = ()                         # the Runs whose work was set aside, and is not any more
    left: dict[str, str] = field(default_factory=dict)    # {commit: Run}: what SIA offers no more, with what it did not offer before (_Copy.left)
    back: tuple[str, ...] = ()                            # the Runs whose work was among that, and is not any more
    gone: int = 0                                         # how many commits the folder had last time and has no more
    whole: bool = True                                    # the folder has all the files of the commits that SIA's copy lacks
    odd: str = ""                                         # why SIA cannot work on the files of both together


def folder_of(k, p: project_tree.Project) -> project_tree.Folder:
    """The person's own folder of p, as git has it now. ConfigError, for the person, when SIA knows none, cannot read it, or finds
    nothing there to go by."""
    path = projects.folder_of(k.config.raw()["projects"][p.name])
    say = f"with `sia project folder {p.name} <folder>`"
    if path is None:
        raise ConfigError(f"SIA does not know which folder is your own of {p.name}. Say it {say}")
    if not os.path.isdir(path):
        raise ConfigError(f"There is no folder {path} any more. Say where it is now {say}")
    if why := project_tree.not_for_sia(k, Path(path)):
        raise ConfigError(why)
    folder, there = project_tree.folder_at(Path(path)), project_tree.branch_there(k, p.name)
    folder = folder.of(p.branch) if there is None else dataclasses.replace(folder, branch=there)
    if folder.at:
        return folder
    raise ConfigError(f"{path} has no commit" if not folder.refs else
                      f"{path} has no branch {there} any more, and SIA takes nothing from another one by itself. Switch to the branch "
                      f"that SIA is to go by, and connect the folder again with `sia project onboard {shlex.quote(path)}`")


@dataclass(frozen=True)
class _Copy:
    """SIA's copy of a project by itself. Finished work is {commit: Run}, oldest first."""
    tip: str
    seen: str
    made: dict[str, str]   # all of it, in no order
    waits: dict[str, str]  # what is on its branch since seen
    aside: dict[str, str]  # what is not on it, as it did not fit
    left: dict[str, str]   # what the person left out, or changed or removed in the folder since it was there


def _copy(k, p: project_tree.Project, folder: project_tree.Folder) -> _Copy:
    """How SIA's copy of p stands to this branch of this folder, asked from the copy alone."""
    copy, branch, of_runs = project_tree.local_copy(k, p.name), f"refs/heads/{p.branch}", f"refs/heads/{projects.BRANCH_PREFIX}"
    refs = dict(x.split() for x in project_tree.git(copy, "for-each-ref", "--format=%(refname) %(objectname)", branch, folder.seen, *(
        kind.rstrip("/") for kind in (of_runs, project_tree.ASIDE, project_tree.LEFT))).splitlines())
    if branch not in refs:
        raise ConfigError(f"SIA has no copy of {p.name} yet")
    tip, seen = refs[branch], refs.get(folder.seen, "")
    if seen and not project_tree.is_before(copy, seen, tip):
        seen = ""  # that branch went another way since, as with another folder

    def in_order(work: dict[str, str], *of: str) -> dict[str, str]:
        return {commit: work[commit] for commit in project_tree.git(copy, "rev-list", "--topo-order", "--reverse", *of).split() if commit in work}
    made, aside, left = ({commit: ref.removeprefix(kind) for ref, commit in refs.items() if ref.startswith(kind)}
                         for kind in (of_runs, project_tree.ASIDE, project_tree.LEFT))
    return _Copy(tip, seen, made, in_order(made, tip, *([f"^{seen}"] if seen else [])), in_order(aside, *aside, f"^{tip}") if aside else {}, left)


def meet(k, p: project_tree.Project, folder: project_tree.Folder, without: Collection[str] = (), again: Collection[str] = ()) -> Meeting:
    """How the two stand. without: the Runs whose work the person leaves out. again: those that SIA is to offer once more, after they left that work out, or
    took it out of the folder."""
    copy, at, src = _copy(k, p, folder), folder.at, folder.path
    tip, seen = copy.tip, copy.seen
    how = "same" if at == tip else "ahead" if at == seen else ""
    if how and not (copy.aside or without or again):
        return Meeting(folder, how, tip, seen, copy.waits, left=copy.left)
    with project_tree.both(k, p, src) as repo:
        if not (how or project_tree.related(repo, at, tip) or project_tree.started_from(k, p.name, src)):
            return Meeting(folder, "", tip, seen, copy.waits)
        if not how and project_tree.lacks(src, at, f"^{tip}", copy=project_tree.local_copy(k, p.name)):
            return Meeting(folder, "moved", tip, seen, copy.waits, whole=False)

        def lacks(*of: str) -> list[str]:
            return project_tree.git(repo, "rev-list", *of, f"^{at}").split()
        # Where the two have no commit that they had in common last, what no Run made in SIA's copy came from a folder of the person.

        def there(base: str, commit: str) -> bool:
            """Whether the folder has what changed from the one to the other, also when it is in other commits there."""
            return project_tree.merge_trees(repo, base, commit, at) == (project_tree.tree_of(repo, at), [])
        gone = lacks(seen) if seen else [x for x in lacks("--no-merges", tip) if x not in copy.waits]
        had = {commit: copy.made[commit] for commit in gone if commit in copy.made}
        parted = project_tree.git(repo, "merge-base", seen, at, ok=(0, 1))[1].decode().strip() if had else ""  # "": they share no commit
        if parted and there(parted, seen):
            had = {}  # the person only wrote these commits anew, such as with another message, or as one
        missing = set(lacks(tip, *copy.aside, *copy.left))
        out = {commit: run for commit, run in {**copy.waits, **copy.aside}.items() if commit in missing and run in without}
        waits, aside = ({commit: run for commit, run in x.items() if commit in missing and commit not in out} for x in (copy.waits, copy.aside))
        aside.update({commit: run for commit, run in copy.made.items() if run in again and commit not in waits})
        stays = not gone and project_tree.is_before(repo, at, tip) and not out.keys() & copy.waits.keys()  # SIA's branch does
        if not stays and waits and seen and there(seen, tip):
            waits = {}  # the person took all of it over, such as in one commit of their own
        then, made, stuck = project_tree.put_on(repo, tip, aside) if stays else project_tree.put_on(repo, at, {**waits, **aside})
        work, on_top = {**waits, **aside}, {*made, *(waits if stays else ())}
        # What is on top there already and not in the folder: another one that waits made the same change, as one that was asked for again does.
        along = {commit: run for commit, run in work.items() if commit not in on_top and commit not in stuck and not there(f"{commit}^", commit)}
        apart = {commit: run for commit, run in work.items() if (commit in stuck or commit in along) and commit in missing}
        left = {commit: run for commit, run in {**copy.left, **out, **had}.items() if run not in again and (
            not there(f"{commit}^", commit) if commit in had else commit in missing)}
        # What does not fit even together with all that the person does not want there
        still = project_tree.put_on(repo, at, {**work, **left})[2] if stuck and left else stuck

        def builds_on(commit: str) -> tuple[str, ...]:
            return () if commit in still else tuple(run for other, run in left.items() if project_tree.changed(repo, f"{other}^", other) & {*stuck[commit]})
        return Meeting(folder, "moved" if made or not stays else "same" if at == tip else "ahead", tip, seen,
                       {commit: run for commit, run in work.items() if commit in on_top}, tuple(along.values()),
                       tuple(Stuck(work[commit], commit, tuple(files), builds_on(commit)) for commit, files in stuck.items()),
                       apart, tuple(run for commit, run in copy.aside.items() if commit not in apart), left,
                       tuple(dict.fromkeys((*again, *(run for commit, run in copy.left.items() if commit not in missing)))),
                       len(gone and seen and lacks("--no-merges", seen) or gone),  # nobody counts the merge that each Run ends with
                       odd=project_tree.tree_problems(repo, project_tree.tree_of(repo, then)) if made else "")


def unfit(met: Meeting) -> tuple[str, str]:
    """Why SIA cannot work from the commit that the folder is at, and what the person can do about it; ("", "") when it can."""
    src, at, own = met.folder.path, met.folder.at, project_tree.git_dir(met.folder.path)
    if not met.whole or met.how == "new" and project_tree.lacks(src, at, "--no-walk"):
        return (f"{src} is a partial clone without some files of its last commit{'' if met.whole else 's'}",
                f"Fetch them with `{_refetch(src)}` and do this again")
    if why := met.odd or project_tree.tree_problems(own, project_tree.tree_of(own, at)):
        # Each of its Orders would end at once (project_flow).
        return f"SIA cannot work on this project as it is: it {why}", "Take that out and commit, then do this again"
    return "", ""


def _refetch(src: Path) -> str:
    """The command that brings a partial clone the files that it lacks."""
    return (f"git -C {shlex.quote(str(src))} "
            + ("fetch --refetch --no-filter" if project_tree.git_is(project_tree.git_dir(src), 2, 36) else
               # An older git has no --refetch. Asked for the whole history by one who says nothing of what is there, the
               # server sends all of it.
               "-c fetch.negotiationAlgorithm=noop fetch --depth=2147483647 --no-filter"))


def take(k, p: project_tree.Project, met: Meeting) -> None:
    """SIA's copy goes to the commit that the folder is at, with what waits on top, and what does not fit is set aside. ConfigError when it
    cannot, or when its branch moved meanwhile (Moved): then nothing changed."""
    copy = project_tree.local_copy(k, p.name)
    beside = [*(f"update {project_tree.ASIDE}{run} {commit}" for commit, run in met.aside.items()), *(f"delete {project_tree.ASIDE}{run}" for run in met.settled),
              *(f"update {project_tree.LEFT}{run} {commit}" for commit, run in met.left.items()), *(f"delete {project_tree.LEFT}{run}" for run in met.back)]
    if met.how in ("same", "ahead"):  # it has that commit
        if moves := [*beside, *([f"update {met.folder.seen} {met.folder.at}"] if met.folder.at != met.seen else [])]:
            project_tree.move_refs(copy, moves)
        return project_tree.goes_by(copy, met.folder)
    if why := ". ".join(filter(None, unfit(met))):
        raise ConfigError(why)
    project_tree.seed_branch(k, p, met.folder, met.tip, {commit: f"refs/heads/{projects.BRANCH_PREFIX}{run}" for commit, run in met.waits.items()}, beside)
    if met.how == "moved":
        projects.tests_of_older_commits(k, p)


def _in_turn(k, p: project_tree.Project):
    """Nothing else of SIA is at work in the person's folder of p meanwhile. The lock of a landing does not do: it is held while the tests run,
    and that landing saves too."""
    return filelock.hold(project_tree.project_dir(k, p.name) / "folder.lock")


class Without(NamedTuple):
    """What SIA works without that is in the person's folder, for them to read. "" for nothing."""
    newer: str = ""   # why it lacks what they changed last
    out: str = ""     # which files stay out, and why
    mended: str = ""  # what SIA first put right there


def save(k, p: project_tree.Project, run: str = "", before: str = "") -> Without:
    """_save in its turn. Where it cannot, what they committed can still come."""
    newer, out, mended = "", "", []
    try:
        with _in_turn(k, p):
            out = _save(k, p, run, before, mended)
    except ConfigError as e:
        newer = str(e)
    return Without(newer, out, *mended)


def _save(k, p: project_tree.Project, run: str, before: str, mended: list[str]) -> str:
    """Puts right what a bring that was ended left half done in the person's folder. Then, where SIA makes the commits (Project.saves), it makes one of
    what they changed there since the last. run: the Run that is to go on from it, or before: what comes next where that is none. mended: gets what the
    person is to hear of what was put right, also when the rest cannot be done. Which files stay out (new_folder.Holds.left_out). ConfigError when it
    cannot."""
    now = projects.registered(k).get(p.name)
    if now is None:
        return ""
    folder = folder_of(k, p)
    at = project_tree.checked_out(folder)
    if at and at.there and (files := project_tree.mend(at.path)):  # first of all: else it would read as what the person changed
        k.record.event("project_bring_mended", run or None, project=p.name, files=files)
        mended.append(f"SIA was cut off the last time that it brought work into {at.path}. It has now put {files} file{'s' * (files != 1)} there right")
    if not now.saves:
        return ""
    where = _place(folder)
    if where and meet(k, p, folder).how:  # else it is another project's by now
        before = before or f"SIA works on {_order(k, run)}"
        holds = new_folder.look(where)
        commit, files = project_tree.save(where, holds.paths, f"Saved before {before}")
        if commit:
            k.record.event("project_saved", run or None, project=p.name, commit=commit, files=files)
        return holds.left_out({*project_tree.files_in(where, "HEAD")})
    return ""


def take_newer(k, p: project_tree.Project, run: str) -> Without:
    """What the person has newer comes into SIA's copy, before a Run of p goes on from it. Where it cannot, the Run goes on without it all the same,
    as the folder can be away for a while."""
    if not p.here:
        return Without()
    saved = save(k, p, run)
    try:
        met = _caught_up(k, p, folder_of(k, p))
        if met.how == "moved":
            k.record.event("project_newer_taken", run, project=p.name, commit=met.folder.at, gone=met.gone, set_aside=[x.run for x in met.stuck])
        elif not met.how:
            raise ConfigError(project_tree.unrelated(k, p, met.folder.path))
        if saved.newer:
            raise ConfigError(saved.newer)
    except ConfigError as e:
        why = re.sub(r"\n +(.+)", r" `\1`", str(e).rstrip("."))  # more is said after it, so a command cannot stand on a line of its own
        k.record.event("project_newer_left", run, project=p.name, why=brief(why, 300))
        return saved._replace(newer=why)
    return saved


def _caught_up(k, p: project_tree.Project, folder: project_tree.Folder, without: Collection[str] = (), again: Collection[str] = ()) -> Meeting:
    """SIA's copy goes to what the folder has now, but where the two are not one project. How they stood before that."""
    for tries in (2, 1, 0):
        met = meet(k, p, folder, without, again)
        try:
            if met.how:
                take(k, p, met)
            return met
        except project_tree.Moved:  # a Run that starts or delivers in this moment moves that branch too
            if not tries:
                raise


def not_fitting(k, stuck: Iterable[Stuck]) -> str:
    """Which finished work does not fit the folder, and why."""
    return ". ".join(
        f"{_order(k, x.run)} builds on {_list(k, x.builds_on)}, which {'is' if len(x.builds_on) == 1 else 'are'} not in your folder, and does not fit without "
        f"{_it(x.builds_on)}" if x.builds_on else f"{_order(k, x.run)} does not fit your folder any more: {project_tree.listed(x.files)} " + (
            "is not there now as it was when SIA changed it" if len(x.files) == 1 else "are not there now as they were when SIA changed them") for x in stuck)


def way_out(k, p: project_tree.Project, stuck: tuple[Stuck, ...]) -> str:
    """What the person can do about that in a terminal. The last line is a command."""
    under = list(dict.fromkeys(run for x in stuck for run in x.builds_on))
    first = f"`{_named(k, f'sia project offer {p.name}', under)}` has SIA offer {_list(k, under)} again. " if under else ""
    return f"{first}{_by_hand(k, stuck)} Then leave {_it(stuck)} out:\n    {_named(k, f'sia project leave-out {p.name}', (x.run for x in stuck))}"


def _by_hand(k, stuck: Collection[Stuck]) -> str:
    shown = " and ".join(f"`sia changes {_order(k, x.run).lstrip('#')}`" for x in stuck)
    return f"{shown} {'shows' if len(stuck) == 1 else 'show'} what SIA did. Take over by hand what you want of {_it(stuck)}, or ask SIA for {_it(stuck)} anew."


def _it(some: Collection) -> str:
    return "it" if len(some) == 1 else "them"


def _named(k, command: str, orders: Iterable[str]) -> str:
    """The command with the Orders of these Runs, as a person types them."""
    return f"{command} {' '.join(_order(k, run).lstrip('#') for run in orders)}"


def _place(folder: project_tree.Folder) -> Path | None:
    """Where the person has the branch open that SIA goes by, None for nowhere. ConfigError where it would move under what they do there."""
    at = project_tree.checked_out(folder)
    if at and not at.there:
        is_open, line = f"Your branch {folder.branch} is open in the git worktree {at.path}, and that", f"git -C {shlex.quote(str(folder.path))} worktree"
        if project_tree.is_lost(folder, at.path):
            raise ConfigError(f"{is_open} does not find your folder any more, as after one of the two was moved. Mend that first:\n"
                              f"    {line} repair {shlex.quote(str(at.path))}")
        first = "move away what stands in its place now, and tell git so" if os.path.lexists(at.path) else "tell git so first"
        raise ConfigError(f"{is_open} is not there now. Bring it back. Or when it was moved, by itself or with a folder around it, tell git where it is now with "
                          f"`{line} repair <its folder>`. Then do this again. If you deleted it, {first}:\n"
                          f"    {line} remove {shlex.quote(str(at.path))}")
    if at and at.rebased:
        raise ConfigError(f"A rebase of your {folder.branch} is not over. Go on with `git rebase --continue` in {at.path}, or end it there with "
                          "`git rebase --abort`, and do this again")
    return at and at.path


# ====================================================================== finished work comes home

def to_bring_in(k) -> list[dict]:
    """Each project whose finished work is in SIA's copy and not in the person's folder: {"name", "runs", "command", "branch", "along",
    "stuck", "left_out", "why"}. runs: those whose work command brings in, oldest first, or None where SIA cannot look into that folder, and
    why says the reason. branch: the one that it comes into, where no folder of theirs has that open now, so that they do not see it there;
    else None. A project is there also when only this is so. along: those whose work is there once that is, as one of runs made the same.
    stuck: each whose work does not fit, {"run", "files", "builds_on", "command"}: where, the Runs among left_out that it was made on and
    would fit with, and the command that leaves it out too. left_out: those that SIA offers no more, as the person left them out, or changed
    or removed there since what they made."""
    copies, found = project_tree.local_copies(k), []
    for p in projects.registered(k).values():
        if not p.here or p.name not in copies:
            continue
        entry = {"name": p.name, "runs": [], "command": "", "branch": None, "along": [], "stuck": [], "left_out": [], "why": ""}
        try:
            met = meet(k, p, folder_of(k, p))
            entry.update(runs=list(met.waits.values()), command=f"sia project bring {p.name}" if met.waits else "", along=list(met.along),
                         stuck=_for_a_program(k, p, met.stuck),
                         branch=met.folder.branch if met.folder.aside and not project_tree.checked_out(met.folder) else None, left_out=sorted(met.left.values()))
        except ConfigError as e:
            waits, left = _alone(k, p)
            entry.update(left_out=left, **({"runs": None, "why": str(e)} if waits else {}))
        if entry["runs"] != [] or entry["stuck"] or entry["left_out"] or entry["branch"]:
            found.append(entry)
    return found


def _for_a_program(k, p: project_tree.Project, stuck: Iterable[Stuck]) -> list[dict]:
    return [{"run": x.run, "files": list(map(project_tree.show, x.files)), "builds_on": list(x.builds_on),
             "command": _named(k, f"sia project leave-out {p.name}", [x.run])} for x in stuck]


def _alone(k, p: project_tree.Project) -> tuple[bool, list[str]]:
    """Where SIA cannot look into the folder: whether finished work waited when it did last, and the Runs whose work it offers no more."""
    last = projects.folder_of(k.config.raw()["projects"][p.name]) or project_tree.source_there(k, p.name) or ""
    try:
        copy = _copy(k, p, project_tree.Folder(Path(last), "", {}, project_tree.branch_there(k, p.name) or ""))
    except ConfigError:
        return False, []
    return bool(copy.waits or copy.aside), sorted(copy.left.values())


def left_behind(k, name: str) -> str:
    """The Orders of a project that SIA finished and whose work is not in the person's folder, up to the verb. "" for none, and where SIA
    cannot look into that folder."""
    p = projects.registered(k).get(name)
    if p is None or not p.here or name not in project_tree.local_copies(k):
        return ""
    try:
        met = meet(k, p, folder_of(k, p))
    except ConfigError:
        return ""
    return _orders(k, [*met.waits.values(), *met.along, *(x.run for x in met.stuck)]) if met.waits or met.stuck else ""


def _order(k, run: str) -> str:
    a = k.runs.get(run)
    return desks.show(a) or f"Run {a['number']}"


def _list(k, names: Iterable[str]) -> str:
    said = [_order(k, run) for run in names]
    return " and ".join(filter(None, (", ".join(said[:-1]), *said[-1:])))


def _orders(k, names: Collection[str], one: str = "is", more: str = "are") -> str:
    """The Orders of these Runs, up to the verb."""
    return f"{_list(k, names)} {more if len(names) > 1 else one}"


def command(k, action: str, name: str | None, as_json: bool, orders: Iterable[str]) -> tuple[int, str]:
    """`sia project bring <name> [--json]`: all that SIA finished and that fits comes into the person's own folder. Exit 0 when work came or
    none waited, 1 when none of what waits could come.
    `sia project leave-out <name> <Order> ... [--json]`: SIA offers these no more. Exit 1 when one of them was in the folder already.
    `sia project offer <name> <Order> ... [--json]`: SIA offers these again. Exit 1 when one of them does not fit the folder.
    Each exits with 2 for a project that has no such folder. The JSON has under runs those that came, were left out, or wait again, and says
    apart what does not fit (to_bring_in). untested: work came, and SIA has not seen the project's tests pass on the files that the last commit
    of that branch has now, as when the person had newer commits there than the Run whose check passed. It is false when nothing came."""
    p, done, stuck, more, untested, mended = projects.registered(k).get(name), [], (), "", False, []
    which = {"bring": "", "leave-out": " that you do not want in your folder", "offer": " that SIA is to offer again"}[action]
    if p is None or not p.here:
        code, says = runs.EXIT_REFUSED, (
            f"What SIA finishes for {name} comes as a pull request to {p.repo}, not into a folder." if p else
            f"SIA has no project named {name}." if name else
            f"Name the project, and the finished Orders of it{which}: `sia project {action} <name> <Order>`." if which else
            "Name the project whose finished work you want in your folder: `sia project bring <name>`.")
    elif which and not orders:
        code, says = runs.EXIT_REFUSED, f"Name the finished Orders{which}: `sia project {action} {name} <Order>`."
    else:
        try:
            named = list(dict.fromkeys(run for said in orders for run in _finished(k, p, said)))
            with _in_turn(k, p):
                code, done, says, stuck, more, untested = _bring(k, p, mended) if action == "bring" else (
                    _leave_out if action == "leave-out" else _offer)(k, p, named)
        except ConfigError as e:
            code, says = runs.EXIT_FAILED, _refusal(e, {"leave-out": "Nothing was left out.", "offer": "Nothing is offered again."}.get(action, ""))
        except KeyboardInterrupt:  # not while git brings something in: that is settled first (project_tree.forward)
            code, says = runs.EXIT_FAILED, "You stopped it before SIA was done. Do this again, and SIA goes on from there."
    if mended:
        says = f"{mended[0]}. {says.replace(NOTHING, 'Nothing else changed in your folder.')}"
    if as_json:
        return code, json.dumps({"brought": action == "bring" and bool(done), "says": says, "runs": done, "stuck": _for_a_program(k, p, stuck),
                                 "untested": untested}, ensure_ascii=False)
    return code, "\n".join(filter(None, (says + more, stuck and f"{not_fitting(k, stuck)}. {way_out(k, p, stuck)}", untested and (
        "SIA has not seen your tests pass with all of this together. To try them:\n"
        f"    sia project try {p.name}"))))


NOTHING = "Nothing changed in your folder."


def _refusal(e: ConfigError, nothing: str = "") -> str:
    says = str(e) if isinstance(e, project_tree.Halfway) else f"{nothing or NOTHING} {e}"
    return says if says.rpartition("\n")[2].startswith("    ") else says.rstrip(".") + "."  # a command to copy ends where its line does


class _Said(NamedTuple):
    code: int                      # the exit code
    runs: list[str]
    says: str
    stuck: tuple[Stuck, ...] = ()  # what does not fit
    more: str = ""                 # what to say in a terminal after it
    untested: bool = False         # as the JSON has it (command)


# Each of the three raises ConfigError when SIA cannot take what the folder has now: then nothing changed.

def _bring(k, p: project_tree.Project, mended: list[str]) -> _Said:
    _save(k, p, "", "SIA's work comes in", mended)
    met = _settled(k, p)
    if met.how == "moved":
        met = meet(k, p, met.folder)
    if waits := list(met.waits.values()):
        copy = project_tree.local_copy(k, p.name)
        tested = projects.passed_on(k, p, project_tree.tree_of(copy, met.tip))
        try:
            return _Said(runs.EXIT_OK, waits, _carry(k, p, met), met.stuck, untested=p.has_tests and not tested)
        except ConfigError as e:
            says, more = _refusal(e), ""
            its = [run for commit, run in met.waits.items() if isinstance(e, project_tree.InTheWay) and e.of(copy, commit)]
            if 0 < len(its) < len(waits):
                says += f" Without {_list(k, its)} the others can come in."
                more = f" To leave {_it(its)} out:\n    {_named(k, f'sia project leave-out {p.name}', its)}"
            return _Said(runs.EXIT_FAILED, [], says, met.stuck, more)
    if met.stuck:
        return _Said(runs.EXIT_FAILED, [], NOTHING, met.stuck)
    out, more = sorted(met.left.values()), ""
    if out:
        more = f" {_orders(k, out)} not there, as you left {_it(out)} out, or changed or removed there what {'it' if len(out) == 1 else 'they'} made."
    return _Said(runs.EXIT_OK, [], f"There is nothing to bring in: no finished work waits for {met.folder.path}.", more=more + _to_offer(k, p, out))


def _leave_out(k, p: project_tree.Project, orders: list[str]) -> _Said:
    met, says = _settled(k, p, orders), []
    out, there = [run for run in orders if run in met.left.values()], [run for run in orders if run not in met.left.values()]
    if out:
        k.record.event("project_left_out", None, project=p.name, runs=out)
        says.append(f"{_orders(k, out)} left out. SIA does not offer {_it(out)} any more.")
    if on_it := [x for x in met.stuck if {*x.builds_on} & {*out}]:
        says.append(f"{not_fitting(k, on_it)}.")
    if there:
        says.append(f"{_orders(k, there, 'has', 'have')} come into your folder before.")
    return _Said(runs.EXIT_FAILED if there else runs.EXIT_OK, out, " ".join(says), more=_to_offer(k, p, out))


def _to_offer(k, p: project_tree.Project, out: Collection[str]) -> str:
    return f" To have SIA offer {_list(k, out)} again:\n    {_named(k, f'sia project offer {p.name}', out)}" if out else ""


def _offer(k, p: project_tree.Project, orders: list[str]) -> _Said:
    met = _settled(k, p, again=orders)
    waits, stuck = [run for run in (*met.waits.values(), *met.along) if run in orders], [x for x in met.stuck if x.run in orders]
    there, says, more = [run for run in orders if run not in waits and run not in [x.run for x in stuck]], [], ""
    if waits:
        says.append(f"{_orders(k, waits, 'waits', 'wait')} for you again.")
    if there:
        says.append(f"{_orders(k, there)} in the last commit of your branch {met.folder.branch} already.")
    if was_there := [x for x in stuck if x.commit not in met.aside]:  # what came once and does not fit any more is not kept as work that waits
        says += [f"{_order(k, x.run)} came into your folder before, and {project_tree.listed(x.files)} {'was' if len(x.files) == 1 else 'were'} changed there since."
                 for x in was_there]
        more = f" {_by_hand(k, was_there)}"
    if waits:
        more += f" To bring in what waits:\n    sia project bring {p.name}"
    k.record.event("project_offered", None, project=p.name, runs=orders)
    return _Said(runs.EXIT_FAILED if stuck else runs.EXIT_OK, waits, " ".join(says), tuple(x for x in stuck if x.commit in met.aside), more)


def _settled(k, p: project_tree.Project, without: Collection[str] = (), again: Collection[str] = ()) -> Meeting:
    """What _caught_up says of the person's folder. ConfigError also where the two are not one project."""
    met = _caught_up(k, p, folder_of(k, p), without, again)
    if not met.how:
        raise ConfigError(project_tree.unrelated(k, p, met.folder.path))
    return met


def _carry(k, p: project_tree.Project, met: Meeting) -> str:
    """All that waits and fits goes into the person's folder: where it is now. ConfigError when it cannot."""
    folder, copy = met.folder, project_tree.local_copy(k, p.name)
    src, branch, own, where = folder.path, folder.branch, project_tree.git_dir(folder.path), _place(folder)
    project_tree.git(own, "fetch", "-q", "--no-tags", str(copy), met.tip)
    if where:
        project_tree.forward(where, met.tip)
    else:
        project_tree.git(own, "update-ref", f"refs/heads/{branch}", met.tip, folder.at)
    project_tree.git(copy, "update-ref", folder.seen, met.tip)
    k.record.event("project_brought_in", None, project=p.name, commit=met.tip)
    said, one = f"{_orders(k, [*met.waits.values()])} in", len(met.along) == 1
    same = f" With that, {_orders(k, met.along)} there too, as {'its change is' if one else 'their changes are'} the same." if met.along else ""
    if where or not folder.aside:  # a bare repository has no files to show
        return f"{said} {where or src} now.{same}"
    return f"{said} the branch {branch} of {src} now. That folder is on {folder.on or 'no branch'}, and shows it once you switch to {branch}.{same}"


def _finished(k, p: project_tree.Project, said: str) -> list[str]:
    """The Runs that finished this Order of p, for a person who names it as `sia changes` takes it."""
    at = desks.parse(said) if desks.TARGET.fullmatch(said) else None
    found = [a["id"] for a in k.runs.all() if (a["id"] == said or at and desks.where(a) == at) and runs.is_succeeded(a)
             and (a.get("project") or {}).get("name") == p.name]
    if not found:
        raise ConfigError(f"SIA finished no Order {said} for {p.name}")
    return found
