"""Which process a number in SIA's records stands for (kernel/processes.py).

The system gives a number out again once its process is over. What is at stake is a program of the person's that has one by now.

One command: python3 -m unittest tests.test_processes -v
"""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from kernel import agents, desks, parallel, processes, resuming, runs, seats, supervisor, workflow_host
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


GONE = 2 ** 22 + 1  # no system gives a process a number this high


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
        """The dispatcher reads a Run whose process is gone. Before it goes on, another look has put the Run down for a crash, and a new
        process has begun to work on it. That one may be of an older Kernel, which knows nothing of the lock."""
        for later in ("at work", "over"):
            with self.subTest(later), tempfile.TemporaryDirectory() as d:
                dispatcher, its_own = (supervisor.Kernel(Path(d)) for _ in range(2))
                a = its_own.runs.create("a change")
                processes.name(a, "supervisor_pid", GONE)
                its_own.runs.save(a)
                there, ended = processes.there, []

                def asked(record: dict, key: str) -> bool:
                    found = there(record, key)
                    if record["supervisor_pid"] == GONE:
                        its_own.runs.resumed(a)
                    elif later == "over" and not ended:
                        its_own.runs.end_segment(a, runs.Finished.succeeded("It is in."))
                        processes.name(a, "supervisor_pid", GONE + 1)  # and this one is gone too
                        its_own.runs.save(a)
                        ended.append(a["id"])
                    return found

                with mock.patch.object(processes, "there", asked), mock.patch.object(dispatcher, "kill_run", ended.append):
                    dispatcher.runs.recover()
                now = dispatcher.runs.get(a["id"])
                self.assertEqual((now["status"], ended), ("running", []) if later == "at work" else ("succeeded", [a["id"]]))

    def made(self, d: str) -> tuple:
        """A new Run whose dispatcher is gone, as the next dispatcher and the process that was started for the Run see it."""
        looks, its_own = (supervisor.Kernel(Path(d)) for _ in range(2))
        (Path(d) / "kernel").mkdir(exist_ok=True)
        (Path(d) / "kernel/config.json").write_text(json.dumps({"agent": {"adapter": "fake"}, "limits": {"per_attempt_usd": 5, "per_attempt_minutes": 60}}))
        a = its_own.runs.create("a change")
        a["starter_pid"] = GONE
        processes.name(a, "supervisor_pid", GONE)
        its_own.runs.save(a)
        return looks, its_own, a["id"]

    def test_a_new_run_has_its_own_process_before_anything_is_started(self):
        """The dispatcher is killed while the process that it started for a new Run begins."""
        with tempfile.TemporaryDirectory() as d:
            looks, its_own, run = self.made(d)
            seen = []

            def works(k, a, cfg, team) -> tuple[int, str]:
                looks.runs.recover()
                seen.append(looks.runs.get(run))
                self.assertIsNone(looks.runs.take_up(run, "start"), "one process for each Run")
                return runs.EXIT_OK, ""

            with mock.patch.object(parallel.landing, "drive", works), mock.patch.object(parallel.order_queue, "settle_item"), \
                    mock.patch.object(parallel.os, "setpriority"), mock.patch.object(looks, "kill_run", seen.append):
                parallel.worker_main(d, run, "start")
            self.assertEqual([(a["status"], a["supervisor_pid"]) for a in seen], [("running", os.getpid())])

    def test_a_run_that_is_just_put_down_for_a_crash_is_not_begun(self):
        """What is left of it is ended meanwhile. That would hit the programs of a process that takes the Run up."""
        with tempfile.TemporaryDirectory() as d:
            looks, its_own, run = self.made(d)
            took = []
            begins = threading.Thread(target=lambda: took.append(its_own.runs.take_up(run, "start")))

            def ends(a: dict) -> None:
                begins.start()
                begins.join(0.5)
                self.assertEqual(took, [], "it waits")

            with mock.patch.object(looks, "kill_run", ends):
                looks.runs.recover()
            begins.join(10)
            self.assertEqual((took, looks.runs.get(run)["status"]), ([None], "stopped"))
            self.assertEqual(its_own.runs.take_up(run, "resume")["supervisor_pid"], os.getpid())
            for late in ("start", "resume"):
                self.assertIsNone(looks.runs.take_up(run, late), "another process has the Run by now")

    def test_who_says_who_has_a_run_waits_for_who_says_it_just_now(self):
        """Each of them reads the record and writes it whole. Two at once would lose what one of them says."""
        team = agents.from_config({"slots": [{"implementer": "fake", "reviewer": "fake", "agency": "front"}] * 2})
        paused = runs.Paused.for_plan("fake", 2e9, "The plan is used up.")

        def takes_its_seat(k, run: str) -> None:
            with mock.patch.dict(os.environ, {seats.TOKEN: "t"}):
                seats.claim(k, run)

        for waits, does in ((False, takes_its_seat), (False, lambda k, run: k.runs.take_up(run, "start")), (False, parallel._never_taken_over),
                            (True, lambda k, run: seats.room(k, mock.Mock(parallel_attempts=2), team, set(), set()).sit(run, 0)),
                            (True, lambda k, run: resuming.Resumer(k).note(run, resuming.Verdict("now", "crash", "")))):
            with self.subTest(does), tempfile.TemporaryDirectory() as d:
                other, k, run = self.made(d)
                if waits:
                    k.runs.end_segment(k.runs.get(run), paused)
                at_once = threading.Thread(target=does, args=(k, run))
                with other.runs.in_one_hand():
                    before = other.runs.get(run)
                    at_once.start()
                    at_once.join(0.3)
                    self.assertTrue(at_once.is_alive(), "it waits")
                    other.runs.save({**before, "spent_usd": "1.5", "seat_holder": {"token": "t", "at": time.time()}})
                at_once.join(10)
                after = other.runs.get(run)
                self.assertEqual((at_once.is_alive(), after["spent_usd"], after == before), (False, "1.5", False))

    def test_what_a_person_stopped_is_no_crash_for_who_looks_at_that_moment(self):
        """The Run's process does not answer to `sia stop`, so what it runs is ended, and it too. Just then another look finds it gone."""
        with tempfile.TemporaryDirectory() as d:
            looks, its_own, run = self.made(d)
            looking = threading.Thread(target=looks.runs.recover)

            def ends(a: dict) -> None:
                looking.start()
                looking.join(0.5)

            with mock.patch.object(supervisor, "STOP_ACK_SECONDS", 0), mock.patch.object(its_own, "kill_run", ends), \
                    mock.patch.object(looks, "kill_run"):
                self.assertFalse(its_own.see_stopped([its_own.runs.get(run)], runs.is_running))
                looking.join(10)
            self.assertEqual(looks.runs.get(run)["reason"], runs.NO_ANSWER_REASON)
            self.assertEqual((Path(d) / "kernel/records/events.jsonl").read_text().count('"attempt_paused"'), 1)

    def test_what_a_run_wrote_last_stays_when_it_is_ended_for_giving_no_answer(self):
        """It is over in the very moment in which the wait for it is. Only when something was left to do was it stopped."""
        for phase, reason in (("done", "It is in."), ("check", runs.NO_ANSWER_REASON)):
            with self.subTest(phase), tempfile.TemporaryDirectory() as d:
                looks, its_own, run = self.made(d)
                its_own.runs.take_up(run, "start")

                def ends(*_) -> bool:
                    its_own.runs.end_segment({**its_own.runs.get(run), "phase": phase}, runs.Finished.succeeded("It is in."))
                    return True

                with mock.patch.object(supervisor, "STOP_ACK_SECONDS", 0), mock.patch.object(processes, "end", ends), \
                        mock.patch.object(looks, "kill_run"):
                    looks.see_stopped([looks.runs.get(run)], runs.is_running)
                self.assertEqual(looks.runs.get(run)["reason"], reason)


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

    def at_work(self, **more) -> tuple[str, subprocess.Popen]:
        """A Run and the process that drives it. The dispatcher that started it is gone."""
        k, p = self.kernel(), program(self)
        a = {**k.runs.create("an Order"), **more}
        del a["starter_pid"]
        processes.name(a, "supervisor_pid", p.pid)
        k.runs.save(a)
        return a["id"], p

    def test_the_next_dispatcher_knows_each_run_at_work_and_ends_after_them(self):
        """Review has passed one of them, so its record says "succeeded" while its change goes in. The others' processes took them up
        after the dispatcher had looked, one before a round and one before the stop."""
        self.home.setup({}, parallel=3)
        k = self.kernel()
        lands = self.at_work(status="succeeded", phase="verify")
        pool = parallel.Pool.open(k, k.config.startable(k)[0], desks.sia(k), workflow_host.decision_maker(k), [], resident=True)
        self.assertEqual([*pool.adopted], [lands[0]])
        late, its_own = self.at_work(), self.at_work()
        pool.workers[its_own[0]] = its_own[1]
        k.runs.save(k.runs.create("an Order that this dispatcher has just taken"))
        pool.tick()
        self.assertEqual([*pool.adopted], [lands[0], late[0]])
        self.assertEqual(pool.touched, [*pool.adopted], "its last words name them too")
        for _, p in (lands, late, its_own):
            p.kill()
            p.wait()
        last = self.at_work()
        k.stop_switch.write_text(supervisor.SERVICE_STOP)
        self.assertTrue(pool.tick())
        self.assertTrue(k.stop_switch.exists(), "it has to see the stop")
        last[1].kill()
        last[1].wait()
        self.assertTrue(any(not pool.tick() for _ in range(20)))
        self.assertFalse(k.stop_switch.exists())

    def test_a_stop_that_outlived_its_dispatcher_holds_for_a_change_that_is_going_in(self):
        """What the system's stop did not reach in time, the next dispatcher ends first, and then it goes on with it. A person's stop
        stands until it has reached everything."""
        for word, then in ((supervisor.SERVICE_STOP, ("stopped", "service", False)), ("all", ("succeeded", None, True))):
            with self.subTest(word):
                self.setUp()
                self.home.setup({}, parallel=2)
                k = self.kernel()
                run, p = self.at_work(status="succeeded", phase="verify")
                k.stop_switch.write_text(word)
                with mock.patch.object(supervisor, "STOP_ACK_SECONDS", 0.5):
                    parallel._forget_old_stop(k)
                a = k.runs.get(run)
                self.assertEqual((a["status"], a.get("stop_kind"), k.stop_switch.exists()), then)
                if word == supervisor.SERVICE_STOP:
                    self.assertEqual(p.wait(timeout=20), -signal.SIGKILL)


if __name__ == "__main__":
    unittest.main()
