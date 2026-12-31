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

from kernel import desks, kernel_approval, kernel_gate, kernel_line, kernel_summary, publish
from kernel.limits import ConfigError
from kernel.records import brief, given_pull_request


def _title(a: dict) -> str:
    """Before an Order's title (written by someone else) goes into a PR title or commit message: clean out control characters and markup, cap the length."""
    return brief(kernel_line.clean(a.get("request") or "", False), 60)


def _read_all(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8").strip()
    except (OSError, UnicodeDecodeError):
        return ""


# ====================================================================== GitHub: the kernel/<Run> branch, the PR to master

def _publishing(k, st: kernel_gate.Settings) -> bool:
    return st.publish and publish.settings(k.config.raw()) is not None


def _changed(base: Path, cand: Path) -> list[str]:
    old, new = kernel_line.files(base), kernel_line.files(cand)
    # The gate does not allow deleting files, so there are only changed and new files. The label the Kernel store writes is not a file in the repo.
    return sorted(r for r in new if old.get(r) != new[r] and r != kernel_approval.KERNEL_META)


def _push_branch(k, a: dict, st: kernel_gate.Settings, base: Path, cand: Path, gh) -> str:
    """Add a commit on top of base_branch (with only the files changed this time) and push it to kernel/<Run>. Returns the commit id.
    When these files on base_branch already hold the candidate's content (the last merge worked but was not recorded
    in time), push nothing and return an empty string.

    These files on base_branch must be the same as in the running Kernel (new files must not exist yet), or nothing is pushed:
    that means master and the running Kernel have parted, and merging would overwrite someone else's change."""
    repo = kernel_gate.state_dir(k) / "git"
    publish.init_repo(repo)
    url, auth = gh.git_remote()

    def git(*args: str, **kw) -> str:
        return publish.git(repo, *auth, *args, **kw)

    if not git("ls-remote", url, f"refs/heads/{st.base_branch}").strip():
        raise ConfigError(f"GitHub has no {st.base_branch} branch")
    git("fetch", "-q", "--no-tags", url, f"+refs/heads/{st.base_branch}:refs/remotes/origin/{st.base_branch}")
    head = git("rev-parse", f"refs/remotes/origin/{st.base_branch}").strip()
    listed = {}
    for entry in git("ls-tree", "-r", "-z", head).split("\0"):
        if entry:
            meta, rel = entry.split("\t", 1)
            listed[rel] = meta.split()[2]
    changed = _changed(base, cand)
    # --no-filters: hash the file as it is, not through .gitattributes newline handling or filters (those make the hash differ from the file).
    blobs = {rel: git("hash-object", "--no-filters", "-w", "--", str(cand / rel)).strip() for rel in changed}
    if changed and all(listed.get(rel) == blobs[rel] for rel in changed):
        return ""
    with tempfile.TemporaryDirectory() as tmp:
        index = Path(tmp) / "index"
        git("read-tree", head, index=index)
        for rel in changed:
            was = git("hash-object", "--no-filters", "--", str(base / rel)).strip() if (base / rel).is_file() else None
            if listed.get(rel) not in (was, blobs[rel]):
                raise ConfigError(f"{rel} on {st.base_branch} differs from the one in the running Kernel"
                                  f" ({st.base_branch} and the running Kernel are not the same copy), so nothing is merged into it")
            blob = blobs[rel]
            mode = "100755" if os.access(cand / rel, os.X_OK) else "100644"
            git("update-index", "--add", "--cacheinfo", f"{mode},{blob},{rel}", index=index)
        tree = git("write-tree", index=index).strip()
    message = (f"Kernel Line: {_title(a)} ({a['id']})\n\nChanged files: " + ", ".join(changed)
               + f"\nCandidate fingerprint: {a['kernel_line']['fingerprint']}\n")
    sha = git("commit-tree", tree, "-p", head, stdin=message).strip()
    git("push", "-q", "--force", url, f"{sha}:refs/heads/{st.branch_prefix}{a['id']}")
    return sha


def open_pr(k, a: dict, st: kernel_gate.Settings, base: Path, cand: Path, summary: str) -> None:
    if not _publishing(k, st):
        return
    gh = desks.sia(k).gh
    line = a["kernel_line"]
    head = _push_branch(k, a, st, base, cand, gh)
    if not head:
        return  # base_branch already holds the candidate's content: no PR to open
    line["head"] = head
    branch = f"{st.branch_prefix}{a['id']}"
    number = gh.find_pr(branch)
    title = f"Kernel Line: {_title(a)} ({a['id']})"
    body = "\n".join([kernel_summary.pr_body(summary, base, cand, run=a["id"], home=str(k.home)), *given_pull_request(a)])
    if number is None or (gh.get_pr(number) or {}).get("state") != "open":
        number = gh.open_pr(title, body, branch, st.base_branch)
    else:
        gh.edit_pr(number, title, body)
    line["pr"] = number
    k.runs.save(a)
    k.record.event("kernel_pr_opened", a["id"], pr=number, branch=branch)


def _pending_summary(k, a: dict) -> str:
    try:
        return json.loads(_read_all(kernel_gate.state_dir(k) / "pending" / f"{a['id']}.json"))["summary"]
    except (ValueError, KeyError, TypeError):
        return "see the approval record"


def merge_pr(k, a: dict, st: kernel_gate.Settings, base: Path, cand: Path, note: str) -> None:
    if not _publishing(k, st):
        return
    gh = desks.sia(k).gh
    line = a["kernel_line"]
    if line.get("merged"):
        return
    if not line.get("pr"):
        open_pr(k, a, st, base, cand, _pending_summary(k, a))
    if not line.get("pr"):
        line["merged"] = True  # not even a PR is needed: base_branch already holds the candidate's content
        k.runs.save(a)
        return
    head = _push_branch(k, a, st, base, cand, gh)  # master may have moved meanwhile: do it again against its head
    if not head:
        # The last merge worked, but the process was gone before it was recorded: master holds the candidate, so it counts as merged; go on to the swap.
        line["merged"] = True
        k.runs.save(a)
        k.record.event("kernel_pr_merged", a["id"], pr=line.get("pr"), already=True)
        return
    line["head"] = head
    gh.merge_pr(line["pr"], line["head"], f"Kernel Line: {_title(a)} ({a['id']})",
                f"Approval: {note}\nCandidate fingerprint: {line['fingerprint']}" + "".join(f"\n{x}" for x in line.get("remote_notes") or []))
    line["merged"] = True
    k.runs.save(a)
    k.record.event("kernel_pr_merged", a["id"], pr=line["pr"])


def merged(k, a: dict) -> bool:
    """Whether base_branch has this Run's change, also when its process was gone before it recorded that."""
    line = a["kernel_line"]
    return bool(line.get("merged") or
                line.get("pr") and (desks.sia(k).gh.get_pr(line["pr"]) or {}).get("state") == "merged")


def close_pr(k, a: dict, why: str) -> None:
    line = a.get("kernel_line", {})
    if not line.get("pr") or line.get("merged"):
        return
    try:
        desks.sia(k).gh.close_pr(line["pr"], f"Not swapped in: {why}")
    except (ConfigError, KeyError) as e:
        k.record.event("kernel_pr_failed", a["id"], error=brief(str(e), 300))
