# ADR-0017: Codex as a second agent program, behind the same adapter interface

Status: adopted (locked Order #95, 2026-12-09)

## Context

How the decision maker set things up (#95):
- One SIA, one queue, two agent programs.
- In one Run the implementer and the reviewer come from different programs by default: one supplier writes, the
  other reviews.
- Usage of the two is recorded separately, with no dollar figures.
- Isolation is not loosened.

## Decision

### Where it plugs in

`kernel/agents.py` gets `CodexAdapter`, next to `ClaudeCodeAdapter`. Both meet the same `Adapter` interface
(`argv` / `parse`). Everything else (slots, queue, review, checks, version swaps) is shared.

- Programs per slot: the Kernel config key `agent.slots` gives a pair of programs for each slot, for example:
  ```json
  "agent": {"slots": [{"implementer": "claude-code", "reviewer": "codex"},
                      {"implementer": "codex", "reviewer": "claude-code"}]}
  ```
  - When there are fewer slots than parallel Runs, the slots are used again in turn.
  - The old form `{"adapter": "claude-code"}` still works: every slot and every role uses it.
- Before a Run first calls an agent, the Kernel gives it a slot and that pair of programs, and records them in the
  Run's state as `slot` and `programs` (event `programs_assigned`). Resume and the self-change check use the same
  pair.
- The orchestration protocol does not change. A Codex instance gets the same prompt as a Claude instance. The
  adapter converts only two things that hold only for Claude Code:
  - A leading slash command `/mattpocock-skills:<skill>` becomes "first read this skill's SKILL.md in full, and
    follow it". The skill file is the same copy the Kernel holds, read-only.
  - A new session starts with a note from the Kernel: where the prompt mentions the Agent tool or subagents, Codex
    has no such tool, so it does the work itself, one step after another.
  - `sia/workflow.py` belongs to SIA, and is not changed.
- The models are fixed in `kernel/agents.py` (formerly in `kernel/launcher.py`, see the second 2026-12-13
  addendum at the end): the implementer uses `gpt-6.2-sol` ("go-to model for coding" in the plan's description),
  the reviewer uses `gpt-6.2-astra` ("most capable model for complex coding"). They match sonnet / opus on the
  Claude side.

### Launch arguments (fixed in `agents.codex_argv`)

```
codex exec --json --skip-git-repo-check --ignore-user-config --ignore-rules
           -s danger-full-access -c approval_policy="never" -m <model> -C <write area> [resume <session>] <prompt>
```

- What runs is Codex itself, `/Applications/ChatGPT.app/Contents/Resources/codex-cli/CodexCLI.app/Contents/MacOS/codex`.
  `codex-cli/bin/codex` is only a shell script that hands off to it.
- Reading the result: the event stream from `--json`.
  - `thread.started` gives the session id. Resume uses `exec … resume <session id> <answer>`.
  - The last `agent_message` is the answer. `turn.completed` carries the usage (token counts).
  - `turn.failed` or `error` means the call failed.
- Timeouts, the time limit and stopping are still handled by the Kernel, in the same code as for Claude instances.
- Codex has no per-call budget flag and does not count in dollars: its calls are recorded at cost 0, and reports
  give only the number of calls, the time used and the tokens. For one shared way to count usage against the plan,
  see #38.

### How the two sandboxes stack

Codex's own sandbox on macOS is also `sandbox-exec`. macOS does not let a process that is already in a sandbox add
another one. Tested: inside the Kernel sandbox, running `sandbox-exec` or `codex sandbox macos` both report
`sandbox_apply: Operation not permitted`. With Codex's own sandbox on, every command it runs fails.

So Codex's own sandbox is turned off (`-s danger-full-access`), and the Kernel's sandbox still covers Codex and
everything it starts.
- This does not loosen any Kernel rule: what may be read and written, network, signals and system services are
  still decided by the Kernel's rules.
- What Codex's own sandbox would block, the Kernel's sandbox already blocks.
- `CodexSandbox` in `tests/test_codex.py` pins the fact that nesting does not work.

### Rules Codex instances have on top of Claude instances (added only to Codex instances)

1. **The preferences service, narrowed by domain.**
   - At start, Codex reads its managed settings (`com.openai.codex`) through the system's preferences service. If
     it cannot, it refuses to start: "Failed to synchronize managed preferences". Tested: allowing only
     `cfprefsd.daemon` is not enough.
   - The Kernel allows the two services `com.apple.cfprefsd.agent` / `cfprefsd.daemon`, and at the same time:
     - `(deny user-preference-write)`: no preference can be written;
     - `(deny user-preference-read)`, with only `com.openai.codex` and the global domain allowed back.
   - Tested: in the sandbox, `defaults read com.apple.dock` and `com.apple.finder` both read nothing, and
     `defaults write` writes nothing. Nothing was written outside the sandbox either.
   - Risk: the instance can read the global domain (general settings such as language and region) and Codex's own
     settings.
   - #24 recorded "when system services are allowed by default, an instance can write files outside the sandbox
     through the preferences service". This does not go back to that: every write is refused, and reads are
     limited to two domains.
2. **Login.** See the next section.

The sandbox rules for Claude instances do not change at all.

### Login: a copy only for SIA, never touching the user's own ~/.codex

An instance's `CODEX_HOME` is `.codex` in its own state directory:
- it is made fresh each time, with an empty `config.toml` that the Kernel writes;
- plus `--ignore-user-config` / `--ignore-rules`.

So the instance cannot read the user's Codex config, sessions or MCP settings, and settings it writes there do
not take effect the next time.

The login is a copy only for SIA, in `codex-login/` under SIA's home directory, not in the Kernel's storage.
- `auth.json`, `auth.json.lock` and `auth.lock` in the instance's `CODEX_HOME` are links to there.
- The sandbox allows reading and writing only these three files. Other files under `codex-login/` cannot be
  written.
- Several slots share one login. When Codex refreshes the login, its own lock files keep them out of each other's
  way.
- If Codex writes the refreshed login as a new file of its own (instead of writing through the link), the Kernel
  saves it back to `codex-login/` after the call (event `login_refreshed`, formerly `codex_login_refreshed`). The
  Kernel only moves the file and does not read its contents. This step runs outside the sandbox, so it follows no
  link; see the 2026-12-13 addendum at the end.
- When the Kernel config uses Codex and SIA's login has not been made yet, the Kernel refuses to start, says why in
  plain words, and gives the login command:
  ```
  CODEX_HOME=<SIA home>/codex-login /Applications/ChatGPT.app/Contents/Resources/codex-cli/CodexCLI.app/Contents/MacOS/codex login
  ```

Why not just let the instance read the user's own `~/.codex/auth.json`, read-only:
- When Codex refreshes a login, the server voids the old refresh token. If the new token cannot be written back,
  that login stops working.
- When the user's own Codex and SIA's slots share one copy, and either side cannot write back or both race to
  refresh, the other side is logged out.
- When #95 was tested, the server had already marked the user's own login as "refresh token revoked". Whether the
  few read-only trial runs caused it cannot be found out.
- The cost of a separate copy: one more login on the same ChatGPT account.

#### How the login broke this time, and the lessons (2026-12-09)

What happened:
1. While finding out whether Codex could run in the Kernel sandbox, we did a few trial runs: the instance's
   `CODEX_HOME` held a link to the user's `~/.codex/auth.json`, and the sandbox allowed reading it but not
   writing it.
2. After that, running Codex with the user's own login reported "refresh token revoked" both inside and outside
   the sandbox (401 token_revoked). The modification time of `~/.codex/auth.json` had not changed.
3. The most likely cause: during one trial run the access token expired, and Codex went to refresh it. The server
   issued a new refresh token and voided the old one at the same time, but the new token could not be written
   back to the read-only file, so only the voided old token was left. It may also have been voided before the
   trial runs; this cannot be found out.
4. The result: the user logged in again (the copy only for SIA).

Lessons:
- Never mount a login file read-only for a program that refreshes its own tokens. Either let it write back, or
  give it nothing.
- Do not share one copy with a login the user is using.
- Trial runs to find things out follow these two rules too: a read-only mount looks safer, but in fact it breaks
  the login.

SIA's login for the real home directory is at `/Users/hhdz/SIA/sia-home/codex-login`.

Risk: an instance can read this login (just as a Claude instance can read the Claude Code login through the
keychain, which ADR-0010 accepted), and can also break or delete it. If it breaks, only SIA is affected and
logging in again fixes it. The user's own Codex is not affected.

### Usage in two ledgers; work goes on when one supplier's plan is used up

- Each call records the program it used (`calls[].program`). Codex calls also record their token counts.
- `status` and the summary give the number of calls, the time and the tokens per program. Codex calls show no
  dollars.
- When a call fails and its output says the plan usage is used up:
  - the Kernel records that this supplier is used up (`kernel/state/programs.json`, try again after 1 hour, event
    `program_exhausted`);
  - this Run stops as "limit reached", with its workspace kept, and can be resumed;
  - Runs started after that first switch any role assigned to this supplier to the other one (stated in the
    `programs_assigned` event).
- A Run that has already started keeps its original pair when it is resumed: a session cannot move to the other
  supplier.

## Considered Options

- **A separate Codex version of SIA**: two copies, each managing its own versions, would fight each other. The
  decision maker rejected it.
- **Turn off the Kernel's sandbox and rely on Codex's own**: #95 forbids this outright, and Codex's sandbox covers
  only the commands it runs, not its own reads, writes and network.
- **Allow the preferences service with no domain limit**: this would reopen the hole #24 closed (being able to
  change any app's preferences). Not adopted.
- **Read-only use of the user's own ~/.codex/auth.json**: see above; a refresh breaks the login. Not adopted.
- **Install the skills in Codex's skill directory (`$CODEX_HOME/skills`)**: Codex would list them in its context.
  But the launch form is different, and the instance could add skills to that directory and so affect the same
  session. Instead it is "read the skill file and follow it", and the skill files are only in the Kernel's
  read-only copy.

## Consequences

- Telling that the plan is used up depends on the wording in the output (`usage limit` and so on). If either
  supplier changes the wording, it is not recognised and is handled as an ordinary error (the Run fails; it is
  never taken as a success). Once #38 is done, this should use the plan usage reading instead.
- Codex calls have no dollar limit. They are held only by each Run's time limit and the per-call timeout, until
  #38 sets limits by plan usage.
- When a Codex session is resumed, the Kernel keeps this session's record file (the file under `sessions/` whose
  name has the session id) and Codex's state database (`state*.sqlite*`), and clears the rest as before.
- The real acceptance test (one standard self-change task for each of the two cross pairings) is recorded in
  `docs/research/codex-measurements.md`.

## Addendum (2026-12-13): one outcome, one call path

Owner's decision: everything specific to a supplier program (Claude Code, Codex, OpenCode) sits behind one narrow
interface, and the Kernel does not care who does the work. `kernel/supply.py` holds the table of programs; this
addendum is the call itself.

- **The adapter reads the call.** `Adapter.outcome(inst, stdout, exit_code)` returns an `agents.CallOutcome` with
  everything the Kernel needs in its own terms: the result, cost and session as before, plus the plan reading after
  the call (`reading`), the tokens, the model, and `stop`, what stopped a failed call that was not the work's fault.
  Where each supplier prints these, and the words that mean "quota used up" or "login failed", stay in
  `kernel/agents.py` and `kernel/plan_usage.py`.
- **A stop is one of three kinds**, each carrying only what it can have: `Quota(until)` (the plan quota, or the
  gateway's daily cap or its upstream's refusal; `until` is when to try again, if said), `Login()`, `Cap()` (the
  gateway's cap for the call or the Run: waiting does not help). A call that went through has no stop: the outcome
  refuses to be built with both.
- **One call path.** `calls.call(k, a, adapter, inst, prompt, ...)` is how every caller runs an agent: it starts the
  program in the sandbox, reads the outcome through the adapter, folds in the model gateway's count and stop, saves
  the plan reading, and returns `(ending, outcome)`. The ending is `quota` or `login` exactly when the outcome has
  that stop.
- **A stop comes from the program, and only when the program ended the call.** It is read from the program's own
  error report (`CallOutcome.error`: Claude Code's error result, a Codex or OpenCode error event) and its plan
  reading, never from the agent's words: an answer that mentions a quota stops nothing. The gateway's stop counts
  when it ended the call or the program failed by itself. A Kernel ending (stopped, time limit, timeout) always
  stands and is never turned into a pause: before, a quota the program reported on its way out won over it, and a
  Codex call with no error event was read from the agent's last message.
- **A plan reading is bounded, not trusted.** Codex's is read from its session files under its `CODEX_HOME`, which
  the agent in the sandbox can write. Every reset time in a reading is cut to at most `LONGEST_WAIT_SECONDS` from
  now (seven days, the longest real plan window, and an hour) before it becomes a `Quota`'s `until` or is saved in
  `plan.json`; one place, where the adapter's outcome takes the reading (`agents._said`, `plan_usage.bounded`). The
  gateway's own wait was already bounded at a day (ADR-0035).
- **Every caller goes through it**: `calls.call_agent` (the implementer and the reviewer), `calls.run_triage`, the
  core reviewer (`kernel_flow._ask_reviewer`) and a keeper round (`keeper._round`). No caller reads a program's
  output itself. `Adapter.parse` and `agents.call_tokens` are gone. A call the adapter refuses to start raises
  `calls.NotStarted`; a gateway that cannot be set up raises a plain `ConfigError`. Each caller treats them as before:
  the core reviewer counts a refused prompt as a call with no answer and lets a gateway error go up.
- **What a stop does** is in `step`: `hold` gives the program no new work while the stop lasts (`gates.mark_exhausted`
  until `until`, else 15 minutes; `login_check.mark_broken`; nothing for `Cap`; any other kind is refused);
  `supplier_pause` is how a Run pauses (`Cap`: limit
  reached; `Quota`: plan pause; `Login`: login pause). A Run's step pauses on it as before. When the core reviewer's
  quota or login stops its call, the Run now parks the same way and no review is recorded, so the tree is not refused
  (before, the call counted as a malformed answer and the tree was refused for good). When it stops a keeper round,
  the round ends as `paused`: no Order is judged or handed to a person, and no round starts while the plan is used up
  or the login is broken.
- **The model gateway is handed in, not found.** `agents.gateway(kernel_dir, run, config)` gives the gateway an
  OpenCode call goes through (from the `opencode` settings in force, as before) when its launch says it relays
  (`Launch.relay`; until the addendum below, `Adapter.relay`); `calls.call` passes it to
  `sandbox_run.run` and reads its count and its stop itself. `sandbox_run` no longer looks for the gateway's boot
  script in the command line, and the Kernel handle no longer carries the last call's gateway (`k.gateway`).

## Addendum (2026-12-13): saving a refreshed login back follows no link

Saving a refreshed login back runs in the Kernel, outside the sandbox, on a home the instance has written. Before this
addendum it resolved names as it went, so an instance that arranged its home suitably could make the Kernel copy a file
from outside its home into `codex-login/` and delete the original. Now (`launcher.adopt_codex_login`):

- From the state directory's parent (the Kernel's own) down to `.codex`, each directory is opened relative to the one
  before and refused if it is a link (`O_NOFOLLOW`). `auth.json` must be a regular file with no other name (no hard
  link), at most `LOGIN_MAX_BYTES`, and is opened without following a link or waiting on a pipe.
- Reading it, deleting it and putting the link back go through the descriptor of that directory, so a name swapped after
  the check still only touches the instance's own directory.
- On anything else nothing is saved and nothing is deleted; the call records `codex_login_refused` with the reason. A
  `.codex/auth.json` that is still a link (the normal case) is left alone, wherever it points.

What an instance can and cannot do to the stored login (`codex-login/`):

- It can read `auth.json`, `auth.json.lock` and `auth.lock`, rewrite them with any bytes, delete them, or put a link,
  a pipe or an empty directory in their place: the sandbox rule is on those three names, and Codex must be able to
  write a refresh back. So it can log SIA's Codex out, or leave a login of its choosing for the next Codex call. The
  Kernel never interprets the content; it only moves bytes.
- It cannot write any other name in `codex-login/`, reach the person's own `~/.codex`, or make the Kernel copy, read
  or delete anything outside its own home. Whatever it leaves in place of a regular file under those three names is
  removed (the name only, nothing it points to) after every Codex call that saves back, and whenever the Kernel checks
  whether the login is there (`agents.codex_logged_in`, before the login check runs `codex login status` outside the
  sandbox or the person is asked to log in again); such a login never counts as present.

## Addendum (2026-12-13): each launch is data

The second half of the owner's decision above: what a supplier's program needs to start sits behind the adapter too,
and the Kernel only runs it.

- **The adapter describes the start.** `Adapter.launch(inst, prompt, budget, resume)` returns a `launcher.Launch`:
  the command line, variables added to the base environment, the sandbox grants it needs, the secret it needs, whether
  it relays its model calls, files the Kernel writes into the fresh home, and on a resumed session that session's files
  to keep. `Adapter.argv` and `Adapter.relay` are gone. Command lines and model choice (`claude_argv`, `codex_argv`,
  `MODELS`, `CODEX_MODELS`, `models` config) moved from `kernel/launcher.py` into `kernel/agents.py`.
- **Grants and secrets are names from closed tables in `kernel/launcher.py`.** `GRANTS` (`codex-preferences`:
  the preferences service with reads limited to Codex's own and the global domain, every write denied;
  `security-server`) and `SECRETS` (`claude-token`: the Kernel's stored Claude login, written into a pipe;
  `codex-login`: SIA's own Codex login files linked into `CODEX_HOME`, readable and writable). Each entry says why it
  exists and what it risks; the launcher writes every rule from the entry's fields. An adapter can only pick names,
  never write profile text. The adapters are Kernel code, so these checks guard against a mistake in one, not against
  an instance: a name not in the tables, or a file or kept session file that is not a plain path under the home, is
  refused when the Launch is built; a variable not in `launcher.LAUNCH_ENV` for the program's family (compared exactly;
  today only Codex's `CODEX_HOME`), a secret of another family (`Secret.family`: `claude-token` is Claude Code's,
  `codex-login` is Codex's), or a file over one already there is refused when the instance is prepared or run. `.` and
  an empty path name the whole home and are refused in both.
- **Every write into an instance's state follows no link.** A resumed session keeps files an instance wrote, so
  `prepare_state` clears and writes the state directory through one pair of helpers (`launcher._at`, `launcher._put`):
  directories are opened one at a time from the run's directory without following a link, and a link where a
  directory is expected is refused; each file or link the Kernel writes there (`settings.json`, `.gitconfig`, the
  keychain link, a launch's files, the login links, the Python links) is made under a temporary name in its
  already-open directory and renamed over its name, so a link left at that name is replaced, never written through.
- **The Kernel keeps custody and the rest.** The base sandbox, the grant and secret tables and profile building, the
  token pipe (`launcher.handed_over`), the login directory (`Kernel.login_dir(program)`, `codex-login/` as before),
  saving back a refreshed login (`launcher.adopt_login`), the model gateway and its caps, stop, time limit, timeout and
  kill, the other-family rule, plugin digests and the keeper's read-only tool list (`launcher.TOOLS_BY_ROLE`). A process
  that is no agent program (the orchestrator, checks, an Order check, a self check, own commands) runs
  `launcher.PLAIN`: the base sandbox only.
- **One place prepares an agent's instance.** `calls.call` takes the launch, prepares the instance's state for it
  (`launcher.prepare_state(inst, protected, launch)`), runs it (`sandbox_run.run(k, a, inst, launch, ...)`), then
  saves back a refreshed login. Before, `adopt_codex_login` ran only for the implementer and the reviewer: a core
  reviewer or triage on Codex that refreshed its login into a file of its own lost it. `adopt_codex_login` became
  `launcher.adopt_login` (the same rules as in the addendum above, for any secret with a login file) and
  `codex_store_cleaned` became `launcher.store_cleaned`; the events are now `login_refreshed` and `login_refused`, with
  the program.
- **Proved byte-equal.** A dump of every launch (platform, program incl. fakes, role, keychain or token, fresh or
  resumed, the core reviewer, triage, and the processes that are no agent program: 196 combinations; the SBPL profile
  or bwrap arguments, the full environment, the argv, what goes into the token pipe, the model gateway, the state left
  behind) is the same before and after, except: the refresh event's name; a Codex core reviewer's or triage's
  refreshed login is now saved back; and a resumed session keeps only its own program's session files (before, a
  Codex or OpenCode instance also kept Claude Code session files it had written itself).
- **Still in the base for every instance** (moving them would change what non-Claude instances see): read access to
  the Claude Code binary, `CLAUDE_CODE_TMPDIR` and two other Claude Code variables in the macOS environment, and an
  empty `.claude/settings.json` in every fake home.

## Addendum (2026-12-13): one answer to whether a program can start

The last part of the owner's decision above: where the Kernel named a supplier to decide whether work can start, or
what a seat needs, it now asks the supply interface.

- **Facts on the Program entry** (`kernel/supply.py`): `linux`, it runs on Linux today (`launcher.LINUX_PROGRAMS` is
  gone); `fake`, a test program that holds no login and loads no plugin copy (`project_flow.FAKE_PROGRAMS` is gone);
  `limits_tools`, its command line limits an instance to a list of tools, which the keeper needs (was "the Claude
  family"); `settings`, the top-level section of the Kernel config its adapter reads (OpenCode's `opencode`, which
  `limits.agent_of` bundles into the agent settings through `supply.SETTINGS`).
- **One answer from every adapter.** `agents.Unready(why, fix, until)`: what stops the program, what a person does
  about it, and until when it lasts when it ends by itself. `Adapter.unready(k)`: can it start on this machine now,
  read without starting it (Codex: SIA's own login is stored, else the command to log in; OpenCode: its program is
  there and the sandbox sees it, its key is where the sandbox does not read; Claude Code and the fakes: nothing to
  read). `Adapter.capped(k, run)`: may this Run start one more call of it (OpenCode: the gateway's daily cap, until the
  next midnight, or the Run's, until a person raises it; the others: none).
- **The Kernel asks and words what it does from the answer.** `config.startable` verifies the plugin copies when any
  program is not a fake, then asks each program in name order and refuses with "SIA 没有启动：why。fix" ("SIA did
  not start: why. fix"). The core review asks the other family the same question before it starts (was: Codex's
  stored login only). `gates.plan_gate` returns the answer with the program's family; `step` waits for `until`, or
  pauses at a limit with `fix` naming the cap to raise (it no longer looks for "opencode.limits" in the text). The
  Kernel's own holds (a used-up quota, a failure streak, a broken login) stay in `gates` and `login_check`.
- **What stays in `login_check`** (a supplier module, in WAY_BACK and the credentials class, so a Run cannot change
  it): the live check of each program's login (a small Claude Code call in the sandbox, `codex login status` outside
  it, the fakes' simulated failure) and the remedy for each family. Its Claude Code call now takes Claude Code's launch
  (`agents.claude_launch`) and gets the stored token from `launcher.handed_over`, like every other start; its own copy
  of the token pipe is gone. Whether instances read the keychain is one rule, `launcher.reads_keychain(kernel_dir)`,
  for the Kernel handle and own commands alike, with what a person does about it next to it (`launcher.KEYCHAIN_OFF`,
  which a project's work quotes when it refuses to run on the keychain).
- **Old call records** (`records`, `query`): a call recorded without its program counts as Claude Code's, and an older
  Codex call carries only its usage; both are read through `plan_usage.call_program` and `plan_usage.call_tokens`.
- **What still names a supplier outside the supplier modules** is listed in `tests/test_boundaries.py`
  (`SUPPLIER_LEAKS`, 40 lines before this addendum, 15 after), each file with why it stays: the `sia claude-login`
  command, file and test names, and one example in a sentence a person reads.
- **Checked with a dump** of every answer, before and after (3263 combinations: `config.startable` over platform,
  team, Codex login, plugin copies, OpenCode set-up and GitHub; the login check with the sandbox profile, environment
  and handed-over token it starts with; the gate before each call through `step`; the core review's check; the keeper;
  the keychain rule; old call records; `agent_of`). Everything is byte-equal except:
  - the Codex refusal reads "SIA 没有启动：SIA 专用的 Codex 登录还没有做。…" ("SIA did not start: SIA's own Codex
    login has not been set up yet. ...") (was "SIA 没有开始：内核配置里用到了 Codex，但 …" ("SIA has not started:
    the Kernel config uses Codex, but ...")), and the core review says "但它现在起不来：SIA 专用的 Codex 登录还没有做"
    ("but it cannot start now: SIA's own Codex login has not been set up") (was "但它没有登录" ("but it is not
    logged in"));
  - when two start checks fail at once, the plugin copies are reported before a program's own set-up, and Codex before
    OpenCode (was: OpenCode, plugin copies, Codex);
  - the core review also parks on an OpenCode whose set-up is wrong (in the dump only on macOS, a team
    `config.startable` refuses first);
  - the login check of Claude Code on Linux without a stored login no longer raises for want of the token (Claude Code
    on Linux is refused by `config.startable` before any login check).
