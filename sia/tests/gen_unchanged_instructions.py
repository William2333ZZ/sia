"""Instructions that Orders #828 and #897 must leave byte-for-byte unchanged: python3 -m sia.tests.gen_unchanged_instructions

unchanged_instructions.json holds what decide() answers, prompt included, for the turns of a Line package that
come after a station's first instruction and for every packaged Line definition, and the two role briefs. It was written by running this file on the commit before #828.
test_unchanged_instructions.py rebuilds it and compares.
To check the file itself, copy this script into a checkout of that commit, run it there, and diff the output.
This script only calls what both versions have.
"""

from __future__ import annotations

import json
import tempfile
from pathlib import Path

from sia import definition, workflow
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


def definition_cases() -> dict:
    """The first instruction of every packaged Line, for a bare request and for an Order."""
    out = {}
    folder = HERE.parent / "definitions"
    for path in sorted(p for p in folder.glob("*.json") if not p.name.endswith(".roles.json")):
        defn = definition.load(str(path))
        for iname, item in (("request", None), ("order", gen.ITEM)):
            msg = {"mode": "work", "request": "比较两种做法", "item": item, "history": []}
            out[f"definition/{path.stem}/{iname}"] = workflow.decide(msg, defn)
    return out


def constants() -> dict:
    return {
        "role-brief/implementer": workflow.ROLE_BRIEF[IMPL],
        "role-brief/reviewer": workflow.ROLE_BRIEF[REV],
    }


def build() -> dict:
    return {**line_package_cases(), **definition_cases(), **constants()}


if __name__ == "__main__":
    FILE.write_text(gen.dumps(build()), encoding="utf-8")
    print(f"{len(build())} cases")
