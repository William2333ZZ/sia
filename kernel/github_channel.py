"""GitHub 通道（受保护的内核）：SIA 对 GitHub 的所有操作都收在这一处。

编排方案（SIA 可改部分）和内核里为它守底线的部分（kernel/workflow_host.py）只通过这里的
接口碰 issue、标签、PR；日后换成内核的 GitHub 窄通道（ADR-0009，任务单 #19）时，只换
这个文件里的实现，调用方不变。

两种实现：
- fake：假的 GitHub，issue 和 PR 存在内核存储里的一个 JSON 文件（kernel/state/fake-github.json），
  SIA 的智能体和编排方案都写不到那里。测试和"不花钱"的演练用它。
- gh：真实 GitHub（ADR-0010：第一版直接用本机已登录的 gh）。内核在沙箱外运行 gh，
  只操作配置里写明的那一个仓库。开 PR 这一版不做（发布到 GitHub 另见任务单 #28），收到就用大白话拒绝。

配置（内核配置 config.json）："github": {"kind": "fake"} 或 {"kind": "gh", "repo": "所有者/仓库"}。
没写就不能跑需要 GitHub 的命令。
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import time
from pathlib import Path
from typing import Protocol

from kernel import filelock
from kernel.launcher import GH_BIN
from kernel.limits import ConfigError

GH_TIMEOUT_SECONDS = 60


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


def _serialized(method):
    """假 GitHub 的读改写一次做完：几次尝试的总控可能同时改它（测试里）。"""
    def wrapper(self, *args, **kwargs):
        with filelock.hold(self.store.with_suffix(".lock")):
            return method(self, *args, **kwargs)
    return wrapper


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
        filelock.replace_text(self.store, json.dumps(data, ensure_ascii=False, indent=1))

    def _issue(self, data: dict, number: int) -> dict:
        try:
            return data["issues"][str(number)]
        except KeyError:
            raise KeyError(f"假 GitHub 上没有 issue #{number}") from None

    # ---- 接口
    @_serialized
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
        self._maybe_fail("get_issue")
        return self._load()["issues"].get(str(number))

    def list_issues(self):
        self._maybe_fail("list_issues")
        return sorted(self._load()["issues"].values(), key=lambda i: i["number"])

    @_serialized
    def _maybe_fail(self, op: str) -> None:
        """测试用：存储里 "fail": {操作: 次数} 让接下来的几次操作像网络抖动一样失败（-1 是一直失败）。"""
        data = self._load()
        left = data.get("fail", {}).get(op, 0)
        if not left:
            return
        if left > 0:
            data["fail"][op] = left - 1
            self._write(data)
        raise ConfigError(f"GitHub 操作没有成功（假 GitHub，{op}）：Post \"https://api.github.com/graphql\": EOF")

    def fail_next(self, op: str, times: int) -> None:
        """测试用：让接下来 times 次 op 失败（-1：一直失败，0：恢复）。"""
        with filelock.hold(self.store.with_suffix(".lock")):
            data = self._load()
            data.setdefault("fail", {})[op] = times
            self._write(data)

    @_serialized
    def edit_body(self, number, body):
        data = self._load()
        self._issue(data, number)["body"] = body
        self._write(data)

    @_serialized
    def add_label(self, number, label):
        data = self._load()
        labels = self._issue(data, number)["labels"]
        if label not in labels:
            labels.append(label)
        self._write(data)

    @_serialized
    def remove_label(self, number, label):
        data = self._load()
        labels = self._issue(data, number)["labels"]
        if label in labels:
            labels.remove(label)
        self._write(data)

    @_serialized
    def comment(self, number, body):
        data = self._load()
        self._issue(data, number)["comments"].append(body)
        self._write(data)

    @_serialized
    def close(self, number, comment):
        data = self._load()
        issue = self._issue(data, number)
        issue["comments"].append(comment)
        issue["state"] = "closed"
        self._write(data)

    @_serialized
    def open_pr(self, title, body, head):
        data = self._load()
        n = data["next"]
        data["next"] = n + 1
        data["prs"][str(n)] = {"number": n, "title": title, "body": body, "head": head}
        self._write(data)
        return n


class GhGitHub:
    """真实 GitHub：经本机已登录的 gh 操作一个仓库。gh 失败时抛 ConfigError（大白话，带 gh 的原话）。"""

    FIELDS = "number,title,body,labels,state,blockedBy,comments"

    def __init__(self, repo: str, gh: str | None = None) -> None:
        if not isinstance(repo, str) or not re.fullmatch(r"[\w.-]+/[\w.-]+", repo):
            raise ConfigError("内核配置里的 GitHub 仓库要写成 \"所有者/仓库\"："
                              "\"github\": {\"kind\": \"gh\", \"repo\": \"所有者/仓库\"}。")
        self.repo = repo
        self.gh = gh or GH_BIN
        if not self.gh:
            raise ConfigError("SIA 没有开始：本机找不到 gh（GitHub 命令行工具），真实 GitHub 通道用不了。")

    def _run(self, *args: str, stdin: str | None = None) -> str:
        try:
            # 总给一个标准输入（没有内容就是空的），gh 不会停下来等终端输入。
            p = subprocess.run([self.gh, *args, "-R", self.repo], input=stdin or "", capture_output=True,
                               text=True, timeout=GH_TIMEOUT_SECONDS)
        except subprocess.TimeoutExpired:
            raise ConfigError(f"GitHub 没有在 {GH_TIMEOUT_SECONDS} 秒内回应（gh {args[0]} {args[1]}）。") from None
        if p.returncode != 0:
            raise ConfigError(f"GitHub 操作没有成功（gh {args[0]} {args[1]}）：{p.stderr.strip()[-300:]}")
        return p.stdout

    @staticmethod
    def _issue(raw: dict) -> dict:
        return {"number": raw["number"], "title": raw["title"], "body": raw["body"],
                "labels": [lab["name"] for lab in raw.get("labels") or []],
                "state": str(raw["state"]).lower(),
                "blocked_by": [b["number"] for b in ((raw.get("blockedBy") or {}).get("nodes") or [])],
                "comments": [c["body"] for c in raw.get("comments") or []]}

    def _ensure_label(self, label: str) -> None:
        names = json.loads(self._run("label", "list", "--json", "name", "-L", "500"))
        if label not in {n["name"] for n in names}:
            self._run("label", "create", label, "--description", "SIA 用的标签（内核按需建）")

    def create_issue(self, title, body, labels=(), blocked_by=()) -> int:
        for label in labels:
            self._ensure_label(label)
        args = ["issue", "create", "--title", title, "--body-file", "-"]
        for label in labels:
            args += ["--label", label]
        if blocked_by:
            args += ["--blocked-by", ",".join(str(int(b)) for b in blocked_by)]
        url = self._run(*args, stdin=body).strip().splitlines()[-1]
        m = re.search(r"/issues/(\d+)$", url)
        if not m:
            raise ConfigError(f"GitHub 建 issue 之后没有给出编号（gh 输出：{url[-200:]}）。")
        return int(m.group(1))

    def get_issue(self, number):
        try:
            out = self._run("issue", "view", str(int(number)), "--json", self.FIELDS)
        except ConfigError as e:
            if "Could not resolve to an issue" in str(e) or "issue not found" in str(e).lower():
                return None
            raise
        return self._issue(json.loads(out))

    def list_issues(self):
        out = self._run("issue", "list", "--state", "open", "-L", "1000", "--json", self.FIELDS)
        return sorted((self._issue(i) for i in json.loads(out)), key=lambda i: i["number"])

    def edit_body(self, number, body):
        self._run("issue", "edit", str(int(number)), "--body-file", "-", stdin=body)

    def add_label(self, number, label):
        self._ensure_label(label)
        self._run("issue", "edit", str(int(number)), "--add-label", label)

    def remove_label(self, number, label):
        issue = self.get_issue(number)
        if issue is not None and label in issue["labels"]:
            self._run("issue", "edit", str(int(number)), "--remove-label", label)

    def comment(self, number, body):
        self._run("issue", "comment", str(int(number)), "--body-file", "-", stdin=body)

    def close(self, number, comment):
        self.comment(number, comment)
        self._run("issue", "close", str(int(number)))

    def open_pr(self, title, body, head):
        raise ConfigError("这一版的真实 GitHub 通道不开 PR：把版本发布到 GitHub 另有任务单（#28）。"
                          "改动已经留在本机的实现区和版本库里。")


# 只读操作遇到 GitHub 临时失败（例如 "Post https://api.github.com/graphql: EOF"、SSL 断开）时，
# 隔多久重试一次（秒，间隔递增）；都失败才把错误交给调用方（任务单 #39）。
# 写操作不重试：失败时不知道 GitHub 那边做成了没有，重做可能建出两个 issue。
READ_RETRY_DELAYS = (1, 3, 6)


class Retrying:
    """给一个 GitHub 通道的只读操作加上重试；其余操作原样转过去。"""

    READS = ("get_issue", "list_issues")

    def __init__(self, inner) -> None:
        self.inner = inner

    def __getattr__(self, name):
        attr = getattr(self.inner, name)
        if name not in self.READS:
            return attr

        def call(*args, **kwargs):
            for delay in READ_RETRY_DELAYS:
                try:
                    return attr(*args, **kwargs)
                except ConfigError:
                    time.sleep(delay)
            return attr(*args, **kwargs)
        return call


def from_config(raw: dict, kernel_dir: Path) -> GitHubChannel:
    gh = raw.get("github") if isinstance(raw, dict) else None
    kind = gh.get("kind") if isinstance(gh, dict) else None
    if kind == "fake":
        return Retrying(FakeGitHub(kernel_dir / "state" / "fake-github.json"))
    if kind == "gh":
        return Retrying(GhGitHub(gh.get("repo")))
    raise ConfigError("SIA 没有开始：内核配置里没有写 GitHub 通道（\"github\": {\"kind\": \"gh\", "
                      "\"repo\": \"所有者/仓库\"}，测试用 {\"kind\": \"fake\"}）。")
