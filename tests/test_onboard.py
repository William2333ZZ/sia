"""`sia project onboard`: one command puts a project on SIA the way a person did by hand; run again it changes
nothing and says so; with --dry-run it only says what it would do.

Fake agents and fake GitHub (one for SIA, one per project) in throwaway homes; nothing real is written.
One command reruns it: python3 -m unittest tests.test_onboard -v
"""

from __future__ import annotations

import json
import re
import shlex
import shutil
from pathlib import Path

from tests.linux_pretend import pretend_linux
from tests.test_line_package import Case as LineCase
from tests.test_parallel import impl_writes
from tests.test_projects import CHECK, git
from tests.test_seats import FAKE

FRONT = ("someone/sia-front", "--name", "front", "--check", CHECK)


def tree(root: Path) -> list[str]:
    """Every path under root but lock files (taking a lock to read is fine)."""
    return sorted(str(p.relative_to(root)) for p in root.rglob("*") if not p.name.endswith(".lock"))


class Case(LineCase):
    def onboard(self, *args: str, expect: int = 0) -> str:
        r = self.home.sia("project", "onboard", *args)
        self.assertNotIn("Traceback", r.stdout + r.stderr)
        self.assertEqual(r.returncode, expect, r.stdout + r.stderr)
        return r.stdout

    def raw(self) -> dict:
        return json.loads((self.home.kernel / "config.json").read_text())

    def labels(self) -> list:
        return self.home.gh._load().get("labels", [])

    def snapshot(self) -> tuple:
        """Everything onboarding may change: the Kernel config (bytes and time), installed Lines, events, SIA's labels."""
        cfg, lines, events = (self.home.kernel / x for x in ("config.json", "lines", "records/events.jsonl"))
        return (cfg.read_bytes(), cfg.stat().st_mtime_ns, sorted(map(str, lines.rglob("*"))) if lines.exists() else [],
                events.read_bytes() if events.exists() else b"", self.labels())

    def slots(self, *slots: dict) -> None:
        raw = self.raw()
        raw["agent"]["slots"], raw["parallel_attempts"] = list(slots), len(slots)
        (self.home.kernel / "config.json").write_text(json.dumps(raw, ensure_ascii=False))

    def workdir(self, work: Path, files: dict) -> Path:
        work.parent.mkdir(parents=True, exist_ok=True)
        git(self.home.path, "init", "-q", str(work))
        for rel, text in files.items():
            (work / rel).write_text(text)
        git(work, "add", "-A")
        git(work, "commit", "-q", "-m", "what it had")
        return work

    def trap(self, work: Path):
        """Makes work a partial clone, and names one program wherever git could start one there or write there. The
        function returned says what is there now, and that the program has not run."""
        ran, program = self.home.path / "ran", self.home.path / "program"
        program.write_text(f"#!/bin/sh\necho \"$0 $*\" >> {shlex.quote(str(ran))}\nexit 1\n")
        program.chmod(0o755)
        for hook in ("reference-transaction", "post-index-change", "post-checkout", "pre-auto-gc"):
            shutil.copy(program, work / ".git/hooks" / hook)
        for key, value in {"core.fsmonitor": program, "core.sshCommand": program, "core.pager": program, "credential.helper": program,
                           "filter.x.clean": program, "filter.x.process": program, "filter.x.required": "true", "diff.external": program,
                           "extensions.partialClone": "far", "remote.far.url": "git@far.invalid:x/y", "remote.far.promisor": "true",
                           "remote.far.uploadpack": program}.items():
            git(work, "config", key, str(value))
        (work / ".gitattributes").write_text("* filter=x\n")

        def now() -> dict:
            self.assertFalse(ran.exists(), ran.exists() and ran.read_text())
            return {str(p): (p.lstat().st_mtime_ns, p.lstat().st_ctime_ns, p.lstat().st_size) for p in (work, *work.rglob("*"))}
        return now


class Onboarding(Case):
    def test_one_command_then_the_first_order_lands_and_again_changes_nothing(self):
        self.home.setup({1: impl_writes({"app.txt": "home page\n"})}, parallel=2)
        self.seed({"README.md": "front end\n"})
        out = self.onboard(*FRONT)
        self.assertIn("Done: ", out)
        self.assertIn("The first Order", out)
        self.assertIn("project:front", out)
        self.assertEqual(self.raw()["projects"]["front"],
                         {"repo": "someone/sia-front", "branch": "main", "check": ["sh", "-c", "test -f app.txt"]})
        self.assertEqual(self.labels(), ["project:front"])
        before = self.snapshot()
        again = self.onboard(*FRONT)
        self.assertIn("Nothing changed", again)
        self.assertNotIn("Done: ", again)
        self.assertEqual(self.snapshot(), before)
        self.file_for("front")
        self.serve()
        (a,) = self.home.attempts()
        self.assertEqual(a["status"], "succeeded", a["reason"])
        self.assertEqual(self.files_on_main()["app.txt"], "home page\n")

    def test_a_failure_part_way_is_finished_by_running_it_again(self):
        self.home.setup({}, parallel=2)
        self.seed({"README.md": "front end\n"})
        self.home.gh.fail_next("create_label", 1)
        self.assertIn("Run the same command again", self.onboard(*FRONT, expect=1))
        self.assertIn("front", self.raw()["projects"], "what was done stays done")
        self.assertEqual(self.labels(), [])
        self.assertIn("Done: SIA's repo has the label project:front", self.onboard(*FRONT))
        self.assertEqual(self.labels(), ["project:front"])
        self.assertEqual([e["finished"] for e in self.home.events() if e["event"] == "project_onboarded"], [False, True])

    def test_looking_makes_nothing_in_the_kernel(self):
        """A dry run or a refusal leaves the Kernel's store as it was: not even an empty repo folder for the project."""
        self.home.setup({}, parallel=2)
        before = tree(self.home.kernel)
        self.assertIn("Will do: ", self.onboard("someone/brand-new", "--check", CHECK, "--dry-run"))
        self.assertIn("agent.slots", self.onboard("someone/brand-new", "--check", CHECK, "--seats", "5", expect=2))
        self.assertEqual(tree(self.home.kernel), before)

    def shared_line(self):
        """back runs on copy 1 of Line pages; front is registered; a package with a second copy of pages is at hand."""
        self.home.setup({}, parallel=2)
        self.seed({"README.md": "front end\n"})
        self.seed({"README.md": "back end\n"}, name="back")
        self.install(self.package({"tools/check.sh": "1"}, name="pages"))
        for name in ("front", "back"):
            r = self.home.sia("project", "add", name, f"someone/sia-{name}", "--check", CHECK)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.home.sia("project", "line", "back", "pages")
        return self.package({"tools/check.sh": "2"}, name="pages")

    def test_nothing_shared_moves_when_the_config_changed_meanwhile(self):
        from kernel import config, line_packages, onboard, supervisor
        pkg = self.shared_line()
        k = supervisor.Kernel(self.home.path)
        plan = onboard.look(k, "someone/sia-front", "front", line=str(pkg))
        with k.config.rewrite() as raw:  # someone else changes front's registration between the look and the change
            raw["projects"]["front"]["goal"] = "changed"
        with self.assertRaises(config.Unchanged):
            onboard._apply(k, plan)
        self.assertEqual(line_packages.line_current(k, "pages"), 1, "back's Line stays on the copy it runs on")
        self.assertNotIn("line", self.raw()["projects"]["front"])

    def test_nothing_shared_moves_when_the_config_cannot_be_written(self):
        from unittest import mock
        from kernel import filelock, line_packages, onboard, supervisor
        pkg = self.shared_line()
        k = supervisor.Kernel(self.home.path)
        plan = onboard.look(k, "someone/sia-front", "front", line=str(pkg))
        real = filelock.replace_text

        def disk_full(path, text):
            if Path(path).name == "config.json":
                raise OSError("No space left on device")
            real(path, text)
        with mock.patch.object(filelock, "replace_text", disk_full), self.assertRaises(OSError):
            onboard._apply(k, plan)
        self.assertEqual(line_packages.line_current(k, "pages"), 1, "the copy installed for it is put back")
        self.assertNotIn("line", self.raw()["projects"]["front"])

    def test_installing_a_line_names_every_project_that_starts_on_it(self):
        self.home.setup({}, parallel=2)
        self.seed({"README.md": "front end\n"})
        self.seed({"README.md": "back end\n"}, name="back")
        self.home.sia("project", "add", "back", "someone/sia-back", "--check", CHECK)
        self.config(line="pages")  # the home's default, not installed yet: back's Orders wait for it
        pkg = self.package({"tools/check.sh": "1"}, name="pages")
        plan = self.onboard(*FRONT, "--line", str(pkg), "--dry-run").split("The first Order")[0]
        self.assertIn("back are on this Line too", plan)
        self.assertIn("Orders are dispatched", plan)
        self.assertIn("SIA cannot undo it", plan)

    def test_dry_run_only_says_what_it_would_do(self):
        self.home.setup({}, parallel=2)
        self.seed({"README.md": "front end\n"})
        before = self.snapshot()
        out = self.onboard(*FRONT, "--line", str(self.package(name="pages")), "--dry-run")
        self.assertIn("Will do: ", out)
        self.assertIn("Line pages", out)
        self.assertNotIn("Done: ", out)
        self.assertEqual(self.snapshot(), before)
        self.assertNotIn("projects", self.raw())

    def test_a_public_or_unreachable_repo_is_refused_and_nothing_changes(self):
        self.home.setup({}, parallel=2)
        self.seed({"README.md": "front end\n"})
        gh = self.project_gh()
        before = self.snapshot()
        for change, said in (({"private": False}, "is a public repo"), ({"fail": {"git_remote": -1}}, "Cannot reach")):
            with self.subTest(said):
                data = gh._load()
                gh._write({**data, "private": True, "fail": {}, **change})
                self.assertIn(said, self.onboard(*FRONT, expect=2))
                self.assertEqual(self.snapshot(), before)

    def test_a_missing_branch_or_check_is_refused(self):
        self.home.setup({}, parallel=2)
        self.seed({"README.md": "front end\n"}, branch="master")
        self.assertIn("master", self.onboard(*FRONT, expect=2))
        self.assertIn("--check", self.onboard("someone/sia-front", "--name", "front", "--branch", "master", expect=2))
        self.assertNotIn("projects", self.raw())

    def test_a_project_is_found_again_by_its_repo_and_a_name_is_not_taken_twice(self):
        self.home.setup({}, parallel=2)
        self.seed({"README.md": "front end\n"})
        r = self.home.sia("project", "add", "front", "someone/sia-front", "--check", CHECK)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        out = self.onboard("someone/sia-front")
        self.assertIn("Project front", out)
        self.assertEqual(sorted(self.raw()["projects"]), ["front"])
        self.assertIn("is already registered", self.onboard("someone/other", "--name", "front", "--check", CHECK, expect=2))
        self.seed({"README.md": "back end\n"}, name="sia-back")
        self.onboard("someone/sia-back", "--check", CHECK)
        self.assertEqual(sorted(self.raw()["projects"]), ["front", "sia-back"])

    def test_orders_in_the_projects_own_repo(self):
        self.home.setup({}, parallel=2)
        self.seed({"README.md": "front end\n"})
        out = self.onboard(*FRONT, "--queue", "own")
        self.assertEqual(self.raw()["projects"]["front"]["queue"], "own")
        self.assertIn("sia approve front#", out)
        self.assertEqual(self.labels(), [], "an own queue needs no label in SIA's repo")
        self.assertIn("Nothing changed", self.onboard(*FRONT, "--queue", "own"))

    def test_seats_are_given_and_handed_back(self):
        self.home.setup({}, parallel=3)
        self.seed({"README.md": "front end\n"})
        self.assertIn("agent.slots", self.onboard(*FRONT, "--seats", "1", expect=2))
        self.slots(FAKE, FAKE, FAKE)
        self.onboard(*FRONT, "--seats", "1")
        self.assertEqual([s.get("agency") for s in self.raw()["agent"]["slots"]], [None, None, "front"])
        before = self.snapshot()
        self.assertIn("Nothing changed", self.onboard(*FRONT, "--seats", "1"))
        self.assertIn("At least one stays", self.onboard(*FRONT, "--seats", "3", expect=2))
        self.assertIn("0 or more", self.onboard(*FRONT, "--seats", "-1", expect=2))
        self.assertEqual(self.snapshot(), before)
        self.onboard(*FRONT, "--seats", "0")
        self.assertEqual([s.get("agency") for s in self.raw()["agent"]["slots"]], [None, None, None])

    def test_a_line_by_directory_is_installed_and_by_name_is_pinned(self):
        self.home.setup({}, parallel=2)
        self.seed({"README.md": "front end\n"})
        package = self.package({"tools/check.sh": "test -f app.txt"}, name="pages")
        self.onboard(*FRONT, "--line", str(package))
        self.assertTrue((self.home.kernel / "lines" / "pages" / "1" / "line").is_dir())
        self.assertEqual(self.raw()["projects"]["front"]["line"], "pages")
        before = self.snapshot()
        for again in (str(package), "pages"):
            self.assertIn("Nothing changed", self.onboard(*FRONT, "--line", again))
        self.assertEqual(self.snapshot(), before)
        self.assertIn("was ever installed", self.onboard(*FRONT, "--line", "nothing", expect=2))
        self.seed({"README.md": "back end\n"}, name="back")
        self.home.sia("project", "add", "back", "someone/sia-back", "--check", CHECK)
        self.home.sia("project", "line", "back", "pages")
        changed = self.package({"tools/check.sh": "test -f app.txt", "tools/new.sh": "x"}, name="pages")
        out = self.onboard(*FRONT, "--line", str(changed), "--dry-run")
        self.assertIn("copy 2", out)
        self.assertIn("back", out, "installing a new copy moves every project on that Line")


class LocalQueue(Case):
    def setUp(self):
        super().setUp()
        pretend_linux(self)

    def local_home(self, implementers=None) -> Path:
        """A home on the local queue, and a project directory with one commit."""
        self.home.setup(implementers or {}, parallel=1)
        raw = self.raw()
        raw["github"] = {"kind": "local"}
        (self.home.kernel / "config.json").write_text(json.dumps(raw, ensure_ascii=False))
        return self.workdir(self.home.path / "front", {"README.md": "front end\n"})

    def test_looking_makes_nothing_in_the_kernel(self):
        work = self.local_home()
        before = tree(self.home.kernel)
        self.assertIn("Will do: ", self.onboard(str(work), "--check", CHECK, "--dry-run"))
        self.assertIn("agent.slots", self.onboard(str(work), "--check", CHECK, "--seats", "5", expect=2))
        self.assertEqual(tree(self.home.kernel), before, "no local repo is made just to look")

    def test_another_directory_with_the_same_folder_name_is_another_project(self):
        work = self.local_home()
        self.onboard(str(work), "--check", CHECK)
        other = self.workdir(self.home.path / "elsewhere" / "front", {"OTHER.md": "another project\n"})
        before = tree(self.home.kernel)
        for args in ((str(other),), (str(other), "--name", "front")):
            out = self.onboard(*args, "--check", CHECK, expect=2)
            self.assertIn("shares no history", out)
            self.assertIn("--name", out)
        self.assertEqual(tree(self.home.kernel), before)
        out = self.onboard(str(other), "--name", "other-front", "--check", CHECK)
        self.assertEqual(self.raw()["projects"]["other-front"]["repo"], "local/other-front")
        (work / "more.md").write_text("wrote a bit more\n")  # the first directory moves on: still the same project
        git(work, "add", "-A")
        git(work, "commit", "-q", "-m", "one more commit")
        self.assertIn("Nothing changed", self.onboard(str(work), "--check", CHECK))

    def test_a_directory_that_parted_from_the_copy_is_refused_with_how_to_go_on_either_way(self):
        work = self.local_home()
        other = self.home.path / "elsewhere" / "front"
        git(self.home.path, "clone", "-q", str(work), str(other))
        for folder in (work, other):
            (folder / f"{folder.parent.name}.md").write_text("each goes its own way\n")
            git(folder, "add", "-A")
            git(folder, "commit", "-q", "-m", folder.parent.name)
        self.onboard(str(work), "--check", CHECK)
        before = tree(self.home.kernel)
        for args in ((str(other),), (str(other), "--name", "front")):
            out = self.onboard(*args, "--check", CHECK, expect=2)
            self.assertIn("another project", out)
            self.assertIn("--name", out)
        self.assertEqual(tree(self.home.kernel), before)
        self.onboard(str(other), "--name", "other-front", "--check", CHECK)  # another project
        pull = re.search(r"`(git -C .+ pull .+)`", out).group(1)             # the same one
        git(self.home.path, *shlex.split(pull)[1:])
        self.assertIn("Nothing changed", self.onboard(str(other), "--check", CHECK))

    def test_connecting_a_directory_again_only_reads_there(self):
        work, copy = self.local_home(), self.home.kernel / "state/projects/front/local.git"
        self.onboard(str(work), "--check", CHECK)
        ahead = self.home.path / "ahead"
        git(self.home.path, "clone", "-q", "-b", "main", str(copy), str(ahead))
        git(ahead, "commit", "-q", "--allow-empty", "-m", "a commit that the directory lacks")
        git(ahead, "push", "-q", str(copy), "HEAD:main")
        now = self.trap(work)
        before = now()
        self.assertIn("SIA's copy of the project is at commit", self.onboard(str(work)))
        self.assertEqual(now(), before)

    def test_a_directory_seeds_the_local_repo_and_the_first_order_lands(self):
        work = self.local_home({1: impl_writes({"app.txt": "home page\n"})})
        out = self.onboard(str(work), "--check", CHECK)
        self.assertIn("sia order add --project front", out)
        self.assertEqual(self.raw()["projects"]["front"]["repo"], "local/front")
        repo = self.home.kernel / "state" / "projects" / "front" / "local.git"
        head = git(work, "rev-parse", "HEAD").strip()
        self.assertEqual(git(repo, "--git-dir", str(repo), "rev-parse", "main").strip(), head)
        self.assertIn("Nothing changed", self.onboard(str(work), "--check", CHECK))
        body = self.home.path / "body.md"
        body.write_text("Acceptance: there is app.txt.")
        r = self.home.sia("order", "add", "--project", "front", "--title", "make the home page", "--body-file", str(body))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.home.sia("approve", "1").returncode, 0)
        r = self.home.sia("serve", "--until-idle", timeout=300)
        self.assertNotIn("Traceback", r.stdout + r.stderr)
        (a,) = self.home.attempts()
        self.assertEqual(a["status"], "succeeded", a["reason"])
        self.assertEqual(git(repo, "--git-dir", str(repo), "show", "main:app.txt"), "home page\n")
        self.assertIn(f"your own folder is as it was. To bring the change in, run there: git pull {repo} main", a["reason"])
        self.assertFalse((work / "app.txt").exists())


if __name__ == "__main__":
    import unittest
    unittest.main()
