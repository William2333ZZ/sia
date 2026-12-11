"""模型网关自己说额度用完（#715）：连着回 429 就停下等恢复，不让 OpenCode 空转到单次调用超时。

外层沙箱里连本机的套接字都不许开，所以假网关不是一个真的服务：替换掉往上游发请求的那个调用（Gateway.upstream），
它只回 429。假的 OpenCode 替换掉 _run_sandboxed：像真的那样不报错、一直重试，直到内核结束它。
"""

import json
import time
import unittest
from decimal import Decimal
from email.utils import formatdate
from unittest import mock

from kernel import agents, limits, plan_usage, supervisor
from tests.test_gateway import ASK, KEY, USAGE, Case
from tests.test_opencode import ev, finish

SECRET = "acct-9f3k-someone@example.invalid"
BODY = json.dumps({"error": {"message": f"usage limit reached for {SECRET}", "code": "quota_exceeded"}}).encode()


class Refusals(Case):
    def refuse(self, gw, body=BODY, **headers):
        return self.ask(gw, self.upstream(body, status=429, **headers))

    def stopped(self, body=BODY, **headers):
        gw = self.gateway()
        with mock.patch.object(agents, "UPSTREAM_SECONDS", 0):
            for _ in range(agents.UPSTREAM_REFUSALS):
                self.assertEqual((gw.wait_until, gw.refusal()), (0.0, None))
                self.refuse(gw, body, **headers)
        self.assertEqual(gw.refusal()["resets_at"], gw.wait_until)
        self.assertEqual(gw.hit, "", "不是词元到顶：总控不按“明天”等")
        return gw

    def test_refusals_that_go_on_stop_the_forwarding(self):
        gw = self.stopped()
        r, out = self.ask(gw, self.json_usage())
        self.assertEqual((r.status, len(self.sent)), (429, agents.UPSTREAM_REFUSALS), "到这里就不再往网关发了")
        self.assertIn("HTTP 429", out.decode())
        self.assertFalse(gw.cut())
        with mock.patch.object(agents, "AFTER_CAP_SECONDS", 0):
            self.assertTrue(gw.cut())
        self.assertEqual(agents.spent(gw.tokens), 0, "网关没答应的不算词元")
        self.assertTrue(plan_usage.exhausted(gw.refusal()))

    def test_what_the_gateway_said_is_not_kept(self):
        gw = self.stopped(**{"Retry-After": "1800"})
        self.assertIn("HTTP 429", gw.hit_text)
        for word in (SECRET, "acct", "quota_exceeded", "usage limit"):
            self.assertNotIn(word, gw.hit_text + json.dumps(gw.refusal()))

    def test_one_refusal_and_then_an_answer_does_not_pause(self):
        gw = self.gateway()
        with mock.patch.object(agents, "UPSTREAM_SECONDS", 0):
            for _ in range(4):
                for _ in range(agents.UPSTREAM_REFUSALS - 1):
                    self.refuse(gw, **{"Retry-After": "1800"})
                self.assertEqual(self.ask(gw, self.json_usage())[0].status, 200)
        self.assertEqual((gw.hit, gw.refused, gw.told, gw.wait_until), ("", 0, 0.0, 0.0))

    def test_several_refused_at_the_same_moment_do_not_pause(self):
        gw = self.gateway()
        for _ in range(agents.UPSTREAM_REFUSALS * 3):
            self.refuse(gw)
        self.assertEqual(gw.wait_until, 0.0, "头尾没隔够时间：是同时发出的几条一起被拒")
        self.assertEqual(self.ask(gw, self.json_usage())[0].status, 200)

    def test_other_errors_are_not_counted(self):
        gw = self.gateway()
        with mock.patch.object(agents, "UPSTREAM_SECONDS", 0):
            for status in (500, 503, 401, 400) * 3:
                self.ask(gw, self.upstream(b"no", status=status))
        self.assertEqual((gw.wait_until, gw.cut()), (0.0, False))

    def test_the_time_it_gives_is_used(self):
        now = time.time()
        stamp = time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(now + 7200))
        east = time.strftime("%Y-%m-%d %H:%M:%S.250+08:00", time.gmtime(now + 7200 + 8 * 3600))
        for said, wait in (
                ({"headers": {"Retry-After": "1800"}}, 1800),
                ({"headers": {"Retry-After": formatdate(now + 5400, usegmt=True)}}, 5400),
                ({"body": json.dumps({"error": {"message": f"limit reached, resets at {stamp}Z"}})}, 7200),
                ({"body": json.dumps({"error": {"message": f"resets at {stamp}"}})}, 7200),
                ({"body": json.dumps({"error": {"message": f"resets at {east}"}})}, 7200),
                ({"body": json.dumps({"error": {"resets_at": int(now) + 9000}})}, 9000),
                ({"body": json.dumps({"error": {"reset_time_ms": (int(now) + 9000) * 1000}})}, 9000),
                ({"body": json.dumps({"retry_after": 2400})}, 2400),
                ({"headers": {"Retry-After": "600"}, "body": json.dumps({"resets_at": int(now) + 9000})}, 9000)):
            with self.subTest(said):
                gw = self.stopped(said.get("body", "{}").encode(), **said.get("headers", {}))
                self.assertAlmostEqual(gw.wait_until - now, wait, delta=30)
                self.assertIn("按它说的", gw.hit_text)

    def test_a_time_too_near_waits_the_shortest_wait(self):
        gw = self.stopped(**{"Retry-After": "2"})
        self.assertAlmostEqual(gw.wait_until - time.time(), agents.UPSTREAM_WAIT[0], delta=30)

    def test_without_a_time_it_waits_the_fixed_wait(self):
        far = int(time.time()) + agents.UPSTREAM_WAIT[1] * 2
        for body, headers in ((BODY, {}), (b"\xff\xfe not json", {"Retry-After": "soon"}), (b"", {"Retry-After": "-5"}),
                              (json.dumps({"resets_at": far, "reset": "2001-01-01T00:00:00Z"}).encode(), {})):
            with self.subTest(body):
                gw = self.stopped(body, **headers)
                self.assertAlmostEqual(gw.wait_until - time.time(), agents.UPSTREAM_RETRY, delta=30)
                self.assertIn("没说", gw.hit_text)

    def test_a_long_refusal_is_only_read_at_its_start(self):
        late = json.dumps({"resets_at": int(time.time()) + 9000}).encode()
        gw = self.stopped(b" " * agents.REFUSAL_BODY + late)
        self.assertAlmostEqual(gw.wait_until - time.time(), agents.UPSTREAM_RETRY, delta=30)
        _, out = self.ask(self.gateway(), self.upstream(b" " * agents.REFUSAL_BODY, late, status=429))
        self.assertEqual(len(out), agents.REFUSAL_BODY + len(late), "照样原样转给程序")


class OneCall(Case):
    """经总控走一次调用（_call_agent）。它之后停下 Run 的那一段在 _drive 里，这里起不了整个 Run，照它的做法接着做。"""

    answers = ()  # 假网关头几次的答复；用完以后一律 429

    def setUp(self):
        super().setUp()
        self.home = self.d / "home"
        (self.home / "kernel").mkdir(parents=True)
        (self.d / "ws" / "impl").mkdir(parents=True)
        (self.d / "ws" / "review").mkdir()
        opencode = {"binary": "/opt/oc/opencode", "provider": "gw", "model": "m", "base_url": "https://gateway.invalid/v1",
                    "key_file": str(self.key), "limits": {"per_call": 10**6, "per_run": 10**6, "per_day": 10**6}}
        config = self.home / "kernel" / "config.json"
        config.write_text(json.dumps({"limits": {"per_attempt_usd": 1, "per_attempt_minutes": 5, "total_usd": 1},
                                      "agent": {"adapter": "opencode"}, "opencode": opencode}))
        self.k = supervisor.Kernel(self.home)
        self.cfg = limits.load(config)
        self.team = agents.from_config(self.cfg.agent)
        self.a = {"id": "a-0001", "workspace": str(self.d / "ws"), "history": []}
        self.asked = []
        for where, name, value in (
                (agents, "UPSTREAM_SECONDS", 0), (agents, "AFTER_CAP_SECONDS", 0),
                (agents.Gateway, "start", lambda gw, path: None), (agents.Gateway, "stop", lambda gw: None),
                (agents.Gateway, "upstream", self.fake_gateway), (self.k, "_run_sandboxed", self.fake_opencode)):
            patch = mock.patch.object(where, name, value)
            patch.start()
            self.addCleanup(patch.stop)

    def fake_gateway(self, path, headers, body):
        self.assertEqual(headers["Authorization"], f"Bearer {KEY}")
        n = len(self.asked)
        self.asked.append(path)
        if n < len(self.answers) and self.answers[n] == 200:
            return 200, {"Content-Type": "application/json"}, iter([json.dumps({"output": [], "usage": USAGE}).encode()])
        return 429, {"Content-Type": "application/json", "Retry-After": "1800"}, iter([BODY])

    def fake_opencode(self, a, inst, argv, stdin, timeout, time_left, label, agent_login):
        """像真的 OpenCode：被拒了不报错，接着重试；网关答应了就做完。内核说时间到了（time_left）才被结束。"""
        gw = self.k.gateway
        for _ in range(50):
            if time_left() <= 0:
                return "time_limit", "", -15
            r = gw.handle("POST", "/responses", ASK, gw.upstream)
            b"".join(r.chunks)
            r.done()
            if r.status == 200:
                return "finished", "\n".join((ev("step_start"), ev("text", text="做完了"), finish())), 0
        return "timeout", "", -15  # 没人结束它：空转到单次调用超时，Run 按失败收尾（改之前就是这样）

    def call(self):
        return self.k._call_agent(self.a, self.team, "implementer", "做首页", Decimal("1"), self.cfg, lambda: 100.0)

    def everything_written(self):
        return b"\n".join(f.read_bytes() for f in self.home.rglob("*") if f.is_file())

    def test_a_gateway_that_only_refuses_stops_the_run_as_out_of_quota_and_it_carries_on_when_due(self):
        started = time.time()
        ending, result, _, _ = self.call()
        self.assertEqual(ending, "quota", "不是 timeout：Run 停下等额度，不按失败收尾")
        self.assertEqual(len(self.asked), agents.UPSTREAM_REFUSALS)
        self.assertIn("HTTP 429", result.output)
        # _drive 对 quota 的做法：转发没有撞词元上限（hit 是空的）时，恢复时间取这次调用的读数。
        self.assertEqual(self.k.gateway.hit, "")
        until = result.quota["after"]["resets_at"]
        self.assertAlmostEqual(until - started, 1800, delta=30)
        self.k._mark_exhausted("opencode", self.a, result.output, until)
        # 暂停派活：这一家记成额度用完，下一次调用之前就拦住，等到同一个时间。
        self.assertEqual(self.k._exhausted_until(), {"opencode": until})
        gate = self.k._plan_gate(self.a, self.team, "implementer", self.cfg)
        self.assertEqual((gate[0], gate[2], gate[3]), ("wait", until, "opencode"))
        # 记录里只有状态码和时间，没有网关的原话。
        written = self.everything_written()
        self.assertIn(b"program_exhausted", written)
        self.assertIn(b"HTTP 429", written)
        for word in (SECRET, "quota_exceeded", "usage limit", KEY):
            self.assertNotIn(word.encode(), written + result.output.encode() + json.dumps(result.quota).encode())
        # 到点：这一家不再挡着（停下的 Run 由 kernel/parallel.py 按 plan_wait 里的这个时间续做）。
        with mock.patch.object(time, "time", return_value=until + 1):
            self.assertEqual(self.k._exhausted_until(), {})
            self.assertIsNone(self.k._plan_gate(self.a, self.team, "implementer", self.cfg))

    def test_a_refusal_now_and_then_does_not_stop_it(self):
        self.answers = (429, 429, 200)
        ending, result, _, _ = self.call()
        self.assertEqual((ending, result.output, result.quota), ("ok", "做完了", None))
        self.assertEqual((self.k.gateway.wait_until, len(self.asked)), (0.0, 3))
        self.assertEqual(self.k._exhausted_until(), {})
        self.assertNotIn(SECRET.encode(), self.everything_written())


if __name__ == "__main__":
    unittest.main()
