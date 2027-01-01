"""Setting up (protected Kernel): `sia init <home>` makes a new home, `sia doctor` checks this machine and a home.

Neither creates anything on GitHub or changes any login. `sia init` writes one file, a minimal Kernel config in a home
that has none. `sia doctor` only reads: every check gives a plain result and, when it fails, the fix. It exits 1 when
something required is missing. Two checks start programs, each through the module that owns it: gh's account
(github_channel.gh_account: the account's name only, never a token), and, last and only once every other check of
the home passed, the agent programs' live login check: one tiny call in the sandbox, which uses a little of the plan
(login_check.check, as before every dispatch, or model_login.check for a program that works through the Kernel's model
gateway; `sia doctor --no-login-check` leaves it out).
"""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import re
import shlex
import shutil
import signal
import socket
import sys
import tempfile
from dataclasses import dataclass, replace
from pathlib import Path

from kernel import agents, candidate_checks, config, filelock, gates, github_channel, kernel_gate, kernels, launcher, limits, line_packages
from kernel import login_check, model_login, onboard, own_folder, project_tree, projects, questions, sandbox_run, supply

MINIMUM_PYTHON = (3, 10)  # bin/sia says the same before anything loads (tests/test_oldest_python checks they agree)
ENTRY = launcher.KERNEL_CODE_DIR.parent / "bin" / "sia"
INSTALL_GIT = "Install git: `xcode-select --install` on macOS, or your package manager's git."
USUAL_HOME = "~/sia-home"  # where `sia start` makes a home when nobody names a place, and where a command that names none looks
SHELL_PROXY = ("HTTPS_PROXY", "HTTP_PROXY", "ALL_PROXY", "https_proxy", "http_proxy", "all_proxy")


@dataclass(frozen=True)
class Check:
    ok: bool | None  # None: worth knowing, not required
    says: str
    fix: str = ""


def is_home(folder: Path) -> bool:
    """A kernel folder alone does not make a home: a clone of SIA has one too."""
    return (folder / "kernel" / "config.json").is_file()


def usual_home() -> Path:
    return Path(os.path.realpath(os.path.expanduser(USUAL_HOME)))


def home_meant() -> str:
    """The home that a command means which names none: SIA_HOME, else the usual one when it is there. "" for no home; an
    empty SIA_HOME asks for that, as install.sh does."""
    return os.environ.get("SIA_HOME", str(usual_home()) if is_home(usual_home()) else "")


def needs_no_name(home: Path) -> bool:
    """Whether a command that names no home means this one, here and in a new terminal."""
    return bool(home_meant()) and {os.path.realpath(home), os.path.realpath(home_meant())} == {str(usual_home())}


def no_home(at: Path | None = None) -> str:
    """Why there is no home to work on: at, or for a command that names none, the usual one."""
    if at is None and is_home(usual_home()):  # then SIA_HOME is there, and empty
        return "SIA_HOME is empty, which means no home: name one with --home, or take SIA_HOME out of this terminal."
    return (f"There is no SIA home at {at or usual_home()}: name yours with --home or SIA_HOME, or make one with "
            f"`{sia(None, 'start')}` for your project or `{sia(None, 'demo')}` for a sample.")


def elsewhere(home: Path) -> str:
    """What to say with commands that name no home, when `sia` alone, typed here, would work on another home than this one."""
    if not is_home(home) or os.path.realpath(home_meant() or os.devnull) == os.path.realpath(home):
        return ""
    return f"This is about the SIA home at {home}. For its commands, write `{sia(home)}` in place of `sia`."


def sia(home: Path | None = None, *words: str) -> str:
    """The command line that runs this SIA (on that home, with those words), quoted to paste into a shell. It says `sia`
    where that word starts this very SIA, as after install.sh. Else it names the file, with `python3` when that leads to the
    Python running now, or that Python's own path. It names the home only where `sia` would mean another one."""
    entry, named = str(kernels.entry()), shutil.which("sia")
    python3 = is_python3() or "SIA_GAVE_WAY" in os.environ  # bin/sia sets that, and does the same with `python3` the next time
    start = ["python3" if python3 else sys.executable, entry]
    if python3 and named and os.path.isabs(named) and os.path.realpath(named) == os.path.realpath(entry):  # its first line asks for python3
        start = ["sia"]
    return shlex.join([*start, *(["--home", str(home)] if home and not needs_no_name(home) else []), *words])


def is_python3() -> bool:
    """Whether the Python running now is the one that `python3` starts."""
    return os.path.realpath(shutil.which("python3") or "") == os.path.realpath(sys.executable)


def check(k, login: bool = True) -> tuple[int, str]:
    """`sia doctor`: exit 0 when nothing required is missing, else 1, and the checks as a person reads them."""
    found = checks(k, login)
    failed = sum(c.ok is False for c in found)
    return (1 if failed else 0), "\n".join([
        f"sia doctor: this machine, and the SIA home {k.home}", f"  {kernels.about()}", "", *shown(found), "",
        f"{failed} required check(s) failed: fix them and run `sia doctor` again." if failed
        else "Nothing required is missing."])


def checks(k, login: bool = True) -> list[Check]:
    """This machine, then the home k. The agent programs' live login check runs last, only when every other check
    passed; login=False leaves it out."""
    raw = k.config.raw() if k.config.real.is_file() else None
    programs = _programs(k, raw)
    found = [*machine(), *_gh(raw), *_home(k, raw, all(c.ok for c in programs[:1])), *_shell_proxy(), *programs[1:],
             _disk(k.home)]
    if raw is not None and programs[1:]:
        if not login:
            found.append(Check(None, "the program that does the work was not asked for a word (--no-login-check)"))
        elif any(c.ok is False for c in found):
            found.append(Check(None, "the program that does the work is asked for a word once the checks above pass"))
        else:
            found += _logins(k, raw)
    return found


def machine() -> list[Check]:
    """What any Run needs of this machine, whatever the home: Python, the sandbox, git. `sia demo` asks the same."""
    return [_python(), *_sandbox(), _tool("git", True, INSTALL_GIT)]


def installed(name: str, fix: str = "") -> Check:
    """The agent program is on this machine, in a form the sandbox runs. fix: what to say in place of the usual one, which
    speaks of the Kernel config."""
    there = _tool(name, True, fix or agents.install_fix(name))
    if there.ok and (unready := agents.not_installed(name)):  # found, but not in a form the sandbox runs
        return Check(False, unready.why, fix or unready.fix)
    return there


def shown(checks: list[Check]) -> list[str]:
    """The checks as a person reads them, each one that is not ok with its fix."""
    out = []
    for c in checks:
        out.append(f"  {'ok  ' if c.ok else 'FAIL' if c.ok is False else 'note'}  {c.says}")
        if c.fix and not c.ok:
            out += [f"        fix: {line}" for line in c.fix.splitlines()]
    return out


def _python() -> Check:
    here = f"Python {'.'.join(map(str, sys.version_info[:3]))} at {sys.executable}"
    needed = f"Python {MINIMUM_PYTHON[0]}.{MINIMUM_PYTHON[1]} or newer"
    fix = (f"Run SIA with {needed} installed {launcher.OUTSIDE_HIDDEN}, such as your package manager's: {launcher.SYSTEM_PYTHON} "
           f"{shlex.quote(str(kernels.entry()))} ..." if launcher.SYSTEM == "linux" else
           f"Install {needed} {launcher.OUTSIDE_HIDDEN}, such as Homebrew's: `brew install python`. SIA finds it by itself then.")
    if sys.version_info < MINIMUM_PYTHON:
        return Check(False, f"{here}: SIA needs {needed}", fix)
    if why := launcher.python_problem():
        return Check(False, f"{here}: {why}, and SIA's own part and the checks run on it there", fix)
    return Check(True, here)


def _sandbox() -> list[Check]:
    if why := launcher.sandbox_problem():
        return [Check(False, f"sandbox: {why}", launcher.sandbox_fix())]
    out = [Check(True, "sandbox: a program runs in it")]
    if launcher.SYSTEM == "linux" and not launcher.userns_disabled():
        out.append(Check(None, "sandbox: this bubblewrap cannot stop what runs in it from making user namespaces of its own "
                               "(--disable-userns needs bubblewrap 0.8 or newer)",
                         "Install bubblewrap 0.8 or newer (Debian 12 and Ubuntu 24.04 have it)."))
    return out


def _tool(name: str, required: bool, fix: str, found: launcher.Found | None = None) -> Check:
    found = found or launcher.find(name)
    if not found.path:
        return Check(False if required else None, found.missing(), fix)
    said = launcher.version(found)
    number = said[:1].isdigit() and found.plain not in said  # and no name with it
    return Check(True, f"{f'{found.plain} {said}' if number else said or found.plain} at {found.path}")


def _gh(raw: dict | None) -> list[Check]:
    """gh: required when the home's queue or a project is on GitHub; useful anyway, to onboard a project from GitHub."""
    queue = (raw or {}).get("github") if isinstance((raw or {}).get("github"), dict) else None
    required = bool(queue) and (queue.get("kind") != "local" or not all(p.here for p in projects.registry(raw)[0].values()))
    found, login, why = github_channel.gh_account()
    only = "" if required else "Only Orders or projects on GitHub need it. "
    there = _tool(found.name, required, f"{only}Install it (https://cli.github.com; on macOS `brew install gh`), then "
                                        f"`{github_channel.LOG_IN}`.", found)
    if not there.ok:
        return [there]
    if why:
        fix = "Look at the internet connection." if login is None else f"Log in: `{github_channel.LOG_IN}`."
        return [there, Check(False if required else None, why, f"{only}{fix}")]
    return [there, Check(True, f"gh is logged in as {login}")]


def _home(k, raw: dict | None, installed: bool) -> list[Check]:
    """The home, and its Kernel config: all startable checks once every agent program is installed, else (the program
    checks below say what is missing) how the config reads, and its network setting."""
    place = _existing(k.home)
    writable = os.access(place, os.W_OK)
    out = [Check(writable, f"the home {'is' if place == k.home else 'would be made in'} {place}, "
                           f"{'writable' if writable else 'not writable'}",
                 f"Choose a home you can write, or fix the permissions of {place}.")]
    if raw is None:
        out.append(Check(False, f"no Kernel config at {k.config.real}",
                         f"Make one: {sia(None, 'init', str(k.home))} --minutes 60"))
        return out
    if program := model_login.missing(k):
        p = supply.program(program)
        out.append(Check(False, f"{p.plain}, which does the work here, has no model to work with yet",
                         f"Say which: {sia(k.home, p.login)}"))
        return out
    try:
        if installed:
            k.config.startable(k)
        else:
            config.check(k.config.file, k.config.change)
            launcher.use_network(k.config.network(required=True))
    except limits.NoRunMayStart as e:
        why, _, fix = limits.refusal_reason(e).partition("\n")
        return [*out, Check(False, f"{k.config.NO_RUN}: {why}", fix)]
    except limits.ConfigError as e:
        return [*out, Check(False, "the Kernel config: " + " ".join(str(e).split()),
                            f"Edit {k.config.real} as it says.")]
    if wrong := projects.registry(raw)[1]:  # SIA starts all the same, for its own Orders: none of a project's is approved or done
        out.append(Check(False, projects.written_wrong(wrong), f"Edit projects in {k.config.real} as it says."))
    else:
        out.append(Check(True, f"the Kernel config at {k.config.real} is complete" if installed else
                         f"the Kernel config at {k.config.real} reads; the rest of its checks wait for the programs below"))
    line_off = kernel_gate.settings(raw)[1]  # a kernel_line setting that turns the Kernel Line off: SIA runs without it
    if line_off:
        out.append(Check(None, line_off, f"Edit kernel_line in {k.config.real} as it says."))
    p = launcher.network().proxy
    if p:
        out.append(_reachable(p))
        if out[-1].ok:
            out.append(_forwards_here(p))
    return out


def _reachable(p: launcher.Proxy) -> Check:
    try:
        socket.create_connection((p.host, p.port), timeout=3).close()
    except OSError as e:
        return Check(False, f"the proxy {p.url} does not answer ({e.strerror or type(e).__name__})",
                     'Start it, or change "network" in the Kernel config ({"proxy": null} connects directly).')
    return Check(True, f"the proxy {p.url} answers")


def _forwards_here(p: launcher.Proxy) -> Check:
    """Whether the proxy forwards to this machine's own addresses: the sandbox closes them, but agents may reach the
    proxy, so what it forwards to they reach too. Asked with a listener of doctor's own on 127.0.0.1, nothing else."""
    with socket.socket() as decoy:
        decoy.bind(("127.0.0.1", 0))
        decoy.listen(4)
        decoy.settimeout(3)
        port = decoy.getsockname()[1]
        for name in ("127.0.0.1", "localhost"):
            try:
                with socket.create_connection((p.host, p.port), timeout=3) as s:
                    s.sendall(f"CONNECT {name}:{port} HTTP/1.1\r\nHost: {name}:{port}\r\n\r\n".encode())
                    decoy.accept()[0].close()
            except OSError:
                continue
            return Check(None, f"the proxy {p.url} forwards to this machine's own addresses: through it a program in "
                               "the sandbox reaches services on this machine, though the sandbox closes them",
                         "Make the proxy refuse loopback and private destinations (127.0.0.0/8, ::1 and this "
                         "machine's own addresses), or accept that the AI at work can use local services that ask for no "
                         "password. The page of `sia open` asks for its link.")
    return Check(True, f"the proxy {p.url} does not forward to this machine")


def _real_programs(k, raw: dict | None) -> list[str]:
    """The real agent programs the home's config uses (the one `sia init` writes, without a config)."""
    try:
        programs = sorted(agents.from_config(k.config.checked().agent).programs) if raw is not None else [supply.FIRST]
    except agents.NoModel as e:
        programs = [e.program]
    except limits.ConfigError:
        programs = []  # the config check says why
    return [p for p in programs if not supply.program(p).fake]


def _programs(k, raw: dict | None) -> list[Check]:
    """Each real agent program the home's config uses: installed, in a form the sandbox runs. The first entry says
    whether all of them are."""
    out = []
    try:
        team = agents.from_config(k.config.checked().agent) if raw is not None else None
    except limits.ConfigError:
        team = None  # the config check says why
    for name in _real_programs(k, raw):
        if launcher.SYSTEM == "linux" and supply.program(name).linux == supply.NO:
            continue  # _on_linux says so; no install or login would change it
        if team is not None and supply.program(name).settings:
            # the Kernel config names its programs: the adapter says whether it can start, as startable does before a Run
            unready = team.adapters[name].unready(k)
            out.append(Check(False, unready.why, unready.fix) if unready
                       else Check(True, f"{supply.program(name).plain} is installed and can start"))
            continue
        out.append(installed(name))
    if launcher.SYSTEM == "linux":
        out += _on_linux(_real_programs(k, raw), (raw or {}).get("linux"))
    return [Check(all(c.ok is not False for c in out), ""), *out]


def _on_linux(names: list[str], opted) -> list[Check]:
    """Linux: a program that does not run there, or is experimental without the opt-in, fails (launcher.linux_problem);
    one experimental there and opted in is a note that it is unproven (ADR-0039)."""
    try:
        why = launcher.linux_problem(names, opted)
    except limits.ConfigError as e:
        why = str(e)
    if why:
        return [Check(False, why.removeprefix("SIA did not start: "))]
    trying = [supply.program(p).plain for p in names if supply.program(p).linux == supply.EXPERIMENTAL]
    return [Check(None, f"{', '.join(trying)} on Linux is experimental: built for it but not yet proven on a real "
                        "Linux machine (ADR-0039); a failure there is worth reporting")] if trying else []


def _logins(k, raw: dict) -> list[Check]:
    """Each real agent program ready to work (_login). One that only stands behind the others and cannot is no more than a note:
    new work goes on without it."""
    cfg, out = k.config.checked(), []
    first = agents.from_config(cfg.agent).first(cfg.parallel_attempts)
    for name in _real_programs(k, raw):
        found = _login(k, name)
        out += found if name in first else [c if c.ok is not False else replace(
            c, ok=None, says=f"{c.says.rstrip('.')}. New work does not need it: its seat stands behind the others") for c in found]
    return out


def _login(k, name: str) -> list[Check]:
    """One tiny call of this program in a throwaway folder: the live check before every dispatch (login_check.check), or, for a
    program that works through the Kernel's model gateway, a word of its own."""
    plain = supply.program(name).plain
    if name in agents.GATEWAY_SETTINGS:
        stopped = model_login.check(k, name)
        if stopped is None:
            return [Check(True, f"{plain} reaches its model and answers in the sandbox"), *_still_on_record(k, name),
                    *(Check(None, f"Orders do not need this model: {x.why}", x.fix) for x in model_login.spare(k, name))]
        if stopped.until:  # nothing to mend: it goes on by itself
            return [Check(None, f"{plain} was not asked: {stopped.why} It goes on tomorrow",
                          f"To go on today, raise that limit in {k.config.real}.")]
        return [Check(False, f"{plain} cannot work: {stopped.why}", stopped.fix)]
    root = Path(os.path.realpath(tempfile.mkdtemp(prefix="sia-doctor-")))
    try:
        why = login_check.check(k, name, root / "check")
    except login_check.Untold as e:
        return [Check(False, f"nobody can tell whether {plain} works: {e}", e.fix)]
    finally:
        shutil.rmtree(root, ignore_errors=True)
    if why:
        return [Check(False, f"{plain} cannot work: {why}", login_check.what_to_do(k, name).strip())]
    return [Check(True, f"{plain} is logged in" + (" and answers in the sandbox" if name in login_check.LIVE else
                                                   " (its stored login; the first call tells whether it still works)")),
            *_still_on_record(k, name)]


def _still_on_record(k, name: str) -> list[Check]:
    """`sia doctor` only reads, so what SIA has on record about a login that works again stays there."""
    return [Check(None, f"that login is still on record as not working: {login_check.said(k, name)}",
                  "SIA finds out by itself, at its next look or call. A look comes within an hour, and at once when SIA starts or after `sia resume`.")
            ] if name in login_check.broken(k) else []


def _shell_proxy() -> list[Check]:
    """A note when the shell names a proxy the Kernel config does not: SIA uses only the config's."""
    net = launcher.network()
    names = shell_proxy_names()
    if not net.said or net.proxy or not names:
        return []
    return [Check(None, f"your shell sets {', '.join(names)}, which SIA does not use: the Kernel config says this "
                        "machine connects directly",
                  'If it needs a proxy, set "network" in the Kernel config to {"proxy": "http://HOST:PORT"}. Only '
                  "an HTTP proxy works; a SOCKS-only proxy is not supported.")]


def shell_proxy_names() -> list[str]:
    """The proxy variables this shell sets (names only: a value can hold a password)."""
    return [n for n in SHELL_PROXY if os.environ.get(n)]


def _disk(home: Path) -> Check:
    free = shutil.disk_usage(_existing(home)).free
    says = f"{free / 1024 ** 3:.1f} GB free where the home is"
    if free < gates.LEAST_FREE_BYTES:
        return Check(False, says, f"Free at least {gates.LEAST_FREE_BYTES // 1024 ** 3} GB: each Run copies a repository.")
    return Check(True, says)


def _existing(path: Path) -> Path:
    while not path.exists() and path != path.parent:
        path = path.parent
    return path


# ---------------------------------------------------------------- a project's test command

def try_tests(k, p, notes: tuple[str, ...] = ()) -> tuple[bool | None, str, dict[str, str] | None]:
    """The project's test command, tried once on the last commit of its branch, laid out as for a Run's checks. It uses no plan.
    (Whether it passed, None when nobody knows; its last lines, or why not; what projects.about_packages takes.) What it found is
    kept, with what SIA said before (notes; projects.tests_found), if it is still about what the project is (_as_tried)."""
    seconds, problem = candidate_checks.timeout_from(k.config.raw())
    try:
        if problem:
            raise limits.ConfigError(problem)
        with filelock.hold(k.kernel_dir / "state" / "try-once.lock"):  # two at once would fetch into one mirror and lay out in one folder
            repo, commit = _last_commit(k, p)
            if commit is None:
                raise limits.ConfigError(f"{p.name} has no commit yet, so there is nothing to test")
            tree = project_tree.tree_of(repo, commit)
            passed, says, missed = _tried(k, p, repo, commit, tree, seconds)
            if _as_tried(k, p, tree):
                projects.tests_found(k, p, passed, says, notes, missed, tree)
    except (project_tree.BadTree, project_tree.NoBranch, limits.ConfigError, OSError, ValueError) as e:
        return None, f"Nobody knows yet whether it passes: {str(e).rstrip('.')}.", None
    return passed, says, None if passed else missed


def _as_tried(k, p, tree: str) -> bool:
    """Whether p still has the test command of a try that ran on this git tree, and the branch still has those files. What a Run or
    another try found meanwhile says nothing of that. While GitHub cannot be asked, the branch counts as it was."""
    now = projects.registered(k).get(p.name)
    if now is None or now.check != p.check:
        return False
    with contextlib.suppress(limits.ConfigError):
        return project_tree.tree_of(*_last_commit(k, now)) == tree
    return True


def _tried(k, p, repo: Path, commit: str, tree: str, seconds: float) -> tuple[bool | None, str, dict[str, str] | None]:
    if why := project_tree.tree_problems(repo, tree):  # each of its Orders would end at once (project_flow)
        return None, f"SIA cannot work on this project as it is: it {why}.", None
    try:
        projects.test_command(k, p.check_text, (repo, commit))
    except ValueError as e:  # one from before SIA refused it can pass and test nothing
        return False, str(e), None

    def lay_out(folder: Path) -> None:
        project_tree.export(repo, tree, folder)
        line = projects.line_of(k, p.name)
        if line and not projects.line_problem(k, p.name):  # the command may use the tools in ../line/
            line_packages.put_line(k, {"line": {"name": line, "number": line_packages.line_current(k, line)}}, folder.parent)
    ran: dict = {}
    code, out = sandbox_run.try_once(k, p.check, lay_out, seconds, projects.packages(k, p.name), ran)
    if code is None:
        return None, f"It was not done after {seconds:g} seconds, and a Run gives it no more.", ran["missed"]
    last = _last_lines(out)
    said = f"Its last lines:\n{last}" if last else "It printed nothing."
    if code == 0:
        return True, said if last else f"{said} If your tests print something when you run them, this command does not run them.", ran["missed"]
    missing = f" With 127, a shell says that it found no program of that name. {projects.PROGRAMS}" if code == 127 else ""
    return False, f"It did not pass: exit code {code}.{missing} {said}", ran["missed"]


COLOUR = re.compile(r"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07\x1b]*(?:\x07|\x1b\\)|[@-Z\\-_])")  # and whatever else a terminal takes as an order


def _last_lines(out: str) -> str:
    """The end of what a program printed, as a terminal shows it: no line that is empty or only drawn."""
    seen = (line.rpartition("\r")[2] for line in COLOUR.sub("", out).replace("\r\n", "\n").split("\n"))
    lines = ["".join(c for c in line if c == "\t" or c.isprintable()).rstrip()[:300] for line in seen]
    return "\n".join([line for line in lines if re.search(r"\w", line)][-8:])


def _last_commit(k, p) -> tuple[Path, str | None]:
    """The repository where SIA has the last commit of p's branch, and that commit; None while the project is empty. What is on
    GitHub is fetched first, as a Run does."""
    gh = project_tree.channel(k, p)
    if not p.here:
        return project_tree.mirror(k, p), project_tree.fetch(k, p, gh)
    remote = gh.look_remote()
    refs = project_tree.remote_refs(*remote) if remote else {}
    if why := project_tree.missing_branch(p.branch, refs):
        raise project_tree.NoBranch(why)
    return project_tree.local_copy(k, p.name), refs.get(f"refs/heads/{p.branch}")


def try_command(k, name: str | None, as_json: bool) -> tuple[int, str]:
    """`sia project try <name> [--json]`: try_tests by itself, on the newest commits: what is on GitHub, or in the person's folder.
    Exit 0 when it passed, 1 when it did not or when nobody knows, as for a project without tests, 2 for one that is not registered."""
    def stop(*_) -> None:  # as at Ctrl-C, and a second one does not cut the clean-up short
        for s in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
            signal.signal(s, signal.SIG_IGN)
        raise KeyboardInterrupt
    for s in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
        if signal.getsignal(s) != signal.SIG_IGN:
            signal.signal(s, stop)
    try:
        there, wrong = projects.registry(k.config.whole())
    except config.Unchanged as e:
        there, wrong = {}, str(e)
    else:
        wrong = wrong and projects.written_wrong(wrong)
    p, notes, missed = there.get(name), [], None
    if p is None:
        code, passed, says = 2, None, (f"{wrong}." if wrong else f"SIA has no project named {name}." if name else
                                       "Name the project whose test command SIA should try: `sia project try <name>`.")
    elif not p.has_tests:
        code, passed, says = 1, None, (f"{name} has no tests yet. Once it has some, name the command that runs them: "
                                       f"`sia project onboard {shlex.quote(p.repo)} --check \"<command>\"`.")
    else:
        mine = projects.folder_of(k.config.raw()["projects"][name]) if p.here else None
        try:
            notes = _taken(k, p, mine)
            if not as_json:
                questions.say(*(onboard.told(s, False) for s in notes), f"SIA tries `{p.check_text}` once, in the sandbox, on its copy of "
                              f"{p.name}. This uses none of your plan. Ctrl-C ends it.")
            passed, says, missed = try_tests(k, p, tuple(s.text for s in notes))
        except KeyboardInterrupt:
            passed, says = None, "It was stopped, so nobody knows yet whether it passes."
        code = 0 if passed else 1
    besides = projects.packages_notes(k, name, missed)
    if as_json:
        return code, json.dumps({"passed": passed, "says": says, "notes": [*(s.text for s in notes), *besides]}, ensure_ascii=False)
    if passed is False:
        repair = (f"Push a repair to {p.repo} and write this again" if not p.here else
                  f"Repair it in {mine} and write this again" if mine and p.saves else
                  f"Commit a repair on the branch {project_tree.branch_there(k, name) or p.branch} of {mine} and write this again" if mine else
                  "Commit a repair in your folder and connect that again")
        says += (f"\nSIA takes no change until it passes. {repair}, or give another command: "
                 f"`sia project onboard {shlex.quote(mine or p.repo)} --check \"<command>\"`")
    return code, "\n".join((f"It passed. {says}" if passed else says, *besides))


def _taken(k, p: project_tree.Project, mine: str | None) -> list[onboard.Step]:
    """What SIA took from the person's folder, if it knows one, and why it took nothing, or not what is in no commit there
    (own_folder.save, onboard.catch_up)."""
    if mine is None:
        return []
    notes = []
    try:
        if not os.path.isdir(mine):
            raise onboard.Refused("that folder is not there any more", f"Say where it is now: `sia project folder {p.name} <folder>`")
        if p.saves:
            saved = own_folder.save(k, p, before="SIA tries your tests")
            unsaved = saved.newer and f"SIA goes by your last commit, because it cannot save what you changed since: {saved.newer.rstrip('.')}"
            notes = [onboard.Step(text, note=True) for text in (saved.mended, unsaved) if text]
        return [*notes, *onboard.catch_up(k, p.name, mine)]
    except (onboard.Refused, limits.ConfigError) as e:
        return [*notes, onboard.Step(f"SIA took nothing from {mine}: {str(e).rstrip('.')}", note=True)]


# ---------------------------------------------------------------- sia init

def no_new_home(home: Path, agent: str) -> str:
    """Why no new home for this agent program can be made at that folder; "" when it can."""
    kernel_dir = home / "kernel"
    if (kernel_dir / "config.json").exists():
        return f"{home} already has a Kernel ({kernel_dir}); nothing was written."
    top = next((p for p in (home, *home.parents) if (p / ".git").exists()), None)
    if top and not project_tree.ignored(top, home):
        return (f"{home} is inside the git repository {top}. SIA keeps a login in its home, and git could pick it up "
                "there. Name a folder outside it.")
    real = Path(os.path.realpath(home))
    if top := next((p for p in (real, *real.parents) if (p / kernels.INSTALLED).exists()), None):
        return f"{home} is inside {top}, where SIA is installed. The next install replaces that folder. Name one outside it."
    if kernel_dir.exists():
        return (f"{home} has a kernel folder without its kernel/config.json. If it was a home, put that file back; if you "
                "do not need it, delete the folder. Or name another one.")
    return model_login.no_room(home, agent)


USD = 5  # what the config holds where no program of the home reports dollars: nothing there can reach it


def make_home(home: Path, usd: int | float | None, minutes: int | float, proxy: str | None, agent: str = supply.FIRST) -> Path:
    """Write the one file of a new home, its minimal valid Kernel config, and return it: valid as it is, or, when agent
    works with a model that the person has yet to name (model_login), once they have. ConfigError, and nothing is written,
    when no home can be made there (no_new_home), the proxy is wrong, or agent reports dollars and there is no cap for
    them."""
    kernel_dir = home / "kernel"
    if why := no_new_home(home, agent):
        raise limits.ConfigError(why)
    try:
        launcher.checked_network({"proxy": proxy})
    except limits.ConfigError as e:
        raise limits.ConfigError(f"--proxy: {limits.refusal_reason(e)}") from None
    if usd is None and supply.program(agent).dollars:
        raise limits.ConfigError(f"{supply.program(agent).plain} reports dollars, so a Run needs a cap in them: add --usd N.")
    raw = {"limits": {"per_attempt_usd": USD if usd is None else usd, "per_attempt_minutes": minutes},
           "agent": {"slots": [{"implementer": agent, "reviewer": agent}]},
           "parallel_attempts": 1,
           "network": {"proxy": proxy},
           "github": {"kind": "local"},
           "merge_projects": False,
           "decision_maker": {"kind": "cli"}}
    kernel_dir.mkdir(parents=True)
    file = kernel_dir / "config.json"
    file.write_text(json.dumps(raw, indent=2) + "\n")
    try:
        config.check(file)  # what serve reads: a mistake here is a bug in this function
    except agents.NoModel:
        pass
    return file


def init(argv: list[str]) -> int:
    """`sia init <home> --minutes N [--agent NAME] [--usd N] [--proxy URL]`: make_home, then the next commands."""
    p = argparse.ArgumentParser(prog="sia init", description=(
        "Make a new SIA home with a minimal Kernel config: one seat, one program for every station, "
        "the local queue (nothing on GitHub), project pull requests left for you to merge, your caps for each Run. It "
        "creates nothing on GitHub and changes no login."))
    p.add_argument("home", help="the folder to make, such as ~/sia-home")
    agent_option(p)
    p.add_argument("--minutes", required=True, type=questions.positive, help="each Run's time cap in minutes, such as 60")
    p.add_argument("--usd", type=questions.positive, help=(
        "each Run's spend cap in dollars at public prices, such as 5 (a backstop: plans count usage instead). Needed for "
        f"{' and '.join(p.plain for p in map(supply.program, supply.STARTERS) if p.dollars)}; the others report no dollars, "
        "so nothing reaches it"))
    p.add_argument("--proxy", help="http://HOST:PORT when this machine reaches the internet through an HTTP proxy "
                                   "(a SOCKS-only proxy is not supported); leave it out to connect directly")
    args = p.parse_args(argv)
    home, agent = Path(os.path.realpath(os.path.expanduser(args.home))), supply.program(args.agent or supply.FIRST)
    try:
        file = make_home(home, args.usd, args.minutes, args.proxy, agent.name)
    except limits.ConfigError as e:
        print(f"sia init: {e}", file=sys.stderr)
        return 2
    me, shell = sia(home), shell_proxy_names()
    caps = f"${args.usd} and {args.minutes} minutes" if agent.dollars else f"{args.minutes} minutes"
    lines = [f"Made the SIA home {home}. Its Kernel config, {file}, has one seat, where "
             f"{agent.plain} does the work, the local queue, Runs capped at {caps}, and "
             + (f"the proxy {args.proxy}." if args.proxy else "a direct connection to the internet."),
             "On GitHub, SIA opens each project's pull request and leaves the merge to you (merge_projects). Picking "
             + ("its own work and the keeper" if kernel_gate.not_here() else "its own work, the keeper and changes to the Kernel")
             + " stay off until you turn them on."]
    if shell and not args.proxy:
        lines.append(f"Your shell sets {', '.join(shell)}, which SIA does not use: this config connects directly. If "
                     'this machine needs a proxy, set "network" in the config to {"proxy": "http://HOST:PORT"}. Only '
                     "an HTTP proxy works; a SOCKS-only proxy is not supported.")
    lines += ["", "Next:"]
    steps = [f"{me} {agent.login}    (you run it once: {_stores(agent)})",
             f"{me} doctor    (it checks this machine and the home)",
             f'{me} project onboard <your project folder, or owner/repo> --check "<test command>" --dry-run',
             f"{me} serve"]
    lines += [f"  {n}. {step}" for n, step in enumerate(steps, 1)]
    print("\n".join(lines))
    return 0


def _stores(p: supply.Program) -> str:
    return "it asks for the model to work with, and its key" if p.name in agents.GATEWAY_SETTINGS else "a login of SIA's own"


def agent_option(p: argparse.ArgumentParser) -> None:
    """--agent, for the commands that make a home."""
    first, *others = (supply.program(x) for x in supply.STARTERS)
    p.add_argument("--agent", choices=supply.STARTERS, help=(
        f"the program that does the work: {first.name}, the default for a new home, or "
        + " or ".join(f"{x.name} for {x.plain}" for x in others)))
