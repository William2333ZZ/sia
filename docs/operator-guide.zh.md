# SIA operator guide

This guide was once the repository's front page, `README.md`. The current front page is [../README.md](../README.md).

SIA is an Agency in which several agent programs (Claude Code, Codex, OpenCode) work together. A person files an Order, SIA
works it through a Line, and hands over a Deliverable.
The protected Kernel handles dispatch, sandboxes, limits, records and merges. Agents work only inside a sandbox and cannot
change the Kernel.
A Line is a set of Stations joined by a Workflow. A common one is "implement -> review -> check -> merge".
SIA can improve itself: it changes SIA's own part under `sia/`, and the Kernel checks the change before it swaps in the new
version. It can also work for registered outside projects.
An outside project can bring its own Line package, with its own Stations and checks. The first one is "Android app to
HarmonyOS". It has already done real Orders on a Linux server.

To build a Line for your own project, read [build-your-own-line.md](build-your-own-line.md) directly.

## Vocabulary

| Word | Meaning |
|---|---|
| Agency | The whole body of work, that is, SIA. One Kernel can serve several Agencies: SIA itself, and each registered outside project |
| Line | The pipeline that takes one Order and produces one Deliverable: a set of Stations joined by a Workflow |
| Station | One reusable step: its job and pass criteria, who does it (an agent or the Kernel), what it takes in and what it hands out |
| Workflow | The order of the Stations; which Station a failed review sends work back to, and at most how many times |
| Agent | A program instance that works at a Station: Claude Code, Codex or OpenCode |
| Kernel | The base all Lines share: sandbox, queue, limits, records, checks, merge, send back. No Line or agent can change it |
| Order | One request given to a Line. A GitHub issue, or an Order in the local queue |
| Deliverable | What a Line delivers. For an outside project, it is the change merged into the project's target branch |
| Run | One pass of one Order through a Line |
| Capacity | One program's plan usage. How many Runs can run at once is set by `parallel_attempts` in the Kernel config |

There are two more role words. The decision maker is the party outside SIA that approves Orders, answers questions and stops
Runs. The implementer and the reviewer are the only two sandbox roles the Kernel knows (written `implementer` / `reviewer`
in the config). The full vocabulary is in `GLOSSARY.md`.

## How the parts fit together

```text
Kernel (kernel/, bin/sia, guard/)       Protected. Dispatch, sandbox, limits, records, checks, merge. Agents cannot write it
SIA's own part (sia/)                   Orchestration: how agents are led through a Line, the prompts, the Station library.
                                        The Kernel stores it as versions, swaps one in only after it passes the checks, and can roll it back
Line package (<some repo>/line/)        One concrete Line: definition, role prompts, its own Stations, scripts.
                                        The decision maker installs it into the Kernel's store with sia line install; it takes effect only then
Project (registered in the config's     What a Line works on: one repository, one target branch, one check command
  projects)
SIA home (--home)                       All the state of one deployment: kernel/config.json, records, versions, the Runs' workspaces
```

- Branches: `master` is the Kernel. Each commit on `sia-live` is a whole "Kernel plus SIA's own part". SIA's own docs
  (`docs/`, `GLOSSARY.md`) are also only on that branch.
- The order of a project Run: the Kernel puts a copy of the project into the workspace -> it calls agents Station by
  Station, as the Line says -> the reviewer reviews on the review copy ->
  the Kernel runs the project's registered check command in the sandbox -> only if it passes does the Kernel merge into the
  target branch. A failed check or a merge conflict goes back to the implementer, a limited number of times.
- Only the decision maker can write the Kernel config. A Line package sets the Stations, their order, the prompts and the
  scripts. The limits, what the sandbox can see, and which command is the check are all set by the Kernel config. If a
  package writes them, the Kernel ignores them.

## Where it runs

| | macOS | Linux |
|---|---|---|
| Sandbox | `sandbox-exec` | `bwrap` (needs `/usr/bin/bwrap`; without it SIA does not start) |
| Programs you can use | Claude Code, Codex | OpenCode (the only one on Linux for now) |
| Order queue | GitHub issues (`github.kind` is `gh`) | Local queue (`github.kind` is `local`); no GitHub connection |
| Agents' network | Local proxy `127.0.0.1:7890` only; other local ports closed | None. The Kernel forwards model requests from outside; the key stays out |
| Guard | `launchd` runs it every minute | No installer; a person has to watch for problems |
| Kernel Line (SIA changes the Kernel) | Can be turned on | Not available |

## Quick start 1: macOS, GitHub queue

Before you start: Claude Code is installed at `~/.local/bin/claude`; `gh` is logged in; the local proxy listens on
`127.0.0.1:7890` (the address is fixed in the Kernel); if you use Codex, Codex is installed too.

1. Get the code, make a home, and write the Kernel config `<home>/kernel/config.json`:

```json
{
  "limits": {"per_attempt_usd": 5, "per_attempt_minutes": 60},
  "agent": {"slots": [{"implementer": "claude-code", "reviewer": "claude-code"}]},
  "parallel_attempts": 2,
  "github": {"kind": "gh", "repo": "<owner>/<repo>"},
  "decision_maker": {"kind": "cli"}
}
```

2. The user runs this once, in person, to store a dedicated login for the Claude agents (the token is not shown). Without it,
   agents can read the keychain, and Runs for outside projects refuse to start:

```bash
python3 <repo>/bin/sia --home <home> claude-login
```

3. Open an issue in the GitHub repository as an Order, then approve it and start work:

```bash
python3 <repo>/bin/sia --home <home> approve <issue number>
python3 <repo>/bin/sia --home <home> serve
```

If you use Codex and have not made its dedicated login yet, `sia` refuses to start and prints the login command to run.

## Quick start 2: Linux, local queue with OpenCode

Before you start: `python3` (3.10 is enough), `git`, `/usr/bin/bwrap`, an OpenCode program, and an `https://` model gateway
with its key.

1. Get a commit from the `sia-live` branch (the Kernel and `sia/` are both in it). The first Run stores the `sia/` in that
   code as version 1.
2. Make a home and put the model key at `<home>/kernel/model.key`: one line, mode 600, owned by you. The user puts the key
   there in person.
3. Write `<home>/kernel/config.json` (`chmod 600`):

```json
{
  "limits": {"per_attempt_usd": 5, "per_attempt_minutes": 120},
  "call_timeout_seconds": 2400,
  "agent": {"slots": [{"implementer": "opencode", "reviewer": "opencode"}]},
  "parallel_attempts": 2,
  "opencode": {
    "binary": "<absolute path of the opencode program>",
    "provider": "gateway",
    "model": "<model>",
    "base_url": "https://<gateway-url>",
    "api": "responses",
    "key_file": "<home>/kernel/model.key",
    "limits": {"per_call": 1000000, "per_run": 5000000, "per_day": 20000000}
  },
  "sandbox_read": ["<folder of opencode>", "<the project's build tool folder>"],
  "github": {"kind": "local"},
  "decision_maker": {"kind": "cli"}
}
```

4. Connect the project (register it, push the project folder's commit into the Kernel's local repository, install the Line
   package and set the project to use it), file an Order, approve it, and start work
   (details, and the traps at each step, are in [build-your-own-line.md](build-your-own-line.md)):

```bash
python3 <repo>/bin/sia --home <home> project onboard <local project folder> --check "<check command>" --line <folder with line/> --dry-run
python3 <repo>/bin/sia --home <home> project onboard <local project folder> --check "<check command>" --line <folder with line/>
python3 <repo>/bin/sia --home <home> order add --project <project name> --title "<title>" --body-file <body file>
python3 <repo>/bin/sia --home <home> approve <number>
python3 <repo>/bin/sia --home <home> serve
```

The first line only says what it would do. The second line does it, and at the end says how to file the first Order. Running
it again changes nothing. To do it by hand, use `project add`, `line install` and
`project line <project name> <Line name>`. With `parallel_attempts` at 1, `serve` exits when its work is done. With 2 or
more it stays up and waits for new approvals.

## Commands the decision maker uses every day

Every command is `python3 <repo>/bin/sia --home <home> <command>`. You can also set the environment variable `SIA_HOME`
and leave out `--home`.
Exit status: 0 done, 1 failed, 2 refused, 3 stopped partway.

| Command | What it does |
|---|---|
| `status` | Plain-language summary: each Run's state, the queue, paused gates, projects, OpenCode tokens used today |
| `inbox` | Every item waiting for your answer or approval |
| `answer <item> "<answer>"` / `accept <item>` / `reject <item> "<reason>"` | Reply to one `inbox` item; after you reply, `resume` lets the Run go on |
| `approve <number>...` | Approve and lock Orders. For SIA, write the number; for a project's own queue, write `<project name>#<number>` |
| `order add --project <name> --title "..." --body-file <file>` | File an Order in the local queue (not approved yet); `order list` shows Orders |
| `serve` | Keep working approved Orders; `--until-idle` stops when the work is done |
| `run "<request>"` | Do one Run only; returns when it is done or stopped |
| `stop` | Stop every Run in progress (workspaces are kept) |
| `resume [Run number]` | Resume a Run stopped partway; with no number, every Run that can resume |
| `abandon [Run number]` | Abandon a Run stopped partway (the workspace is kept) |
| `unpause` | Resume dispatch to a program that was paused after repeated failures, once you have read why |
| `project onboard <owner/repo or folder>` | Connect a project with one command (see below the table); `--dry-run` only says what it would do |
| `project add / list / queue / goal / line` | Register an outside project, list them, set where its Orders are filed, write its goal, set its Line |
| `line install <folder>` / `line list` / `line back <name>` | Install a Line package, list them, go back to the previous one |
| `switch-kernel <tag or commit> [--repo <repo>]` | Switch the Kernel: new Runs use the new one, Runs in progress finish as they are; `--back` goes back |
| `switch-sia <commit or tag> [--repo <repo>]` | Swap in SIA's own part from that commit (checks first; refused while a Run is going); `--back` goes back |
| `rollback <version>` | Roll SIA's current version back to any older version |
| `publish` | Send the records not yet sent to GitHub now |
| `kernel-pending` / `approve-kernel` / `reject-kernel` | Kernel Line: see, approve or reject SIA's changes to the Kernel |
| `triage` / `keeper report` | What the triage agent and the keeper have done |

`project onboard` checks the repository, registers the project, sets its queue and seats, installs the Line, makes the
label, and says how to file the first Order.

Any word not listed above (for example `sia lines`) is a command of SIA's own part. The current version runs it in the
sandbox.

## Security model

- **Sandbox**: every agent runs in a sandbox. The implementer can write only the workspace's `impl/`, the reviewer only
  `review/`. Neither can read the user's home folder, other users' folders, or where login credentials are kept.
- **What agents cannot reach**: the Kernel's code and store (`<home>/kernel/`: config, records, versions, installed Line
  packages, the model key); pushing and merging in project repositories (only the Kernel does that).
- **Linux is stricter**: the sandbox has no network. OpenCode's model requests go through the Kernel, which puts in the real
  key and counts the tokens there. At the limit it stops forwarding.
- **A change must be reviewed before it is merged**: the reviewer reviews on the review copy the Kernel prepares. The Kernel
  checks that the copy to be merged is the one that was reviewed, then runs the check command.
- **Limits**: the length of each Run, the timeout of each call, the number of calls per program, and OpenCode's tokens (per
  call, per Run, per day). At a limit SIA stops; it never quietly goes over.
- **Stop and roll back**: `sia stop` stops at any time. SIA's versions, the Kernel and Line packages all keep the old ones.
  Go back with `rollback` / `switch-sia --back`, `switch-kernel --back` and `line back`.
- **Guard**: a small program separate from the Kernel. After a new Kernel is swapped in, it enters a trial period. If the
  dispatcher cannot start or its heartbeat stops, the guard switches back to the latest good one and raises an alert. For
  now it has an installer on macOS only.
- **Records**: every Run (succeeded, failed, stopped, abandoned) is recorded in `<home>/kernel/records/events.jsonl`,
  append only.

## Where to find details

| To learn | Read |
|---|---|
| How to build a Line for your own project | [build-your-own-line.md](build-your-own-line.md) |
| Vocabulary | `GLOSSARY.md` on the `sia-live` branch |
| What the product is, and how far it got | `docs/product.md` on the `sia-live` branch |
| How to write a Line definition (`sia lines check`) | `docs/line-designer.md` on the `sia-live` branch |
| The Order draft format (for SIA's own Line) | `docs/order-format.md` on the `sia-live` branch |
| Why it is designed this way | `docs/adr/`: 0006 sandbox, 0007 Kernel boundary, 0016 parallel Runs, 0023 Kernel Line, 0025 outside projects, |
| | 0027 Agencies and seats, 0030 Linux and Line packages |
| The options of each command | `python3 bin/sia --home <home> <command> --help`, or `kernel/cli.py` |
| The exact rules for config entries | `kernel/limits.py`, `kernel/agents.py`, `kernel/launcher.py`, `kernel/projects.py`, `kernel/candidate_checks.py` |

You can read files on `sia-live` without switching branches: `git show origin/sia-live:docs/product.md`.
