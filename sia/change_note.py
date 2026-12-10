"""变更说明的固定格式（工作项 #49）。属于 SIA 可改部分；内核只要求变更说明存在。

固定四节：改了什么 / 跑了什么 / 没跑什么 / 退回几次。目的：把“没报错”和“测过了”分开，
并给以后按工作项汇总的指标命令提供数据。不写花费（用量按订阅额度看，不报美元）。
“改了什么”第一行正文要是一句大白话：sia versions 靠它取一句话（见 commands._one_line）。
"""

import re

SECTIONS = ("改了什么", "跑了什么", "没跑什么", "退回几次")

TEMPLATE = """\
## 改了什么
一句大白话说明这一版改了什么（sia versions 会取这一句），需要的话再往下展开。

## 跑了什么
逐条写实际跑过的检查和结果，例如：python3 -m unittest discover -s sia -t .：通过。

## 没跑什么
逐条写没跑的检查和原因；确实都跑了就写“无：……”，不能留空。

## 退回几次
一个数字：把关方判不通过、退回给动手方的次数，例如 0。
"""

_HEAD = re.compile(r"^#{1,6}\s*(\S.*?)\s*$")
# “改了什么”标题的唯一规则：parse 和 commands._one_line 共用。
# 认“改了什么”“改了什么（…）”“改了什么？”“改了什么：xxx”等；group(1) 是标题行里“：”后的正文。
WHAT_HEADING = re.compile(r"^改了什么\s*(?:（[^）]*）|\([^)]*\))?\s*(?:[？?]|[：:]\s*(.*))?$")


def parse(text):
    """按小节标题切开，返回 {小节名: 正文}（只认四个固定小节）。"""
    out, cur = {}, None
    for line in str(text).splitlines():
        m = _HEAD.match(line)
        if m:
            title, rest = m.group(1), ""
            w = WHAT_HEADING.match(title)
            if w:
                title, rest = "改了什么", (w.group(1) or "").strip()
            name, _, tail = re.split(r"([:：])", title, maxsplit=1) if re.search(r"[:：]", title) else (title, "", "")
            if title not in SECTIONS and name.strip() in SECTIONS:
                title, rest = name.strip(), tail.strip()
            cur = title if title in SECTIONS else None
            if cur:
                out.setdefault(cur, [])
                if rest:
                    out[cur].append(rest)
            continue
        if cur:
            out[cur].append(line)
    return {k: "\n".join(v).strip() for k, v in out.items()}


def problems(text):
    """返回变更说明不合格的原因列表；空列表表示合格。"""
    found = parse(text)
    bad = [f"缺少“{s}”一节" for s in SECTIONS if s not in found]
    bad += [f"“{s}”一节是空的" for s in SECTIONS if s in found and not found[s]]
    if "退回几次" in found and found["退回几次"] and not re.match(r"\s*\d+", found["退回几次"]):
        bad.append("“退回几次”要写数字")
    tmpl = parse(TEMPLATE)
    copied = [s for s in SECTIONS if s in found and found[s] == tmpl[s]]
    if copied:
        bad.append("“" + "”“".join(copied) + "”还是模板原文，请按实际情况写，不要照抄模板")
    if _COST.search(str(text)):
        bad.append("变更说明里不要写花了多少钱")
    return bad


# 只在真的写了金额时才算：$12 / ¥12、12 美元/美金/刀/dollars/块钱/USD/元（“元”“刀”后不接汉字，免得误伤“2 元组”），
# USD 12；数字也认中文数字（十块钱、五美元）。裸的“3 块”是量词（“分成 3 块”），不算；“花了 3 秒”这类耗时不算。
_NUM = r"(?:\d|[零〇一二两三四五六七八九十百千万])"
_COST = re.compile(
    rf"[$￥¥]\s*\d|{_NUM}\s*(?:美元|美金|USD|dollars?|bucks?|块钱|刀(?![\u4e00-\u9fff]))|"
    rf"{_NUM}\s*元(?:钱|整)?(?![\u4e00-\u9fff])|(?:美元|USD)\s*\d", re.I)
