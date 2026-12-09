"""看板页面渲染器（sia/ui/board.py）和 `sia board` 命令的检查。"""

import re
import unittest
from datetime import datetime, timedelta, timezone

from sia.tests.test_commands import run_entry
from sia.ui import board


def css_length(expr, width):
    """把 left 的写法（百分比、px、calc、min）算成像素；容器宽 width 像素。"""
    expr = expr.strip()
    expr = re.sub(r"([\d.]+)%", lambda m: f"({m.group(1)}*{width}/100)", expr)
    expr = re.sub(r"([\d.]+)px", r"\1", expr).replace("calc", "")
    assert re.fullmatch(r"[\d.\s()+\-*/,min]*", expr), expr
    return eval(expr, {"min": min})


def css_rules(css, theme):
    """按出现顺序给出对 theme（light/dark）生效的 (选择器, {属性: 值})。
    选择器里带 [data-theme="x"] 的只在 x 主题生效；@media 里的规则不算。"""
    rules = []
    css = css.split("<style>")[-1]
    css = re.sub(r"@media[^{]*\{(?:[^{}]*\{[^{}]*\})*[^{}]*\}", "", css)
    for sel, body in re.findall(r"([^{}]+)\{([^{}]*)\}", css):
        sel = sel.strip()
        if sel.startswith("@") or "@media" in sel:
            continue
        decls = {k.strip(): v.strip() for k, v in re.findall(r"([\w-]+)\s*:\s*([^;]+)", body)}
        for one in sel.split(","):
            one = one.strip()
            themes = re.findall(r'\[data-theme="?(\w+)"?\]', one)
            if all(t == theme for t in themes):
                rules.append((one, decls))
    return rules


def css_prop(css, cls, prop, theme="light"):
    """cls 这个类在 theme 主题里 prop 的最终值（后写的盖前面的；只看以该类结尾的选择器）。"""
    value = None
    for sel, decls in css_rules(css, theme):
        if re.search(r"\." + re.escape(cls) + r"$", sel) and prop in decls:
            value = decls[prop]
    return value


def theme_vars(css, theme):
    """theme 主题里每个 --变量 的最终值。"""
    out = {}
    for sel, decls in css_rules(css, theme):
        if sel.startswith(":root"):
            out.update({k: v for k, v in decls.items() if k.startswith("--")})
    return out


def css_color(css, cls, theme="light"):
    """某个类在 theme 主题里 background 的最终颜色值（展开 var()，统一成小写无空格）。"""
    value = css_prop(css, cls, "background", theme)
    var = re.fullmatch(r"var\((--[\w-]+)\)", value.replace(" ", ""))
    if var:
        value = theme_vars(css, theme)[var.group(1)]
    return re.sub(r"\s+", "", value).lower()


def px(value):
    m = re.fullmatch(r"(-?[\d.]+)(px)?", value.strip())
    assert m and (m.group(2) or float(m.group(1)) == 0), f"算不了的长度：{value}"
    return float(m.group(1))


def marker_geometry(css):
    """“现在”标记相对 left 的 (左偏移, 实际宽度)，单位 px。
    算 width、border、padding（border-box，边框和内边距撑大宽度）、margin-left、transform:translateX；
    碰到不认识的属性直接报错，免得新写法悄悄绕过检查。"""
    props = {}
    for theme in ("light", "dark"):
        for sel, decls in css_rules(css, theme):
            if re.search(r"(^|\s)\.now$", sel):
                props.update(decls)
    edge = lambda p: re.fullmatch(r"(border|padding)(-(left|right))?(-width)?", p)
    known = {"width", "background", "margin-left", "transform", "border-style", "border-color"}
    for k in props:
        assert k in known or edge(k), f".now 上有没算过的属性：{k}"
    extra = 0.0
    for k, v in props.items():
        m = edge(k)
        if not m:
            continue
        vals = [px(x) for x in v.split() if re.match(r"-?[\d.]", x)]
        if m.group(3):
            extra += vals[0] if vals else 0
        elif vals:  # 简写：1–4 个值，取左右两边
            left, right = {1: (0, 0), 2: (1, 1), 3: (1, 1), 4: (3, 1)}[len(vals)]
            extra += vals[left] + vals[right]
    width = max(px(props["width"]), extra)
    offset = px(props.get("margin-left", "0"))
    if "transform" in props:
        m = re.fullmatch(r"translatex\(([^)]+)\)", props["transform"].replace(" ", "").lower())
        assert m, f"算不了的 transform：{props['transform']}"
        offset += px(m.group(1))
    return offset, width


def page():
    return board.render(board.sample_board())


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
        html = page()
        offset, marker_w = marker_geometry(html.split("</style>")[0])
        for row in self.rows():
            style = re.search(r'class="now" style="left:([^"]*)"', row).group(1)
            for width in (200, 360, 1000):
                self.assertLessEqual(css_length(style, width) + offset + marker_w, width + 1e-9)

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
        css = page().split("</style>")[0]
        self.assertNotIn("text-overflow", css)
        self.assertNotRegex(css, r"\.name\{[^}]*nowrap")

    def test_reviewer_color_is_not_the_warning_color(self):
        css = page().split("</style>")[0]
        for theme in ("light", "dark"):
            warning = theme_vars(css, theme)["--warning"].lower()
            self.assertNotEqual(css_color(css, "seg-reviewer", theme), css_color(css, "dot-alert", theme))
            self.assertNotEqual(css_color(css, "seg-reviewer", theme), warning)

    def test_color_check_is_per_theme(self):
        css = page().split("</style>")[0]
        dark_only = css + '[data-theme="dark"] .seg-reviewer{background:#123456}'
        self.assertEqual(css_color(dark_only, "seg-reviewer", "dark"), "#123456")
        # 深色专用规则不能盖掉浅色主题的撞色
        clash = css + '.seg-reviewer{background:var(--warning)}[data-theme="dark"] .seg-reviewer{background:#123456}'
        self.assertEqual(css_color(clash, "seg-reviewer", "light"), "#845000")
        self.assertEqual(css_color(clash, "seg-reviewer", "dark"), "#123456")
        light_only = css + '[data-theme="light"] .seg-reviewer{background:#abcdef}'
        self.assertEqual(css_color(light_only, "seg-reviewer", "dark"), css_color(css, "seg-reviewer", "dark"))

    def test_marker_geometry_counts_border_padding_transform(self):
        css = page().split("</style>")[0]
        self.assertEqual(marker_geometry(css), (0.0, 2.0))
        self.assertEqual(marker_geometry(css + ".now{border-left:5px solid red}"), (0.0, 5.0))
        self.assertEqual(marker_geometry(css + ".now{padding:0 4px}"), (0.0, 8.0))
        self.assertEqual(marker_geometry(css + ".now{transform:translateX(3px)}"), (3.0, 2.0))
        with self.assertRaises(AssertionError):
            marker_geometry(css + ".now{outline:3px solid red}")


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
