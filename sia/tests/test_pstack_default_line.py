"""默认 Line 上修毛病的单（ADR-1005）：动手方交回时带 repro（check、before、after），SIA 怎么用它。

- 把关方的说明里附上最近一次交回的 repro（太长的截断），缺哪段就写明按不通过判；
- 交回里缺那两段输出时，把关方判的 pass 不作数，按不通过退回动手方，并计入退回次数；
- 退回修复的那一轮提醒动手方再带 repro；
- 变更说明里照抄进围栏的 repro 行不当说明正文查（金额、小节标题）；围栏照通用 Markdown 认；
  围栏在输出自带的反引号行上提前收尾时，退回重写的提示里说出原因和改法；
- pstack 的 interrogate 做法（PROVE_RULE）只在角色说明里，默认 Line 的说明、别的 Line、Line 包都不带它。

默认 Line 各条说明的原文在 test_kickoff.py 里逐字查，这里只查上面这些行为。
这里的单不带 kernel-line 标签：那个标签只给 SIA 自己对象下动手方的第一条说明多加一段（kickoff.BUILDER_KERNEL_LINE），
上面这些行为不看它。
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
BUG = {"number": 9, "title": "空清单崩溃", "body": BODY, "labels": [{"name": "bug"}]}
PLAIN = {"number": 9, "title": "空清单崩溃", "body": BODY, "labels": [{"name": "p1"}]}
BEFORE = "FAIL: test_empty_list (sia.tests.test_x.Versions)\nIndexError: list index out of range\nFAILED (errors=1)"
AFTER = "Ran 1 test in 0.001s\n\nOK"
REPRO = {"check": "python3 -m unittest sia.tests.test_x", "before": BEFORE, "after": AFTER}
PROJECT = {"name": "front", "repo": "someone/sia-front", "branch": "main",
           "check": ["npm", "test"], "check_text": "npm test", "empty": False}

PASS = 'The reviewer passed the change. Write {"done": "<one paragraph>"}.'
FIX_REPRO = '\nThis is a bug fix: put "repro" (check, before, after) in the handoff again.'
SHOWN = "The builder's repro: "
RERUN = ". Rerun the check on start and on HEAD."
REPRO_LINE = SHOWN + json.dumps(REPRO, ensure_ascii=False) + RERUN


def held(keys: str) -> str:
    """SIA 把缺 repro 的 pass 改记成的不通过结论的开头。"""
    return f'Fail (reason 1): this Order is a bug fix and the handoff had no "{keys}" in "repro".'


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
                   {**PLAIN, "body": "  类型: 修毛病  "}, {**PLAIN, "body": "背景\nType: fix\n验收：……"},
                   {**PLAIN, "body": "  Type: fix  "}, {**PLAIN, "body": "type: FIX"}, {**PLAIN, "body": "TYPE: Fix"},
                   {**PLAIN, "body": "Type: fix\n"}, {**PLAIN, "body": "Type：fix"}, {**PLAIN, "body": "type:FIX"}):
            self.assertTrue(workflow.is_bugfix(it), it)

    def test_other_items_are_not(self):
        for it in (None, PLAIN, {**PLAIN, "labels": None}, {**PLAIN, "labels": "bug"}, {"number": 1, "title": "t"},
                   {**PLAIN, "body": "这句话里提到 类型：修毛病 但不是单独一行"},
                   {**PLAIN, "body": "这句话里提到 Type: fix 但不是单独一行"},
                   {**PLAIN, "body": "Type: fix something on this line"},
                   {**PLAIN, "body": "This is a Type: fix Order"},
                   {**PLAIN, "body": "Type: fixture"},
                   {**PLAIN, "labels": ["bugfix"]}):
            self.assertFalse(workflow.is_bugfix(it), it)


class PstackPointers(unittest.TestCase):
    """不靠斜杠命令，不靠 poteto-agent 文件里的 Cursor 模型名和 ~/.cursor/plugins。"""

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

    def test_implementer_role_text_does_not_mention_pstack(self):
        self.assertNotIn(workflow.PSTACK, workflow.ROLE_BRIEF[IMPL])

    def test_the_prove_rule_says_how_to_read_the_files_and_that_it_is_optional(self):
        for f in ("skills/interrogate/SKILL.md", "docs/harness/claude-code.md"):
            self.assertIn(f"<pstack>/{f}", workflow.PROVE_RULE)
        for part in ("disable-model-invocation", "Skill 工具调不了", "用 Read 直接读文件", "Base directory for this skill",
                     "/vendor/pstack", "Codex、OpenCode", "不要为此停下来"):
            self.assertIn(part, workflow.PROVE_RULE)

    def test_subagents_get_an_explicit_type_model_and_path(self):
        self.assertIn(workflow.PSTACK_SUBAGENT_MODEL, ("opus", "sonnet", "haiku", "fable"))  # Agent 工具认的值，不是 Cursor 的模型名
        text = workflow.PROVE_RULE
        self.assertIn(f"subagent_type 写 {workflow.PSTACK_SUBAGENT_TYPE}", text)
        self.assertIn(f"model 明写 {workflow.PSTACK_SUBAGENT_MODEL}", text)
        self.assertIn("技能文件的绝对路径", text)
        self.assertIn("不用 pstack:poteto-agent", text)
        self.assertNotRegex(text, r"claude-(opus|fable|sonnet)-\d")

    def test_no_absolute_kernel_path_is_written_into_the_prove_rule(self):
        self.assertNotRegex(workflow.PROVE_RULE, r"/Users/|/home/|kernels/")


class ReviewerPrompt(unittest.TestCase):
    def test_bugfix_review_is_told_what_is_missing(self):
        for repro, missing in ((None, "before and after"), ({"before": BEFORE}, "after"),
                               ({"before": "  ", "after": AFTER}, "before"), ("跑过了", "before and after"),
                               ({"before": 1, "after": ["ok"]}, "before and after")):
            p = review_prompt(handoff(repro))
            self.assertIn(f"({missing} missing: fail for it, reason 1){RERUN}", p, repro)

    def test_latest_handoff_is_the_one_that_counts(self):
        failed = call(REV, {"verdict": "fail", "report": "第 1 类"}, step="review")
        p = review_prompt(handoff(REPRO), kernel("review_copy"), failed, handoff(step="fix"))
        self.assertIn(SHOWN + '{"check": "(missing)", "before": "(missing)", "after": "(missing)"} '
                      "(before and after missing: fail for it, reason 1)", p)
        self.assertNotIn(REPRO["check"], p)

    def test_long_output_is_clipped_with_a_note(self):
        long = "x" * (workflow.REPRO_OUTPUT_LIMIT + 50)
        p = review_prompt(handoff({**REPRO, "before": long}))
        self.assertNotIn(long, p)
        self.assertIn(f"(clipped: the output is {len(long)} characters, this is the first {workflow.REPRO_OUTPUT_LIMIT})", p)

    def test_other_items_review_has_no_repro(self):
        for it in (None, PLAIN):
            p = review_prompt(handoff(REPRO), item=it)
            self.assertNotIn(SHOWN, p)
            self.assertNotIn(REPRO["check"], p)


class FollowupCarriesItsScript(unittest.TestCase):
    """后续单要自己带上复现脚本的全文，不能只写把关区里的路径：下一次 Run 读不到把关区。这句话在 PROVE_RULE 里。"""
    RULE = ("A follow-up must stand on its own: the next Run cannot read your review area. "
            "When a follow-up relies on a script you wrote, paste the script's full text into that follow-up's body "
            "as a fenced code block and say how to run it; do not give only a path. "
            "If the script is longer than 60 lines, paste the part that shows the fault and say what was left out.")
    PHRASES = ("A follow-up must stand on its own", "paste the script's full text into that follow-up's body",
               "do not give only a path", "longer than 60 lines", "say what was left out")
    WHERE = "复现用的脚本写在把关区根目录（审查副本之外）。"

    def test_it_is_part_of_the_prove_rule_right_after_where_scripts_are_written(self):
        self.assertEqual(workflow.PROVE_RULE.count(self.WHERE), 1)
        self.assertEqual(workflow.PROVE_RULE.count(self.RULE), 1)
        self.assertIn(self.WHERE + self.RULE + "\n", workflow.PROVE_RULE)
        for it in (BUG, PLAIN, None):
            self.assertNotIn(self.PHRASES[0], decide(item=it)["next"]["prompt"], it)
        self.assertNotIn(self.PHRASES[0], workflow.ROLE_BRIEF[IMPL])

    def test_lines_without_the_prove_rule_do_not_carry_it(self):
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
        for repro, keys in ((None, "before and after"), ({"before": BEFORE}, "after"), ({"after": AFTER}, "before"),
                            ({"before": "", "after": AFTER}, "before")):
            nxt = decide(handoff(repro), kernel("review_copy"), passed())["next"]
            self.assertEqual((nxt["role"], nxt["step"]), (IMPL, "fix"), repro)
            self.assertIn(held(keys), nxt["prompt"])
            self.assertIn("Its report: 都对)", nxt["prompt"])  # 把关方的原结论照附
            self.assertNotIn(PASS, nxt["prompt"])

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
        self.assertIn("Your earlier fail reports:\n[1]\n" + held("before and after"), p)  # SIA 记下的那条交给复审核对
        self.assertIn(REPRO_LINE, p)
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
        """修毛病的单从头走到尾：动手方被要求带 repro → 带两段输出交审查 → 把关方的说明里有这份 repro → 通过收尾。"""
        h = []
        first = self._entry()["next"]
        self.assertEqual(first["role"], IMPL)
        self.assertIn('Also put "repro": {"check": "<command>", "before": "<failing output>", "after": "<passing output>"} '
                      "in the handoff, verbatim; the reviewer reruns the check.", first["prompt"])
        h.append(handoff(REPRO))
        self.assertEqual(self._entry(*h)["kernel"]["op"], "review_copy")
        h.append(kernel("review_copy"))
        review = self._entry(*h)["next"]
        self.assertEqual(review["role"], REV)
        self.assertIn(REPRO_LINE, review["prompt"])
        h.append(passed(change_note=SAMPLE.replace("：通过\n", f"：通过\n- 动手方交回，修之前：\n{BEFORE}\n- 修之后：\n{AFTER}\n", 1)))
        self.assertEqual(self._entry(*h)["next"]["role"], IMPL)
        h += [call(IMPL, {"done": "修好了"}), call(REV, {"done": True}, step="wrapup:ok")]
        self.assertTrue(self._entry(*h)["done"]["ok"])


# 贴进变更说明的输出里有金额样子的行、有“## 退回几次”这种行：照抄进围栏时不该被当成说明正文。
BEFORE2 = ("FAIL: test_cost (sia.tests.test_x.Cost)\nAssertionError: '$5' != '$0'\n## 退回几次\n"
           "FAILED (failures=1)")
REPRO2 = {**REPRO, "before": BEFORE2}
SENT_BACK = "You passed the change, but the change note is not acceptable (rewrite 1 of at most 2):\n- "
END = "\nRewrite change-note.md here"
COST = "the change note must not say what anything cost"
RETURNS_NUMBER = '"Returns" must start with a number'
NOT_RUN_SECTION = "## 没跑什么\n- 没在真实内核里换版本试跑：这里没有内核环境。\n"


def fenced(before=BEFORE2, after=AFTER, inside="", outside=""):
    """合格的四节说明，在“跑了什么”里用两个围栏代码块贴了两段输出；inside 加在第一个围栏里，outside 加在围栏之外。"""
    pasted = f"- 动手方交回，修之前：\n```\n{before}\n{inside}```\n- 修之后：\n```\n{after}\n```\n{outside}"
    return SAMPLE.replace("：通过\n", "：通过\n" + pasted, 1)


def after_pass(note, item=BUG, repro=REPRO2, **extra):
    return decide(handoff(repro), kernel("review_copy"), passed(change_note=note), item=item, **extra)["next"]


def sent_back(nxt) -> str:
    """退回重写的提示里，列出不合格原因（和围栏提示）的那一段。"""
    return nxt["prompt"].split(END, 1)[0]


class PastedOutputInTheChangeNote(unittest.TestCase):
    """修毛病的单：围栏里照抄自 repro 的行不参加金额检查、不当小节标题；其余照查。"""

    def test_fenced_copy_of_the_outputs_is_not_sent_back(self):
        self.assertEqual(after_pass(fenced()), after_pass(SAMPLE))
        nxt = after_pass(fenced())
        self.assertEqual((nxt["role"], nxt["step"]), (IMPL, "work"))
        self.assertEqual(nxt["prompt"], PASS)

    def test_check_line_and_trailing_blanks_count_as_copied(self):
        repro = {"check": "echo '$5'", "before": BEFORE2, "after": "花了 $7  \nOK"}
        note = fenced(before="echo '$5'  \n" + BEFORE2.replace("\n", " \t\n"), after="花了 $7\nOK")
        self.assertEqual(after_pass(note, repro=repro)["step"], "work")

    def test_money_outside_the_fence_is_still_caught(self):
        nxt = after_pass(fenced(outside="这次花了 $3\n"))
        self.assertEqual((nxt["role"], nxt["step"]), (REV, "review"))
        self.assertEqual(sent_back(nxt), SENT_BACK + COST)

    def test_copied_line_outside_any_fence_is_still_checked(self):
        for note, why in ((SAMPLE.replace("：通过\n", "：通过\nAssertionError: '$5' != '$0'\n", 1), COST),
                          (SAMPLE.replace("：通过\n", f"：通过\n{BEFORE2}\n", 1), RETURNS_NUMBER)):
            nxt = after_pass(note)
            self.assertEqual((nxt["role"], nxt["step"]), (REV, "review"), why)
            self.assertIn("- " + why, nxt["prompt"])

    def test_fence_that_never_closes_is_not_a_fence(self):
        note = SAMPLE.replace("：通过\n", "：通过\n```\nAssertionError: '$5' != '$0'\n", 1)
        self.assertIn("- " + COST, after_pass(note)["prompt"])

    def test_money_line_in_the_fence_that_is_not_from_repro_is_still_caught(self):
        for inside in ("这次花了 $3\n", "AssertionError: '$5' != '$1'\n", "  AssertionError: '$5' != '$0'\n"):
            nxt = after_pass(fenced(inside=inside))
            self.assertEqual((nxt["role"], nxt["step"]), (REV, "review"), inside)
            self.assertEqual(sent_back(nxt), SENT_BACK + COST, inside)

    def test_heading_in_the_fence_that_is_not_from_repro_is_still_a_heading(self):
        nxt = after_pass(fenced(before=BEFORE, inside="## 退回几次\n"), repro=REPRO)
        self.assertEqual((nxt["role"], nxt["step"]), (REV, "review"))
        self.assertEqual(sent_back(nxt), SENT_BACK + RETURNS_NUMBER)
        nxt = after_pass(fenced(before=BEFORE, inside="## 没跑什么\n"), repro=REPRO)  # 把“修之后”那段划进了“没跑什么”，原来那节照旧
        self.assertEqual(nxt["step"], "work")

    def test_the_four_sections_are_still_required(self):
        for note, why in ((fenced().replace(NOT_RUN_SECTION, ""), 'section "What did not run" is missing'),
                          (fenced().replace("\n1\n", "\n很多\n"), RETURNS_NUMBER),
                          (fenced().replace("- 没在真实内核里换版本试跑：这里没有内核环境。\n", ""),
                           'section "What did not run" is empty'),
                          (BEFORE2, 'section "What changed" is missing')):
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

    def test_other_items_check_the_pasted_lines_as_written(self):
        nxt = after_pass(fenced(), item=PLAIN)
        self.assertEqual((nxt["role"], nxt["step"]), (REV, "review"))
        self.assertEqual(sent_back(nxt), SENT_BACK + RETURNS_NUMBER + "\n- " + COST)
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
        self.assertIn("(rewrite 1 of at most 2)", nxt["prompt"])

    def test_the_note_itself_is_not_altered(self):
        note = fenced()
        entry = passed(change_note=note)
        decide(handoff(REPRO2), kernel("review_copy"), entry)
        self.assertEqual(entry["result"]["change_note"], note)

    def test_project_run_bugfix_item(self):
        """项目的单查同样的四节说明：照抄进围栏的输出照样不当正文查，缺节照样拦。"""
        nxt = after_pass(fenced(), project=PROJECT)
        self.assertEqual((nxt["role"], nxt["step"]), (IMPL, "work"))
        self.assertEqual(nxt["prompt"], PASS)
        nxt = after_pass(fenced().replace(NOT_RUN_SECTION, ""), project=PROJECT)
        self.assertEqual((nxt["role"], nxt["step"]), (REV, "review"))
        self.assertEqual(sent_back(nxt), SENT_BACK + 'section "What did not run" is missing')

    def test_through_the_real_entry(self):
        msg = {"mode": "work", "request": "", "item": BUG,
               "history": [handoff(REPRO2), kernel("review_copy"), passed(change_note=fenced())]}
        out = subprocess.run([sys.executable, "-m", "sia.orchestrate"], input=json.dumps(msg), cwd=TOP,
                             capture_output=True, text=True, check=True)
        nxt = json.loads(out.stdout)["next"]
        self.assertEqual((nxt["role"], nxt["step"]), (IMPL, "work"))
        self.assertEqual(nxt["prompt"], PASS)


# 输出里自带反引号行、输出被截断。
MONEY_LINE = "AssertionError: '$5' != '$0'"
BEFORE3 = f"FAIL: test_render\n期望的 markdown：\n```\n{MONEY_LINE}\n```\nFAILED (failures=1)"
REPRO3 = {**REPRO, "before": BEFORE3}
NO_MONEY = "- " + COST


def long_before():
    """超过上限的输出：第 REPRO_OUTPUT_LIMIT 个字符落在 MONEY_LINE 那一行的中间。"""
    head = ("x" * 49 + "\n") * ((workflow.REPRO_OUTPUT_LIMIT - 20) // 50)
    head += "y" * (workflow.REPRO_OUTPUT_LIMIT - 20 - len(head) - 1) + "\n"
    return head + MONEY_LINE + "\n" + "z" * 200 + "\nFAILED (failures=1)"


def shown_before(repro):
    """把关方的说明里给出的那一份“修之前”的输出（截断后的），从说明里的 JSON 读回来。"""
    p = review_prompt(handoff(repro))
    return json.JSONDecoder().raw_decode(p[p.index(SHOWN) + len(SHOWN):])[0]["before"]


class OutputWithItsOwnFenceLines(unittest.TestCase):
    """围栏照通用 Markdown 的规矩认：收尾行整行只有反引号、不比起始行短；起始行的反引号后面不能再有反引号。"""

    def test_output_holding_backtick_lines_in_a_longer_fence_is_not_sent_back(self):
        note = fenced(before=BEFORE3).replace(f"```\n{BEFORE3}\n```", f"````\n{BEFORE3}\n````")
        self.assertIn(f"````\n{BEFORE3}\n````", note)
        nxt = after_pass(note, repro=REPRO3)
        self.assertEqual((nxt["role"], nxt["step"]), (IMPL, "work"))
        self.assertEqual(nxt["prompt"], PASS)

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
    """把关方只看得到说明里截断后的那一份：照它贴的行也算照抄。"""

    def setUp(self):
        self.before = long_before()
        self.repro = {**REPRO, "before": self.before}
        self.shown = shown_before(self.repro)
        self.half = self.shown.splitlines()[-2]

    def test_the_cut_falls_inside_the_money_line(self):
        self.assertGreater(len(self.before), workflow.REPRO_OUTPUT_LIMIT)
        self.assertEqual(self.half, "AssertionError: '$5'")
        self.assertNotIn(self.half, self.before.splitlines())
        self.assertIn("(clipped: the output is", self.shown.splitlines()[-1])

    def test_pasting_what_the_prompt_showed_is_not_sent_back(self):
        nxt = after_pass(fenced(before=self.shown), repro=self.repro)
        self.assertEqual((nxt["role"], nxt["step"]), (IMPL, "work"))
        self.assertEqual(nxt["prompt"], PASS)

    def test_the_half_line_outside_a_fence_is_still_caught(self):
        nxt = after_pass(fenced(before=self.shown, outside=self.half + "\n"), repro=self.repro)
        self.assertEqual((nxt["role"], nxt["step"]), (REV, "review"))
        self.assertIn(NO_MONEY, nxt["prompt"])

    def test_line_in_neither_copy_is_still_caught(self):
        for inside in ("这次花了 $3\n", "AssertionError: '$5' !\n", "AssertionError: '$5\n"):
            nxt = after_pass(fenced(before=self.shown, inside=inside), repro=self.repro)
            self.assertEqual((nxt["role"], nxt["step"]), (REV, "review"), inside)
            self.assertIn(NO_MONEY, nxt["prompt"])


# 输出里的反引号行本身就有四个或更多时，围栏要比其中最长的一串至少多一个；被退回时说明原因。
BEFORE4 = f"````\n{MONEY_LINE}\n````"
REPRO4 = {**REPRO, "before": BEFORE4}


def fence_hint(n: int) -> str:
    return (f"\nThe builder's output has a line of {n} backticks, which closed your fence early; "
            f"open and close that fence with at least {n + 1} backticks.")


def fenced_with(ticks, before=BEFORE4, inside=""):
    """合格的四节说明，“修之前”那段用 ticks 这串反引号围起来。"""
    return fenced(before=before).replace(f"```\n{before}\n```", f"{ticks}\n{before}\n{inside}{ticks}")


class FenceLongerThanTheLongestBacktickLine(unittest.TestCase):
    def test_sent_back_as_before_but_the_prompt_says_why(self):
        note = fenced_with("````")
        self.assertIn(f"````\n{BEFORE4}\n````", note)
        nxt = after_pass(note, repro=REPRO4)
        self.assertEqual((nxt["role"], nxt["step"]), (REV, "review"))
        self.assertEqual(sent_back(nxt), SENT_BACK + COST + fence_hint(4))
        nxt = after_pass(fenced_with("`````"), repro=REPRO4)
        self.assertEqual((nxt["role"], nxt["step"]), (IMPL, "work"))
        self.assertEqual(nxt["prompt"], PASS)

    def test_count_looks_at_every_field_and_allows_blanks_around_the_line(self):
        repro = {"check": "  `````  ", "before": BEFORE4, "after": "OK\n\t``````\n```js\n```````x"}
        self.assertEqual(sent_back(after_pass(fenced_with("````"), repro=repro)), SENT_BACK + COST + fence_hint(6))
        self.assertEqual(sent_back(after_pass(fenced(before=BEFORE3), repro=REPRO3)), SENT_BACK + COST + fence_hint(3))

    def test_count_looks_at_the_clipped_copy_too(self):
        cut = "x" * (workflow.REPRO_OUTPUT_LIMIT - 5) + "\n`````` 完"  # 截断后给把关方看的那一份里，这一行只剩四个反引号
        repro = {**REPRO, "before": cut}
        shown = shown_before(repro)
        self.assertIn("\n````\n(clipped: the output is", shown)
        nxt = after_pass(fenced_with("````", before=shown, inside=MONEY_LINE + "\n"), repro=repro)
        self.assertEqual(sent_back(nxt), SENT_BACK + COST + fence_hint(4))

    def test_nothing_more_is_said_when_the_fence_is_not_the_reason(self):
        for why, nxt in (("不是修毛病的单", after_pass(fenced_with("````"), item=PLAIN, repro=REPRO4)),
                         ("输出里没有反引号行", after_pass(fenced(outside="这次花了 $3\n"))),
                         ("围栏已经够长", after_pass(fenced_with("`````", inside="这次花了 $3\n"), repro=REPRO4))):
            self.assertEqual((nxt["role"], nxt["step"]), (REV, "review"), why)
            self.assertIn(NO_MONEY + END, nxt["prompt"], why)
            self.assertNotIn("closed your fence early", nxt["prompt"], why)

    def test_not_said_when_the_note_has_no_fence(self):
        for note in ("", "## 改了什么\n改了\n", None, 3):
            nxt = after_pass(note, repro=REPRO4)
            self.assertEqual((nxt["role"], nxt["step"]), (REV, "review"), repr(note))
            self.assertNotIn("closed your fence early", nxt["prompt"], repr(note))
        for note, missing in (("", ("What changed", "What ran", "What did not run", "Returns")),
                              ("## 改了什么\n改了\n", ("What ran", "What did not run", "Returns"))):
            nxt = after_pass(note, repro=REPRO4)
            self.assertEqual(sent_back(nxt), SENT_BACK + "\n- ".join(f'section "{name}" is missing' for name in missing))

    def test_said_even_when_a_longer_unrelated_fence_is_elsewhere(self):
        nxt = after_pass(fenced_with("````") + "\n``````\nprint(1)\n``````\n", repro=REPRO4)
        self.assertEqual((nxt["role"], nxt["step"]), (REV, "review"))
        self.assertEqual(sent_back(nxt), SENT_BACK + COST + fence_hint(4))

    def test_not_said_for_an_unrelated_fence_as_long_as_the_output_line(self):
        note = fenced_with("`````", inside="这次花了 $3\n") + "\n````\nprint(1)\n````\n"
        nxt = after_pass(note, repro=REPRO4)
        self.assertEqual((nxt["role"], nxt["step"]), (REV, "review"))
        self.assertIn(NO_MONEY + END, nxt["prompt"])
        self.assertNotIn("closed your fence early", nxt["prompt"])


class FixPromptMentionsRepro(unittest.TestCase):
    """修毛病的单：退回修复的那一轮提醒动手方再带 repro。"""
    FAILED = call(REV, {"verdict": "fail", "report": "第 2 类：会出错"}, step="review")

    def _fix(self, review, repro=REPRO, **extra):
        nxt = decide(handoff(repro), kernel("review_copy"), review, **extra)["next"]
        self.assertEqual((nxt["role"], nxt["step"]), (IMPL, "fix"))
        return nxt["prompt"]

    def test_held_pass_on_a_bugfix_item(self):
        p = self._fix(passed(), repro=None)
        self.assertTrue(p.startswith("The reviewer failed the change. Report:\n" + held("before and after")), p)
        self.assertTrue(p.endswith("hand off again." + FIX_REPRO), p)

    def test_second_fail_carries_it_too(self):
        h = [handoff(REPRO), kernel("review_copy"), self.FAILED, handoff(REPRO, step="fix"), kernel("review_copy"), self.FAILED]
        p = decide(*h)["next"]["prompt"]
        self.assertIn("what did both assume?", p)
        self.assertEqual(p.count(FIX_REPRO), 1)
        self.assertTrue(p.endswith(FIX_REPRO))

    def test_project_run_bugfix_item_carries_it(self):
        self.assertTrue(self._fix(self.FAILED, project=PROJECT).endswith(FIX_REPRO))
        self.assertTrue(self._fix(passed(), repro=None, project=PROJECT).endswith(FIX_REPRO))

    def test_through_the_real_entry(self):
        msg = {"mode": "work", "request": "", "item": BUG, "history": [handoff(REPRO), kernel("review_copy"), self.FAILED]}
        out = subprocess.run([sys.executable, "-m", "sia.orchestrate"], input=json.dumps(msg), cwd=TOP,
                             capture_output=True, text=True, check=True)
        self.assertTrue(json.loads(out.stdout)["next"]["prompt"].endswith(FIX_REPRO))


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
            self.assertNotIn("repro", p)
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
        for part in ("disable-model-invocation", "read the skill files", "slash command", "poteto-agent",
                     "~/.cursor/plugins", workflow.PSTACK_SUBAGENT_MODEL, "Codex", "OpenCode",
                     f"`{workflow.BUGFIX_LABEL}`", "类型：修毛病", "Type: fix"):
            self.assertIn(part, doc)

    def test_triage_labels_names_the_english_line_beside_the_chinese_one(self):
        doc = (TOP / "docs" / "agents" / "triage-labels.md").read_text(encoding="utf-8")
        for part in (f"`{workflow.BUGFIX_LABEL}`", "类型：修毛病", "Type: fix"):
            self.assertIn(part, doc)


if __name__ == "__main__":
    unittest.main()
