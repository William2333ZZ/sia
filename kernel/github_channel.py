"""GitHub 通道（受保护的内核）：SIA 对 GitHub 的所有操作都收在这一处。

编排方案（SIA 可改部分）和内核里为它守底线的部分（kernel/workflow_host.py）只通过这里的
接口碰 issue、标签、PR；日后换成内核的 GitHub 窄通道（ADR-0009，任务单 #19）时，只换
这个文件里的实现，调用方不变。

三种实现：
- local：不连 GitHub 的机器用（ADR-0030）：单、PR 存在内核存储里的一个 JSON 文件，仓库是旁边的裸仓库。
  和 fake 是同一份代码，只是没有测试用的"让下一次失败"，存储坏了会停下来说。开单用 `sia order add`；
- fake：假的 GitHub，issue 和 PR 存在内核存储里的一个 JSON 文件（kernel/state/fake-github.json），
  SIA 的智能体和编排方案都写不到那里。测试和"不花钱"的演练用它。
  假 GitHub 的 git 仓库是同一目录下的 fake-github.git（裸仓库），发布分支推到那里。
- gh：真实 GitHub（ADR-0010：第一版直接用本机已登录的 gh）。内核在沙箱外运行 gh，
  只操作配置里写明的那一个仓库。推送分支用 git，凭据由 gh 的登录提供（内核不读凭据）。

PR 只由内核开、改、合、关（把每次尝试发布到 GitHub，kernel/publish.py，ADR-0018）；
编排方案的"开 PR"请求只记下标题和说明（kernel/order_ops.py）。

配置（内核配置 config.json）："github": {"kind": "fake"} 或 {"kind": "gh", "repo": "所有者/仓库"}。
没写就不能跑需要 GitHub 的命令。发布的设置也写在这里（"publish"，见 kernel/publish.py）。

Who counts (ADR-0036). GitHub data enters the Kernel only through this file, and only what a trusted account wrote
gets past it: an issue opened by anyone else is not there (get_issue is None, list_issues leaves it out), a comment
by anyone else is dropped, and find_pr never names a pull request from a fork or by anyone else. Trusted on a repo
is the account that owns it plus github.trusted_authors in the Kernel config, by the login GitHub reports, never by
text. No login (a deleted account, a field gh left out) is not trusted. The local queue has no other writer and
no filter. Listings ask GitHub for each trusted login's issues alone, so strangers' issues cannot crowd them out.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import time
from pathlib import Path
from typing import Protocol
from urllib.parse import quote

from kernel import filelock, launcher
from kernel.limits import ConfigError

GH_TIMEOUT_SECONDS = 60
# The most issues one trusted login's listing reads (gh issue list -L). Reaching it is an error, never a shorter list.
LIST_LIMIT = 1000
# gh issue list reads only the first 100 comments of each issue, the oldest; gh issue view reads them all.
LIST_COMMENTS = 100


class CommentLost(ConfigError):
    """close() closed the issue, then could not leave the comment after it. The issue is closed: the caller keeps the
    comment to leave later (desks.close does), it does not close again."""


class GitHubChannel(Protocol):
    def create_issue(self, title: str, body: str, labels: tuple[str, ...] = (),
                     blocked_by: tuple[int, ...] = ()) -> int: ...

    def get_issue(self, number: int) -> dict | None:
        """{"number", "title", "body", "labels", "state", "blocked_by", "comments"}；没有就是 None。
        关了的另有 "closed_at"（ISO 时间）和 "state_reason"（"completed" 做完了 / "not_planned" 不做了）；
        GitHub 没给就是 None。
        "author" 是开单的账号，"comment_authors" 和 "comments" 一一对应，是每条评论的账号。
        Only what trusted accounts wrote (trusted_view): None for an issue someone else opened."""

    def list_issues(self, state: str = "open") -> list[dict]:
        """state："open" 或 "all"（连关了的也要）。假 GitHub 不管 state，总是全给，调用方自己按 "state" 挑。
        Issues someone untrusted opened are left out; see get_issue. An issue whose comments could not all be read
        carries "comments_incomplete": True. A list that may be cut off is a ConfigError, never a shorter list."""

    def read_file(self, path: str, ref: str) -> str | None:
        """仓库里 ref 分支上的一个文件的内容；没有这个文件是 None。"""

    def edit_body(self, number: int, body: str) -> None: ...

    def add_label(self, number: int, label: str) -> None: ...

    def remove_label(self, number: int, label: str) -> None: ...

    def comment(self, number: int, body: str) -> None: ...

    def close(self, number: int, comment: str, not_planned: bool = False) -> None:
        """Close the issue, then leave the comment: a close that fails leaves no comment, and a comment that fails
        after the close is a CommentLost. not_planned closes it as not planned instead of completed, so it never
        reads as done work."""

    def visibility(self) -> dict:
        """{"private": 仓库是不是私有的, "issues": 有没有开 issue}。"""

    def labels(self) -> list[str]:
        """The names of the labels the repo has."""

    def create_label(self, label: str) -> None:
        """Make a label in the repo (`sia project onboard`; the Kernel otherwise makes the ones it uses as it uses them)."""

    # ---- PR：只由内核的发布（kernel/publish.py）调用
    def git_remote(self) -> tuple[str, tuple[str, ...]]:
        """（git 远端地址, 访问它时要加的 git -c 配置）。"""

    def look_remote(self) -> tuple[str, tuple[str, ...]] | None:
        """git_remote() to read from, making nothing: None while the repo has not been made yet (it is empty)."""

    def open_pr(self, title: str, body: str, head: str, base: str) -> int: ...

    def find_pr(self, head: str) -> int | None:
        """从分支 head 开出的 PR（开着的优先）；没有就是 None。Never one from a fork or one a trusted account did not open."""

    def get_pr(self, number: int) -> dict | None:
        """{"number", "title", "body", "head", "base", "state"（open / closed / merged）}. No comments: anyone can write them."""

    def edit_pr(self, number: int, title: str, body: str) -> None: ...

    def pr_comment(self, number: int, body: str) -> None: ...

    def merge_pr(self, number: int, head_sha: str, subject: str, body: str) -> None:
        """用合并提交把 PR 合进它的目标分支；PR 的分支头不是 head_sha 就不合。"""

    def close_pr(self, number: int, comment: str) -> None: ...


def _serialized(method):
    """假 GitHub 的读改写一次做完：几次尝试的总控可能同时改它（测试里）。"""
    def wrapper(self, *args, **kwargs):
        with filelock.hold(self.store.with_suffix(".lock")):
            return method(self, *args, **kwargs)
    return wrapper


def _fallible(op: str):
    """假 GitHub 的写操作：先按测试的设定决定这次是否像网络抖动一样失败，再一次做完读改写。"""
    def deco(method):
        locked = _serialized(method)

        def wrapper(self, *args, **kwargs):
            self._maybe_fail(op)
            return locked(self, *args, **kwargs)
        return wrapper
    return deco


LOGIN_RE = re.compile(r"[A-Za-z0-9](?:-?[A-Za-z0-9]){0,38}")


def allowlist(raw: dict) -> tuple[str, ...]:
    """github.trusted_authors in the Kernel config: the logins trusted on every repo besides its owner (none when not
    written). Anything but a list of GitHub logins is a ConfigError: the channel does not start on a guess."""
    gh = raw.get("github") if isinstance(raw, dict) else None
    allow = gh.get("trusted_authors", []) if isinstance(gh, dict) else []
    if not isinstance(allow, list) or not all(isinstance(x, str) and LOGIN_RE.fullmatch(x) for x in allow):
        raise ConfigError("SIA 没有开始：内核配置 github.trusted_authors 要写成 GitHub 账号名的列表，"
                          "例如 [\"someone\"]；不写就是只信仓库的所有者（ADR-0036）。")
    return tuple(allow)


def trusted_set(repo: str, allow: tuple[str, ...] = ()) -> frozenset[str]:
    """The logins whose issues, comments and pull requests count on repo: its owner and allow. Lower case."""
    return frozenset(x.lower() for x in (repo.split("/")[0], *allow) if x)


def trusts(trusted: frozenset[str], who) -> bool:
    return isinstance(who, str) and who.lower() in trusted


def trusted_view(issue: dict, trusted: frozenset[str]) -> dict | None:
    """The issue as the Kernel may use it: None unless a trusted account opened it, and then only the comments
    trusted accounts wrote, still paired with comment_authors."""
    if not trusts(trusted, issue.get("author")):
        return None
    comments = issue.get("comments") or []
    authors = [*(issue.get("comment_authors") or []), *[None] * len(comments)]
    kept = [(c, who) for c, who in zip(comments, authors) if trusts(trusted, who)]
    return {**issue, "comments": [c for c, _ in kept], "comment_authors": [who for _, who in kept]}


class FakeGitHub:
    REPO = "fake-github.git"
    # Who writes when a test has not said (act_as): the Kernel's own login, trusted on every fake repo like the
    # live Kernel's gh login is on the owner's repos.
    LOGIN = "fake-owner"

    def __init__(self, store: Path, repo: str | None = None, allow: tuple[str, ...] = ()) -> None:
        """repo: the Kernel's channel to that repo, which shows only what trusted accounts wrote (trusted_view).
        None: the store as it is, for a test looking at the whole fake GitHub and for the local queue."""
        self.store = store
        self.trusted = None if repo is None else trusted_set(repo, allow) | {self.LOGIN}

    def _writer(self, data: dict) -> str | None:
        return data["login"] if "login" in data else self.LOGIN

    def _visible(self, issue: dict | None) -> dict | None:
        return issue if issue is None or self.trusted is None else trusted_view(issue, self.trusted)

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
                                  "comments": [], "closed_at": None, "state_reason": None,
                                  "author": self._writer(data), "comment_authors": []}
        self._write(data)
        return n

    def get_issue(self, number):
        self._maybe_fail("get_issue")
        return self._visible(self._load()["issues"].get(str(number)))

    def visibility(self):
        self._maybe_fail("visibility")
        data = self._load()
        return {"private": data.get("private", True), "issues": True}

    def list_issues(self, state="open"):
        self._maybe_fail("list_issues")
        seen = map(self._visible, sorted(self._load()["issues"].values(), key=lambda i: i["number"]))
        return [i for i in seen if i]

    def read_file(self, path, ref):
        self._maybe_fail("read_file")
        return self._load().get("files", {}).get(f"{ref}:{path}")

    def put_file(self, path: str, text: str, ref: str = "main") -> None:
        """Test helper: the file a later read_file(path, ref) returns."""
        with filelock.hold(self.store.with_suffix(".lock")):
            data = self._load()
            data.setdefault("files", {})[f"{ref}:{path}"] = text
            self._write(data)

    def act_as(self, login: str | None) -> None:
        """Test helper: the account later issues and comments are written by (None: unknown; LOGIN: the Kernel's)."""
        with filelock.hold(self.store.with_suffix(".lock")):
            data = self._load()
            data["login"] = login
            self._write(data)

    def _say(self, data: dict, issue: dict, body: str) -> None:
        issue["comments"].append(body)
        # Stores written before authors were kept have no list: pad it so it stays aligned with comments.
        authors = issue.setdefault("comment_authors", [])
        authors += [None] * (len(issue["comments"]) - 1 - len(authors))
        authors.append(self._writer(data))

    def labels(self):
        self._maybe_fail("labels")
        return list(self._load().get("labels", []))

    @_serialized
    def create_label(self, label):
        data = self._load()
        self._write_fails(data, "create_label")
        if label not in data.setdefault("labels", []):
            data["labels"].append(label)
        self._write(data)

    def _maybe_fail(self, op: str) -> None:
        """测试用：存储里 "fail": {操作: 次数} 让接下来的几次操作像网络抖动一样失败（-1 是一直失败）。"""
        if self.store.exists():  # a store not yet written sets nothing to fail; looking makes no folder for its lock
            self._fail_now(op)

    @_serialized
    def _fail_now(self, op: str) -> None:
        data = self._load()
        key = op if data.get("fail", {}).get(op) else "*"  # "*"：所有操作（像整个断网）
        left = data.get("fail", {}).get(key, 0)
        if not left:
            return
        if left > 0:
            data["fail"][key] = left - 1
            self._write(data)
        raise ConfigError(f"GitHub 操作没有成功（假 GitHub，{op}）：Post \"https://api.github.com/graphql\": EOF")

    def _write_fails(self, data: dict, op: str) -> None:
        """测试用：写操作只认点名的 "fail": {操作: 次数}（不认 "*"，免得已有的断网演练连收尾也改了样）。
        在已经拿着锁、读出 data 的写操作里调用。"""
        left = data.get("fail", {}).get(op, 0)
        if not left:
            return
        if left > 0:
            data["fail"][op] = left - 1
            self._write(data)
        raise ConfigError(f"GitHub 操作没有成功（假 GitHub，{op}）：Post \"https://api.github.com/graphql\": EOF")

    def fail_next(self, op: str, times: int) -> None:
        """测试用：让接下来 times 次 op 失败（-1：一直失败，0：恢复；op 写 "*" 是所有操作）。"""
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
        self._write_fails(data, "add_label")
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
        self._write_fails(data, "comment")
        self._say(data, self._issue(data, number), body)
        self._write(data)

    @_serialized
    def close(self, number, comment, not_planned=False):
        data = self._load()
        self._write_fails(data, "close")
        issue = self._issue(data, number)
        issue.update(state="closed", closed_at=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                     state_reason="not_planned" if not_planned else "completed")
        if comment:
            self._say(data, issue, comment)
        self._write(data)

    # ---- PR（分支在 fake-github.git 这个裸仓库里，和真 GitHub 一样由推送建立）
    def git_remote(self):
        self._maybe_fail("git_remote")  # 发布每一轮先要远端地址：在这里模拟连不上
        return str(self._repo()), ()

    def look_remote(self):
        self._maybe_fail("git_remote")
        repo = self.store.with_name(self.REPO)
        return (str(repo), ()) if (repo / "HEAD").exists() else None

    def _repo(self) -> Path:
        repo = self.store.with_name(self.REPO)
        if not (repo / "HEAD").exists():
            repo.mkdir(parents=True, exist_ok=True)
            _git(repo, "init", "-q", "--bare")
        return repo

    def _pr(self, data: dict, number: int) -> dict:
        try:
            return data["prs"][str(number)]
        except KeyError:
            raise KeyError(f"假 GitHub 上没有 PR #{number}") from None

    @_fallible("open_pr")
    def open_pr(self, title, body, head, base):
        data = self._load()
        for branch in (head, base):
            if not self._branch(branch):
                raise ConfigError(f"GitHub 操作没有成功（假 GitHub，open_pr）：分支 {branch} 不存在")
        # PR 另用一套编号（从 1001 起）：真 GitHub 上两者共用一套，但假 GitHub 上分开，
        # 开 PR 就不会挪动测试和演练里 issue 的编号。
        n = data.get("next_pr", 1001)
        data["next_pr"] = n + 1
        data["prs"][str(n)] = {"number": n, "title": title, "body": body, "head": head, "base": base,
                               "state": "open", "comments": []}
        self._write(data)
        return n

    def find_pr(self, head):
        self._maybe_fail("find_pr")
        prs = [p for p in self._load()["prs"].values() if p.get("head") == head]
        prs.sort(key=lambda p: (p["state"] != "open", -p["number"]))
        return prs[0]["number"] if prs else None

    def get_pr(self, number):
        self._maybe_fail("get_pr")
        return self._load()["prs"].get(str(number))

    @_fallible("edit_pr")
    def edit_pr(self, number, title, body):
        data = self._load()
        self._pr(data, number).update(title=title, body=body)
        self._write(data)

    @_fallible("pr_comment")
    def pr_comment(self, number, body):
        data = self._load()
        self._pr(data, number)["comments"].append(body)
        self._write(data)

    @_fallible("merge_pr")
    def merge_pr(self, number, head_sha, subject, body):
        data = self._load()
        pr = self._pr(data, number)
        if pr["state"] != "open":
            raise ConfigError(f"GitHub 操作没有成功（假 GitHub，merge_pr）：PR #{number} 不是开着的")
        repo = str(self._repo())
        head, base = self._branch(pr["head"]), self._branch(pr["base"])
        if head != head_sha:
            raise ConfigError(f"GitHub 操作没有成功（假 GitHub，merge_pr）：PR #{number} 的分支头不是 {head_sha}")
        if subprocess.run(["git", "--git-dir", repo, "merge-base", "--is-ancestor", base, head]).returncode:
            raise ConfigError(f"GitHub 操作没有成功（假 GitHub，merge_pr）：PR #{number} 和 {pr['base']} 合不上")
        merged = _git(Path(repo), "commit-tree", f"{head}^{{tree}}", "-p", base, "-p", head,
                      "-m", f"{subject}\n\n{body}", env=_FAKE_IDENTITY).strip()
        _git(Path(repo), "update-ref", f"refs/heads/{pr['base']}", merged, base)
        pr.update(state="merged", merge_commit=merged)
        self._write(data)

    @_fallible("close_pr")
    def close_pr(self, number, comment):
        data = self._load()
        pr = self._pr(data, number)
        pr["comments"].append(comment)
        pr["state"] = "closed"
        self._write(data)

    def _branch(self, name: str) -> str | None:
        p = subprocess.run(["git", "--git-dir", str(self._repo()), "rev-parse", "-q", "--verify", f"refs/heads/{name}"],
                           capture_output=True, text=True)
        return p.stdout.strip() or None


class LocalGitHub(FakeGitHub):
    """本地队列：和假 GitHub 同一份存法，不演练失败；存储读不了就停下，不当成空的。
    Built with no repo, so every issue shows: only `sia order add` on this machine writes it (ADR-0036)."""
    REPO = "local.git"

    def _load(self) -> dict:
        try:
            data = super()._load()
            good = isinstance(data["next"], int) and isinstance(data["issues"], dict) and isinstance(data["prs"], dict)
        except (OSError, ValueError, KeyError, TypeError):
            good = False
        if not good:
            raise ConfigError(f"本地队列的记录 {self.store} 坏了，内核没有动它。请从备份恢复，或人工修好再运行 SIA。")
        return data

    def _maybe_fail(self, op: str) -> None:
        pass

    def _write_fails(self, data: dict, op: str) -> None:
        pass


_FAKE_IDENTITY = {"GIT_AUTHOR_NAME": "fake-github", "GIT_AUTHOR_EMAIL": "fake-github@localhost",
                  "GIT_COMMITTER_NAME": "fake-github", "GIT_COMMITTER_EMAIL": "fake-github@localhost"}


def _git(repo: Path, *args: str, env: dict | None = None) -> str:
    p = subprocess.run(["git", "--git-dir", str(repo), *args], capture_output=True, text=True,
                       env={**os.environ, **(env or {})})
    if p.returncode != 0:
        raise ConfigError(f"git {args[0]} 没有成功：{p.stderr.strip()[-300:]}")
    return p.stdout


def _login(raw: dict) -> str | None:
    """The account that wrote an issue or a comment, as gh reports it; None for a deleted account."""
    return (raw.get("author") or {}).get("login") or None


def gh_account() -> tuple[launcher.Found, str, str]:
    """Where gh is on this machine and who it is logged in as, for `sia doctor`: (found, login, "") or (found, "", what
    is wrong, in plain words). It asks GitHub for the account's name only (gh api user), never a token."""
    found = launcher.find("gh")
    login, why = _account(found) if found.path else ("", found.missing())
    return found, login, why


def _account(found: launcher.Found) -> tuple[str, str]:
    try:
        p = subprocess.run([found.path, "api", "user", "--jq", ".login"], capture_output=True, text=True,
                           timeout=GH_TIMEOUT_SECONDS, stdin=subprocess.DEVNULL, env=launcher.outside_env())
    except (OSError, subprocess.TimeoutExpired) as e:
        return "", f"gh did not answer ({type(e).__name__})"
    if p.returncode != 0 or not p.stdout.strip():
        return "", f"gh is not logged in, or cannot reach GitHub (it said: {' '.join(p.stderr.split())[-200:]})"
    return p.stdout.strip(), ""


class GhGitHub:
    """真实 GitHub：经本机已登录的 gh 操作一个仓库。gh 失败时抛 ConfigError（大白话，带 gh 的原话）。"""

    FIELDS = "number,title,body,labels,state,blockedBy,comments,closedAt,stateReason,author"

    def __init__(self, repo: str, gh: str | None = None, tell_elsewhere: bool = False,
                 allow: tuple[str, ...] = ()) -> None:
        """tell_elsewhere：前提在别的仓库（或看不出在哪）的，另写进 blocked_elsewhere（项目自己的队列要看）。
        allow: logins trusted besides the repo's owner (allowlist)."""
        if not isinstance(repo, str) or not re.fullmatch(r"[\w.-]+/[\w.-]+", repo):
            raise ConfigError("内核配置里的 GitHub 仓库要写成 \"所有者/仓库\"："
                              "\"github\": {\"kind\": \"gh\", \"repo\": \"所有者/仓库\"}。")
        self.repo, self.tell_elsewhere = repo, tell_elsewhere
        self.trusted = trusted_set(repo, allow)
        found = launcher.find("gh")
        self.gh = gh or found.path
        if not self.gh:
            raise ConfigError(f"SIA did not start: {found.missing()}, and the GitHub channel runs it. Install it "
                              "(https://cli.github.com) and log in with `gh auth login`.")

    def visibility(self):
        seen = json.loads(self._run("repo", "view", self.repo, "--json", "isPrivate,hasIssuesEnabled", anywhere=True))
        return {"private": seen["isPrivate"] is True, "issues": seen["hasIssuesEnabled"] is True}

    def _run(self, *args: str, stdin: str | None = None, anywhere: bool = False) -> str:
        try:
            # 总给一个标准输入（没有内容就是空的），gh 不会停下来等终端输入。
            p = subprocess.run([self.gh, *args, *(() if anywhere else ("-R", self.repo))], input=stdin or "", capture_output=True,
                               text=True, timeout=GH_TIMEOUT_SECONDS, env=launcher.outside_env())
        except subprocess.TimeoutExpired:
            raise ConfigError(f"GitHub 没有在 {GH_TIMEOUT_SECONDS} 秒内回应（gh {args[0]} {args[1]}）。") from None
        if p.returncode != 0:
            raise ConfigError(f"GitHub 操作没有成功（gh {args[0]} {args[1]}）：{p.stderr.strip()[-300:]}")
        return p.stdout

    def _issue(self, raw: dict) -> dict | None:
        """What gh read, as the Kernel may use it (trusted_view): None for an issue someone untrusted opened."""
        nodes = (raw.get("blockedBy") or {}).get("nodes") or []
        elsewhere = [b["number"] for b in nodes if self.tell_elsewhere and not self._here(b)]
        issue = {**({"blocked_elsewhere": elsewhere} if elsewhere else {}), "number": raw["number"], "title": raw["title"], "body": raw["body"],
                 "labels": [lab["name"] for lab in raw.get("labels") or []],
                 "state": str(raw["state"]).lower(),
                 "blocked_by": [b["number"] for b in nodes],
                 "comments": [c["body"] for c in raw.get("comments") or []],
                 "closed_at": raw.get("closedAt") or None,
                 "state_reason": str(raw.get("stateReason") or "").lower() or None,
                 "author": _login(raw), "comment_authors": [_login(c) for c in raw.get("comments") or []]}
        return trusted_view(issue, self.trusted)

    def _here(self, blocker: dict) -> bool:
        """这个前提看得出是在本仓库（看不出来的不算）。"""
        name = (blocker.get("repository") or {}).get("nameWithOwner") or ""
        m = re.match(r"https://github\.com/([^/]+/[^/]+)/issues/", str(blocker.get("url") or ""))
        return (name or (m.group(1) if m else "")).lower() == self.repo.lower()

    def labels(self):
        return [n["name"] for n in json.loads(self._run("label", "list", "--json", "name", "-L", "500"))]

    def create_label(self, label):
        self._run("label", "create", label, "--description", "SIA 用的标签（内核按需建）")

    def _ensure_label(self, label: str) -> None:
        if label not in self.labels():
            self.create_label(label)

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

    def list_issues(self, state="open"):
        """One listing per trusted login (--author), so no number of issues anyone else opens can push a trusted
        account's issues out of the list; what comes back is still checked by its author (_issue). A listing that
        reaches LIST_LIMIT may be cut off: that is an error, never a shorter list (ADR-0036)."""
        if state not in ("open", "all"):
            raise ValueError(state)
        found: dict[int, dict] = {}
        for who in sorted(self.trusted):
            raw = json.loads(self._run("issue", "list", "--state", state, f"--author={who}", "-L", str(LIST_LIMIT),
                                       "--json", self.FIELDS))
            if len(raw) >= LIST_LIMIT:
                raise ConfigError(f"{self.repo} 上 {who} 开的单有 {LIST_LIMIT} 张或更多，内核一次读不全："
                                  "这一轮不按可能不全的清单办事（ADR-0036）。")
            for r in raw:
                if (issue := self._issue(r)) is None:
                    continue
                found[issue["number"]] = self._all_comments(issue) if len(r.get("comments") or []) >= LIST_COMMENTS \
                    else issue
        return sorted(found.values(), key=lambda i: i["number"])

    def _all_comments(self, issue: dict) -> dict:
        """The listing gave only an issue's first LIST_COMMENTS comments, the oldest, so anyone could push a trusted
        account's newer ones out: read the issue again (gh issue view pages through every comment). When that read
        fails (GH_TIMEOUT_SECONDS is the cap) the trusted comments already read stay, marked comments_incomplete."""
        try:
            whole = self.get_issue(issue["number"])
        except ConfigError:
            whole = None
        return whole if whole is not None else {**issue, "comments_incomplete": True}

    def read_file(self, path, ref):
        where = f"repos/{self.repo}/contents/{quote(path)}?ref={quote(ref, safe='')}"
        try:
            # The raw media type returns the file itself rather than base64 inside JSON.
            return self._run("api", where, "-H", "Accept: application/vnd.github.raw", anywhere=True)
        except ConfigError as e:
            if "HTTP 404" in str(e):
                return None
            raise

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

    def close(self, number, comment, not_planned=False):
        self._run("issue", "close", str(int(number)), *(("--reason", "not planned") if not_planned else ()))
        _comment_after_close(self, number, comment)

    # ---- PR
    def look_remote(self):
        return self.git_remote()

    def git_remote(self):
        # 推送时 git 向 gh 要 github.com 的凭据（gh 的登录）；先用空值清掉系统里别的凭据助手。内核不读凭据。
        return f"https://github.com/{self.repo}.git", (
            "-c", "credential.https://github.com.helper=",
            "-c", f"credential.https://github.com.helper=!{self.gh} auth git-credential")

    def open_pr(self, title, body, head, base):
        url = self._run("pr", "create", "--base", base, "--head", head, "--title", title, "--body-file", "-",
                        stdin=body).strip().splitlines()[-1]
        m = re.search(r"/pull/(\d+)$", url)
        if not m:
            raise ConfigError(f"GitHub 开 PR 之后没有给出编号（gh 输出：{url[-200:]}）。")
        return int(m.group(1))

    def find_pr(self, head):
        # --head matches a fork's branch of the same name too: only this repo's own branch, opened by a trusted account.
        prs = json.loads(self._run("pr", "list", "--head", head, "--state", "all", "--json",
                                   "number,state,isCrossRepository,author"))
        prs = [p for p in prs if p.get("isCrossRepository") is False and trusts(self.trusted, _login(p))]
        prs.sort(key=lambda p: (str(p["state"]).lower() != "open", -p["number"]))
        return prs[0]["number"] if prs else None

    def get_pr(self, number):
        try:
            raw = json.loads(self._run("pr", "view", str(int(number)), "--json",
                                       "number,title,body,headRefName,baseRefName,state"))
        except ConfigError as e:
            if "Could not resolve to a PullRequest" in str(e) or "no pull requests found" in str(e).lower():
                return None
            raise
        return {"number": raw["number"], "title": raw["title"], "body": raw["body"],
                "head": raw["headRefName"], "base": raw["baseRefName"], "state": str(raw["state"]).lower()}

    def edit_pr(self, number, title, body):
        self._run("pr", "edit", str(int(number)), "--title", title, "--body-file", "-", stdin=body)

    def pr_comment(self, number, body):
        self._run("pr", "comment", str(int(number)), "--body-file", "-", stdin=body)

    def merge_pr(self, number, head_sha, subject, body):
        self._run("pr", "merge", str(int(number)), "--merge", "--match-head-commit", head_sha,
                  "--subject", subject, "--body-file", "-", stdin=body)

    def close_pr(self, number, comment):
        self.pr_comment(number, comment)
        self._run("pr", "close", str(int(number)))


# 只读操作遇到 GitHub 临时失败（例如 "Post https://api.github.com/graphql: EOF"、SSL 断开）时，
# 隔多久重试一次（秒，间隔递增）；都失败才把错误交给调用方（任务单 #39）。
# 写操作里，重做不会多出东西的（标签、关单）同样重试；留言重试最多多一条（宁可多一条，不漏）；
# 新建 issue、开 PR 不重试：失败时不知道 GitHub 那边做成了没有，重做可能建出两个（ADR-0021）。
READ_RETRY_DELAYS = (1, 3, 6)


class Retrying:
    """给一个 GitHub 通道的只读操作和能安全重做的写操作加上重试；其余操作原样转过去。"""

    READS = ("get_issue", "list_issues", "find_pr", "get_pr", "read_file", "labels")
    WRITES = ("add_label", "remove_label", "comment")

    def __init__(self, inner) -> None:
        self.inner = inner

    def close(self, number, comment, not_planned=False):
        """先关单（重试；已经关上了就不再关），关上了再留言（重试）。关不上就不留言；不会因为重试多出留言。"""
        for delay in READ_RETRY_DELAYS:
            try:
                self.inner.close(number, "", not_planned)
                break
            except ConfigError:
                time.sleep(delay)
                try:
                    if (self.inner.get_issue(number) or {}).get("state") == "closed":
                        break
                except ConfigError:
                    pass
        else:
            self.inner.close(number, "", not_planned)
        _comment_after_close(self, number, comment)

    def __getattr__(self, name):
        attr = getattr(self.inner, name)
        if name not in self.READS + self.WRITES:
            return attr

        def call(*args, **kwargs):
            for delay in READ_RETRY_DELAYS:
                try:
                    return attr(*args, **kwargs)
                except ConfigError:
                    time.sleep(delay)
            return attr(*args, **kwargs)
        return call


def _comment_after_close(gh, number: int, comment: str) -> None:
    if comment:
        try:
            gh.comment(number, comment)
        except ConfigError as e:
            raise CommentLost(f"#{int(number)} 已经关上了，可是关单的留言没有留成：{e}") from e


def from_config(raw: dict, kernel_dir: Path) -> GitHubChannel:
    gh = raw.get("github") if isinstance(raw, dict) else None
    kind = gh.get("kind") if isinstance(gh, dict) else None
    if kind == "fake":
        return Retrying(FakeGitHub(kernel_dir / "state" / "fake-github.json", str(gh.get("repo") or ""), allowlist(raw)))
    if kind == "local":
        return LocalGitHub(kernel_dir / "state" / "local-queue.json")
    if kind == "gh":
        return Retrying(GhGitHub(gh.get("repo"), allow=allowlist(raw)))
    raise ConfigError("SIA 没有开始：内核配置里没有写 GitHub 通道（\"github\": {\"kind\": \"gh\", "
                      "\"repo\": \"所有者/仓库\"}，不连 GitHub 用 {\"kind\": \"local\"}，测试用 {\"kind\": \"fake\"}）。")
