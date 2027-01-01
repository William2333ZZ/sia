"""Which process a number in SIA's records stands for (kernel/processes.py).

The system gives a number out again once its process is over. What is at stake is a program of the person's that has one by now.

One command: python3 -m unittest tests.test_processes -v
"""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from kernel import processes, runs, supervisor
from tests.test_parallel import impl_writes
from tests.test_self_resume import Case

REPO = Path(__file__).resolve().parent.parent
BEFORE = "0.000000"  # when another one with the same number had begun
BEFORE_IN_WORDS = "Thu Jan  1 00:00:00 1970"


def program(case: unittest.TestCase) -> subprocess.Popen:
    """Something that runs, and leads a group of its own, as an agent of SIA's does."""
    p = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"], start_new_session=True)
    case.addCleanup(p.wait)
    case.addCleanup(p.kill)
    return p


def in_words(pid: int) -> str:
    """What `ps` says of when it began: this is what a Kernel from before `began` wrote down."""
    return subprocess.run(["/bin/ps", "-o", "lstart=", "-p", str(pid)], capture_output=True, text=True).stdout.strip()


def soon(case: unittest.TestCase, true) -> None:
    until = time.monotonic() + 20
    while not true():
        case.assertLess(time.monotonic(), until, "waited too long")
        time.sleep(0.02)


class TheSystemSays(unittest.TestCase):
    def test_when_one_began_in_the_same_words_in_every_language_and_time_zone(self):
        p = program(self)
        here = processes.began(p.pid)
        self.assertTrue(here)
        for env in ({"TZ": "Asia/Tokyo", "LC_ALL": "C"}, {"TZ": "America/New_York", "LC_ALL": "de_DE.UTF-8"}):
            there = subprocess.run([sys.executable, "-B", "-c", f"from kernel import processes; print(processes.began({p.pid}))"],
                                   cwd=REPO, env={**os.environ, **env}, capture_output=True, text=True)
            self.assertEqual(there.stdout.strip(), here, there.stderr)

    def test_another_one_began_at_another_time(self):
        one = program(self)
        time.sleep(0.05)
        self.assertNotEqual(processes.began(one.pid), processes.began(program(self).pid))

    def test_one_that_is_over_is_gone_also_while_nobody_has_taken_note_of_its_end(self):
        p = subprocess.Popen([sys.executable, "-c", "pass"])
        self.addCleanup(p.wait)
        soon(self, lambda: processes.began(p.pid) == "")
        os.kill(p.pid, 0)  # the system still keeps its number
        self.assertTrue(processes.over(p.pid))
        self.assertRaises(ProcessLookupError, os.kill, p.pid, 0)

    def test_what_is_no_process_is_gone(self):
        for pid in (None, 0, -1, True, "12", 2 ** 22 + 12345, 2 ** 70):
            with self.subTest(pid=pid):
                self.assertEqual(processes.began(pid), "")

    def test_also_to_one_who_may_signal_nobody(self):
        p = program(self)
        here = processes.began(p.pid)
        with mock.patch.object(os, "kill", side_effect=PermissionError):  # as in the sandbox of another program
            self.assertEqual(processes.began(p.pid), here)
            self.assertTrue(processes.there(processes.name({}, "pid", p.pid), "pid"))

    def test_on_a_linux_that_does_not_name_its_start(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(processes, "PROC", Path(tmp)), mock.patch.object(sys, "platform", "linux"):
            stat = Path(tmp) / str(os.getpid()) / "stat"
            boot = Path(tmp) / "sys/kernel/random/boot_id"
            stat.parent.mkdir()
            boot.parent.mkdir(parents=True)

            def said(state="S", ticks=777):
                stat.write_text(f"{os.getpid()} (a (b) c) {state} {'0 ' * 18}{ticks} 0 0\n")
                return processes.began(os.getpid())
            self.assertIsNone(processes.began(os.getpid()), "Linux says nothing of it")
            self.assertEqual((said(), said(ticks=778), said(state="Z")), (" 777", " 778", ""))
            boot.write_text("one start\n")
            self.assertEqual(said(), "one start 777")


class ARecord(unittest.TestCase):
    def test_says_when_each_process_that_it_names_began_and_nothing_of_the_one_before(self):
        a, one, two = {}, program(self).pid, program(self).pid
        for pid in (one, two):
            self.assertEqual(processes.name(a, "pid", pid), {"pid": pid, "began": {str(pid): processes.began(pid)}})
        self.assertEqual(processes.name(a, "pid", None), {"pid": None, "began": {}})

    def test_only_the_one_it_names_is_there_and_gets_a_signal(self):
        ours, theirs = program(self), program(self)
        named = processes.name({}, "agent_pgid", ours.pid)
        namesake = {"agent_pgid": theirs.pid, "began": {str(theirs.pid): BEFORE}}
        self.assertEqual([processes.there(a, "agent_pgid") for a in (named, namesake)], [True, False])
        self.assertEqual([processes.end(a, "agent_pgid", group=True) for a in (named, namesake)], [True, False])
        self.assertEqual(ours.wait(timeout=20), -signal.SIGKILL)
        self.assertIsNone(theirs.poll())
        self.assertFalse(processes.there(named, "agent_pgid") or processes.end(named, "agent_pgid"))

    def test_the_whole_group_of_an_agent_ends(self):
        p = subprocess.Popen(["/bin/sh", "-c", "sleep 120 & echo $!; wait"], stdout=subprocess.PIPE, text=True, start_new_session=True)
        self.addCleanup(p.stdout.close)
        child = int(p.stdout.readline())
        self.assertTrue(processes.end(processes.name({}, "agent_pgid", p.pid), "agent_pgid", group=True))
        p.wait(timeout=20)
        soon(self, lambda: processes.began(child) == "")

    def test_while_the_system_does_not_say_it_counts_as_there_and_is_left_alone(self):
        p = program(self)
        a = processes.name({}, "pid", p.pid)
        with mock.patch.object(processes, "began", return_value=None):
            self.assertEqual((processes.there(a, "pid"), processes.end(a, "pid")), (True, False))
        self.assertIsNone(p.poll())

    def test_one_that_ends_right_before_the_signal_got_none(self):
        a = processes.name({}, "agent_pgid", program(self).pid)
        with mock.patch.object(os, "killpg", side_effect=ProcessLookupError) as sent:
            self.assertFalse(processes.end(a, "agent_pgid", group=True))
        sent.assert_called_once()

    def test_one_that_an_older_kernel_wrote_down_in_the_words_of_ps(self):
        for key, word, group in (("pid", "born", False), ("agent_pgid", "agent_born", True)):
            with self.subTest(key):
                p = program(self)
                ours, namesake = {key: p.pid, word: in_words(p.pid)}, {key: p.pid, word: BEFORE_IN_WORDS}
                self.assertEqual([processes.there(a, key) for a in (ours, namesake, {**ours, key: 2 ** 22 + 12345})], [True, False, False])
                self.assertFalse(processes.end(namesake, key, group=group))
                with mock.patch.object(subprocess, "run", side_effect=subprocess.TimeoutExpired("ps", 5)):
                    self.assertEqual((processes.there(ours, key), processes.end(ours, key, group=group)), (True, False))
                self.assertIsNone(p.poll())
                self.assertTrue(processes.end(ours, key, group=group))
                self.assertEqual(p.wait(timeout=20), -signal.SIGKILL)

    def test_a_number_that_an_older_kernel_wrote_stands_for_itself(self):
        for table in ({}, {"began": None}, {"began": {"1": BEFORE}}):  # the last one: it went on with a Run of this Kernel
            with self.subTest(table):
                p = program(self)
                a = {"pid": p.pid, **table}
                self.assertEqual((processes.there(a, "pid"), processes.end(a, "pid")), (True, True))
                self.assertEqual(p.wait(timeout=20), -signal.SIGKILL)

    def test_of_a_run_that_a_dispatcher_made_whose_number_this_process_has_now(self):
        namesake = {"supervisor_pid": os.getpid(), "began": {str(os.getpid()): BEFORE}}
        self.assertFalse(runs.driven(namesake) or runs.driven_here(namesake))
        self.assertTrue(runs.driven_here(processes.name({}, "supervisor_pid", os.getpid())))


class AtWork(Case):
    def test_the_record_names_who_works_now_and_nobody_else(self):
        self.home.setup({1: impl_writes({"sia/one.py": "X = 1\n"}, sleep=2)}, parallel=2)
        self.approve(1)
        proc = self.home.background("serve")
        self.addCleanup(proc.kill)
        self.home.wait_for(lambda: len(self.home.events("call_started")) == 2 and self.run_()["agent_pgid"])
        a = self.run_()
        self.assertEqual(sorted(a["began"]), sorted(str(a[key]) for key in ("supervisor_pid", "agent_pgid")))
        self.assertEqual(self.home.sia("stop").returncode, 0)
        proc.communicate(timeout=60)
        self.assertNotIn("began", self.run_(), "nobody works on it now")


class EndsWhileSomebodyLooks(unittest.TestCase):
    def test_how_a_run_ended_is_not_overwritten_by_what_was_read_a_moment_before(self):
        """The dispatcher reads a Run that is at work. The Run's own process writes how it ended and is gone. Only then does the
        dispatcher ask the system whether that process is there."""
        for ending in (runs.Finished.succeeded("It is in."), runs.Finished.failed("Its checks failed."), runs.Paused.for_plan("fake", 2e9, "The plan is used up.")):
            with self.subTest(ending.status), tempfile.TemporaryDirectory() as d:
                dispatcher, its_own = (supervisor.Kernel(Path(d)) for _ in range(2))
                a = its_own.runs.create("a change")
                its_own.runs.save(a)
                written = []

                def asked(record: dict, key: str) -> bool:
                    if not written:
                        its_own.runs.end_segment(a, ending)
                        written.append(dispatcher.runs.get(a["id"]))
                    return False

                with mock.patch.object(processes, "there", asked):
                    dispatcher.runs.recover()
                self.assertEqual(written, [dispatcher.runs.get(a["id"])])
                self.assertEqual(written[0]["reason"], ending.reason)

    def test_a_run_that_another_process_takes_up_just_then_is_no_crash(self):
        """The dispatcher reads a Run that waits. The process before is gone. Before the dispatcher goes on, the one that it started for
        this Run has begun to work on it."""
        for later in ("at work", "over"):
            with self.subTest(later), tempfile.TemporaryDirectory() as d:
                dispatcher, its_own = (supervisor.Kernel(Path(d)) for _ in range(2))
                a = its_own.runs.create("a change")
                processes.name(a, "supervisor_pid", 2 ** 22 + 1)  # no system gives a number this high
                its_own.runs.end_segment(a, runs.Paused.for_plan("fake", 2e9, "The plan is used up."))
                there, ended = processes.there, []

                def asked(record: dict, key: str) -> bool:
                    found = there(record, key)
                    if runs.is_stopped(its_own.runs.get(a["id"])):
                        its_own.runs.resumed(a)
                    elif later == "over" and not ended:
                        its_own.runs.end_segment(a, runs.Finished.succeeded("It is in."))
                        processes.name(a, "supervisor_pid", 2 ** 22 + 2)  # and this one is gone too
                        its_own.runs.save(a)
                        ended.append(a["id"])
                    return found

                with mock.patch.object(processes, "there", asked), mock.patch.object(dispatcher, "kill_run", ended.append):
                    dispatcher.runs.recover()
                now = dispatcher.runs.get(a["id"])
                self.assertEqual((now["status"], ended), ("running", []) if later == "at work" else ("succeeded", [a["id"]]))


class AfterARestart(Case):
    def test_programs_with_the_numbers_of_a_run_live_on_and_the_run_goes_on(self):
        for command in ("serve", "stop"):
            with self.subTest(command):
                self.setUp()
                self.interrupted("crash")
                a = self.run_()
                self.assertTrue(a["began"][str(a["supervisor_pid"])] and a["began"][str(a["agent_pgid"])], "SIA wrote down when each began")
                driver, agent = program(self), program(self)
                self.record(supervisor_pid=driver.pid, agent_pgid=agent.pid, began={str(p.pid): BEFORE for p in (driver, agent)})
                r = self.home.sia(*(("serve", "--until-idle") if command == "serve" else ("stop",)), timeout=300)
                self.assertNotIn("Traceback", r.stdout + r.stderr)
                a = self.run_()
                self.assertEqual((a["status"], [x["cause"] for x in a.get("self_resumed", [])]),
                                 ("succeeded", ["crash"]) if command == "serve" else ("stopped", []), a["reason"])
                self.assertEqual((driver.poll(), agent.poll()), (None, None), "a program of the person's was ended")

    def test_a_run_of_research_notes_that_was_cut_off_while_its_version_was_put_in_use(self):
        self.interrupted("crash")
        self.record(phase="check", inert=True)  # it has no self-change check, so nothing is written down of one
        r = self.home.sia("status")
        self.assertEqual((r.returncode, r.stderr, self.run_()["status"]), (0, "", "stopped"))


if __name__ == "__main__":
    unittest.main()
