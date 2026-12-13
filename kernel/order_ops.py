"""Orchestrator ops that write Orders (protected Kernel): submit a spec or tickets, amend, file an issue, suggest
a label, open a pull request.

`approve_and_lock` approves an Order and locks its text; the ops above use it, and so do `sia approve` (`approve`),
the keeper and picking.
"""

from __future__ import annotations

from kernel import desks, runs, triage, workflow_host
from kernel.limits import ConfigError


READY = "ready-for-agent"
FAILED_LABEL = "sia-failed"
TRIAGE_LABELS = ("needs-triage", "needs-info", READY, "ready-for-human", "wontfix")


def approve_and_lock(desk: desks.Desk, n: int, why: str, attempt: str | None, note: str = "", by: str = "决定方",
                     expect: str | None = None, screened: str | None = None) -> None:
    """The decision maker has approved: lock the current text, record it as approved, label it ready-for-agent.
    A note written with the approval goes first into a last section of the body, "the note from the approval", and
    then the body is locked: the implementer and the reviewer read only the locked body, never the Order's comments
    (live #357, #358, #363: notes written as comments never reached the implementer).
    expect: the fingerprint of this Order when the approving side screened it (keeper.item_digest, ADR-0026). When
    given it is checked: if what is fetched now is not that copy, raise ItemChanged and lock nothing. What is locked
    is always the copy that was screened.
    screened: the same kind of fingerprint, for the copy the triage agent read; also allowed on an Order with a
    project label (a changed label locks nothing either)."""
    k, gh = desk.k, desk.gh
    issue = gh.get_issue(n)
    why_not = desk.why_not_writable() or desks.wrong_queue(desk, issue)
    if why_not:
        raise ConfigError(f"{desk.show(n)} not approved: {why_not}.")
    if expect is not None:
        from kernel import keeper
        if issue is None or keeper.item_digest(issue) != expect or keeper.project_labels(issue):
            raise desks.ItemChanged(f"The title, body or project label of #{n} changed after the keeper approved it. The Kernel did not lock it")
    if screened is not None:
        from kernel import keeper
        if issue is None or keeper.item_digest(issue) != screened:
            raise desks.ItemChanged(f"The title, body or project label of {desk.show(n)} changed after the triage agent read it. The Kernel did not lock it")
    body = desks.with_note(issue["body"], note, by)
    if body != issue["body"]:
        gh.edit_body(n, body)
    version = desk.items.lock(n, issue["title"], body, why, desk.project_of(issue.get("labels")))
    desk.items.set_approved(n, True)
    k.record.event("item_locked", attempt, **desk.ref(n), version=version, reason=why)
    workflow_host.warn_kernel_reach(desk, attempt, n, body, "locking")
    desks.put(desk, attempt, "add_label", n, label=READY)
    k.record.event("item_approved", attempt, **desk.ref(n))


def _moved(k, a: dict) -> desks.Desk | None:
    """This Run's Order is still filed in the SIA repository, and its project now has its own queue (work started before the switch): that project's desk."""
    name = _own_project(a)[0]
    return next((d for d in desks.own_queues(k) if d.name == name), None) if name and not a.get("order") else None


def _approve_and_lock(k, gh, n: int, *args, **kw) -> None:
    """Old entry point, for existing tests only: approve_and_lock on the SIA desk (the gh given is not used)."""
    approve_and_lock(desks.sia(k), n, *args, **kw)


def approve(k, numbers: list) -> tuple[bool, str]:
    """The decision maker's command `sia approve N ...`: approve and lock these Orders. N is a SIA number, or a project number like console#3."""
    chosen = []
    for text in numbers:
        name, n = desks.parse(text)
        desk = desks.named(k, name)
        issue = desk.gh.get_issue(n)
        if issue is None or issue["state"] != "open":
            return False, (f"Not approved: {desk.show(n)} does not exist, is closed, or was not opened by a trusted account"
                           " (only the repository owner and the accounts in the Kernel config's github.trusted_authors count, ADR-0036)."
                           " To do what someone else asked, open an Order of your own that says it clearly, and approve that one.")
        why_not = desk.why_not_writable() or desks.wrong_queue(desk, issue)
        if why_not:
            return False, f"Not approved: {desk.show(n)}: {why_not}."
        chosen.append((desk, n, issue))
    lines = []
    for desk, n, issue in chosen:
        desk.gh.remove_label(n, FAILED_LABEL)
        approve_and_lock(desk, n, "approved by the decision maker", None)
        lines.append(f"{desk.show(n)} approved and locked" + ("." if desk.is_sia else f": \"{issue['title']}\" in {desk.repo}."))
    return True, "\n".join(lines)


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


def _not_moved(k, a) -> None:
    """The project now uses its own queue: this Run no longer files specs or locked Orders in the SIA repository, and
    no longer asks the decision maker to approve them."""
    other = _moved(k, a)
    if other is not None:
        raise workflow_host.OpError(f"Orders of project {other.name} are now filed in {other.repo}. "
                      "The SIA repository no longer files or approves Orders for it. "
                      "File a follow-up Order for unfinished work with file_issue (the Kernel files it there), and the decision maker approves it there.")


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
    ok, note = dm.approve("spec", f"{desk.show(n)} {title}\n\n{body}", workflow_host.key(a, "spec"), issue=desk.issue(n))
    workflow_host.once(k, a, "trace", lambda: workflow_host.trace(k, a, n, workflow_host.key(a, "spec"), f"spec #{n}", ok, note))
    if ok:
        version = desk.items.lock(n, title, body, "the decision maker approved the spec", _own_project(a)[0])
        k.record.event("item_locked", a["id"], **desk.ref(n), version=version, reason="the decision maker approved the spec")
    return ok, {"issue": n, "approved": ok, "note": note}, \
        (f"Spec #{n} approved by the decision maker and locked." + (f" The decision maker's note: {note}" if (note or "").strip() else "")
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
            raise workflow_host.OpError(f"ticket key {key!r} is used twice")
        deps = t.get("blocked_by") or []
        known = [p[0] for p in plan]
        if not isinstance(deps, list) or any(d not in known for d in deps):
            raise workflow_host.OpError(f"blocked_by of ticket {key!r} may only name tickets listed before it")
        plan.append((key, workflow_host.text(t, "title", 300), workflow_host.text(t, "body"), deps))

    for key, title, body, deps in plan:  # filed one at a time: if a resume follows an error, those filed are not filed again
        keys[key] = workflow_host.once(k, a, f"issue:{key}", lambda: gh.create_issue(
            title, f"Part of #{parent}\n\n{body}", labels=("sia-ticket", *_own_project(a)[1]),
            blocked_by=tuple(keys[d] for d in deps)))
    listing = "\n".join(f"#{keys[key]} {title}" for key, title, _, _ in plan)
    ok, note = dm.approve("Orders", f"Orders split from spec {desk.show(parent)}:\n{listing}", workflow_host.key(a, "tickets"),
                          issue=desk.issue(parent))
    workflow_host.once(k, a, "trace", lambda: workflow_host.trace(k, a, parent, workflow_host.key(a, "tickets"), f"Orders split from spec #{parent}", ok, note))
    if ok:
        for key, *_ in plan:
            approve_and_lock(desk, keys[key], "the decision maker approved the Orders", a["id"])
    return ok, {"issues": keys, "approved": ok, "note": note}, \
        (f"Orders {listing.replace(chr(10), ', ')} approved by the decision maker and locked."
         + (f" The decision maker's note: {note}" if (note or "").strip() else "") if ok
         else f"The decision maker did not approve the Orders: {note}")


def op_amend(k, a, op):
    c = runs.ctx(a)
    desk = desks.of_run(k, a)
    gh, dm = desk.gh, workflow_host.decision_maker(k)
    n = workflow_host.number(op, "issue")
    body = workflow_host.text(op, "body")
    reason = op.get("reason")
    if (desks.order_of(c) or {}).get("number") != n:
        raise workflow_host.OpError(f"Only the locked text of the Order being worked on can change, and #{n} is not it")
    if not desk.items.get(n).get("lock"):
        raise workflow_host.OpError(f"#{n} is not locked: no change process is needed")
    if not isinstance(reason, str) or not reason.strip():
        k.record.event("amend_refused", a["id"], **desk.ref(n), why="no reason given")
        return False, {"issue": n}, f"A change to locked Order #{n} must give a reason. Without one, the Kernel does not pass it to the decision maker."
    ok, note = dm.approve("change to a locked Order", f"{desk.show(n)} reason: {reason}\n\nAfter the change:\n{body}", workflow_host.key(a, "amend"),
                          issue=desk.issue(n))
    workflow_host.once(k, a, "trace", lambda: workflow_host.trace(k, a, n, workflow_host.key(a, "amend"), f"change to locked #{n}", ok, note))
    if not ok:
        k.record.event("amend_rejected", a["id"], **desk.ref(n), reason=reason, note=note)
        return False, {"issue": n, "approved": False, "note": note}, f"The decision maker did not approve the change to #{n}: {note}"
    body = desks.with_note(body, note)  # the decision maker's note on approving the change becomes part of the locked Order too (live a-0157 / #363)
    gh.edit_body(n, body)
    desks.put(desk, a["id"], "comment", n, body=f"Changed after locking. Reason: {reason} (approved again by the decision maker)")
    version = desk.items.lock(n, gh.get_issue(n)["title"], body, reason)
    k.record.event("item_locked", a["id"], **desk.ref(n), version=version, reason=reason)
    workflow_host.warn_kernel_reach(desk, a["id"], n, body, "relocking")
    desks.order_of(c)["body"] = body
    return True, {"issue": n, "approved": True, "version": version, "note": note, "rereview": True}, (
        f"The change to #{n} was approved again by the decision maker and is locked again (version {version})."
        + (f"\nThe decision maker's note on approving (as written, also put in the locked body):\n{note}" if (note or "").strip() else "")
        + f"\nNext: the reviewer reviews the review copy again with code-review against the newly locked body and gives a verdict."
          " After a changed Order, the Kernel does not accept this as finished without a new review that passes.")


def op_file_issue(k, a, op):
    moved = _moved(k, a)
    if moved is not None:  # the number is that repository's: not written as an issue, and this Run cannot use it as a SIA number
        n = moved.gh.create_issue(workflow_host.text(op, "title", 300), workflow_host.text(op, "body"), labels=("needs-triage",))
        moved.items.set_source(n, a["id"])
        return True, moved.ref(n), f"Filed in {moved.repo} ({moved.show(n)}). The decision maker approves it there. No label suggestion is needed."
    desk = desks.of_run(k, a)
    n = desk.gh.create_issue(workflow_host.text(op, "title", 300), workflow_host.text(op, "body"), labels=("needs-triage", *_own_project(a)[1]))
    if a.get("phase", "work") == "work":  # Orders filed while the self-change check works its task do not count
        desk.items.set_source(n, a["id"])  # not dispatched until this Run ends (is swapped in) (#100)
        warn = workflow_host.kernel_reach(workflow_host.text(op, "body")) if desk.is_sia else ""
        if warn:
            workflow_host.once(k, a, "reach", lambda: desks.put(desk, a["id"], "comment", n, body=f"Kernel note: {warn}. SIA's instances cannot change "
                                                          "or read these. Decision maker, please look before you approve "
                                                          "(only a note: the Kernel does not change this Order)."))
            workflow_host.warn_kernel_reach(desk, a["id"], n, workflow_host.text(op, "body"), "filing a follow-up Order")
    return True, {"issue": n}, f"Filed #{n}. It waits for triage."


def op_suggest_label(k, a, op):
    desk = desks.of_run(k, a)
    gh = desk.gh
    n = workflow_host.number(op, "issue")
    label, note = op.get("label"), str(op.get("note") or "")[:2000]
    if label not in TRIAGE_LABELS:
        raise workflow_host.OpError(f"Label {label!r} is not a triage label")
    _not_moved(k, a)
    issue = gh.get_issue(n)
    if issue is None:
        raise workflow_host.OpError(f"#{n} does not exist")
    if label == READY and (why := desks.wrong_queue(desk, issue)):  # what cannot be approved is not put to the decision maker
        raise workflow_host.OpError(f"{desk.show(n)} cannot be approved: {why}")
    workflow_host.once(k, a, "comment", lambda: desks.put(desk, a["id"], "comment", n, body=f"The reviewer's triage suggestion: {label}. {note}"))
    applied, dm_note = True, ""
    if label == READY:
        # While the first gate holds, ready-for-agent needs the decision maker's approval (or the triage agent's on its behalf, ADR-0022).
        key = workflow_host.key(a, "label")
        source = workflow_host.filed_by(k, desk.name).get(n) or desk.items.get(n).get("source")
        mine = source == a["id"]
        src = next((o for o in k.runs.all() if o["id"] == source), None)
        from kernel import keeper
        landscape, open_items = workflow_host.triage_landscape(desk, source, n)
        touched = workflow_host.kernel_paths(note)

        def ask(issue: dict, key: str, changed: str = "") -> tuple[bool, str]:
            reach = workflow_host.kernel_reach(issue.get("body", "")) if desk.is_sia else ""  # #379: asks for protected paths or the Kernel source: warn
            matter = "\n\n".join([
                "问题类别：批不批（把关方建议把这张后续单标成 ready-for-agent；由内核标明）。",
                f"被问的那张单 {desk.show(n)} 的标题：{triage.said(issue.get('title', ''))}",
                f"#{n} 的正文原文（“│ ”打头的都是单子里写的）：\n{triage.quoted(issue.get('body') or '')}",
                f"把关方建议原文：\n{triage.said(note)}",
                *([f"内核提醒：{reach}。SIA 的实例改不了也读不到这些。"] if reach else []),
                (f"来源 Run 的状态：第 {src['number']} 次 Run（{source}），{workflow_host.run_state(src)}。" if src else
                 "来源 Run 的状态：查不到这张单是哪次 Run 提的。")
                + ("这次建议就是这次 Run 提的；批准后要等它换上才会被派（规则 D）。" if mine else ""),
                landscape,
                "以上事实以内核递的为准；把关方建议里对来源状态等事实的自述不作数。"])
            escalate = changed or ("The Order to approve was not filed by this Run: a person decides" if not mine else
                        f"The reviewer's suggestion says it changes Kernel files ({', '.join(touched[:5])}): a person decides" if touched else "")
            return workflow_host.decision_maker(k).approve(
                triage.LABEL_APPROVAL, f"{desk.show(n)}: {note}" + (f"\nKernel note: {reach}" if reach else ""),
                key, attempt=a, issue=desk.issue(n), escalate=escalate,
                screen=f"{issue.get('title', '')}\n{note}" + ("" if desk.is_sia else f"\n{issue.get('body') or ''}"),
                matter=matter, open_items=open_items, ref="" if desk.is_sia else desk.show(n))

        issue = gh.get_issue(n) or {}
        seen = workflow_host.once(k, a, "screened", lambda: keeper.item_digest(issue))
        changed = runs.ctx(a)["op_memo"]["done"].get("changed", "")
        if not changed:
            applied, dm_note = ask(issue, key)
            workflow_host.once(k, a, "trace", lambda: workflow_host.trace(k, a, n, key, f"label #{n} ready-for-agent", applied, dm_note))
            if applied:
                dm = workflow_host.decision_maker(k)
                by_triage = hasattr(dm, "decided_by") and dm.decided_by(key) == "triage"
                try:
                    approve_and_lock(desk, n, "the decision maker approved the triage suggestion", a["id"], note=dm_note,
                                     by="分诊 Agent（代决定方）" if by_triage else "决定方", screened=seen if by_triage else None)
                except desks.ItemChanged as e:
                    changed = workflow_host.once(k, a, "changed", lambda: str(e))
                    k.record.event("order_changed_after_screening", a["id"], **desk.ref(n))
        if changed:  # the triage agent approved a copy that is not the current one: a new inbox item, a person decides on the current text
            key += ":changed"
            applied, dm_note = ask(gh.get_issue(n) or {}, key, changed)
            workflow_host.once(k, a, "trace-changed", lambda: workflow_host.trace(k, a, n, key, f"label #{n} ready-for-agent", applied, dm_note))
            if applied:
                approve_and_lock(desk, n, "the decision maker approved the triage suggestion", a["id"], note=dm_note)
        if not applied:
            k.record.event("label_rejected", a["id"], **desk.ref(n), label=label, note=dm_note)
            _settle_rejected(k, a, n, key)
    else:
        desks.put(desk, a["id"], "add_label", n, label=label)
    return True, {"issue": n, "label": label, "applied": applied, "note": dm_note}, \
        f"Triage suggestion {label} on #{n} " + ("took effect." if applied else "was not approved by the decision maker and did not take effect.") \
        + (f" The decision maker's note: {dm_note}" if (dm_note or "").strip() else "")


def _settle_rejected(k, a: dict, n: int, key: str) -> None:
    """The Kernel carries out what the triage agent decided by itself, "reject and close" and "merge into #N" (the decision
    maker can still overrule; reopen by hand then). Merge: append this Order's body as written to #N (if #N was locked,
    lock it again with the appended text), then close this one with a note."""
    dm = workflow_host.decision_maker(k)
    rec = dm.record_for(key) if hasattr(dm, "record_for") else None
    if not rec or (rec.get("final") or {}).get("by") != "triage":
        return
    p = rec.get("proposal") or {}
    desk = desks.of_run(k, a)
    gh = desk.gh
    if p.get("reject_kind") == "close":
        workflow_host.once(k, a, "close", lambda: gh.close(n, ""))
    elif p.get("decision") == "merge":
        into = p["into"]

        def merge() -> bool:
            target, mine = gh.get_issue(into), gh.get_issue(n) or {}
            body = f"{target['body']}\n\n---\nMerged from #{n} (triage agent, {p.get('rule', '')}): {mine.get('title', '')}\n\n" \
                   f"{mine.get('body', '')}"
            gh.edit_body(into, body)
            if desk.items.get(into).get("lock"):
                version = desk.items.lock(into, target["title"], body, f"merged from #{n}")
                k.record.event("item_locked", a["id"], **desk.ref(into), version=version, reason=f"merged from #{n}")
            return True
        workflow_host.once(k, a, "merge", merge)
        workflow_host.once(k, a, "close", lambda: desks.close(desk, n, f"Merged into #{into} (the triage agent's decision).", a["id"]))
        k.record.event("item_merged", a["id"], **desks.tag(a, {"issue": n, "into": into}))


def op_open_pr(k, a, op):
    """The Kernel opens the PR (kernel/publish.py, ADR-0018): this only records the title and text the implementer
    wrote, for the Kernel to use when it opens the PR."""
    a["pr_title"], a["pr_body"] = workflow_host.text(op, "title", 300), workflow_host.text(op, "body")
    return True, {"recorded": True}, ("The Kernel opens the PR: when this Run passes review and queues to be swapped in, "
                                      "the Kernel pushes the candidate to GitHub and opens a PR with the title you wrote; "
                                      "its body is the change note plus your text. You need not, and cannot, push or open "
                                      "a PR yourself.")
