"""Kernel Line 接进正在运行的流程之后的样子（ADR-0023；kernel/kernel_flow.py）。

假智能体、假 GitHub。Kernel 仓库是测试里新建的 git 仓库（从这份代码复制），先用 `sia switch-kernel` 存进
Kernel 存储，再让一个标着 kernel-line 的工作项去改它。批准之后的“现有的检查”只跑一小部分（suite_names），
不然这份测试会把自己再跑一遍。一条命令重跑：
    python3 -m unittest tests.test_kernel_flow -v
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from kernel import kernel_approval, kernel_flow
from tests.test_kernel_switch import GIT
from tests.test_parallel import REPO, Home, impl_writes

ADDED = ("import unittest\n\nfrom kernel import query\n\n\nclass Added(unittest.TestCase):\n"
         "    def test_query_is_there(self):\n        self.assertTrue(hasattr(query, '__name__'))\n")
QUICK = ["tests.test_kernel_approval"]  # 当“现有的检查”跑的那一小部分


def make_repo(root: Path) -> Path:
    repo = root / "kernel-repo"
    shutil.copytree(REPO, repo, ignore=shutil.ignore_patterns(".git", "__pycache__", "*.pyc", "results", ".claude"))
    subprocess.run([*GIT, "init", "-q", "-b", "master", str(repo)], check=True)
    subprocess.run([*GIT, "-C", str(repo), "add", "-A"], check=True)
    subprocess.run([*GIT, "-C", str(repo), "commit", "-q", "-m", "k1"], check=True)
    subprocess.run([*GIT, "-C", str(repo), "tag", "k1"], check=True)
    return repo


class Case(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp = Path(os.path.realpath(tempfile.mkdtemp(prefix="sia-kflow-")))
        cls.repo = make_repo(cls.tmp)

    @classmethod
    def tearDownClass(cls) -> None:
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def setUp(self) -> None:
        self.home = Home()
        self.addCleanup(self.home.cleanup)

    def start(self, files: dict, line: dict | None = {}, guard: bool = True) -> int:
        """建好主目录、存好 Kernel、把 master 推到假 GitHub，再提一个标着 kernel-line 的工作项并批准。"""
        self.home.setup({1: impl_writes(files)}, parallel=2)
        if line is not None:
            cfg = json.loads((self.home.kernel / "config.json").read_text())
            cfg["kernel_line"] = {"enabled": True, "suite_names": QUICK, **line}
            (self.home.kernel / "config.json").write_text(json.dumps(cfg, ensure_ascii=False))
        r = self.home.sia("switch-kernel", "k1", "--repo", str(self.repo))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.base = self.current()
        subprocess.run(["git", "-C", str(self.repo), "push", "-q", str(self.home.gh._repo()), "k1^{commit}:refs/heads/master"],
                       check=True)
        if guard:
            self.guard_beats()
        n = self.home.gh.create_issue("给 Kernel 加一条检查", "验收条件：多一个测试文件。", labels=("kernel-line",))
        r = self.home.sia("approve", str(n))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return n

    def guard_beats(self) -> None:
        f = self.home.kernel / "guard" / "state.json"
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text("{}")

    def current(self) -> str:
        return json.loads((self.home.kernel / "kernels" / "current.json").read_text())["current"]

    def serve(self):
        r = self.home.sia("serve", "--until-idle", timeout=900)
        self.assertNotIn("Traceback", r.stdout + r.stderr)
        return r

    def run_(self) -> dict:
        return self.home.attempts()[0]

    def master_has(self, rel: str) -> bool:
        return subprocess.run(["git", "--git-dir", str(self.home.gh._repo()), "cat-file", "-e", f"master:{rel}"],
                              capture_output=True).returncode == 0

    def waiting(self) -> list[dict]:
        return kernel_approval.pending(kernel_approval.state_dir(self.home.kernel))


class ApprovedChangeIsSwitchedIn(Case):
    def test_from_labelled_item_to_running_kernel_and_only_after_a_fingerprint_approval(self):
        n = self.start({"tests/test_added.py": ADDED}, guard=False)
        self.serve()
        a = self.run_()
        self.assertEqual((a["kind"], a["status"], a["phase"]), ("kernel", "waiting", "kernel_waiting"), a["reason"])
        self.assertEqual(self.current(), self.base)              # 没批准：什么都没换
        self.assertFalse(self.master_has("tests/test_added.py"))
        fp = a["kernel_line"]["fingerprint"]

        # 摘要：指纹、动了什么、只跑了一部分所以不算数、PR 开着
        text = self.home.sia("kernel-pending").stdout
        self.assertIn(fp[:12], text)
        self.assertIn("新加了 1 个文件：`tests/test_added.py`", text)
        self.assertIn("走过去再走回来：批准之后、换上之前才跑", text)
        self.assertEqual(self.home.events("kernel_checks_started"), [])   # 批准之前，候选的代码一行都没运行
        pr = self.home.gh.get_pr(a["kernel_line"]["pr"])
        self.assertEqual((pr["state"], pr["base"], pr["head"]), ("open", "master", "kernel/a-0001"))
        self.assertIn(fp[:12], pr["body"])

        # 派活进程再转多少圈也不会自己批
        self.serve()
        self.assertEqual(self.run_()["status"], "waiting")
        self.assertEqual(len(self.waiting()), 1)

        # 指纹不对不记；`sia accept` 这类普通待办的命令够不着它
        r = self.home.sia("approve-kernel", "a-0001", "0" * 12)
        self.assertEqual(r.returncode, 2, r.stdout)
        self.assertIn("指纹对不上", r.stdout)
        self.assertNotIn("a-0001", self.home.sia("inbox").stdout)

        # 批了，但看护程序不在位：先不换
        r = self.home.sia("approve-kernel", "a-0001", fp[:12], "看过摘要和 PR")
        self.assertEqual(r.returncode, 0, r.stdout)
        self.home.sia("resume", "1", timeout=300)
        a = self.run_()
        self.assertEqual(a["status"], "waiting")
        self.assertIn("看护程序不在位", a["reason"])
        self.assertEqual(self.current(), self.base)
        self.assertEqual(self.home.events("kernel_checks_started"), [])

        # 看护程序在位了：派活进程自己接着做，合并、换上
        self.guard_beats()
        self.serve()
        a = self.run_()
        self.assertEqual((a["status"], a["phase"]), ("succeeded", "done"), a["reason"])
        now = self.current()
        self.assertNotEqual(now, self.base)
        self.assertEqual(now, a["kernel_line"]["installed"])
        state = json.loads((self.home.kernel / "kernels" / "current.json").read_text())
        self.assertEqual(state["previous"], self.base)                       # 一条命令就能回去
        self.assertTrue((self.home.kernel / "kernels" / now / "tests" / "test_added.py").is_file())
        self.assertTrue(self.master_has("tests/test_added.py"))
        self.assertEqual(self.home.gh.get_pr(a["kernel_line"]["pr"])["state"], "merged")
        self.assertEqual(self.home.gh.get_issue(n)["state"], "closed")
        self.assertEqual(self.waiting(), [])
        # 留痕：谁、对哪个指纹、看的什么摘要
        rec = [r for r in kernel_approval.records(kernel_approval.state_dir(self.home.kernel)) if r["kind"] == "verdict"]
        self.assertEqual([(r["by"], r["verdict"], r["fingerprint"]) for r in rec], [("coordinator", "approve", fp)])
        self.assertIn("新加了 1 个文件", rec[0]["summary"])
        self.assertEqual(a["kernel_line"]["evidence"]["roundtrip"], True)
        self.assertIn("只跑了一部分", a["kernel_line"]["evidence"]["old_tests"])   # 测试里只跑了一小部分：不冒充全量
        self.assertEqual(a["kernel_line"]["counts"]["new_tests"], 1)
        self.assertIn("试用期", self.home.sia("switch-kernel", "--back").stdout + a["reason"])


class Refused(Case):
    def test_a_frozen_file_never_gets_as_far_as_approval(self):
        n = self.start({"kernel/launcher.py": "READ_ALLOWLIST = ('/',)\n", "tests/test_added.py": ADDED})
        self.serve()
        a = self.run_()
        self.assertEqual(a["status"], "failed", a["reason"])
        self.assertIn("静态把关没过", a["reason"])
        self.assertIn("kernel/launcher.py", a["reason"])
        self.assertEqual(self.waiting(), [])
        self.assertEqual(self.current(), self.base)
        self.assertIn("sia-failed", self.home.gh.get_issue(n)["labels"])
        self.assertEqual(self.home.events("kernel_checks_started"), [])  # 候选的代码一行都没运行

    def test_mixing_sia_files_into_a_kernel_change_is_refused(self):
        self.start({"sia/extra.py": "X = 1\n", "tests/test_added.py": ADDED})
        self.serve()
        a = self.run_()
        self.assertEqual(a["status"], "failed", a["reason"])
        self.assertIn("两种路径不能混", a["reason"])

    def test_rejected_by_the_approver_closes_the_pr_and_changes_nothing(self):
        self.start({"tests/test_added.py": ADDED})
        self.serve()
        fp = self.run_()["kernel_line"]["fingerprint"]
        self.assertEqual(self.home.sia("reject-kernel", "a-0001", fp[:12]).returncode, 2)  # 否掉要写原因
        r = self.home.sia("reject-kernel", "a-0001", fp[:12], "这个测试没用")
        self.assertEqual(r.returncode, 0, r.stdout)
        self.serve()
        a = self.run_()
        self.assertEqual(a["status"], "failed", a["reason"])
        self.assertIn("这个测试没用", a["reason"])
        self.assertEqual(self.current(), self.base)
        self.assertFalse(self.master_has("tests/test_added.py"))
        self.assertEqual(self.home.gh.get_pr(a["kernel_line"]["pr"])["state"], "closed")
        self.assertEqual(self.waiting(), [])

    def test_a_new_check_that_fails_is_refused(self):
        self.start({"tests/test_added.py": ADDED.replace("assertTrue(hasattr", "assertFalse(hasattr")})
        self.serve()
        fp = self.run_()["kernel_line"]["fingerprint"]
        self.assertEqual(self.home.sia("approve-kernel", "a-0001", fp[:12]).returncode, 0)
        self.serve()   # 批了也要先过检查才换
        a = self.run_()
        self.assertEqual(a["status"], "failed", a["reason"])
        self.assertIn("候选新加的检查没过", a["reason"])
        self.assertEqual(self.current(), self.base)
        self.assertFalse(self.master_has("tests/test_added.py"))
        self.assertEqual(self.home.gh.get_pr(a["kernel_line"]["pr"])["state"], "closed")
        self.assertEqual(self.waiting(), [])


class OffByDefault(Case):
    def test_without_the_switch_a_labelled_item_is_an_ordinary_run(self):
        self.start({"sia/extra.py": "X = 1\n"}, line=None)
        self.serve()
        a = self.run_()
        self.assertNotIn("kind", a)
        self.assertEqual(a["status"], "succeeded", a["reason"])
        self.assertEqual(self.current(), self.base)
        self.assertEqual(self.home.sia("kernel-pending").stdout.strip(), "没有等批准的 Kernel 改动。")

    def test_without_the_switch_touching_the_kernel_is_refused_as_before(self):
        self.start({"kernel/query.py": "X = 1\n"}, line=None)
        self.serve()
        a = self.run_()
        self.assertEqual(a["status"], "failed")
        self.assertIn("归内核", a["reason"])


class GuardHooks(Case):
    def test_guard_alerts_reach_the_decision_maker_once(self):
        self.start({"sia/extra.py": "X = 1\n"}, line=None)
        alert = self.home.kernel / "guard" / "ALERT.md"
        alert.write_text("## 12月10日\n\n试用期里的 Kernel kX 出事了：起不来。\n\n")
        self.serve()
        self.home.sia("serve", "--until-idle", timeout=300)
        reports = (self.home.kernel / "channel" / "reports.md").read_text()
        self.assertEqual(reports.count("试用期里的 Kernel kX 出事了"), 1)

    def test_switch_back_to_the_last_good_kernel_the_guard_recorded(self):
        self.start({"sia/extra.py": "X = 1\n"}, line=None, guard=False)
        r = self.home.sia("switch-kernel", "--good")
        self.assertEqual(r.returncode, 2, r.stdout)
        self.assertIn("还没有记下", r.stdout)
        f = self.home.kernel / "guard" / "state.json"
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(json.dumps({"good": self.base}))
        r = self.home.sia("switch-kernel", "--good")
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertIn("已经是这一份", r.stdout)


class PureParts(unittest.TestCase):
    def test_settings_default_is_off_and_a_typo_keeps_it_off(self):
        self.assertFalse(kernel_flow.settings({})[0].enabled)
        st, why = kernel_flow.settings({"kernel_line": {"enabled": True}})
        self.assertTrue(st.enabled and st.approver == "coordinator" and st.require_guard and not why)
        for wrong in ({"enabled": "yes"}, {"enabled": True, "approver": "nobody"}, {"enabled": True, "aprover": "checks"},
                      {"enabled": True, "per_day": 0}, {"enabled": True, "base_branch": "a..b"}, True,
                      {"enabled": True, "suite_names": ["os"]}):
            with self.subTest(wrong=wrong):
                st, why = kernel_flow.settings({"kernel_line": wrong})
                self.assertFalse(st.enabled)
                self.assertIn("没有开", why)


if __name__ == "__main__":
    unittest.main()
