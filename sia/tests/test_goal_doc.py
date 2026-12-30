"""docs/goal.md 的“用户的原话”必须与决定方给的原话逐字一致；选活规矩文档必须存在。"""

import hashlib
import re
from pathlib import Path
import unittest

from sia import order

ROOT = Path(__file__).resolve().parents[2]

QUOTES = [
    "不对，我的目标是自举形成sia超级智能部门",
    "它自己定、自己改",
    "我觉得编排不要太死板，就是把claude当作人来的这种信任",
    "我建议你再想想，可以懂技术来帮助部门设计流程，也可以不懂技术",
    "或者我制作成 产线，来产出结果，产线上 1 是流程 2 是智能体？",
    "你暂时不要做其他的吧，你先自举起来",
    "自我迭代就应该一直运行对吧",
]
# 主人 GOAL.md（2026-12-11 读到的那一版）“The owner's words”里新增的三句英文原话
OWNER_QUOTES = [
    "first is make it as an auto software factory you do it with pstack always",
    "SIA is a kind of auto coding agent as potato use the bot, and sia should have an agent approve the orders as potato use pstack",
    "I also want somewhere to see and set the factory goal, maybe a github repo? and the sia leader agent should use as potato's agent ask me and make issues",
]
# GOAL.md 的 Current priorities 七句原句
PRIORITIES = [
    "Keep running unattended: always on, self-resume, the guard rolls back by itself.",
    "An Agent approves Orders; the owner is asked only for exceptions.",
    "The Kernel redesign (one owner for Run state, one ending for the three Lines), so the above stands on solid ground.",
    "SIA's agents work with pstack skills.",
    "Each project names its own Line; onboarding a project is one command.",
    "The console becomes the front door: place an Order, answer a question, stop and resume.",
    "Easy for others to install and use.",
]
NOT_NOW = [
    "New product features or new Lines that do not serve a priority above.",
    "Hardware, algorithm or research Lines.",
]
LIMITS = "Loosening a safety limit, spending money, accounts and credentials, making a repository public."
# picking-work.md 第 12 条（从“12. ”到第 13 条“13. ”之前）的 sha256：#737 不许改这一条
RULE_12_SHA256 = "1eea529e0098f59a493f75f73dd579e8c7c58d1e5ba7f9bf2078e77a964d832a"


def goal_text():
    return (ROOT / "docs" / "goal.md").read_text(encoding="utf-8")


def priorities_problem(text):
    """第三节是否恰为第 1 到 7 条、依次以七句原句开头；不是就返回说明，是就返回 None。"""
    items = order.goal_items(text)
    keys = sorted(k for k in items if k[0] == 3)
    if keys != [(3, i) for i in range(1, 8)]:
        return f"第三节读出的条号是 {keys}"
    for i, sentence in enumerate(PRIORITIES, 1):
        if not items[(3, i)].startswith(sentence):
            return f"第三节第 {i} 条不以原句开头：{items[(3, i)]}"
    return None


class OwnerGoal(unittest.TestCase):
    """#737：docs/goal.md 照主人 GOAL.md 的七项 Current priorities 写。"""

    def test_section_three_is_the_seven_priorities_verbatim(self):
        self.assertIsNone(priorities_problem(goal_text()))

    def test_changing_one_word_of_any_priority_fails(self):
        text = goal_text()
        for sentence in PRIORITIES:
            self.assertEqual(text.count(sentence), 1, sentence)
            word = sentence.split()[1]
            changed = text.replace(sentence, sentence.replace(word, word + "x", 1))
            self.assertIsNotNone(priorities_problem(changed), sentence)
        # 多一条、少一条也不行
        self.assertIsNotNone(priorities_problem(text.replace("\n7. Easy for others", "\n7. Easy for others x\n8. Easy for others")))
        self.assertIsNotNone(priorities_problem(text.replace("\n7. Easy for others", "\n- Easy for others")))

    def test_appendix_has_exactly_seven_numbered_sections(self):
        items = order.goal_items(goal_text())
        self.assertEqual(sorted(k for k in items if k[0] == "附录"), [("附录", i) for i in range(1, 8)])
        self.assertTrue(all(items[("附录", i)].strip() for i in range(1, 8)))

    def test_owner_words_and_limits_verbatim(self):
        text = goal_text()
        section = text.partition("## 一、用户的原话")[2].partition("\n## ")[0]
        for quote in QUOTES + OWNER_QUOTES:
            self.assertIn(f"“{quote}”", section, quote)
        for quote in OWNER_QUOTES:
            self.assertIn(f"- “{quote}”（2026-12-11）", section)
        for sentence in NOT_NOW + [LIMITS]:
            self.assertIn(sentence, text, sentence)

    def test_head_says_goal_md_is_the_authority(self):
        head = goal_text().partition("## 一、用户的原话")[0]
        for part in ("以目标仓库里的 `GOAL.md` 为准", "2026-12-24", "两者不一致时以 `GOAL.md` 为准", "条号"):
            self.assertIn(part, head)
        self.assertNotIn("2026-12-11", head)

    def test_done_paragraph_follows_goal_md(self):
        text = goal_text()
        two = text.partition("## 二、")[2].partition("\n## ")[0]
        for part in ("SIA is an automatic software factory.", "It also improves itself the same way.",
                     "For one week with nobody operating it:",
                     "An Order placed by a person is picked up, worked by a Line, checked and delivered.",
                     "After a stop, a crash, a reboot or a used-up plan window, the factory starts again by itself.",
                     "A person is asked only for decisions that are theirs to make, and can see why anything is stuck.",
                     "A new project gets its own Line by one routine step."):
            self.assertIn(part, two, part)
        three = text.partition("## 三、当前阶段的唯一优先")[2].partition("\n## ")[0]
        done = next(ln for ln in three.splitlines() if ln.startswith("做成的样子"))
        for part in ("连续一周", "交付", "自己再起来", "只有该人定的事才问人", "看得到原因", "自己的 Line"):
            self.assertIn(part, done, part)

    def test_old_picking_and_kernel_sections_kept_unnumbered(self):
        """旧附录“自己选下一件事”“自己改内核”两节的内容不丢，放在七节之后、不带编号。"""
        appendix = goal_text().partition("## 附录：离闭环还差什么")[2]
        heads = [ln for ln in appendix.splitlines() if ln.startswith("### ")]
        self.assertEqual(len(heads), 9)
        self.assertTrue(heads[6].startswith("### 7. "))
        self.assertTrue(heads[7].startswith("### SIA 自己选下一件事"))
        self.assertTrue(heads[8].startswith("### SIA 自己改内核"))
        kernel = appendix.split(heads[8], 1)[1]
        for k in ("0004", "0006", "0007", "0019", "内核代码不在这份仓库里", "更严的检查", "自动退回"):
            self.assertIn(k, kernel)

    def test_docs_no_longer_say_four_items(self):
        for rel in (("docs", "agents", "picking-work.md"), ("docs", "order-format.md")):
            text = ROOT.joinpath(*rel).read_text(encoding="utf-8")
            self.assertNotIn("四条", text, rel)
            self.assertNotIn("1 到 4", text, rel)
            self.assertNotIn("第 3、4 条", text, rel)
            self.assertNotIn("六条", text, rel)
            self.assertNotIn("1 到 6", text, rel)
        text = (ROOT / "docs" / "agents" / "picking-work.md").read_text(encoding="utf-8")
        for part in ("属于第三节七条里的哪一条", "的七条之一", "七条里某一条", "条号（1 到 7，", "为第 3 到 7 条提的第一类单"):
            self.assertIn(part, text)
        self.assertIn("属于第三节七条里的哪一条", (ROOT / "docs" / "order-format.md").read_text(encoding="utf-8"))

    def test_picking_work_rule_12_untouched(self):
        text = (ROOT / "docs" / "agents" / "picking-work.md").read_text(encoding="utf-8")
        rule12 = text[text.index("\n12. "):text.index("\n13. ")]
        self.assertEqual(hashlib.sha256(rule12.encode("utf-8")).hexdigest(), RULE_12_SHA256)


class GoalDoc(unittest.TestCase):
    def test_quotes_verbatim(self):
        text = (ROOT / "docs" / "goal.md").read_text(encoding="utf-8")
        section = text.partition("## 一、用户的原话")[2].partition("\n## ")[0]
        found = [re.sub(r"（\d{4}-\d{2}-\d{2}）$", "", ln[2:].strip()).strip("“”") for ln in section.splitlines() if ln.startswith("- ")]
        self.assertEqual(found, QUOTES + OWNER_QUOTES)

    def test_other_sections_and_appendix(self):
        text = (ROOT / "docs" / "goal.md").read_text(encoding="utf-8")
        for h in ("## 二、决定方对这些话的理解", "## 三、当前阶段的唯一优先", "## 附录：离闭环还差什么"):
            self.assertIn(h, text)

    def test_picking_work_numbered(self):
        text = (ROOT / "docs" / "agents" / "picking-work.md").read_text(encoding="utf-8")
        self.assertIn("sia/order.py", text)
        numbered = [ln for ln in text.splitlines() if ln[:2].rstrip(".").isdigit() and ln[1:3] == ". "]
        self.assertGreaterEqual(len(numbered), 8)

    NEW_ITEM3 = "附录与仓库对不上时，写进 `notes.json` 的 `needs_decision`，不提成单"
    OLD_ITEM3 = "附录与仓库对不上时，写进 `notes.json` 的 `needs_backfill` 或 `needs_decision`，不提成单"

    @staticmethod
    def item3_ok(text):
        m = re.search(r"^3\. .*?(?=^4\. )", text, re.MULTILINE | re.DOTALL)
        return bool(m) and GoalDoc.NEW_ITEM3 in m.group(0) and "needs_backfill" not in m.group(0)

    def test_picking_work_item3_no_appendix_orders(self):
        text = (ROOT / "docs" / "agents" / "picking-work.md").read_text(encoding="utf-8")
        self.assertNotIn("改正附录", text)
        self.assertTrue(self.item3_ok(text))
        self.assertIn("needs_backfill", text)  # 第 8 条和文末格式保留

    def test_item3_check_fails_on_old_sentence(self):
        text = (ROOT / "docs" / "agents" / "picking-work.md").read_text(encoding="utf-8")
        self.assertFalse(self.item3_ok(text.replace(self.NEW_ITEM3, self.OLD_ITEM3)))

    def test_appendix_backfilled_2026_12_10(self):
        text = (ROOT / "docs" / "goal.md").read_text(encoding="utf-8")
        appendix = text.partition("## 附录：离闭环还差什么")[2]
        parts = appendix.split("### ")
        self.assertTrue(parts[1].startswith("1. ") and parts[2].startswith("2. "))
        # #737：附录改成七节后，“自己选下一件事”的内容在七节之后那个不带编号的小节里
        one, two = parts[1], parts[2]
        three = next(p for p in parts if p.startswith("SIA 自己选下一件事"))
        seven = next(p for p in parts if p.startswith("7. "))
        for k in ("install.sh", "sia demo", "README.md", "B10.1", "B10.3", "B10.4"):
            self.assertIn(k, seven)
        for k in ("连续失败暂停", "额度", "sia unpause", "已在内核换上"):
            self.assertIn(k, one)
        for k in ("sia/tests/triage_bench/", "docs/research/triage-bench-summary.md", "分诊 Agent 已换上", "只给建议"):
            self.assertIn(k, two)
        for k in ("serves", "goal 原文", "out_of_scope", "sia bootstrap-check", "选活 Run 已换上", "不自动批准"):
            self.assertIn(k, three)
        self.assertTrue((ROOT / "docs" / "research" / "triage-bench-summary.md").exists())


class SeventhPriority(unittest.TestCase):
    """Order #1373: 选活的 judge 认第三节第 7 条，认它服务的 B10.3、B10.4，拦下 B10.6 和换了说法的第 7 条。"""

    def draft(self, raw_request, serves):
        o = {
            "source": "picking",
            "status": "draft",
            "raw_request": raw_request,
            "serves": serves,
            "deliverable": "SIA 的 Agent 读的页面在任何 home 里都成立，测试核对。",
            "qa": [],
            "out_of_scope": ["不改任何规则决定什么"],
            "acceptance": ["测试通过并核对了页面"],
            "line": {"name": "default", "reason": "只改 SIA 自己的文档和测试"},
            "depends_on": [],
            "references": [],
            "title": "SIA's pages work in any home",
            "why": "Pages that SIA's agents read name this repository, quote a person and cite Orders of this home.",
        }
        return {**o, "raw_request": raw_request, "serves": serves}

    def test_item_7_can_serve_b10_3_and_b10_4(self):
        items = order.goal_items()
        self.assertTrue(items[(3, 7)].startswith("Easy for others to install and use."))
        rr = "选活 Run 自提：goal.md 第三节第 7 条 " + items[(3, 7)]
        for serves in ("B10.3", "B10.4"):
            j = order.judge(self.draft(rr, serves))
            self.assertTrue(j.ok, j.explain())

    def test_b10_6_refused_as_real_only(self):
        items = order.goal_items()
        rr = "选活 Run 自提：goal.md 第三节第 7 条 " + items[(3, 7)]
        codes = order.judge(self.draft(rr, "B10.6")).codes()
        self.assertEqual(codes, [order.REAL_ONLY_NOT_B28])

    def test_item_7_in_other_words_refused(self):
        for rr in ("选活 Run 自提：goal.md 第三节第 7 条 方便其他人安装和使用。",
                   "选活 Run 自提：goal.md 第三节第 7 条 Others can install and use it easily."):
            codes = order.judge(self.draft(rr, "B10.3")).codes()
            self.assertEqual(codes, [order.GOAL_TEXT_MISMATCH], rr)


if __name__ == "__main__":
    unittest.main()
