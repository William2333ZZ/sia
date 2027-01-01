"""The Kernel is stored by version, and switching it does not stop work (the protected Kernel; locked Order #88; ADR-0019).

- Kernel copies live in the Kernel store: <home>/kernel/kernels/<id>/, each a whole repo file tree (Kernel code, bin/sia,
  the copies of the docs and skills the Kernel holds). SIA's instances can neither read nor change them (the Kernel store is outside the sandbox).
- Each Run records which Kernel copy it uses when it starts (the Run state's kernel). Its supervisor starts from that copy, from start to end, resumes included
  (unless the guard went back from that copy meanwhile, taken_out):
  the orchestration protocol, sandbox and launch arguments, accounting, and the merge and checks of the version swap all go with the Run.
- `sia switch-kernel <version>` (the decision maker runs it in a terminal):
  - Same state format: a rolling switch. New Runs use the new Kernel, Runs in progress finish as before; the dispatcher moves to the
    new Kernel by itself next round (it restarts as the new Kernel's dispatcher and takes over the slots still running), with no stop in work.
  - Different state format: drain. No new Runs are dispatched; once the running ones have all ended or stopped halfway, swap in, then dispatch again.
  - `sia switch-kernel --back`: back to the previous copy.
- The state format (STATE_FORMAT) is the version of the format of the state files in the Kernel store. A new Kernel
that changes the format in a way an old one cannot read must add one,
  so the switch drains by itself, instead of letting two Kernels read and write the same state at once.
"""

from __future__ import annotations

import filecmp
import hashlib
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import time
from pathlib import Path

from kernel import filelock, kernel_box, runs
from kernel.records import Follower, follow

# State file format version. No change needed when only adding fields an old Kernel ignores; add one when an old Kernel can no longer read what is written.
STATE_FORMAT = 1
# The release this Kernel is. CHANGELOG.md's newest heading and the README's newest release say the same
# (tests.test_release).
VERSION = "0.4.0"
RUNNING_ROOT = Path(os.path.realpath(Path(__file__).parent.parent))  # which tree this process's code comes from
FORMAT_RE = re.compile(r"^STATE_FORMAT = (\d+)$", re.M)
# When the dispatcher moves to a new Kernel it restarts itself with its original command line (kernel/cli.py records it at start).
ARGV: list[str] = []
# What GitHub fills in when it makes an archive (.gitattributes): the commit, its tree, its branches and tags. The file as
# git has it is the second line; install.sh leaves the third in the folder it makes.
STAMP = "kernel/archived/commit"
UNFILLED = b"$Format:%H %T %D$\n"
INSTALLED = ".made-by-the-sia-installer"


class SwitchRefused(Exception):
    pass


def store(k) -> Path:
    return k.kernel_dir / "kernels"


def _state_file(k) -> Path:
    return store(k) / "current.json"


def state(k) -> dict:
    try:
        return json.loads(_state_file(k).read_text())
    except (OSError, ValueError):
        return {}


def save_state(k, st: dict) -> None:
    filelock.replace_text(_state_file(k), json.dumps(st, ensure_ascii=False, indent=1))


def path_of(k, kernel_id: str | None) -> Path | None:
    if not kernel_id:
        return None
    p = store(k) / kernel_id
    return p if (p / "kernel" / "supervisor.py").is_file() else None


def running_id(k) -> str | None:
    """Which copy in the Kernel store this process runs (None if it did not start from the store)."""
    root = store(k)
    if RUNNING_ROOT.parent == Path(os.path.realpath(root)):
        return RUNNING_ROOT.name
    return None


def current(k) -> str | None:
    return state(k).get("current")


class _TakenOut(Follower):
    KINDS = ("guard_rolled_back", "kernel_switched")

    def forget(self) -> None:
        self.ids: set[str] = set()

    def take(self, e: dict) -> None:
        self.ids.discard(e.get("kernel"))
        if e["event"] == "guard_rolled_back" and e.get("previous"):
            self.ids.add(e["previous"])


def taken_out(k, kernel_id: str | None) -> bool:
    """Whether the guard went back from this Kernel and nobody has put it in use again since."""
    return kernel_id in follow(k, _TakenOut).ids


def about() -> str:
    """Which release and which Kernel this process runs: `sia --version`, `sia doctor` and `sia status` say it.
    The bare number only for the release's own tag; other code adds "+<commit>", or "+unreleased" when its commit
    is unknown. A copy in the Kernel store is judged by the label stored with it (no git); a checkout asks git once."""
    try:
        label = json.loads((RUNNING_ROOT / ".sia-kernel.json").read_text())
    except (OSError, ValueError):
        label = None
    if isinstance(label, dict):
        tagged, commit = label.get("ref") == f"v{VERSION}" and not label.get("dirty"), label.get("commit")
        where = f"Kernel {RUNNING_ROOT.name}, in the Kernel store at {RUNNING_ROOT.parent}"
    else:
        tagged, commit = _archive() or _checkout()
        where = f"Kernel code at {RUNNING_ROOT}, outside the Kernel store"
    number = VERSION if tagged else f"{VERSION}+{commit[:8] if isinstance(commit, str) and commit else 'unreleased'}"
    return f"SIA {number} ({where})"


def entry() -> Path:
    """The bin/sia to name in a command a person will type: this code's own, or, for a copy in a home's Kernel store, the
    one of the checkout that home takes its Kernels from. A stored copy can be the broken Kernel they have to leave."""
    own = RUNNING_ROOT / "bin" / "sia"
    try:
        repo = json.loads((RUNNING_ROOT.parent / "current.json").read_text())["repo"]
    except (OSError, ValueError, KeyError, TypeError):
        return own
    theirs = Path(repo or RUNNING_ROOT) / "bin" / "sia"
    return theirs if theirs.is_file() else own


def archived(root: Path) -> tuple[str, str, str] | None:
    """For code from a GitHub archive, which has no git, as install.sh puts it in place: its commit, that commit's tree,
    and the name it is stored under. None for a checkout: git knows there."""
    try:
        m = re.match(r"([0-9a-f]{40}) ([0-9a-f]{40}) ?(.*)", (root / STAMP).read_text())
    except OSError:
        return None
    if not m or (root / ".git").exists():
        return None
    return m[1], m[2], f"v{VERSION}" if f"tag: v{VERSION}" in m[3].split(", ") else VERSION


def edited(root: Path) -> str:
    """git's id of the files of such code when they are no longer the ones of its commit, else empty."""
    now = tree_id(root, (INSTALLED, "__pycache__"), {root / STAMP: UNFILLED}).hex()
    return "" if now == archived(root)[1] else now


def tree_id(folder: Path, skip: tuple[str, ...] = (), content_of: dict[Path, bytes] = {}) -> bytes:
    """git's id of the files in folder, worked out from their content alone. content_of: what counts as a file's content
    in place of what it holds."""
    found = []
    for p in folder.iterdir():
        name, folder_mark = os.fsencode(p.name), b""
        if p.name in (".DS_Store", *skip):  # Finder leaves the first in a folder somebody opened
            continue
        if p.is_symlink():
            mode, content = b"120000", git_id(b"blob", os.fsencode(os.readlink(p)))
        elif p.is_dir():
            mode, content, folder_mark = b"40000", tree_id(p, skip, content_of), b"/"  # git sorts it as if its name ended so
        else:
            mode = b"100755" if p.stat().st_mode & 0o100 else b"100644"
            content = git_id(b"blob", content_of[p] if p in content_of else p.read_bytes())
        found.append((name + folder_mark, mode + b" " + name + b"\0" + content))
    return git_id(b"tree", b"".join(entry for _, entry in sorted(found)))


def git_id(kind: bytes, content: bytes) -> bytes:
    return hashlib.sha1(b"%s %d\0" % (kind, len(content)) + content).digest()


def _archive() -> tuple[bool, str] | None:
    """_checkout for code from an archive: whether it is the release's tag, unedited, and its commit."""
    known = archived(RUNNING_ROOT)
    return known and (known[2] == f"v{VERSION}" and not edited(RUNNING_ROOT), known[0])


def _checkout() -> tuple[bool, str | None]:
    """Code outside the store: whether it is a clean checkout of the release's tag, and its commit (None without git)."""
    if not (RUNNING_ROOT / ".git").exists():
        return False, None
    try:
        r = subprocess.run(["git", "-C", str(RUNNING_ROOT), "describe", "--tags", "--long", "--always", "--dirty",
                            "--abbrev=8", "--match", f"v{VERSION}"], capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        return False, None
    out = r.stdout.strip() if r.returncode == 0 else ""
    dirty = out.endswith("-dirty")
    out = out.removesuffix("-dirty")
    m = re.fullmatch(r"v.+-(\d+)-g([0-9a-f]+)", out)
    if m:
        return m.group(1) == "0" and not dirty, m.group(2)
    return False, out if re.fullmatch(r"[0-9a-f]{7,}", out) else None


def version_of(tree: Path) -> str | None:
    """A Kernel copy's release number, read from its source without running it; None for a Kernel before 0.1.0."""
    try:
        m = re.search(r'^VERSION = "([^"]+)"$', (tree / "kernel" / "kernels.py").read_text(), re.M)
    except OSError:
        return None
    return m.group(1) if m else None


def code_root(k, a: dict) -> Path:
    """Which code this Run's supervisor starts from: the copy recorded at start; without one (before #88), this process's own."""
    return path_of(k, a.get("kernel")) or RUNNING_ROOT


def stamp(k, a: dict) -> None:
    """A Run records which Kernel it uses, a new one or one whose Kernel the guard took out of use: the dispatcher dispatches by the
    current copy (in a rolling switch it may be newer than the dispatcher's own)."""
    kid = current(k) if path_of(k, current(k)) else running_id(k)
    if kid:
        a["kernel"] = kid
        k.runs.save(a)


def format_of(tree: Path) -> int:
    """A Kernel copy's state format: read STATE_FORMAT in its source (without running it). Kernels before #88 lack the file and count as 1."""
    try:
        m = FORMAT_RE.search((tree / "kernel" / "kernels.py").read_text())
    except OSError:
        return 1
    return int(m.group(1)) if m else 1


# ---------------------------------------------------------------- Storing a Kernel copy

def _git(repo: Path, *args: str) -> str:
    r = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True)
    if r.returncode != 0:
        raise SwitchRefused(f"cannot read {args[-1]} in the Kernel repo: {(r.stderr or r.stdout).strip()[:200]}")
    return r.stdout.strip()


def _safe(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "-", name).strip("-.")[:60] or "kernel"


def install_tree(k, kid: str, fill, meta: dict, verify=None) -> str:
    """Put a Kernel copy into the store: first in a temp folder, checked whole, then renamed in one step (a crash halfway
    only leaves the temp folder, cleaned next time).

    verify (optional): given a folder, returns an empty string or one problem. If given, a copy of the same name
    already stored must pass it to count (else refused, not overwritten);
    the new copy must pass it too before the rename. The Kernel Line uses it to check the approved fingerprint."""
    root = store(k)
    root.mkdir(parents=True, exist_ok=True)
    for stale in root.glob(".tmp-*"):
        kernel_box.remove(stale)  # the copy of a frozen tree is read-only until all of it is there
    if path_of(k, kid):
        problem = verify(path_of(k, kid)) if verify else ""
        if problem:
            raise SwitchRefused(f"the Kernel store already has a copy called {kid}, but {problem}")
        return kid
    tmp = root / f".tmp-{os.getpid()}-{kid}"
    shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir()
    fill(tmp)
    problem = verify(tmp) if verify else ""
    if problem:
        shutil.rmtree(tmp, ignore_errors=True)
        raise SwitchRefused(problem)
    if not (tmp / "kernel" / "supervisor.py").is_file() or not (tmp / "bin" / "sia").is_file():
        shutil.rmtree(tmp, ignore_errors=True)
        raise SwitchRefused(f"{meta.get('ref', kid)} does not look like a SIA Kernel (no kernel/supervisor.py or bin/sia).")
    meta = {**meta, "id": kid, "format": format_of(tmp), "stored_at": time.time()}
    (tmp / ".sia-kernel.json").write_text(json.dumps(meta, ensure_ascii=False))
    os.replace(tmp, root / kid)
    k.record.event("kernel_stored", None, kernel=kid, ref=meta.get("ref"), format=meta["format"])
    return kid


def git_root(path: Path) -> Path | None:
    r = subprocess.run(["git", "-C", str(path), "rev-parse", "--show-toplevel"], capture_output=True, text=True)
    return Path(os.path.realpath(r.stdout.strip())) if r.returncode == 0 else None


def _store_running(k) -> str:
    """On the first switch, store the running copy first (it is "the previous one"; Runs started before #88 count as its)."""
    if known := archived(RUNNING_ROOT):
        sha, _, name = known
        repo, edit = RUNNING_ROOT, edited(RUNNING_ROOT)
        dirty = f"-dirty-{edit[:8]}" if edit else ""  # each edit is a Kernel of its own
    elif repo := git_root(RUNNING_ROOT):
        sha = _git(repo, "rev-parse", "HEAD")
        dirty = "-dirty" if _git(repo, "status", "--porcelain", "--untracked-files=no") else ""
        name = _git(repo, "describe", "--tags", "--always", "HEAD")
    else:
        raise SwitchRefused("the running Kernel did not start from a git repo and is not in the Kernel store, so the Kernel cannot tell which copy it is.")
    kid = f"{_safe(name)}-{sha[:8]}{dirty}"

    def fill(tmp: Path) -> None:
        ignore = shutil.ignore_patterns(".git", "__pycache__", "*.pyc")
        for p in RUNNING_ROOT.iterdir():
            if p.name in (".git", INSTALLED):
                continue
            (shutil.copytree(p, tmp / p.name, ignore=ignore, symlinks=True) if p.is_dir()
             else shutil.copy2(p, tmp / p.name))
    return install_tree(k, kid, fill, {"ref": name, "commit": sha, "dirty": bool(dirty), "repo": str(repo)})


def _keep_running(k, repo: str | None = None) -> None:
    """The home's Kernel is the running copy, stored, unless the home has one already."""
    if not current(k):
        kid = _store_running(k)
        save_state(k, {"current": kid, "previous": None, "base": kid, "repo": state_repo(k, repo, kid)})


def keep_installed(k) -> bool:
    """Before a home starts work on an SIA that install.sh put in place: the home gets that Kernel as its own. The next
    install replaces the whole folder, and work must not go on with half its code from there; only `sia switch-kernel`
    gives the home another Kernel, so a home where another SIA is at work now keeps that one. Whether the home has just
    got it."""
    if current(k) or not archived(RUNNING_ROOT) or not k.config.real.is_file() or k.run_lock_held():
        return False
    with filelock.hold(store(k).parent / "kernels.lock"):
        _keep_running(k)
    return True


def _store_ref(k, repo: Path, ref: str) -> str:
    if archived(repo):
        raise SwitchRefused(f"{repo} holds one version only, with no git to get {ref} from. Install the version you want, then "
                            "run `sia switch-kernel` with no version. Or name a clone with --repo.")
    sha = _git(repo, "rev-parse", "--verify", f"{ref}^{{commit}}")
    kid = f"{_safe(ref)}-{sha[:8]}"

    def fill(tmp: Path) -> None:
        archive = subprocess.run(["git", "-C", str(repo), "archive", "--format=tar", sha],
                                 capture_output=True)
        if archive.returncode != 0:
            raise SwitchRefused(f"cannot get {ref}: {archive.stderr.decode(errors='replace')[:200]}")
        subprocess.run(["tar", "-x", "-C", str(tmp)], input=archive.stdout, check=True)
    return install_tree(k, kid, fill, {"ref": ref, "commit": sha, "repo": str(repo)})


# ---------------------------------------------------------------- Switching

def _running_runs(k) -> list[dict]:
    return [a for a in k.runs.all() if runs.is_running(a) and runs.driven(a)]


def _dispatcher_alive(k) -> bool:
    """Whether a dispatcher holds the run lock."""
    import fcntl
    f = k.kernel_dir / "supervisor.lock"
    if not f.exists():
        return False
    with open(f, "a") as fh:
        try:
            fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return True
        fcntl.flock(fh, fcntl.LOCK_UN)
    return False


def _runs_text(runs: list[dict]) -> str:
    return ", ".join(f"Run {a['number']} ({a['request'][:30]})" for a in runs)


def guard_state(k) -> dict | None:
    """Whether the guard (guard/, ADR-0023) is there lately: its recorded state if so, None if not. Only its state file is read."""
    f = k.kernel_dir / "guard" / "state.json"
    try:
        if time.time() - f.stat().st_mtime > 300:
            return None
        st = json.loads(f.read_text())
    except (OSError, ValueError):
        return None
    return st if isinstance(st, dict) else None


GUARD_LOCK_WAIT_SECONDS = 10


def stopped_by_sia(home: Path) -> bool:
    """Whether the guard's mark is there because of `sia stop`, and not of its own emergency stop. One that cannot be read counts
    as an emergency stop."""
    try:
        return json.loads((home / "kernel" / "guard" / "stopped").read_text())["by"] == "sia stop"
    except (OSError, ValueError, KeyError, TypeError):
        return False


def guard_renewal(k) -> str:
    """The command that gives this home the guard that came with its current Kernel; "" when it has that one, or none. The guard in a
    home is a copy that no switch touches, because it brings the old Kernel back when the new one fails."""
    copy, its = k.kernel_dir / "guard", (path_of(k, current(k)) or RUNNING_ROOT) / "guard"
    if not (copy / "__main__.py").exists():
        return ""
    _, other, missing = filecmp.cmpfiles(copy, its, [f.name for f in its.glob("*.py")])
    return shlex.join(["python3", str(its), "install", "--home", str(k.home)]) if other or missing else ""


def guard_mark_stopped(k) -> tuple[bool, str]:
    """Called before `sia stop` acts: if the guard is installed, leave the "stopped" mark it knows (the same one `guard stop` leaves).
    Otherwise, in a trial period, the guard would take "a person stopped it" for "the new Kernel crashed", roll back
    and restart dispatch. Without a guard, does nothing.
    Returns (whether the mark was left, one sentence to tell the person); (False, empty string) when not installed.
    Only a person's `sia service start` or `guard resume` removes the mark. The guard's own emergency stop stays what it is:
    only `guard resume` removes that one.

    As with `guard stop`: write the mark first, then wait for the guard's own lock for up to about 10 seconds (so a
    check in progress can finish); if it does not come, say so.
    The guard checks the mark again before a rollback or restart, so even without the lock it does not restart anything."""
    import fcntl
    d = k.kernel_dir / "guard"
    if not d.is_dir():
        return False, ""
    emergency = (d / "stopped").exists() and not stopped_by_sia(k.home)
    try:
        if not emergency:
            filelock.replace_text(d / "stopped", json.dumps({"at": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "by": "sia stop"}))
    except OSError as e:
        return False, (f"Note: the guard is installed, but the \"stopped\" mark was not written ({e.__class__.__name__}); "
                       "it may take this stop for a crash and roll back or restart.")
    waited = True
    try:
        with open(d / "guard.lock", "a") as own:
            deadline = time.monotonic() + GUARD_LOCK_WAIT_SECONDS
            while True:
                try:
                    fcntl.flock(own, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except OSError:
                    if time.monotonic() >= deadline:
                        waited = False
                        break
                    time.sleep(0.2)
    except OSError:
        waited = False
    resume = f"`python3 {d} resume --home {k.home}`"
    return True, ((f"The guard's emergency stop is still in force. A person lifts it with {resume}. " if emergency else
                   "The guard stands still too, so that it does not take this stop for a crash. It watches again after `sia service start`, "
                   f"which also starts SIA in the background, or after {resume}. ")
                  + ("" if waited else "(The guard's own lock did not come, so this stopped without waiting for a check in progress to finish.)"))


WOULD_START = (
    "import sys; sys.path.insert(0, sys.argv[1]); from kernel.supervisor import Kernel; "
    "k = Kernel(sys.argv[2]); k.config.startable(k)")
WOULD_START_SECONDS = 60


def would_start(k, target: Path) -> tuple[bool | None, str]:
    """Whether the Kernel stored at target would start on the Kernel config as it is now, and what it said when not.
    Its own code checks it, in a process of its own (as a worker starts from its Kernel's code); this process loads
    none of it. (None, "") when there is no answer: it timed out, did not start, or a signal ended it. False only when
    it exited non-zero; what it said is the last line it wrote, without the exception's name."""
    try:
        done = subprocess.run([sys.executable, "-I", "-c", WOULD_START, str(target), str(k.home)],
                              stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=WOULD_START_SECONDS)
    except (OSError, subprocess.SubprocessError):
        return None, ""
    if done.returncode < 0:
        return None, ""
    last = (done.stderr.strip().splitlines() or [""])[-1]
    return done.returncode == 0, re.sub(r"^[\w.]+(Error|Exception|Changed): ", "", last)


def switch(k, ref: str | None, back: bool = False, repo: str | None = None, good: bool = False,
           anyway: bool = False) -> tuple[int, str]:
    """`sia switch-kernel`. Returns (exit status, plain words). anyway: switch even when the target says it would not start
    on the Kernel config as it is now (--even-if-it-cannot-start)."""
    with filelock.hold(store(k).parent / "kernels.lock"):
        try:
            return _switch(k, ref, back, repo, good, anyway)
        except SwitchRefused as e:
            k.record.event("kernel_switch_refused", None, ref=ref, reason=str(e))
            return 2, f"The Kernel was not switched: {e}"


def _switch(k, ref, back, repo, good=False, anyway=False) -> tuple[int, str]:
    store(k).mkdir(parents=True, exist_ok=True)
    _keep_running(k, repo)
    st = state(k)
    old = st["current"]
    if good:
        try:
            target = json.loads((k.kernel_dir / "guard" / "state.json").read_text()).get("good")
        except (OSError, ValueError, AttributeError):
            target = None
        if not target or not path_of(k, target):
            raise SwitchRefused("the guard has not recorded a \"last good\" Kernel (it is not installed, has never run, "
                                "or that copy is no longer in the Kernel store). "
                                "To go back to the previous one, use `sia switch-kernel --back`.")
    elif back:
        target = st.get("previous")
        if not target or not path_of(k, target):
            raise SwitchRefused("there is no previous Kernel to go back to.")
    elif not (ref or repo or running_id(k)) and archived(RUNNING_ROOT):  # the SIA installed now
        target = _store_running(k)
        st["repo"] = str(RUNNING_ROOT)
    else:
        if not ref:
            raise SwitchRefused("say which version to switch to, for example `sia switch-kernel seed-launch-7`.")
        source = Path(os.path.realpath(repo or st.get("repo") or ""))
        if not repo and not st.get("repo"):
            raise SwitchRefused("no repo to take the Kernel from: add --repo <path of the Kernel repo>.")
        target = _store_ref(k, source, ref)
        st["repo"] = str(source)
    if target == old and not st.get("pending"):
        return 0, f"The running Kernel is already this copy ({old}); nothing to switch."
    # Going back (--back, --good) is never held up: that Kernel ran here before, an older one cannot answer the
    # question at all, and a way back that can be refused is no way back.
    if not (anyway or back or good):
        starts, said = would_start(k, store(k) / target)
        if not starts:
            raise SwitchRefused(
                f"the Kernel {target} would not start with the Kernel config as it is now: "
                + (said.rstrip("。.") or f"it gave no answer within {WOULD_START_SECONDS} seconds") + ". Change the config first "
                "(a Kernel ignores keys it does not know), or switch anyway with --even-if-it-cannot-start.")
    old_format, new_format = format_of(store(k) / old), format_of(store(k) / target)
    runs = _running_runs(k)
    if old_format == new_format or not runs:
        st.update(previous=old, current=target, pending=None, switched_at=time.time())
        save_state(k, st)
        k.record.event("kernel_switched", None, kernel=target, previous=old, mode="rolling" if runs else "idle")
        lines = [f"Switched the Kernel: {old} -> {target}. New Runs use the new Kernel."]
        if runs:
            lines.append(f"The {len(runs)} Runs in progress finish on the Kernel each started with: {_runs_text(runs)}.")
        if _dispatcher_alive(k):
            lines.append("The dispatcher moves to the new Kernel by itself next round (it takes over the running slots); no stop in work.")
        if old_format != new_format:
            lines.append(f"(The two Kernels' state formats differ: {old_format} -> {new_format}; no Run is running now, so it switched straight away.)")
        lines.append("To go back to the previous one: `sia switch-kernel --back`.")
        lines.append("The guard is in place: the new Kernel is on trial; if it does not start or its heartbeat stops, "
                     "it is rolled back to the last good copy. If the first few Runs all fail, it only alerts and does not roll back."
                     if guard_state(k) is not None else
                     "The guard is not in place: if the new Kernel goes wrong it is not rolled back by itself; "
                     "you must watch it yourself (how to install it: docs/operator-guide.md, Keep it running).")
        if renews := guard_renewal(k):
            lines += ["The guard in this home is not the one that came with this Kernel, and no switch renews it. To renew it:", f"    {renews}"]
        return 0, "\n".join(lines)
    st.update(pending={"target": target, "from": old, "since": time.time()})
    save_state(k, st)
    k.record.event("kernel_drain_started", None, kernel=target, previous=old, waiting=[a["id"] for a in runs])
    return 3, (f"The two Kernels' state formats differ ({old} is {old_format}, {target} is {new_format}), "
               "so it cannot switch while running; it drains instead: "
               f"no new Runs are dispatched until the {len(runs)} in progress finish or stop halfway: {_runs_text(runs)}. "
               "Once they have all stopped, the dispatcher swaps in the new Kernel by itself and dispatches again. "
               "If you do not want to wait, `sia stop` stops them halfway "
               "(after the swap, `sia resume` carries them on, still on the Kernel each started with).")


def state_repo(k, repo: str | None, base: str) -> str | None:
    if repo:
        return str(Path(os.path.realpath(repo)))
    try:
        return json.loads((store(k) / base / ".sia-kernel.json").read_text()).get("repo")
    except (OSError, ValueError):
        return None


def apply_pending(k) -> str | None:
    """Drained to the end (no Run running): swap in the copy that waits. Returns the id swapped in."""
    with filelock.hold(store(k).parent / "kernels.lock"):
        st = state(k)
        pending = st.get("pending")
        if not pending or _running_runs(k):
            return None
        st.update(previous=st.get("current"), current=pending["target"], pending=None, switched_at=time.time())
        save_state(k, st)
    k.record.event("kernel_switched", None, kernel=pending["target"], previous=pending["from"], mode="drained")
    return pending["target"]


def draining(k) -> bool:
    return bool(state(k).get("pending"))


def should_reexec(k) -> Path | None:
    """Whether the dispatcher should move to the current Kernel copy: if the current one is in the store and not the one it runs, returns its location."""
    cur = current(k)
    target = path_of(k, cur)
    if target is None or draining(k):
        return None
    if Path(os.path.realpath(target)) == RUNNING_ROOT:
        return None
    return target


def hand_over(argv: list[str], elsewhere: str = "") -> None:
    """One-off commands (status, inbox, accept ...) also run on the current Kernel copy's code: when they come in through the entry bin/sia
    and the entry is not the current Kernel, run the same command again with the current Kernel's bin/sia. Before, only serve switched (in the live run
    sia-run stayed on seed-launch-7; after switching to seed-launch-10, `sia status` was still the old code and did not show the new Kernel's notes).
    switch-kernel does not switch: if the new Kernel is broken, the entry must still be able to switch back. While
    draining (pending) it does not switch, like the dispatcher.
    elsewhere: how to write the commands of this home (doctor.elsewhere). A Kernel that is too old to say it below its answer, as a
    home may have after an update, gets it said above."""
    import argparse
    import sys
    pre = argparse.ArgumentParser(add_help=False)
    pre.add_argument("--home", default=os.environ.get("SIA_HOME"))
    pre.add_argument("cmd", nargs="?")
    known, _ = pre.parse_known_args(argv)
    if not known.home or known.cmd in ("switch-kernel", "demo", "-h", "--help") or (
            known.cmd is None and "--version" not in argv):
        return
    home = Path(known.home)
    kdir = home / "kernel"
    try:
        st = json.loads((kdir / "kernels" / "current.json").read_text())
    except (OSError, ValueError):
        return
    cur, pending = st.get("current"), st.get("pending")
    target = kdir / "kernels" / cur if isinstance(cur, str) and cur else None
    if pending or target is None or not (target / "kernel" / "supervisor.py").is_file() \
            or not (target / "bin" / "sia").is_file():
        return
    if Path(os.path.realpath(target)) == RUNNING_ROOT:
        return
    if known.cmd is None and version_of(target) is None:  # a Kernel before 0.1.0 has no --version: the entry answers
        print(f"{about()}\nThis home's current Kernel, {cur}, is older than 0.1.0 and has no version number.")
        sys.exit(0)
    clicked = known.cmd == "open" and "--clicked" in argv  # SIA among the person's apps (kernel/desktop.py)
    word, came_with = f"`sia {known.cmd}`", {"start": "start.py", "open": "console.py"}.get(known.cmd)
    if known.cmd == "open" and (clicked or "--app" in argv):
        word, came_with = "SIA among your apps" if clicked else "`sia open --app`", "desktop.py"
    if came_with and not (target / "kernel" / came_with).is_file():
        print(f"This home's current Kernel, {cur}, is older than {word}. Switch the home to a newer Kernel first "
              f"(`sia switch-kernel{'' if archived(RUNNING_ROOT) else ' <version>'}`)" + (
                  ", or use its own `sia doctor` and `sia project onboard`." if known.cmd == "start" else
                  ", then click SIA again." if clicked else "."))
        sys.exit(runs.EXIT_SAID if clicked else runs.EXIT_REFUSED)
    names = any(word.partition("=")[0] == "--agent" for word in argv)
    if known.cmd == "start" and names and "def take_over(" not in (target / "kernel" / "start.py").read_text(errors="replace"):
        print(f"This home's current Kernel, {cur}, is older than `sia start --agent` for a home that is there already. Switch the home to a "
              f"newer Kernel first (`sia switch-kernel{'' if archived(RUNNING_ROOT) else ' <version>'}`), then type this again.")
        sys.exit(runs.EXIT_REFUSED)
    doctor = target / "kernel" / "doctor.py"
    if elsewhere and not (doctor.is_file() and "def elsewhere(" in doctor.read_text(errors="replace")):
        print(f"{elsewhere}\n")
    sys.stdout.flush()
    sys.stderr.flush()
    os.execv(sys.executable, [sys.executable, str(target / "bin" / "sia"), *argv])


CHANGED_OVER = "SIA_CHANGED_OVER"  # in a dispatcher that worked as another Kernel until now: its process id


def reexec(k, target: Path, why: str) -> None:
    """Restart this dispatcher from the new Kernel with its original command line (same pid; the new process takes over the running slots)."""
    import sys
    k.record.event("dispatcher_reexec", None, kernel=target.name, why=why)
    sys.stdout.flush()
    sys.stderr.flush()
    os.execv(sys.executable, [sys.executable, str(target / "bin" / "sia"), *ARGV])
