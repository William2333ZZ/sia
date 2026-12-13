"""Three-way merge before a candidate is swapped in, and the check that it overwrites nobody's changes (protected
Kernel, ADR-0016; Order #25).

With several Runs at once, when one Run is done another Run may have swapped the current version already. Then the
Kernel merges this Run's changes (the version it started from -> the candidate) onto the new current version:
- A file only one side changed: take the changed side. Both sides changed it the same way: take that.
- Both sides changed the same text file: merge by line (git merge-file). Changes that do not overlap merge.
- What does not merge (the same place changed, deleted on one side and changed on the other, a binary changed on both
  sides): text files keep conflict marks, the rest take the new current version's side, and it is handed back to this
  Run's implementer to solve.

git merge-file runs only on files the Kernel wrote, in a temporary directory the Kernel made: no global config, no
repository, no hooks.
"""

from __future__ import annotations

import difflib
import shutil
import subprocess
import tempfile
from collections import Counter
from fnmatch import fnmatch
from pathlib import Path

from kernel import ownership

OURS_LABEL = "this Run's changes"
BASE_LABEL = "the version this Run started from"
THEIRS_LABEL = "the new current version (changes other Runs swapped in)"


def files(root: Path) -> dict[str, bytes]:
    """The contents of every plain file under root (without ownership.NOISE)."""
    out = {}
    if not root.is_dir():
        return out
    for p in sorted(root.rglob("*")):
        rel = p.relative_to(root)
        if any(fnmatch(part, pat) for part in rel.parts for pat in ownership.NOISE):
            continue
        if p.is_file() and not p.is_symlink():
            out[rel.as_posix()] = p.read_bytes()
    return out


def changed(old: dict[str, bytes], new: dict[str, bytes]) -> set[str]:
    return {rel for rel in set(old) | set(new) if old.get(rel) != new.get(rel)}


def merge_trees(base: Path, ours: Path, theirs: Path, dest: Path) -> list[str]:
    """Merge ours' changes against base onto theirs, and write the result as dest (dest must not exist yet).
    Return the paths that do not merge (an empty list means a clean merge)."""
    b, o, t = files(base), files(ours), files(theirs)
    shutil.copytree(theirs, dest, ignore=shutil.ignore_patterns(*ownership.NOISE))
    conflicts = []
    for rel in sorted(set(b) | set(o) | set(t)):
        bb, oo, tt = b.get(rel), o.get(rel), t.get(rel)
        if oo == tt or oo == bb:
            continue  # this Run did not change it, or both sides changed it the same way: dest is right already
        if tt == bb:
            _put(dest / rel, oo)  # only this Run changed it
            continue
        if bb is None or oo is None or tt is None or not all(_text(x) for x in (bb, oo, tt)):
            conflicts.append(rel)  # deleted on one side and changed on the other, new on both sides, binary: keep the new current version's side
            continue
        merged, clean = _merge_text(bb, oo, tt)
        _put(dest / rel, merged)
        if not clean:
            conflicts.append(rel)
    return conflicts


def lost_lines(first_base: Path, current: Path, original: Path, candidate: Path) -> dict[str, list[str]]:
    """Whether the changes other Runs swapped in after this Run started (first_base -> current) are overwritten in
    candidate.

    original is the candidate this Run first handed in, to tell which files it changed itself:
    - a file it did not touch must be the same in candidate as in current;
    - in a file both sides changed, every line another Run added must still be there (a deleted file must stay deleted).
    Return {path: the text of the lines that are gone} (for a whole file, one note in brackets stands for the lines)."""
    b, c, o, cand = files(first_base), files(current), files(original), files(candidate)
    ours = changed(b, o)
    lost: dict[str, list[str]] = {}
    for rel in sorted(changed(b, c)):
        if c.get(rel) is None:
            if cand.get(rel) is not None:
                lost[rel] = [BACK_AGAIN]
        elif cand.get(rel) is None:
            lost[rel] = [GONE]
        elif rel not in ours:
            if cand[rel] != c[rel]:
                lost[rel] = _missing(c[rel], cand[rel]) or [DIFFERENT]
        else:
            missing = _missing_added(b.get(rel) or b"", c[rel], cand[rel])
            if missing:
                lost[rel] = missing
    return lost


# The lines that stand for a whole file in `lost`. A reviewer's confirmation is stored on the Run (overwrite_confirmed)
# and compared with them later, maybe by another Kernel: written in Chinese for now, either language counts as the
# same line (ADR-0038).
BACK_AGAIN = "（别的尝试删掉了这个文件，候选版本里它又回来了）"
GONE = "（别的尝试改过的这个文件，在候选版本里整个不见了）"
DIFFERENT = "（这个文件和新的运行版本不一样）"
BINARY = "（二进制文件和新的运行版本不一样）"
PLACEHOLDERS_EN = {
    BACK_AGAIN: "(Another Run deleted this file, and it is back in the candidate)",
    GONE: "(Another Run changed this file, and it is gone from the candidate)",
    DIFFERENT: "(This file is not the same as in the new current version)",
    BINARY: "(This binary file is not the same as in the new current version)",
}
_TWINS = {**PLACEHOLDERS_EN, **{en: zh for zh, en in PLACEHOLDERS_EN.items()}}


def same_line(line: str) -> set[str]:
    """The line and its twin in the other language, if it is one of the placeholders above."""
    return {line, _TWINS[line]} if line in _TWINS else {line}


def _missing(theirs: bytes, result: bytes) -> list[str]:
    if not (_text(theirs) and _text(result)):
        return [BINARY]
    have = Counter(result.decode().splitlines())
    out = []
    for line in theirs.decode().splitlines():
        if line.strip() and have[line] <= 0:
            out.append(line)
        have[line] -= 1
    return out


def _missing_added(base: bytes, theirs: bytes, result: bytes) -> list[str]:
    if not all(_text(x) for x in (base, theirs, result)):
        return [] if theirs == result else [BINARY]
    bl, tl = base.decode().splitlines(), theirs.decode().splitlines()
    added = Counter()
    for op, _, _, j1, j2 in difflib.SequenceMatcher(a=bl, b=tl, autojunk=False).get_opcodes():
        if op in ("insert", "replace"):
            added.update(tl[j1:j2])
    have = Counter(result.decode().splitlines())
    return [line for line, n in added.items() if line.strip() and have[line] < n]


def _text(data: bytes) -> bool:
    if b"\0" in data:
        return False
    try:
        data.decode()
    except UnicodeDecodeError:
        return False
    return True


def _put(path: Path, data: bytes | None) -> None:
    if data is None:
        path.unlink(missing_ok=True)
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


def _merge_text(base: bytes, ours: bytes, theirs: bytes) -> tuple[bytes, bool]:
    with tempfile.TemporaryDirectory(prefix="sia-merge-") as d:
        paths = []
        for name, data in (("ours", ours), ("base", base), ("theirs", theirs)):
            p = Path(d) / name
            p.write_bytes(data)
            paths.append(str(p))
        env = {"PATH": "/usr/bin:/bin:/opt/homebrew/bin", "HOME": d, "LANG": "en_US.UTF-8",
               "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": "/dev/null"}
        r = subprocess.run(["git", "merge-file", "-p", "-L", OURS_LABEL, "-L", BASE_LABEL, "-L", THEIRS_LABEL,
                            *paths], cwd=d, env=env, capture_output=True)
    if r.returncode < 0 or r.returncode > 127:
        raise OSError(f"git merge-file failed: {r.stderr.decode(errors='replace')}")
    return r.stdout, r.returncode == 0

