"""角色定义：格式与读取（工作项 #85；吸收清单单 2 的 L2）。属于 SIA 可改部分。

角色是一个 JSON 对象：{"name", "description", "prompt", "skills", "artifacts"}。改写自 LoopForge
internal/domain/agent.go 的 AgentDefinition，只取 SIA 用得上的几项：
- name：角色名，流程定义里节点的 role 按它取（必填）；
- prompt：这个角色的整段说明（必填），工作领域、任务、产物、限制写在一起；
- description：一句话，给人看；
- skills：这个角色可以请求的技能名列表（技能分工表由各角色的 skills 推出，不另放一处）；
- artifacts：目前没有任何代码读取这个字段（决定方在 #53 选了"不加"），只为读得进 product-delivery.roles.json
  这份从 LoopForge 吸收的原文而保留；在 default.roles.json 里写它不会有任何作用。
一个角色文件是 {"roles": [角色, ...]}。读取时一次校验：重复名、缺字段、多余字段都拒绝，报 RoleError。
"""

from __future__ import annotations

import json
from dataclasses import dataclass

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


def _names(raw: dict, key: str, where: str) -> tuple:
    v = raw.get(key, [])
    if not isinstance(v, list) or not all(isinstance(x, str) and x for x in v):
        raise RoleError(f"{where}的 {key} 必须是非空字符串列表")
    return tuple(v)


def parse(obj) -> dict:
    """返回 {角色名: Role}。"""
    if not isinstance(obj, dict) or not isinstance(obj.get("roles"), list) or not obj["roles"]:
        raise RoleError("角色文件必须是带非空 roles 列表的对象")
    roles: dict[str, Role] = {}
    for i, raw in enumerate(obj["roles"]):
        if not isinstance(raw, dict):
            raise RoleError(f"第 {i + 1} 个角色必须是对象")
        name = raw.get("name")
        if not isinstance(name, str) or not name:
            raise RoleError(f"第 {i + 1} 个角色缺 name")
        where = f"角色 {name}"
        if name in roles:
            raise RoleError(f"重复的角色名：{name}")
        extra = set(raw) - _FIELDS
        if extra:
            raise RoleError(f"{where}有不支持的字段：{', '.join(sorted(extra))}")
        prompt = raw.get("prompt")
        if not isinstance(prompt, str) or not prompt.strip():
            raise RoleError(f"{where}缺 prompt")
        description = raw.get("description", "")
        if not isinstance(description, str):
            raise RoleError(f"{where}的 description 必须是字符串")
        roles[name] = Role(name, prompt, description, _names(raw, "skills", where), _names(raw, "artifacts", where))
    return roles


def load(path: str) -> dict:
    try:
        with open(path, encoding="utf-8") as f:
            return parse(json.load(f))
    except (OSError, ValueError) as e:  # ValueError 含 JSONDecodeError 和 UnicodeDecodeError
        raise RoleError(f"读不了角色文件 {path}：{e}") from e


def skill_roles(roles: dict) -> dict:
    """技能分工表：由各角色的 skills 推出 {技能: 角色名}；同一技能出现在两个角色里就报错。"""
    out: dict[str, str] = {}
    for name, r in roles.items():
        for skill in r.skills:
            if skill in out:
                raise RoleError(f"技能 {skill} 同时属于 {out[skill]} 和 {name}")
            out[skill] = name
    return out


def missing_roles(defn, roles: dict) -> list:
    """流程定义里用到、角色文件里没有的角色名（排序、去重）。"""
    return sorted({n.role for n in defn.nodes if n.kind == "agent"} - set(roles))
