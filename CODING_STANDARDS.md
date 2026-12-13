# Coding standards

Agents and people who write or review code in this repository follow these standards.

They are short on purpose. Rules a program can guard are not written here; they are written as checks. Only what needs
judgment stays here.
For why, see [ADR-0013](docs/adr/0013-rules-sink-into-structure-and-checks-prose-last.md);
for the source, see [docs/research/lauren-tan-engineering-philosophy.md](docs/research/lauren-tan-engineering-philosophy.md).

## Push rules down

When you meet a kind of mistake (a review did not pass, the **decision maker** corrected you, you had to redo work), solve it
at the first layer in this order that can do it:

1. **Change the structure**, so the mistake cannot be written: keep one way to do one thing, one place that can change a
   state, and delete the old paths.
2. **Add a check**, so it cannot pass: a test, or a check that scans the source like `tests/test_boundaries.py`. When the
   check fails, its message says how to fix it.
3. **Catch it by verification**: really run it and look at the real result.
4. Only when none of the first three can do it, and judgment is truly needed, **write it as text**, in the list below.

Having to write the same reminder a second time means it belongs in the first three layers: move it there in the same
change, and delete the text.
Do not correct a mistake a program can stop by "adding a sentence to a role's text or to this file".

## Rules that need judgment

Each rule says what guards it now. A rule guarded only by "review" is a candidate to become a check.

- **Done means verified on the real artifact.** Run it and read the actual output. "It imports", "I wrote the tests
  myself", "it should work" do not count. When you hand it over, say what you ran and what you saw. When a check fails,
  first suspect your own way of observing, then the system. Guarded by: the **reviewer** runs it again and checks the
  evidence; the Kernel's **self-change check**.
- **One change does one thing.** Unrelated changes are made apart. Multi-step work is cut into small steps, each of which
  stops in a state that can be checked; do the next step only once the check passes. Guarded by: review.
- **Fix it where it first went wrong.** Reproduce first, then keep asking "why" until you find the wrong decision in the
  code. If that state should never happen, a check downstream only covers it up. If the same flaw is elsewhere too, fix it
  too. Guarded by: review.
- **Delete before you add.** Before you add something, delete dead code, unused interfaces and stale notes. When you
  change how something is done, move all callers and delete the old way in the same change. The existing patterns in the
  repository get copied, so leave no bad examples. Guarded by: review.
- **Operations that change state must be safe to run again.** The next step is derived from the current state, not from
  "what the last run meant to do". Write files to a temporary file first, then rename. Leftover locks and temporary files
  must be recognisable as stale. Ask yourself: what if this step runs twice? What if the last run stopped at any point?
  Guarded by: tests of stopping and resuming.
- **Validate where data comes in from outside** (command line, config, agents' output, replies from outside services), and
  do not validate again inside. Guarded by: review.
- **Tests assert only behaviour visible from outside.** A test that still passes when the behaviour is broken, or fails
  when only the internals change, is changed or deleted. Guarded by: review.
- **Comments say only the lasting "why"**: constraints, reasons, sources. No history of changes, no justification for
  shortcuts; a workaround carries its Order number. Plans, notes and self-explanations do not go into the repository.
  Guarded by: review.
- **The second time you do the same mechanical operation, write it as a script that can be run again and put it in the
  repository.** Do one by hand first, then make the tool, and prove it right by running it again on that one. Keep tools
  small. Guarded by: review.
- **Decide reversible things yourself, go on, and show the result; stop to ask the decision maker only about irreversible
  things** (deleting data, sending messages to the outside, changing the **protected Kernel**). Ask "what do you want" and
  "which trade-off"; look up technical facts yourself. Guarded by: the Kernel: the question channel, resource limits, the
  sandbox.

The terms follow [GLOSSARY.md](GLOSSARY.md).

## Run all the checks

In the repository root, run:

```
python3 -m unittest discover -s sia -t .
```

It runs every `test_*.py` under `sia/`, using only the standard library, with no network and no spending. A new check put in
a `test_*.py` under `sia/` is run by it.
Before the **protected Kernel** swaps in a **candidate**, it runs the same command on it in the sandbox. If one check fails,
it times out, or there are no checks at all, the candidate is not swapped in.

## SIA's own commands

When the user types `sia <word> ...` and `<word>` is not a command of the Kernel, the Kernel runs `sia/commands.py` of the
**current version** in the sandbox
(the convention is in [ADR-0015](docs/adr/0015-own-commands-run-in-the-sandbox-with-query-data.md)):

- **Where commands are written**: register a function `(args, data) -> exit code` in `COMMANDS` in `sia/commands.py`.
  What it writes to standard output is what the user sees. The Kernel's own commands (those in `sia --help`) come first; one
  registered under the same name is never run.
- **Where the data comes from**: only from the argument `data`. It is the data the Kernel takes through the read-only query
  interface, for example `data["versions"]`
  (each entry has `version`, `installed_at`, `summary`, `cost_usd`, `current`). A command cannot read the Kernel store,
  and cannot write the version store; for other data, file a Kernel change request.
- Each command has a check in `sia/tests/`; `sia/tests/test_commands.py` runs every registered command the way the Kernel
  does. A command must finish within 30 seconds by default, with at most 1 MB of output.

## Already guarded by programs

You need not remember these; breaking them is stopped. They are listed only so you know what is in the environment.

- `tests/test_boundaries.py`: the Kernel does not import, or run in its own process, any code of **SIA's own part**; the
  Kernel files that can start processes are a fixed list; SIA's own part does not import the Kernel; both sides use only
  the Python standard library.
- Sandbox: the **reviewer** cannot write the work copy; nobody can write the Kernel or the Kernel store; nothing in the home
  folder outside the allow list can be read.
- Kernel: resource limits and stopping; a **candidate** without a change note is not swapped in; one that fails the
  **self-change check** is not swapped in; everything is recorded.
- The checks the Kernel runs on a **candidate** before the swap
  ([ADR-0014](docs/adr/0014-each-path-has-one-owner-version-store-is-the-truth.md)):
  it touched no file that belongs to the Kernel (`kernel/`, `bin/`, `tests/`, `docs/adr/0001`-`0015` and so on; the list is
  in the Kernel);
  `sia/` does not import the Kernel and uses only the standard library (the same scan as `tests/test_boundaries.py`); the
  command above passes.
