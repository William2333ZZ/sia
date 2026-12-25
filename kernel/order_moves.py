"""What a person does with one Order besides approving it (protected Kernel): `sia order drop / hold / back / first`.

`stands` says where an Order stands, `MOVES` says what each move does from there or why it is refused, and `command`
looks it up.

A move first writes the person's word into the Order's own record (desks.Items), on this machine: whatever fails after
that, a GitHub that does not answer included, SIA neither starts nor goes on with the Order, and the same command again
does the rest. The Run on an Order the person holds reads that word there and stops (Kernel.stop_requested), so no other
Run does. These are the person's commands: an agent has no Kernel operation that comes here.
"""

from __future__ import annotations

from enum import Enum
from typing import Callable

from kernel import decision, desks, keeper, landing, order_ops, order_queue, picking, resuming, runs, workflow_host
from kernel.limits import ConfigError
from kernel.records import brief


class At(Enum):
    """Where an Order stands."""
    OPEN = "open, not approved"
    LINE = "approved, waits in line"
    WORK = "a Run works on it"
    RESUMES = "its Run is stopped part-way and goes on by itself"
    PAUSED = "its Run is stopped part-way until a person acts"
    FAILED = "it failed, and is not approved any more"
    DROPPED = "closed as not planned"
    DONE = "done"


def stands(desk: desks.Desk, n: int) -> tuple[At, dict | None]:
    """Where Order n stands, and the Run on it when it has one. ConfigError when GitHub has to say and does not."""
    k = desk.k
    k.runs.recover()
    a = order_ops.run_on(desk, n)
    if a is not None:
        return (At.WORK if runs.in_work(a) else At.RESUMES if _goes_on(k, a) else At.PAUSED), a
    rec = desk.items.get(n)
    if order_queue.done_here(desk, n, rec):
        return At.DONE, None
    try:
        issue = desk.gh.get_issue(n)
    except ConfigError:
        if rec["approved"]:
            return At.LINE, None  # every move from there begins on this machine
        raise
    if issue is None:
        raise runs.Refused(order_ops.order_problem(desk, n, None))
    if issue["state"] != "open":
        return (At.DONE if order_ops.done(issue) else At.DROPPED), None
    if rec["approved"]:
        return At.LINE, None
    return (At.FAILED if order_ops.FAILED_LABEL in issue["labels"] else At.OPEN), None


def _goes_on(k, a: dict) -> bool:
    try:
        asked = {a["id"]} if workflow_host.decision_maker(k).open_items(a["id"]) else set()
    except ConfigError:
        asked = set()
    return resuming.verdicts(k, [a], asked)[a["id"]].by_itself


# ====================================================================== the moves

def _halt(desk: desks.Desk, n: int, a: dict | None) -> dict | None:
    """The Run on held Order n once nothing works on it any more, however it ended; None when there is none. `a`: the one
    `stands` saw. Without one, one may have begun since."""
    a = desk.k.runs.get(a["id"]) if a else order_ops.run_on(desk, n)
    return desk.k.stop_run(a) if a and runs.in_work(a) else a


def _ending(a: dict) -> str:
    return brief(a["reason"].partition("\n")[0], 300)


def _drop(desk: desks.Desk, n: int, a: dict | None, why: str) -> tuple[int, str]:
    k, shown, arg = desk.k, desk.show(n), _arg(desk, n)
    desk.items.hold(n)
    a = _halt(desk, n, a)
    said = ""
    if a is not None:
        run = f"Run {a['number']}"
        try:
            landed = runs.is_succeeded(a) or runs.is_pending(a) and landing.line_of(a).landed(k, a)
        except ConfigError as e:
            return runs.EXIT_PAUSED, (f"SIA does not work on {shown} any more: {run} is stopped. {shown} is not closed yet, because "
                                      f"GitHub does not say whether the change of {run} is in ({brief(str(e), 200)}). Run "
                                      f"`sia order drop {arg}` again once it answers.")
        if landed and runs.is_pending(a):
            return runs.EXIT_REFUSED, (f"{shown} is not dropped: the change of {run} is in already. `sia resume {a['number']}` "
                                       "finishes the Order.")
        if landed:
            desk.items.let_go(n)
            return runs.EXIT_REFUSED, f"{shown} is not dropped: {run} ended before it could be stopped, and {shown} is done. {_ending(a)}"
        if runs.is_pending(a):
            reason = f"The decision maker dropped {shown}{f': {why}' if why else ''}."
            said = (f" {run} is given up, and its workspace is kept.{k.give_up(a, reason, reason)}"
                    + (" `sia serve` ends when a Run is stopped: start it again for the next Order." if _one_at_a_time(k) else ""))
    said += _settle_inbox(desk, n)
    try:
        desks.close(desk, n, f"The decision maker dropped this Order{f': {why}' if why else ''}. SIA does not do it.", None,
                    not_planned=True)
    except ConfigError as e:
        return runs.EXIT_PAUSED, (f"SIA does not work on {shown} any more, but {shown} is not closed yet ({brief(str(e), 200)}). "
                                  f"`sia order drop {arg}` again closes it.{said}")
    desk.items.let_go(n)
    k.record.event("order_dropped", a and a["id"], **desk.ref(n), why=why)
    return runs.EXIT_OK, f"{shown} is dropped: it is closed as not planned. `sia order back {arg}` opens it again.{said}"


def _hold(desk: desks.Desk, n: int, a: dict | None, why: str) -> tuple[int, str]:
    k, shown, arg = desk.k, desk.show(n), _arg(desk, n)
    desk.items.hold(n)
    a = _halt(desk, n, a)
    k.record.event("order_held", a and a["id"], **desk.ref(n))
    if a is None:
        try:
            desk.gh.remove_label(n, order_ops.READY)
            left = ""
        except ConfigError as e:
            left = f" On GitHub it still has the label {order_ops.READY} ({brief(str(e), 200)})."
        return runs.EXIT_OK, (f"Your approval of {shown} is taken back. SIA does not work on it until you say so: "
                              f"`sia approve {arg}`.{left}")
    run = f"Run {a['number']}"
    if not runs.is_pending(a):
        desk.items.let_go(n)
        return (runs.EXIT_REFUSED if runs.is_succeeded(a) else runs.EXIT_OK), \
            (f"{run} ended before it could be stopped, and {shown} is done. {_ending(a)}" if runs.is_succeeded(a) else
             f"{run} ended before it could be stopped, without doing {shown}: {_ending(a)} SIA takes it again only when you "
             f"approve it: `sia approve {arg}`.")
    if _goes_on(k, a):
        resuming.withdraw(k, a["id"])
        k.runs.end_segment(a, runs.Paused.stopped())
    return runs.EXIT_OK, (f"{run} is stopped and kept part-way. SIA does not go on with {shown} until you say so: "
                          f"`sia resume {a['number']}` goes on, `sia order drop {arg}` gives it up."
                          + (" Until then SIA starts nothing else, because it does one Run at a time."
                             if _one_at_a_time(k) else ""))


def _back(desk: desks.Desk, n: int, a: dict | None, why: str) -> tuple[int, str]:
    shown, arg = desk.show(n), _arg(desk, n)
    desk.items.set_approved(n, False)
    desk.items.let_go(n)
    try:
        for label in (order_ops.FAILED_LABEL, order_ops.READY):
            desk.gh.remove_label(n, label)
        desk.gh.reopen(n)
    except ConfigError as e:
        return runs.EXIT_PAUSED, f"{shown} is not open yet ({brief(str(e), 200)}). `sia order back {arg}` again opens it."
    desk.k.record.event("order_back", None, **desk.ref(n))
    return runs.EXIT_OK, f"{shown} is open again and waits for your yes: `sia approve {arg}`."


def _first(desk: desks.Desk, n: int, a: dict | None, why: str) -> tuple[int, str]:
    desks.put_first(desk, n)
    desk.k.record.event("order_first", None, **desk.ref(n))
    return runs.EXIT_OK, (f"{desk.show(n)} goes first: SIA takes it before the others that wait in line. It still waits for a free seat "
                          "and for the Orders it depends on.")


def _settle_inbox(desk: desks.Desk, n: int) -> str:
    """Nothing that asks whether to approve Order n needs an answer any more. Returns what there is to say."""
    k = desk.k
    ref = "" if desk.is_sia else desk.show(n)
    try:
        dm = workflow_host.decision_maker(k)
        gone = picking.settle_items(dm, n) if desk.is_sia else []
        for i in dm.open_items():
            # A Run waits for this one, so it gets its answer.
            if i.get("what") == decision.LABEL_APPROVAL and (i.get("issue"), i.get("ref") or "") == (n, ref) \
                    and dm.item(i["key"])["status"] == "open":
                dm.reply(i["number"], "reject", "The decision maker dropped this Order.")
                gone.append(i["number"])
        if desk.is_sia:
            for x in keeper.open_escalations(k):
                if x.get("key") == f"order:{n}":
                    keeper.mark_read(k, str(x["number"]))
    except ConfigError:
        return ""
    except decision.Damaged as e:
        return f"\n{e}"
    return picking.settled_text(gone)


def _one_at_a_time(k) -> bool:
    try:
        return k.config.checked().parallel_attempts == 1
    except ConfigError:
        return False


# ====================================================================== the table

Move = Callable[[desks.Desk, int, dict | None, str], tuple[int, str]]

_CLOSED = "{order} is closed. `sia order back {arg}` opens it again."
_IS_DONE = "{order} is done. To change what it did, open a new Order."
_STOPPED = "{order} is in work already: Run {run} is stopped part-way. "

MOVES: dict[str, dict[At, Move | str]] = {
    "drop": {**dict.fromkeys(At, _drop), At.DROPPED: _CLOSED, At.DONE: _IS_DONE},
    "hold": {
        At.OPEN: "{order} is not approved, so it waits for your yes already. `sia order drop {arg}` closes it.",
        At.LINE: _hold, At.WORK: _hold, At.RESUMES: _hold,
        At.PAUSED: "Nothing works on {order} now: Run {run} is stopped part-way and waits for you. `sia resume {run}` goes on "
                   "with it, `sia order drop {arg}` gives it up.",
        At.FAILED: "Nothing works on {order} now: it failed, and SIA takes it again only when you approve it. "
                   "`sia order drop {arg}` closes it.",
        At.DROPPED: _CLOSED, At.DONE: _IS_DONE,
    },
    "back": {
        At.OPEN: "{order} is open. `sia approve {arg}` has SIA do it.",
        At.LINE: "{order} is open and approved, and waits in line. `sia order first {arg}` puts it at the front.",
        At.WORK: "{order} is open, and Run {run} works on it.",
        At.RESUMES: "{order} is open. Run {run} on it is stopped part-way and goes on by itself.",
        At.PAUSED: "{order} is open. Run {run} on it is stopped part-way: `sia resume {run}` goes on with it.",
        At.FAILED: "{order} is open. It failed: `sia approve {arg}` has SIA try it again.",
        At.DROPPED: _back, At.DONE: _IS_DONE,
    },
    "first": {
        At.OPEN: "{order} does not wait in line yet: approve it first with `sia approve {arg}`.",
        At.LINE: _first,
        At.WORK: "{order} is in work already: Run {run} works on it.",
        At.RESUMES: _STOPPED + "It goes on by itself, before new work.",
        At.PAUSED: _STOPPED + "`sia resume {run}` goes on with it.",
        At.FAILED: "{order} failed, so it does not wait in line: approve it again first with `sia approve {arg}`.",
        At.DROPPED: _CLOSED, At.DONE: _IS_DONE,
    },
}


def _arg(desk: desks.Desk, n: int) -> str:
    """How the person writes this Order in a command."""
    return desk.show(n).lstrip("#")


def command(k, move: str, order: int | str, why: str = "") -> tuple[int, str]:
    """`sia order drop / hold / back / first <order>`."""
    try:
        name, n = desks.parse(order)
        desk = desks.named(k, name)
        at, a = stands(desk, n)
    except (ConfigError, runs.Refused) as e:
        return runs.EXIT_REFUSED, f"Nothing changed. {e}"
    does = MOVES[move][at]
    if isinstance(does, str):
        return runs.EXIT_REFUSED, does.format(order=desk.show(n), arg=_arg(desk, n), run=a and a["number"])
    return does(desk, n, a, brief(why.strip(), 500))
