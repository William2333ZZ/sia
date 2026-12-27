# Changelog

On `master` since 0.2.0:

- **Security:** on macOS, a program in the sandbox could open your terminals. While it held one open it could take what
  you typed there and write on its screen. Now it reaches no terminal at all.
- **Security:** on macOS, a program in the sandbox could mount a file system over a folder of yours that it may not write.
  Now it can neither mount nor unmount.
- **Security:** what a model service says can no longer move your terminal's cursor, and its words are left out when they
  show a part of your key. The key is now also taken out of an answer that spells it in `\uXXXX` escapes.
- **Security:** a model service can no longer fill the day's tokens by reporting a count that no request can reach, nor
  keep SIA reading an answer without an end.
- `sia tidy` deletes the copies that Runs which succeeded and ended long ago keep: their work folders, the homes of
  their programs and their baselines. It names how many Runs and how much space first, and asks once; records, logs and
  everything else stay.
- `sia serve` stays up in every home until `sia stop`, and takes each Order that you approve. While it works it takes your
  answers, carries on by itself a Run that a crash cut off, and does the next Order while one waits for you. Before, a home
  with `parallel_attempts` at 1, as a new home has, had a loop that did none of these three, and that ended when nothing was
  left to do or when a Run waited. If you count on that end, in a script for example, use `sia serve --until-idle`.
  If you go back with `sia switch-kernel --back` while a Run works in such a home, SIA ends with that Run: type `sia serve`
  again.
- When a program breaks off in the middle of a step, because its model service turned one request down for example, SIA does that
  step once more. Before, the Run failed at once and lost all that it had done.
- With Claude Code a Run waits while the network is down or the model service has no room for it, and goes on by itself. Before,
  it failed.
- `sia service install`, picking and the keeper work with one seat too.
- On a Mac SIA starts again after `sia stop` also when you type its home with other capital letters than at the installation.
  Before, it stayed down with "Bootstrap failed: 5: Input/output error". The guard's stop and its rollback find the programs of
  such a home too.
- On a Mac the guard's stop ends an agent also when the SIA process that watched it had died. Before, it said that no process of
  this home was running, and the agent worked on until the next `sia` command. Where it cannot see which folder a program works
  in, it says that something may still be at work.
- In a home with the guard, `sia status` says of a Run that `sia stop` ended that you stopped it. Before, it named the guard's
  emergency stop. A Run that had crashed before goes on by itself once SIA is started again.
- After a restart of the computer SIA ends no program of yours that has the number of one of its own by now, and a Run that the
  restart cut off goes on by itself also when its number belongs to another program. SIA writes down when each of its programs
  began, and asks the system for it before it sends one a signal. This holds for Runs that begin on this version.
- The guard finds the programs of a home whose path has Chinese letters or accents also from its scheduled job.
- The instructions for each station follow an update by themselves in a home where nobody changed them, also in one that was set
  up with 0.1.0 or 0.2.0. Before, such a home kept those of its first day until you typed `sia switch-sia` with a clone at hand.
  What SIA or you changed there stays.
- The guard in your home is a copy, and no update of SIA renews it. For these repairs, renew it once. `sia switch-kernel` and
  `sia status` say now when it is not the one that came with your SIA, and print the command. Before, nothing did.
- A pull request of SIA calls nobody by name. Programs write about code there, and `@media` is somebody's account on GitHub,
  who then got a message from yours. The text now has a full-width @ in front of a name. Code in it stays as it is.
- What a Run does gives way to your own programs. When you and SIA both want the computer, you come first, and with nothing else to
  do a Run is as fast as before.
- `sia start` asks at its end whether SIA shall keep running in the background. After a yes, an Order that you approve needs
  no further command.
- `sia service start` starts SIA again after `sia stop`, also where the guard is installed. It answers once SIA works, or
  says why it does not. SIA's page has a button for it.
- Between `sia stop` and `sia service start` the later one counts, also while SIA still starts or stops. Before, SIA could
  forget a stop while it still checked its logins.
- A seat that names two programs goes on with one while the other has used up its plan. Before, only a home with one seat
  did that. When a used-up plan, failed Runs or a login keep `sia serve --until-idle` from every Order, it now says so, and
  exits with 3. When the set-up does, it says what to do, and exits with 2.
- In a new home Cursor does the work, on macOS and Linux. `sia start` asks for the model it works with: a service's base
  URL, a model's name, an API key and two token limits. It asks the model for one word before it stores anything.
  `sia cursor-login` does that step alone. For Claude Code, use `sia start --agent claude-code` or
  `sia init --agent claude-code`. A home you have keeps the program it works with.
- `sia doctor` has Cursor and OpenCode answer one word in the sandbox, and tries each model that the config names. Its fix depends
  on what is at fault: the settings, the service, the day's limit or the program. It had only read Cursor's settings, and
  had called OpenCode not installed. Where Cursor works it now notes less than 6 GB of free space.
- When the login of one of your programs stops working, SIA says so once, with the command that repairs it, and starts
  nothing with that program. The same holds for a key that its model service refuses. Your other programs work on. SIA
  looks again every five minutes, when it starts, and at once when you wrote a new key, and then goes on by itself, also
  with the Runs that stopped. `sia status` and `sia inbox` name the program, the command and what was said last, until a
  call goes through. Where SIA can only see that somebody is signed in, it lets the work try, less and less often. Before,
  one login that did not work held up every program and kept `sia serve` from starting, a login that you had repaired
  could count only five minutes later, and with a refused key SIA started the same Run of Cursor about once a second.
- Your answer to a question reaches the agent session that asked, also when a login or the plan paused the work in between.
- `sia init` needs `--usd` only for a program that reports dollars.
- Cursor can fill a seat on Linux too, in the sandbox as it was. It was tried on a real Ubuntu 22.04 machine.
- The command SIA gives to install Cursor had come to install another program of the same name, which SIA cannot run. SIA
  now names the installer of the right one, `agent-host`. It needs no account. An installed `agent-host` goes on working.
- Every way of connecting a project asks the same. You write the test command as in a terminal: `cd web && npm test`
  works, where it had passed every change on a Mac and tested nothing. A program that the sandbox does not have, a
  command that tests nothing, such as `cd web` alone, and one in which a test that fails would not count are refused
  with the reason. A new project works on the branch that your folder is on, or on the repository's own default branch
  on GitHub. With `--json`, `sia project onboard` says in data what it would do and what is missing.
- `sia project try <name>` runs a project's test command once on the newest commits and shows its last lines. SIA
  remembers whether it passed, and `sia status` names each project whose tests have not passed yet.
- In a home without GitHub, SIA takes the newer commits of your folder into its copy before each Run, and at once when
  you connect the folder again or try its tests, and it does not go on from a commit that you changed or took out.
  Before, it worked from old commits until you had typed two `git` commands.
- `sia project bring <name>` brings what SIA finished into your folder, also when you went on working there meanwhile,
  and `sia status` names what is finished and not in your folder yet. Before, it named a `git pull` that failed as
  soon as you had committed something. Your folder only goes forward: SIA puts its work on top of your last commit in
  its own copy first. Each Order is one commit there. Work that does not fit any more, because you changed the same
  lines since, is set aside and named, and holds up nothing. `sia project leave-out my-app 12` leaves it out, and `sia
  project offer my-app 12` takes that back. When a later Order was built on that one, SIA says so.
- When finished work came into your folder and your tests have not passed with that work and your newest commits together,
  `sia project bring <name>` says so and names the command that tries them.
- A project whose folder you moved goes on from there. After you gave the folder another name too, or when you connect a second
  folder of a project, SIA asks once whether it is the same project.
- On Linux a project whose tests install packages can be used: `sia project packages <name> yes` lets its tests, and
  the agents that work on it, reach the hosts of npm, Yarn, PyPI, crates.io, Go, RubyGems and Packagist. Name another
  host after `yes`, and take it all back with `no`. Nothing else is open, neither your computer nor its local network.
  Before, nothing in the sandbox on Linux could install a package. When tests fail for want of that word, or asked for
  another host, SIA says which command helps, and when a host that you allowed is not reached it says why. On macOS
  programs reach the internet already.
- On a Mac, a project's tests find the programs in `/usr/local/bin`, where Homebrew on Intel chips and the installer of
  Node.js put theirs.
- `sia project remove <name>` takes a project off SIA again. It deletes nothing, and connecting the project again goes on from
  there.
- `sia open` shows a home in your browser with one command. You ask for something new there and start it, and answer what waits
  for you. You see what is in work, what comes next, and each Line with its stations: which issue is at which one, and what
  came off. What you say to an issue can be undone for nine seconds. An issue in work says
  what goes on at its station right now, and a finished one shows what it changed, line by line. Each station has a colour
  of its own, and what waits for you is amber. You also connect a project there, try its tests, give it a goal, and bring
  what SIA finished into your folder. SIA downloads the page the first time, checks that it is the one this SIA was made
  for, and runs it on this computer only. The page answers only who has the link that the command prints, which is new at
  each start. It needs no more than SIA itself does.
- When you are logged in to the computer that SIA runs on from another one, `sia open` prints the one line that brings the page
  to the browser there, through your own ssh. The page is still open to nobody else.
- SIA's page can tell you when something waits for you, while it is open in a tab that you do not see. Choose "Tell Me When
  Something Waits" in its menu: from then on your browser shows a notice for what is new, and a click on it opens the issue. The
  number in the title of such a tab is right now too. Before, it stood still.
- `sia open --app` puts SIA among your apps, on macOS and on a Linux desktop, and `sia start` offers it at its end. A click
  opens the page without a terminal, and the page ends by itself after a day in which no tab asked it for anything. When it
  cannot open, a dialog says why.
- `sia demo` offers to show its result there, and `sia start` names the command.
- A command that names no home works on the one at `~/sia-home`, where `sia start` makes it. So a new terminal needs no
  `export SIA_HOME=...` first. `SIA_HOME` and `--home` go before it, as they did. Without any home, a command says in one
  sentence how to get one. Before, it printed all its usage. `--home` may stand behind the command too. What SIA says about
  another home than the one `sia` alone works on ends with how to write its commands for that one.
- `sia` alone shows on one page what SIA is and the commands for every day, each with what it is for. `sia help --all` shows
  every command, and `sia help <command>` says more about one. Before, `sia` printed an error.
- `sia inbox` also names what waits for you and is no question and no request, such as an Order without your yes. Before, it
  said that nothing was waiting.
- `sia lines` and `sia versions` work in a new home. Before its first Run they were refused as unknown commands.
- `sia lines <name>` exits with 1 when that Line is not installed or cannot run. Before, it said so and exited with 0, so a script
  took a broken Line for a good one.
- SIA can know which folder on your computer is your own checkout of a project, so that its page lists the git worktrees you
  made there. It is the folder you connect; for a repository on GitHub, use `sia project folder <name> <folder>` or
  `sia project onboard ... --folder <folder>`. SIA only shows it. It takes no folder that SIA works in, such as the one
  of a Run, neither here nor as the project you connect.
- SIA can work on a public repository. `sia project onboard <owner/repo>` says what everyone could read there and asks once, or
  takes `--public` as your answer. For a connected project, use `sia project public <name> yes`, and `no` to take it back.
  Without it SIA writes nothing there, as before, and now it says so before any work is spent: it approves no Order for such a
  project and starts none. Before, the Run did all its work first and stopped at the delivery. What other people write in
  the repository still does not count.
- A shallow clone (`git clone --depth 1`) or a partial one (`--filter=blob:none`) can be connected. Before, the first Order in
  a shallow one stopped with "Cannot fetch branch", and a partial one was not connected. If a project of yours stopped that
  way, delete SIA's copy of it (`sia project list` shows where it is), connect the folder again and run `sia resume`.
- An Order that SIA proposes has a short title of its own and begins with the reason for it. Before, the title was the start
  of a technical text, often cut in the middle of a word. SIA also knows work that it proposed or did before by what it
  delivers, so another title does not bring it back.
- The headings that SIA writes into an Order are English now: the one above its own draft, and the one above the note that you
  add to a yes. An Order that has a Chinese one keeps it, and SIA reads both.
- A request to change an approved Order shows the change in its place, line by line, with what goes out and what comes in. The
  Kernel compares the texts itself. It leaves out only lines that stay, where nothing changes in their part of the Order.
  Before, you had to look for the change in the whole new text.
- A yes to such a change counts only for the text that you were shown. When somebody edits the Order on GitHub before you
  answer, SIA asks you again, and shows what differs from the text that was approved and from the one that stands there now.
  Before, the edit was lost without a word.
- One very long line, such as thousands of underscores, no longer holds up `sia inbox` and the page.
- SIA says when a program's own tools can write no file: in `sia status` after the third time in a row, in the Run, and to
  itself when it looks for its next work. Cursor had this on macOS from 16 to 25 December. Its agents got by with commands,
  so most Runs ended well, and nobody saw it until finished work was lost.
- A Run no longer fails because its program printed a number of thousands of digits, or open brackets without an end.
- An Order whose text has a line separator in it, as text pasted from a web page may have, can be done. Before, each Run on it
  failed at its first step, and so did a call whose reply had one.
- SIA starts again after it was killed while it made a new Run's folder. Before, it stopped at that folder at every start.
- When SIA is killed right after a Run is over, the next start closes that Run's Order or marks it failed. Before, SIA did the
  Order once more, also one that was done.
- A yes to a failed Order counts from the moment its Run is over, and also when GitHub does not let SIA change the label.
- When the record of a Run is lost, no new Run takes the place of another one. Before, that could stop SIA from starting a Run.
- `sia status N` says at which station a Run at work is, and how long it has been at work. Before, it said "Ran for 0 s" until the Run
  stopped, and "No program has been called yet" while the first one was at work. The last station is called Deliver there too, as on
  the page.
- `sia status` says what goes on at a station right now, such as "now runs a command, for 5 min" or "now thinks". `sia status 12` lists
  the last steps with their files, and the list that the program keeps of what it has to do. This works for Cursor and Claude Code.
  No text of a command is shown, because one may hold a secret. `sia status --json` gives the same to a program.
- `sia changes 12` shows what a finished Order changed: each file, how many lines came in and went out, and the lines. It works for
  SIA's own part and for a project, with GitHub and without, also while the change waits for you to merge it. Before, SIA gave
  a note and a version number, or sent you to GitHub. `sia changes 12 --json` gives the same to a program.
- Keys of Google and Slack are taken out of what a program said, like the others that SIA knows by their form.
- One line installs SIA and puts `sia` on your `PATH`: see the README. It needs no `sudo` and no clone. The commands that
  SIA prints then start with `sia`. Run the line again to update. After that `sia switch-kernel`, which now needs no
  version, moves a home to the SIA that is installed.
- The whole test suite passes on a real Ubuntu 22.04 machine. It leaves out what needs a Mac, and says so at each test. Linux
  stays experimental.
- On Linux SIA says at once that it cannot change its own Kernel there, in `sia status`, in the inbox and when it refuses the
  Order. Before, the Order went through every station, and only then failed.
- With the git of Ubuntu 22.04 (2.34), what SIA tells the owner of a partial clone to run now works, and a folder with a damaged
  history is called damaged. Before, SIA named an option which that git does not have, and called the folder another project.
- On Linux SIA no longer tells you to install or log in to Codex or MiniMax Code, which do not run there, and names the programs
  that do. Where it names Homebrew, it says what to use on Linux.
- A word of more than 255 characters after one of SIA's own commands no longer ends it with an error. An older Python, such as the
  3.10 of Ubuntu 22.04, stopped at it.
- What you want from a project, in your own words, is read at each station that works on it (`sia project goal`, or "Give It a
  Goal…" on the page). Before, only SIA's first opinion of an issue went by it.
- A new home starts from version 333 of SIA's own part. Before, it started from the first one. So a project's own Line runs
  its Stations in a new home, and SIA can pick its own work there once you turn it on. Each release now takes the newest
  version.
- A Line of your own passes only with the document that its `deliverable` names. Before, it could pass without it, or lose it when
  another station finished last.
- A change is no longer lost for a few rare cases. When Review's last look finds only single cases left, the change passes,
  and they become a follow-up Order.
- When Review sends an issue back, it says why in one plain sentence. The page shows it under the issue, and the station reads the whole
  report as before.
- A condition of SIA's goal that is no longer wanted can be marked `Void:` in its title. Before, only a Chinese word did that.
- You can change your mind about one Order: `sia order drop` stops its work and closes it, `sia order hold` takes your yes
  back and keeps the work, `sia order back` opens a dropped one again, and `sia order first` puts one at the front.
  `sia pause` starts nothing new until `sia unpause`, and `sia approve --note` adds a note to the Order's text.
  See [Change your mind](docs/operator-guide.md#change-your-mind).
- `sia board` is gone. It wrote a page once, which showed no more than SIA knew at that moment. `sia open` shows the home as it is.
- The four example Lines are gone from SIA's own part. No Order could ever go to one of them, and `sia lines` listed them next
  to the Line that does the work.
- `sia versions` says what each version changed. For nearly all of them it had said "What changed", the heading of the note.
- `sia status` fits on one screen: what waits for you, what is at work, what comes next, what is held up and what to do
  about it, and the last results, at most 30 lines. `sia status 12` tells about one Order, `sia status a-0012` about one
  Run. The whole record, which it printed before, is `sia status --all`: change a script that reads it.
- `sia status` counts the Orders that failed among what waits for you, also when your Orders are issues on GitHub. Before, only
  the page did.
- The printed `sia inbox` shows an Order that SIA proposed once. Before, it came a second time as data for SIA's programs, which
  could be half of the text. That copy is left out only when it says nothing else, and `--json` always has it.
- Your yes to try a failed Order again always counts. Before, the label `sia-failed` could reach GitHub after your yes. Then the
  Order stood in line and SIA never took it. SIA goes by its own record now, and takes the label off when it begins.
- What an Order copies in from another document is quoted, so that a heading in it no longer passes for one of the Order's.
- The keeper, too, reads a proposed Order once. Before, it was given both copies, so many an Order was longer than what it
  reads and went to you for that alone.
- What waits for your yes or no says what SIA would answer, and why, in words for somebody who writes no code. You still
  decide. It needs the keeper (`keeper.mode` on `on` or `shadow`), which makes one more call when something new
  waits or an answer got old. `sia inbox --json` has it as `advice`. When an Order's text changed since, your yes is turned down once, so that
  you can read it again.
- The keeper knows an Order as done also when somebody did it by hand: what was closed as completed in the last 14 days
  counts. Before, only what a Run had delivered did.
- When the keeper leaves a proposed Order to you, the inbox says why: its own reason, or the Kernel's. Before, it went on
  naming what had stopped the Order when SIA proposed it.
- An Order that is turned down, by you in the inbox or by SIA itself, is now closed on GitHub as not
  planned, no longer as completed.
- SIA can add a command to its own Kernel. What you read before you approve such a change now shows every line that changed
  with ten lines around it, not each changed file whole. So a change to a long file is no longer refused as too long to read.
- An Order labelled `kernel-line` is refused at once while the Kernel Line is off. Before, an ordinary Run worked on it
  and could not finish it.
- While nothing happens, SIA takes next to no processor time, however many Runs a home holds. Before, it read all of them
  several times a second: with 700 Runs that was more than half of one core, all day.
- What a station answers counts, whether its program writes it into `.sia/result.json` or gives it as its whole reply. Before,
  a Run failed at its last step when Cursor only replied, and its finished work was lost.
- What SIA asks you says which Run asks, what a yes and a no do, and what happens next. It no longer speaks of agents with
  roles, such as "the picking agent".
- What SIA says speaks of a factory: Orders pass the stations of a Line. Commands, comments on issues and pull requests
  name the station (Implement, Review, Check, Deliver) and the program that did the work, and say "SIA" for what SIA decided
  by itself. Commands, options, config keys and labels keep their names.
- An Order that the keeper left to you is off `sia status` and `sia inbox` once you approve it, take it back or close it on
  GitHub, and what the keeper said about a pause is off them once that pause is over. Before, both went on asking until you ran
  `sia keeper read`.
- What SIA proposes by itself begins with the reason, and has the short title that SIA gives it. Before, the title was the first
  sentence of a technical text, and the reason stood nowhere.
- On macOS, Cursor's file tools work in the sandbox. Before, they refused every write, and Cursor changed each file through
  its shell.
- On macOS, here documents work in the sandbox, as in `python3 - <<X`. Before, each one failed, and every command that Cursor
  ran there carried three lines about it.
- The first look that Review takes at a change works. SIA names the start of a change in its instructions, and now git knows
  that name too. Before, the command failed in nearly every Run, and Review began again.
- Your home keeps its versions. To move one to the version a release starts from, run
  `sia switch-sia <tag> --repo .` in your clone. That drops the changes SIA made to its own part in your home;
  `sia switch-sia --back` returns.

## 0.2.0 (2026-12-22)

See SIA work before you set anything up, then put it on your own project with one command.

New:

- `sia demo` takes a sample Order to a merged change in about 10 seconds, with no account and no model.
- `sia start <project folder>` is the guided setup: it checks the machine, makes a home, signs in, connects the project
  and tries its tests. It asks before it changes anything.
- [SIA console](https://github.com/William2333ZZ/sia-console), a separate page on your own computer, opens on any home.
  It reads `sia inbox --json`, also new.
- MiniMax Code and Cursor can fill a seat (macOS only). The keeper can ask a model at your endpoint instead of running
  Claude Code; it stays off until you name that model.

Fixed:

- An approval covers only the text the inbox showed. An Order that changed since is asked about again, and characters
  that nobody can see are written out.
- An answer in the inbox takes effect or is refused at once. Only a person can let a failed Order run again.
- **Security:** on macOS, a sandbox rule whose own path had a letter outside ASCII, such as é or a Chinese character, did not hold.
- A failed agent call says its real reason. SIA waits when the model service is down, and names a model that is gone.
- A Run that dies each time it starts is given up. `sia status` says why SIA is idle.
- Agents can read the pstack guide that they are told to follow.

To upgrade from 0.1.0: `git fetch --tags`, then `sia switch-kernel v0.2.0 --repo .` in your clone. The config and the
records keep their format. Linux is still experimental and has not run on a real Linux machine.

## 0.1.0 (2026-12-14)

The first numbered release: what someone new needs to install SIA, check it and upgrade it.

- `sia init` makes a home and `sia doctor` checks the machine, each failure with its fix.
- A new home leaves the merge to you: on GitHub, SIA opens the pull request and stops (`merge_projects`).
- `sia --version`, `sia doctor` and `sia status` say the release and which Kernel; code that is not the release's
  tag says `<version>+<commit>`.
- Upgrade with `sia switch-kernel <tag>`; `sia switch-kernel --back` returns.
- macOS. Linux is experimental and has not run on a real Linux machine.
