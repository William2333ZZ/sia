"""The always-on dispatcher (ADR-0031): `sia service install|uninstall|status` and the stop rule.

The real service manager is never touched. launchctl and systemctl calls go to a stand-in runner, and job files go
into a throwaway user home. The stop rule is proved on the real entry bin/sia against a throwaway SIA home.
One command reruns it: python3 -m unittest tests.test_service -v
"""

from __future__ import annotations

import concurrent.futures
import fcntl
import json
import os
import plistlib
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from kernel import doctor, service
from kernel.supervisor import Kernel

REPO = Path(__file__).resolve().parent.parent
SIA = [sys.executable, str(REPO / "bin" / "sia")]
ENV = {"PATH": "/opt/homebrew/bin:/usr/bin:/bin", "HTTPS_PROXY": "http://127.0.0.1:7890",
       "ALL_PROXY": "socks5://user:hunter2@proxy.example:1080", "GH_TOKEN": "ghp_secret", "HOME": "/Users/someone"}


def throwaway(prefix: str) -> Path:
    return Path(os.path.realpath(tempfile.mkdtemp(prefix=prefix)))


class Manager:
    """Stands in for launchctl and systemctl: records each call and answers from a script keyed by the verb. `begins`: what the
    dispatcher does that it starts. The guard's own command is the real one."""

    def __init__(self, **answers: tuple[int, str]) -> None:
        self.calls: list[list[str]] = []
        self.answers = answers
        self.begins = lambda: None

    def __call__(self, argv: list[str]) -> tuple[int, str]:
        self.calls.append(list(argv))
        if argv[0] == sys.executable:
            return service._run(argv)
        verb = next(a for a in argv[1:] if not a.startswith("--"))
        code, out = self.answers.get(verb.replace("-", "_"), (0, ""))
        if code == 0 and verb in ("bootstrap", "enable"):
            self.begins()
        return code, out

    def verbs(self) -> list[str]:
        return [next(a for a in c[1:] if not a.startswith("--")) for c in self.calls]


ABSENT = (113, 'Bad request.\nCould not find service "sia.serve.x" in domain for user gui: 501\n')
LOADED = (0, "gui/501/sia.serve.x = {\n\tactive count = 0\n\tstate = not running\n\n\tlast exit code = 0\n}\n")
RUNNING = (0, "gui/501/sia.serve.x = {\n\tactive count = 1\n\tstate = running\n\n\tpid = 4242\n}\n")
# `systemctl --user show` answers 0 with LoadState=not-found for a unit it does not know.
UNIT_ABSENT = (0, "LoadState=not-found\nActiveState=inactive\nMainPID=0\nExecMainStatus=0\n")
UNIT_LOADED = (0, "LoadState=loaded\nActiveState=failed\nMainPID=0\nExecMainStatus=1\n")
UNIT_RUNNING = (0, "LoadState=loaded\nActiveState=active\nMainPID=4242\nExecMainStatus=0\n")


class Case(unittest.TestCase):
    def setUp(self) -> None:
        self.home = throwaway("sia-service-home-")
        self.user = throwaway("sia-service-user-")
        for d in (self.home, self.user):
            self.addCleanup(shutil.rmtree, d, ignore_errors=True)
        self.kernel = Kernel(self.home)

    def service(self, action: str, manager: Manager, system: str = "darwin", begins=None) -> tuple[int, str]:
        manager.begins = begins or (lambda: self.kernel.record.event("serve_started"))
        return service.command(self.kernel, action, run=manager, system=system, user_home=self.user, environ=ENV)

    def job(self, system: str = "darwin") -> service.Unit:
        return service.unit(self.home, system=system, user_home=self.user, environ=ENV)

    def mark(self, *where: str, by: str = "") -> Path:
        f = self.home.joinpath("kernel", *where, "stopped")
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(json.dumps({"by": by} if by else {}))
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
        m = Manager(show=UNIT_ABSENT)
        code, said = self.service("install", m, system="linux")
        self.assertEqual(code, 0, said)
        u = self.job("linux")
        self.assertEqual(m.calls, [["systemctl", "--user", "show", "--property=LoadState,ActiveState,MainPID,"
                                    "ExecMainStatus", f"{u.name}.service"],
                                   ["systemctl", "--user", "daemon-reload"],
                                   ["systemctl", "--user", "enable", "--now", f"{u.name}.service"]])
        self.assertEqual(u.file.read_text(), service.render(u))
        self.assertIn("loginctl enable-linger", said)

    def test_start_and_install_do_not_lift_the_guards_emergency_stop_and_say_that_sia_does_not_work(self):
        for action in ("start", "install"):
            for by in ("guard stop", ""):                       # "": a mark that does not say who left it
                with self.subTest(action, by=by):
                    mine, guards, m = self.mark("service"), self.mark("guard", by=by), Manager(print=ABSENT)
                    code, said = self.service(action, m)
                    self.assertEqual(code, 1, said)
                    self.assertFalse(mine.exists())
                    self.assertTrue(guards.exists())            # only a person lifts that one (guard resume)
                    self.assertNotIn("resume", [a for c in m.calls for a in c])
                    self.assertIn("SIA did not start", said)
                    self.assertIn(f"{guards.parent} resume --home {self.home}", said)

    def test_start_lifts_what_sia_stop_left_before_the_job_starts(self):
        """With the real guard, whose own command lifts its mark and notes when the stop was."""
        guard = self.home / "kernel" / "guard"
        shutil.copytree(REPO / "guard", guard)
        subprocess.run([*SIA, "--home", str(self.home), "stop"], capture_output=True, timeout=60)
        stops, left = [guard / "stopped", self.home / "kernel" / "service" / "stopped"], []
        self.assertEqual([f.exists() for f in stops], [True, True])
        guards = json.dumps({"by": "guard stop"})               # its emergency stop, which only a person lifts, by its own command
        stops[0].write_text(guards)
        r = subprocess.run([*SIA, "--home", str(self.home), "stop"], capture_output=True, text=True, timeout=60)
        self.assertEqual(stops[0].read_text(), guards)
        self.assertIn(f"emergency stop is still in force. A person lifts it with `python3 {guard} resume", r.stdout)
        self.assertEqual(self.service("start", Manager(print=ABSENT))[0], 1)
        stops[0].unlink()
        subprocess.run([*SIA, "--home", str(self.home), "stop"], capture_output=True, timeout=60)
        begins = lambda: (left.extend(f for f in stops if f.exists()), self.kernel.record.event("serve_started"))  # noqa: E731
        code, said = self.service("start", Manager(print=ABSENT), begins=begins)
        self.assertEqual((code, said.splitlines()[0], left), (0, "SIA works in the background now.", []))
        self.assertIn("resumed_at", json.loads((guard / "last-stop.json").read_text()))

    def test_a_guard_that_does_not_go_on_keeps_sia_stopped(self):
        mine, guards, m = self.mark("service"), self.mark("guard", by="sia stop"), Manager(print=ABSENT)
        code, said = self.service("start", m)                   # its folder holds no program
        self.assertEqual(code, 1, said)
        self.assertIn(f"{guards.parent} resume --home {self.home}", said)
        self.assertTrue(mine.exists() and guards.exists())
        self.assertEqual(m.verbs()[0], "print")
        self.assertEqual(len(m.calls), 2)                       # nothing was started

    def test_start_leaves_a_job_that_is_there_as_it_is_and_install_writes_it_anew(self):
        self.service("start", Manager(print=ABSENT))            # none was there: it is written
        file = self.job().file
        self.assertEqual(file.read_text(), service.render(self.job()))
        file.write_text(file.read_text() + "\n<!-- by another terminal -->\n")
        m = Manager(print=LOADED)
        code, said = self.service("start", m)
        self.assertEqual((code, m.verbs()), (0, ["print", "bootout", "bootstrap"]), said)
        self.assertIn("another terminal", file.read_text())
        self.assertNotIn("PATH", said)
        self.service("install", Manager(print=LOADED))
        self.assertEqual(file.read_text(), service.render(self.job()))

    def test_start_and_install_write_a_job_anew_that_cannot_run_any_more(self):
        """The Python or the SIA that it names is gone, after an update for example."""
        for system, absent in (("darwin", ABSENT), ("linux", UNIT_ABSENT)):
            u = self.job(system)
            whole, asks = service.render(u), {"print": absent, "show": absent}
            for damage in (lambda t: t.replace(sys.executable, "/gone/python3"), lambda t: t.replace("/bin/sia", "/gone/sia"),
                           lambda t: t[:40]):
                with self.subTest(system, damage=damage(whole)[:400]):
                    u.file.parent.mkdir(parents=True, exist_ok=True)
                    u.file.write_text(damage(whole))
                    code, said = self.service("start", Manager(**asks), system=system)
                    self.assertEqual((code, u.file.read_text()), (0, whole), said)
                    self.assertIn(str(u.file), said)

    def test_a_start_waits_for_a_stop_that_is_under_way(self):
        """Else it would find SIA at work, lift the mark, and leave SIA to end with that stop."""
        self.service("start", Manager(print=ABSENT))
        mark, looks = self.mark("service"), [RUNNING, RUNNING, LOADED]
        m = Manager()
        m.answers = mock.Mock(get=lambda verb, none: (self.assertTrue(mark.exists()), looks.pop(0))[1] if verb == "print" else none)
        code, said = self.service("start", m)
        self.assertEqual((code, said.splitlines()[0], looks), (0, "SIA works in the background now.", []))
        self.assertEqual(m.verbs(), ["print"] * 3 + ["bootout", "bootstrap"])
        self.assertFalse(mark.exists())
        self.mark("service")
        with mock.patch.object(service, "STOP_SECONDS", 0.1):   # that stop has given up: SIA goes on
            code, said = self.service("start", Manager(print=RUNNING))
        self.assertEqual((code, said.splitlines()[0]), (0, "SIA works in the background already (process 4242)."))
        for action in ("install", "start"):  # and to ask again, or to write the job anew, changes nothing about that
            self.assertIn("SIA works in the background already", self.service(action, Manager(print=RUNNING), begins=lambda: None)[1])

    def test_a_dispatcher_that_was_started_by_hand_after_a_stop_is_no_stop_under_way(self):
        self.mark("service")
        os.utime(self.home / "kernel" / "service" / "stopped", (time.time() - 60,) * 2)
        self.kernel.record.event("serve_started")
        with open(self.home / "kernel" / "supervisor.lock", "w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            m = Manager(print=ABSENT)
            code, said = self.service("start", m, begins=lambda: None)
        self.assertEqual((code, "started by hand" in said), (0, True), said)
        self.assertEqual(m.verbs().count("print"), 1, "it waited for nothing")

    def test_a_start_that_takes_long_says_that_it_goes_on(self):
        """The dispatcher holds its lock and checks that the programs can log in. It has not said yet how that went."""
        self.service("start", Manager(print=ABSENT))  # an earlier start that worked says nothing of this one
        with open(self.home / "kernel" / "supervisor.lock", "w") as lock, mock.patch.object(service, "START_SECONDS", 0.1):
            begins = lambda: fcntl.flock(lock, fcntl.LOCK_EX)  # noqa: E731
            for m in (Manager(print=ABSENT), Manager(print=RUNNING)):  # and again, while it is still at it
                code, said = self.service("start", m, begins=begins)
                self.assertEqual((code, said.splitlines()[0][:16]), (0, "SIA is starting."), said)
            self.kernel.record.event("start_refused", None, request="serve", reason="No login.")
            begins = lambda: self.kernel.record.event("start_refused", None, request="serve", reason="No login.")  # noqa: E731
            fcntl.flock(lock, fcntl.LOCK_UN)
            code, said = self.service("start", Manager(print=LOADED), begins=begins)
            self.assertEqual((code, said.splitlines()[0]), (1, "SIA did not start: No login."))

    def test_two_starts_at_the_same_moment_go_one_after_the_other(self):
        first, inside, go_on = Manager(print=ABSENT), threading.Event(), threading.Event()
        begins = lambda: (inside.set(), go_on.wait(20), self.kernel.record.event("serve_started"))  # noqa: E731
        second = Manager(print=RUNNING)
        with concurrent.futures.ThreadPoolExecutor() as pool:
            one = pool.submit(self.service, "start", first, begins=begins)
            self.assertTrue(inside.wait(20))
            two = pool.submit(self.service, "start", second)
            time.sleep(0.3)
            self.assertEqual(second.calls, [])
            go_on.set()
            self.assertEqual([x.result(20)[1].splitlines()[0] for x in (one, two)],
                             ["SIA works in the background now.", "SIA works in the background already (process 4242)."])

    def test_it_says_that_sia_works_only_on_the_dispatchers_word_and_else_why_not(self):
        self.kernel.record.event("start_refused", None, request="serve", reason="An old reason.")
        refused = lambda request, why: lambda: self.kernel.record.event("start_refused", None, request=request, reason=why)  # noqa: E731
        silent = "its dispatcher said nothing for 0.1 seconds."
        for begins, want in ((refused("serve", "GitHub did not answer."), "GitHub did not answer."),
                             (refused("serve", "SIA did not start: no login."), "no login."),
                             (refused("run", "Not the dispatcher."), silent), (lambda: None, silent)):
            with self.subTest(want), mock.patch.object(service, "START_SECONDS", 0.1):
                code, said = self.service("start", Manager(print=ABSENT), begins=begins)
                self.assertEqual((code, said.splitlines()[0]), (1, f"SIA did not start: {want}"))
                self.assertIn("serve.log", said)
                self.assertNotIn("after a crash", said)
        self.assertEqual(self.service("start", Manager(print=LOADED))[0], 0)

    def test_install_says_so_when_a_dispatcher_started_by_hand_holds_the_lock(self):
        lock = self.home / "kernel" / "supervisor.lock"
        lock.parent.mkdir(parents=True, exist_ok=True)
        with open(lock, "w") as held:
            fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
            code, said = self.service("install", Manager(print=ABSENT))
        self.assertEqual(code, 0, said)
        self.assertIn("takes over", said)

    def test_a_failing_manager_call_is_reported_with_the_command_to_run_by_hand(self):
        m = Manager(print=ABSENT, bootstrap=(5, "Bootstrap failed: 5: Input/output error"))
        code, said = self.service("install", m)
        self.assertEqual(code, 1)
        self.assertIn("Input/output error", said)
        self.assertIn(f"launchctl bootstrap gui/{os.getuid()} {self.job().file}", said)

    def test_uninstall_unloads_and_removes_the_job(self):
        for system, verbs in (("darwin", ["print", "bootout"]), ("linux", ["show", "disable"])):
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

    def test_uninstall_stops_the_services_runs_the_way_sia_stop_does_before_the_manager_ends_serve(self):
        # The manager ends serve with SIGTERM, which the Kernel carries on from by itself at the next start
        # (ADR-0033). Uninstalling is a person's stop, so the Runs are stopped first and wait for that person.
        for answer, want in ((RUNNING, ["print", "stop", "bootout"]), (LOADED, ["print", "bootout"])):
            with self.subTest(want):
                self.service("install", Manager(print=ABSENT))
                order, m = [], Manager(print=answer)
                stop = lambda: (order.append("stop"), (0, ""))[1]  # noqa: E731
                with mock.patch.object(self.kernel, "stop", stop):
                    code, said = self.service("uninstall", lambda argv: (order.append(argv[1]), m(argv))[1])
                self.assertEqual(code, 0, said)
                self.assertEqual(order, want)

    def test_status_tells_installed_running_and_held_apart(self):
        code, said = self.service("status", Manager())
        self.assertEqual(code, 0)
        self.assertIn("not installed", said)
        self.service("install", Manager(print=ABSENT))
        self.assertIn("4242", self.service("status", Manager(print=RUNNING))[1])
        self.mark("service")
        said = self.service("status", Manager(print=LOADED))[1]
        self.assertIn("sia stop", said)
        self.assertIn("sia service start", said)
        self.service("install", Manager(), system="linux")
        self.assertIn("4242", self.service("status", Manager(show=UNIT_RUNNING), system="linux")[1])

    def test_systemd_tells_absent_loaded_and_running_apart_as_launchd_does(self):
        u = self.job("linux")
        self.assertEqual(service.state_of(u, *UNIT_ABSENT), ("absent", ""))
        self.assertEqual(service.state_of(u, 1, "Failed to connect to bus"), ("absent", ""))
        self.assertEqual(service.state_of(u, *UNIT_LOADED)[0], "loaded")
        self.assertIn("1", service.state_of(u, *UNIT_LOADED)[1])          # its last exit, as launchd's
        self.assertEqual(service.state_of(u, *UNIT_RUNNING)[0], "running")
        self.assertIn("4242", service.state_of(u, *UNIT_RUNNING)[1])
        d = self.job("darwin")                                            # launchd's reading is unchanged
        self.assertEqual(service.state_of(d, *ABSENT), ("absent", ""))
        self.assertEqual(service.state_of(d, *LOADED)[0], "loaded")
        self.assertTrue(service.state_of(d, *LOADED)[1].endswith("0"))
        self.assertEqual(service.state_of(d, *RUNNING)[0], "running")
        self.assertTrue(service.state_of(d, *RUNNING)[1].endswith(" 4242"))

    def test_uninstall_on_linux_stops_the_runs_first_as_on_macos(self):
        self.service("install", Manager(show=UNIT_ABSENT), system="linux")
        order, m = [], Manager(show=UNIT_RUNNING)
        stop = lambda: (order.append("stop"), (0, ""))[1]  # noqa: E731
        with mock.patch.object(self.kernel, "stop", stop):
            code, said = self.service("uninstall", lambda argv: (order.append(argv[2]), m(argv))[1], system="linux")
        self.assertEqual(code, 0, said)
        self.assertEqual(order, ["show", "stop", "disable"])

    def test_only_macos_and_linux_are_supported(self):
        m = Manager()
        code, said = self.service("install", m, system="win32")
        self.assertEqual((code, m.calls), (2, []))
        self.assertIn("launchd", said)


# ---------------------------------------------------------------- the stop rule, on the real entry

STUB_KERNEL = """import os, sys
from pathlib import Path
home = Path(sys.argv[sys.argv.index("--home") + 1])
with open(home / "ran.log", "a") as f:
    f.write(" ".join(sys.argv[1:]) + " SIA_SERVICE=" + os.environ.get("SIA_SERVICE", "") + "\\n")
"""


class StopRule(Case):
    def sia(self, *args: str, by_service: bool = False) -> subprocess.CompletedProcess:
        env = {k: v for k, v in os.environ.items() if k not in ("SIA_HOME", "SIA_SERVICE")}
        if by_service:
            env["SIA_SERVICE"] = "1"  # what the job file sets
        return subprocess.run([*SIA, "--home", str(self.home), *args], capture_output=True, text=True, timeout=60,
                              env=env, cwd=self.home)

    def started(self) -> list[dict]:
        f = self.home / "kernel" / "records" / "events.jsonl"
        lines = f.read_text().splitlines() if f.exists() else []
        return [e for e in map(json.loads, lines) if e["event"] in ("serve_started", "start_refused")]

    def test_sia_stop_leaves_the_mark_even_when_nothing_is_running(self):
        # The service may be between a crash and its restart: the stop must still keep it down.
        r = self.sia("stop")
        self.assertNotIn("Traceback", r.stdout + r.stderr)
        self.assertTrue((self.home / "kernel" / "service" / "stopped").exists())

    def test_after_a_deliberate_stop_the_service_start_exits_cleanly_without_dispatching(self):
        self.sia("stop")
        r = self.sia("serve", by_service=True)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)  # 0: launchd and systemd leave it down
        self.assertIn("sia stop", r.stdout)
        self.assertEqual(self.started(), [])
        self.assertFalse((self.home / "kernel" / "supervisor.lock").exists())

    def test_the_guards_emergency_stop_holds_the_service_too(self):
        self.mark("guard")
        r = self.sia("serve", by_service=True)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("guard", r.stdout)
        self.assertEqual(self.started(), [])

    def test_a_dispatcher_that_fails_exits_nonzero_so_the_service_restarts_it(self):
        r = self.sia("serve", by_service=True)             # no kernel config yet: refused
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertEqual([e["event"] for e in self.started()], ["start_refused"])

    def test_a_damaged_inbox_is_a_reason_not_to_start_and_no_crash_after_it(self):
        home = Path(self.home)
        doctor.make_home(home, 5, 60, None)
        subprocess.run([sys.executable, str(REPO / "tests" / "clean_home.py"), "--fake-agent", str(home / "kernel" / "config.json")],
                       check=True, capture_output=True, timeout=60)
        (home / "kernel" / "channel").mkdir(exist_ok=True)
        (home / "kernel" / "channel" / "inbox.json").write_text(json.dumps({"items": [{"number": 1}]}))
        r = self.sia("serve", by_service=True)
        self.assertEqual((r.returncode, [e["event"] for e in self.started()]), (2, ["start_refused"]), r.stdout + r.stderr)
        self.assertIn("Item 1 in ", self.started()[0]["reason"])

    def test_the_operator_starting_serve_by_hand_is_not_held(self):
        self.mark("service")
        r = self.sia("serve")
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)  # the ordinary serve ran (and refused: no config)
        self.assertEqual([e["event"] for e in self.started()], ["start_refused"])

    def test_the_service_entry_holds_on_its_own_and_otherwise_starts_the_current_kernel(self):
        # The job names the Kernel copy that installed it. After a switch that copy hands serve to the current
        # Kernel, which may be older and know nothing of the stop rule: the hold is decided before the hand-over.
        stub = self.home / "kernel" / "kernels" / "k9"
        (stub / "kernel").mkdir(parents=True)
        (stub / "kernel" / "supervisor.py").write_text("")
        (stub / "bin").mkdir()
        (stub / "bin" / "sia").write_text(STUB_KERNEL)
        (self.home / "kernel" / "kernels" / "current.json").write_text(json.dumps({"current": "k9"}))
        self.mark("service")
        r = self.sia("serve", by_service=True)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertFalse((self.home / "ran.log").exists())
        (self.home / "kernel" / "service" / "stopped").unlink()
        r = self.sia("serve", by_service=True)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual((self.home / "ran.log").read_text(), f"--home {self.home} serve SIA_SERVICE=1\n")


if __name__ == "__main__":
    unittest.main()
