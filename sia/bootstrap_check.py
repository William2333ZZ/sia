"""sia bootstrap-check：对着 docs/bootstrap-acceptance.md 自动查能查的条件。

状态三种：满足 / 不满足 / 查不了（写明缺什么）。
检查表 CHECKS 是“编号 → 检查函数”；清单里有而表里没有的编号一律“查不了”，绝不默认满足。
只为仓库内能证实的条件写检查函数；需要内核记录的条件不写，保持“查不了”。
退出码：全部满足 0，否则 1，读不了清单 2。命令登记在 sia/commands.py（调用这里的 cli）。
"""

import json
import posixpath
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DOC = ROOT / "docs" / "bootstrap-acceptance.md"

OK, FAIL, UNKNOWN = "满足", "不满足", "查不了"
ITEM = re.compile(r"^- \*\*(B(\d+)\.(\d+)) (.*?)\*\*", re.MULTILINE)

CHECKS = {}


def check(cond_id):
    def register(function):
        CHECKS[cond_id] = function
        return function
    return register


NAMEABLE = ("docs/agents/decision-policy.md", "docs/agents/picking-work.md")  # 现场里没有、靠点名送入的文件
EXTRA = {}  # 用户点名（--file=）并由内核送入的文件：相对路径 → 文字；优先于现场里的副本


def _read(root, rel):
    if rel in EXTRA:
        return EXTRA[rel]
    try:
        return (Path(root) / rel).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None


def _verdict(root, needs, ok_note):
    """needs: [(相对路径, 要出现的文字或 None)]；缺哪样就说哪样，全在才满足。"""
    for rel, token in needs:
        text = _read(root, rel)
        if text is None:
            return UNKNOWN, f"现场里没有 {rel}（要查这条，请加 --file={rel} 一并点名）"
        if token is not None and token not in text:
            return FAIL, f"{rel} 里没有 {token}"
    return OK, ok_note


@check("B1.1")
def _b1_1(root):
    return _verdict(root, [("sia/workflow.py", "MAX_IDLE_TURNS"),
                           ("sia/tests/test_workflow.py", "def test")], "常量与测试文件都在")


@check("B1.2")
def _b1_2(root):
    return _verdict(root, [("sia/workflow.py", "MAX_SKILL_REQUESTS"),
                           ("sia/workflow.py", "_skill_streak"),
                           ("sia/tests/test_wrapup_gates.py", "def test")], "常量、判断与测试文件都在")


@check("B2.1")
def _b2_1(root):
    return _verdict(root, [("docs/agents/decision-policy.md", None),
                           ("sia/tests/test_decision_policy.py", "def test"),
                           ("sia/tests/test_decision_cases_full.py", "def test")], "规则文件与测试文件都在")


@check("B2.7")
def _b2_7(root):
    bench = Path(root) / "sia" / "tests" / "triage_bench"
    if not bench.is_dir() or not any(bench.iterdir()):
        return FAIL, "sia/tests/triage_bench/ 不存在或是空的"
    research = Path(root) / "docs" / "research"
    if not (Path(root) / "docs").is_dir() and not (Path(root) / ".git").exists():
        # 现场里只有 sia/（没有 docs/ 也没有 .git）；完整仓库里 docs/research/ 被删则是“不满足”
        return UNKNOWN, "读不到 docs/（命令现场里只有 sia/，报告也不能点名送入；请在完整仓库里查）"
    if not research.is_dir():
        return FAIL, "docs/research/ 不存在"
    reports = sorted(research.glob("triage-bench-*.md"))
    if not reports:
        return FAIL, "docs/research/ 下没有 triage-bench-*.md"
    for report in reports:
        try:
            if "一致率" in report.read_text(encoding="utf-8"):
                return OK, "基准目录与基准报告都在，报告写明一致率"
        except (OSError, UnicodeDecodeError):
            continue
    return FAIL, "docs/research/triage-bench-*.md 里没有 一致率"


@check("B3.1")
def _b3_1(root):
    return _verdict(root, [("docs/agents/picking-work.md", None),
                           ("sia/tests/test_goal_doc.py", "def test")], "规矩文件与测试文件都在")


@check("B3.2")
def _b3_2(root):
    return _verdict(root, [("sia/order.py", "def judge"),
                           ("sia/tests/test_order.py", "def test")], "judge 与测试文件都在")


def parse(text):
    """未作废的条件：[(编号, 标题)]；标题里有“作废”的跳过。"""
    return [(m.group(1), m.group(4)) for m in ITEM.finditer(text) if "作废" not in m.group(4)]


NOW = re.compile(r"现在：(满足|不满足|查不了|作废)")


def recorded_now(text):
    """清单里每个条件的“现在”：{编号: 状态词}；只在没有检查函数时提示，不当作检查结果。"""
    found = {}
    for line in text.splitlines():
        m = ITEM.match(line)
        n = NOW.search(line) if m else None
        if n:
            found[m.group(1)] = n.group(1)
    return found


def evaluate(items, root=ROOT, checks=None, recorded=None):
    checks = CHECKS if checks is None else checks
    results = []
    for cond_id, title in items:
        function = checks.get(cond_id)
        if function is None:
            status, note = UNKNOWN, "还没有自动检查"
            if recorded and recorded.get(cond_id) in (OK, FAIL):
                note += f"；清单记录的“现在”是：{recorded[cond_id]}（清单记录，非自动检查）"
        else:
            try:
                status, note = function(root)
            except Exception as error:  # 检查自己出错不能当满足
                status, note = UNKNOWN, f"检查出错：{type(error).__name__}"
        results.append({"id": cond_id, "title": title, "status": status, "note": note})
    return results


def summarize(results):
    steps = {}
    for r in results:
        step = steps.setdefault(r["id"].split(".")[0], {OK: 0, FAIL: 0, UNKNOWN: 0})
        step[r["status"]] += 1
    return steps


def run(doc=DOC, root=ROOT, as_json=False, checks=None):
    """从文件读清单（测试和仓库里直接用）。返回 (输出文字, 退出码)。"""
    try:
        text = Path(doc).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return f"读不了验收清单：{doc}", 2
    return run_text(text, doc, root, as_json, checks)


def run_text(text, name, root=ROOT, as_json=False, checks=None, extra=None):
    items = parse(text)
    if not items:
        return f"验收清单里没有读到任何条件：{name}", 2
    EXTRA.clear()
    EXTRA.update(extra or {})
    try:
        results = evaluate(items, root, checks, recorded_now(text))
    finally:
        EXTRA.clear()
    steps = summarize(results)
    code = 0 if all(r["status"] == OK for r in results) else 1
    if as_json:
        out = {"conditions": results,
               "steps": {k: {"满足": v[OK], "不满足": v[FAIL], "查不了": v[UNKNOWN],
                             "共": sum(v.values())} for k, v in steps.items()},
               "all_ok": code == 0}
        return json.dumps(out, ensure_ascii=False, indent=2), code
    lines = [f"{r['id']}：{r['status']}——{r['note']}" for r in results]
    lines.append("")
    for k, v in steps.items():
        lines.append(f"{k}：{sum(v.values())} 个条件，满足 {v[OK]}，不满足 {v[FAIL]}，查不了 {v[UNKNOWN]}")
    return "\n".join(lines), code


USAGE = "用法：sia bootstrap-check [--json] [--file=<其他要查的文件路径>]… <验收清单路径>（例如 docs/bootstrap-acceptance.md）"


def cli(args, data=None):
    """命令行为。清单内容只认内核放在 data.files 里的（用户点名的那份）；返回退出码。"""
    as_json = "--json" in args
    named = [a[len("--file="):] for a in args if a.startswith("--file=")]
    rest = [a for a in args if a != "--json" and not a.startswith("--file=")]
    if len(rest) != 1:
        print(USAGE)
        return 2
    files = data.get("files") if isinstance(data, dict) else None
    entry = files.get(rest[0]) if isinstance(files, dict) else None
    text = entry.get("text") if isinstance(entry, dict) else None
    if not isinstance(text, str):
        reason = entry.get("error") if isinstance(entry, dict) else None
        print(f"读不了验收清单：{rest[0]}" + (f"（{reason}）" if isinstance(reason, str) else "（没有找到这个文件）"))
        print(USAGE)
        return 2
    # 现场里只有 sia/；用户点名的其他文件（--file=）也经 data.files 送入。
    # 键的规则（ADR-0015 补充）：键可能是整个词（--file=路径）或其中的路径，两种都认。
    # 点名的路径一律规范成仓库相对路径：用内核给的绝对路径（没有就按 cwd 算）去对 NAMEABLE；
    # 读不了、或哪条检查都不读的点名直接报错并写明正确写法。
    cwd = data.get("cwd") if isinstance(data, dict) else None
    extra = {}
    for rel in named:
        item = files.get("--file=" + rel)
        if not isinstance(item, dict):
            item = files.get(rel)
        body = item.get("text") if isinstance(item, dict) else None
        if not isinstance(body, str):
            print(f"读不了点名的文件：{rel}")
            print(USAGE)
            return 2
        absolute = item.get("path")
        if not isinstance(absolute, str):
            absolute = rel if posixpath.isabs(rel) or not isinstance(cwd, str) else posixpath.join(cwd, rel)
        absolute = posixpath.normpath(absolute)
        target = next((n for n in NAMEABLE if absolute == n or absolute.endswith("/" + n)), None)
        if target is None:
            print(f"点名的文件 {rel} 没有哪条检查会读它。能点名的写法：" + "、".join("--file=" + n for n in NAMEABLE))
            print(USAGE)
            return 2
        extra[target] = body
    out, code = run_text(text, rest[0], as_json=as_json, extra=extra)
    print(out)
    return code
