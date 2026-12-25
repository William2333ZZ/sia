"""What a round of the dispatcher reads while nothing happens: no event a second time, however many a home holds. And
what it must notice all the same, because supervisors, `sia resume`, `sia order` and the keeper write the same files.

A second Kernel handle on the same home stands for another process.

Rerun with one command: python3 -m unittest tests.test_idle_round -v
"""

from __future__ import annotations

import json

from kernel import filelock, gates, keeper, runs
from kernel.supervisor import Kernel
from tests.test_parallel import Case as ParallelCase

FAKE = {"implementer": "fake", "reviewer": "fake"}


class Case(ParallelCase):
    def setUp(self) -> None:
        super().setUp()
        self.home.setup({}, parallel=2)
        self.k, self.other = Kernel(self.home.path), Kernel(self.home.path)

    def run_ends(self, ending: runs.Paused | runs.Finished = runs.Finished.failed("error")) -> dict:
        a = self.other.runs.create("something")
        a["programs"] = FAKE
        self.other.runs.end_segment(a, ending)
        return a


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
