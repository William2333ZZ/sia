"""`sia open` (protected Kernel): show a SIA home in the browser.

The page is SIA console, a program from a repository of its own that runs as the person, outside every sandbox. So what
runs is written here and nowhere else (ADR-0044): one commit of one repository, checked byte for byte at every start, in
one folder that no agent can write. No setting, home, Order, Line or part of SIA's own can name another; only the person
can, with --console, for that one time.

The page answers only who has its link: a key that each start makes anew, on an address that each start makes anew. The
link goes to the terminal, to the browser and to one file that no agent can read, never to a command line: on macOS an
agent can read those of every program.

One page serves a home at a time. It holds a lock for as long as it lives and its link is in the locked file, so a second
`sia open` finds it there. A page is never looked for by its port: an agent may listen on one and pose as it.
"""

from __future__ import annotations

import argparse
import contextlib
import errno
import fcntl
import hashlib
import http.client
import os
import re
import select
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from urllib.parse import urlsplit

from kernel import config, doctor, kernels, launcher, runs, start

URL = "https://github.com/William2333ZZ/sia-console.git"
COMMIT = "ccb33ecf116600826123a52f2ea9dda2cccd8ec3"  # docs/operator-guide.md, Releases, says when to move it
FOLDER = launcher.HOME / ".sia-open"  # the page as downloaded, and for each home the lock of its page
OLDEST_NODE = 22
DOWNLOAD_SECONDS = 60
LINK = re.compile(r"http://127\.0\.0\.1:\d+/[\w#=-]*")
# What a locked file says, each word added to the last: the process to stop, and the link once the page is up. It is a web
# page that leads there, for a browser that is started by a command line.
HELD, LEADS = "<!-- %d -->", '<script>location.replace("%s")</script>'
FOUND = re.compile(rf'(?:<!-- \d+ -->)*<!-- (\d+) -->(?:<script>location\.replace\("({LINK.pattern})"\)</script>)?')


NO_ROOM = f"There is no room left on this disk for SIA's page, which goes to {FOLDER}: free some, then run this again."
NO_GIT = f"SIA gets its page with git, which {{}}: {doctor.INSTALL_GIT} Then run this again."


class Refused(Exception):
    """No page, and why, in one sentence with what to do."""


def options(p: argparse.ArgumentParser) -> None:
    p.add_argument("folder", nargs="?", metavar="HOME", help=f"the SIA home (without it SIA_HOME, else {start.SUGGESTED})")
    p.add_argument("--home", default=argparse.SUPPRESS, help=argparse.SUPPRESS)
    p.add_argument("--port", default="0", help="give the page this port at each start. Without it each start has an address of "
                                               "its own, which is safer: no page that an agent left on it can be in your browser")
    p.add_argument("--no-browser", action="store_true", help="leave the browser closed; the link is printed either way")
    p.add_argument("--console", metavar="FOLDER", help="run the copy of SIA console in this folder of yours, unchecked, "
                                                      "instead of the one SIA downloads")


def home_of(argv: list[str]) -> str:
    """The home that `sia open <argv>` means: here it may be named after the command."""
    p = argparse.ArgumentParser(prog="sia open")
    options(p)
    named = p.parse_args(argv)
    return named.folder or getattr(named, "home", None) or os.environ.get("SIA_HOME") or os.path.expanduser(start.SUGGESTED)


def run(home: Path, port: str = "0", own: str | None = None, browser: bool = True) -> int:
    """Show home until Ctrl-C. When its page is up already, only say where, and open the browser on that one."""
    for s in (signal.SIGTERM, signal.SIGHUP):  # a kill, and the terminal's window closed; nohup has the second one ignored
        if signal.getsignal(s) == signal.SIG_DFL:
            signal.signal(s, signal.default_int_handler)
    try:
        if not start.is_home(home):
            raise Refused(f"There is no SIA home at {home}: name yours with --home, or make one with "
                          f"`{doctor.sia(None, 'start')}` for your project or `{doctor.sia(None, 'demo')}` for a sample.")
        config.Config(home / "kernel").read_machine()
        FOLDER.mkdir(mode=0o700, exist_ok=True)
        (FOLDER / "homes").mkdir(exist_ok=True)
        with _open(FOLDER / "homes" / f"{hashlib.sha256(os.fsencode(home)).hexdigest()[:16]}.html") as held:
            if up := _already_up(held):
                process, link = up
                if not _answers(link):
                    raise Refused(f"The page of this home is open already and does not answer: stop it with `kill -9 {process}`, "
                                  "then run this again.")
                say(f"The page of this home is open already: {link}",
                    f"Ctrl+C in the terminal where it runs stops it, and so does: kill {process}")
                if browser:
                    _show(link, held.name)
                return runs.EXIT_OK
            argv = [_node(), str((_own(own) if own else _downloaded()) / "server" / "main.js"),
                    "--home", str(home), "--sia", str(kernels.entry()), "--port", port]
            if Path(os.path.realpath(tempfile.gettempdir())) in home.parents:
                # The demo's home, or another that will be thrown away: the page's data goes with it.
                argv += ["--state", str(home.with_name(f"{home.name}-page"))]
            return _serve(argv, held, browser)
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


def no_node() -> str:
    """Why this computer cannot show the page, with the fix; "" when it can."""
    try:
        _node()
    except Refused as e:
        return str(e)
    return ""


def _open(path: Path):
    return open(path, "a+", opener=lambda name, flags: os.open(name, flags, 0o600))


def _already_up(held) -> tuple[str, str] | None:
    """The process and the link of the page that has the lock of this file; None once the lock is ours. While another `sia
    open` has it and no page is up, it waits, and says for whom."""
    say_so = time.monotonic() + 1
    while True:
        try:
            fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
            held.truncate(0)
            held.write(HELD % os.getpid())
            held.flush()
            return None
        except BlockingIOError:
            held.seek(0)
            other = FOUND.fullmatch(held.read())
            if other and other[2]:
                return other[1], other[2]
            if other and time.monotonic() > say_so:
                say(f"Another `sia open` is starting a page, so this one waits. If Ctrl+Z paused that one, type fg in its terminal, or "
                    f"stop it: kill {other[1]}; kill -CONT {other[1]}")
                say_so = float("inf")
            time.sleep(0.1)


def _answers(link: str) -> bool:
    page = http.client.HTTPConnection(urlsplit(link).netloc, timeout=5)
    try:
        page.request("GET", "/")
        return page.getresponse().status == 200
    except (OSError, http.client.HTTPException):
        return False
    finally:
        page.close()


def _show(link: str, file: str) -> None:
    """Open the browser on link, which file leads to, and do not wait: some browsers stay until they are closed. On macOS
    an agent can read every command line, so the link is in none. Elsewhere it is in the browser's: not every browser there
    can read a file in a hidden folder."""
    argv, words = [sys.executable, "-I", "-c", "import sys, webbrowser; webbrowser.open(sys.stdin.read())"], link
    if launcher.SYSTEM == "darwin" and os.environ.get("BROWSER"):
        words = Path(file).as_uri()
    elif launcher.SYSTEM == "darwin":
        argv, words = ["osascript"], f'open location "{link}"'
    with contextlib.suppress(OSError):  # without a browser there is still the link in the terminal
        p = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, text=True,
                             start_new_session=True)  # Ctrl-C here is not for the browser
        p.stdin.write(words)
        p.stdin.close()


def _node() -> str:
    fix = f"install Node.js {OLDEST_NODE} or newer from https://nodejs.org, then run this again."
    if not (node := shutil.which("node")):
        raise Refused(f"The page runs on Node.js, which this computer does not have: {fix}")
    try:
        said = subprocess.run([node, "--version"], capture_output=True, text=True, stdin=subprocess.DEVNULL).stdout.strip()
    except OSError:  # a file by that name that is no program
        said = ""
    if not (m := re.match(r"v(\d+)\.", said)) or int(m[1]) < OLDEST_NODE:
        raise Refused(f"The Node.js at {node} is not new enough for the page ({said or 'it names no version'}): {fix}")
    return node


def _own(folder: str) -> Path:
    path = Path(os.path.realpath(os.path.expanduser(folder)))
    if not (path / "server" / "main.js").is_file():
        raise Refused(f"{path} is not a copy of SIA console, it has no server/main.js: name the folder you cloned {URL} into.")
    return path


# ---------------------------------------------------------------- the page as downloaded

def _downloaded() -> Path:
    """The files of COMMIT: what an earlier run kept, when that is whole, else new from GitHub."""
    kept = FOLDER / COMMIT
    with _open(FOLDER / "download.lock") as held:
        _already_up(held)
        if _whole(kept):
            return kept / "files"
        say(f"The copy of SIA's page in {kept} is damaged. Getting it from GitHub again." if kept.exists() else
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

    def run_git(failed: str, env: dict, *argv: str) -> bytes:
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
            raise Refused(failed.format(said.splitlines()[-1] if said and p.returncode > 0 else why))
        return out
    run_git(NO_GIT.format("does not work on this computer ({})"), alone, "init", "-q", "--bare", "--template=", str(new / "git"))
    run_git("SIA's page could not be downloaded ({}): connect this computer to the internet, or set HTTPS_PROXY if it needs a proxy, "
            "and run this again.", theirs, git, "-c", "credential.helper=", "fetch", "-q", "--depth=1", "--no-tags", URL, COMMIT)
    unpacked = "SIA's page was downloaded and could not be unpacked ({}): run this again when the computer is less busy."
    run_git(unpacked, alone, git, f"--work-tree={files}", "checkout", "-q", "--force", "--detach", COMMIT)
    (new / "commit").write_bytes(run_git(unpacked, alone, git, "cat-file", "commit", COMMIT))
    shutil.rmtree(new / "git")


def _whole(at: Path) -> bool:
    """Whether at holds COMMIT, byte for byte: the kept text of the commit has that id and names a tree, and the files
    there give that tree. The ids are git's, worked out from the content alone, so the one pinned id covers it all."""
    try:
        commit = (at / "commit").read_bytes()
        return _id(b"commit", commit).hex() == COMMIT and commit[5:45].decode() == _tree(at / "files").hex()
    except OSError:
        return False


def _tree(folder: Path) -> bytes:
    found = []
    for p in folder.iterdir():
        name, folder_mark = os.fsencode(p.name), b""
        if p.name == ".DS_Store":  # Finder leaves it in a folder somebody opened
            continue
        if p.is_symlink():
            mode, content = b"120000", _id(b"blob", os.fsencode(os.readlink(p)))
        elif p.is_dir():
            mode, content, folder_mark = b"40000", _tree(p), b"/"  # git sorts a folder as if its name ended so
        else:
            mode, content = b"100755" if p.stat().st_mode & 0o100 else b"100644", _id(b"blob", p.read_bytes())
        found.append((name + folder_mark, mode + b" " + name + b"\0" + content))
    return _id(b"tree", b"".join(entry for _, entry in sorted(found)))


def _id(kind: bytes, content: bytes) -> bytes:
    return hashlib.sha1(b"%s %d\0" % (kind, len(content)) + content).digest()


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


def _serve(argv: list[str], held, browser: bool) -> int:
    """Run the page until it ends, showing what it prints. The lock of held goes over to the page, and lasts exactly as
    long. The page is out of the terminal's reach: Ctrl+Z pauses only this process, and the page goes on."""
    p = subprocess.Popen(argv, env=_env(), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, bufsize=0,
                         pass_fds=(held.fileno(),), start_new_session=True)
    held.write(HELD % p.pid)
    held.close()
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
            if link is None and (link := LINK.search(line)):
                with open(held.name, "a") as file:
                    file.write(LEADS % link[0])
                if browser:
                    _show(link[0], held.name)
            say(line.rstrip("\n"))
    finally:
        p.terminate()
        p.wait()
        for s, handler in before.items():
            signal.signal(s, handler)
    if asked:
        say("The page is closed. SIA goes on without it.")
        return runs.EXIT_OK
    if link:
        say("The page ended by itself. Run this again to open it.")
    return runs.EXIT_FAILED


def say(*lines: str) -> None:
    print("\n".join(lines), flush=True)
