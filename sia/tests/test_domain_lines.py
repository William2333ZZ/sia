"""领域自己提供 Line（#209）：领域列出 Line，orchestrate 按“领域名 + Line 键”取定义，sia lines 按领域分组。"""

import io
import json
import subprocess
import sys
import unittest
import unittest.mock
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
    def test_data_domain_file_rejects_unknown_keys(self):
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as t:
            p = Path(t) / "x.json"
            p.write_text(json.dumps({"name": "x", "lines": {"a": "a.json"}, "brief": "没人用"}), encoding="utf-8")
            with self.assertRaises(domain.DomainError) as c:
                domain._from_data(p)
            self.assertIn("brief", str(c.exception))
            p.write_text(json.dumps({"name": "x", "lines": {"a": "a.json"}, "说明": "ok"}), encoding="utf-8")
            self.assertEqual(domain._from_data(p).name, "x")
            p.write_text("[1]", encoding="utf-8")
            with self.assertRaises(domain.DomainError):
                domain._from_data(p)

    def test_default_domain_lists_default_line_and_brief_unchanged(self):
        d = domain.get(domain.NAME)
        self.assertEqual(list(d.lines()), ["default"])
        self.assertIsNone(domain.line_path(domain.NAME, "default"))
        self.assertEqual(d.role_files()["default"], ROOT / "sia" / "definitions" / "default.roles.json")
        self.assertFalse(hasattr(domain.get(EX), "brief"))

    def test_example_domain_is_data_only_and_resolves_to_an_existing_line(self):
        path = domain.line_path(EX, "experiment-analysis")
        self.assertEqual(path, ROOT / "sia" / "definitions" / "experiment-analysis.json")
        self.assertEqual(domain.get(EX).role_files()["experiment-analysis"].name, "experiment-analysis.roles.json")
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
        self.assertNotIn("【没有归到任何领域的 Line】", text)
        for dname, key in (("产品方案", "product-delivery"), ("接单", "intake-order")):
            self.assertLess(text.index(f"【领域：{dname}】"), text.index(f"\n{key}（"))
            self.assertLess(text.index(f"\n{key}（"), c)
        self.assertIn("还没有接进", text[text.index("\nintake-order（"):])

    def test_bad_arguments_are_errors_with_exit_2(self):
        for args in (["--domain"], ["--domian", EX], ["--domain", EX, "--definition", "x.json"],
                     ["--domain", EX, "--extra", "1"], ["--definition"], ["--domain", "--line", "x"],
                     ["--domain", EX, "--domain", EX], ["--line", "a", "b"], ["x", "y", "--domain", EX],
                     ["x", "--domain"], ["--domain", EX, "x"]):
            r = run(*args)
            self.assertEqual(r.returncode, 2, args)
            self.assertEqual(r.stdout, "", args)
        self.assertEqual(run("--line", "default").returncode, 0)

    def test_sia_lines_shows_the_domain_key_and_repeats_shared_files(self):
        class D:
            def __init__(self, ls): self._l = ls
            def lines(self): return self._l
        p = ROOT / "sia" / "definitions" / "experiment-analysis.json"
        doms = {"甲": D({"exp": p}), "乙": D({"again": p})}
        with unittest.mock.patch.object(domain, "all_domains", lambda: doms):
            text = lines.render_all()
        self.assertIn("\nexp（experiment-analysis.json）", text)
        self.assertIn("\nagain（experiment-analysis.json）", text)


if __name__ == "__main__":
    unittest.main()
