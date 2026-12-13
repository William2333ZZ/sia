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
CJK = re.compile(r"[\u3000-\u303f\u3400-\u9fff\uf900-\ufaff\uff00-\uffef]")
SCANNED = ("kernel/**/*.py", "kernel/*.md", "guard/*.py", "bin/*", "tests/**/*.py", "tests/**/*.json", "tests/added/*.md")
EXEMPT = ("kernel/vendor/", "tests/results/")  # vendored skills; dated evidence of past live Runs that ADRs cite
GLOSSARY = "docs/adr/0038-the-kernel-reads-both-languages-before-it-writes-english.md"

# Text that stays Chinese for good, or until the condition named. Everything else in CHINESE_LINES is waiting for
# its translation slice.
QUOTED = ("a decision record quotes the person's own words and the exact Chinese text the Kernel wrote or "
          "read then, each with an English gloss")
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
    "docs/adr/0023-kernel-line-old-kernel-gates-approver-is-a-slot.md": (
        "the gate's character list a SIA test pins; and " + QUOTED),
    "docs/adr/0001-standalone-system-with-heterogeneous-agents.md": QUOTED,
    "docs/adr/0003-self-directed-bootstrapping.md": QUOTED,
    "docs/adr/0006-kernel-isolation-by-os-sandbox.md": QUOTED,
    "docs/adr/0008-seed-orchestration-is-the-existing-project-workflow.md": QUOTED,
    "docs/adr/0009-github-access-through-a-kernel-broker.md": QUOTED,
    "docs/adr/0010-instances-may-hold-user-credentials-in-first-version.md": QUOTED,
    "docs/adr/0011-serial-version-swap-parallel-work-inside-an-attempt.md": QUOTED,
    "docs/adr/0012-orchestration-trusts-the-instances-kernel-holds-the-bottom-lines.md": QUOTED,
    "docs/adr/0013-rules-sink-into-structure-and-checks-prose-last.md": QUOTED,
    "docs/adr/0014-each-path-has-one-owner-version-store-is-the-truth.md": QUOTED,
    "docs/adr/0015-own-commands-run-in-the-sandbox-with-query-data.md": QUOTED,
    "docs/adr/0016-parallel-attempts-one-store-install-in-turn.md": QUOTED,
    "docs/adr/0017-codex-second-agent-program.md": QUOTED,
    "docs/adr/0018-each-attempt-is-a-pr-on-a-separate-live-branch.md": QUOTED,
    "docs/adr/0020-plan-usage-not-dollars.md": QUOTED,
    "docs/adr/0021-dispatch-gates-not-a-total-budget.md": QUOTED,
    "docs/adr/0022-triage-agent-off-shadow-on.md": QUOTED,
    "docs/adr/0024-sia-picks-its-own-work-when-idle.md": QUOTED,
    "docs/adr/0026-keeper-agent.md": QUOTED,
    "tests/nested_sandbox.py": "exit code 71's words, which SIA's own part names",
    "tests/fixtures/order_screen_probes.json": "Chinese probes for the Order screen",
    "tests/test_screen_english.py": "Chinese twins of the English screen probes",
    "tests/test_english_contracts.py": "the old Chinese form of every contract, fed beside the English one",
}

# Lines with Chinese in them, per file: seeded from the tree ADR-0038 landed on.
# THE RULE: a cap only goes down. Lower it when a slice translates a file; never raise it to let a line in. A test
# cannot see the table's history, so the review of every change to this table is what holds the rule.
CHINESE_LINES = {
    "bin/test": 84,
    "docs/adr/0001-standalone-system-with-heterogeneous-agents.md": 1,
    "docs/adr/0003-self-directed-bootstrapping.md": 2,
    "docs/adr/0006-kernel-isolation-by-os-sandbox.md": 3,
    "docs/adr/0008-seed-orchestration-is-the-existing-project-workflow.md": 4,
    "docs/adr/0009-github-access-through-a-kernel-broker.md": 1,
    "docs/adr/0010-instances-may-hold-user-credentials-in-first-version.md": 3,
    "docs/adr/0011-serial-version-swap-parallel-work-inside-an-attempt.md": 1,
    "docs/adr/0012-orchestration-trusts-the-instances-kernel-holds-the-bottom-lines.md": 2,
    "docs/adr/0013-rules-sink-into-structure-and-checks-prose-last.md": 1,
    "docs/adr/0014-each-path-has-one-owner-version-store-is-the-truth.md": 1,
    "docs/adr/0015-own-commands-run-in-the-sandbox-with-query-data.md": 3,
    "docs/adr/0016-parallel-attempts-one-store-install-in-turn.md": 6,
    "docs/adr/0017-codex-second-agent-program.md": 5,
    "docs/adr/0018-each-attempt-is-a-pr-on-a-separate-live-branch.md": 6,
    "docs/adr/0020-plan-usage-not-dollars.md": 1,
    "docs/adr/0021-dispatch-gates-not-a-total-budget.md": 2,
    "docs/adr/0022-triage-agent-off-shadow-on.md": 8,
    "docs/adr/0023-kernel-line-old-kernel-gates-approver-is-a-slot.md": 58,
    "docs/adr/0024-sia-picks-its-own-work-when-idle.md": 17,
    "docs/adr/0026-keeper-agent.md": 5,
    "docs/build-your-own-line.md": 423,
    "docs/operator-guide.zh.md": 107,
    "docs/research/claude-code-measurements.md": 32,
    "docs/research/codex-measurements.md": 25,
    "docs/research/kernel-line-design.md": 250,
    "docs/research/lauren-tan-engineering-philosophy.md": 102,
    "docs/research/plan-usage-measurements.md": 24,
    "guard/__main__.py": 87,
    "guard/logic.py": 68,
    "kernel/agents.py": 212,
    "kernel/boundaries.py": 13,
    "kernel/calls.py": 20,
    "kernel/candidate_checks.py": 109,
    "kernel/claude_login.py": 22,
    "kernel/cli.py": 110,
    "kernel/config.py": 16,
    "kernel/core_review.py": 296,
    "kernel/decision.py": 48,
    "kernel/desks.py": 79,
    "kernel/dispatch.py": 10,
    "kernel/fake_agent.py": 67,
    "kernel/filelock.py": 8,
    "kernel/gates.py": 42,
    "kernel/github_channel.py": 77,
    "kernel/keeper.py": 549,
    "kernel/keeper_policy.md": 89,
    "kernel/kernel_approval.py": 97,
    "kernel/kernel_box.py": 74,
    "kernel/kernel_checks.py": 65,
    "kernel/kernel_flow.py": 216,
    "kernel/kernel_gate.py": 47,
    "kernel/kernel_line.py": 299,
    "kernel/kernel_pr.py": 22,
    "kernel/kernel_summary.py": 84,
    "kernel/kernels.py": 70,
    "kernel/landing.py": 4,
    "kernel/launcher.py": 190,
    "kernel/limits.py": 30,
    "kernel/line_packages.py": 21,
    "kernel/login_check.py": 26,
    "kernel/merge.py": 27,
    "kernel/onboard.py": 75,
    "kernel/ops.py": 7,
    "kernel/order_drafts.py": 302,
    "kernel/order_ops.py": 100,
    "kernel/order_queue.py": 36,
    "kernel/own_commands.py": 51,
    "kernel/ownership.py": 41,
    "kernel/parallel.py": 136,
    "kernel/picking.py": 397,
    "kernel/plan_usage.py": 62,
    "kernel/project_flow.py": 110,
    "kernel/project_queues.py": 28,
    "kernel/project_tree.py": 73,
    "kernel/projects.py": 101,
    "kernel/publish.py": 108,
    "kernel/query.py": 56,
    "kernel/records.py": 70,
    "kernel/resuming.py": 39,
    "kernel/review_copy.py": 58,
    "kernel/roundtrip_check.py": 37,
    "kernel/runs.py": 22,
    "kernel/sandbox_run.py": 17,
    "kernel/seats.py": 44,
    "kernel/self_check.py": 15,
    "kernel/service.py": 37,
    "kernel/sia_switch.py": 26,
    "kernel/step.py": 46,
    "kernel/supervisor.py": 154,
    "kernel/supply.py": 3,
    "kernel/survivors.py": 22,
    "kernel/triage.py": 200,
    "kernel/version_flow.py": 161,
    "kernel/versions.py": 38,
    "kernel/workflow_host.py": 136,
    "kernel/zone_copy.py": 15,
    "tests/__init__.py": 1,
    "tests/added/README.md": 20,
    "tests/added/test_agent_sandbox_messages.py": 23,
    "tests/added/test_alert_guard_races.py": 5,
    "tests/added/test_config_unread_seen.py": 8,
    "tests/added/test_models_config.py": 1,
    "tests/added/test_picking_clear_same_second.py": 1,
    "tests/added/test_program_env.py": 1,
    "tests/added/test_remote_executor.py": 1,
    "tests/added/test_streak_same_second.py": 1,
    "tests/added/test_switch_ask_again.py": 14,
    "tests/added/test_switch_before_config.py": 14,
    "tests/fixtures/one_pass_orchestrator/domain.py": 6,
    "tests/fixtures/one_pass_orchestrator/orchestrate.py": 10,
    "tests/fixtures/one_pass_orchestrator/tests/test_orchestrate.py": 3,
    "tests/fixtures/order_checker/order.py": 12,
    "tests/fixtures/order_screen_probes.json": 418,
    "tests/fixtures/replay_golden.json": 7,
    "tests/fixtures/replay_one_at_a_time.json": 3,
    "tests/fixtures/replay_while_serving.json": 2,
    "tests/linux_pretend.py": 4,
    "tests/nested_sandbox.py": 17,
    "tests/remote_pretend.py": 5,
    "tests/test_approval_notes.py": 36,
    "tests/test_approve_while_serving.py": 34,
    "tests/test_boundaries.py": 60,
    "tests/test_calls.py": 8,
    "tests/test_check_hand_back.py": 17,
    "tests/test_claude_login.py": 17,
    "tests/test_codex.py": 48,
    "tests/test_core_review.py": 80,
    "tests/test_cost_accounting.py": 30,
    "tests/test_desks.py": 11,
    "tests/test_doctor.py": 1,
    "tests/test_english_contracts.py": 25,
    "tests/test_filelock.py": 3,
    "tests/test_finding_programs.py": 1,
    "tests/test_gates.py": 41,
    "tests/test_gateway.py": 10,
    "tests/test_gateway_quota.py": 2,
    "tests/test_git_home.py": 5,
    "tests/test_guard.py": 108,
    "tests/test_half_character.py": 4,
    "tests/test_heartbeat.py": 6,
    "tests/test_isolation.py": 240,
    "tests/test_keeper.py": 523,
    "tests/test_kernel_approval.py": 38,
    "tests/test_kernel_checks_env.py": 9,
    "tests/test_kernel_flow.py": 182,
    "tests/test_kernel_flow_core.py": 47,
    "tests/test_kernel_line.py": 148,
    "tests/test_kernel_line_open.py": 42,
    "tests/test_kernel_review_tests.py": 22,
    "tests/test_kernel_scope_all.py": 33,
    "tests/test_kernel_skeleton.py": 107,
    "tests/test_kernel_summary.py": 68,
    "tests/test_kernel_switch.py": 55,
    "tests/test_kernel_withdraw.py": 7,
    "tests/test_landing_rules.py": 78,
    "tests/test_line_package.py": 26,
    "tests/test_linux_isolation.py": 15,
    "tests/test_linux_launcher.py": 5,
    "tests/test_linux_leftovers.py": 6,
    "tests/test_linux_skips.py": 10,
    "tests/test_live_claude.py": 57,
    "tests/test_local_queue.py": 15,
    "tests/test_old_git_merge.py": 9,
    "tests/test_onboard.py": 54,
    "tests/test_one_run_per_item.py": 9,
    "tests/test_opencode.py": 22,
    "tests/test_orchestration.py": 105,
    "tests/test_own_commands.py": 76,
    "tests/test_parallel.py": 64,
    "tests/test_pick_tests.py": 2,
    "tests/test_picking.py": 494,
    "tests/test_picking_bodies.py": 40,
    "tests/test_picking_done_by.py": 41,
    "tests/test_picking_labels.py": 42,
    "tests/test_plan_usage.py": 30,
    "tests/test_projects.py": 148,
    "tests/test_publish.py": 83,
    "tests/test_queues.py": 105,
    "tests/test_real_channels.py": 105,
    "tests/test_remote_check.py": 25,
    "tests/test_remote_check_required.py": 25,
    "tests/test_remote_executor_ends.py": 3,
    "tests/test_replay.py": 23,
    "tests/test_review_copy_ignored.py": 9,
    "tests/test_reviewed_is_installed.py": 21,
    "tests/test_roundtrip_check.py": 10,
    "tests/test_saved_login.py": 4,
    "tests/test_screen_english.py": 23,
    "tests/test_seats.py": 85,
    "tests/test_seed_project.py": 59,
    "tests/test_self_resume.py": 15,
    "tests/test_service.py": 3,
    "tests/test_sia_switch.py": 15,
    "tests/test_stage_links.py": 11,
    "tests/test_startable.py": 5,
    "tests/test_survivors.py": 19,
    "tests/test_triage.py": 101,
    "tests/test_triage_projects.py": 86,
    "tests/test_trusted_authors.py": 13,
    "tests/test_version_store.py": 88,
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
                                   "Chinese. Lower the cap, never raise it.")

    def test_allowances_name_real_files(self):
        real = set(scanned())
        self.assertEqual(sorted(set(CHINESE_LINES) - real), [], "\nGone: drop from CHINESE_LINES.")
        self.assertEqual(sorted(set(STAYS_CHINESE) - set(CHINESE_LINES)), [],
                         "\nEvery file in STAYS_CHINESE keeps a row in CHINESE_LINES.")


if __name__ == "__main__":
    unittest.main()
