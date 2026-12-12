"""The Kernel Line's reviewer gets the existing tests run for it before its call (a-0509 and nine Runs before it).

Those Runs failed because the reviewer's one call ran past its 30-minute limit, nearly all of it spent running whole
test modules on the candidate and again on the baseline inside its own sandbox, then waiting on them. Now the Kernel
runs the tests it will run after approval, in its outer box, on the baseline and on the review copy, before the
reviewer's call, and puts what the candidate broke in the reviewer's prompt with the call's time limit.
Fake agents, fake GitHub, the real outer box. Rerun:
    python3 -m unittest tests.test_kernel_review_tests -v
"""

from __future__ import annotations

import unittest

from tests.test_kernel_flow import ADDED, QUICK, Case
from tests.test_kernel_flow_core import BROKEN, CORE


class TestsRunBeforeTheReview(Case):
    def reviewer_prompt(self) -> str:
        first = next(c for c in self.home.calls() if c["role"] == "reviewer")
        return first["session_prompts"][0]

    def test_a_test_the_candidate_breaks_is_named_in_the_reviewers_prompt(self):
        self.start({CORE: BROKEN})
        self.serve()
        ran, = self.home.events("kernel_review_tests")
        self.assertTrue(ran["broken"])
        self.assertTrue(all(t.startswith(QUICK[0] + ".") for t in ran["broken"]), ran["broken"])
        self.assertIn("基线上通过、候选上没通过的：" + ran["broken"][0], self.reviewer_prompt())

    def test_a_clean_candidate_shows_what_ran_that_nothing_broke_and_the_calls_time_limit(self):
        self.start({"tests/added/test_added.py": ADDED})
        self.serve()
        ran, = self.home.events("kernel_review_tests")
        self.assertEqual((ran["names"], ran["broken"]), (QUICK, []))
        prompt = self.reviewer_prompt()
        self.assertIn(QUICK[0], prompt)
        self.assertIn("基线上通过、候选上没通过的：没有", prompt)
        self.assertIn("30 分 0 秒", prompt)
        kinds = [(e["event"], e.get("role")) for e in self.home.events()]
        self.assertLess(kinds.index(("kernel_review_tests", None)), kinds.index(("call_started", "reviewer")))


if __name__ == "__main__":
    unittest.main()
