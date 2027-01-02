"""With no new config, nothing changes (ADR-0027 step 1): the same script gives the same dispatch order, delivery
records and approval records as recorded before the change, word for word.

Three scripts. One: two Orders at once (one succeeds, one fails), then one hits its limit and resumes, then one asks a
question mid-way and goes on after the answer, then two in order, then picking, approval, done. Two: one Order at a
time, a blocked program swapped for another. Three: serving all along, with `sia resume`, a config change and one
program blocked mid-way.
Compared with tests/fixtures/replay_*.json, all recorded on master b3aa653 (before 1b). Only a Kernel change meant to
change default behavior may re-record them (the English slices of ADR-0038 changed only the recorded lock reasons;
cleaning an ended Run's state folders added only the Run key state_programs; the one serve loop of ADR-0016 added to
Two a worker process for each Run and the announced dispatch gate; a step whose program broke off is done once more, which
added a second call to the Run that fails in One and Two, and the Run key again; an idle report counts a Run that was
resumed too, which gave the second one in Three its Order; only the event log says who was told to go on, which took a
state file out of Three):

    SIA_RECORD_REPLAY=1 python3 -m unittest tests.test_replay
"""

import json
import os
import time
import unittest
from pathlib import Path

from tests import test_picking
from tests.test_gates import FAILS
from tests.test_parallel import impl_writes, reviewer_note

FIXTURES = Path(__file__).resolve().parent / "fixtures"

# The fields compared one by one. The rest (times, costs, wording, code folders) differ every time, or are not what this guards.
FIELDS = ("issue", "item", "slot", "programs", "action", "status", "phase", "op", "ok", "program", "gate", "label",
          "parallel", "done", "failed", "version", "by", "open_items")
TOGETHER = (1, 2)  # these two Runs work at once: which takes which slot is not fixed, so only both slots together are compared


def one_per_line(seen: dict) -> str:
    """One entry per line when recorded, so changes are easy to see."""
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
            test_picking.picker(test_picking.order("Add a --name option to the hello command")),
            {"enabled": False, "max_open_items": 1, "max_empty_rounds": 1},
            implementers={1: impl_writes({"sia/one.py": "X = 1\n"}, sleep=1), 2: FAILS, 3: costly,
                          4: impl_writes({"sia/four.py": "X = 4\n"}, ask="Which name?"),
                          5: impl_writes({"sia/five.py": "X = 5\n"}), 6: impl_writes({"sia/six.py": "X = 6\n"}),
                          7: impl_writes({"sia/seven.py": "X = 7\n"})},
            decision=test_picking.CLI)
        f = self.home.kernel / "config.json"
        cfg = json.loads(f.read_text())
        cfg["agent"]["behaviors"]["reviewer"]["items"]["7"] = reviewer_note(7)
        f.write_text(json.dumps(cfg, ensure_ascii=False))

        for i in (1, 2):
            self.home.file_and_approve(title=f"item {i}", body=f"Acceptance: item {i}.")
        self.one_round(0)

        self.change("limits", per_attempt_usd=0.5)
        self.home.file_and_approve(title="item 3", body="Acceptance: item 3.")
        self.one_round(3)
        self.change("limits", per_attempt_usd=5.0)
        self.do("resume", "3")

        self.home.file_and_approve(title="item 4", body="Acceptance: item 4.")
        self.one_round(3)
        self.do("answer", str(self.home.inbox()[0]["number"]), "Your call")
        self.one_round(0)

        later = self.home.gh.create_issue("item 5", "Acceptance: item 5.", blocked_by=(6,))
        first = self.home.gh.create_issue("item 6", "Acceptance: item 6.")
        self.do("approve", str(later), str(first))
        self.one_round(0)

        self.home.set_picking(enabled=True)
        self.one_round(0)
        self.do("accept", str(self.home.inbox()[0]["number"]))
        self.one_round(0)

        self.compare("replay_golden.json", TOGETHER)

    def test_one_at_a_time_with_a_program_held_back_is_as_before(self):
        self.home.setup({1: impl_writes({"sia/one.py": "X = 1\n"}), 2: FAILS,
                         3: impl_writes({"sia/three.py": "X = 3\n"}, ask="Which name?")},
                        parallel=None, decision=test_picking.CLI)
        self.change("agent", slots=[{"implementer": "fake", "reviewer": "fake-codex"}])
        self.hold_back("fake")
        for i in (1, 2, 3):
            self.home.file_and_approve(title=f"item {i}", body=f"Acceptance: item {i}.")
        self.one_round(3)
        self.do("answer", "1", "Your call")
        self.do("resume")
        self.compare("replay_one_at_a_time.json")

    def test_changes_while_it_is_serving_are_taken_up_as_before(self):
        costly = impl_writes({"sia/one.py": "X = 1\n"})
        costly["turns"][0]["cost"] = 0.6
        self.home.setup({1: costly, 2: impl_writes({"sia/two.py": "X = 2\n"})}, parallel=2,
                        limits_={"per_attempt_usd": 0.5, "per_attempt_minutes": 10}, decision=test_picking.CLI)
        self.change("agent", slots=[{"implementer": "fake-codex", "reviewer": "fake-codex"},
                                    {"implementer": "fake", "reviewer": "fake"}])
        self.hold_back("fake-codex")
        self.home.file_and_approve(title="item 1", body="Acceptance: item 1.")
        p = self.home.background("serve")
        self.addCleanup(lambda: (p.poll() is None and p.kill(), p.communicate()))

        def until(kind: str, count: int) -> None:
            self.home.wait_for(lambda: len(self.home.events(kind)) >= count, 120)
        until("idle_waiting", 1)
        self.change("limits", per_attempt_usd=5.0)
        until("config_reloaded", 1)
        self.do("resume", "1")
        until("idle_waiting", 2)
        f = self.home.kernel / "config.json"
        f.write_text(json.dumps({**json.loads(f.read_text()), "parallel_attempts": 3}, ensure_ascii=False))
        until("config_reloaded", 2)
        self.home.file_and_approve(title="item 2", body="Acceptance: item 2.")
        until("idle_waiting", 3)
        self.do("stop")
        out, err = p.communicate(timeout=60)
        self.assertNotIn("Traceback", out + err)
        self.compare("replay_while_serving.json")

    def hold_back(self, program: str) -> None:
        """This program has just reported its plan usage used up."""
        f = self.home.kernel / "state" / "programs.json"
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(json.dumps({program: {"until": time.time() + 3600, "attempt": "a-0000"}}))

    def compare(self, name: str, together: tuple = ()) -> None:
        seen, golden = self.seen(together), FIXTURES / name
        if os.environ.get("SIA_RECORD_REPLAY"):
            golden.write_text(one_per_line(seen))
        self.maxDiff = None
        self.assertEqual(seen, json.loads(golden.read_text()))

    def seen(self, together: tuple) -> dict:
        """What is compared. Which of two Runs working at once writes its records first is not fixed, so dispatch records and each Run's records are listed apart."""
        by_run: dict[str, list] = {}
        dispatch = []
        for e in self.home.events():
            line = [e["event"], {f: e[f] for f in FIELDS if f in e}]
            run = e.get("attempt")
            if run in {f"a-{n:04d}" for n in together}:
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
                          "slot": None if a["number"] in together else a.get("slot")} for a in attempts],
                "together": sorted(a["slot"] for a in attempts if a["number"] in together),
                "state_keys": sorted({f for a in attempts for f in a}),
                "state_files": sorted(p.name for p in (self.home.kernel / "state").iterdir()
                                      if p.suffix == ".json")}


if __name__ == "__main__":
    unittest.main()
