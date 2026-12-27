# The file key and path rules of `bootstrap-check`

Status: accepted.

## Decision

### What the Kernel gives in `data.files`

- The key is the path itself. If the user types `--file=docs/x.md`, the key is `docs/x.md`, not the whole word `--file=docs/x.md`. If the user types a path directly, the key is that path too.
- Each value is `{"path": "<absolute path>", "text": "<content>"}`. When the Kernel cannot read the file, the value is `{"path": "<absolute path>", "error": "<plain words>"}`.
- `data.cwd` is the folder the user ran the command from. The Kernel does not give the repository root.

### What `bootstrap-check` does

- It accepts only a path as the key, never the whole word.
- A named file must be written as a path from the repository root. The named path must equal, character for character, one of the relative paths that the checks read, such as `docs/agents/decision-policy.md`. An absolute path, a path starting with `./` or `../`, or a same-named file in another folder exits with code 2. The message gives the accepted spelling and says to run at the repository root. It does not match by suffix. It also checks that the value's `path` equals that relative path under `cwd`; if not, it reports an error.
- Naming a file under `sia/` exits with code 2 and says that files under `sia/` are already present and need no naming.
- The list of nameable paths, `NAMEABLE`, is derived from the paths the checks read (`NEEDS`). Tests check that the two lists agree and that every path in a hint that asks for `--file=...` can be named. Today `NAMEABLE` holds `docs/agents/decision-policy.md` and `docs/agents/picking-work.md`.
- The acceptance list itself must also be a relative path from the repository root. An absolute path, a path with `..`, or a `path` that does not match `cwd` is an error that asks the user to run at the repository root with a relative path. The command does not guess the repository root.

Tests: `RealEntry` in `sia/tests/test_bootstrap_check.py`.
