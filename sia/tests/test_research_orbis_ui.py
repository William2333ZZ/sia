"""研究记录 docs/research/orbis-ui-absorption.md（工作项 #84）和拷进来的 sia/ui/tokens.css 的检查。

工作项要求：每条做法有出处；拷贝的文件保留 Orbis 的版权声明并在记录里列表；结构问题有明确建议；后续条目写明依赖和先后。
检查失败时按提示补全那一条。
"""

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
DOC = ROOT / "docs" / "research" / "orbis-ui-absorption.md"
TOKENS = ROOT / "sia" / "ui" / "tokens.css"
SOURCE = re.compile(r"`orbis:[\w./-]+`")


def sections(text, pattern):
    """按 `### <pattern>` 小节切开，返回 {编号: 小节正文}。"""
    out = {}
    for part in re.split(r"^### ", text, flags=re.M)[1:]:
        m = re.match(pattern, part.splitlines()[0])
        if m:
            out[m.group(1)] = part
    return out


def luminance(hex6):
    def channel(v):
        v /= 255
        return v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4
    r, g, b = (int(hex6[i:i + 2], 16) for i in (0, 2, 4))
    return 0.2126 * channel(r) + 0.7152 * channel(g) + 0.0722 * channel(b)


def contrast(a, b):
    hi, lo = sorted((luminance(a), luminance(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


def theme_blocks(css):
    """返回 (浅色, 深色) 两套令牌，各是 {名字: 值}。取手动指定的 data-theme 深色块和顶层浅色块。"""
    light = re.search(r"^:root \{(.*?)^\}", css, flags=re.S | re.M).group(1)
    dark = re.search(r'^:root\[data-theme="dark"\] \{(.*?)^\}', css, flags=re.S | re.M).group(1)
    parse = lambda body: dict(re.findall(r"--([\w-]+):\s*([^;]+);", body))
    return parse(light), parse(dark)


class ResearchRecord(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.text = DOC.read_text(encoding="utf-8")
        cls.findings = sections(cls.text, r"(D\d+) ")
        cls.items = sections(cls.text, r"条 (\d+)[：:]")

    def test_findings_exist_and_each_has_source_and_verdict(self):
        self.assertGreaterEqual(len(self.findings), 5, "至少要有几条界面做法（### D1 …）")
        for key, body in self.findings.items():
            with self.subTest(finding=key):
                for field in ("**做法**", "**出处**", "**SIA 现在**", "**结论**"):
                    self.assertIn(field, body, f"{key} 缺少 {field}")
                source = body.split("**出处**")[1].split("- **SIA 现在**")[0]
                self.assertRegex(source, SOURCE, f"{key} 的出处要写成 `orbis:仓库内路径`")

    def test_findings_are_ordered_by_number_without_gaps(self):
        numbers = [int(k[1:]) for k in self.findings]
        self.assertEqual(numbers, list(range(1, len(numbers) + 1)), "做法按价值排序，编号从 1 连续")

    def test_structure_question_has_a_recommendation_and_kernel_needs(self):
        for needle in ("**建议：", "sia/ui/", "需要内核开放什么", "手机上看进展和审批"):
            self.assertIn(needle, self.text, f"结构问题的回答缺少“{needle}”")

    def test_copy_table_lists_files_that_exist_with_origin_and_changes(self):
        section = self.text.split("## 四、拷进 SIA 的代码")[1].split("## 五、")[0]
        rows = [r for r in section.splitlines() if r.startswith("| `orbis:")]
        self.assertTrue(rows, "拷贝表至少要有一行：拿了哪个文件、放在哪、改了什么")
        for row in rows:
            cells = [c.strip() for c in row.strip("|").split("|")]
            self.assertEqual(len(cells), 3, f"拷贝表每行要有三列：{row[:40]}")
            target = re.search(r"`(sia/[\w./-]+)`", cells[1])
            self.assertTrue(target, f"第二列要写放在 SIA 的哪里：{row[:40]}")
            self.assertTrue((ROOT / target.group(1)).is_file(), f"{target.group(1)} 不存在")

    def test_items_are_numbered_from_one_and_say_owner_dependency_why_source(self):
        numbers = sorted(int(n) for n in self.items)
        self.assertEqual(numbers, list(range(1, len(numbers) + 1)))
        for number, body in self.items.items():
            with self.subTest(item=number):
                owner = re.search(r"- \*\*归属\*\*：(.+)", body)
                self.assertTrue(owner, f"条 {number} 缺少归属")
                self.assertRegex(owner.group(1), r"^(SIA 自己|\*\*内核\*\*)")
                for field in ("**依赖**", "**要什么**", "**为什么**", "**出处**"):
                    self.assertIn(field, body, f"条 {number} 缺少 {field}")

    def test_dependencies_only_point_to_earlier_items(self):
        for number, body in self.items.items():
            line = re.search(r"- \*\*依赖\*\*：(.+)", body).group(1)
            for dep in re.findall(r"条 (\d+)", line):
                with self.subTest(item=number, dep=dep):
                    self.assertLess(int(dep), int(number), f"条 {number} 只能依赖排在它前面的条")

    def test_kernel_items_do_not_name_kernel_files(self):
        for number, body in self.items.items():
            if re.search(r"- \*\*归属\*\*：\*\*内核\*\*", body):
                with self.subTest(item=number):
                    self.assertNotRegex(body, r"kernel/\w+\.py", f"条 {number} 只写要什么、为什么，不指内核文件")

    def test_item_sources_point_to_existing_findings(self):
        for number, body in self.items.items():
            for key in re.findall(r"\bD\d+\b", body.split("**出处**")[-1]):
                with self.subTest(item=number, finding=key):
                    self.assertIn(key, self.findings, f"条 {number} 引用了不存在的做法 {key}")

    def test_both_owners_appear(self):
        owners = [re.search(r"- \*\*归属\*\*：(.+)", b).group(1) for b in self.items.values()]
        self.assertTrue(any(o.startswith("SIA 自己") for o in owners))
        self.assertTrue(any(o.startswith("**内核**") for o in owners))


class CopiedTokens(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.css = TOKENS.read_text(encoding="utf-8")
        cls.light, cls.dark = theme_blocks(cls.css)

    def test_keeps_the_original_copyright_and_license_notice(self):
        head = self.css.split("*/")[0]
        for needle in ("Copyright (c) 2026 WGooold and Orbis contributors", "MIT License",
                       "Permission is hereby granted", "https://github.com/WGooold/Orbis"):
            self.assertIn(needle, head, f"拷贝来的文件头要保留“{needle}”（MIT 要求保留版权和许可声明）")

    def test_both_themes_define_the_same_semantic_names(self):
        names = ("surface-base", "surface-lift", "surface-top", "ink", "ink-muted", "ink-faint",
                 "accent", "on-accent", "success", "warning", "danger", "hairline")
        for name in names:
            self.assertIn(name, self.light, f"浅色缺 --{name}")
            self.assertIn(name, self.dark, f"深色缺 --{name}")

    def test_auto_dark_block_equals_manual_dark_block(self):
        css = TOKENS.read_text(encoding="utf-8")
        media = re.search(
            r'@media \(prefers-color-scheme: dark\) \{ :root:not\(\[data-theme="light"\]\) \{(.*?)^\} \}',
            css, flags=re.S | re.M,
        )
        self.assertTrue(media, "找不到 @media (prefers-color-scheme: dark) 那块深色值")
        parse = lambda body: dict(re.findall(r"--([\w-]+):\s*([^;]+);", body))
        self.assertEqual(
            parse(media.group(1)), theme_blocks(css)[1],
            '跟随系统的深色块和 :root[data-theme="dark"] 块必须一致；改一块要同步改另一块',
        )

    def test_text_and_status_colors_are_readable_on_the_base_surface(self):
        for label, theme in (("浅色", self.light), ("深色", self.dark)):
            base = theme["surface-base"].lstrip("#")
            for name in ("ink", "ink-muted", "accent", "success", "warning", "danger"):
                with self.subTest(theme=label, color=name):
                    ratio = contrast(theme[name].lstrip("#"), base)
                    self.assertGreaterEqual(ratio, 4.5, f"{label}的 --{name} 在底色上对比度 {ratio:.1f}，低于 4.5，读不清")

    def test_orbis_specific_parts_were_removed(self):
        for gone in ("--agent-", "--raised-", "--inset-", "data-ob=", "sage", "cinema-site"):
            self.assertNotIn(gone, self.css, f"{gone} 是 Orbis 自己的东西（品牌色/拟物阴影/演示选择器），SIA 不要")

    def test_braces_balance(self):
        self.assertEqual(self.css.count("{"), self.css.count("}"))


if __name__ == "__main__":
    unittest.main()
