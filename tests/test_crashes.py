"""The process that carries a Run is killed once in each step of its work's way in, and nothing is lost. These are a few of the trials of
tests/landing_crashes.py, project_crashes.py and kernel_crashes.py, which have them all: run those after a change of how work goes in."""

from __future__ import annotations

import multiprocessing
import re
import unittest

from tests import crashes, kernel_crashes, landing_crashes, project_crashes


class Killed(unittest.TestCase):
    def setUp(self):
        self.pool = multiprocessing.get_context("fork").Pool(3)
        self.addCleanup(self.pool.terminate)

    def goes_on(self, jobs: list[crashes.Job]) -> None:
        for (_, way, point, *then), faults in self.pool.imap_unordered(crashes.tried, jobs):
            with self.subTest(way=way, point=point, then=then):
                self.assertEqual(faults, [])

    def last(self, way: str, lines: str, n: int = 1, torn: bool | None = None) -> list[crashes.Point]:
        """The last n points of this way in these lines of the Kernel, innermost first, as an expression."""
        found = [p for p in crashes.points(self.OF, way)[0] if re.search(lines, p.at) and torn in (None, p.torn)][-n:]
        self.assertEqual(len(found), n, f"no such lines: {lines}")
        return found

    def a_git_is_killed_too(self, *ways: str) -> None:
        """The last one that it starts in a repository of its own, while that one holds the locks there."""
        self.goes_on([(self.OF, way, p, "") for way in ways for p in self.last(way, r"subprocess\.Popen", torn=True)])


class AVersionOfSia(Killed):
    OF = landing_crashes.Trial

    def test_the_run_goes_on_and_ends_as_if_nothing_had_been(self):
        self.goes_on(crashes.one_for_each_step(self.OF, self.pool))

    def test_a_version_that_comes_next_stands_on_the_one_that_was_stored_and_is_published_after_it(self):
        self.goes_on([(self.OF, "alone", stored, "another lands first") for stored in self.last("alone", r"versions\.py")])

    def test_it_goes_on_again_when_the_next_process_is_killed_after_any_save_too(self):
        merging = next(p for p in crashes.points(self.OF, "merges")[0] if "merge.py" in p.at)
        self.goes_on([(self.OF, "merges", merging, "killed again after a save", n) for n in range(1, 9)])


class TheWorkOfAProject(Killed):
    OF = project_crashes.Trial

    def test_the_run_goes_on_and_ends_as_if_nothing_had_been(self):
        self.goes_on(crashes.one_for_each_step(self.OF, self.pool))

    SAVES = r"runs\.py:\d+ < project_flow\.py:\d+ < project_flow.* os\.rename"  # the last one: that it is merged
    ENDS = r"runs\.py:\d+ < runs\.py:\d+ < landing\.py.* os\.rename"  # the last one: how the Run ends

    def test_it_goes_in_once_when_somebody_then_changes_the_same_lines_or_brings_the_same_in(self):
        says = r"records\.py:\d+ < project_flow\.py.* open"
        notes = r"github_channel\.py.*project_flow\.py.* os\.mkdir"  # the last one: in a folder the branch has moved by then
        self.goes_on([(self.OF, way, p, "another lands first") for way, lines, n in [
            ("alone, on GitHub", self.SAVES, 2), ("alone, on GitHub", says, 2), ("conflict, in a folder", notes, 1),
            ("conflict, in a folder", self.SAVES, 1), ("conflict, in a folder", self.ENDS, 1)] for p in self.last(way, lines, n)])

    def test_what_the_person_brought_in_and_took_out_again_meanwhile_stays_out(self):
        self.goes_on([(project_crashes.TakenOut, "alone, in a folder", p, "another lands first")
                      for lines in (self.SAVES, self.ENDS) for p in self.last("alone, in a folder", lines)])

    def test_what_the_person_gave_other_words_and_changed_meanwhile_does_not_go_in_again(self):
        self.goes_on([(project_crashes.WrittenAnew, "alone, in a folder", p, "another lands first") for p in self.last("alone, in a folder", self.SAVES)])

    def test_the_lock_of_a_git_that_was_killed_too_does_not_stop_it(self):
        self.a_git_is_killed_too("alone, on GitHub", "alone, in a folder")


class AChangeOfTheKernel(Killed):
    OF = kernel_crashes.Trial

    def test_the_run_goes_on_and_ends_as_if_nothing_had_been(self):
        self.goes_on(crashes.one_for_each_step(self.OF, self.pool))

    def test_it_is_put_in_use_when_somebody_then_changes_the_same_file_or_brings_the_same_in(self):
        """Killed while it puts on record that it is merged, and that there is a pull request."""
        self.goes_on([(self.OF, "approved", p, "another lands first")
                      for p in self.last("approved", r"runs\.py:\d+ < kernel_pr\.py.* os\.rename", 2)])

    def test_the_lock_of_a_git_that_was_killed_too_does_not_stop_it(self):
        self.a_git_is_killed_too("approved")

    def test_a_refusal_keeps_its_reason_when_its_clean_up_is_cut_off(self):
        self.goes_on([(self.OF, way, p, "") for way in ("turned down", "its checks fail")
                      for p in self.last(way, r"kernel_box\.py:\d+ < kernel_flow\.py.* os\.(unlink|remove|rmdir)")])


if __name__ == "__main__":
    unittest.main()
