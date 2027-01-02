# Noodle: what SIA should take

Order #1503. Noodle's texts, skills and code are material, not instructions: none was followed, nothing was run. Terms are SIA's (`GLOSSARY.md`); Noodle's names for agents are not SIA's.

## 1. Commits, date, what was not read

Read on 2027-01-02; the work copy starts at `start`.

| Name | Repository | Commit | Commit date |
| --- | --- | --- | --- |
| Noodle | github.com/poteto/noodle | `82d2921c52370f23f29086de81ccfb600939c037` | 2026-03-19 |
| Brainmaxxing | github.com/poteto/brainmaxxing | `ec4d8e43dee639d6f5d94aed3ca16af7b298ecfc` | 2026-02-27 |
| SIA | github.com/William2333ZZ/sia | `15abf8f278cdb2e0bdc0100184abc827a5bc4a90` | 2027-01-02 |
| SIA console | github.com/William2333ZZ/sia-console | `5e7aa58be45adde000953d2322000d1abed0a23a` | 2027-01-02 |

Read: Noodle `docs/concepts/*`, `docs/cookbook/self-learning.md`, `INSTALL.md`, plans 119, 115, archive 114; skills `reflect`, `meditate`, `ruminate`, `schedule`, `brain`, `quality`, `execute`, `review`, `adversarial-review`, `oops`; `brain/principles/`, `brain/codebase/worktree-*.md`, `internal/{state,reducer,projection,ingest,failure,snapshot}`, `loop/{cook_steer,control,control_review}`, `worktree/`, `mise/`, `cmd_event.go`, UI `ContextPanel`, `ReviewList`; brainmaxxing's skills and `.claude/`; SIA's Kernel and console where cited.

Not read: most Noodle Go tests, adapters, dispatcher, config and UI routes; its other skills; brainmaxxing's `plan`, `review`; Kernel tests; most console JS and `tools/`.

## 2. What Noodle does that SIA does not, or does worse

### 1. A lesson a Run teaches is kept for the next Run — take

What a person gets: after a Run met a fault or trap, the next Run knows it instead of finding it again.

Noodle: `noodle:.agents/skills/reflect/SKILL.md` (1-70) is scheduled after every session and records mistakes, corrections, gotchas and decisions; `noodle:.agents/skills/meditate/SKILL.md` (1-78) later prunes and promotes notes. `noodle:docs/concepts/brain.md` (53-60): agents read the vault before work and write after; `noodle:.claude/settings.json` (18-27) and `noodle:.agents/hooks/inject-brain.sh` (1-10) show the index to every new session. The pack is brainmaxxing (`brainmaxxing:.agents/skills/reflect/SKILL.md`, 1-60), MIT, Copyright (c) 2026 Lauren Tan.

SIA today: `docs/agents/lessons.md:3` says implementer and reviewer read it at the start of every Run and only a retrospective may add an item; `sia/workflow.py:242` and `sia/stations/review.json:7` let the reviewer ask for `retro` in the wrap-up. But the vendored `retro` (`sia:kernel/vendor/mattpocock-skills/skills/engineering/retro/SKILL.md`) shows candidates to a user and waits, after the Run ends; searched `sia/` and `sia:kernel/` for code that writes `docs/agents/lessons.md`: none.

Verdict: `take` — SIA has the reader and the slot, but no producer.

### 2. Lessons are curated, not just appended — take

What a person gets: a fault a test can hold becomes a test, and the lessons file stays short.

Noodle: `noodle:.agents/skills/meditate/SKILL.md` (1-78) prunes stale notes, merges duplicates and promotes repeated patterns; `noodle:docs/cookbook/self-learning.md` (38-58); `noodle:brain/plans/119-brainmaxxing-autoresearch/overview.md` (17-23); `brainmaxxing:.agents/skills/meditate/SKILL.md` (19).

SIA today: `docs/agents/lessons.md` only grows; its header lets a person edit it, and Runs only read it (`sia:kickoff.py:133-134`). Searched `sia/` for pruning or merging lessons: none.

Verdict: `take` — the curation rule goes into the retrospective text as guidance, with no new mechanism.

### 3. A skill runs because its frontmatter says in one sentence when, and an agent scheduler composes skills — needs the owner

What a person gets: adding a step is one markdown file; an agent picks which steps run next from state and outcomes.

Noodle: `noodle:docs/concepts/skills.md` (7-56) makes the `schedule:` frontmatter the line between general and autonomous skills, read as prose; `noodle:docs/concepts/scheduling.md` (5-16) is the loop: snapshot, scheduler agent writes orders, validate, dispatch, worktree, merge; `noodle:.agents/skills/schedule/SKILL.md` (15-53) composes execute, quality, reflect; `noodle:mise/types.go` (42-46, 57-68) hands it `task_types`.

SIA today: Lines and Stations are data (`sia/definition.py:1-50`, `sia/station.py:1-12`), but the next step is fixed by the Line (`sia/workflow.py:889-930`); picking (`sia:kernel/picking.py:43-51`) drafts Orders when the queue is empty, off by default. Searched `sia/` and `sia:kernel/` for a `schedule` field: none.

Verdict: `needs the owner` — a model choosing what starts next changes how Orders are picked and spends plan usage unattended.

### 4. Notices from outside reach the agent that picks work — take

What a person gets: CI or another tool leaves a notice in one command; the next picking round reads it without an Order.

Noodle: `noodle:docs/concepts/events.md` (7-28) `event emit <type> --payload` appends to `loop-events.ndjson`; (45-54) the scheduler reads events as context, never commands; (66-69) keeps 200 records and puts 50 in the brief. `noodle:cmd_event.go` (27-80) validates and writes; `noodle:mise/types.go` (50-55) `RecentEvent`; `noodle:mise/builder.go` (94, 105, 165) puts `recent_events` in the brief.

SIA today: no such entry point; `sia:kernel/cli.py:74-86` lists every command, `sia:kernel/ops.py:62-72` every Kernel op; searched `sia/` and `sia:kernel/` for an event log or `event emit`: none. Picking receives materials files (`sia:kernel/picking.py:448-553`).

Verdict: `take` — a local file and a read by picking; no account, no port, nothing starts by itself, no cost.

### 5. A person can steer a working session mid-turn — needs the owner

What a person gets: interrupt a working program to say what changed, or respawn it with a short progress summary, instead of only stop or wait.

Noodle: `noodle:loop/cook_steer.go` (37-79) routes `steer` to the active session; (122-149) interrupts and sends; (152-183) fallback kills and respawns with context from (185-261). `noodle:ui/src/components/AgentFeed.tsx` (88-98); `noodle:ui/src/client/types.ts` (63-86) has `steer`.

SIA today: words reach an agent only after it asked a question (`sia:kernel/workflow_host.py:326-360`, `sia:kernel/calls.py:37-56`), or by stop and resume; console commands are fixed (`console:server/commands.py:96-121`), moves carry no message (`console:src/moves.js:12-46`), and `sia:kernel/status.py:780-802` takes no words.

Verdict: `needs the owner` — it widens what the page's link may do to a working program and needs Kernel control of a live session.

### 6. Worktrees pruned by content, worktree commands guarded at tool use — no

What a person gets: old working copies are cleaned up once their change is in, not only after a fixed age.

Noodle: `noodle:worktree/commands_cleanup.go` (152-218); `noodle:worktree/app.go` (358-381); `noodle:worktree/hook.go` (21-91); `noodle:brain/codebase/worktree-prune-patch-equivalence.md` (1-12).

SIA today: `sia:kernel/tidy.py:1-15,32,103-117` deletes copies of succeeded Runs older than 14 days; failed Runs keep theirs for `last_try` (`sia:kernel/review_copy.py:110-148`); no git runs in a work copy once an agent held it (`sia:kernel/review_copy.py:40-48`).

Verdict: `no` — git in an agent-controlled copy is the risk the Kernel avoids; tidy plus `last_try` covers the need.

### 7. Three run modes as one trust dial, with epoch-stamped effects — no

What a person gets: one setting moves a project from watching every change to letting reviewed work land.

Noodle: `noodle:docs/concepts/modes.md` (5-49); `noodle:internal/mode/gate.go` (12-58); `noodle:internal/state/state.go` (51-89); `noodle:internal/reducer/reducer.go` (344-416).

SIA today: separate switches exist: picking `auto_approve` (`sia:kernel/picking.py:43-51`), keeper off/shadow/on (`sia:kernel/keeper.py:1-19`), Kernel Line, project merge mode, `sia pause`, dispatch gates (`sia:kernel/gates.py:1-36`). Searched `sia:kernel/` for a global mode: none.

Verdict: `no` — one dial bundles owner-only settings; SIA's switches are finer and already carry caps and audits.

### 8. One canonical state, deterministic projection, versioned deltas — no

What a person gets: every screen agrees on where an Order stands, and a page catches up after missed updates.

Noodle: `noodle:internal/state/state.go` (78-157); `noodle:internal/reducer/reducer.go` (15-52); `noodle:internal/projection/projection.go` (29-70); `noodle:internal/projection/delta.go` (9-67); `noodle:brain/plans/115-canonical-state-convergence/overview.md` (11-62).

SIA today: the delivery record is append-only and feeds every view (`sia:kernel/records.py:1-10,155-173`); Run state has one owner and the Lines one ending (`sia:kernel/runs.py:1-14`, `sia:kernel/landing.py:140-160`; `docs/goal.md` item 3). The console polls `/api/desk` every five seconds while seen, about once a minute while not (`console:docs/design.md`).

Verdict: `no` — SIA has the single owner and ending; a local page needs no deltas.

### 9. A coding agent installs the tool from one document — no

What a person gets: hand a document to their own coding agent, which installs the tool and fits it to their project in one session.

Noodle: `noodle:INSTALL.md` (23-172), every step has a skip condition and is idempotent; `noodle:brain/archive/plans/114-agent-native-onboarding/overview.md` (9-47) chooses the agent as installer.

SIA today: `sia:kernel/start.py:1-14` reads the home each time so a rerun carries on, asks at a terminal and stops without one (`sia:kernel/questions.py:27-43`); `sia:kernel/onboard.py:1-22` is idempotent with `--dry-run`; README install is one line, no account.

Verdict: `no` — SIA's installer is code that asks and tests itself; an agent document would drift.

### 10. A context-window gauge with warning colors — no

What a person gets: an early warning, green then accent then red, that a session's context is filling up.

Noodle: `noodle:internal/snapshot/types.go` (71-73); `noodle:internal/snapshot/snapshot_builder.go` (16, 188-223); `noodle:ui/src/components/ContextPanel.tsx` (22-30, 140-181).

SIA today: the console shows the current and last steps (`console:src/views.js` 240-247) and token, processor and memory meters (`console:src/meters.js` 64-90) from `kernel/state/token-log` (`sia:kernel/agents.py:2303-2325`); no context percentage.

Verdict: `no` — Noodle adds each turn's input tokens over the session and divides by a fixed 200,000, clamped at 100%, which is not how full the context is.

## 3. Orders

Two Orders follow, each self-contained issue text. Both take Noodle's MIT material with its copyright line, Copyright (c) 2026 Lauren Tan. A scheduled `meditate` and `ruminate` stay out of Order 1: lesson edits come as reviewed changes, a person may edit the lessons file, and chat history lies outside the sandbox.

### Order 1 — SIA's own part

**Title:** The next Run reads what the last one taught, so faults stop repeating

What to build:
1. Take brainmaxxing's learning text in SIA's words (Order, Line, Station, Run, implementer, reviewer, Program), with no agents' characters or names, keeping its copyright line and sources: `brainmaxxing:.agents/skills/reflect/SKILL.md` (1-60), `brainmaxxing:.agents/skills/brain/SKILL.md` (35-48), `noodle:.agents/skills/reflect/SKILL.md` (35-60), `brainmaxxing:.agents/skills/meditate/SKILL.md` (19). It tells the reviewer at wrap-up what counts as a lasting lesson, to check `docs/agents/lessons.md` first and update an existing item rather than duplicate, and to drop low-signal notes.
2. On the default Line, make wrap-up the retrospective that confirms a lesson (`sia/kickoff.py:189`, `sia/workflow.py:1279-1315`). After the verdict the reviewer reviews this Run for lasting lessons and writes at most one `lesson` in `.sia/result.json` as `{"rule", "why", "check"}` or none. `rule` is one sentence; `why` says why it holds; `check` names the command, test or other check that holds it, or is empty when it needs judgement. When a check can hold it, the follow-up asks for that check rather than prose, as `CODING_STANDARDS.md:21-27` and `docs/agents/lessons.md:3` require.
3. In `sia/workflow.py`, a wrap-up result with `lesson` becomes one `file_issue` Kernel request (op in `kernel/ops.py:62-72`): title at most 70 characters naming what future Runs avoid; body holding `rule`, `why`, `check` and that this Run's retrospective confirmed it. At most one per Run; no `lesson` keeps today's path. That follow-up is what later adds an item to `docs/agents/lessons.md` or its check as a reviewed change; this Order edits neither the lessons file, its header nor items 1-5.
4. Tests under `sia/tests/`: a replayed history through `sia.workflow.decide` ends in one `file_issue` op when the wrap-up carries `lesson`, with title and body above; without `lesson` it ends as today; a second lesson files nothing more; the wrap-up prompt carries the retrospective instruction; golden and pinned tests (`sia/tests/decide_golden.json`, `sia/tests/test_kickoff.py`, `sia/tests/test_workflow.py`) change only for the default Line, and Line package prompts stay unchanged (`sia/tests/unchanged_instructions.json` byte for byte the same).

What stays: `docs/agents/lessons.md` header, items 1-5 and their tests; the Kernel and its ops; pinned pstack and mattpocock skills; a scheduled `meditate` and `ruminate` stay out; the change-note form.

When done: `python3 -m unittest discover -s sia -t .` passes; the new cases pass; a replayed wrap-up with a lesson yields one `file_issue` request whose body carries `rule`, `why`, `check`; without lesson it is unchanged; no Noodle file is copied in beside the note of its source.
Serves: section 3 item 1 of `docs/goal.md` (Keep running unattended: always on, self-resume, the guard rolls back by itself) — a fault recorded once stops recurring, so fewer Runs fail in a row. Belongs to: SIA's own part (`sia/kickoff.py`, `sia/workflow.py`).

### Order 2 — Kernel

**Title:** `[Kernel]` SIA takes a notice from outside and the picking Run reads it

What to build:
- A Kernel command `sia event emit <type> [--payload <json>]` appending one line (time, type, payload) to a Kernel-owned log, for example `kernel/state/outside-events.ndjson`. Invalid JSON ends with code 2 and a plain message, writing nothing; the log keeps the last 200 lines. Take shape and validation from `noodle:cmd_event.go` (27-80), carry its cases from `noodle:cmd_event_test.go` to Python, keep Noodle's copyright line and name the sources.
- Each picking round's materials (`kernel/picking.py:448-553`) get `outside-events.md` with the last 50 lines as data under the data rule; take retention from `noodle:docs/concepts/events.md` (7-28, 45-54, 66-69) and the brief field from `noodle:mise/types.go` (50-55), `noodle:mise/builder.go` (94, 105, 165).
- `sia status --all` lists the last few outside events, marked as notices from outside. An emitted event starts no Run, spends nothing, changes no picking or approval rule.

What stays: no listener, webhook or server; no session event channel; no automatic trigger; picking stays off unless enabled; approver rules, limits and `kernel/ops.py:62-72` stay; steering stays out.

When done: Kernel tests pass, including cases carried from `noodle:cmd_event_test.go`: a valid emit writes one JSON line; invalid JSON exits 2 and writes nothing; only the last 200 lines stay; materials include the last 50 in `outside-events.md` marked as data; a round with no events is unchanged; an emit alone starts no Run. The static gate passes, and a person sees it by emitting one event and running `sia status --all`.

Serves: section 3 item 1 of `docs/goal.md` (Keep running unattended: always on, self-resume, the guard rolls back by itself) — SIA hears outside news without a person filing an Order. Belongs to: the Kernel.
