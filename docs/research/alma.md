# Alma: what SIA should take

## 1. Commit, date, what was not read

- Alma `0361cbab4fc17b6476458537a87e5858afca1fcd`, 2027-01-02 UTC, outside work copy; no Alma file here, none run.
- SIA Kernel `4193505f50e14aa3e3580abde3cf015fdd74f5e1`, console `5e7aa58be45adde000953d2322000d1abed0a23a`, 2027-01-02; repo at start.
- `alma:`/`sia:`/`console:` = Alma/Kernel/console; plain = this repo.
- Read: docs below; `postmortem/README.md`; `scripts/postmortem-{check,generate}.ts`; `server-go/internal/{autopilot,board,inbox,lead,swarm,herdr,screenlive,server}`; `desktop-native/internal/app/ux22_awake*.go`; `desktop-native/third_party/mygo/{power.go,internal/*/power.go}`; `website/docs-src/guide/*`, `features/herdr.md`.
- Not read: 884 postmortem files; most `desktop-native/`, `electron/`, `ios-native/`, `android-native/`, `relay-server/`, `shared/`, `eval/`, `website/`, `server-go/`; no Alma issue/PR.

## 2. What Alma does better

### A1. A passing check is proved; unproven work goes to review, then the person

- **Gets:** proven checks trusted; unprovable ones get review, then person.
- **Alma:** `alma:server-go/internal/autopilot/{proof.go:14-30,27-55,60-102,208-303;service.go:821-840,901-948,1018-1026;gitops.go:63-99;autoverify.go:436-460;proof_test.go:168-194}`; `docs/board-autopilot.md (339-343)`.
- **SIA today:** `sia:kernel/project_flow.py:433-454`, `sia:kernel/candidate_checks.py:842-918` judge only exit code (`version_flow.py:536-563` too); `README.md (77-81)` says tests are project files Implement may edit. Searched `sia:/kernel/` for `proof`, `fails without`, `frozen`, `mutable`, `scope guard`: none besides `compare_tests` (`kernel_line.py:1215-1288`) and `.github/` shape (`project_tree.py:1525-1534`). Research-only `docs/research/` skips self-change check and lands (`version_flow.py:53-56,223-226,565-572`; `sia:tests/test_landing_rules.py:189-202`).
- **Verdict:** `take` - proof, frozen checks and the review/person fallback keep valid unproven work deliverable.

### A2. A PR left by a Run is followed to its CI result; failures come back

- **Gets:** failing PR checks return to work with bounded escalation.
- **Alma:** `alma:server-go/internal/lead/pull.go:20-35,54-57,249-265,611-651,682-780`; `herdr/{prs.go:77,102-135;pull.go:38,132-165}`; `docs/lead.md (136-164)`.
- **SIA today:** `sia:kernel/project_flow.py:399-402` opens a PR and ends the Run when `merge_projects` false; `github_channel.py:796-807` asks state only; `console:server/github.py:150-154` asks `state, mergedAt, closedAt`; `console:src/desk-issue.js:27-33` treats any open PR as waiting. Searched `statusCheckRollup`, `check_suite`, `mergeStateStatus`, `ci_failed` in `sia:`/`console:`: none outside pstack.
- **Verdict:** `take` - uses existing `gh` and closes a silent failure path.

### A3. A question at the end of an agent's reply is a decision, not a dead turn

- **Gets:** an agent ending "A or B?" shows in inbox with choices instead of failing idle.
- **Alma:** `alma:server-go/internal/server/inbox_prose.go:1-9,31-62,92-123`; `docs/inbox.md (55-74)`.
- **SIA today:** questions reach inbox only via `.sia/question.md` (`sia/kickoff.py:86-89`; `sia:kernel/workflow_host.py:286-307,365-386`). `workflow_host.py:279-303` accepts only a JSON next step; else `sia/workflow.py:1094-1102` warns and fails after `MAX_IDLE_TURNS = 2` (`workflow.py:46-47`). `sia:kernel/inbox.py:156-190` has no plain-text reader.
- **Verdict:** `take` - channel and inbox exist; a bounded reader at the reply end is enough.

### A4. One inbox separates decide from read, orders by waiting, remembers seen and later

- **Gets:** page leads with decisions, counts only them, ignores looked-at, defers.
- **Alma:** `docs/inbox.md (12-19)`; `alma:server-go/internal/inbox/item.go:12-17,160-194`; `server/inbox_routes.go:34-94`.
- **SIA today:** `sia:kernel/inbox.py:156-190` gives one flat list plus `decided`, `handed_up`; `decision.py:171-173,219-244` has only open/answered/withdrawn and `withdraw`, no seen/later. Console builds waiting from inbox and handed-up (`console:src/desk.js:98-107`); title counts all `needsYou` (`console:src/work.js:22-23`, `main.js:266-267`). Searched `later`, `seen`, `read_at` in `inbox.py`/`decision.py`: only text helper `seen()`.
- **Verdict:** `take` - split, decision-only count and seen/later keep the list usable as it grows.

### A5. The computer is kept awake while agents work, not the display

- **Gets:** long Runs survive idle sleep; display may sleep.
- **Alma:** `alma:desktop-native/internal/app/ux22_awake.go:12-24,49-75,97-158` (working reply/agent holds; waiting for user not; 45s settle; release on close); system-only holds `desktop-native/third_party/mygo/{power.go:61-78,internal/{darwin,windows,linux}/power.go}` (MyGo MIT, `Copyright (c) 2026 MyGo contributors`, `mygo/LICENSE:1-3`); tests `ux22_awake_agents_test.go:106-227`, `ux22_awake_test.go:10-43`; `website/docs-src/features/herdr.md (49)`; `docs/board-autopilot.md (358)`. (`screenlive/awake.go:1-16` is separate phone display wake, not this.)
- **SIA today:** searched Kernel, console, this repo for `caffeinate`, `pmset`, `systemd-inhibit`, `PreventUserIdle`, `SetThreadExecutionState`, `keep awake`: none. Service job only restarts `serve` (`sia:kernel/service.py:168-183`); `sia:docs/operator-guide.md (384)` says page sleep time not counted, not prevention.
- **Verdict:** `take` - lifecycle and platform holds are small, proven and serve always-on work.

### A6. A long turn is interrupted and salvaged before it fails the Run

- **Gets:** a stuck long turn is interrupted after a budget, edits kept.
- **Alma:** `alma:server-go/internal/autopilot/service.go:1858-1878`; `autopilot/core.go:25,350-357`; `docs/board-autopilot.md (356-357)`.
- **SIA today:** calls time out after 30 min (`sia:kernel/limits.py:30-32`) and timeout fails the Run (`step.py:282-285`); `sandbox_run.py:181-193` watches stop/time/timeouts then kills the group. Searched `interrupt`, `Esc`, `SIGINT` in `launcher.py`, `agents.py`, `supervisor.py`: no turn interrupt; calls non-interactive unlike Herdr panes.
- **Verdict:** `needs the owner` - interrupting sandboxed agents needs a Kernel interaction model.

### A7. An indexed record of past incidents is checked before a release

- **Gets:** releases checked against earlier mistakes, citing incidents/lessons.
- **Alma:** `postmortem/README.md (207-258)`; `alma:scripts/postmortem-check.ts:12,68-110,123-199`; `scripts/postmortem-generate.ts:103-120,162-239`.
- **SIA today:** `docs/agents/lessons.md (1-9)` has five hand-written lessons checked by `sia/tests/test_lessons_premise.py:1-55`; no incident corpus or script (searched `postmortem` in `sia/`, `docs/`: research notes, pstack only).
- **Verdict:** `needs the owner` - scripts need a paid model API key and send diffs to that service.

### A8. A lead conversation splits work across threads and reports one digest

- **Gets:** a large goal splits among workers with own contexts/copies; evidence reported; one digest.
- **Alma:** `docs/lead.md (5-22)`; `alma:server-go/internal/lead/service.go:1237-1294,1748-1938,2018-2136`; `lead/ask.go:1-9,43-65`.
- **SIA today:** one implementer plus reviewer per Run (`sia:kernel/parallel.py:8-10`); splitting into Orders is person-approved spec/tickets (`order_ops.py:301-365`; `sia/workflow.py:429-434`). Searched `lead`, `spawn`: no directing conversation or handoff.
- **Verdict:** `needs the owner` - a directing conversation that starts and steers Runs changes SIA's Lines-and-Stations model.

## 3. Orders

### Order 1
**Title:** `[Kernel] A check that proves nothing goes to review, then the person`
**Body:**

Serves priority 7 of `docs/goal.md` section 3 ("Easy for others to install and use."). Belongs to: **Kernel**.

Build:
1. When a project or own-part check passes, remove the code change (keep check and bootstrap files as Alma's `keep` list does), rerun the same check in the sandbox, restore the candidate exactly. Record `fails_without`, `passes_without`, `own_files` or `unknown` (`alma:server-go/internal/autopilot/proof.go:14-30,60-102`).
2. Classify changed paths as check files or code as Alma does (`proof.go:208-303`): test folders/names, check runners/configs, files the check names. Only check-file changes are `own_files`, not proof.
3. Only `fails_without` is proven and delivers as today. Other proofs are never failed or silently delivered: enable the existing review station with Alma's unproven-check criteria (`proof.go:27-55`); pass delivers and records proof, fail returns to Implement within the existing limit. If no review answers, hold the Run for the person before landing (`service.go:935-947,1018-1026`; `proof_test.go:168-194`).
4. Before the check, refuse changes to frozen check paths naming them (`alma:server-go/internal/autopilot/gitops.go:63-99`, `autoverify.go:436-460`, `docs/board-autopilot.md (339-343)`). Frozen paths apply to project Runs; SIA's own part may opt out for test edits but keeps proof. Kernel Line `compare_tests` unchanged.
5. Keep the research-only class (`docs/research/` candidates skip the self-change check and land, `sia:kernel/version_flow.py:53-56,223-226,565-572`; `sia:tests/test_landing_rules.py:189-202`) and documentation-only work deliverable: `passes_without` sends them to review/person, never rejection; inert path stays.
6. Copy from `alma:server-go/internal/autopilot/proof.go`, `gitops.go`, `service.go:901-948,1018-1026`, `autoverify.go:436-460`; keep Alma's copyright line (MIT, `Copyright (c) 2025-2026 yetone`).

Stays: registered check is the only test command; Kernel Line checks and bug-fix `BUILDER_REPRO` remain; no new account, dependency or model call beyond existing review.

Done when: Kernel tests show `fails_without` as today; `passes_without`/`own_files`/`unknown` go to review, pass delivers, fail returns, no review holds for the person and never auto-merges; research-only still lands; frozen touch refused before the check naming it; all tests pass.

### Order 2
**Title:** `[Kernel] Failing PR checks come back before the person is asked`
**Body:**

Serves priority 1 of `docs/goal.md` section 3 ("Keep running unattended: always on, self-resume, the guard rolls back by itself."). Belongs to: **Kernel**.

Build:
1. For a project Run leaving a PR (including `merge_projects` false), record PR number, URL, head, state, and read it with `gh`: `state, mergeable, reviewDecision, statusCheckRollup` (`alma:server-go/internal/herdr/pull.go:38,132-165`; `herdr/prs.go:77,102-135`).
2. Roll checks up to `failure`/`pending`/`success`/empty with Alma's `checkState`/`rollUpChecks` and state rules (`alma:server-go/internal/lead/pull.go:20-35,54-57,249-265`): failure is `ci_failed`; changes requested, conflict or failed check waits with that reason; merged/closed settles. Never merge when `merge_projects` is false.
3. When a finished Run's PR checks fail, send it back to Implement with failed check names and read-the-run commands using `fixPrompt` (`alma:server-go/internal/lead/pull.go:648-651`), bounded by `fixStep` (`pull.go:611-646`): at most 3 returns, none for failures older than a day, no second when head unchanged and quiet, reset on pass; after the limit record why and leave to the person.
4. Copy from `alma:server-go/internal/lead/pull.go`, `herdr/prs.go`, `herdr/pull.go`; keep Alma's copyright line (MIT, `Copyright (c) 2025-2026 yetone`).

Stays: `merge_projects`, branch pushing, existing checks, the page repo, never merging a PR left to the person unless configured.

Done when: fake-GitHub tests cover pending/failure/success/merged/closed, one hand-back and stop after 3 or no new head, reset on pass, states/reasons in Run records and exports, and all tests pass.

### Order 3
**Title:** `[Kernel] A question at the end of a reply reaches the person`
**Body:**

Serves priority 6 of `docs/goal.md` section 3 ("The console becomes the front door: place an Order, answer a question, stop and resume."). Belongs to: **Kernel**.

Build:
1. After a successful agent call with no `.sia/question.md` and no structured next step, read the reply end as `alma:server-go/internal/server/inbox_prose.go:1-9,31-62,104-123` and `docs/inbox.md (55-74)` do: cheap marker check first, then only if matched ask the model via the Kernel's existing triage/model path with caps. Parse JSON conservatively: `waits` true only if the agent cannot go on without the person; at most 3 questions, 6 options, length caps, message language.
2. If `waits` is true, record a real inbox question with line and options, keyed `prose:<attempt>@<reply time>` so restart or second look never asks again; its answer reaches the same Run/session as `.sia/question.md`; dismiss marks read; stale answers after the Run moved on are refused. No model or no question keeps today's idle warning and `MAX_IDLE_TURNS`.
3. Retry unreadable model results after 1, 5 and 30 minutes then leave the reply as something to read (`inbox_prose.go:46-48`).
4. Copy prompt, bounds, retry waits and parser from `alma:server-go/internal/server/inbox_prose.go`; keep Alma's copyright line (MIT, `Copyright (c) 2025-2026 yetone`). Adapt inbox wording only; no new provider or account.

Stays: `.sia/question.md` path, console and inbox shape, triage rules, idle failure limit when no question.

Done when: fake-model tests cover `waits` true/false/unparseable and retries, a plain-text question makes one item with options and no duplicate after restart, its answer resumes the session, stale answers refused, no model keeps today's behavior, and all tests pass.

### Order 4
**Title:** `[Kernel] A long run is not cut short when the computer goes idle`
**Body:**

Serves priority 1 of `docs/goal.md` section 3 ("Keep running unattended: always on, self-resume, the guard rolls back by itself."). Belongs to: **Kernel**.

Build:
1. While any Run has an agent call in progress, hold an idle-system-sleep assertion; release when no call is active, the Run waits for the person, or the supervisor exits. Copy Alma's activity rule, settle grace and close release from `alma:desktop-native/internal/app/ux22_awake.go:49-75,97-158`: waiting for the user does not count; outlast the last activity briefly (45s) so between-tool-call flicker does not drop the hold; release on close (`ux22_awake.go:128-141`). Mirror tests `desktop-native/internal/app/ux22_awake_agents_test.go:106-227`, `ux22_awake_test.go:10-43`.
2. Holds must be system-only (display may sleep), as Alma calls `KeepAwake(reason, false)`: macOS `NSProcessInfo beginActivityWithOptions:` idle-system-sleep-disabled (`alma:desktop-native/third_party/mygo/internal/darwin/power.go:33-48`); stdlib `/usr/bin/caffeinate -i -w <pid>` gives the same system-only hold unless an Objective-C bridge is used. Windows `PowerCreateRequest`/`PowerSetRequest` `PowerRequestSystemRequired`, cleared/closed on release (`internal/windows/power.go:71-95`), no display. Linux XDG portal `Inhibit` `inhibitSuspend` (4), else freedesktop `ScreenSaver.Inhibit` (`internal/linux/power.go:35-68`); where no stdlib-safe call exists, do nothing and say so.
3. Hold once per active supervisor or a shared counter releasing only when no active Run remains; never idle or waiting. Helper failures are logged and harmless.
4. Copy lifecycle and platform logic from `alma:desktop-native/internal/app/ux22_awake.go` (Alma, MIT `Copyright (c) 2025-2026 yetone`) and `desktop-native/third_party/mygo/{power.go,internal/{darwin,windows,linux}/power.go}` (MyGo, MIT `Copyright (c) 2026 MyGo contributors`, `mygo/LICENSE:1-3`); keep each source's own copyright line.

Stays: service manager job, display/lid behavior, existing stop and limits, no new account or dependency.

Done when: Kernel tests show the hold taken at call start and released at call end/pause/exit, survives a done-then-working flicker via settle grace, absent while idle or waiting, helper failure does not fail the Run, platform mapping tested, and all tests pass.
