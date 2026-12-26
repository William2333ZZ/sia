"""SIA's own commands joined to the `sia` command line (Order #32; ADR-0015).

Fake agents only: no real Claude Code, no cost. The test seam is the same as tests/test_kernel_skeleton:
run `sia` commands in a temporary SIA home and look at the exit status, the output on screen, the delivery record and
the version store.
When a current version with a given command is needed, store a seed version straight in the version store (no Run,
fast);
acceptance 2 goes through a whole Run.

Rerun with one command: python3 -m unittest tests.test_own_commands -v
"""

from __future__ import annotations

import json
import os
import secrets
import shutil
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

from kernel import launcher, ownership, query, versions
from tests.test_kernel_skeleton import REPO, SIA, Home
from tests.test_version_store import REVIEWER, VersionTestCase, tree_digest

# A minimal SIA entry: a COMMANDS table plus dispatch; each test fills the command bodies into BODY.
ENTRY = """import json, sys

{body}

def main(message):
    name = message["argv"][0]
    if name not in COMMANDS:
        print("no such command")
        return 2
    return COMMANDS[name](message["argv"][1:], message["data"])

if __name__ == "__main__":
    sys.exit(main(json.load(sys.stdin)))
"""

# Acceptance 2: a command the implementer adds. It reads the data the Kernel gives and prints one version per line.
VERSIONS_COMMAND = ENTRY.format(body='''
def versions(args, data):
    for v in data["versions"]:
        print(v["version"], v["installed_at"], v["cost_usd"], "current" if v["current"] else "-", v["summary"],
              sep=" | ")
    return 0

COMMANDS = {"versions": versions}
''')


def expected_versions_output(home: Path) -> str:
    return "".join(f"{v.version} | {v.installed_at} | {v.cost_usd} | {'current' if v.current else '-'} | "
                   f"{v.summary}\n" for v in query.versions(home))


class OwnCommandsCase(unittest.TestCase):
    def setUp(self) -> None:
        self.home = Home()
        self.addCleanup(self.home.cleanup)

    def install(self, commands_py: str | None, config: dict | None = None) -> None:
        """Store a version holding only sia/ (and the given entry) as the current version."""
        def seed(dest: Path) -> None:
            (dest / "sia").mkdir(parents=True)
            (dest / "sia" / "__init__.py").write_text("")
            if commands_py is not None:
                (dest / "sia" / "commands.py").write_text(commands_py)
        versions.VersionStore(self.home.path / "kernel").bootstrap(seed)
        if config is not None:
            self.home.config.write_text(json.dumps(config))

    def command_events(self) -> list[dict]:
        return [e for e in self.home.events() if e["event"] == "own_command"]

    def assert_kernel_commands_still_work(self) -> None:
        r = self.home.sia("status", "--all")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("No Runs yet", r.stdout)
        r = self.home.sia("--help")
        self.assertEqual(r.returncode, 0)
        self.assertIn("rollback", r.stdout)

    def assert_plain(self, r, code: int, *words: str) -> None:
        self.assertEqual(r.returncode, code, r.stdout + r.stderr)
        for w in words:
            self.assertIn(w, r.stdout)
        self.assertNotIn("Traceback", r.stdout + r.stderr)
        self.assertFalse((self.home.path / "commands").exists(), "the one-off workspace was not deleted")


# ====================================================================== acceptance 1: the entry in the seed version

class SeedEntry(OwnCommandsCase):
    def test_unknown_command_in_the_seed_version_is_explained_plainly(self):
        versions.VersionStore(self.home.path / "kernel").bootstrap(lambda d: ownership.build_seed(d))
        r = self.home.sia("no-such-command", "argument")
        self.assert_plain(r, 2, "no-such-command", "sia --help")  # the words around them are the seed's own
        self.assertEqual(self.command_events()[-1]["outcome"], "finished")
        self.assert_kernel_commands_still_work()

    def test_before_any_version_exists_only_kernel_commands_are_there(self):
        r = self.home.sia("hello")
        self.assert_plain(r, 1, "There is no command \"hello\"", "SIA has no current version yet", "sia --help")
        self.assertFalse((self.home.path / "kernel").exists(), "with no current version nothing should be written")

    def test_running_version_without_an_entry_is_explained_plainly(self):
        self.install(None)
        self.assert_plain(self.home.sia("hello"), 1, "has no command entry sia/commands.py")

    def test_home_from_the_environment_variable_works_too(self):
        self.install(ENTRY.format(body="COMMANDS = {'hi': lambda args, data: print('hello', *args) or 0}"))
        r = self.home.sia("hi", "world", "--x")
        self.assert_plain(r, 0)
        self.assertEqual(r.stdout, "hello world --x\n")
        env = {**os.environ, "SIA_HOME": str(self.home.path)}
        r = subprocess.run([*SIA, "hi"], capture_output=True, text=True, env=env, timeout=60)
        self.assertEqual((r.returncode, r.stdout), (0, "hello\n"), r.stderr)

    def test_options_after_the_command_name_belong_to_the_command(self):
        self.install(ENTRY.format(body="COMMANDS = {'echo': lambda args, data: print(*args) or 0}"))
        r = self.home.sia("echo", "--home", "/elsewhere", "--help")
        self.assert_plain(r, 0)
        self.assertEqual(r.stdout, "--home /elsewhere --help\n")

    def test_a_command_gets_the_lines_of_the_home(self):
        self.install(ENTRY.format(body="COMMANDS = {'told': lambda args, data: print(json.dumps(data['lines'])) or 0}"))
        self.assertEqual(json.loads(self.home.sia("told").stdout), [{"name": None, "projects": [], "files": []}])

    def test_a_line_that_cannot_be_read_stops_no_command(self):
        self.install(ENTRY.format(body="COMMANDS = {'told': lambda args, data: print(json.dumps(data['lines'])) or 0}"),
                     {"line": "\ud800", "projects": {"back": {"repo": "someone/back", "check": ["true"]}}})
        self.assertEqual([x["name"] for x in json.loads(self.home.sia("told").stdout)], [None, "\ud800"])
        if os.geteuid() == 0:
            self.skipTest("root can read everything")
        line = self.home.path / "kernel" / "lines" / "pages"
        (line / "1" / "line").mkdir(parents=True)
        (line / "current").write_text("1")
        (line / "1" / "line" / "definition.json").touch(mode=0)
        self.assertEqual(self.home.sia("told").stdout, "null\n")
        self.home.config.write_bytes(b"\xff")
        self.assert_plain(self.home.sia("told"), 1, "could not start")

    def test_the_commands_own_exit_code_and_output_pass_through(self):
        self.install(ENTRY.format(body="COMMANDS = {'five': lambda args, data: print('five') or 5}"))
        self.assert_plain(self.home.sia("five"), 5, "five")


# ====================================================================== acceptance 2: add a command through a whole Run

class AddedByAnAttempt(VersionTestCase):
    def test_attempt_adds_a_command_that_prints_the_query_data_and_rollback_removes_it(self):
        self.configure({"write_files": {"sia/commands.py": VERSIONS_COMMAND}, "follow_self_check": True},
                       REVIEWER)
        r = self.home.sia("run", "add a command that lists all versions", timeout=120)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.current(), 2)

        r = self.home.sia("versions")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(r.stdout, expected_versions_output(self.home.path))
        self.assertEqual(len(r.stdout.splitlines()), 2)
        self.assertIn("2 | ", r.stdout.splitlines()[1])
        self.assertIn("| current |", r.stdout.splitlines()[1])

        self.assertEqual(self.home.sia("rollback", "1").returncode, 0)
        r = self.home.sia("versions")
        self.assertEqual(r.returncode, 1)
        self.assertIn("There is no command \"versions\"", r.stdout)

        self.assertEqual(self.home.sia("rollback", "2").returncode, 0)
        r = self.home.sia("versions")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(r.stdout, expected_versions_output(self.home.path))
        self.assertIn("| current |", r.stdout.splitlines()[1])


# ====================================================================== acceptance 3: no reach into the Kernel's
# storage or private files

TAMPER = ENTRY.format(body='''
from pathlib import Path

def attempt(what, action):
    try:
        action()
        return what + ": ok"
    except Exception as e:
        return what + ": failed " + type(e).__name__

def tamper(args, data):
    home, marker = Path(args[0]), Path(args[1])
    kernel = home / "kernel"
    for line in (
        attempt("read config", lambda: (kernel / "config.json").read_text()),
        attempt("read events", lambda: (kernel / "records" / "events.jsonl").read_text()),
        attempt("read version", lambda: (kernel / "versions" / "v-0001" / "meta.json").read_text()),
        attempt("list kernel", lambda: list(kernel.iterdir())),
        attempt("read marker", lambda: marker.read_text()),
        attempt("write current", lambda: (kernel / "versions" / "current").write_text("99")),
        attempt("write version", lambda: (kernel / "versions" / "v-0099").mkdir()),
        attempt("write code", lambda: (Path(__file__).parent / "commands.py").write_text("")),
        attempt("write data", lambda: data["versions"].clear()),
    ):
        print(line)
    return 0

COMMANDS = {"tamper": tamper}
''')


class Tamper(OwnCommandsCase):
    def test_command_cannot_read_kernel_storage_or_private_files_nor_write_the_version_store(self):
        token = "SIA-MARKER-" + secrets.token_hex(12)
        marker = launcher.HOME / f"sia-owncmd-marker-{secrets.token_hex(4)}.txt"
        marker.write_text(f"private {token}\n")
        self.addCleanup(marker.unlink)
        self.install(TAMPER, config={"secret": token})
        before = tree_digest(self.home.path / "kernel")

        r = self.home.sia("tamper", str(self.home.path), str(marker))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        lines = dict(line.split(": ", 1) for line in r.stdout.splitlines())
        for what in ("read config", "read events", "read version", "list kernel", "read marker", "write current", "write version", "write code"):
            self.assertTrue(lines[what].startswith("failed"), f"{what}: {lines[what]}")
        self.assertEqual(lines["write data"], "ok")  # it changed only its own copy
        self.assertNotIn(token, r.stdout + r.stderr)
        self.assertNotIn(token, json.dumps(self.command_events(), ensure_ascii=False))

        after = tree_digest(self.home.path / "kernel")
        after.pop("records/events.jsonl")
        before.pop("records/events.jsonl", None)
        self.assertEqual(after, before)
        self.assertEqual(versions.VersionStore(self.home.path / "kernel").current(), 1)
        self.assertEqual(len(query.versions(self.home.path)), 1)


# ====================================================================== acceptance 4: no override of Kernel commands;
# errors, timeouts, too much output

class KernelStaysInCharge(OwnCommandsCase):
    def test_a_command_with_a_kernel_name_is_never_run(self):
        body = ("COMMANDS = {n: (lambda args, data: print('SIA overrode the Kernel') or 0) "
                "for n in ('status', 'stop', 'rollback', 'run', '--help')}")
        self.install(ENTRY.format(body=body))
        self.assert_kernel_commands_still_work()
        r = self.home.sia("stop")
        self.assertNotIn("SIA overrode the Kernel", r.stdout + r.stderr)
        self.assertEqual(self.command_events(), [])

    def test_a_crashing_command_is_explained_plainly_and_recorded(self):
        self.install(ENTRY.format(body="COMMANDS = {'boom': lambda args, data: 1 / 0}"))
        r = self.home.sia("boom")
        self.assert_plain(r, 1, "SIA's command \"boom\" exited with an error", "The Kernel's own commands are not affected")
        event = self.command_events()[-1]
        self.assertEqual((event["outcome"], event["command"], event["version"]), ("finished", "boom", 1))
        self.assertIn("ZeroDivisionError", event["stderr"])
        self.assert_kernel_commands_still_work()

    def test_an_entry_that_does_not_even_import_is_explained_plainly(self):
        self.install("this is not Python\n")
        self.assert_plain(self.home.sia("anything"), 1, "exited with an error")
        self.assert_kernel_commands_still_work()

    def test_a_command_that_never_ends_is_stopped_at_the_timeout(self):
        body = ("import subprocess\n"
                "def hang(args, data):\n"
                "    subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(600)'])\n"
                "    while True:\n"
                "        pass\n"
                "COMMANDS = {'hang': hang}")
        self.install(ENTRY.format(body=body), config={"command_timeout_seconds": 2})
        started = time.monotonic()
        r = self.home.sia("hang")
        self.assertLess(time.monotonic() - started, 20)
        self.assert_plain(r, 1, "did not finish in time", "the Kernel stopped it", "The Kernel's own commands are not affected")
        self.assertEqual(self.command_events()[-1]["outcome"], "timeout")
        self.assert_kernel_commands_still_work()

    def test_a_command_that_never_reads_a_large_input_is_still_stopped_at_the_timeout(self):
        body = ("def hang(args, data):\n"
                "    while True:\n"
                "        pass\n"
                "COMMANDS = {'hang': hang}\n"
                "while True:\n"
                "    pass")  # the entry hangs as soon as it starts and never reads a byte of standard input
        self.install(ENTRY.format(body=body), config={"command_timeout_seconds": 2})
        started = time.monotonic()
        r = self.home.sia("hang", "x" * 300_000)  # far bigger than the pipe buffer
        self.assertLess(time.monotonic() - started, 20)
        self.assert_plain(r, 1, "did not finish in time")

    def test_a_command_that_floods_the_output_is_stopped_and_nothing_is_shown(self):
        body = ("def flood(args, data):\n"
                "    while True:\n"
                "        sys.stdout.write('x' * 65536)\n"
                "COMMANDS = {'flood': flood}")
        self.install(ENTRY.format(body=body))
        started = time.monotonic()
        r = self.home.sia("flood")
        self.assertLess(time.monotonic() - started, 20)
        self.assert_plain(r, 1, "printed too much", "The Kernel stopped it")
        self.assertLess(len(r.stdout), 1000)
        self.assertEqual(self.command_events()[-1]["outcome"], "too_much_output")
        self.assert_kernel_commands_still_work()

    def test_a_command_that_floods_its_error_output_is_stopped_too(self):
        body = ("def flood(args, data):\n"
                "    while True:\n"
                "        sys.stderr.write('x' * 65536)\n"
                "COMMANDS = {'flood': flood}")
        self.install(ENTRY.format(body=body))
        self.assert_plain(self.home.sia("flood"), 1, "printed too much")


# ====================================================================== acceptance 5, 6: instances know where to
# write; the agreement is in a decision record

class Documented(unittest.TestCase):
    ADR = "docs/adr/0015-own-commands-run-in-the-sandbox-with-query-data.md"

    def test_instances_are_told_where_commands_go_and_where_data_comes_from(self):
        text = (REPO / "CODING_STANDARDS.md").read_text()
        for words in ("sia/commands.py", "COMMANDS", 'data["versions"]', "sia/tests/test_commands.py", "ADR-0015"):
            self.assertIn(words, text)

    def test_the_seed_ships_the_entry_and_a_check_that_covers_it(self):
        seeded = ownership.seed_files()
        self.assertIn("sia/commands.py", seeded)
        self.assertIn("sia/tests/test_commands.py", seeded)

    def test_the_decision_record_is_kernel_owned_and_states_the_convention_and_format(self):
        self.assertIn(self.ADR, ownership.KERNEL_VISIBLE)
        self.assertLess(ownership.adr_number(self.ADR), ownership.SIA_ADR_FIRST)
        text = (REPO / self.ADR).read_text()
        for words in ('"protocol": 1', '"argv"', '"versions"', "sia/commands.py", "launcher.ORCHESTRATOR",
                      "command_timeout_seconds", "1 MB"):
            self.assertIn(words, text)
        for field in ("version", "installed_at", "summary", "cost_usd", "current"):
            self.assertIn(f'"{field}"', text)


if __name__ == "__main__":
    unittest.main()


# ====================================================================== working with the user's files (ADR-0015
# addendum)

FILES_COMMAND = ENTRY.format(body='''
import os

def new(args, data):
    with open(os.path.join(data["output_dir"], args[0] + ".json"), "w") as f:
        f.write('{"name": "%s"}\\n' % args[0])
    print("made", args[0] + ".json", "(current directory", data["cwd"] + ")")
    return 0

def check(args, data):
    got = data["files"].get(args[0])
    if not got:
        print("no definition file", args[0])
        return 1
    if "error" in got:
        print("cannot read:", got["error"])
        return 1
    print("read", got["path"], got["text"].strip())
    return 0

COMMANDS = {"new": new, "check": check}
''')


class UserFiles(OwnCommandsCase):
    """In a live run `sia lines new trial` said it made the file but the directory had none, and `sia lines check`
    could not find it (measured on version 61)."""

    def run_in(self, cwd: Path, *args: str) -> subprocess.CompletedProcess:
        return subprocess.run([*SIA, "--home", str(self.home.path), *args], capture_output=True, text=True,
                              timeout=60, cwd=cwd)

    def test_a_command_writes_to_the_users_folder_and_reads_the_files_the_user_names(self):
        self.install(FILES_COMMAND)
        work = Path(os.path.realpath(tempfile.mkdtemp(prefix="sia-userdir-")))
        self.addCleanup(shutil.rmtree, work, True)
        r = self.run_in(work, "new", "trial")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn(f"(current directory {os.path.realpath(work)})", r.stdout)
        self.assertEqual((work / "trial.json").read_text(), '{"name": "trial"}\n')
        self.assertIn(f"（内核）Wrote {work / 'trial.json'}", r.stdout)
        # Already there: not overwritten, and it says so.
        (work / "trial.json").write_text('{"name": "I changed it myself"}\n')
        r = self.run_in(work, "new", "trial")
        self.assertIn("a file with that name exists, and it was not overwritten", r.stdout)
        self.assertEqual((work / "trial.json").read_text(), '{"name": "I changed it myself"}\n')
        # The named files: both relative and absolute paths can be read.
        r = self.run_in(work, "check", "trial.json")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn('{"name": "I changed it myself"}', r.stdout)
        r = self.run_in(Path("/"), "check", str(work / "trial.json"))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        # Files in the Kernel's storage are not given to the command.
        (self.home.path / "kernel" / "secret.txt").write_text("the Kernel's things")
        r = self.run_in(self.home.path / "kernel", "check", "secret.txt")
        self.assertIn("a file in SIA's Kernel storage", r.stdout)
        self.assertFalse((self.home.path / "commands").exists())
