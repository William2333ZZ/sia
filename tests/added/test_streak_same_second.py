"""Counting failures in a row (#766): before or after the unpause is told by the order in the delivery record, not by times that go only to the second."""
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from kernel import gates

T0 = "2026-01-01T00:00:00Z"
T1 = "2026-01-01T00:00:01Z"
T2 = "2026-01-01T00:00:02Z"


class SameSecond(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.k = SimpleNamespace(kernel_dir=Path(tmp.name))
        (self.k.kernel_dir / "records").mkdir()
        (self.k.kernel_dir / "state").mkdir()
        self.attempts = []
        self.lines = []

    def ended(self, time: str, status: str = "failed", program: str = "fake") -> int:
        number = len(self.attempts) + 1
        self.attempts.append({"id": f"a-{number:04d}", "number": number, "programs": {"implementer": program}})
        self.lines.append({"time": time, "event": "attempt_ended", "attempt": f"a-{number:04d}", "status": status})
        return number

    def installed(self, number: int, time: str) -> None:
        self.lines.append({"time": time, "event": "version_installed", "attempt": f"a-{number:04d}"})

    def unpaused(self, time: str, program: str = "fake", event: bool = True) -> None:
        f = self.k.kernel_dir / "state" / "gates.json"
        data = json.loads(f.read_text()) if f.is_file() else {"cleared": {}}
        data["cleared"][program] = time
        f.write_text(json.dumps(data))
        if event:
            self.lines.append({"time": time, "event": "dispatch_unpaused", "attempt": None, "program": program})

    def streak(self, n: int = 1) -> dict:
        text = "".join(json.dumps(x) + "\n" for x in self.lines)
        (self.k.kernel_dir / "records" / "events.jsonl").write_text(text)
        return gates.failure_streak(self.k, n, self.attempts)

    def test_a_failure_in_the_same_second_as_the_unpause_but_after_it_is_counted(self):
        self.ended(T0)
        self.assertEqual(self.streak(), {"fake": [1]})
        self.unpaused(T1)
        self.assertEqual(self.streak(), {})
        self.ended(T1)
        self.assertEqual(self.streak(), {"fake": [2]})

    def test_a_failure_in_the_same_second_as_the_unpause_but_before_it_is_not_counted(self):
        self.ended(T1)
        self.unpaused(T1)
        self.assertEqual(self.streak(), {})

    def test_a_failure_after_the_unpause_counts_even_when_the_clock_went_backwards(self):
        self.ended(T1)
        self.unpaused(T2)
        self.ended(T0)
        self.assertEqual(self.streak(), {"fake": [2]})

    def test_only_runs_after_the_latest_unpause_count_and_each_program_has_its_own(self):
        self.ended(T0)
        self.unpaused(T0)
        self.ended(T0)
        self.ended(T0, program="fake-codex")
        self.unpaused(T0)
        self.ended(T0)
        self.assertEqual(self.streak(2), {})
        self.assertEqual(self.streak(1), {"fake": [4], "fake-codex": [3]})
        self.ended(T0)
        self.assertEqual(self.streak(2), {"fake": [4, 5]})

    def test_a_success_after_the_unpause_still_breaks_the_streak(self):
        self.ended(T0)
        self.unpaused(T1)
        self.ended(T1)
        self.installed(self.ended(T1, "succeeded"), T1)
        self.assertEqual(self.streak(), {})

    def test_a_cleared_time_without_its_unpause_event_does_not_restart_the_count(self):
        # #775: the count restarts at the dispatch_unpaused event alone; an unpause writes it before gates.json.
        self.ended(T0)
        self.unpaused(T1, event=False)
        self.assertEqual(self.streak(), {"fake": [1]})


if __name__ == "__main__":
    unittest.main()
