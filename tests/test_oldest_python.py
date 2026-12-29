"""The oldest Python SIA runs on (3.10): bin/sia stops on an older one with one plain line, and the parts of the Kernel
that leaned on Python 3.11 work on 3.10 the same way.

Run these under the oldest Python too: `python3.10 -m unittest tests.test_oldest_python`.
"""

from __future__ import annotations

import ast
import io
import errno
import json
import os
import resource
import shutil
import subprocess
import sys
import tempfile
import time
import tokenize
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

from kernel import agents, launcher, limits, own_commands

REPO = Path(__file__).resolve().parent.parent
ENTRY = REPO / "bin" / "sia"
OLD_PYTHON = "/usr/bin/python3"  # macOS ships 3.9 there


def entry_minimum() -> tuple[int, int]:
    tree = ast.parse(ENTRY.read_text())
    found = [n.value for n in tree.body if isinstance(n, ast.Assign) and getattr(n.targets[0], "id", "") == "MINIMUM"]
    return ast.literal_eval(found[0])


class Entry(unittest.TestCase):
    def test_an_older_python_gets_one_line_naming_the_version_needed(self):
        try:
            version = subprocess.run([OLD_PYTHON, "-c", "import sys; print(sys.version_info[:2] < (3, 10))"],
                                     capture_output=True, text=True, timeout=30).stdout.strip()
        except OSError:
            version = ""
        if version != "True":
            self.skipTest(f"no Python older than 3.10 at {OLD_PYTHON}")
        p = subprocess.run([OLD_PYTHON, str(ENTRY), "--home", "/nonexistent", "status"], capture_output=True,
                           text=True, timeout=60)
        self.assertEqual(p.returncode, 2)
        self.assertEqual(p.stdout, "")
        self.assertEqual(len(p.stderr.splitlines()), 1, p.stderr)
        self.assertIn("SIA needs Python 3.10 or newer", p.stderr)
        self.assertNotIn("Traceback", p.stderr)

    def test_the_entry_parses_on_any_python(self):
        text = ENTRY.read_text()
        self.assertTrue(text.isascii(), "a Python without a coding line cannot read non-ASCII source")
        strings = [t.string for t in tokenize.generate_tokens(io.StringIO(text).readline)
                   if t.type == tokenize.STRING or t.type == getattr(tokenize, "FSTRING_START", None)]
        self.assertFalse([s for s in strings if s[:2].lower() in ('f"', "f'", "rf", "fr")], "f-strings need 3.6")
        self.assertFalse([n for n in ast.walk(ast.parse(text)) if isinstance(n, (ast.AnnAssign, ast.NamedExpr))])
        self.assertEqual(entry_minimum(), (3, 10))


class StateRemoval(unittest.TestCase):
    """Clearing an instance's state removes its tree without following a link out of it (launcher._remove_tree, what
    shutil.rmtree(dir_fd=...) does only from 3.11)."""

    def setUp(self) -> None:
        self.tmp = Path(os.path.realpath(tempfile.mkdtemp(prefix="sia-oldest-")))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        (self.tmp / "attempt" / "impl").mkdir(parents=True)
        (self.tmp / "attempt" / "review").mkdir()
        self.inst = launcher.Instance("implementer", self.tmp / "attempt", self.tmp / "state")
        self.outside = self.tmp / "outside"
        (self.outside / "dir").mkdir(parents=True)
        (self.outside / "dir" / "keep.txt").write_text("KEEP")
        (self.outside / "file.txt").write_text("KEEP")

    def test_links_inside_the_state_are_removed_not_followed(self):
        launcher.prepare_state(self.inst)
        nest = self.inst.home / "a" / "b"
        nest.mkdir(parents=True)
        (nest / "to-dir").symlink_to(self.outside / "dir")
        (nest / "to-file").symlink_to(self.outside / "file.txt")
        (self.inst.tmp / "to-outside").symlink_to(self.outside)
        launcher.prepare_state(self.inst)
        self.assertEqual((self.outside / "dir" / "keep.txt").read_text(), "KEEP")
        self.assertEqual((self.outside / "file.txt").read_text(), "KEEP")
        self.assertFalse((self.inst.home / "a").exists())
        self.assertTrue((self.inst.home / ".claude" / "settings.json").is_file())

    def test_a_folder_that_a_program_closed_for_writing_goes_too(self):
        launcher.prepare_state(self.inst)
        closed = self.inst.home / "go" / "pkg" / "mod" / "tool@v1.2.3"
        closed.mkdir(parents=True)
        (closed / "tool.go").write_text("package tool")
        (closed / "to-dir").symlink_to(self.outside / "dir")
        (self.outside / "dir").chmod(0o500)
        self.addCleanup((self.outside / "dir").chmod, 0o700)
        (closed / "tool.go").chmod(0o400)
        for folder, mode in ((closed, 0o555), (closed.parent, 0o400), (self.inst.home / "go", 0o500), (self.inst.state_dir, 0o500)):
            folder.chmod(mode)
        launcher.prepare_state(self.inst)
        self.assertFalse((self.inst.home / "go").exists())
        self.assertEqual((self.outside / "dir").stat().st_mode & 0o777, 0o500, "what a link leads to stays as it is")

    def test_a_link_where_the_tree_should_be_is_refused_and_its_target_kept(self):
        self.inst.state_dir.symlink_to(self.outside)
        with self.assertRaises(ValueError):  # the layout check refuses it before anything is removed
            launcher.prepare_state(self.inst)
        fd = os.open(self.tmp, os.O_RDONLY | os.O_DIRECTORY)
        try:
            with self.assertRaises(OSError):  # and the removal itself would not follow it either
                launcher._remove_tree(fd, "state")
        finally:
            os.close(fd)
        self.assertEqual((self.outside / "dir" / "keep.txt").read_text(), "KEEP")
        self.assertTrue(self.inst.state_dir.is_symlink())

    def test_a_deep_tree_is_removed_without_running_out_of_stack(self):
        launcher.prepare_state(self.inst)
        fd = os.open(self.inst.home, os.O_RDONLY | os.O_DIRECTORY)
        try:
            for _ in range(sys.getrecursionlimit() + 200):
                os.mkdir("d", dir_fd=fd)
                nxt = os.open("d", os.O_RDONLY | os.O_DIRECTORY, dir_fd=fd)
                os.close(fd)
                fd = nxt
            os.symlink(str(self.outside), "out", dir_fd=fd)
        finally:
            os.close(fd)
        launcher.prepare_state(self.inst)
        self.assertFalse((self.inst.home / "d").exists())
        self.assertEqual((self.outside / "dir" / "keep.txt").read_text(), "KEEP")

    def test_a_wide_tree_takes_linear_time(self):
        # Each directory is listed once: 8000 empty directories in one took 27 s when every step listed the parent
        # again, and take about 1 s now.
        launcher.prepare_state(self.inst)
        for i in range(8000):
            (self.inst.home / f"d{i}").mkdir()
        started = time.monotonic()
        launcher.prepare_state(self.inst)
        self.assertLess(time.monotonic() - started, 5)
        self.assertFalse((self.inst.home / "d0").exists())

    def test_a_deep_tree_needs_two_descriptors_whatever_its_depth(self):
        launcher.prepare_state(self.inst)
        fd = os.open(self.inst.home, os.O_RDONLY | os.O_DIRECTORY)
        for _ in range(300):
            os.mkdir("d", dir_fd=fd)
            nxt = os.open("d", os.O_RDONLY | os.O_DIRECTORY, dir_fd=fd)
            os.close(fd)
            fd = nxt
        os.close(fd)
        soft, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
        # what this process has open, plus a few: a walk holding one descriptor per level runs out at 300 levels
        resource.setrlimit(resource.RLIMIT_NOFILE, (max(int(n) for n in os.listdir("/dev/fd")) + 16, hard))
        try:
            launcher.prepare_state(self.inst)
        finally:
            resource.setrlimit(resource.RLIMIT_NOFILE, (soft, hard))
        self.assertFalse((self.inst.home / "d").exists())

    @unittest.skipUnless(launcher.SYSTEM == "darwin", "macOS is where a .Trash folder gets its deny-delete ACL")
    def test_what_the_system_refuses_to_delete_is_removed(self):
        # An instance whose `rm` moves files into $HOME/.Trash leaves a folder macOS gives the ACL
        # "group:everyone deny delete" in its fake home: rmdir cannot remove it, however empty it is. The same ACL on
        # a file it left stops unlink.
        launcher.prepare_state(self.inst)
        trash = self.inst.home / ".Trash"
        trash.mkdir()
        (trash / "moved.txt").write_text("the last round's")
        locked = self.inst.home / "locked.txt"
        locked.write_text("the last round's")
        for left in (trash, locked):
            self.addCleanup(subprocess.run, ["/bin/chmod", "-N", str(left)], capture_output=True)
            subprocess.run(["/bin/chmod", "+a", "group:everyone deny delete", str(left)], check=True)
        launcher.prepare_state(self.inst)
        self.assertFalse(trash.exists())
        self.assertFalse(locked.exists())
        self.assertTrue((self.inst.home / ".claude" / "settings.json").is_file())
        self.assertEqual((self.outside / "dir" / "keep.txt").read_text(), "KEEP")

    @unittest.skipUnless(launcher.SYSTEM == "darwin", "macOS is where a .Trash folder gets its deny-delete ACL")
    def test_a_resumed_session_keeps_its_record_and_still_removes_that_folder(self):
        # The start that ended the Kernel in #928: a resumed session, which keeps its session record and clears the
        # rest of the home.
        launcher.prepare_state(self.inst)
        record = self.inst.home / ".claude" / "projects" / "ws" / "s-1.jsonl"
        record.parent.mkdir(parents=True)
        record.write_text("the session")
        trash = self.inst.home / ".Trash"
        trash.mkdir()
        (trash / "moved.txt").write_text("the last round's")
        self.addCleanup(subprocess.run, ["/bin/chmod", "-N", str(trash)], capture_output=True)
        subprocess.run(["/bin/chmod", "+a", "group:everyone deny delete", str(trash)], check=True)
        launcher.prepare_state(self.inst, launch=launcher.Launch((), keep=(".claude/projects/ws/s-1.jsonl",)))
        self.assertFalse(trash.exists())
        self.assertEqual(record.read_text(), "the session")
        self.assertTrue((self.inst.home / ".claude" / "settings.json").is_file())

    def test_a_folder_that_stays_undeletable_refuses_the_start(self):
        # What the Kernel's callers handle: the start is refused in plain words, never with the PermissionError that
        # ends the Kernel process, and nothing starts on a state folder that was not wiped.
        launcher.prepare_state(self.inst)
        (self.inst.home / ".Trash").mkdir()
        real = os.rmdir

        def refusing(name, dir_fd=None):
            if name == ".Trash":
                raise PermissionError(errno.EACCES, "Permission denied", name)
            return real(name, dir_fd=dir_fd)

        with mock.patch.object(launcher.os, "rmdir", refusing), self.assertRaises(limits.ConfigError):
            launcher.prepare_state(self.inst)
        self.assertTrue((self.inst.home / ".Trash").is_dir())

    def test_a_tree_moved_away_while_it_is_removed_stops_the_removal(self):
        # The walk climbs back through ".." only to the directory it came down from: if the tree was moved
        # meanwhile, it stops, and what is around the tree's new place is not touched.
        work = self.tmp / "work"
        (work / "t" / "a" / "b").mkdir(parents=True)
        (work / "t" / "a" / "b" / "f").write_text("x")
        real = launcher._files_removed

        def moving(fd):
            if os.listdir(fd) == ["f"]:  # inside t/a/b: move t/a into outside/
                os.rename(work / "t" / "a", self.outside / "a")
            return real(fd)
        fd = os.open(work, os.O_RDONLY | os.O_DIRECTORY)
        try:
            with mock.patch.object(launcher, "_files_removed", moving), self.assertRaises(OSError) as e:
                launcher._remove_tree(fd, "t")
        finally:
            os.close(fd)
        self.assertEqual(e.exception.errno, errno.ESTALE)
        self.assertEqual((self.outside / "dir" / "keep.txt").read_text(), "KEEP")
        self.assertEqual((self.outside / "file.txt").read_text(), "KEEP")
        self.assertTrue((work / "t").is_dir())


class NamedFiles(unittest.TestCase):
    def test_a_word_longer_than_a_file_name_may_be_names_no_file(self):
        self.assertEqual(own_commands.named_files(["x" * 300, "--note=" + "x" * 300], REPO, REPO / "no-home"), {})


class ResetTimes(unittest.TestCase):
    """A gateway's reset time in any of the forms the Kernel accepts reads the same on 3.10 as on newer Pythons."""

    def test_every_accepted_form(self):
        at = datetime(2026, 12, 13, 5, 42, 16, tzinfo=timezone.utc).timestamp()
        now = at - 3600
        for text, expected in (("2026-12-13T05:42:16Z", at), ("2026-12-13 05:42:16+00:00", at),
                               ("2026-12-13T13:42:16+0800", at), ("2026-12-13T13:42:16.5+08:00", at + 0.5),
                               ("2026-12-13T05:42:16.123456789Z", at + 0.123456), ("2026-12-13T05:42Z", at - 16)):
            with self.subTest(text=text):
                body = json.dumps({"error": {"resets_at": text}}).encode()
                self.assertAlmostEqual(agents.refusal_until({}, body, now), expected, places=5)


if __name__ == "__main__":
    unittest.main()
