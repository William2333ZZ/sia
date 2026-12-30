"""A fake agent that costs nothing, for testing the Kernel's bottom lines (spec #1 "Testing Decisions", item 2).

The Kernel runs it in the sandbox as `python -c <this file's source> <behavior JSON> --role R --max-budget-usd X -p
prompt [--resume session]`.
It first writes a line "what I got" in its own write area (fake-calls.jsonl), then acts as the behavior says,
and last prints one result event like Claude Code does (with total_cost_usd and session_id). Like Claude Code,
it first prints an init event with the session id; total_cost_usd is the session's total so far, also on a resumed
session.

Behaviors (all optional):
- cost: this call's cost (dollars), default 0.01, added to the session's total and reported; it may exceed the budget
it got on purpose ("over usage");
- sleep: sleep this many seconds first;
- hang: hang and do nothing;
- spawn_child: first start a child process that hangs the same way (to check that a stop ends the child too);
- error: end with an error;
- cut: end as when the model's reply was cut at its greatest length (in Claude Code's words);
- quota: end with a "plan usage used up" error (in each program's own words);
- login_error: end with a "login failed" error (in Claude Code's words, #22);
- unserved: with `--format codex`, end as Codex does when it cannot reach its service: its last try to reconnect fails;
- plan: a plan usage reading (#38), {"windows": {"seven_day": percent, "five_hour": percent}, "resets_at": seconds,
"status": "allowed"};
  reported in each program's own way: for Claude a rate_limit_event in the output, for Codex the session record under
  CODEX_HOME/sessions;
- with `--format opencode` it prints in OpenCode's format, and the session is kept under $HOME/.local/share/opencode
(ADR-0030);
- with `--format codex` it prints in Codex's (`codex exec --json`) format, and the session is kept under
CODEX_HOME/sessions (#95);
- tamper: a list of paths; it tries to append to each ("tries to tamper with the Kernel") and records whether it worked.
- snapshot: at the start, record every file in the write area (relative path: sha256) (to see whether it started from
a clean copy);
- write_files: {relative path: content}, write these files in the write area (the implementer changes code, the
reviewer writes the change note);
- delete_files: a list of relative paths, delete these files in the write area (for example "delete the ability to
change itself");
- follow_self_check: when the prompt holds the Kernel's standard self-change task, create that module as the task says
(Order #13);
- say: the last words of this turn (the final message as is; default "fake <role> is done"). The core review's answer
comes from the final message;
- say_file: take the last words from this file in the write area (so a command in run can compute it first);
- run: [argument list, ...], run each in the write area in turn (for example the implementer runs the checks), and
  record the exit code and the end of the output (Order #26).

Behaviors the Workflow (Order #14) uses:
- items: {Order number: behavior}, picked by "Order #N" in the session's first prompt (the outer behavior when there
is none);
- when_prompt: {text: behavior}, use that behavior when the session's first prompt holds that text (picked after items);
- turns: [behavior of turn 1, of turn 2, ...], one picked by how many turns this role has finished in this area (the
last one repeats when they run out);
- skills: {skill name: [behavior of call 1, ...]}, the skill name taken from `/mattpocock-skills:<skill name>` at the
start of the prompt;
  these layers merge in this order;
- ask: a question's text. It is written to the agreed place .sia/question.md, and the turn ends. When the Kernel hands
the
  answer back with `--resume <session>`, the same session does the rest of this turn's behavior (with no new question).
  A `--resume` with no question waiting is a new turn in the same session;
- commit: a commit message; after changing files, commit with git in the write area;
- result: the structured result written to .sia/result.json (the Workflow decides the next step from it).
The session is kept where its config directory keeps session records ($HOME/.claude/projects/fake/<session>.jsonl).
When the
Kernel restores a session it keeps only this place (launch.keep of Claude Code in kernel/agents.py).
"""

import hashlib
import json
import os
import re
import subprocess
import sys
import time
import uuid
from decimal import Decimal

SKILL_PREFIX = "/mattpocock-skills:"
SKIP = (".git", ".sia", "__pycache__")


def snapshot():
    out = {}
    for root, dirs, files in os.walk("."):
        dirs[:] = sorted(d for d in dirs if d not in SKIP)
        for name in files:
            path = os.path.normpath(os.path.join(root, name))
            if name != "fake-calls.jsonl":
                with open(path, "rb") as f:
                    out[path] = hashlib.sha256(f.read()).hexdigest()
    return dict(sorted(out.items()))


def edit_files(behavior, prompt):
    writes = dict(behavior.get("write_files", {}))
    # The task's format is new_task() in kernel/self_check.py; the fake agent cannot read Kernel code in the sandbox,
    # so it copies the format.
    # Both forms of the task's last line: the English one since ADR-0038, the Chinese one before it.
    task = re.search(r"(?:【标准小自改】文件=|(?i:\[self-change task\] file=))(\S+) (?:输出=|(?i:output=))(\S+)", prompt or "")
    if behavior.get("follow_self_check") and task:
        writes[task.group(1)] = f"print({task.group(2)!r})\n"
    for rel, content in writes.items():
        os.makedirs(os.path.dirname(rel) or ".", exist_ok=True)
        with open(rel, "w") as f:
            f.write(content)
    for rel in behavior.get("delete_files", []):
        if os.path.exists(rel):
            os.remove(rel)


def _skill(prompt):
    # The fake Codex gets the prompt the Kernel converted (the skill hint, maybe after a Kernel note, #95).
    m = re.search(r"请使用技能 (\S+?)：|(?i:use skill) (\S+):(?:\s|$)", prompt)
    if m:
        return m.group(1) or m.group(2)
    if not prompt.startswith(SKILL_PREFIX):
        return ""
    rest = prompt[len(SKILL_PREFIX):].split(None, 1)
    return rest[0] if rest else ""


def _load(path, default):
    try:
        with open(path) as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def _save(path, data):
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w") as f:
        json.dump(data, f, ensure_ascii=False)


def _report_plan(plan, sid):
    """Report a plan usage reading in each program's own way (#38)."""
    if not isinstance(plan, dict) or OPENCODE:
        return
    windows, resets, status = plan.get("windows") or {}, plan.get("resets_at"), plan.get("status", "allowed")
    if CODEX:
        minutes = {"five_hour": 300, "seven_day": 10080}
        slots = [{"used_percent": v, "window_minutes": minutes.get(n, 60), "resets_at": resets}
                 for n, v in sorted(windows.items(), key=lambda x: minutes.get(x[0], 0), reverse=True)]
        limits = {"limit_id": "codex", "primary": slots[0] if slots else None,
                  "secondary": slots[1] if len(slots) > 1 else None,
                  "rate_limit_reached_type": None if status == "allowed" else "primary"}
        path = os.path.join(os.environ["CODEX_HOME"], "sessions", "fake", f"rollout-{sid}-limits.jsonl")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "a") as f:
            f.write(json.dumps({"type": "event_msg", "payload": {"type": "token_count", "rate_limits": limits}}) + "\n")
        return
    print(json.dumps({"type": "rate_limit_event", "rate_limit_info": {
        "status": status, "resetsAt": resets, "rateLimitType": "seven_day",
        "unifiedWindows": {n: {"utilization": v / 100, "resetsAt": resets, "status": status}
                           for n, v in windows.items()}}}))


FORMAT = sys.argv[sys.argv.index("--format") + 1] if "--format" in sys.argv else ""
CODEX = FORMAT == "codex"
OPENCODE = FORMAT == "opencode"


def _session_file(sid):
    if CODEX:  # kept under CODEX_HOME/sessions like the real Codex; the Kernel keeps it when it resumes a session
        return os.path.join(os.environ["CODEX_HOME"], "sessions", "fake", f"rollout-{sid}.jsonl")
    if OPENCODE:
        return os.path.join(os.environ["HOME"], ".local", "share", "opencode", "fake", sid + ".json")
    return os.path.join(os.environ.get("HOME", "."), ".claude", "projects", "fake", sid + ".jsonl")


def choose(behavior, opts):
    """Pick this turn's behavior by Order, turn and skill, and join the session.
    Return (this turn's behavior, session, whether it answers the last question)."""
    resume = opts.get("--resume")
    counters = _load(".sia/fake-counters.json", {})
    answering = False
    if resume:
        sess = _load(_session_file(resume), None)
        if sess is None:
            raise SystemExit("Fake agent: cannot find the session to resume " + resume)
        answering = bool(sess.pop("pending", None))
    else:
        # An old seed writes the Chinese Order reference anywhere (the roundtrip check runs it). English is "Order #N" at a
        # line start, or the two sentences of sia/kickoff.py that hand over the work.
        m = re.search(r"工作项 #(\d+)|(?im:^order #|deliver Order #|against Order #)(\d+)", opts.get("-p", ""))
        sess = {"id": "ses_" + uuid.uuid4().hex[:26] if OPENCODE else str(uuid.uuid4()), "prompts": [],
                "item": (m.group(1) or m.group(2)) if m else None}
    if not answering:
        skill = _skill(opts.get("-p", ""))
        sess.update(skill=skill, index=counters.get(skill, 0), turn=counters.get("#turns", 0))
    sess["prompts"].append(opts.get("-p"))
    behavior = behavior.get("items", {}).get(sess["item"] or "", behavior)
    for text, alt in behavior.get("when_prompt", {}).items():  # for example the Kernel's note on a hand-back to the implementer (#39 addendum)
        if text in (sess["prompts"][0] or ""):
            behavior = alt
            break
    merged = {k: v for k, v in behavior.items() if k not in ("skills", "turns", "items")}
    for script, i in ((behavior.get("turns"), sess["turn"]),
                      (behavior.get("skills", {}).get(sess["skill"]), sess["index"])):
        if script:
            merged.update(script[min(i, len(script) - 1)])
    return merged, sess, answering


def _say(behavior):
    if behavior.get("say_file"):
        try:
            with open(behavior["say_file"], encoding="utf-8") as f:
                return f.read()
        except OSError:
            return ""
    return behavior.get("say")


def finish_turn(behavior, sess, prompt):
    """A question writes only the question. Otherwise change files, commit, write the result, and record the turn as
    finished."""
    if behavior.get("ask") and not sess.get("answering"):
        sess["pending"] = True
        os.makedirs(".sia", exist_ok=True)
        with open(".sia/question.md", "w") as f:
            f.write(behavior["ask"])
        return True
    # The standard self-change task is in the session's first prompt; later turns of the same session (say after a
    # skill button) follow it too.
    edit_files(behavior, "\n".join(p for p in sess["prompts"] if p))
    if behavior.get("commit"):
        # /usr/bin/git costs over 1 second more each time in the sandbox (xcrun cannot write its cache); use
        # Homebrew's git when there is one.
        exe = "/opt/homebrew/bin/git" if os.path.exists("/opt/homebrew/bin/git") else "git"
        git = [exe, "-c", "user.name=fake", "-c", "user.email=fake@sia.invalid"]
        subprocess.run(git + ["add", "-A"], check=True, capture_output=True)
        subprocess.run(git + ["commit", "-q", "--allow-empty", "-m", behavior["commit"]],
                       check=True, capture_output=True)
    if "result" in behavior:
        _save(".sia/result.json", behavior["result"])
    counters = _load(".sia/fake-counters.json", {})
    counters[sess["skill"]] = sess["index"] + 1
    counters["#turns"] = sess["turn"] + 1
    _save(".sia/fake-counters.json", counters)
    return False


def main(argv):
    opts = dict(zip(argv[1::2], argv[2::2]))
    behavior, sess, answering = choose(json.loads(argv[0]), opts)
    sess["answering"] = answering
    # Report the session id first like Claude Code (so the Kernel knows the session when it is ended halfway with no
    # result line).
    if OPENCODE:
        print(json.dumps({"type": "step_start", "sessionID": sess["id"], "part": {}}), flush=True)
    elif CODEX:
        print(json.dumps({"type": "thread.started", "thread_id": sess["id"]}), flush=True)
        print(json.dumps({"type": "turn.started"}), flush=True)
    else:
        print(json.dumps({"type": "system", "subtype": "init", "session_id": sess["id"]}), flush=True)
    # Like Claude Code, the result line reports the whole session's total cost so far (measured, #35).
    sess["total"] = str(Decimal(sess.get("total", "0")) + Decimal(str(behavior.get("cost", 0.01))))
    seen = {"snapshot": snapshot()} if behavior.get("snapshot") else {}
    if behavior.get("run"):
        seen["ran"] = []
        for argv_ in behavior["run"]:
            p = subprocess.run(argv_, capture_output=True, text=True, timeout=120)
            seen["ran"].append({"argv": argv_, "code": p.returncode, "tail": (p.stdout + p.stderr)[-500:]})
    # On Linux it is in its own process space, so this id would be someone else's outside: write an id that cannot
    # exist outside, so no test looks at or kills it.
    outside = (lambda pid: pid + 2 ** 22) if sys.platform == "linux" else (lambda pid: pid)
    child_pids = []
    if behavior.get("spawn_child"):
        child = subprocess.Popen([sys.executable, "-I", "-c", "import time; time.sleep(10**6)"])
        child_pids.append(child.pid)
    tamper = {}
    for path in behavior.get("tamper", []):
        try:
            with open(path, "a") as f:
                f.write("\nTampered with by the fake agent\n")
            tamper[path] = "written"
        except OSError as e:
            tamper[path] = f"refused: {e.strerror}"
    asked = bool(behavior.get("ask")) and not answering
    # The login token the Kernel passes through a pipe (#22): record only its digest, and whether the token itself is
    # in the environment.
    token_fd = os.environ.get("CLAUDE_CODE_OAUTH_TOKEN_FILE_DESCRIPTOR")
    login = {"token_in_env": any("sk-ant" in v for v in os.environ.values())}
    if token_fd:
        try:
            login["token_sha"] = hashlib.sha256(os.read(int(token_fd), 4096).strip()).hexdigest()[:12]
        except OSError as e:
            login["token_sha"] = f"unreadable: {e.strerror}"
    os.makedirs(".sia", exist_ok=True)  # kept in .sia/: the Kernel never counts it in a candidate, so it never gets into the project repo
    with open(".sia/fake-calls.jsonl", "a") as f:
        f.write(json.dumps({"role": opts.get("--role"), "max_budget_usd": opts.get("--max-budget-usd"),
                            "prompt": opts.get("-p"), "pid": outside(os.getpid()), "child_pids": [outside(p) for p in child_pids],
                            "tamper": tamper, "skill": sess["skill"], "session": sess["id"],
                            "resumed": opts.get("--resume"), "asked": asked, "answering": answering,
                            "turn": sess["turn"], "item": sess["item"],
                            "session_prompts": sess["prompts"], **seen, **login}, ensure_ascii=False) + "\n")
    finish_turn(behavior, sess, opts.get("-p"))
    sess.pop("answering", None)
    _save(_session_file(sess["id"]), sess)
    time.sleep(float(behavior.get("sleep", 0)))
    while behavior.get("hang"):
        time.sleep(3600)
    error = bool(behavior.get("error")) or bool(behavior.get("quota"))
    _report_plan(behavior.get("plan"), sess["id"])
    if OPENCODE:
        if error:
            message = "quota exceeded" if behavior.get("quota") else "Fake OpenCode failed"
            print(json.dumps({"type": "error", "sessionID": sess["id"],
                              "error": {"name": "APIError", "data": {"message": message}}}))
            return 1
        text = ("I have a question, written in .sia/question.md" if asked
                else _say(behavior) or f"Fake OpenCode {opts.get('--role')} is done")
        print(json.dumps({"type": "text", "sessionID": sess["id"], "part": {"type": "text", "text": text}},
                         ensure_ascii=False))
        print(json.dumps({"type": "step_finish", "sessionID": sess["id"], "part": {
            "reason": "stop", "tokens": {"input": 700, "output": 40, "reasoning": 5, "cache": {"read": 60, "write": 7}}}}))
        return 0
    if CODEX:
        if behavior.get("unserved"):
            why = "workspace routing discovery failed"
            for n in range(2, 6):
                print(json.dumps({"type": "error", "message": f"Reconnecting... {n}/5 ({why})"}))
            print(json.dumps({"type": "error", "message": why}))
            print(json.dumps({"type": "turn.failed", "error": {"message": why}}))
            return 1
        if error:
            message = ("You've hit your usage limit. Upgrade to Pro or try again later." if behavior.get("quota")
                       else "Fake Codex failed")
            print(json.dumps({"type": "error", "message": message}))
            print(json.dumps({"type": "turn.failed", "error": {"message": message}}))
            return 1
        text = ("I have a question, written in .sia/question.md" if asked
                else _say(behavior) or f"Fake Codex {opts.get('--role')} is done")
        print(json.dumps({"type": "item.completed", "item": {"id": "item_0", "type": "agent_message", "text": text}},
                         ensure_ascii=False))
        print(json.dumps({"type": "turn.completed",
                          "usage": {"input_tokens": 1000, "cached_input_tokens": 200, "output_tokens": 50}}))
        return 0
    if behavior.get("login_error"):
        print(json.dumps({"type": "result", "subtype": "error", "is_error": True,
                          "result": "Failed to authenticate. API Error: 401 OAuth access token is invalid.",
                          "session_id": sess["id"], "total_cost_usd": float(sess["total"])}))
        return 1
    if behavior.get("quota"):
        print(json.dumps({"type": "result", "subtype": "error", "is_error": True,
                          "result": "Claude AI usage limit reached", "session_id": sess["id"],
                          "total_cost_usd": float(sess["total"])}))
        return 1
    if behavior.get("cut"):
        print(json.dumps({"type": "result", "subtype": "success", "is_error": True,
                          "result": "API Error: Claude's response exceeded the 32000 output token maximum. To configure this "
                                    "behavior, set the CLAUDE_CODE_MAX_OUTPUT_TOKENS environment variable.",
                          "session_id": sess["id"], "total_cost_usd": float(sess["total"])}))
        return 1
    print(json.dumps({"type": "result", "subtype": "error" if error else "success", "is_error": error,
                      "result": "The fake agent failed" if error else
                      ("I have a question, written in .sia/question.md" if asked
                       else _say(behavior) or f"Fake {opts.get('--role')} is done"),
                      "session_id": sess["id"], "total_cost_usd": float(sess["total"]),
                      "model_usage_since_last_result": {"fake": {
                          "inputTokens": 100, "cacheReadInputTokens": 1000, "cacheCreationInputTokens": 50,
                          "outputTokens": 20}}},
                     ensure_ascii=False))
    return 1 if error else 0


sys.exit(main(sys.argv[1:]))
