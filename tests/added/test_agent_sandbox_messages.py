"""#755: when the Kernel's tests run in an instance's sandbox, three things are said in the open.

1. A nested sandbox cannot start: every failing or erroring test carries a plain sentence (tests/nested_sandbox.py hooks where unittest records results,
   so tests that start a sandbox directly and tests that start one through `sia` both count); it is added only when
   measured that it cannot start, and pass or fail does not change by one character (nothing is skipped).
2. The label the Kernel store adds (.sia-kernel.json) is not an unowned file; other unowned files and fake labels of the same name are still reported.
3. The note the Kernel adds for the reviewer says what to do with a test group that cannot finish (tests.test_picking).

No sandbox and no instance start here: the call that probes the sandbox is replaced with a fake.
"""

import io
import json
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from kernel import kernel_approval, kernel_flow
from tests import nested_sandbox
from tests import test_seed_project as seed


def sample():
    """Four tests run for a result of their own: how starting a sandbox directly fails, an error, a pass, a skip.
    Written inside a function: at the top of the module they would run as this file's own tests."""
    class Sample(unittest.TestCase):
        def test_fails(self):
            self.assertEqual(71, 0)  # the one in tests.test_kernel_flow that starts a sandbox directly fails like this in an instance's sandbox

        def test_errors(self):
            raise ValueError("not enough values to unpack")

        def test_passes(self):
            pass

        def test_skipped(self):
            self.skipTest("skipped anyway")
    return Sample


def run_sample(starts: bool, result_class=unittest.TestResult, case=None):
    result = result_class(io.StringIO(), True, 1) if result_class is not unittest.TestResult else result_class()
    with mock.patch.object(nested_sandbox, "PROBED", [starts]):
        unittest.defaultTestLoader.loadTestsFromTestCase(case or sample()).run(result)
    return result


class NestedSandboxIsNamed(unittest.TestCase):
    def test_every_failure_and_error_carries_the_reason_when_no_sandbox_can_start(self):
        result = run_sample(starts=False)
        (_, failed), (_, errored) = result.failures[0], result.errors[0]
        for text in (failed, errored):
            self.assertIn(nested_sandbox.NESTED_SANDBOX_WHY, text)
            self.assertEqual(text.count(nested_sandbox.NESTED_SANDBOX_WHY), 1)
        self.assertIn("71 != 0", failed)  # the original failure text, not one character missing
        self.assertIn("not enough values to unpack", errored)
        for words in ("本环境起不了下一层沙箱", "退出码 71", "不是被测的改动弄坏的", "不起沙箱的测试，失败照旧算数"):
            self.assertIn(words, nested_sandbox.NESTED_SANDBOX_WHY)

    def test_nothing_is_added_where_a_sandbox_does_start(self):
        result = run_sample(starts=True)
        self.assertNotIn("本环境起不了下一层沙箱", result.failures[0][1] + result.errors[0][1])

    def test_pass_fail_error_and_skip_counts_are_the_same_either_way(self):
        for starts in (False, True):
            result = run_sample(starts)
            counts = (result.testsRun, len(result.failures), len(result.errors), len(result.skipped))
            self.assertEqual(counts, (4, 1, 1, 1), starts)
            self.assertFalse(result.wasSuccessful())

    def test_results_that_subclass_the_plain_one_get_it_too(self):
        # bin/test's Recorder is a subclass of TextTestResult; it takes each test's text from failures / errors
        result = run_sample(starts=False, result_class=unittest.TextTestResult)
        self.assertIn(nested_sandbox.NESTED_SANDBOX_WHY, result.failures[0][1])
        self.assertIn(nested_sandbox.NESTED_SANDBOX_WHY, result.errors[0][1])

    def test_probe_counts_only_that_exit_code_as_cannot_start(self):
        for code, starts in ((71, False), (0, True), (1, True), (65, True)):
            with mock.patch.object(nested_sandbox, "REAL_RUN", return_value=mock.Mock(returncode=code)):
                self.assertEqual(nested_sandbox.nested_sandbox_starts(), starts, code)
        with mock.patch.object(nested_sandbox, "REAL_RUN", side_effect=FileNotFoundError("no sandbox-exec")):
            self.assertTrue(nested_sandbox.nested_sandbox_starts())

    def test_probe_is_not_fooled_by_a_test_that_has_replaced_subprocess_run(self):
        real = mock.Mock(return_value=mock.Mock(returncode=71))
        fake = mock.Mock(return_value=mock.Mock(returncode=0))
        with mock.patch.object(nested_sandbox, "REAL_RUN", real), mock.patch.object(nested_sandbox.subprocess, "run", fake):
            self.assertFalse(nested_sandbox.nested_sandbox_starts())
        fake.assert_not_called()
        self.assertIsNot(nested_sandbox.REAL_RUN, real)

    def test_failures_and_errors_inside_subtests_carry_it_too(self):
        class InSubTests(unittest.TestCase):
            def test_several(self):
                for parallel in (None, 2):
                    with self.subTest(parallel=parallel):
                        self.assertIn("this round done: #1", "this round not done: #1")
                with self.subTest("error"):
                    raise ValueError("boom")
                with self.subTest("pass"):
                    pass
        for starts, noted in ((False, 1), (True, 0)):
            for result_class in (unittest.TestResult, unittest.TextTestResult):
                result = run_sample(starts, result_class, InSubTests)
                self.assertEqual((len(result.failures), len(result.errors)), (2, 1))
                for _, text in result.failures + result.errors:
                    self.assertEqual(text.count(nested_sandbox.NESTED_SANDBOX_WHY), noted, text)

    def test_an_exception_that_cannot_take_a_note_is_recorded_as_before(self):
        with mock.patch.object(nested_sandbox, "PROBED", [False]):
            nested_sandbox.note(None)
            nested_sandbox.note((None, None, None))
            nested_sandbox.note((object, object(), None))  # an exception on old Python has no add_note

    def test_probe_runs_once_per_process_and_only_after_something_did_not_pass(self):
        calls = []

        def probe():
            calls.append(1)
            return False
        with mock.patch.object(nested_sandbox, "PROBED", []), mock.patch.object(nested_sandbox, "nested_sandbox_starts", probe):
            self.assertEqual(calls, [])
            self.assertTrue(nested_sandbox.cannot_nest())
            self.assertTrue(nested_sandbox.cannot_nest())
        self.assertEqual(calls, [1])


class StoreLabelHasNoOwnerToFind(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)
        self.label = self.root / kernel_approval.KERNEL_META

    def write_label(self, meta) -> None:
        self.label.write_text(json.dumps(meta), encoding="utf-8")

    def test_the_stores_label_is_not_reported(self):
        self.write_label({"ref": "seed", "id": "seed-1", "format": 1, "stored_at": 1.0})
        files = [kernel_approval.KERNEL_META, "kernel/cli.py", "sia/workflow.py"]
        self.assertEqual(seed.unowned(self.root, files), ([], []))

    def test_any_other_stray_file_is_still_reported(self):
        self.write_label({"id": "seed-1", "format": 1, "stored_at": 1.0})
        (self.root / "notes").mkdir()
        (self.root / "notes" / kernel_approval.KERNEL_META).write_text(self.label.read_text())
        stray = ["stray.txt", ".sia-kernel.json.bak", "notes/" + kernel_approval.KERNEL_META]
        self.assertEqual(seed.unowned(self.root, [kernel_approval.KERNEL_META, *stray]), ([], stray))

    def test_a_file_with_the_labels_name_that_the_store_did_not_write_is_reported(self):
        for meta in ({"id": "x"}, ["id", "format", "stored_at"], "id format stored_at"):
            self.write_label(meta)
            self.assertEqual(seed.unowned(self.root, [kernel_approval.KERNEL_META]), ([], [kernel_approval.KERNEL_META]))
        self.label.write_text("not JSON")
        self.assertEqual(seed.unowned(self.root, [kernel_approval.KERNEL_META]), ([], [kernel_approval.KERNEL_META]))
        self.label.unlink()
        self.assertEqual(seed.unowned(self.root, [kernel_approval.KERNEL_META]), ([], [kernel_approval.KERNEL_META]))

    def test_a_file_owned_twice_is_still_reported(self):
        both, neither = seed.unowned(self.root, ["sia/workflow.py", "kernel/cli.py"])
        self.assertEqual((both, neither), ([], []))
        with mock.patch.object(seed.ownership, "seed_files", return_value=["kernel/cli.py"]):
            self.assertEqual(seed.unowned(self.root, ["kernel/cli.py"]), (["kernel/cli.py"], []))


class ReviewerIsToldWhatToDoWithTestsThatCannotFinish(unittest.TestCase):
    def note(self, **patched) -> str:
        k, a = mock.Mock(), {"id": "a-0001"}
        with mock.patch.object(kernel_flow, "_tests_for_reviewer", **patched):
            return kernel_flow._review_tests(k, a, Path("copy"), lambda: 0.0)

    def test_rule_names_the_module_and_each_step(self):
        for words in ("tests.test_picking", "tests/added/", "that one test by id", "Do not rerun the lists above",
                      "swaps in nothing that fails", "is no reason to fail", "stop it", "in the change note",
                      "what you did not run, with the command and the reason", "do not call it checked"):
            self.assertIn(words, kernel_flow.CANNOT_FINISH)

    def test_rule_follows_the_results_the_kernel_ran(self):
        self.assertEqual(self.note(return_value="the results"), "the results\n" + kernel_flow.CANNOT_FINISH)

    def test_rule_follows_the_note_that_nothing_was_run(self):
        note = self.note(side_effect=MemoryError())
        self.assertIn("it did not run the existing tests related to this change first: running them failed (MemoryError)",
                      note)
        self.assertTrue(note.endswith(kernel_flow.CANNOT_FINISH), note)

    def test_no_note_stays_no_note(self):
        self.assertEqual(self.note(return_value=""), "")


if __name__ == "__main__":
    unittest.main()
