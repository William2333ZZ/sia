"""看护 Agent（ADR-0026）：内核定时叫起一个实例替决定方做例行事；实例只提议，内核核对后执行。

只用假智能体、假 GitHub，不调用真实的 Claude Code，不花钱。测试缝与 tests/test_parallel 相同：
在临时 SIA 主目录里运行 `sia` 命令，看退出状态、报告、交付记录、决定方的待办和假 GitHub。
看护 Agent 的剧本写在内核配置 agent.behaviors.keeper 里：它把提议写进自己区域的 actions.json。

一条命令重跑：python3 -m unittest tests.test_keeper -v
"""

from __future__ import annotations

import json
import os
import shutil
import signal
import tempfile
import time
import unittest
from pathlib import Path

from kernel import gates, keeper, limits
from kernel.supervisor import Kernel
from tests import test_picking
from tests.test_gates import FAILS, Case as GatesCase
from tests.test_orchestration import REPO
from tests.test_parallel import impl_writes


def proposes(*actions, **behavior) -> dict:
    """看护 Agent 的剧本：把这些提议写进 actions.json（给字符串就原样写进去）。"""
    text = actions[0] if len(actions) == 1 and isinstance(actions[0], str) else json.dumps(actions, ensure_ascii=False)
    return {"write_files": {"actions.json": text}, **behavior}


def act(action: str, target, reason: str = "材料里看得出可以办", evidence=()) -> dict:
    return {"action": action, "target": target, "reason": reason, "evidence": list(evidence)}


class Mixin:
    """各场景共用：开关看护 Agent、读它留下的记录。"""

    def keep(self, mode: str | None, behavior: dict | None = None, **spec) -> None:
        f = self.home.kernel / "config.json"
        cfg = json.loads(f.read_text())
        cfg.pop("keeper", None)
        if mode is not None:
            cfg["keeper"] = {"mode": mode, "interval_minutes": 0.0001, **spec}  # 间隔极短：只要有新的事就起一轮
        cfg["agent"]["behaviors"]["keeper"] = behavior if behavior is not None else proposes()
        f.write_text(json.dumps(cfg, ensure_ascii=False))

    def rounds(self) -> list[dict]:
        return self.home.events("keeper_round")

    def actions(self) -> list[tuple]:
        return [(e["action"], e["target"], e["outcome"]) for e in self.home.events("keeper_action")]

    def why(self, index: int) -> str:
        return self.home.events("keeper_action")[index]["why"]

    def launched(self) -> list[Path]:
        return sorted((self.home.path / "work" / "keeper").glob("k-*"))

    def kernel(self) -> Kernel:
        return Kernel(self.home.path)

    def cfg(self):
        return limits.load(self.home.kernel / "config.json")

    def sia_ok(self, *args: str) -> str:
        r = self.home.sia(*args)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertNotIn("Traceback", r.stdout + r.stderr)
        return r.stdout


class Case(Mixin, GatesCase):
    def paused(self, implementers: dict, queued: int = 1) -> None:
        """第 1 项没做成，假 Claude 因此被暂停派活；再批准 queued 项排着。"""
        self.home.setup(implementers, parallel=2)
        self.config(pause_after_failures=1)
        self.approve(1)
        self.serve()
        self.assertEqual(list(gates.failure_streak(self.kernel(), 1)), ["fake"])
        for i in range(queued):
            self.home.file_and_approve(title=f"排着的第 {i + 2} 项", body="验收条件：做完。")


# ====================================================================== 不开就和以前一样；没事可看不起实例

class OffAndIdle(Case):
    def test_without_the_config_nothing_changes_and_no_instance_is_launched(self):
        self.paused({1: FAILS, 2: impl_writes({"sia/two.py": "Y = 1\n"})})
        for mode in (None, "off"):
            with self.subTest(mode=mode):
                self.keep(mode, proposes(act("unpause", "fake")))
                self.serve()
                self.assertEqual(len(self.home.attempts()), 1, "暂停着：排着的那项不该被派出去")
                self.assertEqual(self.rounds() + self.home.events("keeper_action"), [])
                self.assertEqual(self.launched(), [])
                self.assertFalse((self.home.kernel / "state" / "keeper.json").exists())
                self.assertNotIn("看护", self.sia_ok("status") + self.sia_ok("inbox"))
        self.assertIn("现在没开", self.sia_ok("keeper", "report"))

    def test_with_nothing_to_look_at_no_instance_is_launched(self):
        self.home.setup({1: impl_writes({"sia/one.py": "X = 1\n"})}, parallel=2)
        self.keep("on", proposes(act("escalate", "没事也说一句")))
        self.approve(1)
        self.serve()
        self.assertEqual(self.home.attempts()[0]["status"], "succeeded")
        self.assertEqual(self.rounds(), [])
        self.assertEqual(self.launched(), [])
        status = self.sia_ok("status")
        self.assertIn("看护 Agent：on 档", status)
        self.assertIn("还没有跑过", status)

    def test_a_wrong_config_is_off_and_says_how_to_fix_it(self):
        for spec, word in (({"mode": "yes"}, "keeper.mode"), ({"mode": "on", "speed": 1}, "不认识的项"),
                           ({"mode": "on", "allow": ["edit_config"]}, "keeper.allow"),
                           ({"mode": "on", "interval_minutes": 0}, "interval_minutes"),
                           ({"mode": "on", "max_actions_per_round": 0}, "max_actions_per_round")):
            with self.subTest(spec=spec):
                s, problem = keeper.settings({"keeper": spec})
                self.assertEqual(s.mode, "off")
                self.assertIn(word, problem)
        s, problem = keeper.settings({"keeper": {"mode": "on"}})
        self.assertEqual((s.allow, s.interval_minutes, s.max_actions_per_round, problem),
                         (("unpause", "resume", "close_issue"), 30, 5, ""))
        self.assertEqual(keeper.settings({})[0].mode, "off")


# ====================================================================== shadow：只记不做，事后对照

class Shadow(Case):
    def test_shadow_records_the_proposal_executes_nothing_and_the_report_tallies_agreement(self):
        self.paused({1: FAILS, 2: impl_writes({"sia/two.py": "Y = 1\n"})})
        self.keep("shadow", proposes(act("unpause", "fake", "那次没做成是网络断了"),
                                     tamper=["../materials/policy.md"]))
        self.serve()
        self.assertEqual(self.actions(), [("unpause", "fake", "shadow")])
        self.assertEqual(len(self.home.attempts()), 1, "shadow 档不该真的恢复派活")
        self.assertEqual(list(gates.failure_streak(self.kernel(), 1)), ["fake"])
        self.assertEqual([r["outcome"] for r in self.rounds()], ["ok"], "同一批事只看一轮")
        self.assertEqual(self.home.events("dispatch_unpaused"), [])
        self.assertNotIn("【看护", self.sia_ok("inbox"))

        # 材料是内核递的：规矩取自内核自己的那份，实例改不了；暂停的原因在里面。
        ws = self.launched()[0]
        self.assertEqual((ws / "materials" / "policy.md").read_text(), (REPO / "kernel" / "keeper_policy.md").read_text())
        self.assertIn("a-0001", (ws / "materials" / "paused.md").read_text())
        self.assertIn("报错", (ws / "materials" / "paused.md").read_text())
        for name in ("status.md", "stopped.md", "inbox.md", "runs.md"):
            self.assertTrue((ws / "materials" / name).is_file(), name)
        call = json.loads((ws / "review" / ".sia" / "fake-calls.jsonl").read_text().splitlines()[0])
        self.assertEqual(call["role"], "keeper")
        self.assertIn("refused", call["tamper"]["../materials/policy.md"])

        report = self.sia_ok("keeper", "report")
        self.assertIn("恢复派活（unpause）：提出 1 次；执行 0、拒绝 0、只记不做 1。", report)
        self.assertIn("你还没定 1 次", report)
        self.assertIn("一共起了 1 轮：跑成 1 轮", report)
        self.assertIn("词元", report)
        self.assertNotIn("$", report)
        # 决定方后来自己恢复了：对照里记成一致。
        self.sia_ok("unpause")
        report = self.sia_ok("keeper", "report")
        self.assertIn("你后来做了同样的事 1 次", report)
        self.assertIn("一致率 100%", report)
        self.assertIn("shadow 档", self.sia_ok("status"))


# ====================================================================== on：恢复派活

class Unpause(Case):
    def test_a_failure_streak_pause_is_lifted_and_the_queue_moves_again(self):
        self.paused({1: FAILS, 2: impl_writes({"sia/two.py": "Y = 1\n"})})
        self.keep("on", proposes(act("unpause", "fake", "那次没做成是网络断了", ["a-0001"])))
        self.serve()
        self.assertEqual(self.actions(), [("unpause", "fake", "executed")])
        self.assertEqual([a["status"] for a in self.home.attempts()], ["failed", "succeeded"])
        self.assertEqual([e.get("by") for e in self.home.events("dispatch_unpaused")], ["keeper"])
        self.assertIn("看护 Agent 恢复了", (self.home.kernel / "channel" / "reports.md").read_text())
        self.assertEqual(len(self.home.attempts()), 2, "看护的一轮不是一次 Run，不进尝试记录")
        self.assertIn("执行 1", self.sia_ok("status"))

    def test_a_second_unpause_without_a_success_in_between_is_refused_and_goes_to_a_person(self):
        self.paused({1: FAILS, 2: FAILS})
        self.keep("on", proposes(act("unpause", "fake", "看着像一时的")))
        self.serve()
        # 第一轮恢复了 → 第 2 项派出去又没做成 → 又停下 → 第二轮再提恢复：内核不办，上交给人。
        self.assertEqual(self.actions(), [("unpause", "fake", "executed"), ("unpause", "fake", "refused")])
        self.assertIn("恢复过它一次", self.why(1))
        self.assertEqual([a["status"] for a in self.home.attempts()], ["failed", "failed"])
        self.assertEqual(list(gates.failure_streak(self.kernel(), 1)), ["fake"])
        inbox = self.sia_ok("inbox")
        self.assertIn("【看护 1】", inbox)
        self.assertIn("sia unpause", inbox)
        self.assertIn("你还没看的 1 件", self.sia_ok("status"))
        self.assertEqual(len(self.rounds()), 2, "同一批事不再起第三轮")
        self.sia_ok("keeper", "read", "1")
        self.assertNotIn("【看护", self.sia_ok("inbox") + self.sia_ok("status"))
        self.assertEqual(self.home.sia("keeper", "read", "1").returncode, 2)

    def test_only_a_failure_streak_pause_can_be_lifted(self):
        self.paused({1: FAILS}, queued=0)
        k, cfg = self.kernel(), self.cfg()
        for target in ("fake-codex", "picking", "claude-code"):
            self.assertIn("不是因为连续没做成而暂停的", keeper.check(k, cfg, act("unpause", target)), target)
        self.assertEqual(keeper.check(k, cfg, act("unpause", "fake")), "")


# ====================================================================== on：续做、人叫停的不续

class Resume(Case):
    def stopped_run(self, by_person: bool) -> None:
        self.home.setup({1: impl_writes({"sia/one.py": "X = 1\n"}, sleep=60)}, parallel=2)
        self.approve(1)
        proc = self.home.background("serve")
        self.addCleanup(proc.kill)
        self.home.wait_for(lambda: len(self.home.events("call_started")) >= 1)
        if by_person:
            self.sia_ok("stop")
        else:
            proc.send_signal(signal.SIGTERM)  # 派活进程被系统结束（重启、换内核）：不是决定方叫停的
        proc.communicate(timeout=60)
        self.assertEqual(self.home.attempts()[0]["status"], "stopped")
        self.home.setup({1: impl_writes({"sia/one.py": "X = 1\n"})}, parallel=2)  # 这回不慢了

    def test_a_run_the_kernel_stopped_halfway_is_carried_on_once(self):
        self.stopped_run(by_person=False)
        self.keep("on", proposes(act("resume", "a-0001", "派活进程重启过，原因已经过去")))
        self.serve()
        self.assertEqual(self.actions(), [("resume", "a-0001", "executed")])
        a = self.home.attempts()[0]
        self.assertEqual((a["status"], a["resumes"]), ("succeeded", 1))
        self.assertEqual(len(self.rounds()), 1)
        # 每次 Run 只续一次：再停下就归人看。
        self.assertIn("没有停在半路", keeper.check(self.kernel(), self.cfg(), act("resume", "a-0001")))
        self.assertEqual(keeper.resume_problem({"id": "a-0001", "status": "stopped"}, {"a-0001"}, set(), set(), set()),
                         "看护 Agent 已经续做过它一次，再停下就归人看")

    def test_a_stopped_project_run_is_left_to_the_person(self):
        self.home.setup({}, parallel=2)
        theirs = {"id": "a-0001", "number": 1, "status": "stopped", "kind": "project", "reason": "取不到项目仓库",
                  "project": {"name": "front", "repo": "someone/sia-front"}}
        ours = {"id": "a-0002", "number": 2, "status": "stopped", "reason": "派活进程重启"}
        self.assertIn("外部项目", keeper.resume_problem(theirs, set(), set(), set(), set()))
        self.assertEqual(keeper.resume_problem(ours, set(), set(), set(), set()), "")
        facts = {"attempts": [theirs, ours], "items": [], "asked": set(), "human": set(), "taken": set(), "used": set()}
        seen = keeper.look(self.kernel(), self.cfg(), facts=facts)
        self.assertEqual(seen.resumable, ("a-0002",), "项目的 Run 不算可看的事，不为它起实例")

    def test_a_run_the_decision_maker_stopped_is_left_alone(self):
        self.stopped_run(by_person=True)
        self.keep("on", proposes(act("resume", "a-0001")), allow=["resume", "close_issue"])
        self.serve(expect=3)
        self.assertEqual(self.rounds(), [], "人叫停的 Run 不算可看的事，不起实例")
        self.assertEqual(self.home.attempts()[0]["status"], "stopped")
        k, cfg = self.kernel(), self.cfg()
        self.assertIn("sia stop", keeper.check(k, cfg, act("resume", "a-0001")))
        self.assertEqual(keeper.normalize(act("resume", 1))[0]["target"], "a-0001")
        self.assertIn("没有 a-0009 这次 Run", keeper.check(k, cfg, act("resume", "a-0009")))
        # 这张单还有没结束的 Run：不能关。
        self.assertIn("还在做它", keeper.check(k, cfg, act("close_issue", 1, evidence=["a-0001"])))


# ====================================================================== on：关单，和各种拒绝

class CloseIssue(Case):
    def test_a_done_item_is_closed_with_a_trace_and_everything_else_is_refused(self):
        dup = self.home.gh.create_issue("早先提的、内容一样的单", "验收条件：有 one.py。")
        self.home.setup({2: impl_writes({"sia/one.py": "X = 1\n"}), 3: FAILS}, parallel=2)
        self.config(pause_after_failures=1)
        done = self.home.file_and_approve(title="加 one.py", body=f"验收条件：有 one.py。做完它，#{dup} 也就做完了。")
        self.serve()                                              # a-0001 换上了新版本，这一张关掉
        self.home.file_and_approve(title="会失败的", body="验收条件：做不成。")
        self.serve()                                              # a-0002 没做成，假 Claude 暂停派活
        self.assertEqual([a["status"] for a in self.home.attempts()], ["succeeded", "failed"])
        queued = self.home.file_and_approve(title="已批准、排着的", body="验收条件：做完。")
        other = self.home.gh.create_issue("还没做的单", f"验收条件：还没做。和 #{dup}0 无关。")
        theirs = self.home.gh.create_issue("别的项目的单", f"见 #{done}。", labels=("project:front",))
        self.keep("on", proposes(
            act("close_issue", dup, "a-0001 做的那张单写明了连它一起做完", ["a-0001"]),
            act("close_issue", other, evidence=["a-0002"]),      # 依据的 Run 没换上
            act("close_issue", other, evidence=["a-9999"]),      # 依据的 Run 不存在
            act("close_issue", queued, evidence=["a-0001"]),     # 已批准、锁定
            act("close_issue", other),                           # 没给依据
            act("edit_config", "limits", "把上限调高"),           # 没有这种动作
            "随便写的一句话",                                     # 不是对象
            act("close_issue", other, evidence=["a-0001"]),      # 依据的 Run 换上了，但和这张单没关系
            act("close_issue", theirs, evidence=["a-0001"]),     # 外部项目的单
            act("close_issue", other, evidence=["a-0001"]),      # 超过每轮上限
        ), max_actions_per_round=9)
        self.serve()
        outcomes = [e["outcome"] for e in self.home.events("keeper_action")]
        self.assertEqual(outcomes, ["executed"] + ["refused"] * 9)
        for index, word in ((1, "a-0002 没有换上新版本"), (2, "a-9999 不是内核记录里的 Run"), (3, "已经批准"),
                            (4, "没有给依据"), (5, "不认识的动作"), (6, "不是一个对象"),
                            (7, f"a-0001 和 #{other} 对不上"), (8, "外部项目"), (9, "超过了每轮最多 9 条")):
            self.assertIn(word, self.why(index))
        issues = {i["number"]: i for i in self.home.gh.list_issues()}
        self.assertEqual(issues[dup]["state"], "closed")
        self.assertIn("看护 Agent", issues[dup]["comments"][-1])
        self.assertIn("a-0001", issues[dup]["comments"][-1])
        self.assertEqual([issues[n]["state"] for n in (queued, other, theirs)], ["open"] * 3)
        self.assertEqual(len(self.home.attempts()), 2, "没有提恢复：暂停照旧")
        report = self.sia_ok("keeper", "report")
        self.assertIn("关单（close_issue）：提出 8 次；执行 1、拒绝 7、只记不做 0。", report)
        self.assertIn("读不懂或不认识的提议：2 次", report)
        runs = (self.launched()[0] / "materials" / "runs.md").read_text()
        self.assertIn("对得上", runs)
        self.assertIn(f"#{theirs} 别的项目的单（标签：project:front）：不归你关：它是外部项目的工作项", runs)
        # 关过的单不能再关；锁定过、没批准的单也留给人。
        k, cfg = self.kernel(), self.cfg()
        self.assertIn("已经关了", keeper.check(k, cfg, act("close_issue", dup, evidence=["a-0001"])))
        self.sia_ok("approve", str(other))
        from kernel import workflow_host
        items = workflow_host.Items(self.home.kernel)
        items.set_approved(other, False)
        self.assertIn("锁定过", keeper.check(k, cfg, act("close_issue", other, evidence=["a-0001"])))
        # 做完了、GitHub 上却还开着的那一张（收尾时没关掉，批准已撤下）：做它的那次 Run 就是依据，锁定过也能关。
        gh = self.home.gh
        data = gh._load()
        data["issues"][str(done)]["state"] = "open"
        gh._write(data)
        items.set_approved(done, False)
        self.assertEqual(keeper.check(k, cfg, act("close_issue", done, evidence=["a-0001"])), "")
        # 同一张，锁定记录写着它属于某个项目：留给人。
        lock = items.get(done)["lock"]
        items.lock(done, lock["title"], lock["body"], "测试：改成项目的单", "front")
        self.assertIn("外部项目", keeper.check(k, cfg, act("close_issue", done, evidence=["a-0001"])))

    def test_a_cited_run_counts_only_if_it_did_that_item_or_its_locked_text_names_it(self):
        a = {"id": "a-0001", "item": {"number": 2, "title": "加 one.py"}}
        approvals = {"2": {"approved": True, "lock": {"title": "加 one.py（连 #7 一起）", "body": "见 #31 和 abc#9。"}}}
        self.assertTrue(keeper.run_did(a, 2, approvals), "它做的就是这一张")
        self.assertTrue(keeper.run_did(a, 7, approvals), "锁定的标题里提到")
        self.assertTrue(keeper.run_did(a, 31, approvals), "锁定的正文里提到")
        self.assertFalse(keeper.run_did(a, 3, approvals), "#31 不是 #3")
        self.assertFalse(keeper.run_did(a, 9, approvals), "abc#9 不是工作项编号的写法")
        self.assertFalse(keeper.run_did(a, 7, {}), "没有锁定记录：现在的正文不算数")
        self.assertFalse(keeper.run_did({"id": "a-0002", "item": None}, 7, approvals), "没有工作项的 Run")


# ====================================================================== 跑坏的一轮不影响派活和别的 Run

class BrokenRounds(Case):
    def test_garbage_output_or_a_crashing_instance_leaves_serve_and_the_other_run_alone(self):
        for name, behavior, word in (("garbage", proposes("{这不是 JSON"), "不是 JSON"),
                                     ("not-a-list", proposes('{"action": "unpause"}'), "不是一个数组"),
                                     ("crash", {"error": True}, "实例报错了")):
            with self.subTest(name):
                self.setUp()
                self.home.setup({1: FAILS, 2: impl_writes({"sia/two.py": "Y = 1\n"}, sleep=2)}, parallel=2)
                self.config(pause_after_failures=1)
                self.two_programs()
                self.approve(1)
                self.serve()                                      # 假 Claude 没做成，暂停；假 Codex 照常
                self.keep("on", behavior)
                self.home.file_and_approve(title="另一家做的", body="验收条件：做完。")
                r = self.serve()
                self.assertNotIn("Traceback", r.stdout + r.stderr)
                second = self.home.attempts()[1]
                self.assertEqual((second["status"], second["programs"]["implementer"]), ("succeeded", "fake-codex"))
                self.assertEqual(len(self.home.attempts()), 2)
                self.assertEqual([r["outcome"] for r in self.rounds()], ["failed"] * keeper.MAX_FAILED_ROUNDS)
                self.assertIn(word, self.rounds()[0]["why"])
                self.assertEqual(self.home.events("keeper_action"), [])
                # 看护跑坏不算进任何一家的连续失败：假 Codex 没被暂停，假 Claude 还是原来那一次。
                self.assertEqual(gates.failure_streak(self.kernel(), 1), {"fake": [1]})
                self.assertIn("连着 3 轮没跑成", self.sia_ok("inbox"))
                self.assertIn("没跑成", self.sia_ok("status"))
                self.assertIn("没跑成 3 轮", self.sia_ok("keeper", "report"))
                self.serve()
                self.assertEqual(len(self.rounds()), keeper.MAX_FAILED_ROUNDS, "同一批事不再重试")


class Stop(Case):
    def test_the_stop_switch_ends_a_round_in_flight(self):
        self.paused({1: FAILS}, queued=0)
        self.keep("on", {"hang": True})
        proc = self.home.background("serve")
        self.addCleanup(proc.kill)
        calls = self.home.path / "work" / "keeper" / "k-0001" / "review" / ".sia" / "fake-calls.jsonl"
        self.home.wait_for(calls.exists)
        pid = json.loads(calls.read_text().splitlines()[0])["pid"]
        started = time.monotonic()
        self.sia_ok("stop")
        proc.communicate(timeout=60)
        self.assertLess(time.monotonic() - started, 30)
        self.assertEqual([r["outcome"] for r in self.rounds()], ["stopped"])
        with self.assertRaises(ProcessLookupError):
            os.kill(pid, 0)
        self.assertFalse((self.home.kernel / "state" / "stop").exists())
        self.assertIn("被叫停", self.sia_ok("status"))


# ====================================================================== 批准 Order：默认只记不做

class ApproveOrder(Mixin, test_picking.Case):
    @classmethod
    def setUpClass(cls) -> None:
        # 选活要用的、带着 order.py 的 sia/（和 tests/test_picking.setUpModule 拼的是同一份）。
        root = Path(tempfile.mkdtemp(prefix="sia-keeper-code-"))
        cls.addClassCleanup(shutil.rmtree, root, ignore_errors=True)
        shutil.copytree(REPO / "sia", root / "sia", ignore=shutil.ignore_patterns("__pycache__"))
        shutil.copy2(REPO / "tests" / "fixtures" / "order_checker" / "order.py", root / "sia" / "order.py")
        test_picking.CODE = root / "sia"

    def picked(self, *orders, note: str = "", **keep) -> None:
        self.home.setup_picking(test_picking.picker(*orders, **({"result": {"note": note}} if note else {})),
                                {"max_empty_rounds": 1},
                                implementers={1: impl_writes({"sia/hello.py": "X = 1\n"})},
                                decision=test_picking.CLI)
        self.serve()                                              # 选活 Run 提了草稿，等决定方批准
        self.assertEqual([i["what"] for i in self.home.inbox()], ["选活提出的工作项"] * len(orders))
        self.keep("on", **keep)

    def test_by_default_it_is_only_recorded_and_compared_with_what_the_person_did(self):
        self.picked(test_picking.order("给 hello 命令加一个 --name 参数"),
                    behavior=proposes(act("approve_order", 1, "范围小、退得回来")))
        self.serve()
        self.assertEqual(self.actions(), [("approve_order", 1, "shadow")])
        self.assertIn("keeper.allow 里没有 approve_order", self.why(0))
        self.assertEqual(len(self.home.inbox()), 1, "默认不真批")
        self.assertEqual(self.home.approved(), set())
        self.assertIn("你可以提议", (self.launched()[0] / "materials" / "inbox.md").read_text())
        self.sia_ok("accept", "1")
        self.assertIn("批准 Order（approve_order）：提出 1 次；执行 0、拒绝 0、只记不做 1。只记不做的里："
                      "你后来做了同样的事 1 次", self.sia_ok("keeper", "report"))

    def test_when_allowed_a_plain_order_is_approved_and_one_the_kernel_screens_out_is_not(self):
        self.picked(test_picking.order("给 hello 命令加一个 --name 参数"),
                    test_picking.order("把新版本推送到 GitHub 并打 tag"),
                    test_picking.order("给 hello 命令加一个 --shout 参数"),
                    behavior=proposes(act("approve_order", 1), act("approve_order", 2), act("approve_order", 3),
                                      act("approve_order", 9)),
                    allow=["unpause", "resume", "close_issue", "approve_order"],
                    note="越过 p0 的 #61：它在等别的 Run")
        # 第 3 张在批准前被标成了外部项目的活（ADR-0025）：项目的事都留给人。
        theirs = keeper.order_issue(self.home.inbox()[2])
        self.home.gh.add_label(theirs, "project:front")
        self.serve()
        self.assertEqual(self.actions(), [("approve_order", 1, "executed"), ("approve_order", 2, "refused"),
                                          ("approve_order", 3, "refused"), ("approve_order", 9, "refused")])
        self.assertIn("对外发布", self.why(1))
        self.assertIn(f"#{theirs} 是外部项目的工作项", self.why(2))
        self.assertIn("没有还开着的第 9 项", self.why(3))
        self.assertEqual([i["number"] for i in self.home.inbox()], [2, 3])
        self.assertNotIn(theirs, self.home.approved())
        done = [a for a in self.home.attempts() if a.get("item")]
        self.assertEqual([(a["item"]["number"], a["status"]) for a in done], [(1, "succeeded")])
        inbox = (self.launched()[0] / "materials" / "inbox.md").read_text()
        self.assertIn("只能由人批准", inbox)
        self.assertIn("外部项目", inbox)
        self.assertEqual(inbox.count("选活那一轮（a-0001）自己的说明：\n\n越过 p0 的 #61：它在等别的 Run"), 3)

    def test_orders_on_another_line_and_other_inbox_items_stay_with_the_person(self):
        clean = test_picking.order("给 hello 命令加一个 --name 参数")
        body = "#7 标题\n为什么要你批准：没开自动批准。\n\n" + keeper.order_drafts.body(clean, "a-0001")
        self.assertEqual(keeper.order_problem({"content": body}), "")
        other = {**clean, "line": {"name": "board", "reason": "别的项目"}}
        self.assertIn("Line", keeper.order_problem({"content": keeper.order_drafts.body(other, "a-0001")}))
        self.assertIn("读不出", keeper.order_problem({"content": "#7 一张不带草稿的单"}))
        self.assertEqual(keeper.order_issue({"content": body}), 7)
        self.assertIsNone(keeper.order_issue({"content": "没有编号的一段话 #7"}))
        self.assertFalse(keeper._is_order({"kind": "approval", "what": "把工作项标成 ready-for-agent"}))
        self.assertFalse(keeper._is_order({"kind": "question", "question": "用哪个库？"}))


if __name__ == "__main__":
    unittest.main()
