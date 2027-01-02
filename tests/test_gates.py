"""Dispatch gates (ADR-0021): unattended, pause new work only when something is really wrong, per program, and never cut off a Run in progress.

- Failing in a row: a program's last N Runs all failed -> pause new work for it until the decision maker runs `sia unpause`;
- Plan limit hit: the Run counts as stopped (not failed, approval not withdrawn), dispatch to that program pauses, and at
  the reset time dispatch and resume go on by themselves;
- Little room on the disk: nothing new starts, for any program, until there is more;
- Each Run's limits, stop and rollback as before (see test_plan_usage, test_kernel_skeleton).

Fake agents only. Rerun with one command: python3 -m unittest tests.test_gates -v
"""

from __future__ import annotations

import json
import shutil
import tempfile
import time
import types
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

from kernel import agents, gates, parallel, resuming, runs
from tests.test_parallel import Case as ParallelCase, impl_writes

FAILS = {"turns": [{"error": True, "result": {"skill": "implement"}}]}


class Died(BaseException):
    """The process ended at this point."""


def died() -> None:
    raise Died


def a_run_fails(k) -> None:
    """A Run of fake's ends as failed (one in another slot, ending at that moment)."""
    a = k.runs.create("ends while an unpause is being written")
    a["programs"] = {"implementer": "fake", "reviewer": "fake"}
    k.runs.end_segment(a, runs.Finished.failed("error"))


def unpause_cut(k, unpause, between) -> None:
    """Call unpause(), and between() right after the first of its two writes, whichever order they come in:
    the dispatch_unpaused event in the record and the time in gates.json (#775)."""
    first = []

    def after(write, counts):
        def wrapped(*args, **kwargs):
            out = write(*args, **kwargs)
            if counts(*args) and not first:
                first.append(write)
                between()
            return out
        return wrapped

    with mock.patch.object(gates, "clear", after(gates.clear, lambda *_: True)), \
            mock.patch.object(k.record, "event", after(k.record.event, lambda kind, *_: kind == "dispatch_unpaused")):
        unpause()


class Case(ParallelCase):
    def config(self, **values) -> None:
        f = self.home.kernel / "config.json"
        cfg = json.loads(f.read_text())
        cfg.update(values)
        f.write_text(json.dumps(cfg, ensure_ascii=False))

    def two_programs(self) -> None:
        f = self.home.kernel / "config.json"
        cfg = json.loads(f.read_text())
        cfg["agent"]["slots"] = [{"implementer": "fake", "reviewer": "fake"},
                                 {"implementer": "fake-codex", "reviewer": "fake-codex"}]
        f.write_text(json.dumps(cfg, ensure_ascii=False))

    def by_item(self) -> dict:
        return {a["item"]["number"]: a for a in self.home.attempts()}

    def kernel(self):
        from kernel.supervisor import Kernel
        return Kernel(str(self.home.path))

    def paused_by_the_last_of(self, count: int):
        """count Runs of fake's fail one after another, each but the last followed by `sia unpause`. With a pause
        after one failure, fake is now paused by the last Run alone."""
        self.home.setup({n: FAILS for n in range(1, count + 1)}, parallel=2)
        self.config(pause_after_failures=1)
        for n in range(1, count + 1):
            if n > 1:
                self.assertEqual(self.home.sia("unpause").returncode, 0)
            self.home.file_and_approve(title=f"Order {n}", body=f"Acceptance: item {n}.")
            self.serve()
        k = self.kernel()
        self.assertEqual(gates.failure_streak(k, 1), {"fake": [count]})
        return k


class FailureStreak(Case):
    def test_a_streak_pauses_new_work_without_interrupting_the_run_in_progress_and_unpause_resumes(self):
        # Order 1 is slow and fails by itself at the end; Order 2 fails at once.
        slow = {"turns": [{"result": {"skill": "implement"}, "sleep": 3}, {"error": True, "result": {}}]}
        self.home.setup({1: slow, 2: FAILS, 3: impl_writes({"sia/three.py": "Z = 1\n"})}, parallel=2)
        self.config(pause_after_failures=1)
        one, two = self.approve(2)
        self.serve()
        by_item = self.by_item()
        self.assertEqual(by_item[two]["status"], "failed")
        paused = self.home.events("dispatch_paused")
        self.assertEqual([(e["program"], e["gate"]) for e in paused], [("fake", "failures")])
        # The gate closes when Order 2 fails, and Order 1 in progress is not cut off: it goes on calling and ends on its own result.
        ev = self.home.events()
        closed_at = ev.index(paused[0])
        self.assertTrue(any(e["event"] == "call_started" and e["attempt"] == by_item[one]["id"]
                            for e in ev[closed_at:]))
        self.assertEqual(by_item[one]["status"], "failed")
        self.assertIn("error", by_item[one]["reason"])
        # While closed: new approvals are not dispatched, and `sia status` says which gate, the numbers behind it, and how to reopen.
        three = self.home.file_and_approve(title="third", body="Acceptance: the third.")
        self.serve(expect=3)
        self.assertEqual(len(self.home.attempts()), 2)
        status = self.home.sia("status", "--all").stdout
        self.assertIn("SIA paused new work for fake Claude", status)
        self.assertIn(f"the last 1 Runs with fake Claude (Runs {by_item[one]['number']}) all failed", status)
        self.assertIn("sia unpause", status)
        held, = json.loads(self.home.sia("status", "--json").stdout)["held_programs"]
        self.assertEqual([held[x] for x in ("label", "kind", "until", "settled_by")], ["fake Claude", "failures", None, "sia unpause"])
        # The decision maker reopens: counting starts over now, and dispatch goes on.
        r = self.home.sia("unpause")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("reopened", r.stdout)
        self.serve()
        self.assertEqual(self.by_item()[three]["status"], "succeeded")
        self.assertNotIn("SIA paused", self.home.sia("status", "--all").stdout)

    def test_successes_and_abandoned_runs_break_or_skip_the_count(self):
        from kernel import gates
        self.home.setup({1: FAILS, 2: impl_writes({"sia/ok.py": "X = 1\n"}), 3: FAILS}, parallel=2)
        self.config(pause_after_failures=2)
        self.approve(1)
        self.serve()
        self.home.file_and_approve(title="one that works", body="Acceptance: it works.")
        self.serve()
        self.home.file_and_approve(title="another failure", body="Acceptance: it fails.")
        self.serve()
        statuses = [a["status"] for a in self.home.attempts()]
        self.assertEqual(statuses, ["failed", "succeeded", "failed"])
        k = self.kernel()
        self.assertEqual(gates.failure_streak(k, 2), {})  # a version was swapped in between: not in a row

    def test_one_program_paused_leaves_the_other_working(self):
        self.home.setup({1: FAILS, 2: impl_writes({"sia/two.py": "Y = 1\n"})}, parallel=2)
        self.config(pause_after_failures=1)
        self.two_programs()
        self.approve(1)
        self.serve()
        self.assertEqual(self.home.attempts()[0]["status"], "failed")
        self.assertEqual(self.home.attempts()[0]["programs"]["implementer"], "fake")
        self.home.file_and_approve(title="second", body="Acceptance: the second.")
        self.serve()
        second = self.home.attempts()[1]
        self.assertEqual(second["status"], "succeeded", second["reason"])
        self.assertEqual(second["programs"]["implementer"], "fake-codex")  # dispatch goes only to the program not held back

    def test_an_unpause_cut_short_between_its_two_writes_still_holds(self):
        k = self.paused_by_the_last_of(2)
        with self.assertRaises(Died):
            unpause_cut(k, k.unpause, died)
        self.assertEqual(gates.failure_streak(k, 1), {})

    def test_a_run_that_fails_while_an_unpause_is_written_counts(self):
        k = self.paused_by_the_last_of(1)
        unpause_cut(k, k.unpause, lambda: a_run_fails(k))
        self.assertEqual(gates.failure_streak(k, 1), {"fake": [2]})


class RefusedCandidates(unittest.TestCase):
    """#780: a Kernel candidate the approver or the Kernel Line's static gate refused is the review working, not the
    program failing. Its Run still ends as failed; it neither counts toward the pause nor breaks a streak."""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.k = types.SimpleNamespace(kernel_dir=Path(tmp.name))
        (self.k.kernel_dir / "records").mkdir()
        self.attempts, self.lines = [], []

    def failed(self, **cause) -> int:
        number = len(self.attempts) + 1
        self.attempts.append({"id": f"a-{number:04d}", "number": number, "programs": {"implementer": "fake"}})
        self.lines.append({"time": "2026-01-01T00:00:00Z", "event": "attempt_ended", "attempt": f"a-{number:04d}",
                           "status": "failed", **cause})
        return number

    def streak(self, n: int) -> dict:
        (self.k.kernel_dir / "records" / "events.jsonl").write_text("".join(json.dumps(x) + "\n" for x in self.lines))
        return gates.failure_streak(self.k, n, self.attempts)

    def test_five_refused_candidates_in_a_row_do_not_pause_and_a_real_failure_among_them_counts(self):
        for by in ("approver", "gate", "approver", "approver", "gate"):
            self.failed(refused_by=by)
        self.assertEqual(self.streak(5), {})
        real = self.failed()
        self.failed(refused_by="approver")
        self.assertEqual(self.streak(1), {"fake": [real]})
        again = self.failed()
        self.assertEqual(self.streak(2), {"fake": [real, again]})


class ModelServiceDown(Case):
    """A Run paused because its model service was not there counts toward the pause like a failed one (ADR-0021)."""

    def setUp(self) -> None:
        super().setUp()
        self.home.setup({}, parallel=2)
        self.k = self.kernel()

    def ends(self, end, a: dict | None = None) -> dict:
        a = a or self.k.runs.create("an Order")
        a["programs"] = {"implementer": "fake", "reviewer": "fake"}
        self.k.runs.end_segment(a, end)
        return a

    def streak(self, n: int) -> dict:
        return gates.failure_streak(self.k, n)

    def test_each_run_counts_once_by_its_last_ending(self):
        down, broke = runs.Paused.for_model("the service was not there"), runs.Finished.failed("error")
        one = self.ends(down)
        for _ in range(3):
            self.ends(down, one)
        self.assertEqual(self.streak(2), {}, "one Run, however often it tried")
        self.ends(broke)
        self.assertEqual(self.streak(2), {"fake": [1, 2]})
        self.ends(runs.Paused.for_github("GitHub did not answer"))
        self.assertEqual(self.streak(2), {"fake": [1, 2]}, "no other pause counts or breaks the count")
        self.k.record.event("version_installed", one["id"])
        self.ends(runs.Finished.succeeded("done"), one)
        self.ends(down)
        self.assertEqual(self.streak(2), {}, "a success in between resets it")
        five = self.ends(down)
        self.assertEqual(self.streak(2), {"fake": [4, 5]})
        self.ends(runs.Finished.abandoned("dropped"), five)
        self.assertEqual(self.streak(2), {}, "an abandoned Run does not count")

    def test_the_gate_says_whether_only_an_outage_closed_it(self):
        def outage(n: int) -> bool:
            gate = gates.paused(self.k, types.SimpleNamespace(pause_after_failures=n), None)["fake"]
            self.assertEqual("Dispatch reopens by itself" in gates.text(gate), gate.outage, "what a person has to do")
            self.assertEqual("or stopped without their model service" in gate.why, gate.outage)
            return gate.outage
        self.ends(runs.Finished.failed("error"))
        self.assertFalse(outage(1))
        self.ends(runs.Paused.for_model("the service was not there"))
        self.assertFalse(outage(1), "closed before the outage: a person opens it")
        self.assertIn("(Runs 1) all failed. Work", gates.text(gates.paused(self.k, types.SimpleNamespace(pause_after_failures=1), None)["fake"]))
        self.assertTrue(outage(2))
        gates.mark_exhausted(self.k, "fake", {"id": "a-0001"}, "used up", time.time() + 60)
        self.assertFalse(outage(2), "a plan limit is no outage")

    def test_the_person_hears_when_the_pause_begins_to_wait_for_them(self):
        """It was to open by itself. Then one Run finds its model gone, and the others fail once their service is back."""
        self.config(pause_after_failures=2)
        state = self.home.kernel / "state" / "gates.json"

        def hears() -> str:
            new, _ = gates.announce(self.k, gates.paused(self.k, self.k.config.checked(), None))
            wrote = state.stat().st_mtime_ns
            self.assertEqual((gates.announce(self.k, gates.paused(self.k, self.k.config.checked(), None)), state.stat().st_mtime_ns),
                             (([], []), wrote), "they hear of it once, and a quiet round writes nothing")
            return " ".join(g.recover for g in new)
        broke, down = runs.Finished.failed("error"), runs.Paused.for_model("the service was not there")
        gone = runs.Paused.for_gone_model("its model is gone", {"program": "fake", "model": "m", "fix": "Name another model"})
        one, two, three, four = (self.ends(down) for _ in range(4))
        # As an older Kernel left it, which told of one trouble only.
        gates._update(self.k, "told", lambda _: {"fake": "failures"})
        gates._update(self.k, "heard", lambda _: {"fake": {"failures": 0}})
        self.assertIn("Dispatch reopens by itself", hears())
        with mock.patch.object(agents, "still_gone", return_value=True):
            self.ends(gone, four)
            self.assertIn("Name another model, and it reopens by itself", hears())
            for again in (down, gone):
                self.ends(again, four)
                self.assertEqual(hears(), "", "they know of both")
            self.ends(broke, one)
            self.assertEqual(hears(), "", "the others may still succeed")
            self.ends(broke, two)
            self.assertIn("Read the reasons, then run `sia unpause`", hears())
            self.ends(gone, three)
            self.assertEqual(hears(), "", "another model alone would not reopen it now")

    def test_a_run_that_crashed_since_waits_only_for_what_a_person_has_to_open(self):
        self.ends(runs.Finished.failed("error"))
        self.ends(runs.Paused.crashed("its process is gone"), self.ends(runs.Paused.for_model("the service was not there")))
        for n, when in ((1, "later"), (2, "now")):  # the failed Run alone closed it, and only both together
            closed = gates.paused(self.k, types.SimpleNamespace(pause_after_failures=n), None)
            (_, verdict), = resuming.Resumer(self.k).verdicts(self.k.runs.current(), (), True, closed)
            self.assertEqual((verdict.when, verdict.cause), (when, "crash"), n)

    def test_unpause_starts_the_count_over(self):
        self.config(pause_after_failures=1)
        self.ends(runs.Paused.for_model("the service was not there"))
        self.assertEqual(self.streak(1), {"fake": [1]})
        self.k.unpause()
        self.assertEqual(self.streak(1), {})


class OnePlace(Case):
    def test_a_streak_ends_serve_until_idle_with_what_stopped_it(self):
        self.home.setup({1: FAILS, 2: FAILS, 3: impl_writes({"sia/z.py": "Z = 1\n"})}, parallel=None)
        self.config(pause_after_failures=2)
        self.approve(3)
        out = self.serve(expect=3).stdout
        self.assertIn("the last 2 Runs", out)
        self.assertNotIn("No approved work is left", out)
        self.assertEqual(len(self.home.attempts()), 2)

    def test_a_login_that_fails_between_two_orders_ends_it_too(self):
        self.home.setup({1: impl_writes({"sia/one.py": "X = 1\n"}, sleep=3), 2: impl_writes({"sia/two.py": "Y = 1\n"})}, parallel=None)
        self.approve(2)
        proc = self.home.background("serve", "--until-idle")
        self.addCleanup(proc.kill)
        self.home.wait_for(lambda: self.home.events("call_started"))
        agent = json.loads((self.home.kernel / "config.json").read_text())["agent"]
        self.config(agent={**agent, "behaviors": {**agent["behaviors"], "login_check": "fail"}})
        login = self.home.kernel / "state" / "login.json"
        login.write_text("{}")  # an hour later: the check is due
        out, err = proc.communicate(timeout=120)
        self.assertEqual((proc.returncode, [a["status"] for a in self.home.attempts()]), (3, ["succeeded"]), out + err)
        self.assertIn("the login of fake Claude does not work", out)
        self.assertIn("claude-login", out)
        self.assertNotIn("No approved work is left", out)

    def test_so_does_a_program_that_is_no_longer_set_up(self):
        self.home.setup({1: impl_writes({"sia/one.py": "X = 1\n"})}, parallel=None)
        why = "SIA did not start: the program is gone. Install it again."
        with mock.patch.object(parallel.InUse, "why_not_start", return_value=why):
            k = self.kernel()
            self.assertEqual(parallel.serve(k, until_idle=True)[0], 0, "no Order is in line")
            self.approve(1)
            code, text = parallel.serve(k, until_idle=True)
        self.assertEqual((code, text), (2, why))
        self.assertEqual(self.home.attempts(), [])

    def test_so_does_a_disk_that_is_nearly_full_and_with_more_room_the_same_order_is_done(self):
        self.home.setup({1: impl_writes({"sia/one.py": "X = 1\n"})}, parallel=None)
        self.approve(1)
        k = self.kernel()
        with mock.patch.object(shutil, "disk_usage", return_value=types.SimpleNamespace(free=2 ** 31 - 1)):
            said = parallel.serve(k, until_idle=True)
        self.assertEqual(said, (2, "New work waits: only 1.9 GB are free on the disk, and SIA starts nothing new under 2 GB. "
                                   "`sia tidy --days 1` deletes SIA's own copies of work that it finished more than a day ago."))
        self.assertEqual(self.home.attempts(), [])
        with mock.patch.object(shutil, "disk_usage", side_effect=OSError):
            self.assertEqual(gates.little_room(k), "", "nobody can say how much is free")
        with mock.patch.object(shutil, "disk_usage", return_value=types.SimpleNamespace(free=2 ** 31)):
            self.assertEqual(parallel.serve(k, until_idle=True)[0], 0)
        self.assertEqual([a["status"] for a in self.home.attempts()], ["succeeded"])


    def test_before_it_says_so_it_deletes_the_copies_of_work_that_it_finished_long_ago(self):
        self.home.setup({1: impl_writes({"sia/one.py": "X = 1\n"})}, parallel=None)
        k = self.kernel()
        old = k.runs.create("finished a month ago")
        k.runs.save({**old, "status": "succeeded", "phase": "done"})
        ended = {"time": (datetime.now().astimezone() - timedelta(days=30)).isoformat(), "event": "attempt_ended", "attempt": old["id"]}
        with open(k.record.events_file, "a", encoding="utf-8") as f:
            f.write(json.dumps(ended) + "\n")
        copies = Path(old["workspace"])
        copies.mkdir(parents=True)
        self.approve(1)
        with mock.patch.object(shutil, "disk_usage", lambda _: types.SimpleNamespace(free=2 ** 31 - copies.exists())):
            code, said = parallel.serve(k, until_idle=True)
        self.assertEqual((code, [a["status"] for a in self.home.attempts()]), (0, ["succeeded"] * 2), said)
        self.assertFalse(copies.exists())


class QuotaHit(Case):
    def test_a_quota_hit_pauses_that_program_and_everything_resumes_by_itself(self):
        # Leave plenty of time before the reset: two serves and the checks between must finish before it. 5 seconds was
        # not enough on a busy machine (it happened in a full run).
        resets = int(time.time() + 20)
        impl = impl_writes({"sia/x.py": "X = 1\n"})
        impl["turns"][0].update(quota=True, plan={"windows": {"five_hour": 100}, "resets_at": resets,
                                                  "status": "rejected"})
        self.home.setup({1: impl, 2: impl_writes({"sia/y.py": "Y = 1\n"})}, parallel=2)
        one = self.approve(1)[0]
        self.assertIn("`sia serve` carries on by itself: Run 1.", self.serve(expect=3).stdout)
        a = self.home.attempts()[0]
        self.assertEqual((a["status"], a["stop_kind"]), ("stopped", "plan"))  # stopped, not failed
        self.assertTrue(json.loads((self.home.kernel / "state" / "items.json").read_text())[str(one)]["approved"])
        two = self.home.file_and_approve(title="second", body="Acceptance: the second.")
        self.serve(expect=3)
        self.assertEqual(len(self.home.attempts()), 1)  # the program that hit the limit gets no new work
        self.assertEqual([e["gate"] for e in self.home.events("dispatch_paused")], ["quota"])
        self.assertIn("reported its plan usage used up", self.home.sia("status", "--all").stdout)
        held, = json.loads(self.home.sia("status", "--json").stdout)["held_programs"]
        self.assertEqual([held[x] for x in ("kind", "until", "settled_by")], ["quota", resets, ""])
        time.sleep(max(0.0, resets - time.time()) + 0.5)
        self.serve()
        by_item = self.by_item()
        self.assertEqual(by_item[one]["status"], "succeeded", by_item[one]["reason"])
        self.assertEqual(by_item[one]["resumes"], 1)
        self.assertEqual(by_item[two]["status"], "succeeded", by_item[two]["reason"])

    def test_a_slot_of_another_program_counts_also_when_there_are_more_slots_than_places(self):
        self.home.setup({n: impl_writes({f"sia/f{n}.py": f"N = {n}\n"}) for n in (1, 2)}, parallel=None)
        agent = json.loads((self.home.kernel / "config.json").read_text())["agent"]
        (self.home.kernel / "state").mkdir(exist_ok=True)
        (self.home.kernel / "state" / "programs.json").write_text(json.dumps({"fake": {"until": time.time() + 3600, "attempt": "a-0001"}}))
        for order, places, programs in ((1, 1, ("fake", "fake-codex")), (2, 2, ("fake", "fake", "fake-codex"))):
            with self.subTest(places=places):
                self.config(parallel_attempts=places, agent={**agent, "slots": [{"implementer": p, "reviewer": p} for p in programs]})
                self.approve(1)
                self.serve()
                self.assertEqual([(a["status"], a["programs"]["implementer"]) for a in self.home.attempts()],
                                 [("succeeded", "fake-codex")] * order)


class GitHubWritesCatchUp(Case):
    """Live run a-0111: GitHub blipped (graphql: EOF) when closing the Order after the swap; #262 stayed open and a person had to close it by hand."""

    def test_a_brief_hiccup_is_retried_and_a_longer_outage_is_caught_up_later(self):
        self.home.setup({1: impl_writes({"sia/x.py": "X = 1\n"}), 2: impl_writes({"sia/y.py": "Y = 1\n"})}, parallel=2)
        one = self.approve(1)[0]
        self.home.gh.fail_next("close", 2)  # two blips: a retry gets through
        self.serve()
        self.assertEqual(self.home.gh.get_issue(one)["state"], "closed")
        self.assertEqual(len([c for c in self.home.gh.get_issue(one)["comments"] if "SIA finished this Order" in c]), 1)
        # It never closes: it goes on the to-do list, visible in status; once GitHub is fine, the dispatcher closes it at its next round.
        two = self.home.file_and_approve(title="second", body="Acceptance: the second.")
        self.home.gh.fail_next("close", -1)
        self.serve()
        self.assertEqual(self.home.gh.get_issue(two)["state"], "open")
        self.assertIn("Wrap-up writes not yet done on GitHub: 1", self.home.sia("status", "--all").stdout)
        self.home.gh.fail_next("close", 0)
        self.serve()
        self.assertEqual(self.home.gh.get_issue(two)["state"], "closed")
        self.assertTrue(self.home.events("github_todo_done"))
        self.assertNotIn("Wrap-up writes not yet done", self.home.sia("status", "--all").stdout)

    def test_a_closing_comment_that_fails_after_the_close_is_left_later_and_the_issue_is_not_closed_again(self):
        """The Kernel closes first and comments after (a failed close must leave no "closed" comment); so a close can
        go through while its comment does not. That comment is kept and left later, once."""
        from kernel import desks, github_channel
        from kernel.supervisor import Kernel
        self.home.setup({})
        gh = self.home.gh
        first, second = gh.create_issue("one", "x"), gh.create_issue("two", "x")
        desk = desks.sia(Kernel(self.home.path))
        with mock.patch.object(github_channel, "READ_RETRY_DELAYS", (0,)):
            gh.fail_next("comment", -1)
            desks.close(desk, first, "SIA finished this Order", "a-0001")       # settling a Run
            desks.todo_add(desk, {"op": "close", "issue": second, "attempt": "a-0002"}, RuntimeError("x"))
            self.assertEqual(desks.catch_up(desk), 2)                          # catching up a close from before
            self.assertEqual([gh.get_issue(n)["state"] for n in (first, second)], ["closed", "closed"])
            self.assertEqual([t["op"] for t in desks.todo_list(desk)], ["comment", "comment"])
            gh.fail_next("comment", 0)
            self.assertEqual(desks.catch_up(desk), 0)
            self.assertEqual(desks.catch_up(desk), 0)
        self.assertEqual(gh.get_issue(first)["comments"], ["SIA finished this Order"])
        self.assertEqual(gh.get_issue(second)["comments"], ["SIA finished this Order (a-0002); closing it now."])


    def test_a_closing_comment_is_dropped_when_the_issue_was_reopened_meanwhile(self):
        from kernel import desks, github_channel
        from kernel.supervisor import Kernel
        self.home.setup({})
        gh = self.home.gh
        n = gh.create_issue("one", "x")
        desk = desks.sia(Kernel(self.home.path))
        with mock.patch.object(github_channel, "READ_RETRY_DELAYS", (0,)):
            gh.fail_next("comment", -1)
            desks.close(desk, n, "SIA finished this Order", "a-0001")
            gh.fail_next("comment", 0)
            data = gh._load()                                                  # a person opens it again
            data["issues"][str(n)].update(state="open", state_reason="reopened")
            gh._write(data)
            self.assertEqual(desks.catch_up(desk), 0)
        self.assertEqual((gh.get_issue(n)["state"], gh.get_issue(n)["comments"]), ("open", []))


if __name__ == "__main__":
    unittest.main()
