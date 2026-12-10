"""Check that readers can find product terms and their existing names."""

from pathlib import Path
import re
import unittest


def parse_definitions(section):
    """Map each bold term to its text; accept full- or half-width colons."""
    return dict(re.findall(
        r"^\*\*([^\n]+?)\*\*[：:]([\s\S]*?)(?=^\*\*[^\n]+?\*\*[：:]|^#|\Z)",
        section,
        re.MULTILINE,
    ))


class ProductVocabulary(unittest.TestCase):
    def test_parser_accepts_both_colons(self):
        text = "**Agency**:\n整个部门，**SIA**。\n\n**Line**：一条线。\n"
        definitions = parse_definitions(text)
        self.assertEqual(set(definitions), {"Agency", "Line"})
        self.assertIn("**SIA**", definitions["Agency"])
        self.assertNotIn("一条线", definitions["Agency"])

    def test_missing_term_still_detected(self):
        definitions = parse_definitions("**Line**:\n一条线。\n")
        self.assertNotIn("Agency", definitions)

    def test_seat_layout_matches_decider_facts(self):
        text = (Path(__file__).resolve().parents[2] / "GLOSSARY.md").read_text(
            encoding="utf-8")
        section = text.partition("## 产品词汇\n")[2]
        self.assertTrue(section)
        current_line = section.partition("### 当前的 Line")[2]
        self.assertTrue(current_line)
        current_line = re.split(r"^#", current_line, maxsplit=1, flags=re.MULTILINE)[0]
        self.assertNotIn("Capacity 4", current_line)
        seat = parse_definitions(section)["席位（seat）"]
        for needle in ("slots", "其余 7 个归 SIA", "Codex"):
            self.assertIn(needle, seat)
        self.assertIn("0027-agencies-and-seats.md", text)

    def test_capacity_means_plan_quota_not_run_limit(self):
        root = Path(__file__).resolve().parents[2]
        section = (root / "GLOSSARY.md").read_text(
            encoding="utf-8").partition("## 产品词汇\n")[2]
        capacity = parse_definitions(section)["Capacity"]
        self.assertIn("套餐的额度", capacity)
        self.assertIn("席位数", capacity)
        self.assertNotIn("Run 数量上限", capacity)
        product = (root / "docs" / "product.md").read_text(encoding="utf-8")
        self.assertNotIn("由 Capacity 决定", product)

    def test_terms_and_existing_names(self):
        glossary = Path(__file__).resolve().parents[2] / "GLOSSARY.md"
        section = glossary.read_text(encoding="utf-8").partition("## 产品词汇\n")[2]
        self.assertTrue(section, "在 GLOSSARY.md 中加入产品词汇一节")
        definitions = parse_definitions(section)
        existing_names = {
            "Agency": ("SIA",),
            "Line": (),
            "Station": ("动手方", "把关方"),
            "Workflow": ("编排方案",),
            "Agent": ("智能体",),
            "Kernel": ("受保护的内核",),
            "Order": ("需求",),
            "Deliverable": ("成品",),
            "Run": ("尝试",),
            "Capacity": ("工位数",),
            "Line designer": (),
            "Requester": ("需求方",),
        }
        for term, needles in {
            "Agency": ("ADR-0027", "用户还没有对“项目也叫 Agency”表态"),
            "席位（seat）": ("seat", "slot", "ADR-0027"),
            "产线": (
                "我现在需要看一下 产线的进展（不叫席位）",
                "2026-12-10",
                "决定方的理解",
                "**Line**",
            ),
        }.items():
            with self.subTest(term=term):
                self.assertIn(term, definitions)
                for needle in needles:
                    self.assertIn(needle, definitions[term])
        for term, names in existing_names.items():
            with self.subTest(term=term):
                self.assertIn(term, definitions)
                for name in names:
                    self.assertIn(f"**{name}**", definitions[term])
