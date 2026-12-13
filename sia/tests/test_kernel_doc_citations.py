"""#857: SIA's own part names a Kernel decision by number only ("ADR-0012").

The Kernel owns its docs and may rename, merge or shorten them, so a file path or a line range into one of them breaks
without any change on SIA's side. Decision numbers are the anchors the Kernel keeps.
"""

import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
OWN_PART = ("sia", "docs/product.md", "docs/agents", "targets")
# Not in SIA's own part, but test_research_front_first_slice.py checks every file and line this record cites.
CHECKED_BY_OWN_TESTS = ("docs/research/front-first-slice.md",)
KERNEL_ADR_MAX = 1000
ADR_PATH = re.compile(r"adr/(\d+)[\w.-]*")
ADR_FILE = re.compile(r"(?<![\w-])(\d+)-[A-Za-z][\w-]*\.md")
MD_LINE = re.compile(r"([\w./-]*\.md):\d+(?:-\d+)?")
KEPT_IN_TRIMMED_ADR = ("README.md", "0015-*.md", "0023-*.md")
PINNED_CHECKS = ("sia.tests.test_product_doc", "sia.tests.test_research_front_first_slice")


def in_own_part(path: str) -> bool:
    return any(path == own or path.startswith(own + "/") for own in OWN_PART)


def kernel_citations(text: str) -> list:
    """The places where the text pins a Kernel-owned doc: a decision record's path or file name, or a line of a .md file outside SIA's own part."""
    found = [m.group(0) for rule in (ADR_PATH, ADR_FILE) for m in rule.finditer(text)
             if int(m.group(1)) <= KERNEL_ADR_MAX]
    found += [m.group(0) for m in MD_LINE.finditer(text) if not in_own_part(m.group(1))]
    return found


def scanned_files() -> list:
    files = []
    for rel in OWN_PART + CHECKED_BY_OWN_TESTS:
        top = ROOT / rel
        files += [top] if top.is_file() else sorted(p for p in top.rglob("*") if p.is_file())
    return [p for p in files if "__pycache__" not in p.parts]


class KernelCitationRule(unittest.TestCase):
    def test_own_part_cites_kernel_decisions_by_number_only(self):
        files = scanned_files()
        self.assertGreater(len(files), 50)
        for path in files:
            try:
                text = path.read_text(encoding="utf-8")
            except UnicodeDecodeError:
                continue
            self.assertEqual(
                kernel_citations(text), [],
                f"{path.relative_to(ROOT)} pins a Kernel-owned doc by file path or line number. "
                'Name the decision by number only ("ADR-0012") and drop the path and the line range.')

    def test_decision_record_path_is_caught(self):
        folder = "docs/" + "adr/"
        for cite in (folder + "0012" + "-some-name.md", "../" + "adr/" + "0013" + "-rules.md", folder + "0004", "x/" + "0015" + "-name.md"):
            self.assertTrue(kernel_citations(f"see [x]({cite}) for why"), cite)

    def test_bare_decision_file_name_is_caught(self):
        for cite in ("0015" + "-own-commands.md", "0027" + "-agencies-and-seats.md", "12" + "-short.md"):
            for text in (f"# {cite}", f'assertIn("{cite}", text)', f"│   ├── {cite}"):
                self.assertEqual(kernel_citations(text), [cite], text)

    def test_line_range_of_kernel_doc_is_caught(self):
        for cite in ("docs/research/some-kernel-doc.md" + ":57-75", "README.md" + ":12", "notes-0015.md" + ":3"):
            self.assertEqual(len(kernel_citations(f"`{cite}`")), 1, cite)

    def test_numbers_own_records_and_own_lines_are_allowed(self):
        folder = "docs/" + "adr/"
        for ok in ("ADR-0012", "ADR-0015 says so", folder, folder + "README.md", folder + "1005-pstack-in-default-line.md",
                   "1001-event-sourced-orders.md", "run-0012-notes.md", "a-0580-report.md",
                   "docs/product.md" + ":121", "docs/agents/lessons.md" + ":3-4", "sia/commands.py:222-231"):
            self.assertEqual(kernel_citations(ok), [], ok)


class RewrittenKernelDocs(unittest.TestCase):
    def test_pinned_checks_pass_when_kernel_decision_files_are_gone(self):
        """The two checks that used to pin Kernel files pass on a copy whose docs/adr/ holds only the files the Kernel keeps."""
        with tempfile.TemporaryDirectory() as tmp:
            copy = Path(tmp) / "tree"
            shutil.copytree(ROOT, copy, ignore=shutil.ignore_patterns(".git", ".sia", "__pycache__"))
            adr = copy / "docs" / "adr"
            (adr / "README.md").write_text("# Decisions\n\n## ADR-0012\n\nShort entry.\n", encoding="utf-8")
            for path in adr.iterdir():
                if not any(path.match(keep) for keep in KEPT_IN_TRIMMED_ADR):
                    path.unlink()
            command_doc = next(adr.glob("0015-*.md"))
            lines = command_doc.read_text(encoding="utf-8").splitlines(keepends=True)
            command_doc.write_text("".join(lines[:55]), encoding="utf-8")

            left = sorted(p.name for p in adr.iterdir())
            self.assertEqual(len(left), 3, left)
            self.assertEqual(len(command_doc.read_text(encoding="utf-8").splitlines()), 55)

            run = subprocess.run([sys.executable, "-m", "unittest", *PINNED_CHECKS], cwd=copy,
                                 capture_output=True, text=True, timeout=120)
            self.assertEqual(run.returncode, 0, run.stderr)
            self.assertRegex(run.stderr, r"Ran \d+ tests")


if __name__ == "__main__":
    unittest.main()
