"""The GitHub channel (protected Kernel): every GitHub operation SIA makes goes through here.

The Workflow (SIA's own part) and the Kernel part that holds its bottom lines (kernel/workflow_host.py) touch
issues, labels and PRs only through this interface. When it becomes the Kernel's narrow GitHub channel later
(ADR-0009, locked Order #19), only the implementation in this file changes; callers stay the same.

Three implementations:
- local: for a machine that does not connect to GitHub (ADR-0030). Orders and PRs live in one JSON file in the
  Kernel's storage, and the repository is a bare repository beside it. It is the same code as fake, without the
  test-only "make the next call fail", and it stops and says so when its storage is broken. Add Orders with
  `sia order add`;
- fake: a fake GitHub. Issues and PRs live in one JSON file in the Kernel's storage (kernel/state/fake-github.json),
  where SIA's agents and the Workflow cannot write. Tests and "no cost" rehearsals use it.
  The fake GitHub's git repository is fake-github.git (a bare repository) in the same folder; publish branches
  are pushed there.
- gh: the real GitHub (ADR-0010: the first version uses the gh that is logged in on this machine). The Kernel runs
  gh outside the sandbox, on the one repository the config names. Branches are pushed with git; the credentials
  come from gh's login (the Kernel does not read credentials).

Only the Kernel opens, edits, merges and closes PRs (it publishes each Run to GitHub, kernel/publish.py,
ADR-0018). A Workflow's "open a PR" request only records the title and description (kernel/order_ops.py).

Config (the Kernel config, config.json): "github": {"kind": "fake"} or {"kind": "gh", "repo": "owner/repo"}.
Without it, commands that need GitHub cannot run. The publish settings are written here too ("publish", see
kernel/publish.py).

Who counts (ADR-0036). GitHub data enters the Kernel only through this file, and only what a trusted account wrote
gets past it: an issue opened by anyone else is not there (get_issue is None, a listing leaves it out), a comment
by anyone else is dropped, and find_pr never names a pull request from a fork or by anyone else but the account that gh
is logged in as, which opens SIA's own. Trusted on a repo is the account that owns it plus github.trusted_authors in the
Kernel config, by the login GitHub reports, never by text. No login (a deleted account, a field gh left out) is not
trusted. The local queue has no other writer and no filter. Listings ask GitHub for each trusted login's issues alone,
so strangers' issues cannot crowd them out.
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

# As whom SIA commits: what it delivers to a project comes into the person's own folder with this name.
IDENTITY = {"GIT_AUTHOR_NAME": "SIA Kernel", "GIT_AUTHOR_EMAIL": "sia-kernel@localhost",
            "GIT_COMMITTER_NAME": "SIA Kernel", "GIT_COMMITTER_EMAIL": "sia-kernel@localhost"}


class CommentLost(ConfigError):
    """close() closed the issue, or close_pr() the pull request, then could not leave the comment after it. It is
    closed: the caller keeps the comment to leave later (desks.close does), it does not close again."""


class GitHubChannel(Protocol):
    def create_issue(self, title: str, body: str, labels: tuple[str, ...] = (),
                     blocked_by: tuple[int, ...] = ()) -> int: ...

    def get_issue(self, number: int) -> dict | None:
        """{"number", "title", "body", "labels", "state", "blocked_by", "comments"}; None when there is none.
        A closed one also has "closed_at" (ISO time) and "state_reason" ("completed": done / "not_planned": not
        going to be done); None when GitHub did not give them.
        "author" is the account that opened it; "comment_authors" pairs with "comments", the account of each comment.
        Only what trusted accounts wrote (trusted_view): None for an issue someone else opened."""

    def list_issues(self, state: str = "open") -> list[dict]:
        """state: "open" or "all" (closed ones too). The fake GitHub ignores state and always gives all; the
        caller picks by "state" itself.
        Issues someone untrusted opened are left out; see get_issue. An issue whose comments could not all be read
        carries "comments_incomplete": True. A list that may be cut off is a ConfigError, never a shorter list."""

    def list_finished(self, since: str) -> list[dict]:
        """The issues closed as completed on the day since (UTC, YYYY-MM-DD) or later, each only
        {"number", "title", "closed_at"}. Whose issues, and a list that may be cut off: as list_issues."""

    def read_file(self, path: str, ref: str) -> str | None:
        """The content of one file on branch ref of the repository; None when there is no such file."""

    def files(self, ref: str) -> list[str]:
        """The path of every file on branch ref of the repository."""

    def edit_body(self, number: int, body: str) -> None: ...

    def add_label(self, number: int, label: str) -> None: ...

    def remove_label(self, number: int, label: str) -> None: ...

    def comment(self, number: int, body: str) -> None: ...

    def close(self, number: int, comment: str, not_planned: bool = False) -> None:
        """Close the issue, then leave the comment: a close that fails leaves no comment, and a comment that fails
        after the close is a CommentLost. not_planned closes it as not planned instead of completed, so it never
        reads as done work."""

    def reopen(self, number: int) -> None:
        """Open a closed issue again."""

    def visibility(self) -> dict:
        """{"private": whether the repository is private, "issues": whether issues are turned on}."""

    def labels(self) -> list[str]:
        """The names of the labels the repo has."""

    def create_label(self, label: str) -> None:
        """Make a label in the repo (`sia project onboard`; the Kernel otherwise makes the ones it uses as it uses them)."""

    # ---- PR: called only by the Kernel's publishing (kernel/publish.py)
    def git_remote(self) -> tuple[str, tuple[str, ...]]:
        """(the git remote URL, the git -c settings to add when reaching it)."""

    def look_remote(self) -> tuple[str, tuple[str, ...]] | None:
        """git_remote() to read from, making nothing: None while the repo has not been made yet (it is empty)."""

    def open_pr(self, title: str, body: str, head: str, base: str) -> int: ...

    def find_pr(self, head: str, base: str | None = None) -> int | None:
        """The PR opened from branch head (an open one first), into branch base when that is given; None when there is none. Never one
        from a fork, and only one that a trusted account opened or the one that gh is logged in as: SIA opens its own so, also where an
        organization owns the repo."""

    def get_pr(self, number: int) -> dict | None:
        """{"number", "title", "body", "head", "sha" (the last commit of head), "base", "state" (open / closed / merged)}. No
        comments: anyone can write them."""

    def open_prs(self) -> list[dict]:
        """The open PRs that trusted accounts opened, the newest first and at most LIST_COMMENTS, from a fork too: {"number", "title", "body",
        "head", "closes" (the issues of this repo that GitHub closes with it)}."""

    def pr_diff(self, number: int) -> str:
        """All that the PR changes, as one patch. A byte that is no text comes as a surrogate."""

    def edit_pr(self, number: int, title: str, body: str) -> None: ...

    def pr_comment(self, number: int, body: str) -> None: ...

    def merge_pr(self, number: int, head_sha: str, subject: str, body: str) -> None:
        """Merge the PR into its target branch, on GitHub with a merge commit; not merged when the PR's branch head is
        not head_sha."""

    def close_pr(self, number: int, comment: str) -> None:
        """Close the PR, then leave the comment: a close that fails leaves no comment."""


def _serialized(method):
    """The fake GitHub's read-modify-write happens in one go: the supervisors of several Runs may change it at once
    (in tests)."""
    def wrapper(self, *args, **kwargs):
        with filelock.hold(self.store.with_suffix(".lock")):
            return method(self, *args, **kwargs)
    return wrapper


def _fallible(op: str):
    """A fake GitHub write: first decide, by the test's settings, whether this call fails like a network blip, then
    do the read-modify-write in one go."""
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
        raise ConfigError("SIA did not start: github.trusted_authors in the Kernel config must be a list of GitHub "
                          "logins, for example [\"someone\"]. Not written: only the repository's owner is trusted "
                          "(ADR-0036).")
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
        self.store, self.repo = store, repo or ""
        self.trusted = None if repo is None else trusted_set(repo, allow) | {self.LOGIN}

    def _writer(self, data: dict) -> str | None:
        return data["login"] if "login" in data else self.LOGIN

    def _visible(self, issue: dict | None) -> dict | None:
        return issue if issue is None or self.trusted is None else trusted_view(issue, self.trusted)

    # ---- Storage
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
            raise KeyError(f"the fake GitHub has no issue #{number}") from None

    # ---- Interface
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

    def list_finished(self, since):
        self._maybe_fail("list_finished")
        seen = map(self._visible, sorted(self._load()["issues"].values(), key=lambda i: i["number"]))
        return [{x: i[x] for x in ("number", "title", "closed_at")} for i in seen
                if i and i.get("state_reason") == "completed" and (i.get("closed_at") or "")[:10] >= since]

    def read_file(self, path, ref):
        self._maybe_fail("read_file")
        return self._load().get("files", {}).get(f"{ref}:{path}")

    def files(self, ref):
        self._maybe_fail("files")
        return _git(self._repo(), "ls-tree", "-r", "-z", "--name-only", ref).split("\0")[:-1]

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
        """For tests: "fail": {operation: count} in the storage makes the next few operations fail like a network
        blip (-1: fail every time)."""
        if self.store.exists():  # a store not yet written sets nothing to fail; looking makes no folder for its lock
            self._fail_now(op)

    @_serialized
    def _fail_now(self, op: str) -> None:
        data = self._load()
        key = op if data.get("fail", {}).get(op) else "*"  # "*": every operation (like the whole network down)
        left = data.get("fail", {}).get(key, 0)
        if not left:
            return
        if left > 0:
            data["fail"][key] = left - 1
            self._write(data)
        raise ConfigError(f"GitHub operation did not succeed (fake GitHub, {op}): Post \"https://api.github.com/graphql\": EOF")

    def _write_fails(self, data: dict, op: str) -> None:
        """For tests: a write only heeds "fail": {operation: count} that names it (not "*", so the existing
        network-down rehearsals do not change how finishing steps go too).
        Called inside a write that already holds the lock and has read data."""
        left = data.get("fail", {}).get(op, 0)
        if not left:
            return
        if left > 0:
            data["fail"][op] = left - 1
            self._write(data)
        raise ConfigError(f"GitHub operation did not succeed (fake GitHub, {op}): Post \"https://api.github.com/graphql\": EOF")

    def fail_next(self, op: str, times: int) -> None:
        """For tests: make the next `times` calls of op fail (-1: fail every time, 0: back to normal; op "*" is every
        operation)."""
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

    @_serialized
    def reopen(self, number):
        data = self._load()
        self._write_fails(data, "reopen")
        self._issue(data, number).update(state="open", closed_at=None, state_reason="reopened")
        self._write(data)

    # ---- PR (branches live in the bare repository fake-github.git, made by a push as on the real GitHub)
    def git_remote(self):
        self._maybe_fail("git_remote")  # every publish round asks for the remote URL first: fake a failed connection here
        return str(self._repo()), ()

    def look_remote(self):
        self._maybe_fail("git_remote")
        repo = self.store.with_name(self.REPO)
        return (str(repo), ()) if (repo / "HEAD").exists() else None

    def _repo(self) -> Path:
        repo = self.store.with_name(self.REPO)
        filelock.drop_dead_git_locks(repo)
        if not (repo / "HEAD").exists():
            repo.mkdir(parents=True, exist_ok=True)
            _git(repo, "init", "-q", "--bare")
        return repo

    def _pr(self, data: dict, number: int) -> dict:
        try:
            return data["prs"][str(number)]
        except KeyError:
            raise KeyError(f"the fake GitHub has no PR #{number}") from None

    @_fallible("open_pr")
    def open_pr(self, title, body, head, base):
        data = self._load()
        for branch in (head, base):
            if not self._branch(branch):
                raise ConfigError(f"GitHub operation did not succeed (fake GitHub, open_pr): branch {branch} does not exist")
        # PRs have numbers of their own (from 1001): on the real GitHub the two share one sequence, but on the fake
        # GitHub they are apart, so opening a PR does not move the issue numbers in tests and rehearsals.
        n = data.get("next_pr", 1001)
        data["next_pr"] = n + 1
        data["prs"][str(n)] = {"number": n, "title": title, "body": body, "head": head, "base": base,
                               "state": "open", "comments": [], "author": self._writer(data)}
        self._write(data)
        return n

    def find_pr(self, head, base=None):
        self._maybe_fail("find_pr")
        prs = [p for p in self._load()["prs"].values() if p.get("head") == head and base in (None, p.get("base"))]
        prs.sort(key=lambda p: (p["state"] != "open", -p["number"]))
        return prs[0]["number"] if prs else None

    def get_pr(self, number):
        self._maybe_fail("get_pr")
        pr = self._load()["prs"].get(str(number))
        return pr and {"sha": self._branch(pr["head"]), **pr}

    def open_prs(self):
        self._maybe_fail("open_prs")
        prs = [p for p in self._load()["prs"].values() if p["state"] == "open" and (self.trusted is None or trusts(self.trusted, p.get("author")))]
        return [{**{f: p[f] for f in ("number", "title", "body", "head")}, "closes": []} for p in sorted(prs, key=lambda p: -p["number"])]

    def pr_diff(self, number):
        self._maybe_fail("pr_diff")
        pr = self._pr(self._load(), number)
        return _git(self._repo(), "diff", f"{pr['base']}...{pr['head']}")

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
            raise ConfigError(f"GitHub operation did not succeed (fake GitHub, merge_pr): PR #{number} is not open")
        repo = str(self._repo())
        head, base = self._branch(pr["head"]), self._branch(pr["base"])
        if head != head_sha:
            raise ConfigError(f"GitHub operation did not succeed (fake GitHub, merge_pr): PR #{number}'s branch head "
                              f"is not {head_sha}")
        if subprocess.run(["git", "--git-dir", repo, "merge-base", "--is-ancestor", base, head]).returncode:
            raise ConfigError(f"GitHub operation did not succeed (fake GitHub, merge_pr): PR #{number} does not merge "
                              f"into {pr['base']}")
        merged = self._merged(repo, base, head, f"{subject}\n\n{body}")
        _git(Path(repo), "update-ref", f"refs/heads/{pr['base']}", merged, base)
        pr.update(state="merged", merge_commit=merged, sha=head)
        self._write(data)

    def _merged(self, repo: str, base: str, head: str, message: str) -> str:
        return _git(Path(repo), "commit-tree", f"{head}^{{tree}}", "-p", base, "-p", head, "-m", message, env=IDENTITY).strip()

    @_fallible("close_pr")
    def _close_pr(self, number):
        data = self._load()
        self._pr(data, number)["state"] = "closed"
        self._write(data)

    def close_pr(self, number, comment):
        self._close_pr(number)
        _comment_after_close(self, number, comment, self.pr_comment)

    def _branch(self, name: str) -> str | None:
        p = subprocess.run(["git", "--git-dir", str(self._repo()), "rev-parse", "-q", "--verify", f"refs/heads/{name}"],
                           capture_output=True, text=True)
        return p.stdout.strip() or None


class LocalGitHub(FakeGitHub):
    """The local queue: stored like the fake GitHub, with no rehearsed failures. When its storage cannot be read it
    stops; it never takes that as empty.
    Built with no repo, so every issue shows: only `sia order add` on this machine writes it (ADR-0036)."""
    REPO = "local.git"

    def _load(self) -> dict:
        try:
            data = super()._load()
            good = isinstance(data["next"], int) and isinstance(data["issues"], dict) and isinstance(data["prs"], dict)
        except (OSError, ValueError, KeyError, TypeError):
            good = False
        if not good:
            raise ConfigError(f"The local queue's record {self.store} is broken, and the Kernel did not touch it. "
                              "Restore it from a backup, or fix it by hand, then run SIA again.")
        return data

    def _maybe_fail(self, op: str) -> None:
        pass

    def _write_fails(self, data: dict, op: str) -> None:
        pass

    def _merged(self, repo: str, base: str, head: str, message: str) -> str:
        """No merge commit: finished work is one commit on top of that branch, and comes into a person's own branch as that. One `git
        revert` takes it back."""
        return head


def _git(repo: Path, *args: str, env: dict | None = None) -> str:
    p = subprocess.run(["git", "--git-dir", str(repo), *args], capture_output=True, text=True,
                       env={**os.environ, **(env or {})})
    if p.returncode != 0:
        raise ConfigError(f"git {args[0]} did not succeed: {p.stderr.strip()[-300:]}")
    return p.stdout


def _login(raw: dict) -> str | None:
    """The account that wrote an issue or a comment, as gh reports it; None for a deleted account."""
    return (raw.get("author") or {}).get("login") or None


def gh_account() -> tuple[launcher.Found, str | None, str]:
    """Where gh is on this machine and who it is logged in as: (found, login, "") or (found, "", what is wrong, in plain
    words). The login is None when GitHub gave no answer, because then nobody knows. It asks GitHub for the account's name
    only (gh api user), never a token."""
    found = launcher.find("gh")
    login, why = _account(found) if found.path else ("", found.missing())
    return found, login, why


LOG_IN = "gh auth login"


def _account(found: launcher.Found) -> tuple[str | None, str]:
    try:
        p = subprocess.run([found.path, "api", "user", "--jq", ".login"], capture_output=True, text=True,
                           timeout=GH_TIMEOUT_SECONDS, stdin=subprocess.DEVNULL, env=launcher.outside_env())
    except (OSError, subprocess.TimeoutExpired) as e:
        return None, f"gh did not answer ({type(e).__name__})"
    if p.returncode == 0 and p.stdout.strip():
        return p.stdout.strip(), ""
    if p.returncode == 4 or "HTTP 401" in p.stderr:  # nobody is logged in (`gh help exit-codes`), or GitHub takes the login no longer
        return "", "gh is not logged in"
    return None, f"gh got no answer from GitHub (it said: {' '.join(p.stderr.split())[-200:]})"


# Where GitHub reads no name and no number: a fenced block, inline code on one line, an address (to compile with re.MULTILINE).
VERBATIM = (r"^ {0,3}(?P<fence>`{3,}|~{3,})[^`\n]*\n(?:.*\n)*? {0,3}(?P=fence)[`~]*[ \t\r]*$"
            r"|(?<![`\\])`[^`\n]+`(?!`)|https?://[^\s<>()]+")
_CALLS = re.compile(rf"(?P<kept>{VERBATIM})|(?<![A-Za-z0-9_])@(?=[A-Za-z0-9])", re.MULTILINE)


def calls_nobody(text: str) -> str:
    """The text of a pull request, with a full-width @ in front of each name: GitHub sends a message to everybody whose
    name stands in one, and programs write about code, where @media is a word of its own."""
    return _CALLS.sub(lambda m: m["kept"] or "\uff20", text)


class GhGitHub:
    """The real GitHub: one repository, through the gh logged in on this machine. When gh fails it raises a
    ConfigError (in plain words, with gh's own words)."""

    FIELDS = "number,title,body,labels,state,blockedBy,comments,closedAt,stateReason,author"

    def __init__(self, repo: str, gh: str | None = None, tell_elsewhere: bool = False,
                 allow: tuple[str, ...] = ()) -> None:
        """tell_elsewhere: an Order whose prerequisite is in another repository (or where is unclear) also goes in
        blocked_elsewhere (projects' own queues read it).
        allow: logins trusted besides the repo's owner (allowlist)."""
        if not isinstance(repo, str) or not re.fullmatch(r"[\w.-]+/[\w.-]+", repo):
            raise ConfigError("The GitHub repository in the Kernel config must be written as \"owner/repo\": "
                              "\"github\": {\"kind\": \"gh\", \"repo\": \"owner/repo\"}.")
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
            # Always give a standard input (empty when there is nothing), so gh never stops to wait for the terminal.
            p = subprocess.run([self.gh, *args, *(() if anywhere else ("-R", self.repo))], input=(stdin or "").encode(), capture_output=True,
                               timeout=GH_TIMEOUT_SECONDS, env=launcher.outside_env())
        except subprocess.TimeoutExpired:
            raise ConfigError(f"GitHub did not answer within {GH_TIMEOUT_SECONDS} seconds (gh {args[0]} {args[1]}).") from None
        if p.returncode != 0:
            raise ConfigError(f"GitHub operation did not succeed (gh {args[0]} {args[1]}): {p.stderr.decode(errors='replace').strip()[-300:]}")
        return p.stdout.decode(errors="surrogateescape")  # with each line end as it is: a patch needs them (pr_diff)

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
        """This prerequisite is clearly in this repository (an unclear one does not count)."""
        name = (blocker.get("repository") or {}).get("nameWithOwner") or ""
        m = re.match(r"https://github\.com/([^/]+/[^/]+)/issues/", str(blocker.get("url") or ""))
        return (name or (m.group(1) if m else "")).lower() == self.repo.lower()

    def labels(self):
        return [n["name"] for n in json.loads(self._run("label", "list", "--json", "name", "-L", "500"))]

    def create_label(self, label):
        self._run("label", "create", label, "--description", "A label SIA uses (the Kernel makes it when needed)")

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
            raise ConfigError(f"GitHub made the issue but gave no number (gh output: {url[-200:]}).")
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
            for r in self._whole(who, raw):
                if (issue := self._issue(r)) is None:
                    continue
                found[issue["number"]] = self._all_comments(issue) if len(r.get("comments") or []) >= LIST_COMMENTS \
                    else issue
        return sorted(found.values(), key=lambda i: i["number"])

    def list_finished(self, since):
        found: dict[int, dict] = {}
        for who in sorted(self.trusted):
            raw = json.loads(self._run("issue", "list", "--state", "closed", f"--author={who}",
                                       "--search", f"closed:>={since} reason:completed", "-L", str(LIST_LIMIT),
                                       "--json", "number,title,closedAt,author"))
            found.update({r["number"]: {"number": r["number"], "title": r["title"], "closed_at": r["closedAt"]}
                          for r in self._whole(who, raw) if trusts(self.trusted, _login(r))})
        return [found[n] for n in sorted(found)]

    def _whole(self, who: str, raw: list) -> list:
        if len(raw) >= LIST_LIMIT:
            raise ConfigError(f"{who} has opened {LIST_LIMIT} or more Orders on {self.repo}, more than the Kernel "
                              "reads at once: this round does not act on a list that may be cut off (ADR-0036).")
        return raw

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
        try:
            # The raw media type returns the file itself rather than base64 inside JSON.
            return self._run("api", f"repos/{self.repo}/contents/{quote(path)}?ref={quote(ref, safe='')}",
                             "-H", "Accept: application/vnd.github.raw", anywhere=True)
        except ConfigError as e:
            if "HTTP 404" in str(e):
                return None
            raise

    def files(self, ref):
        said = json.loads(self._run("api", f"repos/{self.repo}/git/trees/{quote(ref, safe='')}?recursive=1", anywhere=True))
        if said["truncated"]:
            raise ConfigError(f"{self.repo} has more files than GitHub lists")
        return [x["path"] for x in said["tree"] if x["type"] == "blob"]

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

    def reopen(self, number):
        self._run("issue", "reopen", str(int(number)))

    # ---- PR
    def look_remote(self):
        return self.git_remote()

    def git_remote(self):
        # On a push, git asks gh for github.com credentials (gh's login); an empty value first clears any other
        # credential helper on the system. The Kernel does not read credentials.
        return f"https://github.com/{self.repo}.git", (
            "-c", "credential.https://github.com.helper=",
            "-c", f"credential.https://github.com.helper=!{self.gh} auth git-credential")

    def open_pr(self, title, body, head, base):
        url = self._run("pr", "create", "--base", base, "--head", head, "--title", title, "--body-file", "-",
                        stdin=calls_nobody(body)).strip().splitlines()[-1]
        m = re.search(r"/pull/(\d+)$", url)
        if not m:
            raise ConfigError(f"GitHub opened the PR but gave no number (gh output: {url[-200:]}).")
        return int(m.group(1))

    def find_pr(self, head, base=None):
        # --head matches a fork's branch of the same name too: only this repo's own branch.
        prs, trusted = json.loads(self._run("pr", "list", "--head", head, *(("--base", base) if base else ()), "--state", "all", "--json",
                                            "number,state,isCrossRepository,author")), self.trusted
        prs = [p for p in prs if p.get("isCrossRepository") is False]
        if not all(trusts(trusted, _login(p)) for p in prs):
            trusted |= {self._run("api", "user", "--jq", ".login", anywhere=True).strip().lower()}
        prs = [p for p in prs if trusts(trusted, _login(p))]
        prs.sort(key=lambda p: (str(p["state"]).lower() != "open", -p["number"]))
        return prs[0]["number"] if prs else None

    def get_pr(self, number):
        try:
            raw = json.loads(self._run("pr", "view", str(int(number)), "--json",
                                       "number,title,body,headRefName,headRefOid,baseRefName,state"))
        except ConfigError as e:
            if "Could not resolve to a PullRequest" in str(e) or "no pull requests found" in str(e).lower():
                return None
            raise
        return {"number": raw["number"], "title": raw["title"], "body": raw["body"],
                "head": raw["headRefName"], "sha": raw["headRefOid"], "base": raw["baseRefName"], "state": str(raw["state"]).lower()}

    def open_prs(self):
        prs = json.loads(self._run("pr", "list", "--state", "open", "-L", str(LIST_COMMENTS), "--json",
                                   "number,title,body,headRefName,author,closingIssuesReferences"))
        return [{"number": p["number"], "title": p["title"], "body": p["body"], "head": p["headRefName"],
                 "closes": [i["number"] for i in p.get("closingIssuesReferences") or [] if self._here(i)]}
                for p in sorted(prs, key=lambda p: -p["number"]) if trusts(self.trusted, _login(p))]

    def pr_diff(self, number):
        return self._run("pr", "diff", str(int(number)))

    def edit_pr(self, number, title, body):
        self._run("pr", "edit", str(int(number)), "--title", title, "--body-file", "-", stdin=calls_nobody(body))

    def pr_comment(self, number, body):
        self._run("pr", "comment", str(int(number)), "--body-file", "-", stdin=calls_nobody(body))

    def merge_pr(self, number, head_sha, subject, body):
        self._run("pr", "merge", str(int(number)), "--merge", "--match-head-commit", head_sha,
                  "--subject", subject, "--body-file", "-", stdin=body)

    def close_pr(self, number, comment):
        self._run("pr", "close", str(int(number)))
        _comment_after_close(self, number, comment, self.pr_comment)


# When a read-only operation meets a passing GitHub failure (for example "Post https://api.github.com/graphql: EOF",
# a dropped SSL connection), retry after these many seconds (growing); only when all fail does the error go to the
# caller (locked Order #39).
# Writes that cannot add anything when redone (labels, closing) are retried too; a comment retry adds at most one
# extra comment (better one too many than one missing).
# Creating an issue or opening a PR is not retried: after a failure it is unknown whether GitHub did it, and a
# redo could make two (ADR-0021).
READ_RETRY_DELAYS = (1, 3, 6)


class Retrying:
    """Adds retries to a GitHub channel's read-only operations and to the writes that are safe to redo; every other
    operation passes through as is."""

    READS = ("get_issue", "list_issues", "list_finished", "find_pr", "get_pr", "open_prs", "pr_diff", "read_file", "files", "labels")
    WRITES = ("add_label", "remove_label", "comment", "reopen")

    def __init__(self, inner) -> None:
        self.inner = inner

    def close(self, number, comment, not_planned=False):
        """Close the issue first (retried; not closed again once it is closed), then leave the comment (retried). No
        comment when it cannot be closed; retries never add an extra comment."""
        _retry_close(lambda n: self.inner.close(n, "", not_planned), self.inner.get_issue, number)
        _comment_after_close(self, number, comment)

    def close_pr(self, number, comment):
        """Close the pull request first (retried; not closed again once it is closed), then leave the comment once.
        No comment when it cannot be closed."""
        _retry_close(lambda n: self.inner.close_pr(n, ""), self.inner.get_pr, number)
        _comment_after_close(self, number, comment, self.pr_comment)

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


def _retry_close(close, look, number: int) -> None:
    """Run close(number) with READ_RETRY_DELAYS between tries, looking with look(number) whether it is closed
    already; the last failure goes to the caller."""
    for delay in READ_RETRY_DELAYS:
        try:
            close(number)
            return
        except ConfigError:
            time.sleep(delay)
            try:
                if (look(number) or {}).get("state") == "closed":
                    return
            except ConfigError:
                pass
    close(number)


def _comment_after_close(gh, number: int, comment: str, leave=None) -> None:
    if comment:
        try:
            (leave or gh.comment)(number, comment)
        except ConfigError as e:
            raise CommentLost(f"#{int(number)} is closed, but the closing comment was not left: {e}") from e


def from_config(raw: dict, kernel_dir: Path) -> GitHubChannel:
    gh = raw.get("github") if isinstance(raw, dict) else None
    kind = gh.get("kind") if isinstance(gh, dict) else None
    if kind == "fake":
        return Retrying(FakeGitHub(kernel_dir / "state" / "fake-github.json", str(gh.get("repo") or ""), allowlist(raw)))
    if kind == "local":
        return LocalGitHub(kernel_dir / "state" / "local-queue.json")
    if kind == "gh":
        return Retrying(GhGitHub(gh.get("repo"), allow=allowlist(raw)))
    raise ConfigError("SIA did not start: the Kernel config names no GitHub channel (\"github\": {\"kind\": \"gh\", "
                      "\"repo\": \"owner/repo\"}; without GitHub use {\"kind\": \"local\"}; tests use {\"kind\": \"fake\"}).")
