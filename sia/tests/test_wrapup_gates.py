"""Workflow 写成数据（三之二，#162）：收尾由定义驱动、闸门带参数、#159 的评审残留判定。
重点是两项功能相接的情形：判定后补参、同一角色先判定再在普通站续做、独立收尾角色。"""

import unittest

from sia import definition, kickoff, workflow


def entry(role, step, result=None, ok=True, output=""):
    return {"role": role, "step": step, "ok": ok, "output": output, "result": result or {}}


def kern(op, step, ok=True, output="", data=None):
    return {"kernel": op, "step": step, "ok": ok, "output": output, "data": data or {}}


def decide(defn, *history):
    return workflow.decide({"request": "做方案", "history": list(history)}, defn)


def nxt(out):
    n = out["next"]
    return n["role"], n["step"]


def line(**extra):
    """甲出方案 → 乙评审（不通过退回方案、最多 1 次）→ 丙交付。"""
    return definition.parse({"nodes": [
        {"id": "design", "kind": "agent", "role": "甲", "produces": ["design"]},
        {"id": "review", "kind": "agent", "station": "review", "role": "乙", "needs": ["design"],
         "produces": ["review"], "reject_to": "design", "max_reworks": 1},
        {"id": "deliver", "kind": "agent", "role": "丙", "needs": ["review"], "produces": ["delivery"]}], **extra})


DESIGNED = entry("甲", "design", {"artifacts": {"design": "d"}})
PASSED = entry("乙", "review", {"verdict": "pass", "artifacts": {"review": "ok"}})
DELIVERED = entry("丙", "deliver", {"artifacts": {"delivery": "x"}})


class TwoReviewStations(unittest.TestCase):
    """两个评审站审同一份方案：被退回范围里另一个评审站不能带着旧的“通过”。"""

    def setUp(self):
        self.d = definition.parse({"nodes": [
            {"id": "design", "kind": "agent", "role": "甲", "produces": ["design"]},
            {"id": "r1", "kind": "agent", "station": "review", "role": "乙", "needs": ["design"],
             "produces": ["a"], "reject_to": "design", "max_reworks": 2},
            {"id": "r2", "kind": "agent", "station": "review", "role": "乙", "needs": ["design"],
             "produces": ["b"], "reject_to": "design", "max_reworks": 2}]})

    def test_second_review_failing_sends_both_reviews_through_again(self):
        h = [DESIGNED, entry("乙", "r1", {"verdict": "pass", "artifacts": {"a": "1"}}),
             entry("乙", "r2", {"verdict": "fail", "report": "不行"}),
             entry("甲", "design", {"artifacts": {"design": "d2"}})]
        self.assertEqual(nxt(decide(self.d, *h)), ("乙", "r1"))  # 第一个评审站也要重审
        h.append(entry("乙", "r1", {"artifacts": {"a": "1b"}}))  # 没写判定，不能沿用旧的通过
        out = decide(self.d, *h)
        self.assertEqual(nxt(out), ("乙", "r1"))
        self.assertIn("verdict", out["next"]["prompt"])

    def test_pending_pass_does_not_survive_a_rework_triggered_elsewhere(self):
        h = [DESIGNED, entry("乙", "r1", {"verdict": "pass"})]  # r1 只记下判定，产物没交
        h.append(entry("乙", "r1", {"verdict": "fail", "report": "又发现问题"}))
        h.append(entry("甲", "design", {"artifacts": {"design": "d2"}}))
        h.append(entry("乙", "r1", {"artifacts": {"a": "x"}}))
        self.assertEqual(nxt(decide(self.d, *h)), ("乙", "r1"))
        self.assertIn("verdict", decide(self.d, *h)["next"]["prompt"])


class ReviewerSkipsReJudgement(unittest.TestCase):
    """#159 原始形状：clarify → r1 → design → r2；r2 退回 clarify 后，r1 只回 note、不给判定，不能被放行。"""

    def test_r1_must_pass_again_after_r2_sends_work_back(self):
        d = definition.parse({"nodes": [
            {"id": "clarify", "kind": "agent", "station": "implement", "role": "甲", "produces": ["c"]},
            {"id": "r1", "kind": "agent", "station": "review", "role": "乙", "needs": ["clarify"],
             "produces": ["a"], "reject_to": "clarify", "max_reworks": 2},
            {"id": "design", "kind": "agent", "role": "丙", "needs": ["r1"], "produces": ["d"]},
            {"id": "r2", "kind": "agent", "station": "review", "role": "乙", "needs": ["design"],
             "produces": ["b"], "reject_to": "clarify", "max_reworks": 2}]})
        h = [entry("甲", "clarify", {"artifacts": {"c": "1"}}),
             entry("乙", "r1", {"verdict": "pass", "artifacts": {"a": "1"}}),
             entry("丙", "design", {"artifacts": {"d": "1"}}),
             entry("乙", "r2", {"verdict": "fail", "report": "退回"}),
             entry("甲", "clarify", {"artifacts": {"c": "2"}})]
        self.assertEqual(nxt(decide(d, *h)), ("乙", "r1"))
        h.append(entry("乙", "r1", {"note": "看过了"}))
        out = decide(d, *h)
        self.assertEqual(nxt(out), ("乙", "r1"))  # 不推进到 design
        self.assertIn("verdict", out["next"]["prompt"])
        h.append(entry("乙", "r1", {"verdict": "pass", "artifacts": {"a": "2"}}))
        self.assertEqual(nxt(decide(d, *h)), ("丙", "design"))


class Wrapup(unittest.TestCase):
    def test_the_declared_wrapup_role_runs_after_the_last_node(self):
        d = line(wrapup={"node": "review", "role": "收尾员"})
        out = decide(d, DESIGNED, PASSED, DELIVERED)
        self.assertEqual(nxt(out), ("收尾员", "wrapup:ok"))
        self.assertFalse(out["next"]["continue"])  # 独立角色，新会话

    def test_wrapup_role_defaults_to_the_node_role(self):
        d = line(wrapup={"node": "review"})
        self.assertEqual(nxt(decide(d, DESIGNED, PASSED, DELIVERED)), ("乙", "wrapup:ok"))

    def test_without_a_wrapup_the_line_ends_as_before(self):
        self.assertTrue(decide(line(), DESIGNED, PASSED, DELIVERED)["done"]["ok"])

    def test_an_independent_wrapup_cannot_be_skipped_by_done(self):
        d = line(wrapup={"node": "review", "role": "收尾员"})
        out = decide(d, DESIGNED, entry("乙", "review", {"verdict": "pass", "artifacts": {"review": "ok"}}),
                     entry("丙", "deliver", {"done": "我做完了"}))
        self.assertEqual(nxt(out), ("收尾员", "wrapup:ok"))  # 声明收尾的站已通过
        out = decide(d, entry("甲", "design", {"give_up": "放弃"}))
        self.assertEqual(nxt(out), ("收尾员", "wrapup:fail"))
        self.assertIn(kickoff.LINE_NOT_ADOPTED, out["next"]["prompt"])

    def test_wrapup_is_a_pass_only_if_the_declared_node_passed(self):
        for node in ("design", "review", "deliver"):  # 非最后节点的 done 只算本节点做完（#91-1）：不跳过后面的节点，也不跳过收尾
            d = line(wrapup={"node": node, "role": "W"})
            out = decide(d, entry("甲", "design", {"done": "x"}))
            self.assertEqual(nxt(out), ("乙", "review"), node)
        d = line(wrapup={"node": "review", "role": "W"})  # 评审没过就报 done：不算通过
        out = decide(d, DESIGNED, entry("乙", "review", {"verdict": "fail", "report": "r"}),
                     entry("甲", "design", {"done": "x"}))
        self.assertEqual(nxt(out), ("乙", "review"))
        # 评审站已通过、交付站没做完就报 done：按评审站算，是通过
        d = line(wrapup={"node": "review", "role": "W"})
        out = decide(d, DESIGNED, PASSED, entry("丙", "deliver", {"done": "x"}))
        self.assertEqual(nxt(out), ("W", "wrapup:ok"))

    def test_failing_for_good_also_wraps_up(self):
        d = line(wrapup={"node": "review", "role": "收尾员"})
        h = [DESIGNED, entry("乙", "review", {"verdict": "fail", "report": "一"}),
             entry("甲", "design", {"artifacts": {"design": "d2"}}),
             entry("乙", "review", {"verdict": "fail", "report": "二"})]
        self.assertEqual(nxt(decide(d, *h)), ("收尾员", "wrapup:fail"))

    def test_the_final_summary_after_wrapup_keeps_the_ordered_failure_text(self):
        d = line(wrapup={"node": "review", "role": "收尾员"})
        h = [DESIGNED, entry("乙", "review", {"verdict": "fail", "report": "一"}),
             entry("甲", "design", {"artifacts": {"design": "d2"}}),
             entry("乙", "review", {"verdict": "fail", "report": "二"})]
        for tail in ([entry("收尾员", "wrapup:fail", {"done": True})],
                     [entry("收尾员", "wrapup:fail", {"skill": "retro"}),
                      entry("收尾员", "skill:retro", {"done": True})]):
            out = decide(d, *h, *tail)
            self.assertEqual(out["done"], {
                "ok": False,
                "summary": 'The Line did not pass: station "review" did not pass the work, and it had gone '
                           "back as often as it may (1): 二"})

    def test_the_final_summary_after_wrapup_keeps_the_success_text_and_the_deliverable(self):
        d = definition.parse({"name": "with-deliverable", "deliverable": "deliver", "nodes": [
            {"id": "design", "kind": "agent", "role": "甲", "produces": ["design"]},
            {"id": "review", "kind": "agent", "station": "review", "role": "乙", "needs": ["design"],
             "produces": ["review"], "reject_to": "design", "max_reworks": 1},
            {"id": "deliver", "kind": "agent", "role": "丙", "needs": ["review"], "produces": ["delivery"]}],
            "wrapup": {"node": "review", "role": "收尾员"}})
        out = decide(d, DESIGNED, PASSED, DELIVERED, entry("收尾员", "wrapup:ok", {"done": True}))
        self.assertEqual(out["done"], {"ok": True,
                                      "summary": "Each station of the Line is done.\n\nDeliverable\ndelivery:\nx"})

    def test_the_final_summary_after_wrapup_keeps_the_give_up_text(self):
        d = line(wrapup={"node": "review", "role": "收尾员"})
        out = decide(d, entry("甲", "design", {"give_up": "放弃"}), entry("收尾员", "wrapup:fail", {"done": True}))
        self.assertEqual(out["done"], {"ok": False, "summary": "The builder gave up: 放弃"})

    def test_wrapup_requests_are_limited_to_the_declared_ones(self):
        d = line(wrapup={"node": "review", "role": "收尾员", "requests": ["file_issue"]})
        h = [DESIGNED, PASSED, DELIVERED, entry("收尾员", "wrapup:ok")]
        h[-1]["result"] = {"file_issue": {"title": "t", "body": "b"}}
        self.assertEqual(decide(d, *h)["kernel"]["op"], "file_issue")
        h[-1]["result"] = {"skill": "retro"}  # 没声明 skill：不办，收尾结束
        self.assertTrue(decide(d, *h)["done"]["ok"])
        h[-1]["result"] = {"suggest_label": {"issue": 1, "label": "x"}}
        self.assertTrue(decide(d, *h)["done"]["ok"])

    def test_wrapup_role_may_request_a_skill_even_if_not_its_own(self):
        d = line(wrapup={"node": "review", "role": "收尾员"})
        h = [DESIGNED, PASSED, DELIVERED, entry("收尾员", "wrapup:ok", {"skill": "retro", "args": "x"})]
        self.assertEqual(nxt(decide(d, *h)), ("收尾员", "skill:retro"))

    def test_kernel_answers_in_wrapup_go_back_to_the_wrapup_role(self):
        d = line(wrapup={"node": "review", "role": "收尾员"})
        h = [DESIGNED, PASSED, DELIVERED, entry("收尾员", "wrapup:ok", {"file_issue": {"title": "t", "body": "b"}}),
             kern("file_issue", "wrapup-op")]
        self.assertEqual(nxt(decide(d, *h)), ("收尾员", "work"))
        h.append(entry("收尾员", "work", {"done": True}))
        self.assertTrue(decide(d, *h)["done"]["ok"])

    def test_wrapup_is_validated_on_read(self):
        for bad in ({"node": "nope"}, {"node": "review", "requests": ["delete"]}, {"node": "review", "x": 1}, "x"):
            with self.assertRaises(definition.DefinitionError):
                line(wrapup=bad)

    def test_default_line_declares_its_wrapup(self):
        w = workflow.DEFAULT_DEFINITION.wrapup
        self.assertEqual((w.node, w.role, w.requests), ("review", "reviewer", definition.WRAPUP_REQUESTS))


def pr_line(**extra):
    return definition.parse({"nodes": [
        {"id": "design", "kind": "agent", "role": "甲", "produces": ["design"]},
        {"id": "review", "kind": "agent", "station": "review", "role": "reviewer", "needs": ["design"],
         "produces": ["review"], "reject_to": "design", "max_reworks": 1},
        {"id": "pr", "kind": "gate", "role": "甲", "needs": ["review"], "op": "open_pr",
         "params": {"title": "design.design", "body": ["design.design", "review.review"]}}], **extra})


class ParameterisedGate(unittest.TestCase):
    def test_params_come_from_one_or_more_upstream_outputs(self):
        h = [DESIGNED, entry("reviewer", "review", {"verdict": "pass", "artifacts": {"review": "ok"}})]
        out = decide(pr_line(), *h)
        self.assertEqual(out["kernel"], {"op": "open_pr", "step": "pr", "title": "d", "body": "d\n\nok"})

    def test_judgement_first_then_params_on_request_is_not_a_failure(self):
        h = [DESIGNED, entry("reviewer", "review", {"verdict": "pass"})]
        out = decide(pr_line(), *h)
        self.assertEqual(nxt(out), ("reviewer", "review"))  # 按提示补参，不是失败也不是退回
        self.assertIn("review", out["next"]["prompt"])
        h.append(entry("reviewer", "review", {"artifacts": {"review": "ok"}}))
        self.assertEqual(decide(pr_line(), *h)["kernel"]["op"], "open_pr")

    def test_same_role_judges_then_continues_at_a_station_then_the_gate(self):
        d = definition.parse({"nodes": [
            {"id": "design", "kind": "agent", "role": "甲", "produces": ["design"]},
            {"id": "review", "kind": "agent", "station": "review", "role": "reviewer", "needs": ["design"],
             "produces": ["review"], "reject_to": "design", "max_reworks": 1},
            {"id": "deliver", "kind": "agent", "role": "reviewer", "needs": ["review"], "produces": ["delivery"]},
            {"id": "pr", "kind": "gate", "role": "reviewer", "needs": ["deliver"], "op": "open_pr",
             "params": {"title": "design.design", "body": ["review.review", "deliver.delivery"]}}]})
        h = [DESIGNED, entry("reviewer", "review", {"verdict": "pass"}),
             entry("reviewer", "review", {"artifacts": {"review": "ok"}})]
        self.assertEqual(nxt(decide(d, *h)), ("reviewer", "deliver"))
        h.append(entry("reviewer", "deliver", {"artifacts": {"delivery": "x"}}))
        out = decide(d, *h)
        self.assertEqual((out["kernel"]["title"], out["kernel"]["body"]), ("d", "ok\n\nx"))

    def test_a_refused_gate_does_not_undo_the_passed_work(self):
        h = [DESIGNED, entry("reviewer", "review", {"verdict": "pass", "artifacts": {"review": "ok"}}),
             kern("open_pr", "pr", ok=False, output="标题太长")]
        out = decide(pr_line(), *h)
        self.assertEqual(nxt(out), ("甲", "pr"))  # 交回闸门的请求方，不是重做方案或重审
        self.assertIn("标题太长", out["next"]["prompt"])
        h.append(entry("甲", "pr", {"handoff": "review"}))
        retry = decide(pr_line(), *h)
        self.assertEqual((retry["kernel"]["op"], retry["kernel"]["title"]), ("open_pr", "d"))

    def test_skill_request_between_refusal_and_retry_still_retries(self):
        h = [DESIGNED, entry("reviewer", "review", {"verdict": "pass", "artifacts": {"review": "ok"}}),
             kern("open_pr", "pr", ok=False, output="标题太长"),
             entry("甲", "pr", {"skill": "tdd", "args": "x"})]
        self.assertEqual(nxt(decide(pr_line(), *h)), ("甲", "skill:tdd"))
        h.append(entry("甲", "skill:tdd", {"handoff": "review"}))
        out = decide(pr_line(), *h)
        self.assertEqual((out["kernel"]["op"], out["kernel"]["title"]), ("open_pr", "d"))

    def test_give_up_after_a_refusal_is_not_a_retry(self):
        h = [DESIGNED, entry("reviewer", "review", {"verdict": "pass", "artifacts": {"review": "ok"}}),
             kern("open_pr", "pr", ok=False), entry("甲", "pr", {"give_up": "算了"})]
        self.assertFalse(decide(pr_line(), *h)["done"]["ok"])

    def test_a_gate_that_keeps_failing_ends_not_passed(self):
        h = [DESIGNED, entry("reviewer", "review", {"verdict": "pass", "artifacts": {"review": "ok"}})]
        for _ in range(workflow.MAX_RETURNS + 1):
            h += [kern("open_pr", "pr", ok=False, output="不行")]
            if len(h) < 2 + workflow.MAX_RETURNS + 1:
                h.append(entry("甲", "pr", {"handoff": "review"}))
        self.assertFalse(decide(pr_line(), *h)["done"]["ok"])

    def refused(self):
        return [DESIGNED, entry("reviewer", "review", {"verdict": "pass", "artifacts": {"review": "ok"}}),
                kern("open_pr", "pr", ok=False, output="标题太长")]

    def test_done_after_a_refused_gate_is_not_a_pass(self):  # #183-1
        d = pr_line(wrapup={"node": "review", "role": "W"})
        out = decide(d, *self.refused(), entry("甲", "pr", {"done": "x"}))
        self.assertEqual(nxt(out), ("W", "wrapup:fail"))

    def test_own_open_pr_request_is_not_the_gates_answer(self):  # #183-2
        h = self.refused() + [entry("甲", "pr", {"open_pr": {"title": "t", "body": "b"}}),
                              kern("open_pr", "open-pr")]
        w = workflow._walk(pr_line(), h, None)
        self.assertNotIn("pr", w[0])
        self.assertIsNotNone(w[3]["gate_failed"])
        out = decide(pr_line(), *h)  # 不会提示“内核没有办成闸门”，答复照常交回请求方
        self.assertNotIn("The Kernel refused gate", out["next"]["prompt"])

    def test_gate_state_is_cleared_when_the_gate_succeeds(self):  # #183-2/3
        h = self.refused() + [entry("甲", "pr", {"handoff": "review"}), kern("open_pr", "pr")]
        st = workflow._walk(pr_line(), h, None)[3]
        self.assertEqual((st["gate_failed"], st["gate_fails"]), (None, 0))

    def test_earlier_failures_do_not_count_after_a_success(self):  # #183-3
        h = self.refused()
        for _ in range(workflow.MAX_RETURNS):
            h += [entry("甲", "pr", {"handoff": "review"}), kern("open_pr", "pr", ok=False)]
        h += [entry("甲", "pr", {"handoff": "review"}), kern("open_pr", "pr")]
        self.assertEqual(workflow._walk(pr_line(), h, None)[3]["gate_fails"], 0)

    def test_wrapup_skill_requests_follow_the_allowed_names(self):  # #183-4
        d = line(wrapup={"node": "review", "role": "收尾员"})
        base = [DESIGNED, PASSED, DELIVERED]
        out = decide(d, *base, entry("收尾员", "wrapup:ok", {"skill": "ghost"}))  # 不存在的技能
        self.assertEqual(nxt(out), ("收尾员", "work"))
        self.assertIn("SIA did not start the skill", out["next"]["prompt"])
        for k in ("tdd", "pr", "implement"):  # 默认名单只含把关方技能：动手方技能在收尾里被拒
            out = decide(d, *base, entry("收尾员", "wrapup:ok", {"skill": k}))
            self.assertEqual(nxt(out), ("收尾员", "work"), k)
            self.assertIn("SIA did not start the skill", out["next"]["prompt"], k)
        self.assertEqual(nxt(decide(d, *base, entry("收尾员", "wrapup:ok", {"skill": "retro"}))), ("收尾员", "skill:retro"))
        d = line(wrapup={"node": "review", "role": "收尾员", "skills": []})
        out = decide(d, *base, entry("收尾员", "wrapup:ok", {"skill": "tdd"}))
        self.assertEqual(nxt(out), ("收尾员", "work"))
        self.assertIn("SIA did not start the skill", out["next"]["prompt"])
        d = line(wrapup={"node": "review", "role": "收尾员", "skills": ["tdd"]})
        out = decide(d, *base, entry("收尾员", "wrapup:ok", {"skill": "tdd"}))
        self.assertEqual(nxt(out), ("收尾员", "skill:tdd"))
        out = decide(d, *base, entry("收尾员", "wrapup:ok", {"skill": "retro"}))
        self.assertEqual(nxt(out), ("收尾员", "work"))
        self.assertIn("SIA did not start the skill", out["next"]["prompt"])
        with self.assertRaises(definition.DefinitionError):
            line(wrapup={"node": "review", "skills": "tdd"})

    def test_idle_exit_does_not_skip_a_declared_wrapup(self):  # #183-5
        d = definition.parse({"nodes": [{"id": "design", "kind": "agent", "role": "甲", "produces": ["design"]}],
                              "wrapup": {"node": "design", "role": "W"}})
        out = decide(d, entry("甲", "design"), entry("甲", "work"))
        self.assertEqual(nxt(out), ("W", "wrapup:fail"))

    def test_done_summary_is_unchanged_without_a_wrapup(self):  # #183-6
        one = definition.parse({"nodes": [{"id": "design", "kind": "agent", "role": "甲", "produces": ["design"]}]})
        out = decide(one, entry("甲", "design", {"done": "做完了"}))
        self.assertEqual(out["done"], {"ok": True, "summary": "做完了"})

    def test_gate_params_are_validated_on_read(self):
        base = {"id": "pr", "kind": "gate", "role": "甲", "needs": ["design"], "op": "open_pr"}
        design = {"id": "design", "kind": "agent", "role": "甲", "produces": ["design"]}
        ok = {"title": "design.design", "body": "design.design"}
        definition.parse({"nodes": [design, {**base, "params": ok}]})
        for bad in ({"title": "design.design"}, {**ok, "extra": "design.design"}, {**ok, "body": "design.nope"},
                    {**ok, "body": "ghost.x"}, {**ok, "body": []}, {**ok, "body": "design"}):
            with self.assertRaises(definition.DefinitionError, msg=str(bad)):
                definition.parse({"nodes": [design, {**base, "params": bad}]})
        down = {"id": "later", "kind": "agent", "role": "甲", "needs": ["pr"], "produces": ["z"]}
        with self.assertRaises(definition.DefinitionError):  # 来源必须在闸门上游
            definition.parse({"nodes": [design, {**base, "params": {**ok, "body": "later.z"}}, down]})


class FollowUps192(unittest.TestCase):  # #192
    def test_rejected_skill_not_in_allow_list_says_so(self):
        d = line(wrapup={"node": "review", "role": "乙", "skills": ["code-review"]})
        out = decide(d, DESIGNED, PASSED, DELIVERED, entry("乙", "wrapup:ok", {"skill": "retro"}))
        self.assertEqual(nxt(out), ("乙", "work"))
        p = out["next"]["prompt"]
        self.assertIn("SIA did not start the skill \"retro\". The skills you may start: code-review.", p)
        self.assertNotIn("归", p)

    def test_wrapup_skills_must_exist(self):
        with self.assertRaises(definition.DefinitionError) as c:
            line(wrapup={"node": "review", "skills": ["no-such-skill"]})
        self.assertIn("no-such-skill", str(c.exception))
        line(wrapup={"node": "review", "skills": ["retro"]})

    def test_done_after_refused_gate_without_params_is_not_a_pass(self):
        d = definition.parse({"nodes": [
            {"id": "design", "kind": "agent", "role": "甲", "produces": ["design"]},
            {"id": "rc", "kind": "gate", "role": "甲", "needs": ["design"], "op": "review_copy"}]})
        h = [DESIGNED, kern("review_copy", "rc", ok=False, output="拒绝")]
        st = workflow._walk(d, h, None)[3]
        self.assertIsNone(st["gate_failed"])
        self.assertIsNotNone(st["gate_refused"])
        out = decide(d, *h, entry("甲", "design", {"done": "x"}))
        self.assertFalse(out["done"]["ok"])


if __name__ == "__main__":
    unittest.main()
