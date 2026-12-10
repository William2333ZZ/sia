"""动手方、把关方的提示词里要有“工具用法”三点规矩（#539）；删掉任何一点都会失败。"""
import unittest

from sia import workflow

POINTS = (
    "写文件、改文件用 Write / Edit 工具；不用 shell 重定向、here-doc、tee、sed -i 去写文件",
    "一条命令只做一件事",
    "不要用换行、&&、;、管道把几件事拼成一条",
    "先把它拆成最简单的单条命令重试一次",
    "动手方照常交给把关方",
    "把关方把自己没能跑的检查写进变更说明（change-note.md）的“没跑什么”，写明被拒的命令原文",
    "不要为此停下来问决定方要权限",
)
# 模板里说明名和节名是占位符，按对象取
TEMPLATE_POINTS = POINTS[:4] + (
    "动手方照常交给把关方",
    "把关方把自己没能跑的检查写进@@NOTE_LABEL@@（change-note.md）的“@@NOTE_SECTION@@”，写明被拒的命令原文",
    "不要为此停下来问决定方要权限",
)


class ToolRuleTest(unittest.TestCase):
    def test_both_roles_carry_every_point_once(self):
        for name in ("implementer", "reviewer"):
            text = workflow.ROLE_BRIEF[name]
            for p in POINTS:
                self.assertEqual(text.count(p), 1, (name, p))

    def test_rejected_command_not_routed_via_handoff_note(self):
        # 把关方看不到动手方的说明，原文不能指望经由它传递
        self.assertNotIn("在交给把关方的说明里写明", workflow.TOOL_RULE)

    def test_rule_text_is_the_shared_one(self):
        self.assertIn("@@TOOLS@@", workflow.ROLES["implementer"].prompt)
        self.assertIn("@@TOOLS@@", workflow.ROLES["reviewer"].prompt)
        for p in TEMPLATE_POINTS:
            self.assertIn(p, workflow.TOOL_RULE)

    def test_project_target_gets_its_own_note_name_and_section(self):
        from sia import target
        proj = {**target.SIA, "note": {**target.SIA["note"], "label": "交付说明",
                                       "sections": ["做了什么", "怎么试", "没做什么"]}}
        text = workflow.brief(workflow.ROLES["reviewer"], proj)
        self.assertIn("写进交付说明（change-note.md）的“没做什么”，写明被拒的命令原文", text)
        self.assertNotIn("@@", text)


if __name__ == "__main__":
    unittest.main()
