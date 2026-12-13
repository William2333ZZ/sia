"""A release says one number everywhere, and what ships names nobody's machine.

python3 -m unittest tests.test_release -v
"""

from __future__ import annotations

import re
import subprocess
import sys
import unittest
from pathlib import Path

from kernel import kernels

REPO = Path(__file__).resolve().parent.parent
SHIPPED = ("kernel", "bin", "guard", "sia", "docs/agents", "docs/linux", "docs/operator-guide.md",
           "docs/build-your-own-line.md", "README.md", "SECURITY.md", "CHANGELOG.md", "GLOSSARY.md",
           "CODING_STANDARDS.md")
# The public repository is where people get SIA; anything else of its owner's is his alone.
OWNERS = re.compile(r"William2333ZZ(?!/sia(\.git)?\b)|/Users/hhdz|\bharmony\b|\bconsole#|127\.0\.0\.1:789[01]")


class Release(unittest.TestCase):
    def test_the_changelog_and_the_readme_name_the_kernels_version(self):
        newest = re.search(r"^## (\S+)", (REPO / "CHANGELOG.md").read_text(), re.M)
        self.assertEqual(newest and newest.group(1), kernels.VERSION)
        self.assertIn(f"git clone --branch v{kernels.VERSION} https://github.com/William2333ZZ/sia.git",
                      (REPO / "README.md").read_text())

    def test_sia_version_says_it_without_a_home(self):
        out = subprocess.run([sys.executable, str(REPO / "bin" / "sia"), "--version"], capture_output=True, text=True,
                             env={"PATH": "/usr/bin:/bin"}, timeout=60)
        self.assertEqual((out.returncode, out.stdout.strip()), (0, kernels.about()))
        self.assertTrue(out.stdout.startswith(f"SIA {kernels.VERSION} (Kernel code at "))

    def test_what_ships_names_nobodys_machine(self):
        files = [p for root in SHIPPED for p in ([REPO / root] if (REPO / root).is_file() else
                                                  sorted((REPO / root).rglob("*")))
                 if p.is_file() and "vendor" not in p.parts and p.suffix in ("", ".py", ".md", ".sh", ".json")]
        found = [f"{p.relative_to(REPO)}:{n}" for p in files
                 for n, line in enumerate(p.read_text(errors="replace").splitlines(), 1) if OWNERS.search(line)]
        self.assertEqual(found, [])


if __name__ == "__main__":
    unittest.main()
