"""派活进程先换 Kernel 再读配置（#792，#710 的第 1 件）。

运行的 Kernel 换过之后，内核配置里又写进一项只有新 Kernel 认识的配置：派活进程下一圈让新 Kernel 的代码
（在它自己的进程里）核对这份配置，读得通就先换过去，不拿旧代码去读。Kernel 没换过、或者新 Kernel 也读不通时，
和以前一样。

这里的“新 Kernel”是这份代码的一份拷贝，多认一个角色 scout（旧代码不认）；换上去那一下（os.execv）换成记一笔。
不起实例、不联网、不要登录。
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from kernel import kernels, launcher, limits, parallel, survivors
from kernel.supervisor import Kernel

REPO = Path(__file__).resolve().parents[2]
NEW = "new-1"
# 换过去之后的那个进程读配置：用新 Kernel 的代码，读真的那一份
READ = ("import sys; sys.path.insert(0, sys.argv[1]); from kernel import launcher; "
        "from kernel.supervisor import Kernel; k = Kernel(sys.argv[2]); k.config.startable(k); "
        "print(launcher.model_for('scout'))")


class Switched(Exception):
    """kernels.reexec 被叫到了：真的那个从这里起就是新 Kernel 的进程，不再回来。"""


class Dm:
    def __init__(self) -> None:
        self.said = []

    def report(self, text: str) -> None:
        self.said.append(text)


class Case(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(os.path.realpath(tempfile.mkdtemp(prefix="sia-switch-first-")))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.home = self.tmp / "home"
        self.file = self.home / "kernel" / "config.json"
        self.file.parent.mkdir(parents=True)
        self.good = {
            "limits": {"per_attempt_usd": 5.0, "per_attempt_minutes": 10, "total_usd": 50.0},
            "sia_code_dir": str(REPO / "sia"),
            "agent": {"adapter": "fake", "behaviors": {}},
            "github": {"kind": "fake"},
            "decision_maker": {"kind": "fake"},
        }
        self.file.write_text(json.dumps(self.good))
        # 主目录放在哪里不归这个测试管（survivors.blind 看的是它）
        self.addCleanup(mock.patch.stopall)
        mock.patch.object(survivors, "blind", return_value="").start()
        self.addCleanup(launcher.use_models, {})
        self.k = Kernel(self.home)
        cfg, _ = self.k.config.startable(self.k)
        self.dm = Dm()
        self.pool = parallel.Pool(
            self.k, object(), self.dm, [], True, cfg, conf=parallel.InUse(self.k, cfg), queues=None, keeping=None,
            resumer=None, adopted={}, touched=[])
        self.addCleanup(parallel.InUse.over, self.k)
        mock.patch.object(kernels, "reexec", side_effect=self.gone).start()
        self.asked = mock.patch.object(parallel, "_new_kernel_reads", wraps=parallel._new_kernel_reads).start()

    def gone(self, k, target: Path, why: str) -> None:
        raise Switched(target.name, why)

    def write(self, **changed) -> dict:
        new = {**self.good, **changed}
        self.file.write_text(json.dumps(new))
        return new

    def switch(self) -> Path:
        """换上一个新 Kernel：存储里多一份，current 指着它（switch-kernel 做的就是这两件）。"""
        target = kernels.store(self.k) / NEW
        skip = shutil.ignore_patterns("__pycache__", "*.pyc")
        shutil.copytree(REPO / "kernel", target / "kernel", ignore=skip)
        shutil.copytree(REPO / "bin", target / "bin", ignore=skip)
        with open(target / "kernel" / "launcher.py", "a") as f:
            f.write("\nMODELS['scout'] = 'sonnet'\n")
        with open(target / "kernel" / "survivors.py", "a") as f:
            f.write("\n\ndef blind(home):\n    return ''\n")
        kernels.save_state(self.k, {"current": NEW, "previous": None, "pending": None})
        self.assertEqual(kernels.should_reexec(self.k), target)
        return target

    def events(self, kind: str) -> list:
        f = self.home / "kernel" / "records" / "events.jsonl"
        if not f.exists():
            return []
        return [e for e in map(json.loads, f.read_text().splitlines()) if e["event"] == kind]

    def rounds(self, n: int = 3) -> None:
        for _ in range(n):
            self.assertTrue(self.pool.switch_kernel())


class SwitchThenRead(Case):
    def new_only(self) -> dict:
        new = self.write(models={"scout": "model-s"})
        with self.assertRaises(limits.ConfigError):  # 正在跑的（旧）代码不认这一项
            launcher.checked_models(new["models"])
        return new

    def read_by_new(self, target: Path) -> str:
        r = subprocess.run([sys.executable, "-I", "-c", READ, str(target), str(self.home)],
                           capture_output=True, text=True, timeout=120)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return r.stdout.strip()

    def test_a_key_only_the_new_kernel_knows_is_read_after_switching(self):
        target = self.switch()
        self.new_only()
        with self.assertRaises(Switched) as caught:
            self.pool.switch_kernel()
        self.assertEqual(caught.exception.args, (NEW, "rolling"))
        # 旧代码没有去读它读不懂的配置：没有 config_reload_failed，也没有“换 Kernel 在等配置改好”
        self.assertEqual(self.events("config_reload_failed"), [])
        self.assertEqual(self.events("kernel_switch_waiting"), [])
        self.assertEqual(self.dm.said, [])
        self.assertEqual(self.read_by_new(target), "model-s")

    def test_written_before_the_switch_it_still_gets_there(self):
        self.new_only()
        self.rounds()  # Kernel 还没换：旧代码读不通，照旧说一次
        self.assertEqual(len(self.events("config_reload_failed")), 1)
        self.asked.assert_not_called()
        target = self.switch()
        with self.assertRaises(Switched):
            self.pool.switch_kernel()
        self.assertEqual(len(self.events("config_reload_failed")), 1)
        self.assertEqual(self.events("kernel_switch_waiting"), [])
        self.assertEqual(self.read_by_new(target), "model-s")

    def test_a_worker_not_yet_taken_over_is_waited_for_without_rereading(self):
        self.switch()
        self.new_only()

        class Starting:
            pid = -1

            def poll(self):
                return None
        self.pool.workers["a-0001"] = Starting()
        self.k.runs.get = lambda attempt_id: {}
        self.rounds()
        self.assertEqual(self.events("config_reload_failed"), [])
        self.assertEqual(self.asked.call_count, 1)
        self.k.runs.get = lambda attempt_id: {"supervisor_pid": -1}
        with self.assertRaises(Switched):
            self.pool.switch_kernel()


class NothingElseChanges(Case):
    def test_no_switch_and_the_config_is_reread_as_before(self):
        self.rounds()
        self.assertEqual(self.events("config_reloaded"), [])
        limits_ = {**self.good["limits"], "per_attempt_usd": 4.0}
        self.write(limits=limits_)
        self.rounds()
        self.assertEqual(len(self.events("config_reloaded")), 1)
        self.assertEqual(self.pool.cfg.limits.per_attempt_usd, 4.0)
        self.write(limits=limits_, parallel_attempts=0)
        self.rounds()
        self.assertEqual(len(self.events("config_reload_failed")), 1)
        self.assertEqual(len(self.dm.said), 1)
        self.assertEqual(self.pool.cfg.limits.per_attempt_usd, 4.0)
        self.asked.assert_not_called()
        kernels.reexec.assert_not_called()

    def test_switched_with_the_config_unchanged_asks_nothing(self):
        self.switch()
        with self.assertRaises(Switched) as caught:
            self.pool.switch_kernel()
        self.assertEqual(caught.exception.args, (NEW, "rolling"))
        self.asked.assert_not_called()

    def test_once_on_the_current_kernel_no_round_switches_again(self):
        target = self.switch()
        mock.patch.object(kernels, "RUNNING_ROOT", Path(os.path.realpath(target))).start()
        self.rounds()
        self.write(limits={**self.good["limits"], "per_attempt_usd": 4.0})
        self.rounds()
        self.assertEqual(len(self.events("config_reloaded")), 1)
        self.asked.assert_not_called()
        kernels.reexec.assert_not_called()

    def test_a_config_the_new_kernel_cannot_read_either_waits_as_before(self):
        self.switch()
        self.write(models={"nobody": "model-x"})
        self.rounds()
        self.assertEqual(len(self.events("config_reload_failed")), 1)
        self.assertEqual(len(self.events("kernel_switch_waiting")), 1)
        self.assertEqual(self.asked.call_count, 1)
        kernels.reexec.assert_not_called()
        self.file.write_text(json.dumps(self.good))  # 改好：照旧自动换上
        with self.assertRaises(Switched):
            self.pool.switch_kernel()


if __name__ == "__main__":
    unittest.main()
