# ADR-0015. SIA's own commands run in the sandbox, with data from the Kernel

SIA can add commands to `sia` without reaching the Kernel store and without hiding a Kernel command.
`CODING_STANDARDS.md` and `sia/commands.py` link here, so this record keeps its own file.
The other decisions in force are in [README.md](README.md).

## Which code runs

- A word that `kernel/cli.py` knows, or one that starts with `-`, is the Kernel's. Every other word goes to SIA.
  SIA cannot hide `sia stop` or any other Kernel command.
- The entry is `sia/commands.py` of the current version. The Kernel copies that version's `sia/` into a
  throwaway folder of the home and runs it as the module `sia.commands` with `python -I`. Before its first Run a home has
  no version. Then it is the `sia/` that the Kernel carries, which that Run stores as version 1.
- It runs in the sandbox as `launcher.ORCHESTRATOR`: it reads its own copy and the read allowlist, and writes
  only its own state folder. No sandbox rule was added for it.
- Standard output goes to the person, and the command's exit code is `sia`'s exit code. Standard error goes to
  the `own_command` event in the records.

## Input: protocol 1

The Kernel writes one UTF-8 JSON object to the command's standard input, then closes it:

```json
{
  "protocol": 1,
  "argv": ["<command>", "<argument>"],
  "data": {
    "versions": [{"version": 1, "installed_at": "2026-12-09T14:04:07+08:00", "summary": "...",
                  "cost_usd": "0", "current": true, "self_check": true}],
    "lines": [{"name": null, "projects": ["my-app"], "files": []},
              {"name": "web", "projects": ["my-site"], "files": [["definition.json", "..."]]}],
    "kernel_commands": ["abandon", "accept", "..."],
    "cwd": "/the/person/s/folder",
    "files": {"<word>": {"path": "/abs/path", "text": "..."}}
  }
}
```

- `argv` is everything after `sia`, the command name first.
- `versions` is `kernel.query.versions()` and `lines` is `kernel.query.lines()`. Both are fresh copies;
  nothing the command does reaches the Kernel store.
- `lines` has the default Line first. Its `name` is null, because it is in SIA's own part. After it comes each Line
  that is installed or that the settings name, with the projects that use it and the files that describe it. A Line
  without files is not installed. `lines` is null when a setting or a file of a Line cannot be read.
- `kernel_commands` are the words that the Kernel knows. With them SIA can answer a mistyped one with the right one.
- `files` holds the existing plain files the person named on the command line, read by the Kernel.
- A new key may be added to `data`. A key never changes its meaning; a change of meaning raises `protocol`.
  `progress` is gone since `sia board`, its only reader, is. So is `output_dir`, from which the Kernel moved files
  into the person's folder, since `sia lines new` is. A command now writes nothing outside its own state folder.

## Limits

- Time: `command_timeout_seconds` in the Kernel config, default 30 seconds. At the limit the Kernel stops the
  command and every process it started.
- Output: 1 MB each for standard output and standard error.
- Input files: 1 MB each and 4 MB in all; files in the Kernel store are never read.
- A command that fails, runs too long or writes too much ends with a plain message and exit code 1. Kernel
  commands do not pass through it, so they keep working.

Enforced by `kernel/own_commands.py`, `kernel/query.py` and `tests/test_own_commands.py`.
