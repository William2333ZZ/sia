# Drop the total spending limit, and use dispatch gates that close only when something goes wrong

The user's decision, in their words: "累计用量 256（上限 600）这个为什么设计上线，我觉得不需要" ("Why was this 'total
usage 256 (limit 600)' designed in as a limit? I don't think it is needed."). After reading the proposal they said
"按照你的建议来做" ("Do it as you suggest."). Later they also said "给你留用量这个不太需要" ("Keeping usage in reserve
for you is not really needed."). This is the first step toward running unattended: SIA runs by itself, and people
handle only the exceptions.

## Why the total limit goes

`total_usd` is a dollar figure converted at public prices. The user does not pay by it, so normal work hits it sooner
or later. On the evening of 2026-12-09 two things happened in the live run:

- the user had just raised the limit from 300 to 600, but a-0080, which had started earlier, was still stopped at 300;
- when it was stopped, every agent stopped on the spot, and the work in progress was thrown away.

What it blocked was "a lot of normal work", and that was never a problem. What really needs guarding against is
something that is broken and keeps running.

## Decision

Principles:

- Normal work should never hit a gate. Gates respond only to something abnormal.
- A closed gate only pauses dispatching new work. It does not interrupt Runs in progress.
- Separate per program: a Line uses one program (Claude Code, Codex). When one stops, the other carries on as usual.
- Each time a gate closes or opens again, `sia status` and the decision maker's inbox say so in plain words: which
  gate, the numbers behind it, and how to open it again. The same gate is reported only once; it is not repeated even
  when the dispatcher restarts to switch the Kernel.
- What can recover by itself does; the rest waits for one command from the decision maker.
- No dollars. Dollar figures are still recorded in internal records for reference. They take no part in decisions and
  do not appear in text people read.

Two gates (`kernel/gates.py`; the dispatcher, `kernel/parallel.py`, checks them every round):

1. **Failures in a row**.
   - It guards against: one program has gone wrong (a fault other than login, a degraded model, rules written badly),
     fails one Order after another, and wastes usage.
   - When it closes: the last N finished Runs of one program all failed (failure, including a refused candidate). N
     is the Kernel config `pause_after_failures`, default 5.
   - What does not count: Runs the decision maker abandoned, and Runs that succeeded but have no candidate to swap in.
     They neither add to the count nor break it. One success that is swapped in resets the count to zero.
   - Opening again: after the decision maker has looked at the cause, `sia unpause`; the count starts again from that
     moment.
2. **Plan limit hit**.
   - It guards against: calling again and again when plan usage is used up.
   - When it closes: a call returns that plan usage is used up or rate-limited.
   - That Run is handled as stopped (`stop_kind: "plan"`). It is not a failure, and the approval is not withdrawn.
     This program pauses dispatching new work, and Runs that would call it next also stop and wait first (a call
     would only fail at once).
   - Opening again: at the reset time in the reading, or fifteen minutes later if that is not known. The dispatcher
     resumes dispatch by itself and resumes the Runs that stopped because of it; if the limit is still hit, they stop
     and wait again.

No extra gate; these stay as they are:

- **The same Order failing again and again**: the first time an Order fails, the Kernel withdraws the approval, adds
  `sia-failed` and tells the decision maker, and does not dispatch it again by itself (`workflow_host.settle`). That is
  stricter than "twice in a row", so it does not change.
- **Each Run's own limits**:
  - the time limit, as before;
  - the dollar limit `per_attempt_usd` stays as a backstop;
  - new: a limit on calls per program, `plan_limits.<program>.per_attempt_calls`, default 80. In the live run, one
    Run made at most 36 calls.
  - All three read the current config at every check. If the decision maker raises one while SIA runs, Runs in
    progress are counted against the new value at once.
- **The stop switch and `sia rollback`** stay as before.

Removed:

- `total_usd`: an old config that has it does not raise an error. The Kernel ignores it, and `sia status` says it can
  be deleted.
- One shared budget for all Runs, with Runs reserving from it against each other: it holds down the parallel count
  when little is left.
- Stopping at a plan window percent (formerly `stop_at_percent`) and on how much one Run raised plan usage (formerly
  `per_attempt_points`): ignored if an old config has them.

Measuring and showing plan usage (ADR-0020) stays as before, only for people to read.

GitHub writes at the end of a Run (live run a-0111: after version 81 was swapped in, closing #262 failed with
`graphql: EOF`; the Order stayed open, and a person closed it by hand):

- Writes that are safe to redo are retried three times, like reads (1, 3, 6 seconds): add a label, remove a label,
  comment, close an Order.
  - Closing an Order comments first, then closes. A retry retries only the "close", and an Order already closed is
    not closed again, so no extra comment appears.
  - A comment retried on its own may at worst appear one extra time (better one extra than one missing).
  - Creating an issue and opening a PR are not retried: redoing them might create two. PRs have their own publish
    resend (ADR-0018).
- End-of-Run writes that still fail after the retries (closing an Order, adding `sia-failed`) go into the to-do list
  `kernel/state/github-todo.json`:
  - the dispatcher does them itself every round (with a parallel count of 1, before each item starts), until they
    are done;
  - `sia status` says how many are still left.
- An Order that cannot be closed still has its approval withdrawn first, as before, so finished work is not taken up
  again.

## Considered Options

- **Keep the total limit, just raise it**: normal work still hits it, and hitting it still interrupts work in
  progress. Not adopted.
- **Keep plan usage in reserve by plan window (pause at 80%, and estimate with its own count when the amount left
  cannot be read)**: the user said there is no need to keep usage in reserve for them. Not done, and not left as a
  switch that is off by default.
- **Stop every Run in progress when a gate closes**: this throws away work in progress, which is exactly what is to be
  avoided. Not adopted; only new dispatch stops. The plan limit gate is the exception: Runs that would call the
  program whose plan usage is used up stop and wait first, because a call would only fail at once.
- **When one program stops, dispatch new work to the other**: this would push the other past its slot count (capacity
  is per program). Not adopted; the blocked program's slots stay empty, and the other carries on as usual. Only with
  a single slot, or when a Run starts without the dispatcher, does it fall back to "switch to the other program".

## Consequences

- Both gates are in the dispatcher (`parallel_attempts` above 1, which is how the live run works). With a parallel
  count of 1, `sia serve` does one item after another; the failures-in-a-row gate works there too (when it closes, it
  stops), and a plan limit hit stops the Run as a stop, as before.
- New command `sia unpause`. New state file `kernel/state/gates.json`, which records when the decision maker opened a
  gate again and which gates were already reported. New events `dispatch_paused`, `dispatch_resumed`,
  `dispatch_unpaused`.
- This decision record belongs to the Kernel, and is registered in `KERNEL_VISIBLE` in `kernel/ownership.py`.
