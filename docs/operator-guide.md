# Operator guide

How to run SIA day to day once [the README](../README.md) got you to a first Run. Every command below is `sia <command>`,
and works on the home at `~/sia-home`. For a home elsewhere, set `SIA_HOME`, or add `--home <home>` to the command. Below,
`$SIA_HOME` stands for the home's folder. In a clone that is not installed, `bin/sia` stands for `sia`. `sia` alone shows the
commands for every day, `sia help --all` shows each one, and `sia help <command>` says more about one. Exit codes: 0 done,
1 failed, 2 refused, 3 stopped partway.

## Words

| Word | Meaning |
|---|---|
| Kernel | The protected base: dispatch, sandboxes, limits, records, checks, merges, rollback. Agents cannot write it. |
| SIA's own part | Everything else, mainly `sia/`: the orchestration and prompts. Runs change it; the Kernel keeps each accepted change as a numbered version. |
| Order | One request: an entry in the local queue or a GitHub issue. Nothing runs until you approve it, and approval locks its text. |
| Run | One pass of one Order through its Line, up to merged or failed. |
| Line | How an Order becomes a result: Stations joined by a Workflow. Each project can have its own. |
| Station, Workflow | One reusable step with its pass criteria, such as Implement, Review, Check and Deliver; the order of Stations and where a failed review sends work back. |
| Agency | One body of work with its own queue: SIA itself, or a project you register. |
| seat | Room for one Run at a time. `parallel_attempts` sets how many. |
| implementer, reviewer | The names in the Kernel config for the program that works at Implement and the one that works at Review. |
| keeper, guard | An optional part in which AI makes routine decisions for you; a small program that rolls back a new Kernel that fails to come up. |
| owner | You. Only you edit the Kernel config and approve what needs a person. |

## What `sia start` does

`sia start <your project's folder>` sets SIA up for one project. It says what each step does, and asks before it changes
anything. A folder without a git commit gets its [first commit](#a-folder-without-a-commit) on your yes:

1. It checks this machine: Python, the sandbox, `git` and Cursor. The program comes from x.ai and calls itself grok. The
   Cursor program that cursor.com installs is another one, and SIA cannot use it.
2. It makes a home for SIA, `~/sia-home` unless you name another folder outside your git repositories. You set how many
   minutes a Run may take.
3. It asks which model to work with: a model service's base URL and an API key, and then one of the models that the service
   says it has. Then you set two limits in tokens, for one Run and for a day. If you pay for what you use, the limit for a
   day is what bounds your bill. SIA asks the model for one word before it stores anything, and says in plain words what is
   wrong when no answer comes.
4. It runs `sia doctor`, and stops at the first thing that is wrong, with the fix. The last check asks the model for one
   word, which uses a little of your plan.
5. It asks for the command that tests your project. Enter takes the one that SIA found there, or says that there are no
   tests yet. Then it shows what it will do, connects the project, and tries the command once in the sandbox. SIA works
   on its own copy. Your files change only when you say so.
6. It asks whether SIA shall keep running in the background, and does what `sia service start` does on a yes. Then it prints
   the commands for your first Order. It runs none of them.

Answer `n` to stop. It then prints the command that goes on from there and skips what is done.

`sia start --agent claude-code` makes a home where Claude Code does the work instead. You then set a cap in dollars at
public prices beside the minutes. That cap is a backstop; what you spend is your plan's usage. In place of the model,
Claude Code signs you in, in your browser, and makes a token for SIA. SIA never sees your password, and your own Claude
Code login stays as it is.

`sia start --agent antigravity` makes a home where Google's Antigravity does the work, with a Gemini model. It asks for a
Gemini API key and offers the models that Google has for it. It asks for no address, but for an HTTP proxy, because some
machines reach Google only through one. See [Antigravity as the worker](#antigravity-as-the-worker).

### Change the program that works

In a home that is there already, the same option changes the program: `sia start --agent antigravity`, `--agent claude-code`
or `--agent cursor`. SIA first stores a login for that program where it has none. Then it makes the checks of `sia doctor` as
if the program worked there already, says what goes with the change, and asks. Until your yes the program from before goes on
with the work. A SIA that is running goes by the change from its next Run on.

- A Run ends with the programs that it began with. While such a Run is not over, its program keeps a seat behind the new ones,
  and new work goes there only while the new program can do none. The same command takes that seat away later. Type it before
  you raise `parallel_attempts`, because a place more would give that seat new work.
- The keeper gets the new program's model where none of the programs that new work goes to first could judge Orders any more. SIA
  says so when another program or model will judge them from then on.
- Claude Code asks for a limit in dollars, which the other two do not need. Enter keeps the one that is there.
- In two cases SIA refuses the change while a Run that began with another program is not over: where projects have seats of their
  own (`agency` in `agent.slots`), because no seat can be added there, and where that program cannot start any more or has no
  login. It names the Runs. `sia abandon <number>` gives one up. Then type the command again.

The program from before keeps its settings, so the same command with its name changes back, and SIA prints it. No command brings
back seats that you set by hand: two programs side by side, a seat behind the others, or a program other than these three. SIA
then shows you `agent.slots` as it was before it asks, to be kept.

## Set up by hand

To script the steps of `sia start`, or to choose more, run them yourself:

```bash
export SIA_HOME="$HOME/sia-home"
sia init "$SIA_HOME" --minutes 60
sia cursor-login
sia doctor
sia project onboard ~/code/my-app --check "python3 -m unittest"
```

- `sia init` refuses a home inside a git repository: the login is kept in the home, and git could pick it up
  there. It writes `$SIA_HOME/kernel/config.json` and nothing else: one seat where Cursor does
  the work, the local queue, pull requests left for you to merge, and the caps for each Run. `--minutes` caps a
  Run's time. Add `--proxy http://HOST:PORT` if this machine reaches the internet only through an HTTP proxy. The
  model service is not reached through it. A home where Cursor works needs a short path, at most 61 bytes in all:
  `sia init` refuses a longer one.
- `sia init "$SIA_HOME" --agent claude-code --usd 5 --minutes 60` makes a home where Claude Code does the work. `--usd`
  is a backstop spend cap at public prices; your plan's usage is what you actually spend. Cursor reports no dollars, so
  its homes need no such cap: nothing there can reach it. Then `sia claude-login` takes the place of `sia cursor-login`.
- `sia init "$SIA_HOME" --agent antigravity --minutes 60` makes a home where Antigravity does the work. It reports no
  dollars either. Then `sia antigravity-login` takes the place of `sia cursor-login`.
- `sia cursor-login` asks which model Cursor works with: the service's base URL, the API key, the model and two limits in
  millions of tokens. The key does not show as you type; you can also name a file that holds it, and SIA copies it. With the
  key SIA asks the service which models it has, and you choose one by its number or its name. Where the service gives no list,
  you type the name. A wrong key or an address that cannot be reached shows then, before you answer more. SIA then asks the
  model for one word, and stores nothing until it answers. Run it again to change the model, the URL or the key: Enter keeps
  what is there, and the limits stay.
- **Choose the limits**: every request sends the whole conversation again, so tokens add up fast. A Run for one very small
  change took 14 requests and about 4.4 million tokens, most of them read from the service's cache. The limit for a
  day is what bounds the bill of a service that you pay by use. It cannot be lower than the limit for a Run.
- `sia claude-login` stores a Claude login of SIA's own in the Kernel store; run it yourself, once. Do not let Claude
  Code work here with your personal login: without this one it reads your login keychain, which also holds your
  GitHub login, so AI that was misled could push or merge anywhere you can. SIA refuses Runs for projects until it
  is stored. A home whose seats do not include Claude Code reads no keychain at all and needs no such login.
- `sia doctor` checks Python, the sandbox, `git`, `gh`, the home, the config, the program that does the work and
  disk space, then has that program answer one word in the sandbox. Each failure prints its fix. `--no-login-check` skips that word.
- On macOS, Python must be outside `/Users`, `/Volumes` and the temp folders, because the sandbox cannot read those. The
  `/usr/bin/python3` that ships with macOS is too old. When your `python3` is one of these, such as Conda's or a virtual
  environment in your home folder, `sia` takes the first other one that fits: from your `PATH`, or from the folders of Homebrew,
  python.org and MacPorts. Any will do, because SIA needs no packages.
- **Connect a Project…** on SIA's page does all of this by clicks: it takes your folder, makes the first commit when
  there is none, suggests a test command where it finds one, and tries it. In a terminal, `sia project onboard` takes
  your folder. Nothing about it goes to GitHub, also when SIA's own Orders are [on GitHub](#orders-on-github): its
  Orders are kept in the home, as `my-app#1`, and what SIA finishes comes into the folder with `sia project bring`.
  A folder has to be a git repository with a commit. For one without, SIA says what [the first
  one](#a-folder-without-a-commit) would hold and prints the line that makes it.
- A repository on GitHub is a project too, and what SIA finishes comes there as a pull request. The page lists your
  repositories. In a terminal, give `<owner>/<repo>` or its address in place of the folder. See
  [A project on GitHub](#a-project-on-github).
- `sia project try my-app` runs the project's check command once, as a Run does: in the sandbox, on SIA's copy, with the
  newest commits. It takes these from GitHub, or from your folder as `sia project onboard` does. It uses none of your
  plan and says whether the command passed, with the last lines that it printed. Read them once: a test program that
  finds no tests can pass too. Until the command has passed once, in a try or on the work of a Run, `sia status` says
  so. With `--json` it prints one object for a program, `{"passed": true, "says": "Its last lines:\n…", "notes": []}`.
  `passed` is `null` when nobody knows, for example when the command took longer than a Run gives it. `notes` says what
  it took from your folder first, or why it took nothing, and on Linux what there is to say about
  [packages](#packages-on-linux). It exits with 0 when the command passed, with 1 when it did
  not or nobody knows, and with 2 for a project that is not registered.
- `sia project goal my-app "<what you want from it>"` says what the project should become, and for whom. SIA reads it
  before it works on an Order of the project, and for its first opinion of a new one. A goal alone starts no work. But
  where you let SIA decide on the follow-up Orders of projects too (`decision_maker.triage` under [Config](#config)), it
  does so only in a project with a goal. A goal has at most 4000 characters, and a new one takes its place.
- `sia project remove my-app` takes a project off SIA again. It deletes nothing: SIA's copy, the Orders and what the
  Runs made stay, and connecting the project again goes on from there. You then give its test command anew, and what
  else it had: a goal, a Line of its own, and on Linux its [packages](#packages-on-linux). It refuses while an Order of
  the project is approved or at work.
- `sia project onboard … --json` prints one object for a program in place of the report, with `--dry-run` and without:
  `{"name": "my-app", "repo": "local/my-app", "connected": false, "steps": [{"text": "…", "change": true, "undo": "…",
  "note": false}], "needs": "", "says": "", "command": ""}`. `steps` are what it would do or did. When there are none, `says`
  is why not, and `needs` is what a person can give to go on: `check`, `name`, `same` for `--same`, `public` for `--public`,
  or `commit`, a first commit in the folder, which the line in `command` makes. When only `gh` or its login is missing, `needs` is
  empty and `command` is the line that repairs it, or empty where each system has its own. With `commit` there is also `"holds":
  {"files": 34, "bytes": 123456, "out": [{"path": ".env", "why": "secret"}], "more": 0}`, what that commit would have. `out` names at
  most 20 of those that stay out, each as `secret`, `large`, `link` or `made` by a tool, and `more` counts the rest. With `check`
  there is `"found": {"check": "npm ci && npm test", "where": "package.json"}`, the command that seems to test the project
  and the file that says so, or `null`. It asks nothing at a terminal. It exits with 0 when there is a plan or the project
  is connected, with 2 when something is missing or it cannot be done, and with 1 when connecting failed part-way.
- `sia project onboard` with `--dry-run` only prints each step and how to undo it. The Kernel keeps the project in a
  repository of its own, `$SIA_HOME/kernel/state/projects/my-app/local.git`. SIA works on the branch that your folder
  is on when you connect it, or on the one that you name with `--branch`, and starts from its last commit, with the
  history that your folder has: a shallow clone (`git clone --depth 1`) will do. From a partial clone (`--filter`)
  that lacks files of older commits it takes the last commit alone. Before each Run of the project, and again before
  its work is merged, the copy goes to the last commit of that branch in your folder, and takes nothing from another
  branch. Finished work that your folder lacks stays on top. SIA does not go on from a commit that you changed or took
  out (`git commit --amend`, `git rebase`, `git reset`), but its copy keeps the old one: a key that was ever committed
  has to be changed. `sia project onboard <your folder>`, `sia project try my-app` and `sia start <your folder>` do
  all that at once. When it cannot be done, because your folder is away for example, the Run starts from the copy as
  it is, and its last words say why.
- `sia project bring my-app` brings what SIA finished into your folder. `sia status` names the finished Orders that
  are not there yet. In SIA's copy they are on top of your last commit, so your folder only goes forward: `git merge
  --ff-only`, by your own settings of git, without hooks. Each Order is one commit there, which `git revert` takes
  back. The branch goes forward wherever you have it open, also in a git worktree. When that worktree is not at its
  place, because its disk is away for example, nothing comes until it is back. What you did not commit stays as it is,
  also what git ignores.
- Where nobody but SIA ever made a commit in your folder, SIA goes on making them, so that you need no git. See [When SIA
  makes the commits](#when-sia-makes-the-commits).
- When you changed or removed lines that a finished Order changed too, its work does not fit your folder any more. SIA
  sets it aside, goes on from your commits, and brings in the rest. `sia status` and `sia project bring` name it and
  say in which files. Take over by hand what you want of it, which `sia changes 12` shows, or file the Order anew, so
  that SIA works from your files as they are now. After that, leave the old one out.
- An Order that SIA built on one that you left out does not fit without that one either. Then SIA names the one that is
  missing, and `sia project offer` for that one brings both back.
- When git has to stop in the middle, because the disk is full or you press Ctrl-C, SIA takes back what had come by then and says
  why. When the computer went off meanwhile, SIA does so before it next starts work on the project or brings something in, or
  finishes it when all of it had come. What you changed since then stays as you have it. SIA then says how many files it put
  right: in the answer to that command, or at the end of that piece of work.
- When a file of yours that is in no commit is where finished work has one too, nothing comes, and SIA says what to
  commit or move. Nor does it when finished work changes what you locked in the Finder, and SIA says what to unlock. It also
  names the Orders that put something there: without them the others can come in.
- After `sia project leave-out my-app 12` SIA offers this Order no more. Nothing changes in your folder, and what else
  is finished still waits. Nor does SIA offer what you changed or took out of your folder after it was there. `sia
  project offer my-app 12` has it offer that one again, also when a commit of yours took it out.
- SIA ran your tests on each change with the files that it had then. When your folder went on since, or you left
  something out, nobody has tested what is there now, and two changes that fit can still break each other. Then `sia
  project bring` says so at its end and names `sia project try my-app`, which tests all of it together. SIA's page does
  that by itself after "Bring It In".
- With `--json`, `sia project bring` prints `{"brought": true, "says": "…", "runs": ["a-0012"], "stuck": [], "untested":
  false}`. In `stuck` is what does not fit, `{"run", "files", "builds_on", "command"}`: `builds_on` are the Runs that you
  left out and that it needs, and the command leaves it out too. `untested` is true when work came and your tests have not
  passed on the files that are there now. It exits with 0 when work came in or none was waiting, with 1 when none of it
  could come in, and with 2 for a name it does not know, or a project that is a repository on GitHub. `sia project leave-out` and `offer` print the same, and `runs` has what is left out now, or waits again.
  leave-out exits with 1 when one of them has come into your folder before, and offer when one does not fit. `sia
  status --json` has the same for each project in `to_bring_in`: `runs` for what waits, `along` for what is there once
  that is, because one of `runs` made the same change, `left_out` for what SIA offers no more, and `branch` where the
  branch that it comes into is open in no folder of yours, so that you do not see it there.
- SIA does not know a second folder of a project as yours, for example another clone of it: it can be the same project, or
  another one made from the same template. `sia start` asks, and `sia project onboard` refuses once and says how to go on in
  both cases. The folder that you connected last is yours from then on. SIA takes commits from there, and brings its work
  there. `sia project folder my-app <folder>` says the same without connecting it again, for example after you moved it.
- SIA's page also lists the git worktrees that you made yourself, once SIA knows your own folder of the project. That is the
  folder you connect. For a repository on GitHub, add `--folder ~/code/my-app` to `sia project onboard`, or say it at any
  time with `sia project folder my-app ~/code/my-app`; nothing else uses it there. Without a folder, that command makes SIA
  forget it.
- A public repository on GitHub is connected once you say that everyone may read what SIA writes there.
  `sia project onboard <owner>/<repo>` asks, and with `--public` it does not. See [A project on GitHub](#a-project-on-github).
- Write the check command as in a terminal, such as `cd web && npm test`. The merge happens only when it exits with 0.
  SIA refuses a program that the sandbox does not have, a command such as `cd web` alone that tests nothing, and one
  with `;`, `|` or `&`, where a test that fails would not count. It cannot see everything: when the command passes and
  prints nothing, look once whether it runs your tests. The command sees only the files that git holds: no
  `node_modules`, no virtual environment, no program from your home folder. It can install what it needs first, as
  `npm ci && npm test` does. On Linux that takes one word from you: `sia project packages my-app yes`. See [Packages
  on Linux](#packages-on-linux).
- What the tests install is no part of SIA's changes: new files in `node_modules/`, `.venv/`, `__pycache__/` and a few more
  stay out, also when your `.gitignore` does not name them. Where your project has files under such a name already, new ones
  come in too, but for `__pycache__/` and `.DS_Store`. A line such as `!node_modules/` in your `.gitignore` takes any of them back.
- macOS asks once before a program reads a folder in Documents, Desktop or Downloads. It may call SIA "Python"
  there. When you said no, SIA says so, and you can still allow it in System Settings, under Privacy & Security, Files & Folders.
- While the project has no tests, give `--check true`. Then only Review looks at each change, and SIA says that the project
  has no tests yet. "Ask SIA for Tests…" on the project's page asks for the first ones. Once it has some, connect it again
  with the command that runs them.

### A folder without a commit

SIA starts from a git commit, and the AI reads every file in it. `sia project first-commit <folder>` makes the first one,
with SIA as its author, and `git init` before it where the folder is no git repository yet. These stay out of it:

- what can hold a secret, such as `.env`, `*.pem`, `id_rsa` or `credentials.json`;
- what a tool makes anew, such as `node_modules/` or a virtual environment, but not `dist/` and `build/`;
- each file over 50 MB;
- a link that leads out of the folder it is in, as SIA has only the project;
- what your git leaves out already, by a `.gitignore` or by its own list for all your projects. Your `.gitignore` counts more
  than SIA's list: with `!keep.pem` in it that file goes in.

SIA names each file or folder that it may not read, and makes nothing until you let it or name that in `.gitignore`. In a
repository that has its commits on another branch than the open one, it says which branches these are, and makes nothing.

SIA cannot see a secret inside another file. If there is one that the AI should not read, name that file in `.gitignore`
first. The command writes at the top of `.gitignore` what SIA itself left out, so that a later `git add -A` leaves it out too. It
takes the files as they are, and starts no hook and no filter that the folder names. In a folder that has a commit it
changes nothing. With `--json` it prints `{"made": true, "says": "The first commit of … has 34 files. …"}`. It exits with 0
when the folder has a commit now, and with 2 when it cannot be made.

### When SIA makes the commits

SIA works from your last commit. When you connect a folder in which nobody but SIA ever made a commit, SIA goes on making them. It
makes one of what you changed each time before it uses what is in your folder: before a piece of work starts, again before that
work is merged into its copy, before `sia project bring` brings something in, and before `sia project try` tries the tests. In
`git log` they are `Saved before SIA works on my-app#3`, `Saved before SIA's work comes in` and `Saved before SIA tries your
tests`. When nothing changed, it makes none. In every other folder it makes none, and works from what you commit.

- `sia project saves my-app yes` turns this on and `no` turns it off, and so does a button on the project's page. `sia
  project list` shows where it is on. For a folder that you connected with an older SIA it is off, until you say yes or
  connect the folder again.
- When you name another folder for the project, with `sia project folder` or by connecting it, and somebody else made commits
  there, it goes off, and SIA says so.
- In go each change to a file that is in a commit already, also that you deleted it, and each new file that [the first
  commit](#a-folder-without-a-commit) would take. A new `.env` stays out and stays where it is, and SIA writes nothing in `.gitignore`.
  New files in a git repository of its own inside your folder stay out too. Each piece of work names at its end what stayed out, and
  what to do when it is to go in. It does not name what your `.gitignore` leaves out, or what a tool makes anew, such as `node_modules`.
- What is half done in your editor goes in as it is on your disk, and the tests of a piece of work can fail on it.
- SIA is the committer. You are the author when your git has your `user.name` and `user.email`. Your filters run, as Git LFS needs
  it, but no hook does, and nothing is signed.
- When SIA cannot save, because a merge is not over or there are more than 500 MB of new files for example, a Run goes on
  from your last commit and says why at its end. `sia project bring` then brings nothing in and says why.
- When the branch that SIA goes by is open nowhere, there is nothing to save.

## Commands

| Command | What it does |
|---|---|
| `start [--agent <program>] [<project folder>]` | Set SIA up for your own project, one question at a time, or [change the program that works](#change-the-program-that-works). When it stops, it prints the command that carries on. It needs a terminal while there is something to ask |
| `demo [--yes]` | One Order goes through a Line to a merged result, in a new temporary folder. No AI works in it: a script gives the change and its review. It takes no `--home` |
| `open [--port <port>] [--no-browser] [--console <folder>]` | Show the home in your browser until Ctrl+C; SIA goes on without the page |
| `status` | [How SIA stands](#how-sia-stands) now, on one screen |
| `status <Order or Run>`, `status --all`, `status --json` | One Order (`12`, `my-app#3`) or one Run (`a-0012`), with its last steps while it is at work; the whole record: every Run, the queue, programs, projects and plan usage; for a program: what goes on at the stations now, which projects SIA takes no Orders for, and whose tests have not passed yet |
| `changes <Order or Run> [--json]` | [What a finished Order changed](#what-a-finished-order-changed): its files, and the lines in them |
| `inbox` | Everything waiting for you |
| `answer <item> "<text>"`, `accept <item>`, `reject <item> "<why>"` | Reply to an inbox item. The running SIA carries its Run on; if SIA is not running, use `resume` |
| `order add --title "<title>" --body-file <file> [--project <name>]`, `order list` | The Orders that are kept on this computer |
| `order write [--project <name>] --json` | For SIA's page: what you say in your own words becomes a draft of an issue, or one question back |
| `approve <N>... [--note "<text>"]` | Approve and lock Orders; `<project>#<N>` for a project's own queue. The note becomes part of the Order's text |
| `order drop <N> ["<why>"]`, `order hold <N>`, `order back <N>`, `order first <N>` | [Change your mind](#change-your-mind) about one Order |
| `serve [--until-idle]` | Work approved Orders and wait for more, until `stop`; with `--until-idle`, stop when nothing is left to do |
| `run "<request>"` | One Run on SIA itself, without an Order |
| `stop`, `resume [N]`, `abandon [N]` | Stop every Run, carry on stopped ones, or give one up; workspaces are kept |
| `tidy [--days N] [--yes]` | Delete the copies of Runs that succeeded and ended long ago. After 14 days SIA does it by itself; see [Tidy](#tidy) |
| `pause ["<why>"]`, `unpause` | Start nothing new until `unpause`, which also resumes new work for a program paused after repeated failures |
| `project onboard`, `add`, `list`, `queue`, `public`, `goal`, `line`, `folder`, `remove` | Register and configure projects, or take one off again |
| `project first-commit <folder> [--json]` | Make the first commit of [a folder without one](#a-folder-without-a-commit) |
| `project try <name> [--json]` | Run a project's check command once, as a Run does, and say whether it passes |
| `project bring <name> [--json]` | Bring what SIA finished into your own folder, when that is what you connected |
| `project leave-out <name> <Order> … [--json]`, `project offer …` | Have SIA offer finished Orders no more that you do not want in your folder, or offer them again |
| `project saves <name> yes`, `… no` | Have SIA [make the commits in your folder](#when-sia-makes-the-commits), or end that |
| `project packages <name> yes [<host> …]`, `… no` | On Linux, let a project's tests and agents install packages, or end that |
| `line install <dir>`, `line list`, `line back <name>` | Line packages |
| `rollback <version>`, `switch-sia`, `switch-kernel` | Move SIA's own part or the Kernel to another version; the switches take `--back`. `switch-kernel` with no version moves the home to the SIA that is installed |
| `kernel-pending [Run]`, `approve-kernel`, `reject-kernel`, `reopen-kernel-line` | Kernel changes made by SIA. With a Run, such as `a-0137`, `kernel-pending` shows how each check on its candidate ended, also after the Run has ended |
| `keeper report`, `triage` | What the keeper did, and how often SIA's first opinion agreed with your decision |
| `service start`, `install`, `uninstall`, `status` | Run `serve` in the background under launchd or systemd, until `stop` |
| `doctor`, `init`, `publish` | Check the machine, make a home, send pending GitHub writes |
| `cursor-login`, `antigravity-login`, `claude-login`, `mcode-login` | Say which model Cursor or Antigravity works with, store SIA's Claude login, sign in to SIA's MiniMax Code data directory |

Any other word, such as `sia lines`, is a command of SIA's own part, run in the sandbox.

`sia open` runs [SIA console](https://github.com/William2333ZZ/sia-console), a program of its own that runs as you. The
first time it downloads the commit that this SIA names, into `~/.sia-open`; after that it needs no network. It checks
every file each time, and gets a damaged copy again. A home has one page at a time: a second `sia open` opens the one
that is up. `--console` runs a copy of your own instead, as it is, with no check. What the page last knew of your SIA is in
`~/.sia-console`, apart for each home, and for a home in the temporary folder, such as the demo's, beside that home. The page
keeps no chat. An older one did, in a file `chat.json` there, which nobody reads any more and which you can delete.

On the page you see all work, ask for something new, start it, and answer what waits for you. You also connect a project there,
try its tests, give it a goal, bring what SIA finished into your folder, and stop SIA and start it again. Limits, logins, who
may read a repository, and the last yes to a change of SIA's own Kernel stay in the terminal.

Its first view, Today, shows the whole factory at once. On a screen of 1920 by 1080 all of it is in sight without
scrolling: in one sentence whether SIA runs well, what waits for you, the last hour of each Line, and on the same clock
the tokens that SIA writes, how hard the processor works and how much of that is SIA, how full the memory is, and what
is free on the disk. A piece in work says what it uses right now. The computer is measured only while the page's server
runs, so after a start that hour fills up from empty. Tokens are counted while they are written for Cursor, Antigravity and
OpenCode, and at the end of each call for the others.

SIA can call you, so that you need not look. Choose Tell Me When Something Waits in SIA's menu on the page, and let your browser
show notices when it asks. While the page is open in a tab that you do not see, a notice then tells you what SIA needs, about
a minute after it came up. What was done on GitHub alone can take ten minutes. A click on the notice opens the issue, and one notice
stands for all that came since you were there. The same line in the menu turns it off.

**Let SIA Write It** on the page makes an issue of what you say in your own words. It calls `sia order write`. The first
program that your SIA works with writes it, whichever that is, so it uses a little of your plan or tokens. One whose plan is
used up or whose login does not work is passed over. When that is so with all of them, SIA says why and until when, and asks
none. The program gets what SIA has of the project on this computer: the goal, the command for the tests, the names of the
files, the beginning of the README and the open issues (of Orders on GitHub, those that you said yes to). It answers with a
draft, or with one question that only you can decide. An issue is one step, about what one builder does in a day. When you
want more than that, the draft is the first step and lists the others under "Later, not part of it". Once a step is done,
the page of that issue has **Ask for the Next Step…**. It opens the form with the first of them and takes the rest along.
Nothing is filed until you send it, and it works while SIA is paused too. SIA's log holds none of your words. They are in
the folder of the call, and `work/wish/` in the home keeps the last 20 of those. MiniMax Code keeps its conversations in its
own data folder as well (`mcode.data_dir` in the [config](#config)), and SIA deletes none of them.

The link it prints is the key to the page: with it anybody on this computer can answer SIA and start work as you, so give it
to nobody. A program that you let control your browser can do that too.
Each start makes a new link, and the old one opens nothing. The address stays the same, one that no agent can listen on. So
a tab that you left open works again once you open the new link. `--port` takes another port, and is less safe:
[SECURITY.md](../SECURITY.md) says why. Ctrl+Z pauses only the command; the page goes on.

The page listens on `127.0.0.1` only, so nobody else in the network reaches it. When you are logged in from another
computer, such as to a server, `sia open` starts no browser. It prints a line to type in a new terminal on your own computer:

```bash
ssh -N -o ExitOnForwardFailure=yes -L 127.0.0.1:<port>:127.0.0.1:<port> LOGIN
```

While that runs, the link opens the page in the browser there. The port stays the same, so the line does too. In place of
LOGIN put all that you type after `ssh` to log in:

- `user@address`, or a name from the ssh settings of your own computer.
- `-p` and `-i` too, if you use them. Write the full path of the key, because a new terminal may start in another folder.

If you log in to a server A first and from there to B, where SIA runs, type the line twice: on your own computer with the
login of A, and on A with the login of B. Let both run.

If ssh says that the address is in use already, another program on that computer has the port, perhaps the page of a SIA
there. Then stop the page on the server with Ctrl+C, and open it with `sia open --port 50999`, or another number.

A VS Code that is itself connected to the server (Remote-SSH) forwards the port by itself and needs only the link. A VS Code
on your own computer in whose terminal you typed `ssh` does not. After `sudo -i` on a Mac, or in a tmux session that began
at the server's own screen, `sia open` cannot tell that you are somewhere else: type the line from here then. In WSL without
a screen, open the link in your browser on Windows.

`sia open --app` puts SIA among your apps: `~/Applications/SIA.app` on macOS, `sia.desktop` in
`~/.local/share/applications` on Linux. Click it, and the page opens without a terminal. To find it on a Mac, press ⌘
and Space, type SIA, and press Enter; to have it in the Dock, drag it there from that folder. On Linux, open the list of
your apps and type SIA. Do not keep a bookmark of the page instead: its link is a new one at each start. When it cannot
open, a dialog says why. That page ends by itself after a day in which no tab asked it for anything, and until then it
takes about 25 MB of memory. Time that the computer sleeps does not count. A tab that your browser put to sleep asks for
nothing, so after such a day it may say that it cannot connect. Click SIA again then.

You can leave that page open for as long as you like, also while you update SIA. Within a few minutes it is the page of the
new SIA, by itself. It waits while you are at something there: a sheet is open, the cursor is in a field, or the page says
why a click did nothing. What you wrote stays. A click on SIA brings the new page at once. A page that you opened in a
terminal stays as it is: end it with Ctrl+C, and open it again.

The app opens the one home that the command names, and it keeps the proxy and the `PATH` of the terminal where you typed it,
without the folders of the project where you stood. So run it again, in a terminal where `sia open` works, after you move
SIA or the home, or when a click no longer finds Python. If a version manager chooses that for you, set a version for
every folder. To take SIA away from your apps, delete the app.

Each item in `sia inbox` starts with what is asked and about which thing: "Approve this Order? #12 “Add a --name flag”".
Below it: why you are asked, what a yes and a no do, and then the whole of what was asked. What AI wrote stands
either in lines of its own, which start with "│ ", or in quote marks (“ ”) inside a line of the Kernel's. Quote marks
in those words are shown as '. In a terminal every row of a long line starts with "│ " too, and "↳ " starts a row that
goes on a line of the Kernel's. When the output goes into a pipe or a file, the lines are whole.

An Order that SIA proposed ends with the same Order once more, as SIA's programs read it. The printed inbox leaves that out when
it says nothing that does not stand above it, and says so. `sia inbox --json` always has it.

A request to change an approved Order shows the change in its place, before the reason. The Kernel compares the texts
itself, line by line:

```
What changes in the approved text, as the Kernel compared the two:
5 lines stay as they are.
    │ ## Done when
    │ - The list opens.
out │ - It prints on paper.
 in │ - It opens on a phone too.
    │ 
6 lines stay as they are.
```

Lines that stay are left out only where nothing changes in their part of the Order. A line can say something of the lines
below it, as "Not needed now:" does, so all that stands under the same heading is there, but for the copy of SIA's draft
as data that an Order of SIA's own holds. The whole Order is there when the change could reach further than that: when an
HTML tag stands near it, when a code block begins or ends in it, or when the Order has a footnote or the address of a link
on a line of its own. When somebody edited the Order after it was approved, there are two comparisons: with the approved
text, and with the one that stands there now. The whole new text follows below.

A yes covers what the item shows. An item that approves Orders holds each one's title and whole text, and an Order that
changed since is not locked: you are asked again, with the text it has now. What the item says of a yes, of a no and of
who may answer goes by your settings as they are now. A yes to an Order that changes the Kernel, for example, only starts
the work, and the item says whether the finished change needs another approval (`kernel_line`).

Where [the keeper](#what-sia-would-answer) is on, what waits for your yes or no also says what SIA would answer, and why:

```
SIA would say no.
│ The list would stop after ten entries. That hides what you asked to see.
```

What you could not see is written out, in the inbox only: a character such as `\u202e`, a long run of blanks as
`[60 blank characters]`, a pile of accents on one letter as `[300 accents]`. The record keeps the text as it was asked.

A damaged record shows as "Item 12 could not be read", with the record as it is, among the other items. It can hold a no of
yours, so while it is there SIA takes no answer and uses none: `sia accept`, `sia serve` and each Run that asks stop. The
command line and the inbox say which item in which file is damaged, and what is wrong with it. Do not take the record out:
SIA would then ask or decide that matter again, as if you had never answered it. "Repair a damaged record" below says how
to put it right.

A program reads `sia inbox --json`, never the printed inbox, where a question that AI wrote can look like another item.
It is one object with five lists, each made from the Kernel's records. In a field of one line, what AI wrote stands in
quote marks (“ ”); only `triage` and `why` hold nothing else and have none.

- `items` wait for you: `number` (0 for a damaged record without one that can be used), `kind`
  (`question` or `approval`), `run`, `order` (`#5`, `my-app#3` or null), `about`, `text`, and `triage`, SIA's
  first opinion. For an approval, `about` is the title and `text` is all below it. For a question, `text` starts with the
  title, and `about` is the Order or the request its Run works on, or empty.
  - `approval` says what a yes approves: `order`, `follow_up`, `split`, `spec`, `change`, `already_done` or `other`; null
    for a question.
  - `change` is what a change to an approved Order does to its text, as the Kernel compared the two; null for everything
    else. `text` does not repeat it. It is a list of one comparison, or of two when somebody edited the Order since: `of`
    is `approved` or `now`, the text it was compared with. `says` is what the Kernel says of the comparison. `lines` is
    the Order line by line, and empty only when the Kernel could not compare: show the whole text then.
    - `pieces` are the words of a line in order, each with `how` (`stays`, `out` or `in`) and `text`. Without those that
      go `out` the lines are the new text, without those that come `in` the old one. No word in them is the Kernel's.
    - `far` is true for a line that stays, in a part of the Order in which nothing changes. Fold away no other line.
  - `damaged` is true for a record that could not be read. It can still have its number. Offer no answer for it.
  - `marked` is true: each line in `text` that AI wrote starts with "│ ". Without it, as from an older Kernel, "│ " in
    a text means nothing, because AI can write it too.
- `decided`: what SIA decided by itself, the latest 10.
- `handed_up`: what the keeper, or the Kernel, wants you to look at, with `text` and `marked` as above. `order` names the Order that
  waits for your yes or no, such as `#12`, and `why` says why it was left to you, in the keeper's own words when `by` is `keeper`.
  About anything else `order` is null and `why` is empty.
- `approved_past_screen`: Orders the keeper approved although the word screen stopped them, the latest 10.
- `advice`: what SIA would answer, one for each thing that waits and has it. `item` is the number in `items`, or `order`
  names an Order without a yes that is no item, such as `#12`; the other one is null. `answer` is `yes` or `no`, `why`
  the reason in SIA's words, `at` the time. `title` is what the answer is about: the `about` of the item, or the title that the
  Order had when SIA read it. That can be a newer one than you show. `alone` is empty, or says why this one needs a look of
  your own: do not offer to answer it together with others in one click. `sia approve` compares the text of an Order with the
  latest answer only, so before you send a yes, compare what you showed with what is here now.

### How SIA stands

`sia status` takes at most 30 lines, however many Runs a home has:

```
2 things wait for you, 1 Run is at work, 4 Orders are in line.

Waits for you
  sia answer 1 "..."  Answer this question about Order #12 “Fix the parser”? “Which colour?”
  sia resume 4        Run 4 reached its limit, so raise the limit first: #8 “Speed up the search”

At work
  #14  “Add a --json flag”  Run 6, at Review, 12 min, now runs a command, for 4 min

In line (3 of 4)
  #17  “Write the reasons into the summary”  you put it first
  #15  “Say how long a Run took”
  #16  “Sort the list by date”

Held up, and what to do
  sia unpause  You paused new work 5 min ago (away until Monday)

Lately
  #11  “Add a --version flag”          done, 41 min ago

More: `sia status <Order or Run>` tells about one, `sia status --all` about everything.
```

- On the left is the command that settles a thing, or the Order it is about. `wait` means that SIA goes on by itself.
- `(3 of 4)` says that there are more than fit. A part that has nothing is left out, and one that SIA cannot read says so.
- An Order that fails after Review has judged its change is tried once more by itself. The new Run begins with that change and
  with what Review said of it last, and you are not asked again what you answered already. `sia order hold` stops that.
- When that fails too, the Order waits for you until you approve it again, hold it, drop it or close its issue. It waits after
  the first failure when Review had not judged its change, or not again since the Kernel sent it back, when it changes the
  Kernel, when you have to do something first, such as repair the project's tests, or when its text on GitHub is not the one
  that you approved.
- A Run that you approve after that begins with the last change that Review judged, too. Any Run begins from nothing when there is
  none, and when another change to SIA's own part came in while that one was made, as it could take that out again.
- It does not ask GitHub. Of the issues there it knows those that failed. One without a yes for another reason is not in it, while one
  of the local queue is. A failed one that you close on GitHub goes when SIA looks there again.

### What a finished Order changed

`sia changes` takes an Order or a Run, as `sia status` does:

```
#12 “Fix the parser”: 3 files changed, 41 lines added and 7 removed, in Run 34.

  new      src/parse.py  +38
  changed  src/app.py    +3 -5
  deleted  src/old.py    -2

=== src/parse.py ===
@@ -0,0 +1,38 @@
+import re
...
```

- Of an Order it shows the Run that delivered it, else the one whose finished change waits for you to merge it.
- It reads the change from the Kernel's own storage: the versions of SIA's own part, and SIA's copy of a project. It needs no
  GitHub and no workspace. A change to SIA's Kernel is on GitHub, so it gives the address of the pull request.
- It tells about at most 100 files. Of one file it shows the first 500 lines or 30,000 characters of the diff, and 300,000
  characters of all files together. It says where it cuts. The counts are always those of the whole change.
- Characters that you cannot see, or that would act on your terminal, are written out, such as `\x1b` or `\u202e`.
- When there is nothing to show, it says why.

`sia changes 12 --json` gives the same to a program:

```json
{"run": "a-0034", "order": "#12", "more": 0, "files": [
  {"path": "src/app.py", "how": "changed", "plus": 3, "minus": 5, "diff": "@@ -1,9 +1,7 @@\n import re\n...", "cut": false}]}
```

- `how` is `new`, `changed` or `deleted`. `plus` and `minus` are null for a file that is not text.
- `diff` starts at its first `@@`. When a file became a program or a link, or is no longer one, a line such as `new mode 100755`
  stands before that, also for a file that is not text. For any other such file `diff` is null. `cut` is true when the diff goes on.
  `more` counts the files that are left out.
- `why` is there only when there is nothing to show, and says why. `files` is empty then. `run` and `order` are null when no Run
  worked on it, and `order` also when the Run has no Order.

### Repair a damaged record

The message names the file, the item and what is missing or wrong in it.

1. Run `sia stop`, and make a copy of the file.
2. Open the file in a text editor and find the record. `sia inbox` shows it as it stands there.
3. Put back what is missing. `decision-log.jsonl` in the same folder has a line for each time an item was asked, answered or
   withdrawn, so search it for the item's number or its words.

   | Field | What belongs there |
   | --- | --- |
   | `number` | The item's number, from the log. No other record has it. |
   | `kind` | `"question"` or `"approval"` |
   | `status` | `"answered"` if the log has an answer to this number, `"withdrawn"` if it says so, or else `"open"` |
   | `approved` | For an approval you answered: `true` if the log says `accept`, `false` if it says `reject` |
   | `answer` | For a question you answered: your words, the `text` in the log |
   | `key` | The name by which the Run finds its answer. The record of the same request in `triage.json`, in the same folder, has it. For what SIA asked when it looked for its next work, `kernel/state/attempts/<attempt>.json` has it. |

4. Run `sia inbox`. When the message is gone, run `sia serve` again.

If you cannot find the `key`, first abandon the Run that asked, unless it has ended (`sia abandon <number>`; `attempt` names
it), so that it never asks again. Then write any words there that no other record has.

## Change your mind

These work on GitHub and in the local queue, while `sia serve` runs and while it does not. `<N>` is written as for
`sia approve`.

- `sia order drop <N>`: SIA does not do this Order. If a Run works on it, that Run stops and is given up; its workspace is
  kept. The Order is closed as not planned. If the Run's change is in already, SIA says so and does not close the Order.
  An approved Order that waited for this one waits no longer.
- `sia order hold <N>`: SIA leaves this Order alone, also one that you have not approved. If a Run works on it, that Run
  stops and is kept, and `sia resume <Run>` goes on with it. Otherwise `sia approve <N>` has it done.
- `sia order back <N>`: a closed Order is open again and waits for your yes. One that SIA did stays closed: open a new
  Order to change it.
- `sia order first <N>`: SIA takes this approved Order before the others. Of two, the one you named last goes first. It
  still waits for a seat, and for the Orders that it depends on.
- `sia pause` starts nothing new: no Order, no picking, and no yes from the keeper to a new Order. What is in work goes
  on to its end, and you can still answer and approve. It lasts until `sia unpause`, also when SIA starts again. A Kernel
  from before this command does not know it: after `sia switch-kernel --back` to one, approved Orders start.

Your later word counts. Once you hold, drop or bring back an Order, a yes that you gave in the inbox before that starts
nothing, and neither does one that SIA gave by itself. That lasts until you say yes again, also when the
Order is closed and somebody opens it again on GitHub.

If GitHub does not answer, SIA still keeps its hands off the Order. It says what is not done yet, and the same command
again does the rest. `sia status` shows the Orders you hold, those you put first, and your pause. For a program that reads
the records: `held` and `first` in the Order's entry in `items.json` hold the time, and so does `no`, your last hold, drop
or back while you have not said yes since. `failed` there says that the Order failed and waits for you. `again` names the Run
that failed while SIA tries the Order once more by itself. The label `sia-failed` on GitHub tells people that it waits for you. It
can come late, and SIA never goes by it against your yes.
`kernel/state/paused.json` is there while your pause lasts.

## Keep it running

- `sia service start` has launchd (macOS) or systemd (Linux) run `sia serve` in the background, and start it again after a
  crash or whatever else ended it, and when you log in after a reboot. It says whether SIA works, or why it does not. After
  `sia stop` SIA stays stopped, across a reboot too, until `sia service start`. The first start writes the job, with the `PATH`
  and proxy settings of your terminal. A later one leaves it as it is, unless the job names a Python or a SIA that is gone.
  `sia service install` writes it anew, and `sia service uninstall` stops SIA and takes the job away.
- When the login of a program stops working, or its model service refuses the key or turns down even one word, SIA tells you
  once, with the command that repairs it, such as `sia claude-login`. It starts nothing with that program until then. The
  other programs work on, and a Run that stopped for the login keeps its place. SIA looks at the login again every five
  minutes, when it starts, and before a Run that you resume by hand. Once it works, new work and the stopped Runs go on by
  themselves.
  For Codex and MiniMax Code a look only finds that somebody is signed in. SIA then lets the work try, and goes on naming
  the login until a call goes through. While the calls are refused, SIA waits longer each time, up to an hour. It does the
  same with a model that answers the look and refuses the work. A new key or a new sign-in counts at once. SIA tells you
  once that the login works again: after your repair, or when a call has gone through.
- A Run stopped by a crash, the service manager or GitHub not answering resumes by itself while `sia serve` runs, up to 3
  times. When its model service is down or does not have the model, it tries again for as long as that takes, at most half
  an hour after the last try. SIA tells you after the third try, and once a day at most. A used-up credit is waited for like a
  used-up plan, and SIA tells you once. A Run you stopped waits for you.
- A Run that reaches one of your `limits`, such as its time, waits for you too. SIA tells you once, with the command that has it go
  on after you raised that limit, and the one that gives it up. New work goes on meanwhile.
- When a program breaks off a step with an error, SIA does that step once more. When it does so twice at the same step,
  the Run fails. When Cursor, Claude Code or Antigravity says that the model's reply grew too long, the step goes on where it
  was, up to three times.
- The guard rolls back a new Kernel that does not come up. Work that was under way goes on with the Kernel before. Install the
  guard from the terminal where you start `sia serve`, because the job keeps that terminal's `PATH` and proxy settings:

  ```bash
  python3 ~/.local/share/sia/guard install --home ~/sia-home
  python3 ~/sia-home/kernel/guard launchd --home ~/sia-home
  ```

  The guard in your home is a copy, and no update renews it. When it is not the one that came with your SIA, `sia switch-kernel` and
  `sia status` say so and print the command that renews it.
  In a clone that is not installed, the first path is the clone's own `guard` folder. The second command only prints a
  launchd job. Save it as a `.plist` file in `~/Library/LaunchAgents/` and load it with `launchctl`. On Linux, `systemd` in
  place of `launchd` prints a user service and timer.
  When SIA runs and the guard has not looked for more than five minutes, `sia status` says so, with when it last looked,
  and prints the command that prints its job again (`launchd`, or `systemd` on Linux). Save and load the job as above.
  After the computer slept, this can show for up to a minute, until the next look.
- To stop everything at once, run `sia stop`. With the guard installed, `python3 ~/sia-home/kernel/guard stop
  --home ~/sia-home` ends every process of the home without any Kernel code. SIA then starts only after the same command with
  `resume` in place of `stop`.
- What a Run does gives way to the other programs on the computer, while `sia serve` keeps its own priority.
- On macOS, a program that crashes in the sandbox opens no window and leaves no crash report. Google Chrome is one, because
  the sandbox does not let it start. Whoever started the program in there hears how it ended. The process of SIA that starts a
  sandbox leaves no crash report either, nor do `git` and the other programs that it starts afterwards.

### Tidy

Each Run keeps its copies of the project, and those of a few hundred Runs take gigabytes. So SIA deletes the copies of Runs that
succeeded and ended more than 14 days ago. It looks for them by itself each time it has worked on a Run, and before it says that
the disk is too full for new work. For each such Run it deletes:

- `work/<Run>` and `work/<Run>-<something>`, its copies of the project. `work/<Run>-before-<time>` stays, because
  nobody can tell what is in it;
- `run/<Run>`, the homes of its programs with their conversations;
- `kernel/state/baselines/<Run>` and `kernel/state/baselines/<Run>-<something>`, what a check compares with.

Everything else stays. That is the record and the logs, so `sia status`, the page and the keeper still know what was done; the
copies of Runs that failed, as a new try of the same Order begins with them, or were given up; and any folder that has no record,
or is a link. What you want to keep from one of these folders, copy to another place.

`sia tidy --days N` does it at once and for another number of days, for example when that made too little room. It says how many of
these Runs still have copies and how much space they take, names the ten largest, and asks once. `--yes` deletes without asking.
Ctrl+C ends it at any moment, and the next time deletes the rest. A folder that cannot be deleted is named at the end with the
reason. The command exits with 1 then, with 2 when there was no terminal to ask in, and with 3 when you stopped it.

## Where things are

| Path under `$SIA_HOME` | What it holds |
|---|---|
| `kernel/config.json` | The Kernel config. Only you write it |
| `kernel/records/events.jsonl` | Every event of every Run, append only; `summary.md` beside it in plain words |
| `kernel/runs/<Run>/` | The full log of each call of a program |
| `kernel/state/token-log/<day>.jsonl` | What each answer of the model took: when it began and ended (`from`, `to`), the Run and the role that asked, and its tokens. While a long answer comes, a line every 10 seconds says about how much of it is written (`output` alone). Of the lines with one `from` the last one counts. A program that has its own way to its model, such as Claude Code, gives one line for each call, once it is over. The page draws its meters from this. The eight newest files stay |
| `work/<Run>/` | The Run's workspace: one folder for the change and one for its review. After a try of the Order that failed also `last-try/`, with that one's change and what Review said of it. When an open pull request names the Order, or the Order names it, `pull-request/` with its change and its text |
| `run/<Run>/` | The state folders of its sessions and checks. When a call is over its conversation stays, and the rest (program copies, caches, temp files) is deleted |
| `kernel/state/projects/<name>/local.git` | A local project's repository, where merged results land |

## Config

`$SIA_HOME/kernel/config.json` is one JSON object. While `sia serve` runs it rereads the file; if the new file
is wrong it keeps the old one and records `config_reload_failed`. A file that is right can still leave SIA unable to
start a Run, for example when it names a program that is not set up here, or allows a public repository while agents can
read the keychain. `sia status` then says why, and SIA goes on by itself once that is put right. The exact rules are in
`kernel/limits.py` and the modules it names.

| Key | Default | What it sets |
|---|---|---|
| `limits` | required | `per_attempt_minutes` and `per_attempt_usd` for each Run |
| `agent.slots` | required | Per seat, the `implementer` and `reviewer` program: `claude-code`, `codex`, `opencode` (Linux only), `mcode`, `cursor` or `antigravity` |
| `parallel_attempts` | 1 | How many Runs at once, 1 or more |
| `network` | required | `{"proxy": "http://HOST:PORT"}`, or `{"proxy": null}` for a direct connection |
| `github` | required | Where SIA's own Orders are: `{"kind": "local"}`, this computer, or `{"kind": "gh", "repo": "<owner>/<repo>"}`, [issues there](#orders-on-github) |
| `merge_projects` | true; `sia init` writes false | Merge a GitHub project's pull request once its checks pass; false opens it and stops. Until you merge it, the project's next Order starts without it, so two Orders that change the same file conflict. Projects only: SIA's own part still merges its versions into its own branch. A local project's result lands in the Kernel's copy, and `sia project bring` brings it into your folder |
| `decision_maker` | required | `{"kind": "cli"}`: questions go to `sia inbox` |
| `tools` | found on `PATH` | Absolute paths for `claude-code`, `codex`, `cursor`, `antigravity`, `gh` |
| `call_timeout_seconds` | 1800 | One call of a program |
| `checks_timeout_seconds` | 600 | The check command |
| `plan_limits` | 80 calls | `{"<program>": {"per_attempt_calls": N}}` |
| `mcode` | none | Required when a seat uses `mcode`: `node`, `cli`, `data_dir`, `model`, and `max_steps` (60); see below |
| `cursor` | none | Required when a seat uses `cursor`: `base_url`, `key_file`, `limits` (`per_call`, `per_run`, `per_day`); optional `model`; see below |
| `antigravity` | none | Required when a seat uses `antigravity`: the same settings as `cursor`; see below |
| `pause_after_failures` | 5 | Failed Runs in a row before a program's new work pauses; a Run paused because its model service is down counts once |
| `self_resume` | on | Resuming by itself after a crash, a restart, or GitHub or a model service not answering; `{"enabled": false}` turns it off. For the model service `max_per_run` (3) is no limit, unless it is 0: after so many tries SIA tells you, and goes on |
| `projects` | none | Written by `sia project`; see the [Line guide](build-your-own-line.md). `"public": "<owner>/<repo>"` at a project: [everyone may read what SIA writes there](#a-project-on-github). `"packages": ["registry.npmjs.org"]`: [the hosts it installs packages from on Linux](#packages-on-linux). `"saves": true` at a folder: [SIA makes the commits there](#when-sia-makes-the-commits) |
| `line` | SIA's default Line | The installed Line for projects that name none; set by hand |
| `picking`, `keeper`, `kernel_line` | off | [SIA picking its own work](#let-sia-pick-its-own-work), the keeper, SIA changing its own Kernel (on a Mac only) |
| `decision_maker.triage` | off | SIA's first opinion on follow-up Orders and on questions: `shadow` to see it, `on` to let SIA decide by it. `{"labels": "on", "questions": "on", "projects": "off"}` sets each alone; `projects` is for the follow-up Orders of a project with a queue of its own |

## Let SIA pick its own work

It is off in a new home. To turn it on, set `"picking": {"enabled": true}` in the Kernel config, then restart
`sia serve`.

- When the queue is empty, SIA picks: AI writes at most 3 drafts of Orders for SIA's own part. SIA's own checks and the
  Kernel judge each one. A draft that passes waits in `sia inbox`, and nothing runs until you accept it.
- A new home works toward its own page, `docs/goal.md` in SIA's own part. In short: fix what this home's records
  show went wrong. To give SIA a goal of yours, open an Order that says what that page should say.
- Or keep the goal in a private GitHub repository: put a `GOAL.md` there and set `"goal_repo": "<owner>/<repo>"` under
  `picking`. SIA reads it each round, and asks its questions there.

## MiniMax Code as the worker

A seat may use `mcode`, MiniMax Code's CLI, as its `implementer` or `reviewer` (macOS only). It runs headless
(`mcode exec`), and the Kernel gives it what it gives the other programs: the sandbox, the prompt, the session to
resume, and the Kernel's own copies of the skills (the prompts say where the files are; the skills are not
installed as a plugin).

- **Install it where the sandbox can read it**: outside `/Users`, `/Volumes` and the temp folders. The npm layout
  (`npm install -g @minimax-ai/code`, run with a Node.js 24 or newer) works as it is; the official installer writes
  a marker into its own folder at every start, which the read-only sandbox refuses.
- **`mcode` in the Kernel config** names the two programs and the data directory: `{"node":
  "/opt/homebrew/opt/node@24/bin/node", "cli": "/opt/homebrew/lib/node_modules/@minimax-ai/code/cli.js",
  "data_dir": "<SIA home>/mcode-data", "model": "minimax/MiniMax-M4", "max_steps": 60}`.
- **The data directory is SIA's own MiniMax Code login** (`sia mcode-login`, once, in a terminal). It has to stay at
  one path: a login does not work when its directory is copied elsewhere. An instance reads and writes that one
  folder (it refreshes its login there, and its sessions, caches and logs live beside it); it never sees your own
  `~/.minimax`. Its `config.yaml` must set `permission: {nativeDelete: true}` (`sia mcode-login` writes it when it
  makes the directory): otherwise MiniMax Code moves what a Run deletes into a `.Trash` in the instance's home,
  which macOS makes undeletable and the Kernel then cannot wipe.
- **It reports no dollars and no plan usage**: the Run's dollar cap does not bind it; the time cap, the call
  timeout and `plan_limits` do. Every call starts with about 15,000 to 20,000 input tokens of system prompt and
  tool definitions.
- **Why a call failed is on its standard error**, which the Kernel does not read: the record says the status and the
  exit code. Exit code 3 (no login, a wrong model name) stops the Run as a login problem.

## Antigravity as the worker

A seat may use `antigravity`, Google's Antigravity for the command line (`agy`), so that a home works with Google's Gemini
models. It gets what Cursor gets: an instance of its own, the pstack copy as a plugin, the Kernel's gateway as its one way to a
model, limits in tokens, and the checks of `sia doctor`. [Cursor as the worker](#cursor-as-the-worker) says how that goes. This is
its own:

- **Install it**: `curl -fsSL https://antigravity.google/cli/install.sh | bash`. That puts `agy` into `~/.local/bin`,
  where the Kernel looks first. The Antigravity app does not bring it. An installed `agy` updates itself, but not while
  it works for SIA.
- **The key**: Google gives you one at https://aistudio.google.com/apikey. `sia antigravity-login` asks for the key and
  the model, has the model answer with one word, and then stores both. SIA puts the key into each request itself.
  `agy` gets a key that is none.
- **The model**: SIA asks Google which models it has for your key, and offers `gemini-4-hydrogen`, `gemini-3.8-flash` and
  `gemini-3.6-flash` of them. Enter takes the first that answers. SIA waits 45 seconds for one while there is another to ask.
  You can also type a name, such as `gemini-4-neon`. [Google's list of prices](https://ai.google.dev/gemini-api/docs/pricing)
  says what each costs, and which ones need billing.
- **The models that `agy` knows**: it works only with these, and Google's service has more. Version 1.6.6 knows
  `gemini-4-neon`, `gemini-4-hydrogen`, `gemini-4-carbon`, `gemini-4-argon`, `gemini-3.8-flash`, `gemini-3.7-flash`,
  `gemini-3.6-flash` and `gemini-3.1-pro`. When you name another, `sia antigravity-login` and `sia doctor` say so and list
  those that your `agy` knows. After `agy update` it may know more. A name may end in how hard the model shall think: `-low`,
  `-medium`, `-high` or `-xhigh`, as in `gemini-4-hydrogen-high`. Not every model has all four. Without one, `agy` takes what
  Google chose.
- **What Google charges**: with billing you pay for what you use. A key without billing costs nothing, but it is not enough
  to work with. In December 2026 people reported about 20 requests a day for each model, and three small Runs of one project
  took 24, 35 and 37 requests, with another program and model. https://aistudio.google.com/rate-limit shows what your key may
  do. Google may also use what is sent with such a key to improve its products. When a day's use is up, SIA starts
  nothing new with it until midnight in California, when Google counts anew. When the credit you paid in is used up, or a
  limit you set on your spending at Google is reached, SIA tries again every ten minutes until you have changed that.
- **Your Google account is no way in.** Antigravity keeps that login in the login keychain, which also holds other
  logins of yours, so no instance of Antigravity may read it. SIA does not take it out for them either: Google's terms
  allow no other program to use it.
- **The way to Google** goes through the proxy that `network` names, when it names one. The proxy learns the name of
  Google's service and nothing of the key or the work, because the connection is encrypted from SIA to Google. Cursor's
  model service is still reached directly. When `sia antigravity-login` cannot connect, it asks for a proxy, and stores that one
  in `network` once the model has answered through it.
- **Commands** go through a tool of SIA's (`mcp_sia_run`), and `agy`'s own is switched off. It opens a terminal for each
  command, and the macOS sandbox closes terminals. A command gets no terminal and no input. It may take ten minutes, or
  up to two hours when the agent asks for them, and it may print 256 MB. Of a long output the model sees both ends.
- **What `agy` would tell Google about its use** stays here. It tries to send that at each start. On macOS SIA starts it
  with a proxy that leads nowhere, and only its commands get the one that `network` names. On Linux it has no network.
- **A project's own `.agents` folder** (its hooks and tool servers) and its `AGENTS.md` work while a change is made, inside the
  sandbox. When a change is reviewed, `agy` starts one folder above it, so nothing in the change starts by itself.
- **`antigravity` in the Kernel config** has the fields of `cursor`, and `sia antigravity-login` writes it. `base_url`
  is `https://generativelanguage.googleapis.com`.
- **On Linux** it is experimental, as Claude Code is: it needs `"linux": {"experimental": ["antigravity"]}` in the
  config and `kernel.yama.ptrace_scope` set to 1 or more. It has not run there yet.
- **What has been tried**: on 30 December 2026, `agy` 1.6.6 on a Mac, with a script in the place of Google's model. A new
  home went from `sia start` to a merged first Order. A home made for Cursor changed over by the one command, and its next
  Order was done the same way. A refused key, a proxy that did not answer, a quota that is used up, a connection that broke and
  an answer that grew too long ended as they should. No Gemini model has answered it in SIA yet.

## Cursor as the worker

A new home's seat uses `cursor`, Cursor's own program (`cursor-agent`), as its `implementer` and `reviewer`, on macOS and
Linux. It runs
headless (`cursor-agent -p`), and the Kernel gives it what it gives the other programs: the sandbox, the prompt, the
session to resume, and the Kernel's own copies of the skills (the prompts say where the files are, and pstack is loaded
as a plugin it finds by itself).

- **Install it**: `curl -fsSL https://x.ai/cli/unified/install.sh | bash`. It needs no account and no Node.js. It installs
  `agent-host`, one native program that calls itself grok, and links `cursor-agent` to it. The command line from
  `cursor.com/install` is another program with the same name: a script that takes other options and asks for a Cursor
  login. SIA cannot run that one, and the two can be installed side by side. The Kernel looks for `agent-host` and then `cursor-agent` in `~/.local/bin`, and
  last for `cursor-agent` on its `PATH`; to use another file, name it in the Kernel config as `"tools": {"cursor":
  "/absolute/path"}`. The installer's own place works even though the sandbox hides your home folder, because a native
  program gets a read rule for that one file.
- **Where `x.ai` cannot be reached**, take the same script from its mirror:
  `curl -fsSL https://storage.googleapis.com/grok-build-public-artifacts/cli/unified/install.sh | bash`. It tries `x.ai`
  first and goes to the mirror by itself. On a network that drops `x.ai` without an answer, that takes some minutes.
- **Disk**: the program unpacks itself for each call, about 400 MB in the instance's home. SIA deletes that when the call is
  over. `sia doctor` fails under 2 GB free. While SIA runs, it starts nothing new under 2 GB and says so in `sia status`. What is
  at work goes on, and new work starts by itself once there is more.
- **`cursor` in the Kernel config** names the model endpoint, the key file, the model and three token limits, and may name
  a model per role: `{"base_url": "https://HOST/v1", "key_file": "/absolute/path/model.key",
  "model": "model-a", "models": {"reviewer": "model-b"},
  "limits": {"per_call": N, "per_run": N, "per_day": N}}`. `sia cursor-login` writes it, all but `models`. Each limit is a
  whole number of tokens above 0, and tokens the service read from its cache count too. `per_day` counts what this program
  used that day, and nothing of another program. The Kernel connects to the
  endpoint directly, over `https` only, and never through a proxy.
  A config from before `sia cursor-login` may leave `model` out; it is then `MiniMax-M4`. `models` is optional. It is an object whose keys are role names and whose values
  are model names, and the Kernel knows the roles `implementer`, `reviewer`, `triage` and `keeper`. A call in a role
  named there asks for that model, and a role left out uses `model`, except `keeper` (see below). A model name, for `model` and for each value in
  `models`, is 1 to 128 characters with no spaces, quotes, backslashes or control characters. The name is written into
  the instance's `config.toml` as it is, under the table `[model.minimax-m4]`, so an endpoint that does not serve it
  refuses the call. `-m` still names `minimax-m4`.
- **The key does not go into the instance**: Cursor has no login of its own. Its model is the one `cursor.models` names
  for the role, or `cursor.model` for a role left out, through the Kernel's gateway, which reads `key_file` outside the
  sandbox and puts the real key into the request itself. What the instance gets is its own `GROK_HOME` with a
  `config.toml` the Kernel writes before each call: the gateway's address inside the sandbox and a key that is none.
  So `key_file` has to be where no instance can read it: a regular file you own with mode 600, no symbolic link,
  in a folder the sandbox hides (in the SIA home only under `kernel/`). `sia cursor-login` writes each key to a new file,
  `kernel/credentials/cursor-key-...`, names it in the config once the model answered with it, and removes the ones
  it wrote before. A key file of your own stays where it is.
- **Its file tools** never write a few folders of your machine, one of them in `/tmp`, and look up where each one is before
  they write anything. When the sandbox forbids the look they refuse every write. So on macOS Cursor's sandbox answers that
  `/private/tmp` is not there. Nothing in it can be read or written, as for every other program.
- **What the service says** reaches a record or your terminal on one line and without terminal codes. When it shows a
  part of the key, even a masked one, SIA leaves the words out. SIA does not follow a redirect: `base_url` has to be the
  final address. A count of tokens that no single request can reach is not believed.
- **`sia doctor` asks once for each model that the config names** (one for `triage` or `keeper` that fails is a note,
  as Orders go on without it), then has the program itself answer one word in the
  sandbox, once with each model that an Order needs. So it can tell a fault of the service from a wrong setting and from
  a program that is too old or another one, and names the fix for each. With the day's limit used up it asks nothing and
  says so.
- **The pstack skills load as a plugin**: `cursor-agent` has no `--plugin-dir` like Claude Code, so before each call the
  Kernel copies its own pstack copy into the instance's `GROK_HOME` (`.grok/installed-plugins/`), registers it there
  and enables it in `config.toml`. The instance then finds those skills by itself, and its prompt names this copy: the
  sandbox keeps Cursor's file reader from opening the Kernel's. Nothing is downloaded, and the copy
  the Kernel holds is checked before every call. Cursor uses only the `poteto-mode` guide from that plugin and never
  `mattpocock-skills`: `cursor_prompt` drops a leading `/mattpocock-skills:<skill>` command (keeping its text), removes
  `mattpocock-skills` lines and the `docs/harness/claude-code.md` reference, and `CURSOR_PREAMBLE` starts a new session
  with the pstack `poteto-mode` guide. Other programs keep their skill copies as before.
- **It reports no dollars and no plan usage**: the Run's dollar cap does not bind it; the time cap, the call timeout,
  `plan_limits.cursor` and the token limits in `cursor.limits` do. When a call fails, the record gives the reason in
  Cursor's own last report on its standard error. That report never pauses a Run; what the endpoint answers does. An
  HTTP 401 is a login stop: the service refused the key. Cursor then gets no new work, and `sia status` and `sia inbox`
  name `sia cursor-login`, which takes a new key; see [Keep it running](#keep-it-running). SIA asks the model
  that was refused for one word every five minutes, and at once when the key file or the config was written. A 401 or 403
  says that the key is still refused. When the service does not answer, SIA tells you both: the key was refused, and
  nobody could tell since. Once the word does not fail for the key any more, SIA goes on by itself. In a call, an HTTP 500 or above,
  or no answer, means the model service is down: the Run pauses and tries again, as often as it takes. An HTTP 402, or an
  error code that says that the credit does not cover the request, is a used-up plan: SIA tries again every ten minutes.
  An answer with the error code `model_not_found` means the endpoint does not have the model, whatever the status: the Run
  pauses at once, and Cursor's seats get no new work. Name another model or endpoint in the `cursor` section and both go on
  by themselves. SIA also asks for that model again now and then, in case it comes back. Any other refusal, such as an
  HTTP 400, or a web page in the place of an answer, counts against the work only when the model still answers one word. When
  that fails in the same way, it is a login stop: your account there may be closed, or `cursor.base_url` may be wrong.

### What SIA would answer

Where `keeper.mode` is `on` or `shadow`, SIA also says what it would answer to each thing that waits for your yes or no: an
item of `sia inbox` that asks you to approve something, an Order that failed, and an Order without a yes. It says why in
one or two sentences. You still decide: no setting makes an answer of it. Questions of a Run, stopped Runs, changes in
`sia kernel-pending` and what waits in the queue of another project have none.

It takes one more call of the keeper's program or model when something new waits, for up to ten things. SIA asks again about
what still waits when its answer is more than six hours old and SIA has finished an Order since: that work can have changed
the answer. The old answer stays until the new one is there. When no answer comes that can be read, SIA asks again, at most
three times for each text; `sia keeper report` says what came of it. When the model does not answer at all, SIA asks less and
less often, after one interval at first and once a day at last, until an answer comes. What is new is asked about at once. In a
home without a keeper nothing is asked.

When somebody edits an Order on GitHub, SIA sees it at the keeper's next look: after up to `keeper.interval_minutes`, or
longer while you have paused new work or the keeper's model cannot be asked. Until then the inbox shows what SIA said about
the old text. A yes looks at the text itself. If that is another one than SIA's latest answer is about, `sia approve` says so
and approves nothing; read the Order again, and if you still want it, run the command again. SIA does not know which answer
you read: when a newer one is there by then, your yes counts for the new text.

An Order that failed or was handed up stands in the inbox with the title that it had then. When it has another title on
GitHub by now, the answer names it: `SIA would say yes to “Send the list to every visitor”.`

### A model as the keeper

The keeper needs a program that can be limited to a list of tools, which today is Claude Code. A home without one can
have a model judge instead: the Kernel sends it one request with no tools and checks its answer as it checks the
keeper's. You choose that model. Until `cursor.models.keeper` names one, `sia status` says the keeper cannot run.

1. Try the model on eight test Orders. This makes one real call, judges no real Order and changes nothing in the home.
   Run it in the Kernel's repository:
   `SIA_LIVE=1 SIA_JUDGE=<model> SIA_HOME=<home> python3 -m unittest tests.test_live_screen -v`
2. In the Kernel config set `"keeper": {"mode": "on", "allow": [], "orders": "advise"}`, keeping the other `keeper`
   keys. **Do this before step 3**: with `"orders": "act"` the model approves Orders from its first round. `advise`
   covers Orders only. What `allow` lists (`unpause`, `resume`, `close_issue`: all three when it is left out) is done as
   soon as the model proposes it and the Kernel's check passes, so leave it empty while you try.
3. Name the model: `"models": {"keeper": "<model>"}` in the `cursor` section, beside the roles already there.
   `sia serve` picks it up without a restart.
4. Decide the Orders yourself as before, and compare: `sia keeper report` counts the verdicts of each model and how
   often you decided the same.
5. When you trust it, set `"orders": "act"`, and list in `allow` what else it may do. An Order it judged in advise is not
   judged again; you decide that one.

**To stop it**, remove `keeper` from `cursor.models`, or set `keeper.mode` to `"off"`. Do not empty the name: `""` is a
config error, so a running `sia serve` keeps the config it last read and **the model goes on judging**. `sia status` then
says the config is wrong, and SIA does not start with it.

A used-up credit at the endpoint (HTTP 402) is waited for like a used-up plan.
If the endpoint turns the request down (a mistyped model name, a closed account, a request too long for the model), no
Order is judged and `sia status --all` says why. The keeper tries three times, waiting longer and sending fewer Orders each
time (10, 3, then 1), then tells you in `sia inbox` and stops. It starts again, at the next interval, when you correct
`cursor.models.keeper` or `cursor.base_url`, when another Order is waiting, or when you decide or close the first one
waiting. It cannot see that an account was opened again: after that, use one of these.

If the model wraps its answer in a code fence or prints its thinking, the answer is not plain JSON and every Order goes
to you: choose another model.

## A project on GitHub

Connect your repository, and each finished Order becomes a pull request there. You need [`gh`](https://cli.github.com), logged in
with `gh auth login`, and nothing else: no second repository, and no change to the config. **Connect a Project…** on SIA's
page does it, with your repositories in a list, and **Ask for Something…** there files your first Order. In a terminal:

```bash
sia project onboard <owner>/my-app --check "npm ci && npm test"
sia order add --project my-app --title "Say hello" --body-file order.md
sia approve 1
sia serve --until-idle
```

- `order.md` says in your words what you want, and how one can see that it is done. `sia order add` prints the number for
  `sia approve`. You do not need the last line where SIA [keeps running](#keep-it-running). On Linux, `npm ci` takes [one
  word from you](#packages-on-linux) first.
- Did you connect a folder of this project before? Then bring what SIA finished into it, push that, and type
  `sia project remove my-app` before the first line. Nothing is deleted.
- SIA works on the repository's default branch, unless you give `--branch`. It starts from the last commit on GitHub, so push
  first what it should have. A new SIA opens the pull request and leaves the merge to you (`merge_projects` under
  [Config](#config)).
- Its Orders are kept where SIA's own are. In a new SIA that is this computer, and only the branches and pull requests go to
  GitHub. Nobody can open such an Order there, so the pull request gives its number in words, without a link. In the text
  of one, `#12` is Order 12 of your SIA. An issue on GitHub is `<owner>/my-app#12`.
- With `--queue own` its Orders are issues in that repository. Open one there, and `sia approve my-app#3` approves number 3.
  `sia project queue my-app own` changes that later, and `sia project queue my-app sia` changes it back.
- Without `gh`, or without its login, `sia project onboard` changes nothing and says what repairs that.
- In that repository only its owner and the logins in `"trusted_authors": ["<login>", ...]` under `github` in the Kernel config
  count; the Kernel drops every issue and comment anyone else writes. In a repository an organization owns, list yourself
  there before SIA takes Orders from its issues, or begins with a pull request of yours. SIA's own pull requests need no
  entry.
- A project's repository is private, or you have said for it that everyone may read what SIA writes there: its branches and
  commits, its pull requests, and, where the Orders are issues there, the Orders that SIA writes or changes, its questions,
  your answers and its reasons. Say it with `sia project public <name> yes` and take it back with `no`. A `no` counts at
  once, also while another setting in the Kernel config is wrong. The word stands there as `"public": "<owner>/<repo>"` at
  the project and counts for the repository that it names, so when you change `repo`, say it again. It also needs
  `sia claude-login` where Claude Code works on a Mac, and what other people write there still does not count.
- Without that word SIA writes nothing in a public repository. It approves no Order for it and starts none, and
  `sia status` says so. When the repository turns public while a Run is at work, SIA stops at its next push, pull request
  or merge, because each of them asks GitHub first. For issues SIA keeps what GitHub said for one minute, so an issue, a
  comment or a label can still go out there in that minute.
- While SIA cannot read the Kernel config, or an entry in its list of projects is wrong, it writes nothing in a public
  repository. A Run that comes to its delivery then waits, says what is wrong there, and goes on by itself once you put that
  right.
- Before you say it, read a pull request that SIA made. It names the check command, the Run and, when your Orders are on GitHub,
  their repository. It also holds what the agents wrote, and that can name a path of your computer. SIA takes none of that
  out.
- The Kernel pushes, opens pull requests and merges as whatever account `gh` is logged in as. A separate GitHub
  account that can reach only SIA's repositories limits what a mistake can touch.

## Orders on GitHub

SIA's own Orders can be issues too. A [project on GitHub](#a-project-on-github) gets its pull requests without this.

Create a private repository yourself, for example `gh repo create <owner>/sia-orders --private`, and set
`"github": {"kind": "gh", "repo": "<owner>/sia-orders", "publish": false, "public": false}`. Open issues there
and approve them by number. Without `"publish": false` the Kernel also pushes each new version of SIA's own part
there as a pull request into a `sia-live` branch.

- A project that is a folder on your computer has no part in this section: SIA writes nothing about it on GitHub.
- An Order for a project on GitHub is then an issue here with the label `project:<name>`, unless that project's Orders are in its
  own repository.
- Make this change while no Order is open. The ones so far stay in the queue on this computer, and SIA looks for no work there
  any more. An Order for a project in a folder you write from then on with `sia order add --project <name>`.
- Only the repository's owner and the logins in `"trusted_authors": ["<login>", ...]` count; the Kernel drops
  every issue and comment anyone else writes. In a repository an organization owns, list yourself there.
- A public queue is opt-in: `"public": true`, and only with `sia claude-login` stored, because anyone can then
  put text in front of the AI.

## Upgrade

Read what is new in [CHANGELOG.md](../CHANGELOG.md). Then install SIA again, with the same line as the first time, and move
your home to it:

```bash
(d=$(mktemp -d) && cd "$d" && curl -fsSL https://codeload.github.com/William2333ZZ/sia/tar.gz/master | tar xz && sh sia-*/install.sh)
sia switch-kernel
sia --version
```

- Installing changes the program, not your home. A home that has done work has a Kernel of its own and keeps it until
  `sia switch-kernel` moves it. If the download breaks off, or the new copy does not start, nothing changes.
- `sia switch-kernel` copies the installed SIA into the home and checks that it starts with your config; if it would not,
  nothing changes. Runs in progress finish on the Kernel they started on. Run it once for each home.
- The line installs `master`. For one release, put its tag, `v<version>`, in place of `master` in the address. It works
  for releases after 0.2.0; the older ones have no `install.sh`.
- Switch first, then add config keys that only the new Kernel knows.

With a clone, `git pull` and `sh install.sh` do the same as the line. To take a version from the clone's history and
install nothing, run `git fetch --tags`, then `sia switch-kernel <tag> --repo <clone>`. If you run SIA from the clone as
`bin/sia`, do not `git pull` there before the home's first switch: until then the home runs the clone's own code, and a
pull would change the Kernel without that check.

To go back to the Kernel before, remove those keys, then:

```bash
sia switch-kernel --back
sia --version
```

Before you go back to 0.3.0 or older, take each [project on GitHub](#a-project-on-github) off with
`sia project remove <name>`, if your Orders are on your computer. Those Kernels would do its Orders in an empty copy of
their own, and nothing of it would reach GitHub. 0.4.0 only refuses its Orders.

Go back to 0.1.0 at the furthest. An older Kernel merges project pull requests again, whatever `merge_projects` says. The Kernel of
0.2.0 ignores a project's `public` and `packages`, so there you need not remove them. It writes nothing in a public
repository, and a Run for one stops at its first write. On Linux nothing installs a package there.

Two more things have versions of their own. SIA's own part, with the instructions for each station, follows the Kernel by itself
for as long as nobody changed it in your home: the first Run after a switch starts with the one that came with that Kernel. (The
Kernels of 0.1.0 and 0.2.0 do not know this: after you go back to one of them, the newer one stays in use.) Once a Run or you
changed it, it stays as it is until you type the command below. `sia versions` lists them.

| To change | Run | Note |
|---|---|---|
| SIA's own part | `sia switch-sia <commit> --repo <checkout>` | Refused while a Run is open; stop or finish it first. A release tag gives the version that release's new homes start from, and drops your home's own changes to that part. `--back` returns, and `sia rollback <version>` goes to any older version |
| A Line package | `sia line install <dir>` | New Runs use it; `sia line back <name>` returns |

## Releases

A release is a tag `v<version>` on `master`. `VERSION` in `kernel/kernels.py`, the newest heading of
[CHANGELOG.md](../CHANGELOG.md) and the newest release the README names are the same number; `tests.test_release`
checks it.
To cut one:

1. Run `bin/seed take`, then the tests it names, and commit. A new home now starts from the newest version of SIA's own
   part. When it is the newest already, nothing changes. When the newest is too young to trust, name an older one:
   `bin/seed take --version N`.
2. Move the page that `sia open` runs, `COMMIT` in `kernel/console.py`, when SIA console's `main` has something people
   should get. It runs as them, so read everything that changed since the commit named there, and run that repository's
   tests. Write the full hash, then try `sia open` on a `sia demo` home. Do the same between releases, at once, when the
   console fixes a security hole, or when a change to SIA breaks what the page reads.
   If the page looks different from the README's pictures, take them again: `node tools/pictures.js <folder>` in that
   repository writes all four for `docs/assets/`. Look at each, and see whether its text in both READMEs is still right.
3. Bump the three, with a CHANGELOG entry of a few lines.
4. Commit, then run `python3 tests/clean_home.py`. It looks at the commit, not at your folder, and stops at once when the
   seed there is not the newest version or not whole. For an older one, add `--seed-version N`. Then it follows the
   README, [Upgrade](#upgrade) and [Set up by hand](#set-up-by-hand) in a throwaway home and fails at the first step that
   does not work as written. It needs the network and a C compiler (`cc`).
5. Merge, then `git tag -a v<version> -m "SIA <version>"` on that commit and `git push origin v<version>`.
6. Make its page on GitHub: `gh release create v<version> --verify-tag --latest --title "SIA <version>" --notes-file <file>`.
   The file holds the words of the CHANGELOG entry, each item in one line, because GitHub keeps every line break there.

Not set up, and each needs the maintainer's own account or decision: a package on PyPI (an account and a
`pyproject.toml`), and CI that runs the clean-home check on macOS and Linux runners.

## Linux

Linux is experimental. On one real machine (Ubuntu 22.04, x86_64, bubblewrap 0.6.1, git 2.34) the whole test suite passes,
and Cursor works in the sandbox: it reads the pstack guide, edits files, reaches nothing but the Kernel's model gateway, leaves no
process and goes on with its session (`tests/test_live_cursor.py`). There a new home went from `sia start` to a merged
first Order with the real program and a scripted model, and `tests/clean_home.py`, which follows the README on a clean
home, passed. The whole matrix, `docs/linux/vm-test.sh`, has not run yet.

`bin/test` leaves out there what needs a Mac, and says why at each test: the sandbox and the keychain of macOS, SIA's changes
to its own Kernel, and a home of the very first Kernel. As on a Mac, tests with a real model or a real GitHub run only when
you ask for them.

- Install bubblewrap (`sudo apt-get install bubblewrap`). `sia doctor` checks that the sandbox starts and
  prints the fix when it does not, such as an AppArmor profile on Ubuntu 24.04. Containers are not supported.
- The sandbox has no network. List any read-only folder a Run needs, such as build tools, in `sandbox_read`. For a
  project whose tests install packages, see [Packages on Linux](#packages-on-linux).
- Cursor is what `sia start` sets up, as on macOS, with the same `cursor` section (see "Cursor as the worker"). Its
  installer needs no Node.js and no account.
- OpenCode runs with an `opencode` section in the config: the program's path, a model gateway's `https://`
  address, and a key file the Kernel reads outside the sandbox. The Kernel counts tokens against
  `opencode.limits` (`per_call`, `per_run`, `per_day`).
- Claude Code needs `"linux": {"experimental": ["claude-code"]}`, `sia claude-login`, and `kernel.yama.ptrace_scope`
  set to 1 or more. Through the Kernel's relay it reaches `api.anthropic.com` and the package hosts that you named for
  a project, and nothing else.
- Antigravity needs `"linux": {"experimental": ["antigravity"]}`, `sia antigravity-login` and the same `ptrace_scope`.
  It reaches the Kernel's gateway and nothing else.
- Codex and MiniMax Code do not run on Linux.
- SIA cannot change its own Kernel on Linux, because the sandbox that checks a finished change comes with macOS. Leave
  `kernel_line` off. An Order for such a change is refused before any work is done, and `sia status` says why when
  `kernel_line` is on.
- `sia service start` writes a systemd user service. Run `loginctl enable-linger $USER` so it keeps running
  after you log out.

### Packages on Linux

When the tests of a project install packages, as `npm ci && npm test` does, allow it for that project:

```bash
sia project packages my-app yes
sia project try my-app
```

- **Who gets it.** The project's test command, in `sia project try` and in each Run, and the agents that work on the
  project. SIA's own checks and other projects do not.
- **What is open.** The usual hosts of npm, Yarn, PyPI, crates.io, Go, RubyGems and Packagist, over HTTPS on port 443.
  The command prints each one.
- **What stays closed.** Every other host, this computer and its local network. A registry with an address in your
  local network stays closed too, also when you name it.
- **Another registry.** `sia project packages my-app yes registry.example.com` opens that host as well. When tests
  failed and had asked for a host that is closed, SIA names it with this command. A Run ends with that, because no
  agent can open a host. Go gets some modules from `storage.googleapis.com`, and Composer most packages from
  `api.github.com` and `codeload.github.com`. These are not open by themselves, because everybody can keep files there.
- **A host that you allowed and the tests do not reach.** SIA says why, such as an address in your local network,
  another port than 443, a name without an address, or a proxy that did not connect.
- **Fewer hosts.** The list is `projects.my-app.packages` in the [config](#config). Take out what you do not need.
- **To end it.** `sia project packages my-app no`. It counts for each program that starts from then on.

The sandbox tells programs of the way out by `HTTPS_PROXY`, which npm, Yarn, pnpm, pip, uv, Cargo, Go, Bundler and Composer
read. A program that ignores it finds no network. Agents can send what they can read to an open host, because a registry
also takes what somebody publishes: see [SECURITY.md](../SECURITY.md#what-it-does-not-stop).

On macOS programs in the sandbox reach the internet already, so there the command changes nothing.

## Remove SIA

Run `sia service uninstall` if you use the service, unload the guard's launchd job if you installed it, and delete
`$SIA_HOME`. If you used `sia open`, delete `~/.sia-open` and `~/.sia-console`, which can hold the chat of an older page. If
SIA is among your apps, delete it there too. Then take the program away:

```bash
sh ~/.local/share/sia/install.sh --remove
```

It removes `~/.local/share/sia` and the command, and the line that it added to your shell's start-up file. It keeps that
line when other programs are in `~/.local/bin`, because they need it too, and when you changed it. While a service still
starts SIA from that folder, it stops and changes nothing. It deletes no home. If you never installed SIA, delete your
clone.
