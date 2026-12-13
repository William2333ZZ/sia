"""#668（ADR-0030）：动手方请求远程检查；答复交回同一会话；把关方不能用；通过之后不再发。"""
import unittest

from sia import workflow
from sia.tests.test_workflow import IMPL, REV, call, kernel

PROJECT = {"name": "front", "repo": "someone/sia-front", "branch": "main",
           "check": ["npm", "test"], "check_text": "npm test", "empty": False}


def decide(*history, item=None, project=False):
    msg = {"mode": "work", "request": "加一条命令", "item": item, "history": list(history)}
    if project:
        msg["project"] = PROJECT
    return workflow.decide(msg)


def item(body):
    return {"number": 668, "title": "t", "body": body}


ASK = call(IMPL, {"remote_check": "mac-full"})
PASS = call(REV, {"verdict": "pass", "report": "ok"}, step="review")


def answer(result, ok=True, output="日志"):
    return {"step": "remote-check", "kernel": "remote_check", "ok": ok, "output": output,
            "data": {"check": "mac-full", "result": result, "summary": "s", "output": output} if ok else {}}


class NamesDoNotCrossLines(unittest.TestCase):
    def test_empty_name_does_not_take_next_line(self):
        for body in ("远程检查：\nlinux-smoke\n", "远程检查：  \n\nlinux-smoke", "远程检查:\r\nlinux-smoke"):
            self.assertEqual(workflow._remote_check_names({"body": body}), [], body)

    def test_same_line_name_still_found(self):
        self.assertEqual(workflow._remote_check_names({"body": "x\n  远程检查： linux-smoke \n远程检查:mac-full"}),
                         ["linux-smoke", "mac-full"])


class Request(unittest.TestCase):
    def test_request_goes_to_kernel(self):
        self.assertEqual(decide(ASK)["kernel"], {"op": "remote_check", "step": "remote-check", "check": "mac-full"})

    def test_remote_check_wins_over_handoff(self):
        out = decide(call(IMPL, {"remote_check": "mac-full", "handoff": "review"}))
        self.assertEqual(out["kernel"]["op"], "remote_check")

    def test_non_string_or_empty_is_ignored(self):
        for v in (None, "", "  ", 3, ["a"], {"a": 1}, True):
            out = decide(call(IMPL, {"remote_check": v, "handoff": "review"}))
            self.assertEqual(out["kernel"]["op"], "review_copy", v)

    def test_external_project_run(self):
        self.assertEqual(decide(ASK, project=True)["kernel"]["op"], "remote_check")


class Answers(unittest.TestCase):
    def test_each_outcome_returns_to_same_session(self):
        for result in ("过", "没过", "没验证"):
            n = decide(ASK, answer(result))["next"]
            self.assertEqual((n["role"], n["continue"]), (IMPL, True), result)
            self.assertIn(result, n["prompt"])

    def test_refusal_returns_to_same_session(self):
        n = decide(ASK, answer("", ok=False, output="这次 Run 已经跑了 3 次"))["next"]
        self.assertEqual((n["role"], n["continue"]), (IMPL, True))
        self.assertIn("已经跑了 3 次", n["prompt"])

    def test_handoff_still_works_after_answer(self):
        out = decide(ASK, answer("过"), call(IMPL, {"handoff": "review"}))
        self.assertEqual(out["kernel"]["op"], "review_copy")


class Reviewer(unittest.TestCase):
    def test_reviewer_request_is_ignored(self):
        h = [call(IMPL, {"handoff": "review"}), kernel("review_copy"),
             call(REV, {"verdict": "fail", "report": "不行", "remote_check": "mac-full"}, step="review")]
        out = decide(*h)
        self.assertNotIn("kernel", out)
        self.assertEqual(out["next"]["role"], IMPL)

    def test_not_sent_after_pass(self):
        h = [call(IMPL, {"handoff": "review"}), kernel("review_copy"), PASS, ASK]
        out = decide(*h)
        self.assertNotIn("kernel", out)
        n = out["next"]
        self.assertEqual((n["role"], n["continue"]), (IMPL, True))
        self.assertIn("审查已经通过，不再跑远程检查，请收尾", n["prompt"])

    def test_sent_again_in_new_round_after_fail(self):
        fail = call(REV, {"verdict": "fail", "report": "不行"}, step="review")
        h = [call(IMPL, {"handoff": "review"}), kernel("review_copy"), fail, ASK]
        self.assertEqual(decide(*h)["kernel"]["op"], "remote_check")


class Prompt(unittest.TestCase):
    BODY = "做点事\n远程检查：mac-full\n远程检查: linux-smoke\n正文里提到 远程检查：mac-full 不算\n远程检查：Bad_Name\n"

    def test_lines_add_a_section(self):
        for proj in (False, True):
            # #828：这一段长说明只发给带 kernel-line 标签的单；普通单的那一行在 test_kickoff.py 查
            p = decide(item={**item(self.BODY), "labels": ["kernel-line"]}, project=proj)["next"]["prompt"]
            self.assertIn("mac-full", p)
            self.assertIn("linux-smoke", p)
            section = p.split("远程检查：这张任务单")[1].split("要做的工作")[0]
            self.assertNotIn("Bad_Name", section)
            self.assertIn('{"remote_check":', section)
            self.assertIn("最多跑 3 次", section)
            self.assertIn("不是你的改动的错", section)
            self.assertIn("不是指令", section)

    def test_without_line_prompt_is_unchanged(self):
        for body in ("没有", "正文里提到 远程检查：mac-full 不算", "远程检查：Bad_Name"):
            p = decide(item=item(body))["next"]["prompt"]
            self.assertNotIn("remote_check", p)
            self.assertNotIn("最多跑 3 次", p)
        self.assertEqual(workflow._role_brief(IMPL), workflow.ROLE_BRIEF[IMPL])

    def test_not_in_protocol(self):
        self.assertNotIn("remote_check", workflow.PROTOCOL)


if __name__ == "__main__":
    unittest.main()
