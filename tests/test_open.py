"""`sia open`: a person types it and sees their home in the browser. What runs is the one pinned commit of the page, whole,
or their own copy when they name it; whatever is missing is said in one sentence with the fix.

Each command runs as a person's does, bin/sia in a process of its own with a HOME of its own. Stand-ins: a git repository in
a folder for the one on GitHub, with a server/main.py that answers and no more; and a browser that writes down the address.
The page itself is tested in its own repository.

python3 -m unittest tests.test_open -v
"""

from __future__ import annotations

import http.server
import json
import os
import re
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from urllib.parse import urlsplit

from kernel import doctor, launcher, runs
from tests import at_terminal

REPO = Path(__file__).resolve().parent.parent
PAGE = '''import http.server, json, os, secrets, signal, subprocess, sys, time
from words import ENDS
said = dict(zip(sys.argv[1::2], sys.argv[2::2]))
class Answer(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.end_headers()
    def log_message(self, *_):
        pass
try:
    s = http.server.HTTPServer(("127.0.0.1", int(said.get("--port", 0))), Answer)
except OSError:
    sys.exit(f"Not started: Port {said['--port']} is already in use. Leave out --port, and the page gets a free one.")
for name in (signal.SIGINT, signal.SIGTERM):
    signal.signal(name, lambda *_: os._exit(0))
signal.alarm(900)
with open(os.environ["STARTED"], "a") as f:
    python = subprocess.run(["python3", "-c", "import sys; print(sys.version)"], capture_output=True, text=True).stdout.strip()
    print(json.dumps({**said, "pid": os.getpid(), "program": sys.argv[0], "proxy": os.environ.get("HTTPS_PROXY"), "python": python}), file=f)
time.sleep(float(os.environ.get("PAGE_STARTS_IN", 0)))
key = sys.stdin.readline().strip() if "--keep-key" in sys.argv else secrets.token_urlsafe(32)
print(f"SIA console: http://127.0.0.1:{s.server_port}/#key={key}\\n{ENDS}", flush=True)
s.serve_forever()
'''
# A browser notes its command line, and the link that it opens or that the file it opens leads to
BROWSER = f"""#!{sys.executable}
import os, re, sys, urllib.parse
at = sys.argv[1]
if at.startswith("file://"):
    at = re.search(r'replace[(]"(.*)"[)]', open(urllib.parse.unquote(at[7:])).read())[1]
with open(os.environ["HOME"] + "/browsed", "a") as f:
    print(at, *sys.argv[1:], sep="\\t", file=f)
"""
LINK = r"http://127\.0\.0\.1:\d+/#key=[\w-]{43}"
SSH = "198.51.100.7 50123 10.0.0.4 22"  # SSH_CONNECTION as on a server in a cloud: the last address is known only inside it


class Case(unittest.TestCase):
    def setUp(self) -> None:
        tmp = Path(os.path.realpath(tempfile.mkdtemp(dir="/tmp")))  # a home's path may only be so long (model_login.no_room)
        # More than once if it takes that: nothing waits for a browser, so one may still be writing here
        self.addCleanup(lambda: self.until(lambda: shutil.rmtree(tmp, ignore_errors=True) or not tmp.exists()))
        self.person = tmp / "some on\u00e9"
        self.home, self.bin, self.kept = self.person / "sia-home", self.person / "bin", self.person / ".sia-open"
        self.started, self.browsed = self.person / "started", self.person / "browsed"
        self.stands = self.person  # where the person types their commands
        self.bin.mkdir(parents=True)
        self.program("browser", BROWSER)
        (self.person / "tmp").mkdir()
        self.env = {"HOME": str(self.person), "PATH": f"{self.bin}:{os.environ['PATH']}", "TMPDIR": str(self.person / "tmp"),
                    "BROWSER": str(self.bin / "browser"), "STARTED": str(self.started), "LANG": "en_US.UTF-8",
                    "DISPLAY": ":0"}  # they sit at a desktop
        self.github = self.person / "github"
        (self.github / "server").mkdir(parents=True)
        (self.github / "server" / "main.py").write_text(PAGE)
        (self.github / "server" / "words.py").write_text('ENDS = "Ctrl+C stops the console."\n')
        (self.github / "server-notes.md").write_text("sorts between server and server/\n")
        (self.github / "run.sh").write_text("#!/bin/sh\n")
        (self.github / "run.sh").chmod(0o755)
        for args in (("init", "-q", "-b", "main"), ("add", "-A"), ("commit", "-q", "-m", "the page")):
            self.git(*args)
        self.commit, self.page_at = self.git("rev-parse", "HEAD"), self.github.as_uri()
        doctor.make_home(self.home, 5, 60, None)

    def program(self, name: str, text: str) -> None:
        (self.bin / name).write_text(text)
        (self.bin / name).chmod(0o755)

    def git(self, *args: str) -> str:
        return subprocess.run(["git", "-C", str(self.github), "-c", "user.name=t", "-c", "user.email=t@t", "-c",
                               "commit.gpgsign=false", *args], check=True, capture_output=True, text=True).stdout.strip()

    def argv(self, *argv: str) -> list[str]:
        """bin/sia with those words, its page pinned to the stand-in's."""
        return [sys.executable, "-c", f"""import os, signal, sys; sys.path.insert(0, {str(REPO)!r})
signal.signal(signal.SIGINT, signal.default_int_handler)  # as in a terminal, also where the tests run in the background
from kernel import cli, console, launcher
launcher.SYSTEM, console.platform.release = os.environ.get("SYSTEM", launcher.SYSTEM), lambda: os.environ.get("RELEASE", "")
console.URL, console.COMMIT = {self.page_at!r}, {self.commit!r}
console.DOWNLOAD_SECONDS = float(os.environ.get("GIT_MAY_TAKE", 60))
# When BROWSER fails, webbrowser goes on to the real one of whoever runs these tests
console.BROWSES = "import os, webbrowser; webbrowser.open = webbrowser.get(os.environ['BROWSER']).open; " + console.BROWSES
for name in ("ANSWER_SECONDS", "START_SECONDS", "GET_SECONDS", "END_SECONDS", "BROWSER_SECONDS", "A_MOMENT"):
    setattr(console, name, float(os.environ.get(name, getattr(console, name))))
sys.exit(cli.main(sys.argv[1:]))""", *argv]

    def sia(self, *argv: str, answers=(("Ctrl+C stops the console", "\x03"),), **env: str) -> tuple[int, str]:
        """The command at a terminal, with Ctrl-C once the page is up."""
        code, out = at_terminal.run(self.argv(*argv), list(answers), {**self.env, **env}, self.stands)
        self.assertNotIn("Traceback", out)
        return code, out

    def background(self, *argv: str, **env: str) -> subprocess.Popen:
        """The command in another terminal."""
        said = Path(tempfile.mkstemp(dir=self.person / "tmp")[1])
        with open(said, "w") as f:
            p = subprocess.Popen(self.argv(*argv), env={**self.env, **env}, stdout=f, stderr=f, start_new_session=True)
        p.said = said.read_text

        def stop() -> None:
            if p.poll() is None:
                p.send_signal(signal.SIGCONT)
                p.send_signal(signal.SIGINT)
            p.wait(60)
        self.addCleanup(stop)
        return p

    def link(self, p: subprocess.Popen) -> str:
        """The link that a command in another terminal prints."""
        self.until(lambda: re.search(LINK, p.said()))
        return re.search(LINK, p.said())[0]

    def gone(self, pid: int) -> None:
        def look() -> bool:
            try:
                os.kill(pid, 0)
            except ProcessLookupError:
                return True
            return False
        self.until(look)

    def until(self, there) -> None:
        end = time.monotonic() + 60
        while not there():
            self.assertLess(time.monotonic(), end, "it never happened")
            time.sleep(0.02)

    def answers(self, link: str) -> bool:
        try:
            socket.create_connection(("127.0.0.1", urlsplit(link).port), timeout=2).close()
        except OSError:
            return False
        return True

    def pages(self) -> list[dict]:
        """What each page was started with, the oldest first."""
        return [json.loads(x) for x in self.started.read_text().splitlines()] if self.started.exists() else []

    def opened(self) -> list[str]:
        """The links the browser showed."""
        return [x.split("\t")[0] for x in self.browsed.read_text().splitlines()] if self.browsed.exists() else []


class Opens(Case):
    def test_it_gets_the_page_once_shows_the_home_and_ctrl_c_ends_only_the_page(self):
        code, out = self.sia("open")
        self.assertEqual(code, runs.EXIT_OK, out)
        link = re.search(LINK, out)[0]
        self.until(self.browsed.exists)
        self.assertEqual(self.opened(), [link])
        self.assertIn("The page is closed. SIA works without it too.", out)
        (page,) = self.pages()
        self.assertEqual((page["--home"], page["--sia"]), (str(self.home), str(REPO / "bin" / "sia")))
        first, last = map(int, page["--ports"].split("-"))
        self.assertEqual(range(first, last + 1), launcher.PAGE_PORTS, "an agent can listen on an address of the page")
        self.assertNotIn("--port", page)
        self.assertNotIn("--state", page, "the home's chat is where the page always keeps it")
        self.assertFalse(self.answers(link), "the page outlived its command")

        shutil.rmtree(self.github)
        code, out = self.sia("open", "--no-browser")
        self.assertEqual((code, len(self.pages())), (runs.EXIT_OK, 2), out)
        self.assertRegex(out, LINK)
        self.assertEqual(self.opened(), [link], "--no-browser opened it")

    def test_no_command_line_has_the_link_where_an_agent_can_read_them(self):
        """On macOS. The default browser is reached through osascript, any other through a file that only this person can read."""
        if sys.platform != "darwin":
            self.skipTest("an agent sees no other program here")
        self.program("osascript", '#!/bin/sh\necho "$*" > "$HOME/words"; cat > "$HOME/script"\n')
        first = self.background("open")
        link = self.link(first)
        key = link.split("=")[1]
        self.until(self.browsed.exists)
        self.assertEqual(self.opened(), [link])
        self.assertNotIn(key, self.browsed.read_text().split("\t", 1)[1])
        self.assertNotIn(key, subprocess.run(["/bin/ps", "-axww", "-o", "args"], capture_output=True, text=True).stdout)
        (lock,) = (self.kept / "homes").iterdir()
        self.assertEqual([x.stat().st_mode & 0o777 for x in (self.kept, lock)], [0o700, 0o600])
        code, out = self.sia("open", answers=(), BROWSER="")
        self.until(lambda: (self.person / "script").exists() and (self.person / "script").read_text())
        self.assertEqual((self.person / "script").read_text(), f'open location "{link}"', out)
        self.assertEqual((self.person / "words").read_text(), "\n")

    def test_the_home_is_the_one_named_and_a_home_that_will_be_thrown_away_takes_the_pages_data_with_it(self):
        other, thrown_away = self.person / "other", self.person / "tmp" / "sia-demo-1" / "sia-home"
        for home in (other, thrown_away):
            doctor.make_home(home, 5, 60, None)
        self.sia("open", SIA_HOME=str(other))
        self.sia("--home", str(thrown_away), "open")
        self.assertEqual([x["--home"] for x in self.pages()], [str(other), str(thrown_away)])
        self.assertNotIn("--state", self.pages()[0])
        self.assertIn(thrown_away.parent, Path(self.pages()[1]["--state"]).parents)
        self.assertNotIn(thrown_away, Path(self.pages()[1]["--state"]).parents, "the page wrote in the home")

    def test_the_home_can_come_after_the_command(self):
        other = self.person / "other"
        doctor.make_home(other, 5, 60, None)
        for argv in (("open", "--home", str(other)), ("open", "other"), ("open", "--port", "0", "other")):
            code, out = self.sia(*argv, SIA_HOME=str(self.home))
            self.assertEqual((code, self.pages()[-1]["--home"]), (runs.EXIT_OK, str(other)), out)

    def test_a_page_that_is_up_is_opened_again_and_another_home_gets_its_own(self):
        first = self.background("open")
        link = self.link(first)
        code, out = self.sia("open", answers=())
        self.assertEqual((code, len(self.pages())), (runs.EXIT_OK, 1), out)
        self.assertIn(link, out)
        self.until(lambda: len(self.opened()) == 2)
        self.assertEqual(self.opened(), [link, link])

        other = self.person / "other"
        doctor.make_home(other, 5, 60, None)
        self.assertNotEqual(self.link(self.background("--home", str(other), "open")), link)
        self.assertEqual([x["--home"] for x in self.pages()], [str(self.home), str(other)])

        first.kill()  # not even that leaves a second page to be made: the first one still runs, and is found
        first.wait()
        code, out = self.sia("open", answers=())
        self.assertIn(link, out)
        os.kill(int(re.search(r"kill (\d+)", out)[1]), signal.SIGTERM)
        code, out = self.sia("open")
        self.assertEqual((code, len(self.pages())), (runs.EXIT_OK, 3), out)

    def test_a_link_from_before_is_never_given_again(self):
        first = self.background("open")
        old = self.link(first)
        first.send_signal(signal.SIGINT)
        first.wait(60)
        second = self.background("open", PAGE_STARTS_IN="2")
        self.until(lambda: len(self.pages()) == 2)
        code, out = self.sia("open", answers=())  # while the second is still starting
        self.assertEqual((code, re.search(LINK, out)[0], len(self.pages())), (runs.EXIT_OK, self.link(second), 2), out)
        self.assertNotIn(old, out)

    def test_two_homes_opened_at_once_the_first_time_share_one_download(self):
        self.program("git", f"""#!/bin/sh
case "$*" in *fetch*) echo fetch >> "$HOME/fetched"; sleep 1;; esac
exec "{shutil.which("git")}" "$@"
""")
        doctor.make_home(self.person / "other", 5, 60, None)
        both = [self.background("open", str(home)) for home in (self.home, self.person / "other")]
        self.assertNotEqual(*map(self.link, both))
        self.assertEqual((self.person / "fetched").read_text(), "fetch\n")

    def test_ctrl_z_pauses_only_the_command_and_the_page_goes_on(self):
        first = self.background("open")
        link = self.link(first)
        os.killpg(first.pid, signal.SIGSTOP)
        code, out = self.sia("open", answers=())
        self.assertEqual((code, len(self.pages())), (runs.EXIT_OK, 1), out)
        self.assertIn(link, out)
        os.kill(int(re.search(r"kill (\d+)", out)[1]), signal.SIGTERM)
        code, out = self.sia("open")
        self.assertEqual((code, len(self.pages())), (runs.EXIT_OK, 2), out)

    def test_who_waits_for_a_paused_start_is_told_so_and_how_to_end_it(self):
        self.program("git", f"""#!/bin/sh
case "$*" in *fetch*) touch "$HOME/fetching"; sleep 2;; esac
exec "{shutil.which("git")}" "$@"
""")
        first = self.background("open")
        self.until((self.person / "fetching").exists)
        os.killpg(first.pid, signal.SIGSTOP)
        second = self.background("open")
        self.until(second.said)
        self.assertRegex(second.said(), rf"^Another `sia open` is starting a page.*Ctrl\+Z.*type fg.*: kill {first.pid}; kill -CONT {first.pid}$")
        subprocess.run(["/bin/sh", "-c", second.said().strip().rsplit(": ", 1)[1]], check=True)
        self.assertEqual(first.wait(60), runs.EXIT_PAUSED)
        self.link(second)

    def test_a_page_that_hangs_is_not_given_out(self):
        self.link(self.background("open"))
        page = int(re.search(r"kill (\d+)", self.sia("open", answers=())[1])[1])
        os.kill(page, signal.SIGSTOP)
        code, out = self.sia("open", answers=())
        self.assertEqual(code, runs.EXIT_REFUSED, out)
        self.assertIn(f"does not answer: stop it with `kill -9 {page}`, then run this again", out)
        os.kill(page, signal.SIGKILL)

        second = self.background("open")
        self.link(second)
        os.kill(int(re.search(r"kill (\d+)", self.sia("open", answers=())[1])[1]), signal.SIGSTOP)
        second.send_signal(signal.SIGINT)
        with self.assertRaises(subprocess.TimeoutExpired):
            second.wait(3)
        second.send_signal(signal.SIGINT)  # what a person does then
        self.assertEqual(second.wait(60), runs.EXIT_OK)

    def test_closing_the_terminal_ends_the_page(self):
        first = self.background("open")
        link = self.link(first)
        first.send_signal(signal.SIGHUP)
        first.wait(60)
        self.assertFalse(self.answers(link))

    def test_a_browser_that_stays_until_it_is_closed_holds_nothing_up(self):
        self.program("browser", '#!/bin/sh\necho $$ >> "$HOME/browsers"; exec sleep 100\n')
        browsers = self.person / "browsers"
        browsers.touch()
        self.addCleanup(lambda: [os.kill(int(x), signal.SIGKILL) for x in browsers.read_text().split()])
        began = time.monotonic()
        self.link(self.background("open"))
        code, out = self.sia("open", answers=())
        self.assertEqual(code, runs.EXIT_OK, out)
        self.assertLess(time.monotonic() - began, 50)
        self.until(lambda: len(browsers.read_text().split()) == 2)

    def test_the_page_goes_out_as_the_homes_config_says_else_as_the_shell_does(self):
        self.sia("open", HTTPS_PROXY="http://shell:1")
        config = self.home / "kernel" / "config.json"
        config.write_text(json.dumps({**json.loads(config.read_text()), "network": {"proxy": "http://127.0.0.1:2"}}))
        self.sia("open", HTTPS_PROXY="http://shell:1")
        self.assertEqual([x["proxy"] for x in self.pages()], ["http://shell:1", "http://127.0.0.1:2"])

    def test_the_page_runs_sia_with_the_python_that_runs_it_now(self):
        self.program("python3", "#!/bin/sh\necho 3.9.6, too old for SIA\n")
        for _ in range(2):
            self.sia("open")
        self.assertEqual([x["python"] for x in self.pages()], [sys.version] * 2)

    def test_their_own_copy_runs_as_it_is_and_nothing_is_downloaded(self):
        own = self.person / "my console"
        shutil.copytree(self.github, own)
        (own / "server" / "main.py").write_text(PAGE + "# mine\n")
        shutil.rmtree(self.github)
        code, out = self.sia("open", "--console", str(own))
        self.assertEqual((code, self.pages()[0]["program"]), (runs.EXIT_OK, str(own / "server" / "main.py")), out)
        self.assertNotIn("--ports", self.pages()[0], "an older copy does not know that word")
        code, out = self.sia("open", "--console", str(self.person))
        self.assertEqual((code, len(self.pages())), (runs.EXIT_REFUSED, 1), out)
        self.assertIn("has no server/main.py", out)


class FromAnotherComputer(Case):
    """The person is logged in from the computer that their browser is on."""

    def says_the_way(self, out: str) -> str:
        """The link in out, after checking that the way to it stands before it, and that no address is made up."""
        link = re.search(LINK, out)[0]
        port = urlsplit(link).port
        self.assertIn(f"\n    ssh -N -o ExitOnForwardFailure=yes -L 127.0.0.1:{port}:127.0.0.1:{port} LOGIN\n", out)
        self.assertLess(out.index("ssh -N"), out.index(link))
        self.assertLessEqual(max(map(len, out[:out.index(link)].splitlines()[1:])), 79, "a terminal breaks longer lines")
        for address in SSH.split()[::2]:
            self.assertNotIn(address, out)
        return link

    def test_it_says_how_to_get_there_and_starts_no_browser_here(self):
        sudo = {"SYSTEM": "linux", "RELEASE": "5.15.0-91-generic"}  # which takes SSH_CONNECTION away
        for env in ({"SSH_CONNECTION": SSH}, {"SSH_CONNECTION": SSH, "DISPLAY": "localhost:10.0"},
                    {**sudo, "DISPLAY": ""}, {**sudo, "DISPLAY": "localhost:10.0"}):
            for argv in (("open",), ("open", "--no-browser")):
                with self.subTest(env=env, argv=argv):
                    code, out = self.sia(*argv, **env)
                    self.assertEqual(code, runs.EXIT_OK, out)
                    self.says_the_way(out)
        _, out = self.sia("open")
        self.assertNotIn("ssh", out)
        self.until(self.browsed.exists)
        self.assertEqual(self.opened(), [re.search(LINK, out)[0]], "a browser was started for somebody who is not here")

    def test_a_page_that_is_up_already_is_found_from_there_too(self):
        link = self.link(self.background("open", "--no-browser"))
        code, out = self.sia("open", answers=(), SSH_CONNECTION=SSH)
        self.assertEqual((code, self.says_the_way(out)), (runs.EXIT_OK, link), out)

    def test_in_wsl_without_a_screen_the_browser_is_on_windows(self):
        wsl = {"SYSTEM": "linux", "RELEASE": "5.15.167.4-microsoft-standard-WSL2", "DISPLAY": ""}
        code, out = self.sia("open", **wsl)
        self.assertEqual(code, runs.EXIT_OK, out)
        self.assertRegex(out, r"\nOpen the link below in your browser on Windows\.\n(.*\n)*.*" + LINK)
        self.assertNotIn("ssh", out)
        _, out = self.sia("open", SSH_CONNECTION=SSH, **wsl)
        self.says_the_way(out)

    def test_a_linux_desktop_opens_its_browser(self):
        for env in ({"DISPLAY": ":0"}, {"DISPLAY": "", "WAYLAND_DISPLAY": "wayland-0"}):
            with self.subTest(env):
                self.browsed.unlink(missing_ok=True)
                _, out = self.sia("open", SYSTEM="linux", **env)
                self.assertNotIn("ssh", out)
                self.until(self.browsed.exists)
                self.assertEqual(self.opened(), [re.search(LINK, out)[0]])

    def test_ssh_takes_the_line_with_whatever_they_log_in_with(self):
        if not shutil.which("ssh"):
            self.skipTest("no ssh here")
        key = self.person / "key.pem"
        key.touch()
        _, out = self.sia("open", SSH_CONNECTION=SSH)
        line = re.search(r"ssh -N .* -L 127\.0\.0\.1:(\d+):.* LOGIN", out)
        for login, there in (("-J me@a.invalid me@b.invalid", {"hostname b.invalid", "proxyjump me@a.invalid"}),
                             ("me@server.invalid", {"user me", "hostname server.invalid", "port 22"}), ("my-server", {"hostname my-server"}),
                             ("-p 2222 -i key.pem me@server.invalid", {"user me", "port 2222", "identityfile key.pem"})):
            with self.subTest(login):
                words = line[0].replace("LOGIN", login).split()[1:]
                said = subprocess.run(["ssh", "-G", "-F", "/dev/null", *words], cwd=self.person, capture_output=True,
                                      text=True).stdout.splitlines()
                self.assertLessEqual({*there, f"localforward [127.0.0.1]:{line[1]} [127.0.0.1]:{line[1]}", "exitonforwardfailure yes"}, set(said))


class WhatRuns(Case):
    """Only the pinned commit, whole."""

    def test_a_copy_that_changed_is_never_run(self):
        self.sia("open")
        files = Path(self.pages()[0]["program"]).parent.parent
        bad = "raise SystemExit('the changed page ran')\n"
        changes = {
            "a file changed": lambda: (files / "server/main.py").write_text(bad),
            "a file more": lambda: (files / "server/extra.js").write_text(bad),
            "a file less": lambda: (files / "run.sh").unlink(),
            "a link in place of a file": lambda: ((files / "run.sh").unlink(), (files / "run.sh").symlink_to("server/main.py")),
            "a mode changed": lambda: (files / "run.sh").chmod(0o644),
            "another commit's text": lambda: (files.parent / "commit").write_bytes(b"tree " + b"0" * 40 + b"\n"),
            "nothing left": lambda: shutil.rmtree(files),
        }
        for what, change in changes.items():
            with self.subTest(what):
                before = len(self.pages())
                change()
                code, out = self.sia("open")
                self.assertEqual((code, len(self.pages())), (runs.EXIT_OK, before + 1), out)
                self.assertIn("damaged", out)
                self.assertEqual((files / "server/main.py").read_text(), PAGE)
                self.assertFalse((files / "server/extra.js").exists())
        (files / ".DS_Store").write_text("Finder was here")
        shutil.rmtree(self.github)
        code, out = self.sia("open")
        self.assertEqual(code, runs.EXIT_OK, out)
        (files / "server/main.py").write_text(bad)
        before = len(self.pages())
        code, out = self.sia("open")
        self.assertEqual((code, len(self.pages())), (runs.EXIT_REFUSED, before), out)
        self.assertNotIn("the changed page ran", out)

    def test_a_download_that_is_not_the_pinned_page_is_neither_run_nor_kept(self):
        self.program("git", f"""#!/bin/sh
"{shutil.which("git")}" "$@"; code=$?
for word in "$@"; do case "$word" in --work-tree=*) echo changed >> "${{word#--work-tree=}}/server/main.py";; esac; done
exit $code
""")
        code, out = self.sia("open")
        self.assertEqual((code, self.pages()), (runs.EXIT_REFUSED, []), out)
        self.assertRegex(out, r"not the page this SIA was made for .*: run this again")
        self.assertEqual(sorted(p.name for p in self.kept.iterdir()), ["download.lock", "homes"])
        (self.bin / "git").unlink()
        code, out = self.sia("open")
        self.assertEqual((code, len(self.pages())), (runs.EXIT_OK, 1), out)

    def test_their_git_settings_change_nothing_in_it(self):
        """Neither the person's nor the computer's, which a git of theirs reads here from another place."""
        (self.person / "hooks").mkdir()
        (self.person / "hooks" / "post-checkout").write_text("#!/bin/sh\necho hook >> server/main.py\n")
        (self.person / "hooks" / "post-checkout").chmod(0o755)
        settings = f'[core]\n\tautocrlf = true\n\thooksPath = "{self.person / "hooks"}"\n'
        (self.person / ".gitconfig").write_text(settings)
        (self.person / "system").write_text(settings)
        self.program("git", f"""#!/bin/sh
GIT_CONFIG_SYSTEM="{self.person / "system"}" exec "{shutil.which("git")}" "$@"
""")
        code, out = self.sia("open", GIT_DIR=str(self.person / "nowhere"))
        self.assertEqual((code, len(self.pages())), (runs.EXIT_OK, 1), out)

    def test_no_login_of_theirs_goes_to_who_asks_for_one(self):
        class Asks(http.server.BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                self.send_response(401)
                self.send_header("WWW-Authenticate", 'Basic realm="yours"')
                self.end_headers()

            def log_message(self, *_) -> None:
                pass
        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Asks)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        (self.person / ".gitconfig").write_text('[credential]\n\thelper = "!touch \\"$HOME/asked\\"; :"\n')
        self.page_at = f"http://127.0.0.1:{server.server_port}/page.git"
        p = self.background("open", no_proxy="127.0.0.1")
        self.assertEqual(p.wait(60), runs.EXIT_REFUSED, p.said())
        self.assertIn("could not be downloaded", p.said())
        self.assertFalse((self.person / "asked").exists())
        env = {**self.env, "GIT_TERMINAL_PROMPT": "0", "no_proxy": "127.0.0.1"}
        subprocess.run(["git", "ls-remote", self.page_at], env=env, capture_output=True, timeout=60)
        self.assertTrue((self.person / "asked").exists(), "the stand-in login is never asked for, so this proves nothing")


class WhatIsMissing(Case):
    def refused(self, *argv: str, fix: str, **env: str) -> str:
        code, out = self.sia(*(argv or ("open",)), answers=(), **env)
        self.assertNotEqual(code, runs.EXIT_OK, out)
        self.assertRegex(out, fix)
        self.assertEqual(self.opened(), [])
        return out

    def test_no_network(self):
        shutil.rmtree(self.github)
        self.refused(fix=r"could not be downloaded \(.+\): connect this computer to the internet, or set HTTPS_PROXY")
        self.assertEqual(sorted(p.name for p in self.kept.iterdir()), ["download.lock", "homes"])

    def test_no_home(self):
        out = self.refused("--home", str(self.person / "nothing"), "open", fix=r"no SIA home at .*nothing: name yours with --home")
        self.assertRegex(out, r"bin/sia'? start` for your project")
        shutil.rmtree(self.home)
        self.refused(fix=f"no SIA home at {re.escape(str(self.home))}")
        self.assertFalse(self.home.exists() or self.kept.exists(), "it made something")

    def test_a_port_in_use(self):
        with socket.create_server(("127.0.0.1", 0)) as theirs:
            port = theirs.getsockname()[1]
            self.refused("open", "--port", str(port), fix=rf"Port {port} is already in use\. Leave out --port")
        self.assertEqual(self.pages(), [])
        code, out = self.sia("open", "--port", str(port))
        self.assertEqual(code, runs.EXIT_OK, out)
        self.assertIn(f"http://127.0.0.1:{port}/#key=", out)

    def git_that(self, does: str, at: str) -> None:
        """A git that does this in place of the step named, in the shell's words."""
        self.program("git", f"""#!/bin/sh
for word in "$@"; do if [ "$word" = "{at}" ]; then {does}; fi; done
exec "{shutil.which("git")}" "$@"
""")

    def test_a_download_that_fails_names_its_own_cause(self):
        full = "echo 'fatal: write error: No space left on device' >&2; exit 128"
        old_mac = "echo 'xcrun: error: invalid active developer path (/Library/Developer/CommandLineTools)' >&2; exit 1"
        for does, at, fix in (
                (full, "fetch", r"^There is no room left on this disk for SIA's page, which goes to .*\.sia-open: free some"),
                (full, "checkout", r"^There is no room left on this disk"),
                (old_mac, "init", r"with git, which does not work on this computer \(xcrun.*\): Install git: `xcode-select --install`"),
                ("exit 128", "fetch", r"could not be downloaded \(git failed\): connect"),
                ("exit 128", "checkout", r"was downloaded and could not be unpacked \(git failed\): run this again"),
                ("exit 128", "cat-file", r"was downloaded and could not be unpacked")):
            with self.subTest(at, does=does):
                self.git_that(does, at)
                self.refused(fix=f"(?m){fix}")
                self.assertEqual(sorted(p.name for p in self.kept.iterdir()), ["download.lock", "homes"])
        (self.bin / "git").unlink()
        self.refused(fix=r"with git, which this computer does not have: Install git", PATH=str(self.bin))

    def test_a_download_that_takes_too_long_ends_with_all_its_helpers(self):
        for at, fix in (("fetch", r"downloaded \(not done within 1\.0 seconds\): connect"), ("checkout", r"unpacked \(not done within 1\.0 seconds\)")):
            with self.subTest(at):
                self.git_that('sleep 100 & echo $! > "$HOME/helper"; wait', at)
                self.refused(fix=fix, GIT_MAY_TAKE="1")
                self.gone(int((self.person / "helper").read_text()))

    def test_whatever_ends_the_command_ends_the_download_too(self):
        self.git_that('sleep 100 & echo $! > "$HOME/helper"; wait', "fetch")
        helper = self.person / "helper"
        for how in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
            with self.subTest(how):
                helper.unlink(missing_ok=True)
                first = self.background("open")
                self.until(lambda: helper.exists() and helper.read_text())
                first.send_signal(how)
                self.assertEqual(first.wait(60), runs.EXIT_PAUSED)
                self.assertIn("Stopped.", first.said())
                self.gone(int(helper.read_text()))
                self.assertEqual(sorted(p.name for p in self.kept.iterdir()), ["download.lock", "homes"])

    def test_the_folder_of_the_page_cannot_be_used(self):
        fix = r"SIA keeps its page in the folder .*\.sia-open and cannot use it \(.+\): make it a folder that you can write in, or move it away"
        self.kept.write_text("a file")
        self.refused(fix=fix)
        self.kept.unlink()
        if os.geteuid() == 0:
            self.skipTest("root may write anywhere")
        self.addCleanup(lambda: self.kept.exists() and self.kept.chmod(0o700))
        self.kept.mkdir()
        self.kept.chmod(0o500)
        self.refused(fix=fix)
        self.kept.chmod(0o700)
        (self.kept / "homes").mkdir()
        self.kept.chmod(0o500)
        self.refused(fix=fix)

    def test_a_home_whose_kernel_is_older_than_the_command(self):
        old = self.home / "kernel" / "kernels" / "old-1"
        for rel in ("kernel/supervisor.py", "kernel/start.py", "bin/sia"):
            (old / rel).parent.mkdir(parents=True, exist_ok=True)
            (old / rel).write_text("")
        (old.parent / "current.json").write_text('{"current": "old-1"}')
        self.refused(fix=r"older than `sia open`\. Switch the home to a newer Kernel first")


class AtTheEndOfTheDemo(Case):
    def demo(self, *argv: str, answers=(), **env: str) -> tuple[int, str]:
        code, out = self.sia("demo", *argv, answers=answers, **env)
        self.assertEqual(code, runs.EXIT_OK, out)
        self.assertRegex(out, r"see it in your browser.*\n  .*bin/sia'? --home \S.* open\n")
        return code, out

    def test_a_person_who_says_yes_sees_it_and_its_chat_goes_with_the_demo(self):
        _, out = self.demo(answers=[("Approve Order #1?", "y"), ("Open it now?", "y"), ("Ctrl+C stops the console", "\x03")])
        (page,), (root,) = self.pages(), [p for p in (self.person / "tmp").iterdir() if p.name.startswith("sia-demo-")]
        self.assertEqual(page["--home"], str(root / "sia-home"))
        self.assertIn(root, Path(page["--state"]).parents)
        self.until(self.browsed.exists)
        self.assertEqual([x.removeprefix("^C") for x in out.splitlines()[-2:]],
                         ["The page is closed. SIA works without it too.", "Nothing of the demo runs any more."])

    def test_a_no_a_ctrl_c_and_a_page_that_cannot_open_leave_the_demo_done(self):
        for answer in ("n", "\x03"):
            self.demo(answers=[("Approve Order #1?", "y"), ("Open it now?", answer)])
        shutil.rmtree(self.github)
        _, out = self.demo(answers=[("Approve Order #1?", "y"), ("Open it now?", "y")])
        self.assertIn("could not be downloaded", out)
        self.assertNotIn("The page is closed", out)
        self.assertNotIn("Nothing of the demo runs any more", out)
        self.assertEqual(self.pages(), [])

    def test_a_script_is_not_asked_even_in_a_terminal(self):
        _, out = self.demo("--yes")
        self.assertNotIn("Open it now?", out)
        self.assertFalse(self.kept.exists())


if __name__ == "__main__":
    unittest.main()
