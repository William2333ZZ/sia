"""`sia demo`: a stranger sees one Order go from request to merged result with nothing set up, and it can touch nothing
of theirs: no SIA home, no login, no network. Ctrl-C leaves nothing behind.

The demo runs as a person runs it (bin/sia in a process of its own), in a shell full of traps: a SIA home in SIA_HOME, a
HOME with a login and git hooks in it, keys in the environment, a proxy that listens, and programs first on PATH that say
they ran.

python3 -m unittest tests.test_demo -v
"""

from __future__ import annotations

import ast
import contextlib
import json
import os
import re
import select
import shlex
import signal
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from io import StringIO
from pathlib import Path
from unittest import mock

from kernel import cli, config, demo, launcher, runs, supply

REPO = Path(__file__).resolve().parent.parent
THEIR_KEY = "zz-their-" + "own-key"  # in two parts: run from an archive, the demo's home holds a copy of this file
SIA = (sys.executable, str(REPO / "bin" / "sia"))
# The same demo, with an implementer whose test does not pass.
BAD = (sys.executable, "-c", f"""import sys; sys.path.insert(0, {str(REPO)!r})
from kernel import cli, demo
demo.CHANGED["test_version.py"] = demo.CHANGED["test_version.py"].replace('"1.0"', '"2.0"')
sys.exit(cli.main(sys.argv[1:]))""")
STAGES = ("The Implement station changed the code", "The Review station got that exact copy",
          "The Check station ran the project's tests", "The Deliver station merged it into main")
CONNECTS = {"asyncio", "ftplib", "http", "imaplib", "poplib", "smtplib", "socket", "socketserver", "ssl", "urllib",
            "xmlrpc"}


def tree(root: Path) -> dict[str, bytes]:
    return {str(p.relative_to(root)): (p.read_bytes() if p.is_file() else b"") for p in sorted(root.rglob("*"))}


class Case(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        d = Path(os.path.realpath(tmp.name))
        self.temp, self.theirs, self.traps, self.ran = d / "temp dir", d / "theirs", d / "bin", d / "ran"
        for p in (self.temp, self.theirs / "home" / ".claude", self.theirs / "sia" / "kernel", self.traps):
            p.mkdir(parents=True)
        (self.theirs / "home" / ".claude" / ".credentials.json").write_text("their login")
        (self.theirs / "sia" / "kernel" / "config.json").write_text("their config")
        for name in ("claude", "codex", "opencode", "gh", "security", "curl", "ssh"):
            (self.traps / name).write_text(f"#!/bin/sh\necho {name} >> {shlex.quote(str(self.ran))}\n")
            (self.traps / name).chmod(0o755)
        (self.traps / "pre-commit").write_text(f"#!/bin/sh\necho pre-commit >> {shlex.quote(str(self.ran))}\n")
        (self.traps / "pre-commit").chmod(0o755)
        (self.theirs / "home" / ".gitconfig").write_text(f'[core]\n\thooksPath = "{self.traps}"\n[commit]\n\tgpgsign = true\n')
        self.proxy = socket.create_server(("127.0.0.1", 0))
        self.proxy.setblocking(False)
        self.addCleanup(self.proxy.close)
        proxy = f"http://127.0.0.1:{self.proxy.getsockname()[1]}"
        self.env = {"PATH": f"{self.traps}:{os.environ['PATH']}", "TMPDIR": str(self.temp),
                    "HOME": str(self.theirs / "home"), "SIA_HOME": str(self.theirs / "sia"),
                    "ANTHROPIC_API_KEY": THEIR_KEY, "GH_TOKEN": THEIR_KEY, "HTTPS_PROXY": proxy, "ALL_PROXY": proxy}
        self.before = tree(self.theirs)

    def start(self, *argv: str, entry: tuple[str, ...] = SIA) -> subprocess.Popen:
        p = subprocess.Popen([*entry, *argv], env=self.env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                             stderr=subprocess.STDOUT, text=True, start_new_session=True)
        self.addCleanup(lambda: (p.poll() is None and p.kill(), p.communicate()))
        return p

    def sia(self, *argv: str, answer: str = "", entry: tuple[str, ...] = SIA) -> tuple[int, str]:
        p = self.start(*argv, entry=entry)
        out, _ = p.communicate(answer, timeout=120)
        return p.returncode, out

    def nothing_of_theirs_was_touched(self) -> None:
        self.assertEqual(tree(self.theirs), self.before)
        self.assertEqual(self.ran.read_text() if self.ran.exists() else "", "", "a program of theirs was started")
        with self.assertRaises(BlockingIOError, msg="something connected to their proxy"):
            self.proxy.accept()

    def nothing_is_left(self) -> None:
        self.assertEqual(list(self.temp.iterdir()), [])
        running = subprocess.run(["ps", "-axww", "-o", "command="], capture_output=True, text=True, errors="replace").stdout
        self.assertNotIn(str(self.temp), running)


class Completes(Case):
    def test_one_command_takes_an_order_to_a_merged_change_and_says_how_to_remove_it(self):
        own = self.temp.parent / "python3"  # many people's python3 is a link like this one, in a folder that the sandbox hides
        own.symlink_to(sys.executable)
        code, out = self.sia("demo", "--yes", entry=(str(own), SIA[1]))
        self.assertEqual(code, runs.EXIT_OK, out)
        self.assertIn("No AI works in this demo. The change and its review come from a script", out)
        self.assertEqual(sorted(STAGES, key=out.index), list(STAGES))
        self.assertIn('+VERSION = "1.0"', out)
        self.assertRegex(out, r"\n  \S*python\S* .*bin/sia'? start\n")
        self.assertIn(demo.HOW_IT_WENT, out)
        self.assertTrue((REPO / ".github/ISSUE_TEMPLATE" / demo.HOW_IT_WENT.rpartition("template=")[2]).is_file())
        self.nothing_of_theirs_was_touched()

        (root,) = self.temp.iterdir()
        said = subprocess.run([sys.executable, "app.py", "--version"], cwd=root / "my-app", capture_output=True, text=True)
        self.assertEqual(said.stdout, "1.0\n")
        _, status = self.sia("--home", str(root / "sia-home"), "status")
        self.assertRegex(status, r"Add a --version flag.*done")
        self.assertNotIn("not in your folder yet", status)
        written = b"\n".join(tree(root).values())
        self.assertNotIn(THEIR_KEY.encode(), written)
        self.assertNotIn(self.env["HTTPS_PROXY"].encode(), written)
        events = [json.loads(x)["event"] for x in (root / "sia-home/kernel/records/events.jsonl").read_text().splitlines()]
        self.assertLess(events.index("item_approved"), events.index("call_started"))
        self.assertNotIn("WARNING", (root / "sia-home/kernel/records/summary.md").read_text())  # the first record a new user reads

        remove = re.search(r"^Remove it: +(rm -rf .+)$", out, re.M).group(1)
        subprocess.run(shlex.split(remove), check=True)
        self.nothing_is_left()


class ABadChange(Case):
    def test_the_checks_are_real_a_change_that_fails_them_is_not_merged_and_the_demo_says_why(self):
        code, out = self.sia("demo", "--yes", entry=BAD)
        self.assertEqual(code, runs.EXIT_FAILED, out)
        self.assertIn(STAGES[1], out, "the scripted reviewer passed it")
        self.assertNotIn(STAGES[3], out)
        self.assertIn("The demo did not finish", out)
        self.assertIn("failed with exit code 1", out)
        (root,) = self.temp.iterdir()
        self.assertIn(f"rm -rf {shlex.quote(str(root))}", out)
        self.assertIn(demo.HOW_IT_WENT, out)
        main = subprocess.run(["git", "-C", str(root / "sia-home/kernel/state/projects/my-app/local.git"), "ls-tree",
                               "--name-only", "main"], capture_output=True, text=True).stdout
        self.assertEqual(main.split(), ["app.py", "test_app.py"])


class Approval(Case):
    def test_without_a_yes_nothing_runs_and_nothing_is_left(self):
        for answer, said in (("n\n", "Not approved, so nothing ran."), ("", "sia demo --yes")):
            with self.subTest(answer=answer):
                code, out = self.sia("demo", answer=answer)
                self.assertEqual(code, runs.EXIT_PAUSED, out)
                self.assertIn("Add a --version flag", out)
                self.assertIn(said, out)
                self.assertNotIn(STAGES[0], out)
                self.nothing_is_left()

    def test_it_asks_until_the_answer_is_clear_then_runs(self):
        code, out = self.sia("demo", answer="\nwhat?\ny\n")
        self.assertEqual(code, runs.EXIT_OK, out)
        self.assertEqual(out.count("Approve Order #1?"), 3)
        self.assertIn(STAGES[-1], out)


class CtrlC(Case):
    def test_it_stops_and_leaves_nothing(self):
        for moment in ("Approve Order #1?", "Approved (--yes).", STAGES[0], STAGES[1]):
            with self.subTest(moment=moment):
                p = self.start("demo", *(() if moment.startswith("Approve Order") else ("--yes",)))
                seen = ""
                while moment not in seen:
                    self.assertTrue(select.select([p.stdout], [], [], 60)[0], seen)
                    seen += os.read(p.stdout.fileno(), 65536).decode()
                for _ in range(2):  # what a terminal sends the command in front, from someone who presses it twice
                    with contextlib.suppress(ProcessLookupError, PermissionError):  # it may have ended already
                        os.killpg(p.pid, signal.SIGINT)
                    time.sleep(0.1)
                out, _ = p.communicate(timeout=60)
                self.assertEqual(p.returncode, runs.EXIT_PAUSED, seen + out)
                self.assertIn("Its files are removed.", out)
                self.assertNotIn("Traceback", seen + out)
                self.nothing_is_left()


class ClosedOutput(Case):
    def test_when_nobody_reads_on_it_stops_its_kernel_and_leaves_nothing(self):
        p = self.start("demo", "--yes")
        seen = ""
        while "Approved (--yes)." not in seen:
            self.assertTrue(select.select([p.stdout], [], [], 60)[0], seen)
            seen += os.read(p.stdout.fileno(), 65536).decode()
        p.stdout.close()  # what `sia demo --yes | head` does
        self.assertEqual(p.wait(60), runs.EXIT_PAUSED)
        self.nothing_is_left()


class TheirHome(Case):
    def test_a_home_that_is_named_is_refused_and_left_alone(self):
        kernels = self.theirs / "sia" / "kernel" / "kernels"  # a home with a Kernel of its own, which commands go to
        for rel, text in (("k/kernel/supervisor.py", ""), ("k/bin/sia", f"open({str(self.ran)!r}, 'w').write('k')"),
                          ("current.json", '{"current": "k"}')):
            (kernels / rel).parent.mkdir(parents=True, exist_ok=True)
            (kernels / rel).write_text(text)
        self.before = tree(self.theirs)
        code, out = self.sia("--home", str(self.theirs / "sia"), "demo", "--yes")
        self.assertEqual((code, out), (runs.EXIT_REFUSED, demo.FORM + "\n"))
        self.nothing_of_theirs_was_touched()
        self.nothing_is_left()


class WhatItRunsOn(unittest.TestCase):
    def test_the_scripted_agent_holds_no_login_and_has_no_code_that_connects(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "config.json").write_text(json.dumps(demo.CONFIG))
            _, team = config.check(Path(tmp) / "config.json")
            self.assertEqual([p for p in team.programs if not supply.program(p).fake], [])
            self.assertFalse(config.reads_keychain(Path(tmp)))
        nodes = list(ast.walk(ast.parse((REPO / "kernel/fake_agent.py").read_text())))
        imports = {a.name for n in nodes if isinstance(n, ast.Import) for a in n.names} | {
            n.module or "" for n in nodes if isinstance(n, ast.ImportFrom)}
        self.assertIn("json", imports)
        self.assertEqual({x.split(".")[0] for x in imports} & CONNECTS, set())
        self.assertNotIn('"run"', json.dumps(demo.AGENT), "the script starts no command of its own")

    def test_a_machine_that_cannot_run_it_hears_the_fix_before_anything_is_made(self):
        out = StringIO()
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(tempfile, "tempdir", tmp), \
                mock.patch.object(launcher, "sandbox_problem", return_value="no sandbox here"), \
                contextlib.redirect_stdout(out):
            code = cli.main(["demo"])
            self.assertEqual(os.listdir(tmp), [])
        self.assertEqual(code, runs.EXIT_REFUSED)
        self.assertIn("no sandbox here", out.getvalue())
        self.assertIn("fix: ", out.getvalue())


if __name__ == "__main__":
    unittest.main()
