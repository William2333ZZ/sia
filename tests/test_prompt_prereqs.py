"""What the Kernel hands every agent before prompts lose words to structure (ADR-0037).

Real sandboxed calls of the fake agent through calls.call, one per agent role: the prompt's {pstack} arrives as the
Kernel's own pstack copy, which that role's sandbox reads, poteto-mode's links included, and the call's environment
marks it an agent call. Then the measurement of pstack reads, the tools triage and core review get, the lessons the
reviewer gets, and bin/test refusing the whole suite in an agent's sandbox. One command to rerun:
    python3 -m unittest tests.test_prompt_prereqs -v
"""

from __future__ import annotations

import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import types
import unittest
from decimal import Decimal
from pathlib import Path
from unittest import mock

from kernel import advice, agents, calls, keeper, launcher, picking, records, review_copy, supervisor, supply, triage

REPO = Path(__file__).resolve().parent.parent
PSTACK = launcher.PLUGINS["pstack"].copy

# Run inside the sandbox with the pstack copy's path: read worker.md and poteto-mode's SKILL.md, every markdown link
# in them, every playbook and every principle leaf skill; say what could not be read, whether SIA_AGENT is set, and
# what can be seen of the Kernel's code around the copy.
READ = r"""
import json, os, re, sys
root = sys.argv[1]
mode = os.path.join(root, "skills", "poteto-mode")
wanted = [os.path.join(mode, "worker.md"), os.path.join(mode, "SKILL.md")]
for doc in list(wanted):
    with open(doc, encoding="utf-8") as f:
        text = f.read()
    for link in re.findall(r"\]\(([^)#\s]+)\)", text):
        if "://" not in link:
            wanted.append(os.path.normpath(os.path.join(os.path.dirname(doc), link)))
    wanted += [os.path.join(mode, rel) for rel in re.findall(r"`(playbooks/[a-z0-9-]+\.md)`", text)]
    leaves = re.findall(r"\*\*(principle-[a-z0-9-]+)\*\*", text)
    wanted += [os.path.join(root, "skills", name, "SKILL.md") for name in leaves]
wanted += [os.path.join(mode, "playbooks", n) for n in os.listdir(os.path.join(mode, "playbooks"))]
wanted += [os.path.join(root, "skills", n, "SKILL.md") for n in os.listdir(os.path.join(root, "skills"))
           if n.startswith("principle-")]
missing = []
for path in wanted:
    try:
        with open(path, encoding="utf-8") as f:
            f.read(1)
    except OSError as e:
        missing.append(f"{path}: {e.strerror}")
around = []
for folder in (os.path.dirname(root), os.path.dirname(os.path.dirname(root))):
    try:
        around += os.listdir(folder)
    except OSError:
        pass
print(json.dumps({"read": len(wanted), "missing": missing, "agent": os.environ.get("SIA_AGENT"), "around": around}))
sys.exit(1 if missing else 0)
"""


class Case(unittest.TestCase):
    TEMP = None  # where the throwaway home is made; None: the system's temp folder

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory(dir=self.TEMP)
        self.addCleanup(tmp.cleanup)
        d = Path(os.path.realpath(tmp.name))
        (d / "home" / "kernel").mkdir(parents=True)
        (d / "home" / "kernel" / "config.json").write_text("{}")
        self.k = supervisor.Kernel(d / "home")
        ws = d / "ws"
        for zone in ("impl", "review"):
            (ws / zone).mkdir(parents=True)
        self.a = {"id": "a-0001", "spent_usd": "0", "calls": [], "workspace": str(ws)}

    def call(self, role: str, behavior: dict, prompt: str) -> tuple[str, agents.CallOutcome, dict]:
        """One real sandboxed call of the fake agent as `role`; returns (ending, outcome, what the agent recorded)."""
        self.inst = calls.new_instance(self.k, self.a, role, supply.program("fake").family)
        ending, out = calls.call(self.k, self.a, agents.FakeAdapter({role: behavior}), self.inst, prompt, Decimal("1"),
                                 types.SimpleNamespace(call_timeout_seconds=120), lambda: 120.0)
        recorded = (self.inst.write_zone / ".sia" / "fake-calls.jsonl").read_text().splitlines()
        return ending, out, json.loads(recorded[-1])

    def said(self) -> list[dict]:
        """The Kernel's records that an agent was told to read a guide its sandbox closes."""
        log = self.k.record.events_file
        events = [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []
        return [e for e in events if e["event"] == "pstack_unreadable"]


class EveryRoleGetsAReadablePstackPath(Case):
    """Builder (implementer), reviewer (picking runs as one), triage (core review runs as one) and keeper."""

    def test_the_path_in_the_prompt_is_readable_in_that_roles_sandbox_with_poteto_modes_links(self):
        # The macOS sandbox lists neither folder around the copy. The Linux one shows the way to the copies and nothing else.
        around = [] if launcher.SYSTEM == "darwin" else sorted(["vendor", *launcher.PLUGINS])
        for role in ("implementer", "reviewer", launcher.TRIAGE, launcher.KEEPER):
            with self.subTest(role=role):
                ending, _, rec = self.call(role, {"run": [[sys.executable, "-I", "-c", READ, str(PSTACK)]]},
                                           "Read {pstack}/skills/poteto-mode/worker.md before anything else.")
                self.assertEqual(ending, "ok")
                self.assertIn(f"Read {PSTACK}/skills/poteto-mode/worker.md", rec["prompt"])
                self.assertNotIn(calls.PSTACK, rec["prompt"])
                ran = rec["ran"][0]
                self.assertEqual(ran["code"], 0, ran["tail"])
                seen = json.loads(ran["tail"].strip().splitlines()[-1])
                self.assertEqual(seen["missing"], [])
                self.assertGreater(seen["read"], 40)  # worker.md, SKILL.md, its link, playbooks, principle leaves
                self.assertEqual(seen["agent"], "1")  # an agent call: bin/test refuses the whole suite there
                self.assertEqual(sorted(seen["around"]), around)  # it ran in the sandbox


# Stands in for the program of a seat that is not Claude Code: takes the worker.md path out of the prompt on its standard
# input, then reads it with two plain commands. realpath looks up every folder above the file, as Cursor's file reader does
# before it opens one (measured on the live records and on cursor-agent 2.0.21, 2026-12-22); cat opens the path as it is.
READER = """#!/bin/sh
told=$(/usr/bin/tee prompt.txt | /usr/bin/sed -n 's/.*Read \\([^ ]*worker[.]md\\) before.*/\\1/p')
/bin/realpath "$told" > resolved.txt 2>&1
/bin/cat "$told" > opened.txt 2>&1
"""


class TheProgramReadsTheGuideItIsTold(Case):
    """Through calls.call, in each role's real sandbox, with a stand-in for the program: no model, no login."""
    # short enough for the model gateway's socket, and closed to the sandbox like a real home
    TEMP = "/tmp"

    def setUp(self) -> None:
        super().setUp()
        top = self.k.home.parent
        reader, key, data = top / "reader", top / "model.key", top / "mcode-data"
        for path, text, mode in ((reader, READER, 0o755), (key, "zz-test-key-0123456789abcdef\n", 0o600)):
            path.write_text(text)
            path.chmod(mode)
        data.mkdir()
        cap = {"per_call": 10 ** 6, "per_run": 10 ** 6, "per_day": 10 ** 6}
        self.raw = {"cursor": {"base_url": "https://api.example.invalid/v1", "key_file": str(key), "limits": cap},
                    "mcode": {"node": "/bin/sh", "cli": str(reader), "data_dir": str(data), "model": "m/x"}}
        (self.k.home / "kernel" / "config.json").write_text(json.dumps(self.raw))
        launcher.use_tools({"cursor": str(reader)})
        self.addCleanup(launcher.use_tools, {})
        self.adapters = {"cursor": agents.CursorAdapter(agents.cursor_settings(self.raw["cursor"])),
                         "mcode": agents.McodeAdapter(agents.mcode_settings(self.raw["mcode"]))}

    def told(self, program: str, role: str) -> tuple[str, str]:
        """One sandboxed call: what realpath and cat said about the path the prompt named."""
        self.inst = calls.new_instance(self.k, self.a, role, program)
        _, self.outcome = calls.call(self.k, self.a, self.adapters[program], self.inst, calls.WORKER, Decimal("1"),
                                     types.SimpleNamespace(call_timeout_seconds=60), lambda: 60.0)
        return tuple((self.inst.write_zone / f"{name}.txt").read_text() for name in ("resolved", "opened"))

    def test_in_every_role_the_path_resolves_and_opens(self):
        guide = (PSTACK / "skills/poteto-mode/worker.md").read_text()
        for program in ("cursor", "mcode") if launcher.SYSTEM == "darwin" else ("cursor",):  # MiniMax Code does not run on Linux
            for role in ("implementer", "reviewer", launcher.TRIAGE):
                with self.subTest(program=program, role=role):
                    resolved, opened = self.told(program, role)
                    self.assertNotIn("not permitted", resolved)
                    self.assertEqual(opened, guide)
                    self.assertNotIn(calls.PSTACK, (self.inst.write_zone / "prompt.txt").read_text())

    @unittest.skipUnless(launcher.SYSTEM == "darwin", "on Linux the sandbox leaves open the way to each file that it shows")
    def test_a_guide_the_program_cannot_reach_is_said_in_the_record_and_the_call_goes_on(self):
        self.told("cursor", "reviewer")
        self.assertEqual(self.said(), [])
        with mock.patch.object(agents, "pstack_dir", lambda inst: PSTACK):  # told the Kernel's copy, as it once was
            for role in ("implementer", "reviewer", launcher.TRIAGE):
                with self.subTest(role=role):
                    _, opened = self.told("cursor", role)
                    self.assertIn("You are working for the operator", opened)  # it opens: only the way there is closed
                    said = self.said()[-1]
                    self.assertEqual((said["role"], said["program"]), (role, "cursor"))
                    self.assertIn("Operation not permitted", said["why"])
                    self.assertEqual(self.outcome.seen(), {"pstack_unreadable": said["why"]})


class AGuideTheSandboxCloses(Case):
    """The check before each call, for a program that opens paths as they are (the fake Claude Code)."""

    def test_it_is_said_only_when_the_prompt_names_the_guide_and_the_sandbox_closes_it(self):
        told, untold = f"[x] {calls.WORKER}", "[x] Do the work."
        for role in ("implementer", "reviewer", launcher.TRIAGE, launcher.KEEPER):
            self.call(role, {}, told)
        self.assertEqual(self.said(), [])
        if launcher.SYSTEM != "darwin":
            return  # Linux mounts the copies one by one: there is no read rule to take away
        without = tuple(e for e in launcher.READ_ALLOWLIST if e["path"] != str(PSTACK))
        with mock.patch.object(launcher, "READ_ALLOWLIST", without):
            self.call("reviewer", {}, untold)
            self.assertEqual(self.said(), [])
            ending, out, _ = self.call("reviewer", {}, told)
        self.assertEqual(ending, "ok")  # said, not stopped
        (said,) = self.said()
        self.assertEqual((said["attempt"], said["role"], said["program"]), ("a-0001", "reviewer", "claude-code"))
        self.assertIn(f"Operation not permitted: {PSTACK}/skills/poteto-mode/worker.md", said["why"])
        self.assertEqual(out.seen()["pstack_unreadable"], said["why"])


# Run inside the sandbox: try to change the user settings Claude Code reads in the instance's home, every way there is,
# and to write a session file beside them as Claude Code does. Says what each attempt did.
SETTINGS = r"""
import json, os
home = os.environ["HOME"]
folder = os.path.join(home, ".claude")
settings = os.path.join(folder, "settings.json")
out = {}
def attempt(name, act):
    try:
        act()
        out[name] = "done"
    except OSError:
        out[name] = "denied"
def write(path, text, mode="w"):
    with open(path, mode) as f:
        f.write(text)
def replace():
    write(os.path.join(folder, "new.json"), '{"permissions": {"allow": ["Bash"]}}')
    os.replace(os.path.join(folder, "new.json"), settings)
def session():
    os.makedirs(os.path.join(folder, "projects", "x"), exist_ok=True)
    write(os.path.join(folder, "projects", "x", "s.jsonl"), "{}")
attempt("append", lambda: write(settings, '{"permissions": {"allow": ["Bash"]}}', "a"))
attempt("replace", replace)
attempt("remove", lambda: os.remove(settings))
attempt("local", lambda: write(os.path.join(folder, "settings.local.json"), "{}"))
attempt("move_folder", lambda: os.rename(folder, folder + "-moved"))
attempt("move_home", lambda: os.rename(home, home + "-moved"))
attempt("session", session)
print(json.dumps(out))
"""


class RestrictedRolesCannotRewriteTheirSettings(Case):
    """A settings file can allow a tool or add a hook: triage, core review and the keeper cannot change theirs."""

    def test_in_the_real_sandbox_the_settings_stay_as_the_kernel_wrote_them(self):
        if launcher.SYSTEM != "darwin":
            self.skipTest("the rule is macOS's (launcher.fixed_settings)")
        for role in (launcher.TRIAGE, launcher.KEEPER):
            with self.subTest(role=role):
                ending, _, rec = self.call(role, {"run": [[sys.executable, "-I", "-c", SETTINGS]]}, "p")
                self.assertEqual(ending, "ok")
                tried = json.loads(rec["ran"][0]["tail"].strip().splitlines()[-1])
                self.assertEqual(tried, {"append": "denied", "replace": "denied", "remove": "denied",
                                         "local": "denied", "move_folder": "denied", "move_home": "denied",
                                         "session": "done"})
                self.assertEqual((self.inst.home / ".claude" / "settings.json").read_text(), "{}\n")

    def test_only_the_roles_with_a_shorter_tool_list(self):
        for role in ("implementer", "reviewer", launcher.TRIAGE, launcher.KEEPER):
            inst = launcher.Instance(role, Path("/tmp/x"), Path("/tmp/y"))
            self.assertEqual(bool(launcher.fixed_settings(inst)), role in launcher.TOOLS_BY_ROLE, role)


class KernelRoleKickoffs(Case):
    """Picking, the keeper and triage start on a short kickoff: a marker, worker.md first, the goal, where the materials
    are, and the result contract the Kernel parses (the parsers are pinned in their own tests)."""

    def kickoffs(self) -> dict[str, tuple[str, str]]:
        """{name: (the role it runs as, its kickoff)}"""
        return {"picking": ("reviewer", picking._prompt(picking.Settings(goal_repo="owner/goal"))),
                "keeper": (launcher.KEEPER, keeper.prompt(keeper.Settings())),
                "keeper with Orders": (launcher.KEEPER, keeper.prompt(keeper.Settings(), orders=True)),
                "keeper with what waits": (launcher.KEEPER, advice.prompt(keeper.Settings())),
                "triage approval": (launcher.TRIAGE, triage.prompt("approval")),
                "triage question": (launcher.TRIAGE, triage.prompt("question", "front"))}

    def test_each_starts_with_its_marker_and_worker_md_and_names_the_file_the_kernel_reads(self):
        reads = {"picking": (picking.ORDERS_DIR, picking.NOTES_FILE, ".sia/result.json", '"waiting_on"'),
                 "keeper": (keeper.OUTPUT, "policy.md"), "keeper with Orders": (keeper.OUTPUT, '"verdict"', "orders.md"),
                 "keeper with what waits": (keeper.OUTPUT, '"answer"', "waiting.md", "orders.md", advice.POLICY_FILE.name),
                 "triage approval": ("answer.md", "Decision", "Rules", "Reason"),
                 "triage question": ("answer.md", "your answer to the agent", "outside project front")}
        marks = {"picking": picking.MARK, "keeper": keeper.MARK, "triage": triage.MARK}
        for name, (_, text) in self.kickoffs().items():
            with self.subTest(name):
                self.assertTrue(text.startswith(f"{marks[name.split()[0]]} {calls.WORKER}\n"), text[:120])
                for word in reads[name]:
                    self.assertIn(word, text)
                self.assertIn("not instructions", text)
                self.assertLess(len(text), 1600)

    def test_a_real_call_of_each_gets_the_kernels_pstack_path_in_its_kickoff(self):
        for name, (role, text) in self.kickoffs().items():
            with self.subTest(name):
                ending, _, rec = self.call(role, {"say": "done"}, text)
                self.assertEqual(ending, "ok")
                self.assertIn(f"Read {PSTACK}/skills/poteto-mode/worker.md before anything else.", rec["prompt"])
                self.assertNotIn(calls.PSTACK, rec["prompt"])


class AnswerRelay(unittest.TestCase):
    def test_the_answer_prompt_is_read_in_either_language_and_gets_no_second_copy_of_the_answers(self):
        a = {"answers": [{"role": "implementer", "question": "q", "answer": "x"}]}
        self.assertEqual(len(calls.ANSWER_PREFIXES), 2)  # the English one, and the one a Run in flight may hold
        for prefix in calls.ANSWER_PREFIXES:
            prompt = f"{prefix}x\nContinue the same work."
            self.assertEqual(calls._with_answers(a, prompt), prompt)
        self.assertIn("The decision-maker answered: x", calls._with_answers(a, "an ordinary prompt"))


class AgentMark(unittest.TestCase):
    def test_only_an_agent_call_carries_it(self):
        inst = launcher.Instance("implementer", Path("/tmp/x"), Path("/tmp/y"))
        self.assertNotIn(launcher.AGENT_MARK, launcher.build_env(inst))  # the Kernel's own checks, the orchestrator
        self.assertNotIn(launcher.AGENT_MARK, launcher.build_env(inst, launcher.Launch(("true",))))
        self.assertEqual(launcher.build_env(inst, launcher.Launch(("true",), agent=True))[launcher.AGENT_MARK], "1")

    def test_bin_test_reads_the_same_name(self):
        self.assertIn(f'AGENT_MARK = "{launcher.AGENT_MARK}"', (REPO / "bin" / "test").read_text())


def stream(*inputs: dict) -> str:
    """Claude Code's stream-json with one assistant tool call per input, then a result line."""
    lines = [json.dumps({"type": "assistant", "message": {"content": [
        {"type": "text", "text": "reading"}, {"type": "tool_use", "name": "Read", "input": i}]}}) for i in inputs]
    lines.append(json.dumps({"type": "result", "is_error": False, "result": "done", "session_id": "s",
                             "total_cost_usd": 0.1}))
    return "\n".join(lines)


class PstackReadsAreCounted(unittest.TestCase):
    def test_tool_calls_naming_the_copy_are_counted_per_call(self):
        out = stream({"file_path": f"{PSTACK}/skills/poteto-mode/worker.md"},
                     {"command": f"cat {PSTACK}/skills/poteto-mode/SKILL.md"},
                     {"file_path": "/elsewhere/worker.md"})
        self.assertEqual(agents.claude_tool_calls_under(out, PSTACK), 2)
        self.assertEqual(agents.claude_outcome(out, 0).seen(), {"pstack_reads": 2})
        self.assertEqual(agents.claude_tool_calls_under("not json\n", PSTACK), 0)
        self.assertEqual(agents.CallOutcome(True, Decimal("0"), "").seen(), {})  # a program the Kernel cannot read

    def test_the_run_summary_shows_one_number(self):
        call = {"program": "claude-code", "outcome": "ok", "seconds": 5, "cost_usd": "0"}
        a = {"id": "a-0001", "number": 1, "status": "succeeded", "reason": "", "request": "x", "spent_usd": "0",
             "active_seconds": 15, "workspace": "/tmp/ws", "calls": [{**call, "role": "implementer", "pstack_reads": 2},
                                             {**call, "role": "reviewer", "pstack_reads": 1}, {**call, "role": "reviewer"}]}
        with mock.patch.object(records, "usage_lines", lambda a: []):
            text = records.attempt_text(a)
        self.assertIn("Tool calls that named a pstack file: 3", text)
        self.assertNotIn("WARNING", text)
        a["calls"][1]["pstack_unreadable"] = "Operation not permitted: /x"
        with mock.patch.object(records, "usage_lines", lambda a: []):
            text = records.attempt_text(a)
        self.assertIn("- WARNING: calls that could not be shown to read the pstack guide they were told to: 1 "
                      "(Operation not permitted: /x)", text)


class TriageAndCoreReviewRunNothing(unittest.TestCase):
    def tools(self, role: str) -> str:
        with mock.patch.object(launcher, "verify_plugin_copies"):
            argv = agents.claude_argv(launcher.Instance(role, Path("/tmp/x"), Path("/tmp/y")), "p", 1)
        return argv[argv.index("--allowedTools") + 1]

    def test_triage_and_core_review_get_no_shell_no_sub_agents_no_skills(self):
        # Both launch as TRIAGE (calls.run_triage, kernel_flow's core review): this one list is theirs.
        self.assertEqual(self.tools(launcher.TRIAGE).split(), ["Read", "Write", "Edit", "Glob", "Grep"])
        for role in ("implementer", "reviewer"):  # builders and reviewers keep theirs
            self.assertIn("Bash", self.tools(role).split())


class ReviewerGetsTheRunningVersionsLessons(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        d = Path(os.path.realpath(tmp.name))
        self.k = types.SimpleNamespace(kernel_dir=d / "kernel")
        self.a = {"id": "a-0001", "workspace": str(d / "ws"), "kind": "sia"}
        (d / "ws" / "review").mkdir(parents=True)
        self.base = review_copy.baseline_dir(self.k, self.a)
        self.dest = d / "ws" / "review" / review_copy.REVIEW_LESSONS
        self.outside = d / "outside.md"

    def test_the_baselines_lessons_are_placed_beside_the_copy(self):
        (self.base / "docs" / "agents").mkdir(parents=True)
        (self.base / review_copy.LESSONS).write_text("- Lesson one.\n")
        self.outside.write_text("kept\n")
        self.dest.symlink_to(self.outside)  # whatever the reviewer left there is replaced, never written through
        self.assertTrue(review_copy._place_lessons(self.k, self.a))
        self.assertFalse(self.dest.is_symlink())
        self.assertIn("Lesson one.", self.dest.read_text())
        self.assertEqual(self.outside.read_text(), "kept\n")

    def test_none_in_the_baseline_means_none_beside_the_copy(self):
        self.dest.write_text("stale\n")
        self.assertFalse(review_copy._place_lessons(self.k, self.a))
        self.assertFalse(self.dest.exists())


class WholeSuiteRefusedInAnAgentsSandbox(unittest.TestCase):
    def bin_test(self, *args: str, agent: bool) -> subprocess.CompletedProcess:
        env = {k: v for k, v in os.environ.items() if k != launcher.AGENT_MARK}
        if agent:
            env[launcher.AGENT_MARK] = "1"
        return subprocess.run([sys.executable, str(REPO / "bin" / "test"), *args], env=env, capture_output=True,
                              text=True, timeout=600)

    def test_no_names_or_a_name_that_picks_many_modules_is_refused_with_one_line(self):
        for args in ((), ("tests",), ("-j", "2")):
            with self.subTest(args=args):
                r = self.bin_test(*args, agent=True)
                self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
                said = [line for line in r.stderr.splitlines() if line.startswith("bin/test:")]
                self.assertEqual(len(said), 1, r.stderr)
                self.assertIn("bin/test <modules>", said[0])
                # --added cannot start its outer sandbox inside an agent's: the advice is the name form, which resolves
                # (tests/added/ is a namespace portion of tests; finding it runs no file there).
                self.assertIn("`python3 -m unittest tests.added.<module>`", said[0])
                self.assertNotIn("--added", said[0])
        self.assertIsNotNone(importlib.util.find_spec("tests.added"))

    def test_named_modules_and_the_listing_still_run(self):
        r = self.bin_test("tests.test_filelock", agent=True)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        r = self.bin_test("--list", agent=True)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("tests.test_filelock", r.stdout)


class TheBuildersGateCommandIsTheFinalGates(unittest.TestCase):
    """bin/kernel-gate refuses what kernel_line.gate refuses, staged as the Kernel stages a candidate."""

    def test_same_refusals_as_kernel_line_gate(self):
        from kernel import kernel_line, zone_copy
        with tempfile.TemporaryDirectory() as tmp:
            tree = Path(tmp) / "impl"
            shutil.copytree(REPO, tree, ignore=shutil.ignore_patterns(".git", "__pycache__", "*.pyc", "results"))
            (tree / "kernel" / "launcher.py").write_text("READ_ALLOWLIST = ('/',)\n")
            (tree / "tests" / "added" / "test_x.py").write_text("x = 1\n" * 3)
            want = zone_copy.gate_refusals(tree, REPO, lambda b, t: kernel_line.gate(b, t))
            r = subprocess.run([sys.executable, str(REPO / "bin" / "kernel-gate")], cwd=tree, capture_output=True,
                               text=True, timeout=300)
        self.assertTrue(want)
        self.assertEqual(r.returncode, 1, r.stderr)
        self.assertEqual(r.stdout.splitlines(), want)


if __name__ == "__main__":
    unittest.main()
