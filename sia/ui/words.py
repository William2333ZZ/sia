"""界面上的话：状态词、额度文案、报错话。都是纯函数，不碰内核和文件。

约束：界面上的话不出现内部错误码、文件路径和英文术语；额度只按订阅套餐说，不出现美元；
缺数据就说"暂时读不到"，不留空、不编数。
"""

import math
import re
from datetime import datetime

# 状态 -> (状态词, 点的样式名)。
STATUS = {
    "working": ("在做", "dot-solid"),
    "waiting": ("等你决定", "dot-alert"),
    "idle": ("空闲", "dot-hollow"),
    "done": ("做完了", "dot-done"),
    "failed": ("没做成", "dot-failed"),
}
UNAVAILABLE = "暂时读不到"
UNKNOWN_STATUS = (UNAVAILABLE, "dot-hollow")

WARN_AT = 80
_WEEKDAYS = "一二三四五六日"


def status_word(status):
    """工位状态 -> 大白话状态词；不认识的状态不编。"""
    return STATUS.get(status, UNKNOWN_STATUS)[0]


def status_dot(status):
    """工位状态 -> 点的样式名。"""
    return STATUS.get(status, UNKNOWN_STATUS)[1]


def _reset_text(reset_at):
    if not isinstance(reset_at, datetime):
        return None
    return f"周{_WEEKDAYS[reset_at.weekday()]} {reset_at:%H:%M}"


def quota_text(label, used_percent, reset_at=None):
    """额度一句话，返回 (文案, 是否警告)。

    例："本周额度已用 52%，周五 22:00 重置"。已用 ≥80% 警告；百分比缺失或不是 0–100 的数时说读不到；
    重置时间缺失时只说已用多少，不编时间。
    """
    ok = (
        isinstance(used_percent, (int, float))
        and not isinstance(used_percent, bool)
        and not math.isnan(used_percent)
        and 0 <= used_percent <= 100
    )
    if not ok:
        return f"{label}额度{UNAVAILABLE}", False
    used = round(used_percent)
    text = f"{label}额度已用 {used}%"
    reset = _reset_text(reset_at)
    if reset:
        text += f"，{reset} 重置"
    return text, used >= WARN_AT


# 内部错误原文 -> 大白话。按顺序匹配，先到先得。
_KNOWN = (
    (re.compile(r"timed? ?out|timeout", re.I), "等太久没有回应，稍后再试"),
    (re.compile(r"rate.?limit|\b429\b|quota", re.I), "额度暂时用完了，等重置后再试"),
    (re.compile(r"permission|denied|not permitted|EACCES|\b40[13]\b", re.I), "没有权限做这件事"),
    (re.compile(r"not.?found|no such file|ENOENT|\b404\b", re.I), "找不到要用的东西"),
    (re.compile(r"connection|network|ECONN|unreachable|\b50\d\b", re.I), "网络不通，稍后再试"),
)
GENERIC_ERROR = "出了点问题，没能完成；可以稍后再试"


def error_text(raw):
    """内部错误原文 -> 界面上的话。只按类别给大白话，原文（错误码、路径、英文）一律不带出来。"""
    text = raw if isinstance(raw, str) else ""
    for pattern, words in _KNOWN:
        if pattern.search(text):
            return words
    return GENERIC_ERROR
