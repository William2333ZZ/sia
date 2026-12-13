# ADR-0030: SIA on Linux; each concrete Line comes in a Line package; Android to HarmonyOS is the first

Status: **proposed** (2026-12-10). Design only. Replaces the premise of ADR-0029; what in 0029 still holds is in
the last section. The work is split into Orders, see `docs/research/linux-orders.md`.

## What we need to solve

The user's own words:

- "harmony 的产线是 在哪台机器上的独立，而且他有自己的控制台，和自己的数字员工你理解我意思吧，比如 opencode 是一种类似 codex 和 claudecode 的，所以不是我们这条产线"
  ("the harmony line is separate, on some machine, and it has its own console and its own digital workers, you
  get what I mean, for example opencode is something like codex and claudecode, so it is not this line of ours")
- "我理解你运行在 服务器上他会开端口，我再他的服务器端口看他的产线"
  ("as I understand it, you run on the server and it opens a port, and I look at its line on its server port")
- "这个版本的 sia 要兼容 linux 的软件生产产线，然后 sia-for-honmony 那个项目实际上是有具体产线的版本"
  ("this version of sia must support software production lines on linux, and the sia-for-honmony project is
  really the version that has a concrete line")
- "你自己来用 sia 来做就行" ("just do it yourself with sia")

The decision maker's proxy's reading (**not the user's words**): two layers. SIA is general and must be able to
run software production Lines on Linux; `sia-for-harmony-projects` is "SIA plus one concrete Line",
and that is what gets deployed to the server. SIA does this work itself; sessions outside it write no code.

## Two layers

| | SIA (this repository) | Line package (`sia-for-harmony-projects`) |
|---|---|---|
| What it is | General: Kernel, sandbox (macOS and Linux), programs (Claude Code, Codex, OpenCode), local queue | The content of one Line, plus a pinned SIA version |
| Must not have | Any HarmonyOS wording | Any Kernel code |
| Who changes it | SIA itself (Kernel Line and ordinary Lines) | SIA on this machine, as an outside project |
| Where it runs | This machine, the server | Only on the server |

**One SIA, two home directories.** The server's copy runs only one Line and one program; it does not pick work
and does not change itself.

### What is in a Line package

```
line/definition.json        Stations, sequence, send-backs, each Station's requirements (SIA's existing definition format, nothing new)
line/definition.roles.json  each role's prompt
line/stations/*.json        this Line's own Stations
line/tools/*                scripts (compile, look up the mapping table); run only in the sandbox
line/console.json           the Stations' Chinese names, colours
sia.lock                    which SIA version to use: a commit on the `sia-live` branch
deploy/                     deploy scripts; the decision maker runs them on this machine, not part of a Run
```

| The package may set | The package may not set (the Kernel and the server's config set these) |
|---|---|
| Stations, sequence, how many send-backs | Each Run's time, number of calls, token limits (ignored if the package sets them) |
| Prompts, pass criteria | Which directories are visible in the sandbox, whether there is network |
| Station names and colours | There are only two roles, implementer and reviewer; any change must be reviewed before it merges |
| Scripts | Which command is the check command, which project uses which Line: the decision maker registers these |

**How it plugs in**: the decision maker runs `sia line install <dir>`; the Kernel copies `line/` into its own
store, numbers it, records its fingerprint, and can roll it back; it takes only regular files and does not follow
links. At the start of each Run, the copy current at that moment goes into the workspace's `line/` (the instance
can read it but not write it); a change midway does not affect Runs in progress. The home directory's config pins
which Line to use: the server has just one, no labels.
SIA reads the definition from the workspace's `line/`, and its output carries back the Line's name; without it,
the Run fails.

**Why copy it in, not read the repository directly**: the Line package is something SIA itself changes. A merged
change does not take effect until someone installs it, so a Run cannot change how it itself is reviewed.

### How the SIA version is pinned and updated

Every commit on the `sia-live` branch is already a whole "Kernel plus SIA current version" (`_combine` in
`kernel/publish.py`), so one commit id is enough.
When a new home directory starts for the first time, the Kernel takes the `sia/` in that copy as version 1;
nothing needs adding. To update: open an Order in the Line package that changes only `sia.lock` -> merge -> the
decision maker runs `deploy/` (see section 5).

**Compiling is the project's registered check command.** The Kernel and the compile tools are on the same
machine, and today's Kernel already runs the check command before delivery; if it fails, the change does not
merge (`_land` at `kernel/projects.py:877`).
One thing to add: today only a failure that comes from combining with others' changes is sent back to the
implementer, and a change that fails on its own ends as failed. Change it so both are sent back, with the same
cap on the number of times.
So 0029's delegate program, leases, `must_pass` and remote seats are all dropped.

## 1. What the Kernel must change to run on Linux

| Where | Today | Change to |
|---|---|---|
| Sandbox `launcher.py:564` | `sandbox-exec` | Choose by system; on Linux use `bwrap`. This is the only opening, and everything goes through it |
| Rules `launcher.py:342` | Allow everything by default, list what is not allowed | The other way round: mount only what is needed. Read-only: system directories, Node, OpenCode, the HarmonyOS tools, the skill copies, the workspace; writable: its own area and its own fake home directory; `/tmp` is empty. Paths are the same as outside |
| Network | Internet allowed, no connections to this machine | No network; only one local socket is passed in (see 2). Stricter than this machine |
| Sending signals, finding system services | Blocked one by one | Its own process space and network space, so it cannot see them at all |
| Leftover processes `survivors.py:25` | Loads macOS libraries; **crashes on import on Linux** | When the first process in the process space dies, everything in it dies; only check that it is really gone |
| Keychain, `keychain` in `supervisor.py` | Without its own login, instances are taken to be able to read the keychain, and project work is refused | Not macOS means "no" |
| Guard (needed only before the server goes live) | `launchd`, `/usr/sbin/lsof` | `crontab` once a minute; find `lsof` on PATH |
| Paths | Homebrew, `/private/…` | Take them by system |

No change needed: file locks, process groups, the version store, records (the source parses cleanly under Python
3.9, and 3.10 is enough; it has just never run on Linux).
Instances never get a GitHub, Claude or Codex login, and none of these are put on the server either.

**One thing that matters**: our user on the server is in the `docker` group, which is as good as root. The docker
socket must never appear in the sandbox (the mounts above leave it out by design; a test must pin this);
the other way round, others in the same group on that machine can see everything of ours, including the model
keys in `.env`. This cannot be stopped, only known.

## 2. The OpenCode program

Read from the 1.18.3 source and docs; not run:

- **How it starts**: `opencode run --format json --model <gateway>/<model> [--session <id>] <prompt>`, with
  standard input from the null device (it reads standard input to the end). It starts a server inside its own
  process and opens no port.
- **Permissions**: without auto-approval it refuses everything it would ask about. The config allows everything
  explicitly (except web fetch), and the sandbox guards the boundary. Turn off auto-update, fetching the model
  list, and reading `.claude`.
- **Result**: one JSON object per line. The reply is the text of the last step; success needs all three: exit
  code 0, no `error`, and the last `step_finish` has the reason `stop`.
- **Resuming a session**: sessions are stored in a database in the fake home directory; `prepare_state` must
  learn to keep it.
- **Keys stay out of the sandbox**: a forwarding process outside the sandbox holds the key and calls only that
  one gateway; inside the sandbox there is only a placeholder key.
- **Usage is counted at the forwarder, not taken from its reports**: its output covers only the main session, so
  what subagents spend is not visible; the forwarder sees every request. The limits are set there too, and once
  one is reached it stops forwarding: per call, per Run, and per day, all in tokens.

**What "plan usage" means here**: no window, no percentage, only "how many tokens were used today, and the
limit". When the gateway says the quota is gone or rate-limits, the existing stop-dispatch gate applies. No
money is shown.
No limit numbers are made up yet: measure one manual try, and take three times that.

**Can this model serve as implementer and reviewer?** Unknown; it has had only two smoke tests of a few hundred
tokens. Expect this for now:

- One small page at a time, revised over a few rounds, will probably compile; converting a whole app in one go
  will not.
- **Compiling catches** made-up APIs: the ArkTS compile checks types, and what is not in the SDK does not pass.
- **Compiling does not catch** missing features, empty click handlers, hard-coded fake data, or changed
  behaviour. The same model reviewing itself will miss the same places: review counts only as a filter, not as
  proof.

So machines fill the gap: besides compiling, the check command checks that every "这次做" ("do this time") item
in the mapping table points to a real file and a real symbol, and that there is no `TODO`, empty handler, or
deleted old page.
If three Orders in a row compile but a person spots missing features, stop adding to the prompts and tell the
user this model is not good enough.

**Stations** (compiling moves before review, and the implementer runs it itself; after review the Kernel runs it
again, and only the second counts):

| Station | Who | Pass criteria |
|---|---|---|
| Intake | Whoever opens the Order | Which app, which commit, which page to convert this time |
| Analysis | implementer | Mapping table, each item with its source |
| Conversion (including its own compile) | implementer | Compiles |
| Review | reviewer, new session | Item by item against the Android source |
| Compile, check delivery | Kernel, no Agent | The check command above; **hard gate** |
| Device | - | Waiting for devices; empty for now |

## 3. Where Orders come from and where results go

**Use a local queue on the server, not GitHub.** Connecting to GitHub is slow; more importantly, that machine
should not have a GitHub login.

- The Kernel already has a channel that keeps issues, PRs and repositories in local files, used for tests
  (`FakeGitHub` in `github_channel.py`). Give it a proper name, `local`, rather than writing a new one; remove the
  test-only fault injection, and add a command to open an Order (today Orders can only be opened from GitHub).
- Opening and approving Orders: the decision maker runs `sia` commands over SSH.
- Results: merged into the local repository on the server, together with the built package. The decision maker
  fetches them over SSH on this machine, then pushes them to harmony's GitHub repository. The server never pushes
  out.

## 4. Console

The server runs the existing `export_live.py` plus a read-only web server (kept in the console repository, not in
the Kernel): it serves only the console's files and `live.json`; it needs a password, and after a few wrong tries
it makes you wait a while; it has no write endpoint at all.
Station names and the legend come from the Line definition (this part of 0029's decision 4 stands). The
"pipeline" panel changes to show this Line's Stations.

- **Port**: bind a fixed high port. Whether it can be reached from outside is unknown and needs the admin to open
  it; until then, view it through an SSH tunnel, the same page. Never work around it.
- Without HTTPS the password travels in clear text, so the password is made just for this and not shared with
  anything else, and the page holds no credentials at all.

## 5. How to deploy, update and verify

The user's words (as relayed by the coordinating session): "有凭证传过去验证就行，你设计一个验证通道就行" ("just
send the credentials over and verify, you just need to design a verification channel"). The decision maker's
proxy's reading: the existing SSH login can be used for verification.

### Remote checks: the Kernel sends the code over to be checked and gets the result back

**The Kernel connects with `ssh` from outside the sandbox; the Agent sees only the result text.** Nothing is
installed on the server: each time, the Kernel sends a small runner of its own along with the code.

```json
"remote_checks": {"linux": {
  "host": "<alias in ~/.ssh/config>", "root": "/absolute/path", "command": ["python3", "bin/test"],
  "read": [], "minutes": 55, "tree_mb": 200, "disk_mb": 4096,
  "required_for": ["kernel-line"], "unreachable": "block"}}
```

It is written in the Kernel config, and Agents cannot change it: which host, what to run and for how long are all
fixed; the only thing that can be chosen is the name.

| Matter | How it is decided |
|---|---|
| Which copy is sent | The frozen copy the Kernel holds, the same one review saw; the result is recorded together with the tree's fingerprint, and it does not count if the tree changed |
| How to connect | Only by alias (the address and user name stay out of the repository and the records); no password prompt, the host fingerprint must be known, nothing is forwarded; the environment is written from scratch |
| Where it runs | A new directory under `root` (it must not itself be a link, must be owned by us, mode 700); deleted after the run, and only what it created is deleted |
| Sandbox | **Always** in `bwrap`, without network, with the same rules as section 1; no `bwrap`, no run |
| If the connection drops | The Kernel sends one byte down the connection every 20 seconds; if the far end gets nothing for 60 seconds, or the connection closes, it kills everything and deletes the directory. Stopping goes the same way. The far end also enforces the time limit itself |
| How many at once | One per host, with a lock at each end; the next run clears up what a crash left behind last time |
| What comes back | The exit code, the start and the last part of the log (64 KB in total); control characters removed; the alias, user name, home directory, the `root` path, and strings that look like keys blanked out; when it is given to the Agent each line starts with "│ ": it is material, not instructions |

**Three results, do not mix them up**: `过` ("passed"); `没过` ("failed") (the command's exit code is not 0, a
timeout, disk use over the limit) -> sent back to the implementer; `没验证` ("unverified") (cannot connect, wrong
host fingerprint, no bwrap, disk full, locked too long) -> written out plainly as "没验证" ("unverified"),
and handled by `unreachable`: `block` stops partway and resumes once it works again, **this does not count as the
Run failing**; `allow` lets it through, and the delivery note still says "没验证" ("unverified").

**When it runs**:
- *Required*: whatever `required_for` names (a project, or `kernel-line`), after review and approval and before
  merging; it checks the tree that will actually merge.
- *Requested by the Agent*: through a Kernel operation, at most 3 times per Run, with the time counted in that
  Run. A Run has only 60 minutes in total now, so **the full test suite does not fit**; register a separate fast
  one (`linux-quick`) for this.

**Two things to know**:

1. The Kernel Line has a rule: "not one line of the candidate's code runs before approval", because there is no
   sandbox to put it in. The remote end has `bwrap`, and the implementer already runs its own code in its own
   sandbox, so letting it use `linux-quick` before approval is not an exception. But the rule is written in
   ADR-0023, so the decision maker must agree to this; if not, only the required kind stays.
2. This key can do anything as our user, and that user is in the `docker` group. If candidate code really escapes
   from `bwrap`, it has that shared machine. Suggestion (not blocking): set up a separate key that can only start
   this runner.

### Deploying and updating

Outside any Run, the decision maker runs the Line package's `deploy/` on this machine. The Kernel uses that key
only for remote checks, never to deploy.

- **Update**: push the `sia.lock` commit over SSH into the bare repository on the server (not through GitHub) ->
  `sia switch-kernel` (drain, trial period and the guard's automatic roll back all exist already) -> `sia line install`.
  Swapping in a new version of SIA's own part still needs an "install this version" command (which would still
  pass the self-change check before installing); the first deployment does not need it, so it is left for later.
- **Verify**: whether things are right on Linux is caught by the remote check before merging. What needs real keys
  or an outside port (V3, V5) cannot be done in a check without network; after deploying, the decision maker takes
  a look by hand.

## Steps

| Step | What done looks like |
|---|---|
| A | On the server, a fake Agent goes through one Run in `bwrap`; after that, the existing tests that should pass on Linux all pass |
| B | OpenCode works as a program, keys stay out of the sandbox, and it stops when tokens reach the limit |
| C | Line package plugged in: one real Order goes from opening to merge, and a deliberate error in one place is sent back by the compile |
| D | The console gets a port |

A's "existing tests all green" cannot mean literally all: a set of them test macOS itself (`sandbox-exec`,
`launchctl`, the keychain, Homebrew paths); list them and skip them with written reasons.
So the first slice is smaller: **first just get one fake Run through**, then add the tests.

There is also one thing that needs no Kernel code and can be done in parallel right away: on the server, try by
hand "OpenCode converts one page in `bwrap`, then compiles it". It does not block A, but it tells us earliest
whether this model is good enough.

## What still holds from 0029 / what is void

- **Holds**: a Line is a data definition, Stations are recorded in history, the legend comes from the definition,
  there are still two roles, the workbench is not used, the harness is only a reference book, the licence
  reminder.
- **Void**: app code in the harmony repository's `apps/` (the Line package and the apps to convert are kept
  apart; each app has its own local repository); all of decision 3 (jobs, leases, remote seats, `must_pass`);
  "converting in a seat on this machine"; picking a Line by label, `line` in the lock, two legends drawn in one
  chart.
- **Code parked on a branch** (`kernel/adr-0029-stage-1`): not merged. The parts "tell SIA which Line to use, have
  it confirm, record Station names" can be copied into C's Order; the label and lock half is void.

## Least sure about

1. Whether the model is good enough; only that manual try will tell.
2. Compiling projects with dependencies needs network to download packages, and the sandbox has no network. The
   first app has no dependencies; later the Kernel prefetches them outside the sandbox from a fixed list.
3. Shared machine: how to limit CPU and memory has not been checked (whether `systemd --user` can be used is
   unknown), and whether `crontab` is allowed has not been checked either.
