"""变更说明固定格式的检查（工作项 #49）：模板各节齐全，样例通过，缺“没跑什么”的样例不通过。"""

import contextlib
import io
import unittest

from sia import change_note, commands, workflow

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

    def test_versions_still_gets_one_sentence_from_sample(self):
        self.assertEqual(commands._one_line(SAMPLE), "给 sia versions 加了按工作项汇总的数据来源。")

    def test_reviewer_prompt_carries_the_template(self):
        prompt = workflow._review_prompt(None, "需求")
        self.assertIn(change_note.TEMPLATE.strip(), prompt)


if __name__ == "__main__":
    unittest.main()
