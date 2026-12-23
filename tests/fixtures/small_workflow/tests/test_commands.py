"""Checks of the entry of SIA's own commands (sia/commands.py).

It runs the entry as the Kernel does: a separate Python process that reads JSON on standard input; the checks look at
standard output and the exit code.
The Kernel runs these checks in the sandbox before it swaps a version, so a candidate with a broken entry is not
swapped in.
"""

import json
import subprocess
import sys
import unittest
from pathlib import Path

TOP = Path(__file__).resolve().parent.parent.parent

VERSIONS = [{"version": 1, "installed_at": "2026-01-01T00:00:00+08:00", "summary": "seed version",
             "cost_usd": "0", "current": True}]


def run_entry(*argv, data=None):
    """Run the entry the way the Kernel does. data defaults to what the Kernel gives a command that needs none."""
    message = {"protocol": 1, "argv": list(argv), "data": {"versions": VERSIONS} if data is None else data}
    return subprocess.run([sys.executable, "-I", "-c",
                           "import runpy, sys; sys.path.insert(0, sys.argv[1]); "
                           "runpy.run_module('sia.commands', run_name='__main__')", str(TOP)],
                          input=json.dumps(message, ensure_ascii=False), capture_output=True,
                          text=True, timeout=60)


class Entry(unittest.TestCase):
    def test_unknown_command_is_explained_plainly_and_exits_nonzero(self):
        r = run_entry("no-such-command", "argument")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("There is no command \"no-such-command\"", r.stdout)
        self.assertIn("sia --help", r.stdout)
        self.assertEqual(r.stderr, "")

    def test_ping_prints_pong_and_exits_zero(self):
        r = run_entry("ping")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(r.stdout, "pong\n")
        self.assertEqual(r.stderr, "")

    def test_every_registered_command_runs_and_exits_cleanly(self):
        from sia import commands
        for name in commands.COMMANDS:
            with self.subTest(command=name):
                r = run_entry(name)
                self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
                self.assertEqual(r.stderr, "")


if __name__ == "__main__":
    unittest.main()
