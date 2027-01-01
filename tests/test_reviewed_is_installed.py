"""What the reviewer sees is what gets installed and pushed (the review comments on Order #598).

- A copy to install that does not match the review copy is refused, and so is one pushed to a project repo;
- someone changing paths while the work copy is copied cannot get things from outside copied; what cannot be copied fails this
Run cleanly.
"""

import os
import stat
import subprocess
import tempfile
import threading
import types
import unittest
from pathlib import Path
from unittest import mock

from kernel import landing, project_flow, project_tree, review_copy, runs, step, version_flow, versions
from tests import test_stage_links
from tests.test_stage_links import SECRET
from tests.test_version_store import GOOD_IMPL, VersionTestCase

class Reviewed(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.ws = self.root / "ws"
        (self.ws / "impl" / "sia").mkdir(parents=True)
        (self.ws / "review").mkdir()
        (self.ws / "impl" / "sia" / "a.py").write_text("x = 1\n")
        self.events = []
        self.k = types.SimpleNamespace(kernel_dir=self.root / "kernel", works_on=lambda a: None,
                                       runs=types.SimpleNamespace(save=lambda a: None),
                                       record=types.SimpleNamespace(
            event=lambda *a, **f: self.events.append((a, f))))
        self.a = {"id": "a-0001", "workspace": str(self.ws), "item": {"number": 1}, "kind": "sia", "history": []}
        review_copy.ensure_workspace(self.k, self.a)
        (self.ws / "impl" / "sia" / "a.py").write_text("x = 2\n")

    def reviewed(self) -> dict:
        ok, data, _ = review_copy.op_review_copy(self.k, self.a, {"op": "review_copy"})
        self.a["history"] = [{"kernel": "review_copy", "ok": ok, "data": data},
                             {"role": "reviewer", "skill": "code-review", "ok": True, "result": {"verdict": "pass"}}]
        return data

    def test_what_a_call_that_broke_off_wrote_is_no_verdict(self):
        self.reviewed()
        copy, passed = self.a["history"]
        failed = {**passed, "result": {"verdict": "fail"}}
        for history, counts in (([passed, {**failed, "ok": False}], True), ([{**passed, "ok": False}], False), ([failed, {**passed, "ok": False}], False)):
            self.a["history"] = [copy, *history]
            self.assertEqual((review_copy.had_passed(self.k, self.a), "did not pass Review" in review_copy.done_gate(self.k, self.a)), (counts, not counts))
        self.a["history"] = [copy, passed]
        (self.ws / "impl" / "sia" / "a.py").write_text("x = 3\n")
        self.assertFalse(review_copy.had_passed(self.k, self.a), "the program that broke off had changed the copy")

    def test_what_is_recorded_is_the_copy_the_reviewer_gets(self):
        real = review_copy._git

        def late(cwd, *args, **kw):  # after the copy and before the fingerprint is recorded, the work copy changes again
            real(cwd, *args, **kw)
            if args[0] == "commit" and not args[-1].startswith(review_copy.START):
                (self.ws / "impl" / "sia" / "a.py").write_text("x = 3  # the reviewer did not see this\n")
        with mock.patch.object(review_copy, "_git", late):
            data = self.reviewed()
        self.assertEqual(data["digest"], review_copy.tree_digest(self.ws / "review" / "copy"))
        self.assertIn("the change was not reviewed", review_copy.done_gate(self.k, self.a))

    def flow(self, between) -> list[str]:
        refused = []
        self.reviewed()
        self.a.update(base_version=1, status="succeeded", phase="work", reason="done")
        real = versions.VersionStore.stage

        def stage(store, attempt, source):
            between()
            return real(store, attempt, source)

        class Passed(Exception):
            pass

        def through(*_):
            raise Passed
        with mock.patch.object(step, "run_segment", lambda *_: runs.Finished.succeeded("done")), \
                mock.patch.object(landing, "close", lambda *_, **__: landing.Recorded("ok")), \
                mock.patch.object(versions.VersionStore, "stage", stage), \
                mock.patch.object(landing, "settle", lambda k, a, line, out: refused.append(out.why) or (1, out.why)), \
                mock.patch.object(version_flow, "_kernel_visible", through):
            try:
                landing.drive(self.k, self.a, None, None)
            except Passed:
                pass
        return refused

    def test_a_candidate_the_reviewer_did_not_see_is_not_installed(self):
        f = self.ws / "impl" / "sia" / "a.py"
        self.assertEqual(self.flow(lambda: None), [])
        [why] = self.flow(lambda: f.write_text("x = 9\n"))
        self.assertIn("the change was not reviewed", why)
        self.assertFalse((self.root / "kernel" / "versions" / "candidates" / "a-0001").exists())

    def test_making_a_file_executable_after_the_review_counts(self):
        [why] = self.flow(lambda: (self.ws / "impl" / "sia" / "a.py").chmod(0o755))
        self.assertIn("the change was not reviewed", why)

    def test_only_making_a_file_executable_still_needs_a_review(self):
        (self.ws / "impl" / "sia" / "a.py").write_text("x = 1\n")
        self.assertEqual(review_copy.done_gate(self.k, self.a), "")
        (self.ws / "impl" / "sia" / "a.py").chmod(0o755)
        self.assertIn("the change never went to Review", review_copy.done_gate(self.k, self.a))

    def kernel_line(self):
        """A Kernel Line Run reaches the frozen candidate (kernel_flow._verify): return (the frozen candidate, the reason it was
        refused)."""
        from kernel import kernel_box, kernel_flow, kernel_gate
        self.k.home = self.root
        self.a["kernel_line"] = {"base": "b"}
        cand = kernel_gate.candidate(self.k, self.a)
        self.addCleanup(kernel_box.remove, cand.parent)

        class Passed(Exception):
            pass
        with mock.patch.multiple(kernel_gate, settings_in_force=lambda k: None, gate=mock.Mock(side_effect=Passed)), \
                mock.patch.object(kernel_flow.kernels, "path_of", lambda *_: self.root / "base"):
            try:
                return cand, kernel_flow._verify(self.k, self.a, None).why
            except Passed:
                return cand, ""

    def test_a_kernel_candidate_the_reviewer_did_not_see_is_not_frozen(self):
        f = self.ws / "impl" / "sia" / "a.py"
        self.reviewed()
        cand, why = self.kernel_line()
        self.assertEqual(((cand / "sia" / "a.py").read_text(), why), ("x = 2\n", ""))
        for change in (lambda: f.write_text("x = 9\n"), lambda: (f.write_text("x = 2\n"), f.chmod(0o755))):
            change()
            cand, why = self.kernel_line()
            self.assertIn("the change was not reviewed", why)
            self.assertFalse(cand.exists())

    def test_a_kernel_candidate_that_cannot_be_read_is_refused(self):
        f = self.ws / "impl" / "sia" / "a.py"
        self.reviewed()
        f.chmod(0)
        self.addCleanup(f.chmod, 0o644)
        cand, why = self.kernel_line()
        self.assertIn("a.py", why)
        self.assertFalse(cand.exists())

    def test_an_unreadable_file_is_a_plain_failure(self):
        self.reviewed()
        (self.ws / "impl" / "sia" / "a.py").chmod(0)
        self.addCleanup((self.ws / "impl" / "sia" / "a.py").chmod, 0o644)
        self.assertIn("cannot read", review_copy.done_gate(self.k, self.a))

    def test_a_project_tree_the_reviewer_did_not_see_is_not_pushed(self):
        a = {**self.a, "project": {"base_commit": "c"}, "reason": "", "merge_rounds": 0}

        def after(history, tree):
            a.update(history=history)
            with mock.patch.multiple(project_tree, project=lambda a: types.SimpleNamespace(name="front", repo="x/y"),
                                     mirror=lambda *_: None, tree_of=lambda *_: "base", stage=lambda *_: tree,
                                     shape_problems=lambda *_: ""):
                out = project_flow._after_review(self.k, a)
            return ("refused", out.why) if isinstance(out, landing.Rejected) else out
        copy = {"kernel": "review_copy", "ok": True, "data": {"digest": "d", "tree": "seen"}}
        self.assertIsNone(after([copy], "seen"))
        self.assertEqual(after([copy], "other")[0], "refused")
        self.assertEqual(after([], "other")[0], "refused")
        self.assertEqual(after([copy, {**copy, "ok": False, "data": {}}], "other")[0], "refused")
        # A review copy made before a Kernel switch did not record this: only the fingerprint is checked, as before
        self.assertIsNone(after([{**copy, "data": {"digest": "d"}}], "other"))


class Cleanly(test_stage_links.Stage):
    """The Stage cases run here too (in the same workspace)."""

    @unittest.skipUnless(hasattr(os, "chflags"), "locking a file this way exists only on macOS")
    def test_a_locked_file_next_to_a_link_leaves_nothing_behind(self):
        locked = self.impl / "sia" / "locked"
        locked.write_text("x")
        os.chflags(locked, stat.UF_IMMUTABLE)
        self.addCleanup(os.chflags, locked, 0)
        os.symlink("a.py", self.impl / "sia" / "link")
        self.refused("sia/link")
        self.assertFalse((self.store.candidates / "a-0001" / "tree").exists())

    def test_what_cannot_be_read_is_refused(self):
        for make in ((lambda p: p.write_text("x")), (lambda p: p.mkdir())):
            p = self.impl / "sia" / "closed"
            make(p)
            p.chmod(0)
            try:
                self.refused("sia/closed")
            finally:
                p.chmod(0o755)
                p.unlink() if p.is_file() else p.rmdir()

    def test_a_tree_too_deep_is_refused(self):
        here = os.open(self.impl, os.O_RDONLY)
        for _ in range(600):
            os.mkdir("d", dir_fd=here)
            below = os.open("d", os.O_RDONLY, dir_fd=here)
            os.close(here)
            here = below
        os.close(here)
        self.addCleanup(subprocess.run, ["/bin/rm", "-rf", str(self.impl / "d")])
        self.refused()

    def test_a_path_that_keeps_changing_never_brings_in_what_is_outside(self):
        done = threading.Event()
        spot, link, real = (self.impl / "sia" / n for n in ("zzz", ".l", ".r"))
        real.mkdir()
        (real / "secret").write_text("inside")
        os.symlink(self.root / "outside", link)

        def flip():
            while not done.is_set():
                for x in (real, link):
                    os.rename(x, spot)
                    os.rename(spot, x)
        t = threading.Thread(target=flip)
        t.start()
        try:
            for _ in range(150):
                try:
                    tree = self.store.stage("a-0001", self.impl)
                except versions.NotPlain:
                    continue
                for p in tree.rglob("*"):
                    self.assertFalse(p.is_symlink(), p)
                    self.assertFalse(p.is_file() and SECRET in p.read_text(), p)
        finally:
            done.set()
            t.join()

    def test_an_empty_directory_is_not_installed(self):
        # git does not record empty directories, so the reviewer cannot see them, and what is installed does not have them either.
        (self.impl / "sia" / "empty" / "deeper").mkdir(parents=True)
        tree = self.store.stage("a-0001", self.impl)
        self.assertFalse((tree / "sia" / "empty").exists())


class RunFailsCleanly(VersionTestCase):
    def test_a_file_nobody_can_read(self):
        self.configure({**GOOD_IMPL, "run": [["/bin/sh", "-c", "echo x > sia/closed; chmod 0 sia/closed"]]})
        r = self.home.sia("run", "add a greeting command")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertNotIn("Traceback", r.stdout + r.stderr)
        self.assertEqual(self.current(), 1)


if __name__ == "__main__":
    unittest.main()
