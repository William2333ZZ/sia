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
    as Ctrl-C, is typed without Enter. A question nobody answers ends the run after seconds, as a TimeoutError."""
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
    try:
        while True:
            if not select.select([terminal], [], [], max(0, end - time.monotonic()))[0]:
                os.kill(pid, signal.SIGKILL)
                raise TimeoutError(f"it waits, after showing:\n{shown}")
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
    finally:
        os.close(terminal)
        code = os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1])
    return code, shown


if __name__ == "__main__":
    sys.exit(run(sys.argv[2:], json.loads(sys.argv[1]), show=lambda text: print(text, end="", flush=True))[0])
