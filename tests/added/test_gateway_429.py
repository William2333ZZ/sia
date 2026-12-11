"""OpenCode：模型网关自己说额度用完（HTTP 429，#715）。认出来、停成“额度用完”、到点再试；偶尔一次不算。

假网关是进程里的一个只回 429 的函数：这里的测试在外层沙箱里跑，那里连本机的套接字都不许开。
沙箱里的 OpenCode 也是假的（替掉 Kernel._run_sandboxed）：像真的那样一直重试，直到内核叫它停。
"""
import json
import time
import types
import unittest
from datetime import datetime, timezone
from decimal import Decimal
from email.utils import formatdate
from unittest import mock

from kernel import agents, launcher, plan_usage, supervisor
from tests.test_gateway import ASK, Case

SECRET = "acct-4242-secret"
NOW = 1_800_000_000.0


class FakeGateway:
    """只回 429 的假网关；fine_after 次以后恢复正常。"""

    def __init__(self, fine_after=None, **headers):
        self.body = json.dumps({"error": {"message": f"usage quota exhausted for {SECRET}"}}).encode()
        self.fine_after, self.headers, self.asked = fine_after, headers, 0

    def send(self, path, headers, body):
        self.asked += 1
        if self.fine_after is not None and self.asked > self.fine_after:
            return 200, {"Content-Type": "application/json"}, iter([b'{"usage": {"input_tokens": 5, "output_tokens": 1}}'])
        return 429, {"Content-Type": "application/json", **self.headers}, iter([self.body])


class Counting(Case):
    def test_three_in_a_row_end_the_call(self):
        gw, fake = self.gateway(), FakeGateway(**{"Retry-After": "1800"})
        for _ in range(2):
            self.assertIn(SECRET, self.ask(gw, fake.send)[1].decode(), "实例照样收到网关的原话")
            self.assertFalse(gw.cut())
        self.ask(gw, fake.send)
        self.assertTrue(gw.cut(), "不用再等：程序只会接着重试")
        self.assertEqual((gw.hit, gw.refused), ("", 3))
        self.assertEqual(gw.reading["status"], "rejected")
        self.assertAlmostEqual(gw.reading["resets_at"], time.time() + 1800, delta=30)
        self.assertTrue(plan_usage.exhausted(gw.reading))
        self.assertIn("HTTP 429", gw.hit_text)
        self.assertIn("它写的重置时间", gw.hit_text)
        self.assertNotIn(SECRET, gw.hit_text + json.dumps(gw.reading), "正文不留")
        self.assertEqual(agents.TokenLedger(self.d / "kernel").used("a-1"), (0, 0), "网关没答应的不算词元")

    def test_a_429_now_and_then_does_not_pause(self):
        gw = self.gateway()
        for status in (429, 200, 429, 429, 200, 429, 429, 500, 429):
            self.ask(gw, self.upstream(b"{}", status=status))
        self.assertEqual((gw.reading, gw.refused, gw.streak, gw.cut()), (None, 6, 1, False))

    def test_without_a_reset_time_it_waits_the_fixed_hour(self):
        gw, fake = self.gateway(), FakeGateway()
        for _ in range(3):
            self.ask(gw, fake.send)
        self.assertAlmostEqual(gw.reading["resets_at"], time.time() + agents.REFUSED_RETRY_SECONDS, delta=30)
        self.assertEqual(agents.REFUSED_RETRY_SECONDS, supervisor.Kernel.EXHAUSTED_HOURS * 3600)
        self.assertIn("没读出重置时间", gw.hit_text)


class ResetTime(unittest.TestCase):
    def read(self, body=b"", **headers):
        body = body if isinstance(body, bytes) else json.dumps(body).encode()
        return agents.reset_time({k.lower(): v for k, v in headers.items()}, body, NOW)

    def test_the_header(self):
        self.assertEqual(self.read(**{"Retry-After": "7200"}), NOW + 7200)
        self.assertEqual(self.read(**{"Retry-After": formatdate(NOW + 900, usegmt=True)}), NOW + 900)
        self.assertEqual(self.read({"reset_at": NOW + 50_000}, **{"Retry-After": "7200"}), NOW + 7200, "头在先")
        self.assertEqual(self.read(**{"Retry-After": "2"}), NOW + agents.REFUSED_WAIT[0], "太近的按下限等")

    def test_the_body(self):
        iso = datetime.fromtimestamp(NOW + 5400, timezone.utc)
        for body, want in (({"error": {"message": "quota", "resets_at": int(NOW) + 3600}}, NOW + 3600),
                           ({"error": {"reset_time_ms": (NOW + 3600) * 1000}}, NOW + 3600),
                           ({"error": {"retry_after": 600}}, NOW + 600),
                           ({"error": {"retry_after_ms": "600000"}}, NOW + 600),
                           ({"details": [{"quotaResetDelay": "x", "retryDelay": 300}]}, NOW + 300),
                           ({"error": {"message": f"Quota used up. Resets at {iso:%Y-%m-%dT%H:%M:%SZ}."}}, NOW + 5400),
                           (f"limit reached, back at {iso:%Y-%m-%d %H:%M:%S} UTC".encode(), NOW + 5400),
                           (f"<html>{iso:%Y-%m-%d %H:%M:%S.123456+00:00}</html>".encode(), NOW + 5400)):
            with self.subTest(body=body):
                self.assertEqual(self.read(body), want)

    def test_what_cannot_be_right_is_not_used(self):
        for body, headers in ((b"", {}), (b"\xff\xfe{", {}), ({"error": {"message": "no more", "code": 429}}, {}),
                              ({"reset_at": NOW - 5}, {}), ({"reset_at": NOW + 30 * 86400}, {}), ({"reset_at": True}, {}),
                              (b"since 2020-01-01T00:00:00Z", {}), (b"9999-99-99T99:99:99Z", {}),
                              (b"", {"Retry-After": "soon"}), (b"", {"Retry-After": "0"})):
            with self.subTest(body=body, headers=headers):
                self.assertIsNone(self.read(body, **headers))


class OneCall(Case):
    """内核这一头（Kernel._call_agent）：这次调用的结局是“额度用完”，带着重置时间，不是超时。"""

    def setUp(self):
        super().setUp()
        home = self.d / "home"
        (home / "kernel").mkdir(parents=True)
        opencode = {"binary": "/b", "provider": "gw", "model": "m", "base_url": "https://gateway.invalid/v1",
                    "key_file": str(self.key), "limits": {"per_call": 10**6, "per_run": 10**6, "per_day": 10**6}}
        (home / "kernel" / "config.json").write_text(json.dumps({"opencode": opencode}))
        self.k = supervisor.Kernel(home)
        self.adapter = agents.OpenCodeAdapter(agents.opencode_settings(opencode))
        self.a = {"id": "a-0001", "programs": {"implementer": "opencode", "reviewer": "opencode"}}
        self.inst = launcher.Instance("implementer", self.d / "attempt", self.d / "state", "opencode")

    def call(self, fake, asks=50):
        """一次调用。假 OpenCode 一直重试，问够 asks 次还没人叫停，就像那次事故一样拖到单次调用超时。"""
        def opencode(k, a, inst, argv, stdin, timeout, time_left, label, agent_login):
            for _ in range(asks):
                if time_left() <= 0:
                    return "time_limit", "", -15
                reply = k.gateway.handle("POST", "/responses", ASK, fake.send)
                b"".join(reply.chunks)
                reply.done()
                if reply.status == 200:
                    step = {"type": "step_finish", "sessionID": "ses_1", "part": {"reason": "stop"}}
                    return "finished", json.dumps(step), 0
            return "timeout", "", -9

        cfg = types.SimpleNamespace(call_timeout_seconds=2400)
        with mock.patch.object(agents.Gateway, "start", lambda gw, path: None), \
                mock.patch.object(supervisor.Kernel, "_new_instance", lambda *_: self.inst), \
                mock.patch.object(supervisor.Kernel, "_run_sandboxed", opencode):
            kind, result, _, _ = self.k._call_agent(self.a, self.adapter, "implementer", "做点事", Decimal("1"), cfg, lambda: 600.0)
        return kind, result

    def events(self, kind):
        lines = self.k.record.events_file.read_text().splitlines()
        return [e for e in map(json.loads, lines) if e["event"] == kind]

    def test_it_ends_as_quota_with_the_reset_time_not_as_a_timeout(self):
        fake = FakeGateway(**{"Retry-After": "1800"})
        kind, result = self.call(fake)
        self.assertEqual((kind, fake.asked), ("quota", 3))
        until = result.quota["after"]["resets_at"]
        self.assertAlmostEqual(until, time.time() + 1800, delta=30)
        self.assertIn("HTTP 429", result.output)
        # Kernel._drive 对结局 quota 的 Run：转发自己数的上限没到（hit 是空的），就停成 stop_kind plan、等到读数里的
        # resets_at，这期间不给这一家派活；到点由派活进程续做（kernel/parallel.py）。那一段没有改，这里只核对它读的东西。
        self.assertEqual(self.k.gateway.hit, "")
        (refused,) = self.events("gateway_refused")
        self.assertEqual((refused["status"], refused["times"], refused["exhausted"], refused["until"]), (429, 3, True, until))
        # sia status 的套餐用量一行写明是网关的额度、什么时候重置
        self.assertIn("OpenCode 网关额度用了 100%", plan_usage.status_line(self.k.kernel_dir))
        self.assertNotIn(SECRET, self.k.record.events_file.read_text())
        self.assertNotIn(SECRET, (self.k.kernel_dir / "state" / "plan.json").read_text())
        self.assertNotIn(SECRET, result.output)
        # 到点续做：网关好了，同一个 Run 的下一次调用照常做完
        self.assertEqual(self.call(FakeGateway(fine_after=0))[0], "ok")
        self.assertIsNone(self.k.gateway.reading)

    def test_still_refused_when_the_time_comes_it_waits_again(self):
        for _ in range(2):
            kind, result = self.call(FakeGateway())
            self.assertEqual(kind, "quota")
            self.assertAlmostEqual(result.quota["after"]["resets_at"], time.time() + agents.REFUSED_RETRY_SECONDS, delta=30)

    def test_one_429_then_fine_is_only_written_down(self):
        fake = FakeGateway(fine_after=1)
        kind, result = self.call(fake)
        self.assertEqual((kind, fake.asked, result.quota), ("ok", 2, None))
        (refused,) = self.events("gateway_refused")
        self.assertEqual((refused["times"], refused["exhausted"], refused["until"]), (1, False, None))
        self.assertEqual(plan_usage.latest(self.k.kernel_dir), {})

    def test_a_call_that_never_sees_a_429_writes_no_such_event(self):
        self.assertEqual(self.call(FakeGateway(fine_after=0))[0], "ok")
        self.assertEqual(self.events("gateway_refused"), [])


if __name__ == "__main__":
    unittest.main()
