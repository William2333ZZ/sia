# SIA

SIA runs coding agents on your machine. You write an Order and approve it. One agent builds it in a sandbox, a
second agent reviews it, and the Kernel runs the checks and merges the result. SIA improves its own code with
the same loop.

SIA runs on macOS. Linux is experimental: it was built and unit-tested with Linux mocked and has not run on a
real Linux machine. Some messages, mostly from SIA's own part, are still in Chinese; they are being translated.

## Words

| Word | Meaning |
|---|---|
| Kernel | The protected base: dispatch, sandboxes, limits, records, checks, merges, rollback. Agents cannot write it. |
| SIA's own part | Everything else, mainly `sia/`: the orchestration and prompts. Runs change it; the Kernel keeps each accepted change as a numbered version. |
| Order | One request: an entry in the local queue or a GitHub issue. Nothing runs until you approve it, and approval locks its text. |
| Run | One pass of one Order, from the first agent call to merged or failed. |
| Line | How an Order becomes a result: Stations joined by a Workflow. Each project can have its own. |
| Station, Workflow | One reusable step with its pass criteria; the order of Stations and where a failed review sends work back. |
| Agency | One body of work with its own queue: SIA itself, or a project you register. |
| seat | Room for one Run at a time. `parallel_attempts` sets how many. |
| implementer, reviewer | The agent that makes the change, and the separate agent that judges it. |
| keeper, guard | An optional agent the Kernel wakes for routine decisions; a small program that rolls back a new Kernel that fails to come up. |
| owner | You. Only you edit the Kernel config and approve what needs a person. |

## Install

You need:

- macOS. For Linux, read [Linux](#linux-experimental) first.
- Python 3.10 or newer, installed outside `/Users`, `/Volumes` and the temp folders, because the sandbox cannot
  read those. Homebrew's Python works. The `/usr/bin/python3` that ships with macOS is too old.
- `git`. `gh`, logged in, only if your Orders or projects live on GitHub.
- Claude Code. Runs use your Claude plan.

```bash
git clone --branch v0.1.0 https://github.com/William2333ZZ/sia.git
cd sia
export SIA_HOME="$HOME/sia-home"
alias sia="python3 $PWD/bin/sia"
sia init "$SIA_HOME" --usd 5 --minutes 60
sia claude-login
sia doctor
```

- `v0.1.0` is the newest release; [CHANGELOG.md](CHANGELOG.md) lists them. The clone is the Kernel your home
  starts on, and SIA's own part starts from its first version, the seed.
- `sia init` writes `$SIA_HOME/kernel/config.json` and nothing else: one seat, Claude Code as implementer and
  reviewer, the local queue, pull requests left for you to merge, and the caps for each Run. `--minutes` caps a
  Run's time. `--usd` is a backstop spend cap at public prices; your plan's usage is what you actually spend.
  Add `--proxy http://HOST:PORT` if this machine reaches the internet only through an HTTP proxy.
- `sia claude-login` gives agents a Claude login of their own, kept in the Kernel store; run it yourself, once.
  Do not let them use your personal login: without this one they read your login keychain, which also holds your
  GitHub login, so a misled agent could push or merge anywhere you can. SIA refuses Runs for projects until it
  is stored.
- `sia doctor` checks Python, the sandbox, `git`, `gh`, the home, the config, Claude Code and disk space, then
  makes one tiny call to check the agents' login. Each failure prints its fix. `--no-login-check` skips the call.

## Your first Run

Register a project folder that is a git repository, give it a check command, write the Order in `order.md`,
and file it:

```bash
sia project onboard ~/code/my-app --check "python3 -m unittest" --dry-run
sia project onboard ~/code/my-app --check "python3 -m unittest"
sia order add --project my-app --title "Add a --version flag" --body-file order.md
sia approve 1
sia serve --until-idle
sia status
git -C ~/code/my-app pull "$SIA_HOME/kernel/state/projects/my-app/local.git" main
```

- `--dry-run` prints each step and how to undo it; the second command does it. The Kernel keeps the project in
  a repository of its own, `$SIA_HOME/kernel/state/projects/my-app/local.git`, starting from your folder's HEAD.
- The check command runs without a shell, so no `&&` or pipes; put more than one step in a script. The merge
  happens only when it exits 0.
- In `order.md`, say what to change, where, and what counts as done. Agents see only this text.
- When the Run ends, `sia status` says what happened. The last command brings the result into your folder;
  until then SIA leaves your folder alone.
- To deliver to a GitHub repository instead, switch to the GitHub queue (see the
  [operator guide](docs/operator-guide.md#orders-on-github)) and onboard `<owner>/<repo>`. It must be private.

## Safety limits

- Every agent runs in an operating-system sandbox. [SECURITY.md](SECURITY.md) says what it stops and what it
  does not.
- Each Run stops at its time cap or spend cap, each agent call at 30 minutes, and each program at 80 calls per
  Run. New work pauses after 5 failed Runs in a row, until you run `sia unpause`.
- Only you can loosen a limit: by editing `$SIA_HOME/kernel/config.json` yourself, or by approving a change to
  the Kernel. Agents cannot reach that file, nothing in an Order, a Line package or SIA's own code can change
  it, and SIA changing its own Kernel is off by default.
- For a project on GitHub, SIA pushes a branch, opens the pull request and stops; you merge it.
  `"merge_projects": true` in the config has the Kernel merge once the checks pass. Until you merge, the next
  Order for that project starts from its branch without the open pull request, so two Orders that change the
  same file conflict. The key covers projects only: SIA's own part, when it publishes to GitHub, still merges
  each new version into its own branch.
- Picking its own work, the keeper agent, the triage agent and changes to the Kernel itself are off until you
  turn them on in the config.
- `sia stop` stops every Run and keeps its workspace. `sia rollback <version>` returns SIA's own part to an
  older version.

## Upgrade

Each release is a tag, `v<version>`. Read its entry in [CHANGELOG.md](CHANGELOG.md), then, in the clone:

```bash
git fetch --tags
sia switch-kernel <tag> --repo .
sia --version
```

- `switch-kernel` copies the release into the home and checks that it starts with your config; if it would not,
  nothing changes. Runs in progress finish on the Kernel they started on.
- Leave the clone at its tag. It is the Kernel your home started on and the way back.

To go back to the Kernel before:

```bash
sia switch-kernel --back
sia --version
```

A Kernel older than 0.1.0 ignores `merge_projects`, so going back to one merges project pull requests again.

## Linux (experimental)

Agents run under bubblewrap with no network; the Kernel relays model requests, and OpenCode's model key stays
outside the sandbox. OpenCode runs there today. Claude Code runs only with
`"linux": {"experimental": ["claude-code"]}` in the Kernel config, and has not run on a real Linux machine;
`docs/linux/vm-test.sh` is the test that would prove it. `tests/clean_home.py`, which follows this README on a
clean home, has passed on macOS only. Codex does not run on Linux. Setup is in the
[operator guide](docs/operator-guide.md#linux).

## Read next

| To | Read |
|---|---|
| Run SIA day to day: commands, config, GitHub, releases | [docs/operator-guide.md](docs/operator-guide.md) |
| See what each release changed | [CHANGELOG.md](CHANGELOG.md) |
| Give a project its own Line | [docs/build-your-own-line.md](docs/build-your-own-line.md) |
| Know what the sandbox does and does not stop | [SECURITY.md](SECURITY.md) |
| See the decisions the Kernel holds | [docs/adr/README.md](docs/adr/README.md) |
| Read the coding rules agents follow in this repository | [CODING_STANDARDS.md](CODING_STANDARDS.md) |

## Paper reading pipeline

Collect papers from arXiv or Zotero, read full PDFs with the configured agents, independently review evidence, and publish Markdown notes and cross-paper answers to an Obsidian vault. See [setup and CLI usage](docs/paper-pipeline.md).

## Credits and license

SIA follows ideas from Lauren Tan (poteto), above all her pstack skills: rules go into structure and checks
before prose. The Kernel loads pinned copies of pstack and of Matt Pocock's mattpocock-skills into every Claude
Code agent; both keep their MIT licenses in `kernel/vendor/`. This project is not affiliated with or endorsed
by either author.

MIT; see [LICENSE](LICENSE). Third-party code is listed in [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
