"""Plan usage counted by subscription plan, with limits (locked Order #38).

- Each program's plan readings and token counts are read in its own terms (fields pinned by measurement, see
  git show 1fb9759:docs/research/plan-usage-measurements.md);
- each call records the readings and tokens before and after it; `sia status` says how much of each plan is used now;
  reports carry no dollars;
- a window at its limit: stop and wait for the reset (not a failure, approval kept), then carry on by itself; no new
  work is dispatched meanwhile;
- a Run that raises usage too much: stop at the limit and wait for the decision maker to raise it;
- plan usage used up (status is not allowed): stop and wait for the reset, not a failure.

Fake agents only. Rerun with one command: python3 -m unittest tests.test_plan_usage -v
"""

from __future__ import annotations

import json
import time
import unittest
from pathlib import Path

from kernel import plan_usage
from tests.test_parallel import Case as ParallelCase, impl_writes, reviewer_note

# One line as it is in the live run record (Claude Code 2.x, 2026-12-09).
CLAUDE_LINE = ('{"type": "rate_limit_event", "rate_limit_info": {"status": "allowed", "resetsAt": 1797084000, '
               '"rateLimitType": "seven_day", "overageStatus": "rejected", "overageDisabledReason": "out_of_credits", '
               '"isUsingOverage": false, "unifiedWindows": {"seven_day": {"utilization": 0.61, '
               '"resetsAt": 1797084000, "status": "allowed"}}}}')
# rate_limits of a token_count event in a real Codex session record (codex-cli, 2026-12-09; credits and other fields left out).
CODEX_LINE = json.dumps({"type": "event_msg", "payload": {"type": "token_count", "rate_limits": {
    "limit_id": "codex", "primary": {"used_percent": 69.0, "window_minutes": 10080, "resets_at": 1796887638},
    "secondary": None, "plan_type": "pro", "rate_limit_reached_type": None}}})


class Readings(unittest.TestCase):
    def test_claude_rate_limit_event(self):
        r = plan_usage.claude_reading("noise\n" + CLAUDE_LINE + "\n")
        self.assertEqual(r["status"], "allowed")
        self.assertEqual(r["windows"], {"seven_day": {"used_percent": 61.0, "resets_at": 1797084000}})

    def test_codex_session_record(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "sessions" / "2026" / "rollout-2026-12-09-abc123.jsonl"
            f.parent.mkdir(parents=True)
            f.write_text(CODEX_LINE + "\n")
            r = plan_usage.codex_reading(Path(d), "abc123")
        self.assertEqual(r["windows"], {"seven_day": {"used_percent": 69.0, "resets_at": 1796887638}})
        self.assertFalse(plan_usage.exhausted(r))

    def test_codex_cached_input_is_split_out(self):
        t = plan_usage.codex_tokens({"input_tokens": 1323707, "cached_input_tokens": 1285760, "output_tokens": 8949,
                                     "reasoning_output_tokens": 235})
        self.assertEqual(t, {"input": 37947, "cache_read": 1285760, "cache_write": 0, "output": 8949, "reasoning": 235})

    def test_claude_tokens_for_this_call_only(self):
        line = json.dumps({"type": "result", "usage": {"input_tokens": 1}, "model_usage_since_last_result": {
            "opus": {"inputTokens": 4, "outputTokens": 589, "cacheReadInputTokens": 79718,
                     "cacheCreationInputTokens": 767},
            "haiku": {"inputTokens": 1, "outputTokens": 1, "cacheReadInputTokens": 0, "cacheCreationInputTokens": 0}}})
        self.assertEqual(plan_usage.claude_tokens(line),
                         {"input": 5, "cache_read": 79718, "cache_write": 767, "output": 590})

    def test_limits_default_and_refuse_nonsense(self):
        d = plan_usage.load_limits({})
        self.assertEqual(d["claude-code"].per_attempt_calls, plan_usage.DEFAULT_PER_ATTEMPT_CALLS)
        # The old way of stopping at a window percentage is gone: an old config that has it raises no error (ADR-0021).
        old = plan_usage.load_limits({"plan_limits": {"codex": {"stop_at_percent": 90, "per_attempt_points": 15}}})
        self.assertEqual(old["codex"].per_attempt_calls, plan_usage.DEFAULT_PER_ATTEMPT_CALLS)
        with self.assertRaises(Exception):
            plan_usage.load_limits({"plan_limits": {"codex": {"per_attempt_calls": 0}}})


def with_plan(behavior: dict, windows: dict, resets_at: float | None = None, status: str = "allowed",
              turns: tuple[int, ...] | None = None) -> dict:
    """Adds plan readings to the script's turns (every turn when turns is not given)."""
    plan = {"windows": windows, "resets_at": int(resets_at or time.time() + 7 * 86400), "status": status}
    for i, t in enumerate(behavior["turns"]):
        if turns is None or i in turns:
            t["plan"] = plan
    return behavior


class Case(ParallelCase):
    def set_plan_limits(self, **limits) -> None:
        f = self.home.kernel / "config.json"
        cfg = json.loads(f.read_text())
        cfg["plan_limits"] = {"claude-code": limits}
        f.write_text(json.dumps(cfg, ensure_ascii=False))


class RecordedPerCall(Case):
    def test_each_call_keeps_readings_and_tokens_and_status_shows_the_plan(self):
        self.home.setup({1: with_plan(impl_writes({"sia/x.py": "X = 1\n"}), {"seven_day": 40, "five_hour": 10})},
                        reviewers={1: with_plan(reviewer_note(1), {"seven_day": 41, "five_hour": 12})}, parallel=2)
        self.approve(1)
        r = self.serve()
        a = self.home.attempts()[0]
        self.assertEqual(a["status"], "succeeded", a["reason"])
        work = [c for c in a["calls"] if c["role"] == "implementer"]
        self.assertIsNone(work[0]["quota"]["before"])  # the first reading of this program: unknown before the call
        self.assertEqual(work[0]["quota"]["after"]["windows"]["seven_day"]["used_percent"], 40.0)
        self.assertEqual(work[1]["quota"]["before"]["windows"]["seven_day"]["used_percent"], 40.0)
        self.assertEqual(work[0]["tokens"], {"input": 100, "cache_read": 1000, "cache_write": 50, "output": 20})
        status = self.home.sia("status", "--all").stdout
        self.assertIn("Plan usage (whole account): Claude ", status)
        self.assertIn("seven-day window 41% used", status)
        self.assertIn("five-hour window 12% used", status)
        self.assertNotIn("$", status + r.stdout)
        self.assertIn("seven-day window 40% -> 41%", status)


class ReadingsDecideNothing(Case):
    def test_a_window_near_full_neither_stops_a_run_nor_pauses_dispatch(self):
        # Plan readings are only shown to people (ADR-0021): a window at 99% still works and dispatches as usual.
        impl = with_plan(impl_writes({"sia/x.py": "X = 1\n"}), {"seven_day": 99})
        self.home.setup({1: impl, 2: impl_writes({"sia/y.py": "Y = 1\n"})}, parallel=2)
        self.approve(2)
        self.serve()
        self.assertEqual([a["status"] for a in self.home.attempts()], ["succeeded", "succeeded"])
        self.assertIn("seven-day window 99% used", self.home.sia("status", "--all").stdout)


class PerAttemptCap(Case):
    def test_a_run_that_calls_a_program_too_often_stops_at_the_limit(self):
        self.home.setup({1: impl_writes({"sia/x.py": "X = 1\n"})}, parallel=2)
        self.set_plan_limits(per_attempt_calls=2)
        self.approve(1)
        self.serve(expect=3)
        a = self.home.attempts()[0]
        self.assertEqual(a["status"], "limit_reached")
        self.assertIn("called Claude 2 times", a["reason"])
        self.assertIn("per_attempt_calls", a["reason"])
        # The decision maker raises it (no SIA restart; the next check of the running Run uses the new figure) and resumes it to the end.
        self.set_plan_limits(per_attempt_calls=50)
        self.assertEqual(self.home.sia("resume").returncode, 0)
        self.assertEqual(self.home.attempts()[0]["status"], "succeeded")


class Exhausted(Case):
    def test_claude_saying_the_plan_is_used_up_is_a_wait_not_a_failure(self):
        resets = int(time.time() + 3 * 3600)
        impl = impl_writes({"sia/x.py": "X = 1\n"})
        impl["turns"][0].update(quota=True, plan={"windows": {"five_hour": 100}, "resets_at": resets,
                                                  "status": "rejected"})
        self.home.setup({1: impl}, parallel=2)
        self.approve(1)
        self.serve(expect=3)
        a = self.home.attempts()[0]
        self.assertEqual((a["status"], a["stop_kind"]), ("stopped", "plan"))
        self.assertEqual(a["plan_wait"], {"program": "claude-code", "until": resets})
        self.assertNotIn(1, [i["number"] for i in self.home.gh.list_issues() if "sia-failed" in i["labels"]])


class CodexReadings(Case):
    def test_codex_readings_come_from_its_session_record(self):
        impl = with_plan(impl_writes({"sia/x.py": "X = 1\n"}), {"seven_day": 69, "five_hour": 5})
        self.home.setup({1: impl}, parallel=2)
        f = self.home.kernel / "config.json"
        cfg = json.loads(f.read_text())
        cfg["agent"]["slots"] = [{"implementer": "fake-codex", "reviewer": "fake"}]
        f.write_text(json.dumps(cfg, ensure_ascii=False))
        self.approve(1)
        self.serve()
        a = self.home.attempts()[0]
        self.assertEqual(a["status"], "succeeded", a["reason"])
        codex = [c for c in a["calls"] if c["program"] == "fake-codex"]
        self.assertEqual(codex[0]["quota"]["after"]["windows"]["seven_day"]["used_percent"], 69.0)
        self.assertEqual(codex[0]["quota"]["after"]["windows"]["five_hour"]["used_percent"], 5.0)
        self.assertEqual(codex[0]["tokens"]["cache_read"], 200)
        status = self.home.sia("status", "--all").stdout
        self.assertIn("Plan usage (whole account): Codex ", status)
        self.assertIn("seven-day window 69% used", status)


if __name__ == "__main__":
    unittest.main()


# ====================================================================== read-only progress data for sia board (ADR-0015 follow-up)

BOARD_ENTRY = '''import json, sys

def main(message):
    print(json.dumps(message["data"]["progress"], ensure_ascii=False))
    return 0

if __name__ == "__main__":
    sys.exit(main(json.load(sys.stdin)))
'''


class BoardData(Case):
    def test_progress_has_runs_stations_times_questions_capacity_and_quota(self):
        asks = with_plan(impl_writes({"sia/x.py": "X = 1\n"}, ask="What should X be?"), {"seven_day": 33})
        self.home.setup({1: asks, 2: with_plan(impl_writes({"sia/y.py": "Y = 1\n"}), {"seven_day": 34})},
                        parallel=3, decision={"kind": "cli"})
        self.approve(2)
        self.serve(expect=3)
        # Give the current version a command entry that prints the progress data as it is (SIA's own command, ADR-0015).
        store = self.home.store()
        tmp = self.home.path / "board-tree" / "tree"
        store.fresh_copy(tmp, store.current())
        (tmp / "sia" / "commands.py").write_text(BOARD_ENTRY)
        store.install(tmp, "test: print the progress data", "0", "t", store.current())
        r = self.home.sia("board")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        p = json.loads(r.stdout)
        runs = {x["item"]: x for x in p["runs"]}
        self.assertEqual(runs[1]["status"], "waiting")
        self.assertEqual(runs[1]["station"], "working")
        self.assertTrue(runs[1]["started_at"])
        self.assertEqual(runs[1]["ended_at"], "")
        self.assertEqual(runs[2]["status"], "succeeded")
        self.assertTrue(runs[2]["ended_at"] >= runs[2]["started_at"])
        self.assertEqual([(q["run"], q["kind"], q["text"]) for q in p["questions"]],
                         [(runs[1]["id"], "question", "What should X be?")])
        self.assertEqual((p["lines"][0]["capacity"], p["lines"][0]["busy"]), (3, 0))
        self.assertEqual(len(p["lines"][0]["slots"]), 3)
        claude = next(q for q in p["quota"] if q["program"] == "claude-code")
        seven = [w["used_percent"] for w in claude["windows"] if w["name"] == "seven_day"]
        self.assertIn(seven, ([33.0], [34.0]))  # two Runs at once: either one's reading may be the last recorded
        self.assertGreater(claude["calls"], 0)
        self.assertIn(["cache_read", claude["calls"] * 1000], [list(t) for t in claude["tokens"]])
        self.assertNotIn("usd", r.stdout)  # progress data carries no dollars
