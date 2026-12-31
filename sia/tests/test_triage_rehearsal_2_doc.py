"""docs/research/triage-rehearsal-2.md: checks only the report's structure and whether the per-case table agrees with the summary numbers.
No specific number is hardcoded: every number is counted from the per-case table, then its arithmetic is looked up in the body text."""

import json
from pathlib import Path
import re
import unittest

ROOT = Path(__file__).resolve().parents[2]
DOC = (ROOT / "docs" / "research" / "triage-rehearsal-2.md").read_text(encoding="utf-8")
ROUND1_PATH = ROOT / "docs" / "research" / "triage-rehearsal.md"
ROUND1 = ROUND1_PATH.read_text(encoding="utf-8")
POLICY = (ROOT / "docs" / "agents" / "decision-policy.md").read_text(encoding="utf-8")
ROLE = (ROOT / "docs" / "agents" / "triage-role.md").read_text(encoding="utf-8")
CASES = json.loads((ROOT / "sia" / "tests" / "decision_cases_full.json").read_text(encoding="utf-8"))["cases"]

CAUSES = {"说明没写清", "规则缺口", "真实决定与规则不符", "缺材料"}
SECTIONS = ["## 做法", "## 逐条", "## 一致率", "## “缺材料”占多少、各缺哪一样",
            "## 角色说明仍没说清的地方", "## 第一轮报告里已知的两处问题", "## 给内核的结论"]
MISSING = re.compile(r"^缺材料：(.+?) / ")


CONVENTION = {155, 180, 214, 141, 209}


def pct(a, b):
    return f"{a}/{b} = {int(a * 100 / b + 0.5)}%"


def rows():
    table = DOC.partition("## 逐条")[2].partition("\n说明：")[0]
    out = []
    for ln in table.splitlines():
        m = re.match(r"\| (\d+)(\*?)(?:（[^）]*）)? \|", ln)
        if not m:
            continue
        cells = [c.strip() for c in ln.strip().strip("|").split(" | ")]
        assert len(cells) == 7, ln
        out.append({"id": int(m.group(1)), "star": bool(m.group(2)), "mine": cells[2],
                    "strict": cells[4], "wide": cells[5], "cause": cells[6], "line": ln})
    return out


R = rows()
FIRST20 = R[:20]
COMPARABLE = [r for r in R if r["strict"] != "—"]


def agree(rs, key):
    return sum(r[key] == "是" for r in rs)


def answered(rs):
    return [r for r in rs if not r["mine"].startswith("缺材料")]


class Structure(unittest.TestCase):
    def test_sections_present_in_order(self):
        pos = [DOC.find(s) for s in SECTIONS]
        self.assertTrue(all(p >= 0 for p in pos), pos)
        self.assertEqual(pos, sorted(pos))

    def test_round1_file_points_to_round2_on_first_line(self):
        self.assertIn("triage-rehearsal-2.md", ROUND1.splitlines()[0])

    def test_30_rows_unique(self):
        self.assertEqual(len(R), 30)
        self.assertEqual(len({r["id"] for r in R}), 30)

    def test_first_20_are_same_sample_as_round1(self):
        with_reason = sorted((c for c in CASES if c["reason"] != "无记录"), key=lambda c: c["issue"])
        want = [with_reason[round(i * (len(with_reason) - 1) / 19)]["issue"] for i in range(20)]
        self.assertEqual([r["id"] for r in FIRST20], want)
        # the 20 rows in the round 1 file are these same 20
        r1 = re.findall(r"^\| (\d+) \|", ROUND1.partition("## 逐条")[2].partition("\n说明：")[0], flags=re.M)
        self.assertEqual([int(x) for x in r1], want)

    def test_extra_10_are_new_and_exist(self):
        first = {r["id"] for r in FIRST20}
        known = {c["issue"] for c in CASES}
        for r in R[20:]:
            self.assertNotIn(r["id"], first)
            self.assertIn(r["id"], known)

    def test_no_reason_cases_marked(self):
        by_id = {c["issue"]: c for c in CASES}
        for r in R:
            if by_id[r["id"]]["reason"] == "无记录":
                head = r["line"].split(" | ")[0]
                self.assertTrue("弱对照" in head or "无真实决定" in head, head)

    def test_causes_are_from_fixed_set_and_consistent(self):
        for r in R:
            if r["strict"] == "—":
                self.assertEqual((r["wide"], r["cause"]), ("—", "无对照"))
                continue
            self.assertIn(r["strict"], ("是", "否"))
            self.assertIn(r["wide"], ("是", "否"))
            if r["strict"] == "是":
                self.assertEqual(r["wide"], "是", r["line"])
                self.assertEqual(r["cause"], "无", r["line"])
            else:
                parts = set(r["cause"].split("＋"))
                self.assertTrue(parts and parts <= CAUSES, r["line"])

    def test_missing_material_rows_are_not_agreement(self):
        for r in R:
            if r["mine"].startswith("缺材料"):
                self.assertRegex(r["mine"], MISSING)
                self.assertEqual((r["strict"], r["wide"]), ("否", "否") if r["strict"] != "—" else ("—", "—"))

    def test_table_decisions_equal_blind_decisions_section(self):
        sec = DOC.partition("## 决定（盲做，原文）")[2].partition("\n---\n")[0]
        blind = {}
        for blk in re.split(r"^## #", sec, flags=re.M)[1:]:
            n = int(blk.split("\n")[0])
            blind[n] = re.search(r"^决定：(.+)$", blk, flags=re.M).group(1).strip()
        self.assertEqual(set(blind), {r["id"] for r in R})
        for r in R:
            self.assertEqual(r["mine"].rsplit(" / ", 1)[0], blind[r["id"]], r["id"])

    def test_materials_table_covers_same_30(self):
        sec = DOC.partition("## 材料")[2].partition("## 决定")[0]
        ids = [int(x) for x in re.findall(r"^\| (\d+) \|", sec, flags=re.M)]
        self.assertEqual(ids, [r["id"] for r in R])

    def test_decision_kinds_are_from_policy_list(self):
        # The policy lists the exact English decision words; the historical
        # rehearsal report is quoted in the Chinese names the policy used then,
        # so each English kind is mapped explicitly to that historical prefix.
        kinds = [k.strip() for k in POLICY.partition("**Decision kinds**: ")[2].partition("\n")[0].split("|")]
        self.assertTrue(kinds)
        historical = {
            "approve": "批准",
            "reject and close": "不批准并关掉",
            "reject and wait for #N": "不批准并攒着",
            "merge into #N": "并入",
            "missing: <what>; <what>": "缺材料",
            "escalate": "上交给人",
        }
        self.assertEqual(set(kinds), set(historical), "a decision kind changed; sync the historical mapping")
        prefixes = {historical[k] for k in kinds}
        for r in R:
            first = r["mine"].split(" / ")[0]
            self.assertTrue(any(first.startswith(p) for p in prefixes), first)


class Numbers(unittest.TestCase):
    """Summary numbers must equal what the per-case table counts."""

    def test_rate_table(self):
        a20 = answered(FIRST20)
        a30 = answered(COMPARABLE)
        for text in [
            pct(agree(FIRST20, "strict"), len(FIRST20)),
            pct(agree(FIRST20, "wide"), len(FIRST20)),
            pct(agree(COMPARABLE, "strict"), len(COMPARABLE)),
            pct(agree(COMPARABLE, "wide"), len(COMPARABLE)),
            pct(agree(a20, "strict"), len(a20)),
            pct(agree(a20, "wide"), len(a20)),
            pct(agree(a30, "strict"), len(a30)),
            pct(agree(a30, "wide"), len(a30)),
        ]:
            self.assertIn(text, DOC)

    def test_rate_table_rows_in_order(self):
        sec = DOC.partition("## 一致率")[2].partition("\n怎么算")[0]
        rows_ = [ln for ln in sec.splitlines() if ln.startswith("| ") and "---" not in ln][1:]
        want = [
            (agree(FIRST20, "strict"), len(FIRST20), agree(FIRST20, "wide"), len(FIRST20)),
            None,  # round 1 figures, not checked
            (agree(COMPARABLE, "strict"), len(COMPARABLE), agree(COMPARABLE, "wide"), len(COMPARABLE)),
            (agree(answered(FIRST20), "strict"), len(answered(FIRST20)),
             agree(answered(FIRST20), "wide"), len(answered(FIRST20))),
            (agree(answered(COMPARABLE), "strict"), len(answered(COMPARABLE)),
             agree(answered(COMPARABLE), "wide"), len(answered(COMPARABLE))),
            None,  # the two rows that exclude the agreed convention, see test_wide_without_convention
            None,
        ]
        self.assertEqual(len(rows_), len(want))
        for ln, w in zip(rows_, want):
            if w:
                self.assertIn(pct(w[0], w[1]), ln)
                self.assertIn(pct(w[2], w[3]), ln)

    def test_wide_without_convention(self):
        # the wide rate after counting as disagreements the 5 cases that agreed only because the decision maker's own "do it" was taken as agreement
        def deducted(rs):
            return sum(r["wide"] == "是" and r["id"] not in CONVENTION for r in rs)
        sec = DOC.partition("## 一致率")[2].partition("\n怎么算")[0]
        lines = [ln for ln in sec.splitlines() if "不计" in ln and "这一约定" in ln]
        self.assertEqual(len(lines), 2)
        self.assertIn(pct(deducted(FIRST20), len(FIRST20)), lines[0])
        self.assertIn(pct(deducted(COMPARABLE), len(COMPARABLE)), lines[1])

    def test_missing_material_totals(self):
        miss = [r for r in R if r["mine"].startswith("缺材料")]
        self.assertIn(pct(len(miss), len(R)), DOC)
        self.assertIn(pct(len([r for r in FIRST20 if r["mine"].startswith("缺材料")]), 20), DOC)

    def test_missing_material_breakdown(self):
        miss = [MISSING.match(r["mine"]).group(1) for r in R if r["mine"].startswith("缺材料")]
        sec = DOC.partition("各缺哪一样")[2].partition("这是给内核的清单")[0]
        listed = dict(re.findall(r"^- (.+?)：(\d+) 条$", sec, flags=re.M))
        self.assertEqual({k: int(v) for k, v in listed.items()},
                         {k: miss.count(k) for k in set(miss)})
        self.assertEqual(sum(int(v) for v in listed.values()), len(miss))

    def test_cause_counts_cover_all_disagreements(self):
        for r in COMPARABLE:
            if r["strict"] == "否":
                self.assertNotEqual(r["cause"], "无")


class Claims(unittest.TestCase):
    def test_no_commit_order_as_evidence(self):
        self.assertNotIn("提交顺序就是", DOC)
        self.assertIn("只有一个合并后的提交", DOC.partition("## 做法")[0])

    def test_no_two_commit_narration_unqualified(self):
        self.assertNotIn("第二次提交", DOC)
        self.assertNotIn("没有改一个字，随即提交", DOC)
        self.assertIn("以下是对照之后加的内容（按动手方自述）", DOC)

    def test_slips_paragraph_says_five_not_three(self):
        sec = DOC.partition("下面的话原只针对前三条")[2].partition("\n")[0]
        self.assertNotIn("这三条的答案", sec)
        self.assertIn("这五条的答案", sec)
        self.assertNotIn("这三条的方向", sec)

    def test_extraction_slips_list_all_five(self):
        sec = DOC.partition("摘录失误的完整清单")[2].partition("\n\n")[0]
        for n in (155, 170, 180, 194, 214):
            self.assertIn(f"#{n}", sec)
        self.assertIn("没有经过重跑验证", sec)


class KnownProblems(unittest.TestCase):
    def test_both_known_problems_addressed(self):
        sec = DOC.partition("## 第一轮报告里已知的两处问题")[2].partition("## 给内核的结论")[0]
        self.assertIn("### (1)", sec)
        self.assertIn("### (2)", sec)
        for n in ("#155", "#180", "规则 F", "N 的例子", "ee99f53"):
            self.assertIn(n, sec)

    def test_round1_answers_for_155_180_are_wrong_in_round1_table(self):
        # premise of point (1): both rows really say "no" in the round 1 per-case table.
        for n in (155, 180):
            m = re.search(rf"^\| {n} \|.*\| 否 \|$", ROUND1.partition("## 逐条")[2].partition("\n说明：")[0], flags=re.M)
            self.assertIsNotNone(m, n)

    def test_round1_numbers_not_edited(self):
        # the round 1 file gained only one pointer line: past its first line it still starts with the original title.
        self.assertTrue(ROUND1.splitlines()[1] == "" or ROUND1.splitlines()[1].startswith("# "))
        self.assertIn("# 分诊演练：只凭角色说明对 20 个真实案例作决定", ROUND1)


if __name__ == "__main__":
    unittest.main()
