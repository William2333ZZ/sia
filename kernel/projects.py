"""外部项目的 Run（受保护的内核，ADR-0025）：工作项指向一个登记过的项目，实现区是那个项目的副本，
检查跑登记的那条命令，过审后由内核推分支、开 PR、合并进项目仓库。不动 SIA 自己的版本，不做防砖化检查。

- 登记：内核配置 "projects": {"<名字>": {"repo": "所有者/仓库", "branch": "main", "check": ["npm", "test"]}}，
  只有决定方用 `sia project add` 写。没写 projects 时一切照旧。
- 指向：工作项带标签 project:<名字>。批准时锁定（items.json 的 lock 里记下 project），之后改标签不改归属。
- 真相：项目仓库在 GitHub 上的目标分支。内核在自己的存储里留一份裸仓库（只是取下来的缓存）。
- 凭据：只有内核推送、开 PR、合并（它现有的 GitHub 登录）。实例读得到 GitHub 登录的配置下（钥匙串开着），
  项目 Run 拒绝开工。
- 交回再碰就拒绝：改了 .github/、指向仓库外的符号链接、子模块。
- 同一项目并行：每个 Run 记下开工时的提交（base_commit）；合并时拿这个项目的锁，分支动过就三方合并
  （kernel/merge.py，和 ADR-0016 同一套），合不上或合后检查没过交回动手方。
"""

from __future__ import annotations

import io
import json
import os
import re
import shlex
import shutil
import subprocess
import tarfile
import tempfile
from dataclasses import dataclass
from pathlib import Path

from kernel import filelock, github_channel, merge, ownership, publish
from kernel.limits import ConfigError
from kernel.records import attempt_text, brief

KIND = "project"
LABEL_PREFIX = "project:"
BRANCH_PREFIX = "sia/"
EMPTY_TREE = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"
FAKE_PROGRAMS = ("fake", "fake-codex")

NAME_RE = re.compile(r"[a-z0-9][a-z0-9-]{0,39}")
REPO_RE = re.compile(r"[\w.-]+/[\w.-]+")
BRANCH_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._/-]{0,99}")
MAX_CHECK_ARGS = 20
MAX_CHECK_ARG = 500


@dataclass(frozen=True)
class Project:
    name: str
    repo: str
    branch: str
    check: tuple[str, ...]

    @property
    def check_text(self) -> str:
        return shlex.join(self.check)

    def orchestrator_field(self, empty: bool) -> dict:
        """编排输入里的 project 键（形状写死在 ADR-0025 第 2 节）。"""
        return {"name": self.name, "repo": self.repo, "branch": self.branch, "check": list(self.check),
                "check_text": self.check_text, "empty": bool(empty)}


# ====================================================================== 登记

def _branch_ok(b) -> bool:
    return (isinstance(b, str) and bool(BRANCH_RE.fullmatch(b)) and ".." not in b and not b.endswith((".lock", "/"))
            and "//" not in b and not b.startswith(BRANCH_PREFIX))


def _check_ok(c) -> bool:
    return (isinstance(c, list) and 0 < len(c) <= MAX_CHECK_ARGS
            and all(isinstance(x, str) and x and len(x) <= MAX_CHECK_ARG and "\0" not in x for x in c))


def registry(raw: dict) -> tuple[dict[str, Project], str]:
    """（登记的项目, 配置写错时的原因）。没写 projects 是 ({}, "")。写错了整份不用，项目的活都不派。"""
    projects = raw.get("projects") if isinstance(raw, dict) else None
    if projects is None:
        return {}, ""
    if not isinstance(projects, dict):
        return {}, "内核配置的 projects 要写成 {\"名字\": {...}}"
    out = {}
    for name, p in projects.items():
        if not isinstance(name, str) or not NAME_RE.fullmatch(name):
            return {}, f"项目名 {brief(repr(name), 40)} 不合格（小写字母、数字和连字符，最长 40 个字）"
        if not isinstance(p, dict) or not isinstance(p.get("repo"), str) or not REPO_RE.fullmatch(p["repo"]):
            return {}, f"项目 {name} 的 repo 要写成 \"所有者/仓库\""
        branch = p.get("branch", "main")
        if not _branch_ok(branch):
            return {}, f"项目 {name} 的 branch 不合格（不能以 {BRANCH_PREFIX} 开头，那是 SIA 交付用的分支）"
        if not _check_ok(p.get("check")):
            return {}, f"项目 {name} 的 check 要写成命令的参数列表，例如 [\"npm\", \"test\"]"
        out[name] = Project(name, p["repo"], branch, tuple(p["check"]))
    return out, ""


def _raw(k) -> dict:
    from kernel import workflow_host
    return workflow_host._raw_config(k)


def label_of(labels) -> str | None:
    """工作项标签里指向的项目名；没有 project: 标签是 None。"""
    for lab in labels or ():
        if isinstance(lab, str) and lab.startswith(LABEL_PREFIX):
            return lab[len(LABEL_PREFIX):]
    return None


def target_of(item: dict | None) -> str | None:
    """这张工作项属于哪个项目：锁定时记下的为准；锁定早于这项功能的，看现在的标签。"""
    if not item:
        return None
    if "project" in item:
        return item["project"]
    return label_of(item.get("labels"))


def not_dispatchable(k, item: dict) -> str:
    """指向项目、但现在不能派的原因（项目没登记、配置写错）；能派或不是项目的活返回空串。"""
    name = target_of(item)
    if name is None:
        return ""
    reg, problem = registry(_raw(k))
    if problem:
        return f"内核配置里的 projects 写错了（{problem}），项目的活都不派"
    if name not in reg:
        return f"指向的项目 {brief(name, 40)} 没有登记（`sia project add` 登记）"
    return ""


def add(k, name: str, repo: str, check: str, branch: str = "main") -> tuple[bool, str]:
    """决定方的 `sia project add`：写进内核配置（先写临时文件再改名）。"""
    try:
        argv = shlex.split(check or "")
    except ValueError as e:
        return False, f"没有登记：检查命令写得不对（{e}）。"
    raw = _raw(k)
    projects = dict(raw.get("projects") or {}) if isinstance(raw.get("projects"), dict) else {}
    projects[name] = {"repo": repo, "branch": branch, "check": argv}
    _, problem = registry({"projects": projects})
    if problem:
        return False, f"没有登记：{problem}。"
    raw["projects"] = projects
    filelock.replace_text(k.config_file, json.dumps(raw, ensure_ascii=False, indent=2))
    k.record.event("project_registered", None, project=name, repo=repo, branch=branch, check=argv)
    return True, (f"已登记项目 {name}：{repo} 的 {branch} 分支，检查命令 `{shlex.join(argv)}`。"
                  f"给工作项加标签 {LABEL_PREFIX}{name}，批准后就派给这个项目。")


def list_text(k) -> str:
    reg, problem = registry(_raw(k))
    if problem:
        return f"内核配置里的 projects 写错了：{problem}。项目的活都不派。"
    if not reg:
        return "还没有登记外部项目（`sia project add <名字> <所有者/仓库> --check \"<命令>\"`）。"
    return "登记的外部项目：\n" + "\n".join(
        f"- {p.name}：{p.repo} 的 {p.branch} 分支，检查命令 `{p.check_text}`，工作项标签 {LABEL_PREFIX}{p.name}"
        for p in reg.values())


def status_line(k) -> str:
    """`sia status` 里的一行：登记了哪些项目；指向没登记项目的已批准工作项不派。没写 projects、也没有这种单就是空串。"""
    from kernel import workflow_host
    reg, problem = registry(_raw(k))
    blocked = []
    for n, rec in sorted(workflow_host.Items(k.kernel_dir).load().items(), key=lambda kv: int(kv[0])):
        name = (rec.get("lock") or {}).get("project")
        if rec.get("approved") and name is not None and (problem or name not in reg):
            blocked.append(f"#{n}（指向 {name}）")
    if not reg and not problem and not blocked:
        return ""
    line = (f"内核配置里的 projects 写错了：{problem}。" if problem else
            "外部项目：" + ("、".join(f"{p.name}（{p.repo}）" for p in reg.values()) or "没有登记") + "。")
    if blocked:
        line += "指向没登记项目的已批准工作项不派：" + "、".join(blocked) + "（`sia project add` 登记后自动派）。"
    return line


# ====================================================================== 内核这边的 git

def _dir(k, name: str) -> Path:
    return k.kernel_dir / "state" / "projects" / name


def channel(k, p: Project) -> github_channel.GitHubChannel:
    """这个项目的 GitHub 通道。假 GitHub（测试）每个项目一份，放在内核存储里。"""
    gh = _raw(k).get("github") or {}
    if gh.get("kind") == "fake":
        return github_channel.Retrying(github_channel.FakeGitHub(_dir(k, p.name) / "fake-github.json"))
    if gh.get("kind") == "gh":
        return github_channel.Retrying(github_channel.GhGitHub(p.repo))
    raise ConfigError("内核配置里没有写 GitHub 通道，项目的活做不了。")


def _git(repo: Path, *args: str, cwd: Path | None = None, index: Path | None = None,
         work_tree: Path | None = None, stdin: str | None = None, binary: bool = False):
    env = {**os.environ, **publish.IDENTITY, "GIT_TERMINAL_PROMPT": "0"}
    if index is not None:
        env["GIT_INDEX_FILE"] = str(index)
    cmd = ["git", "-c", "core.hooksPath=/dev/null", "--git-dir", str(repo)] \
        + (["--work-tree", str(work_tree)] if work_tree else []) + list(args)
    try:
        p = subprocess.run(cmd, input=(stdin or "").encode(), capture_output=True, env=env, cwd=cwd,
                           timeout=publish.GIT_TIMEOUT_SECONDS)
    except subprocess.TimeoutExpired:
        raise ConfigError(f"git {args[0]} 在 {publish.GIT_TIMEOUT_SECONDS} 秒内没有做完（多半是连不上 GitHub）。") from None
    if p.returncode != 0:
        raise ConfigError(f"git {args[0]} 没有成功：{p.stderr.decode(errors='replace').strip()[-300:]}")
    return p.stdout if binary else p.stdout.decode()


def _mirror(k, p: Project) -> Path:
    repo = _dir(k, p.name) / "mirror.git"
    publish._init_repo(repo)
    return repo


def _remote(gh) -> tuple[str, tuple[str, ...]]:
    return gh.git_remote()


def fetch(k, p: Project, gh) -> str | None:
    """目标分支现在的头（取进内核的镜像）；分支还不存在（空仓库）是 None。"""
    repo = _mirror(k, p)
    url, auth = _remote(gh)
    if not _git(repo, *auth, "ls-remote", url, f"refs/heads/{p.branch}").strip():
        return None
    _git(repo, *auth, "fetch", "-q", "--no-tags", url, f"+refs/heads/{p.branch}:refs/remotes/origin/{p.branch}")
    return _git(repo, "rev-parse", f"refs/remotes/origin/{p.branch}").strip()


def _tree_of(repo: Path, commit: str | None) -> str:
    return _git(repo, "rev-parse", f"{commit}^{{tree}}").strip() if commit else EMPTY_TREE


def export(repo: Path, tree: str, dest: Path) -> None:
    """把镜像里的一棵树原样放成 dest 目录（dest 必须还不存在）。"""
    dest.mkdir(parents=True)
    if tree == EMPTY_TREE:
        return
    data = _git(repo, "archive", "--format=tar", tree, binary=True)
    with tarfile.open(fileobj=io.BytesIO(data)) as tar:
        tar.extractall(dest, filter="data")


def stage(repo: Path, src: Path) -> str:
    """把 src 目录按项目自己的 .gitignore 存成镜像里的一棵树（不带 .git、.sia 等内核名单里的杂项），返回树号。
    src 先复制进内核自己的临时目录再存，不在实例掌握的目录里跑 git。"""
    with tempfile.TemporaryDirectory(prefix="sia-project-") as tmp:
        copy = Path(tmp) / "tree"
        shutil.copytree(src, copy, symlinks=True, ignore=shutil.ignore_patterns(*ownership.NOISE))
        index = Path(tmp) / "index"
        _git(repo, "add", "-A", cwd=copy, index=index, work_tree=copy)
        return _git(repo, "write-tree", index=index).strip()


# ====================================================================== 候选里不许有的三类东西

def _outside_links(repo: Path, tree: str) -> list[str]:
    """树里指向仓库外的符号链接（绝对路径，或用 .. 走出仓库根）。只看会提交进去的，.gitignore 掉的不算。"""
    out = []
    for line in _git(repo, "ls-tree", "-r", tree).splitlines():
        meta, rel = line.split("\t", 1)
        mode, _, blob = meta.split()
        if mode != "120000":
            continue
        target = _git(repo, "cat-file", "blob", blob)
        resolved = os.path.normpath(os.path.join(os.path.dirname(rel), target))
        if os.path.isabs(target) or resolved == ".." or resolved.startswith("../"):
            out.append(rel)
    return sorted(out)


def shape_problems(repo: Path, base_tree: str, tree: str) -> str:
    """改了 .github/、有指向仓库外的符号链接、有子模块：返回大白话原因；没有返回空串。"""
    problems = []
    changed = _git(repo, "diff-tree", "-r", "--name-only", "--no-renames", base_tree, tree).split("\n")
    github = sorted(c for c in changed if c == ".github" or c.startswith(".github/"))
    if github:
        problems.append("改了 .github/ 下的文件（" + "、".join(github[:5]) + "）：内核推的分支会触发项目仓库里的"
                        " GitHub Actions，工作流能用到项目仓库的密钥，所以 SIA 不改它们")
    links = _outside_links(repo, tree)
    if links:
        problems.append("有指向仓库外的符号链接（" + "、".join(links[:5]) + "）")
    listed = _git(repo, "ls-tree", "-r", tree).splitlines()
    gitlinks = [line.split("\t", 1)[1] for line in listed if line.startswith("160000 ")]
    if gitlinks or any(line.endswith("\t.gitmodules") for line in listed):
        problems.append("有子模块（" + "、".join((gitlinks or [".gitmodules"])[:5]) + "）：会让内核去取别的仓库")
    return "；".join(problems)


# ====================================================================== 开工

def prepare(k, a: dict) -> bool:
    """version_flow.prepare 的最后一步：这张工作项指向项目，就把实现区换成项目目标分支的副本。返回是不是项目的活。"""
    from kernel import kernel_flow
    item = a.get("item")
    name = target_of(item)
    if name is None:
        return False
    reg, problem = registry(_raw(k))
    a["kind"] = KIND
    a.pop("kernel_visible", None)
    a["project"] = {"name": name}
    if kernel_flow.LABEL in (item.get("labels") or ()):
        a["project_refused"] = f"这张工作项同时标了 {kernel_flow.LABEL} 和 {LABEL_PREFIX}{name}，只能二选一"
        return True
    p = reg.get(name)
    if problem or p is None:
        a["project_refused"] = not_dispatchable(k, item)
        return True
    programs = set((a.get("programs") or {}).values()) or {str((_raw(k).get("agent") or {}).get("adapter"))}
    if k.keychain and not programs <= set(FAKE_PROGRAMS):
        a["project_refused"] = ("实例现在读得到钥匙串（也就持有你的 GitHub 登录，ADR-0010）："
                                "项目的活要求只有内核能推送，请先给 SIA 存 Claude Code 的专用登录（#22）")
        return True
    try:
        head = fetch(k, p, channel(k, p))
    except ConfigError as e:
        a["project_refused"] = f"取不到项目仓库 {p.repo} 的 {p.branch} 分支：{brief(str(e), 200)}"
        return True
    repo = _mirror(k, p)
    impl = Path(a["workspace"]) / "impl"
    shutil.rmtree(impl, ignore_errors=True)
    export(repo, _tree_of(repo, head), impl)
    a["project"] = {"name": name, "repo": p.repo, "branch": p.branch, "check": list(p.check),
                    "base_commit": head, "first_base": head}
    k.record.event("project_started", a["id"], project=name, repo=p.repo, base=head)
    return True


def orchestrator_field(k, a: dict) -> dict | None:
    pr = a.get("project") or {}
    if a.get("kind") != KIND or "check" not in pr:
        return None
    return Project(pr["name"], pr["repo"], pr["branch"], tuple(pr["check"])).orchestrator_field(
        empty=pr.get("base_commit") is None)


def check_command(a: dict) -> tuple[str, ...] | None:
    """项目 Run 的检查命令（登记的那一条，开工时记下）；不是项目的 Run 是 None。"""
    pr = a.get("project") or {}
    return tuple(pr["check"]) if a.get("kind") == KIND and pr.get("check") else None


def _project(a: dict) -> Project:
    pr = a["project"]
    return Project(pr["name"], pr["repo"], pr["branch"], tuple(pr["check"]))


# ====================================================================== 一次项目 Run

def drive(k, a: dict, cfg, adapter) -> tuple[int, str]:
    """version_flow.drive 在 kind == "project" 时转到这里。返回（退出码, 大白话报告）。"""
    from kernel import supervisor as sv
    if a.get("project_refused"):
        a["phase"] = "done"
        k._finish(a, "failed", a["project_refused"].rstrip("。") + "。")
        return sv.EXIT_FAILED, attempt_text(a)
    if a.get("phase", "work") == "work":
        code, text = k._drive(a, cfg, adapter)
        if a["status"] != "succeeded":
            return code, text
        outcome = _after_review(k, a, sv)
        if outcome == "again":
            return drive(k, a, cfg, adapter)
        if outcome is not None:
            return outcome
    if a.get("phase") == "project_land":
        with filelock.hold(_dir(k, a["project"]["name"]) / "land.lock"):
            outcome = _land(k, a, cfg, sv)
        if outcome == "again":
            return drive(k, a, cfg, adapter)
        return outcome
    return sv.EXIT_FAILED, attempt_text(a)


def _after_review(k, a: dict, sv):
    """过审之后：存成候选的树，查三类不许有的东西，没改动就直接结束，否则进入合并这一段。"""
    p = _project(a)
    repo = _mirror(k, p)
    impl = Path(a["workspace"]) / "impl"
    base_tree = _tree_of(repo, a["project"]["base_commit"])
    tree = stage(repo, impl)
    problem = shape_problems(repo, base_tree, tree)
    if problem:
        if a.get("project_shape_handed_back") or a.get("merge_rounds", 0) >= _max_hand_backs():
            return _reject(k, a, sv, f"候选{problem}（已经交回动手方改过一次，仍然这样）"
                           if a.get("project_shape_handed_back") else f"候选{problem}")
        a["project_shape_handed_back"] = True
        k.record.event("project_shape_handed_back", a["id"], reason=brief(problem, 300))
        _hand_back(k, a, impl, a["project"]["base_commit"],
                   f"【内核说明：候选里有不许有的东西】{problem}。实现区现在是你交出的样子：请把这些撤掉，"
                   "其余照旧，再交把关方审查。再有一次，内核就拒绝交付。", copy_all=True)
        return "again"
    if tree == base_tree:
        a["phase"] = "done"
        k.record.event("no_candidate", a["id"], project=p.name)
        k._finish(a, "succeeded", (a.get("reason") or "").rstrip("。")
                  + f"。实现区和开工时的项目相比没有任何改动，项目仓库 {p.repo} 不变。")
        return sv.EXIT_OK, attempt_text(a)
    note = Path(a["workspace"]) / "review" / "change-note.md"
    a["change_note"] = note.read_text(errors="replace")[:20000] if note.is_file() and not note.is_symlink() else ""
    a["project"]["candidate_tree"] = tree
    a["phase"] = "project_land"
    k._save(a)
    return None


def _max_hand_backs() -> int:
    from kernel import version_flow
    return version_flow.MAX_HAND_BACKS


def _land(k, a: dict, cfg, sv):
    """拿着这个项目的锁：对着目标分支现在的头合并（动过就三方合并）、跑检查、推分支、开 PR、合并。"""
    p = _project(a)
    pr = a["project"]
    repo = _mirror(k, p)
    try:
        gh = channel(k, p)
        head = fetch(k, p, gh)
        if head is None and pr["base_commit"] is not None:
            return _reject(k, a, sv, f"项目仓库 {p.repo} 的 {p.branch} 分支不见了")
        if head is None:
            head = _initial_commit(k, p, gh, repo)
    except ConfigError as e:
        return _pause(k, a, sv, f"连不上项目仓库 {p.repo}：{brief(str(e), 200)}。网络好了 `sia resume` 接着交付")
    base_tree, head_tree = _tree_of(repo, pr["base_commit"]), _tree_of(repo, head)
    final = pr["candidate_tree"]
    merged = False
    with tempfile.TemporaryDirectory(prefix="sia-project-land-") as tmp:
        t = Path(tmp)
        if head_tree != base_tree:
            for name, tree in (("base", base_tree), ("ours", final), ("theirs", head_tree)):
                export(repo, tree, t / name)
            conflicts = merge.merge_trees(t / "base", t / "ours", t / "theirs", t / "merged")
            if conflicts:
                if a.get("merge_rounds", 0) >= _max_hand_backs():
                    return _reject(k, a, sv, f"和 {p.branch} 上别的改动合不上（" + "、".join(conflicts[:5])
                                   + f"），已经交回动手方 {_max_hand_backs()} 次，不再交回")
                k.record.event("project_merge_conflict", a["id"], paths=conflicts[:20], head=head)
                _hand_back(k, a, t / "merged", head,
                           f"【内核说明：合并冲突】你做这一项的同时，{p.branch} 上已经合进了别的改动，"
                           "下面这些文件两边都改了、合不上：" + "、".join(conflicts) +
                           "。实现区现在是新的分支头加上你的改动，冲突的地方留着标记。请解决冲突，"
                           "别人的改动一行都不能丢，再交把关方审查。")
                return "again"
            final = stage(repo, t / "merged")
            merged = True
        if final == head_tree:
            return _done(k, a, sv, f"{p.branch} 上已经是这次的改动，没有要合并的。")
        export(repo, final, t / "final")
        kind, failure = _checks(k, a, cfg, sv, t / "final")
    if kind in ("stopped", "time_limit"):
        return _pause(k, a, sv, sv.STOPPED_REASON if kind == "stopped" else k._time_reason(cfg.limits),
                      status="stopped" if kind == "stopped" else "limit_reached")
    if failure:
        if merged and a.get("merge_rounds", 0) < _max_hand_backs():
            with tempfile.TemporaryDirectory(prefix="sia-project-land-") as tmp:
                export(repo, final, Path(tmp) / "merged")
                _hand_back(k, a, Path(tmp) / "merged", head,
                           f"【内核说明：合并后的检查没过】你做这一项的同时，{p.branch} 上合进了别的改动。"
                           f"合在一起之后检查（`{p.check_text}`）没过：\n\n{failure}\n\n"
                           "实现区现在是新的分支头加上你的改动。请照新的样子调整，让检查通过，再交把关方审查。")
            return "again"
        return _reject(k, a, sv, failure)
    try:
        number = _deliver(k, a, p, gh, repo, head, final)
    except ConfigError as e:
        return _pause(k, a, sv, f"交付到项目仓库 {p.repo} 没有成功：{brief(str(e), 200)}。`sia resume` 接着交付")
    return _done(k, a, sv, f"已合并进项目仓库 {p.repo} 的 {p.branch} 分支（PR #{number}）。")


def _initial_commit(k, p: Project, gh, repo: Path) -> str:
    """空仓库（目标分支还不存在）：先推一个空的起点提交建出分支，这样 PR 才有目标。"""
    url, auth = _remote(gh)
    sha = _git(repo, "commit-tree", EMPTY_TREE, stdin="起点（SIA 建的空提交）\n").strip()
    _git(repo, *auth, "push", "-q", url, f"{sha}:refs/heads/{p.branch}")
    k.record.event("project_branch_created", None, project=p.name, branch=p.branch, commit=sha)
    return fetch(k, p, gh) or sha


def _checks(k, a: dict, cfg, sv, tree: Path) -> tuple[str, str]:
    """在沙箱里对要合进去的那棵树跑登记的检查命令。和 SIA 自改的候选检查同一个做法（version_flow._verify）。"""
    import signal
    import time
    from kernel import candidate_checks, workflow_host
    timeout, problem = candidate_checks.timeout_from(workflow_host._raw_config(k))
    if problem:
        return "finished", problem
    k._clear_stop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, k._on_signal)
    a.update(status="running", reason="", supervisor_pid=os.getpid())
    k._save(a)
    k.record.event("candidate_checks_started", a["id"], project=a["project"]["name"])
    start, base = time.monotonic(), a["active_seconds"]
    lim = cfg.limits

    def time_left() -> float:
        return float(lim.per_attempt_seconds) - (base + time.monotonic() - start)

    kind, failure = ("time_limit", "") if time_left() <= 0 else candidate_checks.run(k, a, tree, timeout, time_left)
    a["active_seconds"] = base + time.monotonic() - start
    k._clear_stop()
    if kind == "finished" and not failure:
        k.record.event("candidate_checks_passed", a["id"])
    return kind, failure


def _title(a: dict) -> str:
    item = a.get("item") or {}
    title = a.get("pr_title") or (f"{item.get('title', '')}" if item else a["request"])
    return brief(f"SIA：{title}（{a['id']}）", 120)


def _body(k, a: dict, p: Project) -> str:
    item = a.get("item") or {}
    sia_repo = (_raw(k).get("github") or {}).get("repo")
    ref = f"{sia_repo}#{item['number']}" if sia_repo and item else (f"#{item['number']}（SIA 的工作项）" if item else "没有")
    programs = a.get("programs") or {}
    lines = [a.get("change_note") or "（把关方没有写变更说明）", "", "---", "",
             f"- 对应的工作项：{ref}",
             f"- 动手方：{programs.get('implementer', '未知')}；把关方：{programs.get('reviewer', '未知')}",
             f"- 第 {a['number']} 次 Run（{a['id']}），从 {p.branch} 的 {str(a['project'].get('first_base') or '空仓库')[:12]} 出发",
             f"- 检查命令 `{p.check_text}`：内核在沙箱里对要合进去的这棵树跑过，通过",
             "- 这个 PR 由 SIA 内核推送、开出和合并；实例不持有这个仓库的推送权。"]
    if a.get("pr_body"):
        lines += ["", "## 动手方写的 PR 说明", "", a["pr_body"]]
    return "\n".join(lines)[:publish.COMMENT_LIMIT]


def _deliver(k, a: dict, p: Project, gh, repo: Path, head: str, tree: str) -> int:
    url, auth = _remote(gh)
    sha = _git(repo, "commit-tree", tree, "-p", head, stdin=f"{_title(a)}\n").strip()
    branch = f"{BRANCH_PREFIX}{a['id']}"
    _git(repo, *auth, "push", "-q", "--force", url, f"{sha}:refs/heads/{branch}")
    number = gh.find_pr(branch)
    body = _body(k, a, p)
    if number is None or (gh.get_pr(number) or {}).get("state") != "open":
        number = gh.open_pr(_title(a), body, branch, p.branch)
    else:
        gh.edit_pr(number, _title(a), body)
    a["project"].update(pr=number, head=sha)
    k._save(a)
    k.record.event("project_pr_opened", a["id"], project=p.name, pr=number, branch=branch)
    gh.merge_pr(number, sha, _title(a), f"工作项检查通过，SIA 内核合并（{a['id']}）")
    a["project"]["merged"] = True
    k._save(a)
    k.record.event("project_pr_merged", a["id"], project=p.name, pr=number)
    return number


def _hand_back(k, a: dict, content: Path, new_base: str | None, note: str, copy_all: bool = False) -> None:
    """交回动手方：新现场的实现区 = 新的起点（new_base）上放进 content 的内容，干活一段从头再走。
    copy_all：content 原样搬进去（连同 .gitignore 掉的依赖目录，例如 node_modules），用于“撤掉不许有的东西”。"""
    from kernel import workflow_host
    p = _project(a)
    repo = _mirror(k, p)
    rounds = a.get("merge_rounds", 0) + 1
    a["merge_rounds"] = rounds
    ws = Path(a["workspace"]).parent / f"{a['id']}-merge{rounds}"
    shutil.rmtree(ws, ignore_errors=True)
    export(repo, _tree_of(repo, new_base), ws / "impl")
    (ws / "review").mkdir(parents=True)
    for key in ("op_memo", "merged"):
        a.pop(key, None)
    a["project"].update(base_commit=new_base)
    a["project"].pop("candidate_tree", None)
    a.update(phase="work", workspace=str(ws), history=[], merge_note=note)
    k._save(a)
    workflow_host.ensure_workspace(k, a)  # 基线：新的起点，所以审查副本里是这次 Run 的全部改动
    impl = ws / "impl"
    if copy_all:
        for child in list(impl.iterdir()):
            if child.name != ".git":
                shutil.rmtree(child) if child.is_dir() and not child.is_symlink() else child.unlink()
        for child in content.iterdir():
            if child.name in (".git", ".sia"):
                continue
            dest = impl / child.name
            if child.is_dir() and not child.is_symlink():
                shutil.copytree(child, dest, symlinks=True)
            else:
                shutil.copy2(child, dest, follow_symlinks=False)
        return
    base_files, new_files = merge.files(impl), merge.files(content)
    for rel in merge.changed(base_files, new_files):
        target = impl / rel
        if rel in new_files:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(new_files[rel])
        else:
            target.unlink(missing_ok=True)


def _done(k, a: dict, sv, text: str):
    a["phase"] = "done"
    k._finish(a, "succeeded", (a.get("reason") or "做完了").rstrip("。") + "。" + text)
    return sv.EXIT_OK, attempt_text(a)


def _reject(k, a: dict, sv, why: str):
    a["phase"] = "done"
    why = brief(why, 1500).rstrip("。")
    pr = (a.get("project") or {}).get("pr")
    if pr and not a["project"].get("merged"):
        try:
            channel(k, _project(a)).close_pr(pr, f"没有合并：{why}。")
        except ConfigError as e:
            k.record.event("project_pr_failed", a["id"], error=brief(str(e), 300))
    k.record.event("project_candidate_rejected", a["id"], project=a["project"]["name"], reason=brief(why, 500))
    k._finish(a, "failed", f"{why}。所以没有交付，项目仓库 {a['project'].get('repo', '')} 不变。")
    return sv.EXIT_FAILED, attempt_text(a)


def _pause(k, a: dict, sv, reason: str, status: str = "stopped"):
    k._finish(a, status, reason)
    return sv.EXIT_PAUSED, attempt_text(a) + "\n" + sv._next_steps(status)
