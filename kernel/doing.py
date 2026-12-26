"""What goes on at a station right now, as the program there tells it by its own output (protected Kernel). `sia status` says it
in words, and `sia status --json` gives it to a program, such as SIA's page.

A program prints a line when a step of its work begins and another when it is over. Each has a form of its own, and the
supplier's module reads it (agents.STEPS). Nothing is said about a program whose form is not known there.

Of a step only its subject is kept: a file in the workspace, what a command is for, what is looked for. The text of a command
and what a file holds stay in the process log, because a command may hold a secret.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path

from kernel import kernel_line, supply
from kernel.records import brief, wiped

LAST = 8      # steps that are over and told one by one
ABOUT = 120   # characters of a subject, or of an entry in the program's own list
A_THOUGHT = 2  # seconds: what begins sooner after the last step was asked for together with it
READS, CHANGES, SEARCHES, RUNS, WAITS, GUIDE, OTHER = "reads", "changes", "searches", "runs", "waits", "guide", "other"
DONE, NOW, LATER = "done", "now", "later"

_GUIDE = re.compile(r"/pstack[^/]*/(?:skills|docs)/(.+?)(?:/SKILL)?\.md$")


@dataclass(frozen=True)
class Step:
    """One step. Of those that are over, several that did the same and were asked for together, such as reading three files, are one."""
    does: str
    about: tuple[str, ...] = ()  # the subjects, where the program names them
    at: float | None = None      # when it began, where the program says so


@dataclass(frozen=True)
class Doing:
    steps: int                         # so far, in this call of the program
    going: tuple[Step, ...]            # what goes on now, the oldest first. () while the program thinks
    last: tuple[Step, ...]             # what is over, the newest at the end, at most LAST
    since: float | None                # when something last began or ended: while the program thinks, since when it does
    todo: tuple[tuple[str, str], ...]  # the program's own list, when it keeps one: (text, DONE, NOW or LATER)


@dataclass(frozen=True)
class Began:
    """The program began a step. subject: the path of a file, or what the step is for or looks for; "" when it does not say."""
    call: str
    does: str
    subject: str = ""
    at: float | None = None


@dataclass(frozen=True)
class Ended:
    call: str
    at: float | None = None


@dataclass(frozen=True)
class Listed:
    """The program wrote its own list: all of it, or only the entries that changed. {an entry's name in it: (text or "", state)}; an
    entry without a state is off the list."""
    entries: dict[str, tuple[str, str]]
    changed: bool = False
    at: float | None = None


Event = Began | Ended | Listed


def now(a: dict, readers: dict[str, Callable[[bytes], Iterator[Event]]]) -> Doing | None:
    """What goes on in this Run at this moment. None when no program is at work in it, or when its output tells nothing."""
    outputs = sorted(Path(a["log_dir"]).glob("[0-9]*.out")) if a.get("log_dir") and a.get("agent_pgid") else []
    if not outputs:
        return None
    label = outputs[-1].stem.partition("-")[2]
    program = next((p for name, p in sorted((a.get("state_programs") or {}).items(), reverse=True)
                    if name.partition("-")[2] == label), None)
    reader = readers.get(supply.PROGRAMS[program].family) if program in supply.PROGRAMS else None
    if not reader:
        return None
    try:
        return told(reader(outputs[-1].read_bytes()), a["id"])
    except OSError:  # it is gone, or not ours to read
        return None


def told(events: Iterator[Event], run: str) -> Doing | None:
    calls, open_now, todo, since, asked = {}, set(), {}, None, 0  # calls: {its name: (which time the program asked, its step)}
    for e in events:
        if isinstance(e, Began):
            if not open_now and (None in (e.at, since) or e.at - since >= A_THOUGHT):
                asked += 1
            calls[e.call] = asked, _step(e, run)
            open_now.add(e.call)
        elif isinstance(e, Ended):
            open_now.discard(e.call)
        else:
            before, todo = todo, dict(todo) if e.changed else {}
            for name, (text, state) in e.entries.items():
                todo[name] = (_said(text) or before.get(name, ("",))[0], state)
        since = e.at
    if not calls and not todo:
        return None
    return Doing(len(calls), tuple(step for call, (_, step) in calls.items() if call in open_now),
                 _joined([x for call, x in calls.items() if call not in open_now])[-LAST:], since, tuple(x for x in todo.values() if x[1]))


def _joined(steps: list[tuple[int, Step]]) -> tuple[Step, ...]:
    out: list[tuple[int, Step]] = []
    for asked, step in steps:
        if out and out[-1][0] == asked and out[-1][1].does == step.does:
            _, before = out.pop()
            step = Step(step.does, tuple(dict.fromkeys(before.about + step.about)), before.at)
        out.append((asked, step))
    return tuple(step for _, step in out)


def _step(e: Began, run: str) -> Step:
    subject = e.subject
    if e.does in (READS, CHANGES):
        inside = subject.rpartition(f"/{run}/")  # …/work/a-0012/impl/src/app.py: the file, as the project names it
        if e.does == READS and not inside[0].endswith("/work") and (guide := _GUIDE.search(subject[-400:])):
            return Step(GUIDE, (_said(guide[1]),), e.at)  # in the program's own home. The project may have files with such a name
        subject = inside[2].partition("/")[2] if inside[1] else subject.rpartition("/")[2] if subject.startswith("/") else subject
    return Step(e.does, (_said(subject),) if subject.strip() else (), e.at)


def _said(words: str) -> str:
    return kernel_line.visible(brief(wiped(words, 4 * ABOUT), ABOUT))

