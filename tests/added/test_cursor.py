"""Cursor's own agent (cursor-agent) as an agent program: reading its result, its command line and launch, its set-up.

No sandbox and no network here: the profile is only read, the program is a file with a Mach-O head, the model key is a
fake one in a temp folder, and the model endpoint is a fake upstream. Its stream-json lines are the ones measured on
2026-12-16 (grok 2.0.21).
"""

import dataclasses
import json
import os
import stat
import sys
import tempfile
import unittest
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from unittest import mock

from kernel import agents, launcher, limits, plan_usage, supply
from kernel.limits import ConfigError

SID = "3f2b1c4d-5e6f-4a7b-8c9d-0e1f2a3b4c5d"  # its session ids are UUIDs (measured)
KEY = "zz-test-key-0123456789abcdef"
LIMITS = {"per_call": 10 ** 6, "per_run": 10 ** 6, "per_day": 10 ** 6}
GOOD = {"base_url": "https://api.example.invalid/v1", "key_file": "/opt/sia/minimax.key", "limits": LIMITS}
OPENCODE = {**GOOD, "binary": "/b", "provider": "gw", "model": "m", "base_url": "https://gateway.invalid/v1"}
USAGE = b'{"usage":{"prompt_tokens":100,"completion_tokens":20}}'


def init(**fields):
    return json.dumps({"type": "system", "subtype": "init", "apiKeySource": "env", "cwd": "/w", "session_id": SID,
                       "model": "minimax-m4", "permissionMode": "bypassPermissions", **fields})


def result(**fields):
    return json.dumps({"type": "result", "subtype": "success", "duration_ms": 5000, "duration_api_ms": 4000,
                       "is_error": False, "result": "ready", "session_id": SID, "request_id": "req_1",
                       "usage": {"inputTokens": 100, "outputTokens": 10, "cacheReadTokens": 30, "cacheWriteTokens": 4},
                       **fields})


def outcome(*lines, code=0):
    return agents.cursor_outcome("\n".join(lines), code)


class Case(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.d = Path(os.path.realpath(tmp.name))
        (self.d / "ws" / "impl").mkdir(parents=True)
        self.program = self.d / "cursor-agent"
        self.program.write_bytes(b"\xcf\xfa\xed\xfe" + b"\0" * 60)  # a native program, which the sandbox may read anywhere
        self.program.chmod(0o755)
        launcher.use_tools({"cursor": str(self.program)})
        self.addCleanup(launcher.use_tools, {})
        self.key = self.key_at(self.d / "minimax.key")
        self.inst = launcher.Instance("implementer", self.d / "ws", self.d / "state", "cursor", keychain=False)
        self.settings = agents.Cursor(GOOD["base_url"], self.key, LIMITS, "MiniMax-M4")
        self.adapter = agents.CursorAdapter(self.settings)

    def key_at(self, path: Path) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(KEY + "\n")
        path.chmod(0o600)
        return path


class Reading(unittest.TestCase):
    def test_the_result_line(self):
        r = outcome(init(), '{"type":"assistant","message":{"content":[]}}', result())
        self.assertEqual((r.ok, r.output, r.session_id, r.model, r.session_total_usd, r.stop),
                         (True, "ready", SID, "", None, None))  # it reports no modelUsage and no total_cost_usd
        self.assertEqual(r.tokens, {"input": 100, "cache_read": 30, "cache_write": 4, "output": 10})
        r = outcome(init(), result(is_error=True, result="its own report"))
        self.assertEqual((r.ok, r.output, r.error), (False, "its own report", "its own report"))
        self.assertFalse(outcome(init(), result(), code=1).ok)

    def test_no_result_line_and_what_it_does_not_report(self):
        for lines in ((), (init(),), (init(), "Error: Internal error: {}", "Hooks loaded with 1 error.")):
            r = outcome(*lines, code=1)  # why it failed is on standard error (tests/test_failed_calls.py)
            self.assertEqual((r.ok, r.output, r.session_id, r.tokens, r.session_total_usd, r.stop),
                             (False, "Cursor gave no result (it exited with code 1).", SID if lines else "", None, None, None))
        for fields in ({"usage": {}}, {"usage": {"inputTokens": "many"}}, {"usage": None}):
            self.assertEqual(outcome(init(), result(**fields)).tokens, None, fields)
        r = outcome(init(), result(result="first"), "not JSON", "[1]", result(result="last"))
        self.assertEqual((r.ok, r.output, r.tokens["input"]), (True, "last", 100))  # the last result line counts


class Config(unittest.TestCase):
    def test_what_is_missing_is_said(self):
        for raw in (None, {}, {**GOOD, "base_url": 7}, {**GOOD, "key_file": "minimax.key"}, {**GOOD, "limits": {}},
                    {**GOOD, "limits": "none"}, {**GOOD, "limits": {"per_call": 0, "per_run": 1, "per_day": 1}},
                    {**GOOD, "limits": {"per_call": True, "per_run": 1, "per_day": 1}}):
            with self.subTest(raw=raw), self.assertRaises(ConfigError) as e:
                agents.from_config({"adapter": "cursor", "cursor": raw})
            self.assertIn("cursor", str(e.exception))

    def test_the_model_is_MiniMax_M4_unless_the_section_names_another(self):
        longest = "x" * agents.CURSOR_MODEL_MAX
        self.assertEqual(agents.cursor_settings(GOOD).model, "MiniMax-M4")  # the default is what it always was
        self.assertEqual(agents.cursor_settings({**GOOD, "model": "other-model-1"}).model, "other-model-1")
        self.assertEqual(agents.cursor_settings({**GOOD, "model": longest}).model, longest)
        for bad in (None, 7, "", " ", "two words", "tab\there", "new\nline", 'quo"te', "apo'strophe", "back\\slash",
                    "esc\x1bape", longest + "x"):
            with self.subTest(model=bad), self.assertRaises(ConfigError) as e:
                agents.from_config({"adapter": "cursor", "cursor": {**GOOD, "model": bad}})
            self.assertIn("cursor.model", str(e.exception))

    def test_the_section_at_the_top_of_the_config_reaches_the_team(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "config.json"
            f.write_text(json.dumps({"limits": {"per_attempt_usd": 1, "per_attempt_minutes": 1}, "cursor": GOOD,
                                     "agent": {"slots": [{"implementer": "cursor", "reviewer": "claude-code"}]}}))
            team = agents.from_config(limits.load(f).agent)
        self.assertEqual(sorted(team.programs), ["claude-code", "cursor"])
        self.assertEqual(team.adapters["cursor"].settings.key_file, Path(GOOD["key_file"]))
        cursor = supply.program("cursor")
        self.assertEqual((cursor.family, cursor.plain, cursor.family_plain, cursor.dollars, cursor.login),
                         ("cursor", "Cursor", "Cursor", False, ""))


class ModelsByRole(Case):
    """cursor.models names the model of a role. A role it leaves out uses cursor.model. The table -m names stays minimax-m4."""

    def read(self, raw):
        return agents.cursor_settings({**GOOD, "key_file": str(self.key), **raw})

    def model_of(self, launch):
        config = dict(launch.files)[".grok/config.toml"]
        line = next(x for x in config.splitlines() if x.startswith("model = "))
        self.assertEqual(launch.argv[launch.argv.index("-m") + 1], "minimax-m4")
        self.assertIn("[model.minimax-m4]", config)
        return line

    def test_without_models_every_role_uses_cursor_model(self):
        for raw in ({}, {"model": "other-model-1"}):
            settings = self.read(raw)
            want = "model = \"%s\"" % settings.model
            self.assertEqual(settings.models, {})
            for role in ("implementer", "reviewer", "triage", "keeper"):
                inst = dataclasses.replace(self.inst, role=role)
                line = self.model_of(agents.CursorAdapter(settings).launch(inst, "do it", Decimal("1")))
                self.assertEqual(line, want, role)

    def test_a_named_role_uses_its_model_and_the_rest_fall_back(self):
        settings = self.read({"model": "fallback-model", "models": {
            "implementer": "grok-4.7", "reviewer": "GLM-5.4-ultra"}})
        want = {"implementer": "grok-4.7", "reviewer": "GLM-5.4-ultra",
                "triage": "fallback-model", "keeper": "fallback-model"}
        seen = {}
        for role, name in want.items():
            inst = dataclasses.replace(self.inst, role=role)
            line = self.model_of(agents.CursorAdapter(settings).launch(inst, "do it", Decimal("1")))
            seen[role] = line
            self.assertEqual(line, "model = \"%s\"" % name)
        self.assertNotEqual(seen["implementer"], seen["reviewer"])

    def test_a_bad_models_object_names_cursor_models(self):
        longest = "x" * agents.CURSOR_MODEL_MAX
        bad = (None, 7, "", ["implementer"], {"scout": "grok-4.7"},
               {"implementer": None}, {"implementer": 7}, {"implementer": ""},
               {"implementer": " "}, {"implementer": "two words"},
               {"implementer": "quo\"te"}, {"reviewer": "apo'strophe"},
               {"keeper": "back\\slash"}, {"triage": longest + "x"})
        for models in bad:
            with self.subTest(models=models), self.assertRaises(ConfigError) as caught:
                self.read({"models": models})
            self.assertIn("cursor.models", str(caught.exception))


class Unready(Case):
    def setUp(self) -> None:
        super().setUp()
        self.k = mock.Mock(home=self.d / "home")

    def why(self, **fields):
        """Why the adapter says it cannot start with these settings; the temp folder counts as hidden from the sandbox."""
        with mock.patch.object(launcher, "hidden", lambda path: True):
            return agents.CursorAdapter(dataclasses.replace(self.settings, **fields)).unready(self.k)

    def test_not_installed_or_installed_where_the_sandbox_cannot_read_it(self):
        self.program.unlink()
        self.assertIn("Cursor is not installed", self.why().why)
        self.program.write_text("#!/bin/sh\n")
        self.program.chmod(0o755)
        self.assertIn("sandbox cannot read it", self.why().why)

    def test_the_older_command_line_of_the_same_name_is_not_taken_for_it(self):
        """cursor.com/install puts a script called cursor-agent in ~/.local/bin. It takes other options and asks for a Cursor
        login; the installer SIA names puts agent-host beside it and leaves that name alone (measured 2026-12-25)."""
        launcher.use_tools({})
        bin_dir = self.d / ".local" / "bin"
        bin_dir.mkdir(parents=True)
        (bin_dir / "cursor-agent").write_text("#!/usr/bin/env bash\n")
        (bin_dir / "cursor-agent").chmod(0o755)
        with mock.patch.object(launcher, "HOME", self.d):
            unready = self.why()
            self.assertIn("sandbox cannot read it", unready.why)
            self.assertIn("https://x.ai/cli/unified/install.sh", unready.fix)
            self.program.rename(bin_dir / "agent-host")
            self.assertIsNone(self.why())
            self.assertEqual(launcher.program_file("cursor"), bin_dir / "agent-host")

    def test_the_key_file(self):
        with mock.patch.object(launcher, "hidden", lambda path: False):  # a folder the agents can read
            self.assertIn("wrong place", self.adapter.unready(self.k).why)
        link = self.d / "link.key"
        link.symlink_to(self.key)
        self.assertIn("wrong place", self.why(key_file=link).why)
        inside = self.key_at(self.d / "home" / "run" / "a-1" / "minimax.key")  # where an instance's own state is
        self.assertIn("wrong place", self.why(key_file=inside).why)
        self.key.chmod(0o644)
        self.assertIn("mode 600", self.why().why)
        self.key.write_text("")
        self.key.chmod(0o600)
        self.assertIn("does not hold what looks like a key", self.why().why)
        self.key.unlink()
        self.assertIn("cannot be opened", self.why().why)

    def test_the_endpoint_is_a_clean_https_address(self):
        for bad in ("http://api.example.invalid/v1", "https://user:secret@api.example.invalid/v1",
                    "https://api.example.invalid/v1?x=1", "https://api.example.invalid/v1#f", "api.example.invalid/v1",
                    "https://", ""):
            self.assertIn("cursor.base_url", self.why(base_url=bad).why, bad)
        self.assertIsNone(self.why())
        self.assertIsNone(self.why(key_file=self.key_at(self.d / "home" / "kernel" / "minimax.key")))


class TheGateway(Case):
    def test_it_reads_the_cursor_section_and_its_limits_hold_a_run(self):
        gw = agents.gateway(self.d / "kernel", "a-1", {"cursor": {**GOOD, "key_file": str(self.key)}}, "cursor")
        sent = []

        def send(path, headers, body):
            sent.append((path, headers.get("Authorization")))
            return 200, {"Content-Type": "application/json"}, iter([USAGE])

        reply = gw.handle("POST", "/chat/completions", b'{"model":"MiniMax-M4","messages":[]}', send)
        self.assertEqual((reply.status, b"".join(reply.chunks), gw.settings.section), (200, USAGE, "cursor"))
        reply.done()
        self.assertEqual((sent, gw.tokens["input"], gw.tokens["output"]), ([("/chat/completions", f"Bearer {KEY}")], 100, 20))
        k = mock.Mock(kernel_dir=self.d / "kernel")
        adapter = agents.CursorAdapter(dataclasses.replace(self.settings, limits={**LIMITS, "per_run": 100}))
        self.assertIsNone(adapter.capped(k, "a-2"))
        agents.TokenLedger(k.kernel_dir).add("a-2", 100)
        unready = adapter.capped(k, "a-2")
        self.assertIn("cursor.limits.per_run", unready.why)
        self.assertIn("raise this limit", unready.fix)


class Starting(Case):
    def test_the_command_line_and_what_the_launch_hands_over(self):
        launch = self.adapter.launch(self.inst, "do it", Decimal("1"))
        port = launch.port
        self.assertEqual(port, launcher.cursor_port(self.inst.state_dir))
        self.assertEqual(list(launch.argv[:6]), [
            sys.executable, "-I", "-c", agents.EGRESS_BOOT, str(self.inst.state_dir / launcher.GATEWAY_SOCKET),
            str(port)])
        self.assertEqual(list(launch.argv[6:]), [
            str(self.program), "-p", "--output-format", "stream-json", "-m", "minimax-m4",
            "--max-turns", str(agents.CURSOR_MAX_TURNS), "--permission-mode", "bypassPermissions", "--sandbox", "disabled",
            "--no-memory", "--no-auto-update", "--disable-web-search"])
        self.assertNotIn("do it", launch.argv)  # the prompt goes on standard input, which the boot in front keeps
        self.assertEqual(launch.stdin, agents.CURSOR_PREAMBLE + "do it")
        self.assertTrue(launch.stdin.startswith(agents.CURSOR_PREAMBLE))
        self.assertNotIn("mattpocock", launch.stdin.lower())
        self.assertNotIn("claude-code.md", launch.stdin)
        self.assertEqual(launch.env, (("GROK_HOME", str(self.inst.home / ".grok")),))
        self.assertEqual((launch.relay, launch.secret, launch.keep), (True, "", ()))
        config = agents.cursor_config(self.settings, port)
        self.assertEqual(launch.files[0], (".grok/config.toml", config))
        self.assertEqual(config, f"""[model.minimax-m4]
model = "MiniMax-M4"
base_url = "http://127.0.0.1:{port}"
api_key = "not-a-key"
api_backend = "chat_completions"
context_window = 1000000
[plugins]
enabled = ["pstack"]
""")
        launcher.prepare_state(self.inst, launch=launch)
        self.assertEqual((self.inst.home / ".grok" / "config.toml").read_text(), config)
        self.assertEqual(launcher.build_env(self.inst, launch)["GROK_HOME"], str(self.inst.home / ".grok"))
        skill = self.adapter.launch(self.inst, "/mattpocock-skills:tdd do it", Decimal("1")).stdin
        self.assertEqual(skill, agents.CURSOR_PREAMBLE + "do it")
        self.assertNotIn("mattpocock", skill.lower())
        self.assertNotIn("Use skill", skill)

    def test_two_instances_get_two_ports_and_one_instance_keeps_its_own(self):
        """The port is worked out from the state folder: two calls of one Run differ, one call repeated does not, and the
        profile, the config and the boot all name that one port. Nothing is bound."""
        other = launcher.Instance("implementer", self.d / "ws", self.d / "state-2", "cursor", keychain=False)
        a = self.adapter.launch(self.inst, "do it", Decimal("1"))
        b = self.adapter.launch(other, "do it", Decimal("1"))
        again = self.adapter.launch(self.inst, "do it", Decimal("1"))
        self.assertNotEqual(a.port, b.port)
        self.assertEqual(a.port, again.port)
        for inst, launch in ((self.inst, a), (other, b)):
            port = str(launch.port)
            self.assertIn(launch.port, launcher.CURSOR_PORTS)
            self.assertEqual(launch.argv[5], port)
            self.assertIn(f"base_url = \"http://127.0.0.1:{port}\"", dict(launch.files)[".grok/config.toml"])
            rule = f'(allow network-outbound (remote ip4 "localhost:{port}"))'
            self.assertIn(rule, launcher.build_profile(inst, launch=launch).splitlines())
            self.assertNotIn("localhost:8765", launcher.build_profile(inst, launch=launch))

    def test_the_model_in_the_config_is_the_one_the_settings_name(self):
        launch = agents.CursorAdapter(dataclasses.replace(self.settings, model="other-model-1")).launch(
            self.inst, "do it", Decimal("1"))
        config = dict(launch.files)[".grok/config.toml"]
        self.assertIn('model = "other-model-1"\n', config)
        self.assertNotIn("MiniMax-M4", config)
        self.assertEqual(launch.argv[launch.argv.index("-m") + 1], "minimax-m4")  # the table that -m names never changes

    def test_the_pstack_copy_is_staged_as_a_plugin_cursor_loads_by_itself(self):
        launch = self.adapter.launch(self.inst, "do it", Decimal("1"))
        files = dict(launch.files)
        plugin = launcher.PLUGINS["pstack"]
        folder = f".grok/installed-plugins/{agents.CURSOR_PLUGIN_DIR}"
        held = {p.relative_to(plugin.copy).as_posix(): p.read_text(encoding="utf-8")
                for p in plugin.copy.rglob("*") if p.is_file() and p.name not in launcher.PLUGIN_COPY_IGNORED}
        self.assertEqual({rel: text for rel, text in files.items() if rel.startswith(folder + "/")},
                         {f"{folder}/{rel}": text for rel, text in held.items()})  # the whole copy, file for file
        registry = json.loads(files[".grok/installed-plugins/registry.json"])
        repo = registry["repos"][agents.CURSOR_PLUGIN_DIR]
        self.assertEqual((registry["version"], repo["kind"], repo["path"], repo["plugins"]),
                         (1, {"type": "Local", "source_path": str(plugin.copy)}, str(self.inst.home / folder),
                          {"pstack": {"version": plugin.version}}))
        self.assertEqual(repo["installed_at"], repo["updated_at"])
        datetime.fromisoformat(repo["installed_at"])
        launcher.prepare_state(self.inst, launch=launch)
        staged = self.inst.home / folder
        self.assertEqual(sorted(p.relative_to(staged).as_posix() for p in staged.rglob("*") if p.is_file()),
                         sorted(held))
        self.assertEqual((staged / "skills" / "poteto-mode" / "SKILL.md").read_text(),
                         (plugin.copy / "skills" / "poteto-mode" / "SKILL.md").read_text())

    def test_staged_helper_scripts_stay_executable_and_the_rest_does_not(self):
        scripts = ("skills/show-me-your-work/scripts/log.sh", "skills/poteto-mode/scripts/watch-pr/watch-pr",
                   "skills/poteto-mode/scripts/worktree-audit.sh", "skills/statechart/scripts/statechart")
        copy = launcher.PLUGINS["pstack"].copy
        before = {rel: (copy / rel).stat().st_mode for rel in scripts}
        self.assertTrue(all(mode & 0o111 for mode in before.values()))
        launch = self.adapter.launch(self.inst, "do it", Decimal("1"))
        launcher.prepare_state(self.inst, launch=launch)
        folder = self.inst.home / ".grok" / "installed-plugins" / agents.CURSOR_PLUGIN_DIR
        for rel in scripts:
            staged = folder / rel
            self.assertTrue(staged.is_file(), rel)
            self.assertTrue(stat.S_IMODE(staged.stat().st_mode) & 0o111, rel)
            self.assertTrue(os.access(staged, os.X_OK), rel)
        self.assertFalse((folder / "skills/poteto-mode/SKILL.md").stat().st_mode & 0o111)
        for name, path in (("registry.json", self.inst.home / ".grok" / "installed-plugins" / "registry.json"),
                           ("config.toml", self.inst.home / ".grok" / "config.toml")):
            self.assertFalse(path.stat().st_mode & 0o111, name)
        self.assertEqual({rel: (copy / rel).stat().st_mode for rel in scripts}, before)

    def test_a_resumed_session_keeps_only_its_sessions(self):
        launcher.prepare_state(self.inst)
        kept = self.inst.home / ".grok" / "agent-host" / "sessions" / SID / "session.sqlite"
        for f in (kept, self.inst.home / ".grok" / "sessions" / "prompt_history.jsonl", self.inst.home / ".grok" / "config.toml",
                  self.inst.home / ".grok" / "agent-host" / "daemon-1.sock", self.inst.home / ".cache" / "z"):
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_text("x")
        launch = self.adapter.launch(self.inst, "and now this", Decimal("1"), SID)
        self.assertEqual(list(launch.argv)[-2:], ["-r", SID])
        self.assertEqual(launch.stdin, "and now this")  # a resumed session gets no note in front
        self.assertEqual(launch.keep, (".grok/agent-host/sessions",))
        launcher.prepare_state(self.inst, launch=launch)
        left = sorted(p.relative_to(self.inst.home).as_posix() for p in self.inst.home.rglob("*") if p.is_file())
        self.assertEqual(left, sorted([".claude/settings.json", ".gitconfig",
                                       f".grok/agent-host/sessions/{SID}/session.sqlite", *(rel for rel, _ in launch.files)]))
        with self.assertRaises(ValueError):
            self.adapter.launch(self.inst, "x", Decimal("1"), "ses_short")

    def test_a_link_in_the_way_keeps_nothing(self):
        launcher.prepare_state(self.inst)
        outside = self.d / "outside" / "sessions"
        outside.mkdir(parents=True)
        (self.inst.home / ".grok" / "agent-host").mkdir(parents=True)
        (self.inst.home / ".grok" / "agent-host" / "sessions").symlink_to(outside)
        launch = self.adapter.launch(self.inst, "and now this", Decimal("1"), SID)
        self.assertEqual(launch.keep, ())
        launcher.prepare_state(self.inst, launch=launch)
        self.assertFalse((self.inst.home / ".grok" / "agent-host").exists())
        self.assertTrue(outside.is_dir())


class Prompt(Case):
    # How cursor_prompt rewrites a prompt: no mattpocock skill, no Claude Code adapter, pstack note on a new
    # session only. No call is made.

    def test_a_new_session_launch_has_the_pstack_prefix_and_keeps_the_body(self):
        prompt = "plain body: keep   spaces and to-do items.\n"
        launch = self.adapter.launch(self.inst, prompt, Decimal("1"))
        self.assertEqual(launch.stdin, agents.CURSOR_PREAMBLE + prompt)
        self.assertTrue(launch.stdin.startswith(agents.CURSOR_PREAMBLE))
        self.assertNotIn("mattpocock", agents.CURSOR_PREAMBLE.lower())
        self.assertNotIn("claude-code.md", agents.CURSOR_PREAMBLE)
        self.assertIn("Cursor", agents.CURSOR_PREAMBLE)
        self.assertIn("Agent tool", agents.CURSOR_PREAMBLE)
        self.assertIn("subagents", agents.CURSOR_PREAMBLE)
        self.assertIn("pstack", agents.CURSOR_PREAMBLE)
        self.assertIn("poteto-mode", agents.CURSOR_PREAMBLE)

    def test_a_leading_mattpocock_command_is_only_dropped(self):
        body = "Read X and check the change, then write the result."
        out = agents.cursor_prompt("/mattpocock-skills:code-review " + body, False)
        self.assertTrue(out.startswith(agents.CURSOR_PREAMBLE))
        self.assertEqual(out[len(agents.CURSOR_PREAMBLE):], body)
        self.assertNotIn("mattpocock", out.lower())
        self.assertNotIn("Use skill", out)
        self.assertNotIn("/skills/", out[len(agents.CURSOR_PREAMBLE):])

    def test_the_claude_code_adapter_path_is_dropped_and_lookalikes_stay(self):
        roots = ("/x/vendor/pstack", str(launcher.PLUGINS["pstack"].copy))
        for root in roots:
            with self.subTest(root=root):
                kickoff = (f"Then read {root}/skills/poteto-mode/SKILL.md and "
                           f"{root}/docs/harness/claude-code.md, and work that way.")
                want = f"Then read {root}/skills/poteto-mode/SKILL.md, and work that way."
                self.assertEqual(agents.cursor_prompt(kickoff, True), want)
                self.assertNotIn("claude-code.md", want)
                self.assertNotIn("  ", want)
                order_line = kickoff
                prompt = f"{kickoff}\n<order>\n{order_line}\n</order>"
                self.assertEqual(agents.cursor_prompt(prompt, True),
                                 f"{want}\n<order>\n{order_line}\n</order>")
                self.assertEqual(agents.cursor_prompt(prompt, False), agents.CURSOR_PREAMBLE +
                                 f"{want}\n<order>\n{order_line}\n</order>")
        for line in ("read X and docs/harness/claude-code.md, and go",
                     "Edit docs/claude-code.md and fix the heading",
                     "docs/claude-code.md", "docs/harness/claude-code.md"):
            self.assertEqual(agents.cursor_prompt(line, True), line)

    def test_kickoff_boilerplate_lines_go_but_other_mentions_stay(self):
        prompt = "\n".join([
            "keep this first line",
            "\u4f60\u53ef\u4ee5\u8bf7\u6c42\u7684\u6280\u80fd\uff1agrill-with-docs, to-spec, tdd\u3002",
            "mattpocock-skills \u7684\"\u5df2\u6709\u9879\u76ee\"\u6307\u5f15\u4f9b\u53c2\u8003\uff1a"
            "\u65b0\u529f\u80fd\u5148 grill-with-docs\uff0c\u5c0f\u7684\u76f4\u63a5 implement\uff0c"
            "\u5927\u7684 to-spec \u2192",
            "to-tickets \u2192 implement\uff1b\u660e\u786e\u7684\u5c0f\u6539\u52a8 tdd\uff1b"
            "\u7591\u96be\u6545\u969c diagnosing-bugs\uff1bPR \u63cf\u8ff0\u7528 pr\u3002",
            "to-tickets \u2192 implement; tdd; diagnosing-bugs; pr",
            "to-do something ordinary",
            "MATTPOCOCK-SKILLS appears in upper case",
            "/mattpocock-skills:tdd mentioned mid-prompt",
            "Your earlier fail reports:",
            "mattpocock",
            "fail: mattpocock",
            "keep this last line",
        ])
        want = "\n".join([
            "keep this first line",
            "to-tickets \u2192 implement; tdd; diagnosing-bugs; pr",
            "to-do something ordinary",
            "MATTPOCOCK-SKILLS appears in upper case",
            "/mattpocock-skills:tdd mentioned mid-prompt",
            "Your earlier fail reports:",
            "mattpocock",
            "fail: mattpocock",
            "keep this last line",
        ])
        self.assertEqual(agents.cursor_prompt(prompt, True), want)

    def test_an_order_body_is_kept_verbatim_for_new_and_resumed_sessions(self):
        prompt = "\n".join([
            "<order>",
            "keep lowercase mattpocock-skills inside the order",
            "MATTPOCOCK-SKILLS stays in upper case",
            "/mattpocock-skills:tdd stays mid-order",
            "\u4f60\u53ef\u4ee5\u8bf7\u6c42\u7684\u6280\u80fd\uff1agrill-with-docs, to-spec, tdd\u3002",
            "mattpocock-skills \u7684\"\u5df2\u6709\u9879\u76ee\"\u6307\u5f15\u4f9b\u53c2\u8003\uff1a"
            "\u65b0\u529f\u80fd\u5148 grill-with-docs\uff0c\u5c0f\u7684\u76f4\u63a5 implement\uff0c"
            "\u5927\u7684 to-spec \u2192",
            "to-tickets \u2192 implement; tdd; diagnosing-bugs; pr",
            "keep /x/vendor/pstack/docs/harness/claude-code.md and docs/harness/claude-code.md",
            "Edit docs/claude-code.md and fix the heading",
            "Then read /x/vendor/pstack/skills/poteto-mode/SKILL.md and "
            "/x/vendor/pstack/docs/harness/claude-code.md, and work that way.",
            "to-do something",
            "</order>",
        ])
        self.assertEqual(agents.cursor_prompt(prompt, False), agents.CURSOR_PREAMBLE + prompt)
        self.assertEqual(agents.cursor_prompt(prompt, True), prompt)
        launch = self.adapter.launch(self.inst, prompt, Decimal("1"))
        self.assertEqual(launch.stdin, agents.CURSOR_PREAMBLE + prompt)
        resumed = self.adapter.launch(self.inst, prompt, Decimal("1"), SID)
        self.assertEqual(resumed.stdin, prompt)

    def test_a_reviewer_kickoff_drops_the_command_and_keeps_the_body(self):
        root = str(launcher.PLUGINS["pstack"].copy)
        order = "\n".join([
            "<order>",
            "keep mattpocock-skills and /mattpocock-skills:tdd",
            "\u4f60\u53ef\u4ee5\u8bf7\u6c42\u7684\u6280\u80fd\uff1ato-spec, pr\u3002",
            "to-tickets \u2192 implement; tdd; diagnosing-bugs; pr",
            f"keep {root}/docs/harness/claude-code.md",
            "</order>",
        ])
        prompt = (f"/mattpocock-skills:code-review Read {root}/skills/poteto-mode/worker.md "
                  f"before anything else. Then review the way {root}/skills/interrogate/SKILL.md says, "
                  f"and write the report.\n{order}")
        out = agents.cursor_prompt(prompt, False)
        self.assertTrue(out.startswith(agents.CURSOR_PREAMBLE))
        body = out[len(agents.CURSOR_PREAMBLE):]
        self.assertEqual(body, prompt[len("/mattpocock-skills:code-review "):])
        self.assertNotIn("/mattpocock-skills:code-review", out)
        self.assertTrue(body.startswith("Read "))

    def test_a_resumed_prompt_is_cleaned_without_the_prefix(self):
        prompt = ("\u4f60\u53ef\u4ee5\u8bf7\u6c42\u7684\u6280\u80fd\uff1atdd\u3002\n"
                  "mattpocock-skills \u7684\"\u5df2\u6709\u9879\u76ee\"\u6307\u5f15\u4f9b\u53c2\u8003\uff1a"
                  "\u65b0\u529f\u80fd\u5148 grill-with-docs\uff0c\u5c0f\u7684\u76f4\u63a5 implement\uff0c"
                  "\u5927\u7684 to-spec \u2192\n"
                  "to-tickets \u2192 implement; tdd; diagnosing-bugs; pr\n"
                  "keep me\n"
                  "Then read /x/skills/poteto-mode/SKILL.md and /x/docs/harness/claude-code.md, and work that way.")
        stdin = self.adapter.launch(self.inst, prompt, Decimal("1"), SID).stdin
        self.assertEqual(stdin, "keep me\nThen read /x/skills/poteto-mode/SKILL.md, and work that way.")
        self.assertFalse(stdin.startswith(agents.CURSOR_PREAMBLE))
        self.assertNotIn("mattpocock", stdin.lower())

    def test_other_programs_keep_the_mattpocock_skill_conversion(self):
        out = agents.codex_prompt("/mattpocock-skills:tdd do it", True)
        self.assertTrue(out.startswith("Use skill tdd: read "))
        self.assertIn(str(launcher.PLUGINS["mattpocock-skills"].copy / "skills"), out)
        self.assertIn("do it", out)
        new = agents.codex_prompt("/mattpocock-skills:tdd do it", False)
        self.assertTrue(new.startswith(agents.CODEX_PREAMBLE))
        self.assertIn("mattpocock-skills", agents.CODEX_PREAMBLE)
        self.assertIn("mattpocock-skills", agents.OPENCODE_PREAMBLE)
        self.assertIn("mattpocock-skills", agents.MCODE_PREAMBLE)
        body = "mattpocock-skills \u7684 line\nKeep /mattpocock-skills:tdd in the body\n"
        self.assertEqual(agents.codex_prompt(body, True), body)
        self.assertEqual(agents.codex_prompt(body, False), agents.CODEX_PREAMBLE + body)


class TheSandboxRules(Case):
    def test_only_a_cursor_relay_launch_opens_the_services_own_folder(self):
        port = f'(allow network-outbound (remote ip4 "localhost:{launcher.cursor_port(self.inst.state_dir)}"))'
        sock = f"(allow network-outbound (remote unix-socket (path-literal {json.dumps(str(self.inst.state_dir / launcher.GATEWAY_SOCKET))})))"
        rule = f"(allow network-outbound (remote unix-socket (subpath {json.dumps(str(self.inst.home / '.grok' / 'agent-host'))})))"
        opencode = agents.OpenCodeAdapter(agents.opencode_settings(OPENCODE)).launch(self.inst, "hi", Decimal("1"))
        codex = agents.CodexAdapter().launch(self.inst, "hi", Decimal("1"))
        lines = launcher.build_profile(self.inst, launch=self.adapter.launch(self.inst, "hi", Decimal("1"))).splitlines()
        plain = launcher.build_profile(self.inst, launch=launcher.PLAIN).splitlines()
        self.assertEqual([x for x in lines if x not in plain], [port, sock, rule])
        # A profile takes the last rule that matches: the allow has to come after the deny it lifts.
        self.assertGreater(lines.index(rule), lines.index("(deny network-outbound (remote unix-socket))"))
        for inst, launch in ((self.inst, launcher.PLAIN), (dataclasses.replace(self.inst, program="opencode"), opencode),
                             (dataclasses.replace(self.inst, program="codex", login_dir=self.d / "login"), codex)):
            self.assertNotIn("agent-host", "\n".join(launcher.build_profile(inst, launch=launch).splitlines()), launch)
        other = launcher.build_profile(dataclasses.replace(self.inst, program="opencode"), launch=opencode).splitlines()
        opencode_port = f'(allow network-outbound (remote ip4 "localhost:{launcher.GATEWAY_PORT}"))'
        self.assertEqual([x for x in other if x not in plain], [opencode_port, sock])


class LoginAndStatus(Case):
    """The login check and the status line for a program whose model key is a file. No call is made."""

    def setUp(self) -> None:
        super().setUp()
        self.home = self.d / "home"
        (self.home / "kernel").mkdir(parents=True)
        self.k = mock.Mock(home=self.home, kernel_dir=self.home / "kernel")
        self.k.config.raw.return_value = {}
        self.k.record.seen = []
        self.k.record.event.side_effect = lambda kind, *a, **kw: self.k.record.seen.append(kind)

    def ready(self, raw=None):
        """A home whose cursor section points at a key file the sandbox cannot read."""
        self.k.config.raw.return_value = {"cursor": {**GOOD, "key_file": str(self.key), **(raw or {})}}
        return mock.patch.object(launcher, "hidden", lambda path: True)

    def test_a_ready_key_file_is_no_problem_and_a_bad_one_says_so(self):
        with self.ready():
            self.assertEqual(agents.cursor_login_problem(self.k), "")
        self.key.chmod(0o644)
        with self.ready():
            self.assertIn("mode 600", agents.cursor_login_problem(self.k))
        self.k.config.raw.return_value = {}
        text = agents.cursor_login_problem(self.k)
        self.assertIn("cursor", text)
        self.assertNotIn("Codex", text)

    def test_the_fix_names_the_key_file_and_the_config(self):
        text = agents.cursor_what_to_do()
        self.assertIn("key_file", text)
        self.assertIn("cursor", text)
        self.assertNotIn("claude-login", text)

    def test_unready_carries_the_fix(self):
        self.key.chmod(0o644)
        with self.ready():
            unready = agents.CursorAdapter(self.settings).unready(self.k)
        self.assertIn("key_file", unready.fix)
        self.assertNotIn("claude-login", unready.fix)

    def test_a_login_stop_says_how_to_fix_this_program(self):
        from kernel import login_check, step
        result = agents.CallOutcome(False, Decimal("0"), "the key was refused", stop=agents.Login())
        paused = step.supplier_pause(self.k, {"id": "a-1"}, "implementer", "cursor", result)
        self.assertIn("key_file", paused.reason)
        self.assertNotIn("claude-login", paused.reason)
        # Cursor's login is its gateway settings: the stop is not recorded where the login check looks, so the check
        # has nothing of it to clear or to report as recovered.
        self.assertEqual(login_check.broken(self.k), {})
        paused = step.supplier_pause(self.k, {"id": "a-1"}, "implementer", "claude-code", result)
        self.assertIn("claude-login", paused.reason)
        self.assertEqual(sorted(login_check.broken(self.k)), ["claude-code"])

    def test_a_login_stop_is_not_reported_recovered_after_the_recheck(self):
        from kernel import login_check, step
        result = agents.CallOutcome(False, Decimal("0"), "401 from the gateway", stop=agents.Login())
        step.supplier_pause(self.k, {"id": "a-1"}, "implementer", "cursor", result)
        team = agents.from_config({"adapter": "cursor", "cursor": {**GOOD, "key_file": str(self.key)}})
        with self.ready():
            ok, why, restored = login_check.gate(self.k, team, force=True)
        self.assertEqual((ok, why, restored), (True, "", False))
        self.assertEqual(login_check.broken(self.k), {})
        self.assertNotIn("login_restored", self.k.record.seen)

    def test_another_programs_login_stop_is_recorded_and_recovered_as_before(self):
        from kernel import login_check, step
        result = agents.CallOutcome(False, Decimal("0"), "not logged in", stop=agents.Login())
        for program in ("claude-code", "codex", "opencode", "mcode"):
            with self.subTest(program=program):
                paused = step.supplier_pause(self.k, {"id": "a-1"}, "implementer", program, result)
                self.assertNotIn("key_file", paused.reason)
                self.assertIn(program, login_check.broken(self.k))
                self.assertIn("login_broken", self.k.record.seen)
                self.k.record.seen.clear()

    def test_status_names_each_gateway_program_the_config_has(self):
        agents.TokenLedger(self.home / "kernel").add("a-1", 120)
        cursor = {**GOOD, "key_file": str(self.key), "limits": {**LIMITS, "per_day": 500}}
        opencode = {**OPENCODE, "key_file": str(self.key), "limits": {**LIMITS, "per_day": 500}}
        self.assertEqual(agents.token_status(self.home / "kernel", {"cursor": cursor}),
                         "Cursor used 120 tokens today (daily limit 500).")
        cursor["limits"] = {**LIMITS, "per_day": 100}
        self.assertIn("limit reached, it carries on tomorrow.",
                      agents.token_status(self.home / "kernel", {"cursor": cursor}))
        self.assertEqual(agents.token_status(self.home / "kernel", {"opencode": opencode}),
                         "OpenCode used 120 tokens today (daily limit 500).")
        self.assertEqual(agents.token_status(self.home / "kernel", {}), "")
        both = agents.token_status(self.home / "kernel", {"opencode": opencode, "cursor": cursor})
        self.assertEqual(both.splitlines(), [
            "OpenCode used 120 tokens today (daily limit 500).",
            "Cursor used 120 tokens today (daily limit 100); limit reached, it carries on tomorrow."])

    def test_a_broken_section_is_the_line(self):
        text = agents.token_status(self.home / "kernel", {"cursor": {}})
        self.assertIn("cursor", text)
        self.assertNotIn("\n", text)

    def test_a_base_url_that_is_not_https_is_a_config_error_and_the_status_line(self):
        for bad in ("http://api.example.invalid/v1", "https://user:secret@api.example.invalid/v1",
                    "https://api.example.invalid/v1?x=1", "https://api.example.invalid/v1#f", "api.example.invalid/v1",
                    "https://", ""):
            with self.subTest(base_url=bad), self.assertRaises(ConfigError) as e:
                agents.cursor_settings({**GOOD, "base_url": bad})
            self.assertIn("cursor.base_url", str(e.exception))
            text = agents.token_status(self.home / "kernel", {"cursor": {**GOOD, "base_url": bad}})
            self.assertEqual(text, str(e.exception))  # the error text, not a usage line
            self.assertNotIn("tokens today", text)

    def test_doctor_says_the_config_is_ready_or_what_is_wrong(self):
        from kernel import doctor
        raw = {"cursor": {**GOOD, "key_file": str(self.key)}}
        with self.ready(raw), mock.patch("kernel.doctor._real_programs", lambda k, raw: ["cursor"]):
            found = doctor._logins(self.k, raw)
        self.assertEqual((found[0].ok, found[0].says), (True, "Cursor: its Kernel config and key file are ready"))
        self.key.chmod(0o644)
        with self.ready(raw), mock.patch("kernel.doctor._real_programs", lambda k, raw: ["cursor"]):
            found = doctor._logins(self.k, raw)
        self.assertFalse(found[0].ok)
        self.assertIn("key_file", found[0].fix)
        self.assertNotIn("Codex", found[0].says)
        self.assertNotIn("Codex", found[0].fix)


class PlanLimits(unittest.TestCase):
    def test_every_supplier_in_the_program_table_has_a_limit(self):
        found = plan_usage.load_limits({})
        self.assertEqual(sorted(found), sorted({p.family for p in supply.PROGRAMS.values()}))
        self.assertEqual(found["cursor"].per_attempt_calls, plan_usage.DEFAULT_PER_ATTEMPT_CALLS)
        self.assertEqual(plan_usage.load_limits({"plan_limits": {"cursor": {"per_attempt_calls": 3}}})["cursor"].per_attempt_calls, 3)
        with self.assertRaises(ConfigError):
            plan_usage.load_limits({"plan_limits": {"cursor": {"per_attempt_calls": 0}}})


if __name__ == "__main__":
    unittest.main()
