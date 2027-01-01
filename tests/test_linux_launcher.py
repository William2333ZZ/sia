"""Linux sandbox arguments, and one Run done "with the system taken for Linux and bwrap faked" (ADR-0030).
Whether it isolates is checked with the real bwrap by test_linux_isolation.py."""

import os
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from types import SimpleNamespace
from pathlib import Path
from unittest import mock

from kernel import agents, launcher, sandbox_run
from kernel.limits import ConfigError
from tests.linux_pretend import pretend_linux
from tests.test_version_store import GOOD_IMPL, VersionTestCase

REAL_VERSION = launcher.bwrap_version

class Linux(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(os.path.realpath(tempfile.mkdtemp()))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        for d in ("a/impl", "a/review", "s"):
            (self.tmp / d).mkdir(parents=True)
        for name, value in (("SYSTEM", "linux"), ("BWRAP", "/bin/sh"), ("bwrap_version", lambda: (0, 9))):
            p = mock.patch.object(launcher, name, value)
            p.start()
            self.addCleanup(p.stop)

    def inst(self, role="implementer", **kw):
        return launcher.Instance(role, self.tmp / "a", self.tmp / "s", keychain=False, **kw)

    def binds(self, argv):
        """[(read-only or writable, the outside path)], in order. /tmp is the one bind whose path differs inside: see tmp_bind()."""
        out, i = [], 1
        while argv[i] != "--":
            if argv[i] in ("--ro-bind", "--bind") and argv[i + 2] != "/tmp":
                self.assertEqual(argv[i + 1], argv[i + 2], "the path is the same inside and out")
                out.append((argv[i], argv[i + 1]))
            if argv[i] in ("--ro-bind", "--bind"):
                i += 2
            i += 1
        return out

    def tmp_bind(self, argv):
        """(how the sandbox's /tmp is mounted, the folder outside it is)."""
        own = argv[:argv.index("--")]
        at = [i for i, x in enumerate(own) if x == "/tmp"]
        self.assertEqual(len(at), 1, own)
        return own[at[0] - 2], own[at[0] - 1]


class Arguments(Linux):
    def test_nothing_is_shared_and_the_command_comes_last(self):
        argv = launcher.sandboxed_argv(self.inst(), ["echo", "--bind", "/", "/"])
        own = argv[:argv.index("--")]
        for flag in ("--unshare-all", "--die-with-parent", "--new-session"):
            self.assertIn(flag, own)
        self.assertEqual(own[own.index("--cap-drop") + 1], "ALL")
        self.assertEqual(self.tmp_bind(argv), ("--bind", str(self.tmp / "s" / "tmp")))
        self.assertNotIn("--tmpfs", own)
        self.assertEqual(argv[argv.index("--") + 1:], launcher.no_core(["echo", "--bind", "/", "/"]))
        self.assertFalse([x for x in own if x.startswith("--share")])
        # devices, the machine's terminals among them: only the few in a /dev that bubblewrap makes for this sandbox
        self.assertEqual([own[i + 1] for i, x in enumerate(own) if x == "--dev"], ["/dev"])
        self.assertFalse([x for x in own if x.startswith("--dev-bind") or x.startswith("/dev/")])

    def test_every_command_starts_with_no_core_dump_it_could_raise_again(self):
        # Run outside any sandbox: the boot sets the core limit to 0 soft and hard, hands the command its stdin, the
        # pipes passed to it and SIGPIPE at its default, then becomes that command.
        r_fd, w_fd = os.pipe()
        os.write(w_fd, b"handed")
        os.close(w_fd)
        check = ("import os, resource, sys\n"
                 "print(resource.getrlimit(resource.RLIMIT_CORE))\n"
                 "try:\n"
                 "    resource.setrlimit(resource.RLIMIT_CORE, (0, resource.RLIM_INFINITY)); print('raised')\n"
                 "except (OSError, ValueError):\n"
                 "    print('not raised')\n"
                 "print(os.read(int(sys.argv[1]), 10).decode(), sys.stdin.read())\n")
        try:
            r = subprocess.run(launcher.no_core([sys.executable, "-c", check, str(r_fd)]), input="stdin",
                               capture_output=True, text=True, pass_fds=(r_fd,), timeout=30)
        finally:
            os.close(r_fd)
        self.assertEqual(r.stdout.splitlines(), ["(0, 0)", "not raised", "handed stdin"], r.stderr)
        r = subprocess.run(launcher.no_core(["/bin/sh", "-c", "kill -PIPE $$; echo survived"]), capture_output=True,
                           text=True, timeout=30)
        self.assertEqual((r.returncode, r.stdout), (-signal.SIGPIPE, ""))  # not ignored, as Python left it
        r = subprocess.run(launcher.no_core(["no-such-program-here"]), capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 1)
        self.assertIn("no-such-program-here", r.stderr)

    def test_agents_cannot_make_user_namespaces_where_bubblewrap_can_stop_them(self):
        for version, stopped in (((0, 9), True), ((0, 8), True), ((1, 0), True), ((0, 6), False), (None, False)):
            with self.subTest(version), mock.patch.object(launcher, "bwrap_version", lambda: version):
                argv = launcher.sandboxed_argv(self.inst(), ["true"])
                own = argv[:argv.index("--")]
                self.assertEqual("--disable-userns" in own, stopped)
                self.assertEqual("--unshare-user" in own, stopped)  # --disable-userns refuses to run without it
                self.assertIn("--unshare-all", own)

    def test_the_version_is_read_from_bwrap_itself(self):
        fake = self.tmp / "bwrap"
        for said, want in (("bubblewrap 0.8.0\n", (0, 8)), ("bubblewrap 0.11.1\n", (0, 11)), ("bwrap\n", None)):
            with self.subTest(said):
                fake.write_text(f"#!/bin/sh\nprintf '{said}'\n")
                fake.chmod(0o755)
                launcher._bwrap_versions.clear()
                with mock.patch.object(launcher, "BWRAP", str(fake)), \
                        mock.patch.object(launcher, "bwrap_version", REAL_VERSION):
                    self.assertEqual(launcher.bwrap_version(), want)
        launcher._bwrap_versions.clear()

    def test_only_the_own_zone_and_state_are_writable_and_come_after_the_read_only_site(self):
        for role, zone in (("implementer", "a/impl"), ("reviewer", "a/review"), (launcher.TRIAGE, "a/review"),
                           (launcher.KEEPER, "a/review"), (launcher.ORCHESTRATOR, None)):
            binds = self.binds(launcher.sandboxed_argv(self.inst(role), ["true"]))
            site = binds.index(("--ro-bind", str(self.tmp / "a")))
            fixed = [str(self.tmp / "s/home"), str(self.tmp / "s/home/.claude")] if role in launcher.TOOLS_BY_ROLE else []
            writable = [p for kind, p in binds if kind == "--bind"]  # the fixed folders: mount points inside the state
            self.assertEqual(writable, [str(self.tmp / "s"), *fixed] + ([str(self.tmp / zone)] if zone else []), role)
            self.assertTrue(all(i > site for i, (kind, _) in enumerate(binds) if kind == "--bind"), role)

    def test_a_role_with_fewer_tools_cannot_change_its_settings(self):
        # macOS denies the writes (build_profile); Linux mounts: the home and its .claude folder become mount points
        # (no rename, no removal) and each settings file is mounted read-only over itself, after the state.
        for role in launcher.TOOLS_BY_ROLE:
            inst = self.inst(role)
            launcher.prepare_state(inst)
            argv = launcher.sandboxed_argv(inst, ["true"])
            binds = self.binds(argv)
            home = inst.home
            want = [("--bind", str(home)), ("--bind", str(home / ".claude")),
                    *(("--ro-bind", str(home / rel)) for rel in launcher.SETTINGS_FILES)]
            at = binds.index(want[0])
            self.assertEqual(binds[at:at + len(want)], want, role)
            self.assertGreater(at, binds.index(("--bind", str(self.tmp / "s"))))
            for rel in launcher.SETTINGS_FILES:
                self.assertEqual((home / rel).read_text(), "{}\n")
        self.assertNotIn(("--bind", str(self.inst().home)), self.binds(launcher.sandboxed_argv(self.inst(), ["true"])))

    def test_an_agent_program_outside_the_system_folders_is_bound_alone_and_only_where_it_runs(self):
        native = self.tmp / "versions" / "2.1.0"
        native.parent.mkdir()
        native.write_bytes(b"\x7fELF" + b"\0" * 60)
        native.chmod(0o755)
        with mock.patch.object(launcher, "_tools", {"claude-code": str(native)}):
            runs = self.binds(launcher.sandboxed_argv(self.inst(), [str(native), "-p"]))
            other = self.binds(launcher.sandboxed_argv(self.inst(), ["true"]))
            self.assertEqual(agents.not_installed("claude-code"), None)
        self.assertIn(("--ro-bind", str(native)), runs)
        self.assertNotIn(("--ro-bind", str(native.parent)), runs)
        self.assertNotIn(("--ro-bind", str(native)), other)

    def test_a_script_outside_the_system_folders_is_refused_not_bound(self):
        script = self.tmp / "claude"
        script.write_text("#!/usr/bin/env node\n")
        script.chmod(0o755)
        with mock.patch.object(launcher, "_tools", {"claude-code": str(script)}):
            self.assertIn("sandbox cannot read", agents.not_installed("claude-code").why)

    def test_no_home_no_kernel_store_no_runtime_directories(self):
        binds = [p for _, p in self.binds(launcher.sandboxed_argv(self.inst(), ["true"]))]
        for p in binds:
            self.assertNotIn(p, ("/", "/etc", "/home", "/Users", str(launcher.HOME), str(launcher.KERNEL_CODE_DIR)))
            self.assertFalse(p.startswith(("/run", "/var/run", "/proc", "/sys")), p)
            self.assertNotIn("docker", p)
        self.assertNotIn(str(launcher.HOME / ".ssh"), binds)

    def test_overlapping_the_kernel_store_is_refused_like_on_macos(self):
        with self.assertRaises(ValueError):
            launcher.sandboxed_argv(self.inst(), ["true"], (self.tmp / "a" / "kernel",))

    def test_a_linked_zone_is_refused(self):
        (self.tmp / "a" / "impl").rmdir()
        (self.tmp / "a" / "impl").symlink_to("/")
        with self.assertRaises(ValueError):
            launcher.sandboxed_argv(self.inst(), ["true"])

    def test_without_bwrap_nothing_runs(self):
        with mock.patch.object(launcher, "BWRAP", "/nonexistent/bwrap"), self.assertRaises(ConfigError) as ctx:
            launcher.sandboxed_argv(self.inst(), ["true"])
        self.assertIn("bubblewrap", str(ctx.exception))

    def test_a_python_under_the_users_home_itself_is_refused(self):
        with mock.patch.object(sys, "prefix", str(launcher.HOME)), self.assertRaises(ConfigError):
            launcher.sandboxed_argv(self.inst(), ["true"])

    def test_the_environment_has_no_proxy_no_login_no_homebrew(self):
        (self.tmp / "node" / "bin").mkdir(parents=True)
        env = launcher.build_env(self.inst(read=(self.tmp / "node",)))
        self.assertFalse([k for k in env if "PROXY" in k.upper() or k.startswith(("GH_", "CLAUDE"))])
        self.assertNotIn("homebrew", env["PATH"])
        self.assertEqual(env["PATH"].split(":")[:2], [str(self.tmp / "s" / "bin"), str(self.tmp / "node" / "bin")])


class ItsPython(Linux):
    """What runs on Python in the sandbox gets the Kernel's own, by a path that is there (launcher.python)."""

    def setUp(self):
        super().setUp()
        self.real = self.link("opt/bin/python3.12")

    def link(self, name, to=None):
        """A link to `to`. Without it, the program itself."""
        f = self.tmp / name
        f.parent.mkdir(parents=True, exist_ok=True)
        f.symlink_to(to) if to else f.touch()
        return f

    def named(self, executable):
        with mock.patch.object(sys, "executable", str(executable)):
            return launcher.python()

    def test_it_is_the_file_itself_whatever_link_leads_there(self):
        """`python3 -m venv` names the python3 that it was started with, so a virtual environment leads through the link too."""
        home = self.link("home/bin/python3", self.real)
        for path in (self.real, home, self.link("home/app/.venv/bin/python3", home)):
            with self.subTest(path):
                self.assertEqual(self.named(path), str(self.real))
        self.assertEqual(self.named("/usr/bin/python3"), os.path.realpath("/usr/bin/python3"))

    def test_on_macos_only_a_link_that_the_sandbox_hides_gives_way(self):
        brew = self.link("opt/python@3.12/bin/python3.12", self.real)  # an update takes away what Homebrew's own link leads to
        home = self.link("home/bin/python3", brew)
        with mock.patch.multiple(launcher, SYSTEM="darwin", READ_DENY_ROOTS=(str(self.tmp / "home"),)):
            self.assertEqual(self.named(brew), str(brew))
            self.assertEqual(self.named(home), str(self.real))


class ClaudeCodeOnLinux(Linux):
    """ADR-0039: Claude Code on Linux, behind an opt-in. Its prompt goes on stdin, its way out is the egress relay,
    its login is SIA's own token in a pipe. Nothing here runs the real program or reads a real login."""

    def setUp(self):
        super().setUp()
        self.native = self.tmp / "versions" / "2.1.0"
        self.native.parent.mkdir()
        self.native.write_bytes(b"\x7fELF" + b"\0" * 60)
        self.native.chmod(0o755)
        for name, value in (("_tools", {"claude-code": str(self.native)}), ("verify_plugin_copies", lambda: None)):
            p = mock.patch.object(launcher, name, value)
            p.start()
            self.addCleanup(p.stop)
        self.ptrace = self.tmp / "ptrace_scope"
        self.ptrace.write_text("1\n")
        p = mock.patch.object(launcher, "PTRACE_RULE", str(self.ptrace))
        p.start()
        self.addCleanup(p.stop)

    def test_the_prompt_goes_on_stdin_and_the_program_behind_the_egress_boot(self):
        prompt = "x" * 200_000  # more than one Linux argument holds (128 KiB)
        launch = agents.ClaudeCodeAdapter().launch(self.inst(), prompt, agents.Decimal("1.5"))
        self.assertEqual(launch.stdin, prompt)
        self.assertTrue(launch.egress)
        self.assertEqual(launch.secret, agents.CLAUDE_TOKEN)
        argv = list(launch.argv)
        self.assertEqual(argv[:6], [launcher.python(), "-I", "-c", agents.EGRESS_BOOT,
                                    str(self.tmp / "s" / launcher.EGRESS_SOCKET), str(launcher.EGRESS_PORT)])
        self.assertEqual(argv[6:8], [str(self.native), "-p"])
        self.assertEqual(argv[8], "--output-format")
        self.assertLess(max(len(a.encode()) for a in argv), 128 * 1024)
        self.assertNotIn(prompt, argv)
        whole = launcher.sandboxed_argv(self.inst(), argv, launch=launch)
        self.assertIn(("--ro-bind", str(self.native)), self.binds(whole))

    def test_on_macos_nothing_changes(self):
        with mock.patch.object(launcher, "SYSTEM", "darwin"):
            launch = agents.ClaudeCodeAdapter().launch(self.inst(), "the prompt", agents.Decimal("1.5"))
        self.assertEqual((launch.stdin, launch.egress), (None, False))
        self.assertEqual(list(launch.argv[:3]), [str(self.native), "-p", "the prompt"])

    def test_its_environment_has_the_boots_port_and_no_login(self):
        launch = agents.ClaudeCodeAdapter().launch(self.inst(), "p", agents.Decimal("1"))
        env = launcher.build_env(self.inst(), launch)
        self.assertEqual(env["HTTPS_PROXY"], f"http://127.0.0.1:{launcher.EGRESS_PORT}")
        self.assertEqual((env["DISABLE_AUTOUPDATER"], env["CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC"]), ("1", "1"))
        self.assertEqual(env["CLAUDE_CODE_TMPDIR"], str(self.tmp / "s" / "tmp"))
        self.assertFalse([k for k in env if "TOKEN" in k or "API_KEY" in k or k.startswith("GH_")])

    def test_program_env_is_a_macos_setting(self):
        with mock.patch.object(launcher, "_program_env", {"claude-code": {"https_proxy": "http://127.0.0.1:7801"}}):
            env = launcher.build_env(self.inst(), agents.ClaudeCodeAdapter().launch(self.inst(), "p", agents.Decimal(1)))
        self.assertEqual([k for k in env if "proxy" in k.lower()], ["HTTPS_PROXY", "HTTP_PROXY", "NO_PROXY"])
        self.assertNotIn("7801", " ".join(env.values()))

    def test_the_token_goes_in_a_pipe_only(self):
        from kernel import claude_login
        kernel = self.tmp / "kernel"
        claude_login.save_token(kernel, b"sk-ant-oat01-" + b"t" * 40)
        launch = agents.ClaudeCodeAdapter().launch(self.inst(), "p", agents.Decimal("1"))
        env = launcher.build_env(self.inst(), launch)
        handed, fds = launcher.handed_over(self.inst(), launch, kernel)
        try:
            self.assertEqual(list(handed), ["CLAUDE_CODE_OAUTH_TOKEN_FILE_DESCRIPTOR"])
            self.assertEqual(os.read(fds[0], 100), b"sk-ant-oat01-" + b"t" * 40)
        finally:
            for fd in fds:
                os.close(fd)
        self.assertNotIn("sk-ant", " ".join([*env.values(), *launch.argv, launch.stdin]))
        f = claude_login.token_file(kernel)
        self.assertEqual((oct(f.stat().st_mode & 0o777), oct(f.parent.stat().st_mode & 0o777)), ("0o600", "0o700"))

    def test_it_is_refused_unless_opted_in(self):
        said = launcher.linux_problem({"claude-code"}, None)
        self.assertIn("Claude Code on Linux is experimental", said)
        self.assertIn('"linux": {"experimental": ["claude-code"]}', said)
        self.assertEqual(launcher.linux_problem({"claude-code"}, {"experimental": ["claude-code"]}), "")
        self.assertEqual(launcher.linux_problem({"fake", "opencode", "cursor"}, None), "")
        self.assertIn("Codex does not run on Linux", launcher.linux_problem({"codex"}, {"experimental": ["claude-code"]}))

    def test_a_wrong_opt_in_is_refused(self):
        for value in ({"experimental": "claude-code"}, {"experimental": ["codex"]}, {"experimental": ["opencode"]},
                      {"claude-code": "experimental"}, ["claude-code"], {"experimental": ["claude-code"], "x": 1}):
            with self.subTest(value), self.assertRaises(ConfigError):
                launcher.checked_linux(value)

    def test_it_needs_a_linux_that_keeps_commands_out_of_its_memory(self):
        for text, ok in (("0\n", False), ("1\n", True), ("2\n", True), ("3\n", True), ("x", False), (None, False)):
            with self.subTest(text):
                if text is None:
                    self.ptrace.unlink(missing_ok=True)
                else:
                    self.ptrace.write_text(text)
                said = launcher.linux_problem({"claude-code"}, {"experimental": ["claude-code"]})
                self.assertEqual(said == "", ok, said)
                if not ok:
                    self.assertIn("ptrace_scope = 1", said)

    def test_without_sias_own_login_it_says_how_to_store_one(self):
        from types import SimpleNamespace
        from kernel import claude_login
        k = SimpleNamespace(kernel_dir=self.tmp / "kernel", home=self.tmp)
        unready = agents.ClaudeCodeAdapter().unready(k)
        self.assertIn("login is not stored", unready.why)
        self.assertIn(f"sia --home {self.tmp} claude-login", unready.fix)
        claude_login.save_token(k.kernel_dir, b"sk-ant-oat01-" + b"t" * 40)
        self.assertIsNone(agents.ClaudeCodeAdapter().unready(k))


class SandboxProbe(Linux):
    """Before a Run on Linux the Kernel starts bwrap once with an instance's flags (require_sandbox) and refuses, with
    the fix, when it does not start."""

    def bwrap(self, script: str) -> str:
        fake = self.tmp / f"bwrap-{len(list(self.tmp.glob('bwrap-*')))}"
        fake.write_text("#!/bin/sh\n" + script)
        fake.chmod(0o755)
        return str(fake)

    def refusal(self, bwrap: str, rule: str | None = None) -> str:
        f = self.tmp / "apparmor_restrict_unprivileged_userns"
        if rule is not None:
            f.write_text(rule + "\n")
        with mock.patch.object(launcher, "BWRAP", bwrap), mock.patch.object(launcher, "APPARMOR_RULE", str(f)), \
                self.assertRaises(ConfigError) as ctx:
            launcher.require_sandbox()
        return str(ctx.exception)

    def test_a_bwrap_that_starts_is_asked_once(self):
        log = self.tmp / "calls"
        bwrap = self.bwrap(f'echo "$@" >> {log}\n')
        with mock.patch.object(launcher, "BWRAP", bwrap):
            launcher.require_sandbox()
            calls = log.read_text().splitlines()
            launcher.require_sandbox()
        self.assertEqual(log.read_text().splitlines(), calls)
        for flag in ("--unshare-all", "--unshare-user", "--disable-userns", "--die-with-parent", "true"):
            self.assertIn(flag, calls[0].split())
        self.assertNotIn("--tmpfs", calls[0])

    def test_sias_own_python_is_tried_there_before_it_is_called_fine(self):
        runs = self.bwrap('while [ "$1" != -- ]; do shift; done; shift; exec "$@"\n')
        with mock.patch.object(launcher, "BWRAP", runs):
            self.assertEqual(launcher.python_problem(), "")
        needs_more = self.tmp / "python3"  # it finds its parts by a setting of the person's shell, which no Run has
        needs_more.write_text('#!/bin/sh\n[ -n "$LD_LIBRARY_PATH" ] || { echo "its library is not here" >&2; exit 127; }\n')
        needs_more.chmod(0o755)
        with mock.patch.object(launcher, "BWRAP", runs), mock.patch.object(launcher, "python", lambda: str(needs_more)), \
                mock.patch.dict(os.environ, LD_LIBRARY_PATH="/theirs/lib"):
            said = launcher.python_problem()
        self.assertIn("does not start in the sandbox", said)
        self.assertIn("its library is not here", said)
        with mock.patch.object(launcher, "python", lambda: str(needs_more)):
            said = self.refusal(runs)
        self.assertIn("its library is not here", said)
        self.assertIn(launcher.SYSTEM_PYTHON, said)

    def test_what_is_wrong_with_the_python_or_with_the_sandbox_is_said_of_that_one(self):
        nothing_starts = self.bwrap("echo 'setting up uid map: Permission denied' >&2; exit 1\n")
        with mock.patch.object(launcher, "BWRAP", nothing_starts):
            self.assertEqual(launcher.python_problem(), "")
            for folder in (launcher.HOME, launcher.KERNEL_CODE_DIR.parent):  # the install script puts SIA into ~/.local, and a Python can be there too
                with self.subTest(folder), mock.patch.object(sys, "prefix", str(folder)):
                    self.assertIn("holds your home folder or SIA's own code", launcher.python_problem())

    def test_ubuntus_apparmor_rule_gets_the_profile_for_bwrap_alone(self):
        said = self.refusal(self.bwrap("echo 'bwrap: setting up uid map: Permission denied' >&2; exit 1\n"), "1")
        self.assertIn("setting up uid map: Permission denied", said)
        self.assertIn("profile bwrap /usr/bin/bwrap", said)
        self.assertIn("userns,", said)
        self.assertIn("systemctl reload apparmor", said)
        self.assertIn("does not do this for you", said)
        self.assertNotIn("sysctl -w", said)  # the narrow fix, not the rule off for every program

    def test_elsewhere_it_says_containers_are_not_supported(self):
        said = self.refusal(self.bwrap("echo \"bwrap: Can't mount proc on /newroot/proc\" >&2; exit 1\n"), "0")
        self.assertIn("Can't mount proc", said)
        self.assertIn("container", said)
        self.assertNotIn("apparmor.d", said)

    def test_no_bwrap_says_how_to_install_it(self):
        said = self.refusal(str(self.tmp / "missing" / "bwrap"))
        self.assertIn("bubblewrap", said)
        self.assertIn("apt-get install bubblewrap", said)


class PromptOnStdin(unittest.TestCase):
    """On Linux the prompt goes on stdin (ADR-0039) and can be larger than a pipe holds. A program that never reads it
    still ends at the stop switch and at its timeout; one that reads gets all of it. Run outside any sandbox."""

    def setUp(self) -> None:
        self.dir = Path(tempfile.mkdtemp(prefix="sia-stdin-"))
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)
        self.stop = threading.Event()

    def watched(self, code: str, stdin: str, timeout: float = 60, system: str = "linux") -> tuple[str, int, str, float]:
        k = SimpleNamespace(kernel_dir=self.dir, stop_requested=self.stop.is_set,
                            runs=SimpleNamespace(save=lambda a: None), clear=lambda a, where: None)
        inst = SimpleNamespace(write_zone=self.dir, attempt_dir=self.dir)
        out = self.dir / "001-call.out"
        started = time.monotonic()
        with mock.patch.object(launcher, "SYSTEM", system), \
                mock.patch.object(launcher, "sandboxed_argv", lambda inst, argv, *rest, **named: list(argv)), \
                open(out, "wb") as copy, open(os.devnull, "wb") as err:
            kind, returncode = sandbox_run._watched(k, {}, inst, launcher.Launch((sys.executable, "-c", code)), stdin,
                                                    timeout, lambda: 3600, dict(os.environ), (), copy, err)
        return kind, returncode, out.read_text(), time.monotonic() - started

    def test_a_program_that_never_reads_still_ends_at_the_stop_switch(self):
        threading.Timer(0.5, self.stop.set).start()
        kind, _, _, took = self.watched("import time; time.sleep(60)", "x" * (4 << 20))
        self.assertEqual(kind, "stopped")
        self.assertLess(took, 15)

    def test_a_program_that_never_reads_still_ends_at_its_timeout(self):
        kind, _, _, took = self.watched("import time; time.sleep(60)", "x" * (4 << 20), timeout=1)
        self.assertEqual(kind, "timeout")
        self.assertLess(took, 15)

    def test_a_program_that_reads_gets_all_of_a_prompt_larger_than_a_pipe(self):
        prompt = "p" * (3 << 20) + "end"
        kind, code, printed, _ = self.watched("import sys; d = sys.stdin.read(); print(len(d), d[-3:])", prompt)
        self.assertEqual((kind, code, printed.split()), ("finished", 0, [str(len(prompt)), "end"]))

    def test_macos_writes_stdin_as_before(self):
        with mock.patch.object(sandbox_run, "_feed") as feed:
            kind, code, printed, _ = self.watched("import sys; print(sys.stdin.read())", "hello", system="darwin")
        feed.assert_not_called()
        self.assertEqual((kind, code, printed.strip()), ("finished", 0, "hello"))


class ExtraReads(Linux):
    def refused(self, *paths):
        for p in paths:
            with self.subTest(p), self.assertRaises(ConfigError):
                launcher.checked_read([p], self.tmp / "home")

    def test_what_is_listed_is_read_only(self):
        tools = self.tmp / "tools"
        tools.mkdir()
        (read,) = launcher.checked_read([str(tools)], self.tmp / "home")
        self.assertIn(("--ro-bind", str(tools)),
                      self.binds(launcher.sandboxed_argv(self.inst(read=(read,)), ["true"])))

    def test_homes_and_runtime_directories_cannot_be_listed(self):
        (self.tmp / "home" / "kernel").mkdir(parents=True)
        (self.tmp / "link").symlink_to(self.tmp / "a")
        (self.tmp / "sock").symlink_to("/var/run")
        self.refused("/", "/etc", "/proc", "/dev", str(launcher.HOME), str(launcher.HOME.parent), str(self.tmp),
                     str(self.tmp / "home"), str(self.tmp / "home" / "kernel"), str(self.tmp / "link"),
                     str(self.tmp / "sock" / "docker.sock"), "/var/run/docker.sock", "/run", "tools",
                     f"{self.tmp}/a/../a", f"{self.tmp}/missing", f"{self.tmp}/a/", str(launcher.HOME / ".ssh"))
        for bad in ("x", [1], {}, [""]):
            with self.assertRaises(ConfigError):
                launcher.checked_read(bad, self.tmp / "home")

    def test_nothing_listed_is_nothing(self):
        self.assertEqual(launcher.checked_read(None, self.tmp), ())


class AWholeRun(VersionTestCase):
    def setUp(self):
        super().setUp()
        self.fakes = pretend_linux(self)

    def test_a_fake_run_is_reviewed_and_switched_in(self):
        self.configure(GOOD_IMPL)
        r = self.home.sia("run", "加一条打招呼的命令", timeout=300)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.current(), 2)

    def test_real_programs_and_bad_reads_are_refused_before_anything_starts(self):
        for extra, said in (({"agent": {"adapter": "claude-code"}}, "Claude Code"),
                            ({"agent": {"adapter": "codex"}}, "Codex"), ({"sandbox_read": ["/"]}, "sandbox_read")):
            self.home.write_config(**extra)
            r = self.home.sia("run", "x")
            self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
            self.assertIn(said, r.stdout)
            self.assertNotIn("Traceback", r.stderr)

    def test_claude_code_opted_in_still_needs_sias_own_login_before_anything_starts(self):
        native = self.fakes / "claude-native"
        native.write_bytes(b"\x7fELF" + b"\0" * 60)
        native.chmod(0o755)
        self.home.write_config(agent={"adapter": "claude-code"}, linux={"experimental": ["claude-code"]},
                               tools={"claude-code": str(native)}, network={"proxy": None})
        r = self.home.sia("run", "x")
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn("claude-login", r.stdout)
        self.assertNotIn("experimental", r.stdout)
        self.assertNotIn("Traceback", r.stderr)

    def test_no_bwrap_no_run(self):
        (self.fakes / "bwrap").unlink()
        self.configure(GOOD_IMPL)
        r = self.home.sia("run", "x")
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn("bubblewrap", r.stdout)


if __name__ == "__main__":
    unittest.main()
