"""把看板数据渲染成单个自带样式的 HTML 页面（不引用任何外部资源，手机宽度也能看）。

看板数据是一个字典：
  waiting: [{"title": 问题标题, "body": 问题原文, "options": [选项...], "waited": "等了多久"}]
  working: [{"name": 名字, "status": 状态, "stage": 0..3 走到哪一步,
             "timeline": [{"who": "writer"|"reviewer", "start": datetime, "minutes": 数}]}]
  done:    [{"name": 名字, "summary": 一句话}]
  version_warning: 版本数据格式不对时显示的一句话（可省略）
  quota:   {"label": "本周", "used_percent": 数, "reset_at": datetime}
  now:     datetime，时间线上“现在”的位置
时间线上的时刻（含 now）必须带时区；不带时区的当作读不到（该段不画，now 不标），不按本机时区猜。
每一条里可以带 "sample": True，页面会在这一条上标“示例”；没标的就是真实进展。
所有工位共用一条时间轴（按各段的起始时刻定位），所以能看出几件事是不是同时在做。
缺哪块就按"暂时读不到"或"没有"说，不编数。内核开放更多只读数据之后，再把真实数据接到这个形状上。
"""

import re
from datetime import datetime, timedelta, timezone
from html import escape
from pathlib import Path

from sia.ui import words

STAGES = ("写", "审", "换上前检查", "换上")
ROLES = {"writer": "写", "reviewer": "审"}

# 注释里有来源网址，不能原样进页面：页面不引用任何外部地址。
_TOKENS = re.sub(r"/\*.*?\*/", "", Path(__file__).with_name("tokens.css").read_text(encoding="utf-8"),
                 flags=re.S)

_CSS = """
*{box-sizing:border-box}
body{margin:0;background:var(--surface-base);color:var(--ink);font:16px/1.5 var(--font-sans)}
main{max-width:var(--reading-width);margin:0 auto;padding:var(--space-16);display:grid;gap:var(--space-16)}
h1{font-size:20px;margin:0}h2{font-size:17px;margin:0 0 var(--space-8)}
.card{background:var(--surface-lift);border:1px solid var(--hairline);border-radius:var(--radius-md);padding:var(--space-16);margin:0}
.ask{border-color:var(--warning)}
.ask .tag{color:var(--warning);font-weight:600;float:right}
.ask pre{white-space:pre-wrap;word-break:break-word;font:14px/1.5 var(--font-mono);background:var(--surface-top);
 border-radius:var(--radius-xs);padding:var(--space-12);margin:var(--space-8) 0}
.ask ul{margin:0;padding-left:var(--space-20)}
.row{min-height:var(--touch-target);padding:var(--space-8) 0;border-top:1px solid var(--hairline)}
.name{font-weight:600;overflow-wrap:anywhere}
.sample{font-size:12px;font-weight:400;color:var(--ink-muted);border:1px solid var(--hairline);border-radius:var(--radius-full);padding:0 var(--space-6);margin-left:var(--space-6);white-space:nowrap}
.state{color:var(--ink-muted);font-size:14px;display:flex;gap:var(--space-8);align-items:center;flex-wrap:wrap}
.dot{width:var(--dot);height:var(--dot);border-radius:var(--radius-full);display:inline-block;background:var(--accent)}
.dot-hollow{background:none;border:1px solid var(--ink-faint)}.dot-alert{background:var(--warning)}
.dot-done{background:var(--success)}.dot-failed{background:var(--danger)}
.steps{color:var(--ink-faint)}.steps b{color:var(--accent)}
.line{position:relative;height:var(--space-12);border-radius:var(--radius-full);overflow:hidden;background:var(--surface-top);margin-top:var(--space-6)}
.line span{position:absolute;top:0;bottom:0}
.line .now{width:2px;background:var(--ink)}
.axis{position:relative;display:flex;justify-content:space-between;font-size:13px;color:var(--ink-muted)}
.seg-writer{background:var(--accent)}.seg-reviewer{background:var(--ink-faint)}
.legend{font-size:13px;color:var(--ink-muted)}
.legend i{display:inline-block;width:var(--space-12);height:var(--space-12);border-radius:var(--radius-xs);margin:0 var(--space-4) 0 var(--space-8);vertical-align:middle}
.tabs input{position:absolute;opacity:0}
.tabs label{display:inline-block;min-height:var(--control-height-sm);line-height:var(--control-height-sm);padding:0 var(--space-16);
 border-radius:var(--radius-full);border:1px solid var(--hairline);cursor:pointer}
#tab-working:checked~.labels [for=tab-working],#tab-done:checked~.labels [for=tab-done]{background:var(--accent);color:var(--on-accent)}
#tab-working:focus-visible~.labels [for=tab-working],#tab-done:focus-visible~.labels [for=tab-done]{outline:2px solid var(--focus-ring)}
.pane{display:none;margin-top:var(--space-8)}
#tab-working:checked~.p-working,#tab-done:checked~.p-done{display:block}
.muted{color:var(--ink-muted)}.warn{color:var(--warning);font-weight:600}
"""


def _e(value):
    return escape("" if value is None else str(value))


def _waiting(items):
    cards = []
    for item in items:
        options = "".join(f"<li>{_e(o)}</li>" for o in item.get("options") or [])
        waited = f'<div class="muted">已经等了 {_e(item["waited"])}</div>' if item.get("waited") else ""
        cards.append(
            '<section class="card ask" aria-label="等你决定">'
            f'<span class="tag">{_e(words.status_word("waiting"))}</span>'
            f'<h2>{_e(item.get("title"))}{_sample_tag(item)}</h2>'
            f'<pre>{_e(item.get("body"))}</pre>'
            f'{"<ul>" + options + "</ul>" if options else ""}{waited}</section>')
    return "".join(cards)


def _stamp(value):
    """时刻 -> 秒。不带时区的时刻不收（按哪个时区解释都是编的，混用时会错位），当作读不到。"""
    try:
        aware = isinstance(value, datetime) and value.utcoffset() is not None
        return value.timestamp() if aware else None
    except (OverflowError, OSError, ValueError):
        return None


def _segments(segments):
    """能画出来的段：[(谁, 起点秒, 终点秒, 分钟)]。没有起始时刻的段画不出来，不编。"""
    out = []
    for s in segments or []:
        if not (isinstance(s, dict) and s.get("who") in ROLES):
            continue
        minutes, start = s.get("minutes"), _stamp(s.get("start"))
        if isinstance(minutes, bool) or not isinstance(minutes, (int, float)) or not 0 < minutes < 1e6:
            continue
        if start is not None:
            out.append((s["who"], start, start + minutes * 60, minutes, s["start"].tzinfo))
    return out


def _axis(items, now):
    """所有工位共用的时间轴：(起点秒, 终点秒, 现在秒或 None)；一段都画不出来时是 None。"""
    segs = [g for i in items for g in _segments(i.get("timeline"))]
    if not segs:
        return None
    now = _stamp(now)
    tz = min(segs, key=lambda g: g[1])[4]  # 按数据自己写的时区显示（_stamp 已保证都带时区）
    start = min(g[1] for g in segs)
    end = max([g[2] for g in segs] + ([now] if now is not None else []))
    if now is not None and now < start:
        now = None
    return start, end, now, tz


def _clock(seconds, tz):
    return datetime.fromtimestamp(seconds, tz).strftime("%H:%M")


def _timeline(segments, axis):
    segs = _segments(segments)
    if not segs or axis is None:
        return f'<div class="muted">时间线：{words.UNAVAILABLE}</div>'
    start, end, now, tz = axis
    span = (end - start) or 1

    def pct(seconds):
        return f"{(seconds - start) / span * 100:.2f}%"

    bars = "".join(
        f'<span class="seg-{who}" style="left:{pct(a)};width:{(b - a) / span * 100:.2f}%" '
        f'title="{ROLES[who]}，{_clock(a, tz)}–{_clock(b, tz)}，{_e(round(minutes))} 分钟"></span>'
        for who, a, b, minutes, _ in segs)
    marker = f'<span class="now" style="left:min({pct(now)}, calc(100% - 2px))" title="现在"></span>' if now is not None else ""
    return f'<div class="line" role="img" aria-label="时间线，从左到右是时间">{bars}{marker}</div>'


def _axis_caption(axis):
    if axis is None:
        return ""
    start, end, now, tz = axis
    note = f"（现在 {_clock(now, tz)}，图中黑线）" if now is not None else ""
    return (f'<div class="axis"><span>{_clock(start, tz)}</span>'
            f'<span>{_clock(end, tz)}</span></div>' + (f'<div class="legend">{note}</div>' if note else ""))


def _sample_tag(item):
    return '<span class="sample">示例</span>' if item.get("sample") else ""


def _working_row(item, axis):
    status = item.get("status")
    stage = item.get("stage")
    if isinstance(stage, int) and not isinstance(stage, bool) and 0 <= stage < len(STAGES):
        steps = " → ".join(f"<b>{s}</b>" if i == stage else s for i, s in enumerate(STAGES))
        where = f'<span class="steps">走到：{steps}</span>'
    else:
        where = f'<span class="steps">走到哪一步：{words.UNAVAILABLE}</span>'
    return (f'<div class="row"><div class="name">{_e(item.get("name"))}{_sample_tag(item)}</div>'
            f'<div class="state"><span class="dot {words.status_dot(status)}"></span>'
            f'<span>{_e(words.status_word(status))}</span>{where}</div>'
            f'{_timeline(item.get("timeline"), axis)}</div>')


def _working(items, now):
    if not items:
        return '<p class="muted">现在没有在做的事。</p>'
    axis = _axis(items, now)
    legend = ('<div class="legend">时间线：从左到右是时间，每一行用同一条时间轴'
              '<i class="seg-writer"></i>写<i class="seg-reviewer"></i>审</div>')
    return legend + _axis_caption(axis) + "".join(_working_row(i, axis) for i in items)


def _done(items):
    if not items:
        return '<p class="muted">还没有做完的事。</p>'
    return "".join(
        f'<div class="row"><div class="name">{_e(i.get("name"))}{_sample_tag(i)}</div>'
        f'<div class="state"><span class="dot {words.status_dot("done")}"></span>'
        f'<span>{_e(words.status_word("done"))}</span><span>{_e(i.get("summary"))}</span></div></div>'
        for i in items)


def _quota(quota):
    quota = quota if isinstance(quota, dict) else {}
    text, warn = words.quota_text(quota.get("label") or "本周", quota.get("used_percent"),
                                  quota.get("reset_at"))
    return f'<p class="card{" warn" if warn else ""}">{_e(text)}{_sample_tag(quota)}</p>'


def render(board, title="SIA 看板"):
    """看板数据 -> 完整 HTML 文本。"""
    board = board if isinstance(board, dict) else {}

    def dicts(key):
        return [i for i in board.get(key) or [] if isinstance(i, dict)]

    working, done, waiting = dicts("working"), dicts("done"), dicts("waiting")
    quota = board.get("quota")
    shown = working + done + waiting + ([quota] if isinstance(quota, dict) else [])
    note = ('<p class="muted">（标了“示例”的是示例数据，不是真实进展；没标的是真实的）</p>'
            if any(i.get("sample") for i in shown) else "")
    warning = board.get("version_warning")
    version_note = f'<p class="card warn">{_e(warning)}</p>' if warning else ""
    return (
        '<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        f'<title>{_e(title)}</title><style>{_TOKENS}{_CSS}</style></head><body><main>'
        f'<h1>{_e(title)}</h1>{note}{version_note}{_waiting(waiting)}'
        '<section class="card tabs" aria-label="进展">'
        '<input type="radio" name="tab" id="tab-working" checked>'
        '<input type="radio" name="tab" id="tab-done">'
        '<div class="labels">'
        f'<label for="tab-working">正在做（{len(working)}）</label>'
        f'<label for="tab-done">做完的（{len(done)}）</label></div>'
        f'<div class="pane p-working">{_working(working, board.get("now"))}</div>'
        f'<div class="pane p-done">{_done(done)}</div></section>'
        f'{_quota(board.get("quota"))}</main></body></html>')


def sample_board():
    """示例数据：4 件在做、1 件等回答、3 件做完。"""
    now = datetime(2026, 12, 9, 15, 0, tzinfo=timezone(timedelta(hours=8)))

    def line(start, *pairs):
        """start 是这一行第一段的起始时刻，后面的段首尾相接。"""
        segments, at = [], start
        for who, minutes in pairs:
            segments.append({"who": who, "start": at, "minutes": minutes})
            at += timedelta(minutes=minutes)
        return segments

    def at(hour, minute):
        return now.replace(hour=hour, minute=minute)

    def sample(item):
        return {**item, "sample": True}

    return {
        "now": now,
        "waiting": [sample({
            "title": "界面 3/8 要不要把做完的默认折叠起来？",
            "body": "目前做完的事默认收起，只显示个数。\n如果展开，页面会很长，手机上要多滑几屏。",
            "options": ["同意，默认收起", "不同意，默认展开"],
            "waited": "20 分钟"})],
        "working": [sample(i) for i in (
            {"name": "界面 2/8：页面渲染器", "status": "working", "stage": 0,
             "timeline": line(at(14, 30), ("writer", 30))},
            {"name": "额度一句话", "status": "working", "stage": 1,
             "timeline": line(at(14, 30), ("writer", 20), ("reviewer", 10))},
            {"name": "版本列表说明", "status": "working", "stage": 2,
             "timeline": line(at(14, 26), ("writer", 15), ("reviewer", 8), ("writer", 5), ("reviewer", 6))},
            {"name": "错误话整理", "status": "working", "stage": 3,
             "timeline": line(at(14, 39), ("writer", 12), ("reviewer", 9))})],
        "done": [sample(i) for i in (
            {"name": "界面 1/8：状态词和额度文案", "summary": "已换上"},
            {"name": "任务单格式", "summary": "已换上"},
            {"name": "变更说明", "summary": "已换上"})],
        "quota": {"sample": True, "label": "本周", "used_percent": 52,
                  "reset_at": datetime(2026, 12, 11, 22, 0, tzinfo=now.tzinfo)},
    }
