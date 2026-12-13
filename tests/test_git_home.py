"""When the Kernel runs git in the baseline and the review copy, HOME is neither that copy nor the real home (Order #597).

On macOS /usr/bin/git is Xcode's forwarding program; when it cannot write its cache to the system temporary directory it writes
to $HOME/Library/Caches.
Here a fake git wrapper that always writes a file under $HOME stands in for it, so the test does not depend on whether this
machine happens to do so.
"""

import os
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

from kernel import projects, review_copy
from tests.test_review_copy_ignored import _files

SHELL = """#!/bin/sh
echo "${HOME-(none)}" >> "%(log)s"
mkdir -p "$HOME/Library/Caches" 2>/dev/null && echo cache > "$HOME/Library/Caches/xcodebuild" 2>/dev/null
exec /usr/bin/git "$@"
"""


class GitHome(unittest.TestCase):
    def build(self, kind: str) -> tuple[Path, list[str], Path]:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        (root / "bin").mkdir()
        log = root / "homes"
        (root / "bin" / "git").write_text(SHELL % {"log": log})
        (root / "bin" / "git").chmod(0o755)
        ws = root / "ws"
        (ws / "review").mkdir(parents=True)
        (ws / "impl").mkdir()
        (ws / "impl" / "a.py").write_text("x = 1\n")
        k = types.SimpleNamespace(kernel_dir=root / "kernel")
        a = {"id": "a-0001", "workspace": str(ws), "item": {"number": 1}, "kind": kind}
        with mock.patch.dict(review_copy._GIT_ENV, PATH=f"{root / 'bin'}:/usr/bin:/bin"):
            review_copy.ensure_workspace(k, a)
            copy = review_copy.build_review_copy(k, a)
        return root, log.read_text().splitlines(), copy

    def test_nothing_git_writes_to_its_home_gets_into_the_copies(self):
        for kind in ("sia", projects.KIND):
            with self.subTest(kind):
                root, homes, copy = self.build(kind)
                self.assertEqual(_files(copy), {"a.py"})
                self.assertFalse((root / "ws" / "impl" / "Library").exists())
                self.assertFalse((copy / "Library").exists())
                self.assertTrue(homes)

    def test_every_call_gets_a_home_that_is_neither_the_copy_nor_the_real_one(self):
        real = os.path.realpath(os.path.expanduser("~"))
        for kind in ("sia", projects.KIND):
            with self.subTest(kind):
                root, homes, _ = self.build(kind)
                for home in homes:
                    # With no HOME given, the wrapper would look for the real home itself.
                    self.assertTrue(os.path.isabs(home), home)
                    self.assertNotIn(os.path.realpath(root), os.path.realpath(home))
                    self.assertNotEqual(os.path.realpath(home), real)


if __name__ == "__main__":
    unittest.main()
