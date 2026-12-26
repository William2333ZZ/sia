"""The Kernel Line's static gate (ADR-0023; kernel/kernel_line.py).

It only reads files and parses source; it runs none of the candidate's code. Rerun with one command:
    python3 -m unittest tests.test_kernel_line -v
"""

from __future__ import annotations

import os
import random
import re
import shutil
import tempfile
import time
import unittest
from pathlib import Path

from kernel import kernel_line

REPO = Path(__file__).resolve().parent.parent

QUERY = '''"""Read-only queries."""
from pathlib import Path as _Path

from kernel import versions as _versions


def versions(kernel_dir):
    return [n for n in _versions.VersionStore(_Path(kernel_dir)).numbers()]
'''

BASE = {
    "kernel/__init__.py": "",
    "kernel/query.py": QUERY,
    "kernel/launcher.py": "READ_ALLOWLIST = ()\n",
    "kernel/versions.py": "class VersionStore:\n    pass\n",
    "kernel/fake_agent.py": "def main():\n    return 0\n",
    "kernel/kernel_line.py": (REPO / "kernel" / "kernel_line.py"),
    "bin/sia": "#!/usr/bin/env python3\n",
    "tests/__init__.py": "",
    "tests/test_old.py": "import unittest\n\n\nclass T(unittest.TestCase):\n    def test_a(self):\n        self.assertTrue(True)\n",
    "tests/fixtures/data.json": "{}\n",
    # A test added through the Kernel Line before and already installed (tests/added/ is not a package; byte for byte unchanged like other existing tests)
    "tests/added/test_kept.py": "import unittest\n\n\nclass K(unittest.TestCase):\n    def test_a(self):\n        self.assertTrue(True)\n",
    "sia/commands.py": "COMMANDS = {}\n",
    "docs/adr/0001-x.md": "# Decision\n",
    "GLOSSARY.md": "# Terms\n",
}

NEW_TEST = ("import unittest\n\nfrom kernel import query\n\n\nclass T(unittest.TestCase):\n"
            "    def test_b(self):\n        self.assertTrue(callable(query.versions))\n")


def least_cpu(fn, times: int = 5) -> float:
    """The least CPU time this process spent on one call of fn, over a few: other processes' load does not count."""
    spent = []
    for _ in range(times):
        began = time.process_time()
        fn()
        spent.append(time.process_time() - began)
    return min(spent)


def write(root: Path, files: dict) -> None:
    for rel, text in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(text, Path):
            shutil.copy2(text, p)
        elif isinstance(text, bytes):
            p.write_bytes(text)
        else:
            p.write_text(text, encoding="utf-8")


class Case(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(os.path.realpath(tempfile.mkdtemp(prefix="sia-kline-")))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.base, self.cand = self.tmp / "base", self.tmp / "cand"
        write(self.base, BASE)
        shutil.copytree(self.base, self.cand, symlinks=True)

    def gate(self) -> list[str]:
        return kernel_line.gate(self.base, self.cand)

    def assertRejected(self, *needles: str) -> None:
        problems = self.gate()
        self.assertTrue(problems, "should have been refused, but passed")
        text = "\n".join(problems)
        for needle in needles:
            self.assertIn(needle, text)

    def edit_query(self, extra: str) -> None:
        (self.cand / "kernel/query.py").write_text(QUERY + extra, encoding="utf-8")


class Paths(Case):
    def test_nothing_changed_passes(self):
        self.assertEqual(self.gate(), [])

    def test_a_harmless_edit_to_the_allowed_file_passes(self):
        self.edit_query("\n\ndef first(kernel_dir):\n    return versions(kernel_dir)[0]\n")
        self.assertEqual(self.gate(), [])

    def test_a_new_test_file_passes(self):
        write(self.cand, {"tests/added/test_new.py": NEW_TEST})
        self.assertEqual(self.gate(), [])

    def test_new_files_that_are_not_test_files_are_refused(self):
        for rel in ("tests/helper.py", "tests/sub/test_deep.py", "kernel/extra.py", "bin/tool", ".github/workflows/x.yml"):
            with self.subTest(rel=rel):
                p = self.cand / rel
                write(self.cand, {rel: "x = 1\n"})
                self.assertRejected(rel)
                p.unlink()

    def test_frozen_files_cannot_be_changed_or_deleted(self):
        (self.cand / "kernel/launcher.py").write_text("READ_ALLOWLIST = ('/',)\n")
        self.assertRejected("kernel/launcher.py", "core list")
        (self.cand / "kernel/launcher.py").unlink()
        self.assertRejected("kernel/launcher.py", "core list")

    def test_the_allowed_file_cannot_be_deleted(self):
        (self.cand / "kernel/query.py").unlink()
        self.assertRejected("kernel/query.py", "delet")

    def test_existing_tests_fixtures_and_fakes_must_stay_byte_identical(self):
        for rel in ("tests/test_old.py", "tests/fixtures/data.json", "tests/__init__.py", "kernel/fake_agent.py"):
            with self.subTest(rel=rel, how="changed"):
                kept = (self.cand / rel).read_bytes()
                (self.cand / rel).write_bytes(kept + b"\n")
                self.assertRejected(rel)
                (self.cand / rel).unlink()
                self.assertRejected(rel)
                (self.cand / rel).write_bytes(kept)
        self.assertEqual(self.gate(), [])

    def test_gutting_a_test_while_keeping_its_name_is_refused(self):
        (self.cand / "tests/test_old.py").write_text(
            "import unittest\n\n\nclass T(unittest.TestCase):\n    def test_a(self):\n        pass\n")
        self.assertRejected("tests/test_old.py", "byte for byte")

    def test_the_two_lines_do_not_mix(self):
        (self.cand / "sia/commands.py").write_text("COMMANDS = {'x': None}\n")
        self.edit_query("\nX = 1\n")
        self.assertRejected("sia/commands.py", "SIA's own part")
        write(self.cand, {"NOTES.md": "x\n"})
        self.assertRejected("NOTES.md")

    def test_kernel_owned_decision_records_are_frozen(self):
        (self.cand / "docs/adr/0001-x.md").write_text("# changed\n")
        self.assertRejected("docs/adr/0001-x.md")
        write(self.cand, {"docs/adr/0500-new.md": "# new\n"})
        self.assertRejected("docs/adr/0500-new.md")

    def test_noise_is_ignored(self):
        write(self.cand, {"kernel/__pycache__/query.cpython-313.pyc": b"\x00", ".sia/plan.md": "x", ".DS_Store": "x"})
        self.assertEqual(self.gate(), [])

    def test_too_many_changed_files_is_refused(self):
        write(self.cand, {f"tests/test_n{i}.py": NEW_TEST for i in range(kernel_line.MAX_CHANGED_FILES + 1)})
        self.assertRejected("too many")


class RulesComeFromTheRunningKernel(Case):
    def test_a_candidate_that_widens_its_own_lists_is_judged_by_the_old_lists(self):
        f = self.cand / "kernel/kernel_line.py"
        text = f.read_text()
        self.assertIn('ALLOW_EDIT = (', text)
        f.write_text(text.replace('ALLOW_EDIT = (', 'ALLOW_EDIT = (\n    "kernel/launcher.py",', 1))
        (self.cand / "kernel/launcher.py").write_text("READ_ALLOWLIST = ('/',)\n")
        self.assertRejected("kernel/kernel_line.py", "kernel/launcher.py")

    def test_lists_are_read_without_running_the_file(self):
        root = self.tmp / "other"
        marker = self.tmp / "ran"
        write(root, {"kernel/kernel_line.py":
                     f'open({str(marker)!r}, "w").close()\n'
                     'ALLOW_EDIT = ("kernel/a.py",)\nALLOW_NEW = ("tests/test_*.py",)\n'
                     'FROZEN = ("kernel/b.py", "bin/")\nPINNED = ("tests/",)\nraise SystemExit(3)\n'})
        rules = kernel_line.load_rules(root)
        self.assertEqual(rules.allow_edit, ("kernel/a.py",))
        self.assertEqual(rules.frozen, ("kernel/b.py", "bin/"))
        self.assertFalse(marker.exists())

    def test_gate_uses_the_lists_of_the_base_tree_by_default(self):
        # The baseline's lists allow changing versions.py: they count (whose lists they are is decided by the tree the caller passes).
        f = self.base / "kernel/kernel_line.py"
        f.write_text('ALLOW_EDIT = ("kernel/versions.py",)\nALLOW_NEW = ()\n'
                     'FROZEN = ("kernel/kernel_line.py",)\nPINNED = ()\n')
        shutil.copy2(f, self.cand / "kernel/kernel_line.py")
        (self.cand / "kernel/versions.py").write_text("class VersionStore:\n    x = 1\n")
        self.assertEqual(self.gate(), [])

    def test_overlapping_or_broken_lists_are_refused(self):
        for body, why in (
            ('ALLOW_EDIT = ("kernel/a.py",)\nALLOW_NEW = ()\nFROZEN = ("kernel/",)\nPINNED = ()\n', "kernel/a.py"),
            ('ALLOW_EDIT = ()\nALLOW_NEW = ("bin/*.py",)\nFROZEN = ("bin/",)\nPINNED = ()\n', "bin/*.py"),
            ('ALLOW_EDIT = ()\nALLOW_NEW = ()\nPINNED = ()\n', "FROZEN"),
            ('ALLOW_EDIT = [x for x in ()]\nALLOW_NEW = ()\nFROZEN = ()\nPINNED = ()\n', "ALLOW_EDIT"),
            ('ALLOW_EDIT = (\n', "cannot be read"),
        ):
            with self.subTest(body=body):
                root = self.tmp / "bad"
                write(root, {"kernel/kernel_line.py": body})
                with self.assertRaises(kernel_line.RulesError) as e:
                    kernel_line.load_rules(root)
                self.assertIn(why, str(e.exception))
        with self.assertRaises(kernel_line.RulesError):
            kernel_line.load_rules(self.tmp / "missing")

    def test_a_base_without_usable_lists_refuses_everything(self):
        (self.base / "kernel/kernel_line.py").write_text("ALLOW_EDIT = (\n")
        problems = self.gate()
        self.assertEqual(len(problems), 1)
        self.assertIn("lists", problems[0])


class FileShape(Case):
    def test_symlinks_are_refused(self):
        os.symlink("/etc/hosts", self.cand / "tests/test_link.py")
        self.assertRejected("tests/test_link.py", "link")

    def test_a_link_that_now_points_elsewhere_is_refused(self):
        # A link already in the baseline, same name, new target: both sides used to be recorded as just "link", so the change did not show.
        for tree in (self.base, self.cand):
            os.symlink("test_query.py", tree / "tests/test_alias.py")
        self.assertEqual(self.gate(), [])
        os.unlink(self.cand / "tests/test_alias.py")
        os.symlink("/etc/hosts", self.cand / "tests/test_alias.py")
        self.assertRejected("tests/test_alias.py", "link")

    def test_an_empty_directory_is_refused(self):
        (self.cand / "tests" / "plugins").mkdir()
        self.assertRejected("tests/plugins", "empty directory")
        (self.cand / "tests" / "plugins" / "__pycache__").mkdir()  # only caches in it: caches are not stored, so it is still empty
        self.assertRejected("tests/plugins", "empty directory")
        (self.base / "tests" / "plugins").mkdir()  # one already in the baseline is not a change
        self.assertEqual(self.gate(), [])

    def test_a_symlinked_directory_is_refused(self):
        os.symlink("/etc", self.cand / "tests/etc")
        self.assertRejected("tests/etc", "link")

    def test_pipes_and_sockets_are_refused_without_being_read(self):
        import socket
        os.mkfifo(self.cand / "tests/test_pipe.py")  # reading it hangs: not read, refused outright
        self.assertRejected("tests/test_pipe.py", "not a regular file")
        os.unlink(self.cand / "tests/test_pipe.py")
        here = os.getcwd()
        os.chdir(self.cand / "tests")  # a socket path has a length limit: make it with a relative path
        self.addCleanup(os.chdir, here)
        sock = socket.socket(socket.AF_UNIX)
        self.addCleanup(sock.close)
        sock.bind("test_sock.py")
        os.chdir(here)
        self.assertRejected("tests/test_sock.py", "not a regular file")

    def test_binary_and_unparsable_files_are_refused(self):
        write(self.cand, {"tests/added/test_bin.py": b"\xff\xfe\x00"})
        self.assertRejected("tests/added/test_bin.py")
        write(self.cand, {"tests/added/test_bin.py": "def broken(:\n"})
        self.assertRejected("tests/added/test_bin.py", "cannot be read")

    def test_executable_files_are_refused(self):
        write(self.cand, {"tests/added/test_new.py": NEW_TEST})
        os.chmod(self.cand / "tests/added/test_new.py", 0o755)
        self.assertRejected("tests/added/test_new.py", "executable")

    def test_oversized_files_are_refused(self):
        write(self.cand, {"tests/added/test_big.py": "# " + "x" * kernel_line.MAX_FILE_BYTES + "\n"})
        self.assertRejected("tests/added/test_big.py", "too big")

    def test_new_file_names_are_plain_letters_digits_and_underscores(self):
        for name in ("tests/test_a\nb.py", "tests/test_`x`.py", "tests/test_a b.py", "tests/test_é.py",
                     "tests/test_.py", "tests/test_a-b.py", "tests/test_a.b.py", "tests/test_**x**.py"):
            with self.subTest(name=name):
                write(self.cand, {name: NEW_TEST})
                problems = self.gate()
                (self.cand / name).unlink()
                self.assertTrue(problems)
                self.assertFalse(any("\n" in p or "`" in p or "**" in p for p in problems), problems)  # odd names do not reach the report as they are
        write(self.cand, {"tests/added/test_Ok_2.py": NEW_TEST})
        self.assertEqual(self.gate(), [])

    def test_a_source_encoding_declaration_is_refused(self):
        # Python honours `# coding:` on import, while the gate and the diff for a person read UTF-8: the two would see different code.
        # The one review round three measured: \\u000a in a comment is a real newline under raw_unicode_escape, so at run time X = 2.
        exploit = b"# coding: raw_unicode_escape\nX = 1\n# note \\u000aX = 2\n"
        ns = {}
        exec(compile(exploit, "x", "exec"), ns)
        self.assertEqual(ns["X"], 2)  # make sure this file really "runs other than it reads"
        for name, text in (("kernel/query.py", QUERY.encode() + b"\n"), ("tests/added/test_new.py", NEW_TEST.encode())):
            for head in (b"# coding: raw_unicode_escape\n", b"# -*- coding: latin-1 -*-\n", b"#!/usr/bin/python\n# vim: set fileencoding=utf-7 :\n",
                         b"# coding: utf-8\n", b"\xef\xbb\xbf"):
                with self.subTest(name=name, head=head):
                    write(self.cand, {name: head + text})
                    self.assertRejected(name, "encoding")
            (self.cand / name).write_bytes(text) if (self.base / name).exists() else (self.cand / name).unlink()
        write(self.cand, {"tests/added/test_new.py": exploit})
        self.assertRejected("tests/added/test_new.py", "encoding")

    def test_what_python_would_run_is_what_the_gate_parsed(self):
        # The overall safety net: parsing the way Python imports (from bytes) and parsing the UTF-8 text must give the same result.
        self.assertEqual(kernel_line._decoding_problem("x.py", "X = 1\n".encode()), "")
        self.assertIn("encoding", kernel_line._decoding_problem("x.py", b"# coding: raw_unicode_escape\nX = 1\n"))
        self.assertIn("encoding", kernel_line._decoding_problem("x.py", b"\xef\xbb\xbfX = 1\n"))

    def test_characters_a_reader_cannot_see_or_tell_apart_are_refused(self):
        # No non-ASCII outside strings and comments (look-alike names); no zero-width, direction or odd spaces in strings and comments either.
        for extra, where in (("\n\nd\u0435f_x = 1\n", "names and operators"),  # Cyrillic e
                             ("\n\ndef f():\n    return '\u200b'\n", "invisible"),
                             ("\n\n# \u202ehidden direction\n", "invisible"),
                             ("\n\ndef f():\n    return 'a\u00a0b'\n", "invisible"),  # no-break space
                             ("\n\ndef f():\n    return 'a\ufeffb'\n", "invisible"),
                             ("\n\nX = '\u200f'\n", "invisible"),
                             ("\n\nX = 1\x0c\n", "invisible"),
                             ("\n\nX = '\x1b[2J'\n", "invisible")):
            with self.subTest(extra=extra):
                self.edit_query(extra)
                self.assertRejected("kernel/query.py", where)
        write(self.cand, {"tests/added/test_new.py": NEW_TEST + "\n# z\u200dw\n"})
        self.assertRejected("tests/added/test_new.py", "invisible")
        (self.cand / "tests/added/test_new.py").unlink()
        self.edit_query("\n\n# 中文注释：照常\nX = '中文字符串，全角标点也行'\n")
        self.assertEqual(self.gate(), [])

    def test_only_listed_characters_are_allowed_even_inside_strings_and_comments(self):
        # The invisible and look-alike characters review round four listed: a blocklist can never be complete, so it became an allowlist.
        for cp in (0x3164, 0x115F, 0x1160, 0xFFA0, 0x2800, 0x034F, 0x17B4, 0xFE0F, 0xE0101, 0xFF02, 0xFF03,
                   0x3000, 0xFF1F, 0x00E9, 0x0430, 0x1F600):
            for extra in (f"\n\nX = 'a{chr(cp)}b'\n", f"\n\n# a{chr(cp)}b\n"):
                with self.subTest(cp=hex(cp), extra=extra[:6]):
                    self.edit_query(extra)
                    self.assertRejected("kernel/query.py", "allowed set")
            write(self.cand, {"tests/added/test_new.py": NEW_TEST + f"\n# a{chr(cp)}b\n"})
            self.edit_query("")
            self.assertRejected("tests/added/test_new.py", "allowed set")
            (self.cand / "tests/added/test_new.py").unlink()
        allowed = "中文字、标点。逗号，冒号：分号；括号（）引号“”‘’破折号——省略号……书名号《》"
        self.edit_query(f"\n\n# {allowed}\nX = '{allowed}'\n")
        self.assertEqual(self.gate(), [])

    def test_things_hidden_far_to_the_right_or_behind_a_semicolon_are_refused(self):
        self.assertLessEqual(kernel_line.MAX_REVIEW_LINE_CHARS, 160)
        for extra, why in (("\n\nx = 1" + " " * 100 + "; X = 2\n", "spaces"),
                           ("\n\nx = 1      # far away\n", "spaces"),
                           ("\n\nY = 'a      b'\n", "spaces"),
                           ("\n\nx = 1; X = 2\n", "semicolons"),
                           ("\n\ndef f():\n    a = 1; return a\n", "semicolons"),
                           ("\n\nX = '" + "x" * 160 + "'\n", "too long")):
            with self.subTest(extra=extra[:30]):
                self.edit_query(extra)
                self.assertRejected(why)
        write(self.cand, {"tests/added/test_new.py": NEW_TEST + "\nx = 1      # far\n"})
        self.edit_query("")
        self.assertRejected("tests/added/test_new.py", "spaces")
        (self.cand / "tests/added/test_new.py").unlink()
        # Aligned comments that were already there do not get in the way: only lines written this time count
        aligned = QUERY + "\n\nA = 1          # aligned like this before\n"
        (self.base / "kernel/query.py").write_text(aligned)
        (self.cand / "kernel/query.py").write_text(aligned + "\n\nB = 2  # ok; semicolons in strings and comments do not count\n")
        self.assertEqual(self.gate(), [])

    def test_tabs_are_refused_everywhere(self):
        # Measured in review round five: 120 tabs at the start of a continuation line count as 120 characters for the
        # gate but show beyond column 970. .py always uses spaces.
        for name, body in (("list continuation", "import os\nx = [1,\n" + "\t" * 120 + "os.getpid()]\n"),
                           ("backslash continuation", "import os\nx = 1 + \\\n" + "\t" * 100 + "os.getpid()\n"),
                           ("tab indent", "def f():\n\treturn 1\n"),
                           ("mid-line", "x = 1\t# far\n"),
                           ("in a string", "x = 'a\tb'\n")):
            with self.subTest(name):
                write(self.cand, {"tests/added/test_new.py": body})
                self.assertRejected("tests/added/test_new.py", "allowed set", "U+0009")
        self.edit_query("\n\ndef f():\n\treturn 1\n")
        self.assertRejected("kernel/query.py", "U+0009")

    def test_leading_whitespace_counts_and_is_capped(self):
        cap = kernel_line.MAX_LEADING_SPACES
        for name, body in (("150 spaces before a continuation", "import os\nx = [1,\n" + " " * 150 + "os.getpid()]\n"),
                           ("spaces before a backslash continuation", "import os\nx = 1 + \\\n" + " " * (cap + 1) + "os.getpid()\n"),
                           ("a line of only spaces", "x = 1\n" + " " * 150 + "\n"),
                           ("just over the cap", "x = [1,\n" + " " * (cap + 1) + "2]\n")):
            with self.subTest(name):
                write(self.cand, {"tests/added/test_new.py": body})
                self.assertRejected("tests/added/test_new.py", "starts with more than")
        write(self.cand, {"tests/added/test_new.py": "x = [1,\n" + " " * cap + "2]\n"})
        self.assertEqual(self.gate(), [])

    def test_width_is_measured_as_displayed(self):
        # A Chinese character takes two columns: 150 of them are 300 columns.
        self.assertEqual(kernel_line.width("ab中文，"), 8)
        self.assertEqual(kernel_line.width("“”‘’—…"), 12)  # the "depends on the font" kind (curly quotes, dashes, ellipses) counts two
        write(self.cand, {"tests/added/test_new.py": "x = ['" + "\u2014" * 135 + "', 1]\n"})
        self.assertRejected("too long")
        write(self.cand, {"tests/added/test_new.py": "x = '" + "中" * 150 + "'\n"})
        self.assertRejected("too long")
        write(self.cand, {"tests/added/test_new.py": "x = '" + "中" * 70 + "'\n"})
        self.assertEqual(self.gate(), [])
        write(self.cand, {"tests/added/test_new.py": "x = 1  # " + "." * 160 + "\n"})
        self.assertRejected("too long")
        # The margin is given by the real prefix: a diff line has only one "+" in front, not a six-column line number
        # (review round seven: a 165-column line got through)
        cap = kernel_line.MAX_REVIEW_LINE_CHARS
        for n, ok in ((cap, True), (cap + 1, False), (cap + 5, False)):
            with self.subTest(n=n):
                write(self.cand, {"tests/added/test_new.py": "x = '" + "y" * (n - 6) + "'\n"})
                self.assertEqual(self.gate() == [], ok, self.gate())
        (self.cand / "tests/added/test_new.py").unlink()
        for n, ok in ((cap, True), (cap + 1, False)):
            with self.subTest(edited=n):
                self.edit_query("\n\nY = '" + "y" * (n - 6) + "'\n")
                self.assertEqual(self.gate() == [], ok, self.gate())

    def test_a_change_costs_what_it_changes_however_long_the_file_is(self):
        guide = "docs/operator-guide.md"
        lines = [f"Line {i}." for i in range(3 * kernel_line.MAX_REVIEW_LINES)]
        write(self.base, {guide: "\n".join(lines)})
        write(self.cand, {guide: "\n".join([*lines[:900], "A new line.", *lines[900:]])})
        self.assertEqual(self.gate(), [])
        self.assertEqual(kernel_line.review_lines(self.base, self.cand)[2:],
                         [f" Line {i}." for i in range(890, 900)] + ["+A new line."] + [f" Line {i}." for i in range(900, 910)])

    def test_what_the_approver_sees_holds_the_whole_change(self):
        """The rows shown for a changed file, with what they skip, give the old file and the new one."""
        dice = random.Random(7)
        was = [f"x{i % 40} = {i % 7}" for i in range(400)]
        for _ in range(30):
            now = list(was)
            for _ in range(dice.randint(1, 8)):
                at = dice.randrange(len(now))
                now[at:at + dice.randint(0, 5)] = [f"y{dice.randrange(40)} = 1" for _ in range(dice.randint(0, 5))]
            write(self.base, {"kernel/query.py": "\n".join(was)})
            write(self.cand, {"kernel/query.py": "\n".join(now)})
            for mode in ({}, {"scope_all": True}):
                sides, at = {"-": [], "+": []}, 0
                for row in kernel_line.review_lines(self.base, self.cand, **mode)[1:]:
                    if row.startswith("==="):
                        break
                    if hunk := re.match(r"@@ -(\d+)(,0)?", row):
                        start = int(hunk[1]) - (not hunk[2])
                        sides, at = {sign: side + was[at:start] for sign, side in sides.items()}, start
                    else:
                        for sign, side in sides.items():
                            side += [row[1:]] if row[0] in " " + sign else []
                        at += row[0] in " -"
                self.assertEqual([side + was[at:] for side in sides.values()], [was, now])

    def test_lines_that_a_quote_far_above_them_turned_into_text_are_named(self):
        code = "def gate(x):\n" + "".join(f"    if x == {i}:\n        return {i}\n" for i in range(30))
        off = code.replace("    if x == 3:", "    '''\n    if x == 3:").replace("    if x == 27:", "    '''\n    if x == 27:")
        for was, now, says in ((code, off, "were code and are inside a string now: 9 to 56"),
                               (off, code, "were inside a string and are code now: 8 to 55")):
            write(self.base, {"kernel/query.py": was})
            write(self.cand, {"kernel/query.py": now})
            for mode in ({}, {"scope_all": True}, {"in_core": ("kernel/query.py",)}):
                with self.subTest(says=says, mode=mode):
                    rows = kernel_line.review_lines(self.base, self.cand, **mode)
                    self.assertIn(f"**lines that did not change, {says}**", rows)
                    self.assertIn("changed definitions: gate", rows)
                    self.assertTrue([r for r in rows if r.startswith("@@") and r.endswith("@@ starts in gate")], rows)

    def test_a_change_that_leaves_all_other_lines_what_they_were_names_none(self):
        write(self.base, {"kernel/query.py": 'def one():\n    """One."""\n\n    return 1\n'})
        write(self.cand, {"kernel/query.py": 'def one():\n    """One.\n\n    And more.\n    """\n\n    return 1\n'})
        self.assertNotIn("did not change", "\n".join(kernel_line.review_lines(self.base, self.cand)))

    def test_a_core_file_gets_three_lines_around_a_change_and_the_definition_in_full(self):
        was = "def one():\n" + "".join(f"    x{i} = {i}\n" for i in range(30))
        write(self.base, {"kernel/query.py": was})
        write(self.cand, {"kernel/query.py": was.replace("x15 = 15", "x15 = 0")})
        rows = kernel_line.review_lines(self.base, self.cand, ("kernel/query.py",))
        self.assertEqual(rows[2:10], [f"     x{i} = {i}" for i in (12, 13, 14)] + ["-    x15 = 15", "+    x15 = 0"] + [f"     x{i} = {i}" for i in (16, 17, 18)])
        self.assertIn("--- one in kernel/query.py: after (lines 1 to 31) ---", rows)

    def test_a_line_that_would_not_show_in_full_is_refused(self):
        # < and & expand before a person sees them: a run of < at the start of a line pushes the code after it beyond
        # the display cap. Length counts after expanding; over it is refused.
        self.edit_query("\n\nX = ['" + "<" * 50 + "', 2]\n")
        self.assertRejected("too long")
        self.edit_query("\n\nX = '" + "&" * 20 + "'\n")
        self.assertEqual(self.gate(), [])

    def test_letters_and_marks_that_show_as_nothing_are_written_out_too(self):
        for c in "\u034f\u115f\u1160\u17b4\u180b\u2800\u3164\ufe0f\uffa0\U000e0101":
            self.assertEqual(kernel_line.visible(f"a{c}b"), f"a{c.encode('unicode_escape').decode()}b")
        self.assertEqual(kernel_line.visible("e\u0301 \u0e01\u0e34 \u4e2d\u6587"), "e\u0301 \u0e01\u0e34 \u4e2d\u6587", "a mark that can be seen stays")

    def test_text_shown_to_people_keeps_odd_characters_visible(self):
        shown = kernel_line.clean("a\x1b[31mb\u202ec\u200bd\x00e\tf\ng<h&i\r")
        self.assertEqual(shown, "a\\x1b[31mb\\u202ec\\u200bd\\x00e\tf\ng&lt;h&amp;i\\r")

    def test_what_changed_is_labelled_honestly(self):
        data = (self.base / "kernel/query.py").read_bytes()
        (self.cand / "kernel/query.py").write_bytes(data.replace(b"\n", b"\r\n"))
        text = "\n".join(kernel_line.review_lines(self.base, self.cand))
        self.assertNotIn("executable mode", text)
        self.assertIn("\\r", kernel_line.review_text(self.base, self.cand))  # the line ending changed, and it shows
        (self.cand / "kernel/query.py").write_bytes(data.rstrip(b"\n"))
        text = "\n".join(kernel_line.review_lines(self.base, self.cand))
        self.assertNotIn("executable mode", text)
        self.assertIn("end of the file", text)
        (self.cand / "kernel/query.py").write_bytes(data)
        os.chmod(self.cand / "kernel/query.py", 0o755)
        self.assertIn("executable mode", "\n".join(kernel_line.review_lines(self.base, self.cand)))

    def test_more_than_a_person_can_read_is_refused_not_cut(self):
        # The approver must read the whole diff; too much to read is refused, not cut.
        many = "".join(f"\n\ndef f{i}():\n    return {i}\n" for i in range(kernel_line.MAX_REVIEW_LINES // 3))
        self.edit_query(many)
        self.assertRejected("too big for a person to read", str(kernel_line.MAX_REVIEW_LINES))
        self.edit_query("\n\nX = '" + "x" * (kernel_line.MAX_REVIEW_LINE_CHARS + 1) + "'\n")
        self.assertRejected("too long")
        self.edit_query("\n\ndef one():\n    return 1\n")
        self.assertEqual(self.gate(), [])
        text = kernel_line.review_text(self.base, self.cand)
        self.assertIn("+def one():", text)

    def test_execute_bit_changes_anywhere_are_seen(self):
        os.chmod(self.cand / "kernel/launcher.py", 0o755)  # not one character of content changed; only the executable bit was added
        self.assertRejected("kernel/launcher.py")
        self.assertNotEqual(kernel_line.files(self.base)["kernel/launcher.py"],
                            kernel_line.files(self.cand)["kernel/launcher.py"])

    def test_new_tests_may_only_import_stdlib_kernel_and_tests(self):
        write(self.cand, {"tests/added/test_new.py": "import requests\n" + NEW_TEST})
        self.assertRejected("tests/added/test_new.py", "requests")
        write(self.cand, {"tests/added/test_new.py": "from sia import commands\n" + NEW_TEST})
        self.assertRejected("tests/added/test_new.py", "sia")


class KernelNotesFitTheLine(Case):
    """The line cap is for what the candidate wrote. Notes the Kernel writes about a candidate (headers, lists of
    definitions, what the shape check saw) wrap onto continuation rows and never cause a refusal (Run a-0535, a-0523)."""

    def scope_all(self) -> list[str]:
        return kernel_line.gate(self.base, self.cand, scope_all=True)

    def rows(self, *rels: str) -> list[str]:
        return kernel_line.review_lines(self.base, self.cand, rels)

    def assertEveryRowFits(self, rows: list[str]) -> None:
        for row in rows:
            self.assertLessEqual(kernel_line.width(kernel_line.clean(row)), kernel_line.MAX_REVIEW_LINE_CHARS, row)

    def assertShownWhole(self, rows: list[str], note: str) -> None:
        """note reads exactly, on one row and the continuation rows right under it (their mark taken off)."""
        logical = []
        for row in rows:
            if row.startswith(kernel_line.CONTINUED):
                logical[-1] += row[len(kernel_line.CONTINUED):]
            else:
                logical.append(row)
        self.assertIn(note, logical)

    def test_a_note_about_a_stored_imported_name_does_not_refuse_the_candidate(self):
        # Run a-0535: the candidate imported `now` and the Kernel's note about one bare use of it was 188 columns.
        self.edit_query("\n\ndef start_new(now):\n    return not now\n")
        text = (self.cand / "kernel/query.py").read_text(encoding="utf-8")
        (self.cand / "kernel/query.py").write_text(
            text.replace("from kernel import versions as _versions\n",
                         "from kernel import versions as _versions\nfrom kernel.records import now\n"), encoding="utf-8")
        self.assertEqual(self.scope_all(), [])
        rows = self.rows("kernel/query.py")
        self.assertEveryRowFits(rows)
        notes = kernel_line.shape_notes("kernel/query.py", QUERY, (self.cand / "kernel/query.py").read_text())
        loose = [n for n in notes if "stores or passes on" in n and " now " in n]
        self.assertEqual(len(loose), 1, notes)
        self.assertShownWhole(rows, "- " + loose[0].split(". The shape check refuses it")[0])

    def test_notes_about_an_annotation_and_an_argument_in_an_edited_test_do_not_refuse_it(self):
        # Run a-0523: `root: Path` and `seed(REPO)` in an existing test each made a 199-column Kernel note.
        (self.cand / "tests/test_old.py").write_text(
            "import unittest\nfrom pathlib import Path\n\nfrom tests.test_kernel_line import REPO, write\n\n\n"
            "def seed(root: Path) -> None:\n    write(root, {})\n\n\nclass T(unittest.TestCase):\n"
            "    def test_a(self):\n        seed(REPO)\n        self.assertTrue(True)\n", encoding="utf-8")
        self.assertEqual(self.scope_all(), [])
        rows = self.rows("tests/test_old.py")
        self.assertEveryRowFits(rows)
        for name in ("Path", "REPO"):
            self.assertTrue(any(f"the imported {name}" in row for row in rows), name)

    def test_long_headers_and_lists_wrap_too(self):
        # Run a-0506: "--- <Class.method> removed from <path> (lines ... before) ---" was itself over the cap.
        rel = "tests/test_streak_of_two_runs_finishing_in_the_same_second.py"
        method = "test_two_runs_that_finish_in_the_same_second_still_count_as_a_streak_of_two"
        old = f"import unittest\n\n\nclass SameSecond(unittest.TestCase):\n    def {method}(self):\n        pass\n\n" \
              "    def test_kept(self):\n        pass\n"
        write(self.base, {rel: old})
        write(self.cand, {rel: old.replace(f"    def {method}(self):\n        pass\n\n", "")})
        self.assertEqual(self.scope_all(), [])
        rows = self.rows(rel)
        self.assertEveryRowFits(rows)
        self.assertShownWhole(rows, f"--- SameSecond.{method} removed from {rel} (lines 5 to 6 before) ---")

    def test_a_candidate_line_over_the_cap_is_refused_by_its_file_and_line(self):
        long = "X = '" + "x" * (kernel_line.MAX_REVIEW_LINE_CHARS - 5) + "'"
        self.edit_query(f"\n\n{long}\n")
        n = (QUERY + f"\n\n{long}\n").split("\n").index(long) + 1
        for problems in (self.gate(), self.scope_all()):
            self.assertEqual(len(problems), 1, problems)
            self.assertIn("too long", problems[0])
            self.assertIn(f"kernel/query.py:{n}", problems[0])
            self.assertNotIn("added ", problems[0])
        shutil.copy2(self.base / "kernel/query.py", self.cand / "kernel/query.py")
        write(self.cand, {"tests/added/test_new.py": NEW_TEST + f"\n{long}\n"})
        n = (NEW_TEST + f"\n{long}\n").split("\n").index(long) + 1
        self.assertRejected("too long", f"tests/added/test_new.py:{n}")

    def test_an_imported_name_too_long_for_a_line_is_the_candidates_line_not_the_kernels_note(self):
        name = "v" * kernel_line.MAX_REVIEW_LINE_CHARS
        line = f"from kernel import versions as {name}"
        self.edit_query(f"\n{line}\n\n\ndef keep():\n    return [{name}]\n")
        n = (QUERY + f"\n{line}\n").split("\n").index(line) + 1
        problems = self.scope_all()
        self.assertEqual(len(problems), 1, problems)
        self.assertIn(f"kernel/query.py:{n}", problems[0])
        self.assertNotIn("added ", problems[0])

    def test_a_name_the_kernel_joins_from_short_lines_is_shown_whole_across_rows(self):
        # Every line the candidate wrote fits; only the dotted name the Kernel puts together from them does not.
        # Nothing the candidate wrote is over the cap, so it passes, and the approver still reads the whole name.
        a, b = "a" * 100, "b" * 100
        self.edit_query(f"\n\nX = (_versions\n     .{a}\n     .{b})\n")
        self.assertEqual(self.scope_all(), [])
        rows = self.rows("kernel/query.py")
        self.assertEveryRowFits(rows)
        notes = kernel_line.shape_notes("kernel/query.py", QUERY, (self.cand / "kernel/query.py").read_text())
        chain = [n for n in notes if f"_versions.{a}.{b}" in n]
        self.assertEqual(len(chain), 1, notes)
        self.assertShownWhole(rows, "- " + chain[0].split(". The shape check refuses it")[0])

    def test_a_joined_name_too_long_to_read_is_refused_where_it_starts(self):
        # Each line fits, but the Kernel would write the whole name out (in scope all and the core tier).
        line = "import a." + "\\\n".join(["a." * 70] * (kernel_line.MAX_NAME // 140 + 1)) + "a"
        self.edit_query("\n" + line + "\n")
        n = (QUERY + "\n").count("\n") + 1
        for problems in (self.gate(), self.scope_all()):
            self.assertEqual(len(problems), 1, problems)
            self.assertIn(f"kernel/query.py:{n}", problems[0])
            self.assertIn(str(kernel_line.MAX_NAME), problems[0])
        self.edit_query("\nX = (_versions\n     ." + "a" * 150 + "\n     ." + "b" * 150 + ")\n")
        self.assertEqual(self.scope_all(), [])  # 310 characters: under MAX_NAME, so shown folded

    def test_a_very_long_joined_name_is_decided_at_once(self):
        # Folding is linear: a 24,000-character name used to take hours to fold three times over (3,000 took 53 s).
        # Both checks count this process's CPU time, so a busy machine does not fail them (a 1 s wall-clock limit
        # once took 1.9 s under parallel load). Most of the gate's time here is Python's own parser, which is
        # quadratic in a chain this long, so the bound on the gate is loose and the fold's own growth is checked
        # on its own: a name eight times longer folds in about eight times the time, where quadratic would be 64.
        self.edit_query("\nimport a." + "\\\n".join(["a." * 70] * 172) + "a\n")
        began = time.process_time()
        problems = self.scope_all()
        rows = self.rows("kernel/query.py")
        self.assertLess(time.process_time() - began, 10.0)
        self.assertIn("kernel/query.py:10", problems[0])
        self.assertEveryRowFits(rows)
        short, long = (least_cpu(lambda: kernel_line._fit("added an import of a." + "a." * n)) for n in (1_500, 12_000))
        self.assertLess(long / short, 24, f"folding 8x the name took {long / short:.1f}x the time")

    def test_a_path_too_long_for_its_header_row_is_refused_by_name(self):
        rel = "tests/added/test_" + "q" * 200 + ".py"
        write(self.cand, {rel: NEW_TEST})
        for problems in (self.gate(), self.scope_all()):
            self.assertEqual(len(problems), 1, problems)
            self.assertIn("too long", problems[0])
            self.assertIn(rel[:100], problems[0])

    def test_continuation_rows_cannot_be_forged_by_the_candidate(self):
        # The mark that starts a continuation row is one the candidate cannot write, and the only rows that get
        # continued are the Kernel's: a candidate row over the cap is refused (above), never folded.
        self.edit_query(f"\n\n# {kernel_line.CONTINUED}added an import of os\n")
        self.assertRejected("kernel/query.py", "allowed set")
        self.edit_query("\n\ndef start_new(now):\n    return not now\n")
        text = (self.cand / "kernel/query.py").read_text(encoding="utf-8")
        (self.cand / "kernel/query.py").write_text("from kernel.records import now\n" + text, encoding="utf-8")
        self.assertEqual(self.scope_all(), [])
        rows = self.rows("kernel/query.py")
        folded = [i - 1 for i, row in enumerate(rows) if row.startswith(kernel_line.CONTINUED)
                  and not rows[i - 1].startswith(kernel_line.CONTINUED)]
        notes = kernel_line.shape_notes("kernel/query.py", QUERY, (self.cand / "kernel/query.py").read_text())
        loose = [n for n in notes if "stores or passes on" in n]
        self.assertEqual(len(folded), len(loose), rows)
        for i in folded:
            self.assertTrue(rows[i].startswith("- kernel/query.py:") and "stores or passes on" in rows[i], rows[i])


class ShapeCheck(Case):
    """The shape check: in a file that may change, an imported name may only be used as it is (name.attr, name(...)); no new imports, new classes,
    new attribute names, double underscores or assignments to other objects. A rough screen against obvious overreach,
    not a security boundary: that is the approver reading the diff."""

    def test_every_bypass_the_second_review_ran_is_refused(self):
        bypasses = (
            "m = _versions\n    m.shutil.copy(a, b)",
            "[_versions][0].shutil.copy(a, b)",
            "(_versions or 0).os.listdir(a)",
            "(lambda: _versions)()",
            "(m := _versions)",
            "for m in (_versions,):\n        pass",
            "__builtins__['ex' + 'ec']('x = 1')",
            "__builtins__['get' + 'attr'](a, 'b')",
            "__loader__.get_data(a)",
            "_Path('/any').read_text()",
            "store = _versions.VersionStore(_Path(a))\n    store.set_current(1)",
            "_Path(a).lchmod(0o777)",
            "'{0.__class__.__init__.__globals__}'.format(a)",
            "f(_versions)",
            "return _versions",
            "x = {'m': _versions}",
            "x = [m for m in [_Path]]",
            "g = _versions.VersionStore",  # taken off and stored: what it is used for later cannot be seen
            "a.b.c.d = 1",
            "print(*[_versions])",
            "del _versions",
        )
        for body in bypasses:
            with self.subTest(body=body):
                self.edit_query(f"\n\ndef f(a=None, b=None):\n    {body}\n")
                self.assertRejected("kernel/query.py", "added")
        for extra in ("def f(m=_versions):\n    return m.shutil.copy(1, 2)\n",
                      "class A:\n    def f(self, v):\n        self.VersionStore = v\n\n\nA.f(_versions, None)\n",
                      "class A:\n    pass\n",
                      "global_alias = _versions\n",
                      "def f(o):\n    return o.__class__\n",
                      "def __getattr__(name):\n    return 1\n"):
            with self.subTest(extra=extra):
                self.edit_query("\n\n" + extra)
                self.assertRejected("kernel/query.py", "added")

    def test_three_argument_type_and_new_builtin_calls_are_refused(self):
        for body in ("T = type('T', (), {})", "print(a)", "chr(65)", "dir(a)", "super(a)", "bytes(a)", "map(str, a)",
                     "help(a)", "object()", "p = print", "x = [open][0]", "y = {'f': chr}", "return type",
                     "type(*a)", "type(**a)", "type(a, *a)"):
            with self.subTest(body=body):
                self.edit_query(f"\n\ndef f(a=None):\n    {body}\n")
                self.assertRejected("kernel/query.py", "added")
        with_print = QUERY + "\n\ndef say(a):\n    print(a)\n"
        (self.base / "kernel/query.py").write_text(with_print)
        (self.cand / "kernel/query.py").write_text(with_print + "\n\ndef again(a):\n    print(a, a)\n")
        self.assertEqual(self.gate(), [])  # a builtin the file already used may be used again
        (self.base / "kernel/query.py").write_text(QUERY)
        self.edit_query("\n\ndef f(a):\n    while True:\n        raise SystemExit\n")
        self.assertEqual(self.gate(), [])  # these two are left alone (a ruling): left for a person to read
        self.edit_query("\n\ndef f(a):\n    raise SystemExit from print\n")
        self.assertRejected("added")
        # Only exception classes are exempt: another builtin name after raise still counts as new (review round five measured that raise print(a) got through)
        for body in ("raise print(a)", "raise memoryview(a)", "raise open", "raise type(a)(a)"):
            with self.subTest(body=body):
                self.edit_query(f"\n\ndef f(a):\n    {body}\n")
                self.assertRejected("added")
        self.edit_query("\n\ndef f(a):\n    raise ValueError(a)\n")
        self.assertEqual(self.gate(), [])

    def test_rebinding_a_builtin_exception_name_is_refused(self):
        # The exemption goes by name: bind an exception's name to something else, and raising it calls any object. Every rebinding is refused.
        for body in ("def f(a, KeyError=None):\n    raise KeyError(a)",
                     "def f(a):\n    for OSError in a:\n        raise OSError(a)",
                     "def f(a):\n    ValueError = a\n    raise ValueError(a)",
                     "def f(a):\n    with a as TypeError:\n        raise TypeError(a)",
                     "def f(a):\n    try:\n        a()\n    except a as KeyError:\n        raise KeyError(a)",
                     "def KeyError(a):\n    return a",
                     "class OSError:\n    pass",
                     "def f(a):\n    global ValueError\n    raise ValueError(a)",
                     "def f(a):\n    def g():\n        nonlocal a\n        return a\n    return g",
                     "def f(*KeyError):\n    raise KeyError()",
                     "def f(**OSError):\n    raise OSError()",
                     "def f(a):\n    if (ValueError := a):\n        raise ValueError(a)",
                     "def f(a):\n    return [KeyError for KeyError in a]",
                     "def f(a):\n    del ValueError",
                     "def f(a):\n    match a:\n        case [*KeyError]:\n            raise KeyError(a)",
                     "def f(a):\n    match a:\n        case {'k': OSError}:\n            raise OSError(a)"):
            with self.subTest(body=body):
                self.edit_query("\n\n" + body + "\n")
                if "nonlocal a" in body:
                    self.assertNotIn("builtin exception", "\n".join(self.gate()))  # not an exception name: this rule does not apply
                else:
                    self.assertRejected("builtin exception name")

    def test_ordinary_edits_in_the_shapes_already_there_pass(self):
        self.edit_query("\n\ndef count(kernel_dir, limit=10):\n"
                        "    found = _versions.VersionStore(_Path(kernel_dir)).numbers()\n"
                        "    total = 0\n    for n in found:\n        if n > limit:\n            total += 1\n"
                        "    return {'total': total, 'all': [n for n in found]}\n")
        self.assertEqual(self.gate(), [])

    def test_new_imports_are_refused(self):
        for line, name in (("import os\n", "os"), ("import subprocess as sp\n", "subprocess"),
                           ("from kernel import launcher\n", "launcher"), ("from pathlib import PurePath\n", "PurePath"),
                           ("def f():\n    import socket\n", "socket"), ("from . import kernels\n", "kernels")):
            with self.subTest(line=line):
                self.edit_query("\n" + line)
                self.assertRejected("kernel/query.py", "import", name)

    def test_existing_imports_may_be_kept_and_reordered(self):
        (self.cand / "kernel/query.py").write_text(
            '"""Read-only queries."""\nfrom kernel import versions as _versions\nfrom pathlib import Path as _Path\n\n\n'
            "def versions(kernel_dir):\n    return _versions.VersionStore(_Path(kernel_dir)).numbers()\n")
        self.assertEqual(self.gate(), [])

    def test_new_dangerous_calls_are_refused(self):
        for body in ("open('/tmp/x', 'w')", "eval('1')", "exec('x=1')", "__import__('os')", "compile('1', 's', 'eval')",
                     "setattr(_versions, 'X', 1)", "getattr(_versions, 'os')", "globals()['x'] = 1",
                     "_Path('x').write_text('y')", "_Path('x').unlink()", "_Path('x').rename('y')",
                     "_versions.os.system('id')", "_versions.shutil.rmtree('/x')", "_versions.os._exit(0)",
                     "_versions.sys.modules['kernel.launcher']", "_versions.os.environ['A']",
                     "_versions.__dict__['X']", "().__class__.__subclasses__()", "e = eval"):
            with self.subTest(body=body):
                self.edit_query(f"\n\ndef f():\n    {body}\n")
                self.assertRejected("kernel/query.py", "added")

    def test_assigning_to_another_modules_attributes_is_refused(self):
        for body in ("_versions.VersionStore = None", "_versions.VersionStore.numbers = lambda self: []",
                     "del _versions.VersionStore", "_versions.X += 1"):
            with self.subTest(body=body):
                self.edit_query(f"\n\ndef f():\n    {body}\n")
                self.assertRejected("kernel/query.py", "assignment")

    def test_assigning_to_self_in_a_class_that_was_already_there_is_fine(self):
        with_class = QUERY + "\n\nclass C:\n    def set(self):\n        self.x = 1\n"
        (self.base / "kernel/query.py").write_text(with_class)
        (self.cand / "kernel/query.py").write_text(with_class + "\n    def more(self):\n        self.y = 2\n")
        self.assertEqual(self.gate(), [])

    def test_reaching_another_module_through_an_imported_one_is_refused(self):
        # The three forms an independent review measured to pass with no mark, plus "take an alias first, then use it".
        for body in ("_versions.filelock.replace_text(path, text)", "_versions.shutil.copy(a, b)",
                     "_versions.shutil.unpack_archive(a, b)", "m = _versions.filelock\n    m.replace_text(path, text)",
                     "f = _versions.shutil"):
            with self.subTest(body=body):
                self.edit_query(f"\n\ndef f(path, text, a, b):\n    {body}\n")
                self.assertRejected("kernel/query.py", "added")

    def test_what_an_imported_name_was_already_used_for_may_be_used_again(self):
        self.edit_query("\n\ndef again(kernel_dir):\n    return _versions.VersionStore(_Path(kernel_dir))\n")
        self.assertEqual(self.gate(), [])

    def test_self_is_only_special_as_the_first_parameter_of_a_method(self):
        for body in ("def f():\n    self = _versions\n    self.VersionStore = None\n",
                     "def f(self):\n    self.VersionStore = None\n",  # not a method
                     "class C:\n    def m(self):\n        self = _versions\n        self.VersionStore = None\n",
                     "class C:\n    def m(self):\n        def g(self):\n            self.VersionStore = None\n        g(_versions)\n",
                     "class C:\n    def m(this, cls):\n        cls.VersionStore = None\n",
                     "cls = _versions\ncls.VersionStore = None\n"):
            with self.subTest(body=body):
                self.edit_query("\n\n" + body)
                self.assertRejected("kernel/query.py", "assignment")

    def test_what_the_base_already_does_may_stay_but_not_grow(self):
        with_open = QUERY + "\n\ndef read(p):\n    with open(p) as f:\n        return f.read()\n"
        (self.base / "kernel/query.py").write_text(with_open)
        (self.cand / "kernel/query.py").write_text(with_open + "\n\ndef g():\n    return 1\n")
        self.assertEqual(self.gate(), [])
        (self.cand / "kernel/query.py").write_text(with_open + "\n\ndef g(p):\n    return open(p)\n")
        self.assertRejected("kernel/query.py", "open")

    def test_the_problem_says_which_line(self):
        self.edit_query("\n\ndef f():\n    eval('1')\n")
        self.assertRejected(f"kernel/query.py:{len(QUERY.splitlines()) + 4}")


class TheRealLists(unittest.TestCase):
    """The lists in the repo themselves."""

    def test_the_repository_passes_against_itself(self):
        self.assertEqual(kernel_line.gate(REPO, REPO), [])

    def test_lists_in_the_file_are_the_ones_in_use(self):
        self.assertEqual(kernel_line.load_rules(REPO), kernel_line.RULES)

    # Existing files the Kernel Line can change now, written out one by one. The lists "open by default under a folder", so whoever adds a new Kernel file
    # must either put it in FROZEN or write it here: this test forces a decision, so nothing opens quietly.
    OPEN = (
        "docs/build-your-own-line.md", "docs/developer-guide.md", "docs/linux/vm-test.sh", "docs/operator-guide.md",
        "docs/research/lauren-tan-engineering-philosophy.md",
        "kernel/query.py", "kernel/sia_switch.py",
    )

    def test_every_existing_kernel_file_but_the_listed_ones_is_closed(self):
        rules = kernel_line.RULES
        still_open = [rel for rel in kernel_line.files(REPO)
                      if kernel_line.ownership.is_kernel(rel) and not kernel_line.verdict(rel, True, rules)]
        self.assertEqual(sorted(still_open), sorted(self.OPEN))

    def test_frozen_entries_name_things_that_exist(self):
        later = {".github/"}  # made only once this moves to "the user approves on GitHub in person" (ADR-0023 point 7)
        missing = [e for e in kernel_line.RULES.frozen
                   if e not in later and not (REPO / e.rstrip("/")).exists()]
        self.assertEqual(missing, [])

    def test_the_bottom_lines_are_frozen(self):
        for rel in ("kernel/kernel_line.py", "kernel/ownership.py", "kernel/launcher.py", "kernel/limits.py",
                    "kernel/supervisor.py", "kernel/kernels.py", "kernel/versions.py", "kernel/version_flow.py",
                    "kernel/claude_login.py", "kernel/github_channel.py", "kernel/publish.py", "kernel/decision.py",
                    "kernel/cli.py", "bin/sia", "guard/logic.py", ".github/CODEOWNERS", "kernel/vendor/x/y.md",
                    "kernel/roundtrip_check.py", "kernel/kernel_approval.py", "kernel/gates.py",
                    "kernel/kernel_summary.py", "kernel/kernel_flow.py", "kernel/kernel_gate.py", "kernel/kernel_box.py",
                    "kernel/kernel_checks.py", "kernel/kernel_pr.py", "kernel/triage.py",
                    "kernel/workflow_host.py", "kernel/review_copy.py", "kernel/order_ops.py",
                    "kernel/order_queue.py", "kernel/dispatch.py", "kernel/ops.py", "kernel/parallel.py",
                    "kernel/desks.py", "kernel/keeper.py", "kernel/keeper_policy.md", "kernel/records.py",
                    "kernel/projects.py", "kernel/line_packages.py", "kernel/project_tree.py",
                    "kernel/project_flow.py", "kernel/agents.py", "kernel/boundaries.py", "kernel/login_check.py",
                    "bin/test", "docs/adr/0023-kernel-line-old-kernel-gates-approver-is-a-slot.md"):
            with self.subTest(rel=rel):
                self.assertIn("core list", kernel_line.verdict(rel, True, kernel_line.RULES))
                self.assertIn("core list", kernel_line.verdict(rel, False, kernel_line.RULES))

    def test_every_file_that_can_push_or_merge_on_github_is_frozen(self):
        # No hard gate on GitHub (the Kernel holds an admin login): every code path that can push or merge must be on the core list.
        words = ('"push"', "merge_pr", 'find("gh")', "git_remote", "auth git-credential")
        for f in sorted((REPO / "kernel").glob("*.py")):
            text = f.read_text(encoding="utf-8")
            if any(w in text for w in words):
                rel = f"kernel/{f.name}"
                with self.subTest(rel=rel):
                    self.assertIn("core list", kernel_line.verdict(rel, True, kernel_line.RULES))


if __name__ == "__main__":
    unittest.main()
