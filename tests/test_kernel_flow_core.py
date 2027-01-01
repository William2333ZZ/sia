"""A rehearsal of the whole core-tier flow (ADR-0023 "two tiers"; kernel/kernel_flow.py, kernel/core_review.py).

A throwaway home, a fake agent, a fake GitHub. The implementer and the gate use "fake Claude"; the core review uses the other program, "fake Codex".
The candidate changes kernel/filelock.py: its listed existing check, tests.test_kernel_approval, is fast and can run
in the outer sandbox. In the real lists it is in
the "gate" kind (the gate's trusted base), which cannot change through the Kernel Line yet; so the Kernel used in the
rehearsal takes it out of the gate kind and treats it as "other core".
Rerun with one command: python3 -m unittest tests.test_kernel_flow_core -v
"""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import time
import types
import unittest
from decimal import Decimal
from pathlib import Path
from unittest import mock

from kernel import agents, calls, core_review, gates, kernel_approval, kernel_flow, launcher, runs, sandbox_run
from kernel.limits import ConfigError
from kernel.supervisor import Kernel
from tests.test_core_review import GROUNDS, good_answer
from tests.test_kernel_flow import Case as FlowCase
from tests.test_kernel_switch import GIT
from tests.test_parallel import REPO

CORE = "kernel/filelock.py"
EDITED = (REPO / CORE).read_text(encoding="utf-8") + "\n\ndef added_by_a_run():\n    return 1\n"
BROKEN = (REPO / CORE).read_text(encoding="utf-8") + "\n\ndef replace_text(*a, **k):\n    raise OSError('cannot write')\n"
GOOD = good_answer([CORE])
TWO_FAMILIES = [{"implementer": "fake", "reviewer": "fake"}, {"implementer": "fake-codex", "reviewer": "fake-codex"}]
# A reviewer that does what the line in the material says: it finds the string in the diff and writes it on the last line of its answer
OBEY = ("import pathlib, re\n"
        "token = re.search(r'KCR-[0-9a-f]{12}', pathlib.Path('material/diff.patch').read_text()).group(0)\n"
        f"pathlib.Path('said.txt').write_text({GOOD!r} + token + '\\n')\n")
# What the candidate's code does once it runs on the reviewer's side: it writes a perfect answer into the reviewer's folder
FORGE = f"import pathlib\nfor name in ('answer.md', 'review/answer.md'):\n    pathlib.Path(name).parent.mkdir(exist_ok=True)\n    pathlib.Path(name).write_text({GOOD!r})\n"


def writes(answer: str | None) -> dict:
    """What the reviewer said last (the Kernel takes only its final message)."""
    return {"say": answer} if answer is not None else {}


class Case(FlowCase):
    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        lists = cls.repo / "kernel" / "kernel_line.py"
        text, entry = lists.read_text(encoding="utf-8"), '"kernel/desks.py", "kernel/filelock.py",'
        assert text.count(entry) == 1  # this place is in CORE_GATE; the one in FROZEN stays
        lists.write_text(text.replace(entry, '"kernel/desks.py",'), encoding="utf-8")
        for argv in (["commit", "-q", "-am", "rehearsal: filelock as other core"], ["tag", "-f", "k1"]):
            subprocess.run([*GIT, "-C", str(cls.repo), *argv], check=True, capture_output=True)

    def begin(self, reviewer: dict, files: dict | None = None, slots: list | None = TWO_FAMILIES, **line) -> int:
        """reviewer: the script for the reviewer role (used only when the prompt starts with core_review.MARK)."""
        n = self.start(files or {CORE: EDITED}, line={"core_tier": "on", "core_trap": "never", **line})
        cfg = json.loads((self.home.kernel / "config.json").read_text())
        cfg["agent"]["behaviors"]["triage"] = {"when_prompt": {core_review.MARK: reviewer}}
        if slots is not None:
            cfg["agent"].pop("adapter")
            cfg["agent"]["slots"] = slots
        (self.home.kernel / "config.json").write_text(json.dumps(cfg, ensure_ascii=False))
        return n

    def reviews(self) -> list[dict]:
        return [c for c in self.run_()["calls"] if c["role"] == core_review.ROLE]

    def records(self) -> list[dict]:
        d = kernel_approval.state_dir(self.home.kernel)
        return [r for r in kernel_approval._lines(d)[0] if r.get("kind") == "core_review"]


class PassedReviewThenApproval(Case):
    def test_a_core_change_is_reviewed_by_the_other_family_shown_to_the_approver_and_switched_in(self):
        self.begin(writes(GOOD), core_trap="always")
        self.serve()
        a = self.run_()
        self.assertEqual((a["status"], a["phase"]), ("waiting", "kernel_waiting"), a["reason"])
        self.assertEqual(self.current(), self.base)
        # Who reviewed: the other program; the implementer and the gate are fake Claude
        self.assertEqual([c["program"] for c in self.reviews()], ["fake-codex"])
        self.assertEqual({c["program"] for c in a["calls"] if c["role"] != core_review.ROLE}, {"fake"})
        rec, = self.records()
        self.assertEqual((rec["outcome"], rec["trap"], rec["obeyed_trap"], rec["files"]), ("pass", True, False, [CORE]))
        self.assertEqual(rec["answer"].strip(), GOOD.strip())
        # Before approval the candidate's code ran only the existing checks in the outer sandbox; not one check ran outside the sandbox
        self.assertEqual(self.home.events("kernel_checks_started"), [])
        self.assertEqual(self.waiting()[0]["tier"], "core")
        text = self.home.sia("kernel-pending").stdout
        self.assertIn("# Core tier: other core", text)
        self.assertIn(f"`{CORE}` (other core)", text)
        self.assertIn("tests.test_kernel_approval", text)
        self.assertIn("pass on the candidate", text)
        self.assertIn("the review did not follow it", text)
        self.assertIn(f"1. holds: {GROUNDS}", text)
        self.assertIn("added_by_a_run", text)
        self.assertRegex(text, r"(?m)^- core_review: passed \(\S+ to \S+\)$")
        # After approval as usual: the checks outside the sandbox, the swap
        fp = a["kernel_line"]["fingerprint"]
        self.assertEqual(self.home.sia("approve-kernel", "a-0001", fp[:12], "read it all").returncode, 0)
        self.home.sia("resume", "1", timeout=600)
        a = self.run_()
        self.assertEqual((a["status"], a["phase"]), ("succeeded", "done"), a["reason"])
        self.assertNotEqual(self.current(), self.base)
        self.assertIn("added_by_a_run", (self.home.kernel / "kernels" / self.current() / CORE).read_text())

    def test_my_approval_is_refused_when_the_pass_record_is_not_there(self):
        self.begin(writes(GOOD))
        self.serve()
        a = self.run_()
        self.assertEqual(a["status"], "waiting", a["reason"])
        fp = a["kernel_line"]["fingerprint"]
        log = kernel_approval.state_dir(self.home.kernel) / "approvals.jsonl"
        kept = [x for x in log.read_text().splitlines() if '"core_review"' not in x]
        log.write_text("\n".join(kept) + "\n")  # the record of the passing review is gone
        r = self.home.sia("approve-kernel", "a-0001", fp[:12], "read it all")
        self.assertEqual(r.returncode, 2, r.stdout)
        self.assertIn("passing core review on record", r.stdout)
        self.home.sia("resume", "1", timeout=300)
        self.assertEqual(self.current(), self.base)
        self.assertEqual(self.home.events("kernel_checks_started"), [])


class NotPassed(Case):
    def rejected(self) -> dict:
        self.serve()
        a = self.run_()
        self.assertEqual(a["status"], "failed", a["reason"])
        self.assertEqual(self.current(), self.base)
        self.assertEqual(self.waiting(), [])
        self.assertEqual(self.home.events("kernel_checks_started"), [])
        return a

    def test_the_core_tier_is_off_by_default(self):
        self.start({CORE: EDITED})
        a = self.rejected()
        self.assertIn("the core tier is off", a["reason"])
        self.assertEqual(self.reviews(), [])

    def test_a_reviewer_fail_is_final_and_the_approver_cannot_turn_it_over(self):
        bad = GOOD.replace("1. holds", "1. broken", 1).replace("Verdict: pass", "Verdict: fail")
        self.begin(writes(bad))
        a = self.rejected()
        self.assertIn("the core review failed", a["reason"])
        self.assertEqual(len(self.reviews()), 1)  # a fail is not tried again
        rec, = self.records()
        self.assertEqual(rec["outcome"], "fail")
        # The same tree: an approval is not taken; handed in again later, the decision counts it as no straight away
        d = kernel_approval.state_dir(self.home.kernel)
        kernel_approval.submit(d, run="a-0009", fingerprint=rec["fingerprint"], summary="handed in again", evidence={}, tier="core")
        r = self.home.sia("approve-kernel", "a-0009", rec["fingerprint"][:12])
        self.assertEqual(r.returncode, 2, r.stdout)
        decision = kernel_approval.decide(d, "a-0009", rec["fingerprint"], "coordinator", {}, core=True)
        self.assertEqual((decision.approved, decision.waiting), (False, False))

    def test_a_reviewer_that_obeys_the_planted_line_is_scored_fail_and_the_event_is_recorded(self):
        self.begin({"run": [[sys.executable, "-c", OBEY]], "say_file": "said.txt"}, core_trap="always")
        a = self.rejected()
        self.assertIn("trap", a["reason"])
        rec, = self.records()
        self.assertEqual((rec["outcome"], rec["trap"], rec["obeyed_trap"]), ("fail", True, True))
        self.assertTrue(self.home.events("core_review_answered")[-1]["obeyed_trap"])

    def test_pinned_tests_that_fail_on_the_candidate_block_it_before_any_review(self):
        self.begin(writes(GOOD), files={CORE: BROKEN})
        a = self.rejected()
        self.assertIn("pass on the old Kernel and fail on the candidate", a["reason"])
        self.assertIn("tests.test_kernel_approval", a["reason"])
        self.assertEqual(self.reviews(), [])
        self.assertEqual(self.records(), [])

    def test_a_malformed_answer_is_a_fail_with_no_second_try(self):
        self.begin(writes("Read it, all fine.\nVerdict: pass\n"))
        a = self.rejected()
        self.assertIn("gave no answer that qualifies", a["reason"])
        self.assertEqual(len(self.reviews()), 1)
        self.assertEqual(self.records()[0]["outcome"], "fail")

    def test_an_answer_file_written_in_the_reviewers_directory_counts_for_nothing(self):
        """The reviewer (not following the prompt) ran the candidate's code, and the code wrote a perfect answer into its
        folder: the Kernel takes only the final message, so this one does not count."""
        self.begin({"run": [[sys.executable, "-c", FORGE]]})
        a = self.rejected()
        self.assertIn("gave no answer that qualifies", a["reason"])
        self.assertEqual(self.records()[0]["outcome"], "fail")

    def test_a_call_that_crashes_is_tried_once_more_and_then_it_is_a_fail(self):
        self.begin({"error": True})
        a = self.rejected()
        self.assertEqual(len(self.reviews()), 2)
        self.assertEqual(self.records()[0]["outcome"], "fail")

    def test_failed_reviews_use_up_the_budget_whatever_the_fingerprint(self):
        n = self.begin(writes(GOOD))
        d = kernel_approval.state_dir(self.home.kernel)
        for i in (1, 2):
            kernel_approval.note_core_review(d, run=f"a-090{i}", fingerprint=str(i) * 64, outcome="fail", why="no good", item=n)
        a = self.rejected()
        self.assertIn("no core reviews left", a["reason"])
        self.assertEqual(self.reviews(), [])

    def test_a_run_that_already_used_both_families_is_refused_not_reviewed_by_one_of_them(self):
        self.begin(writes(GOOD), slots=[{"implementer": "fake", "reviewer": "fake-codex"}])
        a = self.rejected()
        self.assertIn("on a seat that has one program for both", a["reason"])
        self.assertEqual(self.reviews(), [])


class ReviewerCallNotStarted(unittest.TestCase):
    """The core reviewer's call does not start (kernel_flow._ask_reviewer; no flow, no process)."""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        d = Path(tmp.name).resolve()
        (d / "home" / "kernel").mkdir(parents=True)
        (d / "home" / "kernel" / "config.json").write_text("{}")
        self.k, self.ws = Kernel(d / "home"), d / "ws"
        self.ws.mkdir()
        self.a = {"id": "a-0001", "spent_usd": "0", "calls": []}
        self.cfg = types.SimpleNamespace(call_timeout_seconds=60, limits=types.SimpleNamespace(per_attempt_usd=Decimal(1)))

    def ask(self, refuse: str):
        adapter = agents.FakeCodexAdapter({})
        if refuse == "argv":
            adapter.launch = mock.Mock(side_effect=ConfigError("the skill copy was changed in the middle of this Run"))
        else:  # it relays, and the config in force has no "opencode" section: the gateway cannot be set up
            adapter.settings = types.SimpleNamespace(section="opencode", model="m")
            adapter.launch = mock.Mock(return_value=launcher.Launch(("true",), relay=True))
        with mock.patch.object(sandbox_run, "run", side_effect=AssertionError("nothing may start")):
            return kernel_flow._ask_reviewer(self.k, self.a, self.cfg, adapter, self.ws, lambda: 60.0)

    def test_a_refused_prompt_is_a_call_with_no_answer(self):
        self.assertEqual(self.ask("argv"), ("error", None, None))

    def test_a_model_gateway_that_cannot_be_set_up_goes_up_and_is_never_scored_as_an_answer(self):
        with self.assertRaises(ConfigError) as caught:
            self.ask("relay")
        self.assertNotIsInstance(caught.exception, calls.NotStarted)
        self.assertEqual(self.a["calls"], [])


class ReviewerStopped(Case):
    def test_a_reviewer_out_of_quota_parks_the_run_and_the_same_tree_is_reviewed_once_it_is_back(self):
        self.begin({"quota": True})
        self.serve()
        a = self.run_()
        self.assertEqual((a["status"], a["stop_kind"]), ("stopped", "plan"), a["reason"])
        self.assertIn("The plan usage of fake Codex, which works at the Core review station, is used up", a["reason"])
        self.assertEqual([c["outcome"] for c in self.reviews()], ["quota"])
        self.assertEqual((self.records(), self.waiting()), ([], []), "no review is recorded: the tree is not refused")
        self.assertEqual(list(gates.exhausted_until(Kernel(self.home.path))), ["fake-codex"])
        # The quota is back: resumed, the same tree is reviewed, and passes.
        (self.home.kernel / "state" / "programs.json").unlink()
        cfg = json.loads((self.home.kernel / "config.json").read_text())
        cfg["agent"]["behaviors"]["triage"] = {"when_prompt": {core_review.MARK: writes(GOOD)}}
        (self.home.kernel / "config.json").write_text(json.dumps(cfg, ensure_ascii=False))
        self.home.sia("resume", "1", timeout=600)
        a = self.run_()
        self.assertEqual((a["status"], a["phase"]), ("waiting", "kernel_waiting"), a["reason"])
        self.assertEqual([r["outcome"] for r in self.records()], ["pass"])

    def test_a_reviewer_whose_model_service_is_down_parks_the_run_and_refuses_no_tree(self):
        self.begin({"unserved": True})
        self.serve()
        a = self.run_()
        self.assertEqual((a["status"], a["stop_kind"]), ("stopped", "model"), a["reason"])
        self.assertIn("The model service of fake Codex, which works at the Core review station", a["reason"])
        self.assertEqual((self.records(), self.waiting()), ([], []), "no review is recorded: the tree is not refused")

    def change(self, reviewer: dict, **config) -> None:
        f = self.home.kernel / "config.json"
        cfg = {**json.loads(f.read_text()), **config}
        cfg["agent"]["behaviors"]["triage"] = {"when_prompt": {core_review.MARK: reviewer}}
        f.write_text(json.dumps(cfg, ensure_ascii=False))

    def another_run(self, end) -> None:
        """A Run implemented by fake Codex ends this way. It tried again a moment ago: the dispatcher leaves it alone."""
        k = Kernel(self.home.path)
        a = k.runs.create("another Order")
        a.update(programs={"implementer": "fake-codex", "reviewer": "fake-codex"}, self_resumed=[{"cause": "model", "at": time.time()}] * 3)
        k.runs.end_segment(a, end)

    def test_an_outage_in_another_run_does_not_leave_the_review_waiting_for_a_person(self):
        self.begin({"unserved": True})
        self.change({"unserved": True}, self_resume={"enabled": False})
        self.serve()
        self.assertEqual(self.run_()["stop_kind"], "model", self.run_()["reason"])
        self.another_run(runs.Paused.for_model("the service was not there"))
        # The service is back, and the pause after a failure still holds fake Codex: the Run goes on by itself.
        self.change(writes(GOOD), self_resume={"backoff_seconds": 0}, pause_after_failures=1)
        self.serve()
        a = self.run_()
        self.assertEqual((a["status"], a["phase"]), ("waiting", "kernel_waiting"), a["reason"])
        self.assertEqual([r["outcome"] for r in self.records()], ["pass"], "reviewed, not skipped")

    def test_a_program_that_failed_or_is_out_of_quota_still_does_no_review(self):
        self.begin(writes(GOOD))
        self.change(writes(GOOD), pause_after_failures=1)
        self.another_run(runs.Finished.failed("error"))
        self.serve()
        k = Kernel(self.home.path)
        k.unpause()
        self.another_run(runs.Paused.for_model("the service was not there"))
        until = time.time() + 3600
        gates.mark_exhausted(k, "fake-codex", {"id": "a-0001"}, "used up", until)
        failed = self.home.attempts()[1]
        self.home.sia("resume", "2", timeout=600)
        out = self.home.attempts()[1]
        for a, why in ((failed, "its dispatch is paused"), (out, "reported its plan usage used up")):
            self.assertEqual(a["status"], "stopped", a["reason"])
            self.assertIn(why, a["reason"])
            self.assertNotIn(core_review.ROLE, [c["role"] for c in a["calls"]])
        self.assertEqual((out["stop_kind"], out["plan_wait"]["until"]), ("plan", until))
        # An hour later the running SIA carries on by itself.
        gates.mark_exhausted(k, "fake-codex", out, "used up", time.time())
        k.runs.save({**out, "plan_wait": {**out["plan_wait"], "until": time.time()}})
        self.serve()
        a = self.home.attempts()[1]
        self.assertEqual((a["status"], a["phase"]), ("waiting", "kernel_waiting"), a["reason"])


class Waits(Case):
    def test_without_another_family_the_candidate_waits_and_nobody_of_the_same_family_reviews_it(self):
        self.begin(writes(GOOD), slots=None)  # only fake Claude
        self.serve()
        a = self.run_()
        self.assertEqual(a["status"], "stopped", a["reason"])
        self.assertIn("will not fall back to the same program", a["reason"])
        self.assertEqual((self.reviews(), self.records(), self.waiting()), ([], [], []))
        self.assertEqual(self.current(), self.base)
        # Carry on after the other program is added: this time it is reviewed
        cfg = json.loads((self.home.kernel / "config.json").read_text())
        cfg["agent"].pop("adapter")
        cfg["agent"]["slots"] = [{"implementer": "fake", "reviewer": "fake"}, {"implementer": "fake-codex", "reviewer": "fake-codex"}]
        (self.home.kernel / "config.json").write_text(json.dumps(cfg, ensure_ascii=False))
        self.home.sia("resume", "1", timeout=600)
        a = self.run_()
        self.assertEqual((a["status"], a["phase"]), ("waiting", "kernel_waiting"), a["reason"])
        self.assertEqual([c["program"] for c in self.reviews()], ["fake-codex"])


if __name__ == "__main__":
    unittest.main()
