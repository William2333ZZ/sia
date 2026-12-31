"""Several Runs at once in one SIA, queued to swap versions (locked Order #25; ADR-0016).

Fake agents and fake GitHub only: no real Claude Code, no cost. The same test seam as tests/test_orchestration: run
`sia` commands in a temporary SIA home (`sia serve` driven by the repository's real seed Workflow), and look at the
exit status, the report, the delivery record, the version store and the fake GitHub.

Rerun with one command: python3 -m unittest tests.test_parallel -v
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import unittest
from datetime import datetime
from decimal import Decimal
from io import BytesIO
from pathlib import Path

from kernel import launcher, limits, query, versions
from tests.test_orchestration import LIMITS, REPO, SELF_CHECK, SIA, SMALL_WORKFLOW, Home as OrchHome

# One implementer script per Order: implement (it may be slowed, so Runs overlap in time) -> hand to review -> wrap up.


def impl_writes(files: dict, sleep: float = 0, ask: str | None = None) -> dict:
    first = {"result": {"skill": "implement", "args": "do the Order"}, "sleep": sleep}
    if ask:
        first["ask"] = ask
    return {"turns": [first,
                      {"write_files": files, "commit": "implement", "result": {"handoff": "review"}, "sleep": sleep},
                      {"result": {"done": "done"}}]}


def reviewer_note(n: int, sleep: float = 0) -> dict:
    note = {"change-note.md": f"What changed: finished Order #{n}. Why: the decision maker asked. Evidence: tests pass."}
    return {"turns": [{"result": {"verdict": "pass", "report": "good"}, "write_files": note, "sleep": sleep},
                      {"result": {"done": True}}]}


def reviewer_says(note: str) -> dict:
    """A reviewer whose note is only in its verdict: no change-note.md."""
    return {"turns": [{"result": {"verdict": "pass", "report": "good", "change_note": note}}, {"result": {"done": True}}]}


# How the Kernel's notes start that send a change back which does not merge, or loses lines, or fails a check.
CONFLICT, LOST, FAILED = "Kernel note: merge conflict.", "Kernel note: changes of other Runs are gone.", "Kernel note: a check failed after the merge."


def impl_runs(command: str) -> dict:
    """An implementer that makes its change by a shell command, so that it can go by what is there already."""
    script = impl_writes({})
    script["turns"][1]["run"] = [["sh", "-c", command]]
    return script


def first_runs(attempts: list[dict]) -> dict[int, dict]:
    """Order number: its first Run. One that failed after Review is tried once more by itself."""
    return {a["item"]["number"]: a for a in reversed(attempts)}


class Home(OrchHome):
    def setup(self, implementers: dict, reviewers: dict | None = None, parallel: int | None = 3,
              limits_: dict | None = None, decision: dict | None = None, code_dir: Path | None = None) -> None:
        """implementers / reviewers: {Order number: script}."""
        reviewers = reviewers or {n: reviewer_note(n) for n in implementers}
        cfg = {"limits": limits_ or LIMITS, "sia_code_dir": str(code_dir or SMALL_WORKFLOW),
               "agent": {"adapter": "fake", "behaviors": {
                   "implementer": {**SELF_CHECK["implementer"], "items": {str(n): b for n, b in implementers.items()}},
                   "reviewer": {**SELF_CHECK["reviewer"], "items": {str(n): b for n, b in reviewers.items()}}}},
               "github": {"kind": "fake"},
               "decision_maker": decision or {"kind": "fake"}}
        if parallel is not None:
            cfg["parallel_attempts"] = parallel
        self.kernel.mkdir(parents=True, exist_ok=True)
        (self.kernel / "config.json").write_text(json.dumps(cfg, ensure_ascii=False))

    def background(self, *args: str) -> subprocess.Popen:
        return subprocess.Popen([*SIA, "--home", str(self.path), *args], stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, text=True)

    def store(self) -> versions.VersionStore:
        return versions.VersionStore(self.kernel)

    def running_files(self) -> dict[str, str]:
        tree = self.store().tree(self.store().current())
        return {p.relative_to(tree).as_posix(): p.read_text() for p in tree.rglob("*.py")
                if "__pycache__" not in p.parts}

    def wait_for(self, check, timeout: float = 60) -> None:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if check():
                return
            time.sleep(0.2)
        raise AssertionError("waited 60 seconds in vain")


def t(e: dict) -> datetime:
    return datetime.fromisoformat(e["time"])


class Case(unittest.TestCase):
    def setUp(self) -> None:
        self.home = Home()
        self.addCleanup(self.home.cleanup)

    def approve(self, count: int) -> list[int]:
        return [self.home.file_and_approve(title=f"Order {i}", body=f"Acceptance: item {i}.") for i in range(count)]

    def serve(self, expect: int = 0) -> subprocess.CompletedProcess:
        r = self.home.sia("serve", "--until-idle", timeout=300)
        self.assertEqual(r.returncode, expect, r.stdout + r.stderr)
        self.assertNotIn("Traceback", r.stdout + r.stderr)
        return r


# ====================================================================== four unrelated Orders at once (4 slots)

class IndependentItems(Case):
    def test_four_items_overlap_in_time_and_all_land_in_the_running_version(self):
        self.home.setup({n: impl_writes({f"sia/feature{n}.py": f"N = {n}\n"}, sleep=1.5) for n in (1, 2, 3, 4)},
                       parallel=4)  # the live SIA is set to 4 slots
        self.approve(4)
        r = self.serve()
        self.assertIn("Done this round: #1, #2, #3, #4", r.stdout)

        ids = [a["id"] for a in self.home.attempts()]
        self.assertEqual(len(ids), 4)
        starts = [t(e) for e in self.home.events("attempt_started")]
        ends = [t(e) for e in self.home.events("attempt_ended")]
        self.assertLess(max(starts), min(ends), "the four Runs did not overlap in time")

        files = self.home.running_files()
        for n in (1, 2, 3, 4):
            self.assertEqual(files[f"sia/feature{n}.py"], f"N = {n}\n")
        self.assertEqual(self.home.store().numbers(), [1, 2, 3, 4, 5])
        for e in self.home.events("version_installed"):
            a = next(x for x in self.home.attempts() if x["id"] == e["attempt"])
            self.assertIn(f"finished Order #{a['item']['number']}", e["change_note"])
            self.assertIn(f"finished Order #{a['item']['number']}", self.home.store().meta(e["version"])["change_note"])
        # The later ones were merged onto the current version of the time, then checked (#39 follow-up: queued for
        # "merge -> check -> swap in"), so each Run does the self-change check once and is not cut in on again and
        # again by the ones swapped in first.
        rebased = {e["attempt"] for e in self.home.events("candidate_rebased")}
        self.assertTrue(rebased)
        for attempt in ids:
            self.assertEqual(len([e for e in self.home.events("self_check_started") if e["attempt"] == attempt]), 1)
        self.assertTrue(self.home.events("landing_queued"))
        self.assertTrue(all(i["state"] == "closed" for i in self.home.gh.list_issues()))

    def test_an_order_with_a_line_separator_in_its_text_gets_done(self):
        self.home.setup({1: impl_writes({"sia/one.py": "A = 1\n"})}, parallel=2)
        self.home.file_and_approve(title="Add a flag", body="Pasted from a web page.\u2028It has a line separator.")
        self.serve()
        self.assertEqual([a["status"] for a in self.home.attempts()], ["succeeded"])

    def test_status_shows_how_many_attempts_run_and_where_each_is(self):
        self.home.setup({n: impl_writes({f"sia/f{n}.py": "X = 1\n"}, sleep=3) for n in (1, 2)}, parallel=2)
        self.approve(2)
        proc = self.home.background("serve", "--until-idle")
        self.addCleanup(proc.kill)
        self.home.wait_for(lambda: "2 Runs are in progress at once" in self.home.sia("status", "--all").stdout)
        text = self.home.sia("status", "--all").stdout
        self.assertIn("Run 1 (working)", text)
        self.assertIn("- Reached: working", text)
        proc.wait(timeout=300)
        events = self.home.events()
        self.assertTrue(all(e["attempt"] for e in events
                            if e["event"].startswith(("call_", "attempt_", "candidate_", "version_"))))


# ====================================================================== two Orders change the same place

class Overwrites(Case):
    def assertNotDroppedAgain(self, failed: dict) -> None:
        (left,) = self.home.events("last_try_left_out")
        self.assertIn(f"another version came in while {failed['id']} worked", left["reason"])
        self.assertEqual(self.home.events("last_try_handed_on"), [])


class SamePlace(Overwrites):
    def test_both_changes_or_the_later_one_fails_with_a_reason_never_a_silent_loss(self):
        """The later one is tried once more, on the version that has the other's change, and is not given the change that would drop it:
        begun there, that would have been swapped in, as the check looks only at what came in while a Run works."""
        two = impl_runs("""test -f sia/shared.py && echo "ALSO = 'two'" >> sia/shared.py || { sleep 12; echo "WHO = 'two'" > sia/shared.py; }""")
        two["when_prompt"] = {CONFLICT: impl_writes({"sia/shared.py": "WHO = 'two'\n"})}
        self.home.setup({1: impl_writes({"sia/shared.py": "WHO = 'one'\n"}, sleep=0.5), 2: two}, parallel=2)
        self.approve(2)
        self.serve()
        by_item = first_runs(self.home.attempts())
        self.assertEqual(by_item[1]["status"], "succeeded")
        self.assertEqual(by_item[2]["status"], "failed")
        self.assertIn("would overwrite changes other Runs swapped in", by_item[2]["reason"])
        self.assertIn("sia/shared.py", by_item[2]["reason"])
        self.assertEqual(self.home.running_files()["sia/shared.py"], "WHO = 'one'\nALSO = 'two'\n")
        self.assertNotDroppedAgain(by_item[2])
        # One that does not merge goes back to the implementer first (a new workspace, the Kernel's note), not abandoned outright.
        conflict = self.home.events("merge_conflict")
        self.assertEqual([e["attempt"] for e in conflict], [by_item[2]["id"]])
        self.assertTrue((self.home.path / "work" / f"{by_item[2]['id']}-merge1" / "impl").is_dir())
        handed = [c for c in self.home.calls() if c["role"] == "implementer" and CONFLICT in json.dumps(c, ensure_ascii=False)]
        self.assertTrue(handed)
        self.assertEqual([a["status"] for a in self.home.attempts()], ["succeeded", "failed", "succeeded"])

    def test_changes_to_different_parts_of_one_file_are_merged(self):
        base = "".join(f"LINE_{i} = {i}\n" for i in range(12))
        one = base.replace("LINE_1 = 1", "LINE_1 = 'one'")
        two = base.replace("LINE_10 = 10", "LINE_10 = 'two'")
        self.home.setup({1: impl_writes({"sia/table.py": base}, sleep=0.3)}, parallel=1)
        self.approve(1)
        self.serve()  # first put this file in the current version
        self.home.setup({2: impl_writes({"sia/table.py": one}, sleep=0.5),
                         3: impl_writes({"sia/table.py": two}, sleep=2)}, parallel=2)
        self.home.file_and_approve(title="two"), self.home.file_and_approve(title="three")
        self.serve()
        self.assertTrue(all(a["status"] == "succeeded" for a in self.home.attempts()))
        merged = self.home.running_files()["sia/table.py"]
        self.assertIn("LINE_1 = 'one'", merged)
        self.assertIn("LINE_10 = 'two'", merged)
        self.assertTrue(self.home.events("candidate_rebased"))


class MovedOthersLines(Overwrites):
    """Lines another Run swapped in are gone from the candidate (most likely moved or rewritten on purpose): back to the implementer, and the reviewer confirms each one (#39 follow-up)."""

    def setup_moving(self, reviewer_confirms: bool) -> None:
        moved = {"sia/shared.py": "A = 2\n", "sia/moved.py": "B = 1\n"}
        # Order 2 must hand over only after Order 1 is swapped in: leave a wide gap between them (2 seconds was not
        # enough on a busy machine; it happened in a full run).
        two = impl_runs('test -f sia/shared.py && printf "A = 2\\nB = 1\\n" > sia/shared.py || { sleep 16; echo "A = 2" > sia/shared.py; }')
        two["when_prompt"] = {CONFLICT: impl_writes(moved), LOST: impl_writes(moved)}
        review = reviewer_note(2)
        if reviewer_confirms:
            confirm = reviewer_note(2)
            confirm["turns"][0]["write_files"] = {
                **confirm["turns"][0]["write_files"],
                "overwrite-check.md": "B = 1 挪到了 sia/moved.py，作用不变；A = 1 按本项要求有意改成 A = 2。"}
            review["when_prompt"] = {LOST: confirm}
        self.home.setup({1: impl_writes({"sia/shared.py": "A = 1\nB = 1\n"}, sleep=0.3), 2: two},
                        reviewers={1: reviewer_note(1), 2: review}, parallel=2)
        self.approve(2)

    def test_lines_moved_with_the_reviewers_confirmation_land(self):
        self.setup_moving(reviewer_confirms=True)
        self.serve()
        by_item = {a["item"]["number"]: a for a in self.home.attempts()}
        self.assertEqual((by_item[1]["status"], by_item[2]["status"]), ("succeeded", "succeeded"))
        files = self.home.running_files()
        self.assertEqual((files["sia/shared.py"], files["sia/moved.py"]), ("A = 2\n", "B = 1\n"))
        handed = self.home.events("overwrite_handed_back")
        self.assertEqual([e["attempt"] for e in handed], [by_item[2]["id"]])
        self.assertEqual(handed[0]["paths"], ["sia/shared.py"])
        self.assertTrue(self.home.events("overwrite_confirmed"))
        self.assertTrue(self.home.events("overwrite_accepted"))
        # The note sent back lists the lines that are gone; both the implementer and the reviewer see it.
        for role in ("implementer", "reviewer"):
            calls = [c for c in self.home.calls() if c["role"] == role
                     and LOST in json.dumps(c, ensure_ascii=False)]
            self.assertTrue(calls, role)
            self.assertIn("B = 1", json.dumps(calls[0], ensure_ascii=False))

    def test_without_the_reviewers_confirmation_nothing_of_others_is_lost(self):
        self.setup_moving(reviewer_confirms=False)
        self.serve()
        by_item = first_runs(self.home.attempts())
        self.assertEqual((by_item[1]["status"], by_item[2]["status"]), ("succeeded", "failed"))
        self.assertIn("Review did not confirm it", by_item[2]["reason"])
        self.assertFalse(self.home.events("overwrite_accepted"))
        self.assertEqual(self.home.running_files()["sia/shared.py"], "A = 2\nB = 1\n", "what the second try made on the newer version")
        self.assertNotDroppedAgain(by_item[2])


# ====================================================================== the check fails after the merge

class MergedChecksFail(Case):
    def test_merged_tree_that_fails_its_checks_is_not_installed(self):
        test_absent = ("import importlib.util\nimport unittest\n\n\nclass Absent(unittest.TestCase):\n"
                       "    def test_flag_absent(self):\n"
                       "        self.assertIsNone(importlib.util.find_spec('sia.flag'))\n")
        self.home.setup({1: impl_writes({"sia/flag.py": "VALUE = 1\n"}, sleep=0.3),
                         2: impl_writes({"sia/tests/test_flag_absent.py": test_absent}, sleep=8)}, parallel=2)
        self.approve(2)
        self.serve()
        by_item = first_runs(self.home.attempts())
        self.assertEqual([a["status"] for a in self.home.attempts()], ["succeeded", "failed", "failed"], "the second try makes the same again")
        self.assertIn("The current version stays as it is", by_item[2]["reason"])
        installed = [e for e in self.home.events("version_installed")]
        self.assertEqual([e["attempt"] for e in installed], [by_item[1]["id"]])
        self.assertNotIn("sia/tests/test_flag_absent.py", self.home.running_files())
        rejected = [e for e in self.home.events("candidate_rejected") if e["attempt"] == by_item[2]["id"]]
        self.assertTrue(rejected)
        self.assertIn("test_flag_absent", rejected[-1]["reason"])
        # It merges, but the check after the merge fails: back to the implementer first (#39 follow-up). If what the
        # implementer hands back on the new current version still fails, the failure is its own change (no longer the
        # merge), and the Run ends as failed.
        handed = [e for e in self.home.events("merged_checks_failed") if e["attempt"] == by_item[2]["id"]]
        self.assertEqual(len(handed), 1)

    def test_handed_back_attempt_adjusts_to_the_new_version_and_lands(self):
        test_absent = ("import importlib.util\nimport unittest\n\n\nclass Absent(unittest.TestCase):\n"
                       "    def test_flag_absent(self):\n"
                       "        self.assertIsNone(importlib.util.find_spec('sia.flag'))\n")
        test_present = test_absent.replace("assertIsNone", "assertIsNotNone")
        two = impl_writes({"sia/tests/test_flag_absent.py": test_absent}, sleep=8)  # as above: wait for Order 1 to be swapped in
        two["when_prompt"] = {FAILED: impl_writes({"sia/tests/test_flag_absent.py": test_present})}
        self.home.setup({1: impl_writes({"sia/flag.py": "VALUE = 1\n"}, sleep=0.3), 2: two}, parallel=2)
        self.approve(2)
        self.serve()
        by_item = {a["item"]["number"]: a for a in self.home.attempts()}
        self.assertEqual((by_item[1]["status"], by_item[2]["status"]), ("succeeded", "succeeded"))
        files = self.home.running_files()
        self.assertEqual(files["sia/flag.py"], "VALUE = 1\n")
        self.assertEqual(files["sia/tests/test_flag_absent.py"], test_present)
        self.assertEqual([e["attempt"] for e in self.home.events("merged_checks_failed")], [by_item[2]["id"]])
        handed = [c for c in self.home.calls() if c["role"] == "implementer"
                  and FAILED in json.dumps(c, ensure_ascii=False)]
        self.assertTrue(handed)
        self.assertIn("test_flag_absent", json.dumps(handed[0], ensure_ascii=False))  # carries the failing check's text
        # On GitHub (#28): sending it back to redo updates the same PR; both PRs are swapped in and merged.
        prs = json.loads((self.home.kernel / "state" / "fake-github.json").read_text())["prs"].values()
        mine = [p for p in prs if p["head"] == f"sia/{by_item[2]['id']}"]
        self.assertEqual(len(mine), 1)
        self.assertEqual(sorted(p["state"] for p in prs), ["merged", "merged"])
        comments = "\n".join(mine[0]["comments"])
        for words in ("The Review station passed it (code-review)", "Sent back to the Implement station (time 1)", "The candidate was updated", "Self-change check: passed"):
            self.assertIn(words, comments)
        self.assertIn(f"#{by_item[2]['item']['number']}", mine[0]["body"])


# ====================================================================== bottom line 5: others go on while one waits for the decision maker

class WaitingDoesNotBlockOthers(Case):
    def test_answer_while_others_run_resumes_the_attempt_that_asked(self):
        self.home.setup({1: impl_writes({"sia/asked.py": "A = 1\n"}, ask="Add comments?"),
                         2: impl_writes({"sia/slow.py": "B = 1\n"}, sleep=4)},
                        parallel=2, decision={"kind": "cli"})
        self.approve(2)
        proc = self.home.background("serve", "--until-idle")
        self.addCleanup(proc.kill)
        self.home.wait_for(lambda: "[Item 1]" in self.home.sia("inbox").stdout)
        inbox = self.home.sia("inbox").stdout
        asker = next(a for a in self.home.attempts() if a["item"]["number"] == 1)
        self.assertIn(f"Run {asker['number']} cannot go on without your answer.", inbox)
        other = next(a for a in self.home.attempts() if a["item"]["number"] == 2)
        self.assertEqual(other["status"], "running")  # one waits, the other goes on
        r = self.home.sia("answer", "1", "No need")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        out, err = proc.communicate(timeout=300)
        self.assertEqual(proc.returncode, 0, out + err)
        attempts = {a["item"]["number"]: a for a in self.home.attempts()}
        self.assertEqual(len(attempts), 2)  # the original Run resumed, not a new one
        self.assertEqual(attempts[1]["status"], "succeeded")
        self.assertEqual(attempts[1]["resumes"], 1)
        self.assertEqual(attempts[2]["resumes"], 0)
        self.assertEqual({e["attempt"] for e in self.home.events("attempt_resumed")}, {attempts[1]["id"]})
        answered = [c for c in self.home.calls() if c.get("answering")]
        self.assertTrue(answered and "No need" in answered[0]["session_prompts"][-1])
        files = self.home.running_files()
        self.assertIn("sia/asked.py", files)
        self.assertIn("sia/slow.py", files)

    def test_with_one_place_the_next_order_is_done_and_the_answer_is_taken_while_sia_works(self):
        self.home.setup({1: impl_writes({"sia/asked.py": "A = 1\n"}, ask="Add comments?"), 2: impl_writes({"sia/next.py": "B = 1\n"})},
                        parallel=None, decision={"kind": "cli"})
        self.approve(2)
        proc = self.home.background("serve")
        self.addCleanup(proc.kill)
        done = lambda n: self.home.gh.get_issue(n)["state"] == "closed"  # noqa: E731
        self.home.wait_for(lambda: done(2))
        self.assertEqual(self.home.attempts()[0]["status"], "waiting")
        r = self.home.sia("answer", "1", "No need")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.home.wait_for(lambda: done(1))
        self.assertEqual([(a["item"]["number"], a["status"], a["resumes"]) for a in self.home.attempts()],
                         [(1, "succeeded", 1), (2, "succeeded", 0)])
        self.assertEqual(self.home.events("resume_requested"), [], "nobody typed `sia resume`")
        self.assertEqual(self.home.sia("stop").returncode, 0)
        out, err = proc.communicate(timeout=60)
        self.assertEqual(proc.returncode, 0, out + err)


# ====================================================================== bottom line 6: one stop stops everything

class StopAll(Case):
    def test_one_stop_stops_every_attempt_and_resume_carries_all_of_them_on(self):
        slow = {n: impl_writes({f"sia/s{n}.py": "X = 1\n"}, sleep=60) for n in (1, 2, 3)}
        self.home.setup(slow)
        self.approve(3)
        proc = self.home.background("serve")
        self.addCleanup(proc.kill)
        self.home.wait_for(lambda: len([a for a in self.home.attempts() if a["status"] == "running"]) == 3
                           and len(self.home.events("call_started")) >= 3)
        started = time.monotonic()
        r = self.home.sia("stop")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        out, err = proc.communicate(timeout=60)
        self.assertLess(time.monotonic() - started, 30)
        self.assertEqual(proc.returncode, 3, out + err)
        self.assertIn("Stopped:", out)
        self.assertEqual([a["status"] for a in self.home.attempts()], ["stopped"] * 3)
        self.assertFalse((self.home.kernel / "state" / "stop").exists())

        self.home.setup({n: impl_writes({f"sia/s{n}.py": "X = 1\n"}) for n in (1, 2, 3)})  # not slow this time
        r = self.home.sia("resume", timeout=300)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual([a["status"] for a in self.home.attempts()], ["succeeded"] * 3)
        self.assertEqual([a["resumes"] for a in self.home.attempts()], [1, 1, 1])
        self.assertEqual(len(self.home.attempts()), 3)

    def test_abandon_asks_which_one_when_several_are_paused(self):
        self.home.setup({n: impl_writes({f"sia/s{n}.py": "X = 1\n"}, sleep=60) for n in (1, 2)}, parallel=2)
        self.approve(2)
        proc = self.home.background("serve")
        self.addCleanup(proc.kill)
        self.home.wait_for(lambda: len(self.home.events("call_started")) >= 2)
        self.home.sia("stop")
        proc.communicate(timeout=60)
        r = self.home.sia("abandon")
        self.assertEqual(r.returncode, 2)
        self.assertIn("sia abandon 1", r.stdout)
        r = self.home.sia("abandon", "2")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual([a["status"] for a in self.home.attempts()], ["stopped", "abandoned"])


# ====================================================================== bottom line 8: the config decides the parallel count, default 1

class ParallelCount(Case):
    def test_without_the_setting_items_are_done_one_after_another(self):
        self.home.setup({n: impl_writes({f"sia/f{n}.py": "X = 1\n"}, sleep=0.5) for n in (1, 2)}, parallel=None)
        self.approve(2)
        self.serve()
        started, ended = self.home.events("attempt_started"), self.home.events("attempt_ended")
        self.assertLessEqual(t(ended[0]), t(started[1]))
        self.assertEqual(limits.load(self.home.kernel / "config.json").parallel_attempts, 1)

    def test_a_wrong_parallel_count_is_refused_plainly(self):
        for bad in (0, -1, "2", 1.5, True):
            with self.subTest(bad=bad):
                self.home.setup({1: impl_writes({})}, parallel=bad)
                r = self.home.sia("serve")
                self.assertEqual(r.returncode, 2)
                self.assertIn("parallel_attempts", r.stdout)
                self.assertNotIn("Traceback", r.stdout + r.stderr)


# ====================================================================== bottom lines 9, 10: the seed at a live start, and a home from an old Kernel

def extract_tag(dest: Path, *paths: str) -> Path:
    data = subprocess.run(["git", "-C", str(REPO), "archive", "seed-launch-1", *paths], capture_output=True,
                          check=True).stdout
    with tarfile.open(fileobj=BytesIO(data)) as tar:
        tar.extractall(dest, filter="data")
    return dest


class LaunchedSeedAndOldHomes(Case):
    def setUp(self) -> None:
        super().setUp()
        self.old = Path(os.path.realpath(tempfile.mkdtemp(prefix="sia-launch-1-")))
        self.addCleanup(shutil.rmtree, self.old, ignore_errors=True)
        extract_tag(self.old)

    def test_the_launched_seed_runs_unchanged_in_parallel(self):
        self.home.setup({n: impl_writes({f"sia/f{n}.py": f"N = {n}\n"}, sleep=1) for n in (1, 2)},
                        parallel=2, code_dir=self.old / "sia")
        self.approve(2)
        self.serve()
        self.assertEqual([a["status"] for a in self.home.attempts()], ["succeeded"] * 2)
        seed = self.home.store().tree(1) / "sia" / "workflow.py"
        self.assertEqual(seed.read_bytes(), (self.old / "sia" / "workflow.py").read_bytes())
        self.assertEqual({"sia/f1.py", "sia/f2.py"} - set(self.home.running_files()), set())

    @unittest.skipUnless(launcher.SYSTEM == "darwin", "the first Kernel, which starts this home, knows the macOS sandbox only")
    def test_a_home_left_by_the_launched_kernel_keeps_working(self):
        self.home.setup({1: impl_writes({"sia/old.py": "OLD = 1\n"})}, parallel=None, code_dir=self.old / "sia")
        self.approve(1)
        old_sia = [sys.executable, str(self.old / "bin" / "sia"), "--home", str(self.home.path)]
        r = subprocess.run([*old_sia, "serve"], capture_output=True, text=True, timeout=300)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.home.store().current(), 2)

        r = self.home.sia("status", "--all")
        self.assertEqual(r.returncode, 0)
        self.assertIn("## Run 1 (a-0001)", r.stdout)
        self.home.setup({n: impl_writes({f"sia/new{n}.py": "NEW = 1\n"}, sleep=1) for n in (2, 3)},
                        parallel=2, code_dir=self.old / "sia")
        self.home.file_and_approve(title="two"), self.home.file_and_approve(title="three")
        self.serve()
        self.assertEqual([a["status"] for a in self.home.attempts()], ["succeeded"] * 3)
        self.assertEqual([v.version for v in query.versions(self.home.path)], [1, 2, 3, 4])
        self.assertEqual({"sia/old.py", "sia/new2.py", "sia/new3.py"} - set(self.home.running_files()), set())


if __name__ == "__main__":
    unittest.main()
