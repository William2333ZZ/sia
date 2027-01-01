"""The version store (protected Kernel, ADR-0005; Order #13): it only stores, it does not run the flow.

A version is one whole state of SIA's own part, that is a file tree: the code and its own tests (tree/sia), the
standards, the glossary, SIA's own decision records, the skill config. Paths in the tree are paths in the repo
(ADR-0014, kernel/ownership.py).
The version store sits in the Kernel's storage, and only the Kernel writes it. Agents and the Workflow run in the
sandbox,
where the Kernel's storage is not writable and not on the read allow list.

  kernel/versions/v-0001/tree/        this version's files
  kernel/versions/v-0001/meta.json    number, swap time, change note, usage, which Run it came from, previous version
  kernel/versions/current             the current version's number (written by whole-file replace)
  kernel/versions/candidates/<Run>/tree   the candidate: stored and verified outside the current version

A version once written never changes. A roll back changes only current, so any old version can be swapped in again.
The swap flow (verification, the self-change check, the swap, the roll back command) is in kernel/version_flow.py.
"""

from __future__ import annotations

import filecmp
import fnmatch
import json
import os
import re
import shutil
from pathlib import Path

from kernel import filelock, kernel_line, ownership, zone_copy
from kernel.records import now

# Not part of a version: ownership.NOISE (caches, git metadata, the instances' work notes .sia, the fake agent's
# records).
_IGNORE = shutil.ignore_patterns(*ownership.NOISE)
_VDIR = re.compile(r"^v-(\d{4,})$")

SEED_NOTE = "Seed: the version of SIA's own part that came with this Kernel."
CAME_NOTE = "It came with another Kernel. Nobody had changed SIA's own part in this home."


class NotPlain(Exception):
    """The work copy holds symbolic links, pipes or the like: not plain files and directories."""


def copy_plain(source: Path, dest: Path, what: str = "work copy") -> None:
    """Copy the work copy source to dest (dest must not exist yet), without ownership.NOISE. It may hold only plain
    files and directories; otherwise raise NotPlain and leave no dest (#598).

    The Kernel is not in the sandbox: following a link would read files outside the work copy for the implementer, while
    the reviewer sees only a link in the review copy.
    No link is kept, wherever it points: SIA's code has none, and "links inside are fine" would need one more rule
    that is easy to get wrong.
    Empty directories are not kept: git does not record them, so the reviewer cannot see them."""
    try:
        found = zone_copy.copy_tree(source, dest, skip=ownership.is_noise)
    except zone_copy.CopyFailed as e:
        shutil.rmtree(dest, ignore_errors=True)
        raise NotPlain(f"The Kernel cannot take in the {what}: {e}. It may hold only plain files and directories the Kernel can read") from None
    odd = [rel for rel, what in found.items() if what != "file"]
    if odd:
        shutil.rmtree(dest)
        shown = ", ".join(kernel_line.show(rel) for rel in sorted(odd)[:5]) + (f", {len(odd)} in all" if len(odd) > 5 else "")
        raise NotPlain(f"The {what} holds symbolic links (or pipes or other things that are not plain files): {shown}. Review "
                       "sees a link, but the version would get what it points to. The two do not match, so the Kernel refuses it. Use plain files")
    for d, _, _ in os.walk(dest, topdown=False):
        if d != str(dest) and not os.listdir(d):
            os.rmdir(d)


class VersionStore:
    def __init__(self, kernel_dir: Path) -> None:
        self.dir = Path(kernel_dir) / "versions"
        self.current_file = self.dir / "current"
        self.candidates = self.dir / "candidates"

    # ------------------------------------------------------------ read

    def _vdir(self, number: int) -> Path:
        return self.dir / f"v-{number:04d}"

    def numbers(self) -> list[int]:
        if not self.dir.is_dir():
            return []
        out = []
        for p in self.dir.iterdir():
            m = _VDIR.match(p.name)
            if m and (p / "meta.json").is_file():
                out.append(int(m.group(1)))
        return sorted(out)

    def current(self) -> int | None:
        try:
            return int(self.current_file.read_text().strip())
        except (OSError, ValueError):
            return None

    def meta(self, number: int) -> dict:
        return json.loads((self._vdir(number) / "meta.json").read_text())

    def made_by(self, number: int) -> str:
        """The Run that made this version. "" when none did, or its record cannot be read."""
        try:
            return self.meta(number)["attempt"] or ""
        except (OSError, ValueError, KeyError, TypeError):
            return ""

    def tree(self, number: int) -> Path:
        return self._vdir(number) / "tree"

    def same_as(self, tree: Path, number: int) -> bool:
        """Whether tree has exactly the files of version number (without ownership.NOISE)."""
        return _same_tree(Path(tree), self.tree(number))

    # ------------------------------------------------------------ write (only the Kernel calls these)

    def bootstrap(self, build_seed) -> int | None:
        """If the version store is empty, build the seed with build_seed(directory) and store it as version 1. Return
        the
        new version number, or None when there are versions already."""
        if self.current() is not None:
            return None
        have = self.numbers()
        if have:
            # It exited by accident after writing a new version and before recording current: the latest version
            # written is the one it was swapping in.
            self.set_current(have[-1])
            return None
        return self._commit(1, self._seed(1, build_seed), SEED_NOTE, "0", attempt=None, parent=None)

    def follow(self, build_seed) -> int | None:
        """A home in which nobody changed SIA's own part has the one that came with its Kernel. Once it has another Kernel, it
        takes the one of that Kernel. Return the new version number. None: this Kernel brings the same one, a Run or
        `sia switch-sia` made the version in use, a person went back to an older one, or its record cannot be read."""
        current = self.current()
        if self.numbers()[-1:] != [current] or not self._made_by_nobody(current):
            return None
        tree = self._seed(current + 1, build_seed)
        if self.same_as(tree, current):
            shutil.rmtree(tree.parent)
            return None
        return self._commit(current + 1, tree, CAME_NOTE, "0", attempt=None, parent=current)

    def _made_by_nobody(self, number: int) -> bool:
        try:
            return self.meta(number)["attempt"] is None
        except (OSError, ValueError, KeyError, TypeError):
            return False

    def _seed(self, number: int, build_seed) -> Path:
        tree = self.dir / f"v-{number:04d}.tmp" / "tree"
        shutil.rmtree(tree.parent, ignore_errors=True)
        tree.mkdir(parents=True)
        build_seed(tree)
        return tree

    def fresh_copy(self, dest: Path, number: int | None = None) -> None:
        """Copy version number (by default the current version) whole into dest (dest must not exist yet): a Run's work
        copy starting point. With several Runs at once the current version can change any time, so the caller reads the
        number first and passes it in, and the recorded version is the one copied."""
        shutil.copytree(self.tree(self.current() if number is None else number), dest, ignore=_IGNORE)

    def stage(self, attempt_id: str, source: Path) -> Path:
        """Copy source (the work copy) into a candidate, outside the current version. Return the candidate's file tree.
        If it holds symbolic links or the like, raise NotPlain and leave nothing."""
        tree = self.candidates / attempt_id / "tree"
        shutil.rmtree(tree, ignore_errors=True)
        copy_plain(source, tree)
        return tree

    def install(self, candidate_tree: Path, change_note: str, cost_usd: str, attempt: str,
                parent: int | None, self_check: bool = True) -> int:
        """Store a verified candidate as a new version and make it the current version. Return the new version
        number. The candidate stays: a Run whose process is killed meanwhile starts over from it."""
        number = (self.numbers() or [0])[-1] + 1
        staging = self.dir / f"v-{number:04d}.tmp"
        shutil.rmtree(staging, ignore_errors=True)
        shutil.copytree(candidate_tree, staging / "tree")
        return self._commit(number, staging / "tree", change_note, cost_usd, attempt, parent, self_check)

    def set_current(self, number: int) -> None:
        filelock.replace_text(self.current_file, str(number))

    def _commit(self, number: int, tree: Path, change_note: str, cost_usd: str, attempt: str | None,
                parent: int | None, self_check: bool = True) -> int:
        # self_check: whether the self-change check ran before the swap (not for a version that changes only research
        # notes, #90).
        meta = {"number": number, "installed_at": now(), "change_note": change_note,
                "cost_usd": str(cost_usd), "attempt": attempt, "parent": parent, "self_check": self_check}
        (tree.parent / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=1))
        filelock.to_disk(tree.parent)
        os.replace(tree.parent, self._vdir(number))  # rename the whole directory at once: the whole version is there or it is not
        self.set_current(number)
        return number


def _same_tree(a: Path, b: Path) -> bool:
    def files(root: Path) -> set[str]:
        out = set()
        for p in root.rglob("*"):
            rel = p.relative_to(root)
            if any(fnmatch.fnmatch(part, pat) for part in rel.parts for pat in ownership.NOISE):
                continue
            if p.is_file() or p.is_symlink():
                out.add(str(rel))
        return out

    fa, fb = files(a), files(b)
    if fa != fb:
        return False
    return all(filecmp.cmp(a / f, b / f, shallow=False) for f in fa)
