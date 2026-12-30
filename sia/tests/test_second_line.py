"""From Order to Deliverable (#199): a replayable fake-agent history drives workflow.decide turn by turn, without the Kernel."""

import json
import tempfile
import unittest
from pathlib import Path

from sia import definition, kickoff, role, workflow
from sia.tests.test_line_package import run_line

ORDER = "Make a points program plan"
GOOD_NOTE = ("## What changed\nDoes it.\n\n## What ran\n3 tests passed, 1 new.\n\n"
             "## How to try it\nRun true.\n\n## What was not done\nNone.\n")

SAMPLE = {"name": "four-station", "deliverable": "deliver", "nodes": [
    {"id": "clarify", "kind": "agent", "station": "requirement-clarify", "role": "clarifier",
     "produces": ["requirement"], "brief": "Set the requirements."},
    {"id": "design", "kind": "agent", "station": "solution-design", "role": "designer", "needs": ["clarify"],
     "produces": ["design"], "brief": "Write the plan."},
    {"id": "review", "kind": "agent", "station": "review", "needs": ["design"],
     "produces": ["review"], "reject_to": "design", "max_reworks": 2, "brief": "Review."},
    {"id": "deliver", "kind": "agent", "station": "delivery-summary", "role": "summarizer", "needs": ["review"],
     "produces": ["delivery"], "brief": "Sum up."}]}
ROLE_PROMPTS = {"clarifier": "The clarifier's words.", "designer": "The designer's words.",
                "reviewer": "The reviewer's words.", "summarizer": "The summarizer's words."}
ROLES_OBJ = {"roles": [{"name": n, "prompt": p} for n, p in ROLE_PROMPTS.items()]}


def sample(**changes):
    obj = json.loads(json.dumps(SAMPLE))
    obj.update(changes)
    return obj


def without_briefs():
    obj = sample()
    for n in obj["nodes"]:
        n.pop("brief", None)
    return obj


def art(**kw):
    return {"artifacts": kw}


PASS = {"verdict": "pass", "report": "no blocking issues", "change_note": GOOD_NOTE,
        "artifacts": {"review": "passed"}}
FAIL = {"verdict": "fail", "report": "missing the expiry boundary case", "artifacts": {"review": "failed"}}
DELIVERY = "# Delivery summary\nVerdict: pass\nOpen questions: none\nKnown limits: none\n"


def replay(script, obj=None, max_turns=40, roles=None):
    """A fake agent: takes answers from script by station in turn ({station: [result, ...]}), repeating the last.
    Returns (the final done, each turn's (role, station, prompt))."""
    obj = obj or SAMPLE
    left = {k: list(v) for k, v in script.items()}
    history, turns = [], []
    for _ in range(max_turns):
        out = run_line(obj, *history, request=ORDER, roles=roles)
        if "done" in out:
            return out["done"], turns
        n = out["next"]
        turns.append((n["role"], n["station"], n["prompt"]))
        queue = left.get(n["station"], [{}])
        result = queue.pop(0) if len(queue) > 1 else queue[0]
        history.append({"role": n["role"], "step": n["step"], "ok": True, "output": "", "result": result})
    raise AssertionError("did not finish: " + str([t[:2] for t in turns]))


def steps(turns):
    return [t[1] for t in turns]


HAPPY = {"clarify": [art(requirement="final requirement")], "design": [art(design="plan content")],
         "review": [PASS], "deliver": [art(delivery=DELIVERY)]}


class OrderToDeliverable(unittest.TestCase):
    def test_four_stations_in_order_and_the_deliverable_comes_out(self):
        done, turns = replay(HAPPY)
        self.assertEqual([t[:2] for t in turns],
                         [("implementer", "clarify"), ("implementer", "design"),
                          ("reviewer", "review"), ("implementer", "deliver")])
        self.assertTrue(done["ok"])
        self.assertIn(DELIVERY, done["summary"])  # the full Deliverable comes out with the end summary
        for middle in ("final requirement", "plan content", "no blocking issues"):  # middle artifacts are not the Deliverable
            self.assertNotIn(middle, done["summary"])

    def test_each_station_gets_upstream_artifacts(self):
        _, turns = replay(HAPPY)
        by = {t[1]: t[2] for t in turns}
        self.assertIn(ORDER, by["clarify"])
        self.assertIn("final requirement", by["design"])
        self.assertIn("plan content", by["review"])
        self.assertIn("passed", by["deliver"])

    def test_review_fail_goes_back_to_design_then_passes(self):
        done, turns = replay({**HAPPY, "review": [FAIL, PASS],
                              "design": [art(design="plan one"), art(design="plan two")]})
        self.assertEqual(steps(turns), ["clarify", "design", "review", "design", "review", "deliver"])
        self.assertIn("missing the expiry boundary case", turns[3][2])  # the review report verbatim to design
        self.assertIn("plan two", turns[4][2])  # the re-review sees the changed plan
        self.assertTrue(done["ok"])

    def test_over_the_rework_limit_ends_as_not_passed(self):
        done, turns = replay({**HAPPY, "review": [FAIL]})
        self.assertEqual(steps(turns).count("design"), 3)  # first time plus two returns
        self.assertEqual(steps(turns).count("review"), 3)
        self.assertNotIn("deliver", steps(turns))
        self.assertFalse(done["ok"])
        self.assertIn('station "review" did not pass the work, and it had gone back as often as it may (2):',
                      done["summary"])
        self.assertNotIn("Deliverable", done["summary"])

    def test_a_station_giving_up_ends_the_run(self):
        done, turns = replay({**HAPPY, "design": [{"give_up": "not enough information"}]})
        self.assertEqual(steps(turns), ["clarify", "design"])
        self.assertFalse(done["ok"])
        self.assertIn("not enough information", done["summary"])

    def test_a_station_idling_ends_the_run(self):
        done, turns = replay({**HAPPY, "clarify": [{}]})
        self.assertFalse(done["ok"])
        self.assertEqual(steps(turns).count("clarify") + steps(turns).count("work"), workflow.MAX_IDLE_TURNS)
        self.assertNotIn("design", steps(turns))

    def test_a_reviewer_idling_ends_the_run(self):
        done, turns = replay({**HAPPY, "review": [{}]})
        self.assertFalse(done["ok"])
        self.assertNotIn("deliver", steps(turns))
        self.assertLessEqual(len(turns), 3 + workflow.MAX_IDLE_TURNS)  # first two stations + first review + nudged turns
        self.assertIn("followups", turns[2][2])  # the review prompt asks for followups

    def test_a_reviewer_giving_up_ends_the_run(self):
        done, _ = replay({**HAPPY, "review": [{"give_up": "no materials"}]})
        self.assertFalse(done["ok"])
        self.assertIn("no materials", done["summary"])


class RoleDefinitionsAreWired(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "x.json"
        self.path.write_text(json.dumps(without_briefs(), ensure_ascii=False), encoding="utf-8")
        self.path.with_name("x.roles.json").write_text(json.dumps(ROLES_OBJ, ensure_ascii=False), encoding="utf-8")
        self.defn = definition.load(str(self.path))
        definition.check_roles_wired(self.defn, str(self.path))
        self.roles = role.load(str(self.path.with_name("x.roles.json")))
        _, turns = replay(HAPPY, without_briefs(), roles=ROLE_PROMPTS)
        self.prompts = {t[1]: t[2] for t in turns}

    def test_every_node_role_is_defined_in_the_roles_file(self):
        self.assertEqual(role.missing_roles(self.defn, self.roles), [])
        self.assertEqual({n.role for n in self.defn.nodes}, {"clarifier", "designer", "reviewer", "summarizer"})

    def test_prompt_is_role_definition_plus_station_and_line_requirements(self):
        for node in self.defn.nodes:
            p = self.prompts[node.id]
            self.assertIn(self.roles[node.role].prompt, p, node.id)  # the role definition
            self.assertIn(kickoff.LINE_DATA, p, node.id)
            self.assertIn(ORDER, p, node.id)
            for c, _ in definition.effective_criteria(
                    workflow.station.default_library()[node.station], node.criteria):
                self.assertIn(c, p, node.id)  # Station general requirements + what the Line adds

    def test_line_added_criteria_reach_the_prompt(self):
        obj = sample()
        obj["nodes"][1]["criteria"] = ["Only B-side cases"]
        _, turns = replay(HAPPY, obj, roles=ROLE_PROMPTS)
        self.assertIn("Only B-side cases", {t[1]: t[2] for t in turns}["design"])
        self.assertNotIn("Only B-side cases", self.prompts["design"])

    def test_node_brief_stands_after_the_role_prompt(self):
        obj = sample()
        obj["nodes"][0]["brief"] = "My own note."
        _, turns = replay(HAPPY, obj, roles=ROLE_PROMPTS)
        p = turns[0][2]
        self.assertIn("My own note.", p)
        self.assertIn(self.roles["clarifier"].prompt, p)
        self.assertLess(p.index(self.roles["clarifier"].prompt), p.index("My own note."))

    def test_missing_role_in_roles_file_is_refused(self):
        self.path.with_name("x.roles.json").write_text(
            json.dumps({"roles": [{"name": "clarifier", "prompt": "x"}]}, ensure_ascii=False), encoding="utf-8")
        d = definition.load(str(self.path))
        with self.assertRaises(definition.DefinitionError) as cm:
            definition.check_roles_wired(d, str(self.path))
        self.assertIn("x.roles.json", str(cm.exception))
        self.assertIn("designer", str(cm.exception))


class IdleCountAndMessages(unittest.TestCase):
    """#214: idle counts only nudged turns; the message tells "no verdict" from "artifacts missing"."""

    def test_verdict_given_but_artifact_missing_says_so(self):
        done, turns = replay({**HAPPY, "review": [{"verdict": "pass", "report": "ok", "change_note": GOOD_NOTE}, {}]})
        self.assertFalse(done["ok"])
        self.assertIn('station "review" gave its verdict, but did not hand over its artifacts (review).',
                      done["summary"])
        self.assertNotIn("gave no verdict", done["summary"])

    def test_no_verdict_says_missing_verdict(self):
        done, _ = replay({**HAPPY, "review": [{}]})
        self.assertIn('station "review" gave no verdict.', done["summary"])

    def test_skill_turns_do_not_count_as_idle(self):
        node = next(n for n in definition.parse(SAMPLE).nodes if n.id == "review")
        e = lambda step, r: {"role": "reviewer", "step": step, "ok": True, "result": r}
        # first review, skill request, skill run (step name work): no turn answers a nudge
        self.assertFalse(workflow._stalled([e("review", {}), e("review", {"skill": "tdd"}), e("work", {})], node))
        self.assertFalse(workflow._stalled([e("review", {}), e("review", {})], node))  # nudged once only
        self.assertTrue(workflow._stalled([e("review", {}), e("review", {}), e("review", {})], node))


class SkillTurnsDoNotResetIdle(unittest.TestCase):
    def drive(self, script, n=30):
        h = [{"role": "implementer", "step": "clarify", "ok": True, "result": art(requirement="r")},
             {"role": "implementer", "step": "design", "ok": True, "result": art(design="d")}]
        for i in range(n):
            out = run_line(SAMPLE, *h, request=ORDER)
            if "done" in out:
                return out["done"], i
            nx = out["next"]
            h.append({"role": nx["role"], "step": nx["step"], "ok": True, "result": script(i, nx)})
        return None, n

    def test_verdict_then_skill_then_idle_still_says_verdict_given(self):
        def script(i, nx):
            if i == 0:
                return {"verdict": "pass", "report": "ok", "change_note": GOOD_NOTE}
            if nx["step"].startswith("skill-"):
                return {}
            return {"skill": "retro", "args": "x"} if i == 1 else {}
        done, _ = self.drive(script)
        self.assertIsNotNone(done)
        self.assertIn('station "review" gave its verdict, but did not hand over its artifacts',
                      done["summary"])

    def test_endless_skill_requests_still_end_as_idle(self):
        def script(i, nx):
            if nx["step"].startswith("skill-") or nx["step"] == "work":
                return {}
            return {} if i % 3 == 0 else {"skill": "retro", "args": "x"}
        done, _ = self.drive(script)
        self.assertIsNotNone(done)
        self.assertFalse(done["ok"])

    def test_F_only_skill_requests_end_as_idle(self):
        def script(i, nx):
            return {"skill": "retro", "args": "x"} if nx["step"] == "review" else {}
        done, i = self.drive(script)
        self.assertIsNotNone(done)
        self.assertFalse(done["ok"])
        self.assertLess(i, 15)

    def test_C_rejected_skill_then_idle_work_turns_end_as_idle(self):
        def script(i, nx):
            if nx["step"] == "review" and i % 2 == 1:
                return {"skill": "tdd", "args": "x"}  # not a reviewer skill, refused
            return {}
        done, i = self.drive(script)
        self.assertIsNotNone(done)
        self.assertFalse(done["ok"])
        self.assertLess(i, 15)

    def test_G_every_turn_requesting_a_skill_ends(self):
        for skill in ("retro", "tdd", "no-such-skill"):
            done, i = self.drive(lambda i, nx, skill=skill: {"skill": skill, "args": "x"})
            self.assertIsNotNone(done, skill)
            self.assertFalse(done["ok"], skill)
            self.assertLess(i, 20, skill)
            self.assertIn("asked for a skill more than 3 times in a row", done["summary"], skill)

    def test_H_skill_cap_message_is_not_about_idle_turns(self):
        done, _ = self.drive(lambda i, nx: {} if i == 0 or nx["step"] != "review" else {"skill": "retro", "args": "x"})
        self.assertIsNotNone(done)
        self.assertIn("asked for a skill more than 3 times in a row", done["summary"])
        self.assertNotIn("gave no verdict", done["summary"])

    def test_one_skill_use_by_a_reviewer_is_not_idle(self):
        node = next(n for n in definition.parse(SAMPLE).nodes if n.id == "review")
        e = lambda step, r: {"role": "reviewer", "step": step, "ok": True, "result": r}
        self.assertFalse(workflow._stalled([e("review", {}), e("review", {"skill": "retro"}), e("skill:retro", {})], node))

    def test_a_reviewer_starts_a_reviewers_skill_and_a_builders_is_refused(self):
        base = [{"role": "implementer", "step": "clarify", "ok": True, "result": art(requirement="r")},
                {"role": "implementer", "step": "design", "ok": True, "result": art(design="d")}]
        started = run_line(SAMPLE, *base, {"role": "reviewer", "step": "review", "ok": True,
                                           "result": {"skill": "retro", "args": "x"}}, request=ORDER)
        self.assertEqual((started["next"]["role"], started["next"]["step"], started["next"]["station"]),
                         ("reviewer", "skill-retro", "review"))
        refused = run_line(SAMPLE, *base, {"role": "reviewer", "step": "review", "ok": True,
                                           "result": {"skill": "tdd", "args": "x"}}, request=ORDER)
        self.assertEqual((refused["next"]["step"], refused["next"]["station"]), ("work", "review"))
        self.assertIn('SIA did not start the skill "tdd"', refused["next"]["prompt"])


class DeliverableIsExplicit(unittest.TestCase):
    def test_sample_names_deliver(self):
        self.assertEqual(definition.parse(SAMPLE).deliverable, "deliver")

    def test_line_without_deliverable_field_appends_nothing(self):
        done, _ = replay(HAPPY, sample(deliverable=""))
        self.assertTrue(done["ok"])
        self.assertNotIn("Deliverable", done["summary"])
        done, _ = replay(HAPPY)
        self.assertIn("Deliverable", done["summary"])

    def test_deliverable_must_be_a_produced_tail(self):
        obj = sample()
        for bad in ("review", "nope", 3):
            with self.assertRaises(definition.DefinitionError):
                definition.parse({**obj, "deliverable": bad})

    def test_line_without_deliverable_has_no_suffix(self):
        obj = {"name": "x", "nodes": [
            {"id": "design", "kind": "agent", "station": "implement", "produces": ["work_product"]}]}
        self.assertEqual(definition.parse(obj).deliverable, "")
        out = run_line(obj, {"role": "implementer", "step": "design", "ok": True,
                             "result": {"artifacts": {"work_product": "done"}}})
        self.assertEqual(out["done"], {"ok": True, "summary": "Each station of the Line is done."})


class DeliverableSurvivesDone(unittest.TestCase):
    """A Line whose last node writes done still hands the Deliverable text over with the done words."""

    PARALLEL = {
        "deliverable": "deliver",
        "nodes": [
            {"id": "deliver", "kind": "agent", "role": "writer", "produces": ["document"]},
            {"id": "finish", "kind": "agent", "role": "checker"},
        ],
    }
    DONE = "DONE-SENTINEL"
    DELIVERY = "DELIVERY-SENTINEL"

    def history(self):
        return [
            {"role": "implementer", "step": "deliver", "ok": True,
             "result": {"artifacts": {"document": self.DELIVERY}}},
            {"role": "implementer", "step": "finish", "ok": True,
             "result": {"done": self.DONE}},
        ]

    def test_end_summary_starts_with_done_and_holds_the_deliverable(self):
        out = run_line(self.PARALLEL, *self.history())
        summary = out["done"]["summary"]
        self.assertTrue(out["done"]["ok"])
        self.assertTrue(summary.startswith(self.DONE))
        self.assertIn(self.DELIVERY, summary)

    def test_wrapup_instruction_holds_done_and_the_deliverable(self):
        obj = {**self.PARALLEL, "wrapup": {"node": "finish"}}
        out = run_line(obj, *self.history())
        self.assertEqual((out["next"]["role"], out["next"]["step"]), ("implementer", "wrapup-ok"))
        self.assertIn(self.DONE, out["next"]["prompt"])
        self.assertIn(self.DELIVERY, out["next"]["prompt"])


class DeliverableMustBeHandedOver(unittest.TestCase):
    """The node named by deliverable writes done without its artifact: asked again, and after MAX_IDLE_TURNS fails."""

    def test_deliver_writes_done_then_hands_over_the_artifact(self):
        done, turns = replay({**HAPPY, "deliver": [{"done": "written"}, art(delivery=DELIVERY)]})
        self.assertEqual(steps(turns), ["clarify", "design", "review", "deliver", "deliver"])
        self.assertIn("delivery", turns[-1][2])  # the prompt names the missing artifact
        self.assertTrue(done["ok"])
        self.assertIn(DELIVERY, done["summary"])

    def test_deliver_only_ever_writes_done_ends_as_not_passed(self):
        done, turns = replay({**HAPPY, "deliver": [{"done": "written"}]})
        self.assertFalse(done["ok"])
        self.assertEqual(steps(turns).count("deliver"), 1 + workflow.MAX_IDLE_TURNS)
        self.assertIn("deliver", done["summary"])
        self.assertIn("delivery", done["summary"])
        self.assertNotIn("written", done["summary"])

    def test_design_writing_done_without_its_artifact_still_goes_on(self):
        done, turns = replay({**HAPPY, "design": [{"done": "the plan is in my head"}]})
        self.assertEqual(steps(turns), ["clarify", "design", "review", "deliver"])
        self.assertIn("station design wrote only done and still owes its artifacts", turns[2][2])
        self.assertTrue(done["ok"])
        self.assertIn(DELIVERY, done["summary"])


class DefaultLineIsUntouched(unittest.TestCase):
    def test_default_line_has_no_roles_and_no_deliverable_suffix(self):
        self.assertEqual(workflow.DEFAULT_DEFINITION.roles, ())
        self.assertEqual(workflow.DEFAULT_DEFINITION.deliverable, "")


if __name__ == "__main__":
    unittest.main()
