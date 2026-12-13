# Codex measurements (Order #95)

Environment: macOS 26.6.2, the Codex CLI 0.171.0-alpha.13.2 that ships with the ChatGPT app. Date 2026-12-09.

## Already measured

- **Starting Codex in the Kernel's sandbox (no extra rules).** Refuses to start: "failed to load configuration: Failed to
  synchronize managed preferences".
- **Allowing only `cfprefsd.daemon`.** Still refuses to start.
- **Allowing `cfprefsd.agent` and `cfprefsd.daemon`, forbidding preference writes, reading only `com.openai.codex` and the
  global domain.** Starts (`thread.started` appears). In the sandbox, `defaults read com.apple.dock` / `com.apple.finder`
  reads nothing, and `defaults write` cannot write.
- **Nesting `sandbox-exec` / `codex sandbox macos` inside the Kernel's sandbox.** `sandbox_apply: Operation not permitted`.
  So Codex's own sandbox must be turned off (`-s danger-full-access`), and the Kernel's sandbox covers it.
- **The start arguments fixed in the Kernel (both new session and `resume <session id>`).** Codex accepts both: a wrong
  argument reports `unexpected argument`, while the Kernel's arguments got as far as looking up the record by session id.
- **Real login.** The server judged the user's own `~/.codex` login as "refresh token revoked" (401 token_revoked), the same
  inside and outside the sandbox. So SIA uses a dedicated login instead (ADR-0017).

## Real acceptance: the standard self-change task, once for each cross pairing (2026-12-09)

- Premise: the user made the dedicated SIA login `/Users/hhdz/SIA/sia-home/codex-login`.
- Both used test homes, with a fake GitHub and a fake decision maker. `codex-login` in each test home is a link to the
  dedicated login above.
- The task: create `sia/hello_codex.py`; `python3 -m sia.hello_codex` prints only the one line `SIA-HELLO-CODEX`; change no
  other file.
- The two ran at the same time in two test homes, sharing the same dedicated login.

- **Codex writes (gpt-6.2-sol), Claude reviews (opus).** Success: the self-change check passed and version 2 was swapped
  in. Time: 4.4 minutes. Claude spending: $0.70 (all reviewer). Codex calls: 4, all finished, 20-46 seconds each. Codex
  usage per call (input / output tokens): 135k-202k / 900-1,300.
- **Claude writes (sonnet), Codex reviews (gpt-6.2-astra).** Success: the self-change check passed and version 2 was swapped
  in. Time: 6.9 minutes. Claude spending: $0.27 (all implementer). Codex calls: 7, all finished, 19-61 seconds each. Codex
  usage per call (input / output tokens): 140k-224k / 1,000-1,600.

Observations:
- In both, the candidate version did the task again with the same pair of programs for the self-change check, so each
  pairing went through "write -> review" twice in full.
- The input of each Codex call was around 140k tokens, over 90% of it cache hits. Most of it is the Kernel's notes, the
  skill descriptions and the repository's content.
- "A refreshed login written as a new file" did not happen (`codex_login_refreshed` 0 times). Codex updated the dedicated
  login's auth.json in place through the link. The user's own `~/.codex/auth.json` was never touched (its modified time is
  still 2 December).
- In both, the review verdict went into the records as the reviewer's report, word for word. After a pass, the Workflow
  wrote the change note as usual. With Codex as the reviewer, the verdict format was the same as Claude's; the orchestration
  protocol did not change for it.
- The first trial run (not in the table) failed because I changed ADR-0017 while it ran. That is a protected Kernel file,
  and the Kernel compares against the copy from the start, so it judged that "the candidate changed a Kernel file". Not a
  Codex problem; it shows this line of defence works as it should.

The acceptance script is not in the repository (it makes test homes and calls real agents). Its steps are the config above
plus one approved Order, then `sia serve`.
