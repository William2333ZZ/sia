"""`sia open` (protected Kernel): show a SIA home in the browser.

The page is SIA console, a program from a repository of its own that runs as the person, outside every sandbox. So what
runs is written here and nowhere else (ADR-0044): one commit of one repository, checked byte for byte at every start, in
one folder that no agent can write. No setting, home, Order, Line or part of SIA's own can name another; only the person
can, with --console, for that one time.

The page answers only who has its link, which holds a key that each start makes anew. Its address stays the same: no agent
can take one of the ports kept for it (launcher.PAGE_PORTS). The link goes to the terminal, to the browser and to one file
that no agent can read, never to a command line: on macOS an agent can read those of every program.

One page serves a home at a time. It holds a lock for as long as it lives and its link is in the locked file, so a second
`sia open` finds it there. A page is never looked for by its port: an agent may listen on one and pose as it.

A page that a click opened (kernel/desktop.py) has no terminal. It outlives its command, and ends by itself.
"""

from __future__ import annotations

import argparse
import contextlib
import errno
import fcntl
import hashlib
import http.client
import os
import platform
import re
import select
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from urllib.parse import urlsplit

from kernel import config, doctor, kernels, launcher, runs

URL = "https://github.com/William2333ZZ/sia-console.git"
COMMIT = "e878ff013c3314f6a769937e6b1e621220271c79"  # docs/operator-guide.md, Releases, says when to move it
FOLDER = launcher.HOME / ".sia-open"  # the page as downloaded, and for each home the lock of its page
DOWNLOAD_SECONDS = 60
UNUSED_MINUTES = 24 * 60  # a page that a click opened ends after so long without a tab: browsers put one to sleep that nobody looks at
# How long a click waits for what has the lock of its page, before it ends that and starts anew
ANSWER_SECONDS = 5  # a page that is up
START_SECONDS = 10  # one that starts, which takes a second or two
GET_SECONDS = 3 * DOWNLOAD_SECONDS  # a command before that: it may wait for another's download, then need one of its own
END_SECONDS = 5  # and what it has told to end
BROWSER_SECONDS = 3  # and a browser, which may stay until it is closed
A_MOMENT = 2  # after that a click says that it is at work
LINK = re.compile(r"http://127\.0\.0\.1:\d+/[\w#=-]*")
WITH_KEY = re.compile(r"http://127\.0\.0\.1:\d+/#key=[\w-]+")
# What a locked file says, each word added to the last: the process to stop, and the link once the page is up. It is a web
# page that leads there, for a browser that is started by a command line. The first process is the command that starts the
# page, the last one the page.
HELD, LEADS = "<!-- %d -->", '<script>location.replace("%s")</script>'
FOUND = re.compile(rf'(?:<!-- \d+ -->)*<!-- (\d+) -->(?:<script>location\.replace\("({LINK.pattern})"\)</script>)?')


BROWSES = "import sys, webbrowser; sys.exit(not webbrowser.open(sys.stdin.read()))"
NO_ROOM = f"There is no room left on this disk for SIA's page, which goes to {FOLDER}: free some, then run this again."
NO_GIT = f"SIA gets its page with git, which {{}}: {doctor.INSTALL_GIT} Then run this again."
NO_BROWSER = "SIA's page is up, but no browser opened to show it: open your browser, then click SIA again."
STUCK = "SIA's page is held up by something that does not end: restart this computer, then run this again."
# The link opens whatever has that port on the person's own computer. So ssh ends when it cannot have it, and the first
# 127.0.0.1 is there because without it ssh on a Mac is content with ::1
WAY_THERE = """
To see the page in the browser on your own computer:

  1. There, open a new terminal and type this line. In place of LOGIN put all
     that you type after `ssh` to log in here, such as user@address.

    ssh -N -o ExitOnForwardFailure=yes -L 127.0.0.1:{port}:127.0.0.1:{port} LOGIN

     It may ask for your password. Then it shows nothing, and you let it run.
     If it says that the address is in use already, stop this page with Ctrl+C
     and open it with `sia open --port 50999`.
     If you log in over a computer in between, type the line on both, each
     time with the login of the next one.

  2. There, open the link below in the browser.

A VS Code that is itself connected to this computer needs only step 2.
"""
ON_WINDOWS = "\nOpen the link below in your browser on Windows.\n"


class Refused(Exception):
    """No page, and why, in one sentence with what to do. clicked: the same for who clicked, where that is something else."""
    def __init__(self, why: str, clicked: str = "") -> None:
        super().__init__(why)
        self.clicked = clicked or why


def say(*lines: str) -> None:
    print("\n".join(lines), flush=True)


def options(p: argparse.ArgumentParser) -> None:
    p.add_argument("folder", nargs="?", metavar="HOME", help=f"the SIA home (without it SIA_HOME, else {doctor.USUAL_HOME})")
    p.add_argument("--home", default=argparse.SUPPRESS, help=argparse.SUPPRESS)
    p.add_argument("--port", default="0", help="give the page this port. Without it the page keeps one of its own that no program of a "
                                               "Run can listen on, which is safer: SECURITY.md says why")
    p.add_argument("--no-browser", action="store_true", help="leave the browser closed; the link is printed either way")
    p.add_argument("--console", metavar="FOLDER", help="run the copy of SIA console in this folder of yours, unchecked, "
                                                      "instead of the one SIA downloads")
    p.add_argument("--app", action="store_true", help="put SIA among your apps instead, so that a click opens the page of this home. "
                                                      "It starts no page now")
    p.add_argument("--clicked", action="store_true", help=argparse.SUPPRESS)  # how that app runs it
    p.add_argument("--renew", action="store_true", help=argparse.SUPPRESS)  # how a page that it opened runs it, once SIA was updated


def home_of(argv: list[str]) -> str:
    """The home that `sia open <argv>` names, or "": here it may stand after the command."""
    p = argparse.ArgumentParser(prog="sia open", description=(
        "Show a home in your browser until Ctrl+C: what waits for you, what is at work and what comes next. SIA goes on without "
        "the page."))
    options(p)
    named = p.parse_args(argv)
    if named.app and (named.port != "0" or named.no_browser or named.console):
        p.error("--app takes only a home: a click opens SIA's own page, on a port that SIA keeps for it")
    return named.folder or getattr(named, "home", "")


def run(home: Path, port: str = "0", own: str | None = None, browser: bool = True, hint: str = "") -> int:
    """Show home until Ctrl-C. When its page is up already, only say where, and open the browser on that one. hint: one line
    more, for a person who sees the page come up."""
    def show() -> int:
        with _open(_lock_of(home)) as held:
            if up := _already_up(held):
                process, link = _answering(up)
                ends = ("A click opened it, and it ends after a day in which no tab asked it for anything. To stop it now"
                        if _clicked(held.name, process) else "Ctrl+C in the terminal where it runs stops it, and so does")
                _lead(link, held.name, browser)
                say(f"The page of this home is open already: {link}", f"{ends}: kill {process}", *([hint] if hint else []))
                return runs.EXIT_OK
            argv = _command(home, port, own)
            if hint:
                say(hint)
            return _serve(argv, held, browser)
    return told(show)


def click(home: Path, tell) -> int:
    """Show home as a click does: with no terminal, so a page that has to start outlives this command. It ends with the page
    or with one sentence, whatever is in the way (_make_way). tell: how a person hears of what takes a while."""
    waits = threading.Timer(A_MOMENT, tell, ["SIA's page is starting."])

    def tell_now(text: str) -> None:
        waits.cancel()
        tell(text)

    def show() -> int:
        waits.start()
        try:
            try:
                (home / "kernel" / "config.json").read_bytes()
            except PermissionError:  # macOS may tell the app that the file is there, and still not let it be read
                raise Refused(f"This computer does not let SIA's app read your SIA home, the folder {home}: allow it, then click "
                              "SIA again. On a Mac that is in System Settings, Privacy & Security, Files & Folders.") from None
            except (FileNotFoundError, NotADirectoryError):
                raise Refused(f"The SIA home that this app opens is gone: put the folder {home} back, then run this again. To have "
                              f"the app open another one: `{doctor.sia(None, '--home')} FOLDER open --app`") from None
            with _open(_lock_of(home)) as held:
                link = _make_way(held) or _leave(
                    [*_command(home, tell=tell_now, turn=_take_soon), "--until-unused", str(UNUSED_MINUTES)], held)
            waits.cancel()  # the page is up, and a browser may take longer
            if not _show(link, held.name, BROWSER_SECONDS):
                raise Refused(NO_BROWSER)
            return runs.EXIT_OK
        except Refused as e:
            raise Refused(e.clicked) from None
        except KeyboardInterrupt:  # another click ended this one and goes on in its place, or the computer shuts down
            return runs.EXIT_OK
        finally:
            waits.cancel()

    def say_to_who_clicked(*lines: str) -> None:
        said = "\n".join(lines).replace("run this again", "click SIA again").replace(
            "make this app again", f"make this app again with `{doctor.sia(home, 'open', '--app')}`")
        say(said if "click SIA again" in said else f"{said} Click SIA again when that is repaired.")
    return runs.EXIT_SAID if told(show, say_to_who_clicked) else runs.EXIT_OK


def renew(home: Path) -> int:
    """Put this SIA's page in the place of an older one that a click opened, at its address and with its key, so that the open
    tabs go on with it. Only on a port where no agent can listen, for between the two pages nobody has it. The page itself asks
    for this while nobody is at anything there (its server/renew.py), and reads the exit code: EXIT_PAUSED says that the newer
    one is only on this computer now. That can take minutes, in which the person may have begun something, so it asks again."""
    def show() -> int:
        with _open(_lock_of(home)) as held:
            text = _take(held)
            process, link = found.groups("") if (found := FOUND.fullmatch(text or "")) else ("", "")
            if _clicked(held.name, process) in ("", COMMIT) or urlsplit(link).port not in launcher.PAGE_PORTS:
                return runs.EXIT_OK
            was_here = _whole(FOLDER / COMMIT)
            argv = _command(home, str(urlsplit(link).port), turn=_take_soon)
            if not was_here:
                return runs.EXIT_PAUSED
            _end(process, held, text)
            if _take(held) is None:  # else a click came in between, and brings its own
                _leave([*argv, "--until-unused", str(UNUSED_MINUTES), "--keep-key"], held, link.partition("#key=")[2])
            return runs.EXIT_OK
    return told(show)


def check(home: Path) -> int:
    """Refuse a home that no page can show here. It gets no page."""
    _lock_of(home)
    return runs.EXIT_OK


def prepare(home: Path) -> None:
    """Check and get all that the page of home needs, so that a first click has only to start it."""
    _lock_of(home)
    _command(home)


def told(show, say=say) -> int:
    """The exit code of show, which opens a page or prepares one. What stands in its way is said in one sentence."""
    for s in (signal.SIGTERM, signal.SIGHUP):  # a kill, and the terminal's window closed; nohup has the second one ignored
        if signal.getsignal(s) == signal.SIG_DFL:
            signal.signal(s, signal.default_int_handler)
    try:
        return show()
    except Refused as e:
        say(str(e))
        return runs.EXIT_REFUSED
    except KeyboardInterrupt:
        say("", "Stopped.")
        return runs.EXIT_PAUSED
    except BrokenPipeError:  # nobody reads on, as after Ctrl-C in `sia open | tee log`
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
        return runs.EXIT_OK
    except OSError as e:
        why = f"{e.strerror}: {e.filename}" if e.filename else str(e)
        if e.errno in (errno.ENOSPC, errno.EDQUOT):
            say(NO_ROOM)
        elif str(e.filename).startswith(str(FOLDER)):
            say(f"SIA keeps its page in the folder {FOLDER} and cannot use it ({why}): make it a folder that you can write in, "
                "or move it away, then run this again.")
        else:
            say(f"The page cannot be shown ({why}).")
        return runs.EXIT_FAILED


def thrown_away(home: Path) -> bool:
    """Whether home is the demo's, or another that will not stay."""
    return Path(os.path.realpath(tempfile.gettempdir())) in home.parents


def _lock_of(home: Path) -> Path:
    """The file that the page of home locks. Refused when home is none."""
    if not doctor.is_home(home):
        raise Refused(doctor.no_home(home))
    config.Config(home / "kernel").read_machine()
    FOLDER.mkdir(mode=0o700, exist_ok=True)
    (FOLDER / "homes").mkdir(exist_ok=True)
    return FOLDER / "homes" / f"{hashlib.sha256(os.fsencode(home)).hexdigest()[:16]}.html"


def _open(path: Path):
    return open(path, "a+", opener=lambda name, flags: os.open(name, flags, 0o600))


def _take(held) -> str | None:
    """None once the lock of this file is ours, else what the file says of who has it."""
    try:
        fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        held.seek(0)
        return held.read()
    held.truncate(0)
    held.write(HELD % os.getpid())
    held.flush()
    return None


def _already_up(held) -> tuple[str, str] | None:
    """The process and the link of the page that has the lock of this file; None once the lock is ours. While another `sia
    open` has it and no page is up, it waits, and says for whom."""
    say_so = time.monotonic() + 1
    while (text := _take(held)) is not None:
        other = FOUND.fullmatch(text)
        if other and other[2]:
            return other[1], other[2]
        if other and time.monotonic() > say_so:
            say(f"Another `sia open` is starting a page, so this one waits. If Ctrl+Z paused that one, type fg in its terminal, or "
                f"stop it: kill {other[1]}; kill -CONT {other[1]}")
            say_so = float("inf")
        time.sleep(0.1)
    return None


def _make_way(held) -> str | None:
    """The link of the page that has the lock of this file, once it answers; None once the lock is ours. A click has nobody
    who could end what is in its way, so it does: a page that another SIA's click started, at once, and all else that has
    the lock when it has had the time that its step takes. What that costs is in ADR-0044."""
    while (text := _take(held)) is not None:
        found = FOUND.fullmatch(text)
        process, link = found.groups() if found else (None, None)
        seconds = ANSWER_SECONDS if link else START_SECONDS if text.count("<!--") > 1 else GET_SECONDS
        if link and _clicked(held.name, process) not in ("", COMMIT):
            seconds = 0
        end = time.monotonic() + seconds
        while time.monotonic() < end and _take(held) == text:
            if link and _answers(link):
                return link
            time.sleep(0.1)
        if _take(held) == text:
            _end(process, held, text)
    return None


def _end(process: str | None, held, text: str) -> None:
    """End the process that has the lock of this file, as Ctrl-C does and one that hangs for good, until the file no longer
    says text."""
    for s in (signal.SIGTERM, signal.SIGKILL) if process else ():
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.kill(int(process), s)
            os.kill(int(process), signal.SIGCONT)  # one that is paused hears nothing before
        end = time.monotonic() + END_SECONDS
        while time.monotonic() < end:
            if _take(held) != text:
                return
            time.sleep(0.05)
    raise Refused(STUCK)


def _take_soon(held) -> None:
    """Wait for this lock as a click does that may end nobody who has it: it can be the start of another home's page."""
    end = time.monotonic() + GET_SECONDS
    while _take(held) is not None:
        if time.monotonic() > end:
            raise Refused(STUCK)
        time.sleep(0.1)


def _answering(up: tuple[str, str]) -> tuple[str, str]:
    process, link = up
    if not _answers(link):
        raise Refused(f"The page of this home is open already and does not answer: stop it with `kill -9 {process}`, then run this again.")
    return up


def _answers(link: str) -> bool:
    page = http.client.HTTPConnection(urlsplit(link).netloc, timeout=ANSWER_SECONDS)
    try:
        page.request("GET", "/")
        return page.getresponse().status == 200
    except (OSError, http.client.HTTPException):
        return False
    finally:
        page.close()


def way_there() -> str:
    """What to say to a person whose browser is on another computer, with a gap for the port; "" when it is on this one.
    SSH_CONNECTION says that they logged in from another one. `sudo -i` takes it away, but a Linux that can show no window of
    its own has no browser either: a DISPLAY that names a host is another computer's screen. WSL without a screen is
    Windows' own, which reaches the link."""
    if os.environ.get("SSH_CONNECTION"):
        return WAY_THERE
    if launcher.SYSTEM != "linux" or os.environ.get("WAYLAND_DISPLAY") or os.environ.get("DISPLAY", "").startswith((":", "unix")):
        return ""
    return ON_WINDOWS if "microsoft" in platform.release().lower() else WAY_THERE


def _lead(link: str, file: str, browser: bool) -> None:
    """Bring the person to link, which is said next: in the browser here, or with the way to it from where their browser is."""
    if way := way_there():
        say(way.format(port=urlsplit(link).port))
    elif browser:
        _show(link, file)


def _show(link: str, file: str, seconds: float = 0) -> bool:
    """Open the browser on link, which file leads to. False when that failed within so many seconds. It waits no longer: some
    browsers stay until they are closed. On macOS an agent can read every command line, so the link is in none. Elsewhere it
    is in the browser's: not every browser there can read a file in a hidden folder."""
    argv, words = [sys.executable, "-I", "-c", BROWSES], link
    if launcher.SYSTEM == "darwin" and os.environ.get("BROWSER"):
        words = Path(file).as_uri()
    elif launcher.SYSTEM == "darwin":
        argv, words = ["osascript"], f'open location "{link}"'
    try:
        p = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, text=True,
                             start_new_session=True)  # Ctrl-C here is not for the browser
        p.stdin.write(words)
        p.stdin.close()
        return p.wait(seconds) == 0
    except subprocess.TimeoutExpired:
        return True
    except OSError:
        return False


def _own(folder: str) -> Path:
    path = Path(os.path.realpath(os.path.expanduser(folder)))
    if not (path / "server" / "main.py").is_file():
        raise Refused(f"{path} is not a copy of SIA console, it has no server/main.py: name the folder you cloned {URL} into.")
    return path


def _command(home: Path, port: str = "0", own: str | None = None, tell=say, turn=_already_up) -> list[str]:
    """What runs the page of home, once the page is here. turn: how it waits for another download of the page."""
    kept = f"{launcher.PAGE_PORTS[0]}-{launcher.PAGE_PORTS[-1]}"
    # -B: Python writes nothing into the copy, which has to stay as it came (_whole)
    argv = [sys.executable, "-B", str((_own(own) if own else _downloaded(tell, turn)) / "server" / "main.py"), "--home", str(home),
            "--sia", str(kernels.entry()), *(["--port", port] if own or port != "0" else ["--ports", kept])]
    if thrown_away(home):  # the page's data goes with it
        argv += ["--state", str(home.with_name(f"{home.name}-page"))]
    return argv


# ---------------------------------------------------------------- the page as downloaded

def _downloaded(tell, turn) -> Path:
    """The files of COMMIT: what an earlier run kept, when that is whole, else new from GitHub."""
    kept = FOLDER / COMMIT
    with _open(FOLDER / "download.lock") as held:
        turn(held)
        if _whole(kept):
            return kept / "files"
        tell(f"The copy of SIA's page in {kept} is damaged. Getting it from GitHub again." if kept.exists() else
             "Getting SIA's page from GitHub. Next time it is here already.")
        for left in FOLDER.glob(".new-*"):
            shutil.rmtree(left, ignore_errors=True)
        new = Path(tempfile.mkdtemp(prefix=".new-", dir=FOLDER))
        try:
            _download(new)
            if not _whole(new):
                raise Refused(f"What came from {URL} is not the page this SIA was made for (commit {COMMIT[:12]}), so it was "
                              "deleted and not started: run this again, on another network if it stays so.")
            shutil.rmtree(kept, ignore_errors=True)
            new.rename(kept)
        finally:
            shutil.rmtree(new, ignore_errors=True)
    return kept / "files"


def _download(new: Path) -> None:
    """Bring COMMIT into new: its files, and its own text as git keeps it, which names them. _whole judges the result."""
    git, files = f"--git-dir={new / 'git'}", new / "files"
    files.mkdir()
    theirs = {**_env(), "GIT_TERMINAL_PROMPT": "0", "LC_ALL": "C"}  # GitHub is reached as the person's own git reaches it
    alone = {"PATH": theirs.get("PATH", os.defpath), "HOME": str(new), "GIT_CONFIG_NOSYSTEM": "1"}  # their settings change no file

    def run_git(failed: str, env: dict, *argv: str, clicked: str = "") -> bytes:
        try:
            p = subprocess.Popen(["git", *argv], env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                 start_new_session=True)
        except FileNotFoundError:
            raise Refused(NO_GIT.format("this computer does not have")) from None
        with p:
            try:
                why = "" if p.wait(DOWNLOAD_SECONDS) == 0 else "git failed"
            except subprocess.TimeoutExpired:
                why = f"not done within {DOWNLOAD_SECONDS} seconds"
            finally:
                if p.poll() is None:
                    os.killpg(p.pid, signal.SIGKILL)  # git's own helpers too, which would go on and hold its output open
            out, said = p.stdout.read(), p.stderr.read().decode(errors="replace").strip()
        if why and "No space left on device" in said:
            raise Refused(NO_ROOM)
        if why:
            why = said.splitlines()[-1] if said and p.returncode > 0 else why
            raise Refused(failed.format(why), clicked.format(why))
        return out
    run_git(NO_GIT.format("does not work on this computer ({})"), alone, "init", "-q", "--bare", "--template=", str(new / "git"))
    connect = "SIA's page could not be downloaded ({}): connect this computer to the internet, "
    run_git(f"{connect}or set HTTPS_PROXY if it needs a proxy, and run this again.",
            theirs, git, "-c", "credential.helper=", "fetch", "-q", "--depth=1", "--no-tags", URL, COMMIT,
            clicked=f"{connect}then click SIA again. If it needs a proxy, type `export HTTPS_PROXY=http://HOST:PORT` in a "
                    "terminal, and there make this app again.")
    unpacked = "SIA's page was downloaded and could not be unpacked ({}): run this again when the computer is less busy."
    run_git(unpacked, alone, git, f"--work-tree={files}", "checkout", "-q", "--force", "--detach", COMMIT)
    (new / "commit").write_bytes(run_git(unpacked, alone, git, "cat-file", "commit", COMMIT))
    shutil.rmtree(new / "git")


def _whole(at: Path) -> bool:
    """Whether at holds COMMIT, byte for byte: the kept text of the commit has that id and names a tree, and the files
    there give that tree. The ids are git's, worked out from the content alone, so the one pinned id covers it all."""
    try:
        commit = (at / "commit").read_bytes()
        return kernels.git_id(b"commit", commit).hex() == COMMIT and commit[5:45].decode() == kernels.tree_id(at / "files").hex()
    except OSError:
        return False


# ---------------------------------------------------------------- the page as a program

def _env() -> dict[str, str]:
    """The person's own environment, for the page and for the download: with the proxy this home's config names, if it
    names one, and with this Python as `python3`, which the page runs SIA with."""
    env = launcher.outside_env() if launcher.network().proxy else dict(os.environ)
    if not doctor.is_python3():
        link = FOLDER / f"python{sys.version_info[0]}.{sys.version_info[1]}" / "python3"
        link.parent.mkdir(exist_ok=True)
        if not (link.is_symlink() and os.readlink(link) == sys.executable):
            link.unlink(missing_ok=True)
            link.symlink_to(sys.executable)
        env["PATH"] = f"{link.parent}{os.pathsep}{env.get('PATH', os.defpath)}"
    return env


def _start(argv: list[str], held, out, key: str = "") -> subprocess.Popen:
    """key: the one that the page is to have (--keep-key). An agent on macOS can read a command line and an environment, and no pipe."""
    p = subprocess.Popen(argv, env=_env(), stdin=subprocess.PIPE if key else subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT,
                         bufsize=0, pass_fds=(held.fileno(),), start_new_session=True)
    held.write(HELD % p.pid)
    held.close()
    if key:
        with contextlib.suppress(BrokenPipeError), p.stdin as pipe:  # one that ended at once says why itself
            pipe.write(f"{key}\n".encode())
    return p


def _serve(argv: list[str], held, browser: bool) -> int:
    """Run the page until it ends, showing what it prints. The lock of held goes over to the page, and lasts exactly as
    long. The page is out of the terminal's reach: Ctrl+Z pauses only this process, and the page goes on."""
    p = _start(argv, held, subprocess.PIPE)
    asked, link = [], None

    def stop(*_) -> None:
        p.kill() if asked else p.terminate()  # the second time for a page that hangs
        asked.append(True)
    before = {s: signal.signal(s, stop) for s in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP) if signal.getsignal(s) != signal.SIG_IGN}
    try:
        while True:
            # A signal that comes just before a wait is noticed only after it, so no wait is long
            if not select.select([p.stdout], [], [], 1)[0]:
                continue
            if not (line := p.stdout.readline().decode(errors="replace")):
                break
            if link is None and (link := LINK.search(line)) and p.poll() is None:  # else a click ended it, and has the lock now
                with open(held.name, "a") as file:
                    file.write(LEADS % link[0])
                _lead(link[0], held.name, browser)
            say(line.rstrip("\n"))
    finally:
        p.terminate()
        p.wait()
        for s, handler in before.items():
            signal.signal(s, handler)
    if asked:
        say("The page is closed. SIA works without it too.")
        return runs.EXIT_OK
    if link:
        say("The page ended by itself. Run this again to open it.")
    return runs.EXIT_FAILED


def _leave(argv: list[str], held, key: str = "") -> str:
    """Start the page and leave it running, once it is up: its link. What it prints, that link too, goes to a file beside the
    lock, new at each start."""
    said = Path(held.name).with_suffix(".log")
    said.unlink(missing_ok=True)
    with _open(said) as out:
        p = _start(argv, held, out, key)
    end = time.monotonic() + START_SECONDS
    try:
        while True:
            ended, text = p.poll() is not None, said.read_text(errors="replace")
            if link := WITH_KEY.search(text[:text.rfind("\n") + 1]):  # a line that is not whole yet may hold half a link
                break
            if ended:
                raise Refused(text.strip() or f"The page ended before it was up (exit code {p.returncode}): run this again.")
            if time.monotonic() > end:
                raise Refused(f"SIA's page was not up within {START_SECONDS} seconds: run this again.")
            time.sleep(0.05)
        _note(held.name).write_text(f"{p.pid} {COMMIT}")
        with open(held.name, "a") as file:
            file.write(LEADS % link[0])
    except BaseException:
        p.terminate()
        with contextlib.suppress(subprocess.TimeoutExpired):
            p.wait(END_SECONDS)
        p.kill()
        raise
    return link[0]


def _note(lock: str) -> Path:
    """Where a start by a click writes its process and its commit. It is not in the locked file: an older `sia open` reads
    that one too, and knows no more words than FOUND."""
    return Path(lock).with_suffix(".clicked")


def _clicked(lock: str, process: str) -> str:
    """The commit of the page that is up as this process when a click started it, else ""."""
    with contextlib.suppress(OSError, ValueError):
        started, commit = _note(lock).read_text().split()
        if started == process:
            return commit
    return ""
