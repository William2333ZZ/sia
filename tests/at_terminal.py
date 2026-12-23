"""A person at a terminal, for a program that asks questions: it types each answer when its question shows.

    python3 tests/at_terminal.py '[["question", "answer"], ...]' <command> ...    what tests/clean_home.py runs
"""

from __future__ import annotations

import json
import os
import pty
import select
import signal
import sys
import time


def run(argv, answers, env=None, cwd=None, seconds: float = 120, show=lambda text: None) -> tuple[int, str]:
    """Run argv in a pseudo-terminal of its own; return its exit code and everything the terminal showed. answers are
    (part of a question, what to type), in the order the questions come; an answer that is a control character, such
    as Ctrl-C, is typed without Enter. A program
    that is not done after seconds is stopped, as a TimeoutError: it may wait for an answer, or never end."""
    pid, terminal = pty.fork()
    if pid == 0:
        try:
            signal.signal(signal.SIGINT, signal.SIG_DFL)  # Ctrl-C works in a terminal, whatever started this
            os.chdir(cwd or ".")
            os.execvpe(argv[0], argv, dict(os.environ if env is None else env))
        finally:
            os._exit(127)
    shown, seen, left, end = "", 0, list(answers), time.monotonic() + seconds
    raw = b""
    status = None
    try:
        while True:
            if time.monotonic() > end or not select.select([terminal], [], [], max(0, end - time.monotonic()))[0]:
                raise TimeoutError(f"not done after {seconds} seconds. It showed:\n{shown}")
            try:
                data = os.read(terminal, 65536)
            except OSError:  # how Linux ends a pseudo-terminal
                data = b""
            if not data:
                break
            raw += data
            text = raw.decode(errors="ignore").replace("\r\n", "\n")
            show(text[len(shown):])
            shown = text
            while left and (at := shown.find(left[0][0], seen)) >= 0:
                seen = at + len(left[0][0])
                answer = left.pop(0)[1]
                os.write(terminal, (answer if answer < " " and answer else answer + "\n").encode())
        while not (status := os.waitpid(pid, os.WNOHANG))[0]:
            if time.monotonic() > end:
                raise TimeoutError(f"it closed its terminal and did not end within {seconds} seconds. It showed:\n{shown}")
            time.sleep(0.01)
        return os.waitstatus_to_exitcode(status[1]), shown
    finally:
        os.close(terminal)
        if not status or not status[0]:
            os.kill(pid, signal.SIGKILL)
            os.waitpid(pid, 0)


if __name__ == "__main__":
    sys.exit(run(sys.argv[2:], json.loads(sys.argv[1]), show=lambda text: print(text, end="", flush=True))[0])
