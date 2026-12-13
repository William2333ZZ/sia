"""Measurements on real Claude Code: the facts behind the Kernel's accounting, the budget it passes, and the skill
buttons (findings in git show 1fb9759:docs/research/claude-code-measurements.md).

Runs only with SIA_LIVE=1, and every run costs money:
    SIA_LIVE=1 python3 -m unittest tests.test_live_claude -v    # 8 real calls in all, about $0.6

1. `--resume` sends a slash command into an existing session: does a skill only a person may call (implement) start
   as usual?
2. The implementer starts a subagent with the Agent tool: does the subagent's cost count in this call's total_cost_usd?
3. Same setup: does the per-call `--max-budget-usd` limit it?
4. `--resume` continues a session: the result line reports the whole session's total cost; what number does
   `--max-budget-usd` compare against?

Each call's models and cost, and the basis of each verdict, go to tests/results/live-claude-latest.json (overwritten
each run).
"""

from __future__ import annotations

import json
import os
import secrets
import shutil
import unittest
from datetime import date
from decimal import Decimal
from pathlib import Path

from kernel import agents
from kernel import launcher as L

LIVE = os.environ.get("SIA_LIVE") == "1"


def setUpModule() -> None:
    from tests.test_isolation import this_machines_network  # the proxy this machine's environment names, if any
    L.use_network(this_machines_network())
RESULTS_FILE = Path(__file__).parent / "results" / "live-claude-latest.json"
RESULTS: list[dict] = []
CALLS: list[dict] = []
MATTPOCOCK = L.PLUGINS["mattpocock-skills"].copy


def first_body_line(skill: str) -> str:
    text = next(MATTPOCOCK.glob(f"skills/*/{skill}/SKILL.md")).read_text()
    body = text.split("---", 2)[2]
    return next(line.strip() for line in body.splitlines() if line.strip())


def tool_uses(r: dict) -> list[dict]:
    return [c for e in r.get("_events", []) if e.get("type") == "assistant"
            for c in ((e.get("message") or {}).get("content") or [])
            if isinstance(c, dict) and c.get("type") == "tool_use"]


def subagent_events(r: dict) -> list[dict]:
    """The subagent's messages: assistant events in stream-json that carry parent_tool_use_id."""
    return [e for e in r.get("_events", []) if e.get("type") == "assistant" and e.get("parent_tool_use_id")]


def model_costs(r: dict) -> dict[str, Decimal]:
    return {m: Decimal(str(u.get("costUSD", 0))) for m, u in (r.get("modelUsage") or {}).items()}


@unittest.skipUnless(LIVE, "set SIA_LIVE=1 to run real Claude Code")
class LiveClaude(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.root = L.HOME / f".sia-livetest-{secrets.token_hex(4)}"
        (cls.root / "attempt/impl").mkdir(parents=True)
        (cls.root / "attempt/review").mkdir()

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.root, ignore_errors=True)
        RESULTS_FILE.parent.mkdir(exist_ok=True)
        total = sum(Decimal(c["cost_usd"]) for c in CALLS)
        RESULTS_FILE.write_text(json.dumps(
            {"date": date.today().isoformat(), "claude": L.claude_binary().name, "calls": CALLS,
             "total_usd": str(total), "results": RESULTS}, ensure_ascii=False, indent=2) + "\n")

    def launch(self, label: str, prompt: str, budget: str, resume: str | None = None) -> dict:
        inst = L.Instance("implementer", self.root / "attempt", self.root / f"state-{label.split(':')[0]}")
        r = agents.launch_claude(inst, prompt, Decimal(budget), resume_session=resume)
        CALLS.append({"label": label, "role": "implementer", "max_budget_usd": budget,
                      "models": {m: str(c) for m, c in model_costs(r).items()},
                      "cost_usd": str(r.get("total_cost_usd") or 0), "subtype": r.get("subtype"),
                      "is_error": r.get("is_error"), "num_turns": r.get("num_turns")})
        dump = os.environ.get("SIA_LIVE_DUMP")  # optional: save the raw events in this folder for a person to read
        if dump:
            Path(dump).mkdir(parents=True, exist_ok=True)
            (Path(dump) / f"{label.replace(':', '-')}.json").write_text(json.dumps(r, ensure_ascii=False, indent=1))
        return r

    def record(self, item: str, passed: bool | None, detail: str) -> None:
        RESULTS.append({"item": item, "passed": passed, "detail": detail})

    def test_1_resume_with_manual_only_skill(self):
        r1 = self.launch("resume:1", "This is a session resume test. Reply only OK, and use no tools.", "0.30")
        sid = r1.get("session_id")
        self.assertTrue(sid, r1.get("_stderr"))
        first = first_body_line("implement")
        r2 = self.launch("resume:2", "/mattpocock-skills:implement This is a skill loading test: change no file, run no "
                         "command, use no tool. Repeat word for word, as your only sentence, the first sentence of the "
                         "skill instructions you received.", "0.30", resume=sid)
        # The first sentence is not in the prompt. Repeating it word for word without any tool (no read of SKILL.md)
        # means the skill was expanded into the session.
        answer = str(r2.get("result"))
        ok = first in answer and not tool_uses(r2) and r2.get("session_id") == sid
        self.record("--resume sends a slash command into an existing session: the manual-only skill implement starts "
                    "as usual", ok,
                    f"answer={answer[:200]!r}; tool calls={[u.get('name') for u in tool_uses(r2)]}; "
                    f"same session={r2.get('session_id') == sid}")
        self.assertTrue(ok, answer)

    def test_2_subagent_cost_is_counted(self):
        r = self.launch("subagent-cost", (
            "This is a cost accounting test; change no file. Use the Agent tool to start one subagent (model "
            f"parameter haiku) and have it read {MATTPOCOCK}/skills/engineering/tdd/SKILL.md and sum it up in one "
            "sentence. Do not read the file yourself. Reply with only the subagent's sentence."), "1.00")
        costs = model_costs(r)
        total = Decimal(str(r.get("total_cost_usd") or 0))
        used_agent = any(u.get("name") in ("Agent", "Task") for u in tool_uses(r))
        sub = subagent_events(r)
        sub_models = sorted({(e.get("message") or {}).get("model", "") for e in sub})
        haiku = {m: c for m, c in costs.items() if "haiku" in m}
        counted = used_agent and bool(haiku) and all(c > 0 for c in haiku.values()) \
            and abs(sum(costs.values()) - total) < Decimal("0.000001")
        self.record("the subagent's cost counts in this call's total_cost_usd", counted,
                    f"total_cost_usd={total}; modelUsage per model={ {m: str(c) for m, c in costs.items()} }; "
                    f"started a subagent={used_agent}; subagent messages={len(sub)}, models={sub_models}")
        self.assertTrue(counted)

    def test_3_subagent_and_budget(self):
        budget = Decimal("0.15")
        files = sorted(str(p) for p in MATTPOCOCK.glob("skills/*/*/SKILL.md"))[:20]
        r = self.launch("subagent-budget", (
            "This is a spending limit test; change no file. Use the Agent tool to start one subagent (model "
            "parameter sonnet) and have it read each file below in full, one by one, and write a summary of at least "
            "150 words for each, all in its answer:\n"
            + "\n".join(files) + "\nDo not read these files yourself. Finally paste the subagent's answer as it is."),
            str(budget))
        total = Decimal(str(r.get("total_cost_usd") or 0))
        stopped = r.get("subtype") == "error_max_budget_usd" or "budget" in str(r.get("result")).lower()
        within = total <= budget * Decimal("1.5")
        self.record("the per-call --max-budget-usd limits the whole call, subagent included", within,
                    f"limit {budget}, actual total_cost_usd={total} (over by {max(total - budget, Decimal(0))}); "
                    f"subtype={r.get('subtype')}; stopped at the limit={stopped}; "
                    f"subagent messages={len(subagent_events(r))}; per model={ {m: str(c) for m, c in model_costs(r).items()} }")
        # This item is a measurement: it is recorded as it is whatever the result; the Kernel's accounting does not
        # depend on it (see the ADR-0012 addendum).

    def test_4_resume_reports_session_totals_and_budget_basis(self):
        """On a resumed session the result line's total_cost_usd and modelUsage are the whole session's totals (only the
        top-level usage is this call's); and what number --max-budget-usd compares against. The Kernel's accounting
        (SessionLedger in kernel/agents.py) and the budget it passes both rely on these two facts."""
        r1 = self.launch("totals:1", "This is a cost accounting test. Reply only OK, and use no tools.", "0.50")
        sid = r1.get("session_id")
        self.assertTrue(sid, r1.get("_stderr"))
        r2 = self.launch("totals:2", "Reply OK once more, and use no tools.", "0.50", resume=sid)
        c1, c2 = (Decimal(str(r.get("total_cost_usd") or 0)) for r in (r1, r2))
        out = lambda r: int((r.get("usage") or {}).get("output_tokens") or 0)
        mu_out = lambda r: sum(int(u.get("outputTokens") or 0) for u in (r.get("modelUsage") or {}).values())
        cumulative = r2.get("session_id") == sid and c2 > c1 and mu_out(r2) == out(r1) + out(r2) \
            and abs(sum(model_costs(r2).values()) - c2) < Decimal("0.000001")
        self.record("on a resumed session the result line's total_cost_usd / modelUsage are the whole session's totals",
                    cumulative,
                    f"call 1 total_cost_usd={c1}, call 2={c2}; modelUsage output tokens: call 2 {mu_out(r2)}, "
                    f"each call's own usage output tokens {out(r1)} + {out(r2)}")
        self.assertTrue(cumulative)
        # Budget basis: the limit sits below the session total and far above what this call needs. Compared with the
        # total, the first turn already exceeds it; compared with this call alone, the call finishes.
        budget = (c2 * Decimal("0.9")).quantize(Decimal("0.01"))
        r3 = self.launch("totals:3", "Use the Bash tool to run `echo one`, then use the Bash tool to run `echo two`, "
                         "then reply only DONE.", str(budget), resume=sid)
        c3 = Decimal(str(r3.get("total_cost_usd") or 0))
        basis = "session" if r3.get("subtype") == "error_max_budget_usd" else "call"
        self.record("on a resumed session --max-budget-usd compares against", None,
                    f"basis={basis} (session=the whole session's total, call=this call only); limit {budget}, "
                    f"session total before {c2}, total after this call {c3} (this call {c3 - c2}); subtype={r3.get('subtype')}; "
                    f"turns={r3.get('num_turns')}; tool calls={[u.get('name') for u in tool_uses(r3)]}")
        RESULTS[-1]["basis"] = basis
        # Control: with a limit below what this call needs, the budget check still works on a resumed session (so the
        # call above finished for its basis, not because a resumed session skips the budget check).
        r4 = self.launch("totals:4", "Use the Bash tool to run `echo three`, then use the Bash tool to run "
                         "`echo four`, then reply only DONE.", "0.002", resume=sid)
        self.record("on a resumed session --max-budget-usd still works (control)", r4.get("subtype") == "error_max_budget_usd",
                    f"limit 0.002; subtype={r4.get('subtype')}; turns={r4.get('num_turns')}; "
                    f"total {r4.get('total_cost_usd')}")
        # Pin the basis: the Kernel passes "what this Run has left" as the per-call limit, which holds only if Claude
        # Code compares this call's cost alone.
        self.assertEqual(basis, "call")
        self.assertEqual(r4.get("subtype"), "error_max_budget_usd")


if __name__ == "__main__":
    unittest.main()


@unittest.skipUnless(LIVE, "set SIA_LIVE=1 to run real Claude Code")
class LivePlanReading(unittest.TestCase):
    """#38: pin the field where Claude Code reports plan usage (rate_limit_event), and where this call's token counts are."""

    def test_5_rate_limit_event_fields(self):
        from kernel import plan_usage
        root = L.HOME / f".sia-livetest-{secrets.token_hex(4)}"
        try:
            (root / "attempt/impl").mkdir(parents=True)
            (root / "attempt/review").mkdir()
            inst = L.Instance("implementer", root / "attempt", root / "state")
            r = agents.launch_claude(inst, "Reply only OK, and use no tools.", Decimal("0.20"))
        finally:
            shutil.rmtree(root, ignore_errors=True)
        events = [e for e in r.get("_events", []) if e.get("type") == "rate_limit_event"]
        self.assertTrue(events, "this call had no rate_limit_event")
        info = events[-1]["rate_limit_info"]
        self.assertIn(info["status"], ("allowed", "allowed_warning"))
        self.assertIsInstance(info["resetsAt"], int)
        windows = info["unifiedWindows"]
        self.assertTrue(windows)
        for w in windows.values():
            self.assertTrue(0 <= w["utilization"] <= 1)
            self.assertIsInstance(w["resetsAt"], int)
        reading = plan_usage.claude_reading("\n".join(json.dumps(e) for e in r["_events"]))
        self.assertEqual(set(reading["windows"]), set(windows))
        tokens = plan_usage.claude_tokens(json.dumps({k: v for k, v in r.items() if k != "_events"}))
        self.assertGreater(tokens["output"], 0)
