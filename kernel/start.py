"""`sia start [project folder]` (protected Kernel): from a fresh clone to a person's own project on SIA, one question
at a time.

Each step is the code of the command that does it alone, with its questions asked: doctor's checks, `sia init`, the login
of the program that works (`sia cursor-login` for one), `sia project onboard`. Whether a step is done is read from the home
each time and never noted down, so running it again carries on where the last run stopped.

`--agent` names the program that does the work. In a home where another one does, the one named takes over: everything is
checked with the home's config as it would be then (Guide.kernel), and after a yes one write of the seats is the switch.

What stays the person's: the caps, the model, the test command, every yes, and the first Order. It approves nothing,
starts no Run and turns nothing on. "n" at any question stops it, and so does a shell without a terminal, where nothing
can be asked.
"""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import re
import shlex
import sys
import textwrap
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import urlsplit

from kernel import agents, config, console, desks, desktop, doctor, keeper, kernels, launcher, limits, login_check, model_login
from kernel import new_folder, onboard, project_tree, projects, questions, runs, seats, service, supply
from kernel.questions import Stopped, agree, ask, positive, say
from kernel.supervisor import Kernel


def options(p: argparse.ArgumentParser) -> None:
    p.add_argument("project", nargs="?", help="your project's folder; left out, it asks")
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
    """home: "" when there is none yet and nobody named one. agent: the program that they named."""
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
            say(f"{self.agent.plain} does the work. To use another program instead, stop and run its line:",
                *(f"  {p.plain} ({p.family_plain}): {doctor.sia(self.home, *self.words(p.name))}"
                  for p in map(supply.program, supply.STARTERS[1:])))
        self.check_machine()
        self.make_home()
        self.sign_in()
        self.check_all()
        if self.take_over() and self.folder is None and projects.registered(Kernel(self.home)):
            return  # that was all they asked for
        self.connect()
        self.first_order()

    def there(self) -> bool:
        return self.home is not None and doctor.is_home(self.home)

    def kernel(self, before: list[dict] | None = None) -> Kernel:
        """The home's Kernel. While the program that they named is still to take over, its config is the one from then on. before: the
        seats of before, once others are written."""
        k = Kernel(self.home)
        if self.named:
            k.config = config.Config(k.kernel_dir, lambda raw: handed_to(k, self.agent.name, raw, before))
        return k

    def takes_over(self, before: list[dict] | None = None) -> bool:
        """Whether they named another program than the one that does the work in their home. True while its settings cannot be read."""
        if not self.named or not self.there():
            return False
        now = Kernel(self.home).config.raw()
        return not now or self.kernel(before).config.raw() != now

    def again(self) -> str:
        return doctor.sia(self.home, *self.words())

    def words(self, agent: str = "") -> list[str]:
        """The agent is named for a home that is still to be made, unless it is the usual one, and for one where it is still to take over."""
        agent = agent or self.agent.name
        return ["start", *(["--agent", agent] if (self.takes_over() if self.there() else agent != supply.FIRST) else []),
                *([str(self.folder)] if self.folder else [])]

    def hand_over(self) -> None:
        """A home with a Kernel of its own is that Kernel's to set up (no return)."""
        if self.home:
            kernels.hand_over(["--home", str(self.home), *self.words()])

    def check_machine(self) -> None:
        say("", "1. This machine")
        how = f"Install it: {self.agent.install}"  # no config yet to name another file in
        if self.there():
            Kernel(self.home).config.read_machine()  # it can name the program's file
            how = agents.install_fix(self.agent.name)
        fix = f"{how}\n{self.agent.whose}".strip()
        checks = [*doctor.machine(), *([] if self.there() and not self.takes_over() else [doctor.installed(self.agent.name, fix)])]
        say(*doctor.shown(checks))
        if any(c.ok is False for c in checks):
            raise Stopped(runs.EXIT_REFUSED, "This machine lacks something SIA needs. Nothing was changed.")
        if self.folder:
            try:
                self.take_folder(lambda: startable(self.folder, Kernel(self.home) if self.there() else None))
            except ValueError as e:
                self.folder = None if isinstance(e, AnotherFolder) else self.folder
                raise Stopped(runs.EXIT_REFUSED, f"{e}", "Nothing was changed.") from None

    def take_folder(self, named) -> None:
        """The project's folder is the one that named() gives. Where only its first commit is missing, the person is asked for a yes to that."""
        try:
            self.folder = named()
        except onboard.NeedsCommit as e:
            self.folder = e.folder
            self.alone = doctor.sia(self.home, "project", "first-commit", str(self.folder)) if self.there() else ""
            say("", *(textwrap.fill(x, 108, initial_indent="  ", subsequent_indent="  ") for x in (f"{e.says}.", e.holds.told())))
            agree("  Make this first commit? [y/n] ", f"No commit was made, and nothing changed in {self.folder}.")
            try:
                new_folder.make(self.folder, e.holds)
            except limits.ConfigError as failed:
                raise Stopped(runs.EXIT_REFUSED, f"{failed}") from None
            say(f"  {e.holds.made(self.folder)}")

    def make_home(self) -> None:
        say("", "2. A home for SIA")
        if self.takes_over():
            try:
                Kernel(self.home).config.whole()
            except config.Unchanged as e:
                raise Stopped(runs.EXIT_REFUSED, f"{e}: {self.home / 'kernel' / 'config.json'}. Correct it first.") from None
            self.not_over()
            return say(f"  Already there: {self.home}", f"  {self.says_who()} in it. {self.agent.plain} is tried first, and you are "
                       "asked before it takes over.")
        if self.there():
            return say(f"  Already there, and left as it is: {self.home}", *([f"  {self.says_who()} in it."] if self.named else []))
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
        minutes = ask("  Minutes a Run may take, such as 60: ", positive)
        usd = self.dollars() if self.agent.dollars else None
        proxy, names = None, doctor.shell_proxy_names()
        if names or self.agent.service:
            say("", f"  Your shell sets {', '.join(names)}. SIA uses only a proxy that you name here." if names else
                f"  Some machines reach {urlsplit(self.agent.service).hostname} only through an HTTP proxy.")
            proxy = ask("  HTTP proxy, as http://HOST:PORT (Enter to connect directly): ", model_login.http_proxy)
        try:
            doctor.make_home(self.home, usd, minutes, proxy, self.agent.name)
        except (limits.ConfigError, OSError) as e:
            self.home = None  # to go on is to choose again
            raise Stopped(runs.EXIT_REFUSED, f"No home was made: {e}") from None
        say(f"  Made {self.home}. A Run stops at {minutes} minutes{f' or ${usd}' if usd else ''}.")

    def dollars(self, kept: str = "") -> int | float:
        say("  The other cap counts tokens at public prices. What you spend is your plan's usage, not these dollars.")
        return ask(f"  Dollars a Run may reach{f' (Enter keeps {kept})' if kept else ', such as 5'}: ", positive, kept)

    def sign_in(self) -> None:
        say("", "3. A model to work with")
        k, self.alone = self.kernel(), ""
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
        found = doctor.checks(self.kernel())
        failed, notes = ([c for c in found if c.ok is ok] for ok in (False, None))
        if failed:
            more = doctor.shown(failed[1:]) if self.takes_over() else [  # `sia doctor` looks at the one that works now
                f"  {len(failed) - 1} more failed. This lists them all: {doctor.sia(self.home, 'doctor')}"]
            raise Stopped(runs.EXIT_FAILED, "This has to be fixed first:", *doctor.shown(failed[:1]), *(more if failed[1:] else []))
        say(f"  ok    all {len(found) - len(notes)} checks passed")
        if notes:
            say("  Worth knowing, but not needed to go on:", *doctor.shown(notes))

    def at_work(self) -> list[str]:
        """The programs that do the work in the home now, each once; [] when its config does not say."""
        try:
            slots = agents.slots_of(Kernel(self.home).config.raw().get("agent"))
        except limits.ConfigError:
            return []
        return list(dict.fromkeys(s[r] for s in slots for r in agents.ROLES if s[r] in supply.PROGRAMS))

    def says_who(self) -> str:
        names = [supply.program(x).plain for x in self.at_work()] or ["No program that SIA knows"]
        return f"{' and '.join(filter(None, (', '.join(names[:-1]), names[-1])))} do{'' if names[1:] else 'es'} the work"

    def not_over(self) -> list[str]:
        """The Runs that began with another program than the one they named and are not over. A seat behind the new ones is kept for
        these. Refused (no return) where that cannot be: with seats for Agencies none can be added, and while the program of any seat
        cannot start, SIA starts no Run at all."""
        k = Kernel(self.home)
        raw, new = k.config.raw(), self.agent
        slots = agents.slots_of(raw.get("agent"))
        began = {a["id"]: pairs for a in k.runs.current() if (pairs := seats.others_of(new.name, [a], slots))}
        why, named = "", {name for pairs in began.values() for pair in pairs for name in pair.values()} - {new.name}
        if began and any("agency" in s for s in slots):
            why = "need the seats of the program that they began with"
        with contextlib.suppress(limits.ConfigError):  # the checks say what is wrong
            for name, x in agents.from_config(limits.agent_of(raw)).adapters.items():
                if name in named and (unready := x.unready(k)):
                    why = why or f"need {supply.program(name).plain}, which cannot start: {unready.why.rstrip('.')}"
            if (name := supply.LOGINS.get(login_check.before_sign_in(k)[0])) in named:
                why = why or f"need {supply.program(name).plain}, for which SIA has no login"
        if why:
            raise Stopped(runs.EXIT_REFUSED, f"{new.plain} cannot take over yet. Runs that are not over {why}. These are {', '.join(began)}.",
                          "`sia status` says how they stand, and `sia abandon <number>` gives one up.")
        return list(began)

    def take_over(self) -> bool:
        """The program that they named gets all the work, now that it was tried here. False when it has it already."""
        if not self.takes_over():
            return False
        k, new, who, began = Kernel(self.home), self.agent, self.says_who(), self.not_over()
        raw = k.config.raw()
        slots, places = agents.slots_of(raw.get("agent")), raw.get("parallel_attempts", 1)
        back = [x for x in self.at_work() if x != new.name]  # one program did all the new work, and a command names it
        back = back if back in ([x] for x in supply.STARTERS) and len({s[r] for s in slots[:places] for r in agents.ROLES}) == 1 else []
        model = agents.GATEWAY_SETTINGS[new.name](raw.get(new.settings)).model if new.name in agents.GATEWAY_SETTINGS else ""
        judged, (judge, asked) = _judge(raw), _judge(self.kernel().config.raw())
        say("", f"  {who} now. {new.plain} can take over{', with ' if model else ''}{model}.",
            *([f"  Runs that began before end as they began: {', '.join(began)}. Their program keeps a seat for that, and new work goes",
               f"  there only while {new.plain} can do none. The same command takes that seat away later."] if began else []),
            *([f"  The keeper, which judges Orders for you, then asks {asked or supply.program(judge).plain} too."]
              if judge and (judge, asked) != judged else []),
            *([] if back and not slots[places:] else [
                "  No command brings back exactly the seats of now. This is agent.slots in the Kernel config; keep it, should you want",
                f"  it again: {json.dumps(slots)}"]),
            "  All other settings stay.")
        usd = self.dollars(str(raw["limits"].get("per_attempt_usd", ""))) if new.dollars else None
        agree(f"  Shall {new.plain} do all the work from now on? [y/n] ", f"{who}, as before.")
        try:
            while True:
                with k.config.rewrite() as raw:
                    self.not_over()  # as a Run may have begun while the person read
                    changed = handed_to(k, new.name, raw, slots)
                    if usd:
                        changed = {**changed, "limits": {**changed["limits"], "per_attempt_usd": usd}}
                    config.check(k.config.real, lambda _: changed)
                    raw.update(changed)
                if not self.takes_over(slots):  # else one began just now, by the seats of before
                    break
        except (limits.ConfigError, config.Unchanged) as e:
            raise Stopped(runs.EXIT_REFUSED, f"{who}, as before. {limits.refusal_reason(e)}") from None
        except OSError as e:
            raise Stopped(runs.EXIT_REFUSED, f"{who}, as before. The settings cannot be written ({e.strerror}).") from None
        say(f"  {new.plain} does all the work now. If SIA is running, its next Run goes by this.",
            *(["  To change back:", f"    {doctor.sia(self.home, 'start', '--agent', *back)}"] if back else []))
        return True

    def connect(self) -> None:
        say("", "5. Your project")
        k = Kernel(self.home)
        k.config.read_machine()
        there = projects.registered(k)
        if self.folder is None and there:
            self.project = list(there.values())[-1]
            return say(f"  Already on SIA: {', '.join(there)}",
                       f"  To connect another project: {doctor.sia(self.home, 'start')} <its folder>")
        if self.folder is None:
            self.take_folder(lambda: ask("  Which folder? ", lambda x: startable(Path(os.path.abspath(_typed(x))), k)))
        try:
            plan = self.look(k)
        except (onboard.Refused, limits.ConfigError) as e:
            raise Stopped(runs.EXIT_REFUSED, f"Nothing changed: {str(e).rstrip('.')}.") from None
        self.project, self.alone = plan.p, self.by_hand(plan.p.name)
        notes = [f"  {onboard.told(s, True)}".replace("\n", "\n  ") for s in plan.steps if s.note and s.text != self.told]
        changes, asks = [f"  {onboard.told(s, True)}" for s in plan.steps if s.change], any(s.change and not s.by_itself for s in plan.steps)
        if plan.connected:
            say(f"  Already on SIA, as {plan.p.name}: {self.folder}", *notes)
            if asks and not (sys.stdin and sys.stdin.isatty()):  # not needed to go on, so nothing stops here
                say("  SIA did not do this yet, as nobody can be asked here:", *(f"  - {s.text}" for s in plan.steps if s.change),
                    "  This does it:", f"  {doctor.sia(self.home, 'project', 'onboard', str(self.folder))}")
                changes = []
            say(*changes)
            if changes and asks and not ask("  Do that? [y/n: n goes on without it] ", questions.yes, no=""):
                changes = []
        else:
            say("", f"  To connect it as {plan.p.name}, SIA makes these changes{'' if plan.p.saves else ', all inside the home'}:", *changes, *notes)
            agree("  Connect it? [y/n] ", "Not connected.")
        if changes:
            code, text = onboard.connect(k, plan)
            if code != runs.EXIT_OK:
                raise Stopped(code, text)
        if not plan.connected:
            say(f"  Connected as {plan.p.name}.")
        if all(seen["name"] != plan.p.name for seen in projects.tests_to_pass(k)):
            return
        try:
            say("", f"  Now SIA tries `{plan.p.check_text}` once, in the sandbox, on its copy. This uses none of your plan.",
                "  Ctrl-C ends only this try.")
            passed, says, missed = doctor.try_tests(k, plan.p)
        except KeyboardInterrupt:
            passed, says, missed = None, "You stopped it, so nobody knows yet whether it passes.", None
        says = ("It passed. " if passed else "") + says
        say(*doctor.shown([doctor.Check(passed or None, says.replace("\n", "\n    "))]))
        if not passed:
            repaired, again = (("repaired it", ("project", "try", plan.p.name)) if plan.p.saves else
                               ("committed a repair", ("start", str(self.folder))))
            say(f"  SIA merges nothing into its copy until this passes there. Once you have {repaired} in your folder, this",
                "  takes it and tries again:", f"  {doctor.sia(self.home, *again)}",
                "  To register another command:", f"  {self.alone}",
                *(f"  {line}" for says, command in projects.about_packages(k, plan.p.name, missed)
                  for line in (says, *([doctor.sia(self.home, *command)] if command else []))))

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

    def look(self, k) -> onboard.Plan:
        """The plan for the folder, with what only the person knows asked for when it is missing."""
        name, check, same, self.told = None, None, False, ""
        while True:
            self.alone = self.by_hand(name)
            try:
                return onboard.look(k, str(self.folder), name, check, same=same)
            except onboard.NeedsSame as e:
                say("", f"  {e.says}.")
                same = ask("  Is it the same project? [y/n: n asks for another name] ", questions.yes, no="")
                if not same:
                    name = ask("  A short name for this project: ", _name)
            except onboard.NeedsName as e:
                say("", f"  {e.says}.")
                name = ask("  A short name for this project: ", _name)
            except onboard.NeedsCheck as e:
                if not self.told:  # it says what to commit first
                    self.told = onboard.what_sia_does("", project_tree.only_sia(project_tree.folder_at(self.folder)))
                    say("", *(textwrap.fill(f"{x}.", 108, initial_indent="  ", subsequent_indent="  ") for x in [self.told]))
                say("", textwrap.fill(f"{e.says}.", 108, initial_indent="  ", subsequent_indent="  "))
                command, where = e.found or ("true", "")  # true: there are no tests yet
                asked = f"? (Enter for {command}, going by {where})" if where else ", such as python3 -m unittest? (Enter if it has no tests yet)"
                check = ask(f"  Which command tests the project{asked} ",
                            lambda typed: projects.test_command(k, typed, (self.folder.resolve(), "HEAD")) and typed, command)

    def first_order(self) -> None:
        k, p = Kernel(self.home), self.project
        desk = desks.orders_of(k, p)
        number = desk.show("<number>").lstrip("#") if not desk.here else "<the number it gave>" if desk.gh.list_issues() else desk.show(1).lstrip("#")
        home = [] if doctor.needs_no_name(self.home) else [f"    export SIA_HOME={shlex.quote(str(self.home))}"]
        alias = [] if doctor.sia() == "sia" else [f"    alias sia={shlex.quote(doctor.sia())}"]
        use = "These two lines make `sia` a command in this terminal. To keep it, add them" if home and alias else \
              "This line makes `sia` a command in this terminal. To keep it, add it" if alias else \
              "This line tells `sia` in this terminal which home to use. To keep it, add it"
        passes = all(seen["name"] != p.name for seen in projects.tests_to_pass(k))
        say("", "6. Your first Order", (f"  SIA is ready for {p.name}." if passes else
                                        f"  SIA merges nothing for {p.name} until its test command passes.")
            + " Nothing runs before you approve it.", "")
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
            *(["  Write the Order in a file, order.md, in the folder where you type these commands: one thing to change,",
               f"  where it is, and what counts as done. SIA works from this text alone. Then {then}:",
               f'    sia order add --project {p.name} --title "<the change in one line>" --body-file order.md',
               f"    sia approve {number}"] if desk.here else [
               "  An Order is one thing to change, where it is, and what counts as done. SIA works from this text alone.",
               f"  To file it, {onboard.how_to_file(k, k.config.raw(), p)}."]), *run, "", *after, "",
            f"  Approval locks the text. The Run uses your plan and stops at {_caps(k.config.raw())}.",
            f"  `sia status` says how it goes, and `sia changes {number}` what it changed" + (". Then bring it into your folder:" if p.here else
                                                                                         " and where its pull request is."),
            *([f"    sia project bring {p.name}"] if p.here else []), "")
        say(*(["  To watch all this in your browser, click SIA among your apps.", f"  You find it so: {desktop.find()}."] if self.app() else [
            "  To watch all this in your browser, type this in a second terminal and leave it running:",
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
            if other is None and os.isatty(0) and ask(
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


def handed_to(k, program: str, raw: dict, before: list[dict] | None = None) -> dict:
    """The Kernel config raw with all the work given to this program (seats.handed_to), and raw itself when it is written wrong: the
    checks say how. before: the seats that the Runs of now began by, when raw has others already. The keeper is given this program's
    model when it could judge before and none of those that new work takes first could now: whoever judges for a person is named by one
    (agents.asked_model), and they named this one."""
    section, agent, places = supply.program(program).settings, raw.get("agent"), raw.get("parallel_attempts", 1)
    try:
        had = agents.slots_of(agent)
    except limits.ConfigError:
        return raw
    if not isinstance(places, int):
        return raw
    slots = seats.handed_to(program, places, had, seats.others_of(program, k.runs.current(), before or had))
    if slots == had:
        return raw
    rest = {x: value for x, value in agent.items() if x != "adapter"} if isinstance(agent, dict) else {}
    new = {**raw, "agent": {**rest, "slots": slots}}
    if _judge(raw)[0] and not _judge({**new, "agent": {**rest, "slots": slots[:places]}})[0]:
        with contextlib.suppress(limits.ConfigError):  # none yet, or written wrong
            own = agents.GATEWAY_SETTINGS[program](raw.get(section))
            new[section] = {**raw[section], "models": {**own.models, launcher.KEEPER: own.model}}
    return new


def _judge(raw: dict) -> tuple[str | None, str]:
    """Who judges Orders for the person (keeper.judge); nobody while the keeper is off."""
    if keeper.settings(raw)[0].mode == "off":
        return None, ""
    return keeper.judge(SimpleNamespace(agent=limits.agent_of(raw), parallel_attempts=raw.get("parallel_attempts", 1)))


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
    """A project folder SIA can start from. NeedsCommit for one that only lacks its first commit; ValueError with what to do for anything else.
    k: None while there is no home yet."""
    if not folder.is_dir():
        raise AnotherFolder(f"There is no folder {folder}.")
    try:
        onboard.start_of(k, folder)
    except onboard.NeedsCommit:
        raise
    except onboard.Refused as e:
        raise AnotherFolder(f"{e}.") from None
    except limits.ConfigError as e:
        raise ValueError(f"Cannot read {folder}: {e}") from None
    return folder


def _name(answer: str) -> str:
    if not (name := onboard.slug(answer)):
        raise ValueError("Use a to z, digits and hyphens.")
    return name
