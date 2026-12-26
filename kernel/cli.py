"""SIA command line (the Kernel part): start a Run, stop it, resume, abandon, read the delivery record.

    sia demo  Try SIA: one Order goes through a Line to a merged result, in a folder of its own. No AI works in it (no --home)
    sia start [project folder]  Set SIA up for your own project: it makes the home, stores what it takes to reach a model and
        connects the project, asking before each step; run it again to carry on. Cursor does the work; --agent claude-code:
        Claude Code
    sia open  Show the home in your browser, on this computer only; Ctrl-C closes the page and SIA goes on. It needs
        Node.js 22 or newer, and downloads the page from GitHub the first time
    sia --home <home> run "<request>"  Start a Run; returns when it finishes (or stops)
    sia --home <home> stop  Stop the Run in progress (run it from another terminal)
    sia --home <home> resume [N]  Resume a Run stopped partway (still the same Run; its usage adds up)
    sia --home <home> abandon [N]  Abandon a Run stopped partway (the workspace is kept)
    sia --home <home> tidy [--days N] [--yes]  Delete the copies that Runs which succeeded and ended more than N days
        ago keep (14 without N): their work folders, their program homes and their baselines. Records and logs stay
    sia --home <home> status  How SIA stands now, on one screen: what waits for you, what is at work, what comes next, what is
        held up and what to do about it
    sia --home <home> status <Order or Run>  One of them (12, my-app#3 or a-0012)
    sia --home <home> status --all  The whole record: every Run, the queue, the programs and how much of your plan is used
    sia --home <home> approve <number>... [--note "<note>"]  You approve and lock Orders (issues on GitHub); the note becomes
        part of the Order's text
    sia --home <home> order drop <number> ["<reason>"]  SIA does not do it: work on it stops, and it is closed as not planned
    sia --home <home> order hold <number>  You take your approval back: SIA does not work on it until you say so
    sia --home <home> order back <number>  Open a dropped Order again; it waits for your approval
    sia --home <home> order first <number>  SIA takes this approved Order before the others that wait
    sia --home <home> pause ["<why>"]  Start nothing new; what is in work goes on, and you can still answer and decide
    sia --home <home> unpause  End your pause, and start work again that SIA paused because of failures
    sia --home <home> serve  Keep running: do the approved work in dependency order, and take each Order you approve
        (add --until-idle to stop when nothing is left to do)
    sia --home <home> service install  Always on: the system's service manager (launchd on macOS, systemd on Linux) starts serve,
        restarts it after a crash and starts it after login; after `sia stop` it does not start it again (ADR-0031)
    sia --home <home> service uninstall|status  Remove the service / see how it is now
    sia --home <home> rollback <version>  Roll the current version back to any old version (all old versions are kept)
    sia --home <home> cursor-login  You run this once yourself: which model Cursor works with. It asks for the
        service's base URL, the model's name and the API key (not shown; it goes into the Kernel), and tries them
    sia --home <home> claude-login  You run this once yourself: a long-lived Claude Code login of SIA's own
        (the token is not shown; it goes straight into the Kernel)
    sia --home <home> mcode-login  You run this once yourself: a MiniMax Code login of SIA's own
        (a browser; it is kept in the data directory the Kernel config's mcode section names)
    sia --home <home> switch-kernel [version]  Switch the Kernel: new Runs use the new Kernel, Runs in progress finish
        as they are (no version: the SIA you installed last; --back goes back to the previous one)
    sia --home <home> switch-sia <commit or tag>  Switch SIA's own part to the version in that commit (--back goes back)
    sia --home <home> publish  Send to GitHub now what is not published yet (PRs, merges, closes, send-back records)
    sia --home <home> keeper report  What the keeper proposed, how that compares with what you did, its plan usage (ADR-0026)
    sia --home <home> keeper read <number>  Mark an item the keeper escalated as read (all marks every one)
    sia --home <home> <other word> ...  SIA's own commands: the current version runs them in the sandbox (ADR-0015)

Your inbox (when the Kernel config has "decision_maker": {"kind": "cli"}; when a Run asks a question or needs your
approval, it stops at "waiting for the decision maker", and the clock and plan usage stop too):
    sia --home <home> inbox [--json]  See every item waiting for your answer or approval (--json: for a program)
    sia --home <home> answer <item> "<answer>"  Answer a question
    sia --home <home> accept <item> ["<note>"]  Approve
    sia --home <home> reject <item> "<reason>"  Reject (write the reason; SIA changes the work to match)
    After you reply, the running SIA takes the reply back to the same session. If SIA is not running, use sia resume.

Without --home a command works on the home in the environment variable SIA_HOME, else on ~/sia-home, where `sia start` makes one.
Exit status: 0 done, 1 failed, 2 refused (for example, limits not filled in), 3 stopped partway (stopped, at a limit,
or waiting for the decision maker).
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from kernel import decision, desks, keeper, kernel_flow, kernels, own_commands, publish, tidy, version_flow
from kernel import console, demo, doctor, model_login, runs, service, sia_switch, start, status, supply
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


def main(argv: list[str]) -> int:
    try:
        return _main(argv)
    except decision.Damaged as e:  # it stops whatever was asked, `serve` too
        print(e, flush=True)
        return runs.EXIT_REFUSED


def _main(argv: list[str]) -> int:
    # A serve started by the service manager after a deliberate stop exits 0 here, before the hand-over below,
    # so whichever Kernel is current cannot skip the stop rule (ADR-0031).
    held = service.held_back(argv)
    if held:
        print(held, flush=True)
        return 0
    if argv[:1] == ["init"]:  # a new home: no --home yet, and no Kernel in force to hand over to
        return doctor.init(argv[1:])
    if argv[:1] == ["demo"]:  # it makes a home of its own, whatever SIA_HOME says
        return demo.main(argv[1:])
    if argv[:1] == ["start"]:  # it finds or makes the home, and hands over to that home's Kernel itself
        return start.main(argv[1:])
    if argv[:1] == ["open"] and (named := console.home_of(argv[1:])):
        argv = ["--home", named, *argv]
    named, words = own_commands.split(argv)
    if named is None and words[:1] != ["--version"]:  # that alone asks which SIA is installed
        if home := doctor.home_meant():
            argv = ["--home", home, *argv]
        elif not {"-h", "--help"} & set(words[:[*words, "--"].index("--")]):  # what comes after -- is no option
            print(doctor.no_home(doctor.usual_home()), flush=True)
            return runs.EXIT_REFUSED
    kernels.hand_over(argv)  # when this entry is not the current Kernel, the current Kernel runs the whole command (no return)
    if any(_cut_in_half(arg) for arg in argv):
        print(HALF_CHARACTER, flush=True)
        return runs.EXIT_REFUSED
    p = argparse.ArgumentParser(prog="sia", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--home", help="SIA home (the Kernel config, delivery record and workspaces live here). "
                                  f"Without it: SIA_HOME, else {doctor.USUAL_HOME}")
    p.add_argument("--version", action=_Version, nargs=0,
                   help="which SIA this is; with --home or SIA_HOME, which Kernel that home runs")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("init", help="make a new home: sia init <home> --minutes N [--agent NAME] [--usd N] [--proxy URL] "
                                "(sia init --help)")
    demo.options(sub.add_parser("demo", help="try SIA: one Order goes through a Line to a merged result, in a folder "
                                             "of its own. No AI works in it (no home, account or key)"))
    start.options(sub.add_parser("start", help="set SIA up for your own project, one question at a time: the home, the "
                                              "model, the project"))
    console.options(sub.add_parser("open", help="show the home in your browser until Ctrl-C (it needs Node.js 22 or newer)"))
    sub.add_parser("doctor", help="check this machine and the home, and say how to fix what is missing").add_argument(
        "--no-login-check", action="store_true", help="leave out the last check, which asks the program that does the work for a word")
    sub.add_parser("run", help="start a Run").add_argument("request", help="the improvement request, in one sentence")
    for name in ("stop", "publish"):
        sub.add_parser(name)
    st = sub.add_parser("status", help="how SIA stands now, on one screen").add_mutually_exclusive_group()
    st.add_argument("which", nargs="?", help="only this Order (12, my-app#3) or this Run (a-0012)")
    st.add_argument("--all", action="store_true", help="the whole record: every Run, the queue, the programs and plan usage")
    sub.add_parser("serve", help="do the approved work and wait for more, until `sia stop`").add_argument(
        "--until-idle", action="store_true", help="stop when nothing is left to do or in progress")
    ty = sub.add_parser("tidy", help="delete the copies that Runs which succeeded and ended long ago keep; records and "
                                     "logs stay")
    ty.add_argument("--days", type=int, default=tidy.DEFAULT_DAYS,
                    help=f"Runs that ended more than this many days ago (default {tidy.DEFAULT_DAYS})")
    ty.add_argument("--yes", action="store_true", help="delete without asking")
    # Several Runs may be stopped at once: give the Run number. resume with no number resumes every Run that can resume.
    for name in ("resume", "abandon"):
        sub.add_parser(name).add_argument("number", nargs="?", type=int, help="the Run number")
    which = "SIA's number, for example 541; for a project's own queue, write my-app#3"
    ap = sub.add_parser("approve", help="you approve and lock Orders")
    ap.add_argument("numbers", nargs="+", type=_order, help=which)
    ap.add_argument("--note", default="", help="what you want to add: it becomes part of the Order's text")
    sub.add_parser("rollback", help="roll back to any old version").add_argument("version", help="the version number, for example 1")
    ib = sub.add_parser("inbox", help="see the items waiting for your answer or approval")
    ib.add_argument("--json", action="store_true", help="the same for a program: read this, never the printed text")
    sub.add_parser("pause", help="start nothing new until `sia unpause`; what is in work goes on, and you can still answer and "
                                 "decide").add_argument("why", nargs="?", default="", help="why, for `sia status` to show")
    sub.add_parser("unpause", help="end your own pause, and resume dispatch after it paused for repeated failures; read the reason first")
    sub.add_parser("service", help="the always-on service (ADR-0031): install has the system's service manager start and watch serve, "
                                   "uninstall removes it, status shows how it is now").add_argument(
        "action", choices=("install", "uninstall", "status"))
    sub.add_parser("triage", help="how often SIA's first opinion has agreed with your decision so far, and where it did not")
    sp = sub.add_parser("project", help="register outside projects (ADR-0025): add registers one, list lists them, "
                                          "queue <name> own puts its Orders in its own repository (ADR-0027), "
                                          "goal <name> \"goal\" writes what it should become, for SIA to go by when it judges the Orders, "
                                          "line <name> <Line> sends its Orders through this installed Line (no Line goes back to the home default), "
                                          "folder <name> <directory> says which one is your own checkout of it, so that SIA's page lists "
                                          "your git worktrees (no directory forgets it), "
                                          "onboard <owner/repo or directory> connects a project in one command: checks the repository, registers it, "
                                          "sets its queue and seats, installs the Line, makes the labels, then says how to open the first Order "
                                          "(running it again changes nothing)")
    sp.add_argument("action", choices=("add", "list", "queue", "goal", "line", "folder", "onboard"))
    sp.add_argument("name", nargs="?", help="the project name (lowercase letters, digits and hyphens); its Orders carry the label project:<name>; "
                                            "for onboard, owner/repo, or a directory for a local queue")
    sp.add_argument("repo", nargs="?", help="owner/repo on GitHub; for goal, the goal text; for line, the Line name; "
                                            "for folder, your own checkout")
    sp.add_argument("--check", default="", help="the check command, for example \"npm test\" (the Kernel runs only this; it reads none from the repo)")
    sp.add_argument("--branch", default=None, help="the branch to deliver to (default main)")
    sp.add_argument("--name", dest="as_name", metavar="NAME", help="onboard: the project name (default from the repo name; "
                                                                        "a registered project is found by its repo)")
    sp.add_argument("--queue", choices=("sia", "own"), help="onboard: put Orders in SIA's queue (sia, the default) or in the project's own repository (own)")
    sp.add_argument("--seats", type=int, help="onboard: how many seats only it uses (from the end of the shared pool, "
                                                   "leaving SIA at least one; 0 gives them back)")
    sp.add_argument("--line", help="onboard: the Line its Orders go through: an installed Line's name, "
                                    "or a Line package directory (installed if it is not yet)")
    sp.add_argument("--folder", help="onboard: your own checkout of the owner/repo, so that SIA's page lists your git worktrees")
    sp.add_argument("--dry-run", action="store_true", help="onboard: only say what it would do; change nothing")
    ln = sub.add_parser("line", help="Line packages (ADR-0030): install <directory> installs one, list lists them, back <name> goes back to the previous one")
    ln.add_argument("action", choices=("install", "list", "back"))
    ln.add_argument("name", nargs="?", help="for install, the directory (with line/ inside); for back, the Line name")
    od = sub.add_parser("order", help="what happens with one Order: drop, hold, back or first; and add or list Orders of the local queue"
                        ).add_subparsers(dest="action", required=True, metavar="{drop,hold,back,first,add,list}")
    for name, text in (("drop", "SIA does not do it: work on it stops, and it is closed as not planned"),
                       ("hold", "take your approval back: work on it stops and is kept, and SIA does not go on until you say so"),
                       ("back", "open a dropped Order again; it waits for your approval"),
                       ("first", "SIA takes this approved Order before the others that wait")):
        sp = od.add_parser(name, help=text, description=text)
        sp.add_argument("number", type=_order, help=which)
        if name == "drop":
            sp.add_argument("why", nargs="?", default="", help="why; it goes into the comment on the closed Order")
    sp = od.add_parser("add", help="open an Order in the local queue (Kernel config github.kind is local)")
    sp.add_argument("--project", help="which registered project it is for; none means SIA itself")
    sp.add_argument("--title", default="")
    sp.add_argument("--body-file", help="the file that holds the body")
    od.add_parser("list", help="show the Orders of the local queue")
    kp = sub.add_parser("keeper", help="the keeper: report shows what it proposed, how that compares with what you did, and its plan usage; "
                                       "read marks what it escalated as read")
    kp.add_argument("what", choices=("report", "read"))
    kp.add_argument("number", nargs="?", help="for read: the number of the escalated item (keeper N in sia inbox), or all")
    st = sub.add_parser("triage-note", help="correct the comparison result for one item (the correction wins and is marked as corrected)")
    st.add_argument("number", type=int, help="the triage record number (triage N in sia triage)")
    st.add_argument("verdict", choices=("agree", "disagree"), help="record it as agree / disagree")
    st.add_argument("text", nargs="?", default="", help="why you correct it")
    so = sub.add_parser("overrule", help="overrule what SIA decided by itself")
    so.add_argument("number", type=_overruled, help="its number in the list at the end of sia inbox; "
                                                       "for a project's Order you may write my-app#3")
    so.add_argument("text", nargs="?", default="", help="why you overrule it")
    for command, program in supply.LOGINS.items():
        sub.add_parser(command, help=f"you run this once yourself: store what {supply.program(program).plain} needs to reach "
                                     "its model for SIA")
    sk = sub.add_parser("switch-kernel", help="switch the Kernel (for the decision maker; it rolls over without "
                                              "stopping work when it can, otherwise it drains)")
    sk.add_argument("version", nargs="?", help="a version in the Kernel repository (tag or commit), for example seed-launch-7; "
                                                  "without one, the SIA that install.sh put in place last")
    sk.add_argument("--back", action="store_true", help="go back to the previous Kernel")
    sk.add_argument("--good", action="store_true", help="go back to the last good Kernel the guard recorded")
    sk.add_argument("--repo", help="the git repository to fetch the Kernel from (remembered after the first time)")
    sk.add_argument("--even-if-it-cannot-start", action="store_true", dest="anyway",
                    help="switch even when the target Kernel says it would not start with the Kernel config as it is")
    ss = sub.add_parser("switch-sia", help="switch SIA's own part to the version in a given commit (refused while a Run is in progress)")
    ss.add_argument("version", nargs="?", help="a commit or tag")
    ss.add_argument("--back", action="store_true", help="go back to the version from before the switch")
    ss.add_argument("--repo", help="the git repository to fetch from (default: the Kernel repository)")
    for name, text_help in (("answer", "the answer"), ("accept", "a note (optional)"), ("reject", "why you reject it")):
        sp = sub.add_parser(name)
        sp.add_argument("number", type=int, help="the inbox item number (from sia inbox)")
        # The Kernel checks the text (answer and reject need one), so a missing text gets a plain message, not a usage line.
        sp.add_argument("text", nargs="?", default="", help=text_help)
    # Kernel Line (ADR-0023): the approver approves or rejects SIA's changes to its own Kernel by fingerprint, typed by hand.
    sub.add_parser("kernel-pending", help="see the Kernel changes waiting for approval, with their summaries and checks"
                   ).add_argument("run", nargs="?", help="only the checks of this Run's Kernel change, also after it has ended")
    sub.add_parser("reopen-kernel-line", help="reopen the Kernel Line after the guard rolled the Kernel back and a person has dealt with it")
    for name, note_help in (("approve-kernel", "a note (optional)"), ("reject-kernel", "why you reject it")):
        sp = sub.add_parser(name, help=(
            "approve a waiting Kernel change. Before you approve, read the full diff in `sia kernel-pending` as you would any code: "
            "the static gate is only a rough filter; new tests run on this machine once approved" if name == "approve-kernel"
            else "reject a waiting Kernel change"))
        sp.add_argument("run", help="the Run id, for example a-0137")
        sp.add_argument("fingerprint", help="the fingerprint from the summary (at least its first 12 characters)")
        sp.add_argument("text", nargs="?", default="", help=note_help)
    handed = own_commands.handoff(argv, sub.choices)  # the Kernel's own commands come first; the rest go to SIA
    if handed is not None:
        return handed
    args = p.parse_args(argv)
    if args.cmd == "demo":  # reached only with --home: the home named is left alone
        print(demo.FORM, flush=True)
        return runs.EXIT_REFUSED
    if args.cmd == "start":
        return start.run(args.home, args.project, args.agent)
    if args.cmd == "open":
        return console.run(Path(os.path.realpath(args.folder or args.home)), args.port, args.console, not args.no_browser)
    kernels.ARGV[:] = argv  # on a Kernel switch the dispatcher restarts from the new Kernel with the same command line (#88)
    kernel = Kernel(args.home)
    if args.cmd in ("serve", "run", "resume") and kernels.keep_installed(kernel):
        kernels.hand_over(argv)  # no return
    kernel.config.read_machine()  # the Kernel's own gh and git: found and sent out as the config says
    if args.cmd in ("init", "doctor"):
        code, report = doctor.check(kernel, not args.no_login_check) if args.cmd == "doctor" else (2, doctor.INIT_FORM)
    elif args.cmd == "run":
        code, report = kernel.run(args.request)
    elif args.cmd == "serve":
        code, report = kernel.serve(until_idle=args.until_idle)
    elif args.cmd == "tidy":
        code, report = tidy.command(kernel, args.days, args.yes)
    elif args.cmd == "approve":
        code, report = kernel.approve(args.numbers, args.note)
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
    elif args.cmd == "project" and args.action == "onboard":
        code, report = kernel.onboard(args.name, name=args.as_name, check=args.check, branch=args.branch,
                                      queue=args.queue, seats=args.seats, line=args.line, folder=args.folder,
                                      dry_run=args.dry_run)
    elif args.cmd == "project" and args.folder is not None:
        code, report = 2, ("Not changed: --folder goes with `sia project onboard`. For a project that is connected already, write "
                           "`sia project folder <name> <your folder>`.")
    elif args.cmd == "project":
        code, report = kernel.project(args.action, args.name, args.repo, args.check, args.branch)
    elif args.cmd == "line":
        code, report = kernel.line(args.action, args.name)
    elif args.cmd == "order" and args.action == "add":
        code, report = kernel.order("add", args.project, args.title, args.body_file)
    elif args.cmd == "order" and args.action == "list":
        code, report = kernel.order("list")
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
        code, report = kernel.inbox(args.json, _columns())
    elif args.cmd == "status" and args.which:
        code, report = status.one(kernel, args.which)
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
    print(report, flush=True)
    return code
