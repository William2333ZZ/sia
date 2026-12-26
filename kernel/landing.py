"""Landing a Run (protected Kernel): the outcomes the three Lines share, and the one place that settles them.

A Line is SIA's own versions (kernel/version_flow.py), the Kernel Line (kernel/kernel_flow.py) or an external
project (kernel/project_flow.py). Each keeps its own phases; what they share is here:

- `start` makes a new Run: numbered and recorded (`k.runs.create`), started from a fresh copy of SIA's running
  version, then claimed and prepared by the first other Line that wants it;
- `drive` carries a Run on from its phase: the Line's `advance` returns an outcome, a hand back (`Again`) advances
  again, and `settle` turns any other outcome into the Run's ending, exit code and plain-language report;
- `work` and `close` run a segment of the step loop (kernel/step.py) and record how it ended.

A Line that waits for its turn to land enters that turn on `drive`'s `turn` stack: the turn is left only after the
outcome is settled, so the Run's ending is written while it still holds the turn.
"""

from __future__ import annotations

from contextlib import ExitStack
from dataclasses import dataclass
from typing import Any, Callable

from kernel import desks, runs, step
from kernel.records import attempt_text

# How many times a Run is handed back to the implementer (merge conflicts, checks that fail after a merge, a candidate
# that touches what it may not) before it ends as failed. SIA's own Runs count a second kind of their own
# (version_flow.MAX_OVERWRITE_HAND_BACKS).
MAX_HAND_BACKS = 2


@dataclass(frozen=True)
class Done:
    """The Run has its result: settle marks it done and writes `ending`. `text` is said after the Run's report."""
    ending: runs.Finished
    text: str = ""


@dataclass(frozen=True)
class Rejected:
    """The candidate is refused: the Line cleans it up (`Line.rejected`), the Run fails and is done."""
    why: str
    refused_by: str = ""  # a review refused it, not a fault of the program: runs.Finished.failed records it
    to_do: str = ""  # what the person can do about it: the last words of the Run's reason


@dataclass(frozen=True)
class Parked:
    """The Run stops part-way with `ending` (a runs.Paused); resuming carries it on from the phase it is in."""
    ending: runs.Paused


@dataclass(frozen=True)
class Again:
    """Handed back to the implementer: the Line advances the Run again from its work phase."""


@dataclass(frozen=True)
class Recorded:
    """The Line wrote the ending itself, where it falls among its other effects (a segment's end, an install
    inside the install lock); settle only reports it. `text` is said after the Run's report."""
    text: str = ""


@dataclass(frozen=True)
class Stuck:
    """The Run is in no phase the Line carries on from: nothing is written, and the report says it failed."""


Outcome = Done | Rejected | Parked | Again | Recorded | Stuck


def _plain(k, a: dict, go: Callable[[], tuple[int, str]]) -> tuple[int, str]:
    return go()


def _nothing(k, a: dict, ending: runs.Paused) -> None:
    pass


def _no(k, a: dict) -> bool:
    return False


def _uninterrupted(a: dict) -> None:
    return None


@dataclass(frozen=True)
class Line:
    """One Line's part in landing a Run. Each Line module defines its LINE."""
    kind: str | None                                    # written on the Run by `prepare`; SIA's own Runs carry none
    prepare: Callable[[Any, dict, Any], None]           # (k, a, cfg): the new Run's workspace
    advance: Callable[[Any, dict, Any, Any, ExitStack], Outcome]  # (k, a, cfg, team, turn): from its phase on
    rejected: Callable[[Any, dict, str], str]           # clean up a refused candidate; returns the Run's reason
    landed: Callable[[Any, dict], bool]                 # is its change in? For a Run whose process ended before it said so
    claims: Callable[[Any, dict], bool] = _no           # is this new Run the Line's? SIA's own takes the rest
    interrupted: Callable[[dict], runs.Paused | None] = _uninterrupted  # its process died part-way: how it pauses
    parked: Callable[[Any, dict, runs.Paused], None] = _nothing  # once a pause is written
    around: Callable[[Any, dict, Callable[[], tuple[int, str]]], tuple[int, str]] = _plain  # wraps driving a Run


def lines() -> tuple[Line, ...]:
    """The three Lines, SIA's own last."""
    from kernel import kernel_flow, project_flow, version_flow  # each Line imports this module for the outcomes
    return project_flow.LINE, kernel_flow.LINE, version_flow.LINE


def line_of(a: dict) -> Line:
    """The Line a Run belongs to, by the kind its Line wrote on it; a Run without one is SIA's own."""
    *named, sia = lines()
    return next((line for line in named if line.kind == a.get("kind")), sia)


def interrupted(a: dict) -> runs.Paused | None:
    """For k.runs.recover: how a Run whose process died part-way through landing pauses, if its Line says so."""
    return line_of(a).interrupted(a)


def start(k, request: str, cfg, item: dict | None = None) -> dict:
    """A new Run, saved. Every Run starts from a fresh copy of SIA's running version (SIA's own `prepare`); the first
    other Line that claims it then makes it its own (`prepare` again); none does: it stays SIA's."""
    a = k.runs.create(request, item)
    *named, sia = lines()
    sia.prepare(k, a, cfg)
    for line in named:
        if line.claims(k, a):
            line.prepare(k, a, cfg)
            break
    k.runs.save(a)
    return a


def drive(k, a: dict, cfg, team) -> tuple[int, str]:
    """Carry the Run on from its phase until it has an outcome other than a hand back; returns (exit code, report)."""
    k.works_on(a)
    line = line_of(a)

    def go() -> tuple[int, str]:
        while True:
            if desks.held(k, a):  # also once a no to the Order came while this Run was handed out
                return settle(k, a, line, Parked(runs.Paused.stopped()))
            with ExitStack() as turn:
                out = line.advance(k, a, cfg, team, turn)
                if not isinstance(out, Again):
                    return settle(k, a, line, out)

    return line.around(k, a, go)


def settle(k, a: dict, line: Line, out: Outcome) -> tuple[int, str]:
    """Write the Run's ending for `out` and give (exit code, plain-language report)."""
    if isinstance(out, Rejected):
        a["phase"] = "done"
        why = " ".join(x for x in (line.rejected(k, a, out.why), out.to_do) if x)
        k.runs.end_segment(a, runs.Finished.failed(why, out.refused_by))
        return runs.EXIT_FAILED, attempt_text(a)
    if isinstance(out, Parked):
        k.runs.end_segment(a, out.ending)
        line.parked(k, a, out.ending)
        return runs.EXIT_PAUSED, attempt_text(a) + "\n" + _next_steps(out.ending.status)
    if isinstance(out, Stuck):
        return runs.EXIT_FAILED, attempt_text(a)
    if isinstance(out, Done):
        a["phase"] = "done"
        k.runs.end_segment(a, out.ending)
    return {"succeeded": runs.EXIT_OK, "failed": runs.EXIT_FAILED}.get(a["status"], runs.EXIT_PAUSED), \
        attempt_text(a) + out.text


def work(k, a: dict, cfg, team) -> Recorded:
    """Run the Run's work segment and record how it ended. Only a success goes on to land: more of the Run follows."""
    end = step.run_segment(k, a, cfg, team)
    return close(k, a, end, more=end.status == "succeeded" and a.get("phase") == "work")


def close(k, a: dict, end: step.Ending, *, more: bool) -> Recorded:
    """Record how a segment ended and clear the stop switch. more: the Line carries on with the Run after it."""
    k.runs.end_segment(a, end, more=more)
    k.clear_stop()
    return Recorded("\n" + _next_steps(end.status))


def _next_steps(status: str) -> str:
    if status == "waiting":
        return ("Next: run `sia inbox` to see what waits for your answer, and answer each item with `sia answer`, "
                "`sia accept` or `sia reject`. When all are answered, run `sia resume` to let it go on (same session, "
                "same Run). Or run `sia abandon` to abandon it.")
    if status in runs.PENDING:
        return ("Next: run `sia resume` to go on (it is still the same Run, and its usage adds up; if limits stopped it, "
                "raise the limits first), or run `sia abandon` to abandon it (the workspace is kept).")
    return ""
