"""Station 定义：格式与读取（工作项 #142）。属于 SIA 可改部分。

一站是一份独立、可跨 Line 复用的 JSON 数据文件，放在 sia/stations/，文件里一个对象：

- name：站名，库里唯一，Line 的节点按它引用（必填）。
- purpose：这一站干什么（必填）。
- criteria：合格标准，非空字符串列表（必填）。
  这里的 criteria 只是**通用层**：任何 Line 复用都成立的要求。只对某条 Line 成立的要求不写在这里，
  写在那条 Line 定义里引用这一站的节点的 criteria 字段（见 sia/definition.py）；合起来用 definition.effective_criteria。
- runner："agent"（由智能体做）或 "kernel"（由内核做，如检查、换上；Line 里写在 after 里）。
- reviews：是不是审查类的站（可省略，默认否）。审查类的站不能审它自己：见 sia/definition.py 的校验。
- agents：位置。runner 为 agent 时恰好一个 {"role": 角色名, "skills": [可请求的技能]}；
  一站多个 Agent 合作留给以后的项，现在多于一个就拒绝。runner 为 kernel 时必须为空。
  这里的 role 和 skills 是默认的位置：Line 的节点可以换成自己的角色，换了以后技能以那条 Line 的角色文件为准。
  技能的唯一来源是角色文件；站里写的一份只对用默认角色的 Line 成立，由测试钉住一致。
- inputs / outputs：进出，非空字符串列表，是产物的“种类”名，不是某条 Line 里的产物名。
  相邻两站要对得上：后一站的每个 input 必须出现在前面相邻站的 outputs 里（见 sia/definition.py）。
  Line 自己提供的入口只有 "request"。要原样往后传的东西，要在 outputs 里再写一遍。
- environment：环境**需求**，{"reads": [...], "writes": [...], "tools": [...]}，各项可省略。
  只是声明。按它配置隔离要改内核，不在 SIA 可改部分里做。待决定方安排的内核变更：让内核读取站的
  environment（reads / writes / tools），按它给每一站配置读写范围和可用工具；原因是现在隔离是内核里固定的一套，
  站里声明的需求没有任何东西去执行。

读取时一次校验：缺字段、多余字段、类型不对、重名都拒绝，报 StationError。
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
    role: str = ""      # runner 为 agent 时的那一个 Agent 的角色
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
    """读一个目录里的全部 *.json，返回 {站名: Station}；站名重复报错。"""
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
