"""Orchestrator ops that write Orders (protected Kernel): submit a spec or tickets, amend, file an issue, suggest
a label, open a pull request.

`approve_and_lock` approves an Order and locks its text; the ops above use it, and so do `sia approve` (`approve`),
the keeper and picking.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import suppress

from kernel import decision, desks, runs, triage, workflow_host
from kernel.limits import ConfigError
from kernel.records import exactly_now


READY = "ready-for-agent"
FAILED_LABEL = "sia-failed"
TAKEN_BACK = "taken back"  # the memo of a yes that came to nothing (desks.TakenBack); other memos hold a sentence
CHANGED = ":changed"  # added to an inbox item's key each time it is asked again, because the Order it shows has changed
LONGEST_ORDER = 60_000  # characters. GitHub takes 65,536, and a note from the decision maker comes on top
TRIAGE_LABELS = ("needs-triage", "needs-info", READY, "ready-for-human", "wontfix")


def failed(rec: dict, issue: dict) -> bool:
    """Whether the last Run on an Order failed and the person has not said yes since. SIA's record of it (desks.Items)
    decides. The label on GitHub tells people. It can come late or never, so SIA goes by it only for a failure that the
    record does not know, and never against a yes."""
    return bool(rec.get("failed")) or not rec.get("approved") and FAILED_LABEL in (issue.get("labels") or ())


def without_yes(desk: desks.Desk, records: dict[int, dict], issues: list[dict] | None) -> Iterator[tuple[int, str, bool]]:
    """The open Orders in this queue that need the person's yes: (which one, its title, whether it failed). issues: the
    queue; None where GitHub holds it. It is not asked here, and of the Orders there only those that failed are recorded."""
    if issues is None:
        for n, rec in records.items():
            lock = rec.get("lock") or {}
            if rec.get("failed") and not (desk.is_sia and _from_before_github(desk.k, n, lock)):  # a project's are apart by its repository already
                yield n, lock.get("title") or "", True
        return
    proposed = workflow_host.filed_by(desk.k, desk.name)
    for issue in issues:
        n, rec = issue["number"], records.get(issue["number"], {})
        if issue["state"] == "open" and n not in proposed and not rec.get("approved"):
            yield n, issue["title"], failed(rec, issue)


def _from_before_github(k, n: int, lock: dict) -> bool:
    """Whether Order n is one that SIA's own queue had while it was on this computer. On GitHub that number names something else, and a yes would be
    to that. lock: its text as it was approved."""
    with suppress(ConfigError):  # that file is broken
        was = desks.Desk(k, old=True).gh.get_issue(n)
        return was is not None and all(was[x] == lock.get(x) for x in ("title", "body"))
    return False


def asks_for_yes(failed: bool) -> str:
    """What the person is asked about such an Order."""
    return "It failed. Try it again?" if failed else "Approve this Order?"


def approve_and_lock(desk: desks.Desk, n: int, why: str, attempt: str | None, note: str = "",
                     by: tuple[str, ...] = desks.BY_PERSON,
                     expect: str | None = None, screened: str | None = None, said: str | None = None) -> None:
    """The decision maker has approved: lock the current text, record it as approved, label it ready-for-agent.
    A note written with the approval goes first into a last section of the body, "the note from the approval", and
    then the body is locked: the implementer and the reviewer read only the locked body, never the Order's comments
    (live #357, #358, #363: notes written as comments never reached the implementer).
    expect: the fingerprint of this Order when the approving side screened it (keeper.item_digest, ADR-0026). When
    given it is checked: if what is fetched now is not that copy, raise ItemChanged and lock nothing. What is locked
    is always the copy that was screened.
    screened: the same kind of fingerprint, for the copy the inbox item showed or the triage agent read; also allowed
    on an Order with a project label (a changed label locks nothing either).
    said: when the person said this yes; None when it is not their own. On an Order they took back, only a yes they
    gave since counts: with any other raise TakenBack and lock nothing."""
    k, gh = desk.k, desk.gh
    issue = gh.get_issue(n)
    why_not = desks.why_not_worked_on(desk, issue) or desks.wrong_queue(desk, issue)
    if why_not:
        raise ConfigError(f"{desk.show(n)} not approved: {why_not}.")
    if not desk.items.takes_yes(n, said):
        raise desks.TakenBack(desks.taken_back(desk, n))
    if expect is not None:
        from kernel import keeper
        if issue is None or keeper.item_digest(issue) != expect or keeper.project_labels(issue):
            raise desks.ItemChanged(f"The title, body or project label of #{n} changed after the keeper approved it. The Kernel did not lock it")
    if screened is not None and issue is not None:
        from kernel import keeper
        # A try that was cut off may have written the approval's own note into the body already: that is no change.
        without_note = {**issue, "body": desks.without_note(issue["body"], note, by)}
        if screened not in (keeper.item_digest(issue), keeper.item_digest(without_note)):
            raise desks.ItemChanged(f"The title, body or project label of {desk.show(n)} changed after its approval was asked for. The Kernel did not lock it")
    if issue is None:
        raise ConfigError(f"{desk.show(n)} not approved: it does not exist, or was not opened by a trusted account.")
    body = desks.with_note(issue["body"], note, by)
    if body != issue["body"]:
        gh.edit_body(n, body)
    version = desk.items.approve(n, issue["title"], body, why, desk.project_of(issue.get("labels")), said,
                                 lambda run: runs.is_failed(run_over(desk, n, run) or {}))
    if version is None:  # taken back since the look above
        raise desks.TakenBack(desks.taken_back(desk, n))
    k.record.event("item_locked", attempt, **desk.ref(n), version=version, reason=why)
    workflow_host.warn_kernel_reach(desk, attempt, n, body, "locking", issue.get("labels"))
    desks.put(desk, attempt, "add_label", n, label=READY)
    k.record.event("item_approved", attempt, **desk.ref(n))


def _moved(k, a: dict) -> desks.Desk | None:
    """This Run's Order is still filed in the SIA repository, and its project now has its own queue (work started before the switch): that project's desk."""
    name = _own_project(a)[0]
    return next((d for d in desks.own_queues(k) if d.name == name), None) if name and not a.get("order") else None


def _approve_and_lock(k, gh, n: int, *args, **kw) -> None:
    """Old entry point, for existing tests only: approve_and_lock on the SIA desk (the gh given is not used)."""
    approve_and_lock(desks.sia(k), n, *args, **kw)


def order_problem(desk: desks.Desk, n: int, issue: dict | None) -> str:
    """What about Order n itself, as fetched now, keeps it from being approved; "" when nothing does."""
    if issue is None and desk.here:
        return f"there is no {desk.show(n)}. `sia order list` shows the Orders."
    if issue is None:
        return (f"{desk.show(n)} does not exist, or was not opened by a trusted account"
                " (only the repository owner and the accounts in the Kernel config's github.trusted_authors count, ADR-0036).")
    if issue["state"] != "open":
        return (f"{desk.show(n)} is done and closed. To change it, open a new Order." if done(desk, n, issue) else
                f"{desk.show(n)} is closed. `sia order back {desk.show(n).lstrip('#')}` opens it again.")
    why = desks.wrong_queue(desk, issue)
    return f"{desk.show(n)}: {why}." if why else ""


def take_label_off(desk: desks.Desk, n: int) -> None:
    """Order n is not a failed one any more. Its record says so, so a label that GitHub keeps holds up nothing."""
    with suppress(ConfigError):
        desk.gh.remove_label(n, FAILED_LABEL)


def done(desk: desks.Desk, n: int, issue: dict) -> bool:
    """Whether SIA did this closed Order, which its last Run says. "Completed" alone does not: Kernels from before
    `sia order` closed the Orders that were turned down that way too, and so may the person."""
    last = last_run(desk, n)
    return issue.get("state_reason") == "completed" and last is not None and runs.is_succeeded(last)


def last_run(desk: desks.Desk, n: int) -> dict | None:
    """The last Run on Order n; None when there was none."""
    return next((a for a in reversed(desk.k.runs.all()) if desks.where(a) == (desk.name, n)), None)


def run_on(desk: desks.Desk, n: int) -> dict | None:
    """The Run that has not ended on Order n; None when there is none."""
    return next((a for a in reversed(desk.k.runs.all()) if desks.where(a) == (desk.name, n) and runs.unfinished(a)), None)


def run_over(desk: desks.Desk, n: int, run: str | None) -> dict | None:
    """The Run of this name, when it did Order n and has succeeded or failed; else None. When a record was lost, its
    name can be that of a Run on another Order by now. One that an old Kernel ended says nothing about its Order."""
    try:
        a = desk.k.runs.get(run) if run else None
    except (OSError, ValueError):
        return None
    if a is None or desks.where(a) != (desk.name, n) or runs.unfinished(a) or runs.is_abandoned(a):
        return None
    return a


def _run_in_the_way(desk: desks.Desk, n: int, note: str) -> str:
    """Why approving Order n again does nothing for the Run on it; "" when no Run is in the way."""
    held = desk.items.held(n)
    a = run_on(desk, n) if held or note else None
    if a is None:
        return ""
    return (f"you hold {desk.show(n)}, and Run {a['number']} on it is kept part-way. `sia resume {a['number']}` goes on with it."
            if held else
            f"Run {a['number']} works on {desk.show(n)} already, from the text as you approved it, so a note would not reach it.")


def why_not_approvable(desk: desks.Desk, n: int, issue: dict | None) -> str:
    """Why `sia approve n` would be refused now; "" when it would not."""
    if problem := order_problem(desk, n, issue):
        return problem
    why = desks.why_not_worked_on(desk, issue)
    return f"{desk.show(n)}: {why}." if why else ""


def approve(k, numbers: list, note: str = "", starts: str = "") -> tuple[bool, str]:
    """The decision maker's command `sia approve N ...`: approve and lock these Orders. N is a SIA number, or a project number like my-app#3.
    note: becomes part of the locked text of each. starts: the command that starts SIA, for somebody who approves while it does not run.
    Returns whether all are approved, and what to say. One that the person took back while this works is left out, because that word
    came later."""
    said = exactly_now()  # before the first look at GitHub, which can take long
    chosen = []
    for text in numbers:
        name, n = desks.parse(text)
        desk = desks.named(k, name)
        issue = desk.gh.get_issue(n)
        if why_not := why_not_approvable(desk, n, issue) or _run_in_the_way(desk, n, note):
            return False, f"Not approved: {why_not}" + (
                "" if issue or desk.here else
                " To do what someone else asked, open an Order of your own that says it clearly, and approve that one.")
        chosen.append((desk, n, issue))
    from kernel import advice
    if changed := [desk.show(n) for desk, n, issue in chosen if desk.is_sia and advice.outdated(k, n, issue)]:
        them = "it" if len(changed) == 1 else "them"
        return False, (f"Not approved: {' and '.join(changed)} changed after SIA said what it would answer. Read {them} again. "
                       f"If you still want {them}, run this again.")
    ok, can_start, lines = True, False, []
    for desk, n, issue in chosen:
        try:
            approve_and_lock(desk, n, "approved by the decision maker", None, note=note, said=said)
        except desks.TakenBack as e:
            ok = False
            lines.append(f"Not approved: {e}.")
            continue
        take_label_off(desk, n)
        waits = desks.project_problem(k, {"project": desk.project_of(issue.get("labels"))})
        can_start = can_start or not waits
        lines.append(f"{desk.show(n)} approved and locked" + ("." if desk.is_sia else f": \"{issue['title']}\" {f'for {desk.name}' if desk.here else f'in {desk.repo}'}.")
                     + (f" It cannot start now: {waits[:1].lower()}{waits[1:]}." if waits else ""))
    if starts and can_start and not k.is_there():
        lines.append(f"SIA is not running, so nothing starts yet. `{starts}` starts it.")
    return ok, "\n".join(lines)


def as_shown(desk: desks.Desk, n: int, issue: dict) -> str:
    """Order n's title and whole text, for the inbox item that approves it: only the Order's own lines start with "│ ",
    and its title is one line, so that no Order can write a line of the item."""
    return f"{desk.show(n)} {triage.said(' '.join((issue.get('title') or '').split()))}\n{triage.quoted(issue.get('body') or '')}"


def _approve_as_shown(k, a: dict, desk: desks.Desk, orders: dict[str, int], ask, lock) -> tuple[bool, str, list[int]]:
    """Ask for the approval of these Orders, and lock each only while it is still what was asked about. One whose title,
    body or project label changed since is asked about again, as it is then, as often as it takes; the others stay approved.
    orders: {what its memos are called: its number}. ask(issues, again, changed) puts them to the decision maker, with
    `again` added to the item's key and `changed`, why they are asked about again: (approved, note). lock(n, note, again,
    the fingerprint of what was asked about) locks one. Returns (all approved, the last note, those turned down). One
    that the person took back after their yes counts as turned down."""
    from kernel import keeper
    back: list[int] = []
    again = changed = nth = ""  # nth goes before the name of an Order, which an agent chose: no two memos are called the same
    while True:
        issues = {n: desk.gh.get_issue(n) or {} for n in orders.values()}
        seen = {of: workflow_host.once(k, a, f"screened{nth}{of}", lambda: keeper.item_digest(issues[n])) for of, n in orders.items()}
        ok, note = ask(issues, again, changed)
        if not ok:
            return False, note, [*back, *orders.values()]

        def why_changed(of: str, n: int) -> str:
            try:
                lock(n, note, again, seen[of])
            except desks.ItemChanged as e:
                k.record.event("order_changed_after_screening", a["id"], **desk.ref(n))
                return str(e)
            except desks.TakenBack as e:
                k.record.event("order_answer_left", a["id"], **desk.ref(n), approved=True, why=str(e))
                return TAKEN_BACK
            return ""
        why = {of: workflow_host.once(k, a, f"changed{nth}{of}", lambda: why_changed(of, n)) for of, n in orders.items()}
        back += [n for of, n in orders.items() if why[of] == TAKEN_BACK]
        orders = {of: n for of, n in orders.items() if why[of] not in ("", TAKEN_BACK)}
        if not orders:
            return not back, note, back
        again, nth, changed = again + CHANGED, str(int(nth or 1) + 1), ". ".join(why[of] for of in orders)


def _when_said(dm, key: str) -> str | None:
    """When the person said yes to this inbox item; None when the yes is not their answer to it. Without an inbox they answer on the spot."""
    if hasattr(dm, "decided_by") and dm.decided_by(key) != "human":
        return None
    return (dm.item(key) or {}).get("answered_at") or exactly_now()


def _own_project(a: dict) -> tuple[str | None, tuple[str, ...]]:
    """(which project this Run belongs to, the labels the Orders it files must carry): follow-ups and sub-Orders of a
    project Run belong to the same project (ADR-0025)."""
    from kernel import projects
    if a.get("kind") != projects.KIND:
        return None, ()
    name = a["project"]["name"]
    if a.get("order"):  # filed in the project's own repository: no need to point at it
        return name, ()
    return name, (projects.LABEL_PREFIX + name,)


def _said(note: str) -> str:
    return f" The decision maker's note: {note}" if (note or "").strip() else ""


def _not_moved(k, a) -> None:
    """The project now uses its own queue: this Run no longer files specs or locked Orders in the SIA repository, and
    no longer asks the decision maker to approve them."""
    other = _moved(k, a)
    if other is not None:
        raise workflow_host.OpError(f"The Orders of project {other.name} are now filed in {other.repo}. None are filed or "
                                    "approved for it in SIA's own queue. File what is not done yet as a follow-up Order with "
                                    "file_issue: the Kernel files it there, and the decision maker approves it there.")


def op_submit_spec(k, a, op):
    c = runs.ctx(a)
    desk = desks.of_run(k, a)
    _not_moved(k, a)
    gh, dm = desk.gh, workflow_host.decision_maker(k)
    spec = op.get("spec") if isinstance(op.get("spec"), dict) else {}
    title, body = workflow_host.text(spec, "title", 300), workflow_host.text(spec, "body")
    item = desks.order_of(c)
    if item:
        body = f"Part of #{item['number']}\n\n{body}"
    n = workflow_host.once(k, a, "issue" if desk.is_sia else "made", lambda: gh.create_issue(title, body, labels=("sia-spec", *_own_project(a)[1])))
    ok, note = dm.approve(decision.SPEC, f"{desk.show(n)} {title}\n\n{body}", workflow_host.key(a, "spec"), **desk.ref(n))
    workflow_host.once(k, a, "trace", lambda: workflow_host.trace(k, a, n, workflow_host.key(a, "spec"), f"spec #{n}", ok, note))
    if ok:
        version = desk.items.lock(n, title, body, "the decision maker approved the spec", _own_project(a)[0])
        k.record.event("item_locked", a["id"], **desk.ref(n), version=version, reason="the decision maker approved the spec")
    return ok, {"issue": n, "approved": ok, "note": note}, \
        (f"The decision maker approved spec #{n}. It is locked." + _said(note)
         if ok else f"The decision maker did not approve spec #{n}: {note}")


def op_submit_tickets(k, a, op):
    desk = desks.of_run(k, a)
    _not_moved(k, a)
    gh, dm = desk.gh, workflow_host.decision_maker(k)
    parent = workflow_host.number(op, "parent")
    tickets = op.get("tickets")
    if not isinstance(tickets, list) or not tickets or len(tickets) > 50:
        raise workflow_host.OpError("tickets must be a list of 1 to 50 items")
    keys: dict[str, int] = {}
    plan = []
    for t in tickets:
        if not isinstance(t, dict):
            raise workflow_host.OpError("each ticket must be an object")
        key = workflow_host.text(t, "key", 100)
        if key in keys or key in (p[0] for p in plan):
            raise workflow_host.OpError(f"two tickets have the key {key!r}")
        deps = t.get("blocked_by") or []
        known = [p[0] for p in plan]
        if not isinstance(deps, list) or any(d not in known for d in deps):
            raise workflow_host.OpError(f"blocked_by of ticket {key!r} may name only tickets listed before it")
        plan.append((key, workflow_host.text(t, "title", 300), workflow_host.text(t, "body"), deps))

    for key, title, body, deps in plan:  # filed one at a time: if a resume follows an error, those filed are not filed again
        keys[key] = workflow_host.once(k, a, f"issue:{key}", lambda: gh.create_issue(
            title, f"Part of #{parent}\n\n{body}", labels=("sia-ticket", *_own_project(a)[1]),
            blocked_by=tuple(keys[d] for d in deps)))

    def ask(issues: dict, again: str, changed: str) -> tuple[bool, str]:
        item = workflow_host.key(a, "tickets") + again
        shown = [f"Orders split from spec {desk.show(parent)}, each with its whole text:" + (f"\nAsked again: {changed}." if changed else ""),
                 *(as_shown(desk, n, issue) for n, issue in issues.items())]
        ok, note = dm.approve(decision.ORDERS, "\n\n".join(shown), item, shows_orders=True, **desk.ref(parent))
        workflow_host.once(k, a, "trace" + again, lambda: workflow_host.trace(k, a, parent, item, f"Orders split from spec #{parent}", ok, note))
        return ok, note

    def lock(n: int, note: str, again: str, seen: str) -> None:
        approve_and_lock(desk, n, "the decision maker approved the Orders", a["id"], screened=seen,
                         said=_when_said(dm, workflow_host.key(a, "tickets") + again))

    ok, note, refused = _approve_as_shown(k, a, desk, {f":{key}": n for key, n in keys.items()}, ask, lock)
    listing = ", ".join(f"#{keys[key]} {title}" for key, title, _, _ in plan if ok or keys[key] in refused)
    return ok, {"issues": keys, "approved": ok, "note": note}, \
        (f"The decision maker approved these Orders: {listing}. They are locked." + _said(note) if ok
         else f"The decision maker did not approve these Orders: {listing}. {note}" + ("" if len(refused) == len(keys) else "\nThe others are approved and locked."))


def op_amend(k, a, op):
    c = runs.ctx(a)
    desk = desks.of_run(k, a)
    gh, dm = desk.gh, workflow_host.decision_maker(k)
    n = workflow_host.number(op, "issue")
    body = workflow_host.text(op, "body")
    reason = op.get("reason")
    if (desks.order_of(c) or {}).get("number") != n:
        raise workflow_host.OpError(f"only the locked text of the Order this Run works on can be changed, and #{n} is not that Order")
    if not desk.items.get(n).get("lock"):
        raise workflow_host.OpError(f"#{n} is not locked, so it needs no amend")
    if len(body) > LONGEST_ORDER:  # said before a person is asked for what could not be done
        raise workflow_host.OpError(f"the changed text of an Order can have {LONGEST_ORDER:,} characters at most, and that of #{n} has more")
    if not isinstance(reason, str) or not reason.strip():
        k.record.event("amend_refused", a["id"], **desk.ref(n), why="no reason given")
        return False, {"issue": n}, f"A change to the locked Order #{n} needs a reason. Without one the Kernel does not ask the decision maker."

    def stands() -> dict:
        issue = gh.get_issue(n) or {}
        return {"title": issue.get("title") or "", "body": issue.get("body") or ""}

    def replace(asked: dict, new: str) -> bool:
        if stands() not in (asked, {**asked, "body": new}):  # the new text stands there when this step was cut off right after it
            k.record.event("order_changed_after_screening", a["id"], **desk.ref(n))
            return False
        gh.edit_body(n, new)
        return True

    # A yes writes over what stands on GitHub, where people edit too. So it counts only while that is what it was asked about.
    lock, key, again = desk.items.get(n)["lock"], workflow_host.key(a, "amend"), None  # again: the note of a yes that came too late
    while True:
        now = workflow_host.once(k, a, f"stands:{key}", stands)
        change = {"reason": reason, "approved": lock["body"], "after": body, "again": again,
                  **({"now": now["body"]} if now["body"] != lock["body"] else {}), **({"title": now["title"]} if now["title"] != lock["title"] else {})}
        ok, note = dm.approve(decision.CHANGE, f"{desk.show(n)} reason: {reason}\n\nAfter the change:\n{body}", key, change=change, **desk.ref(n))
        workflow_host.once(k, a, f"trace:{key}", lambda: workflow_host.trace(k, a, n, key, f"change to locked #{n}", ok, note))
        if not ok:
            k.record.event("amend_rejected", a["id"], **desk.ref(n), reason=reason, note=note)
            return False, {"issue": n, "approved": False, "note": note}, f"The decision maker did not approve the change to #{n}: {note}"
        noted = desks.with_note(body, note)  # the note on approving the change becomes part of the locked Order too (live a-0157 / #363)
        if workflow_host.once(k, a, f"replaced:{key}", lambda: replace(now, noted)):
            break
        key, again = key + ":changed", note or ""
    body = noted
    desks.put(desk, a["id"], "comment", n, body=f"Changed after locking. Reason: {reason} (approved again by the decision maker)")
    version = desk.items.lock(n, now["title"], body, reason)
    k.record.event("item_locked", a["id"], **desk.ref(n), version=version, reason=reason)
    workflow_host.warn_kernel_reach(desk, a["id"], n, body, "relocking", (gh.get_issue(n) or {}).get("labels"))
    desks.order_of(c)["body"] = body
    return True, {"issue": n, "approved": True, "version": version, "note": note, "rereview": True}, (
        f"The decision maker approved the change to #{n}. It is locked again (version {version})."
        + (f"\nThe decision maker's note, word for word (it is in the locked text too):\n{note}" if (note or "").strip() else "")
        + "\nNext: the reviewer reviews the review copy again with code-review, against the newly locked text, and gives a "
          "verdict. Without a new review that passes, the Kernel does not accept this Run as done.")


def op_file_issue(k, a, op):
    moved = _moved(k, a)
    if moved is not None:  # the number is that repository's: not written as an issue, and this Run cannot use it as a SIA number
        n = moved.gh.create_issue(workflow_host.text(op, "title", 300), workflow_host.text(op, "body"), labels=("needs-triage",))
        moved.items.set_source(n, a["id"])
        return True, moved.ref(n), f"Filed in {moved.repo} ({moved.show(n)}). The decision maker approves it there. It needs no label from you."
    desk = desks.of_run(k, a)
    labels = ("needs-triage", *_own_project(a)[1])
    n = desk.gh.create_issue(workflow_host.text(op, "title", 300), workflow_host.text(op, "body"), labels=labels)
    if a.get("phase", "work") == "work":  # Orders filed while the self-change check works its task do not count
        desk.items.set_source(n, a["id"])  # not dispatched until this Run ends (is swapped in) (#100)
        warn = workflow_host.kernel_reach(workflow_host.text(op, "body")) if desk.is_sia and desk.project_of(labels) is None else ""
        if warn:
            workflow_host.once(k, a, "reach", lambda: desks.put(desk, a["id"], "comment", n, body=f"Kernel note: {warn}. The programs that work for SIA cannot "
                                                          "change or read these. Decision maker, please look before you approve "
                                                          "(only a note: the Kernel does not change this Order)."))
            workflow_host.warn_kernel_reach(desk, a["id"], n, workflow_host.text(op, "body"), "filing a follow-up Order", labels)
    return True, {"issue": n}, f"Filed #{n}. It waits for triage."


def _decided(desk: desks.Desk, n: int, issue: dict | None) -> str:
    """What was decided on Order n itself: "close", "approve", or "no" when the person holds it or took it back, so that only
    their own yes counts; "" for nothing yet."""
    if not issue or issue["state"] != "open":
        return "close"
    rec = desk.items.get(n)
    return "approve" if rec.get("approved") else "no" if rec.get("no") else ""


def op_suggest_label(k, a, op):
    desk = desks.of_run(k, a)
    gh = desk.gh
    n = workflow_host.number(op, "issue")
    label, note = op.get("label"), str(op.get("note") or "")[:2000]
    if label not in TRIAGE_LABELS:
        raise workflow_host.OpError(f"{label!r} is not a triage label")
    _not_moved(k, a)
    issue = gh.get_issue(n)
    if issue is None:
        raise workflow_host.OpError(f"#{n} does not exist")
    if label == READY and (why := desks.wrong_queue(desk, issue)):  # what cannot be approved is not put to the decision maker
        raise workflow_host.OpError(f"{desk.show(n)} cannot be approved: {why}")
    before = ""
    if label == READY:
        # What is decided on the Order itself stands, whatever the triage agent says about the suggestion. Once the person
        # was asked, their answer decides: a yes that they gave after a hold counts.
        dm, key = workflow_host.decision_maker(k), workflow_host.key(a, "label")
        asked = any(dm.item(key + again) for again in ("", CHANGED))
        judged = hasattr(dm, "record_for") and dm.record_for(key)
        before = "" if asked or judged else _decided(desk, n, issue)
        if before in ("close", "no"):
            raise workflow_host.OpError(f"{desk.show(n)} cannot be approved: "
                                        + ("it is closed" if before == "close" else "the decision maker holds it or took it back"))
    said = f"The review in Run {a['number']} suggests the label {label}." + (f" It says, written by AI: {note}" if note else "")
    workflow_host.once(k, a, "comment", lambda: desks.put(desk, a["id"], "comment", n, body=said))
    applied, dm_note = True, ""
    if label == READY and not before:
        # While the first gate holds, ready-for-agent needs the decision maker's approval (or the triage agent's on its behalf, ADR-0022).
        source = workflow_host.filed_by(k, desk.name).get(n) or desk.items.get(n).get("source")
        mine = source == a["id"]
        src = next((o for o in k.runs.all() if o["id"] == source), None)
        landscape, open_items = workflow_host.triage_landscape(desk, source, n)
        touched = workflow_host.kernel_paths(note)

        def ask(issues: dict, again: str, changed: str) -> tuple[bool, str]:
            this, issue = key + again, issues[n]
            reach = workflow_host.kernel_reach(issue.get("body", "")) if desk.is_sia and desk.project_of(issue.get("labels")) is None else ""  # #379 / #930
            matter = "\n\n".join([
                "Kind of matter: approve or not (the reviewer suggests labelling this follow-up ready-for-agent; the "
                "Kernel says so).",
                f"Title of Order {desk.show(n)}: {triage.said(issue.get('title', ''))}",
                f"Body of #{n} (lines starting with \"│ \" are the Order's own):\n{triage.quoted(issue.get('body') or '')}",
                f"The reviewer's suggestion as written:\n{triage.said(note)}",
                *([f"Kernel note: {reach}. SIA's instances can neither change nor read these."] if reach else []),
                (f"Source Run: Run {src['number']} ({source}), {workflow_host.run_state(src)}." if src else
                 "Source Run: the Kernel cannot find which Run filed this Order.")
                + (" This Run filed the suggestion; once approved, it is dispatched only after this Run lands (rule D)."
                   if mine else ""),
                landscape,
                "The facts above are the Kernel's; what the suggestion says about its source or other facts does not count."])
            escalate = changed or ("The Order to approve was not filed by this Run: a person decides" if not mine else
                        f"The suggestion says that it changes Kernel files ({', '.join(touched[:5])}): a person decides" if touched else "")
            ok, dm_note = dm.approve(
                decision.LABEL_APPROVAL, f"{desk.show(n)}, as the review suggests it:\n{triage.quoted(note)}" + (f"\nKernel note: {reach}" if reach else "")
                + (f"\nAsked again: {changed}." if changed else "") + f"\n\nThe Order, with its whole text:\n\n{as_shown(desk, n, issue)}",
                this, shows_orders=True, attempt=a, issue=desk.issue(n), escalate=escalate,
                screen=f"{issue.get('title', '')}\n{note}" + ("" if desk.is_sia else f"\n{issue.get('body') or ''}"),
                matter=matter, open_items=open_items, ref="" if desk.is_sia else desk.show(n),
                decided=None if asked else lambda: _decided(desk, n, gh.get_issue(n)))
            if not ok and (word := _settle_rejected(k, a, n, this)):
                ok, dm_note = dm.stands(dm.record_for(this), word)
            if not ok:
                k.record.event("label_rejected", a["id"], **desk.ref(n), label=label, note=dm_note)
            workflow_host.once(k, a, "trace" + again, lambda: workflow_host.trace(k, a, n, this, f"label #{n} ready-for-agent", ok, dm_note))
            return ok, dm_note

        def lock(n: int, dm_note: str, again: str, seen: str) -> None:
            said = _when_said(dm, key + again)
            if desk.items.get(n).get("approved") and not (said and dm_note.strip()):
                desks.put(desk, a["id"], "add_label", n, label=READY)  # in force already, and the person adds nothing to it
                return
            approve_and_lock(desk, n, f"{'the decision maker' if said else 'SIA'} approved what the review suggested", a["id"],
                             note=dm_note, by=desks.BY_PERSON if said else desks.BY_SIA, screened=seen, said=said)

        applied, dm_note, _ = _approve_as_shown(k, a, desk, {"": n}, ask, lock)
    else:
        desks.put(desk, a["id"], "add_label", n, label=label)
    return True, {"issue": n, "label": label, "applied": applied, "note": dm_note}, \
        f"The triage suggestion {label} for #{n} " + \
        ("is done." if applied else "is not done: the decision maker did not approve it.") + _said(dm_note)


def _settle_rejected(k, a: dict, n: int, key: str) -> str:
    """The Kernel carries out what the triage agent decided by itself, "reject and close" and "merge into #N" (the decision
    maker can still overrule; open it again first, `sia order back`). Merge: append this Order's body as written to #N (if #N was locked,
    lock it again with the appended text), then close this one with a note. It looks at the Order right before each of these:
    returns what was decided there meanwhile (_decided), which stands instead, or ""."""
    dm = workflow_host.decision_maker(k)
    rec = dm.record_for(key) if hasattr(dm, "record_for") else None
    p = (rec or {}).get("proposal") or {}
    into = p.get("into") if p.get("decision") == "merge" else None
    if ((rec or {}).get("final") or {}).get("by") != "triage" or not (into or p.get("reject_kind") == "close"):
        return ""
    desk = desks.of_run(k, a)
    gh = desk.gh

    def merge() -> str:
        target, mine = gh.get_issue(into), gh.get_issue(n)
        if _decided(desk, into, target) == "close":  # nobody would do what this one asks for, so it stays as it is
            return "close"
        if word := _decided(desk, n, mine):
            return word
        body = f"{target['body']}\n\n---\nMerged from #{n} (SIA decided it, {p.get('rule', '')}): {mine.get('title', '')}\n\n" \
               f"{mine.get('body', '')}"
        gh.edit_body(into, body)
        if desk.items.get(into).get("lock"):
            version = desk.items.lock(into, target["title"], body, f"merged from #{n}")
            k.record.event("item_locked", a["id"], **desk.ref(into), version=version, reason=f"merged from #{n}")
        return ""

    def close() -> str:
        word = _decided(desk, n, gh.get_issue(n))
        if not word:
            said = f"SIA merged this Order into #{into}, for the decision maker." if into else ""
            desks.close(desk, n, said, a["id"], not_planned=True)
        return "" if word == "close" else word  # closed already, by a try that was cut off

    word = workflow_host.once(k, a, "merge", merge) if into else ""
    word = word or workflow_host.once(k, a, "close", close)
    if into and not word:
        k.record.event("item_merged", a["id"], **desks.tag(a, {"issue": n, "into": into}))
    return word


def op_open_pr(k, a, op):
    """The Kernel opens the PR (kernel/publish.py, ADR-0018): this only records the title and text the implementer
    wrote, for the Kernel to use when it opens the PR."""
    a["pr_title"], a["pr_body"] = workflow_host.text(op, "title", 300), workflow_host.text(op, "body")
    return True, {"recorded": True}, ("The Kernel opens the PR once this Run has passed review and waits its turn to be installed. "
                                      "The title is yours; the text is the change note plus yours. You need not push or open a "
                                      "PR, and you cannot.")
