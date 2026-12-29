"""`kernel_line.scope: all` (ADR-0023 "scope all"): the Kernel Line can change, and swap in by itself, almost any Kernel file,
along the open tier's path (gate -> freeze -> approval -> self-change check and existing checks -> swap in). Only "the way back" is left to the decision maker.

The first half starts no instance; the second half is a full rehearsal on a throwaway home. Rerun with one command:
python3 -m unittest tests.test_kernel_scope_all -v
"""

from __future__ import annotations

import itertools
import os
import shutil
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

from kernel import kernel_approval as ka, kernel_gate, kernel_line, kernel_summary, launcher
from tests.test_kernel_flow import Case as FlowCase
from tests.test_kernel_line_open import Real
from tests.test_parallel import REPO

HOST = "kernel/review_copy.py"
# A change like #597: the environment review_copy runs git in pins one more item
OLD_ENV = '_GIT_ENV = {"PATH": "/usr/bin:/bin", "LANG": "en_US.UTF-8",'
NEW_ENV = '_GIT_ENV = {"PATH": "/usr/bin:/bin", "LANG": "en_US.UTF-8", "GIT_TERMINAL_PROMPT": "0",'
HOST_TEXT = (REPO / HOST).read_text(encoding="utf-8")
assert HOST_TEXT.count(OLD_ENV) == 1
EDITED = HOST_TEXT.replace(OLD_ENV, NEW_ENV)
OLD_TEST = "tests/test_review_copy_ignored.py"
WAY_BACK = ("guard/logic.py", "guard/__main__.py", "kernel/kernels.py", "kernel/roundtrip_check.py", "kernel/limits.py",
            "kernel/claude_login.py", "kernel/login_check.py", "kernel/service.py", "kernel/console.py", "kernel/desktop.py", "bin/sia",
            "kernel/seed.json", "install.sh", ".gitattributes", "kernel/archived/commit")


def appended(rel: str, extra: str = "\n# one more line of notes\n") -> dict:
    return {rel: (REPO / rel).read_text(encoding="utf-8") + extra}


class GateWithScopeAll(Real):
    def gate(self, files: dict, **mode) -> str:
        cand = self.candidate()
        for rel, text in files.items():
            if text is None:
                (cand / rel).unlink()
            else:
                (cand / rel).parent.mkdir(parents=True, exist_ok=True)
                (cand / rel).write_text(text, encoding="utf-8")
        return "\n".join(kernel_line.gate(self.base, cand, **mode))

    def test_gate_and_credentials_class_files_and_existing_tests_pass_only_with_scope_all(self):
        for rel in (HOST, "kernel/workflow_host.py", "kernel/kernel_line.py", "kernel/kernel_flow.py",
                    "kernel/supervisor.py", "kernel/publish.py", "kernel/github_channel.py", "kernel/own_commands.py", OLD_TEST, "kernel/fake_agent.py"):
            with self.subTest(rel):
                self.assertEqual(self.gate(appended(rel), scope_all=True), "")
                self.assertNotEqual(self.gate(appended(rel)), "")

    def test_new_kernel_files_and_removed_tests_are_allowed(self):
        self.assertEqual(self.gate({"kernel/new_part.py": "X = 1\n", OLD_TEST: None}, scope_all=True), "")

    def test_a_new_command_with_its_line_in_the_guide_and_the_changelog_is_short_enough_to_read(self):
        """Orders #1165 and three before it: the guide, the changelog and the function with all the commands counted whole."""
        files = {rel: (REPO / rel).read_text(encoding="utf-8") for rel in ("kernel/cli.py", "docs/operator-guide.md", "CHANGELOG.md")}
        for rel, before, line in (("kernel/cli.py", "    sub = p.add_subparsers(", "    p.add_argument('--new')\n"),
                                  ("docs/operator-guide.md", "- `sia order drop ", "- `sia new`: new.\n"), ("CHANGELOG.md", "- ", "- New.\n")):
            head, found, tail = files[rel].partition("\n" + before)
            self.assertTrue(found, rel)
            files[rel] = f"{head}\n{line}{before}{tail}"
        self.assertEqual(self.gate(files, scope_all=True), "")

    def test_the_way_back_stays_with_the_decision_role_and_the_refusal_says_why_in_plain_words(self):
        for rel in WAY_BACK:
            with self.subTest(rel):
                why = self.gate(appended(rel), scope_all=True)
                self.assertIn("way back", why)
                self.assertIn("decision maker", why)
                self.assertNotIn("session", why)
        self.assertIn("way back", self.gate({"guard/new.py": "X = 1\n"}, scope_all=True))
        self.assertIn("way back", self.gate({"kernel/kernels.py": None}, scope_all=True))

    def test_no_scope_changes_adds_or_deletes_a_picture(self):
        for mode in ({}, {"core": True}, {"scope_all": True}):
            for rel, text in (("docs/assets/today-light.webp", None), ("docs/assets/today-light.webp", "words\n"),
                              ("docs/assets/new.svg", "<svg/>\n")):
                with self.subTest(rel, text=text, **mode):
                    self.assertIn(rel, self.gate({rel: text}, **mode))

    def test_no_scope_makes_git_attributes_in_any_folder(self):
        """git reads each of them, and the deeper one wins: guard/ could go missing from what people install."""
        for mode in ({}, {"core": True}, {"scope_all": True}):
            for rel in ("kernel/.gitattributes", "kernel/vendor/pstack/.gitattributes", "docs/.gitattributes", "sia/.gitattributes"):
                with self.subTest(rel, **mode):
                    self.assertIn(rel, self.gate({rel: "* export-ignore\n"}, **mode))
                    self.assertIn("way back", kernel_line.verdict(rel, False, kernel_line.RULES, scope_all=True))

    def test_what_else_still_refuses(self):
        self.assertIn("SIA's own part", self.gate({"sia/extra.py": "X = 1\n", **appended(HOST)}, scope_all=True))
        self.assertIn("invisible", self.gate(appended(HOST, "\n# hides‮something\n"), scope_all=True))
        big = "".join(f"\n\ndef added_{i}():\n    return {i}\n" for i in range(600))
        self.assertIn("Split", self.gate(appended(HOST, big), scope_all=True))

    def test_the_classes_a_candidate_touches_are_computed_from_the_two_trees(self):
        cand = self.candidate()
        for rel in (HOST, "kernel/publish.py", OLD_TEST, "kernel/query.py"):
            with open(cand / rel, "a", encoding="utf-8") as f:
                f.write("\n# a small change\n")
        rules = kernel_line.load_rules(self.base)
        self.assertEqual(kernel_line.beyond_open(self.base, cand, rules),
                         [("kernel/publish.py", "credentials"), (HOST, "gate"), (OLD_TEST, "tests")])

    def test_the_summary_flags_the_classes_and_the_changed_tests_before_the_diff(self):
        cand = self.candidate()
        (cand / HOST).write_text(EDITED, encoding="utf-8")
        (cand / OLD_TEST).unlink()
        text = kernel_summary.write(self.base, cand, run="a-0001", evidence={"gate": True, "guard": True}, scope_all=True)
        self.assertIn("# Scope all: existing tests, gate", text)
        self.assertIn(f"`{HOST}` (gate)", text)
        self.assertIn("**Existing tests changed**", text)
        self.assertIn(f"deleted `{OLD_TEST}`", text)
        self.assertIn("_GIT_ENV", text.split("changed definitions")[1].split("\n")[0])
        self.assertLess(text.index("# Scope all"), text.index("The whole diff"))
        plain = kernel_summary.write(self.base, cand, run="a-0001", evidence={"gate": True, "guard": True})
        self.assertNotIn("# Scope all", plain)


class Settings(unittest.TestCase):
    def test_scope_is_open_unless_the_config_says_all(self):
        self.assertEqual(kernel_gate.settings({"kernel_line": {"enabled": True}})[0].scope, "open")
        self.assertEqual(kernel_gate.settings({"kernel_line": {"enabled": True, "scope": "all"}})[0].scope, "all")
        st, why = kernel_gate.settings({"kernel_line": {"enabled": True, "scope": "everything"}})
        self.assertFalse(st.enabled)
        self.assertIn("scope", why)

    def test_the_checks_approver_cannot_go_with_scope_all(self):
        st, why = kernel_gate.settings({"kernel_line": {"enabled": True, "scope": "all", "approver": "checks"}})
        self.assertFalse(st.enabled)
        self.assertIn('approver "checks" cannot go with kernel_line.scope "all"', why)
        self.assertIn("the Kernel Line is off for now", why)
        with self.assertRaises(ValueError):
            kernel_gate.Settings(enabled=True, scope="all", approver="checks")


class NothingBeyondTheOpenTierInstallsWithoutAPerson(Real):
    """Over every scope, approver and core tier: a change beyond the open tier is never approved by the checks alone,
    with or without a passing core review. Only a person's approval lets it on. The open tier is what the checks tier
    is for (ADR-0023 point 5), so an open-tier change is not part of this rule."""

    @mock.patch.object(launcher, "SYSTEM", "darwin")  # elsewhere the Kernel Line is off, whatever its settings
    def test_every_scope_approver_and_core_tier(self):
        tmp = Path(os.path.realpath(tempfile.mkdtemp(prefix="sia-kmatrix-")))
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        changes = {"a core file": appended("kernel/own_commands.py"), "an existing test": {OLD_TEST: None},
                   "a gate file": appended(HOST), "the Kernel Line's own checks": appended("kernel/kernel_line.py")}
        trees = {}
        for what, files in changes.items():
            trees[what] = cand = tmp / what.replace(" ", "-")
            shutil.copytree(self.base, cand, symlinks=True)
            for rel, text in files.items():
                (cand / rel).unlink() if text is None else (cand / rel).write_text(text, encoding="utf-8")
        all_passed = dict.fromkeys(ka.REQUIRED_EVIDENCE, True)
        reached = set()
        for n, (scope, approver, core_tier, what) in enumerate(itertools.product(
                ("open", "all"), ka.MODES, ("off", "on"), changes)):
            with self.subTest(scope=scope, approver=approver, core_tier=core_tier, change=what):
                raw = {"kernel_line": {"enabled": True, "scope": scope, "approver": approver, "core_tier": core_tier}}
                st, why = kernel_gate.settings(raw)
                if not st.enabled:
                    self.assertEqual((scope, approver), ("all", "checks"), why)
                    continue
                k = types.SimpleNamespace(config=types.SimpleNamespace(raw=lambda raw=raw: raw), kernel_dir=tmp / f"k{n}")
                cand = trees[what]
                if kernel_gate.gate(k, self.base, cand):
                    continue  # refused before anyone is asked
                reached.add((scope, what))
                d, fp, run = ka.state_dir(k.kernel_dir), ka.fingerprint(cand), f"a-{n:04d}"
                core = bool(kernel_gate.core_files(k, self.base, cand))  # as kernel_flow._settle works it out
                self.assertFalse(ka.decide(d, run, fp, st.approver, all_passed, core=core, bound="b").approved)
                ka.note_core_review(d, fingerprint=fp, outcome="pass", bound="b")
                self.assertFalse(ka.decide(d, run, fp, st.approver, all_passed, core=core, bound="b").approved)
                ka.submit(d, run=run, fingerprint=fp, summary="s", evidence=all_passed, tier="core" if core else "open", bound="b")
                ka.give_verdict(d, run=run, fingerprint=fp[:12], verdict="approve")
                self.assertTrue(ka.decide(d, run, fp, st.approver, all_passed, core=core, bound="b").approved)
        # the rule was put to the test where the gate lets such changes through, not only where it refuses them
        self.assertEqual(reached, {("open", "a core file"), *(("all", what) for what in changes)})


# ====================================================================== the full rehearsal

class Case(FlowCase):
    def begin(self, files: dict | None = None, **line) -> int:
        return self.start(files or {HOST: EDITED}, line={"scope": "all", **line})

    def approve_and_finish(self) -> dict:
        self.serve()
        a = self.run_()
        self.assertEqual((a["status"], a["phase"]), ("waiting", "kernel_waiting"), a["reason"])
        fp = a["kernel_line"]["fingerprint"]
        self.assertEqual(self.home.sia("approve-kernel", "a-0001", fp[:12], "read it all").returncode, 0)
        self.home.sia("resume", "1", timeout=800)
        return self.run_()


class InstalledByItself(Case):
    def test_scope_open_is_the_default_and_refuses_as_before(self):
        self.start({HOST: EDITED})
        self.serve()
        self.assertEqual(self.run_()["status"], "failed")

    def test_a_gate_class_change_is_approved_installed_and_the_new_kernel_serves(self):
        self.begin()
        self.serve()
        text = self.home.sia("kernel-pending").stdout
        self.assertIn("# Scope all: gate", text)
        self.assertEqual(self.home.events("kernel_checks_started"), [])  # not one line of the candidate's code ran before approval
        self.assertEqual(self.current(), self.base)
        a = self.approve_and_finish()
        self.assertEqual((a["status"], a["phase"]), ("succeeded", "done"), a["reason"])
        now = self.current()
        self.assertNotEqual(now, self.base)
        self.assertIn("GIT_TERMINAL_PROMPT", (self.home.kernel / "kernels" / now / HOST).read_text())
        e, = self.home.events("kernel_all_scope_installed")
        self.assertEqual((e["classes"], e["files"], e["kernel"]), (["gate"], [HOST], now))
        self.assertEqual([c["role"] for c in a["calls"] if c["role"] == "core-review"], [])  # no extra review
        # The new Kernel goes on working
        r = self.home.sia("serve", "--until-idle", timeout=300)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertNotIn("Traceback", r.stdout + r.stderr)

    def test_a_changed_existing_test_goes_through_and_is_flagged(self):
        self.begin(appended(OLD_TEST, "\n# changed an existing test a little\n"))
        self.serve()
        self.assertIn("**Existing tests changed**", self.home.sia("kernel-pending").stdout)
        a = self.approve_and_finish()
        self.assertEqual(a["status"], "succeeded", a["reason"])
        self.assertEqual(self.home.events("kernel_all_scope_installed")[0]["classes"], ["tests"])


class OneProgramHome(Case):
    def test_a_change_to_the_kernel_lines_own_flow_waits_for_a_person_who_can_approve_it(self):
        # A home with one program (as the live one) has nobody for a core review. Under scope all a person reads every
        # change, the Kernel Line's own files too, so such a change reaches the approver and is not stopped.
        self.begin(appended("kernel/kernel_flow.py"))
        self.serve()
        a = self.run_()
        self.assertEqual((a["status"], a["phase"]), ("waiting", "kernel_waiting"), a["reason"])
        self.assertEqual([c["role"] for c in a["calls"] if c["role"] == "core-review"], [])
        self.assertIn("kernel/kernel_flow.py", self.home.sia("kernel-pending").stdout)
        fp = a["kernel_line"]["fingerprint"]
        r = self.home.sia("approve-kernel", a["id"], fp[:12], "read it all")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        d = self.home.kernel / "state" / "kernel_line"
        self.assertTrue(ka.decide(d, a["id"], fp, "coordinator", {}, core=False).approved)


class StillSafe(Case):
    def test_a_candidate_that_breaks_startup_is_caught_before_it_is_switched_in(self):
        self.begin({HOST: EDITED + "\n\nraise RuntimeError('breaks as soon as it is imported')\n"})
        a = self.approve_and_finish()
        self.assertEqual(a["status"], "failed", a["reason"])
        self.assertEqual(self.current(), self.base)
        self.assertEqual(self.home.events("kernel_all_scope_installed"), [])
        r = self.home.sia("serve", "--until-idle", timeout=300)  # the old Kernel carries on
        self.assertNotIn("Traceback", r.stdout + r.stderr)

    def test_a_guard_change_is_refused_with_the_new_wording(self):
        self.begin(appended("guard/logic.py"))
        self.serve()
        a = self.run_()
        self.assertEqual(a["status"], "failed", a["reason"])
        self.assertIn("way back", a["reason"])
        self.assertNotIn("session", a["reason"])
        self.assertEqual(self.waiting(), [])


if __name__ == "__main__":
    unittest.main()
