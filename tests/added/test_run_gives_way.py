"""What a Run does gives way to the other programs on the computer (Order #1215).

`worker_main` raises its own nice value by 10 before it does anything else, and everything a Run starts inherits it.
The dispatcher (`sia serve`) keeps its own priority. Here a made-up agent (the fake adapter) works in a Run started by
a real `serve` loop in another process; the agent program reads its own nice value and its parent's, and the test
compares them with the dispatcher's.

No sandbox can start inside the outer sandbox, so the sandbox command line is replaced by the plain one in both
processes. No network, no login, no instance.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from kernel.github_channel import FakeGitHub
from kernel.supervisor import Kernel

REPO = Path(__file__).resolve().parents[2]
SMALL_WORKFLOW = REPO / "tests" / "fixtures" / "small_workflow"
LIMITS = {"per_attempt_usd": 5.0, "per_attempt_minutes": 10, "total_usd": 50.0}
LAST = 20 if sys.platform == "darwin" else 19  # no process has a higher nice value
PROBE = ("import os; print('NICE', os.getpriority(os.PRIO_PROCESS, 0), "
         "os.getpriority(os.PRIO_PROCESS, os.getppid()))")

# The dispatcher process: the sandbox command line is replaced for itself and for the Run's supervisor it starts.
DISPATCHER = '''
import os, sys
sys.path.insert(0, sys.argv[1])
os.setpriority(os.PRIO_PROCESS, 0, int(sys.argv[3]))
from kernel import launcher, parallel, survivors
launcher.sandboxed_argv = lambda inst, argv, *rest, **named: list(argv)
survivors.blind = lambda home: ""
survivors.clear = lambda attempt_dir: (0, 0)
parallel.WORKER_BOOT = (
    "import sys; sys.path.insert(0, sys.argv[1]); from kernel import launcher, survivors; "
    "launcher.sandboxed_argv = lambda inst, argv, *rest, **named: list(argv); "
    "survivors.blind = lambda home: ''; survivors.clear = lambda attempt_dir: (0, 0); "
    "from kernel import parallel; sys.exit(parallel.worker_main(*sys.argv[2:]))")
from kernel.supervisor import Kernel
code, text = parallel.serve(Kernel(sys.argv[2]), until_idle=True)
print("SERVE_EXIT", code, flush=True)
print("DISPATCHER_NICE", os.getpriority(os.PRIO_PROCESS, 0), flush=True)
'''


class RunGivesWay(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(os.path.realpath(tempfile.mkdtemp(prefix="sia-nice-")))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.home = self.tmp / "home"
        kernel = self.home / "kernel"
        kernel.mkdir(parents=True)
        cfg = {
            "limits": LIMITS,
            "sia_code_dir": str(SMALL_WORKFLOW),
            "agent": {"adapter": "fake", "behaviors": {
                "implementer": {"turns": [
                    {"run": [[sys.executable, "-c", PROBE]], "result": {"give_up": "the test's Run ends here"}}]},
                "reviewer": {"turns": [{"result": {"done": True}}]}}},
            "github": {"kind": "fake"},
            "decision_maker": {"kind": "fake"},
        }
        (kernel / "config.json").write_text(json.dumps(cfg, ensure_ascii=False))
        gh = FakeGitHub(kernel / "state" / "fake-github.json")
        n = gh.create_issue("Add a feature", "Acceptance: it works.")
        code, said = Kernel(self.home).approve([str(n)])
        self.assertEqual(code, 0, said)

    def run_from(self, start: int) -> tuple[int, int]:
        """The nice values of the agent's program and of its parent in a Run whose dispatcher has this one, and keeps it."""
        proc = subprocess.run([sys.executable, "-c", DISPATCHER, str(REPO), str(self.home), str(start)],
                              capture_output=True, text=True, timeout=300)
        said = proc.stdout + proc.stderr
        self.assertEqual(proc.returncode, 0, said)
        self.assertNotIn("Traceback", said)
        self.assertIn(f"SERVE_EXIT 0\nDISPATCHER_NICE {start}\n", proc.stdout, "the dispatcher keeps the priority it had")
        calls = list((self.home / "work").glob("*/impl/.sia/fake-calls.jsonl"))
        self.assertEqual(len(calls), 1)
        ran = [r for line in calls[0].read_text().splitlines() for r in (json.loads(line).get("ran") or [])]
        self.assertEqual(len(ran), 1, calls[0].read_text())
        match = re.search(r"NICE (\d+) (\d+)", ran[0]["tail"])
        self.assertTrue(match, ran[0])
        return int(match[1]), int(match[2])

    def test_what_a_run_starts_has_a_nice_value_10_higher_than_the_dispatcher(self):
        # The checks of a Kernel change are in a Run themselves, so this test may begin at 10 or more
        start = os.getpriority(os.PRIO_PROCESS, 0)
        self.assertEqual(self.run_from(start), (min(start + 10, LAST),) * 2)

    def test_a_run_works_too_when_the_dispatcher_has_the_last_place_already(self):
        self.assertEqual(self.run_from(LAST), (LAST, LAST))


if __name__ == "__main__":
    unittest.main()
