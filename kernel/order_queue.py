"""Which Order is next (protected Kernel).

`take_next` picks the next approved and locked Order its source allows, and `settle_item` settles an Order after its
Run. The serve loop that uses them is kernel/parallel.py.
"""

from __future__ import annotations

import json

from kernel import desks, filelock, kernel_gate, order_ops, runs, workflow_host
from kernel.limits import ConfigError
from kernel.records import attempt_text, brief


# ====================================================================== Serving


def take_next(desk: desks.Desk, taken=(), seated=None) -> dict | None:
    """The next Order that can be done: approved, locked, still open, and every Order blocking it is closed; one the
    person put first wins (the latest of them), then the lowest number.
    taken: Orders a Run is already doing (or that stopped halfway); not taken again (ADR-0016).
    seated(project name or None): whether an Order for that project can start now: its Agency has a free seat, and SIA may
    write in its repository (ADR-0027); skipped if not. Not given: not checked."""
    k, gh, store = desk.k, desk.gh, desk.items
    items = store.load()
    issues = gh.list_issues()
    # Approved but no longer open (closed when done, or closed by hand by the decision maker): withdraw the
    # approval, so the queue no longer lists it (#100, one batch).
    # Only on what GitHub says about that issue itself: a listing that left it out is no evidence (ADR-0036).
    open_issues = {i["number"]: i for i in issues if i["state"] == "open"}
    for n, rec in items.items():
        given = rec.get("approved") or rec.get("held")
        if (given or rec.get("failed")) and int(n) not in open_issues and int(n) not in taken and (why := _over(gh, int(n))):
            store.over(int(n))
            if given:
                k.record.event("approval_cleared", None, **desk.ref(int(n)), why=why)
        elif int(n) in open_issues and not rec.get("failed") and order_ops.failed(rec, open_issues[int(n)]):
            store.see_failed(int(n), rec)
    filed, firsts = workflow_host.filed_by(k, desk.name), store.firsts()
    for issue in sorted(issues, key=lambda i: turn(firsts, i["number"])):
        if issue["number"] in taken:
            continue
        rec = items.get(str(issue["number"]), {})
        if issue["state"] != "open" or not rec.get("approved") or not rec.get("lock"):
            continue
        if left := order_ops.run_over(desk, issue["number"], rec.get("run")):  # its worker was killed before it settled this
            if not _over(gh, issue["number"]):  # a listing can be older than the close
                k.record.event("order_settled_late", left["id"], **desk.ref(issue["number"]))
                settle_item(k, left, attempt_text(left))
                rec = store.get(issue["number"])
            if rec.get("run") or not rec.get("approved"):  # else SIA tries it once more by itself
                continue
        if source_holds(desk, issue["number"], rec, filed):
            continue
        item_project = (rec["lock"] or {}).get("project")  # only what the lock recorded; no key: a SIA self-change
        if desks.project_problem(k, {"project": item_project}):
            continue  # an unregistered project (or projects is wrong): not dispatched, `sia status` says so (ADR-0025)
        if seated is not None and not seated(item_project):
            continue
        if not desk.is_sia and issue.get("blocked_elsewhere"):
            _tell_once(desk, issue["number"],
                       "it has a prerequisite in another repository (or its repository is unclear), "
                       "and prerequisites across repositories are not read yet", "Remove that prerequisite and it will be dispatched")
            continue
        if why := kernel_gate.holds(k, issue):
            _tell_once(desk, issue["number"], why, "It is dispatched by itself after that")
            continue
        blockers = [gh.get_issue(b) for b in issue["blocked_by"]]
        if any(b is None or b["state"] != "closed" for b in blockers):
            continue
        if order_ops.FAILED_LABEL in issue["labels"]:  # from the failure before the yes, whenever GitHub got it
            order_ops.take_label_off(desk, issue["number"])
        out = {"number": issue["number"], "title": rec["lock"]["title"], "body": rec["lock"]["body"],
               "labels": [x for x in issue["labels"] if x != order_ops.FAILED_LABEL], "blocked_by": list(issue["blocked_by"])}
        if item_project is not None:
            out["project"] = item_project
        if not desk.is_sia:
            out.update(desk=desk.name, repo=desk.repo)
        return out
    return None


def turn(firsts: dict[int, float], n: int) -> tuple[float, int]:
    """Orders sorted by this are in the order in which they are taken."""
    return -firsts.get(n, 0.0), n


def front(k, item: dict | None) -> float:
    """The next Orders of all queues are compared by this, the greatest first: when the person put it there, 0.0 if they
    did not, -1.0 for no Order."""
    return desks.of_order(k, item).items.firsts().get(item["number"], 0.0) if item else -1.0


def _tell_once(desk: desks.Desk, n: int, why: str, then: str) -> None:
    """An approved Order is not dispatched: tell the decision maker once (again if the dispatcher restarts)."""
    told = desk.k.__dict__.setdefault("told_not_dispatched", set())
    if (desk.name, n) in told:
        return
    told.add((desk.name, n))
    desk.k.record.event("order_not_dispatched", None, **desk.ref(n), why=why)
    workflow_host.decision_maker(desk.k).report(
        f"{desk.show(n)} is approved but was not dispatched: {why}. {then}.")


def names(places: list[tuple[str, int]]) -> str:
    return ", ".join(f"#{n}" if name == desks.SIA else f"{name}#{n}" for name, n in places)


def settled(done: list, failed: list) -> dict:
    """What goes into the delivery record when idle or stopped: SIA's numbers as before, projects' in a field apart."""
    out = {"done": [n for x, n in done if x == desks.SIA], "failed": [n for x, n in failed if x == desks.SIA]}
    refs = {key: [f"{x}#{n}" for x, n in v if x != desks.SIA] for key, v in (("done", done), ("failed", failed))}
    return {**out, "refs": refs} if any(refs.values()) else out


def source_state(k, n: int, rec: dict, filed: dict | None = None) -> tuple[str, dict | None]:
    """How far the Run that proposed this Order has got (#100): none (no Run proposed it) / waiting (not ended yet) /
    landed (swapped in, or done with nothing to swap in) / missed (not swapped in: failed or abandoned)."""
    src = rec.get("source") or (workflow_host.filed_by(k) if filed is None else filed).get(int(n))
    if not src:
        return "none", None
    try:
        a = k.runs.get(src)
    except Exception:
        return "none", None
    if runs.is_succeeded(a) and a.get("phase", "done") == "done":
        return "landed", a
    if runs.is_failed(a) or runs.is_abandoned(a):
        return "missed", a
    return "waiting", a


def _over(gh, n: int) -> str:
    """Why approved Order n is over, read from issue n itself: it is closed, or GitHub has no issue n that a trusted
    account opened. "" when it is still open or GitHub did not answer: then the approval stays."""
    try:
        issue = gh.get_issue(n)
    except ConfigError:
        return ""
    if issue is None:
        return "the issue is gone, or a trusted account did not open it"
    return "the issue is closed" if issue["state"] != "open" else ""


def source_holds(desk: desks.Desk, n: int, rec: dict, filed: dict | None = None) -> bool:
    """The source Run has not ended: do not dispatch. It was not swapped in: withdraw the approval, note why, and tell
    the decision maker."""
    k = desk.k
    state, a = source_state(k, n, rec, filed)
    if state == "waiting":
        return True
    if state == "missed" and _approved_after_end(k, rec, a["id"]):
        return False  # the decision maker approved after that Run had already missed: knowingly, so not withdrawn
    if state == "missed":
        desk.items.set_approved(n, False)
        why = (f"the version it depends on was not swapped in (Run {a['number']}, which proposed it, "
               f"{STATUS_PLAIN_SHORT.get(a['status'], a['status'])})")
        k.record.event("approval_withdrawn", a["id"], **desk.ref(n), why=why)
        try:
            desk.gh.comment(n, f"The Kernel withdrew the approval of {desk.show(n)}: {why}. "
                               "To have it done, approve it again.")
        except ConfigError:
            pass
        workflow_host.decision_maker(k).report(f"The approval of {desk.show(n)} was withdrawn: {why}. To have it done, "
                                 f"approve it again (`sia approve {desk.show(n).lstrip('#')}`).")
        return True
    return False


STATUS_PLAIN_SHORT = {"failed": "failed", "abandoned": "was abandoned"}


def done_here(desk: desks.Desk, n: int, rec: dict) -> bool:
    """Order n (rec: its record) is done, whether or not its issue is closed yet: its Run ended a moment ago, or GitHub
    has not taken the close."""
    if any(t["op"] == "close" and desk.number(t) == n for t in desks.todo_list(desk)):
        return True
    last = order_ops.last_run(desk, n)
    return bool(last and rec.get("approved") and runs.is_succeeded(last)
                and not _approved_after_end(desk.k, rec, last["id"]))


def _approved_after_end(k, rec: dict, attempt_id: str) -> bool:
    """This Order's approval (lock) came after this Run ended. Unknown counts as "no" (withdrawn as usual)."""
    locked = (rec.get("lock") or {}).get("locked_at") or ""
    ended = ""
    f = k.kernel_dir / "records" / "events.jsonl"
    if f.is_file():
        for line in filelock.json_lines(f.read_text(errors="replace")):
            if attempt_id in line and '"attempt_ended"' in line:
                try:
                    e = json.loads(line)
                except ValueError:
                    continue
                if e.get("event") == "attempt_ended" and e.get("attempt") == attempt_id:
                    ended = str(e.get("time", ""))
    return bool(locked and ended and locked > ended)


def github_down(k, e: Exception) -> str:
    """GitHub could not be reached while taking an Order, even after retries: record an event and tell the decision
    maker in plain words."""
    k.record.event("github_unavailable", None, error=brief(str(e), 300))
    return (f"SIA stopped: GitHub could not be reached while taking an Order, even after several retries "
            f"({brief(str(e), 200)}). "
            "Everything in progress has finished or stopped cleanly. Run `sia serve` again when the network is back.")


def _once_more(desk: desks.Desk, a: dict) -> bool:
    """Whether SIA tries the Order of this failed Run once more by itself (ADR-0052): Review has judged its change, and none before
    it had got that far and failed. Not where a person has the next word: on the Kernel Line, when they have to do something first
    (open a host to the tests, repair tests that never passed), or when the Order reads differently now."""
    from kernel import projects, review_copy
    k, project = desk.k, a.get("project") or {}
    if (a.get("kind") not in (None, projects.KIND) or not review_copy.verdicts(a) or review_copy.failed_before(k, a)
            or project.get("closed_hosts") or project.get("name") in [p["name"] for p in projects.tests_to_pass(k)]):
        return False
    try:
        return not desks.lock_problem(desk, desks.order_of(a)["number"])
    except ConfigError:  # GitHub does not answer now: the next Run looks at that before its first call
        return True


def settle_item(k, a: dict, text: str) -> None:
    """An Order's Run has an outcome: on success close the issue; on failure try it once more (_once_more), or else label it
    sia-failed, withdraw the approval and report to the decision maker. A Run that stopped halfway is left alone (it comes back
    here when it is done). text: the Run's own report."""
    item = desks.order_of(a)
    if not item or not (runs.is_succeeded(a) or runs.is_failed(a)):
        return
    n, desk = item["number"], desks.of_run(k, a)
    shown = desk.show(n)
    if runs.is_succeeded(a):
        try:
            desks.close(desk, n, f"SIA finished this Order ({a['id']}): {a['reason']}", a["id"])
        except ConfigError as e:
            # Still cannot close it after retries: withdraw the approval, so the next round does not take the finished
            # Order again; put it on the catch-up list, and SIA closes it later by itself.
            desk.items.set_approved(n, False)
            k.record.event("settle_failed", a["id"], **desk.ref(n), error=brief(str(e), 300))
            desks.todo_add(desk, {"op": "close", **desk.ref(n), "attempt": a["id"]}, e)
            return
        desk.items.over(n)  # not only at the next look: the person can open it again and say yes before that
        return
    if _once_more(desk, a) and desk.items.again(n, a["id"]):
        k.record.event("order_tried_again", a["id"], **desk.ref(n))
        workflow_host.decision_maker(k).report(
            f"{shown} was not done. SIA tries it once more by itself.\n\n{text}")
        return
    if not desk.items.fail(n, a["id"]):
        if desk.items.get(n).get("again") != a["id"]:  # else this Run was settled already
            workflow_host.decision_maker(k).report(
                f"{shown} was not done. You approved it again since then, so SIA takes it once more.\n\n{text}")
        return
    try:
        desk.gh.add_label(n, order_ops.FAILED_LABEL)
        labelled = ""
    except ConfigError as e:
        k.record.event("settle_failed", a["id"], **desk.ref(n), error=brief(str(e), 300))
        desks.todo_add(desk, {"op": "add_label", **desk.ref(n), "label": order_ops.FAILED_LABEL, "attempt": a["id"]}, e)
        labelled = f" (GitHub could not add the {order_ops.FAILED_LABEL} label yet; SIA will add it by itself)"
    workflow_host.decision_maker(k).report(
        f"{shown} was not done. Its approval is withdrawn; you decide whether to approve it again.{labelled}\n\n{text}")
