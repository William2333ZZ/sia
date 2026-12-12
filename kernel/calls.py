"""One agent call (protected Kernel): its instance, the sandboxed run, the parsed outcome, plan usage, and what
the call costs the Run.

`call_agent` runs the implementer or the reviewer for one step of a Run; `run_triage` runs the triage Agent (ADR-0022)
for a decision maker's matter and charges the Run it came from. Both take their instance from `new_instance` and
book their cost and call record on the Run through `spend`.
"""

from __future__ import annotations

import dataclasses
import os
import shutil
import time
from decimal import Decimal
from pathlib import Path

from kernel import agents, filelock, launcher, limits, plan_usage, runs, sandbox_run, versions
from kernel.records import brief, duration


def spend(a: dict, cost: Decimal, call: dict) -> None:
    """Book one call on the Run: its cost on spent_usd and its record at the end of calls."""
    a["spent_usd"] = str(Decimal(a["spent_usd"]) + cost)
    a["calls"].append(call)


def _with_answers(a: dict, prompt: str) -> str:
    """决定方在这次 Run 里的答复，附在之后给动手方和把关方的每一份材料后面（原文），两方看到的是同一份。
    防砖化检查做题时不附（那是另一道题）。把答复交回提问的那一方的那一次本身就是答复，不重复附。"""
    answers = a.get("answers") or []
    if not answers or a.get("phase", "work") != "work" or prompt.startswith("决定方的回答："):
        return prompt
    lines = ["", "", "【内核附上：决定方在这次 Run 里的答复（原文，动手方和把关方看到的是同一份；以此为准）】"]
    for i, x in enumerate(answers, 1):
        who = "动手方" if x.get("role") == "implementer" else "把关方"
        lines.append(f"{i}. {who}问：{x['question']}")
        lines.append(f"   决定方答：{x['answer']}")
    return prompt + "\n".join(lines)


def _for_reviewer(a: dict, role: str, prompt: str, cfg: limits.KernelConfig) -> str:
    """A Line's note for the reviewer (a["review_note"]: kernel/kernel_flow.py puts the tests it ran there), and the
    one call's time limit with it: the reviewers that ran past it (a-0509) were waiting on test runs they had left
    going in the background, and while one runs the call does not end."""
    note = a.get("review_note")
    if role != "reviewer" or not note or a.get("phase", "work") != "work":
        return prompt
    return (f"{prompt}\n\n{note}\n【内核附上：这次调用最长 {duration(cfg.call_timeout_seconds)}，到点内核就结束它、按失败处理。"
            "后台还有你起的命令在跑，这次调用就不会结束：结束这一轮之前先把它们停掉。时间不够时，把没做的写进结论，别等。】")


def new_instance(k, a: dict, role: str, program: str = "claude-code",
                 login: Path | None = None, workspace: Path | None = None) -> launcher.Instance:
    """A fresh instance state directory under run/<Run>/ (numbered in order) for one process of this Run.
    workspace: what the instance works in; the Run's own workspace when not given."""
    run_dir = k.home / "run" / a["id"]
    seq = len(list(run_dir.glob("*"))) + 1 if run_dir.exists() else 1
    state = run_dir / f"{seq:03d}-{role}"
    inst = launcher.Instance(role, workspace or Path(runs.ctx(a)["workspace"]), state, program, login, k.keychain,
                             k.sandbox_read)
    launcher.prepare_state(inst, (k.kernel_dir,))
    return inst


def call_agent(k, a: dict, team, role: str, prompt: str, budget: Decimal,
               cfg: limits.KernelConfig, time_left, resume: dict | None = None,
               station: dict | None = None
               ) -> tuple[str, agents.CallOutcome, float, Path]:
    if not isinstance(team, agents.Team):
        team = agents.Team.single(team)
    k.programs(a, team)
    try:
        adapter = team.adapter_for(a, role)
    except limits.ConfigError as e:
        return "error", agents.CallOutcome(False, Decimal("0"), str(e)), 0.0, Path(a["workspace"])
    program = agents.INSTANCE_PROGRAM[adapter.name]
    login = k.codex_login_dir if program == "codex" else None
    if resume:  # 续接会话：复用同一个实例状态目录，只保留会话记录，其余照样清掉重建（#23）
        inst = launcher.Instance(role, Path(runs.ctx(a)["workspace"]), Path(resume["state_dir"]), program, login,
                                 k.keychain, k.sandbox_read, (station or {}).get("station", ""))
        launcher.prepare_state(inst, (k.kernel_dir,), keep_session=resume["session"])
    else:
        inst = new_instance(k, a, role, program, login)
        inst = dataclasses.replace(inst, station=(station or {}).get("station", ""))
    k.record.event("call_started", a["id"], role=role, adapter=adapter.name,
                   max_budget_usd=str(budget), prompt=brief(prompt),
                   resume=resume["session"] if resume else None, **(station or {}))
    started = time.monotonic()
    prompt = _for_reviewer(a, role, _with_answers(a, prompt), cfg)
    try:
        argv = adapter.argv(inst, prompt, budget, resume["session"] if resume else None)
    except limits.ConfigError as e:  # 例如技能副本在尝试中途被改动：不启动，按报错收尾
        return "error", agents.CallOutcome(False, Decimal("0"), str(e)), 0.0, inst.state_dir
    pprog = plan_usage.program_of(adapter.name)
    before = plan_usage.latest(k.kernel_dir).get(pprog)
    try:
        kind, stdout, code = sandbox_run.run(k, a, inst, argv, None, cfg.call_timeout_seconds, time_left,
                                             agent_login=True)
    except limits.ConfigError as e:  # 模型转发起不来（密钥文件、词元记录出了问题）
        return "error", agents.CallOutcome(False, Decimal("0"), str(e)), 0.0, inst.state_dir
    if launcher.adopt_codex_login(inst):  # Codex 刷新了登录、写成了自己的新文件：存回专用登录
        k.record.event("codex_login_refreshed", a["id"], role=role)
    result = adapter.parse(stdout, code)
    # 套餐用量（#38）：这次的词元数、调用后的额度读数（和调用前最近的一次一起记下）。
    if pprog == "codex":
        reading = plan_usage.codex_reading(inst.codex_home, result.session_id)
        tokens = plan_usage.codex_tokens(result.usage)
    elif pprog == "opencode":
        reading, tokens = None, agents.call_tokens(program, stdout, result, k.gateway)
    else:
        reading, tokens = plan_usage.claude_reading(stdout), plan_usage.claude_tokens(stdout)
    if reading:
        plan_usage.save(k.kernel_dir, pprog, reading)
    gw = k.gateway  # its token cap or the upstream's quota refusal (#715) ended the call: say that, not the output
    if gw and (gw.hit or gw.refused_until) and not result.ok and kind in ("finished", "quota"):
        kind, result = "quota", dataclasses.replace(result, output=gw.hit_text)
    result = dataclasses.replace(result, tokens=tokens, quota={
        "before": {key: v for key, v in before.items() if key != "at"} if before else None,
        "after": reading} if reading else None)
    if result.ok is False and plan_usage.exhausted(reading):
        kind = "quota"
    if result.ok is False and agents.quota_exhausted(result):
        kind = "quota"
    elif result.ok is False and kind == "finished" and agents.login_failed(result):
        kind = "login"
    if kind == "finished":
        kind = "ok" if result.ok else "error"
    return kind, result, time.monotonic() - started, inst.state_dir


def run_triage(k, a: dict, kind: str, matter: str) -> tuple[str | None, str, str]:
    """运行一次分诊 Agent（ADR-0022）：返回（它写的 answer.md | None, 决定规则原文, 出错原因）。
    材料由内核递进去（角色说明、决定规则、目标取自当前运行版本；这件事的材料由调用方给），
    它只能写这个材料目录；用量和花费记在这次 Run 上。"""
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
        return None, "", "当前运行版本里没有分诊 Agent 的角色说明或决定规则，内核没有调用它"
    project = (a.get("order") or {}).get("desk", "")
    goal = (projects.goal_of(k, project) or f"（项目 {project} 还没有写目标）") if project else \
        doc("goal", triage.GOAL_DOC) or "（没有目标文档）"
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
        return None, policy, f"分诊 Agent 要用的程序 {name!r} 不在内核配置的 agent 里"
    program = agents.INSTANCE_PROGRAM[adapter.name]
    inst = new_instance(k, a, launcher.TRIAGE, program, k.codex_login_dir if program == "codex" else None,
                        Path(os.path.realpath(ws)))
    budget = max(k.config.live(cfg).limits.per_attempt_usd - Decimal(a["spent_usd"]), Decimal("0.01"))
    prompt = triage.prompt(kind, project)
    k.record.event("call_started", a["id"], role=launcher.TRIAGE, adapter=adapter.name,
                   max_budget_usd=str(budget), prompt=brief(prompt))
    started = time.monotonic()
    try:
        argv = adapter.argv(inst, prompt, budget, None)
    except limits.ConfigError as e:
        return None, policy, str(e)
    ending, stdout, code = sandbox_run.run(k, a, inst, argv, None, cfg.call_timeout_seconds,
                                           lambda: float("inf"), agent_login=True)
    result = adapter.parse(stdout, code)
    if ending == "finished":
        ending = "ok" if result.ok else "error"
    cost = result.session_total_usd or Decimal("0")
    spend(a, cost, {"role": launcher.TRIAGE, "program": adapter.name, "outcome": ending, "cost_usd": str(cost),
                    "seconds": round(time.monotonic() - started, 2), "session": result.session_id,
                    **({"tokens": t} if (t := agents.call_tokens(program, stdout, result, k.gateway)) else {})})
    k.runs.save(a)
    k.record.event("call_finished", a["id"], role=launcher.TRIAGE, outcome=ending, cost_usd=str(cost),
                   seconds=round(time.monotonic() - started, 2), output=brief(result.output))
    answer = filelock.read_note(ws / "review", "answer.md")  # 不跟着链接走：它写的文字会进记录和评论
    if not answer:
        return None, policy, f"分诊 Agent 没有写出 answer.md（它最后说：{brief(result.output, 150)}）"
    return answer, policy, ""
