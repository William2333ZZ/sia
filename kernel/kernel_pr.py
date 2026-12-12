"""The Kernel Line on GitHub (protected Kernel, ADR-0023).

When publishing is configured, the frozen candidate is pushed to its `kernel/<Run>` branch and a pull request is
opened against the base branch; after the checks pass it is merged, and a rejected candidate's pull request is
closed.
"""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path

from kernel import kernel_approval, kernel_gate, kernel_line, publish
from kernel.limits import ConfigError
from kernel.records import brief


def _title(a: dict) -> str:
    """工作项的标题（别人写的）放进 PR 标题、提交说明之前：洗掉控制字符和标记，限长。"""
    return brief(kernel_line.clean(a.get("request") or "", False), 60)


def _read_all(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8").strip()
    except (OSError, UnicodeDecodeError):
        return ""


# ====================================================================== GitHub：kernel/<Run> 分支、对 master 的 PR

def _publishing(k, st: kernel_gate.Settings) -> bool:
    return st.publish and publish.settings(k.config.raw()) is not None


def _changed(base: Path, cand: Path) -> list[str]:
    old, new = kernel_line.files(base), kernel_line.files(cand)
    # 把关不许删文件，所以只有改的和新加的。Kernel 存储自己写的那张标签不是仓库里的文件。
    return sorted(r for r in new if old.get(r) != new[r] and r != kernel_approval.KERNEL_META)


def _push_branch(k, a: dict, st: kernel_gate.Settings, base: Path, cand: Path, gh) -> str:
    """在 base_branch 的头上加一个提交（只带这次改的文件），推到 kernel/<Run>。返回提交号；
    base_branch 上这些文件已经全是候选的内容时（上次合并成了、没来得及记下）什么都不推，返回空串。

    base_branch 上这些文件必须和正在运行的 Kernel 里的一样（新加的文件必须还不存在），否则不推：
    那说明 master 和正在运行的 Kernel 已经不是一回事，合进去会盖掉别人的改动。"""
    repo = kernel_gate.state_dir(k) / "git"
    publish._init_repo(repo)
    url, auth = gh.git_remote()

    def git(*args: str, **kw) -> str:
        return publish._git(repo, *auth, *args, **kw)

    if not git("ls-remote", url, f"refs/heads/{st.base_branch}").strip():
        raise ConfigError(f"GitHub 上没有 {st.base_branch} 分支")
    git("fetch", "-q", "--no-tags", url, f"+refs/heads/{st.base_branch}:refs/remotes/origin/{st.base_branch}")
    head = git("rev-parse", f"refs/remotes/origin/{st.base_branch}").strip()
    listed = {}
    for entry in git("ls-tree", "-r", "-z", head).split("\0"):
        if entry:
            meta, rel = entry.split("\t", 1)
            listed[rel] = meta.split()[2]
    changed = _changed(base, cand)
    # --no-filters：按文件的原样算，不经 .gitattributes 里的换行、过滤器（那些会让算出来的和文件里的不是一回事）。
    blobs = {rel: git("hash-object", "--no-filters", "-w", "--", str(cand / rel)).strip() for rel in changed}
    if changed and all(listed.get(rel) == blobs[rel] for rel in changed):
        return ""
    with tempfile.TemporaryDirectory() as tmp:
        index = Path(tmp) / "index"
        git("read-tree", head, index=index)
        for rel in changed:
            was = git("hash-object", "--no-filters", "--", str(base / rel)).strip() if (base / rel).is_file() else None
            if listed.get(rel) not in (was, blobs[rel]):
                raise ConfigError(f"{st.base_branch} 上的 {rel} 和正在运行的 Kernel 里的不一样"
                                  f"（{st.base_branch} 和正在运行的 Kernel 不是同一份），所以不往上合")
            blob = blobs[rel]
            mode = "100755" if os.access(cand / rel, os.X_OK) else "100644"
            git("update-index", "--add", "--cacheinfo", f"{mode},{blob},{rel}", index=index)
        tree = git("write-tree", index=index).strip()
    message = (f"Kernel Line：{_title(a)}（{a['id']}）\n\n改动的文件：" + "、".join(changed)
               + f"\n候选指纹：{a['kernel_line']['fingerprint']}\n")
    sha = git("commit-tree", tree, "-p", head, stdin=message).strip()
    git("push", "-q", "--force", url, f"{sha}:refs/heads/{st.branch_prefix}{a['id']}")
    return sha


def _open_pr(k, a: dict, st: kernel_gate.Settings, base: Path, cand: Path, summary: str) -> None:
    if not _publishing(k, st):
        return
    from kernel import desks
    gh = desks.sia(k).gh
    line = a["kernel_line"]
    head = _push_branch(k, a, st, base, cand, gh)
    if not head:
        return  # base_branch 上已经是候选的内容：没有可开的 PR
    line["head"] = head
    branch = f"{st.branch_prefix}{a['id']}"
    number = gh.find_pr(branch)
    title = f"Kernel Line：{_title(a)}（{a['id']}）"
    if number is None or (gh.get_pr(number) or {}).get("state") != "open":
        number = gh.open_pr(title, summary, branch, st.base_branch)
    else:
        gh.edit_pr(number, title, summary)
    line["pr"] = number
    k.runs.save(a)
    k.record.event("kernel_pr_opened", a["id"], pr=number, branch=branch)


def _pending_summary(k, a: dict) -> str:
    try:
        return json.loads(_read_all(kernel_gate.state_dir(k) / "pending" / f"{a['id']}.json"))["summary"]
    except (ValueError, KeyError, TypeError):
        return "见批准记录"


def _merge_pr(k, a: dict, st: kernel_gate.Settings, base: Path, cand: Path, note: str) -> None:
    if not _publishing(k, st):
        return
    from kernel import desks
    gh = desks.sia(k).gh
    line = a["kernel_line"]
    if line.get("merged"):
        return
    if not line.get("pr"):
        _open_pr(k, a, st, base, cand, _pending_summary(k, a))
    if not line.get("pr"):
        line["merged"] = True  # 连 PR 都不用开：base_branch 上已经是候选的内容
        k.runs.save(a)
        return
    head = _push_branch(k, a, st, base, cand, gh)  # master 这期间可能动过：重新对着它的头做一次
    if not head:
        # 上一次合并已经成了，只是没来得及记下进程就没了：master 上的内容就是候选，算合并过，接着换上。
        line["merged"] = True
        k.runs.save(a)
        k.record.event("kernel_pr_merged", a["id"], pr=line.get("pr"), already=True)
        return
    line["head"] = head
    gh.merge_pr(line["pr"], line["head"], f"Kernel Line：{_title(a)}（{a['id']}）",
                f"批准：{note}\n候选指纹：{line['fingerprint']}" + "".join(f"\n{x}" for x in line.get("remote_notes") or []))
    line["merged"] = True
    k.runs.save(a)
    k.record.event("kernel_pr_merged", a["id"], pr=line["pr"])


def _close_pr(k, a: dict, why: str) -> None:
    line = a.get("kernel_line", {})
    if not line.get("pr") or line.get("merged"):
        return
    try:
        from kernel import desks
        desks.sia(k).gh.close_pr(line["pr"], f"没有换上：{why}")
    except (ConfigError, KeyError) as e:
        k.record.event("kernel_pr_failed", a["id"], error=brief(str(e), 300))
