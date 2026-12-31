"""#365: rule gaps found by the real triage benchmark are written down and pinned."""

import json
from pathlib import Path
import unittest

from sia.tests.test_decision_policy import policy_rules

ROOT = Path(__file__).resolve().parents[2]
ROLE = (ROOT / "docs/agents/triage-role.md").read_text(encoding="utf-8")
CASES = json.loads(
    (Path(__file__).parent / "decision_cases.json").read_text(encoding="utf-8")
)["cases"]
NAMED = (55, 80, 87, 233, 250, 269, 270, 293, 299, 303)


def cases_for(num):
    out = []
    for c in CASES:
        parts = c["items"].replace("、", "/").split("/")
        if f"#{num}" in [p.strip() for p in parts]:
            out.append(c)
    return out


def first_bullet(rule):
    return policy_rules()[rule].split("**Why**", 1)[0]


class RuleAvsG(unittest.TestCase):
    def test_a_has_reachability_and_priority(self):
        a = first_bullet("A")
        for w in ("reachable in the real workflow", "rule G does not apply", "read in two ways",
                  "changed together the next time that feature is touched",
                  "unreachable in the real workflow", "more rigorous", "escalate"):
            self.assertIn(w, a)

    def test_g_has_four_kinds_of_waiting(self):
        g = first_bullet("G")
        self.assertIn("recognises only four kinds", g)
        self.assertNotIn("recognises only two kinds", g)
        for w in ("an existing work item", "三、当前阶段的唯一优先",
                  "escalate", "rule L",
                  "docs/goal.md", "does not affect what is being done"):
            self.assertIn(w, g)

    def test_opening_fact(self):
        head = ROLE.split("## The answer", 1)[0]
        for w in ("costs one Run", "review and checks", "leaves a fault in place",
                  "goes to a person"):
            self.assertIn(w, head)
        self.assertIn("Rule L", ROLE)


if __name__ == "__main__":
    unittest.main()
