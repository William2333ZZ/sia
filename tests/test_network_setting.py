"""How this machine reaches the internet is a Kernel setting (kernel config "network", launcher.checked_network):
through a proxy, or directly. Agents, the Claude login, the login checks and the Kernel's own gh and git all go that
way, and nothing falls back to a built-in address.

python3 -m unittest tests.test_network_setting -v
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from kernel import cli, claude_login, github_channel, launcher, limits, project_tree
from kernel.supervisor import Kernel

REPO = Path(__file__).resolve().parent.parent
HERE = {"proxy": "http://127.0.0.1:7890"}
ELSEWHERE = {"proxy": "http://proxy.example.net:3128"}
DIRECT = {"proxy": None}
OUTER = {"PATH": "/usr/bin:/bin", "HTTPS_PROXY": "http://127.0.0.1:1111", "https_proxy": "http://127.0.0.1:1111",
         "ALL_PROXY": "socks5://127.0.0.1:1112", "all_proxy": "socks5://127.0.0.1:1112", "NO_PROXY": "localhost"}


class Case(unittest.TestCase):
    def setUp(self) -> None:
        was = launcher.network()
        self.addCleanup(launcher.use_network, was)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.d = Path(os.path.realpath(tmp.name))
        (self.d / "attempt" / "impl").mkdir(parents=True)
        (self.d / "attempt" / "review").mkdir()
        self.inst = launcher.Instance("implementer", self.d / "attempt", self.d / "state")

    def use(self, value) -> None:
        launcher.use_network(launcher.checked_network(value))

    def ports(self) -> list[str]:
        return re.findall(r'\(allow network-outbound \(remote ip4 "(localhost:[0-9*]+)"\)\)',
                          launcher.build_profile(self.inst))


class TheSetting(Case):
    def test_forms_it_accepts(self):
        self.assertEqual(launcher.checked_network(HERE).proxy, launcher.Proxy("http://127.0.0.1:7890", "127.0.0.1", 7890))
        self.assertEqual(launcher.checked_network({"proxy": "http://LocalHost:8080/"}).proxy.url, "http://localhost:8080")
        self.assertEqual(launcher.checked_network(ELSEWHERE).proxy.host, "proxy.example.net")
        self.assertEqual(launcher.checked_network(DIRECT), launcher.Network(said=True))

    def test_anything_else_is_refused_without_echoing_it(self):
        for value in ({"proxy": "https://127.0.0.1:7890"}, {"proxy": "socks5://127.0.0.1:7891"},
                      {"proxy": "http://user:hunter2@127.0.0.1:7890"}, {"proxy": "http://127.0.0.1"},
                      {"proxy": "http://127.0.0.1:0"}, {"proxy": "http://127.0.0.1:70000"},
                      {"proxy": "http://127.0.0.1:7890/path"}, {"proxy": "http://[::1]:7890"}, {"proxy": 7890},
                      {"proxy": "http://-bad-:1"}, {}, {"proxy": None, "also": 1}, None, "http://127.0.0.1:7890"):
            with self.subTest(value=value), self.assertRaises(limits.ConfigError) as e:
                launcher.checked_network(value)
            self.assertNotIn("hunter2", str(e.exception))
            self.assertIn('"network": {"proxy": null}', str(e.exception))

    def test_left_out_it_is_refused_when_required_and_unsaid_otherwise(self):
        with self.assertRaises(limits.ConfigError) as e:
            launcher.checked_network()
        self.assertIn("does not say how this machine reaches the internet", str(e.exception))
        self.assertEqual(launcher.checked_network(required=False), launcher.Network(said=False))

    def test_the_kernel_names_no_proxy_address_of_its_own(self):
        found = [f"{p.relative_to(REPO)}:{n}" for root in ("kernel", "guard", "bin")
                 for p in sorted((REPO / root).rglob("*")) if p.is_file() and "vendor" not in p.parts
                 and p.suffix in ("", ".py") for n, line in enumerate(p.read_text(errors="replace").splitlines(), 1)
                 if "7890" in line]
        self.assertEqual(found, [], "the owner's proxy port is nobody else's")


@mock.patch.object(launcher, "SYSTEM", "darwin")  # the profile and the environment of the macOS sandbox
class Instances(Case):
    def test_a_proxy_on_this_machine_opens_its_port_and_is_in_the_environment(self):
        self.use(HERE)
        self.assertEqual(self.ports(), ["localhost:7890"])
        env = launcher.build_env(self.inst)
        self.assertEqual((env["HTTPS_PROXY"], env["HTTP_PROXY"]), ("http://127.0.0.1:7890",) * 2)
        self.assertEqual(env["NO_PROXY"], "localhost,127.0.0.1,::1,.local")

    def test_a_proxy_elsewhere_is_in_the_environment_and_opens_no_local_port(self):
        self.use(ELSEWHERE)
        self.assertEqual(self.ports(), [])
        self.assertEqual(launcher.build_env(self.inst)["HTTPS_PROXY"], "http://proxy.example.net:3128")

    def test_directly_no_proxy_variable_and_no_local_port(self):
        for value in (DIRECT, launcher.UNSAID):
            with self.subTest(value=value):
                launcher.use_network(launcher.checked_network(value, required=False))
                profile = launcher.build_profile(self.inst)
                self.assertEqual(self.ports(), [])
                self.assertIn('(deny network-outbound (remote ip4 "localhost:*"))', profile)
                self.assertIn('(deny network-outbound (remote ip6 "*:*"))', profile)
                self.assertIn('(deny network-outbound (remote unix-socket))', profile)
                self.assertFalse([k for k in launcher.build_env(self.inst) if "PROXY" in k and k != "NO_PROXY"])

    def test_the_proxy_case_differs_from_the_direct_one_by_one_rule_and_two_variables(self):
        self.use(DIRECT)
        direct, direct_env = launcher.build_profile(self.inst).splitlines(), launcher.build_env(self.inst)
        self.use(HERE)
        proxied, proxied_env = launcher.build_profile(self.inst).splitlines(), launcher.build_env(self.inst)
        self.assertEqual([x for x in proxied if x not in direct],
                         ['(allow network-outbound (remote ip4 "localhost:7890"))'])
        self.assertEqual([x for x in direct if x not in proxied], [])
        self.assertEqual(set(proxied_env) - set(direct_env), {"HTTPS_PROXY", "HTTP_PROXY"})


    def test_no_instance_can_listen_on_a_port_of_sias_page(self):
        for value in (HERE, ELSEWHERE, DIRECT):
            with self.subTest(value=value):
                self.use(value)
                rules = [x for x in launcher.build_profile(self.inst).splitlines() if "network-bind" in x]
                self.assertEqual(rules, [f'(deny network-bind (local {family} "*:{port}"))'
                                         for port in launcher.PAGE_PORTS for family in ("ip4", "ip6")])

    def test_network_rules_use_only_the_per_family_forms(self):
        # On macOS 26 a profile that mixes the generic forms (ip, tcp, udp) with the per-family ones (ip4, ip6, tcp4,
        # ...) stops applying the generic rule to the other family: this machine's IPv4 addresses reopened in the real
        # sandbox. So no network filter here is generic, for any setting or program.
        launcher.use_program_env(launcher.checked_program_env({"codex": {"https_proxy": "http://127.0.0.1:7890",
                                                                         "all_proxy": "socks5://127.0.0.1:7891"}}))
        self.addCleanup(launcher.use_program_env, {name: launcher.program_env(name) for name in ("codex",)})
        codex = launcher.Instance("implementer", self.d / "attempt", self.d / "state", "codex", self.d / "login")
        for value in (HERE, ELSEWHERE, DIRECT):
            for inst in (self.inst, codex):
                with self.subTest(value=value, program=inst.program):
                    self.use(value)
                    rules = [x for x in launcher.build_profile(inst).splitlines() if "network" in x]
                    self.assertTrue(rules)
                    generic = [x for x in rules if re.search(r'\(remote (ip|tcp|udp) ', x)]
                    self.assertEqual(generic, [])
                    self.assertIn('(deny network-outbound (remote ip6 "*:*"))', rules)


class TheKernelsOwnPrograms(Case):
    def test_outside_env_replaces_every_proxy_variable_with_the_setting(self):
        self.use(HERE)
        env = launcher.outside_env(OUTER)
        self.assertEqual(env, {"PATH": "/usr/bin:/bin", "NO_PROXY": "localhost",
                               "HTTPS_PROXY": "http://127.0.0.1:7890", "HTTP_PROXY": "http://127.0.0.1:7890"})
        self.use(DIRECT)
        self.assertEqual(launcher.outside_env(OUTER), {"PATH": "/usr/bin:/bin", "NO_PROXY": "localhost"})
        launcher.use_network(launcher.checked_network(required=False))
        self.assertEqual(launcher.outside_env(OUTER), OUTER)

    def test_gh_and_git_go_as_the_setting_says(self):
        seen = []

        def run(argv, *a, env=None, **kw):
            seen.append((argv, env))
            out = "" if kw.get("text") else b""
            return subprocess.CompletedProcess(argv, 0, out, out)
        for value, flag in ((HERE, ["-c", "http.proxy=http://127.0.0.1:7890"]), (DIRECT, [])):
            seen.clear()
            self.use(value)
            with mock.patch.dict(os.environ, OUTER, clear=True), \
                    mock.patch.object(github_channel.subprocess, "run", run), \
                    mock.patch.object(project_tree.subprocess, "run", run):
                github_channel.GhGitHub("someone/repo", gh="/usr/bin/false")._run("issue", "view", "1")
                project_tree.git(self.d / "repo.git", "ls-remote", "https://github.com/someone/repo.git", network=True)
            (gh, gh_env), (git, git_env) = seen
            with self.subTest(value=value):
                self.assertEqual(gh_env, launcher.outside_env(OUTER))
                self.assertEqual([x for x in git if "proxy" in x], flag[1:])
                self.assertEqual({k: v for k, v in git_env.items() if "PROXY" in k.upper()},
                                 {k: v for k, v in launcher.outside_env(OUTER).items() if "PROXY" in k.upper()})


class Homes(Case):
    def home(self, programs, network=launcher.UNSAID, **more) -> Path:
        home = self.d / "home"
        (home / "kernel").mkdir(parents=True, exist_ok=True)
        raw = {"limits": {"per_attempt_usd": 5, "per_attempt_minutes": 60},
               "agent": {"slots": [{"implementer": p, "reviewer": p} for p in programs]},
               **({} if network is launcher.UNSAID else {"network": network}), **more}
        (home / "kernel" / "config.json").write_text(json.dumps(raw))
        return home

    def test_a_home_with_a_real_program_must_say_and_one_of_test_programs_need_not(self):
        claude = self.d / "claude"
        claude.write_bytes(b"\xcf\xfa\xed\xfe" + bytes(60))  # a Mach-O header: SIA only looks at the file here
        claude.chmod(0o755)
        k = Kernel(self.home(["claude-code"], tools={"claude-code": str(claude)}))
        self.addCleanup(launcher.use_tools, dict(launcher._tools))
        # As on a Mac, where this temporary folder is hidden from the sandbox: on Linux it says first that Claude Code is an
        # experiment there.
        with mock.patch.multiple(launcher, SYSTEM="darwin", READ_DENY_ROOTS=(*launcher.READ_DENY_ROOTS, str(self.d))), \
                self.assertRaises(limits.ConfigError) as e:
            k.config.startable(k)
        self.assertIn('Add "network": {"proxy": "http://HOST:PORT"}', str(e.exception))
        k = Kernel(self.home(["fake"]))
        k.config.startable(k)
        self.assertEqual(launcher.network(), launcher.Network(said=False))
        k = Kernel(self.home(["fake"], HERE))
        k.config.startable(k)
        self.assertEqual(launcher.network().proxy.port, 7890)

    def test_claude_login_refuses_until_the_home_says_and_then_uses_the_setting(self):
        got = []

        def login(kernel_dir, binary, env=None, *a, **kw):
            got.append(env)
            return 0, "stored"
        home = self.home(["fake"])
        with mock.patch.object(claude_login, "run", login), mock.patch.dict(os.environ, OUTER, clear=True), \
                mock.patch("builtins.print") as said:
            self.assertEqual(cli.main(["--home", str(home), "claude-login"]), 2)
            self.assertEqual(got, [])
            self.assertIn("does not say how this machine reaches the internet", "".join(call.args[0] for call in said.call_args_list))
            self.home(["fake"], DIRECT)
            self.assertEqual(cli.main(["--home", str(home), "claude-login"]), 0)
        self.assertEqual(got, [{"PATH": "/usr/bin:/bin", "NO_PROXY": "localhost"}])


if __name__ == "__main__":
    unittest.main()
