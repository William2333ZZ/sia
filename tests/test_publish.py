"""Publish every Run to GitHub (locked Order #28, ADR-0018).

With the fake GitHub (kernel/state/fake-github.json records PRs; the bare repository fake-github.git in the same
folder takes the pushes) and fake agents: no cost, no network. The real-GitHub test is in
tests/test_real_channels.py (it runs only when an environment variable is set).

Acceptance items:
- A successful Run leaves one PR on GitHub whose changes match the swapped-in version, whose body is the change
  note, and which the Kernel merges at the swap: PublishedAttempts
- A Run that fails its checks has its PR closed with the reason: PublishedAttempts
- Files on Kernel paths are never overwritten by publishing: KernelPathsStayTheKernels
- `sia rollback` leaves a record on GitHub: PublishedAttempts
- GitHub being unreachable does not hold up work or version swaps; it is sent once connected: GitHubDown
- Sending work back to the implementer updates the same PR: the send-back test in tests/test_parallel.py

Rerun with one command: python3 -m unittest tests.test_publish -v
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import unittest
import unittest.mock
from pathlib import Path

from kernel import ownership, publish, version_flow
from kernel.config import Config
from kernel.github_channel import GhGitHub
from kernel.limits import ConfigError
from kernel.supervisor import Kernel
from tests.test_kernel_skeleton import ONE_PASS_ORCHESTRATOR, REPO, Home
from tests.test_version_store import BRICKED_ORCHESTRATE, GOOD_IMPL, NOTE, REVIEWER

# The candidate's own checks still pass; only the self-change check catches it (tests/test_version_store).
BRICKED = {"write_files": {"sia/orchestrate.py": BRICKED_ORCHESTRATE}, "follow_self_check": True}


class PublishHome(Home):
    def configure(self, implementer: dict, **github) -> None:
        self.write_config(behaviors={"implementer": implementer, "reviewer": REVIEWER},
                          github={"kind": "fake", **github})

    @property
    def bare(self) -> Path:
        return self.path / "kernel" / "state" / "fake-github.git"

    def github(self) -> dict:
        f = self.path / "kernel" / "state" / "fake-github.json"
        return json.loads(f.read_text()) if f.exists() else {"prs": {}}

    def prs(self) -> list[dict]:
        return sorted(self.github()["prs"].values(), key=lambda p: p["number"])

    def git(self, *args: str) -> str:
        return subprocess.run(["git", "--git-dir", str(self.bare), *args], capture_output=True, text=True,
                              check=True).stdout

    def files(self, ref: str) -> dict[str, bytes]:
        names = self.git("ls-tree", "-r", "--name-only", ref).splitlines()
        return {n: subprocess.run(["git", "--git-dir", str(self.bare), "show", f"{ref}:{n}"],
                                  capture_output=True, check=True).stdout for n in names}

    def version_files(self, n: int) -> dict[str, bytes]:
        tree = self.path / "kernel" / "versions" / f"v-{n:04d}" / "tree"
        return {p.relative_to(tree).as_posix(): p.read_bytes() for p in tree.rglob("*")
                if p.is_file() and "__pycache__" not in p.parts}


class Case(unittest.TestCase):
    def setUp(self) -> None:
        self.home = PublishHome()
        self.addCleanup(self.home.cleanup)

    def assert_live_is_version(self, n: int, ref: str = "sia-live") -> None:
        """The tree on the branch = the Kernel files (from this Kernel's code) + version n's file tree, one to one."""
        files = self.home.files(ref)
        mutable = {p: b for p, b in files.items() if not ownership.is_kernel(p)}
        self.assertEqual(mutable, self.home.version_files(n))
        kernel = {p: b for p, b in files.items() if ownership.is_kernel(p)}
        self.assertEqual(kernel, {p: (REPO / p).read_bytes() for p in publish._kernel_files()})


class PublishedAttempts(Case):
    def test_installed_attempt_has_one_merged_pr_matching_the_new_version(self):
        self.home.configure(GOOD_IMPL)
        r = self.home.sia("run", "add a greeting command")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        [pr] = self.home.prs()
        self.assertEqual((pr["head"], pr["base"], pr["state"]), ("sia/a-0001", "sia-live", "merged"))
        # The body is the change note, naming the issue and which program worked at which station.
        self.assertTrue(pr["body"].startswith(NOTE.strip()))
        for words in ("Issue: none", "add a greeting command", "fake Claude made the change at the Implement station", "fake Claude reviewed it at the Review station",
                      "Run 1 (a-0001)", "SIA's own version store is the truth"):
            self.assertIn(words, pr["body"])
        self.assertTrue(pr["title"].startswith("Run 1: "))
        # The results of both checks are posted as comments.
        comments = "\n".join(pr["comments"])
        self.assertIn("The candidate's own checks: passed", comments)
        self.assertIn("Self-change check: passed", comments)
        # After the merge the main branch is version 2; the PR brings in only this Run's changes.
        self.assert_live_is_version(2)
        merge = self.home.git("rev-parse", "sia-live").strip()
        self.assertEqual(self.home.git("diff", "--name-only", f"{merge}^1", merge).split(), ["sia/greet.py"])
        self.assertIn("Version 2", self.home.git("log", "-1", "--format=%s", "sia-live"))
        ledger = json.loads((self.home.path / "kernel/state/publish/ledger.json").read_text())
        self.assertEqual(ledger["versions"]["2"], {"commit": merge, "pr": pr["number"]})
        self.assertEqual(json.loads((self.home.path / "kernel/state/publish/outbox.json").read_text()), [])

    def test_rejected_attempt_closes_its_pr_with_the_reason(self):
        self.home.configure(BRICKED)
        r = self.home.sia("run", "trim the code")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        [pr] = self.home.prs()
        self.assertEqual(pr["state"], "closed")
        self.assertIn("Not swapped in", pr["comments"][-1])
        self.assertIn("The self-change check failed", pr["comments"][-1])
        self.assertIn("The current version stays as it is: version 1", pr["comments"][-1])
        self.assert_live_is_version(1)

    def test_a_close_that_was_cut_off_is_asked_for_again(self):
        self.home.configure(GOOD_IMPL)
        k, a = Kernel(str(self.home.path)), {"id": "a-0001", "published": True}
        version_flow.store(k).bootstrap(lambda tree: (tree / "GLOSSARY.md").write_text("Words.\n"))
        with unittest.mock.patch.object(publish, "init_repo", side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
            publish.closed(k, a, "given up")
        for _ in range(2):
            publish.closed(k, a, "given up")
        self.assertEqual([e["op"] for e in self.home.events() if e["event"] == "published"], ["start", "close"])

    def test_attempt_refused_before_the_queue_opens_no_pr(self):
        # No change note: refused before entering the queue to swap in; no PR opened, GitHub not touched.
        self.home.write_config(behaviors={"implementer": {"write_files": {"sia/greet.py": "x\n"}}},
                               github={"kind": "fake"})
        r = self.home.sia("run", "no change note")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("No change note", r.stdout)
        self.assertFalse(self.home.bare.exists())

    def test_rollback_leaves_a_commit_and_a_note_on_the_rolled_back_pr(self):
        self.home.configure(GOOD_IMPL)
        self.assertEqual(self.home.sia("run", "add a greeting command").returncode, 0)
        r = self.home.sia("rollback", "1")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertTrue(self.home.git("log", "-1", "--format=%s", "sia-live").startswith(
            "Roll back to version 1 (version 2 was running)"))
        self.assert_live_is_version(1)
        [pr] = self.home.prs()
        self.assertIn("Version 2, which this PR swapped in, was rolled back", pr["comments"][-1])
        # After the rollback a new version is swapped in, and the main branch still follows the current version.
        self.assertEqual(self.home.sia("run", "add it once more").returncode, 0)
        self.assert_live_is_version(3)
        self.assertEqual([p["state"] for p in self.home.prs()], ["merged", "merged"])

    def test_branch_names_come_from_the_config(self):
        self.home.configure(GOOD_IMPL, publish={"branch": "sia-live-test", "prefix": "sia-test/"})
        self.assertEqual(self.home.sia("run", "add a greeting command").returncode, 0)
        [pr] = self.home.prs()
        self.assertEqual((pr["head"], pr["base"]), ("sia-test/a-0001", "sia-live-test"))
        self.assert_live_is_version(2, "sia-live-test")

    def test_publishing_can_be_turned_off(self):
        self.home.configure(GOOD_IMPL, publish=False)
        self.assertEqual(self.home.sia("run", "add a greeting command").returncode, 0)
        self.assertFalse(self.home.bare.exists())
        self.assertFalse((self.home.path / "kernel/state/publish").exists())

    def test_versions_installed_before_publishing_started_still_reach_the_live_branch(self):
        # When the real home switches to this Kernel it already has several versions, and a Run may be in its checks
        # (queued before publishing started, so it has no PR).
        self.home.configure(GOOD_IMPL, publish=False)
        self.assertEqual(self.home.sia("run", "add a greeting command").returncode, 0)
        self.home.configure(GOOD_IMPL)
        k = Kernel(str(self.home.path))
        publish.installed(k, k.runs.get("a-0001"), 2)
        self.assertEqual(self.home.prs(), [])
        self.assert_live_is_version(2)
        self.assertIn("Start publishing: SIA's current version 2", self.home.git("log", "--format=%s", "sia-live"))
        # Later Runs get one PR each as usual, holding only their own changes.
        self.home.configure({"write_files": {"sia/bye.py": "print('bye')\n"}, "follow_self_check": True})
        self.assertEqual(self.home.sia("run", "add a goodbye command").returncode, 0)
        [pr] = self.home.prs()
        self.assertEqual(pr["state"], "merged")
        merge = self.home.git("rev-parse", "sia-live").strip()
        self.assertEqual(self.home.git("diff", "--name-only", f"{merge}^1", merge).split(), ["sia/bye.py"])
        self.assert_live_is_version(3)

    def test_rollback_before_publishing_started_still_leaves_a_record(self):
        self.home.configure(GOOD_IMPL, publish=False)
        self.assertEqual(self.home.sia("run", "add a greeting command").returncode, 0)
        self.home.configure(GOOD_IMPL)
        self.assertEqual(self.home.sia("rollback", "1").returncode, 0)
        log = self.home.git("log", "--format=%s", "sia-live").splitlines()
        self.assertTrue(log[0].startswith("Roll back to version 1 (version 2 was running)"), log)
        self.assertTrue(log[1].startswith("Start publishing: SIA's current version 2"), log)
        self.assert_live_is_version(1)

    def test_a_version_that_came_with_the_kernel_reaches_the_live_branch_once_there_is_one(self):
        code = self.home.path / "own-part"
        shutil.copytree(ONE_PASS_ORCHESTRATOR, code)

        def run(implementer: dict, came: str) -> None:
            (code / "came.py").write_text(came)
            self.home.write_config(sia_code_dir=str(code), github={"kind": "fake"},
                                   behaviors={"implementer": implementer, "reviewer": REVIEWER})
            self.home.sia("run", "one more thing")

        run({}, "# 0.3.0\n")
        run({}, "# 0.4.0\n")
        self.assertEqual(self.home.version_files(2)["sia/came.py"], b"# 0.4.0\n")
        self.assertFalse((self.home.path / "kernel/state/publish/ledger.json").exists(), "no Run changed it: nothing to mirror")
        run(BRICKED, "# 0.4.0\n")  # this one starts the branch, and its change is refused
        self.assert_live_is_version(2)
        run({}, "# 0.5.0\n")
        self.assert_live_is_version(3)
        self.assertEqual(self.home.git("log", "-1", "--format=%s", "sia-live").strip(), "Version 3: it came with another Kernel")

    def test_master_is_never_written(self):
        self.home.configure(GOOD_IMPL)
        self.assertEqual(self.home.sia("run", "add a greeting command").returncode, 0)
        self.assertEqual(self.home.git("branch", "--format=%(refname:short)").split(), ["sia-live", "sia/a-0001"])


class GitHubDown(Case):
    def test_work_and_install_go_on_and_everything_is_published_later_in_order(self):
        self.home.configure(GOOD_IMPL)
        store = self.home.path / "kernel" / "state" / "fake-github.json"
        store.parent.mkdir(parents=True)
        store.write_text(json.dumps({"next": 1, "issues": {}, "prs": {}, "fail": {"*": -1}}))
        r = self.home.sia("run", "add a greeting command")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("Swapped in version 2", r.stdout)
        self.assertEqual(self.home.prs(), [])
        status = self.home.sia("status", "--all").stdout
        self.assertIn("not yet published to GitHub", status)
        self.assertIn("sia publish", status)
        # While GitHub is still down, `sia publish` says so, exit status 3.
        self.assertEqual(self.home.sia("publish").returncode, 3)
        # Once connected it is sent: the PR is opened, the check results posted, and it is merged; the main branch is
        # version 2.
        data = self.home.github()
        data["fail"] = {}
        store.write_text(json.dumps(data))
        r = self.home.sia("publish")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("Everything to publish to GitHub has been sent", r.stdout)
        [pr] = self.home.prs()
        self.assertEqual(pr["state"], "merged")
        self.assertIn("Self-change check: passed", "\n".join(pr["comments"]))
        self.assert_live_is_version(2)
        self.assertNotIn("not yet published to GitHub", self.home.sia("status", "--all").stdout)

    def test_a_failure_halfway_resumes_without_opening_a_second_pr(self):
        self.home.configure(GOOD_IMPL)
        store = self.home.path / "kernel" / "state" / "fake-github.json"
        store.parent.mkdir(parents=True)
        store.write_text(json.dumps({"next": 1, "issues": {}, "prs": {}, "fail": {"merge_pr": -1}}))
        self.assertEqual(self.home.sia("run", "add a greeting command").returncode, 0)
        [pr] = self.home.prs()
        self.assertEqual(pr["state"], "open")
        data = self.home.github()
        data["fail"] = {}
        store.write_text(json.dumps(data))
        self.assertEqual(self.home.sia("publish").returncode, 0)
        [pr] = self.home.prs()
        self.assertEqual(pr["state"], "merged")
        self.assert_live_is_version(2)


class KernelPathsStayTheKernels(unittest.TestCase):
    def test_kernel_paths_in_a_version_tree_are_never_published(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo, tree = Path(tmp) / "repo.git", Path(tmp) / "tree"
            publish.init_repo(repo)
            evil = {"kernel/supervisor.py": "broken", "docs/adr/README.md": "changed",
                    "tests/test_version_store.py": "all gone", ".gitignore": "*", "sia/new.py": "VALUE = 1\n"}
            for rel, text in evil.items():
                (tree / rel).parent.mkdir(parents=True, exist_ok=True)
                (tree / rel).write_text(text)
            version = publish._snapshot(repo, tree, sorted(evil))  # skips the filter on purpose: combining must still stop it
            kernel = publish._snapshot(repo, ownership.KERNEL_SOURCE, publish._kernel_files())
            full = publish._combine(repo, kernel, version)

            def show(rel: str) -> bytes:
                return subprocess.run(["git", "--git-dir", str(repo), "show", f"{full}:{rel}"],
                                      capture_output=True, check=True).stdout
            for rel in ("kernel/supervisor.py", "docs/adr/README.md",
                        "tests/test_version_store.py", ".gitignore"):
                self.assertEqual(show(rel), (REPO / rel).read_bytes(), rel)
            self.assertEqual(show("sia/new.py"), b"VALUE = 1\n")
            self.assertEqual(publish._version_files(tree), ["sia/new.py"])


class Settings(unittest.TestCase):
    def test_defaults_and_refusals(self):
        s = publish.settings({"github": {"kind": "gh", "repo": "a/b"}})
        self.assertEqual((s.branch, s.prefix), ("sia-live", "sia/"))
        self.assertIsNone(publish.settings({}))
        self.assertIsNone(publish.settings({"github": {"kind": "fake", "publish": False}}))
        for bad in ({"branch": "master"}, {"branch": "main"}, {"branch": "a..b"}, {"prefix": " x"},
                    {"branch": "sia/live"}, "yes"):
            with self.assertRaises(ConfigError, msg=bad):
                publish.settings({"github": {"kind": "fake", "publish": bad}})

    def test_the_instances_open_pr_request_only_supplies_title_and_description(self):
        from kernel import order_ops
        a = {"id": "a-0003", "number": 3, "request": "the request", "item": {"number": 12, "title": "an Order"},
             "base_version": 4, "change_note": "the change note"}
        ok, data, output = order_ops.op_open_pr(None, a, {"title": "Add a goodbye command", "body": "the implementer's note"})
        self.assertTrue(ok)
        self.assertIn("The Kernel opens the PR", output)
        self.assertEqual(publish._title(a), "Run 3: Add a goodbye command")

        class K:
            config = Config(Path("/nonexistent"))
        body = publish._body(K, a)
        self.assertTrue(body.startswith("the change note"))
        self.assertIn("Issue: #12", body)
        self.assertTrue(body.endswith("## Description from the Implement station\n\nthe implementer's note"))

    def test_the_programs_are_the_ones_that_the_run_used(self):
        said = publish.by_ai({"programs": {"implementer": "codex", "reviewer": "claude-code"}})
        self.assertIn("Codex made the change at the Implement station; Claude Code reviewed it at the Review station", said)
        self.assertIn("a program not recorded made the change", publish.by_ai({}))


@unittest.skipUnless(os.environ.get("SIA_LIVE_GITHUB") == "1",
                     "set SIA_LIVE_GITHUB=1 to open test branches and PRs in a real repository (fake agents, no cost)")
class PublishLive(unittest.TestCase):
    """The real GitHub: one swap in (PR merged), one not swapped in (PR closed) and one rollback, all published to test
    branches.
    The main branch and the Run branches carry a timestamp prefix (sia-test28-...); neither master nor the real
    sia-live is touched. The Kernel files are master's copy on GitHub (not this working tree), so what is pushed is
    only Kernel code master already has, plus the fake agents' changes. The branches and PRs stay after the test,
    for a person to look at on GitHub."""

    REPO = "William2333ZZ/sia"

    def test_publish_on_the_real_repo(self):
        stamp = time.strftime("%Y%m%d-%H%M%S")
        branch, prefix = f"sia-test28-live-{stamp}", f"sia-test28-{stamp}/"
        home = PublishHome()
        self.addCleanup(home.cleanup)
        master = home.path / "master-export"
        master.mkdir()
        archive = subprocess.run(["git", "-C", str(REPO), "archive", "origin/master"], capture_output=True,
                                 check=True).stdout
        with tempfile.TemporaryFile() as f:
            f.write(archive)
            f.seek(0)
            tarfile.open(fileobj=f).extractall(master, filter="data")
        home.write_config(behaviors={"implementer": GOOD_IMPL, "reviewer": REVIEWER},
                          github={"kind": "gh", "repo": self.REPO, "publish": {"branch": branch, "prefix": prefix}})
        gh = GhGitHub(self.REPO)

        def kernel() -> Kernel:  # one Kernel per command, released after use like the command line, so the run lock is free
            k = Kernel(str(home.path))
            self.addCleanup(lambda: getattr(k, "lock_file", None) and k.lock_file.close())
            return k

        with unittest.mock.patch.object(ownership, "KERNEL_SOURCE", master):
            k = kernel()
            code, report = k.run("add a greeting command")
            k.lock_file.close()
            self.assertEqual(code, 0, report)
            self.assertEqual(json.loads((home.path / "kernel/state/publish/outbox.json").read_text()), [], report)
            ledger = json.loads((home.path / "kernel/state/publish/ledger.json").read_text())
            first = ledger["prs"]["a-0001"]["pr"]
            print(f"\nRun swapped in: PR #{first} ({prefix}a-0001 -> {branch})", file=sys.stderr)
            pr = gh.get_pr(first)
            self.assertEqual((pr["state"], pr["head"], pr["base"]), ("merged", f"{prefix}a-0001", branch))
            self.assertTrue(pr["body"].startswith(NOTE.strip()))
            self.assertIn("Self-change check: passed", "\n".join(pr["comments"]))

            home.write_config(behaviors={"implementer": BRICKED, "reviewer": REVIEWER},
                              github={"kind": "gh", "repo": self.REPO, "publish": {"branch": branch, "prefix": prefix}})
            k = kernel()
            code, report = k.run("trim the code")
            k.lock_file.close()
            self.assertEqual(code, 1, report)
            ledger = json.loads((home.path / "kernel/state/publish/ledger.json").read_text())
            second = ledger["prs"]["a-0002"]["pr"]
            print(f"Run not swapped in: PR #{second}", file=sys.stderr)
            pr = gh.get_pr(second)
            self.assertEqual(pr["state"], "closed")
            self.assertIn("The self-change check failed", pr["comments"][-1])

            from kernel import version_flow
            code, report = version_flow.rollback(kernel(), "1")
            self.assertEqual(code, 0, report)
            self.assertEqual(json.loads((home.path / "kernel/state/publish/outbox.json").read_text()), [])
            self.assertIn("Version 2, which this PR swapped in, was rolled back", gh.get_pr(first)["comments"][-1])
        log = subprocess.run(["git", "--git-dir", str(home.path / "kernel/state/publish/repo.git"), "log",
                              "--format=%s", "-3", f"refs/remotes/origin/{branch}"],
                             capture_output=True, text=True, check=True).stdout
        print(f"Latest commits on {branch}:\n{log}", file=sys.stderr)
        self.assertTrue(log.startswith("Roll back to version 1 (version 2 was running)"))


if __name__ == "__main__":
    unittest.main()
