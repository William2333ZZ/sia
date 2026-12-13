"""Which Order is next (protected Kernel).

`take_next` picks the next approved and locked Order its source allows, and `settle_item` settles an Order after its
Run. The serve loops that use them are kernel/dispatch.py (serial) and kernel/parallel.py (the pool).
"""

from __future__ import annotations

import json

from kernel import desks, order_ops, runs, workflow_host
from kernel.limits import ConfigError
from kernel.records import brief


# ====================================================================== 持续运行


def take_next(desk: desks.Desk, taken=(), seated=None) -> dict | None:
    """下一项可做的工作：已批准、已锁定、还开着、没失败过、挡着它的都已关闭；取编号最小的。
    taken：已经有尝试在做（或停在半路）的工作项，不再拿（并行时，ADR-0016）。
    seated(项目名或 None)：那个 Agency 现在有没有空席位，没有的跳过（ADR-0027）；不给就不管。"""
    k, gh, store = desk.k, desk.gh, desk.items
    items = store.load()
    issues = gh.list_issues()
    # 已批准、但已经不开着的（做完关掉的、决定方手动关掉的）：撤下批准，排队里不再列它（#100 一批）。
    # Only on what GitHub says about that issue itself: a listing that left it out is no evidence (ADR-0036).
    open_numbers = {i["number"] for i in issues if i["state"] == "open"}
    for n, rec in items.items():
        if rec.get("approved") and int(n) not in open_numbers and int(n) not in taken and (why := _over(gh, int(n))):
            store.set_approved(int(n), False)
            k.record.event("approval_cleared", None, **desk.ref(int(n)), why=why)
    filed = workflow_host.filed_by(k, desk.name)
    for issue in issues:
        if issue["number"] in taken:
            continue
        rec = items.get(str(issue["number"]), {})
        if issue["state"] != "open" or not rec.get("approved") or not rec.get("lock"):
            continue
        if source_holds(desk, issue["number"], rec, filed):
            continue
        if order_ops.FAILED_LABEL in issue["labels"]:
            continue
        item_project = (rec["lock"] or {}).get("project")  # 只看锁定时记下的；没有这个键的当 SIA 自改
        if desks.project_problem(k, {"project": item_project}):
            continue  # 指向没登记的项目（或 projects 写错了）：不派，`sia status` 里写明（ADR-0025）
        if seated is not None and not seated(item_project):
            continue
        if not desk.is_sia and issue.get("blocked_elsewhere"):
            _tell_once(desk, issue["number"], "它有前提在别的仓库（或看不出在哪个仓库），现在还不会跨仓库看前提")
            continue
        blockers = [gh.get_issue(b) for b in issue["blocked_by"]]
        if any(b is None or b["state"] != "closed" for b in blockers):
            continue
        out = {"number": issue["number"], "title": rec["lock"]["title"], "body": rec["lock"]["body"],
               "labels": list(issue["labels"]), "blocked_by": list(issue["blocked_by"])}
        if item_project is not None:
            out["project"] = item_project
        if not desk.is_sia:
            out.update(desk=desk.name, repo=desk.repo)
        return out
    return None


def _tell_once(desk: desks.Desk, n: int, why: str) -> None:
    """项目的一张单不派，告诉决定方一次（派活进程重启会再说一次）。"""
    told = desk.k.__dict__.setdefault("told_not_dispatched", set())
    if (desk.name, n) in told:
        return
    told.add((desk.name, n))
    desk.k.record.event("order_not_dispatched", None, **desk.ref(n), why=why)
    workflow_host.decision_maker(desk.k).report(f"{desk.show(n)} 批准了但没有派：{why}。去掉那个前提就会派。")


def names(places: list[tuple[str, int]]) -> str:
    return "、".join(f"#{n}" if name == desks.SIA else f"{name}#{n}" for name, n in places)


def settled(done: list, failed: list) -> dict:
    """空闲、停下时记进交付记录的：SIA 的编号照旧，项目的另写一栏。"""
    out = {"done": [n for x, n in done if x == desks.SIA], "failed": [n for x, n in failed if x == desks.SIA]}
    refs = {key: [f"{x}#{n}" for x, n in v if x != desks.SIA] for key, v in (("done", done), ("failed", failed))}
    return {**out, "refs": refs} if any(refs.values()) else out


def source_state(k, n: int, rec: dict, filed: dict | None = None) -> tuple[str, dict | None]:
    """提出这个工作项的那次 Run 走到哪了（#100）：none（不是 Run 提的）/ waiting（还没结束）/
    landed（换上了，或做完了没有要换上的）/ missed（没换上：失败或放弃）。"""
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
        return "issue 不在了，或不是信得过的账号开的"
    return "issue 已关闭" if issue["state"] != "open" else ""


def source_holds(desk: desks.Desk, n: int, rec: dict, filed: dict | None = None) -> bool:
    """来源 Run 还没结束：不派。没换上：撤下批准并注明，告诉决定方。"""
    k = desk.k
    state, a = source_state(k, n, rec, filed)
    if state == "waiting":
        return True
    if state == "missed" and _approved_after_end(k, rec, a["id"]):
        return False  # 决定方是在那次 Run 已经没成之后批准的：明知如此，不撤
    if state == "missed":
        desk.items.set_approved(n, False)
        why = f"它依赖的那一版没有换上（提出它的第 {a['number']} 次 Run {STATUS_PLAIN_SHORT.get(a['status'], a['status'])}）"
        k.record.event("approval_withdrawn", a["id"], **desk.ref(n), why=why)
        try:
            desk.gh.comment(n, f"内核撤下了 {desk.show(n)} 的批准：{why}。要做的话请重新批准。")
        except ConfigError:
            pass
        workflow_host.decision_maker(k).report(f"{desk.show(n)} 的批准已撤下：{why}。要做的话请重新批准"
                                 f"（`sia approve {desk.show(n).lstrip('#')}`）。")
        return True
    return False


STATUS_PLAIN_SHORT = {"failed": "失败了", "abandoned": "被放弃了"}


def _approved_after_end(k, rec: dict, attempt_id: str) -> bool:
    """这一项的批准（锁定）时间晚于来源 Run 的结束时间。不知道的按"没有"算（照常撤下）。"""
    locked = (rec.get("lock") or {}).get("locked_at") or ""
    ended = ""
    f = k.kernel_dir / "records" / "events.jsonl"
    if f.is_file():
        for line in f.read_text(errors="replace").splitlines():
            if attempt_id in line and '"attempt_ended"' in line:
                try:
                    e = json.loads(line)
                except ValueError:
                    continue
                if e.get("event") == "attempt_ended" and e.get("attempt") == attempt_id:
                    ended = str(e.get("time", ""))
    return bool(locked and ended and locked > ended)


def github_down(k, e: Exception) -> str:
    """取工作项时 GitHub 重试几次都连不上：记一条事件，给决定方一句大白话。"""
    k.record.event("github_unavailable", None, error=brief(str(e), 300))
    return (f"SIA 停下了：取工作项时 GitHub 连不上，重试了几次都没成功（{brief(str(e), 200)}）。"
            "正在做的都已做完或停好；网络好了再运行 `sia serve`。")


def settle_item(k, a: dict, text: str) -> str:
    """工作项的尝试有了结局：成功就关掉 issue，失败就标 sia-failed、撤下批准并报告决定方。
    停在半路的不动（续做完由 `sia resume` 再来这里）。返回要补进报告的话。"""
    item = desks.order_of(a)
    if not item or not (runs.is_succeeded(a) or runs.is_failed(a)):
        return ""
    n, desk = item["number"], desks.of_run(k, a)
    shown = desk.show(n)
    if runs.is_succeeded(a):
        try:
            desks.close(desk, n, f"SIA 完成了这一项（{a['id']}）：{a['reason']}", a["id"])
        except ConfigError as e:
            # 重试过了还关不掉：撤下批准，免得下一轮又把做完的这项拿来重做；记进待补做清单，SIA 自己补关。
            desk.items.set_approved(n, False)
            k.record.event("settle_failed", a["id"], **desk.ref(n), error=brief(str(e), 300))
            desks.todo_add(desk, {"op": "close", **desk.ref(n), "attempt": a["id"]}, e)
            return f"\n{shown} 已经做完，但 GitHub 暂时没能关掉它（已撤下批准；SIA 会自己补关）：{e}"
        return f"\n已关闭 {shown}。"
    desk.items.set_approved(n, False)
    try:
        desk.gh.add_label(n, order_ops.FAILED_LABEL)
        labelled = ""
    except ConfigError as e:
        k.record.event("settle_failed", a["id"], **desk.ref(n), error=brief(str(e), 300))
        desks.todo_add(desk, {"op": "add_label", **desk.ref(n), "label": order_ops.FAILED_LABEL, "attempt": a["id"]}, e)
        labelled = f"（GitHub 暂时没能加上 {order_ops.FAILED_LABEL} 标签，SIA 会自己补上）"
    workflow_host.decision_maker(k).report(f"{shown} 没有做成，已撤下批准，等你决定是否重新批准。{labelled}\n\n{text}")
    return f"\n{shown} 没有做成，已撤下批准。{labelled}"
