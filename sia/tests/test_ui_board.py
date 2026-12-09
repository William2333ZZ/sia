"""看板页面渲染器（sia/ui/board.py）和 `sia board` 命令的检查。"""

import re
import unittest
from datetime import datetime, timedelta, timezone

from sia.tests.test_commands import run_entry
from sia.ui import board


COLOR_PROPS = ("background", "background-color")


def css_rules(css):
    """按出现顺序列出样式规则：[(选择器列表, {属性: 值})]。at-rule（如 @media）只当外壳，里面的规则照列。"""
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    rules = []
    for m in re.finditer(r"([^{}]+)\{([^{}]*)\}", css):
        decls = {}
        for d in m.group(2).split(";"):
            if ":" in d:
                k, v = d.split(":", 1)
                decls[k.strip().lower()] = re.sub(r"\s*!important\s*$", "", v.strip())
        rules.append(([s.strip() for s in m.group(1).split(",")], decls))
    return rules


def applies(selector, theme):
    """这条选择器在 theme（"light" 或 "dark"）下会不会生效：
    [data-theme="x"] 只在 x 主题生效，:not([data-theme="x"]) 在 x 以外的主题生效；没写主题的两边都生效。"""
    for x in re.findall(r':not\(\[data-theme="?(\w+)"?\]\)', selector):
        if x == theme:
            return False
    plain = re.sub(r':not\(\[data-theme="?\w+"?\]\)', "", selector)
    return all(x == theme for x in re.findall(r'\[data-theme="?(\w+)"?\]', plain))


def theme_vars(css, theme):
    """某个主题（"light" 或 "dark"）下每个自定义属性的最终值；同名的后写覆盖先写。"""
    out = {}
    for selectors, decls in css_rules(css):
        if any(s.startswith(":root") and applies(s, theme) for s in selectors):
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
    """选择器最后一段是不是落在 .cls 上。"""
    last = re.split(r"[\s>+~]+", selector.strip())[-1]
    return re.search(rf"\.{re.escape(cls)}(?![\w-])", last) is not None


def css_prop(css, cls, props, theme):
    """.cls 在 theme 主题下这些属性里最后写的那一条（后写覆盖先写）的值；没有就是 None。"""
    found = None
    for selectors, decls in css_rules(css):
        if any(hits(s, cls) and applies(s, theme) for s in selectors):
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


def marker_geometry(css, width):
    """“现在”标记相对 left 的 (左偏移, 实际宽度)，单位 px；width 是轴宽。
    算 width、border、padding（border-box：边框和内边距撑大宽度）、margin、transform:translateX；
    碰到不认识的属性直接报错，免得新写法悄悄绕过检查。两个主题都算，取偏移加宽度更大的。"""
    worst = None
    for theme in ("light", "dark"):
        props = {}
        for selectors, decls in css_rules(css):
            if any(hits(s, "now") and applies(s, theme) for s in selectors):
                for k, v in decls.items():
                    props.pop(k, None)  # 后写的排后面
                    props[k] = v
        offset, extra, explicit = 0.0, 0.0, 0.0
        for k, v in props.items():
            if k in ("background", "background-color", "right", "border-style", "border-color"):
                continue
            if k == "width":
                explicit = css_length(v, width)
            elif k == "margin-left":
                offset = css_length(v, width)
            elif k == "margin":
                parts = v.split()
                offset = css_length(parts[3 if len(parts) == 4 else (1 if len(parts) > 1 else 0)], width)
            elif k == "transform":
                m = re.fullmatch(r"translatex\((.+)\)", v.strip().lower())
                assert m, f".now 上算不了的 transform：{v}"
                offset += css_length(m.group(1), width)
            elif re.fullmatch(r"(border|padding)(-(left|right))?(-width)?", k):
                side = re.fullmatch(r"(?:border|padding)(?:-(left|right))?(?:-width)?", k).group(1)
                vals = [css_length(x, width) for x in v.split() if re.match(r"[\d.]", x)]
                if not vals:
                    continue
                if side:
                    extra += vals[0]
                else:  # 简写：1–4 个值，取左右两边；border: 只有一个宽度
                    left, right = {1: (0, 0), 2: (1, 1), 3: (1, 1), 4: (3, 1)}[len(vals)]
                    extra += vals[left] + vals[right]
            else:
                raise AssertionError(f".now 上有没算过的属性：{k}")
        got = (offset, max(explicit, extra))
        if worst is None or sum(got) > sum(worst):
            worst = got
    return worst


def marker_overshoot(css, inline_left, width):
    """“现在”标记右缘超出轴右缘多少像素（<=0 就是没出框）。left 用行内的值，其余按样式里最终生效的。"""
    offset, marker_w = marker_geometry(css, width)
    return css_length(inline_left, width) + offset + marker_w - width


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

    def test_overflow_check_counts_border_padding_transform(self):
        css = page_css()
        left = "min(100%, calc(100% - 2px))"
        self.assertEqual(marker_geometry(css, 300), (0.0, 2.0))
        self.assertEqual(marker_geometry(css + ".now{border-left:5px solid red}", 300), (0.0, 5.0))
        self.assertEqual(marker_geometry(css + ".now{padding:0 4px}", 300), (0.0, 8.0))
        self.assertEqual(marker_geometry(css + ".now{transform:translateX(3px)}", 300), (3.0, 2.0))
        self.assertEqual(marker_geometry(css + '[data-theme="dark"] .now{border-left:5px solid red}', 300),
                         (0.0, 5.0))
        for extra in (".now{border-left:5px solid red}", ".now{padding-left:6px;padding-right:6px}",
                      ".now{transform:translateX(3px)}"):
            with self.subTest(extra=extra):
                self.assertGreater(marker_overshoot(css + extra, left, 300), 0)
        with self.assertRaises(AssertionError):
            marker_geometry(css + ".now{outline:3px solid red}", 300)
        with self.assertRaises(AssertionError):
            marker_geometry(css + ".now{transform:rotate(3deg)}", 300)

    def test_segment_without_start_is_not_invented(self):
        html = board.render({"working": [{"name": "x", "timeline": [{"who": "writer", "minutes": 5}]}]})
        self.assertIn("时间线：暂时读不到", html)
        self.assertNotIn("left:", html.split("</style>")[1])


class TimeZone(unittest.TestCase):
    def test_clock_follows_the_data_timezone_not_the_machine(self):
        tz = timezone(timedelta(hours=13))  # 与任何常见本机时区都不同
        start = datetime(2026, 12, 9, 9, 0, tzinfo=tz)
        html = board.render({"now": start + timedelta(minutes=30), "working": [
            {"name": "x", "timeline": [{"who": "writer", "start": start, "minutes": 60}]}]})
        body = html.split("</style>")[1]
        self.assertIn("<span>09:00</span><span>10:00</span>", body)
        self.assertIn("现在 09:30", body)
        self.assertIn("写，09:00–10:00", body)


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

    def test_color_check_is_per_theme(self):
        css = page_css()
        # 深色专用规则不能盖掉浅色主题的撞色
        clash = css + '.seg-reviewer{background:var(--warning)}[data-theme="dark"] .seg-reviewer{background:#123456}'
        self.assertEqual(css_color(clash, "seg-reviewer", "light"), warning_color(css, "light"))
        self.assertEqual(css_color(clash, "seg-reviewer", "dark"), "#123456")
        # 只对一个主题写的规则不影响另一个主题
        for theme, other, sel in (("dark", "light", '[data-theme="dark"]'), ("light", "dark", '[data-theme="light"]'),
                                  ("dark", "light", ':root:not([data-theme="light"])')):
            with self.subTest(sel=sel):
                only = css + sel + " .seg-reviewer{background:#abcdef}"
                self.assertEqual(css_color(only, "seg-reviewer", theme), "#abcdef")
                self.assertEqual(css_color(only, "seg-reviewer", other), css_color(css, "seg-reviewer", other))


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
