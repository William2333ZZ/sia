"""`sia init` makes a new home with a minimal valid Kernel config and says what to run next; `sia doctor` checks this
machine and a home, says how to fix what is missing, and exits 1 when something required is. Neither creates anything
on GitHub or changes a login; doctor writes nothing.

python3 -m unittest tests.test_doctor -v
"""

from __future__ import annotations

import dataclasses
import io
import json
import os
import re
import shlex
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from kernel import agents, claude_login, cli, config, doctor, github_channel, kernels, launcher, login_check
from kernel.supervisor import Kernel

REPO = Path(__file__).resolve().parent.parent
CURSOR = {"base_url": "https://models.example.com/v1", "key_file": "/nowhere/key", "model": "a-model",
          "limits": {"per_call": 1, "per_run": 1, "per_day": 1}}  # what `sia cursor-login` adds


def tree(root: Path) -> dict[str, bytes]:
    return {str(p.relative_to(root)): (p.read_bytes() if p.is_file() else b"") for p in sorted(root.rglob("*"))}


class StandInProxy:
    """An HTTP proxy on 127.0.0.1 that answers CONNECT: it connects to whatever is asked and says 200 (forward), or
    says 403 and connects nowhere."""

    def __init__(self, forward: bool) -> None:
        self.forward = forward
        self.sock = socket.socket()
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(8)
        self.url = f"http://127.0.0.1:{self.sock.getsockname()[1]}"
        threading.Thread(target=self.serve, daemon=True).start()

    def serve(self) -> None:
        while True:
            try:
                c, _ = self.sock.accept()
            except OSError:
                return
            with c:
                head = c.recv(4096).decode(errors="replace")
                target = head.split()[1] if head.startswith("CONNECT ") else ""
                if self.forward and target:
                    host, port = target.rsplit(":", 1)
                    try:
                        socket.create_connection((host, int(port)), timeout=3).close()
                    except OSError:
                        pass
                    c.sendall(b"HTTP/1.1 200 Connection established\r\n\r\n")
                else:
                    c.sendall(b"HTTP/1.1 403 Forbidden\r\n\r\n")

    def close(self) -> None:
        self.sock.close()


class Case(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory(dir="/tmp")  # a home's path may only be so long (model_login.no_room)
        self.addCleanup(tmp.cleanup)
        self.d = Path(os.path.realpath(tmp.name))
        self.home = self.d / "sia-home"
        for was in (launcher.network(), dict(launcher._tools)):
            self.addCleanup(launcher.use_network if isinstance(was, launcher.Network) else launcher.use_tools, was)

    def sia(self, *argv: str) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = cli.main(list(argv))
        return code, out.getvalue(), err.getvalue()

    def raw(self) -> dict:
        return json.loads((self.home / "kernel" / "config.json").read_text())

    def rewrite(self, **changes) -> None:
        (self.home / "kernel" / "config.json").write_text(json.dumps({**self.raw(), **changes}))


class Init(Case):
    def test_a_new_home_gets_a_valid_config_and_the_next_commands(self):
        for agent, login, argv in (("cursor", "cursor-login", ()),
                                   ("claude-code", "claude-login", ("--agent", "claude-code", "--usd", "5"))):
            with self.subTest(agent=agent):
                shutil.rmtree(self.home, ignore_errors=True)
                code, out, _ = self.sia("init", str(self.home), "--minutes", "60", *argv)
                self.assertEqual(code, 0)
                self.assertEqual(list(tree(self.home)), ["kernel", "kernel/config.json"])
                raw = self.raw()
                self.assertEqual(raw["limits"], {"per_attempt_usd": 5, "per_attempt_minutes": 60})
                self.assertEqual(raw["network"], {"proxy": None})
                self.assertEqual(raw["github"], {"kind": "local"})
                self.assertEqual(raw["agent"], {"slots": [{"implementer": agent, "reviewer": agent}]})
                entry = f"python3 {REPO / 'bin' / 'sia'} --home {self.home}"
                for line in (f"1. {entry} {login}", f"2. {entry} doctor", f"3. {entry} project onboard <your project folder, or owner/repo>",
                             f"4. {entry} serve"):
                    self.assertIn(line, out)
                if agent == "cursor":
                    self.rewrite(cursor=CURSOR)
                config.check(self.home / "kernel" / "config.json")

    def test_a_new_home_starts_on_the_most_careful_settings(self):
        from kernel import desks, kernel_gate, keeper, limits, picking, triage
        self.assertEqual(self.sia("init", str(self.home), "--minutes", "60")[0], 0)
        raw = self.raw()
        self.assertIs(limits.load(self.home / "kernel" / "config.json").merge_projects, False)
        self.assertEqual(keeper.settings(raw), (keeper.Settings(mode="off", orders="off"), ""))
        line = kernel_gate.settings(raw)[0]
        self.assertEqual((line.enabled, line.approver), (False, "coordinator"))
        self.assertFalse(picking.settings(raw)[0].enabled)
        self.assertFalse(triage.active(raw["decision_maker"]))
        self.assertFalse(desks._declared_public(SimpleNamespace(config=SimpleNamespace(raw=lambda: raw))))

    def test_a_proxy_is_checked_and_written(self):
        code, _, err = self.sia("init", str(self.home), "--minutes", "60", "--proxy", "socks5://x:1")
        self.assertEqual(code, 2)
        self.assertIn("--proxy", err)
        self.assertFalse(self.home.exists())
        code, _, _ = self.sia("init", str(self.home), "--usd", "2.5", "--minutes", "30",
                              "--proxy", "http://127.0.0.1:7890")
        self.assertEqual(code, 0)
        self.assertEqual(self.raw()["network"], {"proxy": "http://127.0.0.1:7890"})
        self.assertEqual(self.raw()["limits"], {"per_attempt_usd": 2.5, "per_attempt_minutes": 30})

    def test_a_home_with_a_kernel_is_left_alone(self):
        (self.home / "kernel").mkdir(parents=True)
        (self.home / "kernel" / "config.json").write_text("{}")
        code, out, err = self.sia("init", str(self.home), "--minutes", "60")
        self.assertEqual((code, out), (2, ""))
        self.assertIn("nothing was written", err)
        self.assertEqual((self.home / "kernel" / "config.json").read_text(), "{}")

    def test_no_home_is_made_inside_a_git_repository(self):
        subprocess.run(["git", "init", "-q", str(self.d / "app")], check=True)
        for home in (self.d / "app", self.d / "app" / ".sia" / "home"):
            code, _, err = self.sia("init", str(home), "--minutes", "60")
            self.assertEqual(code, 2)
            self.assertIn(f"inside the git repository {self.d / 'app'}", err)
        self.assertEqual([x.name for x in (self.d / "app").iterdir()], [".git"])

    def test_a_home_inside_a_git_repository_that_ignores_all_of_it_is_fine(self):
        subprocess.run(["git", "init", "-q", str(self.d)], check=True)
        for rules, whole in (("*\n!.zshrc\n", True), ("sia-home/\n", True), ("sia-home/kernel/\n", False),
                             ("/a b/sia-home/*\n!/a b/sia-home/kernel/\n", False), ("*\n!*/\n!*.json\n", False)):
            with self.subTest(rules=rules):
                (self.d / ".gitignore").write_text(rules)
                home = self.d / "a b" / "sia-home"
                self.assertEqual(self.sia("init", str(home), "--minutes", "60")[0], 0 if whole else 2)
                self.assertEqual(home.exists(), whole)
                shutil.rmtree(home.parent, ignore_errors=True)

    def test_a_kernel_folder_without_a_config_is_said_to_need_one(self):
        (self.home / "kernel" / "records").mkdir(parents=True)
        code, _, err = self.sia("init", str(self.home), "--minutes", "60")
        self.assertEqual(code, 2)
        self.assertIn("If it was a home, put that file back", err)

    def test_the_caps_are_the_persons_own(self):
        for argv, why in ((["--usd", "5"], "--minutes"), (["--minutes", "0"], "must be more than 0"),
                          (["--minutes", "nan"], "must be more than 0"), (["--minutes", "lots"], "'lots' is not a number")):
            with self.subTest(argv=argv), redirect_stderr(io.StringIO()) as err, self.assertRaises(SystemExit):
                cli.main(["init", str(self.home), *argv])
            self.assertIn(why, err.getvalue())
            self.assertFalse(self.home.exists())
        code, _, err = self.sia("init", str(self.home), "--minutes", "60", "--agent", "claude-code")
        self.assertEqual((code, self.home.exists()), (2, False))
        self.assertIn("add --usd N", err)


class PrintedCommands(Case):
    def test_they_run_the_clone_and_not_the_homes_stored_kernel_which_may_be_the_broken_one(self):
        clone, store = self.d / "a clone", self.home / "kernel" / "kernels"
        (clone / "bin").mkdir(parents=True)
        (clone / "bin" / "sia").write_text("")
        (store / "v2").mkdir(parents=True)
        (store / "current.json").write_text(json.dumps({"current": "v2", "repo": str(clone)}))
        with mock.patch.object(kernels, "RUNNING_ROOT", store / "v2"):
            self.assertEqual(shlex.split(doctor.sia(self.home, "start"))[1:],
                             [str(clone / "bin" / "sia"), "--home", str(self.home), "start"])

    def test_they_say_sia_only_where_that_word_starts_this_very_sia_with_this_python(self):
        path = self.d / "bin"
        path.mkdir()
        python, command, other = path / "python3", path / "sia", self.d / "other"
        python.symlink_to(sys.executable)
        command.symlink_to(kernels.entry())
        other.write_text("#!/bin/sh\n")
        other.chmod(0o755)

        def says() -> list[str]:
            with mock.patch.dict(os.environ, PATH=str(path)):
                return shlex.split(doctor.sia(self.home, "start"))
        rest = ["--home", str(self.home), "start"]
        self.assertEqual(says(), ["sia", *rest])
        python.unlink()
        python.symlink_to(other)
        self.assertEqual(says(), [sys.executable, str(kernels.entry()), *rest], "`sia` would start with another Python")
        with mock.patch.dict(os.environ, SIA_GAVE_WAY="/Users/x/conda/bin/python3"):
            self.assertEqual(says(), ["sia", *rest], "that other one gives way to this one each time (bin/sia)")
        python.unlink()
        python.symlink_to(sys.executable)
        command.unlink()
        command.symlink_to(other)
        self.assertEqual(says(), ["python3", str(kernels.entry()), *rest], "`sia` is another program")
        command.unlink()
        self.assertEqual(says(), ["python3", str(kernels.entry()), *rest])


class Doctor(Case):
    def make(self, **changes) -> None:
        """A home of Claude Code's, whose login check a test can stand in for; the other agent's is tests/test_model_login."""
        self.assertEqual(self.sia("init", str(self.home), "--agent", "claude-code", "--usd", "5", "--minutes", "60")[0], 0)
        self.rewrite(**changes)

    def doctor(self) -> tuple[int, str]:
        before = tree(self.home) if self.home.exists() else None
        found = launcher.Found("gh", "gh", "/usr/bin/true", ())
        with mock.patch.object(github_channel, "gh_account", lambda: (found, "someone", "")):
            code, out, _ = self.sia("--home", str(self.home), "doctor")
        self.assertEqual(tree(self.home) if self.home.exists() else None, before, "doctor wrote in the home")
        return code, out

    def test_a_missing_program_says_not_installed_where_it_looked_and_the_fix(self):
        self.make(tools={"claude-code": str(self.d / "gone" / "claude")})
        code, out = self.doctor()
        self.assertEqual(code, 1)
        self.assertIn(f"FAIL  Claude Code is not installed (looked in {self.d / 'gone' / 'claude'})", out)
        self.assertIn('fix: Install it (curl -fsSL https://claude.ai/install.sh | bash), or name its file in the '
                      'Kernel config: "tools"', out)
        self.assertNotIn("登录", out)
        self.assertIn("required check(s) failed", out)

    def test_a_home_of_test_programs_on_this_machine_lacks_nothing(self):
        self.make(agent={"slots": [{"implementer": "fake", "reviewer": "fake"}]})
        code, out = self.doctor()
        self.assertEqual(code, 0, out)
        for line in ("ok    Python 3.", "ok    sandbox: a program runs in it", "ok    git version",
                     "is complete", "GB free", "Nothing required is missing."):
            self.assertIn(line, out)

    def test_gh_is_needed_as_soon_as_something_is_on_github(self):
        folder, shop = {"repo": "local/front", "check": ["true"]}, {"repo": "ann/shop", "check": ["true"]}
        gone, there = launcher.Found("gh", "gh", None, ("/x/gh",)), launcher.Found("gh", "gh", "/usr/bin/true", ())
        for github, projects, needed in (({"kind": "local"}, {}, False), ({"kind": "local"}, {"front": folder}, False),
                                         ({"kind": "local"}, {"front": folder, "shop": shop}, True), ({"kind": "gh", "repo": "ann/sia"}, {}, True)):
            for found, login, fix in ((gone, "", "`gh auth login`"), (there, "", "Log in: `gh auth login`."),
                                      (there, None, "Look at the internet connection.")):
                with self.subTest(github=github, projects=list(projects), gh=found.path, login=login), \
                        mock.patch.object(github_channel, "gh_account", lambda: (found, login, "gh is not there")):
                    last = doctor._gh({"github": github, "projects": projects})[-1]
                    self.assertEqual((last.ok, "Only Orders or projects on GitHub need it" in last.fix), (False if needed else None, not needed))
                    self.assertIn(fix, last.fix)

    def test_the_room_that_it_asks_for(self):
        self.make()
        for free, says in ((3, "ok  "), (1, "FAIL")):
            with self.subTest(free=free), mock.patch.object(shutil, "disk_usage", lambda path, gb=free: SimpleNamespace(free=gb << 30)):
                _, out = self.doctor()
                self.assertIn(f"  {says}  {free}.0 GB free where the home is", out)
                self.assertEqual("Free at least 2 GB" in out, free < 2, out)

    def test_a_right_config_with_which_no_run_may_start_is_no_fault_of_the_file(self):
        self.make(agent={"slots": [{"implementer": "fake", "reviewer": "fake"}]})
        claude_login.save_token(self.home / "kernel", b"sk-ant-oat01-" + b"made-up-" * 5)  # without it Claude Code is not ready on Linux
        login = agents.Unready("SIA's own login is not stored yet", "Run this once in a terminal:\n  LOGIN=here log in\nThen run SIA again.")
        copy = dataclasses.replace(launcher.PLUGINS["pstack"], sha256="0" * 64)
        slots = [{"implementer": "fake", "reviewer": "fake"}, {"implementer": "claude-code", "reviewer": "claude-code"}]
        for what, changes, broken, says in (
                ("a program", {}, mock.patch.object(agents.FakeAdapter, "unready", return_value=login), (
                    "SIA's own login is not stored yet. Run this once in a terminal:\n        fix:   LOGIN=here log in\n"
                    "        fix: Then run SIA again.\n",)),
                ("the copy of the skills", {"agent": {"slots": slots}, "tools": {"claude-code": "/usr/bin/true"},
                                            "linux": {"experimental": ["claude-code"]}},
                 mock.patch.dict(launcher.PLUGINS, pstack=copy), ("the skill copy the Kernel holds (pstack", "restore the copy")),
                ("the keychain", {"github": {"kind": "fake", "public": True}},
                 mock.patch.object(Kernel, "keychain", new_callable=mock.PropertyMock, return_value=True), ("claude-login",))):
            with self.subTest(what), broken:
                self.rewrite(**changes)
                code, out = self.doctor()
                self.assertEqual(code, 1, out)
                self.assertIn("  FAIL  SIA starts no Run now: ", out)
                for words in says:
                    self.assertIn(words, out.partition("SIA starts no Run now: ")[2])
                self.assertNotIn("as it says", out)

    def test_a_kernel_line_setting_that_turns_the_line_off_is_said_by_doctor_and_status(self):
        self.make(agent={"slots": [{"implementer": "fake", "reviewer": "fake"}]},
                  kernel_line={"enabled": True, "scope": "all", "approver": "checks"})
        why = 'kernel_line.approver "checks" cannot go with kernel_line.scope "all"'
        code, out = self.doctor()
        self.assertEqual(code, 0, out)  # SIA runs without the Kernel Line: a note, not a failure
        self.assertEqual(out.count(why), 1, out)
        self.assertIn(f"note  {why}", out)
        self.assertIn("the Kernel Line is off for now", out)
        code, out, _ = self.sia("--home", str(self.home), "status", "--all")
        self.assertEqual(out.count(why), 1, out)

    def test_a_config_with_a_project_written_wrong_is_not_complete(self):
        front = {"repo": "someone/sia-front", "branch": "main", "check": ["true"]}
        for what, program, projects, wrong in (
                ("a project", "fake", {"front": front, "other": {"repo": "nonsense"}}, 'Project other\'s repo must be written as "owner/repo"'),
                ("the list", "fake", ["front"], "projects in the Kernel config must be written as"),
                ("before the programs are there", "claude-code", {"front": {**front, "check": "npm test"}}, "Project front's check must be"),
                ("nothing", "fake", {"front": front}, "")):
            with self.subTest(what):
                shutil.rmtree(self.home, ignore_errors=True)
                self.make(agent={"slots": [{"implementer": program, "reviewer": program}]}, projects=projects,
                          tools={"claude-code": str(self.d / "gone" / "claude")}, network={"proxy": "http://127.0.0.1:1"})
                code, out = self.doctor()
                self.assertEqual("  FAIL  projects in the Kernel config is written wrong" in out, bool(wrong), out)
                self.assertEqual(f"ok    the Kernel config at {self.home / 'kernel' / 'config.json'}" in out, not wrong, out)
                self.assertEqual(code, 1, "nothing answers at this proxy")
                self.assertIn("the proxy http://127.0.0.1:1 does not answer", out, "the other checks say theirs all the same")
                if wrong:
                    said = out.partition("projects in the Kernel config is written wrong")[2]
                    self.assertIn(wrong, said)
                    self.assertIn(f"fix: Edit projects in {self.home / 'kernel' / 'config.json'} as it says.", said)

    def test_on_linux_nobody_is_told_to_install_a_program_that_does_not_run_there(self):
        self.make(agent={"slots": [{"implementer": "codex", "reviewer": "codex"}]})
        with mock.patch.object(launcher, "SYSTEM", "linux"):
            _, *checks = doctor._programs(Kernel(self.home), self.raw())
        self.assertEqual([c.says for c in checks], ["Codex does not run on Linux yet. Name a program that does (cursor or opencode) "
                                                    "in its place, under agent in the Kernel config."])

    def test_no_config_is_named_with_the_command_that_makes_one(self):
        code, out = self.doctor()
        self.assertEqual(code, 1)
        self.assertIn(f"FAIL  no Kernel config at {self.home / 'kernel' / 'config.json'}", out)
        self.assertIn(f"init {self.home} --minutes 60\n", out)
        self.assertFalse(self.home.exists())

    def test_a_config_without_the_network_line_and_a_proxy_that_does_not_answer(self):
        self.make()
        raw = self.raw()
        del raw["network"]
        (self.home / "kernel" / "config.json").write_text(json.dumps(raw))
        with mock.patch.object(launcher, "find", lambda name: launcher.Found(name, name, "/usr/bin/true", ())), \
                mock.patch("kernel.login_check.check", lambda k, program, root=None: ""):
            code, out = self.doctor()
            self.assertEqual(code, 1)
            self.assertIn("does not say how this machine reaches the internet", out)
            self.rewrite(network={"proxy": "http://127.0.0.1:1"})
            code, out = self.doctor()
        self.assertEqual(code, 1)
        self.assertIn("FAIL  the proxy http://127.0.0.1:1 does not answer", out)

    def test_a_proxy_that_forwards_to_this_machine_is_reported(self):
        for forward, line in ((True, "note  the proxy {} forwards to this machine's own addresses"),
                              (False, "ok    the proxy {} does not forward to this machine")):
            with self.subTest(forward=forward):
                proxy = StandInProxy(forward)
                self.addCleanup(proxy.close)
                if self.home.exists():
                    self.rewrite(network={"proxy": proxy.url})
                else:
                    self.make(agent={"slots": [{"implementer": "fake", "reviewer": "fake"}]},
                              network={"proxy": proxy.url})
                code, out = self.doctor()
                self.assertEqual(code, 0, out)
                self.assertIn(line.format(proxy.url), out)
                self.assertEqual(forward, "fix: Make the proxy refuse loopback and private destinations" in out)

    def test_the_login_check_runs_last_and_only_when_everything_else_passed(self):
        asked = []

        def login(k, program, root=None):
            asked.append(program)
            return ""
        self.make(linux={"experimental": ["claude-code"]})  # there it also works only with a token of SIA's own
        claude_login.save_token(self.home / "kernel", b"sk-ant-oat01-" + b"made-up-" * 5)
        raw = self.raw()
        del raw["network"]
        (self.home / "kernel" / "config.json").write_text(json.dumps(raw))
        with mock.patch.object(launcher, "find", lambda name: launcher.Found(name, name, "/usr/bin/true", ())), \
                mock.patch("kernel.login_check.check", login):
            code, out = self.doctor()  # the config lacks the network line: no call
            self.assertEqual((code, asked), (1, []))
            self.assertIn("note  the program that does the work is asked for a word once the checks above pass", out)
            self.rewrite(network={"proxy": None})
            code, out = self.doctor()
            self.assertEqual((code, asked), (0, ["claude-code"]), out)
            self.assertLess(out.index("is complete"), out.index("Claude Code is logged in and answers"))
            self.assertLess(out.index("GB free"), out.index("Claude Code is logged in and answers"))
            found = launcher.Found("gh", "gh", "/usr/bin/true", ())
            with mock.patch.object(github_channel, "gh_account", lambda: (found, "someone", "")):
                code, out, _ = self.sia("--home", str(self.home), "doctor", "--no-login-check")
            self.assertEqual((code, asked), (0, ["claude-code"]), out)
            self.assertIn("note  the program that does the work was not asked for a word (--no-login-check)", out)

    def test_a_login_check_without_a_result_blames_no_login(self):
        self.make()
        for untold in (login_check.Untold("it had no result in 120 seconds"), login_check.Untold("its plan is used up", "Wait until it is back.")):
            with self.subTest(str(untold)), mock.patch("kernel.login_check.check", side_effect=untold):
                found, = doctor._logins(Kernel(self.home), self.raw())
                self.assertEqual((found.ok, str(untold) in found.says, found.fix), (False, True, untold.fix))
        self.assertNotIn("login", login_check.Untold("").fix)

    def test_a_login_that_works_and_is_still_on_record_is_said_and_left_there(self):
        self.make()
        k, f = Kernel(self.home), self.home / "kernel" / "state" / "login.json"
        for name, way in (("claude-code", mock.patch("kernel.login_check.check", return_value="")),
                          ("cursor", mock.patch.multiple("kernel.model_login", check=mock.Mock(return_value=None), spare=lambda *_: []))):
            with self.subTest(name), way:
                self.rewrite(agent={"slots": [{"implementer": name, "reviewer": name}]}, cursor=CURSOR)
                raw = self.raw()
                self.assertEqual([c.ok for c in doctor._logins(k, raw)], [True])
                login_check.mark_broken(k, name, {"id": "a-0001"}, "HTTP 401")
                before = f.read_text()
                works, note = doctor._logins(k, raw)
                self.assertEqual((works.ok, note.ok, f.read_text()), (True, None, before))
                self.assertIn("still on record as not working", note.says)
                self.assertIn("next look", note.fix)
                login_check.forget(k, [name])

    def test_proxy_variables_the_shell_sets_are_named_and_not_used(self):
        env = {k: v for k, v in os.environ.items() if k not in doctor.SHELL_PROXY}
        env.update(ALL_PROXY="socks5://someone:hunter2@127.0.0.1:7891", https_proxy="http://127.0.0.1:7890")
        with mock.patch.dict(os.environ, env, clear=True):
            code, out, _ = self.sia("init", str(self.home), "--minutes", "60")
            self.assertEqual(code, 0)
            self.assertIn("Your shell sets ALL_PROXY, https_proxy, which SIA does not use: this config connects "
                          "directly.", out)
            self.assertIn("a SOCKS-only proxy is not supported", out)
            self.rewrite(agent={"slots": [{"implementer": "fake", "reviewer": "fake"}]})
            code, out = self.doctor()
        self.assertEqual(code, 0, out)
        self.assertIn("note  your shell sets ALL_PROXY, https_proxy, which SIA does not use", out)
        self.assertIn("a SOCKS-only proxy is not supported", out)
        self.assertNotIn("hunter2", out)

    def test_a_python_the_sandbox_cannot_read_fails_with_the_fix(self):
        self.make(agent={"slots": [{"implementer": "fake", "reviewer": "fake"}]})
        with mock.patch.object(launcher, "python_problem", lambda: "it is installed in /Users/x/.pyenv"):
            code, out = self.doctor()
        self.assertEqual(code, 1)
        self.assertIn("/Users/x/.pyenv", out)
        self.assertIn(launcher.OUTSIDE_HIDDEN, out)
        if launcher.SYSTEM == "darwin":  # every root the sandbox hides is named, not only the home folder
            for root in ("/Users", "/Volumes", "temp folders"):
                self.assertIn(root, launcher.OUTSIDE_HIDDEN)

    def test_doctor_and_the_entry_agree_on_the_oldest_python(self):
        from tests.test_oldest_python import entry_minimum
        self.assertEqual(doctor.MINIMUM_PYTHON, entry_minimum())


class OnAStrangersMachine(Case):
    """The whole of it as a stranger meets it: an empty home folder, no programs on PATH, no login anywhere."""

    def test_init_then_doctor(self):
        empty = self.d / "someone"
        empty.mkdir()
        env = {"HOME": str(empty), "PATH": "/usr/bin:/bin", "LANG": "en_US.UTF-8"}
        sia = [sys.executable, str(REPO / "bin" / "sia")]
        p = subprocess.run([*sia, "init", str(self.home), "--minutes", "60"], env=env,
                           capture_output=True, text=True, timeout=60)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual("changes to the Kernel stay off until you turn them on" in p.stdout, launcher.SYSTEM == "darwin")
        p = subprocess.run([*sia, "--home", str(self.home), "doctor"], env=env, capture_output=True, text=True,
                           timeout=120)
        self.assertEqual(p.returncode, 1, p.stdout + p.stderr)
        self.assertIn(f"Cursor is not installed (looked in {empty}/.local/bin/agent-host, {empty}/.local/bin/cursor-agent, "
                      "PATH (/usr/bin:/bin))", p.stdout)
        self.assertRegex(p.stdout, "Cursor, which does the work here, has no model to work with yet\n        fix: Say which: "
                                   f".*{re.escape(f'--home {self.home} cursor-login')}\n")
        self.assertNotIn("Traceback", p.stdout + p.stderr)


if __name__ == "__main__":
    unittest.main()
