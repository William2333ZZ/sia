"""Replace "the part SIA can change" in the running home with the version in a given commit (Order #675).

`sia switch-sia <commit or tag>`: take the files in the seed's scope from the given commit (the list is
ownership.SEED_PATHS, the same one used when the seed was first stored) as a candidate, and run the same checks as a
normal swap (structure checks, the candidate's own checks, the self-change check). Only a pass stores it as a new
version and swaps it in; a fail swaps nothing. It refuses while a Run is going on (or paused halfway).
`sia switch-sia --back`: go back to the version before the switch (only current changes; no version is deleted).
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

from kernel import filelock, kernels, landing, ownership, publish, runs, version_flow, workflow_host
from kernel.records import COST_BASIS, now

REFUSED = "SIA was not switched: "


def _git(repo: Path, *args: str) -> str:
    r = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True)
    if r.returncode != 0:
        raise runs.Refused(f"{REFUSED}cannot read {args[-1]} in the repo: {(r.stderr or r.stdout).strip()[:200]}")
    return r.stdout.strip()


def _state_file(k) -> Path:
    return k.kernel_dir / "versions" / "switch-sia.json"


def _fetch(repo: Path, ref: str, dest: Path) -> str:
    """Take the files in the seed's scope from repo's commit ref into dest. Return the commit id."""
    sha = _git(repo, "rev-parse", "--verify", f"{ref}^{{commit}}")
    top = set(_git(repo, "ls-tree", "--name-only", sha).split("\n"))
    if "sia" not in top or _git(repo, "cat-file", "-t", f"{sha}:sia") != "tree":
        raise runs.Refused(f"{REFUSED}commit {sha[:8]} has no sia/ directory, so there is no SIA to switch to.")
    # The part SIA can change = every file in the commit the Kernel does not own. SEED_PATHS alone is not enough: after
    # a swap SIA added files itself (docs/goal.md and others), and its own checks read them.
    listed = _git(repo, "-c", "core.quotepath=off", "ls-tree", "-r", "--name-only", sha).split("\n")
    paths = [rel for rel in listed if rel and not ownership.is_kernel(rel)
             and not any(ownership.is_noise(part) for part in rel.split("/"))]
    archive = subprocess.run(["git", "-C", str(repo), "archive", "--format=tar", sha, "--", *paths], capture_output=True)
    if archive.returncode != 0:
        raise runs.Refused(f"{REFUSED}cannot take out {ref}: {archive.stderr.decode(errors='replace')[:200]}")
    done = subprocess.run(["tar", "-x", "-C", str(dest)], input=archive.stdout, capture_output=True)
    if done.returncode != 0:
        raise runs.Refused(f"{REFUSED}cannot unpack {ref}: {done.stderr.decode(errors='replace')[:200]}")
    return sha


def _repo_of(k, repo: str | None) -> Path:
    if repo:
        return Path(os.path.realpath(repo))
    remembered = kernels.state(k).get("repo")
    if remembered:
        return Path(remembered)
    root = kernels.git_root(kernels.RUNNING_ROOT)
    if root is None:
        raise runs.Refused(f"{REFUSED}it does not know which repo to take it from. Add --repo <path of the repo>.")
    return root


def _guard(k) -> tuple:
    """Take the lock and make sure no Run is going on or paused halfway. Return (config, adapter)."""
    cfg, adapter = k.config.startable(k)
    k.lock(f"{REFUSED}a Run is going on now (or the dispatcher is running). Wait for it to end, or stop it first with `sia stop`.")
    k.runs.recover()
    paused = [a for a in k.runs.all() if runs.is_pending(a)]
    if paused:
        raise runs.Refused(f"{REFUSED}Run {paused[0]['number']} is paused halfway. Finish it first with `sia resume`, "
                           "or abandon it with `sia abandon`.")
    return cfg, adapter


def command(k, ref: str | None, back: bool = False, repo: str | None = None) -> tuple[int, str]:
    try:
        cfg, adapter = _guard(k)
        if back:
            return _back(k)
        if not ref:
            raise runs.Refused(f"{REFUSED}name the commit or tag to switch to, for example `sia switch-sia v2`. "
                               "To go back one version, use --back.")
        return _forward(k, cfg, adapter, ref, _repo_of(k, repo))
    except runs.Refused as e:
        k.record.event("sia_switch_refused", None, ref=ref, back=back, reason=str(e))
        return runs.EXIT_REFUSED, str(e)


def _back(k) -> tuple[int, str]:
    st = version_flow.store(k)
    try:
        previous = json.loads(_state_file(k).read_text()).get("previous")
    except (OSError, ValueError):
        previous = None
    current = st.current()
    if previous not in st.numbers() or previous == current:
        raise runs.Refused(f"{REFUSED}there is no previous version to go back to.")
    st.set_current(previous)
    filelock.replace_text(_state_file(k), json.dumps({"previous": None}))
    k.record.event("sia_switched", None, by="decision_maker", back=True, version=previous, previous=current)
    publish.rolled_back(k, current, previous)
    return runs.EXIT_OK, (f"Back on version {previous} (version {current} was running). "
                          f"The next Run starts from version {previous}.")


def _forward(k, cfg, adapter, ref: str, repo: Path) -> tuple[int, str]:
    st = version_flow.store(k)
    if st.current() is None:
        code_dir = cfg.sia_code_dir or workflow_host.DEFAULT_SIA_CODE_DIR
        st.bootstrap(lambda dest: ownership.build_seed(dest, code_dir))
    base = st.current()
    number = len(k.runs.all()) + 1
    attempt_id = f"a-{number:04d}"
    tree = st.candidates / attempt_id / "tree"
    shutil.rmtree(tree.parent, ignore_errors=True)
    tree.mkdir(parents=True)
    try:
        sha = _fetch(repo, ref, tree)
    except BaseException:
        shutil.rmtree(tree.parent, ignore_errors=True)
        raise
    if st.same_as(tree, base):
        shutil.rmtree(tree.parent, ignore_errors=True)
        return runs.EXIT_OK, f"The running version {base} has the same content as {ref} ({sha[:8]}). There is nothing to switch."
    request = f"Switch SIA: {ref} ({sha[:8]})"
    note = f"Switch SIA: taken from {ref} (commit {sha[:8]}); swapped in by the decision maker with sia switch-sia."
    a = {
        "id": attempt_id, "number": number, "request": request, "status": "running", "reason": "",
        "spent_usd": "0", "cost_basis": COST_BASIS, "active_seconds": 0.0, "resumes": 0, "calls": [],
        "session_totals": {}, "history": [], "supervisor_pid": os.getpid(), "agent_pgid": None, "item": None,
        "workspace": str(k.home / "work" / attempt_id), "log_dir": str(k.runs_dir / attempt_id),
        "kind": "switch-sia", "phase": "verify", "base_version": base, "work_calls": 0,
        "code_dir": str(tree / "sia"), "change_note": note,
    }
    workspace = a["workspace"]
    k.record.event("attempt_started", attempt_id, request=request, workspace=workspace, item=None)
    k.runs.save(a)
    kernels.stamp(k, a)
    code, text = landing.drive(k, a, cfg, adapter)
    now_version = st.current()
    if now_version == base or not runs.is_succeeded(a):
        return code, f"{REFUSED}the checks failed, so the current version stays (still version {base}).\n{text}"
    filelock.replace_text(_state_file(k), json.dumps({"previous": base}))
    k.record.event(
        "sia_switched", attempt_id, by="decision_maker", ref=ref, commit=sha, version=now_version,
        previous=base, at=now(),
    )
    done = f"SIA switched: version {base} was replaced by version {now_version} (from {ref}, commit {sha[:8]}).\n"
    return code, done + "The next Run uses the new version. To go back one version: `sia switch-sia --back`."

