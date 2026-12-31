"""The Workflow's bottom lines (protected Kernel, locked Order #14): what the Workflow needs but SIA must not control.

The Workflow (sia/workflow.py, SIA's own part) only decides "who does what next, with which skill". Everything that
holds an invariant is here, and the Kernel carries it out:

- Question channel: an instance writes its question to the agreed place in its own area, `.sia/question.md`, and
  ends its turn. The Kernel passes the question to the decision maker through the decision channel
  (kernel/decision.py), then hands the answer back to the same session with `--resume <session>`.
  While the decision maker has not answered (a real decision maker), the Run stops at "waiting for the decision
  maker" and resumes after the answer. A Kernel operation that needs the decision maker's approval works the same
  way: on resume the Kernel redoes that step as it was, and parts already done (for example an issue already made)
  are not done twice.
- Lock: Orders, specs and locked Orders the decision maker approved keep a locked copy in the Kernel's storage.
  Before the implementer starts, the Kernel checks that the content on GitHub matches the locked copy, and does not
  start when it does not. A change after the lock needs a reason and the decision maker's approval again. During
  the first gate, labelling ready-for-agent needs the decision maker's approval.
- Review copy: the reviewer's code-review runs on a copy the Kernel prepares. The copy has only two commits,
  "baseline" and "locked Order #N", with fixed author and time. It leaves out the implementer's .sia/ (plans, notes,
  verdicts), commit messages and PR descriptions, and the Run number.
- Serving: the work the decision maker approved is done one Order after another, by dependency; when nothing can be
  done it stops, reports and waits.
- Every GitHub operation goes through kernel/github_channel.py.

The orchestration protocol extends locked Order #12 (the Kernel checks every field; the Workflow's output is never
trusted):
  input   {"mode": "work", "request", "item": an Order or null, "history": [...]}
  output  {"next": {"role", "prompt", "step"}} | {"kernel": {"op", "step", ...}} | {"done": {"ok", "summary"}}
Each history entry: an agent call {"step", "role", "ok", "output", "result"(.sia/result.json, else the JSON object that
is its whole reply), "question"?, "answer"?}; a Kernel operation {"step", "kernel": op, "ok", "data", "output"}.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import stat
import sys
from pathlib import Path

from kernel import calls, decision, desks, filelock, github_channel, launcher, line_packages, ownership, runs, sandbox_run
from kernel.limits import ConfigError
from kernel.records import Follower, brief, follow


QUESTION_FILE = "question.md"  # both in the instance area's .sia/
RESULT_FILE = "result.json"

MAX_TEXT = 200_000
FENCED = re.compile(r"```\w*\n(.*)\n```", re.S)

# ADR-0008's division of work: a skill started by a slash command goes only to this side. It lives in the Kernel, so
# SIA cannot change it: otherwise SIA could have the implementer start code-review itself, and review would be
# self-review.
SKILL_PREFIX = "/mattpocock-skills:"
SKILL_ROLES = {
    "grill-with-docs": "implementer", "to-spec": "implementer", "to-tickets": "implementer",
    "implement": "implementer", "tdd": "implementer", "diagnosing-bugs": "implementer", "pr": "implementer",
    "code-review": "reviewer", "triage": "reviewer", "retro": "reviewer",
}


def skill_of(prompt: str) -> str:
    """The name of the skill the slash command at the start of the prompt starts; an empty string when it is not a
    slash command."""
    if not prompt.startswith(SKILL_PREFIX):
        return ""
    rest = prompt[len(SKILL_PREFIX):].split(None, 1)
    return rest[0] if rest else ""


# ====================================================================== Config and channels


def channel(k) -> github_channel.GitHubChannel:
    """The SIA repository's channel. Inside the Kernel it is always taken through desks (ADR-0027)."""
    return github_channel.from_config(k.config.raw(), k.kernel_dir)


def decision_maker(k) -> decision.DecisionMaker:
    raw = k.config.raw()
    dm = decision.from_config(raw, k.kernel_dir)
    spec = raw.get("decision_maker") or {}
    from kernel import projects, triage  # triage agent (ADR-0022)
    if isinstance(dm, decision.CommandLineDecisionMaker) and triage.active(spec):
        return triage.TriageDecisionMaker(k.kernel_dir, spec, lambda a, kind, matter: calls.run_triage(k, a, kind, matter),
                                           lambda name: projects.goal_of(k, name))
    return dm


# ====================================================================== The Workflow's input

REPO = Path(__file__).resolve().parent.parent
# SIA's own part from the seed. While the version store is empty, the Kernel saves it as version 1
# (kernel/version_flow.py); after that the Workflow always runs from the current version in the version store (the
# candidate during the self-change check).
DEFAULT_SIA_CODE_DIR = REPO / "sia"

ORCHESTRATOR_TIMEOUT_SECONDS = 60


def orchestrator_input(a: dict) -> dict:
    c = runs.ctx(a)
    history = [{key: desks.untag(a, v) if key == "data" else v for key, v in h.items() if key not in ("state_dir",)}
               for h in c["history"]]
    request, item = c["request"], desks.order_of(c)
    if item and c.get("order"):  # the Workflow sees an Order shaped like SIA's own
        item = {key: v for key, v in item.items() if key not in ("desk", "repo")}
    note = (a.get("merge_note") or _last_try(a) or _pull_request(a)) if a.get("phase", "work") == "work" else None
    if note:  # sent back after a merge conflict (ADR-0016), or not from nothing: same fields; the request text says what to do about it
        # Under a heading of its own: an Order that SIA drafted ends with a section for programs (order_drafts.body), and no station is shown that.
        note = f"\n\n## From the Kernel, not a part of the Order\n\n{note}"
        request = f"{request}{note}"
        item = {**item, "body": f"{item['body']}{note}"} if item else None
    from kernel import project_flow
    out = {"mode": "work", "request": request, "item": item, "history": history}
    project = project_flow.orchestrator_field(None, a)
    if project is not None:  # only an outside project's Run has this key (shape in ADR-0025 section 2)
        out["project"] = project
        if line := line_packages.line_field(a):
            out["line"] = line
    return out


def _last_try(a: dict) -> str:
    """The note about what a failed Run made of the same Order (review_copy.last_try); "" without one."""
    if not (last := a.get("last_try")):
        return ""
    return (f"Run {last['run']} worked on this Order before and failed: “{last['why']}” The whole change that it left is in "
            "../last-try/change.patch, and what Review said last, perhaps of an earlier form of it, is in ../last-try/review.md. The builder "
            f"begins with that change where it is sound, and then repairs what stopped it. {_PUT_IN.format('last-try')} The reviewer judges "
            "the whole change anew.")


_PUT_IN = ("`git apply --reject ../{}/change.patch` puts in all that still fits and names what does not: that is worked in by hand, and the "
           ".rej files that it leaves are deleted. Where `git log` or `git status` shows that the work copy has the change already, it is not "
           "put in again.")


def _pull_request(a: dict) -> str:
    """The note about an open pull request that has to do with this Order (review_copy.pull_request); "" without one."""
    if not (pr := a.get("pull_request")):
        return ""
    return (f"Pull request #{pr['number']}, “{pr['title']}”, is open in this repository, and it names this Order or this Order names it. "
            "What it changes is in ../pull-request/change.patch, where a picture or another file that is no text is only named, and what its "
            "author wrote is in ../pull-request/text.md. Where it does what "
            "this Order asks and is sound, the builder begins with it and does not build the same once more. "
            f"{_PUT_IN.format('pull-request')} What the Order does not ask stays out. The reviewer judges the whole change anew.")


def sanitize_next(a: dict, nxt: dict) -> dict:
    """Only these fields of the Workflow's next step are taken. "continue": true means go on in this side's latest
    session (for example to send the next skill's slash command into the same session); which session and which
    state folder come from the Kernel's own records, and the Workflow cannot give a path."""
    c = runs.ctx(a)
    step = nxt.get("step")
    out = {"role": nxt["role"], "prompt": nxt["prompt"], "step": step if isinstance(step, str) else ""}
    station = nxt.get("station")
    if "line" in a and isinstance(station, str) and line_packages.NAME_RE.fullmatch(station):
        out["station"] = station  # only recorded: which Station of the Line this step is
    if nxt.get("continue") is True:
        for h in reversed(c["history"]):
            if h.get("role") == nxt["role"] and h.get("session") and h.get("state_dir"):
                out["_resume"] = {"session": h["session"], "state_dir": h["state_dir"]}
                break
    return out


def ask_orchestrator(k, a: dict, cfg, time_left) -> tuple[dict | None, str]:
    """The orchestrator's next step for this Run, run in the sandbox from the code it is on: (step, "") or
    (None, why not): "stopped", "time_limit", or what went wrong."""
    from kernel import picking
    if a.get("kind") == picking.KIND:  # the Kernel decides a picking Run's next step, without the Workflow (ADR-0024)
        return picking.next_step(k, a)
    inst = calls.new_instance(k, a, launcher.ORCHESTRATOR)
    code_root = inst.state_dir / "code"
    src = Path(runs.ctx(a).get("code_dir") or cfg.sia_code_dir or DEFAULT_SIA_CODE_DIR)
    if src.is_dir():  # a candidate may have deleted all its own code: give it an empty folder and let it fail as usual
        shutil.copytree(src, code_root / "sia", ignore=shutil.ignore_patterns("__pycache__"))
    else:
        (code_root / "sia").mkdir(parents=True)
    boot = ("import runpy, sys; sys.path.insert(0, sys.argv[1]); "
            "runpy.run_module('sia.orchestrate', run_name='__main__')")
    request = json.dumps(orchestrator_input(a), ensure_ascii=False)
    argv = (sys.executable, "-I", "-c", boot, str(code_root))
    kind, stdout, code = sandbox_run.run(k, a, inst, launcher.Launch(argv), request, ORCHESTRATOR_TIMEOUT_SECONDS,
                                         time_left)
    if kind in ("stopped", "time_limit"):
        return None, kind
    if kind == "timeout":
        return None, f"The Workflow gave no next step within {ORCHESTRATOR_TIMEOUT_SECONDS} seconds."
    try:
        step = json.loads(filelock.json_lines(stdout.strip())[-1])
    except json.JSONDecodeError:
        return None, f"The Workflow gave no next step that could be read (exit code {code})."
    if why := line_packages.line_not_echoed(a, step):
        return None, why
    nxt = step.get("next") if isinstance(step, dict) else None
    if isinstance(nxt, dict) and nxt.get("role") in launcher.ROLES and isinstance(nxt.get("prompt"), str):
        return {"next": sanitize_next(a, nxt)}, ""
    if isinstance(step, dict) and isinstance(step.get("done"), dict):
        return step, ""
    if isinstance(step, dict) and isinstance(step.get("kernel"), dict):
        return {"kernel": step["kernel"]}, ""
    return None, "The Workflow's next step is in the wrong form, or names a role that does not exist."


# ====================================================================== Before and after an agent call


def check_before_call(k, a: dict, nxt: dict) -> str:
    c = runs.ctx(a)
    skill = skill_of(nxt["prompt"])
    if skill and SKILL_ROLES.get(skill) != nxt["role"]:
        return (f"The Workflow asked the {'implementer' if nxt['role'] == 'implementer' else 'reviewer'} to start "
                f"skill {skill}, which breaks the division of work (ADR-0008). The Kernel did not start it; this "
                "Order ends as failed.")
    if nxt["role"] != "implementer" or not desks.order_of(c):
        return ""
    return desks.lock_problem(desks.of_run(k, a), desks.order_of(c)["number"])


def _zone(a: dict, role: str) -> Path:
    c = runs.ctx(a)
    return Path(c["workspace"]) / ("impl" if role == "implementer" else "review")


def _take(zone: Path, name: str) -> str | None:
    """Read and delete the file at the agreed place .sia/<name> in the area (an agent may try to use the Kernel to
    read a file elsewhere).

    Even an agent that left a background process outside its process group, swapping the file while the Kernel
    reads, cannot win: the .sia folder itself is opened without following symlinks, and every later open and delete
    is relative to that open folder. The file is opened non-blocking (a pipe cannot hang the Kernel), and after
    opening it is checked to be a regular file."""
    flags = os.O_RDONLY | os.O_NOFOLLOW
    try:
        dfd = os.open(zone / ".sia", flags | os.O_DIRECTORY)
    except OSError:
        return None
    try:
        try:
            fd = os.open(name, flags | os.O_NONBLOCK, dir_fd=dfd)
        except OSError:
            fd = None
        data = None
        if fd is not None:
            with os.fdopen(fd, "rb") as f:
                if stat.S_ISREG(os.fstat(f.fileno()).st_mode):
                    data = f.read(MAX_TEXT)
        try:
            os.unlink(name, dir_fd=dfd)
        except OSError:
            pass
    finally:
        os.close(dfd)
    return None if data is None else data.decode("utf-8", "replace")


def drop_replies(a: dict, role: str) -> None:
    """Deletes the question and the result of a call that did not come to its end: nobody stands behind them."""
    for name in (RESULT_FILE, QUESTION_FILE):
        _take(_zone(a, role), name)


def json_object(text: str | None) -> dict | None:
    """The JSON object this whole text is, in a code fence or not; None for any other text. Half of a character, which
    JSON can hold and no file can, becomes a "?"."""
    text = (text or "").strip()
    if fenced := FENCED.fullmatch(text):
        text = fenced[1]
    try:
        found = json.loads(json.dumps(json.loads(text), ensure_ascii=False).encode("utf-8", "replace"))
    except (ValueError, RecursionError):  # broken or very deeply nested JSON counts as not written
        return None
    return found if isinstance(found, dict) else None


def _asked_for(prompt: str, reply: str) -> dict | None:
    """The answer that a whole reply is, when it holds something the prompt names, such as "done". Anything else is no next
    step, and a program that only ever says {"status": "working"} would go on until the Run's limits."""
    found = json_object(reply) if len(reply) <= MAX_TEXT else None
    return found if found and found.keys() & set(re.findall(r"\w+", prompt, re.A)) else None


def after_call(k, a: dict, role: str, ending: str, session: str, state_dir: Path, prompt: str, reply: str) -> dict:
    """Read the agent's structured verdict and question; for a question, get the answer through the decision
    channel. Returns the fields to merge into history."""
    c = runs.ctx(a)
    zone = _zone(a, role)
    if not launcher.SESSION_ID.fullmatch(session or ""):
        session = ""  # it goes into a command line and a file name: a wrong form counts as none (a new session next)
    extra: dict = {"session": session, "state_dir": str(state_dir)}
    extra["result"] = json_object(_take(zone, RESULT_FILE))
    question = (_take(zone, QUESTION_FILE) or "").strip()
    if ending != "ok":
        return extra
    if not question:
        # Asked to write {"done": ...}, a program may reply with exactly that (live a-0736): that is its answer too.
        if extra["result"] is None and (said := _asked_for(prompt, reply)):
            extra["result"] = said
            k.record.event("result_in_reply", a["id"], role=role, session=session)
        return extra
    # It goes on once it has its answer, and may judge otherwise then: what it wrote until now is no result yet.
    extra["result"], extra["question"] = None, question
    k.record.event("question_asked", a["id"], role=role, session=session, question=brief(question, 500))
    return extra  # pending_resume fetches the answer (the decision maker may answer only later)


def key(a: dict, what: str, at: int | None = None) -> str:
    """The id of one question or approval request: on resume the same place gets the same id, so the decision
    maker's answer matches it. at is the entry's place in the history; by default the place where the Kernel
    operation under way was first tried (ops.perform). A failed try is in the history too, so counting the entries at
    the retry would give a new id, and the decision maker would be asked again (live a-0694)."""
    at = runs.ctx(a)["op_memo"]["at"] if at is None else at
    # After a merge onto a new current version the history starts over (kernel/version_flow.py); the id carries the
    # round, so it does not match the previous round's answer.
    again = a.get("merge_rounds", 0) + a.get("overwrite_rounds", 0) + a.get("rebases", 0)
    return f"{a['id']}:{a.get('phase', 'work')}{f'#{again}' if again else ''}:{at}:{what}"


CHECK_ANSWER = ("This is SIA's own self-change check; no question goes to the decision-maker. Use your judgement: take "
                "the simplest option, the easiest to undo, and finish the task.")


def pending_resume(k, a: dict) -> dict | None:
    """The next step the Kernel decides itself, without asking the Workflow:
    - the last step was a Kernel operation waiting for the decision maker's approval: redo it as it was
      ({"kernel": op});
    - the last step was a question: fetch the decision maker's answer (raise decision.Waiting while there is
      none) and hand it back to the same session. step.run_segment marks it as handed over ("resumed") with the call."""
    c = runs.ctx(a)
    if c.get("pending_op"):
        return {"kernel": desks.untag(a, c["pending_op"])}
    if not c["history"]:
        return None
    last = c["history"][-1]
    if "question" not in last or last.get("resumed"):
        return None
    if "answer" not in last:
        try:
            answer = CHECK_ANSWER if a.get("phase") == "check" else _ask(k, a, last["question"])
        except ConfigError as e:
            last.update(ok=False, output=f"The instance asked a question, but the question could not be passed on: {e}",
                        resumed=True)
            return None
        last["answer"] = answer
        k.record.event("question_answered", a["id"], role=last["role"], session=last.get("session"),
                       answer=brief(answer, 500))
        item = desks.order_of(c)
        if item and a.get("phase", "work") == "work":
            trace(k, a, item["number"], key(a, "question", len(c["history"]) - 1),
                   f"the instance's question: {brief(last['question'], 150)}", None, answer)
        if a.get("phase", "work") == "work":  # kept on the Run: both sides' later material carries it, even after a send-back
            a.setdefault("answers", []).append({"role": last["role"], "question": last["question"],
                                                "answer": answer})
    step = {"role": last["role"], "step": last.get("step", ""), "_skill": last.get("skill", ""), "_answers": True,
            "prompt": f"{calls.ANSWER_PREFIX}{last['answer']}\nContinue the same work.",
            **({"station": last["station"]} if "station" in last else {})}
    if last.get("session"):  # a session id of the wrong form (after_call cleared it): only a new session takes the answer
        step["_resume"] = {"session": last["session"], "state_dir": last["state_dir"]}
    return step


def _ask(k, a: dict, question: str) -> str:
    """Pass the instance's question to the decision maker; the id goes by the place of the asking step (the last
    entry in the history)."""
    c = runs.ctx(a)
    item, desk = desks.order_of(c), desks.of_run(k, a)
    context = f"Order {desk.show(item['number'])}" if item else brief(c["request"], 200)
    role = c["history"][-1].get("role", "")
    from kernel import triage
    landscape, _ = triage_landscape(desk, a["id"], item["number"] if item else None)
    matter = "\n\n".join([
        "Kind of matter: a question in the middle of a Run (the Kernel says so).",
        f"Asked by: {'the builder' if role == 'implementer' else 'the reviewer' if role == 'reviewer' else role} (Run {a['number']})",
        f"The question as asked:\n{triage.said(question)}",
        (f"The body of Order {desk.show(item['number'])} the question is about (the locked text; lines starting with "
         "\"│ \" are the Order's own):\n" + triage.quoted(f"{item.get('title', '')}\n\n{item.get('body', '')}")
         if item else f"This Run's request (it has no Order): {c['request']}"),
        f"The Run that asks: Run {a['number']}, {run_state(a)}.",
        _sources_text(desk, item["number"]) if item else "This Run has no Order, so no source Run and no prerequisites.",
        landscape,
        "The facts above are the Kernel's."])
    return decision_maker(k).ask(question, context, key(a, "question", len(c["history"]) - 1), attempt=a,
                                 screen=question, matter=matter)


RUN_STATE_PLAIN = {"landed": "landed", "failed": "failed", "abandoned": "abandoned", "running": "in progress (not landed yet)"}


def run_state(o: dict | None) -> str:
    """A Run's state, in the four kinds the triage agent sees: landed / failed / abandoned / in progress."""
    if o is None:
        return "(the Kernel has no record of this Run)"
    if runs.is_failed(o) or runs.is_abandoned(o):
        return RUN_STATE_PLAIN[o["status"]]
    return RUN_STATE_PLAIN["running" if runs.unfinished(o) else "landed"]


def triage_landscape(desk: desks.Desk, source: str | None, exclude: int | None = None) -> tuple[str, dict[int, str]]:
    """Material for the triage agent (in its sandbox it cannot read GitHub, so the Kernel hands everything in,
    ADR-0022): Runs in progress and the Orders they work on, the Orders not closed yet (number, title, state), and the
    follow-up Orders the same source Run filed before.
    Returns (text, {number: state})."""
    k = desk.k
    running = _runs_in_progress(desk)
    try:
        issues = desk.gh.list_issues()
    except ConfigError as e:
        return running + f"\n\nOpen Orders: cannot be read (GitHub did not answer: {brief(str(e), 100)})", {}
    items = desk.items.load()
    busy = desks.on(desk, [o for o in k.runs.all() if runs.unfinished(o)])

    def state(i: dict) -> str:
        if i["state"] != "open":
            return "closed"
        if i["number"] in busy:
            return IN_PROGRESS
        if items.get(str(i["number"]), {}).get("approved"):
            return "approved, queued"
        return "waiting for triage" if "needs-triage" in i["labels"] else "open, not approved"
    open_items = {i["number"]: state(i) for i in issues if i["state"] == "open" and i["number"] != exclude}
    titles = {i["number"]: i for i in issues}
    lines = [running, "", "Open Orders (number, title, state):"]
    lines += [f"- #{n} {titles[n]['title']} ({st})" for n, st in sorted(open_items.items())][:80] or ["- (none)"]
    if source:
        mine = sorted(n for n, src in filed_by(k, desk.name).items() if src == source and n != exclude)
        lines += ["", "Follow-ups the same source Run filed before:"]
        lines += [f"- #{n} {titles[n]['title'] if n in titles else ''} ({state(titles[n]) if n in titles else 'not found'})"
                  for n in mine] or ["- (none)"]
    return "\n".join(lines), open_items


def _runs_in_progress(desk: desks.Desk) -> str:
    """Which Order each Run in progress (not ended yet) works on, of those that this desk may hear of (desks.of): the triage agent said it
    cannot see this list. Only the Kernel's own records."""
    lines = ["Runs in progress (not ended, from the Kernel's records):"]
    for o in [o for o in desks.of(desk, desk.k.runs.all()) if runs.unfinished(o)][:40]:
        item = desks.order_of(o)
        what = (f"on Order {desks.show(o)} \"{brief(item.get('title', ''), 80)}\"" if item
                else "picking" if o.get("kind") == "picking" else f"request \"{brief(o.get('request', ''), 80)}\"")
        where = f", project {o['project']['name']}" if o.get("project") else ""
        lines.append(f"- Run {o['number']} ({o['id']}{where}): {what}, {runs.status_plain(o)}")
    return "\n".join(lines if len(lines) > 1 else lines + ["- (none)"])


def _sources_text(desk: desks.Desk, n: int) -> str:
    """The states of the asked Order's source Run and of its prerequisites (blocked_by). Real questions often come
    from "a prerequisite was not swapped in, and this Order was dispatched too early"; without this the triage agent
    cannot answer (docs/research/triage-bench-questions.md)."""
    k = desk.k
    runs = k.runs.all()
    by_id = {o["id"]: o for o in runs}
    source = filed_by(k, desk.name).get(n) or desk.items.get(n).get("source")
    src = by_id.get(source) if source else None
    lines = [f"Source Run: #{n} was filed by Run {src['number']} ({source}), now {run_state(src)}." if src else
             f"Source Run: #{n} is no Run's follow-up (an original Order), or its source cannot be found."]
    try:
        issue = desk.gh.get_issue(n) or {}
        blockers = [(b, desk.gh.get_issue(b)) for b in issue.get("blocked_by") or []]
    except ConfigError as e:
        return lines[0] + f"\nPrerequisites (blocked_by): cannot be read (GitHub did not answer: {brief(str(e), 100)})"
    if not blockers:
        return lines[0] + "\nPrerequisites (blocked_by): none."
    lines.append("Prerequisites (blocked_by):")
    for b, bi in blockers:
        last = max((o for o in runs if desks.where(o) == (desk.name, b)), key=lambda o: o["number"],
                   default=None)
        state = "closed" if bi and bi["state"] != "open" else "open"
        lines.append(f"- #{b} {bi['title'] if bi else ''}: {state}; latest Run: "
                     + (f"Run {last['number']}, {run_state(last)}" if last else "none"))
    return "\n".join(lines)


IN_PROGRESS = "in progress"  # the state of an open item a Run is working on (triage compares it)


REACH_WORDS = re.compile(r"[内內]核的?源[码碼]|[读讀](?:取)?[内內]核|kernel source|真[实實]的?入口|kernel(?:['\u2019]s)?\s+source|"
                         r"(?<![a-z])read(?:s|ing)?\s+(?:the\s+)?kernel|(?<![a-z])real\s+entry", re.IGNORECASE)
KERNEL_DIR_WORD = re.compile(r"(?<![\w./-])(?:kernel|bin|tests)/(?![\w.-])")


def kernel_reach(text: str) -> str:
    """#379: say in plain words what the text names: files of the Kernel, or words about the Kernel's source or the
    real entry point; an empty string when it names neither.
    It goes by the words alone, so only a reader can tell what the text asks. SIA's instances can neither change nor
    read these, so such an Order mostly wastes a Run. It only reminds the decision maker and changes nothing by itself."""
    parts = []
    paths = kernel_paths(text) + [m for m in KERNEL_DIR_WORD.findall(text or "")]
    if paths:
        parts.append(f"it names files of the Kernel ({', '.join(dict.fromkeys(paths[:8]))})")
    words = list(dict.fromkeys(REACH_WORDS.findall(text or "")))
    if words:
        parts.append(f"it speaks of the Kernel's source or of the real entry point ({', '.join(words)})")
    return "; ".join(parts)


def warn_kernel_reach(desk: desks.Desk, attempt: str | None, n: int, body: str, when: str, labels=()) -> None:
    # #930: project:<name> on SIA's desk is not SIA's Kernel; a same-named folder there is the project's.
    k, warn = desk.k, kernel_reach(body) if desk.is_sia and desk.project_of(labels) is None else ""
    if not warn:
        return
    k.record.event("kernel_reach_flagged", attempt, issue=n, when=when, warning=warn)
    decision_maker(k).report(f"#{n} (Kernel note on {when}): {warn}. SIA's instances can neither change nor read "
                             "these. If this really needs the Kernel's help, change the Order or turn it into a "
                             "Kernel matter (only a note; the Kernel did not change this Order).")


KERNEL_PATH = re.compile(r"[A-Za-z0-9_.\-]+(?:/[A-Za-z0-9_.\-]+)+|[A-Za-z0-9_\-]+\.(?:py|md|json|sh|toml)")


def kernel_paths(text: str) -> list[str]:
    """The file paths written in the text that fall in the Kernel's range (ownership.is_kernel)."""
    out = []
    for m in KERNEL_PATH.findall(text or ""):
        rel = m.strip("./`'\"（）()，。")
        if rel and ownership.is_kernel(rel) and rel not in out:
            out.append(rel)
    return out


def trace(k, a: dict, n: int, key: str, what: str, ok: bool | None, note: str) -> None:
    """Every decision leaves a trace on its Order (ADR-0022): what the decision maker answered in the inbox and what
    the triage agent decided directly is written by the Kernel as one comment. A fake decision maker's scripted
    answers are not written. A comment that cannot be posted goes on the catch-up list."""
    dm = decision_maker(k)
    who = dm.decided_by(key) if hasattr(dm, "decided_by") else None
    if who is None:
        return
    verdict = "" if ok is None else ("approved" if ok else "not approved")
    if who == "triage":
        p = (dm.record_for(key) or {}).get("proposal") or {}
        text = (f"SIA decided on \"{what}\" without asking the decision maker: {p.get('decision_text', verdict)}\n"
                f"Rules: {p.get('rule', '')}\nReason, written by AI: {p.get('reason', '')}\n"
                "(If you disagree, change it with `sia overrule`.)")
    else:
        text = (f"The decision maker's decision on \"{what}\": {verdict or 'answer'}\n"
                + (f"Note: {note}" if note else "Note: (the decision maker wrote no note)"))
    desk = desks.of_run(k, a)
    try:
        desk.gh.comment(n, text)
    except ConfigError as e:
        desks.todo_add(desk, {"op": "comment", **desk.ref(n), "body": text, "attempt": a["id"]}, e)
    k.record.event("decision_traced", a["id"], **desk.ref(n), by=who, what=what)


# ====================================================================== Kernel operations


class OpError(Exception):
    pass


def text(op: dict, key: str, limit: int = MAX_TEXT) -> str:
    v = op.get(key)
    if not isinstance(v, str) or not v.strip():
        raise OpError(f"{key} is missing")
    return v[:limit]


def number(op: dict, key: str) -> int:
    v = op.get(key)
    if not isinstance(v, int) or isinstance(v, bool) or v <= 0:
        raise OpError(f"{key} must be an issue number")
    return v


def once(k, a: dict, name: str, fn):
    """After waiting for the decision maker, or after an error, this step may be redone: its side effects (making an
    issue, posting a comment) happen only once. Each result is saved in the Run's state as soon as it is done, so a
    failure halfway never redoes a part already done."""
    memo = runs.ctx(a)["op_memo"]["done"]
    if name not in memo:
        memo[name] = fn()
        k.runs.save(a)
    return memo[name]


def duplicate_of(k, a: dict) -> dict | None:
    """Another Run on the same Order that started earlier and has not ended; None when there is none."""
    at = desks.where(a)
    if at is None:
        return None
    return next((o for o in k.runs.all() if o["id"] != a["id"] and desks.where(o) == at
                 and o["number"] < a["number"] and runs.unfinished(o)), None)


class Filed(Follower):
    """Which Run filed which Order: the file_issue operations that succeeded."""

    KINDS = ("kernel_op",)

    def forget(self) -> None:
        self.orders: list[tuple[str, int, str]] = []  # (queue, number, Run)

    def take(self, e: dict) -> None:
        data = e.get("data")
        if e.get("op") != "file_issue" or not e.get("ok") or not isinstance(data, dict) or not e.get("attempt"):
            return
        if isinstance(data.get("issue"), int):
            self.orders.append((desks.SIA, data["issue"], e["attempt"]))
        queue, _, n = str(data.get("ref") or "").rpartition("#")
        if n.isdigit():
            self.orders.append((queue, int(n), e["attempt"]))


def filed_by(k, name: str = desks.SIA) -> dict[int, str]:
    """{issue number on this desk: the Run that filed it}, from the delivery record. Kernels older than #100 (and Runs
    that started and finished on an old Kernel) did not record the source when filing follow-ups; this fills it in."""
    return {n: run for queue, n, run in follow(k, Filed).orders if queue == name}
