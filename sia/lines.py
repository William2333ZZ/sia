"""`sia lines`：用大白话把现有的 Line 和 Station 讲出来（工作项 #174）。属于 SIA 可改部分。

只读：读 sia/definitions/*.json（Line）、sia/stations/（Station 库）和角色文件，不改任何东西。
定义有问题时（引用了不存在的 Station、进出对不上等）照实说出问题，不崩：
能读的部分照常讲，读取时的校验结论（definition.parse 的报错）原样带出来。
"""

from __future__ import annotations

import json
from pathlib import Path

from sia import definition, domain, role as roledef, station as stationlib

DEFINITIONS_DIR = Path(__file__).parent / "definitions"
DEFAULT_KEY = "default"
DEFAULT_FILE = "默认 Line，写在代码里，没有定义文件"
DEFAULT_PURPOSE = "把工作项做成实现区里的改动，交给把关方审查，通过后由内核检查并换上新版本。"

# 站与站之间传递的东西叫什么（产物的“种类”名）；不认识的原样显示。
_KINDS = {"request": "需求", "work_product": "成果", "verdict": "审查结论", "check_report": "检查报告",
          "installed_version": "换上的新版本", "requirement": "需求定稿", "design": "设计",
          "review": "审查意见", "delivery": "交付汇总", "analysis": "分析", "order": "可派的 Order"}


# 角色名对照术语表：默认 Line 的角色是 implementer、reviewer，讲给人听用中文；别的角色名原样显示。
_ROLE_NAMES = {"implementer": "动手方", "reviewer": "把关方", "intake": "收件方"}


def _role(name: str) -> str:
    return _ROLE_NAMES.get(name, name)


def _kinds(items) -> str:
    items = list(items)
    return "、".join(_KINDS.get(i, i) for i in items) if items else "（无）"


def _library():
    """(库, 问题)：Station 库读不了就给空库并说明。"""
    try:
        return stationlib.default_library(), ""
    except stationlib.StationError as e:
        return {}, f"Station 库读不了：{e}"


def _node_dict(n) -> dict:
    return {"id": n.id, "kind": n.kind, "role": n.role, "needs": list(n.needs), "produces": list(n.produces),
            "brief": n.brief, "op": n.op, "reject_to": n.reject_to, "max_reworks": n.max_reworks,
            "station": n.station, "criteria": list(n.criteria)}


def _str(r, k) -> str:
    return r.get(k) if isinstance(r.get(k), str) else ""


def _strs(r, k) -> list:
    return [x for x in r[k] if isinstance(x, str)] if isinstance(r.get(k), list) else []


def _raw_nodes(obj) -> list:
    """从原始 JSON 里尽量读出节点（定义有问题时用）：按依赖排序，有环或缺依赖的也照排，不崩。"""
    raw = obj.get("nodes") if isinstance(obj, dict) else None
    nodes = []
    for r in raw if isinstance(raw, list) else []:
        if not isinstance(r, dict) or not isinstance(r.get("id"), str):
            continue
        mr = r.get("max_reworks")
        nodes.append({"id": r["id"], "kind": _str(r, "kind"), "role": _str(r, "role"), "needs": _strs(r, "needs"),
                      "produces": _strs(r, "produces"), "brief": _str(r, "brief"), "op": _str(r, "op"),
                      "reject_to": _str(r, "reject_to"),
                      "max_reworks": mr if isinstance(mr, int) and not isinstance(mr, bool) else 0,
                      "station": _str(r, "station"), "criteria": _strs(r, "criteria")})
    ids = {n["id"] for n in nodes}
    ordered, left = definition.order_by_needs(nodes, lambda n: n["id"], lambda n: [d for d in n["needs"] if d in ids])
    return ordered + left  # 有环排不进去的照样列出，不崩


def _roles_for(path):
    """(角色名 -> 技能列表, 问题)。有同名角色文件用它，默认 Line 用 default.roles.json；
    文件读不了或不合格就照实报问题，不当成“没登记”。"""
    f = DEFINITIONS_DIR / "default.roles.json" if path is None else Path(path).with_name(Path(path).stem + ".roles.json")
    if not f.exists():
        return {}, ""
    try:
        return {n: list(r.skills) for n, r in roledef.load(str(f)).items()}, ""
    except Exception as e:
        return {}, f"角色文件 {f.name} 读不了或不合格：{e}"


def _load_file(p: Path, lib: dict) -> dict:
    """读一份定义文件成 Line 的字典（sia lines 和 sia lines check 共用）：问题照实记在 problems 里，不崩。"""
    line = {"key": p.stem, "file": p.name, "name": p.stem, "purpose": "", "nodes": [], "after": [],
            "problems": [], "roles": {}}
    line["roles"], rp = _roles_for(p)
    if rp:
        line["problems"].append(rp)
    try:
        obj = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        line["problems"].append(f"定义文件读不了：{e}")
        return line
    if isinstance(obj, dict):
        line["name"] = _str(obj, "name") or p.stem
        line["purpose"] = _str(obj, "purpose")
    try:
        d = definition.parse(obj, lib)
        line["nodes"], line["after"] = [_node_dict(n) for n in d.nodes], list(d.after)
        line["purpose"] = d.purpose
    except definition.DefinitionError as e:
        line["problems"].append(str(e))
        line["nodes"] = _raw_nodes(obj)
        line["after"] = _strs(obj, "after") if isinstance(obj, dict) else []
    return line


def _load_lines() -> dict:
    """{键: Line 的字典}：default 加上 definitions/*.json（不含 *.roles.json）。"""
    lib, _ = _library()
    lines = {}
    default = {"key": DEFAULT_KEY, "file": DEFAULT_FILE, "name": "默认", "purpose": DEFAULT_PURPOSE,
               "nodes": [], "after": [], "problems": [], "roles": {}}
    default["roles"], rp = _roles_for(None)
    if rp:
        default["problems"].append(rp)
    try:
        from sia import workflow
        d = workflow.DEFAULT_DEFINITION
        # 退回由 workflow._verdict 交回动手方（IMPLEMENTER）执行：目标按角色找，不看节点顺序
        target = next((n.id for n in d.nodes if n.kind == "agent" and n.role == workflow.IMPLEMENTER), None)
        if target is None:
            default["problems"].append("默认 Line 里找不到动手方节点，退回目标无法确定")
        else:
            default["builtin_rework"] = {"to": target, "max": workflow.MAX_RETURNS}
        default.update(name=d.name, nodes=[_node_dict(n) for n in d.nodes], after=list(d.after))
    except Exception as e:  # 默认定义读不出来也不影响别的 Line
        default["problems"].append(f"默认 Line 读不出来：{e}")
    lines[DEFAULT_KEY] = default
    for p in sorted(DEFINITIONS_DIR.glob("*.json")):
        if p.name.endswith(".roles.json"):
            continue
        lines[p.stem] = _load_file(p, lib)
    return lines


def _station_count(line) -> int:
    return len([n for n in line["nodes"] if n["kind"] != "gate"]) + len(line["after"])


def _sentence(text: str) -> str:
    text = text.strip().replace("\n", " ")
    cuts = [text.find(c) for c in "。；" if text.find(c) >= 0]
    return text[:min(cuts)] if cuts else text


def _purpose(line, lib) -> str:
    if line["purpose"]:
        return line["purpose"]
    steps = [n for n in line["nodes"] if n["kind"] != "gate"]
    if not steps:
        return "（没写用途）"

    def text(n):
        return lib[n["station"]].purpose if n["station"] in lib else (n["brief"] or n["id"])
    return f"从“{_sentence(text(steps[0]))}”做到“{_sentence(text(steps[-1]))}”。"


def _users(lines: dict) -> dict:
    used: dict = {}
    for line in lines.values():
        for s in [n["station"] for n in line["nodes"] if n["station"]] + line["after"]:
            if line["key"] not in used.setdefault(s, []):
                used[s].append(line["key"])
    return used


def render_all() -> str:
    lib, lib_problem = _library()
    lines = _load_lines()
    out = [f"现在有 {len(lines)} 条 Line，Station 库里有 {len(lib)} 个 Station。", ""]
    groups, claimed = [], set()
    try:
        for dname, d in domain.all_domains().items():
            entries = []  # (领域里写的键, 内部键)；同一份文件被几个领域引用，就在每个领域下都显示
            for dkey, path in d.lines().items():
                key = DEFAULT_KEY if path is None else path.stem
                if key in lines:
                    entries.append((dkey, key))
                    claimed.add(key)
            groups.append((f"【领域：{dname}】", entries))
    except domain.DomainError as e:
        out.append(f"⚠ 领域读不了：{e}")
    rest = [(k, k) for k in lines if k not in claimed]
    if rest:
        groups.append(("【没有归到任何领域的 Line】", rest))
    for title, entries in groups:
        out.append(title)
        for shown, key in entries:
            line = lines[key]
            out.append(f"\n{shown}（{line['file']}）：{line['name']}\n  用途：{_purpose(line, lib)}\n"
                       f"  一共 {_station_count(line)} 站")
            out.extend(f"  ⚠ 这条 Line 的定义有问题：{pr}" for pr in line["problems"])
        out.append("")
    out.append("\n【Station 库】")
    if lib_problem:
        out.append(f"⚠ {lib_problem}")
    used = _users(lines)
    for name, st in lib.items():
        who = "、".join(used.get(name, [])) or "没有 Line 用它"
        agent = f"有 Agent（角色 {_role(st.role)}）" if st.runner == "agent" else "没有 Agent，只跑程序"
        out.append(f"\n{name}\n  干什么：{st.purpose}\n  {agent}\n  被这些 Line 用到：{who}")
    for s in sorted(s for s in used if s not in lib):
        out.append(f"\n⚠ {s}：{'、'.join(used[s])} 引用了它，但 Station 库里没有这个 Station")
    out.append("\n看某一条 Line 的详细说明：sia lines <名字>")
    return "\n".join(out)


def _find(lines: dict, wanted: str):
    w = wanted.strip()
    if w.endswith(".json"):
        w = w[:-5]
    return next((ln for k, ln in lines.items() if w in (k, ln["name"])), None)


def _ref(line, nid) -> str:
    n = next((n for n in line["nodes"] if n["id"] == nid), None)
    return f"“{n['station'] or nid}”" if n else f"“{nid}”（定义里没有这一站）"


def _station_body(st, who, extra=()) -> list:
    """合格标准分两层显示：通用层（Station 的）和这条 Line 加的（definition.effective_criteria）。"""
    crit = definition.effective_criteria(st, extra)
    generic = [c for c, mine in crit if not mine]
    added = [c for c, mine in crit if mine]
    out = [f"  干什么：{st.purpose}", "  合格标准：" + "；".join(generic)]
    if added:
        out.append("  这条 Line 加的要求：" + "；".join(added))
    return out + [f"  谁来干：{who}", f"  拿到什么：{_kinds(st.inputs)}", f"  交出什么：{_kinds(st.outputs)}"]


def _agent_station(i, n, line, lib, nodes) -> list:
    st = lib.get(n["station"]) if n["station"] else None
    out = [f"\n第 {i} 站：{n['station'] or n['id']}"]
    skills = line["roles"].get(n["role"])
    if skills is None and st is not None and n["role"] == st.role:
        skills = list(st.skills)
    if skills is None:
        who_skills = "（没登记可请求哪些技能）"
    else:
        who_skills = "、".join(skills) or "没有可请求的技能"
    who = f"Agent，角色 {_role(n['role']) if n['role'] else '（没写）'}，可请求的技能：{who_skills}"
    if st is not None:
        out.extend(_station_body(st, who, n.get("criteria", [])))
    else:
        if n["station"]:
            out.append(f"  ⚠ Station 库里没有“{n['station']}”这个 Station，只能按 Line 里写的讲。")
        got = [p for d in n["needs"] if d in nodes for p in nodes[d]["produces"]] if n["needs"] else ["request"]
        out += [f"  干什么：{_sentence(n['brief']) or '（没写）'}",
                "  合格标准：（没写：这一站没有引用 Station 库里的 Station）", f"  谁来干：{who}",
                f"  拿到什么：{_kinds(got)}", f"  交出什么：{_kinds(n['produces'])}"]
    if n["reject_to"]:
        cap = f"最多退 {n['max_reworks']} 次" if n["max_reworks"] else "没写最多退几次"
        out.append(f"  不通过：退回{_ref(line, n['reject_to'])}，{cap}。")
    elif st is not None and st.reviews and line.get("builtin_rework"):
        b = line["builtin_rework"]
        out.append(f"  不通过：退回{_ref(line, b['to'])}（交回动手方修复），最多退 {b['max']} 次，超过就按不通过收尾。")
    elif st is not None and st.reviews:
        out.append("  不通过：这条 Line 没写退回到哪一站，不通过由现有的审查流程处理。")
    else:
        out.append("  不通过：这一站不是审查站，不会退回别的站。")
    return out


def render_one(wanted: str):
    """(文字, 退出码)。"""
    lib, lib_problem = _library()
    lines = _load_lines()
    line = _find(lines, wanted)
    if line is None:
        return f"没有叫“{wanted}”的 Line。现有的 Line：{'、'.join(lines)}。", 2
    return render_line(line, lib, lib_problem), 0


def render_line(line: dict, lib: dict, lib_problem: str = "") -> str:
    """把一条 Line 讲清楚（sia lines <名字> 和 sia lines check 共用）。"""
    out = [f"{line['key']}（{line['file']}）：{line['name']}", f"用途：{_purpose(line, lib)}",
           f"一共 {_station_count(line)} 站，按下面的顺序做。"]
    if lib_problem:
        out.append(f"⚠ {lib_problem}")
    out.extend(f"⚠ 这条 Line 的定义有问题：{pr}" for pr in line["problems"])
    nodes = {n["id"]: n for n in line["nodes"]}
    i = 0
    for n in line["nodes"]:
        if n["kind"] == "gate":
            out.append(f"\n（过渡）{n['id']}：内核自动把成果交出去审查，不算一站，没有 Agent。")
            continue
        i += 1
        out.extend(_agent_station(i, n, line, lib, nodes))
    items = [(n["id"], n["needs"], n["station"], n["kind"]) for n in line["nodes"]]
    for s, _, bad in definition.after_flow(items, line["after"], lib):  # 和 definition.parse 共用的进出核对
        i += 1
        st = lib.get(s)
        out.append(f"\n第 {i} 站：{s}")
        if st is None:
            out.append("  ⚠ Station 库里没有这个 Station，没法说明。")
            continue
        out.extend(_station_body(st, "没有 Agent，只跑程序（由内核做）"))
        if bad:
            out.append(f"  ⚠ 进出对不上：需要「{_kinds(bad)}」，但前一站没有交出。")
        out.append("  不通过：不能退回，不通过这次就停下。")
    return "\n".join(out)
