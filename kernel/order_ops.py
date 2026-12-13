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
    """决定方已经批准：锁定当前内容、记为已批准、标 ready-for-agent。
    批准时写了说明的，先把说明写进正文末尾一节"决定方批准时的说明"再锁定：动手方和把关方只看锁定的正文，
    读不到工作项上的评论（正式运行 #357、#358、#363：说明写在评论里，没到动手方手上）。
    expect：批准的一方筛查时这张单的指纹（keeper.item_digest，ADR-0026）。给了就核对：此刻取到的不是那一份
    就抛 ItemChanged、什么都不锁——锁定的一定是筛查过的那一份。
    screened：同样是指纹，分诊 Agent 看过的那一份；带着项目标签的单也可以（标签变了一样不锁）。"""
    k, gh = desk.k, desk.gh
    issue = gh.get_issue(n)
    why_not = desk.why_not_writable() or desks.wrong_queue(desk, issue)
    if why_not:
        raise ConfigError(f"{desk.show(n)} 没有批准：{why_not}。")
    if expect is not None:
        from kernel import keeper
        if issue is None or keeper.item_digest(issue) != expect or keeper.project_labels(issue):
            raise desks.ItemChanged(f"#{n} 的标题、正文或指向项目的标签在看护 Agent 代批之后被改过，内核没有锁定它")
    if screened is not None:
        from kernel import keeper
        if issue is None or keeper.item_digest(issue) != screened:
            raise desks.ItemChanged(f"{desk.show(n)} 的标题、正文或指向项目的标签在分诊 Agent 看过之后被改过，内核没有锁定它")
    body = desks.with_note(issue["body"], note, by)
    if body != issue["body"]:
        gh.edit_body(n, body)
    version = desk.items.lock(n, issue["title"], body, why, desk.project_of(issue.get("labels")))
    desk.items.set_approved(n, True)
    k.record.event("item_locked", attempt, **desk.ref(n), version=version, reason=why)
    workflow_host.warn_kernel_reach(desk, attempt, n, body, "锁定")
    desks.put(desk, attempt, "add_label", n, label=READY)
    k.record.event("item_approved", attempt, **desk.ref(n))


def _moved(k, a: dict) -> desks.Desk | None:
    """这次 Run 的单还提在 SIA 仓库，而它的项目现在有自己的队列（换过去之前开的工）：那个项目的桌子。"""
    name = _own_project(a)[0]
    return next((d for d in desks.own_queues(k) if d.name == name), None) if name and not a.get("order") else None


def _approve_and_lock(k, gh, n: int, *args, **kw) -> None:
    """旧入口，只给现有测试用：SIA 那张桌子的 approve_and_lock（给的 gh 不用）。"""
    approve_and_lock(desks.sia(k), n, *args, **kw)


def approve(k, numbers: list) -> tuple[bool, str]:
    """决定方的命令 `sia approve N ...`：批准并锁定这些工作项。N 是 SIA 的编号，或者 console#3 这样的项目编号。"""
    chosen = []
    for text in numbers:
        name, n = desks.parse(text)
        desk = desks.named(k, name)
        issue = desk.gh.get_issue(n)
        if issue is None or issue["state"] != "open":
            return False, (f"没有批准：{desk.show(n)} 不存在、已经关闭，或者不是信得过的账号开的"
                           "（只认仓库所有者和内核配置 github.trusted_authors 里的账号，ADR-0036）。"
                           "别人提的事要做，请用自己的账号另开一张单写清楚，再批准那一张。")
        why_not = desk.why_not_writable() or desks.wrong_queue(desk, issue)
        if why_not:
            return False, f"没有批准：{desk.show(n)}：{why_not}。"
        chosen.append((desk, n, issue))
    lines = []
    for desk, n, issue in chosen:
        desk.gh.remove_label(n, FAILED_LABEL)
        approve_and_lock(desk, n, "决定方批准", None)
        lines.append(f"{desk.show(n)} 已批准并锁定" + ("。" if desk.is_sia else f"：{desk.repo} 的「{issue['title']}」。"))
    return True, "\n".join(lines)


def _own_project(a: dict) -> tuple[str | None, tuple[str, ...]]:
    """（这次 Run 属于哪个项目, 它建的单要带的标签）：项目 Run 建的后续单、子单归同一个项目（ADR-0025）。"""
    from kernel import projects
    if a.get("kind") != projects.KIND:
        return None, ()
    name = a["project"]["name"]
    if a.get("order"):  # 建在项目自己的仓库里，不用再指
        return name, ()
    return name, (projects.LABEL_PREFIX + name,)


def _not_moved(k, a) -> None:
    """项目已经改用自己的队列：这次 Run 不再在 SIA 仓库建它的规格、任务单，也不再请决定方批。"""
    other = _moved(k, a)
    if other is not None:
        raise workflow_host.OpError(f"项目 {other.name} 的单现在提在 {other.repo}，SIA 仓库里不再给它建单、批单。"
                      "没做完的事请用 file_issue 提一张后续单（内核会建到那边），由决定方在那边批。")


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
    ok, note = dm.approve("规格", f"{desk.show(n)} {title}\n\n{body}", workflow_host.key(a, "spec"), issue=desk.issue(n))
    workflow_host.once(k, a, "trace", lambda: workflow_host.trace(k, a, n, workflow_host.key(a, "spec"), f"规格 #{n}", ok, note))
    if ok:
        version = desk.items.lock(n, title, body, "决定方批准规格", _own_project(a)[0])
        k.record.event("item_locked", a["id"], **desk.ref(n), version=version, reason="决定方批准规格")
    return ok, {"issue": n, "approved": ok, "note": note}, \
        (f"规格 #{n} 经决定方批准，已锁定。" + (f"决定方的说明：{note}" if (note or "").strip() else "")
         if ok else f"决定方没有批准规格 #{n}：{note}")


def op_submit_tickets(k, a, op):
    desk = desks.of_run(k, a)
    _not_moved(k, a)
    gh, dm = desk.gh, workflow_host.decision_maker(k)
    parent = workflow_host.number(op, "parent")
    tickets = op.get("tickets")
    if not isinstance(tickets, list) or not tickets or len(tickets) > 50:
        raise workflow_host.OpError("tickets 必须是 1 到 50 项的列表")
    keys: dict[str, int] = {}
    plan = []
    for t in tickets:
        if not isinstance(t, dict):
            raise workflow_host.OpError("每张任务单必须是一个对象")
        key = workflow_host.text(t, "key", 100)
        if key in keys or key in (p[0] for p in plan):
            raise workflow_host.OpError(f"任务单的 key {key!r} 重复")
        deps = t.get("blocked_by") or []
        known = [p[0] for p in plan]
        if not isinstance(deps, list) or any(d not in known for d in deps):
            raise workflow_host.OpError(f"任务单 {key!r} 的 blocked_by 只能引用排在它前面的任务单")
        plan.append((key, workflow_host.text(t, "title", 300), workflow_host.text(t, "body"), deps))

    for key, title, body, deps in plan:  # 一张一张记下：中途出错续做时，建好的不会再建
        keys[key] = workflow_host.once(k, a, f"issue:{key}", lambda: gh.create_issue(
            title, f"Part of #{parent}\n\n{body}", labels=("sia-ticket", *_own_project(a)[1]),
            blocked_by=tuple(keys[d] for d in deps)))
    listing = "\n".join(f"#{keys[key]} {title}" for key, title, _, _ in plan)
    ok, note = dm.approve("任务单", f"规格 {desk.show(parent)} 拆出的任务单：\n{listing}", workflow_host.key(a, "tickets"),
                          issue=desk.issue(parent))
    workflow_host.once(k, a, "trace", lambda: workflow_host.trace(k, a, parent, workflow_host.key(a, "tickets"), f"规格 #{parent} 拆出的任务单", ok, note))
    if ok:
        for key, *_ in plan:
            approve_and_lock(desk, keys[key], "决定方批准任务单", a["id"])
    return ok, {"issues": keys, "approved": ok, "note": note}, \
        (f"任务单 {listing.replace(chr(10), '、')} 经决定方批准，已锁定。"
         + (f"决定方的说明：{note}" if (note or "").strip() else "") if ok
         else f"决定方没有批准任务单：{note}")


def op_amend(k, a, op):
    c = runs.ctx(a)
    desk = desks.of_run(k, a)
    gh, dm = desk.gh, workflow_host.decision_maker(k)
    n = workflow_host.number(op, "issue")
    body = workflow_host.text(op, "body")
    reason = op.get("reason")
    if (desks.order_of(c) or {}).get("number") != n:
        raise workflow_host.OpError(f"只能修改正在做的这一项的锁定内容，#{n} 不是")
    if not desk.items.get(n).get("lock"):
        raise workflow_host.OpError(f"#{n} 没有锁定，不需要走修改流程")
    if not isinstance(reason, str) or not reason.strip():
        k.record.event("amend_refused", a["id"], **desk.ref(n), why="没有理由")
        return False, {"issue": n}, f"修改锁定的任务单 #{n} 必须写明理由；没有理由，内核不转交决定方。"
    ok, note = dm.approve("修改已锁定的任务单", f"{desk.show(n)} 修改理由：{reason}\n\n修改后：\n{body}", workflow_host.key(a, "amend"),
                          issue=desk.issue(n))
    workflow_host.once(k, a, "trace", lambda: workflow_host.trace(k, a, n, workflow_host.key(a, "amend"), f"修改已锁定的 #{n}", ok, note))
    if not ok:
        k.record.event("amend_rejected", a["id"], **desk.ref(n), reason=reason, note=note)
        return False, {"issue": n, "approved": False, "note": note}, f"决定方没有批准对 #{n} 的修改：{note}"
    body = desks.with_note(body, note)  # 决定方批准修改时的说明也成为任务单的一部分（正式运行 a-0157 / #363）
    gh.edit_body(n, body)
    desks.put(desk, a["id"], "comment", n, body=f"锁定后修改，理由：{reason}（已经决定方重新批准）")
    version = desk.items.lock(n, gh.get_issue(n)["title"], body, reason)
    k.record.event("item_locked", a["id"], **desk.ref(n), version=version, reason=reason)
    workflow_host.warn_kernel_reach(desk, a["id"], n, body, "重新锁定")
    desks.order_of(c)["body"] = body
    return True, {"issue": n, "approved": True, "version": version, "note": note, "rereview": True}, (
        f"#{n} 的修改经决定方重新批准，已重新锁定（第 {version} 版）。"
        + (f"\n决定方批准时的说明（原样，也已写进锁定的正文）：\n{note}" if (note or "").strip() else "")
        + f"\n下一步：把关方按新锁定的正文，用 code-review 重新审查审查副本并给出判定；"
          "改单之后没有重新审查并判定通过，内核不认这次完成。")


def op_file_issue(k, a, op):
    moved = _moved(k, a)
    if moved is not None:  # 编号是那边的：不写成 issue，也不让这次 Run 拿它当 SIA 的编号接着用
        n = moved.gh.create_issue(workflow_host.text(op, "title", 300), workflow_host.text(op, "body"), labels=("needs-triage",))
        moved.items.set_source(n, a["id"])
        return True, moved.ref(n), f"已提交到 {moved.repo}（{moved.show(n)}），由决定方在那边批。不用再建议标签。"
    desk = desks.of_run(k, a)
    n = desk.gh.create_issue(workflow_host.text(op, "title", 300), workflow_host.text(op, "body"), labels=("needs-triage", *_own_project(a)[1]))
    if a.get("phase", "work") == "work":  # 防砖化检查做题时提的不算
        desk.items.set_source(n, a["id"])  # 这次 Run 结束（换上）之前不派它（#100）
        warn = workflow_host.kernel_reach(workflow_host.text(op, "body")) if desk.is_sia else ""
        if warn:
            workflow_host.once(k, a, "reach", lambda: desks.put(desk, a["id"], "comment", n, body=f"内核提醒：{warn}。SIA 的实例改不了也读不到这些，"
                                                          "批准前请决定方看一眼（只提醒，内核不改这张单）。"))
            workflow_host.warn_kernel_reach(desk, a["id"], n, workflow_host.text(op, "body"), "提出后续单")
    return True, {"issue": n}, f"已提交 #{n}，等待分诊。"


def op_suggest_label(k, a, op):
    desk = desks.of_run(k, a)
    gh = desk.gh
    n = workflow_host.number(op, "issue")
    label, note = op.get("label"), str(op.get("note") or "")[:2000]
    if label not in TRIAGE_LABELS:
        raise workflow_host.OpError(f"标签 {label!r} 不在分诊标签里")
    _not_moved(k, a)
    issue = gh.get_issue(n)
    if issue is None:
        raise workflow_host.OpError(f"#{n} 不存在")
    if label == READY and (why := desks.wrong_queue(desk, issue)):  # 批不了的不去问决定方
        raise workflow_host.OpError(f"{desk.show(n)} 批不了：{why}")
    workflow_host.once(k, a, "comment", lambda: desks.put(desk, a["id"], "comment", n, body=f"把关方的分诊建议：{label}。{note}"))
    applied, dm_note = True, ""
    if label == READY:
        # 第一级闸门期间，改成 ready-for-agent 必须经决定方批准（或分诊 Agent 代批，ADR-0022）。
        key = workflow_host.key(a, "label")
        source = workflow_host.filed_by(k, desk.name).get(n) or desk.items.get(n).get("source")
        mine = source == a["id"]
        src = next((o for o in k.runs.all() if o["id"] == source), None)
        from kernel import keeper
        landscape, open_items = workflow_host.triage_landscape(desk, source, n)
        touched = workflow_host.kernel_paths(note)

        def ask(issue: dict, key: str, changed: str = "") -> tuple[bool, str]:
            reach = workflow_host.kernel_reach(issue.get("body", "")) if desk.is_sia else ""  # #379：正文要求改受保护路径或读内核源码的，提醒决定方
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
            escalate = changed or ("要批准的工作项不是这次 Run 提的，由人决定" if not mine else
                        f"把关方建议里写明会动内核的文件（{'、'.join(touched[:5])}），由人决定" if touched else "")
            return workflow_host.decision_maker(k).approve(
                "把工作项标成 ready-for-agent", f"{desk.show(n)}：{note}" + (f"\n⚠ 内核提醒：{reach}" if reach else ""),
                key, attempt=a, issue=desk.issue(n), escalate=escalate,
                screen=f"{issue.get('title', '')}\n{note}" + ("" if desk.is_sia else f"\n{issue.get('body') or ''}"),
                matter=matter, open_items=open_items, ref="" if desk.is_sia else desk.show(n))

        issue = gh.get_issue(n) or {}
        seen = workflow_host.once(k, a, "screened", lambda: keeper.item_digest(issue))
        changed = runs.ctx(a)["op_memo"]["done"].get("changed", "")
        if not changed:
            applied, dm_note = ask(issue, key)
            workflow_host.once(k, a, "trace", lambda: workflow_host.trace(k, a, n, key, f"把 #{n} 标成 ready-for-agent", applied, dm_note))
            if applied:
                dm = workflow_host.decision_maker(k)
                by_triage = hasattr(dm, "decided_by") and dm.decided_by(key) == "triage"
                try:
                    approve_and_lock(desk, n, "决定方批准分诊建议", a["id"], note=dm_note,
                                     by="分诊 Agent（代决定方）" if by_triage else "决定方", screened=seen if by_triage else None)
                except desks.ItemChanged as e:
                    changed = workflow_host.once(k, a, "changed", lambda: str(e))
                    k.record.event("order_changed_after_screening", a["id"], **desk.ref(n))
        if changed:  # 分诊 Agent 批的不是现在这一份：换一个待办编号，请人看着现在的内容定
            key += ":changed"
            applied, dm_note = ask(gh.get_issue(n) or {}, key, changed)
            workflow_host.once(k, a, "trace-changed", lambda: workflow_host.trace(k, a, n, key, f"把 #{n} 标成 ready-for-agent", applied, dm_note))
            if applied:
                approve_and_lock(desk, n, "决定方批准分诊建议", a["id"], note=dm_note)
        if not applied:
            k.record.event("label_rejected", a["id"], **desk.ref(n), label=label, note=dm_note)
            _settle_rejected(k, a, n, key)
    else:
        desks.put(desk, a["id"], "add_label", n, label=label)
    return True, {"issue": n, "label": label, "applied": applied, "note": dm_note}, \
        f"#{n} 的分诊建议 {label} " + ("已生效。" if applied else "未获决定方批准，没有生效。") \
        + (f"决定方的说明：{dm_note}" if (dm_note or "").strip() else "")


def _settle_rejected(k, a: dict, n: int, key: str) -> None:
    """分诊 Agent 直接定了的"不批准并关掉"和"并入 #N"，由内核执行（决定方仍可改判，改判时请手动重开）。
    并入：把这张单的正文照抄追加进 #N（#N 锁定过的，按追加后的内容重新锁定），再关掉这张并注明。"""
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
            body = f"{target['body']}\n\n---\n并入 #{n}（分诊 Agent，{p.get('rule', '')}）：{mine.get('title', '')}\n\n" \
                   f"{mine.get('body', '')}"
            gh.edit_body(into, body)
            if desk.items.get(into).get("lock"):
                version = desk.items.lock(into, target["title"], body, f"并入 #{n}")
                k.record.event("item_locked", a["id"], **desk.ref(into), version=version, reason=f"并入 #{n}")
            return True
        workflow_host.once(k, a, "merge", merge)
        workflow_host.once(k, a, "close", lambda: desks.close(desk, n, f"已并入 #{into}（分诊 Agent 的决定）。", a["id"]))
        k.record.event("item_merged", a["id"], **desks.tag(a, {"issue": n, "into": into}))


def op_open_pr(k, a, op):
    """PR 由内核开（kernel/publish.py，ADR-0018）：这里只记下动手方写的标题和说明，内核开 PR 时用上。"""
    a["pr_title"], a["pr_body"] = workflow_host.text(op, "title", 300), workflow_host.text(op, "body")
    return True, {"recorded": True}, ("PR 由内核开：这次尝试过审、进入换上前排队时，内核把候选版本推到 GitHub 并开 PR，"
                                      "标题用你写的这个，正文是变更说明加上你写的说明。你不用、也不能自己推送或开 PR。")
