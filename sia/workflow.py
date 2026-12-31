"""The orchestration: it treats two Claude Code instances as trusted colleagues (Order #14; ADR-0008; the owner's
own direction: orchestration should not be too rigid; trust Claude as a person). This belongs to SIA's editable
part.

It does not say which skill to use first or next, and it does not judge the size of the task for the instances. On
the default Line the instances get the short English kickoffs of sia/kickoff.py, and how to work is for the
instances to decide.

The orchestration does only the three things that the instances cannot do themselves:
1. Press the button for a person: skills marked "manual invocation only" cannot be called by a model itself
   (measured in ADR-0008), so only SIA can start them by writing a slash command at the start of the prompt.
   Therefore an instance writes a request at the end of each turn in .sia/result.json, for example
   {"skill": "to-spec", "args": "..."}, and the orchestration sends `/mattpocock-skills:to-spec ...` into the
   same session.
2. Turn requests into Kernel operations: submit a spec or tickets for the decision maker to approve, amend a
   locked Order, open a PR, hand work to the reviewer for review, file a new issue, or suggest a triage label.
3. Carry messages between the two instances: when the implementer says "ready for review", the reviewer is asked
   to review the review copy; when a review fails, its report is handed back verbatim to the implementer.

The hard limits are guarded by the Kernel, not here (kernel/workflow_host.py and kernel/supervisor.py): limits
and stopping; when the implementation area has changes, they count as done only after the reviewer passed them on
the review copy; the reviewer cannot write the implementation area; questions to a person go through the question
channel; changes to a locked Order need a reason and fresh approval from the decision maker; marking
ready-for-agent needs the decision maker's approval; and the whole Run keeps a record.
"""

from __future__ import annotations

import contextvars
import json
import re

from sia import change_note, definition, kickoff, linepackage, station, target

PLUGIN = "mattpocock-skills"
IMPLEMENTER, REVIEWER = "implementer", "reviewer"
MAX_NOTE_RETRIES = 2

# The ADR-0008 division of skills: which side may request which skill's button, derived from the implement and
# review Stations in the Station library (station.skill_roles). The Kernel (kernel/workflow_host.SKILL_ROLES)
# keeps and enforces its own copy; this one is used to tell an instance first when a request breaks the division,
# without waiting for a Kernel refusal. Both copies must change together: adding a role with a new skill only in a
# Station lets it through here and gets it refused by the Kernel; a new skill needs a Kernel change request and
# the Kernel list pinned in sia/tests/test_workflow.py must be updated too.

MAX_RETURNS = 2      # how many times a failed review may send work back to the implementer
MAX_IDLE_TURNS = 2   # how many turns in a row an instance may name no next step before the Run ends, so it cannot idle and burn budget
MAX_SKILL_REQUESTS = 3  # max skill requests in a row by the reviewer in the review stage and in the wrap-up; over that ends as failed
REVIEW_COPY = target.REVIEW_COPY

# Whom this orchestration works for (the target description, see sia/target.py). decide fixes it on entry from
# whether the input has a `project` key; later prompts all read it here: it is not passed layer by layer so no
# path can miss it and say SIA's own words in a project Run.
_TARGET: contextvars.ContextVar = contextvars.ContextVar("target", default=target.SIA)


def _tgt() -> dict:
    return _TARGET.get()


# Which Line package in the field this Run follows (sia/linepackage.py); None when there is none, in which case
# prompts and output stay word for word as before.
_LINE: contextvars.ContextVar = contextvars.ContextVar("line", default=None)

# Records the ending text when recomputing the wrap-up entry (_wrapup_end_text): decide is a pure function, and
# the round that ends the wrap-up recomputes from the history before the wrap-up.
_CAPTURE_END: contextvars.ContextVar = contextvars.ContextVar("capture_end", default=None)

# Bug-fix Orders (#725): the `bug` label, or a line of its own in the body saying either the legacy Chinese
# bug-fix marker (the words for "type: fix" in Chinese) or `Type: fix` (in any letter case).
BUGFIX_LABEL = "bug"
BUGFIX_LINE = re.compile(r"^[^\S\n]*(?:类型[:：][^\S\n]*修毛病|type[^\S\n]*[:：][^\S\n]*fix)[^\S\n]*$", re.M | re.I)
REPRO_PARTS = ("before", "after")
REPRO_OUTPUT_LIMIT = 6000  # max characters carried for each piece of output attached to a review prompt; longer output is clipped with its original length stated


def _label_names(item: dict | None) -> list:
    labels = (item or {}).get("labels") or []
    return [l.get("name") if isinstance(l, dict) else l for l in labels] if isinstance(labels, list) else []


def is_bugfix(item: dict | None) -> bool:
    body = (item or {}).get("body")
    return BUGFIX_LABEL in _label_names(item) or (isinstance(body, str) and bool(BUGFIX_LINE.search(body)))


def _repro(h: list[dict]) -> dict:
    """The repro the implementer carried on its latest handoff for review (handoff=review); an empty dict when
    it never handed off, carried none, or carried something that is not an object."""
    for e in reversed(h):
        r = e.get("result") if isinstance(e.get("result"), dict) else {}
        if e.get("role") == IMPLEMENTER and not e.get("kernel") and r.get("handoff") == "review":
            return r["repro"] if isinstance(r.get("repro"), dict) else {}
    return {}


def _repro_missing(repro: dict) -> list[str]:
    """Which of the two output fields are missing (a non-empty string counts as present)."""
    return [key for key in REPRO_PARTS if not (isinstance(repro.get(key), str) and repro[key].strip())]


def _clip(text: str) -> str:
    if len(text) <= REPRO_OUTPUT_LIMIT:
        return text
    return text[:REPRO_OUTPUT_LIMIT] + f"\n(clipped: the output is {len(text)} characters, this is the first {REPRO_OUTPUT_LIMIT})"


# Fences follow general Markdown rules (#735 item 1): an opening line starts with at least three backticks and
# may be followed only by a language name without a backtick; a closing line holds only backticks, at least as
# many as the opening line.
_FENCE_OPEN = re.compile(r"^\s*(`{3,})[^`]*$")
_FENCE_CLOSE = re.compile(r"^\s*(`{3,})\s*$")


def _longest_backtick_line(repro: dict) -> int:
    """The length of the longest run of backticks on a line that holds only backticks (which would close a
    fence) in repro; 0 when there is no such line (#744). Both the original output and the copy shown to the
    reviewer in the review prompt (after _clip truncation) count."""
    return max((len(m.group(1)) for key in ("check", "before", "after") if isinstance(repro.get(key), str)
                for shown in (repro[key], _clip(repro[key])) for line in shown.splitlines()
                if (m := _FENCE_CLOSE.match(line))), default=0)


def _fence_too_short(text, repro: dict) -> int:
    """When a fence in the change note closes early on a backtick line from the output, returns the length of
    the longest backtick run in the output; otherwise 0 (#748). A fence counts as closing on "that very line"
    when its closing line equals that output line (ignoring only trailing spaces), and the line above the
    closing line (the line inside the fence; when the output's first line is the backtick line, the fence's
    opening line right beside the closing line also counts) or the line below is exactly the output line's
    previous or next line."""
    lines = [line.rstrip() for line in text.splitlines()] if isinstance(text, str) else []
    outputs = [[line.rstrip() for line in shown.splitlines()]
               for key in ("check", "before", "after") if isinstance(repro.get(key), str)
               for shown in (repro[key], _clip(repro[key]))]
    for start, end in _fences(lines):
        for out in outputs:
            for k, line in enumerate(out):
                if line != lines[end] or not _FENCE_CLOSE.match(line):
                    continue
                above = end - 1 == start if k == 0 else end - 1 > start and lines[end - 1] == out[k - 1]
                below = k + 1 < len(out) and end + 1 < len(lines) and lines[end + 1] == out[k + 1]
                if above or below:
                    return _longest_backtick_line(repro)
    return 0


def _fences(lines: list[str]) -> list[tuple]:
    """The (start line index, end line index) of each fenced code block; an opening line with no closing line
    does not count as a fence and is read onward as an ordinary line."""
    found, i = [], 0
    while i < len(lines):
        opened = _FENCE_OPEN.match(lines[i])
        end = None
        if opened:
            end = next((j for j in range(i + 1, len(lines)) if (m := _FENCE_CLOSE.match(lines[j]))
                        and len(m.group(1)) >= len(opened.group(1))), None)
        if end is None:
            i += 1
        else:
            found.append((i, end))
            i = end + 1
    return found


def _without_pasted_repro(text: str, repro: dict) -> str:
    """Removes lines in the change note copied from repro (#730 item 2): only lines inside fenced code blocks
    that are identical to a line of one of repro's fields (ignoring only trailing spaces) are removed; lines
    from the copy shown to the reviewer in the review prompt (after _clip truncation) also count (#735 item 2).
    Fence boundary lines, lines outside fences and other lines inside fences stay; a fence without a closing
    line is not a fence."""
    copied = {line.rstrip() for key in ("check", "before", "after") if isinstance(repro.get(key), str)
              for shown in (repro[key], _clip(repro[key])) for line in shown.splitlines()}
    lines = text.splitlines()
    drop = set()
    for start, end in _fences(lines):
        drop.update(i for i in range(start + 1, end) if lines[i].rstrip() in copied)
    return "\n".join(line for i, line in enumerate(lines) if i not in drop)


def _hold_bugfix_passes(h: list[dict], item: dict | None) -> list[dict]:
    """Bug-fix Orders: when the implementer's handoff lacks the two output fields, a reviewer pass does not count
    and is recorded as a fail instead (with the original conclusion appended). Later send-backs, the send-back
    limit and the wrap-up when the implementer reports done all follow the fail path, with no separate rules."""
    if not is_bugfix(item):
        return h
    out = []
    for i, e in enumerate(h):
        res = e.get("result") if isinstance(e.get("result"), dict) else {}
        if _conclusion(e) and res.get("verdict") == "pass":
            missing = _repro_missing(_repro(h[:i]))
            if missing:
                keys = " and ".join(k for k in REPRO_PARTS if k in missing)
                report = (f'Fail (reason 1): this Order is a bug fix and the handoff had no "{keys}" in "repro". '
                          "Add a check that fails because of the bug and hand off again with "
                          '"repro": {"check", "before", "after"}, outputs verbatim. (SIA recorded this; the reviewer '
                          "had passed the change. Its report: " + str(res.get("report") or "(none)") + ")")
                e = {**e, "result": {**res, "verdict": "fail", "report": report}}
        out.append(e)
    return out


SKILL_ROLES = station.skill_roles()


# An Order with the kernel-line label changes the Kernel (kernel/ and tests/); on SIA's own target, the
# implementer's kickoff gets one extra paragraph (kickoff.BUILDER_KERNEL_LINE).
KERNEL_LINE_LABEL = "kernel-line"


def is_kernel_line(item: dict | None) -> bool:
    return KERNEL_LINE_LABEL in _label_names(item)


# Remote checks (#668, ADR-0030): a line of its own in the Order saying the legacy Chinese marker for
# "remote check: <name>" is what adds the extra line to the implementer's kickoff (kickoff.builder). The Chinese
# marker in the pattern is accepted input and stays as written.
REMOTE_CHECK_NAME = re.compile(r"[a-z][a-z0-9-]{0,39}")
REMOTE_CHECK_LINE = re.compile(r"^[^\S\n]*远程检查[:：][^\S\n]*(\S+)[^\S\n]*$", re.M)


def _remote_check_names(item: dict | None) -> list[str]:
    body = (item or {}).get("body")
    found = REMOTE_CHECK_LINE.findall(body) if isinstance(body, str) else []
    return list(dict.fromkeys(n for n in found if REMOTE_CHECK_NAME.fullmatch(n)))


# The default definition covers the first half of the existing flow: implement, then hand off, then review.
# Review verdicts, send-backs, wrap-up and handing to the decision maker stay in the existing code below and
# did not move into the definition; only the review station of the default Line itself (DEFAULT_DEFINITION)
# takes the existing verdict code; a review station in a Line package follows the definition even if its id is
# also `review`.
DEFAULT_DEFINITION = definition.parse({
    "name": "默认：动手→交审→审查",
    "nodes": [
        {"id": "work", "kind": "agent", "station": "implement"},
        {"id": "review-copy", "kind": "gate", "role": IMPLEMENTER, "needs": ["work"], "op": "review_copy"},
        {"id": "review", "kind": "agent", "station": "review", "needs": ["review-copy"]},
    ],
    "after": ["check", "install"],  # check and install are run by the Kernel (see sia/stations/)
    "wrapup": {"node": "review", "role": REVIEWER},  # after a review pass the reviewer wraps up; any request is allowed in the wrap-up
})


def slash(skill: str, text: str) -> str:
    return f"/{PLUGIN}:{skill} {text}".rstrip()


def _next(role: str, step: str, prompt: str, cont: bool) -> dict:
    return {"next": {"role": role, "step": step, "prompt": prompt, "continue": cont}}


def _ask_reviewer(text: str, step: str = "review") -> dict:
    """One more round of the same review. It starts with the review command, because the Kernel counts a verdict only
    from a round that does (kernel/review_copy.py, done_gate): with a pass from any other round the Run ends as failed."""
    return _next(REVIEWER, step, f"{kickoff.REVIEW_SKILL} {text}", True)


def _kernel(op: str, step: str, **fields) -> dict:
    return {"kernel": {"op": op, "step": step, **fields}}


def _done(ok: bool, summary: str) -> dict:
    return {"done": {"ok": ok, "summary": summary}}


def _skill_only(e: dict) -> bool:
    """This turn only requested a skill and gave no verdict."""
    r = e.get("result") if isinstance(e.get("result"), dict) else {}
    return isinstance(r.get("skill"), str) and "verdict" not in r


def _verdict_due(e: dict) -> bool:
    """A round of the review stage that should have brought a verdict: it asked for neither a skill nor an amend. The
    reply after a skill request (step skill:/work) is one; a wrap-up round and a Kernel record are not."""
    return _review_turn(e) and not _skill_only(e) and not _amend_only(e)


def _conclusion(e: dict) -> bool:
    """A verdict the reviewer gave: pass or fail."""
    r = e.get("result") if isinstance(e.get("result"), dict) else {}
    return _verdict_due(e) and r.get("verdict") in ("pass", "fail")


def _no_verdict(e: dict) -> bool:
    """A round that should have brought a verdict and brought none. Nobody judged the change in it, so it is no fail."""
    return _verdict_due(e) and not _conclusion(e)


def _review_turn(e: dict) -> bool:
    """A reviewer turn in the review stage (not in the wrap-up)."""
    return e.get("role") == REVIEWER and not e.get("kernel") and not str(e.get("step", "")).startswith("wrapup")


def _round_start(e: dict) -> bool:
    """Marks the start of a new review round: the implementer appears, or a new review copy is made."""
    return e.get("role") == IMPLEMENTER or e.get("kernel") == "review_copy"


DIFF_NOTE_PREFIX = "（原任务单全文不变"


def _amend_problem(r: dict, item: dict | None) -> str:
    """If the amend body is not the complete new text (only a description of the difference, or less than half the
    original body's length), returns the send-back text; returns an empty string when it is fine (#61).
    The length is measured against the Order's own text, without the section the Kernel appends on approval with a
    note (#1434). No length check when the original body is empty or there is no Order."""
    a = r.get("amend")
    if not isinstance(a, dict) or not item:
        return ""
    body, old = a.get("body"), item.get("body") or ""
    if _LINE.get() is None:
        old = kickoff.order_text(item)  # #828: a plain Order's text shown to the instance has no JSON copy, so length is judged against what it saw
    old_body = old
    old = kickoff.without_approval_note(old)
    if isinstance(body, str) and body.lstrip().startswith(DIFF_NOTE_PREFIX):
        short = True
    else:
        short = bool(old_body) and (not isinstance(body, str) or len(body) * 2 <= len(old))
    if not short:
        return ""
    return kickoff.AMEND_NOT_FULL


def _amend_request(r: dict, item: dict | None) -> dict | None:
    if isinstance(r.get("amend"), dict) and item and not _amend_problem(r, item):
        body = r["amend"].get("body")
        if _LINE.get() is None:
            body = kickoff.with_json_copy(body, item)  # put back the JSON copy the instance never saw, so an amend does not remove it from the issue
        return _kernel("amend", "amend", issue=item["number"], body=body, reason=r["amend"].get("reason"))
    return None


def _amend_only(e: dict) -> bool:
    r = e.get("result") if isinstance(e.get("result"), dict) else {}
    return isinstance(r.get("amend"), dict)  # also a round sent back for rewriting when it has a verdict or no Order, not a conclusion


def _prior_reports(h: list[dict]) -> list[str]:
    """Verbatim earlier fail reports written by the reviewer itself (none of the implementer's output)."""
    out = []
    for e in h:
        res = e.get("result") if isinstance(e.get("result"), dict) else {}
        if _conclusion(e) and res.get("verdict") != "pass":
            out.append(str(res.get("report") or e.get("output", "")))
    return out


def _review_prompt(item: dict | None, request: str, h: list[dict] | None = None) -> str:
    # The first review prompt is fixed; a later review only adds the reviewer's own earlier fail reports, none of
    # the implementer's words, and does not say which round it is; the review after MAX_RETURNS send-backs adds the
    # "last look" paragraph (kickoff.REVIEWER_LAST).
    repro = None
    if is_bugfix(item):
        given = _repro(h or [])
        missing = _repro_missing(given)
        repro = kickoff.repro_text(given, missing, _clip)
    kernel_line = _tgt() is target.SIA and is_kernel_line(item)
    prior = _prior_reports(h or [])
    return kickoff.reviewer(item, request, REVIEW_COPY, prior, repro, _tgt().get("project"),
                            kernel_line, last=len(prior) >= MAX_RETURNS)


def _wrapup_text(verdict: str, ok: bool, defn=None) -> str:
    """The closing instruction a run sends: the default Line keeps its words; any other Line its wrap-up's requests."""
    if defn is DEFAULT_DEFINITION:
        return kickoff.wrapup(verdict, ok)
    w = defn.wrapup if defn is not None else None
    if w is None:
        return kickoff.wrapup(verdict, ok)
    return kickoff.wrapup(verdict, ok, w.requests, _wrapup_skills(defn))


def _record_end(ok: bool, text: str) -> None:
    cap = _CAPTURE_END.get()
    if cap is not None:
        cap.append((ok, text))


def _note_cap_text(node_id: str, bad: list[str]) -> str:
    return (f'The Line did not pass: station "{node_id}" passed the work, but its change note '
            f"is still not acceptable after {MAX_NOTE_RETRIES} rewrites: " + "; ".join(bad))


def _return_cap_text(node_id: str, max_reworks: int, report: str) -> str:
    return (f'The Line did not pass: station "{node_id}" did not pass the work, and it had '
            f"gone back as often as it may ({max_reworks}): {report}")


def _builder_end(ok: bool, summary: str) -> str:
    return ("It passed: " if ok else "The builder gave up: ") + summary


def _no_verdict_text(node_id: str) -> str:
    return f'The Line did not pass: station "{node_id}" gave no verdict.'


def _skill_cap_text(node_id: str) -> str:
    return (f'The Line did not pass: station "{node_id}" asked for a skill more than '
            f"{MAX_SKILL_REQUESTS} times in a row.")


def _finish(defn, ok: bool, verdict: str, last_role: str | None = None) -> dict:
    """All nodes are done (or the Run closes as failed): when the Line declares a wrap-up, it must run first and
    cannot be skipped."""
    w = defn.wrapup
    if w is None or defn is DEFAULT_DEFINITION:
        return _done(ok, verdict)
    _record_end(ok, verdict)
    return _next(w.role, "wrapup:" + ("ok" if ok else "fail"), _wrapup_text(verdict, ok, defn), w.role == last_role)


def _current(defn, done: set):
    """The first node whose dependencies are all done and which is not done itself; None when all are done."""
    return next((n for n in defn.nodes if n.id not in done and set(n.needs) <= done), None)


def _pre_request(role: str, r: dict, item: dict | None) -> dict | None:
    """Requests inside a node (free-form work, ADR-0008): handled by the existing rules first, and only then is
    the node checked for whether it is done."""
    req = _skill_request(role, r)
    if req:
        return req
    if isinstance(r.get("submit_spec"), dict):
        return _kernel("submit_spec", "submit-spec", spec=r["submit_spec"])
    if isinstance(r.get("submit_tickets"), dict):
        t = r["submit_tickets"]
        return _kernel("submit_tickets", "submit-tickets", parent=t.get("parent"), tickets=t.get("tickets"))
    if _amend_problem(r, item):
        return _next(role, "review" if role == REVIEWER else "work", _amend_problem(r, item), True)
    if _amend_request(r, item):
        return _amend_request(r, item)
    if isinstance(r.get("open_pr"), dict):
        return _kernel("open_pr", "open-pr", title=r["open_pr"].get("title"), body=r["open_pr"].get("body"))
    name = _remote_check_request(role, r)
    if name:
        return _kernel("remote_check", "remote-check", check=name)
    return None


def _remote_check_request(role: str, r: dict) -> str | None:
    """Only a non-empty string remote_check written by the implementer counts as a request; the reviewer's is ignored."""
    name = r.get("remote_check")
    if role == REVIEWER or not isinstance(name, str) or not name.strip():
        return None
    return name.strip()


def _review_passed(h: list[dict]) -> bool:
    """The reviewer's latest conclusion is a pass, and no new review copy was made after it."""
    for e in reversed(h):
        if e.get("kernel") == "review_copy":
            return False
        if _verdict_due(e):
            return (e.get("result") or {}).get("verdict") == "pass"
    return False


def _artifacts(node, r: dict) -> dict | None:
    """Returns the declared artifacts when the node handed over all of them; a node without declared artifacts
    uses handoff=review as its done signal (returns an empty dict)."""
    if not node.produces:
        return {} if r.get("handoff") == "review" else None
    given = r.get("artifacts")
    if isinstance(given, dict) and all(given.get(k) for k in node.produces):
        return {k: given[k] for k in node.produces}
    return None


def _sia_gate(defn, node) -> bool:
    """Review-type nodes in the default flow take the existing reviewer verdict path (change note, wrap-up,
    etc.); whether a node reviews is read from the Station's reviews, not from its role name or node id."""
    return defn is DEFAULT_DEFINITION and node.reviews


def _data_review(defn, node) -> bool:
    """A review-type node in a Line package with reject_to: the verdict and send-back are driven by the definition."""
    return node.reviews and bool(node.reject_to) and not _sia_gate(defn, node)


def _downstream(defn, nid: str) -> set:
    """nid itself plus every downstream node reachable by following needs backwards."""
    out = {nid}
    grew = True
    while grew:
        grew = False
        for n in defn.nodes:
            if n.id not in out and set(n.needs) & out:
                out.add(n.id)
                grew = True
    return out


def _review_text(r: dict) -> str:
    if r.get("report"):
        return str(r["report"])
    arts = r.get("artifacts")
    return "\n".join(str(v) for v in arts.values()) if isinstance(arts, dict) else ""


def _note_pending(notes: dict, node) -> dict | None:
    """When this station has recorded a pass and is still waiting for an acceptable change note, returns that
    record (tries, bad); otherwise None."""
    rec = notes.get(node.id)
    return rec if rec and not rec.get("ok") else None


def _walk(defn, h: list[dict], item: dict | None):
    """Replays the history: returns (done nodes, node newly done by the last record, each node's artifacts, state).
    After a review round the front half starts again, so a sent-back fix and the next handoff for review follow
    the same path.
    State: reworks (target station -> send-backs so far), feedback (target station -> review conclusion), failed
    (the review report that went over max_reworks, empty string when none), awaiting (the node whose verdict the
    last record recorded while its artifacts were still missing)."""
    done: set = set()
    arts: dict = {}
    newly = None
    st: dict = {"reworks": {}, "feedback": {}, "failed": "", "awaiting": None,
                "gate_failed": None, "gate_fails": 0, "retry": None, "gate_refused": None, "refusals": 0}
    custom = not any(_sia_gate(defn, n) for n in defn.nodes)  # Line package: done only marks this node done, requests and artifacts may share one result
    held: dict = {}  # Line package: artifacts handed over with a request, counted as done only after the request is handled
    st["by_done"] = False
    verdicts: dict = {}  # verdicts recorded by a review node whose artifacts are not all handed over yet
    st["verdicts"] = verdicts  # the same state is carried out, so prompts do not recompute it
    # On a Line package, the change-note check after a review station passes (#671 item 2): node -> {"tries": number of rejections, "bad": latest problems, "ok": acceptable}
    notes: dict = {}
    st["note"] = None  # when a change note is still awaited after the last record: {"tries", "bad"}
    kept: dict = {}  # artifacts fully handed over in a review round while awaiting an acceptable change note: no need to hand them over again after the note is acceptable (#696 item 1)
    st["note_ok_at"] = {}  # node -> index in h of the round where the rewritten change note became acceptable: later idle turns count from after that round
    # node -> index in h of the first round where a verdict was recorded: the round giving the verdict does not count as idle (#700 item 2).
    # Recorded only when this station changes from "no verdict" to "verdict recorded"; later repeats of the same verdict do not update it, so the idle count does not restart
    st["verdict_at"] = {}
    asked: dict = {}  # a Deliverable node wrote done without handing over all artifacts: node -> missing artifact names
    for i, e in enumerate(h):
        newly, cur = None, _current(defn, done)
        st["awaiting"] = st["retry"] = st["note"] = None
        st["by_done"] = False
        st["skill_verdict"] = False
        st["skill_turn"] = False
        st["deliverable_missing"] = None
        if cur and cur.kind == "agent" and _data_review(defn, cur) and e.get("role") == cur.role \
                and e.get("ok") and not e.get("kernel"):
            r = e.get("result") if isinstance(e.get("result"), dict) else {}
            if _pre_request(cur.role, r, item):
                continue
            if str(e.get("step", "")).startswith("skill:") \
                    and "change_note" in r:
                st["skill_turn"] = True
            if str(e.get("step", "")).startswith("skill:") \
                    and r.get("verdict") in ("pass", "fail"):
                # On a Line package, a verdict written in a skill turn does not count (the Kernel accepts only review turns starting with code-review): a fail is not a send-back either, and the reviewer is asked to give its verdict again in a review turn
                # When a pass was recorded earlier and an acceptable change note is still awaited, the state stays as it is (verdict and send-back count are kept), and the prompt describes that state (#696 item 2)
                st["awaiting"], st["skill_verdict"], st["note"] = cur, True, _note_pending(notes, cur)
                continue
            if str(e.get("step", "")).startswith("skill:") and _note_pending(notes, cur):
                # A skill turn while awaiting a change note: what it hands in does not count and is not counted (same reason as above); hand it in again in the review turn
                st["awaiting"], st["note"], st["skill_turn"] = cur, _note_pending(notes, cur), True
                continue
            verdict = r.get("verdict") if r.get("verdict") in ("pass", "fail") else verdicts.get(cur.id)
            if verdict == "pass" and not notes.get(cur.id, {}).get("ok"):
                bad = _bad_note(r)
                if bad:
                    # Record the verdict first; an unacceptable change note keeps the work at this station for a rewrite; tries counts rejections including the first, and over MAX_NOTE_RETRIES send-backs the Run closes as failed
                    rec = notes[cur.id] = {"tries": notes.get(cur.id, {}).get("tries", 0) + 1, "bad": bad}
                    if cur.id not in verdicts:
                        st["verdict_at"][cur.id] = i
                    verdicts[cur.id] = "pass"
                    if cur.produces and _artifacts(cur, r) is not None:
                        kept[cur.id] = _artifacts(cur, r)  # record artifacts fully handed over in this round first
                    if rec["tries"] > MAX_NOTE_RETRIES:
                        st["failed"] = _note_cap_text(cur.id, bad)
                    else:
                        st["awaiting"], st["note"] = cur, rec
                    continue
                if cur.id in notes:
                    st["note_ok_at"][cur.id] = i  # rewrite rounds for the note are capped by MAX_NOTE_RETRIES and do not count as idle turns while artifacts are still missing
                notes[cur.id] = {"ok": True}  # once acceptable it is not checked again: later rounds that only hand over artifacts need not hand it in again
            if verdict == "fail":
                verdicts.pop(cur.id, None)
                notes.pop(cur.id, None)
                kept.pop(cur.id, None)
                st["note_ok_at"].pop(cur.id, None)
                st["verdict_at"].pop(cur.id, None)
                target = cur.reject_to
                if st["reworks"].get(target, 0) >= cur.max_reworks:
                    st["failed"] = _return_cap_text(cur.id, cur.max_reworks, _review_text(r))
                else:
                    st["reworks"][target] = st["reworks"].get(target, 0) + 1
                    st["feedback"][target] = _review_text(r)
                    reset = _downstream(defn, target)
                    done -= reset
                    for k in reset:
                        arts.pop(k, None)
                        verdicts.pop(k, None)  # a "pass" left by other review stations in the sent-back scope is not carried into the next review (#159)
                        notes.pop(k, None)
                        kept.pop(k, None)
                        asked.pop(k, None)
                        st["note_ok_at"].pop(k, None)
                        st["verdict_at"].pop(k, None)
                    newly = cur
            elif verdict == "pass":
                given = _artifacts(cur, r) if cur.produces else {}
                if given is None:
                    given = kept.get(cur.id)  # artifacts already fully handed over while awaiting the change note
                if given is None:
                    if cur.id not in verdicts:
                        st["verdict_at"][cur.id] = i
                    verdicts[cur.id] = "pass"  # record the verdict first; artifacts may follow later
                    st["awaiting"] = cur
                else:
                    verdicts.pop(cur.id, None)
                    notes.pop(cur.id, None)
                    kept.pop(cur.id, None)
                    st["note_ok_at"].pop(cur.id, None)
                    st["verdict_at"].pop(cur.id, None)
                    newly, arts[cur.id] = cur, given
                    st["feedback"].pop(cur.id, None)
            else:
                st["awaiting"] = cur
            if newly is not None and verdict == "pass":
                done.add(newly.id)  # on a send-back newly only means "this round had a result"; the review node itself is back on its to-do list
            continue
        if cur and cur.kind == "gate":
            # A gate the Kernel did not carry out (ok:false) is not done: the reply goes back to the implementer, instead of reviewing a copy that may be wrong
            answer = e.get("kernel") == cur.op and e.get("step") in (cur.id, cur.op, None)  # identify the gate reply by step; an open_pr requested inside the node does not count
            if answer and e.get("ok"):
                newly = cur
                st["gate_failed"], st["gate_fails"], st["gate_refused"], st["refusals"] = None, 0, None, 0
            elif answer and cur.params:
                # A gate with parameters: artifacts of upstream stations already passed and are not undone; the requester of the gate reads the reply and tries again after answering (with a retry limit)
                st["gate_fails"] = st.get("gate_fails", 0) + 1
                st["gate_failed"] = cur
                continue
            elif answer:
                st["refusals"] += 1  # consecutive refusals; reset to zero by a success; _advance caps it
                st["gate_refused"] = cur  # no retry is scheduled (gate_failed is not set), but the implementer reporting done now cannot count as passed
                done -= set(cur.needs)  # upstream starts over: only after the implementer hands over again does the flow enter this gate again
            elif st.get("gate_failed") is cur and e.get("role") == cur.role and e.get("ok"):
                r = e.get("result") if isinstance(e.get("result"), dict) else {}
                # Requests inside the node (skill, submit, etc.) are handled first; after that it still waits for the retry; give_up means no retry
                if not _pre_request(IMPLEMENTER if cur.role != REVIEWER else REVIEWER, r, item) \
                        and "give_up" not in r and "done" not in r:
                    st["gate_failed"] = None
                    st["retry"] = cur
        elif cur and e.get("role") == cur.role and e.get("ok") and not e.get("kernel"):
            r = e.get("result") if isinstance(e.get("result"), dict) else {}
            req = _pre_request(cur.role if cur.role == REVIEWER else IMPLEMENTER, r, item)
            given = _artifacts(cur, r)
            if not custom:
                given = None if req else given
            elif req:
                if given is not None:
                    held[cur.id] = given  # keep the artifacts: after the request is handled this node counts as done and need not hand them over again
                given = None
            elif given is None and "give_up" not in r:
                given = held.get(cur.id)
                if given is None and "done" in r and not (st["gate_refused"] or st["gate_failed"]):
                    if defn.deliverable and cur.id == defn.deliverable:
                        got = r.get("artifacts") if isinstance(r.get("artifacts"), dict) else {}
                        asked[cur.id] = [k for k in cur.produces if not got.get(k)]
                    else:
                        given, st["by_done"] = {}, True  # done only marks this node done (no artifacts handed over means no artifacts)
            if "give_up" in r or given is not None:
                asked.pop(cur.id, None)
            if given is not None:
                held.pop(cur.id, None)
                newly, arts[cur.id] = cur, given
        if newly:
            done.add(newly.id)
        if defn.deliverable and cur and cur.id == defn.deliverable and cur.id in asked and cur.id not in done:
            st["deliverable_missing"] = asked[cur.id]
        if any(_sia_gate(defn, n) and e.get("step") == n.id for n in defn.nodes):
            done = set()
    return done, newly, arts, st


def _enter(defn, node, item, request, h, arts, st=None) -> dict:
    if node.kind == "gate":
        # Parameters come from upstream stations' artifacts; several sources are joined in order with blank lines
        fields = {k: "\n\n".join(str(arts.get(s, {}).get(a, "")) for s, a in (r.split(".") for r in refs))
                  for k, refs in node.params}
        return _kernel(node.op, node.id, **fields)
    if _LINE.get() is not None:
        return _enter_line(defn, node, item, request, h, arts, st)
    if _sia_gate(defn, node):
        return _next(REVIEWER, "review", _review_prompt(item, request, h), False)
    if defn is DEFAULT_DEFINITION:  # on the default Line the other station is the implementer's own station
        # Under an external project's target description the Kernel paragraph is not added: an Order carrying both project: and kernel-line follows the external project (ADR-0023, #611)
        kernel_line = _tgt() is target.SIA and is_kernel_line(item)
        prompt = kickoff.builder(item, request, is_bugfix(item), _remote_check_names(item), _tgt().get("project"),
                                 kernel_line)
        return _next(IMPLEMENTER, node.id, prompt, False)


def _line_prior_reports(h: list[dict], node) -> list[str]:
    """Verbatim fail reports this station gave earlier."""
    out = []
    for e in h:
        r = e.get("result") if isinstance(e.get("result"), dict) else {}
        if e.get("step") == node.id and e.get("role") == node.role and not e.get("kernel") and r.get("verdict") == "fail":
            out.append(_review_text(r) or str(e.get("output", "")))
    return out


# Byte budget (UTF-8 bytes; #671 item 4) for the "earlier fail reports" section of a Line package's review prompt.
# Basis: the Kernel cannot start a prompt over 120000 bytes. This section takes at most 60000 bytes (numbered
# lines, the omission note and truncation text all count), leaving 60000 bytes for the rest (the locked Order
# text, project description, tool list, rules, pass criteria, the last artifacts and the change-note template):
# the test Line packages without earlier reports have a review prompt of about 4500 bytes, of which the fixed
# rules and template are about 4000 bytes; the locked text is the longest part of the rest, and a long Order of
# around 20000 bytes still leaves more than a factor of two. The rest itself has no limit (not in #695).
LINE_PRIOR_REPORTS_BUDGET = kickoff.LINE_PRIOR_BUDGET


def _line_prior_text(prior: list[str]) -> str:
    return kickoff.line_prior_reports(prior, LINE_PRIOR_REPORTS_BUDGET)


def _enter_line(defn, node, item, request, h, arts, st=None) -> dict:
    """A station's prompt on a Line package: the project and its check (kickoff.line_preamble), the role prompt,
    the station's criteria, the work (kickoff.line_station_start), what the stations before handed over, and how to
    answer. A reviewing station begins with the review skill's command (the Kernel counts only such a review turn)."""
    ctx, tgt, seat = _LINE.get(), _tgt(), node.role
    work = kickoff.line_station_start(item, request)
    head = [kickoff.line_preamble(tgt["project"], node.reviews, REVIEW_COPY, ctx.tools)]
    rname = ctx.role_of.get(node.id, seat)
    rprompt = ctx.role_prompts.get(rname)
    head.append(f"Your role: {rname}." + (f"\n{rprompt}" if rprompt else ""))
    if node.brief:
        head.append(node.brief)
    st_def = ctx.library.get(node.station)
    crit = ""
    if st_def is not None:
        crit = kickoff.line_criteria([c for c, _ in definition.effective_criteria(st_def, node.criteria)])
    upstream_arts = [(name, src, val) for src in node.needs for name, val in arts.get(src, {}).items()]
    upstream_missing = [(src, up.produces) for src in node.needs for up in defn.nodes
                        if up.id == src and up.produces and not arts.get(src)]
    upstream = kickoff.line_upstream(upstream_arts, upstream_missing) if (upstream_arts or upstream_missing) else ""
    if _data_review(defn, node):
        prior = _line_prior_reports(h, node)
        body = [kickoff.line_review_start(item, request, REVIEW_COPY, bool(tgt.get("project", {}).get("empty")))]
        body += head
        if crit:
            body.append(crit)
        if upstream:
            body.append(upstream)
        if prior:
            body.append(kickoff.line_prior_section(prior))
        body.append(kickoff.line_review_result(node.produces))
        body.append(kickoff.PROJECT_NOTE_ASK)
        return _next(node.role, node.id, "\n\n".join(b for b in body if b), False)
    parts = head + ([crit] if crit else []) + [work]
    if upstream:
        parts.append(upstream)
    feedback = (st or {}).get("feedback", {}).get(node.id)
    if feedback:
        parts.append(kickoff.line_feedback(feedback, node.produces))
    parts.append(kickoff.line_work_result(node.produces, tuple(s for s, r in SKILL_ROLES.items() if r == seat)))
    return _next(node.role, node.id, "\n\n".join(parts), False)


def _deliverable(defn, arts: dict) -> str:
    """Deliverable convention (definition module docstring): the full text of the tail node's artifacts named by
    definition.deliverable is appended after the ending summary; nothing is appended when no node is named."""
    parts = [f"{name}:\n{val}" for name, val in arts.get(defn.deliverable, {}).items()] if defn.deliverable else []
    return ("\n\nDeliverable\n" + "\n\n".join(parts)) if parts else ""



def _stalled(h: list[dict], node, since: int = -1) -> str:
    """Returns why the Run ends: "idle" (idle turns) or "skills" (skill requests over the limit), or an empty
    string when neither limit is reached."""
    """How it is counted: a node waiting for a verdict or artifacts whose same role kept going without handing in,
    after being nudged, stops once the limit is reached, so it cannot idle and burn budget.
    Scope: the trailing run of the same role, non-Kernel records, with a step that is this node, `work` after a
    refused request, or a skill run (skill:...); a different role, a Kernel record or another node ends it, and
    no round inside the scope resets the counts.
    Counting: the round where the node first enters does not count; a skill-run round is not an idle turn; a
    round requesting a skill is not an idle turn either, but more than MAX_SKILL_REQUESTS skill requests in this
    scope also end the Run (whether or not the request was accepted); every other round (an empty hand-in after
    a nudge, or `work` after a refused request, handing in nothing) counts as one idle turn.
    since: rounds at an index in h not greater than it are not idle turns (the round recording the first verdict
    is not idle; rewrite rounds for the change note are capped by MAX_NOTE_RETRIES, and idle turns count from
    after the round where the note became acceptable); skill request counts are not affected by it."""
    run: list[tuple[int, dict]] = []
    for i in range(len(h) - 1, -1, -1):
        e = h[i]
        step = str(e.get("step", ""))
        if e.get("role") != node.role or e.get("kernel") or not (step in (node.id, "work") or step.startswith("skill:")):
            break
        run.append((i, e))
    run.reverse()
    if run and run[0][1].get("step") == node.id:
        run = run[1:]  # the round where the node first enters
    reqs = idle = 0
    for i, e in run:
        r = e.get("result")
        if isinstance(r, dict) and isinstance(r.get("skill"), str):
            reqs += 1
        elif not str(e.get("step", "")).startswith("skill:") and i > since:
            idle += 1
    if idle >= MAX_IDLE_TURNS:
        return "idle"
    return "skills" if reqs > MAX_SKILL_REQUESTS else ""


def _advance(defn, h, item, request) -> dict | None:
    """When the last record finished the current node, works out the next step; otherwise returns None."""
    done, newly, arts, st = _walk(defn, h, item)
    if st["failed"]:
        return _finish(defn, False, st["failed"], h[-1].get("role"))
    if st["retry"]:
        return _enter(defn, st["retry"], item, request, h, arts, st)
    g = st["gate_failed"]
    if g and h[-1].get("kernel") == g.op and h[-1].get("step") in (g.id, g.op, None):
        if st["gate_fails"] > MAX_RETURNS:
            return _finish(defn, False,
                           f"The Line did not pass: the Kernel could not do {g.op} {st['gate_fails']} times in a row: "
                           f"{h[-1].get('output', '')}", h[-1].get("role"))
        return _next(g.role, g.id, kickoff.line_gate_refused(h[-1].get("output", ""), h[-1].get("data")), True)
    gr = st["gate_refused"]
    if gr and h[-1].get("kernel") == gr.op and h[-1].get("step") in (gr.id, gr.op, None) and st["refusals"] > MAX_RETURNS:
        # An argument-free gate (review_copy) that the Kernel keeps refusing is neither idling nor reviewed; without a cap it would loop forever (#106)
        return _finish(defn, False,
                       f"The Line did not pass: the Kernel refused {gr.op} {st['refusals']} times in a row: "
                       f"{h[-1].get('output', '')}", h[-1].get("role"))
    missing = st.get("deliverable_missing")
    if missing:
        n = next(x for x in defn.nodes if x.id == defn.deliverable)
        names = ", ".join(missing)
        if _stalled(h, n):
            return _finish(defn, False,
                           f'The Line did not pass: station "{n.id}" did not hand over its artifacts ({names}).',
                           h[-1].get("role"))
        return _next(n.role, n.id,
                     f'Station "{n.id}" wrote done without handing over its artifacts; please hand over: {names}.', True)
    if st["awaiting"]:
        n = st["awaiting"]
        last = h[-1].get("result") if isinstance(h[-1].get("result"), dict) else {}
        if "give_up" in last:  # the reviewer gave up: stop nudging and let _implementer close as given up
            return None
        stalled = _stalled(h, n, max(st["note_ok_at"].get(n.id, -1), st["verdict_at"].get(n.id, -1)))
        note = st.get("note")
        if note and stalled == "idle":
            stalled = ""  # rewrite rounds for the change note are capped by MAX_NOTE_RETRIES (each unacceptable hand-in counts) and are not idle turns
        if stalled:
            if stalled == "skills":
                why = _skill_cap_text(n.id)
            elif st["verdicts"].get(n.id):
                why = (f'The Line did not pass: station "{n.id}" gave its verdict, but did not hand over its '
                       f"artifacts ({', '.join(n.produces)}).")
            else:
                why = _no_verdict_text(n.id)
            return _finish(defn, False, why, h[-1].get("role"))
        skill_turn = bool(st.get("skill_verdict") or st.get("skill_turn"))
        if note and skill_turn:
            return _next(n.role, n.id, kickoff.LINE_SKILL_NOT_COUNT + " "
                         + kickoff.note_rewrite(note["bad"], note["tries"], MAX_NOTE_RETRIES, bool(item), project=True),
                         True)
        if skill_turn and st["verdicts"].get(n.id) == "pass":
            # pass recorded, change note acceptable (unacceptable ones are in the branch above), only artifacts missing: describe that state (#700 item 1)
            return _next(n.role, n.id, kickoff.line_recorded_pass(n.produces, note_ok=True, skill_round=True), True)
        if skill_turn:
            return _next(n.role, n.id, kickoff.line_no_verdict(n.produces, skill_round=True), True)
        if note:
            return _next(n.role, n.id, kickoff.note_rewrite(
                note["bad"], note["tries"], MAX_NOTE_RETRIES, bool(item), project=True), True)
        if st["verdicts"].get(n.id) == "pass":
            return _next(n.role, n.id, kickoff.line_recorded_pass(n.produces, note_ok=True), True)
        return _next(n.role, n.id, kickoff.line_no_verdict(n.produces), True)
    if not newly:
        return None
    nxt = _current(defn, done)
    if nxt is None:
        return _finish(defn, True, "Each station of the Line is done." + _deliverable(defn, arts),
                       h[-1].get("role"))
    return _enter(defn, nxt, item, request, h, arts, st)


def decide(msg: dict) -> dict:
    """msg is the orchestration input. A message that holds a "line" key carries a Line package (sia/linepackage.py),
    which is read here; one that cannot be read raises DefinitionError."""
    line = linepackage.load(msg) if "line" in msg else None
    if line is None:
        return _decide_target(msg)
    h = [_line_entry(e) for e in msg.get("history") or []]
    token = _LINE.set(line)
    try:
        out = _decide_target({**msg, "history": h}, line.defn)
    finally:
        _LINE.reset(token)
    return _line_output(out, line, h)


def _decode_station(s):
    """The station the Kernel records may not hold a colon: in output wrapup:ok is written wrapup-ok and skill:x
    as skill-x; convert back when reading history."""
    if not isinstance(s, str):
        return s
    if s in ("wrapup-ok", "wrapup-fail"):
        return s.replace("-", ":", 1)
    return "skill:" + s[len("skill-"):] if s.startswith("skill-") else s


def _encode_station(s: str) -> str:
    return s.replace(":", "-")


def _line_entry(e: dict) -> dict:
    """History entries are identified by step: a `step` in the entry is used (only if absent is `station` read),
    converted back to the orchestration's internal step names. station records the node id of the station it
    belongs to, while the step of nudge and skill turns differs from it."""
    s = e.get("step", e.get("station"))
    return e if s is None else {**e, "step": _decode_station(s)}


def _owner(step, ids: set, prev):
    """Which station's session this step belongs to: an agent node itself, or the wrap-up; gates, skills, nudges
    and replies all belong to the station before."""
    if step in ids:
        return step
    return "wrapup" if isinstance(step, str) and step.startswith("wrapup:") else prev


def _line_output(out: dict, line, h: list[dict]) -> dict:
    """Output when following a Line package: the outer level carries the line name; in next, step is the
    orchestration's internal step name (colons replaced by hyphens), station is the node id of the station this
    round belongs to (nudge and skill turns within the same station too), and equals step for the wrap-up or when
    no station can be worked out; entering a new station always starts a new session; a nudge to review in a
    reviewing station also begins with code-review (the Kernel accepts only such review turns)."""
    out = {**out, "line": line.name}
    n = out.get("next")
    if not n:
        return out
    ids = {x.id for x in line.defn.nodes if x.kind == "agent"}
    reviewing = {x.id for x in line.defn.nodes if x.kind == "agent" and x.reviews}
    seat, last = n["role"], {}
    for e in h:
        if not e.get("kernel") and e.get("role"):
            last[e["role"]] = _owner(e.get("step"), ids, last.get(e["role"]))
    owner = _owner(n["step"], ids, last.get(seat))
    prompt = n["prompt"]
    if owner in reviewing and not prompt.startswith(f"/{PLUGIN}:"):
        prompt = kickoff.line_review_prefix(REVIEW_COPY, prompt)
    step = _encode_station(n["step"])
    out["next"] = {"role": seat, "station": owner if owner in ids else step, "step": step, "prompt": prompt,
                   "continue": bool(n["continue"]) and owner is not None and last.get(seat) == owner}
    return out


def _decide_target(msg: dict, defn=None) -> dict:
    try:
        tgt = target.for_input(msg)
    except target.TargetError as e:  # the Kernel's project description has a shape SIA does not know: do not guess; close as failed and say why
        return _done(False, f"What the Kernel said about the project has a form that SIA does not know: {e}")
    token = _TARGET.set(tgt)
    try:
        return _decide(msg, defn)
    finally:
        _TARGET.reset(token)


def _decide(msg: dict, defn=None) -> dict:
    defn = defn or DEFAULT_DEFINITION
    definition.check_executable(defn)
    item, request = msg.get("item"), msg.get("request", "")
    # A round that ended with a question does not count; only the round in the same session after the answer is handed back counts.
    h = [e for e in (msg.get("history") or []) if "question" not in e]
    legacy = any(_sia_gate(defn, n) for n in defn.nodes)  # only the default Line has the reviewer verdict, change note and wrap-up
    if legacy:
        h = _hold_bugfix_passes(_merge_rewrites(_drop_uncounted_passes(h), item), item)
    if not h:
        return _enter(defn, _current(defn, set()), item, request, h, {})
    last = h[-1]
    if not last.get("ok") and not last.get("kernel"):
        return _done(False, f"The step {last.get('step')} did not end well: {last.get('output', '')}")
    # A request the Kernel did not carry out (for example amending locked content without a reason, or without the decision maker's approval) goes back to the side that made it, which decides what to do next.
    wrapping = _wrapup(h) if defn.wrapup else ""
    if last.get("kernel"):
        nxt = None if wrapping else _advance(defn, h, item, request)
        if nxt:
            return nxt
        asker = next((e["role"] for e in reversed(h[:-1]) if e.get("role")), IMPLEMENTER)
        role = defn.wrapup.role if wrapping else asker
        step = "work"
        reply = kickoff.kernel_reply(last.get("output", ""), last.get("data"))
        if legacy and not wrapping and role == REVIEWER:  # all that a review asks of the Kernel is an amend
            return _ask_reviewer(kickoff.order_changed(reply, item, request, REVIEW_COPY) if last.get("ok")
                                 else kickoff.order_stays(reply), step)
        if legacy and not wrapping and role == IMPLEMENTER and last.get("kernel") == "amend" and last.get("ok") and item:
            return _next(role, step, kickoff.order_changed_builder(reply, item, request), True)
        if not legacy and not wrapping:  # Line package: when a reply goes back, the step name is the current node's id
            cur = _current(defn, _walk(defn, h, item)[0])
            if cur and cur.kind == "agent" and cur.role == role:
                step = cur.id
        return _next(role, step, reply, True)
    r = last.get("result") if isinstance(last.get("result"), dict) else {}
    if wrapping:
        return _reviewer_wrapup(h, r, wrapping, defn,
                                _wrapup_end_text(defn, h, item, request, wrapping == "ok"))
    if last.get("role") == REVIEWER and legacy:
        return _verdict(h, r, item, defn, request)
    return _implementer(h, r, item, defn, request, last.get("role") or IMPLEMENTER, legacy)


def _wrapup_start(h: list[dict]) -> int | None:
    """Where the wrap-up starts: the first record whose step begins with wrapup:; None when the wrap-up has not started."""
    return next((i for i, e in enumerate(h) if str(e.get("step", "")).startswith("wrapup:")), None)


def _wrapup(h: list[dict]) -> str:
    """Once inside the wrap-up stage, returns the verdict ("ok"/"fail"); otherwise an empty string."""
    i = _wrapup_start(h)
    return "" if i is None else h[i]["step"].split(":", 1)[1]


def _skill_request(role: str, r: dict, allow: tuple | None = None) -> dict | None:
    """allow: the skill names this Line allows to request in its wrap-up; a skill not in the list (or unknown) is
    not started, instead of letting anything that exists through."""
    skill = r.get("skill")
    if not isinstance(skill, str):
        return None
    acts_as = role if role in (IMPLEMENTER, REVIEWER) else (REVIEWER if role == REVIEWER else IMPLEMENTER)  # a role name taken from the flow is treated as the implementer
    permitted = (skill in allow and skill in SKILL_ROLES) if allow is not None else SKILL_ROLES.get(skill) == acts_as
    if not permitted:  # in the wrap-up only the Line's allow list counts; no extra per-role permission is layered on
        allowed = allow if allow is not None else [s for s, r in SKILL_ROLES.items() if r == acts_as]
        return _next(role, "work", kickoff.skill_not_started(skill, allowed), True)
    args = r.get("args") if isinstance(r.get("args"), str) else ""
    return _next(role, f"skill:{skill}", slash(skill, args), True)


def _implementer(h: list[dict], r: dict, item: dict | None, defn, request: str, role: str, legacy: bool = True) -> dict:
    if not legacy and isinstance(r.get("skill"), str) and _skill_streak(h, role) > MAX_SKILL_REQUESTS:
        # Nodes in a Line package request a skill every turn: _pre_request would answer forever, so the cap is enforced here
        cur = _current(defn, _walk(defn, h, item)[0])
        why = (_skill_cap_text(cur.id) if cur is not None and cur.reviews else
               f"The Line did not pass: {role} asked for a skill more than {MAX_SKILL_REQUESTS} times in a row.")
        return _finish(defn, False, why, role)
    if _remote_check_request(role, r) and _review_passed(h):
        return _next(role, "work", kickoff.REMOTE_CHECK_AFTER_PASS, True)
    req = _pre_request(role, r, item)
    if req:
        return req
    nxt = None
    if not legacy and "done" in r and "give_up" not in r:
        done_set, _n, _a, wst = _walk(defn, h, item)
        if not (wst["by_done"] and _current(defn, done_set) is None):  # the last node wrote done: go through the ending below and keep the done summary
            nxt = _advance(defn, h, item, request)
    else:
        nxt = _advance(defn, h, item, request)
    if nxt:
        return nxt
    if "done" in r or "give_up" in r:
        ok = "done" in r
        summary = str(r.get("done") if ok else r.get("give_up"))
        reviews = [e for e in h if _verdict_due(e) or e.get("step") == "review"] if legacy else []
        if ok and reviews and (reviews[-1].get("result") or {}).get("verdict") != "pass":
            # The last review failed, the implementer neither fixed the change nor handed it to review again, and reported done: it cannot close as passed.
            _record_end(False, f'The Line did not pass: the work was reported as done before station '
                               f'"{defn.wrapup.node}" passed it: {summary}')
            return _next(REVIEWER, "wrapup:fail",
                         _wrapup_text("fail (the last review failed and the builder wrapped up without fixing it)",
                                        False), True)
        if ok and legacy and _walk(defn, h, item)[3]["gate_refused"]:
            # review_copy was refused by the Kernel and never succeeded after, so nothing was reviewed and the implementer reports done: it cannot close as passed, but as failed
            return _done(False, "The Line did not pass: the Kernel refused review_copy, so nobody reviewed what "
                                f"was reported as done: {summary}")
        if legacy and any(e.get("role") == REVIEWER for e in h):
            _record_end(ok, _builder_end(ok, summary))
            return _next(REVIEWER, "wrapup:" + ("ok" if ok else "fail"),
                         _wrapup_text("pass, and the builder wrapped up" if ok else "the builder gave up", ok), True)
        if not legacy:  # on a Line that declares a wrap-up, the implementer reporting done cannot skip the wrap-up
            done_set, _n, arts, gst = _walk(defn, h, item)
            pending = gst["gate_failed"] or gst["gate_refused"]
            if ok and pending:  # a gate was refused and has not succeeded on retry: the work did not get done
                return _finish(defn, False,
                               f"The Line did not pass: the Kernel did not do {pending.op}, and the work was "
                               f"reported as done all the same: {summary}", role)
            if ok and defn.wrapup and defn.wrapup.node not in done_set:
                return _finish(defn, False,
                               f'The Line did not pass: the work was reported as done before station '
                               f'"{defn.wrapup.node}" passed it: {summary}', role)
            if ok:
                summary += _deliverable(defn, arts)
            if defn.wrapup is None:  # without a wrap-up the ending summary stays as it is (#183)
                return _done(ok, summary)
            return _finish(defn, ok, _builder_end(ok, summary), role)
        return _done(ok, _builder_end(ok, summary))
    idle = 0
    for e in reversed(h):
        if e.get("role") != role or (e.get("result") or {}):
            break
        idle += 1
    if idle >= MAX_IDLE_TURNS:
        return _finish(defn, False, f"The Line did not pass: {idle} turns in a row ended without a result.", role)
    if _LINE.get() is None:
        return _next(role, "work", kickoff.IDLE, True)
    cur = _current(defn, _walk(defn, h, item)[0])
    return _next(role, "work", kickoff.line_idle(cur.produces if cur is not None else ()), True)


def _bad_note(r: dict, item: dict | None = None, before: list[dict] | None = None) -> list[str]:
    """Reasons the wrap-up change note is not acceptable. For a bug-fix Order (when item and the history before
    this round are given): lines inside fences copied verbatim from the repro the implementer handed in last do
    not take part in the check; the note text stays untouched, only the check ignores those lines."""
    text = r.get("change_note") or ""
    if isinstance(text, str) and is_bugfix(item):
        text = _without_pasted_repro(text, _repro(before or []))
    return change_note.problems(text, _tgt()["note"])


INHERITED = ("verdict", "report", "followups", "followups_title")


def _drop_uncounted_passes(h: list[dict]) -> list[dict]:
    """A pass written in the turn of a skill other than the review is no verdict: the Kernel counts none from there."""
    out = []
    for e in h:
        step, res = str(e.get("step", "")), e.get("result")
        if _verdict_due(e) and step.startswith("skill:") and step != "skill:code-review" \
                and isinstance(res, dict) and res.get("verdict") == "pass":
            e = {**e, "result": {k: v for k, v in res.items() if k != "verdict"}, "uncounted_pass": True}
        out.append(e)
    return out


def _merge_rewrites(h: list[dict], item: dict | None = None) -> list[dict]:
    """A pass whose change note is sent back waits for the new note (#154): the round that brings it keeps the verdict,
    the report and the follow-ups that it does not write again. The pass waits no longer once the reviewer writes
    another verdict, a new review starts (the builder's turn, a new review copy), or the Order changed: then it was a
    pass against the old text."""
    out, pending = [], None
    for i, e in enumerate(h):
        res = e.get("result") if isinstance(e.get("result"), dict) else {}
        if _round_start(e) or (e.get("kernel") == "amend" and e.get("ok")):
            pending = None
        elif _verdict_due(e):  # a skill request or an amend-only round is not a conclusion; the earlier pass still waits
            if pending is not None and res.get("verdict", "pass") == "pass":
                res = {**{k: pending[k] for k in INHERITED if k in pending and k not in res}, **res}
                e = {**e, "result": res}
            pending = res if res.get("verdict") == "pass" and _bad_note(res, item, h[:i]) else None
        elif res.get("verdict", "pass") != "pass":  # written beside an amend
            pending = None
        out.append(e)
    return out


def _note_tries(h: list[dict], item: dict | None = None) -> int:
    """How many times in this review a pass came with an unacceptable change note (including the first)."""
    n = 0
    for i in range(len(h) - 1, -1, -1):
        e = h[i]
        if _round_start(e):
            break
        res = e.get("result") if isinstance(e.get("result"), dict) else {}
        if _conclusion(e) and res.get("verdict") == "pass" and _bad_note(res, item, h[:i]):
            n += 1
    return n


def _no_verdict_rounds(h: list[dict]) -> int:
    """How many rounds of this review ended without a verdict. A skill round or an amend between them does not start the
    count again, or a reviewer that alternates would never reach the limit."""
    n = 0
    for e in reversed(h):
        if _round_start(e):
            break
        if _no_verdict(e):
            n += 1
    return n


def _bad_amend(r: dict, item: dict | None) -> dict | None:
    """The reviewer wrote an amend that cannot take effect (together with a verdict, or with no Order to change):
    sent back to the reviewer to rewrite, not counted as a fail."""
    if not isinstance(r.get("amend"), dict):
        return None
    if "verdict" in r:
        why = kickoff.AMEND_AND_VERDICT
    elif not item:
        why = kickoff.AMEND_WITHOUT_ORDER
    else:
        return None
    return _ask_reviewer(why)


def _review_station(defn) -> str:
    """The node id of the review station on the default Line."""
    return next((n.id for n in (defn.nodes if defn else ()) if _sia_gate(defn, n)), "review")


def _order_amended_since_builder_turn(h: list[dict]) -> bool:
    """True when an amend was approved after the builder's last turn and before now (#1434)."""
    for e in reversed(h):
        if e.get("role") == IMPLEMENTER and not e.get("kernel"):
            return False
        if e.get("kernel") == "amend" and e.get("ok"):
            return True
    return False


def _verdict(h: list[dict], r: dict, item: dict | None, defn=None, request: str = "") -> dict:
    if _bad_amend(r, item):
        return _bad_amend(r, item)
    if "verdict" not in r and _amend_problem(r, item):
        return _ask_reviewer(_amend_problem(r, item))
    if "verdict" not in r and _amend_request(r, item):
        return _amend_request(r, item)
    if "verdict" not in r:
        req = _skill_request(REVIEWER, r)
        if req:  # a review round that only requests a skill is not a review conclusion: not a fail, but there is a cap on consecutive requests
            if _skill_streak(h, REVIEWER) > MAX_SKILL_REQUESTS:
                _record_end(False, _skill_cap_text(_review_station(defn)))
                return _next(REVIEWER, "wrapup:fail",
                             _wrapup_text(f"fail (the reviewer asked for a skill more than {MAX_SKILL_REQUESTS} times in a row)",
                                            False), True)
            nxt = req["next"]  # a skill that starts brings its own command
            return req if nxt["step"].startswith("skill:") else _ask_reviewer(nxt["prompt"], nxt["step"])
    if _no_verdict(h[-1]):
        if _no_verdict_rounds(h) > MAX_IDLE_TURNS:
            _record_end(False, _no_verdict_text(_review_station(defn)))
            return _next(REVIEWER, "wrapup:fail", _wrapup_text(
                f"fail (the reviewer was asked for its verdict {MAX_IDLE_TURNS} times and gave none)", False), True)
        return _ask_reviewer(kickoff.no_verdict(REVIEW_COPY, other_skill=bool(h[-1].get("uncounted_pass"))))
    if r.get("verdict") == "pass":
        bad = _bad_note(r, item, h[:-1])
        if bad:
            # A pass must come with an acceptable change note; if not, the reviewer is sent back to rewrite it (#66).
            # tries includes the first pass: the k-th send-back for rewriting (k <= MAX_NOTE_RETRIES); if it is still unacceptable after MAX send-backs, the Run closes.
            tries = _note_tries(h, item)
            if tries > MAX_NOTE_RETRIES:
                _record_end(False, _note_cap_text(_review_station(defn), bad))
                return _next(REVIEWER, "wrapup:fail", _wrapup_text(
                    f"fail (the change note was sent back {MAX_NOTE_RETRIES} times and is still not acceptable)", False), True)
            # Bug-fix Orders (#744, #748): when a fence in the note closed early on a backtick line in the output, say why and how to fix it.
            short = _fence_too_short(r.get("change_note"), _repro(h[:-1])) if is_bugfix(item) else 0
            hint = (f"\nThe builder's output has a line of {short} backticks, which closed your fence early; "
                    f"open and close that fence with at least {short + 1} backticks." if short else "")
            return _next(REVIEWER, "review", kickoff.note_rewrite(bad, tries, MAX_NOTE_RETRIES, bool(item), hint,
                                                                  project=bool(_tgt().get("project"))), True)
        return _next(IMPLEMENTER, "work", kickoff.PASS, True)
    fails = sum(1 for e in h if _conclusion(e) and (e.get("result") or {}).get("verdict") != "pass")
    report = r.get("report") or h[-1].get("output", "")
    if fails > MAX_RETURNS:
        _record_end(False, _return_cap_text(_review_station(defn), MAX_RETURNS, report))
        return _next(REVIEWER, "wrapup:fail",
                     _wrapup_text(f"fail (returned to the builder {MAX_RETURNS} times, the limit)", False), True)
    return _next(IMPLEMENTER, "fix",
                 kickoff.fix(report, is_bugfix(item), last=fails == MAX_RETURNS,
                             item=item if _order_amended_since_builder_turn(h) else None, request=request), True)


def _pending_followups(h: list[dict]) -> dict | None:
    """Turns the followups a reviewer carried on a pass into one issue (filed only once); None when there are none or they were already filed."""
    res: dict = {}
    start = _wrapup_start(h)
    for e in h if start is None else h[:start]:  # after the wrap-up starts, the reviewer's replies are not review conclusions
        if _conclusion(e) and (e.get("result") or {}).get("verdict") == "pass":
            res = e.get("result") or {}
    items = res.get("followups")
    items = [f for f in items if isinstance(f, dict) and f.get("title")] if isinstance(items, list) else []
    if not items or any(e.get("step") == "wrapup-followup" for e in h):
        return None
    title = res.get("followups_title") or kickoff.followups_title(items[0]["title"], len(items))
    prefix = _tgt()["followup_prefix"]  # in a project Run a "[project name] " prefix is added to the title; empty for SIA itself
    if prefix and not title.startswith(prefix.strip()):
        title = prefix + title
    body = "\n\n".join(f"{i}. {f['title']}\n{f.get('body', '')}".rstrip() for i, f in enumerate(items, 1))
    return {"title": title, "body": body}


def _skill_streak(h: list[dict], role: str) -> int:
    """How many turns in a row at the end this role requested a skill (whether or not the request was accepted);
    once in the wrap-up stage, counting starts only from the wrapup: turn."""
    n = 0
    for e in reversed(h):
        if e.get("role") != role or not _skill_only(e):
            break
        n += 1
        if e.get("step", "").startswith("wrapup:"):
            break
    return n


def _wrapup_skills(defn) -> tuple | None:
    """Skills a non-default Line's wrap-up may request: the definition's skills when given, otherwise only the reviewer's skills."""
    if defn is DEFAULT_DEFINITION:
        return None
    return defn.wrapup.skills if defn.wrapup.skills is not None else tuple(s for s, r in SKILL_ROLES.items() if r == REVIEWER)


def _reviewer_wrapup(h: list[dict], r: dict, verdict: str, defn, end_text: str = "") -> dict:
    """Wrap-up: who does it and what they may request is read from defn.wrapup; the default Line is the reviewer, who may request anything."""
    w = defn.wrapup
    allowed = w.requests
    req = _skill_request(w.role, r, _wrapup_skills(defn)) if "skill" in allowed else None
    if req:
        if _skill_streak(h, w.role) > MAX_SKILL_REQUESTS:
            return _done(False, f"The Line did not pass: the wrap-up asked for a skill more than "
                                f"{MAX_SKILL_REQUESTS} times in a row.")
        return req
    if verdict == "ok" and defn is DEFAULT_DEFINITION:
        pending = _pending_followups(h)
        if pending:
            return _kernel("file_issue", "wrapup-followup", title=pending["title"], body=pending["body"])
    if "file_issue" in allowed and isinstance(r.get("file_issue"), dict):
        return _kernel("file_issue", "wrapup-op", title=r["file_issue"].get("title"),
                       body=r["file_issue"].get("body"))
    if "suggest_label" in allowed and isinstance(r.get("suggest_label"), dict):
        s = r["suggest_label"]
        return _kernel("suggest_label", "wrapup-op", issue=s.get("issue"), label=s.get("label"),
                       note=s.get("note", ""))
    if end_text:
        return _done(verdict == "ok", end_text)
    if verdict == "ok":
        return _done(True, "Review passed the change.")
    last = _last_verdict(h)
    if last.get("verdict") == "fail":
        why = last.get("why")
        if isinstance(why, str) and why.strip():
            return _done(False, f"Review did not pass the change: {why}")
        return _done(False, "Review did not pass the change.")
    return _done(False, "The work ended without a finished change.")


def _wrapup_end_text(defn, h: list[dict], item: dict | None, request: str, ok: bool) -> str:
    """The ending text the table gave at the round the wrap-up started; empty string when none (falls back to the existing wrap-up ending text)."""
    start = _wrapup_start(h)
    if start is None:
        return ""
    cap: list = []
    token = _CAPTURE_END.set(cap)
    try:
        _decide({"history": h[:start], "item": item, "request": request}, defn)
    finally:
        _CAPTURE_END.reset(token)
    return next((text for was_ok, text in reversed(cap) if was_ok == ok), "")


def _last_verdict(h: list[dict]) -> dict:
    """The result of the latest review conclusion (_conclusion); replies from the reviewer after the wrap-up started do not count, and it is empty when there is no conclusion yet."""
    start = _wrapup_start(h)
    for e in reversed(h if start is None else h[:start]):
        if _conclusion(e):
            res = e.get("result")
            return res if isinstance(res, dict) else {}
    return {}
