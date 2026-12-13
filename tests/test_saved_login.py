"""Saving a refreshed login back (launcher.adopt_login) and checking the stored one (launcher.login_stored), on Codex.

Both run in the Kernel, outside the sandbox, on files an instance has written: they follow no link, take only regular
files, and on anything else move nothing and delete nothing from the instance's side (ADR-0017, 2026-12-13 addendum).
"""

import os
import shutil
import subprocess
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path
from unittest import mock

from kernel import agents, launcher


class Case(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(os.path.realpath(tempfile.mkdtemp(prefix="sia-adopt-")))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        (self.tmp / "attempt" / "impl").mkdir(parents=True)
        (self.tmp / "attempt" / "review").mkdir()
        self.login = self.tmp / "codex-login"
        self.inst = launcher.Instance("implementer", self.tmp / "attempt", self.tmp / "state", "codex", self.login)
        self.launch = agents.CodexAdapter().launch(self.inst, "x", Decimal("1"))
        launcher.prepare_state(self.inst, launch=self.launch)
        self.outside = self.tmp / "outside"  # someone else's login, e.g. the person's own ~/.codex
        self.outside.mkdir()
        (self.outside / "auth.json").write_text("THEIRS")
        self.codex = agents.codex_home(self.inst)

    def untouched(self) -> None:
        theirs = self.outside / "auth.json"
        self.assertFalse(theirs.is_symlink())
        self.assertEqual(theirs.read_text(), "THEIRS")
        self.assertFalse((self.login / "auth.json").exists())


class AdoptFollowsNoLink(Case):
    """Saving a refreshed login back runs outside the sandbox on a home the instance wrote: it moves nothing and deletes
    nothing unless .codex/auth.json is a regular file of the instance's own, reached without following any link."""

    def refused(self) -> str:
        why = launcher.adopt_login(self.inst, self.launch)
        self.assertNotIn(why, ("", launcher.ADOPTED))
        self.untouched()
        return why

    def test_a_linked_codex_directory_or_home(self):
        shutil.rmtree(self.codex)
        self.codex.symlink_to(self.outside)
        self.assertIn(".codex", self.refused())
        home = self.inst.home
        home.rename(self.tmp / "elsewhere")
        (self.tmp / "elsewhere" / ".codex").unlink()
        (self.tmp / "elsewhere" / ".codex").mkdir()
        (self.tmp / "elsewhere" / ".codex" / "auth.json").write_text("THEIRS-TOO")
        home.symlink_to(self.tmp / "elsewhere")
        self.refused()
        self.assertEqual((self.tmp / "elsewhere" / ".codex" / "auth.json").read_text(), "THEIRS-TOO")

    def test_a_linked_file_is_not_saved_and_not_deleted(self):
        (self.codex / "auth.json").unlink()
        (self.codex / "auth.json").symlink_to(self.outside / "auth.json")
        self.assertEqual(launcher.adopt_login(self.inst, self.launch), "")
        self.untouched()
        self.assertTrue((self.codex / "auth.json").is_symlink())

    def test_a_pipe_a_hard_link_and_an_oversized_file(self):
        f = self.codex / "auth.json"
        f.unlink()
        os.mkfifo(f)
        self.assertIn("not a regular file", self.refused())  # and it did not wait for a writer
        self.assertTrue(f.exists())
        f.unlink()
        os.link(self.outside / "auth.json", f)
        self.assertIn("hard link", self.refused())
        f.unlink()
        f.write_bytes(b"x" * (launcher.LOGIN_MAX_BYTES + 1))
        self.assertIn("bytes", self.refused())
        self.assertEqual(f.stat().st_size, launcher.LOGIN_MAX_BYTES + 1)  # nothing deleted

    def test_a_name_swapped_after_it_was_checked_changes_nothing_outside(self):
        (self.codex / "auth.json").unlink()
        (self.codex / "auth.json").write_text("REFRESHED")
        real = self.inst.home / ".codex-moved"
        opened = launcher._open_dirs

        def then_swap(anchor, parts):
            fd = opened(anchor, parts)
            self.codex.rename(real)
            self.codex.symlink_to(self.outside)  # .codex now names someone else's directory
            return fd

        with mock.patch.object(launcher, "_open_dirs", then_swap):
            self.assertEqual(launcher.adopt_login(self.inst, self.launch), launcher.ADOPTED)
        self.assertEqual((self.login / "auth.json").read_text(), "REFRESHED")  # the instance's own file
        self.assertEqual(os.readlink(real / "auth.json"), str(self.login / "auth.json"))
        theirs = self.outside / "auth.json"
        self.assertEqual((theirs.is_symlink(), theirs.read_text()), (False, "THEIRS"))

    def test_a_link_left_in_the_login_directory_is_removed_not_followed(self):
        for name in ("auth.json", "auth.json.lock", "auth.lock"):
            with self.subTest(name=name):
                (self.login / name).unlink(missing_ok=True)
                (self.login / name).symlink_to(self.outside / "auth.json")
                (self.codex / "auth.json").unlink()
                (self.codex / "auth.json").write_text("REFRESHED")
                self.assertIn(name, self.refused())
                self.assertFalse((self.login / name).is_symlink())
        (self.login / "auth.json").symlink_to(self.outside / "auth.json")
        self.assertFalse(agents.codex_logged_in(self.login))  # never counts as logged in, and the link is gone
        self.untouched()


@unittest.skipUnless(Path("/usr/bin/sandbox-exec").exists(), "needs macOS sandbox-exec")
class LeftByARealInstance(Case):
    def sh(self, script: str) -> subprocess.CompletedProcess:
        return launcher.run_sandboxed(self.inst, ["/bin/sh", "-c", script], timeout=30, launch=self.launch)

    def test_a_linked_codex_directory_moves_nothing_from_outside(self):
        r = self.sh(f'rm -rf "$HOME/.codex" && ln -s {self.outside} "$HOME/.codex" && echo planted')
        self.assertEqual(r.stdout.strip(), "planted", r.stderr)
        self.assertIn(".codex", launcher.adopt_login(self.inst, self.launch))
        self.untouched()

    def test_a_link_in_the_login_directory_is_removed_not_followed(self):
        r = self.sh(f"ln -sf {self.outside}/auth.json {self.login}/auth.json && echo planted")
        self.assertEqual(r.stdout.strip(), "planted", r.stderr)  # the rule lets it write that name, a link included
        self.assertFalse(agents.codex_logged_in(self.login))
        self.assertFalse((self.login / "auth.json").is_symlink())
        self.untouched()


class NoDescriptorIsLeftOpen(unittest.TestCase):
    """A missing directory on the way must not cost the Kernel a descriptor: an instance can delete its .codex at will."""

    def test_a_missing_part_closes_what_was_opened(self):
        with tempfile.TemporaryDirectory() as tmp:
            before = len(os.listdir("/dev/fd"))
            for _ in range(50):
                self.assertIsNone(launcher._open_dirs(Path(tmp), ("gone", ".codex")))
            self.assertEqual(len(os.listdir("/dev/fd")), before)


if __name__ == "__main__":
    unittest.main()
