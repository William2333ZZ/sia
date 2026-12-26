"""Checks for the entry point of SIA's own commands (sia/commands.py).

Runs the entry the way the Kernel does: a separate Python process reads JSON from standard input
and its standard output and exit code are checked. The Kernel runs these checks in the sandbox
before swapping a version, so a candidate with a broken entry point cannot be swapped in.
"""

import json
import re
import subprocess
import sys
import unittest
from pathlib import Path

TOP = Path(__file__).resolve().parent.parent.parent
CJK = re.compile(r"[\u3000-\u9fff]")

VERSIONS = [{"version": 1, "installed_at": "2026-01-01T00:00:00+08:00", "summary": "seed version",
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
                self.assertEqual(r.stdout.strip(), "The Kernel's data could not be read.")
                self.assertEqual(r.stderr, "")

    def test_unknown_command_is_explained_plainly_and_exits_nonzero(self):
        r = run_entry("不存在的命令", "参数")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn('No command named "不存在的命令".', r.stdout)
        self.assertIn("sia --help", r.stdout)
        self.assertEqual(r.stderr, "")

    def test_every_registered_command_runs_and_exits_cleanly(self):
        from sia import commands
        for name in commands.COMMANDS:
            with self.subTest(command=name):
                r = run_entry(name)
                self.assertIn(r.returncode, OK_CODES.get(name, (0,)), r.stdout + r.stderr)
                self.assertEqual(r.stderr, "")


# Commands whose exit codes carry meaning: bootstrap-check exits 1 when conditions are not met
# and 2 when no checklist is named (see sia/bootstrap_check.py).
OK_CODES = {"bootstrap-check": (0, 1, 2)}

BAD_DATA = [{}, None, [], "坏", 7, {"versions": None}, {"versions": "坏"}, {"versions": {"a": 1}},
            {"versions": [None, 1, "x", [], {}]},
            {"versions": [{"version": None, "installed_at": 5, "summary": 5, "cost_usd": [], "current": "?"}]},
            {"versions": [{"installed_at": "9999-12-31T23:59:59-23:59", "cost_usd": "1E+999999999"}]},
            {"versions": [{"summary": ["a"], "cost_usd": {"x": 1}, "installed_at": {}}]}]


class EveryCommandSurvivesBadData(unittest.TestCase):
    """Feeds bad data to every registered command and checks it still exits cleanly with output."""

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
                    self.assertNotIn("no versions yet", r.stdout)


def run_with(versions, *args):
    return run_entry("versions", *args, versions=versions)


def version(n, **kw):
    v = {"version": n, "installed_at": "2026-12-09T14:04:07+08:00", "summary": "changed something",
         "cost_usd": "0", "current": False}
    v.update(kw)
    return v


class VersionsCommand(unittest.TestCase):
    def test_lists_every_version_newest_first_and_marks_the_one_in_use(self):
        r = run_with([version(1, summary="seed version\nmore detail"),
                      version(2, installed_at="2026-12-10T09:05:00", summary="added the versions command",
                              cost_usd="1.5", current=True)])
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("SIA has 2 versions.", r.stdout)
        self.assertIn("In use: version 2.", r.stdout)
        self.assertIn("version 1  installed 2026-12-09 14:04  changed: seed version\nmore detail", r.stdout)
        self.assertIn("version 2 (in use)  installed 2026-12-10 09:05  changed: added the versions command",
                      r.stdout)
        self.assertLess(r.stdout.index("version 2"), r.stdout.index("version 1"))
        self.assertEqual(r.stdout.count("(in use)"), 1)
        self.assertEqual(r.stderr, "")

    def test_no_money_is_shown(self):
        for cost in ("1.5", "12.345", "0.004", "0", "1e30", "NaN", None):
            with self.subTest(cost=cost):
                out = run_with([version(1, cost_usd=cost)]).stdout
                for word in ("$", "USD", "dollar", "cost", "spent", "1.50", "12.35"):
                    self.assertNotIn(word, out)

    def test_no_versions_is_explained(self):
        r = run_with([])
        self.assertEqual(r.returncode, 0)
        self.assertIn("SIA has no versions yet.", r.stdout)
        self.assertEqual(r.stderr, "")

    def test_bad_version_entries_are_counted_and_reported(self):
        for versions, total, bad_count, wording in [
            ([None], 1, 1, "1 version entry has no usable form"),
            ([{"version": 1}, "坏", 3], 3, 2, "2 version entries have no usable form"),
        ]:
            with self.subTest(versions=versions):
                r = run_with(versions)
                self.assertEqual(r.returncode, 0, r.stderr)
                self.assertIn(f"SIA has {total} version", r.stdout)
                self.assertIn(wording, r.stdout)
                self.assertNotIn("no versions yet", r.stdout)
                self.assertEqual("version 1" in r.stdout, total > bad_count)

    def test_bad_versions_container_is_reported(self):
        for versions in [{}, "", 0, False, "x", 3, {"a": 1}]:
            with self.subTest(versions=versions):
                r = run_with(versions)
                self.assertEqual(r.returncode, 0, r.stderr)
                self.assertEqual(r.stderr, "")
                self.assertIn("The version list is not a list, so SIA cannot list versions.", r.stdout)
                self.assertNotIn("no versions yet", r.stdout)
        for data in ["坏", [1], None, {"versions": None}, {}]:
            with self.subTest(data=data):
                r = run_entry("versions", data=data)
                self.assertEqual(r.returncode, 0, r.stderr)
                self.assertIn("The version list is not a list, so SIA cannot list versions.", r.stdout)
                self.assertNotIn("no versions yet", r.stdout)
                self.assertNotIn("SIA has", r.stdout)

    def test_summary_is_shown_word_for_word(self):
        summaries = [
            "# 变更说明\n\n加了命令",
            "**加粗**的句子。还有别的。",
            "- 修好了退回",
            "把 x | y 的写法改成 z",
            "| a | b |\n|---|---|\n| 1 | 2 |\n真正的话",
            "见[文档](http://x.io/a)里的说明。",
            "任务单 #33：加了命令。",
            "很" * 200,
        ]
        for summary in summaries:
            with self.subTest(summary=summary):
                out = run_with([version(1, summary=summary)]).stdout
                self.assertIn(f"changed: {summary}\n", out)

    def test_version_without_a_summary_says_so(self):
        for summary in ["", "   ", None, False, {"a": 1}, ["a"], 5]:
            with self.subTest(summary=summary):
                out = run_with([version(1, summary=summary)]).stdout
                self.assertIn("changed: no summary", out)

    def test_version_without_a_time_says_so(self):
        for installed_at in ["", "not a time", None, 5, {}, []]:
            with self.subTest(installed_at=installed_at):
                out = run_with([version(1, installed_at=installed_at)]).stdout
                self.assertIn("installed time unknown", out)

    def test_time_is_shown_in_local_time_and_date_only_has_no_clock(self):
        from datetime import datetime
        out = run_with([version(1, installed_at="2026-12-09T23:30:00+00:00")]).stdout
        t = datetime.fromisoformat("2026-12-09T23:30:00+00:00").astimezone()
        self.assertIn(f"installed {t.year:04d}-{t.month:02d}-{t.day:02d} {t.hour:02d}:{t.minute:02d}", out)
        out = run_with([version(1, installed_at="2026-12-09")]).stdout
        self.assertIn("installed 2026-12-09  changed:", out)

    def test_300_versions_show_the_ten_newest_and_point_to_all(self):
        versions = [version(n) for n in range(1, 301)]
        out = run_with(versions).stdout
        self.assertIn("SIA has 300 versions.", out)
        shown = [line for line in out.splitlines() if line.startswith("version ")]
        self.assertEqual([line.split()[1] for line in shown],
                         [str(n) for n in range(300, 290, -1)])
        self.assertIn("sia versions --all", out)
        self.assertNotIn("version 290 ", out)

    def test_all_shows_every_version_without_the_hint(self):
        versions = [version(n) for n in range(1, 301)]
        out = run_with(versions, "--all").stdout
        shown = [line for line in out.splitlines() if line.startswith("version ")]
        self.assertEqual(len(shown), 300)
        self.assertEqual(shown[-1].split()[1], "1")
        self.assertNotIn("sia versions --all", out)

    def test_ten_or_fewer_shows_all_and_does_not_name_all(self):
        for count in (1, 10):
            with self.subTest(count=count):
                versions = [version(n) for n in range(1, count + 1)]
                out = run_with(versions).stdout
                shown = [line for line in out.splitlines() if line.startswith("version ")]
                self.assertEqual(len(shown), count)
                self.assertNotIn("--all", out)

    def test_version_in_use_is_named_on_the_first_line_when_old(self):
        versions = [version(n, current=(n == 5)) for n in range(1, 301)]
        out = run_with(versions).stdout
        first_line = out.splitlines()[0]
        self.assertIn("In use: version 5.", first_line)
        self.assertNotIn("(in use)", out)
        self.assertNotIn("version 5 ", "\n".join(line for line in out.splitlines()
                                                 if line.startswith("version ")))

    def test_version_in_use_is_marked_in_the_list_when_recent(self):
        versions = [version(n, current=(n == 300)) for n in range(1, 301)]
        out = run_with(versions).stdout
        self.assertIn("In use: version 300.", out.splitlines()[0])
        self.assertIn("version 300 (in use)  ", out)
        self.assertEqual(out.count("(in use)"), 1)

    def test_no_version_in_use_is_said_plainly(self):
        out = run_with([version(1)]).stdout
        self.assertIn("No version is marked as in use.", out)
        self.assertNotIn("(in use)", out)

    def test_only_one_version_is_marked_in_use(self):
        out = run_with([version(1, current=True), version(2, current=True)]).stdout
        self.assertEqual(out.count("(in use)"), 1)
        self.assertIn("version 2 (in use)", out)

    def test_non_boolean_current_does_not_override_version_in_use(self):
        for invalid_current in ["false", 1]:
            with self.subTest(current=invalid_current):
                r = run_entry("versions", versions=[{"version": 1, "current": True},
                                                    {"version": 2, "current": invalid_current}])
                self.assertEqual(r.returncode, 0, r.stderr)
                self.assertIn("version 1 (in use)", r.stdout)
                self.assertIn("\nversion 2  ", r.stdout)
                self.assertEqual(r.stdout.count("(in use)"), 1)

    def test_entry_without_a_usable_number_is_named_not_none(self):
        out = run_with([{"summary": "has content"}, version(2)]).stdout
        self.assertIn("a version whose number cannot be read", out)
        self.assertIn("version 2", out)
        self.assertNotIn("None", out)

    def test_commands_py_prints_no_chinese_of_its_own(self):
        source = (TOP / "sia" / "commands.py").read_text(encoding="utf-8")
        self.assertIsNone(CJK.search(source), "sia/commands.py contains Chinese of its own")
        for argv in (("versions",), ("not-a-command",)):
            with self.subTest(argv=argv):
                out = run_entry(*argv, versions=[version(1, summary="plain summary")]).stdout
                self.assertIsNone(CJK.search(out), out)

    def test_unknown_line_name_exits_two(self):
        r = run_entry("lines", "nope")
        self.assertEqual(r.returncode, 2)
        self.assertIn("default", r.stdout)


KERNEL_COMMANDS = ["abandon", "accept", "approve", "stop"]


class MistypedCommand(unittest.TestCase):
    def test_mistyped_kernel_command_names_the_right_one(self):
        r = run_entry("aprove", "12", data={"versions": VERSIONS, "kernel_commands": KERNEL_COMMANDS})
        self.assertEqual(r.returncode, 2)
        self.assertEqual(r.stdout, 'No command named "aprove".\nDid you mean `sia approve`?\n')
        self.assertEqual(r.stderr, "")

    def test_mistyped_own_command_names_the_right_one(self):
        r = run_entry("version", data={"versions": VERSIONS, "kernel_commands": KERNEL_COMMANDS})
        self.assertEqual(r.returncode, 2)
        self.assertEqual(r.stdout, 'No command named "version".\nDid you mean `sia versions`?\n')
        self.assertEqual(r.stderr, "")

    def test_only_the_first_close_match_is_named(self):
        r = run_entry("lin", data={"versions": VERSIONS, "kernel_commands": ["line", "lime", "lines"]})
        self.assertEqual(r.returncode, 2)
        self.assertEqual(r.stdout.count("Did you mean"), 1)
        self.assertRegex(r.stdout, r"Did you mean `sia [a-z-]+`\?\n$")

    def test_word_close_to_nothing_keeps_the_list_word_for_word(self):
        for data in [{"versions": VERSIONS, "kernel_commands": KERNEL_COMMANDS}, {"versions": VERSIONS}]:
            with self.subTest(data=data):
                r = run_entry("zzzzzzzz", data=data)
                self.assertEqual(r.returncode, 2)
                self.assertEqual(r.stdout, 'No command named "zzzzzzzz".\n'
                                           "SIA's own commands: bootstrap-check, lines, versions. "
                                           "Kernel commands: see `sia --help`.\n")
                self.assertEqual(r.stderr, "")

    def test_without_kernel_commands_only_sias_own_names_count(self):
        r = run_entry("aprove", data={"versions": VERSIONS})
        self.assertEqual(r.returncode, 2)
        self.assertNotIn("Did you mean", r.stdout)
        self.assertIn("Kernel commands: see `sia --help`.", r.stdout)
        r = run_entry("version", data={"versions": VERSIONS})
        self.assertEqual(r.returncode, 2)
        self.assertEqual(r.stdout, 'No command named "version".\nDid you mean `sia versions`?\n')

    def test_bad_kernel_commands_data_does_not_break_the_answer(self):
        for kernel_commands in ["approve", 5, None, [1, None, "", ["approve"]]]:
            with self.subTest(kernel_commands=kernel_commands):
                r = run_entry("aprove", data={"versions": VERSIONS, "kernel_commands": kernel_commands})
                self.assertEqual(r.returncode, 2)
                self.assertNotIn("Did you mean", r.stdout)
                self.assertIn("Kernel commands: see `sia --help`.", r.stdout)
                self.assertEqual(r.stderr, "")


if __name__ == "__main__":
    unittest.main()
