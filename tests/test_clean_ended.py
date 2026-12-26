"""When a Run has ended for good, its state folders keep the agents' conversations and lose what a call makes anew
(calls.clean_ended). A paused Run loses nothing: it resumes a session from its state folder.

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
from pathlib import Path
from unittest import mock

from kernel import calls, launcher, runs, supervisor, supply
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

    def test_a_paused_run_keeps_everything_until_it_is_abandoned(self):
        self.run_sia(3, limits={**LIMITS, "per_attempt_usd": 0.2}, implementer={"run": [BULK], "cost": 0.3})
        kept = files(self.state("implementer"))
        for bulky in ("home/.grok/runtime/program", "home/.cache/big/file", "tmp/scratch", "bin/python3"):
            self.assertIn(bulky, kept)
        self.assertEqual(self.home.sia("abandon").returncode, 0)
        self.assert_only_the_conversation_is_left("implementer")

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
        locked = ["/bin/sh", "-c", 'mkdir "$HOME/locked" && echo x > "$HOME/locked/file" && chmod 500 "$HOME/locked"']
        self.addCleanup(lambda: [p.chmod(0o700) for p in self.home.path.glob("run/a-0001/*/home/locked")])
        said = self.run_sia(0, implementer={"run": [locked, BULK]})
        self.assertIn("- Result: done", said)
        self.assertEqual([e["status"] for e in self.home.events() if e["event"] == "attempt_ended"], ["succeeded"])
        [event] = self.not_cleaned()
        self.assertEqual((event["attempt"], event["count"]), ("a-0001", 1))
        self.assertIn(self.state("implementer").name, event["stayed"][0])
        self.assertIn("home/locked", event["stayed"][0])
        left = files(self.state("implementer"))
        self.assertEqual([x for x in left if not x.startswith("home/.claude/projects/")], ["home/locked/file"])


class AQuestion(unittest.TestCase):
    def test_a_run_waiting_for_an_answer_goes_on_in_the_same_session_and_is_cleaned_at_its_end(self):
        home = OrderHome()
        self.addCleanup(home.cleanup)
        first = {"ask": "Which greeting?", "result": {"skill": "implement"}, "run": [BULK]}
        home.config(implementer=implementer_ok(extra_first=[first]), decision={"kind": "cli"})
        home.file_and_approve()
        self.assertEqual(home.sia("serve", "--until-idle").returncode, 3)
        [folder] = (home.path / "run" / "a-0001").glob("*-implementer")
        self.assertIn("home/.grok/runtime/program", files(folder))
        self.assertIn("tmp/scratch", files(folder))
        self.assertEqual(home.sia("answer", "1", "hello").returncode, 0)
        r = home.sia("resume")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        asked, answered = [c for c in home.calls() if c["role"] == "implementer"][:2]
        self.assertTrue(answered["answering"])
        self.assertEqual(answered["resumed"], asked["session"])
        self.assertEqual(home.attempts()[0]["status"], "succeeded")
        self.assertEqual(files(folder), [f"home/.claude/projects/fake/{asked['session']}.jsonl"])


class StateFolders(unittest.TestCase):
    """The state folders of one Run, made as a call makes them, then the Run ends."""
    # Where each supplier's program writes a conversation in its home; None: it writes them elsewhere.
    CONVERSATION = {"claude-code": ".claude/projects/ws/s-1.jsonl", "codex": ".codex/sessions/2026/12/rollout-s-1.jsonl",
                    "opencode": ".local/share/opencode/storage/s-1.json",
                    "cursor": ".grok/agent-host/sessions/s-1/chat.json", "mcode": None}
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
