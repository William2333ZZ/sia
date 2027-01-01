# Kernel decisions in force

Each entry is one decision the Kernel holds today: what it is, why, what a change may not do, and the code or
test that enforces it. Code and tests cite entries by number, such as `ADR-0023`. Numbers 0001 to 1000 belong to
the Kernel. SIA numbers its own decision records from 1001 and keeps them in this folder too.

Decisions that were replaced, and the reasoning behind each one, are in git history. To see a record as it was,
run `git log --all -- 'docs/adr/<number>-*'`, then `git show <commit>:<path>`.

To change a decision here, change the Kernel and this file in the same Kernel change. A Run of SIA's own part
cannot edit this file or any record numbered below 1001. A Kernel Line Run can, but only with
`kernel_line.core_tier` on or `kernel_line.scope` set to `all`;
[ADR-0023](0023-kernel-line-old-kernel-gates-approver-is-a-slot.md#which-docs-the-kernel-line-may-change) lists
which docs each scope may change.

## ADR-0004, ADR-0007. The Kernel holds the bottom lines

The Kernel is `kernel/`, `bin/`, `guard/`, `tests/`, `.github/`, `docs/assets/` and the files in `ownership.KERNEL_VISIBLE`.
It holds the limits, the stop switch, the records, the version store, the checks and every merge.
Everything else is SIA's own part, which Runs may change.
A system that changes itself must not be able to change the rules that judge it.
A candidate of SIA's own part that touches a Kernel path is refused, and Runs change the Kernel only through the
Kernel Line (ADR-0023).
Enforced by `kernel/ownership.py` (`is_kernel`), `kernel/candidate_checks.py` (`ownership_problems`),
`tests/test_seed_project.py` and `tests/test_boundaries.py`.

## ADR-0005. A new version must still be able to change itself

Before a new version of SIA's own part is swapped in, it does one standard self-change task with its own
orchestration: the self-change check.
A version that breaks its own Run loop could never be fixed by a later Run.
A version that changes only `docs/research/` skips the check (`version_flow.INERT_PREFIXES`), and so does the one that comes
with a Kernel (ADR-0045); nothing else may.
Enforced by `kernel/self_check.py`, `kernel/version_flow.py` and `tests/test_orchestration.py`.

## ADR-0006. Agents run in an OS sandbox

Every agent call runs under `/usr/bin/sandbox-exec` on macOS or `bwrap` on Linux, in a profile the Kernel builds
for that one call.
Agents run with no permission prompts, so the operating system has to hold the line, not the prompt.
A change may not add an allowance without its reason and risk written beside it, as in `READ_ALLOWLIST`,
`MACH_SERVICES_ALLOWLIST` and `NETWORK_RULE`.
Enforced by `kernel/launcher.py` (`build_profile`, `bwrap_argv`), `tests/test_isolation.py` and
`tests/test_linux_isolation.py`. [SECURITY.md](../../SECURITY.md) says what the sandbox stops and what it does not.

## ADR-0008. Only the reviewer starts review skills

`workflow_host.SKILL_ROLES` says which role may start each skill. Only the reviewer starts `code-review`,
`triage` and `retro`, and skills load from the Kernel's own copies in `kernel/vendor/`.
The author of a change must not be able to review it.
SIA's own part cannot widen the table: it lives in the Kernel.
Enforced by `kernel/workflow_host.py` (`SKILL_ROLES`, `check_before_call`) and `tests/test_orchestration.py`.

## ADR-0009, ADR-0010. Agents may hold the owner's logins in this version

On macOS, unless `sia claude-login` stored a token of SIA's own, agents read the login keychain, which also holds
the `gh` login, so they can do anything the owner's GitHub account can. With the token stored, the keychain
files and the `gh` settings become unreadable. The GitHub broker that ADR-0009 planned was not built.
The first version traded this exposure for a simpler Kernel.
The owner decided on 2026-12-15 that a home whose seats do not include Claude Code reads no keychain at all: its
instances get neither the keychain nor the `gh` login, and its project Runs need no Claude login.
While agents can read the keychain, no project Run starts, and no Run starts while GitHub reports SIA's queue
repository public, `github.public` is set, or `public` at a project names its repository. When GitHub does not answer
and nothing declares it public, Runs go ahead.
Enforced by `launcher.reads_keychain`, `config.reads_keychain`, `supply.needs_keychain`, `desks.keychain_exposed`,
`project_flow.keychain_problem`, `tests/test_claude_login.py`, `tests/test_trusted_authors.py`,
`tests/test_projects.py` and `tests/test_mcode.py`.

## ADR-0012. The orchestration is trusted; the Kernel holds the floor

SIA's orchestration chooses the order of steps. The Kernel accepts a Run as done only when
`review_copy.done_gate` holds: a review copy exists, the verdict comes from a code-review round, and nothing
changed after it. In a project, only what would be pushed counts as a change (ADR-0025). Kernel actions go only
through `ops.OPS`.
Agents work best when trusted like people; the few invariants are cheaper to hold in code than in a script.
One agent call can overshoot a spend cap; the Kernel records the overshoot and stops the Run.
Enforced by `kernel/review_copy.py`, `kernel/ops.py` and `tests/test_orchestration.py`.

## ADR-0013. Rules go into structure and checks before prose

Before a swap the Kernel runs the candidate's own checks and a source scan of its boundaries. A mistake made
twice gets a check, not more text.
Prose that nothing checks drifts from the code.
A rule that a check can hold is not written only as an instruction to agents.
Enforced by `kernel/candidate_checks.py`, `kernel/boundaries.py` and `tests/test_boundaries.py`.

## ADR-0014. Each path has one owner; the version store is the truth

Every tracked path is either the Kernel's (`kernel/ownership.py`) or seed of SIA's own part
(`ownership.seed_files`, ADR-0045). For SIA's own part the version store in the home is the truth, and GitHub is a mirror.
Before a swap the Kernel runs `python3 -m unittest discover -s sia -t .` on the candidate, timed by
`checks_timeout_seconds` (default 600 seconds).
Two owners of one path would let a Run rewrite the Kernel's text.
A path that is neither the Kernel's nor seed fails the tests; Kernel decision records stay below 1001.
Enforced by `kernel/ownership.py`, `kernel/candidate_checks.py` and `tests/test_seed_project.py`.

## ADR-0015. SIA's own commands

Any word `kernel/cli.py` does not know runs `sia/commands.py` of the current version in the sandbox, with data
from the Kernel on standard input.
The protocol and its limits are in [its own record](0015-own-commands-run-in-the-sandbox-with-query-data.md).

## ADR-0016. Runs work in parallel; installs happen one at a time

`parallel_attempts` is the number of seats. Runs work side by side; landing a version into the store happens
under a lock, with a three-way merge (`kernel/merge.py`). A failed check or a merge conflict goes back to the
implementer at most `landing.MAX_HAND_BACKS` (2) times. When nothing of the change is left after that, the Order counts as
not done, and the Run fails. An Order has at most one unfinished Run.
Parallel work is cheap; two writers to the store are not.
A change may not let two Runs land at once.
A pull request into a project is what one delivery hands in. It is closed before that work goes back, so that nobody merges what
does not fit or does not pass. What comes of the work gets a new one.
Amended 2026-12-26: there is one serve loop, `kernel/parallel.py`, also for one seat. What a home does must not depend
on how many seats it has. Before, a home with one seat had a loop of its own, which ended when a Run waited.
Enforced by `kernel/parallel.py`, `kernel/landing.py`, `tests/test_parallel.py`, `tests/test_landing_rules.py`,
`tests/test_projects.py` and `tests/test_one_run_per_item.py`.

## ADR-0017. Agent programs sit behind one adapter

`agent.slots` names the program for each role on each seat: `claude-code`, `codex` or `opencode`. Every program
runs in the same sandbox with its own settings folder, never the person's. Codex needs a login of SIA's own;
Claude Code uses one once `sia claude-login` stored it, and the owner's keychain login until then.
The queue, the sandbox and the records must not depend on which supplier does the work.
A program may only use the grants and secrets named in `launcher.GRANTS` and `launcher.SECRETS`.
Enforced by `kernel/agents.py`, `kernel/supply.py` (`PROGRAMS`), `kernel/launcher.py`, `tests/test_codex.py`,
`tests/test_opencode.py` and `tests/test_boundaries.py`.

## ADR-0018. Each Run of SIA's own part is a pull request into `sia-live`

The Kernel alone pushes `sia/<Run>` and opens a pull request into `sia-live`. Installing a version merges it;
other pull requests are closed. `github.publish` sets the branch and prefix or turns publishing off, and
`master` and `main` are refused.
GitHub shows the history; the version store stays the truth.
The Kernel never force-pushes, and a publishing failure never blocks work: an outbox retries it.
Enforced by `kernel/publish.py` and `tests/test_publish.py`.

## ADR-0019. Each Run keeps the Kernel copy it started on

Kernel copies live in `<home>/kernel/kernels/`. `sia switch-kernel` rolls over when `kernels.STATE_FORMAT` is
unchanged and drains running Runs when it changed; `--back` returns to the previous copy.
A Kernel can change without stopping work.
An SIA that `install.sh` put in place has no git and is replaced whole by the next install. So a home gets that Kernel as
its own copy before it starts work, and keeps it until `sia switch-kernel`, which without a version takes the SIA
installed now. The commit that such an SIA names is the one GitHub wrote into its archive (`kernel/archived/commit`), with
the id of its tree: files that do not give that id were edited, and each such copy is stored as `-dirty` under an id of its own, never as the release.
A change that an older Kernel cannot read must raise `STATE_FORMAT`.
Only a Run of a Kernel that the guard went back from changes over, to the Kernel in use (ADR-0033).
Enforced by `kernel/kernels.py`, `tests/test_kernel_switch.py` and `tests/test_install.py`.

## ADR-0020, ADR-0021. Plan usage, not dollars; gates, not a total budget

People see calls, time, tokens and plan windows, never dollars. Each Run is capped by
`limits.per_attempt_minutes`, by `limits.per_attempt_usd` as a backstop at public prices, and by
`plan_limits.<program>.per_attempt_calls` (default 80). A call that was stopped before the model gave anything counts in
neither. That is known from its tokens, so a stopped call of Codex, which tells none, still counts. New dispatch for one program
pauses after `pause_after_failures` (default 5) failed Runs in a row, until `sia unpause`; while its plan's quota is used
up, until the reset; and while its login does not work. A login that a real call refused stays on record until a real
call goes through, which means that its model answered. A look that asks a model is such a call. One that only finds
somebody signed in lets the next call try, and each try that is refused doubles the rest before the next look, up to an
hour. A quota whose time is over is there again for the person when a real call has ended well: nobody may have named that time, and
a used-up credit comes back only when somebody adds some. So one trouble is told once and its end once, also when two of them take
turns in holding a program. A pause after failures that no longer waits for a model service but for the person is another
trouble, and they hear of it.
Claude Code and Codex stand in for each other: a seat that names both works with the one while the quota of the other is
used up or its login does not work. A seat with any other pair, such as Cursor and Claude Code, waits until both can work.
In a home where a seat is given to an Agency, none stands in for another.
The owner pays for a plan, not by the token, and normal work should never meet a gate.
With less than 2 GB free on the disk of the home SIA deletes the copies of old finished Runs. When that is not enough, it
starts nothing new, whatever the program, until there is more. A Run would end in errors that do not name the disk, and SIA
could not write its own records. What is at work goes on.
A Run paused because its model service was not there (ADR-0033) counts like a failed one, once however often it tries,
so an outage does not run through the queue. One paused because its model is gone (ADR-0033) closes the gate alone, for
the program whose model it is: the next Run would end the same. The gate opens when a Run succeeds, on `sia unpause`, or
when the Kernel config asks for another model or at another address.
The failure-streak gate pauses new dispatch only. A Run that succeeds breaks the streak and reopens it too. A
used-up quota also pauses a running Run before its next call to that program, until the reset. `total_usd` and
`stop_at_percent` are ignored.
Enforced by `kernel/limits.py`, `kernel/gates.py`, `kernel/plan_usage.py`, `kernel/login_check.py`,
`tests/test_gates.py`, `tests/test_plan_usage.py` and `tests/test_refused_key.py`.

## ADR-0022. The triage agent is off, shadow or on

`decision_maker.triage` sets `labels`, `questions` and `projects`, each `off`, `shadow` or `on`; all are off by
default. An answer that is not exactly the decision, rules and reason lines goes to a person.
Shadow mode measures agreement before the agent decides anything.
What a person decides on an Order itself stands, whether they approve, hold or drop it, open it again, or overrule the agent.
They can do so while the agent thinks about the reviewer's suggestion for it. So the Kernel looks at the Order once more right
before it approves, closes or merges it for the agent, and when something was decided there it only records the agent's answer.
An Order that the person took back is neither judged nor asked about again: it waits for their own yes.
Triage never decides credentials, limits, publishing or the Kernel.
Enforced by `kernel/triage.py` and `tests/test_triage.py`.

## ADR-0023. The Kernel Line

SIA changes its own Kernel only through the Kernel Line: off by default, judged by the running Kernel, approved
for one exact fingerprint by a person or a role the owner configured (`kernel_line.approver` says which), watched
by the guard after the swap.
The details are in [its own record](0023-kernel-line-old-kernel-gates-approver-is-a-slot.md).

## ADR-0024. SIA picks its own work when idle

With `picking.enabled` (default false), an empty queue starts a picking Run that drafts Orders from SIA's goal.
The Kernel screens each draft (`order_drafts.screen`) and asks the current version to judge it
(`python3 -m sia.order`). A person approves each one unless `picking.auto_approve` is on.
An idle queue should refill without a person. So picking waits for a round only as long as that round goes on by itself, however
long its model service is away, because two rounds that see the same order the same work. One that only a person could carry
on, such as one at its limit, ends as a round that brought nothing, and a new one begins. After `picking.max_empty_rounds` such rounds
in a row picking stops and tells the person. A round that a person stopped, or that asks them something, waits for them.
SIA chooses what to propose; the Kernel decides what becomes an Order.
Enforced by `kernel/picking.py`, `kernel/order_drafts.py` and `tests/test_picking.py`.

## ADR-0025. Runs for registered projects

A project is registered in `projects.<name>` (`repo`, `branch`, `check`) by `sia project onboard`, or by
`sia project add`, which writes the entry and looks at nothing else. The Kernel runs only that check command, then
pushes `sia/<Run>` and merges into the target branch. A project repository is private, or the person has said for it that everyone may read what SIA
writes there: `"public": "<owner>/<repo>"` in `projects.<name>`, set by `sia project public <name> yes` or by
`sia project onboard`, which asks or takes `--public`. The word names the repository it was said for and counts for no
other, also not when somebody changes `repo` by hand, and no agent, Line, Order or label can set it. Without it SIA
writes nothing in a public repository, approves no Order for it and starts none. A word that is taken back in the
Kernel config counts no more at once, also while another setting there is wrong and SIA goes by the config from
before. While that file cannot be read, or its list of projects is wrong, nobody can tell whether the word still stands:
SIA writes nothing in a public repository and tries again. `github.public` counts in the same way.
What SIA writes shows the owner's reasons and the text of Orders, so to publish it is the owner's decision.
One Run loop should deliver to any repository, not only to SIA.
The check command comes from the Kernel config, never from the repository; changes to `.github/`, links that
leave the tree and submodules are refused.
New files that `.gitignore` names are no part of a change. Nor is what a tool makes anew (`project_tree.MADE`), as the check command
leaves thousands of such files, and not every project names them. But the project decides before SIA's list does. Where it has files
under such a name already, new ones there go in too, since one of them can be an old file that moved. That is not so for
`__pycache__/` and `.DS_Store`, where no person puts a file. And they go in where its `.gitignore` takes them back with a `!`.
What stays out needs no Review either: a Run that left nothing else has changed nothing, and no such file undoes a pass.
Enforced by `desks.may_write`, `config.Config.still`, `kernel/projects.py`, `kernel/project_tree.py`,
`kernel/project_flow.py`, `review_copy.done_gate` and `tests/test_projects.py`.

## ADR-0026, ADR-0032. The keeper

The keeper is an agent the Kernel wakes every `keeper.interval_minutes` (30). It proposes actions; the Kernel
checks and does them. `keeper.mode` is `off` (default), `shadow` or `on`, and `keeper.allow` lists what it may
do: `unpause`, `resume`, `close_issue`. With `keeper.orders` set to `act` and `keeper.mode` `on`, it approves
Orders, at most `orders_per_round` (2) a round and `orders_per_day` (10) a day. Rounds run only while `sia serve`
runs.
Routine care should not need a person on watch.
The Kernel decides first which Orders only a person may approve, each verdict must cite evidence the Kernel finds
in the materials, and the keeper never touches project or Kernel Line work. Its policy is the Kernel file
`kernel/keeper_policy.md`.
Amended 2026-12-22: the keeper runs as an agent only on a program that can be limited to a list of tools, and
`cursor-agent` cannot be. On a home with no such program the Kernel puts the same policy and records to a model
itself, in one request through the gateway it has for Cursor, with no tools and no process: the most that model can
do is answer. The answer goes through the same checks, caps and records. This happens only when
`cursor.models.keeper` names the model. `cursor.model` is never used for it, because a person chooses who judges in
their place. No answer at all (a refused key, HTTP 429 or 500 and above, no connection, the call timeout, a token cap)
judges nothing, and a later round asks again. A request the endpoint turns down as it is set up (any other status of 300
and above, for example an unknown model or a request too long for it) judges nothing either, and counts as a failed
round: the wait doubles, the next request holds fewer Orders (`SHRINK`), and after three in a row (`MAX_FAILED_ROUNDS`)
the keeper stops and tells a person. It starts again when the model's name or address is another one (`_setup`), when an
Order it has not seen is waiting, or when the first one waiting is gone.
What an endpoint or an instance says of a failure stays in this machine's records. Nothing of it is written on the Orders
on GitHub.
Amended 2026-12-26: a proposed Order holds its text twice, for people and as a draft for SIA's programs. The keeper gets
the draft only when it says something that the text does not (`order_drafts.without_draft`). A yes still locks both. The
most it reads of one Order stays at 20,000 characters (`ORDER_SHOWN`). Of the 41 proposals that had reached it by then,
14 were longer, 7 went to a person for that alone, and none of them is that long once.
Amended 2027-01-02: a round that broke off or could not read the Orders judges none, and a verdict that was not carried
out is none. A later round judges those Orders again. After three such rounds in a row the keeper tells a person, and
waits until something new comes. Before, one unreadable answer, a crash between a yes and its carrying out, or ten
seconds without GitHub left an Order to a person for good, who had nothing to decide that the keeper could not, or to
nobody. And a follow-up that waits for triage is a note, no Order, as long as nobody decided anything on it and nobody
is asked about it: an Order that picking makes from it is no duplicate of it (`known_orders`).
Enforced by `kernel/keeper.py` (`person_only`, `grounded`, `_judge`, `reconcile_orders`), `kernel/calls.py` (`ask`),
`kernel/agents.py` (`asked_model`, `chat_answer`), `tests/test_keeper.py` and `tests/test_keeper_asks.py`.

## ADR-0027. Agencies, desks and seats

Each registered project is an Agency with its own queue, which Kernel code reaches only through a desk
(`kernel/desks.py`). `agent.slots[i].agency` reserves a seat for one project, and at least one seat stays SIA's.
With `projects.<name>.queue` set to `own`, a project's Orders are issues in its own repository, approved as
`sia approve <name>#<number>`.
The same issue number in two repositories must never reach the wrong one.
Kernel code may not read a queue except through its desk.
Enforced by `kernel/desks.py`, `kernel/seats.py`, `tests/test_desks.py`, `tests/test_seats.py` and
`tests/test_queues.py`.

## ADR-0030. Linux, the local queue and Line packages

On Linux agents run under `bwrap`. `"github": {"kind": "local"}` with `sia order add` is a queue with no
GitHub. OpenCode runs on Linux with its model key outside the sandbox, in a Kernel gateway that counts tokens.
The gateway passes an answer on in pieces and marks its end, so that a program can tell a whole answer from one that broke off.
A service is not trusted with the key it holds or with the count. The gateway takes the key out of an answer in every
spelling of JSON. A refusal that shows a part of the key, as a masked one does, passes on its code only, and all its words
reach a record or a terminal through `agents.service_words`. A count above what one request can use is cut to that.
`sia line install` copies a Line package: plain files only, at most 5 MB.
A Line should run on a server with no GitHub login and no model key inside the sandbox.
Nothing in a Line package sets limits, sandbox reach or the check command.
Enforced by `kernel/launcher.py` (`bwrap_argv`), `kernel/line_packages.py`, `tests/test_local_queue.py`,
`tests/test_line_package.py`, `tests/test_opencode.py` and `tests/test_gateway.py`.

## ADR-0031. The service manager keeps `sia serve` running

`sia service start` has launchd or systemd run `sia serve` in the background, and start it again after a crash, and when
the person logs in after a reboot. `sia service install` also writes the job anew. `sia service uninstall` and
`sia service status` undo and show it.
No person should have to restart the dispatcher.
Only a stop mark from `sia stop` or the guard keeps the service down, until a person starts it. Whatever else ends the
dispatcher, the service starts it again. `sia service start` lifts what `sia stop` left, the guard's mark too, and says
whether the dispatcher came up. The guard's emergency stop waits for a person's `guard resume`.
The event log shows who started SIA: `serve_started` has `by` when it was the service, and `service_start_asked` is a person's
`sia service start`.
Enforced by `kernel/service.py` and `tests/test_service.py`.

## ADR-0033. A stopped Run carries on by itself

While `sia serve` runs, a Run stopped by a crash, by the service manager, by GitHub not answering, by a Kernel config
that does not show whether everyone may read a project (ADR-0025), or by an agent program's model service not being there
resumes by itself, with waits that grow up to half an hour. It does so at most `self_resume.max_per_run` (3) times. The model
service has no such cap, unless it is 0: another try costs nothing while the service is away, and a night without it should
need nobody in the morning. After as many tries without a call that went through, the person hears of it, of one Run for all that
call the same program and once a day at most. The service may be away, its address may be wrong, or this Run's own request may be
what breaks it, and an HTTP 500 says nothing of which. For GitHub and for that config the Kernel looks first, and uses no try while
the answer is missing.
The model service was not there (`agents.Unavailable`) when a call failed or ran out of time and upstream answered the
program's last request with HTTP 500 or above or could not be reached, or when Codex failed for the reason of its own last
try to reconnect, unless that reason is an HTTP 4xx. A cause the program states itself (its turn cap, a port in use)
comes first: the gateway cannot tell a request the agent made itself from the program's. The call's recorded outcome
stays `error`, because a Kernel this one is rolled back to knows no new word there.
A refusal that the service has for everybody is not held against the work. One kind says so itself: the credit does not cover the
request (ADR-0035). For any other failed call without a known cause the Kernel asks the same model with the same key for one word
(`calls.even_a_word`). When that is answered, the program or what it asked was at fault, and the failure counts. When the word is
turned down too, or a page or an error comes in its place, a person may have to put something right, such as a closed account or a
wrong address. The program then counts as one
whose login does not work: the person is told once, and the Kernel asks for the word again (ADR-0021). A program that speaks to its
service by the Responses interface is not asked, because the Kernel does not speak that, so there the failure counts.
Such a Run goes on while the failure-streak gate (ADR-0021) holds its program, as a Run waiting for its plan does:
otherwise each would wait for the other. So does every other stopped Run, unless failed Runs alone would have closed that
gate: a restart may have stopped the very Runs that it counts once more, after their service was back. The core review
(ADR-0023) likewise asks its program then.
A model that is gone (`agents.Gone`) is no outage: the endpoint answered, with the error code `model_not_found` and any
HTTP status, for the model the call asks for. Only that code is read, never the words. The gateway ends the call at the
second such answer in a row, or the program does at the first. Some gateways say so of a model that they will never have and of
one whose every source is switched off just now, and nothing in the answer tells the two apart. So the Run asks for the model
again, with the waits of an outage and no cap, and at once when the Kernel config asks for another model or at another address.
Its program gets no new work meanwhile, and a person is told once what to change. Picking does not wait on it.
A Run whose work is done and whose change was going in when its process died is stopped by a crash too, and goes on from there.
For that, a process that takes a Run up puts it on record as running first, and a record is saved only when all that it speaks of is
there. In SIA's own Line, what the record before it speaks of stays until then. Before SIA opens a pull request, it is on record that
there may be one, and before it cleans up after a refused change, why that one was refused. A git that is killed too leaves its lock
files. In the repositories that are SIA's own they go once they are older than any git of SIA lives.
Who has a Run is said under one lock, that of the seats (`RunStore.in_one_hand`): it gets a seat, a process takes it up, or it is put
down because its process is gone or did not answer. Before, who looked at the wrong moment ended the programs of a process that had
just begun, and called it a crash.
That a person has a Run go on (`sia resume`) stands in the event log alone (`resuming.History`). It holds until the Run pauses or ends
again, or until they stop it or SIA. Before, a list said it too. The list forgot the Run when a process was sent to it, so the word was
lost when that process died at its start. Had the process itself to take the Run out, one of an older Kernel would never do so.
Who gives a Run up (`sia abandon`, `sia order drop`) has it in hand until its pull request is closed, like a process that works on it.
That can take a while, and nothing may carry the Run on meanwhile. When the command is cut off, the Run waits for the person, and the same
command again gives it up.
`tests/landing_crashes.py`, `project_crashes.py` and `kernel_crashes.py` kill the process at each step.
A Run whose worker dies before it takes the Run over counts as a crash, whatever the Run was waiting for. Past the
cap the Kernel tells a person once, and picking no longer waits on that Run, also when it goes on trying. The person hears of a
Run that reaches a limit in the same way. Picking does not wait on such a one either, nor on a stopped Run that needs a program no
slot in the config uses.
A call that ends in any other error of its program stops nothing. The step is made once more, without the Workflow hearing of
the first try, and a second error at the same step ends the Run as failed. Of 4,900 calls in one home three Runs died of a
single odd answer, one of them in its third review. A call that ran past `call_timeout_seconds` is not made again.
Once Review has passed the change, neither ends the Run. The Workflow is asked instead, with that call in its history and `ok`
false there, because it alone knows whether anything that matters was still to come (`review_copy.had_passed`). One Run had lost a
passed change to two errors in its last, empty turn.
A reply that the model cut at its greatest length is such an error, but the session before it is sound. With Cursor and Claude
Code the same session goes on, up to three times at one step, and is told to work in smaller steps. Two calls in that home had
lost an hour and 44 minutes and half an hour of work to one such reply each. A call of Cursor that has used up its turns
(`CURSOR_MAX_TURNS`) goes on in the same way. The step used to begin anew, and that cost one Run three hours of work that was
nearly done.
Unattended work should survive a restart.
A stop by a person, the guard's emergency stop, a limit, or a pending approval always waits for a person.
When the guard goes back to the Kernel before (ADR-0023), a Run goes on as after any other stop. One that began with the Kernel
taken out of use goes on with the one in use. A Run that changes the Kernel taken out of use does not, because its change could not
be put in, and the person hears of it. The guard gives the dispatcher a few seconds to end. A Run that needs longer to stop is
waited for by the next dispatcher, which ends it when it does not answer, and then it goes on too.
Enforced by `kernel/resuming.py`, `step.once_more`, `tests/test_self_resume.py`, `tests/test_kernel_skeleton.py` and
`tests/test_failed_calls.py`.

## ADR-0034. The Order screen flags requests, not mentions

An Order that changes the Kernel is found by structure: the `[Kernel]` title tag, the `kernel-line` label, or its
Line. Words that only mention the Kernel are handed to the approver as evidence. Credentials, deleting data,
money or accounts, and repository visibility are screened strictly.
Flagging every mention sent nine in ten Orders to a person.
The screen only gets stricter than its frozen baseline (`order_drafts.BASELINE`).
Enforced by `kernel/order_drafts.py`, `tests/test_picking.py` (`StrictScreenContainsTheOldOne`,
`SensitiveByContent`) and `tests/fixtures/order_screen_probes.json`.

## ADR-0035. A gateway quota refusal pauses the plan

Three quota refusals (HTTP 429) from upstream with no success between, the first and the last at least 10
seconds apart, pause the program until the time the upstream names, or for 600 seconds when it names none. A
pause lasts at least 60 seconds and at most one day.
One answer is enough when it says that a credit does not cover the request: HTTP 402, or an error code in `agents.NO_CREDIT`, which
OpenAI and two common gateways use, one of them with HTTP 403. A small question may still be answered there while each real one is
refused, so the Kernel asks for no word first. One refusal is enough too when the program ends by itself at it.
For these two only a refusal of the call's own model counts, because a program may ask others beside it.
A retry loop against a spent quota burns the Run's time.
Free text from upstream never sets the pause.
Enforced by `kernel/agents.py` (`refusal_until`, `Chat.used_up`, `Gateway.turned_away`) and `tests/test_gateway_quota.py`.

## ADR-0036. Only trusted authors count

On GitHub only the repository's owner and the logins in `github.trusted_authors` count. The Kernel drops every
other author's issues, comments and pull requests in `kernel/github_channel.py`. SIA's own queue may be public
only with `"github": {"public": true}`, and a project's queue only with the word of ADR-0025. That word lets SIA
write there. It lets no other author in.
SIA opens its own pull requests as the account that `gh` is logged in as. In a repository that an organization owns,
that one need not be on the list. So when SIA looks for a pull request of its own again, this account counts too
(`find_pr`), and nowhere else.
On a public repository anyone can write text in front of SIA.
No GitHub call goes around the channel.
Enforced by `tests/test_trusted_authors.py` and `tests/test_boundaries.py`.

## ADR-0037. Structure before shorter prompts

The Kernel hands every agent the path of a pstack copy its program can read (`agents.pstack_dir`), gives each role a
fixed tool list (`launcher.TOOLS_BY_ROLE`), runs the Kernel Line gate when an implementer hands work back, and
`bin/test` refuses the whole suite inside an agent's sandbox (`SIA_AGENT`).
Before each call that names the pstack guide, one command in that call's sandbox reads it (`calls.closed_guide`, about
30 ms). When the sandbox closes it, the call goes on, and the Kernel records `pstack_unreadable` with the reason in
`events.jsonl` and a WARNING in the Run's delivery record. The check cannot see a limit the program sets on itself.
Prompts can only shrink once what they enforced is enforced elsewhere.
A rule moves out of a prompt only after a check holds it.
Enforced by `tests/test_prompt_prereqs.py`.

## ADR-0038. The Kernel reads both languages before it writes English

The Kernel writes English, also what it stores and what it tells a station. Every released Kernel reads both
languages, so a rollback never meets text that it cannot read. In the event log the Order screen keeps the keys of its
categories, which 0.4.0 looks up there. What people read names them in English (`order_drafts.in_words`).
What a Kernel up to 0.4.0 stored in Chinese reads as before: Runs, inbox items and locked Orders keep it. The old
forms are pinned beside the ones of today in `tests/test_english_contracts.py`.
No Kernel file may gain a line with Chinese in it; the caps in `tests/test_language.py` only go down.
Enforced by `tests/test_language.py`, `tests/test_english_contracts.py` and `tests/test_screen_english.py`.

## ADR-0039. Claude Code on Linux is behind an opt-in

Claude Code on Linux starts only with `"linux": {"experimental": ["claude-code"]}` in the Kernel config and
`kernel.yama.ptrace_scope` 1 or more. Its only way out is `api.anthropic.com` on port 443, through the Kernel's
relay, and in a Run for a project the package hosts of ADR-0047. Codex does not run on Linux.
It has never run on a real Linux machine; `docs/linux/vm-test.sh` is the test that would prove it.
The opt-in stays until that test passes on each target.
Enforced by `launcher.linux_problem`, `kernel/egress.py`, `tests/test_egress.py` and
`tests/test_linux_launcher.py`.

## ADR-0041. MiniMax Code is an agent program like the others

A seat may name `mcode`, MiniMax Code's CLI run headless, as its implementer or reviewer (macOS only). It is a
supplier of its own in `kernel/supply.py`: its command line and result are read in `kernel/agents.py`, its sandbox
rules in `kernel/launcher.py`, and the rest of the Kernel asks `supply.program(name)` as it does for the others.
Two things differ from Claude Code and Codex, both measured on 2026-12-14:

- its login lives in a data directory that has to stay at one path (a copy of the directory is not a login), and an
  instance writes there (refreshed login, sessions, caches, logs), so the Kernel hands over that one folder, readable
  and writable, and nothing else of the person's own `~/.minimax`;
- it reports no dollars and no plan reading, so the Run's dollar cap does not bind it, and it says why a call failed
  only on standard error: the Kernel hands the tail of standard error to the adapter, which records the last line
  when it is MiniMax Code's own `mcode exec failed:` report and reads a quota or login stop from it (#929);
- its agents' `rm` moves files into `$HOME/.Trash` unless the data directory's config sets `permission.nativeDelete`.
  macOS gives that folder an ACL that denies deleting it, and the Kernel could not wipe the instance's home before
  its next call, so the adapter does not start without the setting.

It reads the Kernel's skill copies from their paths, as Codex and OpenCode do; it cannot load them as a plugin.
Enforced by `kernel/supply.py`, `kernel/agents.py` (`mcode_settings`, `mcode_problem`, `mcode_argv`,
`parse_mcode_json`, `mcode_failure`, `login_dir`, `mcode_native_delete`), `kernel/sandbox_run.py` (`STDERR_TAIL`),
`kernel/launcher.py` (`SECRETS`, `LAUNCH_ENV`, `_launch_rules`),
`kernel/login_check.py` (`sign_in`) and `tests/test_mcode.py`.

## ADR-0040. An agent judges the Order screen's word hits

`keeper.screen` is `words` (the default; `sia init` writes none) or `agent`. With `agent`, a word hit no longer sends
an Order to a person by itself. The keeper answers each hit `mention` or `request`, quoting its sentence, and lists
in `owner_only` any owner-only request the words missed. The owner decided this on 2026-12-14, after every hit
since 2026-12-12 turned out to be a mention.
Deleting data, money or accounts, credentials, loosening a limit, publishing and repository visibility stay a
person's call. What changed is who reads the Order.
Still in code: the `[Kernel]` tag, the `kernel-line` label and the Line, project and failed-before Orders, empty or
too-long text, disguise, inferred answers, a secret written out, more than `MAX_HITS` hits, the caps and the checks
on the verdict. A request, a non-empty `owner_only`, or an answer that is missing, unreadable, doubled, for an id
not handed in (ids are made fresh each round, never two alike), or quoting the wrong sentence sends the Order to a
person; a key written twice in one object makes the keeper's whole file unread. A long sentence is handed in cut near
the words. The keeper copies from the Order, so a quote may go on past the cut. A quote other than the piece handed in
has to hold the words where this hit found them: the same word can stand in that sentence again, as a request.
`sia inbox` lists the Orders it approved past hits, with each sentence it called a mention. Picking's auto-approval
still goes by the words.
Enforced by `kernel/keeper.py` (`person_only`, `screen_problem`), `kernel/order_drafts.py` (`every_hit`, `SECRET`)
and `tests/test_screen_agent.py`.

## ADR-0042. The model gateway on macOS; a refused key is a login stop

On macOS a launch that relays (`Launch.relay`) gets two more rules in its sandbox profile, and no other launch gets either: the port this launch names
(`Launch.port`, `localhost:<port>`) and this call's gateway socket in the instance's state folder (`model.sock`). The macOS sandbox shares this
machine's network and closes every port on it and every unix socket but the name resolver's. Measured on 2026-12-16: a relay launch's profile held the
four deny lines and neither allow, and in the real sandbox (`tests/test_isolation.py`) an instance reaches neither a unix socket in its own state
folder nor a TCP port on 127.0.0.1. Linux is unchanged (bwrap's sandbox has its own network namespace).
OpenCode's port stays `GATEWAY_PORT` (8765). A cursor launch's port is what `launcher.cursor_port(state_dir)` works out from that instance's state
folder: a number in 20000-49999, pure calculation, with nothing bound and no descriptor held on the Kernel's side. The same folder always gives the same
port, so an instance relaunched from its own state keeps it, while two calls, or two instances, get two ports. That is why two cursor calls on macOS no
longer meet on one port of this machine (see #982). `kernel/agents.py` asks `launcher.cursor_port` for the cursor port and reads `GATEWAY_PORT` from
`kernel/launcher.py` for OpenCode.
Only the profile is checked here; a relay launch reaching the gateway and nothing else in the real sandbox has still to be shown on a machine.
The risk: for the length of such a call the instance can reach whatever listens on this launch's port of this machine (`Launch.port`), and that one
socket, which is the Kernel's gateway for this call: it puts in the model key itself and never hands it over. Every other port and socket stay closed.
An upstream HTTP 401 means the model key was refused: the gateway passes that answer on, sends nothing more of the call upstream, ends it and reports a login
stop (`agents.Login`), not a failed call. The key is the Kernel's own credential, so the work did not go wrong and a person fixes the gateway or the key file.
This completes ADR-0030 for macOS, where no program relays today. A change may not give these rules to a launch that does not relay, nor open another port or
socket for it.
Enforced by `kernel/launcher.py` (`GATEWAY_PORT`, `GATEWAY_SOCKET`, `cursor_port`, `_launch_rules`, `Launch.port`),
`kernel/agents.py` (`GATEWAY_SETTINGS`, `gateway`, `Gateway._heard`, `Gateway.ended_by`, `_cap_text`),
`kernel/calls.py` (`call`) and `tests/added/test_gateway_mac.py`.

## ADR-0043. Cursor is an agent program with no login of its own

A seat may name `cursor`, Cursor's own agent (`cursor-agent`) run headless, as its implementer or reviewer.
It is a supplier of its own in `kernel/supply.py`: its command line and result are read in `kernel/agents.py`, its
sandbox rules in `kernel/launcher.py`, and the rest of the Kernel asks `supply.program(name)` as it does for the others.
It ran on macOS only until 2026-12-25. On that day `tests/test_live_cursor.py` passed on a real Linux machine (Ubuntu
22.04, bubblewrap 0.6.1, grok 2.0.25) with no change to the sandbox: `agent-host` is one static native file, so the mount of
that one file is enough, and its background service, its port and the gateway's socket lie in the sandbox's own namespaces.
The same day `cursor.com/install` was found to install Cursor's older command line, a script that has the name
`cursor-agent` too but takes other options and wants a Cursor login. So `supply.py` names the installer of the unified
build, and `agent-host` is looked for before `cursor-agent`.
Five things differ from `mcode` and `opencode`, all measured on 2026-12-16 (cursor-agent's grok 2.0.21):

- it holds no login. Its model is the one `cursor.model` names in the Kernel config (MiniMax-M4 in a config that leaves it
  out, as the first ones did), through the Kernel's gateway (ADR-0030, ADR-0042), which reads the key from the file `cursor.key_file` names and puts it into the request
  itself. `cursor.models` may name a model of its own for each role the Kernel knows (`implementer`, `reviewer`,
  `triage`, `keeper`). A call in a role named there asks for that model, and a role left out falls back to
  `cursor.model` (MiniMax-M4 when that is left out too), except the keeper, which then does not run (ADR-0026). The name goes into the instance's `config.toml` as it is and
  is what the endpoint is asked for; the table it is written under is still `[model.minimax-m4]`, and `-m` still names
  `minimax-m4`. Measured on 2026-12-16 against a talkweb OpenAI-compatible endpoint:
  `MiniMax-M4` was not found there (HTTP 404, `model_not_found`), and a cursor call and then a resumed session succeeded
  with other models of that endpoint once the name in the `config.toml` was changed. MiniMax Code brings a login of its
  own in a data directory the instance reads and writes; OpenCode has a key file outside the sandbox as Cursor does, but
  runs on Linux alone, where the gateway's port lies in the sandbox's own network;
- its state is the instance's own `GROK_HOME`, and the `config.toml` in it is written by the Kernel before each call,
  with the gateway's address inside the sandbox and a key that is none. OpenCode's settings go in as an environment
  variable instead. After one call `GROK_HOME` holds the program's unpacked `runtime` too, and an
  instance's state 373 MB on macOS (grok 2.0.21) and 409 MB on Linux (2.0.25), measured 2026-12-25. The next call unpacks
  it again, because the Kernel clears all but the conversation when a call is over;
- the Kernel's pstack copy reaches it as a plugin of its own, not as a flag: cursor-agent has no `--plugin-dir`, so before
  each call the Kernel stages that copy under `GROK_HOME/.grok/installed-plugins/<folder>/`, writes the `registry.json`
  that names the folder a local plugin, and enables it in the `config.toml` (`[plugins] enabled = ["pstack"]`). Claude
  Code gets the same copy with `--plugin-dir` on its command line. It is the copy `launcher.verify_plugin_copies()`
  checks before every launch, nothing is downloaded, and no sandbox rule is added because the staged files are
  in the instance's own home. The vendor copy itself stays readable through the existing READ_ALLOWLIST (ADR-0006),
  but Cursor's file reader cannot open it: the reader first looks up every folder above a file, and the sandbox closes
  the folders above that copy. In the live records of 16 to 22 December it refused all 225 such reads ("Permission
  denied"), while shell commands in the same calls read the file. So `{pstack}` in a Cursor prompt, `CURSOR_PREAMBLE`
  included, names the staged copy (`agents.OWN_PSTACK`), and no sandbox rule changes. MiniMax Code gets a copy in its
  home in the same way; its reader has not been measured. Claude Code and Codex read the vendor copy.
  `tests/test_live_cursor.py` runs the installed cursor-agent's own reader against this, without a model.
  Measured on 2026-12-16: a staged copy was found, trusted and enabled with 60 skills (among them
  `poteto-mode`, `architect` and `unslop`) without `cursor-agent plugin install`, while a plugin the config does not
  enable is put on the disabled list and its skills do not load;

  Cursor's prompts use only the pstack plugin's `poteto-mode` guide and never `mattpocock-skills`. `cursor_prompt` drops a
  leading `/mattpocock-skills:<skill>` command (keeping its body), removes lines that name `mattpocock-skills` or list its
  skills (a line that only mentions `mattpocock` in an earlier review report stays), drops the reference to
  `docs/harness/claude-code.md`, and puts `CURSOR_PREAMBLE` in front of a new session naming only the pstack
  `poteto-mode` guide (no `_SKILLS_NOTE`); a resumed session gets no prefix again but is still cleaned. Other programs
  keep `mattpocock-skills` as before.
- it reports no dollars and no plan reading, so the Run's dollar cap does not bind it, and `plan_limits.cursor` and the
  token limits in `cursor.limits` (per call, per Run, per day) do. A call that fails prints no result line. Its reason is
  its last report on standard error (`agents.cursor_failure`), which goes into the record and never pauses the Run: what
  the service answers decides that (ADR-0033). An upstream HTTP 401 is the gateway's login stop (ADR-0042), which a
  person fixes by repairing the key file or the endpoint. A call that ends at its turn cap (`CURSOR_MAX_TURNS`) is not
  over even when `.sia/result.json` is there, because that file does not say the work is done. Its session goes on
  (ADR-0033). In the live records up to 22 December, of the calls that ended well, 285 of 1564 Claude Code implementers and
  28 of 69 Cursor reviewers wrote it again after they first wrote it, and 38 of those implementers changed code after it;
- its `-p` starts a background service in its own `GROK_HOME` that listens on a unix socket there, so a relay launch of
  cursor alone gets a sandbox rule for that folder. On macOS it gets a second one, which answers that `/private/tmp` is not
  there: where the look at that folder is forbidden, its file tools refuse every write. The other programs need neither.

Since 2026-12-25 it is the program of a new home, for both roles (`supply.FIRST`): it needs no account of its maker, works
with whatever model the person has a key for, and runs on macOS and Linux with nothing loosened. The product names no
service and no model. `sia cursor-login` asks for both, for the key and for the token limits, and writes the section only
after the model has answered one question through the gateway. Each key gets a file of its own, and the one write of the
config that names it is the switch: stopped at any moment, or with two logins at once, a home has all of the old settings
or all of the new, and a key that was tried. `sia doctor` first asks each named model itself and then has the program ask
in the sandbox, so what fails only the second time is the program, and the fix it names is one that can help.
`--agent claude-code` makes a home with Claude Code instead.
A home that is there keeps its programs. On the Linux machine named above, the same day, a new home went from `sia start`
to a merged first Order this way, with the real program and a scripted model.

Since 2026-12-30 `sia start --agent` has the program that it names take over in a home that is there. It makes doctor's
checks on the config as it would be (`config.Config`'s `change`), asks, and writes `agent.slots` once. A Run that is not over
keeps a slot of the programs that it began with, behind the new ones (`seats.others_of`, `seats.handed_to`). So doctor, the
keeper and this command look first at the programs that new work takes first (`Team.first`). Without `--agent` a home still
keeps its programs.

An instance that held the model key could spend it outside the gateway's counts, so a change may not hand the key to an
instance, nor give the cursor rules to a launch that does not relay.
Enforced by `kernel/supply.py` (`PROGRAMS`), `kernel/agents.py` (`Cursor`, `cursor_settings`, `cursor_problem`,
`cursor_outcome`, `cursor_argv`, `cursor_config`, `cursor_plugin_files`, `OWN_PSTACK`, `CursorAdapter`, `GATEWAY_SETTINGS`,
`cursor_prompt`, `CURSOR_PREAMBLE`), `kernel/model_login.py`,
`kernel/launcher.py` (`LAUNCH_ENV`, `_launch_rules`, `PLUGINS`, `verify_plugin_copies`), `kernel/plan_usage.py`
(`load_limits`), `tests/added/test_cursor.py`, `tests/test_prompt_prereqs.py` and `tests/test_startable.py`.

## ADR-0044. `sia open` runs one pinned commit of the console

`sia open` downloads SIA console, a program from a repository of its own, and runs it as the person, outside every
sandbox. It answers the inbox for the person (`sia accept`, `sia answer`), and it starts work as they would.
Code there can do all that the person can, so who chooses it matters:

- The Kernel names one commit by its full hash, `COMMIT` in `kernel/console.py`. A branch or a tag can be moved by
  whoever holds the console's repository; a commit cannot. It arrives by plain git over https from the public
  repository. A new one arrives only with a new Kernel, by a pull request whose author read what changed.
- What came is judged by its content, not by where it came from or by what git reports. The Kernel works out git's own
  ids from the files and compares them with `COMMIT`: a file changed, added, lost, or replaced by a link gives another
  id. It does so after a download and before every start. A copy that fails is never run. It is downloaded again once,
  and when that fails too the command ends.
- These ids are SHA-1. Nobody is known to be able to make a second content for a hash that already exists, which is what
  replacing a pinned commit takes. Two contents with one hash can be made by whoever writes both, and the console's
  author could already put anything in the commit itself. Reading it before it is pinned is what covers that.
- The copy is in `~/.sia-open`, outside every home. The sandbox denies an agent every write outside its own two
  folders, and on macOS every read of the person's home folder too. No setting, Order, Line or command of SIA's own
  can name another commit, address or folder. `kernel/console.py` is in `kernel_line.WAY_BACK`, so no Run can change
  that file. It is no way back, but a rollback would not undo what a bad page did. With `kernel_line.scope` `all`,
  which is off by default, a Run can still propose changes to other files that `sia open` goes through, such as
  `kernel/cli.py`. The approver of that Kernel change is what stands there.
- A request from this computer is not yet the person's. On macOS an agent reaches the page through a proxy that
  forwards to this machine, and `Origin` is only a header. So the page answers without a key only with its empty
  shell, and the key is in the link, after `#`, which a browser sends to nobody. The link goes to the terminal, to the
  browser and to a file in `~/.sia-open` that only the person can read. On macOS it is in no command line, because an
  agent there can read those of every program: the default browser gets it through `osascript`, one named in `BROWSER`
  through that file. On Linux it is in the browser's command line, which agents cannot see there, but other accounts
  of the computer can.
- An agent on macOS may also listen on a port. A page that it leaves on an address stays in the browser as a service
  worker, and would get the next link opened there. So the sandbox keeps ten ports from every agent (`PAGE_PORTS` in
  `kernel/launcher.py`). A page takes its home's own one of them, the next one when that is taken, and a random free port
  only when all ten are. Its address is then the same at each start, so a tab that is still open works again once the new
  link is opened. `--port` names another port, and says what that costs. On Linux an agent has a network of its own. A
  cookie would not do for the key: a browser sends it to every port of the machine.
- A home's page holds a lock on a file in that folder, which has its link, for as long as it lives. A second `sia open`
  goes by that, never by who answers on a port. A page somebody started by hand has no such lock, so another starts
  beside it, on another port.
- A person who is logged in from another computer reaches the page through the port forwarding of their own ssh, so it
  never has to listen to the network. The Kernel does not know how they log in: `SSH_CONNECTION` names an address inside the
  server's own network, and nothing names the port, the key file or the name in their ssh settings. A guessed address would
  look right and fail, so the printed line has a gap for what the person knows. No browser is started then, because it would
  come up where they are not.
- The page listens on 127.0.0.1 only. It keeps what it knows of each home apart. For a home in the temporary folder, such
  as the demo's, `sia open` has it kept beside that home, so removing the demo removes that too. The copy of the page
  and the small lock file stay in `~/.sia-open`.

`sia open --app` puts SIA among the person's apps, and a click on it runs `sia open --clicked`:

- A page can outlive the command that started it. After a click no terminal is there for it to live in, so the page is a
  process of its own, and it ends by itself after a day in which no request with the key has come. Time that the computer
  sleeps does not count. An open tab sends one at least once a minute, but a tab that the browser put to sleep sends none.
  Browsers do that to a tab that nobody looks at, so a short time would end pages that people come back to. Until it ends,
  such a page costs about 25 MB of memory, measured on macOS after ten minutes without a tab. Who comes back later than
  that sees the browser's own error, that it cannot connect, and clicks SIA again. A page that a terminal shows ends with
  its command, as before.
- The app is text that stays when SIA changes, so it holds only what a click lacks: the installed `bin/sia`, the home, the
  `PATH` and the proxy of the terminal that made it. No link, no key, and no proxy that has a password in it. A Python is
  named by name alone, because the path of one version is gone after its next update. Which commit runs, and whether its
  files are whole, is decided at each click, as for every start.
- A folder of that `PATH` that lies in the project where the person stands stays out of the app. An agent can change what
  such a folder holds later, and that would run at a click, as the person.
- A click runs in the folder `/`, and there a version manager may choose another Python than in a project. So
  `sia open --app` first runs what the app will run, as it will run it, and writes no app when that fails.
- A click ends with the page or with one sentence. Whoever clicked can end nothing by hand, so the click does it. It ends
  what holds the lock of its home's page when that is not usable after the time its step takes: 5 seconds for a page that is
  up, 10 for one that starts, 3 minutes for a command that may be downloading. A draft that SIA is writing for the
  person at that moment is lost, because the page keeps it in its memory alone. A click goes only by the process in
  the locked file. What holds up the download for another home it leaves alone, and says so.
- What an app needs to say is said in a dialog, by the app itself and not by SIA. SIA's own sentence stands alone there. Its
  exit code, 4, says that there is one. With any other code SIA did not start, because its Python is gone for example, and
  then the app says how to make it again. An app stays when SIA changes, so that number has to stay too.
- What the locked file says stays as it is. An older `sia open` reads it too, on a home whose Kernel went back for
  example, and knows no word more. So a start by a click writes its process and its commit in a file beside it. That
  counts only for the process that holds the lock. A click ends such a page at once when SIA names another commit since. A
  page that a terminal shows it leaves alone for as long as that answers.
- What such a page prints, its link too, goes to a file in `~/.sia-open` that only the person can read, new at each start.
- A tab can stay open for weeks, and SIA is updated meanwhile. So the server of a page that a click opened looks which SIA
  answers for its home. When that is another one, and nobody is at anything on the page, it runs `sia open --renew`. This
  gets the newer page while the old one goes on. Only the next call ends the old one and starts the new one, at the same
  address and with the same key, and the tabs that are open go on with it. The key goes from one page to the next by the
  standard input, since an agent on macOS can read a command line and an environment. For about a second nobody has the
  address. So this is done only on one of the ten ports where no agent can listen. When a click comes in the same moment,
  its page stays. The page's server asks, and not the new Kernel's dispatcher: only the server knows whether somebody is at
  something, and it has the environment of the click.

`--console <folder>` runs a copy the person names, unchecked: their own program, their own choice, for that one time.
What the pin does not hold: a mistake in the pinned commit, a Python or git on the person's `PATH` that is not what it
says, or another program of theirs that changes a file between the check and the start.
What the key does not hold: whoever is given the link. And on an address that is not one of the ten, an agent of a Run can
listen once the page has ended: a tab that is still open there and loads again shows that agent's page.
Enforced by `kernel/console.py` (`COMMIT`, `_whole`, `_already_up`, `_make_way`, `_show`, `_clicked`, `renew`),
`kernel/desktop.py` (`App`), `kernel/launcher.py` (`PAGE_PORTS`, `network_rules`), the console's own tests of its key and of
how it ends, `kernel/kernel_line.py` (`WAY_BACK`), `tests/test_open.py`, `tests/test_desktop.py`,
`tests/test_isolation.py`, `tests/test_kernel_scope_all.py` and `tests/test_release.py`.

## ADR-0045. A new home starts from a version SIA made, and follows the Kernel until somebody changes it

`master` carries a copy of one version of SIA's own part, the seed, and `kernel/seed.json` names the version and each
file's sha256. `bin/seed take` writes both from the mirror branch, without what is about that home's owner: papers, goal,
decisions, quoted words, and the numbers and place of the owner's Orders. It holds the list of what it takes out, and it
stops when a version no longer says one of them. `ownership.NEW_HOME_FILES` are written for a new home instead.
Before this the seed was a first version kept by hand, and it stayed 288 versions behind: a project's own Line was
ignored and picking could not run. The first copy was exact, and it told a stranger's agents to look for their Orders in
the maintainer's repository. A copy in the repository works offline and from any checkout, and a reviewer can
read what changed; fetching the version during setup would do neither.
A home in which nobody changed SIA's own part follows the seed of its Kernel: the first Run after `sia switch-kernel` stores it
as the next version and starts from it. At first no seed reached a home that had versions, to protect what SIA had changed
there. So a home that only works on its owner's projects kept the instructions of its first day, and each repair of them
needed a command, a clone and knowledge of both. Now that protection holds where there is something to protect: the version in
use stays when a Run or `sia switch-sia` made it, and when a person went back to an older one. No self-change check runs, as
for a new home: `tests/clean_home.py` tries each seed with its Kernel before a release.
A change may not edit the seed by hand, let a release go out with an old or partly copied one unless a person names that
version, let text about one owner into it, or let the seed replace a version that a Run made or a person chose. The Kernel Line
may not change the list (`WAY_BACK`).
Enforced by `bin/seed`, `VersionStore.follow` in `kernel/versions.py`, `tests/clean_home.py`, `tests/test_seed_project.py`,
`tests/test_seed_tool.py`, `tests/test_fresh_home.py` and `tests/test_version_store.py`.

## ADR-0046. What waits for the owner says what SIA would answer

SIA says of each thing that waits for the owner's yes or no what it would answer, `yes` or `no`, and why, in words for
somebody who writes no code. That is each approval in the inbox without a usable opinion of the triage agent, and each
Order that failed or has no yes. The owner decides.
Before this, nine things waited in one home for up to four days. Their texts named functions, files and condition numbers,
and the keeper said why a thing was the owner's, never what it would say.
The keeper does it in its round, because it has the records, the limits and the way to a model already. It is a request of
its own, after the one about chores and Orders, with rules of its own (`kernel/advice_policy.md`), so that a text which the
model cannot handle takes no verdict from an Order that has nothing to do with it.
The request has the list of the Orders that are open or finished, because a title is enough to see that a matter is done.
An advice stands until its text changes or it is old. It is old when more than six hours passed and SIA finished an Order
since, because that can have done what the advice says is missing. Then all that are from before that Order are asked for again,
in one request as far as they fit, so the model sees two that contradict each other side by side. An old one stays until the new
one is there. When SIA last finished an Order it reads in its own record, without GitHub. So a home where nothing is finished
asks nothing again, and a busy one about once in six hours while up to ten things wait.
When an answer comes that does not serve, the thing is asked about three times at most: with up to nine others, then with two,
then by itself. After that it has no advice, or keeps its old one, until its text changes.
A request that gets no answer at all does not say whose fault that is: the time ran out, the model service was away or
turned it down, or the program ended with an error. How it ended decides that, not the words of the error. So it is no try.
But what was in it goes behind the rest and into smaller requests, so one thing that the model cannot handle keeps the
advice from no other. All that were in such a request rest, for one interval, and twice as long after each further one in a
row, a day at most. So with an interval of half an hour a day without the service costs six requests, however much waits,
and one more for each thing that is new. The next answer ends all that. An answer to the request about chores and Orders
shows that the service is back, so it ends the rest. How often each thing was in a request without an answer still counts,
because the model may not be able to handle one of them. A plan limit, a token cap, a login or a stop counts nothing. When
the request about chores and Orders gets no answer at all, the advice is asked for all the same.
Advice changes nothing: no setting, no mode and nothing in `keeper.allow` makes an answer of it. It is kept with the title and
a digest of the text it is about, so it does not show beside a text that SIA knows to be another one. But `sia inbox` does
not ask GitHub. When somebody edits an Order there, the old advice goes only at the keeper's next look: after up to
`interval_minutes`, or longer while the owner has paused new work or the keeper's model cannot be asked. The next advice is
about the text on GitHub, while the inbox still shows an Order that failed or was handed up as it was then. So the advice
names its title where that is another one, and `alone` says that the text is.
A yes to an Order looks at its text on GitHub. When that is another one than the latest advice is about, SIA says no once,
and the advice goes. An owner who read an older advice is not told, because SIA does not know what they read. A page that
shows advice compares what it showed itself.
The Kernel says which thing the owner should answer by itself, not together with others in one click (`alone`): a change
to the Kernel, a word of the screen that the keeper did not show to be a mention, what the keeper or the Kernel left to the
owner before, a text that was cut, an Order with another text on GitHub than its last Run had or the keeper handed up, and
what `person_only` keeps for a person. The keeper can add to this. It can take away only a word of the screen, by the rule it
has for a verdict (ADR-0040).
The text of an Order that only a person may approve goes to the keeper in `waiting.md`, and in no other file of a round. Keys
are taken out first.
A home without a keeper asks no model. There is no setting to turn the advice off: a Kernel from before it takes a `keeper`
key that it does not know for a broken config, and the whole keeper would be off for whoever goes back to that Kernel.
Enforced by `kernel/advice.py`, `kernel/keeper.py` (`round_main`, `Watch`), `kernel/order_ops.py` (`approve`),
`kernel/inbox.py` (`text`, `records`) and `tests/test_advice.py`.

## ADR-0047. On Linux a project reaches the package hosts that the person names

`sia project packages <name> yes` lets the test command of a project, in `sia project try` and in the check of a Run, and
the agents at the stations of its Runs reach the hosts in `projects.<name>.packages`. Without it nothing in the Linux sandbox
gets a package, so a project whose tests install what they need could not be used at all.
The way out is the relay of ADR-0039: `CONNECT <host>:443` for a listed name, never to this machine or its local network. It is
no second network. The machine's own network, or one that a user-space program gives the sandbox (`pasta`, `slirp4netns`), would
also reach the services of this machine and its local network, and a test could look for hosts that nobody named.
A yes writes the hosts of npm, Yarn, PyPI, crates.io, Go, RubyGems and Packagist (`projects.USUAL_PACKAGES`) into the config, so
the person sees each one there and can take one out. `yes <host>` adds a host. Only the name of a host is taken, no address.
Two that installers are sent on to are not among them, because everybody can put a file there: `storage.googleapis.com`, where
Go's proxy sends for some modules, and `codeload.github.com`, where most packages of Composer are. SIA names the hosts that the
tests asked for in vain, ten at most, and the one command that allows them. For a host that is allowed and was not reached all the
same it says why (`egress.Relay.missed`), so that nobody allows it once more for nothing.
The word is the person's alone. No Order, label, agent, Line or file of a project can set it, and a project gets none from another.
It is read from the real config each time a program starts, so a `no` counts for the next one, also while another setting is wrong
and SIA goes by the config from before. A `yes` counts for the Runs only once that setting is right. The answer to it says so
and names the setting. The reason of a Run can stand in a public repository, so it only says that `sia doctor` names it. While that
file cannot be read, nothing is open. A Run's record does not keep it.
SIA's own checks, its own part's Runs, the orchestrator, the keeper and the triage agent get no such way out, and a project's
tests do not get the address of any model.
What an agent of the project can read, it can send to those hosts, because a registry also takes what somebody publishes. On macOS
an agent reaches the whole internet already, so there the command changes nothing.
SIA does not guess from a test command whether it installs packages. When the tests of a project without the word fail, the text
ends with the command that gives it.
Of a try that did not pass SIA keeps the hosts that the tests asked for in vain, not what it said of them. `projects.about_packages`
makes the sentence for each reader from these hosts and from what is open by then, so it never offers a host that is open already.
A Run whose check failed after it asked for a host that is closed is not handed back: no agent can open one. It ends with the
reason and the command. It is handed back when the tests had passed without that host before (`projects.fails_without`), such as the one
to which a tool reports its use. A check that failed without the word asked for no host, so it is handed back like any other.
Enforced by `projects.packages`, `projects.set_packages`, `launcher._checked`, `launcher.serving_egress`, `agents.with_packages`,
`kernel/egress.py`, `tests/test_packages.py`, `tests/test_egress.py` and `tests/test_linux_isolation.py`.

## ADR-0048. SIA's branch is your branch, with the finished work on top that your folder never had

In a home without GitHub, SIA works on a copy of its own, and nothing connected that copy with the person's folder. The person had to
connect the folder again before SIA saw a newer commit, and to type a `git pull` from SIA's copy for finished work. SIA
built on old commits without a word, and git refused that pull as soon as both sides had gone on.
Now SIA's branch in that copy is the person's branch as it is, plus one commit for each finished Run that the folder never had.
SIA makes no merge commit there, so one `git revert` takes a finished Run back.
When the person's branch is at another commit than last time, forward or not, SIA's copy goes there too, and those commits
are put on top anew, as `git rebase` does. This happens before each Run of a project and again before its work is merged, when
the folder is connected again, when its tests are tried, and at `sia project bring`.
A first version merged the two histories, and had to guess what it means that one side lacks a commit. A key that was amended
away came back, `git reset` ended in a merge by hand, and after merges in both directions a deleted file came back. This rule leaves
nothing to guess. What the folder had and has no more was thrown away, also work of SIA that had been there.
Finished work that does not fit any more, because the person changed or removed the same lines, is set aside (`refs/sia/aside/`).
SIA names it and goes on from the person's commits, so it holds up nothing, as a pull request with conflicts holds up nothing. It
is tried again whenever the folder moves. The person takes over by hand what they want of it, and leaves it out
(`sia project leave-out`), until they have SIA offer it again (`sia project offer`). Both were options of `bring` first. Whoever left out
one of three then got the other two into their folder with the same command.
Each finished Run is tried by itself. SIA first set aside with it all that was finished later. Whoever then left out what they
were told to leave out lost work that fits. git cannot tell which Run needs another one. The project's tests can, at its next Run.
Only where a change does not fit and would fit with one that the person left out, SIA says that it builds on that one. Nothing is
wrong with their files then, and to have SIA offer the other one again is the whole way out.
A second version kept SIA's copy where it was then, and gave the person the `git` command that merges the two. Every command of
git that merges overwrites a file that git ignores and says nothing, and this one brought back a commit that the person had just
thrown away. So SIA names no such command any more.
SIA remembers which finished work it offers no more (`refs/sia/left/`): what the person left out, and what they changed or
removed after it had come. Without that, SIA's silence would mean that it is in the folder. Which commit both had in common
last is remembered for each folder and branch (`refs/sia/seen/`), as another folder never had what this one had.
SIA's copy keeps the commits from before (`refs/sia/before/`), so `sia changes` still finds what a Run made. A key that was ever
committed stays there too, and has to be changed, as after any push.
A Run goes on from the copy as it is when the folder is away, and says so in its last words: a disk that is not plugged in is no
reason to stop.
Finished work goes into the folder only by `sia project bring`, a person's command. The folder only goes forward. What is in no
commit is not overwritten, also what git ignores or what is only staged, as nobody else has it. While a rebase of that branch
stands still, nothing comes: at its end git writes the branch without looking at what came meanwhile. Nor does it when the git
worktree that has the branch open is not at its place. That is no sign that it was deleted: its disk can be away, or it was moved,
and then the branch would go on under it. git has to say that the worktree is there, with that branch open. A plain folder can
stand in its place, and there git answers for the repository around it, which has another branch open. SIA tells the person no
`git worktree prune` either, which forgets each worktree that is away, with the commits that only it has.
No hook runs at that step: a hook can be a file of the project, which an agent wrote, and it would run as the person, outside the
sandbox. Their other settings of git count, as a filter such as that of Git LFS makes the files there.
The folder that was connected last is the person's own, and SIA goes by the branch that it was on then. A folder that SIA does not know
is asked about once, even when it has nothing new: two projects made from one template share commits, and SIA would bring the
work of one into the other.
Enforced by `kernel/own_folder.py`, `project_tree.forward` and `tests/test_own_folder.py`.

## ADR-0049. Any folder can be a project, wherever SIA's own Orders are

Whether a project was a folder or a repository on GitHub followed from the home. One whose Orders are on GitHub took only
repositories there, so a person with a folder first had to make a repository for it, and then to pull each finished change back.
Now the project itself says it. The `repo` of a folder is `local/<name>` (`desks.is_here`). Its Orders, its pull requests
and SIA's copy of it are in the home, in every home (`Project.here`, `Desk.here`).
Nothing about it goes to GitHub. An Order for it among SIA's own ones there would tell everyone who reads them what is
in the folder. So there its queue is always its own, whatever the config says of it. SIA's own agents write there too:
the one that picks work, the keeper and the triage. So they hear nothing of a project with a queue of its own
(`desks.of`).
A folder that is a clone of a repository on GitHub is a folder too: its finished work comes into it with `sia project bring`
(ADR-0048). Who wants pull requests connects the repository, which every home takes too (ADR-0056).
SIA starts from a commit. A folder without one gets it from SIA, on the person's yes (`new_folder.make`), so that nobody has to
write git commands first. The AI reads every file in it. So what can hold a secret stays out, and with it what a tool makes anew
and what is larger than 50 MB. A link that leads out of its folder stays out too: SIA works on no project with one, and would refuse the
folder with its first commit. SIA names these before the yes, and in `.gitignore`. It goes by names and cannot see a secret
inside another file, and it says that too.
SIA looks in the project's files for the command that tests it, and only suggests it (`new_folder.found_check`). A command that finds no
test passes for ever, and nobody would notice. So SIA suggests none that it can see to test nothing, to hide a failure, never to end,
or to miss some of the tests. No file says for sure that a command reaches them all. So SIA names the file that it goes by and tries
the command once, and the person sees its last lines.
A project without tests is connected with the check `true`. An older SIA can run that too, and it passes each time. It says nothing
about a change, so SIA says that the project has no tests yet, and nowhere that they pass (`Project.has_tests`).
Enforced by `projects.registry`, `project_tree.channel`, `tests/test_any_folder.py` and `tests/test_new_folder.py`.

## ADR-0050. Where nobody but SIA makes commits, SIA makes them

ADR-0049 gave a folder its first commit. SIA goes by commits after that too (ADR-0048), so a person who never makes one was left
behind. The next piece of work started from the files of the first day, without a word. When SIA's work touched a file that they had
edited, `sia project bring` told them to commit it first, and there the way ended for them.
Now SIA makes that commit itself, where the project says so (`projects.<name>.saves`): before a Run goes on from the folder,
before finished work comes in, and before it tries the tests again. It is one of the person's commits as any other, so all of
ADR-0048 holds for it as it is.
Who has it follows from the history. When a folder is connected and nobody but SIA ever made a commit there, it is on, else it is off.
Whoever commits by hand decides what is a version, and half a change of theirs is none. It is settled once for a folder, so a first commit by
hand later does not end it, and `sia project saves` changes it. Another folder of the same project can have commits of other people. So where
it is on and the person names another folder, the history of that one decides, and SIA says so when it ends. It never begins that way, as a
person can have said no.
A Run takes what is new twice, at its start and before its work is merged, and SIA saves both times. The tests then run on what the
folder has at that moment, and the work fits there. So a page that is half done in an editor can come before the tests, and
they can fail on it. The other way the work would be tested on old files, and would not fit when it comes in.
The AI reads what is in a commit. So the rules of the first commit hold for each new file (`new_folder.look`). A file that is in a
commit already goes in as it is now, whatever it is called. SIA writes nothing in `.gitignore`: without a yes that would be one more change of
theirs that they did not make.
A repository inside the folder stays out, as a project with a submodule is one that SIA cannot work on. So does a link that leads out of its
folder, also where a file was that is in a commit: that file is then gone in the next one.
Each piece of work says at its end which new files stayed out, why, and what to do when one is to go in (`Holds.left_out`). Without it a whole folder
could be missing, and nobody would know. It is a note and no question, as the work goes on without them. What `.gitignore` leaves out is not
named: the person said that. Nor is what a tool makes anew, which would stand there each time and which nobody misses.
The person's own git makes the commit by its parts (`add`, `write-tree`, `commit-tree`, `update-ref`) in an index of its own.
`git commit` would run hooks, sign, and take what is staged as it was. The parts do none of that, and a filter such as that of Git LFS
still makes its pointers. The real index follows before the branch does. Cut off between the two, everything is staged and
nothing is lost, and the next time makes the commit.
When SIA cannot save, a Run goes on from the last commit and says so at its end, and nothing comes into the folder.
One lock for each project (`folder.lock`) keeps a save apart from another one and from work that is just coming in, of which it would
take the first half for the person's. The lock of a landing does not do: it is held while the tests run.
A bring that git broke off left such a half too, and the next save took it for the person's, with a file gone that git had only
taken away to write it anew. So before git begins, the folder's own git gets a folder `sia-coming`: the two commits, what git is to write
or to clear, and each file that stands there, as a second name of it. A disk without second names gets a copy, and there a file that goes back
gets its place only once the copy is whole. When git stops, also at Ctrl-C, SIA puts each file back at once. When SIA was
ended too, the next save, bring or start of a Run does that first, and says how many files that were. The old files are kept because git cannot
always make them again: the filter that made it stop may be the one that they need. A file that the person has changed since stays as they have
it. Where git made a folder in the place of a file, that folder goes again. If something is in it by then, SIA names the folder and waits.
What git wrote is known by its content, and what it was cut off in ends with a whole page of the disk. git works on an index of its own
there, so its lock does not stay in the way of the person's git, and it holds a lock on `sia-coming` for as long as it is at work.
When all of it had come before SIA was ended, the next one finishes it, also after a commit that the person made meanwhile. What they took back
in that commit, and have in their folder as it was, does not come again. git does not wait
until a file is on the disk. So when the computer went off then, a file can be missing or cut off, and SIA writes it again. Before SIA lets go of
`sia-coming`, it waits until each of these files is on the disk. It asks that for each one: `sync` waits for what every other program writes too.
Then `sia-coming` gets another name in one step, and is rubbish. What SIA may not delete in it holds up nothing, and goes a later time. A file that
the person locked in the Finder is named before git begins, as git cannot replace it.
What the person saves in the very moment in which git brings something in can be lost, as with `git pull`: git looks at a file first and writes it
later. That is short, but where a filter fetches large files, as that of Git LFS does, it can be minutes. SIA does not notice it.
A disk of a Mac finds a file under its name in other capitals too. So where SIA's work changes only these, the old file is neither what comes nor in
its way: git takes the old name away, and SIA writes the new one as it writes a missing file. Nothing can be taken back by then, so a filter of
theirs has to make that file once before git begins.
Enforced by `own_folder._save`, `project_tree.save`, `project_tree.mend` and `tests/test_own_folder.py`.

## ADR-0051. A new try begins with the change that failed

An Order that failed is tried again in a new Run. That one began from nothing, so it made the same change a second time, often one of
which Review had found a single fault.
Now it gets what the failed Run left. In its workspace, `last-try/change.patch` is the whole change, and `last-try/review.md` is what
Review said of it last. A note at the end of the Order's text tells both stations, as it does after a merge conflict (ADR-0016).
The builder puts the change in, and the Kernel does not. So the builder can see that the whole way was wrong and take another. The files
have moved on since then, and what no longer fits is settled by hand and not between conflict marks.
Only what a Run left that Review had judged is handed on, as any other change can be half of one. When that Run worked on after the last
report, the change is newer than it, and the note says that this can be. A Run that a person gave up is passed over, so a new one begins
with what the failed Run before that left. Both stations can read the folder and neither can write there, so what Review said is what it
said.
The note has a heading of its own, and so has the one after a merge conflict now. An Order that SIA drafted ends with a section for
programs, which SIA shows to no station. Without a heading the note was a part of that section, and nobody read it.
An agent wrote the change, so the Kernel reads it as it does for Review (`build_review_copy`), and what stays out of a review copy stays
out of this.
What the person answered to the questions of the failed Run goes along as long as the text of the Order is the same, so nobody is asked
twice.
It is a help and no condition. When the failed Run's folders are gone, or its change has more than 5 MB, the new Run begins from nothing,
and the event `last_try_left_out` says why. Review judges the whole change anew, so nothing passes more easily.
A change to SIA's own part is not handed on either when another version came in while it was made. It was brought onto that version, so it
can take out what came with it. The Kernel asks a Run about that before the swap, and looks only at what came in while it worked. The new
Run begins after all of it, so nobody would ask, and what the first Run was refused for would go in. At first such changes were handed on.
No comparison of the files tells the harmful ones afterwards. That takes what the Run had made before the other version came, and the Kernel
deletes this when it refuses the Run.
An Order is known by its number, and gets nothing of a Run that worked under another title. Numbers can begin anew, as when SIA's own queue
moves to GitHub.
Enforced by `review_copy.last_try`, `tests/test_last_try.py` and `tests/test_orchestration.py` (`ReturnForFixes`).

## ADR-0052. SIA tries a failed Order once more by itself

A Run that failed took the Order's yes with it, and the Order waited for a person. In one home 33 Orders of SIA's own part and of
projects had failed after Review had judged their change. A person had 13 of them tried again, each with its text as it was, and 11 of
those tries worked. The other 20 were never tried again. The person had added nothing but the yes, and since ADR-0051 a new Run begins
with the change that failed.
So the yes now stands for one more Run. The Order's text is the one that was approved, and Review judges the whole change anew. When the
second Run fails too, the yes is over and the Order waits for the person.
It happens once for an Order, also when it has another title by now. The records of the Runs say whether one has failed at it like that
before, so there is no count that could be lost. After a Run that did the Order, one that was opened again begins anew. The Order's record
names the Run after which SIA tries again (`again`), for all who tell where an Order stands.
SIA does not try again by itself where the person has the next word:
- An Order that changes the Kernel. The approver's no ends such a Run too (ADR-0023).
- An Order for which they have to do something first: open a host that the tests asked for in vain, or repair a project whose tests SIA has
  never seen pass. The next Run would end the same.
- An Order whose title or text on GitHub is not the approved one any more, or that they held, dropped or closed.
An Order whose Run failed before Review had judged its change waits at once. What does not work there can be the way to Review, and there is
no change to begin with. Review's word on a plan, on a project's own Line, does not count.
Each second Run counts for the failure-streak gate (ADR-0021), so a program that does not work still stops new work after five. With the
Runs of that home the gate would have closed about three times instead of four, as most second Runs succeed and end such a streak.
SIA's own picking stops after two Orders that failed (ADR-0024), so there an Order counts once it has failed for good.
Enforced by `order_queue.settle_item`, `desks.Items.again` and `tests/test_once_more.py`.

## ADR-0053. Antigravity works with a Gemini key, and runs its commands by a tool of SIA's

A seat may name `antigravity`, Google's Antigravity for the command line (`agy`) run headless, as its implementer or reviewer. So a home
can work with Google's Gemini models. The program gets what Cursor gets (ADR-0043): an instance of its own, the pstack copy as a plugin
there, its prompt on standard input, and the Kernel's gateway as its one way to a model. Cursor stays what a new home starts with.
The way in is a Gemini API key, in the file that `antigravity.key_file` names. A Google account is no way in. Antigravity keeps that login in
the login keychain, which no instance of this program may read (ADR-0010), and Google's terms let no other program use it. Starting the
program through its headless mode is what those terms allow.
How a model service is spoken to is one object in the settings, `wire`: `agents.Chat` for OpenAI's way and `gemini.Gemini` for Google's. It
says which requests pass, how the key goes into one, how a refusal reads, what an answer used, and how the Kernel asks a question of its
own. The gateway names neither service. Google says with HTTP 400 that a key is none, names a day's quota that is used up in an HTTP 429, and
says with HTTP 402 that the credit paid in is used up. Each of its models has a quota of its own. The program asks small models beside the
work, for a title or a search, so a refusal of one of those stops nothing. After a refusal that will not pass soon, such as a limit on the
spending, `agy` ends by itself. That is no failure of the work, and the call waits as for a quota (ADR-0035).
`agy` works only with models that it knows by itself. One that it does not know is not there, whether Google has it or not: the login
asks the program too (`own_models`), and a Run waits for another name instead of failing (`agents.Gone`). A name may end
in a level of effort, which `agy` takes off and sends as a setting of its own, so the gateway compares names without it. One of its
models has another name at Google's service, and `kernel/gemini.py` holds that name. The tests with the installed `agy` ask for each model
that it lists, and so find the next one.
Some networks reach Google only through a proxy. So for this program alone (`by_proxy`) the gateway goes through the proxy that `network`
names. It asks the proxy for a tunnel and checks the service's certificate at its own end, so the proxy learns the service's name and
neither the key nor the work. The model services of Cursor and OpenCode are reached directly, as before.
`agy` opens a terminal for every command, and has no setting against it. The macOS sandbox closes terminals, and it stays that way. The
program's settings deny its own tool for commands by name, and `kernel/command_tool.py` takes that one's place. It is a tool server (Model
Context Protocol) which `agy` starts beside itself, in the same sandbox. A command gets no terminal and no input, the environment without
what is there for `agy` alone, and a time limit. What it prints goes into a file of at most 256 MB, of which the model sees both ends.
`agy` cuts a message of more than 192,000 bytes and works with the rest, without an error. So the Kernel starts it with none over 190,000.
At each start it wants to report its use to Google, and has no setting against that in this mode. On macOS it is therefore started with
proxies that lead nowhere, and the tool for commands gets the real ones back. On Linux it has no network.
The tool servers and hooks in the folder where it starts begin by themselves (`.agents/`). A reviewer starts one folder above the change
(`review_copy`), so a change begins nothing in its own review. A change may not move that start into the copy.
On Linux the program stands behind the opt-in of ADR-0039, until somebody has seen it work there.
A change may not open a terminal or the keychain to this program, nor send its requests past the gateway, nor have the Kernel use a login
that belongs to Google's own programs.
Enforced by `kernel/gemini.py`, `kernel/command_tool.py`, `kernel/agents.py` (`Chat`, `Antigravity`, `AntigravityAdapter`),
`kernel/supply.py`, `tests/test_gemini.py`, `tests/test_command_tool.py` and `tests/test_antigravity.py`.

## ADR-0054. A Run begins with the open pull request that has to do with its Order

The change that an Order asks for may exist already, in a pull request of the owner or of another program. SIA did not see it and built
the same a second time.
Now the first Run on an Order gets it. In its workspace, `pull-request/change.patch` is what the pull request changes, as GitHub shows
it: a picture or another file that is no text is only named there. `pull-request/text.md` is what its author wrote. A note at the end of
the Order's text tells both stations, as it does for a failed try (ADR-0051).
It is the newest open one by a trusted account (ADR-0036) that names the Order, that GitHub closes together with it, or that the Order
names. The one that SIA opens for each Run does not count. SIA looks only in the repository where the Order stands. So an Order in SIA's
own queue for a project in another repository gets none, not even when it gives the full address.
The builder sees whether it does what the Order asks, and puts it in. The Kernel does not, for the reasons in ADR-0051. Review judges the
whole change anew, so nothing passes more easily. A new try goes on with what the failed Run left, and not with the pull request.
The Kernel neither closes that pull request nor writes on it. Only its author knows whether something in it is still wanted. The one that
SIA opens for the Run names it, so GitHub shows there that the two belong together.
It is a help and no condition. When GitHub does not answer, or the change has more than 5 MB, the Run begins from nothing, and the event
`pull_request_left_out` says why.
Enforced by `review_copy.pull_request`, `tests/test_last_try.py` and `tests/test_orchestration.py` (`ReturnForFixes`).

## ADR-0055. A person's own words become an issue, with whichever program SIA works with

`sia order write [--project NAME] --json` reads a talk from standard input and answers with its next entry: a draft of an issue, or one
question that only the person can answer. It is for SIA's page. So a person need not know how an Order is written, and no other program is
needed for it than the one their SIA has.
The talk is one list. An entry is `{"text"}`, what the person said, `{"question"}`, SIA's question, or `{"title", "body"}`, SIA's draft, as
the person may have changed it. What comes out of one call goes into the next as it is, and SIA keeps nothing between them. When there is no
next entry it answers `{"why"}`, in words for a person, with exit code 1 when no answer came and 2 when it was refused. A draft is only a
text. Nothing is filed, approved or started, so this is no Run and takes no seat. A pause and `sia stop` are about Runs, so it works then
too: the person just asked for it.
The first program of the home's seats that nothing holds back writes it. One is held back while its plan is used up, while its tokens for the
day are used up, and while its login is on record as broken and a look finds that it still is. A call would be refused, and what is on record
for the Runs beside it would move. When all are held back, the answer says why the first one is and until when. Where the Kernel can ask the
program's model by itself (`calls.ask`), it does: one request, no tool and no process, with the model that the program's calls of the role
`triage` use. Every other program is started in the sandbox with that role, in an empty folder, and its last words are the answer. Both get
the same words, and one function reads both answers. One that cannot be read is asked for once more, with what was wrong.
Each of the two tries has a folder of its own. The Kernel stands in no sandbox, so it writes nothing where a program has worked: a link there
could lead to any file of the person's.
Most programs take their prompt on the command line, where every program on the computer can read it. So the words are in a file in that
folder, and the prompt only names the file. No event holds one of them: `wish_written` says which program and model, how long, how many
tokens and what came. The folder goes as those of the keeper's rounds go: the last 20 stay. The folder under `run/` in which the program
keeps its own copy of the talk goes with the call. What a killed call left there goes with the first wish after an hour. MiniMax Code alone
keeps its conversations elsewhere, in its own data folder (`mcode.data_dir`), and SIA deletes none of them.
The model knows what SIA has of the project on this computer, and no network is asked for more. Of Orders on GitHub those are the ones that
had a yes. Each part stands between marks, with every `<`, `>` and `&` in it escaped, so a README or a title that closes a mark or gives orders
stays a text about the project. What comes back is a title and a body or a question, within limits, without characters that nobody can see
but the two that join and part letters (U+200C, U+200D). The limits are for a model: a draft that the person has changed is taken as it is.
An issue has to fit into one Run. Two of SIA's own Orders were too big for one, so a wish that is bigger becomes its first step, and the
draft lists the others under the heading `## Later, not part of it`. The text of the issue is the only place that has them: the page reads
them there once that step is done, and has the next one ready to send with the rest of the list. A question about which step comes first
would be one more thing for the person to know.
A change may not have this file an Order, and may not put a person's words into a command line, an environment or an event. Enforced by
`kernel/wish.py`, `kernel/wish_rules.md` and `tests/test_wish.py`.

## ADR-0056. A repository on GitHub can be a project in every SIA

A new SIA keeps its own Orders on this computer, and such a home took only folders. Who had a repository on GitHub and wanted
pull requests there first had to make a second, private one for SIA's Orders, and then to change the Kernel config by hand.
One setting, `github.kind`, answered two questions. Now each has its own answer, as for a folder (ADR-0049). `github` says where
SIA's own Orders are, and no more than that. `projects.<name>.repo` says where the code of a project is (`Project.here`). Its
Orders are in SIA's own queue, wherever that is, or with `"queue": "own"` they are issues in its repository (`desks.orders_of`).
So where SIA's Orders are on this computer, only the branches and the pull requests of such a project go to GitHub.
`gh` does all of SIA's work there. Without it or its login `sia project onboard` refuses before it changes anything, and names the
command that repairs that. `sia doctor` counts `gh` as needed once one project is on GitHub.
The rules for a public repository, the keychain and trusted accounts hold for the repository of a project in every home
(ADR-0010, ADR-0036). In one whose own Orders are on this computer, nothing was public before. Now a project there can be, so
the keychain rule counts it.
An Order on this computer has no address on GitHub. `#12` in a pull request would lead to another thing there, and the merge of
one that says "Closes #12" would close that. So the pull request gives the number in words. The stations hear of the Order as #12
and write so, and the Kernel turns the numbers of Orders into words, but not one that no Order here has, as that can only
mean something on GitHub. For the same reason no open pull request is looked for that names such an Order (ADR-0054).
The Kernel of 0.4.0 starts with such a config, and says of an Order for that project that it has no GitHub channel. Older
ones take the repository for one that is kept on this computer, work on an empty copy, and nothing of it reaches GitHub. So
the guide has such a project taken off before the way back to one of them.
A change may not take a home whose own Orders are on this computer for one that has no GitHub.
Enforced by `project_tree.channel`, `desks.keychain_exposed`, `onboard.look`, `project_flow._said` and
`tests/test_github_project.py`.
