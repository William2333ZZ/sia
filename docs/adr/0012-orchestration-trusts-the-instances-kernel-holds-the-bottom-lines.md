# Orchestration treats instances as trusted colleagues; the Kernel enforces the bottom lines

The user's direction for orchestration (2026-12-09, their words):
"我觉得编排不要太死板，就是把claude当作人来的这种信任" ("I think orchestration should not be too rigid, the kind of trust where
you treat Claude as a person"). On that basis the decision maker's delegate asked that orchestration not be a state
machine that fixes every step. The code keeps only bottom lines, not ways of working.

So the step order of the "existing project" workflow in ADR-0008 (grill-with-docs -> (small) implement / (large)
to-spec -> to-tickets -> implement ...) changes from "the order orchestration runs" to "guidance written into the
role brief for instances to consult". The rest of ADR-0008 does not change (the split of work between the two
instances, skills from the Kernel's copy, the question channel, locking, the review copy, retro after the verdict).
(What follows are technical matters the recorder decided alone, locked Order #14.)

## How it works

- Orchestration (`sia/workflow.py`, SIA's own part) gives the implementer a role brief: the role, the goal, the
  skills it can use, the "existing project" guidance, whom it can ask, and when to hand over to the reviewer.
  Whether a task is large or small, whether to ask first, which skills to use and in what order are the
  instance's own judgment. The role brief itself is part of SIA's own part.
- **Pressing the button**: a skill marked "only a person may call it by hand" cannot be called by the model
  itself. Only SIA can start it, by writing a slash command at the start of the prompt (measured in ADR-0008). So
  at the end of each turn the instance writes a request to `.sia/result.json` in its own area (for example
  `{"skill": "to-spec"}`), and orchestration sends `/mattpocock-skills:to-spec …` into **the same session**
  (`--resume`). This is the only thing orchestration must do on the instance's behalf, and it does not decide for
  the instance.
- Orchestration turns the other requests into Kernel operations: hand to the reviewer for review, submit a spec
  or locked Order to the decision maker for approval, change a locked Order, open a PR, file a new issue, give a
  triage suggestion.
- Passing messages between the two instances: the implementer says "ready for review", and the reviewer reviews
  the review copy. If it does not pass, the verdict goes back to the implementer word for word. After the verdict,
  the reviewer gets one chance to wrap up (a retro, improvement ideas, triage). Whether to do it is its own call.

## Bottom lines (enforced by the Kernel, not left to good behaviour in the role brief)

| Bottom line | Where it is enforced |
|---|---|
| Limits, stop, timeouts | `kernel/supervisor.py` (#12) |
| When the work copy has changes against the baseline, it counts as done only if there was a review copy, the reviewer then gave a pass verdict in a turn that started with code-review, and the work copy has not changed since | `workflow_host.done_gate` |
| A skill started by a slash command goes only to the party the split-of-work table names (the implementer cannot start code-review) | `workflow_host.SKILL_ROLES`, `check_before_call` |
| Before a new version is swapped in, there must also be a change note, and the self-change check must pass | `kernel/version_flow.py` (#13) |
| The reviewer cannot write the work copy | sandbox write rules (#11, #23) |
| The review copy does not carry the implementer's plan, self-explanations, commit messages, PR description or Run number | `workflow_host.build_review_copy` |
| Questions for a person go through the question channel; the answer goes back to the same session | `workflow_host.after_call` / `pending_resume` |
| Before the implementer starts, the Order has been approved and locked by the decision maker, and its content on GitHub matches the locked content | `workflow_host.check_before_call` |
| A change after locking must give a reason and be approved again by the decision maker | `workflow_host._op_amend` |
| Labelling ready-for-agent needs the decision maker's approval | `workflow_host._op_suggest_label`, `sia approve` |
| Running continuously does only approved, unblocked work; with nothing to do, it stops and reports | `workflow_host.serve` / `next_item` |
| GitHub operations are kept in one place | `kernel/github_channel.py` (switching to the narrow channel later, #19, changes only this) |
| Records are kept throughout | events in `kernel/records.py`; exchanges with the decision maker in `kernel/channel/` |

## Hard rules kept, and why

- **Skills are let through by the split-of-work table** (enforced by the Kernel): if the implementer asks for
  code-review, triage or retro, SIA does not press the button; even if orchestration insists on pressing it, the
  Kernel does not start it. Why: code-review is the verdict itself, and if the implementer started it, it would
  be reviewing itself. The self-review that implement has built in can still be used (it is called inside the
  skill, not through the button), but it does not count.
- **The reviewer starts the review with `/mattpocock-skills:code-review`**: review is the gate for letting work
  through, and what the gate contains is decided by the skill copy the Kernel holds, which SIA cannot change. So
  the reviewer uses this skill when it starts reviewing, instead of the instance choosing its own way to review.
- **The send-back limit** (`MAX_RETURNS`, in SIA's own part) and "wrap up after two turns in a row that do not
  name the next step": they stop idle loops. They are orchestration's tradeoffs, and SIA may change them later.

## Known weaknesses

- The text after code-review in the reviewer's prompt is written by orchestration (SIA's own part), and SIA can
  loosen it. The Kernel only guarantees that the review uses the code-review skill the Kernel holds, on the review
  copy, and that only a pass verdict counts as done.
- The reviewer can read the work copy (the spec says "each side can read the other's area"), so in theory it can
  get around the review copy and see the implementer's `.sia/` and commit messages. The review copy only
  guarantees that "the copy it is given" is clean.
- In a Run, each party tracks only "the latest session" (resumes and questions all attach to it). Subagents the
  implementer sends out inside its session run in the same process. Spending is counted from the total_cost_usd
  that Claude Code reports for that call. Subagents' spending is included in that number, but is not bound by a
  single `--max-budget-usd` (see the measurements below).

## Measured (locked Order #15, 2026-12-09)

Real Claude Code 2.1.337, with the implementer's config (`claude-sonnet-5-5`), in the same sandbox as the
instances. To run again: `SIA_LIVE=1 python3 -m unittest tests.test_live_claude -v` (4 calls, $0.38 in total this
time). The raw results of this run are archived in `tests/results/live-claude-2026-12-09.json`. A rerun writes
`tests/results/live-claude-latest.json` (not in the version store, overwritten each time). If the findings
change, come back and update this section.

1. **`--resume` sends a slash command into an existing session: holds.** First open a session (it only answers
   OK), then use `--resume <session>` to send `/mattpocock-skills:implement …` (a skill only a person may call by
   hand). The instance called no tool and repeated the first sentence of the skill's text word for word,
   "Implement the work described by the user in the spec or tickets." (this sentence is not in the prompt), and
   the session id did not change. So "pressing the button" can be used as planned.
2. **Subagents' spending counts toward the call's `total_cost_usd`: holds.** The implementer sent out a haiku
   subagent with the Agent tool. In the result, `modelUsage` lists both `claude-sonnet-5-5` ($0.0346) and
   `claude-haiku-5-5` ($0.0023), and the two add up exactly to `total_cost_usd` ($0.0369). The Kernel counts by
   `total_cost_usd`, so subagents' spending is already in the single-call and total limits.
3. **Subagents are bound by `--max-budget-usd`: does not hold (it only stops them afterwards).** With a $0.15
   limit, a subagent was sent to read 20 skill files and summarise each one. The call ended with
   `error_max_budget_usd`, but it actually spent $0.2688, 79% over. The cause (seen in the output stream): the
   subagent ran in the background and the main loop ran only 1 turn. Claude Code checks the budget only when a
   turn or a background task ends, and does not stop whatever a subagent spends in between.

**How the Kernel counts (implemented):**
- It records what was really spent: each call's spending is taken from the `total_cost_usd` Claude Code reports
  (subagents included), and the part over the single-call budget counts too. When a session is resumed, this
  number is the total for the whole session, so the Kernel records the difference from the session's previous
  call (#35, see [docs/research/claude-code-measurements.md](../research/claude-code-measurements.md)). The call
  record names the models actually used (all models in `modelUsage`). When a call goes over its budget, a separate
  `call_over_budget` event is recorded, and the plain-language summary says "超出这次调用的预算 $x，已照实计入" ("over
  this call's budget by $x, counted as spent").
- After going over, the "remaining budget" turns negative, and the Kernel stops the Run for reaching its limit
  (the existing logic).

**What still cannot be held:** the per-Run and total limits can each be exceeded by **one** call. How far depends
on how much the subagents spend within one turn, and the Kernel cannot stop it beforehand. Estimating live from
stream-json is not reliable either: the usage in subagent messages is a snapshot from when the stream started
(measured: output tokens always showed 16), not the final usage. To really stop it, the Kernel would have to
meter at the network layer (for example, every request goes through a Kernel proxy that adds up the usage in the
responses and cuts the connection when it goes over). That is the same "the Kernel holds the channel" hardening
as the GitHub narrow channel (#19), and it is logged as a to-do for after launch. Until then, the decision maker
should leave a margin when setting limits: set a single Run's limit so that being exceeded by one call's spending
is acceptable.

### End-to-end real run (2026-12-09)

A throwaway SIA home directory `/Users/hhdz/SIA/sia-e2e-15` (limits: $8 / 40 minutes per Run, $30 in total; fake
GitHub, fake decision maker). The improvement request: when `brief()` gets a blank improvement request, it reports
the error in Chinese, and unit tests are added.

- Result: done, the self-change check passed, and version 2 was swapped in; spent $3.91, ran for 6 minutes 25
  seconds.
- Agents were called 14 times in all. The implementer used `claude-sonnet-5-5` and the reviewer used
  `claude-opus-5-5`; calls 7-14 were the self-change check.
- In the check the reviewer sent the work back once, because the implementer had committed `.pyc` files; it
  passed only after the implementer fixed that.
- While wrapping up, the reviewer filed two more issues (on the fake GitHub).
- `sia status` lists, in plain language, each call's role, model and spending, and where the run records are,
  `kernel/runs/<Run id>/`. Each run has an `.out` file with the tool calls and thinking.
- `sia rollback 1` rolled back to version 1, and `sia rollback 2` swapped version 2 back in.

After merging #24 (sandbox tightening) and #26 (the seed is a full project, candidate check before the swap), the
same request was run again in `/Users/hhdz/SIA/sia-e2e-15b`:

- Result: done, version 2 swapped in; spent $3.86, ran for 4 minutes 56 seconds, 14 calls (calls 10-14 were the
  self-change check).
- The candidate check passed; the run records show no place where the sandbox refused anything.
- The implementer ran `python3 -m unittest` itself in the sandbox, with the Kernel's interpreter.
- The tests are in `sia/tests/test_domain.py`.
- `sia rollback 1` / `sia rollback 2` work as usual.
