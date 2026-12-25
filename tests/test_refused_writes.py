"""A program that is let write no file with its own tools, as Cursor was from 16 to 25 December. Its agents get by with
commands, so most of its Runs end well and no failure shows it. SIA counts the writes of each call and says so.

Rerun with one command: bin/test tests.test_refused_writes
"""

from __future__ import annotations

import json
import os
import re
import tempfile
import unittest
from pathlib import Path

from kernel import agents, launcher, picking, records, status
from tests import test_ask_once, test_picking, test_status

DENIED = "Write permission denied: {}: Blocked by permissions configuration"


def end(name: str, path: str, error: str | None = None, **more) -> str:
    """The line in which cursor-agent says how one of its tools ended."""
    result = {"success": {}} if error is None else {"error": [{"type": "content", "content": {"type": "text", "text": error}}]}
    return json.dumps({"type": "tool_call", "subtype": "completed", "tool_call": {"function": {
        "name": name, "arguments": json.dumps({"file_path": path, "content": "x"}), "result": result, **more}}})


class CountedFromItsOutput(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.zone = Path(tmp.name) / "ws" / "impl"
        self.zone.mkdir(parents=True)

    def outcome(self, *lines: str) -> agents.CallOutcome:
        inst = launcher.Instance("implementer", self.zone.parent, Path("/w/state"), "cursor")
        done = json.dumps({"type": "result", "is_error": False, "result": "done", "session_id": "s"})
        out = agents.CursorAdapter(None).outcome(inst, "\n".join([*lines, done]), 0)
        self.assertEqual((out.ok, out.output), (True, "done"), "however odd the line, the call ended well")
        return out

    def test_what_it_wrote_and_what_it_was_not_let_write(self):
        for lines, counted in (
                ((end("write", f"{self.zone}/a.py"), end("search_replace", "a.py")), agents.Writes(2)),
                ((end("write", f"{self.zone}/a.py", DENIED.format("one")), end("write", ".sia/result.json", DENIED.format("two"))), agents.Writes(0, 2, DENIED.format("two"))),
                ((end("write", "a.py", "EPERM: operation not permitted, open 'a.py'"), end("write", "b.py")), agents.Writes(1, 1, "EPERM: operation not permitted, open 'a.py'")),
                ((end("write", "a.py", result={"error": {"error": "tool_execution_failed", "message": "Write permission denied: a.py: Permission denied"}}),), agents.Writes(0, 1, "Write permission denied: a.py: Permission denied")),
                ((end("write", "a.py", result={"rejected": {"reason": "Access denied"}}), end("write", "a\u2028b.py")), agents.Writes(1, 1, "Access denied"))):
            self.assertEqual(self.outcome(*lines).writes, counted)

    def test_the_same_folder_by_another_name(self):
        (self.zone.parent / "link").symlink_to(self.zone)
        self.assertEqual(self.outcome(end("write", f"{self.zone.parent}/link/a.py", DENIED)).writes.refused, 1)
        self.assertEqual(self.outcome(end("write", os.path.realpath(self.zone / "a.py"), DENIED)).writes.refused, 1)

    def test_what_says_nothing_of_its_own_tools_in_the_folder_where_it_may_write(self):
        (self.zone / "out").symlink_to("/etc")
        for name, line in {
                "outside of it, where it may not": end("write", "/etc/hosts", DENIED.format("/etc/hosts")),
                "outside of it by a detour": end("write", "../review/note.md", DENIED.format("note.md")),
                "outside of it by a link": end("write", "out/hosts", DENIED.format("out/hosts")),
                "the folder itself": end("write", str(self.zone), DENIED.format("impl")),
                "words that are not in the file": end("search_replace", "a.py", "The string to replace was not found in the file."),
                "an edit that changes nothing": end("search_replace", "a.py", "The old and the new string are the same, which is not allowed."),
                "a tool that reads": end("grep", "a.py", "rg: a.py: Operation not permitted (os error 1)"),
                "a call that has not ended": end("write", "a.py", result=None),
                "no path": end("write", "a.py", arguments="{}"),
                "no path of a file": end("write", "a\0.py"),
                "arguments that are no JSON": end("write", "a.py", arguments="{"),
                "a result that is a text": end("write", "a.py", result="success"),
                "no JSON": '{"type":"tool_call",',
                "another JSON": '["tool_call"]',
                "a number without an end": '{"tool_call":' + "1" * 5000 + "}",
                "nested without an end": '{"tool_call":' + "[" * 1_000_000}.items():
            with self.subTest(name):
                self.assertIsNone(self.outcome(line).writes)

    def test_odd_words_of_the_program_reach_the_record_as_plain_ones(self):
        seen = self.outcome(end("write", "a.py", "Permission denied: \ud83d \x1b[2J \u202e\nnext")).seen()["writes"]
        self.assertEqual(seen["why"], "Permission denied: \\ud83d \\x1b[2J \\u202e next")
        self.assertEqual(sorted(seen), ["at", "made", "refused", "why"])
        json.dumps(seen, ensure_ascii=False).encode()


class Said(test_status.MadeUp):
    def setUp(self) -> None:
        super().setUp()
        self.in_use("cursor")

    def in_use(self, program: str) -> None:
        file = self.k.config.file
        file.write_text(json.dumps({**json.loads(file.read_text()), "agent": {"adapter": program}, "cursor": {
            "base_url": "https://api.example.invalid/v1", "key_file": "/w/model.key", "model": "m", "limits": {"per_call": 10, "per_run": 10, "per_day": 10}}}))

    def call(self, at: int, made: int, refused: int, program: str = "cursor") -> dict:
        """A call that ended `at` minutes past ten."""
        writes = {"made": made, "refused": refused, "why": DENIED.format("/w/a.py") if refused else "", "at": f"2026-12-25T10:{at:02d}:00+08:00"}
        return {"role": "implementer", "program": program, "outcome": "ok", "seconds": 5, "cost_usd": "0", **({"writes": writes} if made or refused else {})}

    def said(self) -> str:
        """The row about the writes, on one line; nothing else that is held up."""
        found = re.search(r"sia status a-\d+ Cursor's own tools .*? lose their work", " ".join(" ".join(self.part(status.HELD_UP)).split()))
        return found[0] if found else ""

    def test_the_status_says_so_after_three_calls_and_until_one_can_write_again(self):
        self.running()
        self.run_on(1, status="succeeded", calls=[self.call(1, 4, 0), self.call(2, 0, 3), self.call(3, 0, 1)])
        self.assertEqual(self.said(), "", "a file or two can be locked")
        self.run_on(2, status="succeeded", calls=[self.call(4, 0, 2)])
        said = "sia status a-0002 Cursor's own tools could write no file the last three times. Its agents get by, but can lose their work"
        self.assertEqual(self.said(), said)
        self.run_on(3, status="running", calls=[self.call(5, 0, 0), self.call(6, 1, 0, "opencode")])
        self.assertEqual(self.said(), said, "neither call shows that Cursor can")
        self.run_on(4, status="running", calls=[self.call(7, 1, 2)])
        self.assertEqual(self.said(), "")

    def test_the_last_calls_are_the_last_by_time_not_by_run(self):
        self.running()
        self.run_on(1, status="running", calls=[self.call(1, 0, 1), self.call(9, 1, 0)])
        self.run_on(2, status="succeeded", calls=[self.call(2, 0, 1), self.call(3, 0, 1), self.call(4, 0, 1)])
        self.assertEqual(self.said(), "", "Run 1 wrote after them")
        self.run_on(3, status="running", calls=[self.call(n, 0, 1) for n in (11, 12, 13)])
        self.run_on(4, status="succeeded", calls=[self.call(10, 1, 0)])
        self.assertIn("sia status a-0003", self.said(), "Run 4 wrote before them")

    def test_a_program_that_the_home_no_longer_uses_is_no_trouble(self):
        self.running()
        self.run_on(1, status="succeeded", calls=[self.call(n, 0, 1) for n in (1, 2, 3)])
        self.in_use("claude-code")
        self.assertEqual(self.said(), "")

    def test_the_run_says_how_often_and_why(self):
        self.run_on(1, status="succeeded", calls=[self.call(1, 0, 3), self.call(2, 5, 0), self.call(3, 0, 2)])
        self.assertIn("\n- WARNING: with its own tools a program was not let write a file 5 of 10 times\n"
                      "- What it said of the last of these files: “Write permission denied: /w/a.py: Blocked by permissions configuration”\n",
                      status.one(self.k, "a-0001")[1])
        self.run_on(2, status="succeeded", calls=[self.call(4, 5, 0)])
        self.assertNotIn("its own tools", status.one(self.k, "a-0002")[1])


class SiaReadsItWhenItLooksForWork(test_ask_once.Case):
    def test_the_recent_runs_say_so(self):
        self.home.setup_picking(test_picking.picker(), decision=test_picking.CLI)
        k = test_ask_once.Kernel(self.home.path)
        a = {**k.runs.create("#1 Fix it", None), "status": "succeeded", "reason": "", "calls": [
            {"role": "implementer", "program": "cursor", "outcome": "ok", "seconds": 1, "cost_usd": "0", "writes": {"made": 0, "refused": 1, "why": "a file named: the owner approved it", "at": records.now()}}]}
        k.runs.save(a)
        told = Path(test_ask_once.start_round(self.home, k)["workspace"], "review", picking.PLANNING_DIR, "recent-runs.md").read_text()
        self.assertIn("\n  WARNING: with its own tools a program was not let write a file 1 of 1 times\n", told)
        self.assertNotIn("the owner approved it", told, "words that an agent can choose are not the Kernel's")
