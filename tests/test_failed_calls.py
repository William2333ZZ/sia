"""Why an agent call failed, and what the Kernel does about it.

The causes are the ones in the live records of 9 to 22 December 2026, and the words are the ones the programs printed
then, shortened: a model service that answers HTTP 503 (a-0690), Cursor's turn cap (a-0657), a port in use (a-0660,
a-0662) and Codex that cannot reach its service (a-0145 to a-0433, 15 calls). No model and no network: the model
gateway is the Kernel's own with its upstream call patched, and the program is a stand-in.

One command to rerun: python3 -m unittest tests.test_failed_calls -v
"""

from __future__ import annotations

import json
import os
import socket
import subprocess
import tempfile
import time
import types
import unittest
from decimal import Decimal
from pathlib import Path
from unittest import mock

from kernel import agents, calls, launcher, resuming, runs, sandbox_run, step, supervisor
from tests.test_codex import CROSS, Case as CodexCase
from tests.test_orchestration import implementer_ok

SID = "3f2b1c4d-5e6f-4a7b-8c9d-0e1f2a3b4c5d"
KEY = "zz-test-key-0123456789abcdef"
NOTE = "Opened on minimax-m4: this session's model wasn't recorded.\n"  # printed on nearly every call, good or bad
INIT = {"type": "system", "subtype": "init", "session_id": SID, "model": "minimax-m4", "permissionMode": "default"}
NO_CHANNEL = ("API error (status 503 Service Unavailable): new_api_error: No available channel for model some-model "
              "under group some-group (distributor) (request id: 20261222)")
# The endings a Kernel from before this change can read in a call's record: it may be rolled back to.
KNOWN_ENDINGS = {"ok", "error", "timeout", "stopped", "time_limit", "quota", "login"}


def api_error(message: str, status: int) -> str:
    """How cursor-agent ends its standard error after the model's endpoint refused it."""
    return "Error: Internal error: " + json.dumps({"message": message, "http_status": status}, indent=2) + "\n"


class CursorCall(unittest.TestCase):
    """One implementer call by Cursor, from calls.call_agent to how the segment ends."""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory(dir="/tmp")  # short: a socket's path has a limit
        self.addCleanup(tmp.cleanup)
        d = Path(os.path.realpath(tmp.name))
        (d / "work" / "impl" / ".sia").mkdir(parents=True)
        (d / "home" / "kernel").mkdir(parents=True)
        program = d / "cursor-agent"
        program.write_bytes(b"\xcf\xfa\xed\xfe" + b"\0" * 60)
        program.chmod(0o755)
        launcher.use_tools({"cursor": str(program)})
        self.addCleanup(launcher.use_tools, {})
        key = d / "key"
        key.write_text(KEY + "\n")
        key.chmod(0o600)
        cursor = {"base_url": "https://models.invalid/v1", "key_file": str(key),
                  "limits": {"per_call": 10**6, "per_run": 10**6, "per_day": 10**6}}
        (d / "home" / "kernel" / "config.json").write_text(json.dumps({"cursor": cursor}))
        self.k = supervisor.Kernel(d / "home")
        self.adapter = agents.CursorAdapter(agents.cursor_settings(cursor))
        self.a = {"id": "a-0001", "number": 1, "programs": {"implementer": "cursor", "reviewer": "cursor"},
                  "spent_usd": "0", "calls": [], "history": [], "workspace": str(d / "work")}
        self.cfg = types.SimpleNamespace(call_timeout_seconds=60, limits=types.SimpleNamespace(per_attempt_seconds=3600))
        self.upstream: list = []  # what the model's endpoint answers: a status, or the error of a failed connection
        self.printed, self.stderr, self.code = [INIT], "", 1

    def asks(self, launch, gw, keep) -> tuple[str, str, int]:
        """Like cursor-agent: ask the model through the gateway once per planned answer, print, and exit."""
        def send(path, headers, body):
            answer = self.upstream.pop(0)
            if isinstance(answer, Exception):
                raise answer
            return answer, {"Content-Type": "application/json"}, iter([b'{"usage":{"prompt_tokens":3}}'])
        while self.upstream:
            reply = gw.handle("POST", "/chat/completions", b"{}", send)
            b"".join(reply.chunks)
            reply.done()
        keep["stderr"] = self.stderr
        return "finished", "\n".join(json.dumps(e) for e in self.printed) + "\n", self.code

    def end(self, process=None):
        """How the segment ends after this one call, recorded as a Run's step records it."""
        process, gateways, make = process or self.asks, [], agents.gateway

        def gateway(*args):
            gateways.append(make(*args))
            return gateways[0]

        def sandboxed(k, a, inst, launch, stdin, timeout, time_left, label, keep=None):
            return process(launch, gateways[0], keep)
        with mock.patch.object(sandbox_run, "_sandboxed", sandboxed), mock.patch.object(agents, "gateway", gateway):
            kind, result, seconds, state = calls.call_agent(
                self.k, self.a, self.adapter, "implementer", "do it", Decimal("1"), self.cfg, lambda: 100.0)
        nxt = {"role": "implementer", "prompt": "do it"}
        step.record_call(self.k, self.a, nxt, Decimal("1"), kind, result, seconds, state)
        return step.ending_after_call(self.k, self.a, self.cfg, "implementer", "cursor", kind, result,
                                      lambda: Decimal("1"))

    def failed(self, *said: str, process=None) -> str:
        end = self.end(process)
        self.assertIsInstance(end, runs.Finished, end)
        self.assertEqual(end.status, "failed")
        for words in ("implementer", "Cursor", *said):
            self.assertIn(words, end.reason)
        self.assertNotIn("\n", end.reason)
        self.assertNotIn("gave no result", end.reason if said else "")
        return end.reason

    def test_a_model_service_that_does_not_answer_pauses_the_run_and_says_why(self):
        self.stderr = NOTE + api_error(NO_CHANNEL, 503)
        refused = ConnectionRefusedError(61, "Connection refused")
        for name, answers, said in (("503", [200, 503, 503, 503], ("HTTP 503", "3 times", "No available channel for model some-model")),
                                    ("no connection", [refused, refused], ("ConnectionRefusedError", "2 times"))):
            with self.subTest(name):
                self.a.update(history=[], calls=[])
                self.upstream = list(answers)
                end = self.end()
                self.assertIsInstance(end, runs.Paused, end)
                for words in ("implementer", "Cursor", *said, "did not go wrong", "carries on by itself", "sia resume",
                              "cursor.base_url"):
                    self.assertIn(words, end.reason)
                self.assertNotIn(KEY, end.reason)
                stopped = {**self.a, "status": end.status, "stop_kind": end.stop_kind, "reason": end.reason}
                verdict = resuming.decide(stopped, resuming.Now(time.time(), can_start=True))
                self.assertEqual(verdict.when, "now", verdict.why)
                self.assertEqual(self.a["history"], [], "the step is done again when the Run carries on")
                self.assertIn(self.a["calls"][-1]["outcome"], KNOWN_ENDINGS)

    def test_a_service_that_answered_again_is_not_why_the_call_failed(self):
        for last in (200, 404):  # 404: it is there, and says it has no such model
            with self.subTest(last=last):
                self.upstream = [503, 503, last]
                self.stderr = api_error("API error (status 404 Not Found): model_not_found: some-model", 404)
                self.failed("model_not_found: some-model", "Kernel config's cursor section")

    def test_a_used_up_quota_the_program_reports_waits_for_its_reset_whatever_the_service_last_answered(self):
        self.printed = [INIT, {"type": "result", "is_error": True, "result": "You've hit your usage limit.", "session_id": SID}]
        self.upstream = [503]
        self.assertEqual(self.end().stop_kind, "plan")

    def test_a_call_cut_off_at_its_turn_cap_says_so_and_its_handoff_is_not_taken(self):
        result = Path(self.a["workspace"]) / "impl" / ".sia" / "result.json"
        result.write_text('{"handoff": "review"}\n')  # a-0657 wrote it two tool calls before the cap
        self.upstream, self.stderr = [200], NOTE + "Error: max turns reached\n"
        self.failed(f"{agents.CURSOR_MAX_TURNS} turns", "workspace", "smaller")

    def test_a_call_past_its_timeout_says_what_a_person_can_do(self):
        self.failed("timed out", "process log", "smaller", process=lambda launch, gw, keep: ("timeout", "", -9))

    def test_a_port_in_use_is_named(self):
        def boots(launch, gw, keep):
            """The real boot in front of cursor-agent, on a port another program listens on."""
            with socket.create_server(("127.0.0.1", launch.port)):
                p = subprocess.run(launch.argv, input="", capture_output=True, text=True, timeout=30)
            keep["stderr"] = p.stderr
            return "finished", p.stdout, p.returncode
        reason = self.failed("did not start", "in use by another program", process=boots)
        self.assertRegex(reason, r"port [2-4]\d{4}\b")

    def test_a_program_that_says_nothing_is_named_with_its_exit_code(self):
        for stderr in ("", NOTE, "Error: max turns reached\nsomething a command printed after it\n"):
            with self.subTest(stderr=stderr):
                self.stderr, self.code = stderr, 7
                self.assertIn("Cursor gave no result (it exited with code 7)", self.failed())

    def test_what_looks_like_a_key_reaches_no_record(self):
        secret = "sk-abcdefghijklmnop1234"
        self.upstream, self.stderr = [400], api_error(f"API error (status 400 Bad Request): wrong key {secret}", 400)
        self.assertNotIn(secret, self.failed("status 400 Bad Request"))
        self.assertNotIn(secret, self.k.record.events_file.read_text() + json.dumps(self.a))


def tries(first: int, last: int) -> list[dict]:
    return [{"type": "error", "message": f"Reconnecting... {n}/5 (workspace routing discovery failed)"}
            for n in range(first, last + 1)]


class CodexWords(unittest.TestCase):
    """Codex counts its tries to reach its service. Only a call that ended on the last of them is the service's fault."""
    FAILED = {"type": "turn.failed", "error": {"message": "workspace routing discovery failed"}}
    FELL_BACK = {"type": "item.completed", "item": {"type": "error", "message": "Falling back from WebSockets to HTTPS"}}
    WORKED = {"type": "item.completed", "item": {"type": "command_execution", "command": "ls"}}

    def stop(self, *events):
        said = "\n".join(json.dumps(e) for e in ({"type": "thread.started", "thread_id": SID}, *events))
        with tempfile.TemporaryDirectory() as d:
            inst = launcher.Instance("reviewer", Path(d) / "ws", Path(d) / "state", "codex", Path(d) / "login")
            return agents.CodexAdapter().outcome(inst, said, 1).stop

    def test_only_the_last_try_counts(self):
        self.assertEqual(self.stop(*tries(2, 5), self.FELL_BACK, *tries(1, 5), self.FAILED), agents.Unavailable())
        self.assertIsNone(self.stop(*tries(2, 4), self.FAILED))
        self.assertIsNone(self.stop(*tries(2, 5), self.WORKED, self.FAILED))
        used_up = {"type": "turn.failed", "error": {"message": "You've hit your usage limit."}}
        self.assertEqual(self.stop(*tries(1, 5), used_up), agents.Quota())


class CarriesOn(CodexCase):
    """The whole way through `sia serve`: the service is down for the first call and answers the next."""

    def serve_until_idle(self, implementer: dict) -> None:
        self.home.config(implementer=implementer)
        self.home.slots([CROSS[0]], parallel=2)
        f = self.home.kernel / "config.json"
        f.write_text(json.dumps({**json.loads(f.read_text()), "self_resume": {"backoff_seconds": 0}}))
        self.home.file_and_approve()
        r = self.home.sia("serve", "--until-idle", timeout=300)
        self.assertNotIn("Traceback", r.stdout + r.stderr)

    def test_the_run_waits_and_finishes_without_a_person(self):
        works = implementer_ok()
        self.serve_until_idle({**works, "turns": [{"unserved": True}, *works["turns"]]})
        a, = self.home.attempts()
        self.assertEqual(a["status"], "succeeded", a["reason"])
        self.assertEqual([(e["cause"], e["count"]) for e in self.home.events("self_resumed")], [("model", 1)])

    def test_a_service_that_stays_down_goes_to_a_person_after_the_cap(self):
        self.serve_until_idle({"turns": [{"unserved": True}]})
        a, = self.home.attempts()
        self.assertEqual((a["status"], a["stop_kind"], len(a["calls"])), ("stopped", "model", 4), a["reason"])
        self.assertIn("The model service of fake Codex", a["reason"])
        self.assertEqual(len(self.home.events("self_resume_gave_up")), 1)
        self.assertIn("the Kernel has resumed it 3 times by itself", self.home.sia("status").stdout)


if __name__ == "__main__":
    unittest.main()
