"""Entry point for SIA's own commands (ADR-0015).

When the user runs `sia <word the Kernel does not know> ...`, the Kernel runs this module in the
sandbox and writes JSON to standard input:
{"protocol": 1, "argv": ["<command>", "<argument>", ...], "data": {"versions": [...]}}.
`data` comes from the Kernel's read-only query interface; SIA's commands use only it and cannot
reach the Kernel store. Whatever this module writes to standard output is shown to the user as it
is; its exit code becomes `sia`'s exit code.

To add a command, write a function (args, data) -> exit code, register it in COMMANDS with
@command("name"), and add checks for it under sia/tests/.
"""

import difflib
import json
import sys
from datetime import datetime

COMMANDS = {}


def command(name):
    def register(function):
        COMMANDS[name] = function
        return function
    return register


def _when(text):
    """Convert to the computer's time zone; times without a zone stay as written; date-only values show only the date."""
    try:
        t = datetime.fromisoformat(text)
        if t.tzinfo is not None and len(text) > 10:
            t = t.astimezone()
    except (ValueError, OverflowError, OSError):
        return "time unknown"
    if len(text) <= 10:
        return f"{t.year:04d}-{t.month:02d}-{t.day:02d}"
    return f"{t.year:04d}-{t.month:02d}-{t.day:02d} {t.hour:02d}:{t.minute:02d}"


def _version_number(n):
    """Version numbers are integers only (including strings of digits); anything else is None."""
    if isinstance(n, bool):
        return None
    if isinstance(n, int):
        return n
    if isinstance(n, str) and n.strip().isascii() and n.strip().isdigit():
        try:
            return int(n.strip())
        except ValueError:
            return None
    return None


def _read_data(data):
    """Normalize the version data shared by commands, keeping the count of entries that cannot be listed."""
    if not isinstance(data, dict):
        return {"versions": [], "bad_version_count": None}
    raw_versions = data.get("versions")
    if not isinstance(raw_versions, list):
        return {**data, "versions": [], "bad_version_count": None}

    versions = []
    for raw in raw_versions:
        if not isinstance(raw, dict):
            continue
        installed_at = raw.get("installed_at")
        summary = raw.get("summary")
        versions.append({**raw,
                         "version": _version_number(raw.get("version")),
                         "current": raw.get("current") is True,
                         "installed_at": installed_at if isinstance(installed_at, str) else "",
                         "summary": summary if isinstance(summary, str) else ""})
    return {**data, "versions": versions, "bad_version_count": len(raw_versions) - len(versions)}


def _version_name(v):
    """`version N`; when the number is not an integer, say it cannot be read."""
    n = v["version"]
    return "a version whose number cannot be read" if n is None else f"version {n}"


def _newest_first(versions):
    numbered = [v for v in versions if v["version"] is not None]
    unnumbered = [v for v in versions if v["version"] is None]
    numbered.sort(key=lambda v: v["version"], reverse=True)
    return numbered + unnumbered


def _bad_entries_warning(bad_count):
    if bad_count is None:
        return "The version list is not a list, so SIA cannot list versions."
    if bad_count == 1:
        return "1 version entry has no usable form and cannot be listed."
    if bad_count:
        return f"{bad_count} version entries have no usable form and cannot be listed."
    return ""


def _summary_text(summary):
    return summary if summary.strip() else "no summary"


def _version_line(v, running):
    mark = " (in use)" if v is running else ""
    return (f"{_version_name(v)}{mark}  installed {_when(v['installed_at'])}"
            f"  changed: {_summary_text(v['summary'])}")


@command("versions")
def list_versions(args, data):
    """List versions in plain English, newest first, marking the one in use."""
    versions = data["versions"]
    bad_count = data["bad_version_count"]
    if bad_count is None:
        print(_bad_entries_warning(bad_count))
        return 0
    total = len(versions) + bad_count
    if not total:
        print("SIA has no versions yet.")
        return 0
    flagged = [v for v in versions if v["current"]]
    running = flagged[-1] if flagged else None
    current = f"In use: {_version_name(running)}." if running is not None else "No version is marked as in use."
    plural = "version" if total == 1 else "versions"
    print(f"SIA has {total} {plural}. {current}")
    if bad_count:
        print(_bad_entries_warning(bad_count))
    ordered = _newest_first(versions)
    show_all = "--all" in args
    shown = ordered if show_all else ordered[:10]
    for v in shown:
        print(_version_line(v, running))
    if not show_all and len(ordered) > 10:
        print("\nShowing the 10 newest. `sia versions --all` shows the rest.")
    return 0


@command("lines")
def show_lines(args, data):
    """Shows the Lines of this home, station by station. Read-only."""
    from sia import lines
    if not args:
        print(lines.render_all(data))
        return 0
    text, code = lines.render_one(" ".join(args), data)
    print(text)
    return code


@command("bootstrap-check")
def bootstrap_check(args, data):
    """Check the bootstrap acceptance checklist for conditions that can be checked automatically (met / not met / cannot check). Read-only."""
    from sia import bootstrap_check as check
    return check.cli(args, data)


def _known_command_names(data):
    """SIA's own command names plus the Kernel's, when the Kernel hands them over."""
    names = set(COMMANDS)
    kernel_commands = data.get("kernel_commands") if isinstance(data, dict) else None
    if isinstance(kernel_commands, list):
        names.update(word for word in kernel_commands if isinstance(word, str) and word)
    return sorted(names)


def main(message):
    """Find the command named by the first word of argv and run it; return the exit code."""
    if not isinstance(message, dict):
        message = {}
    argv = message.get("argv")
    argv = [str(a) for a in argv] if isinstance(argv, list) and argv else [""]
    name, args = argv[0], argv[1:]
    run = COMMANDS.get(name)
    if run is None:
        close = difflib.get_close_matches(name, _known_command_names(message.get("data")))
        if close:
            print(f'No command named "{name}".\nDid you mean `sia {close[0]}`?')
        else:
            have = ", ".join(sorted(COMMANDS)) or "none yet"
            print(f'No command named "{name}".\n'
                  f"SIA's own commands: {have}. Kernel commands: see `sia --help`.")
        return 2
    return run(args, _read_data(message.get("data")))


if __name__ == "__main__":
    try:
        message = json.load(sys.stdin)
    except ValueError:
        print("The Kernel's data could not be read.")
        sys.exit(2)
    sys.exit(main(message))
