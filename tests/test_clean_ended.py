"""When a call is over, its state folder keeps the agent's conversation and loses what the next call makes anew
(calls.call_agent). A paused Run resumes a session from what is kept. When a Run has ended for good, the state folders of its
Workflow and of a call that broke off are cleared too (calls.clean_ended). And two weeks after a Run has succeeded, the process
of the next Run deletes its copies (tidy.by_itself; more of that in tests/added/test_tidy.py).

Fake agents only: no real agent program, no cost. The first two classes run `sia` in a temporary home and look at the
files left; the last makes the state folders itself, to have one of every program.
One command to rerun: python3 -m unittest tests.test_clean_ended -v
"""

from __future__ import annotations

import json
import os
import shutil
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

from kernel import agents, calls, launcher, runs, supervisor, supply
from tests.test_kernel_skeleton import LIMITS, KernelTestCase
from tests.test_orchestration import Home as OrderHome, implementer_ok

# What a call leaves beside its conversation: a program unpacked again, a cache, a temp file.
BULK = ["/bin/sh", "-c", 'mkdir -p "$HOME/.grok/runtime" "$HOME/.cache/big" && echo x > "$HOME/.grok/runtime/program" '
                         '&& echo x > "$HOME/.cache/big/file" && echo x > "$TMPDIR/scratch"']


def files(folder: Path) -> list[str]:
    """Every file and link under folder."""
    return sorted(str(p.relative_to(folder)) for p in folder.rglob("*") if p.is_symlink() or p.is_file())


class OneRun(KernelTestCase):
    def state(self, role: str) -> Path:
        [folder] = (self.home.path / "run" / "a-0001").glob(f"*-{role}")
        return folder

    def run_sia(self, expect: int, limits: dict | None = None, **behaviors) -> str:
        self.home.write_config(limits, behaviors=behaviors)
        r = self.home.sia("run", "add a greeting command")
        self.assertEqual(r.returncode, expect, r.stdout + r.stderr)
        self.assertNotIn("Traceback", r.stdout + r.stderr)
        return r.stdout

    def not_cleaned(self) -> list[dict]:
        return [e for e in self.home.events() if e["event"] == "state_not_cleaned"]

    def assert_only_the_conversation_is_left(self, role: str) -> None:
        """In the state folder of each call of that role: a program that broke off was started twice."""
        sessions = dict.fromkeys(c["session"] for c in self.home.fake_calls() if c["role"] == role)
        self.assertEqual([files(x) for x in sorted((self.home.path / "run" / "a-0001").glob(f"*-{role}"))],
                         [[f"home/.claude/projects/fake/{x}.jsonl"] for x in sessions])

    def test_a_run_that_succeeded_keeps_its_conversations_and_loses_the_rest(self):
        self.run_sia(0, implementer={"run": [BULK]}, reviewer={"run": [BULK]})
        for role in ("implementer", "reviewer"):
            self.assert_only_the_conversation_is_left(role)
        workflow = sorted((self.home.path / "run" / "a-0001").glob("*-orchestrator"))
        self.assertTrue(workflow)
        for folder in workflow:  # the copy of the Workflow's code is gone; its home, which holds no agent's, stays
            self.assertEqual([p.name for p in folder.iterdir()], ["home"])
        self.assertEqual(self.not_cleaned(), [])
        self.assertTrue(list((self.home.path / "kernel" / "runs" / "a-0001").glob("*-implementer.out")), "the record stays")

    def test_a_run_that_failed_is_cleaned_too(self):
        self.run_sia(1, implementer={"run": [BULK], "error": True})
        self.assert_only_the_conversation_is_left("implementer")

    def test_a_paused_run_keeps_its_conversations_and_no_more(self):
        self.run_sia(3, limits={**LIMITS, "per_attempt_usd": 0.2}, implementer={"run": [BULK], "cost": 0.3})
        self.assert_only_the_conversation_is_left("implementer")
        self.assertEqual(self.home.sia("abandon").returncode, 0)
        self.assert_only_the_conversation_is_left("implementer")
        self.assertEqual(self.not_cleaned(), [])

    def test_a_link_out_of_the_state_folder_goes_and_its_target_stays(self):
        outside = self.home.path / "outside"
        outside.mkdir()
        (outside / "keep.txt").write_text("KEEP")
        link = ["/bin/sh", "-c", f'mkdir "$HOME/.cache" && ln -s "{outside}" "$HOME/.cache/dir" '
                                 f'&& ln -s "{outside}/keep.txt" "$TMPDIR/file" && ln -s "{outside}" "$HOME/.grok"']
        self.run_sia(0, implementer={"run": [link]})
        self.assertEqual([c["ran"][0]["code"] for c in self.home.fake_calls() if c["role"] == "implementer"], [0])
        self.assert_only_the_conversation_is_left("implementer")
        self.assertEqual((outside / "keep.txt").read_text(), "KEEP")

    def test_what_cannot_be_removed_is_recorded_and_changes_nothing_else(self):
        locked = ["/bin/sh", "-c", 'mkdir "$HOME/locked" && echo x > "$HOME/locked/file" && chmod 000 "$HOME/locked"']
        self.addCleanup(lambda: [p.chmod(0o700) for p in self.home.path.glob("run/a-0001/*/home/locked")])
        said = self.run_sia(0, implementer={"run": [locked, BULK]})
        self.assertIn("- Result: done", said)
        self.assertEqual([e["status"] for e in self.home.events() if e["event"] == "attempt_ended"], ["succeeded"])
        [event] = self.not_cleaned()
        self.assertEqual((event["attempt"], event["count"]), ("a-0001", 1))
        self.assertIn(self.state("implementer").name, event["stayed"][0])
        self.assertIn("home/locked", event["stayed"][0])
        (self.state("implementer") / "home" / "locked").chmod(0o700)
        left = files(self.state("implementer"))
        self.assertEqual([x for x in left if not x.startswith("home/.claude/projects/")], ["home/locked/file"])


class AQuestion(unittest.TestCase):
    def test_a_run_waiting_for_an_answer_keeps_the_conversation_and_goes_on_in_it(self):
        home = OrderHome()
        self.addCleanup(home.cleanup)
        first = {"ask": "Which greeting?", "result": {"skill": "implement"}, "run": [BULK]}
        home.config(implementer=implementer_ok(extra_first=[first]), decision={"kind": "cli"})
        home.file_and_approve()
        self.assertEqual(home.sia("serve", "--until-idle").returncode, 3)
        [folder] = (home.path / "run" / "a-0001").glob("*-implementer")
        [asked] = [c for c in home.calls() if c["role"] == "implementer"]
        self.assertEqual(files(folder), [f"home/.claude/projects/fake/{asked['session']}.jsonl"])
        self.assertEqual(home.sia("answer", "1", "hello").returncode, 0)
        r = home.sia("resume")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        asked, answered = [c for c in home.calls() if c["role"] == "implementer"][:2]
        self.assertTrue(answered["answering"])
        self.assertEqual(answered["resumed"], asked["session"])
        self.assertEqual(home.attempts()[0]["status"], "succeeded")
        self.assertEqual(files(folder), [f"home/.claude/projects/fake/{asked['session']}.jsonl"])


class TwoWeeksLater(unittest.TestCase):
    def test_the_process_of_the_next_run_deletes_the_copies_of_one_that_succeeded(self):
        home = OrderHome()
        self.addCleanup(home.cleanup)
        home.config(implementer=implementer_ok())
        home.file_and_approve()
        self.assertEqual(home.sia("serve", "--until-idle").returncode, 0)
        copies = [home.path / folder / "a-0001" for folder in ("work", "run", "kernel/state/baselines")]
        self.assertEqual([x.is_dir() for x in copies], [True] * 3)
        earlier = [{**e, "time": (datetime.fromisoformat(e["time"]) - timedelta(days=15)).isoformat()} for e in home.events()]
        (home.kernel / "records" / "events.jsonl").write_text("".join(json.dumps(e) + "\n" for e in earlier))
        home.file_and_approve()
        r = home.sia("serve", "--until-idle")
        self.assertEqual((r.returncode, [a["status"] for a in home.attempts()]), (0, ["succeeded"] * 2), r.stdout + r.stderr)
        self.assertEqual([x.exists() for x in copies], [False] * 3)
        self.assertTrue((home.path / "work" / "a-0002").is_dir(), "it has only just ended")
        self.assertTrue(list((home.kernel / "runs" / "a-0001").glob("*-implementer.out")), "the record stays")
        self.assertEqual(["Workspace kept at" in home.sia("status", x).stdout for x in ("a-0001", "a-0002")], [False, True])
        [event] = home.events("old_copies_deleted")
        self.assertEqual((event["runs"], event["stayed"]), (1, []))


class StateFolders(unittest.TestCase):
    """The state folders of one Run, made as a call makes them, then the Run ends."""
    # Where each supplier's program writes a conversation in its home; None: it writes them elsewhere.
    SESSION = "5f3c2a10-7b1e-4c7d-9a42-0d6f1e8b9c01"
    CONVERSATION = {"claude-code": f".claude/projects/ws/{SESSION}.jsonl",
                    "codex": f".codex/sessions/2026/12/rollout-{SESSION}.jsonl",
                    "opencode": f".local/share/opencode/storage/{SESSION}.json",
                    "cursor": f".grok/agent-host/sessions/{SESSION}/chat.json", "mcode": None,
                    "antigravity": f".gemini/antigravity-cli/conversations/{SESSION}.db"}
    REST = (".grok/runtime/program", ".codex/plugins/x", ".claude/settings.json", ".cache/x", "notes.txt")

    def setUp(self) -> None:
        home = Path(os.path.realpath(tempfile.mkdtemp(prefix="sia-clean-")))
        self.addCleanup(shutil.rmtree, home, True)
        self.k = supervisor.Kernel(home)
        self.a = self.k.runs.create("a request")

    def write(self, *paths: Path) -> None:
        for p in paths:
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text("x")

    def call(self, program: str) -> Path:
        """The state folder of one call of program, full."""
        inst = calls.new_instance(self.k, self.a, "implementer", program)
        said = self.CONVERSATION[program]
        self.write(*(inst.home / rel for rel in (*self.REST, *([said] if said else []))),
                   inst.tmp / "scratch", inst.bin / "tool", inst.state_dir / "code" / "sia" / "x.py")
        return inst.state_dir

    def end(self) -> None:
        self.k.runs.end_segment(self.a, runs.Finished.succeeded("done"))

    def not_cleaned(self) -> dict:
        lines = self.k.record.events_file.read_text().splitlines()
        [event] = [e for e in map(json.loads, lines) if e["event"] == "state_not_cleaned"]
        return event

    def test_every_suppliers_conversation_is_kept_and_nothing_else_of_its_home(self):
        made = {program: self.call(program) for program in {p.family for p in supply.PROGRAMS.values()}}
        self.end()
        for program, folder in made.items():
            with self.subTest(program):
                said = self.CONVERSATION[program]
                self.assertEqual(files(folder), [f"home/{said}"] if said else [])

    def test_all_that_resuming_a_session_needs_is_there_when_its_call_is_over(self):
        for program, needs in {"claude-code": agents._claude_sessions, "codex": agents._codex_sessions,
                               "opencode": agents._opencode_sessions, "cursor": agents._cursor_sessions,
                               "antigravity": agents._antigravity_sessions}.items():
            with self.subTest(program):
                folder = self.call(program)
                self.write(*(folder / "home" / ".codex" / x for x in ("state_5.sqlite", "state_5.sqlite-wal")))
                inst = launcher.Instance("implementer", self.k.home, folder, program)
                before = needs(inst, self.SESSION)
                self.assertTrue(before)
                self.assertEqual(calls._cleared(self.a, folder), [])
                self.assertEqual(needs(inst, self.SESSION), before)
                self.assertFalse((folder / "home" / ".grok" / "runtime").exists())

    def test_a_folder_of_an_unknown_program_keeps_its_home(self):
        folder = self.call("codex")
        self.a.pop("state_programs", None)  # as in a Run an older Kernel started
        self.end()
        self.assertEqual(files(folder), sorted(f"home/{x}" for x in (*self.REST, self.CONVERSATION["codex"])))

    def test_nothing_outside_this_runs_folder_is_touched(self):
        run = self.k.home / "run"
        others = [run / "keeper" / "r-1" / "001-keeper" / "tmp" / "x", run / "login-check" / "state" / "tmp" / "x",
                  run / "try-once" / "state" / "tmp" / "x", run / "a-0002" / "001-implementer" / "tmp" / "x",
                  self.k.home / "work" / "a-0001" / "impl" / "tmp" / "x"]
        self.write(*others)
        folder = self.call("claude-code")
        self.end()
        self.assertEqual(files(folder), ["home/" + self.CONVERSATION["claude-code"]])
        for p in others:
            self.assertTrue(p.is_file(), p)

    def test_an_error_nobody_foresaw_leaves_the_run_as_it_ended(self):
        self.call("claude-code")
        with mock.patch.object(launcher, "clear_ended", side_effect=RuntimeError("odd")):
            self.end()
        self.assertEqual(self.k.runs.get("a-0001")["status"], "succeeded")
        self.assertIn("odd", self.not_cleaned()["stayed"][0])

    def test_a_link_in_place_of_a_state_folder_is_not_followed(self):
        # The sandbox lets an instance write its state folder, so also remove it and put a link there.
        first, second = self.call("claude-code"), self.call("claude-code")
        outside = self.k.home / "outside"
        self.write(outside / "home" / "x", outside / "tmp" / "x")
        shutil.rmtree(first)
        first.symlink_to(outside)
        self.end()
        self.assertEqual(files(outside), ["home/x", "tmp/x"])
        self.assertEqual(files(second), ["home/" + self.CONVERSATION["claude-code"]])
        self.assertEqual(self.a["status"], "succeeded")
        self.assertIn(first.name, self.not_cleaned()["stayed"][0])

    def test_only_a_runs_own_folder_is_cleaned(self):
        folder, outside = self.call("claude-code"), self.k.home / "outside"
        whole = files(folder)
        self.write(outside / "001-implementer" / "tmp" / "x")
        (self.k.home / "run" / "a-0002").symlink_to(outside)
        for odd in ("", ".", "..", "a-0001/..", "keeper", "a-0002"):  # a damaged record, and a link in place of the folder
            with self.subTest(odd), mock.patch.object(self.k.record, "event") as event:
                calls.clean_ended(self.k, {"id": odd})
                self.assertIn("not a Run's own folder", event.call_args.kwargs["stayed"][0])
        self.assertEqual(files(folder), whole)
        self.assertEqual(files(outside), ["001-implementer/tmp/x"])

    def test_a_record_that_cannot_be_written_raises_nothing(self):
        with mock.patch.object(self.k.record, "event", side_effect=UnicodeEncodeError("utf-8", "x", 0, 1, "odd")):
            calls.clean_ended(self.k, {"id": ".."})


if __name__ == "__main__":
    unittest.main()
