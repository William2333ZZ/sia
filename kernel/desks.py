"""A desk: what one Order queue needs, bound together: the GitHub channel, the approval and lock records, the to-do list (ADR-0027).

An Order is only a number everywhere; with a second repository, the same number is two Orders. So all code that finds
an Order by number first takes the desk, then takes the channel and records from it, never each on its own: using one
repository's number on another repository's Order cannot even be written. Nothing else in kernel/ goes around the
desks (tests/test_desks.py guards it).

SIA has one; each registered project with "queue": "own" has one, with its Orders in the project's own repository.

One rule with no exception: **a place an old Kernel reads as SIA numbers never holds a project's number.** So a
project's Orders:
- are kept under state/projects/<name>/queue/<owner>/<repo>/, not in state/items.json. The path holds the repository,
  so if the registration is changed to point at another repository, the approvals and to-dos of the old one no longer
  count (or #3 would become another Order);
- go in the Run state as order, with item null (old code touches no Order for a Run without an item);
- are written in the delivery record as ref: "my-app#3", not issue: 3 (ref(), tag()).
"""

from __future__ import annotations

import json
import re
import time
from collections.abc import Callable
from datetime import datetime, timedelta
from functools import cached_property
from pathlib import Path

from kernel import filelock, login_check
from kernel.github_channel import CommentLost, LocalGitHub, from_config
from kernel.limits import ConfigError
from kernel.records import brief, exactly_now, now

SIA = "sia"
PRIVATE_FOR_SECONDS = 60  # how long what GitHub said of a repository, private or public, may be used at most
_TAGGED = {"issue": "ref", "parent": "parent_ref", "into": "into_ref", "issues": "refs"}
_private: dict[tuple[str, str, str], tuple[float, bool]] = {}


def queue_dir(k, name: str) -> Path:
    """Where a project's own queue keeps its records (split by repository below)."""
    return k.kernel_dir / "state" / "projects" / name / "queue"


class NotPrivate(ConfigError):
    """The Kernel may not write in this repository now (may_write), or cannot find out whether it may: it writes nothing
    there. public: it is the first, so only the person's word or a private repository ends it."""

    def __init__(self, why: str, public: bool = False) -> None:
        super().__init__(why)
        self.public = public


def _registered(k) -> dict:
    from kernel import projects
    return projects.registered(k)


def registration(k, name: str, repo: str):
    """The project registered under this name, when it is this repository; else None. What the person said of a repository
    never counts for another one that got its name."""
    p = _registered(k).get(name)
    return p if p is not None and p.repo.lower() == repo.lower() else None


def may_write(k, name: str, repo: str, private: bool) -> bool:
    """The one rule for a project's repository, for its code and its Orders alike (ADR-0010, ADR-0036): SIA writes there when
    it is private, or when the person said that everyone may read what SIA writes there (projects.word). private: what GitHub
    says now. Raises as _allowed."""
    from kernel import projects
    return private or _allowed(projects.word(k, name, repo), repo, projects.wrong_list(k))


def _allowed(said: bool | None, where: str, wrong: str = "") -> bool:
    """The person's word that everyone may read what SIA writes there. Raises NotPrivate while nobody can tell (None): for what is
    wrong in the Kernel config, else because it cannot be read."""
    if said is None:
        raise NotPrivate(f"Cannot tell whether everyone may still read what SIA writes in {where}, because "
                         f"{wrong or 'the Kernel config file cannot be read now'}, so SIA writes nothing there for now")
    return said


def the_word(p) -> str:
    """How the person says that, for a sentence that a refusal ends with; "" for a repository of no project."""
    return f". If everyone may read what SIA writes there, say so with `sia project public {p.name} yes`" if p is not None else ""


HERE = "local/"  # how the repo of a project that is a folder on this computer begins


def is_here(repo: str) -> bool:
    """Whether a project with this repo is a folder on this computer. Its Orders, its pull requests and SIA's copy of it are in the home, and
    nothing about it goes to GitHub (ADR-0049)."""
    return repo.startswith(HERE)


class Desk:
    """gh is built on first use and raises ConfigError if it cannot be built; once built, this desk always uses the same
    one. The desk builds its channel and records itself and takes none from outside: to use a repository, take its desk.
    old: SIA's own as it is on this computer, or was before the home moved its Orders to GitHub."""

    def __init__(self, k, *, name: str = SIA, repo: str = "", retry: bool = True, old: bool = False) -> None:
        self.k, self.name, self.repo, self.retry, self.old = k, name, repo, retry, old

    @property
    def is_sia(self) -> bool:
        return self.name == SIA

    @property
    def here(self) -> bool:
        """Whether its Orders are kept on this computer, where only the person files them; else they are issues on GitHub."""
        if self.is_sia:
            return self.old or (self.k.config.raw().get("github") or {}).get("kind") == "local"
        return is_here(self.repo)

    @cached_property
    def gh(self):
        from kernel import project_tree, workflow_host  # avoids a circular import
        if self.old:
            return from_config({"github": {"kind": "local"}}, self.k.kernel_dir)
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
        """SIA takes no Order for this project now, and why; recorded here (kernel/project_queues.py)."""
        return self._dir / "down.json"

    # ---- how numbers are written

    def ref(self, n: int) -> dict:
        """The number written into records: SIA's as {"issue": n}, a project's as {"ref": "my-app#n"}."""
        return {"issue": n} if self.is_sia else {"ref": f"{self.name}#{n}"}

    def number(self, record: dict) -> int:
        """Read back the number ref() wrote."""
        return record["issue"] if self.is_sia else int(record["ref"].rsplit("#", 1)[1])

    def issue(self, n: int) -> int | None:
        """For places that know only SIA numbers: None for a project's Order."""
        return n if self.is_sia else None

    def show(self, n) -> str:
        """The number as a person reads it."""
        return f"#{n}" if self.is_sia else f"{self.name}#{n}"

    def project_of(self, labels) -> str | None:
        """Which project an Order on this desk belongs to: SIA's by its label; a project's is the project itself."""
        from kernel import projects
        return projects.label_of(labels) if self.is_sia else self.name

    # ---- a repository must be private, or the Kernel config says that it may be public (ADR-0036)

    def private(self) -> bool:
        """What GitHub says of this repository. Only that is kept for a minute: what the person says counts at once."""
        key = (str(self.k.kernel_dir), self.name, self.repo)
        at, private = _private.get(key, (0.0, False))
        if not at or time.monotonic() - at >= PRIVATE_FOR_SECONDS:
            private = self.gh.visibility()["private"]
            _private[key] = (time.monotonic(), private)
        return private

    def check_writable(self) -> None:
        """Raises NotPrivate while the Kernel may not write on this repository's Orders.
        SIA's own repo may be public, but only when the Kernel config says so (github.public: true): what the Kernel
        writes there is then published, and only trusted accounts' issues and comments count (github_channel).
        A project's goes by may_write."""
        where = "SIA's repository" if self.is_sia else self.repo
        try:
            private = self.private()
        except (ConfigError, KeyError, ValueError) as e:
            # not kept: asked again next time
            raise NotPrivate(f"Cannot find out whether {where} is private ({str(e)[:150]}), so SIA writes nothing there for now") from None
        if self.is_sia:
            if not (private or _allowed(_declared_public(self.k), where)):
                raise NotPrivate("SIA's repository is public now, but the Kernel config does not say github.public: true. What the Kernel writes "
                                 "(reasons, replies) would be published, so no new Order is approved for now. If it should be public, add "
                                 "\"public\": true under github in the Kernel config (ADR-0036)", public=True)
        elif not may_write(self.k, self.name, self.repo, private):
            raise NotPrivate(f"{self.repo} is a public repository, so everyone could read what SIA writes there, and SIA writes nothing"
                             + the_word(registration(self.k, self.name, self.repo)), public=True)

    def why_not_writable(self) -> str:
        """Why the Kernel cannot write on this repository's Orders now; an empty string if it can."""
        try:
            self.check_writable()
        except NotPrivate as e:
            return str(e)
        return ""


def _declared_public(k) -> bool | None:
    """Whether the person said that SIA's own repository may be public, by the rule for a project's (config.Config.still)."""
    def said(raw: dict) -> bool:
        gh = raw.get("github")
        return isinstance(gh, dict) and gh.get("public") is True
    return said(k.config.raw()) and k.config.still(said)


_visible: dict[tuple[str, str], tuple[float, bool]] = {}


def keychain_exposed(k) -> str:
    """Why no Run may start now (config.startable): its agents would read the keychain, and so hold the owner's whole
    GitHub login (ADR-0010), while SIA's own repo or a project's is one where anyone can put text in front of SIA
    (ADR-0036): SIA's when it is public or declared public (github.public), a project's when the person said that it may be.
    "" when that is not so. While GitHub does not answer only the declarations count, so an outage does not stop work
    (ADR-0021); github.public is part of making the repo public. One of which nobody can tell now (None) counts."""
    if not k.keychain:
        return ""
    gh = k.config.raw().get("github")
    if not isinstance(gh, dict) or gh.get("kind") == "local":
        return ""  # no GitHub at all, or the local queue: nothing is public
    if _declared_public(k) is not False:
        where = "the Kernel config says github.public: true"
    elif said := [p.name for p in _registered(k).values() if p.public is not False]:
        where = f"the Kernel config says that everyone may read what SIA writes for the project {said[0]}"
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
        where = "SIA's repository is public"
    return _exposed(k, where)


def _exposed(k, where: str) -> str:
    return (f"SIA did not start: {where}, and the instances can read the keychain now, so they hold your whole GitHub login "
            "(ADR-0010). With the repository public, anyone can put text in front of SIA, which is too dangerous (ADR-0036). "
            + login_check.keychain_fix(k))


class _PrivateOnly:
    """A project repository's channel: checks that the Kernel may write there (may_write) before it writes on an Order."""

    WRITES = ("create_issue", "edit_body", "add_label", "remove_label", "comment", "close", "reopen", "create_label")

    def __init__(self, inner, desk: Desk) -> None:
        self.inner, self.desk = inner, desk

    def __getattr__(self, name):
        attr = getattr(self.inner, name)
        if name not in self.WRITES:
            return attr

        def write(*args, **kwargs):
            self.desk.check_writable()
            return attr(*args, **kwargs)
        return write


# ====================================================================== taking a desk

def sia(k) -> Desk:
    """SIA's own desk."""
    return Desk(k)


def own_queues(k) -> list[Desk]:
    """Projects with their own queue ("queue": "own"), by name. A wrong registration gives none."""
    return [Desk(k, name=p.name, repo=p.repo) for _, p in sorted(_registered(k).items()) if p.own_queue]


def names_beside(k) -> set[str]:
    """What a text can call each project with its own queue: its name and its repository. Also the name of one that is on the list no more, or
    whose list cannot be read now, as what SIA keeps of its Orders or its commits (a folder's) is still there and still told."""
    return {x for d in own_queues(k) for x in (d.name, d.repo)} | {
        x.parent.name for kept in ("queue", LocalGitHub.REPO) for x in (k.kernel_dir / "state" / "projects").glob(f"*/{kept}")}


def of_projects(k) -> list[Desk]:
    """The desk on each registered project's own repository, by name, whichever queue its Orders are in."""
    return [Desk(k, name=p.name, repo=p.repo) for _, p in sorted(_registered(k).items())]


def every(k) -> list[Desk]:
    """All desks: SIA first, then projects by name."""
    return [sia(k), *own_queues(k)]


def wrong_projects(k) -> str:
    """What is wrong with the list of projects in force, which gives no project at all then, and where to put it right; "" when
    nothing is."""
    from kernel import projects
    wrong = projects.registry(k.config.raw())[1]
    return f"{projects.written_wrong(wrong)}. Correct it in {k.config.real}" if wrong else ""


def for_dispatch(k, name: str, repo: str) -> Desk:
    """For the dispatcher looking at Orders: no repeated retries when unreachable, so one project repository cannot
    hold up all dispatch (it looks again a little later)."""
    return Desk(k, name=name, repo=repo, retry=False)


# Not a valid project name (line_packages.NAME_RE), so the goal repository's test and local stores never share a
# project's folder.
GOAL = "_goal"


def goal(k, repo: str, retry: bool = True) -> Desk:
    """The owner's goal repository (ADR-0024, picking.goal_repo). Only its channel is used: it holds the owner's
    goal and the picking Run's questions, not work items. Like a project's, it is written to only while private."""
    return Desk(k, name=GOAL, repo=repo, retry=retry)


def of_run(k, a: dict) -> Desk:
    """Which desk this Run's Order is on. Taken from what was recorded at the start, so later config changes or
    removed registrations do not touch its wrap-up."""
    if not a.get("order") and _in_a_folder(a):
        return Desk(k, old=True)
    return of_order(k, a.get("order") or {})


def _in_a_folder(a: dict) -> bool:
    """Whether this Run works on a project that is a folder on this computer. No Order of one is in a queue on GitHub. So a number that such a Run has
    from SIA's own queue is from the one on this computer, and where that is on GitHub now, it names something else there."""
    return is_here((a.get("project") or {}).get("repo") or "")


def of_order(k, item: dict) -> Desk:
    """Which desk this Order is on, as order_queue.take_next gave it."""
    return Desk(k, name=item["desk"], repo=item["repo"]) if "desk" in item else sia(k)


TARGET = re.compile(r"(?:([a-z0-9][a-z0-9-]{0,39})[#:]|#)?([1-9][0-9]*)")


def parse(text: str) -> tuple[str, int]:
    """A number the decision maker wrote: 541 is SIA's, my-app#3 (or my-app:3) is a project's. Without a queue
    name it is always SIA's; no guessing."""
    m = TARGET.fullmatch(str(text))
    if not m:
        raise ValueError(text)
    return m.group(1) or SIA, int(m.group(2))


def named(k, name: str) -> Desk:
    if name == SIA:
        return sia(k)
    desk = next((d for d in own_queues(k) if d.name == name), None)
    if desk is None:
        if wrong := wrong_projects(k):
            raise ConfigError(f"SIA cannot look for the queue {name}, because {wrong}.")
        raise ConfigError(f"No queue is named {name}. Connect the project first (`sia project onboard`), then open it with `sia project queue {name} own`.")
    return desk


# ====================================================================== which Order a Run works on

def order_of(a: dict) -> dict | None:
    """The Order this Run works on (SIA's in item, a project's own queue's in order); None if there is none."""
    return a.get("order") or a.get("item")


def where(a: dict) -> tuple[str, int] | None:
    """The Order this Run works on: (desk name, number). Whether two Runs work on the same Order is decided by this, not by the number."""
    if a.get("order"):
        return a["order"]["desk"], a["order"]["number"]
    return (SIA, a["item"]["number"]) if a.get("item") else None


def show(a: dict) -> str:
    """For a person: which Order this Run works on; an empty string if none."""
    at = where(a)
    return Desk(None, name=at[0]).show(at[1]) if at else ""


def of(desk: Desk, attempts) -> list[dict]:
    """Of these Runs, those whose words an agent may read that writes on this desk: the ones on it, and for SIA's own desk those without an
    Order. What it writes can be read wherever the desk is, so it hears nothing of the others (ADR-0049)."""
    here = desk.here
    return [a for a in attempts if (where(a) or (SIA,))[0] == desk.name and (here or not _in_a_folder(a))]


def on(desk: Desk, attempts) -> set[int]:
    """Of these Runs, those working on an Order on this desk: their numbers."""
    return {at[1] for at in map(where, of(desk, attempts)) if at}


OLD_KERNEL = "这次 Run 的单在 {} 仓库，要用 ADR-0027 之后的 Kernel 接着做"
# The English form (ADR-0038). A Kernel from before ADR-0038 knows only the Chinese one and would fail a Run that
# carries this, so it is read from now on and written only once no such Kernel is left to roll back to.
OLD_KERNEL_EN = "This Run's Order is in the {} repository. Carry it on with a Kernel from ADR-0027 or later"


def old_kernel_mark(a: dict) -> str:
    """Written in the Run's project_refused: an old Kernel that sees it does not carry the Run on (it does not know
    order and would take it as having no Order). A newer one knows it and does not take it as a refusal."""
    return OLD_KERNEL.format(a["order"]["desk"])


def is_old_kernel_mark(a: dict, refused) -> bool:
    """Whether `refused` is only that mark, in either language: not a refusal for this Kernel."""
    return bool(a.get("order")) and refused in (old_kernel_mark(a), OLD_KERNEL_EN.format(a["order"]["desk"]))


def ended_by_old_kernel(a: dict) -> bool:
    """Whether an old Kernel ended this Run as failed because of that mark. The work itself did not fail."""
    return bool(a.get("order")) and old_kernel_mark(a) in (a.get("reason") or "")


def tag(a: dict, data):
    """Data to store in a Run state or the delivery record: a project Run's numbers in the ref form. SIA's as they are."""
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
    """The reverse of tag: numbers become plain numbers again when handed to the Workflow or taken back to redo."""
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


# ====================================================================== approval and lock (Kernel store)


KEEP = object()  # Items.lock got no project: keep the one recorded at the last lock


class Items:
    """kernel/state/items.json: {number: record}. Only the Kernel writes it. The fields of a record:

    - "approved": SIA may do the Order. A yes that counts sets it (approve; set_approved for take_up). Each no and each
      end of the Order takes it back.
    - "lock": the text that was approved, with its versions. approve and lock write it.
    - "source": the Run that proposed the Order (set_source).
    - "run": the Run that the yes went to (begun), "" while it waits for one, and also once SIA tries again by itself after a
      Run that failed (again). It goes with the approval. So an approved Order whose Run is over was left by a worker that was
      killed before it could settle the Order (order_queue.take_next), and a Run that fails ends no yes that is for another
      one (fail).
    - "again": the Run that failed at it and after which SIA tries it once more by itself (again), also while the next one works.
      It goes with the approval, and another yes takes it out.
    - "failed": its last Run ended without doing it, and it waits for the person (fail; see_failed for one that an older
      Kernel gave up). A yes that counts takes it out, and so do the end of the Order (over) and wait_for_yes.

    Three more are times, and say what the person wants of the Order (kernel/order_moves.py):

    - "first": it goes before the others that wait, from put_first until its Run begins or the approval ends.
    - "held": SIA leaves it alone now, and a Run on it stops. hold writes it; let_go or a yes that counts takes it out.
    - "no": when they last took the Order back. hold, take_back and wait_for_yes write it, and only a yes that counts takes it
      out, so that a yes from before does not count after the hold is over either (takes_yes)."""

    def __init__(self, kernel_dir: Path, where: Path | None = None) -> None:
        where = where or kernel_dir / "state"  # a project's own queue is kept apart (ADR-0027)
        self.file = where / "items.json"
        self.lock_file = where / "items.lock"  # with several Runs at once, each one's supervisor may change it
        self._held: tuple = (None, frozenset())

    def load(self, damaged: list[str] | None = None) -> dict:
        """damaged: for a reader that can do without an Order whose record, or the lock in it, is no object. The records come
        without it, and its number goes in here. Any other reader stops at it."""
        data = json.loads(self.file.read_text()) if self.file.exists() else {}
        if damaged is not None:
            damaged += [n for n, rec in data.items() if not (isinstance(rec, dict) and isinstance(rec.get("lock") or {}, dict))]
            data = {n: rec for n, rec in data.items() if n not in damaged}
        for rec in data.values():
            if rec.get("approved"):  # a Kernel from before these approves without taking them out
                for field in ("held", "no", "failed"):
                    rec.pop(field, None)
                continue
            for field in ("run", "again"):  # they go with the approval, whichever Kernel ended that
                rec.pop(field, None)
            if rec.get("held"):  # one from before `no` wrote only this
                rec.setdefault("no", rec["held"])
        return data

    def readable(self) -> None:
        """Refuse the start where the record is damaged. Whoever needs it then would end with a traceback."""
        try:
            self.load()
        except (OSError, ValueError, AttributeError) as e:
            raise ConfigError(f"SIA did not start: {self.file} says which Orders are approved, and it is damaged ({e}). Put a good copy "
                              "of it there, or move it away: then each Order waits for your yes again.") from e

    def stamp(self):
        """What changes with each write of the records."""
        try:
            st = self.file.stat()
        except OSError:
            return None
        return st.st_mtime_ns, st.st_ino

    def _write(self, data: dict) -> None:
        self.file.parent.mkdir(parents=True, exist_ok=True)
        filelock.replace_text(self.file, json.dumps(data, ensure_ascii=False, indent=1))

    def get(self, n: int) -> dict:
        return self.load().get(str(n), {"approved": False, "lock": None})

    def lock(self, n: int, title: str, body: str, reason: str, project=KEEP) -> int:
        with filelock.hold(self.lock_file):
            return self._lock(n, title, body, reason, project)

    def takes_yes(self, n: int, said: str | None) -> bool:
        """Whether a yes to Order n counts. said: when the person gave it; None when it is not their own yes (the
        keeper's, the triage agent's, the Kernel's). Once they took the Order back, only a yes they gave since then does."""
        no = self.get(n).get("no")
        return not no or said is not None and datetime.fromisoformat(said) >= datetime.fromisoformat(no)

    def approve(self, n: int, title: str, body: str, reason: str, project, said: str | None,
                failed: Callable[[str], bool]) -> int | None:
        """Lock this text and approve the Order; returns the lock's version. None, and nothing is written, when the yes
        does not count (takes_yes). failed: whether this Run failed. The yes is for the Run that the Order has already, but
        not for one that failed."""
        with filelock.hold(self.lock_file):
            if not self.takes_yes(n, said):
                return None
            run = self.get(n).get("run", "")
            version = self._lock(n, title, body, reason, project)
            self._change(n, approved=True, held=None, no=None, failed=None, again=None, run="" if failed(run) else run)
            return version

    def _lock(self, n: int, title: str, body: str, reason: str, project=KEEP) -> int:
        """project: given at approval (a project name, or None for a SIA self-change); not given (KEEP), the one
        recorded at the last lock stays (relocking a changed body does not change whose it is)."""
        data = self.load()
        item = data.setdefault(str(n), {"approved": False, "lock": None})
        before = item["lock"] or {}
        if project is KEEP:
            project = before.get("project", KEEP)
        version = (item["lock"] or {}).get("version", 0) + 1
        history = (item["lock"] or {}).get("history", [])
        item["lock"] = {"version": version, "title": title, "body": body, "locked_at": now(),
                        "history": history + [{"version": version, "reason": reason, "at": now()}]}
        if project is not KEEP:  # which project it belongs to (ADR-0025): null is a SIA self-change; a lock without this key counts as one
            item["lock"]["project"] = project
        self._write(data)
        return version

    def _set(self, n: int, **fields) -> None:
        with filelock.hold(self.lock_file):
            self._change(n, **fields)

    def _change(self, n: int, **fields) -> None:
        """Change these fields of Order n's record; None takes one out."""
        data = self.load()
        rec = {**data.get(str(n), {"approved": False, "lock": None}), **fields}
        if not rec.get("approved"):
            rec.pop("run", None)  # not only when it is read: an older Kernel would keep it under the next yes
            rec.pop("again", None)
        data[str(n)] = {x: v for x, v in rec.items() if v is not None or x == "lock"}
        self._write(data)

    def set_approved(self, n: int, approved: bool) -> None:
        self._set(n, approved=approved, **({"held": None, "no": None, "failed": None} if approved else {"first": None}))

    def begun(self, n: int, run: str) -> None:
        """This Run does Order n now. The yes is for this Run alone: once it is over, only `again` lets another start on that yes."""
        with filelock.hold(self.lock_file):
            rec = self.get(n)
            if rec.get("approved") and rec.get("run") != run:
                self._change(n, run=run)

    def again(self, n: int, run: str) -> bool:
        """This Run on Order n ended without doing it, and SIA tries it once more by itself: the yes that it had is for the next Run.
        False, and nothing changes, when that yes is over, or when the person has said yes again since."""
        with filelock.hold(self.lock_file):
            rec = self.get(n)
            if not rec.get("approved") or rec.get("run", run) != run:
                return False
            self._change(n, run="", again=run)
            return True

    def fail(self, n: int, run: str) -> bool:
        """This Run on Order n ended without doing it, so the yes that it had is over. The Order waits for the person, but for
        one that they dropped meanwhile: they took it back, nothing holds it any more, and nobody has said that it failed.
        False, and nothing changes, when they have said yes again since: that yes is for another Run."""
        with filelock.hold(self.lock_file):
            rec = self.get(n)
            if rec.get("approved") and rec.get("run", run) != run:
                return False
            dropped = rec.get("no") and not rec.get("held") and not rec.get("failed")
            self._change(n, approved=False, first=None, failed=None if dropped else True)
            return True

    def fail_held(self, n: int) -> None:
        """The Run on Order n ended by itself without doing it while the person had SIA hold it. Nothing is left to hold,
        and a yes that they gave since then stands."""
        with filelock.hold(self.lock_file):
            if self.get(n).get("held"):
                self._change(n, approved=False, first=None, held=None, failed=True)

    def see_failed(self, n: int, seen: dict) -> None:
        """GitHub says that Order n failed and is open, and its record, read before that look (seen), does not say so. A
        record that changed since then knows better."""
        with filelock.hold(self.lock_file):
            if self.get(n) == seen:
                self._change(n, failed=True)

    def over(self, n: int) -> None:
        """Order n is closed, or its issue is gone: nothing is left to approve, to hold or to try again. The person's no stands."""
        self._set(n, approved=False, first=None, held=None, failed=None)

    def set_source(self, n: int, attempt_id: str) -> None:
        """Record which Run proposed this Order (#100): it is not dispatched before that Run ends."""
        self._set(n, source=attempt_id)

    def hold(self, n: int) -> None:
        """The person has SIA leave Order n alone. One write, so whoever sees that the approval is gone sees who took it."""
        at = exactly_now()
        self._set(n, approved=False, first=None, held=at, no=at)

    def take_back(self, n: int) -> None:
        """The person takes back a yes that SIA gave Order n by itself. What else they said of it stands."""
        self._set(n, approved=False, first=None, no=exactly_now())

    def wait_for_yes(self, n: int) -> None:
        """The person has Order n open again: nothing is held, and no yes from before counts."""
        self._set(n, approved=False, first=None, held=None, no=exactly_now(), failed=None)

    def let_go(self, n: int) -> None:
        """Nothing is left to hold: the Order is closed, or its Run is over. The person's no stands."""
        self._set(n, held=None)

    def held(self, n: int) -> bool:
        """Asked many times a second (Kernel.stop_requested), so the records are read only after a change."""
        stamp = self.stamp()
        if stamp != self._held[0]:
            self._held = stamp, frozenset(x for x, rec in self.load().items() if rec.get("held"))
        return str(n) in self._held[1]

    def put_first(self, n: int, at: str | None) -> None:
        """None: its Run has begun, so it does not wait in line any more."""
        self._set(n, first=at)

    def firsts(self) -> dict[int, float]:
        """The approved Orders with a place at the front, and when each got it: the latest goes first."""
        return {int(n): datetime.fromisoformat(rec["first"]).timestamp() for n, rec in self.load().items()
                if rec.get("approved") and rec.get("first")}

    def latest_first(self) -> float:
        """0.0 with none. Also with records that cannot be read: looking for this desk's next Order says so."""
        try:
            return max(self.firsts().values(), default=0.0)
        except (OSError, ValueError):
            return 0.0


def put_first(desk: Desk, n: int) -> None:
    """Order n goes before every other one that waits, on this desk and the others. Times are to the second: after one
    that was put first in this same second, it gets the next."""
    last = max(d.items.latest_first() for d in every(desk.k))
    at = max(datetime.now(), datetime.fromtimestamp(last) + timedelta(seconds=1))
    desk.items.put_first(n, at.astimezone().isoformat(timespec="seconds"))


def held(k, a: dict) -> bool:
    """Whether the person holds the Order this Run works on."""
    at = where(a)
    return at is not None and of_run(k, a).items.held(at[1])


def take_up(k, a: dict) -> None:
    """The person has a Run go on (`sia resume`): if they hold its Order, their approval of it is in force again."""
    if held(k, a):
        of_run(k, a).items.set_approved(where(a)[1], True)


NOTE_SECTION = "## Note from the approval"
_SAYS = "wrote this when approving the Order. Where it narrows the scope or adds facts, this section counts."
_OLD_SECTION, _OLD_SAYS = "## 决定方批准时的说明", "批准这张单时写的；收窄范围、补充事实都以这一节为准。"

# The section of a note, by who gave it. The first form is written, and each is read, as older Kernels wrote the others (ADR-0038).
BY_PERSON = (f"{NOTE_SECTION}\n\n{{note}}\n\n(The decision maker {_SAYS})", f"{_OLD_SECTION}\n\n{{note}}\n\n（决定方{_OLD_SAYS}）")
BY_SIA = (f"{NOTE_SECTION}\n\n{{note}}\n\n(SIA {_SAYS})",
          *(f"{_OLD_SECTION}\n\n{{note}}\n\n（{name}（代决定方）{_OLD_SAYS}）" for name in ("SIA", "分诊 Agent")))


def _sections(note: str, by: tuple[str, ...]) -> list[str]:
    note = (note or "").strip()
    return [form.format(note=note) for form in by] if note else []


def with_note(body: str, note: str, by: tuple[str, ...] = BY_PERSON) -> str:
    """Append the note from the approval, as written, in a section at the end of the body. With no note, or with the
    section already there (on a redo), return the body as is."""
    sections = _sections(note, by)
    return body if not sections or any(s in body for s in sections) else f"{body.rstrip()}\n\n{sections[0]}"


def without_note(body: str, note: str, by: tuple[str, ...] = BY_PERSON) -> str:
    """The body as it was before with_note, when it ends with this very section."""
    for s in _sections(note, by):
        body = body.removesuffix(f"\n\n{s}")
    return body


class ItemChanged(ConfigError):
    """The copy the approver saw is not what GitHub has now: no lock."""


class TakenBack(ConfigError):
    """The person took this Order back, and the yes is not one they gave since (Items.takes_yes): no lock."""


def taken_back(desk: Desk, n: int) -> str:
    shown = desk.show(n)
    return f"the decision maker took {shown} back after that yes. `sia approve {shown.lstrip('#')}` has it done"


def wrong_queue(desk: Desk, issue: dict | None) -> str:
    """An Order in SIA's repository that points at a project with its own queue: no longer approved; says where it belongs."""
    name = label_of_project((issue or {}).get("labels")) if desk.is_sia else None
    other = next((d for d in own_queues(desk.k) if d.name == name), None) if name else None
    if other is None:
        return ""
    if other.here:
        return f"It belongs to project {name}, a folder on this computer, and so are its Orders. Write one with `sia order add --project {name}`"
    return f"It belongs to project {name}, whose Orders now go in {other.repo}. Open one there, then approve it"


def why_not_worked_on(desk: Desk, issue: dict | None) -> str:
    """Why SIA would work on this Order for nothing now: it may not write where the Order is filed, or in the repository of
    the project that the Order is for (may_write), or the list with that project is wrong. "" when none of it holds."""
    name = label_of_project((issue or {}).get("labels")) if desk.is_sia else None
    if why := desk.why_not_writable() or (wrong_projects(desk.k) if name else ""):
        return why
    other = next((d for d in of_projects(desk.k) if d.name == name), None) if name else None
    return other.why_not_writable() if other else ""


def label_of_project(labels) -> str | None:
    from kernel import projects
    return projects.label_of(labels)


def project_problem(k, item: dict) -> str:
    from kernel import projects
    return projects.not_dispatchable(k, item)


def lock_problem(desk: Desk, n: int) -> str:
    """The check before the implementer starts: returns why it cannot start (plain words), or an empty string if all is well."""
    gh = desk.gh
    item = desk.items.get(n)
    lock = item.get("lock")
    if not item.get("approved") or not lock:
        return f"Order {desk.show(n)} is not approved and locked by the decision maker yet, so the work does not start."
    issue = gh.get_issue(n)
    if issue is None or issue["body"] != lock["body"] or issue["title"] != lock["title"]:
        return (f"Order {desk.show(n)} was changed after it was locked, with no reason given and no new approval from the decision "
                "maker. The work does not start, and this Order ends as failed.")
    return ""


# ====================================================================== GitHub writes left undone at the end: the to-do list (ADR-0021)


def todo_list(desk: Desk) -> list[dict]:
    try:
        data = json.loads(desk.todo_file.read_text())
    except (OSError, ValueError):
        return []
    return data if isinstance(data, list) else []


def put(desk: Desk, attempt: str | None, op: str, n: int, **what) -> None:
    """Comment on an Order (body) or label it (label); if the project repository may not be written now, put it on the to-do list."""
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


def closed_among(k, orders: set[int]) -> set[int]:
    """Which of SIA's own Orders are closed on GitHub now: one listing, and a look at each Order it left out, as a listing
    alone is no evidence (ADR-0036). Empty when GitHub does not answer: the next look finds them."""
    if not orders:
        return set()
    try:
        gh = Desk(k, retry=False).gh
        return {n for n in orders - {i["number"] for i in gh.list_issues() if i["state"] == "open"}
                if (gh.get_issue(n) or {}).get("state") == "closed"}
    except ConfigError:
        return set()


def catch_up(desk: Desk) -> int:
    """Do the GitHub writes on the to-do list again and drop the ones that work. Returns how many are left. The dispatcher calls it every round."""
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
                    body = f"SIA finished this Order ({t.get('attempt')}); closing it now."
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
    plain = {"close": "close", "comment": "comment"}
    what = ", ".join(f"{desk.show(desk.number(t))} {plain.get(t['op']) or 'label ' + t.get('label', '')}" for t in left)
    return f"{'' if desk.is_sia else desk.repo + ': '}Wrap-up writes not yet done on GitHub: {len(left)} ({what}). SIA keeps trying by itself."
