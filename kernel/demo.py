"""`sia demo` (protected Kernel): one Order goes from request to merged result, with nothing to set up first.

It makes a new folder with a tiny sample project and a SIA home in it, and drives that home with the commands a person
types, each in a process of its own: onboard, order add, approve, serve. The Kernel is the real one: the sandbox, the
implementer, the separate reviewer, the checks and the merge. Only the two agents are scripted (AGENT: the test program
kernel/fake_agent.py with fixed answers), and the demo says so.

What it cannot reach, and what holds it:
- an existing SIA home: the folder is always a new one, no home can be named, and SIA_HOME is not passed on;
- a login: its processes get PATH and nothing else from the shell, HOME is an empty folder, and AGENT is a program whose
  instances get no keychain (config.reads_keychain);
- the network: the queue and the project's repository are folders, and neither the scripted agent nor the sample
  project has code that connects.
"""

from __future__ import annotations

import argparse
import json
import os
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from kernel import console, doctor, launcher, runs, supply

FORM = "The demo makes a home of its own and takes none. Run it without --home: sia demo"
STOP_SECONDS = 20  # after Ctrl-C the Kernel stops its agents itself; one that does not end in time is killed
APP = "my-app"
PROJECT = {
    "app.py": '''import sys


def greet(name="world"):
    return f"Hello, {name}!"


if __name__ == "__main__":
    print(greet(*sys.argv[1:]))
''',
    "test_app.py": '''import unittest

from app import greet


class App(unittest.TestCase):
    def test_greet(self):
        self.assertEqual(greet("Ada"), "Hello, Ada!")
'''}
TITLE = "Add a --version flag"
ORDER = "Make `python3 app.py --version` print 1.0. Done when a test covers it.\n"
HOW_IT_WENT = "https://github.com/William2333ZZ/sia/issues/new?template=how-it-went.yml"  # the form is in .github/ISSUE_TEMPLATE/
CHANGED = {
    "app.py": '''import sys

VERSION = "1.0"


def greet(name="world"):
    return f"Hello, {name}!"


if __name__ == "__main__":
    if sys.argv[1:] == ["--version"]:
        print(VERSION)
    else:
        print(greet(*sys.argv[1:]))
''',
    "test_version.py": '''import subprocess
import sys
import unittest


class Version(unittest.TestCase):
    def test_version(self):
        out = subprocess.run([sys.executable, "app.py", "--version"], capture_output=True, text=True)
        self.assertEqual(out.stdout.strip(), "1.0")
'''}
# The change note as SIA's own part asks for it in a project (sia/kickoff.py): four sections, in a file and in the result.
NOTE = """## What changed
`python3 app.py --version` prints the version now.

## What ran
2 tests passed, and 1 of them is new.

## How to try it
Run `python3 app.py --version`. It prints 1.0.

## What was not done
None: all that the Order asks for is in.
"""
AGENT = {"adapter": "fake-opencode", "behaviors": {
    "implementer": {"turns": [{"result": {"skill": "implement", "args": "do the Order"}},
                              {"write_files": CHANGED, "commit": TITLE, "result": {"handoff": "review"}},
                              {"result": {"done": "done"}}]},
    "reviewer": {"turns": [{"result": {"verdict": "pass", "report": "good", "change_note": NOTE},
                            "write_files": {"change-note.md": NOTE}},
                           {"result": {"done": True}}]}}}
CONFIG = {"limits": {"per_attempt_usd": 1, "per_attempt_minutes": 5}, "agent": AGENT, "network": {"proxy": None},
          "github": {"kind": "local"}, "decision_maker": {"kind": "cli"}}
# The Kernel's record of the Run, as it is written: the event that ends each stage, and what a person reads then.
STAGES = {
    "kernel_op": "The Implement station changed the code, in a sandbox.",  # its one Kernel op here: the copy to review
    "candidate_checks_started": "The Review station got that exact copy, in a sandbox of its own, and passed it.",
    "candidate_checks_passed": "The Check station ran the project's tests on the result, in a sandbox. They passed.",
    "project_pr_merged": "The Deliver station merged it into main.",
}


class Failed(Exception):
    """A step of the demo did not work; the end of demo.log says which and why."""


def options(p: argparse.ArgumentParser) -> None:
    p.add_argument("--yes", action="store_true", help="approve the Order and leave the browser closed, without asking (for "
                                                      "scripts)")


def main(argv: list[str]) -> int:
    p = argparse.ArgumentParser(prog="sia demo", description=(
        "Try SIA with no account and no key: one Order goes through the stations of a Line to a merged result, in a new "
        "folder of its own. No AI works in the demo. The change and its review come from a script; everything else is the "
        "real SIA. It asks you to approve the Order, and at the end whether to show the result in your browser."))
    options(p)
    args = p.parse_args(argv)
    missing = [c for c in doctor.machine() if c.ok is False]
    if missing:
        say("The demo runs the real SIA, and this machine lacks something it needs:", "", *doctor.shown(missing))
        return runs.EXIT_REFUSED
    root = Path(os.path.realpath(tempfile.mkdtemp(prefix="sia-demo-")))
    keep = False
    try:
        keep = _play(root, args.yes)
        if keep and not args.yes:
            _offer_page(root / "sia-home")
        return runs.EXIT_OK if keep else runs.EXIT_PAUSED
    except KeyboardInterrupt:
        say("", "Stopped.")
        return runs.EXIT_PAUSED
    except BrokenPipeError:  # nobody reads on, as in `sia demo | head`: what is left to say goes nowhere
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
        return runs.EXIT_PAUSED
    except Failed:
        keep = True
        say("", f"The demo did not finish. The end of {root / 'demo.log'}:", "",
            *(root / "demo.log").read_text(errors="replace").splitlines()[-25:], "", f"Remove its files: {_removal(root)}", "",
            "Please say what happened, with these last lines, so that it can be repaired. Everybody can read it:", f"  {HOW_IT_WENT}")
        return runs.EXIT_FAILED
    finally:
        if not keep:
            signal.signal(signal.SIGINT, signal.SIG_IGN)  # a second Ctrl-C does not cut the removal short
            shutil.rmtree(root, ignore_errors=True)
            say(f"Its files are still there. Remove them: {_removal(root)}" if root.exists() else "Its files are removed.")


def _play(root: Path, yes: bool) -> bool:
    """The whole demo in root. False when the person did not approve the Order."""
    say("SIA demo: one Order, from request to merged result.",
        "It goes through the four stations of a Line: Implement, Review, Check and Deliver.",
        "No AI works in this demo. The change and its review come from a script: no account, key or network is used.",
        "The rest is the real SIA: the sandboxes, the exact copy for the review, the tests and the merge.", "")
    app, home = root / APP, root / "sia-home"
    for d in (app, home / "kernel", root / "user", root / "tmp"):
        d.mkdir(parents=True)
    (home / "kernel" / "config.json").write_text(json.dumps(CONFIG, indent=2) + "\n")
    (root / "order.md").write_text(ORDER)
    for name, text in PROJECT.items():
        (app / name).write_text(text)
    git = ("git", "-C", str(app), "-c", "user.name=SIA demo", "-c", "user.email=demo@example.invalid")
    _run(root, *git, "init", "-q", "-b", "main")
    _run(root, *git, "add", "-A")
    _run(root, *git, "commit", "-q", "-m", "A sample project")
    sia = (sys.executable, str(doctor.ENTRY), "--home", str(home))
    _run(root, *sia, "project", "onboard", str(app), "--check", f"{shlex.quote(launcher.python())} -m unittest")
    _run(root, *sia, "order", "add", "--project", APP, "--title", TITLE, "--body-file", "order.md")
    say(f"Project:   {APP}, a small Python program with one test", f"Order #1:  {TITLE}", f"           {ORDER}")
    if yes:
        say("Approved (--yes).")
    elif not _approved():
        say("", "Not approved, so nothing ran.")
        return False
    _run(root, *sia, "approve", "1")
    events = open(home / "kernel" / "records" / "events.jsonl", encoding="utf-8")
    left = dict(STAGES)

    def follow() -> None:
        for line in events:
            if done := left.pop(json.loads(line)["event"], None):
                say(f"  {len(STAGES) - len(left)}. {done}")
    with events:
        _run(root, *sia, "serve", "--until-idle", meanwhile=follow)
    if left:
        _run(root, *sia, "status", "--all")  # it says in demo.log why the Run did not end in a merge
        raise Failed
    _run(root, *sia, "project", "bring", APP)
    diff = subprocess.run([*git, "diff", "HEAD~1", "HEAD"], env=_env(root), capture_output=True, text=True, check=True)
    say("", f"The merged change, now in {app}:", "", diff.stdout,
        f"The project:  {app}",
        f"SIA's record: {home / 'kernel' / 'records' / 'summary.md'} (the token counts in it are made up)",
        f"Remove it:    {_removal(root)}", "",
        "To see it in your browser:", f"  {doctor.sia(home, 'open')}", "",
        f"For work on your own project you need {supply.program(supply.FIRST).plain} and a model for it. This sets both up, "
        "one question at a time:",
        f"  {doctor.sia(None, 'start')}", "",
        "How did it go? A few words help the next person, also when all went well. Everybody can read them:",
        f"  {HOW_IT_WENT}")
    return True


def _removal(root: Path) -> str:
    return f"rm -rf {shlex.quote(str(root))}"


def _approved() -> bool:
    say("SIA runs nothing you have not approved, and approval locks the Order's text.")
    try:
        return _yes("Approve Order #1? [y/n] ")
    except EOFError:
        say("", "Nobody is here to answer. In a script, write: sia demo --yes")
        return False


def _offer_page(home: Path) -> None:
    """Show the finished demo in the browser, if somebody at a terminal says yes. The demo is done, whatever comes of it."""
    if not sys.stdin.isatty():
        return
    say("")
    try:
        yes = _yes("Open it now? The page comes from GitHub the first time, and is kept in ~/.sia-open. [y/n] ")
    except (EOFError, KeyboardInterrupt):
        return say("")
    if yes and console.run(home) == runs.EXIT_OK:
        say("Nothing of the demo runs any more.")


def _yes(question: str) -> bool:
    while True:
        answer = input(question).strip().lower()
        if answer in ("y", "yes", "n", "no"):
            return answer.startswith("y")


def _env(root: Path) -> dict[str, str]:
    return {"PATH": os.environ.get("PATH", os.defpath), "HOME": str(root / "user"), "TMPDIR": str(root / "tmp"),
            "GIT_CONFIG_NOSYSTEM": "1",
            "SIA_HOME": str(root / "sia-home")}  # what `sia` means here, so that no report ends with how to name this home


def _run(root: Path, *argv: str, meanwhile=lambda: None) -> None:
    """One command, its output in demo.log. It runs in a session of its own, so Ctrl-C reaches only the demo, which
    passes it on once and waits: the Kernel then stops its agents as `sia stop` does."""
    asked: list[float] = []
    p = None
    before = signal.signal(signal.SIGINT, lambda *_: asked.append(time.monotonic()))
    try:
        with open(root / "demo.log", "a") as log:
            print("$", shlex.join(argv), file=log, flush=True)
            p = subprocess.Popen(argv, cwd=root, env=_env(root), stdin=subprocess.DEVNULL, stdout=log,
                                 stderr=subprocess.STDOUT, start_new_session=True)
        told = False
        while p.poll() is None:
            meanwhile()
            if asked and not told:
                told = True
                p.send_signal(signal.SIGINT)
            if asked and time.monotonic() - asked[0] > STOP_SECONDS:
                p.kill()
            time.sleep(0.05)
    finally:
        if p and p.poll() is None:  # meanwhile() raised: the command does not outlive its folder
            p.send_signal(signal.SIGINT)
            try:
                p.wait(STOP_SECONDS)
            except subprocess.TimeoutExpired:
                p.kill()
                p.wait()
        signal.signal(signal.SIGINT, before)
    if asked:
        raise KeyboardInterrupt
    meanwhile()
    if p.returncode:
        raise Failed


def say(*lines: str) -> None:
    print("\n".join(lines), flush=True)
