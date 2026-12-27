"""Reads the Line that the Kernel laid into a project's Run (ADR-0030), and makes it ready for workflow.py.

The input then holds {"line": {"name": ..., "dir": <an absolute path, read-only>}}. `docs/build-your-own-line.md` on
SIA's `master` branch describes the files of that folder. What is decided here:

- A station of the package wins over one of SIA's own with the same name.
- The Kernel knows two seats, "implementer" and "reviewer". A node sits on the seat that it names, else on its role
  where that is a seat, else on "reviewer" where its station reviews, else on "implementer". The Kernel gets the seat
  as the role and the node's id as the station. The role of the definition only finds the prompt.

A package that cannot be read, breaks a rule or has another name is a DefinitionError. SIA never falls back to the
default Line.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, replace
from pathlib import Path

from sia import definition
from sia import station as stationlib
from sia.definition import SEATS, DefinitionError

IMPLEMENTER, REVIEWER = SEATS
STATION_RE = re.compile(r"[a-z0-9][a-z0-9-]{0,39}")
# step names the orchestration uses itself: a node id must not clash, or the history cannot tell them apart
RESERVED_IDS = frozenset({"work", "fix", "amend", "submit-spec", "submit-tickets", "open-pr", "wrapup-followup", "wrapup-op"})
RESERVED_PREFIXES = ("wrapup-", "skill-")


@dataclass(frozen=True)
class LinePackage:
    name: str
    dir: str
    defn: definition.Definition  # the nodes' role is already the seat
    library: dict  # the station library: the package's stations over sia/stations/
    role_of: dict  # node id -> its original role (the role name in the role file)
    role_prompts: dict  # role name -> its prompt from the role file
    tools: tuple  # scripts in dir/tools/, as paths relative to tools/


def seat_of(node) -> str:
    if node.seat:
        return node.seat
    if node.role in SEATS:
        return node.role
    return REVIEWER if node.reviews else IMPLEMENTER


def check_station_id(nid: str) -> None:
    if not STATION_RE.fullmatch(nid):
        raise DefinitionError(f'definition.json: the node id "{nid}" is not a station name the Kernel accepts '
                              f'(it must start with a lowercase letter or digit, may hold hyphens, and be at most 40 long).')
    if nid in RESERVED_IDS or nid.startswith(RESERVED_PREFIXES):
        raise DefinitionError(f'definition.json: the node id "{nid}" is a step name the orchestration uses itself '
                              f'({", ".join(sorted(RESERVED_IDS))}, or one that starts with wrapup- or skill-).')


def _library(d: Path) -> dict:
    lib = dict(stationlib.default_library())
    sdir = d / "stations"
    if sdir.is_dir():
        try:
            lib.update(stationlib.load_dir(sdir))
        except (stationlib.StationError, UnicodeDecodeError) as e:
            raise DefinitionError(str(e)) from e
    return lib


def _tools(d: Path) -> tuple:
    t = d / "tools"
    if not t.is_dir():
        return ()
    return tuple(sorted(p.relative_to(t).as_posix() for p in t.rglob("*") if p.is_file()))


def load(msg: dict) -> LinePackage:
    line = msg.get("line")
    if "project" not in msg:
        raise DefinitionError("the input has a Line but no project; a Line package appears only in a project Run.")
    if not isinstance(line, dict) or not isinstance(line.get("name"), str) or not line["name"] \
            or not isinstance(line.get("dir"), str) or not line["dir"]:
        raise DefinitionError('the input "line" must be an object with a non-empty "name" and "dir".')
    d = Path(line["dir"])
    if not d.is_absolute() or not d.is_dir():
        raise DefinitionError(f'the Line folder "{line["dir"]}" is not an absolute path to a folder that exists.')
    path = d / "definition.json"
    lib = _library(d)
    defn = definition.load(str(path), lib)
    if defn.name != line["name"]:
        raise DefinitionError(f'definition.json: the definition is named "{defn.name}", '
                              f'but the Line is called "{line["name"]}".')
    definition.check_executable(defn)
    definition.check_roles_wired(defn, str(path))
    seats, role_of = {}, {}
    for n in defn.nodes:
        check_station_id(n.id)
        seats[n.id] = seat_of(n)
        role_of[n.id] = n.role
        if n.kind == "agent" and n.reviews and not n.reject_to:
            raise DefinitionError(f'definition.json: the review node "{n.id}" has no "reject_to"; '
                                  f"there is no node to send a failed review back to.")
    nodes = tuple(replace(n, role=seats[n.id], seat=seats[n.id] if n.kind == "agent" else "") for n in defn.nodes)
    wrapup = defn.wrapup
    if wrapup is not None:
        if wrapup.role in SEATS:
            wseat = wrapup.role
        else:
            wseat = next((seats[n.id] for n in defn.nodes if role_of[n.id] == wrapup.role), "")
            if not wseat:
                raise DefinitionError(f'definition.json: "wrapup" names the role "{wrapup.role}", '
                                      f'which is neither a seat (implementer, reviewer) nor the role of any node.')
        wrapup = replace(wrapup, role=wseat)
    seated = replace(defn, nodes=nodes, wrapup=wrapup)
    return LinePackage(line["name"], str(d), seated, lib, role_of, dict(defn.roles), _tools(d))
