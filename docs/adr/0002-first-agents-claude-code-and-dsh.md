# The seed's agent is Claude Code; dsh is a spare part proven to work

In the seed, both the implementer and the reviewer are Claude Code (ADR-0001). dsh was tested and can work
unattended. How to call it and what we learned about isolating it are kept as a spare part: when SIA grows the
ability to "connect a second kind of agent" on its own, it can use them directly. Codex is not installed on this
machine (ADR-0005).

## Revision history

- 2026-12-09 First version: the first version connects two kinds, Claude Code and dsh; Codex comes later.
- 2026-12-09 Revised: by the user's decision, the seed uses only Claude Code (see ADR-0001's revision history), and
  dsh is moved down from "the first version's second kind of agent" to a spare part. The test results below stay
  as they were.

## Tests (2026-12-09)

Each of the two did the same task unattended in an empty directory: write `fizz.py` and `test_fizz.py`, run the
tests, and reply only PASS or FAIL.

- dsh: `dsh --profile headless --permission-mode workspace-write --approval-policy never "<task>"`, exit code 0,
  replied PASS, about 4 seconds. Its thinking goes to stderr and its final answer goes to stdout. `--json` outputs a
  machine-readable event stream (with token usage, without cost in money), and `--session-id` can resume a
  session.
- Claude Code: `claude -p "<task>" --permission-mode acceptEdits --allowedTools "Bash(python3:*)" Write Edit Read`,
  exit code 0, replied PASS, about 10 seconds. `--output-format json` reports the cost in money of each call, and
  `--max-budget-usd` can cap the spend of a single call.
- For both, the recorder ran the generated tests again separately to check them, and they passed.

Still not verified: long multi-step tasks, behaviour on failure or timeout, and stability across many runs. These
three are acceptance conditions in the seed spec (#1), verified only for Claude Code.
