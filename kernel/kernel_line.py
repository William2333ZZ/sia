"""The Kernel Line's lists and static gate (the protected Kernel, ADR-0023).

When a SIA instance changes the Kernel through the Kernel Line, **the running Kernel** gates the candidate. The
candidate never checks itself:

- The lists are in this file: FROZEN (the core list: not changed through this Line until the independent review is
  wired in), PINNED (existing tests, fixtures and fakes: byte for byte unchanged),
  ALLOW_ROOTS (existing files under these directories may change if neither list above names them; everything
  outside them is refused),
  ALLOW_NEW (files that may be created, an allowlist), ALLOW_EDIT (the one file that could change before ALLOW_ROOTS).
  Only whole files are opened. There is no way to open "only some definitions of a file" (it was tried; an
  independent review found five ways around it, ADR-0023).
- `gate(base, candidate)`: base is the stored copy of the running Kernel (<home>/kernel/kernels/<id>/). The lists
  come from this file in base by default. The candidate's copy is never read; base's copy is only parsed as literals,
  never run.
- It only reads files and parses source. It runs none of the candidate's code. All functions are pure: nothing is written.

This file is itself in FROZEN (the core list). The user decided on 2026-12-10: the core may change through the Kernel
Line too, if it passes one more independent review, whoever wrote it. Until that review is wired in, this Line takes
nothing on the core list (ADR-0023, section "two tiers").

Not yet wired into the version swap (kernel/version_flow.py). One rule to keep when it is: a candidate frozen into the
Kernel store may only hold the files `files()` lists (the caches and work notes it skips must not go in). Otherwise the
gate judges one tree and another is swapped in.
"""

from __future__ import annotations

import ast
import copy
import unicodedata
import tokenize
import io
import keyword
import codecs
import builtins
import fnmatch
import re
import hashlib
import os
import stat
import sys
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

from kernel import ownership
from kernel.filelock import read_note

# ---------------------------------------------------------------- lists (literals only: other Kernels read them as literals)

# Existing files that may change (full paths).
# Existing files that could change before the widening (2026-12-10) (full paths). Kept so the summary can tell "could
# always change" from "newly opened".
ALLOW_EDIT = (
    "kernel/query.py",
)

# Existing files under these directories may change if they are not in FROZEN or PINNED (the user decided on
# 2026-12-10: "widen to every Kernel file outside the safety core"). Everything outside them is refused. New top-level
# directories and new files are not covered here (creating a file only looks at ALLOW_NEW).
# bin/ is all in FROZEN and tests/ is all in PINNED, so they are not listed.
ALLOW_ROOTS = (
    "kernel/",
    "docs/",
)

# Files that may be created (* matches one part of a file name and never crosses a directory).
# Only tests under tests/added/ may be created. That directory is not a package (no __init__.py), so normal discovery
# does not import it.
# Its tests only ever run in the outer sandbox (bin/test --added, kernel_checks). So code added through the Kernel Line
# never runs outside the sandbox.
ALLOW_NEW = (
    "tests/added/test_*.py",
)

# The core list: not changed, deleted or created through the Kernel Line until the independent review is wired in.
# An entry ending in / is a whole directory.
FROZEN = (
    # This Line's own gate and lists; code owners and workflows on GitHub
    "kernel/kernel_line.py",
    "kernel/kernel_approval.py",
    "kernel/kernel_summary.py",
    "kernel/kernel_flow.py",
    "kernel/kernel_gate.py",  # the Kernel Line's settings and its gate
    "kernel/kernel_box.py",  # the outer sandbox an approved candidate's checks run in, and reaping what they leave
    "kernel/kernel_checks.py",  # the checks an approved candidate passes before it is switched in
    "kernel/kernel_pr.py",  # the Kernel Line's branch and pull request on GitHub
    "kernel/core_review.py",
    ".github/",
    # What counts as a Kernel file
    "kernel/ownership.py",
    "kernel/boundaries.py",
    # Sandbox and write isolation
    "kernel/launcher.py",
    "kernel/survivors.py",  # when a call ends, no process it left is still running
    "kernel/processes.py",  # which process a recorded number stands for: only SIA's own is ended
    "kernel/zone_copy.py",  # copies the work copy into the Kernel's hands
    "kernel/agents.py",
    "kernel/gemini.py",  # how Google's Gemini service speaks: what the gateway passes on to it
    "kernel/supply.py",  # the agent programs and the supplier each belongs to
    "kernel/egress.py",  # the Linux sandbox's way out: the hosts a start lists, on 443, nothing else (ADR-0039)
    "kernel/own_commands.py",
    "kernel/command_tool.py",  # the tool that a program runs its commands with where the sandbox closes terminals
    "kernel/workflow_host.py",
    "kernel/review_copy.py",  # the workspace baseline and the review copy: what the reviewer reads is what is stored
    "kernel/order_ops.py",  # orchestrator ops that write Orders, and approve_and_lock
    "kernel/order_queue.py",  # which Order is next, settling it
    "kernel/order_moves.py",  # what the person does with one Order: it stops its Run, and closes and reopens it
    "kernel/dispatch.py",  # which Runs hold their Order, and an Order's way into a Run
    "kernel/ops.py",  # the orchestrator-op registry
    "kernel/desks.py",
    "kernel/project_queues.py",
    "kernel/seats.py",
    "kernel/vendor/",
    # Per-Run limits and accounting, the emergency stop, dispatch
    "kernel/limits.py",
    "kernel/plan_usage.py",
    "kernel/supervisor.py",
    "kernel/runs.py",  # the Run record: every status change, the summary rewrite, recovery
    "kernel/config.py",  # which Kernel config is in force, every read of it, the one locked rewrite
    "kernel/sandbox_run.py",  # one sandboxed process under the stop switch, the time limit and a timeout
    "kernel/calls.py",  # one agent call: its instance, its outcome, what it costs the Run
    "kernel/step.py",  # the step loop of one segment of a Run, and how the segment ends
    "kernel/landing.py",  # the outcomes the three Lines share and the one place that settles a Run's ending
    "kernel/parallel.py",
    "kernel/resuming.py",  # whether a stopped Run may resume by itself (ADR-0033)
    "kernel/gates.py",
    "kernel/picking.py",
    "kernel/order_drafts.py",
    # The keeper and its rules (ADR-0026): a SIA Run cannot change what its own keeper may do
    "kernel/keeper.py",
    "kernel/keeper_policy.md",
    "kernel/advice.py",
    "kernel/advice_policy.md",
    # Version swap and rollback
    "kernel/versions.py",
    "kernel/seed.json",  # which version a new home starts from; in WAY_BACK too, so only a person's `bin/seed take` changes it (ADR-0045)
    "kernel/version_flow.py",
    "kernel/candidate_checks.py",
    "kernel/self_check.py",
    "kernel/merge.py",
    # Switching the Kernel, rollback, the guard
    "kernel/kernels.py",
    "kernel/roundtrip_check.py",
    "kernel/service.py",  # the always-on service and the emergency stop it honours (ADR-0031)
    "guard/",
    # Credentials, GitHub and publishing
    "kernel/claude_login.py",
    "kernel/login_check.py",
    "kernel/model_login.py",  # the model, address and key of a program that works through the Kernel's gateway
    "kernel/github_channel.py",
    "kernel/publish.py",
    "kernel/projects.py",  # registering outside projects and the check before dispatch (ADR-0025); push, PR and merge are in the next two files
    "kernel/line_packages.py",  # installed Line packages (ADR-0030)
    "kernel/project_tree.py",  # the Kernel's own git for external projects: mirror, fetch, stage, export, merge, push
    "kernel/project_flow.py",  # an external project's Run: checks, merge, pull request
    "kernel/own_folder.py",  # what goes between SIA's copy of a project and the person's own folder of it
    "kernel/new_folder.py",  # makes the first commit in a person's folder, and leaves out what looks like a secret
    "kernel/onboard.py",  # connecting a project: create labels, push the starting point to the local repo, update the registry
    # The decision maker's channel, entry points, delivery records, file locks
    "kernel/decision.py",
    "kernel/inbox.py",  # what a person reads before they decide
    "kernel/order_changes.py",  # and what a change does to an Order, as they read it there
    "kernel/status.py", "kernel/doing.py",  # what a person reads to know how SIA stands, and what goes on at a station
    "kernel/changes.py",  # and what a finished change changed
    "kernel/wish.py", "kernel/wish_rules.md",  # what a person says they want, on its way to a model and back (ADR-0055)
    "kernel/triage.py",
    "kernel/cli.py",
    "kernel/tidy.py",  # deletes the copies of Runs that succeeded and ended long ago, by their records: by itself, and as sia tidy
    "kernel/doctor.py",  # sia init and sia doctor: the first config of a home, and the checks of a machine
    "kernel/demo.py",  # sia demo: a throwaway home with the scripted agent
    "kernel/start.py",  # sia start: setting up a person's own project, with the commands above
    "kernel/questions.py",  # what those ask a person with, secrets included
    "kernel/console.py",  # sia open: names the downloaded program that runs as the person (ADR-0044)
    "kernel/desktop.py",  # sia open --app: writes the app that a person clicks, and that runs as they do
    "kernel/__main__.py",
    "kernel/__init__.py",
    "kernel/records.py",
    "kernel/filelock.py",
    "bin/",
    "install.sh",  # runs as the person, before any Kernel does: in WAY_BACK too, like bin/
    ".gitattributes", "kernel/archived/",  # what is in an installed SIA, and which commit it is (kernels.archived): the same
    # The decision maker's decision log
    "docs/adr/",
    "docs/assets/",  # the README's pictures: also in WAY_BACK, so no scope reaches them
)

# Three kinds split out of the core list (the user decided on 2026-12-10: all go in the core tier). Each still needs
# its own extra protection
# (gate: the old and new gates judge together; credentials: a fake-token leak check; guard: the old guard watches the
# new one on trial). Until those three are wired in,
# these three kinds are refused even with the core tier on. Everything listed here must be in FROZEN.
# The gate kind is decided by "can it reach the gate", not guessed from file names: every file that the gate, core
# review, approval record, summary and flow (kernel_line, kernel_flow,
# kernel_approval, kernel_summary, core_review) import is here. The top-level code of an imported module
# runs in the gate's process, so changing it changes the gate itself (candidate one loosens it, and nobody checks
# candidate two). The TrustedBase in tests/test_core_review.py
# works it out again from the imports: one more edge that brings a file not listed here into the base, and the test fails.
# Size now: 76 of the 90 .py files under kernel/ are in the base (including the 10 credentials files below). The only
# ones outside are query.py (open tier),
# own_commands.py and command_tool.py (other core) and fake_agent.py (part of the existing tests, must not change).
# Also outside the base: sia_switch.py (open), service.py (only cli.py, start.py and status.py import it; guard class, ADR-0031) and
# console.py, desktop.py, doctor.py, demo.py, start.py, status.py, changes.py and wish.py (only kernel/cli.py reaches them;
# listed with the gate, as the entry is).
CORE_GATE = (
    "kernel/kernel_line.py", "kernel/kernel_approval.py", "kernel/kernel_summary.py", "kernel/kernel_flow.py",
    "kernel/core_review.py", "kernel/ownership.py", "kernel/boundaries.py", "kernel/cli.py", "kernel/__main__.py",
    "kernel/__init__.py", "bin/", "install.sh", ".gitattributes", "kernel/archived/", ".github/",
    "kernel/doctor.py",  # sia init and sia doctor: only kernel/cli.py imports it, and it is held like the entry
    "kernel/demo.py", "kernel/start.py",  # sia demo and sia start: the same
    "kernel/status.py", "kernel/changes.py",  # sia status and sia changes: the same
    "kernel/wish.py",  # sia order write: the same
    "kernel/console.py",  # sia open: runs a downloaded program outside every sandbox
    "kernel/desktop.py",  # sia open --app: writes the app that runs it: the same
    # Reached through imports:
    "kernel/doing.py",  # what a program's output tells: agents.py reads it
    "kernel/questions.py",  # what a person is asked with at a terminal: onboard.py asks with it
    "kernel/tidy.py",  # deletes copies by the Runs' records and the record of their end: parallel.py calls it
    "kernel/agents.py", "kernel/candidate_checks.py", "kernel/decision.py", "kernel/desks.py", "kernel/filelock.py",
    "kernel/gates.py", "kernel/inbox.py", "kernel/keeper.py", "kernel/kernels.py", "kernel/limits.py",
    "kernel/merge.py", "kernel/order_drafts.py", "kernel/parallel.py", "kernel/picking.py", "kernel/plan_usage.py",
    "kernel/project_queues.py", "kernel/records.py", "kernel/resuming.py", "kernel/runs.py", "kernel/seats.py",
    "kernel/self_check.py", "kernel/supervisor.py", "kernel/triage.py", "kernel/version_flow.py", "kernel/versions.py",
    "kernel/survivors.py", "kernel/zone_copy.py",  # came in with #602 on 2026-12-10: kernel_flow / workflow_host import them
    "kernel/processes.py",  # which process a recorded number stands for: runs imports it
    "kernel/workflow_host.py",
    "kernel/supply.py",  # the agent programs: agents, records and plan_usage import it
    "kernel/gemini.py",  # how Google's Gemini service speaks: agents imports it
    "kernel/egress.py",  # the Linux sandbox's way out: launcher imports it
    "kernel/review_copy.py", "kernel/order_ops.py", "kernel/order_queue.py", "kernel/ops.py",  # split out of workflow_host
    "kernel/order_moves.py",
    "kernel/order_changes.py",  # what a change does to an Order: inbox imports it
    "kernel/advice.py",  # what the keeper would answer: supervisor imports it
    "kernel/dispatch.py",  # an Order's way into a Run: parallel imports it
    "kernel/config.py", "kernel/sandbox_run.py", "kernel/calls.py",  # Kernel redesign owners that supervisor imports
    "kernel/step.py",  # the step loop the three lines drive a segment with
    "kernel/landing.py",  # the outcomes and the settling the three lines share
    "kernel/kernel_gate.py", "kernel/kernel_box.py", "kernel/kernel_checks.py", "kernel/kernel_pr.py",  # the Kernel Line
    "kernel/line_packages.py",  # the Line package store, split out of projects
    "kernel/own_folder.py",  # writes in the person's own folder of a project when they say so: supervisor imports it
    "kernel/new_folder.py",  # writes there too, before SIA works on it: onboard imports it
    "kernel/seed.json",  # not code: the list of the seed's files that ownership.py reads
    # Not imported, but the gate relies on it: the roundtrip check that runs as a subprocess after approval
    "kernel/roundtrip_check.py",
)
# The credentials kind: files that touch logins and tokens, and that push and merge with a token. They are all in the
# gate's base too (reached through imports).
CORE_CREDENTIALS = (
    "kernel/claude_login.py", "kernel/login_check.py", "kernel/model_login.py", "kernel/github_channel.py",
    "kernel/publish.py", "kernel/projects.py", "kernel/onboard.py",
    "kernel/project_tree.py", "kernel/project_flow.py",  # split out of projects: they push and merge with the token
    "kernel/launcher.py",  # holds the token pipe and links and saves back the programs' logins (ADR-0017 addenda)
)
CORE_GUARD = (
    "guard/",
    "kernel/service.py",  # keeps serve alive and honours the emergency stop: same care as the guard (ADR-0031)
)
KIND_PLAIN = {"gate": "gate", "credentials": "credentials", "guard": "guard", "core": "other core"}
# The way back: what is never changed through the Kernel Line, even with scope all (kernel_line.scope: all) on. When
# something else breaks, these bring the system back; if they break, there is no way back.
# The guard and its install, the Kernel store and rollback (the last known good copy), the roundtrip check before a
# swap, each Run's limits, reading login credentials, the entry scripts.
# Also the always-on service: a candidate must not make it ignore the emergency stop (ADR-0031).
# And `sia open`, which is no way back but names the downloaded program that runs as the person, outside every sandbox
# and out of the guard's reach: no rollback undoes what it did (ADR-0044). The app that `sia open --app` writes is the
# same: it stays, whatever Kernel is current. Nor is the seed's list: it says what every
# new home starts from, and only a release takes a new one (ADR-0045).
# And the README's pictures: a diff shows none of what is in them, so nobody could judge a new one here.
# The emergency stop's code is spread over supervisor.py and parallel.py. It cannot be split into its own file, so it
# cannot be listed here (ADR-0023 says so).
WAY_BACK = (
    "guard/", "kernel/kernels.py", "kernel/roundtrip_check.py", "kernel/limits.py",
    "kernel/claude_login.py", "kernel/login_check.py", "kernel/model_login.py", "kernel/questions.py", "kernel/service.py",
    "kernel/console.py", "kernel/desktop.py", "bin/", ".github/",
    "kernel/seed.json", "docs/assets/", "install.sh", ".gitattributes", "kernel/archived/",
)
WAY_BACK_WHY = ("this is left for the decision maker to change: it is the way back when something goes wrong (guard, "
                "rollback, the roundtrip check before a swap, limits, login, entry points), it runs a downloaded program "
                "as the person (sia open), it says what a new home starts from, or it is a picture, which a diff cannot "
                "show. SIA may change and swap in every other Kernel file by itself. If one of these breaks there is no way back, so not through the Kernel Line")

# Existing files must stay byte for byte the same (compared by fingerprint) and must not be deleted: all existing tests
# and fixtures, and the fakes the tests use.
PINNED = (
    "tests/",
    "kernel/fake_agent.py",
)

EXECUTABLE = "+x"  # follows the hash of a file in files() that has the executable bit

MAX_REVIEW_LINES = 600  # the diff for the approver (review_rows) has at most this many lines; more is refused, not cut
MAX_CORE_REVIEW_LINES = 900  # in the core tier and with scope all
CONTEXT = 10  # unchanged lines shown on each side of a change
CORE_CONTEXT = 3  # in a core file of the core tier: its changed definitions follow in full
MAX_REVIEW_LINE_CHARS = 160  # each of its lines has at most this many columns (as shown to a person); more is refused
# A row as a person reads it: the column cap plus the widest prefix (a diff sign, or a line number "123456| "). A row
# wider than this (an existing line of prose, which the column cap does not cover) counts once per SHOWN_ROW columns
# against the line caps (read_rows), so the line cap times SHOWN_ROW bounds every character of the diff.
SHOWN_ROW = MAX_REVIEW_LINE_CHARS + 8
MAX_LEADING_SPACES = 40  # a newly written line (continuation lines too) starts with at most this many spaces
MAX_INNER_SPACES = 4  # in a newly written line, at most this many spaces in a row outside the indent (more push the rest out of sight)
# A dotted name may be written across lines (`import a.\`), each of them within the line cap, and the Kernel writes it
# out whole in its own rows (lists, shape-check notes). Longer than this, nobody reads it: refused where it starts.
MAX_NAME = 2 * MAX_REVIEW_LINE_CHARS

# Characters a candidate's .py may hold (an allowlist, inside strings and comments too): printable ASCII, newline (no
# tabs: .py uses spaces),
# CJK ideographs (CJK Unified Ideographs U+4E00-U+9FFF) and the common Chinese punctuation below. All else is refused:
# invisible and look-alike characters cannot all be blocked one by one.
ALLOWED_PUNCTUATION = "\u3001\u3002\uff0c\uff1a\uff1b\uff08\uff09\u201c\u201d\u2018\u2019\u2014\u2026\u300a\u300b"


def _allowed(c: str) -> bool:
    return " " <= c <= "~" or c == "\n" or "\u4e00" <= c <= "\u9fff" or c in ALLOWED_PUNCTUATION
MAX_CHANGED_FILES = 20
MAX_FILE_BYTES = 200_000

# Names refused at each new use (reading the name counts, not only calling it: `e = eval` is caught too).
DANGEROUS_NAMES = frozenset({
    "exec", "eval", "compile", "__import__", "open", "setattr", "delattr", "getattr", "globals", "locals",
    "vars", "breakpoint", "input", "exit", "quit",
})
# Attribute names refused at each new use: run commands, touch processes, write, delete or change files, use the
# network, exit the process, change the module table or environment.
# The Kernel cannot tell `path.replace(...)` (moves a file) from `string.replace(...)`, so it counts both as the first.
DANGEROUS_ATTRS = frozenset({
    "system", "popen", "Popen", "fork", "forkpty", "kill", "killpg", "check_call", "check_output",
    "remove", "unlink", "rmdir", "removedirs", "rmtree", "rename", "renames", "replace",
    "write_text", "write_bytes", "mkdir", "makedirs", "chmod", "chown", "lchown", "symlink", "symlink_to",
    "link", "link_to", "hardlink_to", "touch", "truncate", "copyfile", "copy2", "copytree", "move", "open",
    "urlopen", "connect", "_exit", "modules", "environ", "putenv", "import_module", "load_module",
    "run_path", "run_module",
    # Reading files and listing directories: the existing uses may stay but must not grow (the arguments decide what is
    # read; a rough screen cannot see it)
    "read_text", "read_bytes", "glob", "rglob", "iterdir", "listdir", "scandir", "walk", "readlink", "get_data",
    "lchmod", "chflags", "lchflags", "utime", "send", "sendall", "sendto",
})
DANGEROUS_ATTR_PREFIXES = ("exec", "spawn", "posix_spawn")
# A new test file (tests/added/) may only import the Python standard library and these top-level packages. Nothing
# else is checked: files there only ever run in the outer sandbox,
# and normal discovery does not import them (the directory is not a package). So no forms are blocked by name: that
# would only block honest tests. See tests/added/README.md.
TEST_MAY_IMPORT = frozenset({"kernel", "tests", "guard"})


class RulesError(Exception):
    """The lists cannot be used. str() is the plain words for a person."""


@dataclass(frozen=True)
class Rules:
    allow_edit: tuple[str, ...]
    allow_new: tuple[str, ...]
    frozen: tuple[str, ...]
    pinned: tuple[str, ...]
    allow_roots: tuple[str, ...] = ()
    kinds: tuple[tuple[str, tuple[str, ...]], ...] = ()  # (("gate", (paths...)), ("credentials", ...), ("guard", ...))
    way_back: tuple[str, ...] = ()  # never changed through the Kernel Line, even with scope all on (WAY_BACK)

    def kind_of(self, rel: str) -> str:
        """Which kind rel is in the core list: gate / credentials / guard / core (other core). Empty if not in it."""
        if not matches_any(self.frozen, rel):
            return ""
        return next((kind for kind, paths in self.kinds if matches_any(paths, rel)), "core")

    def editable(self, rel: str) -> bool:
        return rel in self.allow_edit or matches_any(self.allow_roots, rel)


def _match(pattern: str, rel: str) -> bool:
    """Whether rel matches pattern. One ending in / is a directory. In one with *, * stands for one run of letters,
    digits and underscores (at least one, never crossing a directory).
    .gitattributes is that name in every folder: git reads them all. Anything else must be equal.
    So tests/test_*.py only takes tests/test_[A-Za-z0-9_]+\\.py: no newline, backtick or space fits in the name."""
    if pattern.endswith("/"):
        return rel.startswith(pattern) or rel + "/" == pattern
    if "*" not in pattern:
        return rel == pattern or (pattern == ".gitattributes" and rel.endswith("/.gitattributes"))
    return re.fullmatch("[A-Za-z0-9_]+".join(re.escape(part) for part in pattern.split("*")), rel) is not None


PLAIN_PATH = re.compile(r"[A-Za-z0-9_./@+-]+")


def show(rel: str) -> str:
    """A path for a person. A name with other characters (newline, backtick, quote...) is not written as it is:
    a name an instance picks cannot break the report's format."""
    return rel if PLAIN_PATH.fullmatch(rel) else "".join(c if PLAIN_PATH.fullmatch(c) else "?" for c in rel) + " (the name has odd characters, replaced with ?)"


def matches_any(patterns: tuple[str, ...], rel: str) -> bool:
    return any(_match(p, rel) for p in patterns)


def make_rules(allow_edit, allow_new, frozen, pinned, allow_roots=(), kinds=None, way_back=None) -> Rules:
    """Check the lists: the allowlists and the core list must not overlap (an overlap is a mistake; no guessing which wins)."""
    for name, value in (("ALLOW_EDIT", allow_edit), ("ALLOW_NEW", allow_new), ("FROZEN", frozen), ("PINNED", pinned),
                        ("ALLOW_ROOTS", allow_roots)):
        if not isinstance(value, tuple) or not all(isinstance(x, str) and x for x in value):
            raise RulesError(f"the Kernel Line list {name} must be a group of string literals")
    for root in allow_roots:
        # Only "one top-level directory/" is accepted: "" or "/", anything with *, or several levels could all open more than meant.
        if not re.fullmatch(r"[A-Za-z0-9_]+/", root) or matches_any(frozen, root):
            raise RulesError(f"the Kernel Line lists are wrong: {root!r} in ALLOW_ROOTS must be one top-level directory (for example kernel/), "
                             "and not all in the core list")
    for entry in allow_edit:
        if matches_any(frozen, entry) or "*" in entry or entry.endswith("/"):
            raise RulesError(f"the Kernel Line lists are wrong: {entry} is in the list of files that may change and in the core list too "
                             "(or it is not a full file path)")
    for pattern in allow_new:
        for f in frozen:
            if (f.endswith("/") and pattern.startswith(f)) or (not f.endswith("/") and _match(pattern, f)):
                raise RulesError(f"the Kernel Line lists are wrong: {pattern}, which may be created, overlaps {f} in the core list")
    kinds = {} if kinds is None else kinds
    for kind, paths in kinds.items():
        if kind not in ("gate", "credentials", "guard") or not isinstance(paths, tuple) \
                or not all(isinstance(x, str) and x and matches_any(frozen, x) for x in paths):
            raise RulesError(f"the Kernel Line lists are wrong: the {kind} kind split out of the core list must be a group of string literals, "
                             "and each entry must be in the core list")
    return Rules(tuple(allow_edit), tuple(allow_new), tuple(frozen), tuple(pinned), tuple(allow_roots),
                 tuple((kind, tuple(kinds[kind])) for kind in ("gate", "credentials", "guard") if kind in kinds),
                 # lists without WAY_BACK (older Kernels): the whole core list counts, so scope all does nothing there
                 tuple(frozen if way_back is None else way_back))


def load_rules(kernel_root: Path) -> Rules:
    """Read a Kernel's own lists (kernel_root is its repo root). Its kernel/kernel_line.py is only parsed as literals, never run."""
    source = Path(kernel_root) / "kernel" / "kernel_line.py"
    try:
        tree = ast.parse(source.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, SyntaxError, ValueError) as e:
        raise RulesError(f"this Kernel's Kernel Line lists cannot be read ({source}: {e.__class__.__name__})") from e
    found = {}
    for node in tree.body:
        if (isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name)
                and node.targets[0].id in ("ALLOW_EDIT", "ALLOW_NEW", "FROZEN", "PINNED", "ALLOW_ROOTS", "MIXED",
                                           "CORE_GATE", "CORE_CREDENTIALS", "CORE_GUARD", "WAY_BACK")):
            try:
                found[node.targets[0].id] = ast.literal_eval(node.value)
            except ValueError:
                raise RulesError(f"the Kernel Line list {node.targets[0].id} must be a group of string literals") from None
    for name in ("ALLOW_EDIT", "ALLOW_NEW", "FROZEN", "PINNED"):
        if name not in found:
            raise RulesError(f"this Kernel's Kernel Line lists have no {name} ({source})")
    # These lists use a form this code does not know ("open only part of a file" was tried and taken out). Do not let it
    # through, rather than act as if it were not there:
    # acting so would open that whole file.
    if "MIXED" in found:
        raise RulesError(f"this Kernel's Kernel Line lists have MIXED, which this gate does not accept ({source})")
    # ALLOW_ROOTS came with the 2026-12-10 widening. Older Kernels lack it; read as "none" (only ALLOW_EDIT may change).
    # The three kinds split out of the core list: older Kernels lack them. Such Kernels have no core tier either, so they are not needed.
    kinds = {kind: found[name] for kind, name in (("gate", "CORE_GATE"), ("credentials", "CORE_CREDENTIALS"),
                                                  ("guard", "CORE_GUARD")) if name in found}
    return make_rules(found["ALLOW_EDIT"], found["ALLOW_NEW"], found["FROZEN"], found["PINNED"],
                      found.get("ALLOW_ROOTS", ()), kinds, found.get("WAY_BACK"))


RULES = make_rules(ALLOW_EDIT, ALLOW_NEW, FROZEN, PINNED, ALLOW_ROOTS,
                   {"gate": CORE_GATE, "credentials": CORE_CREDENTIALS, "guard": CORE_GUARD}, WAY_BACK)  # if this is wrong, the module cannot be imported

LINK = "link"
EMPTY = "empty-dir"  # an empty directory (or only caches in it): the key is the path plus a /. Not one file more, yet the tree differs, so it is recorded
SPECIAL = "special"  # pipes, sockets, devices: never read (reading a pipe can hang), always refused


# Rule tests that run before every candidate is swapped in (all fast)
ALWAYS_TESTS = ("tests.test_boundaries", "tests.test_seed_project", "tests.test_kernel_line", "tests.test_kernel_line_open",
                "tests.test_core_review", "tests.test_language")
WHY_RULES, WHY_CHANGED, WHY_USES = "rules that always run", "tests added or changed this time", "use a changed module directly"


@dataclass(frozen=True)
class Picked:
    """The tests to run before the swap. suite: (the name bin/test takes, why), in run order; boxed: the ones to run in tests/added/ (same form);
    fresh: those of them added this time (a skip is not a pass); elsewhere: files marked to run only on another system, not run this time."""
    suite: tuple = ()
    boxed: tuple = ()
    fresh: tuple = ()
    elsewhere: tuple = ()


def _module(rel: str) -> str:
    return rel[:-3].replace("/", ".").removesuffix(".__init__").removesuffix(".__main__")


def _imports(node: ast.AST):
    """Each import in node: (the modules imported, the name they have here)."""
    for n in ast.walk(node):
        if isinstance(n, ast.Import):
            for x in n.names:
                yield {x.name}, (x.asname or x.name.split(".")[0])
        elif isinstance(n, ast.ImportFrom) and n.module and not n.level:
            for x in n.names:
                yield {n.module, f"{n.module}.{x.name}"}, x.asname or x.name


def _users(text: str, changed: set[str]) -> list[str] | None:
    """Which classes in one test file use a module in changed directly: a list of class names. An empty list means
    none; None means the whole file counts
    (used, but no telling which class, or the file cannot be read). Only this one file is read: helpers borrowed from other test files are not followed."""
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError, RecursionError):
        return None
    if not any(mods & changed for mods, _ in _imports(tree)):
        return []
    tops = {n.name: n for n in tree.body if isinstance(n, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))}
    used = {name for n in tree.body if not isinstance(n, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))
            for mods, name in _imports(n) if mods & changed}
    for n in tree.body:  # names the module works out from it count too: X = kernels.path_of
        if isinstance(n, (ast.Assign, ast.AnnAssign)) and any(isinstance(x, ast.Name) and x.id in used for x in ast.walk(n)):
            used |= {x.id for x in ast.walk(n) if isinstance(x, ast.Name) and isinstance(x.ctx, ast.Store)}
    grew = True
    while grew:
        grew = False
        for name, node in tops.items():
            if name not in used and (any(isinstance(x, ast.Name) and x.id in used for x in ast.walk(node))
                                     or any(mods & changed for mods, _ in _imports(node))):
                used.add(name)
                grew = True
    return [name for name, node in tops.items() if name in used and isinstance(node, ast.ClassDef)] or None


def _only_on(text: str) -> str:
    """The `ONLY_ON = "linux"` (a sys.platform value) a test file states. Empty if none."""
    try:
        for n in ast.parse(text).body:
            if isinstance(n, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "ONLY_ON" for t in n.targets) \
                    and isinstance(n.value, ast.Constant) and isinstance(n.value.value, str):
                return n.value.value
    except (SyntaxError, ValueError, RecursionError):
        pass
    return ""


def test_methods(root: Path, name: str) -> dict[str, list[str]] | None:
    """The test methods a test file (tests.test_x) defines in its own top-level classes, read as pick_tests reads it
    (no code run, no link followed): {class: [method, ...]}. None when it does not read."""
    try:
        tree = ast.parse(_test_text(root, name.replace(".", "/") + ".py"))
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return None
    return {n.name: [f.name for f in n.body if isinstance(f, (ast.FunctionDef, ast.AsyncFunctionDef))
                     and f.name.startswith("test")] for n in tree.body if isinstance(n, ast.ClassDef)}


def pick_tests(base: Path, candidate: Path, rules: tuple = ALWAYS_TESTS) -> Picked:
    """Which tests to run before this candidate is swapped in: the rule tests, those added or changed this time, those
    that use a changed module directly. It only reads files and runs no code.
    rules: the rule groups put first. The tests run for the reviewer pass () (kernel_flow): only the related ones."""
    old, new = files(base), files(candidate)
    changed = sorted(r for r in {*old, *new} if old.get(r) != new.get(r) and r.endswith(".py"))
    modules = {_module(r) for r in changed if not r.startswith("tests/test_") and not r.startswith("tests/added/")}
    stems = {Path(r).stem for r in changed if not r.startswith("tests/")} - {"__init__", "__main__"}
    stems |= {m for m in modules if "." not in m}  # guard/__main__.py: tests/test_guard.py
    why: dict[str, dict[str, str]] = {"suite": {t: WHY_RULES for t in rules}, "boxed": {}}
    uses: dict[str, dict[str, str]] = {"suite": {}, "boxed": {}}
    fresh, elsewhere = [], []
    for rel in sorted(new):
        p = Path(rel)
        if not (p.name.startswith("test_") and p.suffix == ".py" and p.parent.as_posix() in ("tests", "tests/added")):
            continue
        if is_link(new[rel]) or new[rel] == SPECIAL:
            continue  # the gate refuses these; a link is never read through (one to a pipe would hold this process)
        part, name = ("boxed", "sia_added_" + p.stem) if p.parent.name == "added" else ("suite", _module(rel))
        text = _test_text(candidate, rel)
        if part == "boxed" and _only_on(text) not in ("", sys.platform):
            if rel in changed:
                elsewhere.append(rel)
            continue
        if rel in changed:
            why[part].setdefault(name, WHY_CHANGED)
            if rel not in old:
                fresh.append(name)
        elif p.stem.removeprefix("test_") in stems:
            uses[part] = {name: WHY_USES, **uses[part]}  # the same name goes first
        elif (found := _users(text, modules)) != []:
            for x in [f"{name}.{c}" for c in found if c.isascii()] if found else [name]:
                uses[part][x] = WHY_USES
    ordered = {part: tuple((n, w) for n, w in {**uses[part], **why[part]}.items()) for part in why}
    rank = {WHY_RULES: 0, WHY_CHANGED: 1, WHY_USES: 2}
    ordered = {part: tuple(sorted(v, key=lambda x: rank[x[1]])) for part, v in ordered.items()}
    return Picked(ordered["suite"], ordered["boxed"], tuple(fresh), tuple(elsewhere))


def _test_text(root: Path, rel: str) -> str:
    """A test file's text, read as instance-written files are (filelock.read_note: no link on the path, a regular file
    only). One larger than MAX_FILE_BYTES, or that cannot be read, reads as "(": the whole file counts."""
    try:
        size = os.lstat(Path(root) / rel).st_size
    except OSError:
        return "("
    text = read_note(Path(root), rel) if size <= MAX_FILE_BYTES else ""
    return text if text or not size else "("


# ---------------------------------------------------------------- The tests a tree holds, read without running any

# A class is a test case when one of its bases leads, through the tree's own modules, to one of these (each with the
# name it is recorded under).
CASE_ROOTS = {"unittest.TestCase": "unittest.TestCase", "unittest.case.TestCase": "unittest.TestCase",
              "unittest.IsolatedAsyncioTestCase": "unittest.IsolatedAsyncioTestCase",
              "unittest.async_case.IsolatedAsyncioTestCase": "unittest.IsolatedAsyncioTestCase"}
# unittest's skip spellings. A statement naming one as an attribute (self.skipTest, unittest.skip) or as a name
# imported from unittest, or naming a module-level name built from one (MAC = unittest.skipUnless(...)), or a tree
# module's such name (helpers.quiet(self)), is a skip mark; so is binding load_tests, or setattr / delattr at a
# module's top. A mark carries the definitions of the test modules' names it uses, so a skip whose condition is
# redefined is a new mark.
SKIP_NAMES = frozenset({"skip", "skipIf", "skipUnless", "skipTest", "SkipTest", "expectedFailure",
                        "__unittest_skip__", "__unittest_skip_why__", "__unittest_expecting_failure__"})
_BARE_SKIP = frozenset({"__unittest_skip__", "__unittest_skip_why__", "__unittest_expecting_failure__"})
# What a class on the way to the test case may define that changes what every test below it checks: the assertions
# (assert*, fail*) and how a test is run.
MACHINERY = frozenset({"run", "debug", "__call__", "__init__", "__new__", "__init_subclass__", "__getattr__",
                       "__getattribute__", "_callTestMethod", "_callSetUp", "_callTearDown", "subTest", "id",
                       "defaultTestResult"})
# What unittest runs around every test of a class: a rename that changes one of these is no rename.
FIXTURES = frozenset({"setUp", "tearDown", "setUpClass", "tearDownClass", "asyncSetUp", "asyncTearDown"})
_CHECKS = re.compile(r"_?(assert|fail)")  # a call that checks something: self.assert*, self.fail*, assert_*
_UNITTEST_CALLS = ("setUpModule", "load_tests")  # module-level definitions unittest itself calls
GONE, SKIPPED, EMPTIED = "no longer collected", "skip added or changed", "body emptied"
SHOWN = 20  # the approver's summary names at most this many entries a line, then says how many more
_TRY_STAR = (ast.TryStar,) if hasattr(ast, "TryStar") else ()


@dataclass(frozen=True)
class FoundTest:
    """One test as bin/test would collect it, read from the source.
    file: the file it is collected from. empty: its body only passes, returns or skips, or returns before it calls or
    asserts anything. marks: the skip marks that reach it (its own, its classes', its module's and packages'), as
    source text with where each stands. decorators: its own and its classes'. bases: the classes on the way to the
    test case, by resolved name. machinery: assertion helpers and run machinery its classes define, and the module-level
    patches of unittest or of test classes. asserts: how many assertions its body makes. under: the if / try / with
    blocks its class is defined in ("" at the module's top, where unittest always finds it). fn and around: its def,
    and what a rename must keep (_moved)."""
    file: str
    empty: bool
    marks: frozenset
    decorators: tuple
    bases: tuple
    machinery: frozenset
    asserts: int
    under: str = ""
    fn: ast.AST = field(default=None, compare=False, repr=False)
    around: tuple = field(default=(), compare=False, repr=False)


@dataclass(frozen=True)
class TestsCompared:
    """The running Kernel's tests against the candidate's (compare_tests). lost: ((test id, how), ...), how GONE,
    SKIPPED or EMPTIED. weakened: ((test id, what changed), ...). renamed: ((old id, new id), ...): the same def under a
    new id, kept. groups: ((path, removed, ids), ...): a whole file or package whose lost tests all go with it (removed:
    the path is gone from the candidate). error: set when the tests could not be listed; then nothing else is."""
    lost: tuple = ()
    weakened: tuple = ()
    renamed: tuple = ()
    groups: tuple = ()
    error: str = ""

    @property
    def kept(self) -> bool:
        return not (self.lost or self.weakened or self.error)


def _dotted(node: ast.AST) -> str | None:
    """a.b.c for a name or a chain of attributes on one; None for anything else."""
    parts = []
    while isinstance(node, ast.Attribute):
        parts.insert(0, node.attr)
        node = node.value
    return ".".join([node.id, *parts]) if isinstance(node, ast.Name) else None


def _named(node: ast.AST, words) -> set[str]:
    """The skip words node names: unittest's spellings as attributes, and the module's own skip words (names imported
    from unittest, module-made names, helpers.quiet) as names or dotted names."""
    out = set()
    for n in ast.walk(node):
        if isinstance(n, ast.Name) and (n.id in words or n.id in _BARE_SKIP):
            out.add(n.id)
        elif isinstance(n, ast.Attribute):
            out |= {w for w in (n.attr if n.attr in SKIP_NAMES else None, _dotted(n)) if w in SKIP_NAMES or w in words}
    return out


def _refs(node: ast.AST) -> tuple[bool, set[str]]:
    """(whether node names one of unittest's skip spellings itself, the names and dotted names it uses)."""
    skips, names = False, set()
    for n in ast.walk(node):
        if isinstance(n, ast.Name):
            names.add(n.id)
            skips = skips or n.id in _BARE_SKIP
        elif isinstance(n, ast.Attribute):
            skips = skips or n.attr in SKIP_NAMES
            names.add(_dotted(n))
    return skips, names - {None}


def _callee(call: ast.Call) -> str:
    return getattr(call.func, "attr", None) or getattr(call.func, "id", None) or ""


def _docstring(body: list) -> bool:
    return bool(body) and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant) \
        and isinstance(body[0].value.value, str)


def _text(value) -> str:
    if isinstance(value, list):
        return "[" + ", ".join(map(_text, value)) + "]"
    try:
        return ast.unparse(value) if isinstance(value, ast.AST) else repr(value)
    except (ValueError, TypeError, AttributeError):
        return ast.dump(value)


_REASON_AT = {"skip": 0, "skipTest": 0, "SkipTest": 0, "skipIf": 1, "skipUnless": 1}  # where a skip call takes its reason


def _plain(value, strings: bool = True) -> str:
    """Source text to compare, without what does not change a check: each skip call's reason, docstrings, and with
    strings=False every string (rewording a message is no weaker check)."""
    value = copy.deepcopy(value)
    for n in ast.walk(ast.Module(body=value if isinstance(value, list) else [value], type_ignores=[])):
        if isinstance(n, ast.Call) and (at := _REASON_AT.get(_callee(n))) is not None:
            n.args = [ast.Constant("") if i == at else x for i, x in enumerate(n.args)]
            n.keywords = [k for k in n.keywords if k.arg not in ("reason", "msg")]
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and _docstring(n.body):
            n.body = n.body[1:] or [ast.Pass()]
        if not strings and isinstance(n, ast.Constant) and isinstance(n.value, str):
            n.value = ""
    return _text(value)


def _mark(path: tuple, text: str, meaning: str) -> str:
    """A skip mark: where it stands, its source, and what the module-level names it uses stand for."""
    return " > ".join([*path, text]) + meaning


def _unplaced(mark: str) -> str:
    """A mark without where it stands, to compare a test with itself under a new name."""
    return mark.split(" > ", 1)[1] if " > " in mark else mark


def _binds(stmt: ast.stmt) -> list[str]:
    """The names a statement binds or deletes where it stands."""
    if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
        return [stmt.name]
    if isinstance(stmt, (ast.Import, ast.ImportFrom)):
        return [a.asname or a.name.split(".")[0] for a in stmt.names]
    targets = (stmt.targets if isinstance(stmt, (ast.Assign, ast.Delete))
               else [stmt.target] if isinstance(stmt, (ast.AnnAssign, ast.AugAssign)) else [])
    return [n.id for t in targets for n in ast.walk(t) if isinstance(n, ast.Name) and not _inside_attribute(t, n)]


def _inside_attribute(target: ast.AST, name: ast.Name) -> bool:
    """Whether name is the object of an attribute or subscript target (a.b = 1 binds no name)."""
    return any(isinstance(n, (ast.Attribute, ast.Subscript)) and name in ast.walk(n) for n in ast.walk(target))


def _import_target(stmt: ast.stmt, local: str) -> str | None:
    """What a local name an import binds stands for. Relative imports are not followed."""
    for a in stmt.names:
        if isinstance(stmt, ast.Import) and (a.asname or a.name.split(".")[0]) == local:
            return a.name if a.asname else a.name.split(".")[0]
        if isinstance(stmt, ast.ImportFrom) and stmt.module and not stmt.level and (a.asname or a.name) == local:
            return f"{stmt.module}.{a.name}"
    return None


def _flat(body: list, under: tuple = ()):
    """(statement, the blocks it is in, as words) in source order, those inside if / try / with blocks too."""
    for s in body:
        yield s, under
        if isinstance(s, ast.If):
            blocks = ((f"if {_plain(s.test)}", s.body), (f"else of if {_plain(s.test)}", s.orelse))
        elif isinstance(s, ast.With):
            blocks = ((f"with {', '.join(_plain(i.context_expr) for i in s.items)}", s.body),)
        elif isinstance(s, (ast.Try, *_TRY_STAR)):
            blocks = (("try", s.body), *((f"except {_plain(h.type) if h.type else ''}".rstrip(), h.body) for h in s.handlers),
                      ("else of try", s.orelse), ("finally", s.finalbody))
        else:
            continue
        for words, block in blocks:
            yield from _flat(block, (*under, words))


def _on_self(node: ast.AST) -> set[str]:
    """The names node reads or calls on self."""
    return {n.attr for n in ast.walk(node) if isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name) and n.value.id == "self"}


def _in_order(body: list):
    """The nodes of a function body, a node before what it holds and in the order written, without those of functions,
    lambdas and classes defined in it."""
    todo = list(reversed(body))
    while todo:
        n = todo.pop()
        yield n
        if not isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)):
            todo.extend(reversed(list(ast.iter_child_nodes(n))))


def _empty(fn: ast.AST, words) -> bool:
    """A test body that checks nothing: only a docstring, pass, ..., a bare return or a skip; or one with a bare
    return before anything is called or asserted (what comes after it never runs)."""
    body = fn.body[1:] if _docstring(fn.body) else fn.body

    def idle(s: ast.stmt) -> bool:
        return (isinstance(s, ast.Pass) or isinstance(s, ast.Expr) and isinstance(s.value, ast.Constant)
                or isinstance(s, ast.Return) and (s.value is None or isinstance(s.value, ast.Constant))
                or bool(_named(s, words)))
    if all(map(idle, body)):
        return True
    for n in _in_order(body):
        if isinstance(n, (ast.Call, ast.Assert)):
            return False
        if isinstance(n, ast.Return) and (n.value is None or isinstance(n.value, ast.Constant)):
            return True
    return False


def _asserts(fn: ast.AST) -> int:
    return sum(isinstance(n, ast.Assert) or isinstance(n, ast.Call) and bool(_CHECKS.match(_callee(n)))
               for n in ast.walk(fn))


def _body(fn: ast.AST) -> str:
    """The def without its name and positions (decorators, arguments, body), as a short fingerprint."""
    return hashlib.sha256(ast.dump(fn).replace(f"name={fn.name!r}", "name=''", 1).encode()).hexdigest()[:24]


def _in_packages(tree: dict[str, str], folder: str) -> bool:
    parts = folder.split("/") if folder else []
    return all("/".join(parts[:i + 1]) + "/__init__.py" in tree for i in range(len(parts)))


@dataclass(frozen=True)
class _Case:
    is_case: bool
    methods: dict  # test name: (defining module, defining class, the def or None)
    marks: frozenset
    decorators: tuple
    bases: tuple
    machinery: frozenset
    helpers: dict  # the other methods and values its classes define: {name: the statement}, an earlier base winning


class _Tests:
    """One tree's tests as bin/test collects them, read and never run: the modules unittest discovery loads from the
    top (test*.py in packages) and those of tests/added/ (named as bin/test --added names them); in each, the classes
    whose bases lead to a test case (followed through the tree's modules, each name read as bound where it is used),
    their test methods, own and inherited."""

    def __init__(self, root: Path, tree: dict[str, str] | None = None) -> None:
        self.root, self.tree = Path(root), files(root) if tree is None else tree
        self.found: dict[str, str] = {}
        self.reading = ""  # the module being read, for the reason when reading fails
        for rel, value in self.tree.items():
            folder, _, name = rel.rpartition("/")
            if is_link(value) or value in (SPECIAL, EMPTY):
                continue
            if folder == "tests/added" and name.startswith("test_") and name.endswith(".py"):
                self.found["sia_added_" + name[:-3]] = rel
            elif re.fullmatch(r"test\w*\.py", name) and _in_packages(self.tree, folder):
                self.found[_module(rel)] = rel
        self._cache: dict = {}

    def _once(self, key, make, guard):
        if key not in self._cache:
            self._cache[key] = guard  # what a cycle reads
            self._cache[key] = make()
        return self._cache[key]

    def rel(self, name: str) -> str | None:
        path = name.replace(".", "/")
        return self.found.get(name) or next((r for r in (path + ".py", path + "/__init__.py")
                                             if not is_link(self.tree.get(r, LINK)) and self.tree[r] != SPECIAL), None)

    def module(self, name: str) -> ast.Module | None:
        def make():
            rel = self.rel(name)
            try:
                return ast.parse(_test_text(self.root, rel)) if rel else None
            except (SyntaxError, ValueError):
                return None
        return self._once(("module", name), make, None)

    def flat(self, name: str) -> list[tuple[ast.stmt, tuple]]:
        return self._once(("flat", name), lambda: list(_flat(self.module(name).body if self.module(name) else ())), [])

    def statements(self, name: str) -> list[ast.stmt]:
        return [s for s, _ in self.flat(name)]

    def under(self, name: str, node: ast.stmt) -> str:
        """The blocks a top-level statement of module name stands in ("" when it is at the top)."""
        return " > ".join(next((under for s, under in self.flat(name) if s is node), ()))

    def binders(self, name: str) -> dict[str, list[ast.stmt]]:
        """{top-level name: the statements that bind it, in order}."""
        def make():
            out: dict[str, list] = {}
            for s in self.statements(name):
                for n in _binds(s):
                    out.setdefault(n, []).append(s)
            return out
        return self._once(("binders", name), make, {})

    def bound(self, name: str, what: str, before: int | None = None) -> ast.stmt | None:
        """The statement that last binds what at module name's top (before line `before` when given)."""
        return next((s for s in reversed(self.binders(name).get(what, [])) if before is None or s.lineno < before), None)

    def imported(self, name: str) -> dict[str, str]:
        """{local name: what it stands for} for the names an import binds last; `import a.b` gives a.b too."""
        def make():
            out = {}
            for local, stmts in self.binders(name).items():
                if isinstance(stmts[-1], (ast.Import, ast.ImportFrom)) and (t := _import_target(stmts[-1], local)):
                    out[local] = t
            for s in self.statements(name):
                if isinstance(s, ast.Import):
                    out.update({a.name: a.name for a in s.names if not a.asname and "." in a.name})
            return out
        return self._once(("imported", name), make, {})

    def qualified(self, name: str, expr: ast.expr, before: int | None = None) -> str | None:
        """The dotted name expr stands for in module name, read as bound before line `before`; None for a builtin, an
        unknown name or anything not a dotted name."""
        d = _dotted(expr)
        if d is None:
            return None
        head, _, rest = d.partition(".")
        s = self.bound(name, head, before)
        if s is None:
            return None
        if isinstance(s, (ast.Import, ast.ImportFrom)):
            t = _import_target(s, head)
            return t and ".".join(x for x in (t, rest) if x)
        return f"{name}.{d}"

    def resolve(self, q: str | None, depth: int = 0):
        """What a dotted name stands for: the recorded name of one of CASE_ROOTS, (module, ClassDef) for a class of the
        tree, or None. A plain alias (TC = unittest.TestCase) is followed."""
        if q in CASE_ROOTS:
            return CASE_ROOTS[q]
        if not q or "." not in q or depth > 20:
            return None
        where, _, what = q.rpartition(".")
        if self.module(where) is None:
            return None
        s = self.bound(where, what)
        if isinstance(s, ast.ClassDef):
            return where, s
        if isinstance(s, (ast.Import, ast.ImportFrom)):
            return self.resolve(_import_target(s, what), depth + 1)
        if isinstance(s, ast.Assign) and len(s.targets) == 1 and isinstance(s.targets[0], ast.Name):
            return self.resolve(self.qualified(where, s.value, s.lineno), depth + 1)
        return None

    def classes(self, name: str) -> list[ast.ClassDef]:
        """The classes still bound at the end of the module."""
        return [stmts[-1] for stmts in self.binders(name).values() if isinstance(stmts[-1], ast.ClassDef)]

    def dropped(self, name: str) -> set[tuple[str, str]]:
        """(class, test name) a top-level `del C.test_x` or `C.test_x = ...` takes away."""
        return {(t.value.id, t.attr) for s in self.statements(name) for t in getattr(s, "targets", [getattr(s, "target", None)])
                if isinstance(t, ast.Attribute) and isinstance(t.value, ast.Name) and t.attr.startswith("test")}

    def patches(self, name: str) -> frozenset:
        """Top-level assignments to an attribute of unittest or of a class of the tree (unittest.TestCase.assertEqual
        = ...): they change what tests check."""
        def make():
            out = set()
            for s in self.statements(name):
                targets = (s.targets if isinstance(s, (ast.Assign, ast.Delete))
                           else [s.target] if isinstance(s, (ast.AugAssign, ast.AnnAssign)) else [])
                for t in targets:
                    while isinstance(t, ast.Subscript):
                        t = t.value
                    q = self.qualified(name, t.value, s.lineno) if isinstance(t, ast.Attribute) else None
                    if q and (q.split(".")[0] == "unittest" or isinstance(self.resolve(q), tuple)):
                        out.add("patch: " + _plain(s, strings=False))
            return frozenset(out)
        return self._once(("patches", name), make, frozenset())

    def words(self, name: str) -> frozenset:
        """The skip words a module knows: SKIP_NAMES, the names it imports that are skip words where they come from, a
        tree module's own skip words through the name the module is imported as, and its top-level functions and
        values whose definition names one."""
        def make():
            words = set()
            for local, t in self.imported(name).items():
                where, _, what = t.rpartition(".")
                if what in SKIP_NAMES and where.split(".")[0] == "unittest" \
                        or where and self.module(where) is not None and what in self.words(where):
                    words.add(local)
                if self.module(t) is not None:
                    words |= {f"{local}.{w}" for w in self.words(t) if "." not in w}
            defs = [(set(_binds(s)), *_refs(s)) for s in self.statements(name)
                    if not isinstance(s, (ast.Import, ast.ImportFrom, ast.ClassDef))]
            grew = True
            while grew:
                grew = False
                for bound, skips, names in defs:
                    if bound - words and (skips or names & words):
                        words |= bound
                        grew = True
            return frozenset(words)
        return self._once(("words", name), make, frozenset())

    def test_code(self, name: str) -> bool:
        """Whether module name is a module of the tree's tests (under tests/): its definitions are followed."""
        return (self.rel(name) or "").startswith("tests/")

    def uses(self, name: str, node: ast.AST) -> set[tuple[str, str]]:
        """The module-level names node uses, as (module, name): its own module's, and a test module's reached as m.f."""
        out = set()
        for n in ast.walk(node):
            if isinstance(n, ast.Name) and n.id in self.binders(name):
                out.add((name, n.id))
            elif isinstance(n, ast.Attribute) and (q := self.qualified(name, n)):
                where, _, what = q.rpartition(".")
                if where and self.test_code(where) and what in self.binders(where):
                    out.add((where, what))
        return out

    def meaning(self, name: str, what: str) -> tuple[str, frozenset]:
        """(the definition of a module-level name, the module-level names it uses). An import stands for what it
        imports (followed into the tree's test modules); a class for its name only."""
        def make():
            text, uses = [], set()
            for s in self.binders(name).get(what, []):
                if isinstance(s, (ast.Import, ast.ImportFrom)):
                    t = _import_target(s, what) or "?"
                    text.append(f"import {t}")
                    where, _, there = t.rpartition(".")
                    if where and self.test_code(where) and there in self.binders(where):
                        uses.add((where, there))
                elif isinstance(s, ast.ClassDef):
                    text.append(f"class {s.name}")
                else:
                    text.append(_plain(s))
                    uses |= self.uses(name, s)
            return "; ".join(text), frozenset(uses - {(name, what)})
        return self._once(("meaning", name, what), make, ("", frozenset()))

    def explain(self, name: str, node: ast.AST) -> str:
        """What the module-level names node uses stand for, followed through the definitions they use in turn (a name
        of node's own module is written bare, so the same text in a moved file reads the same)."""
        seen, todo, out = set(), list(self.uses(name, node)), []
        while todo and len(seen) < 200:
            key = todo.pop()
            if key in seen:
                continue
            seen.add(key)
            text, more = self.meaning(*key)
            out.append(f"{key[1] if key[0] == name else '.'.join(key)}: {text}")
            todo += more
        return "".join(f" [{t}]" for t in sorted(out))

    def skip_lines(self, nodes, words, path: tuple, name: str) -> set[str]:
        """The statements in nodes that name a skip word, each written with the headers of the blocks around it: a
        changed condition around a skip is a new mark, a change elsewhere in the block is not."""
        out = set()
        for node in nodes:
            if not _named(node, words):
                continue
            head, blocks = [], []
            for _, value in ast.iter_fields(node):
                if isinstance(value, list) and value and isinstance(value[0], (ast.stmt, ast.excepthandler, ast.match_case)):
                    blocks.append(value)
                elif value is not None:
                    head.append(value)
            if not blocks:
                out.add(_mark(path, _plain(node), self.explain(name, node)))
                continue
            here = type(node).__name__ + "(" + ", ".join(map(_plain, head)) + ")"
            heads = [x for v in head for x in (v if isinstance(v, list) else [v]) if isinstance(x, ast.AST)]
            if any(_named(x, words) for x in heads):
                out.add(_mark(path, here, "".join(self.explain(name, x) for x in heads)))
            for block in blocks:
                out |= self.skip_lines(block, words, (*path, here), name)
        return out

    def module_marks(self, name: str) -> frozenset:
        """The skip marks at the top of a module and of the packages above it (they reach every test below). A
        definition counts where it is used, unless unittest itself calls it (setUpModule, load_tests)."""
        def make():
            out, parts = set(), name.split(".")
            for here in (".".join(parts[:i]) for i in range(1, len(parts) + 1)):
                tree, words = self.module(here), self.words(here) | {"setattr", "delattr"}
                for s in tree.body if tree else ():
                    bound = _binds(s)
                    out |= {f"{here}: binds load_tests" for n in bound if n == "load_tests"}
                    if isinstance(s, (ast.Import, ast.ImportFrom, ast.ClassDef)) or bound and not set(bound) & set(_UNITTEST_CALLS):
                        continue
                    out |= self.skip_lines([s], words, (here,), here)
            return frozenset(out)
        return self._once(("marks", name), make, frozenset())

    def case(self, name: str, node: ast.ClassDef) -> _Case:
        """What the class is as a test case. Bases are read as bound where the class stands, last to first, so an
        earlier base wins as in the method resolution order."""
        def make():
            is_case, methods, marks, helpers = False, {}, set(self.module_marks(name)), {}
            decorators, bases, machinery = [], [], set(self.patches(name))
            for base in reversed(node.bases):
                found = self.resolve(self.qualified(name, base, node.lineno))
                if isinstance(found, str):
                    is_case, bases = True, [found, *bases]
                elif found:
                    c = self.case(*found)
                    is_case, marks, machinery = is_case or c.is_case, marks | c.marks, machinery | c.machinery
                    methods.update(c.methods)
                    helpers.update(c.helpers)
                    decorators = [*c.decorators, *decorators]
                    bases = [f"{found[0]}.{found[1].name}", *c.bases, *bases]
                else:
                    bases = ["?" + _plain(base), *bases]  # not a class of the tree nor a test case: object, a builtin
            here, words = f"{name}.{node.name}", self.words(name)
            decorators += [_plain(d) + self.explain(name, d) for d in node.decorator_list]
            marks |= {_mark((here,), f"@{_plain(d)}", self.explain(name, d)) for d in node.decorator_list if _named(d, words)}
            rest = []
            for s in node.body:
                if isinstance(s, (ast.FunctionDef, ast.AsyncFunctionDef)) and s.name.startswith("test"):
                    methods[s.name] = (name, node.name, s)
                    continue
                rest.append(s)
                for n in _binds(s):
                    helpers[n] = s
                    if n.startswith("test"):
                        methods[n] = (name, node.name, None)
                    if _CHECKS.match(n) or n in MACHINERY:
                        machinery.add(f"{node.name}.{n}: " + _plain(s, strings=False))
            marks |= self.skip_lines(rest, words, (here,), name)
            return _Case(is_case, methods, frozenset(marks), tuple(decorators), tuple(bases), frozenset(machinery), helpers)
        return self._once(("case", name, node.name, node.lineno), make, _Case(False, {}, frozenset(), (), (), frozenset(), {}))

    def helpers(self, c: _Case, fn: ast.AST) -> frozenset:
        """The fixtures and the other methods of its classes a test calls on self, and those they call, as source."""
        todo, seen = [*FIXTURES, *_on_self(fn)], set()
        while todo:
            n = todo.pop()
            if n not in seen and n in c.helpers:
                seen.add(n)
                todo += _on_self(c.helpers[n])
        return frozenset(self._once(("plain", id(c.helpers[n]), n), lambda n=n: f"{n}: {_plain(c.helpers[n])}", "")
                         for n in seen)

    def inventory(self) -> dict[str, FoundTest]:
        out: dict[str, FoundTest] = {}

        def add(name: str, node: ast.ClassDef, via: str = "") -> None:
            c = self.case(name, node)
            dropped = self.dropped(name)
            for test, (where, cls, fn) in c.methods.items() if c.is_case else ():
                if fn is None or (node.name, test) in dropped:
                    continue
                words, at = self.words(where), (f"{where}.{cls}.{test}",)
                own = {_mark(at, f"@{_plain(d)}", self.explain(where, d)) for d in fn.decorator_list if _named(d, words)}
                own |= self.skip_lines(fn.body, words, at, where)
                under = " > ".join(x for x in (via, self.under(name, node)) if x)  # where it is defined, and imported
                around = (under, c.decorators, tuple("." + b[len(name) + 1:] if b.startswith(name + ".") else b for b in c.bases),
                          self.helpers(c, fn))
                out[f"{name}.{node.name}.{test}"] = FoundTest(
                    self.rel(name) or name, _empty(fn, words), frozenset(c.marks | own),
                    (*c.decorators, *(_plain(d) + self.explain(where, d) for d in fn.decorator_list)), c.bases,
                    c.machinery, _asserts(fn), under, fn, around)
        for name in sorted(self.found):
            self.reading = self.found[name]
            for node in self.classes(name):
                add(name, node)
            for local, t in self.imported(name).items():  # a test case imported from a module discovery does not load still runs
                found = self.resolve(t)
                if isinstance(found, tuple) and found[0] not in self.found:
                    add(*found, self.under(name, self.binders(name)[local][-1]) if local in self.binders(name) else "")
        return out


def test_inventory(root: Path) -> dict[str, FoundTest]:
    """Every test bin/test would collect in the tree, by unittest id. Reads files and parses them; runs no code."""
    return _Tests(root).inventory()


def _weaker(was: FoundTest, now: FoundTest) -> str:
    """What makes now check less than was, in words; empty if nothing."""
    why = [what for what, changed in (
        ("decorators changed", now.decorators != was.decorators),
        ("its classes' bases changed", now.bases != was.bases),
        ("assertion helpers or run machinery changed", now.machinery != was.machinery),
        (f"assertions {was.asserts} -> {now.asserts}", now.asserts < was.asserts)) if changed]
    return ", ".join(why)


def _moved(was: FoundTest, now: FoundTest) -> str:
    """Why now, the same def as was under another id, is not simply was renamed (empty: it is). Kept means: found by
    the same discovery, its class defined the same way with the same bases, decorators, fixtures and the methods the
    test calls on self, no new skip mark, not emptied, the same assertion helpers."""
    added = (was.file.startswith("tests/added/"), now.file.startswith("tests/added/"))
    why = [what for what, changed in (
        ("another discovery, tests/added/ runs only with bin/test --added", added[0] != added[1]),
        ("its class is defined under another condition", was.around[:1] != now.around[:1]),
        ("its class's decorators or bases differ", was.around[1:3] != now.around[1:3]),
        ("the fixtures or methods it calls on self differ", was.around[3:] != now.around[3:]),
        ("it skips, is emptied or its assertion helpers differ",
         now.empty != was.empty or now.machinery != was.machinery
         or not {_unplaced(m) for m in now.marks} <= {_unplaced(m) for m in was.marks})) if changed]
    return ", ".join(why)


_COMPARED: dict = {}  # {(base's files, candidate's files): TestsCompared}: a Run compares one pair twice (_verify, summary)


def compare_tests(base: Path, candidate: Path) -> TestsCompared:
    """The tests the running Kernel has that would check nothing, or less, on the candidate. Read from the two trees;
    runs no code. Fails closed: anything that goes wrong while reading either tree gives error, never an exception.
    The same two trees (every file's content the same) are compared once; later calls get that result."""
    try:
        trees = files(base), files(candidate)
        key = tuple(hashlib.sha256(repr(sorted(t.items())).encode()).hexdigest() for t in trees)
    except Exception as e:  # noqa: BLE001
        return TestsCompared(error=f"the two trees could not be listed: {type(e).__name__}")
    if key not in _COMPARED:
        if len(_COMPARED) >= 8:
            _COMPARED.clear()
        _COMPARED[key] = _compare_trees(base, candidate, trees)
    return _COMPARED[key]


def _compare_trees(base: Path, candidate: Path, trees: tuple) -> TestsCompared:
    found = {}
    for which, root, tree in (("the running Kernel", base, trees[0]), ("the candidate", candidate, trees[1])):
        reader = None
        try:
            reader = _Tests(root, tree)
            found[which] = reader, reader.inventory()
        except Exception as e:  # noqa: BLE001 - a deep nesting, a strange file: whatever it is, a person looks
            at = f" (reading {show(reader.reading)})" if reader is not None and reader.reading else ""
            return TestsCompared(error=f"the tests of {which} could not be listed{at}: {type(e).__name__}")
    (_, old), (cand, new) = found["the running Kernel"], found["the candidate"]
    try:
        return _compare(old, new, cand)
    except Exception as e:  # noqa: BLE001
        return TestsCompared(error=f"the two lists of tests could not be compared: {type(e).__name__}")


def _compare(old: dict[str, FoundTest], new: dict[str, FoundTest], cand: "_Tests") -> TestsCompared:
    lost, weakened = [], []
    for test, was in sorted(old.items()):
        now = new.get(test)
        if now is None or now.under != was.under:  # under if False: / if TYPE_CHECKING: unittest finds nothing
            lost.append((test, GONE))
        elif now.marks - was.marks:
            lost.append((test, SKIPPED))
        elif now.empty and not was.empty:
            lost.append((test, EMPTIED))
        elif why := _weaker(was, now):
            weakened.append((test, why))
    fresh, renamed, moved = {}, {}, {}  # fresh: {body: new ids}, each id taken once
    for t in sorted(set(new) - set(old)):
        fresh.setdefault(_body(new[t].fn), []).append(t)
    for test, how in lost:
        if how == GONE and test not in new and (same := fresh.get(_body(old[test].fn))):
            to = next((t for t in same if not _moved(old[test], new[t])), same[0])  # a plain rename first
            same.remove(to)
            if why := _moved(old[test], new[to]):
                moved[test] = to
                weakened.append((test, f"moved to {to}: {why}"))
            else:
                renamed[test] = to
    lost = [x for x in lost if x[0] not in renamed and x[0] not in moved]
    weakened.sort()
    # A whole file or package lost at once is named once, with its count: one line, not a line per test.
    gone, every = {}, Counter(f.file for f in old.values())
    for test, how in lost:
        if how == GONE:
            gone.setdefault(old[test].file, []).append(test)
    groups: dict[tuple[str, bool], list[str]] = {}
    for rel, ids in sorted(gone.items()):
        if len(ids) != every[rel]:
            continue
        folder = rel.rpartition("/")[0]
        parts = folder.split("/") if folder and folder != "tests/added" else []
        inits = ["/".join(parts[:i + 1]) + "/__init__.py" for i in range(len(parts))]
        key = next(((p, True) for p in (*inits, rel) if p not in cand.tree), (rel, False))
        groups.setdefault(key, []).extend(ids)
    return TestsCompared(tuple(lost), tuple(weakened), tuple(sorted(renamed.items())),
                         tuple((p, removed, tuple(ids)) for (p, removed), ids in sorted(groups.items())))


def _some(entries: list[str]) -> str:
    return ", ".join(entries[:SHOWN]) + (f", ... and {len(entries) - SHOWN:,} more" if len(entries) > SHOWN else "")


def _tests(n: int) -> str:
    return f"{n:,} test{'' if n == 1 else 's'}"


def tests_text(c: TestsCompared) -> list[str]:
    """The lines that open the approver's summary when the candidate loses or weakens tests (empty when it keeps
    them all and renames none). At most SHOWN entries a line, so a huge loss stays a few lines."""
    stop = ("**The automatic approval does not let this through**: approve only if you mean it.")
    if c.error:
        return [f"**Tests kept: could not be determined** - {c.error}.", "",
                "The Kernel could not list the tests of both trees (it reads them, it runs none of them). " + stop, ""]
    out, grouped = [], {t for _, _, ids in c.groups for t in ids}
    if c.lost:
        entries = [f"`{show(p)}` " + (f"removed: {_tests(len(ids))} no longer collected" if removed
                                      else f"still there: {_tests(len(ids))} in it no longer collected")
                   for p, removed, ids in c.groups]
        entries += [f"`{show(t)}` ({how})" for t, how in c.lost if t not in grouped]
        out.append(f"**{_tests(len(c.lost))} removed:** " + _some(entries))
    if c.weakened:
        out.append(f"**{_tests(len(c.weakened))} weakened:** " + _some([f"`{show(t)}` ({why})" for t, why in c.weakened]))
    if out:
        out += ["", "The running Kernel has these tests; on the candidate they would check nothing, or less (the Kernel read "
                    "both trees, no code ran). " + stop, ""]
    if c.renamed:
        out += [f"{_tests(len(c.renamed))} renamed (the same test under a new name, kept): "
                + _some([f"`{show(a)}` renamed to `{show(b)}`" for a, b in c.renamed]), ""]
    return out


def files(root: Path) -> dict[str, str]:
    """Each file under root: {relative path: sha256}. A symlink (to a file or a directory) is recorded as LINK plus its target, not followed
    (tell it with is_link). An empty directory is recorded as {path/: EMPTY}. ownership.NOISE (caches, git metadata, an instance's work notes) is left out."""
    root = Path(root)
    out: dict[str, str] = {}
    for here, dirs, names in os.walk(root, followlinks=False):
        rel_dir = Path(here).relative_to(root)
        keep = []
        for d in sorted(dirs):
            if _noise(d):
                continue
            if (Path(here) / d).is_symlink():
                out[(rel_dir / d).as_posix()] = _link(Path(here) / d)
            else:
                keep.append(d)
        linked = len(dirs) - len([d for d in dirs if _noise(d)]) - len(keep)
        dirs[:] = keep
        if not keep and not linked and all(_noise(n) for n in names) and Path(here) != root:
            out[rel_dir.as_posix() + "/"] = EMPTY
        for name in sorted(names):
            if _noise(name):
                continue
            p = Path(here) / name
            rel = (rel_dir / name).as_posix()
            if p.is_symlink():
                out[rel] = _link(p)
            elif not stat.S_ISREG(p.lstat().st_mode):
                out[rel] = SPECIAL
            else:  # the executable bit is content too: changing only the mode, not one character, is still a change
                out[rel] = _digest(p) + (EXECUTABLE if p.stat().st_mode & 0o111 else "")
    return out


def _digest(p: Path) -> str:
    """sha256 of a regular file, read in pieces and never through a link: a huge file costs time, not memory."""
    h = hashlib.sha256()
    with open(p, "rb", opener=lambda path, flags: os.open(path, flags | os.O_NOFOLLOW | os.O_NONBLOCK)) as f:
        for piece in iter(lambda: f.read(1 << 20), b""):
            h.update(piece)
    return h.hexdigest()


def _link(p: Path) -> str:
    """How a link is recorded: LINK plus its target (surrogateescape: a target with bytes that do not decode does not raise)."""
    return LINK + ":" + os.fsdecode(os.readlink(p))


def is_link(value) -> bool:
    return isinstance(value, str) and (value == LINK or value.startswith(LINK + ":"))


def _noise(name: str) -> bool:
    return any(fnmatch.fnmatch(name, pat) for pat in ownership.NOISE)


NOT_YET = "this kind is not yet wired into the core tier"


def verdict(rel: str, in_base: bool, rules: Rules, core: bool = False, scope_all: bool = False) -> str:
    """Whether the path rel may be touched. Empty if yes, else the reason. in_base: whether the baseline has it (change, delete) or not (create).
    core: whether the core tier is on (Kernel config kernel_line.core_tier). When on, existing files in the "other core" kind of the core list may change
    (so the whole candidate must pass one more core review, kernel_flow). The gate, credentials and guard kinds are still refused."""
    kind = rules.kind_of(rel)
    if scope_all:  # scope all (kernel_line.scope: all, the user's choice): any Kernel file may change; only "the way back" is left to the decision maker
        if not ownership.is_kernel(rel):
            return "belongs to SIA's own part: a Run goes through either the Kernel Line or the SIA Line; one candidate cannot mix the two"
        if matches_any(rules.way_back, rel):
            return WAY_BACK_WHY
        return ""
    if kind and core:
        if kind != "core":
            return (f"in the \"{KIND_PLAIN[kind]}\" kind of the core list: {NOT_YET} (it needs its own extra protection, not built yet, see ADR-0023), "
                    "so it cannot change through the Kernel Line now")
        if not in_base:
            return "no new file may be created where the core list governs (the core tier only allows changing existing core files)"
        return WAY_BACK_WHY if matches_any(rules.way_back, rel) else ""
    if kind:
        return ("in the core list: the core tier is off, so it cannot change through the Kernel Line now (the core tier needs one more independent review; "
                "turning it on widens permissions, and a person does it in the Kernel config with kernel_line.core_tier, see ADR-0023)")
    if not ownership.is_kernel(rel):
        return "belongs to SIA's own part: a Run goes through either the Kernel Line or the SIA Line; one candidate cannot mix the two"
    if in_base:
        if matches_any(rules.pinned, rel):
            return "is an existing test, fixture or fake and must stay byte for byte the same (only new test files may be added)"
        if rules.editable(rel):
            return ""
        return ("not in what the Kernel Line may change (it may only change existing files in " + ", ".join(rules.allow_roots + rules.allow_edit)
                + " that are not in the core list)")
    if matches_any(rules.allow_new, rel):
        return ""
    return ("not in the Kernel Line's list of files that may be created (now only " + ", ".join(rules.allow_new)
            + "; how to write tests: tests/added/README.md)")


def touched_core(base: Path, candidate: Path, rules: Rules) -> list[str]:
    """Which paths on the core list the candidate touched (changed, deleted, created). With any one, the whole candidate is core tier."""
    old, new = files(base), files(candidate)
    return sorted(rel for rel in set(old) | set(new) if old.get(rel) != new.get(rel) and rules.kind_of(rel))


def beyond_open(base: Path, candidate: Path, rules: Rules) -> list[tuple[str, str]]:
    """Paths in the candidate that the open tier refuses and only scope all accepts: [(path, kind)]. Kinds: gate / credentials / guard / core
    (the four kinds of the core list), tests (existing tests, fixtures, fakes, or new tests outside tests/added/), other (other Kernel files)."""
    old, new = files(base), files(candidate)
    out = []
    for rel in sorted(r for r in set(old) | set(new) if old.get(r) != new.get(r)):
        if not ownership.is_kernel(rel) or (rel in new and not verdict(rel, rel in old, rules)):
            continue
        out.append((rel, rules.kind_of(rel) or ("tests" if matches_any(rules.pinned, rel) else "other")))
    return out


def gate(base: Path, candidate: Path, rules: Rules | None = None, core: bool = False, scope_all: bool = False) -> list[str]:
    """The static gate. Returns an empty list on a pass, else the problems in plain words, one per item.
    scope_all: scope all (Kernel config kernel_line.scope: all). Only two path rules are left: it is a Kernel file, and it is not in WAY_BACK.
    Existing tests may change, files may be deleted or created. Invisible characters, layout that hides things and size
    limits are still checked; the shape check is not (the approver reads the whole diff).

    base: the full file tree of the running Kernel (its stored copy); candidate: the candidate's full file tree.
    rules: if not given, base's own lists are read (load_rules). The candidate's lists are never read."""
    base, candidate = Path(base), Path(candidate)
    if rules is None:
        try:
            rules = load_rules(base)
        except RulesError as e:
            return [f"cannot gate it, so it is not let through: {e}"]
    old, new = files(base), files(candidate)
    problems: list[str] = []
    changed = sorted(rel for rel in set(old) | set(new) if old.get(rel) != new.get(rel))
    if len(changed) > MAX_CHANGED_FILES:
        problems.append(f"too many changed files in one change ({len(changed)}, limit {MAX_CHANGED_FILES}): split it into several")
    for rel in changed:
        if not PLAIN_PATH.fullmatch(rel):
            problems.append(f"{show(rel)}: a file name may only use letters, digits and . _ / - @ +")
            continue
        if is_link(new.get(rel)):
            problems.append(f"{rel}: is a symlink; the Kernel Line takes no links"
                            + (" (the baseline has this link too, but its target changed)" if is_link(old.get(rel)) else ""))
            continue
        if new.get(rel) == EMPTY:
            problems.append(f"{rel.rstrip('/')}: is an empty directory (or only caches in it); the Kernel Line takes no empty directories")
            continue
        if old.get(rel) == EMPTY and (candidate / rel).is_dir():
            continue  # a directory that was empty now has content: judge each file in it on its own
        if new.get(rel) == SPECIAL:
            problems.append(f"{rel}: is not a regular file (a pipe, a socket or the like); the Kernel Line does not take it")
            continue
        why = verdict(rel, rel in old, rules, core, scope_all)
        if why:
            problems.append(f"{'deleted' if rel not in new else 'changed' if rel in old else 'created'} {rel}: {why}")
        elif rel not in new:
            if not scope_all:
                problems.append(f"deleted {rel}: the Kernel Line does not allow deleting files")
        else:
            problems += _content_problems(rel, base / rel if rel in old else None, candidate / rel,
                                          in_core=bool(rules.kind_of(rel)) or (scope_all and rel in old), scope_all=scope_all)
    if not problems:  # the approver must read the whole diff: too much to read is refused, not cut
        in_core = tuple(touched_core(base, candidate, rules)) if core and not scope_all else ()
        rows, cap = review_rows(base, candidate, in_core, scope_all), review_cap(in_core, scope_all)
        if read_rows(rows) > cap:
            problems.append(f"the change is too big for a person to read: {read_rows(rows)} lines for the approver (a line wider than "
                            f"{SHOWN_ROW} columns counts once per {SHOWN_ROW}), limit {cap}. Split it into several")
        # Length is counted as shown to a person (< and & expand, invisible characters show as \\x..). What cannot show
        # in full is not offered for approval, and not cut.
        long = wide_lines(rows)
        if long:
            spots = [s if len(s) <= 120 else s[:120] + "…" for s in dict.fromkeys(where for where, _ in long)]
            problems.append(f"{len(spots)} lines are too long (wider than {MAX_REVIEW_LINE_CHARS} columns as shown, a Chinese character counts 2); "
                            "what cannot show in full is not offered for approval: "
                            + ", ".join(spots[:5]) + (f" and more, {len(spots)} lines in all" if len(spots) > 5 else "")
                            + " (the first one is: " + clean(long[0][1][:60], False) + "...)")
    return problems


# Letters, marks and signs by category, yet drawn as nothing: the grapheme joiner, Hangul fillers, two Khmer vowels, variation selectors, the Braille blank.
_NO_INK = re.compile("[\\u034f\\u115f\\u1160\\u17b4\\u17b5\\u180b-\\u180f\\u2800\\u3164\\ufe00-\\ufe0f\\uffa0\\U000e0100-\\U000e01ef]")


def _unseen(c: str) -> bool:
    """Characters a person cannot see or tell apart, or that change display order: control characters, format characters (zero width, direction, BOM),
    line separators, spaces other than the plain space, and those drawn as nothing. Newline and tab do not count."""
    return c not in "\n\t " and (unicodedata.category(c) in ("Cc", "Cf", "Zs", "Zl", "Zp", "Cs", "Co", "Cn") or bool(_NO_INK.match(c)))


def visible(text: str) -> str:
    """The text with its invisible characters not dropped but written in a visible form (\\x1b, \\u202e, \\r). Newlines and tabs stay."""
    out = []
    for c in str(text):
        if c == "\r":
            out.append("\\r")
        elif _unseen(c):
            out.append(f"\\x{ord(c):02x}" if ord(c) < 256 else f"\\u{ord(c):04x}" if ord(c) < 65536 else f"\\U{ord(c):08x}")
        else:
            out.append(c)
    return "".join(out)


def clean(text: str, tabs_and_newlines: bool = True) -> str:
    """Text an instance wrote passes here before it goes where a person reads it (summary, PR, refusal reason). Invisible characters are written in a
    visible form (visible). & and < are escaped (so HTML and comment markers do nothing). Newlines and tabs may stay."""
    text = visible(text)
    if not tabs_and_newlines:
        text = " ".join(text.split())
    return text.replace("&", "&amp;").replace("<", "&lt;")


_CODING = re.compile(rb"^[ \t\f]*#.*?coding[:=][ \t]*([-\w.]+)")


def _decoding_problem(rel: str, data: bytes) -> str:
    """When Python imports a file it honours a BOM and an encoding declaration in the first two lines. The gate and the diff for a person read UTF-8.
    If the two read different code, both the gate and the reading are wasted. So: no BOM, no encoding declaration (not even utf-8),
    and it must be UTF-8. Last, it is parsed again the way Python imports it (from bytes), and must match the parse of the UTF-8 text."""
    if data.startswith(codecs.BOM_UTF8) or data.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        return f"{rel}: the file starts with a BOM (an encoding mark); refused"
    if any(_CODING.match(line) for line in re.split(rb"\r\n|\r|\n|\x0c", data)[:3]):
        return f"{rel}: the file starts with a source encoding declaration (coding:); refused: Python reads it that way, which is not what a person is shown"
    try:
        found = tokenize.detect_encoding(io.BytesIO(data).readline)[0]
    except SyntaxError as e:
        return f"{rel}: the source encoding cannot be told ({e})"
    if found != "utf-8":
        return f"{rel}: the source encoding is not UTF-8 (it is {found}); refused"
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        return f"{rel}: not a UTF-8 text file"
    try:
        same = ast.dump(ast.parse(data)) == ast.dump(ast.parse(text))
    except (SyntaxError, ValueError):
        return ""  # source that cannot be read gets its own report later
    return "" if same else f"{rel}: read the way Python imports it (honouring the encoding declaration) and read as UTF-8 give different code; refused"


def width(text: str) -> int:
    """How many columns a line takes on screen: wide characters such as Chinese take two. Characters whose width depends
    on the font (curly quotes, dashes, ellipses,
    Unicode's Ambiguous) also count two, to be safe. Line length is measured this way, not in characters."""
    return sum(2 if unicodedata.east_asian_width(c) in "WFA" else 1 for c in text)


def _codepoint(c: str) -> str:
    return f"U+{ord(c):04X}"


_LITERAL_TOKENS = tuple(getattr(tokenize, name) for name in ("STRING", "COMMENT", "FSTRING_MIDDLE", "TSTRING_MIDDLE")
                        if hasattr(tokenize, name))


def _new_lines(old_text: str, new_text: str) -> set[int]:
    """The lines of new_text written this time (numbered from 1): compared line by line with old_text, changed and
    inserted lines count; moved lines count as new too."""
    import difflib
    matcher = difflib.SequenceMatcher(None, old_text.split("\n"), new_text.split("\n"), autojunk=False)
    return {n + 1 for tag, _, _, j1, j2 in matcher.get_opcodes() if tag in ("replace", "insert") for n in range(j1, j2)}


def _visibility_problems(rel: str, text: str, was: str | None = None) -> list[str]:
    """Code a person reads must hold nothing they cannot read:
    - no non-ASCII characters outside strings and comments (a look-alike foreign letter as a name cannot be told apart);
    - no invisible characters anywhere (zero width, direction, control characters, carriage return, odd spaces).
      Visible text such as Chinese is fine in strings and comments.
    was not None (only core files are called this way): only lines written this time are checked. Existing core files
    already hold characters outside the allowlist (arrows, brackets),
    and checking them whole would block every edit. Open-tier files are still checked whole."""
    out = []
    fresh = None if was is None else _new_lines(was, text)
    for n, line in enumerate(text.split("\n"), 1):
        if fresh is not None and n not in fresh:
            continue
        bad = sorted({c for c in line if not _allowed(c)})
        if bad:
            out.append(f"{rel}:{n} has characters outside the allowed set ({', '.join(_codepoint(c) for c in bad[:5])}): only ASCII, Chinese characters "
                       "and common Chinese punctuation are allowed; invisible and look-alike characters are refused in strings and comments too")
    if not rel.endswith(".py"):  # not source: there is no "outside strings and comments", only the check above
        return out[:10]
    try:
        for tok in tokenize.generate_tokens(io.StringIO(text).readline):
            if fresh is not None and not (set(range(tok.start[0], tok.end[0] + 1)) & fresh):
                continue
            if tok.type not in _LITERAL_TOKENS and not tok.string.isascii():
                out.append(f"{rel}:{tok.start[0]} has non-ASCII characters outside strings and comments ({clean(tok.string[:30])}): "
                           "names and operators must be ASCII; a person cannot tell look-alike foreign letters apart")
    except (tokenize.TokenError, SyntaxError, IndentationError) as e:
        out.append(f"{rel}: the source cannot be split into tokens ({e.__class__.__name__}), so its characters cannot be checked")
    return out[:10]


def review_cap(in_core: tuple[str, ...], scope_all: bool) -> int:
    return MAX_CORE_REVIEW_LINES if in_core or scope_all else MAX_REVIEW_LINES


def review_lines(base: Path, candidate: Path, in_core: tuple[str, ...] = (), scope_all: bool = False) -> list[str]:
    """The diff for the approver, one line per row (not cleaned): a changed file gets its line diff, with CONTEXT unchanged
    lines on each side of a change, and a new file its full text. So every line that changed is there, and a file's length
    does not count against the change.
    The Kernel works it out from the two trees itself and does not take the instance's word. A file that cannot be read as text gets one line.
    A changed .py file also gets the Kernel's own list of what changed in it (_listed).
    in_core: the core files touched in the core tier (touched_core). They also get each changed definition in full before
    and after, with CORE_CONTEXT lines around each change in the diff (_core_rows)."""
    return [line for _, line, _ in review_rows(base, candidate, in_core, scope_all)]


def read_rows(rows: list[tuple[int, str, str]]) -> int:
    """How many lines of review_rows a person reads: a row counts once per SHOWN_ROW columns as shown, at least once."""
    return sum(-(-max(1, width(clean(line))) // SHOWN_ROW) for _, line, _ in rows)


def wide_lines(rows: list[tuple[int, str, str]]) -> list[tuple[str, str]]:
    """(where, row) for each of review_rows whose content displays wider than MAX_REVIEW_LINE_CHARS.
    The prefix (one column for a diff sign, a few for a line number) is not content. Only the candidate's rows
    can be here, where being its file:line (or the path, for a file's header): the Kernel folds its own rows (_fit)."""
    return [(where, line) for prefix, line, where in rows if width(clean(line)) - prefix > MAX_REVIEW_LINE_CHARS]


CONTINUED = "\u21b3 "  # starts each continuation row of a Kernel row; outside _allowed, so no candidate line holds it
_WORDS = re.compile(r"[!-~]+| +|.", re.S)


def _fit(line: str) -> list[str]:
    """A row the Kernel writes itself (a header, a list, a shape-check note), folded into rows that each display
    within MAX_REVIEW_LINE_CHARS. A fold falls before a space, a run of ASCII (a name, a path) or a non-ASCII
    character that no longer fits; a run is cut only when it alone is wider than a row. Nothing is dropped or added:
    the rows joined, with CONTINUED taken off the front of each continuation row, are line exactly. CONTINUED is
    a mark no row of the candidate's starts with (those start with a diff sign or a line number). Linear in line."""
    rows, row, used, mark = [], "", 0, width(CONTINUED)
    for word in _WORDS.findall(line):
        wide = width(clean(word))
        if used + wide > MAX_REVIEW_LINE_CHARS and row not in ("", CONTINUED):
            rows.append(row)
            row, used = CONTINUED, mark
        while used + wide > MAX_REVIEW_LINE_CHARS:
            cut = taken = 0
            for c in word:
                w = width(clean(c))
                if cut and used + taken + w > MAX_REVIEW_LINE_CHARS:
                    break
                cut, taken = cut + 1, taken + w
            rows.append(row + word[:cut])
            row, used, word, wide = CONTINUED, mark, word[cut:], wide - taken
        row, used = row + word, used + wide
    return rows + [row] if row not in ("", CONTINUED) or not rows else rows


def units(text: str) -> list[tuple[str, int, int, str]] | None:
    """Split source into units: (name, first line, last line, text). Each top-level statement is one unit. A class is split one level more:
    each member is a unit (named `Class.member`), and the class line itself (bases, decorators) is a unit too (named after the class).
    A statement with no name (a bare call, if, for...) has an empty name. Returns None if it cannot be read."""
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError):
        return None
    lines = text.split("\n")

    def one(stmt: ast.stmt, prefix: str = "") -> tuple[str, int, int, str]:
        first = min([stmt.lineno] + [d.lineno for d in getattr(stmt, "decorator_list", [])])
        names = sorted({n for node in ([stmt] if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
                                       else ast.walk(stmt)) for n in _bound_names(node)}
                       if not isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
                       else {stmt.name})
        if isinstance(stmt, (ast.Import, ast.ImportFrom)):
            names = ["import " + ", ".join(a.name + (f" as {a.asname}" if a.asname else "") for a in stmt.names)
                     + (f" (from {'.' * stmt.level}{stmt.module or ''})" if isinstance(stmt, ast.ImportFrom) else "")]
        return prefix + ", ".join(names), first, stmt.end_lineno, "\n".join(lines[first - 1:stmt.end_lineno])

    out = []
    for stmt in tree.body:
        if isinstance(stmt, ast.ClassDef) and stmt.body:
            first = min([stmt.lineno] + [d.lineno for d in stmt.decorator_list])
            head_end = min([b.lineno] + [d.lineno for d in getattr(b, "decorator_list", [])] for b in stmt.body[:1])[0] - 1
            head_end = max(head_end, first)
            out.append((stmt.name, first, head_end, "\n".join(lines[first - 1:head_end])))
            out += [one(member, stmt.name + ".") for member in stmt.body]
        else:
            out.append(one(stmt))
    return out


def changed_units(was: str, now: str) -> tuple[list, list, list] | None:
    """(changed, added, removed). changed: [(name, unit before, unit after)]; added and removed: [the unit].
    Each is an item of units. Same name and different text is a change; a unit with no name is known by its text. Returns None if it cannot be read."""
    old, new = units(was), units(now)
    if old is None or new is None:
        return None
    left = Counter(u[3] for u in old)
    fresh = []
    for u in new:
        if left[u[3]] > 0:
            left[u[3]] -= 1
        else:
            fresh.append(u)
    kept = Counter(u[3] for u in new)
    gone = []
    for u in old:
        if kept[u[3]] > 0:
            kept[u[3]] -= 1
        else:
            gone.append(u)
    changed, added = [], []
    for u in fresh:
        before = next((g for g in gone if g[0] and g[0] == u[0]), None)
        if before is not None:
            gone.remove(before)
            changed.append((u[0], before, u))
        else:
            added.append(u)
    return changed, added, gone


def shape_notes(rel: str, was: str, now: str) -> list[str]:
    """What the shape check sees in one core file (new imports, dangerous names, new attribute names...). The core tier does not refuse for them;
    they are listed as they are for the core review and the approver. Returns an empty list if it cannot be read (gate has refused such a file already)."""
    try:
        return _growth(rel, _marks(ast.parse(was)), _marks(ast.parse(now)))
    except (SyntaxError, ValueError):
        return []


def _at(rel: str, n: int, before: bool = False) -> str:
    """Where a row of the candidate's text is: file:line, in the file as changed (or as it was, for a removed line)."""
    return f"{show(rel)}:{n}" + (" (before)" if before else "")


def _numbered(u: tuple[str, int, int, str], rel: str, before: bool = False) -> list[tuple[int, str, str]]:
    rows = []
    for n, line in enumerate(u[3].split("\n"), u[1]):
        number = f"{n:4d}| "
        rows.append((len(number), number + line, _at(rel, n, before)))
    return rows


def _core_rows(rel: str, was: str, now: str) -> list[tuple[int, str, str]]:
    """What the approver reads after the diff for one changed core file. Rows look as in review_rows."""
    name = show(rel)
    if not rel.endswith(".py"):
        rows = [(0, f"=== full text after the change: {name} (with line numbers) ===", "")]
        # The line length cap only covers lines written this time: such files (policy, skills, decision records)
        # already have wide lines the candidate did not hide
        fresh = _new_lines(was, now)
        return rows + [(p if n in fresh else 10 ** 6, row, where)
                       for n, (p, row, where) in enumerate(_numbered(("", 1, 0, now), rel), 1)]
    rows, found = _listed(rel, was, now), changed_units(was, now)
    if found is None:
        return rows
    changed, added, gone = found
    for cname, before, after in changed:
        rows.append((0, f"--- {cname} in {name}: before (lines {before[1]} to {before[2]}) ---", ""))
        rows += _numbered(before, rel, before=True)
        rows.append((0, f"--- {cname} in {name}: after (lines {after[1]} to {after[2]}) ---", ""))
        rows += _numbered(after, rel)
    for u in added:
        rows.append((0, f"--- {_label(u)} added in {name} (lines {u[1]} to {u[2]}) ---", ""))
        rows += _numbered(u, rel)
    for u in gone:
        rows.append((0, f"--- {_label(u)} removed from {name} (lines {u[1]} to {u[2]} before) ---", ""))
        rows += _numbered(u, rel, before=True)
    return rows


def _label(u) -> str:
    return u[0] or f"(a statement with no name, line {u[1]})"


def _in_a_string(text: str) -> set[int]:
    """The lines of a .py file (numbered from 1) that begin inside a string: what stands there is text, not code."""
    lines: set[int] = set()
    opened: list[int] = []
    try:
        for tok in tokenize.generate_tokens(io.StringIO(text).readline):
            kind = tokenize.tok_name[tok.type]
            if kind.endswith("STRING_START"):
                opened.append(tok.start[0])
            elif kind == "STRING" or kind.endswith("STRING_END"):
                lines.update(range((tok.start[0] if kind == "STRING" else opened.pop()) + 1, tok.end[0] + 1))
    except (tokenize.TokenError, SyntaxError, IndentationError):
        return set()
    return lines


def _turned(was: str, now: str) -> list[str]:
    """A quote put in or taken out makes text of the code below it, or code of the text, down to the next quote. Those
    lines do not change, so the diff leaves them out. They are named here."""
    import difflib
    old, new, old_text, new_text = was.split("\n"), now.split("\n"), _in_a_string(was), _in_a_string(now)
    blocks = difflib.SequenceMatcher(None, old, new, autojunk=False).get_matching_blocks()
    same = [(b.a + k + 1, b.b + k + 1) for b in blocks for k in range(b.size) if new[b.b + k].strip()]
    out = []
    for words, lines in (("were code and are inside a string now", [n for o, n in same if n in new_text and o not in old_text]),
                         ("were inside a string and are code now", [n for o, n in same if o in old_text and n not in new_text])):
        runs: list[list[int]] = []
        for n in lines:
            if runs and not "".join(new[runs[-1][1]:n - 1]).strip():
                runs[-1][1] = n
            else:
                runs.append([n, n])
        if runs:
            out.append(f"**lines that did not change, {words}: " + ", ".join(f"{a} to {b}" if b > a else f"{a}" for a, b in runs) + "**")
    return out


def _listed(rel: str, was: str, now: str) -> list[tuple[int, str, str]]:
    """What the diff of a changed .py file does not say: which definitions, top-level statements and imports changed,
    which unchanged lines mean something else now, and what the shape check sees."""
    name = show(rel)
    if not rel.endswith(".py"):
        return []
    found = changed_units(was, now)
    if found is None:
        return [(0, f"=== {name}: cannot be read, so the changed definitions cannot be listed ===", "")]
    changed, added, gone = found
    old_names = {u[0] for u in (units(was) or []) if u[0]}
    seen: set[str] = set()
    twice = sorted({u[0] for u in (units(now) or []) if u[0] and (u[0] in seen or seen.add(u[0]))})
    shadow = [n for n in twice if n in old_names or n in {u[0] for u in added}]
    rows = [(0, f"=== {name}: the list of changes the Kernel worked out ===", ""),
            (0, "changed definitions: " + (", ".join(c[0] for c in changed) or "none"), ""),
            *([(0, "**one name is defined twice, and the later one hides the earlier (the same as changing it): "
                   + ", ".join(shadow) + "**", "")] if shadow else []),
            (0, "added definitions, top-level statements, imports: " + (", ".join(_label(u) for u in added) or "none"), ""),
            (0, "removed: " + (", ".join(_label(u) for u in gone) or "none"), ""),
            *[(0, row, "") for row in _turned(was, now)]]
    notes = shape_notes(rel, was, now)
    rows.append((0, "what the shape check sees, for you to judge: " + ("none" if not notes else ""), ""))
    rows += [(0, "- " + n.split(SHAPE_REFUSED)[0], "") for n in notes]
    return rows


_HUNK = re.compile(r"@@ -(\d+)(?:,\d+)? \+(\d+)")


def review_rows(base: Path, candidate: Path, in_core: tuple[str, ...] = (), scope_all: bool = False) -> list[tuple[int, str, str]]:
    """Each row of review_lines: (prefix width, whole row, where). where is the candidate's file:line for a row of its text,
    the path for a file's header row (a path too long for it is the candidate's), and empty for a row the Kernel
    writes itself; those are folded to fit the line cap here (_fit)."""
    import difflib
    old, new = files(base), files(candidate)
    out: list[tuple[int, str, str]] = []
    for rel in sorted(r for r in set(old) | set(new) if old.get(r) != new.get(r)):
        def text(root: Path, there: bool) -> list[str] | None:
            if not there:
                return []
            try:  # split on \n only: other "line separators" stay in the line, visible when shown
                return (Path(root) / rel).read_bytes().decode("utf-8").split("\n")
            except (OSError, UnicodeDecodeError):
                return None
        was, now = text(base, rel in old), text(candidate, rel in new)
        word = "deleted" if rel not in new else "changed" if rel in old else "added (full text)"
        out.append((0, f"=== {word} {show(rel)} ===", show(rel)))
        if was is None or now is None:
            out.append((0, "(not a text file or cannot be read; its content cannot be listed here)", ""))
        elif was == now:
            out.append((0, "(the content is the same; only the executable mode changed)", ""))
        else:
            if "\n".join(was).rstrip("\n") == "\n".join(now).rstrip("\n"):
                out.append((0, "(the text is the same; only the newline at the end of the file changed)", ""))
            diff = [line for line in difflib.unified_diff(was, now, lineterm="", n=CORE_CONTEXT if rel in in_core else CONTEXT)][2:]
            parts = (units("\n".join(now)) or []) if rel.endswith(".py") else []
            prose = not rel.endswith(".py")  # text that is not source: the line cap only covers lines written this time, not lines already wide
            was_n = now_n = 0  # line numbers in the file as it was and as changed, read off each hunk header
            for line in diff:
                hunk = _HUNK.match(line)
                if hunk:
                    was_n, now_n = int(hunk[1]), int(hunk[2])
                    out.append((0, line + "".join(f" starts in {name}" for name, first, last, _ in parts if name and first < now_n <= last), ""))
                    continue
                removed = line[:1] == "-"
                out.append((10 ** 6 if prose and line[:1] in (" ", "-") else 1, line,
                            _at(rel, was_n if removed else now_n, removed)))
                was_n, now_n = was_n + (line[:1] != "+"), now_n + (not removed)
            if rel in old and rel in new:
                out += (_core_rows if rel in in_core else _listed)(rel, "\n".join(was), "\n".join(now))
    return [kept for prefix, line, where in out
            for kept in ([(prefix, line, where)] if where else [(0, row, "") for row in _fit(line)])]




def review_text(base: Path, candidate: Path) -> str:
    return "\n".join(clean(line) for line in review_lines(base, candidate))


def _layout_problems(rel: str, old_text: str, new_text: str, tree: ast.AST, only_new: bool = False) -> list[str]:
    """Ways a line written this time hides things where a reader cannot see them:
    - too many leading spaces, or more than 4 spaces in a row outside the indent (the rest is pushed out of view in a
      code block that does not wrap; tabs are refused in the whole file).
      Spaces inside strings count too, for simplicity. Only lines written this time are checked, so existing aligned comments do not get in the way;
    - several statements on one line separated by semicolons (the whole file is checked, by the syntax tree;
      semicolons in strings and comments do not count)."""
    import difflib
    out = []
    old_lines, new_lines = old_text.split("\n"), new_text.split("\n")
    matcher = difflib.SequenceMatcher(None, old_lines, new_lines, autojunk=False)
    for tag, _, _, j1, j2 in matcher.get_opcodes():
        if tag in ("replace", "insert"):
            for n in range(j1, j2):
                rest = new_lines[n].lstrip(" ")
                if len(new_lines[n]) - len(rest) > MAX_LEADING_SPACES:  # continuation and blank lines count too: leading spaces push things right all the same
                    out.append(f"{rel}:{n + 1} starts with more than {MAX_LEADING_SPACES} spaces: the rest is pushed out of sight; refused")
                if " " * (MAX_INNER_SPACES + 1) in rest:
                    out.append(f"{rel}:{n + 1} has more than {MAX_INNER_SPACES} spaces in a row outside the indent: "
                               "the rest is pushed out of sight; refused")
    fresh = _new_lines(old_text, new_text) if only_new else set()
    for node in ast.walk(tree):
        for field in ("body", "orelse", "finalbody"):
            block = getattr(node, field, None)
            block = [x for x in block if isinstance(x, ast.stmt)] if isinstance(block, list) else []
            for before, after in zip(block, block[1:]):
                if only_new and after.lineno not in fresh:
                    continue
                if after.lineno <= (before.end_lineno or before.lineno):  # two statements of one block on one line: only a semicolon does that
                    out.append(f"{rel}:{after.lineno} has several statements on one line separated by semicolons: one statement per line; refused")
    return out[:10]


def _content_problems(rel: str, old: Path | None, new: Path, in_core: bool = False, scope_all: bool = False) -> list[str]:
    """Content problems of a file that may be touched. old is None for a new file.
    in_core: this is a core file in the core tier. It gets no shape check ("change only in the forms already there" would block most honest core changes).
    What the shape check sees is listed for the core review and the approver to judge (shape_notes). Invisible
    characters and layout that hides things are still checked,
    but only on lines written this time (existing core files already hold characters outside the allowlist)."""
    data = new.read_bytes()
    if len(data) > MAX_FILE_BYTES:
        return [f"{rel}: too big ({len(data)} bytes, limit {MAX_FILE_BYTES})"]
    runnable = stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH
    if new.stat().st_mode & runnable and not (scope_all and old is not None and old.stat().st_mode & runnable):
        return [f"{rel}: has the executable mode; the Kernel Line takes no executable files"]
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        return [f"{rel}: not a text file"]
    if not rel.endswith(".py"):
        # Text that is not source (policy, skills, decision records, notes): words later agents and people read.
        # Invisible characters are still checked, on new lines only.
        try:
            before = old.read_text(encoding="utf-8") if old is not None else ""
        except (OSError, UnicodeDecodeError):
            before = ""
        return _visibility_problems(rel, text, before)
    wrong = _decoding_problem(rel, data)
    if wrong:
        return [wrong]
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError) as e:
        return [f"{rel}: the source cannot be read ({e.__class__.__name__}: {e})"]
    try:
        was = old.read_text(encoding="utf-8") if old is not None else ""
    except (OSError, UnicodeDecodeError):
        was = ""
    if in_core and (old is None or not was):
        return [f"{rel}: the running copy cannot be read, so there is nothing to compare with; not let through"]
    unseen = _visibility_problems(rel, text, was if in_core else None)
    if unseen:
        return unseen
    hidden = _layout_problems(rel, was, text, tree, only_new=in_core) or _long_names(rel, text)
    if hidden:
        return hidden
    if old is None:
        return _new_test_problems(rel, tree)
    if scope_all and rel.startswith("tests/"):
        return []
    reach = _reaches_added_tests(rel, tree)
    if reach:
        return reach
    if in_core:
        return []
    try:
        before = _marks(ast.parse(old.read_text(encoding="utf-8")))
    except (OSError, UnicodeDecodeError, SyntaxError, ValueError):
        before = {}
    return _growth(rel, before, _marks(tree))


def _long_names(rel: str, text: str) -> list[str]:
    """The first name longer than MAX_NAME: a run of identifiers joined by dots (a.b.c, ..pkg.mod), however it is
    spread over lines, as the Kernel would write it out."""
    size = start = 0
    last = ""
    try:
        for tok in tokenize.generate_tokens(io.StringIO(text).readline):
            if tok.type in (tokenize.NL, tokenize.COMMENT):
                continue
            kind = ("name" if tok.type == tokenize.NAME and not keyword.iskeyword(tok.string)
                    else "dot" if tok.string in (".", "...") else "")
            if not kind or kind == last == "name":
                size = 0
            if kind:
                start = start if size else tok.start[0]
                size += len(tok.string)
                if size > MAX_NAME:
                    return [f"{rel}:{start} has a name (dotted, it may span several lines) longer than {MAX_NAME} characters. "
                            "The Kernel must list it whole for the approver, too long for a person to read; refused"]
            last = kind
    except (tokenize.TokenError, SyntaxError, IndentationError):
        return []
    return []


def _reaches_added_tests(rel: str, tree: ast.Module) -> list[str]:
    """Files outside tests/added/ may not import anything there: files there should only run in the outer sandbox, and an import elsewhere runs them outside it.
    Only written imports are caught. A dynamic import built from strings is not: that is the same as running any code,
    and the review and the approver read for it."""
    out = []
    for node in ast.walk(tree):
        names = ([a.name for a in node.names] if isinstance(node, ast.Import)
                 else [node.module or "", *(f"{node.module}.{a.name}" for a in node.names)]
                 if isinstance(node, ast.ImportFrom) else [])
        if any(n == "tests.added" or n.startswith("tests.added.") for n in names):
            out.append(f"{rel}:{node.lineno} imports something from tests/added/: tests there only run in the outer sandbox; no other file may import them")
    return out[:5]


def _new_test_problems(rel: str, tree: ast.Module) -> list[str]:
    """A new test file (under tests/added/): only imports are checked. Anything but the standard library, kernel, guard
    and tests is refused; so are relative imports and `import *`.

    Nothing else is checked. Not because anything is safe in a test, but because safety does not rest here: these files only run in the outer sandbox
    (the kernel_checks check, bin/test --added), and nothing outside the sandbox imports them."""
    out: list[str] = []
    for node in ast.walk(tree):
        if not isinstance(node, (ast.Import, ast.ImportFrom)):
            continue
        if isinstance(node, ast.ImportFrom) and (node.level or any(a.name == "*" for a in node.names)):
            out.append(f"{rel}:{node.lineno} relative imports and `import *` are refused: a new test may only import by full name")
            continue
        names = [a.name for a in node.names] if isinstance(node, ast.Import) else [node.module or ""]
        for name in names:
            top = name.split(".")[0]
            if top not in sys.stdlib_module_names and top not in TEST_MAY_IMPORT:
                out.append(f"{rel}:{node.lineno} imports {name}: a new test may only import the Python standard library, kernel, guard, tests"
                           " (how to write one: tests/added/README.md)")
    return out[:10]


def _own_params(tree: ast.AST) -> set[int]:
    """Name nodes that may be taken as "self": the first parameter of a method (a def written directly in a class), inside that method's own body,
    and never reassigned anywhere in the method. Variables called self / cls elsewhere do not count: anyone can pick a
    name. Returns the id() of these Name nodes."""
    own: set[int] = set()

    def body_names(fn, name: str):
        """Name nodes called name in fn's own level; nested def / lambda / class are not entered (a parameter of the same name there is something else)."""
        stack = list(fn.body)
        while stack:
            node = stack.pop()
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)):
                continue
            if isinstance(node, ast.Name) and node.id == name:
                yield node
            stack.extend(ast.iter_child_nodes(node))

    for cls in ast.walk(tree):
        if not isinstance(cls, ast.ClassDef):
            continue
        for fn in cls.body:
            if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            params = fn.args.posonlyargs + fn.args.args
            if not params:
                continue
            first = params[0].arg
            rebound = any(isinstance(n, ast.Name) and n.id == first and isinstance(n.ctx, (ast.Store, ast.Del))
                          for n in ast.walk(fn)) or any(isinstance(n, (ast.Global, ast.Nonlocal)) and first in n.names
                                                        for n in ast.walk(fn))
            if not rebound:
                own.update(id(n) for n in body_names(fn, first))
    return own


def _root(node: ast.AST) -> ast.AST:
    while isinstance(node, (ast.Attribute, ast.Subscript, ast.Call)):
        node = node.value if not isinstance(node, ast.Call) else node.func
    return node


def _imported_names(tree: ast.AST) -> set[str]:
    names = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.update(alias.asname or alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            names.update(alias.asname or alias.name for alias in node.names)
    return names


def _marks(tree: ast.AST) -> dict[tuple[str, str], list[int]]:
    """What to watch in a source file: {(kind, name): [line numbers it appears on...]}. Kinds: import, name, attr, assign, use, chain."""
    out: dict[tuple[str, str], list[int]] = {}
    own, imported = _own_params(tree), _imported_names(tree)

    parents = {id(child): node for node in ast.walk(tree) for child in ast.iter_child_nodes(node)}

    def mark(kind: str, name: str, node: ast.AST) -> None:
        out.setdefault((kind, name), []).append(getattr(node, "lineno", 0))

    def used_at_once(node: ast.AST) -> bool:
        """Whether node is called or reached into on the spot (`x(...)`, `x.y`), rather than stored or passed on."""
        parent = parents.get(id(node))
        return ((isinstance(parent, ast.Call) and parent.func is node)
                or (isinstance(parent, ast.Attribute) and parent.value is node and isinstance(parent.ctx, ast.Load)))

    def mine(node: ast.AST) -> bool:
        return id(_root(node)) in own

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                mark("import", alias.name, node)
        elif isinstance(node, ast.ImportFrom):
            for alias in node.names:
                mark("import", f"{alias.name} from {'.' * node.level}{node.module or ''}", node)
        # Double underscores: in names, attributes, parameter names, function names and strings all count (`__builtins__`, `o.__class__`, '{0.__globals__}').
        for text in ((node.id,) if isinstance(node, ast.Name) else (node.attr,) if isinstance(node, ast.Attribute)
                     else (node.arg or "",) if isinstance(node, (ast.arg, ast.keyword))
                     else (node.name,) if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
                     else (node.value,) if isinstance(node, ast.Constant) and isinstance(node.value, str) else ()):
            if "__" in text:
                mark("dunder", "", node)
        if isinstance(node, ast.ClassDef):
            mark("class", node.name, node)
        # Builtin names: called or only used (`p = print`), any not in the original file counts as new.
        if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load) and node.id in _BUILTINS:
            what = parents.get(id(node))
            what = node if not (isinstance(what, ast.Call) and what.func is node) else what
            up = parents.get(id(what))
            # The exception class in `raise SystemExit` or `raise ValueError(...)` is not checked (a ruling); other builtin names and other places count.
            if not (isinstance(up, ast.Raise) and up.exc is what and node.id in _EXCEPTIONS):
                mark("builtin", node.id, node)
        for name in _bound_names(node):
            if name in _EXCEPTIONS:
                mark("rebind", name, node)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "type":
            starred = any(isinstance(x, ast.Starred) for x in node.args) or any(kw.arg is None for kw in node.keywords)
            if starred or len(node.args) + len(node.keywords) != 1:  # with unpacked arguments the count cannot be seen: treat as several arguments
                mark("type3", "", node)
        # An imported name may only be used on the spot: `name.attr`, `name(...)`. Stored, put in a container, used as an argument or default, returned,
        # or in a lambda, comprehension, walrus or for: what happens to it later cannot be seen, so all are refused.
        if isinstance(node, ast.Name) and node.id in imported:
            if not isinstance(node.ctx, ast.Load) or not used_at_once(node):
                mark("loose", node.id, node)
            elif isinstance(parents.get(id(node)), ast.Call):
                mark("use", f"{node.id}(…)", node)
        if isinstance(node, ast.Name) and node.id in DANGEROUS_NAMES:
            mark("name", node.id, node)
        elif isinstance(node, ast.Attribute):
            if isinstance(node.ctx, ast.Load):
                mark("attrname", node.attr, node)
                if isinstance(node.value, ast.Name) and node.value.id in imported and not used_at_once(node):
                    mark("bare", f"{node.value.id}.{node.attr}", node)
            if isinstance(node.ctx, (ast.Store, ast.Del)):
                if not mine(node):
                    mark("assign", "", node)
            elif (node.attr in DANGEROUS_ATTRS or node.attr.startswith(DANGEROUS_ATTR_PREFIXES)
                    or (node.attr.startswith("__") and node.attr.endswith("__"))):
                mark("attr", node.attr, node)
            # Anything taken from an imported name is recorded (one not taken before is new); taking two levels in a row is recorded apart.
            # So `_versions.filelock.replace_text(...)` and `m = _versions.shutil` both count as new, without guessing from attribute names.
            if isinstance(node.value, ast.Name) and node.value.id in imported:
                mark("use", f"{node.value.id}.{node.attr}", node)
            elif (isinstance(node.value, ast.Attribute) and isinstance(node.value.value, ast.Name)
                  and node.value.value.id in imported):
                mark("chain", f"{node.value.value.id}.{node.value.attr}.{node.attr}", node)
        elif isinstance(node, ast.Subscript) and isinstance(node.ctx, (ast.Store, ast.Del)):
            # Containers in another object's attributes: `module.table["x"] = ...`. A subscript assignment to a local variable does not count.
            if isinstance(node.value, ast.Attribute) and not mine(node):
                mark("assign", "", node)
    return out


_BUILTINS = frozenset(dir(builtins))
# Builtin exception classes: worked out from builtins, not a hand-written list.
_EXCEPTIONS = frozenset(n for n in dir(builtins) if isinstance(getattr(builtins, n), type)
                        and issubclass(getattr(builtins, n), BaseException))

_KIND_TEXT = {
    "import": "added an import of {name}",
    "name": "added a use of {name} (the kind that runs code dynamically, opens files or gets attributes by name)",
    "attr": "added a use of .{name} (the kind that runs commands, touches processes, writes, deletes or changes files, "
            "uses the network, exits the process, or reaches internals; "
            "the Kernel goes by the name and cannot tell what the object is)",
    "assign": "added an assignment to another object's attribute (only a method may assign to its own attributes, those of its first parameter)",
    "use": "added a use of {name}: took something new from an imported module or class (it can reach other modules through it)",
    "loose": "added a form that stores or passes on the imported {name} (assignment, a container, an argument or default, a return, lambda, "
             "comprehension, walrus, for): an imported name may only be used on the spot, as {name}.attr or {name}(...)",
    "bare": "added a form that takes {name} without calling it on the spot (once stored or passed on, the shape check cannot see what it is used for)",
    "attrname": "added an attribute or method name .{name} the original file does not have",
    "dunder": "added a double-underscore name (__ in a name, attribute, parameter name, function name or string all count)",
    "class": "added a class {name} (a Kernel file that may change takes no new classes)",
    "builtin": "added a builtin name {name} the original file does not have (calling it or only using it both count)",
    "rebind": "bound the builtin exception name {name} to something else (the exception name after raise is not checked, so these names may not be rebound)",
    "type3": "added a type(...) with several arguments (that makes a class)",
    "chain": "added a use of {name}: reached further in through an imported module (it reaches other modules)",
}


def _bound_names(node: ast.AST) -> list[str]:
    """Which names this syntax node binds (or unbinds, or declares): targets of assignment, for, with, walrus, comprehensions and del; parameter names;
    def/class names; except ... as; import ... as; global/nonlocal; captures in match."""
    if isinstance(node, ast.Name) and isinstance(node.ctx, (ast.Store, ast.Del)):
        return [node.id]
    if isinstance(node, ast.arg):
        return [node.arg]
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
        return [node.name]
    if isinstance(node, ast.ExceptHandler):
        return [node.name] if node.name else []
    if isinstance(node, ast.alias):
        return [node.asname or node.name.split(".")[0]]
    if isinstance(node, (ast.Global, ast.Nonlocal)):
        return list(node.names)
    if isinstance(node, (ast.MatchAs, ast.MatchStar)):
        return [node.name] if node.name else []
    if isinstance(node, ast.MatchMapping):
        return [node.rest] if node.rest else []
    if isinstance(node, getattr(ast, "TypeAlias", ())):  # only since Python 3.12
        return [node.name.id] if isinstance(node.name, ast.Name) else []
    if isinstance(node, tuple(getattr(ast, x) for x in ("TypeVar", "ParamSpec", "TypeVarTuple") if hasattr(ast, x))):
        return [node.name]
    return []


def _growth(rel: str, before: dict, after: dict) -> list[str]:
    """The shape check: compared with the baseline, a file that may change takes no new imports, dangerous names,
    assignments to other objects, new classes, new attribute names,
    double underscores, or forms that store or pass on an imported name. What was there may stay but must not grow.

    This is a rough screen against obvious overreach, **not a security boundary**: it goes by form, cannot tell what an
    object is, and a serious try always gets around it.
    The security boundary is the approver reading the whole diff in the summary as arbitrary code (kernel_summary)."""
    counts = Counter({k: len(v) for k, v in before.items()})
    out = []
    for (kind, name), lines in sorted(after.items()):
        extra = len(lines) - counts[(kind, name)]
        if kind in ("use", "attrname", "builtin") and counts[(kind, name)]:
            continue  # the same thing that was already there; using it more often does not count
        if extra > 0:
            out.append(f"{rel}:{lines[-extra]} " + _KIND_TEXT[kind].format(name=name)
                       + SHAPE_REFUSED + ": a Kernel file that may change can only change in the forms already there")
    return out


SHAPE_REFUSED = ". The shape check refuses it"  # where a shape note's refusal starts; the core-tier list shows the note without it
