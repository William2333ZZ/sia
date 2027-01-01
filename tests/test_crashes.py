"""The process that carries a Run is killed once in each step of its work's way in, and nothing is lost. These are a few of the trials of
tests/landing_crashes.py, which has them all: run that after a change of how finished work goes in."""

from __future__ import annotations

import multiprocessing
import re
import unittest

from tests import crashes, landing_crashes


class Killed(unittest.TestCase):
    def setUp(self):
        self.pool = multiprocessing.get_context("fork").Pool(3)
        self.addCleanup(self.pool.terminate)

    def goes_on(self, jobs: list[crashes.Job]) -> None:
        for (_, way, point, *then), faults in self.pool.imap_unordered(crashes.tried, jobs):
            with self.subTest(way=way, point=point, then=then):
                self.assertEqual(faults, [])

    def last(self, way: str, lines: str, n: int = 1) -> list[crashes.Point]:
        """The last n points of this way in these lines of the Kernel, innermost first, as an expression."""
        found = [p for p in crashes.points(self.OF, way)[0] if re.search(lines, p.at)][-n:]
        self.assertEqual(len(found), n, f"no such lines: {lines}")
        return found


class AVersionOfSia(Killed):
    OF = landing_crashes.Trial

    def test_the_run_goes_on_and_ends_as_if_nothing_had_been(self):
        self.goes_on(crashes.one_for_each_step(self.OF, self.pool))

    def test_a_version_that_comes_next_stands_on_the_one_that_was_stored_and_is_published_after_it(self):
        self.goes_on([(self.OF, "alone", stored, "another lands first") for stored in self.last("alone", r"versions\.py")])

    def test_it_goes_on_again_when_the_next_process_is_killed_after_any_save_too(self):
        merging = next(p for p in crashes.points(self.OF, "merges")[0] if "merge.py" in p.at)
        self.goes_on([(self.OF, "merges", merging, "killed again after a save", n) for n in range(1, 9)])


if __name__ == "__main__":
    unittest.main()
