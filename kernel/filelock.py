"""How shared files in the Kernel store are written, and kept from clashing (protected Kernel, ADR-0016).

When several Runs go on at once, each one's supervisor process changes the same files (Order approval and lock,
the decision maker's inbox items, cost reservations), and they queue to swap versions. Each place has one lock
file. A lock is released when its process exits, so a process that exits by accident leaves no deadlock.
"""

from __future__ import annotations

import fcntl
import json
import os
import re
import stat
import time
from contextlib import contextmanager, suppress
from pathlib import Path


@contextmanager
def hold(lock_file: Path):
    """Hold lock_file alone (created if missing) until the with block ends. Wait while someone else holds it."""
    lock_file.parent.mkdir(parents=True, exist_ok=True)
    with open(lock_file, "a") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(f, fcntl.LOCK_UN)


def save_secret(path: Path, secret: bytes) -> None:
    """Store a login or a key in the Kernel's credentials folder: only this user can read the folder and the file, from
    the first byte on."""
    path.parent.mkdir(parents=True, exist_ok=True)
    os.chmod(path.parent, 0o700)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        os.write(fd, secret + b"\n")
    finally:
        os.close(fd)
    os.replace(tmp, path)


def replace_text(path: Path, text: str) -> None:
    """Replace the whole content of path: write a temporary file, then rename it. A reader sees only the old or the
    new content, whole. The temporary name carries the process id, so supervisor processes that write the same file
    at once do not step on each other."""
    tmp = path.with_suffix(f".{os.getpid()}.tmp")
    tmp.write_text(text)
    tmp.replace(path)


NO_GIT_LIVES_SO_LONG = 150  # seconds. The slow ones talk to GitHub, and publish.GIT_TIMEOUT_SECONDS ends those


def drop_dead_git_locks(repo: Path) -> None:
    """repo is one of the Kernel's own. A git that is killed leaves its lock files, and no other git gets past them."""
    with suppress(OSError):  # a git at work took one away, or a folder of refs that it emptied: what is left goes the next time
        for lock in (*repo.glob("*.lock"), *repo.glob("refs/**/*.lock")):
            if time.time() - lock.stat().st_mtime > NO_GIT_LIVES_SO_LONG:
                lock.unlink()


def to_disk(folder: Path) -> None:
    """Return once all that is in folder is on the disk, so that no power cut leaves it with empty files."""
    for d, _, names in os.walk(folder, topdown=False):
        for name in (*names, "."):
            fd = os.open(os.path.join(d, name), os.O_RDONLY)
            try:
                os.fsync(fd)
            finally:
                os.close(fd)


def stamp(path: Path) -> tuple[int, int, int] | None:
    """The identity of the file at path now. None: there is none."""
    try:
        return identity(path.stat())
    except OSError:
        return None


def identity(st: os.stat_result) -> tuple[int, int, int]:
    """What tells this writing of a file from every other: each replace_text makes a new file."""
    return st.st_mtime_ns, st.st_size, st.st_ino


@contextmanager
def rewriting(path: Path, load, indent: int | None = None):
    """Read, change and atomically rewrite one JSON state file while holding its lock.

    The with-block mutates the value it is given; it is written back on a normal exit and left untouched
    if the block raises. `load` takes no arguments and returns the file's current content (it decides what
    a missing or unreadable file means). The lock file is `path` with a `.lock` suffix, the same file older
    Kernels lock, so mixed versions still exclude each other."""
    with hold(path.with_suffix(".lock")):
        data = load()
        yield data
        replace_text(path, json.dumps(data, ensure_ascii=False, indent=indent))


def json_lines(text: str) -> list[str]:
    """The lines of a text that has one JSON record on each. JSON may hold U+2028, U+2029 and U+0085 as they are, so a
    record goes on after them. str.splitlines() cuts it there."""
    return re.split(r"\r\n?|\n", text)


NOTE_MAX_BYTES = 1_000_000


def read_note(root: Path, rel: str) -> str:
    """Read a note the instance wrote under root. If any part of the path is a symbolic link, or the last part is not
    a regular file, treat it as missing. This text goes into the PR body and the approver's summary, so an instance
    must not use a link to carry out a file from elsewhere."""
    flags = os.O_RDONLY | os.O_NOFOLLOW | getattr(os, "O_CLOEXEC", 0)
    fds = []
    try:
        fds.append(os.open(root, os.O_RDONLY | os.O_DIRECTORY))
        *dirs, name = rel.split("/")
        for part in dirs:
            fds.append(os.open(part, flags | os.O_DIRECTORY, dir_fd=fds[-1]))
        fds.append(os.open(name, flags | os.O_NONBLOCK, dir_fd=fds[-1]))
        if not stat.S_ISREG(os.fstat(fds[-1]).st_mode):
            return ""
        with os.fdopen(fds.pop(), "rb") as f:
            return f.read(NOTE_MAX_BYTES).decode("utf-8").strip()
    except (OSError, UnicodeDecodeError):
        return ""
    finally:
        for fd in fds:
            os.close(fd)
