"""Cursor (cursor-agent) as an agent program: reading its result line, its settings and whether it can start, its
command line and launch, and its plan limit. No sandbox and no network here: a fake key and a fake endpoint only."""

import dataclasses
import json
import os
import sys
import tempfile
import time
import unittest
from decimal import Decimal
from pathlib import Path
from unittest import mock

from kernel import agents, launcher, limits, plan_usage, supply
from kernel.limits import ConfigError

SID = "3f1c0b6e-2a44-4d8f-9c1b-7e5a6d0f1234"
LIMITS = {"per_call": 1, "per_run": 2, "per_day": 3}
CONFIG = ('[model.minimax-m4]\nmodel = "MiniMax-M4"\nbase_url = "http://127.0.0.1:8765"\napi_key = "not-a-key"\n'
          'api_backend = "chat_completions"\ncontext_window = 1000000\n')


def stream(*events) -> str:
    return "\n".join(json.dumps(e) for e in events)


def init() -> dict:
    return {"type": "system", "subtype": "init", "apiKeySource": "env", "cwd": "/w", "session_id": SID,
            "model": "minimax-m4", "permissionMode": "bypassPermissions"}


def result(**fields) -> dict:
    return {"type": "result", "subtype": "success", "duration_ms": 5, "duration_api_ms": 4, "is_error": False,
            "result": "done", "session_id": SID, "request_id": "r1",
            "usage": {"inputTokens": 100, "outputTokens": 10, "cacheReadTokens": 30, "cacheWriteTokens": 5}, **fields}


class Reading(unittest.TestCase):
    def test_a_normal_answer(self):
        out = agents.cursor_outcome(stream(init(), {"type": "assistant", "message": {"content": "x"}}, result()), 0)
        self.assertEqual((out.ok, out.output, out.session_id, out.model), (True, "done", SID, ""))
        self.assertEqual(out.tokens, {"input": 100, "cache_read": 30, "cache_write": 5, "output": 10})
        self.assertIsNone(out.reading)

    def test_the_last_result_line_counts_and_junk_is_skipped(self):
        out = agents.cursor_outcome(stream("not JSON", init(), result(result="first"), "[1]", result(result="last")), 0)
        self.assertEqual((out.ok, out.output), (True, "last"))

    def test_what_it_does_not_print_is_not_invented(self):
        out = agents.cursor_outcome(stream(init(), result()), 0)  # no total_cost_usd and no modelUsage in the line
        self.assertIsNone(out.session_total_usd)
        self.assertEqual(out.model, "")
        self.assertEqual(agents.cursor_outcome(stream(result(usage={"outputTokens": 7})), 0).tokens, {"output": 7})
        self.assertIsNone(agents.cursor_outcome(stream(result(usage=None)), 0).tokens)

    def test_with_no_result_line_the_call_failed(self):
        out = agents.cursor_outcome(stream(init(), {"type": "assistant"}), 1)
        self.assertEqual((out.ok, out.session_total_usd, out.session_id, out.stop), (False, None, SID, None))
        self.assertIn("no result", out.output)
        self.assertEqual(agents.cursor_outcome("", 1).session_id, "")

    def test_an_error_result_or_an_exit_code_is_not_a_call_that_went_through(self):
        self.assertFalse(agents.cursor_outcome(stream(result()), 1).ok)
        failed = agents.cursor_outcome(stream(result(is_error=True, result="Error: Internal error")), 0)
        self.assertEqual((failed.ok, failed.error), (False, "Error: Internal error"))


class Settings(unittest.TestCase):
    GOOD = {"base_url": "https://gw.invalid/v1", "key_file": "/keys/model.key", "limits": LIMITS}
    AGENT = {"slots": [{"implementer": "cursor", "reviewer": "cursor"}]}

    def test_the_program_table(self):
        p = supply.program("cursor")
        self.assertEqual((p.family, p.plain, p.family_plain, p.dollars, p.linux, p.limits_tools, p.settings, p.command,
                          p.known, p.login, p.egress), ("cursor", "Cursor", "MiniMax", False, "no", False, "cursor",
                          "cursor-agent", ("~/.local/bin/cursor-agent",), "", ()))
        self.assertEqual(launcher.checked_tools({"cursor": "/usr/bin/true"}), {"cursor": "/usr/bin/true"})

    def test_the_section_at_the_top_of_the_config_reaches_the_team(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "config.json"
            f.write_text(json.dumps({"limits": {"per_attempt_usd": 1, "per_attempt_minutes": 1},
                                     "agent": {"slots": [{"implementer": "cursor", "reviewer": "claude-code"}]},
                                     "cursor": self.GOOD}))
            team = agents.from_config(limits.load(f).agent)
        self.assertEqual(sorted(team.programs), ["claude-code", "cursor"])
        self.assertEqual(team.adapters["cursor"].settings,
                         agents.Cursor("https://gw.invalid/v1", Path("/keys/model.key"), LIMITS, 60))

    def test_what_is_written_wrong_is_said(self):
        for raw in (None, {}, {**self.GOOD, "key_file": "model.key"}, {**self.GOOD, "limits": {}},
                    {**self.GOOD, "limits": {**LIMITS, "per_day": 0}}, {**self.GOOD, "max_turns": True}):
            with self.subTest(raw=raw), self.assertRaises(ConfigError) as e:
                agents.from_config({**self.AGENT, "cursor": raw})
            self.assertIn("cursor", str(e.exception))

    def test_the_plan_limit_is_one_for_every_program_in_the_table(self):
        self.assertEqual(sorted(plan_usage.load_limits({})), sorted({p.family for p in supply.PROGRAMS.values()}))
        self.assertEqual(plan_usage.load_limits({"plan_limits": {"cursor": {"per_attempt_calls": 2}}})["cursor"].per_attempt_calls, 2)


class Ready(unittest.TestCase):
    """The four things that keep it from starting, and the gateway's token caps."""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(os.path.realpath(tmp.name))
        self.home = self.root / "home"
        (self.home / "kernel").mkdir(parents=True)
        self.key = self.home / "kernel" / "model.key"
        self.key.write_text("sk-test-model-key\n")
        self.key.chmod(0o600)
        self.settings = agents.Cursor("https://gw.invalid/v1", self.key, LIMITS)
        self.k = mock.Mock(home=self.home, kernel_dir=self.home / "kernel")
        self.addCleanup(launcher.use_tools, {})
        launcher.use_tools({"cursor": "/usr/bin/true"})  # a program the sandbox reads

    def unready(self, hidden=lambda path: path != "/usr/bin/true", **fields):
        with mock.patch.object(launcher, "hidden", hidden):
            return agents.CursorAdapter(dataclasses.replace(self.settings, **fields)).unready(self.k)

    def test_set_up_it_can_start(self):
        self.assertIsNone(self.unready())

    def test_the_program_is_not_installed(self):
        launcher.use_tools({"cursor": str(self.root / "gone")})
        self.assertIn("Cursor is not installed", self.unready().why)

    def test_the_program_is_where_the_sandbox_cannot_read_it(self):
        script = self.root / "cursor-agent"  # a script in a folder the sandbox hides: its interpreter lies beside it
        script.write_text("#!/bin/sh\n")
        script.chmod(0o755)
        launcher.use_tools({"cursor": str(script)})
        self.assertIn("sandbox cannot read it", self.unready().why)

    def test_the_key_file_is_in_the_wrong_place_or_cannot_be_read(self):
        link, in_home, open_place = self.root / "linked.key", self.home / "runs" / "model.key", self.root / "open.key"
        link.symlink_to(self.key)
        in_home.parent.mkdir()
        in_home.write_text("sk-test-model-key\n")
        in_home.chmod(0o600)
        open_place.write_text("sk-test-model-key\n")
        open_place.chmod(0o600)
        for key, hidden in ((link, lambda path: path != "/usr/bin/true"), (in_home, lambda path: path != "/usr/bin/true"),
                            (open_place, lambda path: False)):
            with self.subTest(key=key):
                self.assertIn("wrong place", self.unready(hidden, key_file=key).why)
        self.assertIn("cannot be opened", self.unready(key_file=self.root / "missing.key").why)
        self.key.chmod(0o644)
        self.assertIn("mode 600", self.unready().why)

    def test_the_endpoint_must_be_a_clean_https_address(self):
        for url in ("http://gw.invalid/v1", "https://user:pw@gw.invalid/v1", "https://gw.invalid/v1?x=1", "gw.invalid", "", None):
            with self.subTest(url=url):
                self.assertIn("cursor.base_url", self.unready(base_url=url).why)

    def test_the_gateway_reads_this_programs_own_section(self):
        section = {"base_url": "https://gw.invalid/v1", "key_file": str(self.key), "limits": LIMITS}
        gw = agents.gateway(self.k.kernel_dir, "a-1", {"cursor": section}, "cursor")
        self.assertEqual((gw.settings.section, gw.settings.key_file, gw.settings.limits), ("cursor", self.key, LIMITS))

    def test_the_gateways_token_caps_hold_it(self):
        adapter, ledger = agents.CursorAdapter(self.settings), agents.TokenLedger(self.k.kernel_dir)
        self.assertIsNone(adapter.capped(self.k, "a-1"))
        ledger.add("a-1", 2)
        self.assertIn("cursor.limits.per_run", adapter.capped(self.k, "a-1").why)
        ledger.add("a-1", 1)
        held = adapter.capped(self.k, "a-1")
        self.assertIn("cursor.limits.per_day", held.why)
        self.assertGreater(held.until, time.time())


class Start(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(os.path.realpath(tmp.name))
        self.inst = launcher.Instance("implementer", self.root / "attempt", self.root / "state", program="cursor",
                                      keychain=False)
        self.adapter = agents.CursorAdapter(agents.Cursor("https://gw.invalid/v1", self.root / "model.key", LIMITS, 40))
        self.addCleanup(launcher.use_tools, {})
        launcher.use_tools({"cursor": "/usr/bin/true"})

    def test_the_command_line(self):
        launch = self.adapter.launch(self.inst, "do it", Decimal("1"))
        boot = [sys.executable, "-I", "-c", agents.EGRESS_BOOT, str(self.inst.state_dir / agents.GATEWAY_SOCKET),
                str(agents.OPENCODE_PORT)]
        self.assertEqual(list(launch.argv[:6]), boot, "the boot in front keeps the program's standard input")
        self.assertEqual(list(launch.argv[6:]), [
            "/usr/bin/true", "-p", "--output-format", "stream-json", "-m", "minimax-m4", "--max-turns", "40",
            "--permission-mode", "bypassPermissions", "--sandbox", "disabled", "--no-memory", "--no-auto-update",
            "--disable-web-search"])
        self.assertNotIn("do it", launch.argv)
        self.assertEqual(launch.stdin, agents.CURSOR_PREAMBLE + "do it")

    def test_a_skill_prompt_becomes_the_path_of_the_skill_file(self):
        skill = "/mattpocock-skills:code-review the work"
        first = self.adapter.launch(self.inst, skill, Decimal("1")).stdin
        self.assertTrue(first.startswith(agents.CURSOR_PREAMBLE))
        self.assertIn("Use skill code-review: read ", first)
        self.assertIn("code-review/SKILL.md", first)
        again = self.adapter.launch(self.inst, skill, Decimal("1"), SID).stdin
        self.assertTrue(again.startswith("Use skill code-review: read ") and again.endswith("The skill's arguments: the work"))

    def test_a_resumed_session_gets_its_id_and_keeps_only_its_sessions(self):
        (self.inst.home / ".grok" / "sessions").mkdir(parents=True)
        launch = self.adapter.launch(self.inst, "and now this", Decimal("1"), SID)
        self.assertEqual(list(launch.argv[-2:]), ["-r", SID])
        self.assertEqual(launch.keep, (".grok/sessions",))
        self.assertEqual(launch.stdin, "and now this")
        with self.assertRaises(ValueError):
            self.adapter.launch(self.inst, "x", Decimal("1"), "ses_short")
        sessions = self.inst.home / ".grok" / "sessions"
        sessions.rmdir()
        sessions.symlink_to(self.root)  # a link where the sessions folder should be: nothing is kept
        self.assertEqual(self.adapter.launch(self.inst, "x", Decimal("1"), SID).keep, ())

    def test_what_the_launch_hands_over(self):
        launch = self.adapter.launch(self.inst, "do it", Decimal("1"))
        self.assertEqual(launch.env, (("GROK_HOME", str(self.inst.home / ".grok")),))
        self.assertEqual(launch.files, ((".grok/config.toml", CONFIG),))
        self.assertEqual(launch.stdin, agents.CURSOR_PREAMBLE + "do it")
        self.assertEqual((launch.keep, launch.relay, launch.secret, launch.grants), ((), True, "", ()))
        self.assertEqual(launcher.build_env(self.inst, launch)["GROK_HOME"], str(self.inst.home / ".grok"))
        with self.assertRaises(ValueError):  # the variable is Cursor's alone
            launcher.build_env(dataclasses.replace(self.inst, program="claude-code"), launch)

    def test_the_instance_gets_its_own_home_and_a_resume_keeps_only_the_sessions(self):
        launcher.prepare_state(self.inst, (), self.adapter.launch(self.inst, "first", Decimal("1")))
        self.assertEqual((self.inst.home / ".grok" / "config.toml").read_text(), CONFIG)
        session = self.inst.home / ".grok" / "sessions" / "encoded-cwd" / "s.jsonl"
        session.parent.mkdir(parents=True)
        session.write_text("{}")
        junk = self.inst.home / ".grok" / "junk"
        junk.write_text("x")
        launcher.prepare_state(self.inst, (), self.adapter.launch(self.inst, "again", Decimal("1"), SID))
        self.assertEqual((self.inst.home / ".grok" / "config.toml").read_text(), CONFIG)
        self.assertTrue(session.is_file())
        self.assertFalse(junk.exists())
        launcher.prepare_state(self.inst, (), self.adapter.launch(self.inst, "a new session", Decimal("1")))
        self.assertFalse(session.exists())


if __name__ == "__main__":
    unittest.main()
