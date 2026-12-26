"""Line packages (protected Kernel, ADR-0030): a Line written elsewhere, installed into the Kernel store.

`install_line` copies a package's line/ in and makes it current, `line_back` and `line_restore` move between the
installed copies, `put_line` puts the current copy into a Run's workspace. `NAME_RE` is the name rule Lines and
projects share.
"""

from __future__ import annotations

import json
import re
import shutil
import tempfile
from pathlib import Path

from kernel import config, filelock, versions
from kernel.records import now


NAME_RE = re.compile(r"[a-z0-9][a-z0-9-]{0,39}")


# ====================================================================== Line packages (ADR-0030): install a Line
# written elsewhere
#
# Stored under <Kernel storage>/lines/<name>/<number>/: line/ is the copy taken, meta.json records the fingerprint and
# the time; current says which copy is in use. The Kernel only copies it and puts it in the workspace. It never reads
# the limits, sandbox or check commands written in the package.

LINE_MAX_BYTES = 5 * 1024 * 1024


def lines(k) -> Path:
    return k.kernel_dir / "lines"


def line_current(k, name: str) -> int | None:
    """Which copy of this Line is in use; None when it is not installed."""
    try:
        n = int((lines(k) / name / "current").read_text())
    except (OSError, ValueError):
        return None
    return n if line_files(k, name, n).is_dir() else None


def line_files(k, name: str, n: int) -> Path:
    return lines(k) / name / str(n) / "line"


def installed(k) -> list[str]:
    """The names of the Lines in the Kernel store."""
    return sorted(x.name for x in lines(k).glob("*") if x.is_dir() and NAME_RE.fullmatch(x.name))


def texts(k, name: str) -> tuple[tuple[str, str], ...]:
    """((path, text), ...) of what describes a Line, from the copy in use; () when none is."""
    n = line_current(k, name) if NAME_RE.fullmatch(name) else None
    if n is None:
        return ()
    root = line_files(k, name, n)
    return tuple((f.relative_to(root).as_posix(), f.read_text(encoding="utf-8", errors="replace"))
                 for f in sorted([*root.glob("*.json"), *root.glob("stations/*.json")]) if f.is_file())


def _digest(root: Path) -> tuple[str, int]:
    """(fingerprint, byte count)."""
    import hashlib
    h, size = hashlib.sha256(), 0
    for f in sorted(x for x in root.rglob("*") if x.is_file()):
        data = f.read_bytes()
        size += len(data)
        h.update(f"{f.relative_to(root).as_posix()}\0{f.stat().st_mode & 0o100}\0{len(data)}\0".encode() + data)
    return h.hexdigest(), size


def read_package(source: str, dest: Path) -> tuple[str, str]:
    """Copy the package's line/ to dest/line as installing would and read it: (its Line name, its digest).
    config.Unchanged says, in plain words, why it can't be installed."""
    src = Path(source) / "line"
    if src.is_symlink() or not src.is_dir():
        raise config.Unchanged(f"{source} has no line/ directory")
    try:
        versions.copy_plain(src, dest / "line", what="Line package")
    except versions.NotPlain as e:
        raise config.Unchanged(str(e)) from None
    digest, size = _digest(dest / "line")
    if size > LINE_MAX_BYTES:
        raise config.Unchanged(f"line/ has {size} bytes in all, at most {LINE_MAX_BYTES}")
    try:
        name = json.loads((dest / "line" / "definition.json").read_text(encoding="utf-8"))["name"]
    except (OSError, ValueError, KeyError, TypeError, RecursionError):
        name = None
    if not isinstance(name, str) or not NAME_RE.fullmatch(name):
        raise config.Unchanged("line/definition.json must have a name (lowercase letters, digits and hyphens)")
    return name, digest


def line_copy(k, name: str, digest: str) -> tuple[int, bool]:
    """(the number of the installed copy of Line `name` with this digest, True); none has it: (the number installing
    it would get, False). Numbers are never reused."""
    home = lines(k) / name
    have = {n: json.loads((home / str(n) / "meta.json").read_text())["digest"] for n in line_numbers(home)} \
        if home.is_dir() else {}
    n = next((i for i in sorted(have, reverse=True) if have[i] == digest), None)
    return (n, True) if n is not None else (max(have, default=0) + 1, False)


def install_line(k, source: str) -> tuple[bool, str]:
    """The decision maker's `sia line install <directory>`."""
    root = lines(k)
    root.mkdir(parents=True, exist_ok=True)
    with filelock.hold(root / ".lock"), tempfile.TemporaryDirectory(prefix=".new-", dir=root) as tmp:
        new = Path(tmp) / "one"
        new.mkdir()
        try:
            name, digest = read_package(source, new)
        except config.Unchanged as e:
            return False, f"Not installed: {e}."
        home = root / name
        home.mkdir(exist_ok=True)
        n, there = line_copy(k, name, digest)
        if there and n == line_current(k, name):
            return True, f"Line {name} already uses this one as copy {n}. It was not installed again."
        if not there:
            (new / "meta.json").write_text(json.dumps({"digest": digest, "at": now()}))
            new.rename(home / str(n))
        filelock.replace_text(home / "current", str(n))
    k.record.event("line_installed", None, line=name, number=n, digest=digest[:12])
    return True, (f"Installed: Line {name}, copy {n}. Runs that start later in projects on this Line use it "
                  f"(to put a project on it: `sia project line <project> {name}`).")


def line_numbers(home: Path) -> list[int]:
    return sorted(int(x.name) for x in home.iterdir() if x.name.isdigit())


def line_back(k, name: str) -> tuple[bool, str]:
    """`sia line back <name>`: go back to the previous copy."""
    n = line_current(k, name) if NAME_RE.fullmatch(name or "") else None
    if n is None:
        return False, f"Nothing changed: no Line named {name} was ever installed."
    with filelock.hold(lines(k) / ".lock"):
        before = [x for x in line_numbers(lines(k) / name) if x < n]
        if not before:
            return False, f"Nothing changed: Line {name} has no earlier copy."
        filelock.replace_text(lines(k) / name / "current", str(before[-1]))
    k.record.event("line_back", None, line=name, was=n, number=before[-1])
    return True, f"Line {name} is back to copy {before[-1]}. Project Runs that start later use it."


def line_restore(k, name: str, n: int | None) -> None:
    """Put Line `name` back on copy n (None: as before it was installed) after a change that did not go through."""
    with filelock.hold(lines(k) / ".lock"):
        f = lines(k) / name / "current"
        if n is None:
            f.unlink(missing_ok=True)
        else:
            filelock.replace_text(f, str(n))
    k.record.event("line_restored", None, line=name, number=n)


def put_line(k, a: dict, ws: Path) -> None:
    """Put the copy of the Line fixed at this Run's start into the workspace ws's line/. A Run on no Line does
    nothing."""
    if "line" not in a:
        return
    shutil.rmtree(ws / "line", ignore_errors=True)
    shutil.copytree(line_files(k, a["line"]["name"], a["line"]["number"]), ws / "line")


def line_field(a: dict) -> dict | None:
    """The line in the Workflow's input. None for a Run on no Line."""
    return {"name": a["line"]["name"], "dir": str(Path(a["workspace"]) / "line")} if "line" in a else None


def line_not_echoed(a: dict, step) -> str:
    """The reason when the Workflow's output did not bring the Line back. Empty when it did, or for a Run on no Line.
    An older SIA quietly finishes on the default Line."""
    name = (a.get("line") or {}).get("name")
    if name is None or (isinstance(step, dict) and step.get("line") == name):
        return ""
    return f"This Run is on Line {name}, but this step of SIA did not bring it back: this SIA version may not know Lines yet."
