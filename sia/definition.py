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
- 脚本节点：不做。节点里能跑的东西由实例自己决定，不在定义里再开一条执行路径；现在没有排期。
- 子流程：不做。定义是一张平的图，嵌套留到有真实需求时；现在没有排期。

读取在数据进来的地方一次校验：重复 id、未知 kind、缺 role、依赖不存在、有环、不支持的闸门操作、多余字段都拒绝，
报 DefinitionError。执行（由定义推出下一步）见 sia/workflow.py。
"""

from __future__ import annotations

import difflib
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
    """node：出问题的节点 id；where：不属于某个节点时的位置（如 wrapup）；fix：具体怎么改。
    sia lines check 靠这三项把 parse 的拒绝讲成“哪一站、什么问题、怎么改”，规则只在 parse 里写一遍。"""

    def __init__(self, msg: str, node: str = "", fix: str = "", where: str = "", nodes: tuple = ()):
        super().__init__(msg)
        self.node, self.fix, self.where, self.nodes = node, fix, where, tuple(nodes)  # nodes：问题涉及的多个节点 id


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
        raise DefinitionError(f"节点 {nid} 的 {key} 必须是非空字符串列表", node=nid, fix=f"{key} 写成 [\"a\", \"b\"] 这样的非空字符串列表")
    return tuple(v)


def _near(name: str, lib: dict) -> str:
    close = difflib.get_close_matches(name, list(lib), n=2, cutoff=0.5)
    return f"库里相近的有 {'、'.join(close)}" if close else f"库里现有的站：{'、'.join(lib)}"


def _parse_node(raw, i: int, lib: dict, seen) -> tuple:
    """一个节点的全部检查：(Node 或 None, 问题列表)。同一个节点能查到的问题一次收全（每条带位置和改法）；
    某项本身不合格、会让后面的检查变成凭空多报时，只跳过依赖它的那几项。有问题就没有 Node。"""
    if not isinstance(raw, dict):
        return None, [DefinitionError(f"第 {i + 1} 个节点不是一个对象，必须是对象", where=f"nodes 里第 {i + 1} 项", fix="每一站写成 {\"id\": ..., \"kind\": ..., ...}")]
    nid = raw.get("id")
    if not isinstance(nid, str) or not nid:
        return None, [DefinitionError(f"第 {i + 1} 个节点缺 id", where=f"nodes 里第 {i + 1} 项", fix="给它起一个不重复的名字，如 \"id\": \"work\"")]
    where = f"节点 {nid}"
    errs: list = []

    def err(msg: str, fix: str) -> None:
        errs.append(DefinitionError(msg, node=nid, fix=fix))

    def tried(fn, *args):
        try:
            return fn(*args)
        except DefinitionError as e:
            errs.append(e)
            return None

    if nid in seen:
        err(f"有两个节点用了同一个 id（重复的节点 id）：{nid}", "给其中一个改个名字")
        return None, errs  # 重复 id 的节点只报这一条：它别的问题会被标到第一个同名节点的位置，改名后再查
    kind = raw.get("kind")
    if kind not in KINDS:
        err(f"{where}的 kind 写成了 {kind!r}，只能是 {'、'.join(KINDS)}", "kind 只能写 \"agent\"（Agent 做）或 \"gate\"（闸门）")
        kind = None
    op = raw.get("op", "")
    op_ok = False
    if kind == "gate":
        op_ok = isinstance(op, str) and op in GATE_OPS
        if not op_ok:
            err(f"{where}的闸门操作 {op!r} 不支持：只支持 {', '.join(sorted(GATE_OPS))}", f"把 op 改成 {' 或 '.join(repr(k) for k in sorted(GATE_OPS))}")
    role = raw.get("role")
    reviews = False
    station_ok = True
    station_typed = True
    sname = raw.get("station", "")
    if not isinstance(sname, str):
        err(f"{where}的 station 必须写成站名（字符串）", "例如 \"station\": \"implement\"")
        sname, station_ok, station_typed = "", False, False
    elif sname and kind == "agent":
        st = lib.get(sname)
        if st is None:
            err(f"{where}引用了不存在的 Station：{sname}（库里没有）", f"改成库里有的站名：{_near(sname, lib)}")
            station_ok = False
        elif st.runner != "agent":
            err(f"{where}引用的 Station {sname} 由内核做，不能作智能体节点", "把它写到顶层 after 里；这里换成有 Agent 的站")
            station_ok = False
        else:
            role = role if role is not None else st.role
            reviews = st.reviews
    if station_ok and kind is not None and (not isinstance(role, str) or not role):
        err(f"{where}缺 role（没写 station，也没写 role）", "写上 \"station\": \"库里的站名\"（推荐），或写 \"role\"（闸门必须写 role）")
    if kind is not None:
        extra = set(raw) - _FIELDS[kind]
        if extra:
            err(f"{where}（{kind}）有不认识的字段：{'、'.join(sorted(extra))}", f"删掉它们；{kind} 节点只认 {'、'.join(sorted(_FIELDS[kind]))}")
    params = (tried(_params, raw, nid, op) or ()) if op_ok else ()
    brief = raw.get("brief", "")
    if not isinstance(brief, str):
        err(f"{where}的 brief 必须是字符串", "brief 写成一两句话的字符串，或删掉")
    produces = (tried(_str_list, raw, "produces", nid) or ()) if kind == "agent" else ()
    extra_criteria = (tried(_str_list, raw, "criteria", nid) or ()) if kind == "agent" else ()
    if extra_criteria and not sname and station_typed:
        err(f"{where}写了 criteria，但没引用 Station：Line 只能给某一站加要求", "加上 station，或删掉 criteria")
    if len(set(produces)) != len(produces):
        dup = sorted({x for x in produces if produces.count(x) > 1})
        err(f"{where}声明了重复的产物名：{'、'.join(dup)}", f"produces 里每个名字只留一个（重复的：{'、'.join(dup)}）")
    seat = raw.get("seat", "")
    if kind == "agent" and "seat" in raw and seat not in SEATS:
        err(f"{where}的 seat 写成了 {seat!r}，只能是 {'、'.join(SEATS)}", f"seat 写 \"implementer\" 或 \"reviewer\"，或删掉它")
        seat = ""
    reject_to = raw.get("reject_to", "")
    max_reworks = raw.get("max_reworks", 0)
    types_ok = True
    if not isinstance(reject_to, str):
        err(f"{where}的 reject_to 必须写成节点 id（字符串）", "例如 \"reject_to\": \"work\"")
        types_ok = False
    if not isinstance(max_reworks, int) or isinstance(max_reworks, bool) or max_reworks < 0:
        err(f"{where}的 max_reworks 必须是不小于 0 的整数", "写成 2 之类的数字")
        types_ok = False
    if types_ok:
        if max_reworks and not reject_to:
            err(f"{where}写了最多退几次，但没写退回到哪一站：写了 max_reworks 就必须写 reject_to", "加上 \"reject_to\": \"要退回的节点 id\"，或删掉 max_reworks")
        if reject_to and max_reworks < 1:
            err(f"{where}写了退回目标但没写最多退几次：写了 reject_to 就必须写 max_reworks 且不小于 1（0 次等于不许退回，reject_to 白写）",
                f"加上 \"max_reworks\": 2（退回 {reject_to} 最多几次，至少 1），或删掉 reject_to")
    needs = tried(_str_list, raw, "needs", nid)
    if errs:
        return None, errs
    return Node(nid, kind, role, needs, produces, brief, op,
                reject_to, max_reworks, sname, reviews, params, extra_criteria, seat), []


def _top_key_errors(obj: dict) -> list:
    """顶层不认识的键：运行时也拒绝（写错的 afterr 之类不能悄悄不生效）。"""
    errs = []
    for k in obj:
        if k not in TOP_KEYS:
            close = difflib.get_close_matches(str(k), TOP_KEYS, n=1, cutoff=0.5)
            hint = f"是不是写错了？应该是 {close[0]}，改成它" if close else "删掉它"
            errs.append(DefinitionError(f"顶层有不认识的键：{k}（运行时会拒绝它）", where=f"顶层的“{k}”",
                                        fix=f"{hint}（认的键：{'、'.join(TOP_KEYS)}）"))
    return errs


def collect(obj, library: dict | None = None, executable: bool = False):
    """(问题列表, Definition 或 None)：校验的规则只在这里写一遍，把能查到的问题一次收全（每条是带位置和改法的 DefinitionError）。
    每个节点、每项顶层设置各把自己的问题收全；某个节点本身不合格时，依赖它的检查先跳过（改好再查），不凭空多报。
    executable：再查运行时的限制（check_executable）。parse 取第一条抛出，sia lines check 把它们改写成大白话。"""
    lib = stationlib.default_library() if library is None else library
    errs: list = []
    if not isinstance(obj, dict) or not isinstance(obj.get("nodes"), list) or not obj["nodes"]:
        if isinstance(obj, dict):  # 顶层键和 nodes 无关，先报（写错的 afterr 不用等 nodes 改好才看到）
            errs.extend(_top_key_errors(obj))
        errs.append(DefinitionError("定义必须是带非空 nodes 列表的对象", where="最外层", fix="照 sia lines new 生成的文件改"))
        return errs, None

    def attempt(fn, *args):
        try:
            return fn(*args)
        except DefinitionError as e:
            errs.append(e)
            return None

    errs.extend(_top_key_errors(obj))
    name = obj.get("name", "")
    if not isinstance(name, str):
        errs.append(DefinitionError("name 必须是字符串", where="name", fix="写成 \"name\": \"my-line\""))
    purpose = obj.get("purpose", "")
    if not isinstance(purpose, str):
        errs.append(DefinitionError("purpose 必须是字符串", where="purpose", fix="写成一句话的字符串，或删掉 purpose"))
    nodes: dict[str, Node] = {}
    seen: dict = {}  # 出现过的 id（不论节点合不合格）
    bad: set = set()  # 自己有问题的节点 id
    for i, raw in enumerate(obj["nodes"]):
        n, node_errs = _parse_node(raw, i, lib, seen)
        errs.extend(node_errs)
        rid = raw.get("id") if isinstance(raw, dict) else None
        if n is not None:
            nodes[n.id] = n
        if isinstance(rid, str) and rid and rid not in seen:
            seen[rid] = None
            if n is None:
                bad.add(rid)
    tainted: set = set()  # 依赖了不存在或不合格节点的节点：它们的上下游检查先跳过
    for n in nodes.values():
        for d in n.needs:
            if d not in nodes:
                tainted.add(n.id)
                if d not in bad:
                    errs.append(DefinitionError(f"节点 {n.id} 依赖的“{d}”不存在", node=n.id,
                                                fix=f"needs 里只能写本定义里有的节点 id（现有：{'、'.join(seen)}）"))
    grew = True
    while grew:  # 间接依赖了不合格节点的也算：它们依赖上游结构的检查先跳过
        grew = False
        for n in nodes.values():
            if n.id not in tainted and any(d in tainted for d in n.needs):
                tainted.add(n.id)
                grew = True
    view = {k: replace(n, needs=tuple(d for d in n.needs if d in nodes)) for k, n in nodes.items()}
    ordered, left = order_by_needs(list(view.values()), lambda n: n.id, lambda n: n.needs)
    if left:
        errs.append(DefinitionError(f"依赖绕成了圈（有环），涉及：{'、'.join(sorted(n.id for n in left))}", where="needs", fix="去掉其中一条 needs，让它们有先后"))
    for n in view.values():
        if n.id not in tainted:
            if n.reject_to not in bad:  # 指向不合格节点的引用：它自己的问题已经报过，改好再查
                attempt(_check_reject_target, view, n, list(seen))
            if not any(ref.split('.')[0] in bad for _, refs in n.params for ref in refs):
                attempt(_check_params, view, n)
        else:  # 依赖了坏节点：只查与上游结构无关的引用（id 是否存在、是否指向自己），其余等上游改好再查
            if n.reject_to and n.reject_to not in bad:
                attempt(_check_reject_exists, view, n, list(seen))
            attempt(_check_param_sources_exist, view, n, bad, list(seen))
        if executable:
            attempt(_check_executable_node, n)
    after_raw = obj.get("after", [])
    after = attempt(_after, after_raw, lib, errs)
    if not left:
        for n in view.values():
            if n.station and n.id not in tainted:
                attempt(_check_station, view, n, lib)
                attempt(_check_review_target, view, n, lib)
        if after is not None and not bad and not tainted:
            items = [(n.id, n.needs, n.station, n.kind) for n in ordered]
            for i, (s, provided, missing) in enumerate(after_flow(items, after, lib), 1):
                if missing:
                    errs.append(_io_error(f"after 里的“{s}”（内核第 {i} 站）", lib[s], provided, missing, lib, kernel=True, first=i == 1))
    wrapup = None
    raw_wrap = obj.get("wrapup")
    wnode = raw_wrap.get("node") if isinstance(raw_wrap, dict) else None
    if not (isinstance(wnode, str) and wnode in bad):
        wrapup = attempt(_wrapup, raw_wrap, view)
    deliverable = ""
    dnode = obj.get("deliverable", "")
    if not (isinstance(dnode, str) and dnode in bad):
        deliverable = attempt(_deliverable_node, dnode, view) or ""
    if errs:
        return errs, None
    return [], Definition(name, tuple(ordered), after, wrapup, purpose, deliverable)


def parse(obj, library: dict | None = None) -> Definition:
    """library：{站名: Station}；不给就用 sia/stations/ 里的库。有问题抛第一条 DefinitionError；要全部问题用 collect。"""
    errs, defn = collect(obj, library)
    if errs:
        raise errs[0]
    return defn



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


def _params(raw: dict, nid: str, op: str) -> tuple:
    where = f"节点 {nid}"
    given = raw.get("params", {})
    if not isinstance(given, dict):
        raise DefinitionError(f"{where}的 params 必须是对象", node=nid, fix="写成 {\"参数名\": \"节点.产物\"}")
    need = GATE_OPS[op]
    if set(given) != set(need):
        raise DefinitionError(f"{where}的闸门操作 {op} 的参数必须正好是 {', '.join(need) or '（无）'}，"
                              f"现在写了 {', '.join(sorted(given)) or '（无）'}", node=nid, fix=f"params 只写 {', '.join(need) or '（无）'}")
    out = []
    for k in need:
        v = given[k]
        refs = [v] if isinstance(v, str) else v
        if not isinstance(refs, list) or not refs or not all(isinstance(x, str) and x.count(".") == 1 for x in refs):
            raise DefinitionError(f"{where}的参数 {k} 必须是 \"节点.产物\" 或它们的列表", node=nid, fix=f"{k} 写成 \"节点id.产物名\"，如 \"work.work_product\"")
        out.append((k, tuple(refs)))
    return tuple(out)


def _check_params(nodes: dict, n: Node) -> None:
    for k, refs in n.params:
        for ref in refs:
            src, art = ref.split(".")
            if src not in _ancestors(nodes, n.id):
                raise DefinitionError(f"节点 {n.id} 的参数 {k} 来自 {src}，但它不在闸门的上游", node=n.id, fix=f"{k} 只能取闸门上游节点的产物；或给闸门补上 needs")
            if art not in nodes[src].produces:
                raise DefinitionError(f"节点 {n.id} 的参数 {k} 要 {src} 的产物 {art}，但 {src} 没声明它", node=n.id, fix=f"在 {src} 的 produces 里加上 {art}，或改成它声明过的产物")


def _check_reject_exists(nodes: dict, n: Node, known: list) -> None:
    """tainted 节点用：只查退回目标存在、不是自己，不查它在不在上游。"""
    if n.reject_to not in nodes:
        raise DefinitionError(f"节点 {n.id} 的退回目标“{n.reject_to}”不存在", node=n.id, fix=f"reject_to 只能写本定义里的节点 id（现有：{'、'.join(known)}）")
    if n.reject_to == n.id:
        raise DefinitionError(f"节点 {n.id} 的退回目标是它自己，不能退回到自己", node=n.id, fix="改成它上游的某一站；它是第一站就删掉 reject_to 和 max_reworks")


def _check_param_sources_exist(nodes: dict, n: Node, bad: set, known: list) -> None:
    """tainted 节点用：只查参数引用的来源节点 id 存在（指向不合格节点的不报），不查它在不在闸门上游。"""
    for k, refs in n.params:
        for ref in refs:
            src = ref.split(".")[0]
            if src not in nodes and src not in bad:
                raise DefinitionError(f"节点 {n.id} 的参数 {k} 来自 {src}，但本定义里没有这个节点", node=n.id,
                                      fix=f"{k} 只能取本定义里节点的产物（现有：{'、'.join(known)}）")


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


def _after(raw, lib: dict, errs: list | None = None):
    """给了 errs 就把每个坏条目都收进去（返回 None）；不给就抛第一条。"""
    if not isinstance(raw, list) or not all(isinstance(x, str) and x for x in raw):
        raise DefinitionError("after 必须是 Station 名的字符串列表", where="after", fix="写成 [\"check\", \"install\"] 这样")
    bad = []
    for s in raw:
        if s not in lib:
            bad.append(DefinitionError(f"after 引用了不存在的 Station：{s}（库里没有）", where=f"after 里的“{s}”", fix=f"改成库里有的站名：{_near(s, lib)}"))
        elif lib[s].runner != "kernel":
            bad.append(DefinitionError(f"after 里的 Station {s} 不是内核做的站：after 里的 Station 必须由内核做（runner 为 kernel）", where=f"after 里的“{s}”", fix="after 里只放内核做的站；有 Agent 的站写进 nodes"))
    if bad:
        if errs is None:
            raise bad[0]
        errs.extend(bad)
        return None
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


def _makers(lib: dict, need: str, exclude: str, runner: str) -> list:
    return [s.name for s in lib.values() if need in s.outputs and s.name != exclude and s.runner == runner]


def _makers_each(lib: dict, missing: list, exclude: str, runner: str) -> str:
    """每个缺的东西分别说谁交出它：只缺一样时是“，库里交出它的有 X”；缺多样时逐样列，没有的明说没有。"""
    per = [(m, _makers(lib, m, exclude, runner)) for m in missing]
    who = "内核站" if runner == "kernel" else "Agent 站"
    if len(missing) == 1:
        return f"，库里交出它的有 {'、'.join(per[0][1])}" if per[0][1] else ""
    return "（" + "；".join(f"“{kind_name(m)}”" + (f"库里交出它的有 {'、'.join(ns)}" if ns else f"没有{who}交出它") for m, ns in per) + "）"


def _io_error(label: str, st, provided: set, missing: list, lib: dict, kernel: bool = False, first: bool = False,
              nid: str = "") -> DefinitionError:
    """进出对不上：按出问题的位置分别给改法（Agent 站排在最前 / 排在后面 / after 里第一个内核站 / after 里后面的内核站）。
    缺的每样东西分别找交出它的站，不拿第一样顶替全部。"""
    names = "、".join(f"“{kind_name(m)}”" for m in missing)
    got = "、".join(kind_name(p) for p in sorted(provided)) or "（无）"
    maker = _makers_each(lib, missing, st.name, "kernel" if kernel else "agent")
    if kernel and first:
        agents = _makers_each(lib, missing, st.name, "agent")
        kernel_has = [m for m in missing if _makers(lib, m, st.name, "kernel")]
        fix = (f"after 里的第一站拿到的是最后一个 Agent 站交出的东西（{got}）："
               + (f"让最后的 Agent 站交出{names}{agents}，或" if any(_makers(lib, m, st.name, "agent") for m in missing)
                  else f"库里没有 Agent 站交出{names}，")
               + (f"把它挪到交出{names}的内核站之后{maker}" if len(kernel_has) == len(missing)
                  else f"把它挪到交出它们的内核站之后{maker}；没有内核站交出的，就只能删掉 after 里的 {st.name}"))
    elif kernel:
        def nm(ms):
            return "、".join(f"“{kind_name(m)}”" for m in ms)
        none = [m for m in missing if not _makers(lib, m, st.name, "kernel")]
        some = [m for m in missing if m not in none]
        parts = []
        if some:
            parts.append(f"在它前面放一个交出{nm(some)}的内核站{_makers_each(lib, some, st.name, 'kernel')}（如 after 里先放 check）")
        if none:
            parts.append(f"没有内核站交出{nm(none)}：调整 after 的顺序（让能交出它的站排在前面），或删掉 after 里的 {st.name}")
        else:
            parts.append("或调整顺序")
        fix = "，".join(parts) if not none else "；".join(parts)
    elif first:
        entry = [s.name for s in lib.values() if s.runner == "agent" and set(s.inputs) <= ENTRY_INPUTS]
        fix = (f"它排在最前，只能拿到“需求”：换成只要“需求”的站（{'、'.join(entry)}），"
               f"或先加一个交出{names}的站{maker}，并写进它的 needs")
    else:
        fix = f"在它前面（needs）放一个交出{names}的站{maker}，或调整顺序"
    who = f"after 里的 Station {st.name}" if kernel else f"{label}（Station {st.name}）"
    lack = "前一站没有交出它" if kernel else "上游没有哪一站交出它"
    msg = f"{who}需要{names}，但{lack}（现在拿到的只有：{got}）：进出对不上"
    return DefinitionError(msg, node=nid, where="" if nid else label, fix=fix)


def _check_station(nodes: dict, n: Node, lib: dict) -> None:
    st = lib[n.station]
    prev = _upstream_stations(nodes, n.id)
    if prev is not None:
        provided = set().union(*(lib[nodes[p].station].outputs for p in prev)) if prev else set(ENTRY_INPUTS)
        missing = missing_inputs(st, provided)
        if missing:
            raise _io_error(f"节点 {n.id}", st, provided, missing, lib, first=not prev, nid=n.id)


def _check_review_target(nodes: dict, n: Node, lib: dict) -> None:
    """和进出检查分开查，一个节点两种问题都能一次报出来。"""
    st = lib[n.station]
    prev = _upstream_stations(nodes, n.id)
    if st.reviews:
        reviewed = [nodes[p].station for p in (prev or [])] + ([nodes[n.reject_to].station] if n.reject_to in nodes else [])
        if st.name in reviewed:
            raise DefinitionError(f"节点 {n.id} 是审查类的 Station {st.name}，不能审同一个 Station 做出来的东西", node=n.id,
                                  fix="审的和做的要不同的站，换一个站来审或来做")


def _ancestors(nodes: dict, nid: str) -> set:
    seen: set[str] = set()
    stack = list(nodes[nid].needs)
    while stack:
        cur = stack.pop()
        if cur not in seen:
            seen.add(cur)
            stack.extend(nodes[cur].needs)
    return seen


def _check_reject_target(nodes: dict, n: Node, known: list) -> None:
    # 改写自 LoopForge internal/domain/workflow_reject.go：只能退回到严格上游，退回才不会成环。
    if not n.reject_to:
        return
    if n.reject_to not in nodes:
        raise DefinitionError(f"节点 {n.id} 的退回目标“{n.reject_to}”不存在", node=n.id, fix=f"reject_to 只能写本定义里的节点 id（现有：{'、'.join(known)}）")
    if n.reject_to == n.id:
        ups = sorted(_ancestors(nodes, n.id))
        fix = (f"改成它上游的某一站（{'、'.join(ups)}）" if ups
               else "它是第一站，没有上游可退：删掉 reject_to 和 max_reworks（要退回就先给它加 needs）")
        raise DefinitionError(f"节点 {n.id} 的退回目标是它自己，不能退回到自己", node=n.id, fix=fix)
    if n.reject_to not in _ancestors(nodes, n.id):
        raise DefinitionError(f"节点 {n.id} 的退回目标“{n.reject_to}”不在它的上游：只能退回到上游节点", node=n.id,
                              fix="只能退回到沿 needs 往前能走到的站，要么改 reject_to，要么给本站补上 needs")


def _check_executable_node(n: Node) -> None:
    if (n.reject_to or n.max_reworks) and not n.reviews:
        raise DefinitionError(f"节点 {n.id} 写了 reject_to / max_reworks，但不是审查站（审查类 Station 的节点），运行时不会按它退回",
                              node=n.id, fix="只在审查类的站（如 review）上写 reject_to / max_reworks，其余节点删掉")


def check_executable(defn: Definition) -> None:
    """运行时（sia/workflow.py）不会执行的字段：遇到就明确报错，不静默忽略。
    reject_to / max_reworks 只对审查类 Station 的节点有执行；写在别的节点上不会生效，拒绝。
    所有这样的节点一次列全。角色文件的同类检查见 check_roles_wired。"""
    errs = []
    for n in defn.nodes:
        try:
            _check_executable_node(n)
        except DefinitionError as e:
            errs.append(e)
    if len(errs) == 1:
        raise errs[0]
    if errs:
        raise DefinitionError("；".join(str(e) for e in errs), node=errs[0].node, fix="；".join(dict.fromkeys(e.fix for e in errs)),
                              nodes=tuple(e.node for e in errs))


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
        raise DefinitionError(f"节点 {', '.join(n.id for n in bare)} 没写 brief，要按 {f.name} 取角色提示词，但它不合格：{e}", where=f"角色文件 {f.name}", fix="照 sia/definitions/product-delivery.roles.json 的格式改，或给节点写 brief",
                              nodes=tuple(n.id for n in bare)) from e
    missing = rolelib.missing_roles(Definition(defn.name, tuple(bare)), roles)
    if missing:
        raise DefinitionError(f"{f.name} 里没有角色：{', '.join(missing)}（节点没写 brief，要按角色文件取角色提示词）", where=f"角色文件 {f.name}", fix="在文件里加上这些角色，或给节点写 brief",
                              nodes=tuple(n.id for n in bare if n.role in missing))


def load(path: str, library: dict | None = None) -> Definition:
    """library：站库；不给就用 sia/stations/ 里的（按现场里的 Line 包走时给包里的站叠上去的那份）。"""
    try:
        with open(path, encoding="utf-8") as f:
            defn = parse(json.load(f), library)
    except (OSError, json.JSONDecodeError, UnicodeDecodeError) as e:
        raise DefinitionError(f"读不了定义文件 {path}：{e}", where="定义文件", fix="检查路径和 JSON 格式") from e
    try:
        roles = tuple((r.name, r.prompt) for r in rolelib.load(str(_roles_file(path))).values())
    except rolelib.RoleError:
        roles = ()  # 没有或不合格的角色文件由 check_roles_wired 在入口报告（只在有节点要用它时）
    return replace(defn, roles=roles)
