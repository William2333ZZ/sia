"""`sia project onboard`: connect a project to SIA. One command does what people used to do by hand (ADR-0025, 0027, 0030).

What it does, in this order. Each step first looks at how things are and leaves alone what is already so: run again,
it changes nothing and says so. --dry-run stops after looking and says what it would do.

1. A folder has a commit to start from. The project's repo answers. It is private, or the person says that everyone may read
   what SIA writes there (the Kernel pushes branches and PRs, and on an own queue writes on its Orders): with --public, or as
   the answer to the one question this command asks at a terminal. The target branch is there, or the repo is empty and the
   first Order makes it.
2. A directory given as the project: SIA's branch has the name of the branch that the directory is on, or the one given, and starts
   from its commit in the Kernel's local repo for the project. Later that branch goes where the directory's branch is (own_folder).
   Its Orders and pull requests are kept in the home too, wherever SIA's own are (ADR-0049).
3. A Line given as a package directory is installed (as `sia line install` does); one given by name must be installed.
4. The registration (repo, branch, check, queue, Line, that word, the person's own folder) and the project's seats: one
   write of the Kernel config through k.config.rewrite(), refused unless the whole result still checks (registry;
   config.check when seats change).
5. Orders filed in SIA's queue on GitHub point at the project with the label project:<name>, so SIA's repo gets that
   label. An own queue needs none: the Kernel makes the labels it uses when it first uses them (ADR-0027).

Nothing here deletes. The changes no SIA command takes back (a label in SIA's repo, a branch pushed into the local
repo, a first registration) say so in the plan --dry-run prints and in the report.
"""

from __future__ import annotations

import json
import os
import re
import shlex
import tempfile
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path

from kernel import config, desks, github_channel, launcher, line_packages, new_folder, own_folder, project_tree, projects, questions, sandbox_run
from kernel.limits import ConfigError, refusal_reason
from kernel.records import brief
from kernel.runs import EXIT_FAILED, EXIT_OK, EXIT_REFUSED


class Refused(Exception):
    """Onboarding can't go on. says: why, in plain words. by_hand: what a person types at a terminal to go on; a program that asks
    them itself leaves that out."""
    needs = ""    # what they can give to go on, in one word for such a program
    command = ""  # what to type in a terminal first, when that alone is what is missing

    def __init__(self, says: str, by_hand: str = "") -> None:
        super().__init__(f"{says}. {by_hand}" if by_hand else says)
        self.says = says


class NeedsCommit(Refused):
    """The folder is a project's, and has no commit that SIA can start from. command makes the first one."""
    needs = "commit"

    def __init__(self, folder: Path, why: str, holds: new_folder.Holds) -> None:
        self.folder, self.holds = folder, holds
        self.command = f"sia project first-commit {shlex.quote(str(folder))}"
        super().__init__(f"{folder} {why}. SIA starts from a git commit, and the AI reads every file in it",
                         f"{holds.told()} To make it:\n  {self.command}")


class NeedsName(Refused):
    """The project's name does not do: it is no name that SIA takes, or another project has it."""
    needs = "name"


class NeedsSame(Refused):
    """SIA has a project of that name, and does not know this folder as the person's own of it. They share commits, as two folders of one
    project do, and two projects made from one template: only the person knows."""
    needs = "same"


class NeedsCheck(Refused):
    """The project has no check command yet and none was given, or the one given cannot run. found: the one that seems to test it, and the
    file that it goes by (new_folder.found_check)."""
    needs = "check"

    def __init__(self, says: str, found: tuple[str, str] | None = None) -> None:
        typed, where = found or ("<command>", "")
        super().__init__(says, f'Give it with --check "{typed}"' + (f" (SIA goes by {where})" if found else "") + " or, while there are no "
                         "tests yet, --check true")
        self.found = found


class NeedsGh(Refused):
    """The project is on GitHub, and gh, which does all of SIA's work there, is not installed or not logged in. command repairs it."""

    def __init__(self, repo: str, found: launcher.Found, why: str) -> None:
        says, log_in = f"SIA reaches {repo} with the program gh, and {why}", github_channel.LOG_IN
        if found.path:
            self.command, by_hand = log_in, f"To log in, type `{log_in}` in a terminal"
        elif launcher.SYSTEM == "darwin":
            self.command = f"brew install gh && {log_in}"
            says, by_hand = f"{says}. It comes from https://cli.github.com", f"To install it and log in, type `{self.command}` in a terminal"
        else:  # each system installs it in its own way
            says, by_hand = f"{says}. Install it (https://cli.github.com), then log in with `{log_in}`", ""
        super().__init__(says, by_hand)


class NeedsWord(Refused):
    """The repo is public, and the person has not said that everyone may read what SIA writes there."""
    needs = "public"

    def __init__(self, repo: str) -> None:
        super().__init__(f"{repo} is a public repo, so everyone could read what SIA writes there: {projects.WHAT_IT_WRITES}",
                         "If they may, run the same command with --public. If not, make the repo private first")
        self.repo = repo


@dataclass(frozen=True)
class Step:
    """One line of the report: something that holds once onboarding is done."""
    text: str
    change: bool = False  # this run makes it so (a dry run: would)
    undo: str = ""        # how to take the change back
    note: bool = False    # no change, but the person has to know
    by_itself: bool = False  # a change that SIA makes before the project's next Run also when nobody asks for it (own_folder.take_newer)
    typed: str = ""       # what a person can type about it. SIA's page has a button for that


@dataclass
class Plan:
    """What onboarding found and what it will change. Built by looking only (look); connect does the changes."""
    p: project_tree.Project            # the registration as it will be
    old_entry: dict | None         # the project's config entry as it was (None: not registered yet)
    entry: dict                    # ... and as it will be written
    old_slots: list | None = None  # agent.slots as they were, when they change
    slots: list | None = None      # ... and as they will be written
    package: Path | None = None    # a Line package directory to install
    seed: Path | None = None       # a directory that SIA's copy goes by
    met: own_folder.Meeting | None = None  # ... how the two stood when looked at; None: SIA's copy stays as it is
    found: tuple[str, str] | None = None   # while the project has no tests, the command that seems to test it, as in NeedsCheck
    label: str = ""                # a label to make in SIA's repo
    copy: list[Step] = field(default_factory=list)   # the steps about SIA's copy of a folder
    spare: list[Step] = field(default_factory=list)  # the steps that the project's Orders do not need
    steps: list[Step] = field(default_factory=list)
    first_order: list[str] = field(default_factory=list)

    @property
    def changes(self) -> bool:
        return any(s.change for s in self.steps)

    @property
    def connected(self) -> bool:
        """Its Orders can be worked on as things are."""
        return not any(s.change for s in self.steps if s not in self.spare)


def command(k, target: str | None, name: str | None = None, check: str | None = None, branch: str | None = None,
            queue: str | None = None, seats: int | None = None, line: str | None = None, folder: str | None = None,
            same: bool = False, public: bool = False, dry_run: bool = False, as_json: bool = False) -> tuple[int, str]:
    """`sia project onboard <owner/repo or directory> [--name] [--check] [--branch] [--queue] [--seats] [--line] [--folder] [--same]
    [--public] [--dry-run] [--json]`."""
    about = (k, target or "", name, check, branch, queue, seats, line, folder, same)
    try:
        try:
            plan = look(*about, public=public)
        except NeedsWord as e:
            if dry_run or as_json:
                raise
            _ask_for_the_word(e)
            plan = look(*about, public=True)
    except (Refused, ConfigError) as e:
        if as_json:
            return EXIT_REFUSED, _answer(why=e)
        return EXIT_REFUSED, f"Nothing changed: {str(e).rstrip('.')}" + ("" if isinstance(e, NeedsCommit) else ".")  # its last line is a command
    code, report = (EXIT_OK, _report(plan, True)) if dry_run else connect(k, plan)
    if as_json:
        return code, _answer(plan, plan.connected or not dry_run and code == EXIT_OK, report if code else "")
    return code, report


def _answer(plan: Plan | None = None, connected: bool = False, why: str | Exception = "") -> str:
    """What --json prints: the plan with its steps, or why there is none and what the person can give to go on."""
    says, more = why.says if isinstance(why, Refused) else str(why), {}
    if isinstance(why, NeedsCommit):
        more = {"holds": why.holds.for_a_program()}
    elif isinstance(why, NeedsCheck) or plan and not plan.p.has_tests:
        found = why.found if isinstance(why, NeedsCheck) else plan.found
        more = {"found": dict(zip(("check", "where"), found)) if found else None}
    return json.dumps({"name": plan.p.name if plan else "", "repo": plan.p.repo if plan else "", "connected": connected,
                       "steps": [{"text": s.text, "change": s.change, "undo": s.undo, "note": s.note} for s in plan.steps] if plan else [],
                       "needs": getattr(why, "needs", ""),
                       "says": says and f"{says.rstrip('.')}.", "command": getattr(why, "command", ""), **more}, ensure_ascii=False)


def _ask_for_the_word(e: NeedsWord) -> None:
    """Returns after the person's yes. Where there is no terminal to ask in, e stands: it names the option that says it."""
    try:
        said = questions.ask(f"{e.repo} is a public repo. Everyone could read what SIA writes there: {projects.WHAT_IT_WRITES}.\n"
                             "May everyone read that? [y/n] ", questions.yes, no="")
    except questions.Stopped:
        raise e from None
    except KeyboardInterrupt:  # Ctrl-C or Ctrl-D at the question: not said
        print()
        raise e from None
    if not said:
        raise Refused(f"{e.repo} is a public repo, and you do not want everyone to read what SIA writes there. Make it private first")


def connect(k, plan: Plan) -> tuple[int, str]:
    """Make the changes of a plan look() gave, if it has any, and report them."""
    if not plan.changes:
        return EXIT_OK, _report(plan, False)
    try:
        _apply(k, plan)
    except (Refused, config.Unchanged, ConfigError, OSError) as e:
        return EXIT_FAILED, (f"Not fully connected: {brief(str(e), 400).rstrip('。.')}. What was done stays, and is "
                             "not done twice when you connect it again.")
    return EXIT_OK, _report(plan, False)


# ====================================================================== look

def look(k, target: str, name: str | None = None, check: str | None = None, branch: str | None = None,
         queue: str | None = None, seats: int | None = None, line: str | None = None, folder: str | None = None,
         same: bool = False, public: bool = False) -> Plan:
    """What connecting target would change, changing nothing. Refused when it cannot be done (NeedsCommit: until the folder has a
    commit; NeedsName and NeedsCheck: until a name or a check command that will do is given; NeedsSame: until the person said it
    is the same project; NeedsGh: until gh is installed and logged in; NeedsWord: until they said that everyone may read what SIA
    writes in this public repo), and ConfigError when git cannot read the folder or SIA's copy."""
    try:
        raw = k.config.whole()
    except config.Unchanged as e:
        raise Refused(str(e)) from None
    reg, problem = projects.registry(raw)
    if problem:
        raise Refused(f"projects in the Kernel config is written wrong: {problem}")
    kind = (raw.get("github") or {}).get("kind")
    local = kind == "local"  # SIA's own Orders are on this computer
    seed, mine, repo = None, None, projects.repo_of(target)
    if target and Path(target).is_dir() and (local or not repo):  # code/my-app is a folder too
        if folder is not None:
            raise Refused("The directory you connect is your own folder already", "--folder goes with an owner/repo")
        seed = Path(target).resolve()
        mine = start_of(k, seed)
        name = name or _name_of(k, reg, seed) or _moved(k, raw, reg, mine, same)
        repo = f"{desks.HERE}{name or slug(seed.name)}"  # only a label: it follows the project's name
    elif not repo:
        if local:
            raise Refused(f"There is no folder {brief(target, 80)}" if target else "Name your project's folder, or its repository on GitHub",
                          "A repository on GitHub is written as owner/repo")
        raise Refused(f"{brief(target, 80) or '(not written)'} is no repository on GitHub: write owner/repo, or its address")
    elif desks.is_here(repo) and not any(p.repo.lower() == repo.lower() for p in reg.values()):
        raise Refused(f"This SIA takes a project from a folder on this computer, and there is no folder {repo} here. For the "
                      f"repository {repo} on GitHub, name your own folder of it: `git clone https://github.com/{repo}.git` makes one")
    if not desks.is_here(repo) and kind != "fake":
        found, login, why = github_channel.gh_account()
        if login == "":  # None: no answer this time, and the next questions to GitHub are asked again until there is one
            raise NeedsGh(repo, found, why)
    before = _registered(raw, reg, repo, name, branch)
    name = name or (before.name if before else slug(repo.split("/", 1)[1]))
    if not name:
        raise NeedsName(f"No project name can be made from {brief(target, 80)} (a to z, digits and hyphens)", "Give one with --name")
    if before is None:
        if name in reg:
            raise _taken(raw, reg[name], repo)
        if why := projects.name_problem(name):
            raise NeedsName(why, "Give another one with --name")
    # Only what this run says is written: keys it doesn't name stay as they are, so a rerun rewrites nothing.
    old = dict(raw["projects"][name]) if before else None
    entry = dict(old) if old else {"repo": repo, "branch": mine and mine.on or "main"}
    if branch:
        if mine and (missing := project_tree.missing_branch(branch, mine.refs)):
            raise Refused(f"{seed}: {missing}", "If the branch name is wrong, run it again with --branch")
        entry["branch"] = branch
    mine = mine and mine.of(entry["branch"])
    if mine and before is None:  # said before anybody is asked for a test command
        _fits(own_folder.Meeting(mine, "new"))
    if mine and entry.get("saves", True) and ("saves" not in entry or projects.folder_of(entry) != str(seed)):  # a no holds for each folder
        entry["saves"] = project_tree.only_sia(mine)
    if not branch and before is None and mine is None:  # nobody is asked for the test command of a repository that is not there
        try:
            entry["branch"] = project_tree.default_branch(k, project_tree.Project(name, repo, "main", ()))
        except (ConfigError, OSError) as e:
            raise _unreachable(repo, e, f". There is no folder {target} here either" if local and target == repo else "") from None
    if check:
        here = (seed, mine.at) if mine else (project_tree.local_copy(k, name), f"refs/heads/{before.branch}") if before and before.here else None
        try:
            entry["check"] = projects.test_command(k, check, here)
        except ValueError as e:
            raise NeedsCheck(str(e).rstrip(".")) from None
    if not entry.get("check"):
        raise NeedsCheck(WHAT_TESTS_IT, _found(k, project_tree.Project(name, repo, entry["branch"], ()), mine))
    if desks.is_here(repo) and not local:
        if queue == "sia":
            raise Refused(projects.STAYS_HERE)
        queue = "own"
    if queue and (queue == "own" or "queue" in entry):
        entry["queue"] = queue
    if public:
        if desks.is_here(repo):
            raise Refused(projects.NOBODY_READS)
        entry["public"] = repo
    install, entry_line = _line(k, name, line)
    if entry_line:
        entry["line"] = entry_line
    candidate = {**raw, "projects": {**(raw.get("projects") or {}), name: entry}}
    found, problem = projects.registry(candidate)
    if problem:
        raise Refused(problem, "Switch that folder to another branch, or name one of its branches with --branch" if mine and not old else "")
    p = found[name]
    plan = Plan(p, old, entry, seed=seed, package=install[0] if install else None, found=None if p.has_tests else _found(k, p, mine))
    reach, refs = _reach(k, plan)
    seats_step = _seats(k, raw, candidate, plan, seats)
    label = [] if local or plan.p.own_queue else [_label(k, plan)]
    about = [Step(what_sia_does("" if seed else plan.p.branch, plan.p.saves), note=True)] if before is None else []
    plan.copy = _seed_step(k, plan, refs, same, mine)
    plan.steps = [*about, *([] if plan.p.here else [reach]), *_public_step(k, plan), *plan.copy, *install[1:],
                  _register(plan, before), *([] if local and plan.p.here else [_queue(k, plan, before)]), _line_step(k, plan), seats_step,
                  *_folder_step(k, plan, seed, folder), *_saves_step(plan), *label]
    plan.first_order = _first_order(k, raw, plan.p, plan.p.line or projects.line_of(k, None),
                                    plan.package is not None)
    return plan


def _found(k, p: project_tree.Project, mine: project_tree.Folder | None) -> tuple[str, str] | None:
    """The command that seems to test the project, from the files in the commit that SIA starts from, when SIA would take it. It is only offered, so
    whatever goes wrong here is no reason to refuse."""
    try:
        if mine or p.here:
            repo, at = (mine.path, mine.at) if mine else (Path(project_tree.channel(k, p).git_remote()[0]), p.branch)
            files, read = project_tree.files_in(repo, at), lambda x: project_tree.text_of(repo, at, x)
        else:
            gh = project_tree.channel(k, p)
            files, read = gh.files(p.branch), lambda x: gh.read_file(x, p.branch)
        found = new_folder.found_check(files, read, lambda program: sandbox_run.has(k, program))
        if found:
            projects.test_command(k, found[0])
        return found
    except Exception:  # noqa: BLE001
        return None


# What a check command has to be, for a person who gives the first one.
WHAT_TESTS_IT = ("SIA tests each change with one command of yours, and takes the change only when that command ends without an error. The "
                 "command runs in a sandbox and sees only the files that git holds. So a project that needs packages installs them first, "
                 "such as with npm ci && npm test" +
                 (". On Linux you allow that once the project is connected, with `sia project packages <name> yes`"
                  if launcher.SYSTEM == "linux" else ""))


def what_sia_does(branch: str, saves: bool = False) -> str:
    """What a person should know before they connect a project: this branch of a repository on GitHub, or "" for a folder. saves: Project.saves."""
    own = ("SIA works on its own copy of the project, inside its home, and starts from the newest version of your folder. "
           "Your files change only when you say so, and only by finished work"
           if saves else
           "SIA works on its own copy of the project, inside its home. The copy starts from your last commit and takes your newer ones "
           "before each piece of work, so commit what it should have. SIA writes in your folder only when you say so, and only "
           "finished work"
           if not branch else
           f"SIA works on its own copy of the project. It never writes in a folder of yours: finished work comes as a pull request. "
           f"The copy starts from the last commit of {branch} on GitHub, so push first what it should have")
    reach = "reaches nothing outside but its model" if launcher.SYSTEM == "linux" else "can reach the internet"
    return (f"{own}. The AI that works on it reads all of the copy and {reach}. What it cannot do is in "
            f"{launcher.KERNEL_CODE_DIR.parent / 'SECURITY.md'}")


def slug(text: str) -> str:
    """A project name made from a repo or directory name: lower case, letters without their accents, digits and hyphens, at most 40."""
    plain = "".join(c for c in unicodedata.normalize("NFKD", text) if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9]+", "-", plain.lower()).strip("-")[:40].rstrip("-")


def _name_of(k, reg: dict, src: Path) -> str | None:
    """The project whose copy started from the directory src, when that says it: its name can be another than src's. One that was
    taken off counts too, so that connecting it again goes on from there."""
    there = [x for x in project_tree.local_copies(k) if project_tree.started_from(k, x, src)]
    found = [x for x in there if x in reg and reg[x].repo == f"local/{x}"] or [x for x in there if x not in reg]
    return found[0] if len(found) == 1 else None


def _moved(k, raw: dict, reg: dict, mine: project_tree.Folder, same: bool) -> str | None:
    """The project whose own folder is gone, when this one shares commits with SIA's copy of it: the person moved it, and gave it another
    name. NeedsSame until they said so."""
    for p in reg.values():
        was = projects.folder_of(raw["projects"][p.name])
        if was and p.name != slug(mine.path.name) and not os.path.isdir(was) and p.name in project_tree.local_copies(k) and own_folder.meet(k, p, mine.of(p.branch)).how:
            if not same:
                raise NeedsSame(f"This looks like your project {p.name}: both start from the same commits, and its folder {was} is not "
                                "there any more", SAY_WHICH)
            return p.name
    return None


def _taken(raw: dict, p: project_tree.Project, repo: str) -> NeedsName:
    """p has the name. A folder here and a repository on GitHub can be one project of the person, and only they know it."""
    says = f"The project name {p.name} is already registered for {p.here and projects.folder_of(raw['projects'][p.name]) or p.repo}"
    if p.here == desks.is_here(repo):
        return NeedsName(says, "Give another one with --name")
    return NeedsName(f"{says}. If that is the same project, take it off SIA first with `sia project remove {p.name}`. Nothing is deleted",
                     "If it is not, give this one another name with --name")


def _registered(raw: dict, reg: dict, repo: str, name: str | None, branch: str | None):
    """The registration this run is about, if there is one: the name given, else the one registered for this repo."""
    if name:
        p = reg.get(name)
        if p and p.repo.lower() != repo.lower():
            raise _taken(raw, p, repo)
        return p
    same = [p for p in reg.values() if p.repo.lower() == repo.lower() and branch in (None, p.branch)]
    if len(same) > 1:
        raise NeedsName(f"{repo} is registered as more than one project ({', '.join(p.name for p in same)})", "Say which one with --name")
    return same[0] if same else None


def _reach(k, plan: Plan) -> tuple[Step, dict]:
    """The repo answers and SIA may write there, and its branch is there unless it is empty or about to be seeded. Its refs."""
    p = plan.p
    gh = project_tree.channel(k, p)
    try:
        remote = gh.look_remote()  # looking makes nothing: a fake or local repo not made yet is empty
        refs = project_tree.remote_refs(*remote) if remote else {}
        private = gh.visibility()["private"]
    except (ConfigError, OSError, KeyError, ValueError) as e:
        raise _unreachable(p.repo, e) from None
    if not (private or p.public):
        raise NeedsWord(p.repo)
    if p.own_queue and (plan.old_entry or {}).get("queue") != "own":
        if why := projects.own_queue_problem(k, p):
            raise Refused(why.rstrip("。."))
    if plan.seed is None and (problem := project_tree.missing_branch(p.branch, refs)):
        raise Refused(f"{p.repo}: {problem}", "If the branch name is wrong, run it again with --branch")
    return Step(f"{p.repo} can be reached and is a {'private' if private else 'public'} repo"
                + ("" if refs or plan.seed else f"; it is empty now, and the Kernel creates the {p.branch} branch when the first Order is done")), refs


def _unreachable(repo: str, e: Exception, besides: str = "") -> Refused:
    return Refused(f"Cannot reach {repo} ({brief(str(e), 200)}){besides}")


def _public_step(k, plan: Plan) -> list[Step]:
    """The person's word that everyone may read what SIA writes in the repo, when they gave it."""
    p = plan.p
    if not p.public:
        return []
    new = not projects.everyone_reads(plan.old_entry, p.repo)
    return [Step(f"Everyone may read what SIA writes in {p.repo}, as you said", new,
                 f"Undo: `sia project public {p.name} no`"),
            *(Step(why, note=True) for why in [projects.stands_still(k)] if why)]


def start_of(k, folder: Path) -> project_tree.Folder:
    """A project's folder, whose commits its Orders start from; Refused, with what to do, when SIA cannot start from this one.
    k: None while there is no home yet."""
    if why := project_tree.not_for_sia(k, folder):
        raise Refused(why)

    def no_commit(why: str) -> Refused:
        if launcher.HOME.is_relative_to(folder):  # its first commit would take in everything that the person has
            return Refused(f"{folder} holds more than one project. Name the folder of one")
        holds = new_folder.look(folder)
        if inside := project_tree.show(holds.repository):
            return Refused(f"{folder} {why}, and {inside} in it is a git repository of its own. Name the folder of one project")
        return NeedsCommit(folder, why, holds)
    try:
        mine = project_tree.folder_at(folder)
    except ConfigError as e:
        if (folder / ".git").exists():
            raise Refused(f"Cannot read commits from {folder} ({brief(str(e), 200)})") from None
        if top := next((p for p in folder.parents if (p / ".git").exists()), None):
            raise Refused(f"{folder} is inside the git repository {top}. SIA takes a whole repository: name that folder") from None
        raise no_commit("is not a git repository") from None
    if "HEAD" not in mine.refs:
        if project_tree.git_dir(folder) == folder:
            raise Refused(f"{folder} is a bare git repository without a commit, so it has no files to start from. Name the folder that has them")
        # {its name as git shows it: whether only a remote has it}, the folder's own first
        has = {x.split("/", 2)[2]: x.startswith("refs/remotes/") for x in sorted(mine.refs)
               if x.startswith(("refs/heads/", "refs/remotes/")) and not x.endswith("/HEAD")}
        if has:
            opened, (name, far) = project_tree.git(folder / ".git", "symbolic-ref", "--short", "HEAD").strip(), next(iter(has.items()))
            raise Refused(f"{folder} has the branch {opened} open, which has no commit, and there are commits on {project_tree.listed(has)}. "
                          "Open the branch that has your files first",
                          f"Such as with `{shlex.join(['git', '-C', str(folder), 'switch', *['--track'] * far, name])}`")
        raise no_commit("has no commit yet")
    return mine


def first_commit(k, target: str | None, as_json: bool) -> tuple[int, str]:
    """`sia project first-commit <folder> [--json]`: the commit that SIA starts from, in a project's folder without one. Exit 0 also when it has one
    already, 2 when there is none."""
    code, made = EXIT_OK, False
    try:
        if not target or not os.path.isdir(target):
            raise Refused(f"There is no folder {brief(target, 80)}" if target else "Name your project's folder")
        folder = Path(target).resolve()
        try:
            start_of(k, folder)
            says = f"{folder} has a commit already, so there is nothing to make."
        except NeedsCommit as e:
            new_folder.make(folder, e.holds)
            made, says = True, e.holds.made(folder)
    except (Refused, ConfigError) as e:
        code, says = EXIT_REFUSED, f"{str(e).rstrip('.')}."
    return code, json.dumps({"made": made, "says": says}, ensure_ascii=False) if as_json else says


def _seed_step(k, plan: Plan, refs: dict, same: bool, mine: project_tree.Folder | None) -> list[Step]:
    """A project given as a directory, mine: its commit becomes the target branch, while that is not there, or that branch
    goes where the directory's is (own_folder.meet)."""
    if mine is None:
        return []
    p, src, name = plan.p, plan.seed, plan.p.name
    copy, there = project_tree.local_copy(k, name), refs.get(f"refs/heads/{p.branch}")
    whose, at = f"the branch {mine.branch} of {src}" if mine.aside else str(src), mine.at[:12]
    notes = [Step(f"{src} is on {f'the branch {mine.on}' if mine.on else 'no branch'} now. SIA goes by {mine.branch}, and takes only what "
                  f"your {mine.branch} has", note=True)] if mine.aside else []
    before = (plan.old_entry or {}).get("branch", p.branch)
    if before != p.branch and (left := own_folder.left_behind(k, name)):
        notes.append(Step(f"{left} finished, and not in your folder. SIA keeps that work for the branch {before}. To bring it in, connect the "
                          f"folder with {before} again", note=True))
    met = plan.met = own_folder.meet(k, p, mine) if there else own_folder.Meeting(mine, "new")
    if met.how == "new":
        _fits(met)
        return [Step(f"SIA makes its own copy of the project, from the last {'version' if p.saves else 'commit'} of {whose} ({at})", True,
                     f"Undo: by hand, delete that copy, {copy}"), *notes]
    if not met.how:
        raise NeedsName(f"There is a project {name} already, and {project_tree.unrelated(k, p, src)}",
                        "If it is another project, give it another name with --name")
    kept = projects.folder_of(plan.old_entry or {})
    away = kept is not None and not os.path.isdir(kept)
    if not (same or kept == str(src) or away and not met.gone or project_tree.started_from(k, name, src)):
        lacks = f". The folder of that project, {kept}, is not there now, and this one lacks {commits(met.gone)} that it had" if away else ""
        raise NeedsSame(f"SIA already has a project named {name}, and this folder starts from the same commits as that one{lacks}", SAY_WHICH)
    follows = kept == str(src)
    if (was := project_tree.branch_there(k, name)) is not None and was != mine.branch:
        follows = False
        plan.spare.append(Step(f"SIA goes by {f'the branch {mine.branch}' if mine.branch else 'the commit'} that your folder is on. It went "
                               f"by {was or 'no branch'} before", True))
        notes = [plan.spare[-1], *notes]
    if met.stuck:
        notes.append(Step(f"{own_folder.not_fitting(k, met.stuck)}. SIA goes on without {'it' if len(met.stuck) == 1 else 'them'}", note=True,
                          typed=own_folder.way_out(k, p, met.stuck)))
    if met.how == "moved":
        _fits(met)
        plan.spare.append(Step(
            (f"SIA's copy of the project goes to the last commit of {whose}, {at}. It had {commits(met.gone)} that "
             f"{'are' if met.gone > 1 else 'is'} not there any more" if met.gone else
             f"SIA takes the newer commits of {whose} into its own copy of the project, up to {at}")
            + (". The finished work that your folder lacks stays, on top of it" if met.waits else ""), True, by_itself=follows))
        return [plan.spare[-1], *notes]
    return [Step("SIA has its own copy of the project, " + (
        f"at the last commit of {whose} ({at})" if met.how == "same" else
        f"with all that {whose} has" + (", and with finished work that is not there yet" if met.waits else "")), note=bool(met.waits),
        typed=f"This brings it in:\n    sia project bring {name}" if met.waits else ""), *notes]


def commits(n: int) -> str:
    return f"{n} commit{'s' * (n != 1)}"


SAY_WHICH = "If it is the same project, run this again with --same. If it is another project, give it another name with --name"


def _fits(met: own_folder.Meeting) -> None:
    """Refused, with what to do, when SIA cannot start from the commit that a person's folder is at."""
    why, to_do = own_folder.unfit(met)
    if why:
        raise Refused(why, to_do)


def _line(k, name: str, line: str | None) -> tuple[tuple, str | None]:
    """--line: a package directory (installed if this copy isn't the one in use) or the name of an installed Line.
    Returns ((package dir, its Step) or (), the Line to write into the registration or None to leave it)."""
    if line is None:
        return (), None
    src = Path(line)
    if not (src / "line").is_dir():
        if line_packages.NAME_RE.fullmatch(line) and line_packages.line_current(k, line) is not None:
            return (), line
        raise Refused(f"No Line named {brief(line, 40)} was ever installed, and {brief(line, 80)} is not a directory with line/")
    with tempfile.TemporaryDirectory(prefix="sia-onboard-line-") as tmp:
        try:
            lname, digest = line_packages.read_package(line, Path(tmp))
        except config.Unchanged as e:
            raise Refused(f"The Line package cannot be installed: {e}") from None
    current, (n, there) = line_packages.line_current(k, lname), line_packages.line_copy(k, lname, digest)
    if there and n == current:
        return (), lname
    # Every project whose Runs resolve to this Line starts on this copy: by its own registration or by the home's
    # default, and whether it runs on another copy now or waits because the Line isn't installed.
    others = ", ".join(x for x in projects.line_users(k).get(lname, []) if x != name)
    if current:
        also = f"; {others} are on this Line too, and their later Runs use this copy too" if others else ""
        undo = f"Undo: copy {current} was in use before; `sia line back {lname}` goes back one copy at a time, `sia line list` shows the copies"
    else:
        also = (f"; {others} are on this Line too and are not dispatched now because it is not installed; "
                "once it is, their Orders are dispatched too and use this copy") if others else ""
        undo = (f"SIA cannot undo it: there is no command to remove a Line, and once it is installed {others}'s Orders are dispatched" if others else
                "Undo: just do not use it; the copy installed stays in the Kernel's storage")
    step = Step(f"Line {lname} uses copy {n} (the one in {src}){also}", True, undo)
    return (src, step), lname


def _register(plan: Plan, before) -> Step:
    p = plan.p
    changed = before is None or (before.branch, before.check) != (p.branch, p.check)
    undo = (f"Undo: `sia project remove {p.name}`" if before is None else
            f"Undo: connect it again with branch {before.branch} and check command `{before.check_text}`")
    on = "" if p.here else f"works on branch {p.branch} of {p.repo}, and "
    how = f"tests each change with `{p.check_text}`" if p.has_tests else "takes each change that passes Review, as the project has no tests yet"
    return Step(f"SIA {on}{how}", changed, undo)


def _queue(k, plan: Plan, before) -> Step:
    p, was_own = plan.p, bool(before and before.own_queue)
    if p.here:
        return Step(f"Its Orders are kept on this computer, and not on GitHub. The first one is {p.name}#1", not was_own)
    if p.own_queue:
        return Step(f"Orders are filed as issues in {p.repo} itself", not was_own, f"Undo: `sia project queue {p.name} sia`")
    if desks.orders_of(k, p).here:
        return Step("Its Orders are kept on this computer. Only its branches and pull requests go to GitHub", was_own,
                    f"Undo: `sia project queue {p.name} own`")
    return Step(f"Orders are filed in SIA's queue and pointed there with the label {projects.LABEL_PREFIX}{p.name}", was_own,
                f"Undo: `sia project queue {p.name} own`")


def _line_step(k, plan: Plan) -> Step:
    was, now = (plan.old_entry or {}).get("line"), plan.entry.get("line")
    if now:
        return Step(f"Its Orders use Line {now}", now != was,
                    f"Undo: `sia project line {plan.p.name}" + (f" {was}`" if was else "`"))
    default = projects.line_of(k, None)
    return Step(f"Its Orders use the home's default Line {default}" if default else
                "Its Orders use the Line that comes with SIA: one station builds a change, and another reviews it" +
                (", and then your test command decides" if plan.p.has_tests else ""))


def _seats(k, raw: dict, candidate: dict, plan: Plan, want: int | None) -> Step:
    """--seats N: exactly N of agent.slots are the project's own, taken from the common pool's last ones (one stays
    SIA's) or handed back from its own last ones."""
    name, slots = plan.p.name, (raw.get("agent") or {}).get("slots")
    mine = [i for i, s in enumerate(slots) if isinstance(s, dict) and s.get("agency") == name] \
        if isinstance(slots, list) else []
    pool_text = "It shares SIA's seats with everything else (a seat does one Run at a time)"
    own_text = "SIA keeps {} of its seats only for it (a seat does one Run at a time)"
    if want is not None and want < 0:
        raise Refused("The number of seats must be 0 or more")
    if want is None or want == len(mine):
        return Step(own_text.format(len(mine)) if mine else pool_text)
    if not isinstance(slots, list) or not all(isinstance(s, dict) for s in slots):
        raise Refused("agent in the Kernel config is not written by slots (agent.slots), so there are no seats to give")
    new = [dict(s) for s in slots]
    pool = [i for i, s in enumerate(new) if s.get("agency", desks.SIA) == desks.SIA]
    need = want - len(mine)
    if need > len(pool) - 1:
        raise Refused(f"The common pool has {len(pool)} seats now. At least one stays for SIA, so {need} cannot be given")
    for i in pool[len(pool) - need:] if need > 0 else ():
        new[i]["agency"] = name
    for i in mine[want:]:
        del new[i]["agency"]
    _check_whole(k, {**candidate, "agent": {**raw["agent"], "slots": new}})
    plan.old_slots, plan.slots = slots, new
    return Step(own_text.format(want) if want else pool_text, True, f"Undo: connect it again with {len(mine)} seats only for it")


def _folder_step(k, plan: Plan, seed: Path | None, named: str | None) -> list[Step]:
    """The person's own folder of the project (projects.folder_of): the one named, else the directory connected."""
    was = projects.folder_of(plan.entry)
    now = Path(named).resolve() if named is not None else seed or (Path(was) if was and os.path.isdir(was) else None)
    if now is None:
        return []
    if named is not None and (why := project_tree.not_a_checkout(k, plan.p, named)):
        raise Refused(why)
    plan.entry["folder"] = str(now)
    plan.spare.append(Step(f"SIA remembers {now} as your own folder of it" + (
        ", so that its page lists your git worktrees" if not seed else "" if plan.p.saves else ", and takes your newer commits from there"), str(now) != was,
                           f"Undo: `sia project folder {plan.p.name}" + (f" {shlex.quote(was)}`" if was else "`")))
    return plan.spare[-1:]


def _saves_step(plan: Plan) -> list[Step]:
    """Whether SIA makes the commits in the person's folder (Project.saves), where that is on, or ends, or they connect the folder for the first time."""
    name, before = plan.p.name, plan.old_entry and plan.old_entry.get("saves", False)
    if plan.seed is None or before is False and not plan.p.saves:
        return []
    plan.spare.append(Step(projects.SAVES, not before, f"Undo: `sia project saves {name} no`") if plan.p.saves else
                      Step(projects.NOT_SAVED, True, f"Undo: `sia project saves {name} yes`") if before else
                      Step("SIA works from what you commit, and makes no commits for you", typed=f"To have it make them: `sia project saves {name} yes`"))
    return plan.spare[-1:]


def _check_whole(k, raw: dict) -> None:
    """The dispatcher would take the Kernel config `raw` (config.check), else Refused."""
    try:
        config.check(k.config.real, lambda _: raw)
    except ConfigError as e:
        raise Refused(refusal_reason(e).rstrip("。.")) from None


def _label(k, plan: Plan) -> Step:
    label = f"{projects.LABEL_PREFIX}{plan.p.name}"
    try:
        have = label in desks.sia(k).gh.labels()
    except ConfigError as e:
        raise Refused(f"Cannot see which labels SIA's repo has ({brief(str(e), 200)})") from None
    plan.label = "" if have else label
    return Step(f"SIA's repo has the label {label} (add it when you file an Order, and the Order belongs to {plan.p.name})", not have,
                "Undo: by hand, delete it on the repo's labels page")


def how_to_file(k, raw: dict, p: project_tree.Project) -> str:
    """What a person types or does to give SIA an Order for the project p."""
    if desks.orders_of(k, p).here:
        return f"`sia order add --project {p.name} --title \"<title>\" --body-file <body.md>`, then `sia approve <the number it gives>`"
    if p.own_queue:
        return f"open an issue in {p.repo}{', which everyone can read' if p.public else ''}, then `sia approve {p.name}#<number>`"
    sia_repo = (raw.get("github") or {}).get("repo")
    return (f"open an issue in {sia_repo}" if sia_repo else "open an issue in SIA's repo") \
        + f" with the label {projects.LABEL_PREFIX}{p.name}, then `sia approve <number>`"


def _first_order(k, raw: dict, p: project_tree.Project, line: str | None, new_package: bool) -> list[str]:
    merges = p.here or raw.get("merge_projects", True)
    return ["The first Order:",
            *([f"- See first whether the check command passes: `sia project try {p.name}` runs it once, and uses none of your plan."]
              if p.has_tests else []),
            f"- How to file it: {how_to_file(k, raw, p)}.",
            "- One Order does one thing (one page or one feature). The body says: which thing, and where it is in the "
            "source; the absolute paths and commit ids of reference material; "
            "acceptance items, one visible result each; what not to do. Every station works from the body that you approved, and from nothing said elsewhere.",
            (f"- The Kernel runs the check command `{p.check_text}` in the sandbox, and {'merges' if merges else 'opens a pull request for you to merge'}"
             f" into {p.branch} of {p.repo} only when the exit code is 0"
             if p.has_tests else f"- {p.name} has no tests yet, so a change that passes Review "
             f"{'is merged' if merges else 'comes as a pull request for you to merge'} into {p.branch} of {p.repo} untested")
            + (f"; this Order uses Line {line}." if line else "."),
            *(["- Whether the Line package is written right is checked only when a Run starts and reads it. To check it before the first Order, "
               "run the loading code once as section 7 of docs/build-your-own-line.md says."] if new_package else [])]


# ====================================================================== do

def _apply(k, plan: Plan) -> None:
    """The changes. Nothing shared moves unless the onboard goes through: under the config's lock, once it is clear
    nobody changed the config meanwhile, the project's repo is seeded and the Line installed, then the config is
    written; a Line installed for a config that could not be written is put back on the copy it was on.
    A label in SIA's repo, which SIA can't take back, comes last."""
    p, finished, written, installed = plan.p, False, False, None
    try:
        with k.config.rewrite() as raw:
            now = (raw.get("projects") or {}).get(p.name)
            if now != plan.old_entry or (plan.slots is not None and raw["agent"].get("slots") != plan.old_slots):
                raise config.Unchanged("Someone else changed the Kernel config in the meantime")
            raw["projects"] = {**(raw.get("projects") or {}), p.name: plan.entry}
            if plan.slots is not None:
                raw["agent"]["slots"] = plan.slots
            if problem := projects.registry(raw)[1]:
                raise config.Unchanged(problem)
            if plan.met is not None:
                own_folder.take(k, p, plan.met)
            if plan.package is not None:
                line = plan.entry["line"]
                was = line_packages.line_current(k, line)
                ok, text = line_packages.install_line(k, str(plan.package))
                if not ok:
                    raise config.Unchanged(text)
                installed = (line, was)
        written = True
        if (plan.old_entry or {}).get("check") != plan.entry["check"]:
            projects.tests_found(k, p, None)
        if plan.label:
            desks.sia(k).gh.create_label(plan.label)
        finished = True
    except Exception:
        if installed and not written:
            line_packages.line_restore(k, *installed)
        raise
    finally:
        k.record.event("project_onboarded", None, project=p.name, repo=p.repo, finished=finished,
                       steps=[s.text for s in plan.steps if s.change])


def catch_up(k, name: str, folder: str) -> list[Step]:
    """Has SIA's copy of a connected project go where the person's folder is, as connecting it again does. What it did, and
    what the person has to know. Refused when it cannot."""
    plan = look(k, folder, name)
    plan.entry, plan.steps = plan.old_entry, plan.copy  # what else connecting it again would change waits until they do that
    if plan.met is not None:
        code, report = connect(k, plan)
        if code != EXIT_OK:
            raise Refused(report)
    return [s for s in plan.copy if s.change or s.note]


def told(s: Step, dry_run: bool) -> str:
    """One step of the plan as a person reads it."""
    mark = ("Will do: " if dry_run else "Done: ") if s.change else "Note: " if s.note else "Already: "
    return f"- {mark}{s.text}" + "".join(f". {more}" for more in (s.change and s.undo, s.typed) if more)


def _report(plan: Plan, dry_run: bool) -> str:
    p = plan.p
    out = [f"Project {p.name} (branch {p.branch} of {p.repo})" + (", a look only, no change (--dry-run):" if dry_run else ":")]
    out += [told(s, dry_run) for s in plan.steps]
    if not plan.changes:
        out.append(f"Nothing changed: {p.name} is connected already.")
    elif dry_run:
        out.append("Nothing changed (--dry-run). Run it again without --dry-run to do the steps above.")
    return "\n".join(out + [""] + plan.first_order)
