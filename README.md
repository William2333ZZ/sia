# SIA

English · [Chinese](README.zh-CN.md)

**SIA is a software factory on your own computer. A written request goes in, passes the stations of a Line, and comes out
as a change that is reviewed and tested. SIA runs your tests itself before anything is merged.**

SIA is young. It runs on a Mac or on Linux, with nothing to host, and nothing starts before you approve it. Linux is still [experimental](#what-you-need).

You choose what does the work: Cursor with almost any model service, Google's Antigravity
[with Gemini](#use-sia-with-gemini), or Claude Code with your Claude subscription.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/today-dark.webp">
  <img src="docs/assets/today-light.webp" width="1040" alt="The first view of SIA's page. It begins with: SIA runs well. 2 issues are in work, and 1 thing waits for you. Below that is the last hour of the Default Line. Each station has a row: Implement, Review, Check, Deliver and Finished. Bars show the Orders that passed there. On the same clock stand the tokens that SIA wrote, how busy the processor was and how much of that was SIA, and the memory in use. Beside all this a question waits for an answer.">
</picture>

<sub>SIA's own page, with a made-up project and made-up work.</sub>

An **Order** is your written request, and the **Line** is its way through the stations. The **Kernel** is the part of SIA
that runs the Line, the tests and the merge. Nothing that works at a station can write to it.

## Try it

```bash
(d=$(mktemp -d) && cd "$d" && curl -fsSL https://codeload.github.com/William2333ZZ/sia/tar.gz/master | tar xz && sh sia-*/install.sh)
```

This installs SIA for you alone, without `sudo`: a download of about 2 MB. The code goes into `~/.local/share/sia` and
the command `sia` into `~/.local/bin`. It overwrites nothing that it did not make, and it says what it did. Then open a
new terminal:

```bash
sia demo
```

You need no account, no Docker and no model, only `git` and [Python 3.10 or newer](#what-you-need). The demo takes less
than half a minute.

The demo makes a small sample project in a new temporary folder and asks you to approve one request. You then see it pass
each station, the merged change, and the command that removes it all. A script answers in place of a model there. The
sandboxes, the test run and the merge are real.

At its end the demo offers to open the page above in your browser. That page is
[SIA console](https://github.com/William2333ZZ/sia-console). SIA downloads it from GitHub the first time and runs it on
this computer only.

To read the code before you run it, clone it with `git clone --depth 1 https://github.com/William2333ZZ/sia.git`. In the
clone, `sh install.sh` installs that copy, and `bin/sia demo` works without installing anything.

## How it works

The upper half of the picture above shows a Line at work. Each row is a station, and a bar is the time that an Order spent
there. The lower half shows what the work used, in tokens and of the computer, on the same clock. Each station does one
thing. **Implement** makes the change, **Review** judges it, **Check** runs your tests, and **Deliver** merges the change or
opens a pull request. One pass over the Line is a **Run**.

Nobody works there under a name or a role, and you lead no staff. At Implement and Review a coding program does the work,
Cursor unless you choose another, each time in a sandbox. Check and Deliver are the Kernel's own, and nothing can skip
them.

- When you approve an Order, SIA locks its text, so the stations work from what you read.
- A station that needs a decision from you stands still and asks. `sia inbox` shows what is asked and why, and the Run
  waits for your answer.
- An Order goes back to Implement when Review or your tests say no, or when it clashes with newer work. Review can send it
  back at most twice in a row, and the Kernel at most twice in a Run. After that the Run ends as failed, and nothing is
  delivered. When Review's last look finds only single cases left, the change passes, and they become a follow-up Order.
- An Order that failed after Review had judged its change is tried once more by itself. If that fails too, it waits for you.
- For a project on GitHub, the last step opens a pull request and leaves the merge to you.
- A project can have a Line of its own, for example with a plan before the build. See
  [Build a Line for your project](docs/build-your-own-line.md).

## What makes SIA different

You can check each of these in the code.

- **Your tests decide.** The Kernel runs your test command itself before it delivers anything. The command is in the
  Kernel's settings, so no station and no Order can change it or leave it out
  ([ADR-0025](docs/adr/README.md#adr-0025-runs-for-registered-projects)). It runs on the files that Review passed.
  If your branch has moved since, the Kernel merges the newer work in, tests the result and delivers it without a second
  review. The tests are files of your project, and Implement can edit those.
  [What the sandbox does not stop](SECURITY.md#what-it-does-not-stop) says what helps.

  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/sent-back-dark.webp">
    <img src="docs/assets/sent-back-light.webp" width="460" alt="SIA's page shows the way of one Order through the Line. Implement: 22 min, then 7 min. Review: 8 min, then 6 min. Check: 1 min, then 1 min. It sent the Order back and passed it at the second try. Deliver: 6 s.">
  </picture>

  <sub>From the same made-up work. Review had passed the first change. The tests failed, so the Kernel sent it back.</sub>

- **Review judges what it did not make.** It runs in a sandbox of its own and cannot edit the change. In the default Line
  it gets the finished change without the plan, the notes or the commit messages of Implement
  ([kernel/review_copy.py](kernel/review_copy.py)). For a bug fix it also gets the output that Implement reports from
  before and after the fix, and runs that check again.
- **The AI does not push.** In a home that `sia start` sets up, the program that does the work holds no login that reaches
  your GitHub account. The Kernel pushes, after its own checks ([SECURITY.md](SECURITY.md#what-the-sandbox-stops)).
- **It works on itself, and you can go back.** SIA's prompts and the order of its steps are SIA's own part: code that
  Runs can change. The Kernel tests each new version of that part, has it make one small change to prove that it still
  can, and keeps every old one. `sia rollback <version>` brings an old version of SIA's own part back, and leaves your
  project alone. By 22 December 2026, Runs had merged
  [264 pull requests](https://github.com/William2333ZZ/sia/pulls?q=is%3Apr+is%3Amerged+base%3Asia-live) into it, on the
  branch `sia-live`. What you install starts from a version that SIA made this way.
- **It can pick its own next work, on itself.** When its queue is empty, SIA can draft Orders that make SIA better. At
  first it drafts only fixes for faults that its own records show, and you can give it a goal of your own. It does not
  look for work in your project. Picking is off until you turn it on: see
  [Let SIA pick its own work](docs/operator-guide.md#let-sia-pick-its-own-work). You approve each Order unless you also
  turn on automatic approval ([ADR-0024](docs/adr/README.md#adr-0024-sia-picks-its-own-work-when-idle)).
- **There is nothing to host.** SIA needs Python and one folder. It has no database and no packages to install
  ([tests/test_boundaries.py](tests/test_boundaries.py)). Its page is a small web server on this computer. It ends with
  the command that opened it, or, if you opened it with a click, after a day in which nobody used it.

## What you need

| To | You need |
|---|---|
| Run the demo, and see it in your browser | `git`, and Python 3.10 or newer. On a Mac it must be outside your home folder, such as [Homebrew](https://brew.sh)'s: the Python that comes with macOS is too old. SIA finds it, whichever `python3` your terminal starts. On Linux, also bubblewrap. |
| Work on your project | Also Cursor and a model service. Both are explained below. The project is a folder on this computer. If it is no git repository yet, SIA offers to make it one. A command that tests it is best: without tests, only Review looks at a change. Have 2 GB of disk space free. |
| Use Gemini instead | Google's [Antigravity](https://github.com/google-antigravity/antigravity-cli) for the command line, and a Gemini API key with billing. [Use SIA with Gemini](#use-sia-with-gemini) has the steps. |
| Use Claude Code instead | [Claude Code](https://claude.com/claude-code) and a Claude subscription, with `sia start --agent claude-code`. Other programs need more settings: Codex or MiniMax Code on a Mac, OpenCode on Linux. |
| Get pull requests on GitHub | Also [`gh`](https://cli.github.com), logged in. Then connect your repository with **Connect a Project…** on SIA's page, or with `sia project onboard <owner>/<repo>`. [A project on GitHub](docs/operator-guide.md#a-project-on-github) has the steps. For a public repository, SIA first asks whether everyone may read what it writes there. |
| Run on Linux | The same as on a Mac. Linux is [experimental](docs/operator-guide.md#linux). On 26 December 2026, on a real Ubuntu 22.04 server (x86_64), every test that can run there passed. A new home had gone there from `sia start` to a merged first Order with the real Cursor program and a scripted model. No model service that costs money was tried there. On a server, `sia open` says how to see the page in the browser on your own computer. Claude Code and Antigravity on Linux are experiments that you turn on yourself. |

**Cursor** does the work, with the pstack guide that SIA brings along. The program comes from x.ai and calls itself
grok. The Cursor program that cursor.com installs is another one, and SIA cannot use it. If you do not have the right one,
`sia start` shows the line that installs it. You need no Cursor account.

**A model service** runs AI models and lets your programs use them over the internet. Cursor thinks with one of its
models. Pick any service that takes requests in OpenAI's "chat completions" format; many call that "OpenAI-compatible".
It gives you three things: a web address for programs, called the base URL, the names of its models, and an API key, which
is a password for programs. Most charge by the token, which is a piece of a word. The key stays with the Kernel: Cursor
never sees it.

## Use it on your project

Put your project's folder in place of `~/code/my-app`:

```bash
sia start ~/code/my-app
```

`sia start` asks one question at a time, and asks before it changes anything. SIA starts from a git commit. If your folder
has none, it first says what a first one would hold and what stays out, such as `.env`, and makes it when you say yes. Then
it asks:

1. Where to make SIA's own folder, `~/sia-home` unless you name another, and how many minutes a Run may take.
2. The base URL of your model service and the API key, which does not show as you type. SIA then asks the service which
   models it has, and you choose one.
3. How many million tokens a Run may use, and how many a day. If you pay by the token, the limit for a day is what bounds
   your bill. SIA then asks the model for one word, and stores nothing until it answers.
4. Which command tests your project. SIA offers the one that it finds, and tries it once. While there are no tests yet, press Enter.

SIA works on its own copy, and your files change only when you say so. Answer `n` to stop, and it prints the command that goes on from
there. The [operator guide](docs/operator-guide.md#what-sia-start-does) lists each step.

At its end, `sia start` prints the commands for your first Order, with your own folder and numbers in them. Copy them
from there. This is what they do:

1. `sia order add` files the Order that you wrote in `order.md`: what to change, where, and what counts as done. The
   stations work from this text and the project alone.
2. `sia approve` approves it. Nothing runs before that. You can still
   [change your mind](docs/operator-guide.md#change-your-mind): `sia order drop` stops the work and closes the Order.
3. `sia serve --until-idle` does the work. `sia start` leaves this line out when you let it keep SIA running in the
   background: then SIA takes the Order by itself. `sia status` says how it went, and `sia changes` what it changed.
4. `sia project bring` brings the finished change from SIA's copy into your folder.

Each of them finds `~/sia-home` by itself, in every terminal. If you named another folder for SIA, `sia start` first prints
a line that tells the terminal where it is.

To keep SIA working, leave out `--until-idle`: `sia serve` stays up and takes each Order you approve.
`sia service start` has the system do that.

The last command it prints is for a second terminal. It opens SIA's page in your browser, where you can watch the Run,
answer its questions, and ask for the next thing and start it. Say in your own words what you want, and
**Let SIA Write It** makes a full issue of that, and you can change it before you send it. When you want a lot at once,
SIA writes the first step. Once that is done, its page has the next one ready to send. With **Connect a Project…** you
give SIA another project there, a folder or a repository on GitHub. If you let `sia start` put SIA among your apps, a
click on it opens the page without a terminal.
On a Mac, press ⌘ and Space, type SIA, and press Enter.
To get a pull request instead, see [A project on GitHub](docs/operator-guide.md#a-project-on-github).

## Use SIA with Gemini

Google's own coding program, Antigravity, can do the work in place of Cursor, with a Gemini model. SIA gives it the same guide
as Cursor, poteto's [pstack](#credits-and-license). You need no Antigravity account, only a key for Gemini.

1. Install Antigravity for the command line. Its command is `agy`.

   ```bash
   curl -fsSL https://antigravity.google/cli/install.sh | bash
   ```

2. Create a Gemini API key in [Google AI Studio](https://aistudio.google.com/apikey), and set up billing for it. Google then
   charges you for what SIA uses. A key without billing costs nothing, but Google allows it few requests a day, and one
   small Run can need more.
3. Have SIA work with it.

   ```bash
   sia start --agent antigravity
   ```

SIA asks for the key and for your limits. If your computer reaches Google only through an HTTP proxy, it asks for that too. It
offers up to three of the Gemini models that Google has for the key. Press Enter, and it takes the first one that answers, or
type the name of another. Antigravity never sees the key. SIA keeps it, and puts it into each request itself.

In a SIA that you use already, the command is the same. It tries Gemini first, and asks before Gemini takes over. Your
projects, Orders and limits stay as they are. To change back, run the command once more with the name of the program from
before, `cursor` or `claude-code`. A SIA that is older than this page needs an [upgrade](docs/operator-guide.md#upgrade) first.

This is new. On 30 December 2026, on a Mac, SIA took a first Order from approval to merge with the real Antigravity and a
script in place of Google's model. No Gemini model has done work in SIA yet. If you try it, please
[say how it went](https://github.com/William2333ZZ/sia/issues/new?template=how-it-went.yml).
On Linux, Antigravity is an experiment that you
[turn on yourself](docs/operator-guide.md#linux). The operator guide has
[more on Antigravity](docs/operator-guide.md#antigravity-as-the-worker).

## Safety limits

- The program that does the work runs in a sandbox of the operating system. It cannot read your home folder, apart from
  a short list of paths, and it writes only in its own folders. On macOS it can reach the internet, so what it can read,
  it can also send. [SECURITY.md](SECURITY.md) says what the sandbox stops and what it does not.
- Each Run stops at the minutes that you set, each call of a program at 30 minutes, and each program at 80 calls per
  Run. With Cursor or Antigravity, a Run also stops at the tokens that you set, and new work waits for tomorrow once the
  day's are used up. With Claude Code you set a spend cap instead, and one call can go past it before the Kernel stops
  it. After 5 failed Runs in a row, new work waits until you run `sia unpause`.
- Only you can loosen a limit: by editing `~/sia-home/kernel/config.json` yourself, or by approving a change to the
  Kernel. The sandbox keeps that file out of reach, and nothing in an Order, a Line package or SIA's own code can change it.
- SIA's page opens only with the link that `sia open` prints. The link is new at each start, and SIA keeps it from the
  AI at work. An AI program that you let use your own browser can start work there as you.
- On GitHub, SIA opens the pull request and stops. It merges by itself only if you set
  [`merge_projects`](docs/operator-guide.md#config).
- Off until you turn them on in that file: picking its own work, deciding small matters for you (the keeper and triage), and
  changes to the Kernel itself.
- `sia stop` stops every Run and keeps its work. `sia order hold` does that for one Order, and with `sia pause` SIA
  finishes what is in work and starts nothing new.

## Should you use SIA, LoopForge or a coding agent by itself?

**A coding agent by itself**, such as Cursor or Claude Code, is the better tool when you want to talk, explore, and steer
while it works. It also runs in your editor, on Linux and on Windows. SIA does not replace it: SIA starts it, and adds
what should happen when you are not watching. In Claude Code you can build part of that yourself, with
[a reviewer agent](https://code.claude.com/docs/en/sub-agents), [hooks](https://code.claude.com/docs/en/hooks) and
[the sandbox for shell commands](https://code.claude.com/docs/en/sandboxing), which is off until you turn it on.

**[LoopForge](https://github.com/Tencent/LoopForge)** is the better tool when you are a team, when you want to draw your
own workflow with people approving in the middle, when you want to steer or take over work that is running, when work
should start on a schedule, or when you need Linux for more than an experiment. It does much more than SIA, and far more
people follow it on GitHub.

**SIA** is for one person who wants to hand over written requests and get back changes that have passed a review and the
project's own tests, with nothing to host.

| | LoopForge | SIA |
|---|---|---|
| To start | [Docker and Python 3][lf-start]. A script starts a database and a web service, and you create an account | `git` and Python, and one line that installs SIA. No server to run, and no account |
| To try it without a model | [A workflow of a script and an approval][lf-demo] | A whole request, from approval to merge, with a change and a review from a script |
| Programs that can do the work | [Ten][lf-agents], from Claude Code and Codex to Kimi Code and Pi | Cursor, Claude Code or Antigravity. With more settings, Codex or MiniMax Code on a Mac, and OpenCode on Linux |
| Your own workflow | [A visual designer][lf-designer], with scripts, approvals and four built-in workflows to start from | JSON files that you write. No designer |
| A separate review | [In all four built-in workflows][lf-review], and where you add one | Always, before it delivers a change |
| Your tests | [An agent runs them][lf-steps] in the three built-in coding workflows. You can add [a script step][lf-script] or [a command check][lf-check], which need no agent | The Kernel runs them, before it delivers |
| Who pushes | An agent. [In a chat][lf-chat], it does so after you allow it, which is [the default][lf-ask]. In the three built-in coding workflows, [after a person accepts the work][lf-steps] | The Kernel. The program that does the work has no GitHub login |
| Your approval | [At any step][lf-gate] of a workflow | Before the work starts, and on GitHub at the pull request |
| While it works | [Steer it, pause it, take it over, or rerun it from any step][lf-steer] | Answer a question, stop one Run or all of them and resume later, or drop the Order. No steering, and no rerun from a step |
| On a schedule | [Recurring tasks][lf-schedule] | No |
| Sandbox | [Docker containers][lf-sandbox], or the operating system's sandbox [on a machine of your own][lf-native] | The operating system's own sandbox |
| People | [A team][lf-team], with accounts, projects and members | One person, one computer |
| Connects to | [GitHub, GitLab and other Git hosts][lf-git], and [chat in WeCom, Feishu and DingTalk][lf-chats] | GitHub issues and pull requests |
| Cost | [Reports of tokens and cost][lf-cost] | Limits on the tokens of Cursor and Antigravity, or the spend of Claude Code and how much of your plan is used. No reports |
| Getting better | When you turn it on, [rewrites the prompts and rules][lf-better] of its roles from past runs. It replays past runs with them first, and a person confirms the trial on part of the work and then the release. It can go back | Changes its own code and prompts as Orders, behind a review and SIA's own tests. It can go back |
| Runs on | [Linux and macOS][lf-start] | macOS. Linux is experimental |

<sub>Checked on 23 December 2026, against LoopForge 0.4.6 at commit
[`86bcbcd`](https://github.com/Tencent/LoopForge/tree/86bcbcd7cc033f259ff92d69694b8f1561e48445). Each link goes to the line
it is based on. Both are free, under the MIT license. If something here is wrong or out of date, please
[open an issue](https://github.com/William2333ZZ/sia/issues).</sub>

[lf-start]: https://github.com/Tencent/LoopForge/blob/86bcbcd7cc033f259ff92d69694b8f1561e48445/README.md?plain=1#L73-L93
[lf-demo]: https://github.com/Tencent/LoopForge/blob/86bcbcd7cc033f259ff92d69694b8f1561e48445/README.md?plain=1#L97-L103
[lf-agents]: https://github.com/Tencent/LoopForge/blob/86bcbcd7cc033f259ff92d69694b8f1561e48445/README.md?plain=1#L39
[lf-designer]: https://github.com/Tencent/LoopForge/blob/86bcbcd7cc033f259ff92d69694b8f1561e48445/README.md?plain=1#L185
[lf-review]: https://github.com/Tencent/LoopForge/blob/86bcbcd7cc033f259ff92d69694b8f1561e48445/migrations/seed/001_public_catalog.sql#L7-L10
[lf-steps]: https://github.com/Tencent/LoopForge/blob/86bcbcd7cc033f259ff92d69694b8f1561e48445/migrations/seed/001_public_catalog.sql#L7-L9
[lf-script]: https://github.com/Tencent/LoopForge/blob/86bcbcd7cc033f259ff92d69694b8f1561e48445/README.md?plain=1#L164
[lf-check]: https://github.com/Tencent/LoopForge/blob/86bcbcd7cc033f259ff92d69694b8f1561e48445/internal/domain/workflow.go#L10-L20
[lf-chat]: https://github.com/Tencent/LoopForge/blob/86bcbcd7cc033f259ff92d69694b8f1561e48445/docs/conversation-workspaces.md?plain=1#L7
[lf-ask]: https://github.com/Tencent/LoopForge/blob/86bcbcd7cc033f259ff92d69694b8f1561e48445/internal/httpapi/assistant_approval.go#L16-L36
[lf-gate]: https://github.com/Tencent/LoopForge/blob/86bcbcd7cc033f259ff92d69694b8f1561e48445/README.md?plain=1#L165
[lf-steer]: https://github.com/Tencent/LoopForge/blob/86bcbcd7cc033f259ff92d69694b8f1561e48445/README.md?plain=1#L47
[lf-schedule]: https://github.com/Tencent/LoopForge/blob/86bcbcd7cc033f259ff92d69694b8f1561e48445/README.md?plain=1#L189
[lf-sandbox]: https://github.com/Tencent/LoopForge/blob/86bcbcd7cc033f259ff92d69694b8f1561e48445/README.md?plain=1#L69
[lf-native]: https://github.com/Tencent/LoopForge/blob/86bcbcd7cc033f259ff92d69694b8f1561e48445/docs/conversation-workspaces.md?plain=1#L56-L59
[lf-team]: https://github.com/Tencent/LoopForge/blob/86bcbcd7cc033f259ff92d69694b8f1561e48445/README.md?plain=1#L192
[lf-git]: https://github.com/Tencent/LoopForge/blob/86bcbcd7cc033f259ff92d69694b8f1561e48445/README.md?plain=1#L95
[lf-chats]: https://github.com/Tencent/LoopForge/blob/86bcbcd7cc033f259ff92d69694b8f1561e48445/docs/deployment.md?plain=1#L273
[lf-cost]: https://github.com/Tencent/LoopForge/blob/86bcbcd7cc033f259ff92d69694b8f1561e48445/README.md?plain=1#L190
[lf-better]: https://github.com/Tencent/LoopForge/blob/86bcbcd7cc033f259ff92d69694b8f1561e48445/docs/rsi-workbench.md?plain=1#L3-L20

## FAQ

### What does it cost?

SIA is free. You pay for the model. With Cursor, your model service charges you for the tokens at its own prices. Tokens
add up fast: a Run for one very small change took over four million, most of them read from the service's cache, which many
services charge less for. With Antigravity, Google charges for your Gemini key. A key without billing costs nothing, but
Google allows it too few requests a day for regular work, and may use what is sent to improve its products. With Claude
Code, Runs use your Claude subscription, and `sia status --all` shows how much of your plan is used.

### How long does a Run take?

Minutes. Of the Runs that changed SIA's own part between 9 and 22 December 2026, half took about 10 minutes or less and
three quarters 15 or less, counted from the start of the Run, with any pauses. Those were small, well-described changes,
mostly written by Claude Code, and Runs that failed are not counted. Another model can take longer.

### Can it break my project?

Not by itself. A finished change waits in SIA's copy until you bring it in with `sia project bring`, which adds commits
to your folder and takes none away, or in a pull request until you merge it. Only if you turn on
[`merge_projects`](docs/operator-guide.md#config) does SIA merge pull requests by itself.

### Where does my code go?

To your model service, as when you use a coding agent by itself, and to GitHub if you connect it. SIA has no
server of its own. On macOS the program that does the work can reach the internet, so AI that was misled could send
your code elsewhere.

### Which projects does it work with?

Any with a command that tests it and exits 0 when all is well. The command runs on only the files that git holds, so it
cannot count on a `node_modules` folder or a virtual environment.
[More on the check command](docs/operator-guide.md#set-up-by-hand).

### Do I have to keep a terminal open?

No. Run `sia service start`. SIA is then back after a crash, and when you log in after a restart, until `sia stop`. See
[Keep it running](docs/operator-guide.md#keep-it-running).

### Does a crash or a restart lose work?

At most the step that was under way, and SIA does it again. To test that, SIA's process was killed at every step of bringing
a finished change in, in over 90,000 trials with made-up work. No change was lost, and none went in twice. A power cut in
which the computer loses what it had not written yet is not tested.

### How finished is it?

It is young. The newest release is `v0.4.0`, and this page describes the code on `master`, which can be ahead of it.
SIA speaks English. One line is left in Chinese, the first one of an Order that it proposes for itself once you let it
pick its own work.

Did you install it, or update it? Please [say how it went](https://github.com/William2333ZZ/sia/issues/new?template=how-it-went.yml), also when
all went well.

### How do I upgrade or remove it?

Run the line that installs it again. A home that has done work keeps its Kernel until you run `sia switch-kernel`, and
`sia switch-kernel --back` goes back: see [Upgrade](docs/operator-guide.md#upgrade). To take SIA away, run
`sh ~/.local/share/sia/install.sh --remove`. It leaves your homes alone: see
[Remove SIA](docs/operator-guide.md#remove-sia).

## Read next

| To | Read |
|---|---|
| Run SIA day to day: words, commands, settings, GitHub, upgrades | [docs/operator-guide.md](docs/operator-guide.md) |
| See what each release changed | [CHANGELOG.md](CHANGELOG.md) |
| Give a project its own steps | [docs/build-your-own-line.md](docs/build-your-own-line.md) |
| Know what the sandbox does and does not stop | [SECURITY.md](SECURITY.md) |
| See the decisions the Kernel holds | [docs/adr/README.md](docs/adr/README.md) |
| Change SIA's code, yourself or with a coding agent | [docs/developer-guide.md](docs/developer-guide.md) and [CODING_STANDARDS.md](CODING_STANDARDS.md) |

## Credits and license

SIA follows ideas from Lauren Tan (poteto), above all her pstack skills: rules go into structure and checks before
prose. The Kernel loads its own pinned copy of pstack into Cursor, Claude Code and Antigravity, and one of Matt Pocock's
mattpocock-skills into Claude Code. Both keep their MIT licenses in `kernel/vendor/`. This project is not affiliated with
or endorsed by either author.

MIT; see [LICENSE](LICENSE). Third-party code is listed in [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
