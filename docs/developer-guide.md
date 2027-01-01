# Developer guide

For anyone, person or coding agent, who changes SIA's code. Read the operator guide's [Words](operator-guide.md#words)
first (Kernel, SIA's own part, Order, Run, Line). The rules for judgment calls are in
[CODING_STANDARDS.md](../CODING_STANDARDS.md); this page says where things are and how a change lands.

## Two parts, two owners

| Part | Paths | Where its truth is | How a change lands |
|---|---|---|---|
| Kernel | `kernel/`, `bin/`, `tests/`, `guard/`, `.github/`, `docs/assets/`, and the files in `KERNEL_VISIBLE` | `master` | A pull request to `master`, or an Order labelled `kernel-line` that SIA builds and a person approves |
| SIA's own part | Everything else: `sia/`, `GLOSSARY.md`, `CODING_STANDARDS.md`, `docs/agents/`, `docs/goal.md` and more | The version store in a running home; mirrored to the `sia-live` branch | An Order: SIA builds, reviews and installs it as a new version |

`kernel/ownership.py` is the list, and the Kernel refuses a change that writes the other side.

### The seed

A new home needs a first version of SIA's own part. `master` carries one, the seed: a copy of a version that SIA made
and ran. `kernel/seed.json` names that version and lists its files.

- Never edit those files on `master`. A test compares them with the list. Change SIA's own part with an Order, then take
  the new version.
- `bin/seed take` copies the newest version from the `sia-live` branch. `bin/seed check` compares a commit's copy with it.
- A home in which nobody changed SIA's own part takes the seed of its Kernel at the first Run after a switch. Once a Run or
  `sia switch-sia` made the version in use, no seed replaces it.
- `bin/seed` takes out what is about the owner of the home that made the version. `LEFT_OUT` names files and tests, and
  `REWORDED` changes sentences. When a version no longer says one of these, the command stops and names it. When a
  version says something new about its owner, `tests/test_seed_project.py` finds only some of it, so read the diff of
  each take. The lasting repair is an Order that changes the text in SIA's own part.
- Three files are written for a new home, not copied: `docs/goal.md`, `docs/bootstrap-acceptance.md` and
  `sia/tests/decision_cases.json`. The first two say what SIA works toward when it picks its own work, before the home's
  owner says more. Edit these three on `master`.

The Kernel never imports SIA's own part, and SIA's own part never imports the Kernel. Both use the Python standard
library only. `tests/test_boundaries.py` checks this. SIA and its tests need Python 3.10 or newer. The `python3` that
comes with macOS is older.

## Work on a copy, never on a running home

A running home (`$SIA_HOME`) is someone's live system. Read it if you need to; change it only with `sia`
commands its owner would run. To try a change end to end, make a throwaway home:

```bash
export SIA_HOME="$(mktemp -d /tmp/sia.XXXXXX)/home"  # macOS's own temp folder is too long for a home
python3 bin/sia init "$SIA_HOME" --minutes 60
python3 tests/clean_home.py --fake-agent "$SIA_HOME/kernel/config.json"
```

The last line points the home at the fake agent (`kernel/fake_agent.py`): no login, no plan usage.
`python3 tests/clean_home.py` with no arguments follows the whole README in a throwaway home.

## Tests

| To | Run | Note |
|---|---|---|
| Check a Kernel change | `bin/test -j 6 tests.test_x tests.test_y` | Name the modules your change touches and their neighbours |
| Run everything | `bin/test -j 6` | About 1,600 tests, over 20 minutes. Before a release, or when a change is broad |
| Run tests SIA added through the Kernel Line | `bin/test --added` | They run in a sandbox with no network, which only a Mac has |
| Kill a landing at each step | `python3 -m tests.landing_crashes --jobs 8` | After a change of how a version goes in; `tests.project_crashes` for a project's work, `tests.kernel_crashes` for a Kernel change. Over 20,000 trials of a second or more, so name some of the ways first |
| Check SIA's own part | `python3 -m unittest discover -s sia -t .` | On `master` it checks the seed; on a checkout of `sia-live`, the newest version |

Inside an agent's sandbox `bin/test` refuses the whole suite: name modules, and run a test in `tests/added/` as
`python3 -m unittest tests.added.<module>`.

Checks that will stop you, so you do not have to remember them:

- **English only.** `tests/test_language.py` caps the Chinese lines left in each file and the caps only go
  down. Some stored forms and screen words stay Chinese on purpose; the test lists them.
- **No test is lost.** On the Kernel Line the Kernel compares the test inventory before and after: a test that
  is gone, newly skipped, emptied or weakened stops the change.
- **Small changes.** A Kernel Line change is refused above its line caps, and the person approving it reads every
  line.
- **Two READMEs.** `README.md` and `README.zh-CN.md` have the same commands, names in code marks and numbers in digits,
  and the same links, pictures, headings, list items and table rows in the same order, each row with as many cells.
  Nothing checks that their sentences say the same, so change both. Every link in the pages that the test lists leads
  somewhere, but addresses outside the repository are not checked (`tests/test_docs.py`).
- **The seed.** It is a true copy, its own checks pass, and it names nobody (`tests/test_seed_project.py`,
  `tests/test_release.py`). A new home made from it does what the README offers (`tests/test_fresh_home.py`).
- **Releases.** `VERSION` in `kernel/kernels.py`, the newest heading of `CHANGELOG.md` and the newest release the README
  names agree (`tests/test_release.py`).

## Before you open a pull request

1. One change, one reason. Write the test that fails without it first, and say in the description what you ran
   and what you saw.
2. Run the tests the change touches, plus `tests.test_language` and `tests.test_boundaries`.
3. Do not loosen a safety limit: Run time and usage limits, the sandbox, who approves what, the Order screen,
   the guard. Those are the owner's decisions, and a pull request that changes one says so in its title.
4. A decision the Kernel holds goes in [docs/adr/README.md](adr/README.md) as a short entry.
5. Security problems: describe the class of problem and the fix, not the steps to use it. See
   [SECURITY.md](../SECURITY.md).

## Where to read next

| To | Read |
|---|---|
| Run and configure SIA | [operator-guide.md](operator-guide.md) |
| Build a Line for a project | [build-your-own-line.md](build-your-own-line.md) |
| Know why the Kernel works as it does | [adr/README.md](adr/README.md) |
| Know what the sandbox stops | [SECURITY.md](../SECURITY.md) |
