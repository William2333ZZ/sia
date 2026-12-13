"""SIA 自己的命令的入口（约定见 docs/adr/0015-own-commands-run-in-the-sandbox-with-query-data.md）。

用户敲 `sia <内核不认识的词> ...` 时，内核在沙箱里运行这个模块，从标准输入给一段 JSON：
{"protocol": 1, "argv": ["<命令名>", "<参数>", ...], "data": {"versions": [...]}}。
data 是内核经只读查询接口取的数据（字段见 ADR）；SIA 的命令只能用它，碰不到内核存储。
写到标准输出的内容原样给用户看；退出码原样作为 `sia` 的退出码。

加一条命令：写一个函数 (args, data) -> 退出码，用 @command("名字") 登记进 COMMANDS，再在 sia/tests/ 里加它的检查。
"""

import json
import re
import sys
from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from sia import change_note

COMMANDS = {}


def command(name):
    def register(function):
        COMMANDS[name] = function
        return function
    return register


def _when(text):
    """换成本机时区；没带时区的按原样；只有日期的只写日期。"""
    try:
        t = datetime.fromisoformat(text)
        if t.tzinfo is not None and len(text) > 10:
            t = t.astimezone()
    except (ValueError, OverflowError, OSError):
        return "时间不详"
    if len(text) <= 10:
        return f"{t.year}年{t.month}月{t.day}日"
    return f"{t.year}年{t.month}月{t.day}日 {t.hour:02d}:{t.minute:02d}"


def _money(text):
    try:
        amount = Decimal(text)
    except InvalidOperation:
        return "花费不详"
    if not amount.is_finite() or amount < 0:
        return "花费不详"
    if amount == 0:
        return "没花钱"
    if amount < Decimal("0.01"):
        return "花了不到 0.01 美元"
    try:
        return f"花了 {amount.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)} 美元"
    except InvalidOperation:
        return "花费不详"


def _version_number(n):
    """版本号只认整数（含纯数字字符串）；其他一律是 None。"""
    if isinstance(n, bool):
        return None
    if isinstance(n, int):
        return n
    if isinstance(n, str) and n.strip().isascii() and n.strip().isdigit():
        try:
            return int(n.strip())
        except ValueError:
            return None
    return None


def _read_data(data):
    """整理命令共用的版本数据，保留无法列出的条目数。"""
    if not isinstance(data, dict):
        return {"versions": [], "bad_version_count": None}
    raw_versions = data.get("versions")
    if raw_versions is None:
        raw_versions = []
    if not isinstance(raw_versions, list):
        return {**data, "versions": [], "bad_version_count": None}

    versions = []
    for raw in raw_versions:
        if not isinstance(raw, dict):
            continue
        installed_at = raw.get("installed_at")
        summary = raw.get("summary")
        cost = raw.get("cost_usd")
        versions.append({**raw,
                         "version": _version_number(raw.get("version")),
                         "current": raw.get("current") is True,
                         "installed_at": installed_at if isinstance(installed_at, str) else "",
                         "summary": summary if isinstance(summary, str) else "",
                         "cost_usd": "" if cost is None else str(cost)})
    return {**data, "versions": versions, "bad_version_count": len(raw_versions) - len(versions)}


def _version_name(v):
    """“第 N 版”；版本号不是整数时说读不到，不把 None、英文之类带到界面上。"""
    n = v["version"]
    return "版本号暂时读不到的一版" if n is None else f"第 {n} 版"


def _newest_first(versions):
    """按换上的时间从新到旧排；时间读不到的按版本号，再读不到的排最后。"""
    def key(v):
        try:
            stamp = datetime.fromisoformat(v["installed_at"]).timestamp()
        except (ValueError, OverflowError, OSError):
            stamp = float("-inf")
        n = v["version"]
        number = n if n is not None else float("-inf")
        return (stamp, number)
    return sorted(versions, key=key, reverse=True)


_TABLE_SEP = re.compile(r"^\s*\|?\s*:?-+:?\s*(\|\s*:?-+:?\s*)+\|?\s*$")
_WHAT = re.compile(r"^(?:改了什么|What changed)\s*(?:[：:]\s*(.*))?$", re.I)  # #828：英文的变更说明同样认
_WHAT_HEADING = change_note.WHAT_HEADING  # 标题规则只在 change_note 写一处


_COMMENT = re.compile(r"<!--.*?-->", re.S)
_TICKET_REF = re.compile(r"^任务单\s*#?\d+\s*[：:，,]\s*")  # 只去行首“任务单 #N：”前缀，句中的保留


def _clean(raw):
    line = re.sub(r"^\s*(#+|[-*>]+|\d+[.、])\s*", "", raw)
    line = re.sub(r"^\[[ xX]\]\s*", "", line)  # 复选框
    line = re.sub(r"!?\[([^\]]*)\]\((?:[^()]|\([^()]*\))*\)", r"\1", line)  # 链接、图片只留文字（网址允许一层括号）
    line = _TICKET_REF.sub("", line.strip())
    return re.sub(r" {2,}", " ", line.replace("*", "").replace("`", "")).strip()


def _is_table(raw):
    """只有行首是“|”的行、或表格分隔行才算表格；正文里出现的“|”照常。"""
    return raw.lstrip().startswith("|") or bool(_TABLE_SEP.match(raw))


def _one_line(text, limit=60):
    """从变更说明（常是 Markdown）里取出一句大白话。

    优先级：“改了什么”小节（标题行写了“改了什么：xxx”取 xxx，否则取小节第一行正文，
    小节下没正文就退回第一行正文）> 别处行首写的“改了什么：xxx” > 第一行正文 > 第一个标题。
    """
    items = []  # (是不是标题, 清理后的文字)
    lines = _COMMENT.sub("", text).replace("<!--", "").splitlines()
    for i, raw in enumerate(lines):
        if _is_table(raw):
            continue
        if "|" in raw and i + 1 < len(lines) and _TABLE_SEP.match(lines[i + 1]):
            continue  # 表头不以“|”开头的表格：跳过分隔行上面的表头
        line = _clean(raw)
        if line:
            items.append((raw.lstrip().startswith("#"), line))
    body = next((t for h, t in items if not h), None)
    heading = next((t for h, t in items if h), None)
    chosen = None
    for i, (is_heading, line) in enumerate(items):
        m = _WHAT_HEADING.match(line) if is_heading else None
        if not m:
            continue
        if m.group(1):
            chosen = m.group(1).strip()
        else:
            for h, t in items[i + 1:]:
                if h:
                    break
                chosen = t
                break
            if chosen is None:
                chosen = body
        break
    if chosen is None:
        for h, t in items:
            m = _WHAT.match(t) if not h else None
            if m and m.group(1):
                chosen = m.group(1).strip()
                break
    line = chosen or body or heading or ""
    line = re.sub(r"^任务单\s*#?\d+\s*[：:]\s*", "", line)
    sentence = re.match(r".*?[。！？!?]|.+", line).group(0).strip() if line else ""
    if len(sentence) > limit:
        sentence = sentence[:limit] + "……"
    return sentence or "（没有写改了什么）"


def _version_warning(bad_count):
    if bad_count is None:
        return "SIA 的版本列表格式不对，没法列出来。"
    if bad_count:
        return f"有 {bad_count} 条版本信息格式不对，没法列出来。"
    return ""


@command("versions")
def list_versions(args, data):
    """用大白话列出所有版本，标出正在运行的那一版。"""
    versions = data["versions"]
    bad_count = data["bad_version_count"]
    if bad_count is None:
        print(_version_warning(bad_count))
        return 0
    total = len(versions) + bad_count
    if not total:
        print("SIA 还没有任何版本。")
        return 0
    print(f"SIA 一共有 {total} 个版本{'：' if versions else '。'}")
    if bad_count:
        print(_version_warning(bad_count))
    flagged = [v for v in versions if v["current"]]
    running = flagged[-1] if flagged else None
    for v in versions:
        mark = "（现在正在运行的就是这一版）" if v is running else ""
        print(f"\n{_version_name(v)}{mark}\n"
              f"  换上的时间：{_when(v['installed_at'])}\n"
              f"  这一版改了什么：{_one_line(v['summary'])}\n"
              f"  这一版{_money(v['cost_usd'])}")
    if running is None and not bad_count:
        print("\n目前没有正在运行的版本。")
    return 0


@command("board")
def show_board(args, data):
    """输出看板页面（HTML）。内核还没开放进展数据，先用示例数据，做完的里并入真实版本。"""
    from sia.ui import board
    shown = board.sample_board()
    shown["version_warning"] = _version_warning(data["bad_version_count"])
    shown["done"] = [{"name": _version_name(v), "summary": _one_line(v["summary"])}
                     for v in _newest_first(data["versions"])] + shown["done"]
    print(board.render(shown))
    return 0


@command("lines")
def show_lines(args, data):
    """用大白话讲现有的 Line 和 Station：不带名字列全部，带名字讲清一条 Line。只读。"""
    from sia import linedesign, lines
    if not args:
        print(lines.render_all())
        return 0
    if args[0] in ("check", "new"):  # 子命令；Line 真叫这个名字时用 sia lines <名字>.json 也能讲
        if len(args) != 2:
            print("用法：sia lines check <定义文件>　或　sia lines new <名字>")
            return 2
        text, code = (linedesign.check_named(args[1], data) if args[0] == "check"
                      else linedesign.new_for_kernel(args[1], data))
        print(text)
        return code
    text, code = lines.render_one(" ".join(args))
    print(text)
    return code


@command("bootstrap-check")
def bootstrap_check(args, data):
    """对着自举验收清单查能自动查的条件（满足/不满足/查不了）。只读。"""
    from sia import bootstrap_check as check
    return check.cli(args, data)


def main(message):
    """按 argv 的第一个词找命令并运行它，返回退出码。"""
    if not isinstance(message, dict):
        message = {}
    argv = message.get("argv")
    argv = [str(a) for a in argv] if isinstance(argv, list) and argv else [""]
    name, args = argv[0], argv[1:]
    run = COMMANDS.get(name)
    if run is None:
        have = "、".join(sorted(COMMANDS)) or "还没有"
        print(f"没有“{name}”这个命令。\n"
              f"SIA 自己的命令：{have}。内核自带的命令见 `sia --help`。")
        return 2
    return run(args, _read_data(message.get("data")))


if __name__ == "__main__":
    try:
        message = json.load(sys.stdin)
    except ValueError:
        print("内核给的数据读不出来。")
        sys.exit(2)
    sys.exit(main(message))
