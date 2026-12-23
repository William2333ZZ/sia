# SIA

English · [Chinese](README.zh-CN.md)

**SIA takes a written request to a tested, merged change: one coding agent builds it, a second one reviews it, and SIA
runs your tests itself before it merges.**

It runs on your own Mac, there is nothing to host, and nothing starts before you approve it.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/demo-dark.webp">
  <img src="docs/assets/demo-light.webp" width="760" alt="SIA's page after one request, Add a --version flag. You: Order, approved. An agent: Implement, done in 3 seconds. Another agent: Review, passed in 3 seconds. SIA's Kernel: Check, passed in 1 second, then Deliver, done. Beside it, nothing waits for you.">
</picture>

<sub>Part of SIA's page after the demo below. The demo's two agents are scripted. The sandboxes, the test run and the merge are
real.</sub>

## Try it

```bash
git clone https://github.com/William2333ZZ/sia.git
cd sia
bin/sia demo
```

You need no account, no Docker and no model. It takes about 10 seconds, on a Mac with `git` and
[Python 3.10 or newer](#what-you-need).

The demo makes a small sample project in a new temporary folder and asks you to approve one request. You then see each
step pass, the merged change, and the command that removes it all. If you have [Node.js](https://nodejs.org) 22 or newer,
it offers to open the page above in your browser. That page is
[SIA console](https://github.com/William2333ZZ/sia-console). SIA downloads it from GitHub the first time and runs it on
this computer only.

## How it works

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/line-dark.webp">
  <img src="docs/assets/line-light.webp" width="1110" alt="The default Line in five steps. You write an Order and approve it. An agent implements it in a sandbox, on a copy of the project. Another agent reviews the finished change and cannot edit it. SIA's Kernel runs the project's own check on exactly what will be merged. SIA's Kernel delivers. A failed review or a failed check goes back to Implement.">
</picture>

<sub>The steps as SIA's page draws them, here for the demo's project.</sub>

An **Order** is one written request. Approving it locks its text, so the agents work on what you read. The **Kernel** is
the part of SIA that runs the agents, the checks and the merge, and no agent can write it. One pass through these steps
is a **Run**. The agent that makes the change is the implementer, and the agent that judges it is the reviewer.

- An agent that needs a decision from you asks. `sia inbox` shows the question, and the Run waits for your answer.
- Work that fails the review or the check goes back to the implementer. If it has gone back twice and fails again, the
  Run ends as failed, and nothing is delivered.
- For a project on GitHub, the last step opens a pull request and leaves the merge to you.
- A project can have steps of its own, such as a plan before the build. See
  [Build a Line for your project](docs/build-your-own-line.md).

## What makes SIA different

You can check each of these in the code.

- **Your tests decide.** The Kernel runs your test command itself, on exactly the files the reviewer
  passed. The command is in the Kernel's settings, so no agent and no Order can change it or leave it out
  ([ADR-0025](docs/adr/README.md#adr-0025-runs-for-registered-projects)). The tests are files of your project, and an
  agent can edit those. [What the sandbox does not stop](SECURITY.md#what-it-does-not-stop) says what helps.

  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/back-dark.webp">
    <img src="docs/assets/back-light.webp" width="1110" alt="A Run on SIA's page: Order approved, Implement done in 2 visits, Review passed in 2 visits, Check passed in 2 visits, Deliver done. An arrow from Check back to Implement says: Sent back to Implement once.">
  </picture>

  <sub>A Run on a made-up project, with scripted agents. Both agents had passed the first change. The tests failed, so
  the Kernel sent it back.</sub>

- **No agent reviews its own work.** The reviewer runs in a sandbox of its own. It gets the finished change without the
  implementer's plan, notes or commit messages, and it cannot edit the change
  ([kernel/review_copy.py](kernel/review_copy.py)).
- **Agents do not push.** The login that `sia start` sets up for them cannot reach your GitHub account. The Kernel pushes,
  after its own checks ([SECURITY.md](SECURITY.md#what-the-sandbox-stops)).
- **It works on itself, and you can go back.** SIA's prompts and the order of its steps are code that Runs can change. The
  Kernel tests each new version of that code, has it make one small change to prove that it still can, and keeps every old
  one for `sia rollback <version>`. By 22 December 2026, Runs had merged
  [264 pull requests](https://github.com/William2333ZZ/sia/pulls?q=is%3Apr+is%3Amerged+base%3Asia-live) into SIA itself.
- **It can pick its own next work.** When its queue is empty, SIA can draft the next Orders toward the goal you wrote. This
  is off until you turn it on, and you approve each Order unless you also turn on automatic approval
  ([ADR-0024](docs/adr/README.md#adr-0024-sia-picks-its-own-work-when-idle)).
- **There is nothing to host.** SIA needs Python and one folder. It has no database, no web service and no packages to
  install ([tests/test_boundaries.py](tests/test_boundaries.py)).

## What you need

| To | You need |
|---|---|
| Run the demo | macOS, `git`, and Python 3.10 or newer from outside your home folder, such as [Homebrew](https://brew.sh)'s. The Python that comes with macOS is too old. |
| See it in your browser | Also Node.js 22 or newer |
| Work on your project | Also [Claude Code](https://claude.com/claude-code) and a Claude subscription, because Runs use your plan. The project is a git repository with a command that tests it. |
| Get pull requests on GitHub | Also `gh`, logged in. The repository must be private. |
| Run on Linux | Linux is [experimental](docs/operator-guide.md#linux): SIA has not run on a real Linux machine yet. |

## Use it on your project

In the same clone, name your project's folder:

```bash
bin/sia start ~/code/my-app
```

`sia start` asks one question at a time, and asks before it changes anything. It makes a folder for SIA, `~/sia-home`, opens
Claude's sign-in in your browser to make a login for the agents, and tries your test command once. SIA works on its own
copy and never writes in your folder. Answer `n` to stop, and it prints the command that goes on from there. The
[operator guide](docs/operator-guide.md#what-sia-start-does) lists each step.

Then write your first Order in a file, `order.md`, in the clone: what to change, where, and what counts as done. The agents
see only this text and the project. Still in the clone:

```bash
export SIA_HOME="$HOME/sia-home"
alias sia="python3 '$PWD/bin/sia'"
sia order add --project my-app --title "Add a --version flag" --body-file order.md
sia approve 1
sia serve --until-idle
git -C ~/code/my-app pull --no-rebase --no-edit "$SIA_HOME/kernel/state/projects/my-app/local.git" main
```

- The first two lines make `sia` a command in this terminal.
- `sia serve` does the work, and `sia status` says how it went. To watch it in your browser, type `bin/sia open` in a
  second terminal, in the clone.
- The last line brings the merged change from SIA's copy into your folder.
- To get a pull request instead, see [Orders on GitHub](docs/operator-guide.md#orders-on-github).

## Safety limits

- Every agent runs in a sandbox of the operating system. It cannot read your home folder, apart from a short list of
  paths, and it writes only in its own folders. On macOS it can reach the internet, so what an agent can read, it can
  also send. [SECURITY.md](SECURITY.md) says what the sandbox stops and what it does not.
- Each Run stops at the minutes and the spend cap that you set, each agent call at 30 minutes, and each agent program at
  80 calls per Run. After 5 failed Runs in a row, new work waits until you run `sia unpause`.
- Only you can loosen a limit: by editing `$SIA_HOME/kernel/config.json` yourself, or by approving a change to the
  Kernel. Agents cannot reach that file, and nothing in an Order, a Line package or SIA's own code can change it.
- On GitHub, SIA opens the pull request and stops. It merges by itself only if you set
  [`merge_projects`](docs/operator-guide.md#config).
- Off until you turn them on in that file: picking its own work, the keeper and triage agents, which can decide for you,
  and changes to the Kernel itself.
- `sia stop` stops every Run and keeps its work.

## Should you use SIA, LoopForge or a coding agent by itself?

**A coding agent by itself**, such as Claude Code, is the better tool when you want to talk, explore, and steer while it
works. It also runs in your editor, on Linux and on Windows. SIA does not replace it: SIA starts it, and adds what should
happen when you are not watching. You can build part of that yourself, with
[a reviewer agent](https://code.claude.com/docs/en/sub-agents), [hooks](https://code.claude.com/docs/en/hooks) and
[the sandbox for shell commands](https://code.claude.com/docs/en/sandboxing), which is off until you turn it on.

**[LoopForge](https://github.com/Tencent/LoopForge)** is the better tool when you are a team, when you want to draw your
own workflow with people approving in the middle, or when you run on Linux. It does much more than SIA, and far
more people follow it on GitHub.

**SIA** is for one person on a Mac who wants to hand over written requests and get back changes that a second agent and
the project's own tests have passed, with nothing to host.

| | LoopForge | SIA |
|---|---|---|
| To start | [Docker and Python 3][lf-start]. A script starts a database and a web service, and you create an account | `git` and Python. No service and no account |
| To try it without a model | [A workflow of a script and an approval][lf-demo] | A whole request, from approval to merge, with scripted agents |
| Agent programs | [Ten][lf-agents], from Claude Code and Codex to Kimi Code and Pi | Claude Code. With more settings, Codex, MiniMax Code or Cursor on a Mac, and OpenCode on Linux |
| Your own workflow | [A visual designer][lf-designer], with scripts, approvals and four built-in workflows to start from | JSON files that you write. No designer |
| Review by a second agent | [In the built-in workflows][lf-steps] | Always |
| Your tests | [An agent runs them][lf-steps] in the built-in workflows. You can add [a script step][lf-script] or [a command check][lf-check], which need no agent | The Kernel runs them, before every merge |
| Who pushes | An agent, [in a chat][lf-chat] and [in the built-in workflows][lf-steps] | The Kernel. Agents have no GitHub login |
| Your approval | [At any step][lf-gate] of a workflow | Before the work starts, and on GitHub at the pull request |
| Sandbox | [Docker containers][lf-sandbox], or a machine of your own | The operating system's own sandbox |
| People | [A team][lf-team], with accounts, projects and members | One person, one computer |
| Connects to | [GitHub, GitLab and other Git hosts][lf-git], and [chat in WeCom, Feishu and DingTalk][lf-chats] | GitHub issues and pull requests |
| Cost | [Reports of tokens and cost][lf-cost] | Caps for each Run, and how much of your plan is used. No reports |
| Getting better | When you turn it on, [rewrites the prompts and rules][lf-better] of its roles from past runs, tries them on part of the work, and can go back | Changes its own code and prompts as Orders, behind the same review and tests, and can go back |
| Runs on | [Linux and macOS][lf-start] | macOS. Linux is experimental |

<sub>Checked on 23 December 2026, against LoopForge 0.4.6 at commit
[`86bcbcd`](https://github.com/Tencent/LoopForge/tree/86bcbcd7cc033f259ff92d69694b8f1561e48445). Each link goes to the line
it is based on. Both are free, under the MIT license. If something here is wrong or out of date, please
[open an issue](https://github.com/William2333ZZ/sia/issues).</sub>

[lf-start]: https://github.com/Tencent/LoopForge/blob/86bcbcd7cc033f259ff92d69694b8f1561e48445/README.md?plain=1#L73-L93
[lf-demo]: https://github.com/Tencent/LoopForge/blob/86bcbcd7cc033f259ff92d69694b8f1561e48445/README.md?plain=1#L97-L103
[lf-agents]: https://github.com/Tencent/LoopForge/blob/86bcbcd7cc033f259ff92d69694b8f1561e48445/README.md?plain=1#L39
[lf-designer]: https://github.com/Tencent/LoopForge/blob/86bcbcd7cc033f259ff92d69694b8f1561e48445/README.md?plain=1#L185
[lf-steps]: https://github.com/Tencent/LoopForge/blob/86bcbcd7cc033f259ff92d69694b8f1561e48445/migrations/seed/001_public_catalog.sql#L7-L9
[lf-script]: https://github.com/Tencent/LoopForge/blob/86bcbcd7cc033f259ff92d69694b8f1561e48445/README.md?plain=1#L164
[lf-check]: https://github.com/Tencent/LoopForge/blob/86bcbcd7cc033f259ff92d69694b8f1561e48445/internal/domain/workflow.go#L10-L20
[lf-chat]: https://github.com/Tencent/LoopForge/blob/86bcbcd7cc033f259ff92d69694b8f1561e48445/docs/conversation-workspaces.md?plain=1#L7
[lf-gate]: https://github.com/Tencent/LoopForge/blob/86bcbcd7cc033f259ff92d69694b8f1561e48445/README.md?plain=1#L165
[lf-sandbox]: https://github.com/Tencent/LoopForge/blob/86bcbcd7cc033f259ff92d69694b8f1561e48445/README.md?plain=1#L69
[lf-team]: https://github.com/Tencent/LoopForge/blob/86bcbcd7cc033f259ff92d69694b8f1561e48445/README.md?plain=1#L192
[lf-git]: https://github.com/Tencent/LoopForge/blob/86bcbcd7cc033f259ff92d69694b8f1561e48445/README.md?plain=1#L95
[lf-chats]: https://github.com/Tencent/LoopForge/blob/86bcbcd7cc033f259ff92d69694b8f1561e48445/docs/deployment.md?plain=1#L273
[lf-cost]: https://github.com/Tencent/LoopForge/blob/86bcbcd7cc033f259ff92d69694b8f1561e48445/README.md?plain=1#L190
[lf-better]: https://github.com/Tencent/LoopForge/blob/86bcbcd7cc033f259ff92d69694b8f1561e48445/docs/rsi-workbench.md?plain=1#L3

## FAQ

**What does it cost?**
SIA is free. Runs use your Claude subscription, as Claude Code does. `sia status` shows how much of your plan is used.

**Can it break my project?**
SIA never writes in your folder. The change waits in SIA's copy until you pull it, or in a pull request until you merge it.

**Where does my code go?**
To the model service of your agents, as when you use Claude Code by itself. SIA has no server of its own.

**Which projects does it work with?**
Any with a command that tests it and exits 0 when all is well. The command runs on only the files that git holds, so it
cannot count on a `node_modules` folder or a virtual environment.
[More on the check command](docs/operator-guide.md#set-up-by-hand).

**Do I have to keep a terminal open?**
No. `sia service install` keeps SIA running after a crash or a restart. See
[Keep it running](docs/operator-guide.md#keep-it-running).

**How finished is it?**
It is young. The newest release is `v0.2.0`, and this page describes the code on `master`, which can be ahead of it. Some
messages, mostly from the part that SIA changes itself, are still in Chinese.

**How do I upgrade or remove it?**
See [Upgrade](docs/operator-guide.md#upgrade) and [Remove SIA](docs/operator-guide.md#remove-sia).

## Read next

| To | Read |
|---|---|
| Run SIA day to day: words, commands, settings, GitHub, upgrades | [docs/operator-guide.md](docs/operator-guide.md) |
| See what each release changed | [CHANGELOG.md](CHANGELOG.md) |
| Give a project its own steps | [docs/build-your-own-line.md](docs/build-your-own-line.md) |
| Know what the sandbox does and does not stop | [SECURITY.md](SECURITY.md) |
| See the decisions the Kernel holds | [docs/adr/README.md](docs/adr/README.md) |
| Change SIA's code, as a person or an agent | [docs/developer-guide.md](docs/developer-guide.md) and [CODING_STANDARDS.md](CODING_STANDARDS.md) |

## Credits and license

SIA follows ideas from Lauren Tan (poteto), above all her pstack skills: rules go into structure and checks before prose.
The Kernel loads pinned copies of pstack and of Matt Pocock's mattpocock-skills into every Claude Code agent. Both keep
their MIT licenses in `kernel/vendor/`. This project is not affiliated with or endorsed by either author.

MIT; see [LICENSE](LICENSE). Third-party code is listed in [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
