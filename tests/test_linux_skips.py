"""Existing tests that test macOS itself and need not run on other systems (ADR-0030).

    python3 tests/test_linux_skips.py     # on Linux, run every test not on the list

Nothing else that fails may go on the list: that is a defect to fix. The list follows the test code; whether an
entry really belongs here is decided by what runs on Linux."""

import os
import subprocess
import sys
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]

# "tests.module", "tests.module:Class" or "tests.module:Class.test": one reason
MAC_ONLY = {
    "tests.test_isolation": "whether the macOS sandbox (sandbox-exec, launchd, keychain, clipboard) isolates; Linux's is in test_linux_isolation.py",
    **{f"tests.{name}": "a Kernel Line swap-in is checked in the outer macOS sandbox (sandbox-exec); Linux has none, so nothing is swapped in" for name in (
        "test_kernel_flow:ApprovedChangeIsSwitchedIn", "test_kernel_flow:InsideTheBox",
        "test_kernel_flow:MergedButNotRecorded", "test_kernel_flow:RolledBackByTheGuard",
        "test_kernel_flow:Refused.test_a_new_check_that_fails_is_refused",
        "test_kernel_flow:Refused.test_a_stored_kernel_already_sitting_under_the_name_must_match_the_fingerprint",
        "test_kernel_flow:Refused.test_candidate_code_does_not_run_before_approval_and_then_only_inside_a_box",
        "test_kernel_flow:PureParts.test_a_double_forked_daemon_is_still_found",
        "test_kernel_flow:PureParts.test_a_process_that_keeps_hopping_is_at_least_noticed",
        "test_kernel_flow_core:NotPassed", "test_kernel_flow_core:PassedReviewThenApproval",
        "test_kernel_flow_core:Waits", "test_kernel_scope_all:InstalledByItself",
        "test_kernel_checks_env:InTheCheckEnvironment."
        "test_what_cannot_run_there_is_set_aside_and_said_and_the_candidate_is_installed")},
    **{f"tests.{name}": "Claude Code and Codex cannot be used on Linux yet, which an earlier gate already says" for name in (
        "test_codex:CodexPieces.test_real_codex_in_config_without_sia_login_is_refused_with_the_command",
        "test_real_channels:SkillCopyCheck.test_changed_copy_gives_a_plain_refusal_not_a_crash")},
    "tests.test_own_commands:KernelStaysInCharge."
    "test_a_command_that_never_reads_a_large_input_is_still_stopped_at_the_timeout":
        "the test puts 300,000 characters in one command line argument, which Linux does not take",
    "tests.test_parallel:LaunchedSeedAndOldHomes": "starts from an old Kernel that only knows macOS",
}


def covers(entry: str, test_id: str) -> bool:
    name = entry.replace(":", ".")
    return test_id == name or test_id.startswith(name + ".")


def all_ids() -> list[str]:
    def flat(suite):
        for x in suite:
            if isinstance(x, unittest.TestSuite):
                yield from flat(x)
            else:
                yield x.id()
    return sorted(set(flat(unittest.TestLoader().discover(str(REPO), top_level_dir=str(REPO)))))


class TheList(unittest.TestCase):
    def test_every_name_exists_and_has_a_reason(self):
        ids = all_ids()
        for entry, why in MAC_ONLY.items():
            self.assertTrue(why.strip(), entry)
            self.assertTrue(any(covers(entry, i) for i in ids), f"No such test: {entry}")


def main() -> int:
    os.chdir(REPO)
    sys.path.insert(0, str(REPO))
    rest = [i for i in all_ids() if not any(covers(e, i) for e in MAC_ONLY)]
    return subprocess.run([sys.executable, "bin/test", *rest]).returncode


if __name__ == "__main__":
    sys.exit(main())
