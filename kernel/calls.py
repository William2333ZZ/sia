"""One agent call (protected Kernel): its instance, the sandboxed run, the outcome, plan usage, and what the call
costs the Run.

`call` is the one way the Kernel calls an agent program: it runs the program in the sandbox and reads what the call
came to through the program's adapter (agents.CallOutcome), so nothing here depends on who did the work. Every
caller goes through it: `call_agent` for the implementer or the reviewer in one step of a Run, `run_triage` for the
triage Agent (ADR-0022), kernel_flow for the core reviewer, keeper for a keeper round. call_agent and run_triage take
their instance from `new_instance` and book their cost and call record on the Run through `spend`.

`ask` puts one question to a model with no agent program at all: the keeper on a home with none it can limit (ADR-0026).
"""

from __future__ import annotations

import contextlib
import dataclasses
import http.client
import json
import os
import re
import shutil
import threading
import time
from decimal import Decimal
from pathlib import Path

from kernel import agents, filelock, gates, launcher, limits, login_check, plan_usage, runs, sandbox_run, supply, versions
from kernel.records import brief, duration, wiped


def spend(a: dict, cost: Decimal, call: dict) -> None:
    """Book one call on the Run: its cost on spent_usd and its record at the end of calls."""
    a["spent_usd"] = str(Decimal(a["spent_usd"]) + cost)
    a["calls"].append(call)


ANSWER_PREFIX = "Decision-maker's answer: "  # how the prompt that hands an answer back starts (kernel/workflow_host.py)
# Both forms are read: a Run in flight across a Kernel switch may hold a step written with the Chinese one (ADR-0038).
ANSWER_PREFIXES = (ANSWER_PREFIX, "决定方的回答：")


def _with_answers(a: dict, prompt: str) -> str:
    """The decision maker's answers in this Run, and in the failed one before it (review_copy.last_try), appended as written to every
    later material for the implementer and the reviewer; both see the same copy. Not appended while the self-change check works its
    task (another task).
    The call that hands an answer back to the side that asked is itself the answer: not appended again."""
    answers = a.get("answers") or []
    if not answers or a.get("phase", "work") != "work" or prompt.startswith(ANSWER_PREFIXES):
        return prompt
    lines = ["", "", "[Kernel: the decision-maker's answers on this Order, as written; the builder and the reviewer see the "
             "same copy, and they stand]"]
    for i, x in enumerate(answers, 1):
        who = "The builder" if x.get("role") == "implementer" else "The reviewer"
        lines.append(f"{i}. {who} asked: {x['question']}")
        lines.append(f"   The decision-maker answered: {x['answer']}")
    return prompt + "\n".join(lines)


def _for_reviewer(a: dict, role: str, prompt: str, cfg: limits.KernelConfig) -> str:
    """A Line's note for the reviewer (a["review_note"]: kernel/kernel_flow.py puts the tests it ran there), and the
    one call's time limit with it: the reviewers that ran past it (a-0509) were waiting on test runs they had left
    going in the background, and while one runs the call does not end."""
    note = a.get("review_note")
    if role != "reviewer" or not note or a.get("phase", "work") != "work":
        return prompt
    return (f"{prompt}\n\n{note}\n[Kernel: this call lasts at most {duration(cfg.call_timeout_seconds)}; then the Kernel "
            "ends it and counts it as failed. It does not end while a command you started runs in the background: stop "
            "them before you finish. Short of time, write what you did not do into your verdict instead of waiting.]")


def new_instance(k, a: dict, role: str, program: str | None = None, workspace: Path | None = None,
                 label: str = "") -> launcher.Instance:
    """A fresh instance state directory under run/<Run>/ (numbered in order, named by label or else the role) for one
    process of this Run. With a program, an agent call: `call` prepares it for the program's launch. Without, a process
    that is no agent program (the orchestrator, a self check): prepared here for the base sandbox (launcher.PLAIN).
    workspace: what the instance works in; the Run's own workspace when not given."""
    run_dir = k.home / "run" / a["id"]
    seq = len(list(run_dir.glob("*"))) + 1 if run_dir.exists() else 1
    state = run_dir / f"{seq:03d}-{label or role}"
    inst = launcher.Instance(role, workspace or Path(runs.ctx(a)["workspace"]), state, keychain=k.keychain,
                             read=k.sandbox_read)
    if program is None:
        launcher.prepare_state(inst, (k.kernel_dir,))
        return inst
    state.mkdir(parents=True, exist_ok=True)
    a.setdefault("state_programs", {})[state.name] = program  # whose conversation the folder holds, for clean_ended
    return dataclasses.replace(inst, program=program, login_dir=k.login_dir(program))


def _cleared(a: dict, state: Path) -> list[str]:
    """This state folder keeps its agent's conversation (agents.conversations) and loses the rest, which the next call makes
    anew, also one that resumes the session (launcher.prepare_state): program copies, caches, temp files. A folder whose program
    the Run does not name (no agent ran in it, or an older Kernel made it) keeps its whole home. Returns what stayed, with why."""
    keep = agents.conversations(a.get("state_programs", {}).get(state.name), state / "home")
    return [f"{state.name}: {why}" for why in launcher.clear_ended(state, keep)]


def clean_ended(k, a: dict) -> None:
    """Clears the state folders under run/<Run>/ once the Run has ended: those of its Workflow, whose code goes too, and of a
    call that broke off with the Kernel. Its candidate goes too: until the end is on record, a Run whose process is killed
    goes on from that. The Run has its result by now: what stayed is recorded, and nothing is raised."""
    run_dir, stayed = k.home / "run" / a["id"], []
    try:
        if not re.fullmatch(r"a-[0-9]+", a["id"]) or run_dir.is_symlink():  # ".." or a link would clear another folder
            raise ValueError(f"{run_dir} is not a Run's own folder")
        shutil.rmtree(versions.VersionStore(k.kernel_dir).candidates / a["id"], ignore_errors=True)
        for state in sorted(p for p in run_dir.glob("*") if p.is_dir()):
            stayed += _cleared(a, state)
    except Exception as e:  # noqa: BLE001 -- whatever an agent left there must not change the Run or stop the dispatcher
        stayed.append(repr(e))
    if stayed:
        with contextlib.suppress(Exception):
            k.record.event("state_not_cleaned", a["id"], count=len(stayed), stayed=[brief(x) for x in stayed[:20]])


def call_agent(k, a: dict, team, role: str, prompt: str, budget: Decimal,
               cfg: limits.KernelConfig, time_left, resume: dict | None = None,
               station: dict | None = None
               ) -> tuple[str, agents.CallOutcome, float, Path]:
    from kernel import projects
    if not isinstance(team, agents.Team):
        team = agents.Team.single(team)
    k.programs(a, team)
    try:
        adapter = team.adapter_for(a, role)
    except limits.ConfigError as e:
        return "error", agents.CallOutcome(False, Decimal("0"), str(e)), 0.0, Path(a["workspace"])
    program = supply.program(adapter.name).family
    if resume:  # resume a session: same state directory, only the session record kept, the rest rebuilt (#23; see launch.keep)
        inst = launcher.Instance(role, Path(runs.ctx(a)["workspace"]), Path(resume["state_dir"]), program,
                                 k.login_dir(program), k.keychain, k.sandbox_read, (station or {}).get("station", ""))
    else:
        inst = new_instance(k, a, role, program)
        inst = dataclasses.replace(inst, station=(station or {}).get("station", ""))
    k.record.event("call_started", a["id"], role=role, adapter=adapter.name,
                   max_budget_usd=str(budget), prompt=brief(prompt),
                   resume=resume["session"] if resume else None, **(station or {}))
    started = time.monotonic()
    prompt = _for_reviewer(a, role, _with_answers(a, prompt), cfg)
    hosts = projects.packages(k, a["project"]["name"]) if a.get("project") else ()
    try:
        ending, result = call(k, a, adapter, inst, prompt, budget, cfg, time_left, resume["session"] if resume else None, hosts=hosts)
    except limits.ConfigError as e:  # e.g. a skill copy changed during the Run, or the model gateway would not start
        return "error", agents.CallOutcome(False, Decimal("0"), str(e)), 0.0, inst.state_dir
    took = time.monotonic() - started
    with contextlib.suppress(Exception):  # what stays here goes, or is recorded, when the Run has ended (clean_ended)
        _cleared(a, inst.state_dir)
    return ending, result, took, inst.state_dir


class NotStarted(limits.ConfigError):
    """The adapter would not start the call: adapter.launch refused it (a skill copy changed during the Run, ...)."""


# In any prompt, this word stands for the pstack folder the agent's program can read (agents.pstack_dir). Agents never
# worked the path out for themselves (no pstack file read in a-0500..a-0551), so the Kernel states it: a prompt says
# "Read {pstack}/skills/poteto-mode/worker.md" and the agent gets a path it can open.
PSTACK = "{pstack}"
WORKER = f"Read {PSTACK}/skills/poteto-mode/worker.md before anything else."  # the first line of every kickoff (worker.md)


def with_paths(prompt: str, inst: launcher.Instance) -> str:
    return prompt.replace(PSTACK, str(agents.pstack_dir(inst)))


def closed_guide(k, inst: launcher.Instance, launch: launcher.Launch, program: str) -> str:
    """Why the pstack guide this agent is told to read could not be read in its sandbox, or "" when it was, or it is
    told none. program: the one that really runs (Adapter.name), which may be a fake of inst.program. Checked before
    every call: agents carried on without the guide and only their own words said so."""
    guides = agents.pstack_dir(inst) / "skills/poteto-mode"
    if not any(str(guides) in text for text in (*launch.argv, launch.stdin or "")):
        return ""
    return launcher.unreadable(inst, launch, guides / "worker.md", (k.kernel_dir,), program)


def call(k, a: dict, adapter: agents.Adapter, inst: launcher.Instance, prompt: str, budget: Decimal,
         cfg: limits.KernelConfig, time_left, resume: str | None = None, label: str = "",
         hosts: tuple[str, ...] = ()) -> tuple[str, agents.CallOutcome]:
    """Run one agent call in the sandbox and say how it ended: (ending, outcome).

    The adapter describes the start (adapter.launch) of the prompt with {pstack} filled in (with_paths); the Kernel
    fills it in the note the adapter put before the prompt too, marks it an agent call, prepares the instance for it,
    hands over the secret it names, serves the model gateway when it relays, runs it, saves back a login the program
    refreshed into a file of its own (launcher.adopt_login), and has the adapter read what it printed: its standard
    output and the tail of its standard error (adapter.outcome). A guide the prompt names and the sandbox closes is
    recorded (closed_guide); the call goes on. hosts: where it may install packages from (projects.packages), which only a call at a
    station of a project's Run gets.

    ending is ok or error when the program ended by itself; stopped, time_limit or timeout when the Kernel ended it;
    quota or login when the program, or the model gateway, stopped it for a plan quota, a login or a token cap
    (outcome.stop), which is not the work's fault. A model service that was not there is such a stop too, and so is one
    that does not have the model; both end as error (agents.Unavailable, agents.Gone): ask outcome.stop, not the ending,
    whether to pause. Before a failure counts against the work, the service is asked for one word (even_a_word). A Kernel ending
    stands, and a stop the program reports on a call the Kernel ended is dropped, but for a time that ran out while the program waited
    for a service that was not there. The program's plan reading after the call is saved
    (#38), with the one before it in outcome.quota. Raises NotStarted when the adapter refused the prompt, ConfigError
    when the model gateway could not be set up."""
    try:
        launch = adapter.launch(inst, with_paths(prompt, inst), budget, resume)
    except limits.ConfigError as e:
        raise NotStarted(str(e)) from e
    launch = dataclasses.replace(launch, agent=True, stdin=launch.stdin and with_paths(launch.stdin, inst))
    launch = agents.with_packages(inst, launch, hosts)
    launcher.prepare_state(inst, (k.kernel_dir,), launch)
    if closed := closed_guide(k, inst, launch, adapter.name):  # said, not stopped: the agent still has its Order
        k.record.event("pstack_unreadable", a["id"], role=inst.role, program=inst.program, why=closed)
    before = plan_usage.latest(k.kernel_dir).get(inst.program)
    gw = agents.gateway(k.kernel_dir, a["id"], k.config.raw(), adapter.name, inst.role,
                        agents.asked_for(adapter.settings, inst.role)[0]) if launch.relay else None
    kept: dict = {}
    since = time.time()
    kind, stdout, code = sandbox_run.run(k, a, inst, launch, launch.stdin, cfg.call_timeout_seconds, time_left, label,
                                         relay=gw, keep=kept)
    if adopted := launcher.adopt_login(inst, launch):  # it refreshed its login into a file of its own: saved back
        refused = {} if adopted == launcher.ADOPTED else {"why": adopted}  # or why nothing was moved (ADR-0017)
        k.record.event("login_" + ("refused" if refused else "refreshed"), a["id"], role=inst.role,
                       program=inst.program, **refused)
    out = dataclasses.replace(adapter.outcome(inst, stdout, code, kept.get("stderr", "")), pstack_unreadable=closed)
    if gw is not None:  # the call went through the Kernel's model gateway: count what it counted, sub-agents included
        out = dataclasses.replace(out, tokens=dict(gw.tokens))
        if not out.ok:  # what the service said may be in it
            out = dataclasses.replace(out, output=agents.service_words(out.output, gw.key),
                                      error=agents.service_words(out.error, gw.key))
        ended = gw.ended_by()  # its token cap or the upstream's quota refusal (#715) ended the call: say that
        away = isinstance(ended, agents.Unavailable)
        if ended and (kind == "quota" or (kind == "finished" and not out.ok) or (kind in ("timeout", "time_limit") and away)):
            if not away:
                out = dataclasses.replace(out, ok=False, output=gw.hit_text, stop=ended, fix="")
            elif out.stop is None and not out.own_cause:  # what the program itself reported says more
                kind, out = "finished", gw.not_served(out)
        elif kind == "finished" and not out.ok and out.stop is None and not out.own_cause:
            out = gw.turned_away(out)
            if out.stop is None and getattr(adapter.settings, "api", "chat") == "chat":  # else not a service that the Kernel can ask
                kind, out = even_a_word(k, a, adapter.name, inst.role, gw.model, kind, out)
    elif out.tokens:  # it asks its model past the Kernel, and says what that took once it is over
        agents.TokenLog(k.kernel_dir, a["id"], inst.role).add(since, out.tokens)
    if not out.ok:  # these words go into the Run's reason and the event log
        out = dataclasses.replace(out, output=wiped(out.output, 8_000))
    if out.stop is not None and kind not in ("finished", "quota"):
        # The Kernel ended the call (stopped, out of time, past its timeout): that is how it ended. What the program
        # said on its way out does not turn it into a pause.
        out = dataclasses.replace(out, stop=None)
    if out.reading:
        plan_usage.save(k.kernel_dir, inst.program, out.reading)
        out = dataclasses.replace(out, quota={
            "before": {x: v for x, v in before.items() if x != "at"} if before else None, "after": out.reading})
    if out.stop is not None:
        return out.stop.ending, out
    return ("ok" if out.ok else "error") if kind == "finished" else kind, out


ONE_WORD = "Reply with one word: ok"  # a model service that has no answer to this has none for any work


def even_a_word(k, a: dict, program: str, role: str, model: str, kind: str, out: agents.CallOutcome) -> tuple[str, agents.CallOutcome]:
    """(kind, out) of a call that failed, once the Kernel has asked the same model with the same key for one word. When that is
    answered, both stay as they are: what the program asked is at fault, or the program. Else nothing goes through there for anybody, and
    the call gets the stop of that question. A service that turns the word down needs a person, for the account there or for the
    settings, so it stops the call as a login that does not work."""
    log = Path(a.get("log_dir") or k.runs_dir / a["id"]) / "word"
    asked, said = ask(k, {**a, "log_dir": str(log)}, program, role, model, [{"role": "user", "content": ONE_WORD}], login_check.KEY_SECONDS)
    if asked == "stopped":
        return asked, out
    stop = agents.Login() if said.turned_down else agents.Unavailable() if asked == "refused" else said.stop
    if stop is None:
        return kind, out
    known = said.error in (agents.POINTS_ELSEWHERE, agents.COMPRESSED)  # the gateway's own words; the service's stay in the call's log
    why = (f"Not even one word goes through at its model service: {said.error if known else said.output}."
           + (" It may be the account there, or the address in the settings." if said.turned_down and not known else ""))
    return kind, dataclasses.replace(out, stop=stop, output=f"{why} {out.output}", fix="")


ANSWER_MAX = 8 * 1024 * 1024  # bytes of one answer to a question of the Kernel's own
LATE = "it did not answer in time"
REASONING_MAX = 200_000  # tokens it may cost beyond what was sent and came: all else in such a question is plain text


def ask(k, a: dict, program: str, role: str, model: str, messages: list[dict],
        timeout: float) -> tuple[str, agents.CallOutcome]:
    """Put messages to model in one request through program's model gateway: (ending, outcome), as `call` says them.

    No agent program, process, sandbox or tool: all the model can do is answer. The gateway puts in the key and counts
    the tokens against the program's caps. The caller names the model: there is no default here. The reply is kept in
    the process log, without the key. A reply that is no whole plain text ends as error (agents.answered), and so does
    no reply at all, with a stop: no work was done that could be at fault. That is what the gateway says (a cap, a refused
    key, no credit), else Unavailable: HTTP 429 or 500 and above, no connection, one that broke off inside the answer, or nothing
    within timeout seconds.
    It ends as refused, an ending `call` does not have, when the endpoint turned the request down as it is set up: any
    other status of 300 and above (no such address, not allowed, a redirect, too long: outcome.turned_down), or no such model
    by any status (agents.Gone). HTTP 200 with a page or an error in place of an answer is outcome.turned_down too, and ends as error."""
    gw = agents.gateway(k.kernel_dir, a["id"], k.config.raw(), program, role, model)
    gw.unseen = REASONING_MAX
    path, asked = gw.wire.question(model, messages)
    came, late, refused = [], [], False

    def send() -> None:
        gw.serving(1)
        try:
            reply = gw.handle("POST", path, json.dumps(asked).encode(), gw.upstream)
            said = bytearray()
            try:
                for chunk in reply.chunks:
                    said += chunk
                    if len(said) > ANSWER_MAX:
                        break
                came.append((reply.status, bytes(said)))
            finally:
                reply.done()
        except TimeoutError:
            late.append(True)
        except (OSError, http.client.HTTPException):
            pass  # the connection was lost inside the reply: nothing came
        finally:
            gw.serving(-1)
    asking = threading.Thread(target=send, daemon=True)
    asking.start()
    deadline = time.monotonic() + timeout
    while asking.is_alive() and not k.stop_requested() and time.monotonic() < deadline:
        asking.join(sandbox_run.POLL_SECONDS)
    cut = asking.is_alive()
    gw.stop()  # ends a request still out, and waits until its tokens are booked
    if gw.refused:
        k.record.event("gateway_refused", a["id"], http_status=429, count=gw.refused, until=gw.refused_until)
    if cut and k.stop_requested():
        return "stopped", agents.CallOutcome(False, None, "", model=model, tokens=dict(gw.tokens))
    if cut or late:
        out = agents.CallOutcome(False, None, LATE, stop=agents.Unavailable())
    elif not came:
        out = agents.CallOutcome(False, None, "the connection was lost inside the model's answer", stop=agents.Unavailable())
    elif len(came[0][1]) > ANSWER_MAX:
        out = agents.CallOutcome(False, None, f"its answer is longer than the {ANSWER_MAX >> 20} MB that SIA reads")
    else:
        (code, said), log = came[0], Path(a["log_dir"])
        log.mkdir(parents=True, exist_ok=True)
        (log / f"001-{role}.out").write_bytes(said)
        out = agents.answered(gw.wire, code, said)
        out = out if out.ok else dataclasses.replace(out, error=agents.service_words(out.error, gw.key))
        stop = gw.ended_by() or (agents.Unavailable() if gw.refused else None)
        gone = isinstance(stop, agents.Gone)
        if not out.ok and stop and not gone:
            out = dataclasses.replace(out, stop=stop, output=gw.hit_text or out.output)
        elif gone or code >= 300:
            refused, out = True, dataclasses.replace(out, turned_down=not gone, fix=f"Check {agents.endpoint_settings(gw.settings.section)}.")
        elif not out.ok and not gw.wire.replied(said):
            out = dataclasses.replace(out, turned_down=True)
    out = dataclasses.replace(out, model=model, tokens=dict(gw.tokens), output=out.output if out.ok else wiped(out.output))
    return out.stop.ending if out.stop else "refused" if refused else "ok" if out.ok else "error", out


def run_triage(k, a: dict, kind: str, matter: str) -> tuple[str | None, str, str]:
    """Run the triage agent once (ADR-0022): returns (the answer.md it wrote | None, the decision rules as written,
    why it failed). The Kernel hands in the materials (role doc, decision rules and goal from the current version; the
    caller gives the matter's own). It can write only this material folder; its usage and cost go on this Run."""
    from kernel import projects, triage
    spec = (k.config.raw().get("decision_maker") or {})
    store = versions.VersionStore(k.kernel_dir)
    current = store.current()
    tree = store.tree(current) if current is not None else None

    def doc(key: str, default: str) -> str | None:
        rel = spec.get(key) or default
        path = Path(rel) if Path(rel).is_absolute() else (tree / rel if tree else None)
        return triage.doc_text(path) if path else None
    role, policy = doc("role", triage.ROLE_DOC), doc("policy", "docs/agents/decision-policy.md")
    if role is None or policy is None:
        return None, "", "the current version lacks the role doc or the decision rules that it goes by"
    project = (a.get("order") or {}).get("desk", "")
    goal = (projects.goal_of(k, project) or f"(The project {project} has no goal written yet.)") if project else \
        doc("goal", triage.GOAL_DOC) or "(There is no goal document.)"
    ws = Path(a["workspace"]).parent / f"{a['id']}-triage"
    shutil.rmtree(ws, ignore_errors=True)
    (ws / "review").mkdir(parents=True)
    for name, text in (("triage-role.md", role), ("decision-policy.md", policy),
                       ("goal.md", goal), ("matter.md", matter)):
        (ws / "review" / name).write_text(text)
    cfg, _ = k.config.startable(k)
    team = agents.from_config(cfg.agent)
    name = spec.get("program") or (a.get("programs") or {}).get("reviewer") or team.slots[0]["reviewer"]
    adapter = team.adapters.get(name)
    if adapter is None:
        return None, policy, f"the program {name!r}, which should give it, has no seat in the Kernel config"
    if name in login_check.held(k) and not k.login_works(adapter):
        return None, policy, f"the login of {supply.program(name).plain}, which should give it, does not work"
    inst = new_instance(k, a, launcher.TRIAGE, supply.program(adapter.name).family, Path(os.path.realpath(ws)))
    budget = max(k.config.live(cfg).limits.per_attempt_usd - Decimal(a["spent_usd"]), Decimal("0.01"))
    prompt = triage.prompt(kind, project)
    k.record.event("call_started", a["id"], role=launcher.TRIAGE, adapter=adapter.name,
                   max_budget_usd=str(budget), prompt=brief(prompt))
    started = time.monotonic()
    try:
        ending, result = call(k, a, adapter, inst, prompt, budget, cfg, lambda: float("inf"))
    except limits.ConfigError as e:
        return None, policy, str(e)
    gates.call_ended(k, name, ending, result, time.monotonic() - started)
    cost = result.session_total_usd or Decimal("0")
    spend(a, cost, {"role": launcher.TRIAGE, "program": adapter.name, "outcome": ending, "cost_usd": str(cost),
                    "seconds": round(time.monotonic() - started, 2), "session": result.session_id,
                    **({"tokens": result.tokens} if result.tokens else {}), **result.seen()})
    k.runs.save(a)
    k.record.event("call_finished", a["id"], role=launcher.TRIAGE, outcome=ending, cost_usd=str(cost),
                   seconds=round(time.monotonic() - started, 2), output=brief(result.output))
    answer = filelock.read_note(ws / "review", "answer.md")  # does not follow links: its text goes into records and comments
    if not answer:
        return None, policy, f"the program that should give it wrote no answer.md (its last words: {brief(result.output, 150)})"
    return answer, policy, ""
