"""The picking page is short and in English, and the rule numbers it gives match the check and the pages."""

import re
import unittest
from pathlib import Path

from sia import order
from sia.han import CJK
from sia.tests.test_order_picking import PICKING, judge, with_

ROOT = Path(__file__).resolve().parents[2]
PAGE = ROOT / "docs" / "agents" / "picking-work.md"
ORDER_FORMAT = ROOT / "docs" / "order-format.md"
TRIAGE_LABELS = ROOT / "docs" / "agents" / "triage-labels.md"
FIRST_FORM = "Picked by SIA: goal.md section 3 item 2"
SECOND_FORM = "(p1)#9452"


def page_text():
    return PAGE.read_text(encoding="utf-8")


def rules(text):
    """Top-level numbered rules of the page as {number: text}."""
    out = {}
    lines = text.splitlines()
    for i, ln in enumerate(lines):
        m = re.match(r"^(\d+)\. ", ln)
        if not m:
            continue
        body = [ln]
        for nxt in lines[i + 1:]:
            if re.match(r"^\d+\. ", nxt) or nxt.startswith("## "):
                break
            body.append(nxt)
        out[int(m.group(1))] = "\n".join(body)
    return out


class PageLanguage(unittest.TestCase):
    def test_no_chinese_but_the_two_forms(self):
        text = page_text()
        self.assertIn(FIRST_FORM, text)
        self.assertIn(SECOND_FORM, text)
        rest = text.replace(FIRST_FORM, "").replace(SECOND_FORM, "")
        self.assertEqual(CJK.findall(rest), [])

    def test_page_is_at_most_8500_bytes(self):
        self.assertLessEqual(len(page_text().encode("utf-8")), 8500)



class FormsWork(unittest.TestCase):
    def test_first_form_beginning_raw_request_is_accepted(self):
        item = order.goal_items()[(3, 2)]
        draft = with_(PICKING, raw_request=FIRST_FORM + " " + item)
        j = judge(draft)
        self.assertTrue(j.ok, j.explain())

    def test_second_class_reference_beginning_with_the_second_form_is_accepted(self):
        draft = with_(PICKING, serves="B2.8",
                      references=[{"ref": "#9452", "content": SECOND_FORM + " a fault described in the open Order."}])
        j = judge(draft)
        self.assertTrue(j.ok, j.explain())

    def test_quoting_planning_goal_md_is_refused(self):
        # The owner's goal text is not the repo's goal text: the repo's docs/goal.md adds a Chinese explanation.
        owner_text = "An Agent approves Orders; the owner is asked only for exceptions."
        rr = "Picked by SIA: planning/goal.md section 3 item 2 " + owner_text
        self.assertEqual(judge(with_(PICKING, raw_request=rr)).codes(), [order.GOAL_TEXT_MISMATCH], rr)
        self.assertEqual(judge(with_(PICKING, raw_request="Picked by SIA: planning/goal.md item 1")).codes(),
                         [order.NO_GOAL_REF])


class RuleNumbers(unittest.TestCase):
    def test_rules_are_numbered_from_one_without_a_gap(self):
        self.assertEqual(sorted(rules(page_text())), list(range(1, 15)))

    def test_every_rule_the_page_names_exists(self):
        text = page_text()
        found = rules(text)
        named = {int(n) for n in re.findall(r"rule (\d+)", text)}
        self.assertTrue(named)
        self.assertEqual(named - set(found), set())

    def test_order_format_names_the_right_rules(self):
        text = ORDER_FORMAT.read_text(encoding="utf-8")
        labels = next(ln for ln in text.splitlines() if ln.startswith("| `labels` |"))
        serves = next(ln for ln in text.splitlines() if ln.startswith("| `serves` |"))
        self.assertIn("rule 12", labels)
        self.assertIn("which item of section 3 the Order belongs to", serves)
        rules_by_number = rules(page_text())
        self.assertIn("kernel-line", rules_by_number[12])
        self.assertIn("p0", rules_by_number[5])
        self.assertIn("p1", rules_by_number[5])
        self.assertIn("p2", rules_by_number[5])

    def test_triage_labels_names_the_right_rules(self):
        text = TRIAGE_LABELS.read_text(encoding="utf-8")
        self.assertIn("rules 5 and 6", text)
        rules_by_number = rules(page_text())
        self.assertIn("priority", rules_by_number[5])
        self.assertIn("What comes first", rules_by_number[6])


class OwnerDecisions(unittest.TestCase):
    def test_rule_13_names_what_only_the_owner_decides(self):
        r13 = rules(page_text())[13]
        for phrase in ("safety limit", "money, accounts and credentials", "making something public",
                       "deleting what cannot be brought back"):
            self.assertIn(phrase, r13)

    def test_rule_4_and_rule_12_exclude_b3_and_b4_from_first_class(self):
        by_number = rules(page_text())
        self.assertIn("B3 and B4 belong to no item there", by_number[4])
        self.assertIn("not proposed as first class", by_number[4])
        self.assertIn("belongs to an item in section three", by_number[12])
        self.assertIn("belongs to no item in section three", by_number[12])
        self.assertIn("needs_kernel", by_number[12])
        self.assertNotIn("B3 or B4", page_text())


if __name__ == "__main__":
    unittest.main()
