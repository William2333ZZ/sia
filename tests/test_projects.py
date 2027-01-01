"""Outside project Runs (ADR-0025): an Order is labelled project:<name>, the work copy is a copy of that project, the check runs
the registered command,
and after review the Kernel pushes a branch, opens a PR and merges into the project repo; SIA's own version does not change.

Fake agents and a fake GitHub only (one per project, in the Kernel storage). Rerun with one command: python3 -m unittest
tests.test_projects -v
"""

from __future__ import annotations

import errno
import fcntl
import json
import os
import shutil
import signal
import subprocess
import tempfile
import time
import unicodedata
import unittest
from functools import partial
from types import SimpleNamespace
from pathlib import Path
from unittest import mock

from kernel import (claude_login, config, desks, dispatch, filelock, order_ops, project_flow, project_queues, project_tree, projects,
                    publish, review_copy, runs, status, workflow_host)
from kernel.github_channel import FakeGitHub
from kernel.supervisor import Kernel
from tests.test_parallel import Case as ParallelCase, impl_writes, reviewer_says

CHECK = "sh -c 'test -f app.txt'"


def git(cwd: Path, *args: str) -> str:
    env = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t",
           "GIT_COMMITTER_EMAIL": "t@t", "GIT_CONFIG_GLOBAL": "/dev/null"}
    # maintenance.auto: a commit starts it in the background, and it still writes in .git after a test has looked there
    return subprocess.run(["git", "-c", "init.defaultBranch=main", "-c", "maintenance.auto=false", *args], cwd=cwd, env=env, check=True,
                          capture_output=True, text=True).stdout


class Case(ParallelCase):
    def project_gh(self, name: str = "front") -> FakeGitHub:
        return FakeGitHub(self.home.kernel / "state" / "projects" / name / "fake-github.json")

    def remote(self, name: str = "front") -> Path:
        return self.project_gh(name)._repo()

    def seed(self, files: dict[str, str], name: str = "front", branch: str = "main", links: dict = {}) -> None:
        """What the project repo already holds: one commit, pushed to main."""
        with tempfile.TemporaryDirectory() as d:
            work = Path(d)
            git(work, "init", "-q")
            for rel, text in files.items():
                (work / rel).parent.mkdir(parents=True, exist_ok=True)
                (work / rel).write_text(text)
            for rel, target in links.items():
                os.symlink(target, work / rel)
            git(work, "add", "-A")
            git(work, "commit", "-q", "-m", "what the project had")
            git(work, "push", "-q", str(self.remote(name)), f"HEAD:refs/heads/{branch}")

    def files_on_main(self, name: str = "front") -> dict[str, str]:
        repo = self.remote(name)
        listed = git(repo, "--git-dir", str(repo), "ls-tree", "-r", "--name-only", "main").split()
        return {rel: git(repo, "--git-dir", str(repo), "show", f"main:{rel}") for rel in listed}

    def register(self, name: str = "front", check: str = CHECK) -> None:
        r = self.home.sia("project", "add", name, "someone/sia-front", "--check", check)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def file_for(self, name: str = "front", title: str = "make the home page") -> int:
        n = self.home.gh.create_issue(title, "Acceptance: there is app.txt.", labels=(f"project:{name}",))
        r = self.home.sia("approve", str(n))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return n

    def versions(self) -> int:
        return self.home.store().current()


class DefaultOff(Case):
    def test_without_projects_an_item_is_a_sia_run_as_before(self):
        self.home.setup({1: impl_writes({"sia/x.py": "X = 1\n"})}, parallel=2)
        self.approve(1)
        self.serve()
        a = self.home.attempts()[0]
        self.assertEqual(a["status"], "succeeded", a["reason"])
        self.assertNotIn("project", a)
        self.assertNotIn("kind", a)
        self.assertFalse((self.home.kernel / "state" / "projects").exists())
        self.assertNotIn("Outside projects", self.home.sia("status", "--all").stdout)
        self.assertNotIn("project", workflow_host.orchestrator_input(a))

    def test_orchestrator_input_of_a_project_run_has_the_fixed_shape(self):
        a = {"id": "a-0001", "kind": "project", "request": "make the home page", "item": None, "history": [],
             "project": {"name": "front", "repo": "someone/sia-front", "branch": "main",
                         "check": ["npm", "test"], "base_commit": None}}
        self.assertEqual(workflow_host.orchestrator_input(a)["project"],
                         {"name": "front", "repo": "someone/sia-front", "branch": "main", "check": ["npm", "test"],
                          "check_text": "npm test", "empty": True})

    def test_a_new_try_is_told_what_the_last_one_left(self):
        """The note stands at the end of the Order's text, as the one of a merge does, and that one goes before it."""
        a = {"id": "a-0009", "request": "#7 t", "item": {"number": 7, "title": "t", "body": "Newest first."}, "history": [],
             "last_try": {"run": 3, "why": "Review did not pass the change: the old order."}}
        given = workflow_host.orchestrator_input(a)
        first, heading, note = given["item"]["body"].split("\n\n")
        self.assertEqual((first, heading, given["request"]), ("Newest first.", "## From the Kernel, not a part of the Order", f"#7 t\n\n{heading}\n\n{note}"))
        for said in ("Run 3 ", "“Review did not pass the change: the old order.”", "`git apply --reject ../last-try/change.patch`", "../last-try/review.md"):
            self.assertIn(said, note)
        self.assertEqual(a["item"]["body"], "Newest first.")
        merge = workflow_host.orchestrator_input({**a, "merge_note": "They do not merge."})
        self.assertEqual(merge["item"]["body"], f"Newest first.\n\n{heading}\n\nThey do not merge.")
        check = {"request": "Say hello.", "item": None, "history": []}
        self.assertEqual(workflow_host.orchestrator_input({**a, "phase": "check", "check": check})["request"], "Say hello.")


class Registry(Case):
    def test_add_and_list(self):
        self.home.setup({}, parallel=2)
        self.register()
        out = self.home.sia("project", "list").stdout
        self.assertIn("front: branch main of someone/sia-front, check command `test -f app.txt`,", out)
        cfg = json.loads((self.home.kernel / "config.json").read_text())
        self.assertEqual(cfg["projects"]["front"]["check"], ["sh", "-c", "test -f app.txt"])

    def test_bad_names_and_branches_are_refused(self):
        self.home.setup({}, parallel=2)
        for args in (("Front!", "a/b", "--check", "true"), ("front", "not-a-repo", "--check", "true"),
                     ("front", "a/b", "--check", "true", "--branch", "sia/x"), ("front", "a/b")):
            r = self.home.sia("project", "add", *args)
            self.assertNotEqual(r.returncode, 0, args)
        self.assertNotIn("projects", json.loads((self.home.kernel / "config.json").read_text()))

    def test_a_bad_branch_is_refused_for_what_is_wrong_with_it(self):
        self.home.setup({}, parallel=2)
        for branch, said in (("sia/x", "cannot start with sia/"), ("-x", "is not a usable branch name"), ("a..b", "is not a usable "
                                                                                                                  "branch name")):
            r = self.home.sia("project", "add", "front", "a/b", "--check", "true", f"--branch={branch}")
            self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
            self.assertIn(said, r.stdout, branch)
            if branch != "sia/x":
                self.assertNotIn("sia/", r.stdout, branch)

    def test_a_check_command_that_cannot_run_is_refused_with_the_reason(self):
        """Each of these would fail every change or, worse, pass every one."""
        self.home.setup({}, parallel=2)
        for typed, said in (("npm test; echo done", "With ;, a test that fails would not count. Join the steps with &&"),
                            ("cd web\nnpm test", "With a second line, a test"), ("npm test || true", "With ||, a test"), ("npm test &", "With &, a test"),
                            ("cd web", "cd by itself tests nothing"), ("/usr/bin/cd web", "cd by itself tests nothing"),
                            ("env CI=1 cd web", "cd by itself tests nothing"), ("env CI=1 nosuchprogram", "finds no program nosuchprogram"),
                            ("python3", "python3 by itself tests nothing. Write after it"), ("/bin/sh", "sh by itself tests nothing"),
                            ("env", "SIA needs a command that says whether a change is good"), ("env CI=1 node", "node by itself tests nothing"),
                            ("npm test 2>&1 | tee log", "With |, a test"), ("make test &>log", "With &>, a test that fails would not count. Write > and the file, and then 2>&1."),
                            ("npm test &", "With &, a test"), ("npm test & true", "With &, a test"), ("sh -c 'exit 1", "No closing quotation"),
                            ("nosuchprogram", "finds no program nosuchprogram"),
                            ("sh" + " x" * 20, "at most 20 words"), ("sh " + "x" * 501, "at most 20 words"), ("sh x ''", "at most 20 words")):
            with self.subTest(typed[:20]):
                r = self.home.sia("project", "add", "front", "a/b", "--check", typed)
                self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
                self.assertIn(said, r.stdout)
        self.assertNotIn("projects", json.loads((self.home.kernel / "config.json").read_text()))
        for typed, words in (("sh -c 'cd web && npm test'", ["sh", "-c", "cd web && npm test"]), ('env CI=1 sh "a  b"', ["env", "CI=1", "sh", "a  b"]),
                             ("env -i sh x.sh", ["env", "-i", "sh", "x.sh"]), ("sh -c true '#1' a#b", ["sh", "-c", "true", "#1", "a#b"]),
                             ("true", ["true"]), ("env CI=1 ./test.sh", ["env", "CI=1", "./test.sh"]), (r"sh run \$A '&&'", ["sh", "run", "$A", "&&"]),
                             *((x, ["sh", "-c", x]) for x in ("cd web && npm test", "CI=1 npm test", "make test 2>&1", "make test >log 2>&1", "ls *.py",
                                                              "npm test $ARGS", "npm test # all", "(cd web && npm test)", "npm test < /dev/null")),
                             ("./test.sh", ["./test.sh"]), ("sh -c 'one\ntwo' \n", ["sh", "-c", "one\ntwo"])):
            with self.subTest(typed):  # ./test.sh: whether a repository on GitHub has it, nothing here can say
                self.register(check=typed)
                self.assertEqual(json.loads((self.home.kernel / "config.json").read_text())["projects"]["front"]["check"], words)
        for typed, shown in (("cd web && npm test", ""), ("sh -c 'cd web && npm test'", "cd web && npm test"), ("sh -c 'one; two'", ""),
                             ("env CI=1 ./test.sh", "")):
            with self.subTest("shown as a person types it", typed=typed):
                said = self.home.sia("project", "add", "front", "someone/sia-front", "--check", typed).stdout
                self.assertIn(f"check command `{shown or typed}`", said)

    def test_an_address_on_github_names_the_repository_too(self):
        self.home.setup({}, parallel=2)
        for typed in ("https://github.com/someone/sia-front", "https://github.com/someone/sia-front.git", "https://github.com/someone/sia-front/",
                      "git@github.com:someone/sia-front.git", "someone/sia-front.git"):
            with self.subTest(typed):
                r = self.home.sia("project", "add", "front", typed, "--check", CHECK)
                self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
                self.assertEqual(json.loads((self.home.kernel / "config.json").read_text())["projects"]["front"]["repo"], "someone/sia-front")
        for typed in ("https://example.com/someone/sia-front", "https://github.com/someone", "https://github.com/someone/sia-front/issues"):
            self.assertEqual(self.home.sia("project", "add", "other", typed, "--check", CHECK).returncode, 2, typed)

    def test_a_new_project_takes_the_default_branch_of_its_repository(self):
        self.home.setup({}, parallel=2)
        self.seed({"README.md": "front end\n"}, branch="trunk")
        git(self.remote(), "symbolic-ref", "HEAD", "refs/heads/trunk")

        def branch(*args: str, name: str = "front") -> str:
            r = self.home.sia("project", "add", name, f"someone/{name}", "--check", CHECK, *args)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertNotIn("Hint", r.stdout if name == "front" and not args else "")
            return json.loads((self.home.kernel / "config.json").read_text())["projects"][name]["branch"]
        self.assertEqual(branch(), "trunk")
        self.assertEqual(branch("--branch", "dev"), "dev")
        self.assertEqual(branch(name="empty"), "main")
        self.project_gh("away")._write({**self.project_gh("away")._load(), "fail": {"git_remote": -1}})
        self.assertEqual(branch(name="away"), "main", "nobody can ask it now, and that stops nothing")

    def test_an_item_for_an_unregistered_project_is_not_dispatched(self):
        self.home.setup({1: impl_writes({"app.txt": "hi\n"})}, parallel=2)
        self.file_for("nobody")
        self.serve()
        self.assertEqual(self.home.attempts(), [])
        self.assertIn("Approved Orders that point to unregistered projects are not dispatched: #1 (points to "
                      "nobody)", self.home.sia("status", "--all").stdout)


class Delivered(Case):
    def test_the_check_may_stat_its_own_standard_output(self):
        """Live Run 277: `npm test` exited with -6. node runs fstat on standard output when it starts, but the Kernel
        used a record file in its own directory as the check process's standard output; the sandbox may not touch the Kernel
        directory, so fstat failed and node crashed."""
        self.home.setup({1: impl_writes({"app.txt": "home page\n"})}, parallel=2)
        self.seed({"README.md": "front end\n"})
        self.register(check="python3 -c 'import os; os.fstat(1); os.fstat(2); print(\"can see it\")'")
        self.file_for()
        self.serve()
        a = self.home.attempts()[0]
        self.assertEqual(a["status"], "succeeded", a["reason"])

    def test_an_item_lands_in_the_project_repo_and_sia_stays_as_it_was(self):
        self.home.setup({1: impl_writes({"app.txt": "home page\n"})}, parallel=2)
        self.seed({"README.md": "front end\n", ".gitignore": "node_modules/\n"})
        self.register()
        n = self.file_for()
        self.serve()
        a = self.home.attempts()[0]
        self.assertEqual(a["status"], "succeeded", a["reason"])
        self.assertEqual(a["kind"], "project")
        self.assertIn("Merged into branch main of the project repo someone/sia-front", a["reason"])
        files = self.files_on_main()
        self.assertEqual(files["app.txt"], "home page\n")
        self.assertEqual(files["README.md"], "front end\n")
        self.assertEqual(self.versions(), 1, "SIA's own version does not change")
        prs = list(json.loads((self.home.kernel / "state" / "projects" / "front" / "fake-github.json")
                              .read_text())["prs"].values())
        self.assertEqual([(p["head"], p["base"], p["state"]) for p in prs], [(f"sia/{a['id']}", "main", "merged")])
        self.assertIn("Check command `test -f app.txt`", prs[0]["body"])
        self.assertEqual(self.home.gh.get_issue(n)["state"], "closed")
        self.assertFalse(any(e["event"].startswith("self_check") for e in self.home.events()))
        self.assertIn("Belongs to an external project: front (someone/sia-front)", self.home.sia("status", "--all").stdout)

    def test_with_merge_projects_false_the_pull_request_waits_for_a_person(self):
        from kernel import gates, supervisor
        self.home.setup({1: impl_writes({"app.txt": "home page\n"})}, {1: reviewer_says("The note in the verdict.")}, parallel=1)
        f = self.home.kernel / "config.json"
        f.write_text(json.dumps({**json.loads(f.read_text()), "merge_projects": False}))
        self.seed({"README.md": "front end\n"})
        self.register()
        self.file_for()
        self.serve()
        a = self.home.attempts()[0]
        self.assertEqual(a["status"], "succeeded", a["reason"])
        self.assertIn("Opened PR #", a["reason"])
        self.assertIn("for you to review and merge (merge_projects is false", a["reason"])
        prs = list(json.loads((self.home.kernel / "state" / "projects" / "front" / "fake-github.json")
                              .read_text())["prs"].values())
        self.assertEqual([(p["head"], p["state"]) for p in prs], [(f"sia/{a['id']}", "open")])
        self.assertIn("a person merges it", prs[0]["body"])
        self.assertTrue(prs[0]["body"].startswith("The note in the verdict."), prs[0]["body"])
        self.assertEqual(self.files_on_main(), {"README.md": "front end\n"}, "main stays as it was")
        self.assertEqual(gates.failure_streak(supervisor.Kernel(self.home.path), 1), {})

    def left_open(self) -> tuple:
        """(Kernel, GitHub, Run, number) of work whose pull request is open."""
        self.home.setup({1: impl_writes({"app.txt": "home page\n"})}, parallel=1)
        f = self.home.kernel / "config.json"
        f.write_text(json.dumps({**json.loads(f.read_text()), "merge_projects": False}))
        self.seed({"README.md": "front end\n"})
        self.register()
        self.file_for()
        self.serve()
        k, gh, (a,) = Kernel(self.home.path), self.project_gh(), self.home.attempts()
        self.assertEqual(gh.get_pr(a["project"]["pr"])["state"], "open")
        return k, gh, a, a["project"]["pr"]

    def test_a_pull_request_of_work_that_was_refused_is_closed_or_the_person_hears_that_it_may_be_open(self):
        k, gh, a, number = self.left_open()
        kept = gh._load()
        # As a process leaves it that was killed right after it opened the second one.
        a["project"]["pr"], earlier = number + 1, {**kept["prs"][str(number)], "number": number + 1, "state": "closed"}
        gh._write({**kept, "prs": {**kept["prs"], str(number + 1): earlier}, "private": False})
        with mock.patch("kernel.github_channel.READ_RETRY_DELAYS", ()):
            waits = project_flow._goes_back(k, a, project_tree.project(a), None, "Its check failed")
            self.assertIn("run `sia project public front yes`", waits.ending.reason)
            gh._write({**gh._load(), "private": True, "fail": {"find_pr": 1}})
            self.assertRegex(project_flow._rejected(k, a, "Its check failed"),
                             rf"^Its check failed\. So nothing was delivered; .* If branch sia/{a['id']} has an open one, close it: nobody is to merge it\.$")
            self.assertEqual(gh.get_pr(number)["state"], "open")
            self.assertRegex(project_flow._rejected(k, a, "Its check failed"), r" stays as it is\.$")
        self.assertEqual(gh.get_pr(number)["state"], "closed")

    def test_only_a_pull_request_into_the_projects_branch_hands_its_work_in(self):
        k, gh, a, number = self.left_open()
        kept = gh._load()
        ours = kept["prs"][str(number)]
        theirs = {**ours, "number": number + 1, "base": "staging", "title": "Try it"}
        for target in ("main", "develop"):  # somebody can give SIA's own another target too
            gh._write({**kept, "prs": {str(number): {**ours, "base": target, "state": "merged"}}})
            self.assertEqual(project_flow._landed(k, a), target == "main")
            gh._write({**kept, "prs": {str(number): {**ours, "base": target}, str(number + 1): theirs}, "next_pr": number + 2, "fail": {"pr_comment": 1}})
            # That only the comment is missing is nothing for the person to do.
            self.assertRegex(project_flow._rejected(k, a, "Its check failed"), r" stays as it is\.$")
            self.assertEqual([gh.get_pr(n)["state"] for n in (number, number + 1)], ["closed", "open"], target)
        self.assertIn(f"Opened PR #{number + 2} into branch main", project_flow._land(k, a, k.config.startable(k)[0]).ending.reason)
        self.assertEqual([(pr["base"], pr["title"] == "Try it") for pr in map(gh.get_pr, (number + 1, number + 2))], [("staging", True), ("main", False)])

    def test_when_somebody_brought_the_same_in_the_person_hears_that_its_pull_request_may_be_open(self):
        k, gh, a, number = self.left_open()
        project_tree.git(self.remote(), "update-ref", "refs/heads/main", f"refs/heads/sia/{a['id']}")
        gh._write({**gh._load(), "fail": {"find_pr": -1}})
        with mock.patch("kernel.github_channel.READ_RETRY_DELAYS", ()):
            self.assertRegex(project_flow._land(k, a, {}).ending.reason,
                             rf"There is nothing to merge\. .* If branch sia/{a['id']} has an open one, close it: nobody is to merge it\.$")

    def test_merge_projects_is_true_or_false(self):
        self.home.setup({})
        f = self.home.kernel / "config.json"
        f.write_text(json.dumps({**json.loads(f.read_text()), "merge_projects": "no"}))
        with self.assertRaisesRegex(config.limits.ConfigError, "merge_projects is 'no'. It must be true"):
            config.check(f)

    def test_project_runs_count_in_the_per_program_failure_streak(self):
        from kernel import gates, supervisor
        self.home.setup({1: impl_writes({"other.txt": "x\n"}), 2: impl_writes({"app.txt": "x\n"})}, parallel=1)
        self.seed({"README.md": "front end\n"})
        self.register()
        self.file_for(title="the check fails")
        self.home.sia("serve", "--until-idle", timeout=300)
        k = supervisor.Kernel(self.home.path)
        self.assertEqual(gates.failure_streak(k, 1), {"fake": [1]}, "a project Run that failed counts")
        self.file_for(title="done")
        self.serve()
        self.assertEqual(gates.failure_streak(k, 1), {}, "a merge into the project repo counts as done and breaks the failure streak")

    def test_the_first_item_on_an_empty_repo(self):
        self.home.setup({1: impl_writes({"app.txt": "first version\n"})}, parallel=2)
        self.register()
        self.file_for()
        self.serve()
        a = self.home.attempts()[0]
        self.assertEqual(a["status"], "succeeded", a["reason"])
        self.assertIsNone(a["project"]["first_base"])
        self.assertEqual(self.files_on_main(), {"app.txt": "first version\n"})
        self.assertTrue(self.home.events("project_branch_created"))

    def test_ignored_files_are_not_delivered(self):
        self.home.setup({1: impl_writes({"app.txt": "x\n", "node_modules/dep/index.js": "x\n"})}, parallel=2)
        self.seed({".gitignore": "node_modules/\n"})
        self.register()
        self.file_for()
        self.serve()
        self.assertEqual(sorted(self.files_on_main()), [".gitignore", "app.txt"])

    def test_what_the_check_installs_is_not_delivered_when_no_gitignore_names_it(self):
        self.home.setup({1: impl_writes({"app.txt": "x\n", "node_modules/dep/index.js": "x\n", "web/.venv/pyvenv.cfg": "x\n"})}, parallel=2)
        self.seed({"README.md": "front end\n"})
        self.register()
        self.file_for()
        self.serve()
        self.assertEqual(sorted(self.files_on_main()), ["README.md", "app.txt"])

    def test_a_question_is_answered_also_when_the_tests_leave_files_behind(self):
        """What they leave never gets into a change, so there is none that Review has to see, and the answer counts."""
        leave = "mkdir -p out __pycache__ web/node_modules && echo x > out/log && echo x > __pycache__/t.pyc && ln -s /usr/bin web/node_modules/.bin"
        self.home.setup({1: {"turns": [{"run": [["sh", "-c", leave]], "result": {"done": "The title is in README.md."}}]}}, parallel=2)
        self.seed({"README.md": "front end\n", ".gitignore": "out/\n"})
        self.register()
        n = self.file_for(title="where is the title?")
        self.serve()
        a = self.home.attempts()[0]
        self.assertEqual([x["code"] for c in self.home.calls() for x in c["ran"]], [0])
        self.assertEqual(a["status"], "succeeded", a["reason"])
        issue = self.home.gh.get_issue(n)
        self.assertEqual(issue["state"], "closed")
        self.assertIn("The title is in README.md. Nothing was changed, so front stays as it is.", issue["comments"][-1])
        self.assertEqual(sorted(self.files_on_main()), [".gitignore", "README.md"])
        self.assertEqual([c["role"] for c in a["calls"]], ["implementer"])

    def test_what_the_tests_leave_after_the_review_does_not_undo_it(self):
        script = impl_writes({"app.txt": "x\n", "out/log": "x\n"})
        script["turns"][-1]["write_files"] = {"out/log": "the tests ran again\n", "node_modules/dep/index.js": "x\n"}
        self.home.setup({1: script}, parallel=2)
        self.seed({".gitignore": "out/\n"})
        self.register()
        self.file_for()
        self.serve()
        a = self.home.attempts()[0]
        self.assertEqual(a["status"], "succeeded", a["reason"])
        self.assertEqual(sorted(self.files_on_main()), [".gitignore", "app.txt"])

    def test_a_failing_check_delivers_nothing(self):
        self.home.setup({1: impl_writes({"other.txt": "x\n"})}, parallel=2)
        self.seed({"README.md": "front end\n"})
        self.register()
        n = self.file_for()
        self.home.sia("serve", "--until-idle", timeout=300)
        a = self.home.attempts()[0]
        self.assertEqual(a["status"], "failed")
        self.assertIn("The project's check (`sh -c test -f app.txt`) failed", a["reason"])
        self.assertEqual(sorted(self.files_on_main()), ["README.md"])
        self.assertIn("sia-failed", self.home.gh.get_issue(n)["labels"])


class HandedBack(Case):
    def test_touching_github_workflows_is_handed_back_then_refused(self):
        self.home.setup({1: impl_writes({"app.txt": "x\n", ".github/workflows/ci.yml": "on: push\n"})}, parallel=2)
        self.seed({"README.md": "front end\n"})
        self.register()
        self.file_for()
        self.home.sia("serve", "--until-idle", timeout=300)
        a = self.home.attempts()[0]
        self.assertEqual(a["status"], "failed")
        self.assertIn("changed files under .github/", a["reason"])
        self.assertIn("sent back to Implement once already", a["reason"])
        self.assertTrue(self.home.events("project_shape_handed_back"))
        self.assertEqual(sorted(self.files_on_main()), ["README.md"])

    def test_after_the_hand_back_the_fixed_candidate_lands(self):
        self.handed_back_and_lands()

    def test_a_program_that_breaks_off_before_and_after_the_hand_back_did_not_do_so_twice(self):
        self.handed_back_and_lands({"error": True})

    def handed_back_and_lands(self, *first: dict) -> None:
        """first: what the program does before its work, on each side of the hand-back."""
        wrong = impl_writes({"app.txt": "x\n", ".github/workflows/ci.yml": "on: push\n"})
        wrong["turns"] = [*first, *wrong["turns"]]
        wrong["when_prompt"] = {"not allowed in a delivery": {"turns": [
            *first, {"delete_files": [".github/workflows/ci.yml"], "commit": "take it out", "result": {"handoff": "review"}},
            {"result": {"done": "done"}}]}}
        self.home.setup({1: wrong}, parallel=2)
        self.seed({"README.md": "front end\n"})
        self.register()
        self.file_for()
        self.serve()
        a = self.home.attempts()[0]
        self.assertEqual(a["status"], "succeeded", a["reason"])
        self.assertEqual(sorted(self.files_on_main()), ["README.md", "app.txt"])

    def test_an_order_whose_change_was_taken_out_after_the_hand_back_is_not_done(self):
        """Also when the tests left files there, which are no part of a change."""
        taken_out = {"delete_files": ["other.txt"], "run": [["sh", "-c", "mkdir node_modules && echo x > node_modules/x.js"]],
                     "result": {"done": "The check does not pass with it, so I took it out."}}
        self.home.setup({1: {**impl_writes({"other.txt": "x\n"}), "when_prompt": {"Kernel note: a check failed": {"turns": [taken_out]}}}}, parallel=2)
        self.seed({"README.md": "front end\n"})
        self.register()
        n = self.file_for()
        self.home.sia("serve", "--until-idle", timeout=300)
        a = self.home.attempts()[0]
        self.assertEqual(a["status"], "failed", a["reason"])
        self.assertIn("nothing of it is left, so the Order counts as not done. The Run's last words: “The check does not pass with it, so I took it out”.",
                      a["reason"])
        self.assertEqual(self.home.gh.get_issue(n)["state"], "open")


class GitLayer(unittest.TestCase):
    """The Kernel's git: done straight on a mirror repo, without a whole Run. The independent review's probes (p1.sh, p2.py) all
    became tests here."""

    def setUp(self):
        self.d = Path(tempfile.mkdtemp(prefix="sia-git-"))
        self.addCleanup(shutil.rmtree, self.d, True)
        self.repo = self.d / "mirror.git"
        git(self.d, "init", "-q", "--bare", str(self.repo))
        self.n = 0

    def test_a_lock_goes_only_when_no_git_of_ours_can_hold_it_any_more(self):
        dead, held = (self.repo / "refs" / "remotes" / "origin" / "main.lock", self.repo / "HEAD.lock"), self.repo / "packed-refs.lock"
        dead[0].parent.mkdir(parents=True)
        for lock in (*dead, held):
            lock.touch()
        for lock in dead:
            os.utime(lock, (time.time() - publish.GIT_TIMEOUT_SECONDS - 60,) * 2)
        with mock.patch.object(Path, "glob", side_effect=FileNotFoundError("a git took that folder away")):  # Python 3.10 and 3.11 say so
            filelock.drop_dead_git_locks(self.repo)
        publish.init_repo(self.repo)
        self.assertEqual([lock for lock in (*dead, held) if lock.exists()], [held])
        self.assertLess(publish.GIT_TIMEOUT_SECONDS, filelock.NO_GIT_LIVES_SO_LONG)

    def dir(self, files: dict[str, str] = {}, links: dict[str, str] = {}, x: tuple = ()) -> Path:
        self.n += 1
        d = self.d / f"src{self.n}"
        d.mkdir()
        for rel, text in files.items():
            (d / rel).parent.mkdir(parents=True, exist_ok=True)
            (d / rel).write_text(text)
        for rel, target in links.items():
            (d / rel).parent.mkdir(parents=True, exist_ok=True)
            os.symlink(target, d / rel)
        for rel in x:
            os.chmod(d / rel, 0o755)
        return d

    def tree(self, *args, base: str = project_tree.EMPTY_TREE, **kw) -> str:
        return project_tree.stage(self.repo, self.dir(*args, **kw), base)

    def export(self, tree: str) -> Path:
        self.n += 1
        dest = self.d / f"out{self.n}"
        project_tree.export(self.repo, tree, dest)
        return dest

    def ls(self, tree: str) -> dict[str, str]:
        return {path: mode for mode, _, path in project_tree._entries(self.repo, tree)}

    def snapshot(self, root: Path) -> dict:
        out = {}
        for dirpath, dirnames, filenames in os.walk(root):
            for name in dirnames + filenames:
                p = Path(dirpath) / name
                rel = p.relative_to(root).as_posix()
                if p.is_symlink():
                    out[rel] = ("link", os.readlink(p))
                elif p.is_file():
                    out[rel] = ("file", p.read_bytes(), bool(os.lstat(p).st_mode & 0o111))
        return out

    # ---- 1: the tree that is checked is the tree that is pushed
    def test_export_of_stage_is_byte_and_mode_identical(self):
        src = self.dir({"a.txt": "a\r\n", "bin/run.sh": "#!/bin/sh\n", "dist/keep.js": "built\n",
                        ".gitignore": "dist/\n", ".gitattributes": "* text eol=crlf\n*.txt filter=lfs\n"},
                       links={"lnk": "a.txt", "d/up": "../a.txt"}, x=("bin/run.sh",))
        base_index_has_dist = project_tree.stage(self.repo, src)  # the first time dist/ is ignored and stays out
        self.assertNotIn("dist/keep.js", self.ls(base_index_has_dist))
        # an ignored file that is tracked: the base added it by force
        with tempfile.TemporaryDirectory() as t:
            idx = Path(t) / "i"
            project_tree.git(self.repo, "read-tree", base_index_has_dist, index=idx)
            sha = project_tree.git(self.repo, "hash-object", "-w", "--no-filters", "--", "dist/keep.js", cwd=src).strip()
            project_tree.git(self.repo, "update-index", "--add", "--cacheinfo", f"100644,{sha},dist/keep.js", index=idx)
            base = project_tree.git(self.repo, "write-tree", index=idx).strip()
        tree = project_tree.stage(self.repo, src, base)
        self.assertEqual(self.snapshot(self.export(tree)), self.snapshot(src))
        self.assertEqual(self.ls(tree)["bin/run.sh"], "100755")
        self.assertEqual(self.ls(tree)["lnk"], "120000")

    def test_export_ignore_does_not_hide_files_from_the_check(self):
        tree = self.tree({"a.txt": "a\n", "evil_conftest.py": "boom\n", ".gitattributes": "evil_conftest.py export-ignore\n"})
        self.assertTrue((self.export(tree) / "evil_conftest.py").is_file())

    def test_a_repo_that_uses_export_ignore_is_not_seen_as_deleting_those_paths(self):
        base = self.tree({"a.txt": "a\n", "tests/t.py": "t\n", ".github/w.yml": "w\n",
                          ".gitattributes": "tests export-ignore\n.github export-ignore\n"})
        impl = self.export(base)
        again = project_tree.stage(self.repo, impl, base)
        self.assertEqual(again, base)
        self.assertEqual(project_tree.shape_problems(self.repo, base, again), "")

    # ---- 2: staging keeps tracked files, excludes no names for the project, and runs no filters from the global config
    def test_tracked_ignored_and_noise_names_are_kept_and_global_filters_do_not_run(self):
        marker = self.d / "ran"
        gc = self.d / "gc"
        gc.write_text(f"[filter \"lfs\"]\n\tclean = sh -c 'touch {marker}; cat'\n[core]\n\texcludesFile = {self.d}/gx\n")
        (self.d / "gx").write_text("*.keep\n")
        old = os.environ.get("GIT_CONFIG_GLOBAL")
        os.environ["GIT_CONFIG_GLOBAL"] = str(gc)
        self.addCleanup(lambda: os.environ.pop("GIT_CONFIG_GLOBAL") if old is None
                        else os.environ.__setitem__("GIT_CONFIG_GLOBAL", old))
        tree = self.tree({".gitattributes": "* filter=lfs\n", "a": "a\n", ".DS_Store": "x", "m.pyc": "x",
                          "x.keep": "k\n", ".sia/notes": "n", ".git/config": "c"})
        names = set(self.ls(tree))
        self.assertTrue({"m.pyc", "x.keep", "a"} <= names, names)
        self.assertFalse(any(n.startswith((".sia/", ".git/")) for n in names))
        self.assertFalse(marker.exists(), "filters from the global config must not run on instance content")

    # ---- 3: the merge is done on objects and keeps modes and symbolic links; the merged tree is checked for shape again; bad
    # links do no harm
    def test_merge_keeps_links_and_modes(self):
        base = self.tree({"a.txt": "1\n", "real.txt": "r\n"}, links={"lnk": "real.txt"})
        ours = self.tree({"a.txt": "1\n", "real.txt": "r\n", "new.sh": "#!/bin/sh\n"},
                         links={"lnk": "real.txt", "mylink": "a.txt"}, x=("new.sh",))
        theirs = self.tree({"a.txt": "2\n", "real.txt": "r\n"}, links={"lnk": "real.txt"})
        final, conflicts = project_tree.merge_trees(self.repo, base, ours, theirs)
        self.assertEqual(conflicts, [])
        self.assertEqual(self.ls(final), {"a.txt": "100644", "real.txt": "100644", "lnk": "120000",
                                          "mylink": "120000", "new.sh": "100755"})
        self.assertEqual((self.export(final) / "a.txt").read_text(), "2\n")

    def test_export_ignore_cannot_delete_workflows_through_a_merge(self):
        base = self.tree({"a.txt": "1\n", ".github/workflows/ci.yml": "ci\n"})
        ours = self.tree({"a.txt": "1\n", ".github/workflows/ci.yml": "ci\n", ".gitattributes": ".github export-ignore\n",
                          "f": "x\n"})
        theirs = self.tree({"a.txt": "2\n", ".github/workflows/ci.yml": "ci\n"})
        final, _ = project_tree.merge_trees(self.repo, base, ours, theirs)
        self.assertIn(".github/workflows/ci.yml", self.ls(final))
        self.assertEqual(project_tree.shape_problems(self.repo, theirs, final), "")
        # The merged tree really deletes files under .github/: checking the shape again finds it.
        evil = self.tree({"a.txt": "1\n", "f": "x\n"})
        final2, _ = project_tree.merge_trees(self.repo, base, evil, theirs)
        self.assertIn("changed files under .github/", project_tree.shape_problems(self.repo, theirs, final2))

    def test_dangling_and_looping_links_and_absolute_links_in_the_base_do_not_break_anything(self):
        base = self.tree({"a": "a\n"}, links={"l": "nope", "d/b": "..", "abs": "/etc/hosts"})
        out = self.export(base)
        self.assertEqual(os.readlink(out / "abs"), "/etc/hosts")
        ours = project_tree.stage(self.repo, out, base)
        self.assertEqual(ours, base)
        theirs = self.tree({"a": "b\n"}, links={"l": "nope", "d/b": "..", "abs": "/etc/hosts"})
        final, conflicts = project_tree.merge_trees(self.repo, base, ours, theirs)
        self.assertEqual((conflicts, final), ([], theirs))
        self.assertIn("symbolic links whose target starts with / or holds .. (abs, "
                      "d/b)", project_tree.shape_problems(self.repo, base, ours), "check the whole tree, not only the changes")

    def test_unsafe_paths_in_a_tree_are_refused(self):
        blob = project_tree.git(self.repo, "hash-object", "-w", "--stdin", stdin="x").strip()
        sub = project_tree.git(self.repo, "mktree", stdin=f"100644 blob {blob}\tconfig\n").strip()
        bad = project_tree.git(self.repo, "mktree", "--missing", stdin=f"040000 tree {sub}\t.GIT\n").strip()
        with self.assertRaises(project_tree.BadTree):
            project_tree.export(self.repo, bad, self.d / "bad")

    # ---- 9: symbolic links may only point down
    def test_links_with_dotdot_or_absolute_targets_are_not_allowed(self):
        self.assertEqual(project_tree.shape_problems(self.repo, project_tree.EMPTY_TREE,
                                                 self.tree({"a.txt": "a"}, links={"b.txt": "a.txt", "d/c": "x/y"})), "")
        problem = project_tree.shape_problems(self.repo, project_tree.EMPTY_TREE, self.tree(
            {"z": "z"}, links={"d/b": "..", "a": "d/b/d/b/../../SECRET", "p": "/etc/passwd"}))
        self.assertIn("symbolic links whose target starts with / or holds .. (a, d/b, p)", problem)

    def test_submodules_are_not_allowed(self):
        tree = self.tree({".gitmodules": '[submodule "x"]\n\tpath = x\n\turl = https://example.com/x\n'})
        self.assertIn("has submodules", project_tree.shape_problems(self.repo, project_tree.EMPTY_TREE, tree))
        commit = project_tree.git(self.repo, "commit-tree", project_tree.EMPTY_TREE, stdin="x").strip()
        gitlink = project_tree.git(self.repo, "mktree", "--missing", stdin=f"160000 commit {commit}\tsub\n").strip()
        self.assertIn("has submodules (sub)", project_tree.shape_problems(self.repo, project_tree.EMPTY_TREE, gitlink))

    # ---- 10: registering is stricter
    def test_odd_repos_and_branches_are_refused(self):
        for repo, branch in (("-x/y", "main"), ("../..", "main"), ("a/.b", "main"), ("a/b\n", "main"),
                             ("a/b", "a.lock/b"), ("a/b", "HEAD"), ("a/b", "-x"), ("a/b", "SIA/x"), ("a/b", "x@{1}"),
                             ("a/b", "a/.x"), ("a/b", "a."), ("a/b", "a//b"), ("a/b", "a/../b")):
            _, problem = projects.registry({"projects": {"p": {"repo": repo, "branch": branch, "check": ["true"]}}})
            self.assertTrue(problem, (repo, branch))
        for repo, branch in (("someone/sia-front", "main"), ("o-1/r.x_y", "release/v1.2")):
            self.assertEqual(projects.registry({"projects": {"p": {"repo": repo, "branch": branch, "check": ["t"]}}})[1],
                             "", (repo, branch))

    def test_one_repo_and_branch_only_once(self):
        _, problem = projects.registry({"projects": {"a": {"repo": "o/r", "check": ["t"]},
                                                     "b": {"repo": "O/r", "check": ["t"]}}})
        self.assertIn("only one name may be registered", problem)


    # ==== second review round (probes review-projects2/probe1.py, probe2.py)
    def plumb(self, *entries) -> str:
        """Build a tree straight with git plumbing: (mode, content, name); names that APFS cannot put on disk can be built too."""
        data = b""
        for mode, content, name in entries:
            sha = project_tree.git(self.repo, "hash-object", "-w", "--stdin", stdin=content).strip()
            data += f"{mode} blob {sha}\t".encode() + name + b"\0"
        return project_tree.git(self.repo, "mktree", "-z", stdin=data).strip()

    # ---- 1: writing out a tree cannot write outside the target directory
    def test_export_never_writes_through_a_link_of_the_same_name(self):
        for first, second in ((b"Link", b"link"), (unicodedata.normalize("NFC", "é").encode(),
                                                   unicodedata.normalize("NFD", "é").encode())):
            victim = self.d / "victim"
            victim.write_text("as it was")
            link = ("120000", str(victim).encode(), first)
            tree = self.plumb(link, ("100644", b"PWNED", second))
            with self.assertRaises(project_tree.BadTree):
                self.export(tree)
            self.assertEqual(victim.read_text(), "as it was")
            self.assertIn("would overwrite each other", project_tree.shape_problems(self.repo, self.plumb(link), tree))

    def test_a_file_is_only_ever_created_never_written_over(self):
        root = self.d / "place"
        root.mkdir()
        victim = self.d / "victim"
        victim.write_text("as it was")
        os.symlink(victim, root / "a")
        for mode in ("100644", "120000"):
            with self.assertRaises(FileExistsError):
                project_tree._place(root / "a", os.path.realpath(root), "a", mode, b"PWNED")
        self.assertEqual(victim.read_text(), "as it was")

    def test_which_paths_collide(self):
        self.assertEqual(project_tree.collisions(["a/x", "a/y", "b", "ab"]), [])
        self.assertEqual(project_tree.collisions(["Dir/a", "dir/b"]), ["Dir", "dir"])
        self.assertEqual(project_tree.collisions(["a", "a/b"]), ["a"])
        self.assertEqual(project_tree.collisions(["a", "a"]), ["a"])

    # ---- 2: every changed path in the pushed tree is in the reviewer's review copy
    def test_every_changed_path_is_in_the_review_copy(self):
        ws = self.d / "ws"
        impl = ws / "impl"
        (ws / "review").mkdir(parents=True)
        impl.mkdir()
        k = KernelStub(self.d / "kernel")
        a = {"id": "a-0001", "kind": "project", "workspace": str(ws), "item": None, "request": "x", "history": []}
        review_copy.ensure_workspace(k, a)
        before = review_copy.impl_digest(a, impl)
        for rel in ("a.txt", "__pycache__/m.pyc", "x.pyc", "d/.DS_Store", "fake-calls.jsonl", "d/.sia/n", "d/.GIT/c"):
            (impl / rel).parent.mkdir(parents=True, exist_ok=True)
            (impl / rel).write_text("x")
            if "/.sia/" not in rel and "/.GIT/" not in rel:
                after = review_copy.impl_digest(a, impl)
                self.assertNotEqual(after, before, f"{rel} changed, so the fingerprint must change too")
                before = after
        copy = review_copy.build_review_copy(k, a)
        pushed = set(self.ls(project_tree.stage(self.repo, impl)))
        self.assertEqual(pushed, {"a.txt", "x.pyc", "fake-calls.jsonl"})
        self.assertEqual({p for p in pushed if not (copy / p).is_file()}, set())

    # ==== third review round (probes review-projects3/p2.py, p3.py)
    def test_a_rename_of_spelling_only_shows_in_the_review_copy_too(self):
        nfc, nfd = unicodedata.normalize("NFC", "é.txt"), unicodedata.normalize("NFD", "é.txt")
        ws = self.d / "ws"
        impl = ws / "impl"
        (ws / "review").mkdir(parents=True)
        (impl / "Dir").mkdir(parents=True)
        for rel in ("Makefile", "Dir/x", nfc, "same"):
            (impl / rel).write_text(rel)
        base = project_tree.stage(self.repo, impl)
        k = KernelStub(self.d / "kernel")
        a = {"id": "a-0001", "kind": "project", "workspace": str(ws), "item": None, "request": "x", "history": []}
        review_copy.ensure_workspace(k, a)
        for old, new in (("Makefile", "makefile"), ("Dir", "dir"), (nfc, nfd)):
            os.rename(impl / old, impl / "tmp")
            os.rename(impl / "tmp", impl / new)
        copy = review_copy.build_review_copy(k, a)
        seen = git(copy, "diff-tree", "-r", "-z", "--name-only", "--no-renames", "--no-commit-id", "HEAD")
        pushed = project_tree.changed(self.repo, base, project_tree.stage(self.repo, impl, base))
        self.assertEqual(pushed, {"Makefile", "makefile", "Dir/x", "dir/x", nfc, nfd})
        self.assertEqual({x for x in seen.split("\0") if x}, pushed)
        self.assertEqual(git(copy, "status", "--porcelain"), "", "git status must not be a mess when the reviewer looks at it either")

    def test_names_with_a_carriage_return_keep_their_own_content(self):
        src = self.dir({"foo": "visible", "foo\r": "hidden", "a\rb": "x", "only/z\r": "y"})
        tree = project_tree.stage(self.repo, src)
        self.assertEqual({p: project_tree.git(self.repo, "cat-file", "blob", sha)
                          for _, sha, p in project_tree._entries(self.repo, tree)},
                         {"foo": "visible", "foo\r": "hidden", "a\rb": "x", "only/z\r": "y"})

    def test_names_the_disk_takes_for_our_own_are_our_own(self):
        tree = self.plumb(("100644", b"x", "a".encode()))
        blob = project_tree._entries(self.repo, tree)[0][1]
        sub = project_tree.git(self.repo, "mktree", stdin=f"100644 blob {blob}\tresult.json\n").strip()
        for name in (".\u017fia", ".SIA", ".G\u0130T".replace("\u0130", "i")):
            bad = project_tree.git(self.repo, "mktree", "-z", stdin=f"040000 tree {sub}\t{name}\0").strip()
            with self.assertRaisesRegex(project_tree.BadTree, "unsafe path"):
                self.export(bad)
            self.assertTrue(project_tree.is_own(name), name)
        self.assertEqual(set(self.ls(project_tree.stage(self.repo, self.dir({".\u017fia/result.json": "x", "a": "1"})))), {"a"})

    # ---- 6: a path that is not UTF-8 fails plainly and says which one
    def test_a_path_that_is_not_utf8_is_a_bad_tree_with_its_name(self):
        tree = self.plumb(("100644", b"x", b"bad\xff"), ("100644", b"y", b"ok"))
        src = self.dir({"ok": "y2"})
        self.assertIn("ok", self.ls(project_tree.stage(self.repo, src, tree)))  # a candidate that deletes it can be stored
        self.assertEqual(project_tree.tree_problems(self.repo, tree), "")
        if os.uname().sysname == "Darwin":
            with self.assertRaisesRegex(project_tree.BadTree, r"bad\\xff.*cannot go on disk"):
                self.export(tree)

    def test_a_link_that_cannot_be_made_is_a_bad_tree(self):
        with self.assertRaisesRegex(project_tree.BadTree, "l in the tree cannot go on disk"):
            self.export(self.plumb(("120000", b"x" * 5000, b"l")))

    # ---- 7: pipes and sockets are skipped
    def test_pipes_are_skipped(self):
        src = self.dir({"a": "1", "d/b": "2"})
        os.mkfifo(src / "pipe")
        os.mkfifo(src / "d" / "pipe")
        self.assertEqual(set(self.ls(project_tree.stage(self.repo, src))), {"a", "d/b"})
        impl = self.dir({"old": "x", ".git/config": "c"}, links={"gone": "nowhere"})
        project_flow._fill(impl, src)
        self.assertEqual(sorted(p.relative_to(impl).as_posix() for p in impl.rglob("*")),
                         [".git", ".git/config", "a", "d", "d/b"])

    # ---- 8: a rename that only changes case
    def test_a_rename_that_only_changes_case_is_kept(self):
        base = self.tree({"Foo": "1", "Dir/x": "1"})
        out = self.export(base)
        os.rename(out / "Foo", out / "foo")
        os.rename(out / "Dir", out / "dir")
        tree = project_tree.stage(self.repo, out, base)
        self.assertEqual(set(self.ls(tree)), {"foo", "dir/x"})
        self.assertEqual(project_tree.shape_problems(self.repo, base, tree), "")

    # ---- 9: store in bulk, and do not copy ignored directories
    def test_staging_many_files_takes_few_git_calls_and_skips_ignored_directories(self):
        src = self.dir({**{f"d/f{i}": str(i) for i in range(300)}, '"quoted"': "q", "a\nb": "n", "-dash": "d",
                        ":(top)x/y": "m", ".gitignore": "vendor/\n", "d/vendor/m.js": "m", "d/node_modules/m.js": "m"})
        for closed in ("vendor", "node_modules"):  # the second one is named nowhere
            os.chmod(src / "d" / closed / "m.js", 0)  # copying it would raise an error
        with mock.patch.object(project_tree.subprocess, "run", wraps=subprocess.run) as run:
            tree = project_tree.stage(self.repo, src)
        self.assertLess(run.call_count, 15)
        self.assertEqual(len(self.ls(tree)), 305)
        self.assertFalse(any("m.js" in p for p in self.ls(tree)))

    # ---- 10: a hand-back that dies half way does not lose the implementer's changes
    def test_a_hand_back_that_dies_half_way_is_done_again(self):
        k = KernelStub(self.d / "kernel")
        p = project_tree.Project("front", "o/r", "main", ("true",))
        repo = project_tree.mirror(k, p)
        base = project_tree.stage(repo, self.dir({"README": "r"}))
        head = project_tree.git(repo, "commit-tree", base, stdin="x").strip()
        impl = self.dir({"README": "r", "mine.txt": "the implementer's"})
        a = {"id": "a-0001", "kind": "project", "workspace": str(self.d / "work" / "a-0001"), "phase": "project_land",
             "item": None, "request": "x", "history": [1], "project": {
                 "name": "front", "repo": "o/r", "branch": "main", "check": ["true"], "base_commit": None,
                 "candidate_tree": "t"}}
        before = json.dumps(a)
        with mock.patch.object(project_flow, "_fill", side_effect=KeyboardInterrupt), \
                self.assertRaises(KeyboardInterrupt):
            project_flow._hand_back(k, a, head, "note", content_dir=impl)
        self.assertEqual((json.dumps(a), k.saved), (before, None), "it must not be recorded as handed back before the content is in place")
        project_flow._hand_back(k, a, head, "note", content_dir=impl)
        ws = Path(k.saved["workspace"])
        self.assertEqual((ws / "impl" / "mine.txt").read_text(), "the implementer's")
        self.assertEqual((k.saved["phase"], k.saved["merge_rounds"], k.saved["history"]), ("work", 1, []))
        self.assertTrue((ws / "impl" / ".git").is_dir())
        self.assertFalse((review_copy.baseline_dir(k, a) / "mine.txt").exists())


class KernelStub:
    def __init__(self, d: Path, stop: bool = False):
        self.keychain, self.kernel_dir, self.config, self.stop = True, d, config.Config(d), stop
        self.finished = self.saved = None
        self.cleared = 0
        self._on_signal = signal.SIG_DFL
        self.record = mock.Mock()
        self.runs = SimpleNamespace(save=self.save, end_segment=self.end_segment)
        self.runs.enter_running = partial(runs.RunStore.enter_running, self.runs)  # the real one, saving here

    def clear_stop(self):
        self.cleared += 1

    def catch_stop_signals(self):
        pass  # the test process keeps its own signal handling

    def save(self, a):
        self.saved = json.loads(json.dumps(a))

    def stop_requested(self):
        return self.stop

    def end_segment(self, a, ending):
        self.finished = (ending.status, ending.reason)
        a.update(status=ending.status, reason=ending.reason)


class Gates(unittest.TestCase):
    def setUp(self):
        self.d = Path(tempfile.mkdtemp(prefix="sia-gate-"))
        self.addCleanup(shutil.rmtree, self.d, True)

    # ---- 8: judge the keychain by the programs this Run actually got
    def test_keychain_gate_uses_the_programs_this_run_got(self):
        (self.d / "config.json").write_text(json.dumps({"agent": {"adapter": "fake"}}))
        k = KernelStub(self.d)
        self.assertIn("needs only the Kernel to be able to "
                      "push", project_flow.keychain_problem(k, {"programs": {"implementer": "claude-code",
                                                                              "reviewer": "fake"}}))
        self.assertEqual(project_flow.keychain_problem(k, {"programs": {"implementer": "fake", "reviewer": "fake"}}), "")
        (self.d / "config.json").write_text(json.dumps({"agent": {"slots": [{"implementer": "codex",
                                                                                "reviewer": "claude-code"}]}}))
        self.assertIn("needs only the Kernel to be able to push", project_flow.keychain_problem(k, {}))
        k.keychain = False
        self.assertEqual(project_flow.keychain_problem(k, {"programs": {"implementer": "claude-code"}}), "")

    # ---- 11: a stop while waiting for the lock is not swallowed
    def test_a_stop_while_waiting_for_the_landing_lock_is_kept(self):
        from kernel import landing
        k = KernelStub(self.d, stop=True)
        a = {"id": "a-0001", "number": 1, "request": "x", "status": "running", "active_seconds": 0.0, "calls": [], "workspace": "/x",
             "project": {"name": "front", "repo": "o/r", "branch": "main", "check": ["t"]}}
        code, _ = landing.settle(k, a, project_flow.LINE, project_flow._land(k, a, None))
        self.assertEqual((code, k.finished[0]), (runs.EXIT_PAUSED, "stopped"))


    def test_a_computer_that_fails_for_a_moment_is_not_held_against_the_work(self):
        (self.d / "ws" / "impl").mkdir(parents=True)
        for why in (OSError(errno.EAGAIN, "Resource temporarily unavailable"), subprocess.TimeoutExpired("git", 1)):
            k = KernelStub(self.d)
            a = {"id": "a-0001", "number": 1, "kind": "project", "request": "x", "status": "running", "active_seconds": 0.0, "calls": [],
                 "history": [], "workspace": str(self.d / "ws"),
                 "project": {"name": "front", "repo": "o/r", "branch": "main", "check": ["t"], "base_commit": None}}
            with self.subTest(why), mock.patch.object(project_tree.subprocess, "run", side_effect=why):
                said = project_flow._around(k, a, lambda: review_copy.done_gate(k, a))
                self.assertEqual(k.finished and k.finished[0], "stopped", said)

    def test_waiting_for_the_landing_lock_gives_way_to_a_stop(self):
        k = KernelStub(self.d)
        a = {"id": "a-0001", "project": {"name": "front"}, "status": "succeeded"}
        f = self.d / "state" / "projects" / "front" / "land.lock"
        f.parent.mkdir(parents=True)
        with open(f, "a") as held:
            fcntl.flock(held, fcntl.LOCK_EX)
            # Stop right after "waiting in line" is recorded.
            k.record.event.side_effect = lambda *x, **y: setattr(k, "stop", True)
            with project_flow._landing(k, a) as turn:
                self.assertFalse(turn)
        self.assertEqual(k.saved["status"], "running", "a stop of a Run waiting for the lock must be noticed")

    # ---- 11: the check segment does not clear the stop mark; it is cleared only once handled
    def test_the_checks_do_not_swallow_a_stop(self):
        from kernel import candidate_checks, landing
        k = KernelStub(self.d)
        a = {"id": "a-0001", "number": 1, "request": "x", "status": "running", "active_seconds": 0.0, "calls": [],
             "workspace": "/x", "project": {"name": "front"}}
        cfg = mock.Mock()
        cfg.limits.per_attempt_seconds = 100
        with mock.patch.object(candidate_checks, "run", return_value=("finished", "")):
            self.assertEqual(project_flow._checks(k, a, cfg, self.d), ("finished", ""))
        self.assertEqual(k.cleared, 0)
        landing.settle(k, a, project_flow.LINE, landing.Parked(runs.Paused.stopped()))
        self.assertEqual(k.cleared, 1)

    # ---- 12: Orders a project Run files belong to the same project
    def test_items_a_project_run_files_belong_to_the_same_project(self):
        k = KernelStub(self.d)
        k.runs.all = lambda: []
        gh = FakeGitHub(self.d / "gh.json")
        dm = mock.Mock()
        dm.approve.return_value = (True, "")

        def make(a: dict) -> list[int]:
            a.update(id="a-0001", workspace="/x", history=[], op_memo={"done": {}, "seq": 0}, item=None, request="x")
            return [order_ops.op_file_issue(k, a, {"title": "follow-up", "body": "x"})[1]["issue"],
                    order_ops.op_submit_spec(k, a, {"spec": {"title": "spec", "body": "x"}})[1]["issue"],
                    *order_ops.op_submit_tickets(k, a, {"parent": 1, "tickets": [
                        {"key": "t", "title": "sub-Order", "body": "x"}]})[1]["issues"].values()]

        with mock.patch.object(workflow_host, "channel", return_value=gh), \
                mock.patch.object(workflow_host, "decision_maker", return_value=dm), \
                mock.patch.object(workflow_host, "trace", return_value=None), mock.patch.object(workflow_host, "key", return_value="k"):
            mine = make({"kind": "project", "project": {"name": "front"}})
            sia = make({})
        items = desks.Items(self.d).load()
        for n in mine:
            self.assertIn("project:front", gh.get_issue(n)["labels"])
        for n in sia:
            self.assertNotIn("project:front", gh.get_issue(n)["labels"])
        self.assertEqual([items[str(n)]["lock"]["project"] for n in mine[1:]], ["front", "front"])
        self.assertEqual([items[str(n)]["lock"]["project"] for n in sia[1:]], [None, None])


class Robust(Case):
    # ---- round 2, 3: the process dies while waiting for the landing lock, and it can resume
    def kill_while_waiting_to_land(self) -> int:
        self.home.setup({1: impl_writes({"app.txt": "x\n"})}, parallel=2)
        self.seed({"README.md": "front end\n"})
        self.register()
        self.file_for()
        f = self.home.kernel / "state" / "projects" / "front" / "land.lock"
        with open(f, "a") as held:
            fcntl.flock(held, fcntl.LOCK_EX)
            proc = self.home.background("serve", "--until-idle")
            self.home.wait_for(lambda: self.home.events("project_landing_queued"), timeout=120)
            a = self.home.attempts()[0]
            self.assertEqual((a["status"], a["phase"]), ("running", "project_land"))
            proc.kill()
            os.kill(a["supervisor_pid"], signal.SIGKILL)
            proc.communicate()
            time.sleep(0.5)
        return a["id"]

    def assert_resumes(self) -> None:
        a = self.home.attempts()[0]
        self.assertEqual((a["status"], a["phase"]), ("stopped", "project_land"))
        r = self.home.sia("resume", timeout=300)
        self.assertNotIn("Traceback", r.stdout + r.stderr)
        a = self.home.attempts()[0]
        self.assertEqual(a["status"], "succeeded", a["reason"])
        self.assertEqual(sorted(self.files_on_main()), ["README.md", "app.txt"])

    def test_a_run_killed_while_waiting_for_the_landing_lock_can_be_resumed(self):
        self.kill_while_waiting_to_land()
        self.home.sia("status", "--all")
        self.assert_resumes()

    def test_a_run_killed_between_review_and_landing_can_be_resumed(self):
        f = self.home.kernel / "state" / "attempts" / f"{self.kill_while_waiting_to_land()}.json"
        a = json.loads(f.read_text())
        # The work segment just finished and waiting for the lock has not started: the record says "succeeded".
        a["status"] = "succeeded"
        f.write_text(json.dumps(a, ensure_ascii=False))
        self.home.sia("status", "--all")
        self.assert_resumes()

    # ---- round 2, 4: a registered branch that does not exist is not an empty repo
    def test_a_wrong_branch_name_is_not_taken_for_an_empty_repo(self):
        self.home.setup({1: impl_writes({"app.txt": "x\n"})}, parallel=2)
        self.seed({"README.md": "front end\n"}, branch="master")
        r = self.home.sia("project", "add", "front", "someone/sia-front", "--check", CHECK, "--branch", "main")
        self.assertEqual(r.returncode, 0)
        self.assertIn("branch main does not exist; the repo has master", r.stdout)
        self.file_for()
        self.serve()
        a = self.home.attempts()[0]
        self.assertEqual(a["status"], "failed")
        self.assertIn("branch main does not exist; the repo has master", a["reason"])
        self.assertEqual(git(self.remote(), "branch", "--format=%(refname:short)").split(), ["master"])

    def test_registering_while_cut_off_only_says_so(self):
        self.home.setup({}, parallel=2)
        self.cut_off()
        r = self.home.sia("project", "add", "front", "someone/sia-front", "--check", CHECK)
        self.assertEqual(r.returncode, 0)
        self.assertIn("could not reach the project repo", r.stdout)

    # ---- round 3, 4: on the way, the target branch gets something the first version does not support: fail straight away, and
    # do not hand back to the implementer to delete others' files
    def test_an_outside_link_that_turns_up_on_the_branch_is_not_handed_back(self):
        self.home.setup({1: impl_writes({"app.txt": "x\n"})}, parallel=2)
        self.seed({"README.md": "front end\n"})
        self.register(check="sh -c 'sleep 3; test -f app.txt'")
        self.file_for()
        proc = self.home.background("serve", "--until-idle")
        self.home.wait_for(lambda: any(e.get("project") for e in self.home.events("candidate_checks_started")),
                           timeout=120)
        with tempfile.TemporaryDirectory() as d:
            work = Path(d)
            git(work, "clone", "-q", "-b", "main", str(self.remote()), "w")
            os.symlink("../../LICENSE", work / "w" / "LICENSE")
            (work / "w" / "app.txt").write_text("someone else's\n")  # it cannot merge again
            git(work / "w", "add", "-A")
            git(work / "w", "commit", "-q", "-m", "someone else")
            git(work / "w", "push", "-q", "origin", "HEAD:main")
        out, err = proc.communicate(timeout=300)
        self.assertNotIn("Traceback", out + err)
        a = self.home.attempts()[0]
        self.assertEqual(a["status"], "failed", a["reason"])
        self.assertIn("someone merged into main something the first version does not support: the tree has symbolic links whose "
                      "target starts with / or holds .. (LICENSE)", a["reason"])
        self.assertFalse(self.home.events("project_merge_conflict"))
        self.assertNotIn("merge_rounds", a)

    # ---- round 2, 5: a project's own file with this name is not lost
    def test_a_project_file_named_like_the_fake_agents_log_survives(self):
        self.home.setup({1: impl_writes({"app.txt": "x\n"})}, parallel=2)
        self.seed({"fake-calls.jsonl": "the project's\n", "sub/fake-calls.jsonl": "this too\n"})
        self.register()
        self.file_for()
        self.serve()
        self.assertEqual(self.files_on_main(), {"fake-calls.jsonl": "the project's\n", "sub/fake-calls.jsonl": "this too\n",
                                                "app.txt": "x\n"})

    # ---- round 2, 1: the repo already holds things the first version does not support, and that is said at the start
    def test_a_repo_with_an_outside_link_is_refused_at_the_start(self):
        self.home.setup({1: impl_writes({"app.txt": "x\n"})}, parallel=2)
        self.seed({"README.md": "front end\n"}, links={"abs": "/etc/hosts"})
        self.register()
        self.file_for()
        self.serve()
        a = self.home.attempts()[0]
        self.assertEqual(a["status"], "failed")
        self.assertIn("The repo already has symbolic links whose target starts with / or holds .. (abs)", a["reason"])


    def cut_off(self, name: str = "front") -> None:
        """The project repo cannot be reached (as if the network were down)."""
        gh = self.project_gh(name)
        data = gh._load()
        data["fail"] = {"git_remote": -1}
        gh._write(data)

    def reconnect(self, name: str = "front") -> None:
        gh = self.project_gh(name)
        data = gh._load()
        data["fail"] = {}
        gh._write(data)

    # ---- 4: a project's problems do not hold up the dispatch loop or SIA's own Runs
    def test_an_unreachable_project_does_not_hold_up_sia_work(self):
        self.home.setup({1: impl_writes({"app.txt": "x\n"}), 2: impl_writes({"sia/x.py": "X = 1\n"})}, parallel=2)
        self.seed({"README.md": "front end\n"})
        self.register()
        self.cut_off()
        self.file_for()
        n = self.home.file_and_approve(title="an Order of SIA's own", body="Acceptance: there is sia/x.py.")
        r = self.home.sia("serve", "--until-idle", timeout=300)
        self.assertNotIn("Traceback", r.stdout + r.stderr)
        by_item = {a["item"]["number"]: a for a in self.home.attempts()}
        self.assertEqual(by_item[n]["status"], "succeeded", by_item[n]["reason"])
        self.assertEqual(self.home.running_files()["sia/x.py"], "X = 1\n")
        self.assertEqual(by_item[1]["status"], "stopped")
        self.assertIn("Cannot fetch branch main of the project repo someone/sia-front", by_item[1]["reason"])

    # ---- 7: a fetch that fails at the start pauses the Run; it can resume, and the approval is not withdrawn
    def test_a_fetch_failure_at_the_start_pauses_and_resume_carries_on(self):
        self.home.setup({1: impl_writes({"app.txt": "x\n"})}, parallel=2)
        self.seed({"README.md": "front end\n"})
        self.register()
        self.cut_off()
        n = self.file_for()
        self.home.sia("serve", "--until-idle", timeout=300)
        a = self.home.attempts()[0]
        self.assertEqual(a["status"], "stopped")
        self.assertNotIn("sia-failed", self.home.gh.get_issue(n)["labels"])
        self.reconnect()
        r = self.home.sia("resume", timeout=300)
        self.assertNotIn("Traceback", r.stdout + r.stderr)
        a = self.home.attempts()[0]
        self.assertEqual(a["status"], "succeeded", a["reason"])
        self.assertEqual(sorted(self.files_on_main()), ["README.md", "app.txt"])

    def test_a_fetch_failure_carries_on_by_itself_once_the_repository_answers(self):
        # ADR-0033: this is the stop a person carried on by hand three times on the live home; now nobody has to.
        self.home.setup({1: impl_writes({"app.txt": "x\n"})}, parallel=2)
        self.seed({"README.md": "front end\n"})
        self.register()
        self.cut_off()
        self.file_for()
        self.home.sia("serve", "--until-idle", timeout=300)
        a = self.home.attempts()[0]
        self.assertEqual((a["status"], a.get("stop_kind")), ("stopped", "github"), a["reason"])
        self.assertEqual(self.home.events("self_resumed"), [], "the repository still does not answer")
        self.reconnect()
        r = self.home.sia("serve", "--until-idle", timeout=300)
        self.assertNotIn("Traceback", r.stdout + r.stderr)
        a = self.home.attempts()[0]
        self.assertEqual(a["status"], "succeeded", a["reason"])
        self.assertEqual(sorted(self.files_on_main()), ["README.md", "app.txt"])
        self.assertEqual([e["cause"] for e in self.home.events("self_resumed")], ["github"])
        self.assertEqual(self.home.events("resume_requested"), [])

    def test_a_github_stop_whose_probe_answers_while_the_step_keeps_failing_is_handed_over_after_three(self):
        # ADR-0033: the probe asks the repository (git and the API). A step that keeps failing past it (a token that
        # may not touch PRs, a repo that refuses them) uses up the three automatic resumes, spaced out, then goes to
        # the person once. backoff_seconds 1 here: 0, 1, 4 s apart (60 s, 4 min by default).
        self.home.setup({1: impl_writes({"app.txt": "x\n"})}, parallel=2)
        f = self.home.kernel / "config.json"
        f.write_text(json.dumps({**json.loads(f.read_text()), "self_resume": {"backoff_seconds": 1}}))
        self.seed({"README.md": "front end\n"})
        self.register()
        gh = self.project_gh()
        gh._write({**gh._load(), "fail": {"find_pr": -1}})
        self.file_for()
        for wait in (0, 1.1, 4.1, 0, 0):
            time.sleep(wait)
            r = self.home.sia("serve", "--until-idle", timeout=300)
            self.assertNotIn("Traceback", r.stdout + r.stderr)
        a = self.home.attempts()[0]
        self.assertEqual((a["status"], a.get("stop_kind")), ("stopped", "github"), a["reason"])
        self.assertEqual([(e["cause"], e["count"]) for e in self.home.events("self_resumed")],
                         [("github", 1), ("github", 2), ("github", 3)])
        at = [x["at"] for x in a["self_resumed"]]
        self.assertGreaterEqual(at[1] - at[0], 1)
        self.assertGreaterEqual(at[2] - at[1], 4)
        self.assertEqual(len(self.home.events("self_resume_gave_up")), 1, "handed to the person once")
        self.assertEqual(self.home.events("resume_requested"), [])

    # ---- 6: ownership looks only at what was recorded in the lock at approval
    def test_a_label_added_after_approval_does_not_move_the_item(self):
        self.home.setup({1: impl_writes({"sia/x.py": "X = 1\n"})}, parallel=2)
        self.seed({"README.md": "front end\n"})
        self.register()
        n = self.home.file_and_approve(title="an Order of SIA's own", body="Acceptance: there is sia/x.py.")
        lock = json.loads((self.home.kernel / "state" / "items.json").read_text())[str(n)]["lock"]
        self.assertIn("project", lock)
        self.assertIsNone(lock["project"])
        self.home.gh.add_label(n, "project:front")
        self.serve()
        a = self.home.attempts()[0]
        self.assertEqual(a["status"], "succeeded", a["reason"])
        self.assertNotIn("project", a)
        self.assertEqual(self.home.running_files()["sia/x.py"], "X = 1\n")

    def test_a_lock_from_before_this_feature_is_a_sia_item_whatever_its_labels(self):
        self.home.setup({1: impl_writes({"sia/x.py": "X = 1\n"})}, parallel=2)
        self.seed({"README.md": "front end\n"})
        self.register()
        n = self.file_for()
        f = self.home.kernel / "state" / "items.json"
        data = json.loads(f.read_text())
        del data[str(n)]["lock"]["project"]  # locks older than this feature lack this key
        f.write_text(json.dumps(data, ensure_ascii=False))
        self.serve()
        a = self.home.attempts()[0]
        self.assertNotIn("project", a)
        self.assertEqual(a["status"], "succeeded", a["reason"])

    # ---- 5: someone pushes during the check: do not merge a combination that was not tested
    def test_a_push_during_the_check_is_merged_and_checked_again(self):
        self.home.setup({1: impl_writes({"app.txt": "x\n"})}, parallel=2)
        self.seed({"README.md": "front end\n"})
        self.register(check="sh -c 'sleep 3; test -f app.txt'")
        self.file_for()
        proc = self.home.background("serve", "--until-idle")
        self.home.wait_for(lambda: any(e.get("project") for e in self.home.events("candidate_checks_started")),
                           timeout=120)
        with tempfile.TemporaryDirectory() as d:
            work = Path(d)
            git(work, "clone", "-q", "-b", "main", str(self.remote()), "w")
            (work / "w" / "other.txt").write_text("pushed by someone else\n")
            git(work / "w", "add", "-A")
            git(work / "w", "commit", "-q", "-m", "someone else")
            git(work / "w", "push", "-q", "origin", "HEAD:main")
        out, err = proc.communicate(timeout=300)
        self.assertNotIn("Traceback", out + err)
        a = self.home.attempts()[0]
        self.assertEqual(a["status"], "succeeded", a["reason"])
        self.assertTrue(self.home.events("project_branch_moved"))
        self.assertEqual(len([e for e in self.home.events("candidate_checks_started") if e.get("project")]), 2)
        self.assertEqual(sorted(self.files_on_main()), ["README.md", "app.txt", "other.txt"])


class PublicCase(Case):
    def make_public(self, public: bool = True) -> None:
        gh = self.project_gh()
        gh._write({**gh._load(), "private": not public})

    def say(self, word: str) -> str:
        """`sia project public front <word>`, in a home whose agents do not read the keychain."""
        claude_login.save_token(self.home.kernel, b"made up")
        r = self.home.sia("project", "public", "front", word)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return r.stdout

    def config(self, change) -> None:
        f = self.home.kernel / "config.json"
        raw = json.loads(f.read_text())
        change(raw)
        f.write_text(json.dumps(raw))


class PublicByThePersonsWord(PublicCase):
    """SIA writes in a project's repo when it is private, or when the person said of this repo that everyone may read what SIA
    writes there. One rule for its code and for its Orders (desks.may_write)."""

    def writable(self, k=None) -> tuple[bool, bool]:
        """Whether the Kernel may write (code, Orders) in someone/sia-front, the repo of front."""
        k = k or Kernel(self.home.path)
        try:
            project_tree.channel(k, project_tree.Project("front", "someone/sia-front", "main", ("true",))).must_be_private()
            code = True
        except config.limits.ConfigError:
            code = False
        return code, not desks.Desk(k, name="front", repo="someone/sia-front").why_not_writable()

    def test_it_counts_for_that_repo_alone_and_from_the_moment_it_is_said(self):
        self.home.setup({}, parallel=2)
        self.register()
        self.make_public()
        front = {"repo": "someone/sia-front", "branch": "main", "check": ["true"]}
        said, new = {**front, "public": "someone/sia-front"}, "someone/new"
        yes, no = (True, True), (False, False)
        for what, registered, github, may in (
                ("nothing said", {"front": front}, {}, no),
                ("said", {"front": said}, {"private": False}, yes),  # GitHub is asked anew
                ("taken back: at once, though GitHub was asked less than a minute ago", {"front": front}, {}, no),
                ("said, in other letters", {"front": {**front, "repo": "Someone/Sia-Front", "public": "SOMEONE/sia-front"}}, {}, yes),
                ("said of another repo, and this one took its place by hand", {"front": {**front, "public": new}}, {}, no),
                ("said of the repo that has the name now", {"front": {**front, "repo": new, "public": new}}, {}, no),
                ("said of this repo, and the name has another one now", {"front": {**said, "repo": new}}, {}, no),
                ("said of a project on another branch of the repo", {"front": front, "dev": {**said, "branch": "dev"}}, {}, no),
                ("said of a project that is gone", {}, {}, no),
                *((f"written wrong: {x!r}", {"front": {**front, "public": x}}, {}, no) for x in (True, False, None, "yes", "", [])),
                ("said, and GitHub does not answer", {"front": said}, {"fail": {"visibility": -1}}, no),
                ("private", {"front": front}, {"private": True}, yes)):
            with self.subTest(what):
                if github:
                    desks._private.clear()
                    self.project_gh()._write({**self.project_gh()._load(), "fail": {}, **github})
                self.config(lambda raw: raw.update(projects=registered))
                self.assertEqual(self.writable(), may)

    def test_a_no_in_the_file_counts_though_the_dispatcher_goes_by_an_older_one(self):
        self.home.setup({}, parallel=2)
        self.register()
        self.make_public()
        self.say("yes")
        self.remote()
        f, k = self.home.kernel / "config.json", Kernel(self.home.path)
        k.config.keep_last_good(f.read_text())
        k.config.follow_last_good = True  # as the dispatcher and the processes it starts
        said = json.loads(f.read_text())
        front = said["projects"]["front"]
        wrong = {**said, "parallel_attempts": "3 at once"}
        no = {key: value for key, value in front.items() if key != "public"}
        for what, text, may in (
                ("another setting is wrong", json.dumps(wrong), True),
                ("and the word is not there", json.dumps({**wrong, "projects": {"front": no}}), False),
                ("and it says false, which is no word", json.dumps({**wrong, "projects": {"front": {**front, "public": False}}}), False),
                ("and the project is not there", json.dumps({**wrong, "projects": []}), False),
                ("and the name has another repo", json.dumps({**wrong, "projects": {"front": {**front, "repo": "someone/new"}}}), False)):
            with self.subTest(what):
                f.write_text(text)
                self.assertEqual(k.config.file, k.config.last_good)
                self.assertEqual(self.writable(k), (may, may))
        for what, change in (("half of the file", lambda: f.write_text(json.dumps(said)[:-9])), ("no file", f.unlink)):
            with self.subTest(what):
                change()
                self.nobody_can_tell(k, "the Kernel config file cannot be read now")
                self.make_public(False)
                desks._private.clear()
                self.assertEqual(self.writable(k), (True, True), "a private repo needs no word")
                self.make_public()
                desks._private.clear()

    def nobody_can_tell(self, k, why: str) -> None:
        """Neither code nor an Order goes to someone/sia-front, for this reason, and it is not taken for a no of the person's."""
        for ask in (project_tree.channel(k, project_tree.Project("front", "someone/sia-front", "main", ("true",))).must_be_private,
                    desks.Desk(k, name="front", repo="someone/sia-front").check_writable):
            with self.assertRaisesRegex(desks.NotPrivate, "Cannot tell whether everyone may still read") as said:
                ask()
            self.assertIn(why, str(said.exception))
            self.assertFalse(said.exception.public)
        self.assertFalse(self.goes_on(k))

    def goes_on(self, k) -> bool:
        """Whether SIA has a Run for front, which stopped because of this, try its delivery again by itself."""
        return project_tree.reachable(k, {"project": {"name": "front", "repo": "someone/sia-front", "branch": "main", "check": ["true"]}})

    def test_while_the_list_of_projects_is_wrong_nobody_can_tell(self):
        self.home.setup({}, parallel=2)
        self.register()
        self.make_public()
        self.say("yes")
        self.remote()
        f, k = self.home.kernel / "config.json", Kernel(self.home.path)
        good, other = json.loads(f.read_text()), {"other": {"repo": "nonsense"}}
        front = good["projects"]["front"]
        for what, entries, wrong in (
                ("another project", {"front": front, **other}, "Project other's repo must be written as"),
                ("another part of this one", {"front": {**front, "check": "npm test"}}, "Project front's check must be"),
                ("the word itself", {"front": {**front, "public": True}}, "Project front's public must name the repository"),
                ("this one's name", {"Front": front}, "The project name 'Front' is not valid"),
                ("all of it", [], "projects in the Kernel config must be written as")):
            for more in ({}, {"parallel_attempts": "3 at once"}):  # with the second one the dispatcher goes by an older config
                with self.subTest(what, **more):
                    k.config.keep_last_good(json.dumps(good))
                    k.config.follow_last_good = True
                    f.write_text(json.dumps({**good, "projects": entries, **more}))
                    self.nobody_can_tell(k, wrong)
                    self.make_public(False)
                    desks._private.clear()
                    self.assertEqual((*self.writable(k), self.goes_on(k)), (True, True, True), "a private repo needs no word")
                    self.make_public()
                    desks._private.clear()
                    if isinstance(entries, dict) and "front" in entries:  # a no is one all the same
                        taken_back = {**other, "front": {key: x for key, x in entries["front"].items() if key != "public"}}
                        f.write_text(json.dumps({**good, "projects": taken_back, **more}))
                        with self.assertRaises(desks.NotPrivate) as no:
                            desks.Desk(k, name="front", repo="someone/sia-front").check_writable()
                        self.assertTrue(no.exception.public)
                        self.assertTrue(self.goes_on(k), "the delivery then says that it needs the person's word")

    def deliver(self, meanwhile) -> dict:
        """One Order for front, whose repo everyone may read; meanwhile(): while its Run is at work. The Run's record."""
        self.home.setup({1: impl_writes({"app.txt": "home page\n"}, sleep=3)}, parallel=2)
        self.seed({"README.md": "front end\n"})
        self.register()
        self.make_public()
        self.say("yes")
        self.file_for()
        serve = self.home.background("serve", "--until-idle")
        self.home.wait_for(lambda: self.home.calls())
        meanwhile()
        serve.communicate(timeout=300)
        (a,) = self.home.attempts()
        return a

    def test_a_no_reaches_a_run_at_work_while_other_settings_are_wrong(self):
        def no() -> None:
            self.config(lambda raw: (raw.update(parallel_attempts="3 at once"), raw["projects"].update(other={"repo": "nonsense"})))
            self.assertIn("only while it is private again", self.say("no"))
        a = self.deliver(no)
        self.assertEqual((a["status"], a.get("stop_kind")), ("stopped", None), a["reason"])
        self.assertIn("run `sia project public front yes`", a["reason"])
        self.assertEqual(self.project_gh()._load()["prs"], {})
        self.assertNotIn("sia/", git(self.remote(), "for-each-ref"))

    def waits_for_the_file(self, change, why: str) -> None:
        """While a Run is at work change() is made to the text of the config. The Run waits, however long that lasts and with none
        of its tries used up, and goes on by itself once the text is as it was."""
        f, good = self.home.kernel / "config.json", []

        def meanwhile() -> None:
            good.append(f.read_text())
            f.write_text(change(good[0]))
        a = self.deliver(meanwhile)
        self.assertEqual(a["status"], "stopped", a["reason"])
        self.assertIn("Cannot tell whether everyone may still read", a["reason"])
        self.assertIn(why, a["reason"])
        self.home.sia("serve", "--until-idle", timeout=300)
        self.assertEqual((self.home.events("self_resumed"), self.project_gh()._load()["prs"]), ([], {}))
        for right in (False, True):  # while it is wrong, and before SIA has looked again
            if right:
                f.write_text(good[0])
            said = self.home.sia("status", "--all").stdout
            self.assertIn("Run 1 carries on by itself while SIA runs (the Kernel config was wrong or could not be read", said)
            self.assertNotIn("GitHub cannot be reached", said)
            for text in (said, self.home.sia("status", "1").stdout):
                self.assertIn("- Result: stopped, and goes on by itself while SIA runs\n", text)
                self.assertNotIn("waiting for you", text)
        self.serve()
        (a,) = self.home.attempts()
        self.assertEqual(a["status"], "succeeded", a["reason"])
        self.assertEqual(len(self.home.events("self_resumed")), 1)

    def test_a_file_that_somebody_saves_just_then_is_no_no(self):
        self.waits_for_the_file(lambda text: text[:-9], "because the Kernel config file cannot be read now")

    def test_neither_is_a_mistake_at_another_project(self):
        def mistake(text: str) -> str:
            raw = json.loads(text)
            raw["projects"]["other"] = {"repo": "nonsense", "check": ["true"]}
            return json.dumps(raw)
        self.waits_for_the_file(mistake, 'Project other\'s repo must be written as "owner/repo"')

    def test_the_command_says_it_and_takes_it_back(self):
        self.home.setup({}, parallel=2)
        self.register()
        self.make_public()
        said = self.say("yes")
        self.assertIn("Everyone may read what SIA writes in someone/sia-front", said)
        self.assertIn("To take that back: `sia project public front no`", said)
        self.assertEqual(self.writable(), (True, True))
        self.assertIn("everyone may read what SIA writes there", self.home.sia("project", "list").stdout)
        self.assertIn("only while it is private again", self.say("no"))
        self.assertEqual(self.writable(), (False, False))
        self.assertNotIn("everyone may read", self.home.sia("project", "list").stdout)
        self.assertEqual([(e["repo"], e["public"]) for e in self.home.events("project_public_set")],
                         [("someone/sia-front", True), ("someone/sia-front", False)])
        for wrong in (("front",), ("front", "maybe"), ("nobody", "yes")):
            with self.subTest(wrong):
                self.assertEqual(self.home.sia("project", "public", *wrong).returncode, 2)

    def test_a_no_is_taken_whatever_else_is_wrong_in_the_settings(self):
        self.home.setup({}, parallel=2)
        self.register()
        self.make_public()
        self.say("yes")
        f = self.home.kernel / "config.json"
        good = f.read_text()
        for what, change in (("another project", lambda projects: projects.update(other={"repo": "nonsense"})),
                             ("its check", lambda projects: projects["front"].update(check="npm test")),
                             ("its repo", lambda projects: projects["front"].pop("repo")),
                             ("the word itself", lambda projects: projects["front"].update(public=True))):
            with self.subTest(what):
                f.write_text(good)
                self.config(lambda raw: change(raw["projects"]))
                self.assertEqual(self.home.sia("project", "public", "front", "yes").returncode, 2)
                self.assertIn("SIA writes in front's repository only while it is private again", self.say("no"))
                self.assertNotIn("public", json.loads(f.read_text())["projects"]["front"])
                self.assertEqual(self.writable(), (False, False))
        for entries, said in (({}, "project front is not registered"), ([], "projects in the Kernel config must be written as")):
            with self.subTest(said):
                self.config(lambda raw: raw.update(projects=entries))
                r = self.home.sia("project", "public", "front", "no")
                self.assertEqual((r.returncode, r.stderr), (2, ""), r.stdout)
                self.assertIn(said, r.stdout)

    def test_the_word_names_its_repo_and_the_settings_say_how_to_write_it(self):
        self.home.setup({}, parallel=2)
        self.register()
        self.say("yes")
        self.assertEqual(json.loads((self.home.kernel / "config.json").read_text())["projects"]["front"]["public"], "someone/sia-front")
        for wrong in (True, False, None, "yes", ""):
            with self.subTest(wrong):
                self.config(lambda raw: raw["projects"]["front"].update(public=wrong))
                said = self.home.sia("project", "list").stdout
                self.assertIn("Project front's public must name the repository", said)
                self.assertIn('"public": "someone/sia-front"', said)

    def test_a_repo_put_in_by_hand_is_closed_until_the_person_says_it_of_that_one(self):
        k = Kernel(self.home.path)
        self.home.setup({}, parallel=2)
        self.register()
        self.make_public()
        self.say("yes")
        self.config(lambda raw: raw["projects"]["front"].update(repo="someone/moved"))
        desk = desks.for_dispatch(k, "front", "someone/moved")
        self.assertFalse(project_queues.may_start(desk))
        self.assertIn("sia project public front yes", status.screen(k, 100))
        self.assertNotIn("everyone may read", self.home.sia("project", "list").stdout)
        self.say("yes")
        self.assertTrue(project_queues.may_start(desk))

    def test_registering_again_keeps_it_for_the_same_repo_only(self):
        self.home.setup({}, parallel=2)
        self.register()
        self.say("yes")
        for repo, taken_off, kept in (("someone/sia-front", False, True), ("Someone/Sia-Front", False, True), ("someone/new", True, False),
                                      ("someone/sia-front", True, False)):  # it does not come back with the old repo
            add = "project", "add", "front", repo, "--check", CHECK
            if taken_off:
                r = self.home.sia(*add)
                self.assertEqual((r.returncode, "take that one off first with `sia project remove front`" in r.stdout), (2, True), r.stdout)
                self.assertEqual(self.home.sia("project", "remove", "front").returncode, 0)
            self.assertEqual(self.home.sia(*add).returncode, 0)
            self.assertEqual("everyone may read" in self.home.sia("project", "list").stdout, kept, repo)

    def test_an_order_goes_all_the_way_on_a_public_repo(self):
        self.home.setup({1: impl_writes({"app.txt": "home page\n"})}, parallel=2)
        self.seed({"README.md": "front end\n"})
        self.register()
        self.make_public()
        self.config(lambda raw: raw["github"].update(repo="you/orders"))
        agreed = self.say("yes")
        n = self.file_for()
        self.serve()
        (a,) = self.home.attempts()
        self.assertEqual(a["status"], "succeeded", a["reason"])
        self.assertEqual(self.files_on_main()["app.txt"], "home page\n")
        (pr,) = self.project_gh()._load()["prs"].values()
        self.assertEqual(pr["state"], "merged")
        for held, named in ((self.home.gh.get_issue(n)["title"], "the Order's title"), (a["change_note"], "what changed and why"),
                            ("Check command `", "your check command"), ("Written by AI: ", "the programs that did the work"),
                            (f"you/orders#{n}", "when your Orders are on GitHub, the name of their repository")):
            with self.subTest(named):
                self.assertIn(held, f"{pr['title']}\n{pr['body']}")
                self.assertIn(named, agreed)


class RefusedBeforeTheWork(PublicCase):
    """While SIA may not write in a project's repo, no Order for it is approved and none is started, and the person hears why
    with the command that ends it. The project's own queue: tests/test_queues.py."""

    def ready(self, implementers: dict) -> Kernel:
        self.home.setup(implementers, parallel=2)
        self.seed({"README.md": "front end\n"})
        self.register()
        return Kernel(self.home.path)

    def test_no_order_for_it_is_approved(self):
        self.ready({1: impl_writes({"app.txt": "home page\n"})})
        n = self.home.gh.create_issue("make the home page", "Acceptance: there is app.txt.", labels=("project:front",))
        for change, said in (({"private": False}, "say so with `sia project public front yes`"),
                             ({"private": True, "fail": {"visibility": -1}}, "Cannot find out whether someone/sia-front is private")):
            with self.subTest(said):
                self.project_gh()._write({**self.project_gh()._load(), **change})
                r = self.home.sia("approve", str(n))
                self.assertEqual(r.returncode, 2, r.stdout)
                self.assertIn(said, r.stdout)
                desk = desks.sia(Kernel(self.home.path))
                desks._private.clear()
                self.assertIn(said, order_ops.why_not_approvable(desk, n, desk.gh.get_issue(n)))
                with self.assertRaisesRegex(config.limits.ConfigError, said):  # how the triage agent and a Run approve
                    order_ops.approve_and_lock(desk, n, "why", None)
                self.assertEqual((desk.gh.get_issue(n)["labels"], desk.items.get(n)["approved"]), (["project:front"], False))

    def test_none_is_approved_while_the_list_of_projects_is_wrong_and_sias_own_are(self):
        self.ready({})
        n, own = (self.home.gh.create_issue("make the home page", "Acceptance: there is app.txt.", labels=labels) for labels in (("project:front",), ()))
        f = self.home.kernel / "config.json"
        good, wrong = f.read_text(), 'Project other\'s repo must be written as "owner/repo"'
        self.config(lambda raw: raw["projects"].update(other={"repo": "nonsense"}))
        desk = desks.sia(Kernel(self.home.path))
        said = self.home.sia("approve", str(n))
        self.assertEqual(said.returncode, 2, said.stdout)
        for text in (said.stdout, order_ops.why_not_approvable(desk, n, desk.gh.get_issue(n))):
            self.assertIn(wrong, text)
            self.assertIn("kernel/config.json", text)
        with self.assertRaisesRegex(config.limits.ConfigError, wrong):  # how the triage agent and a Run approve
            order_ops.approve_and_lock(desk, n, "why", None)
        self.assertEqual((desk.gh.get_issue(n)["labels"], desk.items.get(n)["approved"]), (["project:front"], False))
        self.assertEqual(self.home.sia("approve", str(own)).returncode, 0, "an Order of SIA's own")
        f.write_text(good)
        self.assertEqual(self.home.sia("approve", str(n)).returncode, 0)

    def test_an_approved_one_does_not_start_until_the_person_has_said_it(self):
        self.ready({1: impl_writes({"app.txt": "home page\n"}), 2: impl_writes({"sia/x.py": "X = 1\n"})})
        self.file_for()
        self.make_public()
        self.home.file_and_approve(title="an Order of SIA's own", body="Acceptance: there is sia/x.py.")
        out = self.serve().stdout
        self.assertEqual([a["item"]["number"] for a in self.home.attempts()], [2], "SIA's own work goes on")
        self.assertIn("SIA may not write in front's repository since", out)
        k = Kernel(self.home.path)
        shown = status.screen(k, 100)
        self.assertRegex(shown, r"sia project public front yes +SIA takes no Orders for front since")
        self.assertRegex(shown, r"#1 +It cannot start: SIA may not write in someone/sia-front now")
        self.assertIn("you approved it, but it cannot start. SIA may not write in someone/sia-front now; "
                      "`sia project public front yes` allows it.", status.one(k, "1")[1])
        (closed,) = json.loads(status.for_a_program(k))["closed_projects"]
        self.assertEqual((closed["name"], closed["repo"], closed["settled_by"]),
                         ("front", "someone/sia-front", "sia project public front yes"))
        self.assertIn("is a public repository", closed["why"])

        self.say("yes")
        self.assertEqual(json.loads(status.for_a_program(k))["closed_projects"], [], "at once, before SIA looks again")
        self.assertNotIn("sia project public", status.screen(k, 100))
        self.serve()
        self.assertEqual({a["item"]["number"]: a["status"] for a in self.home.attempts()}, {1: "succeeded", 2: "succeeded"})
        self.assertEqual(self.files_on_main()["app.txt"], "home page\n")

    def test_while_nobody_can_tell_what_was_said_of_it_last_still_stands(self):
        k = self.ready({})
        self.make_public()
        self.assertFalse(project_queues.may_start(desks.for_dispatch(k, "front", "someone/sia-front")))
        self.say("yes")
        self.assertNotIn("SIA may not write", dispatch.nothing_to_do(k))
        f = self.home.kernel / "config.json"
        k.config.keep_last_good(f.read_text())  # as in the dispatcher
        k.config.follow_last_good = True
        f.write_text(f.read_text()[:-9])
        self.assertIn("SIA may not write in front's repository since", dispatch.nothing_to_do(k))

    def test_the_person_is_told_once_and_once_more_when_it_is_over(self):
        k = self.ready({})
        told = lambda: [x["text"] for x in self.home.decision_log() if x.get("kind") == "report"]  # noqa: E731
        look = lambda: project_queues.may_start(desks.for_dispatch(k, "front", "someone/sia-front"))  # noqa: E731
        self.make_public()
        self.assertFalse(look())
        self.assertEqual(told(), [], "a moment of it is not worth a word")
        with mock.patch.object(project_queues, "TELL_AFTER_SECONDS", 0):
            for fail in (0, 0, 1, 0):  # GitHub does not answer once in between
                desks._private.clear()
                self.project_gh().fail_next("visibility", fail)
                self.assertFalse(look())
            (text,) = told()
            self.assertIn("SIA may not write in front's repository (someone/sia-front)", text)
            self.assertIn("`sia project public front yes`", text)
            self.say("yes")
            self.assertTrue(look())
        self.assertIn("SIA may write in front's repository again", told()[1])
        self.assertEqual([len(self.home.events(x)) for x in ("project_not_writable", "github_unavailable", "project_queue_back")], [1, 0, 1])

    def test_a_repo_that_answers_slowly_holds_up_only_its_own_orders(self):
        k = self.ready({})
        q = project_queues.Queues(k)
        q.refresh()
        with mock.patch.object(FakeGitHub, "visibility", lambda self: time.sleep(2) or {"private": True}), \
                mock.patch.object(project_queues, "WAIT_SECONDS", 0.3):
            began = time.monotonic()
            self.assertTrue(q.takes(None), "an Order of SIA's own")
            self.assertEqual([q.takes("front") for _ in range(5)], [False] * 5)
            self.assertLess(time.monotonic() - began, 1, "it waits once, not once for each Order")
            self.assertFalse(q.collect())
            self.home.wait_for(lambda: not q._looking["front"].thread.is_alive())
        self.assertTrue(q.collect(), "the answer is there, so SIA looks at its queue again")
        self.assertTrue(q.takes("front"))
        self.assertFalse(q.collect(), "nobody waited for this one")


class PrivateWhenDelivering(PublicCase):
    """The Kernel writes only to private project repos (ADR-0027), when it delivers too: a repo that is public when
    the Kernel would push, open a PR or merge gets none of it, and the Run stops for a person."""

    def branches(self) -> list[str]:
        repo = self.remote()
        return git(repo, "--git-dir", str(repo), "for-each-ref", "--format=%(refname:short)", "refs/heads").split()

    def turns_public_while_at_work(self) -> dict:
        """The repo of an Order for front turns public while its Run waits for an answer. The Run then goes on until it stops."""
        self.home.setup({1: impl_writes({"app.txt": "home page\n"}, ask="Which colour?")}, parallel=2, decision={"kind": "cli"})
        self.register()
        self.file_for()
        self.serve(expect=3)
        self.make_public()
        self.home.sia("answer", "1", "Blue")
        self.home.sia("serve", "--until-idle", timeout=300)
        (a,) = self.home.attempts()
        self.assertEqual(a["status"], "stopped", a["reason"])
        self.assertIn("is public now", a["reason"])
        return a

    def test_a_repo_that_turns_public_gets_no_push_and_no_pr_until_it_is_private_again(self):
        self.seed({"README.md": "front end\n"})
        a = self.turns_public_while_at_work()
        self.assertEqual((self.project_gh()._load().get("prs", {}), self.branches()), ({}, ["main"]))
        # A person's stop: no stop_kind, so the next serve does not carry it on by itself (ADR-0033).
        self.assertNotIn("stop_kind", a)
        self.home.sia("serve", "--until-idle", timeout=300)
        self.assertEqual((self.home.attempts()[0]["status"], self.home.events("self_resumed")), ("stopped", []))
        self.make_public(False)
        r = self.home.sia("resume", timeout=300)
        self.assertNotIn("Traceback", r.stdout + r.stderr)
        (a,) = self.home.attempts()
        self.assertEqual(a["status"], "succeeded", a["reason"])
        self.assertEqual(self.files_on_main()["app.txt"], "home page\n")

    def test_a_run_that_stopped_so_goes_on_with_the_command_that_its_reason_names(self):
        self.seed({"README.md": "front end\n"})
        a = self.turns_public_while_at_work()
        self.assertIn("run `sia project public front yes`", a["reason"])
        self.assertIn(f"then run `sia resume {a['number']}`", a["reason"])
        self.say("yes")
        self.assertEqual(self.home.sia("resume", str(a["number"]), timeout=300).returncode, 0)
        (a,) = self.home.attempts()
        self.assertEqual(a["status"], "succeeded", a["reason"])
        self.assertEqual(self.files_on_main()["app.txt"], "home page\n")

    def test_an_empty_public_repo_gets_no_first_commit(self):
        self.remote()  # the repo is there and empty
        self.turns_public_while_at_work()
        self.assertEqual(self.branches(), [])

    def test_each_change_to_its_code_or_prs_asks_again_first(self):
        from kernel import desks
        asked = []

        class Repo:  # a channel that notes what it is asked
            private = True

            def visibility(self):
                asked.append("visibility")
                return {"private": self.private, "issues": True}

            def __getattr__(self, name):
                return lambda *args: asked.append(name)
        inner = Repo()
        gh = project_tree._PrivateRepo(inner, "someone/sia-front")
        for op in project_tree._PrivateRepo.WRITES:
            getattr(gh, op)(1)
        gh.must_be_private()
        self.assertEqual(asked, [x for op in project_tree._PrivateRepo.WRITES for x in ("visibility", op)] + ["visibility"])
        inner.private = False
        for op in project_tree._PrivateRepo.WRITES:
            with self.assertRaises(desks.NotPrivate):
                getattr(gh, op)(1)
        self.assertNotIn("close_pr", asked[len(project_tree._PrivateRepo.WRITES) * 2 + 1:])


class SameProjectInParallel(Case):
    def test_two_items_change_different_files_both_land(self):
        self.home.setup({1: impl_writes({"app.txt": "x\n"}, sleep=0.5),
                         2: impl_writes({"about.txt": "y\n"}, sleep=5)}, parallel=2)
        self.seed({"README.md": "front end\n"})
        self.register()
        self.file_for(title="home page")
        self.file_for(title="about page")
        self.serve()
        self.assertEqual([a["status"] for a in self.home.attempts()], ["succeeded", "succeeded"])
        self.assertEqual(sorted(self.files_on_main()), ["README.md", "about.txt", "app.txt"])

    def test_a_conflict_is_handed_back_and_then_lands(self):
        two = impl_writes({"app.txt": "two\n"}, sleep=5)
        two["when_prompt"] = {"Kernel note: merge conflict": {"turns": [
            {"write_files": {"app.txt": "one and two\n"}, "commit": "resolve the conflict", "result": {"handoff": "review"}},
            {"result": {"done": "done"}}]}}
        self.home.setup({1: impl_writes({"app.txt": "one\n"}, sleep=0.5), 2: two}, parallel=2)
        self.seed({"README.md": "front end\n", "app.txt": "zero\n"})
        self.register()
        self.file_for(title="one")
        self.file_for(title="two")
        self.serve()
        by_item = {a["item"]["number"]: a for a in self.home.attempts()}
        self.assertEqual((by_item[1]["status"], by_item[2]["status"]), ("succeeded", "succeeded"), by_item[2]["reason"])
        self.assertEqual([e["attempt"] for e in self.home.events("project_merge_conflict")], [by_item[2]["id"]])
        self.assertEqual(self.files_on_main()["app.txt"], "one and two\n")


if __name__ == "__main__":
    unittest.main()
