"""Workflow written as data (#162): the wrap-up is driven by the definition, gates take parameters, and #159's
review residue verdict. Focus: two features meeting: adding params after a verdict, the same role judging then
continuing at an ordinary station, an independent wrap-up role."""

import unittest

from sia import definition, kickoff, workflow
from sia.tests.test_line_package import run_line

GOOD_NOTE = ("## What changed\nDoes it.\n\n## What ran\n3 tests passed, 1 new.\n\n"
             "## How to try it\nRun true.\n\n## What was not done\nNone.\n")


def entry(role, step, result=None, ok=True, output=""):
    return {"role": role, "step": step, "ok": ok, "output": output, "result": result or {}}


def kern(op, step, ok=True, output="", data=None):
    return {"kernel": op, "step": step, "ok": ok, "output": output, "data": data or {}}


def nxt(out):
    n = out["next"]
    return n["role"], n["step"]


def line(**extra):
    """Design -> review (fail goes back to design, at most once) -> deliver."""
    return {"nodes": [
        {"id": "design", "kind": "agent", "role": "designer", "produces": ["design"]},
        {"id": "review", "kind": "agent", "station": "review", "role": "checker", "needs": ["design"],
         "produces": ["review"], "reject_to": "design", "max_reworks": 1},
        {"id": "deliver", "kind": "agent", "role": "writer", "needs": ["review"], "produces": ["delivery"]}], **extra}


DESIGNED = entry("implementer", "design", {"artifacts": {"design": "d"}})
PASSED = entry("reviewer", "review", {"verdict": "pass", "change_note": GOOD_NOTE, "artifacts": {"review": "ok"}})
DELIVERED = entry("implementer", "deliver", {"artifacts": {"delivery": "x"}})


class TwoReviewStations(unittest.TestCase):
    """Two review stations judge one plan: after a return, the other review station must not keep its old pass."""

    def setUp(self):
        self.d = {"nodes": [
            {"id": "design", "kind": "agent", "role": "designer", "produces": ["design"]},
            {"id": "r1", "kind": "agent", "station": "review", "role": "checker", "needs": ["design"],
             "produces": ["a"], "reject_to": "design", "max_reworks": 2},
            {"id": "r2", "kind": "agent", "station": "review", "role": "checker", "needs": ["design"],
             "produces": ["b"], "reject_to": "design", "max_reworks": 2}]}

    def test_second_review_failing_sends_both_reviews_through_again(self):
        h = [DESIGNED, entry("reviewer", "r1", {"verdict": "pass", "change_note": GOOD_NOTE, "artifacts": {"a": "1"}}),
             entry("reviewer", "r2", {"verdict": "fail", "report": "no"}),
             entry("implementer", "design", {"artifacts": {"design": "d2"}})]
        self.assertEqual(nxt(run_line(self.d, *h)), ("reviewer", "r1"))  # the first review station is judged again too
        h.append(entry("reviewer", "r1", {"artifacts": {"a": "1b"}}))  # no verdict, so the old pass does not stand
        out = run_line(self.d, *h)
        self.assertEqual(nxt(out), ("reviewer", "r1"))
        self.assertIn("verdict", out["next"]["prompt"])

    def test_pending_pass_does_not_survive_a_rework_triggered_elsewhere(self):
        h = [DESIGNED, entry("reviewer", "r1", {"verdict": "pass", "change_note": GOOD_NOTE})]  # r1 recorded a pass only, no artifacts
        h.append(entry("reviewer", "r1", {"verdict": "fail", "report": "found another problem"}))
        h.append(entry("implementer", "design", {"artifacts": {"design": "d2"}}))
        h.append(entry("reviewer", "r1", {"artifacts": {"a": "x"}}))
        self.assertEqual(nxt(run_line(self.d, *h)), ("reviewer", "r1"))
        self.assertIn("verdict", run_line(self.d, *h)["next"]["prompt"])


class ReviewerSkipsReJudgement(unittest.TestCase):
    """#159 original shape: clarify -> r1 -> design -> r2; after r2 sends work back to clarify, r1 gives only a note,
    no verdict, and must not be let through."""

    def test_r1_must_pass_again_after_r2_sends_work_back(self):
        d = {"nodes": [
            {"id": "clarify", "kind": "agent", "station": "implement", "role": "designer", "produces": ["c"]},
            {"id": "r1", "kind": "agent", "station": "review", "role": "checker", "needs": ["clarify"],
             "produces": ["a"], "reject_to": "clarify", "max_reworks": 2},
            {"id": "design", "kind": "agent", "role": "writer", "needs": ["r1"], "produces": ["d"]},
            {"id": "r2", "kind": "agent", "station": "review", "role": "checker", "needs": ["design"],
             "produces": ["b"], "reject_to": "clarify", "max_reworks": 2}]}
        h = [entry("implementer", "clarify", {"artifacts": {"c": "1"}}),
             entry("reviewer", "r1", {"verdict": "pass", "change_note": GOOD_NOTE, "artifacts": {"a": "1"}}),
             entry("implementer", "design", {"artifacts": {"d": "1"}}),
             entry("reviewer", "r2", {"verdict": "fail", "report": "return"}),
             entry("implementer", "clarify", {"artifacts": {"c": "2"}})]
        self.assertEqual(nxt(run_line(d, *h)), ("reviewer", "r1"))
        h.append(entry("reviewer", "r1", {"note": "looked"}))
        out = run_line(d, *h)
        self.assertEqual(nxt(out), ("reviewer", "r1"))  # does not advance to design
        self.assertIn("verdict", out["next"]["prompt"])
        h.append(entry("reviewer", "r1", {"verdict": "pass", "change_note": GOOD_NOTE, "artifacts": {"a": "2"}}))
        self.assertEqual(nxt(run_line(d, *h)), ("implementer", "design"))


class Wrapup(unittest.TestCase):
    def test_the_declared_wrapup_role_runs_after_the_last_node(self):
        d = line(wrapup={"node": "review", "role": "reviewer"})
        out = run_line(d, DESIGNED, PASSED, DELIVERED)
        self.assertEqual(nxt(out), ("reviewer", "wrapup-ok"))
        self.assertFalse(out["next"]["continue"])  # independent role, new session

    def test_wrapup_role_defaults_to_the_node_role(self):
        d = line(wrapup={"node": "review"})
        self.assertEqual(nxt(run_line(d, DESIGNED, PASSED, DELIVERED)), ("reviewer", "wrapup-ok"))

    def test_without_a_wrapup_the_line_ends_as_before(self):
        self.assertTrue(run_line(line(), DESIGNED, PASSED, DELIVERED)["done"]["ok"])

    def test_an_independent_wrapup_cannot_be_skipped_by_done(self):
        d = line(wrapup={"node": "review", "role": "reviewer"})
        out = run_line(d, DESIGNED, entry("reviewer", "review", {"verdict": "pass", "change_note": GOOD_NOTE,
                                                                 "artifacts": {"review": "ok"}}),
                       entry("implementer", "deliver", {"done": "done"}))
        self.assertEqual(nxt(out), ("reviewer", "wrapup-ok"))  # the declared wrap-up station passed
        out = run_line(d, entry("implementer", "design", {"give_up": "give up"}))
        self.assertEqual(nxt(out), ("reviewer", "wrapup-fail"))
        self.assertIn(kickoff.LINE_NOT_ADOPTED, out["next"]["prompt"])

    def test_wrapup_is_a_pass_only_if_the_declared_node_passed(self):
        for node in ("design", "review", "deliver"):  # done on a non-last node only finishes that node (#91-1): skips neither later nodes nor wrap-up
            d = line(wrapup={"node": node, "role": "reviewer"})
            out = run_line(d, entry("implementer", "design", {"done": "x"}))
            self.assertEqual(nxt(out), ("reviewer", "review"), node)
        d = line(wrapup={"node": "review", "role": "reviewer"})  # review failed and wrote done: not a pass
        out = run_line(d, DESIGNED, entry("reviewer", "review", {"verdict": "fail", "report": "r"}),
                       entry("implementer", "design", {"done": "x"}))
        self.assertEqual(nxt(out), ("reviewer", "review"))
        # review passed, deliver not finished and wrote done: counted by review, a pass
        d = line(wrapup={"node": "review", "role": "reviewer"})
        out = run_line(d, DESIGNED, PASSED, entry("implementer", "deliver", {"done": "x"}))
        self.assertEqual(nxt(out), ("reviewer", "wrapup-ok"))

    def test_failing_for_good_also_wraps_up(self):
        d = line(wrapup={"node": "review", "role": "reviewer"})
        h = [DESIGNED, entry("reviewer", "review", {"verdict": "fail", "report": "one"}),
             entry("implementer", "design", {"artifacts": {"design": "d2"}}),
             entry("reviewer", "review", {"verdict": "fail", "report": "two"})]
        self.assertEqual(nxt(run_line(d, *h)), ("reviewer", "wrapup-fail"))

    def test_the_final_summary_after_wrapup_keeps_the_ordered_failure_text(self):
        d = line(wrapup={"node": "review", "role": "reviewer"})
        h = [DESIGNED, entry("reviewer", "review", {"verdict": "fail", "report": "one"}),
             entry("implementer", "design", {"artifacts": {"design": "d2"}}),
             entry("reviewer", "review", {"verdict": "fail", "report": "two"})]
        for tail in ([entry("reviewer", "wrapup-fail", {"done": True})],
                     [entry("reviewer", "wrapup-fail", {"skill": "retro"}),
                      entry("reviewer", "skill-retro", {"done": True})]):
            out = run_line(d, *h, *tail)
            self.assertEqual(out["done"], {
                "ok": False,
                "summary": 'The Line did not pass: station "review" did not pass the work, and it had gone '
                           "back as often as it may (1): two"})

    def test_the_final_summary_after_wrapup_keeps_the_success_text_and_the_deliverable(self):
        d = {"deliverable": "deliver", "nodes": [
            {"id": "design", "kind": "agent", "role": "designer", "produces": ["design"]},
            {"id": "review", "kind": "agent", "station": "review", "role": "checker", "needs": ["design"],
             "produces": ["review"], "reject_to": "design", "max_reworks": 1},
            {"id": "deliver", "kind": "agent", "role": "writer", "needs": ["review"], "produces": ["delivery"]}],
            "wrapup": {"node": "review", "role": "reviewer"}}
        out = run_line(d, DESIGNED, PASSED, DELIVERED, entry("reviewer", "wrapup-ok", {"done": True}))
        self.assertEqual(out["done"], {"ok": True,
                                      "summary": "Each station of the Line is done.\n\nDeliverable\ndelivery:\nx"})

    def test_the_final_summary_after_wrapup_keeps_the_give_up_text(self):
        d = line(wrapup={"node": "review", "role": "reviewer"})
        out = run_line(d, entry("implementer", "design", {"give_up": "give up"}),
                       entry("reviewer", "wrapup-fail", {"done": True}))
        self.assertEqual(out["done"], {"ok": False, "summary": "The builder gave up: give up"})

    def test_a_wrapup_whose_program_breaks_off_ends_the_line_as_it_came(self):
        d = line(wrapup={"node": "review", "role": "reviewer"})
        out = run_line(d, DESIGNED, PASSED, DELIVERED, entry("reviewer", "wrapup-ok", {"skill": "retro"}, ok=False))
        self.assertEqual(out["done"], {"ok": True, "summary": "Each station of the Line is done."})
        out = run_line(d, entry("implementer", "design", {"give_up": "give up"}), entry("reviewer", "wrapup-fail", ok=False))
        self.assertEqual(out["done"], {"ok": False, "summary": "The builder gave up: give up"})

    def test_wrapup_requests_are_limited_to_the_declared_ones(self):
        d = line(wrapup={"node": "review", "role": "reviewer", "requests": ["file_issue"]})
        h = [DESIGNED, PASSED, DELIVERED, entry("reviewer", "wrapup-ok")]
        h[-1]["result"] = {"file_issue": {"title": "t", "body": "b"}}
        self.assertEqual(run_line(d, *h)["kernel"]["op"], "file_issue")
        h[-1]["result"] = {"skill": "retro"}  # skill not declared: not done, wrap-up ends
        self.assertTrue(run_line(d, *h)["done"]["ok"])
        h[-1]["result"] = {"suggest_label": {"issue": 1, "label": "x"}}
        self.assertTrue(run_line(d, *h)["done"]["ok"])

    def test_wrapup_role_may_request_a_skill_even_if_not_its_own(self):
        d = line(wrapup={"node": "review", "role": "reviewer"})
        h = [DESIGNED, PASSED, DELIVERED, entry("reviewer", "wrapup-ok", {"skill": "retro", "args": "x"})]
        self.assertEqual(nxt(run_line(d, *h)), ("reviewer", "skill-retro"))

    def test_kernel_answers_in_wrapup_go_back_to_the_wrapup_role(self):
        d = line(wrapup={"node": "review", "role": "reviewer"})
        h = [DESIGNED, PASSED, DELIVERED, entry("reviewer", "wrapup-ok", {"file_issue": {"title": "t", "body": "b"}}),
             kern("file_issue", "wrapup-op")]
        self.assertEqual(nxt(run_line(d, *h)), ("reviewer", "work"))
        h.append(entry("reviewer", "work", {"done": True}))
        self.assertTrue(run_line(d, *h)["done"]["ok"])

    def test_wrapup_is_validated_on_read(self):
        for bad in ({"node": "nope"}, {"node": "review", "requests": ["delete"]}, {"node": "review", "x": 1}, "x"):
            with self.assertRaises(definition.DefinitionError):
                definition.parse(line(wrapup=bad))

    def test_default_line_declares_its_wrapup(self):
        w = workflow.DEFAULT_DEFINITION.wrapup
        self.assertEqual((w.node, w.role, w.requests), ("review", "reviewer", definition.WRAPUP_REQUESTS))


def pr_line(**extra):
    return {"nodes": [
        {"id": "design", "kind": "agent", "role": "designer", "produces": ["design"]},
        {"id": "review", "kind": "agent", "station": "review", "role": "reviewer", "needs": ["design"],
         "produces": ["review"], "reject_to": "design", "max_reworks": 1},
        {"id": "pr", "kind": "gate", "role": "designer", "needs": ["review"], "op": "open_pr",
         "params": {"title": "design.design", "body": ["design.design", "review.review"]}}], **extra}


class ParameterisedGate(unittest.TestCase):
    def test_params_come_from_one_or_more_upstream_outputs(self):
        h = [DESIGNED, entry("reviewer", "review", {"verdict": "pass", "change_note": GOOD_NOTE,
                                                     "artifacts": {"review": "ok"}})]
        out = run_line(pr_line(), *h)
        self.assertEqual(out["kernel"], {"op": "open_pr", "step": "pr", "title": "d", "body": "d\n\nok"})

    def test_judgement_first_then_params_on_request_is_not_a_failure(self):
        h = [DESIGNED, entry("reviewer", "review", {"verdict": "pass", "change_note": GOOD_NOTE})]
        out = run_line(pr_line(), *h)
        self.assertEqual(nxt(out), ("reviewer", "review"))  # adds the artifact as asked, neither fail nor return
        self.assertIn("review", out["next"]["prompt"])
        h.append(entry("reviewer", "review", {"artifacts": {"review": "ok"}}))
        self.assertEqual(run_line(pr_line(), *h)["kernel"]["op"], "open_pr")

    def test_same_role_judges_then_continues_at_a_station_then_the_gate(self):
        d = {"nodes": [
            {"id": "design", "kind": "agent", "role": "designer", "produces": ["design"]},
            {"id": "review", "kind": "agent", "station": "review", "role": "reviewer", "needs": ["design"],
             "produces": ["review"], "reject_to": "design", "max_reworks": 1},
            {"id": "deliver", "kind": "agent", "role": "reviewer", "needs": ["review"], "produces": ["delivery"]},
            {"id": "pr", "kind": "gate", "role": "reviewer", "needs": ["deliver"], "op": "open_pr",
             "params": {"title": "design.design", "body": ["review.review", "deliver.delivery"]}}]}
        h = [DESIGNED, entry("reviewer", "review", {"verdict": "pass", "change_note": GOOD_NOTE}),
             entry("reviewer", "review", {"artifacts": {"review": "ok"}})]
        self.assertEqual(nxt(run_line(d, *h)), ("reviewer", "deliver"))
        h.append(entry("reviewer", "deliver", {"artifacts": {"delivery": "x"}}))
        out = run_line(d, *h)
        self.assertEqual((out["kernel"]["title"], out["kernel"]["body"]), ("d", "ok\n\nx"))

    def test_a_refused_gate_does_not_undo_the_passed_work(self):
        h = [DESIGNED, entry("reviewer", "review", {"verdict": "pass", "change_note": GOOD_NOTE,
                                                     "artifacts": {"review": "ok"}}),
             kern("open_pr", "pr", ok=False, output="title too long")]
        out = run_line(pr_line(), *h)
        self.assertEqual(nxt(out), ("implementer", "pr"))  # back to the gate's requester, not redoing design or review
        self.assertIn("title too long", out["next"]["prompt"])
        h.append(entry("implementer", "pr", {"handoff": "review"}))
        retry = run_line(pr_line(), *h)
        self.assertEqual((retry["kernel"]["op"], retry["kernel"]["title"]), ("open_pr", "d"))

    def test_skill_request_between_refusal_and_retry_still_retries(self):
        h = [DESIGNED, entry("reviewer", "review", {"verdict": "pass", "change_note": GOOD_NOTE,
                                                     "artifacts": {"review": "ok"}}),
             kern("open_pr", "pr", ok=False, output="title too long"),
             entry("implementer", "pr", {"skill": "tdd", "args": "x"})]
        self.assertEqual(nxt(run_line(pr_line(), *h)), ("implementer", "skill-tdd"))
        h.append(entry("implementer", "skill-tdd", {"handoff": "review"}))
        out = run_line(pr_line(), *h)
        self.assertEqual((out["kernel"]["op"], out["kernel"]["title"]), ("open_pr", "d"))

    def test_give_up_after_a_refusal_is_not_a_retry(self):
        h = [DESIGNED, entry("reviewer", "review", {"verdict": "pass", "change_note": GOOD_NOTE,
                                                     "artifacts": {"review": "ok"}}),
             kern("open_pr", "pr", ok=False), entry("implementer", "pr", {"give_up": "forget it"})]
        self.assertFalse(run_line(pr_line(), *h)["done"]["ok"])

    def test_a_gate_that_keeps_failing_ends_not_passed(self):
        h = [DESIGNED, entry("reviewer", "review", {"verdict": "pass", "change_note": GOOD_NOTE,
                                                     "artifacts": {"review": "ok"}})]
        for _ in range(workflow.MAX_RETURNS + 1):
            h += [kern("open_pr", "pr", ok=False, output="no")]
            if len(h) < 2 + workflow.MAX_RETURNS + 1:
                h.append(entry("implementer", "pr", {"handoff": "review"}))
        self.assertFalse(run_line(pr_line(), *h)["done"]["ok"])

    def refused(self):
        return [DESIGNED, entry("reviewer", "review", {"verdict": "pass", "change_note": GOOD_NOTE,
                                                        "artifacts": {"review": "ok"}}),
                kern("open_pr", "pr", ok=False, output="title too long")]

    def test_done_after_a_refused_gate_is_not_a_pass(self):  # #183-1
        d = pr_line(wrapup={"node": "review", "role": "reviewer"})
        out = run_line(d, *self.refused(), entry("implementer", "pr", {"done": "x"}))
        self.assertEqual(nxt(out), ("reviewer", "wrapup-fail"))

    def test_own_open_pr_request_is_not_the_gates_answer(self):  # #183-2
        h = self.refused() + [entry("implementer", "pr", {"open_pr": {"title": "t", "body": "b"}}),
                              kern("open_pr", "open-pr")]
        out = run_line(pr_line(), *h)  # the reply goes back to the requester as usual
        self.assertNotIn(kickoff.LINE_GATE_REFUSED_TAIL, out["next"]["prompt"])
        after = run_line(pr_line(), *h, entry("implementer", "pr", {"handoff": "review"}))
        self.assertEqual((after["kernel"]["op"], after["kernel"]["step"], after["kernel"]["title"]),
                         ("open_pr", "pr", "d"))

    def test_gate_state_is_cleared_when_the_gate_succeeds(self):  # #183-2/3
        h = self.refused() + [entry("implementer", "pr", {"handoff": "review"}), kern("open_pr", "pr")]
        self.assertEqual(run_line(pr_line(), *h)["done"], {"ok": True, "summary": "Each station of the Line is done."})

    def test_earlier_failures_do_not_count_after_a_success(self):  # #183-3
        h = self.refused()
        for _ in range(workflow.MAX_RETURNS):
            h += [entry("implementer", "pr", {"handoff": "review"}), kern("open_pr", "pr", ok=False)]
        h += [entry("implementer", "pr", {"handoff": "review"}), kern("open_pr", "pr")]
        out = run_line(pr_line(), *h)
        self.assertEqual(out["done"], {"ok": True, "summary": "Each station of the Line is done."})

    def test_wrapup_skill_requests_follow_the_allowed_names(self):  # #183-4
        d = line(wrapup={"node": "review", "role": "reviewer"})
        base = [DESIGNED, PASSED, DELIVERED]
        out = run_line(d, *base, entry("reviewer", "wrapup-ok", {"skill": "ghost"}))  # no such skill
        self.assertEqual(nxt(out), ("reviewer", "work"))
        self.assertIn("SIA did not start the skill", out["next"]["prompt"])
        for k in ("tdd", "pr", "implement"):  # default list has only reviewer skills: builder skills refused in wrap-up
            out = run_line(d, *base, entry("reviewer", "wrapup-ok", {"skill": k}))
            self.assertEqual(nxt(out), ("reviewer", "work"), k)
            self.assertIn("SIA did not start the skill", out["next"]["prompt"], k)
        self.assertEqual(nxt(run_line(d, *base, entry("reviewer", "wrapup-ok", {"skill": "retro"}))),
                         ("reviewer", "skill-retro"))
        d = line(wrapup={"node": "review", "role": "reviewer", "skills": []})
        out = run_line(d, *base, entry("reviewer", "wrapup-ok", {"skill": "tdd"}))
        self.assertEqual(nxt(out), ("reviewer", "work"))
        self.assertIn("SIA did not start the skill", out["next"]["prompt"])
        d = line(wrapup={"node": "review", "role": "reviewer", "skills": ["tdd"]})
        out = run_line(d, *base, entry("reviewer", "wrapup-ok", {"skill": "tdd"}))
        self.assertEqual(nxt(out), ("reviewer", "skill-tdd"))
        out = run_line(d, *base, entry("reviewer", "wrapup-ok", {"skill": "retro"}))
        self.assertEqual(nxt(out), ("reviewer", "work"))
        self.assertIn("SIA did not start the skill", out["next"]["prompt"])
        with self.assertRaises(definition.DefinitionError):
            definition.parse(line(wrapup={"node": "review", "skills": "tdd"}))

    def test_idle_exit_does_not_skip_a_declared_wrapup(self):  # #183-5
        d = {"nodes": [{"id": "design", "kind": "agent", "role": "designer", "produces": ["design"]}],
             "wrapup": {"node": "design", "role": "reviewer"}}
        out = run_line(d, entry("implementer", "design"), entry("implementer", "work"))
        self.assertEqual(nxt(out), ("reviewer", "wrapup-fail"))

    def test_done_summary_is_unchanged_without_a_wrapup(self):  # #183-6
        one = {"nodes": [{"id": "design", "kind": "agent", "role": "designer", "produces": ["design"]}]}
        out = run_line(one, entry("implementer", "design", {"done": "finished"}))
        self.assertEqual(out["done"], {"ok": True, "summary": "finished"})

    def test_gate_params_are_validated_on_read(self):
        base = {"id": "pr", "kind": "gate", "role": "designer", "needs": ["design"], "op": "open_pr"}
        design = {"id": "design", "kind": "agent", "role": "designer", "produces": ["design"]}
        ok = {"title": "design.design", "body": "design.design"}
        definition.parse({"nodes": [design, {**base, "params": ok}]})
        for bad in ({"title": "design.design"}, {**ok, "extra": "design.design"}, {**ok, "body": "design.nope"},
                    {**ok, "body": "ghost.x"}, {**ok, "body": []}, {**ok, "body": "design"}):
            with self.assertRaises(definition.DefinitionError, msg=str(bad)):
                definition.parse({"nodes": [design, {**base, "params": bad}]})
        down = {"id": "later", "kind": "agent", "role": "designer", "needs": ["pr"], "produces": ["z"]}
        with self.assertRaises(definition.DefinitionError):  # the source must be upstream of the gate
            definition.parse({"nodes": [design, {**base, "params": {**ok, "body": "later.z"}}, down]})


class FollowUps192(unittest.TestCase):  # #192
    def test_rejected_skill_not_in_allow_list_says_so(self):
        d = line(wrapup={"node": "review", "role": "checker", "skills": ["code-review"]})
        out = run_line(d, DESIGNED, PASSED, DELIVERED, entry("reviewer", "wrapup-ok", {"skill": "retro"}))
        self.assertEqual(nxt(out), ("reviewer", "work"))
        p = out["next"]["prompt"]
        self.assertIn('SIA did not start the skill "retro". The skills you may start: code-review.', p)

    def test_wrapup_skills_must_exist(self):
        with self.assertRaises(definition.DefinitionError) as c:
            definition.parse(line(wrapup={"node": "review", "skills": ["no-such-skill"]}))
        self.assertIn("no-such-skill", str(c.exception))
        definition.parse(line(wrapup={"node": "review", "skills": ["retro"]}))

    def test_done_after_refused_gate_without_params_is_not_a_pass(self):
        d = {"nodes": [
            {"id": "design", "kind": "agent", "role": "designer", "produces": ["design"]},
            {"id": "rc", "kind": "gate", "role": "designer", "needs": ["design"], "op": "review_copy"}]}
        h = [DESIGNED, kern("review_copy", "rc", ok=False, output="refused")]
        out = run_line(d, *h, entry("implementer", "design", {"done": "x"}))
        self.assertFalse(out["done"]["ok"])


if __name__ == "__main__":
    unittest.main()
