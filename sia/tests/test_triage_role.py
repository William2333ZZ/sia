"""triage-role.md must only cite rules that exist in decision-policy.md."""

import json
from pathlib import Path
import re
import unittest

ROOT = Path(__file__).resolve().parents[2]
ROLE = (ROOT / "docs/agents/triage-role.md").read_text(encoding="utf-8")
POLICY = (ROOT / "docs/agents/decision-policy.md").read_text(encoding="utf-8")
CASES = {
    c["id"]: c
    for c in json.loads(
        (Path(__file__).parent / "decision_cases.json").read_text(encoding="utf-8")
    )["cases"]
}


def policy_ids():
    return set(re.findall(r"^### ([A-Z])\. ", POLICY, flags=re.MULTILINE))


def policy_kinds():
    m = re.search(r"^\*\*决定种类\*\*[^：]*：(.*)$", POLICY, flags=re.MULTILINE)
    return [k.strip() for k in m.group(1).split("|")]


def cited_ids(text):
    return set(re.findall(r"规则 ([A-Z])\b", text))


class TriageRole(unittest.TestCase):
    def test_cited_rules_exist(self):
        cited = cited_ids(ROLE)
        self.assertTrue(cited)
        self.assertLessEqual(cited, policy_ids(), cited - policy_ids())

    def test_rule_lines_cite_only_existing_rules(self):
        lines = re.findall(r"^规则：(.*)$", ROLE, flags=re.MULTILINE)
        self.assertGreaterEqual(len(lines), 3)
        for line in lines:
            for r in cited_ids(line):
                self.assertIn(r, policy_ids(), line)

    def test_examples_match_real_cases(self):
        for case_id in (2, 7, 11, 12):
            section = ROLE.split(f"案例 {case_id}：", 1)[1].split("###")[0]
            self.assertEqual(
                cited_ids(section), set(CASES[case_id]["rules"]), case_id
            )

    def test_midrun_answer_format_documented(self):
        self.assertIn("任务单错了，新决定：", ROLE)
        section = ROLE.split("案例 7：", 1)[1]
        self.assertIn("决定：任务单错了，新决定：", section)

    def test_example_1_decision_line_is_plain(self):
        section = ROLE.split("案例 2：", 1)[1].split("###")[0]
        self.assertIn("决定：并入 #162\n", section)

    def test_decision_kinds_match_policy(self):
        line = re.search(r"^决定：<(.*)>$", ROLE, flags=re.MULTILINE).group(1)
        kinds = [k.strip().split("（")[0] for k in line.split(" | ")]
        self.assertEqual(
            kinds,
            policy_kinds(),
        )
        self.assertGreaterEqual(len(kinds), 5)
        self.assertIn("### N. 先观察", POLICY)
        rule_g = POLICY.split("### G. ", 1)[1].split("###", 1)[0]
        self.assertIn("docs/goal.md", rule_g)
        self.assertIn("docs/goal.md", line)
        self.assertIn("规则 N", ROLE)
        self.assertIn("规则 O", ROLE)

    def test_rule_l_quoted_verbatim(self):
        body = POLICY.split("### L. ", 1)[1].split("###", 1)[0]
        conclusion = re.search(r"\*\*结论\*\*：(.*)", body).group(1)
        self.assertIn(conclusion, ROLE)


class RehearsalGaps(unittest.TestCase):
    """One check per gap listed in docs/research/triage-rehearsal.md."""

    def section(self, title):
        return ROLE.split(title, 1)[1].split("\n## ", 1)[0]

    def test_01_merge_kind_names_n_from_list(self):
        self.assertIn("并入 #N", policy_kinds())
        self.assertIn("必须点名 N", ROLE)
        self.assertIn("N 必须出现在内核递进来的“当前工作项清单”里", ROLE)

    def test_02_requeue_is_escalated(self):
        self.assertIn("失败后的重排（规则 F）不归分诊答，遇到就上交，类别写“重排”", ROLE)

    def test_03_approval_questions_are_follow_ups(self):
        self.assertIn("一律是后续单，不会是原始立项", ROLE)

    def test_04_materials_listed(self):
        mats = self.section("## 内核递给你的材料")
        for w in ("正文原文", "把关方建议原文", "提问原文", "批不批", "Run 中途提问",
                  "已换上", "失败", "被放弃", "进行中",
                  "当前未关闭工作项清单（编号、标题、状态）", "同一来源此前提过的后续单清单"):
            self.assertIn(w, mats)

    def test_05_missing_material_answer(self):
        self.assertIn("缺材料：<缺哪一样>", policy_kinds())
        self.assertIn("不算“拿不准”", ROLE)
        self.assertIn("内核按上交处理并记下缺什么", ROLE)
        self.assertIn("材料都在时不得用它", ROLE)
        self.assertIn("决定：缺材料：", ROLE.split("### 示例 5", 1)[1])

    def test_06_observe_vs_hoard(self):
        self.assertIn("只有“疑似问题、尚未证实”才用先观察", ROLE)
        self.assertIn("问题已经证实、只是现在不做，用“攒着”", ROLE)

    def test_07_mixed_ticket_narrows(self):
        self.assertIn("只做会让结果出错的那几条", ROLE)
        self.assertIn("哪几条不做、依据哪条规则", ROLE)
        self.assertIn("全部条目都只是“更严谨”，才整张关掉", ROLE)

    def test_08_hoard_wait_target(self):
        self.assertIn("清单里的一张工作项", ROLE)
        self.assertIn("口头指示不算，除非已经写进 docs/goal.md", ROLE)
        self.assertIn("里看不到就按“指不出”处理", ROLE)

    def test_09_escalation_covers_rule_l(self):
        concl = re.search(r"\*\*结论\*\*：(.*)", POLICY.split("### L. ", 1)[1]).group(1)
        head = concl.split("，分诊不得", 1)[0]
        cats = [c.strip() for c in re.split(r"、|以及", head) if c.strip()]
        self.assertGreaterEqual(len(cats), 7)
        section = self.section("## 必须上交给人的情形")
        for c in cats:
            self.assertIn(c, section)
        self.assertIn("设计取舍类", cats[5])

    def test_10_question_class_from_kernel(self):
        self.assertIn("类别由内核标明，你不自己判别", ROLE)

    def test_11_single_criterion_not_wording(self):
        self.assertIn("判据只有一个", ROLE)
        self.assertIn("不按词面判断", ROLE)
        for w in ("边角", "相邻情形", "衔接"):
            self.assertIn(w, ROLE)
        self.assertIn("悄悄放过错误输入", ROLE)

    def test_12_inconsistent_records_escalate(self):
        self.assertIn("记录不一致", ROLE)
        self.assertIn("类别写“记录不一致”", ROLE)


if __name__ == "__main__":
    unittest.main()
