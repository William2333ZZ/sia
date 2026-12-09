"""GitHub 通道（受保护的内核）：SIA 对 GitHub 的所有操作都收在这一处。

编排方案（SIA 可改部分）和内核里为它守底线的部分（kernel/workflow_host.py）只通过这里的
接口碰 issue、标签、PR；日后换成内核的 GitHub 窄通道（ADR-0009，任务单 #19）时，只换
这个文件里的实现，调用方不变。

两种实现：
- fake：假的 GitHub，issue 和 PR 存在内核存储里的一个 JSON 文件（kernel/state/fake-github.json），
  SIA 的智能体和编排方案都写不到那里。测试和"不花钱"的演练用它。
- gh：真实 GitHub（第一版按 ADR-0010 直接用本机已登录的 gh）。本单不碰真实 GitHub，
  所以这里只留占位，由接入真实 Claude Code 的任务单 #15 实现。

配置（内核配置 config.json）："github": {"kind": "fake"}。没写就不能跑需要 GitHub 的命令。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Protocol

from kernel.limits import ConfigError


class GitHubChannel(Protocol):
    def create_issue(self, title: str, body: str, labels: tuple[str, ...] = (),
                     blocked_by: tuple[int, ...] = ()) -> int: ...

    def get_issue(self, number: int) -> dict | None:
        """{"number", "title", "body", "labels", "state", "blocked_by", "comments"}；没有就是 None。"""

    def list_issues(self) -> list[dict]: ...

    def edit_body(self, number: int, body: str) -> None: ...

    def add_label(self, number: int, label: str) -> None: ...

    def remove_label(self, number: int, label: str) -> None: ...

    def comment(self, number: int, body: str) -> None: ...

    def close(self, number: int, comment: str) -> None: ...

    def open_pr(self, title: str, body: str, head: str) -> int: ...


class FakeGitHub:
    def __init__(self, store: Path) -> None:
        self.store = store

    # ---- 存储
    def _load(self) -> dict:
        if not self.store.exists():
            return {"next": 1, "issues": {}, "prs": {}}
        return json.loads(self.store.read_text())

    def _write(self, data: dict) -> None:
        self.store.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.store.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1))
        tmp.replace(self.store)

    def _issue(self, data: dict, number: int) -> dict:
        try:
            return data["issues"][str(number)]
        except KeyError:
            raise KeyError(f"假 GitHub 上没有 issue #{number}") from None

    # ---- 接口
    def create_issue(self, title, body, labels=(), blocked_by=()) -> int:
        data = self._load()
        n = data["next"]
        data["next"] = n + 1
        data["issues"][str(n)] = {"number": n, "title": title, "body": body, "labels": list(labels),
                                  "state": "open", "blocked_by": [int(b) for b in blocked_by],
                                  "comments": []}
        self._write(data)
        return n

    def get_issue(self, number):
        return self._load()["issues"].get(str(number))

    def list_issues(self):
        return sorted(self._load()["issues"].values(), key=lambda i: i["number"])

    def edit_body(self, number, body):
        data = self._load()
        self._issue(data, number)["body"] = body
        self._write(data)

    def add_label(self, number, label):
        data = self._load()
        labels = self._issue(data, number)["labels"]
        if label not in labels:
            labels.append(label)
        self._write(data)

    def remove_label(self, number, label):
        data = self._load()
        labels = self._issue(data, number)["labels"]
        if label in labels:
            labels.remove(label)
        self._write(data)

    def comment(self, number, body):
        data = self._load()
        self._issue(data, number)["comments"].append(body)
        self._write(data)

    def close(self, number, comment):
        data = self._load()
        issue = self._issue(data, number)
        issue["comments"].append(comment)
        issue["state"] = "closed"
        self._write(data)

    def open_pr(self, title, body, head):
        data = self._load()
        n = data["next"]
        data["next"] = n + 1
        data["prs"][str(n)] = {"number": n, "title": title, "body": body, "head": head}
        self._write(data)
        return n


def from_config(raw: dict, kernel_dir: Path) -> GitHubChannel:
    gh = raw.get("github") if isinstance(raw, dict) else None
    kind = gh.get("kind") if isinstance(gh, dict) else None
    if kind == "fake":
        return FakeGitHub(kernel_dir / "state" / "fake-github.json")
    if kind == "gh":
        raise ConfigError("SIA 没有开始：真实 GitHub 通道还没接上（由任务单 #15 按 ADR-0010 接入本机 gh）。")
    raise ConfigError("SIA 没有开始：内核配置里没有写 GitHub 通道（\"github\": {\"kind\": \"fake\"}）。")
