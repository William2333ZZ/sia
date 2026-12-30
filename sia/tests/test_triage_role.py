"""triage-role.md must only cite rules that exist in decision-policy.md."""

import ast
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
    if m is None:
        raise AssertionError("decision-policy 里找不到“**决定种类**：”行：写法被改了？请同步测试")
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
            section = section_of(ROLE, f"案例 {case_id}：", "###")
            self.assertEqual(
                cited_ids(section), set(CASES[case_id]["rules"]), case_id
            )

    def test_midrun_answer_format_documented(self):
        self.assertIn("任务单错了，新决定：", ROLE)
        section = section_of(ROLE, "案例 7：", "###")
        self.assertIn("决定：任务单错了，新决定：", section)

    def test_example_1_decision_line_is_plain(self):
        section = section_of(ROLE, "案例 2：", "###")
        self.assertIn("决定：并入 #9162\n", section)

    def test_decision_kinds_match_policy(self):
        m = re.search(r"^决定：<(.*)>$", ROLE, flags=re.MULTILINE)
        self.assertIsNotNone(m, "找不到三行格式模板里的“决定：<…>”行")
        line = m.group(1)
        kinds = [k.strip().split("（")[0] for k in line.split(" | ")]
        self.assertEqual(kinds, policy_kinds())
        self.assertGreaterEqual(len(kinds), 5)
        self.assertIn("### N. 先观察", POLICY)
        rule_g = section_of(POLICY, "### G. ", "###")
        self.assertIn("docs/goal.md", rule_g)
        wait = [l for l in ROLE.splitlines() if l.startswith("- “攒着”必须写明")]
        self.assertEqual(len(wait), 1)
        self.assertIn("docs/goal.md", wait[0])
        self.assertIn("规则 N", ROLE)
        self.assertIn("规则 O", ROLE)

    def test_rule_l_quoted_verbatim(self):
        self.assertIn(rule_l_conclusion(), ROLE)

    def test_template_rule_line_cites_a_letter(self):
        m = re.search(r"^规则：<(.*)>$", ROLE, flags=re.MULTILINE)
        self.assertIsNotNone(m, "找不到三行格式模板里的“规则：<…>”行")
        self.assertNotIn("无", m.group(1), "模板规则行不得提供“无”")
        self.assertIn("规则", m.group(1))


def section_of(text, title, end="\n## "):
    """Return the part of text after `title` up to `end`; fail with a clear message."""
    if title not in text:
        raise AssertionError(f"找不到小节标题“{title}”：标题被改名了？请同步测试")
    return text.split(title, 1)[1].split(end, 1)[0]


def answer_blocks():
    """(heading, decision, rules, reason) for every answer in the examples.

    An optional fourth "scope limit" line is allowed (examples 12, 13)."""
    examples = section_of(ROLE, "\n## 示例")
    out = []
    for part in examples.split("\n### ")[1:]:
        m = re.search(r"```\n决定：(.*)\n规则：(.*)\n理由：(.*)\n(?:范围限定：.*\n)?(?:优先级：.*\n)?```", part)
        if m:
            out.append((part.splitlines()[0], *m.groups()))
    return out


def material_names(role):
    """Names in the materials list the Kernel hands you: no leading dash, no trailing fullwidth semicolon or full stop,
    no parenthetical note, and cut at the first fullwidth colon (the rest is an explanation)."""
    names = []
    for l in section_of(role, "## 内核递给你的材料").splitlines():
        if l.startswith("- "):
            item = re.sub(r"（[^）]*）", "", l[2:].strip()).split("：", 1)[0]
            names.append(item.rstrip("；。").strip())
    return names


def missing_material_errors(role):
    """Every item of every example missing-material decision must equal a material name."""
    names = material_names(role)
    errs = []
    for part in section_of(role, "\n## 示例").split("\n### ")[1:]:
        for d in re.findall(r"^决定：(缺材料：.*)$", part, re.M):
            for name in d[len("缺材料："):].split("；"):
                if name not in names:
                    errs.append(f"“{name}”不是材料一节里的名称（须完全相等）")
    return errs


def quoted_missing_material_errors(role):
    """Every quoted missing-material phrase anywhere in the role doc: each item must equal a material name."""
    names = material_names(role)
    errs = []
    for q in re.findall(r"“(缺材料：[^”]*)”", role):
        for name in q[len("缺材料："):].split("；"):
            if name in ("…", "<第一样>", "<第二样>…", "<第二样>"):
                continue
            name = name.replace("…", "")
            if name and name not in names:
                errs.append(f"“{name}”不是材料一节里的名称（须完全相等）")
    return errs


def rule_l_conclusion():
    body = section_of(POLICY, "### L. ", "###")
    m = re.search(r"\*\*结论\*\*：(.*)", body)
    if m is None:
        raise AssertionError("规则 L 小节里找不到“**结论**：”：写法被改了？请同步测试")
    return m.group(1)


def midrun_forms():
    m = re.search(r"^\*\*Run 中途答复写法\*\*：(.*)$", ROLE, flags=re.MULTILINE)
    if m is None:
        raise AssertionError("triage-role 里找不到“**Run 中途答复写法**：”行：写法被改了？请同步测试")
    return [k.strip() for k in m.group(1).split("|")]


def midrun_pattern():
    parts = []
    for form in midrun_forms():
        p = re.escape(form).replace(re.escape("<字母>"), "[A-Z]").replace("N", "[0-9]+")
        parts.append(p)
    return re.compile("(?:" + "|".join(parts) + ")")


class AnswerFormat(unittest.TestCase):
    """Structure checks on the worked examples, not on wording."""

    def test_midrun_forms_are_narrow_and_not_policy_kinds(self):
        pat = midrun_pattern()
        self.assertEqual(len(midrun_forms()), 4)
        for good in ("选 A：读法一", "验收第 2 条改为“留一条测试”", "放弃：前提没换上",
                     "任务单错了，新决定：x"):
            self.assertTrue(pat.match(good), good)
        for bad in ("验收没问题，批准", "选 A", "选项一", "验收第 条改为", "选 a：x"):
            self.assertFalse(pat.match(bad), bad)
        self.assertIn("不属于“决定种类”", POLICY)
        self.assertIn("Run 中途提问的答复写法", POLICY)

    def test_example_10_uses_no_real_work_item_number(self):
        section = section_of(ROLE, "### 示例 10", "###")
        self.assertNotIn("#420", section)

    def test_every_example_decision_is_a_known_kind(self):
        blocks = answer_blocks()
        self.assertGreaterEqual(len(blocks), 6, "示例三行答复少于 6 个，解析失败？")
        kinds = [k.split("：")[0].replace("#N", "").strip() for k in policy_kinds()]
        for head, decision, _, _ in blocks:
            ok = midrun_pattern().match(decision) is not None or any(
                decision.startswith(k) for k in kinds
            )
            self.assertTrue(ok, f"{head}：决定行“{decision}”不是已知种类")

    def test_scoped_examples_are_parsed(self):
        heads = [h for h, *_ in answer_blocks()]
        self.assertTrue(any("示例 12" in h for h in heads), "带范围限定的示例 12 没被解析")
        self.assertTrue(any("示例 13" in h for h in heads), "带范围限定的示例 13 没被解析")

    def test_protected_only_escalates_with_rule_l(self):
        self.assertIn("决定行写“上交给人”，规则行写“规则 L”，理由行以“类别：受保护路径”开头", ROLE)
        self.assertIn("I 与 L 的先后", POLICY)

    def test_rule_p_example_not_copied_from_431(self):
        body = section_of(POLICY, "### P. ", "\n## ")
        for phrase in ("四条", "考题已被说明照着改过", "原始答复没留档", "前缀过宽"):
            self.assertNotIn(phrase, body)
        self.assertNotIn("前缀过宽", json.dumps(CASES[32], ensure_ascii=False))

    def test_examples_not_copied_from_431(self):
        examples = section_of(ROLE, "\n## 示例")
        for phrase in ("前缀过宽", "前缀太宽", "前缀", "文件名前缀"):
            self.assertNotIn(phrase, examples)

    def test_escalation_answers_use_rule_l(self):
        seen = 0
        for head, decision, rules, _ in answer_blocks():
            if decision == "上交给人":
                seen += 1
                self.assertEqual(rules, "规则 L", f"{head}：上交给人时规则行必须是规则 L")
        self.assertGreaterEqual(seen, 2, "上交示例应至少两个（拿不准类和重排类）")

    def test_missing_material_cites_the_rule_that_needs_it(self):
        found = False
        for head, decision, rules, _ in answer_blocks():
            if decision.startswith("缺材料："):
                found = True
                self.assertTrue(
                    cited_ids(rules) and "L" not in cited_ids(rules),
                    f"{head}：缺材料要引用让材料成为必要的那条规则，不写规则 L",
                )
        self.assertTrue(found, "没有缺材料示例")

    def test_requeue_escalation_example(self):
        reasons = [
            r for _, d, _, r in answer_blocks() if d == "上交给人" and r.startswith("类别：")
        ]
        self.assertTrue(
            any(r.startswith("类别：重排") for r in reasons), "缺“类别：重排”的上交示例"
        )

    def test_escalation_categories_are_in_rule_l(self):
        concl = rule_l_conclusion()
        for cat in ("失败后的重排", "记录本身前后不一"):
            self.assertIn(cat, concl, f"规则 L 没有列出上交类别“{cat}”")

    def test_missing_material_example_is_marked_illustrative(self):
        heads = [h for h, d, _, _ in answer_blocks() if d.startswith("缺材料：")]
        self.assertTrue(heads and all("仅演示" in h for h in heads),
                        "缺材料示例标题必须注明只演示格式、不是真实决定")


class RehearsalGaps(unittest.TestCase):
    """Rehearsal gaps that can be checked against structure or policy."""

    def test_missing_material_template_allows_several(self):
        m = re.search(r"^决定：<(.*)>$", ROLE, flags=re.MULTILINE)
        self.assertIn("缺材料：<第一样>；<第二样>…", m.group(1))
        self.assertNotIn("缺材料：<缺哪一样>", ROLE)
        item = section_of(ROLE, "- “缺材料：<第一样>；<第二样>…”：", "\n- ")
        self.assertIn("全角分号", item)
        self.assertIn("内核递给你的材料", item)

    def test_multi_missing_example_uses_material_names(self):
        self.assertTrue([d for _, d, _, _ in answer_blocks()
                         if d.startswith("缺材料：") and "；" in d],
                        "没有列出多样缺材料的示例")
        self.assertEqual(missing_material_errors(ROLE), [])

    def test_quoted_missing_material_names_are_material_names(self):
        self.assertGreaterEqual(len(re.findall(r"“缺材料：", ROLE)), 3)
        self.assertEqual(quoted_missing_material_errors(ROLE), [])
        self.assertNotIn("缺材料：工作项状态", ROLE)
        self.assertIn("缺材料：当前未关闭工作项清单", ROLE)

    def test_quoted_name_check_catches_bad_names(self):
        bad = ROLE.replace("缺材料：当前未关闭工作项清单；…", "缺材料：工作项状态；…")
        self.assertNotEqual(bad, ROLE)
        errs = quoted_missing_material_errors(bad)
        self.assertTrue(errs and "工作项状态" in errs[0], errs)

    def test_policy_kind_old_wording_is_caught(self):
        bad = POLICY.replace("缺材料：<第一样>；<第二样>…", "缺材料：<缺哪一样>")
        self.assertNotEqual(bad, POLICY)
        m = re.search(r"^\*\*决定种类\*\*[^：]*：(.*)$", bad, flags=re.MULTILINE)
        bad_kinds = [k.strip() for k in m.group(1).split("|")]
        t = re.search(r"^决定：<(.*)>$", ROLE, flags=re.MULTILINE).group(1)
        kinds = [k.strip().split("（")[0] for k in t.split(" | ")]
        self.assertNotEqual(kinds, bad_kinds)

    def test_short_material_name_is_caught(self):
        decision = "决定：缺材料：被问的那张单的正文原文\n"
        self.assertIn(decision, ROLE)
        bad = ROLE.replace(decision, "决定：缺材料：这张单的正文原文\n")
        errs = missing_material_errors(bad)
        self.assertTrue(errs and "这张单的正文原文" in errs[0], errs)

    def test_colon_explained_material_names_are_bare(self):
        names = material_names(ROLE)
        self.assertIn("问题类别", names)
        self.assertIn("来源 Run 的状态", names)
        self.assertFalse([n for n in names if "：" in n], names)

    def test_missing_example_with_colon_material_is_accepted(self):
        decision = "决定：缺材料：被问的那张单的正文原文\n"
        ok = ROLE.replace(decision, "决定：缺材料：问题类别；来源 Run 的状态\n", 1)
        self.assertEqual(missing_material_errors(ok), [])

    def test_partial_items_do_not_narrow(self):
        line = [l for l in ROLE.splitlines() if "只看得到部分条目" in l]
        self.assertEqual(len(line), 1)
        self.assertIn("不许只凭看得到的那一条收窄批准", line[0])
        self.assertIn("缺材料：被问的那张单的正文原文", line[0])
        self.assertIn("只有正文完整递进来时才可以收窄批准", line[0])

    def test_title_only_not_judged_by_words(self):
        line = [l for l in ROLE.splitlines() if l.startswith("- 判据只有一个")]
        self.assertEqual(len(line), 1)
        self.assertIn("不按词面判断", line[0])
        self.assertIn("标题是仅有的材料", line[0])
        self.assertIn("缺材料：被问的那张单的正文原文", line[0])

    def test_merge_kind_in_policy_and_example_names_n(self):
        self.assertIn("并入 #N", policy_kinds(), "decision-policy 决定种类缺“并入 #N”")
        self.assertTrue(
            any(re.fullmatch(r"并入 #\d+", d) for _, d, _, _ in answer_blocks()),
            "并入示例没有点名工作项编号",
        )

    def test_materials_listed(self):
        mats = section_of(ROLE, "## 内核递给你的材料")
        for w in ("正文原文", "把关方建议原文", "提问原文", "批不批", "Run 中途提问",
                  "已换上", "失败", "被放弃", "进行中",
                  "当前未关闭工作项清单（编号、标题、状态）", "同一来源此前提过的后续单清单"):
            self.assertIn(w, mats, f"材料小节缺“{w}”")

    def test_missing_material_kind_in_policy(self):
        self.assertIn("缺材料：<第一样>；<第二样>…", policy_kinds(), "decision-policy 决定种类缺“缺材料”")

    def test_escalation_section_covers_rule_l_categories(self):
        head = rule_l_conclusion().split("，分诊不得", 1)[0]
        cats = [c.strip() for c in re.split(r"、|以及", head) if c.strip()]
        self.assertGreaterEqual(len(cats), 7, f"规则 L 类别解析出 {cats}")
        quoted = section_of(ROLE, "## 必须上交给人的情形")
        for c in cats:
            self.assertIn(c, quoted, f"上交小节缺规则 L 的类别“{c}”")


class SelfHostingThreeGaps(unittest.TestCase):
    """#435: escalate to a person, credibility of the measure comes first, scope limit."""

    def test_template_has_scope_limit_line(self):
        tpl = section_of(ROLE, "## 答复的固定格式", "\n## ")
        self.assertRegex(tpl, r"(?m)^范围限定：<")
        self.assertIn("X 归 #N，不要动", tpl)
        self.assertIn("不做", tpl)

    def test_policy_documents_scope_limit_wording(self):
        head = POLICY.split("## 规则", 1)[0]
        self.assertIn("**范围限定**", head)
        self.assertIn("X 归 #N，不要动", head)
        self.assertIn("不做", head)

    def test_examples_with_scope_limit_exist_and_are_not_the_cases(self):
        examples = section_of(ROLE, "\n## 示例")
        self.assertGreaterEqual(len(re.findall(r"(?m)^范围限定：", examples)), 2)
        for banned in ("#424", "#431", "#403", "#421", "#415", "0024"):
            self.assertNotIn(banned, examples)

    def test_rule_p_priority_over_g_written_in_both_docs(self):
        p = section_of(POLICY, "### P. ", "###")
        for w in ("考题是否被照着改过", "原始答复是否留档", "归类者是否与被考方同一方",
                  "空数据骗过", "排在其它条之前", "优先于 G", "决定方凭这些数字"):
            self.assertIn(w, p)
        self.assertIn("规则 P", ROLE)
        self.assertIn("规则 P 为准", ROLE)

    def test_policy_handoff_rule_text(self):
        i = section_of(POLICY, "### I. ", "###")
        self.assertIn("决定写“上交给人”，规则行写规则 L，理由行以“类别：受保护路径”开头", i)
        self.assertIn("受保护的那几处不做，转决定方", i)

    def test_new_cases_present(self):
        self.assertTrue({31, 32, 33} <= set(CASES))
        self.assertIn("上交给人", CASES[31]["decision"])
        self.assertEqual(set(CASES[32]["rules"]), {"P", "G"})
        self.assertIn("范围限定", CASES[33]["decision"])


class PriorityLine(unittest.TestCase):
    """#491: an approval adds a priority line; the Kernel does not read it yet, the decision maker sets the label."""

    def test_template_has_priority_line(self):
        tpl = section_of(ROLE, "## 答复的固定格式", "\n## ")
        self.assertRegex(tpl, r"(?m)^优先级：<p0 \| p1 \| p2>：<一句理由>$")
        self.assertIn("内核现在不读这一行", tpl)

    def test_policy_documents_priority(self):
        head = POLICY.split("## 规则", 1)[0]
        self.assertIn("**优先级**", head)
        self.assertIn("内核现在不读这一行", head)
        for s in ("挡着主线，或让 Run 白做", "结果会错、检查能被骗过、安全相关", "措辞、整理、可有可无"):
            self.assertIn(s, head)

    def test_priority_example_parsed_and_not_a_bench_case(self):
        examples = section_of(ROLE, "\n## 示例")
        self.assertRegex(examples, r"(?m)^优先级：p[012]：.+$")
        self.assertTrue(any("示例 14" in h for h, *_ in answer_blocks()))
        for banned in ("#424", "#431", "#403", "#421", "#415", "0024", "#491"):
            self.assertNotIn(banned, examples)

    def test_triage_labels_priority_section_is_english(self):
        t = (Path(__file__).resolve().parents[2] / "docs" / "agents" / "triage-labels.md").read_text(encoding="utf-8")
        self.assertIn("## Priority labels", t)
        for s in ("`p0`", "`p1`", "`p2`", "counts as `p2`", "one priority label",
                  "decision maker sets the priority", "Triage may suggest one"):
            self.assertIn(s, t)
        for s in ("## 优先级标签", "没标的按 `p2` 算", "优先级由决定方定"):
            self.assertNotIn(s, t)

    def test_triage_labels_fault_section_is_english_and_keeps_both_markers(self):
        t = (Path(__file__).resolve().parents[2] / "docs" / "agents" / "triage-labels.md").read_text(encoding="utf-8")
        self.assertIn("## Issues about a fault", t)
        for s in ("`bug`", "类型：修毛病", "Type: fix", "line of its own",
                  "fails because of the fault", "failure before the fix", "pass after it"):
            self.assertIn(s, t)
        for s in ("## 修毛病的单", "大小写不论", "缺了把关方不放行"):
            self.assertNotIn(s, t)

    def test_triage_labels_top_table_kept_with_two_columns(self):
        t = (Path(__file__).resolve().parents[2] / "docs" / "agents" / "triage-labels.md").read_text(encoding="utf-8")
        self.assertIn("| Label in mattpocock/skills | Label in our tracker | Meaning", t)
        for label in ("needs-triage", "needs-info", "ready-for-agent", "ready-for-human", "wontfix"):
            self.assertIn(f"| `{label}`", t)


class ProtectedOnlyEscalates(unittest.TestCase):
    """#903: when everything to change is a protected path, the decision uses the escalate-to-a-person kind the Kernel accepts."""

    REFUSED = "不派，转决定方"
    KINDS = ["批准", "不批准并关掉", "不批准并攒着", "并入 #N",
             "缺材料：<第一样>；<第二样>…", "上交给人"]
    EXAMPLE_13 = """### 示例 13（虚构：部分受保护）

问：#9520 的后续单——两处要改：`sia/report.py` 的一行措辞，以及内核一侧受保护的 ADR-0098（在 `docs/adr/` 下）。批不批？

```
决定：批准（只做 sia/report.py 那一处）
规则：规则 I、规则 A
理由：第一处 SIA 的实例能改；第二处是受保护路径，实例改不了，转决定方。
范围限定：ADR-0098 不做，转决定方
```
"""

    def test_refused_decision_word_is_gone(self):
        for rel in ("docs/agents/triage-role.md", "docs/agents/decision-policy.md",
                    "sia/tests/decision_cases.json"):
            lines = (ROOT / rel).read_text(encoding="utf-8").splitlines()
            held = [i for i, line in enumerate(lines, 1) if self.REFUSED in line]
            self.assertEqual(held, [], f"{rel} 第 {held} 行还写着内核不认的“{self.REFUSED}”，改成“上交给人”")

    def test_protected_only_example_escalates_with_category(self):
        blocks = [b for b in answer_blocks() if "全部是受保护路径" in b[0]]
        self.assertEqual(len(blocks), 1, "应当恰有一个“全部是受保护路径”的示例")
        _, decision, rules, reason = blocks[0]
        self.assertEqual(decision, "上交给人")
        self.assertEqual(rules, "规则 L")
        self.assertTrue(reason.startswith("类别：受保护路径"), reason)
        self.assertIn("docs/adr/", reason)

    def test_kinds_are_todays_list_without_the_refused_word(self):
        m = re.search(r"^决定：<(.*)>$", ROLE, flags=re.MULTILINE)
        template = [k.strip().split("（")[0] for k in m.group(1).split(" | ")]
        self.assertEqual(policy_kinds(), self.KINDS)
        self.assertEqual(template, self.KINDS)

    def test_partly_protected_still_approves_with_scope_line(self):
        bullet = [l for l in ROLE.splitlines() if l.startswith("- 全部要改的都是受保护路径")]
        self.assertEqual(len(bullet), 1)
        self.assertIn("只有一部分受保护：批准，范围限定写“受保护的那几处不做，转决定方”。", bullet[0])
        rule_i = section_of(POLICY, "### I. ", "###")
        self.assertIn("只有一部分受保护的：批准，并在范围限定里写明“受保护的那几处不做，转决定方”。", rule_i)
        self.assertIn(self.EXAMPLE_13, ROLE)


# The six decision kinds SIA's core accepts on a follow-up, in order.
# "do not approve, keep it" names a #number; a watch or a wait with no item number is
# written "escalate to a person" instead, and the Rules line always cites a rule letter.
ACCEPTED_KINDS = [
    "批准", "不批准并关掉", "不批准并攒着", "并入 #N",
    "缺材料：<第一样>；<第二样>…", "上交给人",
]
DOCS = {
    "docs/agents/triage-role.md": ROLE,
    "docs/agents/decision-policy.md": POLICY,
}


class AcceptedAnswerForms(unittest.TestCase):
    """#911: the two documents triage reads teach only answer forms the core accepts."""

    def test_kinds_list_is_the_six_accepted(self):
        # The parenthetical after the "keep it" kind only holds the "#number" wait, so
        # the text before the first fullwidth left parenthesis is the kind itself.
        m = re.search(r"^决定：<(.*)>$", ROLE, flags=re.MULTILINE)
        self.assertIsNotNone(m, "找不到三行格式模板里的“决定：<…>”行")
        template = [k.strip().split("（")[0] for k in m.group(1).split(" | ")]
        self.assertEqual(policy_kinds(), ACCEPTED_KINDS)
        self.assertEqual(template, ACCEPTED_KINDS)
        self.assertIn("不批准并攒着（等 #编号）", m.group(1))

    def test_every_rules_line_cites_an_existing_letter(self):
        for name, text in DOCS.items():
            held = [i for i, line in enumerate(text.splitlines(), 1) if "规则：无" in line]
            self.assertEqual(held, [], f"{name} 第 {held} 行含“规则：无”，规则行必须引用一条规则")
        m = re.search(r"^规则：<(.*)>$", ROLE, flags=re.MULTILINE)
        self.assertIsNotNone(m, "找不到三行格式模板里的“规则：<…>”行")
        self.assertNotIn("无", m.group(1), "模板的规则行不得提供“无”")
        seen = 0
        for head, _, rules, _ in answer_blocks():
            seen += 1
            letters = cited_ids(rules)
            self.assertTrue(letters, f"{head}：规则行“{rules}”没有引用任何规则字母")
            self.assertLessEqual(letters, policy_ids(), f"{head}：{letters - policy_ids()}")
        self.assertGreaterEqual(seen, 6, "示例三行答复少于 6 个，解析失败？")

    def test_no_numberless_wait_forms_and_rule_n_writes_both(self):
        for banned in ("等 <哪个功能下次被改>", "等 <阶段名> 结束"):
            for name, text in DOCS.items():
                self.assertNotIn(banned, text, f"{name} 还在教不带编号的等待“{banned}”")
        rule_n = section_of(POLICY, "### N. ", "###")
        self.assertIn("不批准并攒着", rule_n)
        self.assertIn("上交给人", rule_n)


class MainBlockLast(unittest.TestCase):
    """#502 point 3: no class/def may follow the if __name__ block, or running the file directly would silently skip those tests."""

    def test_nothing_defined_after_main_block(self):
        tree = ast.parse(Path(__file__).read_text(encoding="utf-8"))
        idx = [i for i, n in enumerate(tree.body)
               if isinstance(n, ast.If) and ast.unparse(n.test) == "__name__ == '__main__'"]
        self.assertEqual(len(idx), 1)
        after = tree.body[idx[0] + 1:]
        self.assertEqual([n for n in after if isinstance(n, (ast.ClassDef, ast.FunctionDef))], [])


if __name__ == "__main__":
    unittest.main()

