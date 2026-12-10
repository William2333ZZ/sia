"""看板页面渲染器（sia/ui/board.py）和 `sia board` 命令的检查。"""

import re
import unittest
from datetime import datetime, timedelta, timezone

from sia.tests.test_commands import run_entry
from sia.ui import board


COLOR_PROPS = ("background", "background-color")
THEMES = ("light", "dark")
THEME_ATTR = r"\[\s*data-theme\s*=\s*(?:\"(\w+)\"|'(\w+)'|(\w+))\s*\]"


def css_rules(css):
    """按出现顺序列出样式规则：[(选择器列表, {属性: 值}, 外壳)]。外壳是外层 at-rule（如 @media）的头部，由外到内。"""
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    rules, stack, pos = [], [], 0
    token = re.compile(r"([^{}]*)([{}])")
    while True:
        m = token.match(css, pos)
        if not m:
            break
        pos = m.end()
        head = m.group(1).strip()
        if m.group(2) == "}":
            if stack:
                stack.pop()
        elif head.startswith("@"):
            stack.append(head)
        else:
            end = css.index("}", pos)
            body = css[pos:end]
            assert "{" not in body, f"不认识嵌套写法：{head}"
            pos = end + 1
            decls = {}
            for d in body.split(";"):
                if ":" in d:
                    k, v = d.split(":", 1)
                    decls[k.strip().lower()] = re.sub(r"\s*!important\s*$", "", v.strip())
            rules.append(([x.strip() for x in head.split(",")], decls, tuple(stack)))
    return rules


def split_theme(selector):
    """选择器 -> (它生效的主题集合, 去掉 data-theme 部分后的选择器)。
    认 [data-theme=x]（双引号、单引号、不带引号）和 :not([data-theme=x])；别的写法一律报错，不猜。"""
    themes = set(THEMES)

    def name(m):
        v = next(g for g in m.groups() if g)
        assert v in THEMES, f"不认识的主题：{selector}"
        return v

    negated = re.compile(rf":not\(\s*{THEME_ATTR}\s*\)")
    for m in negated.finditer(selector):
        themes.discard(name(m))
    rest = negated.sub("", selector)
    assert not re.search(r":not\([^)]*data-theme", rest), f"不认识的 :not() 写法：{selector}"
    for m in re.finditer(THEME_ATTR, rest):
        themes &= {name(m)}
    rest = re.sub(THEME_ATTR, "", rest)
    assert "data-theme" not in rest, f"不认识的 data-theme 写法：{selector}"
    return themes, rest.strip()


def at_themes(at_rules):
    """外壳里的 @media (prefers-color-scheme: x) 限定的主题；别的外壳不限。"""
    themes = set(THEMES)
    for head in at_rules:
        if "prefers-color-scheme" in head:
            m = re.fullmatch(r"@media\s*\(\s*prefers-color-scheme\s*:\s*(light|dark)\s*\)", head)
            assert m, f"不认识的 prefers-color-scheme 写法：{head}"
            themes &= {m.group(1)}
    return themes


def theme_vars(css, theme):
    """某个主题（"light" 或 "dark"）下每个自定义属性的最终值；同名的后写覆盖先写。只收作用在根元素上的规则。"""
    out = {}
    for selectors, decls, at in css_rules(css):
        parsed = [split_theme(s) for s in selectors]
        if any(theme in themes & at_themes(at) and rest in ("", ":root", "html") for themes, rest in parsed):
            out.update({k: v for k, v in decls.items() if k.startswith("--")})
    return out


def resolve(value, variables):
    for _ in range(10):
        new = re.sub(r"var\((--[\w-]+)\)", lambda m: variables[m.group(1)], value)
        if new == value:
            return value
        value = new
    raise AssertionError(f"var() 循环引用：{value}")


def norm_color(value):
    value = re.sub(r"\s+", "", value).lower()
    m = re.fullmatch(r"#([0-9a-f])([0-9a-f])([0-9a-f])", value)
    if m:
        return "#" + "".join(c * 2 for c in m.groups())
    m = re.fullmatch(r"rgb\((\d+),(\d+),(\d+)\)", value)
    if m:
        return "#%02x%02x%02x" % tuple(int(n) for n in m.groups())
    return value


def hits(selector, cls):
    """选择器（已去掉 data-theme 部分）最后一段是不是落在 .cls 上。"""
    last = re.split(r"[\s>+~]+", selector.strip())[-1]
    return re.search(rf"\.{re.escape(cls)}(?![\w-])", last) is not None


def css_prop(css, cls, props, theme):
    """.cls 在某主题下这些属性里最后写的那一条（后写覆盖先写）的值；没有就是 None。"""
    found = None
    for selectors, decls, at in css_rules(css):
        parsed = [split_theme(s) for s in selectors]
        if any(theme in themes & at_themes(at) and hits(rest, cls) for themes, rest in parsed):
            for p in props:
                if p in decls:
                    found = decls[p]
    return found


def css_color(css, cls, theme):
    """.cls 在某主题下的背景色：展开 var()，统一成小写 #rrggbb。"""
    value = css_prop(css, cls, COLOR_PROPS, theme)
    return None if value is None else norm_color(resolve(value, theme_vars(css, theme)))


def warning_color(css, theme):
    return norm_color(theme_vars(css, theme)["--warning"])


def css_length(expr, width):
    """把长度的写法（百分比、px、无单位的 0、calc、min）算成像素；容器宽 width 像素。"""
    expr = expr.strip()
    expr = re.sub(r"([\d.]+)%", lambda m: f"({m.group(1)}*{width}/100)", expr)
    expr = re.sub(r"([\d.]+)px", r"\1", expr).replace("calc", "")
    assert re.fullmatch(r"[\d.\s()+\-*/,min]*", expr), f"不认识的长度写法：{expr}"
    return eval(expr, {"min": min})


def lands_on_now(rest):
    """去掉 data-theme 后的选择器会不会作用到 .now（含 .line span、* 这类按标签的）。认不出的写法报错。"""
    last = re.split(r"\s*[>+~]\s*|\s+", rest.strip())[-1]
    m = re.fullmatch(r"(span|\*)?((?:\.[\w-]+)*)", last)
    if m:
        classes = re.findall(r"\.([\w-]+)", m.group(2))
        return "now" in classes or (not classes and m.group(1) is not None)
    if re.search(r"\.now(?![\w-])", last) or re.match(r"(span|\*)(?![\w-])", last):
        raise AssertionError(f"不认识的 .now 选择器写法：{rest}")
    return False


UNSUPPORTED_BOX = re.compile(r"inline|inset|zoom|scale|rotate|^translate$|^min-width$|^max-width$")


def box_parts(value):
    return re.findall(r"(?:[^\s(]|\([^)]*\))+", value)


def side_pair(value):
    """margin/padding/border-width 这类 1~4 个值的简写 -> (左, 右)。"""
    parts = box_parts(value)
    return (parts[3 if len(parts) == 4 else (1 if len(parts) > 1 else 0)],
            parts[1 if len(parts) > 1 else 0])


def border_width(value):
    for tok in box_parts(value):
        if re.fullmatch(r"[\d.]+(px)?", tok):
            return tok
        if tok in ("thin", "medium", "thick"):
            return {"thin": "1px", "medium": "3px", "thick": "5px"}[tok]
    return "0"


def apply_box(state, prop, value):
    assert not UNSUPPORTED_BOX.search(prop), f"不认识的会影响 .now 尺寸或位置的属性：{prop}"
    zero = lambda v: "0" if v == "auto" else v
    if prop == "width":
        state["w"] = zero(value)
    elif prop == "box-sizing":
        state["bs"] = value
    elif prop == "margin":
        state["ml"] = zero(side_pair(value)[0])
    elif prop == "margin-left":
        state["ml"] = zero(value)
    elif prop == "padding":
        state["pl"], state["pr"] = side_pair(value)
    elif prop == "padding-left":
        state["pl"] = value
    elif prop == "padding-right":
        state["pr"] = value
    elif prop == "border":
        state["bl"] = state["br"] = border_width(value)
    elif prop == "border-width":
        state["bl"], state["br"] = side_pair(value)
    elif prop == "border-left":
        state["bl"] = border_width(value)
    elif prop == "border-right":
        state["br"] = border_width(value)
    elif prop == "border-left-width":
        state["bl"] = value
    elif prop == "border-right-width":
        state["br"] = value
    elif prop == "transform":
        state["tf"] = value


def transform_x(value, box_width):
    """transform 里横向平移的像素数；只认 translateX/translate/translate3d，别的变换报错。"""
    value = value.strip()
    if value == "none":
        return 0
    call = re.compile(r"([\w-]+)\(((?:[^()]|\([^()]*\))*)\)\s*")
    total, pos = 0, 0
    while pos < len(value):
        m = call.match(value, pos)
        assert m, f"不认识的 transform 写法：{value}"
        pos = m.end()
        if m.group(1) in ("translateX", "translate", "translate3d"):
            total += css_length(m.group(2).split(",")[0], box_width)
        else:
            assert m.group(1) in ("translateY", "translateZ"), f"不认识的 transform：{value}"
    return total


def marker_overshoot(css, inline_left, width):
    """“现在”标记右缘超出轴右缘多少像素（<=0 就是没出框）。
    left 用行内的值；其余（width、margin-left、padding、border、box-sizing、transform）按每个主题里
    作用到 .now 的规则（含 .line span、* 这类）里最后写的。取两个主题里最大的。
    不看选择器优先级、只看先后，可能多报，不会漏报。"""
    worst = None
    for theme in THEMES:
        st = {"ml": "0", "bl": "0", "br": "0", "pl": "0", "pr": "0", "w": "0", "bs": "content-box", "tf": "none"}
        for selectors, decls, at in css_rules(css):
            parsed = [split_theme(s) for s in selectors]
            lands = [theme in themes & at_themes(at) and lands_on_now(rest) for themes, rest in parsed]
            if any(lands):
                for prop, value in decls.items():
                    apply_box(st, prop, value)
        extra = sum(css_length(st[k], width) for k in ("bl", "br", "pl", "pr"))
        w = css_length(st["w"], width)
        box = max(w, extra) if st["bs"] == "border-box" else w + extra
        over = css_length(inline_left, width) + css_length(st["ml"], width) + box + transform_x(st["tf"], box) - width
        worst = over if worst is None else max(worst, over)
    return worst


def page():
    return board.render(board.sample_board())


def page_css():
    return page().split("<style>")[1].split("</style>")[0]


class Sections(unittest.TestCase):
    def test_waiting_card_shows_full_question_first(self):
        html = page()
        self.assertEqual(html.count('aria-label="等你决定"'), 1)
        self.assertIn("如果展开，页面会很长，手机上要多滑几屏。", html)
        self.assertIn("同意，默认收起", html)
        self.assertLess(html.index('aria-label="等你决定"'), html.index("正在做（4）"))

    def test_four_working_rows_with_stage_and_timeline(self):
        html = page()
        pane = html[html.index('class="pane p-working"'):html.index('class="pane p-done"')]
        self.assertEqual(pane.count('class="row"'), 4)
        for step in board.STAGES:
            self.assertIn(step, pane)
        self.assertEqual(pane.count('class="line"'), 4)
        self.assertIn('class="seg-writer"', pane)
        self.assertIn('class="seg-reviewer"', pane)
        self.assertIn("从左到右是时间", pane)

    def test_done_items_in_separate_pane(self):
        html = page()
        self.assertIn("做完的（3）", html)
        done = html[html.index('class="pane p-done"'):]
        self.assertEqual(done.count('class="row"'), 3)
        for name in ("界面 1/8", "任务单格式", "变更说明"):
            self.assertIn(name, done)
        self.assertNotIn("错误话整理", done)

    def test_quota_sentence(self):
        self.assertIn("本周额度已用 52%", page())

    def test_mobile_viewport_and_tokens_inlined(self):
        html = page()
        self.assertIn("width=device-width", html)
        self.assertIn("--surface-base", html)

    def test_missing_data_is_said_not_invented(self):
        html = board.render({})
        self.assertIn("暂时读不到", html)
        self.assertIn("现在没有在做的事", html)

    def test_text_is_escaped(self):
        html = board.render({"waiting": [{"title": "<script>x</script>", "body": "<b>"}]})
        self.assertNotIn("<script>", html)


def percents(style, prop):
    return float(re.search(rf"{prop}:([\d.]+)%", style).group(1))


class SharedTimeline(unittest.TestCase):
    def rows(self):
        html = page()
        pane = html[html.index('class="pane p-working"'):html.index('class="pane p-done"')]
        return pane.split('class="row"')[1:]

    def test_rows_share_one_axis_so_start_and_end_differ(self):
        spans = []
        for row in self.rows():
            segs = re.findall(r'class="seg-\w+" style="left:([\d.]+)%;width:([\d.]+)%"', row)
            self.assertTrue(segs)
            first_left = float(segs[0][0])
            last_left, last_width = float(segs[-1][0]), float(segs[-1][1])
            spans.append((first_left, last_left + last_width))
        self.assertEqual(len({round(s[0]) for s in spans}), 3, "起点应各不相同")
        # 做了 30 分钟的和做了 21 分钟的不再一样长
        widths = [round(e - s) for s, e in spans]
        self.assertNotEqual(widths[0], widths[3])

    def test_now_marker_on_every_row_at_same_place(self):
        marks = [re.search(r'class="now" style="([^"]*)"', r).group(1) for r in self.rows()]
        self.assertEqual(len(set(marks)), 1)
        self.assertIn("现在 15:00", page())

    def test_now_marker_stays_inside_the_axis_when_now_is_the_end(self):
        # 示例里所有段都在“现在”结束，标记在 100% 处；标记不能伸出轴外。
        css = page_css()
        for row in self.rows():
            style = re.search(r'class="now" style="left:([^"]*)"', row).group(1)
            for width in (200, 360, 1000):
                self.assertLessEqual(marker_overshoot(css, style, width), 1e-9)

    def test_overflow_check_catches_real_overflows(self):
        css = page_css()
        left = "min(100%, calc(100% - 2px))"
        self.assertLessEqual(marker_overshoot(css, left, 300), 1e-9)
        for extra in (".now{margin-left:5px}", ".line .now{width:9px}", ".now{margin:0 0 0 5px}",
                      ".now{margin-left:3px}.now{margin-left:0}.now{margin-left:5px}"):
            with self.subTest(extra=extra):
                self.assertGreater(marker_overshoot(css + extra, left, 300), 0)
        # 写法不同但等价的不能误报
        self.assertLessEqual(marker_overshoot(css + ".now{right:0;margin-left:0}", left, 300), 1e-9)

    def test_overflow_check_counts_box_model_and_both_themes(self):
        css = page_css()
        left = "min(100%, calc(100% - 2px))"
        for extra in (".now{border-left:5px solid red}", ".now{border-width:0 0 0 5px}", ".now{padding-left:5px}",
                      ".now{padding:0 3px}", ".now{transform:translateX(5px)}", ".now{transform:translate(5px,0)}",
                      ".now{border-left:5px solid red;box-sizing:content-box}",
                      ".line span{padding:0 3px}", "span{width:9px}", "*{margin-left:5px}",
                      ".now{width:9px}[data-theme=\"dark\"] .now{width:2px}",
                      ".now{width:9px}[data-theme='dark'] .now{width:2px}",
                      "[data-theme=\"dark\"] .now{width:9px}",
                      "@media (prefers-color-scheme: dark){.now{width:9px}}"):
            with self.subTest(extra=extra):
                self.assertGreater(marker_overshoot(css + extra, left, 300), 0)
        for extra in (".now{padding:0}", ".now{transform:none}", ".now{transform:translateX(0)}",
                      ".line span{padding:0}", ".seg-writer:hover{width:50px}", ".now{transform:translateX(-5px)}"):
            with self.subTest(extra=extra):
                self.assertLessEqual(marker_overshoot(css + extra, left, 300), 1e-9)

    def test_overflow_check_rejects_forms_it_cannot_read(self):
        css = page_css()
        left = "min(100%, calc(100% - 2px))"
        for extra in (".now::after{width:9px}", ".now:hover{width:9px}", "div.now{width:9px}",
                      ".line span:first-child{width:9px}", ".now{transform:scale(3)}", ".now{min-width:9px}",
                      ".now{padding-inline-start:5px}", ".now{zoom:2}"):
            with self.subTest(extra=extra):
                with self.assertRaises(AssertionError):
                    marker_overshoot(css + extra, left, 300)

    def test_segment_without_start_is_not_invented(self):
        html = board.render({"working": [{"name": "x", "timeline": [{"who": "writer", "minutes": 5}]}]})
        self.assertIn("时间线：暂时读不到", html)
        self.assertNotIn("left:", html.split("</style>")[1])


class TimeZone(unittest.TestCase):
    def test_clock_is_beijing_time_whatever_zone_the_data_uses(self):
        for tz in (timezone.utc, timezone(timedelta(hours=13)), timezone(timedelta(hours=-5))):
            start = datetime(2026, 12, 9, 1, 0, tzinfo=timezone.utc).astimezone(tz)  # 北京 09:00
            html = board.render({"now": start + timedelta(minutes=30), "working": [
                {"name": "x", "timeline": [{"who": "writer", "start": start, "minutes": 60}]}]})
            body = html.split("</style>")[1]
            self.assertIn("<span>09:00</span><span>10:00</span>", body)
            self.assertIn("现在 09:30", body)
            self.assertIn("写，09:00–10:00", body)

    def test_timeline_and_quota_use_the_same_clock(self):
        now = datetime(2026, 12, 9, 7, 0, tzinfo=timezone.utc)  # 北京 15:00
        html = board.render({"now": now, "quota": {"label": "本周", "used_percent": 10, "reset_at": now},
                             "working": [{"name": "x", "timeline": [
                                 {"who": "writer", "start": now, "minutes": 30}]}]})
        self.assertIn("现在 15:00", html)
        self.assertIn("周三 15:00 重置", html)


class NaiveTimes(unittest.TestCase):
    """不带时区的时刻不收：按哪个时区解释都是猜，混用时还会错位。"""

    def render(self, now, *starts):
        return board.render({"now": now, "working": [
            {"name": f"w{i}", "timeline": [{"who": "writer", "start": s, "minutes": 60}]}
            for i, s in enumerate(starts)]}).split("</style>")[1]

    def test_result_does_not_depend_on_machine_timezone(self):
        import os
        import time
        aware = datetime(2026, 12, 9, 9, 0, tzinfo=timezone(timedelta(hours=8)))
        naive = datetime(2026, 12, 9, 9, 30)
        old = os.environ.get("TZ")
        outs = set()
        try:
            for tz in ("UTC", "Asia/Shanghai", "America/New_York"):
                os.environ["TZ"] = tz
                time.tzset()
                outs.add(self.render(naive, aware))
        finally:
            if old is None:
                os.environ.pop("TZ", None)
            else:
                os.environ["TZ"] = old
            time.tzset()
        self.assertEqual(len(outs), 1)
        body = outs.pop()
        self.assertIn("<span>09:00</span><span>10:00</span>", body)  # 轴没被不带时区的 now 拉歪
        self.assertNotIn("现在", body)
        self.assertNotIn('class="now"', body)

    def test_naive_segment_is_not_drawn_and_does_not_shift_aware_ones(self):
        aware = datetime(2026, 12, 9, 9, 0, tzinfo=timezone(timedelta(hours=8)))
        body = self.render(aware + timedelta(minutes=30), datetime(2026, 12, 9, 1, 0), aware)
        self.assertIn("<span>09:00</span><span>10:00</span>", body)
        self.assertIn("现在 09:30", body)
        self.assertIn("时间线：暂时读不到", body)
        self.assertEqual(body.count('<span class="seg-writer"'), 1)

    def test_all_naive_says_unavailable(self):
        body = self.render(datetime(2026, 12, 9, 9, 30), datetime(2026, 12, 9, 9, 0))
        self.assertIn("时间线：暂时读不到", body)
        self.assertNotIn('<span class="seg-', body)

    def test_mixed_offsets_are_placed_by_true_time(self):
        east, west = timezone(timedelta(hours=8)), timezone(timedelta(hours=-5))
        a = datetime(2026, 12, 9, 9, 0, tzinfo=east)    # 01:00 UTC
        b = datetime(2026, 12, 8, 21, 0, tzinfo=west)   # 02:00 UTC，同一时刻晚一小时
        body = self.render(b, a, b)
        self.assertIn("<span>09:00</span><span>11:00</span>", body)  # 按最早一段的时区
        self.assertIn("现在 10:00", body)


class SampleMarking(unittest.TestCase):
    def test_sample_tag_is_on_items_not_page_wide(self):
        html = board.render({"done": [{"name": "真的", "summary": "a"},
                                      {"name": "假的", "summary": "b", "sample": True}]})
        body = html.split("</style>")[1]
        self.assertEqual(body.count('class="sample"'), 1)
        self.assertLess(body.index("真的"), body.index("假的"))
        self.assertGreater(body.index('class="sample"'), body.index("假的"))

    def test_no_note_when_nothing_is_sample(self):
        self.assertNotIn("示例", board.render({"done": [{"name": "真的"}]}).split("</style>")[1])


class QuotaMarking(unittest.TestCase):
    def test_sample_quota_is_tagged_in_sia_board_output(self):
        out = run_entry("board").stdout
        card = out[out.index("本周额度已用"):]
        self.assertTrue(card.split("</p>")[0].endswith("</span>"))
        self.assertIn('class="sample"', card.split("</p>")[0])

    def test_quota_without_sample_flag_is_not_tagged(self):
        html = board.render({"quota": {"used_percent": 10}}).split("</style>")[1]
        self.assertNotIn("示例", html)


class Styles(unittest.TestCase):
    def test_names_wrap_instead_of_truncating(self):
        css = page_css()
        self.assertNotIn("text-overflow", css)
        self.assertNotRegex(css, r"\.name\{[^}]*nowrap")

    def test_reviewer_color_is_not_the_warning_color(self):
        css = page_css()
        for theme in ("light", "dark"):
            with self.subTest(theme=theme):
                self.assertIsNotNone(css_color(css, "seg-reviewer", theme))
                self.assertNotEqual(css_color(css, "seg-reviewer", theme), warning_color(css, theme))

    def test_color_check_catches_collisions(self):
        css = page_css()
        light, dark = warning_color(css, "light"), warning_color(css, "dark")
        self.assertNotEqual(light, dark)
        cases = [
            ".seg-reviewer{background:var(--warning)}",
            ".line .seg-reviewer{background-color:rgb(132,80,0)}",
            ".seg-reviewer{background:#845000 !important}",
            ".seg-reviewer{background:#845000}",
        ]
        for extra in cases:
            with self.subTest(extra=extra):
                self.assertEqual(css_color(css + extra, "seg-reviewer", "light"), light)
        # 只有深色主题撞色
        darkened = css + ":root[data-theme=\"dark\"]{--ink-faint:" + dark + "}"
        self.assertEqual(css_color(darkened, "seg-reviewer", "dark"), dark)
        self.assertNotEqual(css_color(darkened, "seg-reviewer", "light"), light)
        # 先写撞色、后写覆盖掉，就不算撞色
        fixed = css + ".seg-reviewer{background:var(--warning)}.seg-reviewer{background:var(--ink-faint)}"
        self.assertNotEqual(css_color(fixed, "seg-reviewer", "light"), light)

    def test_color_check_respects_which_theme_a_rule_is_for(self):
        css = page_css()
        light, dark = warning_color(css, "light"), warning_color(css, "dark")
        base = ".seg-reviewer{background:var(--warning)}"
        # 深色专用规则不能盖掉浅色的撞色（各种写法）
        for dark_rule in ("[data-theme=\"dark\"] .seg-reviewer", ":root[data-theme='dark'] .seg-reviewer",
                          "[data-theme=dark] .seg-reviewer", "html:not([data-theme=\"light\"]) .seg-reviewer",
                          "html:not([data-theme='light']) .seg-reviewer"):
            with self.subTest(dark_rule=dark_rule):
                extra = base + dark_rule + "{background:#123456}"
                self.assertEqual(css_color(css + extra, "seg-reviewer", "light"), light)
                self.assertEqual(css_color(css + extra, "seg-reviewer", "dark"), "#123456")
        extra = base + "@media (prefers-color-scheme: dark){.seg-reviewer{background:#123456}}"
        self.assertEqual(css_color(css + extra, "seg-reviewer", "light"), light)
        self.assertEqual(css_color(css + extra, "seg-reviewer", "dark"), "#123456")
        # 反过来：只在深色撞色的规则不算进浅色，浅色专用的不算进深色
        extra = ".seg-reviewer{background:#123456}[data-theme='dark'] .seg-reviewer{background:var(--warning)}"
        self.assertEqual(css_color(css + extra, "seg-reviewer", "dark"), dark)
        self.assertEqual(css_color(css + extra, "seg-reviewer", "light"), "#123456")
        extra = ".seg-reviewer{background:#123456}:not([data-theme=\"dark\"]) .seg-reviewer{background:var(--warning)}"
        self.assertEqual(css_color(css + extra, "seg-reviewer", "light"), light)
        self.assertEqual(css_color(css + extra, "seg-reviewer", "dark"), "#123456")

    def test_theme_variables_are_read_from_any_root_selector(self):
        css = page_css()
        for sel in ("[data-theme=\"dark\"]", "html[data-theme='dark']", ":root[data-theme=dark]"):
            with self.subTest(sel=sel):
                self.assertEqual(theme_vars(css + sel + "{--warning:#123456}", "dark")["--warning"], "#123456")
                self.assertEqual(theme_vars(css + sel + "{--warning:#123456}", "light")["--warning"],
                                 warning_color(css, "light"))
        extra = "@media (prefers-color-scheme: dark){:root{--warning:#123456}}"
        self.assertEqual(theme_vars(css + extra, "dark")["--warning"], "#123456")
        self.assertNotEqual(theme_vars(css + extra, "light")["--warning"], "#123456")

    def test_unreadable_theme_selectors_are_errors_not_guesses(self):
        css = page_css()
        for bad in ("[data-theme^=dark] .seg-reviewer", "[data-theme] .seg-reviewer", "[data-theme=\"dim\"] .seg-reviewer",
                    ":not(:root[data-theme=\"dark\"]) .seg-reviewer", "[data-theme~=dark] .seg-reviewer"):
            with self.subTest(bad=bad):
                with self.assertRaises(AssertionError):
                    css_color(css + bad + "{background:#123456}", "seg-reviewer", "light")
        with self.assertRaises(AssertionError):
            css_color(css + "@media (prefers-color-scheme: dark) and (min-width:1px){.seg-reviewer{background:#123456}}",
                      "seg-reviewer", "light")


# 能让浏览器去取外部内容或跳走的标签；样式里的 url()/@import 另查。
EXTERNAL_TAGS = r"(?i)<(script|link|img|iframe|frame|a|source|video|audio|track|embed|object|form|base|svg|use|image|input\s+[^>]*type=.?image)\b"


class NoExternalReferences(unittest.TestCase):
    def check(self, html):
        self.assertEqual(re.findall(r"(?:https?:)?//[A-Za-z0-9]", html), [],
                         "页面不能引用外部地址；样式和内容都要内联进页面")
        self.assertNotRegex(html, EXTERNAL_TAGS)
        self.assertNotRegex(html, r'(?i)<meta[^>]*http-equiv')
        self.assertNotRegex(html, r"(?i)<[^>]*\b(href|src|srcset|action|formaction|poster|data)\s*=")
        self.assertNotRegex(html, r"(?i)url\(|@import")

    def test_sample_page_references_no_external_address(self):
        self.check(page())

    def test_sia_board_output_references_no_external_address(self):
        self.check(run_entry("board").stdout)

    def test_sia_board_with_odd_version_data_references_no_external_address(self):
        versions = [{"version": 2, "summary": "<a href=x>x</a><img src=y>", "installed_at": "2026-01-02"}]
        self.check(run_entry("board", versions=versions).stdout)


class Command(unittest.TestCase):
    def test_real_versions_newest_first_and_before_samples(self):
        versions = [{"version": 1, "installed_at": "2026-01-01T00:00:00+08:00", "summary": "旧"},
                    {"version": 2, "installed_at": "2026-02-01T00:00:00+08:00", "summary": "新"}]
        out = run_entry("board", versions=versions).stdout
        done = out[out.index('class="pane p-done"'):]
        self.assertLess(done.index("第 2 版"), done.index("第 1 版"))
        self.assertLess(done.index("第 1 版"), done.index("界面 1/8"))
        self.assertEqual(out.count('class="sample"'), 9)  # 示例：1 等回答 + 4 在做 + 3 做完 + 额度

    def test_version_without_number_does_not_say_none(self):
        for v in ({"summary": "x"}, {"version": None}, {"version": ""}, {"version": True}):
            with self.subTest(version=v):
                out = run_entry("board", versions=[v]).stdout
                self.assertIn("版本号暂时读不到", out)
                self.assertNotIn("None", out)

    def test_only_integer_versions_are_named(self):
        for n in (2, "2", " 3 "):
            with self.subTest(number=n):
                out = run_entry("board", versions=[{"version": n}]).stdout
                self.assertIn(f"第 {int(n)} 版", out)
        for n in ("v2", 2.0, "2.0", "²", "-1", [2], {}):
            with self.subTest(number=n):
                out = run_entry("board", versions=[{"version": n}]).stdout
                self.assertIn("版本号暂时读不到", out)
        self.assertNotIn("None", run_entry("versions", versions=[{"summary": "x"}]).stdout)

    def test_sia_board_outputs_page_with_real_versions_as_done(self):
        r = run_entry("board")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(r.stdout.startswith("<!DOCTYPE html>"))
        self.assertIn("第 1 版", r.stdout)
        self.assertIn("做完的（4）", r.stdout)

    def test_bad_version_data_is_reported_on_the_page(self):
        for versions, warning, has_version in [
            ([None], "有 1 条版本信息格式不对，没法列出来。", False),
            ("坏", "版本列表格式不对，没法列出来。", False),
            ([{"version": 1}, None, "坏"], "有 2 条版本信息格式不对，没法列出来。", True),
        ]:
            with self.subTest(versions=versions):
                r = run_entry("board", versions=versions)
                self.assertEqual(r.returncode, 0, r.stderr)
                self.assertTrue(r.stdout.startswith("<!DOCTYPE html>"))
                body = r.stdout.split("</style>", 1)[1]
                self.assertIn(warning, body)
                self.assertIn('class="sample"', body)
                self.assertEqual("第 1 版" in body, has_version)

    def test_sia_board_works_without_version_data(self):
        r = run_entry("board", data={})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("等你决定", r.stdout)
        self.assertNotIn("格式不对", r.stdout)


if __name__ == "__main__":
    unittest.main()
