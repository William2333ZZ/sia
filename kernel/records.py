"""交付记录（受保护的内核，规格 #1 "交付记录"）。

只有内核写：记录放在内核存储（<SIA 主目录>/kernel/records）里，智能体和编排方案都在
沙箱里运行，这个位置对它们只读不可写（见 kernel.launcher 与 tests/test_kernel_skeleton）。

两层：
- events.jsonl：逐条事件，只追加，不改不删；
- summary.md：大白话摘要，每次有尝试状态变化时由内核按全部尝试重新生成。
所有尝试（成功、失败、叫停、到上限、放弃）都留在两层里。
"""

from __future__ import annotations

import json
import os
from datetime import datetime
from decimal import Decimal
from pathlib import Path

from kernel import filelock

STATUS_PLAIN = {
    "running": "正在进行",
    "stopped": "已叫停，等你决定续做还是放弃",
    "limit_reached": "到了资源上限，已停下，等你决定续做还是放弃",
    "succeeded": "已完成",
    "failed": "失败",
    "abandoned": "已放弃",
    "waiting": "在等决定方回答或批准（`sia inbox` 查看），等待期间不计时长、不花钱",
}

# 一次尝试进行到哪一段（kernel/version_flow.py）。
PHASE_PLAIN = {
    "work": "干活",
    "verify": "检查候选版本",
    "check": "防砖化检查",
    "done": "收尾",
}


def phase_plain(a: dict) -> str:
    if a.get("in_line"):  # 做完审查，排队等着走"合并 → 检查 → 换上"（#39 补充）
        return "排队等换版本"
    return PHASE_PLAIN.get(a.get("phase"), a.get("phase") or "干活")

ROLE_PLAIN = {"implementer": "动手方", "reviewer": "把关方"}

OUTCOME_PLAIN = {
    "ok": "完成",
    "error": "报错",
    "timeout": "超时，被内核停下",
    "stopped": "被叫停",
    "time_limit": "到了时长上限，被内核停下",
    "quota": "这一家的套餐额度用完了，内核停下",
    "login": "登录出了问题，内核按叫停处理",
}

# 智能体程序的叫法（#95）。Codex 不按美元计：它的调用只报用时和用量（词元），两家分开记。
PROGRAM_PLAIN = {"claude-code": "Claude Code", "codex": "Codex", "fake": "假 Claude", "fake-codex": "假 Codex"}
NO_DOLLARS = ("codex", "fake-codex")


def now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def usd(amount) -> str:
    return f"${Decimal(str(amount)):.2f}"


def duration(seconds: float) -> str:
    s = int(round(seconds))
    return f"{s // 60} 分 {s % 60} 秒" if s >= 60 else f"{s} 秒"


def brief(text: str, limit: int = 200) -> str:
    text = " ".join(str(text).split())
    return text if len(text) <= limit else text[:limit] + "…"


class Record:
    def __init__(self, kernel_dir: Path) -> None:
        self.dir = kernel_dir / "records"
        self.events_file = self.dir / "events.jsonl"
        self.summary_file = self.dir / "summary.md"

    def event(self, kind: str, attempt: str | None = None, **details) -> None:
        self.dir.mkdir(parents=True, exist_ok=True)
        line = {"time": now(), "event": kind, "attempt": attempt, **details}
        data = (json.dumps(line, ensure_ascii=False, default=str) + "\n").encode()
        fd = os.open(self.events_file, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o644)
        try:
            os.write(fd, data)
        finally:
            os.close(fd)

    def write_summary(self, attempts: list[dict]) -> None:
        self.dir.mkdir(parents=True, exist_ok=True)
        filelock.replace_text(self.summary_file, summary_text(attempts))


def summary_text(attempts: list[dict]) -> str:
    total = sum((Decimal(a["spent_usd"]) for a in attempts), Decimal("0"))
    parts = ["# SIA 交付记录：大白话摘要", "",
             f"一共 {len(attempts)} 次尝试，累计花费 {usd(total)}。逐条事件见同目录的 events.jsonl。", ""]
    running = [a for a in attempts if a["status"] == "running"]
    if len(running) > 1:  # 几次尝试同时进行（ADR-0016）
        parts[-1:-1] = [f"现在同时在进行 {len(running)} 次尝试：" + "、".join(
            f"第 {a['number']} 次（{phase_plain(a)}）" for a in running) + "。"]
    for a in attempts:
        parts += [attempt_text(a), ""]
    return "\n".join(parts)


# 尝试状态里的记账口径。新内核写 "per_call"：每次调用记它自己的花费（续会话时取与上一次累计数的差额）。
# 没有这个字段的是旧内核写的：续会话的调用把整个会话之前的花费又记了一遍，数字偏多（#35）；原数保留不改。
COST_BASIS = "per_call"
OLD_COST_NOTE = "（旧算法记的：续会话的调用把整个会话之前的花费又记了一遍，偏多）"


def _tokens(c: dict) -> int:
    u = c.get("usage") or {}
    return int(u.get("input_tokens", 0)) + int(u.get("output_tokens", 0))


def program_usage(a: dict) -> dict[str, tuple[int, float, int]]:
    """{程序: (调用次数, 用时秒数, 词元数)}；早于 #95 的调用没有记程序，不计入。"""
    out: dict[str, tuple[int, float, int]] = {}
    for c in a["calls"]:
        p = c.get("program")
        if p:
            n, secs, tokens = out.get(p, (0, 0.0, 0))
            out[p] = (n + 1, secs + float(c.get("seconds") or 0), tokens + _tokens(c))
    return out


def attempt_text(a: dict) -> str:
    lines = [f"## 第 {a['number']} 次尝试（{a['id']}）",
             f"- 要做的改进：{a['request']}",
             f"- 结果：{STATUS_PLAIN[a['status']]}"]
    if a["status"] == "running" and a.get("phase"):
        lines.append(f"- 进行到：{phase_plain(a)}")
    if a.get("reason"):
        lines.append(f"- 说明：{a['reason']}")
    old = "" if a.get("cost_basis") == COST_BASIS or not a["calls"] else OLD_COST_NOTE
    lines.append(f"- 花费：{usd(a['spent_usd'])}{old}；实际运行 {duration(a['active_seconds'])}"
                 + (f"；中途叫停后续做过 {a['resumes']} 次（花费已合并计算）" if a.get("resumes") else ""))
    if a["calls"]:
        lines.append(f"- 智能体一共被调用 {len(a['calls'])} 次：")
        by_program = program_usage(a)
        if len(by_program) > 1 or any(p in NO_DOLLARS for p in by_program):
            lines.append("  按程序分开记：" + "；".join(
                f"{PROGRAM_PLAIN.get(p, p)} 调用 {n} 次、用时 {duration(secs)}"
                + (f"、用量 {tokens} 个词元" if tokens else "") for p, (n, secs, tokens) in by_program.items()))
        for i, c in enumerate(a["calls"], 1):
            over = (Decimal(c["cost_usd"]) - Decimal(c["max_budget_usd"])) if c.get("max_budget_usd") else 0
            program = c.get("program", "")
            named = program and (len(by_program) > 1 or program in NO_DOLLARS)  # 只用一家 Claude 时照旧不写
            who = ROLE_PLAIN.get(c["role"], c["role"]) + (f"（{PROGRAM_PLAIN.get(program, program)}）" if named else "")
            if program in NO_DOLLARS:
                over = 0
                spent = f"用时 {duration(c['seconds'])}" + (f"，用量 {_tokens(c)} 个词元" if _tokens(c) else "")
            else:
                spent = f"花了 {usd(c['cost_usd'])}，用时 {duration(c['seconds'])}"
            lines.append(f"  {i}. {who}：{OUTCOME_PLAIN[c['outcome']]}，{spent}"
                         + (f"，模型 {c['model']}" if c.get("model") else "")
                         + (f"（超出这次调用的预算 {usd(over)}，已照实计入）" if over > 0 else "")
                         + (f"（{c['cost_note']}）" if c.get("cost_note") else ""))
    else:
        lines.append("- 智能体还没有被调用过。")
    lines.append(f"- 现场（工作区）保留在：{a['workspace']}")
    if a.get("log_dir"):
        lines.append(f"- 过程记录（每次运行的完整输出，含工具调用）在：{a['log_dir']}")
    return "\n".join(lines)
