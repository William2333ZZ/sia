"""A new home, made the way a stranger makes one, does what the README offers: a project's own Line runs its Stations,
SIA picks its own work and its draft is judged, and SIA's own part changes, rolls back and changes again.

Only the agents are scripted. The rest is what `sia init` gives: the seed (kernel/seed.json), its Workflow, its prompts
and its own checks. When a newly taken seed breaks one of these, this file says so before a release does.

python3 -m unittest tests.test_fresh_home -v
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from kernel import demo, picking, roundtrip_check

REPO = Path(__file__).resolve().parent.parent
CHECK = f"{sys.executable} -m unittest"
LINE = {"definition.json": {
            "name": "page-port", "purpose": "Plan one page, build it, review it against the plan.",
            "nodes": [
                {"id": "plan", "kind": "agent", "station": "page-plan", "role": "planner", "seat": "implementer",
                 "produces": ["analysis"]},
                {"id": "build", "kind": "agent", "station": "page-build", "role": "builder", "seat": "implementer",
                 "needs": ["plan"], "produces": ["work_product"]},
                {"id": "review-copy", "kind": "gate", "op": "review_copy", "role": "implementer", "needs": ["build"]},
                {"id": "review", "kind": "agent", "station": "page-review", "role": "reviewer", "seat": "reviewer",
                 "needs": ["review-copy"], "reject_to": "build", "max_reworks": 2}]},
        "definition.roles.json": {"roles": [
            {"name": "planner", "prompt": "PLANNER: list what the page needs in docs/plan.md."},
            {"name": "builder", "prompt": "BUILDER: build what the plan lists."},
            {"name": "reviewer", "prompt": "REVIEWER: check the code against the plan."}]},
        **{f"stations/{name}.json": {
            "name": name, "purpose": purpose, "criteria": [criterion], "runner": "agent",
            "agents": [{"role": role, "skills": []}], "inputs": inputs, "outputs": outputs, **more}
           for name, purpose, criterion, role, inputs, outputs, more in (
            ("page-plan", "List what the page needs.", "Every feature is listed", "planner", ["request"],
             ["request", "analysis"], {}),
            ("page-build", "Build the page.", "Every line of the plan is built", "builder", ["request", "analysis"],
             ["analysis", "work_product"], {}),
            ("page-review", "Review the page.", "Every line of the plan was checked", "reviewer",
             ["analysis", "work_product"], ["work_product", "verdict"], {"reviews": True}))}}


# What the seed asks its agents to write, in its own words, so a seed in other words needs no change here.

def delivery_note() -> str:
    """The note at the end of a project's own Line."""
    asked = json.loads((REPO / "sia/targets/project.json").read_text())["note"]["sections"]
    return "\n".join(f"## {s}\npython3 app.py --version prints 1.0\n" for s in asked)


def picking_rule(pattern: str) -> str:
    """A phrase that docs/agents/picking-work.md tells the picking agent to copy into its draft."""
    return re.search(pattern, (REPO / "docs/agents/picking-work.md").read_text()).group(1)


class Case(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory(dir="/tmp")  # a home's path may only be so long (model_login.no_room)
        self.addCleanup(tmp.cleanup)
        self.root = Path(os.path.realpath(tmp.name))
        self.home = self.root / "sia-home"
        self.sia("init", str(self.home), "--minutes", "60")

    def sia(self, *argv: str, expect: int = 0) -> str:
        r = subprocess.run([sys.executable, str(REPO / "bin" / "sia"), *argv], capture_output=True, text=True, timeout=600,
                           env={**os.environ, "SIA_HOME": str(self.home)}, cwd=self.root)
        self.assertEqual(r.returncode, expect, r.stdout + r.stderr)
        self.assertNotIn("Traceback", r.stdout + r.stderr)
        return r.stdout

    def configure(self, agent: dict, **more) -> None:
        f = self.home / "kernel" / "config.json"
        f.write_text(json.dumps({**json.loads(f.read_text()), "agent": agent, **more}, ensure_ascii=False))

    def order(self, title: str, body: str, *more: str) -> None:
        (self.root / "order.md").write_text(body)
        self.sia("order", "add", "--title", title, "--body-file", "order.md", *more)

    def run_record(self, number: int) -> dict:
        return json.loads((self.home / f"kernel/state/attempts/a-{number:04d}.json").read_text())

    def prompts(self, number: int) -> list[str]:
        """What each agent of the Run was told, the implementer's first."""
        return [json.loads(line)["prompt"] for area in ("impl", "review")
                for line in (self.home / f"work/a-{number:04d}/{area}/.sia/fake-calls.jsonl").read_text().splitlines()]


class OwnLine(Case):
    def test_a_projects_own_line_runs_its_stations(self):
        app, package, note = self.root / "my-app", self.root / "package", delivery_note()
        for folder, files in ((app, demo.PROJECT), (package / "line", {k: json.dumps(v) for k, v in LINE.items()})):
            for rel, text in files.items():
                (folder / rel).parent.mkdir(parents=True, exist_ok=True)
                (folder / rel).write_text(text)
        for args in (("init", "-q", "-b", "main"), ("add", "-A"), ("commit", "-q", "-m", "my app")):
            subprocess.run(["git", "-C", str(app), "-c", "user.name=t", "-c", "user.email=t@example.invalid", *args], check=True)
        self.configure({"adapter": "fake", "behaviors": {
            "implementer": {"turns": [
                {"write_files": {"docs/plan.md": "--version prints 1.0\n"}, "commit": "plan",
                 "result": {"artifacts": {"analysis": "docs/plan.md"}}},
                {"write_files": demo.CHANGED, "commit": "build", "result": {"artifacts": {"work_product": "app.py"}}}]},
            "reviewer": {"turns": [{"result": {"verdict": "pass", "report": "the plan is built", "change_note": note},
                                    "write_files": {"change-note.md": note}}, {"result": {"done": True}}]}}})
        self.sia("project", "onboard", str(app), "--check", CHECK, "--line", str(package))
        self.order(demo.TITLE, demo.ORDER, "--project", "my-app")
        self.sia("approve", "1")
        self.sia("serve", "--until-idle")

        run = self.run_record(1)
        self.assertEqual((run["status"], run["line"]["name"]), ("succeeded", "page-port"), run.get("reason"))
        plan, build, review = self.prompts(1)[:3]
        self.assertIn("PLANNER:", plan)
        self.assertIn("BUILDER:", build)
        self.assertIn("REVIEWER:", review)
        self.assertIn("docs/plan.md", build)  # what the first Station handed on


class Picks(Case):
    """Picking is off in a new home; these turn it on."""

    ITEM = "Fix what went wrong in this home: a wrong result, a crash, a check that can be fooled, a message nobody understands."

    TITLE = "The list of versions is whole even when one of them has no note"

    WHY = "sia versions stops at the first version without a note, so nobody sees the older ones."

    def draft(self, **over) -> str:
        goal = picking_rule(r"“([^”]*goal\.md [^”]* 2 [^”]*)”")
        urgent = picking_rule(r"“(\S*p1\S*?)#\d")
        return json.dumps({
            "raw_request": f"{goal} {self.ITEM}", "source": "picking", "serves": "B2.8", "qa": [],
            "title": self.TITLE, "why": self.WHY,
            "deliverable": "sia versions prints one line for a version that has no note", "acceptance": ["It prints one plain line", "All tests pass, with a new one for this"],
            "out_of_scope": ["the other commands"], "depends_on": [], "status": "draft",
            "line": {"name": "default", "reason": "it changes SIA's own code"},
            "references": [{"ref": "#1", "content": f"{urgent}#1 sia versions stops when a version has no note"}], **over}, ensure_ascii=False)

    def test_it_is_off_until_the_owner_turns_it_on(self):
        self.configure({"adapter": "fake", "behaviors": {}})
        self.sia("serve", "--until-idle")
        self.assertFalse((self.home / "kernel/state/attempts").exists() and any((self.home / "kernel/state/attempts").iterdir()))

    def test_a_round_starts_and_its_drafts_are_judged(self):
        self.configure({"adapter": "fake", "behaviors": {"reviewer": {"when_prompt": {picking.MARK: {"write_files": {
            "orders/1.json": self.draft(),
            "orders/2.json": self.draft(title="Everybody sees the Line in use", deliverable="sia lines names the Line in use", serves="B9.9"),
            "orders/3.json": self.draft(why="")}}}}}},
            picking={"enabled": True, "max_empty_rounds": 1}, parallel_attempts=2)  # one seat never picks
        self.sia("serve", "--until-idle")

        good, bad, no_reason = self.run_record(1)["picking"]["results"]
        self.assertEqual((good["outcome"], good.get("title")), ("waiting", self.TITLE), good)  # for the owner to approve
        self.assertEqual(bad["outcome"], "dropped")
        self.assertIn("B9.9", bad["reason"])  # the seed's own judge (sia/order.py) refused it, by this home's list
        self.assertIn("no_why", no_reason["reason"])
        self.assertIn(self.TITLE, self.sia("inbox"))
        self.assertIn(self.WHY, self.sia("inbox"))


class OwnPart(Case):
    def test_it_changes_rolls_back_and_changes_again(self):
        self.configure(roundtrip_check._config()["agent"])
        for n, want in ((1, 2), (2, 3)):
            self.order(f"change {n}", f"Acceptance: sia/roundtrip_{n}.py exists.")
            self.sia("approve", str(n))
            self.sia("serve", "--until-idle")
            self.assertEqual(self.run_record(n)["status"], "succeeded", self.run_record(n).get("reason"))
            self.assertEqual(self.current(), want)
            if n == 1:
                self.sia("rollback", "1")
                self.assertEqual(self.current(), 1)
        tree = self.home / "kernel/versions/v-0003/tree/sia"
        self.assertEqual([(tree / f"roundtrip_{n}.py").exists() for n in (1, 2)], [False, True])  # built on version 1

    def current(self) -> int:
        return int((self.home / "kernel/versions/current").read_text())


if __name__ == "__main__":
    unittest.main()
