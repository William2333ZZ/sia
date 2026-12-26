"""Looking at the projects' repositories while dispatching (protected Kernel, ADR-0027): no trouble in a project's
repository may hold up SIA's dispatch.

Reading a project (catching up on finishing steps, taking the next Order) talks to its GitHub, and a slow GitHub can
hang for minutes. So each project is read on a thread of its own. The dispatch loop waits at most
WAIT_SECONDS, does other work if the read is not done, and uses the result when it is. The thread only fetches data;
every Run is started by the dispatch loop.
A project whose Orders are in SIA's queue is looked at in the same way, for one thing: whether SIA may write in its
repository (desks.may_write). No Order for any project starts while it may not, or while that is not known.
Cannot connect, may not write, or any other error: only this one project stops, and it is read again a little later. After
TELL_AFTER_SECONDS of trouble in a row the decision maker is told once, and once more when it is good again.
Whether it is down now is kept in that desk's down.json. `sia status` reads it, and a restarted dispatcher does not
say it twice.
"""

from __future__ import annotations

import contextlib
import json
import threading
import time

from kernel import desks, filelock, order_queue, workflow_host
from kernel.records import brief

WAIT_SECONDS = 2  # the dispatch loop waits at most this long for a project's queue
FIRST_SECONDS = 10  # and, once, this much longer for the one where the person put an Order first
RETRY_SECONDS = 30  # read one that just failed again after this long
FRESH_SECONDS = 60  # Orders seen count only for this long, then read again
TELL_AFTER_SECONDS = 60  # tell the decision maker only after trouble lasts this long: GitHub often drops briefly


# ====================================================================== Down or not

def trouble(desk: desks.Desk) -> dict | None:
    """{"since", "why", "told", "public"}: SIA takes no Order for this project now; None when it does. public: because
    everyone could read what SIA writes there, which the person has not allowed. Once they have, that counts at once."""
    seen = _seen(desk)
    p = desks.registration(desk.k, desk.name, desk.repo)
    return None if seen and seen.get("public") and desks.may_write(p, private=False) else seen


def _seen(desk: desks.Desk) -> dict | None:
    """What the last look wrote down."""
    try:
        seen = json.loads(desk.down_file.read_text())
    except (OSError, ValueError):
        return None
    return seen if isinstance(seen, dict) and isinstance(seen.get("since"), (int, float)) else None


def trouble_text(desk: desks.Desk) -> str:
    """One sentence for `sia status`."""
    seen = trouble(desk)
    if seen is None:
        return ""
    at = time.strftime("%m-%d %H:%M", time.localtime(seen["since"]))
    return (f"{_words(desk, seen)[0]} since {at} ({desk.repo}). Its Orders are not dispatched for now; "
            f"SIA will try again by itself: {seen.get('why')}")


def settled_by(desk: desks.Desk, seen: dict) -> str:
    """The command with which the person ends this trouble; "" when SIA only has to try again."""
    return f"sia project public {desk.name} yes" if seen.get("public") else ""


def _words(desk: desks.Desk, seen: dict) -> tuple[str, str]:
    """What is wrong, and what to say once it is over."""
    if seen.get("public"):
        return f"SIA may not write in {desk.name}'s repository", f"SIA may write in {desk.name}'s repository again"
    p = desks.registration(desk.k, desk.name, desk.repo)
    what = f"{desk.name}'s {'repository' if p and not p.own_queue else 'queue'}"
    return f"{what} cannot be read", f"{what} can be read again"


def _bad(desk: desks.Desk, e: Exception) -> None:
    k, why, public = desk.k, brief(str(e) or type(e).__name__, 300), getattr(e, "public", False)
    seen = _seen(desk)
    if seen and seen.get("public") and not public and trouble(desk):
        return  # GitHub does not answer now, and what it said last still stands
    if seen is None or bool(seen.get("public")) != public:  # another reason, and another thing to do about it
        seen = {"since": time.time(), "told": False, **({"public": True} if public else {})}
        k.record.event("project_not_writable" if public else "github_unavailable", None, project=desk.name, error=why)
    seen["why"] = why
    if not seen.get("told") and time.time() - seen["since"] >= TELL_AFTER_SECONDS:
        seen["told"] = True
        workflow_host.decision_maker(k).report(
            f"{_words(desk, seen)[0]} ({desk.repo}). Its Orders are not dispatched for now; "
            f"SIA and the other projects go on, and SIA keeps trying again by itself. Reason: {why}")
    desk.down_file.parent.mkdir(parents=True, exist_ok=True)
    filelock.replace_text(desk.down_file, json.dumps(seen, ensure_ascii=False))


def _good(desk: desks.Desk) -> None:
    seen = _seen(desk)
    if seen is None:
        return
    desk.down_file.unlink(missing_ok=True)
    desk.k.record.event("project_queue_back", None, project=desk.name)
    if seen.get("told"):
        workflow_host.decision_maker(desk.k).report(
            f"{_words(desk, seen)[1]} ({desk.repo}). Its Orders are dispatched again.")


def look(desk: desks.Desk, taken=(), want: bool = True) -> tuple[dict | None, bool]:
    """Read one project: catch up on finishing steps and, when want, take the next Order that can be done. Returns
    (Order, whether the read worked). Never raises."""
    try:
        desks.catch_up(desk)
        if not want:
            return None, True
        desk.check_writable()
        item = order_queue.take_next(desk, taken)
        _good(desk)
        return item, True
    except Exception as e:  # noqa: BLE001 -- no trouble in a project may affect SIA's dispatch
        try:
            _bad(desk, e)
        except Exception:  # noqa: BLE001 -- cannot even record it (disk full): still no effect
            pass
        return None, False


def may_start(desk: desks.Desk) -> bool:
    """Whether an Order in SIA's queue for this project may start: SIA may write in its repository. Recorded and told as in
    look. Never raises."""
    try:
        desk.check_writable()
        _good(desk)
        return True
    except Exception as e:  # noqa: BLE001 -- as in look
        with contextlib.suppress(Exception):
            _bad(desk, e)
        return False


# ====================================================================== For the dispatch loop

class _Look:
    def __init__(self, desk: desks.Desk, taken: set[int], want: bool, own: bool) -> None:
        self.desk, self.item, self.ok, self.awaited = desk, None, False, False
        self.thread = threading.Thread(target=self._run, args=(set(taken), want, own), daemon=True)
        self.thread.start()

    def _run(self, taken: set[int], want: bool, own: bool) -> None:
        self.item, self.ok = look(self.desk, taken, want) if own else (None, may_start(self.desk))


class Queues:
    """Every project the dispatcher looks at."""

    def __init__(self, k) -> None:
        self.k = k
        self.desks: dict[str, desks.Desk] = {}  # projects with a queue of their own
        self.others: dict[str, desks.Desk] = {}  # projects whose Orders are in SIA's queue
        self._looking: dict[str, _Look] = {}
        self._found: dict[str, tuple[float, dict]] = {}
        self._after: dict[str, float] = {}  # ones that just failed: read again only at this moment
        self._awaited: dict[str, float] = {}  # when the person put the Order first that the loop waited longer for

    def refresh(self) -> None:
        """Follow the current registration; reuse desks whose registration did not change."""
        had = {**self.others, **self.desks}
        here = {d.name: had[d.name] if d.name in had and had[d.name].repo == d.repo
                else desks.for_dispatch(self.k, d.name, d.repo) for d in desks.of_projects(self.k)}
        own = {d.name for d in desks.own_queues(self.k)}
        self.desks = {name: d for name, d in here.items() if name in own}
        self.others = {name: d for name, d in here.items() if name not in own}

    @property
    def pending(self) -> bool:
        """Some read is not done yet, or is done and the dispatch loop has not taken it."""
        return bool(self._looking)

    def collect(self) -> bool:
        """Take in the reads that are done. Returns whether there is now an Order to start: a new one, or one in SIA's queue
        that waited for what this read says (takes)."""
        new = False
        for name, x in list(self._looking.items()):
            if x.thread.is_alive():
                continue
            del self._looking[name]
            if (self.desks.get(name) or self.others.get(name)) is not x.desk:
                continue  # the registration changed during the read: it does not count
            if not x.ok:
                self._after[name] = time.monotonic() + RETRY_SECONDS
            if x.item is not None:
                self._found[name] = (time.monotonic(), x.item)
            new = new or x.item is not None or x.ok and x.awaited
        return new

    def forget(self) -> None:
        """An Order was approved or moved, so what was found may not be the next one any more."""
        self._found.clear()

    def _start(self, desk: desks.Desk, taken: set[int], want: bool) -> bool:
        if desk.name in self._looking or time.monotonic() < self._after.get(desk.name, 0):
            return False
        self._looking[desk.name] = _Look(desk, taken, want, desk.name in self.desks)
        return True

    def takes(self, project: str | None) -> bool:
        """Whether an Order in SIA's queue for this project may start now (may_start). Waits a little for the answer; one
        that comes later is taken in by collect. True for SIA's own."""
        desk = self.others.get(project)
        if desk is None:
            return True
        self._start(desk, set(), False)
        x = self._looking.get(project)
        if x is None:
            return False  # it said no a moment ago
        if not x.awaited:  # once for each look, however many Orders ask
            x.thread.join(WAIT_SECONDS)
        x.awaited = x.awaited or x.thread.is_alive()
        return not x.thread.is_alive() and x.ok

    def next(self, doing: list[dict], seated=None, item: dict | None = None) -> dict | None:
        """The next Order, given SIA's own next one (item): the one the person put first last, else SIA's, else a
        project's by name. doing: Runs not ended yet; seated(project name): whether it has a free seat now."""
        for d in self.others.values():  # also with no Order for it: the person hears of it before they write one
            self._start(d, set(), False)
        now = order_queue.front(self.k, item)
        mine = [d for d in self.desks.values() if (seated is None or seated(d.name)) and d.items.latest_first() > now]
        deadline = time.monotonic() + WAIT_SECONDS
        for x in [self._looking[d.name] for d in mine
                  if not self._fresh(d) and self._start(d, desks.on(d, doing), True)]:
            x.thread.join(max(0.0, deadline - time.monotonic()))
        self._await_first(mine)
        self.collect()
        for d in mine:
            if self._fresh(d) and not self._still(d, self._found[d.name][1], doing):
                del self._found[d.name]
        item = max([item, *(self._found[d.name][1] for d in mine if self._fresh(d))],
                   key=lambda i: order_queue.front(self.k, i))
        if item and "desk" in item:
            del self._found[item["desk"]]
        return item

    def _await_first(self, mine: list[desks.Desk]) -> None:
        """Without this a project that answers slowly loses the place at the front to one that answers at once. Only
        once for each place given, so an Order there that cannot start yet does not slow the others down."""
        desk = max(mine, key=lambda d: d.items.latest_first(), default=None)
        since = desk.items.latest_first() if desk else 0.0
        if since and desk.name in self._looking and self._awaited.get(desk.name) != since:
            self._awaited[desk.name] = since
            thread, deadline = self._looking[desk.name].thread, time.monotonic() + FIRST_SECONDS
            while thread.is_alive() and time.monotonic() < deadline and not self.k.stop_requested():
                thread.join(0.2)

    def _fresh(self, desk: desks.Desk) -> bool:
        return time.monotonic() - self._found.get(desk.name, (-1e9, None))[0] < FRESH_SECONDS

    def _still(self, desk: desks.Desk, item: dict, doing: list[dict]) -> bool:
        """Whether anything changed since the read: someone is doing it, the approval was withdrawn, it was locked
        again, or the registration moved to another repository."""
        if item["number"] in desks.on(desk, doing) or item["repo"] != desk.repo:
            return False
        try:
            rec = desk.items.get(item["number"])
        except (OSError, ValueError) as e:
            _bad(desk, e)
            return False
        lock = rec.get("lock") or {}
        return bool(rec.get("approved")) and (lock.get("title"), lock.get("body")) == (item["title"], item["body"])

    def chores(self) -> None:
        """Catch up in the background on finishing steps that did not get done."""
        for d in self.desks.values():
            if desks.todo_list(d):
                self._start(d, set(), False)
