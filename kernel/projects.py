"""Runs for outside projects (protected Kernel, ADR-0025): an Order points to a registered project, the work copy is a
copy of that project, the check runs the registered command, and after review the Kernel pushes a branch, opens a PR
and merges it into the project's repo. It does not touch SIA's own versions and does no self-change check.

- Register: the Kernel config's "projects": {"<name>": {"repo": "owner/repo", "branch": "main", "check": ["npm",
"test"]}},
  written only by the decision maker with `sia project add`. With no projects written, nothing changes.
- Point: an Order has the label project:<name>. Approval locks it (the lock in items.json records project; a SIA
self-change records null),
  and a later label change does not change where it belongs. A lock without this key (older than this feature) is
  always a SIA self-change.
- Truth: the project repo's target branch on GitHub. The Kernel keeps a bare repo in its own storage (only a fetched
cache).
- Credentials: only the Kernel pushes, opens PRs and merges (with its existing GitHub login). Where instances can read
the GitHub login (the keychain is open),
  a project Run refuses to start.
- Touch again after a hand-back and it is refused: a change to .github/, a symbolic link whose target holds .. or
starts with /, a submodule.
- The same project in parallel: each Run records the commit at its start (base_commit). The merge takes this project's
lock; if the branch moved, it
  merges three-way in the mirror with git merge-tree (keeping modes and symbolic links). No merge, or a merged tree
  that fails the shape check or the check, goes back to the implementer.
- The Kernel's git never reads the global or system config and never runs filters or hooks. It turns trees into
directories and directories into trees itself
  (not git archive, not affected by .gitattributes), so the tree checked is the tree pushed.
- No project problem affects the dispatch loop or SIA's own Runs: the dispatch loop only looks up the registry.
Fetching the repo and checking out happen in this Run's
  own supervisor process, and an error ends it as a pause (network) or a refusal (anything else).
"""

from __future__ import annotations

import contextlib
import json
import re
import shlex
from dataclasses import replace
from pathlib import Path

from kernel import config, desks, line_packages, login_check, project_queues, project_tree, runs, sandbox_run
from kernel.limits import ConfigError
from kernel.records import brief


KIND = "project"
LABEL_PREFIX = "project:"
BRANCH_PREFIX = "sia/"
# A GitHub owner: letters, digits and hyphens, not starting with a hyphen. A repo name: letters, digits and . _ -, not
# starting with - or .
REPO_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9-]{0,38}/[A-Za-z0-9_][A-Za-z0-9._-]{0,99}")
BRANCH_PART_RE = re.compile(r"[A-Za-z0-9_][A-Za-z0-9._-]{0,99}")
MAX_CHECK_ARGS = 20
MAX_CHECK_ARG = 500
MAX_GOAL = 4000


# ====================================================================== the registry

def _branch_ok(b) -> bool:
    """Each part is a plain name starting with a letter or digit, not ending with .lock or ., without ..; not HEAD;
    not under sia/ (in any case)."""
    if not isinstance(b, str) or len(b) > 200 or b == "HEAD" or b.lower().startswith(BRANCH_PREFIX):
        return False
    parts = b.split("/")
    return all(BRANCH_PART_RE.fullmatch(x) and not x.endswith((".lock", ".")) and ".." not in x for x in parts)


def repo_of(typed: str) -> str:
    """The owner/repo that a person means, written so or as the repository's address on GitHub; "" for neither."""
    address = project_tree.GITHUB_URL.fullmatch(typed)
    name = address[1] if address else typed.removesuffix(".git")
    return name if REPO_RE.fullmatch(name) else ""


def _check_ok(c) -> bool:
    return (isinstance(c, list) and 0 < len(c) <= MAX_CHECK_ARGS
            and all(isinstance(x, str) and x and len(x) <= MAX_CHECK_ARG and "\0" not in x for x in c))


QUOTED = re.compile(r"""\\.|'[^']*'|"(?:\\.|[^"\\])*\"""", re.S)  # what a shell takes as it is
SHELL = re.compile(r"&&|\|\||[;|&<>()$`*\n]|(?<!\S)~")


def test_command(k, typed: str, folder: Path | None = None) -> list[str]:
    """The words of a project's test command as a person typed it; ValueError, with what to do, for one that cannot run. No
    shell runs it: `cd web && npm test` would start /usr/bin/cd, which ends with 0 and so passes every change.
    folder: the project, where a script of its own is looked for; None for a repository on GitHub, whose files are not here."""
    words = shlex.split(typed)
    if not words:
        raise ValueError("SIA needs a command that says whether a change is good.")
    if found := SHELL.search(QUOTED.sub("", typed.strip())):
        sign = "a second line" if found[0] == "\n" else found[0]
        raise ValueError(f"No shell runs it, so {sign} would not work. Put the steps in a script and name the script.")
    if words[0] == "cd":  # macOS has it as a program too
        raise ValueError("cd by itself tests nothing. Put the steps in a script and name the script.")
    if re.match(r"\w+=", words[0]):
        raise ValueError(f"No shell runs it, so write it as: env {typed}")
    if not _check_ok(words):
        raise ValueError(f"It can have at most {MAX_CHECK_ARGS} words, none of them empty or longer than {MAX_CHECK_ARG} letters. "
                         "Put the steps in a script and name the script.")
    unseen = "/" in words[0] and (folder is None or words[0].startswith("../line/"))  # that is there only while the command runs
    if not unseen and not sandbox_run.has(k, words[0], folder):
        raise ValueError(f"The sandbox finds no program {words[0]}. It has the system's programs, Homebrew's on macOS, and "
                         "the scripts in your project.")
    return words


def name_problem(name) -> str:
    """Why this cannot be a project's name; "" when it can."""
    if not isinstance(name, str) or not line_packages.NAME_RE.fullmatch(name):
        return f"The project name {brief(repr(name), 40)} is not valid (lowercase letters, digits and hyphens, at most 40 characters)"
    return "A project cannot be called sia (that name is SIA's own)" if name == "sia" else ""


def registry(raw: dict) -> tuple[dict[str, project_tree.Project], str]:
    """(The registered projects, the reason when the config is written wrong.) No projects written gives ({}, "").
    When it is wrong, none of it is used and no project Order is dispatched."""
    projects = raw.get("projects") if isinstance(raw, dict) else None
    if projects is None:
        return {}, ""
    if not isinstance(projects, dict):
        return {}, "projects in the Kernel config must be written as {\"name\": {...}}"
    out = {}
    for name, p in projects.items():
        if why := name_problem(name):
            return {}, why
        if not isinstance(p, dict) or not isinstance(p.get("repo"), str) or not REPO_RE.fullmatch(p["repo"]):
            return {}, f"Project {name}'s repo must be written as \"owner/repo\""
        branch = p.get("branch", "main")
        if isinstance(branch, str) and branch.lower().startswith(BRANCH_PREFIX):
            return {}, f"Project {name}'s branch is not valid (it cannot start with {BRANCH_PREFIX}, which is SIA's delivery branch)"
        if not _branch_ok(branch):
            return {}, (f"Project {name}'s branch {brief(repr(branch), 60)} is not a usable branch name (each part starts with a letter, digit or underscore; "
                        "it cannot be HEAD, cannot end with . or .lock, and cannot hold ..)")
        if not _check_ok(p.get("check")):
            return {}, f"Project {name}'s check must be the command's argument list, for example [\"npm\", \"test\"]"
        if p.get("queue", "sia") not in ("sia", "own"):
            return {}, f"Project {name}'s queue may be only \"own\" or \"sia\""
        if not isinstance(p.get("goal", ""), str) or len(p.get("goal", "")) > MAX_GOAL:
            return {}, f"Project {name}'s goal must be a text of at most {MAX_GOAL} characters"
        if "public" in p and not (isinstance(p["public"], str) and REPO_RE.fullmatch(p["public"])):
            return {}, (f"Project {name}'s public must name the repository in which everyone may read what SIA writes, as "
                        f"\"public\": \"{p['repo']}\"; leave it out when nobody else may")
        if p.get("line") is not None and not (isinstance(p["line"], str) and line_packages.NAME_RE.fullmatch(p["line"])):
            return {}, f"Project {name}'s line must be a Line's name (lowercase letters, digits and hyphens)"
        same = next((q for q in out.values() if (q.repo.lower(), q.branch) == (p["repo"].lower(), branch)), None)
        if same:
            return {}, f"Projects {name} and {same.name} are the same branch of the same repo ({branch} of {p['repo']}); only one name may be registered"
        out[name] = project_tree.Project(name, p["repo"], branch, tuple(p["check"]), p.get("queue") == "own",
                            p.get("goal", "").strip(), p.get("line"), everyone_reads(p, p["repo"]))
    return out, ""


def registered(k) -> dict[str, project_tree.Project]:
    """The registered projects. Whether everyone may read what SIA writes in one (public) is settled here for every caller (word)."""
    return {name: replace(p, public=word(k, name, p.repo)) if p.public else p for name, p in registry(k.config.raw())[0].items()}


def word(k, name: str, repo: str) -> bool | None:
    """Whether the person said that everyone may read what SIA writes in this repository of this project: by the real file
    (config.Config.still) and by the config in force. None while nobody can tell: that file cannot be read, or its list of projects
    is wrong (wrong_list). An entry of the project without the word is a no all the same."""
    def said(raw: dict) -> bool | None:
        entry = _entry(raw, name)
        return None if registry(raw)[1] and (entry is None or "public" in entry) else everyone_reads(entry, repo)
    return k.config.still(said) and said(k.config.raw())


def wrong_list(k) -> str:
    """What is wrong with the list of projects in the real file; "" when nothing is, or that file cannot be read."""
    wrong = k.config.still(lambda raw: registry(raw)[1])
    return written_wrong(wrong) if wrong else ""


def written_wrong(why: str) -> str:
    """How a refusal says that the list of projects cannot be used. why: the second of what registry gives."""
    return f"projects in the Kernel config is written wrong ({why})"


def _entry(raw: dict, name: str) -> dict | None:
    """What a config, right or wrong in its other parts, has at this project."""
    entries = raw.get("projects")
    entry = entries.get(name) if isinstance(entries, dict) else None
    return entry if isinstance(entry, dict) else None


def everyone_reads(entry, repo: str) -> bool:
    """Whether a registration (the config's own form of it) is of this repository and holds the person's word for it: its "public"
    names the repository too, so the word goes to no other one that takes this one's place there."""
    return isinstance(entry, dict) and all(str(entry.get(key)).lower() == repo.lower() for key in ("repo", "public"))


def label_of(labels) -> str | None:
    """The project name an Order's label points to; None with no project: label."""
    for lab in labels or ():
        if isinstance(lab, str) and lab.startswith(LABEL_PREFIX):
            return lab[len(LABEL_PREFIX):]
    return None


def target_of(item: dict | None) -> str | None:
    """Which project this Order belongs to: only what the lock recorded (order_queue.take_next puts it in
    item["project"]). Without it, a SIA self-change; the label now is not read."""
    return (item or {}).get("project")


def not_dispatchable(k, item: dict) -> str:
    """Why an Order that points to a project cannot be dispatched now (project not registered, config written wrong,
    Line not installed). An empty string when it can, or when it is not a project Order."""
    name = target_of(item)
    if name is None:
        return ""
    reg, problem = registry(k.config.raw())
    if problem:
        return f"{written_wrong(problem)}, so no project Order is dispatched"
    if name not in reg:
        return f"The project it points to, {brief(name, 40)}, is not registered (register it with `sia project add`)"
    return line_problem(k, name)


def line_of(k, project: str | None):
    """Which Line the Runs of `project` run on: the one its registration names, else the home's "line", the default
    for projects that name none (project None asks for that default). None: SIA's built-in default Line.
    The home's "line" is returned as written; line_problem checks it. Every read of a Line choice goes through here."""
    raw = k.config.raw()
    p = registry(raw)[0].get(project)
    return p.line if p and p.line else raw.get("line")


def line_problem(k, project: str | None = None) -> str:
    """Why the Line the Runs of `project` would run on can't be used now; "" when it can, or when none is named.
    project None: the home's default Line."""
    name = line_of(k, project)
    if name is None:
        return ""
    reg = registered(k)
    if project in reg and reg[project].line:  # the registry already checked how its name is written
        where, whose = f"Project {project}'s", f"{project}'s Orders are not dispatched"
    else:
        where = "The Kernel config's"
        whose = "Orders of projects with no Line of their own are not dispatched" if any(p.line for p in reg.values()) else "no project Order is dispatched"
        if not isinstance(name, str) or not line_packages.NAME_RE.fullmatch(name):
            return f"line in the Kernel config must be a Line's name (lowercase letters, digits and hyphens); {whose}"
    if line_packages.line_current(k, name) is None:
        return f"{where} Line {name} is not installed yet (`sia line install <directory>`); {whose}"
    return ""


def line_users(k) -> dict[str, list[str]]:
    """{Line name: the registered projects whose Runs run on it}, in name order."""
    out: dict[str, list[str]] = {}
    for name in sorted(registered(k)):
        if (line := line_of(k, name)) is not None:
            out.setdefault(line, []).append(name)
    return out


def lines_text(k) -> str:
    """`sia line list`."""
    out, users = [], line_users(k)
    own = any(p.line for p in registered(k).values())
    for name in line_packages.installed(k):
        n, default = line_packages.line_current(k, name), line_of(k, None) == name
        home = line_packages.lines(k) / name
        meta = json.loads((home / str(n) / "meta.json").read_text()) if n else {}
        used = ("; project Orders use it" if default and not own else
                f"; used by {', '.join(users[name])}" if name in users else "")
        out.append(f"- {name}: copy {n} (fingerprint {meta.get('digest', '')[:12]}, installed {meta.get('at', '')}; "
                   f"copies in all: {len(line_packages.line_numbers(home))})" + used
                   + ("; projects with no Line of their own use it by default" if default and own else ""))
    return "\n".join(["Installed Lines:", *out]) if out else "No Line is installed yet (`sia line install <directory>`)."


def add(k, name: str, repo: str, check: str, branch: str | None = None) -> tuple[bool, str]:
    """The decision maker's `sia project add`: written into the Kernel config."""
    repo = repo_of(repo) or repo
    try:
        argv = test_command(k, check)
    except (ValueError, ConfigError) as e:
        return False, f"Not registered: the check command cannot run. {str(e).rstrip('.')}."
    if (k.config.raw().get("github") or {}).get("kind") == "local" and not repo.startswith("local/"):
        return False, (f"Not registered: this SIA keeps its Orders on this computer, and takes a project from a folder here. Write "
                       f"`sia project onboard <your folder of {brief(repo, 80)}>`.")
    if not branch:
        branch = "main"
        if name not in registered(k) and (new := registry({"projects": {name: {"repo": repo, "check": argv}}})[0]):
            with contextlib.suppress(ConfigError, OSError):  # when it cannot be asked, _branch_hint says so
                branch = project_tree.default_branch(k, new[name])
    try:
        with k.config.rewrite() as raw:
            projects = dict(raw.get("projects") or {}) if isinstance(raw.get("projects"), dict) else {}
            before = projects.get(name) if isinstance(projects.get(name), dict) else {}
            stay = ("queue", "goal", "line", *(["folder", "public"] if str(before.get("repo")).lower() == repo.lower() else []))
            projects[name] = {"repo": repo, "branch": branch, "check": argv, **{key: before[key] for key in stay if key in before}}
            _, problem = registry({"projects": projects})
            if problem:
                raise config.Unchanged(problem)
            raw["projects"] = projects
    except config.Unchanged as e:
        return False, f"Not registered: {e}."
    k.record.event("project_registered", None, project=name, repo=repo, branch=branch, check=argv)
    hint = _branch_hint(k, project_tree.Project(name, repo, branch, tuple(argv)))
    return True, (f"Registered project {name}: branch {branch} of {repo}, check command `{shlex.join(argv)}`. "
                  f"Label an Order {LABEL_PREFIX}{name}, and once approved it goes to this project." + hint)


def goal_of(k, name: str) -> str:
    p = registered(k).get(name)
    return p.goal if p else ""


def set_goal(k, name: str, goal: str) -> tuple[bool, str]:
    """The decision maker's `sia project goal <name> "<goal>"`."""
    try:
        with k.config.rewrite() as raw:
            _registered_in(raw, name)
            raw["projects"][name]["goal"] = goal.strip()
            _, problem = registry(raw)
            if problem:
                raise config.Unchanged(problem)
    except config.Unchanged as e:
        return False, f"Nothing changed: {e}."
    k.record.event("project_goal_set", None, project=name, goal=goal.strip())
    return True, f"{name}'s goal is recorded. SIA goes by it when it gives its first opinion on this project's next Orders."


def set_queue(k, name: str, queue: str) -> tuple[bool, str]:
    """The decision maker's `sia project queue <name> own|sia`: which repo this project's Orders are filed in
    (ADR-0027)."""
    reg, problem = registry(k.config.raw())
    if problem or name not in reg:
        return False, f"Nothing changed: {problem or f'project {name} is not registered (run `sia project add` first)'}."
    p = reg[name]
    if queue == "own" and (why := own_queue_problem(k, p)):
        return False, f"Nothing changed: {why}"
    try:
        with k.config.rewrite() as raw:
            _registered_in(raw, name)
            raw["projects"][name]["queue"] = queue
    except config.Unchanged as e:
        return False, f"Nothing changed: {e}."
    k.record.event("project_queue_set", None, project=name, queue=queue)
    return True, (f"{name}'s Orders are now filed in {p.repo}. Approve with `sia approve {name}#<number>`." if queue == "own" else
                  f"{name}'s Orders are now filed in SIA's repo, with the label {LABEL_PREFIX}{name}. "
                  f"Orders in {p.repo} are no longer dispatched; their approval records stay.")


# What everyone can read of SIA's work in a public repository, for the person who is about to allow it: a consent, so all of it.
WHAT_IT_WRITES = ("its commits and pull requests, with the Order's title, what changed and why, your check command, the programs that "
                  "did the work and the name of the repository with your Orders; on issues there, the Orders that SIA writes or "
                  "changes, its questions, your answers and its reasons")
NOBODY_READS = "this SIA has no GitHub, so nobody else reads what it writes in a project"


def set_public(k, name: str, public: bool) -> tuple[bool, str]:
    """The decision maker's `sia project public <name> yes|no`: whether everyone may read what SIA writes in this project's
    repository (desks.may_write). A no is taken whatever else is wrong in the config, as long as this project's entry is there."""
    try:
        with k.config.rewrite() as raw:
            entry = _entry(raw, name)
            if public or entry is None:
                _registered_in(raw, name)
            if public and (raw.get("github") or {}).get("kind") == "local":
                raise config.Unchanged(NOBODY_READS)
            repo, was = entry.get("repo"), entry.pop("public", None)
            if public:
                entry["public"] = repo
    except config.Unchanged as e:
        return False, f"Nothing changed: {e}."
    k.record.event("project_public_set", None, project=name, repo=repo, public=public)
    if not public:
        return True, (f"SIA writes in {name}'s repository only while it is private" + (" again. What it wrote there already stays." if was else ", as before."))
    return True, "\n".join([f"Everyone may read what SIA writes in {repo}: {WHAT_IT_WRITES}. To take that back: `sia project public {name} no`.",
                            *([why] if (why := stands_still(k)) else [])])


def stands_still(k) -> str:
    """What the person has to do before any Run starts next to a repository that they said may be public; "" for nothing
    (desks.keychain_exposed)."""
    if not k.keychain:
        return ""
    return ("SIA starts no Run while its agents can read this computer's keychain, and with it your whole GitHub login (ADR-0010). "
            + login_check.keychain_fix(k)).rstrip()


def set_line(k, name: str, line: str | None) -> tuple[bool, str]:
    """The decision maker's `sia project line <name> [<Line>]`: which installed Line this project's later Runs use.
    Without a Line it follows the home's default.
    Runs going on keep the copy fixed at their start."""
    if line is not None and not (line_packages.NAME_RE.fullmatch(line) and line_packages.line_current(k, line) is not None):
        return False, (f"Nothing changed: no Line named {brief(line, 40)} was ever installed "
                       "(first `sia line install <directory>`; `sia line list` shows what is installed).")
    try:
        with k.config.rewrite() as raw:
            _registered_in(raw, name)
            if line is None:
                raw["projects"][name].pop("line", None)
            else:
                raw["projects"][name]["line"] = line
    except config.Unchanged as e:
        return False, f"Nothing changed: {e}."
    k.record.event("project_line_set", None, project=name, line=line)
    if line is not None:
        return True, (f"{name}'s later Runs use Line {line} (now copy {line_packages.line_current(k, line)}). "
                      "Runs going on keep the copy from their start.")
    default = line_of(k, name)
    return True, (f"{name} no longer names its own Line. Its later Runs use the home's default"
                  + (f" Line {default}. " if default else " Line that comes with SIA. ") + "Runs going on keep the copy from their start.")


def folder_of(entry: dict) -> str | None:
    """Where the person's own checkout of a project is on this machine, as its registration `entry` says. SIA's page reads
    it there to list the git worktrees they made. The Kernel works on its own copy and never in that folder, so registry()
    leaves it out: no Project has it, and a wrong one stops nothing."""
    folder = entry.get("folder")
    return folder if isinstance(folder, str) else None


def set_folder(k, name: str, folder: str | None) -> tuple[bool, str]:
    """The decision maker's `sia project folder <name> [<folder>]`: which folder is their own checkout of this project.
    Without a folder SIA forgets it."""
    path, reg = None if folder is None else Path(folder).resolve(), registered(k)
    try:
        if folder is not None and name in reg and (why := project_tree.not_a_checkout(k, reg[name], folder)):
            return False, f"Nothing changed: {why}."
        with k.config.rewrite() as raw:
            _registered_in(raw, name)
            was = folder_of(raw["projects"][name])
            if path:
                raw["projects"][name]["folder"] = str(path)
            else:
                raw["projects"][name].pop("folder", None)
    except (config.Unchanged, ConfigError) as e:
        return False, f"Nothing changed: {str(e).rstrip('.')}."
    k.record.event("project_folder_set", None, project=name, folder=str(path) if path else None)
    if path:
        return True, f"SIA knows {path} as your own folder of {name}, so that its page lists your git worktrees. Nothing else uses it."
    return True, (f"SIA forgot your own folder of {name}, {was}. The folder itself stays as it is." if was else
                  f"SIA knows no folder of yours for {name}. To name one: `sia project folder {name} <your folder>`.")


def remove(k, name: str) -> tuple[bool, str]:
    """The decision maker's `sia project remove <name>`: SIA works on this project no more. Only its registration goes, and
    the seats it had alone go back. So connecting it again goes on from there."""
    reg, problem = registry(k.config.raw())
    if not problem and name not in reg:
        return False, f"SIA has no project named {brief(name, 40)}." + (f" It has {', '.join(sorted(reg))}." if reg else "")
    if not problem and (left := _unfinished(k, name)):
        return False, (f"Nothing changed: SIA is not finished with {name}: {', '.join(left)}. Wait for it, or take each Order back "
                       "with `sia order drop <Order>`, then write this again.")
    try:
        with k.config.rewrite() as raw:
            _registered_in(raw, name)
            del raw["projects"][name]
            slots = (raw.get("agent") or {}).get("slots")
            for slot in slots if isinstance(slots, list) else ():
                if isinstance(slot, dict) and slot.get("agency") == name:
                    del slot["agency"]
    except config.Unchanged as e:
        return False, f"Nothing changed: {e}."
    k.record.event("project_removed", None, project=name)
    return True, (f"SIA works on {name} no more. Nothing was deleted: SIA's copy of it, its Orders and what its Runs made stay, and "
                  "connecting it again goes on from there.")


def own_queue_problem(k, p: project_tree.Project) -> str:
    """Why p's Orders can't be filed in p's own repo now (ADR-0027); "" when they can."""
    try:
        seen = project_tree.channel(k, p).visibility()
    except (ConfigError, ValueError) as e:
        return f"Cannot tell whether {p.repo} is a private repo and has issues turned on ({brief(str(e), 200)})."
    if not (seen["private"] or p.public):
        return (f"{p.repo} is a public repo. The Kernel writes reasons and your answers on its Orders, and in a public repo that is publishing"
                + desks.the_word(p) + ".")
    if not seen["issues"]:
        return f"{p.repo} has issues turned off. Turn them on first in the repo's settings on GitHub."
    left = _still_in_sia(k, p.name)
    if left:
        return (f"SIA's repo still has unfinished work for {p.name}: {', '.join(left)}. If both stay, the same work is done twice.\n"
                "Going on or paused: wait for it to finish, or abandon it with `sia abandon <number>`. "
                "Approved but not started: close it in SIA's repo on GitHub, "
                f"and after this change copy it to {p.repo} and approve it there. When all are settled, make this change again.")
    return ""


def _registered_in(raw: dict, name: str) -> None:
    """Inside `k.config.rewrite()`: the registry as it is now must be sound and hold `name`, else config.Unchanged."""
    reg, problem = registry(raw)
    if problem or name not in reg:
        raise config.Unchanged(problem or f"project {name} is not registered (run `sia project add` first)")


def _unfinished(k, name: str) -> list[str]:
    """This project's Runs that have not ended, and its approved Orders still open, in SIA's repo and in its own."""
    doing = _doing(k, name)
    return [*map(_run_said, doing),
            *(x for desk in (desks.sia(k), *(d for d in desks.own_queues(k) if d.name == name)) for x in _to_do(desk, name, doing))]


def _still_in_sia(k, name: str) -> list[str]:
    """The same, of what is in SIA's repo."""
    doing = [a for a in _doing(k, name) if not a.get("order")]
    return [*map(_run_said, doing), *_to_do(desks.sia(k), name, doing)]


def _doing(k, name: str) -> list[dict]:
    return [a for a in k.runs.all() if a.get("kind") == KIND and a["project"]["name"] == name and runs.unfinished(a)]


def _run_said(a: dict) -> str:
    return f"Run {a['number']} ({desks.show(a)})"


def _to_do(desk: desks.Desk, name: str, doing: list[dict]) -> list[str]:
    """This project's approved Orders on this desk that none of these Runs works on and that are open, or whose state cannot
    be read."""
    busy, out = desks.on(desk, doing), []
    for n, rec in sorted((int(x), r) for x, r in desk.items.load().items()):
        if n in busy or not rec.get("approved") or (desk.is_sia and (rec.get("lock") or {}).get("project") != name):
            continue
        try:
            issue = desk.gh.get_issue(n)
            closed = issue is None or issue["state"] != "open"
        except ConfigError:
            closed = False
        if not closed:
            out.append(f"approved {desk.show(n)}")
    return out


def _branch_hint(k, p: project_tree.Project) -> str:
    """On register, check that the branch exists: only a hint, never a refusal."""
    try:
        refs = project_tree.project_refs(k, p, project_tree.channel(k, p))
    except (ConfigError, OSError) as e:
        return f"\nHint: could not reach the project repo, so the branch was not checked ({brief(str(e), 200)})."
    problem = project_tree.missing_branch(p, refs)
    if problem:
        return f"\nHint: {problem}. Then nothing starts; if the branch name is wrong, register again with --branch."
    return "" if refs else "\nHint: the project repo is empty now. The Kernel creates this branch when the first Order is done."


def list_text(k) -> str:
    raw = k.config.raw()
    reg, problem = registry(raw)
    if problem:
        return f"projects in the Kernel config is written wrong: {problem}. No project Order is dispatched."
    if not reg:
        return "No outside project is registered yet (`sia project add <name> <owner/repo> --check \"<command>\"`)."
    return "Registered outside projects:\n" + "\n".join(
        f"- {p.name}: branch {p.branch} of {p.repo}, check command `{p.check_text}`, Order label {LABEL_PREFIX}{p.name}; goal: "
        + (brief(p.goal, 200) or "not written yet (`sia project goal`)") + _line_said(k, p)
        + ("; everyone may read what SIA writes there" if p.public else "")
        + "; your own folder: " + (folder_of(raw["projects"][p.name]) or "not known (`sia project folder`)") + _local_repo(k, p)
        for p in reg.values())


def _line_said(k, p: project_tree.Project) -> str:
    line = line_of(k, p.name)
    return "" if line is None else f"; Line {line}" + ("" if p.line else " (the home's default)")


def _local_repo(k, p: project_tree.Project) -> str:
    """Without GitHub, the project's repo is a bare repo on this machine: tell the decision maker where it is, to push
    to and fetch from."""
    if (k.config.raw().get("github") or {}).get("kind") != "local":
        return ""
    return f"; the repo is on this machine at {project_tree.channel(k, p).git_remote()[0]}"


def orphans(k) -> list[str]:
    """Approved Orders in the queue of a repository where no registered project has its queue now."""
    here = {d.items.file for d in desks.own_queues(k)}
    return [f"{f.parents[3].name}#{n} ({f.parents[1].name}/{f.parent.name})"
            for f in sorted((k.kernel_dir / "state" / "projects").glob("*/queue/*/*/" + desks.sia(k).items.file.name))
            if f not in here for n, rec in json.loads(f.read_text()).items() if rec.get("approved")]


def status_line(k) -> str:
    """One line in `sia status`: which projects are registered; approved Orders that point to unregistered projects
    are not dispatched. An empty string with no projects written and no such Order."""
    reg, problem = registry(k.config.raw())
    blocked = []
    for n, rec in sorted(desks.sia(k).items.load().items(), key=lambda kv: int(kv[0])):
        name = (rec.get("lock") or {}).get("project")
        if rec.get("approved") and name is not None and (problem or name not in reg):
            blocked.append(f"#{n} (points to {name})")
    lost = orphans(k)
    down = [x for d in desks.of_projects(k) if (x := project_queues.trouble_text(d))]
    down += [x + "." for x in (line_problem(k), *(line_problem(k, p.name) for p in reg.values() if p.line)) if x]
    if not reg and not problem and not blocked and not lost:
        return "\n".join(down)
    line = (f"projects in the Kernel config is written wrong: {problem}." if problem else
            "Outside projects: " + (", ".join(f"{p.name} ({p.repo})" for p in reg.values()) or "none registered") + ".")
    if blocked:
        line += (" Approved Orders that point to unregistered projects are not dispatched: " + ", ".join(blocked)
                 + " (dispatched by themselves after `sia project add`).")
    if lost:
        line += (" Approved, but that project's queue is no longer in that repo, so not dispatched: " + ", ".join(lost)
                 + " (dispatched by themselves after `sia project add` or `sia project queue <name> own` points them back).")
    return "\n".join([line, *down])
