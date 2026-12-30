"""Checks for the decide golden table (#63 / #80): the table matches the generator, and the generator covers every request key that the builder's instructions and kickoff.wrapup name.
A changed table means changed behavior: regenerate it (python3 -m sia.tests.gen_decide_golden) and explain the route change in the commit.
"""

import itertools
import json
import re
import unittest
from unittest.mock import patch

from sia import kickoff, workflow
from sia.tests import gen_decide_golden as gen

# A key is the first key of an object written in the prompt; field names of nested objects do not count.
OBJECT_KEY_RE = re.compile(r'\{\s*"(\w+)"')


def keys_of(text):
    keys, depth, i = set(), 0, 0
    while i < len(text):
        if text[i] == "{":
            if depth == 0:
                m = OBJECT_KEY_RE.match(text, i)
                if m:
                    keys.add(m.group(1))
            depth += 1
        elif text[i] == "}":
            depth = max(0, depth - 1)
        i += 1
    return keys


class RequestKeyCoverage(unittest.TestCase):
    def test_parser_finds_the_known_keys(self):
        self.assertEqual(keys_of(kickoff.builder(None)), {"handoff", "amend", "done", "give_up"})
        self.assertEqual(keys_of(kickoff.wrapup("pass", True)), {"skill", "file_issue", "suggest_label", "done"})

    def test_requests_cover_the_builder_instructions(self):
        self.assertLessEqual(keys_of(kickoff.builder(None)), set(gen.REQUESTS))

    def test_reviewer_requests_match_wrapup(self):
        self.assertEqual(set(gen.REVIEWER_REQUESTS), keys_of(kickoff.wrapup("pass", True)))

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
        with patch.object(kickoff, "BUILDER_TAIL", kickoff.BUILDER_TAIL + "\nOne more builder line."):
            self.assertIn("One more builder line.", gen.decide(start_history, start_item)["next"]["prompt"])
            self.assertEqual(gen.build(), self.routes)
            with patch.object(kickoff, "WRAPUP", kickoff.WRAPUP + "\nOne more wrap-up line."):
                self.assertIn("One more wrap-up line.", gen.decide(wrap_history, wrap_item)["next"]["prompt"])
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
        # skill first; then pending followups; then file_issue and suggest_label; wrap up only when none apply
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
        # a fix round writes handoff directly, with no idle turn in between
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
        """#106: review_copy refused more than MAX_RETURNS times in a row ends as a fail, and before that each refusal goes back to the implementer."""
        for n in range(1, workflow.MAX_RETURNS + 1):
            r = self.routes[f"kernel/handoff/ok=False/x{n}"]
            self.assertEqual((r["kind"], r["role"]), ("next", workflow.IMPLEMENTER), n)
        r = self.routes[f"kernel/handoff/ok=False/x{workflow.MAX_RETURNS + 1}"]
        self.assertEqual(r["kind"], "done")
        self.assertFalse(r.get("ok", False))

    def test_refused_count_resets_after_a_gate_succeeds(self):
        """#467: r,r,ok,failed review,r does not accumulate to the cap and goes to the implementer at work/fix."""
        r = self.routes["kernel/handoff/refused_count_resets_after_ok"]
        self.assertEqual((r["kind"], r["role"]), ("next", workflow.IMPLEMENTER))

    def test_refused_count_restarts_after_a_returned_round_and_caps(self):
        """#467: ...,failed review,r,r,r hits the cap and ends done with ok:false."""
        r = self.routes["kernel/handoff/refused_x3_after_fail_caps"]
        self.assertEqual(r["kind"], "done")
        self.assertFalse(r.get("ok", False))

    def test_done_after_refused_review_copy_is_not_a_pass(self):
        r = self.routes["impl/review_copy_refused/done"]
        self.assertEqual(r["kind"], "done")
        self.assertFalse(r.get("ok", False))


def _latest_review(h):
    """The latest review record: the record with step==review (same as workflow._implementer), or None if there is none.
    A reviewer record that gives a verdict after a skill request (step skill:/work) also counts."""
    recs = [e for e in h if e.get("step") == "review"
            or (e.get("role") == gen.REV and not e.get("kernel") and not str(e.get("step", "")).startswith("wrapup")
                and "verdict" in (e.get("result") or {}))]
    return recs[-1] if recs else None


class ReviewInvariants(unittest.TestCase):
    """Assert only through decide (#107): the review loop has a cap, and a review that did not pass is never taken as a pass by done."""

    def drive(self, writes):
        """The reviewer answers by cycling through writes, and the implementer hands off for review each fix (or work after a pass); it is finite only when wrapup:fail is reached.
        Returns the number of decide calls; wrapup:ok at any point fails immediately.
        The bound follows from MAX_RETURNS: each review round takes at most 3 decide calls (to the reviewer, to the implementer, review_copy),
        and each cycle of writes has at least one fail, so MAX_RETURNS+1 fails are needed to end, with the last decide giving wrapup:fail.
        A cycle of nothing but turns without a verdict ends sooner, at the cap on asking for it."""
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
                if "fail" in writes:  # only a fail uses up a return; a review that is asked for its verdict and passes uses up none
                    self.drive(writes)

    def test_return_limit_is_exact(self):
        exact = 3 * (workflow.MAX_RETURNS + 1) + 1
        self.assertEqual(self.drive(("fail",)), exact)
        # alternating pass,fail: only every two rounds count as one return, with no fewer or more
        self.assertEqual(self.drive(("pass", "fail")), 2 * exact - 1)
        # a turn without a verdict before each fail: one more decide call in each review, and no return used up
        for w in gen.NO_VERDICT_WRITES:
            self.assertEqual(self.drive((w, "fail")), exact + workflow.MAX_RETURNS + 1, w)

    def test_turns_without_a_verdict_hit_their_own_cap_not_the_return_limit(self):
        for w in gen.NO_VERDICT_WRITES:
            # the first 3 decide calls are the opening, and after that each turn without a verdict takes one
            self.assertEqual(self.drive((w,)), 3 + workflow.MAX_IDLE_TURNS + 1, w)

    def test_review_skill_only_loops_hit_the_streak_cap_not_the_return_limit(self):
        for w in gen.REVIEW_SKILL_WRITES:
            # skill-only turns do not count as returns: the first 3 decide calls are the opening, and after that only consecutive requests are counted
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
                continue  # skip only when the verdict is pass (or there was no review at all); a review without a verdict is still checked
            n += 1
            checked.add(cid)
            self.assertEqual(gen.decide(h, item).get("next", {}).get("step"), "wrapup:fail", cid)
        self.assertGreater(n, 60)
        for w in ("empty", "report_only", "bad_skill"):
            self.assertIn(f"review/first/{w}/impl=done", checked)
        # done after a skill request still looks at the step==review record: pass then a skill request is not a fail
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
