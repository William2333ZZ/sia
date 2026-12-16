"""The entry of SIA's own commands (the agreement is in
docs/adr/0015-own-commands-run-in-the-sandbox-with-query-data.md).

When the user types `sia <a word the Kernel does not know> ...`, the Kernel runs this module in the sandbox and gives
it JSON on standard input:
{"protocol": 1, "argv": ["<command name>", "<argument>", ...], "data": {"versions": [...]}}.
data is what the Kernel took through the read-only query interface (the ADR lists the fields); SIA's commands can use
only it and cannot reach the Kernel's storage.
What goes to standard output is shown to the user as is; the exit code is `sia`'s exit code.

To add a command: write a function (args, data) -> exit code, register it in COMMANDS, and add its checks in sia/tests/.
"""

import json
import sys

from sia import console


def ping(args, data):
    print("pong")
    return 0


COMMANDS = {"ping": ping, "console": console.console}


def main(message):
    """Find the command by argv's first word, run it, and return the exit code."""
    argv = message.get("argv") or [""]
    name, args = argv[0], argv[1:]
    command = COMMANDS.get(name)
    if command is None:
        have = ", ".join(sorted(COMMANDS)) or "none yet"
        print(f"There is no command \"{name}\".\n"
              f"SIA's own commands: {have}. For the Kernel's own commands see `sia --help`.")
        return 2
    return command(args, message.get("data") or {})


if __name__ == "__main__":
    sys.exit(main(json.load(sys.stdin)))
