"""A Run that ended before the picking gate reopened (#779): told by the order in the delivery record, not by times that go only to the second."""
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
        self.count = 0
        self.lines = []

    def ended(self, time: str) -> str:
        self.count += 1
        run = f"a-{self.count:04d}"
        self.lines.append({"time": time, "event": "attempt_ended", "attempt": run, "status": "failed"})
        return run

    def unpaused(self, time: str, name: str = gates.PICKING, event: bool = True) -> None:
        f = self.k.kernel_dir / "state" / "gates.json"
        data = json.loads(f.read_text()) if f.is_file() else {"cleared": {}}
        data["cleared"][name] = time
        f.write_text(json.dumps(data))
        if event:
            self.lines.append({"time": time, "event": "dispatch_unpaused", "attempt": None, "program": name})

    def old(self) -> set:
        text = "".join(json.dumps(x) + "\n" for x in self.lines)
        (self.k.kernel_dir / "records" / "events.jsonl").write_text(text)
        return gates.ended_before_clear(self.k, gates.PICKING)

    def test_a_run_that_ended_in_the_same_second_as_the_unpause_but_after_it_still_counts(self):
        before = self.ended(T1)
        self.unpaused(T1)
        self.ended(T1)
        self.assertEqual(self.old(), {before})

    def test_a_run_that_ended_after_the_unpause_counts_even_when_the_clock_went_backwards(self):
        before = self.ended(T1)
        self.unpaused(T2)
        self.ended(T0)
        self.assertEqual(self.old(), {before})

    def test_only_the_latest_unpause_of_this_gate_decides(self):
        first = self.ended(T0)
        self.unpaused(T0)
        second = self.ended(T0)
        self.unpaused(T0)
        self.ended(T0)
        self.unpaused(T0, name="fake")
        self.assertEqual(self.old(), {first, second})

    def test_never_unpaused_drops_nothing(self):
        self.ended(T0)
        self.unpaused(T1, name="fake")
        self.assertEqual(self.old(), set())

    def test_without_an_unpause_event_in_the_record_the_cleared_time_decides_as_before(self):
        first = self.ended(T0)
        second = self.ended(T1)
        self.unpaused(T1, event=False)
        self.ended(T2)
        self.assertEqual(self.old(), {first, second})


if __name__ == "__main__":
    unittest.main()
