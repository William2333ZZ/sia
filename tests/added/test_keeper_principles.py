"""Order #1231: the keeper gets two of pstack's rules also when it is a model without tools.

The question the Kernel sends a model itself (keeper.messages) holds both principles whole in the system message, in
order, after the kickoff and before policy.md; the kickoff says what they are for and that policy.md wins.
"""

import tempfile
import unittest
from pathlib import Path

from kernel import keeper, launcher

FIX = "skills/principle-fix-root-causes/SKILL.md"
PREMIRE = "skills/principle-attack-the-premise/SKILL.md"


class KeeperPrinciples(unittest.TestCase):
    def test_both_principles_are_whole_between_the_kickoff_and_the_policy(self):
        copy = launcher.PLUGINS["pstack"].copy
        fix = (copy / FIX).read_text(encoding="utf-8")
        premise = (copy / PREMIRE).read_text(encoding="utf-8")
        policy = keeper.POLICY_FILE.read_text(encoding="utf-8")
        with tempfile.TemporaryDirectory() as d:
            materials = Path(d)
            (materials / "policy.md").write_text(policy, encoding="utf-8")
            (materials / "status.md").write_text("# status\n", encoding="utf-8")
            rules = keeper.messages(keeper.Settings(), False, materials)[0]
        self.assertEqual(rules["role"], "system")
        content = rules["content"]
        kickoff = keeper.prompt(keeper.Settings(), False, asked=True)
        self.assertTrue(content.startswith(kickoff))
        parts = [
            kickoff,
            f"===== {FIX} =====\n\n{fix}",
            f"===== {PREMIRE} =====\n\n{premise}",
            f"===== policy.md =====\n\n{policy}",
        ]
        at = -1
        for part in parts:
            self.assertIn(part, content)
            found = content.index(part)
            self.assertGreater(found, at, "the texts stand in this order")
            at = found
        for words in ("pstack", "repairs", "policy.md wins where they differ"):
            self.assertIn(words, kickoff)


if __name__ == "__main__":
    unittest.main()
