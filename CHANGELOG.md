# Changelog

## 0.1.0 (2026-12-14)

The first numbered release: what someone new needs to install SIA, check it and upgrade it.

- `sia init` makes a home and `sia doctor` checks the machine, each failure with its fix.
- A new home leaves the merge to you: on GitHub, SIA opens the pull request and stops (`merge_projects`).
- `sia --version`, `sia doctor` and `sia status` say the release and which Kernel; code that is not the release's
  tag says `<version>+<commit>`.
- Upgrade with `sia switch-kernel <tag>`; `sia switch-kernel --back` returns.
- macOS. Linux is experimental and has not run on a real Linux machine.
