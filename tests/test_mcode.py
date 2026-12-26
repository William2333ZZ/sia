"""MiniMax Code as an agent program: reading its result, its command line and launch, and its data directory."""

import dataclasses
import json
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path
from unittest import mock

from kernel import agents, launcher, limits, plan_usage, project_flow
from kernel.limits import ConfigError
from kernel.supervisor import Kernel

SID = "mvs_52bd5620521c4432a1d164a6010a3e77"


def result(**fields):
    return json.dumps({"schemaVersion": 1, "type": "exec.result", "runId": "exec_1", "sessionId": SID, "turnId": "t1",
                       "status": "succeeded", "output": "done",
                       "model": {"providerId": "minimax", "modelId": "MiniMax-M4"},
                       "usage": {"inputTokens": 100, "outputTokens": 10, "cacheReadTokens": 30, "totalTokens": 140},
                       "durationMs": 5, **fields})


def parse(*lines, code=0):
    return agents.parse_mcode_json("\n".join(lines), code)


class Reading(unittest.TestCase):
    def test_a_normal_answer(self):
        r = parse(result())
        self.assertEqual((r.ok, r.output, r.session_id, r.model), (True, "done", SID, "MiniMax-M4"))
        self.assertEqual(r.session_total_usd, Decimal("0"))
        self.assertEqual(r.tokens, {"input": 100, "cache_read": 30, "output": 10})

    def test_what_is_not_done_says_which(self):
        for line, code, said in ((result(status="timeout"), 6, "timeout"),
                                 (result(status="limit_exceeded"), 7, "limit_exceeded"),
                                 (result(status="failed"), 4, "failed"), (result(), 1, "exit code 1")):
            r = parse(line, code=code)
            self.assertFalse(r.ok, line)
            self.assertIn(said, r.output)
            self.assertEqual(r.session_id, SID)

    def test_no_result_and_junk(self):
        self.assertEqual((parse().ok, parse().session_total_usd, parse().session_id), (False, None, ""))
        self.assertIn("exited with code 3", parse(code=3).output)
        r = parse("not JSON", "[1]", result(), "tail")
        self.assertEqual((r.ok, r.output), (True, "done"))

    def test_a_missing_login_stops_the_run_and_a_step_limit_does_not(self):
        out = agents.mcode_outcome("", 3)
        self.assertEqual((out.ok, type(out.stop).__name__), (False, "Login"))
        self.assertIsNone(agents.mcode_outcome(result(status="limit_exceeded"), 7).stop)

    def test_its_own_reason_on_standard_error_goes_into_the_record(self):
        """#929, seen 2026-12-14: no ExecResult, exit code 4, the reason one line on standard error."""
        why = "The run failed: EPERM: operation not permitted, stat '/x/sia-data/config.yaml'."
        out = agents.mcode_outcome("", 4, f"starting\nmcode exec failed: {why}\n")
        self.assertEqual((out.ok, out.error, out.stop), (False, why, None))
        self.assertIn("exited with code 4", out.output)
        self.assertIn(why, out.output)
        out = agents.mcode_outcome(result(status="failed"), 4, f"mcode exec failed: {why}")
        self.assertEqual(out.error, why)
        self.assertIn("status failed", out.output)
        self.assertIn(why, out.output)
        self.assertEqual(len(agents.mcode_outcome("", 4, "mcode exec failed: " + "x" * 2000).error),
                         agents.MCODE_FAILURE_MAX)

    def test_its_reason_is_what_a_stop_is_read_from(self):
        for said, stop in (("usage limit reached", agents.Quota), ("401 Unauthorized", agents.Login)):
            self.assertIsInstance(agents.mcode_outcome("", 4, f"mcode exec failed: {said}\n").stop, stop)
        out = agents.mcode_outcome("", 3, "mcode exec failed: unknown model minimax/nope\n")
        self.assertEqual((out.error, type(out.stop).__name__), ("unknown model minimax/nope", "Login"))

    def test_only_its_own_last_line_on_a_failed_call_counts(self):
        for stderr in ("mcode exec failed: You've hit your usage limit.\nsomething a command printed\n",
                       "a command printed: mcode exec failed: usage limit\n", "usage limit\n", ""):
            with self.subTest(stderr=stderr):
                out = agents.mcode_outcome("", 4, stderr)
                self.assertEqual((out.error, out.stop), ("", None))
                self.assertNotIn("It said", out.output)
        out = agents.mcode_outcome(result(), 0, "mcode exec failed: usage limit\n")
        self.assertEqual((out.ok, out.output, out.error, out.stop), (True, "done", "", None))


class Config(unittest.TestCase):
    GOOD = {"node": "/opt/node/bin/node", "cli": "/opt/mcode/cli.js", "data_dir": "/opt/sia/mcode-data",
            "model": "minimax/MiniMax-M4"}

    def test_what_is_missing_is_said(self):
        agent = {"adapter": "mcode"}
        for raw in (None, {}, {**self.GOOD, "node": "node"}, {**self.GOOD, "cli": ""},
                    {**self.GOOD, "data_dir": "~/d"}, {**self.GOOD, "model": "-x"},
                    {**self.GOOD, "max_steps": 0}, {**self.GOOD, "max_steps": True}):
            with self.assertRaises(ConfigError) as e:
                agents.from_config(agent if raw is None else {**agent, "mcode": raw})
            self.assertIn("mcode", str(e.exception))

    def test_the_section_at_the_top_of_the_config_reaches_the_team(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "config.json"
            f.write_text(json.dumps({"limits": {"per_attempt_usd": 1, "per_attempt_minutes": 1},
                                     "agent": {"slots": [{"implementer": "mcode", "reviewer": "claude-code"}]},
                                     "mcode": self.GOOD}))
            team = agents.from_config(limits.load(f).agent)
        self.assertEqual(sorted(team.programs), ["claude-code", "mcode"])
        self.assertEqual(team.adapters["mcode"].settings.model, "minimax/MiniMax-M4")
        self.assertEqual(team.adapters["mcode"].settings.max_steps, 60)
        self.assertIn("mcode", plan_usage.load_limits({}))


class Start(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.settings = agents.Mcode(self.root / "node", self.root / "cli.js", self.root / "data", "minimax/MiniMax-M4", 40)
        self.inst = launcher.Instance("implementer", self.root / "attempt", self.root / "state", program="mcode",
                                      login_dir=self.root / "data")

    def test_the_command_line_and_what_the_launch_hands_over(self):
        launch = agents.McodeAdapter(self.settings).launch(self.inst, "do it", Decimal("1"))
        self.assertEqual(list(launch.argv), [str(self.root / "node"), str(self.root / "cli.js"), "exec",
                                             "--cwd", str(self.root / "attempt" / "impl"), "--input", "-",
                                             "--output-format", "json", "--permission", "full",
                                             "--prompt-mode", "coding", "--model", "minimax/MiniMax-M4",
                                             "--max-steps", "40"])
        self.assertEqual(launch.stdin, agents.MCODE_PREAMBLE + "do it")
        self.assertEqual(launch.env, (("MINIMAX_DATA_DIR", str(self.root / "data")),))
        self.assertEqual(launch.secret, "mcode-data")

    def test_a_resumed_session_keeps_its_id_and_gets_no_note(self):
        launch = agents.McodeAdapter(self.settings).launch(self.inst, "and now this", Decimal("1"), SID)
        self.assertEqual(list(launch.argv)[-2:], ["--session", SID])
        self.assertEqual(launch.stdin, "and now this")
        with self.assertRaises(ValueError):
            agents.McodeAdapter(self.settings).launch(self.inst, "x", Decimal("1"), "ses_short")

    def test_the_sandbox_gives_the_instance_that_one_folder_and_only_mcode_gets_it(self):
        launch = agents.mcode_launch(self.inst, self.settings, ["/bin/true"], "")
        profile = launcher.build_profile(self.inst, (self.root / "kernel",), launch)
        self.assertIn(f'(allow file-read* file-write* (subpath "{self.root / "data"}"))', profile)
        self.assertEqual(launcher.adopt_login(self.inst, launch), "")
        other = dataclasses.replace(self.inst, program="claude-code")
        for use in (lambda: launcher.build_profile(other, (self.root / "kernel",), launch),
                    lambda: launcher.build_env(other, launch), lambda: launcher.adopt_login(other, launch)):
            with self.assertRaises(ValueError):
                use()


@mock.patch.object(launcher, "SYSTEM", "darwin")  # no other system has a keychain
class Keychain(unittest.TestCase):
    """A home whose seats do not include Claude Code gives its instances no keychain (the owner's decision of
    2026-12-15): project Runs there need no Claude login."""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve() / "home"
        (self.home / "kernel").mkdir(parents=True)
        self.mcode = {"node": "/opt/node/bin/node", "cli": "/opt/mcode/cli.js", "data_dir": "/opt/sia/mcode-data",
                      "model": "minimax/MiniMax-M4"}

    def kernel(self, agent: dict) -> Kernel:
        raw = {"limits": {"per_attempt_usd": 1, "per_attempt_minutes": 1}, "agent": agent, "mcode": self.mcode,
               "network": {"proxy": None}, "github": {"kind": "local"}}
        (self.home / "kernel" / "config.json").write_text(json.dumps(raw))
        return Kernel(self.home)

    def test_a_minimax_home_runs_projects_without_a_claude_login(self):
        k = self.kernel({"slots": [{"implementer": "mcode", "reviewer": "mcode"}]})
        self.assertFalse(k.keychain)
        self.assertEqual(project_flow.keychain_problem(k, {"programs": {"implementer": "mcode", "reviewer": "mcode"}}), "")
        inst = launcher.Instance("implementer", self.home / "attempt", self.home / "state", program="mcode",
                                 login_dir=Path("/opt/sia/mcode-data"), keychain=k.keychain)
        profile = launcher.build_profile(inst, (self.home / "kernel",),
                                         launcher.Launch(("/bin/true",), secret="mcode-data"))
        self.assertNotIn("Keychains", profile)

    def test_a_claude_seat_still_needs_its_login(self):
        k = self.kernel({"slots": [{"implementer": "claude-code", "reviewer": "mcode"}]})
        self.assertTrue(k.keychain)
        self.assertIn("needs only the Kernel to be able to push", project_flow.keychain_problem(k, {}))
        self.assertFalse(self.kernel({"slots": [{"implementer": "codex", "reviewer": "mcode"}]}).keychain)

    def test_a_config_that_does_not_read_keeps_the_careful_answer(self):
        (self.home / "kernel" / "config.json").write_text(json.dumps({"agent": {"adapter": "mcode"}}))
        self.assertTrue(Kernel(self.home).keychain)


class DataDirectory(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.home = self.root / "home"
        self.node, self.cli, self.data = self.root / "node", self.root / "cli.js", self.home / "mcode-data"
        self.node.write_text("")
        self.cli.write_text("")

    def settings(self, data=None) -> agents.Mcode:
        return agents.Mcode(self.node, self.cli, data or self.data, "minimax/MiniMax-M4", 40)

    def sign_in(self, native_delete: bool = True) -> None:
        (self.data / "auth" / "prod" / "cn" / "mcode-public").mkdir(parents=True)
        (self.data / "auth" / "prod" / "cn" / "mcode-public" / "auth-state.json").write_text("{}")
        if native_delete:
            (self.data / "config.yaml").write_text("permission:\n  nativeDelete: true\n")

    def test_ready_when_the_programs_are_there_and_the_login_is_stored(self):
        self.sign_in()
        with mock.patch.object(launcher, "hidden", return_value=False):
            self.assertEqual(agents.mcode_problem(self.settings(), self.home), "")

    def test_the_instance_gets_the_configured_directory_as_its_login_directory(self):
        self.sign_in()
        k = mock.Mock(home=self.home, config=mock.Mock(raw=lambda: {"mcode": {"data_dir": str(self.data)}}))
        self.assertEqual(agents.login_dir(k, "mcode"), self.data)
        self.assertEqual(agents.login_dir(k, "codex"), self.home / "codex-login")

    def test_without_native_deletes_it_does_not_start(self):
        self.sign_in(native_delete=False)
        with mock.patch.object(launcher, "hidden", return_value=False):
            self.assertIn("nativeDelete", agents.mcode_problem(self.settings(), self.home))

    def test_what_is_missing_is_said(self):
        self.sign_in()
        inside = self.home / "kernel" / "mcode-data"
        inside.mkdir(parents=True)
        empty = self.root / "empty"
        empty.mkdir()
        link = self.root / "linked-data"
        link.symlink_to(self.data)
        with mock.patch.object(launcher, "hidden", return_value=False):
            self.assertIn("Cannot find the Node.js program", agents.mcode_problem(
                dataclasses.replace(self.settings(), node=self.root / "no-node"), self.home))
            self.assertIn("does not exist yet", agents.mcode_problem(self.settings(self.root / "no-data"), self.home))
            self.assertIn("login is not in", agents.mcode_problem(self.settings(empty), self.home))
            self.assertIn("may not be", agents.mcode_problem(self.settings(inside), self.home))
            self.assertIn("not a folder at its own path", agents.mcode_problem(self.settings(link), self.home))
        with mock.patch.object(launcher, "hidden", return_value=True):
            self.assertIn("sandbox cannot read it", agents.mcode_problem(self.settings(), self.home))
