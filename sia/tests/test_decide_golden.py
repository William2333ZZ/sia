"""decide 特征表的检查（#63 / #80）：表和生成器同步，且生成器覆盖 PROTOCOL / WRAPUP 里的全部请求键。
表变了说明行为变了：重新生成（python3 -m sia.tests.gen_decide_golden）并在提交里解释路由变化。
"""

import itertools
import json
import re
import unittest
from unittest.mock import patch

from sia import domain, kickoff, workflow
from sia.tests import gen_decide_golden as gen

# 请求键出现在行首的“- {”、或“、{”“或 {”“写 {”“：{”之后；[{"key" 之类的字段名不算。
KEY_RE = re.compile(r'(?:^- |^|、|或 |写 |：)\{+"(\w+)"', re.M)


def keys_of(text):
    return set(KEY_RE.findall(text))


class RequestKeyCoverage(unittest.TestCase):
    def test_parser_finds_the_known_keys(self):
        self.assertEqual(keys_of(workflow.PROTOCOL), {"skill", "handoff", "submit_spec", "submit_tickets",
                                                      "amend", "open_pr", "done", "give_up"})
        self.assertEqual(keys_of(workflow.WRAPUP), {"skill", "file_issue", "suggest_label", "done"})

    def test_requests_match_protocol(self):
        self.assertEqual(set(gen.REQUESTS), keys_of(workflow.PROTOCOL))

    def test_reviewer_requests_match_wrapup(self):
        self.assertEqual(set(gen.REVIEWER_REQUESTS), keys_of(workflow.WRAPUP))

    def test_each_request_uses_its_own_key(self):
        for table in (gen.REQUESTS, gen.REVIEWER_REQUESTS):
            for key, res in table.items():
                self.assertIn(key, res)

    def test_kernel_ops_are_requests(self):
        self.assertLessEqual(set(gen.KERNEL_OPS), set(gen.REQUESTS))


class GoldenTable(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.routes = gen.build()

    def test_routes_are_up_to_date(self):
        try:
            saved = json.loads(gen.ROUTES_FILE.read_text(encoding="utf-8"))
        except (FileNotFoundError, ValueError) as exc:
            self.fail(f"无法读取路由表（{exc}）。运行 {gen.REGENERATE}")
        self.assertEqual(self.routes, saved,
                         f"确认路由变化符合预期后，运行 {gen.REGENERATE}")

    def test_independent_prompt_edits_keep_the_committed_routes_current(self):
        start_history, start_item = gen.cases()["start/item"]
        wrap_history, wrap_item = gen.cases()["wrapup/ok/enter"]
        # #828：普通单的说明在 sia/kickoff.py；长说明（kernel-line 的单）仍由领域说明和 WRAPUP 拼出
        with patch.object(kickoff, "BUILDER_TAIL", kickoff.BUILDER_TAIL + "\nOne more builder line."):
            self.assertIn("One more builder line.", gen.decide(start_history, start_item)["next"]["prompt"])
            self.assertEqual(gen.build(), self.routes)
            with patch.object(kickoff, "WRAPUP", kickoff.WRAPUP + "\nOne more wrap-up line."):
                self.assertIn("One more wrap-up line.", gen.decide(wrap_history, wrap_item)["next"]["prompt"])
                self.assertEqual(gen.build(), self.routes)
        kernel_line = {**start_item, "labels": ["kernel-line"]}
        brief = domain.brief
        with patch.object(domain, "brief", lambda request: brief(request) + "\n领域说明补充。"):
            self.assertIn("领域说明补充。", gen.decide(start_history, kernel_line)["next"]["prompt"])
            with patch.object(workflow, "WRAPUP", workflow.WRAPUP + "\n收尾说明补充。"):
                self.assertIn("收尾说明补充。", gen.decide(wrap_history, kernel_line)["next"]["prompt"])
            self.assertEqual(gen.build(), self.routes)

    def test_routes_do_not_contain_prompts(self):
        self.assertNotIn("prompt", json.dumps(self.routes))

    def test_wrapup_covers_all_pairs_with_and_without_followups(self):
        for w in ("ok", "ok+fu", "gave_up", "limit"):
            for a in gen.REVIEWER_REQUESTS:
                self.assertIn(f"wrapup/{w}/{a}", self.routes)
            names = list(gen.REVIEWER_REQUESTS)
            for i, a in enumerate(names):
                for b in names[i + 1:]:
                    self.assertIn(f"wrapup/{w}/{a}+{b}", self.routes)

    def test_wrapup_order_is_locked(self):
        r = self.routes
        # skill 最先；其次待提 followups；然后 file_issue、suggest_label；都没有才收尾
        self.assertEqual(r["wrapup/ok+fu/file_issue"]["step"], "wrapup-followup")
        self.assertEqual(r["wrapup/ok+fu/suggest_label"]["step"], "wrapup-followup")
        self.assertEqual(r["wrapup/ok+fu/done"]["step"], "wrapup-followup")
        self.assertEqual(r["wrapup/ok+fu/skill+file_issue"]["step"], "skill:retro")
        self.assertEqual(r["wrapup/ok/file_issue+suggest_label"]["step"], "wrapup-op")
        self.assertEqual(r["wrapup/ok/file_issue+suggest_label"]["op"], "file_issue")
        self.assertEqual(r["wrapup/ok/done"]["kind"], "done")
        self.assertEqual(r["wrapup/gave_up/file_issue"]["step"], "wrapup-op")

    def test_histories_use_the_real_review_loop(self):
        steps = [e["step"] for e in gen.failing_loop(2)]
        # fix 轮直接写 handoff，中间没有空轮
        self.assertEqual(steps, ["work", "review-copy", "review", "fix", "review-copy", "review"])
        self.assertNotIn({}, [e["result"] for e in gen.failing_loop(2) if e.get("role") == gen.IMPL])
        self.assertIn("review", [e["step"] for e in gen.review_round("pass")])

    def test_kernel_cases_follow_their_triggering_request(self):
        for sname in gen.impl_states():
            for key in gen.KERNEL_OPS:
                self.assertIn(f"kernel/{sname}/{key}/ok=False", self.routes)
        self.assertEqual(self.routes["kernel/reviewed/submit_spec/ok=False"]["role"], workflow.IMPLEMENTER)

    def test_review_loop_states_have_no_idle_turn(self):
        for s in ("reviewed", "review_failed", "at_limit"):
            self.assertEqual(self.routes[f"impl/{s}/noitem/handoff"]["op"], "review_copy", s)
            self.assertEqual(self.routes[f"impl/{s}/noitem/skill"]["kind"], "next", s)
        for s in ("reviewed", "review_failed"):
            self.assertEqual(self.routes[f"impl/{s}/noitem/empty"]["kind"], "next", s)
            self.assertEqual(self.routes[f"impl/{s}/idle2"]["kind"], "done", s)

    def test_followups_are_filed_only_once(self):
        for ok in (True, False):
            self.assertEqual(self.routes[f"wrapup/ok+fu/after_followup/ok={ok}/done"]["kind"], "done")
            self.assertEqual(self.routes[f"wrapup/ok+fu/after_followup/ok={ok}/file_issue"]["step"], "wrapup-op")

    def test_failed_review_copy_goes_back_to_the_implementer(self):
        for s in gen.impl_states():
            r = self.routes[f"kernel/{s}/handoff/ok=False"]
            self.assertEqual((r["kind"], r["role"]), ("next", workflow.IMPLEMENTER), s)
            r = self.routes[f"kernel/{s}/handoff/ok=False/retry"]
            self.assertEqual((r["kind"], r["op"]), ("kernel", "review_copy"), s)
            r = self.routes[f"kernel/{s}/handoff/ok=True"]
            self.assertEqual((r["role"], r["step"]), (workflow.REVIEWER, "review"), s)

    def test_repeated_review_copy_failures_are_capped(self):
        """#106：review_copy 连续被拒超过 MAX_RETURNS 次就按不通过收尾，之前每次都交回动手方。"""
        for n in range(1, workflow.MAX_RETURNS + 1):
            r = self.routes[f"kernel/handoff/ok=False/x{n}"]
            self.assertEqual((r["kind"], r["role"]), ("next", workflow.IMPLEMENTER), n)
        r = self.routes[f"kernel/handoff/ok=False/x{workflow.MAX_RETURNS + 1}"]
        self.assertEqual(r["kind"], "done")
        self.assertFalse(r.get("ok", False))

    def test_refused_count_resets_after_a_gate_succeeds(self):
        """#467：r,r,ok,审查不通过,r 不会累计成封顶，走到动手方 work/fix。"""
        r = self.routes["kernel/handoff/refused_count_resets_after_ok"]
        self.assertEqual((r["kind"], r["role"]), ("next", workflow.IMPLEMENTER))

    def test_refused_count_restarts_after_a_returned_round_and_caps(self):
        """#467：…,审查不通过,r,r,r 封顶，done ok:false。"""
        r = self.routes["kernel/handoff/refused_x3_after_fail_caps"]
        self.assertEqual(r["kind"], "done")
        self.assertFalse(r.get("ok", False))

    def test_done_after_refused_review_copy_is_not_a_pass(self):
        r = self.routes["impl/review_copy_refused/done"]
        self.assertEqual(r["kind"], "done")
        self.assertFalse(r.get("ok", False))


def _latest_review(h):
    """最近一次审查的记录：以 step==review 的记录为准（和 workflow._implementer 一致），没有则 None。
    请求技能之后（step 为 skill:/work）给出结论的把关方记录也算。"""
    recs = [e for e in h if e.get("step") == "review"
            or (e.get("role") == gen.REV and not e.get("kernel") and not str(e.get("step", "")).startswith("wrapup")
                and "verdict" in (e.get("result") or {}))]
    return recs[-1] if recs else None


class ReviewInvariants(unittest.TestCase):
    """只经过 decide 断言（#107）：审查循环有上限，且没通过的审查不会被 done 当成通过。"""

    def drive(self, writes):
        """把关方按 writes 循环回应，动手方每次 fix（或 pass 后的 work）再交审查；到达 wrapup:fail 才算有限。
        返回 decide 次数；中途出现 wrapup:ok 直接失败。
        上界由 MAX_RETURNS 推出：每轮审查最多 3 次 decide（给把关方、给动手方、review_copy），
        写法每循环一遍至少有一条不通过，要 MAX_RETURNS+1 条才收尾，最后一次 decide 给出 wrapup:fail。"""
        h, i, calls = [], 0, 0
        bound = 3 * (workflow.MAX_RETURNS + 1) * len(writes) + 1
        while calls < bound:
            out = gen.decide(h, gen.ITEM)
            calls += 1
            if "next" in out:
                nx = out["next"]
                self.assertNotEqual(nx["step"], "wrapup:ok", f"审查没通过却按通过收尾：写法={writes}")
                if nx["step"] == "wrapup:fail":
                    return calls
                if nx["role"] == gen.REV:
                    h.append(gen.call(gen.REV, gen.REVIEW_WRITES[writes[i % len(writes)]], step=nx["step"]))
                    i += 1
                else:
                    h.append(gen.call(gen.IMPL, {"handoff": "review"}, step=nx["step"]))
            elif "kernel" in out:
                self.assertEqual(out["kernel"]["op"], "review_copy", writes)
                h.append(gen.kernel("review_copy", out["kernel"]["step"]))
            else:
                self.fail(f"没到 wrapup:fail 就结束了：{out} 写法={writes}")
        self.fail(f"{bound} 次 decide 内没到 wrapup:fail：写法={writes}")

    def test_any_non_pass_writes_end_in_wrapup_fail(self):
        for k in (1, 2, 3):
            for writes in itertools.product(gen.NO_PASS_WRITES, repeat=k):
                self.drive(writes)

    def test_loops_containing_pass_end_in_wrapup_fail(self):
        for k in (2, 3):
            for writes in itertools.product(gen.LOOP_WRITES, repeat=k):
                if any(w != "pass" for w in writes):
                    self.drive(writes)

    def test_return_limit_is_exact(self):
        exact = 3 * (workflow.MAX_RETURNS + 1) + 1
        for w in gen.NO_PASS_WRITES:
            self.assertEqual(self.drive((w,)), exact, w)
        # pass,fail 交替：每两轮才算一次退回，同样不多不少
        self.assertEqual(self.drive(("pass", "fail")), 2 * exact - 1)

    def test_review_skill_only_loops_hit_the_streak_cap_not_the_return_limit(self):
        for w in gen.REVIEW_SKILL_WRITES:
            # 只请求技能的轮次不算退回：前面 3 次 decide 是开场，之后只数连续请求
            self.assertEqual(self.drive((w,)), 3 + workflow.MAX_SKILL_REQUESTS + 1, w)

    def test_done_after_non_pass_review_is_wrapup_fail(self):
        n = 0
        checked = set()
        for cid, (h, item) in gen.cases().items():
            if not h or h[-1].get("role") != gen.IMPL or set(h[-1].get("result") or {}) != {"done"}:
                continue
            if any(str(e.get("step", "")).startswith("wrapup") for e in h):
                continue
            last = _latest_review(h[:-1])
            if last is None or (last.get("result") or {}).get("verdict") == "pass":
                continue  # 只有结论==pass（或根本没审过）才跳过；没有 verdict 的审查照样要检查
            n += 1
            checked.add(cid)
            self.assertEqual(gen.decide(h, item).get("next", {}).get("step"), "wrapup:fail", cid)
        self.assertGreater(n, 60)
        for w in ("empty", "report_only", "bad_skill"):
            self.assertIn(f"review/first/{w}/impl=done", checked)
        # 技能请求之后的 done 看的仍是 step==review 那条记录：先 pass 后请求技能，不是 fail
        self.assertNotIn("review/first/pass/impl=done", checked)

    def test_review_matrix_is_present(self):
        r = gen.build()
        for s in ("first", "after1", "at_cap"):
            for w in gen.REVIEW_WRITES:
                self.assertIn(f"review/{s}/{w}", r)
                for f in gen.IMPL_FINAL:
                    self.assertIn(f"review/{s}/{w}/impl={f}", r)


if __name__ == "__main__":
    unittest.main()
