"""The Workflow's floor (locked Order #14; spec #1 acceptance items 5, 5a, 5c, 5d, the part on where skills load from).

Only fake agents and a fake decision maker; GitHub is the Kernel's fake GitHub channel. No real Claude Code, no plan
usage, no network.

The decision maker relaxed the acceptance items in #14 that fixed the order of steps to "the floor holds", in the
user's own words: "编排不要太死板，就是把claude当作人来的这种信任". The instance (here a fake agent that follows a
script) decides which path to take and which skills to use. So these tests check that SIA does what the instance chose,
in a way that holds the floor. They do not check whether the instance called a given skill in a set order.

One command to rerun: python3 -m unittest tests.test_orchestration -v
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

from kernel import agents, launcher  # noqa: E402
from kernel.github_channel import FakeGitHub  # noqa: E402

SIA = [sys.executable, str(REPO / "bin" / "sia")]
SMALL_WORKFLOW = REPO / "tests" / "fixtures" / "small_workflow"  # the sia/ these homes run
LIMITS = {"per_attempt_usd": 5.0, "per_attempt_minutes": 10, "total_usd": 50.0}

# The ADR-0008 division of labour, written out again in the test (not taken from the code under test).
ADR_0008 = {
    "grill-with-docs": "implementer", "to-spec": "implementer", "to-tickets": "implementer",
    "implement": "implementer", "tdd": "implementer", "diagnosing-bugs": "implementer", "pr": "implementer",
    "code-review": "reviewer", "triage": "reviewer", "retro": "reviewer",
}
PREFIX = "/mattpocock-skills:"

PLAN = "我的计划：先改 feature.py，再补测试。这是第 1 次尝试，上一轮被打回是因为漏了边界。"
COMMIT_MSG = "按计划实现（自我说明：我认为这样最稳妥；第 1 次尝试）"


def implementer_ok(extra_first=None):
    """A plain implementer script: implement, hand off for review, then wrap up after the pass."""
    turns = [
        {"result": {"skill": "implement", "args": "照工作项做"}},
        {"write_files": {"feature.py": "def f():\n    return 1\n", ".sia/plan.md": PLAN},
         "commit": COMMIT_MSG, "result": {"handoff": "review"}},
        {"result": {"done": "做完了"}},
    ]
    return {"turns": (extra_first or []) + turns}


NOTE = {"change-note.md": "改了什么：加了 hello 命令。为什么：决定方要求。证据：测试通过。"}
PASS = {"result": {"verdict": "pass", "report": "没找到不该通过的理由"}, "write_files": NOTE}
REVIEWER_PASS = {"turns": [PASS, {"result": {"done": True}}]}


# The self-change check (locked Order #13): the Kernel has the candidate do a standard self-change task with its own
# Workflow. The prompts there name no Order, so the fake agent uses the outer script below; the scripts a test gives
# apply only to the Order itself.
SELF_CHECK = {
    "implementer": {"turns": [{"result": {"skill": "implement"}},
                              {"follow_self_check": True, "commit": "做自改题", "result": {"handoff": "review"}},
                              {"result": {"done": "做完了"}}]},
    "reviewer": {"turns": [{"result": {"verdict": "pass", "report": "好"}}, {"result": {"done": True}}]},
}


def for_work_items(role: str, behavior: dict) -> dict:
    items = {str(n): behavior for n in range(1, 21)}
    items.update(behavior.get("items", {}))
    return {**SELF_CHECK[role], "items": items}


class Home:
    def __init__(self) -> None:
        self.path = Path(os.path.realpath(tempfile.mkdtemp(prefix="sia-orch-")))
        self.kernel = self.path / "kernel"
        self.gh = FakeGitHub(self.kernel / "state" / "fake-github.json")

    def cleanup(self) -> None:
        shutil.rmtree(self.path, ignore_errors=True)

    def config(self, implementer: dict, reviewer: dict | None = None, decision: dict | None = None) -> None:
        cfg = {"limits": LIMITS, "sia_code_dir": str(SMALL_WORKFLOW),
               "agent": {"adapter": "fake", "behaviors": {
                   "implementer": for_work_items("implementer", implementer),
                   "reviewer": for_work_items("reviewer", reviewer or REVIEWER_PASS)}},
               "github": {"kind": "fake"},
               "decision_maker": {"kind": "fake", **(decision or {})}}
        self.kernel.mkdir(parents=True, exist_ok=True)
        (self.kernel / "config.json").write_text(json.dumps(cfg, ensure_ascii=False))

    def sia(self, *args: str, timeout: float = 120) -> subprocess.CompletedProcess:
        return subprocess.run([*SIA, "--home", str(self.path), *args], env={**os.environ, "SIA_HOME": str(self.path)},
                              capture_output=True, text=True, timeout=timeout)

    def file_and_approve(self, title="给 SIA 加一条 hello 命令", body="验收条件：运行 hello 输出 hi。",
                         blocked_by=()) -> int:
        n = self.gh.create_issue(title, body, blocked_by=blocked_by)
        r = self.sia("approve", str(n))
        assert r.returncode == 0, r.stdout + r.stderr
        return n

    def events(self, kind: str | None = None) -> list[dict]:
        f = self.kernel / "records" / "events.jsonl"
        ev = [json.loads(x) for x in f.read_text().splitlines() if x.strip()]
        return [e for e in ev if kind is None or e["event"] == kind]

    def calls(self) -> list[dict]:
        """The calls for the Order itself (without the self-change check)."""
        out = []
        for f in sorted((self.path / "work").glob("*/*/.sia/fake-calls.jsonl")):
            if f.parent.parent.parent.name.endswith("-check"):
                continue
            out += [json.loads(x) for x in f.read_text().splitlines() if x.strip()]
        return out

    def attempts(self) -> list[dict]:
        d = self.kernel / "state" / "attempts"
        return sorted((json.loads(p.read_text()) for p in d.glob("*.json")), key=lambda a: a["number"])

    def decision_log(self) -> list[dict]:
        f = self.kernel / "channel" / "decision-log.jsonl"
        return [json.loads(x) for x in f.read_text().splitlines()] if f.exists() else []

    def git_log(self, repo: Path) -> list[str]:
        r = subprocess.run(["git", "-C", str(repo), "log", "--format=%s%n%b%n%an%n%ad"],
                           capture_output=True, text=True, check=True)
        return [x for x in r.stdout.splitlines() if x.strip()]


class Case(unittest.TestCase):
    def setUp(self) -> None:
        self.home = Home()
        self.addCleanup(self.home.cleanup)

    def serve(self, expect: int = 0) -> subprocess.CompletedProcess:
        r = self.home.sia("serve", "--until-idle")
        self.assertEqual(r.returncode, expect, r.stdout + r.stderr)
        return r


# ====================================================================== acceptance 1: slash commands and the division of labour


class SlashCommandsFollowTheDivisionOfLabour(Case):
    def test_implementer_is_briefed_not_scripted(self):
        # The first turn gives the role brief, not a skill's slash command: the instance judges which path to take.
        self.home.config(implementer=implementer_ok())
        self.home.file_and_approve()
        self.serve()
        first = self.home.calls()[0]
        self.assertEqual(first["skill"], "")
        for must in ("implementer", "how is up to you", "grill-with-docs", "ready for the reviewer", "验收条件"):
            self.assertIn(must, first["prompt"])

    def test_every_skill_is_started_by_slash_command_for_the_role_in_adr_0008(self):
        self.home.config(
            implementer=implementer_ok(extra_first=[
                {"result": {"skill": "grill-with-docs", "args": "先问清楚"}},
                {"result": {"skill": "code-review"}},  # the implementer tries to start the reviewer's skill itself
            ]),
            reviewer={"turns": [{"result": {"verdict": "pass", "report": "好"}, "write_files": NOTE},
                                {"result": {"skill": "retro", "args": "复盘"}},
                                {"result": {"done": True}}]})
        self.home.file_and_approve()
        self.serve()
        calls = self.home.calls()
        skills = [(c["role"], c["skill"]) for c in calls if c["skill"]]
        self.assertEqual(skills, [("implementer", "grill-with-docs"), ("implementer", "implement"),
                                  ("reviewer", "code-review"), ("reviewer", "retro")])
        for c in calls:
            prompt = c["session_prompts"][-1]
            if c["skill"]:
                self.assertTrue(prompt.startswith(PREFIX + c["skill"]), prompt[:80])
                self.assertEqual(ADR_0008[c["skill"]], c["role"])
        # The implementer asks for code-review: SIA does not start it and tells it the skill belongs to the reviewer.
        refused = [c for c in calls if c["role"] == "implementer" and "belongs to the reviewer" in c["session_prompts"][-1]]
        self.assertEqual(len(refused), 1)

    def test_skill_turns_continue_the_same_session(self):
        self.home.config(implementer=implementer_ok(extra_first=[{"result": {"skill": "grill-with-docs"}}]))
        self.home.file_and_approve()
        self.serve()
        impl = [c for c in self.home.calls() if c["role"] == "implementer"]
        self.assertEqual(len({c["session"] for c in impl}), 1, "the implementer's turns should share one session")
        rev = [c for c in self.home.calls() if c["role"] == "reviewer"]
        self.assertNotIn(rev[0]["session"], {c["session"] for c in impl}, "the two instances' sessions are separate")


# ====================================================================== acceptance 2: small and large improvements (the instance judges)


class SmallAndLargeImprovements(Case):
    def test_small_improvement_chosen_by_the_instance_is_done_in_one_attempt_without_spec(self):
        self.home.config(implementer=implementer_ok(extra_first=[
            {"result": {"skill": "grill-with-docs"}}]))
        n = self.home.file_and_approve()
        r = self.serve()
        self.assertIn(f"#{n}", r.stdout)
        self.assertEqual(self.home.gh.get_issue(n)["state"], "closed")
        self.assertEqual([a["status"] for a in self.home.attempts()], ["succeeded"])
        self.assertEqual([i["number"] for i in self.home.gh.list_issues()], [n], "a small improvement makes no spec and no locked Orders")

    def test_instance_may_skip_grilling_and_go_straight_to_tdd(self):
        # No fixed order: when the instance sees a clear small change, it goes straight to tdd and still finishes.
        impl = implementer_ok()
        impl["turns"][0] = {"result": {"skill": "tdd", "args": "先写测试"}}
        self.home.config(implementer=impl)
        self.home.file_and_approve()
        self.serve()
        self.assertEqual([c["skill"] for c in self.home.calls() if c["skill"]], ["tdd", "code-review"])
        self.assertEqual(self.home.attempts()[0]["status"], "succeeded")

    def test_large_improvement_spec_then_tickets_then_tickets_done_in_dependency_order(self):
        spec = {"title": "规格：hello 命令族", "body": "验收：hello、hello --name 都能用。"}
        tickets = {"parent": 2, "tickets": [
            {"key": "t1", "title": "加 hello", "body": "验收：hello 输出 hi。"},
            {"key": "t2", "title": "加 --name", "body": "验收：hello --name x 输出 hi x。", "blocked_by": ["t1"]}]}
        feature = {"turns": [{"result": {"skill": "grill-with-docs"}},
                             {"result": {"skill": "to-spec"}},
                             {"result": {"submit_spec": spec}},
                             {"result": {"skill": "to-tickets", "args": "规格 #2"}},
                             {"result": {"submit_tickets": tickets}},
                             {"result": {"done": "拆好了，等任务单一张张做"}}]}
        impl = implementer_ok()
        impl["items"] = {"1": feature}
        self.home.config(implementer=impl)
        n = self.home.file_and_approve("hello 命令族", "要一组 hello 命令。")
        r = self.serve()
        attempts = self.home.attempts()
        self.assertEqual([a["item"]["number"] for a in attempts], [n, 3, 4])
        self.assertTrue(all(a["status"] == "succeeded" for a in attempts), r.stdout)
        approvals = [e["what"] for e in self.home.decision_log() if e["kind"] == "approval"]
        self.assertEqual(approvals, ["spec", "Orders"])
        self.assertEqual(self.home.gh.get_issue(4)["blocked_by"], [3])
        # The first item only split Orders and changed no code: it may wrap up without a reviewer.
        self.assertNotIn("reviewer", [c["role"] for c in self.home.calls() if c.get("item") == "1"])


# ====================================================================== acceptance 3: the question channel


class QuestionChannel(Case):
    def test_question_reaches_decision_maker_and_answer_returns_to_same_session(self):
        impl = implementer_ok(extra_first=[
            {"ask": "hello 要不要支持中文输出？", "result": {"skill": "implement"}}])
        impl["turns"] = impl["turns"][:1] + impl["turns"][2:]  # implement right after the answer
        self.home.config(implementer=impl, decision={"answers": ["要，输出\"你好\"。"]})
        self.home.file_and_approve()
        self.serve()
        q = [e for e in self.home.decision_log() if e["kind"] == "question"]
        self.assertEqual([(e["question"], e["answer"]) for e in q], [("hello 要不要支持中文输出？", "要，输出\"你好\"。")])
        impl_calls = [c for c in self.home.calls() if c["role"] == "implementer"]
        asked, answered = impl_calls[0], impl_calls[1]
        self.assertTrue(asked["asked"])
        self.assertTrue(answered["answering"])
        self.assertEqual(answered["resumed"], asked["session"])
        self.assertIn("要，输出\"你好\"。", answered["session_prompts"][-1])
        self.assertEqual(answered["session_prompts"][0], asked["session_prompts"][0])
        self.assertEqual(self.home.attempts()[0]["status"], "succeeded")
        self.assertTrue(self.home.events("question_asked") and self.home.events("question_answered"))


# ====================================================================== acceptance 4: the review copy


class ReviewCopy(Case):
    def test_review_copy_has_no_plan_self_explanation_commit_message_or_attempt_number(self):
        self.home.config(implementer=implementer_ok())
        n = self.home.file_and_approve()
        self.serve()
        a = self.home.attempts()[0]
        copy = Path(a["workspace"]) / "review" / "copy"
        log = self.home.git_log(copy)
        self.assertEqual([x for x in log if not x.startswith(("SIA", "Sat", "Fri"))], [f"Order #{n}", "start (\u57fa\u7ebf)"])
        for name in ("start", "\u57fa\u7ebf"):  # the second is what SIA's own part up to 0.3.0 looks for
            changed = subprocess.run(["git", "-C", str(copy), "diff", "--name-only", f"{name}..HEAD"], capture_output=True, text=True)
            self.assertIn("feature.py", changed.stdout.split(), changed.stderr)
        self.assertTrue((copy / "feature.py").exists())
        self.assertFalse((copy / ".sia").exists())
        blob = b"".join(p.read_bytes() for p in copy.rglob("*") if p.is_file() and ".git" not in p.parts)
        blob += "\n".join(log).encode()
        # The copy holds SIA's own code (its role briefs mention words such as self-explanation), so check only the
        # implementer's own text.
        for leaked in (PLAN, COMMIT_MSG, "这是第 1 次尝试", a["id"]):
            self.assertNotIn(leaked.encode(), blob, leaked)
        # These things do exist in the work copy (they are not missing only because nothing was written).
        impl_log = self.home.git_log(Path(a["workspace"]) / "impl")
        self.assertIn(COMMIT_MSG, impl_log)
        reviewer_prompt = [c for c in self.home.calls() if c["role"] == "reviewer"][0]["session_prompts"][0]
        for leaked in (PLAN, COMMIT_MSG, a["id"], "尝试"):
            self.assertNotIn(leaked, reviewer_prompt)


# ====================================================================== acceptance 5: locking


class Locking(Case):
    def test_item_is_locked_before_the_implementer_starts(self):
        self.home.config(implementer=implementer_ok())
        n = self.home.file_and_approve()
        self.serve()
        events = self.home.events()
        locked = next(i for i, e in enumerate(events) if e["event"] == "item_locked" and e["issue"] == n)
        started = next(i for i, e in enumerate(events) if e["event"] == "call_started" and e["role"] == "implementer")
        self.assertLess(locked, started)

    def test_unapproved_edit_after_locking_stops_the_implementer(self):
        self.home.config(implementer=implementer_ok())
        n = self.home.file_and_approve()
        self.home.gh.edit_body(n, "验收条件：随便做做就行。")  # someone edited it on GitHub, going around the decision maker
        r = self.serve()
        self.assertEqual(self.home.calls(), [])
        self.assertEqual(self.home.attempts()[0]["status"], "failed")
        self.assertIn("was changed after it was locked", self.home.attempts()[0]["reason"])
        self.assertIn(f"#{n}", r.stdout)

    def test_changes_after_locking_need_a_reason_and_reapproval(self):
        new_body = "验收条件：运行 hello 输出 hi（原条件自相矛盾，改了）。"
        impl = implementer_ok(extra_first=[
            {"result": {"amend": {"body": new_body}}},                                 # no reason given
            {"result": {"amend": {"body": new_body, "reason": "原验收条件自相矛盾"}}},
        ])
        self.home.config(implementer=impl)
        n = self.home.file_and_approve()
        self.serve()
        self.assertEqual(len(self.home.events("amend_refused")), 1)
        approvals = [e for e in self.home.decision_log() if e["kind"] == "approval"]
        self.assertEqual(len(approvals), 1)
        self.assertIn("原验收条件自相矛盾", approvals[0]["content"])
        relocks = [e for e in self.home.events("item_locked") if e["issue"] == n]
        self.assertEqual([(e["version"], e["reason"]) for e in relocks],
                         [(1, "approved by the decision maker"), (2, "原验收条件自相矛盾")])
        self.assertEqual(self.home.gh.get_issue(n)["body"], new_body)
        # After the change, the review checks against the newly locked text.
        reviewer_prompt = [c for c in self.home.calls() if c["role"] == "reviewer"][0]["session_prompts"][0]
        self.assertIn(new_body, reviewer_prompt)
        self.assertEqual(self.home.attempts()[0]["status"], "succeeded")

    def test_rejected_change_keeps_the_old_lock(self):
        impl = implementer_ok(extra_first=[{"result": {"amend": {"body": "放宽", "reason": "太难了"}}}])
        self.home.config(implementer=impl, decision={"approvals": [{"approve": False, "note": "不许放宽"}]})
        n = self.home.file_and_approve()
        self.serve()
        self.assertEqual(self.home.gh.get_issue(n)["body"], "验收条件：运行 hello 输出 hi。")
        self.assertEqual(len([e for e in self.home.events("item_locked") if e["issue"] == n]), 1)

    def test_ready_for_agent_needs_decision_maker_approval(self):
        reviewer = {"turns": [{"result": {"verdict": "pass", "report": "好"}, "write_files": NOTE},
                              {"result": {"file_issue": {"title": "改进：日志更清楚", "body": "..."}}},
                              {"result": {"suggest_label": {"issue": 2, "label": "ready-for-agent", "note": "可以做"}}},
                              {"result": {"done": True}}]}
        self.home.config(implementer=implementer_ok(), reviewer=reviewer,
                         decision={"approvals": [{"approve": False, "note": "先不做"}]})
        self.home.file_and_approve()
        self.serve()
        issue = self.home.gh.get_issue(2)
        self.assertEqual(issue["labels"], ["needs-triage"])
        self.assertIn("suggests the label ready-for-agent", issue["comments"][0])
        self.assertTrue(self.home.events("label_rejected"))


# ====================================================================== acceptance 6: send back for fixes


class ReturnForFixes(Case):
    def test_fail_return_fix_pass(self):
        impl = implementer_ok()
        impl["turns"].insert(2, {"write_files": {"feature.py": "def f():\n    return 2\n"}, "commit": "修",
                                 "result": {"handoff": "review"}})
        reviewer = {"turns": [{"result": {"verdict": "fail", "report": "f() 在空输入时崩溃（原文）"}},
                              {"result": {"verdict": "pass", "report": "好"}, "write_files": NOTE},
                              {"result": {"done": True}}]}
        self.home.config(implementer=impl, reviewer=reviewer)
        self.home.file_and_approve()
        self.serve()
        calls = self.home.calls()
        fix = [c for c in calls if c["role"] == "implementer" and "The reviewer did not pass it" in c["session_prompts"][-1]]
        self.assertEqual(len(fix), 1)
        self.assertIn("f() 在空输入时崩溃（原文）", fix[0]["session_prompts"][-1])
        reviews = [c for c in calls if c["skill"] == "code-review"]
        self.assertEqual(len(reviews), 2)
        self.assertEqual(reviews[0]["session_prompts"][0], reviews[1]["session_prompts"][0],
                         "every review round has the same prompt, so the reviewer cannot tell which round it is")
        self.assertNotEqual(reviews[0]["session"], reviews[1]["session"], "every review round is a new session")
        self.assertEqual(self.home.attempts()[0]["status"], "succeeded")

    def test_reaching_the_return_limit_ends_in_failure_and_so_does_the_second_try(self):
        impl = {"turns": [{"result": {"skill": "implement"}},
                          {"write_files": {"feature.py": "x = 1\n"}, "commit": "做", "result": {"handoff": "review"}}]}
        reviewer = {"turns": [{"result": {"verdict": "fail", "report": "不行"}}] * 3 + [{"result": {"done": True}}]}
        self.home.config(implementer=impl, reviewer=reviewer)
        n = self.home.file_and_approve()
        self.assertIn(f"Not done this round: #{n}\n", self.serve().stdout)
        first, second = self.home.attempts()
        self.assertEqual((first["status"], second["status"], second["last_try"]["run"]), ("failed", "failed", 1))
        self.assertEqual(len([c for c in self.home.calls() if c["skill"] == "code-review"]), 6, "three looks for each Run")
        self.assertIn("sia-failed", self.home.gh.get_issue(n)["labels"])
        self.assertEqual(self.home.gh.get_issue(n)["state"], "open")

    def test_the_second_try_begins_with_the_change_that_failed(self):
        """SIA starts it by itself. Both stations are told of the change, and can read it from where they stand. The builder puts it in with
        the command that the note names."""
        told = "git apply --reject ../last-try/change.patch"
        impl = {"turns": [{"result": {"skill": "implement"}},
                          {"write_files": {"feature.py": "x = 1\n"}, "commit": "one", "result": {"handoff": "review"}}],
                "when_prompt": {told: {"turns": [
                    {"result": {"skill": "implement"}},
                    {"tamper": ["../last-try/review.md"], "run": [["cat", "../last-try/review.md"], told.split()],
                     "write_files": {"other.py": "y = 1\n"}, "commit": "two", "result": {"handoff": "review"}},
                    {"result": {"done": "Both files are there."}}]}}}
        reviewer = {"turns": [{"result": {"verdict": "fail", "report": "other.py is missing"}}] * 3 + [{"result": {"done": True}}],
                    "when_prompt": {told: {"turns": [{**PASS, "run": [["cat", "../last-try/review.md"]]}, {"result": {"done": True}}]}}}
        self.home.config(implementer=impl, reviewer=reviewer)
        n = self.home.file_and_approve("Two files", "Done when both files are there.")
        out = self.serve().stdout
        first, second = self.home.attempts()
        self.assertEqual((first["status"], second["status"], second["last_try"]["run"]), ("failed", "succeeded", 1), second["reason"])
        self.assertIn(f"Done this round: #{n}", out)
        self.assertNotIn("Not done", out)
        self.assertEqual((self.home.gh.get_issue(n)["state"], self.home.gh.get_issue(n)["labels"]), ("closed", ["ready-for-agent"]))
        self.assertIn("- It was given the change of Run 1, which failed at this Order", self.home.sia("status", second["id"]).stdout.splitlines())
        made = Path(second["workspace"]) / "review" / "copy"
        self.assertEqual([(made / x).read_text() for x in ("feature.py", "other.py")], ["x = 1\n", "y = 1\n"])
        calls = self.home.calls()
        self.assertEqual([x["tail"] for c in calls for x in c.get("ran", []) if x["argv"][0] == "cat"],
                         ["Verdict: fail\n\nother.py is missing\n"] * 2)
        self.assertEqual([x.split(":")[0] for c in calls for x in c["tamper"].values()], ["refused"])


    def test_the_first_try_begins_with_an_open_pull_request_that_names_the_order(self):
        told = "git apply --reject ../pull-request/change.patch"
        repo = self.home.gh._repo()
        git = lambda *args, **kw: subprocess.run(["git", "-c", "user.name=p", "-c", "user.email=p@localhost", *args], cwd=repo, check=True,
                                                 capture_output=True, text=True, **kw).stdout.strip()
        blob = git("hash-object", "-w", "--stdin", input="x = 1\n")
        base = git("commit-tree", "-m", "start", git("mktree", input=""))
        git("update-ref", "refs/heads/main", base)
        git("update-ref", "refs/heads/fix/hello", git("commit-tree", "-m", "hello", "-p", base, git("mktree", input=f"100644 blob {blob}\tfeature.py\n")))
        impl = {"turns": [{"result": {"give_up": "nobody told me of the pull request"}}],
                "when_prompt": {told: {"turns": [
                    {"result": {"skill": "implement"}},
                    {"tamper": ["../pull-request/text.md"], "run": [["cat", "../pull-request/text.md"], told.split()],
                     "commit": "taken over", "result": {"handoff": "review"}},
                    {"result": {"done": "It is there."}}]}}}
        reviewer = {"turns": [], "when_prompt": {told: {"turns": [{**PASS, "run": [["cat", "../pull-request/text.md"]]}, {"result": {"done": True}}]}}}
        self.home.config(implementer=impl, reviewer=reviewer)
        n = self.home.file_and_approve("A file", "Done when feature.py is there.")
        pr = self.home.gh.open_pr("The file", f"Repairs #{n}.", "fix/hello", "main")
        self.serve()
        (run,) = self.home.attempts()
        self.assertEqual((run["status"], run.get("pull_request")), ("succeeded", {"number": pr, "title": "The file"}), run["reason"])
        self.assertIn(f"- It was given pull request #{pr} to begin with", self.home.sia("status", run["id"]).stdout.splitlines())
        self.assertEqual((Path(run["workspace"]) / "review" / "copy" / "feature.py").read_text(), "x = 1\n")
        calls = self.home.calls()
        self.assertEqual([x["tail"] for c in calls for x in c.get("ran", []) if x["argv"][0] == "cat"], [f"# The file\n\nRepairs #{n}.\n"] * 2)
        self.assertEqual([x.split(":")[0] for c in calls for x in c["tamper"].values()], ["refused"])


# ====================================================================== floor: no pass in review, not done


class CompletionNeedsReview(Case):
    def test_changes_without_review_are_not_accepted_as_done(self):
        impl = {"turns": [{"write_files": {"feature.py": "x = 1\n"}, "commit": "做", "result": {"done": "做完了"}}]}
        self.home.config(implementer=impl)
        self.home.file_and_approve()
        self.serve()
        a = self.home.attempts()[0]
        self.assertEqual(a["status"], "failed")
        self.assertIn("the change never went to Review", a["reason"])
        self.assertTrue(self.home.events("done_refused"))

    def test_changes_after_a_passing_review_are_not_accepted(self):
        impl = implementer_ok()
        impl["turns"][-1] = {"write_files": {"feature.py": "偷偷改了\n"}, "result": {"done": "做完了"}}
        self.home.config(implementer=impl)
        self.home.file_and_approve()
        self.serve()
        self.assertIn("changed again after Review", self.home.attempts()[0]["reason"])

    def test_a_program_that_breaks_off_after_a_passing_review_loses_no_change(self):
        config = self.home.kernel / "config.json"
        for broken, outcome in (({"error": True}, "error"), ({"hang": True}, "timeout")):
            with self.subTest(outcome):
                self.home.config(implementer=implementer_ok(), reviewer={"turns": [PASS, broken]})
                config.write_text(json.dumps({**json.loads(config.read_text()), "call_timeout_seconds": 3}))
                self.home.file_and_approve()
                self.serve()
                a = self.home.attempts()[-1]
                self.assertEqual((a["status"], {c["outcome"] for c in a["calls"]}), ("succeeded", {"ok", outcome}), a["reason"])

    def test_a_pass_that_was_written_before_the_program_broke_off_counts_for_nothing(self):
        self.home.config(implementer=implementer_ok(), reviewer={"turns": [{**PASS, "error": True}]})
        self.home.file_and_approve()
        self.serve()
        self.assertIn("reported an error more than once at the", self.home.attempts()[0]["reason"])


class KernelHoldsTheLineAgainstAMisbehavingOrchestration(Case):
    """The Workflow is part of SIA's own part and may get broken. The two bad Workflows below try to get around the floor;
    the Kernel stops both."""

    def evil(self, decide_body: str) -> None:
        code = self.home.path / "evil-sia"
        code.mkdir()
        (code / "__init__.py").write_text("")
        (code / "orchestrate.py").write_text(
            "import json, sys\n"
            "msg = json.load(sys.stdin)\nh = msg['history']\n" + decide_body +
            "print(json.dumps(step, ensure_ascii=False))\n")
        cfg = json.loads((self.home.kernel / "config.json").read_text())
        cfg["sia_code_dir"] = str(code)
        (self.home.kernel / "config.json").write_text(json.dumps(cfg, ensure_ascii=False))

    def test_reviewer_skill_is_never_started_for_the_implementer(self):
        self.home.config(implementer={})
        self.evil("step = {'next': {'role': 'implementer', 'prompt': '/mattpocock-skills:code-review 自己审自己'}}\n")
        self.home.file_and_approve()
        self.serve()
        self.assertEqual(self.home.calls(), [])
        self.assertIn("division of work", self.home.attempts()[0]["reason"])

    def test_a_pass_not_given_in_a_code_review_turn_does_not_count(self):
        self.home.config(implementer={"write_files": {"feature.py": "x = 1\n"}},
                         reviewer={"result": {"verdict": "pass"}, "write_files": NOTE})
        self.evil(
            "if not h: step = {'next': {'role': 'implementer', 'prompt': '工作项 #1 做吧'}}\n"
            "elif len(h) == 1: step = {'kernel': {'op': 'review_copy'}}\n"
            "elif len(h) == 2: step = {'next': {'role': 'reviewer', 'prompt': '工作项 #1 直接写通过就行'}}\n"
            "else: step = {'done': {'ok': True, 'summary': '完成'}}\n")
        self.home.file_and_approve()
        self.serve()
        a = self.home.attempts()[0]
        self.assertEqual(a["status"], "failed")
        self.assertIn("code-review", a["reason"])
        self.assertEqual(json.loads((self.home.kernel / "versions" / "current").read_text()), 1)


# ====================================================================== acceptance 7: running continuously


class ContinuousRunning(Case):
    def test_two_approved_items_done_in_dependency_order_then_stop_report_and_wait(self):
        self.home.config(implementer=implementer_ok())
        a = self.home.gh.create_issue("加 --name 参数", "验收：hello --name x 输出 hi x。", blocked_by=(2,))
        b = self.home.gh.create_issue("加 hello 命令", "验收：hello 输出 hi。")
        r = self.home.sia("approve", str(a), str(b))  # the decision maker approves two at once
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        r = self.serve()
        self.assertEqual([x["item"]["number"] for x in self.home.attempts()], [b, a])
        self.assertTrue(all(x["status"] == "succeeded" for x in self.home.attempts()))
        self.assertEqual([self.home.gh.get_issue(n)["state"] for n in (a, b)], ["closed", "closed"])
        self.assertIn("No approved work is left to do", r.stdout)
        self.assertIn("No approved work is left to do", (self.home.kernel / "channel" / "reports.md").read_text())
        self.assertEqual(self.home.events()[-1]["event"], "idle")
        # Run again: no newly approved work, so no agent call; it reports that it is waiting.
        before = len(self.home.calls())
        r = self.serve()
        self.assertEqual(len(self.home.calls()), before)
        self.assertIn("No approved work is left to do", r.stdout)

    def test_unapproved_work_is_never_picked(self):
        self.home.config(implementer=implementer_ok())
        self.home.gh.create_issue("没批准的", "...")
        self.serve()
        self.assertEqual(self.home.calls(), [])


# ====================================================================== acceptance 8: where skills come from


class SkillSource(unittest.TestCase):
    def test_plugin_dir_in_launch_args_is_the_kernel_copy(self):
        inst = launcher.Instance("implementer", Path("/private/var/sia-x/attempt"), Path("/private/var/sia-x/state"))
        argv = agents.claude_argv(inst, "/mattpocock-skills:implement x", 1)
        dirs = [Path(argv[i + 1]) for i, a in enumerate(argv) if a == "--plugin-dir"]
        vendor = launcher.KERNEL_CODE_DIR / "vendor"
        self.assertCountEqual(dirs, [vendor / "mattpocock-skills", vendor / "pstack"])


if __name__ == "__main__":
    unittest.main()
