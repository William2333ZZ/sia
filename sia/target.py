"""Target descriptions; see docs/target.md."""

from __future__ import annotations

import json
import re
from pathlib import Path

DIR = Path(__file__).parent / "targets"
REVIEW_COPY = "copy"  # Directory name of the review copy in the review area.

_PROJECT_KEYS = {"name": str, "repo": str, "branch": str, "check": list, "check_text": str, "empty": bool}
_NOTE_KEYS = {"label", "sections", "template", "prompt", "number_section", "forbid_cost"}
_NOTE_OPTIONAL_KEYS = {"aliases", "legacy", "lang"}  # aliases: 别的标题写法 -> 小节名；legacy: 旧版交付说明的三节标题，仍算合格；lang: "en" 时不合格原因用英文说
_STR_KEYS = ("name", "review_range", "followup_prefix", "not_adopted")
_OPTIONAL_STR_KEYS = ("wrapup_extra", "source_close")


class TargetError(ValueError):
    pass


def _validate(t: dict, whose: str) -> dict:
    bad = [k for k in _STR_KEYS if not isinstance(t.get(k), str)]
    bad += [k for k in _OPTIONAL_STR_KEYS if k in t and not isinstance(t[k], str)]
    n = t.get("note")
    aliases = n.get("aliases", {}) if isinstance(n, dict) else None
    legacy = n.get("legacy", []) if isinstance(n, dict) else None
    if not (isinstance(n, dict) and _NOTE_KEYS <= set(n) <= _NOTE_KEYS | _NOTE_OPTIONAL_KEYS
            and isinstance(aliases, dict)
            and all(isinstance(k, str) and isinstance(v, str) for k, v in aliases.items())
            and isinstance(legacy, list) and all(isinstance(h, str) and h in aliases for h in legacy)
            and ("lang" not in n or n["lang"] in ("en", "zh"))
            and isinstance(n["sections"], list) and n["sections"]
            and isinstance(n["template"], str) and isinstance(n["prompt"], str) and isinstance(n["label"], str)
            and isinstance(n["forbid_cost"], bool)
            and (n["number_section"] in n["sections"] or n["number_section"] is None)):
        bad.append("note")
    if bad:
        raise TargetError(f"the target description of {whose} has missing or wrong fields ({', '.join(bad)})")
    return t


def _sub(value, mapping: dict):
    """Replace {key} once; substituted values are not expanded again."""
    if isinstance(value, str):
        return re.sub(r"\{(\w+)\}", lambda m: mapping.get(m.group(1), m.group(0)), value)
    if isinstance(value, list):
        return [_sub(v, mapping) for v in value]
    if isinstance(value, dict):
        return {k: _sub(v, mapping) for k, v in value.items()}
    return value


def _load(name: str) -> dict:
    return json.loads((DIR / name).read_text(encoding="utf-8"))


def sia() -> dict:
    return _validate(_load("sia.json"), "SIA")


def from_project(project) -> dict:
    if not isinstance(project, dict):
        raise TargetError("project must be an object")
    words = {str: "text that is not empty", list: "a list", bool: "true or false"}
    for k, typ in _PROJECT_KEYS.items():
        if not isinstance(project.get(k), typ) or (typ is str and not project[k].strip()):
            raise TargetError(f"{k} of project is missing or wrong (it has to be {words[typ]})")
    raw = _load("project.json")
    t = _sub(raw, {"name": project["name"]})
    t["project"] = dict(project)
    return _validate(t, f"the project {project['name']}")


def for_input(msg: dict) -> dict:
    return from_project(msg["project"]) if "project" in msg else SIA


SIA = sia()
