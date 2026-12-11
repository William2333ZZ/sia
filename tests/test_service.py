"""The always-on dispatcher (ADR-0031): `sia service install|uninstall|status` and the stop rule.

The real service manager is never touched. launchctl and systemctl calls go to a stand-in runner, and job files go
into a throwaway user home. The stop rule is proved on the real entry bin/sia against a throwaway SIA home.
One command reruns it: python3 -m unittest tests.test_service -v
"""

from __future__ import annotations

import fcntl
import os
import plistlib
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

from kernel import service
from kernel.supervisor import Kernel

REPO = Path(__file__).resolve().parent.parent
ENV = {"PATH": "/opt/homebrew/bin:/usr/bin:/bin", "HTTPS_PROXY": "http://127.0.0.1:7890",
       "ALL_PROXY": "socks5://user:hunter2@proxy.example:1080", "GH_TOKEN": "ghp_secret", "HOME": "/Users/someone"}


def throwaway(prefix: str) -> Path:
    return Path(os.path.realpath(tempfile.mkdtemp(prefix=prefix)))


class Manager:
    """Stands in for launchctl and systemctl: records each call and answers from a script keyed by the verb."""

    def __init__(self, **answers: tuple[int, str]) -> None:
        self.calls: list[list[str]] = []
        self.answers = answers

    def __call__(self, argv: list[str]) -> tuple[int, str]:
        self.calls.append(list(argv))
        verb = next(a for a in argv[1:] if not a.startswith("--"))
        return self.answers.get(verb.replace("-", "_"), (0, ""))

    def verbs(self) -> list[str]:
        return [next(a for a in c[1:] if not a.startswith("--")) for c in self.calls]


ABSENT = (113, 'Bad request.\nCould not find service "sia.serve.x" in domain for user gui: 501\n')
LOADED = (0, "gui/501/sia.serve.x = {\n\tactive count = 0\n\tstate = not running\n\n\tlast exit code = 0\n}\n")
RUNNING = (0, "gui/501/sia.serve.x = {\n\tactive count = 1\n\tstate = running\n\n\tpid = 4242\n}\n")


class Case(unittest.TestCase):
    def setUp(self) -> None:
        self.home = throwaway("sia-service-home-")
        self.user = throwaway("sia-service-user-")
        for d in (self.home, self.user):
            self.addCleanup(shutil.rmtree, d, ignore_errors=True)
        self.kernel = Kernel(self.home)

    def service(self, action: str, manager: Manager, system: str = "darwin") -> tuple[int, str]:
        return service.command(self.kernel, action, run=manager, system=system, user_home=self.user, environ=ENV)

    def job(self, system: str = "darwin") -> service.Unit:
        return service.unit(self.home, system=system, user_home=self.user, environ=ENV)

    def mark(self, *where: str) -> Path:
        f = self.home.joinpath("kernel", *where, "stopped")
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text("{}")
        return f


# ---------------------------------------------------------------- what the service manager is told

class Definitions(Case):
    def test_launchd_restarts_the_dispatcher_only_after_it_failed_and_at_most_once_a_minute(self):
        u = self.job()
        job = plistlib.loads(service.render(u).encode())
        self.assertEqual(u.file, self.user / "Library" / "LaunchAgents" / f"{u.name}.plist")
        self.assertEqual(job["Label"], u.name)
        self.assertEqual(job["ProgramArguments"], [sys.executable, str(REPO / "bin" / "sia"), "--home", str(self.home), "serve"])
        self.assertEqual(job["KeepAlive"], {"SuccessfulExit": False})  # exit 0 is a deliberate stop: stay down
        self.assertEqual(job["ThrottleInterval"], 60)
        self.assertTrue(job["RunAtLoad"])                                # back after a login or a reboot
        self.assertTrue(job["AbandonProcessGroup"])                      # a dying dispatcher does not take its Runs along
        self.assertEqual(job["WorkingDirectory"], str(self.home))
        self.assertEqual(job["StandardOutPath"], str(self.home / "kernel" / "service" / "serve.log"))

    def test_systemd_restarts_only_on_failure_at_most_once_a_minute_and_keeps_the_runs(self):
        u = self.job("linux")
        text = service.render(u)
        self.assertEqual(u.file, self.user / ".config" / "systemd" / "user" / f"{u.name}.service")
        lines = set(text.splitlines())
        for line in ("Restart=on-failure", "RestartSec=60", "KillMode=process", "WantedBy=default.target",
                     f"WorkingDirectory={self.home}",
                     f'ExecStart="{sys.executable}" "{REPO / "bin" / "sia"}" "--home" "{self.home}" "serve"'):
            self.assertIn(line, lines)

    def test_systemd_gets_paths_it_would_otherwise_expand_escaped(self):
        odd = self.home / "100% $HOME"
        u = service.unit(odd, system="linux", user_home=self.user, environ={"PATH": "/a b/bin:/usr/bin"})
        text = service.render(u)
        self.assertIn('"--home" "' + str(self.home) + '/100%% $$HOME" "serve"', text)
        self.assertIn('Environment="PATH=/a b/bin:/usr/bin"', text)

    def test_the_job_carries_path_and_proxy_of_the_installing_terminal_and_no_secret(self):
        for system in ("darwin", "linux"):
            u = self.job(system)
            self.assertEqual(dict(u.env), {"PATH": ENV["PATH"], "HTTPS_PROXY": ENV["HTTPS_PROXY"], "SIA_SERVICE": "1"})
            text = service.render(u)
            for secret in ("hunter2", "ghp_secret"):
                self.assertNotIn(secret, text)
        code, said = self.service("install", Manager(print=ABSENT))
        self.assertIn("ALL_PROXY", said)                       # left out, and the operator is told

    def test_each_home_has_its_own_service(self):
        other = service.unit(self.home.parent / "another-home", system="darwin", user_home=self.user, environ=ENV)
        self.assertNotEqual(other.name, self.job().name)
        self.assertNotEqual(other.file, self.job().file)


# ---------------------------------------------------------------- install / uninstall / status

class Install(Case):
    def test_install_writes_the_job_and_hands_it_to_launchd(self):
        m = Manager(print=ABSENT)
        code, said = self.service("install", m)
        self.assertEqual(code, 0, said)
        u = self.job()
        self.assertEqual(u.file.read_text(), service.render(u))
        self.assertEqual(m.calls, [["launchctl", "print", f"gui/{os.getuid()}/{u.name}"],
                                   ["launchctl", "bootstrap", f"gui/{os.getuid()}", str(u.file)]])
        self.assertTrue((self.home / "kernel" / "service").is_dir())  # launchd opens the log there

    def test_install_reloads_a_loaded_job_that_is_not_running(self):
        m = Manager(print=LOADED)
        code, said = self.service("install", m)
        self.assertEqual(code, 0, said)
        self.assertEqual(m.verbs(), ["print", "bootout", "bootstrap"])

    def test_install_twice_never_restarts_a_dispatcher_the_service_is_running(self):
        self.assertEqual(self.service("install", Manager(print=ABSENT))[0], 0)
        before = self.job().file.read_text()
        m = Manager(print=RUNNING)
        code, said = self.service("install", m)
        self.assertEqual(code, 0, said)
        self.assertEqual(m.verbs(), ["print"])                  # no bootout: that would stop the running Runs
        self.assertEqual(self.job().file.read_text(), before)
        self.assertIn("4242", said)

    def test_install_on_linux_enables_and_starts_the_user_unit(self):
        m = Manager(is_active=(3, "inactive"))
        code, said = self.service("install", m, system="linux")
        self.assertEqual(code, 0, said)
        u = self.job("linux")
        self.assertEqual(m.calls, [["systemctl", "--user", "is-active", f"{u.name}.service"],
                                   ["systemctl", "--user", "daemon-reload"],
                                   ["systemctl", "--user", "enable", "--now", f"{u.name}.service"]])
        self.assertEqual(u.file.read_text(), service.render(u))
        self.assertIn("loginctl enable-linger", said)

    def test_install_lifts_the_deliberate_stop_but_not_the_guards_emergency_stop(self):
        mine, guards = self.mark("service"), self.mark("guard")
        code, said = self.service("install", Manager(print=ABSENT))
        self.assertEqual(code, 0, said)
        self.assertFalse(mine.exists())
        self.assertTrue(guards.exists())                        # only a person lifts that one (guard resume)
        self.assertIn("guard", said)
        self.assertIn("resume", said)

    def test_install_says_so_when_a_dispatcher_started_by_hand_holds_the_lock(self):
        lock = self.home / "kernel" / "supervisor.lock"
        lock.parent.mkdir(parents=True, exist_ok=True)
        with open(lock, "w") as held:
            fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
            code, said = self.service("install", Manager(print=ABSENT))
        self.assertEqual(code, 0, said)
        self.assertIn("接手", said)

    def test_a_failing_manager_call_is_reported_with_the_command_to_run_by_hand(self):
        m = Manager(print=ABSENT, bootstrap=(5, "Bootstrap failed: 5: Input/output error"))
        code, said = self.service("install", m)
        self.assertEqual(code, 1)
        self.assertIn("Input/output error", said)
        self.assertIn(f"launchctl bootstrap gui/{os.getuid()} {self.job().file}", said)

    def test_uninstall_unloads_and_removes_the_job(self):
        for system, verbs in (("darwin", ["print", "bootout"]), ("linux", ["is-active", "disable"])):
            with self.subTest(system):
                self.service("install", Manager(print=ABSENT), system=system)
                m = Manager()
                code, said = self.service("uninstall", m, system=system)
                self.assertEqual(code, 0, said)
                self.assertEqual(m.verbs(), verbs)
                self.assertFalse(self.job(system).file.exists())
                m = Manager()
                code, said = self.service("uninstall", m, system=system)  # again: nothing left to do
                self.assertEqual((code, m.calls), (0, []), said)

    def test_status_tells_installed_running_and_held_apart(self):
        code, said = self.service("status", Manager())
        self.assertEqual(code, 0)
        self.assertIn("没装", said)
        self.service("install", Manager(print=ABSENT))
        self.assertIn("4242", self.service("status", Manager(print=RUNNING))[1])
        self.mark("service")
        said = self.service("status", Manager(print=LOADED))[1]
        self.assertIn("sia stop", said)
        self.assertIn("sia service install", said)
        self.service("install", Manager(), system="linux")
        self.assertIn("在运行", self.service("status", Manager(is_active=(0, "active\n")), system="linux")[1])

    def test_only_macos_and_linux_are_supported(self):
        m = Manager()
        code, said = self.service("install", m, system="win32")
        self.assertEqual((code, m.calls), (2, []))
        self.assertIn("launchd", said)


if __name__ == "__main__":
    unittest.main()
