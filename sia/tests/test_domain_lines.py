"""领域自己提供 Line（#209）：领域列出 Line，orchestrate 按“领域名 + Line 键”取定义，sia lines 按领域分组。"""

import io
import json
import subprocess
import sys
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from sia import definition, domain, lines, orchestrate, workflow

ROOT = Path(__file__).resolve().parents[2]
EX = "实验分析"


def run(*args, msg=None):
    return subprocess.run([sys.executable, "-m", "sia.orchestrate", *args],
                          input=json.dumps(msg or {"request": "测试新药剂量", "history": []}),
                          capture_output=True, text=True, cwd=ROOT)


class DomainLines(unittest.TestCase):
    def test_default_domain_lists_default_line_and_brief_unchanged(self):
        d = domain.get(domain.NAME)
        self.assertEqual(list(d.lines()), ["default"])
        self.assertIsNone(domain.line_path(domain.NAME, "default"))
        self.assertEqual(d.brief("x"), domain.brief("x"))

    def test_example_domain_is_data_only_and_resolves_to_an_existing_line(self):
        path = domain.line_path(EX, "experiment-analysis")
        self.assertEqual(path, ROOT / "sia" / "definitions" / "experiment-analysis.json")
        self.assertIn("测试", domain.get(EX).brief("测试"))
        self.assertEqual(definition.load(str(path)).nodes[0].id, "design")

    def test_entry_by_domain_and_line_gives_the_same_next_step_as_definition(self):
        by_domain = run("--domain", EX, "--line", "experiment-analysis")
        by_file = run("--definition", str(domain.line_path(EX, "experiment-analysis")))
        self.assertEqual(by_domain.returncode, 0, by_domain.stderr)
        self.assertEqual(by_domain.stdout, by_file.stdout)
        nxt = json.loads(by_domain.stdout)["next"]
        self.assertEqual((nxt["role"], nxt["step"]), ("设计员", "design"))

    def test_default_path_is_unchanged(self):
        plain = run()
        self.assertEqual(plain.returncode, 0, plain.stderr)
        self.assertEqual(run("--domain", domain.NAME).stdout, plain.stdout)
        self.assertEqual(run("--domain", domain.NAME, "--line", "default").stdout, plain.stdout)

    def test_unknown_domain_or_line_is_a_plain_error_with_exit_2(self):
        r = run("--domain", "不存在的领域")
        self.assertEqual(r.returncode, 2)
        self.assertIn("没有叫“不存在的领域”的领域", r.stderr)
        self.assertIn(EX, r.stderr)
        r = run("--domain", EX, "--line", "nope")
        self.assertEqual(r.returncode, 2)
        self.assertIn("没有叫“nope”的 Line", r.stderr)
        self.assertIn("experiment-analysis", r.stderr)

    def test_sia_lines_groups_by_domain(self):
        text = lines.render_all()
        a, b, c = text.index(f"【领域：{domain.NAME}】"), text.index(f"【领域：{EX}】"), text.index("【Station 库】")
        self.assertLess(a, text.index("\ndefault（"))
        self.assertLess(text.index("\ndefault（"), b)
        self.assertLess(b, text.index("\nexperiment-analysis（"))
        self.assertLess(text.index("\nexperiment-analysis（"), c)
        self.assertIn("【没有归到任何领域的 Line】", text)
        self.assertLess(text.index("【没有归到任何领域的 Line】"), text.index("\nproduct-delivery（"))


if __name__ == "__main__":
    unittest.main()
