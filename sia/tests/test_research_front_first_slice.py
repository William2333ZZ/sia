"""检查 #457 研究记录 docs/research/front-first-slice.md：四部分齐全、现状有出处、后续单草稿的归属和依赖、引用的文件和行真实存在。"""

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DOC = ROOT / "docs/research/front-first-slice.md"
REF = re.compile(r"`((?:sia|docs)/[\w./-]+\.(?:py|md|css)):(\d+)(?:-(\d+))?`")


class FrontFirstSliceResearch(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.text = DOC.read_text(encoding="utf-8")
        parts = re.split(r"^## (\d)\. ", cls.text, flags=re.M)
        cls.sections = dict(zip(parts[1::2], parts[2::2]))

    def test_four_parts_and_followup_section(self):
        self.assertEqual(sorted(self.sections), list("12345"))

    def test_cited_files_and_lines_exist(self):
        refs = REF.findall(self.text)
        self.assertGreaterEqual(len(refs), 5)
        for path, start, end in refs:
            target = ROOT / path
            self.assertTrue(target.is_file(), f"{path} 不存在")
            lines = len(target.read_text(encoding="utf-8").splitlines())
            self.assertLessEqual(int(end or start), lines, f"{path}:{start}-{end} 超出文件末尾")

    def test_current_state_lists_kernel_needs(self):
        state = self.sections["1"]
        self.assertIn("需要内核", state)
        self.assertIn("查不到", state)

    def test_first_slice_answers_how_to_open_refresh_and_unreadable(self):
        scope = self.sections["2"]
        for word in ("怎么打开", "数据多久更新一次", "读不到时怎么显示"):
            self.assertIn(word, scope)

    def test_second_version_only_lists_questions(self):
        self.assertIn("归决定方定", self.sections["3"])

    def test_two_to_four_drafts_with_owner_and_acceptance(self):
        drafts = re.split(r"^### 草稿 ", self.sections["4"], flags=re.M)[1:]
        self.assertTrue(2 <= len(drafts) <= 4)
        for draft in drafts:
            for part in ("要什么", "怎么算做成", "不在本项内", "依赖内核"):
                self.assertIn(part, draft)
        rows = re.findall(r"^\| ([A-D]) [^|]*\| ([^|]+) \| ([^|]+) \| ([^|]+) \|", self.sections["4"], flags=re.M)
        self.assertEqual([r[0] for r in rows], list("ABCD"))
        self.assertEqual({r[0]: r[1].strip() for r in rows}["D"], "**内核**")
        for key, _, dep, _ in rows:  # 依赖只指向排在前面的单
            for needed in re.findall(r"\b[A-D]\b", dep):
                self.assertLess(needed, key)

    def test_parallel_drafts_touch_different_files(self):
        table = self.sections["4"]
        rows = {k: set(re.findall(r"`([^`]+)`", re.search(rf"^\| {k} [^\n]*", table, flags=re.M)[0]))
                for k in "AB"}
        self.assertFalse(rows["A"] & rows["B"], "A、B 要能同时做，不能动同一个文件")


if __name__ == "__main__":
    unittest.main()
