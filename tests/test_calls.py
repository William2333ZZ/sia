"""calls.call: how one agent call ended, whoever did the work (ADR-0017, addendum of 2026-12-13).

The sandboxed process is faked: each case gives what the program printed and how the sandbox ended it, and checks the
ending and the stop the Kernel acts on. Claude Code and Codex print their own way; the answer is in the same terms.
A stop comes only from what the program itself reports, never from the agent's words, and never outweighs an
ending the Kernel gave. The model gateway's own stops are in tests/test_gateway_quota.py.
One command to rerun: python3 -m unittest tests.test_calls -v
"""

from __future__ import annotations

import contextlib
import http.client
import http.server
import json
import subprocess
import sys
import tempfile
import threading
import time
import types
import unittest
from decimal import Decimal
from pathlib import Path
from unittest import mock

from kernel import agents, calls, gates, kernel_box, launcher, login_check, plan_usage, sandbox_run, step, supervisor, supply

RESETS = int(time.time()) + 3600


def claude(said: str | None, reading: str | None = None, answer: str = "done") -> str:
    """Claude Code's stream: an optional rate-limit reading, then a result line (an error when it said something)."""
    lines = [json.dumps({"type": "rate_limit_event", "rate_limit_info": {"status": reading, "resetsAt": RESETS}})] \
        if reading else []
    lines.append(json.dumps({"type": "result", "is_error": said is not None, "result": said or answer,
                             "session_id": "s-1", "total_cost_usd": 0.5,
                             "usage": {"input_tokens": 3, "output_tokens": 4}}))
    return "\n".join(lines)


def codex(said: str) -> str:
    return "\n".join(json.dumps(e) for e in [{"type": "thread.started", "thread_id": "t-1"},
                                             {"type": "error", "message": said},
                                             {"type": "turn.failed", "error": {"message": said}}])


def codex_says(message: str) -> str:
    """Codex with no error event: the agent's last message is all there is."""
    return "\n".join(json.dumps(e) for e in [{"type": "thread.started", "thread_id": "t-1"},
                                             {"type": "item.completed",
                                              "item": {"type": "agent_message", "text": message}}])


USAGE_LIMIT = "You've hit your usage limit. Try again later."
LOGIN = "Failed to authenticate. API Error: 401 OAuth access token is invalid."
AGENT_WORDS = "Reviewing kernel/gates.py: the quota marks look right; usage limit reached is handled too."


class Case(unittest.TestCase):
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
        self.inst = {name: launcher.Instance("implementer", d / "ws", d / "state", supply.program(name).family,
                                             self.k.login_dir(supply.program(name).family))
                     for name in ("claude-code", "codex", "fake-opencode")}

    def call(self, adapter, printed: str, sandbox: str = "finished", code: int = 1, during=lambda: None,
             stderr: str = ""):
        def run(k, a, inst_, launch, stdin, timeout, time_left, label="", relay=None, keep=None):
            during()  # what the program does in its (already prepared) home while it runs
            if keep is not None:
                keep["stderr"] = stderr
            return sandbox, printed, code
        with mock.patch.object(sandbox_run, "run", run):
            return calls.call(self.k, self.a, adapter, self.inst[adapter.name], "do something", Decimal("1"), self.cfg,
                              lambda: 60.0)


class Endings(Case):
    def test_what_the_program_says_and_what_the_kernel_did_decide_the_ending(self):
        claude_code, codex_ = agents.ClaudeCodeAdapter(), agents.CodexAdapter()
        for name, adapter, printed, sandbox, want in (
                ("done", claude_code, claude(None), "finished", ("ok", None)),
                ("plain error", claude_code, claude("something went wrong"), "finished", ("error", None)),
                ("used up", claude_code, claude(USAGE_LIMIT), "finished", ("quota", agents.Quota())),
                ("reading says used up", claude_code, claude("something went wrong", "rejected"), "finished",
                 ("quota", agents.Quota(RESETS))),
                ("login", claude_code, claude(LOGIN), "finished", ("login", agents.Login())),
                ("codex used up", codex_, codex(USAGE_LIMIT), "finished", ("quota", agents.Quota())),
                ("codex plain error", codex_, codex("something went wrong"), "timeout", ("timeout", None))):
            with self.subTest(name):
                ending, out = self.call(adapter, printed, sandbox, 0 if name == "done" else 1)
                self.assertEqual((ending, out.stop), want)

    def test_an_ending_the_kernel_gave_stands_whatever_the_program_said_on_its_way_out(self):
        for sandbox in ("stopped", "time_limit", "timeout"):
            for name, adapter, printed in (("claude used up", agents.ClaudeCodeAdapter(), claude(USAGE_LIMIT)),
                                           ("claude login", agents.ClaudeCodeAdapter(), claude(LOGIN)),
                                           ("codex used up", agents.CodexAdapter(), codex(USAGE_LIMIT))):
                with self.subTest(name, sandbox=sandbox):
                    ending, out = self.call(adapter, printed, sandbox, -15)
                    self.assertEqual((ending, out.stop), (sandbox, None))
        self.assertEqual((gates.exhausted_until(self.k), login_check.broken(self.k)), ({}, {}))

    def test_the_agents_own_words_stop_nothing(self):
        for name, adapter, printed in (
                ("codex agent message", agents.CodexAdapter(), codex_says(AGENT_WORDS)),
                ("claude answer on a failed exit", agents.ClaudeCodeAdapter(), claude(None, answer=AGENT_WORDS)),
                ("opencode text", agents.FakeOpenCodeAdapter({}), json.dumps(
                    {"type": "text", "sessionID": "s-1", "part": {"type": "text", "text": AGENT_WORDS}}))):
            for sandbox, code, ending in (("finished", 1, "error"), ("timeout", -9, "timeout"),
                                          ("time_limit", -15, "time_limit"), ("stopped", -15, "stopped")):
                with self.subTest(name, sandbox=sandbox):
                    self.assertEqual(self.call(adapter, printed, sandbox, code)[0], ending)
        self.assertEqual(gates.exhausted_until(self.k), {})

    def test_the_outcome_carries_tokens_model_and_the_reading_saved_with_the_one_before(self):
        plan_usage.save(self.k.kernel_dir, "claude-code", {"status": "allowed", "windows": {}})
        ending, out = self.call(agents.ClaudeCodeAdapter(), claude(None, "allowed_warning"), code=0)
        self.assertEqual((ending, out.tokens["input"], out.tokens["output"]), ("ok", 3, 4))
        self.assertEqual(out.quota["before"], {"status": "allowed", "windows": {}})
        self.assertEqual(plan_usage.latest(self.k.kernel_dir)["claude-code"]["status"], "allowed_warning")
        _, out = self.call(agents.CodexAdapter(), codex(USAGE_LIMIT))
        self.assertEqual(out.model, agents.CODEX_MODELS["implementer"])

    def test_a_reading_the_agent_could_write_cannot_pause_a_program_for_longer_than_a_plan_window(self):
        def reading():
            sessions = agents.codex_home(self.inst["codex"]) / "sessions" / "2026"
            sessions.mkdir(parents=True)
            (sessions / "rollout-t-1.jsonl").write_text(json.dumps({"payload": {"type": "token_count", "rate_limits": {
                "primary": {"used_percent": 100, "window_minutes": 300, "resets_at": 99_999_999_999}}}}) + "\n")
        ending, out = self.call(agents.CodexAdapter(), codex("something went wrong"), during=reading)
        latest = time.time() + plan_usage.LONGEST_WAIT_SECONDS
        self.assertEqual(ending, "quota")
        self.assertLessEqual(out.stop.until, latest)
        saved = plan_usage.latest(self.k.kernel_dir)["codex"]
        self.assertLessEqual(max(saved["resets_at"], saved["windows"]["five_hour"]["resets_at"]), latest)
        step.hold(self.k, self.a, "codex", out)
        self.assertLessEqual(gates.exhausted_until(self.k)["codex"], latest)

    def test_a_call_that_went_through_has_no_stop(self):
        with self.assertRaises(ValueError):
            agents.CallOutcome(True, Decimal("0"), "done", stop=agents.Login())


def sandboxed(d: Path, code: str, stop: bool = False, **more) -> tuple[str, str, int]:
    """A Python text run by sandbox_run.run, with no sandbox around it."""
    k = types.SimpleNamespace(kernel_dir=d, stop_requested=lambda: stop, clear=lambda a, where: None,
                              runs=types.SimpleNamespace(save=lambda a: None))
    inst = types.SimpleNamespace(write_zone=d, attempt_dir=d, role="implementer")
    with mock.patch.object(launcher, "build_env", lambda inst, launch: {"PATH": "/usr/bin:/bin"}), \
            mock.patch.object(launcher, "serving_egress", lambda inst, launch: contextlib.nullcontext()), \
            mock.patch.object(launcher, "handed_over", lambda inst, launch, where: ({}, ())), \
            mock.patch.object(launcher, "sandboxed_argv", lambda inst, argv, *rest, **named: list(argv)):
        return sandbox_run.run(k, {"id": "a-0001", "log_dir": str(d)}, inst, launcher.Launch((sys.executable, "-c", code)), None, 60,
                               lambda: 3600.0, **more)


class StandardError(Case):
    """#929: a program that says why it failed only on standard error gets those words to its adapter."""

    def test_the_adapter_reads_what_the_program_wrote_on_standard_error(self):
        heard = []

        class Listening(agents.ClaudeCodeAdapter):
            def outcome(self, inst, stdout, exit_code, stderr=""):
                heard.append(stderr)
                return super().outcome(inst, stdout, exit_code, stderr)
        self.call(Listening(), claude("something went wrong"), stderr="why it failed\n")
        self.assertEqual(heard, ["why it failed\n"])

    def test_the_sandbox_hands_back_the_tail_and_the_record_keeps_all_of_it(self):
        said = "x" * (3 * sandbox_run.STDERR_TAIL) + "\nmcode exec failed: no.\n"
        code = f"import sys; sys.stderr.write({said!r}); print('out'); sys.exit(4)"
        kept = {}
        self.assertEqual(sandboxed(self.d, code, label="call", keep=kept), ("finished", "out\n", 4))
        self.assertEqual(len(kept["stderr"]), sandbox_run.STDERR_TAIL)
        self.assertTrue(kept["stderr"].endswith("\nmcode exec failed: no.\n"))
        self.assertEqual((self.d / "001-call.err").read_text(), said)


class EndedWithSia(Case):
    def test_a_program_that_is_gone_before_the_stop_is_seen_was_stopped(self):
        """The guard, or a computer that shuts down, ends SIA and its programs at the same moment."""
        class Gone(subprocess.Popen):
            def poll(self):  # it is over before the Kernel looks
                self.wait()
                return super().poll()
        for code, stop, ending in ((143, True, "stopped"), (0, True, "finished"), (143, False, "finished")):
            with self.subTest(code=code, stop=stop), mock.patch.object(subprocess, "Popen", Gone):
                text = f"raise SystemExit({code})"
                self.assertEqual(sandboxed(self.d, text, stop), (ending, "", code))
                box = kernel_box.run(types.SimpleNamespace(stop_requested=lambda: stop), [sys.executable, "-c", text], self.d,
                                     self.d / "log", 60, lambda: 3600.0, {"PATH": "/usr/bin:/bin"})
                self.assertEqual(box, (ending, code, 0))


class WhatAStopHolds(Case):
    def test_a_cap_holds_nothing_and_an_unknown_stop_is_refused(self):
        cap = agents.CallOutcome(False, Decimal("0"), "hit this call's token cap.", stop=agents.Cap())
        self.assertIsNone(step.hold(self.k, self.a, "opencode", cap))
        self.assertEqual((gates.exhausted_until(self.k), login_check.broken(self.k)), ({}, {}))
        with self.assertRaises(TypeError):
            step.hold(self.k, self.a, "codex", types.SimpleNamespace(stop=object(), output=""))



class AQuestionToAServiceThatDoesNotPlayFair(unittest.TestCase):
    """calls.ask over a real connection, to a service on this machine that ends its answer by closing. length: what it says of the
    answer's length before, if anything."""

    length: int | None = None

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.d = Path(tmp.name).resolve()
        (self.d / "key").write_text("zz-test-key-0123456789abcdef\n")
        (self.d / "key").chmod(0o600)
        self.gone, test = threading.Event(), self

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *args) -> None:
                pass

            def do_POST(self) -> None:
                self.rfile.read(int(self.headers["Content-Length"]))
                self.send_response(200)
                if test.length is not None:
                    self.send_header("Content-Length", str(test.length))
                self.end_headers()
                try:
                    test.answer(self.wfile)
                except OSError:
                    test.gone.set()
        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.config = {"cursor": {"base_url": f"https://127.0.0.1:{server.server_port}", "key_file": str(self.d / "key"),
                                  "limits": {"per_call": 10 ** 9, "per_run": 10 ** 9, "per_day": 10 ** 9}}}
        plain = mock.patch.object(http.client, "HTTPSConnection", lambda host, port, timeout, context:
                                  http.client.HTTPConnection(host, port, timeout=timeout))
        plain.start()
        self.addCleanup(plain.stop)

    def ask(self, seconds: float):
        k = types.SimpleNamespace(kernel_dir=self.d / "kernel", config=types.SimpleNamespace(raw=lambda: self.config),
                                  stop_requested=lambda: False)
        return calls.ask(k, {"id": "a-1", "log_dir": str(self.d / "log")}, "cursor", "implementer", "m",
                         [{"role": "user", "content": "one word"}], seconds)

    def pours(self, size: int, pause: float) -> None:
        def answer(wfile) -> None:
            while True:
                wfile.write(b"x" * size)
                time.sleep(pause)
        self.answer = answer

    def test_an_answer_without_an_end_is_read_only_so_far(self):
        self.pours(65536, 0)
        with mock.patch.object(calls, "ANSWER_MAX", 1 << 20):
            ending, out = self.ask(20)
        self.assertEqual((ending, out.output), ("error", "its answer is longer than the 1 MB that SIA reads"))
        self.assertTrue(self.gone.wait(5), "it is still being read")

    def test_nothing_more_is_read_once_the_time_is_up(self):
        for size, pause in ((1, 0.02), (4096, 0.002)):
            with self.subTest(size=size):
                self.gone.clear()
                self.pours(size, pause)
                ending, out = self.ask(1)
                self.assertEqual((ending, out.output), ("error", "it did not answer in time"))
                self.assertTrue(self.gone.wait(5), "it is still being read")

    def test_an_answer_that_ends_before_its_length_is_no_answer(self):
        said = json.dumps({"choices": [{"finish_reason": "stop", "message": {"role": "assistant", "content": "ok"}}]}).encode()
        self.answer = lambda wfile: wfile.write(said)
        for self.length, came in ((len(said), ("ok", "ok")), (len(said) + 1, ("error", "the connection was lost inside the model's answer"))):
            ending, out = self.ask(20)
            self.assertEqual((ending, out.output), came)

    def test_the_tokens_it_reports_cannot_fill_the_day(self):
        def answers(**usage) -> None:
            said = {"choices": [{"finish_reason": "stop", "message": {"role": "assistant", "content": "ok"}}], "usage": usage}
            self.answer = lambda wfile: wfile.write(json.dumps(said).encode())
        answers(prompt_tokens=12, completion_tokens=5_001, completion_tokens_details={"reasoning_tokens": 5_000})
        ending, out = self.ask(20)
        self.assertEqual((ending, agents.spent(out.tokens)), ("ok", 5_013))
        answers(prompt_tokens=10 ** 12, completion_tokens=10 ** 12)
        ending, out = self.ask(20)
        self.assertEqual(ending, "ok")
        self.assertLess(agents.spent(out.tokens), 500_000)


if __name__ == "__main__":
    unittest.main()
