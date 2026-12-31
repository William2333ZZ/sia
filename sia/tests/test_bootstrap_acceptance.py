"""docs/bootstrap-acceptance.md: what programs and readers rely on.

Each number appears once and in order; each living condition has its title, how-to-check and a Now state that
sia/bootstrap_check.py reads; the sections at the top name conditions that exist; each group has one condition
that only a real run can meet.
"""

import json
import re
import unittest
from pathlib import Path

from sia import bootstrap_check as bc
from sia import order
from sia.han import IDEOGRAPHS

ROOT = Path(__file__).resolve().parents[2]
TEXT = (ROOT / "docs" / "bootstrap-acceptance.md").read_text(encoding="utf-8")
GROUPS = list(range(1, 11))
REAL_ONLY_HEADING = "只能靠真实运行满足的条件"
REPO_HEADING = "Conditions a change to a file can meet"
GROUPS_HEADING = "Groups and the goal items"
CLOSING_HEADING = "Closing the loop"
STATE_WORDS = ("met", "not met", "cannot check")


def section(heading):
    return TEXT.split("## " + heading, 1)[1].split("\n## ", 1)[0]


def conditions():
    """[(id, group, number, title, line)] for every bullet, void included."""
    out = []
    for m in re.finditer(r"^- \*\*(B(\d+)\.(\d+)) (.*?)\*\*", TEXT, re.MULTILINE):
        line = TEXT[m.start():].split("\n", 1)[0]
        out.append((m.group(1), int(m.group(2)), int(m.group(3)), m.group(4), line))
    return out


def live(items):
    return [c for c in items if not bc.is_void_title(c[3])]


def now(line):
    return line.rsplit("Now:", 1)[1]


class BootstrapAcceptance(unittest.TestCase):
    def test_ids_unique_consecutive_and_in_order(self):
        items = conditions()
        ids = [c[0] for c in items]
        self.assertEqual(len(ids), len(set(ids)))
        for g in GROUPS:
            group = [c for c in items if c[1] == g]
            self.assertEqual([c[2] for c in group], list(range(1, len(group) + 1)), f"B{g}")
        self.assertEqual(ids, sorted(ids, key=lambda c: (int(c.split(".")[0][1:]), int(c.split(".")[1]))))
        self.assertEqual(sorted({c[1] for c in items}), GROUPS)

    def test_living_condition_has_three_parts_and_a_readable_state(self):
        recorded = bc.recorded_now(TEXT)
        for cid, _, _, title, line in conditions():
            self.assertIn(cid, recorded, cid)
            if bc.is_void_title(title):
                self.assertEqual(now(line).strip(), "void.", cid)
                continue
            self.assertIn("How to check:", line, cid)
            self.assertIn("Now:", line, cid)
            state = now(line).split(".", 1)[0].strip()
            self.assertIn(state, STATE_WORDS, cid)
            if state != "met":
                self.assertIn("missing", now(line).split(". ", 1)[1].split(". ", 1)[0].lower(), cid)
        self.assertEqual([cid for cid, title in bc.parse(TEXT) if cid not in recorded], [])

    def test_every_void_condition_stays_one_line_with_what_took_its_place(self):
        for cid, _, _, title, line in conditions():
            if bc.is_void_title(title):
                self.assertRegex(title, r"^Void: \S", cid)
                self.assertNotIn("How to check:", line, cid)

    def test_each_group_has_3_to_6_and_ends_end_to_end(self):
        repo = set(re.findall(r"B\d+\.\d+", section(REPO_HEADING)))
        for g in GROUPS:
            alive = [c for c in live(conditions()) if c[1] == g and c[0] not in repo]
            self.assertTrue(3 <= len(alive) <= 6, f"B{g}")
            self.assertIn("End to end:", alive[-1][3], f"B{g}")

    def test_top_sections_name_conditions_that_exist(self):
        ids = {c[0] for c in conditions()}
        real = section(REAL_ONLY_HEADING)
        named = set(re.findall(r"B\d+\.\d+", real))
        self.assertTrue(named)
        self.assertEqual(named - ids, set())
        self.assertIn("C1", real)
        self.assertEqual(order.real_run_only_conditions(), named)
        repo = section(REPO_HEADING)
        repo_named = set(re.findall(r"B\d+\.\d+", repo))
        self.assertEqual(repo_named - ids, set())
        self.assertTrue(repo_named)
        self.assertFalse(repo_named & named)
        self.assertLess(TEXT.index("## " + REAL_ONLY_HEADING), TEXT.index("## " + REPO_HEADING))
        self.assertLess(TEXT.index("## " + REPO_HEADING), TEXT.index("## B1 "))

    def test_each_group_has_one_condition_only_a_real_run_can_meet(self):
        real = set(re.findall(r"B\d+\.\d+", section(REAL_ONLY_HEADING)))
        for g in GROUPS:
            alive = live([c for c in conditions() if c[1] == g])
            e2e = [c[0] for c in alive if "End to end:" in c[3]]
            self.assertEqual(len(e2e), 1, f"B{g}")
            self.assertIn(e2e[0], real, f"B{g}")

    def test_mapping_names_every_group_and_goal_item(self):
        mapping = section(GROUPS_HEADING)
        for g in GROUPS:
            self.assertRegex(mapping, rf"B{g}(?!\d)")
        for n in range(1, 8):
            self.assertRegex(mapping, rf"(?i)item {n}\b")
        self.assertIn("It also improves itself the same way", mapping)

    def test_closing_section_keeps_c1(self):
        closing = section(CLOSING_HEADING)
        self.assertIn("C1", closing)
        self.assertIn("**Now (C1): not met.**", closing)
        for g in GROUPS:
            e2e = [c[0] for c in live([c for c in conditions() if c[1] == g]) if "End to end:" in c[3]][0]
            self.assertIn(e2e, closing)

    def test_bootstrap_check_counts_the_same_conditions(self):
        out, code = bc.run(ROOT / "docs" / "bootstrap-acceptance.md", ROOT, True)
        self.assertEqual(code, 1)
        data = json.loads(out)
        self.assertEqual([c["id"] for c in data["conditions"]], [c[0] for c in conditions() if not bc.is_void_title(c[3])])
        self.assertEqual(data["total"]["total"], 59)
        self.assertEqual(data["total"]["met"], 52)
        met = [c["id"] for c in data["conditions"] if c["recorded_ok"] or c["status"] == bc.OK]
        self.assertEqual(len(met), 52)

    def test_file_is_english_except_the_one_heading(self):
        chinese = [ln for ln in TEXT.splitlines() if IDEOGRAPHS.search(ln)]
        self.assertEqual(chinese, ["## " + REAL_ONLY_HEADING])
        self.assertLess(len(TEXT.encode("utf-8")), 32000)

    def test_void_condition_with_english_title_is_refused_as_serves(self):
        text = "- **B1.1 Void: replaced by B1.2** Now: void.\n- **B1.2 A thing.** How to check: x. Now: met.\n"
        conds = order.acceptance_conditions(text)
        self.assertEqual(conds, {"B1.1": True, "B1.2": False})
        self.assertEqual(bc.parse(text), [("B1.2", "A thing.")])
        draft = {"source": "picking", "status": "draft", "serves": "B1.1"}
        reasons = order.judge(draft, lines={"default"}, goal="", conditions=conds, real_only=set())
        self.assertIn(order.SERVES_VOID, [r.code for r in reasons.reasons])


if __name__ == "__main__":
    unittest.main()
