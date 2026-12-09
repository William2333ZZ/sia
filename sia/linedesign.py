"""`sia lines check` 和 `sia lines new`：给 Line designer 的工具（工作项 #204）。属于 SIA 可改部分。

check：读一份还没放进 sia/definitions/ 的定义（及同目录的同名角色文件），把问题一条条用大白话列出来——
哪一站、什么问题、怎么改；能用就照 `sia lines <名字>` 的样子讲一遍。只读 Station 库和定义格式。
definition.parse 遇到第一个问题就停；这里在它前面把常见的问题一次查全，
查不出但 parse 还是拒绝的，把 parse 的话原样当一条问题报，所以“报能用”一定等于 parse 能读。

new：在当前目录生成一份起步定义，引用库里现有的站，能直接通过 check。
"""

from __future__ import annotations

import difflib
import json
from pathlib import Path

from sia import definition, domain, lines, role as roledef, station as stationlib


def _library():
    try:
        return stationlib.default_library(), ""
    except stationlib.StationError as e:
        return {}, f"Station 库读不了：{e}"


def _near(name: str, lib: dict) -> str:
    close = difflib.get_close_matches(name, list(lib), n=2, cutoff=0.5)
    return f"库里相近的有 {'、'.join(close)}" if close else f"库里现有的站：{'、'.join(lib)}"


def _label(order: list, nid: str, raw: dict) -> str:
    """“第 N 站（节点 id，Station 名）”：N 按依赖顺序数，闸门不算站。"""
    steps = [n for n in order if n["kind"] != "gate"]
    pos = next((i for i, n in enumerate(steps, 1) if n["id"] == nid), None)
    st = f"，Station {raw['station']}" if raw.get("station") else ""
    head = f"第 {pos} 站" if pos else "闸门"
    return f"{head}（{nid}{st}）"


def _upstream(nodes: dict, nid: str):
    """上游最近的站节点 id（闸门穿过）；碰到没写站的智能体节点返回 None。需要 needs 都存在才调用。"""
    out = []
    for d in nodes[nid]["needs"]:
        if nodes[d]["station"]:
            out.append(d)
        elif nodes[d]["kind"] == "gate":
            sub = _upstream(nodes, d)
            if sub is None:
                return None
            out.extend(sub)
        else:
            return None
    return out


def _ancestors(nodes: dict, nid: str) -> set:
    seen, stack = set(), list(nodes[nid]["needs"])
    while stack:
        cur = stack.pop()
        if cur in nodes and cur not in seen:
            seen.add(cur)
            stack.extend(nodes[cur]["needs"])
    return seen


def _problems(obj, lib: dict, path: Path) -> list:
    """[(位置, 问题, 怎么改)]：把 definition.parse 会逐个拒绝的常见问题一次查全。"""
    out = []
    if not isinstance(obj, dict) or not isinstance(obj.get("nodes"), list) or not obj["nodes"]:
        return [("整份定义", "最外层必须是带 nodes 列表（至少一站）的对象", "照 sia lines new 生成的文件改")]
    raw_list = [r for r in obj["nodes"]]
    for i, r in enumerate(raw_list, 1):
        if not isinstance(r, dict):
            out.append((f"nodes 里第 {i} 项", "不是一个对象", "每一站写成 {\"id\": ..., \"kind\": ..., ...}"))
        elif not isinstance(r.get("id"), str) or not r["id"]:
            out.append((f"nodes 里第 {i} 项", "没写 id", "给它起一个不重复的名字，如 \"id\": \"work\""))
    dicts = [r for r in raw_list if isinstance(r, dict) and isinstance(r.get("id"), str) and r["id"]]
    ids = [r["id"] for r in dicts]
    dup_ids = sorted({i for i in ids if ids.count(i) > 1})
    norm = {}
    for r in dicts:
        norm.setdefault(r["id"], {"id": r["id"], "kind": r.get("kind"), "role": r.get("role"),
                                  "needs": lines._strs(r, "needs"), "station": r.get("station") if isinstance(
                                      r.get("station"), str) else "", "raw": r})
    ordered, left = definition.order_by_needs(list(norm.values()), lambda n: n["id"],
                                              lambda n: [d for d in n["needs"] if d in norm])
    ordered = ordered + left
    for i in dup_ids:
        out.append((_label(ordered, i, norm[i]["raw"]), "有两个节点用了同一个 id", "给其中一个改个名字"))
    for n in ordered:
        r = n["raw"]
        where = _label(ordered, n["id"], r)
        kind = r.get("kind")
        if kind not in definition.KINDS:
            out.append((where, f"kind 写成了 {kind!r}", "只能写 \"agent\"（Agent 做）或 \"gate\"（闸门）"))
            continue
        extra = set(r) - definition._FIELDS[kind]
        if extra:
            out.append((where, f"有不认识的字段：{'、'.join(sorted(extra))}",
                        f"删掉它们；{kind} 节点只认 {'、'.join(sorted(definition._FIELDS[kind]))}"))
        for d in n["needs"]:
            if d not in norm:
                out.append((where, f"依赖的“{d}”不存在", f"needs 里只能写本定义里有的节点 id（现有：{'、'.join(norm)}）"))
        if kind != "agent":
            continue
        _agent_problems(out, where, n, r, norm, lib)
    if left:
        out.append(("整份定义", f"依赖绕成了圈，涉及：{'、'.join(sorted(n['id'] for n in left))}", "去掉其中一条 needs，让它们有先后"))
    out.extend(_after_problems(obj, norm, lib, ordered))
    return out


def _agent_problems(out: list, where: str, n: dict, r: dict, norm: dict, lib: dict) -> None:
    sname = n["station"]
    if r.get("station") is not None and not isinstance(r.get("station"), str):
        out.append((where, "station 必须写成站名（字符串）", "例如 \"station\": \"implement\""))
    st = lib.get(sname) if sname else None
    if sname and st is None:
        out.append((where, f"引用了 Station 库里没有的“{sname}”", f"改成库里有的站名：{_near(sname, lib)}"))
    elif st is not None and st.runner != "agent":
        out.append((where, f"“{sname}”是内核做的站，不能当 Agent 站用", f"把它写到顶层 after 里；这里换成有 Agent 的站"))
    if not sname and not (isinstance(r.get("role"), str) and r.get("role")):
        out.append((where, "没写 station，也没写 role", "写上 \"station\": \"库里的站名\"（推荐），或写 role"))
    if r.get("criteria") not in (None, []) and not sname:
        out.append((where, "写了 criteria（这条 Line 自己加的要求），但没引用 Station", "加上 station，或删掉 criteria"))
    elif "criteria" in r and not (isinstance(r["criteria"], list) and all(isinstance(c, str) and c for c in r["criteria"])):
        out.append((where, "criteria 必须是一组非空的话", "写成 [\"要求一\", \"要求二\"]"))
    rt, mr = r.get("reject_to", ""), r.get("max_reworks", 0)
    if isinstance(mr, bool) or not isinstance(mr, int) or mr < 0:
        out.append((where, "max_reworks 必须是不小于 0 的整数", "写成 2 之类的数字"))
        mr = 0
    if not isinstance(rt, str):
        out.append((where, "reject_to 必须写成节点 id", "例如 \"reject_to\": \"work\""))
        rt = ""
    if rt and mr < 1:
        out.append((where, "写了退回目标但没写最多退几次", f"加上 \"max_reworks\": 2（退回 {rt} 最多几次，至少 1）"))
    if mr and not rt:
        out.append((where, "写了最多退几次，但没写退回到哪一站", "加上 \"reject_to\": \"要退回的节点 id\"，或删掉 max_reworks"))
    if rt:
        if rt not in norm:
            out.append((where, f"退回目标“{rt}”不存在", f"reject_to 只能写本定义里的节点 id（现有：{'、'.join(norm)}）"))
        elif rt == n["id"]:
            out.append((where, "退回目标是它自己", "改成它上游的某一站"))
        elif rt not in _ancestors(norm, n["id"]):
            out.append((where, f"退回目标“{rt}”不在它的上游", "只能退回到沿 needs 往前能走到的站，要么改 reject_to，要么给本站补上 needs"))
        if st is not None and not st.reviews:
            out.append((where, "写了退回，但这一站不是审查站，运行时不会按它退回", "只在审查类的站（如 review）上写 reject_to / max_reworks"))
    if st is not None and st.runner == "agent":
        _flow_problems(out, where, n, st, norm, lib)
        if st.reviews:
            prev = _upstream(norm, n["id"]) if all(d in norm for d in n["needs"]) else None
            reviewed = [norm[p]["station"] for p in prev or []] + ([norm[rt]["station"]] if rt in norm else [])
            if st.name in reviewed:
                out.append((where, f"审查站 {st.name} 在审同一个 Station 做出来的东西", "审的和做的要不同的站，换一个站来审或来做"))


def _flow_problems(out: list, where: str, n: dict, st, norm: dict, lib: dict) -> None:
    if not all(d in norm for d in n["needs"]):
        return
    prev = _upstream(norm, n["id"])
    if prev is None or any(norm[p]["station"] not in lib for p in prev):
        return
    provided = set().union(*(lib[norm[p]["station"]].outputs for p in prev)) if prev else set(definition.ENTRY_INPUTS)
    for need in definition.missing_inputs(st, provided):
        name = lines._KINDS.get(need, need)
        makers = [s.name for s in lib.values() if need in s.outputs and s.name != st.name]
        out.append((where, f"需要“{name}”，但上游没有哪一站交出它",
                    f"在它前面（needs）放一个交出“{name}”的站" + (f"，库里交出它的有 {'、'.join(makers)}" if makers else "")
                    + ("；第一站只能要“需求”" if not prev else "")))


def _after_problems(obj: dict, norm: dict, lib: dict, ordered: list) -> list:
    after = obj.get("after", [])
    if not isinstance(after, list) or not all(isinstance(x, str) and x for x in after):
        return [("after", "必须是站名的列表", "写成 [\"check\", \"install\"] 这样")]
    out = []
    for s in after:
        if s not in lib:
            out.append((f"after 里的“{s}”", "Station 库里没有这个站", f"改成库里有的：{_near(s, lib)}"))
        elif lib[s].runner != "kernel":
            out.append((f"after 里的“{s}”", "它有 Agent，不是内核做的站", "after 里只能放内核做的站（如 check、install）；有 Agent 的站写进 nodes"))
    if out:
        return out
    items = [(n["id"], n["needs"], n["station"], n["kind"]) for n in ordered]
    tails_ok = all(isinstance(n["raw"], dict) for n in ordered)
    if tails_ok:
        for i, (s, provided, missing) in enumerate(definition.after_flow(items, tuple(after), lib), 1):
            for need in missing:
                name = lines._KINDS.get(need, need)
                out.append((f"after 里的“{s}”（内核第 {i} 站）", f"需要“{name}”，但前一站没有交出它",
                            f"在它前面放一个交出“{name}”的站（如 after 里先放 check），或调整顺序"))
    return out


def _roles_problems(obj, path: Path) -> list:
    f = path.with_name(path.stem + ".roles.json")
    if not f.exists():
        return []
    try:
        roles = roledef.load(str(f))
    except roledef.RoleError as e:
        return [(f"角色文件 {f.name}", f"读不了或不合格：{e}", "照 sia/definitions/product-delivery.roles.json 的格式改")]
    out = []
    nodes = obj.get("nodes") if isinstance(obj, dict) else None
    for r in nodes if isinstance(nodes, list) else []:
        if isinstance(r, dict) and r.get("kind") == "agent":
            role = r.get("role")
            if isinstance(role, str) and role and role not in roles:
                out.append((_node_label(obj, r.get("id")), f"role 写的“{role}”在 {f.name} 里没有",
                            f"改成文件里有的角色（{'、'.join(roles)}），或在文件里加上这个角色"))
    if not out:  # 同目录有角色文件而节点没写 brief：运行时拒绝（definition.check_roles_wired）
        for r in nodes if isinstance(nodes, list) else []:
            if isinstance(r, dict) and r.get("kind") == "agent" and not (isinstance(r.get("brief"), str) and r["brief"]):
                out.append((_node_label(obj, r.get("id")), f"没写 brief，而同目录有 {f.name}：角色文件还没接进运行时，智能体拿不到角色提示词",
                            "给这一站写一两句 \"brief\"，说清它这一站的角色和任务"))
    return out


def _top_key_problems(obj) -> list:
    out = []
    for k in obj if isinstance(obj, dict) else ():
        if k not in definition.TOP_KEYS:
            close = difflib.get_close_matches(str(k), definition.TOP_KEYS, n=1, cutoff=0.5)
            hint = f"是不是写错了？应该是 {close[0]}，改成它" if close else "删掉它"
            out.append((f"顶层的“{k}”", "不是认识的键，运行时会拒绝它", f"{hint}（认的键：{'、'.join(definition.TOP_KEYS)}）"))
    return out


def _node_label(obj, nid) -> str:
    """和 _problems 同一种“第 N 站（id，Station …）”写法；obj 里找不到该节点就退回“节点 id”。"""
    nodes = obj.get("nodes") if isinstance(obj, dict) else None
    by_id = {r["id"]: r for r in nodes if isinstance(r, dict) and isinstance(r.get("id"), str)} if isinstance(nodes, list) else {}
    if nid not in by_id:
        return f"节点 {nid}"
    order = [{"id": i, "kind": r.get("kind")} for i, r in by_id.items()]
    ordered, left = definition.order_by_needs(order, lambda n: n["id"],
                                              lambda n: [d for d in lines._strs(by_id[n["id"]], "needs") if d in by_id])
    return _label(ordered + left, nid, by_id[nid])


def _registry_problems(p: Path) -> list:
    """放在 sia/definitions/ 里的 Line 要在某个 sia/domains/*.json 登记，否则 sia lines 按领域看不到它。"""
    try:
        if p.resolve().parent != domain.DEFINITIONS_DIR.resolve() or p.name.endswith(".roles.json"):
            return []
        registered = {q.name for d in domain.all_domains().values() for q in d.lines().values() if q is not None}
    except domain.DomainError as e:
        return [("领域登记", f"领域文件读不了：{e}", "先改好 sia/domains/ 里的领域文件")]
    if p.name in registered:
        return []
    return [("领域登记", f"{p.name} 还没有在任何领域里登记，sia lines 按领域看不到它",
             f"在 sia/domains/<领域>.json 的 lines 里加上 \"{p.stem}\": \"{p.name}\"")]


def _parse_problem(obj, e: definition.DefinitionError) -> tuple:
    """parse 的拒绝：带了位置和改法的照着报，没带的原话当一条报。"""
    fix = e.fix or "照这句话改；还不清楚就看 docs/line-designer.md"
    if e.where:
        return (e.where, str(e), fix)
    if e.node:
        return (_node_label(obj, e.node), str(e), fix)
    return ("整份定义", str(e), fix)


def check(path: str):
    """(文字, 退出码)：0 能用，1 有问题，2 读不到文件。"""
    p = Path(path)
    if not p.is_file():
        return f"找不到定义文件：{path}。用法：sia lines check <定义文件路径>", 2
    lib, lib_problem = _library()
    if lib_problem:
        return f"⚠ {lib_problem}，没法检查。", 1
    try:
        obj = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        return (f"{p.name} 现在不能用，有 1 个问题：\n\n1. 整份定义：文件不是合法的 JSON（{e}）\n"
                "   怎么改：看错误里的行、列，常见是漏了逗号、引号或括号。"), 1
    probs = _problems(obj, lib, p) + _top_key_problems(obj) + _roles_problems(obj, p) + _registry_problems(p)
    if not probs:  # 查不出，但 parse 或运行时的另外几项检查还拒绝：原话当一条报
        try:
            d = definition.parse(obj, lib)
            definition.check_executable(d)
            definition.check_roles_wired(d, str(p))
        except definition.DefinitionError as e:
            probs.append(_parse_problem(obj, e))
    if probs:
        out = [f"{p.name} 现在不能用，有 {len(probs)} 个问题：", ""]
        for i, (where, what, fix) in enumerate(probs, 1):
            out.append(f"{i}. {where}：{what}。\n   怎么改：{fix}")
        return "\n".join(out), 1
    line = lines._load_file(p, lib)
    return f"{p.name} 能用。下面是它的样子（和 sia lines 讲现有 Line 的写法一样）：\n\n{lines.render_line(line, lib)}", 0


_STARTER_NOTES = [
    "这是一份起步的 Line 定义，由 sia lines new 生成。JSON 里没法写注释，说明都放在这个“说明”里；改完用 sia lines check 这个文件 检查。",
    "name 是这条 Line 的名字，purpose 是一句话说它干什么。",
    "nodes 是一站一站要做的事：id 随便起（别重复）；station 是 Station 库里的站名（sia lines 能看到全部）；needs 写它排在谁后面；produces 写它交出的东西的名字。",
    "第 1 站 work（implement）：把需求做成成果，没有 needs 说明它是第一站。",
    "第 2 站 check-work（review）：独立审查。reject_to 是不通过时退回到哪一站（必须是它上游的站），max_reworks 是最多退几次。两个要一起写。",
    "想给某一站加只对这条 Line 成立的要求，在那一站里写 \"criteria\": [\"要求一\"]。",
    "after 是所有站做完之后由内核做的站，这里只做检查（check）。需要换上新版本就在后面加 \"install\"。",
    "详细的设计方法见 docs/line-designer.md。",
]


def starter(name: str) -> dict:
    return {"说明": _STARTER_NOTES, "name": name,
            "purpose": "把需求做成成果，经独立审查（不通过退回重做）后由内核检查。",
            "nodes": [
                {"id": "work", "kind": "agent", "station": "implement", "produces": ["work_product"]},
                {"id": "check-work", "kind": "agent", "station": "review", "needs": ["work"], "produces": ["verdict"],
                 "reject_to": "work", "max_reworks": 2}],
            "after": ["check"]}


def new(name: str, cwd: str = ".") -> tuple:
    """(文字, 退出码)：在 cwd 里生成 <名字>.json；已有同名文件不覆盖。"""
    name = name.strip()
    if (not name or name in (".", "..") or any(c in name for c in '/\\:') or name.endswith((".json", ".roles"))
            or name.startswith(".")):
        return ("名字不合适：不能为空，不能带路径符号，不能以 .json、.roles 结尾。"
                "例：sia lines new my-line"), 2
    target = Path(cwd) / f"{name}.json"
    if target.exists():
        return f"{target.name} 已经存在，没有覆盖它。换个名字，或先把旧文件挪走。", 1
    target.write_text(json.dumps(starter(name), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return (f"已生成 {target.name}（两站加内核检查的起步 Line）。\n下一步：\n"
            f"  1. 打开它，照里面的“说明”改；\n  2. sia lines check {target.name} 检查；\n"
            "  3. 怎样设计看 docs/line-designer.md。"), 0
