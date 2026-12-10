"""提后续单前先查重的规矩，动手方和把关方的提示词里都要有，项目 Run 也有（#568）。"""
import unittest

from sia import target, workflow

POINTS = (
    "用 file_issue 提后续单之前，先核对有没有已经提过同一件事的单",
    "本次 Run 自己已经提过的",
    "仓库里开着的单",
    "已有就不再提，改为在收尾说明里写“已有 #N 覆盖”",
    "拿不准是否同一件事时照常提，并在正文第一句写明“可能与 #N 重复”",
    "followups 里的每一条同样要先查重：已有就在 report 里写“已有 #N 覆盖”，不要写进 followups",
    "材料里没有本次 Run 的已提单，说明还没提过，不是“看不到”，照常提",
    "只有确实看到别的环节提过单、却拿不到编号或正文时，才不要自己想办法绕，另提一张需要 Kernel 配合的单",
)


class FollowupDedupeRule(unittest.TestCase):
    def test_both_roles_carry_every_point_once(self):
        for name in ("implementer", "reviewer"):
            for p in POINTS:
                self.assertEqual(workflow.ROLE_BRIEF[name].count(p), 1, (name, p))

    def test_project_run_carries_it_too(self):
        proj = target.from_project({"name": "p", "repo": "r", "branch": "main", "check": ["c"], "check_text": "c", "empty": False})
        for name in ("implementer", "reviewer"):
            text = workflow.brief(workflow.ROLES[name], proj)
            for p in POINTS:
                self.assertIn(p, text, (name, p))


if __name__ == "__main__":
    unittest.main()
