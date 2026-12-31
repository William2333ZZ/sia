# ADR-0023. The Kernel Line: SIA changes its own Kernel, judged by the old one

A Run can change Kernel files only on the Kernel Line. The running Kernel judges every candidate, an approver
approves one exact fingerprint, and the guard watches the new Kernel after the swap. The other decisions in
force are in [README.md](README.md).

## What holds

- The Line is off until `kernel_line.enabled` is `true`. An Order takes it when it carries the `kernel-line`
  label; while the Line is off, such an Order is refused before any agent works. A candidate that also touches SIA's
  own part is refused.
- The running Kernel judges. The gate reads its lists as literals from the running Kernel's own copy, never from
  the candidate. It runs when the implementer hands work back, again after approval, before any candidate code
  runs, and once more under the swap lock.
- Three scopes, set by `kernel_line.scope` and `kernel_line.core_tier`:
  - `open` (default): existing files under `ALLOW_ROOTS` that are not in `FROZEN` or `PINNED`, and new tests
    under `ALLOW_NEW`. `PINNED` files, all of `tests/` among them, stay byte for byte. Nothing is deleted.
  - `core_tier: on` adds the other files in `FROZEN`, except the gate, credentials and guard classes. A core
    candidate also needs a passing core review by a second agent, bound to its fingerprint.
  - `all`: any Kernel file except `WAY_BACK`, the way back after a bad swap: the guard, the Kernel store and swap,
    the round-trip check, the limits, the login readers, the service installer, `bin/` and `.github/`. Also
    `kernel/console.py`, which names the downloaded program that `sia open` runs as the person
    ([ADR-0044](README.md#adr-0044-sia-open-runs-one-pinned-commit-of-the-console)), `kernel/seed.json`, what a new home
    starts from (ADR-0045), and the README's pictures in `docs/assets/`, which no diff can show.
- Every scope: at most 20 files and 200,000 bytes per file, no links or special files, and a diff short enough
  to read (600 lines, 900 in core or `all`, 160 columns a line). A candidate's `.py` files hold only printable
  ASCII, newlines (no tabs), CJK ideographs (U+4E00 to U+9FFF) and the 15 Chinese punctuation marks in
  `kernel_line.ALLOWED_PUNCTUATION`.
- Approval: a person, or a role the owner configured, approves every Kernel change, for its exact fingerprint.
  `kernel_line.approver` in the Kernel config says which: `coordinator` (default), `shadow` or `checks`. A
  person approves with `sia approve-kernel <Run> <fingerprint>`, at least 12 characters of it, or refuses with
  `sia reject-kernel`.
- The approver reads the whole summary in `sia kernel-pending`, and the approval records that summary. Its diff
  shows every line that changed with the ten lines before and after it, and a new file whole. Below a changed
  Python file it names the definitions that changed, and the unchanged lines that a quote far above them turned
  into text or back into code. In core it shows three lines around a change, and then each changed definition in
  full. So a change costs what it changes, however long the file is. Files once counted whole, and one new line
  in `kernel/cli.py` cost 511 of the 900. Every row of the diff counts against the line cap, once per 168
  columns, deleted files included. A wider row is an existing prose line, which the column cap does not cover.
  So the diff holds at most 900 x 168 columns, and the whole summary is capped at 195,700 characters. Over a
  cap, the candidate is refused whole. The pull request's body is the whole summary when GitHub can hold it
  (60,000 characters). When it cannot, the body says so and gives the summary's length and sha256, the files and
  any lost tests, but not one line of the diff.
- After approval the Kernel checks the candidate: the old Kernel, the new one and the old one again must read
  each other's state, no related existing test may newly fail, be newly skipped or give no result where the old
  Kernel gives one, and `tests/added/` runs in an outer sandbox. A bad exit code that no failed test explains is
  refused, whatever the old Kernel does. Then it stores the tree under its fingerprint, merges the pull request and
  switches the Kernel.
- Each check has one name: `candidate_checks.ORDINARY` lists what an ordinary change is checked for, and
  `kernel_checks.KERNEL` what a Kernel change is, every ordinary one included. The Run keeps how each ended for its
  candidate, saved as each starts and ends, and `sia kernel-pending` shows it, before approval and, given the Run,
  after the Run has ended. A check ends as passed, failed, incomplete (every test that ran passed, some did not run),
  not runnable here or not run; only the first is a pass, and the others say why. A check that is only a part of a
  larger one is recorded as that, and the list says where the candidate's own copy is the judge.
- One gap is known. A test made while its module loads is in no list read from the files. When its class breaks before
  it runs, nothing says that it is missing if other tests of its module give results and a test that cannot run here
  explains the bad exit code. No test here is made that way.
- With `kernel_line.require_guard` (default true) nothing is switched in unless the guard is ticking. In the
  trial period the guard rolls back to the last good Kernel if the dispatcher is not up 180 seconds after the
  switch, or its heartbeat is 600 seconds old on two ticks. A rollback closes the Line and bans the fingerprint
  until `sia reopen-kernel-line`. A new Kernel passes after 5 good Runs, or after 24 hours with at least one.
  The Runs that it started before the guard's first look at it count too.
- Limits: `max_waiting` 1 Run of the Line at a time, from its first step until it is over, `per_day` 3 changes that go
  to wait for approval or fail their core review, `checks_timeout_seconds` 3600 for each check after approval. Each
  change is made from the Kernel in use, so the first one that is switched in makes every other void. An approved Order
  that meets one of the first two limits, or a closed Line, waits in line and starts by itself later.

## Which docs the Kernel Line may change

| Scope | Docs a candidate may change |
|---|---|
| `open` (default) | `docs/operator-guide.md`, `docs/build-your-own-line.md`, the Lauren Tan note in `docs/research/`, and `docs/linux/vm-test.sh` |
| `core_tier: on` | also the records in `docs/adr/` and `kernel/keeper_policy.md`, after a core review |
| `scope: all` | also `README.md`, `SECURITY.md`, `tests/added/README.md` and every other Kernel file outside `WAY_BACK` |

No scope can change a picture in `docs/assets/`: a person does, in a pull request. No scope reaches
`CODING_STANDARDS.md`, `GLOSSARY.md` or `docs/agents/`: they are SIA's own part.

## Where core code imports opened code

When an opened file changes, the core code that imports it changes with it. The gate cannot stop that; only the
approver reading the diff can. There are two such places, and `tests/test_kernel_line_open.py` fails on a third:

- `kernel/own_commands.py` imports `kernel.query`: SIA's own commands read data through it. `query.py` stays open
  because it is small and read-only, and the shape check refuses imports it did not have.
- `kernel/cli.py` imports `kernel.sia_switch` for `sia switch-sia`, which a person runs. The switch passes the same
  checks as a normal swap before anything is swapped in.

## What each core file prevents

The core review asks each core file's purpose from `core_review.CHECKLIST`. A core file without an entry there
falls back to this table.

| Path | What it prevents |
|---|---|
| `kernel/kernel_line.py` | The lists and the static gate. Changing it loosens the gate for the change itself |
| `kernel/kernel_approval.py` | Where approvals live, who may approve, the fingerprint. Changing it can forge an approval or unbind it |
| `kernel/kernel_summary.py` | The summary the approver reads. Changing it can hide part of the diff |
| `kernel/core_review.py` | The core review and its checklist. Changing it can pass a core change unreviewed |
| `kernel/ownership.py`, `kernel/boundaries.py` | What counts as a Kernel file; the boundary scan. Changing them can relabel a Kernel file as SIA's |
| `kernel/resuming.py` | Which stopped Runs carry on by themselves. Changing it can resume a Run a person stopped |
| `kernel/onboard.py`, `kernel/claude_login.py`, `kernel/login_check.py` | Project registration (a public repository only with the person's word), credentials and the login check |
| `kernel/cli.py`, `kernel/__main__.py`, `kernel/__init__.py`, `bin/` | The entry points: approve and stop come in here; `bin/test` runs the whole check |
| `guard/`, `kernel/service.py` | The guard (rollback, hard stop) and the service installer |
| `.github/` | Code owners and workflows on GitHub |

## Why

SIA must be able to improve its Kernel, but a candidate must never judge itself, and a bad Kernel must be
reversible without the Kernel's help.

## What a change may not do

Loosen the gate from inside a candidate, approve a fingerprint other than the one checked, or remove the way back.
`core_review.CHECKLIST` names what each core file prevents.

Enforced by `kernel/kernel_line.py`, `kernel/kernel_flow.py`, `kernel/kernel_approval.py`,
`kernel/kernel_checks.py`, `kernel/core_review.py`, `guard/logic.py`, `tests/test_kernel_line.py`,
`tests/test_kernel_line_open.py`, `tests/test_kernel_scope_all.py`, `tests/test_core_review.py`,
`tests/test_kernel_approval.py`, `tests/test_kernel_flow.py` and `tests/test_guard.py`.
