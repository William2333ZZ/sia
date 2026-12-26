"""SIA among the person's apps (protected Kernel): `sia open --app` puts it there, and a click on it opens the page.

The app is a few lines of text that run `sia open --clicked`, as the person and outside every sandbox. So it holds what App
names and nothing else: no link, no key and no password (ADR-0044). kernel/console.py has all that a click does. When that
command opens no page and says why, the app shows its words in a dialog. When it cannot even start, because its Python is
gone for example, the app says so itself.
"""

from __future__ import annotations

import contextlib
import os
import plistlib
import re
import shlex
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import unquote
from xml.parsers.expat import ExpatError

from kernel import console, doctor, kernels, launcher, runs

HOME_KEY = "SIAHome"  # in the app: its home, as a file: address. By this SIA knows an app for its own
PICTURE = Path("docs") / "assets" / "app.png"  # 1024 by 1024
IN_FRONT = {  # shows $said until the person closes it
    "darwin": """osascript -e 'on run {said}' -e 'display dialog said with title "SIA" with icon caution buttons {"OK"} default button 1' """
              """-e 'end run' "$said\"""",
    "linux": """if command -v zenity; then zenity --error --title=SIA --no-markup --text="$said"; """
             """elif command -v kdialog; then kdialog --title SIA --error "$said"; else notify-send -u critical SIA "$said"; fi"""}


@dataclass(frozen=True)
class App:
    """One app of SIA's. Each system has one place for it, so it opens one home."""
    system: str
    at: Path  # the folder SIA.app on macOS, the file sia.desktop on Linux
    home: Path
    runs: tuple[str, ...]  # what starts this SIA with the PATH below
    env: tuple[tuple[str, str], ...]  # PATH, and the proxy
    typed: str  # `sia open` for this home, as the person types it


def put(home: Path) -> int:
    """`sia open --app`: put SIA among the person's apps, for this home."""
    def make() -> int:
        at = _place()
        before = _opens(at)
        console.check(home)
        app = _app(at, home)
        console.prepare(home)
        try:
            for path, content in files(app, (kernels.RUNNING_ROOT / PICTURE).read_bytes()).items():
                _write(path, content)
            os.utime(at)  # macOS looks at an app again, its picture too, when the folder is new
        except OSError as e:
            raise console.Refused(f"SIA cannot write its app ({e.strerror}: {e.filename or at}): make that a place that you can write in, "
                                  "then run this again.") from None
        console.say("SIA is among your apps. Click it, and its page opens.", f"  The app:  {at}", f"  Its home: {home}",
                    *([f"  Before, it opened {before}"] if before not in (None, home) else []),
                    *(f"  {n} has a password, so the app does not have it." for n in launcher.PROXY_NAMES if "@" in os.environ.get(n, "")),
                    "  To take it away, delete the app.")
        return runs.EXIT_OK
    return console.told(make)


def tried(home: Path) -> int:
    """What `sia open --app` runs as the app will be run (_app): a click that stops before it needs the page."""
    return runs.EXIT_SAID if console.told(lambda: console.check(home)) else runs.EXIT_OK


def opens() -> Path | None:
    """The home that a click opens, None without an app. Refused where no app can be."""
    return _opens(_place())


def here() -> bool:
    """Whether the person sits at this computer. Over ssh a click would open the page where they are not."""
    return not os.environ.get("SSH_CONNECTION")


def hint(home: Path) -> str:
    """One line for a person who opens the page in a terminal and could click instead, else ""."""
    with contextlib.suppress(console.Refused):
        if os.isatty(1) and here() and not console.thrown_away(home) and opens() != home:
            return f"To open this page with a click from now on: {doctor.sia(home, 'open', '--app')}"
    return ""


def notify(text: str) -> None:
    """Tell the person something while they wait for what they clicked. Without a program for it they hear nothing."""
    argv = (["osascript", "-e", "on run {said}", "-e", 'display notification said with title "SIA"', "-e", "end run", text]
            if launcher.SYSTEM == "darwin" else ["notify-send", "SIA", text])
    with contextlib.suppress(OSError):
        subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)


# ---------------------------------------------------------------- the app as text (pure)

def files(app: App, picture: bytes) -> dict[Path, bytes]:
    """The files of the app, the one that says whose it is first."""
    if app.system == "darwin":
        return {
            app.at / "Contents" / "Info.plist": plistlib.dumps({
                "CFBundleName": "SIA", "CFBundleIdentifier": "sia.open", "CFBundlePackageType": "APPL", "CFBundleExecutable": "sia",
                "CFBundleIconFile": "sia", "LSUIElement": True,  # no icon in the Dock, which would jump and never answer
                # A script names no processor: without this macOS takes it for an Intel program, and asks for Rosetta
                "LSArchitecturePriority": ["arm64", "x86_64"],
                HOME_KEY: app.home.as_uri()}),
            app.at / "Contents" / "MacOS" / "sia": os.fsencode(f"#!/bin/sh\n{script(app)}\n"),
            app.at / "Contents" / "Resources" / "sia.icns": _part(b"icns", _part(b"ic10", picture))}
    icon = console.FOLDER / "app.png"  # a picture beside the app would stay when the person deletes that
    lines = {"Type": "Application", "Name": "SIA", "Comment": "Open the page of SIA", "Icon": str(icon), "Categories": "Development;",
             "Exec": f"/bin/sh -c {_argument(script(app))}", f"X-{HOME_KEY}": app.home.as_uri()}
    return {app.at: os.fsencode("\n".join(["[Desktop Entry]", *(f"{k}={_value(v)}" for k, v in lines.items()), ""])), icon: picture}


def script(app: App) -> str:
    """What a click runs, for a POSIX shell."""
    gone = (f"SIA did not start. If a second click does not help, SIA or its Python is no longer where it was: make this app again "
            f"with `{app.typed} --app`, or show this to whoever set SIA up here.\n\n")
    return (f"{_takes(app)}; said=$({_clicks(app)} 2>&1); "
            f'case $? in 0) exit;; {runs.EXIT_SAID}) ;; *) said={shlex.quote(gone)}"$said";; esac; {IN_FRONT[app.system]}')


def _takes(app: App) -> str:
    return "export " + " ".join(f"{name}={shlex.quote(value)}" for name, value in app.env)


def _clicks(app: App) -> str:
    return shlex.join([*app.runs, "--home", str(app.home), "open", "--clicked"])


def _part(kind: bytes, content: bytes) -> bytes:
    """One part of an .icns file, which is itself such a part."""
    return kind + (len(content) + 8).to_bytes(4, "big") + content


def _argument(text: str) -> str:
    """One argument of an Exec line (Desktop Entry Specification, "The Exec key")."""
    return '"' + re.sub(r'(["`$\\])', r"\\\1", text).replace("%", "%%") + '"'


def _value(text: str) -> str:
    """A value of a .desktop file (the same, "Possible value types")."""
    return text.replace("\\", "\\\\").replace("\n", "\\n").replace("\t", "\\t").replace("\r", "\\r")


# ---------------------------------------------------------------- this computer

def _place() -> Path:
    """Where this system looks for a person's own apps."""
    if launcher.SYSTEM == "darwin":
        return launcher.HOME / "Applications" / "SIA.app"
    if launcher.SYSTEM == "linux" and (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
        data = os.environ.get("XDG_DATA_HOME", "")
        return Path(data if os.path.isabs(data) else launcher.HOME / ".local" / "share") / "applications" / "sia.desktop"
    raise console.Refused("There are no apps here to put SIA among: that takes macOS, or a Linux with a desktop. "
                          f"`{doctor.sia(None, 'open')}` opens the page from a terminal.")


def _opens(at: Path) -> Path | None:
    """The home that SIA's app at this place opens, or None without one. Refused when what is there is not SIA's."""
    if not os.path.lexists(at):
        return None
    try:
        if at.suffix == ".app":
            home = plistlib.loads((at / "Contents" / "Info.plist").read_bytes())[HOME_KEY]
        else:
            home = re.search(rf"^X-{HOME_KEY}=(.+)$", at.read_text(errors="replace"), re.M)[1]
        return Path(unquote(home.removeprefix("file://"), errors="surrogateescape"))
    except (OSError, ValueError, KeyError, TypeError, AttributeError, ExpatError):
        raise console.Refused(f"{at} is there already, and SIA did not make it: move it away, then run this again.") from None


def _env() -> tuple[tuple[str, str], ...]:
    """What the app takes along from this terminal: a click brings nothing of the person's shell. Of PATH it takes no folder
    that lies in the project where they stand: what an agent changes there later would run at a click."""
    here = Path.cwd()
    path = [d for d in os.environ.get("PATH", os.defpath).split(os.pathsep) if os.path.isabs(d)]
    if not launcher.HOME.is_relative_to(here):
        path = [d for d in path if not any(Path(x).is_relative_to(here) for x in (os.path.normpath(d), os.path.realpath(d)))]
    return ("PATH", os.pathsep.join(path)), *((n, v) for n in launcher.PROXY_NAMES if (v := os.environ.get(n)) and "@" not in v)


def _app(at: Path, home: Path) -> App:
    """The app for this home, tried as a click runs it: which version of a program runs can depend on the folder. A Python is
    named by name alone, and only when `python3`, which bin/sia asks for, will not do: the path of one is gone after an update
    of Homebrew's."""
    env, entry, said = _env(), str(kernels.entry()), []
    named = [] if doctor.needs_no_name(home) else ["--home", str(home)]
    there = "It starts in the folder /, without the programs of the folder where you are now, and there"
    for start in ((entry,), (f"python{sys.version_info[0]}.{sys.version_info[1]}", entry)):
        typed = shlex.join([*(["sia"] if doctor.sia() == "sia" else start), *named, "open"])
        app = App(launcher.SYSTEM, at, home, start, env, typed)
        p = subprocess.run(["/bin/sh", "-c", f"{_takes(app)}; {_clicks(app)} --app"], cwd="/", env={"HOME": str(launcher.HOME)},
                           stdin=subprocess.DEVNULL, capture_output=True, text=True, errors="replace")
        if p.returncode == runs.EXIT_OK:
            return app
        if p.returncode == runs.EXIT_SAID:
            raise console.Refused(f"A click could not open the page. {there} SIA says: {p.stdout.strip()} If a version manager such as "
                                  "asdf or nodenv chooses your Node.js, set the version for every folder instead.")
        said += (p.stderr.strip() or "nothing").splitlines()[:1]
    raise console.Refused(f"A click could not start SIA. {there} python3 says: {said[0]}. Put a Python "
                          f"{'.'.join(map(str, doctor.MINIMUM_PYTHON))} or newer first in PATH as python3, or, if a version manager such as "
                          "asdf or pyenv chooses yours, set the version for every folder. Then run this again.")


def _write(path: Path, content: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    new = path.with_name(f".{path.name}.new")
    new.write_bytes(content)
    new.chmod(0o755 if content.startswith(b"#!") else 0o644)
    new.replace(path)
