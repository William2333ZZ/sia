# ADR-0019: The Kernel is stored by version, each Run uses the copy it started with, and switching the Kernel does not stop work

Status: adopted (locked Order #88, 2026-12-09)

## Context

Switching the Kernel used to be manual work for the decision maker: wait until SIA had stopped completely, switch the
fixed Kernel copy (sia-run) over, then restart. It was switched 7 times in one day, and each time meant clearing
everything out and sitting idle for about ten minutes. The config could not be changed while SIA ran either.

## Decision

### Each Run carries its own Kernel

- Kernel copies are stored by version in the Kernel store: `<home>/kernel/kernels/<id>/`. Each is a whole repository
  file tree (the Kernel code, `bin/sia`, and the Kernel's own copies of its documents and skills).
  - The id is "tag or commit name-first 8 characters of the commit hash".
  - A copy is first put in a temporary directory, checked to be complete, then renamed in one step. A crash part way
    leaves only the temporary directory, which is cleared next time.
  - SIA's instances cannot read or change it (the Kernel store is outside the sandbox, ADR-0006).
- Which copy is in use now, and which one was the previous one, is recorded in `kernels/current.json`.
- When the dispatcher dispatches a new Run, it records the current copy in the Run state (`kernel`). That Run's
  supervisor starts from that copy from start to finish, including on resume.
  - What travels with the Run and never changes part way: the orchestration protocol, the sandbox and launch
    arguments, the way usage is recorded, and the merge and check logic of the version-swap step (#88 item 4).
  - Runs that started before this decision have no such record; they use the dispatcher's own copy.

### `sia switch-kernel <version>`

Only the decision maker runs it, in a terminal. Instances cannot write the Kernel store from their sandbox, so they
cannot reach the effect of this command.

- The version is a tag or commit in the Kernel repository (taken out with `git archive`).
  - The first time, give `--repo <Kernel repository>`; after that it is remembered.
  - On the first switch, the copy that is running now is stored first, as the "previous" one.
- **Rolling switch** (the old and new copies have the same state format):
  - Runs that start from now on use the new Kernel; Runs in progress each finish on their own copy, as before;
  - the dispatcher switches itself to the new Kernel in its next round: it restarts itself from the new Kernel with
    the same command line (the process id stays the same) and takes over the slots still running.
  - Before it restarts, it waits until every supervisor it just dispatched has taken over. After that it reaps the
    child processes that have exited, so they do not look as if they are still alive.
- **Drain** (the state formats differ):
  - No new Runs are dispatched. It waits until every running Run has ended or stopped part way, then swaps in the new
    Kernel, then dispatches again.
  - "Waiting to swap in" is recorded in `current.json`: if the dispatcher crashes meanwhile, it goes on draining after
    it restarts.
  - With no Run running, it switches at once.
- `sia switch-kernel --back`: go back to the previous copy.
- The state format is written in `STATE_FORMAT` in `kernel/kernels.py`. To read another version's format, the Kernel
  only reads this one line of its source; it does not run it.
  - Adding only fields the old Kernel ignores needs no change.
  - A change in the way things are written that the old Kernel cannot read must add one to it.

### Changing the config needs no restart

Before each new Run, the dispatcher checks whether the Kernel config has changed. If it has, it reads it again: the
parallel count, the slots (`agent.slots`), the limits. Runs already running are not affected: their set of programs
was fixed when they started, and the supervisor reads the config itself when it starts. If the change is broken, the
dispatcher keeps using the config from before the change and tells the decision maker.

## Considered Options

- **A git worktree for each Run**: needs the run directory to be a git repository, and would bring `.git` into the
  Kernel store. A plain file tree from `git archive` is simpler, and git operations do not change it.
- **Keep the dispatcher as it is, and let only new Runs use the new Kernel**: the logic of dispatch itself (choosing
  Orders, queueing, self-checks) would then stay on the old version forever, and only a restart could switch it. So
  the dispatcher must switch too.
- **Old and new dispatchers at the same time**: two processes would choose Orders at once, and the same Order could be
  taken twice. "The same process swaps its code" (exec) avoids this.

## Consequences

- The rolling switch happens only with parallel dispatch (`parallel_attempts` above 1, which is how the live run
  works).
  - `sia serve` and `sia run` with a parallel count of 1 run the Run in the current process, and use the new Kernel
    only at the next start.
  - `sia resume` starts the supervisor from the copy each Run recorded.
- A Run that stopped part way during a drain still uses the Kernel it started with when it resumes after the swap.
  The new Kernel must be able to read the state that Kernel wrote. That is the migration to handle when "the state
  format goes up by one"; this decision does not provide it.
- Copies in the Kernel store are not deleted automatically. Each is a few MB; this is left alone for now.
- The first use of this command in the live run:
  1. first switch sia-run to a version with this feature the old way, and restart;
  2. then run `sia --home <home> switch-kernel <tag> --repo /Users/hhdz/SIA/sia-run` once;
  3. after that, give only the tag.

## Appendix: after a Kernel switch, whether a candidate touched Kernel files is judged against its own starting point (2026-12-09)

In the live run, after seed-launch-7 was swapped in, a Run (a-0073) that had started under seed-launch-6 and stopped
before the swap was refused when it resumed. The reason given was "changed ADR-0006, deleted ADR-0019". In fact this
was the difference between the old and new Kernels, not the candidate's change:
- the check compared "the Kernel's read-only files in the work copy" with "the Kernel running at that moment";
- that Run predates this ADR, so it had no record of the Kernel it started with, and its resume ran the new Kernel's
  code.

The fix:
- When the Kernel puts read-only files in the work copy, it records which files it put there and what they contain
  (`kernel_visible` in the Run state, written only by the Kernel). The check of whether a candidate touched Kernel
  files compares against that.
- Read-only files that only the new Kernel has, added after the Run started, were never in the work copy, so they do
  not count as "deleted".
- Old Runs with no record: use those files in the work copy's starting point (baseline) that the Kernel stored;
  failing that, use the Kernel the Run started with.

Why the tests did not catch it: in the rolling-switch test, the two Kernels differed by one line of Kernel code only,
and the read-only files shown to the instance were the same.
- Now the two Kernels in the test differ in their read-only files too: the second one adds ADR-0019 and changes
  ADR-0006.
- Two tests were added: start under the first Kernel, stop, switch to the second Kernel, then resume with the second
  one's code (one with a record, one without). In both, the candidate is swapped in.
- With this fix removed, both fail.

