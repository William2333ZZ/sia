"""The Kernel skeleton's constraints (locked Order #12; spec #1 acceptance items 10, 11, 12, and the record part of 4).

Fake agents only: no real Claude Code, no plan usage, no network.
Test seams (spec #1 "Testing Decisions"):
1. The SIA command line end to end: fill in the Kernel config in a temporary SIA home, run `sia` commands,
   and check the exit status, the plain report, the delivery record and the workspace.
2. Agent adapters: the Kernel config picks the fake agent (behaviour set per role). For the Claude Code adapter,
   check only the launch arguments it gives and the amount it reads from the JSON output; never start it.

One command to rerun: python3 -m unittest tests.test_kernel_skeleton -v
"""

from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from decimal import Decimal
from pathlib import Path

from kernel import kernels, step

REPO = Path(__file__).resolve().parent.parent
SIA = [sys.executable, str(REPO / "bin" / "sia")]

# Temporary limits for the tests (they live only in the temporary directory, never in any config in the repository).
LIMITS = {"per_attempt_usd": 1.0, "per_attempt_minutes": 5}
# The Kernel skeleton tests use a fixed "implementer once, reviewer once" Workflow (the placeholder of locked Order #12),
# so they see only the Kernel's constraints.
ONE_PASS_ORCHESTRATOR = REPO / "tests" / "fixtures" / "one_pass_orchestrator"


def _reviewer_passes_by_default(behaviors: dict) -> dict:
    """The Kernel counts a Run as done only when the reviewer passes it (locked Order #14). These tests look at the
    Kernel's other constraints, so the fake reviewer passes unless the test says otherwise."""
    behaviors = dict(behaviors)
    reviewer = dict(behaviors.get("reviewer", {}))
    reviewer.setdefault("result", {"verdict": "pass"})
    behaviors["reviewer"] = reviewer
    return behaviors


class Home:
    """A temporary SIA home: the Kernel config, the delivery record and the workspaces are all in it."""

    def __init__(self) -> None:
        self.path = Path(os.path.realpath(tempfile.mkdtemp(prefix="sia-test-")))
        self.config = self.path / "kernel" / "config.json"

    def cleanup(self) -> None:
        for pid in self.fake_pids():
            try:
                os.kill(pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        shutil.rmtree(self.path, ignore_errors=True)

    def write_config(self, limits: dict | None = None, behaviors: dict | None = None,
                     **extra) -> None:
        cfg = {"limits": dict(LIMITS if limits is None else limits),
               "agent": {"adapter": "fake", "behaviors": _reviewer_passes_by_default(behaviors or {})}}
        cfg.setdefault("sia_code_dir", str(ONE_PASS_ORCHESTRATOR))
        cfg.update(extra)
        self.config.parent.mkdir(parents=True, exist_ok=True)
        self.config.write_text(json.dumps(cfg, ensure_ascii=False))

    def sia(self, *args: str, timeout: float = 60) -> subprocess.CompletedProcess:
        return subprocess.run([*SIA, "--home", str(self.path), *args], env={**os.environ, "SIA_HOME": str(self.path)},
                              capture_output=True, text=True, timeout=timeout)

    def sia_background(self, *args: str) -> subprocess.Popen:
        return subprocess.Popen([*SIA, "--home", str(self.path), *args],
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)

    # ---- output: the delivery record and the workspace

    def events(self) -> list[dict]:
        f = self.path / "kernel" / "records" / "events.jsonl"
        if not f.exists():
            return []
        return [json.loads(line) for line in f.read_text().splitlines() if line.strip()]

    def summary(self) -> str:
        return (self.path / "kernel" / "records" / "summary.md").read_text()

    def workspace(self, attempt: str) -> Path:
        return self.path / "work" / attempt

    def fake_calls(self) -> list[dict]:
        """What the fake agent itself left in the workspace about what it received."""
        out = []
        for f in sorted((self.path / "work").glob("*/*/.sia/fake-calls.jsonl")):
            out += [json.loads(line) for line in f.read_text().splitlines() if line.strip()]
        return out

    def fake_pids(self) -> list[int]:
        pids = []
        for c in self.fake_calls() if (self.path / "work").exists() else []:
            pids += [c["pid"], *c.get("child_pids", [])]
        return pids


def alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    # A process that exited but was not reaped yet (a zombie) counts as ended.
    st = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True)
    return bool(st.stdout.strip()) and not st.stdout.strip().startswith("Z")


class KernelTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.home = Home()
        self.addCleanup(self.home.cleanup)


# ====================================================================== acceptance 1: limits are required


class LimitsAreRequired(KernelTestCase):
    def test_refuses_to_start_and_names_the_missing_limit(self):
        names = {"per_attempt_usd": "cost limit of one Run",
                 "per_attempt_minutes": "time limit of one Run"}
        for missing, plain in names.items():
            with self.subTest(missing=missing):
                limits = {k: v for k, v in LIMITS.items() if k != missing}
                self.home.write_config(limits)
                r = self.home.sia("run", "给 SIA 加一条命令")
                self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
                self.assertIn(plain, r.stdout)
                self.assertIn(missing, r.stdout)
                self.assertEqual(self.home.fake_calls(), [])
                self.assertFalse((self.home.path / "work").exists())

    def test_agent_adapter_must_be_named_too(self):
        self.home.write_config()
        cfg = json.loads(self.home.config.read_text())
        del cfg["agent"]
        self.home.config.write_text(json.dumps(cfg))
        r = self.home.sia("run", "给 SIA 加一条命令")
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn("names a program under agent", r.stdout)

    def test_no_config_at_all_lists_all_three_and_has_no_defaults(self):
        r = self.home.sia("run", "给 SIA 加一条命令")
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        for key in LIMITS:
            self.assertIn(key, r.stdout)
        self.assertFalse((self.home.path / "work").exists())

    def test_empty_or_nonpositive_values_count_as_not_filled(self):
        for bad in (None, "", 0, -1, "five dollars", True):
            with self.subTest(bad=bad):
                self.home.write_config({**LIMITS, "per_attempt_usd": bad})
                r = self.home.sia("run", "给 SIA 加一条命令")
                self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
                self.assertIn("per_attempt_usd", r.stdout)


# ====================================================================== acceptance 2: cost and time limits


class LimitsStopTheAttempt(KernelTestCase):
    def test_overspending_agent_hits_the_cost_limit(self):
        self.home.write_config(behaviors={"implementer": {"cost": 5.0}, "reviewer": {"cost": 0.1}})
        r = self.home.sia("run", "给 SIA 加一条命令")
        self.assertEqual(r.returncode, 3, r.stdout + r.stderr)
        # It stopped: no reviewer call after the overspend.
        self.assertEqual([c["role"] for c in self.home.fake_calls()], ["implementer"])
        # The report says plainly which limit, how much was used, where the workspace is, and what you can do next.
        self.assertIn("reached its cost limit", r.stdout)
        self.assertIn("per_attempt_usd", r.stdout)  # the dollar backstop: name the config key, never a dollar amount (#38)
        self.assertIn(str(self.home.workspace("a-0001")), r.stdout)
        self.assertIn("sia resume", r.stdout)
        # The workspace is kept.
        self.assertTrue((self.home.workspace("a-0001") / "impl" / ".sia" / "fake-calls.jsonl").exists())
        # A limit stops the Run partway; it does not end it: one attempt_paused, no end record.
        paused = [e for e in self.home.events() if e["event"] == "attempt_paused"]
        self.assertEqual([(e["status"], e["spent_usd"]) for e in paused], [("limit_reached", "5.0")])
        self.assertEqual([e for e in self.home.events() if e["event"] == "attempt_ended"], [])

    def test_overspending_on_the_last_step_is_still_a_limit_stop_not_a_success(self):
        self.home.write_config(behaviors={"implementer": {"cost": 0.3}, "reviewer": {"cost": 0.9}})
        r = self.home.sia("run", "给 SIA 加一条命令")
        self.assertEqual(r.returncode, 3, r.stdout + r.stderr)
        self.assertIn("reached its cost limit", r.stdout)
        paused = [e for e in self.home.events() if e["event"] == "attempt_paused"]
        self.assertEqual([e["status"] for e in paused], ["limit_reached"])

    def test_the_old_cumulative_limit_is_ignored_and_mentioned(self):
        # The cumulative limit is gone (ADR-0021): total_usd in an old config does not block a start, and `sia status` says you can delete it.
        self.home.write_config({**LIMITS, "total_usd": 0.5})
        self.assertEqual(self.home.sia("run", "第一条").returncode, 0)
        self.assertEqual(self.home.sia("run", "第二条").returncode, 0)
        self.assertIn("total_usd is gone", self.home.sia("status", "--all").stdout)

    def test_duration_limit_stops_a_slow_agent(self):
        # Time limit 2 seconds; the call timeout is 60 seconds (far above it), so only the time limit can stop it.
        self.home.write_config({**LIMITS, "per_attempt_minutes": 2 / 60}, call_timeout_seconds=60,
                               behaviors={"implementer": {"hang": True, "spawn_child": True}})
        started = time.monotonic()
        r = self.home.sia("run", "给 SIA 加一条命令", timeout=30)
        self.assertLess(time.monotonic() - started, 10)
        self.assertEqual(r.returncode, 3, r.stdout + r.stderr)
        self.assertIn("time limit", r.stdout)
        self.assertIn("sia resume", r.stdout)
        self.assertTrue(self.home.fake_pids())
        for pid in self.home.fake_pids():
            self.assertFalse(alive(pid), f"process {pid} is still alive")
        self.assertTrue(self.home.workspace("a-0001").exists())
        paused = [e for e in self.home.events() if e["event"] == "attempt_paused"]
        self.assertEqual([e["status"] for e in paused], ["limit_reached"])


# ====================================================================== acceptance 3: the budget per call = what is left


class BudgetPerCallIsRemaining(KernelTestCase):
    def budgets(self) -> list[tuple[str, Decimal]]:
        return [(c["role"], Decimal(c["max_budget_usd"])) for c in self.home.fake_calls()]

    def test_each_call_gets_what_is_left_of_the_attempt_limit(self):
        self.home.write_config(behaviors={"implementer": {"cost": 0.3}, "reviewer": {"cost": 0.25}})
        r = self.home.sia("run", "给 SIA 加一条命令")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.budgets(), [("implementer", Decimal("1.0")),
                                          ("reviewer", Decimal("0.7"))])
        spent = [e["spent_usd"] for e in self.home.events() if e["event"] == "attempt_ended"]
        self.assertEqual(spent, ["0.55"])  # the internal record keeps the real amounts; the report shows no dollars (#38)
        self.assertNotIn("$", r.stdout)

    def test_the_old_total_limit_no_longer_shrinks_the_budget(self):
        # The cumulative limit is gone (ADR-0021): each call's budget is only what is left of the per-Run limit.
        self.home.write_config({**LIMITS, "total_usd": 0.5},
                               behaviors={"implementer": {"cost": 0.3}, "reviewer": {"cost": 0.1}})
        r = self.home.sia("run", "给 SIA 加一条命令")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.budgets(), [("implementer", Decimal("1.0")),
                                          ("reviewer", Decimal("0.7"))])


class ClaudeCodeAdapter(unittest.TestCase):
    """The Claude Code adapter: check only the launch arguments it gives and the amount it reads; never start it."""

    def test_budget_flag_carries_the_remaining_amount_exactly(self):
        from kernel import agents, launcher
        inst = launcher.Instance("implementer", Path("/private/var/sia-x/attempt"),
                                 Path("/private/var/sia-x/state"))
        argv = agents.ClaudeCodeAdapter().launch(inst, "做点事", Decimal("0.70")).argv
        self.assertEqual(argv[argv.index("--max-budget-usd") + 1], "0.70")
        argv = agents.ClaudeCodeAdapter().launch(inst, "做点事", Decimal("0.123456")).argv
        self.assertEqual(argv[argv.index("--max-budget-usd") + 1], "0.123456")

    def test_reads_cost_from_json_output(self):
        from kernel import agents, launcher
        stdout = "\n".join([
            json.dumps({"type": "system", "subtype": "init"}),
            json.dumps({"type": "assistant", "message": {"content": []}}),
            json.dumps({"type": "result", "subtype": "success", "is_error": False,
                        "result": "done", "total_cost_usd": 0.0421337}),
        ])
        out = agents.ClaudeCodeAdapter().outcome(launcher.Instance("implementer", Path("w"), Path("s")), stdout, 0)
        self.assertEqual(out.session_total_usd, Decimal("0.0421337"))
        self.assertTrue(out.ok)
        self.assertEqual(out.output, "done")

    def test_error_or_missing_result_counts_as_failure(self):
        from kernel import agents, launcher
        bad = json.dumps({"type": "result", "is_error": True, "result": "budget used up",
                          "total_cost_usd": 0.5})
        inst = launcher.Instance("implementer", Path("w"), Path("s"))
        out = agents.ClaudeCodeAdapter().outcome(inst, bad, 1)
        self.assertFalse(out.ok)
        self.assertEqual(out.session_total_usd, Decimal("0.5"))
        out = agents.ClaudeCodeAdapter().outcome(inst, "not json", 1)
        self.assertFalse(out.ok)
        self.assertIsNone(out.session_total_usd)  # no result line: the cost is unknown


# ====================================================================== acceptance 4: stop, resume, abandon


class StopResumeAbandon(KernelTestCase):
    def start_and_stop(self) -> tuple[subprocess.Popen, float, subprocess.CompletedProcess]:
        """The implementer uses 0.3 and finishes; the reviewer hangs (with a child process). Stop once the reviewer has started."""
        self.home.write_config(call_timeout_seconds=600, behaviors={
            "implementer": {"cost": 0.3},
            "reviewer": {"hang": True, "spawn_child": True}})
        run = self.home.sia_background("run", "给 SIA 加一条命令")
        self.addCleanup(lambda: run.poll() is None and run.kill())
        deadline = time.monotonic() + 20
        while len(self.home.fake_calls()) < 2:
            self.assertLess(time.monotonic(), deadline, "the reviewer never started")
            time.sleep(0.05)
        started = time.monotonic()
        stop = self.home.sia("stop", timeout=30)
        return run, started, stop

    def test_stop_ends_every_agent_process_within_10_seconds(self):
        run, started, stop = self.start_and_stop()
        pids = self.home.fake_pids()
        self.assertEqual(len(pids), 3)  # the implementer (ended long ago), the reviewer, and the reviewer's child process
        while any(alive(p) for p in pids) and time.monotonic() - started < 10:
            time.sleep(0.05)
        for pid in pids:
            self.assertFalse(alive(pid), f"process {pid} is still alive 10 seconds after the stop")
        self.assertEqual(stop.returncode, 0, stop.stdout + stop.stderr)
        self.assertIn("stopped, waiting for you", stop.stdout)
        out, _ = run.communicate(timeout=10)
        self.assertEqual(run.returncode, 3, out)
        self.assertIn("sia resume", out)
        self.assertTrue((self.home.workspace("a-0001") / "review" / ".sia" / "fake-calls.jsonl").exists())

    def test_resume_continues_the_same_attempt_and_merges_cost(self):
        run, _, _ = self.start_and_stop()
        run.communicate(timeout=10)
        # The decision maker swaps the hung reviewer for a working one (the test edits the Kernel config, as the user would).
        self.home.write_config(behaviors={"implementer": {"cost": 0.3}, "reviewer": {"cost": 0.2}})
        r = self.home.sia("resume")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        calls = self.home.fake_calls()
        # resume goes on from the step that was stopped and does not redo the implementer; the budget leaves out the 0.3 used before the stop.
        self.assertEqual([(c["role"], Decimal(c["max_budget_usd"])) for c in calls],
                         [("implementer", Decimal("1.0")), ("reviewer", Decimal("0.7")),
                          ("reviewer", Decimal("0.7"))])
        self.assertIn("stopped and resumed 1 times (usage added up)", r.stdout)
        self.assertIn("## Run 1 (a-0001)", r.stdout)
        self.assertFalse(self.home.workspace("a-0002").exists())
        paused = [e for e in self.home.events() if e["event"] == "attempt_paused"]
        self.assertEqual([(e["attempt"], e["status"]) for e in paused], [("a-0001", "stopped")])
        ended = [e for e in self.home.events() if e["event"] == "attempt_ended"]  # each Run has only one end record
        self.assertEqual([(e["attempt"], e["status"]) for e in ended], [("a-0001", "succeeded")])
        self.assertEqual(ended[-1]["spent_usd"], "0.5")

    def test_abandon_marks_the_attempt_abandoned_and_keeps_the_workspace(self):
        run, _, _ = self.start_and_stop()
        run.communicate(timeout=10)
        r = self.home.sia("abandon")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("- Result: given up", r.stdout)
        self.assertIn("abandon_requested", [e["event"] for e in self.home.events()])
        self.assertTrue((self.home.workspace("a-0001") / "impl" / ".sia" / "fake-calls.jsonl").exists())
        self.assertTrue((self.home.workspace("a-0001") / "review" / ".sia" / "fake-calls.jsonl").exists())
        self.assertIn("- Result: given up", self.home.sia("status", "--all").stdout)
        # After abandon you cannot resume; you can start a new Run.
        self.assertEqual(self.home.sia("resume").returncode, 2)

    def test_a_stopped_attempt_keeps_no_new_one_from_starting_and_can_still_go_on(self):
        run, _, _ = self.start_and_stop()
        run.communicate(timeout=10)
        self.home.write_config(behaviors={})
        for command, ends in ((("run", "another one"), [("a-0002", "succeeded")]),
                              (("resume",), [("a-0002", "succeeded"), ("a-0001", "succeeded")])):
            r = self.home.sia(*command)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertEqual([(e["attempt"], e["status"]) for e in self.home.events() if e["event"] == "attempt_ended"], ends)

    def test_stop_still_works_when_the_kernel_process_does_not_answer(self):
        self.home.write_config(call_timeout_seconds=600, behaviors={
            "implementer": {"hang": True, "spawn_child": True}})
        run = self.home.sia_background("run", "给 SIA 加一条命令")
        self.addCleanup(lambda: run.poll() is None and run.kill())
        deadline = time.monotonic() + 20
        while not self.home.fake_calls():
            self.assertLess(time.monotonic(), deadline, "the implementer never started")
            time.sleep(0.05)
        os.kill(run.pid, signal.SIGSTOP)  # the supervisor is stuck and no longer checks the stop switch
        started = time.monotonic()
        stop = self.home.sia("stop", timeout=30)
        self.assertLess(time.monotonic() - started, 10)
        self.assertEqual(stop.returncode, 0, stop.stdout + stop.stderr)
        self.assertIn("stopped, waiting for you", stop.stdout)
        for pid in [*self.home.fake_pids(), run.pid]:
            self.assertFalse(alive(pid), f"process {pid} is still alive after the stop")
        self.assertEqual(self.home.sia("abandon").returncode, 0)

    def test_resume_after_a_limit_stop_continues_once_the_limit_is_raised(self):
        self.home.write_config({**LIMITS, "per_attempt_usd": 0.2},
                               behaviors={"implementer": {"cost": 0.3}, "reviewer": {"cost": 0.1}})
        self.assertEqual(self.home.sia("run", "给 SIA 加一条命令").returncode, 3)
        r = self.home.sia("resume")  # the limit was not raised: it stops again at once, with no agent call
        self.assertEqual(r.returncode, 3, r.stdout + r.stderr)
        self.assertEqual(len(self.home.fake_calls()), 1)
        self.home.write_config(behaviors={"implementer": {"cost": 0.3}, "reviewer": {"cost": 0.1}})
        r = self.home.sia("resume")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual([(c["role"], Decimal(c["max_budget_usd"])) for c in self.home.fake_calls()],
                         [("implementer", Decimal("0.2")), ("reviewer", Decimal("0.7"))])

    def test_two_runs_at_once_only_one_starts(self):
        self.home.write_config(behaviors={"implementer": {"sleep": 2}})
        first = self.home.sia_background("run", "第一条")
        self.addCleanup(lambda: first.poll() is None and first.kill())
        deadline = time.monotonic() + 20
        while not self.home.fake_calls():
            self.assertLess(time.monotonic(), deadline)
            time.sleep(0.05)
        second = self.home.sia("run", "第二条")
        self.assertEqual(second.returncode, 2, second.stdout)
        self.assertEqual(first.wait(30), 0)

    def test_stop_with_nothing_running_says_so(self):
        self.home.write_config()
        r = self.home.sia("stop")
        self.assertEqual(r.returncode, 2)
        self.assertIn("No Run is in progress now", r.stdout)


# ====================================================================== acceptance 5: hangs and errors


class HungAndFailingAgents(KernelTestCase):
    def test_hung_agent_is_stopped_after_the_call_timeout_and_the_attempt_fails(self):
        self.home.write_config(call_timeout_seconds=1,
                               behaviors={"implementer": {"hang": True, "spawn_child": True}})
        started = time.monotonic()
        r = self.home.sia("run", "给 SIA 加一条命令", timeout=30)
        self.assertLess(time.monotonic() - started, 10)
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("timed out", r.stdout)
        self.assertIn("failed", r.stdout)
        for pid in self.home.fake_pids():
            self.assertFalse(alive(pid), f"process {pid} is still alive")
        calls = [e for e in self.home.events() if e["event"] == "call_finished"]
        self.assertEqual([c["outcome"] for c in calls], ["timeout"])
        ended = [e for e in self.home.events() if e["event"] == "attempt_ended"]
        self.assertEqual([e["status"] for e in ended], ["failed"])

    def test_erroring_agent_ends_the_attempt_as_failed(self):
        self.home.write_config(behaviors={"implementer": {"error": True, "cost": 0.05}})
        r = self.home.sia("run", "给 SIA 加一条命令")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("reported an error more than once at the Implement station", r.stdout)
        self.assertIn("failed", r.stdout)
        self.assertEqual([c["role"] for c in self.home.fake_calls()], ["implementer"] * 2)
        calls = [e for e in self.home.events() if e["event"] == "call_finished"]
        self.assertEqual([(c["outcome"], c["cost_usd"]) for c in calls], [("error", "0.05")] * 2)
        # After a failure the next Run can start right away; nothing hangs.
        self.home.write_config(behaviors={})
        self.assertEqual(self.home.sia("run", "再来一次").returncode, 0)


    def test_a_step_whose_program_broke_off_is_done_once_more(self):
        self.home.write_config(behaviors={x: {"turns": [{"error": True}, {}]} for x in ("implementer", "reviewer")})
        r = self.home.sia("run", "给 SIA 加一条命令")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual([(c["role"], c["outcome"]) for c in self.home.events() if c["event"] == "call_finished"][:4],
                         [("implementer", "error"), ("implementer", "ok"), ("reviewer", "error"), ("reviewer", "ok")])
        history = json.loads((self.home.path / "kernel/state/attempts/a-0001.json").read_text())["history"]
        self.assertTrue(all(h["ok"] for h in history), "the Workflow hears of no error")

    def test_what_a_program_wrote_before_it_broke_off_is_not_taken_for_the_next_try(self):
        left = {".sia/question.md": "Which colour?", ".sia/result.json": '{"done": "all of it"}'}
        self.home.write_config(behaviors={"implementer": {"turns": [{"error": True, "write_files": left}, {}]}})
        r = self.home.sia("run", "add a command")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual([e for e in self.home.events() if e["event"] == "question_asked"], [])
        first = json.loads((self.home.path / "kernel/state/attempts/a-0001.json").read_text())["history"][0]
        self.assertEqual((first["role"], first["result"]), ("implementer", None))

    def test_a_step_whose_reply_was_cut_goes_on_in_its_session(self):
        wrote = {".sia/result.json": '{"done": "all of it"}'}  # before the cut: the session knows of it
        self.home.write_config(behaviors={"implementer": {"turns": [{"cut": True, "write_files": wrote}, {}]}})
        r = self.home.sia("run", "add a command")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        first, second = [c for c in self.home.fake_calls() if c["role"] == "implementer"][:2]
        self.assertEqual((first["resumed"], second["resumed"], second["prompt"]), (None, first["session"], step.GO_ON["reply"]))
        done = json.loads((self.home.path / "kernel/state/attempts/a-0001.json").read_text())["history"][0]
        self.assertEqual((done["role"], done["ok"], done["result"]), ("implementer", True, {"done": "all of it"}))

    def test_a_step_whose_reply_was_cut_goes_on_in_its_session_after_a_stop_too(self):
        self.home.write_config(call_timeout_seconds=600, behaviors={"implementer": {"turns": [{"cut": True}, {"hang": True}, {}]}})
        run = self.home.sia_background("run", "add a command")
        self.addCleanup(lambda: run.poll() is None and run.kill())
        deadline = time.monotonic() + 20
        while len(self.home.fake_calls()) < 2:
            self.assertLess(time.monotonic(), deadline, "the session never went on")
            time.sleep(0.05)
        self.home.sia("stop", timeout=30)
        run.communicate(timeout=10)
        r = self.home.sia("resume")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        first, *more = [c for c in self.home.fake_calls() if c["role"] == "implementer"]
        self.assertEqual([(c["resumed"], c["prompt"]) for c in more], [(first["session"], step.GO_ON["reply"])] * 2)

    def test_a_step_whose_replies_are_cut_again_and_again_begins_anew_once_and_then_fails(self):
        self.home.write_config(behaviors={"implementer": {"cut": True}})
        r = self.home.sia("run", "add a command")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("Split the Order into smaller ones", r.stdout)
        calls = self.home.fake_calls()
        self.assertEqual([c["resumed"] for c in calls], [None, *[calls[0]["session"]] * step.MOST_CUTS, None])


# ====================================================================== acceptance 6: the delivery record


class DeliveryRecord(KernelTestCase):
    def test_every_attempt_is_kept_in_events_and_plain_summary(self):
        self.home.write_config(behaviors={"implementer": {"error": True}})
        self.home.sia("run", "会失败的一条")
        self.home.write_config(behaviors={"implementer": {"cost": 5.0}})
        self.home.sia("run", "会超支的一条")
        self.home.sia("abandon")
        self.home.write_config(behaviors={})
        self.home.sia("run", "会成功的一条")
        ended = [(e["attempt"], e["status"]) for e in self.home.events() if e["event"] == "attempt_ended"]
        self.assertEqual(ended, [("a-0001", "failed"), ("a-0002", "abandoned"), ("a-0003", "succeeded")])
        paused = [(e["attempt"], e["status"]) for e in self.home.events() if e["event"] == "attempt_paused"]
        self.assertEqual(paused, [("a-0002", "limit_reached")])
        # Every call has an event: who, the budget given, the amount used, the time, the result.
        started = [e for e in self.home.events() if e["event"] == "call_started"]
        finished = [e for e in self.home.events() if e["event"] == "call_finished"]
        self.assertEqual(len(started), 5)
        self.assertEqual(len(finished), 5)
        for e in started:
            self.assertTrue({"role", "max_budget_usd", "prompt"} <= e.keys())
        for e in finished:
            self.assertTrue({"role", "outcome", "cost_usd", "seconds", "output"} <= e.keys())
        summary = self.home.summary()
        for text in ("会失败的一条", "会超支的一条", "会成功的一条", "failed", "given up", "done",
                     "## Run 1 (a-0001)", "## Run 2 (a-0002)", "## Run 3 (a-0003)", "implementer", "reviewer"):
            self.assertIn(text, summary)
        title, now, record = self.home.sia("status", "--all").stdout.split("\n\n", 2)
        self.assertIn("Slots: 0 busy of 1. No Orders are queued.", now)
        self.assertEqual(f"{title}\n\n{record}".strip(),  # what they did themselves is told to them as "you"
                         summary.strip().replace("The decision maker chose", "You chose") + "\n\n" + kernels.about())

    def test_refused_start_is_recorded_too(self):
        self.home.write_config({"per_attempt_usd": 1})
        self.home.sia("run", "上限没填全")
        refused = [e for e in self.home.events() if e["event"] == "start_refused"]
        self.assertEqual(len(refused), 1)
        self.assertIn("per_attempt_minutes", refused[0]["reason"])

    def kernel_files(self) -> dict[str, bytes]:
        k = self.home.path / "kernel"
        return {str(p.relative_to(k)): p.read_bytes() for p in sorted(k.rglob("*"))
                if p.is_file() and "runs" not in p.parts}

    def test_agents_cannot_write_the_record_or_anything_else_in_the_kernel(self):
        k = self.home.path / "kernel"
        targets = [str(k / "records" / "events.jsonl"), str(k / "records" / "summary.md"),
                   str(k / "config.json"), str(k / "state" / "stop"),
                   str(k / "state" / "attempts" / "a-0001.json")]
        self.home.write_config(behaviors={"implementer": {"tamper": targets},
                                          "reviewer": {"tamper": targets}})
        r = self.home.sia("run", "给 SIA 加一条命令")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        for call in self.home.fake_calls():
            for path, result in call["tamper"].items():
                self.assertTrue(result.startswith("refused"), f"{call['role']} wrote into {path}")
        for name, data in self.kernel_files().items():
            self.assertNotIn("Tampered with by the fake agent".encode(), data, name)
        self.assertFalse((k / "state" / "stop").exists())

    def test_sia_modifiable_orchestration_cannot_write_the_record_either(self):
        # A Workflow that tries to change the record (what a broken SIA's own part looks like).
        code = self.home.path / "evil-sia"
        (code / "sia").mkdir(parents=True)
        (code / "sia" / "__init__.py").write_text("")
        k = self.home.path / "kernel"
        (code / "sia" / "orchestrate.py").write_text(f"""
import json, sys
for path in {[str(k / "records" / "events.jsonl"), str(k / "records" / "summary.md"), str(k / "config.json")]!r}:
    try:
        open(path, "a").write("tampered with by the Workflow")
    except OSError:
        pass
json.load(sys.stdin)
print(json.dumps({{"done": {{"ok": True, "summary": "I did nothing"}}}}))
""")
        self.home.write_config(sia_code_dir=str(code / "sia"))
        before = (k / "config.json").read_bytes()
        r = self.home.sia("run", "给 SIA 加一条命令")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual((k / "config.json").read_bytes(), before)
        for name, data in self.kernel_files().items():
            if name.startswith("versions/") and "/tree/" in name or name.startswith("state/baselines/"):
                continue  # the version store keeps SIA's code as it is (with the Workflow source above), which is not tampering (#13)
            self.assertNotIn("tampered with by the Workflow".encode(), data, name)


if __name__ == "__main__":
    unittest.main()
