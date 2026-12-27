"""A role: the prompt that a node of a Line gets, found by its name.

A role file is {"roles": [{"name", "prompt", "description", "skills", "artifacts"}, ...]}, and only `name` and `prompt`
are required. parse names the first fault in a RoleError. `skills` are those that the role may ask for. SIA does
nothing with `artifacts`. It is allowed so that older files still load.

The shape comes from LoopForge's AgentDefinition (internal/domain/agent.go).
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

_FIELDS = {"name", "description", "prompt", "skills", "artifacts"}


class RoleError(ValueError):
    pass


@dataclass(frozen=True)
class Role:
    name: str
    prompt: str
    description: str = ""
    skills: tuple = ()
    artifacts: tuple = ()


def _names(raw: dict, key: str, place: str, source: str) -> tuple:
    v = raw.get(key, [])
    if not isinstance(v, list) or not all(isinstance(x, str) and x for x in v):
        raise RoleError(f'{source}: {place} needs "{key}" to be a list of non-empty strings.')
    return tuple(v)


def parse(obj, source: str = "definition.roles.json") -> dict:
    """Returns {role name: Role}."""
    if not isinstance(obj, dict) or not isinstance(obj.get("roles"), list) or not obj["roles"]:
        raise RoleError(f'{source}: a role file must be an object with a non-empty "roles" list.')
    roles: dict[str, Role] = {}
    for i, raw in enumerate(obj["roles"]):
        if not isinstance(raw, dict):
            raise RoleError(f"{source}: the role at position {i + 1} must be an object.")
        name = raw.get("name")
        if not isinstance(name, str) or not name:
            raise RoleError(f"{source}: the role at position {i + 1} is missing its name.")
        place = f'the role "{name}"'
        if name in roles:
            raise RoleError(f'{source}: there are two roles named "{name}".')
        extra = set(raw) - _FIELDS
        if extra:
            raise RoleError(f'{source}: {place} has unknown fields: {", ".join(sorted(extra))}.')
        prompt = raw.get("prompt")
        if not isinstance(prompt, str) or not prompt.strip():
            raise RoleError(f"{source}: {place} is missing its prompt (a non-empty string).")
        description = raw.get("description", "")
        if not isinstance(description, str):
            raise RoleError(f'{source}: {place} needs "description" to be a string.')
        roles[name] = Role(name, prompt, description, _names(raw, "skills", place, source),
                           _names(raw, "artifacts", place, source))
    return roles


def load(path: str) -> dict:
    p = Path(path)
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError) as e:  # ValueError covers JSONDecodeError and UnicodeDecodeError
        raise RoleError(f"{p.name}: cannot read this role file: {e}") from e
    return parse(data, source=p.name)


def skill_roles(roles: dict, source: str = "definition.roles.json") -> dict:
    """The skill table: {skill: role name} derived from each role's skills; a skill in two roles is an error."""
    out: dict[str, str] = {}
    for name, r in roles.items():
        for skill in r.skills:
            if skill in out:
                raise RoleError(f'{source}: the skill "{skill}" is in both the role "{out[skill]}" and the role "{name}".')
            out[skill] = name
    return out


def missing_roles(defn, roles: dict) -> list:
    """Role names the definition uses that the role file lacks (sorted, unique)."""
    return sorted({n.role for n in defn.nodes if n.kind == "agent"} - set(roles))
