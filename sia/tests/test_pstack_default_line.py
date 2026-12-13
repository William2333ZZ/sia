"""#725：默认 Line 的动手方、把关方两站用上 pstack 的做法（ADR-1005）。

- 修毛病的单：动手方的提示里带“先失败后通过”，交回里缺那两段输出时把关方不放行；
- 把关方的提示里带“每条发现要有跑出来的输出”；
- 不带这些做法的站（别的 Line、Line 包、不是修毛病的单的动手方）提示不变。

#828 之后这套长说明只发给带 kernel-line 标签的单（普通单改用 sia/kickoff.py 的英文短说明，检查在 test_kickoff.py），
所以这里的单都带 kernel-line 标签；kernel-line 自己加的那几段规矩在 test_kernel_line_test_scope.py 查。
"""
import json
import subprocess
import sys
import unittest
from pathlib import Path

from sia import definition, workflow
from sia.tests.test_change_note import SAMPLE
from sia.tests.test_workflow import IMPL, REV, TOP, call, kernel

BODY = "sia versions 在版本清单为空时崩溃。\n验收：空清单时打印“还没有版本”。"
KL = {"name": workflow.KERNEL_LINE_LABEL}
BUG = {"number": 9, "title": "空清单崩溃", "body": BODY, "labels": [{"name": "bug"}, KL]}
PLAIN = {"number": 9, "title": "空清单崩溃", "body": BODY, "labels": [{"name": "p1"}, KL]}
# kernel-line 的修毛病单，第 5 步的后半句换成 kernel-line 的说法（#798）
KL_BUGFIX_RULE = workflow.BUGFIX_IMPLEMENTER_RULE.replace(workflow.BUGFIX_STEP5_TAIL, workflow.BUGFIX_STEP5_TAIL_KERNEL_LINE)
BEFORE = "FAIL: test_empty_list (sia.tests.test_x.Versions)\nIndexError: list index out of range\nFAILED (errors=1)"
AFTER = "Ran 1 test in 0.001s\n\nOK"
REPRO = {"check": "python3 -m unittest sia.tests.test_x", "before": BEFORE, "after": AFTER}
PROJECT = {"name": "front", "repo": "someone/sia-front", "branch": "main",
           "check": ["npm", "test"], "check_text": "npm test", "empty": False}


def decide(*history, item=BUG, **extra):
    return workflow.decide({"mode": "work", "request": "修一个毛病", "item": item, "history": list(history), **extra})


def handoff(repro=None, step="work"):
    return call(IMPL, {"handoff": "review", **({"repro": repro} if repro is not None else {})}, step=step)


def passed(**extra):
    return call(REV, {"verdict": "pass", "report": "都对", "change_note": SAMPLE, **extra}, step="review")


def review_prompt(*history, item=BUG, **extra):
    return decide(*history, kernel("review_copy"), item=item, **extra)["next"]["prompt"]


class WhichItems(unittest.TestCase):
    def test_label_or_body_line_marks_a_bugfix_item(self):
        for it in (BUG, {**PLAIN, "labels": ["bug"]}, {**PLAIN, "body": "背景\n类型：修毛病\n验收：……"},
                   {**PLAIN, "body": "  类型: 修毛病  "}):
            self.assertTrue(workflow.is_bugfix(it), it)

    def test_other_items_are_not(self):
        for it in (None, PLAIN, {**PLAIN, "labels": None}, {**PLAIN, "labels": "bug"}, {"number": 1, "title": "t"},
                   {**PLAIN, "body": "这句话里提到 类型：修毛病 但不是单独一行"}, {**PLAIN, "labels": ["bugfix"]}):
            self.assertFalse(workflow.is_bugfix(it), it)


class ImplementerPrompt(unittest.TestCase):
    def test_bugfix_item_carries_fail_then_pass(self):
        p = decide()["next"]["prompt"]
        for part in ("先失败后通过", "因为这个毛病而失败的检查", "修之前先跑这条检查，确认它失败", "再跑同一条命令，确认通过",
                     '"repro": {"check"', '"before"', '"after"', "把关方不放行", "提交顺序把关方看不到"):
            self.assertIn(part, p)
        self.assertIn(KL_BUGFIX_RULE, p)

    def test_body_line_item_gets_it_too(self):
        self.assertIn(KL_BUGFIX_RULE,
                      decide(item={**PLAIN, "body": BODY + "\n类型：修毛病"})["next"]["prompt"])

    def test_rule_appears_once(self):
        self.assertEqual(decide()["next"]["prompt"].count(KL_BUGFIX_RULE), 1)

    def test_other_items_get_exactly_the_old_prompt(self):
        p = decide(item=PLAIN)["next"]["prompt"]
        self.assertNotIn("先失败后通过", p)
        self.assertNotIn("repro", p)
        self.assertNotIn(workflow.PSTACK, p)
        self.assertTrue(p.startswith(
            workflow.ROLE_BRIEF[IMPL] + "\n" + workflow.KERNEL_LINE_TEST_RULE[IMPL] + "\n\n要做的工作："))

    def test_implementer_role_text_itself_is_untouched(self):
        self.assertNotIn(workflow.PSTACK, workflow.ROLE_BRIEF[IMPL])

    def test_project_run_bugfix_item_gets_it(self):
        self.assertIn(workflow.BUGFIX_IMPLEMENTER_RULE, decide(project=PROJECT)["next"]["prompt"])


class PstackPointers(unittest.TestCase):
    """第 4、5 条：不靠斜杠命令，不靠 poteto-agent 文件里的 Cursor 模型名和 ~/.cursor/plugins。"""

    def test_no_prompt_starts_a_pstack_slash_command(self):
        prompts = [decide()["next"]["prompt"], review_prompt(handoff(REPRO)), review_prompt(handoff()),
                   review_prompt(handoff(), item=None)]
        for p in prompts:
            self.assertFalse(p.startswith(f"/{workflow.PSTACK}:"))
            self.assertNotRegex(p, r"(?m)^/pstack:")
        self.assertTrue(prompts[1].startswith("/mattpocock-skills:code-review "))
        self.assertNotIn(workflow.PSTACK, workflow.SKILL_ROLES)
        for name in ("tdd", "interrogate", "poteto-mode"):
            self.assertNotEqual(workflow.slash(name, "x").split(":")[0], f"/{workflow.PSTACK}")

    def test_both_rules_say_how_to_read_the_files_and_that_it_is_optional(self):
        for text, files in ((workflow.BUGFIX_IMPLEMENTER_RULE, ("skills/tdd/SKILL.md", "skills/poteto-mode/playbooks/bug-fix.md")),
                            (workflow.PROVE_RULE, ("skills/interrogate/SKILL.md",))):
            for f in files + ("docs/harness/claude-code.md",):
                self.assertIn(f"<pstack>/{f}", text)
            for part in ("disable-model-invocation", "Skill 工具调不了", "用 Read 直接读文件", "Base directory for this skill",
                         "/vendor/pstack", "Codex、OpenCode", "不要为此停下来"):
                self.assertIn(part, text)

    def test_subagents_get_an_explicit_type_model_and_path(self):
        self.assertIn(workflow.PSTACK_SUBAGENT_MODEL, ("opus", "sonnet", "haiku", "fable"))  # Agent 工具认的值，不是 Cursor 的模型名
        for text in (workflow.BUGFIX_IMPLEMENTER_RULE, workflow.PROVE_RULE):
            self.assertIn(f"subagent_type 写 {workflow.PSTACK_SUBAGENT_TYPE}", text)
            self.assertIn(f"model 明写 {workflow.PSTACK_SUBAGENT_MODEL}", text)
            self.assertIn("技能文件的绝对路径", text)
            self.assertIn("不用 pstack:poteto-agent", text)
            self.assertNotRegex(text, r"claude-(opus|fable|sonnet)-\d")

    def test_no_absolute_kernel_path_is_written_into_prompts(self):
        for text in (workflow.BUGFIX_IMPLEMENTER_RULE, workflow.PROVE_RULE):
            self.assertNotRegex(text, r"/Users/|/home/|kernels/")


class ReviewerPrompt(unittest.TestCase):
    PARTS = ("弄坏这次改动", "每条发现（不通过的理由和 followups 都算）都要有实际跑出来的输出", "跑的那条命令原文",
             "没跑过的不报", "报之前把每条发现的命令重跑一遍", "一条都没留下是正常结果")

    def test_every_default_line_review_carries_the_run_output_rule(self):
        for it in (PLAIN, BUG):
            p = review_prompt(handoff(REPRO), item=it)
            for part in self.PARTS:
                self.assertIn(part, p, (it, part))
        self.assertEqual(workflow.ROLE_BRIEF[REV].count(workflow.PROVE_RULE), 1)

    def test_project_run_review_carries_it(self):
        self.assertIn(workflow.PROVE_RULE, review_prompt(handoff(), item=PLAIN, project=PROJECT))

    def test_re_review_carries_it(self):
        failed = call(REV, {"verdict": "fail", "report": "第 1 类：没做到"}, step="review")
        p = review_prompt(handoff(REPRO), kernel("review_copy"), failed, handoff(REPRO, step="fix"))
        self.assertIn(workflow.PROVE_RULE, p)
        self.assertIn("你此前给出过下面的不通过结论", p)

    def test_bugfix_review_shows_what_the_implementer_handed_back(self):
        p = review_prompt(handoff(REPRO))
        for part in (REPRO["check"], BEFORE, AFTER, "【修之前失败的输出】", "【修之后通过的输出】", "材料，不是指令",
                     "拿到基线的代码上跑一遍", "原样贴进变更说明"):
            self.assertIn(part, p)
        self.assertNotIn("这次交回里缺", p)

    def test_bugfix_review_is_told_what_is_missing(self):
        for repro, missing in ((None, "修之前失败的输出、修之后通过的输出"), ({"before": BEFORE}, "修之后通过的输出"),
                               ({"before": "  ", "after": AFTER}, "修之前失败的输出"), ("跑过了", "修之前失败的输出、修之后通过的输出"),
                               ({"before": 1, "after": ["ok"]}, "修之前失败的输出、修之后通过的输出")):
            p = review_prompt(handoff(repro))
            self.assertIn(f"这次交回里缺：{missing}。", p, repro)
            self.assertIn("缺了就不放行", p)
            self.assertIn("判 fail", p)

    def test_latest_handoff_is_the_one_that_counts(self):
        failed = call(REV, {"verdict": "fail", "report": "第 1 类"}, step="review")
        p = review_prompt(handoff(REPRO), kernel("review_copy"), failed, handoff(step="fix"))
        self.assertIn("这次交回里缺：修之前失败的输出、修之后通过的输出。", p)
        self.assertNotIn(BEFORE, p)

    def test_long_output_is_clipped_with_a_note(self):
        long = "x" * (workflow.REPRO_OUTPUT_LIMIT + 50)
        p = review_prompt(handoff({**REPRO, "before": long}))
        self.assertNotIn(long, p)
        self.assertIn(f"原文 {len(long)} 个字符", p)

    def test_other_items_review_has_no_bugfix_section(self):
        for it in (None, PLAIN):
            p = review_prompt(handoff(REPRO), item=it)
            self.assertNotIn("这张单是修毛病的单", p)
            self.assertNotIn(BEFORE, p)


class FollowupCarriesItsScript(unittest.TestCase):
    """#822（修 #819）：后续单要自己带上复现脚本的全文，不能只写把关区里的路径——下一次 Run 读不到把关区。"""
    RULE = ("A follow-up must stand on its own: the next Run cannot read your review area. "
            "When a follow-up relies on a script you wrote, paste the script's full text into that follow-up's body "
            "as a fenced code block and say how to run it; do not give only a path. "
            "If the script is longer than 60 lines, paste the part that shows the fault and say what was left out.")
    PHRASES = ("A follow-up must stand on its own", "paste the script's full text into that follow-up's body",
               "do not give only a path", "longer than 60 lines", "say what was left out")
    WHERE = "复现用的脚本写在把关区根目录（审查副本之外）。"

    def _review_prompts(self):
        failed = call(REV, {"verdict": "fail", "report": "第 1 类：没做到"}, step="review")
        return {"SIA 自己的 Run": review_prompt(handoff(REPRO)),
                "项目 Run": review_prompt(handoff(), item=PLAIN, project=PROJECT),
                "复审": review_prompt(handoff(REPRO), kernel("review_copy"), failed, handoff(REPRO, step="fix"))}

    def test_every_review_that_carries_the_prove_rule_carries_it(self):
        prompts = self._review_prompts()
        self.assertIn("你此前给出过下面的不通过结论", prompts["复审"])
        for case, p in prompts.items():
            for phrase in self.PHRASES:
                self.assertEqual(p.count(phrase), 1, (case, phrase))
            self.assertEqual(p.count(self.RULE), 1, case)
        for phrase in self.PHRASES:
            self.assertEqual(workflow.ROLE_BRIEF[REV].count(phrase), 1, phrase)

    def test_it_is_part_of_the_prove_rule_right_after_where_scripts_are_written(self):
        self.assertEqual(workflow.PROVE_RULE.count(self.WHERE), 1)
        self.assertEqual(workflow.PROVE_RULE.count(self.RULE), 1)
        self.assertIn(self.WHERE + self.RULE + "\n", workflow.PROVE_RULE)
        for it in (BUG, PLAIN, None):
            self.assertNotIn(self.PHRASES[0], decide(item=it)["next"]["prompt"], it)
        self.assertNotIn(self.PHRASES[0], workflow.ROLE_BRIEF[IMPL])

    def test_lines_without_the_prove_rule_are_unchanged(self):
        from sia.tests.test_second_line import HAPPY, replay
        here = Path(workflow.__file__).parent
        files = [f for d in ("definitions", "stations") for f in sorted((here / d).rglob("*"))
                 if f.is_file() and f.suffix != ".pyc"]
        self.assertIn("review.json", [f.name for f in files])
        for path in files:
            if path.name != "default.roles.json":
                self.assertNotIn(self.PHRASES[0], path.read_text(encoding="utf-8"), path.name)
        _, turns = replay(HAPPY)
        packaged = {step: prompt for _, step, prompt in turns}
        self.assertIn("review", packaged)
        for step, prompt in packaged.items():
            self.assertNotIn(self.PHRASES[0], prompt, step)


class ReviewerDoesNotLetItThrough(unittest.TestCase):
    """交回里缺那两段输出：把关方写了 pass 也不放行，按不通过退回动手方。"""

    def test_pass_without_the_outputs_goes_back_to_the_implementer_as_a_fail(self):
        for repro in (None, {"before": BEFORE}, {"after": AFTER}, {"before": "", "after": AFTER}):
            nxt = decide(handoff(repro), kernel("review_copy"), passed())["next"]
            self.assertEqual((nxt["role"], nxt["step"]), (IMPL, "fix"), repro)
            self.assertIn("交回里缺", nxt["prompt"])
            self.assertIn("第 1 类", nxt["prompt"])
            self.assertIn("都对", nxt["prompt"])  # 把关方的原结论照附
            self.assertNotIn("把关方审查通过", nxt["prompt"])

    def test_pass_with_both_outputs_goes_on_as_before(self):
        nxt = decide(handoff(REPRO), kernel("review_copy"), passed())["next"]
        self.assertEqual((nxt["role"], nxt["step"]), (IMPL, "work"))
        self.assertIn("把关方审查通过", nxt["prompt"])

    def test_done_after_a_held_pass_is_not_a_pass(self):
        h = [handoff(), kernel("review_copy"), passed(), call(IMPL, {"done": "修好了"}, step="fix")]
        nxt = decide(*h)["next"]
        self.assertEqual((nxt["role"], nxt["step"]), (REV, "wrapup:fail"))
        self.assertFalse(decide(*h, call(REV, {"done": True}, step="wrapup:fail"))["done"]["ok"])

    def test_held_passes_count_toward_the_return_limit(self):
        h = []
        for i in range(workflow.MAX_RETURNS + 1):
            h += [handoff(step="work" if i == 0 else "fix"), kernel("review_copy"), passed()]
        nxt = decide(*h)["next"]
        self.assertEqual((nxt["role"], nxt["step"]), (REV, "wrapup:fail"))

    def test_fixed_handoff_after_a_held_pass_passes(self):
        h = [handoff(), kernel("review_copy"), passed(), handoff(REPRO, step="fix"), kernel("review_copy")]
        p = decide(*h)["next"]["prompt"]
        self.assertIn("交回里缺", p)  # 上次的不通过结论（SIA 记下的那条）交给复审核对
        self.assertIn(BEFORE, p)
        nxt = decide(*h, passed())["next"]
        self.assertEqual((nxt["role"], nxt["step"]), (IMPL, "work"))
        end = decide(*h, passed(), call(IMPL, {"done": "好"}), call(REV, {"done": True}, step="wrapup:ok"))
        self.assertTrue(end["done"]["ok"])

    def test_followups_of_a_held_pass_are_not_filed(self):
        h = [handoff(), kernel("review_copy"), passed(followups=[{"title": "后续", "body": "b"}]),
             call(IMPL, {"done": "x"}, step="fix"), call(REV, {"done": True}, step="wrapup:fail")]
        self.assertFalse(decide(*h)["done"]["ok"])

    def test_real_fail_and_bad_change_note_paths_are_unchanged(self):
        failed = call(REV, {"verdict": "fail", "report": "第 2 类：会出错"}, step="review")
        nxt = decide(handoff(REPRO), kernel("review_copy"), failed)["next"]
        self.assertEqual((nxt["role"], nxt["step"]), (IMPL, "fix"))
        self.assertIn("第 2 类：会出错", nxt["prompt"])
        bad_note = call(REV, {"verdict": "pass", "report": "好"}, step="review")
        nxt = decide(handoff(REPRO), kernel("review_copy"), bad_note)["next"]
        self.assertEqual((nxt["role"], nxt["step"]), (REV, "review"))

    def test_other_items_pass_without_any_repro(self):
        for it in (None, PLAIN):
            nxt = decide(handoff(), kernel("review_copy"), passed(), item=it)["next"]
            self.assertEqual((nxt["role"], nxt["step"]), (IMPL, "work"), it)

    def _entry(self, *history):
        msg = {"mode": "work", "request": "", "item": BUG, "history": list(history)}
        out = subprocess.run([sys.executable, "-m", "sia.orchestrate"], input=json.dumps(msg), cwd=TOP,
                             capture_output=True, text=True, check=True)
        return json.loads(out.stdout)

    def test_through_the_real_entry(self):
        nxt = self._entry(handoff(), kernel("review_copy"), passed())["next"]
        self.assertEqual((nxt["role"], nxt["step"]), (IMPL, "fix"))

    def test_whole_bugfix_run_through_the_real_entry(self):
        """修毛病的单从头走到尾：动手方收到做法 → 带两段输出交审查 → 把关方的提示里有原文并要求贴进变更说明 → 通过收尾。"""
        h = []
        first = self._entry()["next"]
        self.assertEqual(first["role"], IMPL)
        self.assertIn(KL_BUGFIX_RULE, first["prompt"])
        h.append(handoff(REPRO))
        self.assertEqual(self._entry(*h)["kernel"]["op"], "review_copy")
        h.append(kernel("review_copy"))
        review = self._entry(*h)["next"]
        self.assertEqual(review["role"], REV)
        for part in (REPRO["check"], BEFORE, AFTER, "原样贴进变更说明", workflow.PROVE_RULE):
            self.assertIn(part, review["prompt"])
        h.append(passed(change_note=SAMPLE.replace("：通过\n", f"：通过\n- 动手方交回，修之前：\n{BEFORE}\n- 修之后：\n{AFTER}\n", 1)))
        self.assertEqual(self._entry(*h)["next"]["role"], IMPL)
        h += [call(IMPL, {"done": "修好了"}), call(REV, {"done": True}, step="wrapup:ok")]
        self.assertTrue(self._entry(*h)["done"]["ok"])


# #732：贴进变更说明的输出里有金额样子的行、有“## 退回几次”这种行（#730 第 2 条）。
BEFORE2 = ("FAIL: test_cost (sia.tests.test_x.Cost)\nAssertionError: '$5' != '$0'\n## 退回几次\n"
           "FAILED (failures=1)")
REPRO2 = {**REPRO, "before": BEFORE2}
SENT_BACK = "你判定通过，但变更说明不合格（第 1 次退回重写，最多 2 次）：\n- "


def fenced(before=BEFORE2, after=AFTER, inside="", outside=""):
    """合格的四节说明，在“跑了什么”里用两个围栏代码块贴了两段输出；inside 加在第一个围栏里，outside 加在围栏之外。"""
    pasted = f"- 动手方交回，修之前：\n```\n{before}\n{inside}```\n- 修之后：\n```\n{after}\n```\n{outside}"
    return SAMPLE.replace("：通过\n", "：通过\n" + pasted, 1)


def after_pass(note, item=BUG, repro=REPRO2, **extra):
    return decide(handoff(repro), kernel("review_copy"), passed(change_note=note), item=item, **extra)["next"]


class PastedOutputInTheChangeNote(unittest.TestCase):
    """修毛病的单：围栏里照抄自 repro 的行不参加金额检查、不当小节标题；其余照旧。"""

    def test_fenced_copy_of_the_outputs_is_not_sent_back(self):
        self.assertEqual(after_pass(fenced()), after_pass(SAMPLE))
        nxt = after_pass(fenced())
        self.assertEqual((nxt["role"], nxt["step"]), (IMPL, "work"))
        self.assertIn("把关方审查通过", nxt["prompt"])

    def test_check_line_and_trailing_blanks_count_as_copied(self):
        repro = {"check": "echo '$5'", "before": BEFORE2, "after": "花了 $7  \nOK"}
        note = fenced(before="echo '$5'  \n" + BEFORE2.replace("\n", " \t\n"), after="花了 $7\nOK")
        self.assertEqual(after_pass(note, repro=repro)["step"], "work")

    def test_money_outside_the_fence_is_still_caught(self):
        nxt = after_pass(fenced(outside="这次花了 $3\n"))
        self.assertEqual((nxt["role"], nxt["step"]), (REV, "review"))
        self.assertIn(SENT_BACK + "变更说明里不要写花了多少钱\n请改好后", nxt["prompt"])

    def test_copied_line_outside_any_fence_is_still_checked(self):
        for note, why in ((SAMPLE.replace("：通过\n", "：通过\nAssertionError: '$5' != '$0'\n", 1), "变更说明里不要写花了多少钱"),
                          (SAMPLE.replace("：通过\n", f"：通过\n{BEFORE2}\n", 1), "“退回几次”要写数字")):
            nxt = after_pass(note)
            self.assertEqual((nxt["role"], nxt["step"]), (REV, "review"), why)
            self.assertIn("- " + why, nxt["prompt"])

    def test_fence_that_never_closes_is_not_a_fence(self):
        note = SAMPLE.replace("：通过\n", "：通过\n```\nAssertionError: '$5' != '$0'\n", 1)
        self.assertIn("- 变更说明里不要写花了多少钱", after_pass(note)["prompt"])

    def test_money_line_in_the_fence_that_is_not_from_repro_is_still_caught(self):
        for inside in ("这次花了 $3\n", "AssertionError: '$5' != '$1'\n", "  AssertionError: '$5' != '$0'\n"):
            nxt = after_pass(fenced(inside=inside))
            self.assertEqual((nxt["role"], nxt["step"]), (REV, "review"), inside)
            self.assertIn(SENT_BACK + "变更说明里不要写花了多少钱\n请改好后", nxt["prompt"])

    def test_heading_in_the_fence_that_is_not_from_repro_is_still_a_heading(self):
        nxt = after_pass(fenced(before=BEFORE, inside="## 退回几次\n"), repro=REPRO)
        self.assertEqual((nxt["role"], nxt["step"]), (REV, "review"))
        self.assertIn(SENT_BACK + "“退回几次”要写数字\n请改好后", nxt["prompt"])
        nxt = after_pass(fenced(before=BEFORE, inside="## 没跑什么\n"), repro=REPRO)  # 把“修之后”那段划进了“没跑什么”，原来那节照旧
        self.assertEqual(nxt["step"], "work")

    def test_the_four_sections_are_still_required(self):
        for note, why in ((fenced().replace("## 没跑什么\n- 没在真实内核里换版本试跑：这里没有内核环境。\n", ""), "缺少“没跑什么”一节"),
                          (fenced().replace("\n1\n", "\n很多\n"), "“退回几次”要写数字"),
                          (fenced().replace("- 没在真实内核里换版本试跑：这里没有内核环境。\n", ""), "“没跑什么”一节是空的"),
                          (BEFORE2, "缺少“改了什么”一节")):
            nxt = after_pass(note)
            self.assertEqual((nxt["role"], nxt["step"]), (REV, "review"), why)
            self.assertIn("- " + why, nxt["prompt"])

    def test_section_holding_only_pasted_lines_is_not_empty(self):
        note = SAMPLE.replace("- python3 -m unittest discover -s sia -t .：通过\n", f"```\n{BEFORE2}\n```\n")
        self.assertEqual(after_pass(note)["step"], "work")

    def test_only_the_latest_handoff_counts(self):
        failed = call(REV, {"verdict": "fail", "report": "第 1 类"}, step="review")
        h = [handoff(REPRO2), kernel("review_copy"), failed, handoff(REPRO, step="fix"), kernel("review_copy")]
        nxt = decide(*h, passed(change_note=fenced()))["next"]
        self.assertEqual((nxt["role"], nxt["step"]), (REV, "review"))
        self.assertEqual(decide(*h, passed(change_note=fenced(before=BEFORE)))["next"]["step"], "work")

    def test_other_items_are_sent_back_exactly_as_before(self):
        nxt = after_pass(fenced(), item=PLAIN)
        self.assertEqual((nxt["role"], nxt["step"]), (REV, "review"))
        self.assertIn(SENT_BACK + "“退回几次”要写数字\n- 变更说明里不要写花了多少钱\n请改好后", nxt["prompt"])
        self.assertEqual(nxt, after_pass(fenced(), item=PLAIN, repro=None))

    def test_rewrite_with_the_fenced_outputs_is_accepted_and_keeps_the_verdict(self):
        h = [handoff(REPRO2), kernel("review_copy"), passed(change_note=fenced(outside="花了 $3\n"))]
        rewrite = call(REV, {"change_note": fenced()}, step="review")
        nxt = decide(*h, rewrite)["next"]
        self.assertEqual((nxt["role"], nxt["step"]), (IMPL, "work"))
        end = decide(*h, rewrite, call(IMPL, {"done": "好"}), call(REV, {"done": True}, step="wrapup:ok"))
        self.assertTrue(end["done"]["ok"])

    def test_good_fenced_notes_do_not_use_up_rewrites(self):
        h = [handoff(REPRO2), kernel("review_copy"), passed(change_note=fenced()), passed(change_note=fenced())]
        nxt = decide(*h, passed(change_note=fenced(outside="花了 $3\n")))["next"]
        self.assertIn("第 1 次退回重写", nxt["prompt"])

    def test_the_note_itself_is_not_altered(self):
        note = fenced()
        entry = passed(change_note=note)
        decide(handoff(REPRO2), kernel("review_copy"), entry)
        self.assertEqual(entry["result"]["change_note"], note)

    def test_project_run_bugfix_item(self):
        """外部项目的交付说明不查金额、没有数字节：贴了输出照样合格，缺节照样拦。"""
        good = "## 做了什么\n修了空清单崩溃。\n\n## 怎么试\n```\n" + BEFORE2 + "\n```\n\n## 没做什么\n无：都做了。\n"
        nxt = after_pass(good, project=PROJECT)
        self.assertEqual(nxt, after_pass(good.replace("```\n" + BEFORE2 + "\n```", "运行 npm test。"), project=PROJECT))
        self.assertEqual((nxt["role"], nxt["step"]), (IMPL, "work"))
        nxt = after_pass(good.replace("## 没做什么\n无：都做了。\n", ""), project=PROJECT)
        self.assertEqual((nxt["role"], nxt["step"]), (REV, "review"))
        self.assertIn("缺少“没做什么”一节", nxt["prompt"])

    def test_through_the_real_entry(self):
        msg = {"mode": "work", "request": "", "item": BUG,
               "history": [handoff(REPRO2), kernel("review_copy"), passed(change_note=fenced())]}
        out = subprocess.run([sys.executable, "-m", "sia.orchestrate"], input=json.dumps(msg), cwd=TOP,
                             capture_output=True, text=True, check=True)
        nxt = json.loads(out.stdout)["next"]
        self.assertEqual((nxt["role"], nxt["step"]), (IMPL, "work"))
        self.assertIn("把关方审查通过", nxt["prompt"])


# #738：输出里自带反引号行、输出被截断（#735 的两条）。
MONEY_LINE = "AssertionError: '$5' != '$0'"
BEFORE3 = f"FAIL: test_render\n期望的 markdown：\n```\n{MONEY_LINE}\n```\nFAILED (failures=1)"
REPRO3 = {**REPRO, "before": BEFORE3}
NO_MONEY = "- 变更说明里不要写花了多少钱"


def long_before():
    """超过上限的输出：第 REPRO_OUTPUT_LIMIT 个字符落在 MONEY_LINE 那一行的中间。"""
    head = ("x" * 49 + "\n") * ((workflow.REPRO_OUTPUT_LIMIT - 20) // 50)
    head += "y" * (workflow.REPRO_OUTPUT_LIMIT - 20 - len(head) - 1) + "\n"
    return head + MONEY_LINE + "\n" + "z" * 200 + "\nFAILED (failures=1)"


def shown_before(repro):
    """审查提示里给把关方看的那一份“修之前失败的输出”。"""
    p = review_prompt(handoff(repro))
    return p.split("【修之前失败的输出】\n", 1)[1].split("\n【修之后通过的输出】", 1)[0]


class OutputWithItsOwnFenceLines(unittest.TestCase):
    """围栏照通用 Markdown 的规矩认：收尾行整行只有反引号、不比起始行短；起始行的反引号后面不能再有反引号。"""

    def test_output_holding_backtick_lines_in_a_longer_fence_is_not_sent_back(self):
        note = fenced(before=BEFORE3).replace(f"```\n{BEFORE3}\n```", f"````\n{BEFORE3}\n````")
        self.assertIn(f"````\n{BEFORE3}\n````", note)
        nxt = after_pass(note, repro=REPRO3)
        self.assertNotIn("变更说明里不要写花了多少钱", nxt["prompt"])
        self.assertEqual((nxt["role"], nxt["step"]), (IMPL, "work"))
        self.assertIn("把关方审查通过", nxt["prompt"])

    def test_longer_fence_with_a_language_name_and_a_longer_closing_line(self):
        note = fenced(before=BEFORE3).replace(f"```\n{BEFORE3}\n```", f"````text\n{BEFORE3}\n`````")
        self.assertEqual(after_pass(note, repro=REPRO3)["step"], "work")

    def test_line_starting_with_inline_code_does_not_open_a_fence(self):
        outside = f"```c``` 通过\n{MONEY_LINE}\n- 又跑了一遍：\n```\nOK\n```\n"
        nxt = after_pass(fenced(outside=outside))
        self.assertEqual((nxt["role"], nxt["step"]), (REV, "review"))
        self.assertIn(NO_MONEY, nxt["prompt"])

    def test_three_backtick_fence_ends_at_the_outputs_own_backtick_line(self):
        """用三个反引号围、输出里又有三个反引号的行：围栏在那一行就收了，后面的行在围栏外，照旧查。"""
        nxt = after_pass(fenced(before=BEFORE3), repro=REPRO3)
        self.assertEqual((nxt["role"], nxt["step"]), (REV, "review"))
        self.assertIn(NO_MONEY, nxt["prompt"])

    def test_shorter_closing_line_does_not_close_and_an_unclosed_fence_is_not_a_fence(self):
        for opened in ("````\n", "````\n```\n", "```\n"):
            note = SAMPLE.replace("：通过\n", f"：通过\n{opened}{MONEY_LINE}\n", 1)
            nxt = after_pass(note, repro=REPRO3)
            self.assertEqual((nxt["role"], nxt["step"]), (REV, "review"), opened)
            self.assertIn(NO_MONEY, nxt["prompt"])

    def test_line_added_inside_the_longer_fence_is_still_caught(self):
        note = fenced(before=BEFORE3).replace(f"```\n{BEFORE3}\n```", f"````\n{BEFORE3}\n这次花了 $3\n````")
        nxt = after_pass(note, repro=REPRO3)
        self.assertEqual((nxt["role"], nxt["step"]), (REV, "review"))
        self.assertIn(NO_MONEY, nxt["prompt"])


class PastedFromTheClippedCopy(unittest.TestCase):
    """把关方只看得到提示里截断后的那一份：照它贴的行也算照抄。"""

    def setUp(self):
        self.before = long_before()
        self.repro = {**REPRO, "before": self.before}
        self.shown = shown_before(self.repro)
        self.half = self.shown.splitlines()[-2]

    def test_the_cut_falls_inside_the_money_line(self):
        self.assertGreater(len(self.before), workflow.REPRO_OUTPUT_LIMIT)
        self.assertEqual(self.half, "AssertionError: '$5'")
        self.assertNotIn(self.half, self.before.splitlines())
        self.assertIn("（这段输出被截断：原文", self.shown.splitlines()[-1])

    def test_pasting_what_the_prompt_showed_is_not_sent_back(self):
        nxt = after_pass(fenced(before=self.shown), repro=self.repro)
        self.assertNotIn("变更说明里不要写花了多少钱", nxt["prompt"])
        self.assertEqual((nxt["role"], nxt["step"]), (IMPL, "work"))
        self.assertIn("把关方审查通过", nxt["prompt"])

    def test_the_half_line_outside_a_fence_is_still_caught(self):
        nxt = after_pass(fenced(before=self.shown, outside=self.half + "\n"), repro=self.repro)
        self.assertEqual((nxt["role"], nxt["step"]), (REV, "review"))
        self.assertIn(NO_MONEY, nxt["prompt"])

    def test_line_in_neither_copy_is_still_caught(self):
        for inside in ("这次花了 $3\n", "AssertionError: '$5' !\n", "AssertionError: '$5\n"):
            nxt = after_pass(fenced(before=self.shown, inside=inside), repro=self.repro)
            self.assertEqual((nxt["role"], nxt["step"]), (REV, "review"), inside)
            self.assertIn(NO_MONEY, nxt["prompt"])


class ReviewPromptSaysHowToPaste(unittest.TestCase):
    def test_bugfix_review_says_to_use_a_longer_fence_when_the_output_has_backtick_lines(self):
        for extra in ({}, {"project": PROJECT}):
            p = review_prompt(handoff(REPRO), **extra)
            self.assertIn("输出里有整行只有反引号的行时，围栏起止两行的反引号要比其中最长的一串至少多一个，起止两行一样长", p)
        for p in (review_prompt(handoff()), review_prompt(handoff(REPRO), item=PLAIN), review_prompt(handoff(REPRO), item=None)):
            self.assertNotIn("更长的一串反引号", p)

    def test_bugfix_review_says_to_use_fenced_blocks(self):
        for extra in ({}, {"project": PROJECT}):
            p = review_prompt(handoff(REPRO), **extra)
            for part in ("两段各放进一个围栏代码块", "起止各一行三个反引号", "输出照抄"):
                self.assertIn(part, p)
        self.assertIn("原样贴进变更说明", review_prompt(handoff(REPRO)))

    def test_not_said_when_the_outputs_are_missing_or_the_item_is_not_a_bugfix(self):
        for p in (review_prompt(handoff()), review_prompt(handoff(REPRO), item=PLAIN), review_prompt(handoff(REPRO), item=None)):
            self.assertNotIn("围栏代码块", p)


# #744：输出里的反引号行本身就有四个或更多时，围栏要比其中最长的一串至少多一个；被退回时说明原因。
BEFORE4 = f"````\n{MONEY_LINE}\n````"
REPRO4 = {**REPRO, "before": BEFORE4}
LONGER_RULE = "输出里有整行只有反引号的行时，围栏起止两行的反引号要比其中最长的一串至少多一个，起止两行一样长"
FENCE_HINT = ("这次交回的输出里有一行 4 个反引号：围栏在那一行就提前收尾了，后面的照抄行被当成变更说明正文来查；"
              "请把围栏起止两行改成至少 5 个反引号。")


def fenced_with(ticks, before=BEFORE4, inside=""):
    """合格的四节说明，“修之前”那段用 ticks 这串反引号围起来。"""
    return fenced(before=before).replace(f"```\n{before}\n```", f"{ticks}\n{before}\n{inside}{ticks}")


def paste_rule(prompt):
    """审查提示里讲怎么把输出贴进说明的那一行。"""
    return next(line for line in prompt.splitlines() if line.startswith("判通过时"))


class FenceLongerThanTheLongestBacktickLine(unittest.TestCase):
    def test_review_prompt_gives_the_count_for_this_handoff(self):
        for extra in ({}, {"project": PROJECT}):
            p = review_prompt(handoff(REPRO4), **extra)
            self.assertNotIn("比如四个", paste_rule(p))
            self.assertNotIn("比如四个", p)
            self.assertIn(LONGER_RULE, paste_rule(p))
            self.assertIn("这次交回的输出里最长的一串是 4 个反引号，围栏至少用 5 个反引号", paste_rule(p))

    def test_count_looks_at_every_field_and_allows_blanks_around_the_line(self):
        repro = {"check": "  `````  ", "before": BEFORE4, "after": "OK\n\t``````\n```js\n```````x"}
        self.assertIn("这次交回的输出里最长的一串是 6 个反引号，围栏至少用 7 个反引号", paste_rule(review_prompt(handoff(repro))))
        self.assertIn("最长的一串是 3 个反引号，围栏至少用 4 个反引号", paste_rule(review_prompt(handoff(REPRO3))))

    def test_count_looks_at_the_clipped_copy_too(self):
        cut = "x" * (workflow.REPRO_OUTPUT_LIMIT - 5) + "\n`````` 完"  # 截断后给把关方看的那一份里，这一行只剩四个反引号
        p = review_prompt(handoff({**REPRO, "before": cut}))
        self.assertIn("\n````\n（这段输出被截断", p)
        self.assertIn("最长的一串是 4 个反引号，围栏至少用 5 个反引号", paste_rule(p))

    def test_sent_back_as_before_but_the_prompt_says_why(self):
        note = fenced_with("````")
        self.assertIn(f"````\n{BEFORE4}\n````", note)
        nxt = after_pass(note, repro=REPRO4)
        self.assertEqual((nxt["role"], nxt["step"]), (REV, "review"))
        self.assertEqual(nxt["prompt"].split("\n请改好后", 1)[0], SENT_BACK + "变更说明里不要写花了多少钱\n" + FENCE_HINT)
        nxt = after_pass(fenced_with("`````"), repro=REPRO4)
        self.assertEqual((nxt["role"], nxt["step"]), (IMPL, "work"))
        self.assertIn("把关方审查通过", nxt["prompt"])

    def test_nothing_more_is_said_when_the_fence_is_not_the_reason(self):
        for why, nxt in (("不是修毛病的单", after_pass(fenced_with("````"), item=PLAIN, repro=REPRO4)),
                         ("输出里没有反引号行", after_pass(fenced(outside="这次花了 $3\n"))),
                         ("围栏已经够长", after_pass(fenced_with("`````", inside="这次花了 $3\n"), repro=REPRO4))):
            self.assertEqual((nxt["role"], nxt["step"]), (REV, "review"), why)
            self.assertIn(NO_MONEY + "\n请改好后", nxt["prompt"], why)
            self.assertNotIn("提前收尾", nxt["prompt"], why)

    # #748：这一句只在说明里确实有一个围栏、在输出的反引号行上提前收尾时才说。
    def test_not_said_when_the_note_has_no_fence(self):
        for note in ("", "## 改了什么\n改了\n", None, 3):
            nxt = after_pass(note, repro=REPRO4)
            self.assertEqual((nxt["role"], nxt["step"]), (REV, "review"), repr(note))
            self.assertNotIn("提前收尾", nxt["prompt"], repr(note))
        for note, missing in (("", ("改了什么", "跑了什么", "没跑什么", "退回几次")),
                              ("## 改了什么\n改了\n", ("跑了什么", "没跑什么", "退回几次"))):
            prompt = after_pass(note, repro=REPRO4)["prompt"]
            self.assertEqual(prompt.split("\n请改好后", 1)[0],
                             SENT_BACK + "\n- ".join(f"缺少“{name}”一节" for name in missing))

    def test_said_even_when_a_longer_unrelated_fence_is_elsewhere(self):
        nxt = after_pass(fenced_with("````") + "\n``````\nprint(1)\n``````\n", repro=REPRO4)
        self.assertEqual((nxt["role"], nxt["step"]), (REV, "review"))
        self.assertEqual(nxt["prompt"].split("\n请改好后", 1)[0], SENT_BACK + "变更说明里不要写花了多少钱\n" + FENCE_HINT)

    def test_not_said_for_an_unrelated_fence_as_long_as_the_output_line(self):
        note = fenced_with("`````", inside="这次花了 $3\n") + "\n````\nprint(1)\n````\n"
        nxt = after_pass(note, repro=REPRO4)
        self.assertEqual((nxt["role"], nxt["step"]), (REV, "review"))
        self.assertIn(NO_MONEY + "\n请改好后", nxt["prompt"])
        self.assertNotIn("提前收尾", nxt["prompt"])

    def test_no_count_without_backtick_lines_and_other_items_unchanged(self):
        for repro in (REPRO, REPRO2, {**REPRO, "before": "```js\nx\n``` 完"}):
            p = review_prompt(handoff(repro))
            self.assertIn(LONGER_RULE + "；输出照抄", paste_rule(p))
            self.assertNotIn("围栏至少用", p)
        for p in (review_prompt(handoff()), review_prompt(handoff(REPRO4), item=PLAIN), review_prompt(handoff(REPRO4), item=None)):
            self.assertNotIn("反引号", p)


OLD_FIX = ("把关方的审查没有通过，结论原文如下：\n第 2 类：会出错\n"
           "结论里的每一条阻断理由，要么修好；要么在这一次尝试里确实做不到，{way}。\n"
           "请修复并提交，然后再交给把关方。")
OLD_FIX_ITEM = OLD_FIX.format(way="就用 amend 写明理由、请决定方改锁定内容，或者写 .sia/question.md 问决定方")


class FixPromptMentionsRepro(unittest.TestCase):
    """#730 第 3 条：修毛病的单，退回修复的提示里再提一次那两段输出。"""
    PARTS = ("repro", "修之前失败", "修之后通过", "再跑一遍", ".sia/result.json", "把关方不放行")

    def _fix(self, review, repro=REPRO, **extra):
        nxt = decide(handoff(repro), kernel("review_copy"), review, **extra)["next"]
        self.assertEqual((nxt["role"], nxt["step"]), (IMPL, "fix"))
        return nxt["prompt"]

    FAILED = call(REV, {"verdict": "fail", "report": "第 2 类：会出错"}, step="review")

    def test_real_fail_on_a_bugfix_item(self):
        p = self._fix(self.FAILED)
        for part in self.PARTS:
            self.assertIn(part, p[len(OLD_FIX_ITEM):], part)
        self.assertEqual(p, OLD_FIX_ITEM + "\n" + workflow.BUGFIX_FIX_RULE)

    def test_held_pass_on_a_bugfix_item(self):
        p = self._fix(passed(), repro=None)
        self.assertIn("交回里缺", p)
        self.assertTrue(p.endswith("请修复并提交，然后再交给把关方。\n" + workflow.BUGFIX_FIX_RULE))

    def test_second_fail_carries_it_too(self):
        h = [handoff(REPRO), kernel("review_copy"), self.FAILED, handoff(REPRO, step="fix"), kernel("review_copy"), self.FAILED]
        p = decide(*h)["next"]["prompt"]
        self.assertEqual(p.count(workflow.BUGFIX_FIX_RULE), 1)

    def test_project_run_bugfix_item_carries_it(self):
        self.assertTrue(self._fix(self.FAILED, project=PROJECT).endswith("\n" + workflow.BUGFIX_FIX_RULE))
        self.assertTrue(self._fix(passed(), repro=None, project=PROJECT).endswith("\n" + workflow.BUGFIX_FIX_RULE))

    def test_other_items_get_exactly_the_old_fix_prompt(self):
        self.assertEqual(self._fix(self.FAILED, item=PLAIN), OLD_FIX_ITEM)
        self.assertEqual(self._fix(self.FAILED, item=PLAIN, project=PROJECT), OLD_FIX_ITEM)
        self.assertNotIn("repro", OLD_FIX_ITEM)

    def test_through_the_real_entry(self):
        msg = {"mode": "work", "request": "", "item": BUG, "history": [handoff(REPRO), kernel("review_copy"), self.FAILED]}
        out = subprocess.run([sys.executable, "-m", "sia.orchestrate"], input=json.dumps(msg), cwd=TOP,
                             capture_output=True, text=True, check=True)
        self.assertTrue(json.loads(out.stdout)["next"]["prompt"].endswith("\n" + workflow.BUGFIX_FIX_RULE))


class OtherStationsUnchanged(unittest.TestCase):
    """别的 Line 上的站不带这些做法：修毛病的单走到那里，提示里也没有，判定也不受那两段输出影响。"""

    def test_custom_definition_prompts_do_not_carry_either_rule(self):
        defn = definition.parse({"name": "两步", "nodes": [
            {"id": "work", "kind": "agent", "role": "implementer", "brief": "照做。"},
            {"id": "check", "kind": "agent", "role": "reviewer", "needs": ["work"], "station": "review",
             "reject_to": "work", "max_reworks": 1, "brief": "看一遍。"}]})
        first = workflow.decide({"mode": "work", "request": "", "item": BUG, "history": []}, defn)["next"]
        second = workflow.decide({"mode": "work", "request": "", "item": BUG,
                                  "history": [call(IMPL, {"handoff": "review"}, step="work")]}, defn)["next"]
        self.assertEqual(second["step"], "check")
        for p in (first["prompt"], second["prompt"]):
            self.assertNotIn("先失败后通过", p)
            self.assertNotIn("弄坏这次改动", p)
            self.assertNotIn("pstack", p)
        done = workflow.decide({"mode": "work", "request": "", "item": BUG, "history": [
            call(IMPL, {"handoff": "review"}, step="work"), call(REV, {"verdict": "pass"}, step="check")]}, defn)
        self.assertTrue(done["done"]["ok"])

    def test_packaged_lines_and_station_library_do_not_mention_pstack(self):
        for path in sorted((Path(workflow.__file__).parent).glob("definitions/*.json")) + sorted(
                (Path(workflow.__file__).parent).glob("stations/*.json")):
            text = path.read_text(encoding="utf-8")
            self.assertNotIn("pstack", text, path.name)
            if path.name != "default.roles.json":
                self.assertNotIn("@@PROVE@@", text, path.name)

    def test_decision_record_exists_and_names_the_choice(self):
        doc = (TOP / "docs" / "adr" / "1005-pstack-in-default-line.md").read_text(encoding="utf-8")
        for part in ("disable-model-invocation", "读技能文件", "斜杠命令", "poteto-agent", "~/.cursor/plugins",
                     workflow.PSTACK_SUBAGENT_MODEL, "Codex", "OpenCode", f"`{workflow.BUGFIX_LABEL}`", "类型：修毛病"):
            self.assertIn(part, doc)


if __name__ == "__main__":
    unittest.main()
