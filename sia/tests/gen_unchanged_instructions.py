"""Instructions that Orders #828 and #897 must leave byte-for-byte unchanged: python3 -m sia.tests.gen_unchanged_instructions

unchanged_instructions.json holds what decide() answers, prompt included, for the turns of a Line package that
come after a station's first instruction. It was written by running this file on the commit before #828.
test_unchanged_instructions.py rebuilds it and compares.
To check the file itself, copy this script into a checkout of that commit, run it there, and diff the output.
This script only calls what both versions have.
"""

from __future__ import annotations

import tempfile
from pathlib import Path

from sia import workflow
from sia.tests import gen_decide_golden as gen
from sia.tests import test_line_package as pkg

HERE = Path(__file__).resolve().parent
FILE = HERE / "unchanged_instructions.json"
IMPL, REV = workflow.IMPLEMENTER, workflow.REVIEWER
PROJECT = {"name": "front", "repo": "someone/sia-front", "branch": "main",
           "check": ["npm", "test"], "check_text": "npm test", "empty": False}


def line_package_cases() -> dict:
    out = {}
    passed = pkg.ent(REV, "check-it", {"verdict": "pass", "report": "好", "change_note": pkg.GOOD_NOTE})
    bad = pkg.ent(REV, "check-it", {"verdict": "pass", "report": "好", "change_note": pkg.BAD_NOTE})
    steps = {
        "note-rewrite": [pkg.ANALYZED, pkg.TRANSPILED, pkg.kern(), bad],
        "wrapup": [pkg.ANALYZED, pkg.TRANSPILED, pkg.kern(), passed],
    }
    with tempfile.TemporaryDirectory() as root:
        d = pkg.make_pkg(root)
        for name, h in steps.items():
            msg = {"mode": "work", "request": "r", "item": pkg.ITEM, "project": PROJECT, "history": h,
                   "line": {"name": "demo-line", "dir": str(d)}}
            out[f"line-package/{name}"] = workflow.decide(msg)
    return out


def build() -> dict:
    return line_package_cases()


if __name__ == "__main__":
    FILE.write_text(gen.dumps(build()), encoding="utf-8")
    print(f"{len(build())} cases")
