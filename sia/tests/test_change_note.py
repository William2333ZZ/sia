"""变更说明固定格式的检查（工作项 #49）：模板各节齐全，样例通过，缺“没跑什么”的样例不通过。"""

import tempfile
import unittest
from pathlib import Path

from sia import change_note

SAMPLE = """\
## 改了什么
给 sia versions 加了按工作项汇总的数据来源。

## 跑了什么
- python3 -m unittest discover -s sia -t .：通过

## 没跑什么
- 没在真实内核里换版本试跑：这里没有内核环境。

## 退回几次
1
"""


class ChangeNoteFormat(unittest.TestCase):
    def test_heading_with_inline_summary_counts_as_section(self):
        text = "## 改了什么：加了检查\n正文\n## 跑了什么\na\n## 没跑什么\nb\n## 退回几次\n0"
        self.assertEqual(change_note.problems(text), [])
        self.assertEqual(change_note.parse(text)["改了什么"], "加了检查\n正文")

    def test_heading_with_inline_summary_and_no_body_is_not_empty(self):
        text = "## 改了什么：加了检查\n## 跑了什么\na\n## 没跑什么\nb\n## 退回几次\n0"
        self.assertNotIn("“改了什么”一节是空的", change_note.problems(text))

    def test_what_heading_variants_count_as_section(self):
        rest = "\n## 跑了什么\na\n## 没跑什么\nb\n## 退回几次\n0"
        for head in ("改了什么？", "改了什么?", "改了什么（简要）：加了检查", "改了什么 (简要)", "改了什么（简要）"):
            text = "## " + head + "\n正文" + rest
            self.assertEqual(change_note.problems(text), [], head)
            self.assertIn("改了什么", change_note.parse(text), head)
        self.assertEqual(change_note.parse("## 改了什么（简要）：加了检查" + rest)["改了什么"], "加了检查")
        self.assertIn("缺少“改了什么”一节", change_note.problems("## 改了什么不重要\nx" + rest))

    def test_rejections_must_start_with_integer(self):
        base = SAMPLE.rsplit("1\n", 1)[0]
        self.assertIn("“退回几次”要写数字", change_note.problems(base + "第3版前没有退回\n"))
        for ok in ("0", "2 次"):
            self.assertNotIn("“退回几次”要写数字", change_note.problems(base + ok + "\n"))

    def test_template_copy_still_reported(self):
        self.assertTrue(any("还是模板原文" in b for b in change_note.problems(change_note.TEMPLATE)))

    def test_template_has_all_sections_in_order(self):
        found = change_note.parse(change_note.TEMPLATE)
        self.assertEqual(tuple(found), change_note.SECTIONS)
        self.assertTrue(all(found.values()))

    def test_sample_passes(self):
        self.assertEqual(change_note.problems(SAMPLE), [])

    def test_missing_not_run_section_fails(self):
        text = SAMPLE.replace("## 没跑什么\n- 没在真实内核里换版本试跑：这里没有内核环境。\n\n", "")
        self.assertIn("缺少“没跑什么”一节", change_note.problems(text))

    def test_empty_not_run_section_fails(self):
        text = SAMPLE.replace("- 没在真实内核里换版本试跑：这里没有内核环境。", "")
        self.assertIn("“没跑什么”一节是空的", change_note.problems(text))

    def test_other_sections_are_required_too(self):
        for s in change_note.SECTIONS:
            with self.subTest(section=s):
                text = SAMPLE.replace(f"## {s}", "## 别的")
                self.assertIn(f"缺少“{s}”一节", change_note.problems(text))

    def test_returns_must_be_a_number(self):
        self.assertTrue(change_note.problems(SAMPLE.replace("\n1\n", "\n很多\n")))

    def test_cost_is_not_allowed(self):
        self.assertTrue(change_note.problems(SAMPLE + "\n花费 $3\n"))

    def test_template_copied_verbatim_fails(self):
        self.assertTrue(change_note.problems(change_note.TEMPLATE))

    def test_cost_check_only_fires_on_an_actual_amount(self):
        for ok in ("本版把花费统计的说明改清楚了。", "这一步花了不少功夫，没花钱。", "USD 字段没有改。", "花费 3 秒", "花了 3 秒跑完测试", "花费 12 分钟", "花了 2 轮才修好", "返回一个 2 元组。", "3 元素的列表", "把列表分成 3 块处理", "改了 2 块逻辑", "第 2 块缓存", "统一元素顺序", "一刀切的写法"):
            self.assertEqual(change_note.problems(SAMPLE.replace("给 sia versions", ok + "给 sia versions")), [], ok)
        for bad in ("花了 5 美元", "花费：3 元", "3 块钱", "¥5", "约 $2.5", "USD 12", "12 USD", "十块钱", "五美元", "5 刀", "3 dollars", "三块钱", "20 美金"):
            self.assertTrue(change_note.problems(SAMPLE + "\n" + bad + "\n"), bad)

class EnglishNoteOnDefaultSpec(unittest.TestCase):
    """#1062: the default reader accepts the English section names the default-Line flow uses."""

    def setUp(self):
        from sia.tests.test_kickoff import NOTE
        self.note = NOTE

    def test_default_spec_accepts_english_sections(self):
        self.assertEqual(change_note.problems(self.note), [])

    def test_default_spec_reports_missing_section_by_canonical_name(self):
        bad = self.note.replace("## What did not run", "## Something else")
        self.assertEqual(change_note.problems(bad), ["缺少“没跑什么”一节"])

    def test_default_spec_still_requires_numeric_returns(self):
        bad = self.note.replace("## Returns\n0", "## Returns\nnone")
        self.assertEqual(change_note.problems(bad), ["“退回几次”要写数字"])


class ProjectChangeNote(unittest.TestCase):
    """Item 3: a project's change note is English with four headings; the old Chinese three-heading note still passes."""

    @classmethod
    def setUpClass(cls):
        from sia import target
        cls.spec = target.from_project({"name": "front", "repo": "someone/sia-front", "branch": "main",
                                        "check": ["npm", "test"], "check_text": "npm test", "empty": False})["note"]

    NEW = ("## What changed\nThe login page is available.\n\n## What ran\n12 tests passed, 2 new.\n\n"
           "## How to try it\nRun npm start and open http://localhost:3000.\n\n"
           "## What was not done\nNone: everything was done.\n")
    OLD = "## 做了什么\n做了一个登录页。\n\n## 怎么试\n运行 npm start。\n\n## 没做什么\n无：都做了。\n"

    def test_four_english_headings_are_required(self):
        self.assertEqual(self.spec["sections"], ["What changed", "What ran", "How to try it", "What was not done"])
        self.assertEqual(self.spec["lang"], "en")
        self.assertEqual(change_note.problems(self.NEW, self.spec), [])

    def test_missing_or_empty_heading_is_named_in_english(self):
        for section in ("What changed", "What ran", "How to try it", "What was not done"):
            body = {"What changed": "The login page is available.", "What ran": "12 tests passed, 2 new.",
                    "How to try it": "Run npm start and open http://localhost:3000.",
                    "What was not done": "None: everything was done."}[section]
            blank = self.NEW.replace(f"## {section}\n{body}\n", "")
            self.assertIn(f'section "{section}" is missing', change_note.problems(blank, self.spec), section)
            empty = self.NEW.replace(f"## {section}\n{body}\n", f"## {section}\n")
            self.assertIn(f'section "{section}" is empty', change_note.problems(empty, self.spec), section)

    def test_empty_what_was_not_done_is_refused(self):
        self.assertIn('section "What was not done" is empty',
                      change_note.problems(self.NEW.replace("None: everything was done.\n", ""), self.spec))

    def test_old_chinese_three_headings_still_pass(self):
        self.assertEqual(change_note.problems(self.OLD, self.spec), [])

    def test_old_chinese_note_missing_a_heading_still_fails(self):
        bad = self.OLD.replace("## 怎么试\n运行 npm start。\n\n", "")
        self.assertEqual(change_note.problems(bad, self.spec), ['section "How to try it" is missing'])

    def test_a_note_mixing_old_and_new_headings_is_not_taken_as_the_old_form(self):
        mixed = self.OLD.replace("## 怎么试", "## What ran")
        self.assertEqual(change_note.problems(mixed, self.spec), ['section "How to try it" is missing'])

    def test_reviewer_prompt_template_and_check_all_speak_english(self):
        from sia import target
        from sia.tests.test_line_package import ANALYZED, ITEM, TRANSPILED, make_pkg
        from sia import workflow
        raw = (Path(target.DIR) / "project.json").read_text(encoding="utf-8")
        for heading in ("What changed", "What ran", "How to try it", "What was not done"):
            self.assertIn(heading, raw)
        with tempfile.TemporaryDirectory() as root:
            line = {"name": "demo-line", "dir": str(make_pkg(root))}
            msg = {"mode": "work", "request": "做一个登录页", "item": ITEM,
                   "project": {"name": "front", "repo": "someone/sia-front", "branch": "main",
                               "check": ["npm", "test"], "check_text": "npm test", "empty": False},
                   "history": [ANALYZED, TRANSPILED, {"step": "review-copy", "kernel": "review_copy", "ok": True,
                                                        "data": {}, "output": ""}], "line": line}
            p = workflow.decide(msg)["next"]["prompt"]
        note_part = p[p.index("When you pass the change"):]
        for heading in ("## What changed", "## What ran", "## How to try it", "## What was not done"):
            self.assertIn(heading, note_part)
        self.assertTrue(all(ord(c) < 128 for c in note_part), note_part)
        for zh in ("交付说明", "做了什么", "怎么试", "没做什么"):
            self.assertNotIn(zh, p)


if __name__ == "__main__":
    unittest.main()
