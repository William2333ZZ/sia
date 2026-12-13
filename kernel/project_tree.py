"""The Kernel's own git for external projects (protected Kernel, ADR-0025).

Every git call here runs isolated (`_ISOLATE`: no global or system config, no hooks, no filters). The Kernel keeps
a bare mirror of each registered project and fetches its target branch into it (`fetch`); it writes a directory into
a tree (`stage`) and a tree back into a directory (`export`) itself, refusing paths that would leave the directory or
collide; `merge_trees` merges in the mirror; `shape_problems` says what a candidate may not contain. `Project` is a
registered project; `channel` is its GitHub channel.
"""

from __future__ import annotations

import errno
import os
import re
import shlex
import subprocess
import tempfile
import unicodedata
from dataclasses import dataclass
from pathlib import Path

from kernel import desks, github_channel, launcher, publish, zone_copy
from kernel.limits import ConfigError
from kernel.records import brief


EMPTY_TREE = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"


@dataclass(frozen=True)
class Project:
    name: str
    repo: str
    branch: str
    check: tuple[str, ...]
    own_queue: bool = False  # 单提在项目自己的仓库（ADR-0027）；默认提在 SIA 仓库、用标签指过去
    goal: str = ""  # 这个项目要做成什么样：分诊 Agent 拿它判后续单（ADR-0022）。只有决定方写，不从项目仓库里读
    line: str | None = None  # the installed Line its Runs run on; None follows the home's "line" (line_of)

    @property
    def check_text(self) -> str:
        return shlex.join(self.check)

    def orchestrator_field(self, empty: bool) -> dict:
        """编排输入里的 project 键（形状写死在 ADR-0025 第 2 节）。"""
        return {"name": self.name, "repo": self.repo, "branch": self.branch, "check": list(self.check),
                "check_text": self.check_text, "empty": bool(empty)}


# ====================================================================== 内核这边的 git（不读全局和系统配置）

class BadTree(Exception):
    """项目仓库里的树落不成目录（路径不安全等）：不是网络问题，重试也没用。"""


class NoBranch(Exception):
    """登记的分支在项目仓库里不存在，而仓库不是空的（多半是分支名登记错了）：重试也没用。"""


def show(path: str) -> str:
    """给人看、写记录用的路径：不是 UTF-8 的字节写成 \\xNN（原样的代理字符写不进记录文件）。"""
    return path.encode("utf-8", "surrogateescape").decode("utf-8", "backslashreplace")


def listed(paths) -> str:
    return "、".join(brief(show(p), 80) for p in list(paths)[:5])


# 所有项目相关的 git 调用都带这些：不读全局 / 系统的配置和属性、不用全局忽略文件、不跑钩子、不换行转换。
# 仓库里的 .gitattributes 只在 merge-tree 和 ls-files 时可能被读到；过滤器的驱动只能来自配置，这里一个都没有。
_ISOLATE = ("-c", "core.hooksPath=/dev/null", "-c", "core.attributesFile=/dev/null", "-c", "core.excludesFile=/dev/null",
            "-c", "core.fsmonitor=false", "-c", "core.autocrlf=false", "-c", "core.symlinks=true",
            "-c", "core.quotePath=false", "-c", "core.precomposeUnicode=false",
            "-c", "core.ignorecase=false")


def _env(index: Path | None) -> dict[str, str]:
    env = {key: v for key, v in os.environ.items() if not key.startswith("GIT_")}
    env.update(publish.IDENTITY, GIT_TERMINAL_PROMPT="0", GIT_CONFIG_GLOBAL="/dev/null", GIT_CONFIG_NOSYSTEM="1",
               GIT_ATTR_NOSYSTEM="1")
    if index is not None:
        env["GIT_INDEX_FILE"] = str(index)
    return env


def _proxy() -> str:
    return os.environ.get("https_proxy") or os.environ.get("HTTPS_PROXY") or launcher.PROXY_URL


def git(repo: Path, *args: str, cwd: Path | None = None, index: Path | None = None, work_tree: Path | None = None,
         stdin: bytes | str | None = None, binary: bool = False, ok: tuple[int, ...] = (0,), network: bool = False):
    extra = ("-c", f"http.proxy={_proxy()}") if network else ()
    cmd = ["git", *_ISOLATE, *extra, "--git-dir", str(repo)] + (["--work-tree", str(work_tree)] if work_tree else []) \
        + list(args)
    data = stdin.encode(errors="surrogateescape") if isinstance(stdin, str) else (stdin or b"")
    try:
        p = subprocess.run(cmd, input=data, capture_output=True, env=_env(index), cwd=cwd,
                           timeout=publish.GIT_TIMEOUT_SECONDS)
    except subprocess.TimeoutExpired:
        raise ConfigError(f"git {publish.verb(args)} 在 {publish.GIT_TIMEOUT_SECONDS} 秒内没有做完"
                          "（多半是连不上 GitHub）。") from None
    if p.returncode not in ok:
        raise ConfigError(f"git {publish.verb(args)} 没有成功：{p.stderr.decode(errors='replace').strip()[-300:]}")
    return (p.returncode, p.stdout) if ok != (0,) else (p.stdout if binary else p.stdout.decode(errors="surrogateescape"))


def project_dir(k, name: str) -> Path:
    return k.kernel_dir / "state" / "projects" / name


def channel(k, p: Project) -> github_channel.GitHubChannel:
    """这个项目的 GitHub 通道。假 GitHub（测试）每个项目一份，放在内核存储里。
    Changes to its code and PRs ask GitHub first whether the repo is private (_PrivateRepo); writes on its issues are
    checked by the desk (desks._PrivateOnly)."""
    raw = k.config.raw()
    gh = raw.get("github") or {}
    if gh.get("kind") == "fake":
        fake = github_channel.FakeGitHub(project_dir(k, p.name) / "fake-github.json", p.repo, github_channel.allowlist(raw))
        return github_channel.Retrying(_PrivateRepo(fake, p.repo))
    if gh.get("kind") == "local":
        return _PrivateRepo(github_channel.LocalGitHub(project_dir(k, p.name) / "local-queue.json"), p.repo)
    if gh.get("kind") == "gh":
        real = github_channel.GhGitHub(p.repo, tell_elsewhere=True, allow=github_channel.allowlist(raw))
        return github_channel.Retrying(_PrivateRepo(real, p.repo))
    raise ConfigError("内核配置里没有写 GitHub 通道，项目的活做不了。")


class _PrivateRepo:
    """A project repo's channel that asks GitHub, right before each change to the repo's code or PRs, whether the
    repo is still private, and refuses (desks.NotPrivate) when it isn't: a branch, a PR's text or its review notes on
    a public repo are published to everyone. Pushes go through push, which asks the same (must_be_private)."""

    WRITES = ("open_pr", "edit_pr", "pr_comment", "merge_pr", "close_pr")

    def __init__(self, chan, repo: str) -> None:
        self._chan, self._repo_name = chan, repo  # not "inner": desks strips Retrying through that name

    def must_be_private(self) -> None:
        try:
            private = self._chan.visibility()["private"]
        except (ConfigError, KeyError, ValueError) as e:
            raise ConfigError(f"查不出 {self._repo_name} 是不是私有仓库（{brief(str(e), 150)}），先不往它写") from None
        if not private:
            raise desks.NotPrivate(f"{self._repo_name} 现在是公开仓库")

    def __getattr__(self, name):
        attr = getattr(self._chan, name)
        if name not in self.WRITES:
            return attr

        def write(*args, **kwargs):
            self.must_be_private()
            return attr(*args, **kwargs)
        return write


def push(gh, repo: Path, sha: str, ref: str, force: bool = False) -> None:
    """Push sha to ref of the project repo, after asking GitHub again that the repo is private."""
    gh.must_be_private()
    url, auth = gh.git_remote()
    git(repo, *auth, "push", "-q", *(["--force"] if force else []), url, f"{sha}:{ref}", network=True)


def public_reason(p: Project) -> str:
    return (f"项目仓库 {p.repo} 现在是公开仓库：内核不往公开仓库推分支、开 PR、合并（那等于对外发布），这次 Run 停在这里等人处理。"
            "把仓库设回私有后 `sia resume` 接着交付；不交付了就 `sia abandon <第几次>`")


def mirror(k, p: Project) -> Path:
    repo = project_dir(k, p.name) / "mirror.git"
    if not (repo / "HEAD").exists():
        repo.mkdir(parents=True, exist_ok=True)
        git(repo, "init", "-q", "--bare")
        git(repo, "config", "core.ignorecase", "false")  # init 在不分大小写的盘上会写成 true
    return repo


def project_refs(k, p: Project, gh) -> set[str]:
    """项目仓库里现有的全部引用名；空仓库是空集。"""
    return set(remote_refs(*gh.git_remote(), repo=mirror(k, p)))


def remote_refs(url: str, auth: tuple[str, ...] = (), repo: Path | None = None) -> dict[str, str]:
    """{ref name: commit} in the repo at url ({} when it is empty), asked from git dir `repo`, else from a throwaway
    one so nothing of the Kernel's is made just to look."""
    with tempfile.TemporaryDirectory(prefix="sia-ls-remote-") as tmp:
        if repo is None:
            repo = Path(tmp)
            git(repo, "init", "-q", "--bare")
        out = git(repo, *auth, "ls-remote", url, network=True)
    return {name: sha for sha, name in (line.split("\t", 1) for line in out.splitlines() if "\t" in line)}


def seed_branch(k, p: Project, src: Path, commit: str) -> None:
    """A local queue's project that starts from a directory on this machine: its commit becomes p's branch in the
    Kernel's local repo. Only while that branch is not there (ConfigError otherwise): nothing is overwritten."""
    gh = channel(k, p)
    gh.must_be_private()
    repo = Path(gh.git_remote()[0])
    git(repo, "fetch", "-q", "--no-tags", str(src), commit)
    git(repo, "update-ref", f"refs/heads/{p.branch}", commit, "")


def shares_history(k, p: Project, src: Path, head: str, tip: str) -> bool:
    """Is the directory src (HEAD at head) the same project as p's branch in the Kernel's local repo (at tip)?
    Yes when one of the two commits is an ancestor of the other, as far as either repository knows it."""
    remote = channel(k, p).look_remote()
    own = src / ".git" if (src / ".git").exists() else src
    asks = [(own, tip, head)] + ([(Path(remote[0]), head, tip)] if remote else [])  # (repository, older, newer)
    return any(git(repo, "merge-base", "--is-ancestor", older, newer, ok=(0, 1, 128))[0] == 0
               for repo, older, newer in asks)


def reachable(k, a: dict) -> bool:
    """这次项目 Run 的仓库现在连得上吗：git 列得出引用、GitHub 的接口也答话（都不取东西）。
    派活进程在自己续做因连不上而停下的项目 Run 之前问（ADR-0033）。"""
    try:
        p = project(a)
        gh = channel(k, p)
        project_refs(k, p, gh)
        gh.visibility()
    except Exception:  # noqa: BLE001 —— 哪里不对都算没连上
        return False
    return True


def missing_branch(p: Project, refs: set[str]) -> str:
    """登记的分支不在、仓库却不是空的：说明原因；没问题（在，或真是空仓库）返回空串。"""
    if not refs or f"refs/heads/{p.branch}" in refs:
        return ""
    heads = sorted(x[len("refs/heads/"):] for x in refs if x.startswith("refs/heads/"))
    return f"分支 {p.branch} 不存在，仓库里有 {listed(heads) or '别的引用，但没有分支'}"


def fetch(k, p: Project, gh) -> str | None:
    """目标分支现在的头（取进内核的镜像）。仓库里一个引用都没有（真的空仓库）是 None；
    有别的引用却没有登记的分支，抛 NoBranch——不许当成空仓库，往里推一个孤立的起点。"""
    refs = project_refs(k, p, gh)
    if not refs:
        return None
    problem = missing_branch(p, refs)
    if problem:
        raise NoBranch(problem)
    repo = mirror(k, p)
    url, auth = gh.git_remote()
    git(repo, *auth, "fetch", "-q", "--no-tags", url, f"+refs/heads/{p.branch}:refs/remotes/origin/{p.branch}",
         network=True)
    return git(repo, "rev-parse", f"refs/remotes/origin/{p.branch}").strip()


def tree_of(repo: Path, commit: str | None) -> str:
    return git(repo, "rev-parse", f"{commit}^{{tree}}").strip() if commit else EMPTY_TREE


def _entries(repo: Path, tree: str) -> list[tuple[str, str, str]]:
    """树里的每一项（模式, 对象号, 路径），递归到底。"""
    out = []
    for rec in git(repo, "ls-tree", "-r", "-z", "--full-tree", tree).split("\0"):
        if rec:
            meta, path = rec.split("\t", 1)
            mode, _, sha = meta.split()
            out.append((mode, sha, path))
    return out


def _safe_rel(path: str) -> bool:
    parts = path.split("/")
    return bool(path) and not path.startswith("/") and all(
        x not in ("", ".", "..") and not is_own(x) for x in parts)


def _normal(path: str) -> str:
    """不分大小写、不分 Unicode 组合方式的盘（macOS 的 APFS）上，两个路径是不是同一个：归一后相同就是。"""
    return unicodedata.normalize("NFC", unicodedata.normalize("NFD", path).casefold())


def collisions(paths) -> list[str]:
    """落到盘上会互相覆盖的路径：任何一级目录或文件，归一后同名、写法却不同，或同一个名字既是文件又是目录。"""
    seen: dict[str, tuple[str, bool]] = {}  # 归一后的路径 → （原来的写法, 是不是目录）
    bad = set()
    for path in paths:
        parts = path.split("/")
        for i in range(1, len(parts) + 1):
            part, is_dir = "/".join(parts[:i]), i < len(parts)
            key = _normal(part)
            if key not in seen:
                seen[key] = (part, is_dir)
            elif seen[key] != (part, True) or not is_dir:  # 只有"同一个目录"可以再次出现
                bad |= {seen[key][0], part}
    return sorted(bad)


# 树里的路径本身落不了盘（名字不合文件系统的要求、重名、上级不是目录……）：重试也没用。别的（盘满之类）照常抛出。
_PATH_ERRORS = {errno.EILSEQ, errno.EINVAL, errno.ENAMETOOLONG, errno.EEXIST, errno.ENOTDIR, errno.EISDIR,
                errno.ELOOP, errno.ENOENT}


def _place(target: Path, root: str, path: str, mode: str, content: bytes) -> None:
    os.makedirs(target.parent, exist_ok=True)
    if os.path.realpath(target.parent) != os.path.join(root, os.path.dirname(path)).rstrip("/"):
        raise BadTree(f"树里 {listed([path])} 的上级目录不是普通目录")
    if mode == "160000":
        os.mkdir(target)
    elif mode == "120000":
        os.symlink(content, os.fsencode(target))  # 目标名已经存在会失败，不会覆盖
    else:  # 只新建，绝不顺着已有的符号链接写
        fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, "wb") as f:
            f.write(content)
            os.fchmod(fd, 0o755 if mode == "100755" else 0o644)


def export(repo: Path, tree: str, dest: Path) -> None:
    """把镜像里的一棵树逐字节、逐模式放成 dest 目录（dest 必须还不存在）：普通文件、可执行位、符号链接都原样；
    子模块条目放成空目录。不经 git archive / checkout，所以不受 .gitattributes（export-ignore、换行、过滤器）影响。
    这段在沙箱外跑：先查整棵树的路径，再写；写的时候只新建、不跟随符号链接，写不到 dest 外面。"""
    entries = _entries(repo, tree)
    for _, _, path in entries:
        if not _safe_rel(path):
            raise BadTree(f"树里有不安全的路径 {listed([path])}")
    clash = collisions([path for _, _, path in entries])
    if clash:
        raise BadTree(f"树里有只差大小写或 Unicode 写法、落到盘上会互相覆盖的路径（{listed(clash)}）")
    dest.mkdir(parents=True)
    blobs = [sha for mode, sha, _ in entries if mode != "160000"]
    data = git(repo, "cat-file", "--batch", stdin="\n".join(blobs) + "\n", binary=True) if blobs else b""
    contents, pos = {}, 0
    for sha in blobs:
        nl = data.index(b"\n", pos)
        header = data[pos:nl].split()
        size = int(header[2])
        contents[sha] = data[nl + 1:nl + 1 + size]
        pos = nl + 1 + size + 1
    root = os.path.realpath(dest)
    for mode, sha, path in entries:
        try:
            _place(dest / path, root, path, mode, contents.get(sha, b""))
        except (OSError, ValueError) as e:
            if isinstance(e, OSError) and e.errno not in _PATH_ERRORS:
                raise
            raise BadTree(f"树里的 {listed([path])} 落不了盘（{getattr(e, 'strerror', None) or e}）") from None


def is_own(name: str) -> bool:
    """项目 Run 里唯一不算项目内容的名字：.git、.sia（不分大小写）。候选存成树、把关方的审查副本、实现区指纹
    都用这一条（ADR-0025）：推出去的树里改动的每个路径，把关方都看得到。"""
    return _normal(name) in (".git", ".sia")  # 盘上当成同一个名字的（.SIA、.ſia）也算


def ignore_own(_dir: str, names: list[str]) -> set[str]:
    return {n for n in names if is_own(n)}


def _ignored(repo: Path, copy: Path, dirs: list[str]) -> set[str]:
    """这些目录里，被项目自己的 .gitignore 忽略的。"""
    # 前面加 ./：冒号开头的名字才不会被当成路径规格的特殊写法。
    _, out = git(repo, "check-ignore", "--no-index", "-z", "--stdin", cwd=copy, work_tree=copy,
                  stdin="".join(f"./{d}\0" for d in dirs), ok=(0, 1))
    return {x[2:] for x in out.decode(errors="surrogateescape").split("\0") if x}


def _copy_candidate(repo: Path, src: Path, copy: Path, tracked) -> dict[str, str]:
    """把 src 一层一层复制成 copy，返回 {路径: "file" / "link"}（名字和盘上的写法一字不差）。
    被忽略、里面又没有已跟踪文件的目录（node_modules 之类）整个不复制；管道、套接字之类跳过；不跟随符号链接。"""
    holding = {"/".join(p.split("/")[:i]) for p in tracked for i in range(1, p.count("/") + 1)}
    def closed(dirs: list[str]) -> set[str]:
        return _ignored(repo, copy, dirs) - holding
    found = zone_copy.copy_tree(src, copy, skip=is_own, closed=closed)
    return {path: what for path, what in found.items() if what != "odd"}


def _hash_files(repo: Path, root: Path, paths: list[str]) -> dict[str, str]:
    """一批文件按原样（不跑过滤器）存进镜像：{路径: 对象号}。"""
    plain = [p for p in paths if "\n" not in p and "\r" not in p]  # --stdin-paths 按行读，还会吃掉行尾的 CR
    out = {}
    if plain:  # 前面加 ./：引号开头的名字才不会被当成转义写法
        shas = git(repo, "hash-object", "-w", "--no-filters", "--stdin-paths", cwd=root,
                    stdin="".join(f"./{p}\n" for p in plain)).split()
        out = dict(zip(plain, shas, strict=True))
    for p in paths:
        if p not in out:
            out[p] = git(repo, "hash-object", "-w", "--no-filters", "--", p, cwd=root).strip()
    return out


def stage(repo: Path, src: Path, base_tree: str = EMPTY_TREE) -> str:
    """把 src 目录存成镜像里的一棵树，返回树号。索引先读成 base_tree：已跟踪的文件照样跟踪（被 .gitignore 了也不丢）；
    只有新出现、又被项目自己的 .gitignore 忽略的不进。文件按原样存（--no-filters），模式只分可执行与否，符号链接存链接本身。
    src 先复制进内核自己的临时目录再存，不在实例掌握的目录里跑 git。"""
    with tempfile.TemporaryDirectory(prefix="sia-project-") as tmp:
        copy = Path(tmp) / "tree"
        index = Path(tmp) / "index"
        git(repo, "read-tree", base_tree, index=index)
        tracked = {}
        for rec in git(repo, "ls-files", "-z", "-s", index=index).split("\0"):
            if rec:
                meta, path = rec.split("\t", 1)
                tracked[path] = meta.split()[0]
        found = _copy_candidate(repo, src, copy, tracked)
        new = [x for x in git(repo, "ls-files", "-z", "--others", "--exclude-standard", index=index,
                               cwd=copy, work_tree=copy).split("\0") if x]
        info, keep = [], []
        for path, mode in tracked.items():
            if mode == "160000" or not _safe_rel(path):
                continue  # 子模块条目、内核自己的目录：照基点原样
            if path in found:
                keep.append(path)
            else:
                info.append(f"0 {'0' * 40}\t{path}")
        keep += [x for x in new if x not in tracked and x in found and _safe_rel(x)]
        shas = _hash_files(repo, copy, [p for p in keep if found[p] == "file"])
        for path in keep:
            if found[path] == "link":
                sha = git(repo, "hash-object", "-w", "--no-filters", "--stdin",
                           stdin=os.fsencode(os.readlink(copy / path))).strip()
                info.append(f"120000 {sha}\t{path}")
            else:
                mode = "100755" if os.lstat(copy / path).st_mode & 0o111 else "100644"
                info.append(f"{mode} {shas[path]}\t{path}")
        if info:
            git(repo, "update-index", "-z", "--index-info", index=index, stdin="\0".join(info) + "\0")
        return git(repo, "write-tree", index=index).strip()


def candidate_tree(k, a: dict, src: Path) -> str:
    """src（实现区，或内核手里的一份副本）作为这次 Run 的候选，存成的树。"""
    repo = mirror(k, project(a))
    return stage(repo, src, tree_of(repo, a["project"]["base_commit"]))


def merge_trees(repo: Path, base: str, ours: str, theirs: str) -> tuple[str, list[str]]:
    """在镜像里把 ours 相对 base 的改动合到 theirs 上（git merge-tree，模式和符号链接都保留）。
    返回（合出来的树, 合不上的路径）；合不上时树里留着冲突标记。"""
    if not _git_can_merge(repo):
        return _merge_trees_old_git(repo, base, ours, theirs)
    code, out = git(repo, "merge-tree", "--write-tree", "-z", "--name-only", "--no-messages",
                     f"--merge-base={base}", ours, theirs, ok=(0, 1))
    parts = out.decode(errors="surrogateescape").split("\0")
    return parts[0], ([x for x in parts[1:] if x] if code == 1 else [])


def _git_can_merge(repo: Path) -> bool:
    """merge-tree --merge-base 要 git 2.40；服务器上常见的是 2.34。"""
    m = re.search(r"(\d+)\.(\d+)", git(repo, "version"))
    return bool(m) and (int(m[1]), int(m[2])) >= (2, 40)


def _merge_trees_old_git(repo: Path, base: str, ours: str, theirs: str) -> tuple[str, list[str]]:
    """git 太旧时的三方合并：只在索引里做，不落工作区、不看 .gitattributes。不认改名：改了名又改了内容的算合不上。"""
    with tempfile.TemporaryDirectory(prefix="sia-project-merge-") as tmp:
        index, conflicts = Path(tmp) / "index", []
        git(repo, "read-tree", "-i", "-m", "--aggressive", base, ours, theirs, index=index)
        stages: dict[str, dict[int, tuple[str, str]]] = {}
        for row in git(repo, "ls-files", "-u", "-z", index=index).split("\0"):
            if row:
                head, path = row.split("\t", 1)
                mode, sha, n = head.split()
                stages.setdefault(path, {})[int(n)] = (mode, sha)
        taken = {x for x in git(repo, "ls-files", "-z", index=index).split("\0") if x}
        for path, at in stages.items():
            mine, yours = at.get(2), at.get(3)
            keep = mine or yours
            if mine and yours and mine[0].startswith("100") and yours[0].startswith("100"):
                clean, sha = _merge_blobs(repo, Path(tmp), at.get(1), mine, yours)
                was = at[1][0] if 1 in at else mine[0]
                keep = (yours[0] if mine[0] == was else mine[0], sha)
                if not clean:
                    conflicts.append(path)
            else:
                conflicts.append(path)
            parts = path.split("/")
            blocked = any(x.startswith(path + "/") for x in taken) or \
                any("/".join(parts[:i]) in taken - set(stages) for i in range(1, len(parts)))
            rows = f"0 {'0' * 40}\t{path}\0" + (f"{keep[0]} {keep[1]} 0\t{path}\0" if keep and not blocked else "")
            git(repo, "update-index", "-z", "--index-info", stdin=rows, index=index)
        return git(repo, "write-tree", index=index).strip(), sorted(conflicts)


def _merge_blobs(repo: Path, tmp: Path, base, mine, yours) -> tuple[bool, str]:
    """（合上了没有, 合出来的内容）。合不上的留着冲突标记；二进制合不上就留动手方那份。"""
    files = []
    for name, entry in (("ours", mine), ("base", base), ("theirs", yours)):
        files.append(tmp / name)
        files[-1].write_bytes(git(repo, "cat-file", "blob", entry[1], binary=True) if entry else b"")
    code, out = git(repo, "merge-file", "-p", "-L", "ours", "-L", "base", "-L", "theirs", *map(str, files),
                     ok=tuple(range(256)))
    if code > 127:
        return False, mine[1]
    return code == 0, git(repo, "hash-object", "-w", "--no-filters", "--stdin", stdin=out).strip()


# ====================================================================== 候选里不许有的三类东西

def _changed(repo: Path, base_tree: str, tree: str) -> set[str]:
    return {x for x in git(repo, "diff-tree", "-r", "-z", "--name-only", "--no-renames", base_tree, tree).split("\0")
            if x}


def tree_problems(repo: Path, tree: str) -> str:
    """整棵树里第一版不支持的东西（不管是谁加的）：会互相覆盖的路径、目标含 .. 或以 / 开头的符号链接、子模块。没有返回空串。"""
    entries = _entries(repo, tree)
    problems = []
    clash = collisions([path for _, _, path in entries])
    if clash:
        problems.append(f"有只差大小写或 Unicode 写法、落到盘上会互相覆盖的路径（{listed(clash)}）")
    links = []
    for mode, sha, path in entries:
        if mode == "120000":
            target = os.fsdecode(git(repo, "cat-file", "blob", sha, binary=True))
            if target.startswith("/") or ".." in target.split("/"):
                links.append(path)
    if links:
        problems.append(f"有目标以 / 开头或含 .. 的符号链接（{listed(sorted(links))}）：第一版只许指向仓库里、往下走的链接")
    subs = sorted(path for mode, _, path in entries if mode == "160000" or path == ".gitmodules")
    if subs:
        problems.append(f"有子模块（{listed(subs)}）：会让内核去取别的仓库")
    return "；".join(problems)


def shape_problems(repo: Path, base_tree: str, tree: str) -> str:
    """要交付的树里不许有的：相对 base_tree 改了 .github/；整棵树里有 tree_problems 列的东西。返回大白话原因；没有返回空串。"""
    github = sorted(c for c in _changed(repo, base_tree, tree) if _normal(c.split("/", 1)[0]) == ".github")
    problems = []
    if github:
        problems.append(f"改了 .github/ 下的文件（{listed(github)}）：内核推的分支会触发项目仓库里的"
                        " GitHub Actions，工作流能用到项目仓库的密钥，所以 SIA 不改它们")
    rest = tree_problems(repo, tree)
    return "；".join([*problems, *([rest] if rest else [])])


def project(a: dict) -> Project:
    pr = a["project"]
    return Project(pr["name"], pr["repo"], pr["branch"], tuple(pr["check"]))
