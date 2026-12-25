"""Dispatching Orders (protected Kernel): what both serve loops decide alike, and the serial serve loop.

`sia serve` runs one of two loops. With `parallel_attempts` above 1 it is the pool in kernel/parallel.py (worker
processes, seats, dispatch gates, the keeper); otherwise it is `serve` here: one Run at a time in this process,
stopping when nothing is left to do or on a failure streak. The two loops write different events and reports, so
they stay two; what they decide alike is here and used by both:

- `doing`: the Runs that hold their Order, so an Order never gets a second unfinished Run;
- `begin`: an Order becomes a new Run;
- `settle`: after a Run is driven, its Order is closed or marked failed (`order_queue.settle_item`).
"""

from __future__ import annotations

from kernel import desks, gates, landing, order_queue, project_queues, runs, workflow_host
from kernel.limits import ConfigError


def doing(k, live=()) -> list[dict]:
    """The Runs that hold their Order: not finished yet (waiting, paused, landing), or `live` in this dispatcher."""
    return [a for a in k.runs.current(also=live) if runs.unfinished(a) or a["id"] in live]


def begin(k, cfg, item: dict) -> dict | None:
    """The Order `item` becomes a new Run (landing.start), its pick recorded. None when the person took it back after
    it was picked. A move looks for a Run after it wrote the person's word, and this looks at that word after it saved
    the Run: one of the two always sees the other."""
    picked, n = desks.of_order(k, item), item["number"]
    if not picked.items.get(n)["approved"]:
        return None
    k.record.event("work_picked", None, **picked.ref(n))
    a = landing.start(k, f"{picked.show(n)} {item['title']}", cfg, item)
    rec = picked.items.get(n)
    if not rec["approved"]:
        k.runs.end_segment(a, runs.Finished.abandoned(f"You took {picked.show(n)} back before this Run did anything."))
        return None
    if rec.get("first"):
        picked.items.put_first(n, None)
    return a


def _next(k, desk, others: list) -> dict | None:
    """The next Order over all queues: the one the person put first last, else SIA's own, else a project's by name."""
    item = order_queue.take_next(desk)
    for d in others:
        if d.items.latest_first() > order_queue.front(k, item):
            found, _ = project_queues.look(d, desks.on(d, doing(k)))
            item = max(item, found, key=lambda i: order_queue.front(k, i))
    return item


def nothing_to_do(k) -> str:
    """What a serve loop says when it ends by itself."""
    return gates.pause_text(k) or \
        "No approved work is left to do. SIA stops and waits for you to approve new work (`sia approve <number>`)."


def settle(k, a: dict, text: str) -> str:
    """After the Run `a` is driven: the Order it was for is closed or marked failed, read from the Run as saved now.
    `text` is the Run's report; returns what to add to it."""
    return order_queue.settle_item(k, k.runs.get(a["id"]), text) if desks.where(a) else ""


def serve(k) -> tuple[int, str]:
    """The serial serve loop: the next Order, driven to its end in this process, then the next, until none is left."""
    try:
        cfg, adapter = k.config.startable(k)
        desk, dm = desks.sia(k), workflow_host.decision_maker(k)
        _ = desk.gh  # a wrong config is refused here
        k.lock()
    except (ConfigError, runs.Refused) as e:
        k.record.event("start_refused", None, request="serve", reason=str(e))
        return runs.EXIT_REFUSED, str(e)
    done, failed = [], []
    k.record.event("serve_started", None)
    while True:
        others = desks.own_queues(k)
        desks.catch_up(desks.sia(k))  # GitHub writes left undone at the end: retried until done (ADR-0021); a project's in look
        try:
            k.preflight(cfg)
        except runs.Refused as e:
            return runs.EXIT_REFUSED, str(e)
        try:
            item = _next(k, desk, others)
        except ConfigError as e:  # still no GitHub after a few retries (#39)
            so_far = ([("Done this round: " + order_queue.names(done))] if done else []) + \
                     ([("Not done this round: " + order_queue.names(failed))] if failed else [])
            return runs.EXIT_PAUSED, "\n".join([order_queue.github_down(k, e), *so_far])
        if item is None or gates.person_pause(k):
            break
        run = begin(k, cfg, item)
        if run is None:
            continue
        code, text = landing.drive(k, run, cfg, adapter)
        a = k.runs.all()[-1]
        text += order_queue.settle_item(k, a, text)
        if runs.is_succeeded(a):
            done.append(desks.where(a))
        elif runs.is_failed(a):
            failed.append(desks.where(a))
            # Failed in a row (ADR-0021): stop dispatching, wait for the decision maker's `sia unpause`. Only the failures gates count here, so
            # the picking gate is left out.
            closed = {p: g for p, g in gates.paused(k, cfg, None).items() if g.kind == "failures"}
            if closed:
                gates.announce(k, closed)
                why = "\n".join(gates.text(g) for g in closed.values())
                dm.report(why)
                k.record.event("dispatch_paused", None, program=next(iter(closed)), gate="failures")
                return runs.EXIT_PAUSED, text + "\n\n" + why
        else:
            return code, text
    lines = [nothing_to_do(k)]
    if done:
        lines.append("Done this round: " + order_queue.names(done))
    if failed:
        lines.append("Not done this round: " + order_queue.names(failed))
    report = "\n".join(lines)
    dm.report(report)
    k.record.event("idle", None, **order_queue.settled(done, failed))
    return runs.EXIT_OK, report
