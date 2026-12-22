"""对象说明：软件开发 Line 此刻在给谁干活（工作项 #497）。属于 SIA 可改部分。

提示词里所有“因对象而异”的话——仓库是什么、开工前先读什么、检查命令是什么、收尾材料叫什么、
后续单怎么提——都从一份对象说明里取，编排代码里不写死。字段见 docs/target.md。
- SIA 自己的那一份是数据文件 targets/sia.json；编排输入里没有 `project` 键时用它，提示词与以往逐字相同。
- 有 `project` 键（内核派到登记的外部项目上，ADR-0025）时，由 targets/project.json 这份模板和 `project` 的各字段生成。
`project` 的形状由内核定死：name、repo、branch、check（argv）、check_text（同一条命令写成一行）、empty（布尔）。
"""

from __future__ import annotations

import json
import re
from pathlib import Path

DIR = Path(__file__).parent / "targets"
REVIEW_COPY = "copy"  # 把关区里审查副本的目录名；对象说明里写 @@COPY@@
REQUEST = "@@REQUEST@@"  # work_brief 里需求文字的位置

_PROJECT_KEYS = {"name": str, "repo": str, "branch": str, "check": list, "check_text": str, "empty": bool}
_NOTE_KEYS = {"label", "sections", "template", "prompt", "number_section", "skipped_section", "forbid_cost"}
_NOTE_OPTIONAL_KEYS = {"aliases"}  # #1062：别的标题写法 -> 小节名；可以没有，有就必须是字符串到字符串的对象
_STR_KEYS = ("name", "pass_rule", "regress_rule", "work_brief", "review_range", "followup_prefix", "not_adopted",
             "after_land", "pass_next")
_OPTIONAL_STR_KEYS = ("wrapup_extra", "source_close")  # 可以没有；有就必须是字符串


class TargetError(ValueError):
    pass


def _validate(t: dict, where: str) -> dict:
    bad = [k for k in _STR_KEYS if not isinstance(t.get(k), str)]
    bad += [k for k in _OPTIONAL_STR_KEYS if k in t and not isinstance(t[k], str)]
    for grp in ("intro", "read_first"):
        g = t.get(grp)
        if not (isinstance(g, dict) and all(isinstance(g.get(r), str) for r in ("implementer", "reviewer"))):
            bad.append(grp)
    n = t.get("note")
    aliases = n.get("aliases", {}) if isinstance(n, dict) else None
    if not (isinstance(n, dict) and _NOTE_KEYS <= set(n) <= _NOTE_KEYS | _NOTE_OPTIONAL_KEYS
            and isinstance(aliases, dict)
            and all(isinstance(k, str) and isinstance(v, str) for k, v in aliases.items())
            and isinstance(n["sections"], list) and n["sections"]
            and isinstance(n["template"], str) and isinstance(n["prompt"], str) and isinstance(n["label"], str)
            and isinstance(n["forbid_cost"], bool) and n["skipped_section"] in n["sections"] and (n["number_section"] in n["sections"] or n["number_section"] is None)):
        bad.append("note")
    if REQUEST not in str(t.get("work_brief")):
        bad.append("work_brief（要含 @@REQUEST@@）")
    if bad:
        raise TargetError(f"{where}的对象说明不合格，有问题的字段：{'、'.join(bad)}")
    return t


def _sub(value, mapping: dict):
    """一次性替换 {键}：值里即使带着 {…} 也不会被再替换一遍。"""
    if isinstance(value, str):
        return re.sub(r"\{(\w+)\}", lambda m: mapping.get(m.group(1), m.group(0)), value).replace("@@COPY@@", REVIEW_COPY)
    if isinstance(value, list):
        return [_sub(v, mapping) for v in value]
    if isinstance(value, dict):
        return {k: _sub(v, mapping) for k, v in value.items()}
    return value


def _load(name: str) -> dict:
    return json.loads((DIR / name).read_text(encoding="utf-8"))


def sia() -> dict:
    """SIA 自己的那一份。"""
    return _validate(_sub(_load("sia.json"), {}), "SIA")


def from_project(project) -> dict:
    """由编排输入里的 `project` 生成对象说明；字段不全或类型不对就报 TargetError。"""
    if not isinstance(project, dict):
        raise TargetError("project 必须是对象")
    words = {str: "非空文字", list: "数组", bool: "布尔"}
    for k, typ in _PROJECT_KEYS.items():
        if not isinstance(project.get(k), typ) or (typ is str and not project[k].strip()):
            raise TargetError(f"project 的 {k} 缺失或类型不对（需要{words[typ]}）")
    raw = _load("project.json")
    hint = raw["first_order"] if project["empty"] else raw["not_first_order"]
    mapping = {"name": project["name"], "repo": project["repo"], "branch": project["branch"],
               "check_text": project["check_text"], "first_hint": hint + "\n"}
    t = _sub({k: v for k, v in raw.items() if k not in ("first_order", "not_first_order")}, mapping)
    t["project"] = dict(project)
    return _validate(t, f"项目 {project['name']} ")


def for_input(msg: dict) -> dict:
    """编排输入对应的对象说明：没有 `project` 键用 SIA 那份（有键但为 null 也报错，不悄悄当成 SIA）。"""
    return from_project(msg["project"]) if "project" in msg else SIA


SIA = sia()
