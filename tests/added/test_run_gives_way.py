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
PROBE = ("import os; print('NICE', os.getpriority(os.PRIO_PROCESS, 0), "
         "os.getpriority(os.PRIO_PROCESS, os.getppid()))")

# The dispatcher process: the sandbox command line is replaced for itself and for the Run's supervisor it starts.
DISPATCHER = '''
import os, sys
sys.path.insert(0, sys.argv[1])
from kernel import launcher, parallel, survivors
launcher.sandboxed_argv = lambda inst, argv, *rest, **named: list(argv)
survivors.blind = lambda home: ""
survivors.clear = lambda attempt_dir: (0, 0)
print("DISPATCHER_NICE", os.getpriority(os.PRIO_PROCESS, 0), flush=True)
parallel.WORKER_BOOT = (
    "import sys; sys.path.insert(0, sys.argv[1]); from kernel import launcher, survivors; "
    "launcher.sandboxed_argv = lambda inst, argv, *rest, **named: list(argv); "
    "survivors.blind = lambda home: ''; survivors.clear = lambda attempt_dir: (0, 0); "
    "from kernel import parallel; sys.exit(parallel.worker_main(*sys.argv[2:]))")
from kernel.supervisor import Kernel
code, text = parallel.serve(Kernel(sys.argv[2]), until_idle=True)
print("SERVE_EXIT", code, flush=True)
print("DISPATCHER_NICE_END", os.getpriority(os.PRIO_PROCESS, 0), flush=True)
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

    def nice_in(self, stdout: str, label: str) -> int:
        found = re.findall(rf"^{label} (\d+)$", stdout, re.M)
        self.assertTrue(found, stdout)
        return int(found[-1])

    def test_the_agents_program_runs_10_higher_than_the_dispatcher_and_the_dispatcher_keeps_its_priority(self):
        before = os.getpriority(os.PRIO_PROCESS, 0)
        proc = subprocess.run([sys.executable, "-c", DISPATCHER, str(REPO), str(self.home)],
                              capture_output=True, text=True, timeout=300)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertNotIn("Traceback", proc.stdout + proc.stderr)
        self.assertIn("SERVE_EXIT 0", proc.stdout)
        dispatcher = self.nice_in(proc.stdout, "DISPATCHER_NICE")
        self.assertEqual(dispatcher, before, "the dispatcher must keep the priority it had")
        self.assertEqual(self.nice_in(proc.stdout, "DISPATCHER_NICE_END"), before)

        calls = list((self.home / "work").glob("*/impl/.sia/fake-calls.jsonl"))
        self.assertEqual(len(calls), 1)
        ran = [r for line in calls[0].read_text().splitlines() for r in (json.loads(line).get("ran") or [])]
        self.assertEqual(len(ran), 1, calls[0].read_text())
        match = re.search(r"NICE (\d+) (\d+)", ran[0]["tail"])
        self.assertTrue(match, ran[0])
        agent_nice, parent_nice = int(match.group(1)), int(match.group(2))
        self.assertEqual(agent_nice, dispatcher + 10, "the program of the agent in a Run runs at nice + 10")
        self.assertEqual(parent_nice, dispatcher + 10)


if __name__ == "__main__":
    unittest.main()
