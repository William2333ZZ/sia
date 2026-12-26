"""Codex as a second agent program (locked Order #95; ADR-0017).

Uses only fake Codex (kernel/fake_agent.py with `--format codex`, which prints the same format as `codex exec --json`),
so it costs nothing: success, failure, timeout, resume (after a question, in the same session), cross pairs per slot,
new Runs moving to the other program once one's quota is used up, and the Codex instance's sandbox rules, command line
and login files. The acceptance check of the real Codex is recorded in docs/research.

Rerun with one command: python3 -m unittest tests.test_codex -v
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path

from kernel import agents, launcher
from tests.test_orchestration import LIMITS, REVIEWER_PASS, Home as OrchHome, implementer_ok

CROSS = [{"implementer": "fake-codex", "reviewer": "fake"}, {"implementer": "fake", "reviewer": "fake-codex"}]


class Home(OrchHome):
    def slots(self, slots: list[dict], parallel: int | None = None, call_timeout: float | None = None) -> None:
        cfg = json.loads((self.kernel / "config.json").read_text())
        cfg["agent"].pop("adapter")
        cfg["agent"]["slots"] = slots
        if parallel:
            cfg["parallel_attempts"] = parallel
        if call_timeout:
            cfg["call_timeout_seconds"] = call_timeout
        (self.kernel / "config.json").write_text(json.dumps(cfg, ensure_ascii=False))


class Case(unittest.TestCase):
    def setUp(self) -> None:
        self.home = Home()
        self.addCleanup(self.home.cleanup)

    def serve(self, expect: int = 0) -> subprocess.CompletedProcess:
        r = self.home.sia("serve", "--until-idle", timeout=300)
        self.assertEqual(r.returncode, expect, r.stdout + r.stderr)
        self.assertNotIn("Traceback", r.stdout + r.stderr)
        return r

    def calls_by_role(self, role: str) -> list[dict]:
        return [c for c in self.home.calls() if c["role"] == role]


# ====================================================================== cross pairs: one program writes, the other reviews

class CrossPairs(Case):
    def test_codex_writes_claude_reviews(self):
        self.home.config(implementer=implementer_ok())
        self.home.slots([CROSS[0]])
        self.home.file_and_approve()
        self.serve()
        a = self.home.attempts()[0]
        self.assertEqual(a["status"], "succeeded")
        self.assertEqual(a["programs"], CROSS[0])
        self.assertEqual({c["role"]: c["program"] for c in a["calls"]},
                         {"implementer": "fake-codex", "reviewer": "fake"})
        # The orchestration protocol is unchanged: the Codex instance gets the same prompt, only the slash command
        # becomes "read the skill's instructions and follow them", with the Kernel's note in front.
        prompts = [c["prompt"] for c in self.calls_by_role("implementer")]
        self.assertTrue(prompts[0].startswith(agents.CODEX_PREAMBLE))
        skill = next(p for p in prompts if "Use skill implement" in p)
        self.assertIn("Use skill implement: read ", skill)
        self.assertIn("engineering/implement/SKILL.md", skill)
        self.assertFalse(any(p.startswith("/mattpocock-skills:") for p in prompts))
        self.assertFalse(self.calls_by_role("reviewer")[0]["prompt"].startswith(agents.CODEX_PREAMBLE))
        text = self.home.sia("status", "--all").stdout
        self.assertIn("Implement (fake Codex)", text)
        self.assertIn("Review (fake Claude)", text)
        self.assertIn("Usage (by plan, per program)", text)
        self.assertIn("  - Codex: ", text)
        self.assertIn("cache read 200", text)  # Codex's cache reads are recorded on their own (#38)
        # Codex calls are not charged in dollars.
        self.assertTrue(all(c["cost_usd"] == "0" for c in a["calls"] if c["program"] == "fake-codex"))

    def test_claude_writes_codex_reviews(self):
        self.home.config(implementer=implementer_ok())
        self.home.slots([CROSS[1]])
        self.home.file_and_approve()
        self.serve()
        a = self.home.attempts()[0]
        self.assertEqual(a["status"], "succeeded")
        self.assertEqual({c["role"]: c["program"] for c in a["calls"]},
                         {"implementer": "fake", "reviewer": "fake-codex"})

    def test_each_slot_uses_its_own_pair(self):
        self.home.config(implementer={**implementer_ok(), "sleep": 1})
        self.home.slots(CROSS, parallel=2)
        self.home.file_and_approve(title="一"), self.home.file_and_approve(title="二")
        r = self.home.sia("serve", "--until-idle", timeout=300)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        pairs = sorted((a["slot"], json.dumps(a["programs"], sort_keys=True)) for a in self.home.attempts())
        self.assertEqual(pairs, [(0, json.dumps(CROSS[0], sort_keys=True)), (1, json.dumps(CROSS[1], sort_keys=True))])
        self.assertTrue(all(a["status"] == "succeeded" for a in self.home.attempts()))

    def test_old_single_program_config_is_unchanged(self):
        self.home.config(implementer=implementer_ok())
        self.home.file_and_approve()
        self.serve()
        a = self.home.attempts()[0]
        self.assertEqual(a["programs"], {"implementer": "fake", "reviewer": "fake"})
        self.assertNotIn("按程序分开记", self.home.sia("status", "--all").stdout)


# ====================================================================== fake Codex: failure, timeout, resume

class FakeCodexCalls(Case):
    def test_failure_is_reported_in_codex_words(self):
        self.home.config(implementer={"turns": [{"error": True}]})
        self.home.slots([CROSS[0]])
        self.home.file_and_approve()
        self.serve()
        a = self.home.attempts()[0]
        self.assertEqual(a["status"], "failed")
        self.assertEqual(a["calls"][0]["outcome"], "error")
        self.assertIn("Fake Codex failed", a["reason"])

    def test_timeout_is_still_the_kernels(self):
        self.home.config(implementer={"turns": [{"hang": True, "spawn_child": True}]})
        self.home.slots([CROSS[0]], call_timeout=3)
        self.home.file_and_approve()
        self.serve()
        a = self.home.attempts()[0]
        self.assertEqual(a["calls"][0]["outcome"], "timeout")
        self.assertEqual(a["status"], "failed")

    def test_answer_resumes_the_same_codex_session(self):
        impl = implementer_ok(extra_first=[{"ask": "要不要支持中文？", "result": {"skill": "implement"}}])
        impl["turns"] = impl["turns"][:1] + impl["turns"][2:]
        self.home.config(implementer=impl, decision={"answers": ["要。"]})
        self.home.slots([CROSS[0]])
        self.home.file_and_approve()
        self.serve()
        asked, answered = self.calls_by_role("implementer")[:2]
        self.assertTrue(asked["asked"])
        self.assertTrue(answered["answering"])
        self.assertEqual(answered["resumed"], asked["session"])  # the session record (under CODEX_HOME/sessions) was kept
        self.assertIn("要。", answered["session_prompts"][-1])
        self.assertFalse(answered["session_prompts"][-1].startswith(agents.CODEX_PREAMBLE))
        self.assertEqual(self.home.attempts()[0]["status"], "succeeded")


# ====================================================================== one program's quota is used up: new Runs use the other

class QuotaFallback(Case):
    def test_exhausted_program_pauses_the_attempt_and_new_attempts_use_the_other(self):
        self.home.config(implementer={"turns": [{"quota": True}]})
        self.home.slots([CROSS[0]])
        self.home.file_and_approve()
        r = self.serve(expect=3)
        a = self.home.attempts()[0]
        self.assertEqual(a["status"], "stopped")  # a used-up quota is not a failure: stop and wait for the reset (#38)
        self.assertEqual(a["stop_kind"], "plan")
        self.assertIn("The plan usage of fake Codex", a["reason"])
        self.assertIn("This work did not go wrong", a["reason"])
        self.assertTrue(self.home.events("program_exhausted"))
        self.assertIn("is used up", r.stdout)

        self.home.sia("abandon")
        self.home.config(implementer=implementer_ok())
        self.home.slots([CROSS[0]])
        self.home.file_and_approve(title="下一项")
        self.serve()
        b = self.home.attempts()[1]
        self.assertEqual(b["status"], "succeeded")
        self.assertEqual(b["programs"], {"implementer": "fake", "reviewer": "fake"})  # work goes on, on the other program
        notes = self.home.events("programs_assigned")[-1]["notes"]
        self.assertIn("is paused from new work; this Run uses fake Claude there instead", notes[0])

    def test_only_a_slot_that_names_both_programs_goes_on_with_one(self):
        both_codex = {"implementer": "fake-codex", "reviewer": "fake-codex"}
        team, a = agents.from_config({"slots": [both_codex, CROSS[0]], "behaviors": {}}), {}
        spent = {"fake-codex"}
        self.assertEqual([team.works(i, spent, spent) for i in (0, 1)], [False, True])
        self.assertFalse(team.works(1, {"fake", *spent}, spent))
        self.assertFalse(team.works(1, spent, set()), "its Runs failed: a person reads why first")
        team.assign(a, set(), spent)
        self.assertEqual(a, {"slot": 1, "programs": {"implementer": "fake", "reviewer": "fake"}})


# ====================================================================== command line, reading results, login files

class CodexPieces(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(os.path.realpath(tempfile.mkdtemp(prefix="sia-codex-")))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        (self.tmp / "attempt" / "impl").mkdir(parents=True)
        (self.tmp / "attempt" / "review").mkdir()
        self.inst = launcher.Instance("implementer", self.tmp / "attempt", self.tmp / "state", "codex",
                                      self.tmp / "codex-login")
        self.launch = agents.CodexAdapter().launch(self.inst, "做点事", Decimal("1"))

    def test_argv_keeps_kernel_in_charge(self):
        argv = agents.codex_argv(self.inst, "做点事")
        self.assertEqual(argv[:2], [str(agents.codex_binary()), "exec"])
        for flag in ("--json", "--ignore-user-config", "--ignore-rules", "--skip-git-repo-check"):
            self.assertIn(flag, argv)
        self.assertEqual(argv[argv.index("-s") + 1], "danger-full-access")
        self.assertEqual(argv[argv.index("-m") + 1], agents.CODEX_MODELS["implementer"])
        self.assertEqual(argv[-1], "做点事")
        sid = "01a25a24-1601-7c60-b1bb-d4e8913adeb8"
        resumed = agents.codex_argv(self.inst, "回答", sid)
        self.assertEqual(resumed[-3:], ["resume", sid, "回答"])
        with self.assertRaises(ValueError):
            launcher.checked_session_id("--last")
        with self.assertRaises(ValueError):
            agents.codex_argv(self.inst, "x", "--last")

    def test_parse_reads_answer_session_usage_and_failures(self):
        ok = "\n".join(json.dumps(e) for e in [
            {"type": "thread.started", "thread_id": "t-1"}, {"type": "turn.started"},
            {"type": "item.completed", "item": {"type": "command_execution", "command": "ls"}},
            {"type": "item.completed", "item": {"type": "agent_message", "text": "做完了"}},
            {"type": "turn.completed", "usage": {"input_tokens": 10, "cached_input_tokens": 4, "output_tokens": 3}}])
        out = agents.parse_codex_json(ok, 0)
        self.assertEqual((out.ok, out.output, out.session_id, out.session_total_usd), (True, "做完了", "t-1", Decimal("0")))
        self.assertEqual(out.usage, {"input_tokens": 10, "cached_input_tokens": 4, "output_tokens": 3})
        failed = "\n".join(json.dumps(e) for e in [
            {"type": "thread.started", "thread_id": "t-2"},
            {"type": "error", "message": "You've hit your usage limit."},
            {"type": "turn.failed", "error": {"message": "You've hit your usage limit."}}])
        out = agents.CodexAdapter().outcome(self.inst, failed, 1)
        self.assertEqual((out.ok, out.stop, out.model), (False, agents.Quota(), agents.CODEX_MODELS["implementer"]))
        self.assertEqual(agents.parse_codex_json("garbage", 1).session_total_usd, None)

    def test_profile_adds_codex_rules_only_for_codex(self):
        codex = launcher.build_profile(self.inst, launch=self.launch)
        claude_inst = launcher.Instance("implementer", self.tmp / "attempt", self.tmp / "state")
        claude = launcher.build_profile(claude_inst, launch=agents.ClaudeCodeAdapter().launch(claude_inst, "x", 1))
        for rule in ('com.apple.cfprefsd.agent', "(deny user-preference-write)", "(deny user-preference-read)",
                     '(preference-domain "com.openai.codex")', str(self.tmp / "codex-login" / "auth.json")):
            self.assertIn(rule, codex)
            self.assertNotIn(rule, claude)
        self.assertEqual(launcher.build_env(self.inst, self.launch)["CODEX_HOME"], str(agents.codex_home(self.inst)))

    def test_login_links_and_adopting_a_refreshed_login(self):
        launcher.prepare_state(self.inst, launch=self.launch)
        login, home = self.tmp / "codex-login", agents.codex_home(self.inst)
        for name in ("auth.json", "auth.json.lock", "auth.lock"):
            self.assertEqual(os.readlink(home / name), str(login / name))
        self.assertEqual((home / "config.toml").read_text(), "")
        self.assertEqual(launcher.adopt_login(self.inst, self.launch), "")  # still a link: nothing to store back
        link = home / "auth.json"
        link.unlink()
        link.write_text("新登录")  # Codex replaced it with its own new file
        self.assertEqual(launcher.adopt_login(self.inst, launcher.Launch(("true",))), "")  # no login file
        self.assertEqual(launcher.adopt_login(self.inst, self.launch), launcher.ADOPTED)
        self.assertEqual((login / "auth.json").read_text(), "新登录")
        self.assertEqual(os.readlink(link), str(login / "auth.json"))
        self.assertTrue(agents.codex_logged_in(login))

    def test_real_codex_in_config_without_sia_login_is_refused_with_the_command(self):
        home = Home()
        self.addCleanup(home.cleanup)
        home.config(implementer=implementer_ok())
        home.slots([{"implementer": "codex", "reviewer": "fake"}])
        home.gh.create_issue("x", "y")
        r = home.sia("run", "做点事")
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        if launcher.SYSTEM == "linux":  # a login would not help there
            return self.assertIn("Codex does not run on Linux", r.stdout)
        self.assertIn("SIA's own Codex login is not stored yet", r.stdout)
        self.assertIn(f"CODEX_HOME={os.path.realpath(home.path)}/codex-login", r.stdout)

    def test_bad_slots_are_refused_in_plain_words(self):
        for bad in ([], [{"implementer": "codex"}], "codex", [{"implementer": "gpt", "reviewer": "codex"}]):
            with self.subTest(bad=bad):
                with self.assertRaises(Exception) as e:
                    agents.from_config({"slots": bad})
                self.assertIn("SIA did not start", str(e.exception))


# ====================================================================== sandbox: preferences open only Codex's own domain

@unittest.skipUnless(Path("/usr/bin/sandbox-exec").exists(), "needs macOS sandbox-exec")
class CodexSandbox(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(os.path.realpath(tempfile.mkdtemp(prefix="sia-codex-sb-")))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        (self.tmp / "attempt" / "impl").mkdir(parents=True)
        (self.tmp / "attempt" / "review").mkdir()
        self.login = self.tmp / "codex-login"
        self.inst = launcher.Instance("implementer", self.tmp / "attempt", self.tmp / "state", "codex", self.login)
        self.launch = agents.CodexAdapter().launch(self.inst, "x", Decimal("1"))
        launcher.prepare_state(self.inst, launch=self.launch)

    def run_in(self, *argv: str) -> subprocess.CompletedProcess:
        return launcher.run_sandboxed(self.inst, list(argv), timeout=30, launch=self.launch)

    def test_other_apps_preferences_cannot_be_read_or_written(self):
        self.assertNotEqual(self.run_in("/usr/bin/defaults", "read", "com.apple.dock").returncode, 0)
        self.assertNotEqual(self.run_in("/usr/bin/defaults", "write", "com.sia.probe", "x", "1").returncode, 0)
        r = subprocess.run(["/usr/bin/defaults", "read", "com.sia.probe"], capture_output=True)
        self.assertNotEqual(r.returncode, 0)  # nothing was written outside the sandbox either

    def test_only_the_login_files_are_writable_in_the_login_dir(self):
        r = self.run_in("/bin/sh", "-c", f"echo x >> {agents.codex_home(self.inst)}/auth.json.lock && echo ok")
        self.assertEqual(r.returncode, 0, r.stderr)
        r = self.run_in("/bin/sh", "-c", f"echo x > {self.login}/other.txt")
        self.assertNotEqual(r.returncode, 0)
        self.assertFalse((self.login / "other.txt").exists())

    def test_codex_own_sandbox_cannot_nest_so_it_is_off(self):
        r = self.run_in("/usr/bin/sandbox-exec", "-p", "(version 1)(allow default)", "/bin/echo", "hi")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("Operation not permitted", r.stderr)


if __name__ == "__main__":
    unittest.main()
