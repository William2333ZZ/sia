"""研究记录 docs/research/orca-loopforge-absorption.md（工作项 #36）的结构检查。

工作项要求：每条结论注明出处；吸收清单一条一张问题单，SIA 自己能改的和必须改内核的分开标明。
这些要求靠检查守，不靠审查时再数一遍。检查失败时按提示补全那一条。
"""

import re
import unittest
from pathlib import Path

DOC = Path(__file__).resolve().parent.parent.parent / "docs" / "research" / "orca-loopforge-absorption.md"
SOURCE = re.compile(r"`(orca|loopforge):[\w./-]+`")


def sections(text, pattern):
    """按 `### <pattern>` 小节切开，返回 {编号: 小节正文}。"""
    parts = re.split(r"^### ", text, flags=re.M)[1:]
    out = {}
    for part in parts:
        head = part.splitlines()[0]
        m = re.match(pattern, head)
        if m:
            out[m.group(1)] = part
    return out


class ResearchRecord(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.text = DOC.read_text(encoding="utf-8")
        cls.findings = sections(cls.text, r"([OL]\d+) ")
        cls.tickets = sections(cls.text, r"单 (\d+)[：:]")

    def test_both_projects_are_covered_with_findings(self):
        self.assertTrue([k for k in self.findings if k[0] == "O"], "缺少 Orca 的条目（### O1 …）")
        self.assertTrue([k for k in self.findings if k[0] == "L"], "缺少 LoopForge 的条目（### L1 …）")

    def test_role_findings_point_to_the_role_definitions(self):
        for key in ("L2", "L5"):
            with self.subTest(finding=key):
                current = self.findings[key].split("- **SIA 现在**：", 1)[1].split("\n- ", 1)[0]
                self.assertIn("](../../sia/definitions/default.roles.json)", current,
                              "请链接到提示词和技能的角色定义")
                self.assertNotRegex(current, r"\b(?:ROLE_BRIEF|SKILL_ROLES)\b")

    def test_l2_worth_section_marks_landed_and_pending_parts(self):
        # 工作项 #127：已落地的部分和仍待实施的部分要分开标明，且标的事实要和代码一致。
        worth = self.findings["L2"].split("- **值不值得吸收**：", 1)[1].split("\n- **对方的实现**", 1)[0]
        self.assertIn("**已落地**", worth)
        self.assertIn("**仍待实施**", worth)
        landed, pending = worth.split("**仍待实施**", 1)
        self.assertIn("default.roles.json", landed)
        from sia import workflow
        self.assertEqual(set(workflow.ROLES), {"implementer", "reviewer"})
        # 文档说默认角色还没填 artifacts：真填了就要改文档
        self.assertTrue(all(not r.artifacts for r in workflow.ROLES.values()), "默认角色已有 artifacts，请更新“仍待实施”")
        self.assertIn("artifacts", pending)

    def test_every_finding_has_what_it_does_sia_today_a_verdict_and_a_source(self):
        for key, body in self.findings.items():
            with self.subTest(finding=key):
                for field in ("**做法**", "**出处**"):
                    self.assertIn(field, body, f"{key} 缺少 {field}：每条结论要写清它怎么做、出处在哪")
                self.assertTrue("**SIA 现在**" in body or "**结论**" in body, f"{key} 没写 SIA 现在有没有")
                self.assertTrue("**值不值得吸收**" in body or "**结论**" in body, f"{key} 没写值不值得吸收")
                source = body.split("**出处**")[-1]
                self.assertRegex(source, SOURCE, f"{key} 的出处要写成 `orca:路径` 或 `loopforge:路径`")

    def test_every_finding_says_how_the_other_side_implements_it_with_a_source_path(self):
        # 工作项 #85：每一条都要有"对方的实现"一节，带对方仓库里的文件路径，并写明 SIA 能拿来用的部分。
        for key, body in self.findings.items():
            with self.subTest(finding=key):
                self.assertIn("**对方的实现**", body, f"{key} 缺少“对方的实现”一节")
                section = body.split("**对方的实现**")[1].split("- **出处**")[0]
                self.assertRegex(section, SOURCE, f"{key} 的“对方的实现”要写对方的文件路径，写成 `orca:路径` 或 `loopforge:路径`")
                self.assertIn("**SIA 能直接用的**", section, f"{key} 要写 SIA 能直接拿来用的部分（没有就写没有）")

    def test_source_table_lists_copied_files_that_exist_in_sia(self):
        table = self.text.split("### 拷进来的代码（来源表）")[1].split("\n## ")[0]
        rows = [r for r in table.splitlines() if r.startswith("| ") and not r.startswith("| 来源") and not r.startswith("|---")]
        self.assertGreaterEqual(len(rows), 6)
        root = DOC.parents[2]
        for row in rows:
            with self.subTest(row=row[:40]):
                cells = [c.strip() for c in row.strip("|").split("|")]
                self.assertEqual(len(cells), 3, "来源表每行三栏：来源 / 放在哪里 / 改了什么")
                self.assertRegex(cells[0], SOURCE)
                paths = re.findall(r"`(sia/[\w./-]+)`", cells[1])
                self.assertTrue(paths, "“放在哪里”要写 SIA 里的文件路径")
                for p in paths:
                    self.assertTrue((root / p).exists(), f"来源表里的 {p} 不存在")

    def test_backlog_is_numbered_from_one_without_gaps(self):
        numbers = sorted(int(n) for n in self.tickets)
        self.assertEqual(numbers, list(range(1, len(numbers) + 1)), "吸收清单的编号要从 1 连续排下去")
        self.assertGreaterEqual(len(numbers), 1)

    def test_every_ticket_says_who_changes_it_and_why(self):
        for number, body in self.tickets.items():
            with self.subTest(ticket=number):
                owner = re.search(r"- \*\*归属\*\*：(.+)", body)
                self.assertTrue(owner, f"单 {number} 缺少归属：写“SIA 自己”或“内核”")
                self.assertRegex(owner.group(1), r"^(SIA 自己|\*\*内核\*\*)",
                                 f"单 {number} 的归属要以“SIA 自己”或“**内核**”开头")
                for field in ("**要什么**", "**为什么**", "**出处**"):
                    self.assertIn(field, body, f"单 {number} 缺少 {field}")

    def test_kernel_tickets_do_not_name_files_to_edit_in_the_kernel_package(self):
        # 要改内核的只写要什么、为什么，由决定方安排：不替决定方指定改哪个内核文件的哪一行。
        for number, body in self.tickets.items():
            owner = re.search(r"- \*\*归属\*\*：(.+)", body).group(1)
            if owner.startswith("**内核**"):
                with self.subTest(ticket=number):
                    self.assertNotRegex(body, r"kernel/\w+\.py:\d+", f"单 {number} 不要指到内核文件的具体行")

    def test_dependencies_only_point_to_earlier_tickets(self):
        for number, body in self.tickets.items():
            line = re.search(r"- \*\*依赖\*\*：(.+)", body)
            self.assertTrue(line, f"单 {number} 缺少依赖（没有就写“无”）")
            for dep in re.findall(r"单 (\d+)", line.group(1)):
                with self.subTest(ticket=number, dep=dep):
                    self.assertLess(int(dep), int(number), f"单 {number} 只能依赖排在它前面的单")

    def test_ticket_sources_point_to_existing_findings(self):
        for number, body in self.tickets.items():
            cited = re.findall(r"\b([OL]\d+)\b", body.split("**出处**")[-1])
            for key in cited:
                with self.subTest(ticket=number, finding=key):
                    self.assertIn(key, self.findings, f"单 {number} 引用了不存在的条目 {key}")

    def test_both_owners_appear_in_the_backlog(self):
        owners = [re.search(r"- \*\*归属\*\*：(.+)", b).group(1) for b in self.tickets.values()]
        self.assertTrue(any(o.startswith("SIA 自己") for o in owners))
        self.assertTrue(any(o.startswith("**内核**") for o in owners))


if __name__ == "__main__":
    unittest.main()
