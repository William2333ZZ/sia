"""动手方、把关方的提示词里要有“工具用法”三点规矩（#539）；删掉任何一点都会失败。"""
import unittest

from sia import workflow

POINTS = (
    "写文件、改文件用 Write / Edit 工具；不用 shell 重定向、here-doc、tee、sed -i 去写文件",
    "一条命令只做一件事",
    "不要用换行、&&、;、管道把几件事拼成一条",
    "先把它拆成最简单的单条命令重试一次",
    "写明被拒的命令原文",
    "不要为此停下来问决定方要权限",
)


class ToolRuleTest(unittest.TestCase):
    def test_both_roles_carry_every_point_once(self):
        for name in ("implementer", "reviewer"):
            text = workflow.ROLE_BRIEF[name]
            for p in POINTS:
                self.assertEqual(text.count(p), 1, (name, p))

    def test_rule_text_is_the_shared_one(self):
        self.assertIn("@@TOOLS@@", workflow.ROLES["implementer"].prompt)
        self.assertIn("@@TOOLS@@", workflow.ROLES["reviewer"].prompt)
        for p in POINTS:
            self.assertIn(p, workflow.TOOL_RULE)


if __name__ == "__main__":
    unittest.main()
