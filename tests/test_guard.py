"""The guard (ADR-0023 point 6; guard/).

The first half is the judgment logic (pure functions), the second half the thin shell that really reads files and acts
on processes: with a fake home and fake Kernel copies, never touching the live system.
Rerun with one command: python3 -m unittest tests.test_guard -v
"""

from __future__ import annotations

import ast
import fcntl
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unicodedata
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from guard import logic

REPO = Path(__file__).resolve().parent.parent
GUARD = REPO / "guard"
NOW = 1_800_000_000.0


def obs(current="k2", **over) -> dict:
    base = {"current": current, "stored": ["k1", "k2", "k3"], "dispatcher_alive": True, "reexec_pending_age": None,
            "heartbeat_age": None, "runs": []}
    return {**base, **over}


def run(number: int, kernel: str, status: str, phase: str = "done") -> dict:
    return {"number": number, "kernel": kernel, "status": status, "phase": phase}


def good(kernel: str = "k1") -> dict:
    """The guard already takes kernel as "the last good one" (it passed its trial period)."""
    return {**logic.new_state(), "seen": kernel, "good": kernel}


def on_probation(since: float = NOW, after: int = 10) -> dict:
    state, _ = logic.tick(good("k1"), obs("k2", runs=[run(after, "k1", "succeeded")]), since)
    return state


def kinds(actions: list[dict]) -> list[str]:
    return [a["do"] for a in actions]


class Probation(unittest.TestCase):
    def test_first_look_does_not_take_the_running_kernel_for_good_it_has_to_earn_it(self):
        # No record (first run, or the state file lost or broken): do not quietly take it as good. Alert once and put it
        # on trial; a failure meanwhile only alerts.
        state, actions = logic.tick(logic.new_state(), obs("k1"), NOW)
        self.assertEqual(state["good"], None)
        self.assertEqual((state["probation"]["kernel"], state["probation"]["fallback"]), ("k1", None))
        self.assertEqual(kinds(actions), ["alert"])
        self.assertIn("no \"last good\" Kernel on record", actions[0]["text"])
        state, actions = logic.tick(state, obs("k1", heartbeat_age=99999), NOW + 1)
        self.assertEqual(actions, [])                          # a stale heartbeat counts only when two checks in a row see it
        state, actions = logic.tick(state, obs("k1", heartbeat_age=99999), NOW + 2)
        self.assertEqual(kinds(actions), ["alert"])            # nothing to go back to: alert only
        self.assertIn("nothing to go back to", actions[0]["text"])
        state, _ = logic.tick(logic.tick(logic.new_state(), obs("k1"), NOW)[0],
                              obs("k1", runs=[run(n, "k1", "succeeded") for n in range(1, 6)]), NOW + 60)
        self.assertEqual((state["good"], state["probation"]), ("k1", None))

    def test_nothing_in_use_means_nothing_to_do(self):
        state, actions = logic.tick(logic.new_state(), obs(None), NOW)
        self.assertEqual((state, actions), ({**logic.new_state(), "last_tick": NOW}, []))

    def test_a_switch_starts_probation_with_the_last_good_one_as_fallback(self):
        state = on_probation()
        self.assertEqual(state["good"], "k1")
        self.assertEqual(state["probation"], {"kernel": "k2", "fallback": "k1", "since": NOW, "after": 10, "stale_ticks": 0})

    def test_a_healthy_kernel_stays_on_probation_until_it_has_earned_it(self):
        state = on_probation()
        state, actions = logic.tick(state, obs(runs=[run(11, "k2", "succeeded")] * 4), NOW + 60)
        self.assertEqual((state["good"], actions), ("k1", []))
        state, actions = logic.tick(state, obs(runs=[run(n, "k2", "succeeded") for n in range(11, 16)]), NOW + 120)
        self.assertEqual((state["good"], state["probation"]), ("k2", None))
        self.assertEqual(kinds(actions), ["log"])

    def test_the_runs_that_it_started_before_the_guard_looked_count(self):
        # A switch starts new Runs within seconds, and the guard looks once a minute. When none came after that, the trial never ended, and the
        # next Kernel change waited for its end.
        state, _ = logic.tick(good("k1"), obs("k1", runs=[run(10, "k1", "succeeded"), run(11, "k1", "running", "work")]), NOW)
        since = [run(11, "k1", "succeeded"), run(12, "k1", "succeeded"), run(13, "k2", "running", "work"), run(14, "k2", "succeeded")]
        state, actions = logic.tick(state, obs("k2", runs=since), NOW + 60, {**logic.DEFAULTS, "pass_runs": 2})
        self.assertEqual((state["good"], state["probation"]["after"], kinds(actions)), ("k1", 11, ["log"]))
        since[2] = run(13, "k2", "succeeded")
        state, actions = logic.tick(state, obs("k2", runs=since), NOW + 120, {**logic.DEFAULTS, "pass_runs": 2})
        self.assertEqual((state["good"], state["probation"], kinds(actions)), ("k2", None, ["log"]))

    def test_so_do_those_it_started_while_the_guard_was_stopped(self):
        begun = [run(10, "k1", "succeeded")]
        state, _ = logic.tick(good("k1"), obs("k1", runs=begun, stopped=True), NOW)
        begun += [run(n, "k2", "succeeded") for n in range(11, 16)]
        state, _ = logic.tick(state, obs("k2", runs=begun, stopped=True), NOW + 60)
        self.assertEqual((state["good"], state["probation"]), ("k1", None))
        state, _ = logic.tick(state, obs("k2", runs=begun), NOW + 120)
        self.assertEqual((state["good"], state["probation"]), ("k2", None))

    def test_no_kernel_passes_before_its_dispatcher_is_up(self):
        five = [run(n, "k2", "succeeded") for n in range(11, 16)]
        state, _ = logic.tick(good("k1"), obs("k1", runs=[run(10, "k1", "succeeded")]), NOW)
        state, _ = logic.tick(state, obs("k2", runs=five, dispatcher_alive=False, reexec_pending_age=50), NOW + 60)
        self.assertEqual((state["good"], state["probation"]["kernel"]), ("k1", "k2"))
        state, _ = logic.tick(state, obs("k2", runs=five), NOW + 120)
        self.assertEqual((state["good"], state["probation"]), ("k2", None))

    def test_what_it_started_before_an_earlier_look_does_not_count_again(self):
        # It was in use once, went back, and is switched in again.
        old = [run(n, "k2", "succeeded") for n in range(1, 9)] + [run(9, "k1", "succeeded")]
        state, _ = logic.tick(logic.tick(good("k1"), obs("k1", runs=old), NOW)[0], obs("k2", runs=old), NOW + 60)
        self.assertEqual((state["good"], state["probation"]["after"]), ("k1", 9))

    def test_time_alone_is_not_enough_one_run_must_have_succeeded(self):
        state = on_probation()
        day = logic.DEFAULTS["pass_seconds"]
        state, _ = logic.tick(state, obs(), NOW + day + 1)
        self.assertEqual(state["good"], "k1")
        state, _ = logic.tick(state, obs(runs=[run(11, "k2", "succeeded")]), NOW + day + 2)
        self.assertEqual(state["good"], "k2")

    def test_a_run_that_only_finished_a_segment_does_not_count(self):
        state = on_probation()
        state, _ = logic.tick(state, obs(runs=[run(n, "k2", "succeeded", "verify") for n in range(11, 20)]), NOW + 5)
        self.assertEqual(state["good"], "k1")

    def test_going_back_by_hand_ends_probation_quietly(self):
        state, actions = logic.tick(on_probation(), obs("k1"), NOW + 5)
        self.assertEqual((state["good"], state["probation"], kinds(actions)), ("k1", None, ["log"]))

    def test_a_second_switch_during_probation_still_falls_back_to_the_last_good_one(self):
        state, _ = logic.tick(on_probation(), obs("k3"), NOW + 5)
        self.assertEqual((state["probation"]["kernel"], state["probation"]["fallback"]), ("k3", "k1"))


class Trouble(unittest.TestCase):
    def assertRolledBack(self, state: dict, actions: list[dict], why: str) -> None:
        self.assertEqual(kinds(actions), ["rollback", "restart_dispatcher", "alert"])
        self.assertEqual((actions[0]["from"], actions[0]["to"]), ("k2", "k1"))
        self.assertEqual(actions[1]["kernel"], "k1")
        self.assertIn(why, actions[2]["text"])
        self.assertEqual((state["good"], state["probation"], state["seen"]), ("k1", None, "k1"))
        self.assertEqual(state["tripped"]["kernel"], "k2")

    def test_new_kernel_never_came_up_after_the_dispatcher_switched_to_it(self):
        grace = logic.DEFAULTS["grace_seconds"]
        state = on_probation()
        waiting = obs(dispatcher_alive=False, reexec_pending_age=grace - 1)
        same, actions = logic.tick(state, waiting, NOW + 1)
        self.assertEqual((same["probation"], actions), (state["probation"], []))
        state, actions = logic.tick(state, {**waiting, "reexec_pending_age": grace}, NOW + 2)
        self.assertRolledBack(state, actions, "has not come up")

    def test_a_dispatcher_that_is_simply_not_running_is_not_rolled_back_but_someone_is_told(self):
        # No dispatcher, no trace of "switched and did not come up", and no heartbeat file: the guard cannot tell whether
        # the new Kernel is good. Not the Kernel's fault, so no rollback; but a person is told once, rather than quietly
        # doing nothing for good.
        grace = logic.DEFAULTS["grace_seconds"]
        state, actions = logic.tick(on_probation(), obs(dispatcher_alive=False), NOW + grace - 1)
        self.assertEqual(actions, [])
        state, actions = logic.tick(state, obs(dispatcher_alive=False), NOW + grace)
        self.assertEqual(kinds(actions), ["alert"])
        self.assertIn("cannot tell", actions[0]["text"])
        self.assertEqual(state["probation"]["kernel"], "k2")
        state, actions = logic.tick(state, obs(dispatcher_alive=False), NOW + grace + 60)
        self.assertEqual(actions, [])

    def test_stale_heartbeat_means_dead_or_hung(self):
        stale = logic.DEFAULTS["heartbeat_stale_seconds"]
        for alive in (True, False):
            with self.subTest(alive=alive):
                state, actions = logic.tick(on_probation(), obs(dispatcher_alive=alive, heartbeat_age=stale - 1), NOW + 1)
                self.assertEqual(actions, [])
                state, actions = logic.tick(state, obs(dispatcher_alive=alive, heartbeat_age=stale), NOW + 2)
                self.assertEqual(actions, [])                  # the first stale reading: note it, do nothing
                state, actions = logic.tick(state, obs(dispatcher_alive=alive, heartbeat_age=stale + 60), NOW + 62)
                self.assertRolledBack(state, actions, "heartbeat")

    def test_one_stale_reading_followed_by_a_fresh_one_is_forgotten(self):
        state, _ = logic.tick(on_probation(), obs(heartbeat_age=99999), NOW + 1)
        state, _ = logic.tick(state, obs(heartbeat_age=5), NOW + 61)
        state, actions = logic.tick(state, obs(heartbeat_age=99999), NOW + 121)
        self.assertEqual(actions, [])

    def test_after_the_machine_slept_this_look_is_skipped(self):
        # The guard's own last check was long ago (lid closed, restart): the heartbeat is old and "no report after the
        # switch" is long, of course. This check does not count.
        gap = logic.DEFAULTS["max_tick_gap_seconds"]
        state, _ = logic.tick(on_probation(), obs(heartbeat_age=99999), NOW + 1)       # one stale reading before the sleep
        state, actions = logic.tick(state, obs(heartbeat_age=99999, dispatcher_alive=False, reexec_pending_age=99999),
                                    NOW + 1 + gap + 1)
        self.assertEqual(actions, [])
        self.assertEqual(state["probation"]["kernel"], "k2")
        state, actions = logic.tick(state, obs(heartbeat_age=99999), NOW + gap + 62)   # counting starts over after waking: this is the first
        self.assertEqual(actions, [])
        state, actions = logic.tick(state, obs(heartbeat_age=99999), NOW + gap + 122)
        self.assertRolledBack(state, actions, "heartbeat")

    def test_no_kernel_is_taken_for_good_on_a_look_that_could_not_judge_it(self):
        # Eighth review round: the check right after a sleep judged no "failure" yet could still pass the trial period:
        # a Kernel with a dead dispatcher and a heartbeat still for a day was recorded as good.
        day = logic.DEFAULTS["pass_seconds"]
        one = [run(11, "k2", "succeeded")]
        dead = obs(runs=one, dispatcher_alive=False, heartbeat_age=90000)
        state, actions = logic.tick(on_probation(), dead, NOW + day + 10)            # the last check was a day ago: slept
        self.assertEqual((state["good"], state["probation"]["kernel"]), ("k1", "k2"))
        five = [run(n, "k2", "succeeded") for n in range(11, 16)]
        state, _ = logic.tick(on_probation(), obs(runs=five, heartbeat_age=90000), NOW + 60)  # no sleep, but the heartbeat is old
        self.assertEqual((state["good"], state["probation"]["kernel"]), ("k1", "k2"))
        state, _ = logic.tick(on_probation(), obs(runs=five, heartbeat_age=5), NOW + 60)       # a fresh heartbeat: passes as usual
        self.assertEqual(state["good"], "k2")
        state, _ = logic.tick(on_probation(), obs(runs=five), NOW + day + 10)                  # slept: not recorded this time
        self.assertEqual(state["good"], "k1")

    def test_a_state_that_is_not_shaped_like_one_is_recognised(self):
        self.assertTrue(logic.well_formed(logic.new_state()))
        self.assertTrue(logic.well_formed(on_probation()))
        self.assertTrue(logic.well_formed({}))
        for bad in ({"good": "k0", "seen": "k1", "probation": ["x"]}, {"good": 3}, {"probation": {"kernel": "k1"}},
                    {"probation": {"kernel": "k1", "fallback": None, "since": "x", "after": 0}}, {"last_tick": "yesterday"}, {"last_number": 10.0},
                    {"tripped": "k1"}, {"seen": ["k1"]}, {"probation": {"kernel": "k", "fallback": 1, "since": 1, "after": 0}},
                    {"probation": {"kernel": "k", "fallback": None, "since": 1, "after": True}}):
            self.assertFalse(logic.well_formed(bad), bad)

    def test_after_an_emergency_stop_nothing_is_rolled_back_or_restarted(self):
        # A person stopped everything with the guard's hard stop: the guard must not start dispatch again because "the heartbeat stopped".
        stopped = obs(heartbeat_age=99999, dispatcher_alive=False, reexec_pending_age=99999, stopped=True)
        state = on_probation()
        for i in range(1, 5):
            state, actions = logic.tick(state, stopped, NOW + 60 * i)
            self.assertEqual(actions, [])
        self.assertEqual(state["probation"]["kernel"], "k2")
        # Dispatch runs again: the guard does not lift the mark itself (only a person's command does); it says once "I watch nothing now"
        alive = {**stopped, "dispatcher_alive": True, "heartbeat_age": 1}
        state, actions = logic.tick(state, {**alive, "began_after_stop": False}, NOW + 270)
        self.assertEqual(actions, [], "the one that was stopped is still on its way out")
        alive["began_after_stop"] = True
        state, actions = logic.tick(state, alive, NOW + 300)
        self.assertEqual(kinds(actions), ["alert"])
        self.assertIn("resume", actions[0]["text"])
        state, actions = logic.tick(state, alive, NOW + 360)
        self.assertEqual(actions, [])
        # A person lifted the mark: watch as usual; stale readings gathered before do not count
        state, actions = logic.tick(state, {**alive, "stopped": False, "heartbeat_age": 99999}, NOW + 420)
        self.assertEqual(actions, [])

    def test_first_runs_all_failing_trips_it(self):
        state = on_probation()
        two = [run(11, "k2", "failed"), run(12, "k2", "failed"), run(13, "k2", "running", "work")]
        state, actions = logic.tick(state, obs(runs=two), NOW + 1)
        self.assertEqual(actions, [])
        # Whether a Run succeeds is up to the instance (failing on purpose three times is enough): alert only, no
        # rollback. Otherwise an agent could use it to throw out any new Kernel, a fix a person just swapped in included.
        failed = obs(runs=[*two[:2], run(13, "k2", "failed")])
        state, actions = logic.tick(state, failed, NOW + 2)
        self.assertEqual(kinds(actions), ["alert"])
        self.assertIn("first 3 Runs", actions[0]["text"])
        self.assertIn("did not roll it back", actions[0]["text"])
        self.assertEqual((state["good"], state["probation"]["kernel"], state["tripped"]), ("k1", "k2", None))
        state, actions = logic.tick(state, failed, NOW + 3)
        self.assertEqual(actions, [])                                    # said once only
        worse = obs(runs=[*failed["runs"], run(14, "k2", "failed")], heartbeat_age=99999)
        state, actions = logic.tick(state, worse, NOW + 4)
        state, actions = logic.tick(state, worse, NOW + 5)
        self.assertRolledBack(state, actions, "heartbeat")               # an infrastructure failure still rolls back

    def test_one_success_among_the_failures_is_enough_to_stay(self):
        runs = [run(11, "k2", "failed"), run(12, "k2", "succeeded"), run(13, "k2", "failed"), run(14, "k2", "failed")]
        state, actions = logic.tick(on_probation(), obs(runs=runs), NOW + 1)
        self.assertEqual(actions, [])

    def test_runs_of_other_kernels_and_older_runs_do_not_count(self):
        runs = [run(8, "k2", "failed"), run(9, "k2", "failed"), run(10, "k2", "failed"),  # before the trial period
                run(11, "k1", "failed"), run(12, "k1", "failed"), run(13, "k1", "failed"),  # the old Kernel's Runs
                run(14, "k2", "stopped"), run(15, "k2", "abandoned"), run(16, "k2", "limit_reached")]
        state, actions = logic.tick(on_probation(), obs(runs=runs), NOW + 1)
        self.assertEqual(actions, [])

    def test_without_a_stored_fallback_it_only_alerts_once(self):
        state = on_probation()
        bad = obs(stored=["k2"], heartbeat_age=99999)
        state, actions = logic.tick(state, bad, NOW + 1)
        state, actions = logic.tick(state, bad, NOW + 2)
        self.assertEqual(kinds(actions), ["alert"])
        self.assertIn("nothing to go back to", actions[0]["text"])
        state, actions = logic.tick(state, bad, NOW + 3)
        self.assertEqual(actions, [])

    def test_a_good_kernel_is_not_watched_after_probation(self):
        state, actions = logic.tick(good("k1"), obs("k1", heartbeat_age=99999, dispatcher_alive=False), NOW + 1)
        self.assertEqual(actions, [])

    def test_switching_to_the_tripped_kernel_again_is_a_new_probation(self):
        state = on_probation()
        state, _ = logic.tick(state, obs(heartbeat_age=99999), NOW + 1)
        state, _ = logic.tick(state, obs(heartbeat_age=99999), NOW + 2)
        self.assertEqual(state["tripped"]["kernel"], "k2")
        state, _ = logic.tick(state, obs("k1"), NOW + 3)
        state, actions = logic.tick(state, obs("k2"), NOW + 4)
        self.assertEqual(state["probation"]["kernel"], "k2")
        self.assertEqual(actions[0]["do"], "log")


def iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, timezone(timedelta(hours=8))).isoformat(timespec="seconds")


class ReadingTheRecord(unittest.TestCase):
    def test_reexec_without_a_following_start_is_pending(self):
        events = [{"time": iso(NOW - 900), "event": "serve_started"},
                  {"time": iso(NOW - 600), "event": "dispatcher_reexec", "kernel": "k2"}]
        self.assertAlmostEqual(logic.reexec_pending_age(events, "k2", NOW), 600, delta=1)
        self.assertIsNone(logic.reexec_pending_age(events, "k3", NOW))
        events.append({"time": iso(NOW - 590), "event": "serve_started"})
        self.assertIsNone(logic.reexec_pending_age(events, "k2", NOW))

    def test_unreadable_times_are_treated_as_long_ago(self):
        events = [{"time": "not a time", "event": "dispatcher_reexec", "kernel": "k2"}]
        self.assertGreater(logic.reexec_pending_age(events, "k2", NOW), 10 ** 6)


class Targets(unittest.TestCase):
    PS = ["  101 /usr/bin/python3 /h/kernel/kernels/k1/bin/sia --home /h serve",
          "  102 /usr/bin/python3 -I -c boot /h/kernel/kernels/k1 /h a-0001 run",
          "  103 /usr/bin/python3 /x/bin/sia --home /other serve",
          "  104 /usr/bin/python3 /h/kernel/guard stop --home /h",
          "  105 /usr/bin/sandbox-exec -p (allow file-read* (subpath \"/h/work/a-0001\")) claude",
          "  106 vim /h2/notes",
          "  109 /usr/bin/python3 /backup/h/kernel/kernels/k1/bin/sia --home /backup/h serve"]

    def test_only_processes_of_this_home_and_never_the_guard_itself(self):
        rows = logic.parse_ps(self.PS)
        attempts = [{"id": "a-0001", "status": "running", "supervisor_pid": 102, "agent_pgid": 105},
                    {"id": "a-0002", "status": "running", "supervisor_pid": 106, "agent_pgid": 999},  # the process id is someone else's now
                    {"id": "a-0003", "status": "succeeded", "supervisor_pid": 103, "agent_pgid": None}]
        t = logic.stop_targets(attempts, rows, "/h", self_pid=104)
        self.assertEqual(t, {"pids": [101, 102], "pgids": [105], "unsure": []})

    def test_an_agent_group_whose_leader_has_exited_is_still_ended(self):
        # Fifth review round: the leader of an agent process group exited while the group still has processes; the whole group used to be skipped.
        rows = logic.parse_ps(self.PS + ["  201 node helper", "  202 node other", "  300 unrelated", "  301 child of 300"])
        rows[-4] = (201, "node /h/work/a-0001/impl/helper.js")  # one in the group holds this home
        groups = {201: 150, 202: 150, 300: 300, 301: 300, 105: 105}
        attempts = [{"id": "a-0001", "status": "running", "supervisor_pid": 102, "agent_pgid": 150},   # leader 150 is gone
                    {"id": "a-0002", "status": "running", "supervisor_pid": 106, "agent_pgid": 300},   # 300 is there, but not of this home
                    {"id": "a-0003", "status": "running", "supervisor_pid": 106, "agent_pgid": 999},   # no process in the group at all
                    {"id": "a-0004", "status": "succeeded", "supervisor_pid": 103, "agent_pgid": 150}]
        t = logic.stop_targets(attempts, rows, "/h", self_pid=104, pgid_of=groups)
        self.assertEqual(t, {"pids": [101, 102], "pgids": [150], "unsure": []})
        self.assertEqual(logic.parse_pgids(["  201   150", " 300 300", "junk"]), {201: 150, 300: 300})

    def test_nothing_is_spared_for_what_its_command_line_says_about_the_guard(self):
        # Eighth review round: prompts are on agents' command lines; a sentence there like "kernel/guard and tests" used to let the whole process group off.
        rows = logic.parse_ps([
            "  101 /usr/bin/python3 /h/kernel/kernels/k1/bin/sia --home /h serve look at kernel/guard and the tests",
            "  102 /usr/bin/python3 -I -c boot /h/kernel/kernels/k1 /h a-0001 run /guard ",
            "  104 /usr/bin/python3 /h/kernel/guard stop --home /h",
            "  105 /usr/bin/sandbox-exec -p (allow file-read* (subpath \"/h/work/a-0001\")) claude -p look at kernel/guard and tests",
            "  107 /usr/bin/python3 /h/kernel/guard tick --home /h",
            "  108 /usr/bin/python3 -m guard tick --home /h",
            "  109 /usr/bin/python3 /h/kernel/guard/__main__.py tick --home /h"])
        attempts = [{"id": "a-0001", "status": "running", "supervisor_pid": 102, "agent_pgid": 105},
                    # the recorded id happens to be another guard check's process: that is the guard itself, left alone
                    {"id": "a-0002", "status": "running", "supervisor_pid": 107, "agent_pgid": 108},
                    {"id": "a-0003", "status": "running", "supervisor_pid": 109, "agent_pgid": None}]
        t = logic.stop_targets(attempts, rows, "/h", self_pid=104)
        self.assertEqual((t["pids"], t["pgids"]), ([101, 102], [105]))
        self.assertEqual(logic.dispatcher_pids(rows, "/h", self_pid=104), [101])

    def test_a_leaderless_group_is_ended_only_if_one_of_its_members_is_ours(self):
        # The leader exited: the group is ended only if one process in it holds this home on its command line; with none it is left alone, but said.
        rows = logic.parse_ps(self.PS + ["  201 node /h/work/a-0001/impl/helper.js", "  202 node other",
                                         "  301 node somebody-else", "  302 node somebody-else"])
        groups = {201: 150, 202: 150, 301: 160, 302: 160}
        attempts = [{"id": "a-0001", "status": "running", "supervisor_pid": 102, "agent_pgid": 150},
                    {"id": "a-0002", "status": "running", "supervisor_pid": 106, "agent_pgid": 160}]
        t = logic.stop_targets(attempts, rows, "/h", self_pid=104, pgid_of=groups)
        self.assertEqual((t["pids"], t["pgids"], t["unsure"]), ([101, 102], [150], [160]))

    def test_an_agent_is_known_by_the_folder_it_works_in_too(self):
        # On a Mac sandbox-exec becomes the agent's program, so its rules with the work folder are on no command line.
        rows = logic.parse_ps(["  105 cursor -p", "  106 cursor -p", "  201 node helper", "  107 /usr/bin/python3 /h/kernel/guard tick --home /h", "  108 zsh"])
        attempts = [{"id": f"a-{n}", "status": "running", "agent_pgid": g} for n, g in enumerate((105, 106, 150, 107))]
        works_in = logic.parse_folders(["p105", "fcwd", "n/h/work/a-0001/impl", "p106", "n/h2/work/a-0001/impl", "p201", "n/h/work/a-0003/impl/sub",
                                        "p107", "n/h", "p108", "n/h/work", "junk", "n"])
        t = logic.stop_targets(attempts, rows, "/h", self_pid=1, pgid_of={105: 105, 106: 106, 201: 150, 107: 107, 108: 108}, works_in=works_in)
        self.assertEqual(t, {"pids": [], "pgids": [105, 150], "unsure": []}, "not another home's, not the guard's, and no terminal that is open there")

    def test_dispatchers_are_the_serve_processes_of_this_home(self):
        self.assertEqual(logic.dispatcher_pids(logic.parse_ps(self.PS), "/h", self_pid=104), [101])


class StandsAlone(unittest.TestCase):
    def test_guard_imports_nothing_but_the_standard_library(self):
        for f in sorted(GUARD.glob("*.py")):
            for node in ast.walk(ast.parse(f.read_text(encoding="utf-8"))):
                names = ([a.name for a in node.names] if isinstance(node, ast.Import)
                         else [node.module or ""] if isinstance(node, ast.ImportFrom) else [])
                for name in names:
                    top = name.split(".")[0]
                    self.assertTrue(top in sys.stdlib_module_names or top == "logic",
                                    f"{f.name} imports {name}: the guard must not depend on any Kernel's code")


# ====================================================================== the thin shell: a fake home

STUB = """#!/usr/bin/env python3
import sys, time, pathlib
home = pathlib.Path(sys.argv[sys.argv.index("--home") + 1])
with open(home / "started.log", "a") as f:
    f.write(pathlib.Path(__file__).resolve().parent.parent.name + " " + " ".join(sys.argv[1:]) + "\\n")
time.sleep(30)
"""


class FakeHome:
    def __init__(self) -> None:
        self.path = Path(os.path.realpath(tempfile.mkdtemp(prefix="sia-guard-")))
        self.kernel = self.path / "kernel"
        for kid in ("k1", "k2"):
            (self.kernel / "kernels" / kid / "bin").mkdir(parents=True)
            (self.kernel / "kernels" / kid / "bin" / "sia").write_text(STUB)
        (self.kernel / "records").mkdir()
        (self.kernel / "state" / "attempts").mkdir(parents=True)
        self.set_current("k1", None)

    def set_current(self, current: str, previous: str | None) -> None:
        (self.kernel / "kernels" / "current.json").write_text(
            json.dumps({"current": current, "previous": previous, "repo": "/somewhere"}))

    def current(self) -> dict:
        return json.loads((self.kernel / "kernels" / "current.json").read_text())

    def event(self, kind: str, ago: float, **details) -> None:
        with open(self.kernel / "records" / "events.jsonl", "a") as f:
            f.write(json.dumps({"time": iso(time.time() - ago), "event": kind, "attempt": None, **details}) + "\n")

    def events(self, kind: str) -> list[dict]:
        f = self.kernel / "records" / "events.jsonl"
        lines = f.read_text().splitlines() if f.exists() else []
        return [e for e in map(json.loads, lines) if e["event"] == kind]

    def attempt(self, number: int, **fields) -> None:
        a = {"id": f"a-{number:04d}", "number": number, "status": "running", "phase": "work", **fields}
        (self.kernel / "state" / "attempts" / f"{a['id']}.json").write_text(json.dumps(a))

    def guard(self, *args: str, program: Path = GUARD) -> subprocess.CompletedProcess:
        return subprocess.run([sys.executable, str(program), *args, "--home", str(self.path)],
                              capture_output=True, text=True, timeout=60)

    def state(self) -> dict:
        return json.loads((self.kernel / "guard" / "state.json").read_text())

    def started(self) -> list[str]:
        f = self.path / "started.log"
        return f.read_text().splitlines() if f.exists() else []


class Shell(unittest.TestCase):
    def setUp(self) -> None:
        self.home = FakeHome()
        self.addCleanup(shutil.rmtree, self.home.path, ignore_errors=True)
        self.addCleanup(self._kill_strays)

    def _kill_strays(self) -> None:
        subprocess.run(["pkill", "-9", "-f", str(self.home.path)], capture_output=True)

    def seed(self, kernel: str = "k1") -> None:
        """k1 has passed its trial period and is "the last good one"."""
        f = self.home.kernel / "guard" / "state.json"
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(json.dumps(good(kernel)))

    def tick(self) -> subprocess.CompletedProcess:
        r = self.home.guard("tick")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return r

    def wait_for(self, cond, what: str, timeout: float = 15) -> None:
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if cond():
                return
            time.sleep(0.1)
        self.fail(f"Gave up waiting: {what}")

    def test_first_tick_alerts_and_does_not_take_the_current_kernel_for_good(self):
        self.tick()
        self.assertEqual(self.home.state()["good"], None)
        self.assertEqual(self.home.state()["probation"]["kernel"], "k1")
        self.assertIn("no \"last good\" Kernel on record", (self.home.kernel / "guard" / "ALERT.md").read_text())
        self.assertEqual(self.home.current()["current"], "k1")

    def test_a_switch_during_a_look_belongs_to_that_look(self):
        # Else a Run that the new Kernel starts right then is an old one to the next look, and never counts.
        from guard import __main__ as shell
        read = shell._attempts

        def then_the_switch(paths):
            runs = read(paths)
            self.home.set_current("k2", "k1")
            return runs
        with mock.patch.object(shell, "_attempts", then_the_switch):
            self.assertEqual(shell.observe(shell.Paths(self.home.path), time.time())["current"], "k2")

    def test_a_broken_state_file_alerts_and_never_rolls_back(self):
        self.seed()
        self.home.set_current("k2", "k1")
        (self.home.kernel / "guard" / "state.json").write_text("{broken")
        self.home.event("dispatcher_reexec", ago=600, kernel="k2", why="rolling")  # with a record this would roll back
        r = self.tick()
        self.assertNotIn("Traceback", r.stdout + r.stderr)
        self.assertEqual(self.home.current()["current"], "k2")                     # which one is good is unknown: do nothing
        self.assertEqual(self.home.events("guard_rolled_back"), [])
        alert = (self.home.kernel / "guard" / "ALERT.md").read_text()
        self.assertIn("cannot be read", alert)
        self.assertEqual(self.home.state()["good"], None)
        self.assertTrue(list((self.home.kernel / "guard").glob("state.json.broken-*")))  # the broken one is kept for a person

    def test_a_kernel_that_never_came_up_is_rolled_back_and_the_dispatcher_restarted(self):
        self.seed()
        self.home.set_current("k2", "k1")
        self.home.event("dispatcher_reexec", ago=600, kernel="k2", why="rolling")
        r = self.tick()
        cur = self.home.current()
        self.assertEqual((cur["current"], cur["previous"]), ("k1", "k2"))
        self.assertEqual(cur["repo"], "/somewhere")  # other fields are kept as they are
        self.assertEqual(cur["guard"]["rolled_back_from"], "k2")
        self.wait_for(lambda: self.home.started() == ["k1 --home " + str(self.home.path) + " serve"], "dispatch restarted from the good one")
        rolled = self.home.events("guard_rolled_back")
        self.assertEqual((rolled[0]["kernel"], rolled[0]["previous"]), ("k1", "k2"))
        alert = (self.home.kernel / "guard" / "ALERT.md").read_text()
        self.assertIn("k2", alert)
        self.assertIn("has not come up", alert)
        self.assertIn("has not come up", r.stdout)
        # Look once more: already back, nothing more to do
        self.tick()
        self.assertEqual(len(self.home.events("guard_rolled_back")), 1)
        self.assertEqual(len(self.home.started()), 1)

    def test_a_kernel_that_came_up_is_left_alone(self):
        self.seed()
        self.home.set_current("k2", "k1")
        self.home.event("dispatcher_reexec", ago=600, kernel="k2", why="rolling")
        self.home.event("serve_started", ago=599)
        with open(self.home.kernel / "supervisor.lock", "w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            self.tick()
        self.assertEqual(self.home.current()["current"], "k2")
        self.assertEqual(self.home.state()["probation"]["kernel"], "k2")
        self.assertEqual(self.home.started(), [])

    def test_failing_runs_only_alert_a_stale_heartbeat_rolls_back_and_replaces_the_running_dispatcher(self):
        self.seed()
        self.home.set_current("k2", "k1")
        old = subprocess.Popen([sys.executable, str(self.home.kernel / "kernels" / "k2" / "bin" / "sia"),
                                "--home", str(self.home.path), "serve"])
        self.addCleanup(lambda: (old.kill(), old.wait()))
        self.wait_for(lambda: len(self.home.started()) == 1, "the old dispatcher came up")
        self.tick()  # the trial period starts
        for n in (1, 2, 3):
            self.home.attempt(n, kernel="k2", status="failed", phase="done")
        self.tick()
        self.assertEqual(self.home.current()["current"], "k2")          # every Run failed: alert only
        self.assertIn("did not roll it back", (self.home.kernel / "guard" / "ALERT.md").read_text())
        beat = self.home.kernel / "state" / "dispatcher-heartbeat"
        beat.write_text("")
        os.utime(beat, (time.time() - 3600, time.time() - 3600))        # the heartbeat stopped an hour ago: rolls back only after two checks see it
        self.tick()
        self.assertEqual(self.home.current()["current"], "k2")
        self.tick()
        self.assertEqual(self.home.current()["current"], "k1")
        self.assertIsNotNone(old.wait(timeout=20))  # the dispatcher running the broken Kernel is ended
        self.wait_for(lambda: len(self.home.started()) == 2, "dispatch restarted from the good one")
        self.assertTrue(self.home.started()[1].startswith("k1 "))

    def test_one_that_still_ends_does_not_run_again(self):
        """`sia stop` leaves the mark first and then waits for the work in progress. The guard may look just then."""
        self.seed()
        alert, lock = self.home.kernel / "guard" / "ALERT.md", self.home.kernel / "supervisor.lock"
        with open(lock, "w") as held:
            fcntl.flock(held, fcntl.LOCK_EX)
            (self.home.kernel / "guard" / "stopped").write_text("{}")
            self.tick()
            self.assertFalse(alert.exists())
            held.write("dispatches")  # as a dispatcher does when it starts
            held.flush()
            self.tick()
        self.assertIn("is running again", alert.read_text())

    def test_the_emergency_stop_is_not_undone_by_the_next_look(self):
        self.seed()
        self.home.set_current("k2", "k1")
        self.home.event("dispatcher_reexec", ago=600, kernel="k2", why="rolling")   # normally this rolls back and restarts dispatch
        beat = self.home.kernel / "state" / "dispatcher-heartbeat"
        beat.write_text("")
        os.utime(beat, (time.time() - 3600, time.time() - 3600))
        r = self.home.guard("stop")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertFalse(beat.exists())                                  # the stop removes the heartbeat file too
        for _ in range(3):
            self.tick()
        self.assertEqual(self.home.current()["current"], "k2")
        self.assertEqual(self.home.started(), [])                        # nothing was restarted
        self.assertEqual(self.home.events("guard_rolled_back"), [])
        # The guard restarted and even lost its state: "stopped" still holds (it is a separate file, not in the state)
        (self.home.kernel / "guard" / "state.json").unlink()
        beat.write_text("")
        os.utime(beat, (time.time() - 3600, time.time() - 3600))
        for _ in range(3):
            self.tick()
        self.assertEqual(self.home.started(), [])
        self.assertTrue((self.home.kernel / "guard" / "stopped").exists())
        self.assertIn("Stopped:", self.home.guard("status").stdout)
        # Only a person's command lifts it
        r = self.home.guard("resume")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertFalse((self.home.kernel / "guard" / "stopped").exists())

    def test_stop_marks_first_does_not_wait_forever_for_the_lock_and_removes_the_heartbeat_last(self):
        from guard import __main__ as shell
        p = shell.Paths(self.home.path)
        p.dir.mkdir(parents=True, exist_ok=True)
        beat = self.home.kernel / "state" / "dispatcher-heartbeat"
        beat.write_text("")
        with open(p.own_lock, "a") as held:                                # a check got stuck and holds the lock
            fcntl.flock(held, fcntl.LOCK_EX)
            started = time.monotonic()
            proc = subprocess.Popen([sys.executable, str(GUARD), "stop", "--home", str(self.home.path)],
                                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
            deadline = time.monotonic() + 5
            while not p.stopped.exists() and time.monotonic() < deadline:
                time.sleep(0.05)
            self.assertTrue(p.stopped.exists())                            # the mark is written first, without waiting for the lock
            self.assertIsNone(proc.poll())                                 # it waits for the lock a while first
            self.assertTrue(beat.exists())
            self.assertEqual(proc.wait(timeout=40), 0, proc.stdout.read()) # it stops even without the lock, never stuck
            self.assertLess(time.monotonic() - started, shell.STOP_LOCK_WAIT_SECONDS + 15)
        self.assertFalse(beat.exists())
        self.assertTrue(p.stopped.exists())
        source = (GUARD / "__main__.py").read_text()
        body = source[source.index("def cmd_stop"):source.index("def cmd_resume")]
        self.assertLess(body.index("p.stopped"), body.index("LOCK_NB"))                 # the mark first, then the lock
        self.assertLess(body.index("end_processes("), body.index("heartbeat.unlink"))   # kill, confirm they are dead, then remove the heartbeat

    def test_a_look_already_under_way_does_not_restart_after_a_stop(self):
        # A check ran long; stop could not get the lock, stopped anyway and left the mark; that check goes on and must not roll back or start dispatch.
        from guard import __main__ as shell
        self.seed()
        self.home.set_current("k2", "k1")
        self.home.event("dispatcher_reexec", ago=600, kernel="k2", why="rolling")   # normally this rolls back and restarts dispatch
        beat = self.home.kernel / "state" / "dispatcher-heartbeat"
        beat.write_text("")
        os.utime(beat, (time.time() - 3600, time.time() - 3600))
        p = shell.Paths(self.home.path)
        real = shell.observe
        seen = []

        def observe_then_someone_stops(paths, now):
            obs = real(paths, now)
            seen.append(obs["stopped"])
            p.stopped.write_text("{}")                                    # after the look, before acting, a person stopped everything
            return obs
        shell.observe = observe_then_someone_stops
        self.addCleanup(setattr, shell, "observe", real)
        for _ in range(4):
            if p.stopped.exists():
                p.stopped.unlink()
            self.assertEqual(shell.cmd_tick(p), 0)
        self.assertEqual(seen, [False] * 4)
        self.assertEqual(self.home.current()["current"], "k2")
        self.assertEqual(self.home.started(), [])
        self.assertEqual(self.home.events("guard_rolled_back"), [])

    def test_what_is_said_and_recorded_matches_what_happened_when_the_restart_is_called_off(self):
        # Seventh review round: the rollback happened and the restart was stopped, yet the alert still said "restarted
        # dispatch". Words and state follow what really happened.
        from guard import __main__ as shell
        self.seed()
        self.home.set_current("k2", "k1")
        self.home.event("dispatcher_reexec", ago=600, kernel="k2", why="rolling")
        beat = self.home.kernel / "state" / "dispatcher-heartbeat"
        beat.write_text("")
        os.utime(beat, (time.time() - 3600, time.time() - 3600))
        p = shell.Paths(self.home.path)
        real = shell.apply_rollback

        def rollback_then_someone_stops(paths, action):
            done = real(paths, action)
            p.stopped.write_text("{}")                                    # after the rollback, before the restart, a person stopped everything
            return done
        shell.apply_rollback = rollback_then_someone_stops
        self.addCleanup(setattr, shell, "apply_rollback", real)
        for _ in range(4):
            self.assertEqual(shell.cmd_tick(p), 0)
            if self.home.current()["current"] == "k1":
                break
            p.stopped.unlink(missing_ok=True)
        self.assertEqual(self.home.current()["current"], "k1")           # the rollback is real
        self.assertEqual(self.home.started(), [])                         # dispatch did not start
        alert = (self.home.kernel / "guard" / "ALERT.md").read_text()
        self.assertIn("dispatch was **not** restarted", alert)
        self.assertNotIn("and restarted dispatch from it", alert)
        self.assertIn("resume", alert)
        tripped = json.loads(p.state.read_text())["tripped"]
        self.assertEqual(tripped["kernel"], "k2")
        self.assertIs(tripped["restarted"], False)

    def test_a_dispatcher_started_just_as_someone_stops_is_ended_again(self):
        # Between rechecking the mark and really starting dispatch there is a short gap: look again right after the
        # start, and end what just started if the mark is there.
        from guard import __main__ as shell
        self.seed()
        p = shell.Paths(self.home.path)
        p.dir.mkdir(parents=True, exist_ok=True)
        real = subprocess.Popen
        started = []

        def popen_then_someone_stops(*args, **kwargs):
            if not (args and isinstance(args[0], list) and args[0][-1:] == ["serve"]):
                return real(*args, **kwargs)                              # ps and the like as usual
            proc = real([sys.executable, "-c", "import time; time.sleep(120)"], start_new_session=True)
            started.append(proc)
            p.stopped.write_text("{}")
            return proc
        shell.subprocess.Popen = popen_then_someone_stops
        self.addCleanup(setattr, shell.subprocess, "Popen", real)
        self.addCleanup(lambda: [(x.kill(), x.wait()) for x in started if x.poll() is None])
        self.assertFalse(shell.apply_restart(p, "k1"))
        self.assertEqual(len(started), 1)
        self.assertIsNotNone(started[0].wait(timeout=10))                 # the one just started was ended
        shell.subprocess.Popen = real
        p.stopped.unlink()
        source = (GUARD / "__main__.py").read_text()
        body = source[source.index("def apply_restart"):source.index("def apply_alert")]
        self.assertLess(body.index("Popen("), body.index("p.stopped.exists()"))

    def test_stop_still_ends_everything_when_the_mark_cannot_be_written(self):
        from guard import __main__ as shell
        p = shell.Paths(self.home.path)
        p.dir.mkdir(parents=True, exist_ok=True)
        beat = self.home.kernel / "state" / "dispatcher-heartbeat"
        beat.write_text("")
        p.stopped.mkdir()                                                  # a folder sits where the mark goes: it cannot be written
        (p.stopped / "x").write_text("")
        r = self.home.guard("stop")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertFalse(beat.exists())
        self.assertIn("was not written", r.stdout)

    def test_someone_else_switching_in_the_meantime_wins(self):
        # At the moment the guard rolls back, the current Kernel is no longer the one it thought: do nothing.
        self.seed()
        self.home.set_current("k2", "k1")
        self.tick()
        state = self.home.state()
        self.home.set_current("k1", "k2")
        from guard import __main__ as shell
        done = shell.apply_rollback(shell.Paths(self.home.path), {"do": "rollback", "from": "k2", "to": "k1", "why": "x"})
        self.assertFalse(done)
        self.assertNotIn("guard", self.home.current())
        self.assertEqual(state["probation"]["kernel"], "k2")

    def test_hard_stop_ends_everything_of_this_home_without_any_kernel_code(self):
        sleeper = [sys.executable, "-c", "import time; time.sleep(120)"]
        dispatcher = subprocess.Popen([*sleeper, "bin/sia", "--home", str(self.home.path), "serve"])
        worker = subprocess.Popen([*sleeper, str(self.home.path), "a-0001", "run"])
        agent = subprocess.Popen([*sleeper, str(self.home.path / "work")], start_new_session=True)
        stubborn = subprocess.Popen([sys.executable, "-c",
                                     "import signal, time; signal.signal(signal.SIGTERM, signal.SIG_IGN); time.sleep(120)",
                                     str(self.home.path), "a-0002", "run"])
        bystander = subprocess.Popen(sleeper)
        # The keeper's round (ADR-0026): not a Run, kept in state/keeper.json; no bin/sia on its command line.
        keeper_round = subprocess.Popen([*sleeper, "/store/k1", str(self.home.path), "k-0001", "{}"])
        keeper_agent = subprocess.Popen([*sleeper, str(self.home.path / "work" / "keeper")], start_new_session=True)
        procs = (dispatcher, worker, agent, stubborn, bystander, keeper_round, keeper_agent)
        self.addCleanup(lambda: [(p.kill(), p.wait()) for p in procs if p.poll() is None])
        time.sleep(0.5)
        self.home.attempt(1, supervisor_pid=worker.pid, agent_pgid=agent.pid)
        self.home.attempt(2, supervisor_pid=stubborn.pid, agent_pgid=None)
        self.home.attempt(3, supervisor_pid=bystander.pid, agent_pgid=bystander.pid, status="succeeded")
        (self.home.kernel / "state").mkdir(exist_ok=True)
        (self.home.kernel / "state" / "keeper.json").write_text(json.dumps(
            {"next": 2, "running": {"round": "k-0001", "pid": keeper_round.pid, "agent_pgid": keeper_agent.pid}}))
        shutil.rmtree(self.home.kernel / "kernels")  # with no Kernel at all it still stops
        r = self.home.guard("stop")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        for p in (dispatcher, worker, agent, stubborn, keeper_round, keeper_agent):
            self.assertIsNotNone(p.wait(timeout=5))
        self.assertEqual(stubborn.returncode, -signal.SIGKILL)
        self.assertIsNone(bystander.poll())
        self.assertIn("6", r.stdout)

    def test_a_home_that_was_typed_in_other_letters_is_this_one_where_the_disk_says_so(self):
        # A Mac's disk takes /users/me/SIA for /Users/me/sia. On Linux that is another folder, so its processes are somebody else's.
        other = self.home.path.with_name(self.home.path.name.upper())
        same = other.exists()
        sleeper = [sys.executable, "-c", "import time; time.sleep(120)"]
        dispatcher = subprocess.Popen([*sleeper, "bin/sia", "--home", str(other), "serve"])
        worker = subprocess.Popen([*sleeper, str(other), "a-0001", "run"])
        agent = subprocess.Popen([*sleeper, str(other / "work")], start_new_session=True)
        self.addCleanup(lambda: [(p.kill(), p.wait()) for p in (dispatcher, worker, agent)])
        self.home.attempt(1, supervisor_pid=worker.pid, agent_pgid=agent.pid)
        time.sleep(0.5)
        r = self.home.guard("stop")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual([p.poll() is not None for p in (dispatcher, worker, agent)], [same] * 3, r.stdout)

    def test_a_home_with_other_signs_in_its_path_is_found_from_a_job_without_a_language(self):
        from guard import __main__ as shell
        home = self.home.path / "cafe\u0301 (1)"  # the letter and its accent, each a sign of its own
        home.mkdir()
        proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)", str(home)], cwd=home)
        self.addCleanup(lambda: (proc.kill(), proc.wait()))
        time.sleep(0.3)
        here = shell.Paths(home)
        with mock.patch.dict(os.environ, {k: v for k, v in os.environ.items() if k != "LANG" and not k.startswith("LC_")}, clear=True):
            self.assertIn(str(here.home), dict(shell._ps(here))[proc.pid])
            self.assertEqual(shell._folders(here).get(proc.pid), str(here.home))
        for name in (home.name.upper(), unicodedata.normalize("NFC", home.name)):
            other = shell.Paths(home.with_name(name))
            if other.home.exists():  # a Mac's disk
                for typed, on_disk in ((other, here), (here, other)):
                    self.assertEqual(shell._as_here(typed, f"sia --home {on_disk.home} serve"), f"sia --home {typed.home} serve")

    def test_hard_stop_ends_an_agent_that_outlived_its_run(self):
        # The Run's process is gone, and nothing on the agent's command line says whose it is.
        work = self.home.path / "work" / "a-0001" / "impl"
        work.mkdir(parents=True)
        sleeper = [sys.executable, "-c", "import time; time.sleep(120)"]
        agent, other = subprocess.Popen(sleeper, cwd=work, start_new_session=True), subprocess.Popen(sleeper, start_new_session=True)
        self.addCleanup(lambda: [(p.kill(), p.wait()) for p in (agent, other)])
        self.home.attempt(1, supervisor_pid=None, agent_pgid=agent.pid)
        self.home.attempt(2, supervisor_pid=None, agent_pgid=other.pid)  # that number is somebody else's by now
        time.sleep(0.5)
        r = self.home.guard("stop")
        self.assertEqual((r.returncode, agent.poll() is None, other.poll() is None), (0, False, True), r.stdout + r.stderr)
        self.assertIn(f"agent process groups [{agent.pid}]", r.stdout)

    def test_a_keeper_record_that_is_broken_or_names_someone_else_ends_nobody(self):
        sleeper = [sys.executable, "-c", "import time; time.sleep(120)"]
        bystander = subprocess.Popen(sleeper, start_new_session=True)
        self.addCleanup(lambda: (bystander.kill(), bystander.wait()))
        time.sleep(0.3)
        state = self.home.kernel / "state"
        state.mkdir(exist_ok=True)
        for text in ("{broken", "[1]", json.dumps({"running": "x"}), json.dumps({"running": {"pid": "7", "agent_pgid": True}}),
                     json.dumps({"running": {"pid": bystander.pid, "agent_pgid": bystander.pid}})):
            (state / "keeper.json").write_text(text)
            r = self.home.guard("stop")
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertNotIn("Traceback", r.stdout + r.stderr)
            self.assertIsNone(bystander.poll(), text)

    def holder(self) -> subprocess.Popen:
        """A process that holds this home's supervisor.lock but has no home on its command line (dispatch started with SIA_HOME, a relative path or a symbolic link)."""
        code = ("import fcntl, os, sys, time\nf = open(os.environ['LOCK'], 'w')\nfcntl.flock(f, fcntl.LOCK_EX)\n"
                "print('ok', flush=True)\ntime.sleep(120)")
        proc = subprocess.Popen([sys.executable, "-c", code, "bin/sia", "serve"], stdout=subprocess.PIPE, text=True,
                                env={**os.environ, "LOCK": str(self.home.kernel / "supervisor.lock")})
        self.addCleanup(lambda: (proc.kill(), proc.wait()))
        self.assertEqual(proc.stdout.readline().strip(), "ok")
        return proc

    def test_hard_stop_finds_the_dispatcher_by_the_lock_it_holds(self):
        proc = self.holder()
        r = self.home.guard("stop")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIsNotNone(proc.wait(timeout=5))
        self.assertIn(str(proc.pid), r.stdout)

    def test_hard_stop_says_so_loudly_when_something_still_holds_the_lock(self):
        shell = self.load_shell()
        shell.LSOF = "/nonexistent/lsof"   # this machine cannot find out who holds the lock
        proc = self.holder()
        self.assertEqual(shell.cmd_stop(shell.Paths(self.home.path)), 1)
        self.assertIsNone(proc.poll())
        self.assertIn("Not fully stopped", "".join(self.said))
        self.assertIn("supervisor.lock", "".join(self.said))
        self.assertTrue((self.home.kernel / "guard" / "stopped").exists())

    def test_hard_stop_says_so_when_it_cannot_see_where_programs_work(self):
        shell = self.load_shell()
        for shell.LSOF in ("/nonexistent/lsof", "/usr/bin/true"):  # none is there, or it prints nothing
            self.assertEqual(shell.cmd_stop(shell.Paths(self.home.path)), 1)
            self.assertIn("may still be at work", self.said.pop())

    def test_a_state_file_of_the_wrong_shape_alerts_instead_of_crashing_every_minute(self):
        self.seed()
        self.home.set_current("k2", "k1")
        f = self.home.kernel / "guard" / "state.json"
        f.write_text(json.dumps({"good": "k0", "seen": "k1", "probation": ["x"]}))
        r = self.tick()
        self.assertNotIn("Traceback", r.stdout + r.stderr)
        self.assertIn("cannot be read", (self.home.kernel / "guard" / "ALERT.md").read_text())
        self.assertEqual(self.home.state()["good"], None)
        self.assertEqual(self.home.current()["current"], "k2")
        self.assertTrue(list((self.home.kernel / "guard").glob("state.json.broken-*")))

    def load_shell(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location("guard_main_under_test", GUARD / "__main__.py")
        shell = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(shell)
        self.said = []
        shell.print = lambda *a, **k: self.said.append(" ".join(map(str, a)))
        return shell

    def test_a_tick_that_crashes_leaves_an_alert_once_and_fails(self):
        shell = self.load_shell()

        def boom(p):
            raise TypeError("list indices must be integers")
        shell.COMMANDS["tick"] = boom
        for _ in range(3):
            self.assertEqual(shell.main(["tick", "--home", str(self.home.path)]), 1)
        alert = (self.home.kernel / "guard" / "ALERT.md").read_text()
        self.assertEqual(alert.count("The guard itself failed"), 1, "one alert per error, not one a minute")
        self.assertIn("TypeError", alert)
        self.assertIn("it is not guarding", alert)

    def test_launchd_job_carries_the_path_and_proxy_it_was_installed_with_and_no_secret(self):
        env = {"PATH": "/opt/homebrew/bin:/usr/bin:/bin", "HTTPS_PROXY": "http://127.0.0.1:7890", "http_proxy": "http://127.0.0.1:7890",
               "ALL_PROXY": "socks5://user:hunter2@proxy.example:1080", "NO_PROXY": "localhost,<&>", "ANTHROPIC_API_KEY": "sk-secret",
               "GH_TOKEN": "ghp_secret"}
        r = subprocess.run([sys.executable, str(GUARD), "launchd", "--home", str(self.home.path)], capture_output=True,
                           text=True, env=env)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        import plistlib
        job = plistlib.loads(r.stdout.encode())
        self.assertEqual(job["EnvironmentVariables"], {"PATH": env["PATH"], "HTTPS_PROXY": env["HTTPS_PROXY"],
                                                       "http_proxy": env["http_proxy"], "NO_PROXY": "localhost,<&>"})
        for secret in ("hunter2", "sk-secret", "ghp_secret"):
            self.assertNotIn(secret, r.stdout + r.stderr)
        self.assertIn("ALL_PROXY", r.stderr)                          # the one with a user name and password was not written, and it said so

    def test_install_puts_a_standalone_copy_in_the_home_and_it_runs_from_there(self):
        r = self.home.guard("install")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        installed = self.home.kernel / "guard"
        self.assertEqual(sorted(p.name for p in installed.glob("*.py")), ["__init__.py", "__main__.py", "logic.py"])
        r = subprocess.run([sys.executable, str(installed), "tick", "--home", str(self.home.path)],
                           capture_output=True, text=True, cwd="/", env={"PATH": "/usr/bin:/bin"})
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.home.state()["probation"]["kernel"], "k1")
        r = subprocess.run([sys.executable, str(installed), "status", "--home", str(self.home.path)],
                           capture_output=True, text=True, cwd="/")
        self.assertIn("k1", r.stdout)

    def test_launchd_prints_a_job_that_ticks_every_minute_and_loads_nothing(self):
        r = self.home.guard("launchd")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        for needle in ("<plist", "StartInterval", "<integer>60</integer>", "tick", str(self.home.path)):
            self.assertIn(needle, r.stdout)

    def test_systemd_units_run_the_same_tick_every_minute_with_the_same_environment_as_launchd(self):
        env = {"PATH": "/usr/local/bin:/usr/bin:/bin", "HTTPS_PROXY": "http://127.0.0.1:7890",
               "ALL_PROXY": "socks5://user:hunter2@proxy.example:1080", "ANTHROPIC_API_KEY": "sk-secret"}
        r = subprocess.run([sys.executable, str(GUARD), "systemd", "--home", str(self.home.path)], capture_output=True,
                           text=True, env=env)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        files = {}
        for line in r.stdout.splitlines():
            if line.startswith("# Save as "):
                name = line.rsplit("/", 1)[1]
                files[name] = []
            elif not line.startswith("# "):
                files[name].append(line)
        service = "\n".join(next(v for k, v in files.items() if k.endswith(".service")))
        timer = "\n".join(next(v for k, v in files.items() if k.endswith(".timer")))
        self.assertEqual(len(files), 2)
        self.assertIn("Type=oneshot", service)
        self.assertIn(f'"tick" "--home" "{self.home.path}"', service)
        self.assertIn('Environment="PATH=/usr/local/bin:/usr/bin:/bin" "HTTPS_PROXY=http://127.0.0.1:7890"', service)
        self.assertIn("KillMode=process", service)              # a dispatcher the guard restarts outlives the tick
        for needle in ("OnActiveSec=0", "OnUnitActiveSec=60s", "WantedBy=timers.target"):
            self.assertIn(needle, timer)
        for secret in ("hunter2", "sk-secret"):
            self.assertNotIn(secret, r.stdout + r.stderr)
        self.assertIn("ALL_PROXY", r.stderr)
        self.assertIn("enable --now", r.stdout)
        self.assertIn("loginctl enable-linger", r.stdout)

    def test_systemd_units_escape_what_systemd_would_expand(self):
        import importlib
        main = importlib.import_module("guard.__main__")
        home = Path('/srv/50% "odd" $HOME\\x')
        name, service, timer = main.systemd_units(main.Paths(home), {"NO_PROXY": "a%b"})
        self.assertTrue(name.startswith("sia-guard-srv-50"))
        self.assertTrue(all(c.isascii() and (c.isalnum() or c == "-") for c in name))
        self.assertIn('"--home" "/srv/50%% \\"odd\\" $$HOME\\\\x"', service)
        self.assertIn('Environment="NO_PROXY=a%%b"', service)
        self.assertIn("50%% ", timer)

    def test_systemd_refuses_a_home_with_a_control_character_and_launchd_is_unchanged(self):
        home = Path(tempfile.mkdtemp(prefix="sia-guard-nl-")) / "a\nb"
        self.addCleanup(shutil.rmtree, home.parent, ignore_errors=True)
        r = subprocess.run([sys.executable, str(GUARD), "systemd", "--home", str(home)], capture_output=True, text=True)
        self.assertEqual((r.returncode, r.stdout), (2, ""))
        self.assertIn("control character", r.stderr)
        self.assertIn("a\\nb'", r.stderr)                           # the path, written so the newline shows
        r = subprocess.run([sys.executable, str(GUARD), "launchd", "--home", str(home)], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)                 # launchd's renderer is left as it was
        self.assertIn("<plist", r.stdout)

    def test_a_broken_current_file_is_reported_not_crashed_on(self):
        (self.home.kernel / "kernels" / "current.json").write_text("{broken")
        r = self.home.guard("tick")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertNotIn("Traceback", r.stdout + r.stderr)


if __name__ == "__main__":
    unittest.main()
