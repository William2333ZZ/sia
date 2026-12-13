"""Who owns each path in the repo (the protected Kernel, ADR-0014; locked Order #26).

A path has exactly one owner: the protected Kernel or SIA's own part. The Kernel's paths are a fixed list written
here; everything outside the list belongs to SIA's own part. The list only changes through a Kernel change request.

- The version store only holds SIA's own part; the paths in a version's file tree are the paths in the repo.
  So the repo = the files on the Kernel list (from the Kernel's own code) + the current version's file tree, with no overlap.
- Some files on the Kernel list are for instances to read while they work: the decision records on the Kernel boundary
and the settled direction, and the research notes they cite.
  The Kernel puts them in when it builds a work copy (and the self-change check and the check copies), so instances see the whole project.
  The Kernel still holds the only copy: if an instance changes or deletes them, the candidate is refused; they are never stored in a version.
- The Kernel's code, the Kernel's own tests and the command-line entry do not go into the work copy (ADR-0007: the Kernel is outside the working folder).
"""

from __future__ import annotations

import fnmatch
import hashlib
import re
import shutil
from pathlib import Path

# The repo root of this Kernel code: the files on the Kernel list are taken from here.
KERNEL_SOURCE = Path(__file__).resolve().parent.parent

# Folders that belong to the Kernel (everything under them).
# guard/: the guard's source (installed and run outside the Kernel copy, ADR-0023). .github/: code owners and workflows on GitHub.
KERNEL_DIRS = ("kernel/", "bin/", "tests/", "guard/", ".github/")

# Files that belong to the Kernel but that instances must see (read only: a change refuses the swap).
# These decision records are the direction and Kernel boundary the decision maker and the builder settled; if an
# instance changed them, the Kernel would not follow and the text would be false.
# SIA's own decisions are written as new decision records in the same docs/adr/ folder, and belong to SIA's own part.
KERNEL_VISIBLE = (
    "docs/adr/0001-standalone-system-with-heterogeneous-agents.md",
    "docs/adr/0002-first-agents-claude-code-and-dsh.md",
    "docs/adr/0003-self-directed-bootstrapping.md",
    "docs/adr/0004-bootstrapping-is-judged-by-a-protected-kernel.md",
    "docs/adr/0005-staged-scope-across-bootstrapping-gates.md",
    "docs/adr/0006-kernel-isolation-by-os-sandbox.md",
    "docs/adr/0007-kernel-boundary-and-decision-maker.md",
    "docs/adr/0008-seed-orchestration-is-the-existing-project-workflow.md",
    "docs/adr/0009-github-access-through-a-kernel-broker.md",
    "docs/adr/0010-instances-may-hold-user-credentials-in-first-version.md",
    "docs/adr/0011-serial-version-swap-parallel-work-inside-an-attempt.md",
    "docs/adr/0012-orchestration-trusts-the-instances-kernel-holds-the-bottom-lines.md",
    "docs/adr/0013-rules-sink-into-structure-and-checks-prose-last.md",
    "docs/adr/0014-each-path-has-one-owner-version-store-is-the-truth.md",
    "docs/adr/0015-own-commands-run-in-the-sandbox-with-query-data.md",
    "docs/adr/0016-parallel-attempts-one-store-install-in-turn.md",
    "docs/adr/0017-codex-second-agent-program.md",
    "docs/adr/0018-each-attempt-is-a-pr-on-a-separate-live-branch.md",
    "docs/adr/0019-kernel-copies-travel-with-each-run.md",
    "docs/adr/0020-plan-usage-not-dollars.md", "docs/adr/0021-dispatch-gates-not-a-total-budget.md",
    "docs/adr/0023-kernel-line-old-kernel-gates-approver-is-a-slot.md",
    "docs/adr/0024-sia-picks-its-own-work-when-idle.md",
    "docs/adr/0022-triage-agent-off-shadow-on.md",
    "docs/adr/0026-keeper-agent.md",
    "docs/research/lauren-tan-engineering-philosophy.md",
    "docs/research/claude-code-measurements.md",
    "docs/research/codex-measurements.md",
    "docs/research/plan-usage-measurements.md",
    "docs/research/kernel-line-design.md",
    # The repo's front page, the Chinese operator guide and "how to build your own Line": they describe the Kernel's
    # commands, config and check rules, so they go with the Kernel.
    "README.md", "docs/linux/vm-test.sh", "docs/operator-guide.zh.md", "docs/build-your-own-line.md",
    # The repo's git ignore rules: instances follow them when they use git in the work copy themselves (the Kernel
    # force-adds for the baseline and review copy, so they do not affect it).
    ".gitignore",
    # The license and third-party notices: legal text for the whole repo; instances should not change them.
    "LICENSE", "THIRD_PARTY_NOTICES.md",
)

# Decision record numbers come in two ranges, each with its own owner, so they never clash: 0001-1000 belong to the
# Kernel (SIA may not take a number in this range even off the list),
# and SIA's own decision records start at 1001.
ADR_DIR = "docs/adr/"
SIA_ADR_FIRST = 1001
_ADR_NUMBER = re.compile(r"^(\d+)-")

# Which paths the seed version (version 1) takes from the builder's repo. Used once, only when the version store is empty; after that the version store
# is the truth for SIA's own part. This list plus the Kernel list covers every file under version control in the repo (tests/test_seed_project checks).
SEED_PATHS = ("sia", "GLOSSARY.md", "CODING_STANDARDS.md", "docs/agents")

# Nobody's things: caches, git metadata, instances' work notes, the fake agent's records.
NOISE = ("__pycache__", "*.pyc", ".git", ".sia", "fake-calls.jsonl", ".DS_Store")


def is_noise(name: str) -> bool:
    return any(fnmatch.fnmatch(name, pattern) for pattern in NOISE)


def adr_number(rel: str) -> int | None:
    """The number of a decision record under docs/adr/; None if it is not one."""
    rel = rel.replace("\\", "/")
    if not rel.startswith(ADR_DIR) or "/" in rel[len(ADR_DIR):]:
        return None
    m = _ADR_NUMBER.match(rel[len(ADR_DIR):])
    return int(m.group(1)) if m else None


def is_kernel(rel: str) -> bool:
    rel = rel.replace("\\", "/")
    n = adr_number(rel)
    return (rel in KERNEL_VISIBLE or any(rel.startswith(d) or rel + "/" == d for d in KERNEL_DIRS)
            or (n is not None and n < SIA_ADR_FIRST))


def build_seed(dest: Path, code_dir: Path | None = None) -> None:
    """Build the seed version's file tree in dest. code_dir: another folder to use as sia/ (for test fixtures)."""
    ignore = shutil.ignore_patterns(*NOISE)
    for rel in SEED_PATHS:
        src = KERNEL_SOURCE / rel
        if rel == "sia" and code_dir is not None:
            src = Path(code_dir)
        if src.is_dir():
            shutil.copytree(src, dest / rel, ignore=ignore)
        elif src.is_file():
            (dest / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dest / rel)


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def visible_of(source: Path) -> dict[str, str]:
    """The read-only files a Kernel copy (source is its repo root) shows to instances: {relative path: sha256}.
    The list is that Kernel's own (this copy's list when reading its ownership.py is awkward)."""
    return {rel: _sha(source / rel) for rel in KERNEL_VISIBLE if (source / rel).is_file()}


def overlay(dest: Path) -> dict[str, str]:
    """Put the Kernel files instances must see into dest (a tree of SIA's own part), so it is a whole project.
    Returns which went in with what content ({relative path: sha256}): the caller records it in the Run state (only the Kernel writes there),
    and later, when judging whether a candidate touched Kernel files, compares against it, not against the Kernel
    running then: after a switch since the start (#88),
    the difference between old and new Kernels must not be blamed on the candidate."""
    placed = {}
    for rel in KERNEL_VISIBLE:
        src = KERNEL_SOURCE / rel
        if src.is_file():
            (dest / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dest / rel)
            placed[rel] = _sha(src)
    return placed


def problems(tree: Path, baseline: dict[str, str] | None = None) -> list[str]:
    """Which Kernel paths the candidate touched (plain words, one per item). tree is the tree holding the Kernel's read-only files.
    baseline: the Kernel's read-only files put in when the work copy started (overlay's return value); without one (old records), the current Kernel's count."""
    out = []
    if baseline is None:
        baseline = visible_of(KERNEL_SOURCE)
    for rel, sha in sorted(baseline.items()):
        got = tree / rel
        if not got.is_file():
            out.append(f"deleted {rel}")
        elif _sha(got) != sha:
            out.append(f"changed {rel}")
    for rel in KERNEL_VISIBLE:  # read-only files only a Kernel newer than the start has: the work copy had none, so one there was written by the candidate
        src, got = KERNEL_SOURCE / rel, tree / rel
        if rel not in baseline and got.is_file() and not (src.is_file() and _sha(src) == _sha(got)):
            out.append(f"created {rel} (this file belongs to the Kernel)")
    for d in KERNEL_DIRS:
        root = tree / d.rstrip("/")
        if root.exists():
            out.append(f"created {d} (this folder belongs to the Kernel)")
    adr_dir = tree / ADR_DIR
    if adr_dir.is_dir():
        for p in sorted(adr_dir.iterdir()):
            rel = ADR_DIR + p.name
            n = adr_number(rel)
            if n is not None and n < SIA_ADR_FIRST and rel not in KERNEL_VISIBLE and rel not in baseline:
                out.append(f"created {rel} (number {n:04d} is in the Kernel's range; SIA's own decision records are numbered from "
                           f"{SIA_ADR_FIRST}, for example {ADR_DIR}{SIA_ADR_FIRST}-{p.name.split('-', 1)[-1]})")
    return out


def strip(tree: Path, baseline: dict[str, str] | None = None) -> None:
    """Take the read-only files the Kernel put in out of the candidate, leaving only SIA's own part (those put in at the
    start, plus those on the current list)."""
    rels = set(KERNEL_VISIBLE) | set(baseline or {})
    for rel in rels:
        p = tree / rel
        if p.is_file():
            p.unlink()
    for rel in {str(Path(r).parent) for r in rels}:
        d = tree / rel
        while d != tree and d.is_dir() and not any(d.iterdir()):
            d.rmdir()
            d = d.parent
