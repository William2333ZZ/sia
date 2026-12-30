"""The model gateway (ADR-0030): the key never enters the sandbox, and it stops at the token caps. No sockets here but the
gateway's own one in TheEndOfAnAnswer; HTTPS is checked on Linux."""

import http.client
import json
import re
import socket
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from kernel import agents, launcher
from kernel.limits import ConfigError

KEY = "zz-test-key-0123456789abcdef"
ASK = b'{"model":"m","input":"hi"}'
USAGE = {"input_tokens": 100, "output_tokens": 20, "input_tokens_details": {"cached_tokens": 30},
         "output_tokens_details": {"reasoning_tokens": 5}}
CHAT = {"prompt_tokens": 100, "completion_tokens": 20, "total_tokens": 120}


class Case(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.d = Path(tmp.name).resolve()
        self.key = self.d / "key"
        self.key.write_text(KEY + "\n")
        self.key.chmod(0o600)
        self.sent = []

    def gateway(self, run="a-1", **limits):
        s = agents.OpenCode(Path("/x"), "gw", "m", "https://gateway.invalid/v1", self.key,
                            {"per_call": 10**6, "per_run": 10**6, "per_day": 10**6, **limits})
        return agents.Gateway(s, self.d / "kernel", run)

    def upstream(self, *chunks, status=200, kind="application/json", **headers):
        def send(path, sent, body):
            self.sent.append((path, sent, body))
            return status, {"Content-Type": kind, **headers}, iter(chunks)
        return send

    def ask(self, gw, send, method="POST", target="/responses", body=ASK):
        r = gw.handle(method, target, body, send)
        out = b"".join(r.chunks)
        r.done()
        r.done()
        return r, out

    def json_usage(self, usage=USAGE):
        return self.upstream(json.dumps({"output": [], "usage": usage}).encode())


class OnlyTwoPaths(Case):
    def test_everything_else_is_refused_and_not_sent(self):
        gw = self.gateway()
        for method, target in (("GET", "/responses"), ("POST", "/"), ("POST", "/models"), ("POST", "/responses/x"),
                               ("POST", "/responses?x=1"), ("POST", "/../responses"), ("CONNECT", "/responses"),
                               ("POST", "https://elsewhere.invalid/responses"), ("POST", "http://x/chat/completions")):
            r, _ = self.ask(gw, self.upstream(b"{}"), method, target)
            self.assertEqual(r.status, 403, (method, target))
        self.assertEqual(self.sent, [])
        for target in ("/responses", "/chat/completions"):
            self.assertEqual(self.ask(gw, self.json_usage(), target=target)[0].status, 200)
        self.assertEqual([x[0] for x in self.sent], ["/responses", "/chat/completions"])

    def test_a_redirect_is_not_passed_on(self):
        for status in (301, 302, 307, 308):
            r, out = self.ask(self.gateway(), self.upstream(b"go", status=status, Location="https://e.invalid"))
            self.assertEqual(r.status, 502)
            self.assertNotIn(b"e.invalid", out)

    def test_oversized_headers_and_bodies_are_refused(self):
        class Fake:
            command, path = "POST", "/responses"

            def __init__(self, **headers):
                self.headers = headers
        for headers, status in (({"X": "y" * 40_000, "Content-Length": "2"}, 431), ({}, 411),
                                ({"Transfer-Encoding": "chunked", "Content-Length": "2"}, 411),
                                ({"Content-Length": "-1"}, 411), ({"Content-Length": "999999999"}, 413)):
            self.assertEqual(agents._GatewayRequest._answer(Fake(**headers), self.gateway()).status, status, headers)


class TheTalk(Case):
    """Some services refuse a whole talk for one message in which the assistant says nothing and calls no tool."""

    def sends(self, body):
        self.ask(self.gateway(), self.json_usage(CHAT), target="/chat/completions", body=body)
        return self.sent[-1][2]

    def test_a_message_that_says_nothing_does_not_go_along(self):
        calls = {"role": "assistant", "content": "", "tool_calls": [{"id": "1", "type": "function", "function": {"name": "Shell", "arguments": "{}"}}]}
        talk = [{"role": "user", "content": "hi"}, calls, {"role": "tool", "tool_call_id": "1", "content": ""}, {"role": "assistant", "content": "done"}]
        for nothing in ({"content": ""}, {}, {"content": None, "name": "sia"}, {"content": " \n"}, {"content": []}, {"content": [{"type": "text", "text": ""}]},
                        {"content": "", "id": "1", "tool_calls": [], "reasoning_content": "I look at it"}):
            with self.subTest(nothing=nothing):
                asked = {"model": "m", "messages": [*talk, {"role": "assistant", **nothing}, talk[0]], "stream": True}
                self.assertEqual(json.loads(self.sends(json.dumps(asked).encode())), {**asked, "messages": [*talk, talk[0]]})

    def test_once_in_a_call_is_enough_to_be_told(self):
        gw = self.gateway()
        for body, told in ((ASK, False), (b'{"messages": [{"role": "assistant", "content": ""}]}', True), (ASK, True)):
            self.ask(gw, self.json_usage(), body=body)
            self.assertEqual(gw.left_out, told)

    def test_every_other_request_goes_as_it_came(self):
        for body in (b"", b"no JSON", b"[]", b'{"messages": 3}', ASK,
                     b'{ "messages":[{"role":"user","content":""}, "odd", {"role":"assistant","content":"yes"},'
                     b' {"role":"assistant","content":"","prefix":true}, {"role":"assistant","content":[{"type":"image"}]},'
                     b' {"role":"assistant","content":3}, {"role":"assistant","content":null,"refusal":"no"}] }'):
            with self.subTest(body=body):
                self.assertEqual(self.sends(body), body)


class TheKey(Case):
    def test_upstream_gets_the_real_one(self):
        self.ask(self.gateway(), self.json_usage())
        ((_, headers, body),) = self.sent
        self.assertEqual(headers["Authorization"], f"Bearer {KEY}")
        self.assertEqual(body, ASK)

    def test_it_never_comes_back_however_it_is_cut(self):
        text = f'{{"error":"bad key {KEY}, twice {KEY}{KEY}"}}'.encode()
        for size in (1, 2, 3, 7, 28, 29, 1000):
            cut = [text[i:i + size] for i in range(0, len(text), size)]
            r, out = self.ask(self.gateway(), self.upstream(*cut, status=401))
            self.assertEqual(r.status, 401)
            self.assertNotIn(KEY.encode(), out)
            self.assertEqual(out, text.replace(KEY.encode(), b"[key]"))
        r, _ = self.ask(self.gateway(), self.upstream(b"{}", kind=f"text/{KEY}\r\nX: y"))
        self.assertNotIn(KEY, r.kind)
        self.assertNotIn("\n", r.kind)

    def test_it_never_comes_back_in_another_spelling_of_json(self):
        spelled = "".join(f"\\u{ord(c):04X}" if i % 2 else c for i, c in enumerate(KEY))
        text = "".join(f'data: {{"text":"it is {x}, a\\nb"}}\r\n\r\n' for x in
                       (KEY, spelled, "".join(f"\\u{ord(c):04x}" for c in KEY), spelled.replace("\\", "\\\\"))).encode()
        for size in (1, 5, 64, 100_000):
            for line in (agents.LINE_MAX, 10):  # a line longer than it holds back passes on without waiting for its end
                with self.subTest(size=size, line=line), mock.patch.object(agents, "LINE_MAX", line):
                    _, out = self.ask(self.gateway(), self.upstream(*(text[i:i + size] for i in range(0, len(text), size)),
                                                                    kind="text/event-stream"))
                    self.assertEqual(out, b'data: {"text":"it is [key], a\\nb"}\r\n\r\n' * 4)

    def test_a_line_that_is_whole_is_passed_on_at_once(self):
        r = self.gateway().handle("POST", "/responses", ASK, self.upstream(b'data: {"a":', b'"b"}\n\ndata: {', b'"c":1}\n\n'))
        self.assertEqual([next(r.chunks) for _ in range(3)], [b"", b'data: {"a":"b"}\n\n', b'data: {"c":1}\n\n'])

    def test_an_error_that_shows_a_part_of_it_passes_on_only_its_code(self):
        def error(message, **more):
            return json.dumps({"error": {"message": message, "code": "model_not_found", **more}}).encode()
        plain = b'{ "error": {"message":"no plan \\u001b[0m", "param": 1} }'
        for body, want in ((error(f"key {KEY[:5]}****{KEY[-4:]}"), None), (error("no", param=["\x1b[0m".join(KEY)]), None),
                           (error("no", **{"\0".join(KEY): 1}), None), (plain, plain), (b"<p>no plan</p>", b"<p>no plan</p>")):
            r, out = self.ask(self.gateway(), self.upstream(*(body[i:i + 9] for i in range(0, len(body), 9)), status=404))
            self.assertEqual((r.status, out), (404, want or error(agents.LEFT_OUT)))

    def test_what_ends_like_the_key_still_arrives(self):
        _, out = self.ask(self.gateway(), self.upstream(b"abc", KEY[:9].encode()))
        self.assertEqual(out, b"abc" + KEY[:9].encode())

    def test_a_failure_to_connect_does_not_tell(self):
        def send(*_):
            raise OSError(f"could not send {KEY}")
        r, out = self.ask(self.gateway(), send)
        self.assertEqual(r.status, 502)
        self.assertNotIn(KEY.encode(), out)

    def test_compressed_answers_are_not_passed_on(self):
        r, _ = self.ask(self.gateway(), self.upstream(b"x", **{"Content-Encoding": "gzip"}))
        self.assertEqual(r.status, 502)

    def test_a_bad_key_file_is_refused_without_its_content(self):
        for mode in (0o644, 0o640, 0o400, 0o700):
            self.key.chmod(mode)
            with self.assertRaises(ConfigError) as e:
                self.gateway()
            self.assertNotIn(KEY, str(e.exception))
        self.key.chmod(0o600)
        for text in ("", "short", "two words here", "a\nb" * 9, "钥匙钥匙钥匙"):
            self.key.write_text(text)
            with self.assertRaises(ConfigError) as e:
                self.gateway()
            self.assertNotIn("two words", str(e.exception))
        link = self.d / "link"
        link.symlink_to(self.key)
        for bad in (link, self.d / "none", self.d):
            with self.assertRaises(ConfigError):
                agents.read_key(bad)

    def test_a_key_the_instances_can_read_stops_the_start(self):
        home, tools = self.d / "home", self.d / "tools"
        (tools / "bin").mkdir(parents=True)
        (tools / "opencode").write_text("x")
        (home / "kernel").mkdir(parents=True)

        def problem(key):
            return agents.opencode_problem(agents.OpenCode(tools / "opencode", "gw", "m", "", key, {}), (tools,), home)
        with mock.patch.object(launcher, "SYSTEM", "linux"):
            self.assertEqual(problem(self.key), "")
            for where, fine in ((tools, False), (home, False), (home / "work", False), (home / "kernel", True)):
                where.mkdir(exist_ok=True)
                f = where / "key"
                f.write_text(KEY)
                f.chmod(0o600)
                self.assertEqual(problem(f) == "", fine, where)
                self.assertNotIn(KEY, problem(f))
            (self.d / "link").symlink_to(self.key)
            self.assertNotEqual(problem(self.d / "link"), "")
            self.key.chmod(0o644)
            self.assertIn("600", problem(self.key))

    def test_nothing_the_sandbox_is_started_with_holds_it(self):
        s = agents.opencode_settings({"binary": "/opt/oc/opencode", "provider": "gw", "model": "m",
                                      "base_url": "https://gateway.invalid/v1", "key_file": str(self.key),
                                      "limits": {"per_call": 1, "per_run": 1, "per_day": 1}})
        (self.d / "ws" / "impl").mkdir(parents=True)
        (self.d / "ws" / "review").mkdir()
        inst = launcher.Instance("implementer", self.d / "ws", self.d / "state", "opencode", keychain=False)
        argv = list(agents.OpenCodeAdapter(s).launch(inst, "/mattpocock-skills:tdd 做首页", 1).argv)
        self.assertIn(agents.GATEWAY_BOOT, argv)
        at = argv.index("/usr/bin/env")
        self.assertEqual(argv[4:at], [str(self.d / "state" / "model.sock"), "8765"])
        env = dict(x.split("=", 1) for x in argv[at + 1:] if x.startswith("OPENCODE_"))
        self.assertEqual({k for k, v in env.items() if v == "true"},
                         {f"OPENCODE_DISABLE_{x}" for x in ("AUTOUPDATE", "MODELS_FETCH", "LSP_DOWNLOAD",
                                                            "DEFAULT_PLUGINS", "CLAUDE_CODE", "PROJECT_CONFIG")})
        config = json.loads(env["OPENCODE_CONFIG_CONTENT"])
        self.assertEqual(config["permission"], {"*": "allow", "webfetch": "deny", "websearch": "deny"})
        self.assertEqual(config["provider"]["gw"]["options"], {"baseURL": "http://127.0.0.1:8765", "apiKey": "not-a-key"})
        rest = argv[at + 1 + len(env):]
        self.assertEqual(rest[:-1], ["/opt/oc/opencode", "run", "--format", "json", "--model", "gw/m"])
        self.assertIn("Use skill tdd", rest[-1])
        sid = "ses_abcdefgh12345678"
        self.assertEqual(list(agents.OpenCodeAdapter(s).launch(inst, "好", 1, sid).argv[-3:]), ["--session", sid, "好"])
        everything = " ".join(argv) + json.dumps(launcher.build_env(inst))
        self.assertNotIn(KEY, everything)
        self.assertNotIn("gateway.invalid", everything)
        self.assertIsNone(re.search(r"\bsk-|Bearer", everything))


class Counting(Case):
    def total(self, gw):
        return agents.spent(gw.tokens)

    def test_plain_answers(self):
        for usage, tokens in ((USAGE, (70, 30, 20, 5)), (CHAT, (100, 0, 20, 0))):
            gw = self.gateway()
            self.ask(gw, self.json_usage(usage))
            t = gw.tokens
            self.assertEqual((t["input"], t["cache_read"], t["output"], t["reasoning"]), tokens)
            self.assertEqual(self.total(gw), 120)

    def test_streams_in_any_pieces(self):
        responses = (b'event: response.created\ndata: {"response":{"usage":null}}\n\n'
                     b'data: {"type":"response.completed","response":' + json.dumps({"usage": USAGE}).encode() + b'}\n\n')
        chat = (b'data: {"choices":[]}\n\ndata: ' + json.dumps({"choices": [], "usage": CHAT}).encode()
                + b'\n\ndata: [DONE]\n\n')
        for text in (responses, chat, chat.replace(b"\n", b"\r\n"), chat[:chat.rindex(b"\n\ndata: [DONE]")]):
            for size in (1, 5, 10_000):
                gw = self.gateway()
                _, out = self.ask(gw, self.upstream(*(text[i:i + size] for i in range(0, len(text), size)),
                                                    kind="text/event-stream; charset=utf-8"))
                self.assertEqual(out, text)
                self.assertEqual(self.total(gw), 120, text)

    def test_without_usage_it_is_estimated_from_the_bytes(self):
        gw = self.gateway()
        self.ask(gw, self.upstream(b"x" * 301), body=b"y" * 300)
        self.assertEqual((gw.tokens["input"], gw.tokens["output"]), (100, 101))

    def test_an_answer_the_agent_walks_away_from_still_counts(self):
        gw = self.gateway()
        r = gw.handle("POST", "/responses", b"y" * 300, self.upstream(b"x" * 300, b"x" * 300))
        r.done()
        self.assertEqual(self.total(gw), 100)
        r = gw.handle("POST", "/responses", b"y" * 300, self.upstream(b"x" * 300, b"x" * 300))
        next(r.chunks)
        r.chunks.close()
        r.done()
        self.assertEqual(self.total(gw), 300)

    def test_what_the_gateway_turned_down_costs_nothing(self):
        gw = self.gateway()
        self.ask(gw, self.upstream(b"no", status=429))

        def down(*_):
            raise ConnectionRefusedError
        self.ask(gw, down)
        self.assertEqual(self.total(gw), 0)

        def cut(*_):
            raise TimeoutError
        self.ask(gw, cut)
        self.assertEqual(self.total(gw), 9, "cut after it was sent: counted by the request's size")

    def test_a_count_no_request_can_reach_is_not_believed_and_an_honest_one_is(self):
        gw = self.gateway()
        self.ask(gw, self.json_usage({"input_tokens": 10 ** 12, "output_tokens": 10 ** 12}))
        self.assertLess(self.total(gw), 5 * 10 ** 6)
        gw = self.gateway("a-2", per_call=10 ** 7, per_run=10 ** 7, per_day=10 ** 8)
        self.ask(gw, self.json_usage({"input_tokens": 900_000, "input_tokens_details": {"cached_tokens": 800_000},
                                      "output_tokens": 120_000, "output_tokens_details": {"reasoning_tokens": 119_000}}))
        self.assertEqual(gw.tokens, {"input": 100_000, "cache_read": 800_000, "cache_write": 0, "output": 120_000,
                                     "reasoning": 119_000})

    def test_odd_usage_does_not_break_it(self):
        for odd in ({"input_tokens": -5}, {"input_tokens": "9"}, [], "x", {"input_tokens": True}, None):
            gw = self.gateway()
            self.ask(gw, self.upstream(json.dumps({"usage": odd}).encode()))
            self.assertGreater(self.total(gw), 0)


class TheLog(Case):
    """What each answer took, for whoever shows SIA at work."""

    def setUp(self):
        super().setUp()
        self.folder = self.d / "kernel" / "state" / "token-log"

    def lines(self):
        return [json.loads(line) for f in sorted(self.folder.glob("*")) for line in f.read_text().splitlines()]

    def test_each_answer_says_who_asked_when_and_what_it_took(self):
        before = time.time()
        gw = agents.Gateway(self.gateway().settings, self.d / "kernel", "a-7", "reviewer")
        for _ in range(2):
            self.ask(gw, self.json_usage())
        lines = self.lines()
        self.assertEqual([f.name for f in self.folder.iterdir()], [time.strftime("%Y-%m-%d.jsonl")])
        self.assertEqual({k: v for k, v in lines[0].items() if k not in ("from", "to")},
                         {"run": "a-7", "role": "reviewer", "input": 70, "cache_read": 30, "cache_write": 0, "output": 20, "reasoning": 5})
        self.assertLess(before - 1, lines[0]["from"])
        self.assertLessEqual(lines[0]["from"], lines[0]["to"])
        self.assertEqual(sum(agents.spent(x) for x in lines), agents.TokenLedger(self.d / "kernel").used("a-7")[0])

    def said(self, *deltas, status=200):
        """A stream that takes four seconds for each piece."""
        at = [1_800_000_000.0]

        def chunks():
            for delta in deltas:
                at[0] += 4
                yield b"data: " + json.dumps(delta).encode() + b"\n\n"

        def send(*_):
            return status, {"Content-Type": "text/event-stream"}, chunks()
        with mock.patch.object(agents.time, "time", lambda: at[0]):
            self.ask(gw := self.gateway(), send)
        return gw, [{k: v for k, v in x.items() if k not in ("run", "role")} for x in self.lines()]

    def test_a_long_answer_says_meanwhile_how_far_it_is(self):
        words = {"choices": [{"delta": {"role": "assistant", "content": "x" * 33}}]}
        _, lines = self.said(*[words] * 6, {"choices": [], "usage": CHAT})
        begun = 1_800_000_000.0
        self.assertEqual(lines[:-1], [{"from": begun, "to": begun + 12, "output": 30}, {"from": begun, "to": begun + 24, "output": 60}])
        self.assertEqual((lines[-1]["from"], lines[-1]["to"], lines[-1]["output"]), (begun, begun + 28, 20), "the last line is what the service counted")

    def test_what_the_model_writes_is_known_under_each_name(self):
        for delta in ({"type": "response.output_text.delta", "delta": "x" * 33}, {"choices": [{"delta": {"reasoning_content": "x" * 33}}]},
                      {"choices": [{"delta": {"tool_calls": [{"id": "call-1", "type": "function", "function": {"name": "read", "arguments": "x" * 33}}]}}]}):
            with self.subTest(delta):
                self.setUp()
                self.assertEqual(self.said(*[delta] * 3)[1][0]["output"], 30)

    def test_an_answer_that_nobody_counted_goes_by_its_text_not_by_its_wrapping(self):
        gw, lines = self.said({"wrapping": "y" * 3000, "delta": "x" * 33})
        self.assertGreater(gw.tokens["output"], 1000, "a cap counts more rather than less")
        self.assertEqual(lines[-1]["output"], 10)
        self.setUp()
        gw = self.gateway()
        self.ask(gw, self.upstream(b"x" * 301), body=b"y" * 300)
        self.assertEqual(self.lines()[0]["output"], 101)

    def test_what_did_not_come_is_no_answer(self):
        gw = self.gateway()
        self.ask(gw, self.upstream(b"no", status=429))
        self.ask(gw, mock.Mock(side_effect=ConnectionRefusedError))
        self.said({}, {}, {}, status=504)
        self.assertEqual(self.lines(), [])

    def test_two_answers_that_begin_in_one_millisecond_are_two(self):
        for part in (0.0001, 0.0002):
            with mock.patch.object(agents.time, "time", lambda: 1_800_000_000 + part):
                self.ask(self.gateway(), self.json_usage())
        self.assertEqual(len({x["from"] for x in self.lines()}), 2)

    def test_a_text_that_cannot_be_counted_leaves_what_the_service_counted(self):
        with mock.patch.object(agents, "written_in", side_effect=RecursionError):
            self.ask(gw := self.gateway(), self.json_usage())
        self.assertEqual(gw.tokens["output"], 20)

    def test_a_question_whose_answer_was_lost_counts_with_its_own_size(self):
        gw = self.gateway()
        self.ask(gw, mock.Mock(side_effect=TimeoutError), body=b"y" * 300)
        self.assertEqual([(x["input"], x["output"]) for x in self.lines()], [(gw.tokens["input"], 0)])
        self.assertGreater(gw.tokens["input"], 0)

    def test_only_eight_days_stay(self):
        self.folder.mkdir(parents=True)
        for day in range(10, 20):
            (self.folder / f"2020-01-{day}.jsonl").write_text("{}\n")
        self.ask(self.gateway(), self.json_usage())
        self.assertEqual(sorted(f.name[:10] for f in self.folder.iterdir()),
                         [f"2020-01-{day}" for day in range(13, 20)] + [time.strftime("%Y-%m-%d")])

    def test_a_log_that_cannot_be_written_stops_nothing(self):
        self.folder.parent.mkdir(parents=True)
        self.folder.write_text("in its way")
        gw = self.gateway()
        self.assertEqual(self.ask(gw, self.json_usage())[0].status, 200)
        self.assertEqual((gw.hit, agents.spent(gw.tokens)), ("", 120))


class TheEndOfAnAnswer(Case):
    """A program has to see that it got half an answer only: the gateway passes on where an answer ends, and that one broke off."""

    def breaks(self, *chunks, status=200):
        """An answer that begins so, and then the connection to the service is lost."""
        def came():
            yield from chunks
            raise http.client.IncompleteRead(b"")
        return lambda *a: (status, {"Content-Type": "text/event-stream"}, came())

    def reads(self, send) -> bytes:
        """What a program gets by the gateway's socket when the service answers so."""
        gw = self.gateway()
        with tempfile.TemporaryDirectory(dir="/tmp") as d, socket.socket(socket.AF_UNIX) as sock, \
                mock.patch.object(agents.Gateway, "upstream", lambda gw, *a: send(*a)):
            gw.start(Path(d) / "s")
            try:
                sock.settimeout(10)
                sock.connect(str(Path(d) / "s"))
                asks = http.client.HTTPConnection("gateway.invalid")
                asks.sock = sock
                asks.request("POST", "/responses", ASK)
                return asks.getresponse().read()
            finally:
                gw.stop()

    def test_an_answer_comes_whole_or_is_seen_to_be_broken(self):
        for chunks in ((b"data: 1\n\n", b"", b"data: [DONE]\n\n"), (b"x" * 100_000, b"y"), ()):
            self.assertEqual(self.reads(self.upstream(*chunks)), b"".join(chunks))
        for chunks in ((b"data: 1\n\n",), ()):
            with self.assertRaises(http.client.IncompleteRead):
                self.reads(self.breaks(*chunks))

    def lost(self, gw, status=200, by_the_kernel=False) -> None:
        r = gw.handle("POST", "/responses", ASK, self.breaks(b"data: 1\n\n", status=status))
        gw.closed = by_the_kernel
        with self.assertRaises(http.client.IncompleteRead):
            list(r.chunks)
        r.done()

    def test_a_service_that_broke_off_was_not_there(self):
        gw, failed = self.gateway(), agents.CallOutcome(False, None, "It gave up.")
        for status, words in ((200, "broke off in the middle of an answer once, and the program gave up"),
                              (200, "broke off in the middle of an answer 2 times in a row"), (503, "answered HTTP 503 3 times in a row")):
            self.lost(gw, status)
            self.assertEqual((gw.ended_by(), gw.not_served(failed).output), (agents.Unavailable(), f"Its endpoint {words}. It gave up."))
        self.ask(gw, self.json_usage())
        self.assertIsNone(gw.ended_by(), "it answered since")
        self.lost(gw, by_the_kernel=True)
        self.assertIsNone(gw.ended_by(), "the Kernel itself ended the call")


class Caps(Case):
    def test_each_cap_stops_it(self):
        for cap, text in (("per_call", "per call"), ("per_run", "per Run"), ("per_day", "per day")):
            with self.subTest(cap):
                self.setUp()
                gw = self.gateway(**{cap: 200})
                for _ in range(2):
                    self.assertEqual(self.ask(gw, self.json_usage())[0].status, 200)
                r, out = self.ask(gw, self.json_usage())
                self.assertEqual((r.status, gw.hit, len(self.sent)), (429, cap, 2))
                self.assertIn(text, out.decode())
                self.assertIn("240", gw.hit_text)
                self.assertFalse(gw.cut())
                with mock.patch.object(agents, "AFTER_CAP_SECONDS", 0):
                    self.assertTrue(gw.cut())

    def test_run_and_day_outlive_the_call_and_the_process(self):
        self.ask(self.gateway(), self.json_usage())
        self.assertEqual(self.ask(self.gateway(per_call=100), self.json_usage())[0].status, 200, "each call counts from zero")
        self.assertEqual(agents.TokenLedger(self.d / "kernel").used("a-1"), (240, 240))
        self.assertEqual(self.ask(self.gateway(per_run=200), self.json_usage())[0].status, 429)
        self.assertEqual(self.ask(self.gateway("a-2", per_run=200), self.json_usage())[0].status, 200)
        self.assertEqual(self.ask(self.gateway("a-3", per_day=200), self.json_usage())[0].status, 429)

    def test_each_program_has_the_day_to_itself(self):
        folder = self.d / "kernel"
        cursor, other = agents.TokenLedger(folder, "cursor"), agents.TokenLedger(folder, "antigravity")
        cursor.add("a-1", 300)
        other.add("a-1", 40)
        self.assertEqual((cursor.used("a-1"), other.used("a-1"), agents.TokenLedger(folder).used("a-1")), ((340, 300), (340, 40), (340, 340)))
        f = folder / "state" / "tokens.json"
        kept = json.loads(f.read_text())
        f.write_text(json.dumps({x: kept[x] for x in ("day", "used", "runs")}))  # as a Kernel writes it that counts for all together
        self.assertEqual((cursor.used("")[1], other.used("")[1]), (340, 340), "nobody knows whose they were")
        other.add("a-2", 5)
        self.assertEqual((cursor.used("")[1], other.used("")[1]), (340, 345))
        for _ in range(2):
            cursor.add("a-2", 1)
        self.assertEqual((cursor.used("")[1], other.used("")[1]), (342, 345))
        f.write_text(json.dumps({**json.loads(f.read_text()), "day": "2020-01-01"}))
        self.assertEqual((cursor.used("")[1], other.used("")[1]), (0, 0))

    def test_what_another_program_used_today_stops_neither_a_request_nor_a_run_and_is_not_said_of_this_one(self):
        agents.TokenLedger(self.d / "kernel", "cursor").add("a-9", 5000)
        gw = self.gateway(per_day=200)
        for status in (200, 200, 429):
            self.assertEqual(self.ask(gw, self.json_usage())[0].status, status)
        for cap, reached in ((240, "per_day"), (241, "")):
            self.assertEqual(agents.token_gate(self.gateway(per_day=cap).settings, self.d / "kernel", "a-1")[0], reached)
        raw = {"opencode": {"binary": "/b", "provider": "gw", "model": "m", "base_url": "https://g.invalid", "key_file": str(self.key),
                            "limits": {"per_call": 1, "per_run": 1, "per_day": 500}}}
        self.assertEqual(agents.token_status(self.d / "kernel", raw), "OpenCode used 240 tokens today (daily limit 500).")

    def test_a_new_day_starts_from_zero_but_a_run_does_not(self):
        self.ask(self.gateway(), self.json_usage())
        f = self.d / "kernel" / "state" / "tokens.json"
        f.write_text(json.dumps({**json.loads(f.read_text()), "day": "2020-01-01"}))
        self.assertEqual(agents.TokenLedger(self.d / "kernel").used("a-1"), (120, 0))
        self.assertGreater(agents.tomorrow(), time.time())
        self.assertLess(agents.tomorrow(), time.time() + 90_001)

    def test_a_broken_record_is_not_taken_for_zero(self):
        f = self.d / "kernel" / "state" / "tokens.json"
        gw = self.gateway()
        self.ask(gw, self.json_usage())
        for text in ("", "{", "[]", '{"day": "x"}'):
            f.write_text(text)
            with self.assertRaises(ConfigError):
                self.gateway()
            self.assertEqual(self.ask(gw, self.json_usage())[0].status, 429)

    def test_before_a_call_it_says_which_cap(self):
        self.ask(self.gateway(), self.json_usage())
        for limits, cap in (({}, ""), ({"per_run": 120}, "per_run"), ({"per_day": 120}, "per_day")):
            self.assertEqual(agents.token_gate(self.gateway(**limits).settings, self.d / "kernel", "a-1")[0], cap)

    def test_status_says_how_much_today(self):
        self.ask(self.gateway(), self.json_usage())
        raw = {"opencode": {"binary": "/b", "provider": "gw", "model": "m", "base_url": "https://g.invalid",
                            "key_file": str(self.key), "limits": {"per_call": 1, "per_run": 1, "per_day": 500}}}
        self.assertIn("used 120 tokens today (daily limit 500)", agents.token_status(self.d / "kernel", raw))
        raw["opencode"]["limits"]["per_day"] = 100
        self.assertIn("limit reached", agents.token_status(self.d / "kernel", raw))
        self.assertEqual(agents.token_status(self.d / "kernel", {}), "")

    def test_the_caps_and_an_https_gateway_must_be_written(self):
        good = {"binary": "/b", "provider": "gw", "model": "m", "base_url": "https://g.invalid/v1", "key_file": "/k",
                "limits": {"per_call": 1, "per_run": 1, "per_day": 1}}
        agents.opencode_settings(good)
        for change in ({"limits": {}}, {"limits": {**good["limits"], "per_day": 0}}, {"key_file": "k"},
                       {"limits": {**good["limits"], "per_run": True}}, {"base_url": "http://g.invalid"},
                       {"base_url": "https://u:p@g.invalid"}, {"base_url": "https://g.invalid?x"}, {"base_url": 3},
                       {"base_url": "https://g.invalid:x"}):
            with self.assertRaises(ConfigError):
                agents.opencode_settings({**good, **change})


if __name__ == "__main__":
    unittest.main()
