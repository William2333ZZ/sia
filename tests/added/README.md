# tests/added/: tests added through the Kernel Line

A SIA Run that adds tests to the Kernel can only add them here, with file names `test_*.py`. Tests elsewhere
(`tests/test_*.py`, `kernel/fake_agent.py`) are existing tests: a Run cannot change them, delete them or create new ones
there. Sessions outside SIA do that.

## How the tests here run

- **They only ever run in the outer sandbox**: after approval and before the swap, in the checks of every later candidate, and with `bin/test --added`.
  In the sandbox they can only write a throwaway folder, cannot read the user's home or the SIA home, have
  **no network**, and cannot start agent instances (a sandbox cannot start inside a sandbox).
- This folder is not a package (no `__init__.py`; do not add one). `bin/test`'s normal runs and `python3 -m unittest` do not find the files here.
- To run them yourself: `python3 bin/test --added` (it copies the repo into a throwaway folder and puts itself in the sandbox before it runs).

## What a test should look like

Write it like the other tests in `tests/`: `unittest.TestCase`, `setUp`, temp folders, `Path(__file__)` to find the repo root,
and starting subprocesses in the sandbox to run `bin/sia` or `python3 -c ...` are all fine. The gate checks one
thing only: **import only the Python standard library, `kernel`, `guard`, `tests`** (no relative imports, no
`import *`, no third-party packages, no `sia`). And as with every file: no line too wide, no invisible characters.

Remember it runs in the sandbox when you write it:

- checks that start instances, use the network or read the home folder fail here; do not write them here;
- put temp files in the folder `tempfile` gives (the environment variable `TMPDIR` points at the throwaway folder);
- the environment is written from nothing: no variables beyond your `PATH`, no credentials.
- you can borrow helpers from existing tests with `from tests.test_xxx import ...`; a borrowed helper that starts instances fails here just the same.

## When this change touches core files

The existing tests of core files (those FROZEN lists in `kernel/kernel_line.py`) are run on the candidate by the
Kernel as they are: what passes on the old Kernel must pass on the candidate too. So this Line cannot yet make a change
that alters behaviour while existing tests pin the old behaviour; add the tests for the new behaviour here.
