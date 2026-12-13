"""The Workflow: treat two Claude Code instances as trusted colleagues (Order #14; ADR-0008; the user's own direction:
"the orchestration should not be rigid; trust Claude the way you trust a person"). Part of SIA's own part.

It does not say which skill comes first or next, and does not judge the task's size for the instances. They get a role
brief (ROLE_BRIEF):
role, goal, the skills they can use, the "existing project" guide, whom to ask, when to hand to the reviewer. The
instances decide how.

The Workflow does only three things the instances cannot do themselves:
1. Press the button for a person: a skill marked "only a person may call it" cannot be called by the model itself
   (measured in ADR-0008); only SIA can start it with a slash command at the start of the prompt. So at the end of each
   turn the instance writes a request in .sia/result.json, for example {"skill": "to-spec", "args": "..."}, and the
   Workflow sends `/mattpocock-skills:to-spec ...` into the same session.
2. Turn requests into Kernel ops: submit a spec or locked Orders for the decision maker's approval, change a locked
   Order, open a PR, hand to the reviewer for review, file a new issue, give a triage suggestion.
3. Pass words between the two instances: when the implementer says "ready for review", ask the reviewer to review the
   review copy; when the review fails, hand the verdict's text back to the implementer.

The Kernel holds the bottom lines, not this file (kernel/workflow_host.py and kernel/supervisor.py): limits and stops;
when the work copy changed, it counts as done only after the reviewer passed it on the review copy; the reviewer
cannot write the work copy; asking a person goes
through the question channel; a change to a locked Order needs a reason and the decision maker's new approval;
labelling ready-for-agent needs the decision maker's approval; everything is recorded.
"""

from __future__ import annotations

import json

from sia import domain

PLUGIN = "mattpocock-skills"
IMPLEMENTER, REVIEWER = "implementer", "reviewer"

# ADR-0008's split: which side may ask for which skill's button. The Kernel (kernel/workflow_host.SKILL_ROLES) keeps one
# too and enforces it; this one writes the role briefs and tells an instance early when a request breaks the split,
# before the Kernel refuses.
SKILL_ROLES = {
    "grill-with-docs": IMPLEMENTER,
    "to-spec": IMPLEMENTER,
    "to-tickets": IMPLEMENTER,
    "implement": IMPLEMENTER,
    "tdd": IMPLEMENTER,
    "diagnosing-bugs": IMPLEMENTER,
    "pr": IMPLEMENTER,
    "code-review": REVIEWER,
    "triage": REVIEWER,
    "retro": REVIEWER,
}

MAX_RETURNS = 2      # at most this many times a failed review sends the work back to the implementer to fix
# End when an instance names no next step this many turns in a row, so it does not burn plan usage idle.
MAX_IDLE_TURNS = 2
REVIEW_COPY = "copy"

PROTOCOL = """\
每一轮结束时，在 .sia/result.json 里写下你要的下一件事（一个 JSON 对象）。可以写：
- {"skill": "技能名", "args": "..."}：请 SIA 用斜杠命令替你启动一个技能，在同一会话里接着做；
- {"handoff": "review"}：实现区可以审了，交给把关方；
- {"submit_spec": {"title": "...", "body": "..."}}：规格交决定方批准（批准后锁定）；
- {"submit_tickets": {"parent": 规格编号, "tickets": [{"key", "title", "body", "blocked_by": [前面的 key]}]}}：
  任务单交决定方批准（批准后锁定，之后由 SIA 按依赖关系一张张交给你）；
- {"amend": {"body": "...", "reason": "..."}}：修改当前已锁定的任务单（必须写理由，决定方要重新批准）；
- {"open_pr": {"title": "...", "body": "..."}}：开 PR；
- {"done": "一段话的结论"} 或 {"give_up": "原因"}：这一项到此为止。
要问决定方时，把问题写进 .sia/question.md 然后结束本轮，回答会在同一会话里交回给你；只问"要什么"和"取舍"，
技术事实自己查。"""

ROLE_BRIEF = {
    IMPLEMENTER: f"""\
你是 SIA 的动手方，SIA 正在改进它自己的仓库（实现区就是这份仓库，git 已经建好，起点提交叫"基线"）。
把下面这项工作做成。怎么做由你判断：任务算大算小、要不要先问清楚、用哪些技能、按什么顺序。
你可以请求的技能：{", ".join(s for s, r in SKILL_ROLES.items() if r == IMPLEMENTER)}。
mattpocock-skills 的"已有项目"指引供参考：新功能先 grill-with-docs，小的直接 implement，大的 to-spec →
to-tickets → implement；明确的小改动 tdd；疑难故障 diagnosing-bugs；PR 描述用 pr。
几件事互不相干时，你可以用 Agent 工具派出子智能体分头做，最后合成实现区里的同一份改动，
再统一交给把关方；分不分、分几路，由你判断。
你的计划、笔记和自我说明只写在 .sia/ 目录里，不要写进仓库文件。改动要提交到实现区的 git。
实现区有改动时，只有把关方审查通过才算完成：做好了就交给把关方；审查不通过，你会收到结论原文。
{PROTOCOL}""",
    REVIEWER: f"""\
你是 SIA 的把关方。你的任务是找出不该通过的理由。你不修改实现，也看不到动手方的说明。
可以请求的技能：{", ".join(s for s, r in SKILL_ROLES.items() if r == REVIEWER)}。""",
}


def slash(skill: str, text: str) -> str:
    return f"/{PLUGIN}:{skill} {text}".rstrip()


def _next(role: str, step: str, prompt: str, cont: bool) -> dict:
    return {"next": {"role": role, "step": step, "prompt": prompt, "continue": cont}}


def _kernel(op: str, step: str, **fields) -> dict:
    return {"kernel": {"op": op, "step": step, **fields}}


def _done(ok: bool, summary: str) -> dict:
    return {"done": {"ok": ok, "summary": summary}}


def _work(request: str, item: dict | None) -> str:
    if item:
        return domain.brief(f"工作项 #{item['number']}《{item['title']}》（已经决定方批准并锁定）\n{item['body']}")
    return domain.brief(request)


def _review_prompt(item: dict | None, work: str) -> str:
    # Every review round of the same work gets the very same prompt: no round or Run number, and nothing the
    # implementer said.
    criteria = (f"工作项 #{item['number']} 的锁定内容（Spec 轴对照其中的验收条件）：\n{item['body']}"
                if item else f"需求：\n{work}")
    return slash("code-review",
                 f"审查 {REVIEW_COPY}/ 目录里的仓库：从提交\"基线\"到 HEAD 的改动。\n{criteria}\n"
                 f"{ROLE_BRIEF[REVIEWER]}\n把结论写进 .sia/result.json："
                 "{\"verdict\": \"pass\" 或 \"fail\", \"report\": \"审查结论全文\"}。"
                 "判定通过时，在把关区根目录写 change-note.md：给决定方看的大白话变更说明"
                 "（改了什么、为什么改、证据是什么）；没有它，内核不会换上新版本。")


WRAPUP = """\
判定已经做出：{verdict}。这一项到此收尾。是否复盘、要不要把改进提成新 issue、怎么分诊，由你判断。
每轮在 .sia/result.json 写一个请求：{{"skill": "retro" 或 "triage", "args": "..."}}、
{{"file_issue": {{"title": "...", "body": "..."}}}}、{{"suggest_label": {{"issue": 编号, "label": "...", "note": "..."}}}}；
没有要做的了就写 {{"done": true}}。分诊只给建议；标成 ready-for-agent 要决定方批准。"""


def decide(msg: dict) -> dict:
    item, request = msg.get("item"), msg.get("request", "")
    # A turn that ends with a question does not count; the turn of the same session after the answer comes back does.
    h = [e for e in (msg.get("history") or []) if "question" not in e]
    work = _work(request, item)
    if not h:
        return _next(IMPLEMENTER, "work", f"{ROLE_BRIEF[IMPLEMENTER]}\n\n要做的工作：\n{work}", False)
    last = h[-1]
    if not last.get("ok") and not last.get("kernel"):
        return _done(False, f"The step \"{last.get('step')}\" did not finish: {last.get('output', '')}")
    # A request the Kernel did not carry out (for example a locked change with no reason, or no approval) goes back to
    # the side that made it, which decides what to do.
    wrapping = _wrapup(h)
    if last.get("kernel"):
        if last["kernel"] == "review_copy" and last.get("ok"):  # a refused one goes back with the Kernel's reply
            return _next(REVIEWER, "review", _review_prompt(item, work), False)
        role = REVIEWER if wrapping else IMPLEMENTER
        return _next(role, "work", f"内核的答复：{last.get('output', '')}\n"
                                   f"{json.dumps(last.get('data') or {}, ensure_ascii=False)}", True)
    r = last.get("result") if isinstance(last.get("result"), dict) else {}
    if wrapping:
        return _reviewer_wrapup(h, r, wrapping)
    if last.get("role") == REVIEWER:
        return _verdict(h, r, item, work)
    return _implementer(h, r, item)


def _wrapup(h: list[dict]) -> str:
    """Once in the wrap-up phase, return the verdict ("ok"/"fail"); otherwise an empty string."""
    for e in h:
        if e.get("step", "").startswith("wrapup:"):
            return e["step"].split(":", 1)[1]
    return ""


def _skill_request(role: str, r: dict) -> dict | None:
    skill = r.get("skill")
    if not isinstance(skill, str):
        return None
    if SKILL_ROLES.get(skill) != role:
        owner = {IMPLEMENTER: "动手方", REVIEWER: "把关方"}.get(SKILL_ROLES.get(skill), "")
        why = f"技能 {skill} 归{owner}，不由你启动。" if owner else f"没有 {skill} 这个技能。"
        return _next(role, "work", f"SIA 没有启动它：{why}请换一个请求。", True)
    args = r.get("args") if isinstance(r.get("args"), str) else ""
    return _next(role, f"skill:{skill}", slash(skill, args), True)


def _implementer(h: list[dict], r: dict, item: dict | None) -> dict:
    req = _skill_request(IMPLEMENTER, r)
    if req:
        return req
    if isinstance(r.get("submit_spec"), dict):
        return _kernel("submit_spec", "submit-spec", spec=r["submit_spec"])
    if isinstance(r.get("submit_tickets"), dict):
        t = r["submit_tickets"]
        return _kernel("submit_tickets", "submit-tickets", parent=t.get("parent"), tickets=t.get("tickets"))
    if isinstance(r.get("amend"), dict) and item:
        return _kernel("amend", "amend", issue=item["number"], body=r["amend"].get("body"),
                       reason=r["amend"].get("reason"))
    if isinstance(r.get("open_pr"), dict):
        return _kernel("open_pr", "open-pr", title=r["open_pr"].get("title"), body=r["open_pr"].get("body"))
    if r.get("handoff") == "review":
        return _kernel("review_copy", "review-copy")
    if "done" in r or "give_up" in r:
        ok = "done" in r
        summary = str(r.get("done") if ok else r.get("give_up"))
        if any(e.get("role") == REVIEWER for e in h):
            return _next(REVIEWER, "wrapup:" + ("ok" if ok else "fail"),
                         WRAPUP.format(verdict="通过，动手方已收尾" if ok else "动手方放弃了"), True)
        return _done(ok, summary)
    idle = 0
    for e in reversed(h):
        if e.get("role") != IMPLEMENTER or (e.get("result") or {}):
            break
        idle += 1
    if idle >= MAX_IDLE_TURNS:
        return _done(False, f"The implementer named no next step for {idle} turns in a row, so this ends as a failure.")
    return _next(IMPLEMENTER, "work", f"你这一轮没有在 .sia/result.json 里写下一步。\n{PROTOCOL}", True)


def _verdict(h: list[dict], r: dict, item: dict | None, work: str) -> dict:
    if r.get("verdict") == "pass":
        return _next(IMPLEMENTER, "work", "把关方审查通过。怎么收尾由你决定（例如用 pr 技能写 PR 描述、开 PR），"
                                          "完成后写 {\"done\": \"结论\"}。", True)
    fails = sum(1 for e in h if e.get("step") == "review" and (e.get("result") or {}).get("verdict") != "pass")
    if fails > MAX_RETURNS:
        return _next(REVIEWER, "wrapup:fail",
                     WRAPUP.format(verdict=f"不通过，已到退回上限（{MAX_RETURNS} 次）"), True)
    report = r.get("report") or h[-1].get("output", "")
    return _next(IMPLEMENTER, "fix", f"把关方的审查没有通过，结论原文如下：\n{report}\n"
                                     "请修复并提交，然后再交给把关方。", True)


def _reviewer_wrapup(h: list[dict], r: dict, verdict: str) -> dict:
    req = _skill_request(REVIEWER, r)
    if req:
        return req
    if isinstance(r.get("file_issue"), dict):
        return _kernel("file_issue", "wrapup-op", title=r["file_issue"].get("title"),
                       body=r["file_issue"].get("body"))
    if isinstance(r.get("suggest_label"), dict):
        s = r["suggest_label"]
        return _kernel("suggest_label", "wrapup-op", issue=s.get("issue"), label=s.get("label"),
                       note=s.get("note", ""))
    if verdict == "ok":
        return _done(True, "The reviewer passed it, and the implementer wrapped up.")
    return _done(False, "The reviewer did not pass it (or the implementer gave up), so this ends as a failure.")
