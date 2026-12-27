"""The orchestration's entry point. The Kernel runs it in the sandbox.

It reads {"mode", "request", "item", "history", ...} from standard input and writes one line: {"next": ...},
{"kernel": ...} or {"done": ...}. workflow.py decides which. An argument that it does not know, or a Line that cannot
be used, ends it with the reason on standard error and exit code 2.
"""

import json
import sys
from pathlib import Path

from sia import definition, workflow


def _check_args(args: list[str]) -> None:
    """Allows only the code folder the Kernel passes when it starts with -c; any other argument is an error."""
    if args and not args[0].startswith("--"):
        # started with -c, argv[1] is SIA's code folder: skip it only when it is a folder; any other argument is an error
        if not Path(args[0]).is_dir():
            raise definition.DefinitionError(f'"{args[0]}" is no folder. The only argument is the folder of SIA\'s code.')
        args = args[1:]
    if args:
        raise definition.DefinitionError(f'unknown argument "{args[0]}": the Line comes with the input, not from the command line.')


def main(argv: list[str], stdin, stdout, stderr) -> int:
    msg = json.load(stdin)
    try:
        _check_args(argv[1:])
        out = workflow.decide(msg)
    except definition.DefinitionError as e:
        print(str(e), file=stderr)
        return 2
    print(json.dumps(out, ensure_ascii=False), file=stdout)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv, sys.stdin, sys.stdout, sys.stderr))
