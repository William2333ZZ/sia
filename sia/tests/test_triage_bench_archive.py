"""有分诊基准报告，就必须有对应的盲做输入和原始答复文件（规矩见 triage_bench/README.md）。"""

import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
RESEARCH = ROOT / "docs" / "research"
BLIND = ROOT / "sia" / "tests" / "triage_bench" / "blind"
# 当时没有留档的旧报告；只减不增。
LEGACY = {
    "triage-bench-1", "triage-bench-2", "triage-bench-3",
    "triage-bench-questions", "triage-bench-questions-runstate",
    "triage-bench-questions-runstate-2",
}


def reports(research):
    return sorted(p.stem for p in research.glob("triage-bench-*.md") if p.stem != "triage-bench-summary")


def missing_archive(research, blind, legacy=LEGACY):
    out = []
    for stem in reports(research):
        if stem in legacy:
            continue
        for suffix in ("-input.json", "-answers.md"):
            f = blind / (stem + suffix)
            if not f.is_file() or not f.read_text(encoding="utf-8").strip():
                out.append(f.name)
    return out


class BlindArchive(unittest.TestCase):
    def test_every_report_has_input_and_answers(self):
        self.assertEqual(missing_archive(RESEARCH, BLIND), [])

    def test_legacy_only_lists_existing_reports(self):
        self.assertLessEqual(LEGACY, set(reports(RESEARCH)))

    def test_runstate_2_report_admits_no_archive(self):
        text = (RESEARCH / "triage-bench-questions-runstate-2.md").read_text(encoding="utf-8")
        self.assertIn("原始答复未留档，归类无法由第三方复核", text)

    def test_detects_report_without_files(self):
        with tempfile.TemporaryDirectory() as d:
            research, blind = Path(d) / "r", Path(d) / "b"
            research.mkdir()
            blind.mkdir()
            (research / "triage-bench-new.md").write_text("报告", encoding="utf-8")
            self.assertEqual(len(missing_archive(research, blind)), 2)
            (blind / "triage-bench-new-input.json").write_text("[]", encoding="utf-8")
            (blind / "triage-bench-new-answers.md").write_text("答复", encoding="utf-8")
            self.assertEqual(missing_archive(research, blind), [])


if __name__ == "__main__":
    unittest.main()
