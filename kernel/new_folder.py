"""What SIA finds in a folder that it has not seen before (protected Kernel).

`look` says what a first commit of it would hold and what SIA leaves out, and changes nothing there. `make` makes that commit, once the
person said yes. `found_check` finds the command that seems to test a project.
"""

from __future__ import annotations

import json
import os
import re
import shlex
import tempfile
from collections.abc import Callable, Collection, Iterable
from dataclasses import dataclass
from fnmatch import fnmatchcase
from pathlib import Path
from typing import NamedTuple

from kernel import launcher, project_tree
from kernel.limits import ConfigError
from kernel.records import brief


LARGE = 50_000_000  # bytes
SHOWN = 20          # how many of those that stay out a program is told by name


class Out(NamedTuple):
    """What stays out of the first commit."""
    path: str  # from the folder; with a / at its end for a folder
    why: str   # a key of WHY


class _Rule(NamedTuple):
    lines: str  # as .gitignore takes it
    why: str


# Why something stays out, of one and of more, and what to do when {} is to go in all the same. In this order they are told.
WHY = {"secret": ("it can hold a secret", "they can hold secrets", "the AI may read {}, give it another name"),
       "large": ("it is larger than 50 MB", "they are larger than 50 MB", "the project needs {}, make it smaller"),
       "link": ("it is a link that leads out of its folder", "they are links that lead out of their folders",
                "the project needs {}, put a copy of what it leads to in its place"),
       "made": ("a tool makes it anew", "tools make them anew", "")}
_SECRET = [_Rule(x, "secret") for x in (
    "*.env\n!example.env\n!sample.env\n!template.env", ".env", ".env.*\n!.env.example\n!.env.sample\n!.env.template", ".envrc", "*.pem", "*.key", "*.ppk",
    "*.p12", "*.pfx", "*.jks", "*.keystore", "*.kdbx", "id_rsa*", "id_dsa*", "id_ecdsa*", "id_ed25519*", "credentials*.json", "service-account*.json",
    "serviceAccount*.json", "client_secret*.json", "secrets.json", "secrets.y*ml", "*.tfstate", "*.tfstate.*", ".git-credentials", ".netrc", ".npmrc",
    ".pypirc", ".ssh/", ".aws/", ".gnupg/")]
_MADE_BY_A_TOOL = ("pyvenv.cfg", "CACHEDIR.TAG")  # each stands in a folder that a tool made, whatever that is called


@dataclass(frozen=True)
class Holds:
    """What the first commit of a folder would hold."""
    paths: tuple[str, ...]  # each file, from the folder. One with a / at its end is a git repository of its own (repository)
    bytes: int
    out: tuple[Out, ...]
    rules: tuple[str, ...]  # those of SIA's patterns that keep these out

    @property
    def repository(self) -> str:
        """A git repository of its own in the folder, which a commit would hold as a submodule. "" for none."""
        return next((x.rstrip("/") for x in self.paths if x.endswith("/")), "")

    def for_a_program(self) -> dict:
        return {"files": len(self.paths), "bytes": self.bytes, "more": len(self.out[SHOWN:]),
                "out": [{"path": project_tree.show(x.path), "why": x.why} for x in self.out[:SHOWN]]}

    def told(self) -> str:
        """For a person at a terminal who is to say yes."""
        said = [f"The first commit would have {_files(self.paths)}"]
        for why, (one, more, _) in WHY.items():
            if names := [x.path for x in self.out if x.why == why]:
                said.append(f"SIA leaves out {_named(names)}, as {more if names[1:] else one}")
        if self.out:
            it = "them" if self.out[1:] else "it"
            said.append(f"Git leaves {it} out later too, as SIA names {it} in .gitignore")
        return f"{'. '.join(said)}. SIA goes by the names of files. If another one holds something that the AI should not read, name it in .gitignore first."

    def left_out(self, there: Collection[str]) -> str:
        """For a Run that works without them. there: the files of the last commit, which go in as they are now, whatever they are called. Nobody misses
        what a tool makes anew."""
        said = []
        if own := [x for x in self.paths if x.endswith("/")]:
            said.append(f"New files in {_named(own)} stay out, as {'these are git repositories' if own[1:] else 'it is a git repository'} of "
                        f"{'their' if own[1:] else 'its'} own. If they belong to the project, move the hidden folder .git out of there")
        for why, (one, more, wish) in WHY.items():
            if wish and (names := [x.path for x in self.out if x.why == why and x.path not in there]):
                said.append(f"{_named(names)} {'stay' if names[1:] else 'stays'} out, as {more if names[1:] else one}. "
                            f"If {wish.format('one of them' if names[1:] else 'it')}")
        return ". ".join(said)

    def made(self, folder: Path) -> str:
        """For anybody, once that commit is there."""
        said = f"The first commit of {folder} has {_files(self.paths)}."
        return said + (f" {_named(x.path for x in self.out)} stayed out, and .gitignore names {'them' if self.out[1:] else 'it'}." if self.out else "")


def _files(paths: tuple[str, ...]) -> str:
    return f"{len(paths) or 'no'} file{'s' * (len(paths) != 1)}"


def _named(paths: Iterable[str]) -> str:
    names = [brief(project_tree.show(x), 80) for x in paths]
    names = names if len(names) < 7 else [*names[:5], f"{len(names) - 5} more"]
    return " and ".join(filter(None, (", ".join(names[:-1]), names[-1])))


def _git(repo: Path, *args: str, **how):
    """The Kernel's git, which reads the names in a person's folder as their own git does: on a Mac an accent is one letter however the disk
    has it, and a capital letter makes no other name."""
    mac = ("-c", "core.precomposeUnicode=true", "-c", "core.ignorecase=true") if launcher.SYSTEM == "darwin" else ()
    return project_tree.git(repo, *mac, *args, **how)


def look(folder: Path) -> Holds:
    """ConfigError when SIA may not read all of it. What the person's git leaves out already is not told. What their .gitignore says of a name
    counts more than SIA's patterns."""
    if os.path.islink(folder / ".gitignore"):
        raise ConfigError(f"{folder / '.gitignore'} is a link, and git does not follow that one. Put the file itself in its place")
    try:
        with tempfile.TemporaryDirectory(prefix="sia-first-commit-") as tmp:
            repo = Path(tmp)
            _git(repo, "init", "-q", "--bare")
            (repo / "info").mkdir(exist_ok=True)
            # Not dist and not build: they can be the only copy of what somebody wrote.
            first = [*_SECRET, *(_Rule(x, "made") for x in project_tree.MADE)]
            goes, stays = _parted(repo, folder, first)
            made = (x.rpartition("/")[::2] for x in (*goes, *stays))
            all_rules = [*_SECRET, *(_Rule(x, "made") for x in project_tree.rules_for(project_tree.MADE, folder, goes)),
                         *(_Rule(f"{project_tree.exactly(at)}/", "made") for at, name in made if at and name in _MADE_BY_A_TOOL),
                         *(_Rule(project_tree.exactly(x), "large") for x in goes if os.lstat(folder / x).st_size > LARGE),
                         *(_Rule(project_tree.exactly(x), "link") for x in goes
                           if os.path.islink(folder / x) and project_tree.leads_out(os.readlink(folder / x)))]
            if all_rules != first:
                goes, stays = _parted(repo, folder, all_rules)
            out = sorted((Out(path, rule.why) for path, rule in stays.items() if rule), key=lambda x: [*WHY].index(x.why))
            used = {*stays.values()}
            rules = tuple(x.lines for x in dict.fromkeys(all_rules) if x in used)
            if closed := [x for x in goes if not (os.path.islink(folder / x) or os.access(folder / x, os.R_OK))]:
                raise ConfigError(f"{project_tree.listed(closed)} cannot be opened")
            new = [".gitignore"] if rules and not os.path.lexists(folder / ".gitignore") else []
            size = sum(os.lstat(folder / x).st_size for x in goes) + (len(_ignore(rules)) if rules else 0)
            return Holds((*new, *goes), size, tuple(out), rules)
    except (OSError, ConfigError) as e:
        raise ConfigError(f"SIA cannot read all of {folder}: {e}. Make that readable, or name it in .gitignore when your project does not need it") from None


def _parted(repo: Path, folder: Path, rules: Iterable[_Rule]) -> tuple[list[str], dict[str, _Rule | None]]:
    """The files that a commit of the folder would take in, and what stays out, each with the rule that keeps it out, None for one of the
    person's own. repo: an empty repository somewhere else, whose rules count less than each .gitignore of the folder."""
    everywhere, own = project_tree.ignores(folder)
    at, theirs = repo / "info/exclude", ("-c", f"core.excludesFile={everywhere}")
    at.write_bytes(os.fsencode("".join(f"{x.lines}\n" for x in rules)) + own)
    said = _git(repo, *theirs, "status", "--porcelain", "-z", "--untracked-files=all", "--ignored=matching", cwd=folder, work_tree=folder, whole=True).split("\0")
    goes, stays = ([x[3:] for x in said if x.startswith(mark)] for mark in ("??", "!!"))
    # A leading ./ keeps a name that starts with a colon from reading as special pathspec syntax.
    _, why = _git(repo, *theirs, "check-ignore", "-v", "-z", "--stdin", cwd=folder, work_tree=folder, stdin="".join(f"./{x}\0" for x in stays), ok=(0, 1))
    of_line, fields = [x for x in rules for _ in x.lines.split("\n")], os.fsdecode(why).split("\0")
    return goes, {path[2:]: of_line[int(line) - 1] if source == str(at) and int(line) <= len(of_line) else None
                  for source, line, path in zip(fields[::4], fields[1::4], fields[3::4])}


def _ignore(rules: tuple[str, ...]) -> bytes:
    """What .gitignore gets."""
    first = "# SIA left these out of the first commit: secrets, large files, links that lead out of their folder, and what a tool makes anew"
    return os.fsencode("\n".join((first, *rules, "")))


def make(folder: Path, holds: Holds) -> None:
    """The first commit of this folder, as look found it. ConfigError when it cannot be made. A run that was cut off is finished by the next one:
    the branch, which makes it a folder with a commit, comes last."""
    own = folder / ".git"
    try:
        if holds.rules:  # first, as it is what can fail: then nothing has changed
            with open(folder / ".gitignore", "r+b", 0, opener=lambda path, flags: os.open(path, flags | os.O_CREAT | os.O_NOFOLLOW, 0o644)) as f:
                mark, theirs = re.fullmatch(rb"(\xef\xbb\xbf)?(.*)", f.read(), re.S).groups(b"")  # git passes over that mark only as the first bytes
                f.seek(0)
                f.write(mark + _ignore(holds.rules) + (b"\n" + theirs if theirs else b""))  # the last line that fits a name decides, so theirs
        if not os.path.lexists(own):
            _git(own, "init", "-q", "-b", "main", cwd=folder)
            if launcher.SYSTEM == "darwin":  # git writes this itself only where nobody told it how to read names (_git)
                _git(own, "config", "core.precomposeUnicode", "true")
        tree = project_tree.store(folder, holds.paths)
    except OSError as e:
        raise ConfigError(f"The first commit of {folder} cannot be made ({e})") from None
    commit, branch = _git(own, "commit-tree", tree, "-m", "First commit").strip(), _git(own, "symbolic-ref", "HEAD").strip()
    _git(own, "read-tree", tree)
    if not project_tree.move_refs(own, [f"create {branch} {commit}"]):
        raise ConfigError(f"Something else is at work in {folder}, or made a commit there meanwhile. Do this again")


# ====================================================================== the command that tests a project

# The file that a project of this kind has, what tests it, and what one of its files is called when there are tests. Those of Rust stand in the code.
_BY_FILE = {"Cargo.toml": ("cargo test --workspace", r"\.rs$"), "go.mod": ("go test ./...", r"_test\.go$"), "Package.swift": ("swift test", r"^Tests/.*\.swift$")}
_LOCKED = {"package-lock.json": "npm ci && {}npm test", "pnpm-lock.yaml": "pnpm install --frozen-lockfile && {}pnpm test",
           "yarn.lock": "yarn install --frozen-lockfile && {}yarn test"}
_NO_TEST = ("echo", "printf", "true", ":", "exit")  # npm init writes echo "Error: no test specified" && exit 1
_ENDS_WELL = re.compile(r"(\|\||;)\s*(true|:|exit 0|echo\b[^;&|]*)\s*$")  # whatever came before it
_NEVER_ENDS = re.compile(r"\bng test\b(?!.*--watch=false)|--watch(All)?\b(?!=false)|\b(ava|mocha|tsc|vitest)\b.*\s-w\b|\bvitest (watch|dev)\b|"
                         r"\bkarma start\b(?!.*--single-run)|\bnodemon\b|\bcypress open\b|--ui\b")
_ASKS_FOR_CI = re.compile(r"\b(react-scripts|craco|react-app-rewired) test\b")  # without that word it waits for changes

# Folders that hold what is not the project's own, or that what runs tests passes over.
_PASSED_OVER = re.compile(r"(^|/)(\.[^/]*|build|dist|node_modules|vendor|venv)/")
_MOST = 40  # how many files with tests are read. On GitHub each takes about half a second

_Files = dict[str, None]  # each of the project's, by its path, in the order of their names
_Read = Callable[[str], str | None]
_Has = Callable[[str], bool]


def found_check(files: Iterable[str], read: _Read, has: _Has) -> tuple[str, str] | None:
    """The command that seems to test a project, and the file that it goes by. It is a guess, and the person judges it. None when nothing seems to,
    and when this one can be seen to test nothing, to hide a failure, never to end, or to miss some of the tests. files: all that the project has.
    read: the text of this one. has: whether this program is there for the tests."""
    ours = dict.fromkeys(sorted(x for x in files if not _PASSED_OVER.search(x)))
    return _of_npm(ours, read) or _of_make(ours, read) or _of_python(ours, read, has) or next(
        ((command, file) for file, (command, tests) in _BY_FILE.items() if file in ours and any(re.search(tests, x) for x in ours)), None)


def _tests_nothing(line: str) -> bool:
    """Whether this line of a shell ends the same when a test fails: it only says something, or its last command makes it good."""
    if _ENDS_WELL.search(project_tree.unquoted(line)):
        return True
    first = True
    words = shlex.shlex(line, posix=True, punctuation_chars=True)
    words.whitespace_split = True
    try:
        for word in words:
            if set(word) <= set(";&|()"):
                first = True
            elif first and word not in _NO_TEST:
                return False
            else:
                first = False
    except ValueError:  # it goes on in the next line, or no shell can read it
        return False
    return True


def _of_npm(files: _Files, read: _Read) -> tuple[str, str] | None:
    package = json.loads(read("package.json") or "{}") if "package.json" in files else {}
    scripts = package.get("scripts") or {}
    test = scripts.get("test")
    for _ in range(3) if test else ():  # it can run another one by its name, and that one a third
        test = re.sub(r"\b(?:npm|pnpm|yarn|bun) run ([\w:.-]+)", lambda m: scripts.get(m[1], m[0]), test)
    if not test or _tests_nothing(test) or _NEVER_ENDS.search(test):
        return None
    needs = package.get("dependencies") or package.get("devDependencies")
    command = next((command for file, command in _LOCKED.items() if file in files), "npm install && {}npm test" if needs else "{}npm test")
    return command.format("CI=true " if _ASKS_FOR_CI.search(test) else ""), "package.json"


def _of_make(files: _Files, read: _Read) -> tuple[str, str] | None:
    file = next((x for x in ("GNUmakefile", "makefile", "Makefile") if x in files), "")
    always, needed, works, there = set(), {}, set(), {x.partition("/")[0].lower() for x in files}
    for names, needs, lines in re.findall(r"^([^\s#:=][^#:=\n]*):(?![:=]*=):?([^\n]*)((?:\n(?:\t[^\n]*| *(?:#[^\n]*)?(?=\n)))*)", file and read(file) or "", re.M):
        needs, _, line = needs.partition("#")[0].partition(";")
        if names.strip() == ".PHONY":
            always |= {*needs.split()}
        for x in names.split():
            needed.setdefault(x, set()).update(() if "=" in needs else needs.split())
        if any(map(_can_fail, (line, *lines.split("\n")))):
            works |= {*names.split()}
    while more := {x for x, needs in needed.items() if x not in works and any(n in works or n not in needed for n in needs)}:
        works |= more
    # Where a file or folder has the name of the target, make takes it for made and does nothing.
    return next(((f"make {x}", file) for x in ("test", "check") if x in works and (x in always or x not in there)), None)


def _can_fail(line: str) -> bool:
    """Whether this line of a recipe does something that make looks at the end of."""
    how, what = re.fullmatch(r"([\s@+-]*)(.*)", line).groups()
    return "-" not in how and not _tests_nothing(what)


# What installs a Python project's packages, by the file that names them all: the program, and what it runs before the tests.
_PYTHON_LOCKED = {"uv.lock": ("uv", ""), "poetry.lock": ("poetry", "poetry install"), "Pipfile.lock": ("pipenv", "pipenv sync --dev")}


def _of_python(files: _Files, read: _Read, has: _Has) -> tuple[str, str] | None:
    if not any(re.fullmatch(r"[^/]*\.py|pyproject\.toml|setup\.cfg|tox\.ini|pytest\.ini|requirements[^/]*\.txt|tests?/.*\.py", x) for x in files):
        return None  # it is no Python project, or one of several in a folder, and the command is for the top
    lists = sorted((x for x in files if re.fullmatch(r"requirements([^/]*|/[^/]*)\.txt", x)), key=len)
    says = {x: read(x) or "" for x in (*lists, *(x for x in ("pyproject.toml", "setup.cfg", "tox.ini") if x in files))}
    where = next((x for x, text in says.items() if re.search(r"^[^#;\n]*\bpytest\b", text, re.M)), None) or next(
        (x for x in files if x.rpartition("/")[2] in ("pytest.ini", "conftest.py")), None)
    hold_tests, unit = [x for x in files if re.fullmatch(r"(.*/)?(test[^/]*|[^/]*_test)\.py", x)], []
    for file in [] if where else hold_tests[:_MOST]:
        style = _style(file.rpartition("/")[2], read(file) or "")
        if style == "pytest":
            where = file
            break
        unit += [file] if style else []
    if where:
        tests = ["-m pytest"]
    else:
        starts = [*dict.fromkeys(_start(x, files) for x in unit)]
        if not unit or len(hold_tests) > _MOST or len(starts) > 3 or "manage.py" in files and starts != [""]:  # Django begins at the top only
            return None
        tests = ["manage.py test"] if "manage.py" in files else [f"-m unittest discover -s {shlex.quote(x)}" if x else "-m unittest" for x in starts]
        where = unit[0]
    setup = says.get("pyproject.toml", "")
    needs = ["-r requirements.txt"] if "requirements.txt" in lists else ["."] if "setup.py" in files or re.search(
        r"^(dependencies\s*=\s*\[\s*[^\s\]]|\[tool\.poetry\.dependencies\])", setup, re.M) or "[project]" in setup and any(
        x.startswith("src/") for x in files) else []
    if tests == ["-m pytest"] and where != "requirements.txt":
        needs.append(f"-r {shlex.quote(where)}" if where in lists else "pytest")
    tool, first = next((x for file, x in _PYTHON_LOCKED.items() if file in files and has(x[0])), ("", ""))
    python = f"{tool} run python" if tool else ".venv/bin/python" if needs else "python3"
    first = first if tool else f"python3 -m venv .venv && .venv/bin/pip install -q {' '.join(needs)}" if needs else ""
    return " && ".join(filter(None, (first, *(f"{python} {x}" for x in tests)))), where


def _start(file: str, files: _Files) -> str:
    """The folder that unittest has to begin at to find this file, "" for the top: it goes only into folders that are packages."""
    at = file.rpartition("/")[0]
    while at and f"{at}/__init__.py" in files:
        at = at.rpartition("/")[0]
    return at


def _style(name: str, text: str) -> str:
    """What finds and runs the tests in this Python file; "" where neither of the two finds one."""
    if not re.search(r"^\s*(async )?def test", text, re.M):
        return ""
    if re.fullmatch(r"test\w*\.py", name) and "TestCase" in text and not re.search(r"^(async )?def test|^(import|from) pytest\b", text, re.M):
        return "unittest"
    return "pytest" if re.fullmatch(r"test_.*|.*_test\.py", name) else ""
