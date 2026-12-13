# Lauren Tan's (poteto) engineering philosophy, and what it means for SIA

Research date: 2026-12-09. It started from the user's own request (his words, translated from Chinese): "I think you could
collect Lauren Tan's programming ideas and use them to set requirements for SIA, or also keep them in mind in the design you
are doing now".

## Conclusion

Tan's position fits in one sentence: **trust in agents comes from the environment, not from reminders.** Rules go into code
structure and program checks as far as possible, then into verification by really running things; text written for agents
comes last and covers only what needs judgment.

This and the direction the user set for SIA, "trust Claude as you would a person", are two halves of one thing: you do not
prescribe how to work, because the environment can stop the mistakes. SIA's Kernel already works this way. What is missing
is making the checks SIA adds itself into real gates, and letting agents see the whole project. The requirements are in
[ADR-0013](../adr/0013-rules-sink-into-structure-and-checks-prose-last.md) and [CODING_STANDARDS.md](../../CODING_STANDARDS.md).

## Sources and how far to trust them

Only plain web fetches were used; no video itself was opened. Each claim below is tagged with its level.

- **[primary]** pstack: the `pstack` folder of the `cursor/plugins` repository. Read: the README, `poteto-mode`, `correct`
  and 11 `principle-*` skill files. Tan's own published library of agent skills; the README is written in the first person;
  MIT license.
- **[primary]** The GitHub profile `poteto`, and the README of the repository `poteto/verification-skill-example`. That
  README says its content is a fictionalised private reference implementation.
- **[talk]** The talk "All Code Is Slop (Except Mine) - Lauren Tan, SpaceXSI", on the AI Engineer YouTube channel. Title and
  channel confirmed with YouTube's oEmbed interface. The content was read from a machine transcript on sozai.app
  (00:01-17:14, with timestamps), with obvious transcription errors. Neither gives the event's name or date.
- **[corroborating]** Two other transcripts on sozai.app (an interview, and a talk with questions). The pages do not give
  the original video, and the second half is the site's own summary. Used only to confirm, never on its own.
- **[secondary]** A summary on aiengineerguide.com, a person page on teamday.ai. Used only to find leads.

## Who Tan is

- From the GitHub profile: software engineer; the organisation given is xai-org; also a member of the React compiler core
  team. The profile shows three organisations: reactjs, anysphere, xai-org. [primary]
- From the pstack README: has worked in the large codebases of Meta, Netflix and Cursor; a member of the React core team.
  [primary]
- At the start of the talk: on the Grok Bot team at SpaceX SI. [talk 00:01]

## Claims

### 1. Which layer a constraint goes in: the inverted pyramid

- The talk has three layers, from the bottom up: deterministic constraints in the code itself (interface design,
  architecture, lint, types, the compiler, tests); verification (at run time and formal); text (rules, skills, AGENTS.md),
  only for what needs judgment. The reason: an agent's output depends on its input, and the codebase is the biggest input;
  checks at the code layer repeat, so they deserve more trust. [talk 02:03-03:27]
- pstack's `correct` skill writes the same idea as the order of corrections, from highest priority down: remove it by
  architecture (one owner per state, one supported way to do one thing, hide the internals, delete the old paths); enforce
  it with types, and catch the bad code that can still be written with lint or CI, with errors that say how to fix it; when
  the existing violations cannot all be cleaned up, fail only on new ones; guard behaviour with tests; docs and rules for
  agents come last, only for what needs judgment. [primary]
- The same skill asks for a table of "rule - what enforces it": a rule that is written but enforced by nothing counts as a
  repeat when broken again, and must go down to the highest layer in the same change; once the mistake can no longer
  happen, delete the rule. [primary]
- The "trust pyramid" people often quote is not Tan's wording; the talk calls it an inverted pyramid. Human review is not
  one of the three layers.

### 2. Every correction becomes a deterministic check

- When you correct an agent, do not add a sentence to a rules file. Make a deterministic check, or make the problem go away
  with a better interface and architecture. Add the lint rule first, then clean up what exists. [talk 09:11-09:24, 15:21]
- Writing the same reminder twice is the symptom of a missing structural fix. Only when a lesson truly needs judgment and
  cannot be encoded do you make the text more prominent, with an example of the failure.
  [primary `principle-encode-lessons-in-structure`]
- Agents over-apply small corrections written in markdown. [talk 07:01]
- pstack's `no-prose` skill: replace statements that can be enforced with code, types, lint or tests; delete useless text;
  also delete text that fails a blind test. [primary README]

### 3. The codebase is the biggest input, and it is imitated

- Agents work from the existing patterns and copy bad examples too, so the codebase must stay clean. Anything that takes a
  fine sense of measure to use right tends to produce poor code. [talk 02:59-05:33]
- An example from Tan's team (for their front-end codebase): ban an easily misused React interface in product code and
  allow it only inside the framework; use dependency analysis and lint to forbid two top-level folders from importing each
  other; ban about 99% of comments, because comments go stale and are used to justify shortcuts, and use lint errors to lead
  agents to fix the root cause instead. [talk 05:50-09:11]
- Delete before you add: dead code, redundant validation, empty references. When you replace an interface, move all its
  callers and delete the old interface in the same wave. Lean towards deletion and the smallest change; the goal is not the
  number of lines. [primary `principle-subtract-before-you-add`, `poteto-mode`, README]

### 4. Verification is the core

- Done means checked on the real artifact: run it, read the actual values, look at the change itself. Proxy measures, self
  reports and "it compiles" do not count. When a check fails, first suspect the way you observed; write the check as a
  script that can be run again. [primary `principle-prove-it-works`]
- Agents start the app themselves to check it; human review has shrunk to looking at the verification artifacts
  (recordings, screenshots, diagrams, formal results); in the end most changes are merged by the agents themselves.
  [talk 09:31-10:14]
- Part of the process uses model checking and theorem proving, but Tan says plainly it is not a cure-all.
  [talk 10:51-11:25]
- Tests assert behaviour users can see, not the internal implementation. [primary, via `poteto-mode`'s list of principles]
- Multi-step work is cut into small units, each of which stops in a state that can be checked, and you go on only once it
  passes. The order of delivery should prove itself, for example the failing test first, then the fix.
  [primary `principle-sequence-verifiable-units`]
- Feature maps: one very short file per feature, saying where you enter it and how to confirm it works. When the interface
  changes, update that file in the same change. The reason: big all-in-one docs are expensive for agents, which must read
  them again every time. [primary `verification-skill-example`; mentioned in the talk at 10:22]

### 5. Fix the root cause

- Trace the symptom back to the first place the system went wrong, and fix it there. Reproduce first, and keep asking until
  you reach the wrong decision in the code. If the triggering state should never exist, adding a check only hides it. If
  the same pattern exists elsewhere, fix it too; when a diagnosis took great effort, propose a cheap always-on signal.
  [primary `principle-fix-root-causes`]

### 6. When to stop and ask a person

- Do not stop to ask about reversible work: decide yourself, go on, show the result, and let the person correct afterwards.
  The reason: people supervise asynchronously, code can be reviewed, and a wrong call usually costs less than being stuck.
  Irreversible actions still need confirmation (force-pushing a shared branch, deleting production data, sending messages to
  the outside). People still set the product direction. [primary `principle-never-block-on-the-human`, `poteto-mode`]

### 7. Leave mechanical work to tools

- For non-trivial work (bulk changes, migrations, analysis, checks), do one unit by hand first, then turn it into a tool that
  can be run again, and prove the tool right by running it again on that unit. Keep tools small; do not make them
  frameworks. [primary `principle-build-the-lever`]
- Deterministic work goes into scripts and command lines; judgment is left to agents. [corroborating]

### 8. State and concurrency

- Operations that change state must be idempotent: however many times they run and wherever the last run stopped, they
  converge to the right state. Each step is derived from the current state; leftover locks and temporary files must be
  recognisable as stale; writes go to a temporary path first and are then renamed.
  [primary `principle-make-operations-idempotent`]
- For concurrency, remove sharing first: each concurrent actor has its own file, key, branch or state folder, and results
  are combined only where they are read. Serialize only when the shared write target is a real invariant. Reminders written
  for agents are not concurrency control. [primary `principle-separate-before-serializing-shared-state`]

### 9. How several agents work together

- The chat that leads owns the task list and every spawn. Each fix round uses a fresh subagent, with the original brief and
  the previous round's report. The spawner is responsible for a subagent's work: it reads the change itself and writes its
  own summary. "A second opinion" means giving the same prompt to another vendor's model; a review panel uses three
  different models. [primary `poteto-mode`]
- Use context sparingly: big reading goes to subagents, and the main thread keeps only summaries.
  [primary `principle-guard-the-context-window`]

### 10. The order of automation

- Automating while the inner loop still produces poor code only multiplies it. [talk 15:28-15:45]
- First make verification solid locally, then let cloud agents start work on signals, and only last merge automatically.
  Without verification, people are the bottleneck and nothing can run in parallel. [corroborating]

### 11. Skills must be tested too

- There is a dedicated evaluation process that blind-tests how a change to a skill affects agent behaviour; after a long
  task, the way it was done is turned into a change to a skill. [primary README]
- Evaluations are the skills' unit tests: hidden test cases, judged by another model. [corroborating]

## Numbers from the talk

All from that machine transcript, not checked against any other source: Tan personally merged about 3,000 changes into
production last month; the team about 11,000 last month; in October about 227 people committed at least one; the share
reverted holds at about 0.5%; the client ships a stable release about once a day. The two corroborating transcripts give
monthly output of 1,000 and 2,500, which should be from an earlier period.

## What could not be verified

- The talk's event name and date. A secondary source says it was an AI Engineer event in November 2026.
- "Changes should be small and atomic" and "repeated review comments become lint rules" appear only in the transcript site's
  own summary. The first agrees with the primary `principle-sequence-verifiable-units`.
- Not read: the cursor.com page about pstack (it redirected to another site), Tan's personal website (both addresses timed
  out), posts on x.com, the inside.com.tw article (access refused), Matt Pocock's live interview with Tan (title confirmed by
  oEmbed; no transcript found).

## What it means for SIA

### Already done

Each claim, and its counterpart in SIA:

- **Check the real artifact; do not trust self reports.** **Self-change check**: the Kernel itself runs the command the
  **candidate** added, in the sandbox, to score it. The task carries a random code, so no answer can be put in place
  beforehand (`kernel/self_check.py`).
- **Remove by structure, not by reminders.** The **reviewer** does not change the implementation because the sandbox
  does not let it write, not because of a sentence in its role text; resource limits, stopping and version swaps are all
  done by the Kernel.
- **Text covers only what needs judgment.** The Workflow does not prescribe steps; it only gives roles, goals and the
  skills that can be used; the bottom lines are all in the Kernel (Order #14).
- **One owner per state.** Only the Kernel writes the version store; the current version is named by one file, written
  by whole replacement.
- **Operations can be run again safely.** A new version is written to a temporary folder first and then renamed; after
  the Kernel exits unexpectedly, it recognises a half-done Run; after a stop, work resumes from the step where it
  stopped.
- **Remove sharing first for concurrency.** Each Run has its own work area; versions are swapped one at a time
  (ADR-0011).
- **The judge is independent.** The **reviewer** cannot see the **implementer**'s notes; the unpublished **test tasks**
  used for acceptance are kept outside SIA.
- **Decide reversible things yourself.** The question channel asks only "what do you want" and trade-offs; a version
  swap can be rolled back with one command.

### Gaps and requirements

Each gap, its requirement, and where it goes:

- **The repository agents see has only a few source files under `sia/`: no tests, glossary, decision records or
  standards.** Requirement: the seed version is a whole project, and that is what agents see. Where: ADR-0013;
  Order #26.
- **Before a swap, the Kernel checks only that there is a change note, and one standard self-change task; nothing forces
  the checks SIA added itself to run.** Requirement: before a swap, the Kernel runs in the sandbox all the checks the
  candidate brings and the Kernel's own structure checks. Where: ADR-0013; Order #26.
- **The boundary between the Kernel and SIA's own part is written only in decision records.** Requirement: make it a
  program check. Where: done, in
  `tests/test_boundaries.py`.
- **There are no written engineering standards, so the "standards" axis of review has nothing to go on.** Requirement:
  very short standards, each rule saying what guards it. Where: done, in `CODING_STANDARDS.md`.
- **Nothing says where the output of a retrospective goes.** Requirement: when the same kind of mistake happens a second
  time, the fix goes into structure or checks, not reminders. Where: `CODING_STANDARDS.md`.
- **Small flaws in the existing code get copied: the query interface not wired in, two end records per Run, a hard-coded
  gh path.** Requirement: clear them out when real Claude Code is connected. Where: Order #15.
- **Whether an agent's full process record (tool calls and thinking) is kept for good is not settled.** Requirement:
  each Run's process record is kept and can be looked up. Where: Order #15.
- **A candidate can quietly weaken its own checks.** Requirement: checks are only added, never reduced; weakening must
  be written in the change note and agreed by the **decision maker**. Where: after launch, Order #27.
- **The reviewer and the implementer are the same model.** Requirement: use another vendor's model for the
  second look. Where: after launch, Order #27, considered together with "Codex sets its own tasks".

### What we do not copy

- **Banning comments.** Tan's team can do it because a framework, types and lint carry the constraints. SIA is now about a
  thousand lines of Python without these, and the notes in the Kernel still explain the boundaries to new agents. Take only
  the core: comments say only the lasting "why"; no history of changes, no justification for shortcuts.
- **Formal verification.** Not now. The state transitions of a Run (work, check, swap in; stop, resume, abandon) are a good
  subject for it later.
- **Installing pstack straight into the agents.** Not done. The user chose mattpocock-skills' "existing project" flow, and
  running two flows side by side breaks "one way to do one thing" and adds to the agents' context load. Only the principles
  are taken in.

### Requirements for the decision maker itself

- SIA swaps versions without human review, which is what Tan calls "agents merging by themselves". By claim 10, that step
  can be let go only once the inner loop is shown not to produce poor changes. So for the first few versions after launch,
  look at each version: the change note, the change itself, and the agent's process record. Let it run on its own only once
  the rollback rate is stable.
- When you look, read the process record, not only the final report. [corroborating: Tan says to read the tool calls and the
  thinking to find where an agent went wrong]

## Sources

- pstack: https://github.com/cursor/plugins/tree/main/pstack
- Skill files: under https://raw.githubusercontent.com/cursor/plugins/main/pstack/skills/ - `poteto-mode`, `correct`, and
  `principle-encode-lessons-in-structure`, `principle-prove-it-works`, `principle-boundary-discipline`,
  `principle-make-operations-idempotent`, `principle-separate-before-serializing-shared-state`,
  `principle-sequence-verifiable-units`, `principle-guard-the-context-window`, `principle-never-block-on-the-human`,
  `principle-fix-root-causes`, `principle-subtract-before-you-add`, `principle-build-the-lever` (the `SKILL.md` in each
  folder)
- GitHub profile: https://github.com/poteto
- Verification skill example: https://github.com/poteto/verification-skill-example
- Talk recording (only title and channel confirmed): https://www.youtube.com/watch?v=O_zcc6Xl12g
- Machine transcript of the talk: https://sozai.app/transcript/all-code-is-slop-lauren-tan-spacexsi/index.md
- Corroborating transcripts: https://sozai.app/transcript/lauren-tan-30-ai-agents-ship-prs/index.md,
  https://sozai.app/transcript/spacex-ai-engineer-lauren-tan-part-1/index.md
- Secondary: https://aiengineerguide.com/til/all-code-is-slop-except-mine-by-lauren-tan/,
  https://www.teamday.ai/ai/people/lauren-tan
