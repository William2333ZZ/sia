"""SIA works in English (ADR-0038): no Kernel file gains a line with Chinese in it.

CHINESE_LINES caps, per file, how many lines may contain Chinese. A file that is not in the table may have none, so
every new file is English. The caps only go down: a change that translates a file lowers its row by hand. A count
below its cap is no failure, because a Kernel Line Run that removes Chinese cannot edit tests/ (PINNED) and failing
would block the very change we want. STAYS_CHINESE names the files that keep some Chinese for good, and why.
"""

from __future__ import annotations

import re
import unittest
from pathlib import Path

from kernel import ownership

REPO = Path(__file__).resolve().parent.parent
# CJK punctuation, CJK ideographs (with extension A), compatibility ideographs, full-width forms.
CJK = re.compile("[　-〿㐀-鿿豈-﫿＀-￯]")
SCANNED = ("kernel/**/*.py", "kernel/*.md", "guard/*.py", "bin/*", "tests/**/*.py", "tests/**/*.json", "tests/added/*.md")
EXEMPT = ("kernel/vendor/", "tests/results/")  # vendored skills; dated evidence of past live Runs that ADRs cite
GLOSSARY = "docs/adr/0038-the-kernel-reads-both-languages-before-it-writes-english.md"

# Text that stays Chinese for good, or until the condition named. Everything else in CHINESE_LINES is waiting for
# its translation slice.
STAYS_CHINESE = {
    "kernel/order_drafts.py": "the Order screen's Chinese trigger words: people write Orders in Chinese",
    "kernel/triage.py": "triage's Chinese warning words; the Chinese answer format, while SIA's own part teaches it",
    "kernel/workflow_host.py": "the Chinese words that ask for the Kernel's source (REACH_WORDS)",
    "kernel/records.py": "Chinese sentence ends for the screen's quotes",
    "kernel/keeper.py": "Chinese quote marks in evidence; reads the Chinese inbox and draft forms",
    "kernel/core_review.py": "reads the Chinese answer words, while any prompt teaches them",
    "kernel/fake_agent.py": "reads an old seed's Chinese Order reference (the roundtrip check runs old seeds)",
    "kernel/resuming.py": "reads the Chinese person-stop prefix, while a Kernel older than ADR-0038 can be rolled back to",
    "kernel/runs.py": "writes the Chinese person-stop reason, until no Kernel older than ADR-0038 is a rollback target",
    "kernel/desks.py": "the Chinese project mark and approval note section, read and written as above",
    "kernel/picking.py": "the Chinese inbox and question forms, read and written as above",
    "kernel/merge.py": "the Chinese overwrite placeholders, read and written as above",
    "kernel/limits.py": "reads the Chinese refusal prefix",
    "kernel/candidate_checks.py": "remote check results SIA's own part reads (passed/failed/unverified come later)",
    "kernel/review_copy.py": "the baseline commit message SIA's own part looks for",
    "kernel/own_commands.py": "the Kernel prefix SIA's own part points the user at",
    "docs/adr/0023-kernel-line-old-kernel-gates-approver-is-a-slot.md": "the gate's character list a SIA test pins",
    "tests/nested_sandbox.py": "exit code 71's words, which SIA's own part names",
    "tests/fixtures/order_screen_probes.json": "Chinese probes for the Order screen",
    "tests/test_screen_english.py": "Chinese twins of the English screen probes",
    "tests/test_english_contracts.py": "the old Chinese form of every contract, fed beside the English one",
}

# Lines with Chinese in them, per file: seeded from the tree ADR-0038 landed on.
CHINESE_LINES = {
}


def scanned() -> list[str]:
    files = {p for pattern in SCANNED for p in REPO.glob(pattern) if p.is_file()}
    files |= {REPO / rel for rel in ownership.KERNEL_VISIBLE if (REPO / rel).is_file()}
    rels = (p.relative_to(REPO).as_posix() for p in files)
    return sorted(r for r in rels if not r.startswith(EXEMPT) and "__pycache__" not in r)


def chinese_lines(rel: str) -> list[tuple[int, str]]:
    text = (REPO / rel).read_text(encoding="utf-8", errors="replace")
    return [(n, line) for n, line in enumerate(text.splitlines(), 1) if CJK.search(line)]


def counts() -> dict[str, int]:
    return {rel: len(chinese_lines(rel)) for rel in scanned()}


class NoNewChinese(unittest.TestCase):

    def test_no_file_gains_a_line_with_chinese(self):
        over = []
        for rel in scanned():
            found = chinese_lines(rel)
            if len(found) > CHINESE_LINES.get(rel, 0):
                over.append(f"{rel}: {len(found)} lines with Chinese, {CHINESE_LINES.get(rel, 0)} allowed")
                over += [f"  {rel}:{n}: {line.strip()[:100]}" for n, line in found]
        self.assertEqual(over, [], f"\nWrite these in English, with the terms in {GLOSSARY} (Glossary). A count "
                                   "above its cap means a line was added; only text named in STAYS_CHINESE keeps "
                                   "Chinese, and a slice that translates lowers the cap.")

    def test_allowances_name_real_files(self):
        real = set(scanned())
        self.assertEqual(sorted(set(CHINESE_LINES) - real), [], "\nGone: drop from CHINESE_LINES.")
        self.assertEqual(sorted(set(STAYS_CHINESE) - set(CHINESE_LINES)), [],
                         "\nEvery file in STAYS_CHINESE keeps a row in CHINESE_LINES.")


if __name__ == "__main__":
    unittest.main()
