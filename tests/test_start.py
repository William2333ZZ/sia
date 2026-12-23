"""`sia start`: a stranger answers its questions and has their own project on SIA; stopped anywhere, the command it
prints carries on from there; an existing home, their folder and their logins stay as they were.

It runs as a person runs it, in a terminal of its own (tests/at_terminal.py), with a new HOME whose path has a space
and letters outside ASCII.
Stand-ins, never the real thing: a `claude` that prints a made-up token for `setup-token`, a gh account, and, for
doctor's live login check, the words in CHECK_SAYS ("" passes). The first Order runs on the fake agent.

python3 -m unittest tests.test_start -v
"""

from __future__ import annotations

import json
import os
import re
import shlex
import signal
import subprocess
import sys
import tempfile
import tracemalloc
import unittest
from pathlib import Path

from kernel import demo, doctor, runs, sandbox_run
from kernel.supervisor import Kernel
from tests import at_terminal

REPO = Path(__file__).resolve().parent.parent
TOKEN = "sk-ant-oat01-" + "a-made-up-token-" * 3
# bin/sia, with the sandbox taking a script in a temp folder for an installed program, no call to a model and none to gh.
SIA = (sys.executable, "-c", f"""import os, sys; sys.path.insert(0, {str(REPO)!r})
from kernel import cli, github_channel, launcher, login_check
github_channel.gh_account = lambda: (launcher.Found("gh", "gh", "/usr/bin/true", ()), "someone", "")
launcher.unreadable_in_sandbox = lambda found: ""
login_check.check = lambda k, program, root=None: os.environ.get("CHECK_SAYS", "")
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
WHERE, MINUTES, DOLLARS, SIGN_IN, CODE = "Where?", "Minutes", "Dollars", "Sign in now?", "paste the code"
FOLDER, NAME, TEST, CONNECT = "Which folder?", "A short name", "Which command", "Connect it?"
SAME = "Is it the same project?"
QUESTIONS = (WHERE, MINUTES, DOLLARS, SIGN_IN, CODE, FOLDER, TEST, CONNECT)


def tree(root: Path) -> dict[str, bytes]:
    return {str(p.relative_to(root)): (p.read_bytes() if p.is_file() else b"") for p in sorted(root.rglob("*"))}


class Case(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.person = Path(os.path.realpath(tmp.name)) / "some on\u00e9 \u5bb6"  # as in every command it prints and every sandbox
        self.home = self.person / "sia-home"
        self.claude = self.person / ".local" / "bin" / "claude"
        self.claude.parent.mkdir(parents=True)
        self.claude.write_text(CLAUDE)
        self.claude.chmod(0o755)
        self.app = self.project("my code/my app")
        self.env = {"HOME": str(self.person), "PATH": os.environ["PATH"], "LANG": "en_US.UTF-8",
                    "TMPDIR": os.environ.get("TMPDIR", "/tmp"), "GIT_CONFIG_NOSYSTEM": "1"}
        self.usual = {WHERE: "", MINUTES: "60", DOLLARS: "5", SIGN_IN: "y", CODE: "1234", FOLDER: str(self.app),
                      TEST: f"{shlex.quote(sys.executable)} -m unittest", CONNECT: "y"}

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
        return code, out

    def answered(self, *questions: str) -> list[tuple[str, str]]:
        """These questions with their usual answers."""
        return [(q, self.usual[q]) for q in questions]

    def asked(self, out: str) -> list[str]:
        return [q for q in QUESTIONS if q in out]

    def printed(self, out: str, after: str) -> list[str]:
        """The words after `bin/sia` in the command it prints under that line."""
        python, entry, *words = shlex.split(re.search(f"{after}:\n  (.+)", out).group(1))
        self.assertEqual((entry, os.path.basename(python)[:6]), (str(REPO / "bin" / "sia"), "python"))
        return words

    def to_go_on(self, out: str) -> list[str]:
        return self.printed(out, "To go on")

    def raw(self, home: Path | None = None) -> dict:
        return json.loads(((home or self.home) / "kernel" / "config.json").read_text())

    def events(self) -> list[str]:
        return [json.loads(x)["event"] for x in (self.home / "kernel/records/events.jsonl").read_text().splitlines()]


class FromNothing(Case):
    def test_the_answers_lead_to_a_connected_project_and_the_commands_it_prints_to_a_merged_change(self):
        theirs, claude = tree(self.app), self.claude.read_bytes()
        by_hand = self.person / "by hand"
        subprocess.run([*SIA, "init", str(by_hand), "--usd", "5", "--minutes", "60"], env=self.env, check=True,
                       capture_output=True)
        self.usual[FOLDER] = str(self.app).replace(" ", "\\ ")  # as the terminal writes a folder dragged into it
        code, out = self.start(answers=self.answered(*QUESTIONS))
        self.assertEqual((code, self.asked(out)), (runs.EXIT_OK, list(QUESTIONS)), out)

        raw = self.raw()
        self.assertEqual(raw.pop("projects")["my-app"]["check"], [sys.executable, "-m", "unittest"])
        self.assertEqual(raw, self.raw(by_hand), "the home is the one `sia init` makes, with nothing turned on")
        self.assertEqual((self.home / "kernel/credentials/claude-oauth-token").read_text().strip(), TOKEN)
        self.assertEqual((tree(self.app), self.claude.read_bytes()), (theirs, claude))
        self.assertEqual(self.events(), ["project_onboarded"], "no Order was filed, approved or run")

        self.assertIn("ok    it passed", out)
        self.assertEqual(sorted(x.name for x in (self.home / "run").iterdir()), [], "the try left something behind")

        self.commit(self.app, "theirs.txt")  # while SIA works, they go on too
        *commands, watch = [x[4:] for x in out.split("6. Your first Order")[1].splitlines() if x.startswith("    ")]
        self.assertTrue(watch.endswith(f"--home {shlex.quote(str(self.home))} open"), watch)  # tests.test_open runs it: it stays up until Ctrl-C
        raw = self.raw()
        (self.home / "kernel/config.json").write_text(json.dumps({**raw, "agent": {**demo.AGENT, "adapter": "fake"}}))
        (self.person / "order.md").write_text(demo.ORDER)
        ran = subprocess.run(["bash", "-e", "-c", "shopt -s expand_aliases\n" + "\n".join(commands)], cwd=self.person,
                             env=self.env, capture_output=True, text=True, timeout=120)
        self.assertEqual(ran.returncode, 0, "\n".join(commands) + ran.stdout + ran.stderr)
        said = subprocess.run([sys.executable, "app.py", "--version"], cwd=self.app, capture_output=True, text=True)
        self.assertEqual(said.stdout, "1.0\n", ran.stdout)
        self.assertTrue((self.app / "theirs.txt").is_file())

    def test_an_answer_that_cannot_work_is_asked_again_with_the_reason(self):
        (self.person / "notes").mkdir()
        (self.person / "notes" / "a.txt").write_text("theirs")
        half = self.person / "half"
        (half / "kernel" / "records").mkdir(parents=True)
        before = tree(self.person)
        code, out = self.start(answers=[
            (WHERE, str(self.person / "notes")), ("holds something else", str(half)),
            ("kernel/config.json. If it was a home, put that file back", "y"), ("Write a folder, or press Enter", ""),
            (MINUTES, ""), ("is not a number", "0"), ("must be more than 0", "60"),
            (DOLLARS, ""), ("is not a number", "lots"), ("'lots' is not a number", "5"),
            *self.answered(SIGN_IN, CODE),
            (FOLDER, "nowhere"), ("There is no folder", str(self.person / "notes")),
            ("git init", ""), ("Write the folder's path", str(self.app)),
            (TEST, "python3 -m unittest && make lint"), ("so && would not work", "python3 -m unittest; echo ok"),
            ("so ; would not work", "make test 2>&1"), ("so > would not work", "python3 -m unittest $ARGS"),
            ("so $ would not work", "ls *.py"), ("so * would not work", "FOO=1 python3 -m unittest"),
            ("write it as: env FOO=1 python3 -m unittest", "nosuchprogram --x"), ("finds no program nosuchprogram", "y"),
            ("finds no program y", "./gone.sh"), ("finds no program ./gone.sh", "python3 -m 'unittest"),
            ("No closing quotation", "sh -c 'python3 -m unittest; exit 0'"), (CONNECT, "maybe"), ("Answer y or n.", "y")])
        self.assertEqual(code, runs.EXIT_OK, out)
        self.assertEqual(self.raw()["limits"], {"per_attempt_usd": 5, "per_attempt_minutes": 60})
        self.assertEqual(self.raw()["projects"]["my-app"]["check"], ["sh", "-c", "python3 -m unittest; exit 0"])
        self.assertEqual({k: v for k, v in tree(self.person).items() if not k.startswith("sia-home")}, before)

    def test_no_home_is_made_where_git_would_pick_up_its_login(self):
        clone = self.project("sia")
        inside = self.app / ".sia"
        code, out = self.start("--home", str(inside), "start", str(self.app), answers=[
            (f"is inside the git repository {self.app}", str(clone / "sia-home")),
            (f"is inside the git repository {clone}", str(self.home)), *self.answered(MINUTES, DOLLARS, SIGN_IN, CODE),
            (TEST, "n")])
        self.assertEqual(code, runs.EXIT_PAUSED, out)
        self.assertTrue((self.home / "kernel/credentials/claude-oauth-token").is_file())
        self.assertEqual([self.git(x, "status", "--short", "--ignored") for x in (self.app, clone)], ["", ""])

    def test_a_test_command_that_fails_in_the_sandbox_is_told_and_does_not_stop_it(self):
        (self.app / "run.sh").write_text("#!/bin/sh\necho 'no node_modules here' >&2\nexit 3\n")
        (self.app / "run.sh").chmod(0o755)
        self.git(self.app, "add", "-A")
        self.git(self.app, "commit", "-q", "-m", "a test command")
        code, out = self.start("start", str(self.app), answers=[
            *self.answered(WHERE, MINUTES, DOLLARS, SIGN_IN, CODE), (TEST, "./run.sh"), (CONNECT, "y")])
        self.assertEqual((code, list(self.raw()["projects"])), (runs.EXIT_OK, ["my-app"]), out)
        self.assertRegex(out, r"note  it did not pass: exit code 3\. Its last lines:\n    no node_modules here\n")
        change = self.printed(out, "another command")
        subprocess.run([*SIA, *(w.replace("<test command>", "python3 -m unittest") for w in change)], env=self.env,
                       check=True, capture_output=True)
        self.assertEqual(self.raw()["projects"]["my-app"]["check"], ["python3", "-m", "unittest"])

    def test_a_test_command_is_judged_as_a_run_judges_it_and_its_output_takes_no_room(self):
        k = Kernel(doctor.make_home(self.home, 5, 60, None).parent.parent)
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
            *self.answered(WHERE, MINUTES, DOLLARS, SIGN_IN, CODE), (TEST, "sleep 77"), (CONNECT, "y"),
            ("Ctrl-C ends only this try", "\x03")])
        self.assertEqual(code, runs.EXIT_OK, out)
        self.assertIn("note  you stopped it", out)
        self.assertIn("another command", out)
        self.assertEqual(list((self.home / "run").glob("*")), [])

    def test_it_asks_for_a_proxy_only_when_the_shell_sets_one_and_never_shows_that_one(self):
        code, out = self.start(answers=[*self.answered(WHERE, MINUTES, DOLLARS), ("HTTP proxy", "socks5://x:1"),
                                        ("A SOCKS proxy does not work", "http://127.0.0.1:1"), (SIGN_IN, "n")],
                               HTTPS_PROXY="http://someone:hunter2@127.0.0.1:1")
        self.assertEqual((code, self.raw()["network"]), (runs.EXIT_PAUSED, {"proxy": "http://127.0.0.1:1"}), out)
        self.assertNotIn("hunter2", out)


class CarryingOn(Case):
    def test_a_no_at_each_question_changes_nothing_and_the_command_it_prints_goes_on_from_there(self):
        words, done = ["start"], ()
        named, made = (WHERE,), (WHERE, MINUTES, DOLLARS)
        signed = (*made, SIGN_IN, CODE)
        settled = {WHERE: (), MINUTES: named, DOLLARS: named, SIGN_IN: made, FOLDER: signed,  # by the run that got a no there
                   TEST: (*signed, FOLDER), CONNECT: (*signed, FOLDER)}
        for question in (q for q in QUESTIONS if q != CODE):
            with self.subTest(no_at=question):
                before = tree(self.home)
                usual = self.answered(*[q for q in QUESTIONS[:QUESTIONS.index(question)] if q not in done])
                code, out = self.start(*words, answers=[*usual, (question, "n")])
                self.assertEqual(code, runs.EXIT_PAUSED, out)
                self.assertEqual(self.asked(out), [q for q, _ in usual] + [question])
                words = self.to_go_on(out)
                if question == SIGN_IN:  # the caps were the last answer the home waited for
                    self.assertEqual(list(tree(self.home)), ["kernel", "kernel/config.json"])
                elif question == FOLDER:
                    self.assertTrue((self.home / "kernel/credentials/claude-oauth-token").is_file())
                else:
                    self.assertEqual((tree(self.home), self.home.exists()), (before, bool(before)))
                done = settled[question]
        code, out = self.start(*words, answers=self.answered(TEST, CONNECT))
        self.assertEqual((code, self.asked(out)), (runs.EXIT_OK, [TEST, CONNECT]), out)

        before = self.raw()
        for argv in (words, ["start"]):  # all done: nothing to ask, so it needs no terminal either
            p = subprocess.run([*SIA, *argv], env=self.env, stdin=subprocess.DEVNULL, capture_output=True, text=True)
            self.assertEqual((p.returncode, self.asked(p.stdout)), (runs.EXIT_OK, []), p.stdout + p.stderr)
            self.assertIn("sia order add --project my-app", p.stdout)
        self.assertEqual(self.raw(), before)

    def test_without_a_terminal_it_does_nothing_that_needs_an_answer(self):
        for step in ("a home", "the login", "the project"):
            with self.subTest(missing=step):
                before = tree(self.home)
                p = subprocess.run([*SIA, "start", str(self.app)], env=self.env, stdin=subprocess.DEVNULL,
                                   capture_output=True, text=True)
                self.assertEqual(p.returncode, runs.EXIT_PAUSED, p.stdout + p.stderr)
                self.assertIn("here is no terminal to ask in", p.stdout)
                self.assertEqual((tree(self.home), self.home.exists()), (before, bool(before)))
                self.assertEqual(self.to_go_on(p.stdout)[-2:], ["start", str(self.app)])
                alone = self.printed(p.stdout, "by itself")
            if step == "a home":
                self.assertEqual(alone, ["init", str(self.home), "--usd", "N", "--minutes", "N"])
                subprocess.run([*SIA, *(w.replace("N", "7") for w in alone)], env=self.env, check=True, capture_output=True)
            elif step == "the login":
                code, out = self.start(*alone, answers=self.answered(CODE))
                self.assertEqual(code, runs.EXIT_OK, out)
            else:
                self.assertEqual(alone, ["--home", str(self.home), "project", "onboard", str(self.app), "--check",
                                         "<test command>"])

    def test_ctrl_c_stops_it_and_it_goes_on_later(self):
        self.addCleanup(signal.signal, signal.SIGINT, signal.signal(signal.SIGINT, signal.SIG_IGN))  # as under nohup
        code, out = self.start(answers=[*self.answered(WHERE, MINUTES, DOLLARS), (SIGN_IN, "\x03")])
        self.assertEqual(code, runs.EXIT_PAUSED, out)
        code, out = self.start(*self.to_go_on(out), answers=[(SIGN_IN, "y"), (CODE, "\x03")])
        self.assertEqual(code, runs.EXIT_PAUSED, out)
        self.assertIn("No token received", out)
        self.assertFalse((self.home / "kernel/credentials").exists())
        code, out = self.start(*self.to_go_on(out), answers=self.answered(SIGN_IN, CODE, FOLDER, TEST, CONNECT))
        self.assertEqual((code, self.asked(out)), (runs.EXIT_OK, [SIGN_IN, CODE, FOLDER, TEST, CONNECT]), out)


class WhatIsMissing(Case):
    def test_a_machine_that_cannot_run_sia_hears_the_fix_before_any_question(self):
        before = tree(self.person)
        code, out = self.start(NO_SANDBOX="1")
        self.assertEqual((code, self.asked(out)), (runs.EXIT_REFUSED, []), out)
        self.assertIn("FAIL  sandbox: no sandbox here\n        fix: ", out)
        self.assertEqual(tree(self.person), before)
        self.claude.unlink()
        code, out = self.start(PATH=":".join(d for d in self.env["PATH"].split(":") if not (Path(d) / "claude").exists()))
        self.assertEqual((code, self.asked(out)), (runs.EXIT_REFUSED, []), out)
        self.assertIn("FAIL  Claude Code is not installed", out)
        self.assertRegex(out, r"fix: Install it: curl \S+ \S+ \| bash\n")  # there is no Kernel config yet to name it in
        self.assertFalse(self.home.exists())

    def test_a_folder_it_cannot_start_from_is_said_first(self):
        (self.person / "no git").mkdir()
        (self.app / "docs").mkdir()
        empty = self.person / "empty"
        subprocess.run(["git", "init", "-q", str(empty)], check=True)
        for folder, why in (("gone", "There is no folder"), ("no git", "is not a git repository"), ("empty", "has no commit yet"),
                            ("my code/my app/docs", f"inside the git repository {self.app}")):
            with self.subTest(folder=folder):
                code, out = self.start("start", folder)
                self.assertEqual((code, self.asked(out)), (runs.EXIT_REFUSED, []), out)
                self.assertIn(why, out)
                self.assertFalse(self.home.exists())
        (self.person / "no git" / "a.txt").write_text("a")
        _, out = self.start("start", "no git")
        fix = re.search(r"^  (cd .+)$", out, re.M).group(1)
        self.git(self.person, "config", "--file", str(self.person / ".gitconfig"), "user.name", "t")
        self.git(self.person, "config", "--file", str(self.person / ".gitconfig"), "user.email", "t@t")
        subprocess.run(["sh", "-c", fix], env=self.env, check=True, capture_output=True)
        code, out = self.start("start", "no git", answers=[(WHERE, "n")])
        self.assertEqual(code, runs.EXIT_PAUSED, out)

    def test_a_failing_doctor_stops_it_at_the_first_failure_with_the_fix(self):
        code, out = self.start(answers=self.answered(WHERE, MINUTES, DOLLARS, SIGN_IN, CODE), CHECK_SAYS="it cannot log in")
        self.assertEqual((code, self.asked(out)), (runs.EXIT_FAILED, [WHERE, MINUTES, DOLLARS, SIGN_IN, CODE]), out)
        self.assertRegex(out, r"FAIL  Claude Code cannot work: it cannot log in\n        fix: .*claude-login")
        self.assertIn("Where a line above says `sia`, type: ", out)
        self.assertEqual(out.count("FAIL"), 1)
        self.assertNotIn("projects", self.raw())
        code, out = self.start(*self.to_go_on(out), answers=self.answered(FOLDER, TEST, CONNECT))
        self.assertEqual((code, self.asked(out)), (runs.EXIT_OK, [FOLDER, TEST, CONNECT]), out)


class AnExistingHome(Case):
    def test_a_home_they_have_keeps_its_config_however_it_is_named(self):
        old = self.person / "old home"
        subprocess.run([*SIA, "init", str(old), "--usd", "3", "--minutes", "7"], env=self.env, check=True, capture_output=True)
        was = self.raw(old)
        code, out = self.start(answers=[(WHERE, str(old)), (SIGN_IN, "n")])
        self.assertEqual((code, self.raw(old)), (runs.EXIT_PAUSED, was), out)
        code, out = self.start("--home", str(old), "start", answers=[(SIGN_IN, "n")])
        self.assertEqual((code, self.raw(old)), (runs.EXIT_PAUSED, was), out)
        code, out = self.start("start", str(self.app), answers=self.answered(SIGN_IN, CODE, TEST, CONNECT), SIA_HOME=str(old))
        now = self.raw(old)
        self.assertEqual((code, list(now.pop("projects")), now), (runs.EXIT_OK, ["my-app"], was), out)
        self.assertFalse(self.home.exists())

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

    def test_a_copy_that_is_behind_their_folder_is_said_with_the_commands_that_bring_both_together(self):
        self.start("start", str(self.app), answers=self.answered(WHERE, MINUTES, DOLLARS, SIGN_IN, CODE, TEST, CONNECT))
        copy = self.home / "kernel/state/projects/my-app/local.git"
        other = self.person / "other"
        self.git(self.person, "clone", "-q", "-b", "main", str(copy), str(other))
        self.commit(other, "of-sia.txt")
        self.git(other, "push", "-q", "origin", "HEAD:main")
        self.commit(self.app, "theirs.txt")
        config = self.home / "kernel/config.json"
        for connected in (True, False):
            with self.subTest(connected=connected):
                if not connected:  # as the undo of connecting says
                    config.write_text(json.dumps({x: y for x, y in self.raw().items() if x != "projects"}))
                    self.commit(self.app, "more.txt")
                code, out = self.start("start", str(self.app), answers=[] if connected else self.answered(TEST, CONNECT))
                self.assertEqual(code, runs.EXIT_OK, out)
                heads = self.git(copy, "rev-parse", "main"), self.git(self.app, "rev-parse", "HEAD")
                self.assertRegex(out, "(?s)SIA's copy.* {}.*{}".format(*(x[:12] for x in heads)))
                self.assertEqual("commit first" in out, not connected)
                both = re.search(r"bring the two together:\n((?:      git .+\n)+)", out).group(1)
                push = subprocess.run(["sh", "-c", both.splitlines()[1]], env=self.env, capture_output=True, text=True)
                if connected:  # SIA's copy has work that was not pulled yet
                    self.assertIn("rejected", push.stderr)
                    self.assertEqual(self.git(copy, "rev-parse", "main"), heads[0])
                subprocess.run(["sh", "-ec", both], env=self.env, check=True, capture_output=True)
                self.assertEqual(self.git(copy, "rev-parse", "main"), self.git(self.app, "rev-parse", "HEAD"))
                self.assertTrue((self.app / "of-sia.txt").is_file())
        code, out = self.start("start", str(self.app))
        self.assertNotIn("bring the two together", out)

    def test_whether_a_folder_that_parted_from_the_copy_is_the_same_project_is_asked(self):
        theirs = self.person / "from one template/my app"
        self.git(self.person, "clone", "-q", str(self.app), str(theirs))
        self.commit(self.app, "ours.txt")
        self.start("start", str(self.app), answers=self.answered(WHERE, MINUTES, DOLLARS, SIGN_IN, CODE, TEST, CONNECT))
        self.commit(theirs, "theirs.txt")
        before = self.raw()
        code, out = self.start("start", str(theirs), answers=[(SAME, "maybe"), ("Answer y or n", "n"), (NAME, "n")])
        self.assertEqual((code, self.raw()), (runs.EXIT_PAUSED, before), out)
        self.assertRegex(out, r"SIA already has a project named my-app, whose history parted from this folder's")
        self.assertNotIn("bring the two together", out)
        code, out = self.start("start", str(theirs), answers=[(SAME, "y")])
        self.assertEqual((code, self.raw()), (runs.EXIT_OK, before), out)
        self.assertRegex(out, r"bring the two together:\n      git .+ pull .+\n      git .+ push .+\n")
        code, out = self.start("start", str(theirs), answers=[
            (SAME, "n"), (NAME, "my app"), (SAME, "n"), (NAME, "theirs"), *self.answered(TEST, CONNECT)])
        self.assertEqual((code, list(self.raw()["projects"])), (runs.EXIT_OK, ["my-app", "theirs"]), out)

    def test_a_name_that_a_github_project_has_is_asked_about_until_one_is_free(self):
        self.start("start", str(self.app), answers=self.answered(WHERE, MINUTES, DOLLARS, SIGN_IN, CODE, TEST, CONNECT))
        theirs = {x: {"repo": f"someone/{x}", "branch": "main", "check": ["true"]} for x in ("my-app", "app")}
        (self.home / "kernel/config.json").write_text(json.dumps({**self.raw(), "projects": theirs}))
        code, out = self.start("start", str(self.app), answers=[
            (NAME, "app"), ("already registered for someone/app", "mine"), *self.answered(TEST, CONNECT)])
        self.assertEqual((code, list(self.raw()["projects"])), (runs.EXIT_OK, ["my-app", "app", "mine"]), out)

    def test_another_project_and_one_whose_name_is_taken(self):
        self.assertEqual(self.start("start", str(self.app), answers=self.answered(
            WHERE, MINUTES, DOLLARS, SIGN_IN, CODE, TEST, CONNECT))[0], runs.EXIT_OK)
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
        folder = self.project("\u00e9\u00e8")
        code, out = self.start("start", str(folder), answers=[
            *self.answered(WHERE, MINUTES, DOLLARS, SIGN_IN, CODE), (NAME, "\u00e9"), ("Use a to z", "accents"),
            (TEST, "false"), (CONNECT, "y")])
        self.assertEqual((code, list(self.raw()["projects"])), (runs.EXIT_OK, ["accents"]), out)
        change = self.printed(out, "another command")
        subprocess.run([*SIA, *(w.replace("<test command>", "true") for w in change)], env=self.env, check=True,
                       capture_output=True)
        self.assertEqual({x: y["check"] for x, y in self.raw()["projects"].items()}, {"accents": ["true"]})
        code, out = self.start("start", str(folder))  # connected, so its name is known
        self.assertEqual(code, runs.EXIT_OK, out)
        self.assertIn("Already on SIA, as accents", out)

    def test_a_home_whose_orders_are_on_github_is_told_the_command_for_a_repository(self):
        self.start(answers=[*self.answered(WHERE, MINUTES, DOLLARS, SIGN_IN, CODE), (FOLDER, "n")])
        raw = self.raw()
        (self.home / "kernel/config.json").write_text(json.dumps({**raw, "github": {"kind": "fake"}}))
        code, out = self.start("start", str(self.app))
        self.assertEqual((code, self.asked(out)), (runs.EXIT_REFUSED, []), out)
        self.assertIn("project onboard <owner>/<repo>", out)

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


if __name__ == "__main__":
    unittest.main()
