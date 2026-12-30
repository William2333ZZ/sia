"""Decide golden table (#63 / #80): python3 -m sia.tests.gen_decide_golden

decide_golden.json records the route of each case (role/step/continue, kernel op and fields, done).
Tests check the protocol keys and key prompt content directly, so independent wording edits can merge on their own.

Request keys are not generated from the prompts: REQUESTS / REVIEWER_REQUESTS are written by hand, and
test_decide_golden.py compares them with the keys named in the builder's instructions and kickoff.wrapup; a new key that is missing here fails the test.
Histories follow a real sequence of steps, request then kernel reply, with review-copy in the review loop; a fix round after a fail and the first round after a pass both start with the request itself, with no idle turn in between.
"""

from __future__ import annotations

import itertools
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from sia import workflow

HERE = Path(__file__).resolve().parent
ROUTES_FILE = HERE / "decide_golden.json"
REGENERATE = "python3 -m sia.tests.gen_decide_golden"
IMPL, REV = workflow.IMPLEMENTER, workflow.REVIEWER
ITEM = {"number": 80, "title": "示例工作项", "body": "验收：示例"}

# Implementer request keys -> one representative result; the builder instructions must not name a key missing here
REQUESTS = {
    "skill": {"skill": "tdd", "args": "先写测试"},
    "handoff": {"handoff": "review"},
    "submit_spec": {"submit_spec": {"title": "规格", "body": "正文"}},
    "submit_tickets": {"submit_tickets": {"parent": 1, "tickets": [{"key": "a", "title": "t", "body": "b", "blocked_by": []}]}},
    "amend": {"amend": {"body": "新正文", "reason": "理由"}},
    "open_pr": {"open_pr": {"title": "标题", "body": "描述"}},
    "done": {"done": "做完了"},
    "give_up": {"give_up": "做不了"},
}
# Extra inputs that do not map to a request key
IMPL_EXTRA = {"empty": {}, "bad_skill": {"skill": "nope"}, "wrong_role_skill": {"skill": "retro"}}

# Reviewer request keys in the wrap-up stage; the key set must equal the keys in kickoff.wrapup
REVIEWER_REQUESTS = {
    "skill": {"skill": "retro", "args": "复盘"},
    "file_issue": {"file_issue": {"title": "问题", "body": "正文"}},
    "suggest_label": {"suggest_label": {"issue": 7, "label": "ready-for-agent", "note": "建议"}},
    "done": {"done": True},
}
REVIEWER_EXTRA = {"empty": {}, "bad_skill": {"skill": "nope"}, "wrong_role_skill": {"skill": "tdd"}}

# Kernel operations: request key -> (op, step)
KERNEL_OPS = {
    "submit_spec": ("submit_spec", "submit-spec"),
    "submit_tickets": ("submit_tickets", "submit-tickets"),
    "amend": ("amend", "amend"),
    "open_pr": ("open_pr", "open-pr"),
    "handoff": ("review_copy", "review-copy"),
}
FOLLOWUPS = [{"title": "后续问题", "body": "详情"}]


def call(role, result=None, ok=True, step="work", output=""):
    return {"step": step, "role": role, "ok": ok, "output": output, "result": result or {}}


def kernel(op, step, ok=True):
    return {"step": step, "kernel": op, "ok": ok, "data": {}, "output": "" if ok else "内核拒绝"}


def review(verdict, followups=None):
    res = {"verdict": verdict, "report": f"结论-{verdict}"}
    if verdict == "pass":
        res["change_note"] = REVIEW_WRITES["pass"]["change_note"]
    if followups:
        res["followups"] = followups
    return call(REV, res, step="review")


def review_round(verdict, followups=None, step="work"):
    """One real round: implementer hands off for review -> review-copy -> reviewer reviews. step is the name of the implementer's step this round ("fix" on a fix round)."""
    return [call(IMPL, {"handoff": "review"}, step=step), kernel("review_copy", "review-copy"),
            review(verdict, followups)]


def failing_loop(n):
    """n failed reviews: a fix round after a fail writes handoff directly and hands off for review (there is no fix round after the last fail yet)."""
    h = []
    for i in range(n):
        h += review_round("fail", step="work" if i == 0 else "fix")
    return h


def impl_states():
    """Name -> (history, name of the implementer's next step). After a review pass or fail the next turn is the request itself, with no idle turn in between."""
    return {
        "fresh": ([], "work"),
        "started": ([call(IMPL, {"skill": "tdd"}, step="skill:tdd")], "work"),
        "reviewed": (review_round("pass"), "work"),
        "review_failed": (failing_loop(1), "fix"),
        "at_limit": (failing_loop(workflow.MAX_RETURNS), "fix"),
    }


def wrapup_histories():
    """Starting points of the wrap-up stage: name -> (history, verdict)."""
    out = {}
    for pend in (False, True):
        fu = FOLLOWUPS if pend else None
        out["ok+fu" if pend else "ok"] = (
            review_round("pass", fu) + [call(IMPL, {"done": "做完了"})], "ok")
    out["gave_up"] = (review_round("fail") + [call(IMPL, {"give_up": "做不了"}, step="fix")], "fail")
    out["limit"] = (failing_loop(workflow.MAX_RETURNS + 1), "fail")
    return out


def route(out):
    if "next" in out:
        n = out["next"]
        return {"kind": "next", "role": n["role"], "step": n["step"], "continue": n["continue"]}
    if "kernel" in out:
        return {"kind": "kernel", **out["kernel"]}
    d = out["done"]
    return {"kind": "done", "ok": d["ok"], "summary": d["summary"]}


def decide(history, item=None):
    return workflow.decide({"mode": "work", "request": "加一条命令", "item": item, "history": history})


# Review stage: results the reviewer can write in a review turn (anything other than pass gives no pass)
REVIEW_WRITES = {
    "pass": {"verdict": "pass", "report": "结论-pass",
             "change_note": "## 改了什么\n一句话。\n## 跑了什么\n全部：通过。\n## 没跑什么\n无：都跑了。\n## 退回几次\n0\n"},
    "fail": {"verdict": "fail", "report": "结论-fail"},
    "empty": {},
    "report_only": {"report": "只有报告"},
    "skill": {"skill": "code-review", "args": "再审"},
    "bad_skill": REVIEWER_EXTRA["bad_skill"],
    "wrong_role_skill": REVIEWER_EXTRA["wrong_role_skill"],
    "prefixed_skill": {"skill": f"{workflow.PLUGIN}:code-review"},
}
# Writes that request a skill; the reviewer record after them takes the step that _skill_request actually returns
REVIEW_SKILL_WRITES = ("skill", "bad_skill", "wrong_role_skill", "prefixed_skill")
# The reviewer's next record after a skill request
REVIEW_NEXT = {**{k: REVIEW_WRITES[k] for k in ("pass", "fail", "empty")}, "skill_again": REVIEW_WRITES["skill"]}
IMPL_FINAL = {"done": {"done": "做完了"}, "handoff": {"handoff": "review"}}
# A turn that only requests a skill is not a review verdict: it does not count as a return, and the cap on consecutive skill requests covers it (#86)
NO_PASS_WRITES = tuple(k for k in REVIEW_WRITES if k != "pass" and k not in REVIEW_SKILL_WRITES)
LOOP_WRITES = tuple(k for k in REVIEW_WRITES if k not in REVIEW_SKILL_WRITES)
# A turn without a verdict is not a return either: the reviewer is asked for the verdict, and the cap on those requests covers it
NO_VERDICT_WRITES = ("empty", "report_only")


def review_starts():
    """Starting points of the review stage: (history, times returned so far). The history stops after review-copy, with the reviewer to move."""
    out = {}
    for n, name in ((0, "first"), (1, "after1"), (workflow.MAX_RETURNS, "at_cap")):
        base = failing_loop(n) + [call(IMPL, {"handoff": "review"}, step="work" if n == 0 else "fix"),
                                  kernel("review_copy", "review-copy")]
        out[name] = base
    return out


def skill_step(res):
    """The step _skill_request actually returns for this request."""
    return workflow._skill_request(REV, res)["next"]["step"]


def impl_record(history, res):
    """An implementer record after a reviewer record: its step is the step decide assigns to the implementer now (work if not assigned to the implementer)."""
    out = decide(history, ITEM)
    n = out.get("next")
    step = n["step"] if n and n["role"] == IMPL else "work"
    return call(IMPL, res, step=step)


def review_cases():
    cs = {}
    for sname, base in review_starts().items():
        for wname, res in REVIEW_WRITES.items():
            h1 = base + [call(REV, res, step="review")]
            cs[f"review/{sname}/{wname}"] = (h1, ITEM)
            for fname, fres in IMPL_FINAL.items():
                cs[f"review/{sname}/{wname}/impl={fname}"] = (h1 + [impl_record(h1, fres)], ITEM)
            if wname not in REVIEW_SKILL_WRITES:
                continue
            step = skill_step(res)
            for nname, nres in REVIEW_NEXT.items():
                h2 = h1 + [call(REV, nres, step=step)]
                cs[f"review/{sname}/{wname}/{step}/{nname}"] = (h2, ITEM)
                for fname, fres in IMPL_FINAL.items():
                    cs[f"review/{sname}/{wname}/{step}/{nname}/impl={fname}"] = (
                        h2 + [impl_record(h2, fres)], ITEM)
    return cs


# What a reviewer can write before it judges the change, with the Kernel's answer where SIA passes the request on
AMEND = call(REV, REQUESTS["amend"], step="review")
BEFORE_THE_VERDICT = {
    "amend_approved": [AMEND, kernel("amend", "amend")],
    "amend_refused": [AMEND, kernel("amend", "amend", ok=False)],
    "amend_not_full": [call(REV, {"amend": {"body": f"{workflow.DIFF_NOTE_PREFIX}，只改第 1 条）", "reason": "理由"}}, step="review")],
    "amend+pass": [call(REV, {**REQUESTS["amend"], **REVIEW_WRITES["pass"]}, step="review")],
    "amend+fail": [call(REV, {**REQUESTS["amend"], **REVIEW_WRITES["fail"]}, step="review")],
    "triage": [call(REV, {"skill": "triage"}, step="review")],
    "retro": [call(REV, {"skill": "retro"}, step="review")],
}


def before_the_verdict_cases():
    """Each of these, and the verdict or the empty turn in the round that SIA sends the reviewer after it."""
    cs, base = {}, review_starts()["first"]
    for name, rounds in BEFORE_THE_VERDICT.items():
        h = base + rounds
        cs[f"review/first/{name}"] = (h, ITEM)
        step = decide(h, ITEM)["next"]["step"]
        for wname in ("pass", "fail", "empty"):
            cs[f"review/first/{name}/{wname}"] = (h + [call(REV, REVIEW_WRITES[wname], step=step)], ITEM)
    return cs


def combos(requests, extra):
    """Single requests, extra inputs, and every pair of requests combined into one result."""
    out = {**requests, **extra}
    for a, b in itertools.combinations(requests, 2):
        out[f"{a}+{b}"] = {**requests[a], **requests[b]}
    return out


def cases():
    cs = {}
    for iname, item in (("noitem", None), ("item", ITEM)):
        cs[f"start/{iname}"] = ([], item)
    for sname, (base, step) in impl_states().items():
        for iname, item in (("noitem", None), ("item", ITEM)):
            for rname, res in combos(REQUESTS, IMPL_EXTRA).items():
                cs[f"impl/{sname}/{iname}/{rname}"] = (base + [call(IMPL, res, step=step)], item)
    # Only one idle turn after a review: a second idle turn hits the idle cap
    for sname in ("reviewed", "review_failed"):
        base, step = impl_states()[sname]
        cs[f"impl/{sname}/idle2"] = (base + [call(IMPL, {}, step=step), call(IMPL, {})], None)
    cs["impl/failed"] = ([call(IMPL, ok=False, output="报错")], None)
    cs["impl/idle2"] = ([call(IMPL, {}), call(IMPL, {})], None)
    # Kernel reply: the preceding turn is the real request that triggered it
    for sname, (base, rstep) in impl_states().items():
        for key, (op, step) in KERNEL_OPS.items():
            for ok in (True, False):
                cs[f"kernel/{sname}/{key}/ok={ok}"] = (
                    base + [call(IMPL, REQUESTS[key], step=rstep), kernel(op, step, ok)], ITEM)
    # After review-copy fails the implementer hands off again: the recovery path must work (requests review_copy again), not be reported as missing a next step
    for sname, (base, rstep) in impl_states().items():
        cs[f"kernel/{sname}/handoff/ok=False/retry"] = (
            base + [call(IMPL, REQUESTS["handoff"], step=rstep), kernel("review_copy", "review-copy", False),
                    call(IMPL, REQUESTS["handoff"])], ITEM)
    # Consecutive review-copy failures: before the cap it goes back to the implementer, past the cap it ends as a fail (#106)
    for n in range(1, workflow.MAX_RETURNS + 2):
        h = []
        for _ in range(n):
            h += [call(IMPL, REQUESTS["handoff"]), kernel("review_copy", "review-copy", False)]
        cs[f"kernel/handoff/ok=False/x{n}"] = (h, ITEM)
    # Two shapes of the refusal count (#467 item 3): it resets after a success; after a returned round it counts again up to the cap
    refused = [call(IMPL, REQUESTS["handoff"]), kernel("review_copy", "review-copy", False)]
    cs["kernel/handoff/refused_count_resets_after_ok"] = (
        refused * workflow.MAX_RETURNS + review_round("fail") + [call(IMPL, REQUESTS["handoff"], step="fix"),
                                              kernel("review_copy", "review-copy", False)], ITEM)
    cs["kernel/handoff/refused_x3_after_fail_caps"] = (
        review_round("fail") + [call(IMPL, REQUESTS["handoff"], step="fix"),
                                kernel("review_copy", "review-copy", False)] + refused * workflow.MAX_RETURNS, ITEM)
    # After review_copy is refused, the implementer writing done directly is not a pass (#467 item 2); done after it succeeds and the review passes still ends as a pass
    cs["impl/review_copy_refused/done"] = (refused + [call(IMPL, REQUESTS["done"])], ITEM)
    for n in range(1, workflow.MAX_RETURNS + 2):
        cs[f"verdict/fail{n}"] = (failing_loop(n), ITEM)
    cs["verdict/pass"] = (review_round("pass"), ITEM)
    cs["verdict/pass+fu"] = (review_round("pass", FOLLOWUPS), ITEM)
    cs["verdict/pass_after_fail"] = (failing_loop(1) + review_round("pass", step="fix"), ITEM)
    # Turns without a verdict in one review: asked again up to the cap; a verdict that comes then counts as usual
    for n in range(1, workflow.MAX_IDLE_TURNS + 2):
        h = [call(IMPL, {"handoff": "review"}), kernel("review_copy", "review-copy")] + [call(REV, {}, step="review")] * n
        cs[f"verdict/none{n}"] = (h, ITEM)
        if n <= workflow.MAX_IDLE_TURNS:
            for verdict in ("pass", "fail"):
                cs[f"verdict/none{n}+{verdict}"] = (h + [review(verdict)], ITEM)
    cs.update(review_cases())
    cs.update(before_the_verdict_cases())
    # Wrap-up stage: every start x every request combination
    for wname, (base, verdict) in wrapup_histories().items():
        step = f"wrapup:{verdict}"
        cs[f"wrapup/{wname}/enter"] = (base, ITEM)
        for rname, res in combos(REVIEWER_REQUESTS, REVIEWER_EXTRA).items():
            cs[f"wrapup/{wname}/{rname}"] = (base + [call(REV, res, step=step)], ITEM)
        for op, st, req in (("file_issue", "wrapup-followup", {}),
                            ("file_issue", "wrapup-op", REVIEWER_REQUESTS["file_issue"]),
                            ("suggest_label", "wrapup-op", REVIEWER_REQUESTS["suggest_label"])):
            for ok in (True, False):
                cs[f"wrapup/{wname}/kernel/{op}:{st}/ok={ok}"] = (
                    base + [call(REV, req, step=step), kernel(op, st, ok)], ITEM)
        # followups are filed only once: after they are filed (kernel replies, reviewer writes again) they are not filed again
        if wname == "ok+fu":
            for ok in (True, False):
                for rname in ("done", "file_issue"):
                    cs[f"wrapup/{wname}/after_followup/ok={ok}/{rname}"] = (
                        base + [call(REV, {}, step=step), kernel("file_issue", "wrapup-followup", ok),
                                call(REV, REVIEWER_REQUESTS[rname], step=step)], ITEM)
    cs["asked"] = ([{"step": "work", "role": IMPL, "ok": True, "question": "?"}], None)
    return cs


def build():
    return {cid: route(decide(history, item)) for cid, (history, item) in cases().items()}


def dumps(obj):
    return json.dumps(obj, ensure_ascii=False, indent=1, sort_keys=True) + "\n"


if __name__ == "__main__":
    routes = build()
    with TemporaryDirectory(dir=HERE) as tmp:
        staged = Path(tmp) / ROUTES_FILE.name
        staged.write_text(dumps(routes), encoding="utf-8")
        staged.replace(ROUTES_FILE)
    print(f"{len(routes)} 个路由用例")
