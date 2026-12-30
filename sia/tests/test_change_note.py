"""The fixed form of a change note (work item #49): the four sections are required, a sample passes, and one missing "What did not run" fails."""

import unittest

from sia import change_note, target

SPEC = target.SIA["note"]

SAMPLE = """\
## What changed
给 sia versions 加了按工作项汇总的数据来源。

## What ran
- python3 -m unittest discover -s sia -t .：通过

## What did not run
- 没在真实内核里换版本试跑：这里没有内核环境。

## Returns
1
"""


class ChangeNoteFormat(unittest.TestCase):
    def test_heading_with_inline_summary_counts_as_section(self):
        text = "## 改了什么：加了检查\n正文\n## 跑了什么\na\n## 没跑什么\nb\n## 退回几次\n0"
        self.assertEqual(change_note.problems(text, SPEC), [])
        self.assertEqual(change_note.parse(text, SPEC["sections"], SPEC["aliases"])["What changed"], "加了检查\n正文")

    def test_heading_with_inline_summary_and_no_body_is_not_empty(self):
        text = "## 改了什么：加了检查\n## 跑了什么\na\n## 没跑什么\nb\n## 退回几次\n0"
        self.assertNotIn('section "What changed" is empty', change_note.problems(text, SPEC))

    def test_what_heading_variants_count_as_section(self):
        rest = "\n## 跑了什么\na\n## 没跑什么\nb\n## 退回几次\n0"
        for head in ("改了什么？", "改了什么?", "改了什么（简要）：加了检查", "改了什么 (简要)", "改了什么（简要）"):
            text = "## " + head + "\n正文" + rest
            self.assertEqual(change_note.problems(text, SPEC), [], head)
            self.assertIn("What changed", change_note.parse(text, SPEC["sections"], SPEC["aliases"]), head)
        self.assertEqual(change_note.parse("## 改了什么（简要）：加了检查" + rest, SPEC["sections"], SPEC["aliases"])["What changed"],
                         "加了检查")
        self.assertIn('section "What changed" is missing',
                      change_note.problems("## 改了什么不重要\nx" + rest, SPEC))

    def test_rejections_must_start_with_integer(self):
        base = SAMPLE.rsplit("1\n", 1)[0]
        self.assertIn('"Returns" must start with a number', change_note.problems(base + "第3版前没有退回\n", SPEC))
        for ok in ("0", "2 次"):
            self.assertNotIn('"Returns" must start with a number', change_note.problems(base + ok + "\n", SPEC))

    def test_sample_passes(self):
        self.assertEqual(change_note.problems(SAMPLE, SPEC), [])

    def test_missing_not_run_section_fails(self):
        text = SAMPLE.replace("## What did not run\n- 没在真实内核里换版本试跑：这里没有内核环境。\n\n", "")
        self.assertIn('section "What did not run" is missing', change_note.problems(text, SPEC))

    def test_empty_not_run_section_fails(self):
        text = SAMPLE.replace("- 没在真实内核里换版本试跑：这里没有内核环境。", "")
        self.assertIn('section "What did not run" is empty', change_note.problems(text, SPEC))

    def test_other_sections_are_required_too(self):
        for s in SPEC["sections"]:
            with self.subTest(section=s):
                text = SAMPLE.replace(f"## {s}", "## 别的")
                self.assertIn(f'section "{s}" is missing', change_note.problems(text, SPEC))

    def test_returns_must_be_a_number(self):
        self.assertTrue(change_note.problems(SAMPLE.replace("\n1\n", "\n很多\n"), SPEC))

    def test_cost_is_not_allowed(self):
        self.assertTrue(change_note.problems(SAMPLE + "\n花费 $3\n", SPEC))

    def test_cost_check_only_fires_on_an_actual_amount(self):
        for ok in ("本版把花费统计的说明改清楚了。", "这一步花了不少功夫，没花钱。", "USD 字段没有改。", "花费 3 秒", "花了 3 秒跑完测试",
                   "花费 12 分钟", "花了 2 轮才修好", "返回一个 2 元组。", "3 元素的列表", "把列表分成 3 块处理", "改了 2 块逻辑",
                   "第 2 块缓存", "统一元素顺序", "一刀切的写法"):
            self.assertEqual(change_note.problems(SAMPLE.replace("给 sia versions", ok + "给 sia versions"), SPEC), [], ok)
        for bad in ("花了 5 美元", "花费：3 元", "3 块钱", "¥5", "约 $2.5", "USD 12", "12 USD", "十块钱", "五美元", "5 刀", "3 dollars",
                    "三块钱", "20 美金"):
            self.assertTrue(change_note.problems(SAMPLE + "\n" + bad + "\n", SPEC), bad)


class ProjectChangeNote(unittest.TestCase):
    """Item 3: a project's change note is English with four headings; the old Chinese three-heading note still passes."""

    @classmethod
    def setUpClass(cls):
        cls.spec = target.from_project({"name": "front", "repo": "someone/sia-front", "branch": "main",
                                        "check": ["npm", "test"], "check_text": "npm test", "empty": False})["note"]

    NEW = ("## What changed\nThe login page is available.\n\n## What ran\n12 tests passed, 2 new.\n\n"
           "## How to try it\nRun npm start and open http://localhost:3000.\n\n"
           "## What was not done\nNone: everything was done.\n")
    OLD = "## 做了什么\n做了一个登录页。\n\n## 怎么试\n运行 npm start。\n\n## 没做什么\n无：都做了。\n"

    def test_four_english_headings_are_required(self):
        self.assertEqual(self.spec["sections"], ["What changed", "What ran", "How to try it", "What was not done"])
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


if __name__ == "__main__":
    unittest.main()
