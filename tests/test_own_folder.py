"""A project from a folder on this computer (kernel/own_folder.py): what the person commits comes into SIA's copy by itself, and what SIA
finished goes into the folder with one command, `sia project bring`.

Fake agents in throwaway homes, real git. One command reruns it: python3 -m unittest tests.test_own_folder -v
"""

from __future__ import annotations

import contextlib
import errno
import json
import os
import re
import shlex
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from kernel import landing, launcher, limits, own_folder, project_flow, project_tree, projects, publish
from kernel.supervisor import Kernel
from tests.test_onboard import LocalHome
from tests.test_parallel import impl_writes
from tests.test_projects import CHECK, git

A, B = "one\ntwo\nthree\n", "one\nTWO\nthree\n"
UNTESTED = "\nSIA has not seen your tests pass with all of this together. To try them:\n    sia project try front"


class Case(LocalHome):
    def connected(self, implementers=None, files: dict | None = None, clone: str = "") -> Path:
        """The person's folder of a project that SIA works on. clone: it is one, made with this option."""
        self.work = self.local_home(implementers)
        self.write(self.work, {"app.txt": A, **(files or {})})
        if clone:
            self.work = self.far_away(self.work, clone)
        self.onboard(str(self.work), "--check", CHECK)
        self.copy = self.home.kernel / "state/projects/front/local.git"
        self.k = Kernel(self.home.path)
        self.p = projects.registered(self.k)["front"]
        return self.work

    def write(self, folder: Path, files: dict, message: str = "mine") -> str:
        """Commits these files there. The commit."""
        for name, text in files.items():
            (folder / name).parent.mkdir(parents=True, exist_ok=True)
            (folder / name).write_text(text)
        git(folder, "add", "-A")
        git(folder, "commit", "-q", "-m", message)
        return git(folder, "rev-parse", "HEAD").strip()

    def made(self, files: dict) -> tuple[str, str]:
        """The last commit in SIA's copy, and the git tree of a Run that changed these files there, None for one that it took away."""
        repo = project_tree.mirror(self.k, self.p)
        head = project_tree.fetch(self.k, self.p, project_tree.channel(self.k, self.p))
        tree = Path(tempfile.mkdtemp(dir=self.home.path)) / "tree"
        project_tree.export(repo, project_tree.tree_of(repo, head), tree)
        for name, text in files.items():
            (tree / name).parent.mkdir(parents=True, exist_ok=True)
            if text is not None:
                (tree / name).write_text(text)
                continue
            (tree / name).unlink()
            with contextlib.suppress(OSError):  # git keeps no empty folder
                (tree / name).parent.rmdir()
        return head, project_tree.stage(repo, tree, project_tree.tree_of(repo, head))

    def finished(self, files: dict) -> str:
        """What a Run leaves behind when it delivered these files (made). Its name."""
        n = len(self.k.runs.all()) + 1
        head, final = self.made(files)
        a = {"id": f"a-{n:04d}", "number": n, "kind": projects.KIND, "status": "succeeded", "phase": "done", "reason": "Done", "history": [], "calls": [],
             "item": {"number": n, "title": f"Order {n}", "body": "", "labels": []}, "project": {"name": "front", "repo": self.p.repo}}
        self.k.state_dir.mkdir(parents=True, exist_ok=True)
        project_flow._deliver(self.k, a, self.p, project_tree.channel(self.k, self.p), project_tree.mirror(self.k, self.p), head, final, True)
        projects.tests_found(self.k, self.p, True, tree=final)
        return a["id"]

    def on_the_disk(self, folder: Path) -> dict[str, tuple]:
        """Each file of the person's there: what is in it, how it may be used and when it was changed last."""
        return {str(x.relative_to(folder)): (os.readlink(x) if x.is_symlink() else x.read_bytes(), x.lstat().st_mode, x.lstat().st_mtime_ns)
                for x in folder.rglob("*") if (x.is_symlink() or x.is_file()) and ".git" not in x.relative_to(folder).parts}

    def write_config(self, change) -> None:
        file = self.home.kernel / "config.json"
        raw = json.loads(file.read_text())
        change(raw)
        file.write_text(json.dumps(raw))

    def to_bring_in(self) -> list[dict]:
        return own_folder.to_bring_in(self.k)

    def waiting(self) -> list[str]:
        """The Runs whose work is not in the folder yet."""
        return [run for x in self.to_bring_in() for run in x["runs"]]

    def files(self, repo: Path, what: str = "main") -> list[str]:
        return git(repo, "ls-tree", "-r", "--name-only", what).split()

    def history(self, repo: Path, what: str = "main") -> list[str]:
        """Who made each commit there, and its first line. The newest first."""
        return git(repo, "log", "--first-parent", "--format=%cn: %s", what).splitlines()

    def seen(self) -> str:
        """The commit that SIA's copy had in common last with the branch of the folder that it goes by."""
        return self.at(self.copy, own_folder.folder_of(self.k, self.p).seen)

    def as_an_older_sia_left_it(self) -> None:
        """SIA's copy from before it kept which commit the two had in common last, and by which branch of the folder it goes."""
        for ref in git(self.copy, "for-each-ref", "--format=%(refname)", project_tree.SEEN.rstrip("/")).split():
            git(self.copy, "update-ref", "-d", ref)
        git(self.copy, "config", "--unset", project_tree.BRANCH)

    def only_left_out(self, *finished: str) -> list[dict]:
        """What to_bring_in says when nothing waits, and SIA offers the work of these Runs no more."""
        return [{"name": "front", "runs": [], "command": "", "branch": None, "along": [], "stuck": [], "left_out": list(finished), "why": ""}]

    def stuck(self) -> list[tuple[str, list[str]]]:
        """Each Run whose work does not fit the folder any more, and where."""
        return [(x["run"], x["files"]) for there in self.to_bring_in() for x in there["stuck"]]

    def bring(self, *args: str, expect: int = 0, action: str = "bring") -> str:
        r = self.home.sia("project", action, *(args or ("front",)))
        self.assertNotIn("Traceback", r.stdout + r.stderr)
        self.assertEqual(r.returncode, expect, r.stdout + r.stderr)
        return r.stdout.rstrip("\n")

    def leave_out(self, *orders: str, expect: int = 0) -> str:
        return self.bring("front", *orders, expect=expect, action="leave-out")

    def offer(self, *orders: str, expect: int = 0) -> str:
        return self.bring("front", *orders, expect=expect, action="offer")

    def at(self, repo: Path, what: str = "main") -> str:
        return git(repo, "rev-parse", what).strip()

    def take_newer(self) -> str:
        return own_folder.take_newer(self.k, self.p, "a-0009").newer

    def events(self, kind: str) -> list[dict]:
        return [e for e in map(json.loads, (self.home.kernel / "records/events.jsonl").read_text().splitlines()) if e["event"] == kind]


class BothWays(Case):
    def test_an_order_starts_from_what_you_committed_last_and_its_work_comes_home_with_one_command(self):
        work = self.connected({1: impl_writes({"first.txt": "by SIA\n"}), 2: impl_writes({"second.txt": "by SIA too\n"})})
        body = self.home.path / "body.md"
        body.write_text("Acceptance: there is a file.")
        for n in ("1", "2"):
            self.write(work, {f"own-{n}.txt": "mine\n"})
            self.assertEqual(self.home.sia("order", "add", "--project", "front", "--title", f"file {n}", "--body-file", str(body)).returncode, 0)
            self.assertEqual(self.home.sia("approve", n).returncode, 0)
            r = self.home.sia("serve", "--until-idle", timeout=300)
            self.assertNotIn("Traceback", r.stdout + r.stderr)
        first, second = self.home.attempts()
        self.assertEqual([a["status"] for a in (first, second)], ["succeeded", "succeeded"], [first["reason"], second["reason"]])
        self.assertIn("SIA's copy of the project. `sia project bring front` brings it into your own folder.", second["reason"])
        self.assertEqual(git(self.copy, "ls-tree", "--name-only", "main").split(),
                         ["README.md", "app.txt", "first.txt", "own-1.txt", "own-2.txt", "second.txt"])
        self.assertEqual(sorted(p.name for p in work.glob("*.txt")), ["app.txt", "own-1.txt", "own-2.txt"], "nothing came by itself")
        self.assertEqual(self.to_bring_in(), [{"name": "front", "runs": ["a-0001", "a-0002"], "command": "sia project bring front", "branch": None, "along": [], "stuck": [], "left_out": [], "why": ""}])
        self.assertEqual(self.bring(), f"#1 and #2 are in {work} now.")
        self.assertEqual((self.at(work), git(work, "status", "--porcelain")), (self.at(self.copy), ""))
        self.assertEqual((work / "second.txt").read_text(), "by SIA too\n")
        self.assertEqual(self.to_bring_in(), [])
        self.assertEqual(set(git(work, "log", "--format=%cn").splitlines()), {"SIA Kernel", "t"})


class ComingIn(Case):
    """What the person committed, before a Run."""

    def test_newer_commits_come_into_the_copy_with_the_finished_work_on_top(self):
        work = self.connected()
        newest = self.write(work, {"own.txt": "mine\n"})
        self.assertEqual(self.take_newer(), "")
        self.assertEqual(self.at(self.copy), newest)
        run = self.finished({"by-sia.txt": "SIA\n"})
        was, made, newest = self.at(self.copy), self.at(self.copy, f"sia/{run}"), self.write(work, {"own.txt": "mine again\n"})
        self.assertEqual(self.take_newer(), "")
        self.assertEqual((git(self.copy, "log", "-1", "--format=%P %cn", "main").strip(), self.at(self.copy, f"sia/{run}")),
                         (f"{newest} SIA Kernel", self.at(self.copy)))
        self.assertEqual(git(self.copy, "show", "main:own.txt") + git(self.copy, "show", "main:by-sia.txt"), "mine again\nSIA\n")
        git(self.copy, "merge-base", "--is-ancestor", made, f"refs/sia/before/{was}")  # what the Run made first, for `sia changes`
        self.assertEqual([(e["attempt"], e["commit"], e["gone"]) for e in self.events("project_newer_taken")][1:], [("a-0009", newest, 0)])
        self.assertEqual(self.waiting(), [run])
        now = self.at(self.copy)
        self.assertEqual((self.take_newer(), self.at(self.copy)), ("", now), "nothing is new")

    def test_what_you_threw_away_does_not_come_back(self):
        work = self.connected()
        start = self.at(work)
        self.write(work, {"key.txt": "a secret\n"})
        self.take_newer()
        run = self.finished({"by-sia.txt": "SIA\n"})
        git(work, "reset", "-q", "--hard", start)
        self.assertEqual(self.take_newer(), "")
        self.assertEqual(self.files(self.copy), ["README.md", "app.txt", "by-sia.txt"])
        self.assertEqual([e["gone"] for e in self.events("project_newer_taken")], [0, 1])
        self.assertEqual(self.bring(), f"#1 is in {work} now.{UNTESTED}")
        self.assertEqual((self.files(work), self.history(work)[:2]), (["README.md", "app.txt", "by-sia.txt"], ["SIA Kernel: SIA: Order 1 (a-0001)", "t: mine"]))
        self.assertNotIn("key.txt", git(work, "log", "--name-only", "--format=", "main"), "not in its history either")
        git(work, "reset", "-q", "--hard", start)
        self.assertEqual((self.waiting(), self.take_newer(), self.at(self.copy)), ([], "", start), f"{run} was there, and they took it out")

    def test_a_commit_made_anew_takes_the_place_of_its_older_form(self):
        work = self.connected()
        self.write(work, {"key.txt": "a secret\n", "own.txt": "mine\n"})
        self.take_newer()
        self.finished({"by-sia.txt": "SIA\n"})
        (work / "key.txt").unlink()
        git(work, "add", "-A")
        git(work, "commit", "-q", "--amend", "-m", "without it")
        self.assertEqual(self.take_newer(), "")
        self.assertEqual((self.files(self.copy), self.history(self.copy)[1]), (["README.md", "app.txt", "by-sia.txt", "own.txt"], "t: without it"))
        self.assertEqual(self.bring(), f"#1 is in {work} now.{UNTESTED}")
        self.assertEqual(self.at(work), self.at(self.copy))

    def test_a_file_that_you_took_away_stays_away_whoever_merged_what(self):
        """Two histories that were merged both ways have two commits in common, and git can take the older one."""
        work = self.connected(files={"old.txt": "old\n"})
        self.finished({"by-sia.txt": "SIA\n"})
        self.write(work, {"own.txt": "mine\n"})
        self.take_newer()
        self.bring()
        (work / "old.txt").unlink()
        self.write(work, {})
        self.finished({"more.txt": "SIA\n"})
        self.take_newer()
        self.write(work, {"own.txt": "mine again\n"})
        self.assertEqual(self.bring(), f"#2 is in {work} now.{UNTESTED}")
        self.assertEqual(self.files(work), ["README.md", "app.txt", "by-sia.txt", "more.txt", "own.txt"])

    def test_another_history_of_the_same_folder_is_followed_too(self):
        """As after a rebase of everything, or `git filter-repo`."""
        work = self.connected(files={"key.txt": "a secret\n"})
        self.finished({"by-sia.txt": "SIA\n"})
        git(work, "checkout", "-q", "--orphan", "anew")
        git(work, "rm", "-q", "--cached", "key.txt")
        (work / "key.txt").unlink()
        self.write(work, {})
        git(work, "branch", "-q", "-M", "main")
        self.assertEqual(self.take_newer(), "")
        self.assertEqual((self.files(self.copy), self.history(self.copy)), (["README.md", "app.txt", "by-sia.txt"], ["SIA Kernel: SIA: Order 1 (a-0001)", "t: mine"]))

    def test_sia_goes_by_the_branch_that_it_was_connected_with(self):
        work = self.connected()
        git(work, "branch", "-q", "-m", "main", "trunk")
        git(work, "checkout", "-q", "-b", "half-done")
        self.write(work, {"half.txt": "not done yet\n"})
        self.assertEqual(self.take_newer(), f"{work} has no branch main any more, and SIA takes nothing from another one by itself. Switch to the branch that "
                                            f"SIA is to go by, and connect the folder again with `sia project onboard {work}`")
        git(work, "checkout", "-q", "trunk")
        self.write(work, {"own.txt": "mine\n"})
        self.assertIn("- Done: SIA goes by the branch trunk that your folder is on. It went by main before", self.onboard(str(work)))
        self.write(work, {"own.txt": "mine again\n"})
        git(work, "checkout", "-q", "half-done")
        self.assertEqual((self.take_newer(), self.at(self.copy)), ("", self.at(work, "trunk")))
        self.finished({"by-sia.txt": "SIA\n"})
        self.assertIn(f"#1 is in the branch trunk of {work} now.", self.bring())

    def test_you_can_change_between_two_folders_of_a_project_and_back(self):
        work = self.connected()
        clone = self.home.path / "clone"
        git(self.home.path, "clone", "-q", str(work), str(clone))
        self.write(work, {"only-here.txt": "1\n"})
        for folder in (work, clone, work):
            self.onboard(str(folder), "--name", "front", "--same")
            self.assertEqual(self.at(self.copy), self.at(folder), folder)

    def test_a_copy_that_an_older_sia_made_is_followed_from_where_it_stands(self):
        work = self.connected()
        run = self.finished({"by-sia.txt": "SIA\n"})
        self.as_an_older_sia_left_it()
        self.assertEqual((self.waiting(), self.take_newer(), self.seen()), ([run], "", self.at(work)))
        self.as_an_older_sia_left_it()
        self.write(work, {"own.txt": "mine\n"})
        self.assertEqual(self.take_newer(), "")
        self.assertEqual([e["gone"] for e in self.events("project_newer_taken")], [0])
        self.as_an_older_sia_left_it()
        git(work, "reset", "-q", "--hard", "HEAD~1")
        self.assertEqual(self.take_newer(), "")
        self.assertEqual(([e["gone"] for e in self.events("project_newer_taken")][1:], self.files(self.copy)), ([1], ["README.md", "app.txt", "by-sia.txt"]))
        git(work, "branch", "-q", "-m", "master")
        self.as_an_older_sia_left_it()
        self.assertEqual((self.bring(), self.at(work, "master")), (f"#1 is in {work} now.", self.at(self.copy)))

    def test_a_run_goes_on_from_sias_copy_when_the_newer_ones_cannot_come(self):
        work = self.connected(files={"up/a.txt": "a\n"})
        self.finished({"app.txt": B})
        was = self.at(self.copy)
        (work / "link").symlink_to("../elsewhere")
        self.write(work, {})
        self.assertRegex(self.take_newer(), "^SIA cannot work on this project as it is: it has symbolic links .+[(]link[)].+ do this again$")
        moved = work.rename(self.home.path / "moved")
        self.assertEqual(self.take_newer(), f"There is no folder {work} any more. Say where it is now with `sia project folder front <folder>`")
        self.assertIn("It takes your newer commits from there, and `sia project bring front` brings finished work in.", self.folder("front", str(moved)))
        self.assertIn("SIA takes no newer commits from there.", self.folder("front"))
        self.assertIn("SIA does not know which folder is your own of front", self.take_newer())
        empty = self.home.path / "empty"
        git(self.home.path, "init", "-q", str(empty))
        for folder, why in ((empty, f"{empty} has no commit"), (self.home.path / "work/a-0001/impl", "is a folder that SIA works in")):
            folder.mkdir(parents=True, exist_ok=True)
            self.write_config(lambda raw: raw["projects"]["front"].update(folder=str(folder)))
            self.assertIn(why, self.take_newer())
        self.assertEqual((self.at(self.copy), len(self.events("project_newer_left")), self.events("project_newer_taken")), (was, 5, []))

    def test_a_run_that_delivers_in_that_moment_is_taken_into_account(self):
        work, meanwhile, seed = self.connected(), [], project_tree.seed_branch
        self.write(work, {"own.txt": "mine\n"})

        def seeds(*args, **how):
            if not meanwhile:
                meanwhile.append(self.finished({"by-sia.txt": "SIA\n"}))
            seed(*args, **how)

        with mock.patch.object(project_tree, "seed_branch", seeds):
            self.assertEqual(self.take_newer(), "")
        self.assertEqual(git(self.copy, "ls-tree", "--name-only", "main").split(), ["README.md", "app.txt", "by-sia.txt", "own.txt"])
        self.write(work, {"own.txt": "mine again\n"})
        with mock.patch.object(project_tree, "seed_branch", side_effect=project_tree.Moved("It moved.")) as tried:
            self.assertEqual((self.take_newer(), tried.call_count), ("It moved", 3), "the Run starts all the same")

    def test_two_names_that_are_one_on_a_mac_are_not_brought_together(self):
        work = self.connected()
        self.finished({"Notes.txt": "SIA\n"})
        self.write(work, {"notes.txt": "mine\n"})
        self.assertRegex(self.take_newer(), "^SIA cannot work on this project as it is: it has paths that differ only in case .*[(]Notes.txt, notes.txt[)]")
        self.assertIn("(Notes.txt, notes.txt)", self.onboard(str(work), expect=2))
        self.assertIn("(Notes.txt, notes.txt)", self.bring(expect=1))

    def test_a_try_that_failed_says_nothing_of_newer_commits_and_a_pass_stands(self):
        """SIA tests each change on the newest ones before it takes it."""
        work = self.connected()
        projects.tests_found(self.k, self.p, False, "it failed")
        self.write(work, {"own.txt": "mine\n"})
        self.take_newer()
        self.assertEqual([(x["passed"], x["says"]) for x in self.to_pass()], [(None, "")])
        projects.tests_found(self.k, self.p, True)
        self.write(work, {"own.txt": "mine again\n"})
        self.take_newer()
        self.assertEqual((self.to_pass(), self.passed()), ([], ["front"]))

    def test_a_pass_on_files_that_the_branch_never_got_says_nothing_of_it(self):
        """The branch can move while the check of a Run goes on. SIA merges with that and checks again."""
        work = self.connected()
        head, tree = self.made({"1.txt": "SIA\n"})
        a = {"id": "a-0001", "number": 1, "kind": projects.KIND, "history": [], "merge_rounds": landing.MAX_HAND_BACKS, "project": {
            "name": "front", "repo": self.p.repo, "branch": "main", "check": list(self.p.check), "base_commit": head, "candidate_tree": tree}}
        said = iter(["", "They do not pass together."])

        def checks(*_):
            failure = next(said)
            self.write(work, {"own.txt": f"mine {failure}\n"})
            self.take_newer()
            return "finished", failure
        with mock.patch.object(project_flow, "_checks", checks):
            self.assertIsInstance(project_flow._land(self.k, a, self.k.config.checked()), landing.Rejected)
        self.assertEqual([x["passed"] for x in self.to_pass()], [None])


class Tested(Case):
    """The check of a Run saw its change on the commits that SIA knew then. Two changes that fit line by line can still break each other."""

    def untested(self) -> bool:
        return json.loads(self.bring("front", "--json"))["untested"]

    def test_work_that_comes_beside_newer_commits_of_yours_is_said_to_be_untested(self):
        work = self.connected()
        self.finished({"1.txt": "SIA\n"})
        self.assertEqual(self.bring(), f"#1 is in {work} now.", "a Run tested just this")
        self.finished({"2.txt": "SIA\n"})
        self.write(work, {"own.txt": "mine\n"})
        self.assertEqual(self.bring(), f"#2 is in {work} now.{UNTESTED}")
        self.finished({"3.txt": "SIA\n", "app.txt": B})
        self.finished({"4.txt": "SIA\n"})
        self.write(work, {"app.txt": "one\n2\nthree\n"})
        self.assertRegex(self.bring(), rf"^#4 is in {re.escape(str(work))} now\.\n#3 does not fit your folder any more: [^\0]*\n    sia project leave-out front 3{re.escape(UNTESTED)}$")

    def test_a_try_before_it_comes_tests_both_together(self):
        work = self.connected()
        self.finished({"1.txt": "SIA\n"})
        self.write(work, {"own.txt": "mine\n"})
        self.assertEqual(self.home.sia("project", "try", "front").returncode, 0)
        self.assertEqual(self.bring(), f"#1 is in {work} now.")

    def test_a_program_hears_it_too(self):
        work = self.connected()
        self.finished({"1.txt": "SIA\n"})
        self.assertFalse(self.untested())
        self.finished({"2.txt": "SIA\n"})
        self.write(work, {"own.txt": "mine\n"})
        self.assertTrue(self.untested())
        self.assertFalse(self.untested(), "nothing came")

    def test_only_a_pass_on_just_these_files_counts(self):
        self.connected()
        self.finished({"1.txt": "SIA\n"})
        projects.tests_found(self.k, self.p, False, "it failed", tree=project_tree.tree_of(self.copy, "main"))
        self.assertTrue(self.untested(), "a try after the Run did not pass")
        self.finished({"2.txt": "SIA\n"})
        file = self.home.kernel / "state/projects/front/tests.json"
        file.write_text(json.dumps({key: said for key, said in json.loads(file.read_text()).items() if key != "tree"}))
        self.assertEqual(self.passed(), ["front"], "what an older SIA kept is still read")
        self.assertTrue(self.untested(), "it did not keep on what they ran")


class ComingHome(Case):
    """What SIA finished, once the person says so."""

    def test_what_is_there_already_is_not_named(self):
        work = self.connected()
        self.assertEqual(self.to_bring_in(), [])
        self.assertEqual(self.bring(), f"There is nothing to bring in: no finished work waits for {work}.")
        one, two = self.finished({"by-sia.txt": "SIA\n"}), self.finished({"more.txt": "SIA\n"})
        with mock.patch.object(project_tree, "_objects_of", side_effect=AssertionError("SIA's copy alone knows it, and `sia status` looks often")):
            self.assertEqual(self.waiting(), [one, two])
        git(work, "fetch", "-q", str(self.copy), "main")
        for how in (("merge", "-q", "--squash", "FETCH_HEAD"), ("merge", "-q", "FETCH_HEAD")):
            with self.subTest(how):
                git(work, *how)
                if "--squash" in how:
                    git(work, "commit", "-q", "-m", "as one commit of mine")
                self.assertEqual(self.to_bring_in(), [])
                self.assertIn("nothing to bring in", self.bring())
            git(work, "reset", "-q", "--hard", "HEAD~1") if "--squash" in how else None

    def test_what_you_took_over_in_a_commit_of_your_own_is_there_too(self):
        work = self.connected()
        self.finished({"by-sia.txt": "SIA\n"})
        rest = self.finished({"more.txt": "SIA\n"})
        self.write(work, {"by-sia.txt": "SIA\n", "own.txt": "mine\n"})
        self.assertEqual(self.waiting(), [rest])
        self.assertEqual(self.bring(), f"#2 is in {work} now.{UNTESTED}")
        self.assertEqual(self.history(work)[:2], ["SIA Kernel: SIA: Order 2 (a-0002)", "t: mine"])

    def test_what_came_in_before_git_had_to_stop_is_taken_back(self):
        """As when a disk gets full, or in a folder that a container made."""
        work = self.connected(files={"shut/a.txt": "a\n", "away.txt": "old\n"})
        self.finished({"app.txt": B, "new/one.txt": "SIA\n", "shut/a.txt": "SIA\n", "away.txt": None})
        was, before = self.at(work), self.on_the_disk(work)
        (work / "shut").chmod(0o555)
        try:
            said = self.bring(expect=1)
        finally:
            (work / "shut").chmod(0o755)
        self.assertRegex(said, r"^Nothing changed in your folder\. git says: .*shut/a\.txt.*\. SIA took back what had come by then\. "
                               r"Once that is put right, do this again\.$")
        self.assertEqual((self.on_the_disk(work), (work / "new").exists(), self.at(work), git(work, "status", "--porcelain")), (before, False, was, ""))
        self.assertEqual(self.bring(), f"#1 is in {work} now.")
        self.assertEqual((self.at(work), git(work, "status", "--porcelain"), (work / "shut/a.txt").read_text()), (self.at(self.copy), "", "SIA\n"))

    def test_a_file_that_you_deleted_does_not_come_back(self):
        work = self.connected(files={"other.txt": "mine\n"})
        self.finished({"app.txt": B})
        (work / "app.txt").unlink()
        (work / "other.txt").unlink()
        said = self.bring(expect=1)
        self.assertEqual(said, f"Nothing changed in your folder. SIA changed app.txt, which your last commit has and your folder has no more. Commit that it is "
                               f"gone, or get it back with `git -C {work} checkout HEAD -- <file>`, and do this again.")
        self.assertFalse((work / "app.txt").exists())
        git(work, "rm", "-q", "app.txt")
        self.assertEqual(self.bring(expect=1), said, "also when git knows already that it is to go")
        git(work, "checkout", "HEAD", "--", "app.txt")
        self.bring()
        self.assertEqual(((work / "app.txt").read_text(), (work / "other.txt").exists()), (B, False), "SIA changed only the one")

    def test_a_file_that_git_ignores_is_not_overwritten(self):
        """Such as settings that a person keeps out of git: nobody else has them."""
        work = self.connected(files={".gitignore": "settings.txt\n"})
        self.finished({"settings.txt": "SIA\n", ".gitignore": ""})
        (work / "settings.txt").write_text("the only copy\n")
        was = self.at(work)
        self.assertEqual(self.bring(expect=1), "Nothing changed in your folder. settings.txt of yours is in no commit, and SIA's work puts a file of its own there. "
                                               "Move it or rename it, and do this again.")
        self.assertEqual(((work / "settings.txt").read_text(), self.at(work)), ("the only copy\n", was))

    def test_while_a_rebase_stands_still_nothing_comes(self):
        """At its end git writes the branch, and what came meanwhile would be gone."""
        work = self.connected()
        self.write(work, {"app.txt": "one\n2\nthree\n"})
        git(work, "branch", "-q", "other", "HEAD~1")
        tree = self.home.path / "a worktree"
        git(work, "worktree", "add", "-q", str(tree), "other")
        self.write(tree, {"app.txt": "one\nzwei\nthree\n"})
        self.finished({"by-sia.txt": "SIA\n"})
        for folder in (work, tree):
            with self.subTest(folder.name):
                git(work, "checkout", "-q", "main" if folder == work else "--detach")
                git(folder, "checkout", "-q", "main") if folder == tree else None
                was = self.at(work, "main")
                self.assertNotEqual(subprocess.run(["git", "-C", str(folder), "rebase", "-q", "other"], capture_output=True).returncode, 0)
                self.assertEqual(self.bring(expect=1), f"Nothing changed in your folder. A rebase of your main is not over. Go on with `git rebase --continue` in {folder}, "
                                                       "or end it there with `git rebase --abort`, and do this again.")
                self.assertEqual(self.at(work, "main"), was)
                git(folder, "rebase", "--abort")
        self.assertNotEqual(subprocess.run(["git", "-C", str(tree), "rebase", "-q", "other"], capture_output=True).returncode, 0)
        shutil.rmtree(tree)
        said = self.bring(expect=1)
        self.assertIn(f"Your branch main is open in the git worktree {tree}, and that is not there now", said, "nobody can go on with that rebase there")
        subprocess.run(["sh", "-c", said.splitlines()[-1]], check=True, capture_output=True)
        self.assertIn("#1 is in the branch main of", self.bring())

    def test_nor_while_main_is_in_a_stack_that_is_being_rebased(self):
        work = self.connected()
        self.finished({"by-sia.txt": "SIA\n"})
        git(work, "branch", "-q", "other")
        self.write(work, {"app.txt": "one\n2\nthree\n"})
        git(work, "checkout", "-q", "-b", "top")
        self.write(work, {"top.txt": "mine\n"})
        git(work, "checkout", "-q", "other")
        self.write(work, {"app.txt": "one\nzwei\nthree\n"})
        git(work, "checkout", "-q", "top")
        if subprocess.run(["git", "-C", str(work), "rebase", "-q", "--update-refs", "other"], capture_output=True, text=True).stderr.startswith("error: unknown option"):
            self.skipTest("this git has no --update-refs")
        self.assertIn(f"A rebase of your main is not over. Go on with `git rebase --continue` in {work}", self.bring(expect=1))
        git(work, "rebase", "--abort")
        self.assertIn("#1 is in the branch main of", self.bring())

    def test_changes_that_are_not_committed_stay_and_only_one_in_the_same_file_is_in_the_way(self):
        work = self.connected(files={"other.txt": "as it was\n"})
        self.finished({"app.txt": B})
        (work / "other.txt").write_text("not committed\n")
        (work / "app.txt").write_text("not committed either\n")
        git(work, "config", "merge.autostash", "true")
        before = self.on_disk(work / "app.txt"), self.at(work)
        said = self.bring(expect=1)
        self.assertEqual(said, "Nothing changed in your folder. SIA's work touches app.txt, and what you changed there is in no commit yet. Commit that, and do this again.")
        self.assertEqual((self.on_disk(work / "app.txt"), self.at(work)), before)
        self.assertEqual(len(self.to_bring_in()), 1)
        git(work, "checkout", "-q", "app.txt")
        self.bring()
        self.assertEqual(((work / "app.txt").read_text(), (work / "other.txt").read_text()), (B, "not committed\n"))

    def test_where_both_went_on_the_folder_only_goes_forward(self):
        work = self.connected()
        run, mine = self.finished({"by-sia.txt": "SIA\n"}), self.write(work, {"own.txt": "mine\n"})
        was = self.at(self.copy)
        self.assertEqual(self.to_bring_in(), [{"name": "front", "runs": [run], "command": "sia project bring front", "branch": None, "along": [], "stuck": [], "left_out": [], "why": ""}])
        self.assertEqual(self.at(self.copy), was, "looking changes nothing")
        self.bring()
        self.assertEqual((self.at(work), self.at(work, "HEAD^")), (self.at(self.copy), mine))
        self.assertEqual(sorted(p.name for p in work.glob("*.txt")), ["app.txt", "by-sia.txt", "own.txt"])
        self.assertEqual([(e["project"], e["commit"]) for e in self.events("project_brought_in")], [("front", self.at(work))])

    def test_a_clone_without_the_older_commits_or_their_files_gets_it_too(self):
        for how in ("--depth=1", "--filter=blob:none"):
            with self.subTest(how):
                self.setUp()
                clone = self.connected(clone=how)
                self.write(clone, {"own.txt": "mine\n"})
                self.finished({"by-sia.txt": "SIA\n"})
                self.bring()
                self.assertEqual((self.at(clone), sorted(p.name for p in clone.glob("*.txt"))), (self.at(self.copy), ["app.txt", "by-sia.txt", "own.txt"]))

    def test_it_goes_into_that_folder_from_wherever_it_is_called(self):
        """Such as from a git alias or a hook, where git says to every program which repository it is in."""
        work = self.connected()
        self.finished({"by-sia.txt": "SIA\n"})
        with mock.patch.dict(os.environ, GIT_DIR=str(self.home.path / "nowhere"), GIT_WORK_TREE=str(self.home.path)):
            self.assertEqual(own_folder.command(self.k, "bring", "front", False, ()), (0, f"#1 is in {work} now."))


class Offered(Case):
    """What SIA goes on offering of its finished work, and what no more: it does not fit any more, or the person left it out, or took it out of the folder."""

    def test_work_that_does_not_fit_any_more_is_set_aside_until_you_leave_it_out(self):
        work = self.connected()
        run = self.finished({"app.txt": B})
        mine = self.write(work, {"app.txt": "one\n2\nthree\n"})
        self.assertEqual(self.to_bring_in(), [{"name": "front", "runs": [], "command": "", "branch": None, "along": [], "left_out": [], "why": "", "stuck": [
            {"run": run, "files": ["app.txt"], "builds_on": [], "command": "sia project leave-out front 1"}]}])
        before = self.on_disk(work)
        fact = "#1 does not fit your folder any more: app.txt is not there now as it was when SIA changed it"
        said = (f"{fact}. `sia changes 1` shows what SIA did. Take over by hand what you want of it, or ask SIA for it anew. Then leave it out:\n"
                "    sia project leave-out front 1")
        self.assertEqual(self.bring(expect=1), f"Nothing changed in your folder.\n{said}")
        self.assertIn(f"- Note: {fact}. SIA goes on without it. {said.removeprefix(fact + '. ')}\n", self.onboard(str(work)))
        self.assertEqual((self.take_newer(), self.at(self.copy), self.stuck()), ("", mine, [(run, ["app.txt"])]), "SIA goes on from what you have")
        self.assertEqual(self.on_disk(work), before)
        more = self.finished({"more.txt": "SIA\n"})
        self.assertEqual((self.waiting(), self.stuck()), ([more], [(run, ["app.txt"])]))
        self.assertEqual(self.bring(), f"#2 is in {work} now.\n{said}")
        way_back = "To have SIA offer #1 again:\n    sia project offer front 1"
        self.assertEqual(self.leave_out("1"), f"#1 is left out. SIA does not offer it any more. {way_back}")
        self.assertEqual((self.to_bring_in(), self.events("project_left_out")[0]["runs"]), (self.only_left_out(run), [run]))
        self.assertEqual(self.leave_out("1"), f"#1 is left out. SIA does not offer it any more. {way_back}", "it stays that")
        self.assertEqual(self.bring(), f"There is nothing to bring in: no finished work waits for {work}. #1 is not there, as you left it out, or changed or removed "
                                       f"there what it made. {way_back}")
        self.assertIn("+TWO\n", self.home.sia("changes", "1").stdout, "it can be read all the same")
        self.assertEqual(self.offer("1", expect=1), said, "it never came, so nothing of it was changed there")

    def test_work_that_was_set_aside_comes_when_it_fits_again(self):
        work = self.connected()
        run = self.finished({"app.txt": B})
        self.write(work, {"app.txt": "one\n2\nthree\n"})
        self.take_newer()
        self.assertEqual((self.waiting(), self.stuck()), ([], [(run, ["app.txt"])]))
        self.write(work, {"app.txt": A, "own.txt": "mine\n"})
        self.assertEqual((self.waiting(), self.stuck()), ([run], []))
        self.assertEqual(self.bring(), f"#1 is in {work} now.{UNTESTED}")
        self.assertEqual(((work / "app.txt").read_text(), self.to_bring_in()), (B, []))

    def test_work_that_does_not_fit_holds_up_no_other(self):
        work = self.connected()
        first, second = self.finished({"app.txt": None}), self.finished({"more.txt": "SIA\n"})
        third = self.finished({"more.txt": "SIA\nand more\n"})
        self.write(work, {"app.txt": B})
        self.assertEqual((self.waiting(), self.stuck()), ([second, third], [(first, ["app.txt"])]))
        self.assertIn(f"#2 and #3 are in {work} now.\n#1 does not fit your folder any more: app.txt is not there now", self.bring())
        self.assertEqual(self.files(work), ["README.md", "app.txt", "more.txt"])
        self.assertEqual((self.at(work), self.stuck()), (self.at(self.copy), [(first, ["app.txt"])]))

    def test_work_that_changes_what_does_not_fit_does_not_fit_either(self):
        work = self.connected()
        first, second = self.finished({"names.txt": "one name\n", "app.txt": B}), self.finished({"names.txt": "another name\n"})
        self.write(work, {"app.txt": "one\n2\nthree\n"})
        self.assertEqual((self.waiting(), self.stuck()), ([], [(first, ["app.txt"]), (second, ["names.txt"])]))
        said = self.bring(expect=1)
        self.assertIn(". `sia changes 1` and `sia changes 2` show what SIA did. Take over by hand what you want of them, or ask SIA for them anew", said)
        self.assertTrue(said.endswith("\n    sia project leave-out front 1 2"), said)

    def test_what_you_left_out_is_offered_again_when_you_say_so(self):
        work = self.connected()
        first, second, third = self.finished({"by-sia.txt": "SIA\n"}), self.finished({"app.txt": B}), self.finished({"third.txt": "SIA\n"})
        self.write(work, {"app.txt": "one\n2\nthree\n"})
        self.assertEqual(self.leave_out("1", "9", expect=1), "Nothing was left out. SIA finished no Order 9 for front.")
        self.assertEqual(self.waiting(), [first, third])
        self.assertEqual(self.leave_out("1", "2"), "#1 and #2 are left out. SIA does not offer them any more. To have SIA offer #1 and #2 again:\n    sia project offer front 1 2")
        self.assertEqual((self.waiting(), self.to_bring_in()[0]["left_out"]), ([third], [first, second]))
        self.assertEqual(self.offer("1", "9", expect=1), "Nothing is offered again. SIA finished no Order 9 for front.")
        waits, before = "waits for you again. To bring in what waits:\n    sia project bring front", self.at(work)
        self.assertEqual(self.offer("3"), f"#3 {waits}", "it waited all the time")
        self.assertEqual(self.offer("1"), f"#1 {waits}")
        self.assertEqual((self.waiting(), self.to_bring_in()[0]["left_out"], self.at(work)), ([third, first], [second], before), "your folder stays as it is")
        self.bring()
        self.assertEqual(self.offer("3"), "#3 is in the last commit of your branch main already.")
        self.assertIn("#2 does not fit your folder any more: app.txt is not there now as it was when SIA changed it. `sia changes 2` shows", self.offer("2", expect=1))
        self.assertEqual((self.stuck(), self.to_bring_in()[0]["left_out"]), ([(second, ["app.txt"])], []), "it is offered as what it was")
        self.write(work, {"app.txt": A})
        self.assertEqual(self.waiting(), [second], "from then on it is as before")
        for known in (False, True):  # whether SIA has seen meanwhile that it is gone
            self.bring()
            git(work, "reset", "-q", "--hard", "HEAD~1")
            self.assertEqual(self.to_bring_in(), self.only_left_out(second), "you took it out yourself")
            self.take_newer() if known else None
            self.offer("2")
            self.assertEqual(self.waiting(), [second])

    def test_what_a_commit_of_yours_took_out_is_offered_again_when_you_say_so(self):
        work = self.connected()
        first, second = self.finished({"app.txt": B}), self.finished({"by-sia.txt": "SIA\n"})
        self.bring()
        git(work, "revert", "--no-edit", "HEAD~1")
        git(work, "rm", "-q", "by-sia.txt")
        git(work, "commit", "-q", "-m", "without it")
        self.assertEqual(self.to_bring_in(), [], "SIA does not offer it by itself")
        waits = self.finished({"more.txt": "SIA\n"})
        self.assertEqual(self.offer("1", "2"), "#1 and #2 wait for you again. To bring in what waits:\n    sia project bring front")
        self.assertEqual(self.waiting(), [waits, first, second])
        self.assertEqual(self.bring(), f"#3, #1 and #2 are in {work} now.")
        self.assertEqual(((work / "app.txt").read_text(), self.files(work), self.to_bring_in()), (B, ["README.md", "app.txt", "by-sia.txt", "more.txt"], []))
        self.write(work, {"app.txt": "one\n2\nthree\n"})
        git(work, "revert", "--no-edit", "HEAD~1")
        self.assertEqual(self.offer("1", "2", expect=1), "#2 waits for you again. #1 came into your folder before, and app.txt was changed there since. "
                         "`sia changes 1` shows what SIA did. Take over by hand what you want of it, or ask SIA for it anew. To bring in what waits:\n    sia project bring front")
        self.assertEqual((self.waiting(), self.stuck()), ([second], []), "what did come once is not kept as work that waits")
        self.finished({"README.md": "SIA\n"})
        self.write(work, {"README.md": "mine\n"})
        said = self.offer("1", "4", expect=1)
        self.assertIn("#1 came into your folder before, and app.txt was changed there since. ", said)
        self.assertIn("\n#4 does not fit your folder any more: README.md ", said)
        self.assertNotIn("#4 came", said)

    def test_what_another_one_that_waits_made_too_is_not_in_your_folder_before_that_one_is(self):
        """As when an Order that does not fit any more is asked for again: SIA then makes the same from the files as they are now."""
        work = self.connected()
        old = self.finished({"app.txt": B})
        self.write(work, {"app.txt": "one\n2\nthree\n"})
        self.take_newer()
        new = self.finished({"app.txt": B})

        def stands():
            return tuple(self.to_bring_in()[0][what] for what in ("runs", "along", "stuck", "left_out"))
        self.assertEqual(stands(), ([new], [old], [], []))
        self.write(work, {"own.txt": "mine\n"})
        self.assertEqual(stands(), ([new], [old], [], []))
        self.take_newer()
        self.assertEqual(stands(), ([new], [old], [], []), "nor is it forgotten when SIA's copy goes on")
        self.leave_out("2")
        self.assertEqual((self.waiting(), self.stuck()), ([], [(old, ["app.txt"])]), "without the new one the old one does not fit")
        self.offer("2")
        self.assertEqual(stands(), ([new], [old], [], []))
        self.leave_out("1")
        self.assertEqual(stands(), ([new], [], [], [old]))
        self.assertIn("#1 waits for you again", self.offer("1"))
        self.assertRegex(self.home.sia("status").stdout, r"\n  sia project bring front +#2, #1\n")
        self.assertEqual(self.bring(), f"#2 is in {work} now. With that, #1 is there too, as its change is the same.{UNTESTED}")
        self.assertEqual(((work / "app.txt").read_text(), self.to_bring_in()), (B, []))
        self.take_newer()
        self.write(work, {"app.txt": "one\n3\nthree\n"})
        self.assertEqual(self.to_bring_in(), [], "it came, and is not set aside any more")

    def test_taking_the_project_off_names_all_of_its_finished_work_that_is_not_there(self):
        work = self.connected()
        self.finished({"app.txt": B})
        self.write(work, {"app.txt": "one\n2\nthree\n"})
        self.take_newer()
        self.finished({"app.txt": B}), self.finished({"README.md": "SIA\n"})
        self.write(work, {"README.md": "mine\n"})
        [seen] = self.to_bring_in()
        self.assertEqual([len(seen[what]) for what in ("runs", "along", "stuck")], [1, 1, 1])
        self.assertIn("\n#2, #1 and #3 are finished, and not in your folder. ", self.home.sia("project", "remove", "front").stdout)

    def test_leaving_one_out_says_which_ones_were_made_on_it(self):
        work = self.connected()
        first, second, third = (self.finished({"x.txt": "".join(f"{n}\n" for n in range(more))}) for more in (1, 2, 3))
        other, last = self.finished({"y.txt": "SIA\n"}), self.finished({"z.txt": "SIA\n"})

        def under() -> dict[str, list[str]]:
            return {x["run"]: x["builds_on"] for x in self.to_bring_in()[0]["stuck"]}
        self.assertEqual(self.leave_out("2", "4"), "#2 and #4 are left out. SIA does not offer them any more. #3 builds on #2, which is not in your folder, and does "
                         "not fit without it. To have SIA offer #2 and #4 again:\n    sia project offer front 2 4")
        self.assertEqual((self.waiting(), under()), ([first, last], {third: [second]}))
        self.assertNotIn("#3", self.leave_out("5"), "nothing was made on that one")
        self.offer("5")
        self.leave_out("1")
        self.assertEqual((self.waiting(), under()), ([last], {third: [first, second]}))
        fact = "#3 builds on #1 and #2, which are not in your folder, and does not fit without them"
        self.assertEqual(self.bring(), f"#5 is in {work} now.\n{fact}. `sia project offer front 1 2` has SIA offer #1 and #2 again. `sia changes 3` shows what SIA did. "
                         "Take over by hand what you want of it, or ask SIA for it anew. Then leave it out:\n    sia project leave-out front 3" + UNTESTED)
        self.assertIn("sia project leave-out front 3 #3 “Order 3” builds on #1 and #2, which are not in your folder. This leaves it out, and `sia changes 3` shows it ",
                      " ".join(self.home.sia("status").stdout.split()))
        self.assertEqual(self.offer("1", "2"), "#1 and #2 wait for you again. To bring in what waits:\n    sia project bring front")
        self.assertEqual((self.at(self.copy, f"refs/heads/sia/{third}"), self.waiting(), under()), (self.at(self.copy), [first, second, third], {}))
        self.leave_out("1", "2")
        self.write(work, {"x.txt": "mine\n"})
        self.assertEqual(under(), {third: []}, "it would not fit with them either")

    def test_one_that_is_named_twice_or_came_back_is_settled_all_the_same(self):
        work = self.connected()
        run = self.finished({"by-sia.txt": "SIA\n"})
        self.assertTrue(self.leave_out("1", "1").startswith("#1 is left out. "))
        self.assertEqual(self.offer("1", "1", run), "#1 waits for you again. To bring in what waits:\n    sia project bring front")
        self.bring()
        with_it = self.at(work)
        git(work, "reset", "-q", "--hard", "HEAD~1")
        self.bring()
        self.assertEqual(self.to_bring_in(), self.only_left_out(run))
        git(work, "reset", "-q", "--hard", with_it)
        self.assertEqual(self.offer("1"), "#1 is in the last commit of your branch main already.")
        self.assertEqual(self.to_bring_in(), [])

    def test_a_failed_try_says_all_the_same_what_does_not_fit(self):
        work = self.connected()
        first, second, third = self.finished({"app.txt": B}), self.finished({"by-sia.txt": "SIA\n"}), self.finished({"README.md": "by SIA\n"})
        self.write(work, {"app.txt": "one\n2\nthree\n", "README.md": "mine\n"})
        (work / "by-sia.txt").write_text("not committed\n")
        why = ("Nothing changed in your folder. by-sia.txt of yours is in no commit, and SIA's work puts a file of its own there. Move it or rename it, and do this "
               "again.")
        self.leave_out("1")
        said = self.bring(expect=1)
        self.assertTrue(said.startswith(f"{why}\n#3 does not fit your folder any more: README.md is not there now"), said)
        self.assertEqual((self.waiting(), self.stuck(), self.to_bring_in()[0]["left_out"]), ([second], [(third, ["README.md"])], [first]))
        told = json.loads(self.bring("front", "--json", expect=1))
        self.assertEqual((told["brought"], told["says"], told["runs"], [x["run"] for x in told["stuck"]]), (False, why, [], [third]))

    def test_a_file_of_yours_that_is_in_the_way_of_one_does_not_hold_up_the_others_for_good(self):
        work = self.connected(files={"notes/a.txt": "a\n"})
        self.finished({"app": "SIA\n"}), self.finished({"notes/a.txt": None, "notes": "one file\n"})
        third = self.finished({"app.txt": B})
        (work / "notes/own.txt").write_text("mine\n")
        said = "notes/own.txt of yours is in no commit, and SIA's work puts a file of its own there. Move it or rename it, and do this again."
        self.assertEqual(self.bring(expect=1), f"Nothing changed in your folder. {said} Without #2 the others can come in. To leave it out:\n    sia project leave-out front 2")
        (work / "notes/own.txt").unlink()
        (work / "app.txt").write_text("not committed\n")
        self.assertIn(". Commit that, and do this again. Without #3 the others can come in. To leave it out:\n    sia project leave-out front 3", self.bring(expect=1))
        (work / "app.txt").unlink()
        told = json.loads(self.bring("front", "--json", expect=1))
        self.assertIn("SIA changed app.txt, which your last commit has and your folder has no more. ", told["says"])
        self.assertTrue(told["says"].endswith(" and do this again. Without #3 the others can come in."), told["says"])
        self.leave_out("3")
        self.assertEqual(self.bring(), f"#1 and #2 are in {work} now.{UNTESTED}")
        git(work, "checkout", "-q", "HEAD", "--", "app.txt")
        self.offer("3")
        (work / "app.txt").write_text("not committed\n")
        self.assertTrue(self.bring(expect=1).endswith("Commit that, and do this again."), "it is the only one")
        self.assertEqual(self.waiting(), [third])

    def test_you_can_leave_out_work_that_would_fit_too(self):
        work = self.connected()
        start, first, second = self.at(work), self.finished({"by-sia.txt": "SIA\n"}), self.finished({"more.txt": "SIA\n"})
        self.leave_out(first)
        self.assertEqual((self.at(work), self.waiting()), (start, [second]), "the other one still waits")
        self.leave_out("2")
        self.assertEqual((self.at(work), self.at(self.copy), self.to_bring_in()), (start, start, self.only_left_out(first, second)))
        for n, status, project in ((3, "failed", "front"), (4, "succeeded", "another")):
            self.k.runs.save({**self.k.runs.get(first), "id": f"a-{n:04d}", "number": n, "status": status, "item": {"number": n}, "project": {"name": project}})
        for said in ("3", "a-0004", "4", "a-0009", "nonsense"):
            self.assertIn(f"SIA finished no Order {said} for front", self.leave_out("1", said, expect=1))
        self.assertEqual(len(self.events("project_left_out")), 2)
        self.write(work, {"own.txt": "mine\n"})
        self.take_newer()
        self.assertEqual(self.to_bring_in(), self.only_left_out(first, second), "nor does it come back when the folder moves")

    def test_one_is_left_out_while_another_does_not_fit_either(self):
        work = self.connected()
        first, second = self.finished({"app.txt": B}), self.finished({"more.txt": "SIA\n"})
        self.write(work, {"app.txt": "one\n2\nthree\n", "more.txt": "mine\n"})
        self.assertEqual(self.stuck(), [(first, ["app.txt"]), (second, ["more.txt"])])
        self.leave_out("1")
        self.assertEqual((self.at(work), self.stuck()), (self.at(self.copy), [(second, ["more.txt"])]))

    def test_what_is_in_your_folder_is_not_left_out(self):
        work = self.connected()
        first, second = self.finished({"by-sia.txt": "SIA\n"}), self.finished({"more.txt": "SIA\n"})
        git(work, "fetch", "-q", str(self.copy), f"refs/heads/sia/{first}")
        git(work, "merge", "-q", "--ff-only", "FETCH_HEAD")
        self.assertEqual(self.leave_out("1", expect=1), "#1 has come into your folder before.")
        self.assertEqual((self.waiting(), self.events("project_left_out")), ([second], []))
        self.bring()
        with_both = self.at(work)
        git(work, "reset", "-q", "--hard", f"{with_both}~2")
        self.take_newer()
        self.assertEqual(self.to_bring_in(), self.only_left_out(first, second), "you threw both away")
        third = self.finished({"third.txt": "SIA\n"})
        git(work, "reset", "-q", "--hard", with_both)
        self.assertEqual([(x["runs"], x["left_out"]) for x in self.to_bring_in()], [([third], [])], "and took them back")

    def test_what_you_threw_away_does_not_come_back_with_work_that_was_made_on_it(self):
        work = self.connected()
        start = self.at(work)
        self.write(work, {"key.txt": "a secret\n"})
        self.take_newer()
        run = self.finished({"key.txt": "a secret\nand a line of SIA\n", "by-sia.txt": "SIA\n"})
        git(work, "reset", "-q", "--hard", start)
        self.assertEqual((self.take_newer(), self.at(self.copy), self.stuck()), ("", start, [(run, ["key.txt"])]))
        said = self.bring(expect=1)
        self.assertIn("key.txt is not there now as it was when SIA changed it", said)
        self.assertNotIn("git ", said, "no command is offered that would bring it back")
        self.leave_out("1")
        self.assertEqual((self.at(work), self.at(self.copy), self.to_bring_in()), (start, start, self.only_left_out(run)))

    def test_an_older_state_of_a_project_whose_folder_is_away_is_asked_about_with_what_it_lacks(self):
        work = self.connected()
        older = self.home.path / "older" / "front"
        git(self.home.path, "clone", "-q", str(work), str(older))
        run = self.finished({"by-sia.txt": "SIA\n"})
        self.bring()
        self.write(work, {"mine.txt": "mine\n"})
        self.take_newer()
        work.rename(self.home.path / "unplugged")
        before = self.at(self.copy)
        said = self.onboard(str(older), expect=2)
        self.assertIn(f"The folder of that project, {work}, is not there now, and this one lacks 1 commit that it had. If it is the same project", said)
        self.assertEqual(self.at(self.copy), before)
        self.onboard(str(older), "--same")
        self.assertEqual([x["runs"] for x in self.to_bring_in()], [[run]], "this folder never had it")
        self.bring()
        self.assertEqual(((older / "by-sia.txt").read_text(), (older / "mine.txt").exists()), ("SIA\n", False))

    def test_what_you_changed_or_removed_after_it_came_is_not_said_to_be_there(self):
        work = self.connected()
        gone, amended, there = self.finished({"gone.txt": "SIA\n"}), self.finished({"amended.txt": "SIA\n"}), self.finished({"there.txt": "SIA\n"})
        self.bring()
        self.assertEqual(self.to_bring_in(), [])
        whole = self.at(work)
        git(work, "reset", "-q", "--hard", "HEAD~3")
        self.assertEqual(self.to_bring_in(), self.only_left_out(gone, amended, there), "seen at once")
        for run, more in ((amended, {"amended.txt": "SIA and me\n"}), (there, {})):
            git(work, "cherry-pick", self.at(self.copy, f"refs/heads/sia/{run}"))
            for name, text in more.items():
                (work / name).write_text(text)
            git(work, "commit", "-q", "-a", "--amend", "-m", "in my own words")
        self.assertIn("It had 3 commits that are not there any more", self.onboard(str(work), "--dry-run"))
        self.take_newer()
        self.assertEqual(self.to_bring_in(), self.only_left_out(gone, amended))
        git(work, "reset", "-q", "--hard", whole)
        self.take_newer()
        self.assertEqual(self.to_bring_in(), [], "all of it is there again")

    def test_what_you_only_wrote_anew_after_it_came_is_there(self):
        work = self.connected()
        start = self.at(work)
        self.finished({"app.txt": B}), self.finished({"app.txt": "one\nTWO!\nthree\n"}), self.finished({"more.txt": "SIA\n"})
        self.bring()
        git(work, "reset", "-q", "--soft", start)
        git(work, "commit", "-q", "-m", "as one commit of mine")
        self.write(work, {"own.txt": "mine\n"})
        self.take_newer()
        self.assertEqual((self.at(self.copy), self.to_bring_in()), (self.at(work), []))

    def test_a_history_that_you_wrote_anew_from_its_first_commit_is_followed(self):
        work = self.connected()
        gone, _ = self.finished({"gone.txt": "SIA\n"}), self.finished({"there.txt": "SIA\n"})
        self.bring()
        git(work, "checkout", "-q", "--orphan", "anew")
        git(work, "rm", "-q", "-f", "gone.txt")
        git(work, "commit", "-q", "-m", "all of it, as one")
        git(work, "branch", "-M", "main")
        self.take_newer()
        self.assertEqual((self.at(self.copy), self.to_bring_in()), (self.at(work), self.only_left_out(gone)))


class InTheFolder(Case):
    """Where finished work goes, and what the person has there."""

    def test_a_file_that_sia_took_away_while_you_changed_it_stays(self):
        """Of such a file git keeps yours, so what it makes of both is the folder as it is."""
        work = self.connected(files={"old.txt": A})
        run = self.finished({"old.txt": None})
        self.write(work, {"old.txt": B})
        self.assertEqual((self.waiting(), self.stuck()), ([], [(run, ["old.txt"])]))
        self.assertIn("#1 does not fit your folder any more: old.txt is not there now as it was", self.bring(expect=1))

    def test_two_orders_of_one_place_that_you_made_one_commit_of_are_there(self):
        work = self.connected()
        self.finished({"app.txt": B}), self.finished({"app.txt": "one\nTWO!\nthree\n"})
        self.write(work, {"app.txt": "one\nTWO!\nthree\n", "own.txt": "mine\n"})
        self.assertEqual(self.to_bring_in(), [])
        self.assertEqual((self.take_newer(), self.at(self.copy)), ("", self.at(work)))

    def test_a_clone_and_another_branch_wait_for_what_they_never_had(self):
        work = self.connected()
        clone = self.home.path / "a clone"
        git(self.home.path, "clone", "-q", str(work), str(clone))
        self.write(work, {"key.txt": "a secret\n"})
        self.take_newer()
        run = self.finished({"by-sia.txt": "SIA\n"})
        git(work, "reset", "-q", "--hard", "HEAD~1")
        self.bring()
        self.assertEqual(self.to_bring_in(), [])
        self.onboard(str(clone), "--name", "front", "--same")
        self.assertEqual(self.waiting(), [run])
        self.assertEqual(self.bring(), f"#1 is in {clone} now.{UNTESTED}")
        self.assertEqual(self.files(clone), ["README.md", "app.txt", "by-sia.txt"])
        self.onboard(str(work), "--name", "front", "--same")
        self.assertEqual(self.to_bring_in(), [])
        waits = self.finished({"more.txt": "SIA\n"})
        git(work, "checkout", "-q", "-b", "idea", "HEAD~1")
        said = self.onboard(str(work), "--branch", "idea")
        self.assertIn("- Note: #2 is finished, and not in your folder. SIA keeps that work for the branch main. To bring it in, connect the folder "
                      "with main again\n", said)
        self.assertEqual(self.to_bring_in(), [])
        self.assertNotIn("SIA keeps that work", self.onboard(str(work), "--branch", "main"))
        self.assertEqual(self.waiting(), [waits])

    def test_a_partial_clone_that_lacks_files_of_your_newer_commits_says_how_to_get_them(self):
        work = self.connected(files={"app.txt": A * 3}, clone="--filter=blob:none")
        theirs = self.home.path / "far away"
        self.write(theirs, {"app.txt": B + A * 2})
        theirs.rename(work.parent / "origin")
        git(work, "remote", "set-url", "origin", f"file://{work.parent / 'origin'}")
        git(work, "checkout", "-q", "-b", "idea")
        git(work, "fetch", "-q", "origin", "main:main")
        self.finished({"app.txt": A * 2 + B})
        said = self.bring(expect=1)
        self.assertRegex(said, rf"^Nothing changed in your folder\. {work} is a partial clone without some files of its last commits\. Fetch them with `git ")
        self.assertIn("is a partial clone without", self.take_newer())
        subprocess.run(shlex.split(said.split("`")[1]), check=True, capture_output=True)
        self.assertIn(f"#1 is in the branch main of {work} now", self.bring())
        self.assertEqual(git(work, "show", "main:app.txt"), B + A + B)

    def test_the_branch_that_sia_works_on_gets_it_wherever_it_is_open(self):
        work = self.connected()
        git(work, "checkout", "-q", "-b", "idea")
        self.write(work, {"idea.txt": "mine\n"})
        self.finished({"by-sia.txt": "SIA\n"})
        self.assertEqual(self.bring(), f"#1 is in the branch main of {work} now. That folder is on idea, and shows it once you switch to main.")
        self.assertEqual((self.at(work, "main"), (work / "by-sia.txt").exists(), self.waiting()), (self.at(self.copy), False, []))
        self.assertEqual([x["branch"] for x in self.to_bring_in()], ["main"], "no folder shows what came there")
        tree = self.home.path / "a worktree"
        git(work, "worktree", "add", "-q", str(tree), "main")
        self.assertEqual(self.to_bring_in(), [])
        self.finished({"more.txt": "SIA\n"})
        self.assertEqual([(x["runs"], x["branch"]) for x in self.to_bring_in()], [(["a-0002"], None)])
        self.assertEqual(self.bring(), f"#2 is in {tree} now.")
        self.assertTrue((tree / "more.txt").is_file())
        self.assertEqual(git(tree, "status", "--porcelain"), "")

    def test_a_worktree_that_is_not_at_its_place_is_not_taken_for_a_deleted_one(self):
        """Its disk can be away, or it was moved. Its branch would go on under it, and all that git knows of it is kept."""
        work = self.connected()
        git(work, "checkout", "-q", "-b", "idea")
        tree, beside = self.home.path / "disk/a worktree", self.home.path / "disk/beside"
        git(work, "worktree", "add", "-q", str(tree), "main")
        git(work, "worktree", "add", "-q", "--detach", str(beside), "main")
        only_there = self.write(beside, {"only-there.txt": "mine\n"})
        self.finished({"by-sia.txt": "SIA\n"})
        was = self.at(work, "main")
        (self.home.path / "disk").rename(self.home.path / "away")
        said = self.bring(expect=1)
        self.assertEqual(said, f"Nothing changed in your folder. Your branch main is open in the git worktree {tree}, and that is not there now. Bring it back. Or when it "
                               f"was moved, by itself or with a folder around it, tell git where it is now with `git -C {work} worktree repair <its folder>`. Then do this "
                               f"again. If you deleted it, tell git so first:\n    git -C {work} worktree remove '{tree}'")
        self.assertEqual((self.at(work, "main"), len(self.waiting())), (was, 1))
        moved = (self.home.path / "away/a worktree").rename(self.home.path / "moved")
        git(work, "worktree", "repair", str(moved))
        self.assertEqual(self.bring(), f"#1 is in {moved} now.")
        shutil.rmtree(moved)
        self.finished({"more.txt": "SIA\n"})
        self.assertEqual(subprocess.run(["sh", "-c", self.bring(expect=1).splitlines()[-1]], capture_output=True).returncode, 0)
        self.assertIn(f"#2 is in the branch main of {work} now.", self.bring())
        (self.home.path / "away").rename(self.home.path / "disk")
        self.assertEqual(self.at(beside, "HEAD"), only_there, "git forgot only the one that was named")

    def test_a_worktree_finds_the_folder_again_that_was_moved(self):
        """git keeps in each of the two where the other one is."""
        work = self.connected()
        git(work, "checkout", "-q", "-b", "idea")
        beside, inside = self.home.path / "beside it", ".worktrees/main"
        git(work, "worktree", "add", "-q", str(beside), "main")
        self.finished({"by-sia.txt": "SIA\n"})
        work = work.rename(self.home.path / "new place")
        self.home.sia("project", "folder", "front", str(work))
        said = self.bring(expect=1)
        self.assertEqual(said, f"Nothing changed in your folder. Your branch main is open in the git worktree {beside}, and that does not find your folder any more, as "
                               f"after one of the two was moved. Mend that first:\n    git -C '{work}' worktree repair '{beside}'")
        self.assertEqual(subprocess.run(["sh", "-c", said.splitlines()[-1]], capture_output=True).returncode, 0)
        self.assertEqual(self.bring(), f"#1 is in {beside} now.")
        git(work, "worktree", "remove", str(beside))
        git(work, "worktree", "add", "-q", str(work / inside), "main")
        self.finished({"more.txt": "SIA\n"})
        was, work = work, work.rename(self.home.path / "newer")
        self.home.sia("project", "folder", "front", str(work))
        said = self.bring(expect=1)
        self.assertIn(f"is open in the git worktree {was / inside}, and that is not there now. Bring it back. Or when it was moved, by itself or with a folder around it, "
                      f"tell git where it is now with `git -C {work} worktree repair <its folder>`.", said)
        git(work, "worktree", "repair", str(work / inside))
        self.assertEqual(self.bring(), f"#2 is in {work / inside} now.")

    def test_what_stands_in_the_place_of_a_worktree_gets_nothing(self):
        """git, asked in a plain folder inside of the project, answers for the project, which has another branch open."""
        work = self.connected()
        git(work, "checkout", "-q", "-b", "idea")
        tree, other = work / ".worktrees/main", self.home.path / "another one"
        git(work, "worktree", "add", "-q", str(tree), "main")
        git(work, "worktree", "add", "-q", "-b", "more", str(other))
        self.finished({"by-sia.txt": "SIA\n"})
        was = {branch: self.at(work, branch) for branch in ("main", "idea", "more")}
        kept = tree.rename(self.home.path / "kept")
        first = "If you deleted it, move away what stands in its place now, and tell git so:\n"

        def a_plain_folder():
            tree.mkdir()

        def another_repository():
            git(self.home.path, "clone", "-q", "--branch", "main", str(work), str(tree))

        def another_worktree():
            other.rename(tree)

        def a_worktree_of_another_project():
            git(self.home.path, "clone", "-q", str(work), str(strange))
            git(strange, "worktree", "add", "-q", "--detach", str(tree))

        def one_whose_own_project_is_gone():
            of_theirs = self.home.path / "theirs" / other.name
            git(strange, "worktree", "add", "-q", "--detach", str(of_theirs))
            of_theirs.rename(tree)
            strange.rename(self.home.path / "gone")
        strange = self.home.path / "another project"
        for stands_there in (a_plain_folder, another_repository, another_worktree, a_worktree_of_another_project, one_whose_own_project_is_gone):
            with self.subTest(stands_there.__name__):
                stands_there()
                self.assertIn(first, self.bring(expect=1))
                self.assertEqual({branch: self.at(work, branch) for branch in was}, was)
                tree.rename(self.home.path / stands_there.__name__)
        kept.rename(tree)
        self.assertEqual(self.bring(), f"#1 is in {tree} now.")

    def test_a_folder_of_yours_that_becomes_a_file_is_only_in_the_way_when_something_in_it_is_in_no_commit(self):
        work = self.connected(files={"docs/one.txt": "mine\n", ".gitignore": "*.log\n"})
        self.finished({"docs/one.txt": None, "docs": "SIA\n"})
        (work / "docs/my.log").write_text("mine\n")
        self.assertEqual(self.bring(expect=1), "Nothing changed in your folder. docs/my.log of yours is in no commit, and SIA's work puts a file of its own there. Move it or "
                                               "rename it, and do this again.")
        (work / "docs/my.log").unlink()
        self.assertEqual((self.bring(), (work / "docs").read_text()), (f"#1 is in {work} now.", "SIA\n"))

    def test_while_a_merge_is_not_over_nothing_comes(self):
        work = self.connected()
        git(work, "checkout", "-q", "-b", "idea")
        self.write(work, {"app.txt": "one\nzwei\nthree\n"})
        git(work, "checkout", "-q", "main")
        self.write(work, {"app.txt": "one\n2\nthree\n"})
        self.finished({"by-sia.txt": "SIA\n"})
        for begins, ends in ((("merge", "idea"), ("merge", "--abort")), (("cherry-pick", "idea"), ("cherry-pick", "--abort")),
                             (("merge", "--no-commit", "-s", "ours", "idea"), ("merge", "--abort"))):
            with self.subTest(begins):
                subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", "-C", str(work), *begins], capture_output=True)
                self.assertEqual(self.bring(expect=1), f"Nothing changed in your folder. A merge in {work}, or something like it, is not over. `git status` there says how to "
                                                       "finish it and how to end it. Do one of the two, and then this again.")
                git(work, *ends)
        self.assertEqual(self.bring(), f"#1 is in {work} now.{UNTESTED}")

    def test_nor_while_a_conflict_is_only_half_settled(self):
        work = self.connected()
        git(work, "checkout", "-q", "-b", "idea")
        self.write(work, {"app.txt": "one\nzwei\nthree\n"})
        git(work, "checkout", "-q", "main")
        self.write(work, {"own.txt": "mine\n"})
        self.finished({"by-sia.txt": "SIA\n"})
        says = f"Nothing changed in your folder. A merge in {work}, or something like it, is not over."

        def begins(*args: str) -> None:
            self.assertNotEqual(subprocess.run(["git", "-C", str(work), *args], capture_output=True).returncode, 0, "it has a conflict")
        (work / "app.txt").write_text(B)
        git(work, "stash", "-q")
        self.write(work, {"app.txt": "one\n2\nthree\n"})
        begins("stash", "pop")  # git keeps no other note of this one
        self.assertIn(says, self.bring(expect=1))
        git(work, "checkout", "-q", "HEAD", "--", "app.txt")
        begins("cherry-pick", "idea")
        (work / "app.txt").write_text("one\nzwei\nthree\n")
        git(work, "add", "app.txt")
        self.assertIn(says, self.bring(expect=1), "it is settled, and there is no commit of it")
        git(work, "cherry-pick", "--abort")
        self.assertEqual(self.bring(), f"#1 is in {work} now.{UNTESTED}")

    def test_a_repository_without_files_of_its_own_gets_it_in_its_branch(self):
        work = self.connected()
        bare = self.home.path / "bare.git"
        git(self.home.path, "clone", "-q", "--bare", str(work), str(bare))
        self.onboard(str(bare), "--name", "front", "--same")
        self.finished({"by-sia.txt": "SIA\n"})
        self.assertEqual(self.to_bring_in()[0]["branch"], None, "there is nothing to switch to")
        self.assertEqual(self.bring(), f"#1 is in {bare} now.")
        self.assertEqual((self.files(bare), self.to_bring_in()), (["README.md", "app.txt", "by-sia.txt"], []))

    def test_what_you_staged_is_not_overwritten(self):
        """A person can have one version staged and another one in the folder, and the first is nowhere else."""
        work = self.connected()
        self.finished({"app.txt": B, "new.txt": "SIA\n"})
        for name, text in (("app.txt", B), ("new.txt", "SIA\n")):
            with self.subTest(name):
                (work / name).write_text("only staged\n")
                git(work, "add", name)
                (work / name).write_text(text)
                self.assertIn({"app.txt": "SIA's work touches app.txt, and what you changed there is in no commit yet",
                               "new.txt": "new.txt of yours is in no commit"}[name], self.bring(expect=1))
                self.assertEqual(git(work, "show", f":{name}"), "only staged\n")
                git(work, "add", name)
        git(work, "rm", "-q", "--cached", "app.txt")
        self.assertIn("SIA's work touches app.txt, and what you changed there is in no commit yet", self.bring(expect=1), "nor is one that git is to keep no more, and that stays there")
        git(work, "add", "app.txt")
        self.assertEqual(self.bring(), f"#1 is in {work} now.")
        self.assertEqual(git(work, "status", "--porcelain"), "")

    def test_what_you_have_already_is_no_change_of_yours_and_stays_as_it_was_when_nothing_comes(self):
        work = self.connected()
        self.finished({"app.txt": B, "new.txt": "SIA\n", "staged.txt": "SIA\n", "docs": "SIA\n", "notes/by-sia.txt": "SIA\n", "old.txt": "SIA\n"})
        for name, text in {"app.txt": B, "new.txt": "SIA\n", "staged.txt": "SIA\n", "docs/mine.txt": "mine\n", "notes": "mine\n"}.items():
            (work / name).parent.mkdir(exist_ok=True)
            (work / name).write_text(text)
        git(work, "add", "staged.txt")
        for name, why in (("docs", "docs/mine.txt of yours is in no commit"), ("notes", "git says: .*notes")):
            was = git(work, "status", "--porcelain")
            self.assertRegex(self.bring(expect=1), rf"^Nothing changed in your folder\. {why}")
            self.assertEqual((git(work, "status", "--porcelain"), self.at(work, "HEAD^{tree}") == self.at(self.copy, "main^{tree}")), (was, False))
            (work / name).rename(self.home.path / name)
        self.bring()
        self.assertEqual((git(work, "status", "--porcelain"), self.at(work)), ("", self.at(self.copy)))

    def test_what_comes_is_one_commit_for_each_order_and_git_takes_it_back(self):
        work = self.connected()
        start = self.at(work)
        self.finished({"app.txt": B}), self.finished({"more.txt": "SIA\n"})
        self.bring()
        self.assertEqual(self.history(work)[:3], ["SIA Kernel: SIA: Order 2 (a-0002)", "SIA Kernel: SIA: Order 1 (a-0001)", "t: mine"])
        git(work, "revert", "--no-edit", "HEAD~1", "HEAD")
        self.assertEqual(git(work, "diff", start, "HEAD"), "")
        self.assertEqual(self.to_bring_in(), [])

    def test_a_hook_of_the_project_does_not_run(self):
        """It can be a file that came with the work itself."""
        work = self.connected(files={"hooks/post-merge": "#!/bin/sh\ntrue\n"})
        git(work, "config", "core.hooksPath", "hooks")
        ran = self.home.path / "ran"
        self.finished({"hooks/post-merge": f"#!/bin/sh\ntouch {shlex.quote(str(ran))}\n", "hooks/reference-transaction": "#!/bin/sh\nexit 1\n"})
        for hook in (work / "hooks").iterdir():
            hook.chmod(0o755)
        git(work, "commit", "-q", "-a", "-m", "they can run")
        self.bring()
        self.assertIn(str(ran), (work / "hooks/post-merge").read_text())
        self.assertFalse(ran.exists())

    def test_your_own_settings_of_git_count_there(self):
        work = self.connected(files={".gitattributes": "*.big filter=big\n"})
        for key, value in {"filter.big.smudge": "sed s/pointer/whole/", "filter.big.clean": "sed s/whole/pointer/", "merge.ff": "false",
                           "pull.rebase": "true"}.items():
            git(work, "config", key, value)
        self.finished({"a.big": "a pointer\n"})
        self.bring()
        self.assertEqual(((work / "a.big").read_text(), git(work, "status", "--porcelain"), self.at(work)), ("a whole\n", "", self.at(self.copy)))

    def test_nobody_can_tell_what_is_in_a_folder_that_cannot_be_read(self):
        work = self.connected()
        self.finished({"by-sia.txt": "SIA\n"})
        moved = work.rename(self.home.path / "moved")
        why = f"There is no folder {work} any more. Say where it is now with `sia project folder front <folder>`"
        self.assertEqual(self.to_bring_in(), [{"name": "front", "runs": None, "command": "", "branch": None, "along": [], "stuck": [], "left_out": [], "why": why}])
        self.assertEqual(self.bring(expect=1), f"Nothing changed in your folder. {why}.")
        self.folder("front", str(moved))
        self.bring()
        self.assertTrue((moved / "by-sia.txt").is_file())
        moved.rename(work)
        self.assertEqual(self.to_bring_in(), [], "it had all of it")

    def test_a_folder_of_another_project_gets_nothing(self):
        self.connected()
        run, other = self.finished({"by-sia.txt": "SIA\n"}), self.workdir(self.home.path / "other", {"OTHER.md": "another project\n"})
        self.write_config(lambda raw: raw["projects"]["front"].update(folder=str(other)))
        was = self.at(other)
        self.assertEqual(self.waiting(), [run])
        for said in (self.take_newer(), self.bring(expect=1)):
            self.assertIn("shares no commit with SIA's copy of front", said)
        self.assertEqual(self.at(other), was)

    def test_a_folder_that_macos_keeps_sia_out_of_says_where_to_allow_it(self):
        with mock.patch("os.scandir", side_effect=PermissionError(errno.EPERM, "Operation not permitted")):  # what a refused program gets there
            said = project_tree.not_for_sia(None, self.home.path)
        self.assertIn(f"macOS keeps SIA out of {self.home.path}. Allow it in System Settings, under Privacy & Security, Files & Folders", said)

    @unittest.skipIf(os.geteuid() == 0, "root may read everything")
    def test_a_folder_that_you_may_not_read_is_said(self):
        work = self.connected()
        self.finished({"by-sia.txt": "SIA\n"})
        for shut in (work, work.parent / "shut"):
            if shut != work:
                shut.mkdir()
                self.write_config(lambda raw: raw["projects"]["front"].update(folder=str(work.rename(shut / "front"))))
            shut.chmod(0)
            try:
                there, = self.to_bring_in()
                self.assertEqual((there["runs"], there["why"]), (None, f"You may not read {work}, so SIA cannot either" if shut == work else
                                                                 f"There is no folder {shut / 'front'} any more. Say where it is now with `sia project folder front <folder>`"))
                self.bring(expect=1)
                self.assertIn(there["why"][:30], " ".join(self.home.sia("status").stdout.split()))
            finally:
                shut.chmod(0o755)

    def test_sia_status_names_it_with_the_command(self):
        def told() -> list[str]:
            said = self.home.sia("status").stdout
            return [line.strip() for line in said.partition("Finished, and not in your folder yet\n")[2].partition("\n\n")[0].splitlines()]
        work = self.connected()
        self.assertEqual(told(), [])
        self.finished({"app.txt": B})
        self.assertEqual(told(), ["sia project bring front  #1 “Order 1”"])
        self.finished({"more.txt": "SIA\n"})
        self.assertEqual(told(), ["sia project bring front  #1, #2"])
        self.write(work, {"app.txt": "one\n2\nthree\n"})
        self.assertEqual(" ".join(" ".join(told()).split()), "sia project bring front #2 “Order 2” sia project leave-out front 1 #1 “Order 1” does not fit "
                         "app.txt in your folder any more. This leaves it out, and `sia changes 1` shows it")
        far = work / ("a folder with a long name/" * 30)
        self.write_config(lambda raw: raw["projects"]["front"].update(folder=str(far)))
        self.assertIn("any more. Say where it is now with `sia project folder front <folder>`", " ".join(told()), "a long path cuts nothing off")
        self.write_config(lambda raw: raw["projects"]["front"].update(folder=str(work)))
        shutil.rmtree(work)
        whole = f"front  There is no folder {work} any more. Say where it is now with `sia project folder front <folder>`"
        self.assertEqual("".join("".join(told()).split()), "".join(whole.split()), "a path that is longer than the line goes over to the next")

    def test_a_program_hears_what_came(self):
        work = self.connected()
        run = self.finished({"by-sia.txt": "SIA\n"})
        self.assertEqual(json.loads(self.home.sia("status", "--json").stdout)["to_bring_in"], self.to_bring_in())
        self.assertEqual(json.loads(self.bring("front", "--json")),
                         {"brought": True, "says": f"#1 is in {work} now.", "runs": [run], "stuck": [], "untested": False})
        self.assertEqual(json.loads(self.bring("front", "--json"))["brought"], False)
        stuck = {"run": self.finished({"app.txt": B}), "files": ["app.txt"], "builds_on": [], "command": "sia project leave-out front 2"}
        self.write(work, {"app.txt": "one\n2\nthree\n"})
        self.assertEqual(json.loads(self.bring("front", "--json", expect=1)),
                         {"brought": False, "says": "Nothing changed in your folder.", "runs": [], "stuck": [stuck], "untested": False})
        more = self.finished({"more.txt": "SIA\n"})
        self.assertEqual(json.loads(self.bring("front", "--json")),
                         {"brought": True, "says": f"#3 is in {work} now.", "runs": [more], "stuck": [stuck], "untested": False})
        self.assertEqual(json.loads(self.leave_out("2", "--json")),
                         {"brought": False, "says": "#2 is left out. SIA does not offer it any more.", "runs": [stuck["run"]], "stuck": [], "untested": False})
        self.assertEqual(json.loads(self.leave_out("1", "--json", expect=1)), {"brought": False, "says": "#1 has come into your folder before.", "runs": [], "stuck": [], "untested": False})
        self.assertEqual(json.loads(self.offer("2", "--json", expect=1)), {"brought": False, "says": "", "runs": [], "stuck": [stuck], "untested": False})
        for args, says in ((("bring",), "Name the project whose finished work you want in your folder: `sia project bring <name>`."),
                           (("offer",), "Name the project, and the finished Orders of it that SIA is to offer again: `sia project offer <name> <Order>`."),
                           (("bring", "shop"), "SIA has no project named shop."), (("leave-out", "shop", "1"), "SIA has no project named shop."),
                           (("leave-out", "front"), "Name the finished Orders that you do not want in your folder: `sia project leave-out front <Order>`."),
                           (("offer", "front"), "Name the finished Orders that SIA is to offer again: `sia project offer front <Order>`."),
                           (("bring", "front", "1"), "Not changed: `sia project bring` does nothing with 1.")):
            with self.subTest(args):
                r = self.home.sia("project", *args)
                self.assertEqual((r.returncode, r.stdout.strip()), (2, says))
        shutil.rmtree(work)
        self.assertEqual(json.loads(self.bring("front", "--json", expect=1))["brought"], False)

    def test_on_github_it_comes_as_a_pull_request(self):
        self.home.setup({1: impl_writes({"app.txt": "home page\n"})}, parallel=1)
        self.seed({"README.md": "front end\n"})
        self.onboard("someone/sia-front", "--name", "front", "--check", CHECK)
        self.assertEqual(self.bring("front", expect=2), "What SIA finishes for front comes as a pull request to someone/sia-front, not into a folder.")
        k = Kernel(self.home.path)
        with mock.patch.object(own_folder, "meet", side_effect=AssertionError):
            self.assertEqual((own_folder.to_bring_in(k), own_folder.take_newer(k, projects.registered(k)["front"], "a-0001").newer), ([], ""))


class Ended:
    """While this holds, SIA is ended before the nth change that it makes on the disk in this folder. now: it was."""
    CHANGES = ("os.link", "os.mkdir", "os.remove", "os.rename", "os.rmdir", "shutil.copyfile", "shutil.rmtree")
    here: Ended | None = None

    class Now(BaseException):
        """Nothing in SIA gets hold of it."""

    def __init__(self, folder: Path, n: int) -> None:
        self.folder, self.n, self.now = str(folder), n, False
        if not hasattr(Ended, "hook"):  # nobody can take one back
            Ended.hook = staticmethod(lambda what, about: Ended.here and what in Ended.CHANGES and Ended.here.count(about))
            sys.addaudithook(Ended.hook)

    def count(self, about: tuple) -> None:
        paths = [os.fsdecode(x) for x in about if isinstance(x, (str, bytes, os.PathLike))]
        if any(self.folder in x or not os.path.isabs(x) for x in paths):  # shutil.rmtree names what is in a folder without that one
            self.n -= 1
            if not self.n:
                self.now = True
                raise Ended.Now

    def __enter__(self) -> Ended:
        Ended.here = self
        return self

    def __exit__(self, kind, *_) -> bool:
        Ended.here = None
        return kind is Ended.Now


class Saved(Case):
    """A person who makes no commits: SIA makes them, before a Run goes on from the folder and before finished work comes in."""

    LONG = "".join(f"line {n}\n" for n in range(1, 21))

    def setUp(self):
        super().setUp()
        home = self.home.path / "person"  # with git settings of its own
        home.mkdir()
        for patched in (mock.patch.dict(os.environ, {"HOME": str(home), "XDG_CONFIG_HOME": ""}), mock.patch.object(launcher, "HOME", home)):
            patched.start()
            self.addCleanup(patched.stop)

    def connected(self, *args, saves: bool = True, **how) -> Path:
        work = super().connected(*args, **how)
        self.write_config(lambda raw: raw["projects"]["front"].update(saves=saves))
        return work

    def put(self, folder: Path, files: dict) -> None:
        """What a person does in their editor. None takes a file away."""
        for name, text in files.items():
            if text is None:
                (folder / name).unlink()
                continue
            (folder / name).parent.mkdir(parents=True, exist_ok=True)
            (folder / name).write_text(text)

    def starts(self) -> str:
        """A Run starts. Why it goes on without what is new there. self.out: what it hears of the files that stay out."""
        n = len(self.k.runs.all()) + 1
        self.k.runs.save({"id": f"a-{n:04d}", "number": n, "kind": projects.KIND, "status": "failed", "calls": [], "history": [],
                          "item": {"number": n}, "project": {"name": "front", "repo": self.p.repo}})
        said = own_folder.take_newer(self.k, self.p, f"a-{n:04d}")
        self.out = said.out
        return said.newer

    def last(self, repo: Path) -> dict[str, str]:
        """{file: its text} in the last commit there."""
        return {x: git(repo, "show", f"main:{x}") for x in git(repo, "ls-tree", "-r", "-z", "--name-only", "main").split("\0")[:-1]}

    def left(self, folder: Path) -> list[str]:
        """What git says is in no commit there."""
        return [x for x in git(folder, "status", "--porcelain", "-z", "--untracked-files=all").split("\0") if x]

    def test_a_run_starts_from_what_is_in_the_folder_now(self):
        self.connected({1: impl_writes({"by-sia.txt": "SIA\n"})})
        self.put(self.work, {"app.txt": B, "page/new.txt": "mine\n", ".env": "a secret\n"})
        (self.home.path / "body.md").write_text("Acceptance: there is a file.")
        for words in (("order", "add", "--project", "front", "--title", "a file", "--body-file", str(self.home.path / "body.md")), ("approve", "1"),
                      ("serve", "--until-idle")):
            r = self.home.sia(*words, timeout=300)
            self.assertEqual((r.returncode, "Traceback" in r.stdout + r.stderr), (0, False), r.stdout + r.stderr)
        a, = self.home.attempts()
        self.assertEqual((a["status"], "It was made without" in a["reason"]), ("succeeded", False), a["reason"])
        self.assertTrue(a["reason"].endswith(" .env stays out, as it can hold a secret. If the AI may read it, give it another name."), a["reason"])
        self.assertEqual(self.history(self.copy)[:2], ["SIA Kernel: SIA: a file (a-0001)", "SIA Kernel: Saved before SIA works on #1"])
        self.assertEqual(self.last(self.copy), {"README.md": "front end\n", "app.txt": B, "by-sia.txt": "SIA\n", "page/new.txt": "mine\n"})
        self.assertEqual((self.left(self.work), (self.work / "app.txt").read_text()), (["?? .env"], B))
        self.put(self.work, {"app.txt": "mine again\n"})
        self.bring()
        self.assertEqual(self.history(self.work)[:3], ["SIA Kernel: SIA: a file (a-0001)", "SIA Kernel: Saved before SIA's work comes in",
                                                       "SIA Kernel: Saved before SIA works on #1"])
        self.assertEqual((self.last(self.work)["app.txt"], self.left(self.work)), ("mine again\n", ["?? .env"]))
        self.assertEqual([(e["attempt"], e["project"], e["commit"], e["files"]) for e in self.events("project_saved")],
                         [("a-0001", "front", self.at(self.work, "HEAD~2"), 2), (None, "front", self.at(self.work, "HEAD~1"), 1)])

    def test_each_kind_of_change_goes_in(self):
        work = self.connected(files={"old.txt": "old\n", "run.sh": "#!/bin/sh\n", "alias": "a file\n", "docs": "a file\n", "notes/one.txt": "1\n"})
        self.put(work, {"app.txt": B, "old.txt": None, "alias": None, "docs": None, "docs/one.txt": "1\n", "notes/one.txt": None})
        (work / "run.sh").chmod(0o755)
        (work / "alias").symlink_to("app.txt")
        (work / "notes").rmdir()
        self.put(work, {"notes": "a file\n"})
        self.assertEqual((self.starts(), self.left(work)), ("", []))
        self.assertEqual([f"{x.split()[0]} {x.split()[3]}" for x in git(self.copy, "ls-tree", "-r", "main").splitlines()],
                         ["100644 README.md", "120000 alias", "100644 app.txt", "100644 docs/one.txt", "100644 notes", "100755 run.sh"])

    def test_both_changed_one_file_and_it_has_both(self):
        work = self.connected(files={"app.txt": self.LONG})
        self.finished({"app.txt": self.LONG.replace("line 2\n", "SIA\n")})
        self.put(work, {"app.txt": self.LONG.replace("line 19\n", "mine\n")})
        self.assertIn(f"#1 is in {work} now.", self.bring())
        both = self.LONG.replace("line 2\n", "SIA\n").replace("line 19\n", "mine\n")
        self.assertEqual(((work / "app.txt").read_text(), self.last(work)["app.txt"], self.left(work)), (both, both, []))

    def test_both_changed_one_line_and_yours_stays(self):
        work = self.connected()
        run = self.finished({"app.txt": B})
        self.put(work, {"app.txt": "one\nmine\nthree\n"})
        self.assertIn("#1 does not fit your folder any more: app.txt is not there now as it was", self.bring(expect=1))
        self.assertEqual(((work / "app.txt").read_text(), self.stuck()), ("one\nmine\nthree\n", [(run, ["app.txt"])]))
        self.leave_out("1")
        self.assertEqual((self.starts(), self.last(self.copy)["app.txt"]), ("", "one\nmine\nthree\n"))

    def test_what_can_hold_a_secret_or_can_be_made_anew_stays_out_and_stays_there(self):
        """Also when it was staged. A file that was in a commit already goes on as it is now, whatever it is called."""
        work = self.connected(files={"old.env": "1\n", ".gitignore": "*.log\n"})
        (work / ".git/info/exclude").write_text("diary.txt\n")
        new = {".env": "a secret\n", "node_modules/a.js": "a tool\n", "film.mov": "", "my.log": "mine\n", "diary.txt": "mine\n"}
        self.put(work, {"old.env": "2\n", "a.txt": "mine\n", **new})
        os.truncate(work / "film.mov", 50_000_001)
        git(work, "add", "-f", ".env")
        self.assertEqual((self.starts(), self.last(self.copy)), ("", {".gitignore": "*.log\n", "README.md": "front end\n", "a.txt": "mine\n", "app.txt": A, "old.env": "2\n"}))
        self.assertEqual(self.left(work), ["?? .env", "?? film.mov", "?? node_modules/a.js"])
        self.assertEqual([(work / x).exists() for x in new], [True] * 5)
        self.assertEqual(self.out, ".env stays out, as it can hold a secret. If the AI may read it, give it another name. "
                                   "film.mov stays out, as it is larger than 50 MB. If the project needs it, make it smaller")
        self.put(work, {"id_rsa": "a secret\n", "film.mov": None, ".gitignore": "*.log\n.env\n"})
        self.assertEqual((self.starts(), self.out), ("", "id_rsa stays out, as it can hold a secret. If the AI may read it, give it another name"))
        self.put(work, {"key.pem": "a secret\n"})
        self.starts()
        self.assertEqual(self.out, "id_rsa and key.pem stay out, as they can hold secrets. If the AI may read one of them, give it another name")

    def test_a_repository_inside_the_folder_stays_out(self):
        """As one more project of SIA would be: it takes no project with a submodule."""
        work = self.connected()
        inside = self.workdir(work / "inside", {"a.txt": "mine\n"})
        self.put(work, {"app.txt": B})
        self.assertEqual((self.starts(), self.files(self.copy), self.left(work)), ("", ["README.md", "app.txt"], ["?? inside/"]))
        self.assertEqual(self.last(self.copy)["app.txt"], B)
        self.assertTrue((inside / "a.txt").is_file())
        self.put(work, {".env": "a secret\n"})
        self.starts()
        self.assertEqual(self.out, "New files in inside/ stay out, as it is a git repository of its own. If they belong to the project, move the hidden folder "
                                   ".git out of there. .env stays out, as it can hold a secret. If the AI may read it, give it another name")
        os.rename(inside / ".git", self.home.path / "that .git")
        self.starts()
        self.assertEqual((self.files(self.copy), "inside" in self.out), (["README.md", "app.txt", "inside/a.txt"], False))

    def test_where_sia_makes_no_commits_it_names_nothing_that_stays_out(self):
        """They know what they commit."""
        self.put(self.connected(saves=False), {".env": "a secret\n"})
        self.assertEqual((self.starts(), self.out), ("", ""))

    def test_a_link_that_leads_out_of_its_folder_stays_out(self):
        """Also in the place of a file that was in a commit, or of a folder. With one SIA would take nothing more from there."""
        work = self.connected(files={"data/a.txt": "mine\n", "notes.txt": "mine\n", "alias": "mine\n"})
        self.put(work, {"app.txt": B, "data/a.txt": None, "notes.txt": None, "alias": None})
        (work / "data").rmdir()
        links = {"data": "/elsewhere", "new": str(self.home.path), "notes.txt": "../notes.txt", "alias": "app.txt"}
        for name, to in links.items():
            (work / name).symlink_to(to)
        for _ in range(2):
            self.assertEqual((self.starts(), self.last(self.copy)), ("", {"README.md": "front end\n", "alias": "app.txt", "app.txt": B}))
            self.assertEqual(self.out, "data, new and notes.txt stay out, as they are links that lead out of their folders. If the project needs one "
                                       "of them, put a copy of what it leads to in its place")
            self.assertEqual({x: os.readlink(work / x) for x in links}, links)
        self.assertEqual(len(self.events("project_saved")), 1)

    def test_what_you_staged_before_goes_in_as_it_is_now(self):
        work = self.connected(files={"gone.txt": "old\n"})
        self.put(work, {"app.txt": "staged\n", "new.txt": "staged\n", "short.txt": "staged\n"})
        git(work, "add", "-A")
        git(work, "rm", "-q", "--cached", "README.md")
        self.put(work, {"app.txt": B, "new.txt": "mine\n", "short.txt": None})
        self.assertEqual((self.starts(), self.left(work)), ("", []))
        self.assertEqual(self.last(self.copy), {"README.md": "front end\n", "app.txt": B, "gone.txt": "old\n", "new.txt": "mine\n"})

    def test_where_nothing_changed_nothing_is_made(self):
        work = self.connected()
        self.put(work, {".env": "a secret\n", "app.txt": B})
        self.starts()

        def there() -> dict:  # git marks the objects that it has as used
            return {x: at for x, at in self.on_disk(work).items() if "/.git/objects/" not in x}
        before = there()
        self.assertEqual((self.starts(), there()), ("", before))
        self.assertIn("nothing to bring in", self.bring())
        self.assertEqual((there(), len(self.events("project_saved"))), (before, 1))

    def test_a_folder_that_does_not_have_it_stays_as_it_is_byte_for_byte(self):
        work = self.connected(saves=False)
        was = self.at(self.copy)
        self.finished({"app.txt": B})
        self.put(work, {"app.txt": "mine\n", "new.txt": "mine\n"})
        before = self.on_disk(work)
        self.assertEqual((self.starts(), self.at(self.copy, "main^"), self.on_disk(work)), ("", was, before))
        self.assertIn("SIA's work touches app.txt, and what you changed there is in no commit yet. Commit that", self.bring(expect=1))
        self.assertEqual((self.at(work), self.left(work)), (was, [" M app.txt", "?? new.txt"]))

    def test_while_a_merge_is_not_over_nothing_is_saved_and_that_is_said(self):
        work = self.connected()
        git(work, "checkout", "-q", "-b", "idea")
        self.write(work, {"app.txt": "one\nzwei\nthree\n"})
        git(work, "checkout", "-q", "main")
        newest = self.write(work, {"app.txt": "one\n2\nthree\n"})
        merge = f"A merge in {work}, or something like it, is not over. `git status` there says how to finish it and how to end it. Do one of the two, and then this again"
        rebase = f"A rebase of your main is not over. Go on with `git rebase --continue` in {work}, or end it there with `git rebase --abort`, and do this again"
        for begins, says in (("merge", merge), ("cherry-pick", merge), ("revert", merge), ("rebase", rebase)):
            with self.subTest(begins):
                self.assertNotEqual(subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", "-C", str(work), begins, "idea"], capture_output=True).returncode, 0)
                before = self.on_disk(work / "app.txt")
                for _ in ("in conflict", "put right"):
                    self.assertEqual((self.starts(), self.at(self.copy)), (says, newest), "what was committed comes all the same")
                    self.assertEqual(self.bring(expect=1), f"Nothing changed in your folder. {says}.")
                    self.assertEqual((self.at(work, "main"), self.on_disk(work / "app.txt")), (newest, before))
                    git(work, "add", "app.txt")
                git(work, begins, "--abort")
        self.assertEqual([e["why"] for e in self.events("project_newer_left")], [*[merge] * 6, *[rebase] * 2])

    def test_your_git_makes_it_by_your_settings_and_starts_nothing_else(self):
        """A filter such as that of Git LFS counts. A hook can be a file of the project, which an agent wrote."""
        work, ran = self.connected(files={".gitattributes": "*.big filter=big\n"}), self.home.path / "ran"
        (work / "hooks").mkdir()
        for name in ("hooks/pre-commit", "hooks/post-commit", "hooks/post-index-change", "hooks/reference-transaction", "sign"):
            (work / name).write_text(f"#!/bin/sh\necho {name} >> {shlex.quote(str(ran))}\nexit 1\n")
            (work / name).chmod(0o755)
        for key, value in {"filter.big.smudge": "sed s/pointer/whole/", "filter.big.clean": "sed s/whole/pointer/", "core.hooksPath": "hooks",
                           "commit.gpgSign": "true", "gpg.program": str(work / "sign")}.items():
            git(work, "config", key, value)
        self.put(work, {"a.big": "the whole\n"})
        self.assertEqual((self.starts(), self.last(self.copy)["a.big"], (work / "a.big").read_text()), ("", "the pointer\n", "the whole\n"))
        self.assertEqual((ran.exists(), self.left(work)), (False, []))

    def test_you_are_the_author_when_your_git_knows_you(self):
        work, said = self.connected(), []
        for settings in ({}, {"user.name": "Ann"}, {"user.email": "ann@example.com"}):
            for key, value in settings.items():
                git(work, "config", key, value)
            self.put(work, {"app.txt": f"{settings}\n"})
            self.assertEqual(self.starts(), "")
            said.append(git(work, "log", "-1", "--format=%an <%ae>, %cn <%ce>").strip())
        sia = "SIA Kernel <sia-kernel@localhost>"
        self.assertEqual(said, [f"{sia}, {sia}", f"{sia}, {sia}", f"Ann <ann@example.com>, {sia}"])

    def test_any_name_goes_in(self):
        work = self.connected()
        names = ["two\nlines.txt", ":(exclude)app.txt", "[a]*.txt", " a space ", "-n", "\"quoted\".txt", "caf\u00e9.txt"]
        with contextlib.suppress(OSError):  # a disk of a Mac has no such name
            (work / os.fsdecode(b"caf\xe9.txt")).write_text("x\n")
            names.append(os.fsdecode(b"caf\xe9.txt"))
        self.put(work, dict.fromkeys(names, "1\n"))
        self.assertEqual((self.starts(), self.left(work)), ("", []))
        self.put(work, dict.fromkeys(names, "2\n"))
        self.assertEqual((self.starts(), self.left(work)), ("", []))
        there = subprocess.run(["git", "ls-tree", "-r", "-z", "--name-only", "main"], cwd=self.copy, capture_output=True, check=True).stdout.split(b"\0")[:-1]
        self.assertEqual(sorted(map(os.fsdecode, there)), sorted([*names, "README.md", "app.txt"]))
        self.assertEqual([e["files"] for e in self.events("project_saved")], [len(names)] * 2)

    def test_two_runs_that_start_in_one_moment_make_one_commit(self):
        work = self.connected(files={".gitattributes": "*.big filter=slow\n"})
        git(work, "config", "filter.slow.clean", "sleep 0.5; cat")
        self.put(work, {"a.big": "mine\n"})
        kernels, said = [Kernel(self.home.path), Kernel(self.home.path)], []
        for n in (1, 2):
            self.k.runs.save({"id": f"a-{n:04d}", "number": n, "item": {"number": n}, "project": {"name": "front", "repo": self.p.repo}})
        both = [threading.Thread(target=lambda k=k, n=n: said.append(own_folder.take_newer(k, self.p, f"a-000{n}").newer)) for n, k in enumerate(kernels, 1)]
        for one in both:
            one.start()
        for one in both:
            one.join()
        self.assertEqual((said, len(self.events("project_saved")), self.left(work)), (["", ""], 1, []))
        self.assertEqual((self.at(self.copy), self.history(work)[1]), (self.at(work), "t: mine"))

    def test_what_comes_in_just_then_is_not_taken_for_yours(self):
        work = self.connected(files={".gitattributes": "*.big filter=slow\n"})
        self.finished({"a.txt": "SIA\n", "b.big": "SIA\n", "c.txt": "SIA\n"})
        for key, value in {"filter.slow.smudge": f"touch {shlex.quote(str(self.home.path / 'comes'))}; sleep 1; cat", "filter.slow.clean": "cat"}.items():
            git(work, "config", key, value)
        brings = threading.Thread(target=lambda: own_folder.command(Kernel(self.home.path), "bring", "front", False, ()))
        brings.start()
        for _ in range(200):
            if (self.home.path / "comes").exists():
                break
            time.sleep(0.05)
        self.assertEqual(self.starts(), "")
        brings.join()
        self.assertEqual((self.history(work)[:2], self.left(work)), (["SIA Kernel: SIA: Order 1 (a-0001)", "t: mine"], []))
        self.assertEqual((self.at(work), self.events("project_saved")), (self.at(self.copy), []))

    def half(self, smudge: str, comes: dict, files: dict | None = None, **how) -> tuple[Path, dict]:
        """A folder into which this is to come. For the file w.big, near the end, git runs this line of shell. And what is there before."""
        work = self.connected(**how, files={".gitattributes": "*.big filter=net\n", "w.big": "mine\n", "z.txt": "mine\n", **(files or {})})
        self.finished({"w.big": "mine\nSIA\n", "z.txt": "SIA\n", **comes})
        for key, value in {"filter.net.smudge": smudge, "filter.net.clean": "cat", "filter.net.required": "true"}.items():
            git(work, "config", key, value)
        return work, self.on_the_disk(work)

    def kill(self, *who: str) -> str:
        """The line of half that ends these, once: git, and SIA, which started git."""
        once = shlex.quote(str(self.home.path / "ended"))
        pids = " ".join({"SIA": "$(ps -o ppid= -p $PPID)", "git": "$PPID"}[x] for x in who)
        return f"[ -e {once} ] || {{ : > {once}; kill -9 {pids}; }}"

    def until(self, goes: Path) -> str:
        """And the one that waits for this file, for half a minute."""
        return f"for n in $(seq 600); do [ -e {shlex.quote(str(goes))} ] && break; sleep 0.05; done; cat"

    def ended(self) -> None:
        """SIA is ended while it brings that in, by the line of half."""
        self.assertEqual(self.home.sia("project", "bring", "front").returncode, -signal.SIGKILL)

    def test_a_bring_that_breaks_off_leaves_each_file_as_it_was(self):
        """Also the one whose filter fails: git took that away to write it anew. How git wrote the others can have come with them."""
        work, before = self.half("false", {"a/new.txt": "SIA\n", "app.txt": B, "lines.txt": "SIA\n",
                                           ".gitattributes": "*.big filter=net\nlines.txt eol=crlf\n"})
        for _ in range(2):
            self.assertRegex(self.bring(expect=1), r"^Nothing changed in your folder\. git says: .*w\.big.*\. SIA took back what had come by then\. "
                                                   r"Once that is put right, do this again\.$")
            self.assertEqual((self.on_the_disk(work), (work / "a").exists(), self.left(work)), (before, False, []))
            self.assertEqual((self.starts(), self.history(work)[0]), ("", "t: mine"), "none of it is taken for yours")
        git(work, "config", "filter.net.smudge", "cat")
        self.assertEqual((self.bring(), self.left(work), (work / "w.big").read_text()), (f"#1 is in {work} now.", [], "mine\nSIA\n"))
        self.assertEqual((work / "lines.txt").read_bytes(), b"SIA\r\n")

    def test_the_same_where_the_disk_has_no_second_name_for_a_file_and_no_lock(self):
        work, before = self.half("false", {"app.txt": B, "away.txt": None}, {"away.txt": "mine\n"})
        with mock.patch.object(os, "link", side_effect=OSError(errno.EXDEV, "Cross-device link")), \
                mock.patch.object(project_tree.fcntl, "flock", side_effect=OSError(errno.ENOTSUP, "Operation not supported")), \
                mock.patch.object(own_folder, "_in_turn", return_value=contextlib.nullcontext()):
            self.assertIn("SIA took back what had come by then", own_folder.command(self.k, "bring", "front", False, ())[1])
        self.assertEqual((self.on_the_disk(work), self.left(work)), (before, []))

    def test_there_sia_does_not_ask_the_filter_that_failed_about_a_file_that_git_did_not_come_to(self):
        """As where Git LFS has no network: it fails for each large file, and with a copy of one SIA can see by itself that it is the old one."""
        work, before = self.half("false", {"app.txt": B, "x.big": "SIA\n"}, {"x.big": "mine\n"})
        with mock.patch.object(os, "link", side_effect=OSError(errno.ENOTSUP, "Operation not supported")):
            for _ in range(2):
                self.assertIn("SIA took back what had come by then", own_folder.command(self.k, "bring", "front", False, ())[1])
                self.assertEqual((self.on_the_disk(work), self.left(work)), (before, []))

    def test_a_name_that_changes_only_in_its_capitals_or_accents(self):
        """On a disk of a Mac the new name is there already: it is the old file."""
        texts = {"button.txt": "one\n", "Docs/a.md": "mine\n", "Notes.txt": "hello\n", "caf\u00e9.txt": "mine\n"}
        comes = {"Button.txt": "one\n", "docs/a.md": "mine\n", "NOTES.txt": "SIA\n", "cafe\u0301.txt": "SIA\n"}
        work, before = self.half("false", {**dict.fromkeys(texts), **comes}, texts, saves=False)
        self.assertIn("SIA took back what had come by then", self.bring(expect=1))
        self.assertEqual((self.on_the_disk(work), self.left(work)), (before, []))
        git(work, "config", "filter.net.smudge", "cat")
        self.put(work, {"Notes.txt": "typed\n"})
        self.assertIn("SIA's work touches Notes.txt, and what you changed there is in no commit yet", self.bring(expect=1))
        self.put(work, {"Notes.txt": "hello\n"})
        probe = Path(tempfile.mkdtemp(dir=self.home.path))
        (probe / "a").touch()
        if not (probe / "A").exists():  # as most disks of a Linux: there it is another file
            self.put(work, {"Button.txt": "typed\n"})
            self.assertIn("Button.txt of yours is in no commit", self.bring(expect=1))
            (work / "Button.txt").unlink()
        self.assertEqual(self.bring(), f"#1 is in {work} now.")
        there = {x: was[0].decode() for x, was in self.on_the_disk(work).items()}
        self.assertEqual(({x: there.get(x) for x in comes}, len(there)), (comes, len(before)))

    def test_a_filter_that_fails_for_such_a_name_changes_nothing(self):
        """SIA writes that one after git is done, when nothing can be taken back any more."""
        work, before = self.half("false", {"w.big": "mine\n", "photo.big": None, "Photo.big": "SIA\n"}, {"photo.big": "mine\n"})
        self.assertRegex(self.bring(expect=1), r"^Nothing changed in your folder\. git says: ")
        self.assertEqual((self.on_the_disk(work), self.left(work), (work / ".git/sia-coming").exists()), (before, [], False))
        git(work, "config", "filter.net.smudge", "cat")
        self.assertEqual((self.bring(), self.left(work), (work / "Photo.big").read_text()), (f"#1 is in {work} now.", [], "SIA\n"))

    def test_a_file_whose_place_a_folder_takes_comes_back(self):
        """git makes that folder first, and can break off before it writes anything into it."""
        folder = {"notes": None, "notes/a/x.big": "SIA\n"}
        work, before = self.half("false", folder, {"notes": "mine\n"})
        self.assertIn("SIA took back what had come by then", self.bring(expect=1))
        self.assertEqual((self.on_the_disk(work), self.starts(), self.left(work), self.history(work)[0]), (before, "", [], "t: mine"))
        self.setUp()
        work, before = self.half(self.kill("SIA", "git"), folder, {"notes": "mine\n"})
        self.ended()
        self.put(work, {"notes/.DS_Store": "the Finder was there"})
        self.assertEqual(self.starts(), f"SIA is not done with what it was bringing into {work}: {work}/notes is a folder now, and a file of yours was there. "
                                        "Put that right and do this again, and SIA goes on from there. What stood there before is in "
                                        f"{work}/.git/sia-coming")
        shutil.rmtree(work / "notes")
        self.assertEqual((self.starts(), self.on_the_disk(work), self.left(work), self.history(work)[0]), ("", before, [], "t: mine"))

    def test_a_folder_that_you_made_there_since_stays(self):
        work, _ = self.half(self.kill("SIA", "git"), {"notes": "SIA\n"}, {"notes": "mine\n"})
        self.ended()
        self.put(work, {"notes": None})
        self.put(work, {"notes/a.txt": "typed since\n"})
        self.assertEqual((self.starts(), self.last(work).get("notes/a.txt"), self.left(work)), ("", "typed since\n", []))

    def test_what_sia_first_had_to_put_right_is_said(self):
        """By the next bring, by a try, and at the end of a piece of work."""
        def ended() -> None:
            (self.home.path / "ended").unlink(missing_ok=True)
            git(work, "config", "filter.net.smudge", self.kill("SIA", "git"))
            self.ended()
            git(work, "config", "filter.net.smudge", "false")
        work, before = self.half("cat", {"app.txt": B, "a/new.txt": "SIA\n"})
        right = f"SIA was cut off the last time that it brought work into {work}. It has now put 3 files there right."
        ended()
        self.assertRegex(self.bring(expect=1), rf"^{re.escape(right)} Nothing else changed in your folder\. git says: .*w\.big")
        self.assertRegex(self.bring(expect=1), r"^Nothing changed in your folder\. git says: .*w\.big")
        ended()
        self.assertEqual(json.loads(self.home.sia("project", "try", "front", "--json").stdout)["notes"][0], right.removesuffix("."))
        ended()
        a = {**self.k.runs.get("a-0001"), "project": {"name": "front"}}
        for _ in range(2):  # at its start, and before its work is merged
            project_flow._take_newer(self.k, a, self.p)
        self.assertEqual(project_flow._done(a, "It is merged.").ending.reason, f"Done. It is merged. {right}")
        self.assertEqual((self.on_the_disk(work), self.left(work)), (before, []))
        ended()
        git(work, "config", "filter.net.smudge", "cat")
        self.assertEqual((self.bring(), self.left(work)), (f"{right} #1 is in {work} now.", []))

    def test_ctrl_c_leaves_nothing_half_done_and_says_what_is_there_now(self):
        self.addCleanup(signal.signal, signal.SIGINT, signal.signal(signal.SIGINT, signal.default_int_handler))  # also where the tests run in the background
        work, before = self.half("kill -INT $PPID $(ps -o ppid= -p $PPID); sleep 1; cat", {"app.txt": B, "a/new.txt": "SIA\n"})
        self.assertEqual(self.bring(expect=1), "Nothing changed in your folder. You stopped it.")
        self.assertEqual((self.on_the_disk(work), self.left(work), (work / ".git/sia-coming").exists()), (before, [], False))
        git(work, "config", "filter.net.smudge", "cat")
        real = project_tree._their_git

        def stopped(folder, *args, **how):
            """At the end of git, when all of it has come."""
            said = real(folder, *args, **how)
            if args[0] == "merge":
                raise KeyboardInterrupt
            return said
        with mock.patch.object(project_tree, "_their_git", stopped):
            self.assertEqual(own_folder.command(self.k, "bring", "front", False, ()), (0, f"#1 is in {work} now."))
            self.finished({"two.txt": "SIA\n"})
            with mock.patch.object(project_tree, "_settle", side_effect=KeyboardInterrupt):  # a second time, while SIA settles it
                self.assertEqual(own_folder.command(self.k, "bring", "front", False, ()),
                                 (1, "You stopped it before SIA was done. Do this again, and SIA goes on from there."))
        self.assertEqual((self.starts(), self.left(work), (work / "app.txt").read_text(), (work / "two.txt").read_text()), ("", [], B, "SIA\n"))

    def test_a_copy_that_was_cut_off_is_not_taken_for_your_file(self):
        """Where the disk has no second name for a file it is put back as a copy, and SIA can be ended in the middle of that too."""
        long, real = "".join(f"line {n}\n" for n in range(2000)), shutil.copy2
        for since in ({}, {"notes/a.txt": "typed since\n"}):
            with self.subTest(since):
                self.setUp()
                work, before = self.half(self.kill("SIA", "git"), {"notes/a.txt": "SIA\n"}, {"notes/a.txt": long})
                self.ended()

                def cut_off(file, to, **how):
                    if Path(os.fsdecode(file)).read_text() == long:
                        Path(os.fsdecode(to)).write_text(long[:5000])
                        raise Ended.Now
                    return real(file, to, **how)
                with mock.patch.object(os, "link", side_effect=OSError(errno.EXDEV, "Cross-device link")):
                    with mock.patch.object(shutil, "copy2", cut_off), self.assertRaises(Ended.Now):
                        project_tree.mend(work)
                    self.put(work, since)
                    project_tree.mend(work)
                self.assertEqual({x: y[0].decode() for x, y in self.on_the_disk(work).items()}, {**{x: y[0].decode() for x, y in before.items()}, **since})

    @unittest.skipUnless(hasattr(os, "chflags"), "only a Mac locks a file")
    def test_what_is_locked_in_the_finder_is_named_and_the_work_comes_once_it_is_unlocked(self):
        work = self.connected(files={"brief.txt": "mine\n", "docs/a.txt": "mine\n"})
        self.finished({"brief.txt": "SIA\n", "docs/new.txt": "SIA\n"})
        self.finished({"other.txt": "SIA\n"})
        before = self.on_the_disk(work)
        for x in ("brief.txt", "docs"):
            with self.subTest(x):
                os.chflags(work / x, stat.UF_IMMUTABLE)
                self.addCleanup(lambda x=x: (work / x).exists() and os.chflags(work / x, 0))
                said, now = self.bring(expect=1), (self.starts(), self.on_the_disk(work), self.left(work))
                os.chflags(work / x, 0)
                self.assertEqual(said, f"Nothing changed in your folder. {x} is locked, and SIA's work changes it. In the Finder, choose Get Info for it, take "
                                       "away the tick at Locked, and do this again. Without #1 the others can come in. To leave it out:\n"
                                       "    sia project leave-out front 1")
                self.assertEqual(now, ("", before, []))
        self.assertEqual((self.bring(), self.left(work)), (f"#1 and #2 are in {work} now.", []))

    @unittest.skipUnless(sys.platform == "darwin", "only a Mac has such a rule for one file")
    def test_what_sia_may_not_delete_holds_up_nothing(self):
        work = self.connected(files={"brief.txt": "mine\n"})
        self.finished({"brief.txt": "SIA\n", "app.txt": B})
        before = self.on_the_disk(work)
        subprocess.run(["chmod", "+a", "everyone deny delete", str(work / "brief.txt")], check=True)
        self.addCleanup(subprocess.run, ["chmod", "-R", "-N", str(self.home.path)])
        for _ in range(2):
            self.assertRegex(self.bring(expect=1), r"^Nothing changed in your folder\. git says: .*brief\.txt.*\. SIA took back what had come by then\.")
            self.assertEqual((self.starts(), self.on_the_disk(work), self.left(work)), ("", before, []))
        subprocess.run(["chmod", "-N", str(work / "brief.txt")], check=True)
        self.assertEqual((self.bring(), self.left(work)), (f"#1 is in {work} now.", []))
        self.assertEqual([x.name for x in (work / ".git").glob("sia-*")], [], "it goes once SIA may delete it")

    @unittest.skipIf(os.geteuid() == 0, "root may read and write everything")
    def test_where_it_cannot_be_taken_back_that_is_said_until_it_can(self):
        """What can be put right is, all the same: also the file that git had taken away."""
        work, before = self.half("chmod 555 shut; false", {"app.txt": B, "shut/a.txt": "SIA\n", "shut/new.txt": "SIA\n"}, {"shut/a.txt": "mine\n"})
        still = rf"SIA is not done with what it was bringing into {work}: \[Errno 13\] Permission denied: '{work}/shut/.+'\. Put that right and do " \
                rf"this again, and SIA goes on from there\. What stood there before is in {work}/\.git/sia-coming"
        self.assertRegex(self.bring(expect=1), rf"^git says: .*w\.big.*\. {still}\.$")
        self.assertRegex(self.starts(), rf"^{still}$")
        self.assertRegex(self.bring(expect=1), rf"^{still}\.$")
        self.assertEqual({x for x, now in self.on_the_disk(work).items() if now != before.get(x)}, {"shut/a.txt", "shut/new.txt"})
        self.assertEqual(self.history(work)[0], "t: mine")
        (work / "shut").chmod(0o755)
        self.assertEqual((self.starts(), self.on_the_disk(work), self.left(work), (work / ".git/sia-coming").exists()), ("", before, [], False))

    def test_what_had_come_when_the_computer_went_off_is_taken_back_and_what_you_did_since_stays(self):
        long = "".join(f"line {n}\n" for n in range(2000))
        changed = ("app.txt", "cut.txt", "empty.txt", "shorter.txt")
        work, before = self.half(self.kill("SIA", "git"), {**dict.fromkeys(changed, long), "a/new.txt": "SIA\n", "away.txt": None, "cut-new.txt": long,
                                                                          "typed.txt": "SIA\n"}, {**dict.fromkeys(changed, A), "away.txt": "mine\n"})
        self.ended()
        self.assertEqual((sorted(set(before) - set(self.on_the_disk(work))), (work / "app.txt").read_text()), (["away.txt", "w.big"], long),
                         "it was in the middle")
        self.assertFalse((work / ".git/index.lock").exists())
        self.put(work, {"cut.txt": long[:4096], "cut-new.txt": long[:8192], "empty.txt": ""})  # as git leaves what it was just writing
        yours = {"shorter.txt": long[:-10], "typed.txt": "typed since\n"}
        self.put(work, yours)
        self.assertEqual(self.starts(), "")
        there = self.on_the_disk(work)
        self.assertEqual({x: there.pop(x)[0].decode() for x in yours}, yours)
        self.assertEqual((there, (work / "a").exists()), ({x: was for x, was in before.items() if x not in yours}, False))
        self.assertEqual((git(work, "show", "--format=%s", "--name-only", "HEAD").split("\n\n"), self.left(work)),
                         (["Saved before SIA works on #2", "shorter.txt\ntyped.txt\n"], []))
        self.assertEqual([(e["attempt"], e["project"], e["files"]) for e in self.events("project_bring_mended")], [("a-0002", "front", 7)])

    def test_git_that_goes_on_after_sia_was_ended_is_waited_for(self):
        goes = self.home.path / "goes"
        work, _ = self.half(f"{self.kill('SIA')}; sleep 2; {self.until(goes)}", {"app.txt": B})  # long enough for git to tell how far it is
        self.ended()
        still = f"What SIA brought into {work} before is still coming in. Do this again in a minute. If SIA says the same then, restart the computer first"
        self.assertEqual((self.bring(expect=1), self.starts(), self.history(work)[0]), (f"{still}.", still, "t: mine"))
        goes.touch()
        for _ in range(200):
            if (said := self.starts()) != still:
                break
            time.sleep(0.05)
        self.assertEqual((said, self.history(work)[0], self.left(work)), ("", "SIA Kernel: SIA: Order 1 (a-0001)", []))
        self.assertEqual(self.bring(), f"There is nothing to bring in: no finished work waits for {work}.")

    def test_what_you_did_with_git_before_the_next_one_stays(self):
        """Also where SIA makes no commits itself."""
        goes = self.home.path / "goes"
        for ends in (True, False):
            with self.subTest(git_was_ended_too=ends):
                self.setUp()
                kills = self.kill("SIA", "git") if ends else f"{self.kill('SIA')}; {self.until(goes)}"
                work, _ = self.half(kills, {"a.txt": "SIA\n", "app.txt": B}, saves=False)
                self.ended()
                if ends:
                    git(work, "add", "a.txt")
                    git(work, "commit", "-q", "-m", "I take this one")
                    self.assertEqual((self.starts(), (work / "app.txt").read_text(), (work / "w.big").read_text(), self.left(work)), ("", A, "mine\n", []))
                    self.assertEqual((self.history(work)[0], (work / "a.txt").read_text()), ("t: I take this one", "SIA\n"))
                    continue
                self.put(work, {"app.txt": "staged\n"})
                git(work, "add", "app.txt")
                goes.touch()
                while "still coming in" in self.starts():
                    time.sleep(0.05)
                self.assertEqual((self.left(work), git(work, "show", ":app.txt")), (["M  app.txt"], "staged\n"))

    def came(self, comes: dict, files: dict | None = None, **how) -> Path:
        """A folder into which this came, and SIA was ended before it did anything more."""
        work, _ = self.half("cat", comes, files, **how)
        with mock.patch.object(project_tree, "_settle", side_effect=Ended.Now), contextlib.suppress(Ended.Now):
            own_folder.command(self.k, "bring", "front", False, ())
        self.assertEqual(self.history(work)[0], "SIA Kernel: SIA: Order 1 (a-0001)")
        return work

    def test_a_commit_that_you_make_after_all_of_it_had_come_does_not_take_it_out(self):
        for how, staged in ((("--", "own.txt"), []), (("-a",), ["A  a/new.txt"]),
                            ((), ["A  a/new.txt", "M  app.txt", "D  away.txt", "M  w.big", "M  z.txt"])):
            with self.subTest(how):
                self.setUp()
                work = self.came({"app.txt": B, "a/new.txt": "SIA\n", "away.txt": None}, {"away.txt": "mine\n", "own.txt": "mine\n"}, saves=False)
                there = self.on_the_disk(work)
                self.put(work, {"own.txt": "typed\n"})
                git(work, "add", "own.txt")
                git(work, "commit", "-q", "-m", "by hand", *how)
                self.assertEqual((self.starts(), self.left(work), self.history(work)[0]), ("", staged, "t: by hand"))
                now = self.on_the_disk(work)
                self.assertEqual({**now, "own.txt": 0}, {**there, "own.txt": 0})

    def test_what_you_took_back_in_a_commit_since_does_not_come_again(self):
        """After all of it had come: what SIA had changed, made and taken away."""
        for revert in (True, False):
            with self.subTest(revert=revert):
                self.setUp()
                work = self.came({"app.txt": B, "a/new.txt": "SIA\n", "away.txt": None}, {"away.txt": "mine\n"})
                if revert:
                    git(work, "reset", "-q", "--hard")
                    git(work, "revert", "--no-edit", "HEAD")
                else:
                    self.put(work, {"app.txt": A, "a/new.txt": None, "away.txt": "mine\n"})
                    git(work, "add", "-A")
                    git(work, "commit", "-q", "-m", "not that")
                there, last = self.on_the_disk(work), self.at(work)
                self.assertEqual((self.starts(), self.on_the_disk(work), self.left(work), self.at(work)), ("", there, [], last))

    def test_what_the_disk_did_not_have_yet_when_the_computer_went_off_is_written_again(self):
        """git was at its end by then. A file whose text had not gone to the disk is empty afterwards, or ends with a whole page of it."""
        long = "".join(f"line {n}\n" for n in range(2000))
        work = self.came({".gitattributes": "*.big filter=net\n*.crlf eol=crlf\n", "gone/run.sh": "SIA\n", "docs/new.txt": "SIA\n", "typed.txt": "SIA\n",
                          **dict.fromkeys(("app.txt", "cut.crlf", "shorter.txt", "taken.txt"), long)}, {"app.txt": A, "taken.txt": A})
        there, own = self.on_the_disk(work), work / ".git/sia-coming/index"
        self.put(work, {".gitattributes": "", "app.txt": "", "gone/run.sh": None, "docs/new.txt": None})
        (work / "cut.crlf").write_bytes(there["cut.crlf"][0][:8192])
        (work / "gone").rmdir()
        own.write_bytes(own.read_bytes()[:-9000] if own.stat().st_size > 9000 else b"")
        yours = {"shorter.txt": long[:-10], "typed.txt": "typed since\n", "taken.txt": None}
        self.put(work, yours)
        git(work, "rm", "-q", "--cached", "taken.txt")
        (work / "docs").rmdir()
        (work / "docs").write_text("a file of mine\n")
        self.assertEqual(self.starts(), "")
        now = self.on_the_disk(work)
        self.assertEqual({x: now.get(x, there[x])[:2] for x in there if x not in (*yours, "docs/new.txt")},
                         {x: was[:2] for x, was in there.items() if x not in (*yours, "docs/new.txt")})
        self.assertEqual({x: now[x][0].decode() if x in now else None for x in (*yours, "docs")}, {**yours, "docs": "a file of mine\n"})
        self.assertEqual((git(work, "show", "--format=%s", "--name-only", "HEAD").split(), self.left(work)),
                         (["Saved", "before", "SIA", "works", "on", "#2", "docs", "docs/new.txt", "shorter.txt", "taken.txt", "typed.txt"], []))

    def test_the_disk_has_all_of_it_before_sia_forgets_what_stood_there(self):
        for smudge, code in (("cat", 0), ("false", 1)):
            with self.subTest(smudge):
                self.setUp()
                work, _ = self.half(smudge, {"app.txt": B, "a/new.txt": "SIA\n"})
                note, synced, real = work / ".git/sia-coming/what", set(), os.fsync

                def fsync(file: int) -> None:
                    real(file)
                    if note.exists():
                        synced.add(os.fstat(file).st_ino)
                with mock.patch.object(project_tree.os, "fsync", fsync):
                    self.assertEqual(own_folder.command(self.k, "bring", "front", False, ())[0], code)
                there = [work / x for x in (".", "a", "a/new.txt", "app.txt", "w.big", "z.txt")]
                self.assertEqual([x for x in there if x.exists() and x.stat().st_ino not in synced], [])

    def test_a_disk_that_cannot_be_asked_for_that_holds_up_nothing_and_one_that_could_not_write_does(self):
        work, _ = self.half("cat", {"app.txt": B})
        for why, code, says in ((errno.EIO, 1, "SIA is not done with what it was bringing into"), (errno.EACCES, 0, f"#1 is in {work} now.")):
            def fsync(file: int, why=why) -> None:
                if (work / ".git/sia-coming/what").exists():
                    raise OSError(why, os.strerror(why))
            with self.subTest(says), mock.patch.object(project_tree.os, "fsync", fsync):
                done, said = own_folder.command(self.k, "bring", "front", False, ())
                self.assertEqual((done, says in said), (code, True), said)

    def test_where_sias_own_note_is_damaged_a_run_goes_on_and_you_hear_what_to_do(self):
        work = self.came({"app.txt": B})
        for text in ("", "\0" * 90):
            (work / ".git/sia-coming/what").write_text(text)
            said = (f"SIA was cut off while it brought work into {work}, and its note of what that was is damaged, so it cannot put that right by itself. "
                    f"Look whether your files are as you want them. The old ones are in {work}/.git/sia-coming, under numbers. Then move that folder to "
                    "another place, and do this again")
            self.assertEqual((self.starts(), self.bring(expect=1)), (said, f"{said}."))
        shutil.move(work / ".git/sia-coming", self.home.path)
        self.assertEqual((self.starts(), (work / "app.txt").read_text()), ("", B))

    def test_wherever_it_is_ended_the_next_one_leaves_all_of_it_or_nothing(self):
        """Before each change on the disk that SIA itself makes, also in the next one."""
        work, _ = self.half("cat", {"app.txt": B, "a/new.txt": "SIA\n", "away.txt": None, "empty.txt": "SIA\n", "button.txt": None, "Button.txt": "mine\n"},
                            {"away.txt": "mine\n", "empty.txt": "", "button.txt": "mine\n"})
        comes, copy = self.at(self.copy), self.home.path / "one of them"
        git(work, "fetch", "-q", str(self.copy), "main")
        for how in ("cat", "false"):  # git brings all of it, and it breaks off
            git(work, "config", "filter.net.smudge", how)
            texts, ended = {x: y[0] for x, y in self.on_the_disk(work).items()}, 0
            for n in range(1, 99):
                shutil.rmtree(copy, ignore_errors=True)
                shutil.copytree(work, copy, symlinks=True)
                with contextlib.suppress(limits.ConfigError), Ended(copy, n) as first:
                    project_tree.forward(copy, comes)
                if not first.now:
                    break
                with Ended(copy, n // 2) as second:
                    project_tree.mend(copy)
                project_tree.mend(copy)
                ended += second.now
                there = {x: y[0] for x, y in self.on_the_disk(copy).items()}
                if self.at(copy, "HEAD") == comes:
                    self.assertEqual((there["app.txt"], "away.txt" in there, there.get("Button.txt")), (B.encode(), False, b"mine\n"), (how, n))
                else:
                    self.assertEqual(there, texts, (how, n))
                self.assertEqual((self.left(copy), (copy / ".git/sia-coming").exists()), ([], False), (how, n))
            self.assertGreater(ended, 3, "it was ended twice")

    def test_what_git_keeps_out_of_the_folder_stays_out_when_something_comes(self):
        """As after `git sparse-checkout`."""
        work = self.connected(files={"web/a.txt": "a\n", "far/b.txt": "b\n"})
        git(work, "sparse-checkout", "set", "web")
        self.finished({"web/a.txt": "SIA\n", "far/b.txt": "SIA\n", "far/new.txt": "SIA\n"})
        self.assertEqual((self.bring(), (work / "far").exists(), self.left(work)), (f"#1 is in {work} now.", False, []))
        self.put(work, {"web/a.txt": "mine\n"})
        self.assertEqual((self.starts(), self.files(self.copy)), ("", ["README.md", "app.txt", "far/b.txt", "far/new.txt", "web/a.txt"]))

    def test_what_git_keeps_out_of_the_folder_does_not_read_as_taken_back(self):
        """Nobody can tell there whether a commit took SIA's work back or only did not know of it. So it is staged, and the person sees it."""
        work = self.connected(saves=False, files={"web/a.txt": "a\n", "web/own.txt": "mine\n", "far/b.txt": "b\n", "far/c.txt": "c\n"})
        git(work, "sparse-checkout", "set", "web")
        self.finished({"web/a.txt": "SIA\n", "far/b.txt": "SIA\n", "far/c.txt": None, "far/new.txt": "SIA\n"})
        with mock.patch.object(project_tree, "_settle", side_effect=Ended.Now), contextlib.suppress(Ended.Now):
            own_folder.command(self.k, "bring", "front", False, ())
        self.put(work, {"web/own.txt": "typed\n"})
        git(work, "add", "web/own.txt")
        git(work, "commit", "-q", "-m", "with an old index")
        self.assertEqual((self.starts(), self.left(work)), ("", ["M  far/b.txt", "D  far/c.txt", "A  far/new.txt", "M  web/a.txt"]))

    def test_nothing_comes_while_another_program_works_with_git_there(self):
        work, before = self.half("cat", {"app.txt": B})
        lock = work / ".git/index.lock"
        lock.touch()
        self.assertEqual(self.bring(expect=1), f"Nothing changed in your folder. Another program works with git in {work} now, or was ended while it did. "
                                               f"Once none does any more, delete {lock} if it is still there, and do this again.")
        self.assertEqual((self.on_the_disk(work), self.at(work)), (before, self.at(self.copy, "main^")))
        lock.unlink()
        self.assertEqual(self.bring(), f"#1 is in {work} now.")

    def test_what_comes_while_you_make_a_commit_is_taken_back_too(self):
        work, before = self.half("cat", {"app.txt": B})
        yours = git(work, "-c", "user.name=t", "-c", "user.email=t@t", "commit-tree", "-p", "main", "-m", "by hand", "main^{tree}").strip()
        git(work, "config", "filter.net.smudge", f"git update-ref refs/heads/main {yours}; cat")
        self.assertIn("SIA took back what had come by then", self.bring(expect=1))
        self.assertEqual((self.on_the_disk(work), self.at(work), self.left(work)), (before, yours, []))

    def test_one_that_was_cut_off_is_finished_by_the_next(self):
        """What is at its place while another git works there stops it at just that step."""
        work = self.connected(files={"old.txt": "old\n"})
        self.put(work, {"app.txt": B, "new.txt": "mine\n", "old.txt": None})
        was = self.at(work)
        for lock in ("index.lock", "refs/heads/main.lock"):
            with self.subTest(lock):
                (work / ".git" / lock).touch()
                self.assertRegex(self.starts(), rf"^git says: .*{lock}")
                self.assertRegex(self.bring(expect=1), r"^Nothing changed in your folder\. git says: ")
                (work / ".git" / lock).unlink()
                self.assertEqual((self.at(work), self.at(self.copy), (work / "app.txt").read_text()), (was, was, B))
        self.assertEqual((self.starts(), self.left(work), self.at(work, "HEAD^"), self.at(self.copy)), ("", [], was, self.at(work)))
        self.assertEqual(self.files(work), ["README.md", "app.txt", "new.txt"])

    def test_a_commit_that_you_make_just_then_stays(self):
        work = self.connected(files={".gitattributes": "*.big filter=slow\n"})
        self.put(work, {"a.big": "mine\n"})
        yours = git(work, "-c", "user.name=t", "-c", "user.email=t@t", "commit-tree", "-p", "main", "-m", "by hand", "main^{tree}").strip()
        git(work, "config", "filter.slow.clean", f"git update-ref refs/heads/main {yours}; cat")
        self.assertRegex(self.starts(), "^git says: .*cannot lock ref")
        self.assertEqual((self.at(work), self.at(self.copy)), (yours, yours))
        git(work, "config", "--unset", "filter.slow.clean")
        self.assertEqual((self.starts(), self.history(work)[:2], self.left(work)), ("", ["SIA Kernel: Saved before SIA works on #2", "t: by hand"], []))

    def test_what_the_environment_says_of_git_does_not_count(self):
        work, other = self.connected(), self.workdir(self.home.path / "other", {"OTHER.md": "mine\n"})
        self.put(work, {"app.txt": B})
        with mock.patch.dict(os.environ, {"GIT_DIR": str(other / ".git"), "GIT_AUTHOR_NAME": "Nobody", "GIT_INDEX_FILE": str(other / ".git/index")}):
            self.assertEqual(self.starts(), "")
        self.assertEqual((self.history(work)[0], self.left(work)), ("SIA Kernel: Saved before SIA works on #1", []))
        self.assertEqual((self.history(other), self.left(other)), (["t: what it had"], []))

    def test_a_git_that_does_not_end_holds_up_no_run(self):
        work = self.connected(files={".gitattributes": "*.big filter=slow\n"})
        git(work, "config", "filter.slow.clean", "sleep 5")
        self.put(work, {"a.big": "mine\n"})
        before = self.at(work), self.left(work)
        with mock.patch.object(publish, "GIT_TIMEOUT_SECONDS", 1):
            self.assertEqual(self.starts(), "git did not finish within 1 seconds")
        self.assertEqual((self.at(work), self.left(work)), before)

    @unittest.skipIf(os.geteuid() == 0, "root may read and write everything")
    def test_where_sia_may_not_read_or_write_it_goes_on_from_the_last_commit(self):
        work = self.connected()
        self.put(work, {"app.txt": B, "shut.txt": "mine\n"})
        was = self.at(work)
        for shut, why in ((work / "shut.txt", rf"^SIA cannot read all of {work}: shut\.txt cannot be opened\."), (work / ".git/objects", "^git says: .*permission"),
                          (work / ".git/index", rf"^git says: .*index|^SIA cannot save what is in {work} ")):
            with self.subTest(shut.name):
                shut.chmod(0o500 if shut.is_dir() else 0)
                try:
                    said = self.starts()
                finally:
                    shut.chmod(0o755 if shut.is_dir() else 0o644)
                self.assertRegex(said, why)
                self.assertEqual((self.at(work), self.at(self.copy)), (was, was))

    def test_a_full_disk_holds_up_no_run(self):
        work = self.connected()
        self.put(work, {"app.txt": B})
        with mock.patch.object(project_tree.shutil, "copy2", side_effect=OSError(errno.ENOSPC, "No space left on device")):
            self.assertEqual(self.starts(), f"SIA cannot save what is in {work} ([Errno {errno.ENOSPC}] No space left on device)")
        self.assertEqual((self.starts(), self.last(self.copy)["app.txt"]), ("", B))

    def test_very_much_that_is_new_is_not_saved(self):
        work = self.connected(files={"large.txt": "much of what was there\n" * 9})
        self.put(work, {"new.txt": "123456\n", "more.txt": "123456\n", "large.txt": "changed\n" * 90})
        with mock.patch.object(project_tree, "MOST_NEW", 13):
            self.assertRegex(self.starts(), rf"^{work} has \d+ MB of new files, and SIA saves at most \d+ MB of them at once, so move away what the project does not need, or name it in \.gitignore$")
        self.assertEqual(self.history(work)[0], "t: mine")
        with mock.patch.object(project_tree, "MOST_NEW", 14):
            self.assertEqual(self.starts(), "")

    def test_the_branch_that_sia_goes_by_is_saved_where_it_is_open(self):
        work = self.connected()
        (work / ".git/info/exclude").write_text("diary.txt\n")
        git(work, "checkout", "-q", "-b", "idea")
        self.put(work, {"app.txt": "of the idea\n"})
        self.assertEqual((self.starts(), self.at(work, "main"), self.left(work)), ("", self.at(work, "idea"), [" M app.txt"]), "it is open nowhere")
        tree = self.home.path / "a worktree"
        git(work, "worktree", "add", "-q", str(tree), "main")
        self.put(tree, {"app.txt": B, "diary.txt": "mine\n"})
        self.assertEqual((self.starts(), self.last(self.copy)), ("", {"README.md": "front end\n", "app.txt": B}))
        self.assertEqual((self.left(tree), self.left(work), (work / "app.txt").read_text()), ([], [" M app.txt"], "of the idea\n"))
        away = tree.rename(self.home.path / "away")
        said = self.starts()
        self.assertTrue(said.endswith(f"If you deleted it, tell git so first: `git -C {work} worktree remove '{tree}'`"), said)
        away.rename(tree)

    def test_what_git_keeps_out_of_the_folder_is_not_taken_for_deleted(self):
        """As after `git sparse-checkout`."""
        work = self.connected(files={"web/a.txt": "a\n", "far/b.txt": "b\n"})
        git(work, "sparse-checkout", "set", "web")
        self.assertFalse((work / "far").exists())
        self.put(work, {"web/a.txt": "mine\n"})
        self.assertEqual((self.starts(), self.files(self.copy)), ("", ["README.md", "app.txt", "far/b.txt", "web/a.txt"]))
        self.assertEqual((self.last(self.copy)["web/a.txt"], self.left(work)), ("mine\n", []))

    def test_a_file_that_you_told_git_to_leave_alone_stays_out(self):
        """As one that holds a password only on this computer."""
        work = self.connected(files={"a.ini": "none\n", "b.ini": "none\n"})
        git(work, "update-index", "--skip-worktree", "a.ini")
        git(work, "update-index", "--assume-unchanged", "b.ini")
        for text in (B, "again\n"):
            self.put(work, {"app.txt": text, "a.ini": "a secret\n", "b.ini": "a secret\n"})
            self.assertEqual((self.starts(), self.left(work)), ("", []))
            self.assertEqual(self.last(self.copy), {"README.md": "front end\n", "app.txt": text, "a.ini": "none\n", "b.ini": "none\n"})

    def test_a_change_in_the_moment_of_the_last_one_is_seen(self):
        """git knows a file by its size and time. Where both can be the same it goes by the time of its own index."""
        work = self.connected()
        git(work, "config", "core.trustctime", "false")
        for text in (A, B):
            self.put(work, {"app.txt": text})
            os.utime(work / "app.txt", ns=(10**18, 10**18))
            if text == A:
                git(work, "update-index", "--refresh")
                os.utime(work / ".git/index", ns=(10**18, 10**18))
        self.assertEqual((self.starts(), self.last(self.copy)["app.txt"]), ("", B))

    def test_a_folder_whose_name_changed_only_in_its_capitals_is_the_same_one(self):
        work = self.connected(files={"Docs/one.txt": "1\n"})
        if not (work / "docs").exists():
            self.skipTest("on this disk it is another one")
        (work / "Docs").rename(work / "docs")
        self.put(work, {"docs/two.txt": "2\n"})
        self.assertEqual((self.starts(), self.files(self.copy)), ("", ["Docs/one.txt", "Docs/two.txt", "README.md", "app.txt"]))

    def test_another_project_in_the_place_of_yours_gets_no_commit(self):
        self.connected()
        other = self.workdir(self.home.path / "other", {"OTHER.md": "another project\n"})
        self.write_config(lambda raw: raw["projects"]["front"].update(folder=str(other)))
        self.put(other, {"OTHER.md": "changed\n"})
        self.assertIn("shares no commit with SIA's copy of front", self.starts())
        self.assertIn("shares no commit with SIA's copy of front", self.bring(expect=1))
        self.assertEqual((self.history(other), self.left(other)), (["t: what it had"], [" M OTHER.md"]))


if __name__ == "__main__":
    unittest.main()
