"""A picking Run may say "#N is done by #M (Run X, version V)"; the Kernel checks that against its own records
before it closes #N, and asks a person otherwise.

Run a-0539 asked the decision-maker to close #798 because #804 (Run a-0537, version 245) had done it. No person
should have to: the Kernel can tell from its records whether #804's Run succeeded and switched in that version, and
whether #798 is an open item it may close. It never closes on the picking Run's word alone. The open-item half and
the Run half are the keeper's close_issue check (kernel/keeper.py), not a second one.

Fake agents and a fake GitHub, as in tests/test_picking. Rerun: bin/test tests.test_picking_done_by
"""
import json

from kernel import desks, picking
from kernel.supervisor import Kernel
from tests import test_picking
from tests.test_picking import CLI, order, picker
from tests.test_parallel import impl_writes


class DoneBy(test_picking.Case):
    def claim(self, n: int, by: int, run: str, version: int) -> dict:
        return {"issue": n, "by": by, "run": run, "version": version}

    def test_a_claim_the_records_bear_out_closes_the_item_and_any_other_goes_to_a_person(self):
        gh = self.home.gh
        self.home.setup_picking(picker(), {"enabled": False}, implementers={1: impl_writes({"sia/one.py": "X = 1\n"})},
                                decision=CLI)
        done = self.home.file_and_approve(title="加 one.py", body="验收条件：有 one.py。")
        self.serve()                                          # a-0001 does #1, switches in a version, closes #1
        [installed] = self.home.events("version_installed")
        run, version = installed["attempt"], installed["version"]
        self.assertEqual(gh.get_issue(done)["state"], "closed")
        first, second, third = (gh.create_issue(f"后续 {n}：同一件事", "正文", labels=("needs-triage",)) for n in "甲乙丙")
        kernel_item = gh.create_issue("[Kernel] 后续", "正文", labels=("needs-triage", "kernel-line"))
        wrong = gh.create_issue("后续：版本写错", "正文", labels=("needs-triage",))
        notes = {"done_by": [self.claim(first, done, run, version), self.claim(second, done, run, version),
                             self.claim(third, done, run, version), self.claim(kernel_item, done, run, version),
                             self.claim(wrong, done, run, version + 1)]}
        self.home.setup_picking(picker(order("给 hello 命令加一个 --name 参数"),
                                       files={"notes.json": json.dumps(notes, ensure_ascii=False)}),
                                {"max_empty_rounds": 1}, implementers={1: impl_writes({"sia/one.py": "X = 1\n"})},
                                decision=CLI)
        self.serve()

        rounds = self.home.picking_runs()
        self.assertEqual(len(rounds), 2, "the draft round, then one empty round with the same notes")
        # Round one closes two (the cap) and puts the third off; round two, repeating the notes, closes the third
        # and lets the two it closed before go.
        self.assertEqual([(e["attempt"], e["issue"]) for e in self.home.events("picking_closed")],
                         [(rounds[0]["id"], first), (rounds[0]["id"], second), (rounds[1]["id"], third)])
        self.assertEqual({(e["by"], e["run"], e["version"]) for e in self.home.events("picking_closed")},
                         {(done, run, version)})
        self.assertIn(f"#{third} 已经由 #{done} 做完", "\n".join(rounds[0]["picking"]["next_time"]))
        for n in (first, second, third):
            issue = gh.get_issue(n)
            self.assertEqual((issue["state"], issue["state_reason"]), ("closed", "completed"))
            self.assertIn(f"#{done}", issue["comments"][-1])
            self.assertIn(run, issue["comments"][-1])
            self.assertIn(f"第 {version} 版", issue["comments"][-1])
        self.assertIn(f"照它说的关掉了 #{first}、#{second}", self.home.picking_runs()[0]["reason"])
        # The two it could not check are a person's, once each, with the Kernel's reason.
        self.assertEqual([gh.get_issue(n)["state"] for n in (kernel_item, wrong)], ["open", "open"])
        asked = [i["question"] for i in self.home.inbox() if i["kind"] == "question"]
        self.assertEqual(len(asked), 2, asked)
        self.assertIn(f"请关掉 #{kernel_item}", asked[0])
        self.assertIn("Kernel Line", asked[0])
        self.assertIn(f"请关掉 #{wrong}", asked[1])
        self.assertIn(f"换上的是第 {version} 版，不是第 {version + 1} 版", asked[1])
        self.assertEqual([e["ask"] for e in self.home.events("picking_ask")], ["done_by", "done_by"])

        # Each way a claim fails the Kernel's check, on the records as they now stand.
        waiting = next(r["issue"] for r in rounds[0]["picking"]["results"] if r.get("outcome") == "waiting")
        queued = self.home.file_and_approve(title="已批准、排着的", body="验收条件：做完。")
        theirs = gh.create_issue("别的项目的单", "x", labels=("project:front",))
        gh.act_as("mallory")
        stranger = gh.create_issue("外人开的单", "x", labels=("needs-triage",))
        gh.act_as(None)
        data = gh._load()
        data["issues"][str(first)].update(state="open", state_reason="reopened")  # someone disagreed and reopened it
        gh._write(data)
        k = Kernel(self.home.path)
        desk = desks.sia(k)
        for c, why in ((self.claim(queued, done, run, version), "已经批准"),
                       (self.claim(waiting, done, run, version), "还在等决定方批准"),
                       (self.claim(theirs, done, run, version), "外部项目"),
                       (self.claim(stranger, done, run, version), "开着的工作项里没有"),
                       (self.claim(first, done, run, version), "重新打开"),
                       (self.claim(wrong, done, "a-9999", version), "不是内核记录里的 Run"),
                       (self.claim(wrong, second, run, version), f"做的不是 SIA 的 #{second}"),
                       (self.claim(wrong, done, run, version), "")):
            with self.subTest(claim=c):
                got = picking._done_problem(k, desk, c)
                if why:
                    self.assertIn(why, got)
                else:
                    self.assertEqual(got, "")
        data = gh._load()
        data["issues"][str(done)].update(state="open", state_reason="reopened")
        gh._write(data)
        self.assertIn(f"#{done} 还没有作为做完的单关掉", picking._done_problem(k, desk, self.claim(wrong, done, run, version)))
