"""Hand a subcommand the Kernel does not know to SIA's own commands in the current version (protected Kernel,
ADR-0015; Order #32).

When the word in `sia <word> ...` is not one of the Kernel's own commands, the Kernel:
1. copies the current version's sia/ into a one-off workspace (<SIA home>/commands/<number>/, deleted after use);
2. gets data through the read-only query interface (kernel/query.py) and writes it with the command-line arguments as
JSON to standard input;
3. runs the fixed entry sia/commands.py as the Workflow's sandbox identity (launcher.ORCHESTRATOR: it can read this
   workspace and write only its own state directory);
4. gives its standard output to the user as is, and its exit code as `sia`'s exit code.

The Kernel's own commands are matched first; SIA's commands cannot override them. When a SIA command fails, times out
or prints too much, the Kernel stops it, says why in a
plain sentence and records an event. It is a separate process, so it does not affect the Kernel's own commands.
"""

from __future__ import annotations

import dataclasses
import json
import os
import resource
import secrets
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

from kernel import config, launcher, limits, ownership, query, versions
from kernel.records import Record
from kernel.runs import EXIT_FAILED

PROTOCOL = 1
ENTRY = "sia/commands.py"
BOOT = ("import runpy, sys; sys.path.insert(0, sys.argv[1]); "
        "runpy.run_module('sia.commands', run_name='__main__')")
# At most this many bytes each of standard output and standard error; beyond that it is stopped (which also keeps the
# disk of the SIA home from filling up).
OUTPUT_LIMIT_BYTES = 1024 * 1024
# Working with the user's files (ADR-0015 addendum): the Kernel reads the files named on the command line and puts
# their content in data.files;
# the Kernel moves the files the command writes into data.output_dir to the user's current directory (it never
# overwrites one that exists).
INPUT_FILE_LIMIT_BYTES = 1024 * 1024
INPUT_TOTAL_LIMIT_BYTES = 4 * 1024 * 1024
OUTPUT_FILE_LIMIT_BYTES = 1024 * 1024
OUTPUT_FILES_LIMIT = 20
POLL_SECONDS = 0.05


def handoff(argv: list[str], kernel_commands) -> int | None:
    """If the command line's first word is not one of the Kernel's own commands, hand it to SIA to run and return the
    exit code. Otherwise return None,
    and the Kernel parses it as usual (including --help and every usage error).

    Before the command name only --home is read (as in kernel/cli.py); everything after the command name goes to SIA
    as is, and the Kernel does not parse it."""
    home, i = os.environ.get("SIA_HOME"), 0
    while i < len(argv) and argv[i].startswith("-"):
        if argv[i] == "--home" and i + 1 < len(argv):
            home, i = argv[i + 1], i + 2
        elif argv[i].startswith("--home="):
            home, i = argv[i][len("--home="):], i + 1
        else:
            return None  # other options (--help and so on) belong to the Kernel
    if not home or i >= len(argv) or argv[i] in kernel_commands:
        return None
    code, output = run(Path(home), argv[i:])
    sys.stdout.write(output)
    sys.stdout.flush()
    return code


def _lines(home: Path) -> list[dict] | None:
    """The Lines for the data; None when a setting or a file of one cannot be read. That stops no command."""
    try:
        return [dataclasses.asdict(v) for v in query.lines(home)]
    except (OSError, ValueError):
        return None


def run(home: Path, argv: list[str]) -> tuple[int, str]:
    """Run SIA's own command argv in the sandbox. Return (exit code, the output for the user)."""
    home = Path(os.path.realpath(home))
    name = argv[0]
    store = versions.VersionStore(home / "kernel")
    number = store.current()
    if number is None:
        return EXIT_FAILED, (f"There is no command \"{name}\". SIA has no current version yet (the Kernel stores the seed version"
                             " at the first `sia run`), so there are only the Kernel's own commands. See `sia --help`.\n")
    record = Record(home / "kernel")
    if not (store.tree(number) / ENTRY).is_file():
        record.event("own_command", None, command=name, version=number, outcome="no_entry")
        return EXIT_FAILED, (f"There is no command \"{name}\": the running version {number} has no command entry {ENTRY}, "
                             "so SIA has no commands of its own now. For the Kernel's own commands see `sia --help`.\n")

    cwd = Path(os.getcwd())
    message = {"protocol": PROTOCOL, "argv": list(argv),
               "data": {"versions": [dataclasses.asdict(v) for v in query.versions(home)],
                        "lines": _lines(home),
                        "cwd": str(cwd), "files": named_files(argv[1:], cwd, home)}}
    site = home / "commands" / f"{os.getpid()}-{secrets.token_hex(4)}"
    written: list[str] = []
    try:
        code_root = site / "code"
        shutil.copytree(store.tree(number) / "sia", code_root / "sia",
                        ignore=shutil.ignore_patterns(*ownership.NOISE))
        config.Config(home / "kernel").read_machine()  # the sandbox's way out, as for every instance
        inst = launcher.Instance(launcher.ORCHESTRATOR, code_root, site / "state",
                                 keychain=config.reads_keychain(home / "kernel"))
        launcher.prepare_state(inst, (home / "kernel",))
        out_dir = inst.state_dir / "out"
        out_dir.mkdir()
        message["data"]["output_dir"] = str(out_dir)
        kind, code, out, err = _run_sandboxed(inst, site, json.dumps(message),
                                              limits.command_timeout_seconds(home / "kernel" / "config.json"))
        if kind == "finished" and code == 0:
            written = deliver(out_dir, cwd)
    except (OSError, ValueError) as e:
        record.event("own_command", None, command=name, version=number, outcome="not_started", error=str(e))
        return EXIT_FAILED, (f"SIA's command \"{name}\" could not start ({e}). The Kernel's own commands are not affected.\n")
    finally:
        shutil.rmtree(site, ignore_errors=True)
        try:
            site.parent.rmdir()  # no other command is running, so leave no empty directory
        except OSError:
            pass

    record.event("own_command", None, command=name, version=number, outcome=kind, exit_code=code,
                 stderr=_tail(err.decode("utf-8", "replace"), 1000), files=written)
    text = out.decode("utf-8", "replace")
    if written:  # files the Kernel wrote to the user for the command: say which were written and which were not
        text = text + ("" if not text or text.endswith("\n") else "\n") + "\n".join(written) + "\n"
    if kind == "timeout":
        return EXIT_FAILED, (f"SIA's command \"{name}\" did not finish in time, and the Kernel stopped it. "
                             "The Kernel's own commands are not affected.\n")
    if kind == "too_much_output":
        return EXIT_FAILED, (f"SIA's command \"{name}\" printed too much (over {OUTPUT_LIMIT_BYTES // 1024} KB). "
                             "The Kernel stopped it and did not show the output. The Kernel's own commands are not affected.\n")
    if code != 0 and not text.strip():
        return EXIT_FAILED, (
            f"SIA's command \"{name}\" exited with an error (exit code {code}) and gave no reason. "
            "The error details are in the events of the delivery record (own_command). The Kernel's own commands are not affected.\n")
    return (code if code >= 0 else EXIT_FAILED), text


def named_files(args: list[str], cwd: Path, home: Path) -> dict:
    """The files named on the command line that exist and are plain files: {the word the user wrote: {"path": absolute
    path, "text": content}};
    one that cannot be read gets {"path", "error": plain words}. Only the words the user typed count (with the value
    of --option=path); no directory is scanned.
    Files in the Kernel's storage in the SIA home are not given (the command cannot reach them anyway)."""
    out: dict = {}
    total = 0
    kernel_dir = Path(os.path.realpath(home / "kernel"))
    for word in args:
        for candidate in {word, word.split("=", 1)[1] if word.startswith("-") and "=" in word else word}:
            if not candidate or candidate.startswith("-") or candidate in out:
                continue
            path = Path(os.path.realpath(cwd / os.path.expanduser(candidate)))
            if not path.is_file():
                continue
            entry: dict = {"path": str(path)}
            try:
                size = path.stat().st_size
                if path == kernel_dir or kernel_dir in path.parents:
                    entry["error"] = "This is a file in SIA's Kernel storage; it is not given to SIA's commands"
                elif size > INPUT_FILE_LIMIT_BYTES:
                    entry["error"] = f"The file is too big (over {INPUT_FILE_LIMIT_BYTES // 1024} KB), so it was not read"
                elif total + size > INPUT_TOTAL_LIMIT_BYTES:
                    entry["error"] = f"The named files add up to over {INPUT_TOTAL_LIMIT_BYTES // 1024 // 1024} MB, so this one was not read"
                else:
                    entry["text"] = path.read_text(encoding="utf-8")
                    total += size
            except UnicodeDecodeError:
                entry["error"] = "Not a UTF-8 text file, so it was not read"
            except OSError as e:
                entry["error"] = f"Cannot read it ({e.strerror})"
            out[candidate] = entry
    return out


def deliver(out_dir: Path, cwd: Path) -> list[str]:
    """Move the files the command wrote into out_dir to the user's current directory. Only plain files at the top
    level; when one with the same name exists, it is not overwritten.
    Return one sentence per line for the user."""
    notes: list[str] = []
    entries = sorted(out_dir.iterdir(), key=lambda p: p.name)
    for i, p in enumerate(entries):
        name = p.name
        if i >= OUTPUT_FILES_LIMIT:
            notes.append(f"（内核）Did not write {name}: at most {OUTPUT_FILES_LIMIT} files at a time.")
            continue
        if p.is_symlink() or not p.is_file() or name.startswith("."):
            notes.append(f"（内核）Did not write {name}: only plain files are written (no links, directories or hidden files).")
            continue
        if p.stat().st_size > OUTPUT_FILE_LIMIT_BYTES:
            notes.append(f"（内核）Did not write {name}: over {OUTPUT_FILE_LIMIT_BYTES // 1024} KB.")
            continue
        dest = cwd / name
        try:
            fd = os.open(dest, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
        except FileExistsError:
            notes.append(f"（内核）Did not write {dest}: a file with that name exists, and it was not overwritten.")
            continue
        except OSError as e:
            notes.append(f"（内核）Did not write {dest}: {e.strerror}.")
            continue
        with os.fdopen(fd, "wb") as f:
            f.write(p.read_bytes())
        notes.append(f"（内核）Wrote {dest}")
    return notes


def _limit_file_size() -> None:
    # Runs in the child process before it enters the sandbox: no file it writes (standard output and error included)
    # may exceed the limits.
    resource.setrlimit(resource.RLIMIT_FSIZE, (OUTPUT_LIMIT_BYTES, OUTPUT_LIMIT_BYTES))


def _run_sandboxed(inst: launcher.Instance, site: Path, stdin: str, timeout: float
                   ) -> tuple[str, int, bytes, bytes]:
    """Return (outcome, exit code, standard output, standard error); the outcome is finished / timeout /
    too_much_output."""
    # Input and output both go through files (outside the sandbox write area, so the command cannot change them):
    # however much data, the Kernel never hangs writing a pipe past the timeout.
    in_file, out_file, err_file = site / "stdin.json", site / "stdout", site / "stderr"
    in_file.write_text(stdin)
    with open(in_file, "rb") as inp, open(out_file, "wb") as out, open(err_file, "wb") as err:
        proc = subprocess.Popen(
            launcher.sandboxed_argv(inst, [sys.executable, "-I", "-c", BOOT, str(inst.attempt_dir)]),
            env=launcher.build_env(inst), cwd=str(inst.write_zone), stdin=inp,
            stdout=out, stderr=err, start_new_session=True, preexec_fn=_limit_file_size)
        kind = "finished"
        try:
            deadline = time.monotonic() + timeout
            while proc.poll() is None:
                if _too_big(out_file, err_file):
                    kind = "too_much_output"
                elif time.monotonic() >= deadline:
                    kind = "timeout"
                if kind != "finished":
                    break
                time.sleep(POLL_SECONDS)
        finally:
            # The command ended, and no child process it started may stay; if it did not end (timeout, too much
            # output, the Kernel was interrupted), the children stop with it.
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                pass
            proc.wait()
    if kind == "finished" and _too_big(out_file, err_file):
        kind = "too_much_output"
    return kind, proc.returncode, out_file.read_bytes(), err_file.read_bytes()


def _tail(text: str, limit: int) -> str:
    # On an error the real reason is in the last lines, so keep the end.
    text = " ".join(text.split())
    return text if len(text) <= limit else "…" + text[-limit:]


def _too_big(*files: Path) -> bool:
    return any(f.stat().st_size >= OUTPUT_LIMIT_BYTES for f in files)
