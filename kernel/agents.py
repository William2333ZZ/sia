"""智能体适配（测试缝）：内核怎么启动一个智能体、怎么从它的输出里读出结果和花费。

本文件属于内核：单次预算由内核算好后传进来，适配只负责把它放进启动参数；读花费的
方法也在这里，SIA 改不了，所以 SIA 没法少报花费。规格 #1 把"怎么给任务、怎么读结果"
划给 SIA 可改部分，这里暂时只有"读结果和花费"这一条，等编排方案（任务单 #14）真正
需要读更多东西时再把那部分移出去。

两种适配：
- claude-code：真实的 Claude Code，参数由 kernel.launcher 写死，每次都带 --max-budget-usd；
- fake：不花钱的假智能体（kernel/fake_agent.py），按内核配置里给每个角色写的行为运行，
  输出格式与 Claude Code 相同，所以读结果走的是同一段代码。

两种适配都由内核放进同一个沙箱里运行（kernel.launcher）。
"""

from __future__ import annotations

import json
import sys
from dataclasses import dataclass
from decimal import Decimal
from typing import Protocol
from pathlib import Path

from kernel import launcher
from kernel.limits import ConfigError

FAKE_AGENT_SOURCE = Path(__file__).with_name("fake_agent.py")


@dataclass(frozen=True)
class CallOutcome:
    ok: bool
    # 结果行里的 total_cost_usd：整个会话到这次为止的累计花费（含子智能体），不是这一次的。
    # 续会话时 Claude Code 报的是累计数（tests/test_live_claude.py 第 4 项实测钉住）；这一次花了多少
    # 由 SessionLedger 算。None 表示没有结果行（例如被叫停、超时），花费不知道。
    session_total_usd: Decimal | None
    output: str
    session_id: str = ""  # 会话号，提问通道用它把回答交回同一会话（任务单 #14）
    model: str = ""       # 这次调用实际用到的模型（Claude Code 报告的 modelUsage，含子智能体的）


usd_arg = launcher.usd_arg


def parse_claude_json(stdout: str, exit_code: int) -> CallOutcome:
    """读 Claude Code `--output-format stream-json`（或 json）输出里最后一个 result 事件。
    没有 result 事件时，会话号取自开头的 init 事件（之后续这个会话时还能补记它的花费）。"""
    final, session = None, ""
    for line in stdout.splitlines():
        try:
            ev = json.loads(line, parse_float=Decimal)
        except json.JSONDecodeError:
            continue
        if not isinstance(ev, dict):
            continue
        if ev.get("type") == "result":
            final = ev
        elif ev.get("type") == "system" and ev.get("subtype") == "init" and not session:
            session = str(ev.get("session_id") or "")
    if final is None:
        return CallOutcome(False, None, "智能体没有给出结果。", session)
    cost = final.get("total_cost_usd", 0)
    cost = cost if isinstance(cost, Decimal) else Decimal(str(cost or 0))
    ok = exit_code == 0 and not final.get("is_error", False)
    usage = final.get("modelUsage")
    model = ",".join(sorted(usage)) if isinstance(usage, dict) else ""
    return CallOutcome(ok, cost, str(final.get("result") or ""), str(final.get("session_id") or session), model)


@dataclass(frozen=True)
class Charge:
    cost_usd: Decimal  # 这一次调用记多少
    note: str = ""     # 拿不准时的大白话说明（按不会少记的方向处理了）；空串表示照算无疑


class SessionLedger:
    """一次尝试里每个会话最近一次报告的累计花费 {会话号: 美元字符串}（存在尝试状态里，只有内核写）。

    这一次调用的花费 = 这次结果行的累计数 − 同一会话上一次结果行的累计数；新会话就是结果行的数。
    拿不准时宁可多记：不知道这个会话之前记到多少、累计数反而变小，都按结果行的数整笔计入。
    没有结果行时花费不知道，只能先记 0；会话号知道的话，之后续这个会话时差额里会把它补上。"""

    def __init__(self, totals: dict[str, str]) -> None:
        self.totals = totals

    def charge(self, outcome: CallOutcome, resumed: str | None) -> Charge:
        total, sid = outcome.session_total_usd, outcome.session_id
        if total is None:
            return Charge(Decimal("0"), "这次调用没有给出结果行，花费不知道，暂记 0"
                          + ("；之后接着这个会话做时会在差额里补上。" if sid else "，可能少记。"))
        prev = self.totals.get(sid) if sid else None
        note = ""
        if resumed and sid != resumed:
            note = f"续接会话 {resumed[:8]} 时 Claude Code 开了新会话 {sid[:8] or '（无编号）'}，按新会话整笔计入。"
        elif resumed and prev is None:
            note = "不知道这个会话之前记到多少（旧记录，或上次没有结果行），按结果行的累计数整笔计入，可能多记。"
        if prev is None:
            cost = total
        elif total < Decimal(prev):
            cost = total
            note = f"会话累计数（{total}）比上一次（{prev}）还小，按这次报的数整笔计入，可能多记。"
        else:
            cost = total - Decimal(prev)
        if sid:
            self.totals[sid] = str(total)
        return Charge(cost, note)


class Adapter(Protocol):
    name: str

    def argv(self, inst: launcher.Instance, prompt: str, max_budget_usd: Decimal,
             resume: str | None = None) -> list[str]: ...

    def parse(self, stdout: str, exit_code: int) -> CallOutcome: ...


class ClaudeCodeAdapter:
    name = "claude-code"

    def argv(self, inst: launcher.Instance, prompt: str, max_budget_usd: Decimal,
             resume: str | None = None) -> list[str]:
        return launcher.claude_argv(inst, prompt, max_budget_usd, resume)

    def parse(self, stdout: str, exit_code: int) -> CallOutcome:
        return parse_claude_json(stdout, exit_code)


class FakeAdapter:
    """输出格式与 Claude Code 相同，所以读结果用同一个 parse_claude_json。"""
    name = "fake"

    def __init__(self, behaviors: dict) -> None:
        self.behaviors = behaviors

    def argv(self, inst: launcher.Instance, prompt: str, max_budget_usd: Decimal,
             resume: str | None = None) -> list[str]:
        # 沙箱里读不到仓库目录，所以把假智能体的源码直接作为 -c 参数交给 Python。
        return [sys.executable, "-I", "-c", FAKE_AGENT_SOURCE.read_text(),
                json.dumps(self.behaviors.get(inst.role, {})),
                "--role", inst.role, "--max-budget-usd", usd_arg(max_budget_usd), "-p", prompt,
                *(("--resume", resume) if resume else ())]

    def parse(self, stdout: str, exit_code: int) -> CallOutcome:
        return parse_claude_json(stdout, exit_code)


def from_config(agent) -> Adapter:
    kind = agent.get("adapter") if isinstance(agent, dict) else None
    if kind == "claude-code":
        return ClaudeCodeAdapter()
    if kind == "fake":
        return FakeAdapter(agent.get("behaviors") or {})
    raise ConfigError(f"SIA 没有启动：内核配置里的智能体适配 {kind!r} 不认识"
                      "（只能是 \"claude-code\" 或 \"fake\"）。")
