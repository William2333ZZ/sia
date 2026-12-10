"""#610：kernel-line 的单，动手方和把关方的说明里写明只跑相关测试；其他单不出现。"""
import unittest

from sia import workflow
from sia.tests.test_workflow import IMPL, call, kernel

PROJECT = {"name": "front", "repo": "someone/sia-front", "branch": "main",
           "check": ["npm", "test"], "check_text": "npm test", "empty": False}

MARK = "不跑全量测试"
WHY = "30 分钟上限"


def decide(*history, item=None):
    return workflow.decide({"mode": "work", "request": "加一条命令", "item": item, "history": list(history)})


def item(labels):
    return {"number": 610, "title": "t", "body": "b", "labels": labels}


def implementer_prompt(it):
    return decide(item=it)["next"]["prompt"]


def reviewer_prompt(it):
    return workflow._review_prompt(it, "work")


class KernelLineTestScope(unittest.TestCase):
    def test_kernel_line_item_gets_rule_in_both_roles(self):
        for labels in (["kernel-line"], [{"name": "kernel-line"}, {"name": "x"}]):
            it = item(labels)
            for p in (implementer_prompt(it), reviewer_prompt(it)):
                self.assertIn(MARK, p)
                self.assertIn(WHY, p)
        self.assertIn("没跑哪些", reviewer_prompt(item(["kernel-line"])))
        self.assertIn("不在基线上跑全量", reviewer_prompt(item(["kernel-line"])))

    def test_other_items_do_not_get_it(self):
        for it in (None, {"number": 1, "title": "t", "body": "b"}, item([]), item(["bug"]), item([{"name": "bug"}])):
            for p in (implementer_prompt(it), reviewer_prompt(it)):
                self.assertNotIn(MARK, p)
                self.assertNotIn(WHY, p)

    def test_other_items_brief_is_unchanged(self):
        self.assertEqual(workflow._role_brief(workflow.REVIEWER, item(["bug"])), workflow.ROLE_BRIEF[workflow.REVIEWER])
        self.assertEqual(workflow._role_brief(workflow.IMPLEMENTER), workflow.ROLE_BRIEF[workflow.IMPLEMENTER])

    def test_project_run_never_gets_rule(self):
        # #611 第 2 条：外部项目那份对象说明下，即使带 kernel-line 标签也不加
        for labels in (["kernel-line", "project:x"], [{"name": "kernel-line"}, {"name": "project:x"}],
                       [{"name": "kernel-line"}]):
            it = item(labels)
            msg = {"mode": "work", "request": "做一个登录页", "item": it, "project": PROJECT}
            hand, rc = call(IMPL, {"handoff": "review"}), kernel("review_copy")
            first = workflow.decide({**msg, "history": []})["next"]["prompt"]
            review = workflow.decide({**msg, "history": [hand, rc]})["next"]["prompt"]
            for p in (first, review):
                self.assertNotIn(MARK, p)
                self.assertNotIn(WHY, p)


if __name__ == "__main__":
    unittest.main()
