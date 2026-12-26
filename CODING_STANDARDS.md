# Coding standards

Everyone who writes or reviews code in this repository follows this file.

It is deliberately short. Rules a program can hold live in checks; only what needs judgment stays here. Why: ADR-0013.

## Rules sink down

When a kind of error comes up (a failed review, a correction from the decision-maker, your own rework), fix it at the earliest layer below that can do it:

1. **Change the structure** so the error cannot be written: one way to do a thing, one place to change a state, old paths deleted.
2. **Add a check** so it fails: a test, or a source scan such as `tests/test_boundaries.py`. A failing check's message says how to fix it.
3. **Catch it by verification**: run it for real and look at the real result.
4. Only when the first three cannot do it and judgment is truly needed, **write it down** and add it to the list below.

A reminder needed a second time moves into one of the first three, in the same change, and its line here is deleted.

## Rules that need judgment

- **Done means seen working on the real thing.** Run it and read the actual output. "It imports", "I wrote the tests myself" and "it should work" do not count. Say what you ran and what you saw. When a check fails, doubt your observation before you doubt the system.
- **One change does one thing.** Keep unrelated changes apart. Break multi-step work into steps that each stop at a checkable state; pass the check before the next step.
- **Fix the first place that went wrong.** Reproduce it, then ask "why" until you reach the wrong decision in the code. If that state should never exist, a guard downstream only hides it. Fix the same fault everywhere it appears.
- **Delete before you add.** Remove dead code, unused interfaces and stale notes first. When you change an approach, move every caller in the same change and delete the old way. Existing code is copied, so leave no bad example.
- **A step that changes state can run twice.** Derive the next step from the current state, not from what the last run meant to do. Write a file to a temporary name, then rename it. Leftover locks and temporary files must be recognizable as stale. Ask: what happens if this step runs twice, and if the last one stopped anywhere?
- **A check that parses open input takes only what it can compute right** (CSS, external formats, command lines), down to the value level; refuse anything else with an error that says how to fix it. A check that computes input wrong is worse than one that refuses it (#9156, #9129).
- **Validate where data comes in** (command line, config, agent output, replies from external services); do not validate again inside.
- **A test asserts what is seen from outside.** Fix or delete a test that passes when the behavior breaks, or fails when only the internals change.
- **A comment gives a lasting why**: a constraint, a reason, a source. No change history, no excuse for a shortcut; a workaround names its ticket. Plans, notes and self-explanations stay out of the repository.
- **The same mechanical work a second time becomes a script** in the repository that can be rerun. Do it by hand once, then make a small tool and rerun it on that case to prove the tool is right.
- **Decide what can be undone and ask only about what cannot** (deleting data, messages to others, changes to the **protected Kernel**). Ask what to build and which tradeoff to take; look up technical facts yourself.

Terms follow [GLOSSARY.md](GLOSSARY.md).

## Running all checks

From the repository root:

```
python3 -m unittest discover -s sia -t .
```

It runs every `test_*.py` under `sia/`, using only the standard library, with no network and no cost. A new check goes in a `test_*.py` under `sia/` and this command picks it up.
Before the Kernel takes a new version in, it runs the same command on the candidate in the sandbox: if any check fails, times out, or there are no checks at all, the version is not installed.

## SIA's own commands

When the user runs `sia <word> ...` and the word is not a Kernel command, the Kernel runs `sia/commands.py` of the running version in the sandbox (ADR-0015):

- **Where a command is written**: a function `(args, data) -> exit code` in `sia/commands.py`, registered with `@command("name")` into `COMMANDS` (do not edit `COMMANDS` by hand). What it writes to standard output is what the user sees. Kernel commands come first; a registered name that matches one is never run.
- **Where data comes from**: only the `data` argument, which the Kernel fills through its read-only query interface, such as `data["versions"]` (each item has `version`, `installed_at`, `summary`, `cost_usd`, `current`). A command cannot read the Kernel store or write the version store; ask for a Kernel change when it needs other data.
- **Checks**: each command has checks under `sia/tests/`; `sia/tests/test_commands.py` runs every registered command the way the Kernel does. A command has 30 seconds and may write at most 1 MB of output. `test_every_registered_command_survives_bad_data` in that file runs each command on bad data and expects exit code 0, empty standard error, some standard output, and no `Traceback` or `None` in it. The `Entry` and `VersionsCommand` checks in the same file cover the messages for specific input, including unreadable JSON, a malformed version list and the count of bad entries. Whether other messages are clear and match the data is for the reviewer to judge.
