# Plan usage measurements (Order #38, 2026-12-09)

SIA's agents run on the user's subscription plans; the user does not pay by the dollar. This records how each of the two
vendors reports plan usage, where to read it, and what the readings look like. All of it was measured, and the tests pin
the fields (`tests/test_plan_usage.py`; the one with real calls is `LivePlanReading` in `tests/test_live_claude.py`, and needs
`SIA_LIVE=1`).

## Claude Code

- **Where:** in the output of `--output-format stream-json`, every call has a `rate_limit_event` event. Measured over all
  records of the live system: at least one per call.
- **What it looks like** (as it appears in the live records):

  ```
  {"type": "rate_limit_event", "rate_limit_info": {"status": "allowed", "resetsAt": 1797084000,
   "rateLimitType": "seven_day", "overageStatus": "rejected", "overageDisabledReason": "out_of_credits",
   "isUsingOverage": false, "unifiedWindows": {"seven_day": {"utilization": 0.61, "resetsAt": 1797084000, "status": "allowed"}}}}
  ```

- **Which windows:** this account now reports only one window, `seven_day` (the user's plan). `unifiedWindows` is a table;
  with a five-hour window there is one more entry, `five_hour`. The Kernel reads the table and does not hard-code window
  names.
- **How often the reading updates:** it is reported on every call, as the value at the moment of the call. On the live
  system it went from 0.45 to 0.61 within one day, in steps of 0.01 (one percentage point).
- **When it is used up:** `status` is no longer `allowed` (`allowed_warning` means it is close, but still usable). Calls
  report an error; for the error's wording see `agents.QUOTA_EXHAUSTED`. The Kernel recognises both.
- **This call's tokens:** `model_usage_since_last_result` on the result line, split by model and including subagents, with
  the fields `inputTokens`, `cacheReadInputTokens`, `cacheCreationInputTokens`, `outputTokens`.
  - `modelUsage` on the result line is the total of the whole session and counts twice on a resumed session, so it is not
    used.
  - `usage` on the result line covers only the last turn.
- **The reading covers the whole account:** usage outside SIA, and the usage of other Runs going on at the same time, are
  all in it.

## Codex

- **The event stream has only token counts:** `turn.completed` from `codex exec --json` carries `usage`, with no plan usage
  reading.
  - One very small call, measured:

    ```
    {"input_tokens": 16332, "cached_input_tokens": 13696, "cache_write_input_tokens": 0, "output_tokens": 5, "reasoning_output_tokens": 0}
    ```

  - `cached_input_tokens` is the part of `input_tokens` read from the cache. The Kernel records them apart: new input =
    input - cached, cache reads = cached.
- **The plan usage reading is in its own session record:** the `token_count` events in
  `CODEX_HOME/sessions/<year>/<month>/<day>/rollout-...-<session id>.jsonl`.
  - This call's event as it was (the credits entry left out):

    ```
    {"type": "event_msg", "payload": {"type": "token_count", "rate_limits": {"limit_id": "codex",
     "primary": {"used_percent": 69.0, "window_minutes": 10080, "resets_at": 1796887638}, "secondary": null,
     "plan_type": "pro", "rate_limit_reached_type": null}, "info": {...}}}
    ```

  - An agent's CODEX_HOME is in its own state folder (ADR-0017). The Kernel reads it after the call ends, before clean-up.
  - `primary` and `secondary` tell the window by `window_minutes`: 300 is five hours, 10080 is seven days. This account now
    has only the seven-day window.
  - `rate_limit_reached_type` not being empty means it is used up.
  - Older versions use `resets_in_seconds` instead of `resets_at`; the Kernel recognises both.
- **The session record also has `credits.balance`:** the Kernel neither reads nor records it.

## How it was measured

- Claude: read the process records of the live system (read only).
- Codex: in a throwaway test folder, one very small real call with SIA's dedicated Codex login (answering with one
  character), printing only `rate_limits` and `info` from the session record; the folder was deleted afterwards.
