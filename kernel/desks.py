"""一张桌子：一个工作项队列要用的东西绑在一起——GitHub 通道、批准与锁定的记录、待补做清单（ADR-0027）。

工作项在各处只是一个数字；有了第二个仓库，同一个数字就是两张单。所以凡是按编号认单的代码都先拿到桌子，
再从桌子上取通道和记录，不各拿各的：拿一个仓库的编号去动另一个仓库的单，写法上就做不到。
kernel/ 里别处不许绕过桌子（tests/test_desks.py 守着）。

SIA 有一张；登记的项目里写了 "queue": "own" 的各有一张，单提在项目自己的仓库。

没有例外的一条：**旧 Kernel 会当成 SIA 编号去读的地方，永远不放项目的编号。** 所以项目的单：
- 记在 state/projects/<名字>/queue/<所有者>/<仓库>/ 下面，不进 state/items.json；路径里带着仓库，
  登记改指到另一个仓库，原来那边的批准和待补做就都不算数（否则 #3 会变成另一张单）；
- Run 状态里写在 order，item 是 null（旧代码对没有 item 的 Run 一律不碰任何单）；
- 交付记录里写 ref: "console#3"，不写 issue: 3（ref()、tag()）。
"""

from __future__ import annotations

import json
import re
import time
from functools import cached_property
from pathlib import Path

from kernel import filelock, login_check
from kernel.github_channel import CommentLost
from kernel.limits import ConfigError
from kernel.records import brief, now

SIA = "sia"
PRIVATE_FOR_SECONDS = 60  # 项目仓库"是私有的"这个答案最多用多久
_TAGGED = {"issue": "ref", "parent": "parent_ref", "into": "into_ref", "issues": "refs"}
_private: dict[tuple[str, str], tuple[float, str]] = {}


def queue_dir(k, name: str) -> Path:
    """项目自己队列的记录放在哪（下面再分仓库）。"""
    return k.kernel_dir / "state" / "projects" / name / "queue"


class NotPrivate(ConfigError):
    """项目仓库现在是公开的、或者查不出来：内核不往它的单上写东西。"""


class Desk:
    """gh 第一次用到时才建，建不出来就抛 ConfigError；建成以后这张桌子一直用同一个。
    通道和记录都由桌子自己建，不收外面给的：要用哪个仓库，就拿那一张桌子。"""

    def __init__(self, k, *, name: str = SIA, repo: str = "", retry: bool = True) -> None:
        self.k, self.name, self.repo, self.retry = k, name, repo, retry

    @property
    def is_sia(self) -> bool:
        return self.name == SIA

    @cached_property
    def gh(self):
        from kernel import project_tree, workflow_host  # 避免循环导入
        if self.is_sia:
            return workflow_host.channel(self.k)
        gh = project_tree.channel(self.k, project_tree.Project(self.name, self.repo, "main", ()))
        return _PrivateOnly(gh if self.retry else getattr(gh, "inner", gh), self)

    @property
    def _dir(self) -> Path:
        state = self.k.kernel_dir / "state"
        return state if self.is_sia else queue_dir(self.k, self.name) / self.repo.lower()

    @cached_property
    def items(self):
        return Items(self.k.kernel_dir, None if self.is_sia else self._dir)

    @property
    def todo_file(self) -> Path:
        return self._dir / "github-todo.json"

    @property
    def down_file(self) -> Path:
        """项目的队列现在看不了，记在这里（kernel/project_queues.py）。"""
        return self._dir / "down.json"

    # ---- 编号怎么写

    def ref(self, n: int) -> dict:
        """写进记录的编号：SIA 的 {"issue": n}，项目的 {"ref": "console#n"}。"""
        return {"issue": n} if self.is_sia else {"ref": f"{self.name}#{n}"}

    def number(self, record: dict) -> int:
        """ref() 写下的，读回编号。"""
        return record["issue"] if self.is_sia else int(record["ref"].rsplit("#", 1)[1])

    def issue(self, n: int) -> int | None:
        """只认 SIA 编号的地方用：项目的单是 None。"""
        return n if self.is_sia else None

    def show(self, n) -> str:
        """给人看的编号。"""
        return f"#{n}" if self.is_sia else f"{self.name}#{n}"

    def project_of(self, labels) -> str | None:
        """这张桌子上的单属于哪个项目：SIA 的看标签，项目的就是它自己。"""
        from kernel import projects
        return projects.label_of(labels) if self.is_sia else self.name

    # ---- 项目仓库必须是私有的；SIA 的仓库公开要内核配置里写明（ADR-0036）

    def why_not_writable(self) -> str:
        """现在不能往这个仓库的单上写东西的原因；能写是空串。
        SIA's own repo may be public, but only when the Kernel config says so (github.public: true): what the Kernel
        writes there is then published, and only trusted accounts' issues and comments count (github_channel)."""
        key = (str(self.k.kernel_dir), self.name, self.repo)
        at, why = _private.get(key, (0.0, ""))
        if at and time.monotonic() - at < PRIVATE_FOR_SECONDS:
            return why
        where = "SIA 的仓库" if self.is_sia else self.repo
        try:
            private = self.gh.visibility()["private"]
        except (ConfigError, KeyError, ValueError) as e:
            return f"查不出 {where} 是不是私有仓库（{str(e)[:150]}），先不往它的单上写"  # 不记下：下次再查
        if private or (self.is_sia and _declared_public(self.k)):
            why = ""
        elif self.is_sia:
            why = ("SIA 的仓库现在是公开的，内核配置里却没有写 github.public: true：内核写的理由、答复等于对外发布，"
                   "所以先不批准新的单。确实要公开，就在内核配置的 github 里加 \"public\": true（ADR-0036）")
        else:
            why = f"{self.repo} 是公开仓库：内核写的理由、答复等于对外发布，所以不往它的单上写"
        _private[key] = (time.monotonic(), why)
        return why


def _declared_public(k) -> bool:
    gh = k.config.raw().get("github")
    return isinstance(gh, dict) and gh.get("public") is True


_visible: dict[tuple[str, str], tuple[float, bool]] = {}


def keychain_exposed(k) -> str:
    """Why no Run may start now (config.startable): its agents would read the keychain, and so hold the owner's whole
    GitHub login (ADR-0010), while SIA's own repo is public or declared public (github.public), where anyone can put
    text in front of SIA (ADR-0036). "" when that is not so. While GitHub does not answer only the declaration
    counts, so an outage does not stop work (ADR-0021); github.public is part of making the repo public."""
    if not k.keychain:
        return ""
    gh = k.config.raw().get("github")
    if not isinstance(gh, dict) or gh.get("kind") == "local":
        return ""  # no GitHub at all, or the local queue: nothing is public
    if _declared_public(k):
        where = "内核配置写了 github.public: true"
    else:
        key = (str(k.kernel_dir), str(gh.get("repo") or ""))
        at, private = _visible.get(key, (0.0, False))
        if not at or time.monotonic() - at >= PRIVATE_FOR_SECONDS:
            try:
                private = sia(k).gh.visibility()["private"] is True
            except (ConfigError, KeyError, ValueError):
                return ""  # not declared public (above), and GitHub does not say: work goes on, as in any outage
            _visible[key] = (time.monotonic(), private)
        if private:
            return ""
        where = "SIA 的仓库是公开的"
    return _exposed(k, where)


def _exposed(k, where: str) -> str:
    return (f"SIA 没有开始：{where}，而实例现在读得到钥匙串，也就持有你整个 GitHub 登录（ADR-0010）。"
            "仓库公开时谁都能往 SIA 眼前放文字，这样太危险（ADR-0036）。" + login_check.keychain_fix(k))


class _PrivateOnly:
    """项目仓库的通道：往单上写之前先确认仓库是私有的。"""

    WRITES = ("create_issue", "edit_body", "add_label", "remove_label", "comment", "close", "create_label")

    def __init__(self, inner, desk: Desk) -> None:
        self.inner, self.desk = inner, desk

    def __getattr__(self, name):
        attr = getattr(self.inner, name)
        if name not in self.WRITES:
            return attr

        def write(*args, **kwargs):
            why = self.desk.why_not_writable()
            if why:
                raise NotPrivate(why + "。")
            return attr(*args, **kwargs)
        return write


# ====================================================================== 拿桌子

def sia(k) -> Desk:
    """SIA 自己的桌子。"""
    return Desk(k)


def own_queues(k) -> list[Desk]:
    """有自己队列的项目（"queue": "own"），按名字。登记写错了就一张也没有。"""
    from kernel import projects
    return [Desk(k, name=p.name, repo=p.repo) for _, p in sorted(projects.registered(k).items()) if p.own_queue]


def every(k) -> list[Desk]:
    """全部桌子：SIA 在前，项目按名字。"""
    return [sia(k), *own_queues(k)]


def for_dispatch(k, name: str, repo: str) -> Desk:
    """派活进程看单用：连不上不反复重试，免得一个项目仓库拖住整个派活（过一会儿会再看）。"""
    return Desk(k, name=name, repo=repo, retry=False)


# Not a valid project name (line_packages.NAME_RE), so the goal repository's test and local stores never share a
# project's folder.
GOAL = "_goal"


def goal(k, repo: str, retry: bool = True) -> Desk:
    """The owner's goal repository (ADR-0024, picking.goal_repo). Only its channel is used: it holds the owner's
    goal and the picking Run's questions, not work items. Like a project's, it is written to only while private."""
    return Desk(k, name=GOAL, repo=repo, retry=retry)


def of_run(k, a: dict) -> Desk:
    """这次 Run 的工作项在哪张桌子上。按开工时记下的，之后改配置、删登记都不影响它收尾。"""
    order = a.get("order")
    return Desk(k, name=order["desk"], repo=order["repo"]) if order else sia(k)


TARGET = re.compile(r"(?:([a-z0-9][a-z0-9-]{0,39})[#:]|#)?([1-9][0-9]*)")


def parse(text: str) -> tuple[str, int]:
    """决定方写的编号：541 是 SIA 的，console#3（或 console:3）是项目的。没写队列名的永远是 SIA 的，不猜。"""
    m = TARGET.fullmatch(str(text))
    if not m:
        raise ValueError(text)
    return m.group(1) or SIA, int(m.group(2))


def named(k, name: str) -> Desk:
    if name == SIA:
        return sia(k)
    desk = next((d for d in own_queues(k) if d.name == name), None)
    if desk is None:
        raise ConfigError(f"没有叫 {name} 的队列：要先登记这个项目（`sia project add`），再用 `sia project queue {name} own` 打开。")
    return desk


# ====================================================================== 一次 Run 做的是哪张单

def order_of(a: dict) -> dict | None:
    """这次 Run 做的工作项（SIA 的在 item，项目自己队列的在 order）；没有是 None。"""
    return a.get("order") or a.get("item")


def where(a: dict) -> tuple[str, int] | None:
    """这次 Run 做的工作项：（桌子的名字, 编号）。两次 Run 做的是不是同一张，比这个，不比编号。"""
    if a.get("order"):
        return a["order"]["desk"], a["order"]["number"]
    return (SIA, a["item"]["number"]) if a.get("item") else None


def show(a: dict) -> str:
    """给人看：这次 Run 做的是哪张单；没有是空串。"""
    at = where(a)
    return Desk(None, name=at[0]).show(at[1]) if at else ""


def on(desk: Desk, attempts) -> set[int]:
    """这些 Run 里，做这张桌子上的单的：各自的编号。"""
    return {at[1] for at in map(where, attempts) if at and at[0] == desk.name}


OLD_KERNEL = "这次 Run 的单在 {} 仓库，要用 ADR-0027 之后的 Kernel 接着做"
# The English form (ADR-0038). A Kernel from before ADR-0038 knows only the Chinese one and would fail a Run that
# carries this, so it is read from now on and written only once no such Kernel is left to roll back to.
OLD_KERNEL_EN = "This Run's Order is in the {} repository. Carry it on with a Kernel from ADR-0027 or later"


def old_kernel_mark(a: dict) -> str:
    """写在 Run 的 project_refused 里：旧 Kernel 看到它就不接着做（它认不得 order，会当成没有工作项）。新的认得，不当拒绝。"""
    return OLD_KERNEL.format(a["order"]["desk"])


def is_old_kernel_mark(a: dict, refused) -> bool:
    """Whether `refused` is only that mark, in either language: not a refusal for this Kernel."""
    return bool(a.get("order")) and refused in (old_kernel_mark(a), OLD_KERNEL_EN.format(a["order"]["desk"]))


def tag(a: dict, data):
    """要存进 Run 状态、交付记录的一份数据：项目 Run 的编号换成 ref 的写法。SIA 的原样。"""
    if not a.get("order") or not isinstance(data, dict):
        return data
    name, out = a["order"]["desk"], {}
    for key, v in data.items():
        if key == "issues" and isinstance(v, dict):
            out["refs"] = {x: f"{name}#{n}" for x, n in v.items()}
        elif key in _TAGGED and isinstance(v, int):
            out[_TAGGED[key]] = f"{name}#{v}"
        else:
            out[key] = v
    return out


def untag(a: dict, data):
    """tag 的反面：交给编排方案、或拿回来重做时，编号又是数字。"""
    if not a.get("order") or not isinstance(data, dict):
        return data
    back, out = {v: key for key, v in _TAGGED.items()}, {}
    for key, v in data.items():
        if key == "refs" and isinstance(v, dict):
            out["issues"] = {x: int(str(n).rsplit("#", 1)[1]) for x, n in v.items()}
        elif key in back:
            out[back[key]] = int(str(v).rsplit("#", 1)[1])
        else:
            out[key] = v
    return out


# ====================================================================== 批准与锁定（内核存储）


KEEP = object()  # Items.lock 的 project 没给：沿用上一次锁定记下的


class Items:
    """kernel/state/items.json：{编号: {"approved": bool, "lock": {...} | None}}。只有内核写。"""

    def __init__(self, kernel_dir: Path, where: Path | None = None) -> None:
        where = where or kernel_dir / "state"  # 项目自己的队列另放一处（ADR-0027）
        self.file = where / "items.json"
        self.lock_file = where / "items.lock"  # 几次尝试同时进行时，各自的总控都可能改它

    def load(self) -> dict:
        return json.loads(self.file.read_text()) if self.file.exists() else {}

    def _write(self, data: dict) -> None:
        self.file.parent.mkdir(parents=True, exist_ok=True)
        filelock.replace_text(self.file, json.dumps(data, ensure_ascii=False, indent=1))

    def get(self, n: int) -> dict:
        return self.load().get(str(n), {"approved": False, "lock": None})

    def lock(self, n: int, title: str, body: str, reason: str, project=KEEP) -> int:
        with filelock.hold(self.lock_file):
            return self._lock(n, title, body, reason, project)

    def _lock(self, n: int, title: str, body: str, reason: str, project=KEEP) -> int:
        """project：批准时给（项目名，或 None 表示 SIA 自改）；不给（KEEP）就沿用上一次锁定记下的（改正文重新锁定不改归属）。"""
        data = self.load()
        item = data.setdefault(str(n), {"approved": False, "lock": None})
        before = item["lock"] or {}
        if project is KEEP:
            project = before.get("project", KEEP)
        version = (item["lock"] or {}).get("version", 0) + 1
        history = (item["lock"] or {}).get("history", [])
        item["lock"] = {"version": version, "title": title, "body": body, "locked_at": now(),
                        "history": history + [{"version": version, "reason": reason, "at": now()}]}
        if project is not KEEP:  # 属于哪个项目（ADR-0025）：null 是 SIA 自改；没有这个键的锁定一律当 SIA 自改
            item["lock"]["project"] = project
        self._write(data)
        return version

    def set_approved(self, n: int, approved: bool) -> None:
        with filelock.hold(self.lock_file):
            data = self.load()
            data.setdefault(str(n), {"approved": False, "lock": None})["approved"] = approved
            self._write(data)

    def set_source(self, n: int, attempt_id: str) -> None:
        """记下这个工作项是哪次 Run 提出的（#100）：那次 Run 结束前不派它。"""
        with filelock.hold(self.lock_file):
            data = self.load()
            data.setdefault(str(n), {"approved": False, "lock": None})["source"] = attempt_id
            self._write(data)


NOTE_SECTION = "## 决定方批准时的说明"
NOTE_SECTION_EN = "## Note from the approval"  # read from now on, written later (ADR-0038)


def with_note(body: str, note: str, by: str = "决定方") -> str:
    """把批准时的说明原样接在正文末尾一节里。说明为空、或这段已经在（重做时）就原样返回。"""
    note = (note or "").strip()
    if not note:
        return body
    section = f"{NOTE_SECTION}\n\n{note}\n\n（{by}批准这张单时写的；收窄范围、补充事实都以这一节为准。）"
    if section in body or f"{NOTE_SECTION_EN}\n\n{note}\n\n" in body:
        return body
    return f"{body.rstrip()}\n\n{section}"


class ItemChanged(ConfigError):
    """批准的人看到的那一份，和 GitHub 上此刻的不一样了：不锁定。"""


def wrong_queue(desk: Desk, issue: dict | None) -> str:
    """SIA 仓库里指向一个有自己队列的项目的单：不再批准，说明该提到哪。"""
    name = label_of_project((issue or {}).get("labels")) if desk.is_sia else None
    other = next((d for d in own_queues(desk.k) if d.name == name), None) if name else None
    return f"它属于项目 {name}，这个项目的单现在提在 {other.repo}，请在那边建一张再批准" if other else ""


def label_of_project(labels) -> str | None:
    from kernel import projects
    return projects.label_of(labels)


def project_problem(k, item: dict) -> str:
    from kernel import projects
    return projects.not_dispatchable(k, item)


def lock_problem(desk: Desk, n: int) -> str:
    """动手方开工前的核对：返回不能开工的原因（大白话），没问题返回空串。"""
    gh = desk.gh
    item = desk.items.get(n)
    lock = item.get("lock")
    if not item.get("approved") or not lock:
        return f"任务单 {desk.show(n)} 还没有经决定方批准并锁定，动手方不开工。"
    issue = gh.get_issue(n)
    if issue is None or issue["body"] != lock["body"] or issue["title"] != lock["title"]:
        return (f"任务单 {desk.show(n)} 在锁定之后被改过，但没有附理由、也没有经决定方重新批准；"
                "动手方不开工，这一项按失败收尾。")
    return ""


# ====================================================================== 收尾时没做成的 GitHub 写操作：待补做清单（ADR-0021）


def todo_list(desk: Desk) -> list[dict]:
    try:
        data = json.loads(desk.todo_file.read_text())
    except (OSError, ValueError):
        return []
    return data if isinstance(data, list) else []


def put(desk: Desk, attempt: str | None, op: str, n: int, **what) -> None:
    """往一张单上留言（body）或打标签（label）；项目仓库这会儿不许写，就记进待补做清单。"""
    try:
        desk.gh.comment(n, what["body"]) if op == "comment" else desk.gh.add_label(n, what["label"])
    except NotPrivate as e:
        todo_add(desk, {"op": op, **desk.ref(n), **what, "attempt": attempt}, e)


def close(desk: Desk, n: int, comment: str, attempt: str | None, not_planned: bool = False) -> None:
    """Close issue n with comment. A close that fails raises ConfigError. One that goes through while the comment
    after it does not is done: the comment goes on the to-do list, and catch_up leaves it later."""
    try:
        desk.gh.close(n, comment, not_planned)
    except CommentLost as e:
        todo_add(desk, {"op": "comment", **desk.ref(n), "attempt": attempt, "body": comment, "after_close": True}, e)


def todo_add(desk: Desk, entry: dict, error: Exception) -> None:
    with filelock.rewriting(desk.todo_file, lambda: todo_list(desk)) as todo:
        todo.append({**entry, "error": brief(str(error), 300)})
    desk.k.record.event("github_todo_added", entry.get("attempt"), **{x: y for x, y in entry.items() if x != "attempt"})


def catch_up(desk: Desk) -> int:
    """把待补做清单里的 GitHub 写操作再做一遍，做成的拿掉。返回还剩几件。派活进程每一轮调用。"""
    if not todo_list(desk):
        return 0
    with filelock.rewriting(desk.todo_file, lambda: todo_list(desk)) as todo:
        left = []
        for t in todo:
            n = desk.number(t)
            try:
                gh = desk.gh
                issue = gh.get_issue(n)
                if t["op"] == "close" and issue and issue["state"] != "closed":
                    body = f"SIA 完成了这一项（{t.get('attempt')}），补关。"
                    try:
                        gh.close(n, body)
                    except CommentLost as e:  # closed now: only the comment is left to leave
                        left.append({**t, "op": "comment", "body": body, "after_close": True,
                                     "error": brief(str(e), 300)})
                        continue
                elif t["op"] == "add_label" and issue and t["label"] not in issue["labels"]:
                    gh.add_label(n, t["label"])
                elif t["op"] == "comment" and issue:
                    # a closing comment says "closed": someone has reopened the issue since, so it is no longer true
                    if not (t.get("after_close") and issue["state"] != "closed"):
                        gh.comment(n, t["body"])
            except ConfigError as e:
                left.append({**t, "error": brief(str(e), 300)})
                continue
            desk.k.record.event("github_todo_done", t.get("attempt"), op=t["op"], **desk.ref(n))
        todo[:] = left
    return len(left)


def todo_text(desk: Desk) -> str:
    left = todo_list(desk)
    if not left:
        return ""
    plain = {"close": "关单", "comment": "留言"}
    what = "、".join(f"{desk.show(desk.number(t))} {plain.get(t['op']) or '加标签 ' + t.get('label', '')}" for t in left)
    return f"{'' if desk.is_sia else desk.repo + '：'}GitHub 上还有 {len(left)} 件收尾没补成（{what}），SIA 会自己接着补。"
