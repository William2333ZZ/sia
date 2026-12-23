# SIA

SIA runs coding agents on your machine. You write a request, called an Order, and approve it. One agent builds it
in a sandbox, and a second agent reviews it. SIA then runs your project's checks itself, and merges the change only
when they pass.

## Try it

You need macOS ([Linux](#linux-experimental) is experimental), `git`, and Python 3.10 or newer from outside your home
folder, such as Homebrew's. You need no account, no API key and no model.

```bash
git clone https://github.com/William2333ZZ/sia.git
cd sia
bin/sia demo
```

The demo takes about 10 seconds. It makes a small sample project in a new temporary folder, files one Order for it,
and asks you to approve the Order. Then it runs the Order and prints each stage as it passes:

```text
  1. The implementer changed the code, in a sandbox.
  2. The reviewer, a separate agent in its own sandbox, got that exact copy and passed it.
  3. The Kernel ran the project's tests on the result, in a sandbox. They passed.
  4. The Kernel merged it into main.
```

The two agents in the demo are scripted: they give fixed answers. The sandboxes, the checks and the merge are the
ones that real work uses, and the Kernel is the part of SIA that runs them. At the end you see the merged change,
where the files are, the command that removes them, and the command that starts real work.

To see the result in your browser as well, have [Node.js](https://nodejs.org) 22 or newer: the demo then offers to open
it. The page is [SIA console](https://github.com/William2333ZZ/sia-console), which SIA downloads from GitHub the first
time and runs on this computer only.

## Use it on your project

Real work also needs [Claude Code](https://claude.com/claude-code) and a Claude subscription: Runs use your plan.
Your project must be a git repository. In the same clone, name its folder:

```bash
bin/sia start ~/code/my-app
```

`sia start` says what each step does, and asks before it changes anything:

1. It checks this machine: Python, the sandbox, `git` and Claude Code.
2. It makes a home for SIA, `~/sia-home` unless you name another folder outside your git repositories. You set the two
   caps of a Run: minutes, and dollars at public prices. The dollars are a backstop; what you spend is your plan's usage.
3. Claude Code signs you in, in your browser, and makes a token for SIA's agents. SIA never sees your password, and
   your own Claude Code login stays as it is.
4. It runs `sia doctor`, and stops at the first thing that is wrong, with the fix. One check asks an agent for one word,
   which uses a little of your plan.
5. It asks for the command that tests your project, shows what it will do, connects the project, and tries the command
   once in the sandbox. SIA works on its own copy and never writes in your folder.
6. It prints the commands for your first Order. It runs none of them.

Answer `n` to stop. It then prints the command that goes on from there and skips what is done. To do the steps one by
one, see [Set up by hand](docs/operator-guide.md#set-up-by-hand).

This page describes the code on `master`. The newest release is `v0.2.0`; [CHANGELOG.md](CHANGELOG.md)
lists the releases.

## Your first Order

Write what you want in a file, `order.md`, in the clone: what to change, where, and what counts as done. The agents see
only this text. Then, still in the clone:

```bash
export SIA_HOME="$HOME/sia-home"
alias sia="python3 '$PWD/bin/sia'"
sia order add --project my-app --title "Add a --version flag" --body-file order.md
sia approve 1
sia serve --until-idle
git -C ~/code/my-app pull --no-rebase --no-edit "$SIA_HOME/kernel/state/projects/my-app/local.git" main
```

- The first two lines make `sia` a command in this terminal.
- Nothing runs before `sia approve`. `sia serve` then does the work, and `sia status` says how it went.
- To watch it in your browser, type `bin/sia open` in a second terminal, in the clone. It shows `~/sia-home`, or the home
  you name with `--home`, until you press Ctrl+C. SIA goes on without the page. It needs Node.js 22 or newer.
- SIA merges the change into its own copy, and only when your test command exits 0. The last line brings the result
  into your folder.
- To deliver to a GitHub repository instead, log in to `gh` and see
  [Orders on GitHub](docs/operator-guide.md#orders-on-github). The repository must be private.

## What makes SIA different

- **It picks its own next work.** When its queue is empty, SIA can draft the next Orders toward its goal. This is
  off until you turn it on, and you approve each Order unless you also turn on automatic approval.
- **It changes its own code, behind checks.** Its orchestration and its prompts are code that Runs can change. The
  Kernel tests every new version before SIA uses it, and agents cannot write the Kernel.
- **It rolls back.** The Kernel keeps every version, and `sia rollback <version>` returns to any of them.

Some messages, mostly from SIA's own part, are still in Chinese. They are being translated.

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
- Switch only to a release newer than your clone.
- Do not `git pull` in the clone instead. Until the first switch your home runs the clone's own code, so a pull would
  change the Kernel without that check.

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
| Run SIA day to day: set-up by hand, commands, config, GitHub, releases | [docs/operator-guide.md](docs/operator-guide.md) |
| See what each release changed | [CHANGELOG.md](CHANGELOG.md) |
| Give a project its own Line | [docs/build-your-own-line.md](docs/build-your-own-line.md) |
| Know what the sandbox does and does not stop | [SECURITY.md](SECURITY.md) |
| See the decisions the Kernel holds | [docs/adr/README.md](docs/adr/README.md) |
| Change SIA's code, as a person or an agent | [docs/developer-guide.md](docs/developer-guide.md) |
| Read the coding rules agents follow in this repository | [CODING_STANDARDS.md](CODING_STANDARDS.md) |

## Credits and license

SIA follows ideas from Lauren Tan (poteto), above all her pstack skills: rules go into structure and checks
before prose. The Kernel loads pinned copies of pstack and of Matt Pocock's mattpocock-skills into every Claude
Code agent; both keep their MIT licenses in `kernel/vendor/`. This project is not affiliated with or endorsed
by either author.

MIT; see [LICENSE](LICENSE). Third-party code is listed in [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
