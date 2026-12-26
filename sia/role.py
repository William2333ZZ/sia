"""角色定义：格式与读取（工作项 #85；吸收清单单 2 的 L2）。属于 SIA 可改部分。

角色是一个 JSON 对象：{"name", "description", "prompt", "skills", "artifacts"}。改写自 LoopForge
internal/domain/agent.go 的 AgentDefinition，只取 SIA 用得上的几项：
- name：角色名，流程定义里节点的 role 按它取（必填）；
- prompt：这个角色的整段说明（必填），工作领域、任务、产物、限制写在一起；
- description：一句话，给人看；
- skills：这个角色可以请求的技能名列表（技能分工表由各角色的 skills 推出，不另放一处）；
- artifacts：目前没有任何代码读取这个字段（决定方在 #53 选了"不加"），只为读得进带 artifacts 的角色文件而保留；
  这份从 LoopForge 吸收的原文而保留；在 default.roles.json 里写它不会有任何作用。
一个角色文件是 {"roles": [角色, ...]}。读取时一次校验：重复名、缺字段、多余字段都拒绝，报 RoleError。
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
    """返回 {角色名: Role}。"""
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
    except (OSError, ValueError) as e:  # ValueError 含 JSONDecodeError 和 UnicodeDecodeError
        raise RoleError(f"{p.name}: cannot read this role file: {e}") from e
    return parse(data, source=p.name)


def skill_roles(roles: dict, source: str = "definition.roles.json") -> dict:
    """技能分工表：由各角色的 skills 推出 {技能: 角色名}；同一技能出现在两个角色里就报错。"""
    out: dict[str, str] = {}
    for name, r in roles.items():
        for skill in r.skills:
            if skill in out:
                raise RoleError(f'{source}: the skill "{skill}" is in both the role "{out[skill]}" and the role "{name}".')
            out[skill] = name
    return out


def missing_roles(defn, roles: dict) -> list:
    """流程定义里用到、角色文件里没有的角色名（排序、去重）。"""
    return sorted({n.role for n in defn.nodes if n.kind == "agent"} - set(roles))
