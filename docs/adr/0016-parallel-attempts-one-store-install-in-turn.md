# Parallel: several Runs at once in one version store, queuing to swap versions

The user wants several SIAs to improve SIA itself at the same time. Several separate SIAs would change into
several SIAs that cannot be merged back. So the decision maker decided: **one SIA, one version store, several Runs
at once**, and each finished Run queues to swap versions. The decision maker also set ten hard rules (locked
Order #25). This record sets how it is built. It amends the second half of "swapping versions is serial, and only
one Run at a time" in ADR-0011; swapping versions stays serial.

## How many at once

Kernel config `parallel_attempts`: the most Runs at once. If it is not set, it is 1: `sia serve` and `sia resume`
work as before, one Run after another in one process, without the dispatcher (hard rule 8). The shared parts (file
locks, reservations, queuing to swap versions) still run; with only one Run their result is the same as before. A
wrong value (not an integer of 1 or more) refuses to start, with a plain message. `sia run` still does one Run
after another.

## Who runs what

- **The dispatcher** (`sia serve` / `sia resume`, `kernel/parallel.py`) holds the run lock and runs no Run
  itself. It starts a **separate supervisor process** for each Run (the old supervisor, `Kernel.worker = True`),
  at most `parallel_attempts` at once, and starts another when one ends.
- The dispatcher creates each Run's id and work copy, so ids never repeat.
- Each supervisor process moves one Run forward the same way as before (work -> deterministic checks ->
  self-change check -> swap in). When the Run has an outcome, the supervisor closes the Order or marks it failed,
  as `serve` does.
- **No Order is taken by two Runs** (hard rule 2): dispatch skips an Order that has a Run in progress or stopped
  partway.
- Processes, not threads: the supervisor's stop, signals, process groups and state files were already written for
  "one process moves one Run forward". More processes need no change to them.

## Queuing to swap versions (hard rules 1, 3)

- Each Run starts from the current version at the time it starts (it reads the version number and then copies
  that version, so it never records one version and copies another).
- The swap-in step holds `kernel/state/install.lock`, so only one swap happens at a time.
- The current version is still the one the Run started from: swap in as is.
- Another Run has already swapped in: three-way merge this Run's change (starting version -> candidate) onto the
  new current version (`kernel/merge.py`; line merges use `git merge-file`).
  - **It merges**: the merged tree becomes the new candidate. It goes again from the deterministic checks and
    through the self-change check once more, and is swapped in only if they pass. If the current version changed
    again at swap-in, merge again.
  - **It does not merge**: open a new workspace `work/<Run>-merge<round>` on the new current version. Its
    baseline is the new current version, and it holds the merge result (text conflicts keep `<<<<<<<` markers).
    The work stage runs again from the start: the implementer resolves it, the reviewer reviews it (the review
    copy holds all of this Run's changes against the new current version), then the checks run. A conflict note
    is added after the request text given to the Workflow and after the Order body; the agreed fields do not
    change (hard rule 9).
- **Do not overwrite others' changes**: whenever a merge happened, the Kernel checks once before swap-in. What it
  checks is "the changes other Runs swapped in after this Run started" (the version this Run first started from
  -> the current version).
  - A file this Run did not touch at first must be exactly the same in the candidate as in the current version.
  - In a file both sides changed, every line the other Runs added must still be there.
  - A file the other Runs deleted must still be deleted.
  - If any of this fails, the swap is refused, and the failure note names the files. So when two Orders change
    the same place, either both changes end up in, or the later Run fails and says why.

## Shared things

- **Total limit** (hard rule 4): before each call, the budget is worked out under `kernel/state/budget.lock` and
  recorded as this Run's reservation (`reserved_usd`). The reservations of other Runs in progress count as
  "already spent", so the budgets handed out at the same time never add up to more than the total limit. The
  reservation is cleared when the call ends. When money is only reserved by others (not spent yet), this call
  waits for them to release it; it does not stop as if it had reached the limit. The per-Run limits do not
  change.
- **The decision maker's inbox items** (hard rule 5): an inbox item already records which Run it came from. In
  parallel mode `sia answer/accept/reject` do not take the run lock; they lock only the inbox file. When the
  dispatcher sees that a Run waiting for the decision maker has all its questions answered, it resumes **that**
  Run (the same Run, the same session); `sia resume <Run number>` does too. A Run waiting for the decision maker
  does not keep new Runs from starting.
- **Stop** (hard rule 6): all supervisors watch the same stop switch, and no supervisor clears it. `sia stop`
  waits for every Run in progress to stop; the dispatcher clears the switch only after they have all stopped.
  `sia resume` without a number resumes every stopped Run; `sia abandon` needs a number when several Runs are
  stopped.
- **Records** (hard rule 7):
  - Events are appended one at a time, each in one write; each carries the Run id.
  - Approving and locking Orders, the decision maker's inbox items, and the fake GitHub's read-modify-write all
    happen under file locks.
  - State files and summaries are first written as temporary files named with the process id, then renamed.
  - `sia status` rewrites the summary from the state at that moment: how many Runs are in progress, and which
    stage each is at (work / checking the candidate / self-change check).
- **Old home directories** (hard rule 10): the new fields (`reserved_usd`, `first_base`, `rebases`,
  `merge_rounds`) all have defaults. Old state, old records and old version stores work as they are. The id in a
  decision maker's answer gets one more part only after a merge; old ids do not change.

## Considered Options

- **Several separate SIAs**: the decision maker rejected this; see the start.
- **Threads**: the supervisor's signal handling, stop and process groups would all need rewriting, and the state
  would be shared Python objects. Not taken.
- **Fail straight away when the merge fails**: the simplest, and acceptance allows it; but hard rule 3 requires
  sending it back to the implementer. Taken: send it back, with the "do not overwrite others' changes" check as
  the backstop.
- **Rely on the reviewer alone to keep others' changes**: reviews miss things. Not taken; the Kernel does a
  mechanical check and would rather refuse wrongly.

## Consequences

- The check works by file and by line. If this Run merges back **lines** another Run **deleted**, the check
  cannot see it. In a file both sides changed, a line another Run added that was reasonably rewritten also looks
  "missing" to a line check. The second case does not fail straight away; see "Others' changes are missing"
  below.
- One Run may be merged and checked again for several rounds. Each round costs money and time and counts against
  the per-Run limits.
- If the Kernel exits unexpectedly after one stage is done but before the rest is done (in the middle of swapping
  versions), this Run is recorded as failed instead, and the Order can be done again as usual.
- If the dispatcher exits unexpectedly, each supervisor process finishes its own Run as usual (and closes out its
  Order itself); after that `_recover` handles Runs nobody took over.
- `sia run` and `sia serve` still exclude each other (the same run lock).
- Refilling slots (#39): `sia approve` does not take the run lock, so you can approve while SIA runs. The approval
  records were already read and written under a file lock. When the dispatcher sees the approval records change,
  or a slot free up, it takes the next item at once. At other times free slots look at GitHub every 60 seconds.
  This also holds when the parallel count is 1: `sia serve` picks up a newly approved Order once it finishes the
  one in hand.
- In parallel mode `sia serve` stays running like a task queue (#39). The approved Orders are the queue.
  - When the queue is empty and every slot is free, it does not exit: it reports "空闲，等新工作" ("idle, waiting
    for new work") once (event `idle_waiting`), then waits quietly.
  - `sia stop` or Ctrl-C makes it stop and clears the stop switch; with no Run stopped partway, the exit status is
    0.
  - `sia serve --until-idle` stops when done, as before. With a parallel count of 1 the behaviour does not change:
    it stops when done.
  - `sia status` shows how many slots are busy and which items are still in the queue.
- GitHub fails for a while (#39): read-only calls (get an issue, list issues) are retried 3 times, 1, 3 and 6
  seconds apart. Writes are not retried: there is no way to know if the other side did them. If it still fails:
  - No Run is in progress: stop with a plain message, with the exit status of the "stopped partway" kind.
  - Some slots are still working: the dispatcher does not exit. It waits for them to finish and tries again every
    30 seconds meanwhile.
  - GitHub cannot be reached when the implementer checks the Order before starting: this Run stops as if stopped,
    and can be resumed.
- Queuing to swap in (#39 addition): only one Run at a time goes through the stage "merge -> candidate checks ->
  self-change check -> swap in".
  - Runs that have passed review queue in order of arrival in `kernel/state/landing.json` (read and written under
    `landing.lock`). On its turn a Run is first merged onto the current version of that moment, checked once
    more, then swapped in.
  - While a Run is in this stage, nobody else can swap the current version, so each Run is checked at most once.
    The exceptions: a merge conflict sent back to the implementer, and `sia rollback` rolling back the current
    version.
  - A queued Run still counts as "in progress", and `sia status` writes "排队等换版本" ("queued to swap
    versions"). The stop switch works as usual: a queued Run stops when stopped and queues again when resumed.
    Time in the queue does not count as run time.
  - If the process at the front of the queue exits unexpectedly, it is taken out of the queue, so the queue
    cannot get stuck.
  - Tradeoff: before, the checks ran in parallel with others and the merge came at swap-in. A Run that swapped in
    fast made a slow one redo its checks again and again (in a live run one Run redid them 3 times). Now the
    swap-in stage is serial: when 4 slots finish review at once, the later ones wait for the earlier ones'
    checks. Checks are never wasted, and merged content is always checked before it is swapped in.
- Checks fail after a merge (#39 addition): the merge works, but the merged candidate's own checks or the
  self-change check fail. This is sent back to the implementer, the same as a merge conflict.
  - The new workspace is based on the new current version and carries the original text of the failed checks.
    After the fix it goes through the reviewer and the checks again.
  - A Run is sent back at most 2 times (merge conflicts and failed checks counted together); beyond that it is
    closed out as failed.
  - If, after a send-back, the changes made on the new current version fail the checks themselves, the merge did
    not cause the failure, and the Run is closed out as failed.
- Others' changes are missing (#39 addition): the check before swap-in finds that lines another Run swapped in
  are missing from the candidate. This is sent back to the implementer. (Counted separately from batch 3 on; see
  the end.)
  - The new workspace is based on the new current version, and its note lists the missing lines (file and
    original text). The implementer either keeps them or explains in the change note, one by one, why each was
    moved or rewritten.
  - The reviewer sees the same list, confirms one by one that these lines are still there or kept in an equal
    form, and writes this in `overwrite-check.md` in the reviewer's area.
  - Once the reviewer has written the confirmation, the Kernel no longer blocks those lines by line (events
    `overwrite_confirmed`, `overwrite_accepted`). If more of others' lines go missing beyond the list, it blocks
    again as before.
  - Without the reviewer's confirmation, nothing is swapped in. If the send-backs are used up and some lines are
    still unconfirmed, the Run is closed out as failed and the current version does not change.
  - Tradeoff: the final word is the reviewer's written confirmation; the Kernel cannot judge "kept in an equal
    form" by itself. The protected rule is "no one's changes may go missing unless the reviewer confirms each
    one", and that does not change.
- The dispatcher restarts (#39 addition): after the previous dispatcher exits unexpectedly, the supervisor
  processes it started keep running. A new `sia serve` is not blocked by them: it takes them over (event
  `workers_adopted`). They keep their slots, and each slot is refilled when it frees up.
  - In parallel mode, Runs stopped partway or waiting for the decision maker do not block `sia serve` either.
    Each keeps its own Order and waits for `sia resume` or `sia abandon`.

## Batch 3, part 2 additions (kinds of wasted starts and wasted work that live runs showed)

- Follow-up Orders wait for their source Run to swap in (#100): an Order a Run files with `file_issue` while it
  works records its source (`source` in `kernel/state/items.json`).
  - While the source Run has not ended (including queued to swap in, or stopped partway), the Order is not
    dispatched; the queue line in `sia status` says "#N（等第 M 次尝试换上）" ("#N (waiting for Run M to swap
    in)").
  - The source Run swapped in, or finished with nothing to swap in: dispatch as usual.
  - The source Run failed or was abandoned: withdraw the approval (event `approval_withdrawn`), leave a comment on
    the issue and tell the decision maker. To be done, it must be approved again.
  - Orders filed while working on a self-change check task do not record a source (that is a separate task).
- Approved, but the issue is already closed (done, or closed by hand by the decision maker): the approval is
  withdrawn when the next item is taken (event `approval_cleared`), and the queue line no longer lists it.
- Touched files that belong to the Kernel: no longer refused straight away. It is first sent back to the
  implementer once to fix (event `kernel_files_handed_back`; it shares the send-back limit of the merge kind). The
  note says that SIA's own decision records are numbered from 1001. Only if it still touches them after the
  send-back is it refused.
- Note for merge conflicts: when a conflicting file has already been deleted in the current version, the note
  says "这个文件已被第 N 版删除" ("this file was deleted by version N").
- The decision maker's answers: questions the decision maker answered while a Run was working are recorded on
  that Run (original text). They are attached at the end of every later material given to the implementer and the
  reviewer, and they are not lost when the work is sent back to be redone.
- No self-change check when only research records change (#90): a candidate that changes only `docs/research/`
  against its starting version runs only its own checks and skips the self-change check. In parallel mode it is
  swapped in directly if there is no conflict.
  - The list of inert paths is in the Kernel (`INERT_PREFIXES` in `kernel/version_flow.py`), so SIA cannot change
    it. Docs that instances read as rules, and all code and tests, are not on it.
  - The version record says `self_check: false`, and the data of `sia versions` (`kernel/query.py`) carries this
    item; the change log says "只有研究记录，没有做防砖化检查" ("only research records, no self-change check
    done").
  - If one other file changes too, the checks run as usual.
- "Others' changes are missing" is counted separately (the lesson of a-0064):
  - Its count is kept apart from the merge kind (conflicts, failed checks after a merge, touching Kernel files),
    with a limit of 2 each. Even if merge conflicts used up their count earlier, it can still be sent back at
    least once.
  - When a merge conflict is sent back, a first list of lines others swapped in is made at the same time: those
    already missing from the merge result, plus those in files that did not merge that would be lost if the
    implementer's version were taken as it is. The implementer keeps or explains them, and the reviewer confirms
    each one (also written in `overwrite-check.md`). The formal check before swap-in still runs as before.
  - A Run that was sent back for a merge conflict and passed review again queues to swap in right after the Run
    now in this stage and after other priority Runs (event `landing_priority`). That way others cannot jump ahead
    of it again and again so that it never catches up. The limits stay as before.


## Addition: raising limits while running, resuming while running (2026-12-09, the lesson of live Run a-0080)

- The total limit `total_usd` has been removed (ADR-0021). With it went the shared budget across all Runs and
  their reservations against each other.
- The per-Run limits (time, backstop dollars, calls per provider) are read from the current config at every
  check: if the decision maker raises them while SIA runs, a Run in progress uses the new values at once.
- While SIA runs as a long-lived service, `sia resume [Run number]` no longer answers "已经有一次尝试在进行" ("a
  Run is already in progress"). Instead it hands the Run to the dispatcher to resume:
  - it records `resume_requested`, goes ahead of newly dispatched work, and is picked up when a slot frees up;
  - it still counts as the same Run (`resumes` goes up by 1).

## Addition: an Order has at most one unfinished Run at a time (2026-12-09, live Run a-0114)

a-0111 did #262. It passed review, and in the few minutes while it was publishing and queued to swap in, its state
was "success" but it was not swapped in yet. The new Kernel's dispatcher treated only Runs "in progress, stopped,
or waiting for the decision maker" as holding an Order. So it dispatched #262 again as a-0114, which ran 23
minutes for nothing. This had nothing to do with old or new Kernels; switching the Kernel only made the new
dispatcher happen to start its first round in those minutes.

- "Unfinished": everything except failed, abandoned, and succeeded and swapped in (or with nothing to swap in)
  (`runs.unfinished`). Before dispatching, all Runs are checked this way, whichever Kernel started them.
- If an Order is still dispatched twice: before each step the supervisor checks whether the same Order has an
  earlier Run that has not finished. If so, it closes this Run as "abandoned" (`duplicate_closed`):
  - it calls no agent;
  - it does not touch this Order's approval or labels;
  - it does not count toward consecutive failures (ADR-0021).
