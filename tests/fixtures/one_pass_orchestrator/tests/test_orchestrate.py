"""The fixture's own check: before a swap the Kernel runs the candidate's own checks, and with none at all it does not swap in (Order #26).
The Kernel copies the fixture directory as the sia package, so this imports sia."""

import unittest

from sia import orchestrate


class OnePass(unittest.TestCase):
    def test_starts_with_the_implementer(self):
        self.assertEqual(orchestrate.decide("change something", [])["next"]["role"], "implementer")


if __name__ == "__main__":
    unittest.main()
