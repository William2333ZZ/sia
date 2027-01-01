"""`sia project onboard`: one command puts a project on SIA the way a person did by hand; run again it changes
nothing and says so; with --dry-run it only says what it would do.

Fake agents and fake GitHub (one for SIA, one per project) in throwaway homes; nothing real is written.
One command reruns it: python3 -m unittest tests.test_onboard -v
"""

from __future__ import annotations

import json
import os
import re
import shlex
import shutil
import signal
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from kernel import claude_login, doctor, launcher, limits, onboard, project_tree, projects, publish, start
from kernel.supervisor import Kernel
from tests import at_terminal, test_orchestration
from tests.linux_pretend import pretend_linux
from tests.test_line_package import Case as LineCase
from tests.test_orchestration import SIA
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

    def data(self, *args: str, expect: int = 0) -> dict:
        """What it says to a program."""
        return json.loads(self.onboard(*args, "--json", expect=expect))

    def raw(self) -> dict:
        return json.loads((self.home.kernel / "config.json").read_text())

    def to_pass(self) -> list[dict]:
        """What a program hears of the projects whose tests have not passed yet."""
        return json.loads(self.home.sia("status", "--json").stdout)["tests_to_pass"]

    def passed(self) -> list[str]:
        """The projects whose tests passed when SIA ran them last, as a program hears it."""
        return [x["name"] for x in json.loads(self.home.sia("status", "--json").stdout)["tests_passed"]]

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

    def folder(self, *args: str, expect: int = 0, cwd: Path | None = None) -> str:
        """`sia project folder`, typed in the directory cwd."""
        r = subprocess.run([*SIA, "--home", str(self.home.path), "project", "folder", *args], cwd=cwd, capture_output=True, text=True)
        self.assertNotIn("Traceback", r.stdout + r.stderr)
        self.assertEqual(r.returncode, expect, r.stdout + r.stderr)
        return r.stdout

    def kept(self, name: str = "front") -> str | None:
        return self.raw()["projects"][name].get("folder")

    def on_disk(self, work: Path) -> dict:
        return {str(p): (p.lstat().st_mtime_ns, p.lstat().st_ctime_ns, p.lstat().st_size) for p in (work, *work.rglob("*"))}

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
            return self.on_disk(work)
        return now

    def where_agents_write(self, work: Path) -> list[Path]:
        """Copies of work in the folders of this home and of another one that agents write in, other ways to them, and two git
        worktrees somewhere else whose repository is there. An agent has written into one of them that it belongs to work."""
        impl, other, data, link, away, misled = (
            self.home.path / x for x in ("work/a-0001/impl", "other home", "Donn\u00e9es", "link", "away", "misled"))
        disk = self.home.path / "another/disk"
        disk.mkdir(parents=True)
        (self.home.path / "commands").symlink_to(disk)
        (other / "kernel").mkdir(parents=True)
        (other / "kernel/config.json").write_text("{}")
        (self.home.kernel / "config.json").write_text(json.dumps({**self.raw(), "mcode": {"data_dir": str(data)}}))
        copies = [impl, *(self.home.path / x for x in ("run/a-0001/001/tmp/x", "commands/7/x", "mcode-login/x")),
                  other / "work/a-0001/impl", other / "mcode-login/x", data / "x"]
        for copy in copies:
            shutil.copytree(work, copy)
        (impl / "src").mkdir()
        link.symlink_to(impl)
        for worktree in (away, misled):
            git(impl, "worktree", "add", "-q", "--detach", str(worktree))
        (impl / ".git/worktrees/misled/commondir").write_text(f"{work / '.git'}\n")
        on_a_mac = [self.home.path / "WORK/a-0001/impl", self.home.path / "Donne\u0301es/x",
                    Path("/System/Volumes/Data", *(data / "x").resolve().parts[1:])]
        return [*copies, impl / "src", link, away, misled, *(x for x in on_a_mac if x.exists())]

    def git_after(self, line: str):
        """Meanwhile git runs this line of shell first."""
        program = self.home.path / "bin/git"
        program.parent.mkdir(exist_ok=True)
        program.write_text(f"#!/bin/sh\n{line}\nexec {shlex.quote(shutil.which('git'))} \"$@\"\n")
        program.chmod(0o755)
        return mock.patch.dict(os.environ, PATH=f"{program.parent}:{os.environ['PATH']}")

    def refused_unread(self, said: str, folder: Path, command) -> None:
        """command() is refused with that text and changes nothing, and git was asked nothing about folder. Where its repository
        is may be asked, when only that is where agents write: git starts nothing for the answer."""
        told, before = self.home.path / "told", self.snapshot()
        told.write_text("")
        with self.git_after(f'echo "$*" >> {shlex.quote(str(told))}'):
            code, out = command()
        self.assertEqual((code, self.snapshot()), (2, before), out)
        self.assertIn(said, out)
        asked = [x for x in told.read_text().splitlines() if str(folder) in x or str(folder.resolve()) in x]
        self.assertEqual([x.split()[-2:] for x in asked],
                         [["rev-parse", "--absolute-git-dir"]] if folder.name in ("away", "misled") else [])


class Onboarding(Case):
    def test_one_command_then_the_first_order_lands_and_again_changes_nothing(self):
        self.home.setup({1: impl_writes({"app.txt": "home page\n"})}, parallel=2)
        self.seed({"README.md": "front end\n"})
        out = self.onboard(*FRONT)
        self.assertIn("Done: ", out)
        self.assertIn("`sia project try front` runs it once", out)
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
        self.assertIn("not done twice when you connect it again", self.onboard(*FRONT, expect=1))
        self.assertIn("front", self.raw()["projects"], "what was done stays done")
        self.assertEqual(self.labels(), [])
        self.assertIn("Done: SIA's repo has the label project:front", self.onboard(*FRONT))
        self.assertEqual(self.labels(), ["project:front"])
        self.assertEqual([e["finished"] for e in self.home.events() if e["event"] == "project_onboarded"], [False, True])
        self.home.gh.fail_next("create_label", 1)
        said = self.data("someone/other", "--check", CHECK, expect=1)
        self.assertRegex(said["says"], r"^Not fully connected: .+ not done twice when you connect it again\.$")
        self.assertEqual((said["name"], said["connected"], said["needs"]), ("other", False, ""))
        self.assertTrue([s for s in said["steps"] if s["change"] and s["text"].startswith("SIA's repo has the label project:other")], said)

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
                out = self.onboard(*FRONT, expect=2)
                self.assertIn(said, out)
                self.assertNotIn("no folder", out, "here that name is a repository's, also where there is such a folder")
                self.assertEqual(self.snapshot(), before)

    def public_repo(self) -> None:
        self.home.setup({}, parallel=2)
        claude_login.save_token(self.home.kernel, b"made up")  # its agents do not read the keychain
        self.seed({"README.md": "front end\n"})
        self.project_gh()._write({**self.project_gh()._load(), "private": False})

    def asked(self, *keys: str, expect: int, more: tuple = ()) -> str:
        """Onboarding front at a terminal; keys: what the person types at the question."""
        code, shown = at_terminal.run([*SIA, "--home", str(self.home.path), "project", "onboard", *FRONT, *more],
                                      [("May everyone read that? [y/n] ", x) for x in keys], seconds=30)
        self.assertNotIn("Traceback", shown)
        self.assertEqual(code, expect, shown)
        return shown

    def test_a_public_repo_is_connected_once_the_person_says_that_everyone_may_read_it(self):
        self.public_repo()
        before = self.snapshot()
        with self.subTest("where nothing can be asked, the way is named"):
            for more in ((), ("--dry-run",)):
                said = self.onboard(*FRONT, *more, expect=2)
                self.assertIn("run the same command with --public", said)
                for read in ("its commits and pull requests, with the Order's title, what changed and why, your check command, the programs "
                             "that did the work and, when your Orders are on GitHub, the name of their repository",
                             "on issues there, the Orders that SIA writes or changes, its questions, your answers and its reasons"):
                    self.assertIn(read, said, "what everyone could read")
            self.assertIn("run the same command with --public", self.asked(expect=2, more=("--dry-run",)), "a look only asks nothing")
            said = json.loads(self.asked(expect=2, more=("--json",)))
            self.assertEqual((said["needs"], said["steps"]), ("public", []), "nor does a program's question")
            self.assertRegex(said["says"], r"^someone/sia-front is a public repo, so everyone could read .+\.$")
            self.assertNotIn("--", said["says"])
        with self.subTest("no, and Ctrl-C"):
            self.assertIn("you do not want everyone to read what SIA writes there", self.asked("n", expect=2))
            self.assertIn("run the same command with --public", self.asked("\x03", expect=2))
            self.assertIn("run the same command with --public", self.asked("\x04", expect=2))
        self.assertEqual(self.snapshot(), before)
        with self.subTest("yes"):
            said = self.asked("what?", "y", expect=0)
            self.assertIn("someone/sia-front is a public repo. Everyone could read what SIA writes there", said)
            self.assertIn("Done: Everyone may read what SIA writes in someone/sia-front, as you said. Undo: `sia project public front no`", said)
            self.assertIn("someone/sia-front can be reached and is a public repo", said)
            self.assertEqual(self.raw()["projects"]["front"]["public"], "someone/sia-front")
        with self.subTest("again: no question, no change"):
            before = self.snapshot()
            self.assertIn("Already: Everyone may read what SIA writes", self.asked(expect=0))
            self.assertEqual(self.snapshot(), before)
        with self.subTest("the undo it names"):
            self.assertEqual(self.home.sia("project", "public", "front", "no").returncode, 0)
            self.assertNotIn("public", self.raw()["projects"]["front"])

    def test_with_the_option_nothing_is_asked_and_a_connected_project_gets_the_word_too(self):
        self.public_repo()
        self.project_gh()._write({**self.project_gh()._load(), "private": True})
        self.assertNotIn("Everyone may read", self.onboard(*FRONT))
        self.project_gh()._write({**self.project_gh()._load(), "private": False})
        self.assertIn("--public", self.onboard("someone/sia-front", expect=2))
        said = self.onboard("someone/sia-front", "--public", "--queue", "own")
        self.assertIn("Done: Everyone may read", said)
        self.assertIn("open an issue in someone/sia-front, which everyone can read, then", said)
        self.assertIn("Nothing changed", self.onboard("someone/sia-front"))
        with self.subTest("another branch of the repo is another project, and nothing was said of it"):
            git(self.remote(), "branch", "dev", "main")
            dev = ("someone/sia-front", "--name", "dev", "--branch", "dev", "--check", CHECK)
            self.project_gh("dev")._write({**self.project_gh()._load()})
            shutil.copytree(self.remote(), self.project_gh("dev")._repo(), dirs_exist_ok=True)
            self.assertIn("--public", self.onboard(*dev, expect=2))
        with self.subTest("the option belongs to onboard"):
            before = self.snapshot()
            r = self.home.sia("project", "add", "other", "someone/other", "--check", CHECK, "--public")
            self.assertEqual((r.returncode, self.snapshot()), (2, before))
            self.assertIn("`sia project public <name> yes`", r.stdout)

    def test_the_word_comes_with_what_to_do_while_agents_can_read_the_keychain(self):
        self.public_repo()
        with mock.patch.object(Kernel, "keychain", new_callable=mock.PropertyMock, return_value=True):
            code, said = onboard.command(Kernel(self.home.path), "someone/sia-front", check=CHECK, public=True)
        self.assertEqual(code, 0, said)
        self.assertIn("Note: SIA starts no Run while its agents can read this computer's keychain", said)

    def test_a_check_command_that_cannot_run_is_refused_with_the_reason(self):
        self.home.setup({}, parallel=2)
        self.seed({"README.md": "front end\n"})
        new, before = FRONT[:3], self.snapshot()
        self.assertIn("SIA tests each change with one command of yours", self.onboard(*new, expect=2))
        for typed, said in (("npm test; true", "With ;, a test that fails would not count"), ("sh -c 'exit 1", "No closing quotation"),
                            ("nosuchprogram", "finds no program nosuchprogram"), ("# npm test", "SIA needs a command"), ("CI=1", "SIA needs a command"),
                            ("env CI=1", "SIA needs a command"), ("CI=1 cd web", "cd by itself tests nothing"), ("(cd web)", "cd by itself tests nothing"),
                            ("cd web && cd ..", "cd by itself tests nothing"), ("CI=1 env python3", "python3 by itself tests nothing")):
            with self.subTest(typed):
                self.assertIn(said, self.onboard(*new, "--check", typed, expect=2))
        self.assertEqual(self.snapshot(), before)
        self.onboard(*new, "--check", "./only-in-the-repository.sh")
        for typed, said in (("npm test | tee log", "With |, a test"), ("", "")):
            raw = self.raw()
            raw["projects"]["front"]["check"] = ["nosuchprogram", "&&", "x"]
            (self.home.kernel / "config.json").write_text(json.dumps(raw))
            with self.subTest("one that is registered already stays, unless this run gives another", typed=typed):
                self.assertIn(said or "Nothing changed", self.onboard(FRONT[0], *(["--check", typed] if typed else []), expect=2 if typed else 0))
                self.assertEqual(self.raw(), raw)

    def test_a_new_project_takes_the_default_branch_of_its_repository(self):
        self.home.setup({}, parallel=2)
        self.seed({"README.md": "front end\n"}, branch="trunk")
        git(self.remote(), "symbolic-ref", "HEAD", "refs/heads/trunk")
        self.assertIn("SIA works on branch trunk of someone/sia-front, and tests each change with `", self.onboard(*FRONT, "--dry-run"))
        self.assertIn("branch dev does not exist; the repo has trunk", self.onboard(*FRONT, "--branch", "dev", expect=2))
        self.onboard(*FRONT)
        git(self.remote(), "branch", "next", "trunk")
        git(self.remote(), "symbolic-ref", "HEAD", "refs/heads/next")
        self.assertIn("Nothing changed", self.onboard(*FRONT), "a registered one keeps its own")
        self.onboard("someone/empty", "--check", CHECK)
        self.assertEqual({n: p["branch"] for n, p in self.raw()["projects"].items()}, {"front": "trunk", "empty": "main"})

    def test_an_address_on_github_names_the_repository_too(self):
        self.home.setup({}, parallel=2)
        self.onboard("https://github.com/someone/shop.git", "--check", CHECK)
        before = self.snapshot()
        self.assertEqual(self.raw()["projects"]["shop"]["repo"], "someone/shop")
        for typed in ("https://github.com/someone/shop", "https://github.com/someone/shop/", "someone/shop.git", "git@github.com:someone/shop.git"):
            self.assertIn("Nothing changed: shop is connected already", self.onboard(typed))
        self.assertIn("write owner/repo, or its address", self.onboard("https://example.com/someone/shop", expect=2))
        self.assertEqual(self.snapshot(), before)

    def test_a_missing_branch_or_check_is_refused(self):
        self.home.setup({}, parallel=2)
        self.seed({"README.md": "front end\n"}, branch="master")
        self.assertIn("master", self.onboard(*FRONT, "--branch", "main", expect=2))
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

    def test_a_project_is_taken_off_again_and_connected_again(self):
        self.home.setup({}, parallel=3)
        self.seed({"README.md": "front end\n"})
        self.slots(FAKE, FAKE, FAKE)
        before = self.raw()
        self.assertIn("Undo: `sia project remove front`", self.onboard(*FRONT, "--seats", "1"))
        connected = self.raw()
        r = self.home.sia("project", "remove", "front")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("SIA works on front no more. Nothing was deleted", r.stdout)
        self.assertIn("asks for its test command. Give it again then what else it had: a goal", r.stdout)
        self.assertEqual(self.raw(), {**before, "projects": {}})
        self.assertNotIn("front", self.home.sia("project", "list").stdout)
        self.onboard(*FRONT, "--seats", "1")
        self.assertEqual(self.raw(), connected)

    def test_only_a_connected_project_is_taken_off(self):
        self.home.setup({}, parallel=2)
        self.seed({"README.md": "front end\n"})
        self.onboard(*FRONT)
        before = self.snapshot()
        for words, said in (("remove",), "write `sia project remove <name>`"), (("remove", "shop"), "SIA has no project named shop. It has front."):
            r = self.home.sia("project", *words)
            self.assertEqual((r.returncode, self.snapshot()), (2, before), r.stdout + r.stderr)
            self.assertIn(said, r.stdout)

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


class YourOwnFolder(Case):
    """Where the person's own checkout of a project on GitHub is: said in the same step or later, and only for showing."""

    def setUp(self):
        super().setUp()
        self.home.setup({1: impl_writes({"app.txt": "home page\n"})}, parallel=2)
        self.seed({"README.md": "front end\n"})
        self.mine = self.checkout("my own checkout")

    def checkout(self, name: str, url: str = "https://github.com/someone/sia-front.git") -> Path:
        work = self.workdir(self.home.path / name, {"README.md": "front end\n"})
        git(work, "remote", "add", "origin", url)
        return work

    def test_connecting_a_repository_takes_it_in_the_same_step(self):
        before = self.snapshot()
        self.assertIn(f"Will do: SIA remembers {self.mine} as your own folder", self.onboard(*FRONT, "--folder", str(self.mine), "--dry-run"))
        self.assertIn("has no remote", self.onboard(*FRONT, "--folder", str(self.workdir(self.home.path / "other", {"a": "a"})), expect=2))
        self.assertEqual(self.snapshot(), before)
        self.assertIn("Undo: `sia project folder front`", self.onboard(*FRONT, "--folder", str(self.mine)))
        self.assertEqual(self.kept(), str(self.mine))
        self.assertEqual(json.loads(self.home.sia("project", "try", "front", "--json").stdout)["notes"], CLOSED[launcher.SYSTEM == "linux"],
                         "a try looks on GitHub, not there")
        before = self.snapshot()
        for again in ((), ("--folder", str(self.mine))):
            self.assertIn("Nothing changed", self.onboard(*FRONT, *again))
        self.assertEqual(self.snapshot(), before)

    def test_one_command_says_it_later_changes_it_and_forgets_it(self):
        self.onboard(*FRONT)
        without = self.raw()
        self.assertIn("your own folder: not known (`sia project folder`)", self.home.sia("project", "list").stdout)
        self.assertIn(f"SIA knows {self.mine} as your own folder of front, so that its page lists your git worktrees. Nothing else uses it.",
                      self.folder("front", ".", cwd=self.mine))
        self.assertEqual(self.kept(), str(self.mine))
        self.assertIn(f"your own folder: {self.mine}", self.home.sia("project", "list").stdout)
        tree_of_mine = self.home.path / "a worktree"
        git(self.mine, "worktree", "add", "-q", "--detach", str(tree_of_mine))
        self.folder("front", str(tree_of_mine))
        self.assertEqual(self.kept(), str(tree_of_mine), "a git worktree is a checkout too")
        self.assertIn(str(tree_of_mine), self.folder("front"))
        self.assertEqual(self.raw(), without)
        self.assertIn("knows no folder of yours", self.folder("front"))
        self.assertTrue((tree_of_mine / "README.md").is_file())

    def test_only_a_checkout_of_that_very_repository_is_taken(self):
        self.onboard(*FRONT)
        k = Kernel(self.home.path)
        for url, its in (("https://github.com/someone/sia-front", True), ("https://a-user:a-token@github.com/Someone/SIA-front.git/", True),
                         ("git@github.com:someone/sia-front.git", True), ("ssh://git@github.com/someone/sia-front.git", True),
                         ("ssh://git@ssh.github.com:443/someone/sia-front.git", True),
                         ("https://github.com/someone/sia-front-2.git", False), ("https://github.com/else/sia-front.git", False),
                         ("https://github.com.example.com/someone/sia-front.git", False), ("https://example.com/github.com/someone/sia-front", False),
                         ("git@example.com:someone/sia-front.git", False), ("/github.com:someone/sia-front", False)):
            with self.subTest(url):
                git(self.mine, "config", "remote.origin.url", url)
                k.project("folder", "front", None, "", None)
                code, said = k.project("folder", "front", str(self.mine), "", None)
                self.assertEqual((code, self.kept()), (0, str(self.mine)) if its else (2, None), said)
                self.assertNotIn("a-token", said)
        self.assertIn("(origin) is someone/sia-front on GitHub", said)
        git(self.home.path, *shlex.split(re.search("`git (.+)`", said)[1]))  # what it says to do
        self.folder("front", str(self.mine))
        self.assertEqual(self.kept(), str(self.mine), "any one of its remotes will do")

    def test_what_is_wrong_is_said_and_nothing_changes(self):
        self.onboard(*FRONT, "--folder", str(self.mine))
        (self.mine / "src").mkdir()
        before = self.snapshot()
        for args, said in ((("front", str(self.home.path / "nowhere")), "There is no folder"),
                           (("front", str(self.mine / "src")), "is not a git repository. Name the folder that has .git in it"),
                           (("back", str(self.mine)), "project back is not registered"), ((), "sia project folder <name> <your folder>"),
                           (("front", ""), "The folder is empty text"), (("front", "--folder", str(self.mine)), "--folder goes with `sia project onboard`")):
            with self.subTest(said):
                self.assertIn(said, self.folder(*args, expect=2, cwd=self.mine))
        self.assertIn("The folder is empty text", self.onboard(*FRONT, "--folder", "", expect=2))
        self.assertEqual(self.snapshot(), before)

    def test_a_folder_that_agents_write_is_refused_before_git_reads_it(self):
        self.onboard(*FRONT)
        k = Kernel(self.home.path)
        for folder in self.where_agents_write(self.mine):
            for command in (lambda: k.project("folder", "front", str(folder), "", None),
                            lambda: k.onboard(FRONT[0], folder=str(folder)), lambda: k.onboard(FRONT[0], folder=str(folder), dry_run=True)):
                with self.subTest(folder=folder):
                    self.refused_unread("that SIA works in. Name your own folder", folder, command)
        shutil.copytree(self.mine, self.home.path / "code/work/front")  # a folder of that name that is in no home
        self.folder("front", str(self.home.path / "code/work/front"))

    def test_what_is_typed_is_used_or_refused(self):
        """A word or an option that a command would pass over: SIA would work by something else than what the person wrote."""
        before = self.snapshot()
        said = self.onboard("someone/sia-front", "--check", "python3", "test.py", expect=2)
        self.assertIn('Put the whole command in quotes, such as --check "python3 test.py".', said)
        said = self.onboard("someone/sia-front", "--check", "python3", "-m", "unittest", "-v", "--name", "front", expect=2)
        self.assertIn('-m unittest -v stands apart from the test command. Put the whole command in quotes, such as --check "python3 -m unittest -v".', said)
        self.assertEqual(self.snapshot(), before)
        self.onboard(*FRONT)
        before = self.snapshot()
        for typed, said in ((("add", "front", "someone/sia-front", "--check", "npm", "run", "test"),
                             'run test stands apart from the test command. Put the whole command in quotes, such as --check "npm run test".'),
                            (("try", "front", "--check", "true"), "--check goes with `sia project onboard` or `sia project add`."),
                            (("remove", "front", "back"), "`sia project remove` does nothing with back."),
                            (("list", "--json"), "--json goes with `sia project onboard`, `sia project first-commit`, `sia project try`, `sia project bring`, `sia project leave-out` or `sia project offer`."),
                            (("add", "front", "someone/sia-front", "--check", CHECK, "--name", "other"), "--name goes with `sia project onboard`."),
                            (("public", "front", "--public"), "write `sia project public <name> yes`."),
                            (("goal", "front", "--dry-run"), "--dry-run goes with `sia project onboard`.")):
            with self.subTest(typed):
                r = self.home.sia("project", *typed)
                self.assertEqual((r.returncode, self.snapshot()), (2, before), r.stdout + r.stderr)
                self.assertRegex(r.stdout, "^Not changed: ")
                self.assertIn(said, r.stdout)

    def test_registering_it_again_keeps_the_folder_only_for_the_same_repository(self):
        self.onboard(*FRONT, "--folder", str(self.mine))
        for repo, code in (("someone/sia-front", 0), ("Someone/Sia-Front", 0), ("someone/another", 2)):
            r = self.home.sia("project", "add", "front", repo, "--check", CHECK)
            self.assertEqual((r.returncode, self.kept()), (code, str(self.mine)), r.stdout)
        self.assertIn("front is the project Someone/Sia-Front already", r.stdout)
        raw = self.raw()
        raw["projects"]["front"]["branch"] = 7  # one that nobody can read is written anew
        (self.home.kernel / "config.json").write_text(json.dumps(raw))
        self.assertEqual(self.home.sia("project", "add", "front", "someone/another", "--check", CHECK).returncode, 0)
        self.assertIsNone(self.kept())

    def test_git_only_reads_there(self):
        self.onboard(*FRONT)
        now = self.trap(self.mine)
        before = now()
        self.folder("front", str(self.mine))
        self.onboard(*FRONT, "--folder", str(self.mine))
        self.assertEqual(now(), before)

    def test_an_order_is_done_without_it_and_no_agent_hears_of_it(self):
        self.onboard(*FRONT, "--folder", str(self.mine))
        now = self.trap(self.mine)
        before = now()
        self.file_for("front")
        self.serve()
        (a,) = self.home.attempts()
        self.assertEqual((a["status"], now()), ("succeeded", before), a["reason"])
        said_in = {str(p.relative_to(self.home.path)) for p in self.home.path.rglob("*") if p.is_file() and self.mine not in p.parents
                   and str(self.mine).encode() in p.read_bytes()}
        self.assertEqual(said_in, {"kernel/config.json", "kernel/records/events.jsonl"})

    def test_a_folder_written_wrong_by_hand_stops_no_order(self):
        self.onboard(*FRONT)
        raw = self.raw()
        raw["projects"]["front"]["folder"] = ["not", "a", "folder"]
        (self.home.kernel / "config.json").write_text(json.dumps(raw))
        self.assertIn("your own folder: not known", self.home.sia("project", "list").stdout)
        self.file_for("front")
        self.serve()
        self.assertEqual([a["status"] for a in self.home.attempts()], ["succeeded"])


# What a try says beside its result when the tests ran and did not pass, and nobody said yet that they may install packages.
CLOSED = {True: ["If the tests install packages, allow that with:\n    sia project packages front yes"], False: []}
QUIET = "It printed nothing."
SILENT = f"{QUIET} If your tests print something when you run them, this command does not run them."


class Trying(Case):
    """`sia project try`: the test command once, as a Run runs it, for no Run and with nothing left behind."""
    linux = launcher.SYSTEM == "linux"

    def setUp(self):
        super().setUp()
        self.home.setup({}, parallel=2)
        self.seed({"README.md": "front end\n"})

    def began(self, *more: str) -> subprocess.Popen:
        p = subprocess.Popen([*test_orchestration.SIA, "--home", str(self.home.path), "project", "try", "front", "--json", *more],
                             stdout=subprocess.PIPE, text=True)
        self.addCleanup(p.stdout.close)
        self.addCleanup(p.kill)
        return p

    def tried(self, p: subprocess.Popen) -> tuple[int, bool | None, str]:
        out = p.communicate(timeout=60)[0]
        self.assertEqual(len(out.splitlines()), 1, out)
        said = json.loads(out)
        ran_in_vain = said["says"].startswith(("It did not pass: exit code ", "It was not done after "))
        self.assertEqual((list(said), said["notes"]), (["passed", "says", "notes"], CLOSED[self.linux and ran_in_vain]))
        self.assertEqual(list((self.home.path / "run").glob("*")), [], "it left something behind")
        return p.returncode, said["passed"], said["says"]

    def test_a_repository_on_github_is_fetched_and_its_command_judged_by_its_exit_code(self):
        self.register(check="sh -c 'cat app.txt; test -f app.txt'")
        code, passed, says = self.tried(self.began())
        self.assertEqual((code, passed), (1, False))
        self.assertRegex(says, r"^It did not pass: exit code 1\. Its last lines:\n.*app\.txt")
        said = self.home.sia("project", "try", "front").stdout
        self.assertIn("Push a repair to someone/sia-front and write this again, or give another command", said)
        fix = re.search("`sia (project onboard .+)`", said)[1].replace("<command>", CHECK)
        self.onboard(*shlex.split(fix)[2:])
        before = self.snapshot()
        self.seed_more("app.txt")
        self.assertEqual(self.tried(self.began()), (0, True, SILENT), "what is there now, not at the first look")
        self.assertEqual((self.snapshot(), self.home.attempts()), (before, []))
        r = self.home.sia("project", "try", "front")
        self.assertEqual((r.returncode, r.stdout.splitlines()[1:]), (0, [f"It passed. {SILENT}"]), r.stdout + r.stderr)
        self.assertIn("SIA tries `test -f app.txt` once", r.stdout)

    def seed_more(self, name: str) -> None:
        with tempfile.TemporaryDirectory() as d:
            git(Path(d), "clone", "-q", "-b", "main", str(self.remote()), "work")
            work = self.workdir(Path(d) / "work", {name: "home page\n"})
            git(work, "push", "-q", str(self.remote()), "HEAD:main")

    def test_the_command_may_use_the_tools_of_the_projects_line(self):
        self.install(self.package({"tools/check.sh": "test -f README.md"}, name="pages"))
        self.register(check="sh ../line/tools/check.sh")
        self.assertEqual(self.tried(self.began())[:2], (1, False), "it goes through no Line yet")
        self.home.sia("project", "line", "front", "pages")
        self.assertEqual(self.tried(self.began()), (0, True, SILENT))

    def test_the_command_gets_no_login_of_the_persons(self):
        """A project's Run starts only where agents cannot read the keychain; a try has no Run that could be refused."""
        self.register(check="sh -c 'test -z \"$GH_CONFIG_DIR\"'")
        k = Kernel(self.home.path)
        with mock.patch.object(Kernel, "keychain", new_callable=mock.PropertyMock, return_value=True):
            self.assertEqual(doctor.try_tests(k, projects.registered(k)["front"])[:2], (True, SILENT))

    def test_what_nobody_knows_is_not_called_a_failure(self):
        self.register(check="sleep 77")
        self.config(checks_timeout_seconds=0.5)
        self.assertEqual(self.tried(self.began()), (1, None, "It was not done after 0.5 seconds, and a Run gives it no more."))
        git(self.remote(), "update-ref", "-d", "refs/heads/main")
        self.assertEqual(self.tried(self.began()), (1, None, "Nobody knows yet whether it passes: front has no commit yet, so there "
                                                             "is nothing to test."))
        self.project_gh()._write({**self.project_gh()._load(), "fail": {"git_remote": -1}})
        code, passed, says = self.tried(self.began())
        self.assertEqual((code, passed), (1, None))
        self.assertIn("Nobody knows yet whether it passes: ", says)

    def test_a_command_does_what_it_does_in_a_terminal(self):
        for typed, says in (("cd /usr && WORD=1 sh -c 'test $WORD = 1' && pwd | cat", None), ("cd /usr && WORD=1 sh -c 'test $WORD = 1' && pwd", "/usr"),
                            ("echo one && false && echo two", "exit code 1. Its last lines:\none"),
                            ('echo "$PWD" | cat', None), ('echo "at $PWD \\$5"', re.compile("at /.+ \\$5$")), ("echo READ[LM]E.md # all", "README.md"),
                            ("echo READ[LM]E.md a#b", "README.md a#b"), ("! grep back README.md", SILENT),
                            ("true && nosuchprogram", "exit code 127. With 127, a shell says that it found no program of that name")):
            with self.subTest(typed):
                r = self.home.sia("project", "onboard", *FRONT[:-1], typed)
                self.assertEqual(r.returncode, 0 if says else 2, r.stdout)
                if says:
                    self.assertRegex(self.tried(self.began())[2], says if isinstance(says, re.Pattern) else re.escape(says))

    def test_the_last_lines_are_what_a_terminal_shows_also_when_it_passed(self):
        """A test program that finds no test passes, and only its words say so."""
        self.register(check=r"printf 'one\n\033[32mtwo\033[0m\n\n-----\n10%%\r100%%\n3\n4\n5\n6\n7\n  tests 0\a\n'")
        self.assertEqual(self.tried(self.began()), (0, True, "Its last lines:\ntwo\n100%\n3\n4\n5\n6\n7\n  tests 0"))

    def test_a_command_from_before_sia_refused_it_does_not_pass(self):
        self.register(check="true")
        raw = self.raw()
        raw["projects"]["front"]["check"] = ["cd", "web"]
        self.config(projects=raw["projects"])
        self.assertEqual(self.tried(self.began()), (1, False, "cd by itself tests nothing. Write after it what tests the project, such as "
                                                              "cd web && npm test."))
        self.config(projects={"front": {**raw["projects"]["front"], "check": ["./run.sh"]}})
        self.assertEqual(self.tried(self.began()), (1, False, "The project has no script ./run.sh. SIA runs the command in the project's top "
                                                              "folder: write the path from there."))

    def test_settings_that_nobody_can_read_are_said(self):
        self.onboard(*FRONT)
        for text, why in (("{", "The Kernel config cannot be read ("), ("[]", "The Kernel config is not a JSON object")):
            with self.subTest(text):
                (self.home.kernel / "config.json").write_text(text)
                self.assertIn(why, self.onboard(*FRONT, expect=2))
                code, passed, says = self.tried(self.began())
                self.assertEqual((code, passed), (2, None))
                self.assertIn(why, says)

    def held_up(self) -> str:
        """What `sia status` says is in the way, without its line breaks."""
        return re.sub(r"\n {10,}", " ", self.home.sia("status").stdout.partition("Held up")[2])

    def test_sia_remembers_whether_the_tests_passed(self):
        self.onboard(*FRONT)
        self.assertEqual([(x["name"], x["passed"], x["says"]) for x in self.to_pass()], [("front", None, "")])
        self.assertIn("sia project try front  SIA has not tried the tests of front yet. It merges nothing for it until they pass", self.held_up())
        self.tried(self.began())
        seen, = self.to_pass()
        self.assertEqual((seen["passed"], seen["says"], seen["notes"]), (False, f"It did not pass: exit code 1. {QUIET}", CLOSED[self.linux]))
        self.assertRegex(self.held_up(), r"The tests of front did not pass .+, so SIA merges nothing for it\. This tries them again")
        self.onboard(*FRONT[:-1], "test -f README.md")
        self.assertEqual(([x["says"] for x in self.to_pass()], self.passed()), ([""], []), "nobody has tried the new command yet")
        self.assertEqual(self.tried(self.began())[:2], (0, True))
        self.assertEqual((self.to_pass(), self.passed()), ([], ["front"]))
        self.assertNotIn("the tests of front", self.held_up())
        self.home.sia("project", "add", "front", FRONT[0], "--check", "sleep 77")
        self.config(checks_timeout_seconds=0.5)
        self.tried(self.began())
        self.assertIn("Nobody knows whether the tests of front pass. It was not done after 0.5 seconds", self.held_up())
        self.assertEqual(self.passed(), [])
        self.home.sia("project", "remove", "front")
        self.assertEqual(self.to_pass(), [])

    def test_a_check_that_passes_on_the_work_of_a_run_counts_too(self):
        self.home.setup({1: impl_writes({"app.txt": "home page\n"})}, parallel=2)
        self.onboard(*FRONT)
        self.file_for("front")
        self.serve()
        self.assertEqual([a["status"] for a in self.home.attempts()], ["succeeded"])
        self.assertEqual((self.to_pass(), self.passed()), ([], ["front"]))

    def test_a_project_that_is_not_registered_is_an_object_too(self):
        self.assertEqual(self.tried(self.began()), (2, None, "SIA has no project named front."))

    def test_the_page_ends_it_with_sigterm_and_nothing_of_it_goes_on(self):
        sleep = f"sleep 77.{os.getpid()}"  # no other program has this line, and it ends by itself if this test fails
        self.register(check=f"sh -c 'echo > began; {sleep}'")
        for sig in (signal.SIGTERM, signal.SIGINT):
            with self.subTest(sig):
                p = self.began()
                until(lambda: list((self.home.path / "run").rglob("began")))
                p.send_signal(sig)
                self.assertEqual(self.tried(p), (1, None, "It was stopped, so nobody knows yet whether it passes."))
                self.assertNotIn(sleep, subprocess.run(["ps", "-axo", "command"], capture_output=True, text=True).stdout)

    def test_two_at_the_same_moment_go_one_after_the_other(self):
        self.register(check="sh -c 'sleep 0.5; test -f README.md'")
        both = [self.began(), self.began()]
        self.assertEqual([p.wait(60) for p in both], [0, 0])
        self.assertEqual([self.tried(p) for p in both], [(0, True, SILENT)] * 2)


@unittest.skipIf(launcher.SYSTEM == "linux", "Trying is that there")
class TryingOnLinux(Trying):
    linux = True

    def setUp(self):
        super().setUp()
        pretend_linux(self)


def until(there, seconds: float = 30) -> None:
    end = time.monotonic() + seconds
    while not there():
        if time.monotonic() > end:
            raise TimeoutError(f"not there after {seconds} seconds")
        time.sleep(0.02)


class LocalHome(Case):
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

    def first_order(self, repo: Path) -> dict:
        """Its Run, once what it made is in SIA's copy, repo."""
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
        return a

    def commit(self, folder: Path, name: str) -> None:
        (folder / name).write_text(name)
        git(folder, "add", "-A")
        git(folder, "commit", "-q", "-m", name)

    def far_away(self, whole: Path, *args: str) -> Path:
        """A clone made with these options, of a project whose repository cannot be reached any more."""
        for name in ("two", "three"):
            (whole / "README.md").write_text(f"{name}\n")
            git(whole, "commit", "-q", "-a", "-m", name)
        git(whole, "config", "uploadpack.allowFilter", "true")
        clone = self.home.path / "clone/front"
        git(self.home.path, "clone", "-q", *args, f"file://{whole}", str(clone))
        whole.rename(self.home.path / "far away")
        return clone


class Saves(LocalHome):
    """Whether SIA makes the commits in the person's folder (Project.saves)."""

    def saves(self, *words: str, expect: int = 0) -> str:
        r = self.home.sia("project", "saves", *words)
        self.assertNotIn("Traceback", r.stdout + r.stderr)
        self.assertEqual(r.returncode, expect, r.stdout + r.stderr)
        return r.stdout.rstrip("\n")

    def there(self, name: str = "front") -> bool | None:
        """What the config says of it, None for nothing."""
        return self.raw()["projects"][name].get("saves")

    def test_the_command_says_it_and_takes_it_back(self):
        work = self.local_home()
        self.onboard(str(work), "--check", CHECK)
        self.assertEqual(self.saves("front", "yes"), f"{projects.SAVES}. To end that: `sia project saves front no`.")
        self.assertIn("; SIA saves the versions of your folder;", self.home.sia("project", "list").stdout)
        self.assertEqual((self.there(), projects.registered(Kernel(self.home.path))["front"].saves), (True, True))
        self.home.sia("project", "add", "front", "local/front", "--check", "true")
        self.assertEqual((self.raw()["projects"]["front"]["check"], self.there()), (["true"], True), "another test command changes nothing about it")
        self.assertIn("works from what you commit there", self.saves("front", "no"))
        self.assertNotIn("SIA saves", self.home.sia("project", "list").stdout)
        self.assertEqual([(e["project"], e["saves"]) for e in self.home.events("project_saves_set")], [("front", True), ("front", False)])
        for wrong in (("front",), ("front", "maybe"), ("nobody", "yes")):
            with self.subTest(wrong):
                self.saves(*wrong, expect=2)
        self.assertFalse(self.there())

    def test_only_a_folder_can_have_it(self):
        self.home.setup({}, parallel=1)
        self.seed({"README.md": "front end\n"})
        self.onboard(*FRONT)
        before = self.snapshot()
        self.assertEqual(self.saves("front", "yes", expect=2), "Nothing changed: someone/sia-front is a repository on GitHub, and SIA saves only a folder on this computer.")
        self.assertEqual(self.snapshot(), before)
        entry = {**self.raw()["projects"]["front"], "saves": True}
        self.assertFalse(projects.registry({"projects": {"front": entry}})[0]["front"].saves, "nor when somebody writes it there")

    def test_an_older_sia_takes_a_config_that_has_it_and_this_one_takes_only_yes_or_no(self):
        """The key of a later SIA stands for this one, to which an older SIA does not know it."""
        entry = {"repo": "local/front", "check": ["true"]}
        self.assertEqual(projects.registry({"projects": {"front": {**entry, "of-a-later-sia": True}}})[1], "")
        self.assertEqual(projects.registry({"projects": {"front": {**entry, "saves": "no"}}}), ({}, "Project front's saves must be true or false"))


class WhoSaves(LocalHome):
    """Connecting a folder settles it: SIA makes the commits where nobody else ever made one."""
    FROM_COMMITS = "SIA works from what you commit, and makes no commits for you"

    def first_commit(self) -> Path:
        """The folder of a person who does not know git, with the first commit that SIA made."""
        self.local_home()
        shop = self.home.path / "shop"
        shop.mkdir()
        (shop / "index.html").write_text("mine\n")
        self.assertEqual(self.home.sia("project", "first-commit", str(shop)).returncode, 0)
        return shop

    def by(self, folder: Path, committer: str, author: str = "Ann <ann@example.com>") -> None:
        """One more commit there."""
        who = {f"GIT_{of}_{part}": said for of, whole in (("COMMITTER", committer), ("AUTHOR", author))
               for part, said in zip(("NAME", "EMAIL"), whole.rstrip(">").split(" <"))}
        with mock.patch.dict(os.environ, who):
            subprocess.run(["git", "-c", "maintenance.auto=false", "commit", "-q", "--allow-empty", "-m", "more"], cwd=folder, check=True)

    def there(self, name: str = "shop") -> bool | None:
        return self.raw()["projects"][name].get("saves")

    def test_where_only_sia_made_commits_it_goes_on_making_them(self):
        shop = self.first_commit()
        self.by(shop, "SIA Kernel <sia-kernel@localhost>")
        plan = self.data(str(shop), "--check", "true", "--dry-run")
        step, = [s for s in plan["steps"] if s["text"] == projects.SAVES]
        self.assertEqual((step["change"], step["undo"]), (True, "Undo: `sia project saves shop no`"))
        self.assertIn("starts from the newest version of your folder. Your files change only when you say so", plan["steps"][0]["text"])
        self.assertIn(f"from the last version of {shop} (", plan["steps"][1]["text"])
        self.assertEqual(" ".join(s["text"] for s in plan["steps"]).count("commit"), 1, "only where it says what a version is")
        self.assertIn(f"- Done: {projects.SAVES}. Undo: `sia project saves shop no`\n", self.onboard(str(shop), "--check", "true"))
        self.assertTrue(self.there())
        self.by(shop, "Ann <ann@example.com>")
        self.assertIn(f"- Already: {projects.SAVES}\n", self.onboard(str(shop)))
        self.home.sia("project", "saves", "shop", "no")
        git(shop, "reset", "-q", "--hard", "HEAD~1")
        self.assertNotIn(projects.SAVES, self.onboard(str(shop)))
        self.assertFalse(self.there(), "it was said once, and connecting again changes nothing about it")

    def test_where_anybody_else_made_one_it_makes_none(self):
        shop = self.first_commit()
        for who in ("Ann <ann@example.com>", "SIA <sia-kernel@localhost.example.com>", "SIA <asia-kernel@localhost>", "GitHub <noreply@github.com>", "Ann <>"):
            with self.subTest(who):
                self.by(shop, who, "SIA Kernel <sia-kernel@localhost>")
                self.by(shop, "SIA Kernel <sia-kernel@localhost>")
                said = self.data(str(shop), "--check", "true", "--dry-run")["steps"]
                self.assertEqual([s["change"] for s in said if s["text"] == self.FROM_COMMITS], [False])
                self.assertIn("so commit what it should have. SIA writes in your folder only when you say so, and only finished work", said[0]["text"])
                git(shop, "reset", "-q", "--hard", "HEAD~2")
        self.by(shop, "Ann <ann@example.com>")
        self.assertIn(f"- Already: {self.FROM_COMMITS}. To have it make them: `sia project saves shop yes`\n", self.onboard(str(shop), "--check", "true"))
        self.assertIs(self.there(), False)
        self.assertNotIn(self.FROM_COMMITS, self.onboard(str(shop)), "that is no news")

    def test_another_folder_settles_it_anew(self):
        """In the other one somebody else can have made commits, and half a change of theirs would go in as a version."""
        shop = self.first_commit()
        self.onboard(str(shop), "--check", "true")
        alike, mixed = self.home.path / "other/alike", self.home.path / "other/shop"
        for clone in (alike, mixed):
            git(self.home.path, "clone", "-q", str(shop), str(clone))
        self.by(mixed, "Ann <ann@example.com>")
        said, onboarded = f"{projects.NOT_SAVED}. To have it make them there too: `sia project saves shop yes`.", ("--same", "--name", "shop")
        for folder, is_on, ends in ((alike, True, False), (shop, True, False), (mixed, False, True), (shop, False, False), (mixed, False, False)):  # a no holds
            r = self.home.sia("project", "folder", "shop", str(folder))
            self.assertEqual((r.returncode, said in r.stdout, self.there()), (0, ends, is_on), (folder, r.stdout))
        self.home.sia("project", "folder", "shop", str(shop))
        self.assertEqual([e["saves"] for e in self.home.events("project_saves_set")], [False])
        self.home.sia("project", "saves", "shop", "yes")
        self.assertIn(f"- Already: {projects.SAVES}\n", self.onboard(str(alike), *onboarded))
        self.assertTrue(self.there())
        self.assertIn(f"- Done: {projects.NOT_SAVED}. Undo: `sia project saves shop yes`\n", self.onboard(str(mixed), *onboarded))
        self.assertFalse(self.there())
        self.home.sia("project", "saves", "shop", "yes")
        self.assertNotIn(projects.NOT_SAVED, self.home.sia("project", "folder", "shop", str(mixed)).stdout + self.onboard(str(mixed)))
        self.assertTrue(self.there(), "they said so for this folder")
        self.assertNotIn(projects.NOT_SAVED, self.onboard(str(alike), *onboarded))
        self.home.sia("project", "saves", "shop", "no")
        self.assertNotIn(projects.SAVES, self.onboard(str(shop), *onboarded))
        self.assertFalse(self.there(), "a no holds")

    def test_a_folder_that_an_older_sia_connected_gets_it_when_you_connect_it_again_and_not_before(self):
        shop = self.first_commit()
        self.onboard(str(shop), "--check", "test -f index.html")
        raw = self.raw()
        del raw["projects"]["shop"]["saves"]
        (self.home.kernel / "config.json").write_text(json.dumps(raw))
        self.by(shop, "SIA Kernel <sia-kernel@localhost>")
        r = self.home.sia("project", "try", "shop")
        self.assertEqual((r.returncode, "SIA takes the newer commits" in r.stdout, projects.SAVES in r.stdout), (0, True, False), r.stdout)
        self.assertIsNone(self.there())
        self.assertTrue(self.data(str(shop), "--dry-run")["connected"], "it needs that for nothing")
        self.assertIn(f"- Done: {projects.SAVES}", self.onboard(str(shop)))
        self.assertTrue(self.there())


class LocalQueue(LocalHome):
    def test_without_github_nobody_is_asked_who_may_read(self):
        work = self.local_home({1: impl_writes({"app.txt": "home page\n"})})
        self.assertIn("nobody else reads what SIA writes about it", self.onboard(str(work), "--check", CHECK, "--public", expect=2))
        code, said = at_terminal.run([*SIA, "--home", str(self.home.path), "project", "onboard", str(work), "--check", CHECK], [])
        self.assertEqual(code, 0, said)
        self.assertNotIn("everyone", said.lower())
        before = self.snapshot()
        r = self.home.sia("project", "public", "front", "yes")
        self.assertEqual((r.returncode, self.snapshot()), (2, before))
        self.assertIn("nobody else reads what SIA writes about it", r.stdout)
        self.first_order(self.home.kernel / "state/projects/front/local.git")
        self.assertEqual(json.loads(self.home.sia("status", "--json").stdout)["closed_projects"], [])

    def with_older(self, clone: Path) -> None:
        """Merges a branch there that starts before the last commit it was cloned with."""
        git(clone, "checkout", "-q", "-B", "old", "HEAD~2")
        (clone / "old.md").write_text("from before SIA's copy starts\n")
        git(clone, "add", "-A")
        git(clone, "commit", "-q", "-m", "old")
        git(clone, "checkout", "-q", "main")
        git(clone, "merge", "-q", "--no-edit", "old")

    def takes_newer(self, folder: Path) -> None:
        """SIA's copy goes to the commit that the folder is at, and nothing is written there."""
        copy, before = self.home.kernel / "state/projects/front/local.git", self.on_disk(folder)
        said = self.onboard(str(folder))
        self.assertIn("Done: SIA takes the newer commits", said)
        self.assertEqual((self.on_disk(folder), git(copy, "rev-parse", "main")), (before, git(folder, "rev-parse", "HEAD")))
        self.assertIn("Nothing changed", self.onboard(str(folder)))

    def test_newer_commits_of_the_folder_are_taken_and_orders_start_from_them(self):
        work, copy = self.local_home({1: impl_writes({"app.txt": "home page\n"})}), self.home.kernel / "state/projects/front/local.git"
        self.onboard(str(work), "--check", CHECK)
        self.assertEqual(self.home.sia("project", "try", "front").returncode, 1)
        was = git(copy, "rev-parse", "main")
        self.commit(work, "repair.txt")
        plan = self.data(str(work), "--dry-run")
        self.assertEqual((plan["connected"], [s["text"][:29] for s in plan["steps"] if s["change"]]), (True, ["SIA takes the newer commits o"]))
        self.assertEqual(git(copy, "rev-parse", "main"), was)
        self.takes_newer(work)
        self.assertIn("SIA has not tried the tests of front yet", self.home.sia("status").stdout, "those were of older commits")
        self.first_order(copy)
        self.assertEqual(git(copy, "show", "main:repair.txt"), "repair.txt")
        self.assertIn("work that is not there yet. This brings it in:\n    sia project bring front\n", self.onboard(str(work)))
        self.assertEqual(self.home.sia("project", "bring", "front").returncode, 0)
        self.commit(work, "more.txt")
        self.takes_newer(work)
        self.folder("front")  # forgotten, or never kept by an older Kernel: it is still the one that SIA started from
        self.commit(work, "even more.txt")
        self.takes_newer(work)

    def test_newer_commits_of_another_clone_are_taken_once_the_person_says_it_is_the_same_project(self):
        """Two projects made one after the other from one template look alike."""
        work, copy = self.local_home(), self.home.kernel / "state/projects/front/local.git"
        self.onboard(str(work), "--check", CHECK)
        other = self.home.path / "elsewhere/front"
        git(self.home.path, "clone", "-q", str(work), str(other))
        self.commit(other, "more.txt")
        self.assertIn("SIA already has a project named front, and this folder starts from the same commits as that one. If it is the same", self.onboard(str(other), expect=2))
        self.assertEqual(git(copy, "rev-parse", "main"), git(work, "rev-parse", "HEAD"))
        self.assertIn("Done: SIA takes the newer commits", self.onboard(str(other), "--same"))
        self.assertEqual((git(copy, "rev-parse", "main"), self.kept()), (git(other, "rev-parse", "HEAD"), str(other)), "their own one from now on")
        self.assertIn("SIA already has a project named front", self.onboard(str(work), expect=2))
        third = self.home.path / "moved/front"
        git(self.home.path, "clone", "-q", str(other), str(third))
        self.commit(third, "even more.txt")
        self.assertIn("SIA already has a project named front", self.onboard(str(third), expect=2))
        self.folder("front", str(third))  # their own folder of it now
        self.takes_newer(third)

    def test_a_project_taken_off_and_connected_again_goes_on_from_the_work_in_sias_copy(self):
        work, copy = self.local_home({1: impl_writes({"app.txt": "home page\n"})}), self.home.kernel / "state/projects/front/local.git"
        self.onboard(str(work), "--check", CHECK)
        self.first_order(copy)
        said = self.home.sia("project", "remove", "front").stdout
        self.assertIn("\n#1 is finished, and not in your folder. SIA keeps that in its own copy of the project. To have it, connect the folder again.\n", said)
        self.assertEqual(git(copy, "show", "main:app.txt"), "home page\n")
        self.assertIn("work that is not there yet", self.onboard(str(work), "--check", CHECK))
        self.assertEqual(git(copy, "show", "main:app.txt"), "home page\n")
        self.assertEqual(self.home.sia("project", "bring", "front").returncode, 0)
        self.assertEqual((work / "app.txt").read_text(), "home page\n")
        self.assertIn("Nothing changed", self.onboard(str(work)))
        self.assertNotIn("not in your folder", self.home.sia("project", "remove", "front").stdout)

    def test_sia_works_on_the_branch_of_the_folder_and_takes_nothing_from_another(self):
        work, copy = self.local_home(), self.home.kernel / "state/projects/front/local.git"
        git(work, "branch", "-m", "trunk")
        self.assertIn(f"own copy of the project, from the last commit of {work}", self.onboard(str(work), "--check", CHECK))
        self.assertEqual(self.raw()["projects"]["front"]["branch"], "trunk")
        was = git(copy, "rev-parse", "trunk")
        git(work, "checkout", "-q", "-b", "idea")
        self.commit(work, "idea.txt")
        for mine, on in (("idea", "the branch idea"), ("--detach", "no branch")):
            git(work, "checkout", "-q", mine)
            with self.subTest(on):
                said = self.onboard(str(work))
                self.assertIn(f"- Note: {work} is on {on} now. SIA goes by trunk, and takes only what your trunk has", said)
                self.assertIn("Nothing changed", said)
                self.assertEqual(git(copy, "rev-parse", "trunk"), was)
        git(work, "branch", "-f", "trunk", "idea")  # what the person merged there is taken, wherever the folder is now
        self.assertIn(f"Done: SIA takes the newer commits of the branch trunk of {work}", self.onboard(str(work)))
        self.assertEqual(git(copy, "rev-parse", "trunk"), git(work, "rev-parse", "trunk"))

    def test_another_branch_of_the_folder_is_named_and_has_to_be_there(self):
        work, copy = self.local_home(), self.home.kernel / "state/projects/front/local.git"
        git(work, "checkout", "-q", "-b", "dev")
        self.commit(work, "dev.txt")
        git(work, "checkout", "-q", "main")
        self.assertIn(f"{work}: branch develop does not exist; the repo has dev, main", self.onboard(str(work), "--check", CHECK, "--branch", "develop", expect=2))
        self.assertIn(f"own copy of the project, from the last commit of the branch dev of {work}", self.onboard(str(work), "--check", CHECK, "--branch", "dev"))
        self.assertEqual(git(copy, "rev-parse", "dev"), git(work, "rev-parse", "dev"))
        self.assertIn("(branch main of local/front):\n- Done: SIA makes its own copy of the project, from the last commit of", self.onboard(str(work), "--branch", "main"), "it changes to another one later too")
        self.assertEqual((self.raw()["projects"]["front"]["branch"], git(copy, "rev-parse", "main")), ("main", git(work, "rev-parse", "main")))
        other = self.workdir(self.home.path / "other", {"README.md": "other\n"})
        git(other, "branch", "-m", "fix#3")
        said = self.onboard(str(other), "--check", CHECK, expect=2)
        self.assertIn("'fix#3' is not a usable branch name", said)
        self.assertIn("Switch that folder to another branch, or name one of its branches with --branch", said)

    def test_a_project_from_before_the_branches_had_one_name_goes_on_from_where_the_folder_is(self):
        work, copy = self.local_home(), self.home.kernel / "state/projects/front/local.git"
        self.onboard(str(work), "--check", CHECK)
        git(work, "branch", "-m", "master")
        self.commit(work, "more.txt")
        self.takes_newer(work)
        self.assertIn(f"own copy of the project, at the last commit of {work} (", self.onboard(str(work)), "that folder has no branch main")
        self.assertEqual(self.raw()["projects"]["front"]["branch"], "main")
        self.assertEqual(git(copy, "for-each-ref", "--format=%(refname)", "refs/heads"), "refs/heads/main\n")

    def test_sias_copy_goes_where_the_folder_goes(self):
        work, copy = self.local_home({1: impl_writes({"app.txt": "home page\n"})}), self.home.kernel / "state/projects/front/local.git"
        self.onboard(str(work), "--check", CHECK)
        was = git(copy, "rev-parse", "main").strip()
        git(work, "commit", "-q", "--amend", "-m", "the first commit, said better")
        self.assertRegex(self.onboard(str(work)), rf"Done: SIA's copy of the project goes to the last commit of {work}, \w+\. It had 1 commit that is not "
                                                  r"there any more\n")
        self.assertEqual(git(copy, "rev-parse", "main"), git(work, "rev-parse", "HEAD"))
        self.assertEqual(git(copy, "rev-parse", f"refs/sia/before/{was}").strip(), was, "that one stays")
        other = self.workdir(self.home.path / "elsewhere/front", {"OTHER.md": "another project\n"})
        for how in ((), ("--same",)):
            self.assertIn("another project", self.onboard(str(other), *how, expect=2), "only for the folder that it came from")
        self.first_order(copy)
        git(work, "commit", "-q", "--amend", "-m", "once more")
        self.assertIn("any more. The finished work that your folder lacks stays, on top of it\n", self.onboard(str(work)))
        self.assertEqual((git(copy, "rev-parse", "main^"), git(copy, "show", "main:app.txt")), (git(work, "rev-parse", "HEAD"), "home page\n"))

    def test_another_clone_is_gone_by_once_it_is_your_own_folder_of_it(self):
        work, copy, behind = self.local_home(), self.home.kernel / "state/projects/front/local.git", self.home.path / "elsewhere/front"
        git(self.home.path, "clone", "-q", str(work), str(behind))
        self.onboard(str(work), "--check", CHECK)
        self.commit(work, "more.txt")
        self.takes_newer(work)
        newest = git(copy, "rev-parse", "main")
        self.assertIn("SIA already has a project named front", self.onboard(str(behind), expect=2))
        self.assertEqual(git(copy, "rev-parse", "main"), newest)
        self.assertEqual(self.home.sia("project", "folder", "front", str(behind)).returncode, 0)
        self.home.sia("project", "try", "front")
        self.assertEqual(git(copy, "rev-parse", "main"), git(behind, "rev-parse", "HEAD"))
        self.folder("front", str(work))
        self.takes_newer(work)
        self.assertEqual(git(copy, "rev-parse", "main"), newest)

    def test_a_yes_that_starts_nothing_says_why(self):
        self.onboard(str(self.local_home()), "--check", CHECK)
        body = self.home.path / "body.md"
        body.write_text("Acceptance: there is a file.")
        self.home.sia("order", "add", "--project", "front", "--title", "a file", "--body-file", str(body))
        r = self.home.sia("approve", "9")
        self.assertEqual((r.returncode, r.stdout), (2, "Not approved: there is no #9. `sia order list` shows the Orders.\n"))
        self.assertEqual(self.home.sia("project", "remove", "front").returncode, 0)
        r = self.home.sia("approve", "1")
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertRegex(r.stdout, r"^#1 approved and locked\. It cannot start now: the project it points to, front, is not connected .+\.\n$")

    def test_a_folder_that_was_moved_is_still_the_same_project(self):
        work, copy = self.local_home(), self.home.kernel / "state/projects/front/local.git"
        self.onboard(str(work), "--check", CHECK)
        elsewhere = self.home.path / "elsewhere"
        elsewhere.mkdir()
        moved = work.rename(elsewhere / "front")
        self.commit(moved, "more.txt")
        self.takes_newer(moved)
        self.assertEqual(self.kept(), str(moved))
        renamed = moved.rename(elsewhere / "shop")
        said = self.onboard(str(renamed), "--check", CHECK, expect=2)
        self.assertIn(f"This looks like your project front: both start from the same commits, and its folder {moved} is not there any more", said)
        self.assertEqual(self.data(str(renamed), "--dry-run", expect=2)["needs"], "same")
        self.onboard(str(renamed), "--same")
        self.assertEqual((list(self.raw()["projects"]), self.kept(), git(copy, "rev-parse", "main")),
                         (["front"], str(renamed), git(renamed, "rev-parse", "HEAD")))
        self.onboard(str(renamed), "--name", "shop", "--check", CHECK)
        self.assertEqual(list(self.raw()["projects"]), ["front", "shop"])

    def test_a_try_takes_a_repair_from_the_folder_first(self):
        work = self.local_home()
        self.onboard(str(work), "--check", CHECK)
        r = self.home.sia("project", "try", "front")
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertIn(f"Commit a repair on the branch main of {work} and write this again, or give another command: `sia project onboard {work} "
                      "--check ", r.stdout)
        (work / "app.txt").write_text("home page\n")
        self.assertEqual(self.home.sia("project", "try", "front").returncode, 1, "it is in no commit yet")
        self.commit(work, "app.txt")
        r = self.home.sia("project", "try", "front")
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertRegex(r.stdout, r"^- Done: SIA takes the newer commits .+\nSIA tries ")
        self.assertEqual(json.loads(self.home.sia("project", "try", "front", "--json").stdout)["notes"], [], "nothing is new")
        (work / "up").symlink_to("../elsewhere")
        self.commit(work, "more.txt")
        r = self.home.sia("project", "try", "front")
        self.assertEqual((r.returncode, self.to_pass()), (0, []), "SIA's copy is as it was")
        self.assertIn(f"- Note: SIA took nothing from {work}: SIA cannot work on this project as it is: it has symbolic links", r.stdout)
        work.rename(self.home.path / "moved")
        said = json.loads(self.home.sia("project", "try", "front", "--json").stdout)
        self.assertEqual((said["passed"], said["notes"]), (True, [f"SIA took nothing from {work}: that folder is not there any more. Say where it "
                                                                  "is now: `sia project folder front <folder>`"]))
        self.assertEqual(self.home.sia("project", "folder", "front", str(self.home.path / "moved")).returncode, 0)
        self.assertIn("symbolic links", json.loads(self.home.sia("project", "try", "front", "--json").stdout)["notes"][0])

    def test_a_try_takes_a_repair_that_is_in_no_commit_where_sia_makes_them(self):
        work = self.local_home()
        self.onboard(str(work), "--check", CHECK)
        self.home.sia("project", "saves", "front", "yes")
        self.assertIn(f"\nSIA takes no change until it passes. Repair it in {work} and write this again, or", self.home.sia("project", "try", "front").stdout)
        (work / "app.txt").write_text("home page\n")
        (work / ".git/MERGE_HEAD").write_text(git(work, "rev-parse", "HEAD") + "\n")
        said = json.loads(self.home.sia("project", "try", "front", "--json").stdout)
        self.assertFalse(said["passed"])
        self.assertRegex(said["notes"][0], "^SIA goes by your last commit, because it cannot save what you changed since: .+[a-z]$")
        (work / ".git/MERGE_HEAD").unlink()
        r = self.home.sia("project", "try", "front")
        self.assertEqual((r.returncode, git(work, "log", "-1", "--format=%s").strip(), git(work, "status", "--porcelain")),
                         (0, "Saved before SIA tries your tests", ""), r.stdout)
        self.assertRegex(r.stdout, r"^- Done: SIA takes the newer commits .+\nSIA tries ")

    def test_a_try_goes_on_when_the_newer_commits_cannot_be_taken(self):
        work = self.local_home()
        self.onboard(str(work), "--check", CHECK)
        self.commit(work, "app.txt")
        with mock.patch.object(project_tree, "seed_branch", side_effect=limits.ConfigError("the disk is full")):
            code, said = doctor.try_command(Kernel(self.home.path), "front", True)
        self.assertEqual((code, json.loads(said)["passed"]), (1, False), "what SIA has is tried")
        self.assertRegex(json.loads(said)["notes"][0], f"^SIA took nothing from {re.escape(str(work))}: .+the disk is full")
        self.assertEqual([x["notes"][:1] for x in self.to_pass()], [json.loads(said)["notes"][:1]], "the page still knows it when it is loaded again")
        self.config(projects={"front": {x: y for x, y in self.raw()["projects"]["front"].items() if x != "folder"}})
        said = self.home.sia("project", "try", "front").stdout
        self.assertIn("Commit a repair in your folder and connect that again, or give another command: `sia project onboard local/front --check ", said)

    def tries(self, passed: bool, meanwhile=lambda: None) -> list:
        """What SIA knows of the tests of front once a try ended like this, when that happened while it went on: None for nothing."""
        k = Kernel(self.home.path)

        def tried(*_):
            meanwhile()
            return passed, "It is over.", None
        with mock.patch.object(doctor, "_tried", tried):
            self.assertEqual(doctor.try_tests(k, projects.registered(k)["front"])[:2], (passed, "It is over."))
        return [*(x["passed"] for x in projects.tests_to_pass(k)), *(True for _ in projects.tests_passed(k))]

    def test_a_try_of_commits_that_are_not_the_newest_any_more_settles_nothing(self):
        work = self.workdir(self.local_home(), {"app.txt": "home page\n"})
        self.onboard(str(work), "--check", CHECK)

        def newer():
            (work / "app.txt").unlink()
            self.commit(work, "broken.txt")
            self.onboard(str(work))
        self.assertEqual(self.tries(True, newer), [None])

    def test_a_try_of_a_command_that_is_another_now_settles_nothing(self):
        work = self.local_home()
        self.onboard(str(work), "--check", CHECK)
        self.assertEqual(self.tries(True, lambda: self.onboard(str(work), "--check", "test -f README.md")), [None])
        self.assertEqual(self.tries(True, lambda: self.home.sia("project", "remove", "front")), [])

    def test_a_try_that_failed_is_not_lost_when_other_files_passed_meanwhile(self):
        """The change of a Run can pass on the commits from before, and so can a try that began earlier."""
        self.onboard(str(self.local_home()), "--check", CHECK)
        k = Kernel(self.home.path)
        self.assertEqual(self.tries(False, lambda: projects.tests_found(k, projects.registered(k)["front"], True, tree="0" * 40)), [False])

    def test_a_try_counts_when_github_does_not_answer_after_it(self):
        self.onboard(str(self.local_home()), "--check", CHECK)
        k = Kernel(self.home.path)
        last = doctor._last_commit(k, projects.registered(k)["front"])
        with mock.patch.object(doctor, "_last_commit", side_effect=[last, limits.ConfigError("no network")]):
            self.assertEqual(self.tries(False), [False])

    def test_a_folder_that_was_taken_off_gets_its_name_back(self):
        work = self.local_home()
        self.onboard(str(work), "--check", CHECK, "--name", "shop")
        self.assertEqual(self.home.sia("project", "remove", "shop").returncode, 0)
        self.assertIn("SIA has its own copy of the project", self.onboard(str(work), "--check", CHECK))
        self.assertEqual(list(self.raw()["projects"]), ["shop"])
        for name in ("blog", "old"):
            self.onboard(str(work), "--check", CHECK, "--name", name)
        self.assertEqual(self.home.sia("project", "remove", "old").returncode, 0)
        self.onboard(str(work), "--check", CHECK)
        self.assertEqual(sorted(self.raw()["projects"]), ["blog", "front", "shop"], "which of the two is not known")

    def test_a_folder_that_is_no_project_is_told_so(self):
        work = self.local_home()
        several = self.home.path / "code"
        self.workdir(several / "shop", {"README.md": "shop\n"})
        self.workdir(several / "blog", {"README.md": "blog\n"})
        self.assertIn(f"{several} is not a git repository, and blog in it is a git repository of its own. Name the folder of one project.",
                      self.onboard(str(several), "--check", CHECK, expect=2))
        with self.git_after("exit 97"):  # git is asked nothing there
            code, said = Kernel(self.home.path).onboard(str(self.home.path), check=CHECK)
        self.assertEqual((code, said), (2, f"Nothing changed: {self.home.path} is a home of SIA itself. Name your own folder of the project."))
        (work / "up").symlink_to("../elsewhere")
        self.commit(work, "more.txt")
        said = self.data(str(work), expect=2)
        self.assertEqual((said["needs"], "SIA cannot work on this project as it is" in said["says"]), ("", True), "before the test command is asked for")

    def test_a_folder_whose_orders_could_never_start_is_refused_with_the_reason(self):
        work, copy = self.local_home(), self.home.kernel / "state/projects/front/local.git"
        self.onboard(str(work), "--check", CHECK)
        was = git(copy, "rev-parse", "main")
        (work / "up").symlink_to("../elsewhere")
        self.commit(work, "more.txt")
        for args in ((), ("--name", "other", "--check", CHECK)):
            with self.subTest(args):
                self.assertIn("SIA cannot work on this project as it is: it has symbolic links whose target starts with / or holds .. (up)",
                              self.onboard(str(work), *args, expect=2))
        self.assertEqual((git(copy, "rev-parse", "main"), list(self.raw()["projects"])), (was, ["front"]))
        git(copy, "fetch", "-q", str(work), "+HEAD:main")  # one that was connected before SIA refused it
        r = self.home.sia("project", "try", "front", "--json")
        self.assertRegex(json.loads(r.stdout)["says"], "^SIA cannot work on this project as it is: it has symbolic links")

    def test_a_folder_that_holds_all_that_is_the_persons_gets_no_command_that_commits_it(self):
        self.local_home()
        everything = self.home.path / "ann"
        (everything / "code").mkdir(parents=True)
        k = Kernel(self.home.path)
        with mock.patch.object(launcher, "HOME", everything / "code"):
            for folder in (everything, everything / "code"):
                for made in (False, True):
                    with self.subTest(folder=folder, made=made):
                        if made:
                            git(self.home.path, "init", "-q", str(folder))
                        code, said = k.onboard(str(folder), check=CHECK)
                        self.assertEqual((code, said), (2, f"Nothing changed: {folder} holds more than one project. Name the folder of one."))
                        shutil.rmtree(folder / ".git", ignore_errors=True)

    def test_a_script_of_the_project_is_looked_for_in_what_is_committed(self):
        work = self.local_home()
        (work / "web").mkdir()
        for name in ("plain.sh", "run.sh", "web/page.txt"):
            (work / name).write_text("#!/bin/sh\ntrue\n")
        (work / "run.sh").chmod(0o755)
        self.commit(work, "tools")
        (work / "node_modules/.bin").mkdir(parents=True)
        for name in ("new.sh", "plain.sh", "node_modules/.bin/jest"):
            (work / name).write_text("#!/bin/sh\necho changed since\n")
            (work / name).chmod(0o755)
        for typed, said in (("./new.sh", "./new.sh is in your folder and in no commit, and SIA sees only what is committed"),
                            ("./plain.sh", "./plain.sh is not executable. Write sh ./plain.sh, or run chmod +x ./plain.sh and commit that"),
                            ("run.sh", "For the script in your project write ./run.sh"), ("env CI=1 ./gone.sh", "The project has no script ./gone.sh"),
                            ("../run.sh", "../run.sh is outside your project, and SIA sees only what is in it"), ("web", "The sandbox finds no program web"),
                            ("./web", "The project has no script ./web"),
                            ("node_modules/.bin/jest", "If it came with a package, have the command install that first"),
                            (shlex.quote(f"{work}/run.sh"), "SIA tests its own copy of the project, so write it as ./run.sh")):
            with self.subTest(typed):
                self.assertIn(said, self.onboard(str(work), "--check", typed, expect=2))
        self.onboard(str(work), "--check", "env CI=1 ./run.sh")
        self.assertEqual(self.home.sia("project", "try", "front").returncode, 0)
        self.assertIn("is not executable", self.onboard("local/front", "--check", "./plain.sh", expect=2), "in SIA's copy too")

    def test_a_folder_that_sia_cannot_start_from_is_said_before_the_check_is_asked_for(self):
        work = self.local_home()
        docs, none, empty = work / "docs", self.home.path / "no 'git", self.home.path / "empty"
        docs.mkdir()
        none.mkdir()
        (none / "a.txt").write_text("a\n")
        git(self.home.path, "init", "-q", str(empty))
        before = self.snapshot()
        for folder, said in ((docs, f"is inside the git repository {work}. SIA takes a whole repository: name that folder"),
                             (none, f"{none} is not a git repository. SIA starts from a git commit"), (empty, f"{empty} has no commit yet"),
                             (self.home.path / "gone", "There is no folder")):
            with self.subTest(said):
                out = self.onboard(str(folder), expect=2)
                self.assertIn(said, out)
                self.assertNotIn("--check", out)
        (work / ".git/HEAD").rename(work / ".git/HEAD.was")
        self.assertNotIn("first-commit", self.onboard(str(work), expect=2), "it has commits, and git cannot read them")
        self.assertEqual(self.snapshot(), before)
        line = re.search(r"^  sia (.+)$", self.onboard(str(none), expect=2), re.M)[1]
        self.assertEqual(self.home.sia(*shlex.split(line)).returncode, 0)
        self.onboard(str(none), "--check", "test -f a.txt")

    def test_a_folder_that_is_named_as_a_repository_is_written_is_a_folder(self):
        self.local_home()
        before = self.snapshot()
        out = self.onboard("local/shop", "--check", CHECK, expect=2)
        self.assertIn("there is no folder local/shop here", out)
        self.assertIn("name your own folder of it: `git clone https://github.com/local/shop.git` makes one", out)
        self.assertEqual(self.snapshot(), before)
        self.workdir(self.home.path / "code/app", {"README.md": "an app\n"})
        subprocess.run([*SIA, "--home", str(self.home.path), "project", "onboard", "code/app", "--check", CHECK],
                       cwd=self.home.path, check=True, capture_output=True)
        self.assertEqual(self.raw()["projects"]["app"]["repo"], "local/app", "a folder is written that way too")
        self.assertIn("Nothing changed", self.onboard("local/app"))

    def test_the_plan_says_first_what_sia_does_with_the_project(self):
        work = self.local_home()
        k = Kernel(self.home.path)
        for system, reach in (("darwin", "can reach the internet"), ("linux", "reaches nothing outside but its model")):
            with mock.patch.object(onboard.launcher, "SYSTEM", system):
                note = onboard.look(k, str(work), check=CHECK).steps[0]
            self.assertTrue(note.note)
            for said in ("its own copy", "writes in your folder only when you say so", "starts from your last commit",
                         f"reads all of the copy and {reach}"):
                self.assertIn(said, note.text)
            self.assertTrue(Path(note.text.split()[-1]).is_file(), note.text)
        self.assertIn(f"- Note: {note.text}", self.onboard(str(work), "--check", CHECK))
        self.assertNotIn("SIA works on its own copy", self.onboard(str(work)), "it is connected already")

    def four_folders(self) -> tuple[Path, Path, Path, Path]:
        """The folder of a connected project, another project's of the same name, a clone of the first that parted from SIA's copy, and
        one without a commit."""
        work = self.local_home()
        self.onboard(str(work), "--check", CHECK)
        other, empty = self.workdir(self.home.path / "elsewhere/front", {"OTHER.md": "another project\n"}), self.home.path / "empty"
        parted = self.home.path / "parted/front"
        git(self.home.path, "clone", "-q", str(work), str(parted))
        for folder in (work, parted):
            git(folder, "commit", "-q", "--allow-empty", "-m", f"in {folder.parent.name}")
        git(work, "push", "-q", str(self.home.kernel / "state/projects/front/local.git"), "HEAD:main")
        git(self.home.path, "init", "-q", str(empty))
        return work, other, parted, empty

    def test_a_program_connects_a_folder_and_is_told_first_what_is_missing(self):
        work = self.local_home()
        before = self.snapshot()
        asked = self.data(str(work), expect=2)
        self.assertRegex(asked.pop("says"), r"^SIA tests each change with one command of yours.+\.$")
        self.assertEqual(asked, {"name": "", "repo": "", "connected": False, "steps": [], "needs": "check", "command": "", "found": None})
        plan = self.data(str(work), "--check", CHECK, "--dry-run")
        self.assertEqual({x: plan[x] for x in plan if x != "steps"},
                         {"name": "front", "repo": "local/front", "connected": False, "needs": "", "says": "", "command": ""})
        self.assertEqual({tuple(s) for s in plan["steps"]}, {("text", "change", "undo", "note")})
        self.assertTrue([s for s in plan["steps"] if s["change"] and s["undo"]] and [s for s in plan["steps"] if s["note"]])
        self.assertNotRegex(" ".join(s["text"] for s in plan["steps"]), "can be reached|with the label", "there is no GitHub")
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(self.data(str(work), "--check", CHECK), {**plan, "connected": True})
        self.assertEqual(self.raw()["projects"]["front"]["repo"], "local/front")
        again = self.data(str(work))
        self.assertEqual((again["connected"], [s for s in again["steps"] if s["change"]]), (True, []))

    def test_a_program_is_told_what_the_person_can_give_to_go_on(self):
        work, other, parted, empty = self.four_folders()
        before = self.snapshot()
        for args, needs in (((other,), "name"), ((other, "--name", "sia"), "name"), ((other, "--name", "other"), "check"),
                            ((other, "--name", "other", "--check", "true; true"), "check"), ((parted,), "same"), ((empty,), "commit"),
                            ((work, "--branch", "dev"), "")):
            with self.subTest(args):
                said = self.data(*map(str, args), expect=2)
                self.assertEqual((said["needs"], said["steps"], said["connected"]), (needs, [], False))
                self.assertRegex(said["says"], r"\w.*\.$")
                self.assertNotRegex(said["says"], r"(^|\s)--[a-z]")
                self.assertEqual(said["command"] != "", needs == "commit", said["command"])
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(self.home.sia(*shlex.split(self.data(str(empty), expect=2)["command"])[1:]).returncode, 0)
        self.assertEqual(self.data(str(empty), "--name", "new", "--check", "true", "--dry-run")["needs"], "", "an empty folder is a project too")

    def test_the_person_says_that_a_folder_that_parted_is_the_same_project(self):
        _, other, parted, _ = self.four_folders()
        self.assertIn("run this again with --same", self.onboard(str(parted), expect=2))
        self.assertIn("another project", self.onboard(str(other), "--same", expect=2), "one that shares no commit is not")
        self.assertRegex(self.onboard(str(parted), "--same"), rf"Done: SIA's copy of the project goes to the last commit of {re.escape(str(parted))}, \w+\. "
                                                              r"It had 1 commit that is not there any more\n")
        self.assertEqual((list(self.raw()["projects"]), self.kept()), (["front"], str(parted)))

    def test_no_reason_or_step_that_a_program_shows_names_an_option(self):
        """The page has a field or a button there. Each reason is told apart by its type, and by the command it names."""
        work, other, parted, empty = self.four_folders()
        k = Kernel(self.home.path)
        for how, needs in (((other, None), onboard.NeedsName), ((other, "sia"), onboard.NeedsName), ((other, "a" * 41), onboard.NeedsName),
                           ((other, "other"), onboard.NeedsCheck), ((other, "other", "true; true"), onboard.NeedsCheck),
                           ((parted, None), onboard.NeedsSame), ((empty, None), onboard.NeedsCommit),
                           ((work, "front", CHECK, "dev"), onboard.Refused), ((work, "front", CHECK, None, None, -1), onboard.Refused)):
            with self.subTest(how=how), self.assertRaises(onboard.Refused) as e:
                onboard.look(k, str(how[0]), *how[1:])
            self.assertIs(type(e.exception), needs, e.exception)
            self.assertNotRegex(e.exception.says, r"(^|\s)--[a-z]")
            self.assertEqual(e.exception.command == f"sia project first-commit {empty}", needs is onboard.NeedsCommit)
        self.slots(FAKE, FAKE)
        for s in onboard.look(k, str(work), check="true", seats=1).steps:
            self.assertNotRegex(f"{s.text} {s.undo}", r"(^|\s)--[a-z]")
        said = onboard.NeedsWord("ann/shop")
        self.assertNotIn("--", said.says)
        self.assertIn("--public", str(said))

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
            self.assertIn("shares no commit with SIA's copy of front, so it looks like another project", out)
            self.assertIn("--name", out)
        self.assertEqual(tree(self.home.kernel), before)
        out = self.onboard(str(other), "--name", "other-front", "--check", CHECK)
        self.assertEqual(self.raw()["projects"]["other-front"]["repo"], "local/other-front")
        git(work, "commit", "-q", "--allow-empty", "-m", "one more commit")  # the first directory moves on: still the same project
        self.assertIn("SIA takes the newer commits", self.onboard(str(work), "--check", CHECK))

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
        self.assertRegex(self.onboard(str(other), "--same"), rf"Done: SIA's copy of the project goes to the last commit of {other}, \w+\. It had 1 commit "
                                                             r"that is not there any more\n")
        self.onboard(str(work), "--name", "other-front", "--check", CHECK)  # another project

    def test_a_directory_that_agents_write_is_not_connected(self):
        k = Kernel(self.home.path)
        for folder in self.where_agents_write(self.local_home()):
            for dry_run in (True, False):
                with self.subTest(folder=folder, dry_run=dry_run):
                    self.refused_unread("that SIA works in. Name your own folder", folder,
                                        lambda: k.onboard(str(folder), name="front", check=CHECK, dry_run=dry_run))

    def test_the_directory_connected_is_your_own_folder(self):
        work = self.local_home()
        self.assertIn(f"Done: SIA remembers {work} as your own folder", self.onboard(str(work), "--check", CHECK))
        self.assertEqual(self.kept(), str(work))
        self.assertIn("--folder goes with an owner/repo", self.onboard(str(work), "--folder", str(work), expect=2))
        self.folder("front")  # as in a home from before SIA kept it
        self.assertIn(f"Done: SIA remembers {work} as your own folder", self.onboard(str(work)))
        self.assertEqual(self.kept(), str(work))
        before = self.snapshot()
        other = self.home.path / "elsewhere" / "front"
        git(self.home.path, "clone", "-q", str(work), str(other))
        self.assertIn("Nothing changed", self.onboard(str(work)))
        self.assertIn("If it is the same project", self.onboard(str(other), expect=2),
                      "a second checkout does not take its place by itself")
        self.assertEqual(self.snapshot(), before)
        work.rename(self.home.path / "gone")
        self.onboard(str(other))
        self.assertEqual(self.kept(), str(other), "the first one is no longer there")

    def test_a_folder_that_shares_commits_with_the_copy_is_taken_and_git_only_reads_there(self):
        work = self.local_home()
        self.onboard(str(work), "--check", CHECK)
        clone, other = self.home.path / "a clone", self.workdir(self.home.path / "other", {"OTHER.md": "another project\n"})
        git(self.home.path, "clone", "-q", str(work), str(clone))
        for folder in (work, clone):  # each has a commit that the other lacks, and SIA's copy has the first one's
            (folder / f"{folder.name}.md").write_text("each goes its own way\n")
            git(folder, "add", "-A")
            git(folder, "commit", "-q", "-m", folder.name)
        git(work, "push", "-q", str(self.home.kernel / "state/projects/front/local.git"), "HEAD:main")
        now = self.trap(clone)
        before = now()
        self.folder("front", str(clone))
        self.assertEqual((self.kept(), now()), (str(clone), before))
        self.assertIn("shares no commit with SIA's copy of front", self.folder("front", str(other), expect=2))
        git(self.home.path, "init", "-q", "empty")
        self.assertIn("has no commit yet", self.folder("front", str(self.home.path / "empty"), expect=2))
        self.assertEqual(self.kept(), str(clone))

    def test_a_shallow_clone_is_the_same_project_as_far_as_its_commits_show(self):
        whole = self.local_home()
        for name in ("two", "three"):
            git(whole, "commit", "-q", "--allow-empty", "-m", name)
        shallow = self.home.path / "shallow/front"
        git(self.home.path, "clone", "-q", "--depth", "1", f"file://{whole}", str(shallow))
        self.onboard(str(shallow), "--check", CHECK)
        git(shallow, "commit", "-q", "--allow-empty", "-m", "four")
        self.takes_newer(shallow)
        self.folder("front", str(shallow))

    def test_a_shallow_clone_that_shows_no_common_commit_is_told_to_fetch_the_older_ones(self):
        whole = self.local_home()
        self.onboard(str(whole), "--check", CHECK)
        for name in ("two", "three"):
            git(whole, "commit", "-q", "--allow-empty", "-m", name)
        shallow = self.home.path / "shallow/front"
        git(self.home.path, "clone", "-q", "--depth", "1", f"file://{whole}", str(shallow))
        before = self.snapshot()
        for command in (self.folder, self.onboard):
            said = command(*(["front"] if command == self.folder else []), str(shallow), expect=2)
            self.assertIn("is a shallow clone, without the project's older commits", said)
            self.assertNotIn("shares no commit", said)
        self.assertEqual(self.snapshot(), before)
        git(self.home.path, *shlex.split(re.search("`git (.+?)`", said)[1]))  # what it says to do
        self.onboard(str(shallow), "--same")
        self.assertEqual(self.kept(), str(shallow))

    def test_connecting_a_directory_again_only_reads_there(self):
        work, copy = self.local_home(), self.home.kernel / "state/projects/front/local.git"
        self.onboard(str(work), "--check", CHECK)
        self.assertIn(f"own copy of the project, at the last commit of {work} (", self.onboard(str(work)))
        ahead = self.home.path / "ahead"
        git(self.home.path, "clone", "-q", "-b", "main", str(copy), str(ahead))
        git(ahead, "commit", "-q", "--allow-empty", "-m", "a commit that the directory lacks")
        git(ahead, "push", "-q", str(copy), "HEAD:main")
        now = self.trap(work)
        before = now()
        self.assertIn(f"own copy of the project, with all that {work} has\n", self.onboard(str(work)))
        self.assertEqual(now(), before)

    def test_a_commit_that_a_partial_clone_lacks_is_not_fetched(self):
        work = self.local_home()
        self.onboard(str(work), "--check", CHECK)
        (work / ".git/refs/heads/main").write_text("1" * 40 + "\n")
        now = self.trap(work)
        before = now()
        for line in (":", "unset GIT_NO_LAZY_FETCH"):  # git before 2.45 does not know it
            with self.subTest(line), self.git_after(line):
                for said, why in ((self.folder("front", str(work), expect=2), "shares no commit with SIA's copy of front"),
                                  (self.onboard(str(work), expect=2), "is a partial clone without some files of its last commits. Fetch them")):
                    self.assertEqual(now(), before)
                    self.assertIn(why, said)

    def test_a_folder_that_git_cannot_read_is_refused(self):
        work = self.local_home()
        self.onboard(str(work), "--check", CHECK)
        before = self.snapshot()
        with mock.patch.object(publish, "GIT_TIMEOUT_SECONDS", 0.0001):
            k = Kernel(self.home.path)
            for code, said in (k.project("folder", "front", str(work), "", None), k.onboard(str(work))):
                self.assertEqual(code, 2)
                self.assertRegex(said, r"git rev-parse did not finish within 0\.0001 seconds\.( Nothing was changed\.)?$")
            self.assertRaisesRegex(ValueError, "did not finish", start.startable, work, k)
        for name in ("two", "three"):
            git(work, "commit", "-q", "--allow-empty", "-m", name)
        two = git(work, "rev-parse", "HEAD~1").strip()
        (work / ".git/objects" / two[:2] / two[2:]).unlink()
        for said in (self.folder("front", str(work), expect=2), self.onboard(str(work), expect=2)):
            self.assertIn(f"Could not read {two}", said)
        self.assertEqual(self.snapshot(), before)

    def test_a_directory_seeds_the_local_repo_and_the_first_order_lands(self):
        work = self.local_home({1: impl_writes({"app.txt": "home page\n"})})
        out = self.onboard(str(work), "--check", CHECK)
        self.assertIn("sia order add --project front", out)
        self.assertEqual(self.raw()["projects"]["front"]["repo"], "local/front")
        repo = self.home.kernel / "state" / "projects" / "front" / "local.git"
        head = git(work, "rev-parse", "HEAD").strip()
        self.assertEqual(git(repo, "--git-dir", str(repo), "rev-parse", "main").strip(), head)
        self.assertIn("Nothing changed", self.onboard(str(work), "--check", CHECK))
        a = self.first_order(repo)
        self.assertTrue(a["reason"].endswith("SIA's copy of the project. `sia project bring front` brings it into your own folder."), a["reason"])
        self.assertFalse((work / "app.txt").exists())

    def test_the_first_order_of_a_shallow_clone_lands(self):
        clone = self.far_away(self.local_home({1: impl_writes({"app.txt": "home page\n"})}), "--depth", "1")
        before = self.on_disk(clone)
        self.onboard(str(clone), "--check", CHECK)
        self.first_order(self.home.kernel / "state/projects/front/local.git")
        self.assertEqual(self.on_disk(clone), before)

    def test_the_first_order_of_a_partial_clone_lands_and_nothing_is_fetched_there(self):
        clone = self.far_away(self.local_home({1: impl_writes({"app.txt": "home page\n"})}), "--filter=blob:none")
        now = self.trap(clone)
        before = now()
        self.onboard(str(clone), "--check", CHECK)
        self.first_order(self.home.kernel / "state/projects/front/local.git")
        self.assertEqual(now(), before)

    def test_a_shallow_clone_that_got_the_rest_later_stays_the_same_project(self):
        clone = self.far_away(self.local_home({1: impl_writes({"app.txt": "home page\n"})}), "--depth", "1")
        self.onboard(str(clone), "--check", CHECK)
        git(clone, "fetch", "-q", "--unshallow", str(self.home.path / "far away"))
        self.with_older(clone)
        self.takes_newer(clone)
        self.first_order(self.home.kernel / "state/projects/front/local.git")

    def test_a_partial_clone_that_lacks_nothing_is_like_any_other(self):
        clone = self.far_away(self.local_home(), "--filter=blob:limit=1m")
        self.onboard(str(clone), "--check", CHECK)
        self.with_older(clone)
        self.takes_newer(clone)

    def test_a_partial_clone_fetches_what_it_lacks_only_to_bring_in_older_commits(self):
        whole = self.local_home()
        clone = self.far_away(whole, "--filter=blob:none")
        self.onboard(str(clone), "--check", CHECK)
        git(clone, "commit", "-q", "--allow-empty", "-m", "four")
        self.takes_newer(clone)
        (self.home.path / "far away").rename(whole)
        self.with_older(clone)
        said = self.onboard(str(clone), expect=2)
        self.assertIn("is a partial clone without some files of its last commits", said)
        git(self.home.path, *shlex.split(re.search("`git (.+?)`", said)[1]))  # what it says to do
        self.takes_newer(clone)

    def test_a_folder_that_ends_before_a_shallow_copy_starts_is_told_to_fetch(self):
        whole = self.local_home()
        behind = self.home.path / "behind/front"
        git(self.home.path, "clone", "-q", str(whole), str(behind))
        for name in ("two", "three"):
            git(whole, "commit", "-q", "--allow-empty", "-m", name)
        shallow = self.home.path / "shallow/front"
        git(self.home.path, "clone", "-q", "--depth", "1", f"file://{whole}", str(shallow))
        self.onboard(str(shallow), "--check", CHECK)
        before = self.snapshot()
        for command in (self.folder, self.onboard):
            said = command(*(["front"] if command == self.folder else []), str(behind), expect=2)
            self.assertIn("so nothing shows whether both are one project", said)
            self.assertNotIn("shares no commit", said)
        self.assertEqual(self.snapshot(), before)
        git(self.home.path, *shlex.split(re.search("`git (.+?)`", said)[1]))  # what it says to do
        self.assertIn("It had 2 commits that are not there any more", self.onboard(str(behind), "--same"))
        self.assertEqual(self.kept(), str(behind))
        git(behind, "checkout", "-q", "--orphan", "new")
        git(behind, "commit", "-q", "-m", "another history")
        self.assertIn("shares no commit with SIA's copy of front", self.folder("front", str(behind), expect=2))

    def test_a_clone_without_all_files_of_its_last_commit_is_told_to_fetch_them(self):
        whole = self.local_home()
        (whole / "docs").mkdir()
        (whole / "docs/guide.md").write_text("not in a sparse checkout\n")
        git(whole, "add", "-A")
        clone, before = self.far_away(whole, "--filter=blob:none", "--sparse"), self.snapshot()
        for args in ((), ("--dry-run",)):
            said = self.onboard(str(clone), "--check", CHECK, *args, expect=2)
            self.assertIn("is a partial clone without some files of its last commit. Fetch them with `git", said)
        with mock.patch.object(project_tree, "git_is", return_value=False):
            older = Kernel(self.home.path).onboard(str(clone), check=CHECK)[1]
        self.assertEqual(self.snapshot(), before)
        (self.home.path / "far away").rename(whole)
        # what it says for a git before 2.36, such as the 2.34 of Ubuntu 22.04, which any git can do
        other = self.home.path / "other/front"
        shutil.copytree(clone, other, symlinks=True)
        self.assertNotIn("--refetch", older)
        git(self.home.path, *shlex.split(re.search("`git (.+?)`", older)[1].replace(str(clone), str(other))))
        self.assertFalse(project_tree.lacks(other, git(other, "rev-parse", "HEAD").strip()))
        git(self.home.path, *shlex.split(re.search("`git (.+?)`", said)[1]))  # and what it says for the git here
        self.onboard(str(clone), "--check", CHECK)


if __name__ == "__main__":
    import unittest
    unittest.main()
