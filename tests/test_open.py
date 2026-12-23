"""`sia open`: a person types it and sees their home in the browser. What runs is the one pinned commit of the page, whole,
or their own copy when they name it; whatever is missing is said in one sentence with the fix.

Each command runs as a person's does, bin/sia in a process of its own with a HOME of its own. Stand-ins: a `node` that runs
the page's server/main.js, which is Python here; a git repository in a folder for the one on GitHub; and a browser that
writes down the address. The page itself is tested in its own repository.

python3 -m unittest tests.test_open -v
"""

from __future__ import annotations

import json
import os
import re
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from kernel import doctor, runs
from tests import at_terminal

REPO = Path(__file__).resolve().parent.parent
PAGE = '''import json, os, signal, socket, subprocess, sys, time
said = dict(zip(sys.argv[2::2], sys.argv[3::2]))
port = int(said.get("--port", os.environ["USUAL_PORT"]))
s = socket.socket()
s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
try:
    s.bind(("127.0.0.1", port))
    s.listen()
except OSError:
    sys.exit(f"Not started: Port {port} is already in use. Name another one, such as --port {port + 1}.")
for name in (signal.SIGINT, signal.SIGTERM):
    signal.signal(name, lambda *_: os._exit(0))
with open(os.environ["STARTED"], "a") as f:
    python = subprocess.run(["python3", "-c", "import sys; print(sys.version)"], capture_output=True, text=True).stdout.strip()
    print(json.dumps({**said, "program": sys.argv[1], "proxy": os.environ.get("HTTPS_PROXY"), "python": python}), file=f)
print(f"SIA console: http://127.0.0.1:{s.getsockname()[1]}/\\nCtrl+C stops the console.", flush=True)
time.sleep(100)
'''
NODE = f"""#!{sys.executable}
import os, sys
if sys.argv[1:] == ["--version"]:
    sys.exit(print(os.environ.get("NODE_SAYS", "v22.4.1")))
exec(open(sys.argv[1]).read())
"""


def free_port() -> int:
    with socket.create_server(("127.0.0.1", 0)) as s:
        return s.getsockname()[1]


class Case(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.person = Path(os.path.realpath(tmp.name)) / "some on\u00e9"
        self.home, self.bin, self.kept = self.person / "sia-home", self.person / "bin", self.person / ".sia-open"
        self.started, self.browsed = self.person / "started", self.person / "browsed"
        self.bin.mkdir(parents=True)
        self.program("node", NODE)
        self.program("browser", f'#!/bin/sh\necho "$1" >> "{self.browsed}"\n')
        (self.person / "tmp").mkdir()
        self.env = {"HOME": str(self.person), "PATH": f"{self.bin}:{os.environ['PATH']}", "TMPDIR": str(self.person / "tmp"),
                    "BROWSER": str(self.bin / "browser"), "STARTED": str(self.started), "USUAL_PORT": str(free_port()),
                    "LANG": "en_US.UTF-8"}
        self.github = self.person / "github"
        (self.github / "server").mkdir(parents=True)
        (self.github / "server" / "main.js").write_text(PAGE)
        (self.github / "server-notes.md").write_text("sorts between server and server/\n")
        (self.github / "run.sh").write_text("#!/bin/sh\n")
        (self.github / "run.sh").chmod(0o755)
        for args in (("init", "-q", "-b", "main"), ("add", "-A"), ("commit", "-q", "-m", "the page")):
            self.git(*args)
        self.commit = self.git("rev-parse", "HEAD")
        doctor.make_home(self.home, 5, 60, None)

    def program(self, name: str, text: str) -> None:
        (self.bin / name).write_text(text)
        (self.bin / name).chmod(0o755)

    def git(self, *args: str) -> str:
        return subprocess.run(["git", "-C", str(self.github), "-c", "user.name=t", "-c", "user.email=t@t", "-c",
                               "commit.gpgsign=false", *args], check=True, capture_output=True, text=True).stdout.strip()

    def argv(self, *argv: str) -> list[str]:
        """bin/sia with those words, its page pinned to the stand-in's."""
        return [sys.executable, "-c", f"""import sys; sys.path.insert(0, {str(REPO)!r})
from kernel import cli, console
console.URL, console.COMMIT = {self.github.as_uri()!r}, {self.commit!r}
sys.exit(cli.main(sys.argv[1:]))""", *argv]

    def sia(self, *argv: str, answers=(("Ctrl+C stops the console", "\x03"),), **env: str) -> tuple[int, str]:
        """The command at a terminal, with Ctrl-C once the page is up."""
        code, out = at_terminal.run(self.argv(*argv), list(answers), {**self.env, **env}, self.person)
        self.assertNotIn("Traceback", out)
        return code, out

    def background(self, *argv: str) -> tuple[subprocess.Popen, str]:
        """The command in another terminal, and the address it prints."""
        p = subprocess.Popen(self.argv(*argv), env=self.env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        self.addCleanup(lambda: (p.poll() is None and p.send_signal(signal.SIGINT), p.communicate()))
        for line in p.stdout:
            if found := re.search(r"http://127\.0\.0\.1:\d+/", line):
                return p, found[0]
        self.fail("no page")

    def pages(self) -> list[dict]:
        """What each page was started with, the oldest first."""
        return [json.loads(x) for x in self.started.read_text().splitlines()] if self.started.exists() else []

    def addresses(self) -> list[str]:
        return self.browsed.read_text().split() if self.browsed.exists() else []


class Opens(Case):
    def test_it_gets_the_page_once_shows_the_home_and_ctrl_c_ends_only_the_page(self):
        code, out = self.sia("open")
        self.assertEqual(code, runs.EXIT_OK, out)
        address = f"http://127.0.0.1:{self.env['USUAL_PORT']}/"
        self.assertIn(address, out)
        self.assertEqual(self.addresses(), [address])
        self.assertIn("SIA goes on", out)
        (page,) = self.pages()
        self.assertEqual((page["--home"], page["--sia"]), (str(self.home), str(REPO / "bin" / "sia")))
        self.assertNotIn("--state", page, "the home's chat is where the page always keeps it")
        with self.assertRaises(OSError, msg="the page outlived its command"):
            socket.create_connection(("127.0.0.1", int(self.env["USUAL_PORT"])), timeout=2)

        shutil.rmtree(self.github)
        code, out = self.sia("open", "--no-browser")
        self.assertEqual((code, len(self.pages())), (runs.EXIT_OK, 2), out)
        self.assertIn(address, out)
        self.assertEqual(self.addresses(), [address], "--no-browser opened it")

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

    def test_a_page_that_is_up_is_opened_again_and_another_home_gets_its_own(self):
        first, address = self.background("open")
        code, out = self.sia("open", answers=())
        self.assertEqual((code, len(self.pages())), (runs.EXIT_OK, 1), out)
        self.assertIn(address, out)
        self.assertEqual(self.addresses(), [address, address])

        other = self.person / "other"
        doctor.make_home(other, 5, 60, None)
        _, second = self.background("--home", str(other), "open")
        self.assertNotEqual(second, address)
        self.assertEqual([x["--home"] for x in self.pages()], [str(self.home), str(other)])

        first.kill()  # not even that leaves a second page to be made: the first one still runs, and is found
        first.wait()
        code, out = self.sia("open", answers=())
        self.assertIn(address, out)
        os.kill(int(re.search(r"kill (\d+)", out)[1]), signal.SIGTERM)
        code, out = self.sia("open")
        self.assertEqual((code, len(self.pages())), (runs.EXIT_OK, 3), out)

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
        (own / "server" / "main.js").write_text(PAGE + "# mine\n")
        shutil.rmtree(self.github)
        code, out = self.sia("open", "--console", str(own))
        self.assertEqual((code, self.pages()[0]["program"]), (runs.EXIT_OK, str(own / "server" / "main.js")), out)
        code, out = self.sia("open", "--console", str(self.person))
        self.assertEqual((code, len(self.pages())), (runs.EXIT_REFUSED, 1), out)
        self.assertIn("has no server/main.js", out)


class WhatRuns(Case):
    """Only the pinned commit, whole."""

    def test_a_copy_that_changed_is_never_run(self):
        self.sia("open")
        files = Path(self.pages()[0]["program"]).parent.parent
        bad = "raise SystemExit('the changed page ran')\n"
        changes = {
            "a file changed": lambda: (files / "server/main.js").write_text(bad),
            "a file more": lambda: (files / "server/extra.js").write_text(bad),
            "a file less": lambda: (files / "run.sh").unlink(),
            "a link in place of a file": lambda: ((files / "run.sh").unlink(), (files / "run.sh").symlink_to("server/main.js")),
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
                self.assertEqual((files / "server/main.js").read_text(), PAGE)
                self.assertFalse((files / "server/extra.js").exists())
        (files / ".DS_Store").write_text("Finder was here")
        shutil.rmtree(self.github)
        code, out = self.sia("open")
        self.assertEqual(code, runs.EXIT_OK, out)
        (files / "server/main.js").write_text(bad)
        before = len(self.pages())
        code, out = self.sia("open")
        self.assertEqual((code, len(self.pages())), (runs.EXIT_REFUSED, before), out)
        self.assertNotIn("the changed page ran", out)

    def test_a_download_that_is_not_the_pinned_page_is_neither_run_nor_kept(self):
        self.program("git", f"""#!/bin/sh
"{shutil.which("git")}" "$@"; code=$?
for word in "$@"; do case "$word" in --work-tree=*) echo changed >> "${{word#--work-tree=}}/server/main.js";; esac; done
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
        (self.person / "hooks").mkdir()
        (self.person / "hooks" / "post-checkout").write_text("#!/bin/sh\necho hook >> server/main.js\n")
        (self.person / "hooks" / "post-checkout").chmod(0o755)
        (self.person / ".gitconfig").write_text(f'[core]\n\tautocrlf = true\n\thooksPath = "{self.person / "hooks"}"\n')
        code, out = self.sia("open", GIT_DIR=str(self.person / "nowhere"))
        self.assertEqual((code, len(self.pages())), (runs.EXIT_OK, 1), out)


class WhatIsMissing(Case):
    def refused(self, *argv: str, fix: str, **env: str) -> str:
        code, out = self.sia(*(argv or ("open",)), answers=(), **env)
        self.assertNotEqual(code, runs.EXIT_OK, out)
        self.assertRegex(out, fix)
        self.assertEqual(self.addresses(), [])
        return out

    def test_no_node_or_an_old_one(self):
        self.refused(fix=r"v20\.9\.0.*install Node\.js 22 or newer from https://nodejs\.org", NODE_SAYS="v20.9.0")
        self.program("node", "no program\n" * 3)
        self.refused(fix=r"names no version.*install Node\.js 22 or newer")
        (self.bin / "node").unlink()
        path = os.pathsep.join(d for d in self.env["PATH"].split(os.pathsep) if not (Path(d) / "node").exists())
        links = self.person / "links"  # git may lie beside a real node
        links.mkdir()
        (links / "git").symlink_to(shutil.which("git"))
        self.refused(fix=r"does not have: install Node\.js 22 or newer from https://nodejs\.org", PATH=f"{path}:{links}")
        self.assertFalse((self.kept / self.commit).exists(), "it downloaded a page that cannot run")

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
            out = self.refused("open", "--port", str(port), fix=rf"Port {port} is already in use\. Name another one, such as --port")
            self.assertEqual(self.pages(), [], out)
            code, out = self.sia("open", USUAL_PORT=str(port))  # nobody asked for that one, so another will do
            self.assertEqual((code, len(self.pages())), (runs.EXIT_OK, 1), out)
            self.assertIn(f"Port {port} is in use", out)
            self.assertNotIn(f":{port}/", out)
            self.assertNotIn("Not started", out)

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

    def test_a_person_who_says_yes_sees_it_and_one_command_removes_it_all(self):
        _, out = self.demo(answers=[("Approve Order #1?", "y"), ("Open it now?", "y"), ("Ctrl+C stops the console", "\x03")])
        (page,), (root,) = self.pages(), [p for p in (self.person / "tmp").iterdir() if p.name.startswith("sia-demo-")]
        self.assertEqual(page["--home"], str(root / "sia-home"))
        self.assertIn(root, Path(page["--state"]).parents)
        self.assertEqual(len(self.addresses()), 1)

    def test_a_no_a_ctrl_c_and_a_page_that_cannot_open_leave_the_demo_done(self):
        for answer in ("n", "\x03"):
            self.demo(answers=[("Approve Order #1?", "y"), ("Open it now?", answer)])
        shutil.rmtree(self.github)
        _, out = self.demo(answers=[("Approve Order #1?", "y"), ("Open it now?", "y")])
        self.assertIn("could not be downloaded", out)
        self.assertEqual(self.pages(), [])

    def test_a_script_is_not_asked_even_in_a_terminal_and_nor_is_a_person_without_node(self):
        _, out = self.demo("--yes")
        self.assertNotIn("Open it now?", out)
        _, out = self.demo(answers=[("Approve Order #1?", "y")], NODE_SAYS="v18.0.0")
        self.assertNotIn("Open it now?", out)
        self.assertFalse(self.kept.exists())


if __name__ == "__main__":
    unittest.main()
