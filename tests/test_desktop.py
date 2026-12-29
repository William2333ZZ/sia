"""SIA among the person's apps: they click it, and the page of their home opens. A made app is read as the system reads it, and
what it names runs as at a click, with nothing of the terminal that made it.

The stand-ins of tests/test_open.py, and three more: an installed bin/sia, whose page is the one there; what shows a dialog
or a notification, which here only notes what it was told; and SYSTEM, the system that SIA takes this computer for.

python3 -m unittest tests.test_desktop -v
"""

from __future__ import annotations

import json
import os
import plistlib
import re
import shlex
import shutil
import signal
import subprocess
import sys
import threading
from pathlib import Path

from kernel import desktop, doctor, runs
from tests import test_open
from tests.test_open import REPO

SYSTEMS = ("darwin", "linux")
SHOWS = f"""#!{sys.executable}
import json, os, sys
with open(os.environ["HOME"] + "/shown", "a") as f:
    print(json.dumps([os.path.basename(sys.argv[0]), *sys.argv[1:]]), file=f)
"""
ODD = "\"b\" $HOME`c`\\&%f%%\u00e9's"
AS_AT_START = "/usr/bin:/bin:/usr/sbin:/sbin"  # the PATH of a program that no shell started


def entry_of(text: str) -> dict[str, str]:
    """A .desktop file as a desktop reads it (Desktop Entry Specification, "Basic format of the file")."""
    first, *lines = text.splitlines()
    assert first == "[Desktop Entry]", text
    unescaped = {"s": " ", "n": "\n", "t": "\t", "r": "\r", "\\": "\\"}
    return {k: re.sub(r"\\(.)", lambda m: unescaped[m[1]], v) for k, v in (x.split("=", 1) for x in lines)}


def words_of(line: str) -> list[str]:
    """What an Exec line runs (the same, "The Exec key")."""
    out = []
    for quoted, plain in re.findall(r'"((?:[^"`$\\]|\\["`$\\])*)"(?= |$)|([^\s"\'\\><~|&;$*?#()`]+)(?= |$)', line):
        word = re.sub(r"\\(.)", r"\1", quoted) or plain
        assert not re.search(r"%[^%]", word.replace("%%", "")), f"a field code in {word}"
        out.append(word.replace("%%", "%"))
    return out


class Case(test_open.Case):
    def setUp(self) -> None:
        super().setUp()
        self.addCleanup(self.end_pages)
        self.system = sys.platform
        self.env["DISPLAY"] = ":0"
        self.entry = self.person / "SIA's own copy" / "bin" / "sia"
        self.entry.parent.mkdir(parents=True)
        self.install()
        for name in ("osascript", "zenity", "kdialog", "notify-send"):
            self.program(name, SHOWS)

    def install(self) -> None:
        """The SIA that names self.commit for its page."""
        self.entry.write_text("#!/usr/bin/env python3\n" + "\n".join(super().argv()[2].splitlines()).replace(
            "sys.exit(", f"""from pathlib import Path
from kernel import kernels, launcher
kernels.entry = lambda: Path({str(self.entry)!r})
launcher.SYSTEM = os.environ.get("SYSTEM", sys.platform)
if "PORTS" in os.environ:
    launcher.PAGE_PORTS = range(*map(int, os.environ["PORTS"].split("-")))
first, end = os.environ.pop("BEFORE_IT_ENDS_A_PAGE", ""), console._end
console._end = lambda *given: (os.system(first), end(*given)) if first else end(*given)
sys.exit("""))
        self.entry.chmod(0o755)

    def newer(self) -> None:
        """SIA is updated, and names another page now."""
        (self.github / "news").write_text(f"after {self.commit}")
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "a newer page")
        self.commit = self.git("rev-parse", "HEAD")
        self.install()

    def end_pages(self) -> None:
        for page in self.pages():
            try:
                os.kill(page["pid"], signal.SIGKILL)
            except ProcessLookupError:
                pass

    def argv(self, *argv: str) -> list[str]:
        return [sys.executable, str(self.entry), *argv]

    def sia(self, *argv: str, **more) -> tuple[int, str]:
        return super().sia(*argv, **{"SYSTEM": self.system, **more})

    def background(self, *argv: str, **more: str) -> subprocess.Popen:
        return super().background(*argv, **{"SYSTEM": self.system, **more})

    @property
    def at(self) -> Path:
        return (self.person / "Applications" / "SIA.app" if self.system == "darwin" else
                self.person / ".local" / "share" / "applications" / "sia.desktop")

    def app(self, *argv: str, code: int = runs.EXIT_OK, **more) -> str:
        got, out = self.sia(*argv, "open", "--app", answers=(), **more)
        self.assertEqual(got, code, out)
        return out

    def script(self) -> str:
        if self.system == "darwin":
            return (self.at / "Contents" / "MacOS" / "sia").read_text().removeprefix("#!/bin/sh\n")
        shell, option, script = words_of(entry_of(self.at.read_text())["Exec"])
        self.assertEqual((shell, option), ("/bin/sh", "-c"))
        return script

    def clicking(self, **env: str) -> subprocess.Popen:
        argv = ([str(self.at / "Contents" / "MacOS" / plistlib.loads((self.at / "Contents" / "Info.plist").read_bytes())["CFBundleExecutable"])]
                if self.system == "darwin" else words_of(entry_of(self.at.read_text())["Exec"]))
        return subprocess.Popen(argv, cwd="/", stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, env={
            "HOME": str(self.person), "PATH": AS_AT_START, "SYSTEM": self.system, "STARTED": str(self.started),
            "BROWSER": str(self.bin / "browser"), "A_MOMENT": "60", **env})

    def click(self, **env: str) -> None:
        out = self.clicking(**env).communicate(timeout=60)[0]
        self.assertNotIn("Traceback", out)

    def shown(self) -> list[list[str]]:
        at = self.person / "shown"
        return [json.loads(x) for x in at.read_text().splitlines()] if at.exists() else []

    def dialogs(self) -> list[str]:
        """What a dialog said to the person, and no notification."""
        return [x[-1] for x in self.shown() if x[0] in ("zenity", "kdialog") or "display dialog" in " ".join(x)]

    def said_link(self) -> str:
        """The link that the page of the last click printed."""
        (said,) = (self.kept / "homes").glob("*.log")
        return re.search(test_open.LINK, said.read_text())[0]

    def both(self):
        """Each system in turn, on a computer where nothing has happened yet."""
        for system in SYSTEMS:
            with self.subTest(system):
                self.system = system
                yield system
            self.end_pages()
            for left in (self.started, self.browsed, self.person / "shown", self.kept):
                shutil.rmtree(left) if left.is_dir() else left.unlink(missing_ok=True)


class Clicks(Case):
    def test_it_opens_the_page_of_its_home_and_the_page_goes_on(self):
        home = self.person / ODD
        doctor.make_home(home, 5, 60, None)
        for _ in self.both():
            out = self.app("--home", str(home))
            self.assertIn(str(self.at), out)
            self.assertIn(str(home), out)
            self.assertIn({"darwin": "press Command and Space, type SIA, press Enter\n", "linux": "open the list of your apps, type SIA\n"}[self.system], out)
            self.assertEqual(self.pages(), [], "making the app started a page")
            self.click()
            self.until(self.opened)
            (page,), (link,) = self.pages(), self.opened()
            self.assertEqual((page["--home"], page["--sia"], page["--until-unused"]), (str(home), str(self.entry), "1440"))
            self.assertTrue(self.answers(link))
            self.assertEqual(self.said_link(), link)
            (said,) = (self.kept / "homes").glob("*.log")
            self.assertEqual(said.stat().st_mode & 0o777, 0o600)

            self.click()
            self.until(lambda: len(self.opened()) == 2)
            self.assertEqual((self.opened(), len(self.pages()), self.shown()), ([link, link], 1, []))

    def test_two_at_once_give_one_page(self):
        self.app()
        both = [self.clicking(PAGE_STARTS_IN="1") for _ in range(2)]
        for p in both:
            p.communicate(timeout=60)
        self.until(lambda: len(self.opened()) == 2)
        self.assertEqual((len(self.pages()), len(set(self.opened()))), (1, 1))

    def test_a_page_that_a_click_opened_gives_way_to_a_newer_one(self):
        self.app()
        for state in ("up", "hanging"):
            with self.subTest(state):
                self.click()
                old = self.pages()[-1]
                if state == "hanging":
                    os.kill(old["pid"], signal.SIGSTOP)
                self.newer()
                self.click()
                self.gone(old["pid"])
                new = self.pages()[-1]
                self.assertIn(self.commit, new["program"])
                self.until(lambda: self.said_link() in self.opened())
                self.assertTrue(self.answers(self.said_link()))

    def test_a_page_that_a_terminal_shows_is_left_alone(self):
        self.app()
        self.click()
        os.kill(self.pages()[0]["pid"], signal.SIGKILL)
        self.gone(self.pages()[0]["pid"])
        link = self.link(self.background("open", "--no-browser"))
        self.newer()
        self.click()
        self.until(lambda: len(self.opened()) == 2)
        self.assertEqual((self.opened()[-1], len(self.pages())), (link, 2))
        self.assertTrue(self.answers(link))

    def test_whatever_is_in_the_way_gives_way(self):
        """A click finds something that has the lock of its page and that the person cannot use."""
        def hangs() -> int:
            self.click()
            self.until(self.opened)
            os.kill(self.pages()[-1]["pid"], signal.SIGSTOP)
            return self.pages()[-1]["pid"]

        def never_prints_its_link() -> int:
            count = len(self.pages())
            self.background("open", PAGE_STARTS_IN="1000")
            self.until(lambda: len(self.pages()) > count)
            return self.pages()[-1]["pid"]

        def was_cut_off() -> int:
            """The page of a click that was killed comes up, and nobody notes its link."""
            count = len(self.pages())
            click = self.clicking(PAGE_STARTS_IN="1")
            self.until(lambda: len(self.pages()) > count)
            page = self.pages()[-1]["pid"]
            os.kill(int(subprocess.run(["ps", "-o", "ppid=", "-p", str(page)], capture_output=True, text=True).stdout), signal.SIGKILL)
            click.communicate(timeout=60)
            self.assertIn("If a second click does not help", self.dialogs().pop())
            (self.person / "shown").unlink()
            return page

        def a_terminal_paused_while_it_got_the_page() -> int:
            shutil.rmtree(self.kept)
            self.program("git", f"""#!/bin/sh
case "$*" in *fetch*) touch "$HOME/fetching"; sleep 2;; esac
exec "{shutil.which("git")}" "$@"
""")
            command = self.background("open")
            self.until((self.person / "fetching").exists)
            os.killpg(command.pid, signal.SIGSTOP)
            threading.Thread(target=command.wait).start()  # so that nothing of it is left once it has ended
            return command.pid
        self.app()
        for way in (hangs, never_prints_its_link, was_cut_off, a_terminal_paused_while_it_got_the_page):
            with self.subTest(way.__name__):
                process, count = way(), len(self.opened())
                self.click(ANSWER_SECONDS=".5", START_SECONDS="3", GET_SECONDS="1")
                self.assertEqual(self.dialogs(), [])
                self.until(lambda: len(self.opened()) > count)
                self.assertEqual(self.opened()[-1], self.said_link())
                self.assertTrue(self.answers(self.said_link()))
                self.gone(process)
                pages = len(self.pages())
                self.click()
                self.assertEqual(len(self.pages()), pages, "the next click did not find it")
                self.end_pages()

    def test_a_terminal_that_was_paused_while_its_page_started_changes_nothing_when_it_goes_on(self):
        self.app()
        command = self.background("open", PAGE_STARTS_IN="1")
        self.until(self.pages)
        os.kill(command.pid, signal.SIGSTOP)
        self.click(START_SECONDS="2")
        os.kill(command.pid, signal.SIGCONT)
        self.assertEqual(command.wait(60), runs.EXIT_FAILED)
        self.click()
        self.assertEqual((len(self.pages()), self.shown()), (2, []))
        self.until(lambda: len(self.opened()) == 2)
        self.assertEqual(self.opened(), [self.said_link()] * 2)

    def test_a_click_that_another_one_ends_says_nothing(self):
        self.app()
        shutil.rmtree(self.kept)
        self.program("git", f"""#!/bin/sh
case "$*" in *fetch*) mkdir "$HOME/fetching" 2>/dev/null && sleep 5;; esac
exec "{shutil.which("git")}" "$@"
""")
        first = self.clicking()
        self.until((self.person / "fetching").exists)
        self.click(GET_SECONDS=".5")
        self.assertEqual((first.wait(60), self.dialogs(), len(self.pages())), (0, [], 1))
        first.communicate()

    def test_a_click_that_waits_says_so_once(self):
        for system in self.both():
            self.app()
            self.click(PAGE_STARTS_IN="2", A_MOMENT=".3")
            self.until(lambda: self.opened() and self.shown())
            (shown,) = self.shown()
            self.assertEqual((shown[0], shown[-1]), ({"darwin": "osascript", "linux": "notify-send"}[system], "SIA's page is starting."))
            if system == "darwin":
                self.assertIn("display notification said", " ".join(shown))
            os.kill(self.pages()[0]["pid"], signal.SIGSTOP)
            self.click(ANSWER_SECONDS="1", A_MOMENT=".3")
            self.until(lambda: len(self.opened()) == 2 and len(self.shown()) > 1)
            self.assertEqual([x[-1] for x in self.shown()], ["SIA's page is starting."] * 2)
        shutil.rmtree(self.kept, ignore_errors=True)
        self.click(PAGE_STARTS_IN="3", A_MOMENT="2")
        self.until(self.shown)
        self.assertEqual([x[-1][:18] for x in self.shown()], ["Getting SIA's page"], "it was told already what this waits for")

    def test_only_a_link_with_a_key_is_the_pages(self):
        starts = "time.sleep(float"
        (self.github / "server" / "main.py").write_text(test_open.PAGE.replace(
            starts, f"print('It goes out through http://127.0.0.1:7890/ here.', flush=True)\n{starts}"))
        self.newer()
        self.app()
        self.click(PAGE_STARTS_IN=".5")
        self.until(self.opened)
        self.assertRegex(self.opened()[0], test_open.LINK)

    def test_what_a_click_says_is_for_a_person_without_a_terminal(self):
        """Each thing that can go wrong at a click, and the dialog about it."""
        page, real, paused = self.github / "server" / "main.py", shutil.which("git"), []

        def page_that(does: str) -> None:
            page.write_text(test_open.PAGE.replace("time.sleep(float", f"{does}\ntime.sleep(float"))
            self.newer()

        def git_that(does: str) -> None:
            shutil.rmtree(self.kept)
            self.program("git", f'#!/bin/sh\ncase "$*" in *fetch*) {does};; esac\nexec "{real}" "$@"\n')

        def another_home_holds_the_download() -> None:
            shutil.rmtree(self.kept)
            other = self.person / "other"
            doctor.make_home(other, 5, 60, None)
            self.program("git", f'#!/bin/sh\ncase "$*" in *fetch*) touch "$HOME/fetching"; sleep 5;; esac\nexec "{real}" "$@"\n')
            paused.append(self.background("--home", str(other), "open"))
            self.until((self.person / "fetching").exists)
            os.killpg(paused[0].pid, signal.SIGSTOP)

        def the_other_home_is_done() -> None:
            os.killpg(paused.pop().pid, signal.SIGKILL)
            (self.person / "fetching").unlink()
            page_is_well()

        def git_that_changes_a_file() -> None:
            shutil.rmtree(self.kept)
            self.program("git", f"""#!/bin/sh
"{real}" "$@"; code=$?
for word in "$@"; do case "$word" in --work-tree=*) echo changed >> "${{word#--work-tree=}}/server/main.py";; esac; done
exit $code
""")

        def an_older_kernel() -> None:
            old = self.home / "kernel" / "kernels" / "old"
            for name in ("bin/sia", "kernel/supervisor.py", "kernel/console.py", "kernel/doctor.py"):
                (old / name).parent.mkdir(parents=True, exist_ok=True)
                (old / name).write_text("def elsewhere(): pass\n")
            (old.parent / "current.json").write_text(json.dumps({"current": "old", "pending": None}))

        def back_to_this_kernel() -> None:
            (self.home / "kernel" / "kernels" / "current.json").unlink()

        def page_is_well() -> None:
            page.write_text(test_open.PAGE)
            self.newer()
            (self.bin / "git").unlink(missing_ok=True)
        again = "make this app again with `.* open --app`"
        cases = (
            ("no home", lambda: self.home.rename(self.person / "moved"), lambda: (self.person / "moved").rename(self.home),
             f"put the folder {re.escape(str(self.home))} back"),
            ("an older Kernel", an_older_kernel, back_to_this_kernel, "older than SIA among your apps.*switch-kernel"),
            ("the page says why it cannot start", lambda: page_that("sys.exit('Not started: the settings are no JSON.')"), page_is_well,
             "no JSON"),
            ("the page ends without a word", lambda: page_that("os._exit(7)"), page_is_well, "exit code 7"),
            ("the page never comes up", lambda: page_that("time.sleep(1000)"), page_is_well, "not up within 1.0 seconds"),
            ("no network", lambda: git_that("echo no network >&2; exit 1"), page_is_well,
             r"could not be downloaded \(no network\): connect this computer to the internet, then click SIA again\. "
             rf"If it needs a proxy, type `export HTTPS_PROXY=http://HOST:PORT` in a terminal, and there {again}"),
            ("no room", lambda: git_that("echo No space left on device >&2; exit 1"), page_is_well, "no room left on this disk"),
            ("no git", lambda: self.program("git", "#!/bin/sh\nexit 1\n") or shutil.rmtree(self.kept), page_is_well, "Install git"),
            ("what came is another page", git_that_changes_a_file, page_is_well, "not the page this SIA was made for"),
            ("another home's start is paused", another_home_holds_the_download, the_other_home_is_done, "restart this computer"),
            ("no place for the page", lambda: shutil.rmtree(self.kept) or self.kept.write_text("a file"), self.kept.unlink,
             "make it a folder that you can write in"),
        )
        self.app()
        for what, breaks, repairs, about in cases:
            with self.subTest(what):
                self.end_pages()
                for left in (self.person / "shown", self.browsed):
                    left.unlink(missing_ok=True)
                breaks()
                self.click(START_SECONDS="1", GET_SECONDS="1")
                (said,) = self.dialogs()
                self.assertRegex(said, f"(?s){about}")
                self.assertRegex(said, "[Cc]lick SIA again")
                self.assertNotRegex(said, r"(?i)\bkill\b|\bfg\b|ctrl|run this again|SIA did not start|traceback")
                self.assertEqual("terminal" in said, again in about, said)
                self.assertEqual(self.opened(), [])
                repairs()
        self.click()
        self.until(self.opened)

    def test_a_home_that_the_app_may_not_read_is_not_called_gone(self):
        """As where macOS keeps an app out of Documents. It may see there which files there are, and open none."""
        if os.geteuid() == 0:
            self.skipTest("root may read anything")
        self.app()
        for at in (self.home, self.home / "kernel" / "config.json"):
            with self.subTest(at.name):
                (self.person / "shown").unlink(missing_ok=True)
                mode = at.stat().st_mode
                at.chmod(0)
                self.click()
                at.chmod(mode)
                (said,) = self.dialogs()
                self.assertIn(f"does not let SIA's app read your SIA home, the folder {self.home}: allow it, then", said)
                self.assertIn("System Settings, Privacy & Security, Files & Folders", said)
                self.assertNotRegex(said, "gone|put the folder")
                self.assertEqual(self.pages(), [])
        self.click()
        self.until(self.opened)

    def test_a_browser_that_does_not_open_is_said_and_the_page_stays_for_the_next_click(self):
        """After a click no terminal has the link. On macOS an osascript without words asks the default browser to open it."""
        self.program("osascript", f"{SHOWS}sys.exit(len(sys.argv) == 1)\n")
        self.program("fails", "#!/bin/sh\nexit 1\n")
        for system in self.both():
            self.app()
            self.click(BROWSER="" if system == "darwin" else str(self.bin / "fails"))
            (said,) = self.dialogs()
            self.assertRegex(said, "page is up.*open your browser, then click SIA again")
            self.assertNotRegex(said, "http|key")
            link = self.said_link()
            self.assertTrue(self.answers(link))
            self.click()
            self.until(self.opened)
            self.assertEqual((self.opened(), len(self.pages()), len(self.dialogs())), ([link], 1, 1))

    def test_a_browser_that_stays_until_it_is_closed_is_an_open_one(self):
        self.app()
        self.click()
        self.program("browser", '#!/bin/sh\necho $$ > "$HOME/stays"; exec sleep 100\n')
        stays = self.person / "stays"
        self.click(BROWSER_SECONDS="3", A_MOMENT="2")
        self.until(lambda: stays.exists() and stays.read_text())
        os.kill(int(stays.read_text()), signal.SIGKILL)
        self.assertEqual(self.shown(), [], "it said that something is wrong, or that the page is still starting")

    def test_when_sia_itself_does_not_start_it_says_how_to_make_the_app_again(self):
        entry = self.entry.read_text()
        ways = {"SIA is gone": lambda: self.entry.unlink(),
                "its Python is gone": lambda: self.entry.write_text(entry.replace("python3", "python3-that-was", 1)),
                "its Python is too old": lambda: self.entry.write_text("#!/bin/sh\necho 'sia: SIA needs Python 3.10 or newer' >&2; exit 2\n"),
                "it fell over": lambda: self.entry.write_text("#!/usr/bin/env python3\nimport nothing_by_that_name\n")}
        for system in self.both():
            self.app()
            for what, breaks in ways.items():
                with self.subTest(what):
                    (self.person / "shown").unlink(missing_ok=True)
                    breaks()
                    self.clicking().communicate(timeout=60)
                    (said,) = self.dialogs()
                    self.assertRegex(said, r"^(--text=)?SIA did not start\..*make this app again with `.* open --app`")
                    self.assertNotRegex(said, r"(?i)\bkill\b|\bfg\b|terminal|ctrl|run this again")
                    self.entry.write_text(entry)
                    self.entry.chmod(0o755)

    def test_a_page_that_does_not_come_up_says_so_and_does_not_stay(self):
        starts = 'print(f"SIA console'
        (self.github / "server" / "main.py").write_text(test_open.PAGE.replace(starts, f"sys.exit('No room on the disk.')\n{starts}"))
        self.newer()
        self.app()
        self.click()
        self.gone(self.pages()[0]["pid"])
        self.assertIn("No room on the disk.", self.shown()[0][-1])
        self.assertEqual(self.opened(), [])

    def test_on_linux_the_first_program_that_can_show_it_does(self):
        self.program("fails", "#!/bin/sh\necho why; exit 1\n")
        app = desktop.App("linux", self.at, self.home, ("fails",), (("PATH", str(self.bin)),), "sia open")
        for name in ("zenity", "kdialog", "notify-send"):
            subprocess.run(["/bin/sh", "-c", desktop.script(app)], env={"HOME": str(self.person)}, check=True, stdout=subprocess.DEVNULL)
            self.assertEqual(self.shown()[-1][0], name)
            self.assertRegex(self.shown()[-1][-1], r"^(--text=)?SIA did not start(?s:.*)\n\nwhy$")
            (self.bin / name).unlink()

    def test_getting_the_page_is_told_while_it_goes_on(self):
        for system in self.both():
            self.app()
            self.assertEqual(self.shown(), [], "a person at a terminal reads it there")
            shutil.rmtree(self.kept)
            self.click()
            self.until(self.opened)
            self.until(self.shown)
            (shown,) = self.shown()
            self.assertEqual(shown[0], {"darwin": "osascript", "linux": "notify-send"}[system])
            self.assertIn("Getting SIA's page from GitHub", shown[-1])
            if system == "darwin":
                self.assertIn("display notification said", " ".join(shown))
        (self.bin / "notify-send").unlink()
        shutil.rmtree(self.kept, ignore_errors=True)
        self.click()
        self.until(self.opened)


class Renews(Case):
    """SIA was updated while a page of its is open, and that page asks for the newer one (`sia open --renew`)."""

    def renew(self, **env: str) -> tuple[int, str]:
        return self.sia("open", "--renew", answers=(), **{"PORTS": "1024-65536", **env})  # these pages are on random ones

    def test_the_newer_page_comes_first_and_then_takes_the_place_with_the_same_link(self):
        self.app()
        for _ in range(2):  # a page that came so gives way like any other
            self.click()
            old, link = self.pages()[-1], self.said_link()
            opened, count = self.opened(), len(self.pages())
            self.newer()
            self.assertEqual(self.renew()[0], runs.EXIT_PAUSED, "it is only on this computer yet: getting it can take minutes")
            self.assertEqual((len(self.pages()), self.answers(link)), (count, True))
            self.assertEqual(self.renew(), (runs.EXIT_OK, ""))
            self.gone(old["pid"])
            new = self.pages()[-1]
            self.assertIn(self.commit, new["program"])
            self.assertEqual({x: new[x] for x in ("--home", "--sia", "--until-unused")}, {x: old[x] for x in ("--home", "--sia", "--until-unused")})
            self.assertEqual((self.said_link(), self.answers(link)), (link, True))
            self.assertNotIn(link.partition("#key=")[2], subprocess.run(["ps", "-Awwo", "command="], capture_output=True, text=True).stdout)
            self.assertEqual((self.opened(), self.shown()), (opened, []), "nobody clicked")
            self.assertEqual((self.renew()[0], len(self.pages())), (runs.EXIT_OK, count + 1), "it is this SIA's own now")
            self.click()
            self.until(lambda: len(self.opened()) > len(opened))
            self.assertEqual((self.opened()[-1], len(self.pages())), (link, count + 1), "a click finds it")

    def test_a_click_in_the_same_moment_brings_the_one_page(self):
        self.app()
        self.click()
        self.newer()
        self.assertEqual(self.renew()[0], runs.EXIT_PAUSED)
        self.assertEqual(self.renew(BEFORE_IT_ENDS_A_PAGE=shlex.join(self.argv("--home", str(self.home), "open", "--clicked")))[0], runs.EXIT_OK)
        self.until(lambda: len(self.opened()) == 2)
        self.assertEqual((len(self.pages()), self.opened()[-1]), (2, self.said_link()))
        self.assertTrue(self.answers(self.said_link()))
        self.click()
        self.until(lambda: len(self.opened()) == 3)
        self.assertEqual((len(self.pages()), self.opened()[-1]), (2, self.said_link()))

    def test_a_page_stays_while_the_newer_one_cannot_be_had(self):
        self.app()
        self.click()
        link = self.said_link()
        self.newer()
        self.program("git", f'#!/bin/sh\ncase "$*" in *fetch*) echo no network >&2; exit 1;; esac\nexec "{shutil.which("git")}" "$@"\n')
        for _ in range(2):
            code, out = self.renew()
            self.assertEqual((code, len(self.pages()), self.answers(link)), (runs.EXIT_REFUSED, 1, True), out)
            self.assertIn("no network", out)

    def test_nothing_else_gives_way(self):
        self.app()
        self.assertEqual((self.renew(), self.pages()), ((runs.EXIT_OK, ""), []), "no page is open")
        link = self.link(self.background("open", "--no-browser"))
        self.newer()
        for _ in range(2):
            self.assertEqual((self.renew(), len(self.pages()), self.answers(link)), ((runs.EXIT_OK, ""), 1, True), "a terminal shows this one")
        self.end_pages()
        self.gone(self.pages()[0]["pid"])
        self.click()
        link = self.said_link()
        self.newer()
        for _ in range(2):
            self.assertEqual((self.renew(PORTS="1-2"), len(self.pages()), self.answers(link)), ((runs.EXIT_OK, ""), 2, True), "an agent could listen there")


class TheApp(Case):
    def project(self) -> Path:
        """A folder of theirs in which they type the command."""
        self.stands = self.person / "project"
        self.stands.mkdir(exist_ok=True)
        return self.stands

    def test_it_holds_what_a_click_needs_and_nothing_else(self):
        for system in self.both():
            path = f"{self.bin}:/opt/a b's:{os.environ['PATH']}"
            out = self.app(PATH=f"node_modules/.bin::{path}:.", https_proxy="http://127.0.0.1:1", NO_PROXY="localhost,*.a%b",
                           HTTP_PROXY="http://me:hunter2@proxy:1", ANTHROPIC_API_KEY="sk-secret")
            self.assertIn("HTTP_PROXY has a password", out)
            self.assertNotIn("hunter2", out)
            before, runs_ = self.script().split("; said=$(", 1)
            env = subprocess.run(["/bin/sh", "-c", f"{before}; env"], env={}, capture_output=True, text=True, check=True).stdout.splitlines()
            self.assertEqual({k: v for k, v in (x.split("=", 1) for x in env) if k not in ("PWD", "SHLVL", "_")},
                             {"PATH": path, "https_proxy": "http://127.0.0.1:1", "NO_PROXY": "localhost,*.a%b"})
            self.assertEqual(shlex.split(runs_.split(" 2>&1)")[0]), [str(self.entry), "--home", str(self.home), "open", "--clicked"])
            picture = (REPO / "docs" / "assets" / "app.png").read_bytes()
            if system == "darwin":
                self.assertEqual({str(p.relative_to(self.at)) for p in self.at.rglob("*") if p.is_file()},
                                 {"Contents/Info.plist", "Contents/MacOS/sia", "Contents/Resources/sia.icns"})
                told = plistlib.loads((self.at / "Contents" / "Info.plist").read_bytes())
                self.assertIs(told["LSUIElement"], True)
                icon = (self.at / "Contents" / "Resources" / f"{told['CFBundleIconFile']}.icns").read_bytes()
                self.assertEqual((icon[:4], int.from_bytes(icon[4:8], "big"), icon[8:12], int.from_bytes(icon[12:16], "big"), icon[16:]),
                                 (b"icns", len(icon), b"ic10", len(icon) - 8, picture))
            else:
                told = entry_of(self.at.read_text())
                self.assertEqual((told["Type"], told["Name"]), ("Application", "SIA"))
                self.assertEqual(Path(told["Icon"]).read_bytes(), picture)
                self.assertTrue(os.path.isabs(told["Icon"]))
            self.assertNotIn("sk-secret", str(told) + self.script())

    def test_it_is_made_anew_for_another_home_and_says_which_it_opened_before(self):
        other = self.person / "other"
        doctor.make_home(other, 5, 60, None)
        for _ in self.both():
            self.assertNotIn("Before", self.app())
            self.assertNotIn("Before", self.app())
            self.assertIn(f"Before, it opened {self.home}\n", self.app("--home", str(other)))
            self.click()
            self.assertEqual([x["--home"] for x in self.pages()], [str(other)])

    def test_a_program_that_runs_only_in_the_folder_where_they_stand_makes_no_app(self):
        """As with asdf and pyenv: a file of the folder says which version runs, and a click starts in another one."""
        project, names = self.project(), ("python3", "python{}.{}".format(*sys.version_info))
        (project / ".versions").touch()
        for name in names:
            self.program(name, f'#!/bin/sh\n[ -f .versions ] && exec "{sys.executable}" "$@"\necho "shim: no version is set for {name}" >&2\nexit 126\n')
        out = self.app(code=runs.EXIT_REFUSED)
        self.assertRegex(out, r"starts in the folder /.*python3 says: shim: no version is set for python3\. Put a Python 3\.10 or newer"
                              r".*set the version for every folder")
        self.assertIn("run this again", out)
        self.assertFalse(self.at.exists() or (self.kept / self.commit).exists(), "it wrote something")
        for name in names:
            self.program(name, f'#!/bin/sh\ncd / && exec "{sys.executable}" "$@"\n')
        self.app()
        self.click()
        self.assertEqual((len(self.pages()), self.shown()), (1, []))

    def test_a_folder_of_the_project_where_they_stand_stays_out_of_its_path(self):
        project = self.project()
        elsewhere, own = self.person / "elsewhere", self.person / "bin"
        for folder in (project / "bin", project / "venv" / "bin", elsewhere / "bin"):
            folder.mkdir(parents=True)
        (project / "profile").symlink_to(elsewhere / "bin")
        (elsewhere / "link").symlink_to(project / "bin")
        path = [project, project / "bin", project / "venv" / "bin", project / "profile", elsewhere / "link", elsewhere / "bin", own]

        def kept() -> list[Path]:
            self.app(PATH=":".join(map(str, [*path, os.environ["PATH"]])))
            text = re.match(r"export PATH=('[^']*'|\S+)", self.script())[1]
            return [Path(d) for d in shlex.split(text)[0].split(":")][:len(path)]
        self.assertEqual(kept()[:2], path[5:])
        for self.stands in (self.person, self.person.parent):
            self.assertEqual(kept(), path)

    def test_nothing_of_it_is_left_on_linux_when_it_is_deleted_but_in_sias_own_folder(self):
        self.system = "linux"
        self.app()
        self.at.unlink()
        self.assertEqual([p for p in (self.person / ".local").rglob("*") if not p.is_dir()], [])
        icon = self.kept / "app.png"
        icon.write_bytes(b"the picture of an earlier SIA")
        self.app()
        self.assertEqual((entry_of(self.at.read_text())["Icon"], icon.read_bytes()), (str(icon), (REPO / "docs" / "assets" / "app.png").read_bytes()))

    def test_an_app_that_cannot_be_written_says_why(self):
        self.app()
        shutil.rmtree(self.at) if self.at.is_dir() else self.at.unlink()
        p = subprocess.run(["/bin/sh", "-c", 'ulimit -f 4; exec "$@"', "sh", *self.argv("open", "--app")], cwd=self.person, text=True,
                           env={**self.env, "SYSTEM": self.system}, stdin=subprocess.DEVNULL, capture_output=True)
        self.assertEqual(p.returncode, runs.EXIT_REFUSED, p.stderr)
        self.assertIn(f"SIA cannot write its app (File too large: {self.at})", p.stdout)

    def test_what_someone_else_put_there_stays(self):
        def folder() -> None:
            (self.at / "Contents").mkdir(parents=True)
            (self.at / "Contents" / "Info.plist").write_bytes(plistlib.dumps({"CFBundleName": "SIA"}))

        def file() -> None:
            self.at.parent.mkdir(parents=True, exist_ok=True)
            self.at.write_text("[Desktop Entry]\nName=SIA\nExec=another-sia\n")
        for _ in self.both():
            for make in (folder, file):
                make()
                before = {p: p.is_file() and p.read_bytes() for p in (self.at, *self.at.rglob("*"))}
                self.assertRegex(self.app(code=runs.EXIT_REFUSED), rf"{re.escape(str(self.at))} is there already, and SIA did not make it: move it away")
                self.assertEqual({p: p.is_file() and p.read_bytes() for p in (self.at, *self.at.rglob("*"))}, before)
                self.assertFalse(self.kept.exists(), "it got the page for nothing")
                shutil.rmtree(self.at) if self.at.is_dir() else self.at.unlink()

    def test_where_there_are_no_apps_it_says_so(self):
        for system, env in (("linux", {"DISPLAY": ""}), ("freebsd14", {})):
            self.system = system
            self.assertIn("There are no apps here to put SIA among", self.app(code=runs.EXIT_REFUSED, **env))
        self.system = "linux"
        self.app(DISPLAY="", WAYLAND_DISPLAY="wayland-0", XDG_DATA_HOME=str(self.person / "data"))
        self.assertTrue((self.person / "data" / "applications" / "sia.desktop").exists())
        self.assertFalse(self.at.exists())

    def test_what_sia_open_would_refuse_makes_no_app(self):
        self.assertIn(f"There is no SIA home at {self.person}", self.app("--home", str(self.person), code=runs.EXIT_REFUSED))
        self.assertFalse(self.at.exists())
        code, out = self.sia("open", "--app", "--port", "8000", answers=())
        self.assertEqual(code, 2)
        self.assertIn("--app takes only a home", out)

    def test_python_is_named_without_its_path_and_only_one_that_runs_sia(self):
        """As where python3 is the old one that came with macOS, and a newer one has its number in its name."""
        self.program("python3", "#!/bin/sh\necho 'sia: SIA needs Python 3.10 or newer' >&2; exit 2\n")
        newer = "python{}.{}".format(*sys.version_info)
        self.program(newer, f'#!/bin/sh\nexec "{sys.executable}" "$@"\n')
        self.app()
        self.assertIn(f"said=$({newer} ", self.script())
        self.assertNotIn(sys.executable, self.script())
        self.click()
        self.assertEqual(len(self.pages()), 1, self.shown())
        self.program(newer, "#!/bin/sh\nexit 1\n")
        self.assertIn("SIA needs Python 3.10 or newer", self.app(code=runs.EXIT_REFUSED))


class AtATerminal(Case):
    def test_it_says_once_how_to_have_it_as_an_app(self):
        hint = "To open this page with a click from now on: "
        first = self.background("open")
        link = self.link(first)
        self.assertNotIn(hint, first.said(), "nobody reads this one")
        code, out = self.sia("open", answers=())
        self.assertIn(hint, out)
        first.send_signal(signal.SIGINT)
        first.wait(60)
        code, out = self.sia("open")
        self.assertRegex(out, rf"{hint}.* open --app\nSIA console: http")
        over_ssh = self.sia("open", SSH_CONNECTION="10.0.0.2 50000 10.0.0.1 22")[1]
        self.app()
        self.assertNotIn(hint, self.sia("open")[1])
        self.assertNotIn(link, out)
        self.assertNotIn(hint, over_ssh, "the click would open it where they do not sit")
        demo = self.person / "tmp" / "sia-demo-1" / "sia-home"
        doctor.make_home(demo, 5, 60, None)
        self.assertNotIn(hint, self.sia("--home", str(demo), "open")[1], "this one is thrown away")

    def test_it_says_how_a_page_ends_that_a_click_opened(self):
        self.app()
        self.click()
        code, out = self.sia("open", answers=())
        self.assertEqual((code, len(self.pages())), (runs.EXIT_OK, 1), out)
        self.assertNotIn("Ctrl+C", out)
        self.assertIn("ends after a day in which no tab asked it for anything", out)
        self.assertEqual(int(re.search(r"kill (\d+)", out)[1]), self.pages()[0]["pid"])
