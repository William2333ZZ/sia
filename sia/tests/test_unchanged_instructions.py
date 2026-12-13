"""#828, criterion 4: instructions for packaged Lines, and for the later turns of a Line package, are what they
were before the change.
The saved file was written on the commit before #828; see gen_unchanged_instructions.py."""

import json
import unittest

from sia.tests import gen_unchanged_instructions as gen


class UnchangedInstructions(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.saved = json.loads(gen.FILE.read_text(encoding="utf-8"))
        cls.built = gen.build()

    def test_every_saved_case_is_byte_for_byte_the_same(self):
        self.assertEqual(sorted(self.built), sorted(self.saved))
        for name, was in self.saved.items():
            self.assertEqual(self.built[name], was, name)

    def test_the_cases_cover_other_lines_and_a_line_package(self):
        prompts = {name: out["next"] for name, out in self.saved.items() if isinstance(out, dict) and "next" in out}
        roles = {n["role"] for name, n in prompts.items() if name.startswith("definition/")}
        self.assertGreaterEqual(len(roles), 3)
        self.assertFalse(roles & {gen.IMPL, gen.REV})
        self.assertIn("line-package/note-rewrite", prompts)


if __name__ == "__main__":
    unittest.main()
