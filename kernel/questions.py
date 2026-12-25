"""Questions to a person at a terminal (protected Kernel), one at a time: what `sia start` and the commands that store a
login ask with.

"n" at a question stops, and so does a shell without a terminal, where nothing can be asked. An answer that cannot work is
asked again with the reason. A secret is typed unseen, and no text here repeats an answer to one.
"""

from __future__ import annotations

import argparse
import getpass
import os
import shlex
import sys
import warnings

from kernel import runs


class Stopped(Exception):
    """Not at the end yet, and nothing is half done: the exit code, and why, as a person reads it."""

    def __init__(self, code: int, *lines: str) -> None:
        super().__init__(*lines)
        self.code, self.lines = code, lines


def ask(question: str, parse, default: str = "", no: str = "Stopped.", read=input):
    """The person's answer as parse gives it, asked again while parse raises ValueError. "n" ends the questions with no;
    when that is empty, parse gets it. read: unseen, for a secret."""
    while True:
        if not sys.stdin.isatty():
            raise Stopped(runs.EXIT_PAUSED, "The next step asks a question, and here is no terminal to ask in.")
        try:
            answer = read(question).strip() or default
        except EOFError:  # Ctrl-D
            raise KeyboardInterrupt from None
        if no and answer.lower() in ("n", "no"):
            raise Stopped(runs.EXIT_PAUSED, no)
        try:
            return parse(answer)
        except (ValueError, argparse.ArgumentTypeError) as e:
            say(f"  {e}")


def unseen(question: str) -> str:
    """What the person types, without showing it. Stopped where the terminal cannot hide it: Python would then show it."""
    with warnings.catch_warnings():
        warnings.simplefilter("error", getpass.GetPassWarning)
        try:
            return getpass.getpass(question)
        except getpass.GetPassWarning:
            raise Stopped(runs.EXIT_PAUSED, "This terminal cannot hide what you type, so SIA does not ask for a secret in "
                                            "it. Use another terminal.") from None


def agree(question: str, no: str) -> None:
    """Go on only after a yes."""
    ask(question, yes, no=no)


def yes(answer: str) -> bool:
    if answer.lower() not in ("y", "yes", "n", "no"):
        raise ValueError("Answer y or n.")
    return answer.lower() in ("y", "yes")


def positive(text: str) -> int | float:
    try:
        value = float(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"{text!r} is not a number") from None
    if not value > 0 or value != value or value == float("inf"):
        raise argparse.ArgumentTypeError(f"{text} must be more than 0")
    return int(value) if value.is_integer() else value


def path(text: str) -> str:
    """A path as a person types it, or as a terminal writes a file dragged into it: quoted for a shell."""
    try:
        words = shlex.split(text)
    except ValueError:
        words = []
    return os.path.expanduser(words[0] if len(words) == 1 else text)


def say(*lines: str) -> None:
    print("\n".join(lines), flush=True)
