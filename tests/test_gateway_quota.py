"""The model gateway's own quota refusal (#715, ADR-0035).

Upstream answers HTTP 429 three times with no success between, over at least ten seconds: the OpenCode call ends
and the Run pauses as a plan pause until the reset time the refusal gives, clamped to a minute .. a day, or ten
minutes when it gives none. Each case asserts the exact pause. No network and no login: the gateway's upstream call is
patched, the sandboxed OpenCode is a fake in this process, and the gateway's clock is a fake one.
"""

import json
import tempfile
import time
import types
import unittest
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from email.utils import formatdate
from pathlib import Path
from unittest import mock

from kernel import agents, calls, gates, launcher, runs, sandbox_run, step, supervisor
from tests.test_gateway import ASK, KEY, Case

NOW = float(int(time.time()))  # the moment the third 429 arrives (the dispatch gate compares with the real clock)
MINUTE, HOUR, DAY = 60, 3600, 86400
FALLBACK = 600  # nothing in the refusal names a time
SECRET = "acct-7781-holder-secret"
SID = "ses_4f2a9c01dffeJq1xZbTnVwKpLm"


def at(seconds: float, zone: timezone = timezone.utc) -> datetime:
    return datetime.fromtimestamp(NOW + seconds, zone)


EIGHT = timezone(timedelta(hours=8))
# (headers of the 429, its body, the pause in seconds)
CASES = (
    ({"Retry-After": "300"}, b"", 300),
    ({"Retry-After": "2"}, b"", MINUTE),
    ({"Retry-After": "300000"}, b"", DAY),
    ({"Retry-After": "172800"}, b"", DAY),
    ({"Retry-After": "691200"}, b"", DAY),
    ({"Retry-After": "0"}, b"", MINUTE),
    ({"Retry-After": "-5"}, b"", FALLBACK),
    ({"Retry-After": "soon"}, b"", FALLBACK),
    ({"Retry-After": "1.5"}, b"", MINUTE),
    ({"Retry-After": formatdate(NOW + 900, usegmt=True)}, b"", 900),
    ({"Retry-After": formatdate(NOW - 900, usegmt=True)}, b"", FALLBACK),
    ({"retry-after-ms": "300000"}, b"", 300),
    ({}, {"retry_after_ms": 300000}, 300),
    ({}, {"error": {"retryAfterMs": 60000}}, MINUTE),
    ({}, {"error": {"type": "usage_limit", "retry_after": 2400}}, 2400),
    ({}, {"resets_at": int(NOW) + 2 * HOUR}, 2 * HOUR),
    ({}, {"resets_at": (int(NOW) + 2 * HOUR) * 1000}, 2 * HOUR),
    ({}, {"resets_at": str((int(NOW) + 2 * HOUR) * 1000)}, 2 * HOUR),
    ({}, {"resets_at": at(2 * HOUR).strftime("%Y-%m-%dT%H:%M:%SZ")}, 2 * HOUR),
    ({}, {"resets_at": at(2 * HOUR, EIGHT).isoformat()}, 2 * HOUR),
    ({}, {"resets_at": at(2 * HOUR, EIGHT).strftime("%Y-%m-%dT%H:%M:%S%z")}, 2 * HOUR),
    ({}, {"resets_at": at(2 * HOUR).strftime("%Y-%m-%dT%H:%M:%S")}, FALLBACK),
    ({}, {"resets_at": int(NOW) + 6 * DAY}, DAY),
    ({"Retry-After": "60"}, {"resets_at": int(NOW) + 6 * DAY}, MINUTE),
    ({}, {"resets_at": int(NOW) - MINUTE}, FALLBACK),
    ({}, b"<html><body>Too Many Requests</body></html>", FALLBACK),
    ({}, b"", FALLBACK),
    ({}, '{"retry_after": 300}'.encode("utf-16"), FALLBACK),
    ({}, {"error": {"message": "quota used up", "retry_count": 3}}, FALLBACK),
    # precedence: Retry-After, then retry-after-ms, then the body. 0 and non-integers read as now (the minute);
    # negative values, words and past dates are no header
    ({"Retry-After": "300"}, {"retry_after": 2400}, 300),
    ({"Retry-After": "300", "retry-after-ms": "60000"}, {}, 300),
    ({"retry-after-ms": "300000"}, {"resets_at": int(NOW) + 2 * HOUR}, 300),
    ({"Retry-After": "soon"}, {"retry_after": 2400}, 2400),
    ({"Retry-After": "0"}, {"retry_after": 2400}, MINUTE),
    ({"Retry-After": "-5"}, {"retry_after": 2400}, 2400),
    # free text is never read, however clear it looks
    ({}, {"error": {"message": f"Quota used up. Resets at {at(2 * HOUR):%Y-%m-%dT%H:%M:%SZ}."}}, FALLBACK),
    ({}, f"quota used up, retry_after: 2400, resets at {at(2 * HOUR):%Y-%m-%dT%H:%M:%SZ}".encode(), FALLBACK),
    # several named fields: the earliest future one
    ({}, {"error": {"retry_after": 2400, "details": [{"resets_at": int(NOW) + 2 * HOUR}]}}, 2400),
)


def body_of(body) -> bytes:
    return body if isinstance(body, bytes) else json.dumps(body).encode()


class Clock:
    """The time the gateway sees (kernel.agents.time): wall and monotonic clock move together, only when told."""

    def __init__(self) -> None:
        self.at = NOW

    def time(self) -> float:
        return self.at

    def monotonic(self) -> float:
        return self.at

    def strftime(self, *args) -> str:
        return time.strftime(*args)


class Refusals(Case):
    def setUp(self):
        super().setUp()
        self.clock = Clock()
        patcher = mock.patch.object(agents, "time", self.clock)
        patcher.start()
        self.addCleanup(patcher.stop)

    def answer(self, gw, status, body=b"", every=5, **headers):
        self.ask(gw, self.upstream(body_of(body), status=status, **headers))
        self.clock.at += every

    def pause(self, headers, body):
        """Three 429s five seconds apart, the third at NOW: how long the Run is to wait, measured from then."""
        gw = self.gateway()
        self.clock.at = NOW - 10
        for _ in range(3):
            self.answer(gw, 429, body, **headers)
        self.assertTrue(gw.cut(), "three 429s over ten seconds end the call at once")
        return gw.refused_until - NOW


class Wait(Refusals):
    def test_every_measured_case(self):
        for headers, body, want in CASES:
            with self.subTest(headers=headers, body=body):
                self.assertEqual(self.pause(headers, body), want)

    def test_hostile_answers_return_quickly_and_stay_within_a_minute_and_a_day(self):
        pad = b"x" * 1_000_000
        for headers, body, want in (
                ({}, b'{"retry_after": 300, "pad": "' + pad + b'"}', FALLBACK),
                ({}, b"[" * 30_000 + b"]" * 30_000, FALLBACK),
                ({}, b'{"a":' * 5_000 + b'{"retry_after": 300}' + b"}" * 5_000, None),
                ({}, b'{"retry_after": ' + b"9" * 5_000 + b"}", FALLBACK),
                ({}, b'{"retry_after": 1e308}', DAY),
                ({}, b'{"retry_after": 1e999}', DAY),
                ({}, b'{"retry_after": NaN}', FALLBACK),
                ({}, b'{"resets_at": -1e308}', FALLBACK),
                ({}, b'{"retry_after": "' + b"9" * 50_000 + b'"}', DAY),
                ({}, b'{"retry_after": 2400.5}', 2400.5),
                ({}, b'{"retry_after": true}', FALLBACK),
                ({}, json.dumps([{"retry_after": x} for x in range(-2000, 1)]).encode(), FALLBACK),
                ({"Retry-After": "9" * 5_000}, b"", DAY),
                ({"Retry-After": "x" * 60_000}, b"", FALLBACK),
                ({"retry-after-ms": "1e999"}, b"", FALLBACK)):
            with self.subTest(headers={k: v[:20] for k, v in headers.items()}, body=body[:40]):
                started = time.perf_counter()
                pause = self.pause(headers, body)
                self.assertLess(time.perf_counter() - started, 1.0)
                if want is None:  # deep nesting: found or not, it stays within the clamp
                    self.assertTrue(MINUTE <= pause <= DAY, pause)
                else:
                    self.assertEqual(pause, want)


class Trigger(Refusals):
    def test_three_in_a_row_over_ten_seconds_and_no_sooner(self):
        gw = self.gateway()
        for _ in range(5):
            self.answer(gw, 429, every=2)
            self.assertIsNone(gw.refused_until, "a burst under ten seconds is rate limiting, not a used-up quota")
            self.assertFalse(gw.cut())
        self.answer(gw, 429, every=2)
        self.assertEqual((gw.refused, gw.refused_until), (6, NOW + 10 + FALLBACK))
        self.assertTrue(gw.cut())

    def test_a_success_starts_the_count_again(self):
        gw = self.gateway()
        for status in (429, 429, 200, 429, 429):
            self.answer(gw, status)
        self.assertIsNone(gw.refused_until)
        self.answer(gw, 429)
        self.assertEqual(gw.refused_until, NOW + 25 + FALLBACK)

    def test_other_failures_neither_count_nor_start_it_again(self):
        gw = self.gateway()
        for status in (429, 500, 429, 400):
            self.answer(gw, status)
        self.assertIsNone(gw.refused_until)
        self.answer(gw, 429)
        self.assertEqual(gw.refused_until, NOW + 20 + FALLBACK)

    def test_body_text_alone_never_pauses(self):
        gw = self.gateway()
        words = {"error": {"type": "insufficient_quota", "message": "quota exhausted, usage limit reached"},
                 "retry_after": 300}
        for status in (200, 403, 500, 503) * 3:
            self.answer(gw, status, words, **{"Retry-After": "300"})
        self.assertEqual((gw.refused, gw.refused_until, gw.cut()), (0, None, False))

    def test_no_credit_ends_the_call_at_once_and_only_of_the_model_it_asks_for(self):
        for model, ends in (("another", False), ("m", True)):
            for status, code in ((402, None), (403, "insufficient_user_quota"), (429, "insufficient_quota")):
                with self.subTest(model, status=status):
                    gw = self.gateway()
                    gw.model = "m"
                    self.ask(gw, self.upstream(body_of({"error": {"code": code}}), status=status), body=json.dumps({"model": model}).encode())
                    self.assertEqual((gw.cut(), gw.ended_by()), (ends, agents.Quota(NOW + FALLBACK) if ends else None))

    def test_a_refusal_after_the_token_cap_leaves_the_cap_as_the_reason(self):
        gw = self.gateway(per_call=100)
        late = [gw.handle("POST", "/responses", ASK, self.upstream(b"{}", status=429)) for _ in range(3)]
        self.ask(gw, self.json_usage())
        self.assertEqual(self.ask(gw, self.json_usage())[0].status, 429)
        self.assertEqual(gw.hit, "per_call")
        for r in late:  # sent before the cap was reached, answered after
            b"".join(r.chunks)
            r.done()
            self.clock.at += 5
        self.assertIsNotNone(gw.refused_until)
        self.assertIn("the per call limit", gw.hit_text)
        self.assertNotIn("429", gw.hit_text)

    def test_the_gateways_own_token_cap_is_not_an_upstream_refusal(self):
        gw = self.gateway(per_call=10)
        for _ in range(6):
            self.ask(gw, self.json_usage())
            self.clock.at += 5
        self.assertEqual((gw.hit, gw.refused, gw.refused_until), ("per_call", 0, None))


class OneCall(unittest.TestCase):
    """The Kernel side: calls.call_agent runs a fake OpenCode in place of the sandboxed process
    (sandbox_run._sandboxed); it asks through the real gateway, whose upstream call is patched. Then
    step.ending_after_call says how the segment ends."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.d = Path(tmp.name).resolve()
        key = self.d / "key"
        key.write_text(KEY + "\n")
        key.chmod(0o600)
        home = self.d / "home"
        (home / "kernel").mkdir(parents=True)
        opencode = {"binary": "/b", "provider": "gw", "model": "m", "base_url": "https://gateway.invalid/v1",
                    "key_file": str(key), "limits": {"per_call": 10**6, "per_run": 10**6, "per_day": 10**6}}
        (home / "kernel" / "config.json").write_text(json.dumps({"opencode": opencode}))
        self.k = supervisor.Kernel(home)
        self.adapter = agents.OpenCodeAdapter(agents.opencode_settings(opencode))
        self.a = {"id": "a-0001", "programs": {"implementer": "opencode", "reviewer": "opencode"},
                  "spent_usd": "0", "calls": [], "history": [], "workspace": str(self.d / "ws")}
        inst = launcher.Instance("implementer", self.d / "ws", self.d / "state", "opencode")
        self.cfg = types.SimpleNamespace(call_timeout_seconds=2400, limits=types.SimpleNamespace(per_attempt_seconds=HOUR))
        self.clock, self.sent, self.heard, self.gateways = Clock(), [], [], []
        self.replies = [(429, {}, b"")]
        for patcher in (mock.patch.object(agents, "time", self.clock),
                        mock.patch.object(agents.Gateway, "start", lambda gw, path: self.gateways.append(gw)),
                        mock.patch.object(agents.Gateway, "upstream", self.upstream),
                        mock.patch.object(calls, "new_instance", lambda *args, **kw: inst),
                        mock.patch.object(sandbox_run, "_sandboxed", self.opencode)):
            patcher.start()
            self.addCleanup(patcher.stop)

    def upstream(self, path, headers, body):
        """The model gateway: answers each request with the next reply, the last one over and over."""
        self.sent.append(headers)
        status, more, said = self.replies.pop(0) if len(self.replies) > 1 else self.replies[0]
        return status, {"Content-Type": "application/json", **more}, iter([body_of(said)])

    def opencode(self, k, a, inst, launch, stdin, timeout, time_left, label, keep=None):
        """Like OpenCode against a refusing gateway: asks again five seconds after each answer, prints nothing,
        until the Kernel ends it. Between answers it checks what sandbox_run._sandboxed checks, in its order:
        the stop switch, the time left (with the gateway's cut), the per-call timeout."""
        deadline, gw = self.clock.at + timeout, self.gateways[-1]
        for _ in range(50):
            if k.stop_requested():
                return "stopped", "", -15
            if time_left() <= 0:
                return "time_limit", "", -15
            if self.clock.at >= deadline:
                return "timeout", "", -9
            r = gw.handle("POST", "/responses", ASK, gw.upstream)
            self.heard.append(b"".join(r.chunks))
            r.done()
            if r.status == 200:
                return "finished", json.dumps({"type": "step_finish", "sessionID": SID, "part": {"reason": "stop"}}), 0
            if r.status == 400:
                return "finished", json.dumps({"type": "error", "sessionID": SID, "error": {"name": "APIError", "data": {"message": "no"}}}), 1
            self.clock.at += 5
        return "timeout", "", -9

    def call(self, time_left=lambda: 100.0):
        """One implementer call starting at NOW - 10, so a third 429 arrives at NOW; and how the segment ends."""
        self.clock.at = NOW - 10
        kind, result, _, _ = calls.call_agent(
            self.k, self.a, self.adapter, "implementer", "do it", Decimal("1"), self.cfg, time_left)
        end = step.ending_after_call(self.k, self.a, self.cfg, "implementer", "opencode", kind, result,
                                     lambda: Decimal("1"))
        return kind, result, end

    def events(self, kind):
        lines = self.k.record.events_file.read_text().splitlines() if self.k.record.events_file.exists() else []
        return [e for e in map(json.loads, lines) if e["event"] == kind]

    def test_a_used_up_quota_pauses_the_run_until_the_reset_time(self):
        self.replies = [(429, {"Retry-After": "300"}, {"error": {"message": "quota used up"}})]
        kind, result, end = self.call()
        self.assertEqual((kind, len(self.sent)), ("quota", 3))
        self.assertIsInstance(end, runs.Paused)
        self.assertEqual((end.status, end.stop_kind), ("stopped", "plan"))
        self.assertEqual(end.plan_wait, {"program": "opencode", "until": NOW + 300})
        self.assertIn("HTTP 429", end.reason)
        self.assertEqual(gates.exhausted_until(self.k), {"opencode": NOW + 300})
        (refused,) = self.events("gateway_refused")
        self.assertEqual({k: v for k, v in refused.items() if k not in ("time", "event", "attempt")},
                         {"http_status": 429, "count": 3, "until": NOW + 300})

    def test_a_service_that_sia_cannot_ask_itself_is_not_asked_for_one_word(self):
        """SIA's own questions go to /chat/completions, and this one may speak the Responses interface alone."""
        self.replies = [(400, {}, {"error": {"message": "this model has no tools"}})]
        _, _, end = self.call()
        self.assertEqual((end.status, len(self.sent)), ("failed", 1), end)

    def test_a_credit_that_does_not_cover_a_request_pauses_the_run_at_the_first_answer(self):
        for status, headers, code, wait in ((402, {}, None, FALLBACK), (402, {"Retry-After": "90"}, None, 90), (403, {}, "insufficient_user_quota", FALLBACK),
                                            (429, {}, "insufficient_quota", FALLBACK)):
            with self.subTest(status, headers=headers):
                self.sent.clear()
                self.replies = [(status, headers, {"error": {"message": "Insufficient Balance", "code": code}})]
                kind, _, end = self.call()
                self.assertEqual((kind, len(self.sent), end.stop_kind), ("quota", 1, "plan"))
                self.assertEqual(end.plan_wait, {"program": "opencode", "until": NOW - 10 + wait})
                self.assertIn(f"The model service answered HTTP {status}: the credit there does not cover this request", end.reason)

    def last_step(self, reason: str):
        """How a call ends whose last step ended for this reason, and whose last request, perhaps the agent's own, got
        a 503."""
        def steps_out(k, a, inst, launch, stdin, timeout, time_left, label, keep=None):
            for _ in range(2):
                r = self.gateways[-1].handle("POST", "/responses", ASK, self.gateways[-1].upstream)
                b"".join(r.chunks)
                r.done()
            return "finished", json.dumps({"type": "step_finish", "sessionID": SID, "part": {"reason": reason}}), 0
        self.replies = [(200, {}, b"{}"), (503, {}, b"{}")]
        with mock.patch.object(sandbox_run, "_sandboxed", steps_out):
            return self.call()[2]

    def test_a_last_step_the_model_itself_ended_is_no_outage(self):
        end = self.last_step("length")
        self.assertIsInstance(end, runs.Finished, end)
        self.assertIn("ended with length", end.reason)

    def test_a_last_step_that_may_have_been_cut_off_is_an_outage(self):
        for reason in ("error", "unknown", "tool-calls"):
            with self.subTest(reason):
                end = self.last_step(reason)
                self.assertIsInstance(end, runs.Paused, end)
                self.assertEqual(end.stop_kind, "model")

    def test_a_model_the_endpoint_does_not_have_ends_the_call_after_one_repeat(self):
        self.a["number"] = 1
        self.replies = [(503, {}, {"error": {"code": "model_not_found", "message": "No available channel"}})]
        _, _, end = self.call()
        self.assertEqual((len(self.sent), end.status, end.stop_kind), (2, "stopped", "model_gone"))
        for words in ("The model m of OpenCode", "HTTP 503", "opencode.model", "opencode.base_url"):
            self.assertIn(words, end.reason)
        self.assertEqual(gates.exhausted_until(self.k), {})

    def test_without_a_reset_time_it_waits_ten_minutes(self):
        self.replies = [(429, {}, {"error": {"message": "quota used up"}})]
        kind, _, end = self.call()
        self.assertEqual((kind, end.plan_wait), ("quota", {"program": "opencode", "until": NOW + FALLBACK}))

    def test_a_429_now_and_then_is_only_written_down(self):
        self.replies = [(429, {"Retry-After": "300"}, b""), (429, {}, b""), (200, {}, {"usage": {"input_tokens": 5}})]
        kind, result, end = self.call()
        self.assertEqual((kind, end, result.quota), ("ok", None, None))
        (refused,) = self.events("gateway_refused")
        self.assertEqual((refused["count"], refused["until"]), (2, None))
        self.assertEqual(gates.exhausted_until(self.k), {})

    def test_a_message_that_said_nothing_is_written_down(self):
        self.replies = [(200, {}, {"usage": {"input_tokens": 5}})]
        self.call()
        self.assertEqual(self.events("empty_message_left_out"), [])
        with mock.patch(f"{__name__}.ASK", b'{"messages": [{"role": "assistant", "content": ""}, {"role": "user", "content": "go on"}]}'):
            self.assertEqual(self.call()[0], "ok")
        (left,) = self.events("empty_message_left_out")
        self.assertEqual((left["attempt"], left["role"], left["program"]), ("a-0001", "implementer", "opencode"))

    def test_the_answers_secrets_reach_no_record(self):
        said = {"error": {"message": f"quota used up for {SECRET}, you sent Bearer {KEY}", "account": SECRET}}
        self.replies = [(429, {"Retry-After": "300", "X-Account": SECRET, "X-Echo": f"Bearer {KEY}"}, said)]
        kind, result, end = self.call()
        self.assertEqual((kind, end.plan_wait["until"]), ("quota", NOW + 300))
        self.assertTrue(all(h["Authorization"] == f"Bearer {KEY}" for h in self.sent), "the key went upstream")
        self.assertIn(SECRET.encode(), self.heard[0], "OpenCode itself is told what the gateway said")
        step.record_call(self.k, self.a, {"role": "implementer", "prompt": "do it"}, Decimal("1"), kind, result, 1.0,
                         self.d / "state")
        self.k.runs.save({**self.a, "reason": end.reason})
        written = [p for p in self.k.home.rglob("*") if p.is_file()]
        self.assertTrue(self.events("call_finished"))
        self.assertTrue(any(p.name == "events.jsonl" for p in written))
        self.assertTrue(any(p.name == "programs.json" for p in written))
        for secret in (SECRET, KEY):
            for p in written:
                self.assertNotIn(secret.encode(), p.read_bytes(), p)
            self.assertNotIn(secret, result.output + end.reason)

    def test_a_time_limit_that_comes_with_the_429s_stays_the_time_limit(self):
        self.replies = [(429, {"Retry-After": "300"}, b"")]
        kind, _, end = self.call(time_left=lambda: 0.0 if self.clock.at > NOW else 100.0)
        self.assertEqual(len(self.sent), 3, "the third 429 arrived as the Run's time ran out")
        self.assertEqual(kind, "time_limit")
        self.assertEqual((end.status, end.stop_kind), ("limit_reached", ""))
        self.assertIn("time limit", end.reason)
        self.assertEqual(gates.exhausted_until(self.k), {})


    def test_a_stop_that_comes_with_the_429s_stays_a_stop(self):
        self.replies = [(429, {"Retry-After": "300"}, b"")]
        self.k.stop_requested = lambda: self.clock.at > NOW
        kind, _, end = self.call()
        self.assertEqual((len(self.sent), kind), (3, "stopped"))
        self.assertEqual((end.status, end.stop_kind, end.plan_wait), ("stopped", "", None))
        self.assertEqual(gates.exhausted_until(self.k), {})

    def test_the_refusal_comes_before_the_per_call_timeout(self):
        self.replies = [(429, {"Retry-After": "300"}, b"")]
        self.cfg.call_timeout_seconds = 15  # runs out as the refusal is read: started at NOW - 10
        kind, _, end = self.call()
        self.assertEqual((len(self.sent), kind), (3, "quota"))
        self.assertEqual(end.plan_wait, {"program": "opencode", "until": NOW + 300})


if __name__ == "__main__":
    unittest.main()
