"""The Kernel config's program_env: extra proxy variables given to one agent program."""
import unittest
from pathlib import Path

from kernel import launcher
from kernel.launcher import ConfigError

GOOD = {"codex": {"https_proxy": "http://127.0.0.1:7890", "http_proxy": "http://127.0.0.1:7890",
                  "all_proxy": "socks5://127.0.0.1:7891"}}


class ProgramEnv(unittest.TestCase):
    def tearDown(self):
        launcher.use_program_env({})

    def test_nothing_written_changes_nothing(self):
        launcher.use_program_env(launcher.checked_program_env(None))
        self.assertEqual(launcher.program_env("codex"), {})
        self.assertEqual(launcher.program_ports("codex"), ())

    def test_only_the_named_program_gets_it(self):
        launcher.use_program_env(launcher.checked_program_env(GOOD))
        self.assertEqual(launcher.program_env("codex"), GOOD["codex"])
        self.assertEqual(launcher.program_ports("codex"), ("localhost:7890", "localhost:7891"))
        self.assertEqual(launcher.program_env("claude-code"), {})
        self.assertEqual(launcher.program_ports("claude-code"), ())

    def test_bad_shapes_are_refused(self):
        for bad in ("x", {"codex": "x"}, {"other": {}}, {"codex": {"PATH": "/tmp"}},
                    {"codex": {"all_proxy": "socks5://example.com:1080"}}, {"codex": {"all_proxy": "socks5://127.0.0.1"}},
                    {"codex": {"https_proxy": "http://127.0.0.1:7890/x"}}, {"codex": {"https_proxy": 7890}},
                    {"codex": {"no_proxy": "a b"}}):
            with self.subTest(bad=bad), self.assertRaises(ConfigError):
                launcher.checked_program_env(bad)

    def test_the_sandbox_opens_exactly_those_ports_for_that_program(self):
        launcher.use_program_env(launcher.checked_program_env(GOOD))
        root = Path("/nonexistent")
        codex = launcher.Instance("implementer", root / "a", root / "s", "codex", root / "login")
        claude = launcher.Instance("implementer", root / "a", root / "s")
        self.assertIn('(remote ip4 "localhost:7891")', launcher.build_profile(codex))
        self.assertEqual(launcher.build_env(codex)["all_proxy"], "socks5://127.0.0.1:7891")
        self.assertNotIn("all_proxy", launcher.build_env(claude))
        self.assertNotIn("7891", launcher.build_profile(claude))


if __name__ == "__main__":
    unittest.main()
