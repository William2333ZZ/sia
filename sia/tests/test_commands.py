"""SIA 自己的命令的入口（sia/commands.py）的检查。

像内核那样运行入口：一个独立的 Python 进程，从标准输入读 JSON，看标准输出和退出码。
内核替换版本之前会在沙箱里运行这里的检查，所以入口坏了的候选版本换不上。
"""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

TOP = Path(__file__).resolve().parent.parent.parent

VERSIONS = [{"version": 1, "installed_at": "2026-01-01T00:00:00+08:00", "summary": "种子版本",
             "cost_usd": "0", "current": True}]


_MISSING = object()


def run_entry(*argv, versions=VERSIONS, data=_MISSING, raw_message=None):
    if data is _MISSING:
        data = {"versions": versions}
    if raw_message is None:
        message = {"protocol": 1, "argv": list(argv), "data": data}
        raw_message = json.dumps(message, ensure_ascii=False)
    return subprocess.run([sys.executable, "-I", "-c",
                           "import runpy, sys; sys.path.insert(0, sys.argv[1]); "
                           "runpy.run_module('sia.commands', run_name='__main__')", str(TOP)],
                          input=raw_message, capture_output=True,
                          text=True, timeout=60)


class Entry(unittest.TestCase):
    def test_invalid_json_is_reported_as_unreadable(self):
        for raw_message in ['{"argv": ["versions"]', '\ufeff{"argv": ["versions"]}']:
            with self.subTest(raw_message=raw_message):
                r = run_entry(raw_message=raw_message)
                self.assertNotEqual(r.returncode, 0)
                self.assertEqual(r.stdout.strip(), "内核给的数据读不出来。")
                self.assertEqual(r.stderr, "")

    def test_unknown_command_is_explained_plainly_and_exits_nonzero(self):
        r = run_entry("不存在的命令", "参数")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("没有“不存在的命令”这个命令", r.stdout)
        self.assertIn("sia --help", r.stdout)
        self.assertEqual(r.stderr, "")

    def test_every_registered_command_runs_and_exits_cleanly(self):
        from sia import commands
        for name in commands.COMMANDS:
            with self.subTest(command=name):
                r = run_entry(name)
                self.assertIn(r.returncode, OK_CODES.get(name, (0,)), r.stdout + r.stderr)
                self.assertEqual(r.stderr, "")


# 退出码本身有含义的命令：bootstrap-check 有不满足/查不了的条件时退出 1，没点名清单时退出 2（见 sia/bootstrap_check.py）
OK_CODES = {"bootstrap-check": (0, 1, 2)}

BAD_DATA = [{}, None, [], "坏", 7, {"versions": None}, {"versions": "坏"}, {"versions": {"a": 1}},
            {"versions": [None, 1, "x", [], {}]},
            {"versions": [{"version": None, "installed_at": 5, "summary": 5, "cost_usd": [], "current": "?"}]},
            {"versions": [{"installed_at": "9999-12-31T23:59:59-23:59", "cost_usd": "1E+999999999"}]},
            {"versions": [{"summary": ["a"], "cost_usd": {"x": 1}, "installed_at": {}}]}]


class EveryCommandSurvivesBadData(unittest.TestCase):
    """给每条登记的命令喂坏数据，检查它仍能正常退出并输出内容。"""

    def test_every_registered_command_survives_bad_data(self):
        from sia import commands
        self.assertTrue(commands.COMMANDS)
        for name in commands.COMMANDS:
            for bad in BAD_DATA:
                with self.subTest(command=name, data=bad):
                    r = run_entry(name, data=bad)
                    self.assertIn(r.returncode, OK_CODES.get(name, (0,)), r.stdout + r.stderr)
                    self.assertNotIn("Traceback", r.stdout + r.stderr)
                    self.assertEqual(r.stderr, "")
                    self.assertTrue(r.stdout.strip())
                    self.assertNotIn("None", r.stdout)

    def test_no_registered_command_reports_a_bad_version_list_as_empty(self):
        from sia import commands
        for name in commands.COMMANDS:
            for data in [{"versions": [None]}, {"versions": "坏"}, "坏"]:
                with self.subTest(command=name, data=data):
                    r = run_entry(name, data=data)
                    self.assertNotIn("还没有任何版本", r.stdout)


def run_with(versions):
    return run_entry("versions", versions=versions)


def version(n, **kw):
    v = {"version": n, "installed_at": "2026-12-09T14:04:07+08:00", "summary": "改了点东西",
         "cost_usd": "0", "current": False}
    v.update(kw)
    return v


class VersionsCommand(unittest.TestCase):
    def test_lists_every_version_in_plain_words_and_marks_current(self):
        r = run_with([version(1, summary="种子版本\n细节"),
                      version(2, installed_at="2026-12-10T09:05:00", summary="加了列版本的命令",
                              cost_usd="1.5", current=True)])
        self.assertEqual(r.returncode, 0, r.stderr)
        for expected in ["一共有 2 个版本", "第 1 版", "种子版本", "没花钱",
                         "第 2 版（现在正在运行的就是这一版）", "2026年12月10日 09:05",
                         "加了列版本的命令", "这一版花了 1.50 美元"]:
            self.assertIn(expected, r.stdout)
        self.assertNotIn("细节", r.stdout)
        self.assertEqual(r.stdout.count("现在正在运行"), 1)
        self.assertEqual(r.stderr, "")

    def test_no_versions_is_explained(self):
        r = run_with([])
        self.assertEqual(r.returncode, 0)
        self.assertIn("还没有任何版本", r.stdout)
        self.assertEqual(r.stderr, "")

    def test_bad_version_entries_are_counted_and_reported(self):
        for versions, total, bad_count in [([None], 1, 1), ([{"version": 1}, "坏", 3], 3, 2)]:
            with self.subTest(versions=versions):
                r = run_with(versions)
                self.assertEqual(r.returncode, 0, r.stderr)
                self.assertIn(f"SIA 一共有 {total} 个版本", r.stdout)
                self.assertIn(f"有 {bad_count} 条版本信息格式不对，没法列出来。", r.stdout)
                self.assertNotIn("还没有任何版本", r.stdout)
                self.assertNotIn("没有正在运行的版本", r.stdout)
                self.assertEqual("第 1 版" in r.stdout, total > bad_count)

    def test_bad_versions_container_is_reported(self):
        for versions in [{}, "", 0, False, "x", 3, {"a": 1}]:
            with self.subTest(versions=versions):
                r = run_with(versions)
                self.assertEqual(r.returncode, 0, r.stderr)
                self.assertEqual(r.stderr, "")
                self.assertIn("版本列表格式不对，没法列出来。", r.stdout)
                self.assertNotIn("还没有任何版本", r.stdout)
        for data in ["坏", [1], None]:
            with self.subTest(data=data):
                r = run_entry("versions", data=data)
                self.assertEqual(r.returncode, 0, r.stderr)
                self.assertIn("版本列表格式不对，没法列出来。", r.stdout)
                self.assertNotIn("还没有任何版本", r.stdout)
                self.assertNotIn("一共有", r.stdout)

    def test_summary_becomes_one_plain_sentence(self):
        cases = {
            "# 变更说明\n\n加了命令": "加了命令",
            "# 任务单 #12：加日报": "加日报",
            "**加了日报**。顺便改了排版。还有别的。": "加了日报。",
            "- 修好了退回": "修好了退回",
            "": "（没有写改了什么）",
            "把 x | y 的写法改成 z": "把 x | y 的写法改成 z",
            "| a | b |\n|---|---|\n| 1 | 2 |\n真正的话": "真正的话",
            "a | b\n--|--\n正文": "正文",
            "## 为什么\n慢\n## 改了什么：加了命令": "加了命令",
            "## 改了什么不重要\n废话\n## 改了什么\n真的": "真的",
            "先说背景\n## 改了什么？\n真的": "真的",
            "先说背景\n## 改了什么（本版）\n真的": "真的",
            "先说背景\n## 改了什么 (本版): 真的": "真的",
            "## 改了什么\n\n## 其他\n别的": "别的",
            "## 为什么\n慢\n## 改了什么\n加了命令。\n其他": "加了命令。",
            "## 为什么\n- **改了什么**：不对\n## 改了什么\n对。": "对。",
            "- **改了什么**：只有这句\n其他": "只有这句",
        }
        for summary, expected in cases.items():
            with self.subTest(summary=summary):
                out = run_with([version(1, summary=summary)]).stdout
                self.assertIn(f"  这一版改了什么：{expected}\n", out)
                self.assertNotIn("#", out)
                self.assertNotIn("**", out)
                self.assertNotIn("顺便", out)
        long_out = run_with([version(1, summary="很" * 200)]).stdout
        self.assertIn("……", long_out)
        self.assertLess(len(long_out), 200)

    def test_markdown_residue_is_removed_from_summary(self):
        cases = {
            "<!-- 注释 -->\n加了命令。": "加了命令。",
            "<!--\n多行\n注释\n-->\n加了命令。": "加了命令。",
            "- [x] 加了命令。": "加了命令。",
            "见[文档](http://x.io/a)里的说明。": "见文档里的说明。",
            "任务单 #33：加了命令。": "加了命令。",
            "这是任务单 #33 的改动。": "这是任务单 #33 的改动。",
            "## 改了什么\n任务单 #34 的不阻断问题都修了。": "任务单 #34 的不阻断问题都修了。",
            "按任务单#12、任务单#13 修了。": "按任务单#12、任务单#13 修了。",
            "用 <!-- 来注释。之后正常。": "用 来注释。",
            "见[链接](https://e.com/a_(b))。": "见链接。",
            "## 为什么\n因为慢。\n\n## 改了什么\n加了命令。": "加了命令。",
            "**改了什么**：加了命令。": "加了命令。",
        }
        for summary, expected in cases.items():
            with self.subTest(summary=summary):
                out = run_with([version(1, summary=summary)]).stdout
                self.assertIn(f"  这一版改了什么：{expected}\n", out)
                for bad in ["Traceback", "None", "<!", "-->", "[", "](", "**"]:
                    self.assertNotIn(bad, out)
                # 标题记号不许漏进输出；“#”只在预期本来就带“#”（如“任务单 #33”）时放过
                self.assertNotIn("##", out)
                self.assertFalse(
                    any(line.lstrip().startswith("#") for line in out.splitlines()), out)
                if "#" not in expected:
                    self.assertNotIn("#", out)

    def test_malformed_version_data_gives_plain_words_and_exit_zero(self):
        cases = [
            [version(1), None, "x", version(2, cost_usd="1e30")],
            [{"summary": "有内容。"}, version(2)],
            [version(1, current="false"), version(2)],
        ]
        for versions in cases:
            with self.subTest(versions=versions):
                r = run_with(versions)
                self.assertEqual(r.returncode, 0)
                self.assertEqual(r.stderr, "")
                for bad in ["Traceback", "None", "Error"]:
                    self.assertNotIn(bad, r.stdout)
        out = run_with([version(1, current="false"), version(2)]).stdout
        self.assertNotIn("现在正在运行的就是这一版", out)
        out = run_with([{"summary": "有内容。"}, version(2)]).stdout
        self.assertIn("第 2 版", out)
        self.assertIn("有内容。", out)

    def test_non_text_summaries_are_shown_as_missing(self):
        for summary in [None, False, {"a": 1}, ["a"], 5]:
            with self.subTest(summary=summary):
                versions = [version(1, summary=summary)]
                self.assertIn("这一版改了什么：（没有写改了什么）", run_with(versions).stdout)
                self.assertIn("（没有写改了什么）", run_entry("board", versions=versions).stdout)

    def test_missing_or_null_versions_say_there_are_none(self):
        for data in [{}, {"versions": None}, {"versions": []}]:
            with self.subTest(data=data):
                r = run_entry("versions", data=data)
                self.assertEqual(r.returncode, 0)
                self.assertIn("SIA 还没有任何版本。", r.stdout)
                self.assertNotIn("不完整", r.stdout)

    def test_bad_costs_do_not_crash_or_show_wrong_amounts(self):
        for bad in ["NaN", "sNaN", "-1", "Infinity", "-Infinity", "abc", None]:
            with self.subTest(cost=bad):
                r = run_with([version(1, cost_usd=bad), version(2, current=True)])
                self.assertEqual(r.returncode, 0, r.stderr)
                self.assertIn("花费不详", r.stdout)
                self.assertIn("第 2 版（现在", r.stdout)
        self.assertIn("花了 12.35 美元", run_with([version(1, cost_usd="12.345")]).stdout)
        self.assertIn("花了不到 0.01 美元", run_with([version(1, cost_usd="0.004")]).stdout)

    def test_missing_cost_is_reported_as_unknown(self):
        v = version(1)
        del v["cost_usd"]
        r = run_with([v])
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("这一版花费不详", r.stdout)

    def test_only_one_version_is_marked_running(self):
        out = run_with([version(1, current=True), version(2, current=True)]).stdout
        self.assertEqual(out.count("现在正在运行"), 1)
        self.assertIn("第 2 版（现在", out)

    def test_no_running_version_is_said_plainly(self):
        self.assertIn("目前没有正在运行的版本", run_with([version(1)]).stdout)

    def test_non_boolean_current_does_not_override_running_version(self):
        for invalid_current in ["false", 1]:
            with self.subTest(current=invalid_current):
                r = run_entry("versions", versions=[{"version": 1, "current": True},
                                                    {"version": 2, "current": invalid_current}])
                self.assertEqual(r.returncode, 0, r.stderr)
                self.assertIn("第 1 版（现在正在运行的就是这一版）", r.stdout)
                self.assertIn("\n第 2 版\n", r.stdout)
                self.assertEqual(r.stdout.count("现在正在运行"), 1)

    def test_time_is_shown_in_local_time_and_date_only_has_no_clock(self):
        out = run_with([version(1, installed_at="2026-12-09T23:30:00+00:00")]).stdout
        from datetime import datetime
        t = datetime.fromisoformat("2026-12-09T23:30:00+00:00").astimezone()
        self.assertIn(f"{t.year}年{t.month}月{t.day}日 {t.hour:02d}:{t.minute:02d}", out)
        out = run_with([version(1, installed_at="2026-12-09")]).stdout
        self.assertIn("换上的时间：2026年12月9日\n", out)


class LinesFiles(unittest.TestCase):
    """sia lines new/check 经真实入口的方式（data 里有 output_dir、files）。"""

    def _good(self):
        from sia import linedesign
        return json.dumps(linedesign.starter("x"), ensure_ascii=False)

    def test_new_writes_into_output_dir(self):
        from sia import linedesign
        with tempfile.TemporaryDirectory() as t:
            r = run_entry("lines", "new", "x", data={"versions": VERSIONS, "output_dir": t})
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertEqual(json.loads((Path(t) / "x.json").read_text(encoding="utf-8")), linedesign.starter("x"))
            self.assertNotIn("已生成", r.stdout)

    def test_new_without_output_dir_fails_honestly(self):
        with tempfile.TemporaryDirectory() as t:
            r = subprocess.run([sys.executable, "-I", "-c",
                                "import runpy, sys; sys.path.insert(0, sys.argv[1]); "
                                "runpy.run_module('sia.commands', run_name='__main__')", str(TOP)],
                               input=json.dumps({"protocol": 1, "argv": ["lines", "new", "x"],
                                                 "data": {"versions": VERSIONS}}),
                               capture_output=True, text=True, timeout=60, cwd=t)
            self.assertNotEqual(r.returncode, 0)
            self.assertNotIn("已生成", r.stdout)
            self.assertIn("output_dir", r.stdout)
            self.assertEqual(os.listdir(t), [])

    def test_check_uses_data_files_even_if_not_on_disk(self):
        entry = {"path": "/no/such/dir/x.json", "text": self._good()}
        r = run_entry("lines", "check", "x.json", data={"versions": VERSIONS, "files": {"x.json": entry}})
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("能用", r.stdout)
        self.assertIn("没有检查", r.stdout)  # 角色文件、领域登记没查，如实说

    def test_check_bad_definition_exits_1(self):
        entry = {"path": "/x.json", "text": json.dumps({"name": "x", "nodes": []})}
        r = run_entry("lines", "check", "x.json", data={"versions": VERSIONS, "files": {"x.json": entry}})
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertIn("不能用", r.stdout)
        self.assertIn("怎么改", r.stdout)

    def test_check_error_entry_exits_2_with_reason(self):
        entry = {"path": "/x.json", "error": "文件太大了"}
        r = run_entry("lines", "check", "x.json", data={"versions": VERSIONS, "files": {"x.json": entry}})
        self.assertEqual(r.returncode, 2)
        self.assertIn("文件太大了", r.stdout)

    def test_check_unnamed_file_gives_usage(self):
        r = run_entry("lines", "check", "x.json", data={"versions": VERSIONS, "files": {}})
        self.assertEqual(r.returncode, 2)
        self.assertIn("用法：sia lines check <定义文件>", r.stdout)


if __name__ == "__main__":
    unittest.main()
