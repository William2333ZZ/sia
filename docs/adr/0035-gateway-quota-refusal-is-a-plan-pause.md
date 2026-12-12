# ADR-0035: The model gateway's quota refusal is a plan pause, timed only by headers and named fields

Status: proposed (2026-12-12). Code: `kernel/agents.py` (`refusal_until`, `Gateway._heard`, `Gateway.cut`),
`kernel/sandbox_run.py` (`run`: which ending wins, the `gateway_refused` event), `kernel/calls.py`,
`kernel/step.py` (`ending_after_call`: the pause). Tests: `tests/test_gateway_quota.py`. Order #715.
Builds on ADR-0021 (the quota gate) and ADR-0030 (the OpenCode gateway).

## Context

On 2026-12-11 (13:39 to 14:19, Linux) the model gateway behind OpenCode answered every request with HTTP 429 and
a body saying the quota was used up. OpenCode does not give up on a 429: it retried for 40 minutes and printed
nothing. The Kernel then ended the call on the per-call timeout, failed the Run and took its approval away.
Claude Code and Codex already end a call this way as a plan pause (`program_exhausted`); the OpenCode path knew
only its own token caps. Four SIA candidates were rejected on how they read the reset time out of the refusal.

## Decision

1. **What counts.** Only the upstream's HTTP status 429, as the Kernel's gateway relays it. Three of them with no
   success (2xx) between, the first and the last at least 10 seconds apart, read as the quota used up. A success
   starts the count again; other failures (4xx, 5xx, a failed connection) neither count nor start it again. The
   gateway's own 429 for its token caps is not an upstream refusal. Body text never triggers a pause.
2. **What happens.** The gateway ends the call at once (`cut`; OpenCode would only retry). The call ends as
   `quota` and goes through the existing plan pause: `gates.mark_exhausted` and `runs.Paused.for_plan(program,
   until, reason)`. The Run is not failed, keeps its approval, and the dispatcher carries it on after `until`.
   If the Run's own time limit has run out by then, the call ends as `time_limit` as before: the time limit wins.
3. **When to try again.** The first of these that names a time:
   - a `Retry-After` header: whole seconds (RFC 9110 delta-seconds; `0` is now) or an HTTP-date with its zone,
     after now. A non-negative non-integer such as `1.5` is not RFC but plainly means very soon, so it reads as now.
     Now becomes the one-minute minimum. A negative number, words or a date already past is no header;
   - a `retry-after-ms` header (milliseconds);
   - named fields of the body, parsed as JSON (UTF-8 only, at most 64 KB, eight levels deep), the earliest time
     after now if several;
   - otherwise 10 minutes (`REFUSAL_FALLBACK_SECONDS`). The gateway passes OpenCode only `Content-Type`, so
     OpenCode backs off without seeing any `Retry-After`, and a per-minute rate limit can outlast the ten-second
     span. An hour would idle all OpenCode work for a passing limit; a quota that is really used up pauses again
     after ten minutes, at the cost of three requests.
4. **The named fields.** A key, compared without case, `_` and `-`, is one of `retry_after`, `retry_in`,
   `resets_in`, `reset_after` (a time from now) or `resets_at`, `reset_at`, `reset_time` (a point in time), each
   optionally ending in `s`, `sec`, `seconds` or in `ms`, `millis`, `milliseconds` (then the number is in
   milliseconds). The value is a positive number, a string of digits, or an ISO 8601 time with a zone (`Z`,
   `+08:00`, `+0800`). A point-in-time number past 1e11 without a unit is epoch milliseconds. An ISO time without a
   zone, a time already past, `true`, NaN and any other key (`retry_count`, `message`) are ignored.
5. **The clamp.** Any one pause is `min(max(t, now + 60), now + 86400)`: at least a minute, at most a day. A wait
   still in force after a day pauses again; the probe costs three requests.
6. **Records.** The refusal's body stays in memory, is read for the time only, and is never written. Its headers
   are never written. The `gateway_refused` event holds `http_status` 429, `count` and `until` only; the Run's
   reason says "模型网关连着 N 次回 HTTP 429，额度用完了" and the reset time. If the gateway's own token cap was
   reached first, the cap stays the reason.

## Consequences

- Free text is never scanned for dates or numbers, so model output echoed into an error message cannot set the
  pause. A gateway that states its reset time only in prose gets the ten-minute fallback, and pauses again.
- What OpenCode itself prints still lands in its process record, as before this ADR; the Kernel adds nothing from
  the refusal to it.
- Claude Code and Codex, which run without the gateway, are unchanged.
