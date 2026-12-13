# SIA's own commands: one fixed entry point, run in the sandbox, with data from the Kernel through a read-only query interface

SIA must be able to add commands to its own command line (for example "list all versions"). The code of these
commands belongs to SIA's own part: it comes in when its version is swapped in, and goes away on a rollback. But
that must not let it touch the Kernel's storage, or hide the Kernel's own commands (Order #32). The decision
maker's proxy settled these first: a subcommand the Kernel does not know goes to the current version's code and
runs in the sandbox; the Kernel's own commands come first and cannot be overridden; the Kernel takes the data out
through a read-only query interface (`kernel/query.py`) and hands it to the process as data, over a read-only
channel; there is one fixed entry point, SIA decides how to dispatch inside it, and the seed version ships this
entry point; it uses the existing sandbox identity and adds no new sandbox rules; when SIA's command fails, times
out or prints too much, the Kernel's own commands still work. The implementer decided the rest below.

## Entry point rules

- **How a command is matched**: in `sia [--home <directory>] <word> ...`, if `<word>` is one of the Kernel's own
  commands (`run`, `stop`, `status`, `rollback` and so on, as registered in `kernel/cli.py`), the Kernel handles
  it. The Kernel also handles words that start with `-` (such as `--help`). Everything else goes to SIA. So if SIA
  adds a command named `status`, it never runs, and it cannot hide the Kernel's command.
- **Fixed entry point**: `sia/commands.py` in the current version. The Kernel runs it as the module `sia.commands`
  (`python -I`, with only the directory that holds SIA's code added to `sys.path`). SIA decides how to dispatch
  inside the entry point. The seed version's entry point is a `COMMANDS` table; a command that is not in it gets
  one plain sentence and exit code 2.
- **Which version runs**: the current version. The Kernel copies this version's `sia/` into a one-off workspace
  `commands/<number>/` under SIA's home directory, and deletes all of it after the run. When there is no current
  version yet (`sia run` has never run), or the current version has no entry file, the Kernel does not start a
  process. It gives a plain explanation and exit code 1.
- **Sandbox identity**: the Workflow's identity `launcher.ORCHESTRATOR` (precedent: the self-change check uses it
  to run the candidate's code). It can read only this workspace and the paths on the allow list; it can write only
  its own state directory. It can neither read nor write the Kernel's storage, the version store, or private files
  in the home directory. No new sandbox rule was added.
- **Result**: standard output goes to the user as it is. The command's own exit code becomes `sia`'s exit code as
  it is (a negative one, meaning a signal killed it, counts as 1). Standard error is not shown to the user; it is
  cut short and recorded in the `own_command` event of the delivery record.

## Data format (protocol version 1)

The Kernel writes a piece of UTF-8 JSON to the entry point's standard input, then closes it:

```json
{
  "protocol": 1,
  "argv": ["<command name>", "<argument>", "..."],
  "data": {
    "versions": [
      {"version": 1, "installed_at": "2026-12-09T14:04:07+08:00", "summary": "种子版本……",
       "cost_usd": "0", "current": true}
    ]
  }
}
```

- `argv`: everything the user typed after the command name, as it is, with the command name first.
- `data.versions`: exactly the result of `kernel.query.versions()`. The Kernel fixes the fields of each item
  (version number, swap-in time, change note summary, cost as a decimal string, whether it is the current
  version). Items are sorted by version number, smallest first.
- The data is a copy the Kernel takes fresh each time. If SIA changes it, the version store is not touched; there
  is no way to write back.
- To add fields or other data (for example the delivery record), go through a Kernel change request: add new keys
  in `data`, and do not change what old keys mean. To change what a key means, raise `protocol`.

## Errors, timeouts, too much output

- **Timeout**: 30 seconds by default. The Kernel config `command_timeout_seconds` can change it (it must be a
  number greater than 0, otherwise the default is used). When time is up, the Kernel stops the command and every
  process it started.
- **Too much output**: standard output and standard error are each at most 1 MB. The Kernel sets a file size
  limit on the child process (writes past it fail), and also watches the file sizes while it runs, and stops it
  at the limit. No output is shown at all.
- **Exits with an error**: when the exit code is not 0 and nothing was printed, the Kernel says the command
  exited with an error and that the details are in the delivery record. (An exit code that is not 0, with output,
  counts as the command giving its own explanation; the output and exit code are passed on as they are.)
- **Could not start** (copying the code or preparing the workspace failed): also a plain explanation.
- All of the above give a plain explanation and exit code 1, and record an event. The command is a separate
  process, and the Kernel's own commands never go through it, so they are not affected.

## Considered Options

- **Put the query data in a read-only file for the command to read**: the sandbox would have to allow one more
  location, and there would be a second way for "where the data comes from". Not taken; standard input alone is
  enough.
- **Import SIA's code in the Kernel process**: it would give SIA's code all of the Kernel's permissions, and
  `tests/test_boundaries.py` does not allow it. Not taken.
- **Add a new sandbox identity just for this** (for example without network and without the keychain): stricter,
  but it would change the sandbox rules (another Order is changing them now), and in #26 the user already decided
  not to cut off the network for checks. Not taken; use the existing Workflow identity.
- **Let SIA's commands override Kernel commands**: one SIA version could make `sia stop` stop working. Not taken.

## Consequences

- This decision record belongs to the Kernel and is registered in `KERNEL_VISIBLE` in `kernel/ownership.py` (its
  number is in the Kernel range 0001-1000).
- When instances write commands, they follow the "SIA's own commands" section in `CODING_STANDARDS.md`. The seed
  version's own check `sia/tests/test_commands.py` covers the entry point, so a candidate with a broken entry
  point cannot be swapped in.
- The Workflow identity allows the network and the keychain (ADR-0006, ADR-0010), so SIA's commands can also use
  the network and the user's login. These are the same permissions the implementer and the Workflow have now, no
  more.
- If SIA's home directory is outside the user's home directory, `/Users`, `/Volumes` and the system temporary
  directory, the Kernel's storage is not in the range the sandbox denies reads to. This is the same for all
  instances, not a new gap opened here. SIA's home directory should be under the user's home directory.

## Addendum: progress data (2026-12-09, for `sia board`)

`data` gets a key `progress` (old keys keep their meaning, and the protocol is still version 1). It is the result
of `kernel.query.progress()`, and the Kernel fixes its fields:

- `runs`: one item per Run, sorted by number, smallest first.
  - fields: `number`, `id`, `item` (the Order number), `title`, `status` and its plain-words form `status_plain`,
    `station` (which Station it has reached: working / checking the candidate / self-change check / waiting in
    line to swap versions / wrapping up), `role` (which party is being called now), `slot`, `programs`,
    `started_at`, `ended_at`;
  - `ended_at` is an empty string while the Run has not ended.
- `questions`: things waiting for the decision maker to answer or approve, with fields `number`, `run`, `kind`,
  `text`, `asked_at`.
- `lines`: the capacity and use of each Line.
  - Today there is only one default Line: `name`, `capacity` (parallel_attempts), `busy`;
  - `slots` gives, for each slot, the program it uses and the Run it is working on.
- `quota`: the two vendors are kept apart.
  - `windows`: what percentage of each window is used and when it resets, for the whole account; a window past
    its reset time counts as 0;
  - `read_at`, `calls`, `seconds`;
  - `tokens`: input / cache read / cache write / output / reasoning.
  - No dollars (ADR-0020).

Read-only: taking the data creates no files. Start and end times come from the delivery record's events.


## Addendum: working with the user's files (2026-12-09, `sia lines new/check` could not be used through the real entry point)

Commands still run only in the sandbox and cannot touch the user's directories; the Kernel reads and writes for
them at both ends. The protocol is still version 1, and `data` gets three keys:

- `cwd`: the user's current directory when they typed the command (an absolute path string). It only tells the
  command where that is; the command cannot open it.
- `files`: ordinary files that the user named on the command line and that exist.
  - Shaped like `{word the user wrote: {"path": absolute path, "text": content}}`. The path in `--option=path` is
    also recognised. Relative paths are resolved against `cwd`.
  - A file that cannot be read gets `{"path", "error": plain-words reason}` and no `text`: when it is not UTF-8
    text, is over 1 MB on its own, brings the total over 4 MB, or is in SIA's Kernel storage.
  - The Kernel does not scan directories; it looks only at the words the user typed. If no existing file is named,
    the table is empty.
- `output_dir`: the command writes the files it hands to the user here (only ordinary files at the top level).
  - After the command ends with exit code 0, the Kernel moves them to `cwd`. If a file with the same name already
    exists, it is not overwritten;
  - links, directories, hidden files, files over 1 MB, and the 21st file onward are not written.
  - For each file, the Kernel adds one line after the command's output to say whether it was written:
    "（内核）已写到 …" ("(Kernel) written to ...") / "（内核）没有写 …：原因" ("(Kernel) not written ...: reason").
    The `own_command` event in the delivery record has these too.
  - The command itself should not say things like "已生成" ("generated") as proof that a file was written; the
    Kernel's line is what counts.

## Addendum: run the repository's own checks before review (2026-12-09, request from a-0092 / #210)

The Workflow does not start child processes. In a step it hands in a Kernel operation
`{"kernel": {"op": "run_checks"}}` (a Kernel operation from ADR-0012, the same path as `review_copy`):

- The Kernel runs `python3 -m unittest discover -s sia -t .` on a copy of the work copy (plus the Kernel's
  read-only files), with exactly the same sandbox identity and timeout (`checks_timeout_seconds`) as the candidate
  checks before a swap. The work copy itself is not touched.
- The entry that comes back in the Workflow's state: `ok` true means the checks ran to the end; `data` is
  - `passed`: whether they passed;
  - `summary`: the result in plain words (on a fail, it lists the tests that failed);
  - `output`: the last 4000 characters of the output;
  - `command`: which command ran.
- When the checks are stopped, `ok` is false and `passed` is false.
- On a fail, the Workflow itself decides whether to send the work back to the implementer instead of sending it
  to review. The Kernel still runs the candidate checks again before a swap; that floor does not change.
