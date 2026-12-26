"""编排方案定义：格式与读取（任务单 #64，Part of #36）。属于 SIA 可改部分。

定义是一个 JSON 对象：{"name": "...", "nodes": [节点, ...]}。节点字段：

- id：唯一的非空字符串，也是这一步在记录里的步骤名。
- kind："agent"（智能体节点）或 "gate"（闸门）。
- role：谁来做。智能体节点是它的会话角色；闸门是请求它的一方。必填。
- needs：依赖的节点 id 列表（可省略）；必须存在，不能成环。
- produces：智能体节点声明的产物名列表（可省略）。节点在 .sia/result.json 里用
  {"artifacts": {"产物名": "内容"}} 给全声明的产物才算做完；没声明产物的节点以 {"handoff": "review"} 为准。
  自定义定义里节点声明了产物却只写 {"done": ...}、没交产物：按这个节点做完算，产物为空，下游节点的提示里写明“只写了 done、没有交产物”。
  后面的节点提示里会带上它所依赖节点的产物。
- station：智能体节点引用的 Station（sia/station.py，库在 sia/stations/）。role 省略时取站里 Agent 的角色；
  Line 可以写自己的 role 换成这条 Line 的角色（站描述位置，角色文件给具体角色）。引用不存在的站、节点与站的 runner 不符都拒绝。
- criteria：Line 自己加在这一站上的要求（可省略，非空字符串列表）。Station 的要求分两层：通用层写在站定义的 criteria 里，
  任何 Line 复用都成立；只对这条 Line 成立的要求写在这里。只能写在引用了 Station 的智能体节点上（没写 station 或
  引用的站不存在都报错）。合起来的结果用 effective_criteria 取：先通用层，后这条 Line 加的，并标明各自来自哪一层；
  sia lines 的显示和非默认 Line 节点的提示词都用它。
- brief：智能体节点的角色说明（可省略）。没写 brief 时，同目录有同名角色文件（foo.json 配 foo.roles.json）就取节点 role
  对应的角色提示词；节点最终的说明 = 角色定义 + Station 通用要求 + Line 加的要求（workflow._enter），角色文件缺这个角色在入口报错。
- seat：智能体节点的沙箱身份，只能是 implementer 或 reviewer（可省略）。内核只认这两个身份；role 只用来取角色文件里的提示词。
  没写 seat 的推法见 sia/linepackage.py（按现场里的 Line 包走时才用到 seat）。
- reject_to / max_reworks：智能体节点审不过时指名退回到哪一步、最多退回几次（可省略，写 max_reworks 必须写 reject_to）。
  写了 reject_to 就必须写 max_reworks，且不小于 1；写了 max_reworks 必须写 reject_to。
  按现场里的 Line 包（sia/linepackage.py）走时更严：每个审查站（引用审查类 Station 的智能体节点）必须写 reject_to 和 max_reworks，
  没写的包在入口就被拒（报错、退出码 2）；默认 Line 和 sia/definitions/ 里的定义仍可省略。
  reject_to 必须是本节点的严格上游（沿 needs 能走到）。来源：LoopForge 的 rejectTo / maxReworks，见研究记录的来源表。
  只有引用审查类 Station 的节点才能写；运行时按它退回（sia/workflow.py）：判定为不通过时目标站及其下游回到待办，
  只给目标站记一次退回，超过 max_reworks 就收尾为不通过。审查节点在 result.json 里写
  {"verdict": "pass" 或 "fail", "report": "...", "artifacts": {...}}；判定可以先写、产物之后补交。
- op：闸门要执行的内核操作，闸门必填，见 GATE_OPS（操作名 -> 它必须有的参数名）。
- params：闸门的参数，{参数名: 来源或来源列表}，来源写 "节点id.产物名"，必须是闸门上游节点声明的产物；
  一个参数可以有多个来源（按顺序用空行连起来）。参数名必须正好是该操作要的那些。
  需要人点头的闸门要内核配合，不在这里（另行安排）。闸门也不能带别的字段。

自定义定义（不是默认 Line）里节点结果的约定：
- {"done": "..."} 只表示这个节点做完，不结束整条 Line；后面还有节点就轮到下一个，只有最后一个节点写 done（或任一节点写 give_up）才结束，
  结束摘要取 done 的文字；写了 wrapup 的 Line 照旧先收尾，收尾节点没通过就报 done 按不通过收尾。评审节点（写了 reject_to）以 verdict 为准，done 不代替判定。
- 请求（skill、open_pr、amend、submit_spec、submit_tickets 等）与产物可以放在同一份结果里：产物保留，内核答复交回后这个节点按做完算，
  不必再交一次；答复交回给实例时步骤名是当前节点的 id。
- 节点 id 取 review 没有特殊含义，审查判定按 Station 的 reviews 认。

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
没写就不附 Deliverable：例如 Deliverable 是换上的新版本时，尾节点 review 的 verdict 不是文档。

Deliverable 的约定（#199，#214 起由 deliverable 字段显式标出）：一条 Line 的 Deliverable 是 deliverable 指名的尾节点声明的产物，
一份 Markdown 文本：节点在 .sia/result.json 的 {"artifacts": {产物名: "全文"}} 里交出，同时写到工作区的同名文档。Line 正常做完时，运行的结束摘要（done.summary）后面附上它的全文，需求方看到的就是这份；
中间产物（requirement、design、review）是支撑材料，不算 Deliverable。没写 deliverable 的 Line（如默认 Line，
Deliverable 是换上的新版本）不附。内容要求写在尾节点引用的 Station 的 criteria 里（delivery-summary：验收结论、待确认问题、
已知限制、交付物清单），程序不检查正文格式。这份约定只覆盖“Deliverable 是一份文档”的 Line；检查、交付怎样对待
不是候选版本的 Deliverable 需要内核配合，见 docs/research/second-line.md。

已知限制（#214）：delivery-summary 站的提示词里只有 review 的产物（deliver 只 needs review），而角色提示词让它核对
requirement.md、design.md。需求和方案原文能否在各站之间留在工作区取决于内核（docs/research/second-line.md 第 3 节），
在内核落实之前，交付汇总站只保证拿得到 review 的产物，可能看不到需求和方案原文。

取舍（不做的事）：
- 脚本节点：不做。节点里能跑的东西由实例自己决定，不在定义里再开一条执行路径；现在没有排期。
- 子流程：不做。定义是一张平的图，嵌套留到有真实需求时；现在没有排期。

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
TOP_KEYS = ("name", "purpose", "nodes", "after", "wrapup", "deliverable", "说明")  # 顶层认的键，只此一份
KINDS = ("agent", "gate")
SEATS = ("implementer", "reviewer")  # 内核认的沙箱身份；智能体节点的 seat 只能是它们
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
    reviews: bool = False  # 引用的 Station 是审查类（从站定义读，不按名字认）
    params: tuple = ()  # 闸门参数：((参数名, ("节点.产物", ...)), ...)
    criteria: tuple = ()  # 这条 Line 在这一站上加的要求（通用层在 Station 里）
    seat: str = ""  # 沙箱身份（SEATS 之一）；没写就空，按现场里的 Line 包走时由 sia/linepackage.py 推出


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


ENTRY_INPUTS = frozenset({"request"})  # Line 自己提供给第一站的东西
KIND_NAMES = {"request": "需求", "work_product": "成果", "verdict": "审查结论", "check_report": "检查报告",
              "installed_version": "换上的新版本", "requirement": "需求定稿", "design": "设计",
              "review": "审查意见", "delivery": "交付汇总", "analysis": "分析", "order": "可派的 Order"}  # 东西的名字讲给人听


def kind_name(k: str) -> str:
    return KIND_NAMES.get(k, k)


def _str_list(node: dict, key: str, nid: str) -> tuple:
    v = node.get(key, [])
    if not isinstance(v, list) or not all(isinstance(x, str) and x for x in v):
        raise DefinitionError(f"节点 {nid} 的 {key} 必须是非空字符串列表")
    return tuple(v)


def _parse_node(raw, i: int, lib: dict, seen: set) -> Node:
    """一个节点的全部检查，遇到第一处不合格就抛 DefinitionError。"""
    if not isinstance(raw, dict):
        raise DefinitionError(f"第 {i + 1} 个节点不是一个对象，必须是对象")
    nid = raw.get("id")
    if not isinstance(nid, str) or not nid:
        raise DefinitionError(f"第 {i + 1} 个节点缺 id")
    where = f"节点 {nid}"
    if nid in seen:
        raise DefinitionError(f"有两个节点用了同一个 id（重复的节点 id）：{nid}")
    kind = raw.get("kind")
    if kind not in KINDS:
        raise DefinitionError(f"{where}的 kind 写成了 {kind!r}，只能是 {'、'.join(KINDS)}")
    op = raw.get("op", "")
    if kind == "gate" and not (isinstance(op, str) and op in GATE_OPS):
        raise DefinitionError(f"{where}的闸门操作 {op!r} 不支持：只支持 {', '.join(sorted(GATE_OPS))}")
    role = raw.get("role")
    reviews = False
    sname = raw.get("station", "")
    if not isinstance(sname, str):
        raise DefinitionError(f"{where}的 station 必须写成站名（字符串）")
    if sname and kind == "agent":
        st = lib.get(sname)
        if st is None:
            raise DefinitionError(f"{where}引用了不存在的 Station：{sname}（库里没有）")
        if st.runner != "agent":
            raise DefinitionError(f"{where}引用的 Station {sname} 由内核做，不能作智能体节点")
        role = role if role is not None else st.role
        reviews = st.reviews
    if not isinstance(role, str) or not role:
        raise DefinitionError(f"{where}缺 role（没写 station，也没写 role）")
    extra = set(raw) - _FIELDS[kind]
    if extra:
        raise DefinitionError(f"{where}（{kind}）有不认识的字段：{'、'.join(sorted(extra))}")
    params = _params(raw, nid, op) if op in GATE_OPS else ()
    brief = raw.get("brief", "")
    if not isinstance(brief, str):
        raise DefinitionError(f"{where}的 brief 必须是字符串")
    produces = _str_list(raw, "produces", nid) if kind == "agent" else ()
    extra_criteria = _str_list(raw, "criteria", nid) if kind == "agent" else ()
    if extra_criteria and not sname:
        raise DefinitionError(f"{where}写了 criteria，但没引用 Station：Line 只能给某一站加要求")
    if len(set(produces)) != len(produces):
        dup = sorted({x for x in produces if produces.count(x) > 1})
        raise DefinitionError(f"{where}声明了重复的产物名：{'、'.join(dup)}")
    seat = raw.get("seat", "")
    if kind == "agent" and "seat" in raw and seat not in SEATS:
        raise DefinitionError(f"{where}的 seat 写成了 {seat!r}，只能是 {'、'.join(SEATS)}")
    reject_to = raw.get("reject_to", "")
    max_reworks = raw.get("max_reworks", 0)
    if not isinstance(reject_to, str):
        raise DefinitionError(f"{where}的 reject_to 必须写成节点 id（字符串）")
    if not isinstance(max_reworks, int) or isinstance(max_reworks, bool) or max_reworks < 0:
        raise DefinitionError(f"{where}的 max_reworks 必须是不小于 0 的整数")
    if max_reworks and not reject_to:
        raise DefinitionError(f"{where}写了最多退几次，但没写退回到哪一站：写了 max_reworks 就必须写 reject_to")
    if reject_to and max_reworks < 1:
        raise DefinitionError(f"{where}写了退回目标但没写最多退几次：写了 reject_to 就必须写 max_reworks 且不小于 1（0 次等于不许退回，reject_to 白写）")
    needs = _str_list(raw, "needs", nid)
    return Node(nid, kind, role, needs, produces, brief, op,
                reject_to, max_reworks, sname, reviews, params, extra_criteria, seat)


def _check_top_keys(obj: dict) -> None:
    """顶层不认识的键：运行时也拒绝（写错的 afterr 之类不能悄悄不生效）。"""
    for k in obj:
        if k not in TOP_KEYS:
            raise DefinitionError(f"顶层有不认识的键：{k}（运行时会拒绝它）")


def parse(obj, library: dict | None = None) -> Definition:
    """library：{站名: Station}；不给就用 sia/stations/ 里的库。检查到第一处不合格就抛 DefinitionError。"""
    lib = stationlib.default_library() if library is None else library
    if not isinstance(obj, dict) or not isinstance(obj.get("nodes"), list) or not obj["nodes"]:
        raise DefinitionError("定义必须是带非空 nodes 列表的对象")
    _check_top_keys(obj)
    name = obj.get("name", "")
    if not isinstance(name, str):
        raise DefinitionError("name 必须是字符串")
    purpose = obj.get("purpose", "")
    if not isinstance(purpose, str):
        raise DefinitionError("purpose 必须是字符串")
    nodes: dict[str, Node] = {}
    seen: set = set()
    for i, raw in enumerate(obj["nodes"]):
        n = _parse_node(raw, i, lib, seen)
        nodes[n.id] = n
        seen.add(n.id)
    for n in nodes.values():
        for d in n.needs:
            if d not in nodes:
                raise DefinitionError(f"节点 {n.id} 依赖的“{d}”不存在")
    ordered, left = order_by_needs(list(nodes.values()), lambda n: n.id, lambda n: n.needs)
    if left:
        raise DefinitionError(f"依赖绕成了圈（有环），涉及：{'、'.join(sorted(n.id for n in left))}")
    for n in nodes.values():
        _check_reject_target(nodes, n)
        _check_params(nodes, n)
    after = _after(obj.get("after", []), lib)
    for n in nodes.values():
        if n.station:
            _check_station(nodes, n, lib)
            _check_review_target(nodes, n, lib)
    if after:
        items = [(n.id, n.needs, n.station, n.kind) for n in ordered]
        for i, (s, provided, missing) in enumerate(after_flow(items, after, lib), 1):
            if missing:
                raise _io_error(f"after 里的“{s}”（内核第 {i} 站）", lib[s], provided, missing, kernel=True)
    wrapup = _wrapup(obj.get("wrapup"), nodes)
    deliverable = _deliverable_node(obj.get("deliverable", ""), nodes)
    return Definition(name, tuple(ordered), after, wrapup, purpose, deliverable)



def _deliverable_node(raw, nodes: dict) -> str:
    if raw == "":
        return ""
    n = nodes.get(raw) if isinstance(raw, str) else None
    if n is None or n.kind != "agent" or not n.produces:
        raise DefinitionError(f"deliverable {raw!r} 必须是一个声明了产物的智能体节点的 id")
    if any(raw in m.needs for m in nodes.values()):
        raise DefinitionError(f"deliverable 的节点 {raw} 必须是尾节点（没有别的节点依赖它）")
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


def _params(raw: dict, nid: str, op: str) -> tuple:
    where = f"节点 {nid}"
    given = raw.get("params", {})
    if not isinstance(given, dict):
        raise DefinitionError(f"{where}的 params 必须是对象")
    need = GATE_OPS[op]
    if set(given) != set(need):
        raise DefinitionError(f"{where}的闸门操作 {op} 的参数必须正好是 {', '.join(need) or '（无）'}，"
                              f"现在写了 {', '.join(sorted(given)) or '（无）'}")
    out = []
    for k in need:
        v = given[k]
        refs = [v] if isinstance(v, str) else v
        if not isinstance(refs, list) or not refs or not all(isinstance(x, str) and x.count(".") == 1 for x in refs):
            raise DefinitionError(f"{where}的参数 {k} 必须是 \"节点.产物\" 或它们的列表")
        out.append((k, tuple(refs)))
    return tuple(out)


def _check_params(nodes: dict, n: Node) -> None:
    for k, refs in n.params:
        for ref in refs:
            src, art = ref.split(".")
            if src not in _ancestors(nodes, n.id):
                raise DefinitionError(f"节点 {n.id} 的参数 {k} 来自 {src}，但它不在闸门的上游")
            if art not in nodes[src].produces:
                raise DefinitionError(f"节点 {n.id} 的参数 {k} 要 {src} 的产物 {art}，但 {src} 没声明它")


def _wrapup(raw, nodes: dict):
    if raw is None:
        return None
    if not isinstance(raw, dict) or set(raw) - {"node", "role", "requests", "skills"}:
        raise DefinitionError("wrapup 必须是只带 node、role、requests、skills 的对象")
    nid = raw.get("node")
    if not isinstance(nid, str) or nid not in nodes or nodes[nid].kind != "agent":
        raise DefinitionError(f"wrapup 的 node {nid!r} 必须是一个智能体节点")
    role = raw.get("role", nodes[nid].role)
    if not isinstance(role, str) or not role:
        raise DefinitionError("wrapup 的 role 必须是非空字符串")
    reqs = raw.get("requests", list(WRAPUP_REQUESTS))
    if not isinstance(reqs, list) or not all(isinstance(x, str) for x in reqs) or set(reqs) - set(WRAPUP_REQUESTS):
        raise DefinitionError(f"wrapup 的 requests 只能取 {', '.join(WRAPUP_REQUESTS)}")
    skills = raw.get("skills")
    if skills is not None and (not isinstance(skills, list) or not all(isinstance(k, str) and k for k in skills)):
        raise DefinitionError("wrapup 的 skills 必须是技能名列表")
    if skills:
        known = rolelib.skill_roles(rolelib.load(str(Path(__file__).parent / "definitions" / "default.roles.json")))
        bad = [k for k in skills if k not in known]
        if bad:
            raise DefinitionError(f"wrapup 的 skills 里有不存在的技能：{', '.join(bad)}（可选：{', '.join(sorted(known))}）")
    return Wrapup(nid, role, tuple(reqs), None if skills is None else tuple(skills))


def _after(raw, lib: dict):
    if not isinstance(raw, list) or not all(isinstance(x, str) and x for x in raw):
        raise DefinitionError("after 必须是 Station 名的字符串列表")
    for s in raw:
        if s not in lib:
            raise DefinitionError(f"after 引用了不存在的 Station：{s}（库里没有）")
        if lib[s].runner != "kernel":
            raise DefinitionError(f"after 里的 Station {s} 不是内核做的站：after 里的 Station 必须由内核做（runner 为 kernel）")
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


def _io_error(label: str, st, provided: set, missing: list, kernel: bool = False) -> DefinitionError:
    names = "、".join(f"“{kind_name(m)}”" for m in missing)
    got = "、".join(kind_name(p) for p in sorted(provided)) or "（无）"
    who = f"after 里的 Station {st.name}" if kernel else f"{label}（Station {st.name}）"
    lack = "前一站没有交出它" if kernel else "上游没有哪一站交出它"
    return DefinitionError(f"{who}需要{names}，但{lack}（现在拿到的只有：{got}）：进出对不上")


def _check_station(nodes: dict, n: Node, lib: dict) -> None:
    st = lib[n.station]
    prev = _upstream_stations(nodes, n.id)
    if prev is not None:
        provided = set().union(*(lib[nodes[p].station].outputs for p in prev)) if prev else set(ENTRY_INPUTS)
        missing = missing_inputs(st, provided)
        if missing:
            raise _io_error(f"节点 {n.id}", st, provided, missing)


def _check_review_target(nodes: dict, n: Node, lib: dict) -> None:
    st = lib[n.station]
    prev = _upstream_stations(nodes, n.id)
    if st.reviews:
        reviewed = [nodes[p].station for p in (prev or [])] + ([nodes[n.reject_to].station] if n.reject_to in nodes else [])
        if st.name in reviewed:
            raise DefinitionError(f"节点 {n.id} 是审查类的 Station {st.name}，不能审同一个 Station 做出来的东西")


def _ancestors(nodes: dict, nid: str) -> set:
    seen: set[str] = set()
    stack = list(nodes[nid].needs)
    while stack:
        cur = stack.pop()
        if cur not in seen:
            seen.add(cur)
            stack.extend(nodes[cur].needs)
    return seen


def _check_reject_target(nodes: dict, n: Node) -> None:
    # 改写自 LoopForge internal/domain/workflow_reject.go：只能退回到严格上游，退回才不会成环。
    if not n.reject_to:
        return
    if n.reject_to not in nodes:
        raise DefinitionError(f"节点 {n.id} 的退回目标“{n.reject_to}”不存在")
    if n.reject_to == n.id:
        raise DefinitionError(f"节点 {n.id} 的退回目标是它自己，不能退回到自己")
    if n.reject_to not in _ancestors(nodes, n.id):
        raise DefinitionError(f"节点 {n.id} 的退回目标“{n.reject_to}”不在它的上游：只能退回到上游节点")


def _check_executable_node(n: Node) -> None:
    if (n.reject_to or n.max_reworks) and not n.reviews:
        raise DefinitionError(f"节点 {n.id} 写了 reject_to / max_reworks，但不是审查站（审查类 Station 的节点），运行时不会按它退回")


def check_executable(defn: Definition) -> None:
    """运行时（sia/workflow.py）不会执行的字段：遇到就明确报错，不静默忽略。
    reject_to / max_reworks 只对审查类 Station 的节点有执行；写在别的节点上不会生效，拒绝。
    角色文件的同类检查见 check_roles_wired。"""
    for n in defn.nodes:
        _check_executable_node(n)


def _roles_file(path: str) -> Path:
    p = Path(path)
    return p.with_name(p.stem + ".roles.json")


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
        raise DefinitionError(f"节点 {', '.join(n.id for n in bare)} 没写 brief，要按 {f.name} 取角色提示词，但它不合格：{e}") from e
    missing = rolelib.missing_roles(Definition(defn.name, tuple(bare)), roles)
    if missing:
        raise DefinitionError(f"{f.name} 里没有角色：{', '.join(missing)}（节点没写 brief，要按角色文件取角色提示词）")


def load(path: str, library: dict | None = None) -> Definition:
    """library：站库；不给就用 sia/stations/ 里的（按现场里的 Line 包走时给包里的站叠上去的那份）。"""
    try:
        with open(path, encoding="utf-8") as f:
            defn = parse(json.load(f), library)
    except (OSError, json.JSONDecodeError, UnicodeDecodeError) as e:
        raise DefinitionError(f"读不了定义文件 {path}：{e}") from e
    try:
        roles = tuple((r.name, r.prompt) for r in rolelib.load(str(_roles_file(path))).values())
    except rolelib.RoleError:
        roles = ()  # 没有或不合格的角色文件由 check_roles_wired 在入口报告（只在有节点要用它时）
    return replace(defn, roles=roles)
