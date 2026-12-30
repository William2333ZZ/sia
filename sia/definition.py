"""Line definition format and reading.

A Line definition is a JSON object: {"name": "...", "nodes": [node, ...]}.
Top-level fields:

- `name`: the Line's name (optional string, default empty). Refused if it is not a string; a Line package also refuses a definition whose name differs from the Line's.
- `purpose`: one sentence on what the Line does (optional string, default empty). Refused if it is not a string. `sia lines` shows it.
- `nodes`: the nodes of the Line (required non-empty list of node objects). Refused if missing, not a list, empty, or a node is not an object. Nodes are read in dependency order.
- `after`: Station names the Kernel runs in order after all nodes are done (optional list of non-empty strings, default empty). Each must name a Station in the library whose `runner` is "kernel". Refused otherwise. The first `after` Station receives the outputs of the tail agent nodes (agent nodes no other node needs); when those name Stations in the library, its inputs are checked against them. If a tail node names no Station or one not in the library, what the first Station receives cannot be known and its inputs are not checked. If there is no tail agent node, the first Station receives no outputs and any input it needs is refused. Each later Station receives the outputs of the Station before it. A later `after` Station that asks for an input the Station before it does not hand on is refused.
- `wrapup`: the closing step after all nodes are done or the run closes as failed (optional object). It holds `node` (required id of an agent node), `role` (optional non-empty string; default is that node's role, which a Line package then resolves to a seat as described under `seat`), `requests` (optional list of names from `WRAPUP_REQUESTS`, default all of them) and `skills` (optional list of non-empty skill names; default only the reviewer's skills). Refused if it has other keys, names no agent node, has a role that is not a non-empty string, has `requests` that is not a list of names from `WRAPUP_REQUESTS`, or has `skills` that is not a list of non-empty strings or names a skill that does not exist. A Line package also refuses a `wrapup.role` that is neither one of the two seats nor the original (pre-seat) role of any node. In a custom definition a Line with `wrapup` cannot skip it: a `done` from the builder still goes through `wrapup` (as passing if the wrapup node has finished, failing if not).
- `deliverable`: the id of the agent node whose artifacts are the Deliverable (optional string, default empty). It must be an agent node that lists artifacts in `produces` and that no other node needs. Refused otherwise. The artifacts the run recorded for the deliverable node are appended to the end summary when the run ends normally without `wrapup`: after the all-nodes-done sentence, or after the `done` text when the run ends on a node's `done`. When the Line declares `wrapup`, passing puts them in the wrapup instruction instead, not in the final done summary. Nothing is appended when the run closes as failed, when `deliverable` is omitted, or when the run recorded no artifacts for the deliverable node. Intermediate artifacts are not included. The program does not check the body format.
- `说明`: accepted at the top level and ignored, for packages that carry it.

Any other top-level key is refused.

Node fields. An agent node has: `id`, `kind`, `role`, `needs`, `produces`, `brief`, `reject_to`, `max_reworks`, `station`, `criteria`, `seat`. A gate node has: `id`, `kind`, `role`, `needs`, `op`, `params`.

- `id`: unique non-empty string, also the step name in the run history (required). Refused if missing, not a non-empty string, or used twice. A Line package also requires an id to start with a lowercase letter or digit, contain only lowercase letters, digits and hyphens, and be at most 40 characters long, and refuses the step names the orchestration uses itself (`work`, `fix`, `amend`, `submit-spec`, `submit-tickets`, `open-pr`, `wrapup-followup`, `wrapup-op`) and any id starting with `wrapup-` or `skill-`. A definition run directly applies none of these package checks.
- `kind`: "agent" or "gate" (required). Refused otherwise.
- `role`: who does the step (required non-empty string). For an agent node it may be left out when `station` names a Station that has a role; the Station's role is used then. Refused if missing or empty. In a Line package the Kernel is given a sandbox seat as every node's `role` instead (see `seat`); the original `role` is kept for matching `wrapup.role` and, on an agent node, to pick its role prompt. A gate has no `seat`: the package sets its seat the same way, keeping its `role` when that is already `implementer` or `reviewer`, else `implementer`.
- `needs`: ids of the nodes this node depends on (optional list of non-empty strings, default empty). Every id must be a node, and the needs must not form a cycle. Refused otherwise.
- `produces`: artifact names an agent node declares (optional list of non-empty strings, default empty; gate nodes cannot have it). Refused if an artifact is listed twice or the value is not a list of non-empty strings. A node with `produces` is done when `.sia/result.json` has `{"artifacts": {"<name>": "content"}}` with a non-empty value for every declared artifact. A node without `produces` is done with `{"handoff": "review"}`; in a custom definition (not the default Line) `{"done": ...}` also finishes a node, and the default Line's builder step also accepts `{"done": ...}`. Artifacts of the nodes it needs are passed to the next node's prompt. In a custom definition, a node that declares artifacts but answers with `{"done": ...}` without handing in all declared artifacts counts as done with no artifacts; the next node is told that it wrote only `done` and handed over nothing. The node named by `deliverable` is the exception: `done` without all its declared artifacts does not finish it; it stays the current node, is asked to hand over the missing artifacts, and the run closes as failed if it keeps failing to hand them over.
- `brief`: an agent node's instructions (optional string, default empty; gate nodes cannot have it). Refused if it is not a string. When omitted and a role file with the same name sits beside the definition (`foo.json` with `foo.roles.json`), that file supplies the prompt for the node's `role`. When an agent node has no `brief`, a Line package (and any caller of `check_roles_wired`) refuses at entry if an existing role file cannot be read or lacks a role that node needs. For a definition run directly, a non-empty `brief` replaces the role prompt. In a Line package the role prompt is kept and the `brief` is added after it. Both prompts also add the Station's general criteria and this Line's criteria when the Station is in the library used (the built-in Station library for a directly run definition; the package's Stations over the built-in ones for a Line package).
- `reject_to`: the node id a failed review sends work back to (optional string, default empty). It must be a strict upstream node (reachable along `needs`), not the node itself. Refused otherwise. It requires `max_reworks` of at least 1. Only a node whose Station has `reviews` can use `reject_to` or a non-zero `max_reworks`; parsing accepts them on any agent node, and running a definition (`check_executable`) refuses them on any other node. In a Line package (`sia/linepackage.py`), every agent node whose Station is a review Station must have both `reject_to` and `max_reworks`; a package that lacks them is refused at entry (error, exit code 2). The default Line and definitions loaded directly may leave them out. A node whose Station reviews and that sets `reject_to` (a review node) writes `{"verdict": "pass" or "fail", "report": "...", "artifacts": {...}}` in `.sia/result.json`; the verdict may be written first and artifacts handed in later. On fail, the target node and its downstream return to todo and one rework is counted for the target; after `max_reworks` reworks a further fail closes the run as failed.
- `max_reworks`: the most times a failed review may send work back (optional whole number, 0 or more, not a boolean). Refused if it is negative, not a whole number, or non-zero without `reject_to`; `reject_to` requires at least 1.
- `station`: the Station an agent node uses (optional string, default empty; see sia/station.py, library in sia/stations/). Refused if it is not a string, names no Station, or the Station's `runner` is not "agent" (gate nodes cannot have it). When `role` is omitted the Station's role is used; a Line may set its own `role` to replace it. For nodes that name a Station, the Station's inputs must come from the outputs of the nearest upstream Stations (gates are passed through); with no upstream Station the inputs must be in `request`. Refused if an input is missing; if an upstream agent node has no `station`, this input check is skipped. A review Station may not be the same Station as the one it reviews (a nearest upstream Station or the `reject_to` target); refused otherwise. A non-empty `criteria` list requires a `station`.
- `criteria`: requirements this Line adds to the Station (optional list of non-empty strings, default empty; agent nodes only). Refused if it is not a list of non-empty strings, or if it lists a requirement on an agent node that names no Station. A Station's requirements have two layers: general ones in the Station's `criteria` apply to every Line, and these apply only to this Line. `effective_criteria` returns the Station's criteria first and then this Line's, marking which layer each came from; prompts use it, and `sia lines` lists the Line's own criteria.
- `seat`: the sandbox identity of an agent node: "implementer" or "reviewer" (optional; gate nodes cannot have it). Refused if present and not one of the two. The Kernel knows only these two identities. In a Line package the Kernel is given this identity as the node's role. When `seat` is omitted, sia/linepackage.py derives it: `role` when it is already one of the two, else "reviewer" when the Station reviews and "implementer" otherwise. The original `role` is also matched by `wrapup.role` in a Line package: when `wrapup.role` is not itself one of the two seats, the seat of the first node (in dependency order) whose original role has that name is used. A definition run directly does not use `seat`.
- `op`: the Kernel operation a gate runs (required for a gate; must be a key of `GATE_OPS`, which maps each operation to the parameter names it needs: `review_copy` needs none, `open_pr` needs `title` and `body`). Refused otherwise.
- `params`: the gate's parameters (optional object, default empty; gate nodes only). Its keys must be exactly the parameter names of the gate's `op`. Each value is "<node>.<artifact>" or a non-empty list of those; each source must be an upstream node (reachable along `needs`) that lists the artifact in `produces`. Several sources for one parameter are joined in order with a blank line. Refused otherwise.

In a custom definition (not the default Line), node results follow these rules:
- `{"done": ...}` says that this node is done, and does not end the Line. For an ordinary node (not a review node) `done` finishes it with no artifacts, unless the node's declared artifacts are all handed in or `handoff` (for a node without `produces`) finishes it first. The node named by `deliverable` is the exception: `done` without all its declared artifacts does not finish it; it stays the current node, is asked to hand over the missing artifacts, and the run closes as failed if it keeps failing to hand them over. If another node is still unfinished, it runs next; the run ends when every node is finished. If a result carries both `done` and `give_up`, `done` is used. A request such as `skill` or `open_pr` may stand beside the artifacts in the same result at an ordinary agent node (as may `amend`, `submit_spec` or `submit_tickets`): the request is handled first, the artifacts are kept, and a request answered by the Kernel has its answer handed back to the node using that node's id as the step name. If the result also carried the node's complete artifacts, it counts as done once the request is handled (after a skill run, or when the node writes again after a Kernel answer) without handing the artifacts over again; `done` and `give_up` in a result with a request are not acted on. A `give_up` alone closes the run as failed (through `wrapup` when the Line has one). At an ordinary node, a result with `give_up` and complete artifacts (or `handoff` for a node without `produces`) finishes the node and its completion is used instead. Without `wrapup`, the run ends with the summary text of `done` (when the last node wrote `done` without handing in all declared artifacts) or `give_up`; when the last node finished by handing in artifacts, or (without `produces`) by `handoff`, the summary is the all-nodes-done sentence. A Line with `wrapup` wraps up first (pass or fail); if the wrapup node has not finished, `done` closes the run as failed. A review node (one with `reject_to`) follows its verdict; `done` alone does not complete it. With both `done` and `give_up` but no verdict, `done` is used, closing as passed unless `wrapup` is declared and its node has not finished. A review node that makes a request in the same result ignores the verdict, artifacts, `done` and `give_up` in that result.
- The node id `review` means nothing by itself, because a verdict is read where the Station has `reviews` (for a custom definition, a review node is a node whose Station has `reviews` and that sets `reject_to`, as above).

Reading validates once, where the data comes in: duplicate ids, unknown kind, missing role, unknown fields, missing needs, cycles, unsupported gate operations, bad params, bad after, bad wrapup, bad deliverable, a node with criteria but no Station, duplicate produces, a bad seat, a bad reject_to or max_reworks, and mismatched Station inputs are refused with DefinitionError. Execution is in sia/workflow.py.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, replace
from pathlib import Path

from sia import role as rolelib
from sia import station as stationlib

GATE_OPS = {"review_copy": (), "open_pr": ("title", "body")}
WRAPUP_REQUESTS = ("skill", "file_issue", "suggest_label")
TOP_KEYS = ("name", "purpose", "nodes", "after", "wrapup", "deliverable", "说明")  # the only list of top-level keys
KINDS = ("agent", "gate")
SEATS = ("implementer", "reviewer")  # the sandbox identities the Kernel knows; an agent node's seat must be one of them
_FIELDS = {"agent": {"id", "kind", "role", "needs", "produces", "brief", "reject_to", "max_reworks", "station", "criteria", "seat"},
           "gate": {"id", "kind", "role", "needs", "op", "params"}}


class DefinitionError(ValueError):
    pass


@dataclass(frozen=True)
class Node:
    id: str
    kind: str
    role: str
    needs: tuple = ()
    produces: tuple = ()
    brief: str = ""
    op: str = ""
    reject_to: str = ""
    max_reworks: int = 0
    station: str = ""
    reviews: bool = False  # the Station is a review Station (read from the Station, not from its name)
    params: tuple = ()  # gate parameters: ((name, ("node.artifact", ...)), ...)
    criteria: tuple = ()  # requirements this Line adds to the Station (the general layer is in the Station)
    seat: str = ""  # sandbox identity (one of SEATS); empty when omitted, derived by sia/linepackage.py for a Line package


@dataclass(frozen=True)
class Wrapup:
    node: str
    role: str
    requests: tuple = WRAPUP_REQUESTS
    skills: tuple | None = None  # skills that may be requested during wrapup; None means only the reviewer's skills


@dataclass(frozen=True)
class Definition:
    name: str
    nodes: tuple  # sorted by dependency: each node comes after the nodes it needs
    after: tuple = ()  # Stations the Kernel runs in order after all nodes are done
    wrapup: Wrapup | None = None  # closing step after passing (or closing as failed); none when omitted
    purpose: str = ""  # one-sentence purpose; empty when omitted
    deliverable: str = ""  # id of the node that produces the Deliverable; none appended when omitted
    roles: tuple = ()  # roles from the same-name role file: ((role name, prompt), ...); filled by load, not by parse from a message


ENTRY_INPUTS = frozenset({"request"})  # what the Line itself provides to the first Station


def _str_list(node: dict, key: str, nid: str, source: str) -> tuple:
    v = node.get(key, [])
    if not isinstance(v, list) or not all(isinstance(x, str) and x for x in v):
        raise DefinitionError(f'{source}: the node "{nid}" needs "{key}" to be a list of non-empty strings.')
    return tuple(v)


def _parse_node(raw, i: int, lib: dict, seen: set, source: str) -> Node:
    """All checks for one node; raises DefinitionError at the first problem."""
    if not isinstance(raw, dict):
        raise DefinitionError(f"{source}: the node at position {i + 1} must be an object.")
    nid = raw.get("id")
    if not isinstance(nid, str) or not nid:
        raise DefinitionError(f"{source}: the node at position {i + 1} is missing its id.")
    where = f'the node "{nid}"'
    if nid in seen:
        raise DefinitionError(f'{source}: there are two nodes with the id "{nid}".')
    kind = raw.get("kind")
    if kind not in KINDS:
        allowed = " or ".join(f'"{k}"' for k in KINDS)
        raise DefinitionError(f'{source}: {where} has "kind" set to {kind!r}; it must be {allowed}.')
    op = raw.get("op", "")
    if kind == "gate" and not (isinstance(op, str) and op in GATE_OPS):
        raise DefinitionError(f"{source}: {where} has the gate op {op!r}, which is not supported; "
                              f"the gate ops are: {', '.join(sorted(GATE_OPS))}.")
    role = raw.get("role")
    reviews = False
    sname = raw.get("station", "")
    if not isinstance(sname, str):
        raise DefinitionError(f'{source}: {where} needs "station" to be the name of a station (a string).')
    if sname and kind == "agent":
        st = lib.get(sname)
        if st is None:
            raise DefinitionError(f'{source}: {where} uses the station "{sname}", which is not in the station library.')
        if st.runner != "agent":
            raise DefinitionError(f'{source}: {where} uses the station "{sname}", which the Kernel runs; '
                                  f"it cannot be an agent node.")
        role = role if role is not None else st.role
        reviews = st.reviews
    if not isinstance(role, str) or not role:
        if kind == "agent":
            raise DefinitionError(f'{source}: {where} has no role; write "role" or name a "station" that has one.')
        raise DefinitionError(f'{source}: {where} has no role; every gate needs a "role".')
    extra = set(raw) - _FIELDS[kind]
    if extra:
        raise DefinitionError(f'{source}: {where} ({kind}) has unknown fields: {", ".join(sorted(extra))}.')
    params = _params(raw, nid, op, source) if op in GATE_OPS else ()
    brief = raw.get("brief", "")
    if not isinstance(brief, str):
        raise DefinitionError(f'{source}: {where} needs "brief" to be a string.')
    produces = _str_list(raw, "produces", nid, source) if kind == "agent" else ()
    extra_criteria = _str_list(raw, "criteria", nid, source) if kind == "agent" else ()
    if extra_criteria and not sname:
        raise DefinitionError(f'{source}: {where} has "criteria" but names no station; '
                              f"a Line can only add criteria to a station.")
    if len(set(produces)) != len(produces):
        dup = sorted({x for x in produces if produces.count(x) > 1})
        raise DefinitionError(f'{source}: {where} lists the same artifact twice: {", ".join(dup)}.')
    seat = raw.get("seat", "")
    if kind == "agent" and "seat" in raw and seat not in SEATS:
        allowed = " or ".join(f'"{s}"' for s in SEATS)
        raise DefinitionError(f'{source}: {where} has "seat" set to {seat!r}; it must be {allowed}.')
    reject_to = raw.get("reject_to", "")
    max_reworks = raw.get("max_reworks", 0)
    if not isinstance(reject_to, str):
        raise DefinitionError(f'{source}: {where} needs "reject_to" to be a node id (a string).')
    if not isinstance(max_reworks, int) or isinstance(max_reworks, bool) or max_reworks < 0:
        raise DefinitionError(f'{source}: {where} needs "max_reworks" to be a whole number, 0 or more.')
    if max_reworks and not reject_to:
        raise DefinitionError(f'{source}: {where} sets "max_reworks" without "reject_to"; '
                              f'to send work back, name the node with "reject_to".')
    if reject_to and max_reworks < 1:
        raise DefinitionError(f'{source}: {where} sets "reject_to" without "max_reworks"; '
                              f'give "max_reworks" a number of at least 1.')
    needs = _str_list(raw, "needs", nid, source)
    return Node(nid, kind, role, needs, produces, brief, op,
                reject_to, max_reworks, sname, reviews, params, extra_criteria, seat)


def _check_top_keys(obj: dict, source: str) -> None:
    """Unknown top-level keys are refused at run time too (a typo such as afterr must not silently do nothing)."""
    for k in obj:
        if k not in TOP_KEYS:
            raise DefinitionError(f'{source}: unknown top-level key "{k}"; '
                                  f"the top-level keys are: {', '.join(TOP_KEYS)}.")


def parse(obj, library: dict | None = None, source: str = "definition.json") -> Definition:
    """library: {Station name: Station}; defaults to the library in sia/stations/. Raises DefinitionError at the first problem."""
    lib = stationlib.default_library() if library is None else library
    if not isinstance(obj, dict) or not isinstance(obj.get("nodes"), list) or not obj["nodes"]:
        raise DefinitionError(f'{source}: a definition must be an object with a non-empty "nodes" list.')
    _check_top_keys(obj, source)
    name = obj.get("name", "")
    if not isinstance(name, str):
        raise DefinitionError(f'{source}: "name" must be a string.')
    purpose = obj.get("purpose", "")
    if not isinstance(purpose, str):
        raise DefinitionError(f'{source}: "purpose" must be a string.')
    nodes: dict[str, Node] = {}
    seen: set = set()
    for i, raw in enumerate(obj["nodes"]):
        n = _parse_node(raw, i, lib, seen, source)
        nodes[n.id] = n
        seen.add(n.id)
    for n in nodes.values():
        for d in n.needs:
            if d not in nodes:
                raise DefinitionError(f'{source}: the node "{n.id}" needs "{d}", which is not a node.')
    ordered, left = order_by_needs(list(nodes.values()), lambda n: n.id, lambda n: n.needs)
    if left:
        raise DefinitionError(f"{source}: the needs of these nodes form a cycle: "
                              f"{', '.join(sorted(n.id for n in left))}.")
    for n in nodes.values():
        _check_reject_target(nodes, n, source)
        _check_params(nodes, n, source)
    after = _after(obj.get("after", []), lib, source)
    for n in nodes.values():
        if n.station:
            _check_station(nodes, n, lib, source)
            _check_review_target(nodes, n, lib, source)
    if after:
        items = [(n.id, n.needs, n.station, n.kind) for n in ordered]
        for i, (s, provided, missing) in enumerate(after_flow(items, after, lib), 1):
            if missing:
                raise _io_error(source, s, lib[s], provided, missing, kernel=True)
    wrapup = _wrapup(obj.get("wrapup"), nodes, source)
    deliverable = _deliverable_node(obj.get("deliverable", ""), nodes, source)
    return Definition(name, tuple(ordered), after, wrapup, purpose, deliverable)



def _deliverable_node(raw, nodes: dict, source: str) -> str:
    if raw == "":
        return ""
    n = nodes.get(raw) if isinstance(raw, str) else None
    if n is None or n.kind != "agent" or not n.produces:
        raise DefinitionError(f'{source}: "deliverable" is {raw!r}; it must be the id of an agent node '
                              f'that lists what it hands on in "produces".')
    if any(raw in m.needs for m in nodes.values()):
        dep = next(m.id for m in nodes.values() if raw in m.needs)
        raise DefinitionError(f'{source}: the node "{raw}" named by "deliverable" must be a last node, '
                              f'but the node "{dep}" needs it.')
    return raw


def order_by_needs(items: list, id_of, needs_of):
    """Sort by dependency (each item after the items it needs, keeping original order when several are ready).
    Returns (sorted, items left out by a cycle). Shared by parse and sia lines so the ordering rule lives in one place."""
    ordered: list = []
    placed: set = set()
    while len(ordered) < len(items):
        ready = [n for n in items if id_of(n) not in placed and set(needs_of(n)) <= placed]
        if not ready:
            return ordered, [n for n in items if id_of(n) not in placed]
        ordered.append(ready[0])
        placed.add(id_of(ready[0]))
    return ordered, []


def _params(raw: dict, nid: str, op: str, source: str) -> tuple:
    where = f'the node "{nid}"'
    given = raw.get("params", {})
    if not isinstance(given, dict):
        raise DefinitionError(f'{source}: {where} needs "params" to be an object.')
    need = GATE_OPS[op]
    if set(given) != set(need):
        raise DefinitionError(f'{source}: {where} has the gate op "{op}", whose params must be exactly '
                              f'{", ".join(need) or "(none)"}; the node has '
                              f'{", ".join(sorted(given)) or "(none)"}.')
    out = []
    for k in need:
        v = given[k]
        refs = [v] if isinstance(v, str) else v
        if not isinstance(refs, list) or not refs or not all(isinstance(x, str) and x.count(".") == 1 for x in refs):
            raise DefinitionError(f'{source}: {where}: the param "{k}" must be "<node>.<artifact>" '
                                  f"or a list of those.")
        out.append((k, tuple(refs)))
    return tuple(out)


def _check_params(nodes: dict, n: Node, source: str) -> None:
    for k, refs in n.params:
        for ref in refs:
            src, art = ref.split(".")
            if src not in _ancestors(nodes, n.id):
                raise DefinitionError(f'{source}: the param "{k}" of the node "{n.id}" names "{src}", '
                                      f"which is not a node before it.")
            if art not in nodes[src].produces:
                raise DefinitionError(f'{source}: the param "{k}" of the node "{n.id}" names the artifact '
                                      f'"{art}" of "{src}", but "{src}" does not list it in "produces".')


def _wrapup(raw, nodes: dict, source: str):
    if raw is None:
        return None
    if not isinstance(raw, dict) or set(raw) - {"node", "role", "requests", "skills"}:
        raise DefinitionError(f'{source}: "wrapup" must be an object with only the keys '
                              f'node, role, requests and skills.')
    nid = raw.get("node")
    if not isinstance(nid, str) or nid not in nodes or nodes[nid].kind != "agent":
        raise DefinitionError(f'{source}: "wrapup" names the node {nid!r}; it must be an agent node.')
    role = raw.get("role", nodes[nid].role)
    if not isinstance(role, str) or not role:
        raise DefinitionError(f'{source}: "wrapup" needs "role" to be a non-empty string.')
    reqs = raw.get("requests", list(WRAPUP_REQUESTS))
    if not isinstance(reqs, list) or not all(isinstance(x, str) for x in reqs) or set(reqs) - set(WRAPUP_REQUESTS):
        raise DefinitionError(f'{source}: "wrapup" requests must come from: {", ".join(WRAPUP_REQUESTS)}.')
    skills = raw.get("skills")
    if skills is not None and (not isinstance(skills, list) or not all(isinstance(k, str) and k for k in skills)):
        raise DefinitionError(f'{source}: "wrapup" needs "skills" to be a list of skill names.')
    if skills:
        known = stationlib.skill_roles()
        bad = [k for k in skills if k not in known]
        if bad:
            raise DefinitionError(f'{source}: "wrapup" names skills that do not exist: {", ".join(bad)}; '
                                  f'the skills are: {", ".join(sorted(known))}.')
    return Wrapup(nid, role, tuple(reqs), None if skills is None else tuple(skills))


def _after(raw, lib: dict, source: str):
    if not isinstance(raw, list) or not all(isinstance(x, str) and x for x in raw):
        raise DefinitionError(f'{source}: "after" must be a list of station names.')
    for s in raw:
        if s not in lib:
            raise DefinitionError(f'{source}: "after" names the station "{s}", which is not in the station library.')
        if lib[s].runner != "kernel":
            raise DefinitionError(f'{source}: "after" names the station "{s}", which is not run by the Kernel; '
                                  f'"after" takes only stations with "runner": "kernel".')
    return tuple(raw)


def _upstream_stations(nodes: dict, nid: str):
    """The nearest upstream Station nodes of a node (gates are passed through); None when an upstream agent node names no Station (nothing to check)."""
    out: list[str] = []
    for d in nodes[nid].needs:
        if nodes[d].station:
            out.append(d)
        elif nodes[d].kind == "gate":
            sub = _upstream_stations(nodes, d)
            if sub is None:
                return None
            out.extend(sub)
        else:
            return None
    return out


def effective_criteria(st, extra=()) -> list:
    """A Station's effective criteria = general layer (from the Station) + this Line's. Returns [(criterion, added_by_this_line)]."""
    return [(c, False) for c in st.criteria] + [(c, True) for c in extra]


def missing_inputs(st, provided: set) -> list:
    """What a Station needs that the Stations before it did not hand on."""
    return [i for i in st.inputs if i not in provided]


def after_flow(items, after, lib: dict) -> list:
    """What each Station in `after` gets and misses: [(name, set of inputs or None, missing list)] (shared by parse and sia lines).
    items: [(node id, needs, Station name, kind)]. The first Station gets the union of what the tail agent nodes (agent nodes no other
    node needs) produce; each later Station gets the outputs of the one before. When a tail node names no Station or a Station is
    not in the library, what it gets cannot be known: it gets None and misses nothing."""
    needed = {d for _, needs, _, _ in items for d in needs}
    tails = [sname for nid, _, sname, kind in items if nid not in needed and kind == "agent"]
    provided = set().union(*(lib[t].outputs for t in tails)) if all(t in lib for t in tails) else None
    out = []
    for s in after:
        st = lib.get(s)
        out.append((s, None if provided is None else set(provided),
                    missing_inputs(st, provided) if st is not None and provided is not None else []))
        provided = set(st.outputs) if st is not None else None
    return out


def _io_error(source: str, label: str, st, provided: set, missing: list, kernel: bool = False) -> DefinitionError:
    names = ", ".join(f'"{m}"' for m in missing)
    got = ", ".join(sorted(provided)) or "none"
    if kernel:
        return DefinitionError(f'{source}: "after" names the station "{st.name}", which needs {names} '
                               f'as input, but the station before it does not hand that on '
                               f'(what it hands on: {got}).')
    return DefinitionError(f'{source}: {label} uses the station "{st.name}", which needs {names} as input, '
                           f'but no station before it hands that on (what they hand on: {got}).')


def _check_station(nodes: dict, n: Node, lib: dict, source: str) -> None:
    st = lib[n.station]
    prev = _upstream_stations(nodes, n.id)
    if prev is not None:
        provided = set().union(*(lib[nodes[p].station].outputs for p in prev)) if prev else set(ENTRY_INPUTS)
        missing = missing_inputs(st, provided)
        if missing:
            raise _io_error(source, f'the node "{n.id}"', st, provided, missing)


def _check_review_target(nodes: dict, n: Node, lib: dict, source: str) -> None:
    st = lib[n.station]
    prev = _upstream_stations(nodes, n.id)
    if st.reviews:
        reviewed = [nodes[p].station for p in (prev or [])] + ([nodes[n.reject_to].station] if n.reject_to in nodes else [])
        if st.name in reviewed:
            raise DefinitionError(f'{source}: the node "{n.id}" uses the review station "{st.name}", '
                                  f"which cannot review what the same station made.")


def _ancestors(nodes: dict, nid: str) -> set:
    seen: set[str] = set()
    stack = list(nodes[nid].needs)
    while stack:
        cur = stack.pop()
        if cur not in seen:
            seen.add(cur)
            stack.extend(nodes[cur].needs)
    return seen


def _check_reject_target(nodes: dict, n: Node, source: str) -> None:
    # Adapted from LoopForge internal/domain/workflow_reject.go: only a strict upstream target is allowed, so sending work back cannot form a cycle.
    if not n.reject_to:
        return
    if n.reject_to not in nodes:
        raise DefinitionError(f'{source}: the node "{n.id}" sends an issue back to "{n.reject_to}", '
                              f"which is no node before it.")
    if n.reject_to == n.id:
        raise DefinitionError(f'{source}: the node "{n.id}" sends an issue back to itself; '
                              f"it must name a node before it.")
    if n.reject_to not in _ancestors(nodes, n.id):
        raise DefinitionError(f'{source}: the node "{n.id}" sends an issue back to "{n.reject_to}", '
                              f"which is no node before it.")


def _check_executable_node(n: Node, source: str) -> None:
    if (n.reject_to or n.max_reworks) and not n.reviews:
        raise DefinitionError(f'{source}: the node "{n.id}" has "reject_to" or "max_reworks", '
                              f"but it does not use a review station; only a review node can send work back.")


def check_executable(defn: Definition, source: str = "definition.json") -> None:
    """Fields the runtime (sia/workflow.py) does not execute: refuse them loudly instead of ignoring them.
    reject_to / non-zero max_reworks only take effect on a node whose Station reviews; refusing them on other nodes.
    The matching check for role files is check_roles_wired."""
    for n in defn.nodes:
        _check_executable_node(n, source)


def _roles_file(path: str) -> Path:
    p = Path(path)
    return p.with_name(p.stem + ".roles.json")


def check_roles_wired(defn: Definition, path: str) -> None:
    """When a same-name role file sits beside the definition (foo.json with foo.roles.json), an agent node without a brief
    takes the role prompt for its role (workflow._enter); if the role file is unreadable or lacks that role, the agent would
    get only the role name, so this refuses at entry."""
    f = _roles_file(path)
    bare = [n for n in defn.nodes if n.kind == "agent" and not n.brief]
    if not f.exists() or not bare:
        return
    try:
        roles = rolelib.load(str(f))
    except rolelib.RoleError as e:
        detail = str(e)
        prefix = f"{f.name}: "
        if detail.startswith(prefix):
            detail = detail[len(prefix):]
        ids = ", ".join(f'"{n.id}"' for n in bare)
        raise DefinitionError(f"{f.name}: the nodes without a brief ({ids}) need a prompt from this file, "
                              f"but it is not usable: {detail}") from e
    missing = rolelib.missing_roles(Definition(defn.name, tuple(bare)), roles)
    if missing:
        names = ", ".join(f'"{m}"' for m in missing)
        ids = ", ".join(f'"{n.id}"' for n in bare if n.role in missing)
        raise DefinitionError(f"{f.name}: no role named {names}; the nodes that have no brief need it: {ids}.")


def load(path: str, library: dict | None = None) -> Definition:
    """library: the Station library; defaults to sia/stations/ (for a Line package, the package's Stations layered on top)."""
    p = Path(path)
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError) as e:
        raise DefinitionError(f"{p.name}: cannot read this definition file: {e}") from e
    defn = parse(data, library, source=p.name)
    try:
        roles = tuple((r.name, r.prompt) for r in rolelib.load(str(_roles_file(path))).values())
    except rolelib.RoleError:
        roles = ()  # a missing or bad role file is reported at entry by check_roles_wired (only when a node needs it)
    return replace(defn, roles=roles)
