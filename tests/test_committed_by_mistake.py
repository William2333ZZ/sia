"""A file that the project committed by mistake (__pycache__, .DS_Store): a Run's change of it or link in its place is no
part of the change, and one the Run took away is part of it (Order #1423)."""
import os
import subprocess
import unittest
from types import SimpleNamespace

from kernel import project_tree, projects, review_copy
from tests import test_review_copy_ignored


class CommittedByMistake(unittest.TestCase):
    def test_change_of_a_file_committed_by_mistake_stays_out_and_its_removal_stays_in(self):
        def mutate(impl):
            (impl / "lib" / "a.py").write_text("x = 2\n")
            (impl / ".DS_Store").write_text("changed\n")
            (impl / "lib" / "__pycache__" / "one.pyc").write_bytes(b"changed")
            (impl / "lib" / "__pycache__" / "two.pyc").unlink()
            (impl / "lib" / "__pycache__" / "three.pyc").unlink()
            os.symlink("../a.py", impl / "lib" / "__pycache__" / "three.pyc")

        case = test_review_copy_ignored.ProjectReviewCopyEqualsPushedTree("runTest")
        try:
            copy = case.check(
                mutate, {"lib/a.py": "x = 1\n", ".DS_Store": "kept by mistake\n",
                         "lib/__pycache__/one.pyc": b"one", "lib/__pycache__/two.pyc": b"two",
                         "lib/__pycache__/three.pyc": b"three"})
            base = test_review_copy_ignored._tree(copy / ".git", "HEAD~1")
            change = test_review_copy_ignored._tree(copy / ".git", "HEAD")
            self.assertEqual(set(base) - set(change), {b"lib/__pycache__/two.pyc"})
            self.assertEqual(set(change) - set(base), set())
            self.assertEqual({path for path in base if path in change and base[path] != change[path]}, {b"lib/a.py"})
            for name, want in ((b".DS_Store", b"kept by mistake\n"), (b"lib/__pycache__/one.pyc", b"one"),
                               (b"lib/__pycache__/three.pyc", b"three")):
                blob = subprocess.run(["git", "--git-dir", str(copy / ".git"), "cat-file", "blob",
                                       change[name].split()[2]], check=True, capture_output=True).stdout
                self.assertEqual(blob, want)
            status = subprocess.run(["git", "-C", str(copy), "status", "--porcelain"], check=True,
                                    capture_output=True, text=True).stdout
            self.assertEqual(status, "")
            root = copy.parents[2]
            k = SimpleNamespace(kernel_dir=root / "kernel")
            start = subprocess.run(["git", "-C", str(copy), "rev-parse", "HEAD~1^{tree}"], check=True,
                                   capture_output=True, text=True).stdout.strip()
            a = {"id": "a-0001", "workspace": str(root / "ws"), "item": {"number": 590}, "kind": projects.KIND,
                 "project": {"name": "front", "repo": "x/y", "branch": "main", "check": ["true"], "base_commit": start}}
            os.renames(root / "mirror.git", project_tree.mirror_at(k, "front"))
            _, data, _ = review_copy.op_review_copy(k, a, {"op": "review_copy"})
            a["history"] = [{"kernel": "review_copy", "ok": True, "data": data},
                            {"role": "reviewer", "skill": "code-review", "ok": True, "result": {"verdict": "pass"}}]
            self.assertEqual(review_copy.done_gate(k, a), "")
            # Some older Kernels that take the Run over compare these two of the work copy with the ones on record.
            impl, base = root / "ws" / "impl", review_copy.baseline_dir(k, a)
            self.assertEqual((data["digest"], data["executables"]),
                             (review_copy.impl_digest(a, impl, base), review_copy.executables(impl, base)))
        finally:
            case.doCleanups()


if __name__ == "__main__":
    unittest.main()
