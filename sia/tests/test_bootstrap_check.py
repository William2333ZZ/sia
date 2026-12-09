"""sia bootstrap-check：三种状态、作废跳过、清单新增编号报“查不了”、退出码。"""

import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from sia import bootstrap_check as bc

DOC = """# x
- **B1.1 甲。** 正文
- **B1.2 乙。** 正文
- **B1.3 作废：丙。** 正文
- **B1.4 端到端：丁。** 正文
"""


def fake(status):
    return lambda root: (status, "备注")


class BootstrapCheck(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.dir = Path(d.name)
        self.doc = self.dir / "doc.md"

    def write(self, text):
        self.doc.write_text(text, encoding="utf-8")

    def run_check(self, checks, **kw):
        return bc.run(doc=self.doc, root=self.dir, checks=checks, **kw)

    def test_three_states_and_void_skipped(self):
        self.write(DOC)
        out, code = self.run_check({"B1.1": fake(bc.OK), "B1.2": fake(bc.FAIL), "B1.3": fake(bc.OK)})
        self.assertIn("B1.1：满足", out)
        self.assertIn("B1.2：不满足", out)
        self.assertIn("B1.4：查不了——还没有自动检查", out)
        self.assertNotIn("B1.3", out)
        self.assertIn("B1：3 个条件，满足 1，不满足 1，查不了 1", out)
        self.assertEqual(code, 1)

    def test_new_id_without_check_is_unknown_not_ok(self):
        self.write(DOC + "- **B1.5 新增。** 正文\n")
        out, code = self.run_check({"B1.1": fake(bc.OK), "B1.2": fake(bc.OK), "B1.4": fake(bc.OK)})
        self.assertIn("B1.5：查不了——还没有自动检查", out)
        self.assertEqual(code, 1)

    def test_all_ok_exits_zero(self):
        self.write(DOC)
        _, code = self.run_check({k: fake(bc.OK) for k in ("B1.1", "B1.2", "B1.4")})
        self.assertEqual(code, 0)

    def test_crashing_check_is_not_ok(self):
        self.write(DOC)

        def boom(root):
            raise RuntimeError
        out, code = self.run_check({"B1.1": boom})
        self.assertIn("B1.1：查不了——检查出错", out)
        self.assertEqual(code, 1)

    def test_unreadable_doc_exits_two(self):
        _, code = bc.run(doc=self.dir / "没有.md", root=self.dir)
        self.assertEqual(code, 2)
        self.write("没有条件")
        _, code = self.run_check({})
        self.assertEqual(code, 2)

    def test_json_output(self):
        self.write(DOC)
        out, code = self.run_check({"B1.1": fake(bc.OK)}, as_json=True)
        data = json.loads(out)
        self.assertEqual(data["steps"]["B1"], {"满足": 1, "不满足": 0, "查不了": 2, "共": 3})
        self.assertEqual([c["id"] for c in data["conditions"]], ["B1.1", "B1.2", "B1.4"])
        self.assertFalse(data["all_ok"])

    def test_registered_and_runs_on_real_doc(self):
        from sia import commands
        self.assertIn("bootstrap-check", commands.COMMANDS)
        out, code = bc.run()
        self.assertEqual(code, 1)  # 仓库里还有查不了的条件
        for cid in ("B1.1", "B1.2", "B2.1", "B2.7", "B3.1", "B3.2"):
            self.assertIn(f"{cid}：满足", out)
        self.assertNotIn("B2.2", out)  # 已作废（#341），不再检查
        self.assertIn("B2.6：查不了——还没有自动检查；清单记录的“现在”是：不满足（清单记录，非自动检查）", out)
        self.assertIn("B1.3：查不了——还没有自动检查；清单记录的“现在”是：满足（清单记录，非自动检查）", out)
        self.assertNotIn("回填", out)
        self.assertNotIn("写的是", out)

    def test_b2_7_checks_repo_and_reports_missing(self):
        bench = self.dir / "sia" / "tests" / "triage_bench"
        self.assertEqual(bc.CHECKS["B2.7"](self.dir)[0], bc.FAIL)
        bench.mkdir(parents=True)
        (bench / "p.json").write_text("{}", encoding="utf-8")
        self.assertEqual(bc.CHECKS["B2.7"](self.dir)[0], bc.UNKNOWN)  # 现场里只有 sia/，不是“不满足”
        (self.dir / "docs").mkdir()
        self.assertEqual(bc.CHECKS["B2.7"](self.dir)[0], bc.FAIL)  # 完整仓库里整个 docs/research/ 被删
        (self.dir / "docs" / "research").mkdir()
        self.assertEqual(bc.CHECKS["B2.7"](self.dir)[0], bc.FAIL)  # 没有报告
        report = self.dir / "docs" / "research" / "triage-bench-1.md"
        report.write_text("没有口径", encoding="utf-8")
        self.assertEqual(bc.CHECKS["B2.7"](self.dir)[0], bc.FAIL)
        report.write_text("一致率 80%", encoding="utf-8")
        self.assertEqual(bc.CHECKS["B2.7"](self.dir)[0], bc.OK)

    def test_b2_7_git_marker_means_full_repo(self):
        bench = self.dir / "sia" / "tests" / "triage_bench"
        bench.mkdir(parents=True)
        (bench / "p.json").write_text("{}", encoding="utf-8")
        (self.dir / ".git").mkdir()
        self.assertEqual(bc.CHECKS["B2.7"](self.dir)[0], bc.FAIL)

    def test_unknown_recorded_state_is_not_echoed(self):
        out, _ = bc.run_text("- **B1.1 甲。** 现在：查不了（缺）\n", "t", checks={})
        self.assertNotIn("写的是", out)
        self.assertNotIn("回填", out)
        self.assertIn("B1.1：查不了——还没有自动检查", out)

    def test_recorded_now_only_for_unchecked(self):
        self.assertEqual(bc.recorded_now("- **B1.1 甲。** 现在：满足（x）\n- **B1.2 乙。** 无\n"), {"B1.1": "满足"})
        text = "- **B1.1 甲。** 现在：不满足\n"
        out, _ = bc.run_text(text, "t", checks={"B1.1": lambda root: (bc.OK, "好")})
        self.assertIn("B1.1：满足——好", out)
        self.assertNotIn("回填", out)

    def test_missing_file_is_unknown_but_missing_token_is_fail(self):
        status, note = bc.CHECKS["B3.2"](self.dir)
        self.assertEqual(status, bc.UNKNOWN)
        self.assertIn("现场里没有", note)
        (self.dir / "sia" / "tests").mkdir(parents=True)
        (self.dir / "sia" / "order.py").write_text("x = 1\n", encoding="utf-8")
        (self.dir / "sia" / "tests" / "test_order.py").write_text("def test_a(): pass\n", encoding="utf-8")
        self.assertEqual(bc.CHECKS["B3.2"](self.dir)[0], bc.FAIL)


class RealEntry(unittest.TestCase):
    """像内核那样：现场里只有 sia/ 的副本，清单经 data.files 送入，python -I 运行入口。"""

    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.site = Path(d.name) / "commands" / "1"
        shutil.copytree(Path(bc.ROOT) / "sia", self.site / "sia",
                        ignore=shutil.ignore_patterns("__pycache__"))

    def call(self, argv, files, cwd="/repo"):
        message = {"protocol": 1, "argv": argv, "data": {"versions": [], "cwd": cwd, "files": files}}
        return subprocess.run([sys.executable, "-I", "-c",
                               "import runpy, sys; sys.path.insert(0, sys.argv[1]); "
                               "runpy.run_module('sia.commands', run_name='__main__')", str(self.site)],
                              cwd=self.site,
                              input=json.dumps(message, ensure_ascii=False),
                              capture_output=True, text=True, timeout=60)

    def test_manifest_from_data_files_and_missing_repo_files_are_unknown(self):
        name = "docs/bootstrap-acceptance.md"
        text = bc.DOC.read_text(encoding="utf-8")
        r = self.call(["bootstrap-check", name], {name: {"path": "/x/" + name, "text": text}})
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("B1：6 个条件", r.stdout)
        self.assertIn("B1.1：满足", r.stdout)      # sia/ 里能证实的
        self.assertIn("B2.1：查不了——现场里没有", r.stdout)  # docs/ 不在现场
        self.assertNotIn("B2.1：不满足", r.stdout)
        self.assertNotIn("读不了", r.stdout)

    def test_named_files_make_b2_1_b3_1_checkable(self):
        name = "docs/bootstrap-acceptance.md"
        text = bc.DOC.read_text(encoding="utf-8")
        files = {name: {"path": "/x/" + name, "text": text}}
        r = self.call(["bootstrap-check", name], files)
        self.assertIn("--file=docs/agents/decision-policy.md", r.stdout)  # 提示怎么点名
        for rel in ("docs/agents/decision-policy.md", "docs/agents/picking-work.md"):
            files[rel] = {"path": "/x/" + rel, "text": "规矩\n"}
        r = self.call(["bootstrap-check", name, "--file=docs/agents/decision-policy.md",
                       "--file=docs/agents/picking-work.md"], files)
        self.assertNotIn("B2.1：查不了", r.stdout, r.stdout)
        self.assertNotIn("B3.1：查不了", r.stdout, r.stdout)
        self.assertNotIn("现场里没有 docs/", r.stdout)

    def _named(self, argv_extra, files_extra, cwd="/repo"):
        name = "docs/bootstrap-acceptance.md"
        files = {name: {"path": "/repo/" + name, "text": bc.DOC.read_text(encoding="utf-8")}}
        files.update(files_extra)
        return self.call(["bootstrap-check", name] + argv_extra, files, cwd)

    def test_whole_word_key_is_accepted(self):
        rel = "docs/agents/decision-policy.md"
        r = self._named(["--file=" + rel], {"--file=" + rel: {"path": "/repo/" + rel, "text": "规矩\n"}})
        self.assertNotIn("读不了", r.stdout, r.stdout)
        self.assertNotIn("B2.1：查不了", r.stdout, r.stdout)

    def test_other_spellings_are_normalized(self):
        rel = "docs/agents/decision-policy.md"
        for word in ("./" + rel, "/repo/" + rel, "../../" + rel):
            r = self._named(["--file=" + word], {word: {"path": "/repo/" + rel, "text": "规矩\n"}}, "/repo/sub/dir")
            self.assertNotIn("B2.1：查不了", r.stdout, word + r.stdout)
            self.assertNotIn("读不了", r.stdout, word + r.stdout)

    def test_path_from_cwd_when_entry_has_no_path(self):
        rel = "docs/agents/decision-policy.md"
        r = self._named(["--file=../../" + rel], {"../../" + rel: {"text": "规矩\n"}}, "/repo/sub/dir")
        self.assertNotIn("B2.1：查不了", r.stdout, r.stdout)

    def test_unused_named_file_is_an_error_with_right_spelling(self):
        r = self._named(["--file=README.md"], {"README.md": {"path": "/repo/README.md", "text": "x"}})
        self.assertEqual(r.returncode, 2, r.stdout)
        self.assertIn("没有哪条检查会读它", r.stdout)
        self.assertIn("--file=docs/agents/decision-policy.md", r.stdout)

    def test_named_file_unreadable_exits_two(self):
        name = "docs/bootstrap-acceptance.md"
        files = {name: {"path": "/x", "text": "- **B2.1 甲。** x\n"}}
        r = self.call(["bootstrap-check", name, "--file=docs/agents/nope.md"], files)
        self.assertEqual(r.returncode, 2, r.stdout)
        self.assertIn("读不了点名的文件", r.stdout)

    def test_extra_overrides_and_does_not_leak(self):
        text = "- **B2.1 甲。** x\n"
        out, _ = bc.run_text(text, "d", root=bc.ROOT / "nonexistent", extra={"docs/agents/decision-policy.md": "a"},
                             checks={"B2.1": lambda root: bc._verdict(root, [("docs/agents/decision-policy.md", "a")], "好")})
        self.assertIn("B2.1：满足", out)
        self.assertEqual(bc.EXTRA, {})

    def test_no_name_or_unreadable_file_exits_two_with_usage(self):
        for argv, files in ((["bootstrap-check"], {}), (["bootstrap-check", "没有.md"], {}),
                            (["bootstrap-check", "a.md"], {"a.md": {"path": "/a.md", "error": "太大"}})):
            r = self.call(argv, files)
            self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
            self.assertIn("用法：sia bootstrap-check", r.stdout)


if __name__ == "__main__":
    unittest.main()
