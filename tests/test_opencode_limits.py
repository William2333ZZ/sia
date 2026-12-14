"""可取消 Run/每日词元上限，计量和单次上限继续有效。"""

import json
import sys
import tempfile
import unittest
from pathlib import Path


@unittest.skipUnless(sys.platform in ("linux", "darwin"), "SIA 内核需要 Unix 文件锁")
class OptionalTokenLimits(unittest.TestCase):
    def setUp(self):
        from kernel import agents
        self.agents = agents
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.key = self.root / "key"
        self.key.write_text("test-key-0123456789")
        self.key.chmod(0o600)
        self.raw = {"binary": "/opt/opencode/bin/opencode", "provider": "test", "model": "test-model",
                    "base_url": "https://example.invalid/v1", "key_file": str(self.key),
                    "limits": {"per_call": 10, "per_run": None, "per_day": None}}

    def test_null_is_explicit_and_only_allowed_for_run_and_day(self):
        from kernel.limits import ConfigError
        self.assertIsNone(self.agents.opencode_settings(self.raw).limits["per_day"])
        for change in ({"per_call": None}, {"per_run": 0}, {"per_day": True}):
            raw = {**self.raw, "limits": {**self.raw["limits"], **change}}
            with self.assertRaises(ConfigError):
                self.agents.opencode_settings(raw)

    def test_missing_limits_still_rejected(self):
        from kernel.limits import ConfigError
        for field in ("per_run", "per_day"):
            limits = dict(self.raw["limits"])
            del limits[field]
            with self.assertRaises(ConfigError):
                self.agents.opencode_settings({**self.raw, "limits": limits})

    def test_unlimited_totals_still_count_usage_and_show_status(self):
        settings = self.agents.opencode_settings(self.raw)
        ledger = self.agents.TokenLedger(self.root)
        ledger.add("run", 2000000)
        self.assertEqual(self.agents.token_gate(settings, self.root, "run"), ("", ""))
        self.assertEqual(ledger.used("run"), (2000000, 2000000))
        self.assertIn("no daily token limit", self.agents.token_status(self.root, {"opencode": self.raw}))

    def test_per_call_limit_survives_unlimited_totals(self):
        settings = self.agents.opencode_settings(self.raw)
        self.agents.TokenLedger(self.root).add("run", 2000000)
        gateway = self.agents.Gateway(settings, self.root, "run")

        def send(*args):
            body = json.dumps({"usage": {"prompt_tokens": 8, "completion_tokens": 3}}).encode()
            return 200, {"Content-Type": "application/json"}, iter([body])

        reply = gateway.handle("POST", "/chat/completions", b"{}", send)
        self.assertEqual(reply.status, 200)
        list(reply.chunks)
        reply.done()
        self.assertEqual(gateway.handle("POST", "/chat/completions", b"{}", send).status, 429)
        self.assertEqual(gateway.hit, "per_call")
