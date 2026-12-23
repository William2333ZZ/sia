"""`sia lines check` 和 `sia lines new`：给 Line designer 的工具（工作项 #204）。属于 SIA 可改部分。

check：读一份还没放进 sia/definitions/ 的定义（及同目录的同名角色文件），把问题一条条用大白话列出来——
哪一站、什么问题、怎么改；能用就照 `sia lines <名字>` 的样子讲一遍。只读 Station 库和定义格式。
校验规则只在 definition.collect 里写一份（认哪些键、每条规则、位置和改法都在那里），这里只把它收齐的问题改写成大白话；
所以“报能用”一定等于 parse 能读。

new：在当前目录生成一份起步定义，引用库里现有的站，能直接通过 check。
"""

from __future__ import annotations

import json
from pathlib import Path

from sia import definition, domain, lines, station as stationlib

def _library():
    try:
        return stationlib.default_library(), ""
    except stationlib.StationError as e:
        return {}, f"Station 库读不了：{e}"

def _label(order: list, nid: str, raw: dict) -> str:
    """“第 N 站（节点 id，Station 名）”：N 按依赖顺序数，闸门不算站。"""
    steps = [n for n in order if n["kind"] != "gate"]
    pos = next((i for i, n in enumerate(steps, 1) if n["id"] == nid), None)
    st = f"，Station {raw['station']}" if raw.get("station") else ""
    head = f"第 {pos} 站" if pos else "闸门"
    return f"{head}（{nid}{st}）"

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

def _registry_notice(p: Path, definitions_dir: Path | None = None, domains=None) -> list:
    """放在 sia/definitions/ 里的 Line 没在某个 sia/domains/*.json 登记：只是 sia lines 按领域看不到它，
    定义本身没问题（--definition 照样能跑），所以只是提示，不算问题。返回提示文字列表。
    definitions_dir、domains（Domain 列表）可传入，测试用临时目录。"""
    ddir = domain.DEFINITIONS_DIR if definitions_dir is None else definitions_dir
    try:
        if p.resolve().parent != Path(ddir).resolve() or p.name.endswith(".roles.json"):
            return []
        doms = domain.all_domains().values() if domains is None else domains
        registered = {q.name for d in doms for q in d.lines().values() if q is not None}
    except domain.DomainError as e:
        return [f"没法确认领域登记：领域文件读不了（{e}）。先改好 sia/domains/ 里的领域文件。"]
    if p.name in registered:
        return []
    return [f"{p.name} 还没有在任何领域里登记，所以 sia lines 按领域看不到它（用 --definition 照样能跑，定义本身没问题）。"
            f"想让它出现在 sia lines 里：在 sia/domains/<领域>.json 的 lines 里加上 \"{p.stem}\": \"{p.name}\"。"]

def _parse_problem(obj, e: definition.DefinitionError) -> tuple:
    """parse 的拒绝：带了位置和改法的照着报，没带的原话当一条报。"""
    fix = e.fix or "照这句话改；还不清楚就看 docs/line-designer.md"
    if e.where:
        return (e.where, str(e), fix)
    if e.node:
        return (_node_label(obj, e.node), str(e), fix)
    return ("整份定义", str(e), fix)

CHECK_USAGE = "用法：sia lines check <定义文件>（直接写出这个文件的路径，文件要真的存在；内核会把它读好交给命令）"
NOT_CHECKED = "提示：同目录的 .roles.json 角色文件和领域登记这两样在这里读不到，没有检查；定义本身的问题已经查过。"

def check_named(word: str, data) -> tuple:
    """真实入口下的 check：内容只认内核放在 data.files[用户敲的那个词] 里的；不按路径自己读文件。"""
    files = data.get("files") if isinstance(data, dict) else None
    entry = files.get(word) if isinstance(files, dict) else None
    text = entry.get("text") if isinstance(entry, dict) else None
    if not isinstance(text, str):
        reason = entry.get("error") if isinstance(entry, dict) else None
        why = f"（{reason}）" if isinstance(reason, str) and reason else "（内核没有送来这个文件：它不存在，或不在你敲命令的目录下）"
        return f"读不了定义文件：{word}{why}。\n{CHECK_USAGE}", 2
    return _check(Path(word), text, side=False)

def check(path: str):
    """(文字, 退出码)：0 能用，1 有问题，2 读不到文件。直接按路径读（不经内核时用，如测试）。"""
    p = Path(path)
    if not p.is_file():
        return f"找不到定义文件：{path}。{CHECK_USAGE}", 2
    try:
        text = p.read_text(encoding="utf-8")
    except (OSError, ValueError) as e:
        return f"读不了定义文件：{path}（{e}）。\n{CHECK_USAGE}", 2
    return _check(p, text, side=True)

def _check(p: Path, text: str, side: bool):
    """side：能不能读文件系统旁路（同目录角色文件、领域登记）；不能时不查并如实说。"""
    lib, lib_problem = _library()
    if lib_problem:
        return f"⚠ {lib_problem}，没法检查。", 1
    try:
        obj = json.loads(text)
    except ValueError as e:
        return (f"{p.name} 现在不能用，有 1 个问题：\n\n1. 整份定义：文件不是合法的 JSON（{e}）\n"
                "   怎么改：看错误里的行、列，常见是漏了逗号、引号或括号。"
                + ("" if side else "\n\n" + NOT_CHECKED)), 1
    # 校验规则只在 definition.collect 里写一份；这里只把它的结果改写成“哪一站、什么问题、怎么改”
    errs, defn = definition.collect(obj, lib, executable=True)
    probs = [_parse_problem(obj, e) for e in errs]
    if side and not errs and defn is not None:  # 运行时入口还会查的角色文件
        try:
            definition.check_roles_wired(defn, str(p))
        except definition.DefinitionError as e:
            w, what, fix = _parse_problem(obj, e)
            if e.nodes:  # 指到真正有问题的站（definition.check_roles_wired 给出）
                w += "（" + "；".join(_node_label(obj, n) for n in e.nodes) + "）"
            probs.append((w, what, fix))
    if probs:
        out = [f"{p.name} 现在不能用，有 {len(probs)} 个问题：", ""]
        for i, (where, what, fix) in enumerate(probs, 1):
            out.append(f"{i}. {where}：{what}。\n   怎么改：{fix}")
        if not side:
            out += ["", NOT_CHECKED]
        return "\n".join(out), 1
    line = lines._load_file(p, lib, text=text, with_roles=side)
    out = f"{p.name} 能用。下面是它的样子（和 sia lines 讲现有 Line 的写法一样）：\n\n{lines.render_line(line, lib)}"
    notes = _registry_notice(p) if side else []
    if notes:
        out += "\n\n提示（不影响能用）：\n" + "\n".join(f"- {n}" for n in notes)
    if not side:
        out += "\n\n" + NOT_CHECKED
    return out, 0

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
    """(文字, 退出码)：在 cwd 里生成 <名字>.json；已有同名文件不覆盖。直接写目录（不经内核时用，如测试）。"""
    return _new(name, cwd, kernel=False)

def new_for_kernel(name: str, data) -> tuple:
    """真实入口下的 new：把文件写进 data.output_dir，由内核搬到用户当前目录；没有 output_dir 就如实报错。"""
    out = data.get("output_dir") if isinstance(data, dict) else None
    if not isinstance(out, str) or not out:
        return ("没法生成文件：内核没有给出可写的 output_dir，所以没有写任何文件。"
                "请确认是经 sia 入口运行，并且内核版本支持把文件交给用户（ADR-0015）。"), 1
    return _new(name, out, kernel=True)

def _new(name: str, cwd: str, kernel: bool) -> tuple:
    name = name.strip()
    if (not name or name in (".", "..") or any(c in name for c in '/\\:') or name.endswith((".json", ".roles"))
            or name.startswith(".")):
        return ("名字不合适：不能为空，不能带路径符号，不能以 .json、.roles 结尾。"
                "例：sia lines new my-line"), 2
    target = Path(cwd) / f"{name}.json"
    if target.exists():
        return f"{target.name} 已经存在，没有覆盖它。换个名字，或先把旧文件挪走。", 1
    try:
        target.write_text(json.dumps(starter(name), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    except OSError as e:
        return f"没法生成 {target.name}：写文件失败（{e}）。", 1
    head = (f"起步 Line {target.name}（两站加内核检查）已交给内核；写没写到你的当前目录，以下面“（内核）”那一行为准。"
            if kernel else f"已生成 {target.name}（两站加内核检查的起步 Line）。")
    return (f"{head}\n下一步：\n"
            f"  1. 打开它，照里面的“说明”改；\n  2. sia lines check {target.name} 检查；\n"
            "  3. 怎样设计看 docs/line-designer.md。"), 0
