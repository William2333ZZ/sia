"""Copy a folder the instance controls into a copy the Kernel holds itself (protected Kernel, Order #598).

The Kernel is not in the sandbox: following a link means reading files outside the area for the instance. "First check
it is a folder, then enter by path" fails too: between the check and the entry, the folder can be swapped for a link.
So every step of the path is opened down from an already open folder (dir_fd + O_NOFOLLOW), and what is opened is
what is copied.
Only content and the executable bit come along; no lock flags, extended attributes or times, so the Kernel can always
delete the copy.
"""

from __future__ import annotations

import os
import shutil
import stat
import tempfile
from pathlib import Path

from kernel import kernel_line

MAX_DEPTH = 100  # how many folder levels; deeper, the path gets too long for the Kernel itself to open
_DIR = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
_FILE = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC


class CopyFailed(Exception):
    """Something cannot be copied (unreadable, nested too deep, swapped during the copy). The message is one plain sentence."""


def copy_tree(source: Path, dest: Path, skip=lambda name: False, closed=lambda dirs: set()) -> dict[str, str]:
    """Copy source into dest (made if missing). A link is copied as a link; pipes and such are skipped unread.
    Returns {relative path: "file" / "link" / "odd"} (odd are the skipped ones). Raises CopyFailed when something
    cannot be copied; dest is left half done for the caller to delete.

    skip(name): names not to copy. closed(a level's folder): folders made there but not entered."""
    found: dict[str, str] = {}
    dest.mkdir(parents=True, exist_ok=True)
    root = _opened(source, os.path.basename(source))
    try:
        level = [""]
        for _ in range(MAX_DEPTH):
            below = []
            for rel in level:
                below += _copy_dir(root, rel, dest, skip, found)
            shut = closed(below) if below else set()
            level = [d for d in below if d not in shut]
            if not level:
                return found
        raise CopyFailed(f"The folders are nested more than {MAX_DEPTH} levels deep and cannot be copied")
    finally:
        os.close(root)


def _opened(path, shown: str, parent: int | None = None, flags: int = _DIR) -> int:
    try:
        return os.open(path, flags, dir_fd=parent)
    except OSError as e:
        raise _failed(shown, e) from None


def _failed(rel: str, e: OSError) -> CopyFailed:
    return CopyFailed(f"{kernel_line.show(rel)} cannot be copied ({e.strerror or e})")


def _copy_dir(root: int, rel: str, dest: Path, skip, found: dict[str, str]) -> list[str]:
    """Copy the level rel and return the folders under it."""
    fd = os.dup(root)
    try:
        for part in rel.split("/") if rel else ():
            upper, fd = fd, _opened(part, rel, fd)
            os.close(upper)
        below = []
        for name in sorted(os.listdir(fd)):
            if skip(name):
                continue
            path = f"{rel}/{name}" if rel else name
            try:
                mode = os.stat(name, dir_fd=fd, follow_symlinks=False).st_mode
                if stat.S_ISDIR(mode):
                    (dest / path).mkdir(exist_ok=True)
                    below.append(path)
                elif stat.S_ISLNK(mode):
                    os.symlink(os.readlink(name, dir_fd=fd), dest / path)
                    found[path] = "link"
                elif stat.S_ISREG(mode):
                    found[path] = "file" if _copy_file(fd, name, path, dest / path) else "odd"
                else:
                    found[path] = "odd"
            except OSError as e:
                raise _failed(path, e) from None
        return below
    finally:
        os.close(fd)


def _copy_file(parent: int, name: str, rel: str, dest: Path) -> bool:
    with os.fdopen(_opened(name, rel, parent, _FILE), "rb") as src:
        mode = os.fstat(src.fileno()).st_mode
        if not stat.S_ISREG(mode):
            return False
        with open(dest, "xb") as out:
            shutil.copyfileobj(src, out, 1 << 20)
            os.fchmod(out.fileno(), 0o755 if mode & 0o111 else 0o644)
    return True


# ---------------------------------------------------------------- a working tree as a Kernel Line candidate
# kernel_flow freezes the implementation area this way, and gates the frozen tree with kernel_line.gate. The same steps
# serve the gate at handoff (kernel_flow's review copy op) and bin/kernel-gate, the old Kernel's gate as a command in
# the builder's sandbox, so all three refuse a tree alike. The final gate still decides.

# Timing records the checks leave: not a change; left out when the candidate is frozen (kept where the baseline has them).
STAGE_DROP = ("tests/results/",)
UNSTAGEABLE = "The work copy has something that is not a regular file (a pipe, a socket and such) or cannot be read; not taken: {}"


def odd_entries(found: dict[str, str]) -> str:
    """copy_tree's skipped entries (pipes, sockets, ...), as the refusal names them; "" when there are none."""
    odd = sorted(rel for rel, what in found.items() if what == "odd")
    return ", ".join(kernel_line.show(rel) for rel in odd[:5])


def drop_check_leftovers(tree: Path, base: Path) -> None:
    """Remove from tree what running checks left under STAGE_DROP that base does not have."""
    for rel in kernel_line.files(tree):
        if rel.startswith(STAGE_DROP) and not rel.endswith("/") and not (base / rel).exists():
            (tree / rel).unlink()


def gate_refusals(source: Path, base: Path, gate) -> list[str]:
    """What the static gate refuses in source, staged in a temporary directory as a candidate is frozen: copied without
    noise (ownership.NOISE), the check leftovers dropped, then gate(base, staged). [] when it passes."""
    with tempfile.TemporaryDirectory(prefix="sia-gate-") as tmp:
        dest = Path(tmp) / "tree"
        try:
            odd = odd_entries(copy_tree(source, dest, skip=kernel_line.ownership.is_noise))
        except CopyFailed as e:
            odd = str(e)
        if odd:
            return [UNSTAGEABLE.format(odd)]
        drop_check_leftovers(dest, base)
        return gate(base, dest)
