"""Order #1116：选活草稿的 title 和 why；Requester 的单可选，写了也查。"""

import copy
import re
import unittest
from pathlib import Path

from sia import order
from sia.tests.test_order import GOOD, LINES
from sia.tests.test_order_picking import PICKING

ROOT = Path(__file__).resolve().parents[2]


def judge(o):
    return order.judge(o, LINES)


def with_(base, **kw):
    o = copy.deepcopy(base)
    o.update(kw)
    return o


class PickingNeedsTitleAndWhy(unittest.TestCase):
    def test_good_title_and_why_pass(self):
        j = judge(PICKING)
        self.assertTrue(j.ok, j.explain())

    def test_missing_title_is_rejected(self):
        o = with_(PICKING)
        del o["title"]
        j = judge(o)
        self.assertFalse(j.ok)
        self.assertEqual(j.codes(), [order.NO_TITLE])
        self.assertIn("title", j.explain())

    def test_missing_why_is_rejected(self):
        o = with_(PICKING)
        del o["why"]
        j = judge(o)
        self.assertEqual(j.codes(), [order.NO_WHY])
        self.assertIn("why", j.explain())

    def test_empty_title_and_why_are_rejected(self):
        for v in ("", "   "):
            self.assertEqual(judge(with_(PICKING, title=v)).codes(), [order.NO_TITLE], v)
            self.assertEqual(judge(with_(PICKING, why=v)).codes(), [order.NO_WHY], v)

    def test_wrong_type_is_bad_format(self):
        self.assertIn(order.BAD_FORMAT, judge(with_(PICKING, title=5)).codes())
        self.assertIn(order.BAD_FORMAT, judge(with_(PICKING, why=["x"])).codes())


class TitleRules(unittest.TestCase):
    def test_must_be_one_line(self):
        j = judge(with_(PICKING, title="SIA starts work\nwhen a folder is stuck"))
        self.assertEqual(j.codes(), [order.TITLE_MULTILINE])
        self.assertIn("title", j.explain())

    def test_at_most_70_characters(self):
        self.assertTrue(judge(with_(PICKING, title="a" * 70)).ok)
        j = judge(with_(PICKING, title="a" * 71))
        self.assertEqual(j.codes(), [order.TITLE_TOO_LONG])
        self.assertIn("70", j.explain())

    def test_length_counts_stored_string_including_padding(self):
        for source, base in (("picking", PICKING), ("requester", GOOD)):
            for title in ("a" * 70 + " ", " " + "a" * 70):
                j = judge(with_(base, title=title))
                self.assertIn(order.TITLE_TOO_LONG, j.codes(), (source, title))
                self.assertIn("title", j.explain())
                self.assertIn("70", j.explain())
            self.assertTrue(judge(with_(base, title="a" * 70)).ok, source)

    def test_does_not_end_in_full_stop(self):
        for t in ("SIA starts work.", "SIA 开工。"):
            j = judge(with_(PICKING, title=t))
            self.assertEqual(j.codes(), [order.TITLE_ENDS_FULL_STOP], t)
            self.assertIn("title", j.explain())

    def test_forbidden_characters(self):
        for ch in ("`", "/", "\\", "_", "#", "(", ")"):
            j = judge(with_(PICKING, title=f"SIA starts work {ch} today"))
            self.assertEqual(j.codes(), [order.TITLE_BAD_CHAR], ch)
            self.assertIn(ch, j.explain())

    def test_full_stop_before_letter_or_digit(self):
        for t in ("Edit order.py safely", "Version 1.2 is shown", "第一。第二"):
            j = judge(with_(PICKING, title=t))
            self.assertEqual(j.codes(), [order.TITLE_DOT_IN_WORD], t)
            self.assertIn("title", j.explain())

    def test_word_shice_is_rejected(self):
        j = judge(with_(PICKING, title="SIA starts work as 实测 shows"))
        self.assertEqual(j.codes(), [order.TITLE_HAS_EVIDENCE])
        self.assertIn("title", j.explain())


class WhyRules(unittest.TestCase):
    def test_must_be_one_paragraph(self):
        j = judge(with_(PICKING, why="The Run stops.\nThe person waits."))
        self.assertEqual(j.codes(), [order.WHY_MULTILINE])
        self.assertIn("why", j.explain())

    def test_at_most_400_characters(self):
        self.assertTrue(judge(with_(PICKING, why="a" * 400)).ok)
        j = judge(with_(PICKING, why="a" * 401))
        self.assertEqual(j.codes(), [order.WHY_TOO_LONG])
        self.assertIn("400", j.explain())

    def test_length_counts_stored_string_including_padding(self):
        for source, base in (("picking", PICKING), ("requester", GOOD)):
            for why in ("a" * 400 + " ", " " + "a" * 400):
                j = judge(with_(base, why=why))
                self.assertIn(order.WHY_TOO_LONG, j.codes(), (source, why))
                self.assertIn("why", j.explain())
                self.assertIn("400", j.explain())
            self.assertTrue(judge(with_(base, why="a" * 400)).ok, source)


class RequesterOptional(unittest.TestCase):
    def test_without_title_and_why_still_passes(self):
        self.assertTrue(judge(GOOD).ok)

    def test_with_title_and_why_rules_still_apply(self):
        self.assertEqual(judge(with_(GOOD, title="SIA starts work.")).codes(), [order.TITLE_ENDS_FULL_STOP])
        self.assertEqual(judge(with_(GOOD, title="a" * 71)).codes(), [order.TITLE_TOO_LONG])
        self.assertEqual(judge(with_(GOOD, title="SIA starts work\nnow")).codes(), [order.TITLE_MULTILINE])
        self.assertEqual(judge(with_(GOOD, title="SIA starts work (today")).codes(),
                         [order.TITLE_BAD_CHAR])
        self.assertEqual(judge(with_(GOOD, title="SIA starts work at 1.2")).codes(), [order.TITLE_DOT_IN_WORD])
        self.assertEqual(judge(with_(GOOD, title="SIA starts work as 实测 shows")).codes(),
                         [order.TITLE_HAS_EVIDENCE])
        self.assertEqual(judge(with_(GOOD, why="line one\nline two")).codes(), [order.WHY_MULTILINE])
        self.assertEqual(judge(with_(GOOD, why="a" * 401)).codes(), [order.WHY_TOO_LONG])
        self.assertTrue(judge(with_(GOOD, title="SIA starts work sooner",
                                    why="Today the Run stops and the person waits.")).ok)


class DocExamples(unittest.TestCase):
    """docs/order-format.md 和 docs/agents/picking-work.md 里的例子：好的过，坏的被拦下。"""

    def judge_with(self, **kw):
        return judge(with_(PICKING, **kw))

    def section(self, text, head, end):
        start = text.index(head)
        stop = text.index(end, start) if end else len(text)
        return text[start:stop]

    def bullets(self, section):
        """每个以“- `例子`”开头的条目：(例子, 说明里点名的原因代码)。"""
        out = []
        starts = [m.start() for m in re.finditer(r"(?m)^- `", section)]
        for i, s in enumerate(starts):
            end = starts[i + 1] if i + 1 < len(starts) else len(section)
            chunk = section[s + 2:end]
            close = chunk.index("`", 1)
            example = chunk[1:close]
            codes = re.findall(r"`([a-z_]+)`", chunk[close + 1:])
            out.append((example, codes))
        return out

    def test_order_format_examples(self):
        text = (ROOT / "docs" / "order-format.md").read_text(encoding="utf-8")
        body = self.section(text, "### `title` and `why` examples", "`order.load(path)`")
        good_title = self.section(body, "Good `title`", "Bad `title`")
        bad_title = self.section(body, "Bad `title`", "Good `why`")
        good_why = self.section(body, "Good `why`", "Bad `why`")
        bad_why = self.section(body, "Bad `why`", None)

        titles = self.bullets(good_title)
        self.assertGreaterEqual(len(titles), 2)
        for t, _ in titles:
            j = self.judge_with(title=t)
            self.assertTrue(j.ok, f"好的 title 没过：{t} / {j.explain()}")

        bads = self.bullets(bad_title)
        self.assertGreaterEqual(len(bads), 2)
        for t, codes in bads:
            j = self.judge_with(title=t)
            self.assertFalse(j.ok, f"坏的 title 却过了：{t}")
            self.assertTrue(codes and set(codes) <= set(j.codes()), f"{t}: 说明写 {codes}，实际 {j.codes()}")

        whys = self.bullets(good_why)
        self.assertTrue(whys)
        for w, _ in whys:
            j = self.judge_with(why=w)
            self.assertTrue(j.ok, f"好的 why 没过：{w} / {j.explain()}")

        bad_whys = self.bullets(bad_why)
        self.assertTrue(bad_whys)
        for w, codes in bad_whys:
            j = self.judge_with(why=w)
            self.assertFalse(j.ok, f"坏的 why 却过了：{w}")
            self.assertTrue(codes and set(codes) <= set(j.codes()), f"{w}: 说明写 {codes}，实际 {j.codes()}")

    def test_picking_work_examples(self):
        text = (ROOT / "docs" / "agents" / "picking-work.md").read_text(encoding="utf-8")
        pairs = re.findall(r"坏：`([^`]+)`；好：`([^`]+)`", text)
        self.assertEqual(len(pairs), 2)
        for bad, good in pairs:
            self.assertFalse(self.judge_with(title=bad).ok, f"坏的 title 却过了：{bad}")
            j = self.judge_with(title=good)
            self.assertTrue(j.ok, f"好的 title 没过：{good} / {j.explain()}")


if __name__ == "__main__":
    unittest.main()
