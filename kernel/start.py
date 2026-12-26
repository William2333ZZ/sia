"""`sia start [project folder]` (protected Kernel): from a fresh clone to a person's own project on SIA, one question
at a time.

Each step is the code of the command that does it alone, with its questions asked: doctor's checks, `sia init`, `sia
cursor-login` or `sia claude-login`, `sia project onboard`. Whether a step is done is read from the home each time and
never noted down, so running it again carries on where the last run stopped.

What stays the person's: the caps, the model, the test command, every yes, and the first Order. It approves nothing,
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

from kernel import agents, console, desks, desktop, doctor, kernels, launcher, limits, login_check, model_login, onboard
from kernel import project_tree, projects, questions, runs, service, supply
from kernel.questions import Stopped, agree, ask, positive, say
from kernel.supervisor import Kernel

QUOTED = re.compile(r"""\\.|'[^']*'|"(?:\\.|[^"\\])*\"""", re.S)  # what a shell takes as it is
SHELL = re.compile(r"&&|\|\||[;|&<>()$`*]|(?<!\S)~")


def options(p: argparse.ArgumentParser) -> None:
    p.add_argument("project", nargs="?", help="your project's folder, a git repository; left out, it asks")
    doctor.agent_option(p)


def main(argv: list[str]) -> int:
    p = argparse.ArgumentParser(prog="sia start", description=(
        "Set SIA up for your own project. It checks this machine, makes a home for SIA, stores what it takes to "
        "reach a model, and connects your project. It asks before it changes anything. When it stops, it prints the "
        "command that carries on. It ends with the commands for your first Order and runs none of them."))
    options(p)
    args = p.parse_args(argv)
    return run(doctor.home_meant(), args.project, args.agent)


def run(home: str, project: str | None, agent: str | None) -> int:
    """home: "" when there is none yet and nobody named one. agent: the program they named for a new home."""
    guide = Guide(home, project, agent)
    try:
        guide.go()
        return runs.EXIT_OK
    except KeyboardInterrupt:
        code, lines = runs.EXIT_PAUSED, ("Stopped.",)
    except Stopped as e:
        code, lines = e.code, e.lines
    say("", *lines, "")
    if doctor.sia() != "sia" and any(re.search(r"(^|[\s`])sia ", line) for line in lines):
        say(f"Where a line above says `sia`, type: {doctor.sia()}", "")
    say("What is done stays done. To go on:", f"  {guide.again()}")
    if guide.alone:
        say("Or do this step by itself:", f"  {guide.alone}")
    return code


class Guide:
    """One run of `sia start`: what it knows so far. Each step looks at the home first and does only what is missing."""

    def __init__(self, home: str, folder: str | None, agent: str | None) -> None:
        self.home = _full(home) if home else None
        self.folder = Path(os.path.abspath(os.path.expanduser(folder))) if folder else None
        self.named, self.agent = agent is not None, supply.program(agent or supply.FIRST)
        self.project: project_tree.Project | None = None
        self.alone = ""  # the command that does the current step by itself

    def go(self) -> None:
        self.hand_over()
        say("sia start sets SIA up for one of your projects. It asks before it changes anything.",
            "Answer n to any question to stop. It then prints the command that carries on.")
        if not self.there() and not self.named:
            for other in supply.STARTERS[1:]:
                say(f"{self.agent.plain} does the work. To use {supply.program(other).plain} instead, stop and run: "
                    f"{doctor.sia(self.home, *self.words(other))}")
        self.check_machine()
        self.make_home()
        self.sign_in()
        self.check_all()
        self.connect()
        self.first_order()

    def there(self) -> bool:
        return self.home is not None and doctor.is_home(self.home)

    def again(self) -> str:
        return doctor.sia(self.home, *self.words())

    def words(self, agent: str = "") -> list[str]:
        """The agent is named only for a home that is still to be made: one that is there keeps its own."""
        agent = agent or self.agent.name
        return ["start", *(["--agent", agent] if agent != supply.FIRST and not self.there() else []),
                *([str(self.folder)] if self.folder else [])]

    def hand_over(self) -> None:
        """A home with a Kernel of its own is that Kernel's to set up (no return)."""
        if self.home:
            kernels.hand_over(["--home", str(self.home), *self.words()])

    def check_machine(self) -> None:
        say("", "1. This machine")
        fix = f"Install it: {self.agent.install}\n{self.agent.whose}".strip()  # no config yet to name another file in
        checks = [*doctor.machine(), *([] if self.there() else [doctor.installed(self.agent.name, fix)])]
        say(*doctor.shown(checks))
        if any(c.ok is False for c in checks):
            raise Stopped(runs.EXIT_REFUSED, "This machine lacks something SIA needs. Nothing was changed.")
        if self.folder:
            try:
                startable(self.folder, Kernel(self.home) if self.there() else None)
            except ValueError as e:
                self.folder = None if isinstance(e, AnotherFolder) else self.folder
                raise Stopped(runs.EXIT_REFUSED, f"{e}", "Nothing was changed.") from None

    def make_home(self) -> None:
        say("", "2. A home for SIA")
        if self.there():
            return say(f"  Already there, and left as it is: {self.home}",
                       *(["  --agent is for a new home. Which program works in this one is in its Kernel config, under agent."]
                         if self.named else []))
        say("  SIA keeps its settings, its records and its copies of your projects in one new folder, its home.",
            "  To undo this step, delete that folder.")
        if self.home:
            try:
                new_or_home(self.home, self.agent.name)
            except ValueError as e:
                say(f"  {e}")
                self.home = None
        self.alone = self.init_line(self.home or doctor.usual_home())
        if not self.home:
            self.home = ask(f"  Where? (Enter for {doctor.USUAL_HOME}) ", lambda x: _home(x, self.agent.name), doctor.USUAL_HOME)
            self.alone = self.init_line(self.home)
            if doctor.is_home(self.home):
                say(f"  That is a SIA home already. It is left as it is: {self.home}")
                return self.hand_over()
        say("", "  A Run is the work on one Order. It stops when it reaches a cap that you set. You can change it later in",
            f"  {self.home / 'kernel' / 'config.json'}.")
        minutes, usd = ask("  Minutes a Run may take, such as 60: ", positive), None
        if self.agent.dollars:
            say("  The other cap counts tokens at public prices. What you spend is your plan's usage, not these dollars.")
            usd = ask("  Dollars a Run may reach, such as 5: ", positive)
        proxy = None
        if names := doctor.shell_proxy_names():
            say("", f"  Your shell sets {', '.join(names)}. SIA uses only a proxy that you name here.")
            proxy = ask("  HTTP proxy, as http://HOST:PORT (Enter to connect directly): ", _proxy)
        try:
            doctor.make_home(self.home, usd, minutes, proxy, self.agent.name)
        except (limits.ConfigError, OSError) as e:
            self.home = None  # to go on is to choose again
            raise Stopped(runs.EXIT_REFUSED, f"No home was made: {e}") from None
        say(f"  Made {self.home}. A Run stops at {minutes} minutes{f' or ${usd}' if usd else ''}.")

    def sign_in(self) -> None:
        say("", "3. A model to work with")
        k, self.alone = Kernel(self.home), ""
        without = model_login.missing(k)
        if without:
            self.store(k, supply.program(without).login)
        try:
            command, about = login_check.before_sign_in(k)
        except limits.ConfigError:
            return say("  Not looked at: this home's Kernel config is wrong. The next step says what to fix.")
        if about:
            self.alone = doctor.sia(self.home, command)
            say(*(f"  {line}" for line in about.splitlines()))
            agree("  Sign in now? [y/n] ", "Not signed in.")
            self.store(k, command)
        elif not without:
            say("  Nothing to do: it is stored already.")

    def store(self, k, command: str) -> None:
        self.alone = doctor.sia(self.home, command)
        code, text = model_login.sign_in(k, command)
        if code != runs.EXIT_OK:
            raise Stopped(code, text.strip())
        say(text)

    def check_all(self) -> None:
        self.alone = ""
        say("", "4. Everything together",
            "  These are the checks of `sia doctor`. For the last one the model answers one word, which uses a little of",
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
                          f'  {doctor.sia(self.home, "project", "onboard")} <owner>/<repo> --check "<test command>"'
                          + (f" --folder {shlex.quote(str(self.folder))}" if self.folder else ""))
        there = projects.registered(k)
        if self.folder is None and there:
            self.project = list(there.values())[-1]
            return say(f"  Already on SIA: {', '.join(there)}",
                       "  Orders start from SIA's copy of a project, which does not follow your folder. To see whether it is",
                       f"  behind, or to connect another project: {doctor.sia(self.home, 'start')} <its folder>")
        reach = "reaches nothing outside but its model" if launcher.SYSTEM == "linux" else "can reach the internet"
        about = [
            "  SIA works on its own copy of the project, inside the home. It never writes in your folder: you bring",
            "  finished work in yourself, with one git command. The copy starts from the last commit, so commit first",
            f"  what it should have. The AI that works on it reads all of the copy and {reach}. What it",
            f"  cannot do is in {kernels.entry().parent.parent / 'SECURITY.md'}."]
        if self.folder is None:
            say(*about)
            about = []
            self.folder = ask("  Which folder? ", lambda x: startable(Path(os.path.abspath(_typed(x))), k))
        try:
            plan = self.look(k, about)
        except (onboard.Refused, limits.ConfigError) as e:
            raise Stopped(runs.EXIT_REFUSED, f"Not connected: {str(e).rstrip('.')}.") from None
        self.project, self.alone = plan.p, self.by_hand(plan.p.name)
        notes = [f"  {onboard.told(s, True)}".replace("\n", "\n  ") for s in plan.steps if s.note]
        changes = [f"  {onboard.told(s, True)}" for s in plan.steps if s.change]
        if plan.connected:
            say(f"  Already on SIA, as {plan.p.name}: {self.folder}", *notes)
            if not changes:
                return
            if not (sys.stdin and sys.stdin.isatty()):  # not needed to go on, so nothing stops here
                return say("  SIA's page can list the git worktrees you make there, once SIA knows that the folder is yours:",
                           f"  {doctor.sia(self.home, 'project', 'folder', plan.p.name, str(self.folder))}")
            say(*changes)
            if not ask("  Do that? [y/n: n goes on without it] ", questions.yes, no=""):
                return
        else:
            say("", f"  To connect it as {plan.p.name}, SIA makes these changes, all inside the home:", *changes, *notes)
            agree("  Connect it? [y/n] ", "Not connected.")
        code, text = onboard.connect(k, plan)
        if code != runs.EXIT_OK:
            raise Stopped(code, text)
        if plan.connected:
            return
        say(f"  Connected as {plan.p.name}.")
        try:
            say("", f"  Now SIA tries `{plan.p.check_text}` once, in the sandbox, on its copy. This uses none of your plan.",
                "  Ctrl-C ends only this try.")
            tried = doctor.try_tests(k, plan.p)
        except KeyboardInterrupt:
            tried = doctor.Check(None, "you stopped it, so nobody knows yet whether it passes")
        say(*doctor.shown([tried]))
        if not tried.ok:
            say("  SIA merges nothing into its copy until this passes there. To register another command:",
                f"  {self.alone}")

    def init_line(self, home: Path) -> str:
        """The command that only makes this home; "" where none can be made."""
        try:
            new_or_home(home, self.agent.name)
        except ValueError:
            return ""
        agent = [] if self.agent.name == supply.FIRST else ["--agent", self.agent.name]
        return f"{doctor.sia(None, 'init', str(home), *agent)} --minutes N{' --usd N' if self.agent.dollars else ''}"

    def by_hand(self, name: str | None) -> str:
        """The command that connects the folder, or gives it another test command."""
        named = ["--name", name] if name and name != onboard.slug(self.folder.name) else []
        return f'{doctor.sia(self.home, "project", "onboard", str(self.folder), *named)} --check "<test command>"'

    def look(self, k, about: list[str]) -> onboard.Plan:
        """The plan for the folder, with what only the person knows asked for when it is missing."""
        name, check, same = None, None, False
        while True:
            self.alone = self.by_hand(name)
            try:
                return onboard.look(k, str(self.folder), name, check, same=same)
            except onboard.NeedsSame as e:
                say("", f"  {e.parted}.")
                same = ask("  Is it the same project? [y/n: n asks for another name] ", questions.yes, no="")
                if not same:
                    name = ask("  A short name for this project: ", _name)
            except onboard.NeedsName as e:
                say("", f"  {e}.")
                name = ask("  A short name for this project: ", _name)
            except onboard.NeedsCheck:
                say(*about, "",
                    "  SIA tests each change with one command of yours, in a sandbox. It merges the change into its copy only",
                    "  when the command exits with 0. The command sees the files that git holds. It does not see",
                    "  node_modules, a virtual environment or programs in your home folder. No shell runs it: for more",
                    "  than one step, such as installing packages first, name a script in the project.")
                check = ask("  Which command tests the project, such as python3 -m unittest? ", self.command)

    def command(self, answer: str) -> str:
        """The test command as typed; ValueError for one that cannot run: it has shell syntax, or no such program."""
        words = shlex.split(answer)
        if not words:
            raise ValueError("SIA needs a command that says whether a change is good.")
        if found := SHELL.search(QUOTED.sub("", answer)):
            raise ValueError(f"No shell runs it, so {found[0]} would not work. Put the steps in a script and name the "
                             "script.")
        if re.match(r"\w+=", words[0]):
            raise ValueError(f"No shell runs it, so write it as: env {answer}")
        if not doctor.sandbox_has(Kernel(self.home), words[0], self.folder):
            raise ValueError(f"The sandbox finds no program {words[0]}. It has the system's programs, Homebrew's on macOS, and "
                             "the scripts in your project.")
        return answer

    def first_order(self) -> None:
        k, p = Kernel(self.home), self.project
        desk = desks.named(k, p.name) if p.own_queue else desks.sia(k)
        number = "<the number it gave>" if desk.gh.list_issues() else desk.show(1).lstrip("#")
        copy = project_tree.local_copy(k, p.name)
        into = shlex.quote(str(self.folder)) if self.folder else "<your project folder>"
        home = [] if doctor.needs_no_name(self.home) else [f"    export SIA_HOME={shlex.quote(str(self.home))}"]
        alias = [] if doctor.sia() == "sia" else [f"    alias sia={shlex.quote(doctor.sia())}"]
        use = "These two lines make `sia` a command in this terminal. To keep it, add them" if home and alias else \
              "This line makes `sia` a command in this terminal. To keep it, add it" if alias else \
              "This line tells `sia` in this terminal which home to use. To keep it, add it"
        say("", "6. Your first Order", f"  SIA is ready for {p.name}. Nothing runs before you approve it.", "")
        then, run, after = "file it and approve it", [], ["  SIA takes it at once, and each one that you approve later."]
        if self.background(k):
            pass
        elif k.run_lock_held():  # a second one would not start
            after = ["  SIA runs already and takes it, as long as it stays up. `sia service start` has the system keep it running."]
        else:
            then, run, after = "file it, approve it and run it", ["    sia serve --until-idle"], [
                "  To keep SIA working, type `sia serve` instead: it stays up and takes each Order you approve.",
                "  `sia service start` has the system do that."]
        say(*([f"  {use} to your shell's start-up", "  file:", *home, *alias, ""] if home or alias else []),
            "  Write the Order in a file, order.md, in the folder where you type these commands: one thing to change,",
            f"  where it is, and what counts as done. SIA works from this text alone. Then {then}:",
            f'    sia order add --project {p.name} --title "<the change in one line>" --body-file order.md',
            f"    sia approve {number}", *run, "", *after, "",
            f"  Approval locks the text. The Run uses your plan and stops at {_caps(k.config.raw())}.",
            f"  `sia status` says how it goes, and `sia changes {number}` what it changed. Then bring it into your folder:",
            f"    git -C {into} pull --no-rebase --no-edit {shlex.quote(str(copy))} {p.branch}", "")
        say(*(["  To watch all this in your browser, click SIA among your apps."] if self.app() else [
            "  To watch all this in your browser, type this in a second terminal and leave it running. It needs Node.js:",
            f"    {doctor.sia(self.home, 'open')}"]))

    def background(self, k: Kernel) -> bool:
        """Whether SIA takes an approved Order without another command. Where the system does not keep it running yet, the person is
        asked whether it shall; a no leaves everything as it is. SIA in a terminal of theirs ends with that, or before."""
        if service.resident(k):
            return True
        try:
            if not os.isatty(0) or not ask("  Keep SIA running in the background? It takes each Order that you approve, and is back when you "
                                           "log in after a restart. `sia stop` ends it. [y/n, Enter for y] ", questions.yes, "y", no=""):
                return False
        except KeyboardInterrupt:
            say("")
            return False
        try:
            code, text = service.command(k, "start")
        except KeyboardInterrupt:
            say("", "  SIA may be starting in the background now. `sia service status` says so, and `sia stop` stops it.", "")
            return service.resident(k)
        say(*(f"  {line}" for line in text.splitlines()), "")
        return code == runs.EXIT_OK

    def app(self) -> bool:
        """Whether a click opens the page of this home, once the person who has no app was asked for one. All else is done by
        now, so nothing here ends in anything but a yes or a no."""
        if not desktop.here():
            return False
        try:
            other = desktop.opens()
            if other is None and os.isatty(0) and not console.no_node() and ask(
                    "  Put SIA among your apps, so that a click opens its page? The page comes from GitHub, and is kept in "
                    "~/.sia-open. [y/n, Enter for y] ", questions.yes, "y", no=""):
                desktop.put(self.home)
                say("")
            elif other not in (None, self.home):
                say(f"  SIA among your apps opens another home, {other}. To have it open this one: "
                    f"{doctor.sia(self.home, 'open', '--app')}")
            return desktop.opens() == self.home
        except console.Refused:  # this computer has no apps, or one of that name that is not SIA's
            return False
        except KeyboardInterrupt:
            say("")
            return False


# ---------------------------------------------------------------- answers

def _full(path: str) -> Path:
    return Path(os.path.realpath(os.path.expanduser(path)))


def new_or_home(folder: Path, agent: str) -> Path:
    """A folder that can become a home for this agent program, or is a home; ValueError for anything else."""
    if doctor.is_home(folder):
        return folder
    if why := doctor.no_new_home(folder, agent):
        raise ValueError(why)
    if folder.exists() and (not folder.is_dir() or any(folder.iterdir())):
        raise ValueError(f"{folder} holds something else already. Name a new folder, or a home that SIA made.")
    return folder


def _home(answer: str, agent: str) -> Path:
    if answer.lower() in ("y", "yes"):
        raise ValueError(f"Write a folder, or press Enter for {doctor.USUAL_HOME}.")
    return new_or_home(_full(_typed(answer)), agent)


def _typed(answer: str) -> str:
    if not answer:
        raise ValueError("Write the folder's path.")  # an empty one would be this folder, which is often SIA's clone
    return questions.path(answer)


def _caps(raw: dict) -> str:
    """The caps of one Run that can bind in this home, as a person reads them."""
    programs = [supply.program(p) for p in sorted(agents.from_config(limits.agent_of(raw)).programs)]
    tokens = [f"{raw[p.settings]['limits']['per_run']:,} tokens" for p in programs if p.name in agents.GATEWAY_SETTINGS]
    dollars = [f"${raw['limits']['per_attempt_usd']}"] if any(p.dollars for p in programs) else []
    return " or ".join([f"{raw['limits']['per_attempt_minutes']} minutes", *dollars, *tokens])


class AnotherFolder(ValueError):
    """Nothing done in this folder makes SIA start from it: another one has to be named."""


def startable(folder: Path, k: Kernel | None) -> Path:
    """A project folder SIA can start from; ValueError with what to do for anything else. k: None while there is no home yet."""
    if not folder.is_dir():
        raise AnotherFolder(f"There is no folder {folder}.")
    try:
        if why := project_tree.agents_folder(k, folder):
            raise AnotherFolder(f"{why}.")
    except limits.ConfigError as e:
        raise ValueError(f"Cannot read {folder}: {e}") from None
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
