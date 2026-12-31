"""Google's Gemini service behind the model gateway (ADR-0053): what the gateway passes on, what it reads in the answers, and the
way there. The first cases are without a network. ByTheProxy goes over real connections, all on this machine, to a made-up
service and a made-up proxy.
"""

import dataclasses
import json
import os
import socket
import ssl
import tempfile
import threading
import unittest
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

from kernel import agents, gemini, launcher
from tests import model_service
from tests.test_gateway import KEY, Case
from tests.test_gateway_quota import NOW, Clock

MODEL = "gemini-4-hydrogen"
STREAM = f"/v1beta/models/{MODEL}:streamGenerateContent?alt=sse"
ASK = b'{"contents":[{"role":"user","parts":[{"text":"hi"}]}]}'
LIMITS = {"per_call": 10**6, "per_run": 10**6, "per_day": 10**6}


def error(code: int, status: str, *details: dict, message: str = "no") -> bytes:
    return json.dumps({"error": {"code": code, "message": message, "status": status, "details": list(details)}}).encode()


def quota(name: str, delay: str = "36s") -> bytes:
    """HTTP 429 as Google words it: which quota is used up, and how long to wait."""
    return error(429, "RESOURCE_EXHAUSTED", {"@type": "type.googleapis.com/google.rpc.QuotaFailure", "violations": [
        {"quotaMetric": "requests", "quotaId": name, "quotaDimensions": {"model": MODEL}, "quotaValue": "20"}]},
        {"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": delay})


NO_KEY = error(400, "INVALID_ARGUMENT", {"@type": "type.googleapis.com/google.rpc.ErrorInfo", "reason": "API_KEY_INVALID"},
               message="API key not valid. Please pass a valid API key.")


class Gemini(Case):
    def gateway(self, run="a-1", address="https://gemini.invalid", **limits):
        return agents.Gateway(agents.Antigravity(address, self.key, {**LIMITS, **limits}, MODEL), self.d / "kernel", run,
                              "implementer", MODEL)

    def ask(self, gw, send, method="POST", target=STREAM, body=ASK):
        return super().ask(gw, send, method, target, body)


class Requests(Gemini):
    def test_the_three_that_its_program_sends_are_passed_on_as_they_came_with_the_real_key(self):
        targets = STREAM, f"/v1beta/models/{MODEL}:generateContent", "/v1beta/models/gemini-3.1-flash-lite:countTokens"
        for target in targets:
            self.assertEqual(self.ask(self.gateway(), self.upstream(b"{}"), target=target)[0].status, 200, target)
        self.assertEqual([(path, body) for path, _, body in self.sent], [(x, ASK) for x in targets])
        for _, headers, _ in self.sent:
            self.assertEqual((headers["x-goog-api-key"], "Authorization" in headers), (KEY, False))

    def test_everything_else_is_refused_in_googles_own_form_and_not_sent(self):
        gw = self.gateway()
        for method, target in (("GET", STREAM), ("POST", "/v1beta/models"), ("POST", STREAM + "&key=x"), ("POST", "/chat/completions"),
                               ("POST", STREAM.removesuffix("?alt=sse")),  # one list as a whole, whose tokens nobody would count
                               ("POST", f"/v1beta/models/{MODEL}:embedContent"), ("POST", f"/v1/models/{MODEL}:generateContent"),
                               ("POST", "/v1beta/files"), ("POST", "/v1beta/models/../files:generateContent"),
                               ("POST", "/v1beta/models/mod\u00e8le:generateContent"), ("POST", f"https://e.invalid{STREAM}")):
            r, out = self.ask(gw, self.upstream(b"{}"), method, target)
            self.assertEqual(r.status, 403, (method, target))
            self.assertEqual(json.loads(out)["error"], {"code": 403, "message": gemini.Gemini.only, "status": "PERMISSION_DENIED"})
        self.assertEqual(self.sent, [])

    def test_a_cap_is_said_in_googles_form_too(self):
        gw = self.gateway(per_call=1)
        self.ask(gw, self.upstream(b"{}"))
        r, out = self.ask(gw, self.upstream(b"{}"))
        self.assertEqual((r.status, json.loads(out)["error"]["status"]), (429, "RESOURCE_EXHAUSTED"))
        self.assertIn("Antigravity used", json.loads(out)["error"]["message"])


def item(text="", thought=False, finish=None, **usage) -> dict:
    part = {"text": text, **({"thought": True} if thought else {})}
    return {"candidates": [{"content": {"role": "model", "parts": [part]}, "index": 0, **({"finishReason": finish} if finish else {})}],
            **({"usageMetadata": usage} if usage else {}), "modelVersion": MODEL}


class Counting(Gemini):
    TALK = [item("I look", thought=True, promptTokenCount=1000, thoughtsTokenCount=9, totalTokenCount=1009),
            item("Done.", promptTokenCount=1000, cachedContentTokenCount=800, candidatesTokenCount=30, thoughtsTokenCount=50,
                 toolUsePromptTokenCount=20, totalTokenCount=1100, finish="STOP")]

    def test_a_stream_in_any_pieces_counts_its_last_word_once(self):
        text = "".join(f"data: {json.dumps(x)}\r\n\r\n" for x in self.TALK).encode()
        for size in (1, 7, 10_000):
            gw = self.gateway()
            _, out = self.ask(gw, self.upstream(*(text[i:i + size] for i in range(0, len(text), size)), kind="text/event-stream"))
            self.assertEqual(out, text)
            self.assertEqual(gw.tokens, {"input": 220, "cache_read": 800, "cache_write": 0, "output": 80, "reasoning": 50})
        self.assertEqual(agents.spent(gw.tokens), 1100, "all of it, once")

    def test_an_answer_in_one_piece_and_a_mere_count(self):
        gw = self.gateway()
        self.ask(gw, self.upstream(json.dumps(self.TALK[1]).encode()), target=f"/v1beta/models/{MODEL}:generateContent")
        self.assertEqual(agents.spent(gw.tokens), 1100)
        self.ask(gw, self.upstream(b'{"totalTokens": 5000, "promptTokensDetails": []}'), target=f"/v1beta/models/{MODEL}:countTokens")
        self.assertEqual(agents.spent(gw.tokens), 1100, "Google counts for nothing, and no model works at it")

    def test_an_answer_that_nobody_counted_goes_by_its_size(self):
        for odd in ({}, {"usageMetadata": None}, {"usageMetadata": {"promptTokenCount": "9"}}, {"usageMetadata": {"promptTokenCount": True}}, [], 3):
            gw = self.gateway()
            self.ask(gw, self.upstream(json.dumps(odd).encode()), body=b"y" * 300)
            self.assertGreaterEqual(agents.spent(gw.tokens), 100, odd)

    def test_what_the_model_writes_is_known_while_it_writes(self):
        wire = gemini.Gemini()
        call = {"candidates": [{"content": {"parts": [{"functionCall": {"name": "run", "args": {"command": "ls", "more": ["ab", 3]}},
                                                      "thoughtSignature": "x" * 900}]}}]}
        for data, size in ((item("four"), 4), (item("I look", thought=True), 6), (call, 4), ({}, 0), ([], 0), ({"candidates": [3]}, 0),
                           ({"candidates": [{"content": {"parts": [{"functionCall": 3}, "odd", {"text": None}]}}]}, 0)):
            self.assertEqual(wire.written(data), size, data)


class Refusals(Gemini):
    """What Google says no with, and what SIA makes of it: a login problem, a wait, or a model that is not there."""

    def setUp(self):
        super().setUp()
        self.clock = Clock()
        patcher = mock.patch.object(agents, "time", self.clock)
        patcher.start()
        self.addCleanup(patcher.stop)

    def answers(self, status, body, times=1, target=STREAM, every=5):
        gw = self.gateway()
        for _ in range(times):
            self.ask(gw, self.upstream(body, status=status), target=target)
            self.clock.at += every
        return gw

    def test_a_key_that_is_none_is_a_login_problem_though_google_says_400(self):
        for status, body in ((400, NO_KEY), (401, b""), (403, error(403, "PERMISSION_DENIED")), (400, b"[" + NO_KEY + b"]")):
            gw = self.answers(status, body)
            self.assertEqual((gw.ended_by(), gw.hit_text), (agents.Login(), f"The model service refused the key (HTTP {status})"))
            self.assertEqual(self.ask(gw, self.upstream(b"{}"))[0].status, 429, "nothing more goes there")
        self.assertIsNone(self.answers(400, error(400, "INVALID_ARGUMENT")).ended_by(), "a request that is wrong in another way")
        other = STREAM.replace(MODEL, "gemini-3.1-flash-lite")
        self.assertIsNone(self.answers(403, error(403, "PERMISSION_DENIED"), target=other).ended_by(), "it may not use that model")

    def test_the_days_quota_ends_the_call_at_once_and_waits_for_googles_next_day(self):
        name = "GenerateRequestsPerDayPerProjectPerModel-FreeTier"
        gw = self.answers(429, quota(name))
        until = datetime.fromtimestamp(gw.refused_until, timezone.utc)
        self.assertTrue(gw.cut())
        self.assertEqual((until.hour, until.minute, 0 < gw.refused_until - NOW <= 86400), (8, 10, True))
        self.assertEqual((type(gw.ended_by()), gw.hit_text), (agents.Quota, "The model service answered HTTP 429: its quota for the day is used up"))

    def test_the_quota_of_another_model_is_not_this_ones(self):
        for name in ("GenerateRequestsPerDayPerProjectPerModel-FreeTier", "GenerateRequestsPerMinutePerProjectPerModel-FreeTier"):
            gw = self.answers(429, quota(name), times=4, target=STREAM.replace(MODEL, "gemini-3.1-flash-lite"))
            self.assertEqual((gw.refused, gw.cut(), gw.ended_by()), (0, False, None), name)

    def test_credit_that_is_used_up_waits_for_somebody_to_add_some(self):
        gw = self.answers(402, error(402, "FAILED_PRECONDITION", message="Your Prepay credit balance is depleted."), every=0)
        self.assertEqual((gw.cut(), gw.ended_by()), (True, agents.Quota(NOW + 600)))
        self.assertIn("HTTP 402: no credit is left for this key", gw.hit_text)

    def test_a_call_that_the_program_gave_up_after_a_refusal_waits_too(self):
        failed = agents.CallOutcome(False, None, "Antigravity said: over the monthly limit", "a-session", fix="Read its output.")
        spent = error(429, "RESOURCE_EXHAUSTED", message="over the monthly limit")
        gw = self.answers(429, spent, every=0)
        self.assertEqual((gw.cut(), gw.ended_by()), (False, None), "one refusal alone ends nothing")
        self.assertEqual(gw.turned_away(failed), dataclasses.replace(failed, stop=agents.Quota(NOW + 600), fix=""))
        self.ask(gw, self.upstream(b"{}"))
        self.assertEqual(gw.turned_away(failed), failed, "the service answered since")
        cursor = agents.Gateway(agents.Cursor("https://gw.invalid", self.key, LIMITS, "m"), self.d / "kernel", "a-1", "implementer", "m")
        waits = dataclasses.replace(failed, stop=agents.Quota(NOW + 600), fix="")
        for model, status, then, why in (("another", 429, failed, "the agent chose that one"), ("m", 429, waits, ""), ("m", 400, failed, "it gave up at another refusal")):
            self.ask(cursor, self.upstream(b"{}", status=status), target="/chat/completions", body=json.dumps({"model": model}).encode())
            self.assertEqual(cursor.turned_away(failed), then, why)

    def test_a_minutes_quota_waits_as_long_as_google_says_and_only_after_three(self):
        name = "GenerateContentInputTokensPerModelPerMinute-FreeTier"
        self.assertFalse(self.answers(429, quota(name), times=2).cut())
        for delay, seconds in (("90s", 90), ("90.4s", 90.4), ("7s", 60), ("soon", 600)):
            self.clock.at = NOW
            gw = self.answers(429, quota(name, delay), times=3)
            self.assertEqual((gw.cut(), round(gw.refused_until - NOW - 10, 1)), (True, seconds), delay)

    def test_a_model_that_google_does_not_have_ends_the_call_after_one_repeat(self):
        gone = error(404, "NOT_FOUND", message=f"models/{MODEL} is not found")
        self.assertFalse(self.answers(404, gone).cut())
        gw = self.answers(404, gone, times=2)
        self.assertTrue(gw.cut())
        self.assertEqual((type(gw.ended_by()), gw.hit_text),
                         (agents.Gone, f"The endpoint answered HTTP 404, that it does not have the model {MODEL}"))
        self.assertFalse(self.answers(404, b"", times=3).cut(), "an address that is none says nothing of the model")
        self.assertFalse(self.answers(404, gone, times=3, target=STREAM.replace(MODEL, "gemini-0")).cut())

    def test_how_hard_a_model_shall_think_stands_in_its_name_here_and_not_at_google(self):
        for name, same in ((MODEL, True), (f"{MODEL}-xhigh", True), (f"{MODEL}-low", True), (f"{MODEL}-lite", False), ("gemini-4-neon-high", False)):
            self.assertEqual(gemini.Gemini().asks_for(name, STREAM, ASK), same, name)
            gw = agents.Gateway(agents.Antigravity("https://gemini.invalid", self.key, LIMITS, name), self.d / "kernel", "a-1", "implementer", name)
            self.ask(gw, self.upstream(quota("RequestsPerDay"), status=429))
            self.assertEqual((gw.cut(), type(gw.ended_by())), (True, agents.Quota) if same else (False, type(None)), name)

    def test_a_new_day_begins_at_eight_and_the_first_hour_of_it_waits_a_moment_only(self):
        wire, day = gemini.Gemini(), quota("RequestsPerDay")
        for now, until in (("30 00:00:05", "30 08:10:00"), ("30 07:59:55", "30 08:10:00"), ("30 08:00:00", "30 08:10:00"),
                           ("30 08:50:00", "30 09:00:00"), ("30 09:00:00", "31 08:10:00"), ("30 23:59:59", "31 08:10:00")):
            at = datetime.strptime(f"2026-12-{now}+0000", "%Y-%m-%d %H:%M:%S%z").timestamp()
            self.assertEqual(datetime.fromtimestamp(wire.used_up(429, day, at)[0], timezone.utc).strftime("%d %H:%M:%S"), until, now)
        for body in (b"", b"no JSON", b"[]", quota("RequestsPerMinute"), error(429, "RESOURCE_EXHAUSTED"),
                     error(429, "RESOURCE_EXHAUSTED", {"violations": "PerDay"}), error(429, "RESOURCE_EXHAUSTED", {"violations": ["PerDay"]})):
            self.assertIsNone(wire.used_up(429, body, NOW), body)
        self.assertIsNone(wire.used_up(400, day, NOW))


class AQuestion(unittest.TestCase):
    """A question that the Kernel itself puts to the model (calls.ask)."""

    def test_the_rules_and_the_talk_go_where_google_reads_them(self):
        path, asked = gemini.Gemini().question(MODEL, [{"role": "system", "content": "Be brief."}, {"role": "user", "content": "ok?"},
                                                       {"role": "assistant", "content": "ok"}, {"role": "user", "content": "why?"}])
        self.assertEqual(path, f"/v1beta/models/{MODEL}:generateContent")
        self.assertEqual(gemini.Gemini().question(f"{MODEL}-high", [])[0], path)
        self.assertEqual(asked, {"systemInstruction": {"parts": [{"text": "Be brief."}]}, "contents": [
            {"role": "user", "parts": [{"text": "ok?"}]}, {"role": "model", "parts": [{"text": "ok"}]},
            {"role": "user", "parts": [{"text": "why?"}]}]})

    def test_a_model_of_googles_list_is_called_as_its_program_calls_it(self):
        self.assertEqual(gemini.Gemini().listed({"models": [
            {"name": f"models/{name}", "supportedGenerationMethods": [does]} for name, does in (
                ("gemini-3.1-pro-preview", "generateContent"), (MODEL, "generateContent"), ("gemini-embedding-2", "embedContent"))]}),
            ["gemini-3.1-pro", MODEL])

    def test_only_a_whole_text_of_the_model_is_an_answer(self):
        def read(data, status=200):
            out = agents.answered(gemini.Gemini(), status, data if isinstance(data, bytes) else json.dumps(data).encode())
            return out.ok, out.output, out.error
        whole = item("It ", finish="STOP")
        whole["candidates"][0]["content"]["parts"] = [{"text": "let me see", "thought": True}, {"text": "It "}, {"text": "works."}]
        self.assertEqual(read(whole), (True, "It works.", ""))
        for data, status, why, said in (
                (NO_KEY, 400, "HTTP 400", "API key not valid. Please pass a valid API key."), (b"<html>", 502, "HTTP 502", ""),
                (json.loads(NO_KEY), 200, "HTTP 200 and an error", "API key not valid. Please pass a valid API key."),
                ({"promptFeedback": {"blockReason": "SAFETY"}}, 200, "the model refused to answer", "blockReason SAFETY"),
                (item("Half an", finish="MAX_TOKENS"), 200, "the model's answer was cut off", "finishReason MAX_TOKENS"),
                (item("Half an"), 200, "HTTP 200 and a reply that is not one whole answer", ""),
                (item(" \n", finish="STOP"), 200, "the model's answer is empty", ""), ([], 200, "HTTP 200 and a reply that is not one whole answer", ""),
                ({"candidates": [{"content": {"parts": [{"functionCall": {"name": "x"}}]}, "finishReason": "STOP"}]}, 200,
                 "the model asked for a tool, and it was offered none", "")):
            self.assertEqual(read(data, status), (False, why, said), data)

    def test_what_the_service_says_in_the_models_place_is_no_answer_of_the_model(self):
        for data, its in ((item("Half an"), True), ({"promptFeedback": {"blockReason": "SAFETY"}}, True), (b"<html>", False), ([], False),
                          ({"status": "ok"}, False), ({"candidates": []}, False), (json.loads(NO_KEY), False),
                          ({**item("It works.", finish="STOP"), **json.loads(NO_KEY)}, False)):
            with self.subTest(data):
                self.assertEqual(gemini.Gemini().replied(data if isinstance(data, bytes) else json.dumps(data).encode()), its)


class Proxy:
    """A made-up HTTP proxy that joins a CONNECT to any place on this machine. asked: the lines it was sent. refuses: it says no."""

    def __init__(self, test, there: int, refuses: bool = False) -> None:
        self.asked, proxy = [], self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args) -> None:
                pass

            def do_CONNECT(self) -> None:
                proxy.asked.append((self.requestline, dict(self.headers)))
                if refuses:
                    return self.send_error(502)
                far = socket.create_connection(("127.0.0.1", there))
                self.send_response(200)
                self.end_headers()
                back = threading.Thread(target=self.pass_on, args=(far, self.connection), daemon=True)
                back.start()
                self.pass_on(self.connection, far)
                back.join(5)
                far.close()
                self.close_connection = True

            @staticmethod
            def pass_on(a: socket.socket, b: socket.socket) -> None:
                try:
                    while got := a.recv(65536):
                        b.sendall(got)
                    b.shutdown(socket.SHUT_WR)
                except OSError:
                    pass
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        test.addCleanup(self.server.server_close)
        test.addCleanup(self.server.shutdown)
        self.url = f"http://127.0.0.1:{self.server.server_port}"


class ByTheProxy(Gemini):
    """Some machines reach Google through a proxy alone. The one that the config names is taken, and it learns only where SIA goes."""

    @classmethod
    def setUpClass(cls):
        folder = tempfile.TemporaryDirectory()
        cls.addClassCleanup(folder.cleanup)
        cls.certificate = Path(folder.name) / "certificate"
        model_service.certify(cls.certificate)

    def setUp(self):
        super().setUp()
        self.came = []
        test = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args) -> None:
                pass

            def do_POST(self) -> None:
                test.came.append((self.path, self.headers["x-goog-api-key"], self.rfile.read(int(self.headers["Content-Length"]))))
                said = json.dumps(item("ok", finish="STOP", promptTokenCount=3, candidatesTokenCount=1, totalTokenCount=4)).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(said)))
                self.end_headers()
                self.wfile.write(said)
        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(self.certificate)
        server.socket = context.wrap_socket(server.socket, server_side=True)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.there = server.server_port
        trust = mock.patch.dict(os.environ, SSL_CERT_FILE=str(self.certificate))
        trust.start()
        self.addCleanup(trust.stop)

    def said(self, proxy: str | None, kind=agents.Antigravity) -> tuple[int, str]:
        settings = kind(f"https://127.0.0.1:{self.there}", self.key, LIMITS, MODEL)
        gw = agents.Gateway(settings, self.d / "kernel", "a-1", "implementer", MODEL)
        target = STREAM if kind is agents.Antigravity else "/chat/completions"
        with mock.patch.object(launcher, "network", lambda: launcher.checked_network({"proxy": proxy})):
            r, out = self.ask(gw, gw.upstream, target=target)
        gw.stop()
        return r.status, out.decode()

    def test_the_proxy_joins_the_two_and_sees_neither_key_nor_talk(self):
        proxy = Proxy(self, self.there)
        status, out = self.said(proxy.url)
        self.assertEqual((status, json.loads(out)["candidates"][0]["finishReason"]), (200, "STOP"))
        self.assertEqual(self.came, [(STREAM, KEY, ASK)])
        ((line, headers),) = proxy.asked
        self.assertEqual(line.split()[:2], ["CONNECT", f"127.0.0.1:{self.there}"])
        self.assertNotIn(KEY, str(headers))

    def test_without_one_and_for_a_service_that_the_person_names_sia_goes_there_itself(self):
        proxy = Proxy(self, self.there)
        self.assertEqual(self.said(None)[0], 200)
        self.assertEqual(self.said(proxy.url, agents.Cursor)[0], 200)
        self.assertEqual((len(self.came), proxy.asked), (2, []))

    def test_who_did_not_answer_is_told_apart(self):
        nothing = socket.create_server(("127.0.0.1", 0))
        closed = nothing.getsockname()[1]
        nothing.close()
        self.assertEqual(json.loads(self.said(f"http://127.0.0.1:{closed}")[1])["error"]["message"], "Cannot reach the model gateway (NoProxy)")
        refused = self.said(Proxy(self, self.there, refuses=True).url)
        self.assertEqual((refused[0], json.loads(refused[1])["error"]["message"]), (502, "Cannot reach the model gateway (ProxyRefused)"))
        self.there = closed
        self.assertIn("(ConnectionRefusedError)", self.said(None)[1])
        self.assertEqual((self.came, agents.TokenLedger(self.d / "kernel").used("a-1")), ([], (0, 0)), "nothing was sent, so nothing counts")

    def test_a_certificate_that_is_not_the_services_ends_it_before_the_key_is_sent(self):
        with mock.patch.dict(os.environ, SSL_CERT_FILE=os.devnull):
            for proxy in (None, Proxy(self, self.there).url):
                self.assertIn("(SSLCertVerificationError)", self.said(proxy)[1])
        self.assertEqual(self.came, [])


if __name__ == "__main__":
    unittest.main()
