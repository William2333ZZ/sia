"""把运行中的主目录里“SIA 可改的那部分”换成指定提交里的版本（任务单 #675）。

`sia switch-sia <提交或标签>`：从给定提交取出种子范围内的文件（名单同 ownership.SEED_PATHS，
和第一次存种子时是同一份），当作候选版本，走和普通换版一样的检查（结构检查、候选自带检查、防砖化检查），
通过才存成新的一版并换上；没过不换。有 Run 在进行（或停在半路）时拒绝。
`sia switch-sia --back`：回到换之前的那一版（只改 current，版本都不删）。
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

from kernel import filelock, kernels, ownership, publish, supervisor as sv, version_flow
from kernel.records import now

REFUSED = "没有换 SIA："


def _git(repo: Path, *args: str) -> str:
    r = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True)
    if r.returncode != 0:
        raise sv.Refused(f"{REFUSED}读不到仓库里的 {args[-1]}：{(r.stderr or r.stdout).strip()[:200]}")
    return r.stdout.strip()


def _state_file(k) -> Path:
    return k.kernel_dir / "versions" / "switch-sia.json"


def _fetch(repo: Path, ref: str, dest: Path) -> str:
    """从 repo 的提交 ref 取出种子范围内的文件放进 dest；返回提交号。"""
    sha = _git(repo, "rev-parse", "--verify", f"{ref}^{{commit}}")
    top = set(_git(repo, "ls-tree", "--name-only", sha).split("\n"))
    if "sia" not in top or _git(repo, "cat-file", "-t", f"{sha}:sia") != "tree":
        raise sv.Refused(f"{REFUSED}提交 {sha[:8]} 里没有 sia/ 目录，没有可换的 SIA。")
    paths = [rel for rel in ownership.SEED_PATHS if _git(repo, "ls-tree", "--name-only", sha, rel)]
    archive = subprocess.run(["git", "-C", str(repo), "archive", "--format=tar", sha, "--", *paths], capture_output=True)
    if archive.returncode != 0:
        raise sv.Refused(f"{REFUSED}取不出 {ref}：{archive.stderr.decode(errors='replace')[:200]}")
    raw = Path(tempfile.mkdtemp(prefix="sia-switch-raw-"))
    try:
        subprocess.run(["tar", "-x", "-C", str(raw)], input=archive.stdout, check=True)
        ignore = shutil.ignore_patterns(*ownership.NOISE)
        for rel in paths:
            src = raw / rel
            if src.is_dir():
                shutil.copytree(src, dest / rel, ignore=ignore)
            elif src.is_file():
                (dest / rel).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, dest / rel)
    finally:
        shutil.rmtree(raw, ignore_errors=True)
    return sha


def _repo_of(k, repo: str | None) -> Path:
    if repo:
        return Path(os.path.realpath(repo))
    remembered = kernels.state(k).get("repo")
    if remembered:
        return Path(remembered)
    root = kernels._git_root(kernels.RUNNING_ROOT)
    if root is None:
        raise sv.Refused(f"{REFUSED}不知道从哪个仓库取：请加 --repo <仓库的路径>。")
    return root


def _guard(k) -> tuple:
    """拿锁、确认没有 Run 在进行或停在半路。返回（配置, 适配器）。"""
    cfg, adapter = k._config()
    k._lock(f"{REFUSED}现在有 Run 在进行（或派活进程在运行）。请等它结束，或先用 `sia stop` 叫停。")
    k._recover()
    paused = [a for a in k._attempts() if a["status"] in sv.PENDING]
    if paused:
        raise sv.Refused(f"{REFUSED}第 {paused[0]['number']} 次尝试停在半路。请先用 `sia resume` 续做完，或用 `sia abandon` 放弃。")
    return cfg, adapter


def command(k, ref: str | None, back: bool = False, repo: str | None = None) -> tuple[int, str]:
    try:
        cfg, adapter = _guard(k)
        if back:
            return _back(k)
        if not ref:
            raise sv.Refused(f"{REFUSED}要写明换成哪个提交或标签，例如 `sia switch-sia v2`；回上一版用 --back。")
        return _forward(k, cfg, adapter, ref, _repo_of(k, repo))
    except sv.Refused as e:
        k.record.event("sia_switch_refused", None, ref=ref, back=back, reason=str(e))
        return sv.EXIT_REFUSED, str(e)


def _back(k) -> tuple[int, str]:
    st = version_flow.store(k)
    try:
        previous = json.loads(_state_file(k).read_text()).get("previous")
    except (OSError, ValueError):
        previous = None
    current = st.current()
    if previous not in st.numbers() or previous == current:
        raise sv.Refused(f"{REFUSED}没有上一版可以回去。")
    st.set_current(previous)
    filelock.replace_text(_state_file(k), json.dumps({"previous": None}))
    k.record.event("sia_switched", None, by="decision_maker", back=True, version=previous, previous=current)
    publish.rolled_back(k, current, previous)
    return sv.EXIT_OK, f"已回到第 {previous} 版（原来运行的是第 {current} 版）。下一次 Run 从第 {previous} 版开始。"


def _forward(k, cfg, adapter, ref: str, repo: Path) -> tuple[int, str]:
    st = version_flow.store(k)
    if st.current() is None:
        code_dir = cfg.sia_code_dir or sv.DEFAULT_SIA_CODE_DIR
        st.bootstrap(lambda dest: ownership.build_seed(dest, code_dir))
    base = st.current()
    number = len(k._attempts()) + 1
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
        return sv.EXIT_OK, f"运行的第 {base} 版和 {ref}（{sha[:8]}）里的内容一样，没有要换的。"
    request = f"换 SIA：{ref}（{sha[:8]}）"
    note = f"换 SIA：取自 {ref}（提交 {sha[:8]}）；由决定方用 sia switch-sia 换上。"
    a = {
        "id": attempt_id, "number": number, "request": request, "status": "running", "reason": "",
        "spent_usd": "0", "cost_basis": sv.COST_BASIS, "active_seconds": 0.0, "resumes": 0, "calls": [],
        "session_totals": {}, "history": [], "supervisor_pid": os.getpid(), "agent_pgid": None, "item": None,
        "workspace": str(k.home / "work" / attempt_id), "log_dir": str(k.runs_dir / attempt_id),
        "kind": "switch-sia", "phase": "verify", "base_version": base, "work_calls": 0,
        "code_dir": str(tree / "sia"), "change_note": note,
    }
    workspace = a["workspace"]
    k.record.event("attempt_started", attempt_id, request=request, workspace=workspace, item=None)
    k._save(a)
    kernels.stamp(k, a)
    code, text = version_flow.drive(k, a, cfg, adapter)
    now_version = st.current()
    if now_version == base or a.get("status") != "succeeded":
        return code, f"{REFUSED}检查没过，运行版本不变（仍是第 {base} 版）。\n{text}"
    filelock.replace_text(_state_file(k), json.dumps({"previous": base}))
    k.record.event(
        "sia_switched", attempt_id, by="decision_maker", ref=ref, commit=sha, version=now_version,
        previous=base, at=now(),
    )
    done = f"已换 SIA：第 {base} 版换成第 {now_version} 版（取自 {ref}，提交 {sha[:8]}）。\n"
    return code, done + "下一次 Run 用新版。要回到上一版：`sia switch-sia --back`。"

