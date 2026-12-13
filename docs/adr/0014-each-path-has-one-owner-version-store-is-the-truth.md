# Each path in the repository has one owner; the version store is the truth for SIA's own part, the GitHub repository is the published record

ADR-0013 items 2 and 3 require: the seed version is a complete project; before a swap, the Kernel runs the
candidate's own checks. This record settles who owns each file and how the checks work (Order #26). The decision
maker's proxy settled these first: the version store is the only truth for the running SIA; Kernel paths are a
fixed list written in the Kernel, and everything else belongs to SIA's own part; the checks of SIA's own part do
not depend on Kernel code; cheap, deterministic checks come first. The implementer decided the rest below.

## Ownership

The list is in `kernel/ownership.py`. Only a Kernel change request can change it.

| Owner | Paths |
|---|---|
| Protected Kernel | `kernel/`, `bin/`, `tests/` (the Kernel's own tests, including the integration test run through the Kernel, `tests/test_orchestration.py`) |
| Protected Kernel, visible to instances (read-only) | the fourteen decision records `docs/adr/0001` to `0014`, and `docs/research/lauren-tan-engineering-philosophy.md`, which they cite; the repository's `.gitignore` |
| Protected Kernel (number range) | decision record numbers 0001-1000: the Kernel's later decision records use this range, and SIA cannot take numbers from it |
| SIA's own part | everything not on the list. In the seed version: `sia/` (the code and its own tests `sia/tests/`), `GLOSSARY.md`, `CODING_STANDARDS.md`, `docs/agents/`. Decision records that SIA writes itself later (from `docs/adr/1001` on) are here too |

## What is the truth

- **SIA's own part**: the truth is the current version in the version store. A version's file tree holds only
  SIA's own part, and **a path in the tree is the path in the repository**.
- **The Kernel part**: the truth is the repository that holds this Kernel code (kept up by sessions outside SIA).
- **The GitHub repository** is the published record of both together: Kernel paths come from the Kernel, all
  other paths come from the current version, and the two do not overlap. Publishing the current version to GitHub
  is a mechanical overwrite: delete every path in the repository that is not on the Kernel list, then put the
  version's file tree in as it is (Order #28). The Kernel does not pull SIA's own part from GitHub (the limit in
  ADR-0010 still holds).

## What instances see

The work copy = a fresh copy of the current version's file tree + the files on the Kernel list that are "visible
to instances". The workspace of the self-change check, the copy used to run the candidate's checks, and the
baseline and review copy that `workflow_host` builds are all such a complete tree.

The Kernel's code, the Kernel's tests and the command-line entry point are not put into the work copy (ADR-0007:
the Kernel is outside the working directory; Kernel code also holds scoring details, for example the format of
the standard self-change task).

The Kernel copies the read-only files it puts into the work copy fresh from its own copy for every Run, and does
not store them in versions. So there are never two copies that drift apart. If an instance changes or deletes
them, or creates `kernel/`, `bin/` or `tests/` in the work copy, the candidate is rejected outright. The failure
note says which file it touched, and that the change must go through a Kernel change request.

## Who owns the glossary and the decision records

- **`GLOSSARY.md` belongs to SIA's own part.** Instances change it when they use grill-with-docs and
  domain-modeling; it is the working vocabulary. Where it disagrees with the Kernel, the Kernel code and the
  decision records the Kernel owns win. In review, the reviewer should count such a disagreement as a reason to
  fail.
- **The fourteen existing decision records belong to the Kernel.** They set the direction and the Kernel
  boundaries that the decision maker and the builder decided. If an instance changed them, the Kernel would not
  change with them, and the text would become false. An instance that wants to overturn one writes a new decision
  record that gives the reasons (in SIA's own part); what needs a Kernel change goes through a Kernel change
  request.
- **SIA's own decision records** go in the same `docs/adr/` directory, numbered from 1001, and belong to SIA's own
  part; 0001-1000 is kept for the Kernel. Each range is managed on its own, so later Kernel decision records never
  clash with SIA's numbers. If a candidate adds a decision record numbered 1000 or below that is not on the Kernel
  list, the Kernel refuses the swap, and the note names the number to use. This way the mattpocock-skills
  convention (`docs/agents/domain.md`: read `GLOSSARY.md` and `docs/adr/`) works as it is.
- **`CODING_STANDARDS.md` belongs to SIA's own part.** It is prose written for instances (ADR-0013 item 1). Where
  it says something is "already guarded by a program", what the Kernel actually does is what counts.

## Whether `docs/agents/` is correct in the repository instances see

- `domain.md`: correct. `GLOSSARY.md` is in the root directory and the decision records are in `docs/adr/`. One
  sentence was added: which decision records belong to the Kernel, and that changing them gets rejected.
- `triage-labels.md`: correct. The labels are the five the repository uses.
- `issue-tracker.md`: the original text had `gh` work out the repository from `git remote -v`. The Kernel builds
  the work copy's git, and it has no remote, so `gh` cannot work it out. The file now names the repository
  `William2333ZZ/sia`, and every `gh` command gets `-R William2333ZZ/sia`.

## Checks of SIA's own part

- **Command**: run `python3 -m unittest discover -s sia -t .` in the root of the version's file tree, that is,
  every `test_*.py` under `sia/`. It is written in `CODING_STANDARDS.md` and
  `kernel/candidate_checks.CHECK_COMMAND`. It uses only the standard library and does not import the Kernel, so it
  runs in the work copy and in a checkout outside SIA.
- **How the Kernel runs it**: in a copy made only for this, of the candidate (a complete tree), it runs this
  command in the sandbox of `kernel/launcher.py`, as the implementer. `python3` is replaced by the Kernel's own
  Python interpreter: the first `/usr/bin/python3` on the sandbox's PATH is Xcode's forwarding program, which
  cannot write its cache in the sandbox, and it failed when tested. The implementer may hit this too when running
  it, and then uses `/opt/homebrew/bin/python3`. In other words, the command has the same limits as when the
  implementer runs it in the work copy: it can write to that copy, and cannot touch the Kernel, the version store
  or the user's other files.
- **Timeout**: 10 minutes per run by default (the Kernel config `checks_timeout_seconds` can change it), and also
  bounded by the time left in this Run. The time counts toward the time limit, and stop and resume work as usual:
  when stopped, the Run stops in this step; on resume, this step runs again. A timeout counts as a fail.
- **No checks at all** (unittest finds no tests), or exit code 0 with no report of how many ran: refuse the swap.
- `checks_timeout_seconds` is set but is not a number greater than 0: the Kernel cannot run the checks, so it
  refuses the swap, and the note says what is wrong in the config.

## Order of steps before a swap

Cheap, deterministic steps first, the ones that cost money last:

1. whether it touched a path the Kernel owns;
2. whether there is a change note;
3. the Kernel's structure checks: SIA's own part does not import the Kernel and uses only the standard library
   (`kernel/boundaries.py`, one copy shared with `tests/test_boundaries.py`);
4. running all of the candidate's own checks in the sandbox;
5. the self-change check.

If any one fails, there is no swap, the current version stays as it is, and the failure note says in plain words
which one failed.

## Considered Options

- **Move the existing decision records to `docs/kernel/`**: paths would match owners one to one, which is
  cleaner. But every reference would have to change, it would move away from the `docs/adr/` that the
  mattpocock-skills convention sets, and it would clash with Orders running in parallel. Not taken; the list
  names the records by file name.
- **Put the decision records and the glossary into versions**: instances could change them, but text about the
  Kernel's boundaries would drift away from the Kernel. Not taken.
- **Let instances see the Kernel code as well**: it is public on GitHub, so seeing it does no harm. But instances
  would treat it as something they can change, and the Kernel tests cannot run in the sandbox. Not taken.

## Consequences

- When the Kernel adds a decision record, it must add it to the list in `kernel/ownership.py`.
  `tests/test_seed_project.py` checks that every version-controlled file in the repository has exactly one owner.
- Decision record numbers come in two ranges (Kernel 0001-1000, SIA from 1001 on). `kernel/ownership.py` guards
  this, not reminders.
- `.gitignore` belongs to the Kernel and is visible read-only in the work copy (Python caches, `.DS_Store`, the
  instances' notes directory `.sia/`). Instances follow it when they use git themselves. The Kernel builds the
  baseline and the review copy with a forced add (`git add -A -f`), so it is not affected: ignore rules the
  implementer adds cannot hide files that will go into the version.
- What the reviewer sees is what will be stored in the version: the review copy, and the fingerprint for "has the
  work copy changed again since review", use the same list as the version store does when it stores a candidate
  (`kernel/ownership.NOISE`). Clutter such as Python caches and `.DS_Store` does not go into versions, so it does
  not go into the review copy. The cache left when the implementer runs the tests again after review does not
  count as a change.
- **Not done, by the user's decision**: the network is not cut off while the checks run. The Kernel runs the
  candidate's own checks as the implementer, and the sandbox rules allow the network, as they do for the
  implementer. A separate identity, without network and without credentials, was planned. The user's own words
  (2026-12-09): "这个不需要" ("This is not needed"). "Runs to the end without network" rests on the checks
  themselves using only the standard library and not touching the network; the Kernel does not enforce it.
- The candidate's own checks can be written loosely, and nothing stops it from removing checks (as long as one is
  left). The first version relies on the reviewer's review, and Order #27 closes the gap.
