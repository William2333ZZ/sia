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

from kernel import config, filelock
from kernel.records import now


NAME_RE = re.compile(r"[a-z0-9][a-z0-9-]{0,39}")


# ====================================================================== Line 包（ADR-0030）：装在别处写的一条 Line
#
# 存在 <内核存储>/lines/<名字>/<编号>/ 下：line/ 是抄来的那一份，meta.json 记指纹和时间；
# current 写着现在用第几份。内核只管抄、放进现场，包里写的上限、沙箱、检查命令一概不看。

LINE_MAX_BYTES = 5 * 1024 * 1024


def _lines(k) -> Path:
    return k.kernel_dir / "lines"


def line_current(k, name: str) -> int | None:
    """这条 Line 现在用第几份；没装是 None。"""
    try:
        n = int((_lines(k) / name / "current").read_text())
    except (OSError, ValueError):
        return None
    return n if line_files(k, name, n).is_dir() else None


def line_files(k, name: str, n: int) -> Path:
    return _lines(k) / name / str(n) / "line"


def _digest(root: Path) -> tuple[str, int]:
    """（指纹, 字节数）。"""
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
    from kernel import versions
    src = Path(source) / "line"
    if src.is_symlink() or not src.is_dir():
        raise config.Unchanged(f"{source} 里没有 line/ 这个目录")
    try:
        versions.copy_plain(src, dest / "line")
    except versions.NotPlain as e:
        raise config.Unchanged(str(e).replace("实现区", "Line 包")) from None
    digest, size = _digest(dest / "line")
    if size > LINE_MAX_BYTES:
        raise config.Unchanged(f"line/ 一共 {size} 字节，最多 {LINE_MAX_BYTES}")
    try:
        name = json.loads((dest / "line" / "definition.json").read_text(encoding="utf-8"))["name"]
    except (OSError, ValueError, KeyError, TypeError, RecursionError):
        name = None
    if not isinstance(name, str) or not NAME_RE.fullmatch(name):
        raise config.Unchanged("line/definition.json 里要有 name（小写字母、数字和连字符）")
    return name, digest


def line_copy(k, name: str, digest: str) -> tuple[int, bool]:
    """(the number of the installed copy of Line `name` with this digest, True); none has it: (the number installing
    it would get, False). Numbers are never reused."""
    home = _lines(k) / name
    have = {n: json.loads((home / str(n) / "meta.json").read_text())["digest"] for n in _line_numbers(home)} \
        if home.is_dir() else {}
    n = next((i for i in sorted(have, reverse=True) if have[i] == digest), None)
    return (n, True) if n is not None else (max(have, default=0) + 1, False)


def install_line(k, source: str) -> tuple[bool, str]:
    """决定方的 `sia line install <目录>`。"""
    root = _lines(k)
    root.mkdir(parents=True, exist_ok=True)
    with filelock.hold(root / ".lock"), tempfile.TemporaryDirectory(prefix=".new-", dir=root) as tmp:
        new = Path(tmp) / "one"
        new.mkdir()
        try:
            name, digest = read_package(source, new)
        except config.Unchanged as e:
            return False, f"没有装：{e}。"
        home = root / name
        home.mkdir(exist_ok=True)
        n, there = line_copy(k, name, digest)
        if there and n == line_current(k, name):
            return True, f"Line {name} 现在用的第 {n} 份就是这一份，没有重装。"
        if not there:
            (new / "meta.json").write_text(json.dumps({"digest": digest, "at": now()}))
            new.rename(home / str(n))
        filelock.replace_text(home / "current", str(n))
    k.record.event("line_installed", None, line=name, number=n, digest=digest[:12])
    return True, f"装好了：Line {name} 第 {n} 份。走这条 Line 的项目之后开工的 Run 用它（让一个项目走它：`sia project line <项目名> {name}`）。"


def _line_numbers(home: Path) -> list[int]:
    return sorted(int(x.name) for x in home.iterdir() if x.name.isdigit())


def line_back(k, name: str) -> tuple[bool, str]:
    """`sia line back <名字>`：回到上一份。"""
    n = line_current(k, name) if NAME_RE.fullmatch(name or "") else None
    if n is None:
        return False, f"没有改：没装过叫 {name} 的 Line。"
    with filelock.hold(_lines(k) / ".lock"):
        before = [x for x in _line_numbers(_lines(k) / name) if x < n]
        if not before:
            return False, f"没有改：Line {name} 前面没有更早的一份了。"
        filelock.replace_text(_lines(k) / name / "current", str(before[-1]))
    k.record.event("line_back", None, line=name, was=n, number=before[-1])
    return True, f"Line {name} 回到第 {before[-1]} 份，之后开工的项目 Run 用它。"


def line_restore(k, name: str, n: int | None) -> None:
    """Put Line `name` back on copy n (None: as before it was installed) after a change that did not go through."""
    with filelock.hold(_lines(k) / ".lock"):
        f = _lines(k) / name / "current"
        if n is None:
            f.unlink(missing_ok=True)
        else:
            filelock.replace_text(f, str(n))
    k.record.event("line_restored", None, line=name, number=n)


def put_line(k, a: dict, ws: Path) -> None:
    """把这次 Run 开工时定下的那一份 Line 放进现场 ws 的 line/；不走 Line 的 Run 什么都不做。"""
    if "line" not in a:
        return
    shutil.rmtree(ws / "line", ignore_errors=True)
    shutil.copytree(line_files(k, a["line"]["name"], a["line"]["number"]), ws / "line")


def line_field(a: dict) -> dict | None:
    """给编排方案的输入里的 line；不走 Line 的 Run 是 None。"""
    return {"name": a["line"]["name"], "dir": str(Path(a["workspace"]) / "line")} if "line" in a else None


def line_not_echoed(a: dict, step) -> str:
    """编排方案这次的输出没有带回 Line：原因；带回了、不走 Line 是空串。旧的 SIA 会不吭声地按默认 Line 做完。"""
    name = (a.get("line") or {}).get("name")
    if name is None or (isinstance(step, dict) and step.get("line") == name):
        return ""
    return f"这次 Run 走 Line {name}，SIA 的这一步没有带回它：这一版 SIA 可能还不认 Line。"
