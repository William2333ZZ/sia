"""The Kernel parts a real run needs, with fake agents only and no cost:

- The real decision maker channel ("decision_maker": {"kind": "cli"}): when an instance asks, or wants the decision maker's
approval, the Run stops at "waiting for the decision maker",
  with no time and no cost counted; the decision maker reads `sia inbox` and answers each item; after `sia resume` the answer
  goes back to the same session, and nothing done is done again.
- The real GitHub channel ("github": {"kind": "gh"}): a fake gh program checks how the Kernel calls gh;
  one more live test runs only with SIA_LIVE_GITHUB=1: it creates a test issue in a real repo, goes through the ops, then closes
  it.
- Each Run keeps one end record; step records are kept by Run number for a long time; a failed check of the skill copies gives a
plain refusal;
  .DS_Store in the copies is not a change; `sia approve` and a running SIA exclude each other.

Rerun with one command: python3 -m unittest tests.test_real_channels -v
"""

from __future__ import annotations

import dataclasses
import fcntl
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import unittest
import unittest.mock
from types import SimpleNamespace
from decimal import Decimal
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

from kernel import agents, calls, decision, desks, launcher, limits, ops, order_queue, resuming, runs, supervisor, workflow_host  # noqa: E402
from kernel import github_channel  # noqa: E402
from kernel.github_channel import FakeGitHub, GhGitHub, calls_nobody  # noqa: E402
from kernel.records import Record  # noqa: E402
from tests.test_orchestration import Home, implementer_ok  # noqa: E402

SPEC = {"title": "hello 命令的规格", "body": "验收条件：运行 hello 输出 hi。"}


class Case(unittest.TestCase):
    def setUp(self) -> None:
        self.home = Home()
        self.addCleanup(self.home.cleanup)

    def config(self, implementer: dict, **kw) -> None:
        self.home.config(implementer=implementer, decision={"kind": "cli"}, **kw)

    def sia(self, *args: str, expect: int) -> str:
        r = self.home.sia(*args)
        self.assertEqual(r.returncode, expect, r.stdout + r.stderr)
        return r.stdout

    def inbox(self) -> list[dict]:
        f = self.home.kernel / "channel" / "inbox.json"
        return json.loads(f.read_text())["items"] if f.exists() else []


# ====================================================================== the real decision maker channel


class DecisionMakerOnTheCommandLine(Case):
    def test_question_waits_for_the_decision_maker_then_goes_back_to_the_same_session(self):
        impl = implementer_ok(extra_first=[{"ask": "hello 要不要支持中文输出？", "result": {"skill": "implement"}}])
        impl["turns"] = impl["turns"][:1] + impl["turns"][2:]
        self.config(impl)
        n = self.home.file_and_approve()
        out = self.sia("serve", "--until-idle", expect=3)
        paused_wall = time.monotonic()
        self.assertIn("waiting for the decision maker", out)
        self.assertIn("sia inbox", out)
        self.assertNotIn("carries on by itself: Run 1", out, "it waits for an answer")
        a = self.home.attempts()[0]
        self.assertEqual(a["status"], "waiting")
        self.assertIsNone(a["supervisor_pid"])  # no process runs while waiting
        waited_at = a["active_seconds"]
        # The decision maker sees the question; before the answer, resuming is refused and no more agent calls are made.
        box = self.sia("inbox", expect=0)
        self.assertIn("hello 要不要支持中文输出？", box)
        self.assertIn("sia answer 1", box)
        self.assertIn("After that: The running SIA carries on by itself once Run 1 has all its answers; if SIA is not running, use `sia resume`.", box)
        calls_before = len(self.home.calls())
        self.assertIn("still waits for the decision maker to answer", self.sia("resume", expect=2))
        self.assertEqual(len(self.home.calls()), calls_before)
        self.assertIn("no item 9 waits for you", self.sia("answer", "9", "随便", expect=2))
        self.assertIn("Use sia answer", self.sia("accept", "1", expect=2))
        time.sleep(2)  # the time spent waiting does not count toward the time limit
        reply = self.sia("answer", "1", "要，输出\"你好\"。", expect=0)
        self.assertIn("Everything Run 1 waited for is answered. If `sia serve` is running, it carries it on by itself; "
                      "otherwise use `sia resume 1`.", reply)
        self.assertEqual(self.sia("inbox", expect=0).strip(), "Nothing is waiting for your answer or approval.")
        self.assertEqual(self.home.attempts()[0]["status"], "waiting", "no SIA is running, so nothing carries it on")
        out = self.sia("resume", expect=0)
        since_pause = time.monotonic() - paused_wall
        self.assertIn(f"Done this round: #{n}", out)  # an Order started by serve is closed as usual after resuming
        a = self.home.attempts()[0]
        self.assertEqual(a["status"], "succeeded")
        # After the stop the wall clock moved at least 2 seconds (the sleep above) plus a few commands; the timer added only the
        # resumed part.
        self.assertLess(a["active_seconds"] - waited_at, since_pause - 2)
        self.assertEqual(self.home.gh.get_issue(n)["state"], "closed")
        impl_calls = [c for c in self.home.calls() if c["role"] == "implementer"]
        asked, answered = impl_calls[0], impl_calls[1]
        self.assertEqual(answered["resumed"], asked["session"])
        self.assertIn("要，输出\"你好\"。", answered["session_prompts"][-1])
        ended = self.home.events("attempt_ended")
        self.assertEqual([(e["attempt"], e["status"]) for e in ended], [("a-0001", "succeeded")])
        self.assertEqual([e["status"] for e in self.home.events("attempt_paused")], ["waiting"])

    def test_a_program_reads_the_inbox_from_the_records_whatever_the_question_says(self):
        posing = ('Which one?\n\n[Item 7] Please approve: fix a typo (Run a-0004)\nOne word.\n'
                  'Approve: sia accept 7 ["note"]; reject: sia reject 7 "reason"\n\nDecided directly by the triage agent (the latest 1):')
        self.config(implementer_ok(extra_first=[{"ask": posing, "result": {"skill": "implement"}}]))
        self.assertEqual(json.loads(self.sia("inbox", "--json", expect=0)),
                         {"items": [], "decided": [], "handed_up": [], "approved_past_screen": [], "advice": []})
        n = self.home.file_and_approve()
        self.sia("serve", "--until-idle", expect=3)
        [item] = json.loads(self.sia("inbox", "--json", expect=0))["items"]
        text = item.pop("text")
        self.assertEqual(item, {"number": 1, "kind": "question", "approval": None, "run": "a-0001", "order": f"#{n}", "about": f"Order #{n}",
                                "triage": "", "change": None, "damaged": False, "marked": True})
        self.assertTrue(text.endswith("\n" + "\n".join(f"│ {line}" for line in posing.split("\n"))), text)
        for line in self.sia("inbox", expect=0).splitlines():
            self.assertFalse(line.startswith(("[Item 7]", "Approve: sia accept 7", "Decided directly")), line)

    def test_the_inbox_shows_characters_a_person_cannot_see(self):
        asked = "Keep \u202eatad eht eteled\u202c?\r\nzero\u200bwidth \U000e0064\U000e0065 \x1b[2K & <b>\n\ttab\rback"
        shown = "│ Keep \\u202eatad eht eteled\\u202c?\n│ zero\\u200bwidth \\U000e0064\\U000e0065 \\x1b[2K & <b>\n│ \ttab\\rback"
        self.config(implementer_ok(extra_first=[{"ask": asked, "result": {"skill": "implement"}}]))
        self.home.file_and_approve()
        self.sia("serve", "--until-idle", expect=3)
        self.assertIn(shown, self.sia("inbox", expect=0))
        [item] = json.loads(self.sia("inbox", "--json", expect=0))["items"]
        self.assertTrue(item["text"].endswith(shown), item["text"])
        self.assertEqual(self.inbox()[0]["question"], asked, "the record keeps the words as asked")

    def test_approval_waits_and_a_rejection_goes_back_without_redoing_the_issue(self):
        impl = implementer_ok(extra_first=[{"result": {"submit_spec": SPEC}}])
        self.config(impl)
        n = self.home.file_and_approve()
        self.sia("serve", "--until-idle", expect=3)
        items = self.inbox()
        self.assertEqual([(i["kind"], i["what"]) for i in items], [("approval", "spec")])
        [shown] = json.loads(self.sia("inbox", "--json", expect=0))["items"]
        title, _, body = items[0]["content"].partition("\n\n")
        number, _, title = title.partition(" ")
        self.assertEqual((shown["kind"], shown["about"]), ("approval", f"Approve this spec? {number} “{title}”"))
        self.assertTrue(shown["text"].endswith("\n".join(f"│ {line}" for line in body.split("\n"))), shown["text"])
        self.assertEqual(shown["order"], f"#{items[0]['issue']}", "the Order it asks about, not the one the Run works on")
        self.assertIn("sia reject 1", self.sia("inbox", expect=0))
        self.assertEqual(len(self.home.gh.list_issues()), 2)  # the Order + the spec
        self.assertIn("both need text", self.sia("reject", "1", expect=2))
        self.sia("reject", "1", "范围太大，只做 hello。", expect=0)
        self.sia("resume", expect=0)
        self.assertEqual(len(self.home.gh.list_issues()), 2)  # resuming did not create the spec again
        op = [h for h in self.home.attempts()[0]["history"] if h.get("kernel") == "submit_spec"]
        self.assertEqual(len(op), 1)
        self.assertFalse(op[0]["ok"])
        self.assertIn("范围太大，只做 hello。", op[0]["output"])
        nxt = [c for c in self.home.calls() if c["role"] == "implementer"][1]
        self.assertIn("范围太大，只做 hello。", nxt["prompt"])
        self.assertEqual(self.home.attempts()[0]["status"], "succeeded")
        self.assertEqual(self.home.gh.get_issue(n)["state"], "closed")

    def test_accept_locks_the_spec(self):
        self.config(implementer_ok(extra_first=[{"result": {"submit_spec": SPEC}}]))
        self.home.file_and_approve()
        self.sia("serve", "--until-idle", expect=3)
        self.sia("accept", "1", expect=0)
        self.sia("resume", expect=0)
        op = [h for h in self.home.attempts()[0]["history"] if h.get("kernel") == "submit_spec"][0]
        self.assertTrue(op["ok"])
        locked = json.loads((self.home.kernel / "state" / "items.json").read_text())
        self.assertIn(str(op["data"]["issue"]), locked)

    def test_abandon_while_waiting(self):
        self.config(implementer_ok(extra_first=[{"ask": "要不要做？"}]))
        self.home.file_and_approve()
        self.sia("serve", "--until-idle", expect=3)
        self.assertEqual(len(self.inbox()), 1)
        self.sia("abandon", expect=0)
        self.assertEqual(self.home.attempts()[0]["status"], "abandoned")
        # An abandoned Run's question no longer hangs in the to-do list and cannot be answered.
        self.assertEqual(self.sia("inbox", expect=0).strip(), "Nothing is waiting for your answer or approval.")
        self.assertIn("no item 1 waits for you", self.sia("answer", "1", "做", expect=2))

    def test_fake_decision_maker_has_no_inbox(self):
        self.home.config(implementer=implementer_ok())
        self.assertIn("The fake decision maker", self.sia("inbox", expect=0))
        self.assertIn("The fake decision maker", self.sia("answer", "1", "x", expect=2))


class StubKernel:
    """A Kernel with just enough for the Kernel ops: the test gives GitHub and the decision maker."""

    def __init__(self, root: Path) -> None:
        self.kernel_dir = root
        self.record = Record(root)
        self.saved = 0
        self.runs = SimpleNamespace(save=self.save)

    def save(self, a: dict) -> None:
        self.saved += 1


class FlakyGitHub(FakeGitHub):
    """Fails once on creating issue number fail_on (as if the network broke), then works."""

    def __init__(self, store: Path, fail_on: int) -> None:
        super().__init__(store)
        self.creates, self.fail_on = 0, fail_on

    def create_issue(self, *args, **kw) -> int:
        self.creates += 1
        if self.creates == self.fail_on:
            raise limits.ConfigError("GitHub 暂时连不上")
        return super().create_issue(*args, **kw)


class KernelOpsRecoverWithoutRedoing(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root)
        self.k = StubKernel(self.root / "kernel")
        self.gh = FlakyGitHub(self.root / "gh", fail_on=2)
        self.dm = decision.FakeDecisionMaker({}, self.k.kernel_dir)
        for name, value in (("channel", self.gh), ("decision_maker", self.dm)):
            patcher = unittest.mock.patch.object(workflow_host, name, lambda k, v=value: v)
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_tickets_created_before_a_failure_are_not_created_again(self):
        a = {"id": "a-0001", "phase": "work", "history": []}
        op = {"op": "submit_tickets", "parent": 7, "tickets": [
            {"key": "a", "title": "第一张", "body": "做 a"},
            {"key": "b", "title": "第二张", "body": "做 b", "blocked_by": ["a"]}]}
        first = ops.perform(self.k, a, op)
        self.assertFalse(first["ok"])
        self.assertIn("GitHub 暂时连不上", first["output"])
        self.assertGreater(self.k.saved, 0)  # the first one is saved as soon as it is created
        again = ops.perform(self.k, a, op)
        self.assertTrue(again["ok"], again["output"])
        self.assertEqual(sorted(i["title"] for i in self.gh.list_issues()), ["第一张", "第二张"])
        self.assertEqual(again["data"]["issues"]["b"], 2)
        self.assertEqual(self.gh.get_issue(2)["blocked_by"], [1])

    def test_check_phase_never_touches_github_or_the_decision_maker(self):
        a = {"id": "a-0001", "phase": "check", "check": {"history": []}}
        out = ops.perform(self.k, a, {"op": "file_issue", "title": "t", "body": "b"})
        self.assertFalse(out["ok"])
        self.assertIn("During the self-change check", out["output"])
        self.assertEqual(self.gh.list_issues(), [])
        a["check"]["history"].append({"role": "implementer", "question": "要不要问人？", "session": ""})
        step = workflow_host.pending_resume(self.k, a)
        self.assertIn("SIA's own self-change check", step["prompt"])
        self.assertFalse((self.k.kernel_dir / "channel" / "decision-log.jsonl").exists())

    def test_a_github_failure_while_settling_is_reported_plainly(self):
        n = self.gh.create_issue("x", "y")
        self.gh.close = lambda *a, **kw: (_ for _ in ()).throw(limits.ConfigError("GitHub 暂时连不上"))
        desks.Items(self.k.kernel_dir).set_approved(n, True)
        a = {"id": "a-0001", "status": "succeeded", "reason": "做完了", "item": {"number": n}}
        order_queue.settle_item(self.k, a, "")
        self.assertFalse(desks.Items(self.k.kernel_dir).get(n).get("approved"))
        self.assertIn(f"#{n} close", desks.todo_text(desks.sia(self.k)))


# ====================================================================== records and small fixes


class RecordsAndHousekeeping(Case):
    def test_one_end_record_per_attempt_and_process_records_by_attempt(self):
        self.home.config(implementer=implementer_ok())
        self.home.file_and_approve()
        self.sia("serve", "--until-idle", expect=0)
        ended = self.home.events("attempt_ended")
        self.assertEqual([(e["attempt"], e["status"]) for e in ended], [("a-0001", "succeeded")])
        # The work segment and the self-change check segment each have a segment record, but there is only one end record.
        self.assertEqual([e["phase"] for e in self.home.events("segment_ended")], ["work", "check"])
        logs = self.home.kernel / "runs" / "a-0001"
        files = sorted(p.name for p in logs.iterdir())
        calls = self.home.attempts()[0]["calls"]
        agent_logs = [f for f in files if f.endswith(("implementer.out", "reviewer.out"))]
        self.assertEqual(len(agent_logs), len(calls))  # one per call; resuming the same session does not overwrite it
        # The candidate checks the Kernel ran left a record too.
        self.assertEqual(len([f for f in files if f.endswith("-checks.out")]), 1)
        self.assertIn("001-orchestrator.out", files)
        self.assertIn(str(logs), self.sia("status", "--all", expect=0))

    def test_a_call_that_overshoots_its_budget_is_charged_in_full_and_flagged(self):
        # A sub-agent of the real Claude Code can make one call go past --max-budget-usd (measured in #15); the fake agent
        # copies this.
        impl = implementer_ok()
        impl["turns"][0] = {**impl["turns"][0], "cost": 6.0}
        self.home.config(implementer=impl)
        self.home.file_and_approve()
        self.sia("serve", "--until-idle", expect=3)
        over = self.home.events("call_over_budget")
        self.assertEqual([(e["max_budget_usd"], e["cost_usd"]) for e in over], [("5.0", "6.0")])
        a = self.home.attempts()[0]
        self.assertEqual((a["status"], a["spent_usd"]), ("limit_reached", "6.0"))
        # The overrun is recorded as is in internal records and events; the report writes no dollars (#38)
        self.assertNotIn("$", self.sia("status", "--all", expect=0))

    def test_approve_works_while_sia_is_running(self):
        # Approving works while SIA runs too (#39): the approval record has its own file lock and need not wait for the run lock.
        self.home.config(implementer=implementer_ok())
        n = self.home.gh.create_issue("x", "y")
        self.home.kernel.mkdir(parents=True, exist_ok=True)
        with open(self.home.kernel / "supervisor.lock", "w") as held:
            fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
            out = self.sia("approve", str(n), expect=0)
        self.assertIn(f"#{n} approved and locked", out)
        self.assertIn("ready-for-agent", self.home.gh.get_issue(n)["labels"])

    def test_resume_beside_sia_run_hands_nothing_over(self):
        self.home.config(implementer=implementer_ok())
        k = supervisor.Kernel(self.home.path)
        a = k.runs.create("cut off")
        k.runs.end_segment(a, runs.Paused.stopped("You stopped it."))
        k.lock()  # as `sia run` does
        self.assertIn("Type `sia resume 1` again when it has ended", self.sia("resume", "1", expect=2))
        self.assertEqual(resuming.requested(k), [])
        k.lock_file.close()
        k.lock(dispatches=True)  # as `sia serve` does
        self.sia("serve", expect=2)
        self.assertIn("SIA is running: Run 1 handed to it", self.sia("resume", "1", expect=0))
        self.assertEqual(resuming.requested(k), [a["id"]])
        k.lock_file.close()


class SkillCopyCheck(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(os.path.realpath(tempfile.mkdtemp(prefix="sia-copy-")))
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def test_ds_store_is_not_a_change(self):
        held = launcher.PLUGINS["mattpocock-skills"]
        copy = self.tmp / "copy"
        shutil.copytree(held.copy, copy)
        plugin = dataclasses.replace(held, copy=copy)
        (copy / ".DS_Store").write_bytes(b"\0\0\0\1Bud1")
        (copy / "skills" / ".DS_Store").write_bytes(b"x")
        plugin.verify()  # raises nothing
        (copy / "skills" / "extra.md").write_text("x")
        with self.assertRaises(launcher.PluginCopyChanged):
            plugin.verify()

    def test_changed_copy_gives_a_plain_refusal_not_a_crash(self):
        home = self.tmp / "home"
        (home / "kernel").mkdir(parents=True)
        (home / "kernel" / "config.json").write_text(json.dumps({
            "limits": {"per_attempt_usd": 1, "per_attempt_minutes": 1, "total_usd": 1},
            "agent": {"adapter": "claude-code"}, "linux": {"experimental": ["claude-code"]}}))
        held = launcher.PLUGINS["mattpocock-skills"]
        with unittest.mock.patch.dict(launcher.PLUGINS, {held.name: dataclasses.replace(held, sha256="0" * 64)}), \
                unittest.mock.patch.object(agents.ClaudeCodeAdapter, "unready", return_value=None):  # set up on this machine or not
            k = supervisor.Kernel(home)
            code, text = k.run("随便")
            self.assertEqual(code, runs.EXIT_REFUSED)
            self.assertIn("skill copy", text)
            self.assertIn("was changed", text)
            code, text = k.resume()
            self.assertEqual(code, runs.EXIT_REFUSED)
            self.assertIn("skill copy", text)
        self.assertFalse((home / "work").exists())  # nothing started

    def test_copy_changed_mid_attempt_ends_the_call_as_an_error(self):
        class Tampered(agents.ClaudeCodeAdapter):
            def launch(self, *a, **kw):
                raise launcher.PluginCopyChanged("SIA 没有启动 Claude Code：内核持有的技能副本被改动过。")

        k = supervisor.Kernel(self.tmp / "home2")
        a = {"id": "a-0001", "workspace": str(self.tmp / "ws"), "history": []}
        ending, result, _, _ = calls.call_agent(k, a, Tampered(), "implementer", "x", Decimal("1"), None, lambda: 1.0)
        self.assertEqual(ending, "error")
        self.assertIn("技能副本被改动过", result.output)


class InstanceUsesHomebrewTools(unittest.TestCase):
    def test_path_prefers_homebrew_and_gh_is_found_not_hardcoded(self):
        self.assertTrue(launcher.BASE_PATH.startswith("/opt/homebrew/bin:/usr/local/bin:"), "before the system's own")
        on_base = shutil.which("gh", path=launcher.BASE_PATH)
        if on_base:
            self.assertEqual(launcher.find("gh").path, on_base)
            self.assertIn(f"!{on_base} auth git-credential", launcher.gitconfig())
        src = (REPO / "kernel").rglob("*.py")
        hardcoded = [str(p) for p in src if "/opt/homebrew/bin/gh" in p.read_text()]
        self.assertEqual(hardcoded, [])


class InstanceRunsTheKernelsPython(unittest.TestCase):
    """What an instance gets when it types python3 (or python) in the sandbox is the Kernel's own interpreter, and it runs
    normally."""

    def test_python3_in_the_sandbox_is_the_kernels_interpreter(self):
        root = launcher.HOME / f".sia-pytest-{os.getpid()}"
        self.addCleanup(shutil.rmtree, root, True)
        attempt = root / "attempt"
        (attempt / "impl").mkdir(parents=True)
        (attempt / "review").mkdir()
        inst = launcher.Instance("implementer", attempt, root / "state")
        code = "import os, sys; print(os.path.realpath(sys.executable)); print(sys.version)"
        for name in ("python3", "python"):
            p = launcher.run_sandboxed(inst, ["/bin/sh", "-c", f"command -v {name}; {name} -c '{code}'"])
            self.assertEqual(p.returncode, 0, p.stderr)
            where, real, version = p.stdout.splitlines()[:3]
            self.assertEqual(where, str(inst.bin / name))
            self.assertEqual(real, os.path.realpath(sys.executable))
            self.assertEqual(version, sys.version.splitlines()[0])


# ====================================================================== the real GitHub channel (fake gh)


FAKE_GH = r'''#!/usr/bin/env python3
import json, sys
log, args = sys.argv[0] + ".log", sys.argv[1:]
stdin = "" if sys.stdin.isatty() else sys.stdin.read()
with open(log, "a") as f:
    f.write(json.dumps({"args": args, "stdin": stdin}) + "\n")
if args[:2] == ["issue", "create"]:
    print("https://github.com/o/r/issues/42")
elif args[:2] == ["issue", "view"]:
    if args[2] == "404":
        sys.stderr.write("GraphQL: Could not resolve to an issue or pull request with the number of 404.")
        sys.exit(1)
    print(json.dumps({"number": int(args[2]), "title": "t", "body": "b", "state": "OPEN",
                      "labels": [{"name": "needs-triage"}], "blockedBy": {"nodes": [{"number": 7}]},
                      "author": {"login": "o"}, "comments": [{"body": "c1", "author": {"login": "O"}}]}))
elif args[:2] == ["issue", "list"] and "all" in args:
    print(json.dumps([{"number": 3, "title": "t", "body": "b", "state": "CLOSED", "labels": [],
                       "blockedBy": {"nodes": []}, "author": {"login": "o"},
                       "comments": [{"body": "c0", "author": {"login": "o"}}, {"body": "c1", "author": {"login": "someone"}},
                                    {"body": "c2", "author": None}]}]))
elif args[:2] == ["issue", "list"] and "--search" in args:
    print(json.dumps([{"number": 3, "title": "t", "closedAt": "2026-02-04T05:06:07Z", "author": {"login": "o"}}]))
elif args[:2] == ["issue", "list"]:
    print(json.dumps([{"number": 3, "title": "t", "body": "b", "state": "OPEN", "labels": [],
                       "blockedBy": {"nodes": []}, "author": {"login": "o"}, "comments": []}]))
elif args[:1] == ["api"] and "/contents/NOPE.md" in args[1]:
    sys.stderr.write("gh: Not Found (HTTP 404)")
    sys.exit(1)
elif args[:1] == ["api"]:
    print("# goal", end="")
elif args[:2] == ["label", "list"]:
    print(json.dumps([{"name": "needs-triage"}]))
elif args[:2] == ["pr", "create"]:
    print("https://github.com/o/r/pull/77")
elif args[:2] == ["pr", "list"]:
    print("[]")
elif args[:2] == ["pr", "view"]:
    print(json.dumps({"number": int(args[2]), "title": "t", "body": "b", "headRefName": "sia/a-0001", "headRefOid": "abc123",
                      "baseRefName": "sia-live", "state": "MERGED", "comments": [{"body": "c"}]}))
elif args[:2] == ["issue", "edit"] and "boom" in args:
    sys.stderr.write("HTTP 422 something broke")
    sys.exit(1)
elif args[:3] == ["issue", "close", "13"] or args[:3] == ["issue", "comment", "14"]:
    sys.stderr.write("Post \"https://api.github.com/graphql\": EOF")
    sys.exit(1)
'''


class GhChannelWithFakeGh(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="sia-gh-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.gh_path = self.tmp / "gh"
        self.gh_path.write_text(FAKE_GH.replace("/usr/bin/env python3", sys.executable))
        self.gh_path.chmod(self.gh_path.stat().st_mode | stat.S_IEXEC)
        self.gh = GhGitHub("o/r", gh=str(self.gh_path))

    def log(self) -> list[dict]:
        f = Path(str(self.gh_path) + ".log")
        return [json.loads(x) for x in f.read_text().splitlines()] if f.exists() else []

    def test_operations_become_gh_commands_on_the_one_repo(self):
        n = self.gh.create_issue("标题", "正文\n第二行", labels=("sia-spec",), blocked_by=(7, 8))
        self.assertEqual(n, 42)
        issue = self.gh.get_issue(5)
        self.assertEqual(issue, {"number": 5, "title": "t", "body": "b", "labels": ["needs-triage"],
                                 "state": "open", "blocked_by": [7], "comments": ["c1"],
                                 "closed_at": None, "state_reason": None, "author": "o",
                                 "comment_authors": ["O"]})
        self.assertIsNone(self.gh.get_issue(404))
        self.assertEqual([i["number"] for i in self.gh.list_issues()], [3])
        self.gh.edit_body(5, "新正文")
        self.gh.add_label(5, "needs-triage")
        self.gh.remove_label(5, "needs-triage")
        self.gh.remove_label(5, "not-there")  # without this label it does nothing
        self.gh.comment(5, "评论")
        self.gh.close(5, "收尾")
        calls = self.log()
        self.assertTrue(all(c["args"][-2:] == ["-R", "o/r"] for c in calls))
        cmds = [c["args"][:-2] for c in calls]
        self.assertIn(["label", "create", "sia-spec", "--description", "A label SIA uses (the Kernel makes it when needed)"], cmds)
        create = next(c for c in calls if c["args"][:2] == ["issue", "create"])
        self.assertEqual(create["stdin"], "正文\n第二行")  # the body goes through standard input, not the command line
        self.assertIn("--blocked-by", create["args"])
        self.assertEqual(create["args"][create["args"].index("--blocked-by") + 1], "7,8")
        edits = [c["args"][:4] for c in calls if c["args"][:2] == ["issue", "edit"]]
        self.assertIn(["issue", "edit", "5", "--add-label"], edits)
        self.assertEqual(sum(1 for e in edits if e[3] == "--remove-label"), 1)
        self.assertIn(["issue", "close", "5"], cmds)
        self.assertEqual([c["stdin"] for c in calls if c["args"][:2] == ["issue", "comment"]], ["评论", "收尾"])

    def test_who_wrote_each_issue_and_comment_and_a_file_on_a_branch(self):
        """The goal repository (ADR-0024): closed issues too, who wrote what, and GOAL.md on main.
        Only the owner's comments come through (ADR-0036): not someone else's, not one with no author."""
        [issue] = self.gh.list_issues(state="all")
        self.assertEqual((issue["state"], issue["author"]), ("closed", "o"))
        self.assertEqual(list(zip(issue["comments"], issue["comment_authors"])), [("c0", "o")])
        self.assertEqual(self.gh.read_file("GOAL.md", "main"), "# goal")
        self.assertIsNone(self.gh.read_file("NOPE.md", "main"))
        with self.assertRaises(ValueError):
            self.gh.list_issues(state="closed; rm -rf /")
        calls = self.log()
        self.assertIn(["issue", "list", "--state", "all", "--author=o", "-L", "1000", "--json", GhGitHub.FIELDS,
                       "-R", "o/r"], [c["args"] for c in calls])  # only the owner's issues are asked for (ADR-0036)
        self.assertIn(["api", "repos/o/r/contents/GOAL.md?ref=main", "-H", "Accept: application/vnd.github.raw"],
                      [c["args"] for c in calls])  # gh api takes the repository in the path, not -R

    def test_what_was_finished_since_a_day_is_asked_for_by_a_search_of_the_owners_issues(self):
        self.assertEqual(self.gh.list_finished("2026-02-03"), [{"number": 3, "title": "t", "closed_at": "2026-02-04T05:06:07Z"}])
        self.assertEqual([c["args"] for c in self.log()],
                         [["issue", "list", "--state", "closed", "--author=o", "--search", "closed:>=2026-02-03 reason:completed",
                           "-L", "1000", "--json", "number,title,closedAt,author", "-R", "o/r"]])

    def test_labels_are_listed_and_made_on_the_one_repo(self):
        self.assertEqual(self.gh.labels(), ["needs-triage"])
        self.gh.create_label("project:front")
        self.assertEqual([c["args"] for c in self.log()],
                         [["label", "list", "--json", "name", "-L", "500", "-R", "o/r"],
                          ["label", "create", "project:front", "--description", "A label SIA uses (the Kernel makes it when needed)", "-R", "o/r"]])

    def test_pr_operations_become_gh_commands_on_the_one_repo(self):
        self.assertEqual(self.gh.open_pr("标题", "正文", "sia/a-0001", "sia-live"), 77)
        self.assertIsNone(self.gh.find_pr("sia/a-0001", "sia-live"))
        self.assertEqual({x: self.gh.get_pr(77)[x] for x in ("state", "sha")}, {"state": "merged", "sha": "abc123"})
        self.gh.edit_pr(77, "新标题", "新正文")
        self.gh.pr_comment(77, "评论")
        self.gh.merge_pr(77, "abc123", "第 2 版：说明", "合并说明")
        self.gh.close_pr(77, "原因")
        calls = self.log()
        self.assertTrue(all(c["args"][-2:] == ["-R", "o/r"] for c in calls))
        cmds = [c["args"][:-2] for c in calls]
        self.assertIn(["pr", "create", "--base", "sia-live", "--head", "sia/a-0001", "--title", "标题",
                       "--body-file", "-"], cmds)
        self.assertIn(["pr", "list", "--head", "sia/a-0001", "--base", "sia-live", "--state", "all", "--json",
                       "number,state,isCrossRepository,author"], cmds)
        self.assertIn(["pr", "merge", "77", "--merge", "--match-head-commit", "abc123", "--subject", "第 2 版：说明",
                       "--body-file", "-"], cmds)
        self.assertIn(["pr", "close", "77"], cmds)
        self.assertEqual([c["stdin"] for c in calls if c["args"][:2] in (["pr", "create"], ["pr", "edit"],
                                                                         ["pr", "comment"], ["pr", "merge"])],
                         ["正文", "新正文", "评论", "合并说明", "原因"])  # every body goes through standard input
        # Pushing uses git, and gh's login gives the credentials: the config holds only where gh is, and no credentials.
        url, auth = self.gh.git_remote()
        self.assertEqual(url, "https://github.com/o/r.git")
        self.assertEqual(auth[-1], f"credential.https://github.com.helper=!{self.gh_path} auth git-credential")

    def test_a_pull_request_calls_nobody_and_its_code_stays_as_it_is(self):
        kept = ["a@b.example and left-pad@1.3", "`npm i @types/node`", "https://medium.com/@name/post", "[x](https://medium.com/@name)", "a @ b",
                "```css\n@media print {}\n```", "1. Run:\n   ```sh\n   npm i @types/node\n   ```", "~~~\n@media\n~~~~", "````\n```\n@media\n```\n````",
                "```\r\n@media\r\n```\r\n"]
        for text in kept:
            with self.subTest(text):
                self.assertEqual(calls_nobody(text), text)
        for text in ("the @media rule", "@reviewer", "(@reviewer)", "caf\u00e9@reviewer", "[x](https://medium.com/a)@reviewer", "a ` b @reviewer", "\\`@reviewer`",
                     "``a @reviewer` b", "`one\n@reviewer`", "```\ncode\n```\n@reviewer\n```\ncode\n```", "````\n```\n````\n@reviewer\n```\n"):
            with self.subTest(text):
                self.assertEqual(calls_nobody(text), text.replace("@", "\uff20"))
        self.gh.open_pr("t", "@media", "sia/a-0001", "main")
        self.gh.edit_pr(77, "t", "@media")
        self.gh.pr_comment(77, "@media")
        self.gh.close_pr(77, "@media")
        self.assertEqual([c["stdin"] for c in self.log() if "--body-file" in c["args"]], ["\uff20media"] * 4)

    def test_an_issue_is_closed_before_the_closing_comment_and_a_failed_close_says_nothing(self):
        """A comment saying the issue was closed, on an issue still open, misleads whoever reads it."""
        self.gh.close(5, "收尾", not_planned=True)
        with self.assertRaises(limits.ConfigError) as failed:
            self.gh.close(13, "收尾")
        self.assertNotIsInstance(failed.exception, github_channel.CommentLost)
        with self.assertRaises(github_channel.CommentLost):  # closed; only the comment is missing
            self.gh.close(14, "收尾")
        cmds = [c["args"][:-2] for c in self.log()]
        self.assertEqual(cmds, [["issue", "close", "5", "--reason", "not planned"], ["issue", "comment", "5", "--body-file", "-"],
                                ["issue", "close", "13"], ["issue", "close", "14"],
                                ["issue", "comment", "14", "--body-file", "-"]])

    def test_failures_are_plain_refusals(self):
        with self.assertRaises(limits.ConfigError) as cm:
            self.gh._run("issue", "edit", "5", "boom")
        self.assertIn("GitHub operation did not succeed", str(cm.exception))
        self.assertIn("HTTP 422", str(cm.exception))
        for bad in ("", "no-slash", "a/b; rm -rf /", None):
            with self.assertRaises(limits.ConfigError):
                GhGitHub(bad, gh=str(self.gh_path))


class RetriedClose(unittest.TestCase):
    """The channel the Kernel uses retries a close; the closing comment goes on only once the issue is closed."""

    def test_a_close_that_keeps_failing_leaves_no_comment_and_the_retry_comments_once(self):
        tmp = Path(tempfile.mkdtemp(prefix="sia-close-"))
        self.addCleanup(shutil.rmtree, tmp, True)
        world = FakeGitHub(tmp / "fake-github.json")
        n = world.create_issue("一张单", "正文")
        gh = github_channel.Retrying(world)
        with unittest.mock.patch.object(github_channel, "READ_RETRY_DELAYS", (0, 0)):
            world.fail_next("close", -1)
            with self.assertRaises(limits.ConfigError):
                gh.close(n, "内核关了这张单")
            self.assertEqual((world.get_issue(n)["state"], world.get_issue(n)["comments"]), ("open", []))
            world.fail_next("close", 1)  # a hiccup: retried
            gh.close(n, "内核关了这张单", not_planned=True)
        issue = world.get_issue(n)
        self.assertEqual((issue["state"], issue["state_reason"], issue["comments"]),
                         ("closed", "not_planned", ["内核关了这张单"]))


@unittest.skipUnless(os.environ.get("SIA_LIVE_GITHUB") == "1",
                     "set SIA_LIVE_GITHUB=1 to create a test issue in a real repo (closed after the test)")
class GhChannelLive(unittest.TestCase):
    """Real GitHub: create an issue whose title has a test prefix, and go through read, list, edit body, add and remove labels,
    comment and close."""

    REPO = "William2333ZZ/sia"

    def test_round_trip_on_the_real_repo(self):
        gh = GhGitHub(self.REPO)
        n = gh.create_issue("[SIA 测试，可忽略] 真实 GitHub 通道实测",
                            "任务单 #15 的自动测试建的 issue，测完会关闭。", labels=("needs-triage",))
        print(f"\n建了测试 issue #{n}", file=sys.stderr)
        try:
            self.assertEqual(gh.get_issue(n)["state"], "open")
            self.assertIn(n, [i["number"] for i in gh.list_issues()])
            gh.edit_body(n, "改过的正文。")
            gh.add_label(n, "question")
            gh.remove_label(n, "needs-triage")
            gh.comment(n, "测试评论。")
            issue = gh.get_issue(n)
            self.assertEqual(issue["body"], "改过的正文。")
            self.assertEqual(issue["labels"], ["question"])
            self.assertEqual(issue["comments"], ["测试评论。"])
        finally:
            gh.close(n, "测试结束，关闭。")
        self.assertEqual(gh.get_issue(n)["state"], "closed")


if __name__ == "__main__":
    unittest.main()
