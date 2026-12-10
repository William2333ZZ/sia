"""docs/bootstrap-acceptance.md：条件编号不重复，四条各 3–6 个条件，每条最后一个是端到端。"""

from collections import Counter
from pathlib import Path
import re
import unittest

ROOT = Path(__file__).resolve().parents[2]
TEXT = (ROOT / "docs" / "bootstrap-acceptance.md").read_text(encoding="utf-8")
ITEM = re.compile(r"^- \*\*(B(\d)\.(\d+)) ", re.MULTILINE)


def conditions():
    """[(编号, 条号, 序号, 该条件所在行)]"""
    out = []
    for m in ITEM.finditer(TEXT):
        line = TEXT[m.start():].split("\n", 1)[0]
        out.append((m.group(1), int(m.group(2)), int(m.group(3)), line))
    return out


def live(items):
    """去掉标题里标了“作废”的条件（标题 = 编号后到 ** 之前）。"""
    return [c for c in items if "作废" not in c[3].split("**")[1] and "仓库内可满足" not in c[3].split("**")[1]]


def repo_satisfiable(items):
    return [c for c in items if "作废" not in c[3].split("**")[1] and "仓库内可满足" in c[3].split("**")[1]]


class BootstrapAcceptance(unittest.TestCase):
    def test_ids_unique(self):
        dup = [i for i, n in Counter(c[0] for c in conditions()).items() if n > 1]
        self.assertEqual(dup, [])

    def test_each_of_four_has_3_to_6(self):
        by = Counter(c[1] for c in live(conditions()))
        self.assertEqual(sorted(by), [1, 2, 3, 4])
        for g in (1, 2, 3, 4):
            self.assertGreaterEqual(by[g], 3, f"B{g}")
            self.assertLessEqual(by[g], 6, f"B{g}")

    def test_numbers_consecutive_and_last_is_end_to_end(self):
        for g in (1, 2, 3, 4):
            allitems = [c for c in conditions() if c[1] == g]
            self.assertEqual([c[2] for c in allitems], list(range(1, len(allitems) + 1)), f"B{g}")
            self.assertIn("端到端", live(allitems)[-1][3], f"B{g} 最后一个未作废条件")

    def test_void_conditions_skipped(self):
        mk = lambda n, t: (f"B1.{n}", 1, n, f"- **B1.{n} {t}** 正文")
        items = [mk(1, "a"), mk(2, "端到端 x"), mk(3, "作废：旧条件")]
        self.assertEqual([c[0] for c in live(items)], ["B1.1", "B1.2"])
        self.assertIn("端到端", live(items)[-1][3])
        many = [mk(i, "作废：x") for i in range(1, 7)] + [mk(7, "端到端")]
        self.assertEqual([c[0] for c in live(many)], ["B1.7"])

    def test_every_condition_has_how_and_status(self):
        for cid, _, _, line in conditions():
            self.assertIn("现在：", line, cid)
            self.assertTrue("怎么查" in line or "认定" in line, cid)

    def test_numbering_rule_stated_and_b4_approval_rewritten(self):
        self.assertIn("先把原端到端条件标作废", TEXT)
        self.assertIn("由决定方在仓库之外核对并把结果回填", TEXT)
        self.assertNotIn("decision-policy.md 不存在", TEXT)
        void = {c[0] for c in conditions()} - {c[0] for c in live(conditions())}
        self.assertIn("B4.4", void)
        self.assertIn("B4.5", void)
        b46 = [c[3] for c in conditions() if c[0] == "B4.6"][0]
        for k in ("三档", "哪一档", "哪个指纹", "永不可自改清单"):
            self.assertIn(k, b46)
        b47 = [c[3] for c in live(conditions()) if c[1] == 4][-1]
        self.assertIn("按当前档位批准", b47)
        self.assertNotIn("人批准", b47)

    def now(self, cid):
        line = [c[3] for c in conditions() if c[0] == cid][0]
        return line.rsplit("现在：", 1)[1]

    def test_backfill_2026_12_10(self):
        """#341 七：决定方回填的内核侧事实，逐条落到“现在”一栏。"""
        self.assertIn("2026-12-10", TEXT)
        self.assertIn("内核侧事实由决定方回填", TEXT)
        for cid in ("B1.3", "B1.4", "B1.5"):
            self.assertTrue(self.now(cid).startswith("满足"), cid)
            self.assertIn("tests/test_gates.py", self.now(cid), cid)
            self.assertIn("尚未", self.now(cid), cid)
        self.assertIn("seed-launch-10", self.now("B1.3"))
        self.assertIn("sia unpause", self.now("B1.4"))
        for cid in ("B1.6", "B2.8", "B4.1", "B4.2", "B4.3", "B4.6", "B4.7"):
            self.assertTrue(self.now(cid).startswith("不满足"), cid)
        for cid in ("B2.3", "B2.6", "B3.3", "B3.6"):
            self.assertTrue(self.now(cid).startswith("满足"), cid)
        self.assertTrue(self.now("B2.4").startswith("查不了"))
        # 每条回填过的条件都带日期
        for cid in ("B1.6", "B2.3", "B2.4", "B2.6", "B2.8", "B3.3", "B3.4", "B3.6", "B3.7",
                    "B4.1", "B4.2", "B4.3", "B4.6", "B4.7"):
            self.assertIn("2026-12-10", self.now(cid), cid)
        self.assertIn("第 164 次 Run", self.now("B3.3"))
        self.assertIn("sia triage", self.now("B2.6"))
        self.assertIn("放手", self.now("B2.8"))
        self.assertTrue(self.now("B3.4").startswith("满足"))
        self.assertTrue(self.now("B3.7").startswith("满足"))
        # 旧的“端到端”B3.5 已作废，选活记录是新编号 B3.6，端到端是 B3.7
        void = {c[0] for c in conditions()} - {c[0] for c in live(conditions())}
        self.assertIn("B3.5", void)
        self.assertIn("端到端", live([c for c in conditions() if c[1] == 3])[-1][3])

    def test_real_run_only_section_at_top(self):
        head, _, _ = TEXT.partition("## B1 ")
        self.assertLess(TEXT.index("## 只能靠真实运行满足的条件"), TEXT.index("[目标](goal.md)"))
        section = TEXT.split("## 只能靠真实运行满足的条件", 1)[1].split("\n**", 1)[0]
        for k in ("B1.6", "B2.4", "B2.8", "B3.7", "B4.7", "C1", "选活 Run 不为“让它们变满足”提单", "serves` 写成 B2.8"):
            self.assertIn(k, section)
        self.assertIn("第 8 条", section)
        self.assertNotIn("第 3、8 条", section)
        self.assertNotIn("B3.4", section)

    def test_grasp_sentence_lists_exactly_the_satisfied(self):
        """“把握”里列的已满足条件，与各条件“现在”写满足的完全一致。"""
        satisfied = {c[0] for c in conditions() if self.now(c[0]).startswith("满足")}
        sentence = TEXT.split("现在能证实“满足”的只有", 1)[1].split("（", 1)[0]
        listed = set()
        for part in sentence.replace("、", ",").split(","):
            m = re.fullmatch(r"\s*(B\d\.\d+)(?: 到 (B\d\.\d+))?\s*", part)
            self.assertIsNotNone(m, part)
            lo, hi = m.group(1), m.group(2) or m.group(1)
            for n in range(int(lo.split(".")[1]), int(hi.split(".")[1]) + 1):
                listed.add(f"{lo.split('.')[0]}.{n}")
        self.assertEqual(listed, satisfied)

    def test_b22_voided_and_rewritten(self):
        void = {c[0] for c in conditions()} - {c[0] for c in live(conditions())}
        self.assertIn("B2.2", void)
        self.assertIn("B2.5", void)  # 旧的端到端：后面加了新条件，按编号规矩先作废
        cur = {c[0]: c[3] for c in live(conditions())}
        new = [line for cid, line in cur.items() if "分诊 Agent" in line.split("**")[1]]
        self.assertEqual(len(new), 1)
        for k in ("triage-role.md", "关", "只给建议", "放手", "是否一致"):
            self.assertIn(k, new[0])
        self.assertTrue(self.now(re.match(r"- \*\*(B\d\.\d+)", new[0]).group(1)).startswith("满足"))  # 2026-12-10 内核已换上
        bench = [line for line in cur.values() if "基准一致率" in line.split("**")[1]]
        self.assertEqual(len(bench), 1)
        for k in ("sia/tests/triage_bench/", "docs/research/triage-bench-"):
            self.assertIn(k, bench[0])
        bid = re.match(r"- \*\*(B\d\.\d+)", bench[0]).group(1)
        # 现在的写法要和仓库现状一致：那两处存在才能写“满足”
        exists = (ROOT / "sia" / "tests" / "triage_bench").exists() and bool(
            list((ROOT / "docs" / "research").glob("triage-bench-*.md")))
        self.assertEqual(self.now(bid).startswith("满足"), exists)
        self.assertIn("端到端", live([c for c in conditions() if c[1] == 2])[-1][3])

    def test_repo_satisfiable_conditions_and_section(self):
        """#399：两条“仓库内可满足”的条件；专节列出它们。B2.9 已满足（#408），B1.7 已满足（#415）。"""
        got = {c[0]: c[3] for c in repo_satisfiable(conditions())}
        self.assertEqual(sorted(got), ["B1.7", "B2.10", "B2.9"])
        self.assertTrue(self.now("B1.7").startswith("满足"))
        self.assertTrue(self.now("B2.9").startswith("满足"))
        self.assertTrue(self.now("B2.10").startswith("满足"))
        self.assertIn("questions-runstate.json", got["B2.9"])
        self.assertIn("独立答对", got["B2.9"])
        self.assertIn("清单记录 b 个", got["B1.7"])
        section = TEXT.split("## 仓库内可满足、选活可以为它提单的条件", 1)[1].split("\n## ", 1)[0]
        for k in ("B1.7", "B2.9", "以后决定方新增这类条件"):
            self.assertIn(k, section)
        self.assertLess(TEXT.index("## 只能靠真实运行满足的条件"), TEXT.index("## 仓库内可满足、选活"))
        # 它们不在“只能靠真实运行”的清单里
        real = TEXT.split("## 只能靠真实运行满足的条件", 1)[1].split("\n## ", 1)[0]
        self.assertNotIn("B1.7", real)
        self.assertNotIn("B2.9", real)

    def test_b2_9_baseline_matches_bench_report(self):
        """#403：B2.9 写的上一轮基线数以基准报告的结论为准（独立答对 0 条）。"""
        b29 = {c[0]: c[3] for c in repo_satisfiable(conditions())}["B2.9"]
        self.assertIn("独立答对 0 条", b29)
        self.assertNotIn("独立答对 1 条", b29)
        report = (ROOT / "docs" / "research" / "triage-bench-questions.md").read_text(encoding="utf-8")
        self.assertIn("独立答对的是 0 条", report)

    def test_overall_section(self):
        self.assertIn("## 整体闭合", TEXT)

    def test_first_closed_loop_backfilled_408(self):
        """#408：第一条由选活提出并做成的链（#402）回填：B3.4、B3.7、B2.9、C1。"""
        for cid in ("B3.4", "B3.7", "B2.9"):
            self.assertIn("2026-12-10", self.now(cid), cid)
        self.assertIn("第 172 次 Run", self.now("B3.4"))
        self.assertIn("#402", self.now("B3.4"))
        self.assertIn("serves: B2.9", self.now("B3.4"))
        for k in ("#402", "第 174 次 Run", "第 133 版", "B2.9"):
            self.assertIn(k, self.now("B3.7"))
        self.assertIn("4 条（28.6%）", self.now("B2.9"))
        c1 = TEXT.split("**现在（C1）", 1)[1].split("**最小判据", 1)[0]
        for k in ("不满足", "#415", "#420", "手动", "2026-12-10", "第 172 次 Run", "#402", "第 174 次 Run", "第 133 版", "决定方（人的代理）", "只给建议", "没有开自动批准"):
            self.assertIn(k, c1)
        self.assertTrue(c1.startswith("：不满足"))
        # 条件文字不动：B3.4、B3.7 的标题与“怎么查”仍在
        self.assertIn("每次最多 3 张", TEXT)
        self.assertIn("认定：这张单的记录里有“选活 Run 提出”", TEXT)
        goal = (ROOT / "docs" / "goal.md").read_text(encoding="utf-8")
        self.assertIn("2026-12-10）：第一条由选活提出并做成的链（#402）", goal)

    def test_single_chain_not_called_closed_loop(self):
        """#529：C1 段和 goal.md 不再用“闭环”指单条链，改称“第一条由选活提出并做成的链（#402）”。"""
        c1 = TEXT.split("**现在（C1）", 1)[1].split("**最小判据", 1)[0]
        goal = (ROOT / "docs" / "goal.md").read_text(encoding="utf-8")
        for name, text in (("C1 段", c1), ("goal.md", goal)):
            for bad in ("第一次闭环", "这次闭环"):
                self.assertNotIn(bad, text, name)
            self.assertIn("第一条由选活提出并做成的链（#402）", text, name)

    def test_goal_appendix_case_count(self):
        goal = (ROOT / "docs" / "goal.md").read_text(encoding="utf-8")
        self.assertNotIn("只有这一次真实案例", goal)
        for k in ("#402", "#415", "#420", "第 164 次 Run 没交草稿"):
            self.assertIn(k, goal)

    def test_b2_10_how_to_check_matches_check(self):
        """B2.10“怎么查”与检查一致：按 B2.9 标准查新数据内容，读不到上一轮条数报不满足。"""
        line = next(c[3] for c in conditions() if c[0] == "B2.10")
        how = line.split("怎么查：", 1)[1].split("现在：", 1)[0]
        for k in ("非空的案例列表", "source_run_status", "blocked_by", "status",
                  "读不到就报不满足（不再按 4 算）"):
            self.assertIn(k, how)


if __name__ == "__main__":
    unittest.main()
