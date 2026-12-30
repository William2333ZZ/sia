"""自定义定义里 done 只结束本节点、请求与产物同在一份结果里（#91 的四项，#518）。"""

import unittest
from pathlib import Path

from sia import definition, workflow


def entry(role, step, result=None, ok=True):
    return {"role": role, "step": step, "ok": ok, "output": "", "result": result or {}}


def decide(defn, *history):
    return workflow.decide({"request": "比较两种教学方法", "history": list(history)}, defn)


def two(**extra):
    return definition.parse({"nodes": [
        {"id": "design", "kind": "agent", "role": "设计员", "produces": ["design"]},
        {"id": "analyze", "kind": "agent", "role": "分析员", "needs": ["design"], "produces": ["analysis"]}], **extra})


def who(out):
    return out["next"]["role"], out["next"]["step"]


DESIGN = {"artifacts": {"design": "双盲对照"}}
SRC = Path(definition.__file__).read_text(encoding="utf-8")


class DoneEndsOnlyTheNode(unittest.TestCase):
    def test_done_on_first_node_goes_to_the_next(self):
        out = decide(two(), entry("设计员", "design", {"done": "设计完了"}))
        self.assertNotIn("done", out)
        self.assertEqual(who(out), ("分析员", "analyze"))
        self.assertIn("只写了 done、没有交", out["next"]["prompt"])  # 声明了产物却没交：当作做完，提示里写明

    def test_done_on_last_node_ends_ok(self):
        out = decide(two(), entry("设计员", "design", DESIGN), entry("分析员", "analyze", {"done": "好了"}))
        self.assertEqual(out["done"], {"ok": True, "summary": "好了"})

    def test_give_up_on_any_node_ends_not_ok(self):
        self.assertFalse(decide(two(), entry("设计员", "design", {"give_up": "做不了"}))["done"]["ok"])
        out = decide(two(), entry("设计员", "design", DESIGN), entry("分析员", "analyze", {"give_up": "不行"}))
        self.assertFalse(out["done"]["ok"])

    def test_done_without_wrapup_does_not_skip_later_nodes_or_wrapup(self):
        d = two(wrapup={"node": "analyze", "role": "收尾员"})
        self.assertEqual(who(decide(d, entry("设计员", "design", {"done": "x"}))), ("分析员", "analyze"))
        out = decide(d, entry("设计员", "design", DESIGN), entry("分析员", "analyze", {"done": "好了"}))
        self.assertEqual(who(out), ("收尾员", "wrapup:ok"))
        out = decide(d, entry("设计员", "design", {"give_up": "x"}))
        self.assertEqual(who(out), ("收尾员", "wrapup:fail"))

    def test_default_line_is_unchanged(self):
        out = workflow.decide({"request": "r", "history": [entry("implementer", "work", {"done": "好"})]})
        self.assertTrue(out["done"]["ok"] if "done" in out else True)


class RequestWithArtifacts(unittest.TestCase):
    def test_skill_with_artifacts_keeps_them(self):
        h = [entry("设计员", "design", {"skill": "tdd", "artifacts": {"design": "双盲对照"}})]
        out = decide(two(), *h)
        self.assertEqual(out["next"]["step"], "skill:tdd")
        out = decide(two(), *h, entry("设计员", "skill:tdd"))  # 技能做完，不再要求交一次
        self.assertEqual(who(out), ("分析员", "analyze"))
        self.assertIn("双盲对照", out["next"]["prompt"])

    def test_kernel_answer_returns_with_node_id_and_node_counts_done(self):
        h = [entry("设计员", "design", {"open_pr": {"title": "t", "body": "b"}, "artifacts": {"design": "双盲对照"}}),
             {"kernel": "open_pr", "step": "open-pr", "ok": False, "output": "标题不对", "data": {}}]
        out = decide(two(), *h)
        self.assertEqual(who(out), ("设计员", "design"))  # 不是 "work"
        self.assertIn("标题不对", out["next"]["prompt"])
        out = decide(two(), *h, entry("设计员", "design"))  # 看过答复后写任意内容，不必再交产物
        self.assertEqual(who(out), ("分析员", "analyze"))
        self.assertIn("双盲对照", out["next"]["prompt"])

    def test_give_up_after_request_with_artifacts_ends_not_ok(self):
        first = entry("设计员", "design", {"skill": "tdd", "artifacts": {"design": "X"}})
        out = decide(two(), first, entry("设计员", "skill:tdd", {"give_up": "做不了"}))
        self.assertEqual(out["done"], {"ok": False, "summary": "做不了"})
        ans = {"kernel": "open_pr", "step": "open-pr", "ok": True, "output": "", "data": {}}
        first = entry("设计员", "design", {"open_pr": {"title": "t", "body": "b"}, "artifacts": {"design": "X"}})
        out = decide(two(), first, ans, entry("设计员", "design", {"give_up": "算了"}))
        self.assertFalse(out["done"]["ok"])

    def test_request_without_artifacts_still_waits_for_them(self):
        h = [entry("设计员", "design", {"skill": "tdd"}), entry("设计员", "skill:tdd")]
        self.assertEqual(who(decide(two(), *h)), ("设计员", "work"))  # 催交：原有行为


class FormatNotes(unittest.TestCase):
    def test_doc_text(self):
        self.assertNotIn("续单见 #36", SRC)
        self.assertNotIn("续单见 #36", Path(workflow.__file__).read_text(encoding="utf-8"))
        self.assertIn("The node id `review` means nothing by itself, because a verdict is read where the Station has `reviews`", SRC)
        self.assertIn("says that this node is done, and does not end the Line", SRC)
        self.assertIn("A request such as `skill` or `open_pr` may stand beside the artifacts", SRC)
        self.assertIn("the next node is told that it wrote only `done` and handed over nothing", SRC)


if __name__ == "__main__":
    unittest.main()
