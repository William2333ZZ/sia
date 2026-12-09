"""编排方案定义：格式与读取（任务单 #64，Part of #36）。属于 SIA 可改部分。

定义是一个 JSON 对象：{"name": "...", "nodes": [节点, ...]}。节点字段：

- id：唯一的非空字符串，也是这一步在记录里的步骤名。
- kind："agent"（智能体节点）或 "gate"（闸门）。
- role：谁来做。智能体节点是它的会话角色；闸门是请求它的一方。必填。
- needs：依赖的节点 id 列表（可省略）；必须存在，不能成环。
- produces：智能体节点声明的产物名列表（可省略）。节点在 .sia/result.json 里用
  {"artifacts": {"产物名": "内容"}} 给全声明的产物才算做完；没声明产物的节点以 {"handoff": "review"} 为准。
  后面的节点提示里会带上它所依赖节点的产物。
- station：智能体节点引用的 Station（sia/station.py，库在 sia/stations/）。role 省略时取站里 Agent 的角色；
  Line 可以写自己的 role 换成这条 Line 的角色（站描述位置，角色文件给具体角色）。引用不存在的站、节点与站的 runner 不符都拒绝。
- criteria：Line 自己加在这一站上的要求（可省略，非空字符串列表）。Station 的要求分两层：通用层写在站定义的 criteria 里，
  任何 Line 复用都成立；只对这条 Line 成立的要求写在这里。只能写在引用了 Station 的智能体节点上（没写 station 或
  引用的站不存在都报错）。合起来的结果用 effective_criteria 取：先通用层，后这条 Line 加的，并标明各自来自哪一层；
  sia lines 的显示和非默认 Line 节点的提示词都用它。
- brief：智能体节点的角色说明（可省略）。没写 brief 时，同目录有同名角色文件（foo.json 配 foo.roles.json）就取节点 role
  对应的角色提示词；节点最终的说明 = 角色定义 + Station 通用要求 + Line 加的要求（workflow._enter），角色文件缺这个角色在入口报错。
- reject_to / max_reworks：智能体节点审不过时指名退回到哪一步、最多退回几次（可省略，写 max_reworks 必须写 reject_to）。
  写了 reject_to 就必须写 max_reworks，且不小于 1；写了 max_reworks 必须写 reject_to。
  reject_to 必须是本节点的严格上游（沿 needs 能走到）。来源：LoopForge 的 rejectTo / maxReworks，见研究记录的来源表。
  只有引用审查类 Station 的节点才能写；运行时按它退回（sia/workflow.py）：判定为不通过时目标站及其下游回到待办，
  只给目标站记一次退回，超过 max_reworks 就收尾为不通过。审查节点在 result.json 里写
  {"verdict": "pass" 或 "fail", "report": "...", "artifacts": {...}}；判定可以先写、产物之后补交。
- op：闸门要执行的内核操作，闸门必填，见 GATE_OPS（操作名 -> 它必须有的参数名）。
- params：闸门的参数，{参数名: 来源或来源列表}，来源写 "节点id.产物名"，必须是闸门上游节点声明的产物；
  一个参数可以有多个来源（按顺序用空行连起来）。参数名必须正好是该操作要的那些。
  需要人点头的闸门要内核配合，不在这里（另行安排）。闸门也不能带别的字段。

顶层还可以有 purpose：一句话说明这条 Line 干什么（可省略，必须是字符串；sia lines 会读它）。

顶层还可以有 wrapup：{"node": 节点id, "role": 角色, "requests": [...]}。该节点通过、所有节点做完（或按不通过收尾）后，
由 role 做收尾（role 省略取该节点的角色）；requests 是收尾里可以请求的东西，取自 WRAPUP_REQUESTS，省略则都可以；
skills 是收尾里可请求的技能名（只看这份名单，不按角色放行），省略则只有把关方的技能。
写了 wrapup 的 Line 不能跳过收尾：动手方自己报 done 也要先收尾。

顶层还可以有 after：内核在所有节点做完之后依次做的站名列表（如检查、换上），站的 runner 必须是 kernel。
相邻站的进出必须对得上（后一站的每个 input 出现在前面相邻站的 outputs 里；闸门不算站，直接穿过；
没有前驱的站只能要 Line 自带的 request）；审查类的站不能和它审的站（前驱或 reject_to 目标）是同一个 Station。
只有写了 station 的节点参与这些校验。

顶层还可以有 deliverable：Deliverable 节点的 id（可省略；必须是声明了产物的尾节点，即没有别的节点依赖它）。
没写就不附 Deliverable：例如 intake-order 的 Deliverable 是换上的新版本，尾节点 review 的 verdict 不是文档。

Deliverable 的约定（#199，#214 起由 deliverable 字段显式标出）：一条 Line 的 Deliverable 是 deliverable 指名的尾节点声明的产物，
一份 Markdown 文本：节点在 .sia/result.json 的 {"artifacts": {产物名: "全文"}} 里交出，同时写到工作区的同名文档
（product-delivery 是 delivery.md）。Line 正常做完时，运行的结束摘要（done.summary）后面附上它的全文，需求方看到的就是这份；
中间产物（requirement、design、review）是支撑材料，不算 Deliverable。没写 deliverable 的 Line（如默认 Line、intake-order，
Deliverable 是换上的新版本）不附。内容要求写在尾节点引用的 Station 的 criteria 里（delivery-summary：验收结论、待确认问题、
已知限制、交付物清单），程序不检查正文格式。这份约定只覆盖“Deliverable 是一份文档”的 Line；检查、交付怎样对待
不是候选版本的 Deliverable 需要内核配合，见 docs/research/second-line.md。

已知限制（#214）：delivery-summary 站的提示词里只有 review 的产物（deliver 只 needs review），而角色提示词让它核对
requirement.md、design.md。需求和方案原文能否在各站之间留在工作区取决于内核（docs/research/second-line.md 第 3 节），
在内核落实之前，交付汇总站只保证拿得到 review 的产物，可能看不到需求和方案原文。

取舍（不做的事）：
- 脚本节点：不做。节点里能跑的东西由实例自己决定，不在定义里再开一条执行路径；续单见 #36。
- 子流程：不做。定义是一张平的图，嵌套留到有真实需求时；续单见 #36。

读取在数据进来的地方一次校验：重复 id、未知 kind、缺 role、依赖不存在、有环、不支持的闸门操作、多余字段都拒绝，
报 DefinitionError。执行（由定义推出下一步）见 sia/workflow.py。
"""

from __future__ import annotations

import json
from dataclasses import dataclass, replace
from pathlib import Path

from sia import role as rolelib
from sia import station as stationlib

GATE_OPS = {"review_copy": (), "open_pr": ("title", "body")}
WRAPUP_REQUESTS = ("skill", "file_issue", "suggest_label")
KINDS = ("agent", "gate")
_FIELDS = {"agent": {"id", "kind", "role", "needs", "produces", "brief", "reject_to", "max_reworks", "station", "criteria"},
           "gate": {"id", "kind", "role", "needs", "op", "params"}}


class DefinitionError(ValueError):
    """node：出问题的节点 id；where：不属于某个节点时的位置（如 wrapup）；fix：具体怎么改。
    sia lines check 靠这三项把 parse 的拒绝讲成“哪一站、什么问题、怎么改”，规则只在 parse 里写一遍。"""

    def __init__(self, msg: str, node: str = "", fix: str = "", where: str = ""):
        super().__init__(msg)
        self.node, self.fix, self.where = node, fix, where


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
    reviews: bool = False  # 引用的 Station 是审查类（从站定义读，不按名字认）
    params: tuple = ()  # 闸门参数：((参数名, ("节点.产物", ...)), ...)
    criteria: tuple = ()  # 这条 Line 在这一站上加的要求（通用层在 Station 里）


@dataclass(frozen=True)
class Wrapup:
    node: str
    role: str
    requests: tuple = WRAPUP_REQUESTS
    skills: tuple | None = None  # 收尾里可请求的技能名；None 表示只能请求把关方的技能


@dataclass(frozen=True)
class Definition:
    name: str
    nodes: tuple  # 按依赖排好序：每个节点都排在它依赖的节点之后
    after: tuple = ()  # 节点都做完之后由内核依次做的站
    wrapup: Wrapup | None = None  # 通过（或按不通过收尾）之后的收尾；没写就没有
    purpose: str = ""  # 一句话用途；没写就是空
    deliverable: str = ""  # 产出 Deliverable 的节点 id；没写就不附 Deliverable
    roles: tuple = ()  # 同名角色文件里的角色：((角色名, 提示词), ...)；由 load 填，从消息里 parse 的定义没有


def _str_list(node: dict, key: str, where: str) -> tuple:
    v = node.get(key, [])
    if not isinstance(v, list) or not all(isinstance(x, str) and x for x in v):
        raise DefinitionError(f"{where}的 {key} 必须是非空字符串列表", where=where, fix=f"{key} 写成 [\"a\", \"b\"] 这样的非空字符串列表")
    return tuple(v)


# 顶层认的键（运行时 parse 和 sia lines check 共用这一份）；“说明”只给人看
TOP_KEYS = ("name", "purpose", "nodes", "after", "wrapup", "deliverable", "说明")

ENTRY_INPUTS = frozenset({"request"})  # Line 自己提供给第一站的东西


def parse(obj, library: dict | None = None) -> Definition:
    """library：{站名: Station}；不给就用 sia/stations/ 里的库。"""
    lib = stationlib.default_library() if library is None else library
    if not isinstance(obj, dict) or not isinstance(obj.get("nodes"), list) or not obj["nodes"]:
        raise DefinitionError("定义必须是带非空 nodes 列表的对象", where="最外层", fix="照 sia lines new 生成的文件改")
    unknown = [k for k in obj if k not in TOP_KEYS]
    if unknown:
        raise DefinitionError(f"顶层有不认识的键：{'、'.join(map(str, unknown))}", where="最外层",
                              fix=f"写错了就改成认的键，否则删掉（认的键：{'、'.join(TOP_KEYS)}）")
    name = obj.get("name", "")
    if not isinstance(name, str):
        raise DefinitionError("name 必须是字符串", where="name", fix="写成 \"name\": \"my-line\"")
    purpose = obj.get("purpose", "")
    if not isinstance(purpose, str):
        raise DefinitionError("purpose 必须是字符串", where="purpose", fix="写成一句话的字符串，或删掉 purpose")
    nodes: dict[str, Node] = {}
    for i, raw in enumerate(obj["nodes"]):
        if not isinstance(raw, dict):
            raise DefinitionError(f"第 {i + 1} 个节点必须是对象", where=f"nodes 里第 {i + 1} 项", fix="写成 {\"id\": ..., \"kind\": ..., ...}")
        nid = raw.get("id")
        if not isinstance(nid, str) or not nid:
            raise DefinitionError(f"第 {i + 1} 个节点缺 id", where=f"nodes 里第 {i + 1} 项", fix="给它起一个不重复的名字，如 \"id\": \"work\"")
        where = f"节点 {nid}"
        if nid in nodes:
            raise DefinitionError(f"重复的节点 id：{nid}", where=where, fix="给其中一个改个名字")
        kind = raw.get("kind")
        if kind not in KINDS:
            raise DefinitionError(f"{where}的 kind 未知：{kind!r}（只有 {', '.join(KINDS)}）", nid, "kind 只能写 \"agent\" 或 \"gate\"")
        op = raw.get("op", "")
        if kind == "gate" and (not isinstance(op, str) or op not in GATE_OPS):
            raise DefinitionError(f"{where}的闸门操作 {op!r} 不支持：只支持 {', '.join(sorted(GATE_OPS))}", nid,
                                  f"把 op 改成 {' 或 '.join(repr(k) for k in sorted(GATE_OPS))}")
        role = raw.get("role")
        reviews = False
        sname = raw.get("station", "")
        if not isinstance(sname, str):
            raise DefinitionError(f"{where}的 station 必须是字符串", node=nid, fix="写成库里的站名，如 \"station\": \"implement\"")
        if sname and kind == "agent":
            st = lib.get(sname)
            if st is None:
                raise DefinitionError(f"{where}引用了不存在的 Station：{sname}", node=nid, fix=f"改成库里有的站名（库里现有：{'、'.join(lib)}）")
            if st.runner != "agent":
                raise DefinitionError(f"{where}引用的 Station {sname} 由内核做，不能作智能体节点", node=nid, fix="把它写到顶层 after 里；这里换成有 Agent 的站")
            role = role if role is not None else st.role
            reviews = st.reviews
        if not isinstance(role, str) or not role:
            raise DefinitionError(f"{where}缺 role", nid, "给它写上 \"role\"（闸门必写；智能体节点也可以改为引用 station）")
        extra = set(raw) - _FIELDS[kind]
        if extra:
            raise DefinitionError(f"{where}（{kind}）有不支持的字段：{', '.join(sorted(extra))}", nid,
                                  f"删掉它们；{kind} 节点只认 {', '.join(sorted(_FIELDS[kind]))}")
        params = _params(raw, where, op) if kind == "gate" else ()
        brief = raw.get("brief", "")
        if not isinstance(brief, str):
            raise DefinitionError(f"{where}的 brief 必须是字符串", node=nid, fix="brief 写成一两句话的字符串，或删掉")
        produces = _str_list(raw, "produces", where) if kind == "agent" else ()
        extra_criteria = _str_list(raw, "criteria", where) if kind == "agent" else ()
        if extra_criteria and not sname:
            raise DefinitionError(f"{where}写了 criteria，但没引用 Station：Line 只能给某一站加要求", node=nid, fix="加上 station，或删掉 criteria")
        if len(set(produces)) != len(produces):
            dup = sorted({x for x in produces if produces.count(x) > 1})
            raise DefinitionError(f"{where}声明了重复的产物名：{'、'.join(dup)}", nid,
                                  f"produces 里每个名字只留一个（重复的：{'、'.join(dup)}）")
        reject_to = raw.get("reject_to", "")
        max_reworks = raw.get("max_reworks", 0)
        if not isinstance(reject_to, str):
            raise DefinitionError(f"{where}的 reject_to 必须是字符串", node=nid, fix="写成节点 id，如 \"reject_to\": \"work\"")
        if not isinstance(max_reworks, int) or isinstance(max_reworks, bool) or max_reworks < 0:
            raise DefinitionError(f"{where}的 max_reworks 必须是不小于 0 的整数", node=nid, fix="写成 2 之类的数字")
        if max_reworks and not reject_to:
            raise DefinitionError(f"{where}写了 max_reworks 就必须写 reject_to", node=nid, fix="加上 reject_to（要退回的节点 id），或删掉 max_reworks")
        if reject_to and max_reworks < 1:
            raise DefinitionError(f"{where}写了 reject_to 就必须写 max_reworks 且不小于 1（0 次等于不许退回，reject_to 白写）", node=nid, fix="加上 \"max_reworks\": 2（至少 1），或删掉 reject_to")
        nodes[nid] = Node(nid, kind, role, _str_list(raw, "needs", where), produces, brief, op,
                          reject_to, max_reworks, sname, reviews, params, extra_criteria)
    for n in nodes.values():
        for d in n.needs:
            if d not in nodes:
                raise DefinitionError(f"节点 {n.id} 依赖的 {d} 不存在", node=n.id, fix=f"needs 里只能写本定义里有的节点 id（现有：{'、'.join(nodes)}）")
    ordered, left = order_by_needs(list(nodes.values()), lambda n: n.id, lambda n: n.needs)
    if left:
        raise DefinitionError(f"依赖有环，涉及：{', '.join(sorted(n.id for n in left))}", where="needs", fix="去掉其中一条 needs，让它们有先后")
    _check_reject_targets(nodes)
    _check_params(nodes)
    after = _after(obj.get("after", []), lib)
    _check_stations(nodes, after, lib)
    return Definition(name, tuple(ordered), after, _wrapup(obj.get("wrapup"), nodes), purpose,
                      _deliverable_node(obj.get("deliverable", ""), nodes))


def _deliverable_node(raw, nodes: dict) -> str:
    if raw == "":
        return ""
    n = nodes.get(raw) if isinstance(raw, str) else None
    if n is None or n.kind != "agent" or not n.produces:
        raise DefinitionError(f"deliverable {raw!r} 必须是一个声明了产物的智能体节点的 id", where="deliverable",
                              fix="deliverable 写成某个声明了 produces 的智能体节点的 id，或删掉它")
    if any(raw in m.needs for m in nodes.values()):
        raise DefinitionError(f"deliverable 的节点 {raw} 必须是尾节点（没有别的节点依赖它）", where="deliverable",
                              fix="改成没有别的节点依赖的尾节点，或删掉 deliverable")
    return raw


def order_by_needs(items: list, id_of, needs_of):
    """按依赖排序（每项排在它依赖的项之后，同时可选时保持原来的先后）。返回 (排好的, 有环排不进去的)。
    parse 和 sia lines（定义有问题时尽量照读）共用这一份，排序规则只有一处。"""
    ordered: list = []
    placed: set = set()
    while len(ordered) < len(items):
        ready = [n for n in items if id_of(n) not in placed and set(needs_of(n)) <= placed]
        if not ready:
            return ordered, [n for n in items if id_of(n) not in placed]
        ordered.append(ready[0])
        placed.add(id_of(ready[0]))
    return ordered, []


def _params(raw: dict, where: str, op: str) -> tuple:
    given = raw.get("params", {})
    if not isinstance(given, dict):
        raise DefinitionError(f"{where}的 params 必须是对象", where=where, fix="写成 {\"参数名\": \"节点.产物\"}")
    need = GATE_OPS[op]
    if set(given) != set(need):
        raise DefinitionError(f"{where}的闸门操作 {op} 的参数必须正好是 {', '.join(need) or '（无）'}，"
                              f"现在写了 {', '.join(sorted(given)) or '（无）'}", where=where, fix=f"params 只写 {', '.join(need) or '（无）'}")
    out = []
    for k in need:
        v = given[k]
        refs = [v] if isinstance(v, str) else v
        if not isinstance(refs, list) or not refs or not all(isinstance(x, str) and x.count(".") == 1 for x in refs):
            raise DefinitionError(f"{where}的参数 {k} 必须是 \"节点.产物\" 或它们的列表", where=where, fix=f"{k} 写成 \"节点id.产物名\"，如 \"work.work_product\"")
        out.append((k, tuple(refs)))
    return tuple(out)


def _check_params(nodes: dict) -> None:
    for n in nodes.values():
        for k, refs in n.params:
            for ref in refs:
                src, art = ref.split(".")
                if src not in _ancestors(nodes, n.id):
                    raise DefinitionError(f"节点 {n.id} 的参数 {k} 来自 {src}，但它不在闸门的上游", node=n.id, fix=f"{k} 只能取闸门上游节点的产物；或给闸门补上 needs")
                if art not in nodes[src].produces:
                    raise DefinitionError(f"节点 {n.id} 的参数 {k} 要 {src} 的产物 {art}，但 {src} 没声明它", node=n.id, fix=f"在 {src} 的 produces 里加上 {art}，或改成它声明过的产物")


def _wrapup(raw, nodes: dict):
    if raw is None:
        return None
    if not isinstance(raw, dict) or set(raw) - {"node", "role", "requests", "skills"}:
        raise DefinitionError("wrapup 必须是只带 node、role、requests、skills 的对象", where="wrapup",
                              fix="wrapup 写成对象，只留 node、role、requests、skills 这几个键，其余删掉")
    nid = raw.get("node")
    if not isinstance(nid, str) or nid not in nodes or nodes[nid].kind != "agent":
        raise DefinitionError(f"wrapup 的 node {nid!r} 必须是一个智能体节点", where="wrapup",
                              fix=f"把 wrapup 的 node 改成某个智能体节点的 id（一个字符串，现有：{'、'.join(k for k, v in nodes.items() if v.kind == 'agent')}）")
    role = raw.get("role", nodes[nid].role)
    if not isinstance(role, str) or not role:
        raise DefinitionError("wrapup 的 role 必须是非空字符串", where="wrapup", fix="role 写成非空的角色名，或删掉它沿用该节点的角色")
    reqs = raw.get("requests", list(WRAPUP_REQUESTS))
    if not isinstance(reqs, list) or not all(isinstance(x, str) for x in reqs) or set(reqs) - set(WRAPUP_REQUESTS):
        raise DefinitionError(f"wrapup 的 requests 只能取 {', '.join(WRAPUP_REQUESTS)}", where="wrapup",
                              fix=f"requests 写成列表，里面只放 {'、'.join(WRAPUP_REQUESTS)}")
    skills = raw.get("skills")
    if skills is not None and (not isinstance(skills, list) or not all(isinstance(k, str) and k for k in skills)):
        raise DefinitionError("wrapup 的 skills 必须是技能名列表", where="wrapup", fix="skills 写成技能名的列表")
    if skills:
        known = rolelib.skill_roles(rolelib.load(str(Path(__file__).parent / "definitions" / "default.roles.json")))
        bad = [k for k in skills if k not in known]
        if bad:
            raise DefinitionError(f"wrapup 的 skills 里有不存在的技能：{', '.join(bad)}（可选：{', '.join(sorted(known))}）", where="wrapup",
                              fix=f"skills 里只留可选的技能：{'、'.join(sorted(known))}")
    return Wrapup(nid, role, tuple(reqs), None if skills is None else tuple(skills))


def _after(raw, lib: dict) -> tuple:
    if not isinstance(raw, list) or not all(isinstance(x, str) and x for x in raw):
        raise DefinitionError("after 必须是 Station 名的字符串列表", where="after", fix="写成 [\"check\", \"install\"] 这样")
    for s in raw:
        if s not in lib:
            raise DefinitionError(f"after 引用了不存在的 Station：{s}", where=f"after 里的“{s}”", fix=f"改成库里有的站名（{'、'.join(lib)}）")
        if lib[s].runner != "kernel":
            raise DefinitionError(f"after 里的 Station {s} 必须由内核做（runner 为 kernel）", where=f"after 里的“{s}”", fix="after 里只放内核做的站；有 Agent 的站写进 nodes")
    return tuple(raw)


def _upstream_stations(nodes: dict, nid: str):
    """节点上游最近的站节点（闸门直接穿过）；上游碰到没引用站的智能体节点返回 None（无从校验）。"""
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
    """一站的合格标准 = 通用层（Station 的）+ 这条 Line 加的。返回 [(要求, 是否这条 Line 加的)]。"""
    return [(c, False) for c in st.criteria] + [(c, True) for c in extra]


def missing_inputs(st, provided: set) -> list:
    """Station 要的、前面相邻的站没交出的东西。"""
    return [i for i in st.inputs if i not in provided]


def after_flow(items, after, lib: dict) -> list:
    """after 里每一站拿到什么、缺什么：[(站名, 拿到的集合或 None, 缺的列表)]（parse 和 sia lines 共用，只此一份）。
    items：[(节点 id, needs, 站名, kind)]。第一站拿到的是尾节点（智能体节点里没人依赖的）产出的并集，
    之后每站拿到前一站的 outputs。尾节点没写站或库里没有的站、或 after 里某站库里没有时，
    拿到什么无从知道：拿到的是 None，缺的是空。"""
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


def _check_io(who: str, st, provided: set, missing: list) -> None:
    if missing:
        raise DefinitionError(f"{who}（Station {st.name}）需要 {', '.join(missing)}，"
                              f"但前面相邻的站只交出 {', '.join(sorted(provided)) or '（无）'}：进出对不上", where=who, fix="在它前面放一个交出所缺东西的站，或调整顺序")


def _check_stations(nodes: dict, after: tuple, lib: dict) -> None:
    for n in nodes.values():
        if not n.station:
            continue
        st = lib[n.station]
        prev = _upstream_stations(nodes, n.id)
        if prev is not None:
            provided = set().union(*(lib[nodes[p].station].outputs for p in prev)) if prev else set(ENTRY_INPUTS)
            _check_io(f"节点 {n.id}", st, provided, missing_inputs(st, provided))
        if st.reviews:
            reviewed = [nodes[p].station for p in (prev or [])] + ([nodes[n.reject_to].station] if n.reject_to else [])
            if st.name in reviewed:
                raise DefinitionError(f"节点 {n.id} 是审查类的 Station {st.name}，不能审同一个 Station 做出来的东西", node=n.id, fix="审的和做的要不同的站")
    items = [(n.id, n.needs, n.station, n.kind) for n in nodes.values()]
    for s, provided, missing in after_flow(items, after, lib):
        if provided is not None:
            _check_io(f"after 里的节点 {s}", lib[s], provided, missing)


def _ancestors(nodes: dict, nid: str) -> set:
    seen: set[str] = set()
    stack = list(nodes[nid].needs)
    while stack:
        cur = stack.pop()
        if cur not in seen:
            seen.add(cur)
            stack.extend(nodes[cur].needs)
    return seen


def _check_reject_targets(nodes: dict) -> None:
    # 改写自 LoopForge internal/domain/workflow_reject.go：只能退回到严格上游，退回才不会成环。
    for n in nodes.values():
        if not n.reject_to:
            continue
        if n.reject_to not in nodes:
            raise DefinitionError(f"节点 {n.id} 的退回目标 {n.reject_to} 不存在", node=n.id, fix=f"reject_to 只能写本定义里的节点 id（现有：{'、'.join(nodes)}）")
        if n.reject_to == n.id:
            raise DefinitionError(f"节点 {n.id} 不能退回到自己", node=n.id, fix="改成它上游的某一站")
        if n.reject_to not in _ancestors(nodes, n.id):
            raise DefinitionError(f"节点 {n.id} 只能退回到上游节点，{n.reject_to} 不在它的上游", node=n.id, fix="改 reject_to，或给本节点补上 needs")


def check_executable(defn: Definition) -> None:
    """运行时（sia/workflow.py）不会执行的字段：遇到就明确报错，不静默忽略。
    reject_to / max_reworks 只对审查类 Station 的节点有执行；写在别的节点上不会生效，拒绝。
    角色文件的同类检查见 check_roles_wired。"""
    bad = [n.id for n in defn.nodes if (n.reject_to or n.max_reworks) and not n.reviews]
    if bad:
        raise DefinitionError(f"节点 {', '.join(bad)} 写了 reject_to / max_reworks，但不是审查类 Station 的节点，"
                              "运行时不会按它退回", where=f"节点 {', '.join(bad)}", fix="只在审查类的站上写 reject_to / max_reworks，其余节点删掉")


def _roles_file(path: str) -> Path:
    p = Path(path)
    return p.with_name(p.stem + ".roles.json")


def check_roles_present(defn: Definition) -> None:
    """消息里 parse 来的定义不带角色文件：没写 brief 的智能体节点只会拿到角色名，所以在入口报错。"""
    bare = [n.id for n in defn.nodes if n.kind == "agent" and not n.brief]
    if bare and not defn.roles:
        raise DefinitionError(f"节点 {', '.join(bare)} 没写 brief，也没有角色文件可取角色提示词（消息里的定义不带角色文件）："
                              "请写 brief，或用 --definition 指向带同名角色文件的定义",
                              where=f"节点 {', '.join(bare)}", fix="给这些节点写 brief，或用 --definition 指向带同名角色文件的定义")


def check_roles_wired(defn: Definition, path: str) -> None:
    """同目录有同名角色文件（foo.json 配 foo.roles.json）时，没写 brief 的智能体节点按它的角色取角色提示词
    （workflow._enter）；角色文件读不了、或缺这个角色，智能体就只拿到角色名，所以在入口报错。"""
    f = _roles_file(path)
    bare = [n for n in defn.nodes if n.kind == "agent" and not n.brief]
    if not f.exists() or not bare:
        return
    try:
        roles = rolelib.load(str(f))
    except rolelib.RoleError as e:
        raise DefinitionError(f"节点 {', '.join(n.id for n in bare)} 没写 brief，要按 {f.name} 取角色提示词，但它不合格：{e}", where=f"角色文件 {f.name}", fix="照 sia/definitions/product-delivery.roles.json 的格式改，或给节点写 brief") from e
    missing = rolelib.missing_roles(Definition(defn.name, tuple(bare)), roles)
    if missing:
        raise DefinitionError(f"{f.name} 里没有角色：{', '.join(missing)}（节点没写 brief，要按角色文件取角色提示词）", where=f"角色文件 {f.name}", fix="在文件里加上这些角色，或给节点写 brief")


def load(path: str) -> Definition:
    try:
        with open(path, encoding="utf-8") as f:
            defn = parse(json.load(f))
    except (OSError, json.JSONDecodeError) as e:
        raise DefinitionError(f"读不了定义文件 {path}：{e}", where="定义文件", fix="检查路径和 JSON 格式") from e
    try:
        roles = tuple((r.name, r.prompt) for r in rolelib.load(str(_roles_file(path))).values())
    except rolelib.RoleError:
        roles = ()  # 没有或不合格的角色文件由 check_roles_wired 在入口报告（只在有节点要用它时）
    return replace(defn, roles=roles)
