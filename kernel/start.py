"""`sia start [project folder]` (protected Kernel): from a fresh clone to a person's own project on SIA, one question
at a time.

Each step is the code of the command that does it alone, with its questions asked: doctor's checks, `sia init`, `sia
claude-login`, `sia project onboard`. Whether a step is done is read from the home each time and never noted down, so
running it again carries on where the last run stopped.

What stays the person's: both caps of a Run, the test command, every yes, and the first Order. It approves nothing,
starts no Run and turns nothing on. "n" at any question stops it, and so does a shell without a terminal, where nothing
can be asked.
"""

from __future__ import annotations

import argparse
import os
import re
import shlex
import sys
from pathlib import Path

from kernel import desks, doctor, kernels, launcher, limits, login_check, onboard, project_tree, projects, runs
from kernel import supply
from kernel.supervisor import Kernel

SUGGESTED = "~/sia-home"
SHELL_WORDS = {"&&", "||", "|", ";", "&", ">", ">>", "<"}


class Stopped(Exception):
    """Not at the end yet, and nothing is half done: the exit code, and why, as a person reads it."""

    def __init__(self, code: int, *lines: str) -> None:
        super().__init__(*lines)
        self.code, self.lines = code, lines


def options(p: argparse.ArgumentParser) -> None:
    p.add_argument("project", nargs="?", help="your project's folder, a git repository; left out, it asks")


def main(argv: list[str]) -> int:
    p = argparse.ArgumentParser(prog="sia start", description=(
        "Set SIA up for your own project. It checks this machine, makes a home for SIA, stores a login for the agents "
        "and connects your project, and asks before each step. It skips what is done already, so run it again to carry "
        "on. It ends with the commands for your first Order and runs none of them."))
    options(p)
    return run(os.environ.get("SIA_HOME"), p.parse_args(argv).project)


def run(home: str | None, project: str | None) -> int:
    """home: the one the person named (--home or SIA_HOME), or None."""
    guide = Guide(home, project)
    try:
        guide.go()
        return runs.EXIT_OK
    except KeyboardInterrupt:
        code, lines = runs.EXIT_PAUSED, ("Stopped.",)
    except Stopped as e:
        code, lines = e.code, e.lines
    say("", *lines, "")
    if any(re.search(r"(^|[\s`])sia ", line) for line in lines):
        say(f"Where a line above says `sia`, type: {doctor.sia()}", "")
    say("What is done stays done. To go on:", f"  {guide.again()}")
    if guide.alone:
        say("Or do this step by itself:", f"  {guide.alone}")
    return code


class Guide:
    """One run of `sia start`: what it knows so far. Each step looks at the home first and does only what is missing."""

    def __init__(self, home: str | None, folder: str | None) -> None:
        usual = _full(SUGGESTED)
        self.home = _full(home) if home else usual if is_home(usual) else None
        self.folder = Path(os.path.abspath(os.path.expanduser(folder))) if folder else None
        self.project: project_tree.Project | None = None
        self.alone = ""  # the command that does the current step by itself

    def go(self) -> None:
        self.hand_over()
        say("sia start sets SIA up for one of your projects, and asks before each step.",
            "Answer n to any question to stop. Run it again to carry on.")
        self.check_machine()
        self.make_home()
        self.sign_in()
        self.check_all()
        self.connect()
        self.first_order()

    def again(self) -> str:
        return doctor.sia(self.home, *self.words())

    def words(self) -> list[str]:
        return ["start", *([str(self.folder)] if self.folder else [])]

    def hand_over(self) -> None:
        """A home with a Kernel of its own is that Kernel's to set up (no return)."""
        if self.home:
            kernels.hand_over(["--home", str(self.home), *self.words()])

    def check_machine(self) -> None:
        say("", "1. This machine")
        new = not (self.home and is_home(self.home))
        checks = [*doctor.machine(), *([doctor.installed(supply.FIRST)] if new else [])]
        say(*doctor.shown(checks))
        if any(c.ok is False for c in checks):
            raise Stopped(runs.EXIT_REFUSED, "This machine lacks something SIA needs. Nothing was changed.")
        if self.folder:
            try:
                startable(self.folder)
            except ValueError as e:
                self.folder = self.folder if self.folder.is_dir() else None
                raise Stopped(runs.EXIT_REFUSED, f"{e}", "Nothing was changed.") from None

    def make_home(self) -> None:
        say("", "2. A home for SIA")
        if self.home and is_home(self.home):
            return say(f"  Already there, and left as it is: {self.home}")
        self.alone = f"{doctor.sia(None, 'init', str(self.home or _full(SUGGESTED)))} --usd N --minutes N"
        say("  SIA keeps its settings, its records and its copies of your projects in one new folder, its home.",
            "  To undo this step, delete that folder.")
        if self.home:
            try:
                new_or_home(self.home)
            except ValueError as e:
                raise Stopped(runs.EXIT_REFUSED, f"{e}") from None
        else:
            self.home = ask(f"  Where? (Enter for {SUGGESTED}) ", lambda x: new_or_home(_full(typed(x))), SUGGESTED)
            if is_home(self.home):
                say(f"  That is a SIA home already. It is left as it is: {self.home}")
                return self.hand_over()
        say("", "  A Run is the work on one Order. It stops when it reaches one of two caps. You set both, and can change",
            f"  them later in {self.home / 'kernel' / 'config.json'}.")
        minutes = ask("  Minutes a Run may take, such as 60: ", doctor.positive)
        say("  The other cap counts tokens at public prices. What you spend is your plan's usage, not these dollars.")
        usd = ask("  Dollars a Run may reach, such as 5: ", doctor.positive)
        proxy = None
        if names := doctor.shell_proxy_names():
            say("", f"  Your shell sets {', '.join(names)}. SIA uses only a proxy that you name here.")
            proxy = ask("  HTTP proxy, as http://HOST:PORT (Enter to connect directly): ", _proxy)
        try:
            doctor.make_home(self.home, usd, minutes, proxy)
        except (limits.ConfigError, OSError) as e:
            self.home = None  # to go on is to choose again
            raise Stopped(runs.EXIT_REFUSED, f"No home was made: {e}") from None
        say(f"  Made {self.home}. A Run stops at {minutes} minutes or ${usd}.")

    def sign_in(self) -> None:
        first = supply.program(supply.FIRST)
        say("", f"3. A {first.family_plain} login for the agents")
        k = Kernel(self.home)
        about = login_check.before_sign_in(k)
        if not about:
            self.alone = ""
            return say("  Nothing to do: it is stored already, or this home's agents need none.")
        self.alone = doctor.sia(self.home, first.login)
        say(*(f"  {line}" for line in about.splitlines()))
        agree("  Sign in now? [y/n] ", "Not signed in. Nothing was changed.")
        code, text = login_check.sign_in(k, first.login)
        if code != runs.EXIT_OK:
            raise Stopped(code, text.strip())
        say(text)

    def check_all(self) -> None:
        self.alone = ""
        say("", "4. Everything together",
            "  These are the checks of `sia doctor`. For the last one an agent answers one word, which uses a little of",
            "  your plan. It can take a minute.")
        found = doctor.checks(Kernel(self.home))
        failed, notes = ([c for c in found if c.ok is ok] for ok in (False, None))
        if failed:
            more = [f"  {len(failed) - 1} more failed. This lists them all: {doctor.sia(self.home, 'doctor')}"]
            raise Stopped(runs.EXIT_FAILED, "This has to be fixed first:", *doctor.shown(failed[:1]),
                          *(more if failed[1:] else []))
        say(f"  ok    all {len(found) - len(notes)} checks passed")
        if notes:
            say("  Worth knowing, but not needed to go on:", *doctor.shown(notes))

    def connect(self) -> None:
        say("", "5. Your project")
        k = Kernel(self.home)
        k.config.read_machine()
        if (k.config.raw().get("github") or {}).get("kind") != "local":
            raise Stopped(runs.EXIT_REFUSED, "This home takes its Orders from GitHub, and this command connects only a "
                                             "folder on this machine.", "Connect a GitHub repository with:",
                          f'  {doctor.sia(self.home, "project", "onboard")} <owner>/<repo> --check "<test command>"')
        there = projects.registered(k)
        if self.folder is None and there:
            self.project = list(there.values())[-1]
            return say(f"  Already on SIA: {', '.join(there)}",
                       f"  To connect another: {doctor.sia(self.home, 'start')} <its folder>")
        say("  SIA works on its own copy of the project, inside the home. It never writes in your folder: you bring",
            "  finished work in yourself, with one git command. The copy starts from the last commit, so commit first",
            "  what it should have. The agents read all of the copy and can reach the internet. What they cannot do is in",
            f"  {doctor.ENTRY.parent.parent / 'SECURITY.md'}.")
        if self.folder is None:
            self.folder = ask("  Which folder? ", lambda x: startable(Path(os.path.abspath(typed(x)))))
        self.alone = f'{doctor.sia(self.home, "project", "onboard", str(self.folder))} --check "<test command>"'
        try:
            plan = self.look(k)
        except onboard.Refused as e:
            raise Stopped(runs.EXIT_REFUSED, f"Not connected: {e}. Nothing was changed.") from None
        self.project = plan.p
        if not plan.changes:
            return say(f"  Already on SIA, as {plan.p.name}: {self.folder}")
        say("", f"  To connect it as {plan.p.name}, SIA makes these changes, all inside the home:",
            *(f"  {onboard.told(s, True)}" for s in plan.steps if s.change))
        agree("  Connect it? [y/n] ", "Not connected. Nothing was changed.")
        code, text = onboard.connect(k, plan)
        if code != runs.EXIT_OK:
            raise Stopped(code, text)
        say(f"  Connected as {plan.p.name}.")

    def look(self, k) -> onboard.Plan:
        """The plan for the folder, with the name and the test command asked for only when they are missing."""
        name = check = None
        while True:
            try:
                return onboard.look(k, str(self.folder), name, check)
            except onboard.NeedsName as e:
                say("", f"  {e}.")
                name = ask("  A short name for this project: ", _name)
            except onboard.NeedsCheck:
                say("", "  SIA tests each change with one command of yours, in a sandbox. It merges the change only when the",
                    "  command exits with 0. The command sees the files that git holds. It does not see node_modules, a",
                    "  virtual environment or programs in your home folder. No shell runs it: for more than one step,",
                    "  such as installing packages first, name a script in the project.")
                check = ask("  Which command tests the project, such as python3 -m unittest? ", _command)

    def first_order(self) -> None:
        k, p = Kernel(self.home), self.project
        desk = desks.named(k, p.name) if p.own_queue else desks.sia(k)
        number = "<the number it gave>" if desk.gh.list_issues() else desk.show(1).lstrip("#")
        copy, caps = project_tree.project_dir(k, p.name) / "local.git", k.config.raw()["limits"]
        into = shlex.quote(str(self.folder)) if self.folder else "<your project folder>"
        say("", "6. Your first Order", f"  SIA is ready for {p.name}. The rest is yours, and nothing has run yet.", "",
            "  These two lines make `sia` a command in this terminal. To keep it, add them to your shell's start-up",
            "  file:",
            f"    export SIA_HOME={shlex.quote(str(self.home))}",
            f"    alias sia={shlex.quote(doctor.sia())}", "",
            "  Write the Order in a file, order.md: one thing to change, where it is, and what counts as done. The",
            "  agents see only this text. Then file it, approve it and run it:",
            f'    sia order add --project {p.name} --title "<the change in one line>" --body-file order.md',
            f"    sia approve {number}",
            "    sia serve --until-idle", "",
            "  Nothing runs before you approve, and approval locks the text. The Run uses your plan and stops at your",
            f"  caps, {caps['per_attempt_minutes']} minutes or ${caps['per_attempt_usd']}. `sia status` says how it went. "
            "Then bring the result into your folder:",
            f"    git -C {into} pull {shlex.quote(str(copy))} {p.branch}")


# ---------------------------------------------------------------- questions

def ask(question: str, parse, default: str = "", no: str = "Stopped."):
    """The person's answer as parse gives it, asked again while parse raises ValueError. "n" ends the guide with no."""
    while True:
        if not sys.stdin.isatty():
            raise Stopped(runs.EXIT_PAUSED, "The next step asks a question, and here is no terminal to ask in.")
        try:
            answer = input(question).strip() or default
        except EOFError:  # Ctrl-D
            raise KeyboardInterrupt from None
        if answer.lower() in ("n", "no"):
            raise Stopped(runs.EXIT_PAUSED, no)
        try:
            return parse(answer)
        except (ValueError, argparse.ArgumentTypeError) as e:
            say(f"  {e}")


def agree(question: str, no: str) -> None:
    """Go on only after a yes."""
    def yes(answer: str) -> None:
        if answer.lower() not in ("y", "yes"):
            raise ValueError("Answer y or n.")
    ask(question, yes, no=no)


def typed(text: str) -> str:
    """A path as a person types it, or as a terminal writes a folder dragged into it: quoted for a shell."""
    if not text:
        raise ValueError("Write the folder's path.")  # an empty one would be this folder, which is often SIA's clone
    try:
        words = shlex.split(text)
    except ValueError:
        words = []
    return os.path.expanduser(words[0] if len(words) == 1 else text)


def _full(path: str) -> Path:
    return Path(os.path.realpath(os.path.expanduser(path)))


def is_home(folder: Path) -> bool:
    """A kernel folder alone does not make a home: a clone of SIA has one too."""
    return (folder / "kernel" / "config.json").is_file()


def new_or_home(folder: Path) -> Path:
    """A folder that can become a home, or is one; ValueError for anything else."""
    if not is_home(folder) and folder.exists() and (not folder.is_dir() or any(folder.iterdir())):
        raise ValueError(f"{folder} holds something else already. Name a new folder, or a home that SIA made.")
    return folder


def startable(folder: Path) -> Path:
    """A project folder SIA can start from; ValueError with what to do for anything else."""
    if not folder.is_dir():
        raise ValueError(f"There is no folder {folder}.")
    try:
        onboard.head_of(folder)
    except onboard.Refused as e:
        why = f"{e}."
        if not (folder / ".git").exists():
            why = f"{folder} is not a git repository."
            if top := next((p for p in folder.parents if (p / ".git").exists()), None):
                raise ValueError(f"{folder} is inside the git repository {top}. SIA takes a whole repository: name that "
                                 "folder.") from None
        raise ValueError(f"{why} SIA starts from a git commit. To make the first one in this folder:\n"
                         f"  cd {shlex.quote(str(folder))} && git init && git add -A && git commit -m 'First commit'") from None
    return folder


def _proxy(answer: str) -> str | None:
    try:
        launcher.checked_network({"proxy": answer or None})
    except limits.ConfigError:
        raise ValueError("Write it as http://HOST:PORT, without a user name or password. A SOCKS proxy does not "
                         "work.") from None
    return answer or None


def _name(answer: str) -> str:
    if not (name := onboard.slug(answer)):
        raise ValueError("Use a to z, digits and hyphens.")
    return name


def _command(answer: str) -> str:
    words = shlex.split(answer)
    if not words:
        raise ValueError("SIA needs a command that says whether a change is good.")
    if found := SHELL_WORDS & set(words):
        raise ValueError(f"No shell runs it, so {found.pop()} would not work. Put the steps in a script and name the "
                         "script.")
    return answer


def say(*lines: str) -> None:
    print("\n".join(lines), flush=True)
