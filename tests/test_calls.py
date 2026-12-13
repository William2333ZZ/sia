"""calls.call: how one agent call ended, whoever did the work (ADR-0017, addendum of 2026-12-13).

The sandboxed process is faked: each case gives what the program printed and how the sandbox ended it, and checks the
ending and the stop the Kernel acts on. Claude Code and Codex print their own way; the answer is in the same terms.
The model gateway's own stops are in tests/test_gateway_quota.py.
One command to rerun: python3 -m unittest tests.test_calls -v
"""

from __future__ import annotations

import json
import tempfile
import types
import unittest
from decimal import Decimal
from pathlib import Path
from unittest import mock

from kernel import agents, calls, launcher, plan_usage, sandbox_run, supervisor

RESETS = 2_000_000_000


def claude(said: str | None, reading: str | None = None) -> str:
    """Claude Code's stream: an optional rate-limit reading, then a result line (an error when it said something)."""
    lines = [json.dumps({"type": "rate_limit_event", "rate_limit_info": {"status": reading, "resetsAt": RESETS}})] \
        if reading else []
    lines.append(json.dumps({"type": "result", "is_error": said is not None, "result": said or "做完了",
                             "session_id": "s-1", "total_cost_usd": 0.5,
                             "usage": {"input_tokens": 3, "output_tokens": 4}}))
    return "\n".join(lines)


def codex(said: str) -> str:
    return "\n".join(json.dumps(e) for e in [{"type": "thread.started", "thread_id": "t-1"},
                                             {"type": "error", "message": said},
                                             {"type": "turn.failed", "error": {"message": said}}])


USAGE_LIMIT = "You've hit your usage limit. Try again later."
LOGIN = "Failed to authenticate. API Error: 401 OAuth access token is invalid."


class Endings(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        d = Path(tmp.name).resolve()
        (d / "home" / "kernel").mkdir(parents=True)
        (d / "home" / "kernel" / "config.json").write_text("{}")
        self.k = supervisor.Kernel(d / "home")
        self.a = {"id": "a-0001", "spent_usd": "0", "calls": []}
        self.d = d
        self.cfg = types.SimpleNamespace(call_timeout_seconds=60)

    def call(self, adapter, printed: str, sandbox: str = "finished", code: int = 1):
        family = "codex" if adapter.name == "codex" else "claude-code"
        inst = launcher.Instance("implementer", self.d / "ws", self.d / "state", family)

        def run(k, a, inst_, argv, stdin, timeout, time_left, label="", agent_login=False, relay=None):
            return sandbox, printed, code
        with mock.patch.object(sandbox_run, "run", run):
            return calls.call(self.k, self.a, adapter, inst, "做点事", Decimal("1"), self.cfg, lambda: 60.0)

    def test_what_the_program_says_and_what_the_kernel_did_decide_the_ending(self):
        claude_code, codex_ = agents.ClaudeCodeAdapter(), agents.CodexAdapter()
        for name, adapter, printed, sandbox, want in (
                ("done", claude_code, claude(None), "finished", ("ok", None)),
                ("plain error", claude_code, claude("出错了"), "finished", ("error", None)),
                ("used up", claude_code, claude(USAGE_LIMIT), "finished", ("quota", agents.Quota())),
                ("used up, also stopped", claude_code, claude(USAGE_LIMIT), "stopped", ("quota", agents.Quota())),
                ("reading says used up", claude_code, claude("出错了", "rejected"), "finished",
                 ("quota", agents.Quota(RESETS))),
                ("login", claude_code, claude(LOGIN), "finished", ("login", agents.Login())),
                ("login, but the time ran out", claude_code, claude(LOGIN), "time_limit", ("time_limit", None)),
                ("codex used up", codex_, codex(USAGE_LIMIT), "finished", ("quota", agents.Quota())),
                ("codex plain error", codex_, codex("出错了"), "timeout", ("timeout", None))):
            with self.subTest(name):
                ending, out = self.call(adapter, printed, sandbox, 0 if name == "done" else 1)
                self.assertEqual((ending, out.stop), want)

    def test_the_outcome_carries_tokens_model_and_the_reading_saved_with_the_one_before(self):
        plan_usage.save(self.k.kernel_dir, "claude-code", {"status": "allowed", "windows": {}})
        ending, out = self.call(agents.ClaudeCodeAdapter(), claude(None, "allowed_warning"), code=0)
        self.assertEqual((ending, out.tokens["input"], out.tokens["output"]), ("ok", 3, 4))
        self.assertEqual(out.quota["before"], {"status": "allowed", "windows": {}})
        self.assertEqual(plan_usage.latest(self.k.kernel_dir)["claude-code"]["status"], "allowed_warning")
        _, out = self.call(agents.CodexAdapter(), codex(USAGE_LIMIT))
        self.assertEqual(out.model, launcher.CODEX_MODELS["implementer"])

    def test_a_call_that_went_through_has_no_stop(self):
        with self.assertRaises(ValueError):
            agents.CallOutcome(True, Decimal("0"), "做完了", stop=agents.Login())


if __name__ == "__main__":
    unittest.main()
