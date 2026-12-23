"""docs/product.md 里写到的文件和 sia 命令必须真实存在，三节必须齐全。"""

from pathlib import Path
import re
import unittest

from sia import commands, lines

ROOT = Path(__file__).resolve().parents[2]
DOC = ROOT / "docs" / "product.md"
LINES_SUBCOMMANDS = {"check", "new"}


class ProductDoc(unittest.TestCase):
    def setUp(self):
        self.assertTrue(DOC.is_file(), "写 docs/product.md")
        self.text = DOC.read_text(encoding="utf-8")

    def test_three_parts_present(self):
        heads = re.findall(r"^## (.+)$", self.text, re.MULTILINE)
        for part in ("给 Requester", "给 Line designer", "现在做到哪了"):
            self.assertTrue(any(part in h for h in heads), f"缺少一节：{part}")
        status = self.text.partition("## 三、现在做到哪了")[2]
        for col in ("已经能用", "做了但还没接上实际运行", "还没做"):
            self.assertIn(f"### {col}", status)

    def test_referenced_paths_exist(self):
        links = re.findall(r"\]\(([^)#]+)\)", self.text)
        spans = re.findall(r"`([^`\s]+/[^`\s]+)`", self.text)
        paths = [DOC.parent / link for link in links] + [ROOT / s for s in spans]
        self.assertTrue(paths)
        for p in paths:
            self.assertTrue(p.exists(), f"文中提到的路径不存在：{p}")

    def test_sia_commands_exist(self):
        found = re.findall(r"`sia ([a-z]+)(?: ([a-z][\w-]*))?", self.text)
        self.assertTrue(found)
        for name, sub in found:
            self.assertIn(name, commands.COMMANDS, f"文中的命令 sia {name} 不存在")
        used = {(n, s) for n, s in found if n == "lines" and s in LINES_SUBCOMMANDS}
        self.assertEqual(used, {("lines", "check"), ("lines", "new")})

    def test_order_judge_not_listed_as_working(self):
        # 真实入口没有命令调用 Order 判断，不能写在“已经能用”里
        self.assertNotIn("order", commands.COMMANDS)
        status = self.text.partition("## 三、现在做到哪了")[2]
        working = status.partition("### 已经能用")[2].partition("###")[0]
        unwired = status.partition("### 做了但还没接上实际运行")[2].partition("###")[0]
        self.assertNotIn("Order", working)
        self.assertIn("sia.order.judge", unwired)

    def test_limit_overrun_disclosed(self):
        self.assertNotIn("不会悄悄超支", self.text)
        self.assertIn("留出余量", self.text.partition("### Kernel")[0])
        self.assertIn("留出余量", self.text.partition("### Kernel")[2])

    def test_product_delivery_stations_are_real(self):
        text, code = lines.render_one("product-delivery")
        self.assertEqual(code, 0)
        shown = re.findall(r"^第 \d 站：(\S+)$", self.text, re.MULTILINE)
        real = re.findall(r"^第 \d 站：(\S+)$", text, re.MULTILINE)
        self.assertEqual(shown, real)


if __name__ == "__main__":
    unittest.main()
