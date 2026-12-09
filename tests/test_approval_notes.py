"""决定方批准后续单时写的说明，要成为这张单锁定内容的一部分（正式运行 #357、#358、#363 的教训）。

动手方和把关方只看锁定的正文，读不到工作项上的评论；所以批准时的说明（收窄范围、补充事实）
由内核原样写进正文末尾一节"决定方批准时的说明"，再锁定。说明为空就不加。

只用假智能体、假 GitHub。一条命令重跑：python3 -m unittest tests.test_approval_notes -v
"""

from __future__ import annotations

import json
from pathlib import Path

from tests.test_parallel import impl_writes, reviewer_note
from tests.test_triage import Case, answers, suggests_ready

SECTION = "## 决定方批准时的说明"


class ApprovalNotes(Case):
    def run_follow_up(self, mode: str = "off", behavior: dict | None = None) -> None:
        self.home.setup({1: impl_writes({"sia/one.py": "X = 1\n"}), 2: impl_writes({"sia/two.py": "Y = 1\n"})},
                        reviewers={1: suggests_ready(1), 2: reviewer_note(2)}, parallel=2)
        self.triage(mode, behavior)
        self.approve(1)
        self.home.sia("serve", "--until-idle", timeout=300)

    def prompts_for(self, n: int, role: str) -> str:
        """做 #n 的那次 Run 里，这个角色收到的全部提示词（过程记录里的原文）。"""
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
        self.assertEqual(self.home.gh.get_issue(2)["body"], lock["body"])  # GitHub 上的正文和锁定的一致，开得了工
        self.assertIn("只做第 1 条；内核的键是路径", self.prompts_for(2, "implementer"))
        self.assertIn("只做第 1 条；内核的键是路径", self.prompts_for(2, "reviewer"))

    def test_an_empty_note_adds_nothing(self):
        self.run_follow_up()
        inbox = json.loads((self.home.kernel / "channel" / "inbox.json").read_text())["items"]
        self.home.sia("accept", str(next(i["number"] for i in inbox if i["status"] == "open")))
        self.serve()
        self.assertEqual(self.items()["2"]["lock"]["body"], "后续要做的事。")

    def test_the_triage_agents_narrowing_also_becomes_part_of_the_item(self):
        self.run_follow_up("on", answers(decision="批准（只做第 1 条）", reason="第 2 条是更严谨"))
        self.serve() if self.home.attempts()[0]["status"] != "succeeded" else None
        body = self.items()["2"]["lock"]["body"]
        self.assertIn(SECTION, body)
        self.assertIn("分诊 Agent（代决定方）", body)
        self.assertIn("批准（只做第 1 条）", body)
        self.assertIn("批准（只做第 1 条）", self.prompts_for(2, "implementer"))
