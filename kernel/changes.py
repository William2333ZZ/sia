"""What a finished change changed (protected Kernel): `sia changes`, for a person and, with --json, for a program such as SIA's
page.

The Kernel keeps what each Run delivered: of SIA's own part the version that the Run made and the one before it
(kernel/versions.py), of a project the commit in the Kernel's own copy of it (kernel/project_flow.py). git compares the two, and
its answer is read here. A Run's working copy is never read: agents write in it, and it does not stay.

An agent wrote the lines and the names of the files. What nobody can see in them, and what a terminal obeys, is written out
(kernel_line.visible), for a program too: a page would show it no better.
"""

from __future__ import annotations

import json
import re
import tempfile
from collections.abc import Iterator
from dataclasses import asdict, dataclass
from pathlib import Path

from kernel import desks, kernel_line, merge, project_tree, runs, status, version_flow
from kernel.limits import ConfigError

FILES = 100                 # that are told one by one. The others are counted
LINES, CHARS = 500, 30_000  # of one file's diff, whichever comes first
ALL_CHARS = 300_000         # of all the diffs together
DELIVERED, WAITS = 2, 1     # its change is in; its finished change waits for the person

# Of what git writes above a file's lines, only this is told: that it became a program or a link, or is no longer one.
_MODE = re.compile(r"^(?:(?:old|new) mode \d+|(?:new|deleted) file mode (?!100644$)\d+)$", re.M)


class Nothing(Exception):
    """There is no change to show, and the message says why."""

    def __init__(self, why: str, code: int = runs.EXIT_OK) -> None:
        super().__init__(why)
        self.code = code


@dataclass(frozen=True)
class File:
    path: str
    how: str           # "new", "changed" or "deleted"
    plus: int | None   # lines that came in. None, as minus is then: the file is not text
    minus: int | None
    diff: str | None   # what _MODE finds, and then the lines as git writes them, from the first @@. None: not text, and no such line
    cut: bool          # the diff goes on


def command(k, which: str, as_json: bool) -> tuple[int, str]:
    """`sia changes <Order or Run>`: the exit code, and what to print."""
    a, files, code, why = {}, [], runs.EXIT_OK, ""
    try:
        a = _run(k, which)
        files = list(_files(_compared(k, a)))
    except Nothing as e:
        code, why = e.code, str(e)
    except ConfigError as e:  # git could not do it, or not in time
        code, why = runs.EXIT_FAILED, kernel_line.visible(str(e))
    if not as_json:
        return code, why or _text(k, a, files)
    return code, json.dumps({"run": a.get("id"), "order": desks.show(a) or None, "files": [asdict(f) for f in files[:FILES]],
                             "more": len(files[FILES:]), **({"why": why} if why else {})}, ensure_ascii=False)


# ====================================================================== the Run, and what it delivered

def _run(k, which: str) -> dict:
    """The Run that `sia status` tells about. But of an Order it is the last one that delivered it, else the last one whose
    finished change waits for the person, and only then the last one."""
    attempts, at = k.runs.all(), desks.parse(which) if desks.TARGET.fullmatch(which) else None
    if on_it := [a for a in attempts if a["id"] == which or at and desks.where(a) == at]:
        return max(on_it, key=lambda a: (_stands(k, a), a["number"]))
    same_number = next((a for a in attempts if at == (desks.SIA, a["number"])), None)
    if same_number is None:
        code, why = status.one(k, which)
        raise Nothing(why, code)
    if order := status.of_order(k, at):
        raise Nothing(f"{order}\n\nRun {at[1]} is about something else: `sia changes {same_number['id']}`")
    return same_number


def _stands(k, a: dict) -> int:
    """DELIVERED, WAITS or 0, by the Kernel's own record: whether a person merged a pull request since, only GitHub knows."""
    if at := a.get("project") or a.get("kernel_line"):
        if at.get("merged") or at.get("installed"):
            return DELIVERED
        return WAITS if at.get("pr") and runs.is_succeeded(a) else 0
    return DELIVERED if version_flow.version_of(k, a) else 0


def _compared(k, a: dict) -> bytes:
    """What git says of this Run's change (_said)."""
    run, project, kernel = f"Run {a['number']}", a.get("project"), a.get("kernel_line") or {}
    if kernel.get("pr"):
        repo = (k.config.raw().get("github") or {}).get("repo")
        raise _nothing(a, f"{run} made a change to SIA's Kernel. Its pull request shows it: {_address(repo, kernel['pr'])}")
    if runs.unfinished(a):
        raise _nothing(a, f"{run} is not over yet, so there is no change to show. `sia status {a['id']}` says where it stands.")
    if not _stands(k, a):
        raise _nothing(a, f"{run} failed, so nothing was delivered. `sia status {a['id']}` says why." if runs.is_failed(a) else
                       f"{run} was given up, so nothing was delivered." if runs.is_abandoned(a) else f"{run} ended without a change.")
    if kernel:
        raise _nothing(a, f"{run} changed SIA's Kernel, and no pull request shows the change.")
    if project:
        for repo in (project_tree.mirror_at(k, project["name"]), project_tree.local_copy(k, project["name"])):
            if (said := _said(repo, f"{project['head']}^", project["head"])) is not None:
                return said
        local = (k.config.raw().get("github") or {}).get("kind") == "local"
        raise _nothing(a, f"SIA's own copy of {project['name']} does not have what {run} changed any more." + (
            "" if local else f" Its pull request may still show it: {_address(project['repo'], project['pr'])}"))
    store, number = version_flow.store(k), version_flow.version_of(k, a)
    old, new = store.tree(store.meta(number)["parent"]), store.tree(number)
    if not (old.is_dir() and new.is_dir()):
        raise _nothing(a, f"The files of version {number}, or of the one before it, are not in this home any more.")
    was, now = merge.files(old), merge.files(new)
    changed = merge.changed(was, now) | {x for x in was.keys() & now.keys()
                                         if project_tree.is_program(old / x) != project_tree.is_program(new / x)}
    with tempfile.TemporaryDirectory(prefix="sia-changes-") as tmp:
        repo = Path(tmp)
        project_tree.git(repo, "init", "-q", "--bare")
        return _said(repo, *(project_tree.put(repo, tree, sorted(changed & has.keys())) for tree, has in ((old, was), (new, now))))


def _nothing(a: dict, why: str) -> Nothing:
    return Nothing(f"{status.about(a)}: {why}")


def _address(repo: str, number: int) -> str:
    return f"https://github.com/{repo}/pull/{number}"


# ====================================================================== what git says of it

def _said(repo: Path, old: str, new: str) -> bytes | None:
    """How each file differs between two commits or trees, then in how many lines, then its diff. None when one is not there."""
    # No .gitattributes may call a file no text, or have another program show it. git reads none in a bare repository, except that
    # versions 2.43 to 2.45 take the one in its HEAD when they are not told of another tree.
    code, out = project_tree.git(repo, "-c", f"attr.tree={project_tree.EMPTY_TREE}", "diff-tree", "-r", "-z", "--raw", "--numstat", "-p",
                                 "--no-renames", "--no-ext-diff", "--no-textconv", old, new, ok=(0, 128))
    return None if code else out


def _files(said: bytes) -> Iterator[File]:
    rows, _, diffs = said.partition(b"\0\0")
    fields = rows.decode("utf-8", "surrogateescape").split("\0")
    n, left = len(fields) // 3, ALL_CHARS  # first two fields for how each file changed, then one for its lines
    parts = iter(re.split(rb"^diff --git ", diffs, flags=re.M)[1:])
    for i in range(n):
        how, (plus, minus, path) = fields[2 * i][-1], fields[2 * n + i].split("\t", 2)
        # A file that became a link has two parts: the old one goes, and the new one comes.
        diff, cut = _first_lines("\n".join(filter(None, (_hunks(next(parts)) for _ in range(2 if how == "T" else 1)))), min(CHARS, left))
        left -= len(diff)
        yield File(kernel_line.visible(project_tree.show(path)).replace("\n", "\\n").replace("\t", "\\t"),
                   {"A": "new", "D": "deleted"}.get(how, "changed"),
                   *((None, None, diff or None, cut) if plus == "-" else (int(plus), int(minus), diff, cut)))


def _hunks(part: bytes) -> str:
    """One part of what git writes, without the lines above it that say the file's name again."""
    head, at, lines = part.decode("utf-8", "backslashreplace").partition("\n@@ ")
    return "\n".join([*_MODE.findall(head), *([f"@@ {lines}"] if at else [])]).removesuffix("\n")


def _first_lines(diff: str, room: int) -> tuple[str, bool]:
    """As many whole lines of it as there is room for, as a person can read them, and whether it goes on."""
    lines, kept = diff.split("\n"), []
    for line in lines[:LINES]:
        line = kernel_line.visible(line[:room + 1])
        if len(line) > room:
            break
        room -= len(line) + 1
        kept.append(line)
    return "\n".join(kept), len(kept) < len(lines)


# ====================================================================== the text

def _text(k, a: dict, files: list[File]) -> str:
    shown, plus, minus = files[:FILES], sum(f.plus or 0 for f in files), sum(f.minus or 0 for f in files)
    head = (f"{status.about(a)}: {len(files)} file{'s' * (len(files) != 1)} changed, {plus} line{'s' * (plus != 1)} added and {minus} "
            f"removed, in Run {a['number']}.")
    if _stands(k, a) == WAITS:
        head += f" SIA opened a pull request for you to merge: {_address(a['project']['repo'], a['project']['pr'])}"
    wide = min(max((len(f.path) for f in shown), default=0), 60)
    rows = [f"  {f.how:<7}  {f.path:<{wide}}  {_counts(f)}" for f in shown]
    if more := len(files) - len(shown):
        rows.append(f"  and {more} more")
    diffs = ["\n".join(x for x in (f"=== {f.path} ===", f.diff, "(This file's diff goes on. It is cut here.)" if f.cut else "") if x)
             for f in shown if f.diff or f.cut]
    return "\n\n".join([head, "\n".join(rows), *diffs])


def _counts(f: File) -> str:
    if f.plus is None:
        return "not text"
    return " ".join(x for x in ("" if f.how == "deleted" else f"+{f.plus}", "" if f.how == "new" else f"-{f.minus}") if x)
