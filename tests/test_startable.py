"""Can this program start now: every supplier answers the same way (agents.Unready), and the Kernel words its pauses
and refusals from that answer (agent supply, ADR-0017 addendum "one answer to whether a program can start").

python3 -m unittest tests.test_startable -v
"""

from __future__ import annotations

import json
import os
import tempfile
from contextlib import nullcontext
import time
import unittest
from decimal import Decimal
from pathlib import Path
from unittest import mock

from kernel import agents, launcher, limits, runs, step, supply, workflow_host
from kernel.supervisor import Kernel


class Case(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.d = Path(os.path.realpath(tmp.name))
        (self.d / "home" / "kernel").mkdir(parents=True)
        (self.d / "tools" / "bin").mkdir(parents=True)
        (self.d / "tools" / "bin" / "opencode").write_text("#!/bin/sh\n")
        key = self.d / "home" / "kernel" / "model.key"
        key.write_text("sk-test-model-key\n")
        key.chmod(0o600)
        self.opencode = {"binary": str(self.d / "tools" / "bin" / "opencode"), "provider": "gw", "model": "m",
                         "base_url": "https://gw.invalid/v1", "key_file": str(key),
                         "limits": {"per_call": 1000, "per_run": 2000, "per_day": 3000}}
        node, cli, data = self.d / "tools" / "bin" / "node", self.d / "tools" / "bin" / "mcode-cli.js", self.d / "mcode-data"
        node.write_text("")
        cli.write_text("")
        (data / "auth" / "prod" / "cn" / "mcode-public").mkdir(parents=True)
        (data / "auth" / "prod" / "cn" / "mcode-public" / "auth-state.json").write_text("{}")
        (data / "config.yaml").write_text("permission:\n  nativeDelete: true\n")
        native = self.d / "tools" / "bin" / "native"
        native.write_bytes(b"\xcf\xfa\xed\xfe" + b"\0" * 60)
        native.chmod(0o755)
        self.tools = dict.fromkeys(("cursor", "claude-code", "codex", "antigravity"), str(native))  # it stands for each of these programs
        self.addCleanup(launcher.use_tools, dict(launcher._tools))
        self.mcode = {"node": str(node), "cli": str(cli), "data_dir": str(data), "model": "minimax/MiniMax-M4"}

    def kernel(self, *programs: str, **extra) -> Kernel:
        raw = {"limits": {"per_attempt_usd": 5, "per_attempt_minutes": 60}, "opencode": self.opencode,
               "mcode": self.mcode, "sandbox_read": [str(self.d / "tools")],
               "agent": {"slots": [{"implementer": p, "reviewer": p} for p in programs]}, **extra}
        (self.d / "home" / "kernel" / "config.json").write_text(json.dumps(raw))
        return Kernel(self.d / "home")

    def store_codex_login(self, k: Kernel) -> None:
        k.login_dir("codex").mkdir(exist_ok=True)
        (k.login_dir("codex") / "auth.json").write_text("{}")


class EverySupplierAnswersTheSameQuestion(Case):
    def test_set_up_and_logged_in_every_program_can_start(self):
        # Cursor's program and Antigravity's are native builds the sandbox may read where they are hidden, and their sections name the
        # model endpoint and the key file (this folder is in the system's temporary directory, which the sandbox hides).
        relayed = {"base_url": "https://gw.invalid/v1", "key_file": str(self.d / "home" / "kernel" / "model.key"),
                  "limits": {"per_call": 1000, "per_run": 2000, "per_day": 3000}}
        launcher.use_tools(self.tools)  # the Kernel config's tools, which startable reads the same way
        for name in supply.PROGRAMS:
            # MiniMax Code's programs are named in its section and must be where the sandbox reads them: this folder is
            # in the system's temporary directory, which the sandbox hides. Cursor and Antigravity want the other way round: their
            # key file must be hidden from the sandbox.
            hidden = {"mcode": False, "cursor": True, "antigravity": True}.get(name)
            readable = mock.patch.object(launcher, "hidden", lambda path, hidden=hidden: hidden) \
                if hidden is not None else nullcontext()
            with self.subTest(name), readable, \
                    mock.patch.object(launcher, "SYSTEM", "linux" if "opencode" in name else "darwin"):
                k = self.kernel(name, **({name: relayed} if hidden else {}))
                self.store_codex_login(k)
                adapter = agents.from_config(k.config.checked().agent).adapters[name]
                self.assertIsNone(adapter.unready(k))
                self.assertIsNone(adapter.capped(k, "a-0001"))

    def test_codex_without_its_own_login_says_how_to_log_in_and_sia_does_not_start(self):
        # Codex runs on a Mac only, where this temporary folder is hidden from the sandbox.
        mac = mock.patch.multiple(launcher, SYSTEM="darwin", READ_DENY_ROOTS=(*launcher.READ_DENY_ROOTS, str(self.d)))
        mac.start()
        self.addCleanup(mac.stop)
        k = self.kernel("fake", "codex", tools=self.tools)
        launcher.use_tools(self.tools)
        unready = agents.CodexAdapter().unready(k)
        self.assertEqual((unready.why, unready.until), ("SIA's own Codex login is not stored yet", None))
        self.assertIn(f"CODEX_HOME={k.login_dir('codex')}", unready.fix)
        with mock.patch.object(launcher, "verify_plugin_copies", lambda: None), \
                self.assertRaises(limits.ConfigError) as refused:
            k.config.startable(k)
        self.assertEqual(str(refused.exception), f"SIA did not start: {unready.why}. {unready.fix}")

    def test_opencode_set_up_wrong_does_not_start(self):
        k = self.kernel("opencode")
        with mock.patch.object(launcher, "SYSTEM", "darwin"):
            adapter = agents.from_config(k.config.checked().agent).adapters["opencode"]
            self.assertIn("Linux", adapter.unready(k).why)
        with mock.patch.object(launcher, "SYSTEM", "linux"):
            (self.d / "tools" / "bin" / "opencode").unlink()
            self.assertIn("Cannot find the OpenCode program", adapter.unready(k).why)


class BeforeEachCall(Case):
    """step.gate_before_call: the gate's answer becomes the Run's pause, the same words for every cap."""

    def pause(self, program: str, used: int = 0, calls: int = 0, **extra) -> runs.Paused:
        with mock.patch.object(launcher, "SYSTEM", "linux"):
            k = self.kernel(program, **extra)
            if used:
                agents.TokenLedger(k.kernel_dir).add("a-0001", used)
            a = {"id": "a-0001", "programs": {"implementer": program, "reviewer": program}, "slot": 0,
                 "calls": [{"program": program, "role": "implementer"}] * calls}
            k.record.event = lambda *x, **kw: None
            with mock.patch.object(step, "_reserve", lambda *x: Decimal("1")), \
                    mock.patch.object(workflow_host, "check_before_call", lambda *x: ""), \
                    mock.patch.object(step, "_needs_a_seat", lambda *x: False):
                return step.gate_before_call(k, a, {"role": "implementer", "prompt": "x"}, k.config.checked(),
                                             agents.from_config(k.config.checked().agent), lambda: 5)

    def test_a_cap_of_this_run_waits_for_a_person_to_raise_it(self):
        p = self.pause("opencode", used=2500)
        self.assertEqual(p.status, "limit_reached")
        self.assertIn("opencode.limits.per_run", p.reason)
        self.assertTrue(p.reason.endswith("To carry on, raise this limit in the Kernel config first, then run `sia resume`."), p.reason)

    def test_a_daily_cap_waits_until_midnight(self):
        p = self.pause("opencode", used=3500)
        self.assertEqual((p.stop_kind, p.plan_wait["program"]), ("plan", "opencode"))
        self.assertGreater(p.plan_wait["until"], time.time())

    def test_the_plan_limit_of_an_attempt_names_plan_limits(self):
        p = self.pause("fake-codex", calls=2, plan_limits={"codex": {"per_attempt_calls": 2}})
        self.assertEqual(p.status, "limit_reached")
        self.assertTrue(p.reason.endswith("To carry on, raise plan_limits in the Kernel config first, then run `sia resume`."), p.reason)


if __name__ == "__main__":
    unittest.main()
