"""The copies of Runs that succeeded and ended long ago are deleted, by `sia tidy` and by SIA itself, and everything else stays.

The copies are work/<Run> and work/<Run>-<something> (not work/<Run>-before-<time>), run/<Run> and
kernel/state/baselines/<Run> and <Run>-<something>. Runs that failed, were given up, ended lately or are not over
keep theirs, and so do folders without a record and links. Records and logs stay. No instance, no network.
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import shutil
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

from kernel import cli, tidy
from kernel.supervisor import Kernel


class Terminal:
    """A standard input that is, or is not, a terminal."""

    def __init__(self, tty: bool) -> None:
        self.tty = tty

    def isatty(self) -> bool:
        return self.tty


class Case(unittest.TestCase):
    def setUp(self) -> None:
        self.make_home()

    def make_home(self) -> Path:
        self.home = Path(os.path.realpath(tempfile.mkdtemp(prefix="sia-tidy-")))
        self.addCleanup(shutil.rmtree, self.home, True)
        self.k = Kernel(self.home)
        self.k.kernel_dir.mkdir(parents=True, exist_ok=True)
        return self.home

    def run_with(self, number: int, status: str = "succeeded", phase: str = "done", days: float = 30,
                 ended: bool = True) -> str:
        a = self.k.runs.create(f"request {number}")
        a.update(status=status, phase=phase)
        self.k.runs.save(a)
        if ended:
            at = (datetime.now().astimezone() - timedelta(days=days)).isoformat(timespec="seconds")
            line = {"time": at, "event": "attempt_ended", "attempt": a["id"], "status": status}
            with open(self.k.kernel_dir / "records" / "events.jsonl", "a", encoding="utf-8") as f:
                f.write(json.dumps(line) + "\n")
        return a["id"]

    def copy(self, path: str, content: str = "x") -> Path:
        p = self.home / path
        p.mkdir(parents=True, exist_ok=True)
        (p / "file.txt").write_text(content, encoding="utf-8")
        return p

    def copies(self, run_id: str) -> None:
        self.copy(f"work/{run_id}")
        self.copy(f"work/{run_id}-check")
        self.copy(f"work/{run_id}-before-123")
        self.copy(f"run/{run_id}/001-implementer")
        self.copy(f"kernel/state/baselines/{run_id}")
        self.copy(f"kernel/state/baselines/{run_id}-check")
        self.copy(f"kernel/runs/{run_id}", "the log")

    def tidy(self, days: int | None = None, yes: bool = False, tty: bool = False,
             answer: str = "") -> tuple[int, str]:
        out = io.StringIO()
        stdin = Terminal(tty)
        kw = {"days": tidy.DEFAULT_DAYS if days is None else days, "yes": yes}
        with contextlib.redirect_stdout(out), mock.patch.object(tidy.sys, "stdin", stdin), \
                mock.patch("builtins.input", return_value=answer) as asked:
            code, text = tidy.command(self.k, **kw)
        self.asked = asked
        return code, out.getvalue() + text

    def exists(self, path: str) -> bool:
        return os.path.lexists(self.home / path)


class WhatGoesAndWhatStays(Case):
    def test_a_run_that_succeeded_long_ago_loses_its_copies_and_keeps_its_record_and_log(self):
        run_id = self.run_with(1)
        self.copies(run_id)
        code, said = self.tidy(yes=True)
        self.assertEqual(code, 0, said)
        self.assertFalse(self.exists(f"work/{run_id}"))
        self.assertFalse(self.exists(f"work/{run_id}-check"))
        self.assertFalse(self.exists(f"run/{run_id}"))
        self.assertFalse(self.exists(f"kernel/state/baselines/{run_id}"))
        self.assertFalse(self.exists(f"kernel/state/baselines/{run_id}-check"))
        self.assertTrue(self.exists(f"work/{run_id}-before-123"))
        self.assertTrue(self.exists(f"kernel/state/attempts/{run_id}.json"))
        self.assertTrue(self.exists(f"kernel/runs/{run_id}"))
        self.assertIn(run_id, said)
        self.assertIn("1 Run", said)

    def test_a_run_that_succeeded_lately_a_failed_one_and_one_not_over_keep_their_copies(self):
        recent = self.run_with(1, days=2)
        failed = self.run_with(2, status="failed", days=30)
        abandoned = self.run_with(3, status="abandoned", days=30)
        landing = self.run_with(4, phase="verify", days=30)
        running = self.run_with(5, status="running", phase="work", days=30, ended=False)
        stopped = self.run_with(6, status="stopped", phase="work", days=30)
        for run_id in (recent, failed, abandoned, landing, running, stopped):
            self.copies(run_id)
        code, said = self.tidy(yes=True)
        self.assertEqual(code, 0, said)
        self.assertIn("nothing to delete", said)
        self.asked.assert_not_called()
        for run_id in (recent, failed, abandoned, landing, running, stopped):
            self.assertTrue(self.exists(f"work/{run_id}"), run_id)
            self.assertTrue(self.exists(f"run/{run_id}"), run_id)
            self.assertTrue(self.exists(f"kernel/state/baselines/{run_id}"), run_id)

    def test_days_picks_how_long_ago_a_run_must_have_ended(self):
        run_id = self.run_with(1, days=3)
        self.copies(run_id)
        code, said = self.tidy(days=14, yes=True)
        self.assertEqual(code, 0, said)
        self.assertTrue(self.exists(f"work/{run_id}"))
        code, said = self.tidy(days=1, yes=True)
        self.assertEqual(code, 0, said)
        self.assertFalse(self.exists(f"work/{run_id}"))
        self.assertFalse(self.exists(f"run/{run_id}"))

    def test_nothing_to_delete_says_so_and_asks_nothing(self):
        code, said = self.tidy(tty=True)
        self.assertEqual(code, 0, said)
        self.assertIn("Looking for copies", said)
        self.assertIn("nothing to delete", said)
        self.asked.assert_not_called()


class Asking(Case):
    def test_yes_deletes_without_asking(self):
        run_id = self.run_with(1)
        self.copies(run_id)
        code, said = self.tidy(yes=True)
        self.assertEqual(code, 0, said)
        self.asked.assert_not_called()
        self.assertFalse(self.exists(f"work/{run_id}"))

    def test_n_keeps_everything_and_lists_what_it_would_delete(self):
        run_id = self.run_with(1)
        self.copies(run_id)
        code, said = self.tidy(tty=True, answer="n")
        self.assertEqual(code, 0, said)
        self.asked.assert_called_once()
        self.assertIn("Nothing was deleted", said)
        self.assertIn(f"work/{run_id}", said)
        self.assertTrue(self.exists(f"work/{run_id}"))
        self.assertTrue(self.exists(f"run/{run_id}"))

    def test_y_deletes_after_asking(self):
        run_id = self.run_with(1)
        self.copies(run_id)
        code, said = self.tidy(tty=True, answer="y")
        self.assertEqual(code, 0, said)
        self.asked.assert_called_once()
        self.assertFalse(self.exists(f"work/{run_id}"))
        self.assertFalse(self.exists(f"run/{run_id}"))

    def test_of_many_runs_the_ten_largest_are_named_so_that_the_question_stays_on_the_screen(self):
        ids = [self.run_with(n) for n in range(1, 13)]
        for n, run_id in enumerate(ids):
            self.copy(f"work/{run_id}", "x" * (n + 1))
        said = self.tidy(tty=True, answer="n")[1].splitlines()
        self.assertEqual([line.split()[0] for line in said if line.startswith("  a-")], ids[:1:-1])
        self.assertIn("  and 2 more, 3 B", said)

    def test_ctrl_c_at_the_question_deletes_nothing(self):
        run_id = self.run_with(1)
        self.copies(run_id)
        with mock.patch.object(tidy.sys, "stdin", Terminal(True)), mock.patch("builtins.input", side_effect=KeyboardInterrupt):
            self.assertEqual(tidy.command(self.k), (3, "\nNothing was deleted."))
        self.assertTrue(self.exists(f"work/{run_id}"))

    def test_ctrl_c_while_it_deletes_leaves_the_rest_for_the_next_time(self):
        first, second = self.run_with(1), self.run_with(2)
        self.copy(f"work/{first}")
        self.copy(f"work/{second}")
        with mock.patch.object(tidy, "_remove", side_effect=["", KeyboardInterrupt]):
            code, said = self.tidy(yes=True)
        self.assertEqual((code, said.splitlines()[-1]), (3, "It was stopped there. `sia tidy` deletes the rest."))
        self.assertIn("Deleted 1 folder for 1 Run, freeing 1 B.", said)

    def test_no_terminal_and_no_yes_lists_what_it_would_delete_deletes_nothing_and_exits_2(self):
        run_id = self.run_with(1)
        self.copies(run_id)
        code, said = self.tidy(tty=False)
        self.assertEqual(code, 2, said)
        self.asked.assert_not_called()
        self.assertIn(run_id, said)
        self.assertIn(f"work/{run_id}", said)
        self.assertIn("--yes", said)
        self.assertTrue(self.exists(f"work/{run_id}"))
        self.assertTrue(self.exists(f"run/{run_id}"))


class WhatStays(Case):
    def test_a_link_and_a_folder_without_a_record_stay(self):
        run_id = self.run_with(1)
        self.copies(run_id)
        outside = self.home / "outside"
        outside.mkdir()
        (outside / "keep.txt").write_text("keep", encoding="utf-8")
        os.symlink(outside, self.home / "work" / f"{run_id}-link")
        os.symlink(outside, self.home / "run" / f"{run_id}-link")
        self.copy("work/a-9999")
        self.copy("run/a-9999/001-implementer")
        code, said = self.tidy(yes=True)
        self.assertEqual(code, 0, said)
        self.assertTrue((self.home / "work" / f"{run_id}-link").is_symlink())
        self.assertTrue((self.home / "run" / f"{run_id}-link").is_symlink())
        self.assertTrue(self.exists("work/a-9999"))
        self.assertTrue(self.exists("run/a-9999"))
        self.assertEqual((outside / "keep.txt").read_text(encoding="utf-8"), "keep")

    def test_a_link_inside_a_deleted_folder_is_removed_as_a_link_and_not_followed(self):
        run_id = self.run_with(1)
        self.copy(f"work/{run_id}")
        outside = self.home / "outside"
        outside.mkdir()
        (outside / "keep.txt").write_text("keep", encoding="utf-8")
        os.symlink(outside, self.home / "work" / run_id / "to-outside")
        code, said = self.tidy(yes=True)
        self.assertEqual(code, 0, said)
        self.assertFalse(self.exists(f"work/{run_id}"))
        self.assertEqual((outside / "keep.txt").read_text(encoding="utf-8"), "keep")

    def test_a_folder_that_cannot_be_deleted_is_named_and_the_others_go(self):
        run_id = self.run_with(1)
        self.copies(run_id)
        runs_dir = self.home / "run"
        runs_dir.chmod(0o500)
        self.addCleanup(runs_dir.chmod, 0o700)
        code, said = self.tidy(yes=True)
        self.assertEqual(code, 1, said)
        self.assertTrue(self.exists(f"run/{run_id}"))
        self.assertIn(f"run/{run_id}", said)
        self.assertIn("Permission denied", said)
        self.assertFalse(self.exists(f"work/{run_id}"))
        self.assertFalse(self.exists(f"kernel/state/baselines/{run_id}"))

    def test_an_unreadable_parent_is_named_and_the_others_go(self):
        for parent in ("work", "run", "kernel/state/baselines"):
            with self.subTest(parent=parent):
                home = self.make_home()
                run_id = self.run_with(1)
                self.copies(run_id)
                (home / parent).chmod(0)
                try:
                    code, said = self.tidy(yes=True)
                finally:
                    (home / parent).chmod(0o700)
                self.assertEqual(code, 1, said)
                self.assertTrue(self.exists(f"{parent}/{run_id}"))
                self.assertIn(parent, said)
                self.assertIn("Permission denied", said)
                for other in ("work", "run", "kernel/state/baselines"):
                    if other != parent:
                        self.assertFalse(self.exists(f"{other}/{run_id}"), other)

    def test_an_unreadable_parent_with_nothing_else_to_delete_exits_1(self):
        run_id = self.run_with(1)
        self.copy(f"work/{run_id}")
        (self.home / "work").chmod(0)
        try:
            code, said = self.tidy(yes=True)
        finally:
            (self.home / "work").chmod(0o700)
        self.assertEqual(code, 1, said)
        self.assertIn("work", said)
        self.assertIn("Permission denied", said)
        self.assertTrue(self.exists(f"work/{run_id}"))


class ByItself(Case):
    """What the process of a Run does last of all (parallel.worker_main; through a real one: tests/test_clean_ended.py)."""

    def recorded(self) -> list[dict]:
        lines = (self.k.kernel_dir / "records" / "events.jsonl").read_text(encoding="utf-8").splitlines()
        return [e for e in map(json.loads, lines) if e["event"] == "old_copies_deleted"]

    def test_it_deletes_what_the_command_would_and_records_how_much(self):
        old, lately = self.run_with(1, days=14.1), self.run_with(2, days=13.9)
        failed = self.run_with(3, status="failed", days=30)
        for run_id in (old, lately, failed):
            self.copies(run_id)
        tidy.by_itself(self.k)
        for folder in ("work", "run", "kernel/state/baselines"):
            self.assertFalse(self.exists(f"{folder}/{old}"), folder)
            for run_id in (lately, failed):
                self.assertTrue(self.exists(f"{folder}/{run_id}"), f"{folder}/{run_id}")
        for kept in (f"work/{old}-before-123", f"kernel/runs/{old}", f"kernel/state/attempts/{old}.json"):
            self.assertTrue(self.exists(kept), kept)
        [event] = self.recorded()
        self.assertEqual([event[x] for x in ("runs", "folders", "freed_bytes", "stayed")], [1, 5, 5, []])
        tidy.by_itself(self.k)
        self.assertEqual(self.recorded(), [event], "nothing was left to delete, so there is nothing to record")

    def test_a_stop_ends_it_before_the_next_folder_and_the_next_time_deletes_the_rest(self):
        first, second = self.run_with(1), self.run_with(2)
        self.copy(f"work/{first}")
        self.copy(f"work/{second}")
        with mock.patch.object(Kernel, "stop_requested", side_effect=[False, True]):
            tidy.by_itself(self.k)
        self.assertEqual([self.exists(f"work/{x}") for x in (first, second)], [False, True])
        tidy.by_itself(self.k)
        self.assertFalse(self.exists(f"work/{second}"))

    def test_it_does_not_hold_up_the_next_order_for_long(self):
        run_id = self.run_with(1)
        self.copy(f"work/{run_id}")
        with mock.patch.object(tidy, "AT_MOST_SECONDS", -1):
            tidy.by_itself(self.k)
        self.assertTrue(self.exists(f"work/{run_id}"), "its time was up")

    def test_what_cannot_be_deleted_is_recorded_and_the_others_go(self):
        run_id = self.run_with(1)
        self.copies(run_id)
        for folder, mode in (("run", 0o500), ("kernel/state/baselines", 0)):
            (self.home / folder).chmod(mode)
            self.addCleanup((self.home / folder).chmod, 0o700)
        tidy.by_itself(self.k)
        [event] = self.recorded()
        self.assertEqual((event["folders"], len(event["stayed"])), (2, 2))
        self.assertRegex(event["stayed"][0], r"^kernel/state/baselines: Permission denied")
        self.assertRegex(event["stayed"][1], rf"^run/{run_id}: .*Permission denied")
        self.assertFalse(self.exists(f"work/{run_id}"))

    def test_what_another_process_has_just_deleted_is_nothing_to_record(self):
        self.copy(f"work/{self.run_with(1)}")
        with mock.patch.object(tidy, "_remove", return_value=None):
            tidy.by_itself(self.k)
        self.assertEqual(self.recorded(), [])

    def test_whatever_goes_wrong_is_recorded_and_not_raised(self):
        run_id = self.run_with(1)
        self.copies(run_id)
        with mock.patch.object(self.k.runs, "all", side_effect=OSError("a broken record")):
            tidy.by_itself(self.k)
        self.assertEqual([e["stayed"] for e in self.recorded()], [["OSError('a broken record')"]])
        self.assertTrue(self.exists(f"work/{run_id}"))
        with mock.patch.object(self.k.record, "event", side_effect=OSError("no room")):
            tidy.by_itself(self.k)
        self.assertFalse(self.exists(f"work/{run_id}"))


class TheCommandLine(Case):
    def test_sia_tidy_days_yes_deletes_through_the_command_line(self):
        run_id = self.run_with(1, days=3)
        self.copies(run_id)
        out = io.StringIO()
        with contextlib.redirect_stdout(out), mock.patch.object(tidy.sys, "stdin", Terminal(False)):
            code = cli.main(["--home", str(self.home), "tidy", "--days", "1", "--yes"])
        self.assertEqual(code, 0, out.getvalue())
        self.assertFalse(self.exists(f"work/{run_id}"))
        self.assertIn(run_id, out.getvalue())


if __name__ == "__main__":
    unittest.main()
