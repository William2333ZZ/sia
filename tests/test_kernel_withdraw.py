"""kernel_flow.catch_up in each round of the dispatch process: a candidate waiting for approval is withdrawn only when its Run has really ended.

a-0362 (2026-12-11): two seconds after the candidate was handed in it was withdrawn and its stored tree deleted, and
then the same Run was refused because "the candidate is gone".
The cause: as the working part wrapped up, the Run's status was succeeded and its phase kernel_verify (still handing in the candidate and opening the PR),
and catch_up looked only at the status, so it took the Run as "already ended".

Rerun with one command: python3 -m unittest tests.test_kernel_withdraw -v
"""

from __future__ import annotations

import shutil
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from kernel import kernel_approval, kernel_flow, kernel_gate


class Withdraw(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(tempfile.mkdtemp(prefix="sia-kwd-"))
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)
        (self.root / "records").mkdir()
        (self.root / "records" / "events.jsonl").write_text("")
        self.events, self.runs = [], []
        self.k = SimpleNamespace(kernel_dir=self.root, runs=SimpleNamespace(current=lambda also: self.runs),
                                 record=SimpleNamespace(event=lambda name, run, **kw: self.events.append((name, run, kw))))
        self.dm = SimpleNamespace(report=lambda text: None)
        self.d = kernel_gate.state_dir(self.k)

    def pending(self, run: str = "a-0001", **state) -> Path:
        if state:
            self.runs.append({"id": run, "kind": kernel_flow.KIND, "kernel_line": {}, **state})
        tree = kernel_gate.candidate(self.k, {"id": run})
        tree.mkdir(parents=True)
        (tree / "f.py").write_text("X = 1\n")
        kernel_approval.submit(self.d, run=run, fingerprint="ab" * 32, summary="s", evidence={})
        return tree

    def still_waiting(self) -> list[str]:
        return [p["run"] for p in kernel_approval.pending(self.d)]

    def test_a_run_between_finishing_its_work_and_waiting_keeps_its_candidate(self):
        # The moment of a-0362: the working part has just wrapped up, and the worker is handing in the candidate and opening the PR
        tree = self.pending(status="succeeded", phase="kernel_verify")
        kernel_flow.catch_up(self.k, self.dm)
        self.assertEqual(self.still_waiting(), ["a-0001"])
        self.assertTrue(tree.is_dir())
        self.assertEqual(self.events, [])

    def test_a_run_that_is_waiting_running_or_stopped_keeps_its_candidate(self):
        for i, status in enumerate(("waiting", "running", "stopped", "limit_reached")):
            self.pending(f"a-000{i}", status=status, phase="kernel_waiting")
        kernel_flow.catch_up(self.k, self.dm)
        self.assertEqual(len(self.still_waiting()), 4)

    def test_a_run_that_cannot_be_found_is_not_taken_as_ended(self):
        tree = self.pending()
        kernel_flow.catch_up(self.k, self.dm)
        self.assertEqual(self.still_waiting(), ["a-0001"])
        self.assertTrue(tree.is_dir())

    def test_an_ended_run_is_withdrawn_and_the_event_says_why(self):
        for i, (status, phase) in enumerate((("abandoned", "kernel_waiting"), ("failed", "done"), ("succeeded", "done"))):
            tree = self.pending(f"a-000{i}", status=status, phase=phase)
        kernel_flow.catch_up(self.k, self.dm)
        self.assertEqual(self.still_waiting(), [])
        self.assertFalse(tree.exists())
        got = {run: kw for name, run, kw in self.events if name == "kernel_candidate_withdrawn"}
        self.assertEqual(sorted(got), ["a-0000", "a-0001", "a-0002"])
        self.assertIn("abandoned", got["a-0000"]["reason"])
        self.assertEqual(got["a-0000"]["status"], "abandoned")
        self.assertEqual(got["a-0000"]["fingerprint"], "ab" * 6)


if __name__ == "__main__":
    unittest.main()
