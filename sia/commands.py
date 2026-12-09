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
    except (TypeError, ValueError, OverflowError, OSError):
        return "时间不详"
    if len(text) <= 10:
        return f"{t.year}年{t.month}月{t.day}日"
    return f"{t.year}年{t.month}月{t.day}日 {t.hour:02d}:{t.minute:02d}"


def _money(text):
    try:
        amount = Decimal(str(text))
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


def _version_number(v):
    """版本号只认整数（含纯数字字符串）；其他一律是 None。"""
    n = v.get("version")
    if isinstance(n, bool):
        return None
    if isinstance(n, int):
        return n
    if isinstance(n, str) and n.strip().isascii() and n.strip().isdigit():
        return int(n.strip())
    return None


def _version_name(v):
    """“第 N 版”；版本号不是整数时说读不到，不把 None、英文之类带到界面上。"""
    n = _version_number(v)
    return "版本号暂时读不到的一版" if n is None else f"第 {n} 版"


def _newest_first(versions):
    """按换上的时间从新到旧排；时间读不到的按版本号，再读不到的排最后。"""
    def key(v):
        try:
            stamp = datetime.fromisoformat(v.get("installed_at")).timestamp()
        except (TypeError, ValueError, OverflowError, OSError):
            stamp = float("-inf")
        n = _version_number(v)
        number = n if n is not None else float("-inf")
        return (stamp, number)
    return sorted(versions, key=key, reverse=True)


_TABLE_SEP = re.compile(r"^\s*\|?\s*:?-+:?\s*(\|\s*:?-+:?\s*)+\|?\s*$")
_WHAT = re.compile(r"^改了什么\s*(?:[：:]\s*(.*))?$")


def _clean(raw):
    return re.sub(r"^\s*(#+|[-*>]+|\d+[.、])\s*", "", raw).replace("*", "").replace("`", "").strip()


def _is_table(raw):
    """只有行首是“|”的行、或表格分隔行才算表格；正文里出现的“|”照常。"""
    return raw.lstrip().startswith("|") or bool(_TABLE_SEP.match(raw))


def _one_line(text, limit=60):
    """从变更说明（常是 Markdown）里取出一句大白话。

    优先级：“改了什么”小节（标题行写了“改了什么：xxx”取 xxx，否则取小节第一行正文，
    小节下没正文就退回第一行正文）> 别处行首写的“改了什么：xxx” > 第一行正文 > 第一个标题。
    """
    text = text if isinstance(text, str) else ("" if text is None else str(text))
    items = []  # (是不是标题, 清理后的文字)
    for raw in text.splitlines():
        if _is_table(raw):
            continue
        line = _clean(raw)
        if line:
            items.append((raw.lstrip().startswith("#"), line))
    body = next((t for h, t in items if not h), None)
    heading = next((t for h, t in items if h), None)
    chosen = None
    for i, (is_heading, line) in enumerate(items):
        m = _WHAT.match(line) if is_heading else None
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
        break
    if chosen is None and any(h and _WHAT.match(t) for h, t in items):
        chosen = body  # 有“改了什么”小节但下面没正文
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


@command("versions")
def list_versions(args, data):
    """用大白话列出所有版本，标出正在运行的那一版。"""
    versions = data.get("versions")
    versions = [v for v in versions if isinstance(v, dict)] if isinstance(versions, list) else []
    if not versions:
        print("SIA 还没有任何版本。")
        return 0
    print(f"SIA 一共有 {len(versions)} 个版本：")
    flagged = [v for v in versions if v.get("current")]
    running = flagged[-1] if flagged else None
    for v in versions:
        mark = "（现在正在运行的就是这一版）" if v is running else ""
        print(f"\n{_version_name(v)}{mark}\n"
              f"  换上的时间：{_when(v.get('installed_at'))}\n"
              f"  这一版改了什么：{_one_line(v.get('summary'))}\n"
              f"  这一版{_money(v.get('cost_usd'))}")
    if running is None:
        print("\n目前没有正在运行的版本。")
    return 0


@command("board")
def show_board(args, data):
    """输出看板页面（HTML）。内核还没开放进展数据，先用示例数据，做完的里并入真实版本。"""
    from sia.ui import board
    shown = board.sample_board()
    versions = data.get("versions")
    versions = [v for v in versions if isinstance(v, dict)] if isinstance(versions, list) else []
    shown["done"] = [{"name": _version_name(v), "summary": _one_line(v.get("summary"))}
                     for v in _newest_first(versions)] + shown["done"]
    print(board.render(shown))
    return 0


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
    data = message.get("data")
    return run(args, data if isinstance(data, dict) else {})


if __name__ == "__main__":
    sys.exit(main(json.load(sys.stdin)))
