"""已退役的 14 条提问不得再出现在新的提问类基准数据里。"""

import json
import unittest
from pathlib import Path

BENCH = Path(__file__).resolve().parent / "triage_bench"
RETIRED_FILES = ("questions.json", "questions-runstate.json", "questions-runstate-2.json")


def questions(path):
    return [c["question"] for c in json.loads(path.read_text(encoding="utf-8"))]


def duplicates_of_retired(path, retired):
    return [q for q in questions(path) if q in retired]


class RetiredQuestions(unittest.TestCase):
    def test_retired_set_is_fourteen(self):
        retired = set(questions(BENCH / "questions.json"))
        self.assertEqual(len(retired), 14)
        for name in RETIRED_FILES:
            self.assertEqual(set(questions(BENCH / name)), retired, name)

    def test_new_question_data_does_not_reuse_retired(self):
        retired = set(questions(BENCH / "questions.json"))
        for path in sorted(BENCH.glob("questions*.json")):
            if path.name in RETIRED_FILES:
                continue
            self.assertEqual(duplicates_of_retired(path, retired), [], path.name)

    def test_detector_catches_a_duplicate(self):
        import tempfile
        retired = set(questions(BENCH / "questions.json"))
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "questions-new.json"
            p.write_text(json.dumps([{"question": next(iter(retired))}, {"question": "新的问题"}]),
                         encoding="utf-8")
            self.assertEqual(len(duplicates_of_retired(p, retired)), 1)


if __name__ == "__main__":
    unittest.main()
