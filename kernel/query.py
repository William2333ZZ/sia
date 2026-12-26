"""The Kernel's read-only query interface (protected Kernel, spec #1 "the Kernel's read-only query interface"; Order
#13).

SIA's own part (including commands SIA writes later) cannot open the Kernel's storage itself; it gets data only here.
- The Kernel fixes the fields returned: `VersionInfo` and `LineInfo`. Adding a field later goes through a Kernel change
  request.
- It returns only data: no file locations. The results are objects that cannot change (tuples and frozen data classes),
  so changing them cannot reach the version store.
- There is no write at all; reading creates no file either.
- The test tasks, scoring details (including the self-change check's task), limits config and allow lists are outside
the query.

SIA's code runs in the sandbox and cannot reach the Kernel's Python objects: when SIA's own command runs, the Kernel
writes these results as JSON to its standard input (kernel/own_commands.py, ADR-0015).
"""

from __future__ import annotations

import re as _re
from dataclasses import dataclass as _dataclass
from pathlib import Path as _Path
from types import SimpleNamespace as _Namespace

from kernel import config as _config, line_packages as _packages, projects as _projects, versions as _versions
from kernel.records import brief as _brief

# The heading that a change note begins with, in either language.
_WHAT_CHANGED = _re.compile(r"(?:What changed|\u6539\u4e86\u4ec0\u4e48)\s*[:\uff1a]?", _re.I)


@_dataclass(frozen=True)
class VersionInfo:
    version: int        # version number
    installed_at: str   # swap time (ISO 8601, with time zone)
    summary: str        # change note summary (what it says first under its heading, at most 200 characters)
    cost_usd: str       # dollars this version cost (with the self-change check), as a decimal string
    current: bool       # whether it is the current version
    self_check: bool = True  # whether the self-change check ran before the swap (not for a version that changes only research notes, #90)


def _summary(note: str) -> str:
    lines = (line.strip().lstrip("#").strip() for line in note.splitlines())
    return _brief(next((line for line in lines if line and not _WHAT_CHANGED.fullmatch(line)), ""))


def versions(home) -> tuple[VersionInfo, ...]:
    """List all of SIA's versions by version number, smallest first. home is the SIA home."""
    store = _versions.VersionStore(_Path(home) / "kernel")
    current = store.current()
    out = []
    for n in store.numbers():
        m = store.meta(n)
        out.append(VersionInfo(n, str(m["installed_at"]), _summary(str(m.get("change_note", ""))),
                               str(m.get("cost_usd", "0")), n == current, bool(m.get("self_check", True))))
    return tuple(out)


@_dataclass(frozen=True)
class LineInfo:
    name: str | None   # None is the default Line, which is in SIA's own part
    projects: tuple    # the projects whose Orders go down it, by name
    files: tuple       # ((path in the package, text), ...): its definition, roles, Stations and labels; () when it is not installed


def lines(home) -> tuple[LineInfo, ...]:
    """The Lines of this home: the default one, then by name each that is installed or that the settings name."""
    kernel_dir = _Path(home) / "kernel"
    k = _Namespace(kernel_dir=kernel_dir, config=_config.Config(kernel_dir))
    users: dict = {None: [], **{name: [] for name in _packages.installed(k)}}
    for project in sorted(_projects.registered(k)):
        name = _projects.line_of(k, project)
        users.setdefault(None if name is None else str(name), []).append(project)
    default = LineInfo(None, tuple(users.pop(None)), ())
    return default, *(LineInfo(name, tuple(users[name]), _packages.texts(k, name)) for name in sorted(users))
