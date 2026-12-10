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


class ShapeProblems(unittest.TestCase):
    """符号链接和子模块：直接对内核的镜像仓库判，不用整个 Run。"""

    def setUp(self):
        self.d = Path(tempfile.mkdtemp(prefix="sia-shape-"))
        self.repo = self.d / "mirror.git"
        git(self.d, "init", "-q", "--bare", str(self.repo))

    def tree(self, build) -> str:
        src = self.d / f"src{len(list(self.d.iterdir()))}"
        src.mkdir()
        build(src)
        return projects.stage(self.repo, src)

    def test_links_inside_are_fine_links_outside_are_not(self):
        def inside(src):
            (src / "a.txt").write_text("a")
            os.symlink("a.txt", src / "b.txt")
        self.assertEqual(projects.shape_problems(self.repo, projects.EMPTY_TREE, self.tree(inside)), "")

        def outside(src):
            os.symlink("/etc/passwd", src / "p")
            os.symlink("../../secret", src / "q")
        self.assertIn("有指向仓库外的符号链接（p、q）",
                      projects.shape_problems(self.repo, projects.EMPTY_TREE, self.tree(outside)))

    def test_submodules_are_not_allowed(self):
        def gitmodules(src):
            (src / ".gitmodules").write_text('[submodule "x"]\n\tpath = x\n\turl = https://example.com/x\n')
        self.assertIn("有子模块", projects.shape_problems(self.repo, projects.EMPTY_TREE, self.tree(gitmodules)))

        def nested(src):
            (src / "inner").mkdir()
            git(src / "inner", "init", "-q")
            (src / "inner" / "f").write_text("f")
            git(src / "inner", "add", "-A")
            git(src / "inner", "commit", "-q", "-m", "x")
        # 内核存候选时不带 .git（内核名单里的杂项），所以嵌套仓库作为普通文件进来，不会变成子模块条目。
        self.assertEqual(projects.shape_problems(self.repo, projects.EMPTY_TREE, self.tree(nested)), "")


class KeychainRefused(unittest.TestCase):
    def test_a_project_run_with_instances_that_hold_the_github_login_is_refused(self):
        d = Path(tempfile.mkdtemp(prefix="sia-keychain-"))
        (d / "config.json").write_text(json.dumps({"projects": {"front": {
            "repo": "someone/sia-front", "check": ["npm", "test"]}}}))

        class K:
            keychain = True
            kernel_dir = d
            config_file = d / "config.json"

        a = {"id": "a-0001", "item": {"labels": ["project:front"], "project": "front"},
             "programs": {"implementer": "claude-code", "reviewer": "claude-code"}, "workspace": str(d / "ws")}
        self.assertTrue(projects.prepare(K(), a))
        self.assertIn("只有内核能推送", a["project_refused"])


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
