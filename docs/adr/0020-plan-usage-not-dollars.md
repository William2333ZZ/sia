# Usage is counted and limited by subscription plan, and not reported to the user in dollars

Locked Order #38. The user's own request: "sia 统计的应该是 coding plan 的进度和用量，不是说价格。" ("What sia counts should
be the coding plan's progress and usage, not price."). SIA's instances run on the user's subscription plan. The dollar
figure Claude Code reports is only a conversion at public prices; the user does not pay by it.

## Decision

- **Readings** (`kernel/plan_usage.py`; the fields are in `docs/research/plan-usage-measurements.md`):
  - After each call, the Kernel reads the plan usage reading in each of the two programs' own terms (what percent of
    each window is used, when it resets, whether it can still be used) and this call's token counts.
  - Token counts are split into "input / cache read / cache write / output / reasoning"; Codex's cache reads are
    recorded separately.
  - The call record stores the latest reading from before the call and this call's reading. The Kernel store's
    `kernel/state/plan.json` stores the latest reading for each of the two.
- **Where people read it, only plan usage is shown:**
  - reports, `sia status` and summaries say "how many calls, time taken, tokens, the plan window from what to what,
    when it resets";
  - `sia status` has one more line: how much of each of the two plans is used now;
  - dollar figures are still recorded in internal records (Run state, events) for reference, and do not appear in
    reports.
- **Limits are set by plan**: before, it stopped at a window percent (`stop_at_percent`) and on how much one Run raised plan usage (`per_attempt_points`).
  ADR-0021 replaces both: plan readings are only shown to people and take part in no decision; the per-Run limit is
  now a call count per program (`plan_limits.<program>.per_attempt_calls`).
- **Plan usage used up** (Claude Code's `status` is not allowed, Codex's `rate_limit_reached_type` is not empty, or
  an error says plan usage is used up): stop and wait for the reset; this is not a failure. If the reading has a
  reset time, wait until then; if not, try again in fifteen minutes (ADR-0021's second gate).
- **Dollar limit**: `per_attempt_usd` stays as a backstop and is still required; `total_usd` is removed (ADR-0021).

## Considered Options

- **Drop the dollar limits and keep only plan limits:** when no reading is available (a new version changed its
  format, a call was killed part way), there would be no limit at all. Not adopted; the dollar limit stays as a
  backstop, to be discussed again once plan readings are stable.
- **Compute "how much one Run raised it" as the difference between the readings before and after the call:** the
  reading covers the whole account, so with several Runs at once, each one counts the others' usage too; it can only
  count too much, never too little. This "better to count too much" measure is adopted, with the default widened to
  20 percentage points. Finer numbers are not available, because neither of the two reports plan usage per session.
- **Finish as a failure at the limit:** plan usage resets, and the work itself is not wrong. Not adopted; it stops as
  "waiting for the reset" and carries on by itself when the time comes.

## Consequences

- This decision record and the measurement record belong to the Kernel, and are registered in `KERNEL_VISIBLE` in
  `kernel/ownership.py`.
- The read-only data given to SIA's own commands gains `progress.quota` (ADR-0015 appendix).
- Codex keeps 2 slots. Now that counting and limits by plan exist, whether to add slots is for the decision maker to
  decide.
