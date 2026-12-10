"""审查副本（候选提交）不带被 .gitignore 忽略、基线里又没有的文件（工作项 #590）。"""
import subprocess
import tempfile
import types
import unittest
from pathlib import Path

from kernel import projects, workflow_host


def _files(repo: Path) -> set[str]:
    out = subprocess.run(["git", "-C", str(repo), "ls-tree", "-r", "--name-only", "HEAD"],
                         check=True, capture_output=True, text=True).stdout
    return set(out.split("\n")) - {""}


class IgnoredFilesStayOut(unittest.TestCase):
    def build(self, kind, extra=None):
        root = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: subprocess.run(["rm", "-rf", str(root)]))
        ws = root / "ws"
        impl = ws / "impl"
        (ws / "review").mkdir(parents=True)
        (impl / "tools").mkdir(parents=True)
        (impl / ".gitignore").write_text("__pycache__/\n*.log\n")
        (impl / "tools" / "a.py").write_text("x = 1\n")
        (impl / "kept.log").write_text("tracked in baseline\n")
        k = types.SimpleNamespace(kernel_dir=root / "kernel")
        a = {"id": "a-0001", "workspace": str(ws), "item": {"number": 590}, "kind": kind}
        workflow_host.ensure_workspace(k, a)
        (impl / "tools" / "a.py").write_text("x = 2\n")
        (impl / "tools" / "__pycache__").mkdir()
        (impl / "tools" / "__pycache__" / "a.cpython-315.pyc").write_bytes(b"/Users/someone/impl")
        (impl / "new.log").write_text("ignored\n")
        (impl / "kept.log").write_text("changed\n")
        (impl / "new.py").write_text("y = 1\n")
        if extra:
            extra(impl)
        return workflow_host.build_review_copy(k, a)

    def test_sia_run_keeps_everything_versions_stage_installs(self):
        # SIA Run 装进去的是整份实现区（NOISE 除外），审查副本必须一样全带，被忽略的新文件也要让把关方看到。
        files = _files(self.build("sia"))
        self.assertIn("new.log", files)
        self.assertIn("new.py", files)
        self.assertIn("kept.log", files)

    def test_project_run(self):
        files = _files(self.build(projects.KIND))
        self.assertIn("new.py", files)
        self.assertIn("tools/a.py", files)
        self.assertIn("kept.log", files)  # 基线已跟踪的，被忽略了也不丢
        self.assertNotIn("new.log", files)
        self.assertFalse([f for f in files if "__pycache__" in f])

    def test_project_run_ignores_home_config_ignore_file(self):
        # 实现区里的 .config/git/ignore 不能让审查副本藏起推出去的文件（和 projects.stage 一致）。
        def extra(impl):
            (impl / ".config" / "git").mkdir(parents=True)
            (impl / ".config" / "git" / "ignore").write_text("secret.py\n.config/\n")
            (impl / "secret.py").write_text("z = 1\n")
        files = _files(self.build(projects.KIND, extra))
        self.assertIn("secret.py", files)
        self.assertIn(".config/git/ignore", files)


if __name__ == "__main__":
    unittest.main()
