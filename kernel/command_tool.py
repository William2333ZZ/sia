"""A tool for commands, for a program that cannot run one in SIA's sandbox by itself (ADR-0053).

Google's Antigravity opens a terminal for every command, and the macOS sandbox closes terminals on purpose
(launcher.NO_TERMINALS). So its own tool for commands is off, and it has this one: a tool server on its standard input and
output (the Model Context Protocol, one JSON message a line) that runs a command without a terminal.

This is no part of the Kernel's process. The adapter writes this text into the instance's home, and the program starts it
there, in the same sandbox: it may do what the instance may, and nothing else. It needs the standard library alone.

    python3 -I command_tool.py [a variable that the commands do not get] ...
"""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import tempfile
import threading
import time

SHELL = "/bin/bash"
USUAL_SECONDS, MOST_SECONDS = 600, 7200  # how long a command may take: when nothing is asked for, and at most
GRACE_SECONDS = 5  # between telling a command to end and ending it
HEAD, TAIL = 3000, 6000  # bytes of a long output that the model is shown. The whole of it stays in a file
MOST_BYTES = 256 * 1024 * 1024  # of one output: a command that prints without end would fill the disk
LOOK_SECONDS = 1  # how often the size of an output is looked at
PROTOCOL = "2025-06-18"  # the version of the protocol, for a program that asks for none

TOOL = {
    "name": "run",
    "description": (
        "Run a command in bash. It answers when the command is done, with what it printed and its exit code. There is no terminal and "
        "nobody types: a program that asks something gets no answer. Each call is a new shell, so a folder you change to or a variable "
        "you set is gone in the next one. Of a long output you get the beginning, the end and the file that holds all of it. A command "
        "that shall go on by itself, such as a server, ends with &."),
    "inputSchema": {
        "type": "object",
        "properties": {
            "command": {"type": "string", "description": "The command, as you would type it."},
            "description": {"type": "string", "description": "What it is for, in a few plain words. A person reads this."},
            "folder": {"type": "string", "description": "The folder to run it in. Without it: the one you work in."},
            "timeout_seconds": {"type": "integer", "description": f"When to stop it. Without it: {USUAL_SECONDS}. At most {MOST_SECONDS}."},
        },
        "required": ["command", "description"],
    },
}


class CannotRun(Exception):
    """The command was not started. Its text tells the model why."""


def end(process: subprocess.Popen) -> None:
    """End a command with all that it started and that stayed in its group."""
    for signal_, seconds in ((signal.SIGTERM, GRACE_SECONDS), (signal.SIGKILL, None)):
        try:
            os.killpg(process.pid, signal_)
        except (ProcessLookupError, PermissionError):  # nothing of it is left
            pass
        try:
            process.wait(seconds)
        except subprocess.TimeoutExpired:
            pass


def wait(process: subprocess.Popen, out, seconds: float) -> str:
    """Wait for a command that prints into the file out, for so many seconds at most. Why it has to be stopped, "" when it is over."""
    until = time.monotonic() + seconds
    while True:
        try:
            process.wait(min(LOOK_SECONDS, max(0, until - time.monotonic())))
            return ""
        except subprocess.TimeoutExpired:
            pass
        if time.monotonic() >= until:
            return f"it was not done in {seconds:g} seconds. timeout_seconds gives it up to {MOST_SECONDS}"
        if os.fstat(out.fileno()).st_size > MOST_BYTES:
            return f"it printed more than {MOST_BYTES >> 20} MB"


def shown(out) -> str:
    """What a command printed into the file out, or of a long output its beginning and its end, in whole lines where it has lines."""
    size = out.seek(0, os.SEEK_END)
    out.seek(0)
    if size <= HEAD + TAIL:
        return out.read(size).decode("utf-8", "replace")
    head = out.read(HEAD)
    out.seek(size - TAIL)
    tail = out.read(TAIL)
    head = head[:head.rfind(b"\n") + 1] or head
    tail = tail[tail.find(b"\n") + 1:] or tail
    return (head.decode("utf-8", "replace").rstrip("\n") + f"\n\n[{size - len(head) - len(tail)} bytes are left out here. All of it is in {out.name}]\n\n"
            + tail.decode("utf-8", "replace"))


class Server:
    def __init__(self, out, left_out: tuple[str, ...] = ()) -> None:
        self.out, self.writing = out, threading.Lock()
        self.env = {name: value for name, value in os.environ.items() if name not in left_out}
        self.commands: dict[str | int | float, subprocess.Popen | None] = {}  # by the number of the request; None until it runs
        self.called_off: set[str | int | float] = set()  # the numbers of those that the program no longer wants

    def serve(self, lines) -> None:
        try:
            for line in lines:
                self.take(line)
        finally:  # the program is done, or it ends this server
            for process in list(self.commands.values()):
                if process:
                    end(process)

    def say(self, number, **said) -> None:
        with self.writing:
            self.out.write(json.dumps({"jsonrpc": "2.0", "id": number, **said}) + "\n")
            self.out.flush()

    def take(self, line: str) -> None:
        try:
            asked = json.loads(line)
        except (ValueError, RecursionError):
            return
        if not isinstance(asked, dict):
            return
        what, number = asked.get("method"), asked.get("id")
        given = asked["params"] if isinstance(asked.get("params"), dict) else {}
        if what == "notifications/cancelled":
            if isinstance(one := given.get("requestId"), (str, int, float)) and one in self.commands:
                self.called_off.add(one)  # first, for a command that is only about to run: it looks here once it does
                if process := self.commands.get(one):
                    threading.Thread(target=end, args=(process,), daemon=True).start()
        elif not isinstance(number, (str, int, float)) or what is None:  # another notice, or an answer: this server asks nothing
            return
        elif what == "initialize":
            self.say(number, result={"protocolVersion": str(given.get("protocolVersion") or PROTOCOL), "capabilities": {"tools": {}},
                                     "serverInfo": {"name": "sia", "version": "1"}})
        elif what == "ping":
            self.say(number, result={})
        elif what == "tools/list":
            self.say(number, result={"tools": [TOOL]})
        elif what == "tools/call" and given.get("name") == TOOL["name"]:
            self.commands[number] = None
            threading.Thread(target=self.call, args=(number, given.get("arguments")), daemon=True).start()
        else:
            self.say(number, error={"code": -32601, "message": f"There is no {given.get('name') if what == 'tools/call' else what} here."})

    def call(self, number, given) -> None:
        try:
            text, failed = self.run(number, given if isinstance(given, dict) else {}), False
        except (CannotRun, OSError, ValueError) as e:  # ValueError: a NUL in the command or in the folder's name
            text, failed = f"The command was not run. {e}", True
        finally:
            self.commands.pop(number, None)
            self.called_off.discard(number)
        self.say(number, result={"content": [{"type": "text", "text": text}], "isError": failed})

    def run(self, number, given: dict) -> str:
        command, folder, seconds = given.get("command"), given.get("folder") or ".", given.get("timeout_seconds")
        if not isinstance(command, str) or not command.strip():
            raise CannotRun("command must be the command to run, as text.")
        if not isinstance(folder, str) or not os.path.isdir(os.path.expanduser(folder)):
            raise CannotRun(f"There is no folder {folder}.")
        if isinstance(seconds, bool) or not isinstance(seconds, (int, float)):
            seconds = USUAL_SECONDS
        seconds = min(max(1, seconds), MOST_SECONDS)
        # Into a file and not through a pipe: what the command leaves running holds nothing up. Appended to, so that the place where
        # it writes on is its own. Open until it is read, because the command itself may clear the folder with the file away.
        os.makedirs(tempfile.gettempdir(), exist_ok=True)  # and an earlier one may have done so
        with tempfile.NamedTemporaryFile("a+b", prefix="output-", suffix=".txt", delete=False) as out:
            began = time.monotonic()
            process = subprocess.Popen([SHELL, "-c", command], cwd=os.path.expanduser(folder), env=self.env, stdin=subprocess.DEVNULL,
                                       stdout=out, stderr=subprocess.STDOUT, start_new_session=True)
            self.commands[number] = process
            if number in self.called_off:
                end(process)
            if why := wait(process, out, seconds):
                end(process)
                out.truncate(min(MOST_BYTES, os.fstat(out.fileno()).st_size))
                how = f"stopped, because {why}"
            else:
                how = f"exit code {process.returncode}" if process.returncode >= 0 else f"ended by signal {-process.returncode}"
            printed = shown(out).rstrip("\n")
        return (printed + "\n\n" if printed else "[it printed nothing]\n") + f"[{how}, {time.monotonic() - began:.1f} s]"


def main() -> None:
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))  # so that serve ends what still runs
    Server(sys.stdout, tuple(sys.argv[1:])).serve(sys.stdin)


if __name__ == "__main__":
    main()
