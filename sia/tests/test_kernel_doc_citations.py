"""#857, #866, #864: SIA's own part does not depend on the file path of a Kernel-owned doc.

The Kernel owns its docs and may rename, merge, shorten or delete them, so a file path or a line range into one of them
breaks without any change on SIA's side. A Kernel decision is named by number only ("ADR-0012"): decision numbers are the
anchors the Kernel keeps. Any other Kernel doc may be linked only if it is one the Kernel has said it keeps.
"""

import os
import posixpath
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from fnmatch import fnmatchcase
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
OWN_PART = ("sia", "GLOSSARY.md", "CODING_STANDARDS.md", "AGENTS.md", "docs/product.md", "docs/goal.md", "docs/target.md",
            "docs/order-format.md", "docs/line-designer.md", "docs/bootstrap-acceptance.md", "docs/agents", "docs/research",
            "docs/adr")
KERNEL_ADR_MAX = 1000
KERNEL_NOTES = ("claude-code-measurements", "codex-measurements", "kernel-line-design", "plan-usage-measurements",
                "lauren-tan-engineering-philosophy")
# Kernel-owned docs other than decision records. Decision records are told apart by number (decision_number).
KERNEL_DOCS = ("docs/adr/README.md", "docs/operator-guide*.md", "docs/build-your-own-line.md",
               *(f"docs/research/{note}.md" for note in KERNEL_NOTES))
# What the Kernel's docs rewrite keeps; every other Kernel-owned doc may disappear.
KEPT_DOCS = ("docs/adr/README.md", "docs/operator-guide.md", "docs/build-your-own-line.md",
             "docs/research/lauren-tan-engineering-philosophy.md")
KEPT_NAMES = tuple(posixpath.basename(doc) for doc in KEPT_DOCS)
KEPT_DECISIONS = (15, 23)
ADR_PATH = re.compile(r"adr/(\d+)[\w.-]*")
ADR_FILE = re.compile(r"(?<![\w-])(\d+)-[A-Za-z][\w-]*\.md")
MD_LINE = re.compile(r"([\w./-]*\.md)(?::| lines? )\d+(?:-\d+)?")
ADR_LINE = re.compile(r"ADR-(\d+)(?:[ `]*:| lines? )\d+(?:-\d+)?")
MD_PATH = re.compile(r"[A-Za-z0-9_./-]+\.md\b")
# "orbis:docs/..." in a research note is a path inside another project's repository, not inside this one.
OTHER_REPO_PATH = re.compile(r"(?<![\w/.])(?:orbis|orca|loopforge):[\w./-]+")
NESTED = "SIA_KERNEL_DOCS_REMOVED"


def decision_number(path: str):
    """The number of the Kernel decision record at this repository path, or None when the path is not one."""
    record = re.fullmatch(r"docs/adr/(\d+)-[^/]*\.md", path)
    return int(record[1]) if record and int(record[1]) <= KERNEL_ADR_MAX else None


def other_kernel_doc(path: str) -> bool:
    return any(fnmatchcase(path, doc) for doc in KERNEL_DOCS)


def kernel_owned(path: str) -> bool:
    return decision_number(path) is not None or other_kernel_doc(path)


def kept_by_kernel(path: str) -> bool:
    return decision_number(path) in KEPT_DECISIONS or path in KEPT_DOCS


def in_own_part(path: str) -> bool:
    return any(path == own or path.startswith(own + "/") for own in OWN_PART) and not kernel_owned(path)


def names_removable_kernel_doc(cited: str) -> bool:
    """Whether the last part of a cited .md path is the file name of a Kernel doc the Kernel does not keep. Only the
    file name counts, so every spelling of the path is caught: from the root, relative, absolute, a URL, or in pieces."""
    name = posixpath.basename(cited)
    return any(fnmatchcase(name, posixpath.basename(doc)) for doc in KERNEL_DOCS) and name not in KEPT_NAMES


def kernel_citations(text: str) -> list:
    """The places where the text pins a Kernel-owned doc: a decision record's path or file name, a line of a decision
    named by number, a line of a .md file outside SIA's own part, or a path that ends in the file name of any other
    Kernel doc that the Kernel does not keep."""
    text = OTHER_REPO_PATH.sub("", text)
    found = [m.group(0) for rule in (ADR_PATH, ADR_FILE, ADR_LINE) for m in rule.finditer(text)
             if int(m.group(1)) <= KERNEL_ADR_MAX]
    found += [m.group(0) for m in MD_LINE.finditer(text) if not in_own_part(m.group(1))]
    found += [m.group(0) for m in MD_PATH.finditer(text) if names_removable_kernel_doc(m.group(0))]
    return found


def scanned_files() -> list:
    files = []
    for rel in OWN_PART:
        top = ROOT / rel
        files += [top] if top.is_file() else sorted(p for p in top.rglob("*") if p.is_file())
    return [p for p in files if "__pycache__" not in p.parts and not kernel_owned(p.relative_to(ROOT).as_posix())]


class KernelCitationRule(unittest.TestCase):
    def test_own_part_does_not_pin_kernel_docs(self):
        files = scanned_files()
        self.assertGreater(len(files), 150)
        for path in files:
            try:
                text = path.read_text(encoding="utf-8")
            except UnicodeDecodeError:
                continue
            rel = path.relative_to(ROOT).as_posix()
            self.assertEqual(
                kernel_citations(text), [],
                f"{rel} pins a Kernel-owned doc by file path or line number. "
                'Name a decision by number only ("ADR-0012") and drop the path and the line range. '
                "For any other Kernel doc, state the facts you need in your own file, or cite a file in SIA's own part.")

    def test_decision_record_path_is_caught(self):
        folder = "docs/" + "adr/"
        for cite in (folder + "0012" + "-some-name.md", "../" + "adr/" + "0013" + "-rules.md", folder + "0004", "x/" + "0015" + "-name.md"):
            self.assertTrue(kernel_citations(f"see [x]({cite}) for why"), cite)

    def test_bare_decision_file_name_is_caught(self):
        for cite in ("0015" + "-own-commands.md", "0027" + "-agencies-and-seats.md", "12" + "-short.md"):
            for text in (f"# {cite}", f'assertIn("{cite}", text)', f"│   ├── {cite}"):
                self.assertEqual(kernel_citations(text), [cite], text)

    def test_line_range_of_kernel_doc_is_caught(self):
        for cite in ("docs/research/" + KERNEL_NOTES[2] + ".md" + ":57-75", "README.md" + ":12", "notes-0015.md" + ":3",
                     "docs/build-your-own-line.md" + ":30"):
            self.assertTrue(kernel_citations(f"`{cite}`"), cite)

    def test_line_of_a_decision_named_by_number_is_caught(self):
        for cite in ("ADR-0015" + " `:57-75`", "ADR-0015" + ":57", "ADR-0015" + " lines 57-75", "ADR-0015" + " line 57",
                     "docs/adr/README.md" + " lines 12-14"):
            self.assertTrue(kernel_citations(cite), cite)
            self.assertTrue(kernel_citations(f"# {cite}"), cite)

    def test_a_colon_or_the_word_line_without_a_kernel_line_number_is_allowed(self):
        for ok in ("ADR-0012", "ADR-0015 says so", "ADR-0023: the old Kernel gates the new one", "ADR-0015: 3 reasons",
                   "ADR-1005:3", "ADR-1005 lines 3-4", "sia/commands.py lines 222-231", "docs/product.md lines 3-4",
                   "docs/agents/lessons.md line 3"):
            self.assertEqual(kernel_citations(ok), [], ok)

    def test_glossary_is_scanned(self):
        self.assertIn(ROOT / "GLOSSARY.md", scanned_files())

    def test_path_of_a_kernel_doc_the_kernel_does_not_keep_is_caught(self):
        note, guide = KERNEL_NOTES[1] + ".md", "operator-guide" + ".zh.md"
        for cite in ("docs/research/" + note, note, "../research/" + note, "../../docs/research/" + note,
                     "/docs/research/" + note, "research/" + note, "docs/" + guide, "../" + guide, "/docs/" + guide, guide):
            for text in (f"[the record]({cite})", f'(ROOT / "{cite}").read_text()', f"见{cite}。",
                         f'(Path(__file__).resolve().parents[1] / "docs" / "{cite}").read_text(encoding="utf-8")'):
                self.assertEqual(kernel_citations(text), [cite], text)
        url = "https://github.com/o/r/blob/master/docs/research/" + note
        self.assertTrue(kernel_citations(f"[x]({url})"), url)

    def test_every_removable_kernel_note_is_caught(self):
        for note in KERNEL_NOTES[:4]:
            self.assertTrue(kernel_citations("docs/research/" + note + ".md"), note)

    def test_numbers_own_files_kept_docs_and_other_repositories_are_allowed(self):
        folder = "docs/" + "adr/"
        for ok in ("ADR-0012", "ADR-0015 says so", folder, folder + "README.md", folder + "1005-pstack-in-default-line.md",
                   "1001-event-sourced-orders.md", "run-0012-notes.md", "a-0580-report.md",
                   "docs/product.md" + ":121", "docs/agents/lessons.md" + ":3-4", "sia/commands.py:222-231",
                   "docs/research/order-intake.md" + ":39", "docs/research/order-intake.md", "docs/goal.md", "README.md",
                   "docs/research/" + KERNEL_NOTES[4] + ".md", "docs/build-your-own-line" + ".md",
                   "docs/operator-guide" + ".md", "orbis:" + folder + "0070" + "-unified-design.md",
                   "the codex-measurements note"):
            self.assertEqual(kernel_citations(ok), [], ok)

    def test_ownership_of_doc_paths(self):
        folder = "docs/" + "adr/"
        for path in (folder + "0001" + "-a.md", folder + "1000" + "-a.md", folder + "README.md",
                     "docs/operator-guide" + ".zh.md", *(f"docs/research/{note}.md" for note in KERNEL_NOTES)):
            self.assertTrue(kernel_owned(path), path)
            self.assertFalse(in_own_part(path), path)
        for path in (folder + "1001-a.md", "docs/product.md", "docs/agents/lessons.md", "docs/research/order-intake.md",
                     "sia/order.py", "GLOSSARY.md"):
            self.assertFalse(kernel_owned(path), path)
            self.assertTrue(in_own_part(path), path)


class RewrittenKernelDocs(unittest.TestCase):
    def test_all_checks_pass_when_kernel_docs_are_gone(self):
        """Every check passes on a copy that holds, of the Kernel's docs, only the ones the Kernel keeps, with the kept ones shortened."""
        if os.environ.get(NESTED):
            self.skipTest("already running inside the copy without the Kernel's docs")
        with tempfile.TemporaryDirectory() as tmp:
            copy = Path(tmp) / "tree"
            shutil.copytree(ROOT, copy, ignore=shutil.ignore_patterns(".git", ".sia", "__pycache__"))
            for path in sorted((copy / "docs").rglob("*.md")):
                rel = path.relative_to(copy).as_posix()
                if kernel_owned(rel) and not kept_by_kernel(rel):
                    path.unlink()
            adr = copy / "docs" / "adr"
            (adr / "README.md").write_text("# Decisions\n\n## ADR-0012\n\nShort entry.\n", encoding="utf-8")
            for command_doc in adr.glob("0015-*.md"):
                lines = command_doc.read_text(encoding="utf-8").splitlines(keepends=True)
                command_doc.write_text("".join(lines[:55]), encoding="utf-8")
            for line_doc in adr.glob("0023-*.md"):
                line_doc.write_text("# ADR-0023\n\nThe Kernel Line: the old Kernel gates the new one.\n", encoding="utf-8")

            left = sorted(p.relative_to(copy).as_posix() for p in (copy / "docs").rglob("*.md"))
            self.assertEqual([p for p in left if kernel_owned(p) and not kept_by_kernel(p)], [])

            run = subprocess.run([sys.executable, "-m", "unittest", "discover", "-s", "sia", "-t", "."], cwd=copy,
                                 env={**os.environ, NESTED: "1"}, capture_output=True, text=True, timeout=600)
            self.assertEqual(run.returncode, 0, run.stderr[-4000:])
            self.assertRegex(run.stderr, r"Ran \d{3,} tests")


if __name__ == "__main__":
    unittest.main()
