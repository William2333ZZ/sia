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
from collections.abc import Callable, Iterable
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


# Why something stays out, of one and of more. In this order they are told.
WHY = {"secret": ("it can hold a secret", "they can hold secrets"), "large": ("it is larger than 50 MB", "they are larger than 50 MB"),
       "made": ("a tool makes it anew", "tools make them anew")}
# Not dist and not build: they can be the only copy of what somebody wrote.
_RULES = (
    *(_Rule(x, "secret") for x in (
        "*.env\n!example.env\n!sample.env\n!template.env", ".env", ".env.*\n!.env.example\n!.env.sample\n!.env.template", ".envrc", "*.pem", "*.key", "*.ppk",
        "*.p12", "*.pfx", "*.jks", "*.keystore", "*.kdbx", "id_rsa*", "id_dsa*", "id_ecdsa*", "id_ed25519*", "credentials*.json", "service-account*.json",
        "serviceAccount*.json", "client_secret*.json", "secrets.json", "secrets.y*ml", "*.tfstate", "*.tfstate.*", ".git-credentials", ".netrc", ".npmrc",
        ".pypirc", ".ssh/", ".aws/", ".gnupg/")),
    *(_Rule(x, "made") for x in project_tree.MADE))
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
        for why, (one, more) in WHY.items():
            if names := [x.path for x in self.out if x.why == why]:
                said.append(f"SIA leaves out {_named(names)}, as {more if names[1:] else one}")
        if self.out:
            it = "them" if self.out[1:] else "it"
            said.append(f"Git leaves {it} out later too, as SIA names {it} in .gitignore")
        return f"{'. '.join(said)}. SIA goes by the names of files. If another one holds something that the AI should not read, name it in .gitignore first."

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
    """ConfigError when it cannot be read. What the person's git leaves out already is not told. What their .gitignore says of a name counts
    more than SIA's patterns."""
    try:
        with tempfile.TemporaryDirectory(prefix="sia-first-commit-") as tmp:
            repo = Path(tmp)
            _git(repo, "init", "-q", "--bare")
            (repo / "info").mkdir(exist_ok=True)
            goes, stays = _parted(repo, folder, _RULES)
            made = (x.rpartition("/")[::2] for x in (*goes, *stays))
            more = [*(_Rule(f"{_exactly(at)}/", "made") for at, name in made if at and name in _MADE_BY_A_TOOL),
                    *(_Rule(_exactly(x), "large") for x in goes if os.lstat(folder / x).st_size > LARGE)]
            if more:
                goes, stays = _parted(repo, folder, [*_RULES, *more])
            out = sorted((Out(path, rule.why) for path, rule in stays.items() if rule), key=lambda x: [*WHY].index(x.why))
            used = {*stays.values()}
            rules = tuple(x.lines for x in dict.fromkeys((*_RULES, *more)) if x in used)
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


def _exactly(path: str) -> str:
    """The pattern for this one path. ? is any one letter, and stands for a line break, which no pattern can have."""
    return "/" + re.sub(r"[\r\n]", "?", re.sub(r"[\\*?\[]| $", r"\\\g<0>", path))


def _ignore(rules: tuple[str, ...]) -> bytes:
    """What .gitignore gets."""
    return os.fsencode("\n".join(("# SIA left these out of the first commit: secrets, large files, and what a tool makes anew", *rules, "")))


def make(folder: Path, holds: Holds) -> None:
    """The first commit of this folder, as look found it. ConfigError when it cannot be made. A run that was cut off is finished by the next one:
    the branch, which makes it a folder with a commit, comes last."""
    own = folder / ".git"
    try:
        if not os.path.lexists(own):
            _git(own, "init", "-q", "-b", "main", cwd=folder)
            if launcher.SYSTEM == "darwin":  # git writes this itself only where nobody told it how to read names (_git)
                _git(own, "config", "core.precomposeUnicode", "true")
        if holds.rules:
            with open(folder / ".gitignore", "r+b", 0, opener=lambda path, flags: os.open(path, flags | os.O_CREAT | os.O_NOFOLLOW, 0o644)) as f:
                mark, theirs = re.fullmatch(rb"(\xef\xbb\xbf)?(.*)", f.read(), re.S).groups(b"")  # git passes over that mark only as the first bytes
                f.seek(0)
                f.write(mark + _ignore(holds.rules) + (b"\n" + theirs if theirs else b""))  # the last line that fits a name decides, so theirs
        tree = project_tree.store(folder, holds.paths)
    except OSError as e:
        raise ConfigError(f"The first commit of {folder} cannot be made ({e})") from None
    commit, branch = _git(own, "commit-tree", tree, "-m", "First commit").strip(), _git(own, "symbolic-ref", "HEAD").strip()
    _git(own, "read-tree", tree)
    if not project_tree.move_refs(own, [f"create {branch} {commit}"]):
        raise ConfigError(f"Something else is at work in {folder}, or made a commit there meanwhile. Do this again")


# ====================================================================== the command that tests a project

_BY_FILE = {"Cargo.toml": "cargo test", "go.mod": "go test ./...", "Package.swift": "swift test"}
_LOCKED = {"package-lock.json": "npm ci && npm test", "pnpm-lock.yaml": "pnpm install --frozen-lockfile && pnpm test",
           "yarn.lock": "yarn install --frozen-lockfile && yarn test"}

_Names = Callable[[str], list[str]]
_Read = Callable[[str], str | None]


def found_check(names: _Names, read: _Read) -> tuple[str, str] | None:
    """The command that seems to test a project, and the file or folder that says so; None when nothing does. names: what is in this folder of the
    project, "" for its top, with a / at the end of a folder's. read: the text of this file, None when it is not there."""
    top = names("")
    return _of_npm(top, read) or _of_make(top, read) or _of_python(top, names, read) or next(
        ((command, file) for file, command in _BY_FILE.items() if file in top), None)


def _of_npm(top: list[str], read: _Read) -> tuple[str, str] | None:
    package = json.loads(read("package.json") or "{}") if "package.json" in top else {}
    test = (package.get("scripts") or {}).get("test")
    if not test or "no test specified" in test:  # what npm init writes there
        return None
    needs = package.get("dependencies") or package.get("devDependencies")
    return next((command for file, command in _LOCKED.items() if file in top), "npm install && npm test" if needs else "npm test"), "package.json"


def _of_make(top: list[str], read: _Read) -> tuple[str, str] | None:
    text = (read("Makefile") or "") if "Makefile" in top else ""
    targets = {x for m in re.finditer(r"^([^\s#:=][^#:=\n]*):(?![:=]*=)", text, re.M) for x in m[1].split()}
    return next(((f"make {x}", "Makefile") for x in ("test", "check") if x in targets), None)


def _of_python(top: list[str], names: _Names, read: _Read) -> tuple[str, str] | None:
    tests = names("tests") if "tests/" in top else []
    lists = sorted((x for x in top if fnmatchcase(x, "requirements*.txt")), key=lambda x: x != "requirements.txt")
    settings = [x for x in ("pyproject.toml", "setup.cfg", "tox.ini") if x in top]
    says = next((x for x in (*lists, *settings) if re.search(r"\bpytest\b", read(x) or "")), None)
    says = says or next((x for x in ("pytest.ini", "conftest.py") if x in top), "tests/conftest.py" if "conftest.py" in tests else None)
    if says and "requirements.txt" in lists:
        # Where that list lacks pytest itself, the command could not start without more.
        more = "" if says == "requirements.txt" else f" -r {shlex.quote(says)}" if says in lists else " pytest"
        return f"python3 -m venv .venv && .venv/bin/pip install -q -r requirements.txt{more} && .venv/bin/python -m pytest", says
    if says:
        return "python3 -m pytest", says
    at_top, package = [x for x in top if fnmatchcase(x, "test*.py")], "__init__.py" in tests
    # From the top unittest goes only into folders that are packages.
    forms = [*(["python3 -m unittest"] if at_top or package else []),
             *(["python3 -m unittest discover -s tests"] if not package and any(fnmatchcase(x, "test*.py") for x in tests) else [])]
    return (" && ".join(forms), at_top[0] if at_top else "tests/") if forms else None
