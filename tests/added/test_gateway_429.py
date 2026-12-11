"""模型网关自己说额度用完（#715）：连着回 429 时停成“额度用完”、到点续做，不空转到单次调用超时。

假网关是进程里的一个只回 429 的函数（和 tests/test_gateway.py 一样不碰套接字）；假 OpenCode 顶替的是
总控的 _run_sandboxed：像真的那样遇到 429 就一直重试，直到被内核结束。不联网、不起实例。"""

import json
import time
import unittest
from decimal import Decimal
from unittest import mock

from kernel import agents, gates, limits, supervisor, workflow_host
from tests.test_gateway import ASK, Case

SECRET = "acct-4471-someone@example.com"
RESET_AT = int(time.time()) + 7200
BODY = json.dumps({"error": {"message": f"usage limit reached for {SECRET}", "resets_at": RESET_AT}}).encode()


class Counting429(Case):
    def refuse(self, gw, times, *chunks, **headers):
        for _ in range(times):
            r, out = self.ask(gw, self.upstream(*(chunks or (BODY,)), status=429, **headers))
            self.assertEqual((r.status, out), (429, b"".join(chunks or (BODY,))))

    def test_in_a_row_it_stops_asking_and_says_when(self):
        gw = self.gateway()
        self.refuse(gw, agents.GATEWAY_REFUSALS - 1)
        self.assertEqual((gw.limited_until, gw.cut()), (0.0, False))
        self.refuse(gw, 1)
        self.assertEqual(gw.limited_until, RESET_AT)
        self.assertEqual(gw.reading()["resets_at"], RESET_AT)
        r, out = self.ask(gw, self.json_usage())
        self.assertEqual((r.status, len(self.sent)), (429, agents.GATEWAY_REFUSALS), "认定以后不再往网关发")
        self.assertIn("HTTP 429", gw.limited_text)
        self.assertIn(gw.limited_text, out.decode())
        self.assertNotIn(SECRET, gw.limited_text + out.decode())
        self.assertFalse(gw.cut())
        with mock.patch.object(agents, "AFTER_CAP_SECONDS", 0):
            self.assertTrue(gw.cut())
        self.assertEqual((gw.hit, agents.spent(gw.tokens)), ("", 0))

    def test_now_and_then_is_not_enough(self):
        gw = self.gateway()
        for _ in range(3):
            self.refuse(gw, agents.GATEWAY_REFUSALS - 1)
            self.assertEqual(self.ask(gw, self.json_usage())[0].status, 200)
        self.assertEqual((gw.limited_until, gw.limited_text, gw.reading()), (0.0, "", None))
        self.assertFalse(gw.cut())

    def test_without_a_time_it_waits_the_fixed_while(self):
        gw = self.gateway()
        before = time.time()
        self.refuse(gw, agents.GATEWAY_REFUSALS, b"quota exceeded")
        self.assertAlmostEqual(gw.limited_until, before + agents.GATEWAY_WAIT_SECONDS, delta=5)
        self.assertEqual(agents.GATEWAY_WAIT_SECONDS, 900)

    def test_where_the_time_is_read_from(self):
        now = 1_800_000_000.0
        http_date = "Fri, 15 Jan 2027 09:00:00 GMT"
        for headers, body, want in (
                ({"retry-after": "120"}, b"", now + 120),
                ({"retry-after": http_date}, b"", 1800003600.0),
                ({"x-ratelimit-reset-tokens": "6m0s"}, b"no json", now + 360),
                ({}, b'{"error": {"reset_at": 1800007200}}', 1800007200.0),
                ({}, b'{"resets_at": 1800007200000}', 1800007200.0),
                ({}, b'{"error": {"retry_after": 300.5}}', now + 300.5),
                ({}, b'{"error": {"message": "resets 2027-01-15 10:00:00"}}', 1800007200.0),
                ({}, b'{"reset": "2027-01-15T11:00:00+01:00"}', 1800007200.0),
                ({"retry-after": "1"}, b"", now + agents.GATEWAY_WAIT_RANGE[0]),
                ({"retry-after": "30"}, b'{"resets_at": 1800007200}', 1800007200.0),
                ({"retry-after": "-5"}, b'{"resets_at": 1700000000, "retry": true, "reset": null}', None),
                ({"retry-after": "soon"}, b'{"reset_in": "99999999999"}', None),
                ({"content-length": "120"}, b'[[[[{"usage": 120}]]]]', None)):
            with self.subTest(headers=headers, body=body):
                self.assertEqual(agents.reset_time(headers, body, now), want)

    def test_a_long_answer_still_arrives_whole(self):
        gw = self.gateway()
        chunks = [b"x" * 40_000, b"y" * 40_000, b"z" * 40_000]
        self.refuse(gw, 1, *chunks)


class OneRun(Case):
    """一次 Run：编排方案只说“叫动手方”，动手方是 OpenCode，网关只回 429。"""

    def setUp(self):
        super().setUp()
        self.k = supervisor.Kernel(self.d / "home")
        self.k.kernel_dir.mkdir(parents=True)
        opencode = {"binary": "/opt/oc/opencode", "provider": "gw", "model": "m", "base_url": "https://gateway.invalid/v1",
                    "key_file": str(self.key), "limits": {"per_call": 10**6, "per_run": 10**6, "per_day": 10**6}}
        self.k.real_config.write_text(json.dumps({
            "limits": {"per_attempt_usd": 5, "per_attempt_minutes": 10, "total_usd": 50}, "call_timeout_seconds": 20,
            "opencode": opencode}))
        self.cfg = limits.load(self.k.config_file)
        self.team = agents.Team.single(agents.OpenCodeAdapter(agents.opencode_settings(opencode)))
        ws = self.d / "home" / "work" / "a-0001"
        (ws / "impl").mkdir(parents=True)
        (ws / "review").mkdir()
        self.a = {"id": "a-0001", "number": 1, "request": "做", "status": "running", "reason": "", "spent_usd": "0",
                  "active_seconds": 0.0, "resumes": 0, "calls": [], "session_totals": {}, "history": [], "item": None,
                  "workspace": str(ws), "log_dir": str(self.k.runs_dir / "a-0001")}
        self.requests = 0
        step = ({"next": {"role": "implementer", "prompt": "照工作项做"}}, "")
        done = ({"done": {"ok": True, "summary": "做完了"}}, "")
        orchestrator = mock.patch.object(self.k, "_ask_orchestrator", side_effect=[step, step, done])
        orchestrator.start()
        self.addCleanup(orchestrator.stop)
        for target, name, value in ((workflow_host, "ensure_workspace", None), (workflow_host, "duplicate_of", None),
                                    (workflow_host, "done_gate", ""),
                                    (workflow_host, "pending_resume", None), (workflow_host, "check_before_call", ""),
                                    (workflow_host, "after_call", {}),
                                    (self.k, "catch_stop_signals", None), (self.k, "_needs_a_seat", False),
                                    (agents.Gateway, "start", None),  # 不碰套接字：假 OpenCode 直接叫 handle
                                    (self.k, "_run_sandboxed", None)):
            patch = mock.patch.object(target, name, return_value=value)
            if name == "_run_sandboxed":
                patch = mock.patch.object(target, name, side_effect=self.opencode)
            patch.start()
            self.addCleanup(patch.stop)
        patch = mock.patch.object(agents, "AFTER_CAP_SECONDS", 0.2)
        patch.start()
        self.addCleanup(patch.stop)

    def opencode(self, a, inst, argv, stdin, timeout, time_left, label, agent_login):
        """假 OpenCode：429 就重试，什么也不输出；内核不结束它，它就一直试到单次调用超时。"""
        self.assertIn(agents.GATEWAY_BOOT, argv)
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if time_left() <= 0:
                return "time_limit", "", -15
            reply = self.k.gateway.handle("POST", "/responses", ASK, self.gateway_says)
            b"".join(reply.chunks)
            reply.done()
            self.requests += 1
            if reply.status == 200:
                return "finished", self.answer, 0
            time.sleep(0.01)
        return "timeout", "", -15

    def events(self, kind):
        lines = (self.k.kernel_dir / "records" / "events.jsonl").read_text().splitlines()
        return [e for e in map(json.loads, lines) if e["event"] == kind]

    def test_it_stops_as_out_of_quota_and_goes_on_when_the_time_comes(self):
        self.gateway_says = self.upstream(BODY, status=429, **{"Retry-After": "30"})
        code, text = self.k._drive(self.a, self.cfg, self.team)
        a = self.k._attempt("a-0001")
        self.assertEqual((a["status"], a.get("stop_kind"), code), ("stopped", "plan", supervisor.EXIT_PAUSED), a["reason"])
        self.assertEqual(a["plan_wait"], {"program": "opencode", "until": RESET_AT})
        self.assertEqual([c["outcome"] for c in a["calls"]], ["quota"])
        self.assertEqual(len(self.sent), agents.GATEWAY_REFUSALS)
        for said in (a["reason"], text):
            self.assertIn("OpenCode 套餐额度用完了", said)
            self.assertIn("HTTP 429", said)
            self.assertIn("批准都保留", said)
        (marked,) = self.events("program_exhausted")
        self.assertEqual(marked["program"], "opencode")
        everything = (self.k.kernel_dir / "records" / "events.jsonl").read_text() + json.dumps(a, ensure_ascii=False)
        self.assertNotIn(SECRET, everything)
        self.assertNotIn("usage limit reached", everything)
        # 暂停派活，`sia status` 里那一段写明原因和恢复时间
        self.assertEqual(self.k._exhausted_until(), {"opencode": RESET_AT})
        self.assertEqual(gates.paused(self.k, self.cfg)["opencode"].kind, "quota")
        self.assertIn("OpenCode 报套餐额度用完了", self.k._gates_text())
        # 没到点：叫它也只会再停下等，不去碰网关。到点（在跑的 serve 按 plan_wait.until 续做同一个 Run）：照常做完。
        self.assertEqual(self.k._plan_gate(a, self.team, "implementer", self.cfg)[0], "wait")
        self.gateway_says = self.upstream(json.dumps({"output": [], "usage": {"input_tokens": 5, "output_tokens": 5}}).encode())
        finish = {"type": "step_finish", "sessionID": "ses_abcdefgh12345678", "part": {"reason": "stop", "tokens": {}}}
        self.answer = json.dumps({"type": "step_start", "sessionID": finish["sessionID"]}) + "\n" + json.dumps(finish)
        a.pop("stop_kind")
        a.pop("plan_wait")
        with mock.patch.object(supervisor.time, "time", return_value=RESET_AT + 1):
            self.assertEqual(self.k._exhausted_until(), {})
            code, _ = self.k._drive(a, self.cfg, self.team)
        a = self.k._attempt("a-0001")
        self.assertEqual((a["status"], code), ("succeeded", supervisor.EXIT_OK), a["reason"])
        self.assertEqual([c["outcome"] for c in a["calls"]], ["quota", "ok"])
        self.assertEqual(len(self.sent), agents.GATEWAY_REFUSALS + 1)

    def test_a_few_429_and_then_an_answer_is_an_ordinary_call(self):
        answers = [self.upstream(BODY, status=429)] * (agents.GATEWAY_REFUSALS - 1)
        answers.append(self.upstream(json.dumps({"output": [], "usage": {"input_tokens": 5, "output_tokens": 5}}).encode()))
        self.gateway_says = lambda *args: answers.pop(0)(*args)
        self.answer = ""
        ending, result, _, _ = self.k._call_agent(self.a, self.team, "implementer", "做", Decimal("1"), self.cfg, lambda: 1.0)
        self.assertEqual((ending, self.requests), ("error", agents.GATEWAY_REFUSALS), "空输出按 OpenCode 自己的报错算，不是额度")
        self.assertEqual((self.k.gateway.limited_until, self.k._exhausted_until()), (0.0, {}))
        self.assertIsNone(result.quota)


if __name__ == "__main__":
    unittest.main()
