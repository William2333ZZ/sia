"""分诊 Agent 批外部项目的后续单（decision_maker.triage.projects，ADR-0022、工作项 #594）。

off（默认）：和以前一样，一律由人决定；shadow：由人决定，一致率单独数；on：和 SIA 自己的单同一套规则。
项目 Run 中途的提问，哪一档都由人答。只用假智能体、假 GitHub。
"""

import json
import tempfile
import unittest
from pathlib import Path

from kernel import decision, triage
from kernel.decision import Waiting
from kernel.limits import ConfigError
from tests.test_parallel import reviewer_note
from tests.test_queues import Case as QueuesCase, writes
from tests.test_triage import POLICY, answers, suggests_ready, Case as TriageCase

ON = {"labels": "on", "questions": "off", "projects": "on"}
SHADOW = {"labels": "on", "questions": "off", "projects": "shadow"}


class Case(QueuesCase):
    triage = TriageCase.triage
    inbox = TriageCase.inbox
    open_number = TriageCase.open_number

    def follow_up(self, mode, behavior: dict | None = None, expect: int | None = None, second: dict | None = None,
                  title: str = "后续：把一处提示改清楚") -> None:
        self.own({1: writes(1), 2: second or writes(2)},
                 reviewers={1: suggests_ready(1, title), 2: reviewer_note(2)})
        self.triage(mode, behavior or answers())
        self.front_item()
        self.serve(**({} if expect is None else {"expect": expect}))

    def records(self) -> list[dict]:
        return json.loads((self.home.kernel / "channel" / "triage.json").read_text())["items"]


class On(Case):
    def test_its_approval_takes_effect_in_the_projects_own_repository(self):
        self.follow_up(ON)
        self.assertEqual(self.places(), [(("front", 1), "succeeded"), (("front", 2), "succeeded")])
        self.assertEqual(self.home.gh.list_issues(), [], "一张都没提到 SIA 的仓库")
        self.assertFalse((self.home.kernel / "state" / "items.json").exists())
        comments = "\n".join(self.project_gh().get_issue(2)["comments"])
        self.assertIn("分诊 Agent（代决定方）对「把 #2 标成 ready-for-agent」的决定：批准", comments)
        self.assertIn("规则：规则 A", comments)
        [rec] = self.records()
        self.assertEqual((rec["issue"], rec["ref"], rec["project"], rec["repo"]),
                         (None, "front#2", "front", "someone/sia-front"))
        self.assertEqual(self.wrong_places({2}), [])
        log = json.dumps([e for e in self.home.decision_log() if e.get("event") == "triage_proposed"])
        self.assertIn("front#2", log)
        status = self.home.sia("status").stdout
        self.assertIn("外部项目（front）的后续单：分诊 Agent 是 on 档，它的决定直接生效", status)
        self.assertIn("【分诊 1】front#2 批准", status)
        self.assertIn("【分诊 1】front#2 批准", self.inbox())
        stats = self.home.sia("triage").stdout
        self.assertIn("外部项目的（projects，现在是 on 档）", stats)

    def test_overrule_an_approval_by_the_projects_number(self):
        self.follow_up(ON, expect=3, second=writes(2, ask="用哪个颜色？"))
        n = self.home.gh.create_issue("SIA 的一号", "…")
        m = self.home.gh.create_issue("SIA 的二号", "…")
        self.assertEqual(self.home.sia("approve", str(m)).returncode, 0)
        self.assertTrue(self.front_items()["2"]["approved"])
        for bad in ("front#1", "front#9", "nobody#2", "#2", "sia#2", "x"):
            self.assertNotEqual(self.home.sia("overrule", bad, "不做").returncode, 0, bad)
        r = self.home.sia("overrule", "front#2", "先不做")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("front#2 的批准已撤下", r.stdout)
        self.assertFalse(self.front_items()["2"]["approved"])
        mine = self.project_gh().get_issue(2)
        self.assertNotIn("ready-for-agent", mine["labels"])
        self.assertIn("决定方改判", "\n".join(mine["comments"]))
        self.assertIn("ready-for-agent", self.home.gh.get_issue(m)["labels"], "SIA 的同号单没被动")
        self.assertEqual(self.home.gh.get_issue(m)["comments"], [])
        [e] = [e for e in self.home.events() if e["event"] == "triage_overruled"]
        self.assertEqual((e["ref"], e.get("issue")), ("front#2", None))
        self.assertNotEqual(self.home.sia("overrule", "front#2", "再改").returncode, 0)
        self.assertIn("你已改判", self.home.sia("status").stdout)
        self.assertEqual(n, 1)

    def test_overrule_takes_the_approval_back_even_when_the_repository_went_public(self):
        self.follow_up(ON, expect=3, second=writes(2, ask="用哪个颜色？"))
        self.change(visibility="public", private=False)
        r = self.home.sia("overrule", "1", "先不做")
        self.assertFalse(self.front_items()["2"]["approved"])
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_overrule_a_refusal(self):
        self.follow_up(ON, answers(decision="不批准并攒着（等 #1）", reason="太小"))
        self.assertFalse(self.front_items().get("2", {}).get("approved"))
        r = self.home.sia("overrule", "front#2", "现在就要做")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertTrue(self.front_items()["2"]["approved"])
        self.assertEqual(self.front_items()["2"]["lock"]["project"], "front")
        self.assertIn("现在就要做", self.front_items()["2"]["lock"]["body"])

    def test_a_kernel_matter_still_goes_to_a_person(self):
        self.follow_up(ON, expect=3, title="后续：改一下内核")
        self.assertIsNone(self.records()[0].get("final"))
        self.assertFalse(self.front_items().get("2", {}).get("approved"))

    def test_a_new_order_still_needs_a_person(self):
        self.own({1: writes(1)}, reviewers={1: suggests_ready(1, issue=1)})  # 给自己正在做的这张批
        self.triage(ON, answers())
        self.front_item()
        self.serve(expect=3)
        self.assertIn("不是这次 Run 提的", self.records()[0]["human_only"])

    def test_a_question_still_goes_to_a_person(self):
        self.own({1: writes(1, ask="用哪个颜色？")})
        self.triage(ON, answers(decision="蓝色"))
        self.front_item()
        self.serve(expect=3)
        self.assertIn("用哪个颜色？", self.inbox())


class NotOn(Case):
    def test_shadow_only_counts(self):
        self.follow_up(SHADOW, expect=3)
        [rec] = self.records()
        self.assertIsNone(rec.get("final"))
        self.assertEqual(rec["ref"], "front#2")
        self.assertFalse(self.front_items().get("2", {}).get("approved"))
        self.assertIn("只给建议", self.home.sia("status").stdout)
        self.triage(ON, answers())  # 等人的时候改成 on：这一件仍由人决定
        self.serve(expect=3)
        self.assertIsNone(self.records()[0].get("final"))
        self.triage(SHADOW, answers())
        self.assertEqual(self.home.sia("accept", str(self.open_number()), "行").returncode, 0)
        stats = self.home.sia("triage").stdout
        ours, theirs = stats.split("外部项目的（projects，现在是 shadow 档）")
        self.assertNotIn("一致率 100%", ours)
        self.assertIn("一致率 100%", theirs)

    def test_off_is_exactly_as_before(self):
        self.follow_up({"labels": "on", "questions": "off"}, expect=3)
        [rec] = self.records()
        self.assertEqual(rec["human_only"], "front 项目的事，一律由人决定")
        self.assertEqual(set(rec) & {"project", "repo", "ref"}, set())
        self.assertNotIn("外部项目（front）的后续单", self.home.sia("status").stdout)
        self.assertNotIn("外部项目", self.home.sia("triage").stdout)


APPROVE = "决定：批准\n规则：规则 A\n理由：小。"


class Rules(unittest.TestCase):
    """直接问分诊这一层：哪几种合起来才直接生效。"""

    def maker(self, mode, raw: str = APPROVE) -> triage.TriageDecisionMaker:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        return triage.TriageDecisionMaker(Path(tmp.name), {"kind": "cli", "triage": mode}, lambda *a: (raw, POLICY, ""))

    def approved(self, dm, order=True, screen="改一处提示", **more) -> bool:
        a = {"id": "a-0001", **({"order": {"desk": "front", "repo": "x/y", "number": 1}} if order else {})}
        try:
            ok, _ = dm.approve(triage.LABEL_APPROVAL, "x", "a-0001:work:1:label", attempt=a, issue=None if order else 2,
                               screen=screen, ref="front#2" if order else "", **more)
        except Waiting:
            return False
        return ok

    def test_both_labels_and_projects_have_to_be_on(self):
        for mode, want in ((ON, True), (SHADOW, False), ("on", False), ("shadow", False),
                           ({"labels": "on", "projects": "off"}, False), ({"labels": "shadow", "projects": "on"}, False),
                           ({"labels": "off", "projects": "on"}, False),
                           ({"questions": "on", "projects": "on"}, False)):
            with self.subTest(mode):
                self.assertEqual(self.approved(self.maker(mode)), want)

    def test_sias_own_items_do_not_look_at_projects(self):
        for projects in triage.MODES:
            self.assertTrue(self.approved(self.maker({"labels": "on", "projects": projects}), order=False))
            self.assertFalse(self.approved(self.maker({"labels": "off", "projects": projects}), order=False))

    def test_what_always_goes_to_a_person(self):
        for screen in ("改内核", "放宽上限", "换凭据", "发布出去", "删除旧数据"):
            self.assertFalse(self.approved(self.maker(ON), screen=screen), screen)
        self.assertFalse(self.approved(self.maker(ON), escalate="要批准的工作项不是这次 Run 提的，由人决定"))
        for raw in ("决定：上交给人\n规则：规则 A\n理由：x", "决定：批准\n规则：规则 L\n理由：x", "决定：缺材料：正文\n规则：规则 A\n理由：x",
                    "决定：批准\n理由：x", "决定：批准\n规则：规则 Z\n理由：x", "决定：并入 #9\n规则：规则 A\n理由：x"):
            self.assertFalse(self.approved(self.maker(ON, raw)), raw)

    def test_questions_never(self):
        dm = self.maker({"labels": "on", "questions": "on", "projects": "on"})
        with self.assertRaises(Waiting):
            dm.ask("用哪个？", "", "a-0001:work:1:question",
                   attempt={"id": "a-0001", "order": {"desk": "front", "repo": "x/y", "number": 1}})

    def test_a_suggestion_never_takes_effect_later_by_changing_the_mode(self):
        for first, then in ((SHADOW, ON), (ON, SHADOW), (ON, {"labels": "on", "projects": "off"})):
            dm = self.maker(first)
            a = {"id": "a-0001", "order": {"desk": "front", "repo": "x/y", "number": 1}}
            dm._propose("approval", "x", "x", "a-0001:work:1:label", a, None, "", None, "front#2")  # 记下了、还没进待办就断了
            dm.modes = triage.modes({"triage": then})
            self.assertFalse(self.approved(dm), (first, then))

    def test_a_wrong_mode_is_refused(self):
        for wrong in ("yes", True, None, {"front": "on"}):
            with self.assertRaises(ConfigError):
                decision.from_config({"decision_maker": {"kind": "cli", "triage": {"labels": "on", "projects": wrong}}},
                                     Path("/nonexistent"))


if __name__ == "__main__":
    unittest.main()
