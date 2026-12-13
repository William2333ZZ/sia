"""派活闸（ADR-0021）：无人值守时只在真出问题时暂停派新活，按程序分开，从不打断正在做的 Run。

- 连续没做成：一家最近 N 次 Run 全都没做成 → 暂停给它派新活，等决定方 `sia unpause`；
- 套餐撞限：Run 按叫停处理（不算失败、不撤批准），这一家暂停派活，到恢复时间自动接着派、自动续做；
- 每个 Run 的上限、叫停、回退照旧（见 test_plan_usage、test_kernel_skeleton）。

只用假智能体。一条命令重跑：python3 -m unittest tests.test_gates -v
"""

from __future__ import annotations

import json
import tempfile
import time
import types
import unittest
from pathlib import Path
from unittest import mock

from kernel import gates, runs
from tests.test_parallel import Case as ParallelCase, impl_writes

FAILS = {"turns": [{"error": True, "result": {"skill": "implement"}}]}


class Died(BaseException):
    """The process ended at this point."""


def died() -> None:
    raise Died


def a_run_fails(k) -> None:
    """A Run of fake's ends as failed (one in another slot, ending at that moment)."""
    a = k.runs.create("ends while an unpause is being written")
    a["programs"] = {"implementer": "fake", "reviewer": "fake"}
    k.runs.end_segment(a, runs.Finished.failed("报错"))


def unpause_cut(k, unpause, between) -> None:
    """Call unpause(), and between() right after the first of its two writes, whichever order they come in:
    the dispatch_unpaused event in the record and the time in gates.json (#775)."""
    first = []

    def after(write, counts):
        def wrapped(*args, **kwargs):
            out = write(*args, **kwargs)
            if counts(*args) and not first:
                first.append(write)
                between()
            return out
        return wrapped

    with mock.patch.object(gates, "clear", after(gates.clear, lambda *_: True)), \
            mock.patch.object(k.record, "event", after(k.record.event, lambda kind, *_: kind == "dispatch_unpaused")):
        unpause()


class Case(ParallelCase):
    def config(self, **values) -> None:
        f = self.home.kernel / "config.json"
        cfg = json.loads(f.read_text())
        cfg.update(values)
        f.write_text(json.dumps(cfg, ensure_ascii=False))

    def two_programs(self) -> None:
        f = self.home.kernel / "config.json"
        cfg = json.loads(f.read_text())
        cfg["agent"]["slots"] = [{"implementer": "fake", "reviewer": "fake"},
                                 {"implementer": "fake-codex", "reviewer": "fake-codex"}]
        f.write_text(json.dumps(cfg, ensure_ascii=False))

    def by_item(self) -> dict:
        return {a["item"]["number"]: a for a in self.home.attempts()}

    def kernel(self):
        from kernel.supervisor import Kernel
        return Kernel(str(self.home.path))

    def paused_by_the_last_of(self, count: int):
        """count Runs of fake's fail one after another, each but the last followed by `sia unpause`. With a pause
        after one failure, fake is now paused by the last Run alone."""
        self.home.setup({n: FAILS for n in range(1, count + 1)}, parallel=2)
        self.config(pause_after_failures=1)
        for n in range(1, count + 1):
            if n > 1:
                self.assertEqual(self.home.sia("unpause").returncode, 0)
            self.home.file_and_approve(title=f"第 {n} 项", body=f"验收条件：第 {n} 项。")
            self.serve()
        k = self.kernel()
        self.assertEqual(gates.failure_streak(k, 1), {"fake": [count]})
        return k


class FailureStreak(Case):
    def test_a_streak_pauses_new_work_without_interrupting_the_run_in_progress_and_unpause_resumes(self):
        # 第 1 项慢、最后自己报错；第 2 项马上失败。
        slow = {"turns": [{"result": {"skill": "implement"}, "sleep": 3}, {"error": True, "result": {}}]}
        self.home.setup({1: slow, 2: FAILS, 3: impl_writes({"sia/three.py": "Z = 1\n"})}, parallel=2)
        self.config(pause_after_failures=1)
        one, two = self.approve(2)
        self.serve()
        by_item = self.by_item()
        self.assertEqual(by_item[two]["status"], "failed")
        paused = self.home.events("dispatch_paused")
        self.assertEqual([(e["program"], e["gate"]) for e in paused], [("fake", "failures")])
        # 闸在第 2 项失败时关上，正在做的第 1 项没被打断：之后照常调用，按它自己的结果收尾。
        ev = self.home.events()
        closed_at = ev.index(paused[0])
        self.assertTrue(any(e["event"] == "call_started" and e["attempt"] == by_item[one]["id"]
                            for e in ev[closed_at:]))
        self.assertEqual(by_item[one]["status"], "failed")
        self.assertIn("报错", by_item[one]["reason"])
        # 关着时：新批准的不派，`sia status` 说清楚哪道闸、依据的数字、怎样恢复。
        three = self.home.file_and_approve(title="第三项", body="验收条件：第三项。")
        self.serve()
        self.assertEqual(len(self.home.attempts()), 2)
        status = self.home.sia("status").stdout
        self.assertIn("SIA 暂停给 假 Claude 派新活", status)
        self.assertIn(f"最近 1 次 Run（第 {by_item[one]['number']} 次）全都没做成", status)
        self.assertIn("sia unpause", status)
        # 决定方恢复：从现在起重新数，接着派。
        r = self.home.sia("unpause")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("恢复派活了", r.stdout)
        self.serve()
        self.assertEqual(self.by_item()[three]["status"], "succeeded")
        self.assertNotIn("暂停给", self.home.sia("status").stdout)

    def test_successes_and_abandoned_runs_break_or_skip_the_count(self):
        from kernel import gates
        self.home.setup({1: FAILS, 2: impl_writes({"sia/ok.py": "X = 1\n"}), 3: FAILS}, parallel=2)
        self.config(pause_after_failures=2)
        self.approve(1)
        self.serve()
        self.home.file_and_approve(title="做得成的", body="验收条件：做得成。")
        self.serve()
        self.home.file_and_approve(title="又一个失败", body="验收条件：会失败。")
        self.serve()
        statuses = [a["status"] for a in self.home.attempts()]
        self.assertEqual(statuses, ["failed", "succeeded", "failed"])
        k = self.kernel()
        self.assertEqual(gates.failure_streak(k, 2), {})  # 中间换上过一次：不算连续

    def test_one_program_paused_leaves_the_other_working(self):
        self.home.setup({1: FAILS, 2: impl_writes({"sia/two.py": "Y = 1\n"})}, parallel=2)
        self.config(pause_after_failures=1)
        self.two_programs()
        self.approve(1)
        self.serve()
        self.assertEqual(self.home.attempts()[0]["status"], "failed")
        self.assertEqual(self.home.attempts()[0]["programs"]["implementer"], "fake")
        self.home.file_and_approve(title="第二项", body="验收条件：第二项。")
        self.serve()
        second = self.home.attempts()[1]
        self.assertEqual(second["status"], "succeeded", second["reason"])
        self.assertEqual(second["programs"]["implementer"], "fake-codex")  # 只给没被挡的那一家派

    def test_an_unpause_cut_short_between_its_two_writes_still_holds(self):
        k = self.paused_by_the_last_of(2)
        with self.assertRaises(Died):
            unpause_cut(k, k.unpause, died)
        self.assertEqual(gates.failure_streak(k, 1), {})

    def test_a_run_that_fails_while_an_unpause_is_written_counts(self):
        k = self.paused_by_the_last_of(1)
        unpause_cut(k, k.unpause, lambda: a_run_fails(k))
        self.assertEqual(gates.failure_streak(k, 1), {"fake": [2]})


class RefusedCandidates(unittest.TestCase):
    """#780: a Kernel candidate the approver or the Kernel Line's static gate refused is the review working, not the
    program failing. Its Run still ends as failed; it neither counts toward the pause nor breaks a streak."""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.k = types.SimpleNamespace(kernel_dir=Path(tmp.name))
        (self.k.kernel_dir / "records").mkdir()
        self.attempts, self.lines = [], []

    def failed(self, **cause) -> int:
        number = len(self.attempts) + 1
        self.attempts.append({"id": f"a-{number:04d}", "number": number, "programs": {"implementer": "fake"}})
        self.lines.append({"time": "2026-01-01T00:00:00Z", "event": "attempt_ended", "attempt": f"a-{number:04d}",
                           "status": "failed", **cause})
        return number

    def streak(self, n: int) -> dict:
        (self.k.kernel_dir / "records" / "events.jsonl").write_text("".join(json.dumps(x) + "\n" for x in self.lines))
        return gates.failure_streak(self.k, n, self.attempts)

    def test_five_refused_candidates_in_a_row_do_not_pause_and_a_real_failure_among_them_counts(self):
        for by in ("approver", "gate", "approver", "approver", "gate"):
            self.failed(refused_by=by)
        self.assertEqual(self.streak(5), {})
        real = self.failed()
        self.failed(refused_by="approver")
        self.assertEqual(self.streak(1), {"fake": [real]})
        again = self.failed()
        self.assertEqual(self.streak(2), {"fake": [real, again]})


class OneAtATime(Case):
    def test_serial_serve_stops_after_the_streak_too(self):
        self.home.setup({1: FAILS, 2: FAILS, 3: impl_writes({"sia/z.py": "Z = 1\n"})}, parallel=None)
        self.config(pause_after_failures=2)
        self.approve(3)
        r = self.home.sia("serve", timeout=300)
        self.assertEqual(r.returncode, 3, r.stdout + r.stderr)
        self.assertIn("最近 2 次 Run", r.stdout)
        self.assertEqual(len(self.home.attempts()), 2)


class QuotaHit(Case):
    def test_a_quota_hit_pauses_that_program_and_everything_resumes_by_itself(self):
        # 重置时间留足：两次 serve 加上中间的核对要在它之前做完。机器挤时 5 秒不够（全量里出现过）。
        resets = int(time.time() + 20)
        impl = impl_writes({"sia/x.py": "X = 1\n"})
        impl["turns"][0].update(quota=True, plan={"windows": {"five_hour": 100}, "resets_at": resets,
                                                  "status": "rejected"})
        self.home.setup({1: impl, 2: impl_writes({"sia/y.py": "Y = 1\n"})}, parallel=2)
        one = self.approve(1)[0]
        self.serve(expect=3)
        a = self.home.attempts()[0]
        self.assertEqual((a["status"], a["stop_kind"]), ("stopped", "plan"))  # 叫停，不是失败
        self.assertTrue(json.loads((self.home.kernel / "state" / "items.json").read_text())[str(one)]["approved"])
        two = self.home.file_and_approve(title="第二项", body="验收条件：第二项。")
        self.serve(expect=3)
        self.assertEqual(len(self.home.attempts()), 1)  # 撞限的这一家不派新活
        self.assertEqual([e["gate"] for e in self.home.events("dispatch_paused")], ["quota"])
        self.assertIn("报套餐额度用完了", self.home.sia("status").stdout)
        time.sleep(max(0.0, resets - time.time()) + 0.5)
        self.serve()
        by_item = self.by_item()
        self.assertEqual(by_item[one]["status"], "succeeded", by_item[one]["reason"])
        self.assertEqual(by_item[one]["resumes"], 1)
        self.assertEqual(by_item[two]["status"], "succeeded", by_item[two]["reason"])


class GitHubWritesCatchUp(Case):
    """正式运行 a-0111：换上之后关单时 GitHub 抖了一下（graphql: EOF），#262 一直开着，要人手工补关。"""

    def test_a_brief_hiccup_is_retried_and_a_longer_outage_is_caught_up_later(self):
        self.home.setup({1: impl_writes({"sia/x.py": "X = 1\n"}), 2: impl_writes({"sia/y.py": "Y = 1\n"})}, parallel=2)
        one = self.approve(1)[0]
        self.home.gh.fail_next("close", 2)  # 抖两下：重试就过去了
        self.serve()
        self.assertEqual(self.home.gh.get_issue(one)["state"], "closed")
        self.assertEqual(len([c for c in self.home.gh.get_issue(one)["comments"] if "SIA 完成了这一项" in c]), 1)
        # 一直关不掉：记进待补做清单，status 里看得到；GitHub 好了，派活进程下一轮自己补关。
        two = self.home.file_and_approve(title="第二项", body="验收条件：第二项。")
        self.home.gh.fail_next("close", -1)
        self.serve()
        self.assertEqual(self.home.gh.get_issue(two)["state"], "open")
        self.assertIn("GitHub 上还有 1 件收尾没补成", self.home.sia("status").stdout)
        self.home.gh.fail_next("close", 0)
        self.serve()
        self.assertEqual(self.home.gh.get_issue(two)["state"], "closed")
        self.assertTrue(self.home.events("github_todo_done"))
        self.assertNotIn("收尾没补成", self.home.sia("status").stdout)

    def test_a_closing_comment_that_fails_after_the_close_is_left_later_and_the_issue_is_not_closed_again(self):
        """The Kernel closes first and comments after (a failed close must leave no "closed" comment); so a close can
        go through while its comment does not. That comment is kept and left later, once."""
        from kernel import desks, github_channel
        from kernel.supervisor import Kernel
        self.home.setup({})
        gh = self.home.gh
        first, second = gh.create_issue("一", "x"), gh.create_issue("二", "x")
        desk = desks.sia(Kernel(self.home.path))
        with mock.patch.object(github_channel, "READ_RETRY_DELAYS", (0,)):
            gh.fail_next("comment", -1)
            desks.close(desk, first, "SIA 完成了这一项", "a-0001")              # settling a Run
            desks.todo_add(desk, {"op": "close", "issue": second, "attempt": "a-0002"}, RuntimeError("x"))
            self.assertEqual(desks.catch_up(desk), 2)                          # catching up a close from before
            self.assertEqual([gh.get_issue(n)["state"] for n in (first, second)], ["closed", "closed"])
            self.assertEqual([t["op"] for t in desks.todo_list(desk)], ["comment", "comment"])
            gh.fail_next("comment", 0)
            self.assertEqual(desks.catch_up(desk), 0)
            self.assertEqual(desks.catch_up(desk), 0)
        self.assertEqual(gh.get_issue(first)["comments"], ["SIA 完成了这一项"])
        self.assertEqual(gh.get_issue(second)["comments"], ["SIA 完成了这一项（a-0002），补关。"])


    def test_a_closing_comment_is_dropped_when_the_issue_was_reopened_meanwhile(self):
        from kernel import desks, github_channel
        from kernel.supervisor import Kernel
        self.home.setup({})
        gh = self.home.gh
        n = gh.create_issue("一", "x")
        desk = desks.sia(Kernel(self.home.path))
        with mock.patch.object(github_channel, "READ_RETRY_DELAYS", (0,)):
            gh.fail_next("comment", -1)
            desks.close(desk, n, "SIA 完成了这一项", "a-0001")
            gh.fail_next("comment", 0)
            data = gh._load()                                                  # a person opens it again
            data["issues"][str(n)].update(state="open", state_reason="reopened")
            gh._write(data)
            self.assertEqual(desks.catch_up(desk), 0)
        self.assertEqual((gh.get_issue(n)["state"], gh.get_issue(n)["comments"]), ("open", []))


if __name__ == "__main__":
    unittest.main()
