"""Closing a pull request is retried like closing an issue: a failure does not leave the PR open, and the closing
comment is left once, only after the PR is closed (Order #1210).

No instance, no network, no login.
"""
from __future__ import annotations

import json
import shutil
import stat
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from kernel import github_channel, limits
from kernel.github_channel import FakeGitHub, GhGitHub


FAKE_GH = r'''#!/usr/bin/env python3
import json, sys
log, args = sys.argv[0] + ".log", sys.argv[1:]
stdin = "" if sys.stdin.isatty() else sys.stdin.read()
with open(log, "a") as f:
    f.write(json.dumps({"args": args, "stdin": stdin}) + "\n")
'''


def make_pr(world: FakeGitHub, number: int = 1001) -> int:
    data = world._load()
    data["prs"][str(number)] = {"number": number, "title": "t", "body": "b", "head": "sia/a-0001",
                                "base": "main", "state": "open", "comments": []}
    world._write(data)
    return number


class ClosePrIsRetried(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="sia-close-pr-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.world = FakeGitHub(self.tmp / "fake-github.json")
        self.pr = make_pr(self.world)
        self.gh = github_channel.Retrying(self.world)

    def test_one_failure_then_the_pr_is_closed_and_has_the_comment_once(self):
        with mock.patch.object(github_channel, "READ_RETRY_DELAYS", (0, 0, 0)):
            self.world.fail_next("close_pr", 1)
            self.gh.close_pr(self.pr, "Not swapped in: test")
        pr = self.world.get_pr(self.pr)
        self.assertEqual((pr["state"], pr["comments"]), ("closed", ["Not swapped in: test"]))

    def test_when_each_try_fails_the_pr_stays_open_with_no_comment_and_the_error_reaches_the_caller(self):
        with mock.patch.object(github_channel, "READ_RETRY_DELAYS", (0, 0, 0)):
            self.world.fail_next("close_pr", -1)
            with self.assertRaises(limits.ConfigError) as failed:
                self.gh.close_pr(self.pr, "Not swapped in: test")
        self.assertIn("close_pr", str(failed.exception))
        pr = self.world.get_pr(self.pr)
        self.assertEqual((pr["state"], pr["comments"]), ("open", []))

    def test_between_tries_it_looks_whether_the_pr_is_closed_already(self):
        """A close whose connection broke may have closed the PR: the look sees it, so it is not closed again."""
        seen = []

        class ClosedDespiteFailure(FakeGitHub):
            def get_pr(self, number):
                seen.append("get_pr")
                return super().get_pr(number)

            def close_pr(self, number, comment):
                seen.append("close_pr")
                data = self._load()
                if data["prs"][str(number)]["state"] == "open":
                    data["prs"][str(number)]["state"] = "closed"
                    self._write(data)
                    raise limits.ConfigError("GitHub operation did not succeed: Post \"https://api.github.com/graphql\": EOF")
                return super().close_pr(number, comment)

        world = ClosedDespiteFailure(self.tmp / "closed-despite-failure.json")
        pr = make_pr(world)
        gh = github_channel.Retrying(world)
        with mock.patch.object(github_channel, "READ_RETRY_DELAYS", (0, 0, 0)):
            gh.close_pr(pr, "Not merged: test")
        after = world.get_pr(pr)
        self.assertEqual((after["state"], after["comments"]), ("closed", ["Not merged: test"]))
        self.assertEqual(seen[:2], ["close_pr", "get_pr"])  # one close, then the look; no second close


class GhClosesBeforeCommenting(unittest.TestCase):
    def test_gh_pr_close_runs_before_gh_pr_comment(self):
        tmp = Path(tempfile.mkdtemp(prefix="sia-gh-close-pr-"))
        self.addCleanup(shutil.rmtree, tmp, True)
        script = tmp / "gh"
        script.write_text(FAKE_GH.replace("/usr/bin/env python3", sys.executable))
        script.chmod(script.stat().st_mode | stat.S_IEXEC)
        gh = GhGitHub("o/r", gh=str(script))
        gh.close_pr(77, "Not merged: test")
        log = Path(str(script) + ".log")
        calls = [json.loads(line) for line in log.read_text().splitlines()]
        cmds = [c["args"] for c in calls]
        close_at = cmds.index(["pr", "close", "77", "-R", "o/r"])
        comment_at = cmds.index(["pr", "comment", "77", "--body-file", "-", "-R", "o/r"])
        self.assertLess(close_at, comment_at)
        self.assertEqual(calls[comment_at]["stdin"], "Not merged: test")


if __name__ == "__main__":
    unittest.main()
