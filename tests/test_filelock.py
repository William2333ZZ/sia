"""How the Kernel changes a JSON state file (kernel/filelock.rewriting): lock, read, change, rewrite whole.

Rerun with: python3 -m unittest tests.test_filelock -v
"""

from __future__ import annotations

import ast
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from kernel import filelock

REPO = Path(__file__).resolve().parent.parent

ADD_ONE = """
import json, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from kernel import filelock
f = Path(sys.argv[2])
for _ in range(int(sys.argv[3])):
    with filelock.rewriting(f, lambda: json.loads(f.read_text()) if f.exists() else {"n": 0}) as data:
        data["n"] += 1
"""


class JsonLines(unittest.TestCase):
    def test_a_record_ends_at_a_line_break_and_nowhere_else(self) -> None:
        records = [{"text": f"One.{sign}Two."} for sign in "\u2028\u2029\x85"]
        for end in ("\n", "\r\n", "\r"):
            lines = filelock.json_lines(end.join(json.dumps(r, ensure_ascii=False) for r in records))
            self.assertEqual([json.loads(x) for x in lines], records)

    def test_no_function_of_the_kernel_cuts_json_records_with_splitlines(self) -> None:
        found, right = [], {"candidate_checks.read_result": "its own program writes that line, all in ASCII",
                            "status.read": "it reads bytes, and bytes.splitlines() cuts at line breaks only"}
        for file in sorted((REPO / "kernel").glob("*.py")):
            for f in ast.walk(ast.parse(file.read_text(encoding="utf-8"))):
                calls = {n.func.attr for n in ast.walk(f) if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)}
                if isinstance(f, ast.FunctionDef) and {"splitlines", "loads"} <= calls:
                    found.append(f"{file.stem}.{f.name}")
        self.assertEqual(found, list(right))


class Rewriting(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.file = Path(tmp.name) / "state" / "thing.json"

    def load(self):
        return json.loads(self.file.read_text()) if self.file.exists() else {}

    def test_the_change_is_written_back_and_the_folder_is_made(self) -> None:
        with filelock.rewriting(self.file, self.load) as data:
            data["名字"] = "甲"
        self.assertEqual(self.load(), {"名字": "甲"})
        self.assertIn("甲", self.file.read_text())  # non-ASCII text is written as is, not as \\u escapes

    def test_a_list_changed_in_place_is_written_back(self) -> None:
        with filelock.rewriting(self.file, lambda: [1, 2, 3]) as data:
            data[:] = [x for x in data if x != 2]
        self.assertEqual(self.load(), [1, 3])

    def test_nothing_is_written_when_the_change_fails(self) -> None:
        with filelock.rewriting(self.file, self.load) as data:
            data["kept"] = True
        with self.assertRaises(RuntimeError):
            with filelock.rewriting(self.file, self.load) as data:
                data["kept"] = False
                raise RuntimeError("failed halfway")
        self.assertEqual(self.load(), {"kept": True})

    def test_processes_changing_the_same_file_lose_nothing(self) -> None:
        each, workers = 40, 6
        procs = [subprocess.Popen([sys.executable, "-I", "-c", ADD_ONE, str(REPO), str(self.file), str(each)])
                 for _ in range(workers)]
        self.assertEqual([p.wait(timeout=60) for p in procs], [0] * workers)
        self.assertEqual(self.load(), {"n": each * workers})
        self.assertEqual(list(self.file.parent.glob("*.tmp")), [])


if __name__ == "__main__":
    unittest.main()
