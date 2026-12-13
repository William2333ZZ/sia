# Claude Code measurements (the facts the Kernel's accounting and budget passing rest on)

How the Kernel records spending and passes the per-call limit depends on how Claude Code itself reports spending and checks
the limit. None of this is in the documentation; it can only be measured.
The conclusions are recorded here. Each one is pinned by a test that makes real calls. If Claude Code changes its behaviour
later, that test fails, instead of the Kernel quietly recording the wrong numbers.

To run again (costs money): `SIA_LIVE=1 python3 -m unittest tests.test_live_claude -v`.
The result goes to `tests/results/live-claude-latest.json` (not in version control, overwritten each time); the raw results
of the runs below are archived separately.

For each fact: the conclusion, the test that pins it, and when it was measured.

1. `--resume` sends a slash command into an existing session, and a skill that only allows manual calls starts as usual.
   **Holds.** Pinned by `test_1_resume_with_manual_only_skill`. Measured 2026-12-09, #15.
2. A subagent's spending is counted in the call's `total_cost_usd`. **Holds.** Pinned by `test_2_subagent_cost_is_counted`.
   Measured 2026-12-09, #15.
3. Subagents are bound by the per-call `--max-budget-usd`. **Does not hold**: it is checked only when a turn or a background
   task ends, so one call can go over. Pinned by `test_3_subagent_and_budget` (measures, does not assert). Measured
   2026-12-09, #15.
4. On a resumed session, the result line's `total_cost_usd` and `modelUsage` are **the totals of the whole session so far**;
   only the top-level `usage` is this call's own. **Holds.** Pinned by
   `test_4_resume_reports_session_totals_and_budget_basis`. Measured 2026-12-09, #35.
5. On a resumed session, `--max-budget-usd` is compared only with **this call's** spending, not the session total.
   **Holds.** Pinned by the same test. Measured 2026-12-09, #35.

Raw results for facts 1-3: `tests/results/live-claude-2026-12-09.json`. For facts 4 and 5:
`tests/results/live-claude-2026-12-09-ticket35.json`.

## How facts 4 and 5 were measured (Claude Code 2.1.337, claude-sonnet-5-5, 7 calls, $0.31 in all)

Four calls in the same session:

1. A new session, answering only OK: the result line's `total_cost_usd` = $0.0266.
2. Resume the session, answer OK once more: result line $0.0460. The output tokens in `modelUsage` are 8, exactly the 4 + 4
   of the two calls' own `usage`. So the result line reports the total.
3. Resume the session with the limit set to $0.04, lower than the session total of $0.046 but far above what this call
   needs; have it use Bash twice and then answer:
   - it ran 3 turns, `subtype` = `success`.
   - this call really spent $0.0087, and the session total reached $0.0547.
   - if the limit were compared with the total, it would have stopped after the first turn.
4. Control: resume the session with the limit set to $0.002, less than this call needs: it stopped after turn 1, `subtype` =
   `error_max_budget_usd`. This shows the limit check still works on a resumed session.

The first three calls were run once more to see the basis clearly first, so there are 7 calls in all.

## What the Kernel does about it (`SessionLedger` in kernel/agents.py, and the accounting in kernel/supervisor.py)

- **How much each call records:** this call's result-line total minus the previous result-line total of the same session;
  for a new session, the result line's number.
  - The Run's spending, the total spending, the call records, the reports and the versions' spending all use this number.
  - The call record also keeps the session id and the result line's total, for checking.
- **What is passed as the per-call limit:** "how much this Run has left" (the tighter of the per-Run limit and the total
  limit). Because Claude Code compares only this call's spending with it even on a resumed session (fact 5), the most this
  call can spend is exactly what is left. An overrun as in fact 3 is still recorded as it is.
- **When unsure, record more rather than less, and record a `call_cost_uncertain` event; the report says so:**
  - it is not known how much this session recorded before (a Run written by an older Kernel, no result line last time), or
    the total went down: the result line's number is recorded in full.
  - Claude Code opened a new session when asked to resume: it is recorded in full as a new session.
  - No result line (stopped, timed out): the spending is unknown and recorded as 0 for now. The session id comes from the
    init event at the start; when that session is resumed later, the difference makes it up. If it is never resumed, this
    call is under-recorded. This is the only case that can under-record.
- **Runs written by an older Kernel:** they have no `cost_basis` field, and their numbers are kept as they are.
  `sia status` writes the summary from the state on the spot, and notes that the old way of counting recorded too much.
