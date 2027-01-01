"""The always-on dispatcher (ADR-0031): `sia service install|uninstall|status` and the stop rule.

The real service manager is never touched. launchctl and systemctl calls go to a stand-in runner, and job files go
into a throwaway user home. The stop rule is proved on the real entry bin/sia against a throwaway SIA home.
One command reruns it: python3 -m unittest tests.test_service -v
"""

from __future__ import annotations

import concurrent.futures
import contextlib
import dataclasses
import fcntl
import io
import json
import os
import plistlib
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from kernel import cli, doctor, resuming, runs, service
from kernel.supervisor import DISPATCHES, Kernel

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
        self.kernel, self.lock = Kernel(self.home), None

    def service(self, action: str, manager: Manager, system: str = "darwin", begins=None) -> tuple[int, str]:
        """`begins`: what the dispatcher does that a start brings up. Left out, it works, until `over`."""
        manager.begins = begins or self.works
        return service.command(self.kernel, action, run=manager, system=system, user_home=self.user, environ=ENV)

    def holds(self) -> None:
        """A dispatcher takes the run lock. It has not said yet how its start went."""
        self.over()
        (self.home / "kernel").mkdir(exist_ok=True)
        self.lock = open(self.home / "kernel" / "supervisor.lock", "w")
        self.addCleanup(self.lock.close)
        fcntl.flock(self.lock, fcntl.LOCK_EX)
        self.lock.write(DISPATCHES)
        self.lock.flush()

    def works(self) -> None:
        self.holds()
        Kernel(self.home).record.event("serve_started")

    def over(self) -> None:
        """The dispatcher has ended."""
        if self.lock:
            self.lock.close()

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
        for line in ("Restart=on-failure", "RestartForceExitStatus=SIGHUP SIGINT SIGTERM SIGPIPE", "RestartSec=60", "KillMode=process", "WantedBy=default.target",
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
                    code, said = self.service(action, m, begins=lambda: None)
                    self.assertEqual(code, 1, said)
                    self.assertFalse(mine.exists())
                    self.assertTrue(guards.exists())            # only a person lifts that one (guard resume)
                    self.assertNotIn("resume", [a for c in m.calls for a in c])
                    self.assertIn("SIA did not start", said)
                    self.assertIn(f"{guards.parent} resume --home {self.home}", said)
        self.works()  # one started by hand is not held by that mark, but the service is
        code, said = self.service("start", Manager(print=LOADED), begins=lambda: None)
        self.assertEqual(code, 1, said)
        self.assertTrue(said.startswith("SIA works, started by hand, and the service does not take over: "), said)

    def test_start_lifts_what_sia_stop_left_before_the_job_starts(self):
        """With the real guard, whose own command lifts its mark."""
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
        self.assertEqual(self.service("start", Manager(print=ABSENT), begins=lambda: None)[0], 1)
        stops[0].unlink()
        subprocess.run([*SIA, "--home", str(self.home), "stop"], capture_output=True, timeout=60)
        begins = lambda: (left.extend(f for f in stops if f.exists()), self.works())  # noqa: E731
        code, said = self.service("start", Manager(print=ABSENT), begins=begins)
        self.assertEqual((code, said.splitlines()[0], left), (0, "SIA works in the background now.", []))
        self.assertFalse((guard / "last-stop.json").exists(), "that note is about an emergency stop")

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
        self.over()
        m = Manager(print=LOADED)
        code, said = self.service("start", m)
        self.assertEqual((code, m.verbs()), (0, ["print", "bootout", "bootstrap"]), said)
        self.assertIn("another terminal", file.read_text())
        self.assertNotIn("PATH", said)
        self.over()
        self.service("install", Manager(print=LOADED))
        self.assertEqual(file.read_text(), service.render(self.job()))

    def test_a_home_whose_path_is_typed_with_other_letters_has_the_job_that_it_was_installed_with(self):
        """A Mac's disk does not tell capital letters from small ones, and launchd does."""
        u = self.job()
        self.service("start", Manager(print=ABSENT))
        installed = u.name.upper()
        u.file.write_text(service.render(dataclasses.replace(u, name=installed)))
        for action in ("start", "install", "uninstall"):
            with self.subTest(action):
                self.over()
                m = Manager(print=LOADED)
                code, said = self.service(action, m)
                self.assertEqual(code, 0, said)
                self.assertEqual({a for c in m.calls for a in c if a.lower().endswith(u.name.lower())}, {f"gui/{os.getuid()}/{installed}"})
        elsewhere = tuple(str(self.user) if x == str(self.home) else x for x in u.argv)
        u.file.write_text(service.render(dataclasses.replace(u, name=installed, argv=elsewhere)))
        self.assertEqual(self.job().name, u.name, "that is another home's job")

    def test_one_home_is_one_job_on_a_disk_that_takes_capital_and_small_letters_for_the_same(self):
        other = self.home.with_name(self.home.name.upper())
        if not other.exists():
            self.skipTest("this disk tells them apart")
        self.service("start", Manager(print=ABSENT))
        self.assertEqual(service.unit(other, system="darwin", user_home=self.user, environ=ENV).name, self.job().name)

    def test_a_run_says_whether_the_person_or_the_guard_stopped_all_of_sia(self):
        for by, kind, says in (("sia stop", "person", "You stopped it."), ("guard stop", "guard", "The guard's emergency stop ended it.")):
            with self.subTest(by):
                self.mark("guard", by=by)
                a = {"id": "a-0001", "number": 1, "request": "#1 One", "status": "running", "spent_usd": "0", "active_seconds": 1, "calls": [],
                     "resumes": 0, "workspace": "/w"}
                self.kernel.runs.end_segment(a, runs.Paused.stopped())
                self.assertEqual((a["stop_kind"], resuming.reason_text(a).startswith(says)), (kind, True), resuming.reason_text(a))
                self.assertEqual(a["reason"].startswith(says), kind == "guard", "the record names the guard, and calls the person the decision maker")

    def test_start_and_install_write_a_job_anew_that_cannot_run_any_more(self):
        """The Python or the SIA that it names is gone, after an update for example."""
        for system, absent in (("darwin", ABSENT), ("linux", UNIT_ABSENT)):
            u = self.job(system)
            whole, asks = service.render(u), {"print": absent, "show": absent}
            for damage in (lambda t: t.replace(sys.executable, "/gone/python3"), lambda t: t.replace("/bin/sia", "/gone/sia"),
                           lambda t: t[:40]):
                with self.subTest(system, damage=damage(whole)[:400]):
                    self.over()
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

        def looked():
            self.assertTrue(mark.exists())
            if looks[0] is LOADED:
                self.over()
            return looks.pop(0)
        m.answers = mock.Mock(get=lambda verb, none: looked() if verb == "print" else none)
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

    def test_a_start_waits_for_the_stop_of_a_dispatcher_too_that_was_started_by_hand(self):
        self.works()
        self.mark("service")
        self.kernel.stop_switch.parent.mkdir(exist_ok=True)
        self.kernel.stop_switch.write_text("all")
        ends = threading.Timer(0.5, lambda: (self.kernel.stop_switch.unlink(), self.over()))
        ends.start()
        self.addCleanup(ends.join)
        code, said = self.service("start", Manager(print=ABSENT))
        self.assertEqual((code, said.splitlines()[0]), (0, "SIA works in the background now."))

    def test_a_start_takes_back_a_stop_that_nobody_has_taken_up(self):
        """The dispatcher still checks that its programs can log in, and would see the stop after that. The person has asked for SIA since."""
        for answer, want in ((RUNNING, "SIA works in the background now."), (ABSENT, "Another command of SIA is at work in this home.")):
            with self.subTest(want):
                self.holds()
                mark, at = self.mark("service"), time.monotonic()
                self.kernel.stop_switch.parent.mkdir(exist_ok=True)
                self.kernel.stop_switch.write_text("all")

                def says():
                    self.assertEqual((mark.exists(), self.kernel.stop_switch.exists()), (False, False))
                    self.kernel.record.event("serve_started")
                later = threading.Timer(0.5, says)
                later.start()
                self.addCleanup(later.join)
                code, said = self.service("start", Manager(print=answer), begins=lambda: None)
                later.join()
                self.assertEqual((code, said.partition(" The service tries")[0].splitlines()[0]), (0, want))
                self.assertEqual((mark.exists(), self.kernel.stop_switch.exists()), (False, False))
                self.assertLess(time.monotonic() - at, service.STOP_SECONDS / 2)
                time.sleep(1.1)  # the words carry whole seconds

    def test_a_stop_that_somebody_has_taken_up_is_no_start(self):
        """SIA ends with it, sooner or later: to lift its mark would leave SIA stopped and the person with "works already"."""
        run = {**self.kernel.runs.create("R"), "supervisor_pid": os.getpid()}
        for what, there, answer in (("waits for Orders", self.works, RUNNING), ("was started by hand", self.works, ABSENT),
                                    ("is at work on a Run", lambda: (self.holds(), self.kernel.runs.save(run)), RUNNING),
                                    ("is gone, but not its Run", self.over, RUNNING)):
            with self.subTest(what), mock.patch.object(service, "STOP_SECONDS", 0.3):
                there()
                self.kernel.stop_switch.parent.mkdir(exist_ok=True)
                self.kernel.stop_switch.write_text("all")
                mark, m = self.mark("service"), Manager(print=answer)
                code, said = self.service("start", m)
                self.assertEqual((code, said), (1, "SIA did not start: it is still stopping. What it does at this moment has to end first, so "
                                                   "try again in a moment."))
                self.assertEqual((mark.exists(), self.kernel.stop_switch.exists(), set(m.verbs())), (True, True, {"print"}))

    def test_a_stop_that_a_crash_cut_short_keeps_no_start_waiting(self):
        """The Run that it was for still counts as at work, and nobody is there any more who could end it."""
        self.kernel.runs.save({**self.kernel.runs.create("R"), "supervisor_pid": 2**22 + 1})
        self.kernel.stop_switch.write_text("all")
        self.mark("service")
        at = time.monotonic()
        code, said = self.service("start", Manager(print=ABSENT))
        self.assertEqual((code, said.splitlines()[0], self.kernel.stop_switch.exists()), (0, "SIA works in the background now.", False))
        self.assertLess(time.monotonic() - at, service.STOP_SECONDS / 2)

    def test_a_stop_that_comes_while_a_start_waits_holds(self):
        """Whoever speaks last decides."""
        for before in (False, True):
            with self.subTest(an_older_one_was_there=before):
                self.over()
                if before:
                    os.utime(self.mark("service"), (time.time() - 60,) * 2)
                looks, m = [RUNNING, RUNNING, LOADED], Manager()  # a process of the job that has no lock: it begins, or it ends

                def looked():
                    if len(looks) == 2:
                        self.mark("service")
                    return looks.pop(0) if looks else LOADED
                m.answers = mock.Mock(get=lambda verb, none: looked() if verb == "print" else none)
                code, said = self.service("start", m)
                self.assertEqual((code, said, set(m.verbs())), (1, "SIA did not start: it was stopped again.", {"print"}))
                self.assertTrue((self.home / "kernel" / "service" / "stopped").exists())

    def test_a_stop_holds_for_a_start_too_that_still_waits_for_another_one(self):
        """Both were asked for before the stop. The first one ends with it, and only then the second one looks for itself."""
        mark, waits = self.mark("service"), threading.Event()
        os.utime(mark, (time.time() - 60,) * 2)
        with concurrent.futures.ThreadPoolExecutor() as pool:
            one = pool.submit(self.service, "start", Manager(print=ABSENT), begins=lambda: (waits.set(), time.sleep(1), self.mark("service")))
            self.assertTrue(waits.wait(20))
            two = pool.submit(self.service, "start", Manager(print=ABSENT))
            self.assertEqual([x.result(30) for x in (one, two)], [(1, "SIA did not start: it was stopped again.")] * 2)
        self.assertTrue(mark.exists())

    def test_beside_another_command_a_start_says_at_once_that_the_service_comes_after_it(self):
        """`sia run` never says of itself that it works. To wait for its word, and then to speak of logins, helps nobody. Nor does a wait
        for the end of the Run that was begun after an old stop."""
        self.kernel.runs.save({**self.kernel.runs.create("R"), "supervisor_pid": os.getpid()})
        for old_stop in (False, True):
            with self.subTest(old_stop=old_stop):
                self.holds()
                self.lock.truncate(0)
                if old_stop:
                    self.mark("service")
                at = time.monotonic()
                code, said = self.service("start", Manager(print=ABSENT), begins=lambda: None)
                self.assertEqual((code, said.splitlines()[0]), (0, "Another command of SIA is at work in this home. The service tries every "
                                                                   "60 seconds and takes over when it ends."))
                self.assertLess(time.monotonic() - at, service.STOP_SECONDS / 2)

    def test_a_dispatcher_that_was_started_by_hand_after_a_stop_is_no_stop_under_way(self):
        os.utime(self.mark("service"), (time.time() - 60,) * 2)
        self.works()
        m = Manager(print=ABSENT)
        code, said = self.service("start", m, begins=lambda: None)
        self.assertEqual((code, "started by hand" in said), (0, True), said)
        self.assertEqual(m.verbs().count("print"), 1, "it waited for nothing")

    def refused(self, why: str = "No login.", request: str = "serve") -> None:
        self.kernel.record.event("start_refused", None, request=request, reason=why)

    def test_a_start_that_takes_long_says_that_it_goes_on(self):
        """The dispatcher holds its lock and checks that the programs can log in. It has not said yet how that went. The word of the one
        before it, which worked, says nothing of this one, whoever started this one: a person, or the system after a crash."""
        self.service("start", Manager(print=ABSENT))
        self.over()
        time.sleep(1.1)  # the words carry whole seconds
        with mock.patch.object(service, "START_SECONDS", 0.1):
            for answer, begins in ((ABSENT, self.holds), (RUNNING, lambda: None)):  # and again
                code, said = self.service("start", Manager(print=answer), begins=begins)
                self.assertEqual((code, said.splitlines()[0][:16]), (0, "SIA is starting."), said)
            self.refused()
            self.over()
            code, said = self.service("start", Manager(print=LOADED), begins=self.refused)
            self.assertEqual((code, said.splitlines()[0]), (1, "SIA did not start: No login."))

    def test_a_start_ends_with_a_stop_that_comes_meanwhile(self):
        """Nobody said that SIA works, and nothing tries again."""
        for began in (lambda: None, self.holds, self.works):
            with self.subTest(began=began):
                self.over()
                at = time.monotonic()
                code, said = self.service("start", Manager(print=ABSENT), begins=lambda: (began(), self.mark("service")))
                self.assertEqual((code, said), (1, "SIA did not start: it was stopped again."))
                self.assertLess(time.monotonic() - at, service.START_SECONDS / 2)

    def test_a_start_waits_for_a_process_that_was_refused_and_is_still_ending(self):
        """It starts nothing while that is there, and would then wait in vain for its word."""
        self.refused("An old reason.")
        looks = [RUNNING, RUNNING, LOADED]
        m = Manager()
        m.answers = mock.Mock(get=lambda verb, none: looks.pop(0) if verb == "print" else none)
        code, said = self.service("start", m, begins=self.refused)
        self.assertEqual((code, said.splitlines()[0], looks), (1, "SIA did not start: No login.", []))

    def test_a_start_says_which_login_does_not_work_and_how_to_repair_it(self):
        """It works in the background then, and starts nothing with that program: a person who reads only this knows why."""
        state = self.home / "kernel" / "state" / "login.json"
        state.parent.mkdir(parents=True)
        for held, says in (({"broken": {"codex": {"at": 5, "output": "Not logged in"}}}, True), ({}, False), ([1], False)):
            with self.subTest(held=held):
                state.write_text(json.dumps(held))
                self.over()
                code, said = self.service("start", Manager(print=ABSENT))
                self.assertEqual(code, 0, said)
                self.assertEqual(["Not logged in" in said, "log in to SIA's own Codex again" in said], [says, says], said)

    def test_a_file_that_cannot_be_written_is_said(self):
        for folder in (self.home / "kernel" / "records", self.job().file.parent):
            with self.subTest(folder.name):
                folder.mkdir(parents=True)
                folder.chmod(0o500)
                self.addCleanup(folder.chmod, 0o700)
                code, said = self.service("start", Manager(print=ABSENT))
                folder.chmod(0o700)
                self.assertEqual(code, 1)
                self.assertRegex(said, rf"^SIA did not start, because {re.escape(str(folder))}/\S+ cannot be read or written \(Permission denied\)\.$")

    def test_two_starts_at_the_same_moment_go_one_after_the_other(self):
        first, inside, go_on = Manager(print=ABSENT), threading.Event(), threading.Event()
        begins = lambda: (inside.set(), go_on.wait(20), self.works())  # noqa: E731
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
        self.refused("An old reason.")
        refused = lambda request, why: lambda: self.refused(why, request)  # noqa: E731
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
        self.works()
        code, said = self.service("install", Manager(print=ABSENT), begins=lambda: None)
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
                # The job must not start the dispatcher again when that one ends, before the manager unloads the job.
                stop = lambda: (order.append("stop" if service.held(self.home) else "no mark"), (0, ""))[1]  # noqa: E731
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
        self.over()
        self.service("install", Manager(), system="linux")
        self.assertIn("4242", self.service("status", Manager(show=UNIT_RUNNING), system="linux")[1])

    def test_the_system_keeps_sia_running_only_while_its_job_runs(self):
        for answer, want in ((ABSENT, False), (LOADED, False), (RUNNING, True)):
            with mock.patch.object(service, "_run", return_value=answer), mock.patch.object(sys, "platform", "darwin"):
                self.assertIs(service.resident(self.kernel), want)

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

    def events(self, *names: str) -> list[dict]:
        f = self.home / "kernel" / "records" / "events.jsonl"
        lines = f.read_text().splitlines() if f.exists() else []
        return [e for e in map(json.loads, lines) if e["event"] in names]

    def started(self) -> list[dict]:
        return self.events("serve_started", "start_refused")

    def waits(self) -> list[dict]:
        """It works and has nothing to do."""
        return self.events("idle_waiting")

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

    def working_home(self) -> None:
        """A home whose agents are the test suite's fake ones."""
        self.home = Path(os.path.realpath(tempfile.mkdtemp(prefix="sia-h-", dir="/tmp")))  # Cursor needs a short path
        self.addCleanup(shutil.rmtree, self.home, ignore_errors=True)
        doctor.make_home(self.home, 5, 60, None)
        subprocess.run([sys.executable, str(REPO / "tests" / "clean_home.py"), "--fake-agent", str(self.home / "kernel" / "config.json")],
                       check=True, capture_output=True, timeout=60)

    def test_only_a_stop_keeps_it_down_whatever_it_was_at(self):
        """The guard ends the dispatcher for a moment when it goes back to the Kernel before, and a system can end one too."""
        self.working_home()
        for ends, code in ((lambda p: p.terminate(), 3), (lambda p: self.sia("stop"), 0)):
            before = len(self.waits())
            p = subprocess.Popen([*SIA, "--home", str(self.home), "serve"], env={**os.environ, "SIA_SERVICE": "1"}, cwd=self.home,
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            self.addCleanup(lambda p=p: (p.kill(), p.wait()))
            until = time.monotonic() + 60
            while len(self.waits()) == before and time.monotonic() < until:
                time.sleep(0.1)
            self.assertGreater(len(self.waits()), before)
            ends(p)
            self.assertEqual(p.wait(60), code)  # 0: launchd and systemd leave it down

    def test_the_record_tells_a_start_by_the_system_from_one_by_a_person(self):
        self.working_home()
        self.kernel = Kernel(self.home)
        self.sia("serve", "--until-idle", by_service=True)
        self.sia("serve", "--until-idle")
        self.service("start", Manager(print=ABSENT))
        said = [(e["event"], e.get("by")) for e in self.events("serve_started", "service_start_asked")]
        self.assertEqual(said[:3], [("serve_started", "service"), ("serve_started", None), ("service_start_asked", None)])

    def test_a_damaged_record_is_a_reason_not_to_start_and_no_crash_after_it(self):
        self.working_home()
        for file, held, want in (("channel/inbox.json", json.dumps({"items": [{"number": 1}]}), "Item 1 in "),
                                 ("state/items.json", "{", "says which Orders are approved, and it is damaged"),
                                 ("state/items.json", "[1]", "says which Orders are approved, and it is damaged")):
            with self.subTest(file, held=held):
                f = self.home / "kernel" / file
                f.parent.mkdir(exist_ok=True)
                f.write_text(held)
                r = self.sia("serve", by_service=True)
                self.assertEqual((r.returncode, self.started()[-1]["event"]), (2, "start_refused"), r.stdout + r.stderr)
                self.assertIn(want, self.started()[-1]["reason"])
                f.unlink()

    def test_a_stop_counts_while_the_dispatcher_still_checks_the_logins_and_an_older_one_does_not(self):
        self.working_home()
        k = Kernel(self.home)
        k.stop_switch.parent.mkdir(exist_ok=True)
        k.stop_switch.write_text("all")  # of a dispatcher that is gone
        seen, late = [], threading.Timer(10, lambda: (seen.append("late"), k.stop_switch.write_text("all")))  # else it stays up for ever
        late.start()

        def checks():
            seen.append(k.stop_switch.exists())
            k.stop_switch.write_text("all")  # `sia stop`
        with mock.patch.object(k, "preflight", checks), mock.patch.object(k, "catch_stop_signals"):
            code, said = k.serve()
        late.cancel()
        self.assertEqual((seen, k.stop_switch.exists()), ([False], False), said)

    def test_sia_stop_waits_on_while_the_dispatcher_changes_to_another_kernel(self):
        """Nobody holds the lock then. What `sia stop` wrote is still there, and the dispatcher takes it away when it ends."""
        k, ended = Kernel(self.home), []
        self.holds()

        def changes_over():
            while not k.stop_switch.exists():
                time.sleep(0.01)
            self.over()
            time.sleep(0.5)
            self.holds()
            k.stop_switch.unlink()
            ended.append("the new Kernel")
            self.over()
        threading.Thread(target=changes_over, daemon=True).start()
        code, said = k.stop()
        self.assertEqual((code, ended), (0, ["the new Kernel"]), said)

    def test_a_stop_that_the_job_meets_only_after_its_first_look_holds_it_too(self):
        self.working_home()
        k, looks, argv = Kernel(self.home), [], ["--home", str(self.home), "serve", "--until-idle"]

        def looked(asked):
            looks.append((asked, k.run_lock_held()))
            return "Stopped." if len(looks) == 2 else ""
        with mock.patch.object(service, "held_back", looked), contextlib.redirect_stdout(io.StringIO()) as out, \
                mock.patch.object(cli.kernels, "keep_installed", return_value=False):  # it would hand this very process over
            code = cli.main(argv)
        self.assertEqual((code, looks, out.getvalue().splitlines()[0], self.started()), (0, [(argv, False), (argv, True)], "Stopped.", []))

    def test_a_stop_for_a_run_that_a_crash_ended_does_not_end_the_next_start(self):
        """The computer went down while SIA stopped that Run. Nobody has cleared the stop, and the Run still counts as at work."""
        self.working_home()
        k = Kernel(self.home)
        gone = subprocess.Popen(["/usr/bin/true"])
        gone.wait()
        k.runs.save({**k.runs.create("R"), "supervisor_pid": gone.pid})
        k.stop_switch.write_text("service")
        seen = []

        def checks():
            seen.append((k.stop_switch.exists(), [a["status"] for a in k.runs.all()]))
            raise runs.Refused("That is enough.")
        with mock.patch.object(k, "preflight", checks):
            self.assertEqual(k.serve(), (2, "That is enough."))
        self.assertEqual(seen, [(False, ["stopped"])])

    def test_a_serve_beside_one_that_works_leaves_no_word_on_a_start(self):
        self.working_home()
        self.works()
        r = self.sia("serve")
        self.assertEqual((r.returncode, "it already runs in this home" in r.stdout + r.stderr), (2, True))
        self.assertEqual([e["event"] for e in self.started()], ["serve_started"])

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
