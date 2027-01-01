"""The version store and the swap flow (Order #13; spec #1 acceptance items 7, 8, 9, and the clean start part of 4).

Fake agents only: no real Claude Code, no cost.
The test seam is the same as tests/test_kernel_skeleton: run `sia` commands in a temporary SIA home and look at the
exit status, the plain report, the delivery record and the version store; the read-only query interface is checked by
calling Python directly.

The fake agent behaviors used here (kernel/fake_agent.py):
- write_files / delete_files: change files in its own write area (the implementer changes the work copy, the reviewer
writes the change note);
- follow_self_check: do the Kernel's standard self-change task as it says;
- snapshot: record every file in the write area at the start (with a content digest) in fake-calls.jsonl.

Rerun with one command: python3 -m unittest tests.test_version_store -v
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
import shutil
import tempfile
import time
import unittest
from pathlib import Path

from kernel import ownership, query, review_copy, versions
from tests.test_kernel_skeleton import ONE_PASS_ORCHESTRATOR, REPO, Home

NOTE = "# Added a greeting command\n\nWhat changed: new sia/greet.py. Why: the decision maker asked. Evidence: the tests pass."
GOOD_IMPL = {"write_files": {"sia/greet.py": "print('hello')\n"}, "follow_self_check": True}
REVIEWER = {"write_files": {"change-note.md": NOTE}}


# It passes the fixture's own checks (decide still goes to the implementer first), but run as the Workflow it only
# prints nonsense.
BRICKED_ORCHESTRATE = (
    "def decide(request, history):\n"
    "    return {'next': {'role': 'implementer', 'prompt': request}}\n\n\n"
    "if __name__ == '__main__':\n"
    "    print('I can no longer plan work')\n")


def impl_digest(tree: Path) -> dict[str, str]:
    """What the work copy should hold when a Run starts: the version's file tree plus the Kernel's read-only files
    (Order #26)."""
    out = tree_digest(tree)
    for rel in ownership.KERNEL_VISIBLE:
        out[rel] = hashlib.sha256((REPO / rel).read_bytes()).hexdigest()
    return dict(sorted(out.items()))


def tree_digest(root: Path) -> dict[str, str]:
    out = {}
    for p in sorted(root.rglob("*")):
        if p.is_file() and "__pycache__" not in p.parts and p.name != "fake-calls.jsonl":
            out[str(p.relative_to(root))] = hashlib.sha256(p.read_bytes()).hexdigest()
    return out


class VersionTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.home = Home()
        self.addCleanup(self.home.cleanup)
        self.versions = self.home.path / "kernel" / "versions"

    def configure(self, implementer: dict, reviewer: dict | None = None) -> None:
        self.home.write_config(behaviors={"implementer": implementer,
                                          "reviewer": REVIEWER if reviewer is None else reviewer})

    def current(self) -> int:
        return int((self.versions / "current").read_text())

    def tree(self, n: int) -> Path:
        return self.versions / f"v-{n:04d}" / "tree"

    def snapshots(self, attempt: str) -> list[dict]:
        f = self.home.workspace(attempt) / "impl" / ".sia" / "fake-calls.jsonl"
        return [c["snapshot"] for c in map(json.loads, f.read_text().splitlines()) if "snapshot" in c]


# ====================================================================== acceptance 1: the self-change check stops a
# bad candidate

class BrickedCandidateTest(VersionTestCase):
    def test_candidate_without_self_modification_ability_is_stopped_and_running_version_kept(self):
        # The implementer changes the Workflow so it can no longer plan work (SIA lost its way to change itself), and
        # its own checks still pass:
        # the cheap checks cannot stop it, only the self-change check can.
        self.configure({"write_files": {"sia/orchestrate.py": BRICKED_ORCHESTRATE}, "follow_self_check": True})
        r = self.home.sia("run", "trim the code a bit")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertEqual(self.current(), 1)
        self.assertEqual(sorted(p.name for p in self.versions.glob("v-*")), ["v-0001"])
        self.assertTrue((self.tree(1) / "sia" / "orchestrate.py").exists())
        # A failure in plain words: it says the self-change check failed, why, and that the current version did not
        # change; no program error is thrown at the person.
        self.assertIn("SIA's Workflow has a problem", r.stdout)  # the Workflow failure's own words come from another file
        for words in ("The self-change check failed", "standard self-change task", "The current version stays as it is", "version 1"):
            self.assertIn(words, r.stdout)
        self.assertNotIn("Traceback", r.stdout + r.stderr)
        events = [e["event"] for e in self.home.events()]
        self.assertIn("candidate_rejected", events)
        self.assertNotIn("version_installed", events)

    def test_candidate_that_runs_but_cannot_do_the_standard_task_is_stopped_too(self):
        # The Workflow is still there, but the implementer in the new version does not do the task: the Kernel scores
        # the check, not the Workflow's "done".
        self.configure({"write_files": {"sia/greet.py": "print('hello')\n"}})
        r = self.home.sia("run", "add a greeting command")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("The self-change check failed", r.stdout)
        self.assertEqual(self.current(), 1)

    def test_running_version_files_are_untouched_by_a_rejected_candidate(self):
        before = tree_digest(ONE_PASS_ORCHESTRATOR)  # version 1's seed (Home uses this Workflow by default)
        self.configure({"delete_files": ["sia/orchestrate.py"], "write_files": {"sia/domain.py": "broken"},
                        "follow_self_check": True})
        self.home.sia("run", "break it")
        self.assertEqual(tree_digest(self.tree(1) / "sia"), before)


# ====================================================================== acceptance 2: a good candidate is swapped in

class GoodCandidateTest(VersionTestCase):
    def test_good_candidate_passes_the_check_and_becomes_the_running_version(self):
        self.configure(GOOD_IMPL)
        r = self.home.sia("run", "add a greeting command")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.current(), 2)
        self.assertEqual((self.tree(2) / "sia" / "greet.py").read_text(), "print('hello')\n")
        self.assertIn("Swapped in version 2", r.stdout)
        meta = json.loads((self.versions / "v-0002" / "meta.json").read_text())
        self.assertEqual(meta["change_note"], NOTE)
        self.assertEqual(meta["parent"], 1)
        # The usage includes the calls in the self-change check (implementer and reviewer twice each, 0.01 each).
        self.assertEqual(meta["cost_usd"], "0.04")
        # The self-change task works on the check's own copy, which never gets into the version swapped in.
        self.assertEqual(sorted(p.name for p in (self.tree(2) / "sia").glob("selfcheck_*")), [])

    def test_next_attempt_runs_the_new_version(self):
        self.configure(GOOD_IMPL)
        self.home.sia("run", "add a greeting command")
        # Version 2's Workflow is replaced by one that writes a "version mark" into the prompt, to see which one the
        # next Run uses.
        marker = "version two's Workflow at work"
        orchestrate = (self.tree(2) / "sia" / "orchestrate.py").read_text()
        (self.tree(2) / "sia" / "orchestrate.py").write_text(
            orchestrate.replace("work = domain.brief(request)",
                                f"work = domain.brief(request) + {marker!r}"))
        self.configure({})
        self.home.sia("run", "look again")
        f = self.home.workspace("a-0002") / "impl" / ".sia" / "fake-calls.jsonl"
        prompts = [json.loads(line)["prompt"] for line in f.read_text().splitlines()]
        self.assertTrue(prompts and all(marker in p for p in prompts), prompts)


# ====================================================================== acceptance 3: no change note, no swap

class ChangeNoteTest(VersionTestCase):
    def test_candidate_without_change_note_is_refused(self):
        self.configure(GOOD_IMPL, reviewer={})
        r = self.home.sia("run", "add a greeting command")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("No change note", r.stdout)
        self.assertIn("The current version stays as it is", r.stdout)
        self.assertEqual(self.current(), 1)
        # The refusal comes before the self-change check: no plan usage is spent on it.
        self.assertFalse(self.home.workspace("a-0001-check").exists())

    def test_blank_change_note_counts_as_missing(self):
        self.configure(GOOD_IMPL, reviewer={"write_files": {"change-note.md": "  \n\n "}})
        r = self.home.sia("run", "add a greeting command")
        self.assertEqual(r.returncode, 1)
        self.assertIn("No change note", r.stdout)
        self.assertEqual(self.current(), 1)

    def test_note_in_the_passing_verdict_stands_in_for_the_file(self):
        self.configure(GOOD_IMPL, reviewer={"result": {"verdict": "pass", "report": "good", "change_note": NOTE}})
        r = self.home.sia("run", "add a greeting command")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.current(), 2)

    def test_which_note_counts(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / "review").mkdir()

            def note(*results, **extra):
                return review_copy.change_note({"workspace": d, "history": [
                    {"role": "reviewer", "ok": True, "result": x, **extra} for x in results]})
            passed = {"verdict": "pass", "change_note": " from the verdict "}
            self.assertEqual(note(passed), "from the verdict")
            self.assertEqual(note(passed, None, {"done": True}), "from the verdict")  # the wrap-up says no verdict
            self.assertEqual(note(passed, {"change_note": "rewritten"}), "rewritten")  # sent back, given without a verdict
            self.assertEqual(note({"verdict": "pass"}, {"change_note": "rewritten"}), "rewritten")
            self.assertEqual(note({"verdict": "fail"}, {"change_note": "x"}), "")
            self.assertEqual(note(passed, {"verdict": "fail"}), "")  # the last verdict is the one that counts
            self.assertEqual(note(passed, {"verdict": "pass"}), "")
            self.assertEqual(note({"verdict": "fail", "change_note": "x"}), "")
            self.assertEqual(note({"verdict": "pass", "change_note": ["x"]}), "")
            self.assertEqual(note(passed, role="implementer"), "")  # the builder cannot supply it
            self.assertEqual(note(passed, ok=False), "")
            (root / "review" / "change-note.md").write_text("from the file")
            self.assertEqual(note(passed), "from the verdict")  # the one that SIA's own part checked
            for none in ({"verdict": "pass"}, {**passed, "change_note": " \n"}, {**passed, "change_note": ["x"]}):
                self.assertEqual(note(none), "from the file", none)

    def test_attempt_that_changed_nothing_has_no_candidate_and_keeps_the_version(self):
        self.configure({}, reviewer={})
        r = self.home.sia("run", "just look")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("has no change from the current version", r.stdout)
        self.assertEqual(self.current(), 1)


# ====================================================================== acceptance 4: after a roll back, changes go on

class RollbackTest(VersionTestCase):
    def test_rollback_then_a_new_improvement_goes_all_the_way_through(self):
        self.configure(GOOD_IMPL)
        self.assertEqual(self.home.sia("run", "add a greeting command").returncode, 0)
        self.assertEqual(self.current(), 2)

        r = self.home.sia("rollback", "1")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("Rolled back to version 1", r.stdout)
        self.assertEqual(self.current(), 1)
        self.assertTrue(self.tree(2).exists())  # old versions are not deleted and can be swapped back
        self.assertIn("rolled_back", [e["event"] for e in self.home.events()])

        self.configure({"write_files": {"sia/farewell.py": "print('bye')\n"}, "follow_self_check": True})
        r = self.home.sia("run", "add a farewell command")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.current(), 3)
        self.assertTrue((self.tree(3) / "sia" / "farewell.py").exists())
        self.assertFalse((self.tree(3) / "sia" / "greet.py").exists())  # it was changed on version 1
        self.assertEqual(json.loads((self.versions / "v-0003" / "meta.json").read_text())["parent"], 1)

    def test_rollback_to_any_older_version_and_forward_again(self):
        self.configure(GOOD_IMPL)
        self.home.sia("run", "one")
        self.configure({"write_files": {"sia/two.py": ""}, "follow_self_check": True})
        self.home.sia("run", "two")
        self.assertEqual(self.current(), 3)
        self.assertEqual(self.home.sia("rollback", "1").returncode, 0)
        self.assertEqual(self.home.sia("rollback", "3").returncode, 0)
        self.assertEqual(self.current(), 3)

    def test_rollback_to_unknown_or_current_version_is_refused_plainly(self):
        self.configure({})
        self.home.sia("run", "look")
        r = self.home.sia("rollback", "7")
        self.assertEqual(r.returncode, 2)
        self.assertIn("has no version 7", r.stdout)
        r = self.home.sia("rollback", "1")
        self.assertEqual(r.returncode, 2)
        self.assertIn("version 1 is running already", r.stdout)
        self.assertEqual(self.home.sia("rollback", "abc").returncode, 2)

    def test_rollback_is_refused_while_an_attempt_is_running(self):
        self.home.write_config(behaviors={"implementer": {"sleep": 3}})
        bg = self.home.sia_background("run", "take it slow")
        self.addCleanup(lambda: (bg.kill(), bg.communicate()))
        for _ in range(100):
            if self.home.fake_calls():
                break
            time.sleep(0.1)
        r = self.home.sia("rollback", "1")
        self.assertEqual(r.returncode, 2)
        self.assertIn("a Run is going on now", r.stdout)
        bg.communicate(timeout=30)


    def test_rollback_is_refused_while_an_attempt_is_paused(self):
        # A Run paused halfway was done on the old version; resuming and swapping it in would undo the roll back, so
        # the decision maker deals with it first.
        self.configure(GOOD_IMPL)
        self.home.sia("run", "one")
        self.home.write_config(limits={"per_attempt_usd": 0.01, "per_attempt_minutes": 5, "total_usd": 10},
                               behaviors={"implementer": {"cost": 0.01}})
        self.assertEqual(self.home.sia("run", "two").returncode, 3)
        r = self.home.sia("rollback", "1")
        self.assertEqual(r.returncode, 2)
        self.assertIn("paused halfway", r.stdout)
        self.assertEqual(self.current(), 2)


class CrashRecoveryTest(VersionTestCase):
    def test_lost_current_pointer_is_recovered_from_the_newest_version(self):
        self.configure(GOOD_IMPL)
        self.home.sia("run", "one")
        # The Kernel exited by accident after writing version 2 and before recording current.
        (self.versions / "current").unlink()
        self.configure({}, reviewer={})
        r = self.home.sia("run", "two")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.current(), 2)

    def test_a_run_whose_process_was_killed_between_its_work_and_the_checks_goes_on(self):
        """tests/landing_crashes.py kills it in every other place."""
        self.configure(GOOD_IMPL)
        self.home.sia("run", "one")
        # Pretend: its work was written as done, and the process was killed before it staged the candidate.
        shutil.rmtree(self.versions / "v-0002")
        (self.versions / "current").write_text("1\n")
        state = self.home.path / "kernel" / "state" / "attempts" / "a-0001.json"
        a = json.loads(state.read_text())
        a.update(status="succeeded", phase="work", base_version=1)
        state.write_text(json.dumps(a, ensure_ascii=False))
        r = self.home.sia("resume")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.current(), 2)
        self.assertTrue((self.tree(2) / "sia" / "greet.py").exists())
        self.assertIn("exited by accident while the finished change was going in",
                      [e for e in self.home.events() if e["event"] == "attempt_paused"][-1]["reason"])


# ====================================================================== acceptance 5: every Run starts from a fresh
# copy

class FollowTest(VersionTestCase):
    """The Kernel of a home was updated, and with it came another version of SIA's own part."""

    def setUp(self) -> None:
        super().setUp()
        self.code = self.home.path / "own-part"
        shutil.copytree(ONE_PASS_ORCHESTRATOR, self.code)

    def run_with(self, implementer: dict) -> None:
        self.home.write_config(sia_code_dir=str(self.code), behaviors={"implementer": implementer, "reviewer": REVIEWER})
        r = self.home.sia("run", "one more thing")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def update(self, text: str) -> None:
        (self.code / "came.py").write_text(f"# {text}\n")

    def came(self) -> str:
        return (self.tree(self.current()) / "sia" / "came.py").read_text()

    def test_a_home_that_never_changed_it_takes_the_one_that_came_with_the_kernel_once(self):
        self.run_with({})
        self.update("0.4.0")
        self.run_with({})
        self.assertEqual((self.current(), self.came()), (2, "# 0.4.0\n"))
        self.assertEqual((self.home.workspace("a-0002") / "impl" / "sia" / "came.py").read_text(), "# 0.4.0\n")
        self.assertEqual([e["version"] for e in self.home.events() if e["event"] == "seed_version_stored"], [1, 2])
        self.run_with({})
        self.assertEqual(self.current(), 2)
        self.update("0.5.0")
        self.run_with({})
        self.assertEqual((self.current(), self.came()), (3, "# 0.5.0\n"))

    def test_what_a_run_changed_there_stays(self):
        self.run_with(GOOD_IMPL)
        self.update("0.4.0")
        self.run_with({})
        self.assertEqual(self.current(), 2)
        self.assertTrue((self.tree(2) / "sia" / "greet.py").exists())

    def test_a_version_whose_record_cannot_be_read_stays_and_the_next_run_works(self):
        self.run_with({})
        (self.tree(1).parent / "meta.json").write_text("")  # what a power cut can leave
        self.update("0.4.0")
        self.run_with({})
        self.assertEqual(self.current(), 1)

    def test_who_went_back_to_an_older_one_keeps_it(self):
        self.run_with({})
        self.update("0.4.0")
        self.run_with({})
        self.assertEqual(self.home.sia("rollback", "1").returncode, 0)
        self.run_with({})
        self.update("0.5.0")
        self.run_with({})
        self.assertEqual(self.current(), 1)


class FreshCopyTest(VersionTestCase):
    def test_every_attempt_starts_from_an_exact_fresh_copy_of_the_running_version(self):
        # Run 1 makes a mess of the work copy (adds junk, changes and deletes files); the candidate is refused for
        # having no change note.
        self.configure({"snapshot": True, "write_files": {"junk.txt": "left from last time", "sia/domain.py": "messed up"},
                        "delete_files": ["sia/__init__.py"]}, reviewer={})
        self.home.sia("run", "first")
        # When Run 2 starts, the work copy is the same as the current version, with no trace of Run 1.
        self.configure({"snapshot": True}, reviewer={})
        self.home.sia("run", "second")
        self.assertEqual(self.snapshots("a-0002")[0], impl_digest(self.tree(1)))
        self.assertNotEqual(self.home.workspace("a-0001"), self.home.workspace("a-0002"))

    def test_after_a_replacement_the_next_attempt_copies_the_new_version(self):
        self.configure(GOOD_IMPL)
        self.home.sia("run", "add a greeting command")
        self.configure({"snapshot": True}, reviewer={})
        self.home.sia("run", "next one")
        snap = self.snapshots("a-0002")[0]
        self.assertEqual(snap, impl_digest(self.tree(2)))
        self.assertIn("sia/greet.py", snap)

    def test_self_check_also_starts_from_a_fresh_copy_of_the_candidate(self):
        self.configure({**GOOD_IMPL, "snapshot": True})
        self.home.sia("run", "add a greeting command")
        f = self.home.workspace("a-0001-check") / "impl" / ".sia" / "fake-calls.jsonl"
        first = json.loads(f.read_text().splitlines()[0])["snapshot"]
        self.assertEqual(first, impl_digest(self.tree(2)))


# ====================================================================== acceptance 6: the read-only query interface

FIELDS = {"version", "installed_at", "summary", "cost_usd", "current", "self_check"}  # self_check: #90


class QueryTest(VersionTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.configure(GOOD_IMPL)
        self.home.sia("run", "add a greeting command")

    def test_returns_only_the_fixed_fields(self):
        rows = query.versions(self.home.path)
        self.assertEqual([r.version for r in rows], [1, 2])
        for r in rows:
            self.assertEqual({f.name for f in dataclasses.fields(r)}, FIELDS)
        self.assertEqual([r.current for r in rows], [False, True])
        self.assertEqual(rows[1].summary, "Added a greeting command")
        self.assertEqual(rows[1].cost_usd, "0.04")
        self.assertTrue(rows[1].installed_at)

    def test_the_summary_is_what_the_note_says_and_not_its_heading(self):
        for note, says in (("## What changed\n\nReviewers give one reason.\n\n## What ran\nAll tests.", "Reviewers give one reason."),
                           ("## \u6539\u4e86\u4ec0\u4e48\n- A test goes.", "- A test goes."), ("What changed:\nA test goes.", "A test goes."),
                           ("# Order 36: read two projects\n\n## What changed\n- A record.", "Order 36: read two projects"),
                           ("Added a greeting command", "Added a greeting command"), ("## What changed\n", ""), ("", "")):
            with self.subTest(note):
                self.assertEqual(query._summary(note), says)

    def test_follows_rollback(self):
        self.home.sia("rollback", "1")
        self.assertEqual([r.current for r in query.versions(self.home.path)], [True, False])

    def test_gives_no_file_locations(self):
        text = repr(query.versions(self.home.path))
        for leak in (str(self.home.path), "kernel/versions", "tree", "/"):
            self.assertNotIn(leak, text)

    def test_cannot_write_through_it(self):
        before = tree_digest(self.home.path / "kernel")
        rows = query.versions(self.home.path)
        with self.assertRaises(dataclasses.FrozenInstanceError):
            rows[1].current = False
        with self.assertRaises(dataclasses.FrozenInstanceError):
            rows[0].summary = "change it"
        with self.assertRaises((TypeError, AttributeError)):
            rows[0] = rows[1]  # it returns a tuple, so no item can be replaced
        self.assertEqual(tree_digest(self.home.path / "kernel"), before)
        self.assertEqual(query.versions(self.home.path), rows)
        # The interface only reads; it has no write at all.
        public = {n for n, v in vars(query).items()
                  if not n.startswith("_") and callable(v) and getattr(v, "__module__", "") == query.__name__}
        self.assertEqual(public, {"versions", "VersionInfo", "lines", "LineInfo"})

    def test_empty_home_gives_nothing_and_creates_nothing(self):
        empty = Home()
        self.addCleanup(empty.cleanup)
        self.assertEqual(query.versions(empty.path), ())
        self.assertEqual(versions.VersionStore(empty.path / "kernel").made_by(0), "")  # a Run that starts asks who made the newest
        self.assertEqual(list(empty.path.iterdir()), [])

    def test_does_not_expose_exam_limits_or_allowlists(self):
        text = repr(query.versions(self.home.path))
        for secret in ("per_attempt_usd", "total_usd", "limits", "allowlist", "behaviors", "selfcheck"):
            self.assertNotIn(secret, text)


if __name__ == "__main__":
    unittest.main()
