"""Check that readers can find product terms and their existing names."""

from pathlib import Path
import re
import unittest


class ProductVocabulary(unittest.TestCase):
    def test_terms_and_existing_names(self):
        glossary = Path(__file__).resolve().parents[2] / "GLOSSARY.md"
        section = glossary.read_text(encoding="utf-8").partition("## 产品词汇\n")[2]
        self.assertTrue(section, "在 GLOSSARY.md 中加入产品词汇一节")
        definitions = dict(re.findall(
            r"^\*\*([^\n]+?)\*\*：([\s\S]*?)(?=^\*\*[^\n]+?\*\*：|^#|\Z)",
            section,
            re.MULTILINE,
        ))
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
        for term, names in existing_names.items():
            with self.subTest(term=term):
                self.assertIn(term, definitions)
                for name in names:
                    self.assertIn(f"**{name}**", definitions[term])
