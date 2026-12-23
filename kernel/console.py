"""`sia open` (protected Kernel): show a SIA home in the browser.

The page is SIA console, a program from a repository of its own that runs as the person, outside every sandbox. So what
runs is written here and nowhere else (ADR-0044): one commit of one repository, checked byte for byte at every start, in
one folder that no agent can write. No setting, home, Order, Line or part of SIA's own can name another; only the person
can, with --console, for that one time.

One page serves a home at a time. It holds a lock for as long as it lives and leaves its address in the locked file, so
a second `sia open` finds it there. A page is never looked for by its port: an agent may listen on one and pose as it.
"""

from __future__ import annotations

import argparse
import fcntl
import hashlib
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import webbrowser
from pathlib import Path

from kernel import config, doctor, filelock, kernels, launcher, runs, start

URL = "https://github.com/William2333ZZ/sia-console.git"
COMMIT = "02541c31e33b9ccd94665a04e7396a6e9d39d96c"  # docs/operator-guide.md, Releases, says when to move it
FOLDER = launcher.HOME / ".sia-open"  # the page as downloaded, and for each home the lock of its page
OLDEST_NODE = 22
DOWNLOAD_SECONDS = 60
ADDRESS = re.compile(r"http://127\.0\.0\.1:\d+/")
UP = re.compile(rf"({ADDRESS.pattern}) (\d+)")  # what the locked file of a home says: its page's address and process
PORT_TAKEN = re.compile(r"Not started: (Port \d+) is already in use")


class Refused(Exception):
    """No page, and why, in one sentence with what to do."""


def options(p: argparse.ArgumentParser) -> None:
    p.add_argument("--port", help="the port of the page's address (without it 8790, or a free one when that is in use)")
    p.add_argument("--no-browser", action="store_true", help="leave the browser closed; the address is printed either way")
    p.add_argument("--console", metavar="FOLDER", help="run the copy of SIA console in this folder of yours, unchecked, "
                                                      "instead of the one SIA downloads")


def run(home: Path, port: str | None = None, own: str | None = None, browser: bool = True) -> int:
    """Show home until Ctrl-C. When its page is up already, only say where, and open the browser on that one."""
    try:
        if not start.is_home(home):
            raise Refused(f"There is no SIA home at {home}: name yours with --home, or make one with "
                          f"`{doctor.sia(None, 'start')}` for your project or `{doctor.sia(None, 'demo')}` for a sample.")
        config.Config(home / "kernel").read_machine()
        FOLDER.mkdir(mode=0o700, exist_ok=True)
        (FOLDER / "homes").mkdir(exist_ok=True)
        with open(FOLDER / "homes" / hashlib.sha256(os.fsencode(home)).hexdigest()[:16], "a+") as held:
            if up := _already_up(held):
                address, process = up
                say(f"The page of this home is open already: {address}",
                    f"Ctrl+C in the terminal where it runs stops it, and so does: kill {process}")
                if browser:
                    webbrowser.open(address)
                return runs.EXIT_OK
            held.truncate(0)
            argv = [_node(), str((_own(own) if own else _downloaded()) / "server" / "main.js"),
                    "--home", str(home), "--sia", str(kernels.entry())]
            if Path(os.path.realpath(tempfile.gettempdir())) in home.parents:
                # The demo's home, or another that will be thrown away: the page's data goes with it.
                argv += ["--state", str(home.with_name(f"{home.name}-page"))]
            return _serve(argv, port, held, browser)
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
        say(f"The page cannot be shown: {e}.")
        return runs.EXIT_FAILED


def no_node() -> str:
    """Why this computer cannot show the page, with the fix; "" when it can."""
    try:
        _node()
    except Refused as e:
        return str(e)
    return ""


def _already_up(held) -> tuple[str, str] | None:
    """The address and the process of this home's page when one is up; None once the lock is ours. While another `sia
    open` is still starting the page, it waits for one or the other."""
    while True:
        try:
            fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return None
        except BlockingIOError:
            held.seek(0)
            if m := UP.fullmatch(held.read()):
                return m[1], m[2]
            time.sleep(0.1)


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
    with filelock.hold(FOLDER / "download.lock"):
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
    git, files, last = f"--git-dir={new / 'git'}", new / "files", new / "git" / "last-words"
    files.mkdir()
    last.parent.mkdir()
    theirs = {**_env(), "GIT_TERMINAL_PROMPT": "0"}  # GitHub is reached as the person's own git reaches it
    alone = {"PATH": theirs.get("PATH", os.defpath), "HOME": str(new), "GIT_CONFIG_NOSYSTEM": "1"}  # their settings change no file

    def run_git(env: dict, *argv: str) -> subprocess.CompletedProcess:
        with open(last, "wb") as err:  # a file: git's own helper would hold a pipe open after the time limit
            return subprocess.run(["git", *argv], env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=err,
                                  timeout=DOWNLOAD_SECONDS)
    run_git(alone, "init", "-q", "--bare", "--template=", str(new / "git"))
    try:
        done = run_git(theirs, git, "-c", "credential.helper=", "fetch", "-q", "--depth=1", "--no-tags", URL, COMMIT)
        why = "" if done.returncode == 0 else (last.read_text(errors="replace").strip() or "git failed").splitlines()[-1]
    except subprocess.TimeoutExpired:
        why = f"no answer within {DOWNLOAD_SECONDS} seconds"
    if why:
        raise Refused(f"SIA's page could not be downloaded ({why}): connect this computer to the internet, or set HTTPS_PROXY if it "
                      "needs a proxy, and run this again.")
    run_git(alone, git, f"--work-tree={files}", "checkout", "-q", "--force", "--detach", COMMIT)
    (new / "commit").write_bytes(run_git(alone, git, "cat-file", "commit", COMMIT).stdout)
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


def _serve(argv: list[str], port: str | None, held, browser: bool) -> int:
    """Run the page until it ends, showing what it prints. held, the locked file, is the page's too: the lock lasts as
    long as the page, whatever becomes of this process."""
    p = subprocess.Popen([*argv, *(["--port", port] if port is not None else [])], env=_env(), stdin=subprocess.DEVNULL,
                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors="replace", pass_fds=(held.fileno(),))
    asked, address, taken = [], None, None

    def stop(*_) -> None:
        asked.append(True)
        p.terminate()
    before = {s: signal.signal(s, stop) for s in (signal.SIGINT, signal.SIGTERM)}
    try:
        for line in p.stdout:
            if port is None and (taken := PORT_TAKEN.match(line)):
                break
            say(line.rstrip("\n"))
            if address is None and (address := ADDRESS.search(line)):
                held.write(f"{address[0]} {p.pid}")
                held.flush()
                if browser:
                    webbrowser.open(address[0])
    finally:
        p.terminate()
        p.wait()
        for s, handler in before.items():
            signal.signal(s, handler)
    if taken and not asked:
        say(f"{taken[1]} is in use, so this page gets another.")
        return _serve(argv, "0", held, browser)
    if asked:
        say("The page is closed. SIA goes on without it.")
        return runs.EXIT_OK
    if address:
        say("The page ended by itself. Run this again to open it.")
    return runs.EXIT_FAILED


def say(*lines: str) -> None:
    print("\n".join(lines), flush=True)
