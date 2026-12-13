"""Instructions that Order #828 must leave byte-for-byte unchanged: python3 -m sia.tests.gen_unchanged_instructions

unchanged_instructions.json holds what decide() answers, prompt included, for Orders with the kernel-line label
(SIA's own and a project's), for a Line package, and for every packaged Line definition. It was written by
running this file on the commit before #828 ("基线"). test_unchanged_instructions.py rebuilds it and compares.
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
BODY = "验收：示例\n远程检查：mac-suite\n取自 #12"
KERNEL_LINE = {"number": 610, "title": "改内核", "body": BODY, "labels": ["kernel-line"]}
KERNEL_LINE_BUG = {"number": 611, "title": "修内核", "body": BODY, "labels": [{"name": "kernel-line"}, {"name": "bug"}]}
REPRO = {"check": "python3 -m unittest x", "before": "FAIL: test_x", "after": "OK"}
HANDOFF = gen.call(IMPL, {"handoff": "review", "repro": REPRO})
COPY = gen.kernel("review_copy", "review-copy")
FAIL = gen.call(REV, {"verdict": "fail", "report": "漏了边界"}, step="review")
PASS = gen.review("pass")


def histories() -> dict:
    """One history per kind of turn the default Line sends."""
    refix = {**HANDOFF, "step": "fix"}
    return {
        "builder-first": [],
        "reviewer-first": [HANDOFF, COPY],
        "re-review": [HANDOFF, COPY, FAIL, refix, COPY],
        "fix": [HANDOFF, COPY, FAIL],
        "pass": [HANDOFF, COPY, PASS],
        "idle": [gen.call(IMPL, {})],
        "skill-refused": [gen.call(IMPL, {"skill": "retro"})],
        "kernel-reply": [gen.call(IMPL, gen.REQUESTS["submit_spec"]), gen.kernel("submit_spec", "submit-spec", False)],
        "short-amend": [gen.call(IMPL, {"amend": {"body": "", "reason": "r"}})],
        "note-rewrite": [HANDOFF, COPY, gen.call(REV, {"verdict": "pass", "report": "好"}, step="review")],
        "reviewer-amend-with-verdict": [HANDOFF, COPY, gen.call(
            REV, {"verdict": "pass", "amend": {"body": "新", "reason": "因"}}, step="review")],
        "wrapup-ok": [HANDOFF, COPY, PASS, gen.call(IMPL, {"done": "做完了"})],
        "wrapup-gave-up": [HANDOFF, COPY, FAIL, gen.call(IMPL, {"give_up": "做不了"}, step="fix")],
        "wrapup-limit": [e for _ in range(workflow.MAX_RETURNS + 1) for e in (HANDOFF, COPY, FAIL)],
    }


def default_line_cases() -> dict:
    out = {}
    for iname, item in (("kernel-line", KERNEL_LINE), ("kernel-line-bug", KERNEL_LINE_BUG)):
        for tname, extra in (("sia", {}), ("project", {"project": PROJECT})):
            for hname, h in histories().items():
                msg = {"mode": "work", "request": "加一条命令", "item": item, "history": h, **extra}
                out[f"default/{tname}/{iname}/{hname}"] = workflow.decide(msg)
    return out


def line_package_cases() -> dict:
    out = {}
    passed = pkg.ent(REV, "check-it", {"verdict": "pass", "report": "好", "change_note": pkg.GOOD_NOTE})
    bad = pkg.ent(REV, "check-it", {"verdict": "pass", "report": "好", "change_note": pkg.BAD_NOTE})
    steps = {
        "first": [],
        "second-station": [pkg.ANALYZED],
        "review": [pkg.ANALYZED, pkg.TRANSPILED, pkg.kern()],
        "returned": [pkg.ANALYZED, pkg.TRANSPILED, pkg.kern(), pkg.FAIL],
        "re-review": [pkg.ANALYZED, pkg.TRANSPILED, pkg.kern(), pkg.FAIL, pkg.TRANSPILED, pkg.kern()],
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
        "kernel-line-rule/implementer": workflow.KERNEL_LINE_TEST_RULE[IMPL],
        "kernel-line-rule/reviewer": workflow.KERNEL_LINE_TEST_RULE[REV],
    }


def build() -> dict:
    return {**default_line_cases(), **line_package_cases(), **definition_cases(), **constants()}


if __name__ == "__main__":
    FILE.write_text(gen.dumps(build()), encoding="utf-8")
    print(f"{len(build())} cases")
