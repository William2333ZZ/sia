"""When the next sandbox level cannot start, say why on every test that fails (#755). tests/__init__.py imports this,
and importing hooks it in.

When tests run in an instance's sandbox, every test that starts a sandbox fails to (macOS does not let a sandboxed
process add another level; sandbox-exec ends with 71), each failing in its own way, so it looks as if the change under
test broke it. This adds one note to every test that fails or errors, only when a measurement confirmed that this
environment cannot start a sandbox. Pass or fail does not change: nothing is skipped, no failure becomes a pass and no
pass a failure. Where a sandbox can start, nothing is added.
"""

import subprocess
import unittest

NESTED_SANDBOX_EXIT = 71
NESTED_SANDBOX_WHY = (
    f"注意：实测本环境起不了下一层沙箱（sandbox-exec 退出码 {NESTED_SANDBOX_EXIT}：跑测试的进程自己已经在沙箱里，"
    "macOS 不许再套一层）。这条测试如果要起沙箱或起实例，它在这里跑不了，这次失败不是被测的改动弄坏的，"
    "要在沙箱外重跑才算数；不起沙箱的测试，失败照旧算数。")
PROBED: list[bool] = []  # tried once per process, never again: [whether it can start]
# The real subprocess.run is kept at import: when the first failure is noted, a test may have swapped subprocess.run
# for a fake (its cleanup not done yet), and the probe must not call that fake.
REAL_RUN = subprocess.run


def nested_sandbox_starts() -> bool:
    """Whether one sandbox level can start here: really start a smallest sandbox that allows everything. Only a clear end
    with NESTED_SANDBOX_EXIT means it cannot; no sandbox-exec (another system) or any other error on the try counts as
    can, and the failure is reported as it is."""
    try:
        p = REAL_RUN(["/usr/bin/sandbox-exec", "-p", "(version 1)(allow default)", "/usr/bin/true"],
                     capture_output=True, timeout=30)
    except (OSError, subprocess.SubprocessError):
        return True
    return p.returncode != NESTED_SANDBOX_EXIT


def cannot_nest() -> bool:
    """A measurement confirmed this environment cannot start the next sandbox level. Tried only when a test first fails,
    once per process."""
    if not PROBED:
        PROBED.append(nested_sandbox_starts())
    return not PROBED[0]


def note(err) -> None:
    """err is the (type, exception, traceback) unittest hands over, or None (nothing went wrong). When no sandbox can start,
    the exception gets the note, shown with its traceback.
    The note uses add_note (Python 3.11 and later); an older Python has none, so nothing is added and the result is
    recorded as usual."""
    error = err[1] if err else None
    if error is None or not hasattr(error, "add_note") or not cannot_nest():
        return
    if NESTED_SANDBOX_WHY not in getattr(error, "__notes__", ()):
        error.add_note(NESTED_SANDBOX_WHY)


def _noting(plain):
    """Wrap the TestResult methods that record failures and errors: add the note first, then record as usual."""
    def add(self, test, err):
        note(err)
        plain(self, test, err)
    return add


def _noting_subtest(plain):
    """A failure inside subTest skips addFailure / addError; unittest records it right in addSubTest, so wrap that too."""
    def add(self, test, subtest, err):
        note(err)
        plain(self, test, subtest, err)
    return add


unittest.TestResult.addFailure = _noting(unittest.TestResult.addFailure)
unittest.TestResult.addError = _noting(unittest.TestResult.addError)
unittest.TestResult.addSubTest = _noting_subtest(unittest.TestResult.addSubTest)
