"""外部项目的 Run（ADR-0025）：工作项标 project:<名字>，实现区是那个项目的副本，检查跑登记的命令，
过审后内核推分支、开 PR、合并进项目仓库；SIA 自己的版本不动。

只用假智能体和假 GitHub（每个项目一份，在内核存储里）。一条命令重跑：python3 -m unittest tests.test_projects -v
"""

from __future__ import annotations

import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

from kernel import projects, workflow_host
from kernel.github_channel import FakeGitHub
from tests.test_parallel import Case as ParallelCase, impl_writes

CHECK = "sh -c 'test -f app.txt'"


def git(cwd: Path, *args: str) -> str:
    env = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t",
           "GIT_COMMITTER_EMAIL": "t@t", "GIT_CONFIG_GLOBAL": "/dev/null"}
    return subprocess.run(["git", "-c", "init.defaultBranch=main", *args], cwd=cwd, env=env, check=True,
                          capture_output=True, text=True).stdout


class Case(ParallelCase):
    def project_gh(self, name: str = "front") -> FakeGitHub:
        return FakeGitHub(self.home.kernel / "state" / "projects" / name / "fake-github.json")

    def remote(self, name: str = "front") -> Path:
        return self.project_gh(name)._repo()

    def seed(self, files: dict[str, str], name: str = "front") -> None:
        """项目仓库里已有的内容：一个提交，推到 main。"""
        with tempfile.TemporaryDirectory() as d:
            work = Path(d)
            git(work, "init", "-q")
            for rel, text in files.items():
                (work / rel).parent.mkdir(parents=True, exist_ok=True)
                (work / rel).write_text(text)
            git(work, "add", "-A")
            git(work, "commit", "-q", "-m", "项目原有的")
            git(work, "push", "-q", str(self.remote(name)), "HEAD:refs/heads/main")

    def files_on_main(self, name: str = "front") -> dict[str, str]:
        repo = self.remote(name)
        listed = git(repo, "--git-dir", str(repo), "ls-tree", "-r", "--name-only", "main").split()
        return {rel: git(repo, "--git-dir", str(repo), "show", f"main:{rel}") for rel in listed}

    def register(self, name: str = "front", check: str = CHECK) -> None:
        r = self.home.sia("project", "add", name, "someone/sia-front", "--check", check)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def file_for(self, name: str = "front", title: str = "做首页") -> int:
        n = self.home.gh.create_issue(title, "验收条件：有 app.txt。", labels=(f"project:{name}",))
        r = self.home.sia("approve", str(n))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return n

    def versions(self) -> int:
        return self.home.store().current()


class DefaultOff(Case):
    def test_without_projects_an_item_is_a_sia_run_as_before(self):
        self.home.setup({1: impl_writes({"sia/x.py": "X = 1\n"})}, parallel=2)
        self.approve(1)
        self.serve()
        a = self.home.attempts()[0]
        self.assertEqual(a["status"], "succeeded", a["reason"])
        self.assertNotIn("project", a)
        self.assertNotIn("kind", a)
        self.assertFalse((self.home.kernel / "state" / "projects").exists())
        self.assertNotIn("外部项目", self.home.sia("status").stdout)
        self.assertNotIn("project", workflow_host.orchestrator_input(a))

    def test_orchestrator_input_of_a_project_run_has_the_fixed_shape(self):
        a = {"id": "a-0001", "kind": "project", "request": "做首页", "item": None, "history": [],
             "project": {"name": "front", "repo": "someone/sia-front", "branch": "main",
                         "check": ["npm", "test"], "base_commit": None}}
        self.assertEqual(workflow_host.orchestrator_input(a)["project"],
                         {"name": "front", "repo": "someone/sia-front", "branch": "main", "check": ["npm", "test"],
                          "check_text": "npm test", "empty": True})


class Registry(Case):
    def test_add_and_list(self):
        self.home.setup({}, parallel=2)
        self.register()
        out = self.home.sia("project", "list").stdout
        self.assertIn("front：someone/sia-front 的 main 分支，检查命令 `sh -c 'test -f app.txt'`", out)
        cfg = json.loads((self.home.kernel / "config.json").read_text())
        self.assertEqual(cfg["projects"]["front"]["check"], ["sh", "-c", "test -f app.txt"])

    def test_bad_names_and_branches_are_refused(self):
        self.home.setup({}, parallel=2)
        for args in (("Front!", "a/b", "--check", "x"), ("front", "not-a-repo", "--check", "x"),
                     ("front", "a/b", "--check", "x", "--branch", "sia/x"), ("front", "a/b")):
            r = self.home.sia("project", "add", *args)
            self.assertNotEqual(r.returncode, 0, args)
        self.assertNotIn("projects", json.loads((self.home.kernel / "config.json").read_text()))

    def test_an_item_for_an_unregistered_project_is_not_dispatched(self):
        self.home.setup({1: impl_writes({"app.txt": "hi\n"})}, parallel=2)
        self.file_for("nobody")
        self.serve()
        self.assertEqual(self.home.attempts(), [])
        self.assertIn("指向没登记项目的已批准工作项不派：#1（指向 nobody）", self.home.sia("status").stdout)


class Delivered(Case):
    def test_an_item_lands_in_the_project_repo_and_sia_stays_as_it_was(self):
        self.home.setup({1: impl_writes({"app.txt": "首页\n"})}, parallel=2)
        self.seed({"README.md": "前台\n", ".gitignore": "node_modules/\n"})
        self.register()
        n = self.file_for()
        self.serve()
        a = self.home.attempts()[0]
        self.assertEqual(a["status"], "succeeded", a["reason"])
        self.assertEqual(a["kind"], "project")
        self.assertIn("已合并进项目仓库 someone/sia-front 的 main 分支", a["reason"])
        files = self.files_on_main()
        self.assertEqual(files["app.txt"], "首页\n")
        self.assertEqual(files["README.md"], "前台\n")
        self.assertEqual(self.versions(), 1, "SIA 自己的版本不动")
        prs = list(json.loads((self.home.kernel / "state" / "projects" / "front" / "fake-github.json")
                              .read_text())["prs"].values())
        self.assertEqual([(p["head"], p["base"], p["state"]) for p in prs], [(f"sia/{a['id']}", "main", "merged")])
        self.assertIn("检查命令 `sh -c 'test -f app.txt'`", prs[0]["body"])
        self.assertEqual(self.home.gh.get_issue(n)["state"], "closed")
        self.assertFalse(any(e["event"].startswith("self_check") for e in self.home.events()))
        self.assertIn("属于外部项目：front（someone/sia-front）", self.home.sia("status").stdout)

    def test_project_runs_count_in_the_per_program_failure_streak(self):
        from kernel import gates, supervisor
        self.home.setup({1: impl_writes({"other.txt": "x\n"}), 2: impl_writes({"app.txt": "x\n"})}, parallel=1)
        self.seed({"README.md": "前台\n"})
        self.register()
        self.file_for(title="检查不过")
        self.home.sia("serve", "--until-idle", timeout=300)
        k = supervisor.Kernel(self.home.path)
        self.assertEqual(gates.failure_streak(k, 1), {"fake": [1]}, "没做成的项目 Run 计入")
        self.file_for(title="做成")
        self.serve()
        self.assertEqual(gates.failure_streak(k, 1), {}, "合并进项目仓库的算做成，连续失败断开")

    def test_the_first_item_on_an_empty_repo(self):
        self.home.setup({1: impl_writes({"app.txt": "第一版\n"})}, parallel=2)
        self.register()
        self.file_for()
        self.serve()
        a = self.home.attempts()[0]
        self.assertEqual(a["status"], "succeeded", a["reason"])
        self.assertIsNone(a["project"]["first_base"])
        self.assertEqual(self.files_on_main(), {"app.txt": "第一版\n"})
        self.assertTrue(self.home.events("project_branch_created"))

    def test_ignored_files_are_not_delivered(self):
        self.home.setup({1: impl_writes({"app.txt": "x\n", "node_modules/dep/index.js": "x\n"})}, parallel=2)
        self.seed({".gitignore": "node_modules/\n"})
        self.register()
        self.file_for()
        self.serve()
        self.assertEqual(sorted(self.files_on_main()), [".gitignore", "app.txt"])

    def test_a_failing_check_delivers_nothing(self):
        self.home.setup({1: impl_writes({"other.txt": "x\n"})}, parallel=2)
        self.seed({"README.md": "前台\n"})
        self.register()
        n = self.file_for()
        self.home.sia("serve", "--until-idle", timeout=300)
        a = self.home.attempts()[0]
        self.assertEqual(a["status"], "failed")
        self.assertIn("项目的检查（`sh -c test -f app.txt`）没通过", a["reason"])
        self.assertEqual(sorted(self.files_on_main()), ["README.md"])
        self.assertIn("sia-failed", self.home.gh.get_issue(n)["labels"])


class HandedBack(Case):
    def test_touching_github_workflows_is_handed_back_then_refused(self):
        self.home.setup({1: impl_writes({"app.txt": "x\n", ".github/workflows/ci.yml": "on: push\n"})}, parallel=2)
        self.seed({"README.md": "前台\n"})
        self.register()
        self.file_for()
        self.home.sia("serve", "--until-idle", timeout=300)
        a = self.home.attempts()[0]
        self.assertEqual(a["status"], "failed")
        self.assertIn("改了 .github/ 下的文件", a["reason"])
        self.assertIn("已经交回动手方改过一次", a["reason"])
        self.assertTrue(self.home.events("project_shape_handed_back"))
        self.assertEqual(sorted(self.files_on_main()), ["README.md"])

    def test_after_the_hand_back_the_fixed_candidate_lands(self):
        wrong = impl_writes({"app.txt": "x\n", ".github/workflows/ci.yml": "on: push\n"})
        wrong["when_prompt"] = {"候选里有不许有的东西": {"turns": [
            {"delete_files": [".github/workflows/ci.yml"], "commit": "撤掉", "result": {"handoff": "review"}},
            {"result": {"done": "做完了"}}]}}
        self.home.setup({1: wrong}, parallel=2)
        self.seed({"README.md": "前台\n"})
        self.register()
        self.file_for()
        self.serve()
        a = self.home.attempts()[0]
        self.assertEqual(a["status"], "succeeded", a["reason"])
        self.assertEqual(sorted(self.files_on_main()), ["README.md", "app.txt"])


class GitLayer(unittest.TestCase):
    """内核这边的 git：直接对一个镜像仓库做，不用整个 Run。独立审查的探针（p1.sh、p2.py）都在这里成了测试。"""

    def setUp(self):
        self.d = Path(tempfile.mkdtemp(prefix="sia-git-"))
        self.repo = self.d / "mirror.git"
        git(self.d, "init", "-q", "--bare", str(self.repo))
        self.n = 0

    def dir(self, files: dict[str, str] = {}, links: dict[str, str] = {}, x: tuple = ()) -> Path:
        self.n += 1
        d = self.d / f"src{self.n}"
        d.mkdir()
        for rel, text in files.items():
            (d / rel).parent.mkdir(parents=True, exist_ok=True)
            (d / rel).write_text(text)
        for rel, target in links.items():
            (d / rel).parent.mkdir(parents=True, exist_ok=True)
            os.symlink(target, d / rel)
        for rel in x:
            os.chmod(d / rel, 0o755)
        return d

    def tree(self, *args, base: str = projects.EMPTY_TREE, **kw) -> str:
        return projects.stage(self.repo, self.dir(*args, **kw), base)

    def export(self, tree: str) -> Path:
        self.n += 1
        dest = self.d / f"out{self.n}"
        projects.export(self.repo, tree, dest)
        return dest

    def ls(self, tree: str) -> dict[str, str]:
        return {path: mode for mode, _, path in projects._entries(self.repo, tree)}

    def snapshot(self, root: Path) -> dict:
        out = {}
        for dirpath, dirnames, filenames in os.walk(root):
            for name in dirnames + filenames:
                p = Path(dirpath) / name
                rel = p.relative_to(root).as_posix()
                if p.is_symlink():
                    out[rel] = ("link", os.readlink(p))
                elif p.is_file():
                    out[rel] = ("file", p.read_bytes(), bool(os.lstat(p).st_mode & 0o111))
        return out

    # ---- 1：检查的树就是推出去的树
    def test_export_of_stage_is_byte_and_mode_identical(self):
        src = self.dir({"a.txt": "a\r\n", "bin/run.sh": "#!/bin/sh\n", "dist/keep.js": "built\n",
                        ".gitignore": "dist/\n", ".gitattributes": "* text eol=crlf\n*.txt filter=lfs\n"},
                       links={"lnk": "a.txt", "d/up": "../a.txt"}, x=("bin/run.sh",))
        base_index_has_dist = projects.stage(self.repo, src)  # 第一次：dist/ 被忽略，不进
        self.assertNotIn("dist/keep.js", self.ls(base_index_has_dist))
        # 已跟踪的被忽略文件：基点里强制加了它
        with tempfile.TemporaryDirectory() as t:
            idx = Path(t) / "i"
            projects._git(self.repo, "read-tree", base_index_has_dist, index=idx)
            sha = projects._git(self.repo, "hash-object", "-w", "--no-filters", "--", "dist/keep.js", cwd=src).strip()
            projects._git(self.repo, "update-index", "--add", "--cacheinfo", f"100644,{sha},dist/keep.js", index=idx)
            base = projects._git(self.repo, "write-tree", index=idx).strip()
        tree = projects.stage(self.repo, src, base)
        self.assertEqual(self.snapshot(self.export(tree)), self.snapshot(src))
        self.assertEqual(self.ls(tree)["bin/run.sh"], "100755")
        self.assertEqual(self.ls(tree)["lnk"], "120000")

    def test_export_ignore_does_not_hide_files_from_the_check(self):
        tree = self.tree({"a.txt": "a\n", "evil_conftest.py": "boom\n", ".gitattributes": "evil_conftest.py export-ignore\n"})
        self.assertTrue((self.export(tree) / "evil_conftest.py").is_file())

    def test_a_repo_that_uses_export_ignore_is_not_seen_as_deleting_those_paths(self):
        base = self.tree({"a.txt": "a\n", "tests/t.py": "t\n", ".github/w.yml": "w\n",
                          ".gitattributes": "tests export-ignore\n.github export-ignore\n"})
        impl = self.export(base)
        again = projects.stage(self.repo, impl, base)
        self.assertEqual(again, base)
        self.assertEqual(projects.shape_problems(self.repo, base, again), "")

    # ---- 2：暂存不丢已跟踪的文件、不替项目排除名字、不跑全局配置里的过滤器
    def test_tracked_ignored_and_noise_names_are_kept_and_global_filters_do_not_run(self):
        marker = self.d / "ran"
        gc = self.d / "gc"
        gc.write_text(f"[filter \"lfs\"]\n\tclean = sh -c 'touch {marker}; cat'\n[core]\n\texcludesFile = {self.d}/gx\n")
        (self.d / "gx").write_text("*.keep\n")
        old = os.environ.get("GIT_CONFIG_GLOBAL")
        os.environ["GIT_CONFIG_GLOBAL"] = str(gc)
        self.addCleanup(lambda: os.environ.pop("GIT_CONFIG_GLOBAL") if old is None
                        else os.environ.__setitem__("GIT_CONFIG_GLOBAL", old))
        tree = self.tree({".gitattributes": "* filter=lfs\n", "a": "a\n", ".DS_Store": "x", "m.pyc": "x",
                          "x.keep": "k\n", ".sia/notes": "n", ".git/config": "c"})
        names = set(self.ls(tree))
        self.assertTrue({".DS_Store", "m.pyc", "x.keep", "a"} <= names, names)
        self.assertFalse(any(n.startswith((".sia/", ".git/")) for n in names))
        self.assertFalse(marker.exists(), "全局配置里的过滤器不许在实例内容上跑")

    # ---- 3：合并在对象层面做，保留模式和符号链接；合出来的树重新查形状；坏链接不出事
    def test_merge_keeps_links_and_modes(self):
        base = self.tree({"a.txt": "1\n", "real.txt": "r\n"}, links={"lnk": "real.txt"})
        ours = self.tree({"a.txt": "1\n", "real.txt": "r\n", "new.sh": "#!/bin/sh\n"},
                         links={"lnk": "real.txt", "mylink": "a.txt"}, x=("new.sh",))
        theirs = self.tree({"a.txt": "2\n", "real.txt": "r\n"}, links={"lnk": "real.txt"})
        final, conflicts = projects.merge_trees(self.repo, base, ours, theirs)
        self.assertEqual(conflicts, [])
        self.assertEqual(self.ls(final), {"a.txt": "100644", "real.txt": "100644", "lnk": "120000",
                                          "mylink": "120000", "new.sh": "100755"})
        self.assertEqual((self.export(final) / "a.txt").read_text(), "2\n")

    def test_export_ignore_cannot_delete_workflows_through_a_merge(self):
        base = self.tree({"a.txt": "1\n", ".github/workflows/ci.yml": "ci\n"})
        ours = self.tree({"a.txt": "1\n", ".github/workflows/ci.yml": "ci\n", ".gitattributes": ".github export-ignore\n",
                          "f": "x\n"})
        theirs = self.tree({"a.txt": "2\n", ".github/workflows/ci.yml": "ci\n"})
        final, _ = projects.merge_trees(self.repo, base, ours, theirs)
        self.assertIn(".github/workflows/ci.yml", self.ls(final))
        self.assertEqual(projects.shape_problems(self.repo, theirs, final), "")
        evil = self.tree({"a.txt": "1\n", "f": "x\n"})  # 合出来的树真删了 .github/ 下的文件：重新查形状认得出
        final2, _ = projects.merge_trees(self.repo, base, evil, theirs)
        self.assertIn("改了 .github/", projects.shape_problems(self.repo, theirs, final2))

    def test_dangling_and_looping_links_and_absolute_links_in_the_base_do_not_break_anything(self):
        base = self.tree({"a": "a\n"}, links={"l": "nope", "d/b": "..", "abs": "/etc/hosts"})
        out = self.export(base)
        self.assertEqual(os.readlink(out / "abs"), "/etc/hosts")
        ours = projects.stage(self.repo, out, base)
        self.assertEqual(ours, base)
        theirs = self.tree({"a": "b\n"}, links={"l": "nope", "d/b": "..", "abs": "/etc/hosts"})
        final, conflicts = projects.merge_trees(self.repo, base, ours, theirs)
        self.assertEqual((conflicts, final), ([], theirs))
        self.assertEqual(projects.shape_problems(self.repo, base, ours), "", "基点里本来就有的链接不算候选加的")

    def test_unsafe_paths_in_a_tree_are_refused(self):
        blob = projects._git(self.repo, "hash-object", "-w", "--stdin", stdin="x").strip()
        sub = projects._git(self.repo, "mktree", stdin=f"100644 blob {blob}\tconfig\n").strip()
        bad = projects._git(self.repo, "mktree", "--missing", stdin=f"040000 tree {sub}\t.GIT\n").strip()
        with self.assertRaises(projects.BadTree):
            projects.export(self.repo, bad, self.d / "bad")

    # ---- 9：符号链接只许往下走
    def test_links_with_dotdot_or_absolute_targets_are_not_allowed(self):
        self.assertEqual(projects.shape_problems(self.repo, projects.EMPTY_TREE,
                                                 self.tree({"a.txt": "a"}, links={"b.txt": "a.txt", "d/c": "x/y"})), "")
        problem = projects.shape_problems(self.repo, projects.EMPTY_TREE, self.tree(
            {"z": "z"}, links={"d/b": "..", "a": "d/b/d/b/../../SECRET", "p": "/etc/passwd"}))
        self.assertIn("符号链接（a、d/b、p）", problem)

    def test_submodules_are_not_allowed(self):
        tree = self.tree({".gitmodules": '[submodule "x"]\n\tpath = x\n\turl = https://example.com/x\n'})
        self.assertIn("有子模块", projects.shape_problems(self.repo, projects.EMPTY_TREE, tree))
        commit = projects._git(self.repo, "commit-tree", projects.EMPTY_TREE, stdin="x").strip()
        gitlink = projects._git(self.repo, "mktree", "--missing", stdin=f"160000 commit {commit}\tsub\n").strip()
        self.assertIn("有子模块（sub）", projects.shape_problems(self.repo, projects.EMPTY_TREE, gitlink))

    # ---- 10：登记收紧
    def test_odd_repos_and_branches_are_refused(self):
        for repo, branch in (("-x/y", "main"), ("../..", "main"), ("a/.b", "main"), ("a/b\n", "main"),
                             ("a/b", "a.lock/b"), ("a/b", "HEAD"), ("a/b", "-x"), ("a/b", "SIA/x"), ("a/b", "x@{1}"),
                             ("a/b", "a/.x"), ("a/b", "a."), ("a/b", "a//b"), ("a/b", "a/../b")):
            _, problem = projects.registry({"projects": {"p": {"repo": repo, "branch": branch, "check": ["true"]}}})
            self.assertTrue(problem, (repo, branch))
        for repo, branch in (("someone/sia-front", "main"), ("o-1/r.x_y", "release/v1.2")):
            self.assertEqual(projects.registry({"projects": {"p": {"repo": repo, "branch": branch, "check": ["t"]}}})[1],
                             "", (repo, branch))

    def test_one_repo_and_branch_only_once(self):
        _, problem = projects.registry({"projects": {"a": {"repo": "o/r", "check": ["t"]},
                                                     "b": {"repo": "O/r", "check": ["t"]}}})
        self.assertIn("只许登记一个名字", problem)


class KernelStub:
    def __init__(self, d: Path, stop: bool = False):
        self.keychain, self.kernel_dir, self.config_file, self.stop = True, d, d / "config.json", stop
        self.finished = None

    def _stop_requested(self):
        return self.stop

    def _finish(self, a, status, reason):
        self.finished = (status, reason)
        a.update(status=status, reason=reason)


class Gates(unittest.TestCase):
    def setUp(self):
        self.d = Path(tempfile.mkdtemp(prefix="sia-gate-"))

    # ---- 8：按这次 Run 实际分到的程序判钥匙串
    def test_keychain_gate_uses_the_programs_this_run_got(self):
        (self.d / "config.json").write_text(json.dumps({"agent": {"adapter": "fake"}}))
        k = KernelStub(self.d)
        self.assertIn("只有内核能推送", projects.keychain_problem(k, {"programs": {"implementer": "claude-code",
                                                                              "reviewer": "fake"}}))
        self.assertEqual(projects.keychain_problem(k, {"programs": {"implementer": "fake", "reviewer": "fake"}}), "")
        (self.d / "config.json").write_text(json.dumps({"agent": {"slots": [{"implementer": "codex",
                                                                                "reviewer": "claude-code"}]}}))
        self.assertIn("只有内核能推送", projects.keychain_problem(k, {}))
        k.keychain = False
        self.assertEqual(projects.keychain_problem(k, {"programs": {"implementer": "claude-code"}}), "")

    # ---- 11：等锁期间叫停的不吞掉
    def test_a_stop_while_waiting_for_the_landing_lock_is_kept(self):
        from kernel import supervisor as sv
        k = KernelStub(self.d, stop=True)
        a = {"id": "a-0001", "number": 1, "request": "x", "status": "running", "active_seconds": 0.0, "calls": [], "workspace": "/x",
             "project": {"name": "front", "repo": "o/r", "branch": "main", "check": ["t"]}}
        code, _ = projects._land(k, a, None, sv)
        self.assertEqual((code, k.finished[0]), (sv.EXIT_PAUSED, "stopped"))


class Robust(Case):
    def cut_off(self, name: str = "front") -> None:
        """项目仓库连不上（像断网）。"""
        gh = self.project_gh(name)
        data = gh._load()
        data["fail"] = {"git_remote": -1}
        gh._write(data)

    def reconnect(self, name: str = "front") -> None:
        gh = self.project_gh(name)
        data = gh._load()
        data["fail"] = {}
        gh._write(data)

    # ---- 4：项目的问题不影响派活循环和 SIA 自己的 Run
    def test_an_unreachable_project_does_not_hold_up_sia_work(self):
        self.home.setup({1: impl_writes({"app.txt": "x\n"}), 2: impl_writes({"sia/x.py": "X = 1\n"})}, parallel=2)
        self.seed({"README.md": "前台\n"})
        self.register()
        self.cut_off()
        self.file_for()
        n = self.home.file_and_approve(title="SIA 自己的一项", body="验收条件：有 sia/x.py。")
        r = self.home.sia("serve", "--until-idle", timeout=300)
        self.assertNotIn("Traceback", r.stdout + r.stderr)
        by_item = {a["item"]["number"]: a for a in self.home.attempts()}
        self.assertEqual(by_item[n]["status"], "succeeded", by_item[n]["reason"])
        self.assertEqual(self.home.running_files()["sia/x.py"], "X = 1\n")
        self.assertEqual(by_item[1]["status"], "stopped")
        self.assertIn("取不到项目仓库 someone/sia-front", by_item[1]["reason"])

    # ---- 7：开工时取不到按暂停，能续做，不撤批准
    def test_a_fetch_failure_at_the_start_pauses_and_resume_carries_on(self):
        self.home.setup({1: impl_writes({"app.txt": "x\n"})}, parallel=2)
        self.seed({"README.md": "前台\n"})
        self.register()
        self.cut_off()
        n = self.file_for()
        self.home.sia("serve", "--until-idle", timeout=300)
        a = self.home.attempts()[0]
        self.assertEqual(a["status"], "stopped")
        self.assertNotIn("sia-failed", self.home.gh.get_issue(n)["labels"])
        self.reconnect()
        r = self.home.sia("resume", timeout=300)
        self.assertNotIn("Traceback", r.stdout + r.stderr)
        a = self.home.attempts()[0]
        self.assertEqual(a["status"], "succeeded", a["reason"])
        self.assertEqual(sorted(self.files_on_main()), ["README.md", "app.txt"])

    # ---- 6：归属只看批准时锁定记下的
    def test_a_label_added_after_approval_does_not_move_the_item(self):
        self.home.setup({1: impl_writes({"sia/x.py": "X = 1\n"})}, parallel=2)
        self.seed({"README.md": "前台\n"})
        self.register()
        n = self.home.file_and_approve(title="SIA 自己的一项", body="验收条件：有 sia/x.py。")
        lock = json.loads((self.home.kernel / "state" / "items.json").read_text())[str(n)]["lock"]
        self.assertIn("project", lock)
        self.assertIsNone(lock["project"])
        self.home.gh.add_label(n, "project:front")
        self.serve()
        a = self.home.attempts()[0]
        self.assertEqual(a["status"], "succeeded", a["reason"])
        self.assertNotIn("project", a)
        self.assertEqual(self.home.running_files()["sia/x.py"], "X = 1\n")

    def test_a_lock_from_before_this_feature_is_a_sia_item_whatever_its_labels(self):
        self.home.setup({1: impl_writes({"sia/x.py": "X = 1\n"})}, parallel=2)
        self.seed({"README.md": "前台\n"})
        self.register()
        n = self.file_for()
        f = self.home.kernel / "state" / "items.json"
        data = json.loads(f.read_text())
        del data[str(n)]["lock"]["project"]  # 早于这项功能的锁定没有这个键
        f.write_text(json.dumps(data, ensure_ascii=False))
        self.serve()
        a = self.home.attempts()[0]
        self.assertNotIn("project", a)
        self.assertEqual(a["status"], "succeeded", a["reason"])

    # ---- 5：检查期间有人推了东西：不把没测过的组合合进去
    def test_a_push_during_the_check_is_merged_and_checked_again(self):
        self.home.setup({1: impl_writes({"app.txt": "x\n"})}, parallel=2)
        self.seed({"README.md": "前台\n"})
        self.register(check="sh -c 'sleep 3; test -f app.txt'")
        self.file_for()
        proc = self.home.background("serve", "--until-idle")
        self.home.wait_for(lambda: any(e.get("project") for e in self.home.events("candidate_checks_started")),
                           timeout=120)
        with tempfile.TemporaryDirectory() as d:
            work = Path(d)
            git(work, "clone", "-q", "-b", "main", str(self.remote()), "w")
            (work / "w" / "other.txt").write_text("别人推的\n")
            git(work / "w", "add", "-A")
            git(work / "w", "commit", "-q", "-m", "别人")
            git(work / "w", "push", "-q", "origin", "HEAD:main")
        out, err = proc.communicate(timeout=300)
        self.assertNotIn("Traceback", out + err)
        a = self.home.attempts()[0]
        self.assertEqual(a["status"], "succeeded", a["reason"])
        self.assertTrue(self.home.events("project_branch_moved"))
        self.assertEqual(len([e for e in self.home.events("candidate_checks_started") if e.get("project")]), 2)
        self.assertEqual(sorted(self.files_on_main()), ["README.md", "app.txt", "other.txt"])


class SameProjectInParallel(Case):
    def test_two_items_change_different_files_both_land(self):
        self.home.setup({1: impl_writes({"app.txt": "x\n"}, sleep=0.5),
                         2: impl_writes({"about.txt": "y\n"}, sleep=5)}, parallel=2)
        self.seed({"README.md": "前台\n"})
        self.register()
        self.file_for(title="首页")
        self.file_for(title="关于页")
        self.serve()
        self.assertEqual([a["status"] for a in self.home.attempts()], ["succeeded", "succeeded"])
        self.assertEqual(sorted(self.files_on_main()), ["README.md", "about.txt", "app.txt"])

    def test_a_conflict_is_handed_back_and_then_lands(self):
        two = impl_writes({"app.txt": "two\n"}, sleep=5)
        two["when_prompt"] = {"合并冲突": {"turns": [
            {"write_files": {"app.txt": "one and two\n"}, "commit": "解决冲突", "result": {"handoff": "review"}},
            {"result": {"done": "做完了"}}]}}
        self.home.setup({1: impl_writes({"app.txt": "one\n"}, sleep=0.5), 2: two}, parallel=2)
        self.seed({"README.md": "前台\n", "app.txt": "zero\n"})
        self.register()
        self.file_for(title="一")
        self.file_for(title="二")
        self.serve()
        by_item = {a["item"]["number"]: a for a in self.home.attempts()}
        self.assertEqual((by_item[1]["status"], by_item[2]["status"]), ("succeeded", "succeeded"), by_item[2]["reason"])
        self.assertEqual([e["attempt"] for e in self.home.events("project_merge_conflict")], [by_item[2]["id"]])
        self.assertEqual(self.files_on_main()["app.txt"], "one and two\n")


if __name__ == "__main__":
    unittest.main()
