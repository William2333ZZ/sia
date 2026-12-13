# SIA

SIA runs coding agents on your Mac to turn GitHub issues into merged changes, and it improves its own code with the same loop. A small protected Kernel has one Claude Code agent build each Order in a sandbox and a second agent review it, then runs the checks itself and merges the result. Once an Order is approved, by you or by an agent you allow to approve, no one has to watch it.

SIA is one person's working system, not a packaged product. It assumes macOS, and most of its docs and all of its command output are in Chinese.

```mermaid
flowchart TD
    goal["Goal: docs/goal.md"] --> pick["Picking Run proposes Order drafts<br/>when the queue is empty (opt-in)"]
    person["A person opens a GitHub issue"] --> order
    pick --> order["Order"]
    order --> approve{"Approved?<br/>by you, or by the keeper agent (opt-in)"}
    approve -->|yes| impl["Implementer agent changes a copy<br/>in a sandbox"]
    impl --> review["Reviewer agent reads a clean review copy<br/>in a sandbox"]
    review -->|fails| impl
    review -->|passes| checks["Kernel runs the checks in a sandbox"]
    checks -->|fail| impl
    checks -->|pass| land["Kernel lands the change"]
    land --> own["SIA's own part: a new numbered version"]
    land --> proj["Your project: a merged pull request"]
    land --> kern["The Kernel itself: approved, then swapped in (opt-in)"]
    kern --> guard["Guard rolls back a new Kernel<br/>that does not come up"]
```

## Vocabulary

| Term | Meaning |
|---|---|
| Kernel | The protected base that every Line shares: dispatch, sandboxes, limits, records, checks, merges, rollback. Agents cannot write it. SIA can change it only through the Kernel Line, which is off by default. |
| Agency | One body of work the Kernel serves: SIA itself, and each project you register. Each has its own queue. |
| Order | One request, as a GitHub issue or an entry in a local queue. Nothing runs until an Order is approved, and approval locks its text. |
| Line | The way an Order becomes a result: a set of Stations joined by a Workflow. |
| Station | One reusable step: its job, its pass criteria, who does it (an agent or the Kernel), and its inputs and outputs. |
| Workflow | The order of Stations, where a failed review sends work back, and how many times. |
| Run | One pass of one Order through a Line. |

SIA's code has two halves. The Kernel (`kernel/`, `bin/`, `guard/`, `tests/`) is protected. SIA's own part is everything else, mainly `sia/` and SIA's own docs. It holds the orchestration, prompts, and Station library. Runs can change SIA's own part, and the Kernel stores each accepted change as a numbered version. Version 1 is called the seed.

The other roles in the diagram:

- The implementer writes the change in its own folder of the Run's workspace. The reviewer is a separate agent that judges it and can write only its own folder.
- A picking Run (opt-in) reads SIA's goal in `docs/goal.md` when the queue is empty and proposes Order drafts.
- The keeper (opt-in) is an agent the Kernel wakes on a timer to make routine decisions, such as approving Orders.
- The guard is a small separate program that rolls back a new Kernel that fails to come up.
- A seat is room for one Run. Agents are Claude Code or Codex on macOS, and OpenCode on Linux.

The full glossary is [GLOSSARY.md](GLOSSARY.md) (Chinese).

## Quick start (macOS)

### Prerequisites

- macOS. Agents run under `/usr/bin/sandbox-exec`. For Linux, see [Linux (experimental)](#linux-experimental).
- Python 3.10 or newer, installed outside `/Users` and `/Volumes` (Homebrew works). The sandbox cannot read `/Users` (your home folder and `/Users/Shared` too), `/Volumes` (other disks), or the temp folders, so a Python from pyenv, uv, or conda under `~` fails inside it. The `/usr/bin/python3` that ships with macOS is 3.9 and fails at import.
- `git`, and `gh` logged in if your Orders or projects are on GitHub. The Kernel uses your `gh` login to read issues, push branches, and open and merge pull requests.
- Claude Code, logged in. Its native installer (`curl -fsSL https://claude.ai/install.sh | bash`) puts it at `~/.local/bin/claude`, where the Kernel looks first; otherwise it looks on `PATH`, or you name the file in the Kernel config (`"tools": {"claude-code": "/path/to/claude"}`, and the same for `codex` and `gh`; git is always the one on the Kernel's `PATH`). Runs use your Claude plan's usage.
- If this machine reaches the internet only through an HTTP proxy, its address. The Kernel config says it (`"network": {"proxy": "http://127.0.0.1:7890"}`) or says there is none (`{"proxy": null}`). Agents, `sia claude-login`, and the Kernel's own `gh` and `git` all go that way. On macOS the sandbox closes every address of this machine except a proxy's port on `127.0.0.1`, and closes IPv6. Only HTTP proxies are supported; a SOCKS-only proxy is not.

### 1. Get the code and make a home

The `sia-live` branch holds the Kernel plus the current version of SIA's own part. `master` holds the Kernel plus the seed, which cannot work on other projects. All state for one deployment lives in a home folder.

```bash
git clone --branch sia-live https://github.com/William2333ZZ/sia.git
cd sia
export SIA_HOME="$HOME/sia-home"
alias sia="python3 $PWD/bin/sia"
sia init "$SIA_HOME" --usd 5 --minutes 60          # add --proxy http://HOST:PORT if you need one
```

`sia init` writes `$SIA_HOME/kernel/config.json` and nothing else: one seat, Claude Code as implementer and reviewer, the local queue, and your caps for each Run. It creates nothing on GitHub and changes no login, and it refuses a home that already has a Kernel. Only you write this file; agents cannot reach it. Then it prints the next commands.

### 2. Check the machine

```bash
sia doctor
```

It checks, without changing anything: the Python version and where it is installed, the sandbox, `git`, `gh` and its login, the home and its Kernel config, the proxy if one is set, each agent program (installed, in a form the sandbox can run), free disk space, and last, once all of that passes, each agent program's login, through one tiny call in the sandbox that uses a little of your plan (`sia doctor --no-login-check` leaves it out). Each failed check prints its fix, and the command exits 1 while anything required is missing. If your shell sets proxy variables that the config does not use, it says so.

The config `sia init` writes, and what to change in it:

```json
{
  "limits": {"per_attempt_usd": 5, "per_attempt_minutes": 60},
  "agent": {"slots": [{"implementer": "claude-code", "reviewer": "claude-code"}]},
  "parallel_attempts": 1,
  "network": {"proxy": null},
  "github": {"kind": "local"},
  "decision_maker": {"kind": "cli"}
}
```

- `limits` caps each Run's spend and time. They have no defaults, and SIA refuses to start without them. The dollar cap is a backstop computed at public prices.
- `parallel_attempts` is the number of seats. `agent.slots` says which program plays each role.
- `network` is required once a real agent program is configured. SIA refuses to start without it, and says the line to add.
- With `"github": {"kind": "local"}` you file Orders with `sia order add --title "<title>" --body-file <file>`. To use a GitHub issue queue instead, create a private repository yourself (`gh repo create <owner>/sia-orders --private`) and write `"github": {"kind": "gh", "repo": "<owner>/sia-orders", "publish": false}`. `"publish": false` keeps the Kernel from pushing SIA's versions there. Without it, each version becomes a pull request into a `sia-live` branch there, which the Kernel starts from that repository's `master`.
- `decision_maker` `cli` sends questions and approval requests to `sia inbox`.

Run `sia status`. It prints, in Chinese, that there are no Runs yet and that 0 of 1 seats are busy.

### 3. Give agents their own Claude login

```bash
sia claude-login
```

Run it once, yourself. It runs `claude setup-token` and stores the token in the Kernel store without showing it. Without it, agents on macOS can read your login keychain, and Runs for other projects refuse to start.

### 4. File, approve, and run an Order

This first Order is work on SIA itself. File it, for example titled `Add an English summary to GLOSSARY.md`, with the body "Add one English sentence under the title that says what the file is. Done when the first paragraph is English and nothing else changed." Use `sia order add` with the local queue, or open an issue in a GitHub queue. Then:

```bash
sia approve <issue-number>
sia serve --until-idle
```

`sia status` shows progress, and `sia inbox` lists anything waiting for you. The first Run stores SIA's own part from your checkout as version 1. Each Run keeps its workspace in `$SIA_HOME/work/<Run>/` and its full log in `$SIA_HOME/kernel/runs/<Run>/`, and its summary lists the calls, time, and tokens it used. To remove SIA, run `sia service uninstall` if you installed the service, unload the guard's launchd job if you installed it, and delete `$SIA_HOME`.

## What it does

- Works each approved Order through a Line: implement, review, Kernel checks, land. In the default Line a failed review goes back to the implementer up to 2 times, and a failed check or merge conflict up to 2 times.
- Runs three kinds of Run. SIA's own Runs change SIA's own part and become a new version. Project Runs end in a merged pull request on the project's target branch. Kernel Line Runs change the Kernel and are off by default.
- Keeps running without you. `sia service install` keeps `sia serve` up under launchd or systemd. A Run stopped by a crash, a service stop, or a GitHub or network failure resumes by itself up to 3 times.
- Pauses new work for one program, without stopping its running Runs, when it hits its plan's usage limit (until the reset) or when its last 5 Runs all failed (until `sia unpause`).
- Can pick its own work (off by default). The Kernel screens each draft from a picking Run before it becomes an Order.
- Can approve Orders with the keeper (off by default). Its tiers are `off`, `advise`, and `act`, with default caps of 2 approvals per round and 10 per day.
- Gives each project its own Line. A Line package adds Stations, prompts, and scripts. Limits, sandbox reach, and the check command stay in the Kernel config.

## How the loop works

1. An Order waits in the queue until it is approved. You approve with `sia approve`, or `sia accept` for a picking draft, unless the keeper does it.
2. `sia serve` starts a Run when a seat is free. The Kernel copies the current code into the Run's workspace.
3. The implementer changes the copy.
4. The Kernel builds a review copy: the baseline plus one commit, with none of the implementer's notes. The reviewer judges it against the Order's locked text.
5. The Kernel runs the checks in a sandbox. For SIA's own part these are SIA's unit tests, plus a small fixed task that proves the new version can still change itself. For a project, it is the check command you registered.
6. The Kernel lands the change after checking that it is the tree that was reviewed. SIA's own part becomes a new version, and older versions stay available. Project changes merge through a pull request. Kernel changes wait for an approver, who runs `sia approve-kernel` with the change's fingerprint.
7. After a Kernel swap, the guard watches the new Kernel through a trial period. You install the guard to run every minute under launchd: `python3 guard install --home "$SIA_HOME"`, then `python3 guard launchd --home "$SIA_HOME"` prints the job.

## Safety model

### What the Kernel enforces

- Every agent runs in an OS sandbox, with the gaps listed in the next section. On macOS the profile denies reads of your home folder, other users' folders, external volumes, and temp folders, with a short allowlist. It denies writes outside the agent's own folder, most system services, Apple events, signals to other processes, unix sockets other than DNS, IPv6, and every address of this machine other than the proxy's port.
- Agents cannot write the Kernel store (`$SIA_HOME/kernel/`: config, records, versions, Line packages, keys). They get no push or merge step; the Kernel does both, outside the sandbox.
- Per-Run time and spend caps, a per-call timeout, and the dispatch pauses above stop work when they trip.
- Every Run is recorded in the append-only `kernel/records/events.jsonl`.
- `sia stop` stops all Runs and keeps their workspaces. The guard has its own stop that uses no Kernel code.
- Old versions stay: `sia rollback`, `switch-sia --back`, `switch-kernel --back`, and `line back`.
- A Kernel change passes a static gate run by the old Kernel and waits for an approval of its exact fingerprint. It then must pass the existing tests and a check that the old Kernel can still read the state the new one writes. The Kernel will not swap without the guard installed. In the trial period the guard rolls back if the new Kernel's dispatcher is not up after 3 minutes or its heartbeat is 10 minutes old. A few paths never change through the Kernel Line: the guard, the Kernel store and swap code, that state check, the limits, the login readers, the service installer, `bin/`, and `.github/`.
- Project repositories must be private. The Kernel refuses to onboard a public one and will not write on its issues.

### What it does not protect against

- On macOS the sandbox allows by default and denies listed categories. Other categories, such as hardware devices and shared memory, stay open (issue #31). Agents can reach the internet over IPv4, and other machines on your local network: the sandbox cannot tell those addresses apart. They can reach whatever your proxy forwards to; if it forwards to this machine's own addresses, local services are reachable through it (`sia doctor` checks this). On Linux the sandbox has no network; the Kernel forwards model requests from outside it and holds the key.
- Without `sia claude-login`, macOS agents can read your login keychain, which holds your `gh` token. They then hold your whole GitHub account ([ADR-0010](docs/adr/0010-instances-may-hold-user-credentials-in-first-version.md)). SIA refuses to start Runs in that mode while its repository is public or `github.public` is set.
- The Kernel merges with your own GitHub login, and SIA sets up no branch protection. A bug in the Kernel's gates has no second line of defense.
- A Kernel change approver reads a diff and summary that contain text written by the agent under review. An approved bad Kernel runs outside the sandbox as you. The guard catches a Kernel that does not start, not one that misbehaves.
- One agent call can overshoot the spend cap before the Kernel stops it.
- A project's check command can run scripts from the project repository. An implementer that edits those scripts edits the check. The reviewer is told to treat that as a change to the check.
- Only the repository's owner and the logins in `github.trusted_authors` count on GitHub. The Kernel drops every issue, comment and pull request anyone else writes, by the author login GitHub reports. It lists each trusted login's issues separately, so other accounts' issues cannot push them out. It withdraws an approval only when that issue itself reads as closed or gone ([ADR-0036](docs/adr/0036-only-trusted-authors-count.md)). This does not stop an agent from reading a stranger's public text over the network and copying it into a follow-up. SIA's own queue may be public only with `"github": {"public": true}`; a project's queue must be private. Before you make the queue public, limit interactions to collaborators and turn Actions off (ADR-0036, "Settings at flip time").
- A sandbox escape is out of scope ([ADR-0006](docs/adr/0006-kernel-isolation-by-os-sandbox.md)).

## Onboard your own project

One command registers a project as its own Agency. Run it with `--dry-run` first: it prints each step and how to undo it.

```bash
sia project onboard <owner>/<repo> --check "npm test" --dry-run
sia project onboard <owner>/<repo> --check "npm test"
```

It checks that the repository answers and is private, registers the project with its branch (default `main`) and check command, and installs a Line package if you pass `--line <dir>`. It then prints how to file the first Order. Running it again changes nothing. There is no offboarding command yet; remove the entry from `projects` in the config by hand.

- By default, Orders for the project are issues in SIA's queue with the label `project:<name>`. With `--queue own` they are issues in the project's repository, approved as `sia approve <name>#<number>`.
- Without `--line`, Runs use the default Line: implement, review, run your check, merge. Writing a Line package is covered in [docs/build-your-own-line.md](docs/build-your-own-line.md) (Chinese), including troubleshooting.
- The Kernel runs only the check command you registered. It never reads one from the repository.

## Command cheat-sheet

Every command is `python3 bin/sia --home <home> <command>`, or `sia <command>` with the alias and `SIA_HOME` above. Each takes `--help`. Exit codes: 0 done, 1 failed, 2 refused, 3 stopped partway.

| Command | What it does |
|---|---|
| `status` | Plain summary of Runs, the queue, paused programs, and projects |
| `inbox`, `answer`, `accept`, `reject` | Items waiting for you, and your reply; then `resume` |
| `approve <N>...` | Approve and lock Orders (`<project>#<N>` for a project's own queue) |
| `serve [--until-idle]` | Work approved Orders. With 2 or more seats it waits for new approvals; `--until-idle` stops when the queue is empty |
| `run "<request>"` | One Run on SIA itself, without an issue |
| `stop`, `resume [N]`, `abandon [N]` | Stop all Runs, continue stopped ones, or give one up; workspaces are kept |
| `unpause` | Resume new work for a program paused after repeated failures |
| `service install`, `uninstall`, `status` | Keep `serve` running under launchd or systemd |
| `project onboard`, `add`, `list`, `queue`, `goal`, `line` | Register and configure projects |
| `order add`, `list` | Local queue |
| `line install`, `list`, `back` | Line packages |
| `rollback <version>`, `switch-sia`, `switch-kernel` | Move SIA's own part or the Kernel to another version; `--back` returns |
| `kernel-pending`, `approve-kernel`, `reject-kernel`, `reopen-kernel-line` | Review Kernel changes |
| `keeper report`, `triage` | What the opt-in keeper and triage agents did |
| `claude-login` | Store a dedicated Claude Code login in the Kernel |
| `init <home>`, `doctor [--no-login-check]` | Make a new home with a minimal config; check this machine and the home |
| `publish` | Send pending GitHub writes now |

Any other word, such as `sia lines`, is a command of SIA's own part, run in the sandbox.

## Repository map

| Path | What it is |
|---|---|
| `bin/sia`, `bin/test` | The command line, and a parallel runner for the test suite |
| `kernel/` | The Kernel. `kernel/launcher.py` builds the sandboxes; `kernel/cli.py` defines the commands |
| `kernel/vendor/` | Pinned copies of the pstack and mattpocock-skills skill packs that every Claude Code agent loads |
| `guard/` | The guard. It uses only the Python standard library and never imports `kernel` |
| `sia/` | SIA's own part: orchestration, prompts, and the Station library |
| `tests/` | Kernel tests. `tests/added/` holds tests that Kernel Line Runs added; they run only in a sandbox |
| `docs/adr/` | Decision records. 0001 to 1000 belong to the Kernel; SIA's own start at 1001 |
| `docs/build-your-own-line.md` | How to write a Line package |
| `docs/operator-guide.zh.md` | The operator guide, including the Linux setup |
| `GLOSSARY.md`, `CODING_STANDARDS.md` | Domain terms, and the rules for code in this repository |

Branches: `master` is the Kernel and the seed, written only from outside SIA. `sia-live` mirrors the current version of SIA's own part and is written only by the Kernel. `sia/<Run>` and `kernel/<Run>` are the Kernel's pull request branches.

## Status and limitations

- This is one person's working system, built for the owner's own Mac and projects. Agents wrote most of it. Of the 283 non-merge commits on `master` up to `5891a44`, 277 carry a `Co-Authored-By: Claude` line. Up to `6d20d27`, `sia-live` holds 225 commits that each record a new version of SIA's own part. Its [merged pull requests into `sia-live`](https://github.com/William2333ZZ/sia/pulls?q=is%3Apr+is%3Amerged+base%3Asia-live) show real Orders and their results.
- It assumes macOS: `sandbox-exec` and launchd. Linux support for Claude Code is experimental and unverified; see [Linux (experimental)](#linux-experimental).
- The language is mostly Chinese. Every command prints Chinese, and 29 of the 33 decision records in `docs/adr/` are in Chinese. Recent code comments and a few decision records are in English.
- Picking, the keeper, the triage agent, and the Kernel Line are off until you turn them on in the config.
- Codex needs its own dedicated login, which the Kernel checks before it starts a Run.

## Linux (experimental)

Linux support for Claude Code is **experimental and unverified**. It was built and unit-tested on macOS with Linux mocked, and it has not run on a real Linux machine. It stays behind an opt-in until the test matrix in [docs/linux/vm-test.sh](docs/linux/vm-test.sh) passes ([ADR-0039](docs/adr/0039-claude-code-on-linux-behind-an-opt-in.md)). OpenCode on Linux works without the opt-in. Codex does not run on Linux.

- **Sandbox.** Agents run under bubblewrap (`sudo apt-get install bubblewrap`; 0.8 or newer also blocks user namespaces inside). Before a Run, the Kernel starts it once and refuses with the fix when it fails. On Ubuntu 24.04 the fix is an AppArmor profile for `/usr/bin/bwrap`, which `sia doctor` prints and you install yourself. Containers are not supported.
- **Network.** The sandbox has no network. Claude Code reaches only `api.anthropic.com`, on port 443, through a relay the Kernel runs. The relay resolves the name itself and refuses local and private addresses. WebFetch, package installs and git over the network do not work from inside a Run.
- **Login.** There is no keychain. Run `sia claude-login` once; on a server it shows an address to open on any device. The token is stored with mode 0600 and handed to each instance through a pipe. The Kernel also needs `kernel.yama.ptrace_scope` 1 or more; Debian's default is 0, and `sia doctor` gives the fix.
- **Opt in.** Add `"linux": {"experimental": ["claude-code"]}` to the Kernel config. `sia doctor` says what is still missing.
- **Always on.** `sia service install` writes a systemd user service. `python3 <home>/kernel/guard systemd --home <home>` prints the guard's service and timer. Run `loginctl enable-linger $USER` so both keep running after you log out.

## Credits

SIA follows ideas from Lauren Tan (poteto): the [pstack](https://github.com/cursor/plugins/tree/main/pstack) skills and the talk "All Code Is Slop (Except Mine)". Two show up directly in the design. Rules go into code structure and checks before prose ([ADR-0013](docs/adr/0013-rules-sink-into-structure-and-checks-prose-last.md)). The keeper approves Orders by the rules of pstack's triage bot ([ADR-0032](docs/adr/0032-the-keeper-approves-orders.md)). The Kernel loads a pinned copy of pstack 0.15.51 into every Claude Code agent, and a copy of Matt Pocock's mattpocock-skills 1.3.2 the same way. Both copies keep their MIT licenses in `kernel/vendor/`. This project is not affiliated with or endorsed by either author.

## License

MIT; see [LICENSE](LICENSE). Third-party code and its licenses are listed in [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).

## Read further

| To learn | Read |
|---|---|
| How to run and operate SIA, Linux included (Chinese) | [docs/operator-guide.zh.md](docs/operator-guide.zh.md) |
| How to build a Line for your project (Chinese) | [docs/build-your-own-line.md](docs/build-your-own-line.md) |
| Why the sandbox looks the way it does | [ADR-0006](docs/adr/0006-kernel-isolation-by-os-sandbox.md) |
| How SIA changes its own Kernel | [ADR-0023](docs/adr/0023-kernel-line-old-kernel-gates-approver-is-a-slot.md) |
| Projects, Agencies, and seats | [ADR-0025](docs/adr/0025-runs-for-external-projects.md), [ADR-0027](docs/adr/0027-agencies-and-seats.md) |
| What SIA is aiming at, and how far it got | `docs/goal.md` and `docs/product.md` on the `sia-live` branch |
