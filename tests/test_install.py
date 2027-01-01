"""The README's install command, as a person types it, with a stand-in for GitHub: `curl` gives an archive of this code, made
as GitHub makes one. Each test has a HOME of its own.

python3 -m unittest tests.test_install -v
"""

from __future__ import annotations

import fcntl
import itertools
import json
import os
import random
import re
import shlex
import shutil
import signal
import subprocess
import tarfile
import tempfile
import threading
import time
import unittest
from pathlib import Path

from kernel import demo, kernels, runs, service
from tests.test_orchestration import REVIEWER_PASS, SMALL_WORKFLOW, implementer_ok

REPO = Path(__file__).resolve().parent.parent
GIT = ["git", "-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false"]
MARK = "# added by the SIA installer"
LINE = f'export PATH="$HOME/.local/bin:$PATH"  {MARK}\n'
START_UP = ".profile" if os.uname().sysname == "Darwin" else ".bashrc"  # what bash reads in a new terminal
# It gives the archive for its own address only, and with CUT the first bytes of it, as when the line goes down.
CURL = """pwd >> "$SEEN"
for address; do :; done
[ "$address" = "$ADDRESS" ] || { echo "no such address: $address" >&2; exit 22; }
[ -z "${CUT:-}" ] || { head -c "$CUT" "$ARCHIVE"; echo "the line went down" >&2; exit 18; }
exec cat "$ARCHIVE"
"""


def documented(doc: str = "README.md") -> str:
    """The one line of a document that installs SIA."""
    (line,) = [x for x in (REPO / doc).read_text().splitlines() if x.endswith("/install.sh)")]
    return line


def whole(source: Path) -> dict[str, tuple]:
    """What an SIA installed from the source, a folder or an archive, holds: each file, and whether it can be run."""
    if source.is_dir():
        files = holds(source)
    else:
        with tarfile.open(source) as t:
            files = {m.name.split("/", 1)[1]: (m.linkname or t.extractfile(m).read(), not m.issym() and bool(m.mode & 0o100))
                     for m in t if m.isfile() or m.issym()}
    return no_names({**files, kernels.INSTALLED: (b"", False)})


def no_names(files: dict) -> dict:
    """An archive says its commit, its tree and the names it has there: a clone can have other names."""
    return {**files, kernels.STAMP: (files[kernels.STAMP][0][:81], False)} if kernels.STAMP in files else files


def holds(root: Path) -> dict[str, tuple]:
    return no_names({str(p.relative_to(root)): (os.readlink(p), False) if p.is_symlink() else (p.read_bytes(), bool(p.stat().st_mode & 0o100))
                     for p in root.rglob("*") if "__pycache__" not in p.parts and (p.is_symlink() or p.is_file())})


def tree(root: Path) -> dict[str, str]:
    """What is at root, without the caches Python writes."""
    return {str(p.relative_to(root)): os.readlink(p) if p.is_symlink() else p.read_text(errors="replace") if p.is_file() else ""
            for p in root.rglob("*") if "__pycache__" not in p.parts}


class Case(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp = Path(os.path.realpath(tempfile.mkdtemp(prefix="sia-install-")))
        cls.addClassCleanup(shutil.rmtree, cls.tmp, True)
        cls.github = cls.tmp / "github"
        shutil.copytree(REPO, cls.github, ignore=shutil.ignore_patterns(".git", "__pycache__", "*.pyc"))
        commit = cls.github / kernels.STAMP
        if not commit.read_text().startswith("$"):  # this code came from an archive, which has it filled in
            commit.write_bytes(kernels.UNFILLED)
        subprocess.run([*GIT, "init", "-q", "-b", "master", str(cls.github)], check=True)
        cls.old, cls.old_archive = cls.commit("old")
        with open(cls.github / "kernel" / "records.py", "a") as f:
            f.write("\n# a newer SIA\n")
        cls.new, cls.new_archive = cls.commit("new")
        _, cls.release_archive = cls.commit(f"v{kernels.VERSION}")
        (cls.github / "kernel" / "cli.py").write_text("raise SystemExit('this SIA does not start')\n")
        _, cls.broken_archive = cls.commit("broken")
        cls.small_old, cls.small_new = cls.small("old"), cls.small("new")

    @classmethod
    def small(cls, name: str) -> Path:
        """An SIA of a few files with this installer, for the tests that install it at every step."""
        root = cls.tmp / f"small-{name}"
        for rel, text in {"bin/sia": f"#!/bin/sh\necho 'SIA {name}'\n", kernels.STAMP: name, "guard/logic.py": name,
                          "install.sh": (REPO / "install.sh").read_text(), f"docs/{name}.md": name}.items():
            (root / rel).parent.mkdir(parents=True, exist_ok=True)
            (root / rel).write_text(text)
        (root / "bin" / "sia").chmod(0o755)
        return root

    @classmethod
    def commit(cls, name: str) -> tuple[str, Path]:
        """A commit on GitHub, as `sia --version` names it, and GitHub's archive of it."""
        git, archive = [*GIT, "-C", str(cls.github)], cls.tmp / f"{name}.tar.gz"
        subprocess.run([*git, "add", "-A"], check=True)
        subprocess.run([*git, "commit", "-q", "--allow-empty", "-m", name], check=True)
        subprocess.run([*git, "tag", name], check=True)
        subprocess.run([*git, "archive", "--format=tar.gz", "--prefix=sia-master/", "-o", str(archive), "HEAD"], check=True)
        sha = subprocess.run([*git, "rev-parse", "HEAD"], capture_output=True, text=True, check=True).stdout
        return f"SIA {kernels.VERSION}+{sha[:8]}", archive

    def setUp(self) -> None:
        d = Path(os.path.realpath(tempfile.mkdtemp(dir=self.tmp)))
        self.home, self.tools, self.seen = d / "a person", d / "tools", d / "seen"
        self.home.mkdir()
        self.tools.mkdir()
        self.tool("curl", CURL)
        self.tool("sudo", "echo sudo was asked for >&2\nexit 1\n")
        self.app, self.command = self.home / ".local/share/sia", self.home / ".local/bin/sia"
        self.env = {"HOME": str(self.home), "PATH": f"{self.tools}:{os.environ['PATH']}", "SHELL": "/bin/bash", "SEEN": str(self.seen),
                    "ADDRESS": re.search(r"https://\S+", documented())[0], "LANG": "en_US.UTF-8"}
        self.addCleanup(self.empty_the_temp_folder)

    def empty_the_temp_folder(self) -> None:
        for folder in self.seen.read_text().splitlines() if self.seen.exists() else ():
            shutil.rmtree(folder, ignore_errors=True)

    def sh(self, command: str, **env) -> tuple[int, str]:
        r = subprocess.run(["sh", "-c", command], env={**self.env, **env}, cwd=self.home, stdout=subprocess.PIPE,
                           stderr=subprocess.STDOUT, text=True, timeout=120)
        return r.returncode, r.stdout

    def install(self, archive: Path, **env) -> tuple[int, str]:
        return self.sh(documented(), ARCHIVE=str(archive), **env)

    def tool(self, name: str, text: str) -> None:
        """A program of this name comes first on the PATH. In text, REAL is the one it stands for."""
        (self.tools / name).write_text("#!/bin/sh\n" + text.replace("REAL", shutil.which(name)))
        (self.tools / name).chmod(0o755)

    def no_tool(self, *names: str) -> None:
        for name in names:
            (self.tools / name).unlink()

    def remove(self, **env) -> tuple[int, str]:
        return self.sh("sh ~/.local/share/sia/install.sh --remove", **env)

    def is_whole(self, source: Path, left: tuple[str, ...] = ()) -> None:
        """Every file of the source is installed as it is there, and nothing else is, and no work folder is left, or one
        with nothing but `left`."""
        want, have = whole(source), holds(self.app)
        self.assertEqual(sorted(k for k in {*want, *have} if want.get(k) != have.get(k)), [])
        self.assertEqual(os.readlink(self.command), str(self.app / "bin" / "sia"))
        work = self.app.with_name(".sia-installing")
        self.assertTrue(not work.exists() or left and {p.name for p in work.iterdir()} <= set(left))

    def nothing_is_left(self) -> None:
        self.assertFalse(os.path.lexists(self.command))
        self.assertEqual([p.name for p in self.app.parent.iterdir()], [])

    def installed(self) -> str:
        """Which SIA is installed, asked as the installer asks it, and reached by its place on the PATH."""
        code, out = self.sh("sia --version", PATH=f"{self.command.parent}:{self.env['PATH']}", SIA_HOME="")
        self.assertEqual(code, 0, out)
        self.assertIn(str(self.app), out)
        return out.split(" (")[0]


class Install(Case):
    def test_one_line_installs_it_and_a_second_undoes_it(self):
        for name in (".bashrc", ".profile"):  # with no line end, as some editors leave it
            (self.home / name).write_text("alias ll='ls -l'")
        code, out = self.install(self.old_archive)
        self.assertEqual(code, 0, out)
        self.assertEqual(self.installed(), self.old)
        for told in (self.old, str(self.app), str(self.command), "a new terminal knows sia", 'export PATH="$HOME/.local/bin:$PATH"'):
            self.assertIn(told, out)
        self.assertEqual([p.name for p in self.app.parent.iterdir()], ["sia"], "a temporary folder is left")
        self.assertEqual((self.home / START_UP).read_text(), "alias ll='ls -l'\n" + LINE)
        code, out = self.sh(re.search(r"^Undo it: (.+)$", out, re.M)[1])
        self.assertEqual(code, 0, out)
        self.nothing_is_left()
        self.assertEqual({k: v.strip() for k, v in tree(self.home).items() if v}, dict.fromkeys((".bashrc", ".profile"), "alias ll='ls -l'"))

    def test_a_new_terminal_knows_the_command(self):
        for shell, there in (("bash", ()), ("zsh", ()), ("bash", (".bash_login",)), ("bash", (".profile", ".bash_login", ".bash_profile"))):
            if not (path := shutil.which(shell)):
                continue
            for name in there:
                (self.home / name).write_text("")
            with self.subTest(shell, there=there):
                self.assertEqual(self.install(self.old_archive, SHELL=path)[0], 0)
                how = "-lic" if os.uname().sysname == "Darwin" else "-ic"  # a terminal on a Mac opens a login shell
                r = subprocess.run([path, how, "command -v sia"], env={"HOME": str(self.home), "PATH": "/usr/bin:/bin"},
                                   stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=60)
                self.assertEqual(r.stdout.strip().splitlines()[-1:], [str(self.command)], r.stderr)
                self.assertEqual(self.sh(f"sh '{self.app}/install.sh' --remove")[0], 0)

    def test_the_commands_it_prints_start_with_that_word_once_the_terminal_knows_it(self):
        self.assertEqual(self.install(self.old_archive)[0], 0)
        for path, start in ((self.env["PATH"], f"python3 {shlex.quote(str(self.app / 'bin' / 'sia'))} start"),
                            (f".local/bin:{self.env['PATH']}", f"python3 {shlex.quote(str(self.app / 'bin' / 'sia'))} start"),
                            (f"{self.command.parent}:{self.env['PATH']}", "sia start")):
            out = self.sh(f"python3 '{self.command}' --home /no/home/there open", PATH=path)[1]
            self.assertIn(f"make one with `{start}`", out)

    def test_the_command_does_not_stay_on_a_path_that_other_programs_need(self):
        self.install(self.old_archive)
        (self.command.parent / "claude").write_text("")
        code, out = self.sh(f"sh '{self.app}/install.sh' --remove")
        self.assertEqual(code, 0, out)
        self.assertFalse(self.command.is_symlink())
        self.assertIn("other programs are there", out)
        self.assertEqual((self.home / START_UP).read_text(), LINE)

    def test_what_it_did_not_make_stays_and_stops_it(self):
        def folder():
            self.app.mkdir(parents=True)
            (self.app / "wallet").write_text("theirs")

        def product():  # it has an installer of its own
            folder()
            (self.app / "install.sh").write_text("theirs")

        def elsewhere():  # a link, even to a copy that was ours
            self.app.parent.mkdir(parents=True)
            (self.home / "moved").mkdir(exist_ok=True)
            (self.home / "moved" / kernels.INSTALLED).write_text("")
            self.app.symlink_to(self.home / "moved")

        def program():
            self.command.parent.mkdir(parents=True)
            self.command.write_text("theirs")

        def link():
            self.command.parent.mkdir(parents=True)
            self.command.symlink_to("/opt/other/sia")

        def clone():
            subprocess.run([*GIT, "clone", "-q", "--depth", "1", "--branch", "new", self.github.as_uri(), str(self.app)], check=True,
                           capture_output=True)
        for theirs in (folder, product, elsewhere, program, link, clone):
            with self.subTest(theirs.__name__):
                theirs()
                before = tree(self.home / ".local")
                for command in (documented(), f"sh '{self.github}/install.sh' --remove"):
                    code, out = self.sh(command, ARCHIVE=str(self.old_archive))
                    self.assertNotEqual(code, 0)
                    self.assertIn("Nothing was changed", out)
                    self.assertEqual(tree(self.home / ".local"), before)
                shutil.rmtree(self.home / ".local")

    def test_no_home_goes_into_its_folder_and_one_that_is_there_stops_it(self):
        self.install(self.old_archive)
        (self.home / "short").symlink_to(self.app)
        for folder in (self.app / "home", self.home / "short" / "a" / "home"):
            code, out = self.sh(f"python3 '{self.command}' init '{folder}' --agent claude-code --usd 1 --minutes 5")
            self.assertEqual(code, runs.EXIT_REFUSED, out)
            self.assertIn("where SIA is installed. The next install replaces that folder.", out)
            self.assertFalse(folder.exists())
        config = self.app / "data" / "a home" / "kernel" / "config.json"  # moved there, or made by an SIA of before
        config.parent.mkdir(parents=True)
        config.write_text("{}")
        for code, out in (self.install(self.new_archive), self.remove()):
            self.assertEqual(code, 1, out)
            self.assertIn(f"Nothing was changed. An SIA home is inside {self.app}: {config}. Move that home away first.", out)
        self.assertEqual((config.read_text(), self.installed()), ("{}", self.old))

    def test_a_folder_that_cannot_be_written_stops_it_before_anything_is_gone(self):
        self.install(self.old_archive)
        self.app.chmod(0o555)
        self.addCleanup(self.app.chmod, 0o755)
        for code, out in (self.install(self.new_archive), self.remove()):
            self.assertEqual((code, f"Nothing was changed. {self.app} cannot be written." in out), (1, True), out)
        self.assertEqual(self.installed(), self.old)

    def test_a_clone_installs_its_last_commit(self):
        """Also one that git was told to give other line ends."""
        for setting in ("core.autocrlf=false", "core.autocrlf=true"):
            with self.subTest(setting):
                clone = self.home / setting
                subprocess.run([*GIT, "clone", "-q", "-c", setting, "--depth", "1", "--branch", "new", self.github.as_uri(),
                                str(clone)], check=True, capture_output=True)
                (clone / "kernel" / "cli.py").write_text("raise SystemExit('not committed')\n")
                code, out = self.sh(f"sh {setting}/install.sh")
                self.assertEqual(code, 0, out)
                self.assertEqual(self.installed(), self.new)
                self.is_whole(self.new_archive)
                self.assertEqual(self.remove()[0], 0)

    def test_it_copies_only_an_sia(self):
        """Piped into sh, or with no temporary folder to unpack in, it does not take the folder it happens to be in."""
        (self.home / "photo").write_text("theirs")
        before = tree(self.home)
        code, out = self.sh(f"sh < '{REPO}/install.sh'")
        self.assertNotEqual(code, 0)
        self.assertIn("Nothing was changed", out)
        self.assertEqual(tree(self.home), before)
        self.tool("mktemp", "echo the disk is full >&2; exit 1\n")
        self.assertNotEqual(self.install(self.old_archive)[0], 0)
        self.assertEqual(tree(self.home), before)

    def test_it_needs_a_home_and_a_python_and_says_which(self):
        before = tree(self.home)
        for home in ("", "/no/such/folder"):
            code, out = self.install(self.old_archive, HOME=home)
            self.assertNotEqual(code, 0)
            self.assertIn("Nothing was changed. HOME", out)
            self.assertNotIn("Python", out)
        self.tool("python3", "echo no python here >&2; exit 1\n")
        self.assertIn("Nothing was changed. SIA needs Python", self.install(self.old_archive)[1])
        self.assertEqual(tree(self.home), before)
        self.no_tool("python3")
        self.assertNotIn("Python 3", self.install(self.broken_archive)[1], "this one does not start for another reason")

    def test_a_cdpath_does_not_lead_it_elsewhere(self):
        code, out = self.install(self.old_archive, CDPATH=f"{self.tmp}:.")
        self.assertEqual(code, 0, out)
        self.assertEqual(self.installed(), self.old)

    def test_the_same_home_by_another_name_is_the_same_home(self):
        (self.home.parent / "link").symlink_to(self.home)
        for home in (self.home, f"{self.home}/", self.home.parent / "link"):
            with self.subTest(home):
                code, out = self.install(self.old_archive, HOME=str(home))
                self.assertEqual(code, 0, out)
        self.assertEqual(self.remove(HOME=f"{self.home.parent}/link/")[0], 0)
        self.nothing_is_left()

    def test_it_says_what_it_cannot_write(self):
        (self.home / ".local").mkdir()
        self.command.parent.write_text("not a folder")
        code, out = self.install(self.old_archive)
        self.assertNotEqual(code, 0)
        self.assertIn("Nothing was changed", out)
        self.assertEqual([p.name for p in self.app.parent.glob("*")], [])
        self.command.parent.unlink()
        (self.home / START_UP).mkdir()  # as unwritable as a file can be, also for root
        code, out = self.install(self.old_archive)
        self.assertEqual(code, 0, out)
        self.assertEqual(self.installed(), self.old)
        self.assertIn(LINE.strip(), out)
        self.assertNotIn("Added a line", out)


class Remove(Case):
    def test_it_takes_out_its_own_line_and_no_other(self):
        self.install(self.old_archive)
        file = self.home / START_UP
        mine = f'export PATH="$HOME/go/bin:$HOME/.local/bin:$PATH"  {MARK}\n'
        file.write_text(f"one\n{LINE}{mine}caf\xe9 = 1\n", encoding="latin-1")
        (self.home / f"{START_UP}.sia").write_text("theirs")
        code, out = self.remove()
        self.assertEqual(code, 0, out)
        self.assertEqual(file.read_text(encoding="latin-1"), f"one\n{mine}caf\xe9 = 1\n")
        self.assertEqual((self.home / f"{START_UP}.sia").read_text(), "theirs")
        self.install(self.old_archive)
        self.assertEqual(file.read_text(encoding="latin-1").count(MARK), 1, "a line that somebody changed is not added again")
        self.assertIn("somebody changed", self.remove()[1])
        self.assertEqual(file.read_text(encoding="latin-1"), f"one\n{mine}caf\xe9 = 1\n")

    def test_stopped_anywhere_it_can_be_done_again(self):
        """Killed while rm is at work, which has left only the kernel folder: that is not taken for an SIA to put back."""
        self.install(self.old_archive)
        self.tool("rm", """case "$*" in *share/.sia*) ;; *) exec REAL "$@";; esac
for at; do (cd "$at" 2> /dev/null && find . ! -name . -prune ! -name kernel -exec REAL -rf {} +); done
kill -9 $PPID
""")
        self.assertNotEqual(self.remove()[0], 0)
        self.no_tool("rm")
        code, out = self.install(self.new_archive)
        self.assertEqual(code, 0, out)
        self.assertIn("Installed", out)
        self.is_whole(self.new_archive)
        self.assertEqual(self.remove()[0], 0)
        self.nothing_is_left()

    def test_ctrl_c_does_not_stop_it_halfway(self):
        self.install(self.old_archive)
        for name in ("mv", "rm"):
            self.tool(name, 'kill -INT $PPID\nexec REAL "$@"\n')
        code, out = self.remove()
        self.assertEqual(code, 0, out)
        self.nothing_is_left()

    def test_a_service_that_needs_it_stops_it(self):
        """Also in a home whose name those files write another way."""
        self.home = self.home.rename(self.home.with_name("R&D 100% <a>"))
        self.app, self.command = self.home / ".local/share/sia", self.home / ".local/bin/sia"
        self.env["HOME"] = str(self.home)
        self.install(self.old_archive)
        its = self.home / "my \"SIA\" home's $HOME `id` \\1"
        for system in ("darwin", "linux"):
            with self.subTest(system):
                unit = service.unit(its, system, user_home=self.home, entry=self.app / "bin" / "sia")
                unit.file.parent.mkdir(parents=True)
                unit.file.write_text(service.render(unit))
                before = tree(self.home)
                code, out = self.remove()
                self.assertNotEqual(code, 0)
                self.assertIn(str(unit.file), out)
                command = next(x for x in out.splitlines() if x.startswith("  sia --home "))
                typed = subprocess.run(["/bin/sh", "-c", 'sia() { printf "%s|" "$@"; }; ' + command], capture_output=True, text=True)
                self.assertEqual(typed.stdout, f"--home|{its}|service|uninstall|", command)
                self.assertEqual(tree(self.home), before)
                unit.file.unlink()
        self.assertEqual(self.remove()[0], 0)

    def test_what_its_page_leaves_is_named(self):
        left = [self.home / ".sia-open", self.home / "Applications" / "SIA.app"]
        self.install(self.old_archive)
        for f in left:
            f.mkdir(parents=True)
        code, out = self.remove()
        self.assertEqual((code, sorted(out.splitlines()[-2:])), (0, sorted(map(str, left))), out)  # `ls` sorts as the language says
        self.assertTrue(all(f.is_dir() for f in left))

    @unittest.skipIf(os.geteuid() == 0, "root can delete everything")
    def test_a_file_that_cannot_be_deleted_is_named_and_blocks_nothing(self):
        def locked() -> None:
            (self.app / "kernel" / "stuck").mkdir()
            (self.app / "kernel" / "stuck" / "file").write_text("")
            (self.app / "kernel" / "stuck").chmod(0o555)

        def told(out: str) -> None:
            kept = Path(re.search(r"They are in (.+): delete", out)[1])
            self.assertTrue((kept / "old" / "kernel" / "stuck" / "file").exists() or (kept / "gone" / "kernel" / "stuck" / "file").exists())
            next(kept.glob("*/kernel/stuck")).chmod(0o755)
            shutil.rmtree(kept)
        self.install(self.old_archive)
        locked()
        for archive in (self.new_archive, self.old_archive):
            code, out = self.install(archive)
            self.assertEqual(code, 0, out)
            self.is_whole(archive)
            told(out)
            locked()
        code, out = self.remove()
        self.assertEqual(code, 0, out)
        told(out)
        self.nothing_is_left()
        self.assertNotIn("could not be deleted", self.install(self.old_archive)[1])


class Update(Case):
    def test_a_download_that_stops_halfway_or_does_not_start_changes_nothing(self):
        def broken_off(archive: Path, before: dict) -> None:
            for cut in (0, 100, archive.stat().st_size // 2):
                with self.subTest(archive.name, cut=cut):
                    self.assertNotEqual(self.install(archive, CUT=str(cut))[0], 0)
                    self.assertEqual(tree(self.home), before)
        broken_off(self.old_archive, {})
        self.assertEqual(self.install(self.old_archive)[0], 0)
        before = tree(self.home)
        broken_off(self.new_archive, before)
        code, out = self.install(self.broken_archive)
        self.assertNotEqual(code, 0)
        self.assertIn("Nothing was changed", out)
        self.assertEqual(tree(self.home), before)
        self.assertEqual(self.installed(), self.old)

    def test_a_download_without_its_last_byte_installs_all_of_it_or_nothing(self):
        """Every file came by then. Whether tar misses the end of the archive depends on how long it is."""
        code, _ = self.install(self.old_archive, CUT=str(self.old_archive.stat().st_size - 1))
        if code:
            self.assertEqual(tree(self.home), {})
        else:
            self.is_whole(self.old_archive)

    def test_the_same_line_again_updates_it_and_says_so(self):
        self.assertEqual(documented("docs/operator-guide.md"), documented())
        self.install(self.old_archive)
        def start_up():
            return [p.read_text() for p in self.home.iterdir() if p.is_file()]
        before = start_up()
        self.assertIn(MARK, "".join(before))
        (self.app / "kernel" / "gone.py").write_text("not in the next version")
        code, out = self.install(self.new_archive)
        self.assertEqual(code, 0, out)
        self.assertEqual(self.installed(), self.new)
        self.assertIn(f"Updated {self.old} to {self.new}", out)
        self.assertFalse((self.app / "kernel" / "gone.py").exists())
        self.assertEqual(start_up(), before, "one line on the PATH is enough")
        self.assertIn("installed already", self.install(self.new_archive)[1])

    def test_a_run_that_was_killed_is_put_right_by_the_next(self):
        """Killed after each step that makes, moves or deletes something of SIA."""
        old, new = (f"sh '{x}/install.sh'" for x in (self.small_old, self.small_new))
        count, steps = self.tools / "count", ("mkdir", "mv", "ln", "rm", "rmdir")
        for first, then in itertools.product((new, f"{new} --remove"), repeat=2):
            for step in itertools.count(1):
                self.assertEqual(self.sh(old)[0], 0)
                count.write_text("")
                for name in steps:
                    self.tool(name, f"""REAL "$@" || exit
case "$*" in *share/sia*|*share/.sia*) echo >> "{count}";; esac
[ $(wc -l < "{count}") -ne {step} ] || kill -9 $PPID
""")
                killed = self.sh(first)[0]
                self.no_tool(*steps)
                if not killed:
                    break
                with self.subTest(first=first[-9:], then=then[-9:], step=step):
                    code, out = self.sh(then)
                    if then == new:
                        self.assertEqual(code, 0, out)
                        self.is_whole(self.small_new)
                    else:
                        self.assertTrue(code == 0 or "no installed SIA" in out, out)
                        self.nothing_is_left()
            self.assertGreater(step, 4)

    def test_what_a_killed_update_had_moved_away_comes_back(self):
        """Also when the next run does not get as far as a new copy."""
        self.install(self.old_archive)
        self.tool("mv", 'REAL "$@"\ncase "$2" in */old) kill -9 $PPID;; esac\n')
        self.assertNotEqual(self.install(self.new_archive)[0], 0)
        self.assertFalse(self.app.exists())
        self.no_tool("mv")
        code, out = self.install(self.broken_archive)
        self.assertNotEqual(code, 0, out)
        self.is_whole(self.old_archive)

    def test_a_copy_that_a_person_made_beside_it_stays(self):
        self.install(self.old_archive)
        backup = self.app.with_name("sia.backup")  # six letters, as mktemp would give
        subprocess.run(["cp", "-R", str(self.app), str(backup)], check=True)
        (backup / "kernel" / "cli.py").write_text("their edit")
        before = tree(backup)
        for step in (lambda: self.install(self.old_archive), lambda: self.install(self.new_archive), self.remove):
            code, out = step()
            self.assertEqual(code, 0, out)
            self.assertEqual(tree(backup), before)

    def test_a_work_folder_that_it_did_not_make_stays_and_stops_it(self):
        work = self.app.with_name(".sia-installing")
        (work / "old").mkdir(parents=True)
        (work / "old" / "notes").write_text("theirs")
        for command in (documented(), f"sh '{REPO}/install.sh' --remove"):
            code, out = self.sh(command, ARCHIVE=str(self.old_archive))
            self.assertNotEqual(code, 0)
            self.assertIn(f"Nothing was changed. {work}", out)
            self.assertEqual(tree(self.app.parent), {".sia-installing": "", ".sia-installing/old": "", ".sia-installing/old/notes": "theirs"})

    def test_the_old_one_stays_until_the_new_one_is_in_place(self):
        self.install(self.old_archive)
        for name, what in (("mv", "*/new"), ("cp", "*"), ("mkdir", "*")):
            with self.subTest(name):
                self.tool(name, f'case "$1" in {what}) echo the disk went away >&2; exit 1;; esac\nexec REAL "$@"\n')
                code, out = self.install(self.new_archive)
                self.no_tool(name)
                self.assertNotEqual(code, 0)
                self.assertIn("Nothing was changed", out)
                self.is_whole(self.old_archive)

    def test_ctrl_c_does_not_stop_the_swap_halfway(self):
        self.install(self.old_archive)
        self.tool("mv", 'kill -INT $PPID\nexec REAL "$@"\n')
        code, out = self.install(self.new_archive)
        self.assertEqual(code, 0, out)
        self.assertEqual(self.installed(), self.new)


class TwoAtOnce(Case):
    """While one waits at a step, another one starts."""

    def setUp(self) -> None:
        super().setUp()
        self.old_one, self.new_one = (f"sh '{x}/install.sh'" for x in (self.small_old, self.small_new))
        self.at, self.go = self.tools / "at", self.tools / "go"
        # Wait, and end with the whole command when a failed test never says go and its folder is gone.
        self.wait = f'until [ -e "{self.go}" ]; do [ -d "{self.tools}" ] || kill -9 0; sleep 0.02; done'

    def begin(self, command: str, **env) -> subprocess.Popen:
        run = subprocess.Popen(["sh", "-c", f"exec {command}"], env={**self.env, **env}, cwd=self.home, stdout=subprocess.PIPE,
                               stderr=subprocess.STDOUT, text=True, start_new_session=True)
        self.addCleanup(run.stdout.close)
        return run

    def held(self, command: str, step: int = 1, tools=("mkdir", "cp", "mv", "ln", "rm", "rmdir")) -> subprocess.Popen | None:
        """Begin command on an old SIA, and hold it before its step number `step`. None when it has fewer: it has ended."""
        self.assertEqual(self.sh(self.old_one)[0], 0)
        count = self.tools / "count"
        count.write_text("")
        self.at.unlink(missing_ok=True)
        self.go.unlink(missing_ok=True)
        for name in tools:
            self.tool(name, f"""case "${{SLOW:-}}$*" in yes*share/sia*|yes*share/.sia*)
    echo >> "{count}"
    if [ $(wc -l < "{count}") -eq {step} ]; then : > "{self.at}"; {self.wait}; fi ;;
esac
exec REAL "$@"
""")
        run = self.begin(command, SLOW="yes")
        while run.poll() is None and not self.at.exists():
            time.sleep(0.01)
        return run if self.at.exists() else None

    def end(self, run: subprocess.Popen) -> str:
        self.go.write_text("")
        return run.communicate(timeout=60)[0]

    def test_the_second_one_stops_and_the_first_one_ends_whole(self):
        """Before the first has the lock, or when it has given it back, the second one simply does its work."""
        refused = 0
        for first in (self.new_one, f"{self.new_one} --remove"):
            for step in itertools.count(1):
                if not (run := self.held(first, step)):
                    break
                with self.subTest(first=first[-9:], step=step):
                    for second in (self.new_one, f"{self.new_one} --remove"):
                        code, out = self.sh(second)
                        busy = "Another install or removal of SIA is running" in out
                        self.assertEqual(code != 0, busy or "no installed SIA" in out, out)
                        refused += busy
                    out = self.end(run)
                    self.assertEqual(run.returncode != 0, "Nothing was changed" in out, out)
                    if self.app.exists():
                        self.is_whole(self.small_new)
                    else:
                        self.nothing_is_left()
        self.assertGreater(refused, 10)

    def test_stopping_either_one_leaves_a_whole_sia(self):
        for sig in (signal.SIGINT, signal.SIGKILL):
            for step in itertools.count(1):
                if not (run := self.held(self.new_one, step)):
                    break
                with self.subTest(sig, step=step):
                    second = self.begin(self.new_one)
                    time.sleep(random.uniform(0, 0.2))
                    self.stop(second, sig)
                    second.communicate(timeout=60)
                    self.stop(run, sig)
                    self.end(run)
                    if sig == signal.SIGINT:  # the exit codes are true. One that has no lock yet may leave its file
                        self.is_whole(self.small_new if 0 in (run.returncode, second.returncode) else self.small_old, left=("lock",))
                    self.assertEqual(self.sh(self.new_one)[0], 0)
                    self.is_whole(self.small_new)

    @staticmethod
    def stop(run: subprocess.Popen, sig: int) -> None:
        """As Ctrl-C does: every program of the command gets it."""
        try:
            os.killpg(run.pid, sig)
        except (ProcessLookupError, PermissionError):  # they have all ended: macOS says it the second way
            pass

    def test_the_lock_of_a_killed_one_holds_while_its_cp_still_writes(self):
        run = self.held(self.new_one, tools=("cp",))
        shells = subprocess.run(["pgrep", "-g", str(run.pid), "-f", "install.sh"], capture_output=True, text=True).stdout.split()
        self.assertTrue(shells)
        for pid in shells:
            os.kill(int(pid), signal.SIGKILL)
        self.assertIn("Another install or removal of SIA is running", self.sh(self.new_one)[1])
        self.assertEqual((self.app / "guard" / "logic.py").read_text(), "old")
        self.end(run)
        self.assertEqual(self.sh(self.new_one)[0], 0)
        self.is_whole(self.small_new)

    def test_a_lock_file_that_is_deleted_is_no_lock(self):
        """One run opens the lock file just before its holder deletes it, and gets the lock while a third run is at work."""
        late, now = self.tools / "late", self.tools / "now"
        wait = self.wait.replace(str(self.go), str(now))
        self.tool("python3", f"""case "${{LATE:-}}$*" in yes*flock*) : > "{late}"; {wait} ;; esac
exec REAL "$@"
""")
        first = self.begin(self.old_one, LATE="yes")
        while not late.exists():
            time.sleep(0.01)
        third = self.held(self.new_one, tools=("cp",))  # a second one came and went before it, with the same lock file
        now.write_text("")
        self.assertIn("Another install or removal of SIA is running", first.communicate(timeout=60)[0])
        self.end(third)
        self.assertEqual(third.returncode, 0)
        self.is_whole(self.small_new)

    def test_many_pairs(self):
        for turn in range(int(os.environ.get("SIA_TEST_PAIRS", "10"))):
            said = {}
            pair = {"one": documented(), "two": documented() if turn % 2 else f"{self.new_one} --remove"}
            threads = [threading.Thread(target=lambda n=n, c=c: said.update({n: self.sh(c, ARCHIVE=str(self.new_archive))}))
                       for n, c in pair.items()]
            for t in threads:
                t.start()
                time.sleep(random.uniform(0, 0.4))
            for t in threads:
                t.join()
            with self.subTest(turn, said=said):
                for code, out in said.values():
                    self.assertEqual(code != 0, "Nothing was changed" in out, out)
                if self.app.exists():
                    self.is_whole(self.new_archive)
                else:
                    self.nothing_is_left()


class HomesAfterAnUpdate(Case):
    """A home works on: an update changes nothing in it until its owner says so, and there is a way back."""

    def sia(self, *argv: str, entry: Path | None = None, code: int = 0) -> str:
        r = subprocess.run([str(entry or self.command), "--home", str(self.home / "sia-home"), *argv], env=self.env,
                           capture_output=True, text=True, timeout=120)
        self.assertEqual(r.returncode, code, r.stdout + r.stderr)
        return r.stdout

    def runs_on(self) -> str:
        return self.sia("--version").split(" (")[0]

    def setUp(self) -> None:
        super().setUp()
        (self.home / "sia-home" / "kernel").mkdir(parents=True)
        (self.home / "sia-home" / "kernel" / "config.json").write_text(json.dumps(demo.CONFIG))

    def test_it_keeps_its_kernel_until_told_and_goes_back(self):
        self.install(self.old_archive)
        self.sia("serve", "--until-idle")
        self.install(self.new_archive)
        self.assertEqual((self.installed(), self.runs_on()), (self.new, self.old))
        self.assertIn("Switched the Kernel", self.sia("switch-kernel"))
        self.assertEqual(self.runs_on(), self.new)
        self.assertIn("nothing to switch", self.sia("switch-kernel"))
        self.assertIn("Switched the Kernel", self.sia("switch-kernel", "--back"))
        self.assertEqual(self.runs_on(), self.old)
        self.sia("serve", "--until-idle")

    def test_resume_gives_the_home_its_kernel_too(self):
        """A Run that began on a clone, and asked a question, goes on with the installed SIA."""
        clone = self.home / "clone"
        subprocess.run([*GIT, "clone", "-q", "--depth", "1", "--branch", "old", self.github.as_uri(), str(clone)], check=True,
                       capture_output=True)
        asks = implementer_ok([{"ask": "Which name?", "result": {"skill": "implement"}}])
        asks["turns"][2]["follow_self_check"] = True  # the small change that proves the new version still works
        (self.home / "sia-home" / "kernel" / "config.json").write_text(json.dumps({
            **demo.CONFIG, "sia_code_dir": str(SMALL_WORKFLOW), "agent": {"adapter": "fake", "behaviors": {
                "implementer": asks, "reviewer": REVIEWER_PASS}}}))
        self.sia("run", "Add a feature", entry=clone / "bin" / "sia", code=runs.EXIT_PAUSED)
        self.install(self.old_archive)
        self.sia("answer", "1", "f")
        self.sia("resume")
        self.assertIn("in the Kernel store", self.sia("--version"))

    def test_a_home_whose_kernel_is_too_old_for_a_command_is_told_how_to_update(self):
        self.install(self.old_archive)
        self.sia("serve", "--until-idle")
        (own,) = (self.home / "sia-home" / "kernel" / "kernels").glob("*/kernel/start.py")
        own.write_text(own.read_text().replace("def take_over(", "def before_it("))  # it knows `sia start`, and no change of program
        for words in (["--agent", "antigravity"], ["--agent=antigravity"]):
            r = subprocess.run([str(self.command), "--home", str(self.home / "sia-home"), "start", *words], env=self.env,
                               capture_output=True, text=True, timeout=120)
            self.assertRegex(r.stdout, r"is older than `sia start --agent` for a home .* \(`sia switch-kernel`\)")
        r = subprocess.run([str(self.command), "--home", str(self.home / "sia-home"), "start"], env=self.env, capture_output=True, text=True,
                           stdin=subprocess.DEVNULL, timeout=120)
        self.assertEqual(("is older than" in r.stdout, "1. This machine" in r.stdout), (False, True), r.stdout + r.stderr)
        for came_with, words in (("desktop.py", ("open", "--app")), ("console.py", ("open",))):
            (own,) = (self.home / "sia-home" / "kernel" / "kernels").glob(f"*/kernel/{came_with}")
            own.unlink()
            r = subprocess.run([str(self.command), "--home", str(self.home / "sia-home"), *words], env=self.env,
                               capture_output=True, text=True, timeout=120)
            self.assertIn(f"is older than `sia {' '.join(words)}`", r.stdout, r.stderr)
            self.assertIn("`sia switch-kernel`", r.stdout)

    def test_it_goes_on_when_sia_is_removed(self):
        self.install(self.old_archive)
        self.sia("serve", "--until-idle")
        self.sh(f"sh '{self.app}/install.sh' --remove")
        (own,) = (self.home / "sia-home" / "kernel" / "kernels").glob("*/bin/sia")
        r = subprocess.run([str(own), "--home", str(self.home / "sia-home"), "status"], env=self.env, capture_output=True,
                           text=True, timeout=120)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_a_release_is_known_by_its_tag_until_somebody_edits_it(self):
        self.install(self.release_archive)
        self.assertEqual(self.installed(), f"SIA {kernels.VERSION}")
        self.sia("serve", "--until-idle")
        self.assertEqual(self.runs_on(), f"SIA {kernels.VERSION}")
        with open(self.app / "kernel" / "cli.py", "a") as f:
            f.write("# an edit\n")
        self.assertIn("+", self.installed())
        self.assertIn("-dirty", self.sia("switch-kernel"))
        self.assertIn("+", self.runs_on())
        self.assertIn("nothing to switch", self.sia("switch-kernel"))
        with open(self.app / "kernel" / "cli.py", "a") as f:
            f.write("# a second edit\n")
        self.assertIn("Switched the Kernel", self.sia("switch-kernel"))
        (own,) = [p for p in (self.home / "sia-home" / "kernel" / "kernels").glob("*/kernel/cli.py") if "# a second edit" in p.read_text()]
        self.assertIn(own.parent.parent.name, self.sia("--version"))
        self.install(self.release_archive)
        self.assertIn("Switched the Kernel", self.sia("switch-kernel"), "an edited copy passed for the release")
        self.assertEqual(self.runs_on(), f"SIA {kernels.VERSION}")

    def test_it_does_not_change_the_kernel_of_a_home_at_work(self):
        self.install(self.old_archive)
        with open(self.home / "sia-home" / "kernel" / "supervisor.lock", "w") as f:  # as a serve holds it, here of a clone
            fcntl.flock(f, fcntl.LOCK_EX)
            self.sia("serve", "--until-idle", code=2)
        self.assertFalse((self.home / "sia-home" / "kernel" / "kernels" / "current.json").exists())

    def test_the_guide_installs_the_guard_from_the_installed_sia(self):
        self.install(self.old_archive)
        (line,) = re.findall(r"^ *(python3 .* install --home .*)$", (REPO / "docs" / "operator-guide.md").read_text(), re.M)
        code, out = self.sh(line, SIA_HOME=str(self.home / "sia-home"))
        self.assertEqual(code, 0, out)
        self.assertTrue((self.home / "sia-home" / "kernel" / "guard" / "__main__.py").is_file())

    def test_a_named_version_needs_a_clone_and_it_says_so(self):
        self.install(self.old_archive)
        home = str(self.home / "sia-home")
        for argv, says in ((("v9.9.9",), "no git to get v9.9.9 from"), (("--back",), "no previous Kernel")):
            r = subprocess.run([str(self.command), "--home", home, "switch-kernel", *argv], env=self.env, capture_output=True,
                               text=True, timeout=120)
            self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
            self.assertIn(says, r.stdout)


if __name__ == "__main__":
    unittest.main()
