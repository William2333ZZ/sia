"""Publish every Run to GitHub (protected Kernel, ADR-0018; locked Order #28).

SIA's own version store is the truth; the branches and PRs on GitHub are its public mirror. Instances get no push
rights, so the Kernel does all publishing:

- When a Run passes review and enters "queued to swap in", the Kernel pushes the candidate to the branch
  `<prefix><Run number>` and opens a PR against the main branch (sia-live by default). The PR body is the change
  note, naming the issue and which program the implementer and the reviewer each are. The reviewer's verdict, the
  candidate's own checks and the self-change check results are posted as comments.
- Swap in = the Kernel merges this PR into the main branch (a merge commit); the main branch's trees match the
  current versions one to one.
- Not swapped in: the Kernel closes the PR and says why. When the work is sent back to the implementer, the same PR
  is updated.
- `sia rollback`: a "roll back to version N" commit on the main branch, and a comment on the PR of the version that
  was rolled back.

Every tree on the main branch and on PR branches = the files on the Kernel's list (taken from the running Kernel's
code) + the version's file tree (ADR-0014). Kernel paths in a version tree are never published: publishing never
overwrites Kernel paths. When the Kernel files differ from those on the main branch (the Kernel was upgraded), a
separate "align Kernel files" commit goes on the main branch first, so the PR holds only this Run's changes.
master (the source of the Kernel and the seed, kept outside SIA) is never written by publishing; it is only the
starting point when the main branch is first made.

GitHub being unreachable does not hold up work or version swaps. What to publish is queued in order in
kernel/state/publish/outbox.json, and the file tree of that moment is first saved in the Kernel's own git
repository (kernel/state/publish/repo.git, on this machine only, no network). It is sent in order when GitHub can
be reached; otherwise it stays and is sent later (whenever something new is to be published, a new Run starts,
serve takes its timed look, and on `sia publish`).

Config (in the Kernel config's "github"): "publish": {"branch": "sia-live", "prefix": "sia/"} (these two values when
not written); "publish": false is no publishing. The main branch cannot be master.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path

from kernel import desks, filelock, github_channel, launcher, ownership, supply
from kernel.limits import ConfigError
from kernel.records import brief, given_pull_request

DEFAULT_BRANCH = "sia-live"
DEFAULT_PREFIX = "sia/"
RETRY_SECONDS = 300  # no automatic retry this long after a failed publish (mostly no connection); not for `sia publish`
GIT_TIMEOUT_SECONDS = 120
COMMENT_LIMIT = 60000  # GitHub's comment limit is 65536 characters; keep some margin
SWAPPED_IN = ("install", "live")  # what is published of a new version: by the Run's PR, or straight to the main branch

BRANCH_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]*$")


class Settings:
    def __init__(self, branch: str, prefix: str) -> None:
        self.branch, self.prefix = branch, prefix


def settings(raw: dict) -> Settings | None:
    """The publish settings in the Kernel config; None when there is no GitHub channel or "publish": false is
    written. A wrong setting raises ConfigError."""
    gh = raw.get("github") if isinstance(raw, dict) else None
    if not isinstance(gh, dict) or gh.get("kind") not in ("fake", "gh", "local"):
        return None
    pub = gh.get("publish", {})
    if pub is False:
        return None
    if not isinstance(pub, dict):
        raise ConfigError("The GitHub \"publish\" setting in the Kernel config must be {\"branch\": \"sia-live\", "
                          "\"prefix\": \"sia/\"}, or false (no publishing).")
    branch, prefix = pub.get("branch", DEFAULT_BRANCH), pub.get("prefix", DEFAULT_PREFIX)
    for value in (branch, prefix):
        if not isinstance(value, str) or not BRANCH_NAME.match(value) or ".." in value:
            raise ConfigError(f"The publish branch name {value!r} in the Kernel config cannot be used: only letters, "
                              "digits and . _ / - are allowed.")
    if branch in ("master", "main"):
        raise ConfigError(f"The publish main branch in the Kernel config cannot be {branch}: that is the source of "
                          "the Kernel and the seed; publishing only writes a separate branch (for example sia-live).")
    if branch.startswith(prefix):
        raise ConfigError(f"The publish main branch {branch} in the Kernel config cannot start with the Run branch "
                          f"prefix {prefix}.")
    return Settings(branch, prefix)


# ====================================================================== Record what to publish (no network)


def candidate(k, a: dict, why: str, reworked: bool = False) -> None:
    """The candidate (versions/candidates/<Run>/tree) goes to this Run's PR: when it first enters the queue to swap
    in, after it is reworked (reworked), and after it is merged onto a new current version. why goes into a PR
    comment."""
    from kernel import version_flow
    tree = version_flow.store(k).candidates / a["id"] / "tree"
    first = not a.get("published")
    op = {"op": "candidate", "attempt": a["id"], "title": _title(a), "body": _body(k, a), "why": why}
    if _enqueue(k, a, op, tree):
        a["published"] = True
        if first or reworked:
            review = _review_report(a)
            if review:
                note(k, a, review)


def note(k, a: dict, text: str) -> None:
    """Post a comment on this Run's PR (the reviewer's verdict, check results, notes on sending back). A Run that was
    never published gets none."""
    if a.get("published"):
        _enqueue(k, a, {"op": "comment", "attempt": a["id"], "body": text[:COMMENT_LIMIT]})


def installed(k, a: dict, number: int, send: bool = True) -> None:
    """Version number was swapped in: update the PR to this version's file tree, then merge it. send=False while
    holding the version-swap lock; flush after leaving the lock, so a slow GitHub does not hold up other Runs'
    swaps."""
    from kernel import version_flow
    subject = f"Version {number}: {brief(a.get('change_note') or a['request'], 60)}"
    body = f"The SIA Kernel swapped in version {number} (Run {a['number']}, {a['id']})."
    if not a.get("published"):
        # A Run queued before publishing started (for example one being checked during a Kernel upgrade) has no PR:
        # the main branch still follows the current version.
        body += " Publishing had not started when this Run was queued, so it has no PR."
    _enqueue(k, a, {"op": "install" if a.get("published") else "live", "attempt": a["id"], "version": number,
                    "subject": subject, "body": body}, version_flow.store(k).tree(number), send=send)


def came_with_the_kernel(k, number: int, tree: Path) -> None:
    """Version number is no Run's, so it has no PR. The main branch follows it too, once there is one. Flush after leaving
    the version-swap lock."""
    p = _Paths(k)
    if _load(p.ledger, {}).get("started") or _load(p.outbox, []):
        _enqueue(k, None, {"op": "live", "version": number, "subject": f"Version {number}: it came with another Kernel",
                           "body": "Nobody had changed SIA's own part in this home, so it follows the Kernel."}, tree, send=False)


def closed(k, a: dict, reason: str) -> None:
    """This Run was not swapped in (refused, abandoned, or its changes are already all in the current version):
    close the PR and say why."""
    if a.get("published") and not a.get("pr_closed"):
        # True once it is queued and no sooner: a command that is cut off before that asks for it again
        a["pr_closed"] = _enqueue(k, a, {"op": "close", "attempt": a["id"], "reason": reason[:COMMENT_LIMIT]}, send=False)
        flush(k)


def rolled_back(k, version_from: int, version_to: int) -> None:
    from kernel import version_flow
    _enqueue(k, None, {"op": "rollback", "from": version_from, "to": version_to},
             version_flow.store(k).tree(version_to), start=version_from)  # not published yet: from the version before


def _enqueue(k, a: dict | None, op: dict, tree: Path | None = None, start: int | None = None,
             send: bool = True) -> bool:
    """Queue it to be published, then (send) try to send once. No publishing error holds up this Run: an event is
    recorded and that is all.
    start: when publishing has not started yet, the version the main branch starts from (default: the current
    version)."""
    try:
        cfg = settings(k.config.raw())
        if cfg is None:
            return False
        p = _Paths(k)
        with filelock.rewriting(p.outbox, lambda: _load(p.outbox, []), indent=1) as outbox:
            ledger = _load(p.ledger, {})
            if op["op"] in SWAPPED_IN and (str(op["version"]) in ledger.get("versions", {}) or any(
                    o["op"] in SWAPPED_IN and o["version"] == op["version"] for o in outbox)):
                return True  # queued before its Run's process was killed, and other versions may have come after it
            init_repo(p.repo)
            if tree is not None:
                op["tree"] = _snapshot(p.repo, tree, _version_files(tree))
            if not ledger.get("started") and not any(o["op"] == "start" for o in outbox):
                from kernel import version_flow
                st = version_flow.store(k)
                current = start or st.current()
                outbox.append({"op": "start", "version": current,
                               "tree": _snapshot(p.repo, st.tree(current), _version_files(st.tree(current)))})
            outbox.append(op)
    except Exception as e:  # noqa: BLE001 -- publishing is a mirror; an error must not hold up work or version swaps
        k.record.event("publish_error", a["id"] if a else None, op=op.get("op"), error=brief(str(e), 300))
        return False
    if send:
        flush(k)
    return True


# ====================================================================== Send it (network)


def flush(k, force: bool = False) -> str:
    """Send the queued publishes in order; returns plain words (how many were sent, how many are left, why it
    stopped). Does not wait when another process is sending; no automatic retry within RETRY_SECONDS of the last
    failure (force is not bound by that)."""
    try:
        cfg = settings(k.config.raw())
    except ConfigError as e:
        return str(e)
    if cfg is None:
        return "Nothing was published to GitHub: the Kernel config has no GitHub channel, or says not to publish."
    p = _Paths(k)
    if not _load(p.outbox, []):
        return _left_text(p, {})  # nothing to send: no network
    with _try_hold(p.root / "flush.lock") as mine:
        if not mine:
            return "Another SIA process is publishing; not sending twice."
        ledger = _load(p.ledger, {})
        if not force and time.time() < ledger.get("retry_after", 0):
            return _left_text(p, ledger)
        sent, pub = 0, None
        try:
            pub = _Publisher(k, cfg, p, ledger)
            while True:
                with filelock.hold(p.outbox.with_suffix(".lock")):
                    outbox = _load(p.outbox, [])
                if not outbox:
                    break
                op = outbox[0]
                pub.do(op)
                sent += 1
                k.record.event("published", op.get("attempt"), op=op["op"],
                               pr=pub.ledger.get("prs", {}).get(op.get("attempt") or "", {}).get("pr"))
                ledger = pub.ledger
                ledger.pop("last_error", None)
                ledger.pop("retry_after", None)
                _save(p.ledger, ledger)  # record what was done (e.g. publishing started), then dequeue
                with filelock.rewriting(p.outbox, lambda: _load(p.outbox, []), indent=1) as outbox:
                    if outbox and outbox[0] == op:
                        outbox.pop(0)
        except Exception as e:  # noqa: BLE001 -- no connection, a gh error: keep it and send it later
            ledger = pub.ledger if pub else _load(p.ledger, {})  # half-done work too (e.g. an opened PR number)
            ledger.update(last_error=brief(str(e), 300), retry_after=time.time() + RETRY_SECONDS)
            _save(p.ledger, ledger)
            k.record.event("publish_pending", None, error=brief(str(e), 300))
        text = _left_text(p, _load(p.ledger, {}))
        return (f"Sent {sent} to GitHub. " if sent else "") + text


def pending_text(k) -> str:
    """One line for `sia status`: says so when something is not sent yet; an empty string when all is sent."""
    try:
        if settings(k.config.raw()) is None:
            return ""
    except ConfigError as e:
        return f"Nothing was published to GitHub: {e}"
    p = _Paths(k)
    left = len(_load(p.outbox, []))
    return _left_text(p, _load(p.ledger, {})) if left else ""


def _left_text(p, ledger: dict) -> str:
    left = len(_load(p.outbox, []))
    if not left:
        return "Everything to publish to GitHub has been sent."
    why = f"The last send failed: {ledger['last_error']} " if ledger.get("last_error") else ""
    return (f"{left} not yet published to GitHub (the PRs on GitHub are a public mirror; they do not affect work or "
            f"version swaps). {why}They are sent by themselves when GitHub can be reached, or right away with "
            "`sia publish`.")


class _Publisher:
    """One publish round: read the remote branches once at the start, then go by what it pushed itself (only the
    Kernel writes the main branch)."""

    def __init__(self, k, cfg: Settings, p, ledger: dict) -> None:
        self.k, self.cfg, self.p = k, cfg, p
        self.ledger = json.loads(json.dumps(ledger))
        init_repo(p.repo)
        self.gh = desks.sia(k).gh
        self.url, self.auth = self.gh.git_remote()
        self.kernel_tree = _snapshot(p.repo, ownership.KERNEL_SOURCE, _kernel_files())
        self.live = self._fetch(cfg.branch)

    # ---- git
    def _git(self, *args: str, stdin: str | None = None) -> str:
        return git(self.p.repo, *self.auth, *args, stdin=stdin)

    def _fetch(self, branch: str) -> str | None:
        """The head of remote branch branch (fetched here); None when there is no such branch."""
        heads = self._git("ls-remote", self.url, f"refs/heads/{branch}")
        if not heads.strip():
            return None
        self._git("fetch", "-q", "--no-tags", self.url, f"+refs/heads/{branch}:refs/remotes/origin/{branch}")
        return self._git("rev-parse", f"refs/remotes/origin/{branch}").strip()

    def _push(self, sha: str, branch: str) -> None:
        self._git("push", "-q", self.url, f"{sha}:refs/heads/{branch}")
        self._git("update-ref", f"refs/remotes/origin/{branch}", sha)

    def _commit(self, tree: str, parents: list[str], message: str) -> str:
        args = ["commit-tree", tree]
        for parent in parents:
            args += ["-p", parent]
        return self._git(*args, stdin=message).strip()

    def _tree_of(self, sha: str) -> str:
        return self._git("rev-parse", f"{sha}^{{tree}}").strip()

    def _full(self, version_tree: str) -> str:
        return _combine(self.p.repo, self.kernel_tree, version_tree)

    def _is_ancestor(self, a: str, b: str) -> bool:
        return subprocess.run(["git", "--git-dir", str(self.p.repo), "merge-base", "--is-ancestor", a, b]
                              ).returncode == 0

    def _set_live(self, version_tree: str, message: str) -> str:
        """Add a commit on the main branch so its tree = Kernel files + version_tree; none when it already is.
        Returns the branch head."""
        tree = self._full(version_tree)
        if self.live and self._tree_of(self.live) == tree:
            return self.live
        sha = self._commit(tree, [self.live] if self.live else [], message)
        self._push(sha, self.cfg.branch)
        self.live = sha
        return sha

    def _align_kernel(self) -> None:
        """The Kernel files on the main branch differ from the running Kernel (the Kernel was upgraded): commit them
        on their own, so the PR holds only the Run's changes."""
        if not self.live:
            return
        mutable = _combine(self.p.repo, _EMPTY_TREE, self._tree_of(self.live))
        self._set_live(mutable, "Align Kernel files to the running Kernel\n\nThe files on the Kernel's list come from "
                                "the code of the Kernel that runs SIA (ADR-0014); SIA's own part did not change.")

    # ---- Each kind of publish
    def do(self, op: dict) -> None:
        getattr(self, "_op_" + op["op"])(op)

    def _op_start(self, op: dict) -> None:
        if self.live is None:
            master = self._fetch("master")  # read only: the main branch's start; never written
            self.live = master
        self._set_live(op["tree"], f"Start publishing: SIA's current version {op['version']}\n\n"
                                   "This branch is the public mirror of SIA's current versions: each version is one "
                                   "merged PR. SIA's own version store is the truth.")
        self.ledger["started"] = True
        if op.get("version"):
            self.ledger.setdefault("versions", {})[str(op["version"])] = {"commit": self.live}

    def _pr(self, attempt: str) -> dict:
        return self.ledger.setdefault("prs", {}).setdefault(attempt, {})

    def _update_branch(self, attempt: str, version_tree: str, message: str) -> str:
        """Update the Run's branch to Kernel files + version_tree, and make the main branch's head its ancestor (so the
        PR merges, and the merged tree is this one). Only adds commits, never rewrites history. Returns the branch
        head."""
        self._align_kernel()
        branch = self.cfg.prefix + attempt
        head = self._fetch(branch)
        tree = self._full(version_tree)
        parents = [head] if head else []
        if self.live and not (head and self._is_ancestor(self.live, head)):
            parents.append(self.live)
        if head and len(parents) == 1 and self._tree_of(head) == tree:
            return head
        sha = self._commit(tree, parents, message)
        self._push(sha, branch)
        return sha

    def _open_pr(self, op: dict) -> dict:
        rec = self._pr(op["attempt"])
        branch = self.cfg.prefix + op["attempt"]
        if not rec.get("pr"):
            found = self.gh.find_pr(branch)  # a PR was opened last time but not recorded: use that one
            rec.update(pr=found or self.gh.open_pr(op["title"], op["body"], branch, self.cfg.branch),
                       branch=branch)
        return rec

    def _op_candidate(self, op: dict) -> None:
        self._align_kernel()
        if self.live is None:
            raise ConfigError(f"GitHub has no main branch {self.cfg.branch} yet")
        rec = self._pr(op["attempt"])
        self._update_branch(op["attempt"], op["tree"], f"{op['title']}\n\n{op['why']}")
        new = not rec.get("pr")
        rec = self._open_pr(op)
        if not new:
            self.gh.edit_pr(rec["pr"], op["title"], op["body"])
            self.gh.pr_comment(rec["pr"], f"The candidate was updated: {op['why']}")

    def _op_comment(self, op: dict) -> None:
        rec = self._pr(op["attempt"])
        if rec.get("pr"):
            self.gh.pr_comment(rec["pr"], op["body"])

    def _op_install(self, op: dict) -> None:
        rec = self._pr(op["attempt"])
        if not rec.get("pr"):
            return
        pr = self.gh.get_pr(rec["pr"])
        state = pr["state"] if pr else "missing"
        if state == "open":
            head = self._update_branch(op["attempt"], op["tree"], f"{op['subject']}\n\nThe final candidate before the swap.")
            self.gh.merge_pr(rec["pr"], head, op["subject"], op["body"])
            self.live = self._fetch(self.cfg.branch)
        elif state != "merged":  # PR closed or deleted on GitHub: the main branch still follows the current version
            self._align_kernel()
            self._set_live(op["tree"], f"{op['subject']}\n\n{op['body']} (PR #{rec['pr']} was closed on GitHub, so the "
                                       "Kernel committed to the main branch directly.)")
        else:
            self.live = self._fetch(self.cfg.branch)
        self.ledger.setdefault("versions", {})[str(op["version"])] = {"commit": self.live, "pr": rec["pr"]}
        rec["merged"] = True

    def _op_live(self, op: dict) -> None:
        self._align_kernel()
        self._set_live(op["tree"], f"{op['subject']}\n\n{op['body']}")
        self.ledger.setdefault("versions", {})[str(op["version"])] = {"commit": self.live}

    def _op_close(self, op: dict) -> None:
        rec = self._pr(op["attempt"])
        if not rec.get("pr"):
            return
        pr = self.gh.get_pr(rec["pr"])
        if pr and pr["state"] == "open":
            self.gh.close_pr(rec["pr"], f"Not swapped in; the Kernel closes this PR. Reason: {op['reason']}")
        rec["closed"] = True

    def _op_rollback(self, op: dict) -> None:
        self._align_kernel()
        self._set_live(op["tree"], f"Roll back to version {op['to']} (version {op['from']} was running)\n\n"
                                   f"The decision maker rolled back with `sia rollback {op['to']}`. Version {op['from']} "
                                   f"stays in SIA's version store; `sia rollback {op['from']}` switches back to it "
                                   "when needed.")
        versions = self.ledger.setdefault("versions", {})
        versions.setdefault(str(op["to"]), {})["rolled_back_to"] = self.live
        old = versions.get(str(op["from"]), {}).get("pr")
        if old:
            self.gh.pr_comment(old, f"Version {op['from']}, which this PR swapped in, was rolled back: the current "
                                    f"version is back to version {op['to']} (commit {self.live[:12]} on "
                                    f"{self.cfg.branch}).")


# ====================================================================== PR title and body


def _title(a: dict) -> str:
    title = a.get("pr_title") or (f"#{a['item']['number']} {a['item']['title']}" if a.get("item")
                                  else a["request"])
    return f"Run {a['number']}: {brief(title, 100)}"


def _body(k, a: dict) -> str:
    item = a.get("item")
    lines = [a.get("change_note") or "(no change note)", "", "---", "",
             "- Issue: " + (f"#{item['number']}" if item else f"none (the one-line request of `sia run`: {brief(a['request'], 200)})"),
             by_ai(a),
             f"- Run {a['number']} ({a['id']}), based on current version {a.get('first_base', a['base_version'])}",
             *given_pull_request(a),
             "- The SIA Kernel published this PR as the public mirror of SIA's version store (SIA's own version store "
             "is the truth). The Kernel merges it when the new version is swapped in, and closes it with the reason "
             "when it is not."]
    if a.get("pr_body"):
        lines += ["", FROM_IMPLEMENT, "", a["pr_body"]]
    return "\n".join(lines)[:COMMENT_LIMIT]


FROM_IMPLEMENT = "## Description from the Implement station"


def by_ai(a: dict) -> str:
    """The line of a PR's text that says what of it AI wrote, and with which programs."""
    names = a.get("programs") or {}
    implement, review = (supply.program(names[r]).plain if names.get(r) in supply.PROGRAMS else "a program not recorded"
                         for r in ("implementer", "reviewer"))
    return (f"- Written by AI: {implement} made the change at the Implement station; {review} reviewed it at the Review station "
            "and wrote the note above")


def _review_report(a: dict) -> str:
    """The verdict the reviewer wrote the last time it passed the work with code-review."""
    for h in reversed(a.get("history") or []):
        r = h.get("result")
        if h.get("role") == "reviewer" and h.get("skill") == "code-review" and isinstance(r, dict) \
                and r.get("verdict") == "pass":
            report = str(r.get("report") or "").strip()
            return "The Review station passed it (code-review)." + (f" Its report, written by AI:\n\n{report}" if report else "")
    return ""


# ====================================================================== The local git repository

_EMPTY_TREE = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"


class _Paths:
    def __init__(self, k) -> None:
        self.root = k.kernel_dir / "state" / "publish"
        self.repo = self.root / "repo.git"
        self.outbox = self.root / "outbox.json"
        self.ledger = self.root / "ledger.json"


def _load(path: Path, default):
    try:
        return json.loads(path.read_text())
    except (OSError, json.JSONDecodeError):
        return default


def _save(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    filelock.replace_text(path, json.dumps(data, ensure_ascii=False, indent=1))


@contextmanager
def _try_hold(lock_file: Path):
    """Hold lock_file alone; when someone else holds it, do not wait: yield False."""
    import fcntl
    lock_file.parent.mkdir(parents=True, exist_ok=True)
    with open(lock_file, "a") as f:
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            yield False
            return
        try:
            yield True
        finally:
            fcntl.flock(f, fcntl.LOCK_UN)


def git(repo: Path, *args: str, stdin: str | None = None, index: Path | None = None,
         work_tree: Path | None = None) -> str:
    env = {**launcher.outside_env(), **github_channel.IDENTITY, "GIT_TERMINAL_PROMPT": "0"}
    if index is not None:
        env["GIT_INDEX_FILE"] = str(index)
    cmd = ["git", "--git-dir", str(repo)] + (["--work-tree", str(work_tree)] if work_tree else []) + list(args)
    try:
        p = subprocess.run(cmd, input=stdin or "", capture_output=True, text=True, env=env,
                           timeout=GIT_TIMEOUT_SECONDS)
    except subprocess.TimeoutExpired:
        raise ConfigError(f"git {verb(args)} did not finish within {GIT_TIMEOUT_SECONDS} seconds (most likely GitHub "
                          "cannot be reached).") from None
    if p.returncode != 0:
        raise ConfigError(f"git {verb(args)} did not succeed: {p.stderr.strip()[-300:]}")
    return p.stdout


def verb(args) -> str:
    return next((a for a in args if not a.startswith(("-", "credential.", "core."))), "?")


def init_repo(repo: Path) -> None:
    filelock.drop_dead_git_locks(repo)
    if not (repo / "HEAD").exists():
        repo.mkdir(parents=True, exist_ok=True)
        git(repo, "init", "-q", "--bare")


def _snapshot(repo: Path, root: Path, files: list[str]) -> str:
    """Save files (relative paths) under root as one tree in repo; returns the tree id. On this machine only, no
    network."""
    with tempfile.TemporaryDirectory() as tmp:
        index = Path(tmp) / "index"
        if files:
            git(repo, "add", "-f", "--pathspec-from-file=-", "--pathspec-file-nul",
                 stdin="\0".join(files), index=index, work_tree=root)
            return git(repo, "write-tree", index=index).strip()
        return git(repo, "write-tree", index=index).strip()


def _combine(repo: Path, kernel_tree: str, version_tree: str) -> str:
    """One tree from the Kernel tree's entries that belong to the Kernel + the version tree's entries that do not."""
    entries = []
    for tree, kernel in ((kernel_tree, True), (version_tree, False)):
        out = git(repo, "ls-tree", "-r", "-z", "--full-tree", tree)
        for entry in filter(None, out.split("\0")):
            path = entry.split("\t", 1)[1]
            if ownership.is_kernel(path) == kernel:
                entries.append(entry)
    with tempfile.TemporaryDirectory() as tmp:
        index = Path(tmp) / "index"
        if entries:
            git(repo, "update-index", "-z", "--index-info", stdin="\0".join(entries) + "\0", index=index)
        return git(repo, "write-tree", index=index).strip()


def _version_files(tree: Path) -> list[str]:
    """The files of a version's (or candidate's) file tree to publish: not ownership.NOISE, not Kernel paths."""
    return [rel for rel in _walk(tree) if not ownership.is_kernel(rel)]


def _kernel_files() -> list[str]:
    """The files on the Kernel's list in the running Kernel's code. For a git checkout, the files git tracks, so no
    local clutter comes along."""
    root = ownership.KERNEL_SOURCE
    p = subprocess.run(["git", "-C", str(root), "ls-files", "-z"], capture_output=True, text=True)
    listed = [f for f in p.stdout.split("\0") if f] if p.returncode == 0 else list(_walk(root))
    return sorted(f for f in listed if ownership.is_kernel(f) and (root / f).is_file()
                  and not _noise(f))


def _walk(root: Path):
    for p in sorted(Path(root).rglob("*")):
        rel = p.relative_to(root).as_posix()
        if (p.is_file() or p.is_symlink()) and not _noise(rel):
            yield rel


def _noise(rel: str) -> bool:
    import fnmatch
    return any(fnmatch.fnmatch(part, pat) for part in rel.split("/") for pat in ownership.NOISE)
