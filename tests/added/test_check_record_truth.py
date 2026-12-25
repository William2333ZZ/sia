"""The record of a Kernel change's checks says why no second review ran, and counts the tests that passed.

Under kernel_line.scope "all" no change gets a second review: a person approves instead. The core_review entry must
say so and name the core files touched (or say it touches none); in the other scope the old words stay.
counts.old_tests must be the number the old_tests entry says passed, not counting tests skipped or not runnable here.
"""

import json
import re
import shutil
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from kernel import kernel_box, kernel_checks, kernel_flow, kernel_gate, kernel_line
from kernel.supervisor import Kernel

REPO = Path(__file__).resolve().parents[2]
KERNEL_FILES = ("kernel/kernel_line.py", "kernel/records.py", "kernel/query.py")
CORE = "kernel/records.py"
OPEN = "kernel/query.py"


class TheRecordSaysWhy(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="sia-core-reason-")).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.home = self.tmp / "home"
        (self.home / "kernel").mkdir(parents=True)
        self.k = Kernel(self.home)
        self.base_id = "k1"
        self.base = self.home / "kernel" / "kernels" / self.base_id
        (self.base / "kernel").mkdir(parents=True)
        for rel in KERNEL_FILES:
            shutil.copy2(REPO / rel, self.base / rel)
        (self.base / "kernel" / "supervisor.py").write_text("X = 1\n", encoding="utf-8")

    def write_config(self, **line) -> None:
        cfg = {"kernel_line": {"enabled": True, **line}}
        (self.home / "kernel" / "config.json").write_text(json.dumps(cfg), encoding="utf-8")

    def verified(self, rel: str, **line) -> tuple[dict, str]:
        """Run _verify on a change of rel, then read the record as `sia kernel-pending <run>` prints it."""
        self.write_config(**line)
        ws = self.tmp / "work" / "a-0001"
        impl = ws / "impl"
        shutil.copytree(self.base, impl)
        changed = impl / rel
        changed.write_text(changed.read_text(encoding="utf-8") + "\n# one more line of notes\n", encoding="utf-8")
        a = {"id": "a-0001", "number": 1, "kind": "kernel", "status": "waiting", "phase": "kernel_verify",
             "workspace": str(ws), "reason": "done", "history": [], "kernel_line": {"base": self.base_id}}
        self.addCleanup(kernel_box.remove, kernel_gate.candidate(self.k, a).parent)
        with mock.patch.object(kernel_flow.review_copy, "done_gate", return_value=""):
            out = kernel_flow._verify(self.k, a, None)
        self.assertIsNone(out, out)
        code, text = kernel_flow.command(self.k, "kernel-pending", a["id"], None, "")
        self.assertEqual(code, 0, text)
        return a, text

    def test_scope_all_names_the_core_file_it_touches(self):
        a, text = self.verified(CORE, scope="all", approver="coordinator")
        self.assertIn('with kernel_line.scope "all" no change gets a second review; '
                      f'this one touches core files: {CORE}', text)
        self.assertNotIn("the change touches no core file", text)

    def test_scope_all_says_when_it_touches_no_core_file(self):
        a, text = self.verified(OPEN, scope="all", approver="coordinator")
        self.assertIn('with kernel_line.scope "all" no change gets a second review; '
                      'this one touches no core file', text)

    def test_the_other_scope_keeps_the_old_words(self):
        a, text = self.verified(OPEN, scope="open")
        self.assertIn("not run: the change touches no core file", text)


class SkippedTestsAreNotCountedAsPassed(unittest.TestCase):
    A, B = "tests.test_language.NoNewChinese.test_a", "tests.test_language.NoNewChinese.test_b"

    def test_a_test_skipped_on_both_kernels_is_not_in_counts_old_tests(self):
        work = Path(tempfile.mkdtemp(prefix="sia-old-count-")).resolve()
        self.addCleanup(kernel_box.remove, work)
        k = SimpleNamespace(home=work / "home", runs_dir=work / "runs", stop_requested=lambda: False,
                            record=SimpleNamespace(event=lambda *a, **kw: None))
        a = {"id": "a-0001", "workspace": str(work / "a-0001"), "kernel_line": {"fingerprint": "f" * 64}}
        new = {self.A: {"status": "ok"}, self.B: {"status": "skip", "detail": "skipped here too"}}
        old = {self.B: {"status": "skip", "detail": "skipped here too"}}

        def run(k_, command, cwd, log, *rest):
            log.write_text("")
            if "--json" in command:
                out = Path(command[command.index("--json") + 1])
                rows = old if out.name == "old.json" else new
                out.write_text(json.dumps([{"id": t, **r} for t, r in rows.items()]))
            return "finished", 0, 0

        listed = {t for t in {*new, *old} if t.isprintable()}
        asked = mock.Mock(suite=tuple((t, "") for t in sorted(listed)), boxed=(), fresh=(), elsewhere=())
        with mock.patch.object(kernel_box, "run", run), \
                mock.patch.object(kernel_line, "pick_tests", return_value=asked), \
                mock.patch.object(kernel_line, "test_inventory", return_value=dict.fromkeys(listed)):
            ending, why, found = kernel_checks.checks(k, a, REPO, REPO, kernel_gate.Settings(), lambda: 3600.0)
        self.assertEqual((ending, why), ("finished", ""))
        entry = next(r for r in a[kernel_checks.RECORD] if r["name"] == "old_tests")
        m = re.match(r"^(\d+) tests? passed", entry["reason"])
        self.assertIsNotNone(m, entry["reason"])
        self.assertEqual(found["counts"]["old_tests"], int(m.group(1)))
        self.assertEqual(found["counts"]["old_tests"], 1)
        self.assertIn("1 did not run: 1 cannot run here", entry["reason"])


if __name__ == "__main__":
    unittest.main()
