"""Cost bookkeeping (locked Order #35), fake agents only, no cost.

When Claude Code resumes a session with `--resume`, total_cost_usd in the result line is the whole session's running
total up to that call (pinned by measurement in tests/test_live_claude.py item 4). The Kernel records each call's own
cost: the difference from the same session's previous total. The fake agent reports running totals like the real one,
so this can be tested here.

Rerun with one command: python3 -m unittest tests.test_cost_accounting -v
"""

from __future__ import annotations

import json
import sys
import unittest
from decimal import Decimal
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

from kernel import agents  # noqa: E402
from kernel.records import OLD_COST_NOTE, attempt_text  # noqa: E402
from tests.test_orchestration import NOTE, Home, implementer_ok  # noqa: E402

IMPL_COST, REVIEW_COST = Decimal("0.25"), Decimal("0.5")


def costed(script: dict, cost: Decimal) -> dict:
    return {"turns": [{**t, "cost": float(cost)} for t in script["turns"]]}


def implementer_resumed_three_times() -> dict:
    """Implementer: asks first (new session); the answer goes back to the same session, then implement, hand to review, wrap up: 4 calls in one session."""
    impl = implementer_ok(extra_first=[{"ask": "hello: should it support Chinese?", "result": {"skill": "implement"}}])
    impl["turns"] = impl["turns"][:1] + impl["turns"][2:]
    return costed(impl, IMPL_COST)


REVIEWER = costed({"turns": [{"result": {"verdict": "pass", "report": "good"}, "write_files": NOTE},
                             {"result": {"done": True}}]}, REVIEW_COST)


class Case(unittest.TestCase):
    def setUp(self) -> None:
        self.home = Home()
        self.addCleanup(self.home.cleanup)

    def run_item(self, per_attempt_usd: float = 5.0) -> dict:
        self.home.config(implementer=implementer_resumed_three_times(), reviewer=REVIEWER)
        cfg = json.loads((self.home.kernel / "config.json").read_text())
        cfg["limits"]["per_attempt_usd"] = per_attempt_usd
        (self.home.kernel / "config.json").write_text(json.dumps(cfg, ensure_ascii=False))
        self.home.file_and_approve()
        self.home.sia("serve", "--until-idle")
        return self.home.attempts()[0]


class ResumedSessionsAreChargedOnce(Case):
    def test_attempt_cost_is_the_sum_of_each_sessions_last_total(self):
        a = self.run_item()
        work = [c for c in a["calls"] if c["role"] == "implementer"][:4]
        self.assertEqual(len({c["session"] for c in work}), 1)  # one session: opened once, resumed three times
        resumed = [c for c in self.home.calls() if c["role"] == "implementer" and c["resumed"]]
        self.assertGreaterEqual(len(resumed), 3)
        # Each call records its own cost; the result line reports the session's running total.
        self.assertEqual([Decimal(c["cost_usd"]) for c in work], [IMPL_COST] * 4)
        self.assertEqual([Decimal(c["session_total_usd"]) for c in work],
                         [IMPL_COST * n for n in range(1, 5)])
        last_totals = {}
        for c in a["calls"]:
            last_totals[c["session"]] = Decimal(c["session_total_usd"])
        self.assertEqual(Decimal(a["spent_usd"]), sum(last_totals.values()))
        self.assertEqual(Decimal(a["spent_usd"]), sum(Decimal(c["cost_usd"]) for c in a["calls"]))
        self.assertFalse(self.home.events("call_cost_uncertain"))
        # The report shows each call's own cost, not the session total; the new method adds no "old method" note.
        text = attempt_text(a)
        # Dollar figures stay in the internal record for reference; the report for people speaks of plan usage (#38).
        self.assertNotIn("$", text)
        self.assertIn("1. Implement: done, took", text)
        self.assertNotIn(OLD_COST_NOTE, text)
        # This version's cost in the version list is the new method's figure too.
        installed = self.home.events("version_installed")
        self.assertEqual(Decimal(installed[0]["cost_usd"]), Decimal(a["spent_usd"]))

    def test_limit_uses_per_call_cost(self):
        # 4 calls in one session at $0.25 each: the new method has spent only $1.00 by call 4; the old method would record 0.25+0.5+0.75+1.0 = $2.50.
        # With a $1.60 limit, the old method stops before call 4; the new one finishes the Order (the per-call limit is passed as what is left, too).
        a = self.run_item(per_attempt_usd=1.6)
        work = [i for i, c in enumerate(a["calls"]) if c["role"] == "implementer"]
        self.assertGreaterEqual(len(work), 4)
        fourth = a["calls"][work[3]]
        before = sum(Decimal(c["cost_usd"]) for c in a["calls"][:work[3]])
        self.assertEqual(before, IMPL_COST * 3 + REVIEW_COST)  # the old method would be at $2.00 here, over the limit
        self.assertEqual(Decimal(fourth["max_budget_usd"]), Decimal("1.6") - before)
        work = [a["calls"][i] for i in work]
        passed = [c for c in self.home.calls() if c["role"] == "implementer"]
        self.assertEqual(passed[3]["max_budget_usd"], work[3]["max_budget_usd"])


class LedgerWhenUnsure(unittest.TestCase):
    """When unsure, record too much rather than too little, and say why."""

    def outcome(self, total, sid="s1"):
        return agents.CallOutcome(True, None if total is None else Decimal(total), "", sid)

    def test_new_session_then_resumes(self):
        led = agents.SessionLedger({})
        self.assertEqual(led.charge(self.outcome("0.10"), None), agents.Charge(Decimal("0.10")))
        self.assertEqual(led.charge(self.outcome("0.25"), "s1"), agents.Charge(Decimal("0.15")))
        self.assertEqual(led.totals, {"s1": "0.25"})

    def test_unknown_previous_total_charges_the_whole_total(self):
        # A Run written by an old Kernel has no ledger: resuming its session, the earlier total is unknown.
        c = agents.SessionLedger({}).charge(self.outcome("0.40"), "s1")
        self.assertEqual(c.cost_usd, Decimal("0.40"))
        self.assertIn("may be over-counted", c.note)

    def test_total_going_down_charges_the_whole_total(self):
        c = agents.SessionLedger({"s1": "0.50"}).charge(self.outcome("0.20"), "s1")
        self.assertEqual(c.cost_usd, Decimal("0.20"))
        self.assertIn("smaller", c.note)

    def test_resume_that_opens_a_new_session(self):
        led = agents.SessionLedger({"s1": "0.50"})
        c = led.charge(self.outcome("0.07", sid="s2"), "s1")
        self.assertEqual(c.cost_usd, Decimal("0.07"))
        self.assertIn("new session", c.note)
        self.assertEqual(led.totals, {"s1": "0.50", "s2": "0.07"})

    def test_missing_result_line_is_made_up_on_the_next_resume(self):
        led = agents.SessionLedger({"s1": "0.10"})
        c = led.charge(self.outcome(None), "s1")  # stopped: no result line
        self.assertEqual(c.cost_usd, Decimal("0"))
        self.assertIn("makes it up", c.note)
        self.assertEqual(led.charge(self.outcome("0.45"), "s1").cost_usd, Decimal("0.35"))

    def test_missing_result_line_without_a_session(self):
        c = agents.SessionLedger({}).charge(self.outcome(None, sid=""), None)
        self.assertEqual(c.cost_usd, Decimal("0"))
        self.assertIn("under-counted", c.note)

    def test_init_event_gives_the_session_when_there_is_no_result(self):
        out = agents.parse_claude_json(json.dumps({"type": "system", "subtype": "init", "session_id": "abc"}), 1)
        self.assertIsNone(out.session_total_usd)
        self.assertEqual(out.session_id, "abc")


class OldHomesKeepWorking(Case):
    """Runs written by an old Kernel (no cost_basis / session_totals): read and used as they are, figures unchanged, the report notes they are high."""

    def make_old(self) -> dict:
        a = self.run_item()
        state = self.home.kernel / "state" / "attempts" / f"{a['id']}.json"
        old = json.loads(state.read_text())
        old.pop("cost_basis")
        old.pop("session_totals")
        for c in old["calls"]:
            for k in ("session", "session_total_usd", "cost_note"):
                c.pop(k, None)
        old["spent_usd"] = "9.99"  # the old method's figure, kept as it is
        state.write_text(json.dumps(old, ensure_ascii=False))
        return old

    def test_status_reads_old_attempts_and_says_the_cost_is_high(self):
        self.make_old()
        r = self.home.sia("status", "--all")
        self.assertEqual(r.returncode, 0, r.stderr)
        # An old home still reads; the dollar figure (high, from the old method) stays in the internal record and is no longer shown to people (#38).
        self.assertIn("## Run 1 (a-0001)", r.stdout)
        self.assertNotIn("$9.99", r.stdout)

    def test_new_attempt_after_an_old_one(self):
        self.make_old()
        self.home.file_and_approve(title="one more", body="Acceptance: x.")
        r = self.home.sia("serve", "--until-idle")
        self.assertIn(r.returncode, (0, 1), r.stdout + r.stderr)
        old, new = self.home.attempts()[:2]
        self.assertEqual(old["spent_usd"], "9.99")
        self.assertEqual(new["cost_basis"], "per_call")
        status = self.home.sia("status", "--all").stdout
        self.assertNotIn(OLD_COST_NOTE, status)  # dollars are no longer shown, so the old method's note is not needed either (#38)
        self.assertIn("## Run 2 (a-0002)", status)


if __name__ == "__main__":
    unittest.main()
