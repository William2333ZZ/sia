# ADR-0017：Codex 作为第二种智能体程序，接在同一个适配接口后面

状态：已采用（任务单 #95，2026-12-09）

## 背景

决定方定的组织方式（#95）：
- 一个 SIA、一个队列，两种智能体程序。
- 一次尝试里动手方和把关方默认来自不同的程序：一家写，另一家审。
- 两家的用量分开记，不报美元。
- 隔离不放松。

## 决定

### 接在哪里

`kernel/agents.py` 里加 `CodexAdapter`，和 `ClaudeCodeAdapter` 并列，都满足同一个 `Adapter` 接口（`argv` / `parse`）。其余（工位、队列、审查、检查、换版本）全部共用。

- 按工位配程序：内核配置 `agent.slots` 写每个工位的一对程序，例如：
  ```json
  "agent": {"slots": [{"implementer": "claude-code", "reviewer": "codex"},
                      {"implementer": "codex", "reviewer": "claude-code"}]}
  ```
  - 工位比并行数少时循环使用。
  - 旧写法 `{"adapter": "claude-code"}` 照旧：所有工位、所有角色都用它。
- 一次尝试第一次调用智能体前，内核给它定工位和这一对程序，记在尝试状态的 `slot` 和 `programs` 里（事件 `programs_assigned`）。续做、防砖化检查都用同一对。
- 编排协议不变。Codex 实例收到的提示和 Claude 实例的同一份，适配里只转换两处只对 Claude Code 成立的写法：
  - 开头的斜杠命令 `/mattpocock-skills:<技能>`，换成"先完整读一遍这个技能的 SKILL.md，照它做"。技能文件用内核持有的同一份副本，只读。
  - 新会话开头加一段内核说明：提到 Agent 工具、子智能体时，Codex 没有这个工具，自己依次做完。
  - `sia/workflow.py` 归 SIA，不改它。
- 模型写死在 `kernel/agents.py`（原在 `kernel/launcher.py`，见文末 2026-12-13 第二则补记）：动手方 `gpt-6.2-sol`（套餐说明里的 "go-to model for coding"），把关方 `gpt-6.2-astra`（"most capable model for complex coding"）。和 Claude 一侧的 sonnet / opus 对应。

### 启动参数（写死在 `agents.codex_argv`）

```
codex exec --json --skip-git-repo-check --ignore-user-config --ignore-rules
           -s danger-full-access -c approval_policy="never" -m <模型> -C <写区域> [resume <会话>] <提示>
```

- 启动的是 Codex 本体 `/Applications/ChatGPT.app/Contents/Resources/codex-cli/CodexCLI.app/Contents/MacOS/codex`。`codex-cli/bin/codex` 只是转过去的 shell 脚本。
- 读结果：`--json` 的事件流。
  - `thread.started` 给会话号，续做用 `exec … resume <会话号> <回答>`。
  - 最后一条 `agent_message` 是回答，`turn.completed` 带用量（词元数）。
  - `turn.failed` 或 `error` 表示失败。
- 超时、时长上限、叫停仍由内核管，和 Claude 实例同一段代码。
- Codex 没有单次预算参数，也不按美元计：它的调用花费记 0，报告里只写调用次数、用时和词元数。用量按套餐额度的统一口径见 #38。

### 两层沙箱怎么叠

Codex 自带的沙箱在 macOS 上也是 `sandbox-exec`。macOS 不许已经在沙箱里的进程再套一层：实测在内核沙箱里运行 `sandbox-exec` 或 `codex sandbox macos` 都报 `sandbox_apply: Operation not permitted`。开着 Codex 自带的沙箱，它运行的每条命令都会失败。

所以 Codex 自带的沙箱关掉（`-s danger-full-access`），内核的沙箱照旧整个罩住 Codex 和它拉起的一切。
- 这一项不放宽内核的任何规则：读写范围、网络、信号、系统服务仍由内核的规则决定。
- Codex 自带沙箱原本要挡的，内核的沙箱都已经挡住。
- `tests/test_codex.py` 的 `CodexSandbox` 钉住了"嵌套不行"这一事实。

### Codex 实例比 Claude 实例多的规则（只加在 Codex 实例上）

1. **偏好设置服务，按域收紧。**
   - Codex 启动时要经系统的偏好设置服务读自己的托管设置（`com.openai.codex`）。读不到就拒绝启动："Failed to synchronize managed preferences"，实测只放行 `cfprefsd.daemon` 也不行。
   - 内核放行 `com.apple.cfprefsd.agent` / `cfprefsd.daemon` 两个服务，同时：
     - `(deny user-preference-write)`：什么偏好都写不了；
     - `(deny user-preference-read)`，只放回 `com.openai.codex` 和全局域。
   - 实测：沙箱里 `defaults read com.apple.dock`、`com.apple.finder` 都读不到，`defaults write` 写不进去，沙箱外也没有被写入。
   - 风险：能读全局域（语言、地区等一般设置）和 Codex 自己的设置。
   - #24 记过"系统服务默认允许时，实例能经偏好设置服务在沙箱外写文件"。这里没有退回那种情况：写一律拒绝，读只限两个域。
2. **登录。** 见下一节。

Claude 实例的沙箱规则一字不变。

### 登录：SIA 专用的一份，不碰用户自己的 ~/.codex

实例的 `CODEX_HOME` 是它自己状态目录里的 `.codex`：
- 每次新建，里面是内核写的空 `config.toml`；
- 加上 `--ignore-user-config` / `--ignore-rules`。

所以实例读不到用户的 Codex 配置、会话、MCP 设置，自己写进去的设置下次也不生效。

登录用 SIA 专用的一份，在 SIA 主目录下的 `codex-login/`，不在内核存储里。
- 实例 `CODEX_HOME` 里的 `auth.json`、`auth.json.lock`、`auth.lock` 是指向那里的链接。
- 沙箱只放行这三个文件可读写，`codex-login/` 下的其他文件写不了。
- 几个工位共用一份登录，Codex 刷新登录时靠它自己的锁文件互相让开。
- Codex 如果把刷新后的登录写成了自己的新文件（而不是写进链接），内核在调用结束后把它存回 `codex-login/`（事件 `login_refreshed`，原名 `codex_login_refreshed`）。内核只搬文件，不读内容。这一步在沙箱外做，所以不跟着任何链接走，见文末 2026-12-13 补记。
- 内核配置里用到 Codex、专用登录还没做时，内核用大白话拒绝开始，并给出登录命令：
  ```
  CODEX_HOME=<SIA 主目录>/codex-login /Applications/ChatGPT.app/Contents/Resources/codex-cli/CodexCLI.app/Contents/MacOS/codex login
  ```

为什么不直接只读用户自己的 `~/.codex/auth.json`：
- Codex 刷新登录时服务器会作废旧的刷新令牌。新令牌写不回去，这份登录就失效了。
- 用户自己用的 Codex 和 SIA 的几个工位共用一份时，任何一边写不回去或抢着刷新，另一边就被登出。
- #95 实测时用户自己的登录已经被服务器判为"刷新令牌已作废"。是不是那几次只读试跑引起的，查不清。
- 专用一份的代价：同一个 ChatGPT 账号多一份登录。

#### 这次登录失效的经过和教训（2026-12-09）

经过：
1. 摸 Codex 能不能在内核沙箱里跑时，做过几次试跑：实例的 `CODEX_HOME` 里放了指向用户 `~/.codex/auth.json` 的链接，沙箱只许读、不许写。
2. 之后再用用户自己的登录跑 Codex，沙箱内外都报"刷新令牌已作废"（401 token_revoked）。`~/.codex/auth.json` 的修改时间没有变。
3. 最可能的原因：某次试跑时访问令牌到期，Codex 去刷新。服务器发了新的刷新令牌、同时作废旧的，但新令牌写不回只读的文件，手里只剩已作废的旧令牌。也可能在试跑前就已被作废，查不清。
4. 结果：用户重新做了一次登录（SIA 专用的那份）。

教训：
- 登录文件不能只读挂给会自己刷新令牌的程序。要么让它能写回，要么完全不给。
- 不和用户自己正在用的登录共用一份。
- 摸底试跑也照这两条做：只读挂载看起来更安全，实际会把登录弄坏。

正式主目录的专用登录在 `/Users/hhdz/SIA/sia-home/codex-login`。

风险：实例能读到这份专用登录（和 Claude 实例能经钥匙串读到 Claude Code 登录同理，ADR-0010 已接受），也能改坏或删掉它。坏了只影响 SIA，重新登录即可，用户自己的 Codex 不受影响。

### 用量分两本账；一家额度用完时不停工

- 每次调用记下它用的程序（`calls[].program`）。Codex 的调用另记词元数。
- `status` 和摘要里按程序分开写调用次数、用时、词元数。Codex 的调用不写美元。
- 调用失败、输出里是"额度用完"的说法时：
  - 记下这一家用完了（`kernel/state/programs.json`，1 小时后再试，事件 `program_exhausted`）；
  - 这次尝试按"到了上限"停下，现场保留，可以续做；
  - 之后新开的尝试，凡是配到这一家的角色先改用另一家（`programs_assigned` 事件里写明）。
- 已经开始的尝试续做时仍用原来那一对：会话接不到另一家去。

## Considered Options

- **另起一个 Codex 版 SIA**：两套各管各的版本会互相打架，决定方否了。
- **关掉内核的沙箱、靠 Codex 自带的沙箱**：#95 明确不许，而且 Codex 的沙箱只管它运行的命令，管不到它本身的读写和网络。
- **放行偏好设置服务不加域限制**：等于退回 #24 堵上的口子（能改任何应用的偏好）。不采用。
- **只读用户自己的 ~/.codex/auth.json**：见上，刷新时会把登录弄失效。不采用。
- **把技能装进 Codex 的技能目录（`$CODEX_HOME/skills`）**：Codex 会把它们列进上下文。但启动写法不同，而且实例能往那个目录里添技能，影响同一会话。改用"读技能文件照做"，技能文件只在内核的只读副本里。

## 后果

- 额度用完的识别靠输出里的说法（`usage limit` 等）。两家改了说法就认不出来，会按普通报错处理（这次尝试失败，不会被当成成功）。#38 做完后应改用额度读数。
- Codex 的调用不受美元上限约束，只受每次尝试的时长上限和单次超时约束，直到 #38 按套餐用量设上限。
- 续 Codex 会话时，内核保留这个会话的记录文件（`sessions/` 下文件名带会话号的）和 Codex 的状态库（`state*.sqlite*`），其余照样清掉。
- 真实验收（两种交叉搭配各做一次标准小自改题）记在 `docs/research/codex-measurements.md`。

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
  program is not a fake, then asks each program in name order and refuses with "SIA 没有启动：why。fix". The core review
  asks the other family the same question before it starts (was: Codex's stored login only). `gates.plan_gate` returns
  the answer with the program's family; `step` waits for `until`, or pauses at a limit with `fix` naming the cap to
  raise (it no longer looks for "opencode.limits" in the text). The Kernel's own holds (a used-up quota, a failure
  streak, a broken login) stay in `gates` and `login_check`.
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
  - the Codex refusal reads "SIA 没有启动：SIA 专用的 Codex 登录还没有做。…" (was "SIA 没有开始：内核配置里用到了 Codex，
    但 …"), and the core review says "但它现在起不来：SIA 专用的 Codex 登录还没有做" (was "但它没有登录");
  - when two start checks fail at once, the plugin copies are reported before a program's own set-up, and Codex before
    OpenCode (was: OpenCode, plugin copies, Codex);
  - the core review also parks on an OpenCode whose set-up is wrong (in the dump only on macOS, a team
    `config.startable` refuses first);
  - the login check of Claude Code on Linux without a stored login no longer raises for want of the token (Claude Code
    on Linux is refused by `config.startable` before any login check).
