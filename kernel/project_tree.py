"""The Kernel's own git for external projects (protected Kernel, ADR-0025).

Every git call here but those of `forward`, `mend` and `save` runs isolated (`_ISOLATE`: no global or system config, no hooks, no filters). The Kernel keeps
a bare mirror of each registered project and fetches its target branch into it (`fetch`); it writes a directory into
a tree (`stage`) and a tree back into a directory (`export`) itself, refusing paths that would leave the directory or
collide; `merge_trees` merges in the mirror; `shape_problems` says what a candidate may not contain. `Project` is a
registered project; `channel` is its GitHub channel.
"""

from __future__ import annotations

import contextlib
import dataclasses
import errno
import fcntl
import functools
import hashlib
import json
import os
import re
import shlex
import shutil
import stat
import subprocess
import tempfile
import time
import unicodedata
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path

from kernel import desks, filelock, github_channel, launcher, publish, zone_copy
from kernel.limits import ConfigError
from kernel.records import brief


EMPTY_TREE = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"


def unquoted(typed: str) -> str:
    """A command line with an x in place of what a shell takes as it is, and a $ after it where double quotes hold a sign that it
    reads there too."""
    return re.sub(r"""\\.|'[^']*'|"((?:\\.|[^"\\])*)\"""", lambda m: "x$" if re.search(r"[$`\\]", m[1] or "") else "x", typed, flags=re.S)


def hides_a_failure(typed: str) -> str:
    """The first sign after which a shell goes on although the program before it failed; "" when the line has none."""
    found = re.search(r"\|\|?|;|\n|(?<![&<>])&>?(?!&)", unquoted(typed))  # &> starts the program beside a plain sh, as & does
    return "" if found is None else "a second line" if found[0] == "\n" else found[0]


NO_TESTS = ("true",)  # the check of a project that has no tests yet. An older SIA runs it, and it passes each time


@dataclass(frozen=True)
class Project:
    name: str
    repo: str
    branch: str
    check: tuple[str, ...]
    own_queue: bool = False  # Orders are filed in the project's own repo (ADR-0027); by default in SIA's repo, pointed there by a label
    # What this project should become: the triage agent judges later Orders by it (ADR-0022). Only the decision maker writes it; it is never read from the
    # project repo.
    goal: str = ""
    line: str | None = None  # the installed Line its Runs run on; None follows the home's "line" (line_of)
    # The person said of this repository that everyone may read what SIA writes there (desks.may_write). Only they write it
    # (`sia project onboard`, `sia project public`). A Run's record leaves it out: each write reads it in the Kernel config
    # (projects.word). None: nobody can tell now.
    public: bool | None = False
    # Only of a folder: what the person changed there becomes a commit by itself before SIA goes on from it (own_folder._save). A Run's record
    # leaves this out too, so that a no counts at once.
    saves: bool = False

    @property
    def here(self) -> bool:
        return desks.is_here(self.repo)

    @property
    def has_tests(self) -> bool:
        return self.check != NO_TESTS

    @property
    def check_text(self) -> str:
        """The check command as a person types it (projects.test_command)."""
        in_a_shell = self.check[2] if len(self.check) == 3 and self.check[:2] == ("sh", "-c") else ""
        return in_a_shell if in_a_shell and not hides_a_failure(in_a_shell) else shlex.join(self.check)

    def orchestrator_field(self, empty: bool) -> dict:
        """The project key in the orchestration input (its shape is fixed in ADR-0025 section 2)."""
        return {"name": self.name, "repo": self.repo, "branch": self.branch, "check": list(self.check),
                "check_text": self.check_text, "empty": bool(empty)}


# ====================================================================== the Kernel's git (no global or system config)

class BadTree(Exception):
    """A tree in the project repo cannot become a directory (an unsafe path and the like): not a network problem, so a
    retry does not help."""


class Moved(ConfigError):
    """SIA's own copy of a project is at another commit than a moment ago: a Run delivered, or took what is new in the folder. Nothing
    changed."""


class NoBranch(Exception):
    """The registered branch does not exist in the project repo, and the repo is not empty (most likely the branch
    name was registered wrong): a retry does not help."""


def show(path: str) -> str:
    """A path for people and records: bytes that are not UTF-8 are written as \\xNN (raw surrogates cannot go into a
    record file)."""
    return path.encode("utf-8", "surrogateescape").decode("utf-8", "backslashreplace")


def listed(paths) -> str:
    return ", ".join(brief(show(p), 80) for p in list(paths)[:5])


# Every project git call carries these: no global or system config or attributes, no global ignore file, no hooks, no
# line end conversion.
# The repo's .gitattributes may be read only by merge-tree and ls-files; filter drivers can only come from config, and
# there is none here.
_ISOLATE = ("-c", "core.hooksPath=/dev/null", "-c", "core.attributesFile=/dev/null", "-c", "core.excludesFile=/dev/null",
            "-c", "core.fsmonitor=false", "-c", "core.autocrlf=false", "-c", "core.symlinks=true",
            "-c", "core.quotePath=false", "-c", "core.precomposeUnicode=false",
            "-c", "core.ignorecase=false")


def _env(index: Path | None) -> dict[str, str]:
    env = {key: v for key, v in launcher.outside_env().items() if not key.startswith("GIT_")}
    env.update(github_channel.IDENTITY, GIT_TERMINAL_PROMPT="0", GIT_CONFIG_GLOBAL="/dev/null", GIT_CONFIG_NOSYSTEM="1",
               GIT_ATTR_NOSYSTEM="1", GIT_NO_LAZY_FETCH="1")
    if index is not None:
        env["GIT_INDEX_FILE"] = str(index)
    return env


def git(repo: Path, *args: str, cwd: Path | None = None, index: Path | None = None, work_tree: Path | None = None,
         stdin: bytes | str | None = None, binary: bool = False, ok: tuple[int, ...] = (0,), network: bool = False, whole: bool = False):
    """whole: a warning counts as a failure too. With one git ends well, and what it says lacks something, such as a folder that it may not open."""
    proxy = launcher.network().proxy
    extra = ("-c", f"http.proxy={proxy.url}") if network and proxy else ()  # as the config says (launcher.outside_env)
    cmd = ["git", *_ISOLATE, *extra, "--git-dir", str(repo)] + (["--work-tree", str(work_tree)] if work_tree else []) \
        + list(args)
    data = stdin.encode(errors="surrogateescape") if isinstance(stdin, str) else (stdin or b"")
    try:
        p = subprocess.run(cmd, input=data, capture_output=True, env=_env(index), cwd=cwd,
                           timeout=publish.GIT_TIMEOUT_SECONDS)
    except subprocess.TimeoutExpired:
        raise ConfigError(f"git {publish.verb(args)} did not finish within {publish.GIT_TIMEOUT_SECONDS} seconds"
                          + (" (most likely it cannot reach GitHub)." if network else ".")) from None
    if p.returncode not in ok or whole and p.stderr:
        raise ConfigError(f"git {publish.verb(args)} {'says' if p.returncode in ok else 'failed'}: {p.stderr.decode(errors='replace').strip()[-300:]}")
    return (p.returncode, p.stdout) if ok != (0,) else (p.stdout if binary else p.stdout.decode(errors="surrogateescape"))


def project_dir(k, name: str) -> Path:
    return k.kernel_dir / "state" / "projects" / name


def local_copy(k, name: str) -> Path:
    """The Kernel's own repository of a project that is a folder here: Orders start from it and merged results land in it."""
    return project_dir(k, name) / github_channel.LocalGitHub.REPO


def local_copies(k) -> list[str]:
    """The projects that have a local_copy, also one that was taken off since."""
    return sorted(x.parent.name for x in project_dir(k, "").glob(f"*/{github_channel.LocalGitHub.REPO}"))


def channel(k, p: Project) -> github_channel.GitHubChannel:
    """This project's GitHub channel. A fake GitHub (tests) has one per project, kept in the Kernel's storage.
    Changes to its code and PRs ask GitHub first whether the repo is private (_PrivateRepo); writes on its issues are
    checked by the desk (desks._PrivateOnly). Both go by desks.may_write."""
    raw = k.config.raw()

    def may_write(private: bool) -> bool:
        return desks.may_write(k, p.name, p.repo, private)
    if p.here:
        return _PrivateRepo(github_channel.LocalGitHub(project_dir(k, p.name) / "local-queue.json"), p.repo, may_write)
    gh = raw.get("github") or {}
    if gh.get("kind") == "fake":
        fake = github_channel.FakeGitHub(project_dir(k, p.name) / "fake-github.json", p.repo, github_channel.allowlist(raw))
        return github_channel.Retrying(_PrivateRepo(fake, p.repo, may_write))
    if gh.get("kind") in ("local", "gh"):  # local: only SIA's own Orders are kept on this computer
        real = github_channel.GhGitHub(p.repo, tell_elsewhere=True, allow=github_channel.allowlist(raw))
        return github_channel.Retrying(_PrivateRepo(real, p.repo, may_write))
    raise ConfigError("The Kernel config has no GitHub channel, so project Orders cannot be done.")


class _PrivateRepo:
    """A project repo's channel that asks GitHub, right before each change to the repo's code or PRs, whether the
    repo is still private, and refuses (desks.NotPrivate) when it isn't: a branch, a PR's text or its review notes on
    a public repo are published to everyone. Pushes go through push, which asks the same (must_be_private).
    may_write(whether it is private): the rule, read anew each time, as the person can take their word back at any time."""

    WRITES = ("open_pr", "edit_pr", "pr_comment", "merge_pr", "close_pr")

    def __init__(self, chan, repo: str, may_write=bool) -> None:
        self._chan, self._repo_name = chan, repo  # not "inner": desks strips Retrying through that name
        self._may_write = may_write

    def must_be_private(self) -> None:
        """Or public by the person's own word (desks.may_write)."""
        try:
            private = self._chan.visibility()["private"]
        except (ConfigError, KeyError, ValueError) as e:
            raise ConfigError(f"Cannot tell whether {self._repo_name} is a private repo ({brief(str(e), 150)}), so nothing is written to it yet") from None
        if not self._may_write(private):
            raise desks.NotPrivate(f"{self._repo_name} is a public repo now", public=True)

    def __getattr__(self, name):
        attr = getattr(self._chan, name)
        if name not in self.WRITES:
            return attr

        def write(*args, **kwargs):
            self.must_be_private()
            return attr(*args, **kwargs)
        return write


def push(gh, repo: Path, sha: str, ref: str, force: bool = False) -> None:
    """Push sha to ref of the project repo, after asking GitHub again whether the Kernel may write there."""
    gh.must_be_private()
    url, auth = gh.git_remote()
    git(repo, *auth, "push", "-q", *(["--force"] if force else []), url, f"{sha}:{ref}", network=True)


def public_reason(k, a: dict) -> str:
    """Why this Run may not deliver now (desks.may_write), and what lets it go on."""
    p = desks.registration(k, a["project"]["name"], a["project"]["repo"])  # None: the name is another repository's by now
    say = f"run `sia project public {p.name} yes` if everyone may read what SIA writes there, or " if p else ""
    return (f"The project repo {a['project']['repo']} is public now. The Kernel does not push branches, open PRs or merge in a public "
            "repo without your word for it (that would be publishing), so this Run stops here and waits for a person. To go on with "
            f"the delivery, {say}make the repo private again; then run `sia resume {a['number']}`. To give it up, run `sia abandon {a['number']}`")


def mirror_at(k, name: str) -> Path:
    """Where the Kernel's mirror of a project is, once there is one (mirror)."""
    return project_dir(k, name) / "mirror.git"


def mirror(k, p: Project) -> Path:
    repo = mirror_at(k, p.name)
    filelock.drop_dead_git_locks(repo)
    if not (repo / "HEAD").exists():
        repo.mkdir(parents=True, exist_ok=True)
        git(repo, "init", "-q", "--bare")
        git(repo, "config", "core.ignorecase", "false")  # init writes true on a case-insensitive disk
    return repo


def project_refs(k, p: Project, gh) -> set[str]:
    """All ref names in the project repo now; an empty set for an empty repo."""
    return set(remote_refs(*gh.git_remote(), repo=mirror(k, p)))


def remote_refs(url: str, auth: tuple[str, ...] = (), repo: Path | None = None) -> dict[str, str]:
    """{ref name: commit} in the repo at url ({} when it is empty), asked from git dir `repo`, else from a throwaway
    one so nothing of the Kernel's is made just to look."""
    return {name: sha for sha, name in _ls_remote(url, auth=auth, repo=repo)}


def default_branch(k, p: Project) -> str:
    """The branch that p's repo has as its own default; "main" while it has none, as an empty one."""
    remote = channel(k, p).look_remote()
    return _head_of(_ls_remote("--symref", remote[0], "HEAD", auth=remote[1]) if remote else []) or "main"


def _head_of(said: list[list[str]]) -> str:
    """The branch that HEAD is, in what git ls-remote --symref answered; "" for none."""
    return next((to.removeprefix("ref: refs/heads/") for to, name in said if name == "HEAD" and to.startswith("ref: refs/heads/")), "")


@dataclass(frozen=True)
class Folder:
    """A person's folder of a project as git has it: the branch that it is on, "" for none, and the commit of each ref ({} without
    a commit). branch: the one of its branches that SIA goes by, "" for the commit that the folder is at, whatever that is."""
    path: Path
    on: str
    refs: dict[str, str]
    branch: str = ""

    def of(self, branch: str) -> Folder:
        """Its branch of the name that SIA's own has. Where it has none, as in a project from before the two had one name, it is the
        branch that the folder is on."""
        return dataclasses.replace(self, branch=branch if f"refs/heads/{branch}" in self.refs else self.on)

    @property
    def at(self) -> str:
        """The commit that SIA goes by; "" when it is not there."""
        return self.refs.get(f"refs/heads/{self.branch}" if self.branch else "HEAD", "")

    @property
    def aside(self) -> bool:
        """It is on another branch than that now."""
        return self.branch not in ("", self.on)

    @property
    def seen(self) -> str:
        """The ref in SIA's copy for the commit that the two had in common last: this branch of this folder had everything before it once.
        Another branch, and another clone, has one of its own."""
        return SEEN + hashlib.sha256(os.fsencode(f"{self.path}\n{self.branch}")).hexdigest()[:16]


def folder_at(path: Path) -> Folder:
    """ConfigError when git cannot read it."""
    said = _ls_remote("--symref", str(path), auth=())
    return Folder(path, _head_of(said), {name: sha for sha, name in said if not sha.startswith("ref: ")})


def _ls_remote(*asked: str, auth: tuple[str, ...], repo: Path | None = None) -> list[list[str]]:
    """What git ls-remote answers, each line in the two halves that a tab parts."""
    with tempfile.TemporaryDirectory(prefix="sia-ls-remote-") as tmp:
        if repo is None:
            repo = Path(tmp)
            git(repo, "init", "-q", "--bare")
        out = git(repo, *auth, "ls-remote", *asked, network=True)
    return [line.split("\t", 1) for line in out.splitlines() if "\t" in line]


# In the Kernel's local repo (seed_branch). In its config the directory that it took commits from last, which can be another than the
# person's own folder now (projects.folder_of), and the branch there. And as refs the commit that it had in common last with each such
# branch (Folder.seen), the work of each Run that does not fit there any more, that of each one which SIA offers no more
# (own_folder.take), and each commit that p's branch was at before it went another way.
SOURCE, BRANCH, SEEN, ASIDE, LEFT, BEFORE = "sia.source", "sia.branch", "refs/sia/seen/", "refs/sia/aside/", "refs/sia/left/", "refs/sia/before/"


def seed_branch(k, p: Project, folder: Folder, was: str = "", work: dict[str, str] | None = None, also: Iterable[str] = ()) -> None:
    """A project whose files come from a directory on this machine: the commit there becomes p's branch in the
    Kernel's local repo, with the history that the directory has, or that commit alone when files of older ones are missing
    there. was: the commit that this branch is at; "" while it is not there. work: {commit: its ref}, what that branch has and the
    directory has not, which is put on top (put_on). also: what else changes with it, as git update-ref reads it. Anything else is a
    ConfigError: nothing is overwritten."""
    gh = channel(k, p)
    gh.must_be_private()
    repo = Path(gh.git_remote()[0])
    # Without --update-shallow git only warns: it takes a shallow clone's commit but not the note that its history ends there
    git(repo, "fetch", "-q", "--no-tags", "--update-shallow", *(["--depth=1"] if not was and lacks(folder.path, folder.at) else []),
        str(folder.path), folder.at)
    tip, made, stuck = put_on(repo, folder.at, work or {})
    if stuck:
        raise ConfigError(f"The two do not go together ({listed(x for paths in stuck.values() for x in paths)})")
    moves = [f"update refs/heads/{p.branch} {tip} {was}" if was else f"create refs/heads/{p.branch} {tip}", f"update {folder.seen} {folder.at}",
             *(f"update {work[old]} {new} {old}" for old, new in made.items()), *also]
    if was and not is_before(repo, was, tip):
        moves.append(f"update {BEFORE}{was} {was}")
    if not move_refs(repo, moves):
        raise Moved(f"SIA's copy of {p.name} changed meanwhile. Do this again")
    goes_by(repo, folder)


def move_refs(repo: Path, moves: Iterable[str]) -> bool:
    """All of what is said here as git update-ref reads it, or nothing: False when a ref is not where one of them says."""
    return git(repo, "update-ref", "--stdin", stdin="".join(f"{x}\n" for x in moves), ok=(0, 128))[0] == 0


def is_before(repo: Path, one: str, other: str) -> bool:
    """Whether the commit one is the other, or in its history."""
    return git(repo, "merge-base", "--is-ancestor", one, other, ok=(0, 1))[0] == 0


def put_on(repo: Path, onto: str, work: Iterable[str]) -> tuple[str, dict[str, str], dict[str, list[str]]]:
    """What each of these commits changed, one after the other, as new commits on top of another one: (the last commit, {old: new}, {old:
    the paths} for each that is left out because the two do not go together there). Each is tried by itself, so one that is left out holds
    up no other. It is tried again once another one went on top, as it can have been made on that one. A commit whose change is there
    already is in neither."""
    tip, made, stuck = onto, {}, dict.fromkeys(work, [])
    while stuck:
        rest, stuck = stuck, {}
        for commit in rest:
            tree, clash = merge_trees(repo, f"{commit}^", commit, tip)
            if clash:
                stuck[commit] = clash
            elif tree != tree_of(repo, tip):
                said = git(repo, "log", "-1", "--format=%B", commit).strip()
                tip = made[commit] = git(repo, "commit-tree", tree, "-p", tip, stdin=f"{said}\n").strip()
        if len(stuck) == len(rest):
            break
    return tip, made, stuck


def goes_by(repo: Path, folder: Folder) -> None:
    """The Kernel's local repo takes its commits from this directory and this branch there from now on."""
    for key, value in ((SOURCE, str(folder.path)), (BRANCH, folder.branch)):
        if git(repo, "config", "--get", key, ok=(0, 1))[1] != os.fsencode(f"{value}\n"):  # two Runs that start at once do not both write
            git(repo, "config", key, value)


def branch_there(k, name: str) -> str | None:
    """The branch of the person's folder that the Kernel's local repo of this project goes by, "" for whatever the folder is at. None
    when it was made before this was kept."""
    code, said = git(local_copy(k, name), "config", "--get", BRANCH, ok=(0, 1, 128))
    return None if code else said.decode(errors="surrogateescape").removesuffix("\n")


def source_there(k, name: str) -> str:
    """The directory that the commits in the Kernel's local repo of this project came from last. "" when it is not there, or was made
    before this was kept."""
    said = git(local_copy(k, name), "config", "--get", SOURCE, ok=(0, 1, 128))[1]
    return said.decode(errors="surrogateescape").removesuffix("\n")


def started_from(k, name: str, src: Path) -> bool:
    return source_there(k, name) == str(src)


def git_dir(folder: Path) -> Path:
    """What git is told to read a person's folder: a bare repository has no .git in it."""
    return folder / ".git" if os.path.exists(folder / ".git") else folder  # Path.exists can raise for a folder that nobody may read


def ignores(folder: Path) -> tuple[str, bytes]:
    """What the person's git leaves out of this folder beside each .gitignore: the file for all their projects, there or not, and the lines
    for this one."""
    env = {key: v for key, v in launcher.outside_env().items() if not key.startswith("GIT_")}
    said = subprocess.run(["git", "config", "--type=path", "--get", "core.excludesFile"], cwd=folder, env=env, capture_output=True,
                          timeout=publish.GIT_TIMEOUT_SECONDS).stdout
    settings = env.get("XDG_CONFIG_HOME") or launcher.HOME / ".config"
    own = Path(os.fsdecode(git(git_dir(folder), "rev-parse", "--git-path", "info/exclude", ok=(0, 128))[1]).removesuffix("\n"))  # a git worktree has none
    return os.fsdecode(said).removesuffix("\n") or os.path.join(settings, "git/ignore"), own.read_bytes() if own.is_file() else b""


def lacks(folder: Path, commit: str, *walk: str, copy: Path | None = None) -> bool:
    """Whether a person's folder lacks files of this commit or of one before it, as a partial clone can (`git clone --filter`);
    with "--no-walk", of this commit alone, as after `git clone --sparse`; with "^<commit>", of those that SIA's copy, which is at that one,
    has to get: also older ones, where that copy starts later. Only in a clone set up as partial does git go through the
    whole history for the answer."""
    own = git_dir(folder)
    if git(own, "config", "--get-regexp", r"^(extensions\.partialclone|remote\..*\.(promisor|partialclonefilter))$", ok=(0, 1))[0]:
        return False
    repos = [own, copy] if copy else [own]
    with _objects_of(*repos, ends="".join(map(_ends, repos))) as objects:
        return git(objects, "rev-list", "--quiet", "--objects", *walk, commit, ok=(0, 128))[0] != 0


def not_for_sia(k, folder: Path) -> str:
    """Why SIA cannot use a folder that a person named: it may not read it, or it is not one of their own, as SIA's agents write there, or
    in the repository it belongs to. "" for any other. Asked before git reads anything in the folder: git starts programs that a
    repository names, as the person. It finds a person's mistake, not every trick: agents can make a link in their repository lead
    elsewhere while SIA looks. That no program of theirs starts from here is up to _ISOLATE. k: None while there is no home yet."""
    with contextlib.suppress(FileNotFoundError, NotADirectoryError):
        try:
            os.scandir(folder).close()
        except PermissionError as e:
            if e.errno == errno.EPERM:  # not the folder's own rights, which give EACCES: macOS asks the person first for some folders
                return (f"macOS keeps SIA out of {folder}. Allow it in System Settings, under Privacy & Security, Files & Folders, where SIA may "
                        "be listed as Python, or move the folder out of Documents, Desktop and Downloads")
    if not os.access(folder, os.R_OK | os.X_OK):
        return f"You may not read {folder}, so SIA cannot either"
    if _agents_write(k, folder):
        return f"{folder} is a folder that SIA works in. Name your own folder of the project"
    if os.path.isfile(folder / "kernel" / "config.json"):
        return f"{folder} is a home of SIA itself. Name your own folder of the project"
    # A git worktree's own part is always in the repository that it was made from. The --git-common-dir is what a file there says.
    code, at = git(git_dir(folder), "rev-parse", "--absolute-git-dir", ok=(0, 128))  # git starts nothing for this answer
    if code == 0 and _agents_write(k, Path(os.fsdecode(at).removesuffix("\n"))):
        return f"The repository of {folder} is one that SIA works in. Name your own folder of the project"
    return ""


def _agents_write(k, path: Path) -> bool:
    """Whether it is in a folder that agents write in: one of a SIA home, this one or another, or the login folder of a program
    that may write all of it. This home can keep its own anywhere. What has kernel/config.json is a home, and no agent can make
    or hide that file."""
    real = Path(os.path.realpath(path))
    whole = [s.family for s in launcher.SECRETS.values() if s.tree]
    names = ("work", "run", "commands", *(f"{program}-login" for program in whole))
    here = [*(k.home / name for name in names), *map(k.login_dir, whole)] if k else []

    def theirs(x: Path) -> bool:
        of_a_home = [x.parent / name for name in names] if os.path.isfile(x.parent / "kernel" / "config.json") else []
        return any(_same_folder(x, y) for y in (*here, *of_a_home))
    return any(theirs(x) for x in (real, *real.parents))


def _same_folder(a: Path, b: Path) -> bool:
    """Whether both paths lead to one folder. The words do not say it: a disk of a Mac takes WORK for work and either way to
    write an accent, and shows itself a second time under /System/Volumes/Data."""
    try:
        return os.path.samefile(a, b)
    except OSError:  # one of them is not there
        return False


# How a remote on GitHub is written: https, ssh, and ssh through the port of https. Any other form, such as a host that
# only the person's ssh config knows, is not guessed at.
GITHUB_URL = re.compile(r"(?:https://(?:[^/@]+@)?github\.com/|(?:[^/@:]+@)?github\.com:/?|"
                        r"ssh://(?:[^/@]+@)?(?:github\.com|ssh\.github\.com:443)/)([^/]+/[^/]+?)(?:\.git)?/?", re.I)


def not_a_checkout(k, p: Project, named: str) -> str:
    """Why the folder a person named is not their own checkout of p, in plain words; "" when it is. On GitHub one of its remotes
    has to be p's repo; a project that is a folder here has to share commits with SIA's copy."""
    if not named:  # as a path it would be the folder the command is typed in
        return "The folder is empty text, as a shell variable that is not set gives it"
    folder = Path(named).resolve()
    if not os.path.isdir(folder):
        return f"There is no folder {folder}"
    if why := not_for_sia(k, folder):
        return why
    own = git_dir(folder)
    if git(own, "rev-parse", "--git-dir", ok=(0, 128))[0]:
        return f"{folder} is not a git repository. Name the folder that has .git in it"
    if not p.here:
        said = git(own, "config", "-z", "--get-regexp", r"^remote\..*\.url$", ok=(0, 1))[1].decode(errors="replace")
        remotes = [x.split("\n", 1) for x in said.split("\0") if "\n" in x]
        if any((m := GITHUB_URL.fullmatch(url)) and m[1].lower() == p.repo.lower() for _, url in remotes):
            return ""
        names = listed(key[len("remote."):-len(".url")] for key, _ in remotes)
        return ((f"No remote of {folder} ({names})" if names else f"{folder} has no remote that")
                + f" is {p.repo} on GitHub. If the folder is a checkout of it all the same, add one: "
                f"`git -C {shlex.quote(str(folder))} remote add github https://github.com/{p.repo}.git`")
    commits = []
    for whose, repo, ref in ((str(folder), own, "HEAD"),
                             (f"SIA's copy of {p.name}", local_copy(k, p.name), f"refs/heads/{p.branch}")):
        commit = git(repo, "rev-parse", "-q", "--verify", ref, ok=(0, 1, 128))[1].decode().strip()  # related() says whether it is there
        if not commit:
            return f"{whose} has no commit yet, so nothing shows that both are one project"
        commits.append(commit)
    with both(k, p, folder) as repo:
        return "" if related(repo, *commits) else unrelated(k, p, folder)


def unrelated(k, p: Project, folder: Path) -> str:
    """What to say of a folder when related() finds nothing that it shares with SIA's copy of p."""
    if _ends(git_dir(folder)):
        return (f"{folder} is a shallow clone, without the project's older commits, so nothing shows whether it is {p.name}. "
                f"Fetch them with `git -C {shlex.quote(str(folder))} fetch --unshallow` and do this again")
    if _start(k, p, folder):
        return (f"SIA's copy of {p.name} does not have the project's older commits, and {folder} has none of the newer ones, "
                "so nothing shows whether both are one project. If they are, fetch the newer ones with "
                f"`git -C {shlex.quote(str(folder))} fetch` and do this again")
    return f"{folder} shares no commit with SIA's copy of {p.name}, so it looks like another project"


def ignored(top: Path, folder: Path) -> bool:
    """Whether the git repository at top ignores the whole of folder, which need not be there yet. Which rules hold depends
    on whether a path is a folder on the disk, so git is asked in a work tree that has it, and the same .gitignore files."""
    below = folder.relative_to(top)
    with tempfile.TemporaryDirectory(prefix="sia-ignored-") as tmp:
        (Path(tmp) / below).mkdir(parents=True, exist_ok=True)
        for rules in (d / ".gitignore" for d in below.parents):
            if (top / rules).is_file():
                shutil.copyfile(top / rules, Path(tmp) / rules)
        return git(top / ".git", "check-ignore", "-q", "--", str(below), cwd=Path(tmp), work_tree=Path(tmp),
                   ok=(0, 1, 128))[0] == 0


@contextlib.contextmanager
def both(k, p: Project, src: Path):
    """A repository that has what the directory src and the Kernel's local repo of p have, as far back as the two know it: neither need
    have the other's commits."""
    own = git_dir(src)
    with _objects_of(own, local_copy(k, p.name), ends=_ends(own) + _start(k, p, src)) as repo:
        yield repo


def related(repo: Path, head: str, tip: str) -> bool:
    """Whether the commit head of a person's folder and tip of the Kernel's local repo share a commit, in the repo that both() gives, as
    two copies of one project do, and two projects made from one template."""
    if git(repo, "merge-base", head, tip, ok=(0, 1, 128))[0] == 0:
        return True
    # An older git (2.34) takes a commit that it cannot read for the end of the history; this stops there. That head is
    # not there at all, as in a partial clone, is no fault.
    git(repo, "rev-list", "--quiet", "--ignore-missing", head, tip)
    return False


def _start(k, p: Project, src: Path) -> str:
    """Where SIA's copy of p starts, as _ends() says it, when it lacks the project's older commits and the directory src does not
    have them either; else ""."""
    if not (ends := _ends(local_copy(k, p.name))):
        return ""
    with _objects_of(git_dir(src)) as objects:
        older = [f"{commit}^@" for commit in ends.split()]
        return "" if git(objects, "rev-list", "--quiet", "--no-walk", *older, ok=(0, 128))[0] == 0 else ends


@dataclass(frozen=True)
class Open:
    """Where a person has the branch open that SIA goes by: their folder, or another git worktree of it."""
    path: Path
    there: bool = True     # git finds that worktree at this place. One can be on a disk that is away, or be moved or deleted, and git still counts it
    rebased: bool = False  # a rebase that the branch is in stands still there, of it alone or of a whole stack (`git rebase --update-refs`). At its
                           # end git writes the branch itself, and fails when that is at another commit by then


def checked_out(folder: Folder) -> Open | None:
    """Where that branch is open; None for nowhere."""
    own, name = git_dir(folder.path), f"refs/heads/{folder.branch}"
    if not folder.aside:
        return None if own == folder.path else Open(folder.path)  # a bare repository has no files
    trees = [x.splitlines() for x in git(own, "worktree", "list", "--porcelain").split("\n\n") if x]
    mine, common = (Path(git(own, "rev-parse", of).removesuffix("\n")) for of in ("--absolute-git-dir", "--git-common-dir"))
    for at in (common, *common.glob("worktrees/*")):
        named = [at / x for x in ("rebase-merge/head-name", "rebase-apply/head-name", "rebase-merge/update-refs")]
        if any(name in x.read_text().splitlines() for x in named if x.is_file()):
            path = folder.path if at.samefile(mine) else Path(trees[0][0].removeprefix("worktree ")) if at == common else (
                at / (at / "gitdir").read_text().removesuffix("\n")).parent
            return Open(path, _is_at(path, common, "HEAD"), True)
    for said in trees:
        if f"branch {name}" in said:
            path = Path(said[0].removeprefix("worktree "))
            return Open(path, _is_at(path, common, name))
    return None


def _is_at(path: Path, common: Path, head: str) -> bool:
    """Whether the git worktree of that repository which has this open is at this place. Something else can stand there by now, and git, asked in a
    plain folder, answers for the repository around it."""
    code, said = git(path / ".git", "rev-parse", "--git-common-dir", "--symbolic-full-name", "HEAD", ok=(0, 128))
    theirs, _, there = os.fsdecode(said).removesuffix("\n").rpartition("\n")
    return code == 0 and there == head and Path(theirs).samefile(common)


def is_lost(folder: Folder, path: Path) -> bool:
    """Whether the git worktree of that folder which git knows at this place is there, and only does not find the folder any more, as after one of
    the two was moved."""
    with contextlib.suppress(OSError, UnicodeDecodeError):
        its = path / ".git"
        leads = path / its.read_text().removeprefix("gitdir: ").removesuffix("\n")
        known = Path(git(git_dir(folder.path), "rev-parse", "--git-common-dir").removesuffix("\n"), "worktrees", leads.name)
        return not leads.exists() and (known / (known / "gitdir").read_text().removesuffix("\n")).samefile(its)
    return False


class InTheWay(ConfigError):
    """What the person has at these paths is in no commit, or is locked, and what is to come would take its place."""
    def __init__(self, why: str, paths: Iterable[bytes]) -> None:
        super().__init__(why)
        self.paths = tuple(map(os.fsdecode, paths))

    def of(self, repo: Path, commit: str) -> bool:
        """Whether this commit is one that puts something there."""
        return any(x == path or x.startswith(f"{path}/") for path in changed(repo, f"{commit}^", commit) for x in self.paths)


class Halfway(ConfigError):
    """git had to stop in the middle, and part of what it was to bring is in the person's folder, as SIA cannot take it back now."""


def _their_git(folder: Path, *args: str, stdin: bytes = b"", index: str = "", who: dict[str, str] | None = None, lock: int | None = None) -> bytes:
    """A person's own git in their folder, by their settings: a filter such as that of Git LFS counts. No hook runs, as a hook can be a file of
    the project, and an agent wrote it. lock: what git holds too while it runs (_alone)."""
    env = {key: v for key, v in launcher.outside_env().items() if not key.startswith("GIT_")}
    # After two seconds git would tell how far it is. That would stand in front of what went wrong, and end git once SIA has been ended
    env["GIT_PROGRESS_DELAY"] = "1000000"
    try:
        done = subprocess.run(["git", "-C", str(folder), "-c", "core.hooksPath=/dev/null", *args], input=stdin, capture_output=True,
                              pass_fds=() if lock is None else (lock,),
                              env={**env, **({"GIT_INDEX_FILE": index} if index else {}), **(who or {})}, timeout=publish.GIT_TIMEOUT_SECONDS)
    except subprocess.TimeoutExpired:
        raise ConfigError(f"git did not finish within {publish.GIT_TIMEOUT_SECONDS} seconds") from None
    if done.returncode:
        raise ConfigError(f"git says: {brief(' '.join(done.stderr.decode(errors='replace').split()), 600)}")
    return done.stdout


def _in_their_git(folder: Path, name: str) -> Path:
    """Where the git of a person's folder keeps this."""
    return folder / os.fsdecode(_their_git(folder, "rev-parse", "--git-path", name).removesuffix(b"\n"))


def _index(folder: Path) -> dict[bytes, bytes]:
    """{path: its entry} in the index of a person's folder."""
    return {path: entry for entry, _, path in (x.partition(b"\t") for x in _their_git(folder, "ls-files", "-s", "-z").split(b"\0") if x)}


def _staged(folder: Path) -> dict[bytes, bytes]:
    """_index. ConfigError while a merge there is not over."""
    entries = _index(folder)
    heads = [x for name in ("MERGE_HEAD", "CHERRY_PICK_HEAD", "REVERT_HEAD") for x in ("--git-path", name)]
    halted = _their_git(folder, "rev-parse", *heads).splitlines()
    if any(not entry.endswith(b" 0") for entry in entries.values()) or any(os.path.exists(os.path.join(os.fsencode(folder), x)) for x in halted):
        raise ConfigError(f"A merge in {folder}, or something like it, is not over. `git status` there says how to finish it and how to end it. Do one of "
                          "the two, and then this again")
    return entries


def only_sia(folder: Folder) -> bool:
    """Whether nobody but SIA made a commit that the branch of this folder has, as where the person has no use for git. git ends at the first other
    one."""
    ours = f"<{github_channel.IDENTITY['GIT_COMMITTER_EMAIL']}>"
    others = "|".join(f"[^{x}]{ours[i + 1:]}$" for i, x in enumerate(ours))  # git has no word for all that do not end in it
    return not git(git_dir(folder.path), "rev-list", "-1", "--extended-regexp", f"--committer={others}", folder.at)


MOST_NEW = 500_000_000  # bytes


def save(folder: Path, may: Iterable[str], message: str) -> tuple[str, int]:
    """A commit of what a person changed in their folder since the last one: each file that is in that one, as it is now, and of the new ones
    those in may. But no link that leads out of there. (The commit, how many files changed in it), ("", 0) when nothing did. Their own git makes it,
    by its parts, which sign nothing and start no other work of git. ConfigError when it cannot: then no file and no branch changed."""
    run, at = functools.partial(_their_git, folder), functools.partial(os.path.join, os.fsencode(folder))
    _staged(folder)
    head = run("rev-parse", "HEAD").decode().strip()
    try:
        with tempfile.TemporaryDirectory(prefix="sia-save-") as tmp:
            index = str(Path(tmp) / "index")
            with contextlib.suppress(FileNotFoundError):  # theirs tells git which files changed since, and which to leave alone
                shutil.copy2(_in_their_git(folder, "index"), index)
            run("read-tree", "-i", "-m", head, index=index)
            had = set(run("ls-files", "-z", index=index).split(b"\0"))
            new = [x for x in map(os.fsencode, may) if x not in had and not x.endswith(b"/") and os.path.lexists(at(x))]
            if (size := sum(os.lstat(at(x)).st_size for x in new)) > MOST_NEW:
                raise ConfigError(f"{folder} has {size // 1_000_000} MB of new files, and SIA saves at most {MOST_NEW // 1_000_000} MB of them at once, so "
                                  "move away what the project does not need, or name it in .gitignore")
            run("add", "-u", index=index)
            if new:
                run("--literal-pathspecs", "add", "--pathspec-from-file=-", "--pathspec-file-nul", stdin=b"\0".join(new), index=index)
            tree = run("write-tree", index=index).decode().strip()
            comes = _between(folder, head, tree)[1]  # may has none of these, but one can stand where a file of the last commit was
            if out := [x for x, entry in comes.items() if entry.startswith(b"120000 ") and leads_out(os.fsdecode(run("cat-file", "blob", entry.split()[1])))]:
                _into(folder, dict.fromkeys(out), index)
                tree = run("write-tree", index=index).decode().strip()
    except OSError as e:
        raise ConfigError(f"SIA cannot save what is in {folder} ({e})") from None
    if not (files := changed(git_dir(folder), head, tree)):
        return "", 0
    named = all(run("config", "--default", "", "--get", key).strip() for key in ("user.name", "user.email"))
    who = {key: v for key, v in github_channel.IDENTITY.items() if not named or key.startswith("GIT_COMMITTER")}
    commit = run("commit-tree", tree, "-p", head, "-m", message, who=who).decode().strip()
    run("read-tree", "-i", "-m", tree)  # before the branch moves: cut off here it is all staged, and the next one makes the commit
    run("update-ref", "HEAD", commit, head)  # not when they made one themselves meanwhile
    return commit, len(files)


# While git brings something into a person's folder, the git of that folder has a folder of this name. In it is the file `what`, {"from": the commit
# that they were at, "to": the one that comes, "files": [each path that git is to write or to clear]}, and each file that stood at one of these
# paths, under the number of its path in that list. A number that is missing says that nothing stood there. Who finds this folder takes back what
# came, or finishes it (mend).
COMING = "sia-coming"


def _between(folder: Path, one: str, other: str) -> tuple[dict[bytes, bytes], dict[bytes, bytes]]:
    """{path: its entry in the index} of what differs between two commits, as the one has it and as the other does."""
    said = _their_git(folder, "diff-tree", "-r", "-z", "--no-renames", one, other).split(b"\0")
    was, comes = ({path: b"%s %s 0" % (x[mode], x[mode + 2]) for entry, path in zip(said[::2], said[1::2])
                   if (x := entry.lstrip(b":").split()) and int(x[mode], 8)} for mode in (0, 1))
    return was, comes


def _into(folder: Path, entries: dict[bytes, bytes | None], index: str = "") -> None:
    """These go into an index of a person's folder, or, with None, out of it."""
    _their_git(folder, "update-index", "-z", "--index-info", index=index,
               stdin=b"".join(b"%s\t%s\0" % (x or b"0 " + b"0" * 40, path) for path, x in entries.items()))


def _one_file(a: bytes | Path, b: bytes | Path) -> bool:
    """Whether the same file is at both paths."""
    return os.path.lexists(a) and os.path.lexists(b) and os.path.samestat(os.lstat(a), os.lstat(b))


def _alike(a: Path, b: Path) -> bool:
    """Whether two files are there that nobody can tell apart, as one and its copy."""
    if not (os.path.lexists(a) and os.path.lexists(b)):
        return False
    x, y = os.lstat(a), os.lstat(b)
    return stat.S_ISREG(x.st_mode) and (x.st_mode, x.st_size) == (y.st_mode, y.st_size) and a.read_bytes() == b.read_bytes()


def _is_locked(path: bytes) -> bool:
    """Whether the person locked this in the Finder. git can neither replace such a file nor write in such a folder."""
    return os.path.lexists(path) and bool(getattr(os.lstat(path), "st_flags", 0) & stat.UF_IMMUTABLE)


def forward(folder: Path, commit: str) -> None:
    """A person's folder goes forward to this commit, which has all that the folder has. Their own git does it (_their_git), as a filter makes
    files there. What is in no commit stays as it is, also what they only staged or what git ignores, and a file that they took away
    does not come back. ConfigError when it cannot: then nothing changed, but for Halfway. Before it, mend has to have been there."""
    run, staged, at = functools.partial(_their_git, folder), _staged(folder), functools.partial(os.path.join, os.fsencode(folder))
    head = run("rev-parse", "HEAD").decode().strip()
    was, comes = _between(folder, head, commit)
    deleted = set(run("ls-files", "-d", "-z").split(b"\0"))
    if away := {x for x in was.keys() & comes.keys() if x in deleted or x not in staged and not os.path.lexists(at(x))}:
        raise InTheWay(f"SIA changed {listed(map(os.fsdecode, sorted(away)))}, which your last commit has and your folder has no more. Commit that "
                       f"it is gone, or get it back with `git -C {shlex.quote(str(folder))} checkout HEAD -- <file>`, and do this again", away)
    with tempfile.TemporaryDirectory(prefix="sia-forward-") as tmp:
        index = str(Path(tmp) / "index")
        _into(folder, comes, index)
        already = comes.keys() - set(run("ls-files", "-m", "-z", index=index).split(b"\0"))  # as they are to come
    # A disk of a Mac finds a file under its name in other capitals too. So where only these change, the old file stands at the path that comes
    goes = {_normal(os.fsdecode(x)): at(x) for x in was.keys() - comes.keys()}
    renamed = {x for x in comes.keys() - was.keys() if (old := goes.get(_normal(os.fsdecode(x)))) and _one_file(at(x), old)}
    changed = set(run("diff", "--name-only", "--no-renames", "-z", "HEAD").split(b"\0"))
    # A file can take the place of a whole folder. Then what is in that folder and in no commit is theirs, and not the folder
    folders = {x for x in comes.keys() - was.keys() if os.path.isdir(at(x)) and not os.path.islink(at(x))}
    new = {x for x in run("--literal-pathspecs", "ls-files", "-o", "-z", "--", *folders).split(b"\0") if x} if folders else set()
    own = {x for x in {*was, *comes} - folders if staged.get(x) not in (was.get(x), comes.get(x)) or
           x not in already | renamed and (x not in was or x in changed) and os.path.lexists(at(x))}
    new, edited, why = new | (own - was.keys()), own & was.keys(), []
    if new:
        why.append(f"{listed(map(os.fsdecode, sorted(new)))} of yours {'is' if len(new) == 1 else 'are'} in no commit, and SIA's work puts "
                   + ("a file of its own there. Move it or rename it" if len(new) == 1 else "files of its own there. Move them or rename them"))
    if edited:
        why.append(f"SIA's work touches {listed(map(os.fsdecode, sorted(edited)))}, and what you changed there is in no commit yet. Commit that")
    if why:
        raise InTheWay(". ".join(why) + ", and do this again", new | edited)
    if os.path.lexists(lock := f"{_in_their_git(folder, 'index')}.lock"):  # their index follows at the end only, and then it would be late to hear of it
        raise ConfigError(f"Another program works with git in {folder} now, or was ended while it did. Once none does any more, delete {lock} if it is still "
                          "there, and do this again")
    paths = [x for x in {*was, *comes} - (already - renamed) if x not in was or os.path.lexists(at(x))]
    if locked := {x: it for x in paths for it in (at(x), os.path.dirname(at(x))) if _is_locked(it)}:
        names = sorted({os.fsdecode(it).removeprefix(f"{folder}/") for it in locked.values()})
        are, its = ("is", "it") if len(names) == 1 else ("are", "them")
        raise InTheWay(f"{listed(names)} {are} locked, and SIA's work changes {its}. In the Finder, choose Get Info for {its}, take away the tick at Locked, "
                       "and do this again", locked)
    for x in renamed:  # these are written after git is done (_follow), when nothing can be taken back. So a filter that fails is to fail now
        _as_git_writes(folder, os.fsdecode(x), comes[x])
    _bring(folder, {"from": head, "to": commit, "files": [*map(os.fsdecode, paths)]}, {n: at(x) for n, x in enumerate(paths) if x in was},
           {x: comes[x] for x in already | renamed})


def _bring(folder: Path, what: dict, old: dict[int, bytes], marked: dict[bytes, bytes]) -> None:
    """git brings that in (COMING). old: the files that stand at these paths, by the number of each. marked: where git finds something at a path that
    comes, and would take it for a change of the person, which is in its way. It is there as it comes, or it is the old file of a name that only gets
    other capitals: git takes that one away, and the new one is written after it (_follow). ConfigError as from forward."""
    coming, cannot = _in_their_git(folder, COMING), f"SIA cannot bring anything into {folder}"
    index = str(coming / "index")  # one of its own: git locks the index that it works on, and that lock stays when git is ended
    try:
        coming.mkdir()
        with _alone(folder, coming) as lock:
            try:
                for n, file in old.items():
                    _again(file, coming / str(n))
                shutil.copy2(_in_their_git(folder, "index"), index)
                _into(folder, marked, index)
                with open(coming / "new", "w") as f:
                    json.dump(what, f)
                    f.flush()
                    os.fsync(f.fileno())
                os.replace(coming / "new", coming / "what")
                with contextlib.suppress(OSError):  # its name too has to be on the disk before git begins. Not every disk can be asked for that
                    os.fsync(lock)
                _their_git(folder, "merge", "-q", "--ff-only", "--no-autostash", "--no-overwrite-ignore", what["to"], index=index, lock=lock)
            except (OSError, ConfigError, KeyboardInterrupt) as e:
                stopped = isinstance(e, KeyboardInterrupt)  # Ctrl-C ends git too
                failed = "You stopped it" if stopped else f"{cannot} ({e})" if isinstance(e, OSError) else str(e).rstrip(".")
                try:
                    back = _settle(folder, coming)
                except Halfway as half:
                    raise Halfway(f"{failed}. {half}") from None
                if is_before(git_dir(folder), what["to"], "HEAD"):  # git was at its end by then
                    return
                raise ConfigError(f"{failed}. SIA took back what had come by then. Once that is put right, do this again" if back and not stopped else
                                  failed) from None
            _settle(folder, coming)
    except OSError as e:
        raise ConfigError(f"{cannot} ({e})") from None


@contextlib.contextmanager
def _alone(folder: Path, coming: Path):
    """A lock on what is coming there. git gets it too, so it is held for as long as git is at work, also when SIA was ended meanwhile."""
    lock = os.open(coming, os.O_RDONLY)
    try:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise Halfway(f"What SIA brought into {folder} before is still coming in. Do this again in a minute. If SIA says the same then, restart "
                          "the computer first") from None
        except OSError:  # a network disk can have no lock for a folder
            pass
        yield lock
    finally:
        os.close(lock)


COPYING = ".sia-copying"  # what a file is called there until its copy is whole. One that was cut off would be taken for the person's


def _again(file: bytes | Path, to: Path) -> None:
    """This file at a second place too. A link is enough, as git puts a new file in the place of the old one, and never writes into that."""
    try:
        os.link(file, to, follow_symlinks=False)
    except FileExistsError:
        raise
    except OSError:  # that place is on another disk, or on one without such links
        shutil.copy2(file, to.parent / COPYING, follow_symlinks=False)
        os.replace(to.parent / COPYING, to)


def mend(folder: Path) -> int:
    """Where git was ended while it brought something into a person's folder, as when the computer went off: that is taken back, or finished when
    all of it had come. What the person changed since stays. How many files had to be put right. Halfway when it cannot."""
    coming = _in_their_git(folder, COMING)
    if not coming.is_dir():
        return 0
    with _alone(folder, coming):
        return _settle(folder, coming, ended=True)


def _settle(folder: Path, coming: Path, ended: bool = False) -> int:
    """mend, by the one who has the lock. ended: not right after git, so the computer can have gone off meanwhile."""
    said, done = coming / "what", 0
    try:
        if said.is_file():  # else git had not begun
            what = json.loads(said.read_text())
            was, comes = _between(folder, what["from"], what["to"])
            if is_before(git_dir(folder), what["to"], "HEAD"):  # the person can have made a commit on top of it since
                done = _follow(folder, coming, what, was, comes, ended)
            else:
                done = _take_back(folder, coming, what, comes)
            _on_the_disk(folder, what["files"])
        # In one step: with only some of its files it would say that nothing stood at the paths of the others. From here on it is rubbish, also what SIA
        # may not delete, as where a file came with a rule of the person against that
        coming.rename(coming.with_name(f"{COMING}-{time.time_ns()}"))
        for rubbish in coming.parent.glob(f"{COMING}-*"):
            shutil.rmtree(rubbish, ignore_errors=True)
    except ValueError:
        raise Halfway(f"SIA was cut off while it brought work into {folder}, and its note of what that was is damaged, so it cannot put that right by itself. "
                      f"Look whether your files are as you want them. The old ones are in {coming}, under numbers. Then move that folder to another place, "
                      "and do this again") from None
    except (OSError, ConfigError) as e:
        raise Halfway(f"SIA is not done with what it was bringing into {folder}: {str(e).rstrip('.')}. Put that right and do this again, and SIA goes on from "
                      f"there. What stood there before is in {coming}") from None
    return done


def _on_the_disk(folder: Path, paths: Iterable[str]) -> None:
    """What stands at these paths now is on the disk, and no longer only on its way there. os.sync() would wait for what every other program writes too."""
    files = {folder / x for x in paths}
    for x in (*files, *{file.parent for file in files}):
        try:
            open_now = os.open(x, os.O_RDONLY | os.O_NOFOLLOW)
        except OSError:  # it is gone, or a link
            continue
        try:
            os.fsync(open_now)
        except OSError as e:
            if e.errno in (errno.EIO, errno.ENOSPC, errno.EDQUOT):  # it is not there. Else this disk cannot be asked for that, as some in a network
                raise
        finally:
            os.close(open_now)


def _as_git_writes(folder: Path, path: str, entry: bytes) -> bytes:
    """What git writes at this path of a person's folder for this entry of an index. ConfigError when a filter of theirs fails."""
    how = ("blob",) if entry.startswith(b"120000 ") else ("--filters", f"--path={path}")  # git runs no filter for a link
    return _their_git(folder, "cat-file", *how, entry.split()[1].decode())


def _written(folder: Path, path: str, entry: bytes) -> bool | None:
    """Whether git put there what stands at this path of a person's folder, for this entry of an index: True for the whole file, False for one that was
    cut off, which is whole pages of its beginning. None for all else, also for another beginning: there a person took away the end."""
    here = folder / path
    if not os.path.lexists(here) or here.is_dir() and not here.is_symlink():
        return None
    there, whole = os.fsencode(os.readlink(here)) if here.is_symlink() else here.read_bytes(), _as_git_writes(folder, path, entry)
    return True if there == whole else False if whole.startswith(there) and len(there) % 4096 == 0 else None


def _lacks_end(folder: Path, path: str, entry: bytes, ended: bool) -> bool:
    """Whether this file is missing, or, ended, was cut off (_written)."""
    try:
        size = os.lstat(folder / path).st_size
    except FileNotFoundError:
        return True
    except NotADirectoryError:  # the person has a file now where its folder was
        return False
    return ended and size % 4096 == 0 and _written(folder, path, entry) is False


def _follow(folder: Path, coming: Path, what: dict, was: dict[bytes, bytes], comes: dict[bytes, bytes], ended: bool) -> int:
    """The person's own index has what git brought in, but where they staged something meanwhile. And each file that is missing is written, as git
    leaves out a new name that differs only in its capitals. ended: also one that was cut off, as the disk did not have all of it when the computer went
    off. Not what they took back since, in a commit and on the disk. How many files that were."""
    run, now, away, done = functools.partial(_their_git, folder), _index(folder), set(), 0
    # What git leaves out of the folder, as after `git sparse-checkout`. Without that mark it would read as deleted
    with contextlib.suppress(ConfigError):  # that index can be damaged when the computer went off. Nothing else is only in it
        away = {x[2:] for x in run("ls-files", "-t", "-z", index=str(coming / "index")).split(b"\0") if x.startswith(b"S ") and x[2:] in comes}
    since = {os.fsencode(x) for x in changed(git_dir(folder), what["to"], "HEAD")} - away
    otherwise = set(run("ls-files", "-m", "-z").split(b"\0")) if since else since  # on the disk than in their index
    back = {x for x in since - otherwise if now.get(x) == was.get(x) and (x in was) == os.path.lexists(folder / os.fsdecode(x))}
    _into(folder, {x: comes.get(x) for x in {*was, *comes} - back if now.get(x) == was.get(x)})
    if away:
        run("update-index", "-z", "--skip-worktree", "--stdin", stdin=b"\0".join(away))
    for path in sorted(what["files"], key=lambda path: not path.endswith(".gitattributes")):  # these first: they say how git writes the others
        x = os.fsencode(path)
        if x in comes and x not in away | back and now.get(x) in (was.get(x), comes[x]) and _lacks_end(folder, path, comes[x], ended):
            (folder / path).unlink(missing_ok=True)
            run("checkout-index", "-z", "--stdin", stdin=x)
            done += 1
    return done


def _take_back(folder: Path, coming: Path, what: dict, comes: dict[bytes, bytes]) -> int:
    """Each file is as it was before git began, but where the person has something of their own by now. How many had to be put right. What goes wrong
    with one holds up no other."""
    since, wrong = changed(git_dir(folder), what["from"], "HEAD"), []  # they made a commit of these as they are
    paths = {folder / path: (path, coming / str(n)) for n, path in enumerate(what["files"]) if path not in since}

    def came(here: Path) -> bool:
        """Whether git put there what is there."""
        path, before = paths[here]
        entry = comes.get(os.fsencode(path))
        if entry is None or _one_file(here, before) or _alike(here, before):  # else git's filter is asked, which can be the one that failed
            return False
        return _written(folder, path, entry) is not None

    def take_away(here: Path) -> bool:
        here.unlink()
        with contextlib.suppress(OSError):  # there is something else in that folder
            os.removedirs(here.parent)
        return True

    def put_back(here: Path) -> bool:
        with contextlib.suppress(FileNotFoundError, NotADirectoryError):  # of one that was ended here before
            (here.parent / COPYING).unlink()
        if here in came_in:
            here.unlink()
        if here.is_dir() and not here.is_symlink() and any(_normal(os.fsdecode(x)).startswith(_normal(f"{paths[here][0]}/")) for x in comes):
            for made, _, _ in os.walk(here, topdown=False):  # by git, for what comes
                with contextlib.suppress(OSError):
                    os.rmdir(made)
            if here.is_dir():
                raise ConfigError(f"{here} is a folder now, and a file of yours was there")
        if os.path.lexists(here):
            return False
        with contextlib.suppress(FileExistsError, NotADirectoryError):  # the person has something else at its place by now
            here.parent.mkdir(parents=True, exist_ok=True)
            _again(paths[here][1], here)
        return True

    def tried(do: Callable[[Path], bool], here: Path) -> bool:
        try:
            return do(here)
        except (OSError, ConfigError) as e:
            wrong.append(e)
            return False
    came_in = {here for here in paths if tried(came, here)}  # of all, before any changes: one can be the .gitattributes that says how git wrote the others
    old = [here for here, (_, before) in paths.items() if os.path.lexists(before)]
    # A file that came can stand in the place of a folder that comes back, so it goes first
    done = sum(tried(take_away, here) for here in came_in.difference(old)) + sum(tried(put_back, here) for here in old)
    if wrong:
        raise wrong[0]
    return done


def _ends(repo: Path) -> str:
    """The oldest commits of a shallow repository, one on each line; "" for one that has its whole history."""
    shallow = Path(git(repo, "rev-parse", "--git-path", "shallow").removesuffix("\n"))
    return shallow.read_text() if shallow.is_file() else ""


@contextlib.contextmanager
def _objects_of(*repos: Path, ends: str = ""):
    """An empty repository that reads the objects of these, and nothing before the commits in ends. A person's own is not asked
    about what it may lack: a partial clone would fetch it."""
    with tempfile.TemporaryDirectory(prefix="sia-objects-") as tmp:
        repo = Path(tmp)
        git(repo, "init", "-q", "--bare")
        (repo / "objects" / "info" / "alternates").write_text(
            "".join(git(x, "rev-parse", "--git-path", "objects") for x in repos))
        if ends:
            (repo / "shallow").write_text(ends)
        yield repo


def reachable(k, a: dict) -> bool:
    """Can this project Run's repo be reached now: git can list the refs, GitHub's API answers (neither fetches
    anything), and one can tell whether SIA may write there. That it may not is an answer: the delivery then says so.
    The dispatcher asks before it resumes by itself a project Run that paused because it could not connect or tell
    (ADR-0033)."""
    try:
        p = project(a)
        gh = channel(k, p)
        project_refs(k, p, gh)
        gh.must_be_private()
    except desks.NotPrivate as e:
        return e.public
    except Exception:  # noqa: BLE001 - anything wrong counts as not connected
        return False
    return True


def missing_branch(branch: str, refs) -> str:
    """When this branch is missing but the repo is not empty, say why; with no problem (it exists, or the
    repo really is empty), an empty string."""
    if not refs or f"refs/heads/{branch}" in refs:
        return ""
    heads = sorted(x[len("refs/heads/"):] for x in refs if x.startswith("refs/heads/"))
    return f"branch {branch} does not exist; the repo has {listed(heads) or 'other refs, but no branch'}"


def fetch(k, p: Project, gh) -> str | None:
    """The target branch's head now (fetched into the Kernel's mirror). None when the repo has no ref at all (a really
    empty repo).
    With other refs but no registered branch, raise NoBranch: it must not count as an empty repo and get an orphan
    starting commit pushed."""
    refs = project_refs(k, p, gh)
    if not refs:
        return None
    problem = missing_branch(p.branch, refs)
    if problem:
        raise NoBranch(problem)
    repo = mirror(k, p)
    url, auth = gh.git_remote()
    git(repo, *auth, "fetch", "-q", "--no-tags", "--update-shallow", url,
        f"+refs/heads/{p.branch}:refs/remotes/origin/{p.branch}", network=True)
    return git(repo, "rev-parse", f"refs/remotes/origin/{p.branch}").strip()


def tree_of(repo: Path, commit: str | None) -> str:
    return git(repo, "rev-parse", f"{commit}^{{tree}}").strip() if commit else EMPTY_TREE


FILE_MODES = ("100644", "100755", "120000")  # a file, a program and a symbolic link, as git keeps them


def mode_of(repo: Path, commit: str, path: str) -> str:
    """How git keeps this path in that commit of a repository or a person's folder, such as 100755; "" when it does not."""
    return git(git_dir(repo), "ls-tree", "--full-tree", commit, "--", path, ok=(0, 128))[1].decode(errors="replace").partition(" ")[0]


def files_in(repo: Path, commit: str) -> list[str]:
    """The path of every file in that commit of a repository or a person's folder."""
    return [path for *_, path in _entries(git_dir(repo), commit)]


def text_of(repo: Path, commit: str, path: str) -> str | None:
    """This file of that commit; None when it is not there."""
    code, said = git(git_dir(repo), "cat-file", "blob", f"{commit}:{path}", ok=(0, 128))
    return None if code else said.decode(errors="replace")


def text_behind(repo: Path, commit: str, path: str) -> str | None:
    """text_of, and of a link the file of that commit that it leads to. None when it leads to no file there."""
    head, _, said = git(git_dir(repo), "cat-file", "--batch", "--follow-symlinks", stdin=f"{commit}:{path}\n", binary=True).partition(b"\n")
    found = re.fullmatch(rb"[0-9a-f]+ blob ([0-9]+)", head)
    return said[:int(found[1])].decode(errors="replace") if found else None


def _entries(repo: Path, tree: str) -> list[tuple[str, str, str]]:
    """Every entry in the tree (mode, object id, path), all the way down."""
    out = []
    for rec in git(repo, "ls-tree", "-r", "-z", "--full-tree", tree).split("\0"):
        if rec:
            meta, path = rec.split("\t", 1)
            mode, _, sha = meta.split()
            out.append((mode, sha, path))
    return out


def _safe_rel(path: str) -> bool:
    parts = path.split("/")
    return bool(path) and not path.startswith("/") and all(
        x not in ("", ".", "..") and not is_own(x) for x in parts)


def _normal(path: str) -> str:
    """Whether two paths are the same on a disk that ignores case and Unicode composition (macOS APFS): the same after
    normalizing."""
    return unicodedata.normalize("NFC", unicodedata.normalize("NFD", path).casefold())


def collisions(paths) -> list[str]:
    """Paths that would overwrite each other on disk: any directory or file level with the same name after normalizing
    but a different spelling, or one name both a file and a directory."""
    seen: dict[str, tuple[str, bool]] = {}  # normalized path: (the original spelling, whether it is a directory)
    bad = set()
    for path in paths:
        parts = path.split("/")
        for i in range(1, len(parts) + 1):
            part, is_dir = "/".join(parts[:i]), i < len(parts)
            key = _normal(part)
            if key not in seen:
                seen[key] = (part, is_dir)
            elif seen[key] != (part, True) or not is_dir:  # only "the same directory" may appear again
                bad |= {seen[key][0], part}
    return sorted(bad)


# The tree's paths themselves cannot go on disk (a name the file system refuses, a clash, a parent that is not a
# directory...): a retry does not help. Anything else (a full disk and the like) is raised as usual.
_PATH_ERRORS = {errno.EILSEQ, errno.EINVAL, errno.ENAMETOOLONG, errno.EEXIST, errno.ENOTDIR, errno.EISDIR,
                errno.ELOOP, errno.ENOENT}


def _place(target: Path, root: str, path: str, mode: str, content: bytes) -> None:
    os.makedirs(target.parent, exist_ok=True)
    if os.path.realpath(target.parent) != os.path.join(root, os.path.dirname(path)).rstrip("/"):
        raise BadTree(f"the parent of {listed([path])} in the tree is not a plain directory")
    if mode == "160000":
        os.mkdir(target)
    elif mode == "120000":
        os.symlink(content, os.fsencode(target))  # fails if the target name exists, so nothing is overwritten
    else:  # only create new, never write through an existing symbolic link
        fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, "wb") as f:
            f.write(content)
            os.fchmod(fd, 0o755 if mode == "100755" else 0o644)


def export(repo: Path, tree: str, dest: Path) -> None:
    """Put a tree from the mirror into the directory dest byte for byte and mode for mode (dest must not exist yet):
    plain files, the executable bit and symbolic links as they are;
    submodule entries become empty directories. No git archive or checkout, so .gitattributes (export-ignore, line
    ends, filters) has no effect.
    This runs outside the sandbox: it checks the whole tree's paths first, then writes; it only creates new files and
    never follows symbolic links, so it cannot write outside dest."""
    entries = _entries(repo, tree)
    for _, _, path in entries:
        if not _safe_rel(path):
            raise BadTree(f"the tree has an unsafe path {listed([path])}")
    clash = collisions([path for _, _, path in entries])
    if clash:
        raise BadTree(f"the tree has paths that differ only in case or Unicode form and would overwrite each other on disk ({listed(clash)})")
    dest.mkdir(parents=True)
    blobs = [sha for mode, sha, _ in entries if mode != "160000"]
    data = git(repo, "cat-file", "--batch", stdin="\n".join(blobs) + "\n", binary=True) if blobs else b""
    contents, pos = {}, 0
    for sha in blobs:
        nl = data.index(b"\n", pos)
        header = data[pos:nl].split()
        size = int(header[2])
        contents[sha] = data[nl + 1:nl + 1 + size]
        pos = nl + 1 + size + 1
    root = os.path.realpath(dest)
    for mode, sha, path in entries:
        try:
            _place(dest / path, root, path, mode, contents.get(sha, b""))
        except (OSError, ValueError) as e:
            if isinstance(e, OSError) and e.errno not in _PATH_ERRORS:
                raise
            raise BadTree(f"{listed([path])} in the tree cannot go on disk ({getattr(e, 'strerror', None) or e})") from None


def is_own(name: str) -> bool:
    """The only names in a project Run that are not project content: .git and .sia (in any case). The candidate stored
    as a tree, the reviewer's review copy and the work copy fingerprint
    all use this one rule (ADR-0025): the reviewer sees every changed path in the tree that is pushed."""
    return _normal(name) in (".git", ".sia")  # names the disk treats as the same (.SIA, or .sia spelled with a long s) count too


def ignore_own(_dir: str, names: list[str]) -> set[str]:
    return {n for n in names if is_own(n)}


# What a tool makes anew in any project, as .gitignore takes it. New files of it are no part of a change, also where the project does not name it: a
# check command that installs what it needs leaves thousands of them.
MADE = ("node_modules/", ".venv/", "__pycache__/", ".DS_Store", ".next/", ".gradle/", "DerivedData/")
_BY_NOBODY = ("__pycache__/", ".DS_Store")  # no person puts a file there, so one that moved is made anew at its new place


def made_by_tools(tracked: Iterable[str]) -> list[str]:
    """Those of MADE that hold for a project with these files. Where it has files under such a name, a new one there can be one of them that moved."""
    own = {part for path in tracked for part in path.split("/")}
    return [x for x in MADE if x in _BY_NOBODY or x.rstrip("/") not in own]


def by_nobody(path: str) -> bool:
    """Whether this path of a project is a file that a tool makes and no person puts there (_BY_NOBODY): one in a folder
    __pycache__, or one called .DS_Store. A committed one stays as the base tree has it, or gone when it is gone."""
    folders = {x[:-1] for x in _BY_NOBODY if x.endswith("/")}
    names = {x for x in _BY_NOBODY if not x.endswith("/")}
    parts = path.split("/")
    return parts[-1] in names or bool(folders & set(parts[:-1]))


def rules_for(made: Iterable[str], root: Path, paths: Iterable[str]) -> list[str]:
    """What leaves each of these out, as lines of .gitignore. Where a .gitignore among these paths of root takes back something of such a name with
    a !, it alone decides from there down: git takes nothing back from a folder that is left out as a whole."""
    rules = {x: x for x in made}
    for path in paths:
        at, _, name = path.rpartition("/")
        if name == ".gitignore" and os.path.isfile(root / path) and not os.path.islink(root / path):  # git reads none that is a link
            lines = (root / path).read_text("utf-8-sig", "surrogateescape").splitlines()
            back = {part for x in lines if x.startswith("!") for part in x[1:].strip().split("/")}
            for x in rules:
                if x.rstrip("/") in back:
                    rules[x] += f"\n!{at and exactly(at)}/**/{x}"
    return [*rules.values()]


def exactly(path: str) -> str:
    """The pattern of .gitignore for this one path. ? is any one letter, and stands for a line break, which no pattern can have."""
    return "/" + re.sub(r"[\r\n]", "?", re.sub(r"[\\*?\[]| $", r"\\\g<0>", path))


def leaves_out(rules: list[str], file: Path) -> tuple[str, str]:
    """What tells git to go by these rules. file: where to write them."""
    file.write_text("".join(f"{x}\n" for x in rules), "utf-8", "surrogateescape")
    return "-c", f"core.excludesFile={file}"


def _ignored(repo: Path, copy: Path, dirs: list[str], made: tuple[str, str]) -> set[str]:
    """The ones in these directories that the project's own .gitignore ignores, or that a tool makes (leaves_out)."""
    # A leading ./ keeps a name that starts with a colon from reading as special pathspec syntax.
    _, out = git(repo, *made, "check-ignore", "--no-index", "-z", "--stdin", cwd=copy, work_tree=copy,
                  stdin="".join(f"./{d}\0" for d in dirs), ok=(0, 1))
    return {x[2:] for x in out.decode(errors="surrogateescape").split("\0") if x}


def _copy_candidate(repo: Path, src: Path, copy: Path, tracked, made: Callable[[Iterable[str]], tuple[str, str]]) -> dict[str, str]:
    """Copy src level by level into copy, and return {path: "file" / "link" / "odd"} (names exactly as spelled on disk).
    A directory that is ignored and holds no tracked file (node_modules and the like) is not copied at all; pipes,
    sockets and the like are skipped, and their paths stay in the result as "odd" (occupied, but not copiable);
    symbolic links are not followed."""
    holding = {"/".join(p.split("/")[:i]) for p in tracked for i in range(1, p.count("/") + 1)}
    above: set[str] = set()  # the .gitignore files on the way down

    def closed(dirs: list[str]) -> set[str]:
        above.update(x for d in dirs if os.path.isfile(copy / (x := f"{d.rpartition('/')[0]}/.gitignore".lstrip("/"))))
        return _ignored(repo, copy, dirs, made(above)) - holding
    return zone_copy.copy_tree(src, copy, skip=is_own, closed=closed)


def _hash_files(repo: Path, root: Path, paths: list[str]) -> dict[str, str]:
    """Store a batch of files as they are (no filters) in the mirror: {path: object id}."""
    plain = [p for p in paths if "\n" not in p and "\r" not in p]  # --stdin-paths reads by line and also eats a trailing CR
    out = {}
    if plain:  # a leading ./ keeps a name that starts with a quote from reading as an escape
        shas = git(repo, "hash-object", "-w", "--no-filters", "--stdin-paths", cwd=root,
                    stdin="".join(f"./{p}\n" for p in plain)).split()
        out = dict(zip(plain, shas, strict=True))
    for p in paths:
        if p not in out:
            out[p] = git(repo, "hash-object", "-w", "--no-filters", "--", p, cwd=root).strip()
    return out


def stage(repo: Path, src: Path, base_tree: str = EMPTY_TREE) -> str:
    """Store the src directory as a tree in the mirror and return the tree id. The index is first read as base_tree:
    tracked files stay tracked (even if .gitignore matches them);
    only new files that the project's own .gitignore ignores, or that a tool makes, stay out. A tracked file that a tool
    makes and no person puts there (by_nobody) keeps the entry of the base tree, unless it is gone. Files are stored as they are (--no-filters),
    modes are only executable or not, and symbolic links are stored as links.
    src is first copied into the Kernel's own temporary directory, so git never runs in a directory the instance
    holds."""
    with tempfile.TemporaryDirectory(prefix="sia-project-") as tmp:
        copy = Path(tmp) / "tree"
        index = Path(tmp) / "index"
        git(repo, "read-tree", base_tree, index=index)
        tracked = {}
        for rec in git(repo, "ls-files", "-z", "-s", index=index).split("\0"):
            if rec:
                meta, path = rec.split("\t", 1)
                tracked[path] = meta.split()[0]
        names = made_by_tools(tracked)

        def made(paths: Iterable[str]) -> tuple[str, str]:
            return leaves_out(rules_for(names, copy, paths), Path(tmp) / "made")
        found = _copy_candidate(repo, src, copy, tracked, made)
        live = {path for path, what in found.items() if what != "odd"}
        new = [x for x in git(repo, *made(found), "ls-files", "-z", "--others", "--exclude-standard", index=index,
                               cwd=copy, work_tree=copy).split("\0") if x]
        info, keep = [], []
        for path, mode in tracked.items():
            if mode == "160000" or not _safe_rel(path):
                continue  # submodule entries and the Kernel's own directories: as in the base
            if by_nobody(path):
                if path not in found:
                    info.append(f"0 {'0' * 40}\t{path}")
                continue  # as the base has it, also when the Run changed it, made it a link or left a pipe or socket there
            if path in live:
                keep.append(path)
            else:
                info.append(f"0 {'0' * 40}\t{path}")
        keep += [x for x in new if x not in tracked and x in live and _safe_rel(x)]
        return _write(repo, index, info + _rows(repo, copy, keep))


def _rows(repo: Path, root: Path, paths: Iterable[str]) -> list[str]:
    """What update-index --index-info takes for these files and links of root, once they are stored in repo as they are."""
    links = {x: os.readlink(root / x) for x in paths if os.path.islink(root / x)}
    shas = _hash_files(repo, root, [x for x in paths if x not in links])
    for path, target in links.items():
        shas[path] = git(repo, "hash-object", "-w", "--no-filters", "--stdin", stdin=os.fsencode(target)).strip()
    return [f"{'120000' if x in links else '100755' if is_program(root / x) else '100644'} {shas[x]}\t{x}" for x in paths]


def _write(repo: Path, index: Path, rows: list[str]) -> str:
    """The tree of this index once these rows are in it."""
    if rows:
        git(repo, "update-index", "-z", "--index-info", index=index, stdin="\0".join(rows) + "\0")
    return git(repo, "write-tree", index=index).strip()


def store(folder: Path, paths: Iterable[str]) -> str:
    """The tree of these files of a person's folder, in the repository there, as they are: no filter that the folder names runs, and nothing
    that is staged there comes along."""
    with tempfile.TemporaryDirectory(prefix="sia-tree-") as tmp:
        return _write(git_dir(folder), Path(tmp) / "index", _rows(git_dir(folder), folder, paths))


def is_program(file: Path) -> bool:
    """Whether git would keep that this file can be run."""
    return bool(os.lstat(file).st_mode & 0o111)


def put(repo: Path, root: Path, paths: list[str]) -> str:
    """Store these plain files of the directory root, which is the Kernel's own, as they are in a tree of repo; return its id.
    A name that git does not take, such as .GIT, is a ConfigError: with --index-info git would leave that file out without a word."""
    shas = _hash_files(repo, root, paths)
    rows = [f"{'100755' if is_program(root / x) else '100644'},{shas[x]},{x}" for x in paths]
    with tempfile.TemporaryDirectory(prefix="sia-tree-") as tmp:
        index = Path(tmp) / "index"
        git(repo, "update-index", "--add", *(x for row in rows for x in ("--cacheinfo", row)), index=index)
        return git(repo, "write-tree", index=index).strip()


def candidate_tree(k, a: dict, src: Path) -> str:
    """The tree stored from src (the work copy, or a copy the Kernel holds) as this Run's candidate."""
    return stage(mirror(k, project(a)), src, start_tree(k, a))


def start_tree(k, a: dict) -> str:
    """The tree that this Run started from. A candidate_tree that is the same one changes nothing."""
    return tree_of(mirror(k, project(a)), a["project"]["base_commit"])


def merge_trees(repo: Path, base: str, ours: str, theirs: str) -> tuple[str, list[str]]:
    """Merge ours' changes against base onto theirs in the mirror (git merge-tree, keeping modes and symbolic links).
    Return (the merged tree, the paths that do not merge); when they do not merge, the tree keeps the conflict marks."""
    if not _git_can_merge(repo):
        return _merge_trees_old_git(repo, base, ours, theirs)
    code, out = git(repo, "merge-tree", "--write-tree", "-z", "--name-only", "--no-messages",
                     f"--merge-base={base}", ours, theirs, ok=(0, 1))
    parts = out.decode(errors="surrogateescape").split("\0")
    return parts[0], ([x for x in parts[1:] if x] if code == 1 else [])


def git_is(repo: Path, major: int, minor: int) -> bool:
    """Whether git is at least this version; servers often have 2.34."""
    m = re.search(r"(\d+)\.(\d+)", git(repo, "version"))
    return bool(m) and (int(m[1]), int(m[2])) >= (major, minor)


def _git_can_merge(repo: Path) -> bool:
    return git_is(repo, 2, 40)  # merge-tree --merge-base


def _merge_trees_old_git(repo: Path, base: str, ours: str, theirs: str) -> tuple[str, list[str]]:
    """A three-way merge for an old git: only in the index, never in a working tree, ignoring .gitattributes. Renames
    are not detected: renamed and changed counts as no merge."""
    with tempfile.TemporaryDirectory(prefix="sia-project-merge-") as tmp:
        index, conflicts = Path(tmp) / "index", []
        git(repo, "read-tree", "-i", "-m", "--aggressive", base, ours, theirs, index=index)
        stages: dict[str, dict[int, tuple[str, str]]] = {}
        for row in git(repo, "ls-files", "-u", "-z", index=index).split("\0"):
            if row:
                head, path = row.split("\t", 1)
                mode, sha, n = head.split()
                stages.setdefault(path, {})[int(n)] = (mode, sha)
        settled = {x for x in git(repo, "ls-files", "-z", index=index).split("\0") if x} - stages.keys()
        kept: dict[str, tuple[str, str]] = {}
        for path, at in stages.items():
            was, mine, yours = at.get(1), at.get(2), at.get(3)
            keep = mine or yours
            if was in (mine, yours):  # read-tree leaves these as well, where a file takes the place of a folder or the other way round
                keep = yours if mine == was else mine
            elif mine and yours and mine[0].startswith("100") and yours[0].startswith("100"):
                clean, sha = _merge_blobs(repo, Path(tmp), was, mine, yours)
                keep = (yours[0] if was is None or mine[0] == was[0] else mine[0], sha)
                if not clean:
                    conflicts.append(path)
            else:
                conflicts.append(path)
            if keep:
                kept[path] = keep
        for path in stages:
            parts, keep = path.split("/"), kept.get(path)
            if keep and (any(x.startswith(path + "/") for x in settled | kept.keys()) or any("/".join(parts[:i]) in settled for i in range(1, len(parts)))):
                conflicts += [path] * (path not in conflicts)
                keep = None
            rows = f"0 {'0' * 40}\t{path}\0" + (f"{keep[0]} {keep[1]} 0\t{path}\0" if keep else "")
            git(repo, "update-index", "-z", "--index-info", stdin=rows, index=index)
        return git(repo, "write-tree", index=index).strip(), sorted(conflicts)


def _merge_blobs(repo: Path, tmp: Path, base, mine, yours) -> tuple[bool, str]:
    """(Whether it merged, the merged content.) What does not merge keeps conflict marks; a binary that does not merge
    keeps the implementer's version."""
    files = []
    for name, entry in (("ours", mine), ("base", base), ("theirs", yours)):
        files.append(tmp / name)
        files[-1].write_bytes(git(repo, "cat-file", "blob", entry[1], binary=True) if entry else b"")
    code, out = git(repo, "merge-file", "-p", "-L", "ours", "-L", "base", "-L", "theirs", *map(str, files),
                     ok=tuple(range(256)))
    if code > 127:
        return False, mine[1]
    return code == 0, git(repo, "hash-object", "-w", "--no-filters", "--stdin", stdin=out).strip()


# ====================================================================== three things a candidate must not hold

def changed(repo: Path, base_tree: str, tree: str) -> set[str]:
    return {x for x in git(repo, "diff-tree", "-r", "-z", "--name-only", "--no-renames", base_tree, tree).split("\0")
            if x}


def leads_out(target: str) -> bool:
    """Whether a link to this can lead somewhere else than down from the folder that it is in. SIA works on no project with one (tree_problems)."""
    return target.startswith("/") or ".." in target.split("/")


def tree_problems(repo: Path, tree: str) -> str:
    """What the first version does not support anywhere in the tree (whoever added it): paths that overwrite each
    other, symbolic links whose target holds .. or starts with /, submodules. An empty string when there is none."""
    entries = _entries(repo, tree)
    problems = []
    clash = collisions([path for _, _, path in entries])
    if clash:
        problems.append(f"has paths that differ only in case or Unicode form and would overwrite each other on disk ({listed(clash)})")
    links = []
    for mode, sha, path in entries:
        if mode == "120000":
            if leads_out(os.fsdecode(git(repo, "cat-file", "blob", sha, binary=True))):
                links.append(path)
    if links:
        problems.append(f"has symbolic links whose target starts with / or holds .. ({listed(sorted(links))}): "
                        "the first version allows only links that point down inside the repo")
    subs = sorted(path for mode, _, path in entries if mode == "160000" or path == ".gitmodules")
    if subs:
        problems.append(f"has submodules ({listed(subs)}): they would make the Kernel fetch other repos")
    return "; ".join(problems)


def shape_problems(repo: Path, base_tree: str, tree: str) -> str:
    """What a tree to deliver must not hold: changes under .github/ against base_tree; anything tree_problems lists in
    the whole tree. The reason in plain words, or an empty string."""
    github = sorted(c for c in changed(repo, base_tree, tree) if _normal(c.split("/", 1)[0]) == ".github")
    problems = []
    if github:
        problems.append(f"changed files under .github/ ({listed(github)}): a branch the Kernel pushes triggers the project repo's"
                        " GitHub Actions, and workflows can use the project repo's secrets, so SIA does not change them")
    rest = tree_problems(repo, tree)
    return "; ".join([*problems, *([rest] if rest else [])])


def project(a: dict) -> Project:
    pr = a["project"]
    return Project(pr["name"], pr["repo"], pr["branch"], tuple(pr["check"]))
