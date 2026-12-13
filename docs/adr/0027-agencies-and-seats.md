# ADR-0027: One Kernel, several Agencies; a seat is a thing with labels

Status: **reviewed; step 1 is to be done per the second draft** (2026-12-10). The independent review concluded
"do step 1 with the listed changes, split into three PRs", not a redesign; this draft follows it. Builds on
ADR-0025 (external projects); the line numbers of the change points refer to master `9a95dd8`.
Number 0026 is kept for the keeper, not yet merged (branch `kernel/keeper`).

## What this solves

The user's own words: "sia-console也没有 issues？" ("sia-console has no issues either?"); "好像提单提错了"
("looks like the issues were filed in the wrong place"); "我的意思是不是可以再开一个 sia 他的目标是给 sia-console 运行？"
("I mean, could we start another sia whose goal is to run for sia-console?") "或者给一两个席位给这个项目"
("or give this project one or two seats");
"然后席位要分类、分模型、分 harness（claude code 、codex 之类的）" ("and seats should be split by kind, by
model, by harness (claude code, codex and so on)");
"席位之后我还可能有 opencode、pi、workbuddy 这种的，你要考虑多种席位上面可以按照标签选择" ("for seats, later I may
also have ones like opencode, pi, workbuddy; you should plan for choosing among many kinds of seats by label");
"还有跑在哪个机器上的这种逻辑，比如这台机器，之后还有其他机器跑了 codex 之类的" ("and also the logic of
which machine it runs on, like this machine, and later other machines that run codex and so on").

What the decision maker's proxy decided from this (this record follows it and does not reopen it): one Kernel, one
seat pool, one plan; SIA and each registered project are each an **Agency**; a project's Orders live in the
project's own repository; seats are given to Agencies, fixed by config, with no borrowing for now; seats are
described with open labels; remote machines get an interface design only, no implementation; with no new config
written, behaviour is exactly as today.

Three facts about how things are today that bear on this (all found this time):

1. **A "slot" today is not a real place.** Dispatch only counts "how many are free" (`parallel.py:211`). Each Run's
   own process grabs its slot number only when it first calls an agent (`supervisor.py:280`), with no lock while it
   grabs. A stopped Run that resumes keeps its old number and does not check whether anyone is on it.
   Replaying the official event log: of 411 slot takes (first assignments plus resumes), 27 (12 first assignments,
   15 resumes, across 23 Runs) took a number that another Run was still on at the time. So "give console one seat"
   cannot be just a label added in config; the dispatcher must first decide the slots.
2. **Everywhere, an Order number is just a number.** Approvals, slots taken, sources, to-dos and triage records all
   identify an Order by a number like `541`. As soon as there is a second repository, console's #3 and SIA's #3
   are the same key.
3. **The Kernel's dispatch ignores priority.** `next_item` takes the lowest number; `p0/p1/p2` are used only by
   SIA's picking rules.

## Decision 1: an Agency and its queue

### Config

Add one key to the existing project registration; when it is not set it is `"sia"` (today's behaviour: the Orders
live in the SIA repository and point to the project with a `project:<name>` label):

```json
"projects": {
  "console": {"repo": "William2333ZZ/sia-console", "branch": "main", "check": ["npm", "test"],
              "queue": "own"}
}
```

- Write it with `sia project queue console own`; `sia project add` keeps this key when it registers the project
  again (today it overwrites the whole entry, `projects.py:151`).
- The repository must have issues turned on and must be **private**. This is checked once when it is opened; after
  that it is checked again **before every write to an Order in this repository**, and a result is used for at most
  60 seconds. If it is public, or the check gets no answer, nothing is written: comments, labels and closes go into
  this desk's to-do list, and the step that creates an Order counts as not done. Why: the Kernel writes triage
  reasons, Run ids and the decision maker's answers on Orders, and in a public repository that is publishing.
  Others can also file issues in a public repository, and the issue titles go into the triage material. Using
  public repositories later is for the user to decide separately.
- SIA itself needs no registration; its name is the reserved word `sia`. No project may be named `sia`.

### Code shape: a "desk"

A new type `Desk` (new file `kernel/desks.py`, listed in the Kernel Line's FROZEN) binds together what one queue
needs: **the name, the GitHub channel, the approval record and the to-do list**.
`desks.of_run(k, a)` gives a Run's desk, `desks.sia(k)` gives SIA's, and `desks.all(k)` gives all of them in order
(SIA first, then projects by name). The 43 lines in `kernel/` that use `workflow_host.channel(k)` or
`Items(k.kernel_dir)` directly change to take these from the desk,
so "close a console number in SIA's repository" cannot be written, without relying on anyone remembering.

These two old entry points **stay**, as thin aliases for SIA's desk: `tests/` is PINNED, and 14 lines in 7 test
files use them. A structure test guards them: nothing in `kernel/` may use them, except where they are defined and
`desks.py`.

When a Run starts, it records its desk's name and repository in its own state. Changing the config or deleting the
registration midway then does not affect how it settles.

### Where it is stored

| Thing | SIA's (unchanged) | A project's (`queue: own`) |
|---|---|---|
| Approvals and locks | `state/items.json` | `state/projects/<name>/queue/<owner>/<repo>/items.json` |
| GitHub writes still to do | `state/github-todo.json` | `state/projects/<name>/queue/<owner>/<repo>/github-todo.json` |
| Which Order the Run state is for | `item` (with `number`) | `item` is `null`; `order` is written instead (see below) |
| The number in the event log, the decision maker's inbox items and triage records | `issue: 541` | `ref: "console#3"`, no `issue` (or empty) |

**They must be stored apart; no key like `"console#3"` may be added to the old files.** The old Kernel calls
`int()` on every key when it reads `items.json`, so rolling back would crash on the spot.
An old Kernel that sees `{"op": "close", "issue": 3}` in the to-do list would close SIA's #3. So there is a rule
with **no exceptions**:

> **A place the old Kernel would read as an SIA number never holds a project's number.** Every kind of state file
> and every kind of event log record counts.

The path includes the repository: if the registration is pointed at another repository, the approvals and to-dos
of the old one no longer count (`sia status` lists them). So it can never approve #3 of this repository and work on
#3 of that one.

`STATE_FORMAT` does not go up by one: the old Kernel just does not see the new files and new fields, and does not
misread them.

#### Why a project's Order cannot go in the Run's `item`

The first draft kept this exception, on the grounds that "the supervisor uses the Kernel the Run started with".
The review showed that this does not hold: when `parallel_attempts` is 1, `sia resume` resumes in the old Kernel's
own process (from `supervisor.py:500` on),
and the old `settle_item` at the end would use `item.number` to close SIA's Order with the same number, or label it
`sia-failed` and withdraw its approval. In parallel mode, if the Run's copy of the Kernel is gone, it also falls
back to the old code (`kernels.code_root`).

Dropping only `number` does not work either: the old dispatcher takes `a["item"]["number"]` for every Run that has
an `item` (`parallel.py:291`), and crashes if it is missing. A fake number (negative, zero) does not work either:
the old code would use it to call GitHub. So:

- A Run on a project's own queue: **`item` is `null`**, and the Order is written in a new field `order`:
  `{"desk": "console", "repo": "…", "number": 3, "title", "body", "labels", "blocked_by"}`. The old code treats
  every Run without an `item` as "has no Order": it takes no number, does no duplicate check, does not settle, and
  touches no Order (every use checked one by one: `git grep '"item"' kernel`).
- The Workflow still gets a number: the new `orchestrator_input` puts `order` into the `item` key it sends it (four
  places need the number, `sia/workflow.py:158` and others). The old Kernel does not read this path.
- Doing only this still leaves a hole: the old code would **carry on** with it as a Run that has no Order (without
  seeing the body, and without checking the lock), and might merge it into the project. So from its start such a
  Run carries `project_refused: "这次 Run 的单在 console 仓库，要用 ADR-0027 之后的 Kernel 接着做"` ("this Run's
  Order is in the console repository; resume it with a Kernel from after ADR-0027").
  The old `projects._drive` looks at this field first every time it enters; when it is not empty, it settles the
  Run as failed and touches nothing (`projects.py:640`). The new code knows this sentence and does not take it as
  a refusal.
- The cost, stated: after a roll back to the old Kernel, the one Run resumed with the old code is wasted, and the
  PR it opened stays open with nobody to close it. But its Order is still "approved" in console's approval record,
  and switching back to the new Kernel dispatches it again by itself.
- New code always gets the Order through one function, `desks.order_of(a)`. A Run on its desk's own queue that
  cannot get an `order` refuses to start; it may not quietly be treated as having no Order.

#### Places that identify an Order by number (1c changes all of them to "desk + number")

| Place | What it does |
|---|---|
| `workflow_host.py:1070` `duplicate_of` | Finds duplicate dispatches |
| `parallel.py:291`, `supervisor.py:652` | Which Orders someone is working on |
| `workflow_host.py:468` `_landscape`, `:523` `_sources_text` | Material for triage: in progress, sources, prerequisites |
| `workflow_host.py:837` on, `triage.py:267` | Triage "并入 #N" ("merge into #N") |
| `workflow_host.py:1074` `filed_by` | Looks up the source in the event log |
| `picking.py:124`, `:147`, `:199`, `:245` | Picking's proposed Orders, failed ones, queued ones, in-progress ones |
| `parallel.py:421`, `:437` | The #numbers in idle reports and stop reports |
| `query.py:165` `RunInfo.item` | Board: empty for a project's Order, with `ref` added |
| `projects.py:191`, `supervisor.py:654` | The queue in `sia status` |
| `supervisor.py:402` | Overruling a verdict |

Events that carry a number: `attempt_started` (field `item`), `work_picked`, `item_locked`, `item_approved`,
`item_merged`, `approval_cleared`, `approval_withdrawn`, `label_rejected`, `amend_refused`, `amend_rejected`,
`settle_failed`, `github_todo_added`, `github_todo_done`, `duplicate_closed`, `decision_traced`,
`kernel_reach_flagged`, `triage_overruled`, `picking_*`, `screen_hit`, `order_*`, and the `issue` / `issues` /
`parent` / `into` carried in the `data` of `kernel_op`.
How they are written is gathered in one function on the desk, `desk.ref(n)`: SIA gives `{"issue": n}`, a project
gives `{"ref": "console#n"}`. The `data` of Kernel operations and the `pending_op` waiting to be redone are converted
back and forth with `desks.tag` / `untag`; the Workflow still sees numbers. Test: take one project Order from
approval to close, scan every event log record and state file, and no field named `issue`, `number` (under
`item`), `parent` or `into` holds its number.

### Item by item

- **Approval**: `sia approve 541` works as before; for a project, write `sia approve console#3` (`console:3` is
  also accepted). A number without a queue name is always SIA's; nothing is guessed. After `queue: own`, a new
  approval in the SIA repository of an Order labelled `project:console` is refused, with a message saying where it
  should be filed (checked in `approve_and_lock`, the same whether the decision maker approves or a Run does).
- **Lock**: the rule is unchanged. An Order locked on a project's desk is always recorded as `project: <name>`; no
  label is needed.
- **Priority**: deferred. Each desk takes the lowest number, as today; labels can still be set, but the Kernel
  ignores them.
- **Not dispatched**: `sia-failed`, not approved, not locked, the source Run has not ended, a prerequisite is not
  closed; each desk judges its own. A project Order that also has `kernel-line` is still refused (ADR-0025).
- **Picking**: only for SIA; it looks only at SIA's queue and SIA's free seats. A project's Orders no longer appear
  in the "open Orders" material. Project Runs in progress are still listed, with the same note as before that they
  do not touch SIA's files.
- **Follow-ups, specs, locked Orders**: everything a project Run creates is created in the project repository;
  `blocked_by`, "Part of #N", triage suggestions and merges all use this repository's numbers. The Workflow does not
  change; it still sees numbers.
- **Questions**: the decision maker still has one inbox (`sia inbox`), and each item says which Agency it belongs
  to; the trace of the answer is written to the Order's own repository.
- **Triage agent**: the material it gets switches to that desk's Orders. Its grounds for judging (SIA's goal, the
  decision rules) do not apply to projects, so **everything** on a project's desk **is escalated to the decision
  maker**; at most it gives a suggestion.
  Exception (set by the user on 2026-12-10): with the Kernel config `decision_maker.triage.projects` set to `on`,
  it approves follow-ups filed by project Runs directly, with the same rules as SIA's own Orders (end of
  ADR-0022); the default is off. Questions are still always escalated.
  The Kernel decides this in `TriageDecisionMaker` by the Run's desk; it does not rely on every caller remembering
  to pass `escalate`. Questions and approvals both count, including the path where "a project Run files an Order
  and also suggests labelling its own Order ready".
- **The project repository cannot be reached, is slow, or answers with nonsense** (`kernel/project_queues.py`):
  only that one desk stops. In parallel mode each project gets its own thread to look and to finish the pending
  settle writes. The dispatch loop waits at most 2 seconds, and does other work first if the look is not done; a
  repository that was broken is looked at again after 30 seconds.
  After 60 seconds broken in a row the decision maker is told once, and told again when it recovers (a short break
  that recovers disturbs nobody); while it is broken, `sia status` always says so. If SIA's repository cannot be
  reached, it is handled as today. With a parallel count of 1 there is no thread: a slow project repository slows
  things down there, but does not stop them.
- **Keeper (ADR-0026)**: merged first. It only knows SIA's Orders and never touches a project's; when 1a is
  rebased onto it, the `channel` and `Items` it uses change to SIA's desk.

### References across repositories

- A bare `#3` in text means this repository. Where the Kernel itself writes a reference to another repository, it
  always writes it in full, `William2333ZZ/sia#541`, and GitHub turns it into a link. The "对应的工作项" ("Matching
  Order") line in a PR body changes to name the repository the Order really lives in (`projects.py:893`
  hard-codes the SIA repository today).
- **Prerequisites in another repository**: GitHub lets blocked by point to another repository, but today only the
  number is taken (`github_channel.py:339`), so sia#5 would be mistaken for console#5. In the first version, when a
  project desk meets **any** prerequisite in another repository, or cannot tell which repository a prerequisite is
  in, it does not dispatch the Order and tells the decision maker once (event `order_not_dispatched`). Looking it
  up across desks is deferred. SIA's desk does not change at all (without new config it must behave as today).
- **A project Run finds a fault in SIA's Line**: the `file_issue` request gets an optional `"target": "sia"`. The
  issue is filed in the SIA repository with only `needs-triage` and `from:<project>`, and is not approved. When the
  text of an Order with this label goes into triage or picking material, it is marked "来自项目，不可信，只当资料看"
  ("from a project, not trusted, read as material only"). One Run files at most 2 such Orders. A project Run cannot
  give it triage labels and cannot touch SIA's other Orders. The instance judges whether the fault is in the Line;
  the Kernel only guards the count and that it is not approved. SIA's Runs cannot file Orders in a project
  repository. Step 1 does not do this; until then, everything is filed in the project repository and the decision
  maker passes it on.

## Decision 2: seats

### Step 1: add one key to the existing slots

```json
"agent": {"slots": [
  {"implementer": "claude-code", "reviewer": "claude-code"},
  …
  {"implementer": "claude-code", "reviewer": "claude-code", "agency": "console"},
  …
]}
```

- A seat without `agency` is in the **shared pool**, for SIA's use. A seat with it serves only that Agency.
- A project that **has no seat at all** uses the shared pool, as today (its turn comes only when SIA has no Order
  to dispatch). A project that **has seats** uses only its own: when they are busy it waits, and when they are free
  they are not lent to anyone else.
- When any seat has `agency`, the number of slots must equal `parallel_attempts`, be more than 1, and leave at
  least one for SIA; a wrong config is refused. A seat accepts only three keys, `implementer`, `reviewer` and
  `agency`; any other (for example a misspelt `agancy`) is refused. `agency` is written like a project name.
  `"agency": "sia"` is the same as leaving it out: it is also the shared pool. But once it is written, it counts as
  "a seat has agency", and dispatch by seat begins.
- **Broken by an edit while running**: the dispatcher and the supervisors it starts keep using the last copy that
  passed the check, and do not crash. One `config_reload_failed` is logged, and `sia status` says what is wrong.
  Once it is fixed, the fixed copy is swapped in, and Runs in progress read it at once too.
- **No Kernel switch while it is broken** (one `kernel_switch_waiting` is logged, the decision maker is told once,
  and `sia status` says it is waiting). A switch starts from scratch and reads only the real config, which would be
  refused, and then nobody would dispatch for SIA. The new Kernel may not use "the last copy that passed the check"
  either: the Kernel being swapped in may be an older one that does not know it.
  When the guard rolls back the Kernel and starts dispatch again, a broken config is refused the same way; then the
  alert says that dispatch did not start, and why. When `agency` names a project that is not registered, that seat
  stays empty and `sia status` says so; the rest goes on as usual.
- **From this point, the dispatcher decides the seat** (the next section says how it is held). A seat goes to only
  one Run at a time. Every way to resume (the decision maker answered, login recovered, plan usage recovered,
  `sia resume`) goes through the same "find it a seat".
- **A seat only limits how many Runs run at once; nothing is tied to it.** The session, the fake home directory and
  the harness all go with the Run (`a["programs"]`), not with the seat number. A Run that starts new uses the
  harness written on its seat. **A Run that resumes takes any free seat of its own Agency**, and its harness need
  not match the one written on the seat: requiring a match could mean waiting forever.
  If its harness is blocked by the gate, the Run stops and waits by itself, as before (`_plan_gate`).
- An Agency borrows another Agency's seat in one case only: the config gives it no seat any more, and it has a
  started Run to resume. It uses the shared pool, like a project with no seats; new work follows the shared pool's
  rules. A separate `seat_borrowed` record is deferred.
- **The dispatch gate is judged per Agency**: today, dispatch takes work as long as one usable seat is free
  (`parallel.py:285`), and the Run then picks its own seat (`agents.py:293`). The change: each Agency checks
  whether any of its own free seats is not blocked. When console's seats are blocked and SIA's are open, SIA
  dispatches as usual and console's Orders wait; and the other way round.
- **`parallel_attempts` or the seats are cut while running**: running Runs keep their seats until their supervisor
  exits, and meanwhile the total may be over the new limit. Seats that come free are not filled again.
- **Precedence, through to when there is no Order to dispatch** (each time a shared-pool seat comes free, this is
  walked from the top): (1) SIA's Orders; (2) Orders of projects that use the shared pool; (3) picking. In 1b the
  two kinds of Order are still in one queue, so (1) and (2) are taken together by number, as today. From 1c on,
  the order is SIA -> each project (by name). While SIA always has work, projects that use the shared pool keep
  waiting; to guarantee them work, give them a seat. Orders queued at a project with seats do not block SIA's
  picking (today picking does not run while any Order is approved, `picking.py:198`).
- **The moment it is turned on**: a Run that has started but has not yet called an agent does not pick its own
  seat. It stops (`stop_kind: seat`) and waits for the dispatcher to give it one, then goes on by itself.
- When no seat has `agency`: today's code runs unchanged, including the double use of a seat described above. It
  is not fixed in passing, so that "the default does not change" stays clear; fixing it means later switching the
  default over too.
- `parallel_attempts` still sets how many Runs run at once in total. Each Run's limits on time, dollars and number
  of calls, stopping, and the login self-check do not change.

#### How a seat is held: no double use, whenever the dispatcher dies

The hole is here: the dispatcher starts a supervisor (to resume), and dies before the supervisor sets the state to
`running`. A new dispatcher looks only at `running` (`parallel.py:146`), does not see this Run, and gives the seat
to someone else, or even starts the same Run a second time. So:

1. **Before** it starts the supervisor (the same for a new start and a resume), the dispatcher writes `seat` and
   `seat_holder: {"token", "dispatcher": {dispatcher pid, start time}, "at", "worker": null}` into the Run state.
   After the start, the dispatcher no longer writes it, so that it and the supervisor do not overwrite each other.
   The token reaches the supervisor through an environment variable.
2. The supervisor's first job: check the token. Only if it matches does it write its own pid into `worker`. If it
   does not match (a new one has been issued since), it exits and touches nothing. Steps 1 and 2 both hold
   `state/seats.lock`. In step 1, after taking the lock, the dispatcher checks again whether someone else has taken
   the seat or the Run; if so, it writes nothing. The old Kernel that was running when the Run started does not know
   the token, so it does not check, and relies on the state as before.
3. A seat counts as held while any of these is true:
   - the Run is `running`;
   - `worker` is set and that process is alive;
   - `worker` is still empty, and this supervisor is in the current dispatcher's hands and has not exited, or `at`
     is less than 30 seconds old (the previous dispatcher just died, and the supervisor it started may be starting
     up).
   Only when none is true is the seat free, and only then may this Run be started again. If a supervisor crashes
   before it takes over, the dispatcher gets its exit and the seat comes free, so nothing is missed.
4. Every restart issues a new token, so an old supervisor that arrives late does not match and exits by itself. A
   supervisor whose token matches, but whose dispatcher has died more than 30 seconds ago, also exits: the seat
   may already have gone to someone else.

A new start has the same hole: when the dispatcher dies, the new one first records this Run as "stopped"
(`_recover`), while its supervisor may be about to take over. The 30 seconds of item 3 and the token keep the seat
from going to someone else.
The tests must kill the dispatcher exactly between step 1 and step 2 (once for a new start, once for a resume),
start another dispatcher, and check that there is no second supervisor and the seat has not gone to someone else.
Another test: a supervisor crashes before it takes over, and the seat comes free.

### Later: the seat register

```json
"seats": [
  {"id": 1, "harness": "claude-code", "machine": "local"},
  {"id": 6, "harness": "claude-code", "machine": "local", "agency": "console", "category": "frontend",
   "model": {"implementer": "opus", "reviewer": "opus"}, "tags": {"speed": "fast"}},
  {"id": 7, "harness": "codex", "machine": "local"}
]
```

- `id` is a positive integer and does not change once registered; deleting one does not renumber the others. (In
  steps 1 and 2 the seat number is the position in slots. Once step 2's events are recorded, the positions are
  history: from then on nothing may be inserted or deleted in the middle, only changed at the end.) Charts sort by
  `id`, so the order is fixed. A seat has one harness, used by both the implementer and the reviewer (the user's
  rule "the one who writes it reviews it"). To split them, write `"roles": {"reviewer": {"harness": "codex"}}`;
  the mixes in old configs are expressed exactly through it.
- **Labels** are key-value pairs. The Kernel knows five: `harness`, `model`, `machine`, `agency`, `category`.
  Anything may be added in `tags`; the Kernel does not interpret it and uses it only to match and record. The
  first three are facts, set by the register, and `tags` may not reuse their names.
- **Needs**: `{"implementer": {"harness": ["codex"], "category": ["frontend"]}}`, each key lists the allowed values;
  a seat without that label does not match. In v1 they can only be written in the config, per Agency (`"needs"`);
  writing them in the Order and locking them with it comes later. Nothing written means no needs.
- **Fallback**: replaces the hard-coded "the other one" (`agents.py:260`). When a seat's harness is blocked by the
  gate, the next seat in `id` order that matches the needs, is free and is not blocked is used; if there is none,
  the Run waits.
  Only a Run started without the dispatcher (`sia run`, or one parallel Run) changes harness on its own seat: it
  takes the first harness, in seat order, that matches the needs and is not blocked. With only two harnesses set
  up, this gives the same result as today (a test compares them).
- The old `agent.adapter` / `agent.slots` are always accepted: they are read in and turned into seats (the n-th ->
  `id: n+1`). If both are written, SIA refuses to start rather than guess which one wins.

### The harness register: adding a third harness means adding one description

Each harness has one file, `kernel/harnesses/<name>.py`, that exports the same `Harness`. No other code may branch
on the harness name:

| What it must answer | Where it is spread today |
|---|---|
| Name, display name, which plan usage it uses, whether it reports dollars | one copy each in `agents` `records` `plan_usage` `publish` |
| How to start it, how to read the result, how the prompt must be rewritten | the adapter class in `agents` (`launch` gives one start, `outcome` reads the result) |
| Default model per role | `agents.MODELS` / `CODEX_MODELS` |
| What else the sandbox must allow (files, system services, ports) | `launcher.READ_ALLOWLIST`; the rest are taken by name from `launcher.GRANTS` |
| How to prepare the fake home directory, which files a resumed session keeps, what to take back after a call | `launcher.prepare_state`, `adopt_login` (by `Launch` and `launcher.SECRETS`) |
| Whether it can start now: is it installed, is a login stored, which limit has it hit (one answer, `agents.Unready`) | the adapter class's `unready`, `capped` |
| What counts as logged in, how to self-check, what to ask a person to do when it is broken, how the login is handed to the instance | `login_check`; handing the token to the instance and the keychain rules are in `launcher` (`handed_over`, `reads_keychain`) |
| How to recognise that plan usage has run out or login failed; how to read plan usage and tokens | the two regexes in `agents`, `plan_usage` |
| Whether the sandbox has the Agent tool, how skills are used | `agents.CODEX_PREAMBLE` |

The dispatch gate and the login self-check are split per harness: when one harness's login breaks, only its seats
stop. Today everything stops (`parallel.py:240`, `:289`), so one more rarely used harness would bring everything
down.

**The steps to add a harness. If one step is missing, its seats do not open and the fallback does not choose them:**

1. A Kernel change: write the description file and a fake, through the existing Kernel change process and
   independent review. The description lists each thing it needs allowed, and for each says why and what the risk
   is (in the format of `launcher.READ_ALLOWLIST`).
2. **The user decides what to allow**: `sia harness show <name>` lists in plain words everything allowed, which
   login it needs and which plan it uses. `sia harness allow <name>` records the consent, together with the
   fingerprint of this allow list. If the list changes later, the consent lapses by itself, and the seats stop and
   ask again. The fingerprint is taken over the sandbox rules, environment variables and start arguments that the
   Kernel **actually generates** (with paths replaced by placeholders), not over the description text: a change to
   the rules without a change to the description also makes it lapse. The instance cannot write the config, so it
   cannot approve itself.
3. **The user logs in**: in person, in a terminal; the Kernel never handles the password. The login is kept in a
   place only SIA uses, not the user's own one.
4. Run the full isolation tamper tests for this harness, and take one Order through on a real machine.
5. Only then may it be written in `seats`.

`claude-code` and `codex` count as already allowed (they are in use today); their fingerprints are hard-coded as
the starting point.

## Decision 3: the machine is only an interface

`machine` is a label. v1 has only `"local"`; any other value refuses to start. All the actions of one call today
go into one interface, `Machine`. The local implementation just moves the `_run_process` code there, with no
change in behaviour:

| Interface | Local | What remote needs |
|---|---|---|
| `put(workspace) / get(workspace)` | Does nothing | Send it over and send it back. Take what comes back as untrusted content: lay it into the tree the ADR-0025 way (check paths, do not follow links, check for same names), never overwrite directly with rsync / scp |
| `run(instance, command, stdin)` | `sandbox-exec` | **The sandbox must be set up again and proven again on that machine**: macOS rules do not work on Linux. Until the matching isolation tests all pass on that machine, the machine cannot be registered |
| `kill(instance)` | Kill the process group | It cannot kill when the network is down, so that side needs its own watchdog: when it has been cut off from the Kernel for N seconds, or reaches the time limit, it kills the work itself |
| `alive(instance)` | Check the process id | Heartbeat with a lease: until the lease expires, the Kernel may not treat this Run as dead and dispatch it again, or both sides would do it at once |
| `login(program)` | Dedicated login directory | **Credentials stay on that machine**. The Kernel only asks "is it OK"; it does not send, store or read them |
| Per-Run limits | The Kernel times it | Both sides count, and whichever hits first stops. That side reports usage, which is treated as untrusted numbers; the Kernel counts calls itself, separately |

What does not change: push, merge and approve happen only on the Kernel's machine; GitHub credentials never
leave that machine; only the Kernel writes the delivery records. One more thing must be admitted now: whoever
manages a remote machine can change everything there, so a remote "checks passed" cannot count. **Checks always
run again on the local machine.**
The plan-usage gate must count by "plan account", not by program: two machines logged in to the same account
share plan usage; logged in to different accounts, they do not. Adding a machine goes through the same steps as
above: "the user decides to allow it -> the user logs in -> tests".

## Decision 4: records for the timeline

Run state gets `agency`, `seat` (from 1, equal to `slot + 1`) and `seat_tags` (a snapshot of the tags at start;
changing the config later does not change history). The program and model tags come from what the Run actually
used, not from what the seat says: a resumed Run may sit in a seat meant for another program. New events:

| Event | Content | When |
|---|---|---|
| `seats_configured` | All seats and their tags | The dispatcher starts, or the config changed |
| `seat_taken` | `seat`, `agency`, `attempt`, the Order (`issue` or `ref`), tag snapshot | Dispatched or resumed |
| `seat_released` | `seat`, `attempt`, `status` | The supervisor exits |
| `seat_idle` | `seat`, `why`, `waiting` (how many Orders other Agencies have queued) | One entry when the reason for being empty changes, not one every round |

`why` is one of: `no_work` (its own queue is empty), `gate`, `login`, `github`, `draining`, `stopped`.
**Whether to borrow is decided later by one number**: the total time a seat is `no_work` while another Agency
has `waiting > 0`. Time when the dispatcher is not running does not count as idle (worked out from
`serve_started` and `idle`, and from the next start after a crash).

`progress()` in `kernel/query.py` gets the same fields for seats and Runs, all added at the end with defaults,
so SIA's existing board needs no change. The console project still cannot read Kernel storage (ADR-0006): it
takes the data exported along the `sia board` path. What format to export is for console's next Order and for
SIA, not decided here.

## Moving over from today: switch console to its own queue

**Before switching**, all four of these must hold:

1. The running Kernel is already the one with 1c and its fixes; `sia status` does not show "内核配置现在有错"
   ("the Kernel config is wrong now").
2. No console Run is running, paused or waiting for an answer. If there is one, wait for it to finish, or
   `sia abandon <Run number>`.
3. SIA's repository has no approved console Order that is still open. The command in step 4 checks these two; if
   they do not hold, it refuses and lists which Orders.
4. sia-console is private and has issues turned on (checked 2026-12-10: both are true).

**Switch**, in this order:

1. List the console Orders still open in SIA's repository (on 2026-12-10: #578, #584):
   `gh issue list -R William2333ZZ/sia --label project:console --state open`
2. Copy each one into sia-console: the same title and body, with one line at the end of the body,
   "原在 William2333ZZ/sia#578" ("originally William2333ZZ/sia#578"). Do not add the `project:console` label.
   Change any prerequisite to point at the Order in sia-console (a prerequisite in another repository is not
   dispatched).
   Do not use GitHub's "Transfer issue": the number changes and the comments go with it. Rebuilding is cleaner.
3. Leave one line on the old one, "挪到 William2333ZZ/sia-console#N" ("moved to William2333ZZ/sia-console#N"),
   and close it.
4. `sia project queue console own`. You do not need to stop `sia serve`; the dispatcher reloads by itself. **Do
   not edit the config by hand**: a hand edit does not check the conditions above.
5. To make sure someone is always working on console, also write `"agency": "console"` on one seat (Decision 2).
   Without it, console uses the shared pool and gets a turn only when SIA has no Order to dispatch. Confirm that
   step 4 worked before you touch this.

**No need to create labels first**: when sia-console lacks a label the Kernel uses (`ready-for-agent`,
`sia-failed`, `needs-triage`, `sia-spec`, `sia-ticket`), the Kernel creates it when it first needs it.

**Check**:

1. `sia status` shows "console 的队列（William2333ZZ/sia-console）：没有排着的" ("console's queue
   (William2333ZZ/sia-console): nothing queued"), and does not show "看不了" ("cannot read").
2. Create a very small Order in sia-console and run `sia approve console#N`: the reply says which sia-console
   Order it is, and that Order on GitHub has the `ready-for-agent` label.
3. Once it starts, SIA's Orders are dispatched as usual. When it is done, the Order closed is the one in
   sia-console, and the Order with the same number in SIA's repository does not change.
4. For any SIA Order with `project:console`, `sia approve` refuses and says where to file it.

From then on, a person must approve console's Orders: SIA's picking and keeper handle only Orders in SIA's
repository. They will not choose console's Orders or approve them.

**Rolling back**:

- Roll back the queue only: `sia project queue console sia`. A console Run in progress finishes as before and
  closes the sia-console Order. Approved Orders not yet started are no longer dispatched; `sia status` lists
  them, and the approval records stay, so dispatch goes on once you switch over again. For work that must be done
  in SIA's repository, copy the Order again, with `project:console`, and approve it.
- Also roll back the Kernel: do the item above first, wait until every console Run is settled, then run
  `sia switch-kernel`. If you do not wait, the old Kernel ends any paused console Run as failed: it does not
  merge and does not touch SIA's Orders, and a person must close any PR already open.

If the config was forced over by hand while an old-style Run was still running: that Run finishes as before and
closes the Order in SIA's repository. The follow-up Orders it files go to sia-console. It no longer creates specs
or locked Orders in SIA's repository, and no longer asks the decision maker about them.

## Steps

Each step can merge on its own, and without new config it behaves as today. All use the fake agent and fake
GitHub. One branch per step; keep `kernel/` changes under 600 lines where possible. Each is reviewed on its own
and merged before the next starts.

| Step | What | How to check |
|---|---|---|
| **1a** | `Desk`, with only SIA's desk; the old entry points stay as aliases. Zero change in behaviour | All tests pass without changing a line; structure test: no bare use left in `kernel/` |
| **1b** | `agency` in slots; the dispatcher assigns seats. **Orders are still filed in SIA's repository and pointed by label**. After this step console has its own seats | 1-5 below |
| **1c** | `queue: own`, `sia approve console#3`, each desk's own state | 6-11 below |
| 2 | Timeline records: four events, tags in Run state, `query.progress` | Replaying events rebuilds every stretch of every seat; idle reasons match |
| 3 | Seat registry + program registry: a move only, no change in behaviour; login and dispatch gates split by program | Compare the old config entry by entry before and after translation; add a fake third program for tests and change no line anywhere except its own file and registration |
| 4 | Tag matching: `needs`, fallback, model per seat | Which seat new work lands on after one program is blocked |
| 5 | `target: "sia"` for `file_issue` (needs matching prompt changes on SIA's side) | More than 2 Orders, labelling them, and SIA filing Orders into a project are all refused; the material is marked untrusted |
| 6 | `Machine` interface, local only | All tests unchanged |

Step 3 touches the code that starts the sandbox; it is the riskiest step. **Deferred, not in any step above**:
project queues by priority, prerequisites across desks, `seat_borrowed`, borrowing, remote machines.

**How "no new config, no change" is kept**: every new behaviour hangs on "some seat has `agency`" or "this desk is
`queue: own`". When neither holds, the old code runs. Add one test: for the same script, with neither key in the
config, `items.json`, the catch-up list, the dispatch order and the delivery records (minus times) match, word
for word, what was recorded before the change.

**1b tests**:

1. console seat busy, SIA seat free: console's second Order waits; and the other way round. Projects without
   seats use the shared pool.
2. Order of turns when there is no work: SIA's Orders -> Orders of shared-pool projects -> picking. When only
   console seats are free, picking does not start; Orders queued for console do not block picking.
3. A seat never has two Runs at once: dispatch at the same time, resume at the same time, the dispatcher restarts
   and takes over; **killed exactly at the moment "seat written, supervisor not yet taken over"**; an old
   supervisor that arrives late exits by itself.
4. console seats held by a gate, SIA's open: SIA still dispatches. Check the reverse too.
5. While running, lower the parallel count, give a seat to another Agency, or make a registration error: work
   already running is not affected, and SIA works as usual.

**1c tests**:

6. SIA and console each have a #3: approve, dispatch, close, mark failed, withdraw approval, leave a record, close
   later, merge into, change the decision; none of these affects the other.
7. Numbering rule: the "scan all records" rule described above.
8. **With the previous Kernel's code**, read a home directory the new Kernel has written: `status`, parallel
   `serve`, and `resume` with parallel count 1 do not crash; not one SIA Order is touched; the project Run ends as
   failed and does not merge.
9. The repository becomes public, or cannot be checked: do not write to the Order; it goes into the catch-up
   list. Fill it in once the repository is private again.
10. Triage set to `on` with no `triage.projects`: nothing for projects takes effect automatically, including a Run
    marking ready the Orders it filed itself.
11. console repository unreachable or deleted: SIA dispatches as usual. Prerequisites across repositories: do not
    dispatch, and say why.

## What can go wrong

| What happens | How it is prevented / what happens then |
|---|---|
| Using a project's number to act on an SIA Order (closing the wrong one, withdrawing the wrong approval) | `Desk` makes it impossible to write; a structure test guards it; 1c test 6 |
| Rolling back to the old Kernel misreads new data | Stored apart; a numbering rule with no exceptions; 1c tests 7 and 8 |
| The decision maker mistypes: `sia approve 3` approves SIA's #3 | Without a name it always means SIA; the reply says which repository and which title it approved |
| console's seats sit empty for half a day | It was decided not to borrow for now. `seat_idle` records how much is wasted; decide with the data |
| Still one plan: console uses a lot and SIA stops | Seats govern only concurrency, not plan usage. On hitting the limit both stop, and both resume at the set time, as today |
| A project fails again and again, and counting by program also stops SIA's Claude | Step 1 still counts them together (the stricter side). Step 3 changes it to count by "program + Agency" separately |
| Only one seat, and a Run stops halfway, waiting for the decision maker | A stopped Run does not hold a seat, so other Orders go on; once answered, it finds a seat again |
| A config error gives all of SIA's seats to projects | Refused (a bad change while running keeps the config from before). Otherwise SIA's halfway Runs have no seat to continue in, and `sia resume` waits forever |
| A project is renamed or its registration deleted, and approval records are orphaned | `sia status` lists them; they reconnect when the registration comes back. They are not deleted automatically |
| A project repository goes from private to public | Check before every write to an Order (the result is used for at most 60 seconds); if public or unknown, do not write. A window of at most 60 seconds remains; accepted |
| One more desk means one more set of GitHub requests | Look only when that Agency has a free seat, once every 60 seconds, the same rate as SIA today |

## Turning on and rolling back

- **Turning on**: Runs started by an old Kernel (before 1b) and still running do not know about tokens. Only
  "takeover" and the 30-second wait protect them. To be safest, wait for them to finish before writing `agency`.
- **Rolling back to a Kernel before 1b: first delete every `agency`.** The old `Team.assign` copies the whole
  seat: SIA would use console's seats, and the Run's `programs` would gain a "program" named `agency`.

## Not verified

- Whether `gh issue view --json blockedBy` gives the repository name for a prerequisite in another repository:
  neither repository has an Order with a prerequisite now, so the real shape cannot be seen. So the first version
  does not dispatch when it cannot tell.
- The 27 repeated seat numbers were worked out by replaying events (the reviewer recomputed them independently).
  They were not reproduced at runtime.
- sia-console has none of the labels SIA uses (`needs-triage` and others). The Kernel's existing "create it when
  needed" should be enough; this was not tried on the real repository.
- Step 1b's "the supervisor can always take over within 30 seconds" is an estimate (it actually starts one Python
  and reads the config, a second or two). If it really takes longer than 30 seconds, the late supervisor exits
  (the token does not match, or the dispatcher that started it is already dead). That costs one extra start;
  nothing runs twice.

## Two points for the decision maker's proxy

1. **Vocabulary**: `GLOSSARY.md` says "Agency：整个部门，即 SIA 本身" ("Agency: the whole department, that is,
   SIA itself"), and the user confirmed it. Here each project is also called an Agency, which widens the meaning.
   `GLOSSARY.md` belongs to SIA, and I did not touch it. If you want it changed, please open a separate Order.
2. **The shared-pool rule is my choice**: projects without seats use the shared pool instead of not being
   dispatched. That is because "with no new config, the same as today" requires it.

## Appendix: where "only two programs" is hard-coded today

`kernel/`, line numbers against `9a95dd8`. Entries marked ★ would really block a third program; the rest only
need a name or wording change.

| Location | What is hard-coded |
|---|---|
| `agents.py:54, 118` | ★ Reading results knows only two formats, Claude's and Codex's |
| `agents.py:154, 163` | ★ The regexes for plan usage used up and for login failure follow the two programs' wording |
| `agents.py:174-190` | ★ Skill prefix, Codex-only instructions and prompt rewriting |
| `agents.py:203-254` | ★ Four adapter classes |
| `agents.py:258` | ★ `INSTANCE_PROGRAM`: program -> which program to prepare the sandbox for; a missing one is a bare KeyError |
| `agents.py:260, 300` | ★ `OTHER`: the fallback is hard-coded as "the other program" |
| `agents.py:261` | `ROLES`, two roles (not programs, but the shape of slots depends on it) |
| `agents.py:315` | Display names (first copy) |
| `agents.py:326-336` | ★ `_adapter`: refuses to start for any name outside the four |
| `launcher.py:36, 58` | ★ Where the two programs themselves are installed |
| `launcher.py:49, 61` | ★ Which model each role uses, two tables |
| `launcher.py:70, 74` | ★ Codex's login file and preferences domain |
| `launcher.py:75` | `PROGRAMS`, two names |
| `launcher.py:181, 340` | ★ Allows the Claude Code binary (for every instance, whatever its program) |
| `launcher.py:280` | ★ `Instance.program` defaults to claude-code; Workflows, checks and its own commands also rely on this default |
| `launcher.py:287, 323, 327, 345, 385` | ★ `== "codex"` branches: login directory, parent directory, extra rules |
| `launcher.py:390` | ★ `_codex_rules` |
| `launcher.py:412, 431, 432` | ★ Each program's own settings in environment variables (Claude's are set for every instance) |
| `launcher.py:462-466, 479-483` | ★ What a resumed session keeps, what the fake home directory gets |
| `launcher.py:486, 499, 512, 530, 534, 538, 583` | ★ Functions for one program only |
| `launcher.py:576` | ★ Session ids must be UUIDs; a third program may not use them |
| `supervisor.py:187` | Which programs check their skill copies first |
| `supervisor.py:189-193` | ★ If Codex is not logged in, SIA does not start at all |
| `supervisor.py:198, 202` | ★ One attribute each for the keychain and the Codex login directory |
| `supervisor.py:814` | ★ Records the model name: filled in only for Codex |
| `supervisor.py:897` | `_new_instance` defaults to claude-code |
| `supervisor.py:917` | ★ Passes the login token only to Claude Code |
| `supervisor.py:1000, 1074` | ★ Looks up `INSTANCE_PROGRAM`; only Codex gets a login directory (the same code in two places) |
| `supervisor.py:1021, 1025-1029` | ★ Takes back the Codex login; reads plan usage and tokens: anything not Codex is treated as Claude |
| `supervisor.py:1098` | ★ Triage records only Claude's tokens |
| `login_check.py:26` | `REAL`, two names |
| `login_check.py:64` | ★ How to log in: anything not Codex is treated as Claude |
| `login_check.py:79, 114, 132-137` | ★ Each program's own self-check; any other name is treated as a fake program and passes, so a third program would be wrongly judged as logged in |
| `plan_usage.py:36, 37` | `PROGRAM`, `PLAIN`, two tables |
| `plan_usage.py:56-160` | ★ Each program's own reading of plan usage and tokens |
| `plan_usage.py:228` | ★ Sets a call cap only for the two programs; `_plan_gate` in `supervisor.py` sets **no cap** when it finds none, so a third program would have no per-Run call cap |
| `records.py:72, 73` | Display names (second copy), `NO_DOLLARS` |
| `records.py:143, 152, 161` | Old records with no program are treated as Claude Code (old data, kept) |
| `query.py:202, 204` | Same as above |
| `publish.py:50, 432` | Display names (third copy) |
| `projects.py:45, 593` | `FAKE_PROGRAMS`: anything not in the table is treated as a real program (a third program is on the safe side) |
| `gates.py:1-20, 32` | One gate per program, not per account, machine or Agency |
| `claude_login.py`, whole file | ★ Login for Claude only |
| `fake_agent.py:18, 116, 130` | The fake's two formats |
| `kernel_line.py:85` | The protected list names each file; the new `harnesses/` must be added to it |
| tests/: test_codex, test_gates, test_kernel_switch, test_plan_usage, test_publish, test_projects | Tests that use the two programs' names; PINNED: do not change them, only add |

None in `guard/` or `bin/`. In `sia/`, SIA's own part, only one piece of test data mentions Codex; it is not
affected.
