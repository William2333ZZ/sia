"""orchestrate 开头位置参数（#229 第 1 条）：只跳过存在的目录，其余报错退出码 2。"""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import sia

ROOT = Path(sia.__file__).resolve().parents[1]
MSG = {"mode": "work", "request": "比较两种教学方法的效果", "history": []}


def run(*args):
    return subprocess.run([sys.executable, "-m", "sia.orchestrate", *args], input=json.dumps(MSG),
                          capture_output=True, text=True, cwd=ROOT)


class PositionalArg(unittest.TestCase):
    def test_missing_path_is_rejected(self):
        r = run("typo.json")
        self.assertEqual(r.returncode, 2)
        self.assertIn("typo.json", r.stderr)
        self.assertIn("is no folder", r.stderr)
        self.assertEqual(r.stdout, "")

    def test_existing_file_is_rejected(self):
        with tempfile.NamedTemporaryFile(suffix=".json") as f:
            r = run(f.name)
        self.assertEqual(r.returncode, 2)
        self.assertIn(f.name, r.stderr)
        self.assertEqual(r.stdout, "")

    def test_directory_is_skipped(self):
        base = run()
        self.assertEqual(base.returncode, 0)
        r = run(str(ROOT))
        self.assertEqual(r.returncode, 0)
        self.assertEqual(r.stdout, base.stdout)
        self.assertEqual(len(r.stdout.strip().splitlines()), 1)
        json.loads(r.stdout)

    def test_directory_then_extra_arg_is_rejected(self):
        base = run()
        self.assertEqual(base.returncode, 0)
        r = run(str(ROOT), "--line", "default")
        self.assertEqual(r.returncode, 2)
        self.assertEqual(r.stdout, "")
        self.assertIn("--line", r.stderr)


if __name__ == "__main__":
    unittest.main()
