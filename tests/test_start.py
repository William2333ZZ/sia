"""`sia start`: a stranger answers its questions and has their own project on SIA; stopped anywhere, the command it
prints carries on from there; an existing home, their folder and their logins stay as they were.

It runs as a person runs it, in a terminal of its own (tests/at_terminal.py), with a new HOME whose path has a space
and letters outside ASCII.
Stand-ins, never the real thing: a model service on this machine and the agent program that works with it
(tests/model_service.py), which the live check really starts in the sandbox; a `claude` that prints a made-up token for
`setup-token`, whose live check says the words in CHECK_SAYS ("" passes); a gh account. The first Order runs on the fake
agent.

python3 -m unittest tests.test_start -v
"""

from __future__ import annotations

import contextlib
import fcntl
import io
import json
import os
import re
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import tracemalloc
import unittest
from pathlib import Path
from unittest import mock

from kernel import agents, claude_login, demo, doctor, processes, runs, sandbox_run, service, start
from kernel.supervisor import Kernel
from tests import at_terminal, linux_pretend, model_service
from tests.model_service import GEMINI, KEY, MODEL

REPO = Path(__file__).resolve().parent.parent
TOKEN = "sk-ant-oat01-" + "a-made-up-token-" * 3
# bin/sia, with the sandbox taking a script in a temp folder for an installed program, no call to a real model or to gh.
SIA = (sys.executable, "-c", model_service.PLAIN_HTTP + f"""import os, sys; sys.path.insert(0, {str(REPO)!r})
exec(os.environ.get("FIRST", ""))  # what pretend_linux has each process run
from kernel import cli, console, github_channel, launcher, login_check, start
github_channel.gh_account = lambda: (launcher.Found("gh", "gh", "/usr/bin/true", ()), "someone", "")
launcher.unreadable_in_sandbox = lambda found: ""
login_check.check = lambda k, program, root=None: os.environ.get("CHECK_SAYS", "")
console.prepare = lambda home: None  # tests/test_open.py gets the page
if not os.environ.get("BACKGROUND"):
    start.Guide.background = lambda self, k: False  # its question; the tests in Background answer it
if os.environ.get("NO_SANDBOX"):
    launcher.sandbox_problem = lambda: "no sandbox here"
sys.exit(cli.main(sys.argv[1:]))""")
CLAUDE = f"""#!{sys.executable}
import sys
if sys.argv[1:] == ["setup-token"]:
    try:
        input("Sign in at https://claude.example.invalid/ and paste the code: ")
    except KeyboardInterrupt:
        sys.exit(1)
    print("Long-lived authentication token created\\nYour OAuth token:\\n{TOKEN}")
else:
    print("0.0.0 (stand-in)")
"""
# launchctl and systemctl: the job runs as the real ones run it, with the environment of the job and nothing else.
MANAGER = f"""#!{sys.executable}
import json, os, subprocess, sys; sys.path.insert(0, {str(REPO)!r})
from pathlib import Path
from kernel import demo, service
home = Path(os.environ["HOME"]) / "sia-home"
job, config, pid = service.unit(home), home / "kernel" / "config.json", home / "job.pid"
if {{"bootstrap", "enable"}} & {{*sys.argv}}:
    assert job.file.read_text() == service.render(job)
    (home.parent / "config.was").write_text(config.read_text())
    config.write_text(json.dumps({{**json.loads(config.read_text()), "agent": {{**demo.AGENT, "adapter": "fake"}}}}))
    pid.write_text(str(subprocess.Popen(job.argv, env={{"HOME": os.environ["HOME"], **dict(job.env)}}, start_new_session=True,
                                        stdin=subprocess.DEVNULL, stdout=open(job.log, "w"), stderr=subprocess.STDOUT).pid))
elif {{"print", "show"}} & {{*sys.argv}}:
    if not pid.exists() or os.system(f"kill -0 {{pid.read_text()}} 2> /dev/null"):
        sys.exit(113)  # no such job yet
    print("state = running\\nLoadState=loaded\\nActiveState=active")
"""
WHERE, MINUTES, A_RUN, A_DAY = "Where?", "Minutes", "tokens a Run may use", "tokens a day"
SERVICE, NAMED, SECRET = "The service's base URL", "The model's name", "The API key, or"
FOLDER, NAME, TEST, CONNECT = "Which folder?", "A short name", "Which command", "Connect it?"
SAME = "Is it the same project?"
WAY_TO_THE_APP = r"click SIA among your apps\.\n  You find it so: .*, type SIA(, press Enter)?\.\n$"
APP = "Put SIA among your apps"  # only where the person sits at a computer with a desktop, and this one may be such
OVER_SSH = {"DISPLAY": ":0", "SSH_CONNECTION": "10.0.0.2 50000 10.0.0.1 22"}  # so no test is asked for an app that is not about one
AT_HOME = {"SSH_CONNECTION": ""}
KEEP = "Keep SIA running in the background?"
OWN = "Do that?"  # keep where their folder is, for a project connected before SIA kept it
TAKES_OVER = "do all the work from now on?"  # a home that is there already, where --agent names another program than its own
HOME = (WHERE, MINUTES, SERVICE, SECRET, NAMED, A_RUN, A_DAY)  # what a new home asks for
QUESTIONS = (*HOME, FOLDER, TEST, CONNECT)
DOLLARS, SIGN_IN, CODE = "Dollars", "Sign in now?", "paste the code: "  # with --agent claude-code, in place of the model's
SIGNED = (WHERE, MINUTES, DOLLARS, SIGN_IN, CODE)


def tree(root: Path) -> dict[str, bytes]:
    return {str(p.relative_to(root)): (p.read_bytes() if p.is_file() else b"") for p in sorted(root.rglob("*"))}


class Case(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory(dir="/tmp")  # a home's path may only be so long (model_login.no_room)
        self.addCleanup(tmp.cleanup)
        self.person = Path(os.path.realpath(tmp.name)) / "some on\u00e9 \u5bb6"  # as in every command it prints and every sandbox
        self.home = self.person / "sia-home"
        self.service = model_service.Service(self)
        self.program = model_service.install(self.person)
        self.claude = self.program.with_name("claude")
        self.claude.write_text(CLAUDE)
        self.claude.chmod(0o755)
        (self.person / ".gitconfig").write_text("[user]\n\tname = a person\n\temail = person@example.invalid\n")
        self.app = self.project("my code/my app")
        (self.person / "bin").mkdir()
        # As many people have it. The folder of the real one can hold an agent program too, and then it is not on the PATH here.
        (self.person / "bin/python3").symlink_to(sys.executable)
        self.manager("#!/bin/sh\necho no manager here\nexit 9\n")
        self.env = {"HOME": str(self.person), "PATH": f"{self.person / 'bin'}:{model_service.WITHOUT_THEM}", "LANG": "en_US.UTF-8",
                    "TMPDIR": os.environ.get("TMPDIR", "/tmp"), "GIT_CONFIG_NOSYSTEM": "1", **OVER_SSH}
        self.usual = {WHERE: "", MINUTES: "60", A_RUN: "20", A_DAY: "100", SERVICE: self.service.address, NAMED: MODEL,
                      SECRET: KEY, FOLDER: str(self.app), TEST: f"{shlex.quote(sys.executable)} -m unittest", CONNECT: "y",
                      DOLLARS: "5", SIGN_IN: "y", CODE: "1234"}

    def manager(self, text: str) -> None:
        """The system's service manager, which no test here may reach: this one is before it on the PATH."""
        for name in ("launchctl", "systemctl"):
            at = self.person / "bin" / name
            at.write_text(text)
            at.chmod(0o755)

    def project(self, name: str) -> Path:
        app = self.person / name
        app.mkdir(parents=True)
        for file, text in demo.PROJECT.items():
            (app / file).write_text(text)
        self.git(app, "init", "-q", "-b", "main")
        self.git(app, "add", "-A")
        self.git(app, "commit", "-q", "-m", "one")
        return app

    def git(self, folder: Path, *args: str) -> str:
        # maintenance.auto: a commit starts it in the background, and it would still write in .git after tree() looked.
        return subprocess.run(["git", "-C", str(folder), "-c", "user.name=t", "-c", "user.email=t@t", "-c",
                               "commit.gpgsign=false", "-c", "maintenance.auto=false", *args], check=True,
                              capture_output=True, text=True).stdout.strip()

    def commit(self, folder: Path, name: str) -> None:
        (folder / name).write_text(name)
        self.git(folder, "add", "-A")
        self.git(folder, "commit", "-q", "-m", name)

    def start(self, *argv: str, answers=(), **env: str) -> tuple[int, str]:
        code, out = at_terminal.run([*SIA, *(argv or ("start",))], list(answers), {**self.env, **env}, self.person)
        self.assertNotIn("Traceback", out)
        self.assertNotIn(TOKEN, out)
        self.assertNotIn(KEY, out)
        return code, out

    def answered(self, *questions: str) -> list[tuple[str, str]]:
        """These questions with their usual answers."""
        return [(q, self.usual[q]) for q in questions]

    def asked(self, out: str) -> list[str]:
        return [q for q in (*QUESTIONS, DOLLARS, SIGN_IN, CODE) if q in out]

    def printed(self, out: str, after: str) -> list[str]:
        """The words after `bin/sia` in the command it prints under that line."""
        python, entry, *words = shlex.split(re.search(f"{after}:\n  (.+)", out).group(1))
        self.assertEqual((entry, os.path.basename(python)[:6]), (str(REPO / "bin" / "sia"), "python"))
        return words

    def to_go_on(self, out: str) -> list[str]:
        return self.printed(out, "To go on")

    def raw(self, home: Path | None = None) -> dict:
        return json.loads(((home or self.home) / "kernel" / "config.json").read_text())

    def opt_in(self, home: Path, program: str = "") -> None:
        """What a program other than Cursor (the home's own, or this one) needs on Linux before SIA uses it there; elsewhere it changes
        nothing."""
        file = home / "kernel" / "config.json"
        raw = json.loads(file.read_text())
        file.write_text(json.dumps({**raw, "linux": {"experimental": [program or raw["agent"]["slots"][0]["implementer"]]}}))

    def settled(self) -> dict[str, bytes]:
        """The home, without what the live check leaves: the count of its tokens, and the empty folder it worked in."""
        return {k: v for k, v in tree(self.home).items() if k != "run" and not k.startswith("kernel/state")}

    def events(self) -> list[str]:
        return [json.loads(x)["event"] for x in (self.home / "kernel/records/events.jsonl").read_text().splitlines()]


class FromNothing(Case):
    def test_the_answers_lead_to_a_connected_project_and_the_commands_it_prints_to_a_merged_change(self):
        theirs, program = tree(self.app), self.program.read_bytes()
        by_hand = self.person / "by hand"
        subprocess.run([*SIA, "init", str(by_hand), "--minutes", "60"], env=self.env, check=True, capture_output=True)
        self.usual[FOLDER] = str(self.app).replace(" ", "\\ ")  # as the terminal writes a folder dragged into it
        code, out = self.start(answers=self.answered(*QUESTIONS))
        self.assertEqual((code, self.asked(out)), (runs.EXIT_OK, list(QUESTIONS)), out)

        raw = self.raw()
        stored, = (self.home / "kernel/credentials").iterdir()
        self.assertEqual(raw.pop("projects"), {"my-app": {"repo": "local/my-app", "branch": "main", "folder": str(self.app), "saves": False,
                                                          "check": [sys.executable, "-m", "unittest"]}})
        self.assertEqual(raw.pop("cursor"), {
            "base_url": self.service.address, "key_file": str(stored), "model": MODEL,
            "limits": {"per_call": 20_000_000, "per_run": 20_000_000, "per_day": 100_000_000}})
        self.assertEqual(raw, self.raw(by_hand), "the home is the one `sia init` makes, with nothing turned on")
        self.assertEqual(raw["agent"], {"slots": [{"implementer": "cursor", "reviewer": "cursor"}]})
        self.assertEqual(stored.read_text().strip(), KEY)
        self.assertEqual((tree(self.app), self.program.read_bytes()), (theirs, program))
        self.assertEqual([m for m, _ in self.service.asked], [MODEL] * 3, "twice by SIA, to store it and in the checks, then by the program in the sandbox")
        self.assertIn("60 minutes or 20,000,000 tokens", out)
        self.assertNotIn("$", out.split("6. Your first Order")[1])
        self.assertEqual(self.events(), ["project_onboarded"], "no Order was filed, approved or run")

        self.assertEqual(out.count("SIA works on its own copy of the project"), 1, "what to know first, said once")
        self.assertLess(out.index("SIA works on its own copy of the project"), out.index(CONNECT))
        self.assertIn("ok    It passed. Its last lines:", out)
        self.assertEqual(sorted(x.name for x in (self.home / "run").iterdir()), [], "the try left something behind")

        self.commit(self.app, "theirs.txt")  # while SIA works, they go on too
        *commands, watch = [x[4:] for x in out.split("6. Your first Order")[1].splitlines() if x.startswith("    ")]
        self.assertEqual(shlex.split(watch)[1:], [str(REPO / "bin" / "sia"), "open"])  # tests.test_open runs it: it stays up until Ctrl-C
        raw = self.raw()
        (self.home / "kernel/config.json").write_text(json.dumps({**raw, "agent": {**demo.AGENT, "adapter": "fake"}}))
        (self.person / "order.md").write_text(demo.ORDER)
        ran = subprocess.run(["bash", "-e", "-c", "shopt -s expand_aliases\n" + "\n".join(commands)], cwd=self.person,
                             env=self.env, capture_output=True, text=True, timeout=120)
        self.assertEqual(ran.returncode, 0, "\n".join(commands) + ran.stdout + ran.stderr)
        said = subprocess.run([sys.executable, "app.py", "--version"], cwd=self.app, capture_output=True, text=True)
        self.assertEqual(said.stdout, "1.0\n", ran.stdout)
        self.assertTrue((self.app / "theirs.txt").is_file())

    def test_where_sia_is_installed_the_commands_start_with_that_word_and_need_no_alias(self):
        for name, target in (("sia", REPO / "bin/sia"), ("python3", sys.executable)):  # install.sh makes such a link
            (self.program.parent / name).symlink_to(target)
        self.env["PATH"] = f"{self.program.parent}{os.pathsep}{self.env['PATH']}"
        code, out = self.start(answers=self.answered(*QUESTIONS))
        self.assertEqual(code, runs.EXIT_OK, out)
        commands = [x.strip() for x in out.split("6. Your first Order")[1].splitlines() if x.startswith("    ")]
        self.assertEqual([x.split()[0] for x in commands], ["sia"] * 5, out)
        self.assertNotIn("start-up", out)
        key, = (self.home / "kernel/credentials").iterdir()
        key.write_text("zz-a-key-from-last-year\n")
        code, out = self.start()
        self.assertEqual(code, runs.EXIT_FAILED, out)
        self.assertRegex(out, r"To go on:\n  sia start\n")
        self.assertNotIn("Where a line above says", out)

    def test_an_answer_that_cannot_work_is_asked_again_with_the_reason(self):
        (self.person / "notes").mkdir()
        (self.person / "notes" / "a.txt").write_text("theirs")
        half = self.person / "half"
        (half / "kernel" / "records").mkdir(parents=True)
        before = tree(self.person)
        code, out = self.start(answers=[
            (WHERE, str(self.person / "notes")), ("holds something else", str(half)),
            ("kernel/config.json. If it was a home, put that file back", "y"), ("Write a folder, or press Enter", ""),
            (MINUTES, ""), ("is not a number", "0"), ("must be more than 0", "lots"), ("'lots' is not a number", "60"),
            *self.answered(*HOME[2:]),
            (FOLDER, "nowhere"), ("There is no folder", ""), ("Write the folder's path", str(self.app)),
            (TEST, "python3 -m unittest; echo ok"), ("With ;, a test that fails would not count", "nosuchprogram --x"),
            ("finds no program nosuchprogram", "y"), ("finds no program y", "./gone.sh"),
            ("has no script ./gone.sh", "python3 -m 'unittest"), ("No closing quotation", "cd . && python3 -m unittest"),
            (CONNECT, "maybe"), ("Answer y or n.", "y")])
        self.assertEqual(code, runs.EXIT_OK, out)
        self.assertEqual(self.raw()["limits"], {"per_attempt_usd": 5, "per_attempt_minutes": 60})
        self.assertEqual(self.raw()["projects"]["my-app"]["check"], ["sh", "-c", "cd . && python3 -m unittest"])
        self.assertIn("ok    It passed. Its last lines:", out)
        self.assertEqual({k: v for k, v in tree(self.person).items() if not k.startswith("sia-home")}, before)

    def test_no_home_is_made_where_git_would_pick_up_its_login(self):
        clone = self.project("sia")
        inside = self.app / ".sia"
        code, out = self.start("--home", str(inside), "start", str(self.app), answers=[
            (f"is inside the git repository {self.app}", str(clone / "sia-home")),
            (f"is inside the git repository {clone}", str(self.home)), *self.answered(*HOME[1:]), (TEST, "n")])
        self.assertEqual(code, runs.EXIT_PAUSED, out)
        self.assertTrue(list((self.home / "kernel/credentials").iterdir()))
        self.assertEqual([self.git(x, "status", "--short", "--ignored") for x in (self.app, clone)], ["", ""])

    def test_a_test_command_that_fails_in_the_sandbox_is_told_and_does_not_stop_it(self):
        (self.app / "run.sh").write_text("#!/bin/sh\necho 'no node_modules here' >&2\nexit 3\n")
        (self.app / "run.sh").chmod(0o755)
        self.git(self.app, "add", "-A")
        self.git(self.app, "commit", "-q", "-m", "a test command")
        code, out = self.start("start", str(self.app), answers=[
            *self.answered(*HOME), (TEST, "./run.sh"), (CONNECT, "y")])
        self.assertEqual((code, list(self.raw()["projects"])), (runs.EXIT_OK, ["my-app"]), out)
        self.assertRegex(out, r"note  It did not pass: exit code 3\. Its last lines:\n    no node_modules here\n")
        self.assertIn("SIA merges nothing for my-app until its test command passes. Nothing runs before you approve it.", out)
        said = " ".join(out.split())
        self.assertLess(said.index("commit what it should have"), said.index("SIA tests each change with one command"))
        self.assertEqual(said.count("commit what it should have"), 1, "before the question, and only there")
        again, change = self.printed(out, "takes it and tries again"), self.printed(out, "another command")
        (self.app / "run.sh").write_text("#!/bin/sh\necho 1 test\n")
        self.git(self.app, "commit", "-q", "-a", "-m", "a repair")
        code, out = self.start(*again)
        self.assertEqual((code, OWN in out), (runs.EXIT_OK, False), out)
        self.assertRegex(out, r"SIA takes the newer commits of .+(?s:.+)ok    It passed\. Its last lines:\n    1 test\n")
        self.assertIn("SIA is ready for my-app. Nothing runs before you approve it.", out)
        self.assertNotIn("another command", out)
        self.assertNotIn("Now SIA tries", self.start(*again)[1], "it passed")
        subprocess.run([*SIA, *(w.replace("<test command>", "python3 -m unittest") for w in change)], env=self.env,
                       check=True, capture_output=True)
        self.assertEqual(self.raw()["projects"]["my-app"]["check"], ["python3", "-m", "unittest"])

    def test_on_linux_tests_that_fail_end_with_the_word_for_packages(self):
        first = (linux_pretend.pretend_linux(self) / "entry.py").read_text().partition(linux_pretend.MARK)[0]
        home = self.person / "h"
        code, out = self.start("start", str(self.app), answers=[
            (WHERE, str(home)), *self.answered(*HOME[1:]), (TEST, "test -d node_modules"), (CONNECT, "y")], FIRST=first)
        self.assertEqual((code, list(self.raw(home)["projects"])), (runs.EXIT_OK, ["my-app"]), out)
        said = " ".join(out.split())
        self.assertIn("On Linux you allow that once the project is connected, with `sia project packages <name> yes`", said)
        self.assertEqual(said.count("If the tests install packages, allow that with:"), 1, out)
        self.assertLess(said.index("To register another command:"), said.index("If the tests install packages"))
        allow = self.printed(out, "If the tests install packages, allow that with")
        self.assertEqual(allow, ["--home", str(home), "project", "packages", "my-app", "yes"])
        code, out = self.start(*allow, FIRST=first)
        self.assertEqual((code, bool(self.raw(home)["projects"]["my-app"]["packages"])), (runs.EXIT_OK, True), out)

    def test_a_test_command_is_judged_as_a_run_judges_it_and_its_output_takes_no_room(self):
        k = Kernel(doctor.make_home(self.home, None, 60, None).parent.parent)
        def tried(*command: str, seconds: float) -> tuple[int | None, str]:
            return sandbox_run.try_once(k, command, lambda folder: folder.mkdir(parents=True), seconds)
        # A child that outlives the command and keeps its output open: only the command's own end counts.
        self.assertEqual(tried("sh", "-c", "sleep 77 & echo done; exit 0", seconds=8), (0, "done\n"))
        self.assertEqual(tried("sh", "-c", "echo out; echo err >&2; exit 3", seconds=8), (3, "out\nerr\n"))
        self.assertEqual(tried("sh", "-c", "yes \u00e9\u5bb6 | head -20000", seconds=8)[0], 0)
        self.assertEqual(tried("printf", "\\377", seconds=8), (0, "\ufffd"))  # not UTF-8
        tracemalloc.start()
        self.addCleanup(tracemalloc.stop)
        code, out = tried("yes", "no end", seconds=0.3)
        self.assertLess(tracemalloc.get_traced_memory()[1], 4 * 1024 * 1024)
        self.assertIsNone(code)
        self.assertIn("no end\nno end\n", out)
        self.assertLessEqual(len(out), sandbox_run.STDERR_TAIL)
        self.assertEqual(list((self.home / "run").glob("*")), [])

    def test_ctrl_c_ends_only_the_try_of_a_test_command_that_does_not_end(self):
        code, out = self.start("start", str(self.app), answers=[
            *self.answered(*HOME), (TEST, "sleep 77"), (CONNECT, "y"),
            ("Ctrl-C ends only this try", "\x03")])
        self.assertEqual(code, runs.EXIT_OK, out)
        self.assertIn("note  You stopped it", out)
        self.assertIn("another command", out)
        self.assertEqual(list((self.home / "run").glob("*")), [])

    def test_it_asks_for_a_proxy_only_when_the_shell_sets_one_and_never_shows_that_one(self):
        code, out = self.start(answers=[*self.answered(WHERE, MINUTES), ("HTTP proxy", "socks5://x:1"),
                                        ("A SOCKS proxy does not work", "http://127.0.0.1:1"), (SERVICE, "n")],
                               HTTPS_PROXY="http://someone:hunter2@127.0.0.1:1")
        self.assertEqual((code, self.raw()["network"]), (runs.EXIT_PAUSED, {"proxy": "http://127.0.0.1:1"}), out)
        self.assertNotIn("hunter2", out)


class Background(Case):
    def commands(self, out: str) -> list[str]:
        return [x[4:] for x in out.split("6. Your first Order")[1].splitlines() if x.startswith("    ")]

    def sia(self, *argv: str) -> subprocess.CompletedProcess:
        return subprocess.run([sys.executable, str(REPO / "bin" / "sia"), "--home", str(self.home), *argv], env=self.env,
                              capture_output=True, text=True, timeout=60)

    def test_after_a_yes_an_approved_order_needs_no_other_command(self):
        self.manager(MANAGER)
        self.addCleanup(self.sia, "stop")
        code, out = self.start(answers=[*self.answered(*QUESTIONS), (KEEP, "")], BACKGROUND="1")
        self.assertEqual(code, runs.EXIT_OK, out)
        self.assertIn("  SIA works in the background now.\n", out)
        alias, add, approve, bring, watch = self.commands(out)
        self.assertEqual([shlex.split(x)[:2] for x in (add, approve)], [["sia", "order"], ["sia", "approve"]])
        self.assertNotIn("sia serve", out)
        self.assertNotIn("attempt_started", self.events(), "nothing runs before a yes")
        (self.person / "order.md").write_text(demo.ORDER)
        for lines in ((alias, add, approve), (alias, bring)):
            ran = subprocess.run(["bash", "-e", "-c", "shopt -s expand_aliases\n" + "\n".join(lines)], cwd=self.person, env=self.env,
                                 capture_output=True, text=True, timeout=60)
            self.assertEqual(ran.returncode, 0, ran.stdout + ran.stderr)
            end = time.monotonic() + 60
            while "attempt_ended" not in self.events() and time.monotonic() < end:
                time.sleep(0.1)
        said = subprocess.run([sys.executable, "app.py", "--version"], cwd=self.app, capture_output=True, text=True)
        self.assertEqual(said.stdout, "1.0\n", self.sia("status").stdout)
        (self.home / "kernel" / "config.json").write_text((self.person / "config.was").read_text())
        code, out = self.start("start", str(self.app), BACKGROUND="1")
        self.assertEqual((code, KEEP in out, "sia serve" in out), (runs.EXIT_OK, False, False), "the system keeps it running already")

    def test_ctrl_c_while_sia_starts_leaves_no_doubt_about_what_runs(self):
        for runs_now in (True, False):
            with mock.patch.object(start, "ask", return_value=True), mock.patch.object(start.os, "isatty", return_value=True), \
                    mock.patch.object(service, "resident", side_effect=[False, runs_now]), \
                    mock.patch.object(service, "command", side_effect=KeyboardInterrupt), contextlib.redirect_stdout(io.StringIO()) as out:
                self.assertEqual(start.Guide.background(None, None), runs_now)
            self.assertIn("SIA may be starting in the background now. `sia service status` says so, and `sia stop` stops it.", out.getvalue())

    def test_a_no_or_a_manager_that_does_not_take_it_leaves_the_command_for_a_terminal(self):
        answers = self.answered(*HOME, TEST, CONNECT)
        for answer, says in (("n", ""), ("\x03", ""), ("", "  SIA did not start: `")):
            code, out = self.start("start", str(self.app), answers=[*answers, (KEEP, answer)], BACKGROUND="1")
            answers = []
            self.assertEqual((code, self.commands(out)[-3]), (runs.EXIT_OK, "sia serve --until-idle"), out)
            self.assertIn(says, out)
            self.assertNotIn("SIA works in the background", out)
            jobs = [x for x in (*self.person.glob("Library/LaunchAgents/*"), *self.person.glob(".config/systemd/user/*"))]
            self.assertEqual(bool(jobs), bool(says), "only a yes writes a job")
        out = subprocess.run([*SIA, "start", str(self.app)], env={**self.env, "BACKGROUND": "1"}, stdin=subprocess.DEVNULL,
                             capture_output=True, text=True).stdout
        self.assertNotIn(KEEP, out)
        self.assertIn("sia serve --until-idle", out)
        with open(self.home / "kernel" / "supervisor.lock", "w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            code, out = self.start("start", str(self.app), answers=[(KEEP, "n")], BACKGROUND="1")
        self.assertEqual((code, "sia serve" in out), (runs.EXIT_OK, False), "a second one would not start")
        self.assertIn("  SIA runs already and takes it, as long as it stays up. `sia service start` has the system keep it running.", out)


class CarryingOn(Case):
    def test_a_no_at_each_question_changes_nothing_and_the_command_it_prints_goes_on_from_there(self):
        words, done = ["start"], ()
        made = (WHERE, MINUTES)
        settled = {WHERE: (), MINUTES: (WHERE,), **{q: made for q in HOME[2:]}, FOLDER: HOME,  # by the run that got a no there
                   TEST: (*HOME, FOLDER), CONNECT: (*HOME, FOLDER)}
        for question in QUESTIONS:
            with self.subTest(no_at=question):
                before = self.settled()
                usual = self.answered(*[q for q in QUESTIONS[:QUESTIONS.index(question)] if q not in done])
                code, out = self.start(*words, answers=[*usual, (question, "n")])
                self.assertEqual(code, runs.EXIT_PAUSED, out)
                self.assertEqual(self.asked(out), [q for q, _ in usual] + [question])
                words = self.to_go_on(out)
                if question == SERVICE:  # the minutes were the last answer the home waited for
                    self.assertEqual(list(tree(self.home)), ["kernel", "kernel/config.json"])
                elif question == FOLDER:
                    self.assertTrue(list((self.home / "kernel/credentials").iterdir()))
                else:
                    self.assertEqual((self.settled(), self.home.exists()), (before, bool(before)))
                done = settled[question]
        code, out = self.start(*words, answers=self.answered(TEST, CONNECT))
        self.assertEqual((code, self.asked(out)), (runs.EXIT_OK, [TEST, CONNECT]), out)

        before = self.raw()
        for argv in (words, ["start"]):  # all done: nothing to ask, so it needs no terminal either
            p = subprocess.run([*SIA, *argv], env=self.env, stdin=subprocess.DEVNULL, capture_output=True, text=True)
            self.assertEqual((p.returncode, self.asked(p.stdout)), (runs.EXIT_OK, []), p.stdout + p.stderr)
            self.assertIn("sia order add --project my-app", p.stdout)
        self.assertEqual(self.raw(), before)

    def test_at_the_end_it_offers_an_app_and_then_names_what_the_person_has(self):
        self.env.update(AT_HOME)
        apps = [self.person / "Applications", self.person / ".local" / "share" / "applications"]
        for asked, answer, made in (((*HOME, TEST, CONNECT), "n", False), ((), "n", False), ((), "", True)):
            code, out = self.start("start", str(self.app), answers=[*self.answered(*asked), (APP, answer)])
            self.assertEqual((code, any(x.exists() for x in apps)), (runs.EXIT_OK, made), out)
            self.assertRegex(out, WAY_TO_THE_APP if made else r"type this in a second terminal.*\n    .* open\n$")
            self.assertNotIn(APP, subprocess.run([*SIA, "start", str(self.app)], env=self.env, check=True, stdin=subprocess.DEVNULL,
                                                 capture_output=True, text=True).stdout, "nobody is there to answer")
        code, out = self.start("start", str(self.app))
        self.assertNotIn(APP, out, "it is there already")
        self.assertRegex(out, WAY_TO_THE_APP)

        second = self.person / "second-home"
        code, out = self.start("--home", str(second), "start", str(self.app),
                               answers=self.answered(*(q for q in HOME if q != WHERE), TEST, CONNECT))
        self.assertEqual(code, runs.EXIT_OK, out)
        self.assertNotIn(APP, out, "the app of the first home would open this one from now on")
        self.assertRegex(out, rf"SIA among your apps opens another home, {re.escape(str(self.home))}\. To have it open this one: "
                              rf".*sia'? --home '{re.escape(str(second))}' open --app\n")
        self.assertRegex(out, r"type this in a second terminal.*\n    .* open\n$")

    def test_over_ssh_it_offers_no_app_on_a_computer_that_they_do_not_sit_at(self):
        code, out = self.start("start", str(self.app), answers=self.answered(*HOME, TEST, CONNECT))
        self.assertEqual(code, runs.EXIT_OK, out)
        self.assertNotIn(APP, out)
        self.assertRegex(out, r"type this in a second terminal.*\n    .* open\n$")
        code, out = self.start("open", "--app")
        self.assertRegex(out, r"^SIA is among your apps\.", "they asked for it")
        code, out = self.start("start", str(self.app))
        self.assertRegex(out, r"type this in a second terminal.*\n    .* open\n$", "the app is there and they are not")

    def test_ctrl_c_at_the_question_about_an_app_is_a_no(self):
        self.env.update(AT_HOME)
        code, out = self.start("start", str(self.app), answers=[*self.answered(*HOME, TEST, CONNECT), (APP, "\x03")])
        self.assertEqual(code, runs.EXIT_OK, out)
        self.assertRegex(out, rf"{APP}.*GitHub.*\[y/n")
        self.assertNotIn("Stopped", out)
        self.assertRegex(out, r"type this in a second terminal.*\n    .* open\n$")
        self.assertFalse((self.person / "Applications").exists() or (self.person / ".local" / "share" / "applications").exists())

    def test_without_a_terminal_it_does_nothing_that_needs_an_answer(self):
        for step in ("a home", "the model", "the project"):
            with self.subTest(missing=step):
                before = self.settled()
                p = subprocess.run([*SIA, "start", str(self.app)], env=self.env, stdin=subprocess.DEVNULL,
                                   capture_output=True, text=True)
                self.assertEqual(p.returncode, runs.EXIT_PAUSED, p.stdout + p.stderr)
                self.assertIn("here is no terminal to ask in", p.stdout)
                self.assertEqual((self.settled(), self.home.exists()), (before, bool(before)))
                self.assertEqual(self.to_go_on(p.stdout)[-2:], ["start", str(self.app)])
                alone = self.printed(p.stdout, "by itself")
            if step == "a home":
                self.assertEqual(alone, ["init", str(self.home), "--minutes", "N"])
                subprocess.run([*SIA, *(w.replace("N", "7") for w in alone)], env=self.env, check=True, capture_output=True)
            elif step == "the model":
                code, out = self.start(*alone, answers=self.answered(*HOME[2:]))
                self.assertEqual(code, runs.EXIT_OK, out)
            else:
                self.assertEqual(alone, ["project", "onboard", str(self.app), "--check", "<test command>"])

    def test_ctrl_c_stops_it_and_it_goes_on_later(self):
        self.addCleanup(signal.signal, signal.SIGINT, signal.signal(signal.SIGINT, signal.SIG_IGN))  # as under nohup
        code, out = self.start(answers=[*self.answered(WHERE, MINUTES, SERVICE), (SECRET, "\x03")])
        self.assertEqual(code, runs.EXIT_PAUSED, out)
        self.assertIn("Nothing was stored", out)
        code, out = self.start(*self.to_go_on(out), answers=self.answered(*HOME[2:], FOLDER, TEST, CONNECT))
        self.assertEqual((code, self.asked(out)), (runs.EXIT_OK, [*HOME[2:], FOLDER, TEST, CONNECT]), out)


class WhatIsMissing(Case):
    def test_a_machine_that_cannot_run_sia_hears_the_fix_before_any_question(self):
        before = tree(self.person)
        code, out = self.start(NO_SANDBOX="1")
        self.assertEqual((code, self.asked(out)), (runs.EXIT_REFUSED, []), out)
        self.assertIn("FAIL  sandbox: no sandbox here\n        fix: ", out)
        self.assertEqual(tree(self.person), before)
        for program in (self.program, self.claude):
            program.unlink()
        for argv, plain in ((["start"], "Cursor"), (["start", "--agent", "claude-code"], "Claude Code")):
            code, out = self.start(*argv, PATH="/usr/bin:/bin:" + os.path.dirname(shutil.which("git")))
            self.assertEqual((code, self.asked(out)), (runs.EXIT_REFUSED, []), out)
            self.assertIn(f"FAIL  {plain} is not installed", out)
            self.assertRegex(out, r"fix: Install it: curl \S+ \S+ \| bash\n")  # there is no Kernel config yet to name it in
            # The name leads to another program: said once, next to the right one.
            self.assertEqual((out.count("x.ai and calls itself grok"), out.count("cursor.com")), (plain == "Cursor",) * 2, out)
            self.assertEqual(self.to_go_on(out), argv)
        self.assertFalse(self.home.exists())

    def test_a_folder_it_cannot_start_from_is_said_first(self):
        (self.app / "docs").mkdir()
        for folder, why in (("gone", "There is no folder"), ("my code/my app/docs", f"inside the git repository {self.app}")):
            with self.subTest(folder=folder):
                code, out = self.start("start", folder)
                self.assertEqual((code, self.asked(out)), (runs.EXIT_REFUSED, []), out)
                self.assertIn(why, out)
                self.assertFalse(self.home.exists())

    def test_a_folder_that_agents_write_is_not_the_persons(self):
        impl, away, link = self.person / "another home/work/a-0001/impl", self.person / "away", self.person / "link"
        shutil.copytree(self.app, impl)
        (self.person / "another home/kernel").mkdir()
        (self.person / "another home/kernel/config.json").write_text("{}")
        self.git(impl, "worktree", "add", "-q", str(away))
        link.symlink_to(impl)
        for folder in (impl, away, link):
            code, out = self.start("start", str(folder))
            self.assertEqual((code, self.asked(out)), (runs.EXIT_REFUSED, []), out)
            self.assertIn("that SIA works in. Name your own folder of the project.\nNothing was changed", out)
            self.assertEqual(self.to_go_on(out), ["start"])
        code, out = self.start(answers=[*self.answered(*HOME), (FOLDER, str(impl)), ("SIA works in. Name your own", str(away)),
                                        ("SIA works in. Name your own", "n")])
        self.assertEqual((code, "projects" in self.raw()), (runs.EXIT_PAUSED, False), out)
        impl.parents[2].rename(self.person / "data")  # of no home now, but where this one keeps MiniMax Code's data
        (self.home / "kernel/config.json").write_text(json.dumps({**self.raw(), "mcode": {"data_dir": str(self.person / "data")}}))
        code, out = self.start("start", str(self.person / "data/work/a-0001/impl"))
        self.assertEqual(code, runs.EXIT_REFUSED, out)
        self.assertIn("is a folder that SIA works in", out)

    def test_a_failing_doctor_stops_it_at_the_first_failure_with_the_fix(self):
        self.program.write_text(f"#!{sys.executable}\nraise SystemExit('Error: its runtime is damaged')\n")
        code, out = self.start(answers=self.answered(*HOME))
        self.assertEqual((code, self.asked(out)), (runs.EXIT_FAILED, list(HOME)), out)
        self.assertRegex(out, r"FAIL  Cursor cannot work: Cursor said: its runtime is damaged\..*\n        fix: Install it again.*: curl \S+ \S+x\.ai")
        self.assertNotRegex(out.split("4. Everything together")[1], "process log|cursor-login")
        self.assertEqual(out.count("FAIL"), 1)
        self.assertNotIn("projects", self.raw())
        self.assertEqual(list((self.home / "run").iterdir()), [])
        model_service.install(self.person)
        key, = (self.home / "kernel/credentials").iterdir()
        key.write_text("zz-a-key-from-last-year\n")
        code, out = self.start(*self.to_go_on(out))
        self.assertRegex(out, r"FAIL  Cursor cannot work: The service refused the key.*\n        fix: Run `sia .*cursor-login")
        self.assertIn("Where a line above says `sia`, type: ", out)
        key.write_text(KEY + "\n")
        code, out = self.start(*self.to_go_on(out), answers=self.answered(FOLDER, TEST, CONNECT))
        self.assertEqual((code, self.asked(out)), (runs.EXIT_OK, [FOLDER, TEST, CONNECT]), out)


class AnExistingHome(Case):
    def test_a_home_they_have_keeps_its_config_however_it_is_named(self):
        old = self.person / "old home"
        subprocess.run([*SIA, "init", str(old), "--agent", "claude-code", "--usd", "3", "--minutes", "7"], env=self.env,
                       check=True, capture_output=True)
        self.opt_in(old)
        was = self.raw(old)
        self.assertEqual(was["agent"], {"slots": [{"implementer": "claude-code", "reviewer": "claude-code"}]})
        code, out = self.start(answers=[(WHERE, str(old)), (SIGN_IN, "n")])
        self.assertEqual((code, self.raw(old)), (runs.EXIT_PAUSED, was), out)
        code, out = self.start("--home", str(old), "start", answers=[(SIGN_IN, "n")])
        self.assertEqual((code, self.raw(old)), (runs.EXIT_PAUSED, was), out)
        code, out = self.start("start", str(self.app), answers=self.answered(SIGN_IN, CODE, TEST, CONNECT), SIA_HOME=str(old),
                               CHECK_SAYS="")
        now = self.raw(old)
        self.assertEqual((code, list(now.pop("projects")), now), (runs.EXIT_OK, ["my-app"], was), out)
        self.assertRegex(out, rf"These two lines make `sia` a command .*\n  file:\n    export SIA_HOME={re.escape(shlex.quote(str(old)))}\n    alias sia=")
        self.assertTrue(out.rstrip().endswith(f" --home {shlex.quote(str(old))} open"), out)
        self.assertFalse(self.home.exists())

    def test_the_first_order_of_a_project_on_github_has_no_folder(self):
        self.start("start", str(self.app), answers=self.answered(*HOME, TEST, CONNECT))
        gh, raw = self.person / "bin" / "gh", self.raw()
        gh.write_text("#!/bin/sh\necho ann\n")  # logged in, and nothing else is asked of it
        gh.chmod(0o755)
        shop = {"repo": "ann/shop", "branch": "main", "check": ["true"]}
        issue = "  To file it, open an issue in ann/shop, then `sia approve shop#<number>`.\n"
        for project, to_file, number in ((shop, "    sia order add --project shop ", "1"), ({**shop, "queue": "own"}, issue, "shop#<number>")):
            with self.subTest(to_file):
                (self.home / "kernel/config.json").write_text(json.dumps(
                    {**raw, "tools": {**raw.get("tools", {}), "gh": str(gh)}, "projects": {"shop": project}}))
                code, out = self.start()
                self.assertEqual(code, runs.EXIT_OK, out)
                self.assertIn(to_file, out)
                self.assertEqual("sia order add" in out, project is shop)
                self.assertIn(f"`sia changes {number}` what it changed and where its pull request is.", out)
                self.assertNotIn("sia project bring", out)

    def test_a_folder_named_for_the_home_that_is_none_leads_to_the_question_not_into_it(self):
        full = self.person / "notes"
        full.mkdir()
        (full / "a.txt").write_text("theirs")
        for argv, env in (((), {"SIA_HOME": str(full)}), (("--home", str(full)), {})):
            with self.subTest(argv=argv):
                code, out = self.start(*argv, "start", str(self.app), answers=[(WHERE, "n")], **env)
                self.assertEqual(code, runs.EXIT_PAUSED, out)
                self.assertIn(f"{full} holds something else already", out)
                p = subprocess.run([*SIA, *argv, "start"], env={**self.env, **env}, stdin=subprocess.DEVNULL,
                                   capture_output=True, text=True)
                self.assertEqual(p.returncode, runs.EXIT_PAUSED, p.stdout)
                for text in (out, p.stdout):
                    self.assertNotIn(str(full), " ".join([*self.to_go_on(text), *self.printed(text, "by itself")]))
        self.assertEqual(list(tree(full)), ["a.txt"])

    def test_the_command_for_one_step_names_the_home_they_chose(self):
        code, out = self.start(answers=[(WHERE, str(self.person / "else")), (MINUTES, "n")])
        self.assertEqual(self.printed(out, "by itself")[:2], ["init", str(self.person / "else")], out)

    def test_a_broken_config_is_not_a_home_that_needs_no_login(self):
        (self.home / "kernel").mkdir(parents=True)
        (self.home / "kernel/config.json").write_text('{"limits": {"per')
        code, out = self.start()
        self.assertEqual((code, self.asked(out)), (runs.EXIT_FAILED, []), out)
        self.assertNotIn("Nothing to do", out)
        self.assertIn("FAIL  the Kernel config", out)

    def test_what_the_copy_has_and_their_folder_lacks_is_said_with_the_command_that_brings_it_in(self):
        self.start("start", str(self.app), answers=self.answered(*HOME, TEST, CONNECT))
        copy = self.home / "kernel/state/projects/my-app/local.git"
        other = self.person / "other"
        self.git(self.person, "clone", "-q", "-b", "main", str(copy), str(other))
        self.commit(other, "of-sia.txt")
        self.git(other, "push", "-q", "origin", "HEAD:main", "HEAD:refs/heads/sia/a-0001")  # as a Run delivers it
        (self.home / "kernel/state/attempts").mkdir(parents=True, exist_ok=True)
        (self.home / "kernel/state/attempts/a-0001.json").write_text(json.dumps(
            {"id": "a-0001", "number": 1, "status": "succeeded", "project": {"name": "my-app"}, "item": {"number": 1}, "calls": [], "history": []}))
        code, out = self.start("start", str(self.app))
        self.assertEqual(code, runs.EXIT_OK, out)
        self.assertIn("work that is not there yet. This brings it in:\n      sia project bring my-app\n", out)
        self.commit(self.app, "theirs.txt")
        code, out = self.start("start", str(self.app))
        self.assertEqual((code, OWN in out), (runs.EXIT_OK, False), out)
        self.assertRegex(out, r"SIA takes the newer commits of .+ The finished work that your folder lacks stays, on top of it")
        self.assertEqual(self.git(copy, "rev-parse", "main~1"), self.git(self.app, "rev-parse", "HEAD"))
        self.commit(self.app, "more.txt")
        subprocess.run([*SIA, "--home", str(self.home), "project", "remove", "my-app"], env=self.env, check=True, capture_output=True)
        code, out = self.start("start", str(self.app), answers=self.answered(TEST, CONNECT))
        self.assertEqual(code, runs.EXIT_OK, out)
        self.assertIn("SIA takes the newer commits of", out)
        self.assertEqual(self.git(copy, "rev-parse", "main~1"), self.git(self.app, "rev-parse", "HEAD"))

    def test_a_folder_whose_history_git_cannot_read_is_refused(self):
        self.start("start", str(self.app), answers=self.answered(*HOME, TEST, CONNECT))
        for name in ("two.txt", "three.txt"):
            self.commit(self.app, name)
        two = self.git(self.app, "rev-parse", "HEAD~1")
        (self.app / ".git/objects" / two[:2] / two[2:]).unlink()
        code, out = self.start("start", str(self.app))
        self.assertEqual(code, runs.EXIT_REFUSED, out)
        self.assertRegex(out, f"Nothing changed: .*Could not read {two}")

    def test_a_project_connected_before_sia_kept_their_folder_is_asked_for_it_once(self):
        self.start("start", str(self.app), answers=self.answered(*HOME, TEST, CONNECT))
        now = self.raw()
        before = json.loads(json.dumps(now))
        self.assertEqual(before["projects"]["my-app"].pop("folder"), str(self.app))
        (self.home / "kernel/config.json").write_text(json.dumps(before))
        for nobody in ("< /dev/null", "<&-"):
            p = subprocess.run(["sh", "-c", f'exec "$@" {nobody}', "sh", *SIA, "start", str(self.app)], env=self.env,
                               capture_output=True, text=True)
            self.assertEqual((p.returncode, self.raw()), (runs.EXIT_OK, before), p.stdout + p.stderr)
            self.assertIn("6. Your first Order", p.stdout, "it is not needed, so nothing stops where nobody can be asked")
            self.assertNotIn("Will do", p.stdout)
        subprocess.run([*SIA, *self.printed(p.stdout, "This does it")], env=self.env, check=True, capture_output=True)
        self.assertEqual(self.raw(), now)
        (self.home / "kernel/config.json").write_text(json.dumps(before))
        for answer, kept in (("n", before), ("y", now)):
            code, out = self.start("start", str(self.app), answers=[(OWN, answer)])
            self.assertEqual((code, self.raw()), (runs.EXIT_OK, kept), out)
            self.assertIn("Already on SIA, as my-app", out)
            self.assertNotIn("Connected as", out)
            self.assertIn("6. Your first Order", out, "either answer goes on")
            self.assertNotIn("Now SIA tries", out)
        self.assertNotIn(OWN, self.start("start", str(self.app))[1])

    def test_whether_a_folder_that_parted_from_the_copy_is_the_same_project_is_asked(self):
        theirs = self.person / "from one template/my app"
        self.git(self.person, "clone", "-q", str(self.app), str(theirs))
        self.commit(self.app, "ours.txt")
        self.start("start", str(self.app), answers=self.answered(*HOME, TEST, CONNECT))
        self.commit(theirs, "theirs.txt")
        before = self.raw()
        code, out = self.start("start", str(theirs), answers=[(SAME, "maybe"), ("Answer y or n", "n"), (NAME, "n")])
        self.assertEqual((code, self.raw()), (runs.EXIT_PAUSED, before), out)
        self.assertIn("SIA already has a project named my-app, and this folder starts from the same commits as that one", out)
        code, out = self.start("start", str(theirs), answers=[
            (SAME, "n"), (NAME, "my app"), (SAME, "n"), (NAME, "theirs"), *self.answered(TEST, CONNECT)])
        self.assertEqual((code, list(self.raw()["projects"])), (runs.EXIT_OK, ["my-app", "theirs"]), out)
        again = self.person / "another/my app"
        self.git(self.person, "clone", "-q", str(theirs), str(again))
        code, out = self.start("start", str(again), answers=[(SAME, "y"), (OWN, "y")])
        self.assertEqual((code, self.raw()["projects"]["my-app"]["folder"]), (runs.EXIT_OK, str(again)), out)
        self.assertIn("It had 1 commit that is not there any more", out)

    def test_a_name_that_a_github_project_has_is_asked_about_until_one_is_free(self):
        self.start("start", str(self.app), answers=self.answered(*HOME, TEST, CONNECT))
        theirs = {x: {"repo": f"someone/{x}", "branch": "main", "check": ["true"]} for x in ("my-app", "app")}
        (self.home / "kernel/config.json").write_text(json.dumps({**self.raw(), "projects": theirs}))
        code, out = self.start("start", str(self.app), answers=[
            (NAME, "app"), ("already registered for someone/app", "mine"), *self.answered(TEST, CONNECT)])
        self.assertEqual((code, list(self.raw()["projects"])), (runs.EXIT_OK, ["my-app", "app", "mine"]), out)

    def test_another_project_and_one_whose_name_is_taken(self):
        self.assertEqual(self.start("start", str(self.app), answers=self.answered(
            *HOME, TEST, CONNECT))[0], runs.EXIT_OK)
        subprocess.run([*SIA, "--home", str(self.home), "order", "add", "--project", "my-app", "--title", "x", "--body-file",
                        str(self.app / "app.py")], env=self.env, check=True, capture_output=True)
        other = self.project("other/site")
        code, out = self.start("start", str(other), answers=self.answered(TEST, CONNECT))
        self.assertEqual((code, list(self.raw()["projects"])), (runs.EXIT_OK, ["my-app", "site"]), out)
        self.assertIn("sia approve <the number it gave>", out, "Order #1 is taken")
        before = self.raw()
        (self.project("third/site") / "b.txt").write_text("b")
        self.git(self.person / "third/site", "add", "-A")
        self.git(self.person / "third/site", "commit", "-q", "--amend", "-m", "another project")
        code, out = self.start("start", "third/site", answers=[(NAME, "n")])
        self.assertEqual((code, self.raw()), (runs.EXIT_PAUSED, before), out)
        self.assertIn("looks like another project", out)
        code, out = self.start("start", "third/site", answers=[(NAME, "Third Site"), *self.answered(TEST, CONNECT)])
        self.assertEqual((code, list(self.raw()["projects"])), (runs.EXIT_OK, ["my-app", "site", "third-site"]), out)
        self.assertIn("sia order add --project third-site", out)
        self.assertIn("Already on SIA, as third-site", self.start("start", "third/site")[1])

    def test_a_folder_name_no_project_can_have_is_asked_about(self):
        folder = self.project("\u03b1\u03b2")
        code, out = self.start("start", str(folder), answers=[
            *self.answered(*HOME), (NAME, "\u03b1"), ("Use a to z", "accents"),
            (TEST, "false"), (CONNECT, "y")])
        self.assertEqual((code, list(self.raw()["projects"])), (runs.EXIT_OK, ["accents"]), out)
        change = self.printed(out, "another command")
        subprocess.run([*SIA, *(w.replace("<test command>", "true") for w in change)], env=self.env, check=True,
                       capture_output=True)
        self.assertEqual({x: y["check"] for x, y in self.raw()["projects"].items()}, {"accents": ["true"]})
        code, out = self.start("start", str(folder))  # connected, so its name is known
        self.assertEqual(code, runs.EXIT_OK, out)
        self.assertIn("Already on SIA, as accents", out)

    def test_a_home_whose_orders_are_on_github_takes_the_folder_too(self):
        self.start(answers=[*self.answered(*HOME), (FOLDER, "n")])
        raw = self.raw()
        (self.home / "kernel/config.json").write_text(json.dumps({**raw, "github": {"kind": "fake"}}))
        code, out = self.start("start", str(self.app), answers=self.answered(TEST, CONNECT))
        self.assertEqual((code, self.raw()["projects"]["my-app"]["repo"]), (runs.EXIT_OK, "local/my-app"), out)
        self.assertIn("sia approve my-app#1", out)

    def test_a_home_on_a_kernel_without_this_command_says_so(self):
        store = self.home / "kernel" / "kernels"
        for rel, text in (("old/kernel/supervisor.py", ""), ("old/bin/sia", "print('the old Kernel ran')"),
                          ("current.json", '{"current": "old"}'), ("../config.json", "{}")):
            (store / rel).parent.mkdir(parents=True, exist_ok=True)
            (store / rel).write_text(text)
        before = tree(self.home)
        code, out = self.start()
        self.assertEqual((code, tree(self.home)), (runs.EXIT_REFUSED, before), out)
        self.assertIn("older than `sia start`", out)
        (store / "old/kernel/start.py").write_text("")
        self.assertEqual(self.start()[1], "the old Kernel ran\n", "a home's own Kernel does its commands")


class AnotherAgent(Case):
    """--agent: Claude Code does the work, with a login in place of a model, or Antigravity, with a key for Google's one service."""
    AGENT = ("start", "--agent", "claude-code")

    def test_the_first_lines_say_how_to_choose_it_and_the_command_leads_to_a_connected_project(self):
        code, out = self.start("start", str(self.app), answers=[(WHERE, "n")])
        choose = re.search(r"^Cursor does the work\. To use another program instead, stop and run its line:\n  Claude Code \(Claude\): (.+)$",
                           out, re.M).group(1)
        words = shlex.split(choose)[2:]
        if sys.platform == "linux":
            code, out = self.start(*words, answers=self.answered(*SIGNED))
            self.assertEqual(code, runs.EXIT_FAILED, out)
            self.assertIn('Claude Code on Linux is experimental', out)
            self.opt_in(self.home)
            code, out = self.start(*self.to_go_on(out), answers=self.answered(TEST, CONNECT))
            self.assertEqual((code, self.asked(out)), (runs.EXIT_OK, [TEST, CONNECT]), out)
        else:
            code, out = self.start(*words, answers=self.answered(*SIGNED, TEST, CONNECT))
            self.assertEqual((code, self.asked(out)), (runs.EXIT_OK, [WHERE, MINUTES, TEST, CONNECT, DOLLARS, SIGN_IN, CODE]), out)
        raw = self.raw()
        self.assertEqual(raw["agent"], {"slots": [{"implementer": "claude-code", "reviewer": "claude-code"}]})
        self.assertEqual((raw["limits"], "cursor" in raw), ({"per_attempt_usd": 5, "per_attempt_minutes": 60}, False))
        self.assertEqual((self.home / "kernel/credentials/claude-oauth-token").read_text().strip(), TOKEN)
        self.assertEqual(self.service.asked, [])
        self.assertIn("60 minutes or $5", out)

    def test_antigravity_asks_for_the_way_to_google_a_model_and_a_key_and_no_address(self):
        model_service.install(self.person, "antigravity")
        _, out = self.start("start", str(self.app), answers=[(WHERE, "n")])
        words = shlex.split(re.search(r"^  Antigravity \(Gemini\): (.+)$", out, re.M).group(1))[2:]
        code, out = self.start(*words, GOOGLE=self.service.google, answers=[
            *self.answered(WHERE, MINUTES), ("HTTP proxy", ""), *self.answered(SECRET), (NAMED, ""), *self.answered(A_RUN, A_DAY),
            *(self.answered(TEST, CONNECT) if sys.platform != "linux" else ())])
        self.assertIn("  ok    Antigravity 1.6.6 at ", out)  # it says a number alone, and git and Cursor their names too
        self.assertIn("  Some machines reach generativelanguage.googleapis.com only through an HTTP proxy.", out)
        self.assertNotIn(SERVICE, out)
        if sys.platform == "linux":
            self.assertEqual((code, "Antigravity on Linux is experimental" in out), (runs.EXIT_FAILED, True), out)
            self.opt_in(self.home)
            code, out = self.start(*self.to_go_on(out), GOOGLE=self.service.google, answers=self.answered(TEST, CONNECT))
        self.assertEqual(code, runs.EXIT_OK, out)
        self.assertRegex(out, r"ok    all \d+ checks passed")
        raw = self.raw()
        self.assertEqual((raw["agent"], raw["antigravity"]["model"], raw["network"], "cursor" in raw),
                         ({"slots": [{"implementer": "antigravity", "reviewer": "antigravity"}]}, GEMINI, {"proxy": None}, False))
        self.assertEqual({model for model, _ in self.service.asked}, {GEMINI})
        self.assertGreater(len(self.service.asked), 1, "the program itself asked too")

    def test_in_a_home_that_is_there_the_program_named_takes_over_once_it_was_tried_and_back(self):
        self.start("start", str(self.app), answers=self.answered(*HOME, TEST, CONNECT))
        model_service.install(self.person, "antigravity")
        if sys.platform == "linux":
            self.opt_in(self.home, "antigravity")
        was = self.raw()
        login = [*self.answered(SECRET), (NAMED, ""), *self.answered(A_RUN, A_DAY)]
        code, out = self.start("start", "--agent", "antigravity", GOOGLE=self.service.google, answers=[*login, (TAKES_OVER, "n")])
        self.assertEqual((code, self.raw()), (runs.EXIT_PAUSED, {**was, "antigravity": self.raw()["antigravity"]}), out)
        self.assertIn("  Cursor does the work in it. Antigravity is tried first, and you are asked before it takes over.\n", out)
        self.assertIn("\nCursor does the work, as before.\n", out)
        self.assertNotIn("does no work in this home yet", out)
        code, out = self.start(*self.to_go_on(out), GOOGLE=self.service.google, answers=[(TAKES_OVER, "y")])
        now = self.raw()
        self.assertEqual((code, now["agent"]), (runs.EXIT_OK, {"slots": [{"implementer": "antigravity", "reviewer": "antigravity"}]}), out)
        self.assertEqual({**now, "agent": was["agent"]}, {**was, "antigravity": now["antigravity"]})
        self.assertIn(f"  Cursor does the work now. Antigravity can take over, with {GEMINI}.\n", out)
        self.assertRegex(out, r"  Antigravity does all the work now\..*\n  To change back:\n.* start --agent cursor\n$")
        for words, asks in (([*self.printed(out, "  To change back"), str(self.project("one more"))], [(TAKES_OVER, "y"), *self.answered(TEST, CONNECT)]),
                            (["start", "--agent", "cursor"], [])):
            code, out = self.start(*words, answers=asks)
            self.assertEqual((code, self.raw()["agent"], "Cursor does the work in it." in out), (runs.EXIT_OK, was["agent"], not asks), out)
        self.assertEqual([*self.raw()["projects"]], ["my-app", "one-more"], "a folder that they name is connected all the same")

    def test_the_program_of_before_that_cannot_work_any_more_does_not_stand_in_the_way(self):
        """For most people that is why they change."""
        self.start("start", str(self.app), answers=self.answered(*HOME, TEST, CONNECT))
        model_service.install(self.person, "antigravity")
        self.opt_in(self.home, "antigravity")
        config, own = self.home / "kernel/config.json", self.raw().pop("cursor")
        config.write_text(json.dumps({x: v for x, v in self.raw().items() if x != "cursor"}))
        code, out = self.start("start", "--agent", "antigravity", GOOGLE=self.service.google, answers=[
            *self.answered(SECRET), (NAMED, ""), *self.answered(A_RUN, A_DAY), (TAKES_OVER, "n")])
        self.assertEqual(code, runs.EXIT_PAUSED, out)
        config.write_text(json.dumps({**self.raw(), "cursor": own}))
        file = self.home / "kernel/state/attempts/a-0001.json"
        file.parent.mkdir(parents=True, exist_ok=True)
        cursor, gemini = ({"implementer": x, "reviewer": x} for x in ("cursor", "antigravity"))
        file.write_text(json.dumps({"id": "a-0001", "number": 1, "status": "stopped", "programs": cursor, "project": {"name": "my-app"},
                                    "item": {"number": 1}, "calls": [], "history": []}))
        self.service.closed = {MODEL: (429, {"error": {"message": "no credit left"}})}
        note = r"note  Cursor cannot work: .*no credit left\. New work does not need it: its seat stands behind the others\n"
        code, out = self.start("start", "--agent", "antigravity", GOOGLE=self.service.google, answers=[(TAKES_OVER, "y")])
        self.assertEqual((code, self.raw()["agent"]["slots"]), (runs.EXIT_OK, [gemini, cursor]), out)
        self.assertRegex(out, note)
        code, out = self.start("doctor", GOOGLE=self.service.google)
        self.assertEqual(code, runs.EXIT_OK, out)
        self.assertRegex(out, note)
        self.service.closed = {GEMINI: self.service.closed[MODEL]}
        code, out = self.start("doctor", GOOGLE=self.service.google)
        self.assertEqual((code, "FAIL  Antigravity cannot work: " in out), (runs.EXIT_FAILED, True), out)
        self.assertIn("ok    Cursor reaches its model and answers in the sandbox\n", out)

    def test_nothing_changes_before_all_the_checks_pass_with_the_program_that_they_named(self):
        self.start("start", str(self.app), answers=self.answered(*HOME, TEST, CONNECT))
        elsewhere, config, to_gemini = self.person / "tools of mine" / "agy", self.home / "kernel/config.json", ("start", "--agent", "antigravity")
        model_service.install(self.person, "antigravity")
        elsewhere.parent.mkdir()
        (self.person / ".local/bin/agy").rename(elsewhere)
        code, out = self.start(*to_gemini, GOOGLE=self.service.google)
        self.assertEqual((code, self.raw()["agent"]["slots"][0]["implementer"]), (runs.EXIT_REFUSED, "cursor"), out)
        self.assertRegex(out, r'FAIL  Antigravity is not installed(.|\n)*"tools": \{"antigravity": "/absolute/path"\}')
        config.write_text(json.dumps({**self.raw(), "tools": {"antigravity": str(elsewhere)}}))
        self.opt_in(self.home, "antigravity")
        code, out = self.start(*to_gemini, GOOGLE=self.service.google, answers=[
            *self.answered(SECRET), (NAMED, ""), *self.answered(A_RUN, A_DAY), (TAKES_OVER, "n")])
        self.assertEqual(code, runs.EXIT_PAUSED, out)
        was = self.raw()
        self.service.closed = {GEMINI: (503, {"error": {"code": 503, "message": "overloaded", "status": "UNAVAILABLE"}})}
        code, out = self.start(*to_gemini, GOOGLE=self.service.google)
        self.assertEqual((code, self.raw()), (runs.EXIT_FAILED, was), out)
        self.assertRegex(out, r"This has to be fixed first:\n  FAIL  Antigravity cannot work: .*overloaded")
        config.write_text(json.dumps({**was, "projects": {"UPPER": 3}, "network": {"proxy": "http://127.0.0.1:9"}}))
        code, out = self.start(*to_gemini, GOOGLE=self.service.google)
        self.assertEqual((code, out.split("fixed first:")[1].count("FAIL"), "lists them all" in out), (runs.EXIT_FAILED, 2, False), out)
        elsewhere.rename(self.person / ".local/bin/agy")
        config.write_text("{")
        code, out = self.start(*to_gemini, GOOGLE=self.service.google)
        self.assertEqual((code, config.read_text()), (runs.EXIT_REFUSED, "{"), out)
        self.assertRegex(out, r"The Kernel config cannot be read \(.*config\.json\. Correct it first\.")
        self.assertEqual(self.to_go_on(out)[-2:], ["--agent", "antigravity"], out)

    def test_claude_code_takes_over_with_a_login_and_a_limit_in_dollars_that_the_person_gives(self):
        self.start("start", str(self.app), answers=self.answered(*HOME, TEST, CONNECT))
        self.opt_in(self.home, "claude-code")
        code, out = self.start(*self.AGENT, answers=[*self.answered(SIGN_IN, CODE), (DOLLARS, "7"), (TAKES_OVER, "y")])
        self.assertEqual((code, self.raw()["limits"]), (runs.EXIT_OK, {"per_attempt_usd": 7, "per_attempt_minutes": 60}), out)
        self.assertEqual(self.raw()["agent"], {"slots": [{"implementer": "claude-code", "reviewer": "claude-code"}]})
        self.start("start", "--agent", "cursor", answers=[(TAKES_OVER, "y")])
        code, out = self.start(*self.AGENT, answers=[("(Enter keeps 7)", ""), (TAKES_OVER, "y")])
        self.assertEqual((code, self.raw()["limits"]["per_attempt_usd"]), (runs.EXIT_OK, 7), out)

    def test_a_run_that_is_not_over_keeps_a_seat_of_its_program_and_waits_where_none_can_be_added(self):
        self.start("start", str(self.app), answers=self.answered(*HOME, TEST, CONNECT))
        model_service.install(self.person, "antigravity")
        self.opt_in(self.home, "antigravity")
        cursor, gemini = ({"implementer": x, "reviewer": x} for x in ("cursor", "antigravity"))
        run = {"id": "a-0001", "number": 1, "status": "stopped", "programs": cursor, "project": {"name": "my-app"}, "item": {"number": 1},
               "calls": [], "history": []}
        file = self.home / "kernel/state/attempts/a-0001.json"
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(json.dumps(run))
        config, to_gemini = self.home / "kernel/config.json", ("start", "--agent", "antigravity")
        was = {**self.raw(), "agent": {"slots": [{**cursor, "agency": "my-app"}, cursor]}, "parallel_attempts": 2}
        config.write_text(json.dumps(was))
        code, out = self.start(*to_gemini, GOOGLE=self.service.google)
        self.assertEqual((code, self.raw()), (runs.EXIT_REFUSED, was), out)
        self.assertIn("need the seats of the program that they began with. These are a-0001.", out)
        config.write_text(json.dumps({**was, "agent": {"slots": [cursor]}}))
        code, out = self.start(*to_gemini, GOOGLE=self.service.google, answers=[
            *self.answered(SECRET), (NAMED, ""), *self.answered(A_RUN, A_DAY), (TAKES_OVER, "y")])
        self.assertEqual((code, self.raw()["agent"]["slots"]), (runs.EXIT_OK, [gemini, gemini, cursor]), out)
        self.assertIn("Runs that began before end as they began: a-0001.", out)
        file.write_text(json.dumps({**run, "status": "failed"}))
        code, out = self.start(*to_gemini, GOOGLE=self.service.google, answers=[(TAKES_OVER, "y")])
        self.assertEqual((code, self.raw()["agent"]["slots"]), (runs.EXIT_OK, [gemini, gemini]), out)
        self.assertIn("  Antigravity and Cursor do the work now.", out)

    def test_it_is_named_until_the_home_is_there_and_the_home_keeps_its_own_agent(self):
        code, out = self.start(*self.AGENT, answers=[(WHERE, ""), (MINUTES, "60"), (DOLLARS, "n")])
        self.assertEqual(self.to_go_on(out)[-3:], list(self.AGENT))
        self.assertEqual(self.printed(out, "by itself"), ["init", str(self.home), "--agent", "claude-code", "--minutes", "N",
                                                          "--usd", "N"])
        code, out = self.start(*self.to_go_on(out), answers=[*self.answered(MINUTES, DOLLARS), (SIGN_IN, "n")])
        self.assertEqual(self.to_go_on(out)[-1], "start")
        code, out = self.start(*self.to_go_on(out), answers=[(SIGN_IN, "y"), (CODE, "\x03")])
        self.assertEqual(code, runs.EXIT_PAUSED, out)
        self.assertIn("No token received", out)
        self.assertFalse((self.home / "kernel/credentials").exists())
        self.opt_in(self.home)
        was = self.raw()
        code, out = self.start("start", "--agent", "cursor", answers=[(SERVICE, "n")])
        self.assertEqual((code, self.raw(), self.to_go_on(out)[-3:]), (runs.EXIT_PAUSED, was, ["start", "--agent", "cursor"]), out)
        code, out = self.start(answers=self.answered(SIGN_IN, CODE), CHECK_SAYS="it cannot log in")
        self.assertRegex(out, r"FAIL  Claude Code cannot work: it cannot log in\n        fix: .*claude-login")


class TakingOver(Case):
    """The change itself: what is said before the question, and what is written after a yes, whatever happened while the person read."""
    CURSOR, GEMINI, CLAUDE, MIXED = (dict(zip(("implementer", "reviewer"), pair)) for pair in (
        ("cursor",) * 2, ("antigravity",) * 2, ("claude-code",) * 2, ("codex", "claude-code")))
    REFUSED = "Antigravity cannot take over yet. Runs that are not over need "

    def setUp(self) -> None:
        super().setUp()
        self.config = doctor.make_home(self.home, None, 60, None, "cursor")
        own = {"key_file": "/k", "model": "m", "limits": dict.fromkeys(("per_call", "per_run", "per_day"), 1)}
        self.had = {**self.raw(), "cursor": {**own, "base_url": "https://a.invalid/v1"},
                    "antigravity": {**own, "base_url": "https://generativelanguage.googleapis.com", "model": GEMINI}}

    def has(self, *slots: dict, **more) -> dict:
        """The home's settings: Cursor's and Gemini's, these seats, and more."""
        self.config.write_text(json.dumps(raw := {**self.had, "agent": {"slots": list(slots)}, **more}))
        return raw

    def a_run(self, number: int, status: str = "stopped", **more) -> None:
        file = self.home / f"kernel/state/attempts/a-{number:04}.json"
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(json.dumps({"id": file.stem, "number": number, "status": status, "calls": [], "history": [], **more}))

    def take_over(self, meanwhile=lambda: None, at_the_write=lambda: None, cannot=None, program="antigravity") -> str:
        """What is said. meanwhile, at_the_write: what happens while the person reads the question, and once their yes is being written.
        cannot: why Cursor cannot start. program: the one that the person named."""
        said, checked = [], start.config.check
        with mock.patch.object(start, "say", lambda *lines: said.extend(lines)), \
                mock.patch.object(start, "agree", lambda *a: meanwhile()), \
                mock.patch.object(start.config, "check", lambda *a: (at_the_write(), checked(*a))[1]), \
                mock.patch.object(start.Guide, "dollars", lambda *a: 5), \
                mock.patch.object(agents.ClaudeCodeAdapter, "unready", lambda *a: None), \
                mock.patch.object(agents.CursorAdapter, "unready", lambda *a: cannot):
            start.Guide(str(self.home), None, program).take_over()
        return "\n".join(said)

    def refused(self, words: str, **how) -> None:
        was = self.config.read_text()
        with self.assertRaises(start.Stopped) as e:
            self.take_over(**how)
        self.assertEqual((e.exception.code, words in "\n".join(e.exception.lines), self.config.read_text()), (runs.EXIT_REFUSED, True, was),
                         e.exception.lines)

    def test_a_run_that_begins_meanwhile_keeps_a_seat_too_or_the_change_waits(self):
        for programs in ({"programs": self.CURSOR}, {}):  # without: its supervisor is still to write down what it read here
            with self.subTest(programs):
                self.has(self.CURSOR)
                self.take_over(lambda: self.a_run(1, "running", **programs))
                self.assertEqual(self.raw()["agent"]["slots"], [self.GEMINI, self.CURSOR])
                self.a_run(1, "failed")
                self.has(self.CURSOR)
                self.take_over(at_the_write=lambda: self.a_run(1, "running", **programs))
                self.assertEqual(self.raw()["agent"]["slots"], [self.GEMINI, self.CURSOR])
                self.a_run(1, "failed")
                self.has({**self.CURSOR, "agency": "front"}, self.CURSOR, parallel_attempts=2)
                self.refused(self.REFUSED + "the seats of the program that they began with. These are a-0001.",
                             meanwhile=lambda: self.a_run(1, "running", **programs))
                self.a_run(1, "failed")

    def test_only_runs_that_are_not_over_and_began_with_another_program_count(self):
        front = {"agency": "front"}
        self.has({**self.CURSOR, **front}, self.CURSOR, parallel_attempts=2)
        self.a_run(1, "failed", programs=self.CURSOR, seat_holder={"worker": processes.name({}, "pid", os.getpid())})  # and closes its Order
        self.a_run(2, programs=self.GEMINI)
        self.assertNotIn("began before", self.take_over())
        self.assertEqual(self.raw()["agent"]["slots"], [{**self.GEMINI, **front}, self.GEMINI])

    def test_a_seat_is_not_kept_for_a_program_that_cannot_start_as_sia_would_stand_still(self):
        self.has(self.CURSOR)
        gone = agents.Unready("Cursor is not installed.")
        self.assertIn("To change back:", self.take_over(cannot=gone))
        self.has(self.CURSOR)
        self.a_run(1, programs=self.CURSOR)
        self.refused(self.REFUSED + "Cursor, which cannot start: Cursor is not installed. These are a-0001.\n`sia status` says how they stand, "
                     "and `sia abandon <number>` gives one up.", cannot=gone)

    def test_a_run_that_needs_a_login_that_sia_has_not_is_named(self):
        """Its seat would make the login of that program a step of this change, each time."""
        self.has(self.CLAUDE)
        self.a_run(1, programs=self.CLAUDE)
        self.refused(self.REFUSED + "Claude Code, for which SIA has no login. These are a-0001.")
        token = claude_login.token_file(self.home / "kernel")
        token.parent.mkdir()
        token.write_text(TOKEN)
        self.assertIn("Runs that began before end as they began: a-0001.", self.take_over())
        self.assertEqual(self.raw()["agent"]["slots"], [self.GEMINI, self.CLAUDE])

    def test_a_run_whose_program_no_seat_names_does_not_count(self):
        """Somebody changed the seats by hand, and it cannot go on now either."""
        self.has(self.CLAUDE)
        self.a_run(1, programs=self.CURSOR)
        self.assertNotIn("began before", self.take_over(cannot=agents.Unready("Cursor is not installed.")))
        self.assertEqual(self.raw()["agent"]["slots"], [self.GEMINI])

    def test_settings_that_somebody_made_wrong_meanwhile_stay_as_they_are_and_are_not_called_changed(self):
        self.has(self.CURSOR)
        was = json.dumps({**self.raw(), "parallel_attempts": "2"})
        with self.assertRaises(start.Stopped) as e:
            self.take_over(lambda: self.config.write_text(was))
        self.assertIn("Cursor does the work, as before. ", e.exception.lines[0])
        self.assertEqual(json.loads(self.config.read_text()), json.loads(was))

    def test_seats_that_no_command_brings_back_are_shown_before_the_question(self):
        front = {"agency": "front"}
        for slots in ([self.MIXED], [dict.fromkeys(self.MIXED, "codex")], [{"implementer": "cursor", "reviewer": "antigravity"}],
                      [self.CURSOR, self.GEMINI], [{**self.MIXED, **front}, self.MIXED]):
            self.has(*slots, parallel_attempts=len(slots))
            shown = []
            with mock.patch.object(start, "say", lambda *lines: shown.extend(lines)), mock.patch.object(start, "agree", side_effect=KeyboardInterrupt):
                with self.assertRaises(KeyboardInterrupt):
                    start.Guide(str(self.home), None, "antigravity").take_over()
            self.assertIn(json.dumps(slots), "\n".join(shown))
            self.assertNotIn("To change back", self.take_over())
        for places, *slots in ((1, self.CURSOR), (1, self.GEMINI, self.CURSOR), (1, self.CURSOR, self.GEMINI),
                               (2, {**self.CURSOR, **front}, self.CURSOR)):
            self.has(*slots, parallel_attempts=places)
            said = self.take_over()
            self.assertRegex(said, r"To change back:\n .* start --agent cursor$")
            self.assertEqual(f"it again: {json.dumps(slots)}" in said, len(slots) > places, said)

    def test_it_says_when_the_keeper_goes_over_too(self):
        for keeper, told in (({"mode": "on"}, True), ({"mode": "off"}, False)):
            self.has(self.CLAUDE, keeper=keeper)
            self.assertEqual(f"The keeper, which judges Orders for you, then asks {GEMINI} too." in self.take_over(), told)
            self.assertEqual("models" in self.raw()["antigravity"], told)
        own = {**self.had["cursor"], "models": {"keeper": "k"}}
        for program, who in (("claude-code", "Claude Code"), ("antigravity", GEMINI)):
            self.has(self.CURSOR, keeper={"mode": "on"}, cursor=own)
            self.assertIn(f"The keeper, which judges Orders for you, then asks {who} too.", self.take_over(program=program))
        self.has(self.GEMINI, self.CURSOR, keeper={"mode": "on"}, antigravity={**self.had["antigravity"], "models": {"keeper": GEMINI}})
        self.assertNotIn("The keeper", self.take_over(), "it asks Gemini already")


if __name__ == "__main__":
    unittest.main()
