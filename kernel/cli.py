"""SIA's command line (the Kernel part). _parser says in one line what each command is for, and GUIDE under which heading a
person finds it. `sia` alone prints the first of them on one page, `sia help --all` prints every one.

A word that is no command of the Kernel is a command of SIA's own part (ADR-0015).
Exit status: 0 done, 1 failed, 2 refused (for example, limits not filled in), 3 stopped partway (stopped, at a limit,
or waiting for the decision maker).
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from kernel import decision, desks, keeper, kernel_flow, kernels, onboard, own_commands, own_folder, publish, tidy, version_flow
from kernel import changes, console, demo, desktop, doctor, model_login, runs, service, sia_switch, start, status, supply, wish
from kernel.supervisor import Kernel


HALF_CHARACTER = ("Nothing ran and nothing was recorded: the command line holds half a character (a multibyte character was cut, "
                  "which often happens when you delete or paste text in a terminal). Type the text again in full and run it again.")


def _cut_in_half(arg: str) -> bool:
    """A multibyte character cut in half reaches Python as a lone surrogate. No record can store one: writing it
    fails halfway (`sia answer` left kernel/channel/inbox.<pid>.tmp behind), so such an argument stops here."""
    try:
        arg.encode("utf-8")
    except UnicodeEncodeError:
        return True
    return False


def _order(text: str):
    """An Order's number: 541 is SIA's, my-app#3 is in a project's own queue."""
    try:
        name, n = desks.parse(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"{text} is not an Order number (for example 541; for a project, write my-app#3)") from None
    return n if name == desks.SIA else f"{name}#{n}"


def _overruled(text: str):
    """A number to overrule: 1 is a triage record number, my-app#3 is an Order in a project's own queue."""
    return int(text) if text.isdecimal() else _project_order(text)


def _project_order(text: str) -> str:
    order = _order(text)
    if isinstance(order, int):  # #3, sia#3: SIA's Orders are still overruled by triage record number; do not guess
        raise argparse.ArgumentTypeError(f"{text} is not recognized: for an Order of SIA's, write the number that it has "
                                         "in the list at the end of sia inbox")
    return order


class _Version(argparse.Action):
    """`sia --version`, worked out only when asked: for a checkout it asks git."""

    def __call__(self, parser, namespace, values, option_string=None):
        print(kernels.about())
        parser.exit()


def _columns() -> int:
    """How wide the terminal is; 0 for a pipe or a file."""
    return (os.get_terminal_size(sys.stdout.fileno()).columns or 80) if sys.stdout.isatty() else 0


ABOUT = """SIA is a software factory on your computer. You write down what you want as an
Order and say yes. SIA builds it, reviews it, runs your tests and hands you the
finished change."""
# Each heading, what `sia` alone shows under it, and what `sia help --all` adds. What a command is for stands in _parser.
GUIDE = {
    "Begin": (("demo", "start <project folder>", "open"),
              ("init <home>", *supply.LOGINS)),
    "Give it work": (("order add", "approve <N>", "order drop <N>"),
                     ("order hold <N>", "order back <N>", "order first <N>", "order list", "order write", "run \"<request>\"", "project", "line")),
    "See and answer": (("status", "inbox", "changes <N>", "lines"),
                       ("answer <item> \"<answer>\"", "accept <item>", "reject <item> \"<why>\"", "overrule <N>", "triage",
                        "triage-note", "keeper")),
    "Keep it running": (("serve", "service start", "pause", "rollback <version>", "doctor"),
                        ("unpause", "stop", "resume", "abandon", "tidy", "publish", "versions")),
    "Change SIA's Kernel": ((), ("switch-kernel", "switch-sia", "kernel-pending", "approve-kernel", "reject-kernel",
                                 "reopen-kernel-line")),
}
# Commands of SIA's own part that a person looks for on the same page: what each is for, what may follow it, and what that does.
OWN = {"lines": ("The Lines, and the stations of each", "[<name>]", "With the name of a Line: what each of its stations does"),
       "versions": ("What each version of SIA's own part changed", "[--all]", "It shows the 10 newest, and with --all every one")}


def _help(words: list[str]) -> int:
    """`sia`, `sia help`, `sia help --all` and `sia help order drop`. The page comes from the SIA that is installed, so it is
    there with no home and with a damaged one."""
    _, commands, what = _parser()
    names = [word for word in words if word not in ("--all", "help")]
    if not names:
        print(_guide({**what, **{name: text for name, (text, *_) in OWN.items()}}, "--all" in words), flush=True)
        return 0
    if names[0] in commands:
        return _main([*names, "--help"])
    if names[0] in OWN:
        text, form, more = OWN[names[0]]
        print(f"usage: sia {names[0]} {form}\n\n{text}. {more}.", flush=True)
        return 0
    print("There is no such command. `sia help --all` lists every command.", flush=True)
    return runs.EXIT_REFUSED


def _guide(what: dict[str, str], every: bool) -> str:
    """The page of `sia`: what SIA is, and under each heading of GUIDE what a person types and what it is for."""
    shown = {heading: front + (more if every else ()) for heading, (front, more) in GUIDE.items()}
    wide = max(len(form) for forms in shown.values() for form in forms)
    parts = ["\n".join([heading, *(f"  sia {form:<{wide}}  {what[_named(form)]}" for form in forms)])
             for heading, forms in shown.items() if forms]
    last = ["`sia help <command>` says more about one" + ("." if every else ", and `sia help --all` lists every one."),
            f"The commands work on the SIA home at {os.environ.get('SIA_HOME') or doctor.USUAL_HOME}. For another one, write",
            "`sia --home <folder> <command>`, or name it in SIA_HOME."]
    if every:
        last.append("`sia --version` says which SIA this is.")
    if (here := doctor.sia()) != "sia":
        last.append(f"Here `sia` is: {here}")
    return "\n\n".join([ABOUT, *parts, "\n".join(last)])


def _named(form: str) -> str:
    """The command in a form of GUIDE: `order drop` in `order drop <N>`, `service` in `service start`."""
    words = form.split(" ")
    return " ".join(words[:2]) if words[0] == "order" else words[0]


# The options of `sia project` that each action takes.
PROJECT_OPTIONS = {"onboard": ("check", "branch", "queue", "seats", "line", "folder", "same", "public", "dry_run", "json", "as_name"),
                   "first-commit": ("json",), "add": ("check", "branch"), "try": ("json",), "bring": ("json",), "leave-out": ("json",),
                   "offer": ("json",)}
# What onboard's say of a project that is connected already.
CONNECTED = {"folder": "folder <name> <your folder>", "public": "public <name> yes", "queue": "queue <name> own", "line": "line <name> <Line>"}


def _not_with(args, more: list[str], argv: list[str]) -> str:
    """What was typed after `sia project <action>`, in argv, that this action does nothing with; "" when it takes all of it. `more` are
    the words that no option takes. An older Python has the first of them there too, and a newer one takes it for args.repo."""
    apart = [args.repo] * (args.action == "onboard" and args.repo is not None) + more
    if apart := " ".join(sorted(apart, key=argv.index)) if args.check else "":
        return f"{apart} stands apart from the test command. Put the whole command in quotes, such as --check \"{args.check} {apart}\"."
    if args.repo is not None and args.action in ("onboard", "first-commit", "try", "bring", "remove", "list"):
        return f"`sia project {args.action}` does nothing with {args.repo}."
    for name in dict.fromkeys(name for takes in PROJECT_OPTIONS.values() for name in takes):
        if getattr(args, name) not in ("", None, False) and name not in PROJECT_OPTIONS.get(args.action, ()):
            option = "--" + {"as_name": "name", "dry_run": "dry-run"}.get(name, name)
            takes_it = [f"`sia project {x}`" for x, takes in PROJECT_OPTIONS.items() if name in takes]
            goes_with = " or ".join(filter(None, (", ".join(takes_it[:-1]), takes_it[-1])))
            return f"{option} goes with {goes_with}." + (
                f" For a project that is connected already, write `sia project {CONNECTED[name]}`." if name in CONNECTED else "")
    return ""


def _parser() -> tuple[argparse.ArgumentParser, dict, dict[str, str]]:
    """The parser, the Kernel's commands, and what each is for in one line, which is also how its own help begins."""
    what: dict[str, str] = {}
    p = argparse.ArgumentParser(prog="sia")
    p.add_argument("--home", help="SIA home (the Kernel config, delivery record and workspaces live here). "
                                  f"Without it: SIA_HOME, else {doctor.USUAL_HOME}")
    p.add_argument("--version", action=_Version, nargs=0,
                   help="which SIA this is; with --home or SIA_HOME, which Kernel that home runs")
    sub = p.add_subparsers(dest="cmd", required=True, metavar="<command>")

    def command(name: str, text: str, more: str = "", under=sub) -> argparse.ArgumentParser:
        what[name] = text
        return under.add_parser(name.split()[-1], description=f"{text}. {more}".rstrip())

    command("init", "Make a home by hand, without any questions")
    demo.options(command("demo", "See one Order go through SIA. No AI works in it"))
    start.options(command("start", "Set SIA up for your project, step by step"))
    console.options(command("open", "SIA's page in your browser, until Ctrl+C"))
    command("doctor", "Check what is missing, and how to get it").add_argument(
        "--no-login-check", action="store_true", help="leave out the last check, which asks the program that does the work for a word")
    command("run", "Have SIA change itself once, without an Order").add_argument(
        "request", help="the improvement request, in one sentence")
    command("stop", "Stop SIA and the work that goes on", "`sia resume` goes on with it")
    command("publish", "Send to GitHub now what is not there yet")
    st = command("status", "What needs you, what is at work and what is next").add_mutually_exclusive_group()
    st.add_argument("which", nargs="?", help="only this Order (12, my-app#3) or this Run (a-0012)")
    st.add_argument("--all", action="store_true", help="the whole record: every Run, the queue, the programs and plan usage")
    st.add_argument("--json", action="store_true", help="for a program: what goes on at the stations now")
    ch = command("changes", "What a finished Order changed, line by line")
    ch.add_argument("which", help="an Order (12, my-app#3) or a Run (a-0012)")
    ch.add_argument("--json", action="store_true", help="the same for a program")
    command("serve", "Do the approved work, until `sia stop`").add_argument(
        "--until-idle", action="store_true", help="stop when nothing is left to do or in progress")
    # Several Runs may be stopped at once: give the Run number. resume with no number resumes every Run that can resume.
    command("resume", "Go on with the Runs that were stopped", "With a number, only with that one").add_argument(
        "number", nargs="?", type=int, help="the Run number")
    command("abandon", "Give up a stopped Run. Its files stay").add_argument("number", nargs="?", type=int, help="the Run number")
    ty = command("tidy", "Delete the copies that finished Runs keep", "Only of Runs that were delivered and ended long ago. SIA does it by "
                 f"itself after {tidy.DEFAULT_DAYS} days. This says how much space they take and asks once. Records and logs stay")
    ty.add_argument("--days", type=int, default=tidy.DEFAULT_DAYS, help=f"Runs that ended more than this many days ago (default {tidy.DEFAULT_DAYS})")
    ty.add_argument("--yes", action="store_true", help="delete without asking")
    which = "SIA's number, for example 541; for a project's own queue, write my-app#3"
    ap = command("approve", "Say yes to an Order. Nothing starts before that", "It locks the Order's text")
    ap.add_argument("numbers", nargs="+", type=_order, help=which)
    ap.add_argument("--note", default="", help="what you want to add: it becomes part of the Order's text")
    command("rollback", "Go back to an earlier version of SIA's own part", "Every version is kept").add_argument(
        "version", help="the version number, for example 1")
    ib = command("inbox", "What waits for you, and how to answer it")
    ib.add_argument("--json", action="store_true", help="the same for a program: read this, never the printed text")
    command("pause", "Start nothing new, until `sia unpause`", "What is at work goes on, and you can still answer and decide").add_argument(
        "why", nargs="?", default="", help="why, for `sia status` to show")
    command("unpause", "Start new work again after a pause",
            "The pause is yours, or SIA's own after repeated failures. Read the reason first: `sia status` shows it")
    command("service", "Let the system keep `sia serve` running", "start has launchd on macOS or systemd on Linux run it in the "
            "background, also after a login and after a crash, until `sia stop`. install does the same and writes the job anew, with "
            "the PATH and proxy of this terminal. uninstall ends that, and status shows how it is (ADR-0031)").add_argument(
        "action", choices=("start", "install", "uninstall", "status"))
    command("triage", "How often SIA's first opinion was yours too", "It lists where the two differ")
    sp = command("project", "Connect a project, or change how SIA works on it",
                 "onboard <owner/repo or directory> connects one in one step: it checks the repository, registers it, sets its queue "
                 "and seats, installs its Line, makes the labels, and says how to open the first Order. Running it again changes "
                 "nothing. first-commit <directory> makes the commit that SIA starts from, in a directory without one: it leaves out what looks "
                 "like a secret, what a tool makes anew and files over 50 MB, and says so. try <name> runs its test command once, as a Run "
                 "does, and says whether it passes. bring <name> brings what SIA finished "
                 "into your own folder, when that is what you connected. leave-out <name> <Order> has SIA offer that one no more, and "
                 "offer <name> <Order> has it offer that one again. remove <name> takes a project off again and deletes nothing. "
                 "Each of the others does one thing: add registers a project, and list shows them. queue <name> own puts its "
                 "Orders in its own repository (ADR-0027). public <name> yes says that everyone may read what SIA writes in its "
                 "repository, and no takes that back: without it SIA writes only in a private one. packages <name> yes lets its tests, "
                 "and the agents that work on it, install packages on Linux, where nothing in the sandbox reaches the internet by "
                 "itself. A host after yes is open too, and no takes it all back. saves <name> yes has SIA make a commit of what you "
                 "changed in your folder before it works on that, and no ends it. goal <name> \"<goal>\" says what "
                 "it should become, and SIA goes by that when it judges the Orders. line <name> <Line> sends its Orders through that "
                 "installed Line, and through the home's when no Line is named. folder <name> <directory> says which one is your own "
                 "checkout, so that SIA's page lists your git worktrees, and no directory forgets it")
    sp.add_argument("action", choices=("add", "list", "queue", "public", "packages", "saves", "goal", "line", "folder", "onboard", "first-commit",
                                       "try", "bring", "leave-out", "offer", "remove"))
    sp.add_argument("name", nargs="?", help="the project name (lowercase letters, digits and hyphens); its Orders carry the label project:<name>; "
                                            "for onboard, your folder of the project, or owner/repo; for first-commit, a folder")
    sp.add_argument("repo", nargs="?", help="owner/repo on GitHub; for goal, the goal text; for line, the Line name; "
                                            "for folder, your own checkout; for public and saves, yes or no; for packages, no, or yes and the hosts "
                                            "beside the usual registries; for leave-out and offer, finished Orders")
    sp.add_argument("--check", default="", help="the check command, for example \"npm test\", or \"true\" while there are no tests (the Kernel runs only this; it reads none from the repo)")
    sp.add_argument("--branch", default=None, help="the branch to deliver to (default: the repository's own default branch)")
    sp.add_argument("--name", dest="as_name", metavar="NAME", help="onboard: the project name (default from the repo name; "
                                                                        "a registered project is found by its repo)")
    sp.add_argument("--queue", choices=("sia", "own"), help="onboard: put Orders in SIA's queue (sia, the default) or in the project's own repository (own)")
    sp.add_argument("--seats", type=int, help="onboard: how many seats only it uses (from the end of the shared pool, "
                                                   "leaving SIA at least one; 0 gives them back)")
    sp.add_argument("--line", help="onboard: the Line its Orders go through: an installed Line's name, "
                                    "or a Line package directory (installed if it is not yet)")
    sp.add_argument("--folder", help="onboard: your own checkout of the owner/repo, so that SIA's page lists your git worktrees")
    sp.add_argument("--same", action="store_true", help="onboard: this directory and SIA's copy of a project of that name are one project")
    sp.add_argument("--public", action="store_true", help="onboard: everyone may read what SIA writes in this public repository; "
                                                          "without it onboard asks, or refuses where it cannot ask")
    sp.add_argument("--dry-run", action="store_true", help="onboard: only say what it would do; change nothing")
    sp.add_argument("--json", action="store_true", help="onboard, first-commit, try, bring, leave-out, offer: the answer for a program. "
                                                        "onboard then asks nothing")
    ln = command("line", "Install a Line, list them, or undo an install",
                 "install <directory> takes the directory with line/ inside. back <name> goes back to the package before (ADR-0030)")
    ln.add_argument("action", choices=("install", "list", "back"))
    ln.add_argument("name", nargs="?", help="for install, the directory (with line/ inside); for back, the Line name")
    od = sub.add_parser("order", description="File an Order, list them, or change your mind about one.").add_subparsers(
        dest="action", required=True, metavar="{drop,hold,back,first,add,list,write}")
    for name, text, more in (
            ("drop", "Take it back: work on it stops", "It is closed as not planned"),
            ("hold", "Take your yes back: work on it stops and is kept", "SIA does not go on until you say so"),
            ("back", "Open a dropped Order again", "It waits for your approval"),
            ("first", "Have this approved Order done before the others", "")):
        sp = command(f"order {name}", text, more, under=od)
        sp.add_argument("number", type=_order, help=which)
        if name == "drop":
            sp.add_argument("why", nargs="?", default="", help="why; it goes into the comment on the closed Order")
    sp = command("order add", "File an Order for what you want", "It goes into the home's own queue. When your Orders are issues on "
                 "GitHub, open one there", under=od)
    sp.add_argument("--project", help="which registered project it is for; none means SIA itself")
    sp.add_argument("--title", default="", help="the change in one line")
    sp.add_argument("--body-file", help="the file that says what to change, where, and what counts as done")
    command("order list", "Show the Orders of the home's own queue", under=od)
    sp = command("order write", "Have SIA draft an issue, for SIA's page", "It reads the talk with a person as JSON on standard input, and "
                 "answers with a draft or with one question. Nothing is filed", under=od)
    sp.add_argument("--project", help="which registered project the wish is about; none means SIA itself")
    sp.add_argument("--json", action="store_true", help="needed: it answers with one JSON object")
    kp = command("keeper", "What the keeper did in your place",
                 "report shows what it proposed, how that compares with what you did, and its plan usage. read marks an item as read")
    kp.add_argument("what", choices=("report", "read"))
    kp.add_argument("number", nargs="?", help="for read: the number of the escalated item (keeper N in sia inbox), or all")
    st = command("triage-note", "Correct one comparison that `sia triage` counts", "The correction wins and is marked as corrected")
    st.add_argument("number", type=int, help="the triage record number (triage N in sia triage)")
    st.add_argument("verdict", choices=("agree", "disagree"), help="record it as agree / disagree")
    st.add_argument("text", nargs="?", default="", help="why you correct it")
    so = command("overrule", "Overrule what SIA decided by itself")
    so.add_argument("number", type=_overruled, help="its number in the list at the end of sia inbox; "
                                                       "for a project's Order you may write my-app#3")
    so.add_argument("text", nargs="?", default="", help="why you overrule it")
    for name, program in supply.LOGINS.items():
        command(name, f"Store what {supply.program(program).plain} needs to reach its model", "You do this once")
    sk = command("switch-kernel", "Move the home to the SIA you installed last", "With a version, it moves to that Kernel. It rolls over "
                 "without stopping work when it can. Otherwise it first lets the work in progress end")
    sk.add_argument("version", nargs="?", help="a version in the Kernel repository (tag or commit), for example seed-launch-7; "
                                                  "without one, the SIA that install.sh put in place last")
    sk.add_argument("--back", action="store_true", help="go back to the previous Kernel")
    sk.add_argument("--good", action="store_true", help="go back to the last good Kernel the guard recorded")
    sk.add_argument("--repo", help="the git repository to fetch the Kernel from (remembered after the first time)")
    sk.add_argument("--even-if-it-cannot-start", action="store_true", dest="anyway",
                    help="switch even when the target Kernel says it would not start with the Kernel config as it is")
    ss = command("switch-sia", "Move SIA's own part to a commit or tag", "It is refused while a Run is in progress")
    ss.add_argument("version", nargs="?", help="a commit or tag")
    ss.add_argument("--back", action="store_true", help="go back to the version from before the switch")
    ss.add_argument("--repo", help="the git repository to fetch from (default: the Kernel repository)")
    for name, text, note in (("answer", "Answer a question", "the answer"), ("accept", "Say yes to an item that asks for it", "a note (optional)"),
                             ("reject", "Say no to it, and why", "why you reject it")):
        sp = command(name, text, "The running SIA takes your reply to the Run that waits. If SIA is not running, use `sia resume`")
        sp.add_argument("number", type=int, help="the inbox item number (from sia inbox)")
        # The Kernel checks the text (answer and reject need one), so a missing text gets a plain message, not a usage line.
        sp.add_argument("text", nargs="?", default="", help=note)
    # Kernel Line (ADR-0023): the approver approves or rejects SIA's changes to its own Kernel by fingerprint, typed by hand.
    command("kernel-pending", "The changes to the Kernel that need your yes", "Their checks stand with them").add_argument(
        "run", nargs="?", help="only the checks of this Run's Kernel change, also after it has ended")
    command("reopen-kernel-line", "Let SIA change its Kernel again", "The guard ends that when it goes back to an older Kernel. Deal with "
            "the reason first")
    for name, text, more, note in (
            ("approve-kernel", "Say yes to such a change", "Before you do, read the full diff in `sia kernel-pending` as you would any "
             "code: the static gate is only a rough filter, and its new tests run on this machine after your yes", "a note (optional)"),
            ("reject-kernel", "Say no to such a change, and why", "", "why you reject it")):
        sp = command(name, text, more)
        sp.add_argument("run", help="the Run id, for example a-0137")
        sp.add_argument("fingerprint", help="the fingerprint from the summary (at least its first 12 characters)")
        sp.add_argument("text", nargs="?", default="", help=note)
    return p, sub.choices, what


def main(argv: list[str]) -> int:
    try:
        code = _main(argv)
    except decision.Damaged as e:  # it stops whatever was asked, `serve` too
        _say(str(e))
        code = runs.EXIT_REFUSED
    if line := _elsewhere(argv):
        _say(f"\n{line}")
    return code


def _say(text: str) -> None:
    try:
        print(text, flush=True)
    except BrokenPipeError:  # nobody reads on, as in `sia status | head`: what is left to say goes nowhere
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())


def _elsewhere(argv: list[str]) -> str:
    """What stands with the answer of every command that names another home than `sia` alone works on: SIA's answers name their
    commands without a home. The commands that make or open a home name it themselves, and --json is for a program."""
    home, words = own_commands.split(argv)
    if home is None or "--json" in words or words[:1] in (["init"], ["start"], ["open"], ["demo"]):
        return ""
    return doctor.elsewhere(Path(home))


def _main(argv: list[str]) -> int:
    # A serve started by the service manager after a deliberate stop exits 0 here, before the hand-over below,
    # so whichever Kernel is current cannot skip the stop rule (ADR-0031).
    held = service.held_back(argv)
    if held:
        print(held, flush=True)
        return 0
    home, words = own_commands.split(argv)
    if words[:1] == ["init"]:  # a new home, and no Kernel in force to hand over to
        return doctor.init([*([] if home is None else [home]), *words[1:]])
    if home is None and words[:1] == ["demo"]:  # it makes a home of its own, whatever SIA_HOME says
        return demo.main(words[1:])
    if home is None and words[:1] == ["start"]:  # it finds or makes the home, and hands over to that home's Kernel itself
        return start.main(words[1:])
    if not words or words[0] in ("help", "-h", "--help"):
        return _help(words[1:])
    if words[0] in OWN and {"-h", "--help"} & set(words):
        return _help(words[:1])
    if words[0] == "open":
        home = console.home_of(words[1:]) or home
    if home is None:
        home = doctor.home_meant() or None
        if home is None and not {"-h", "--help", "--version"} & set(words[:[*words, "--"].index("--")]):  # what comes after -- is no option
            print(doctor.no_home(), flush=True)
            return runs.EXIT_REFUSED
    argv = words if home is None else ["--home", home, *words]
    # When this entry is not the current Kernel, the current Kernel runs the whole command (no return)
    kernels.hand_over(argv, _elsewhere(argv))
    if any(_cut_in_half(arg) for arg in argv):
        print(HALF_CHARACTER, flush=True)
        return runs.EXIT_REFUSED
    p, commands, _ = _parser()
    handed = own_commands.handoff(argv, commands)  # the Kernel's own commands come first; the rest go to SIA
    if handed is not None:
        return handed
    args, more = p.parse_known_args(argv)
    if more and not (args.cmd == "project" and (args.check or args.action in ("packages", "leave-out", "offer"))):
        p.error(f"unrecognized arguments: {' '.join(more)}")
    if args.cmd == "demo":  # reached only with --home: the home named is left alone
        print(demo.FORM, flush=True)
        return runs.EXIT_REFUSED
    if args.cmd == "start":
        return start.run(args.home, args.project, args.agent)
    if args.cmd == "open":
        at = Path(os.path.realpath(args.folder or args.home))
        if args.clicked:
            return desktop.tried(at) if args.app else console.click(at, desktop.notify)
        if args.renew:
            return console.renew(at)
        if args.app:
            return desktop.put(at)
        return console.run(at, args.port, args.console, not args.no_browser, desktop.hint(at))
    kernels.ARGV[:] = argv  # on a Kernel switch the dispatcher restarts from the new Kernel with the same command line (#88)
    kernel = Kernel(args.home)
    if args.cmd in ("serve", "run", "resume") and kernels.keep_installed(kernel):
        kernels.hand_over(argv)  # no return
    kernel.config.read_machine()  # the Kernel's own gh and git: found and sent out as the config says
    if args.cmd == "doctor":
        code, report = doctor.check(kernel, not args.no_login_check)
    elif args.cmd == "run":
        code, report = kernel.run(args.request)
    elif args.cmd == "serve":
        code, report = kernel.serve(until_idle=args.until_idle, held_back=lambda: service.held_back(argv), by_the_job=service.by_the_job())
        code = service.its_end(kernel.home, code)
    elif args.cmd == "tidy":
        code, report = tidy.command(kernel, args.days, args.yes)
    elif args.cmd == "approve":
        code, report = kernel.approve(args.numbers, args.note, service.starts(kernel.home))
    elif args.cmd in supply.LOGINS:
        code, report = model_login.sign_in(kernel, args.cmd)
    elif args.cmd == "switch-kernel":
        code, report = kernels.switch(kernel, args.version, args.back, args.repo, good=args.good, anyway=args.anyway)
    elif args.cmd == "switch-sia":
        code, report = sia_switch.command(kernel, args.version, args.back, args.repo)
    elif args.cmd in ("kernel-pending", "reopen-kernel-line"):
        code, report = kernel_flow.command(kernel, args.cmd, getattr(args, "run", None), None, "")
    elif args.cmd in ("approve-kernel", "reject-kernel"):
        code, report = kernel_flow.command(kernel, args.cmd, args.run, args.fingerprint, args.text)
    elif args.cmd == "rollback":
        code, report = version_flow.rollback(kernel, args.version)
    elif args.cmd == "publish":
        report = publish.flush(kernel, force=True)
        code = 0 if not publish.pending_text(kernel) else 3
    elif args.cmd in ("resume", "abandon"):
        code, report = getattr(kernel, args.cmd)(args.number)
    elif args.cmd == "triage-note":
        code, report = kernel.triage_note(args.number, args.verdict == "agree", args.text)
    elif args.cmd == "project" and (wrong := _not_with(args, more, argv)):
        code, report = runs.EXIT_REFUSED, f"Not changed: {wrong}"
    elif args.cmd == "project" and args.action == "onboard":
        code, report = kernel.onboard(args.name, name=args.as_name, check=args.check, branch=args.branch,
                                      queue=args.queue, seats=args.seats, line=args.line, folder=args.folder,
                                      same=args.same, public=args.public, dry_run=args.dry_run, as_json=args.json)
    elif args.cmd == "project" and args.action == "first-commit":
        code, report = onboard.first_commit(kernel, args.name, args.json)
    elif args.cmd == "project" and args.action == "try":
        code, report = doctor.try_command(kernel, args.name, args.json)
    elif args.cmd == "project" and args.action in ("bring", "leave-out", "offer"):
        code, report = own_folder.command(kernel, args.action, args.name, args.json, [x for x in (args.repo, *more) if x])
    elif args.cmd == "project":
        code, report = kernel.project(args.action, args.name, args.repo, args.check, args.branch, tuple(more))
    elif args.cmd == "line":
        code, report = kernel.line(args.action, args.name)
    elif args.cmd == "order" and args.action == "add":
        code, report = kernel.order("add", args.project, args.title, args.body_file)
    elif args.cmd == "order" and args.action == "list":
        code, report = kernel.order("list")
    elif args.cmd == "order" and args.action == "write":
        code, report = wish.command(kernel, args.project, args.json)
    elif args.cmd == "order":
        code, report = kernel.order_move(args.action, args.number, getattr(args, "why", ""))
    elif args.cmd == "pause":
        code, report = kernel.pause(args.why)
    elif args.cmd == "keeper":
        code, report = keeper.command(kernel, args.what, args.number)
    elif args.cmd == "service":
        code, report = service.command(kernel, args.action)
    elif args.cmd == "overrule":
        code, report = kernel.overrule(args.number, args.text)
    elif args.cmd in ("answer", "accept", "reject"):
        code, report = kernel.reply(args.number, args.cmd, args.text)
    elif args.cmd == "inbox":
        code, report = kernel.inbox(args.json, _columns(), status.beside_the_inbox)
    elif args.cmd == "changes":
        code, report = changes.command(kernel, args.which, args.json)
    elif args.cmd == "status" and args.which:
        code, report = status.one(kernel, args.which)
    elif args.cmd == "status" and args.json:
        code, report = 0, status.for_a_program(kernel)
    elif args.cmd == "status" and not args.all:
        code, report = 0, status.screen(kernel, _columns())
    else:
        # `sia stop`: with the guard installed, leave the "stopped" mark first and then stop, so the guard does not take
        # the stop for a crash and roll back or restart. This order is cautious: if stop fails, the mark stays. Say so then.
        # The service's mark goes first too, even when nothing runs: the service may be about to restart serve.
        kept_down = service.mark_stopped(kernel) if args.cmd == "stop" else ""
        marked, note = kernels.guard_mark_stopped(kernel) if args.cmd == "stop" else (False, "")
        note = "\n".join(x for x in (kept_down, note) if x)
        failed = ('Note: this stop did not succeed, but the "stopped" mark is in place: the guard will not restart dispatch. '
                  "To resume the guard, run the resume command above.")
        try:
            code, report = getattr(kernel, args.cmd)()
        except BaseException:  # if stop raises (or is interrupted), still say so, then re-raise as is
            if marked:
                print(note + "\n" + failed, flush=True)
            raise
        if marked and code != 0:
            note += "\n" + failed
        report = report + ("\n" + note if note else "")
    _say(report)
    return code
