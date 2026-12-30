"""变更说明的固定格式（工作项 #49）。属于 SIA 可改部分；内核只要求变更说明存在。

SIA 自己的变更说明固定四节：改了什么 / 跑了什么 / 没跑什么 / 退回几次（默认 Line 用英文节名）。
项目交付说明固定四节：What changed / What ran / How to try it / What was not done。
目的：把“没报错”和“测过了”分开，并给以后按工作项汇总的指标命令提供数据。
不写花费（用量按订阅额度看，不报美元；项目的 change note 允许写价格）。
"""

import re

from sia import target
from sia.han import IDEOGRAPH_RANGES as _HAN

# 收尾材料的节名和模板属于“对象说明”（sia/target.py）：这里的常量是 SIA 自己那一份；
# 外部项目的 change note 用同一套解析和检查，只是把对象说明里的 note 传进来。
# 项目旧的交付说明（做了什么 / 怎么试 / 没做什么）用 note.legacy 识别，仍算合格。
SIA_NOTE = target.SIA["note"]
SECTIONS = tuple(SIA_NOTE["sections"])
TEMPLATE = SIA_NOTE["template"]

_HEAD = re.compile(r"^#{1,6}\s*(\S.*?)\s*$")
# “改了什么”标题的唯一规则：parse 用它认标题。
# 认“改了什么”“改了什么（…）”“改了什么？”“改了什么：xxx”等；group(1) 是标题行里“：”后的正文。
# #828：英文写法“What changed”同样认（大小写不分）；group(1) 仍是标题行里“：”后的正文。
WHAT_HEADING = re.compile(r"^(?:改了什么|What changed)\s*(?:（[^）]*）|\([^)]*\))?\s*(?:[？?]|[：:]\s*(.*))?$", re.I)
WHAT = "改了什么"


def _names(sections, aliases) -> dict:
    """标题写法 -> 小节名：小节名本身、它的别名（#828：改成英文后仍认原来的中文节名），英文不分大小写。"""
    known = {s.casefold(): s for s in sections}
    known.update({a.casefold(): s for a, s in (aliases or {}).items() if s in sections})
    return known


def _heading_names(text):
    """标题行里写出的节名（冒号前那段）和整段标题，已折叠大小写，用来认旧写法。"""
    out = set()
    for line in str(text).splitlines():
        m = _HEAD.match(line)
        if not m:
            continue
        title = m.group(1)
        name = re.split(r"[:：]", title, maxsplit=1)[0]
        out.add(title.strip().casefold())
        out.add(name.strip().casefold())
    return out


def parse(text, sections=SECTIONS, aliases=None):
    """按小节标题切开，返回 {小节名: 正文}（只认固定小节；默认是 SIA 变更说明的四节）。
    aliases：别的标题写法 -> 小节名；用别名写的标题按它对应的小节算。"""
    out, cur = {}, None
    known = _names(sections, aliases)
    for line in str(text).splitlines():
        m = _HEAD.match(line)
        if m:
            title, rest = m.group(1), ""
            w = WHAT_HEADING.match(title) if WHAT.casefold() in known else None
            if w:
                title, rest = WHAT, (w.group(1) or "").strip()
            name, _, tail = re.split(r"([:：])", title, maxsplit=1) if re.search(r"[:：]", title) else (title, "", "")
            if title.casefold() not in known and name.strip().casefold() in known:
                title, rest = name.strip(), tail.strip()
            cur = known.get(title.casefold())
            if cur:
                out.setdefault(cur, [])
                if rest:
                    out[cur].append(rest)
            continue
        if cur:
            out[cur].append(line)
    return {k: "\n".join(v).strip() for k, v in out.items()}


def problems(text, note=None):
    """返回收尾材料不合格的原因列表；空列表表示合格。note 是对象说明里的 note（默认 SIA 的变更说明）。"""
    note = note or SIA_NOTE
    sections, num = tuple(note["sections"]), note["number_section"]
    aliases = note.get("aliases") or {}
    found = parse(text, sections, aliases)
    legacy = tuple(note.get("legacy") or ())  # 项目旧的交付说明只有三节，仍认
    used = _heading_names(text)
    new_names = {s.casefold() for s in sections}
    old_form = legacy and any(h.casefold() in used for h in legacy) and not (used & new_names)
    required = tuple(aliases.get(h, h) for h in legacy) if old_form else sections
    if note.get("lang") == "en":  # #828：英文的说明，原因也用英文说
        bad = [f'section "{s}" is missing' for s in required if s not in found]
        bad += [f'section "{s}" is empty' for s in required if s in found and not found[s]]
        if num and found.get(num) and not re.match(r"\s*\d+", found[num]):
            bad.append(f'"{num}" must start with a number')
        tmpl = parse(note["template"], sections, aliases) if note.get("template") else {}
        copied = [s for s in sections if s in found and found[s] == tmpl.get(s)]
        if copied:
            bad.append("sections still hold the template text: " + ", ".join(copied)
                       + "; write what actually happened")
        if note["forbid_cost"] and _COST.search(str(text)):
            bad.append(f"the {note['label']} must not say what anything cost")
        return bad
    bad = [f"缺少“{s}”一节" for s in required if s not in found]
    bad += [f"“{s}”一节是空的" for s in required if s in found and not found[s]]
    if num and num in found and found[num] and not re.match(r"\s*\d+", found[num]):
        bad.append(f"“{num}”要写数字")
    tmpl = parse(note["template"], sections)
    copied = [s for s in sections if s in found and found[s] == tmpl[s]]
    if copied:
        bad.append("“" + "”“".join(copied) + "”还是模板原文，请按实际情况写，不要照抄模板")
    if note["forbid_cost"] and _COST.search(str(text)):
        bad.append(f"{note['label']}里不要写花了多少钱")
    return bad


# 只在真的写了金额时才算：$12 / ¥12、12 美元/美金/刀/dollars/块钱/USD/元（“元”“刀”后不接汉字，免得误伤“2 元组”），
# USD 12；数字也认中文数字（十块钱、五美元）。裸的“3 块”是量词（“分成 3 块”），不算；“花了 3 秒”这类耗时不算。
_NUM = r"(?:\d|[零〇一二两三四五六七八九十百千万])"
_COST = re.compile(
    rf"[$￥¥]\s*\d|{_NUM}\s*(?:美元|美金|USD|dollars?|bucks?|块钱|刀(?![{_HAN}]))|"
    rf"{_NUM}\s*元(?:钱|整)?(?![{_HAN}])|(?:美元|USD)\s*\d", re.I)
