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
import itertools
import json
import os
import re
import shlex
import time
from dataclasses import replace
from pathlib import Path

from kernel import (config, desks, egress, filelock, launcher, line_packages, login_check, project_queues, project_tree, runs,
                    sandbox_run)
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
# Where npm, Yarn, pip, Cargo, Go, RubyGems and Composer get packages. Go and Composer are sent on to hosts where everybody can
# keep files too (storage.googleapis.com, codeload.github.com): a person names those themselves (ADR-0047).
USUAL_PACKAGES = ("registry.npmjs.org", "registry.yarnpkg.com", "pypi.org", "files.pythonhosted.org", "index.crates.io",
                  "static.crates.io", "proxy.golang.org", "sum.golang.org", "rubygems.org", "index.rubygems.org",
                  "repo.packagist.org")


# ====================================================================== the registry

def _branch_ok(b) -> bool:
    """Each part is a plain name starting with a letter or digit, not ending with .lock or ., without ..; not HEAD;
    not under sia/ (in any case)."""
    if not isinstance(b, str) or len(b) > 200 or b == "HEAD" or b.lower().startswith(BRANCH_PREFIX):
        return False
    parts = b.split("/")
    return all(BRANCH_PART_RE.fullmatch(x) and not x.endswith((".lock", ".")) and ".." not in x for x in parts)


# The address of any page of a repository on GitHub, as a browser shows it.
PAGE = re.compile(r"(?:https?://)?(?:www\.)?github\.com/([^/\s]+/[^/\s?#]+?)(?:\.git)?(?:[/?#].*)?", re.I)


def repo_of(typed: str) -> str:
    """The owner/repo that a person means, written so or as the repository's address on GitHub; "" for neither."""
    address = project_tree.GITHUB_URL.fullmatch(typed) or PAGE.fullmatch(typed)
    name = address[1] if address else typed.removesuffix(".git")
    return name if REPO_RE.fullmatch(name) else ""


def _check_ok(c) -> bool:
    return (isinstance(c, list) and 0 < len(c) <= MAX_CHECK_ARGS
            and all(isinstance(x, str) and x and len(x) <= MAX_CHECK_ARG and "\0" not in x for x in c))


SHELL = re.compile(r"[&<>()`*?$\[{]|(?<!\S)[~#!]")  # these mean something only to a shell
SETS = re.compile(r"\w+=")
# Each runs what stands after its name. Alone it reads an empty input, and ends well.
RUNS_ANOTHER = re.compile(r"(sh|bash|dash|zsh|python|node|ruby|perl|php)[\d.]*")


def _steps(typed: str) -> list[list[str]]:
    """The commands that a line joins, each as its words, without a comment, the variables that it sets, or the env that sets them."""
    line = shlex.shlex(typed, posix=True, punctuation_chars="&()")
    line.whitespace_split, line.commenters = True, ""  # it would take a # inside a word for a comment too
    steps = [[]]
    for word in itertools.takewhile(lambda x: not x.startswith("#"), line):
        if set(word) <= set("&()"):
            steps.append([])
        elif steps[-1] or not (SETS.match(word) or Path(word).name == "env"):
            steps[-1].append(word)
    return [x for x in steps if x]


def _tests_nothing(words: list[str]) -> str:
    """Why a command that ends well says nothing about the project; "" when it can."""
    name = Path(words[0]).name
    if name == "cd":  # macOS has it as a program too
        return "cd by itself tests nothing. Write after it what tests the project, such as cd web && npm test."
    return f"{name} by itself tests nothing. Write after it what it should run." if len(words) == 1 and RUNS_ANOTHER.fullmatch(name) else ""


def test_command(k, typed: str, at: tuple[Path, str] | None = None) -> list[str]:
    """The words of a project's test command, which does what it would do in the person's terminal; ValueError, with what to do, for
    one that cannot run, or that passes every change. SIA starts it without a shell, so one that needs a shell gets it here.
    at: the repository and the commit where a script of the project is looked for; None when they are not here."""
    words, steps = shlex.split(typed), _steps(typed)
    if not steps:
        raise ValueError("SIA needs a command that says whether a change is good.")
    if sign := project_tree.hides_a_failure(typed.strip()):
        instead = "Write > and the file, and then 2>&1" if sign == "&>" else "Join the steps with &&, or put them in a script and name it"
        raise ValueError(f"With {sign}, a test that fails would not count. {instead}.")
    if all(why := [_tests_nothing(x) for x in steps]):
        raise ValueError(why[-1])
    program = steps[0][0]
    if SHELL.search(project_tree.unquoted(typed)) or SETS.match(words[0]):
        program, words = "sh", ["sh", "-c", typed.strip()]
    if not _check_ok(words):
        raise ValueError(f"It can have at most {MAX_CHECK_ARGS} words, none of them empty or longer than {MAX_CHECK_ARG} letters. "
                         "Put the steps in a script and name it.")
    if not program.startswith("-") and (why := _not_there(k, program, at)):  # an option of env
        raise ValueError(why)
    return words


PROGRAMS = ("It has the system's programs, Homebrew's on macOS, and the files that git holds of your project. A program in your home "
            "folder, in node_modules or in a virtual environment is not there.")


def _not_there(k, program: str, at: tuple[Path, str] | None) -> str:
    """Why a Run would not find this program of a test command, and what to do; "" when it would, or when nobody can tell here."""
    repo, commit = at or (None, "")
    if program.startswith("/") and repo and Path(program).is_relative_to(repo):
        return f"SIA tests its own copy of the project, so write it as ./{Path(program).relative_to(repo)}."
    if "/" not in program or program.startswith("/"):
        if sandbox_run.has(k, program):
            return ""
        if repo and "/" not in program and project_tree.mode_of(repo, commit, program) in project_tree.FILE_MODES:
            return f"For the script in your project write ./{program}."
        return f"The sandbox finds no program {program}. {PROGRAMS}"
    path = os.path.normpath(program)
    if repo is None or path.startswith("../line/"):  # that is there only while the command runs
        return ""
    if path.startswith(".."):
        return f"{program} is outside your project, and SIA sees only what is in it."
    how = project_tree.mode_of(repo, commit, path)
    if how == "100644":
        return f"{program} is not executable. Write sh {program}, or run chmod +x {program} and commit that."
    if how in project_tree.FILE_MODES:
        return ""
    if (repo / path).is_file():
        return (f"{program} is in your folder and in no commit, and SIA sees only what is committed. If it is a script of yours, commit it. "
                "If it came with a package, have the command install that first, as npm ci && npm test does.")
    return f"The project has no script {program}. SIA runs the command in the project's top folder: write the path from there."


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
        if "packages" in p and p["packages"] != list(_hosts(p)):
            return {}, (f"Project {name}'s packages must be a list of host names in lower case, such as [\"registry.example.com\"]; " +
                        (f"`sia project packages {name} no` takes it out, and then `sia project packages {name} yes` writes it anew"
                         if launcher.SYSTEM == "linux" else "leave it out, because on macOS it changes nothing"))
        if not isinstance(p.get("saves", False), bool):
            return {}, f"Project {name}'s saves must be true or false"
        if p.get("line") is not None and not (isinstance(p["line"], str) and line_packages.NAME_RE.fullmatch(p["line"])):
            return {}, f"Project {name}'s line must be a Line's name (lowercase letters, digits and hyphens)"
        same = next((q for q in out.values() if (q.repo.lower(), q.branch) == (p["repo"].lower(), branch)), None)
        if same:
            return {}, f"Projects {name} and {same.name} are the same branch of the same repo ({branch} of {p['repo']}); only one name may be registered"
        own = p.get("queue") == "own" or desks.is_here(p["repo"]) and isinstance(raw.get("github"), dict) and raw["github"].get("kind") != "local"
        out[name] = project_tree.Project(name, p["repo"], branch, tuple(p["check"]), own,
                            p.get("goal", "").strip(), p.get("line"), everyone_reads(p, p["repo"]), p.get("saves", False) and desks.is_here(p["repo"]))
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


def packages(k, name: str) -> tuple[str, ...]:
    """The hosts that the tests of this project and the agents that work on it reach to install packages, read anew for each
    program that starts: those the person named, by the real file (config.Config.still) and by the config in force. None
    while nobody can read the real file, and none on macOS, where every program reaches the internet already (ADR-0047)."""
    return _open(k, name, k.config.raw())


def _open(k, name: str, raw: dict) -> tuple[str, ...]:
    """packages for a program that goes by this config."""
    if launcher.SYSTEM != "linux":
        return ()
    now = _allowed(k, name) or ()
    return tuple(host for host in _hosts(_entry(raw, name)) if host in now)


def _runs_reach(k, name: str) -> tuple[str, ...]:
    """packages for the Runs of a SIA at work, whoever asks."""
    return _open(k, name, k.config.raw(k.config.for_runs))


def _allowed(k, name: str) -> tuple[str, ...] | None:
    """The hosts that the person named, by the real file; None while nobody can read that."""
    return k.config.still(lambda raw: _hosts(_entry(raw, name)))


def _hosts(entry: dict | None) -> tuple[str, ...]:
    """The host names in what a registration (the config's own form of it) says of packages. An address is no name."""
    said = (entry or {}).get("packages")
    return tuple(x for x in said if isinstance(x, str) and egress.NAME.fullmatch(x)) if isinstance(said, list) else ()


# What a person hears of a host that they allowed and that the tests of a project did not reach all the same.
NOT_REACHED = {
    egress.OTHER_PORT: "The tests asked for {} on another port than 443, and only port 443 is open.",
    egress.LOCAL: "{} has an address on this computer or in its local network, which stays closed.",
    egress.UNKNOWN: "No address was found for {}.",
    egress.PROXY: "The proxy of this computer did not connect to {}.",
    egress.SILENT: "{} did not answer.",
}


def about_packages(k, name: str, missed: dict[str, str] | None) -> list[tuple[str, tuple[str, ...]]]:
    """What the person hears of packages when the tests of this project ran and did not pass, each with the words after `sia` of the
    command that goes with it, if there is one. It is made anew for each reader, because it goes by what the Runs reach now. missed: the
    hosts that the tests asked for and did not reach, with the reasons (egress.Relay.missed); None when they passed or did not
    run. Whether they install anything nobody can tell without the word: a program that finds no network asks for no host."""
    if missed is None or launcher.SYSTEM != "linux":
        return []
    out = [(NOT_REACHED[why].format(host), ()) for host, why in missed.items() if why in NOT_REACHED]
    allowed = _allowed(k, name)
    closed = [host for host in closed_hosts(k, name, missed) if missed[host] == egress.UNLISTED]
    new = [host for host in closed if host not in (allowed or ())]
    allow = ("project", "packages", name, "yes", *new)
    # A reason can stand in a public repository, so the setting that is wrong is named by `sia doctor` alone.
    if allowed is None:
        out.append(("The Kernel config cannot be read, so nobody can tell what you allowed for packages. This says what is wrong:", ("doctor",)))
    elif new:
        out.append((f"The tests asked for {_and(new)}, which {'are' if new[1:] else 'is'} closed for this project. "
                    f"Allow {'them' if new[1:] else 'it'} with:", allow))
    elif not allowed:
        out.append(("If the tests install packages, allow that with:", allow))
    elif closed or not _runs_reach(k, name):
        out.append((f"You allowed {_and(closed) or f'packages for {name}'}, but SIA does not go by that yet: another setting in the "
                    "Kernel config is wrong, and until it is right SIA goes by the config from before. This names it:", ("doctor",)))
    return out


def closed_hosts(k, name: str, missed: dict[str, str] | None) -> list[str]:
    """The hosts among those (about_packages) that no agent can open: the person has not allowed them, or they are in the local network."""
    there = _runs_reach(k, name)
    return [host for host, why in (missed or {}).items() if why == egress.LOCAL or why == egress.UNLISTED and host not in there]


def fails_without(k, p: project_tree.Project, missed: dict[str, str] | None) -> list[str]:
    """The closed_hosts among those that can be why the tests of p failed. When they passed last, they may have asked in vain too, such as
    a tool that reports its use: they do without that one."""
    without = (tests_said(k, p) or {}).get("without", ())
    return [host for host in closed_hosts(k, p.name, missed) if host not in without]


def _and(names: list[str]) -> str:
    return ", ".join(names[:-1]) + (" and " if names[1:] else "") + "".join(names[-1:])


def packages_notes(k, name: str, missed: dict[str, str] | None) -> list[str]:
    """about_packages as SIA's page takes it: a line that begins with four spaces is a command."""
    return [says + (f"\n    sia {' '.join(command)}" if command else "") for says, command in about_packages(k, name, missed)]


def packages_said(k) -> str:
    """For `sia status`: the projects whose Runs install packages, and how to end that; "" for none."""
    names = [name for name in registered(k) if _runs_reach(k, name)]
    if not names:
        return ""
    return (f"{_and(names)} may install packages from the internet. "
            f"To take that back: `sia project packages {'<name>' if names[1:] else names[0]} no`.")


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
        return f"The project it points to, {brief(name, 40)}, is not connected (connect it with `sia project onboard`)"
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


# ====================================================================== whether a project's tests pass

def _tests_file(k, name: str) -> Path:
    return k.kernel_dir / "state" / "projects" / name / "tests.json"


def tests_found(k, p: project_tree.Project, passed: bool | None, says: str = "", notes: tuple[str, ...] = (),
                missed: dict[str, str] | None = None, tree: str = "") -> None:
    """Keeps what p's test command said of the project last: in a try, or that it passed on a Run's change. passed: None when nobody
    knows, says "" when nobody has tried it yet. notes: what SIA said besides, such as why a repair did not reach it.
    missed: the hosts that they asked for in vain (about_packages); those of the last pass stay as "without" (fails_without).
    tree: the git tree that the command ran on (passed_on)."""
    file, before = _tests_file(k, p.name), tests_said(k, p) or {}
    file.parent.mkdir(parents=True, exist_ok=True)
    filelock.replace_text(file, json.dumps({"check": list(p.check), "passed": passed, "says": says, "notes": list(notes), "missed": missed,
                                            "without": list(missed or ()) if passed else before.get("without", []), "tree": tree,
                                            "at": time.time()}, ensure_ascii=False))


def tests_of_older_commits(k, p: project_tree.Project) -> None:
    """p has newer commits now. That its tests failed was said of older ones, so nobody has tried it as it is. A pass stands: SIA tests
    each change on the newest commits before it takes it."""
    if (said := tests_said(k, p)) and not said["passed"]:
        tests_found(k, p, None)


def tests_to_pass(k) -> list[dict]:
    """The connected projects whose tests SIA has not seen pass, so that it can merge nothing for them: {"name", "passed", "says",
    "notes", "at"}, as tests_found kept it, with what there is to say of packages now among the notes. A project from before this
    was kept is not among them, nor one whose test command is another now."""
    return [{"name": p.name, **{key: said[key] for key in ("passed", "says")},
             "notes": [*said["notes"], *packages_notes(k, p.name, said.get("missed"))], "at": said["at"]}
            for p in registered(k).values() if (said := tests_said(k, p)) and not said["passed"]]


def tests_passed(k) -> list[dict]:
    """The connected projects whose test command passed when SIA ran it last, and when: {"name", "at"}."""
    return [{"name": p.name, "at": said["at"]} for p in registered(k).values() if (said := tests_said(k, p)) and said["passed"]]


def passed_on(k, p: project_tree.Project, tree: str) -> bool:
    """Whether the test command of p ran last on just this git tree, and passed. An older SIA did not keep on which one it ran."""
    said = tests_said(k, p) or {}
    return bool(said.get("passed")) and said.get("tree") == tree


def tests_said(k, p: project_tree.Project) -> dict | None:
    """What is kept about the test command that p has now. None too while it has no tests: that its check passed says nothing."""
    with contextlib.suppress(OSError, ValueError, KeyError, TypeError):
        said = json.loads(_tests_file(k, p.name).read_text())
        if p.has_tests and said["check"] == list(p.check) and {"passed", "says", "notes", "at"} <= said.keys():
            return said
    return None


# ====================================================================== the person's commands

def add(k, name: str, repo: str, check: str, branch: str | None = None) -> tuple[bool, str]:
    """The decision maker's `sia project add`: written into the Kernel config."""
    repo = repo_of(repo) or repo
    there = registered(k).get(name)
    if there and there.repo.lower() != repo.lower():
        return False, (f"Not registered: {name} is the project {there.repo} already. Give another name, or take that one off first "
                       f"with `sia project remove {name}`.")
    try:
        argv = test_command(k, check)
    except (ValueError, ConfigError) as e:
        return False, f"Not registered: the check command cannot run. {str(e).rstrip('.')}."
    if desks.is_here(repo) and not desks.sia(k).here:
        return False, "Not registered: a project that is a folder on this computer is connected with `sia project onboard <its folder>`."
    if not branch:
        branch = there.branch if there else "main"
        if not there and (new := registry({"projects": {name: {"repo": repo, "check": argv}}})[0]):
            with contextlib.suppress(ConfigError, OSError):  # when it cannot be asked, _branch_hint says so
                branch = project_tree.default_branch(k, new[name])
    try:
        with k.config.rewrite() as raw:
            projects = dict(raw.get("projects") or {}) if isinstance(raw.get("projects"), dict) else {}
            before = projects.get(name) if isinstance(projects.get(name), dict) else {}
            stay = ("queue", "goal", "line", *(["folder", "public", "packages", "saves"] if str(before.get("repo")).lower() == repo.lower() else []))
            projects[name] = {"repo": repo, "branch": branch, "check": argv, **{key: before[key] for key in stay if key in before}}
            _, problem = registry({"projects": projects})
            if problem:
                raise config.Unchanged(problem)
            raw["projects"] = projects
    except config.Unchanged as e:
        return False, f"Not registered: {e}."
    k.record.event("project_registered", None, project=name, repo=repo, branch=branch, check=argv)
    write = (f"`sia order add --project {name}` writes an Order for it" if desks.orders_of(k, registered(k)[name]).here else
             f"Label an Order {LABEL_PREFIX}{name}")
    now = project_tree.Project(name, repo, branch, tuple(argv))
    if there is None or there.check != now.check:
        tests_found(k, now, None)
    hint = _branch_hint(k, now)
    return True, (f"Registered project {name}: branch {branch} of {repo}, check command `{now.check_text}`. "
                  f"{write}, and once approved it goes to this project." + hint)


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
    return True, f"{name}'s goal is recorded. SIA goes by it from the next Order of this project on."


def set_queue(k, name: str, queue: str) -> tuple[bool, str]:
    """The decision maker's `sia project queue <name> own|sia`: which repo this project's Orders are filed in
    (ADR-0027)."""
    reg, problem = registry(k.config.raw())
    if problem or name not in reg:
        return False, f"Nothing changed: {problem or f'project {name} is not registered (run `sia project onboard` first)'}."
    p = reg[name]
    if queue == "sia" and p.here and not desks.sia(k).here:
        return False, f"Nothing changed: {STAYS_HERE}."
    if queue == "own" and (why := own_queue_problem(k, p)):
        return False, f"Nothing changed: {why}"
    try:
        with k.config.rewrite() as raw:
            _registered_in(raw, name)
            raw["projects"][name]["queue"] = queue
    except config.Unchanged as e:
        return False, f"Nothing changed: {e}."
    k.record.event("project_queue_set", None, project=name, queue=queue)
    where = (f"kept on this computer. `sia order add --project {name}` writes one. " if desks.sia(k).here else
             f"filed in SIA's repo, with the label {LABEL_PREFIX}{name}. ")
    return True, (f"{name}'s Orders are now filed in {p.repo}. Approve with `sia approve {name}#<number>`." if queue == "own" else
                  f"{name}'s Orders are now {where}"
                  f"Orders in {p.repo} are no longer dispatched; their approval records stay.")


# What everyone can read of SIA's work in a public repository, for the person who is about to allow it: a consent, so all of it.
WHAT_IT_WRITES = ("its commits and pull requests, with the Order's title, what changed and why, your check command, the programs that "
                  "did the work and, when your Orders are on GitHub, the name of their repository; on issues there, the Orders that SIA writes or "
                  "changes, its questions, your answers and its reasons")
NOBODY_READS = "this project is a folder on this computer, and nobody else reads what SIA writes about it"
STAYS_HERE = "This project is a folder on this computer, so its Orders are kept here too, and not in SIA's queue on GitHub"


def set_public(k, name: str, public: bool) -> tuple[bool, str]:
    """The decision maker's `sia project public <name> yes|no`: whether everyone may read what SIA writes in this project's
    repository (desks.may_write). A no is taken whatever else is wrong in the config, as long as this project's entry is there."""
    try:
        with k.config.rewrite() as raw:
            entry = _entry(raw, name)
            if public or entry is None:
                _registered_in(raw, name)
            if public and desks.is_here(str(entry.get("repo"))):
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


def set_packages(k, name: str, allow: bool, more: tuple[str, ...] = ()) -> tuple[bool, str]:
    """The decision maker's `sia project packages <name> yes [<host> ...]|no`: whether the tests of this project and the agents
    that work on it may install packages on Linux (packages). A yes names the usual registries, unless it only adds a host to
    those named before. A no is taken whatever else is wrong in the config, as long as this project's entry is there."""
    if launcher.SYSTEM != "linux":
        return allow, ("Nothing changed: on macOS the tests and the agents of every project reach the internet already, so they can "
                       "install packages. SIA cannot close that for one project.")
    if wrong := next((x for x in more if not egress.NAME.fullmatch(x)), None):
        return False, (f"Nothing changed: {brief(wrong, 80)} is not the name of a host. Write the name alone and in lower case, such as "
                       "registry.example.com.")
    try:
        with k.config.rewrite() as raw:
            entry = _entry(raw, name)
            if allow or entry is None:
                _registered_in(raw, name)
            was = _hosts(entry)
            entry.pop("packages", None)
            if allow:
                entry["packages"] = [*dict.fromkeys((*was, *(() if was and more else USUAL_PACKAGES), *more))]
            hosts = entry.get("packages", [])
    except config.Unchanged as e:
        return False, f"Nothing changed: {e}."
    k.record.event("project_packages_set", None, project=name, hosts=hosts)
    who = f"The tests of {name}, and the agents that work on it,"
    if not allow:
        return True, f"{who} reach no host for packages from now on. A program that runs now keeps its way out until it ends."
    if wrong := k.config.trouble():
        who = (f"Allowed, but no Run goes by this change yet: another setting in the Kernel config is wrong. Put this right: {wrong}\n"
               f"Once that is right, t{who[1:]}")
    return True, (f"{who} may install packages. They reach these hosts, over HTTPS: {', '.join(hosts)}.\n"
                  "Nothing else is open: no other host, and neither this computer nor its local network. The tests and the agents can also "
                  "send what they read to these hosts.\n"
                  f"To take that back: `sia project packages {name} no`. To run the tests now: `sia project try {name}`.")


# What a person hears of Project.saves
SAVES = "SIA saves a version of your folder, as a commit there, each time before it uses what is in it"
NOT_SAVED = "Somebody other than SIA made commits in this folder, so SIA makes none for you there and works from what you commit"


def set_saves(k, name: str, saves: bool) -> tuple[bool, str]:
    """The decision maker's `sia project saves <name> yes|no`: whether SIA makes the commits in their folder of this project (Project.saves)."""
    try:
        with k.config.rewrite() as raw:
            _registered_in(raw, name)
            entry = raw["projects"][name]
            if not desks.is_here(entry["repo"]):
                raise config.Unchanged(f"{entry['repo']} is a repository on GitHub, and SIA saves only a folder on this computer")
            entry["saves"] = saves
    except config.Unchanged as e:
        return False, f"Nothing changed: {e}."
    k.record.event("project_saves_set", None, project=name, saves=saves)
    return True, (f"{SAVES}. To end that: `sia project saves {name} no`." if saves else
                  f"SIA saves no version of your folder of {name} any more, and works from what you commit there. The versions that it saved stay.")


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
    """Where the person's own checkout of a project is on this machine, as its registration `entry` says. Of a project that is a folder
    own_folder takes their commits from there, and brings finished work in when they say so. SIA's page lists the git worktrees that
    they made there. registry() leaves it out: a wrong one stops nothing."""
    folder = entry.get("folder")
    return folder if isinstance(folder, str) else None


def set_folder(k, name: str, folder: str | None) -> tuple[bool, str]:
    """The decision maker's `sia project folder <name> [<folder>]`: which folder is their own checkout of this project.
    Without a folder SIA forgets it."""
    path, p = None if folder is None else Path(folder).resolve(), registered(k).get(name)
    try:
        if folder is not None and p and (why := project_tree.not_a_checkout(k, p, folder)):
            return False, f"Nothing changed: {why}."
        others = bool(path and p and p.saves and str(path) != folder_of(k.config.raw()["projects"][name])) and not project_tree.only_sia(
            project_tree.folder_at(path).of(project_tree.branch_there(k, name) or p.branch))
        with k.config.rewrite() as raw:
            _registered_in(raw, name)
            was = folder_of(raw["projects"][name])
            if path:
                raw["projects"][name].update({"folder": str(path), **({"saves": False} if others else {})})
            else:
                raw["projects"][name].pop("folder", None)
    except (config.Unchanged, ConfigError) as e:
        return False, f"Nothing changed: {str(e).rstrip('.')}."
    k.record.event("project_folder_set", None, project=name, folder=str(path) if path else None)
    if others:
        k.record.event("project_saves_set", None, project=name, saves=False)
    local = registered(k)[name].here
    if path:
        return True, f"SIA knows {path} as your own folder of {name}" + (
            f". It takes your newer commits from there, and `sia project bring {name}` brings finished work in." if local else
            ", so that its page lists your git worktrees. Nothing else uses it.") + (
            f" {NOT_SAVED}. To have it make them there too: `sia project saves {name} yes`." if others else "")
    return True, (f"SIA forgot your own folder of {name}, {was}. The folder itself stays as it is"
                  + (", and SIA takes no newer commits from there." if local else ".") if was else
                  f"SIA knows no folder of yours for {name}. To name one: `sia project folder {name} <your folder>`.")


def remove(k, name: str) -> tuple[bool, str]:
    """The decision maker's `sia project remove <name>`: SIA works on this project no more. Only its registration goes, and
    the seats it had alone go back. So connecting its folder or repository again goes on from SIA's copy."""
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
    return True, (f"SIA works on {name} no more. Nothing was deleted: SIA's copy of it, its Orders and what its Runs made stay. Connecting "
                  "it again goes on from there, and asks for its test command. Give it again then what else it had: a goal, a Line of its "
                  "own, and on Linux its packages.")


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
        where, close = (("SIA's queue on this computer", "take it back with `sia order drop <number>`") if desks.sia(k).here else
                        ("SIA's repo", "close it in SIA's repo on GitHub"))
        return (f"{where} still has unfinished work for {p.name}: {', '.join(left)}. If both stay, the same work is done twice.\n"
                "Going on or paused: wait for it to finish, or abandon it with `sia abandon <number>`. "
                f"Approved but not started: {close}, "
                f"and after this change copy it to {p.repo} and approve it there. When all are settled, make this change again.")
    return ""


def _registered_in(raw: dict, name: str) -> None:
    """Inside `k.config.rewrite()`: the registry as it is now must be sound and hold `name`, else config.Unchanged."""
    reg, problem = registry(raw)
    if problem or name not in reg:
        raise config.Unchanged(problem or f"project {name} is not registered (run `sia project onboard` first)")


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
    problem = project_tree.missing_branch(p.branch, refs)
    if problem:
        return f"\nHint: {problem}. Then nothing starts; if the branch name is wrong, register again with --branch."
    return "" if refs else "\nHint: the project repo is empty now. The Kernel creates this branch when the first Order is done."


def list_text(k) -> str:
    raw = k.config.raw()
    reg, problem = registry(raw)
    if problem:
        return f"projects in the Kernel config is written wrong: {problem}. No project Order is dispatched."
    if not reg:
        return ("No outside project is registered yet. `sia project onboard <your folder or owner/repo> --check \"<command>\"` "
                "connects one.")
    return "Registered outside projects:\n" + "\n".join(
        f"- {p.name}: branch {p.branch} of {p.repo}, {f'check command `{p.check_text}`' if p.has_tests else 'no tests yet'}"
        + ("" if p.own_queue or desks.sia(k).here else f", Order label {LABEL_PREFIX}{p.name}") + "; goal: " + (brief(p.goal, 200) or "not written yet (`sia project goal`)") + _line_said(k, p)
        + ("; everyone may read what SIA writes there" if p.public else "")
        + ("; SIA saves the versions of your folder" if p.saves else "")
        + (f"; installs packages from {', '.join(hosts)}" if (hosts := packages(k, p.name)) else "")
        + "; your own folder: " + (folder_of(raw["projects"][p.name]) or "not known (`sia project folder`)") + _local_repo(k, p)
        for p in reg.values())


def _line_said(k, p: project_tree.Project) -> str:
    line = line_of(k, p.name)
    return "" if line is None else f"; Line {line}" + ("" if p.line else " (the home's default)")


def _local_repo(k, p: project_tree.Project) -> str:
    """Without GitHub, the project's repo is a bare repo on this machine: tell the decision maker where it is, to push
    to and fetch from."""
    if not p.here:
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
    down += [x for x in (packages_said(k),) if x]
    if not reg and not problem and not blocked and not lost:
        return "\n".join(down)
    line = (f"projects in the Kernel config is written wrong: {problem}." if problem else
            "Outside projects: " + (", ".join(f"{p.name} ({p.repo})" for p in reg.values()) or "none registered") + ".")
    if blocked:
        line += (" Approved Orders that point to unregistered projects are not dispatched: " + ", ".join(blocked)
                 + " (dispatched by themselves after `sia project onboard`).")
    if lost:
        line += (" Approved, but that project's queue is no longer in that repo, so not dispatched: " + ", ".join(lost)
                 + " (dispatched by themselves after `sia project onboard` or `sia project queue <name> own` points them back).")
    return "\n".join([line, *down])
