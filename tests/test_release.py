"""A release says one number everywhere, and what ships names nobody's machine.

python3 -m unittest tests.test_release -v
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from kernel import console, kernels

REPO = Path(__file__).resolve().parent.parent
SHIPPED = ("kernel", "bin", "guard", "sia", "docs/agents", "docs/linux", "docs/operator-guide.md",
           "docs/build-your-own-line.md", "docs/developer-guide.md", "README.md", "README.zh-CN.md", "SECURITY.md",
           "CHANGELOG.md", "GLOSSARY.md", "CODING_STANDARDS.md")
# The public repository is where people get SIA; anything else of its owner's is his alone.
OWNERS = re.compile(r"William2333ZZ(?!/sia(\.git)?\b)|/Users/hhdz|\bharmony\b|\bconsole#|127\.0\.0\.1:789[01]")


class Release(unittest.TestCase):
    def test_the_changelog_and_the_readme_name_the_kernels_version(self):
        newest = re.search(r"^## (\S+)", (REPO / "CHANGELOG.md").read_text(), re.M)
        self.assertEqual(newest and newest.group(1), kernels.VERSION)
        self.assertIn(f"The newest release is `v{kernels.VERSION}`", (REPO / "README.md").read_text())

    def test_the_page_sia_open_runs_is_one_commit_of_one_public_repository(self):
        self.assertRegex(console.COMMIT, r"\A[0-9a-f]{40}\Z", "a branch, a tag or a short hash can come to mean other code")
        self.assertRegex(console.URL, r"\Ahttps://github\.com/[\w-]+/[\w-]+\.git\Z", "no login in it, and no other host")
        for doc in ("README.md", "docs/operator-guide.md"):
            self.assertIn(f"({console.URL.removesuffix('.git')})", (REPO / doc).read_text(), doc)

    def test_sia_version_says_it_without_a_home(self):
        out = subprocess.run([sys.executable, str(REPO / "bin" / "sia"), "--version"], capture_output=True, text=True,
                             env={"PATH": "/usr/bin:/bin"}, timeout=60)
        self.assertEqual((out.returncode, out.stdout.strip()), (0, kernels.about()))
        self.assertRegex(out.stdout, rf"^SIA {re.escape(kernels.VERSION)}(\+\S+)? \(Kernel code at ")

    def test_a_stored_copy_says_its_id_and_its_commit_unless_it_came_from_the_tag(self):
        tree = Path(tempfile.mkdtemp(prefix="sia-release-")) / "v-copy"
        self.addCleanup(shutil.rmtree, tree.parent, True)
        tree.mkdir()
        where = f"(Kernel v-copy, in the Kernel store at {tree.parent})"
        sha = "0f34257a" + "0" * 32
        for label, number in (({"ref": f"v{kernels.VERSION}", "commit": sha}, kernels.VERSION),
                              ({"ref": f"v{kernels.VERSION}", "commit": sha, "dirty": True}, f"{kernels.VERSION}+0f34257a"),
                              ({"ref": "master", "commit": sha}, f"{kernels.VERSION}+0f34257a"),
                              ({"ref": "kernel/run-7", "fingerprint": "ab"}, f"{kernels.VERSION}+unreleased")):
            (tree / ".sia-kernel.json").write_text(json.dumps(label))
            with mock.patch.object(kernels, "RUNNING_ROOT", tree), \
                    mock.patch.object(kernels.subprocess, "run", side_effect=AssertionError("no git in the store")):
                self.assertEqual(kernels.about(), f"SIA {number} {where}")

    def test_a_checkout_has_the_bare_number_only_on_the_clean_tag(self):
        tree = Path(os.path.realpath(tempfile.mkdtemp(prefix="sia-release-")))
        self.addCleanup(shutil.rmtree, tree, True)

        def about() -> str:
            with mock.patch.object(kernels, "RUNNING_ROOT", tree):
                return kernels.about()
        where = f"(Kernel code at {tree}, outside the Kernel store)"
        self.assertEqual(about(), f"SIA {kernels.VERSION}+unreleased {where}")
        git = ["git", "-C", str(tree), "-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false"]
        (tree / "f").write_text("1")
        for args in (["init", "-q"], ["add", "f"], ["commit", "-qm", "one"], ["tag", f"v{kernels.VERSION}"]):
            subprocess.run([*git, *args], check=True)
        self.assertEqual(about(), f"SIA {kernels.VERSION} {where}")
        (tree / "f").write_text("2")
        sha = subprocess.run([*git, "rev-parse", "--short=8", "HEAD"], capture_output=True, text=True).stdout.strip()
        self.assertEqual(about(), f"SIA {kernels.VERSION}+{sha} {where}")
        subprocess.run([*git, "commit", "-qam", "two"], check=True)
        sha = subprocess.run([*git, "rev-parse", "--short=8", "HEAD"], capture_output=True, text=True).stdout.strip()
        self.assertEqual(about(), f"SIA {kernels.VERSION}+{sha} {where}")

    def test_version_on_a_home_whose_kernel_predates_numbers_answers_from_the_entry(self):
        home = Path(tempfile.mkdtemp(prefix="sia-release-"))
        self.addCleanup(shutil.rmtree, home, True)
        old = home / "kernel" / "kernels" / "old-1"
        (old / "kernel").mkdir(parents=True)
        (old / "bin").mkdir()
        (home / "kernel" / "kernels" / "current.json").write_text('{"current": "old-1"}')
        (old / "kernel" / "supervisor.py").write_text("")
        (old / "kernel" / "kernels.py").write_text("STATE_FORMAT = 1\n")
        (old / "bin" / "sia").write_text('import sys\nsys.exit("sia: error: unrecognized arguments: --version")\n')

        def version() -> subprocess.CompletedProcess:
            return subprocess.run([sys.executable, str(REPO / "bin" / "sia"), "--home", str(home), "--version"],
                                  capture_output=True, text=True, env={"PATH": "/usr/bin:/bin"}, timeout=60)
        out = version()
        self.assertEqual((out.returncode, out.stderr, out.stdout), (0, "", f"{kernels.about()}\nThis home's current "
                         "Kernel, old-1, is older than 0.1.0 and has no version number.\n"))
        (old / "kernel" / "kernels.py").write_text('STATE_FORMAT = 1\nVERSION = "9.9.9"\n')
        (old / "bin" / "sia").write_text('print("SIA 9.9.9 (the current Kernel)")\n')
        self.assertEqual(version().stdout, "SIA 9.9.9 (the current Kernel)\n")  # a numbered Kernel answers itself

    def test_what_ships_names_nobodys_machine(self):
        files = [p for root in SHIPPED for p in ([REPO / root] if (REPO / root).is_file() else
                                                  sorted((REPO / root).rglob("*")))
                 if p.is_file() and "vendor" not in p.parts and p.suffix in ("", ".py", ".md", ".sh", ".json")]
        found = [f"{p.relative_to(REPO)}:{n}" for p in files
                 for n, line in enumerate(p.read_text(errors="replace").splitlines(), 1) if OWNERS.search(line)]
        self.assertEqual(found, [])


if __name__ == "__main__":
    unittest.main()
