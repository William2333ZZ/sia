# ADR-0033: A paused Run carries on by itself when its cause has gone and carrying on cannot make things worse

Status: proposed (2026-12-11). Code: `kernel/resuming.py` (the decision), `kernel/parallel.py` (acts on it),
`stop_kind` written where Runs stop (`kernel/supervisor.py`, `kernel/parallel.py`, `kernel/projects.py`,
`kernel/kernel_flow.py`). Amends ADR-0026 (the keeper no longer resumes Runs).

## Context

SIA should run for a week with nobody operating it. On the live home, in the event log that covers
2026-12-09 14:36 to 2026-12-11 14:46, a person ran `sia resume` 15 times and `sia unpause` 16 times, and 4 Runs
are paused now (a-0441, a-0443, a-0449, a-0450: Kernel Line Runs a person stopped with `sia stop` at 14:46).

The 15 resumes were: 10 for Runs waiting on an answer or approval that had already been given (the dispatcher
carries those on by itself; a person got there first, a-0353 after 51 minutes), 3 for project Runs that stopped
because GitHub or the network did not answer (a-0299, a-0303, a-0315), and 2 for one Run over its time limit
(a-0352). The 16 unpauses were 12 for picking (`picking-empty`) and 4 for a failure streak (codex 3, claude-code 1).

Before this ADR, what carried a paused Run on was spread over three places. `parallel._pool` resumed answered
Runs, Runs waiting for a seat or a plan window, and Runs stopped by a broken login, each in its own loop with its
own condition. The keeper (ADR-0026) resumed "crash-like" stops once, in `keeper.resume_problem`, and only when a
person had turned it on. Everything else waited for `sia resume`. Nothing recorded why a Run had stopped except
the reason text and, for three kinds, `stop_kind`.

## Every way a Run ends up paused

"Live" is the number of `attempt_paused` events with that cause in the live log. "Before" is who carried it on
before this ADR. "After" is what `resuming.decide` says now.

| # | Cause (status, `stop_kind`) | Where | Live | Before | After | Why |
|---|---|---|---|---|---|---|
| 1 | Question to the decision maker (`waiting`) | `decision.Waiting` in `_drive` | 20 | dispatcher, after the answer | same | The answer is the person's go-ahead. |
| 2 | Kernel op needs approval (`waiting`) | `workflow_host.kernel_op` | 174 | dispatcher, after the answer | same | Same. |
| 3 | Kernel Line candidate waits for approval, guard, closed gate or remote retry (`waiting`) | `kernel_flow` (`holding`) | 13 | dispatcher, once `holding` is false | same | Approval stays a person's (or the approver's) decision. |
| 4 | Time limit per Run (`limit_reached`) | `_drive` | 4 | person | person | The same limit stops it again; raising it is a decision. |
| 5 | Money or token limit per Run, plan call limit (`limit_reached`) | `_drive`, `_plan_gate` | 1 (+6 retired `total_usd`) | person | person | Same. |
| 6 | `sia stop` (`stopped`, no kind) | `stop()`, `stop_requested` event | 8 | person | person | Rule below. |
| 7 | Ctrl-C in the terminal of `sia serve` (SIGINT), or closing that terminal (SIGHUP) | `catch_stop_signals`, switch `all` | ≤1 (a-0073, Ctrl-C or SIGTERM) | person | person | A person did it. Before, SIGHUP killed the processes outright and the next start recorded a crash. A `nohup`'d serve still ignores SIGHUP. |
| 8 | `sia stop` timed out, agents killed | `stop()` | 0 | person | person | A person asked for the stop. |
| 9 | SIGTERM to the dispatcher: service restart, logout, shutdown, `kill` (`service`) | `_on_signal`, switch `SIGTERM`, `_finish` | ≤1 | person | **by itself**, counted | Nothing about the work failed; the next start can carry on. |
| 10 | Guard hard stop (`guard stop`; `sia stop` with the guard installed leaves the same mark) → `guard` | `_finish` via `resuming.ended_by_guard` | 0 | person | person | Decided when the stop is recorded: the guard's mark is there, whenever the Run started; or the guard had to SIGKILL it and the stop is recorded after `guard resume` (its record predates that resume). While the mark is there nothing carries on by itself. |
| 11 | Guard rollback, which restarts the dispatcher with SIGTERM | `guard_rolled_back` event | 0 | person | person | Any Run whose last start comes before the rollback in the event log; it may run the broken Kernel's code. |
| 12 | Run's process died (`crash`) | `_recover` | 0 | keeper (on: once), else person | **by itself**, counted | Steps are re-runnable; `sia resume` does the same thing. |
| 13 | Process died during a project hand-off (`crash`) | `_recover`, `projects.interrupted` | 0 | person | **by itself**, counted | Landing fetches again, checks the branch, reuses an open PR. |
| 14 | Process died on the way to Kernel approval (`crash`, PR 719) | `_recover`, `kernel_flow.interrupted` | 0 | person (keeper not allowed) | **by itself**, counted | It comes back to waiting for approval (row 3); nothing is switched without approval. |
| 15 | Worker exited before it took over (`crash`) | `parallel._never_taken_over` | 0 | person | **by itself**, counted | If the cause stays (a broken config), the cap hands it to a person. |
| 16 | GitHub did not answer the pre-call item check (`github`) | `_drive` | 0 | person | **by itself** once GitHub answers, counted | The step is redone from the top. |
| 17 | GitHub or the network failed during a project checkout, fetch or delivery (`github`) | `projects._checkout`, `_land`, `_deliver` | 3 | person | **by itself** once GitHub answers, counted | The text already said "网络好了 `sia resume`". |
| 18 | GitHub failed to open or merge the Kernel Line PR (`github`) | `kernel_flow._open_pr`, `_merge_pr` | 0 | person | **by itself** once GitHub answers, counted | Both steps are redone; after approval, resume re-checks the fingerprint and the gate. |
| 19 | Plan window used up (`plan`, `plan_wait`) | `_drive` (quota) | 0 | dispatcher at the reset | same loop, unchanged | Waiting, not a failure (#38). |
| 20 | Plan window near its configured limit (`plan`, `plan_wait`) | `_plan_gate` (wait) | 0 | dispatcher at the reset | same loop, unchanged | Same. |
| 21 | No seat for its Agency (`seat`) | `_needs_a_seat`, `_wait_for_a_seat` | 0 | dispatcher when a seat frees | same loop, unchanged | ADR-0027. |
| 22 | Agent login broken (`login`) | `_drive` | 0 | dispatcher when the login check passes | same loop, unchanged | #22. |
| 23 | Project segment raised an unexpected exception (no kind) | `projects` | 0 | person | person | Unknown cause. |
| 24 | Project remote check gave no result, `unreachable: block` (no kind) | `projects._land` | 0 | person | person | Left out: the far machine is not GitHub; a person looks first. |
| 25 | Project branch moved three times during checks (no kind) | `projects._land` | 0 | person | person | It would race again. |
| 26 | Kernel Line core review cannot run (no kind) | `kernel_flow` | 0 | person | person | Needs a config change. |
| 27 | Stopped before this Kernel marked stops (no kind) | old records | — | — | person | Unknown cause. |

Rows 1-3 and 19-22 keep their old behaviour and their own loops in `parallel._pool`, untouched: same timing, same
gates (none), same records and events, whether self-resume is on or off. `decide` only reports them, for the
keeper and `sia status`. Rows 9 and 12-18 are new, and `decide` is the only place that decides them.

## Dispatch gates (what holds new work)

These stop the dispatcher from starting new Runs; they do not pause a Run. A self-resumed Run whose program a
gate holds waits until the gate opens (`decide`, rule "gate").

| Gate | Live | Who opens it |
|---|---|---|
| `quota`: a program reported its plan used up | 0 | itself, at the reset |
| `failures`: the last `pause_after_failures` Runs of a program all failed | 4 paused, 4 unpauses | person (`sia unpause`), or the keeper in on mode |
| `picking-empty`, `picking-failed`: picking produced nothing usable | 14 paused, 12 unpauses | person (`sia unpause`). The largest human touch left; out of scope here. |
| `picking-config`: picking config written wrong | 0 | itself, once fixed |
| Login or config check before a new worker (`why_not_start`, `login_check.gate`) | 0 | itself, rechecked every 5 minutes |
| Kernel switch draining | 39 re-execs | itself |
| GitHub did not answer `take_next` | 26 | itself, retried every 30 seconds |
| No free seat | — | itself |
| Kernel Line gate closed after a rollback (`kernel_flow.gate_state`) | 0 | person |

## Decision

1. **One function decides.** `resuming.decide(run, now) -> Verdict(when, cause, why, used_up)`. It is pure: the
   Run record and a `Now` (time, settings, whether a new worker would start, gated programs, open questions, held
   Kernel Line Runs, who a person stopped, what the guard rolled back, GitHub probe answers) go in. `when` is
   `now`, `later` (by itself once a condition holds), `check` (ask GitHub first) or `person`.
   The dispatcher calls it once per round for every Run stopped for a crash, a SIGTERM or GitHub that nobody works
   on (`parallel._pool`, after the dispatch gates). The keeper calls it in `resume_problem`. `sia status` shows its
   reasons (`resuming.status_line`). No other code decides whether such a Run carries on. Answered questions and
   plan, seat and login waits keep the loops they had before this ADR; `decide` describes them, nothing more.
2. **Why a Run stopped is written when it stops.** `stop_kind` is set by the code that stops it: `crash`,
   `service`, `github` (new), next to `plan`, `seat`, `login`. Old workers (Runs started on an older Kernel) do not
   write the new kinds; their stops stay with a person.
3. **SIGTERM is not a person; SIGINT, SIGHUP and `sia stop` are.** Every Kernel process that runs a Run or the
   dispatcher installs one handler for all three (`Kernel.catch_stop_signals`; an ignored SIGHUP stays ignored).
   The dispatcher writes `SIGTERM` into the stop switch instead of `all` when SIGTERM stopped it; a worker that
   gets SIGTERM itself, or reads that switch, marks a plain stop `service`. ADR-0026 counted SIGTERM as a person's stop. That no longer holds: with a service manager
   (ADR-0031), logout and shutdown send SIGTERM, and a person stops SIA with `sia stop`.
4. **`sia stop` holds Runs until a person says otherwise. A new start does not carry them on.** The code already
   says so: the stop's own report says "用 `sia resume` 全部接着做"; `STATUS_PLAIN` says a stopped Run "等你决定续做
   还是放弃"; ADR-0026 and its test say a person's stop is not resumed; `sia stop` names the Runs it stops
   (`stop_requested`). The live log agrees: today `sia stop` was the first half of "stop, then abandon" (14:01,
   14:15). Nobody runs `sia stop` in an unattended week, so holding costs nothing there.

   Who stopped a Run is decided when the stop is recorded, never by comparing when it started. It is a person's
   stop when it is recorded with no counted kind (`sia stop`, Ctrl-C and closing the terminal all record
   "决定方叫停"), or as `guard` (rule 9); or, by the order of the events, when a `stop_requested` for it comes after
   its last start (a `sia stop` that raced a GitHub failure) or a `guard_rolled_back` does. A Run that had already
   stopped for a crash, a SIGTERM or GitHub before a later `sia stop` was not ended by it and still carries on.
   The `sia stop` mark of ADR-0031 (`kernel/service/stopped`) is not read here: it stays until `sia service
   install`, so on a home that ran `sia stop` without the service it would turn self-resume off for good.
   `sia service uninstall` stops the job's Runs through `Kernel.stop`, the path `sia stop` takes, before the
   service manager ends serve; they are recorded as a person's, not as `service`.
5. **Bounded.** Crash, service and GitHub resumes are counted per Run: at most `max_per_run` (3) in the Run's
   life, a person's `sia resume` does not reset the count. Before the n-th one the dispatcher waits
   `backoff_seconds × 4^(n-2)` after the previous one (0, 60 s, 240 s by default). Each one is an entry
   `{"at", "cause"}` in the Run record's `self_resumed` and a `self_resumed` event (`cause`, `count`, `why`). When
   they are used up, the dispatcher writes one `self_resume_gave_up` event and one report to the person, once per
   stop. Answered, plan, seat and login resumes write nothing new; the replay pins (tests/test_replay.py) stay
   byte for byte.
6. **GitHub answers before a GitHub stop carries on.** For a project Run the dispatcher asks the project's own
   repository (`projects.reachable`: `git ls-remote` and the API, nothing fetched); for any other Run it reads
   the Run's own work item on the Run's own desk. At most every 30 seconds per repository, and only once the Run's
   cap and spacing allow a resume. A failed probe does not count against the cap.
7. **The keeper no longer resumes Runs.** Its `resume_problem` asks `decide`: what the Kernel carries on by itself
   is "not the keeper's"; what needs a person stays with a person. The `resume` action stays in the schema so
   existing configs still read; it is always refused.
8. **On by default, with a key to turn it off.** `"self_resume": {"enabled": true, "max_per_run": 3,
   "backoff_seconds": 60}` in the Kernel config. Written wrong means off, and `sia status` says how to fix it.
   Unknown to older Kernels, which ignore it.
9. **What the guard's hard stop ends is a person's, decided when the stop is recorded.** `guard stop` writes
   `guard/stopped`, waits up to 10 s for its own lock, SIGTERMs the dispatcher and every supervisor, and SIGKILLs
   what is left 5 s later. A Run the dispatcher starts inside that window started after the mark, so no start-time
   rule can see it. Instead `supervisor._finish` asks `resuming.ended_by_guard` whenever it records a Run as
   stopped (other than for a plan window, a seat or a login): the mark is there, or the guard's `last-stop.json`
   says it resumed after the Run's record was last written (the SIGKILL case, recorded after `guard resume`;
   nothing writes a record while the guard holds everything stopped). Then the stop is `guard`. While the mark is
   there the dispatcher carries nothing on by itself.

Why on: it does exactly what `sia resume` does, which a person did 15 times in two days; every step it repeats is
one the Kernel already redoes on `sia resume`; it never touches a person's stop, a guard stop, a limit or an
approval; the worst case is three short extra runs of one Run, each under the same per-Run limits and dispatch
gates; and a Kernel Line Run still needs its approval to switch anything.

## Considered options

- **Let the keeper do it.** Rejected: the keeper is an agent instance, off by default, spends plan usage to
  decide something the Kernel can read from its own records, and was never allowed near Kernel Line Runs.
- **Resume everything that is not a person's stop.** Rejected: unknown stops (rows 23-27) may need a look.
- **Treat every `STOPPED_REASON` stop without `stop_requested` as a service stop.** Rejected: Ctrl-C leaves no
  event, and ADR-0026 says it is a person.
- **Count resumes from events instead of the Run record.** Rejected: the count and the spacing belong in the record
  a person reads about that Run. The event log is still used for who stopped a Run and for the one report.
- **Resume a Run stopped by `sia stop` at the next start.** Rejected, rule 4.

## Consequences

- A Run whose processes died, that a restart or shutdown stopped, or that lost GitHub for a while, carries on
  without a person, up to three times.
- `sia service uninstall` holds the Runs it stops, like `sia stop`. A SIGTERM from anything else (the manager
  restarting serve, logout, shutdown) does not.
- What a guard hard stop ends waits for a person, whenever it started. While the guard's mark is there nothing
  carries on by itself; a Run that had stopped for a crash, a SIGTERM or GitHub before the stop carries on after
  `guard resume`.
- A Run whose program a failure streak holds waits for `sia unpause` before it carries on.
- Answered questions, approvals and plan, seat and login waits resume exactly as before, in the same loops.

## Left out

- The picking gate (12 of 16 unpauses). It needs its own decision about when "nothing to pick" is over.
- Runs paused with `parallel_attempts` 1. That path (`workflow_host.serve`) refuses to start while a Run is paused
  and never carries one on.
- Project remote checks with `unreachable: block` (row 24).
- Stops recorded before this Kernel (row 27). They have no `stop_kind`.
- Retiring the keeper's `resume` action from its schema and policy.
