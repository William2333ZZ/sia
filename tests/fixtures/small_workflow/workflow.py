"""Test fixture: a small Workflow, for the tests that look at the Kernel and not at SIA's own part.

It was the first version of SIA's own part (Order #14; ADR-0008). A new home starts from a much newer one (kernel/seed.json),
whose own checks take many seconds, and the Kernel runs a version's checks before every swap. This one covers every step a
Workflow can ask the Kernel for, and its checks take under a second.

The implementer works, the reviewer reviews the review copy, a failed review goes back at most MAX_RETURNS times, and the
reviewer wraps up. After each turn an instance names the next step in .sia/result.json.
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
At the end of each turn, write the next thing you want in .sia/result.json, as one JSON object:
- {"skill": "name", "args": "..."}: SIA starts a skill for you with a slash command, in the same session;
- {"handoff": "review"}: the implementation area is ready for the reviewer;
- {"submit_spec": {"title": "...", "body": "..."}}: a spec, for approval (approval locks it);
- {"submit_tickets": {"parent": spec number, "tickets": [{"key", "title", "body", "blocked_by": [earlier keys]}]}}:
  Orders, for approval (approval locks them, and they come to you one at a time);
- {"amend": {"body": "...", "reason": "..."}}: change the locked Order you work on (the reason is required);
- {"open_pr": {"title": "...", "body": "..."}}: open a PR;
- {"done": "the result"} or {"give_up": "why"}: this work ends here.
To ask a question, write it in .sia/question.md and end the turn."""

ROLE_BRIEF = {
    IMPLEMENTER: f"""\
You are SIA's implementer. The implementation area is a git repository. Do the work below; how is up to you.
Skills you may ask for: {", ".join(s for s, r in SKILL_ROLES.items() if r == IMPLEMENTER)}.
Plans and notes go in .sia/ only. Commit your changes.
{PROTOCOL}""",
    REVIEWER: f"""\
You are SIA's reviewer. Find the reasons this should not pass. You do not change the code.
Skills you may ask for: {", ".join(s for s, r in SKILL_ROLES.items() if r == REVIEWER)}.""",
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
        return domain.brief(f"Order #{item['number']}: {item['title']} (approved and locked)\n{item['body']}")
    return domain.brief(request)


def _review_prompt(item: dict | None, work: str) -> str:
    # Every review round of the same work gets the very same prompt: no round or Run number, and nothing the
    # implementer said.
    criteria = (f"Order #{item['number']}, as locked:\n{item['body']}"
                if item else f"The request:\n{work}")
    return slash("code-review",
                 f"Review the repository in {REVIEW_COPY}/: its last commit, on top of the baseline commit.\n{criteria}\n"
                 f"{ROLE_BRIEF[REVIEWER]}\nWrite the result in .sia/result.json: "
                 "{\"verdict\": \"pass\" or \"fail\", \"report\": \"the whole review\"}. When it passes, write change-note.md "
                 "in the top folder: what changed, why, and the evidence. Without it the Kernel swaps nothing in.")


WRAPUP = """\
The verdict is in: {verdict}. This work ends here. Ask for one thing a turn in .sia/result.json:
{{"skill": "retro" or "triage", "args": "..."}}, {{"file_issue": {{"title": "...", "body": "..."}}}},
{{"suggest_label": {{"issue": number, "label": "...", "note": "..."}}}}, or {{"done": true}} when nothing is left."""


def decide(msg: dict) -> dict:
    item, request = msg.get("item"), msg.get("request", "")
    # A turn that ends with a question does not count; the turn of the same session after the answer comes back does.
    h = [e for e in (msg.get("history") or []) if "question" not in e]
    work = _work(request, item)
    if not h:
        return _next(IMPLEMENTER, "work", f"{ROLE_BRIEF[IMPLEMENTER]}\n\nThe work:\n{work}", False)
    last, wrapping = h[-1], _wrapup(h)
    if not last.get("ok") and not last.get("kernel") and not wrapping:
        return _done(False, f"The step \"{last.get('step')}\" did not finish: {last.get('output', '')}")
    # A request the Kernel did not carry out (for example a locked change with no reason, or no approval) goes back to
    # the side that made it, which decides what to do.
    if last.get("kernel"):
        if last["kernel"] == "review_copy" and last.get("ok"):  # a refused one goes back with the Kernel's reply
            return _next(REVIEWER, "review", _review_prompt(item, work), False)
        role = REVIEWER if wrapping else IMPLEMENTER
        return _next(role, "work", f"The Kernel's reply: {last.get('output', '')}\n"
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
        owner = {IMPLEMENTER: "the implementer", REVIEWER: "the reviewer"}.get(SKILL_ROLES.get(skill), "")
        why = f"the skill {skill} belongs to {owner}." if owner else f"there is no skill {skill}."
        return _next(role, "work", f"SIA did not start it: {why} Ask for something else.", True)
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
                         WRAPUP.format(verdict="pass, and the implementer is done" if ok else "the implementer gave up"), True)
        return _done(ok, summary)
    idle = 0
    for e in reversed(h):
        if e.get("role") != IMPLEMENTER or (e.get("result") or {}):
            break
        idle += 1
    if idle >= MAX_IDLE_TURNS:
        return _done(False, f"The implementer named no next step for {idle} turns in a row, so this ends as a failure.")
    return _next(IMPLEMENTER, "work", f"You named no next step in .sia/result.json this turn.\n{PROTOCOL}", True)


def _verdict(h: list[dict], r: dict, item: dict | None, work: str) -> dict:
    if r.get("verdict") == "pass":
        return _next(IMPLEMENTER, "work", "The reviewer passed it. Finish as you see fit (the pr skill writes a PR text), "
                                          "then write {\"done\": \"the result\"}.", True)
    fails = sum(1 for e in h if e.get("step") == "review" and (e.get("result") or {}).get("verdict") != "pass")
    if fails > MAX_RETURNS:
        return _next(REVIEWER, "wrapup:fail",
                     WRAPUP.format(verdict=f"fail, and it was sent back {MAX_RETURNS} times already"), True)
    report = r.get("report") or h[-1].get("output", "")
    return _next(IMPLEMENTER, "fix", f"The reviewer did not pass it. The review:\n{report}\n"
                                     "Fix it, commit, and hand it to the reviewer again.", True)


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
