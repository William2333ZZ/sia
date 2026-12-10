"""没有新配置就和以前一样（ADR-0027 第 1 步）：同一段剧本，派活次序、交付记录、批准记录和改之前录下的一字不差。

剧本：两张同时做（一张做成、一张没做成）→ 一张到了上限、续做 → 一张中途提问、答完接着做 →
两张有先后的 → 自己选活、批准、做完。对照 tests/fixtures/replay_golden.json，它是在 master b3aa653
（1b 动手之前）上录的；只有要改默认行为的内核变更才许重录：

    SIA_RECORD_REPLAY=1 python3 -m unittest tests.test_replay
"""

import json
import os
import unittest
from pathlib import Path

from tests import test_picking
from tests.test_gates import FAILS
from tests.test_parallel import impl_writes, reviewer_note

GOLDEN = Path(__file__).resolve().parent / "fixtures" / "replay_golden.json"
setUpModule = test_picking.setUpModule  # 选活要用的那份带 order.py 的代码

# 逐条对照的字段。别的（时间、花费、说明文字、代码目录）每次都不一样，或不是这里要守的。
FIELDS = ("issue", "item", "slot", "programs", "action", "status", "phase", "op", "ok", "program", "gate", "label",
          "parallel", "done", "failed", "version", "by", "open_items")
TOGETHER = (1, 2)  # 这两次 Run 同时做：谁先占到哪个工位说不准，只比两个工位合起来


def one_per_line(seen: dict) -> str:
    """录的时候一条一行，改动看得清。"""
    def entry(v) -> str:
        return json.dumps(v, ensure_ascii=False)

    def part(v) -> str:
        rows = [f"{entry(x)}: {entry(y)}" for x, y in v.items()] if isinstance(v, dict) else [entry(x) for x in v]
        return ("{%s}" if isinstance(v, dict) else "[%s]") % ("\n  " + ",\n  ".join(rows) + "\n ")
    return "{\n" + ",\n".join(f" {entry(name)}: {part(v)}" for name, v in seen.items()) + "\n}\n"


class Replay(test_picking.Case):
    def one_round(self, *expect: int) -> None:
        r = self.home.sia("serve", "--until-idle", timeout=300)
        self.assertNotIn("Traceback", r.stdout + r.stderr)
        self.assertIn(r.returncode, expect, r.stdout + r.stderr)

    def do(self, *args: str) -> None:
        r = self.home.sia(*args, timeout=300)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def change(self, part: str, **values) -> None:
        f = self.home.kernel / "config.json"
        cfg = json.loads(f.read_text())
        cfg[part].update(values)
        f.write_text(json.dumps(cfg, ensure_ascii=False))

    def test_the_same_script_gives_the_same_records_as_before(self):
        costly = impl_writes({"sia/three.py": "X = 3\n"})
        costly["turns"][0]["cost"] = 0.6
        self.home.setup_picking(
            test_picking.picker(test_picking.order("给 hello 命令加一个 --name 参数")),
            {"enabled": False, "max_open_items": 1, "max_empty_rounds": 1},
            implementers={1: impl_writes({"sia/one.py": "X = 1\n"}, sleep=1), 2: FAILS, 3: costly,
                          4: impl_writes({"sia/four.py": "X = 4\n"}, ask="用哪个名字？"),
                          5: impl_writes({"sia/five.py": "X = 5\n"}), 6: impl_writes({"sia/six.py": "X = 6\n"}),
                          7: impl_writes({"sia/seven.py": "X = 7\n"})},
            decision=test_picking.CLI)
        f = self.home.kernel / "config.json"
        cfg = json.loads(f.read_text())
        cfg["agent"]["behaviors"]["reviewer"]["items"]["7"] = reviewer_note(7)
        f.write_text(json.dumps(cfg, ensure_ascii=False))

        for i in (1, 2):
            self.home.file_and_approve(title=f"第 {i} 项", body=f"验收条件：第 {i} 项。")
        self.one_round(0)

        self.change("limits", per_attempt_usd=0.5)
        self.home.file_and_approve(title="第 3 项", body="验收条件：第 3 项。")
        self.one_round(3)
        self.change("limits", per_attempt_usd=5.0)
        self.do("resume", "3")

        self.home.file_and_approve(title="第 4 项", body="验收条件：第 4 项。")
        self.one_round(3)
        self.do("answer", str(self.home.inbox()[0]["number"]), "随你")
        self.one_round(0)

        later = self.home.gh.create_issue("第 5 项", "验收条件：第 5 项。", blocked_by=(6,))
        first = self.home.gh.create_issue("第 6 项", "验收条件：第 6 项。")
        self.do("approve", str(later), str(first))
        self.one_round(0)

        self.home.set_picking(enabled=True)
        self.one_round(0)
        self.do("accept", str(self.home.inbox()[0]["number"]))
        self.one_round(0)

        seen = self.seen()
        if os.environ.get("SIA_RECORD_REPLAY"):
            GOLDEN.write_text(one_per_line(seen))
        self.maxDiff = None
        self.assertEqual(seen, json.loads(GOLDEN.read_text()))

    def seen(self) -> dict:
        """要对照的东西。同时做的 Run 之间谁的记录先写说不准，所以派活的记录和每次 Run 的记录分开列。"""
        by_run: dict[str, list] = {}
        dispatch = []
        for e in self.home.events():
            line = [e["event"], {f: e[f] for f in FIELDS if f in e}]
            run = e.get("attempt")
            if run in {f"a-{n:04d}" for n in TOGETHER}:
                line[1].pop("slot", None)
            if e["event"] in ("work_picked", "attempt_started", "worker_started"):
                dispatch.append([run, *line])
            by_run.setdefault(run or "", []).append(line)
        items = json.loads((self.home.kernel / "state" / "items.json").read_text())
        for rec in items.values():
            lock = rec.get("lock") or {}
            lock.pop("locked_at", None)
            for h in lock.get("history", []):
                h.pop("at")
        keep = ("id", "kind", "status", "phase", "programs", "resumes", "stop_kind")
        attempts = self.home.attempts()
        return {"dispatch": dispatch, "events": [[r, *x] for r in sorted(by_run) for x in by_run[r]], "items": items,
                "runs": [{**{f: a[f] for f in keep if f in a}, "item": (a["item"] or {}).get("number"),
                          "slot": None if a["number"] in TOGETHER else a.get("slot")} for a in attempts],
                "together": sorted(a["slot"] for a in attempts if a["number"] in TOGETHER),
                "state_keys": sorted({f for a in attempts for f in a}),
                "state_files": sorted(p.name for p in (self.home.kernel / "state").iterdir()
                                      if p.suffix == ".json")}


if __name__ == "__main__":
    unittest.main()
