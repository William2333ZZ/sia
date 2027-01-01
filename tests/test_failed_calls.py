"""Why an agent call failed, and what the Kernel does about it.

The causes are the ones in the live records of 9 to 22 December 2026, and the words are the ones the programs printed
then, shortened: a model service that answers HTTP 503 (a-0690), a model its endpoint stopped offering (three Runs on
22 December), Cursor's turn cap (a-0657), a port in use (a-0660, a-0662) and Codex that cannot reach its service (a-0145
to a-0433, 15 calls). No model and no network: the model gateway is the Kernel's own with its upstream call patched, and
the program is a stand-in.

One command to rerun: python3 -m unittest tests.test_failed_calls -v
"""

from __future__ import annotations

import contextlib
import json
import os
import signal
import socket
import subprocess
import tempfile
import time
import types
import unittest
from decimal import Decimal
from pathlib import Path
from unittest import mock

from kernel import agents, calls, gates, launcher, login_check, records, resuming, review_copy, runs, sandbox_run, step, supervisor
from tests.test_codex import CROSS, Case as CodexCase
from tests.test_gates import Case as GatesCase
from tests.test_orchestration import LIMITS, implementer_ok
from tests.test_parallel import impl_writes

SID = "3f2b1c4d-5e6f-4a7b-8c9d-0e1f2a3b4c5d"
KEY = "zz-test-key-0123456789abcdef"
NOTE = "Opened on minimax-m4: this session's model wasn't recorded.\n"  # printed on nearly every call, good or bad
INIT = {"type": "system", "subtype": "init", "session_id": SID, "model": "minimax-m4", "permissionMode": "default"}
NO_CHANNEL = ("API error (status 503 Service Unavailable): new_api_error: No available channel for model some-model "
              "under group some-group (distributor) (request id: 20261222)")
MODEL = "some-model"
GONE = {"error": {"code": "model_not_found", "message": "No available channel for model some-model under group some-group "
                                                        "(distributor) (request id: 20261222)"}}
# The endings a Kernel from before this change can read in a call's record: it may be rolled back to.
SAYS_OK = 200, {"choices": [{"finish_reason": "stop", "message": {"role": "assistant", "content": "ok"}}]}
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
        cursor = {"base_url": "https://models.invalid/v1", "key_file": str(key), "models": {"implementer": MODEL},
                  "limits": {"per_call": 10**6, "per_run": 10**6, "per_day": 10**6}}
        seat = {"implementer": "cursor", "reviewer": "cursor"}
        (d / "home" / "kernel" / "config.json").write_text(json.dumps(
            {"cursor": cursor, "parallel_attempts": 2, "limits": LIMITS, "agent": {"slots": [seat]},
             "github": {"kind": "fake"}, "decision_maker": {"kind": "fake"}, "network": {"proxy": None}}))
        self.k = supervisor.Kernel(d / "home")
        self.adapter = agents.CursorAdapter(agents.cursor_settings(cursor))
        self.a = {"id": "a-0001", "number": 1, "programs": {"implementer": "cursor", "reviewer": "cursor"},
                  "spent_usd": "0", "calls": [], "history": [], "workspace": str(d / "work")}
        self.cfg = types.SimpleNamespace(call_timeout_seconds=60, limits=types.SimpleNamespace(per_attempt_seconds=3600))
        # What the model's endpoint answers: a status, a status and what it says, or the error of a failed connection.
        self.upstream: list = []
        self.word: tuple | None = SAYS_OK  # what it answers when SIA asks it for one word (self.words); None: nothing at all
        self.words: list = []
        self.asked = MODEL
        self.printed, self.stderr, self.code = [INIT], "", 1

    def asks(self, launch, gw, keep) -> tuple[str, str, int]:
        """Like cursor-agent: ask the model through the gateway once per planned answer, until the Kernel ends the call;
        print, and exit."""
        def send(path, headers, body):
            answer = self.upstream.pop(0)
            if isinstance(answer, Exception):
                raise answer
            status, said = answer if isinstance(answer, tuple) else (answer, {"usage": {"prompt_tokens": 3}})
            return status, {"Content-Type": "application/json"}, iter([json.dumps(said).encode()])
        while self.upstream:
            reply = gw.handle("POST", "/chat/completions", json.dumps({"model": self.asked}).encode(), send)
            b"".join(reply.chunks)
            reply.done()
            if self.time_left() <= 0:
                return "time_limit", "\n".join(json.dumps(e) for e in self.printed) + "\n", -15
        keep["stderr"] = self.stderr
        return "finished", "\n".join(json.dumps(e) for e in self.printed) + "\n", self.code

    @contextlib.contextmanager
    def standing_in(self, process):
        """process is what runs instead of cursor-agent, and self.word what the service answers to SIA itself."""
        gateways, make = [], agents.gateway

        def gateway(*args):
            gateways.append(make(*args))
            return gateways[-1]

        def upstream(gw, path, headers, body):
            self.words.append(json.loads(body)["messages"])
            while self.word is None:
                if gw.closed:
                    raise OSError("closed")
                time.sleep(0.01)
            return self.word[0], {"Content-Type": "application/json"}, iter([json.dumps(self.word[1]).encode()])

        def sandboxed(k, a, inst, launch, stdin, timeout, time_left, label, keep=None):
            self.time_left = time_left
            return process(launch, gateways[0], keep)
        with mock.patch.object(sandbox_run, "_sandboxed", sandboxed), mock.patch.object(agents, "gateway", gateway), \
                mock.patch.object(agents.Gateway, "upstream", upstream):
            yield

    def end(self, process=None):
        """How the segment ends after this one call, recorded as a Run's step records it."""
        with self.standing_in(process or self.asks):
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

    def paused(self, *answers, word=SAYS_OK) -> runs.Paused:
        """How the Run waits after a call that ended with these answers of the service, which says this to one word."""
        self.a.update(history=[], calls=[])
        self.upstream, self.word, self.words = list(answers), word, []
        end = self.end()
        self.assertIsInstance(end, runs.Paused, end)
        self.assertEqual(self.a["history"], [], "the step is done again when the Run carries on")
        self.assertIn(self.a["calls"][-1]["outcome"], KNOWN_ENDINGS)
        return end

    def test_a_service_that_refuses_even_one_word_stops_the_run_as_a_login_that_does_not_work(self):
        """An account that is closed, an address or a model that the settings name wrong: nothing that anybody asks there goes through."""
        self.stderr = NOTE + api_error("this account is closed for now", 400)
        account, closed = "It may be the account there, or the address in the settings", {"error": {"message": "closed for now"}}
        both = {"choices": [{"finish_reason": "stop", "message": {"content": ""}}], **closed}
        for status, says, why in (*((n, closed, account) for n in (400, 403, 404, 413, 200)),
                                  *((200, says, account) for says in ("<html>back soon</html>", {"choices": []}, {"status": "ok"}, both)),
                                  (302, closed, "redirects to another one, which SIA does not follow")):
            with self.subTest(status, says=says):
                login_check.forget(self.k, ["cursor"])
                end = self.paused(200, status, word=(status, says))
                self.assertEqual((end.stop_kind, self.words), ("login", [[{"role": "user", "content": calls.ONE_WORD}]]))
                said = login_check.said(self.k, "cursor")
                for words in ("Not even one word goes through", why, "this account is closed for now"):
                    self.assertIn(words, said)
                self.assertEqual(account in said, why == account)
                self.assertNotIn(KEY, said)

    def test_a_model_that_answers_one_word_in_an_odd_form_has_answered_it(self):
        ok = {"finish_reason": "stop", "message": {"content": "ok"}}
        for says in ({"choices": [ok]}, {"choices": [ok, ok]}, {"choices": [{**ok, "finish_reason": "length"}]}):
            with self.subTest(says):
                self.upstream, self.word = [400], (200, says)
                self.failed()

    def test_a_refusal_before_the_service_went_away_says_nothing_of_the_work(self):
        self.stderr = api_error("API error (status 400 Bad Request)", 400)
        self.assertEqual((self.paused(400, 503).stop_kind, self.words), ("model", []))

    def test_what_one_word_meets_is_what_the_run_waits_for(self):
        for word, kind in (((401, {}), "login"), ((402, {}), "plan"), ((429, {}), "model"), ((503, {}), "model"),
                           ((404, {"error": {"code": "model_not_found"}}), "model")):
            with self.subTest(word):
                self.assertEqual(self.paused(400, word=word).stop_kind, kind)

    def test_what_the_credit_does_not_cover_is_waited_for_at_the_first_answer_though_one_word_would_go_through(self):
        for status, error in ((402, {"message": "Insufficient Balance"}), *((403, {"code": code}) for code in
                              ("insufficient_quota", "insufficient_user_quota", "pre_consume_token_quota_failed"))):
            with self.subTest(status, error=error):
                end = self.paused(200, (status, {"error": error}), 200)
                self.assertEqual((end.stop_kind, self.words, len(self.upstream)), ("plan", [], 1), "the call ended there")
                self.assertIn(f"HTTP {status}: the credit there does not cover this request", end.reason)

    def test_a_program_that_gives_up_at_a_quota_before_the_third_refusal_waits_too(self):
        self.stderr = api_error("API error (status 429 Too Many Requests)", 429)
        self.assertEqual((self.paused(200, 429).stop_kind, self.words), ("plan", []))

    def test_one_word_is_asked_when_nothing_else_says_what_ended_the_call(self):
        cut = "Error: Internal error: " + json.dumps({"message": "cut", "error_kind": "max_tokens_truncation"}, indent=2) + "\n"
        for stderr, answers, asked in (("", [200], 1), ("", [400], 1), (api_error("API error (status 400 Bad Request)", 400), [400], 1),
                                       ("Error: max turns reached\n", [400], 0), (cut, [400], 0)):
            with self.subTest(stderr, answers=answers):
                self.upstream, self.stderr, self.words = answers, stderr, []
                self.failed()
                self.assertEqual(len(self.words), asked)

    def test_one_word_without_an_answer_holds_the_run_no_longer_than_a_look_at_a_key(self):
        with mock.patch.object(login_check, "KEY_SECONDS", 0.3):
            end = self.paused(400, word=None)
        self.assertEqual(end.stop_kind, "model", end)
        self.assertIn(calls.LATE, end.reason)

    def test_a_person_can_stop_it_while_one_word_is_asked(self):
        with mock.patch.object(self.k, "stop_requested", lambda: bool(self.words)):
            end = self.paused(400, word=None)
        self.assertEqual((end.status, end.stop_kind), ("stopped", ""), end)

    def test_one_word_leaves_the_log_of_the_call_as_it_is(self):
        log = self.k.runs_dir / self.a["id"] / "001-implementer.out"
        log.parent.mkdir(parents=True)
        log.write_text("what the program printed")
        self.upstream = [400]
        self.failed()
        self.assertEqual((len(self.words), log.read_text()), (1, "what the program printed"))

    def test_a_service_that_says_nothing_until_the_time_of_the_call_is_over_was_not_there(self):
        for last, ending, status, kind in ((TimeoutError("timed out"), "timeout", "stopped", "model"), (200, "timeout", "failed", ""),
                                           (TimeoutError("timed out"), "time_limit", "stopped", "model"), (200, "time_limit", "limit_reached", "")):
            def waits(launch, gw, keep):
                self.asks(launch, gw, keep)
                return ending, json.dumps(INIT) + "\n", -9
            with self.subTest(last, ending=ending):
                self.a.update(history=[], calls=[])
                self.upstream = [200, last]
                end = self.end(waits)
                self.assertEqual((end.status, getattr(end, "stop_kind", "")), (status, kind), end)

    def test_time_in_which_the_model_gave_nothing_is_not_the_runs_own(self):
        ahead, monotonic, gives = [0.0], time.monotonic, (200, {"usage": {"prompt_tokens": 3, "completion_tokens": 7}})

        def takes_long(launch, gw, keep):
            ahead[0] += 200
            return self.asks(launch, gw, keep)
        a = {**self.k.runs.create("an Order"), "workspace": self.a["workspace"], "programs": self.a["programs"]}
        nxt, team = {"role": "implementer", "prompt": "do it", "station": "work"}, agents.from_config(self.k.config.checked().agent)
        for answers, counted in (([503], 0), ([(402, {})], 0), ([401], 0), ([gives, 503], 1), ([gives, (402, {})], 1), ([400], 2)):
            with self.subTest(answers):
                a.update(active_seconds=60.0, history=[], calls=[])
                self.upstream = list(answers)
                ends = [{"next": nxt}, {"next": nxt}, runs.Finished.failed("no step is left")]
                with self.standing_in(takes_long), mock.patch.object(time, "monotonic", lambda: monotonic() + ahead[0]), \
                        mock.patch.object(self.k, "catch_stop_signals"), mock.patch.multiple(review_copy, ensure_workspace=mock.DEFAULT, last_try=mock.DEFAULT), \
                        mock.patch.multiple(step, next_step=mock.Mock(side_effect=ends), gate_before_call=lambda *_: Decimal("1")):
                    step.run_segment(self.k, a, self.k.config.checked(), team)
                self.assertAlmostEqual(a["active_seconds"], 60 + counted * 200, delta=30)
                self.assertEqual(sum(c["seconds"] for c in a["calls"]) // 200, max(counted, 1), "each call's own record says how long it took")

    def gone(self, answers: list) -> runs.Paused:
        """The Run is paused because its model is gone; the reason says so and what to change."""
        self.a.update(history=[], calls=[])
        self.upstream = list(answers)
        end = self.end()
        self.assertIsInstance(end, runs.Paused, end)
        for words in ("implementer", "Cursor", f"The model {MODEL}", "is not there", "asks for this model again now and then", "did not go wrong",
                      "cursor.models.implementer", "cursor.base_url"):
            self.assertIn(words, end.reason)
        for words in ("was not available", KEY, "models.invalid", "some-group", "\n"):
            self.assertNotIn(words, end.reason)
        self.assertEqual(self.a["history"], [], "the step is done again when the Run carries on")
        self.assertIn(self.a["calls"][-1]["outcome"], KNOWN_ENDINGS)
        return end

    def test_a_model_the_endpoint_does_not_have_ends_the_call_after_one_repeat_whatever_the_status(self):
        self.stderr = NOTE + api_error(NO_CHANNEL, 503)
        for status in (503, 404, 400, 200):
            with self.subTest(status=status):
                self.assertIn(f"HTTP {status}", self.gone([200, *[(status, GONE)] * 46]).reason)
                self.assertEqual(len(self.upstream), 44, "the first such answer, and one repeat")

    def test_a_program_that_gives_up_at_the_first_such_answer_did_not_fail(self):
        self.stderr = api_error("API error (status 404 Not Found): model_not_found: some-model", 404)
        self.gone([(404, GONE)])

    def test_only_the_code_says_the_model_is_gone_and_only_of_the_model_this_call_asks_for(self):
        words = {"error": {"code": "get_channel_failed", "message": "model_not_found: No available channel for model some-model"}}
        for name, asked, answers in (("the words alone", MODEL, [(503, words)] * 5), ("a text", MODEL, [(503, "model_not_found")] * 5),
                                     ("the agent asked for another model, then the service went down", "another", [(503, GONE)] * 4 + [503])):
            with self.subTest(name):
                self.asked, self.upstream = asked, list(answers)
                self.assertEqual(self.end().stop_kind, "model")
                self.assertEqual(self.upstream, [], "retried as before")
        self.upstream = [(404, GONE)]  # and the service that said so of another model is up
        self.failed()

    def test_a_model_that_is_there_at_the_repeat_ends_nothing(self):
        self.printed, self.code = [INIT, {"type": "result", "is_error": False, "result": "done", "session_id": SID}], 0
        self.upstream = [(503, GONE), 200, (503, GONE), 200]
        self.assertIsNone(self.end())
        self.assertEqual(self.upstream, [])

    def config(self, **cursor) -> None:
        f = self.k.kernel_dir / "config.json"
        raw = json.loads(f.read_text())
        f.write_text(json.dumps({**raw, "cursor": {**raw["cursor"], **cursor}}))

    def held(self) -> dict:
        return gates.paused(self.k, types.SimpleNamespace(pause_after_failures=5), None)

    def verdict(self) -> resuming.Verdict:
        return resuming.verdicts(self.k, self.k.runs.all(), set())["a-0001"]

    def test_a_run_whose_model_is_gone_asks_for_it_now_and_then_and_holds_its_program_meanwhile(self):
        self.a = {**self.k.runs.create("an Order"), "workspace": self.a["workspace"], "programs": self.a["programs"]}
        self.k.runs.end_segment(self.a, self.gone([(503, GONE)] * 5))
        self.assertEqual(self.verdict().when, "now", "it may be back in a moment")
        self.k.runs.save({**self.a, "self_resumed": [{"at": time.time(), "cause": "model_gone"}] * 9})
        self.assertEqual(self.verdict().when, "later", "a rest between two tries, and no cap")
        self.assertIn("cursor", self.held(), "one such Run is enough: the next would end the same")
        for said in (self.verdict().why, self.held()["cursor"].recover):
            self.assertIn("cursor.models.implementer", said, "each says by itself what to change")
        said = self.k.status()[1]
        for words in ("SIA paused new work for Cursor", f"the model {MODEL} is not there", "cursor.models.implementer",
                      "cursor.base_url", "sia unpause"):
            self.assertIn(words, said)
        self.assertNotIn("was not available", said)
        self.config(models={"implementer": MODEL, "reviewer": "another"})
        self.assertEqual((self.verdict().when, list(self.held())), ("later", ["cursor"]), "not the model that is gone")
        for name, change in (("the model", {"models": {"implementer": "another"}}), ("the address", {"base_url": "https://other.invalid/v1"})):
            with self.subTest(name):
                was = (self.k.kernel_dir / "config.json").read_text()
                self.config(**change)
                self.assertEqual((self.verdict().when, self.held()), ("now", {}))
                (self.k.kernel_dir / "config.json").write_text(was)
        self.k.unpause()
        self.assertEqual((self.verdict().when, self.held()), ("later", {}), "a person opens dispatch; the Run stays")

    def test_a_setup_changed_while_the_call_was_running_carries_the_run_on_at_once(self):
        self.a = {**self.k.runs.create("an Order"), "workspace": self.a["workspace"], "programs": self.a["programs"]}
        self.config(models={"implementer": "another"})  # the call asks for the model it was started with
        self.k.runs.end_segment(self.a, self.gone([(503, GONE)] * 5))
        self.assertEqual((self.verdict().when, self.held()), ("now", {}))

    def test_a_program_whose_model_is_gone_gets_work_again_once_a_run_succeeds(self):
        """Another program implements here: the one whose model is gone is held, and only that one."""
        self.a = {**self.k.runs.create("an Order"), "workspace": self.a["workspace"], "programs": self.a["programs"]}
        end = self.gone([(503, GONE)] * 5)
        self.a["programs"] = {"implementer": "codex", "reviewer": "cursor"}
        self.k.runs.end_segment(self.a, end)
        other = {**self.k.runs.create("another"), "programs": {"implementer": "cursor", "reviewer": "cursor"}}
        self.k.runs.end_segment(other, runs.Finished.failed("its tests fail"))
        self.assertEqual(list(self.held()), ["cursor"], "a failure does not say the model is back")
        self.k.runs.resumed(self.a)
        self.assertIn("cursor", self.held(), "nor does another try, until it has worked")
        self.k.record.event("version_installed", self.a["id"])
        self.k.runs.end_segment(self.a, runs.Finished.succeeded("done"))
        self.assertEqual(self.held(), {})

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

    def test_a_cause_the_program_states_itself_wins_over_what_the_service_last_answered(self):
        """The agent can ask the gateway itself (a curl for a model that is not there): a 503 to that is no outage."""
        port = "OSError: [Errno 48] Address already in use (while attempting to bind on address ('127.0.0.1', 23456))\n"
        for stderr, printed, said in (("Error: max turns reached\n", [INIT], "turns"), (port, [], "port 23456")):
            with self.subTest(said):
                self.upstream, self.stderr, self.printed = [200, 503], stderr, printed
                self.failed(said)

    def test_a_pause_names_who_carries_the_run_on(self):
        limit = {"type": "result", "is_error": True, "result": "You've hit your usage limit.", "session_id": SID}
        for kind, printed, answers in (("model", [INIT], [503]), ("login", [INIT], [401]), ("plan", [INIT, limit], [200])):
            with self.subTest(kind=kind):
                self.printed, self.upstream = printed, list(answers)
                end = self.end()
                self.assertEqual(end.stop_kind, kind)
                self.assertRegex(end.reason, r"The running SIA carries on by itself [^;]+; if SIA is not running, use `sia resume`\.")

    def test_a_call_cut_off_at_its_turn_cap_says_so_and_its_handoff_is_not_taken(self):
        result = Path(self.a["workspace"]) / "impl" / ".sia" / "result.json"
        result.write_text('{"handoff": "review"}\n')  # a-0657 wrote it two tool calls before the cap
        self.upstream, self.stderr = [200], NOTE + "Error: max turns reached\n"
        self.failed(f"{agents.CURSOR_MAX_TURNS} turns", "workspace", "smaller")

    def test_a_call_past_its_timeout_says_what_a_person_can_do(self):
        self.failed("timed out", "process log", "smaller", process=lambda launch, gw, keep: ("timeout", "", -9))

    def test_a_reply_that_was_cut_is_named_and_its_session_can_go_on(self):
        self.stderr = "Error: Internal error: " + json.dumps(
            {"message": "response truncated by max_tokens", "error_kind": "max_tokens_truncation"}, indent=2) + "\n"
        self.failed("The model's reply grew longer than it can give in one piece", "Split the Order into smaller ones")
        for stderr, by in ((self.stderr, "reply"), ("Error: max turns reached\n", "turns")):
            for session, cut in ((json.dumps(INIT), by), ("", "")):  # none was begun, or its name is not printed
                self.assertEqual(agents.cursor_outcome(session, 1, stderr).cut, cut)
        for other in (api_error(NO_CHANNEL, 503), self.stderr.replace("max_tokens_truncation", "another_kind")):
            self.assertEqual(agents.cursor_outcome(json.dumps(INIT), 1, other).cut, "")

    def test_a_session_whose_reply_was_cut_goes_on_at_its_own_step_alone(self):
        """A Kernel from before this change may do the step in between, and then it is another agent's turn."""
        reply, turns = (agents.CallOutcome(False, None, "", session_id=SID, cut=by) for by in ("reply", "turns"))
        self.assertTrue(step.once_more(self.a, "error", reply, "/its/folder"))
        self.assertEqual(step.cut_session(self.a), ({"session": SID, "state_dir": "/its/folder"}, step.GO_ON["reply"]))
        self.a["history"].append({"role": "implementer", "ok": True})
        self.assertIsNone(step.cut_session(self.a))
        for cut in (reply, turns, turns):  # each step has as many, whatever cut its calls short
            self.assertTrue(step.once_more(self.a, "error", cut, "/another"))
            self.assertEqual(step.cut_session(self.a), ({"session": SID, "state_dir": "/another"}, step.GO_ON[cut.cut]))
        self.a["cut"].pop("by")  # as a Kernel wrote it that knew of the reply alone
        self.assertEqual(step.cut_session(self.a)[1], step.GO_ON["reply"])
        self.assertTrue(step.once_more(self.a, "error", turns, "/another"))
        self.assertIsNone(step.cut_session(self.a), "the step begins anew")
        self.assertFalse(step.once_more(self.a, "error", turns, "/another"))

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
        for room in range(4, 24, 4):  # a key that the cut to length would leave half of
            self.upstream, self.stderr = [400], "Error: " + "x" * (agents.CURSOR_REPORT_MAX - room) + f" {secret}\n"
            self.end()
            self.assertNotIn("sk-", self.k.record.events_file.read_text() + json.dumps(self.a), room)

    def test_what_a_service_says_reaches_a_record_plain_and_without_a_part_of_its_key(self):
        for status, end in ((400, runs.Finished), (503, runs.Paused)):
            for said, told in ((f"Incorrect API key: {KEY[:5]}****{KEY[-4:]}", "its words are left out"),
                               ("no \x1b]0;title\x07plan\x1b[2J \u202ehere\x07", "no plan here")):
                with self.subTest(status=status, said=said):
                    self.upstream, self.stderr = [status], api_error(said, status)
                    ended = self.end()
                    self.assertIsInstance(ended, end)
                    self.assertIn(told, ended.reason)
                    kept = self.k.record.events_file.read_text() + json.dumps(self.a, ensure_ascii=False) + ended.reason
                    self.assertNotIn(KEY[-4:], kept)
                    self.assertNotRegex(kept, "\\\\u001b|\\\\u0007|\u202e|\x1b")

    def test_mcodes_reason_is_wiped_before_it_is_cut(self):
        why = "x" * (agents.MCODE_FAILURE_MAX - 9) + " sk-abcdefghijklmnop1234"
        self.assertNotIn("sk-", agents.mcode_outcome("", 4, f"mcode exec failed: {why}\n").output)


class Wiped(unittest.TestCase):
    """What a program printed, on its way into a record."""

    def test_logins_and_the_home_folder_are_taken_out(self):
        home = str(Path.home())
        for text, want in (
                ("fetch https://bob:hunter2pass@proxy.example/v1 failed", "fetch https://[looks like a key, wiped]@proxy.example/v1 failed"),
                ("Authorization: Basic dXNlcjpwYXNzd29yZA== refused", "[looks like a key, wiped] refused"),
                ("no AIza" + "Sy" * 17 + " and xoxb-" + "12-ab" * 5, "no [looks like a key, wiped] and [looks like a key, wiped]"),
                (f"cannot open {home}/SIA/run/a-1/x", "cannot open ~/SIA/run/a-1/x"), (f"in '{home}'.", "in '~'.")):
            with self.subTest(text):
                self.assertEqual(records.wiped(text), want)

    def test_a_long_text_takes_no_time(self):
        # Without the cut that wiped makes first, the longest takes minutes. A server's processor can be slower than a Mac's.
        most = 0.5 if launcher.SYSTEM == "darwin" else 2
        for unit in ("AIza", "xoxb-", "eyJ-", "eyJ_a-", "eyJaaaaaaaa.", "eyJaaaaaaaa-eyJ-", "://a:b", "token ", "bearer ", "sk-", "-----BEGIN A"):
            with self.subTest(unit):
                began = time.process_time()  # its own work, however busy the machine is
                records.wiped(unit * (1024 * 1024 // len(unit)), 8_000)
                self.assertLess(time.process_time() - began, most)

    def test_a_web_token_is_taken_out_wherever_it_starts(self):
        jwt = "eyJhbGciOiJIUzI1NiJ9.eyJlbWFpbCI6ImJvYkBleGFtcGxlLmNvbSJ9.c2lnbmF0dXJl"
        for before in ("", "t=", "'", "session-", "a-b-"):
            with self.subTest(before):
                self.assertNotIn("eyJ", records.wiped(f"said {before}{jwt} then stopped"))
        key = "ghp_" + "a1" * 10
        for joined in (f"{key}-{jwt}", f"x-{key}-{jwt}", f"{jwt} {key}"):
            with self.subTest(joined):
                left = records.wiped(joined)
                self.assertNotIn(key, left)
                self.assertNotIn("eyJ", left)

    def test_ordinary_text_is_left_alone(self):
        for text in ("connect to http://127.0.0.1:7890/x?mail=a@b.example failed", "see https://github.com/@octocat at 10:30",
                     "basic authentication is off", "Authorization: Basic authentication is not supported", f"{Path.home()}-old/x"):
            with self.subTest(text):
                self.assertEqual(records.wiped(text), text)


def tries(first: int, last: int, why: str = "workspace routing discovery failed") -> list[dict]:
    return [{"type": "error", "message": f"Reconnecting... {n}/5 ({why})"} for n in range(first, last + 1)]


class OddOutput(unittest.TestCase):
    def test_a_line_that_no_program_should_print_ends_no_call_that_went_through(self):
        claude = {"type": "result", "is_error": False, "result": "done", "session_id": "s", "total_cost_usd": 0}
        codex = ({"type": "thread.started", "thread_id": "s"}, {"type": "item.completed", "item": {"type": "agent_message", "text": "done"}}, {"type": "turn.completed"})
        for odd in ("[" * 1_000_000, "1" * 5000, '{"tool_use": ' + "[" * 1_000_000, "{"):
            for read, lines in ((agents.parse_claude_json, (claude,)), (agents.parse_codex_json, codex)):
                with self.subTest(read=read.__name__, odd=odd[:20]):
                    out = read("\n".join([odd, *map(json.dumps, lines), odd]), 0)
                    self.assertEqual((out.ok, out.output, out.session_id), (True, "done", "s"))
            self.assertEqual(agents.claude_tool_calls_under(f"{odd}\n", Path("/w")), 0)

    def test_a_reply_goes_on_after_a_sign_that_is_no_line_break_in_json(self):
        said = "One line.\u2028Another.\u2029A third.\x85The end."
        part = {"type": "text", "sessionID": "s", "part": {"text": said}}
        for read, lines in (
                (agents.parse_claude_json, ({"type": "result", "result": said, "session_id": "s", "total_cost_usd": 0},)),
                (agents.parse_codex_json, ({"type": "thread.started", "thread_id": "s"}, {"type": "item.completed", "item": {"type": "agent_message", "text": said}},
                                           {"type": "turn.completed"})),
                (agents.parse_opencode_json, (part, {"type": "step_finish", "sessionID": "s", "part": {"reason": "stop"}})),
                (agents.parse_mcode_json, ({"type": "exec.result", "status": "succeeded", "sessionId": "s", "output": said},))):
            with self.subTest(read=read.__name__):
                out = read("\r\n".join(json.dumps(x, ensure_ascii=False) for x in lines) + "\n", 0)
                self.assertEqual((out.ok, out.output, out.session_id), (True, said, "s"))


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

    def test_a_refusal_or_another_failure_after_the_last_try_is_not_an_outage(self):
        for why in ("unexpected status 404 Not Found: model gpt-nope does not exist", "unexpected status 403 Forbidden: policy"):
            self.assertIsNone(self.stop(*tries(1, 5, why), {"type": "turn.failed", "error": {"message": why}}), why)
        for why in ("The requested content was refused: invalid_prompt", "Codex ran out of room in the model's context window"):
            self.assertIsNone(self.stop(*tries(1, 5), {"type": "turn.failed", "error": {"message": why}}), why)

    def test_only_a_status_the_program_writes_makes_it_a_refusal(self):
        def stop(why):
            return self.stop(*tries(1, 5, why), {"type": "turn.failed", "error": {"message": why}})
        for why in ("unexpected status 503 Service Unavailable", "error sending request for url (https://chatgpt.com:443/x)",
                    "stream disconnected after 450 ms", "timed out, request id: 8f-404-a1",
                    "unexpected status 502 Bad Gateway: the origin answered with status 404"):
            self.assertEqual(stop(why), agents.Unavailable(), why)
        for why in ("exceeded retry limit, last status: 429 Too Many Requests, request id: 7", "HTTP error: 403 Forbidden",
                    "HTTP status client error (404 Not Found) for url (https://chatgpt.com/x)"):
            self.assertIsNone(stop(why), why)


class ClaudeWords(unittest.TestCase):
    """What stopped a call of Claude Code, by its own report of an error."""

    def test_an_outage_and_a_used_up_plan_are_waited_for_and_the_rest_is_a_failure(self):
        for said, stop in (("API Error: Unable to connect to API (ConnectionRefused)", agents.Unavailable()), ("API Error: Request timed out.", agents.Unavailable()),
                           ("API Error: Repeated 529 Overloaded errors", agents.Unavailable()), ("API Error: 500 Internal server error", agents.Unavailable()),
                           ("You've hit your weekly limit · resets 10pm (Asia/Shanghai)", agents.Quota()), ("API Error: 400 This organization has been disabled.", None),
                           ("Not logged in. Please run /login", agents.Login())):
            for is_error in (True, False):  # False: the agent wrote these words in its answer
                with self.subTest(said, is_error=is_error):
                    out = agents.claude_outcome(json.dumps({"type": "result", "is_error": is_error, "result": said, "session_id": SID}), int(is_error))
                    self.assertEqual((out.stop, bool(out.fix)), (stop if is_error else None, is_error and stop == agents.Unavailable()))

    def test_a_reply_that_was_cut_can_go_on_in_its_session(self):
        said = "API Error: Claude's response exceeded the 32000 output token maximum."  # Claude Code 2.1.337
        for is_error in (True, False):
            out = agents.claude_outcome(json.dumps({"type": "result", "is_error": is_error, "result": said, "session_id": SID}), int(is_error))
            self.assertEqual((out.cut, out.stop, bool(out.fix)), ("reply" if is_error else "", None, is_error))


DOWN = {"unserved": True}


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
        self.serve_until_idle({**works, "turns": [DOWN, *works["turns"]]})
        a, = self.home.attempts()
        self.assertEqual(a["status"], "succeeded", a["reason"])
        self.assertEqual([(e["cause"], e["count"]) for e in self.home.events("self_resumed")], [("model", 1)])

    def test_a_wait_does_not_use_up_the_second_try_of_its_step(self):
        works = implementer_ok()
        self.serve_until_idle({**works, "turns": [DOWN, {"error": True}, *works["turns"]]})
        a, = self.home.attempts()
        self.assertEqual(a["status"], "succeeded", a["reason"])


class Outage(GatesCase):
    """The service is down with a queue of approved Orders: dispatch pauses after `pause_after_failures` Runs."""

    def begin(self, implementers: dict, after: int) -> None:
        self.configure(implementers, after)
        self.approve(len(implementers))

    def configure(self, implementers: dict, after: int) -> None:
        self.home.setup(implementers, parallel=2)
        self.config(pause_after_failures=after, self_resume={"backoff_seconds": 0})
        self.codex()

    def codex(self) -> None:
        f = self.home.kernel / "config.json"
        cfg = json.loads(f.read_text())
        cfg["agent"]["slots"] = [CROSS[0]]
        f.write_text(json.dumps(cfg, ensure_ascii=False))

    def test_it_does_not_run_through_the_queue_and_ends_without_a_person(self):
        def back(n: int) -> dict:
            works = impl_writes({f"sia/f{n}.py": f"N = {n}\n"})
            return {**works, "turns": [*[DOWN] * (3 if n < 3 else 0), *works["turns"]]}
        self.begin({n: back(n) for n in range(1, 5)}, after=2)
        self.serve()
        self.assertEqual([a["status"] for a in self.home.attempts()], ["succeeded"] * 4)
        ev = [e["event"] for e in self.home.events() if e["event"] in (
            "attempt_started", "dispatch_paused", "dispatch_resumed", "dispatch_unpaused", "self_resume_gave_up")]
        self.assertEqual(ev[:4], ["attempt_started"] * 2 + ["dispatch_paused", "dispatch_resumed"], "closed by the outage, opened by the first success")
        self.assertNotIn("dispatch_unpaused", ev)
        self.assertNotIn("self_resume_gave_up", ev)

    def test_a_restart_before_one_of_them_is_done_leaves_nothing_for_a_person_either(self):
        """The service is back and both Runs are at work again when SIA is ended. What stopped them last is the restart then, and the pause
        still waits for one of them."""
        works = {n: impl_writes({f"sia/f{n}.py": f"N = {n}\n"}) for n in (1, 2, 3)}
        self.begin({n: {**works[n], "turns": [DOWN, {"hang": True}]} for n in works}, after=2)
        sia = self.home.background("serve")
        self.addCleanup(lambda: sia.poll() is None and sia.kill())
        self.home.wait_for(lambda: len(self.home.events("self_resumed")) == 2 and len(self.home.events("call_started")) == 4)
        sia.send_signal(signal.SIGTERM)
        sia.communicate(timeout=60)
        self.assertEqual([(a["status"], a.get("stop_kind")) for a in self.home.attempts()], [("stopped", "service")] * 2)
        self.configure(works, after=2)
        self.serve()
        self.assertEqual([a["status"] for a in self.home.attempts()], ["succeeded"] * 3)
        self.assertEqual(self.home.events("dispatch_unpaused"), [])


class GoneModel(GatesCase):
    """A Run on Cursor's seat is paused because its model is gone, and more Orders wait: a fake works on the other seat."""

    def write(self, **sections) -> None:
        f = self.home.kernel / "config.json"
        f.write_text(json.dumps({**json.loads(f.read_text()), **sections}, ensure_ascii=False))

    def test_other_seats_go_on_and_the_run_carries_on_by_itself_once_the_setup_changes(self):
        self.home.setup({n: impl_writes({f"sia/f{n}.py": f"N = {n}\n"}) for n in (1, 2)}, parallel=2)
        key, program = self.home.kernel / "model.key", self.home.path / "cursor-agent"
        key.write_text(KEY + "\n")
        key.chmod(0o600)
        program.write_bytes(b"\xcf\xfa\xed\xfe" + b"\0" * 60)  # no program: a call that starts it fails at once
        program.chmod(0o755)
        cursor = {"base_url": "https://127.0.0.1:1/v1", "key_file": str(key), "model": MODEL,
                  "limits": {"per_call": 10**6, "per_run": 10**6, "per_day": 10**6}}
        behaviors = json.loads((self.home.kernel / "config.json").read_text())["agent"]["behaviors"]
        self.write(cursor=cursor, network={"proxy": None}, tools={"cursor": str(program)}, agent={"behaviors": behaviors, "slots": [
            {"implementer": "cursor", "reviewer": "cursor"}, {"implementer": "fake", "reviewer": "fake"}]})
        k = supervisor.Kernel(self.home.path)
        a = {**k.runs.create("an Order"), "programs": {"implementer": "cursor", "reviewer": "cursor"},
             "self_resumed": [{"at": time.time(), "cause": "model_gone"}]}  # it asked for that model again a moment ago
        k.runs.end_segment(a, runs.Paused.for_gone_model("its model is gone", {
            "program": "cursor", "role": "implementer", "model": MODEL, "base_url": cursor["base_url"], "fix": "Change cursor.model"}))
        self.approve(2)
        self.serve(expect=3)
        self.assertEqual([(x["status"], x["programs"]["implementer"]) for x in self.home.attempts()],
                         [("stopped", "cursor"), ("succeeded", "fake"), ("succeeded", "fake")])
        self.assertEqual([(e["program"], e["gate"]) for e in self.home.events("dispatch_paused")], [("cursor", "failures")])
        self.assertEqual(self.home.events("self_resumed"), [])
        held, = json.loads(self.home.sia("status", "--json").stdout)["held_programs"]
        self.assertEqual((held["kind"], held["settled_by"]), ("failures", None), "`sia unpause` brings no model back")
        self.assertRegex(self.home.sia("status").stdout, r"edit config\.json +SIA paused new work for Cursor")
        self.write(cursor={**cursor, "model": "another"})
        self.home.sia("serve", "--until-idle", timeout=300)
        first, *_ = self.home.events("self_resumed")  # and then its supervisor finds no workspace: this Run was made by hand
        self.assertEqual((first["cause"], first["count"]), ("model_gone", 2))
        self.assertEqual([e["program"] for e in self.home.events("dispatch_resumed")], ["cursor"])


if __name__ == "__main__":
    unittest.main()
