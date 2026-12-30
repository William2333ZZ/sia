# Changelog

On `master` since 0.3.0:

- You need no git for your own edits. In a folder where nobody but SIA ever made a commit, SIA saves a version of what you changed
  each time before it uses what is there, and names the new files that it leaves out. `sia project saves <name> yes` or `no`
  changes that for a folder, and so does a button on the project's page.
- When git has to stop while finished work comes into your folder, SIA takes back what had come by then, also after the computer
  went off. What you changed since then stays.
- SIA says how to find its app: press Command and Space, type SIA, press Enter, or on Linux type SIA in the list of your apps.
  `sia start` and `sia open --app` say so, and so does the page once it is closed.
- A page that you opened with a click can stay open for good. After an update of SIA it goes over to the new one by itself, while
  you are at nothing there, and what you wrote stays. A page that is open during this update cannot do that yet: click SIA once
  more.
- Loading the page again no longer loses SIA's last answer to a wish, nor the page of a wish that you just sent.
- `sia status 12` calls an Order done only once its change is in. Before, it said so between Review and Check already.
- `sia status` says when the guard has not looked for more than five minutes while SIA runs, with when it last looked and
  the command that prints its job again. `docs/operator-guide.md`, under Keep it running, says what to do with it. Each command
  that stands there under “Held up” is in one line now, so you can copy it.
- The page's first view shows the whole factory at once. On a screen of 1920 by 1080 you need not scroll: whether SIA runs well,
  what waits for you, the last hour of each Line, and on the same clock the tokens that SIA writes and how hard the computer
  works. A piece in work says what it uses right now, and the last twenty of a Line are marks beside its name.
- With Cursor, a command that a station left running no longer holds up its work. Cursor waited ten minutes for such a command,
  a browser that hung for example, and then ended with an error, so that SIA asked for all of the work again. Now a station is
  over when it says so, and what it left running ends with it.
- With Cursor, work is no longer lost because the model once said nothing. Cursor keeps such an empty message in its talk,
  also when a command that it had left running ends at the last moment. Some model services then refuse all that comes after
  it, and a change that Review had passed failed on its last step. SIA leaves the empty message out now.
- SIA needs less of your disk while it works. For each call Cursor unpacks 380 MB, and that goes as soon as the call is over.
  Before, all of it stayed until the whole piece of work was done, also while that waited for your answer. So SIA asks for
  2 GB of free space now, no longer for 6. With less it starts nothing new, says so in `sia status`, and goes on by itself once
  there is more.
- An Order that failed no longer begins from nothing when it is tried again. The new Run gets the whole change of the one that
  failed and what Review said of it last, puts in what still fits, and repairs what stopped it. Review judges all of it anew. On
  the page of an issue that did not work, SIA says that it kept the change. What you answered to its questions goes along.
  When another change to SIA's own part came in while the failed one was made, the new Run begins from nothing.
- SIA tries an Order that failed once more by itself, when Review had judged its change. Only when that fails too does it wait for
  you. A change to the Kernel still waits at once, and so does an Order for which you have to do something first. The page has it up
  next with "One more try", and says what stopped the last one.
- When SIA's own proposal ran into a merge conflict, SIA sent it back without a word of that, as the note about it stood in a part
  of the Order that no station reads. The note has a heading of its own now, and both stations get it.
- SIA deletes the copies of finished work by itself two weeks after that work ended. Before, they stayed until you ran
  `sia tidy`. Its record and logs stay, and so do the copies of work that failed or was given up. Folders that a tool had closed
  for writing, such as those of Go's module cache, go now too.
- Any folder on your computer can be a project, also when SIA's own Orders are on GitHub. Nothing about it goes to GitHub, and
  what SIA finishes comes into that folder when you say so.
- A folder without a git commit gets its first one from SIA when you say so. What can hold a secret, large files, links that lead
  out of their folder and what tools make anew stay out of it, and SIA names them first. SIA also suggests a command that tests
  the project, where it finds one.
- A project without tests can be connected with `--check true`. SIA then says that it has none yet, and not that they pass. On
  the project's page one button asks SIA for the first ones, with the words already in the wish.
- On the page all of this goes by clicks: Connect a Project…, then your folder. You type no command, and need no account on GitHub.
- On the page a question begins with the title that its agent gave it, and nothing of it stands there twice. What SIA says beside
  a question is written for you, without the letters of its own rules.
- When SIA asks you something, it is one plain question now, with what decides it and two to four answers, SIA's own pick
  first. On the page each answer is a button.
- What SIA finished for a project is told in English under four headings: What changed, What ran, How to try it and What was
  not done. The first sentence says what you will notice. `sia status`, the page and the pull request show the same text.
- When a piece of work ends, SIA says why in English, on every Line.
- On macOS a station can look at a web page that it made. It downloads a small browser without a window for that, and uses
  it only for a page that is a file.
- What Review finds only at its second look becomes an Order of its own, unless it breaks something that worked, can do harm
  or shows that a condition of the Order is not met at all. An Order that Review suggests has a title in plain words.
- The form of a Line's definition is described on one screen, at the top of `sia/definition.py`.
- A new home starts from version 369 of SIA's own part. A home whose own part nobody changed gets it with the update.
- A press on the page waits out a short break of GitHub, for about 20 seconds, before it says that SIA was not reached.
- `sia status` after `sia demo` no longer says that the change of the demo is not in its folder yet.
- On macOS, a program that crashes in SIA's sandbox opens no window on your screen any more. Google Chrome did so when an agent
  wanted to look at a web page that it had made, because the sandbox does not let Chrome start.
- The page shows at one glance that work goes on: where an issue is in work, its mark blinks softly, on the Lines, in the
  last hours, in the lists and on its own page. "Lines" in the navigation blinks with them, on every view. When SIA stands
  still, nothing blinks. At a station, what is in work stands first.
- The page no longer stands still because of one record or one setting in a form that it does not know. It leaves that one
  out and says that something may be missing.
- An Order for the Kernel that you approved keeps your yes and waits in line while another change to the Kernel is under way.
  It starts by itself after that. Two at the same time could not both go in, as each is made from the Kernel in use.
- When everything that you approved has to wait for something else first, SIA says so. It used to say that the queue is empty.
- Where SIA picks its own work: two of its Orders that fail in a row stop it until you say so, also when it had taken a break in
  between because nothing was to be proposed. That break made it forget the first failure.
- What SIA tells you about a finished change is the note that it checked. Where a reviewer had left two that differ, you saw the
  other one.
- When a model's answer grows too long and is cut off, SIA goes on from where the work was, with Cursor and with Claude Code. It
  used to begin that step from nothing, which could lose more than an hour.
- Where the keeper judges Orders by itself (`keeper.screen` is `agent`), it no longer leaves one to you only because it quoted
  more of a long sentence than SIA had shown it.
- What you decide on an Order stands, whether you approve it, hold it, drop it or open it again. Where SIA decides on Review's
  suggestions by itself (`decision_maker.triage`), it could still close, merge or approve one that you decided on while it
  judged the suggestion. And when you approve such an Order, the Run that asks about it needs no answer from you any more.
- What SIA says to a station of a Line of your own is in English. The frame around your own words used to be Chinese, and so
  were some of the pages by which SIA picks and judges its own work.
- When SIA picks its own work, it asks you for no evidence of something that has not happened yet.
- The note on finished work for a project names files as you have them. One of the first told its reader to open
  `copy/index.html`, and that folder is there only while SIA works.
- Google's Gemini can do the work now, as one more choice beside Cursor and Claude Code: `sia start --agent antigravity`
  sets SIA up with Google's program for it, Antigravity. You give SIA a Gemini API key, which that program never sees. The key
  needs billing: without it Google allows few requests a day, and one small Run can need more. A first Order was done with the
  real program and a scripted model on a Mac. Gemini itself has not answered yet. The README has the steps.
- One command changes the program that works in a SIA that you use already: `sia start --agent antigravity`, `claude-code` or
  `cursor`. It tries the new program first and asks before that one takes over. Before, you had to edit SIA's settings by hand.
- When you name a model service, SIA asks it which models it has, and you choose one by its number. For Gemini, Enter is
  enough: SIA takes the first of its models that answers. A model that your key may not use is no longer called a bad key. Where
  Google cannot be reached, SIA asks for an HTTP proxy.
- The limit on tokens for a day counts each program by itself. After a change of program on a busy day, the new one had
  nothing left before.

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
