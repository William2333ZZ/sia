"""Where the programs the Kernel runs are (launcher.find): the Kernel config's "tools", else where each one's installer
puts it, else PATH. A program that is not there is "not installed (looked in ...)", never a login failure, and an
instance gets exactly the file found.

python3 -m unittest tests.test_finding_programs -v
"""

from __future__ import annotations

import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

from kernel import agents, cli, launcher, limits, login_check
from kernel.supervisor import Kernel


class Case(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.d = Path(os.path.realpath(tmp.name))
        self.addCleanup(launcher.use_tools, dict(launcher._tools))
        launcher.use_tools({})
        self.home = self.d / "person"  # an empty home folder: nothing installed there
        self.home.mkdir()
        # The sandbox of a Mac hides this temporary folder. One of another system may lie elsewhere.
        for patch in (mock.patch.object(launcher, "HOME", self.home),
                      mock.patch.object(launcher, "READ_DENY_ROOTS", (*launcher.READ_DENY_ROOTS, str(self.d))),
                      mock.patch.dict(os.environ, {"PATH": str(self.d / "nowhere")})):
            patch.start()
            self.addCleanup(patch.stop)

    def kernel(self, program: str) -> Kernel:
        (self.d / "sia" / "kernel").mkdir(parents=True)
        (self.d / "sia" / "kernel" / "config.json").write_text(json.dumps({
            "limits": {"per_attempt_usd": 5, "per_attempt_minutes": 60}, "network": {"proxy": None},
            "agent": {"slots": [{"implementer": program, "reviewer": program}]},
            "tools": {program: str(self.d / "gone")}}))
        return Kernel(self.d / "sia")

    def program(self, rel: str) -> Path:
        f = self.d / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text("#!/bin/sh\necho 'fake 1.2.3'\n")
        f.chmod(0o755)
        return f


class Finding(Case):
    def test_the_config_names_it_there_and_nowhere_else(self):
        f = self.program("opt/claude")
        launcher.use_tools(launcher.checked_tools({"claude-code": str(f)}))
        self.assertEqual(launcher.find("claude-code").path, str(f))
        launcher.use_tools(launcher.checked_tools({"claude-code": str(self.d / "gone")}))
        found = launcher.find("claude-code")
        self.assertIsNone(found.path)
        self.assertEqual(found.missing(), f"Claude Code is not installed (looked in {self.d / 'gone'})")

    def test_where_its_installer_puts_it_then_path(self):
        missing = launcher.find("claude-code")
        self.assertIsNone(missing.path)
        self.assertEqual(missing.missing(), f"Claude Code is not installed (looked in {self.home}/.local/bin/claude, "
                                            f"PATH ({self.d / 'nowhere'}))")
        on_path = self.program("nowhere/claude")
        self.assertEqual(launcher.find("claude-code").path, str(on_path))
        installed = self.program("person/.local/bin/claude")
        self.assertEqual(launcher.find("claude-code").path, str(installed))  # the installer's place comes first
        self.assertEqual(launcher.claude_binary(), Path(os.path.realpath(installed)))

    def test_a_link_runs_as_the_file_it_points_to(self):
        target = self.program("person/.local/share/claude/versions/9.9.9")
        link = self.home / ".local" / "bin" / "claude"
        link.parent.mkdir(parents=True)
        link.symlink_to(target)
        self.assertEqual(launcher.find("claude-code").path, str(link))
        self.assertEqual(launcher.claude_binary(), target)

    def test_a_file_that_is_not_executable_is_not_found(self):
        f = self.program("nowhere/git")
        f.chmod(0o644)
        self.assertIsNone(launcher.find("git").path)

    def test_the_tools_setting_is_checked(self):
        for value in ({"claude-code": "relative/claude"}, {"fake": "/bin/sh"}, {"opencode": "/bin/sh"},
                      {"gh": 1}, {"gh": "/a\nb"}, ["gh"]):
            with self.subTest(value=value), self.assertRaises(limits.ConfigError):
                launcher.checked_tools(value)
        self.assertEqual(launcher.checked_tools(None), {})

    def test_git_is_the_one_on_path_and_the_setting_cannot_name_another(self):
        # The Kernel runs plain "git" in many places, so only PATH's git is the one that runs: find reports that one,
        # and a "tools" entry naming another would be ignored, so it is refused.
        with self.assertRaises(limits.ConfigError) as e:
            launcher.checked_tools({"git": str(self.program("opt/git"))})
        self.assertIn("cannot name git", str(e.exception))
        self.assertNotIn("git", launcher.tool_names())
        self.assertIsNone(launcher.find("git").path)
        on_path = self.program("nowhere/git")
        self.assertEqual(launcher.find("git").path, str(on_path))
        self.assertEqual(launcher.find("git").looked, ("PATH",))

    def test_version_runs_it_with_a_home_of_its_own(self):
        f = self.program("nowhere/git")
        f.write_text('#!/bin/sh\necho "git version 9 $HOME"\n')
        text = launcher.version(launcher.find("git"))
        self.assertTrue(text.startswith("git version 9 "), text)
        self.assertNotIn(str(self.home), text)
        self.assertFalse(Path(text.split()[-1]).exists())  # its home was a throwaway, gone again
        self.assertEqual(launcher.version(launcher.find("claude-code")), "")  # not installed: nothing to ask


class NotInstalledIsNotALoginFailure(Case):
    def test_every_real_program_says_it_is_not_installed(self):
        for program, plain in (("claude-code", "Claude Code"), ("codex", "Codex")):
            with self.subTest(program=program):
                launcher.use_tools({program: str(self.d / "gone")})
                why = agents.from_config({"slots": [{"implementer": program, "reviewer": program}]}) \
                    .adapters[program].unready(None)
                self.assertEqual(why.why, f"{plain} is not installed (looked in {self.d / 'gone'})")
                self.assertIn('"tools"', why.fix)
                text = login_check.check(None, program)
                self.assertTrue(text.startswith(f"{plain} is not installed"), text)
                self.assertNotIn("登录", text)

    def test_claude_login_says_not_installed_and_runs_nothing(self):
        self.kernel("claude-code")
        out = io.StringIO()
        with redirect_stdout(out), mock.patch("pty.fork") as fork:
            code = cli.main(["--home", str(self.d / "sia"), "claude-login"])
        self.assertEqual(code, 2)
        self.assertIn(f"Claude Code is not installed (looked in {self.d / 'gone'})", out.getvalue())
        fork.assert_not_called()

    def test_startable_refuses_with_where_it_looked(self):
        k = self.kernel("claude-code")
        # On Linux it says first that Claude Code is an experiment there.
        with mock.patch.object(launcher, "SYSTEM", "darwin"), self.assertRaises(limits.ConfigError) as e:
            k.config.startable(k)
        self.assertIn(f"Claude Code is not installed (looked in {self.d / 'gone'})", str(e.exception))


class AnInstallTheSandboxCannotRead(Case):
    """A program found in a place the sandbox hides runs there only as one native file (its read rule names that file
    alone). A script there, such as Claude Code installed by npm into the home folder, is reported as such, with the
    fix, never as a login failure; the sandbox is not widened for it."""

    def npm_install(self) -> Path:
        script = self.program("person/.npm-global/lib/node_modules/@anthropic-ai/claude-code/cli.js")
        script.write_text("#!/usr/bin/env node\n")
        (self.d / "nowhere").mkdir()
        (self.d / "nowhere" / "claude").symlink_to(script)
        return script

    def test_a_script_in_the_home_folder_is_named_with_the_native_build_as_the_fix(self):
        script = self.npm_install()
        unready = agents.not_installed("claude-code")
        self.assertEqual(unready.why, f"Claude Code is installed where the sandbox cannot read it "
                                      f"({self.d / 'nowhere' / 'claude'}, which runs {script}: a script whose "
                                      f"interpreter and files are in a folder the sandbox hides)")
        self.assertTrue(unready.fix.startswith("Install the native build (curl -fsSL https://claude.ai/install.sh | "
                                               "bash); the Kernel looks there first."), unready.fix)
        with mock.patch.object(login_check, "_check_claude") as live:
            text = login_check.check(None, "claude-code")
        live.assert_not_called()
        self.assertTrue(text.startswith("Claude Code is installed where the sandbox cannot read it"), text)
        self.assertEqual(launcher.program_files(), [str(script)])  # no wider rule than before: the file alone

    def test_the_native_build_there_is_fine(self):
        self.npm_install()
        native = self.program("person/.local/bin/claude")
        native.write_bytes(b"\xcf\xfa\xed\xfe" + bytes(60))  # a Mach-O header: what the native installer puts there
        self.assertEqual(launcher.find("claude-code").path, str(native))
        self.assertIsNone(agents.not_installed("claude-code"))

    def test_a_script_in_a_place_the_sandbox_reads_is_fine(self):
        self.npm_install()
        with mock.patch.object(launcher, "hidden", lambda path: False):
            self.assertIsNone(agents.not_installed("claude-code"))

    def test_doctor_says_it_instead_of_a_login_failure(self):
        from kernel import doctor
        self.npm_install()
        k = self.kernel("claude-code")
        raw = json.loads(k.config.real.read_text())
        del raw["tools"]
        k.config.real.write_text(json.dumps(raw))
        with mock.patch.object(login_check, "_check_claude") as live, mock.patch.object(launcher, "SYSTEM", "darwin"):
            checks = doctor._programs(k, raw)
        live.assert_not_called()
        self.assertFalse(checks[0].ok)
        self.assertEqual([c.ok for c in checks[1:]], [False])
        self.assertTrue(checks[1].says.startswith("Claude Code is installed where the sandbox cannot read it"))
        self.assertIn("Install the native build", checks[1].fix)


@mock.patch.object(launcher, "SYSTEM", "darwin")  # the profile and the folders of the macOS sandbox
class TheSandboxGetsExactlyTheFileFound(Case):
    def setUp(self) -> None:
        super().setUp()
        (self.d / "attempt" / "impl").mkdir(parents=True)
        (self.d / "attempt" / "review").mkdir()
        self.inst = launcher.Instance("implementer", self.d / "attempt", self.d / "state")

    def read_rules(self) -> str:
        profile = launcher.build_profile(self.inst).splitlines()
        return next(x for x in profile if x.startswith("(allow file-read* (literal"))

    def test_a_program_in_a_hidden_place_gets_a_rule_for_its_file_alone(self):
        target = self.program("person/.local/share/claude/versions/9.9.9")
        (self.home / ".local" / "bin").mkdir(parents=True)
        (self.home / ".local" / "bin" / "claude").symlink_to(target)
        self.assertTrue(launcher.hidden(str(target)))
        self.assertIn(f'(literal "{target}")', self.read_rules())
        self.assertNotIn(".local/bin", self.read_rules())

    def test_a_program_in_an_open_place_gets_no_rule(self):
        launcher.use_tools({"claude-code": "/bin/echo", "codex": "/bin/echo", "gh": "/usr/bin/true"})
        self.assertEqual(launcher.program_files(), [])
        self.assertNotIn('(literal "/bin/echo")', launcher.build_profile(self.inst))

    def test_gh_off_the_instances_path_is_linked_in_and_named_by_its_file(self):
        gh = self.program("tools/gh")
        launcher.use_tools({"gh": str(gh)})
        launcher.prepare_state(self.inst)
        self.assertEqual(os.readlink(self.inst.bin / "gh"), str(gh))
        self.assertIn(f"\thelper = !{gh} auth git-credential\n", (self.inst.home / ".gitconfig").read_text())
        self.assertIn(f'(literal "{gh}")', self.read_rules())
        launcher.use_tools({"gh": str(self.d / "gone")})
        launcher.prepare_state(self.inst)
        self.assertFalse(os.path.lexists(self.inst.bin / "gh"))
        self.assertNotIn("helper = !", (self.inst.home / ".gitconfig").read_text())


if __name__ == "__main__":
    unittest.main()
