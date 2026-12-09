"""与决定方之间的通道（受保护的内核，规格 #1"内核包括……与决定方之间的通道"）。

内核经这里把实例的问题转给决定方、请决定方批准规格与任务单、向决定方报告。决定方的
输入只从 SIA 写不到的位置进入（内核存储或内核配置）。

两种实现：
- fake：假决定方，按内核配置里写好的剧本回答和批准，不需要人；测试与演练用。
    "decision_maker": {"kind": "fake",
                       "answers": ["第 1 个问题的回答", ...],   # 用完后用 default_answer
                       "default_answer": "...",
                       "approvals": [true, false, {"approve": false, "note": "..."}, ...]}  # 用完后都批准
- 真实决定方：本单只留占位（由任务单 #15/#16 接上真正的通道）。

所有往来都写进 kernel/channel/decision-log.jsonl（内核存储），报告追加到 kernel/channel/reports.md。
"""

from __future__ import annotations

import json
from pathlib import Path

from kernel.limits import ConfigError
from kernel.records import now

DEFAULT_ANSWER = "按你的判断，选最简单、最容易退回的做法。"


class FakeDecisionMaker:
    def __init__(self, spec: dict, kernel_dir: Path) -> None:
        self.spec = spec
        self.channel = kernel_dir / "channel"
        self.state = kernel_dir / "state" / "fake-decision.json"

    def _next(self, key: str):
        used = json.loads(self.state.read_text()) if self.state.exists() else {}
        i = used.get(key, 0)
        script = self.spec.get(key) or []
        used[key] = i + 1
        self.state.parent.mkdir(parents=True, exist_ok=True)
        self.state.write_text(json.dumps(used))
        return script[i] if i < len(script) else None

    def _log(self, **entry) -> None:
        self.channel.mkdir(parents=True, exist_ok=True)
        with open(self.channel / "decision-log.jsonl", "a") as f:
            f.write(json.dumps({"time": now(), **entry}, ensure_ascii=False) + "\n")

    def ask(self, question: str, context: str) -> str:
        answer = self._next("answers")
        if answer is None:
            answer = self.spec.get("default_answer", DEFAULT_ANSWER)
        self._log(kind="question", context=context, question=question, answer=answer)
        return str(answer)

    def approve(self, what: str, content: str) -> tuple[bool, str]:
        verdict = self._next("approvals")
        if isinstance(verdict, dict):
            ok, note = bool(verdict.get("approve")), str(verdict.get("note", ""))
        else:
            ok, note = (True if verdict is None else bool(verdict)), ""
        self._log(kind="approval", what=what, content=content, approved=ok, note=note)
        return ok, note

    def report(self, text: str) -> None:
        self.channel.mkdir(parents=True, exist_ok=True)
        with open(self.channel / "reports.md", "a") as f:
            f.write(f"\n## {now()}\n\n{text}\n")
        self._log(kind="report", text=text)


def from_config(raw: dict, kernel_dir: Path) -> FakeDecisionMaker:
    spec = raw.get("decision_maker") if isinstance(raw, dict) else None
    kind = spec.get("kind") if isinstance(spec, dict) else None
    if kind == "fake":
        return FakeDecisionMaker(spec, kernel_dir)
    raise ConfigError("内核配置里没有可用的决定方通道（目前只有 \"decision_maker\": {\"kind\": \"fake\"}；"
                      "真实通道由任务单 #15/#16 接上）。")
