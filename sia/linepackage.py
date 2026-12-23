"""按现场里的 Line 包走（工作项 #667，Part of ADR-0030）。属于 SIA 可改部分。

内核可以把一条写在别处的 Line 放进每次项目 Run 的现场：编排输入最外层带
{"line": {"name": "…", "dir": "<绝对路径，只读>"}}（只在有 project 时出现）。dir 里一定有 definition.json，
可能有 definition.roles.json、stations/*.json、tools/。这里把包读成一份能直接交给 sia/workflow.py 跑的定义：

- 定义取 dir/definition.json，它的 name 必须等于 line.name；同名角色文件取 dir/definition.roles.json；
- 站：先找 dir/stations/，再找 sia/stations/，同名的用包里的；
- 身份和站分开：内核只认两个沙箱身份（SEATS）。每个智能体节点的身份（seat）是：写了 seat 就用它；
  没写时 role 本来就是这两个之一就用它；否则引用审查类站（站的 reviews 为真）的是 reviewer，其余是 implementer。
  交给内核的 role 是 seat，station 是节点 id；原来的 role 只用来从角色文件取提示词。闸门的 role 同样换成 seat；
- 节点 id 要合内核对 station 的写法（小写字母或数字开头，可含连字符，最长 40），且不能撞上编排自己用的步骤名；
- 现场里 dir/tools/ 的脚本清单一并带出，写进每一站的提示词。

读不了、不合格、name 对不上都抛 DefinitionError（orchestrate 报错、退出码 2），不改走默认 Line。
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
# 编排自己用的步骤名：节点 id 不能撞上，否则历史里分不清
RESERVED_IDS = frozenset({"work", "fix", "amend", "submit-spec", "submit-tickets", "open-pr", "wrapup-followup", "wrapup-op"})
RESERVED_PREFIXES = ("wrapup-", "skill-")


@dataclass(frozen=True)
class LinePackage:
    name: str
    dir: str
    defn: definition.Definition  # 节点的 role 已换成 seat
    library: dict  # 站库：包里的站叠在 sia/stations/ 上
    role_of: dict  # 节点 id -> 原来的 role（角色文件里的角色名）
    role_prompts: dict  # 角色名 -> 角色文件里的提示词
    tools: tuple  # dir/tools/ 里的脚本，相对 tools/ 的路径


def seat_of(node) -> str:
    if node.seat:
        return node.seat
    if node.role in SEATS:
        return node.role
    return REVIEWER if node.reviews else IMPLEMENTER


def check_station_id(nid: str) -> None:
    if not STATION_RE.fullmatch(nid):
        raise DefinitionError(f"节点 id“{nid}”不合内核对 station 的写法（小写字母或数字开头，可含连字符，最长 40）",
                              node=nid, fix="把 id 改成小写字母、数字和连字符，如 \"transpile\"")
    if nid in RESERVED_IDS or nid.startswith(RESERVED_PREFIXES):
        raise DefinitionError(f"节点 id“{nid}”是编排自己用的步骤名（{'、'.join(sorted(RESERVED_IDS))}，或 wrapup-、skill- 开头）",
                              node=nid, fix="换一个 id")


def _library(d: Path) -> dict:
    lib = dict(stationlib.default_library())
    sdir = d / "stations"
    if sdir.is_dir():
        try:
            lib.update(stationlib.load_dir(sdir))
        except (stationlib.StationError, UnicodeDecodeError) as e:
            raise DefinitionError(f"Line 包里的站不合格：{e}", where="stations/", fix="照 sia/stations/ 里的格式改") from e
    return lib


def _tools(d: Path) -> tuple:
    t = d / "tools"
    if not t.is_dir():
        return ()
    return tuple(sorted(p.relative_to(t).as_posix() for p in t.rglob("*") if p.is_file()))


def load(msg: dict) -> LinePackage:
    line = msg.get("line")
    if "project" not in msg:
        raise DefinitionError("输入里有 line 却没有 project：Line 包只在项目 Run 里出现", where="line")
    if not isinstance(line, dict) or not isinstance(line.get("name"), str) or not line["name"] \
            or not isinstance(line.get("dir"), str) or not line["dir"]:
        raise DefinitionError("line 必须是带非空 name 和 dir 的对象", where="line")
    d = Path(line["dir"])
    if not d.is_absolute() or not d.is_dir():
        raise DefinitionError(f"line.dir 必须是存在的绝对路径目录：{line['dir']}", where="line")
    path = d / "definition.json"
    lib = _library(d)
    defn = definition.load(str(path), lib)
    if defn.name != line["name"]:
        raise DefinitionError(f"Line 包的定义名“{defn.name}”和 line.name“{line['name']}”对不上", where="definition.json")
    definition.check_executable(defn)
    definition.check_roles_wired(defn, str(path))
    seats, role_of = {}, {}
    for n in defn.nodes:
        check_station_id(n.id)
        seats[n.id] = seat_of(n)
        role_of[n.id] = n.role
        if n.kind == "agent" and n.reviews and not n.reject_to:
            raise DefinitionError(f"审查站 {n.id} 没写 reject_to：审不过没有地方可退", node=n.id,
                                  fix="给它写 reject_to 和 max_reworks（退回到上游的某一站）")
    nodes = tuple(replace(n, role=seats[n.id], seat=seats[n.id] if n.kind == "agent" else "") for n in defn.nodes)
    wrapup = defn.wrapup
    if wrapup is not None:
        if wrapup.role in SEATS:
            wseat = wrapup.role
        else:
            wseat = next((seats[n.id] for n in defn.nodes if role_of[n.id] == wrapup.role), "")
            if not wseat:
                raise DefinitionError(f"wrapup 的 role“{wrapup.role}”既不是沙箱身份，也不是任何节点的角色", where="wrapup",
                                      fix="wrapup 的 role 写成节点用过的角色，或 implementer / reviewer")
        wrapup = replace(wrapup, role=wseat)
    seated = replace(defn, nodes=nodes, wrapup=wrapup)
    return LinePackage(line["name"], str(d), seated, lib, role_of, dict(defn.roles), _tools(d))
