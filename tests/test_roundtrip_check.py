"""The "there and back again" check (ADR-0023 point 6; kernel/roundtrip_check.py). A fake agent and a fake GitHub, no money spent.

Rerun with one command: python3 -m unittest tests.test_roundtrip_check -v
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from kernel import roundtrip_check

REPO = Path(__file__).resolve().parent.parent

# A new Kernel with "a different way of writing state": it reads and writes fine itself, but the Run state it stores
# has one more wrapper, which the old Kernel cannot read.
# It wraps the real Kernel: unwrap on the way in, wrap again on the way out. It depends not on how the Kernel writes inside, only on where the state files are.
WRAPPER = '''#!/usr/bin/env python3
import json, pathlib, subprocess, sys
home = pathlib.Path(sys.argv[sys.argv.index("--home") + 1])
attempts = home / "kernel" / "state" / "attempts"
for f in attempts.glob("*.json"):
    data = json.loads(f.read_text())
    if "v2" in data:
        f.write_text(json.dumps(data["v2"]))
code = subprocess.run([sys.executable, {real!r}, *sys.argv[1:]]).returncode
for f in attempts.glob("*.json"):
    f.write_text(json.dumps({{"v2": json.loads(f.read_text())}}))
sys.exit(code)
'''


class RoundTrip(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(os.path.realpath(tempfile.mkdtemp(prefix="sia-rt-")))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def test_a_kernel_round_trips_with_itself_from_the_command_line(self):
        r = subprocess.run([sys.executable, "-m", "kernel.roundtrip_check", "--old", str(REPO), "--new", str(REPO)],
                           capture_output=True, text=True, cwd=REPO, timeout=900)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("Passed", r.stdout)

    def test_a_new_kernel_whose_state_the_old_one_cannot_read_is_caught_on_the_way_back(self):
        new = self.tmp / "new"
        (new / "bin").mkdir(parents=True)
        (new / "bin" / "sia").write_text(WRAPPER.format(real=str(REPO / "bin" / "sia")))
        problems = roundtrip_check.check(REPO, new)
        self.assertEqual(len(problems), 1, problems)
        self.assertIn("step 3", problems[0])
        self.assertIn("back to the old Kernel", problems[0])

    def test_a_different_state_format_is_reported(self):
        new = self.tmp / "new"
        shutil.copytree(REPO / "kernel", new / "kernel", ignore=shutil.ignore_patterns("__pycache__", "vendor"))
        shutil.copytree(REPO / "bin", new / "bin")
        f = new / "kernel" / "kernels.py"
        text = f.read_text()
        self.assertIn("\nSTATE_FORMAT = 1\n", text)
        f.write_text(text.replace("\nSTATE_FORMAT = 1\n", "\nSTATE_FORMAT = 2\n"))
        (new / "bin" / "sia").write_text("#!/usr/bin/env python3\nimport sys\nsys.exit(7)\n")
        problems = roundtrip_check.check(REPO, new)
        self.assertIn("state formats differ", problems[0])
        self.assertIn("step 2", problems[1])

    def test_something_that_is_not_a_kernel_is_refused(self):
        self.assertIn("does not look like a Kernel", roundtrip_check.check(REPO, self.tmp)[0])


if __name__ == "__main__":
    unittest.main()
