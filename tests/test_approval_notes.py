"""The note the decision maker writes when approving a follow-up becomes part of the Order's locked text (the lesson of live #357, #358, #363).

The implementer and the reviewer read only the locked body, never the comments on the Order; so the note given with an approval (narrowing
the scope, adding facts) is written as it is by the Kernel into a last section of the body, "the note from the approval", and then locked. An empty note adds nothing.

Fake agents and fake GitHub only. Rerun with one command: python3 -m unittest tests.test_approval_notes -v
"""

from __future__ import annotations

import functools
import json
from pathlib import Path

from kernel import desks, keeper, order_ops
from kernel.supervisor import Kernel
from tests.test_parallel import impl_writes, reviewer_note
from tests.test_triage import Case, answers, suggests_ready

SECTION = "## 决定方批准时的说明"
SIA_SAID, OLDER_KERNEL_SAID = desks.BY_SIA


class ApprovalNotes(Case):
    def run_follow_up(self, mode: str = "off", behavior: dict | None = None) -> None:
        self.home.setup({1: impl_writes({"sia/one.py": "X = 1\n"}), 2: impl_writes({"sia/two.py": "Y = 1\n"})},
                        reviewers={1: suggests_ready(1), 2: reviewer_note(2)}, parallel=2)
        self.triage(mode, behavior)
        self.approve(1)
        self.home.sia("serve", "--until-idle", timeout=300)

    def prompts_for(self, n: int, role: str) -> str:
        """Every prompt this role got in the Run working on #n (as written in the process record)."""
        a = next(x for x in self.home.attempts() if (x.get("item") or {}).get("number") == n)
        texts = [e.get("prompt", "") for e in self.home.events("call_started")
                 if e["attempt"] == a["id"] and e["role"] == role]
        return "\n".join(texts) + "\n" + json.dumps(a["item"], ensure_ascii=False)

    def test_the_note_given_on_accept_reaches_the_item_the_implementer_works_on(self):
        self.run_follow_up()
        inbox = json.loads((self.home.kernel / "channel" / "inbox.json").read_text())["items"]
        n = next(i["number"] for i in inbox if i["status"] == "open")
        r = self.home.sia("accept", str(n), "只做第 1 条；内核的键是路径")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.serve()
        lock = self.items()["2"]["lock"]
        self.assertIn(f"{SECTION}\n\n只做第 1 条；内核的键是路径", lock["body"])
        self.assertEqual(self.home.gh.get_issue(2)["body"], lock["body"])  # the body on GitHub matches the locked one, so work can start
        self.assertIn("只做第 1 条；内核的键是路径", self.prompts_for(2, "implementer"))
        self.assertIn("只做第 1 条；内核的键是路径", self.prompts_for(2, "reviewer"))

    def test_an_empty_note_adds_nothing(self):
        self.run_follow_up()
        inbox = json.loads((self.home.kernel / "channel" / "inbox.json").read_text())["items"]
        self.home.sia("accept", str(next(i["number"] for i in inbox if i["status"] == "open")))
        self.serve()
        self.assertEqual(self.items()["2"]["lock"]["body"], "Work to do later.")

    def test_the_triage_agents_narrowing_also_becomes_part_of_the_item(self):
        self.run_follow_up("on", answers(decision="批准（只做第 1 条）", reason="第 2 条是更严谨"))
        self.serve() if self.home.attempts()[0]["status"] != "succeeded" else None
        body = self.items()["2"]["lock"]["body"]
        self.assertIn(SECTION, body)
        self.assertIn(f"（{SIA_SAID}", body)
        self.assertIn("批准（只做第 1 条）", body)
        self.assertIn("批准（只做第 1 条）", self.prompts_for(2, "implementer"))

    def test_a_note_that_an_older_kernel_wrote_for_sia_is_the_same_note(self):
        """A try that was cut off wrote it, and the Kernel was switched before the next one."""
        self.run_follow_up("on", answers())
        body = self.items()["2"]["lock"]["body"]
        older, note = body.replace(SIA_SAID, OLDER_KERNEL_SAID), body.split("\n\n")[2]
        self.assertNotEqual(older, body)
        self.assertEqual(desks.with_note(older, note, desks.BY_SIA), older)
        asked = {**self.home.gh.get_issue(2), "body": "Work to do later."}
        self.home.gh.edit_body(2, older)
        desk = desks.sia(Kernel(self.home.path))
        approve = functools.partial(order_ops.approve_and_lock, desk, 2, "x", None, by=desks.BY_SIA, screened=keeper.item_digest(asked))
        approve(note=note)
        self.assertEqual(self.items()["2"]["lock"]["body"], older)
        self.home.gh.edit_body(2, older + " And more.")
        with self.assertRaises(desks.ItemChanged):
            approve(note=note)


# ====================================================================== in the same Run: changing the Order (amend)

from tests.test_orchestration import PASS, Case as OrchCase, implementer_ok  # noqa: E402

NEW_BODY = "验收条件：运行 hello 输出 hi；键只用路径。"
SAID = "取 (B)。答案：键只有路径，不要两种都认"


AMEND = {"result": {"amend": {"body": NEW_BODY, "reason": "原条件两种键都认，自相矛盾"}}}


class AmendInTheSameRun(OrchCase):
    """The Kernel's amend op is the same whoever asks (live a-0157 was the reviewer); here the implementer asks,
    because the workflow used in tests (sia/, which belongs to the live SIA) passes on only the implementer's amend."""

    def run_amend(self, implementer: dict) -> dict:
        self.home.config(implementer=implementer, decision={"approvals": [{"approve": True, "note": SAID}]})
        self.n = self.home.file_and_approve()
        self.home.sia("serve")
        return self.home.attempts()[0]

    def test_the_note_reaches_the_instance_that_asked_and_the_relocked_body(self):
        a = self.run_amend(implementer_ok(extra_first=[AMEND]))
        body = self.home.gh.get_issue(self.n)["body"]
        self.assertTrue(body.startswith(NEW_BODY))
        self.assertIn(f"{SECTION}\n\n{SAID}", body)
        reply = [e for e in self.home.events("kernel_op") if e["op"] == "amend"][0]
        self.assertEqual(reply["data"]["note"], SAID)
        mine = "\n".join(p for c in self.home.calls() if c["role"] == "implementer" for p in c["session_prompts"])
        self.assertIn(SAID, mine)  # the instance that asked got the decision maker's words
        self.assertIn("reviews the review copy again with code-review", mine)
        theirs = "\n".join(p for c in self.home.calls() if c["role"] == "reviewer" for p in c["session_prompts"])
        self.assertIn(SAID, theirs)  # the reviewer reviews against the newly locked body (with the note)
        self.assertEqual(a["status"], "succeeded", a.get("reason"))

    def test_after_an_amend_the_earlier_verdict_does_not_count(self):
        # The Order is changed (locked again) after the reviewer passed it, and the Run ends without a new review: the Kernel does not accept it as finished.
        impl = implementer_ok()
        impl["turns"].insert(2, AMEND)
        a = self.run_amend(impl)
        self.assertTrue(self.home.events("item_locked"))
        self.assertEqual(a["status"], "failed")
        self.assertIn("After the locked Order was changed and locked again, the work did not pass Review (code-review) against the new locked text", a["reason"])


# ====================================================================== #379: a body that needs the Kernel's help: tell the decision maker

class KernelReachIsFlagged(OrchCase):
    def test_a_follow_up_asking_for_kernel_paths_or_kernel_source_is_flagged_not_changed(self):
        body = "验收：改 kernel/supervisor.py 的 status，并读内核源码在真实入口下确认。"
        reviewer = {"turns": [PASS, {"result": {"file_issue": {"title": "后续：status 再清楚些", "body": body}}},
                              {"result": {"done": True}}]}
        self.home.config(implementer=implementer_ok(), reviewer=reviewer)
        self.home.file_and_approve()
        self.home.sia("serve")
        issue = self.home.gh.get_issue(2)
        self.assertEqual(issue["body"], body)  # only a note; the Order is not changed
        self.assertTrue(any("Kernel note: the body asks to change protected paths (kernel/supervisor.py)" in c for c in issue["comments"]))
        reports = (self.home.kernel / "channel" / "reports.md").read_text()
        self.assertIn("#2 (Kernel note on filing a follow-up Order)", reports)
        self.assertIn("读内核", reports)
        flagged = self.home.events("kernel_reach_flagged")
        self.assertEqual([(e["issue"], e["when"]) for e in flagged], [(2, "filing a follow-up Order")])

    def test_an_ordinary_follow_up_is_not_flagged(self):
        reviewer = {"turns": [PASS, {"result": {"file_issue": {"title": "后续", "body": "验收：sia/one.py 输出更清楚。"}}},
                              {"result": {"done": True}}]}
        self.home.config(implementer=implementer_ok(), reviewer=reviewer)
        self.home.file_and_approve()
        self.home.sia("serve")
        self.assertEqual(self.home.events("kernel_reach_flagged"), [])
        self.assertEqual(self.home.gh.get_issue(2)["comments"], [])

    def test_a_project_order_naming_tests_paths_is_not_flagged_on_approve(self):
        # #930: local-queue / SIA-desk Orders with project:<name> are not SIA's Kernel; tests/ there is the project's.
        self.home.config(implementer=implementer_ok())
        n = self.home.gh.create_issue("fix calc", "Acceptance: change tests/test_calc.py.",
                                      labels=("project:demo-calc",))
        r = self.home.sia("approve", str(n))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.home.events("kernel_reach_flagged"), [])

    def test_a_sia_order_naming_kernel_paths_is_flagged_on_approve(self):
        self.home.config(implementer=implementer_ok())
        n = self.home.gh.create_issue("touch kernel", "Acceptance: change kernel/supervisor.py.")
        r = self.home.sia("approve", str(n))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        flagged = self.home.events("kernel_reach_flagged")
        self.assertEqual([(e["issue"], e["when"]) for e in flagged], [(n, "locking")])
