"""项目自己的检查没过：退回动手方，改好、重新审查后合并（ADR-0030）。"""

from __future__ import annotations

import unittest

from tests.test_parallel import impl_writes
from tests.test_projects import Case


class CheckHandBack(Case):
    def test_failed_check_is_handed_back_then_lands(self):
        wrong = impl_writes({"other.txt": "x\n"})
        fix = {"write_files": {"app.txt": "好\n"}, "commit": "补上", "result": {"handoff": "review"}}
        wrong["when_prompt"] = {"检查没过": {"turns": [fix, {"result": {"done": "做完了"}}]}}
        self.home.setup({1: wrong}, parallel=2)
        self.seed({"README.md": "前台\n"})
        self.register()
        self.file_for()
        self.serve()
        a = self.home.attempts()[0]
        self.assertEqual(a["status"], "succeeded", a["reason"])
        self.assertEqual(a.get("merge_rounds"), 1)
        self.assertIn("app.txt", self.files_on_main())


if __name__ == "__main__":
    unittest.main()
