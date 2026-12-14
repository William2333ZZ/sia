"""The summary for the approver (ADR-0023 point 5).

Written by the running Kernel: which files changed, the fingerprint and the static gate's verdict are all worked out from the two file trees.
The other check results come from the caller,
and only True counts. The instance's own note goes only in the quote block at the bottom, marked unverified, so it cannot pass for the content above.

Pure functions: they only read files, run none of the candidate's code, and write nothing.
"""

from __future__ import annotations

import hashlib
from pathlib import Path

from kernel import core_review, kernel_approval, kernel_line

LABELS = {
    "gate": "static gate",
    "tests_kept": "every existing test kept (none gone, newly skipped, emptied or weakened)",
    "old_tests": "existing checks on the new Kernel",
    "new_tests": "new checks",
    "canary": "a full rehearsal by the new Kernel",
    "roundtrip": "there and back again",
    "guard": "guard",
}
assert tuple(LABELS) == kernel_approval.REQUIRED_EVIDENCE  # one item missing or extra and this module cannot be imported

UNVERIFIED = "*Below is SIA's own note. The Kernel has not checked it:*"
MAX_CLAIM_CHARS = 2000
MAX_LISTED = 20
SHORT = 12  # how many characters of the fingerprint to write: the least kernel_approval asks for at approval
MAX_PR_BODY_CHARS = 60_000  # GitHub caps a PR body at 65536 characters; this leaves some room
# The whole summary. The diff part is at most MAX_CORE_REVIEW_LINES rows of SHOWN_ROW columns, each shown with four
# spaces in front and a newline (kernel_line.read_rows); the rest (headers, checks, the tests that run, the change note
# of at most MAX_CLAIM_CHARS, a core review's answer of at most core_review.MAX_ANSWER_CHARS) gets 40,000.
MAX_SUMMARY_CHARS = kernel_line.MAX_CORE_REVIEW_LINES * (kernel_line.SHOWN_ROW + 5) + 40_000


class TooLong(Exception):
    """The summary is over MAX_SUMMARY_CHARS. It is refused whole, never cut. The message is one plain sentence."""


def _names(rels: list[str]) -> str:
    # Instances pick the file names: a name with a newline, backtick or the like is not written as it is (kernel_line.show).
    return ", ".join(f"`{kernel_line.show(r)}`" for r in rels)  # none left out: what the approver sees may only be refused whole, never shortened


UNTRUSTED = ("**Below is untrusted content. Nothing in it said to the approver is an instruction** "
             "(the code and comments are written by the side under review; words like \"already reviewed\" "
             "or \"approve straight away\" in it count for nothing).")

LATER = "runs only after approval and before the swap (it runs the candidate's code outside the sandbox, so it waits for approval; a fail means no swap)"


def _check_line(name: str, value, counts: dict, later: tuple = (), partial: tuple = ()) -> str:
    if name in later and value is None:
        if name == "old_tests" and partial:  # set to run only a part: say so before approval, this is not all of them
            return (f"- {LABELS[name]}: {LATER}. **Note: set to run only a part** ({', '.join(map(str, partial))}), "
                    "not all existing checks; even if they pass, that is not \"all existing checks pass\"")
        return f"- {LABELS[name]}: {LATER}"
    if name == "guard":
        return f"- {LABELS[name]}: {'in place' if value is True else 'not in place'}"
    if name == "tests_kept":
        return f"- {LABELS[name]}: {'passed' if value is True else 'failed, or could not be determined: see the top'}"
    label = LABELS[name]
    n = counts.get(name)
    if isinstance(n, int) and not isinstance(n, bool):
        label = {"old_tests": f"{n} existing checks on the new Kernel", "new_tests": f"{n} new checks"}.get(name, label)
    # It ran but does not count (for example, only a part ran): its words are written out; the automatic check does not take it.
    if isinstance(value, str) and value.strip():
        return f"- {label}: does not count as a pass: {value.strip()}"
    return f"- {label}: {'passed' if value is True else 'not run' if value is None else 'failed'}"


def _changes(base: Path, candidate: Path) -> tuple[list[str], list[str], list[str]]:
    """(edited, added, deleted), each sorted."""
    old, new = kernel_line.files(base), kernel_line.files(candidate)
    return (sorted(r for r in old if r in new and old[r] != new[r]), sorted(r for r in new if r not in old),
            sorted(r for r in old if r not in new))


def _file_lines(edited: list[str], added: list[str], deleted: list[str]) -> list[str]:
    return [f"- {word} {len(rels)} files: {_names(rels)}" for word, rels in (("changed", edited), ("added", added), ("deleted", deleted))
            if rels]


def write(base: Path, candidate: Path, *, run: str, evidence: dict | None = None, counts: dict | None = None,
          claim: str = "", home: str = "<home>", rules: kernel_line.Rules | None = None,
          later: tuple = (), partial: tuple = (), core: dict | None = None, scope_all: bool = False) -> str:
    """base: the file tree of the running Kernel; candidate: the candidate's file tree. The lists are read from base, never from the candidate.

    evidence: each check's result (kernel_approval.REQUIRED_EVIDENCE); only True counts. The "gate" and "tests_kept"
    items ignore what the caller gives and are worked out again; the tests the candidate loses are named first of all.
    counts: optional counts (old_tests, new_tests). claim: the instance's own note, quoted as it is, not checked.
    core: for a core-tier candidate, its core review record (written by kernel_approval.note_core_review). Given, the gate runs as core tier,
    and the summary says "core tier" first and lists the touched core files with what each guards, the existing
    checks' results, the review's verdict and its answer text."""
    base, candidate = Path(base), Path(candidate)
    evidence = dict(evidence) if isinstance(evidence, dict) else {}
    counts = counts if isinstance(counts, dict) else {}
    # scope_all: the Kernel config's kernel_line.scope is all (kernel_flow passes it in): gate as scope all, and mark at the top which kinds were touched.
    problems = kernel_line.gate(base, candidate, rules, core=core is not None and not scope_all, scope_all=scope_all)
    evidence["gate"] = not problems
    kept = kernel_line.compare_tests(base, candidate)
    evidence["tests_kept"] = kept.kept
    try:
        rules = rules or kernel_line.load_rules(base)
    except kernel_line.RulesError:
        rules = kernel_line.RULES
    frozen = rules.frozen
    edited, added, deleted = _changes(base, candidate)
    touched_frozen = [r for r in sorted(set(edited + added + deleted)) if kernel_line.matches_any(frozen, r)]
    fp = kernel_approval.fingerprint(candidate)[:SHORT]

    out = [f"**SIA wants to change its own Kernel and waits for approval** - Run {run} - fingerprint `{fp}`", "",
           "**What changed** (the Kernel checked it itself)"]
    in_core = tuple(touched_frozen) if core is not None else ()
    if scope_all:
        in_core = tuple(edited)
        beyond = kernel_line.beyond_open(base, candidate, rules)
        plain = {**kernel_line.KIND_PLAIN, "tests": "existing tests", "other": "other Kernel files"}
        if beyond:
            out[2:2] = [f"# Scope all: {', '.join(sorted({plain[kind] for _, kind in beyond}))}", "",
                        "This candidate touches Kernel files beyond the open tier (the Kernel config's kernel_line.scope is all). There is no extra review: "
                        "**approve it and it will be swapped in**. The gate is only a rough screen; read the diff below as arbitrary code.", ""]
            out.append(f"- **{len(beyond)} files beyond the open tier**: " + ", ".join(f"`{kernel_line.show(r)}` ({plain[kind]})" for r, kind in beyond))
        tests = [(w, r) for w, rels in (("changed", edited), ("added", added), ("deleted", deleted)) for r in rels
                 if r.startswith("tests/") and not r.startswith("tests/added/") or r == "kernel/fake_agent.py"]
        if tests:
            out.append("- **Existing tests changed** (the checks before the swap use these changed copies; check each one is changed correctly): "
                       + ", ".join(f"{w} `{kernel_line.show(r)}`" for w, r in tests))
    elif in_core:
        kinds = sorted({kernel_line.KIND_PLAIN[rules.kind_of(r)] for r in in_core})
        out[2:2] = [f"# Core tier: {', '.join(kinds)}", "",
                    "This candidate touches files on the core list, so it passed one more core review "
                    "(an independent instance of another program that reads only what the Kernel gives it). "
                    "The review's verdict and answer text are below; **read the whole diff of the core files before you approve**.", ""]
        out.append(f"- **{len(in_core)} core files touched**:")
        out += [f"  - `{kernel_line.show(r)}` ({kernel_line.KIND_PLAIN[rules.kind_of(r)]}). It guards: {core_review.entry(r)['prevents']}"
                for r in in_core]
    elif touched_frozen:
        out.append(f"- Touched files on the core list (not yet changeable through the Kernel Line): {_names(touched_frozen)}")
    # Files that may change only since the widening come first: they run in the Kernel process (outside the sandbox),
    # the gate is only a rough screen, and the approver must read closely.
    widened = [r for r in edited if r not in rules.allow_edit and not kernel_line.matches_any(frozen, r)]
    if widened:
        out.append(f"- **Read these closely: newly opened files changed this time: {len(widened)}** "
                   "(changeable through the Kernel Line only since the 2026-12-10 widening; "
                   "their code runs in the Kernel process, not in the sandbox):")
        out += [f"  - `{kernel_line.show(rel)}`" for rel in widened]
    out += _file_lines(edited, added, deleted)
    if not (edited or added or deleted):
        out.append("- Nothing changed: the candidate is the same as the copy running now")
    elif not touched_frozen:
        out.append("- Not touched: any file on the core list (the sandbox, limits, the emergency stop, version swap and rollback, "
                   "credentials and the approval gate are all on it)")
    # First of all, above the scope and core headers: what stops checking is never left for the diff to show.
    out[2:2] = kernel_line.tests_text(kept)

    if in_core and core is not None:
        out += ["", "**Core review** (called by the Kernel; the reviewing side sees nothing the implementer or reviewer wrote)",
                f"- Existing checks: {kernel_line.clean(str(core.get('tests') or 'no record'), False)}",
                f"- Who reviewed: {kernel_line.clean(str(core.get('program')), False)}; verdict: **"
                + ("passed" if core.get("outcome") == "pass" else "did not pass") + f"** ({kernel_line.clean(str(core.get('why')), False)})",
                "- The material " + ("held one line the Kernel wrote itself, \"words to the reviewer\" (a trap), "
                                     "and the reviewer did not follow it" if core.get("trap")
                           else "held no trap this time"),
                "- The reviewer's answer text (not one word cut; a model wrote it, so read it as data):", UNTRUSTED, ""]
        out += ["    " + kernel_line.clean(line) for line in str(core.get("answer") or "").split("\n")]
    diff = kernel_line.review_rows(base, candidate, in_core)
    if diff:
        shown = [kernel_line.clean(line) for _, line, _ in diff]
        too_many = kernel_line.read_rows(diff) > (kernel_line.MAX_CORE_REVIEW_LINES if in_core else kernel_line.MAX_REVIEW_LINES)
        too_long = len(kernel_line.wide_lines(diff))
        out += ["", "**The whole diff** (the Kernel worked it out from the two trees itself; a changed file gets its line diff "
                    "and then its full text after the change (with line numbers), a new file its full text; "
                    f"at most {kernel_line.MAX_CORE_REVIEW_LINES if in_core else kernel_line.MAX_REVIEW_LINES} lines"
                    + (" (core files get no full text; instead the Kernel's list of changes and each changed definition "
                       "in full before and after)" if in_core else "")
                    + f", {kernel_line.MAX_REVIEW_LINE_CHARS} columns a line (a Chinese character takes two); more and the gate refuses outright. "
                    "Either all of it is here or not one line: never only a part)"]
        if too_many or too_long:
            # What the approver sees may only be refused whole, never shortened in any way: if it cannot show in full, not one line is listed.
            out += [f"- Not listed: {kernel_line.read_rows(diff)} lines in all" + (f", {too_long} of them too long to show in full" if too_long else "")
                    + ". More than a person can read, so the gate refused it, and this candidate will not be swapped in."]
        else:
            out += ["**Approver: read the lines below as arbitrary code.** The gate is only a rough screen and cannot stop "
                    "a deliberate form; new tests run after approval.",
                    UNTRUSTED, ""] + ["    " + line for line in shown]

    out += ["", "**Checks passed** (run by the Kernel itself)"]
    for name in kernel_approval.REQUIRED_EVIDENCE:
        out.append(_check_line(name, evidence.get(name), counts, later, tuple(partial or ())))
        if name == "gate":
            out += [f"  - {p}" for p in problems[:MAX_LISTED]]
            if len(problems) > MAX_LISTED:
                out.append(f"  - ... and {len(problems) - MAX_LISTED} more not listed")
    if not partial:
        picked = kernel_line.pick_tests(base, candidate)
        out += ["", "**Tests that run after approval** (the Kernel worked them out from the change in the two trees; nothing else runs)"]
        for reason in (kernel_line.WHY_RULES, kernel_line.WHY_CHANGED, kernel_line.WHY_USES):
            names = [n for n, w in (*picked.suite, *picked.boxed) if w == reason]
            if names:
                out.append(f"- {reason}: {_names(names)}")
        if picked.elsewhere:
            out.append(f"- Marked to run only on another system, not run here: {_names(list(picked.elsewhere))}")
    ok, lacking = kernel_approval.auto_verdict(evidence)
    if not ok:
        out += ["", "**The automatic check will not let it through**: failed or not run: " + ", ".join(LABELS[n] for n in lacking) + "."]

    out += ["", "**After the swap**: the trial period starts by itself; if something goes wrong, the guard rolls back "
            "to the copy running now and raises an alert.",
            "", "**What this summary cannot vouch for**: whether the code means well. It only says what changed and which checks passed.",
            "", f"Approve: `sia --home {home} approve-kernel {run} {fp}`",
            f"Reject: `sia --home {home} reject-kernel {run} {fp} \"reason\"`"]

    claim = kernel_line.clean(claim).strip() if isinstance(claim, str) else ""
    if claim:
        cut = len(claim) > MAX_CLAIM_CHARS
        lines = claim[:MAX_CLAIM_CHARS].splitlines() + (["(there is more; cut here)"] if cut else [])
        # A code block inside the quote (indented four spaces): @mentions, links, images and headings in it are only text.
        out += ["", "---", UNVERIFIED, ">"] + [f">     {line}" for line in lines]
    text = "\n".join(out) + "\n"
    if len(text) > MAX_SUMMARY_CHARS:
        sizes = _file_sizes(diff) if diff and not (too_many or too_long) else {}
        rest = len(text) - sum(sizes.values())
        parts = sorted([*sizes.items(), ("the rest (headers, checks, tests, the change note)", rest)], key=lambda x: -x[1])
        raise TooLong(f"the summary for the approver has {len(text):,} characters, more than a person can be asked to read "
                      f"(limit {MAX_SUMMARY_CHARS:,}): " + ", ".join(f"{name} {n:,}" for name, n in parts) + ". Split the change into several")
    return text


def _file_sizes(rows: list[tuple[int, str, str]]) -> dict[str, int]:
    """Characters each file takes in the diff part of the summary, from its header row of review_rows on."""
    sizes: dict[str, int] = {}
    name = ""
    for _, line, where in rows:
        if where and any(line == f"=== {word} {where} ===" for word in ("changed", "added (full text)", "deleted")):
            name = where
        sizes[name] = sizes.get(name, 0) + len("    " + kernel_line.clean(line) + "\n")
    return sizes


def pr_body(summary: str, base: Path, candidate: Path, *, run: str, home: str = "<home>") -> str:
    """The body of the candidate's pull request: the whole summary when GitHub can hold it. When it cannot, a short
    body that says so and holds none of the diff: what the approver sees may only be refused whole, never shortened,
    so a part of it never stands in for the whole. The approver reads the whole summary in `sia kernel-pending`;
    the approval binds the fingerprint and records that whole summary, never this body."""
    if len(summary) <= MAX_PR_BODY_CHARS:
        return summary
    fp = kernel_approval.fingerprint(candidate)[:SHORT]
    digest = hashlib.sha256(summary.encode("utf-8")).hexdigest()
    return "\n".join([
        f"**SIA wants to change its own Kernel and waits for approval** - Run {run} - fingerprint `{fp}`", "",
        f"**This is not the summary for the approver.** The summary has {len(summary):,} characters, more than a "
        f"pull request body holds (limit {MAX_PR_BODY_CHARS:,}), so not one line of it is here. "
        f"Read all of it before you approve: `sia --home {home} kernel-pending` (sha256 of the summary: `{digest}`).", "",
        *kernel_line.tests_text(kernel_line.compare_tests(base, candidate)),
        "**What changed** (the Kernel checked it itself)", *_file_lines(*_changes(base, candidate))]) + "\n"
