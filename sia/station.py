"""A Station: one JSON file in `stations/`, made so that more than one Line can use it.

parse_station checks one file and names the first fault in a StationError. What the checks do not say:

- `criteria` hold in every Line that uses the station. What one Line asks on top stands in the `criteria` of its node.
- `inputs` and `outputs` are kinds of things, not the names of one Line's artifacts. A station may take in only what the
  stations right before it put out, and the first one only "request" (definition.py checks it). So a station that
  passes something on lists it in its own `outputs` again.
- A node without a `role` takes the one in `agents`.
- SIA does not act on `environment`. It tells a reader what the station needs.
- The `skills` of `implement` and `review` are the ones that a builder and a reviewer may ask for, on every Line
  (skill_roles). SIA does not act on those of another station.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

RUNNERS = ("agent", "kernel")
STATIONS_DIR = Path(__file__).parent / "stations"
_FIELDS = {"name", "purpose", "criteria", "runner", "reviews", "agents", "inputs", "outputs", "environment"}
_ENV_FIELDS = {"reads", "writes", "tools"}


class StationError(ValueError):
    pass


@dataclass(frozen=True)
class Station:
    name: str
    purpose: str
    criteria: tuple
    runner: str
    inputs: tuple
    outputs: tuple
    reviews: bool = False
    role: str = ""      # the one agent's role when runner is agent
    skills: tuple = ()
    reads: tuple = ()
    writes: tuple = ()
    tools: tuple = ()


def _strs(raw: dict, key: str, where: str, required: bool, source: str) -> tuple:
    v = raw.get(key, None if required else [])
    if not isinstance(v, list) or not all(isinstance(x, str) and x for x in v) or (required and not v):
        kind = "a non-empty list of non-empty strings" if required else "a list of non-empty strings"
        raise StationError(f'{source}: {where} needs "{key}" to be {kind}.')
    return tuple(v)


def parse_station(raw, source: str | None = None) -> Station:
    if source is None:
        raw_name = raw.get("name") if isinstance(raw, dict) else None
        source = f"stations/{raw_name}.json" if isinstance(raw_name, str) and raw_name else "stations/<unnamed>.json"
    if not isinstance(raw, dict):
        raise StationError(f"{source}: a station must be a JSON object.")
    name = raw.get("name")
    if not isinstance(name, str) or not name:
        raise StationError(f"{source}: this station is missing its name.")
    where = f'the station "{name}"'
    extra = set(raw) - _FIELDS
    if extra:
        raise StationError(f'{source}: {where} has unknown fields: {", ".join(sorted(extra))}.')
    purpose = raw.get("purpose")
    if not isinstance(purpose, str) or not purpose.strip():
        raise StationError(f'{source}: {where} is missing its "purpose".')
    runner = raw.get("runner")
    if runner not in RUNNERS:
        allowed = " or ".join(f'"{r}"' for r in RUNNERS)
        raise StationError(f'{source}: {where} has "runner" set to {runner!r}; it must be {allowed}.')
    reviews = raw.get("reviews", False)
    if not isinstance(reviews, bool):
        raise StationError(f'{source}: {where} needs "reviews" to be true or false.')
    agents = raw.get("agents", [])
    if not isinstance(agents, list) or not all(isinstance(a, dict) for a in agents):
        raise StationError(f'{source}: {where} needs "agents" to be a list of objects.')
    role, skills = "", ()
    if runner == "kernel":
        if agents:
            raise StationError(f'{source}: {where} is run by the Kernel, so its "agents" must be empty.')
    else:
        if len(agents) != 1:
            raise StationError(f'{source}: {where} needs exactly one agent (several agents at one Station are not supported yet).')
        a = agents[0]
        bad = set(a) - {"role", "skills"}
        if bad:
            raise StationError(f'{source}: {where}: its agent has unknown fields: {", ".join(sorted(bad))}.')
        role = a.get("role")
        if not isinstance(role, str) or not role:
            raise StationError(f'{source}: {where}: its agent is missing its "role".')
        skills = _strs(a, "skills", f"{where}'s agent", False, source)
    env = raw.get("environment", {})
    if not isinstance(env, dict) or set(env) - _ENV_FIELDS:
        raise StationError(f'{source}: {where} needs "environment" to be an object with only these keys: {", ".join(sorted(_ENV_FIELDS))}.')
    return Station(name, purpose, _strs(raw, "criteria", where, True, source), runner,
                   _strs(raw, "inputs", where, True, source), _strs(raw, "outputs", where, True, source), reviews, role, skills,
                   _strs(env, "reads", f"{where}'s environment", False, source),
                   _strs(env, "writes", f"{where}'s environment", False, source),
                   _strs(env, "tools", f"{where}'s environment", False, source))


def load_dir(path) -> dict:
    """Reads every *.json in a folder and returns {name: Station}; a repeated name is an error."""
    lib: dict[str, Station] = {}
    for p in sorted(Path(path).glob("*.json")):
        source = f"stations/{p.name}"
        try:
            with open(p, encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, ValueError) as e:
            raise StationError(f"{source}: cannot read this station file: {e}") from e
        st = parse_station(data, source=source)
        if st.name in lib:
            raise StationError(f'{source}: the station name "{st.name}" is used by two files in stations/.')
        lib[st.name] = st
    return lib


_default: dict | None = None


def default_library() -> dict:
    global _default
    if _default is None:
        _default = load_dir(STATIONS_DIR)
    return _default


def skill_roles() -> dict:
    """Which role may ask for a skill: {skill: role}, as the stations `implement` and `review` name them."""
    lib = default_library()
    return {skill: lib[name].role for name in ("implement", "review") for skill in lib[name].skills}
