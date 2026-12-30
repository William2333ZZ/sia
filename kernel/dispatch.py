"""An Order's way into a Run (protected Kernel), for the serve loop in kernel/parallel.py.

- `doing`: the Runs that hold their Order, so an Order never gets a second unfinished Run;
- `begin`: an Order becomes a new Run;
- `in_line`: whose approved Orders wait for their Run;
- `nothing_to_do`: why the loop takes no Order any more.
"""

from __future__ import annotations

from kernel import desks, gates, landing, project_queues, runs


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


def in_line(k) -> set[str]:
    """The Agencies with an approved Order that no Run has taken. The approval of one that is done can still be there."""
    taken = [a for a in k.runs.all() if runs.unfinished(a) or runs.is_succeeded(a)]
    return {(rec.get("lock") or {}).get("project") or desk.name for desk in desks.every(k)
            for n, rec in desk.items.load().items() if rec.get("approved") and int(n) not in desks.on(desk, taken)}


HELD = "What you approved waits for something else first: `sia status` shows what is in line."


def nothing_to_do(k) -> str:
    """What the serve loop says when it ends by itself and no seat is kept from the Orders in line."""
    return gates.pause_text(k) or "\n".join([
        f"{HELD} Nothing else is left to do, so SIA stops." if in_line(k) else
        "No approved work is left to do. SIA stops and waits for you to approve new work (`sia approve <number>`).",
        *(x for d in desks.of_projects(k) if (x := project_queues.trouble_text(d)))])
