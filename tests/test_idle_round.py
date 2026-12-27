"""What a round of the dispatcher reads while nothing happens: no Run that is over, and no event a second time, however
many a home holds. And what it must notice all the same, because supervisors, `sia resume`, `sia order` and the keeper
write the same files.

A second Kernel handle on the same home stands for another process. `put_away` makes the files of Runs that are over
unreadable: whoever opens one again fails.

Rerun with one command: python3 -m unittest tests.test_idle_round -v
"""

from __future__ import annotations

import json
import os
import time
from unittest import mock

from kernel import decision, desks, dispatch, filelock, gates, keeper, parallel, processes, runs, seats, workflow_host
from kernel.supervisor import Kernel
from tests.test_parallel import Case as ParallelCase

FAKE = {"implementer": "fake", "reviewer": "fake"}


class Case(ParallelCase):
    def setUp(self) -> None:
        super().setUp()
        self.home.setup({}, parallel=2)
        self.k, self.other = Kernel(self.home.path), Kernel(self.home.path)
        self.folder = self.k.state_dir
        self.addCleanup(lambda: [f.chmod(0o600) for f in self.folder.glob("*.json")])

    def run_ends(self, ending: runs.Paused | runs.Finished = runs.Finished.failed("error")) -> dict:
        a = self.other.runs.create("something")
        a["programs"] = FAKE
        self.other.runs.end_segment(a, ending)
        return a

    def put_away(self) -> None:
        self.doing()
        for f in self.folder.glob("*.json"):
            if not runs.unfinished(json.loads(f.read_text())):
                f.chmod(0)

    def doing(self, live=()) -> list[str]:
        return [a["id"] for a in dispatch.doing(self.k, live)]


class Runs(Case):
    def setUp(self) -> None:
        super().setUp()
        for _ in range(3):
            self.run_ends()

    def test_a_round_with_nothing_to_do_opens_no_run_that_is_over(self):
        cfg, _ = self.k.config.startable(self.k)
        pool = parallel.Pool.open(self.k, cfg, desks.sia(self.k), workflow_host.decision_maker(self.k), [], resident=True)
        with mock.patch.object(parallel, "POLL_SECONDS", 0.01):
            for _ in range(2):  # the first one records what it found: an event, which the next one reads
                pool.next_look = 0.0  # it looks for new work too
                pool.tick()
            seen = keeper.look(self.k, cfg)
            self.put_away()
            pool.next_look = 0.0
            pool.tick()
            pool.tick()
            self.assertEqual(keeper.look(self.k, cfg), seen)

    def test_what_another_process_does_to_a_run_shows_in_the_next_look(self):
        a = self.run_ends(runs.Paused.waiting("asks"))
        self.put_away()
        self.assertEqual(self.doing(), ["a-0004"])
        self.other.runs.save({**a, "status": "succeeded"})
        self.assertEqual(self.doing(), [])
        self.other.runs.save(a)
        self.other.runs.save({**a, "id": "a-0005", "number": 5})
        self.assertEqual(self.doing(), ["a-0004", "a-0005"])
        (self.folder / "a-0004.json").unlink()
        self.assertEqual(self.doing(), ["a-0005"])

    def test_a_change_shows_where_the_file_system_keeps_times_to_the_second_only(self):
        second = int(time.time())
        for change, expect in ((lambda: None, []), (lambda: self.other.runs.save({**a, "status": "stopped"}), ["a-0001"])):
            a = self.other.runs.get("a-0001")
            change()
            os.utime(self.folder, (second, second))
            self.assertEqual(self.doing(), expect)

    def test_a_file_written_in_place_by_hand_is_found_soon(self):
        long_ago = time.time() - 3600
        os.utime(self.folder, (long_ago, long_ago))
        with mock.patch.object(runs, "EVERY_FILE_SECONDS", 0.2):
            self.put_away()
            f = self.folder / "a-0002.json"
            f.chmod(0o600)
            f.write_text(json.dumps({**json.loads(f.read_text()), "status": "stopped"}))
            time.sleep(0.3)
            self.assertEqual(self.doing(), ["a-0002"])

    def test_what_a_caller_changes_and_does_not_save_nobody_else_sees(self):
        self.run_ends(runs.Paused.waiting("asks"))
        self.put_away()
        dispatch.doing(self.k)[0]["status"] = "succeeded"
        self.assertEqual([a["status"] for a in dispatch.doing(self.k)], ["waiting"])

    def test_a_run_that_is_over_counts_while_its_supervisor_is_there(self):
        self.doing()
        self.assertEqual(self.doing({"a-0002"}), ["a-0002"])
        a = self.other.runs.get("a-0003")  # done, but its supervisor still closes the Order
        a["seat_holder"] = {"token": "t", "worker": processes.name({}, "pid", os.getpid())}
        self.other.runs.save(a)
        with mock.patch.object(processes, "began", return_value=None):  # the system does not say this once
            self.doing()
        for _ in range(2):
            self.assertEqual(seats.strays(self.k, set()), {"a-0003": os.getpid()})
        a["seat_holder"]["worker"]["began"] = {str(os.getpid()): "0.000000"}  # its number is another process's by now
        self.other.runs.save(a)
        self.assertEqual((seats.strays(self.k, set()), [x["id"] for x in self.k.runs.current()]), ({}, []))


class Inbox(Case):
    def test_the_open_items_are_those_of_the_file_as_it_is_now_and_each_caller_has_its_own(self):
        mine, theirs = (decision.CommandLineDecisionMaker(self.home.kernel) for _ in range(2))
        self.assertEqual(mine.open_items(), [])
        for key in ("a-0001:q", "a-0002:q"):
            with self.assertRaises(decision.Waiting):
                theirs.ask("which?", "context", key)
        mine.open_items()[0]["status"] = "answered"
        self.assertEqual([i["status"] for i in mine.open_items()], ["open", "open"])
        theirs.reply(1, "answer", "the first")
        self.assertEqual([i["number"] for i in mine.open_items()], [2])


class Events(Case):
    """Five Runs that failed in a row pause their program: a count over the whole log."""

    def setUp(self) -> None:
        super().setUp()
        self.log = self.k.record.events_file
        for _ in range(4):
            self.run_ends()
        self.cfg = self.k.config.startable(self.k)[0]
        self.assertFalse(self.paused())

    def paused(self) -> bool:
        return "fake" in gates.paused(self.k, self.cfg, None)

    def test_what_was_read_is_not_read_again(self):
        *read, last = self.log.read_bytes().splitlines(keepends=True)
        with open(self.log, "r+b") as f:  # in place, and as long as before
            f.write(b"".join(b" " * (len(line) - 1) + b"\n" for line in read) + last)
        self.run_ends()
        self.assertTrue(self.paused())

    def test_a_line_that_is_still_being_written_counts_once_it_is_whole(self):
        self.run_ends()
        text = self.log.read_text()
        for cut in (len(text) - 40, len(text) - 1):
            filelock.replace_text(self.log, text[:cut])
            self.assertFalse(self.paused())
        with open(self.log, "a") as f:
            f.write(text[cut:])
        self.assertTrue(self.paused())

    def test_a_log_that_was_replaced_is_read_from_its_start(self):
        four = self.log.read_text()
        self.run_ends()
        self.assertTrue(self.paused())
        filelock.replace_text(self.log, four)  # a home put back to an earlier day
        self.assertFalse(self.paused())
        self.run_ends()
        self.assertTrue(self.paused())
        other = "".join(json.dumps({"time": "2026-01-01T00:00:00+00:00", "event": "note", "n": n}) + "\n" for n in range(500))
        filelock.replace_text(self.log, other + four)  # another one, and longer
        self.assertFalse(self.paused())
        self.run_ends()
        self.assertTrue(self.paused())
        self.log.unlink()
        self.assertFalse(self.paused())

    def test_a_count_goes_by_the_runs_as_they_are_now(self):
        a = self.run_ends()
        self.assertTrue(self.paused())
        self.other.runs.save({**a, "programs": {**FAKE, "implementer": "fake-codex"}})
        self.assertFalse(self.paused())

    def test_a_model_that_is_gone_holds_its_program_until_the_config_names_another(self):
        key = self.home.kernel / "model.key"
        key.write_text("k" * 40 + "\n")
        key.chmod(0o600)
        f = self.home.kernel / "config.json"
        config = {**json.loads(f.read_text()), "cursor": {"base_url": "https://127.0.0.1:1/v1", "key_file": str(key), "model": "old",
                                                          "limits": {"per_call": 9, "per_run": 9, "per_day": 9}}}
        a = {**self.other.runs.create("an Order"), "programs": {"implementer": "cursor", "reviewer": "cursor"}}
        self.other.runs.end_segment(a, runs.Paused.for_gone_model("its model is gone", {
            "program": "cursor", "role": "implementer", "model": "old", "base_url": "https://127.0.0.1:1/v1", "fix": "f"}))
        for model, held in (("old", ["cursor"]), ("new", []), ("old", ["cursor"])):
            config["cursor"]["model"] = model
            f.write_text(json.dumps(config))
            self.assertEqual(list(gates.paused(self.k, self.cfg, None)), held)
            self.assertEqual(list(keeper.look(self.k, self.cfg).paused), held)
