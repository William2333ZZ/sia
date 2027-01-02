# Changelog

On `master` since 0.4.0:

- Connect a repository on GitHub, and SIA opens a pull request there for each finished Order, also in a new SIA. All it needs is
  `gh`, logged in. **Connect a Project…** on SIA's page lists your repositories, and `sia project onboard <owner>/<repo>` does
  the same in a terminal. Your Orders stay on your computer, unless you want them as issues in that repository. Before, a new
  SIA took only folders, and pull requests needed a second, private repository and a config changed by hand. Before you go back
  to 0.3.0 or older, take such a project off with `sia project remove`: see [Upgrade](docs/operator-guide.md#upgrade). In a
  home of 0.1.0 or 0.2.0, a project written as `<owner>/<repo>` could be one that never reached GitHub. Now SIA works on the
  repository of that name.
- On a Line of a project's own, every station works by poteto's guide from pstack too, as on SIA's own Line. Where the Line's own
  words say something else, they hold.
- Good work no longer ends as failed because of the way in which its review ended. When Review stops without a verdict, SIA asks for
  one. Before, that counted as a no and the work went back to the builder. When Review first had the Order corrected and then
  passed the change, the pass did not count and the work was lost. Now it counts.
- A question about a project gets its answer, also when the tests there left files that are no part of a change, such as
  `node_modules` or what your `.gitignore` names. Before, SIA took them for a change that nobody had reviewed: the work ended as
  failed, and the answer was lost. In the same way such files could undo a change that Review had passed.
- When a change to a project is sent back, because the project's check fails with it for example, and the builder then takes all of it
  out, the Order stays open as failed, and you read what the builder said. Before, SIA could close it as done.
- When the check of your project fails, SIA tells you which test failed and why. Before, it kept only the last five lines of what the
  check printed, and with many programs these say no more than how many tests failed. And when several pieces of work failed in a row,
  SIA no longer adds that they may have lost their model service, unless one of them did.
- The trial of a new Kernel no longer goes on without an end. The guard did not count the Runs that the new Kernel started before
  the guard's next look, and the next change to the Kernel waited. `sia status` names the command that renews the guard in your SIA.
- SIA's note on an Order that names files of the Kernel says that it names them. Before, it said that the Order asks to change
  them, also when the Order only says what stays, and such an Order went to you.
- A big piece of work that uses up the 200 turns of one call of Cursor goes on where it was. Before, the step began anew, and the
  second such call ended the work as failed.
- When your model service turns everything down for a while, that is not held against the work any more. It waits for as long as that
  takes and goes on by itself: after an outage, when a used-up credit is filled up again, or when a missing model is back. SIA tells
  you what the service says, because some of this only you can put right, such as a closed account or a wrong address. Before, such
  work failed, or waited for you after three tries.
- A restart soon after such an outage no longer leaves SIA standing. When the outage had hit five pieces of work, they could wait for
  the pause of new work to end, while that pause waited for one of them to be done. Only `sia unpause` helped. And when the same
  work fails for good once the service is back, SIA tells you that the pause now waits for you. Before, it said nothing more.
- When your computer sleeps or changes its network in the middle of a request to your model service, the work goes on soon after. Most
  often SIA notices within a quarter of a minute that the connection is gone. Before, it waited up to ten minutes for an answer that
  never came.
- When SIA starts again after a crash, it knows the work again whose change is just going in. Before, the next stop did not wait for
  it. When the system stopped SIA while that change was still going in, such work could wait for your `sia resume` as if you had
  stopped it.
- Work that you stopped goes on once you say so with `sia resume`, also when SIA crashes at that very moment. Before, SIA could forget
  your word and ask for it again. When you stop SIA, work that still waits in line after such a `sia resume` waits for your word again,
  like the work that was going on.
- Work that you give up stays given up, also when SIA was just about to go on with it. Before, it could go on all the same while GitHub
  took its time. When SIA cannot close the pull request of such work, it says so now.
- A change to SIA's Kernel that a second program has to check goes on by itself when that program's plan is used up and has reset.
  Before, it waited for your `sia resume`.
- When a pull request that is open on GitHub names an Order, or the Order names it, SIA begins with that change instead of building the
  same again. Review judges the whole as before. Your pull request stays as it is, and the one that SIA opens names it.
- SIA finds itself new work while a change to its Kernel is on the way. Before, it took such a change as one that may touch any
  file, and proposed nothing until that was over. A piece of work that has reached its limit and waits for you holds that up no
  more either.
- When a piece of work reaches one of your limits, such as its time, SIA tells you once. Before, you had to look at `sia status` to
  find out that it waits for you.
- When the guard takes a new Kernel out of use, the work that was under way goes on by itself, with the Kernel before. Until now it
  waited for you, and only `sia status` said so. The Kernel before does this, so it needs this change too.
- `sia stop` counts also in the second in which SIA changes to another version of its Kernel. Before, it could say that SIA had
  stopped while SIA went on.
- Only `sia stop`, and the guard's emergency stop, keep SIA down now. Before, when something else ended SIA while no work was under
  way, the background service did not start it again. That could be the system, or the guard on its way back to the Kernel before.
  On Linux, run `sia service install` once to have that hold also while SIA is still starting. The event log says of each start
  whether the service made it or a person.
- Finished work is not lost when SIA's process is killed just while the change goes in, by a crash or a restart of the computer. SIA
  goes on from there. Before, such work counted as failed and was done again, and now and then it stayed stuck. A stop while a check
  ran could count as a failed check too.
- When such a crash comes in the last moment of a delivery to your project, SIA still says how the work gets into your folder. And a
  pull request that SIA had opened just before does not stay open when the work then fails. Work that is in already does not go in
  a second time when somebody changed the same lines since. A lock file that git left behind in the crash no longer stops your
  project until somebody deletes it.
- A Run that ends in the very moment in which SIA looks after it is no longer taken for a crash. When SIA was looking for its next
  work, its proposals could stay open that way without anybody being asked about them. And a Run that has just begun when SIA is
  killed goes on. Before, it could count as failed.
- When a process of SIA's own dies of an error, such as a full disk, SIA tells you which one. Before, you could read only that it had
  exited by accident.
- When the agent that approves Orders for you breaks off, or GitHub does not answer in that moment, SIA asks it again. You hear of it
  after three times in a row. Before, such an Order went to you at the first time, or it waited and nobody looked at it again.
- An Order that SIA makes from a follow-up that it had filed earlier is no longer closed as a copy of that follow-up.
- When work on a project goes back to be done again and its pull request is open, SIA closes that one and says why. What comes of
  the work gets a new one. Before, it stayed open, also when the work failed in the end, and you could merge what did not pass.
  While GitHub does not answer, the work waits. If work ends and its pull request cannot be closed, SIA tells you so.
- Files that a program writes by itself, those in a folder `__pycache__` and `.DS_Store`, no longer stand in the changes to a
  project that has them in git. Before, every run of the tests changed them, and two pieces of work could stop at a conflict there.
- `sia` finds a Python that it can work with. On a Mac it stopped at the first command when your `python3` was the old one of macOS,
  or Conda's, pyenv's or a virtual environment in your home folder, also when a good one was installed beside it.
- On Linux, SIA works when your `python3` is a link in your home folder to a Python that is installed elsewhere. Before, every piece
  of work failed there, and `sia doctor` called that Python fine. When a Python cannot start in the sandbox at all, `sia doctor`,
  `sia start` and `sia demo` say so now, and SIA begins no work on it.
- When Review has an Order corrected and then sends the work back, the builder gets the whole new text. Before, it got only the
  report, and could go on by the old Order.
- SIA's own instructions are in English now: how to decide, how to sort and pick work, the words of the glossary, and what it says
  of an Order that it cannot take. Before, some of them were in Chinese.
- A form on GitHub asks how an installation or an update went. The README links to it.
- What SIA writes on an Order or into a pull request and tells its stations is in English too, such as why an Order needs a person,
  or its note on changes that do not merge. What an older SIA stored in Chinese reads as before.
- A change that Review has passed is no longer lost when the program breaks off at the very end, or when the note on the change is
  not in its form. That holds on a Line of your project's own too. Before, such work ended as failed. SIA's own Line is one turn
  shorter as well, because the builder is no longer called after the pass.
- What Review finds and nobody would ever meet stands in its report only. Before, such things became issues.
- Orders that SIA proposes for itself begin in English, and SIA reads a goal page with English headings too.
- On the page, "Let SIA Write It" makes a full issue of what you say in your own words, or asks the one thing that only you can
  decide. It works with every program that SIA works with. Before, the button was there only for people who have Claude Code. The
  page calls the new command `sia order write` for it, and nothing is filed before you send it. When you want more than one
  issue can hold, the draft is its first step and lists the others. Once a step is done, its page has the next one
  ready to send.
- While SIA is still stopping, the guard no longer says that it "is running again". Before, it could tell you so after a `sia stop`
  that had to wait for work in progress, and ask you to type a command that nobody needed.
- `sia status` says more plainly how things stand. When nothing is to do, it says that SIA is running. An Order for which nothing had
  to change ends as "done without a change", and under "Lately" each Order stands once. What you stopped, dropped or gave up is told
  as what you did, and not as what "the decision maker" did.
- When you approve an Order while SIA is not running, `sia approve` says so and gives the command that starts it.
- `install.sh --remove` gives the whole command to type first when a service still starts SIA. At its end it names what SIA's page
  left on your computer.
- SIA's page asks what SIA should do for you when you have just connected a project. Before, it showed empty charts. **Open the
  Folder** shows your folder in the computer's file manager, and under each finished issue stands what is so now.
- Today says when a finished change waits for your click. Before, it said "nothing waits for you", and **Tell Me When Something
  Waits** told you nothing of it. Today also offers that once, while something of yours is at work.
- When finished work goes back to the builder, the page says why: another change went in at the same place, or a check did not pass.
  Before, it could say "Sent back by Review" of work that Review had passed.
- The page calls an issue "Stopped" or "Kept for later" when you stopped or kept it, and "Does not fit" when its change does not fit
  your folder any more. Before, it said "Suggested" and "Ready". The name of an issue no longer breaks off in the middle of a word.
- A project's page shows its worktrees right below what waits for you: the copies that SIA works in, with what happens in each, how
  many files are different and which branch it will be on GitHub, and your own, with the branch of each and what your main branch does
  not have yet. What is in there already is folded away. Before, SIA's had no word on a branch, and with many of your own you had to
  ask for the rest of the list to see them.
- When something did not work, the page says why in plain words. It also says when files in your folder were changed by hand, and
  which of your own words the last try had. Before, each new try gave the same line of a program's output back.
- Where SIA leaves a pull request on GitHub to you, the page says whether it still merges and what the repository's own checks say of
  it, with the names of those that failed. Before, you had to look on GitHub before you merged it.
- Before you stop SIA, the page says that you can leave it on. While your computer sleeps the work waits and then goes on, and SIA
  costs nothing while there is nothing to do.
- SIA's page no longer warns of "fatal: not a git repository" where you installed SIA with the line in the README. Nothing was wrong
  there.
- At its end `sia demo` asks how it went, with the address of a short form on GitHub. Nothing is sent by itself.

## 0.4.0 (2026-12-31)

Give SIA any folder on your computer, let Google's Gemini do the work if you like, see the whole factory on one screen, and lose
less work when something fails.

New:

- Any folder on your computer can be a project, by clicks alone: Connect a Project…, then your folder. It needs no account on GitHub,
  no command and no tests yet. SIA makes the first commit when you say so, and names what stays out of it, such as secrets and
  large files. Where nobody but SIA commits, it saves a version of your own edits each time before it uses what is there.
  A project without tests has a button that asks SIA for the first ones.
- Google's Gemini can do the work, as one more choice beside Cursor and Claude Code: `sia start --agent antigravity`, in a new SIA
  and in one that you use already. You need Google's program for it, Antigravity, and a Gemini API key with billing, which that
  program never sees. It gets the same guide as Cursor, poteto's pstack. SIA tries it first and asks before it takes over, and
  the same command with the old program's name changes back. This is new: Orders were done with the real program and a
  scripted model on a Mac, and no Gemini model has done work in SIA yet. On Linux you turn it on yourself first.
- When you name a model service, SIA offers the models that it has, and you choose one by its number. A wrong key is said at once.
- The page's first view shows the whole factory without scrolling, on a screen of 1920 by 1080: whether SIA runs well, what waits
  for you, the last hour of each Line, and on the same clock the tokens that SIA writes and how hard the computer works. Where an
  issue is in work, its mark blinks softly. When SIA stands still, nothing does.
- An Order that failed is tried once more by itself, when Review had judged its change. The new Run begins with that change and
  with what Review said of it, and what you answered goes along. Only when that fails too does it wait for you.
- When SIA asks you something, it is one plain question with two to four answers, its own pick first. On the page you click one.
- What SIA finished is told in English under four headings, and begins with one sentence on what you will notice.
- After an update a page that you opened with a click goes over to the new one by itself, while you are at nothing there.
- On macOS a station can look at a web page that it made.

Look here before you update:

- SIA deletes the copies of finished work by itself now, two weeks after that work ended. Before, they stayed until you ran
  `sia tidy`. Its record and logs stay, and so do the copies of work that failed or was given up.
- A page that is open during this update cannot go over to the new one yet. Click SIA once more.
- `sia cursor-login` asks for the key before the model now. A script that answers its questions has to follow.

Fixed:

- With Cursor, a command that a station left running held up its work for ten minutes and then lost it. Now the station is over
  when it says so. Work was also lost when the model once said nothing. SIA leaves such an empty message out now.
- When a model's answer grows too long and is cut off, SIA goes on from where the work was, with Cursor and with Claude Code.
  It used to begin that step from nothing.
- What you decide on an Order stands, also when SIA is judging that Order at the same moment.
- SIA needs 2 GB of free disk space, no longer 6. What Cursor unpacks for a call goes as soon as that call is over.
- The limit on tokens for a day counts each program by itself, so after a change of program the new one has its whole day.
- When git has to stop while finished work comes into your folder, SIA takes back what had come by then.
- When a change of SIA's own part ran into a merge conflict, the stations are told so. Before, that note did not reach them.
- On macOS, a program that crashes in the sandbox opens no window on your screen.
- `sia status` calls an Order done only once its change is in, says when the guard has stopped looking, and puts each command
  that you can copy in one line. When work ends, it says why in English.
- What Review finds only at its second look becomes a follow-up Order, unless it breaks what worked before, can do harm or
  shows that the Order is not met.

To upgrade from 0.3.0: `git fetch --tags`, then `sia switch-kernel v0.4.0 --repo .` in your clone, or run the README's install line
and `sia switch-kernel`. The config and the records keep their format. SIA's own part follows at the next Run in a home where
nobody changed it. Each switch has a `--back`. Linux is still experimental: the whole test suite passes on Ubuntu 22.04.

## 0.3.0 (2026-12-28)

See all work on one page in your browser, install SIA with one line, and run it on Linux.

New:

- `sia open` shows a home in your browser: what waits for you, which issue is at which station of its Line and what goes on
  there, what comes next, and what each finished issue changed. You ask for something new, start it and answer there. The page
  runs on your computer only, and needs nothing but SIA. When SIA runs on another computer that you log in to, it prints the
  one line that brings the page to your own browser. A program that you let control that browser can start work there as you.
- You connect a project on that page: choose its folder, say how its tests are run, and write what you want from it. SIA tries the
  tests at once. `sia project try` and `sia project remove` do the same in a terminal.
- What SIA finished comes into your folder with one click, or with `sia project bring`, also when you went on working there
  meanwhile. The page then tests both together. What does not fit any more is set aside and named, and holds up nothing.
- `sia open --app` puts SIA among your apps, and a click opens the page without a terminal. `sia start` offers both that and
  to keep SIA running in the background. The page has Stop SIA and Start SIA.
- What waits for you says what SIA would answer, and why. You decide, and two clicks follow it for several things at once.
- The page can call you while you do something else: once you turn that on in its menu, your browser shows a notice for each
  new thing that waits for you.
- SIA works on a project whose repository is public once you say that everyone may read what it writes there. Before, it took
  no Order for such a project and did not say so.
- One line installs SIA and puts `sia` on your `PATH`, without `sudo` or a clone. `sia` alone shows the commands for every
  day, and they find the home at `~/sia-home` by themselves.
- In a new home Cursor does the work, on macOS and Linux, with a model that you name. `sia start` asks for it. A home that
  you have keeps its program.
- You can change your mind about an Order: `sia order drop`, `hold`, `back` and `first`, and `sia pause`.
- On Linux the tests of a project can install packages once you say so: `sia project packages <name> yes`.
- `sia status` fits on one screen and says what goes on at each station right now. `sia changes 12` shows what a finished
  Order changed, line by line. `sia tidy` deletes the copies that delivered Runs keep, after your yes.

Look here before you update:

- `sia serve` stays up until `sia stop`, also in a home that does one Order at a time. A script that waits for its end uses
  `sia serve --until-idle`.
- The whole record that `sia status` printed is `sia status --all` now. `sia board` is gone; `sia open` takes its place.
- A project that you connected from a folder with 0.2.0 needs one line after the update, so that SIA finds your folder:
  `sia project folder my-app ~/code/my-app`. Until then `sia status` asks for it.
- The guard in your home is a copy, and no update renews it. After the update `sia status` says so and prints the command that
  does.

Fixed:

- **Security:** on macOS, a program in the sandbox could open your terminals, and could mount a file system over a folder of
  yours. What a model service says could move your terminal's cursor or show a part of your key, and a service could use up
  the day's tokens with a count that no request can reach.
- Finished work is no longer lost when Cursor only replies, when a program prints an endless number, or when SIA is killed at
  the wrong moment.
- A change is no longer lost for a few rare cases. When Review's last look finds only single cases left, the change passes, and
  they become a follow-up Order.
- A login that stopped working, a network that is down or a program that broke off no longer fails a Run. SIA says once what to
  do, works on with your other programs, and goes on by itself.
- After a restart of the computer SIA ends no program of yours that has the number of one of its own by now.
- In a home without GitHub, SIA takes the newer commits of your folder before each Run. Before, it worked from old ones.
- A pull request of SIA sends no message to strangers whose names stand in code, such as `@media`.
- On macOS, Cursor's file tools and here documents work in the sandbox.
- Your yes to try a failed Order again always counts, and a yes to a changed Order counts only for the text that you saw.
- What a Run does gives way to your own programs. When you and SIA both want the computer, you come first.
- After `sia stop` one command starts SIA again, `sia service start`, and between a stop and a start the later one counts.
- A Line of your own passes only with the document that its `deliverable` names. Before, it could pass without it, or lose it
  when another station finished last.

To upgrade from 0.2.0: `git fetch --tags`, then `sia switch-kernel v0.3.0 --repo .` in your clone, or run the README's
install line and `sia switch-kernel`. The config and the records keep their format. SIA's own part, with the instructions for
each station, follows at the next Run in a home where nobody changed it. Where SIA or you changed it, it stays; then
`sia switch-sia v0.3.0 --repo .` in your clone takes the new one, once SIA stands still, and drops those changes. Each switch has
a `--back`. Linux is still experimental: the whole test suite passes on Ubuntu 22.04.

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
