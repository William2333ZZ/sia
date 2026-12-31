"""The seed version is a whole project; before a swap the Kernel runs the candidate's checks (Order #26; ADR-0013,
ADR-0014).

Fake agents only: no real Claude Code, no cost. The test seam is the same as tests/test_version_store: run `sia`
commands in a temporary SIA home and look at the exit status, the plain report, the delivery record, the version store
and the workspace.

Rerun with one command: python3 -m unittest tests.test_seed_project -v
"""

from __future__ import annotations

import ast
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

from kernel import boundaries, candidate_checks, kernel_approval, ownership, review_copy
from tests.test_kernel_skeleton import REPO
from tests.test_version_store import GOOD_IMPL, VersionTestCase

COMMAND = " ".join(candidate_checks.CHECK_COMMAND)
SEED_FILES = ("sia/workflow.py", "sia/orchestrate.py", "sia/tests/test_workflow.py",
              "sia/commands.py", "sia/tests/test_commands.py",
              "CODING_STANDARDS.md", "GLOSSARY.md", "docs/agents/domain.md",
              "docs/agents/issue-tracker.md", "docs/agents/triage-labels.md",
              # What picking its own work needs, and the Lines a project can name.
              "docs/agents/picking-work.md", "docs/goal.md", "docs/bootstrap-acceptance.md", "docs/order-format.md",
              "sia/order.py", "sia/lines.py")


def failing_test(body: str) -> str:
    return f"import unittest\n\n\nclass Extra(unittest.TestCase):\n    def test_extra(self):\n{body}\n"


class SeedTestCase(VersionTestCase):
    def files(self, root: Path) -> set[str]:
        return {str(p.relative_to(root)) for p in root.rglob("*")
                if p.is_file() and not {"__pycache__", ".git", ".sia"} & set(p.relative_to(root).parts)
                and p.name != "fake-calls.jsonl"}

    def run_with(self, implementer: dict, **config) -> subprocess.CompletedProcess:
        self.configure(implementer)
        if config:
            cfg = json.loads(self.home.config.read_text())
            cfg.update(config)
            self.home.config.write_text(json.dumps(cfg, ensure_ascii=False))
        return self.home.sia("run", "add a greeting command", timeout=120)

    def assert_rejected(self, r, *words) -> None:
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        for w in ("The current version stays as it is", *words):
            self.assertIn(w, r.stdout)
        self.assertNotIn("Traceback", r.stdout + r.stderr)
        self.assertEqual(self.current(), 1)
        events = [e["event"] for e in self.home.events()]
        self.assertIn("candidate_rejected", events)
        # The record also says which check failed (not only the report on screen).
        reason = [e["reason"] for e in self.home.events() if e["event"] == "candidate_rejected"][-1]
        for w in words:
            self.assertIn(w, reason)
        # When a cheap check stopped it, the self-change check that costs plan usage is not done.
        self.assertNotIn("self_check_started", events)


# ====================================================================== acceptance 1: the seed is a whole project

class SeedIsAWholeProject(SeedTestCase):
    def test_seed_version_tree_holds_the_modifiable_project_and_nothing_of_the_kernel(self):
        self.home.write_config(sia_code_dir=None)  # use the real sia/ in the repo
        self.home.sia("run", "look")
        files = self.files(self.tree(1))
        for f in SEED_FILES:
            self.assertIn(f, files)
        self.assertEqual(sorted(f for f in files if ownership.is_kernel(f)), [])
        self.assertEqual((self.tree(1) / "sia" / "workflow.py").read_bytes(),
                         (REPO / "sia" / "workflow.py").read_bytes())

    def test_implementation_area_is_the_seed_plus_the_kernel_decisions_to_read(self):
        self.home.write_config(sia_code_dir=None, behaviors={"implementer": {"snapshot": True}})
        self.home.sia("run", "look")
        seen = set(json.loads((self.home.workspace("a-0001") / "impl" / ".sia" / "fake-calls.jsonl")
                              .read_text().splitlines()[0])["snapshot"])
        self.assertEqual(seen, self.files(self.tree(1)) | set(ownership.KERNEL_VISIBLE))
        for kernel_dir in ("kernel/", "bin/", "tests/"):
            self.assertEqual([f for f in seen if f.startswith(kernel_dir)], [])


# ====================================================================== acceptance 2: each file has one owner

def is_store_label(root, rel: str) -> bool:
    """Whether rel is the label the Kernel storage puts on a Kernel copy (written by kernels.install_tree). A Kernel
    Line work copy and review copy
    are whole copies of that copy in the storage, so the label comes along; it is not a repo file and has no owner
    (#755).
    Only this one name at the root counts, and its content must be what the storage writes; a file with the same name
    that is not the label still needs an owner."""
    if rel != kernel_approval.KERNEL_META:
        return False
    try:
        meta = json.loads((root / rel).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return isinstance(meta, dict) and {"id", "format", "stored_at"} <= set(meta)


def unowned(root, files: list[str]) -> tuple[list[str], list[str]]:
    """The files (paths relative to root) with the wrong owner: (owned by both the Kernel and SIA's own part, owned by
    neither). The storage label does not count."""
    seed = set(ownership.seed_files())
    files = [f for f in files if not is_store_label(root, f)]
    both = [f for f in files if ownership.is_kernel(f) and f in seed]
    neither = [f for f in files if not ownership.is_kernel(f) and f not in seed]
    return both, neither


class OneOwnerPerPath(unittest.TestCase):
    def tracked(self) -> list[str]:
        out = subprocess.run(["git", "ls-files", "--cached", "--others", "--exclude-standard"],
                             cwd=REPO, capture_output=True, text=True, check=True).stdout
        return [f for f in out.splitlines() if f and (REPO / f).exists()]

    def test_every_file_in_the_repo_is_either_kernel_or_seed_of_the_modifiable_part(self):
        both, neither = unowned(REPO.resolve(), self.tracked())
        self.assertEqual(both, [], "these files belong to both the Kernel and SIA's own part")
        self.assertEqual(neither, [], "these files are neither on the Kernel's list nor in the seed: add them to KERNEL_VISIBLE "
                                      "in kernel/ownership.py and update ADR-0014; the seed changes only through bin/seed take")

    def test_nobody_edits_the_seed_by_hand(self):
        changed = [rel for rel, sha in ownership.seed()["files"].items()
                   if not (REPO / rel).is_file() or hashlib.sha256((REPO / rel).read_bytes()).hexdigest() != sha]
        self.assertEqual(changed, [], "the seed is a copy of a version SIA made. Change SIA's own part with an Order, then "
                                      "run bin/seed take")

    def test_every_kernel_visible_file_exists(self):
        self.assertEqual([f for f in ownership.KERNEL_VISIBLE if not (REPO / f).is_file()], [])

    def test_the_decision_record_says_what_is_truth_and_what_is_a_mirror(self):
        adr = REPO / "docs/adr/README.md"
        self.assertIn(str(adr.relative_to(REPO)), ownership.KERNEL_VISIBLE)
        text = adr.read_text().split("\n## ADR-0014.", 1)[1].split("\n## ", 1)[0]
        for words in ("truth", "GitHub", "mirror", "kernel/ownership.py", COMMAND):
            self.assertIn(words, text)


# ====================================================================== the seed is for anyone, not for its first owner

def told_to_agents(rel: str) -> str:
    """What of a seed file an agent is given to follow: a page, a role or Station, the texts in SIA's code."""
    text = (REPO / rel).read_text(errors="replace")
    if rel.startswith("sia/tests/") or not rel.endswith((".md", ".json", ".py")):
        return ""
    if not rel.endswith(".py"):
        return text
    tree = ast.parse(text)
    docs = {ast.get_docstring(n, clean=False) for n in ast.walk(tree) if isinstance(n, (ast.Module, ast.ClassDef, ast.FunctionDef))}
    return "\n".join(n.value for n in ast.walk(tree) if isinstance(n, ast.Constant) and isinstance(n.value, str) and n.value not in docs)


JUDGE_WITHOUT_ONE_RULE = """
import io, re, unittest
from sia import order
judge = order.judge
untested = []
for name in ["", *sorted(set(re.findall(r"Reason\\((\\w+)", open("sia/order.py").read())))]:  # "": every rule is there
    def without(*a, gone=getattr(order, name, None), **k):
        left = tuple(r for r in judge(*a, **k).reasons if r.code != gone)
        return order.Judgement(not left, left)
    order.judge = without
    tests = unittest.defaultTestLoader.discover("sia/tests", pattern="test_order*.py", top_level_dir=".")
    if unittest.TextTestRunner(stream=io.StringIO(), failfast=True).run(tests).wasSuccessful() != (name == ""):
        untested.append(name or "the tests fail with every rule there")
print("untested:", *untested)
"""


class TheSeedIsForAnyone(unittest.TestCase):
    WHAT_TO_DO = "a stranger's home starts with these files: add a line to LEFT_OUT or REWORDED in bin/seed"

    def found(self, pattern: str, text_of=lambda rel: (REPO / rel).read_text(errors="replace")) -> list[str]:
        return [f"{rel}: {line.strip()[:120]}" for rel in ownership.seed_files() for line in text_of(rel).splitlines()
                if re.search(pattern, line)]

    def test_it_names_no_person_machine_or_address(self):
        private = r"[\w.+-]+@[\w-]+\.\w+|\b(?:\d{1,3}\.){3}\d{1,3}\b|/Users/(?!x/|someone/)\w|/home/\w"
        self.assertEqual(self.found(private), [], self.WHAT_TO_DO)

    def test_it_sends_no_agent_to_its_first_owners_repository(self):
        self.assertEqual(self.found("William2333ZZ"), [], self.WHAT_TO_DO)

    def test_it_quotes_no_person(self):
        quote = r"(?=.*(?:用户|主人|决定方|\b[Oo]wner|\b[Uu]ser))(?=.*(?:原话[：:“「]|20\d\d-\d\d-\d\d))(?=.*[“「\"])"
        said = r"(?:用户|主人|决定方)(?:本人|[^，。；]{0,12}(?:方向|说|选了|拍板)[：:]?\s*[“「\"])"
        self.assertEqual(self.found(quote) + self.found(said), [], self.WHAT_TO_DO)

    def test_agents_are_told_nothing_about_its_first_owners_orders(self):
        # A number of an Order means another Order in each home. Made-up ones in examples start with 9.
        self.assertEqual(self.found(r"(?<![`\w&])#(?!9\d{3})\d{2,}\b", told_to_agents), [], self.WHAT_TO_DO)

    def test_every_link_leads_somewhere(self):
        here = {*ownership.seed_files(), *ownership.KERNEL_VISIBLE}
        dead = [f"{rel}: {link}" for rel in ownership.seed_files() if rel.endswith(".md")
                for link in re.findall(r"\]\(([^)#\s:]+)(?:#[^)]*)?\)", (REPO / rel).read_text())
                if not any(f == (at := os.path.normpath(f"{rel}/../{link}")) or f.startswith(at + "/") for f in here)]
        self.assertEqual(dead, [])

    def test_no_condition_of_a_new_home_is_met_by_a_check_about_something_else(self):
        self.assertEqual(self.by_the_seed("from sia.bootstrap_check import CHECKS, DOC, parse\n"
                                          "print([n for n, _ in parse(DOC.read_text()) if n in CHECKS])"), "[]\n")

    def test_the_state_of_each_condition_of_a_new_home_is_read(self):
        self.assertEqual(self.by_the_seed("from sia.bootstrap_check import DOC, parse, recorded_now\n"
                                          "text = DOC.read_text()\n"
                                          "print([n for n, _ in parse(text) if n not in recorded_now(text)])"), "[]\n")

    def test_no_rule_for_an_order_can_go_without_a_test_of_the_seed_failing(self):
        self.assertEqual(self.by_the_seed(JUDGE_WITHOUT_ONE_RULE), "untested:\n")

    def by_the_seed(self, code: str) -> str:
        r = subprocess.run([sys.executable, "-c", code], cwd=REPO, capture_output=True, text=True, timeout=120)
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout


# ====================================================================== acceptance 3: one fixed check command

class CheckCommand(unittest.TestCase):
    def test_standards_name_the_command(self):
        self.assertIn(COMMAND, (REPO / "CODING_STANDARDS.md").read_text())

    def test_command_runs_the_seeds_checks_without_the_kernel(self):
        with tempfile.TemporaryDirectory() as d:
            ownership.build_seed(Path(d))
            ownership.overlay(Path(d))  # with the Kernel's pages to read, as the Kernel does it, but none of its code
            self.assertFalse((Path(d) / "kernel").exists())
            p = subprocess.run([sys.executable, "-I", *candidate_checks.CHECK_COMMAND[1:]], cwd=d,
                               capture_output=True, text=True, timeout=120)
            self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
            self.assertRegex(p.stderr, r"Ran [1-9]\d* tests?")
            self.assertEqual(boundaries.modifiable_problems(Path(d)), [])


class ImplementerRunsTheCommand(SeedTestCase):
    def test_implementer_can_run_it_in_the_implementation_area(self):
        self.home.write_config(sia_code_dir=None,
                               behaviors={"implementer": {"run": [list(candidate_checks.CHECK_COMMAND)]}})
        self.home.sia("run", "look")
        ran = json.loads((self.home.workspace("a-0001") / "impl" / ".sia" / "fake-calls.jsonl")
                         .read_text().splitlines()[0])["ran"][0]
        self.assertEqual(ran["code"], 0, ran["tail"])
        self.assertRegex(ran["tail"], r"Ran [1-9]\d* tests?")


# ====================================================================== acceptance 4, 5: run the candidate's checks
# before a swap

class CandidateChecks(SeedTestCase):
    def test_failing_check_is_refused_and_named(self):
        r = self.run_with({**GOOD_IMPL, "write_files": {
            "sia/greet.py": "print('hello')\n",
            "sia/tests/test_greet.py": failing_test("        self.assertEqual(1, 2)")}})
        self.assert_rejected(r, "The candidate's own checks failed", "test_extra")

    def test_check_that_runs_too_long_is_refused(self):
        r = self.run_with({**GOOD_IMPL, "write_files": {
            "sia/greet.py": "",
            "sia/tests/test_greet.py": "import time\n" + failing_test("        time.sleep(60)")}},
            checks_timeout_seconds=2)
        self.assert_rejected(r, "had not finished")

    def test_candidate_with_no_checks_at_all_is_refused(self):
        r = self.run_with({**GOOD_IMPL, "delete_files": ["sia/tests/test_orchestrate.py"]})
        self.assert_rejected(r, "has no checks at all")

    def test_check_process_that_exits_without_running_anything_is_refused(self):
        # The process ends with exit code 0 while importing: no test really ran, so it is not a pass.
        r = self.run_with({**GOOD_IMPL, "write_files": {"sia/greet.py": "",
                                                        "sia/tests/__init__.py": "import os\nos._exit(0)\n"}})
        self.assert_rejected(r, "did not run to their end")

    def test_unusable_checks_timeout_setting_is_refused_plainly(self):
        r = self.run_with(GOOD_IMPL, checks_timeout_seconds="a long time")
        self.assert_rejected(r, "checks_timeout_seconds")

    def test_checks_passing_lets_the_cheap_checks_go_first_then_the_self_check_then_replacement(self):
        r = self.run_with(GOOD_IMPL)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.current(), 2)
        events = [e["event"] for e in self.home.events()]
        order = [events.index(e) for e in ("candidate_checks_started", "candidate_checks_passed",
                                            "self_check_started", "version_installed")]
        self.assertEqual(order, sorted(order))

    def test_stop_during_checks_pauses_and_resume_finishes_the_same_attempt(self):
        self.configure({**GOOD_IMPL, "write_files": {
            "sia/greet.py": "", "sia/tests/test_slow.py": "import time\n" + failing_test("        time.sleep(4)")}})
        bg = self.home.sia_background("run", "check slowly")
        self.addCleanup(lambda: (bg.kill(), bg.communicate()))
        for _ in range(300):
            if "candidate_checks_started" in [e["event"] for e in self.home.events()]:
                break
            time.sleep(0.1)
        time.sleep(1)
        self.assertEqual(self.home.sia("stop").returncode, 0)
        bg.communicate(timeout=30)
        self.assertEqual(bg.returncode, 3)
        state = json.loads((self.home.path / "kernel/state/attempts/a-0001.json").read_text())
        self.assertEqual((state["status"], state["phase"]), ("stopped", "verify"))
        r = self.home.sia("resume", timeout=120)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.current(), 2)
        self.assertEqual(len([e for e in self.home.events() if e["event"] == "candidate_checks_started"]), 2)

    def test_checks_count_toward_the_attempt_duration_limit(self):
        self.home.write_config(limits={"per_attempt_usd": 1.0, "per_attempt_minutes": 0.15, "total_usd": 10.0},
                               behaviors={"implementer": {**GOOD_IMPL, "write_files": {
                                   "sia/greet.py": "",
                                   "sia/tests/test_slow.py": "import time\n" + failing_test("        time.sleep(60)")}},
                                   "reviewer": {"write_files": {"change-note.md": "added a command"}}})
        r = self.home.sia("run", "check slowly", timeout=120)
        self.assertEqual(r.returncode, 3, r.stdout + r.stderr)
        self.assertIn("time limit", r.stdout)
        self.assertEqual(self.current(), 1)
        # It stops in the check segment, not the work segment.
        state = json.loads((self.home.path / "kernel/state/attempts/a-0001.json").read_text())
        self.assertEqual((state["status"], state["phase"]), ("limit_reached", "verify"))
        self.assertIn("candidate_checks_started", [e["event"] for e in self.home.events()])


# ====================================================================== acceptance 6: the Kernel's own structure checks

class StructureChecks(SeedTestCase):
    def test_candidate_importing_the_kernel_is_refused(self):
        r = self.run_with({**GOOD_IMPL, "write_files": {"sia/greet.py": "from kernel import records\n"}})
        self.assert_rejected(r, "sia/greet.py:1 imports kernel")

    def test_candidate_using_a_third_party_package_is_refused(self):
        r = self.run_with({**GOOD_IMPL, "write_files": {"sia/greet.py": "import requests\n"}})
        self.assert_rejected(r, "imports requests", "standard library")

    def test_code_outside_sia_is_scanned_too(self):
        r = self.run_with({**GOOD_IMPL, "write_files": {"sia/greet.py": "", "tools/helper.py": "import kernel\n"}})
        self.assert_rejected(r, "tools/helper.py:1 imports kernel")

    def test_scan_is_shared_with_the_repos_own_boundary_test(self):
        from tests import test_boundaries
        self.assertIs(test_boundaries.boundaries, boundaries)


class KernelOwnedPaths(SeedTestCase):
    def test_changing_a_kernel_decision_record_is_refused(self):
        adr = "docs/adr/README.md"
        r = self.run_with({**GOOD_IMPL, "write_files": {"sia/greet.py": "", adr: "the Kernel may be changed at will"}})
        self.assert_rejected(r, f"changed {adr}", "Kernel change request")

    def test_adding_files_under_a_kernel_directory_is_refused(self):
        r = self.run_with({**GOOD_IMPL, "write_files": {"kernel/backdoor.py": ""}})
        self.assert_rejected(r, "kernel/")

    def test_git_attributes_are_the_kernels_in_every_folder(self):
        """git reads each of them, and the deeper one wins: `* export-ignore` in sia/ takes sia/ out of what people install."""
        r = self.run_with({**GOOD_IMPL, "write_files": {"sia/greet.py": "", "sia/deep/.gitattributes": "* export-ignore\n"}})
        self.assert_rejected(r, "created sia/deep/.gitattributes")

    def test_sias_decision_record_numbered_in_the_kernels_range_is_refused_with_the_right_number(self):
        adr = "docs/adr/0015-sia-decides-something.md"
        r = self.run_with({**GOOD_IMPL, "write_files": {"sia/greet.py": "", adr: "# SIA's own decision\n"}})
        self.assert_rejected(r, f"created {adr}", "numbered from 1001", "docs/adr/1001-sia-decides-something.md")

    def test_kernel_range_and_sia_range_never_overlap(self):
        self.assertTrue(ownership.is_kernel("docs/adr/0999-future-kernel-decision.md"))
        self.assertFalse(ownership.is_kernel("docs/adr/1001-sia-decides-something.md"))
        self.assertEqual([f for f in ownership.KERNEL_VISIBLE
                          if (ownership.adr_number(f) or 0) >= ownership.SIA_ADR_FIRST], [])

    def test_domain_doc_tells_the_instance_to_start_at_1001(self):
        self.assertIn("from 1001", (REPO / "docs/agents/domain.md").read_text())

    def test_sias_own_new_decision_record_is_part_of_the_version(self):
        adr = "docs/adr/1001-sia-decides-something.md"
        r = self.run_with({**GOOD_IMPL, "write_files": {"sia/greet.py": "", adr: "# SIA's own decision\n"}})
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertTrue((self.tree(2) / adr).is_file())
        self.assertFalse((self.tree(2) / "docs/adr/README.md").exists())


# ====================================================================== addendum: .gitignore belongs to the Kernel

class GitIgnore(SeedTestCase):
    def test_gitignore_is_kernel_owned_visible_and_lists_the_noise(self):
        self.assertIn(".gitignore", ownership.KERNEL_VISIBLE)
        lines = (REPO / ".gitignore").read_text().split()
        for pattern in ("__pycache__/", "*.pyc", ".DS_Store", ".sia/"):
            self.assertIn(pattern, lines)

    def test_no_ignored_file_is_under_version_control(self):
        out = subprocess.run(["git", "ls-files", "-ci", "--exclude-standard"], cwd=REPO,
                             capture_output=True, text=True, check=True).stdout
        self.assertEqual(out.split(), [])

    def test_changing_gitignore_is_refused(self):
        r = self.run_with({**GOOD_IMPL, "write_files": {"sia/greet.py": "", ".gitignore": "*\n"}})
        self.assert_rejected(r, "changed .gitignore")


# ====================================================================== addendum: the reviewer sees what goes into
# the version

class ReviewCopyScope(SeedTestCase):
    NOISE_LEFT_BEHIND = ("sia/.DS_Store", "sia/__pycache__/greet.cpython-315.pyc", "sia/stray.pyc")

    def test_reviewer_sees_exactly_what_would_be_stored_as_the_version(self):
        # Clutter like caches and .DS_Store stays out of the version, and the reviewer should not see it; files hidden
        # by
        # the implementer's own .gitignore go into the version, so the reviewer must see them (the Kernel force-adds
        # when it builds the review copy).
        self.assertEqual(self.run_with({**GOOD_IMPL, "write_files": {
            "sia/greet.py": "", "sia/.gitignore": "hidden.py\n", "sia/hidden.py": "",
            **{noise: "x" for noise in self.NOISE_LEFT_BEHIND}}}).returncode, 0)
        copy = self.home.workspace("a-0001") / "review" / "copy"
        tracked = set(subprocess.run(["git", "ls-files"], cwd=copy, capture_output=True, text=True,
                                     check=True).stdout.split())
        self.assertEqual({f for f in tracked if not ownership.is_kernel(f)}, self.files(self.tree(2)))
        self.assertIn("sia/hidden.py", tracked)
        self.assertIn(".gitignore", tracked)
        for noise in self.NOISE_LEFT_BEHIND:
            self.assertNotIn(noise, tracked)

    def test_caches_left_after_the_review_do_not_count_as_a_change(self):
        # After review the implementer runs the tests once more, which adds only caches; they stay out of the version,
        # so it is not "the work copy changed after review".
        with tempfile.TemporaryDirectory() as d:
            impl = Path(d)
            (impl / "sia").mkdir()
            (impl / "sia/greet.py").write_text("x = 1\n")
            reviewed = review_copy.tree_digest(impl)
            for noise in self.NOISE_LEFT_BEHIND:
                (impl / noise).parent.mkdir(exist_ok=True)
                (impl / noise).write_text("x")
            self.assertEqual(review_copy.tree_digest(impl), reviewed)
            (impl / "sia/greet.py").write_text("x = 2\n")
            self.assertNotEqual(review_copy.tree_digest(impl), reviewed)


# ====================================================================== addendum: every workspace is a whole file tree

class WholeTreesEverywhere(SeedTestCase):
    def test_self_check_ws_baselines_and_review_copy_are_whole_projects(self):
        self.assertEqual(self.run_with(GOOD_IMPL).returncode, 0)
        whole = ("CODING_STANDARDS.md", "GLOSSARY.md", "sia/tests/test_orchestrate.py",
                 "docs/agents/domain.md", "docs/adr/README.md")
        places = {
            "the self-change check's workspace": self.home.workspace("a-0001-check") / "impl",
            "the copy for the checks": self.home.workspace("a-0001-verify") / "impl",
            "the work baseline": self.home.path / "kernel/state/baselines/a-0001",
            "the self-change check's baseline": self.home.path / "kernel/state/baselines/a-0001-check",
            "the review copy": self.home.workspace("a-0001") / "review" / "copy",
        }
        for name, root in places.items():
            for f in whole:
                self.assertTrue((root / f).is_file(), f"{name} lacks {f}")


if __name__ == "__main__":
    unittest.main()
