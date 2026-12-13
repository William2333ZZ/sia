# When idle, SIA picks its next batch of work itself; how to pick belongs to SIA, whether to take and approve belongs to the Kernel

Bootstrap step three (item 3 of "Current priorities" in the goal document: SIA picks its own next thing). Before
this, when the queue was empty SIA sat still and waited for a person to approve new Orders. SIA has already
written its own rules for picking (`docs/agents/picking-work.md` and `docs/goal.md` in the current version) and
the Order's dispatch check (`sia/order.py`). What is missing is the Kernel's side: when to start picking, how
what is picked becomes an Order, who approves it, and when to stop.

## Decision

**1. A picking Run is an ordinary Run, except that the Kernel decides its next step.**

- The dispatcher starts one picking Run when "there is a free slot, no dispatchable Order, and no approved Order
  waiting" (`maybe_start` in `kernel/picking.py`). If a real approved Order is waiting (including one blocked by
  a dependency), it does not start one. It also does not start one while the previous picking Run has no outcome
  yet (running, or stopped halfway). It also does not start one while the Orders picking proposed that are not
  yet finished (waiting for approval, queued, in progress) reach `max_open_items` (default 6). This is not a
  gate: no `sia unpause` is needed, it resumes by itself once the number drops, and `sia status` says
  "选活已提 N 张未结束，先不选" ("Picking has proposed N Orders that are not finished; not picking for now").
- It records `kind: "picking"` in the Run state and has no Order. It takes a slot and runs through the same
  supervisor loop. So the time and spend limits per Run, the plan limits, stopping, and the handling of login and
  plan usage problems are all exactly the same as for other Runs. There is no separate set.
- The only difference: when the supervisor asks "what is the next step", a picking Run does not ask the
  Workflow. The Kernel works it out from this Run's state (`next_step`): first the instance picks, then the
  Kernel takes in the drafts, then the Run ends.
- **A picking Run does not wait for people.** Once it has handed back its drafts and `notes.json`, the Run
  wraps up at once and gives up its slot. Drafts waiting for approval and questions waiting for an answer sit in
  the decision maker's inbox, cut loose from this Run. When no one is watching, a Run must not hold a slot while
  it waits for a person.
- The picking instance uses the reviewer's sandbox identity: it can read the whole workspace, cannot write to the
  work copy, and can only write to its own area. So it only reads the repository and cannot change code, and no
  new role is needed.
- The Kernel's prompt to it says only where to read the rules, where the material is and where to put the
  drafts. How to pick and what to pick are all in SIA's own documents, which SIA can change itself.

**2. The Kernel hands in the records the instance cannot read; what it hands back goes in agreed places.** The
sandbox has no GitHub login and cannot read the Kernel store. In the picking rehearsal
(`docs/research/picking-rehearsal.md` in the current version), the biggest gap was that it could not see the
queue or the Runs in progress. When the Run starts, the Kernel writes a material pack `planning/` in the picking
instance's current directory. All five files are Markdown for people and agents to read, one item per line. All
five files are always there; when one has nothing in it, it says "（没有）" ("(none)"):

| File | Content | How each item is written |
| --- | --- | --- |
| `planning/open-items.md` | The titles of Orders not yet closed | `- #编号 标题（状态；标签：…）` ("- #number title (state; labels: ...)"), where the state is "第 N 次 Run 正在做 / 已批准，排队中 / 上次没做成，等决定方决定 / 还没批准" ("Run N is working on it / approved, queued / last Run failed, waiting for the decision maker to decide / not approved yet") |
| `planning/in-progress.md` | Runs in progress (working, stopped halfway, waiting for the decision maker, passed review but not swapped in yet) | `- 第 N 次 Run「请求」：状态` ("- Run N 'request': state"), and on the next line `  动到的文件：路径、路径…` ("  Files touched: path, path ...") (the files in the work copy changed against the version it started from, at most 40; when they cannot be read, it says "当它可能动到任何文件" ("treat it as possibly touching any file")) |
| `planning/recent-runs.md` | Runs that ended recently (newest first, at most 30), plus what happened to each draft picking proposed before | `- 第 N 次 Run「请求」：做成 / 没做成——原因` ("- Run N 'request': done / not done - reason"); the drafts part is `- 第 N 次 Run：标题（服务条件：B2.3）——结局` ("- Run N: title (serves condition: B2.3) - outcome") |
| `planning/followups.md` | Held follow-ups (proposed by a Run, not yet approved, with their bodies) | `## #编号 标题` ("## #number title"), the source, the body (at most 3000 characters), the latest 5 comments on the Order (each at most 1500 characters; the decision maker's replies are here) |
| `planning/carry-over.md` | Three sections: what the previous round left to "raise next time"; the decision maker's replies to earlier drafts; matters passed to the decision maker, and the answers | `- 原话` ("- the original words"); `- 第 N 次 Run 提的「标题」：建成 #编号，决定方已批准 / 没批准（原因） / 等决定方批准` ("- 'title' raised by Run N: made into #number, approved by the decision maker / not approved (reason) / waiting for the decision maker's approval"); `- 第 N 次 Run 提的（需要内核 / 需要决定方取舍 / 需要回填）：原话` ("- raised by Run N (needs the Kernel / needs a decision / needs backfill): the original words") / `  决定方的回答：…` ("  The decision maker's answer: ...") (or "还没有回答" ("no answer yet")) |

When the Kernel config sets `picking.goal_repo` (the owner's goal repository), there are two more files:
`planning/goal.md` and `planning/owner.md`. See "Appendix: the goal repository" at the end.

What the picking instance hands back (all in its own current directory; it cannot write anywhere else):

- `orders/*.json`: one file per draft, in the format of `docs/order-format.md` in the current version.
- `notes.json`: what it has to say beyond the drafts. All four keys are optional:
  `{"next_time": ["what to raise next time"], "needs_kernel": [{"what": "what the Kernel should do", "why":
  "why"}], "needs_decision": [{"question": "a question for the decision maker to decide", "options": ["option one",
  "option two"]}], "needs_backfill": ["ids of conditions that need backfilling"]}`.
  At most 5 entries per kind, each at most 2000 characters. Entries written the wrong way are not taken, and
  this round's result says so.
- `{"note": "why none were proposed"}` in `.sia/result.json`: the explanation when it proposes no drafts at all.

The Kernel records the "raise next time" items in this Run's state and writes them unchanged into
`carry-over.md` in the next round. The other three kinds (needs the Kernel, needs a decision from the decision
maker, needs backfill) the Kernel **passes unchanged into the decision maker's inbox** (a question in
`sia inbox`, answered with `sia answer`). They do not become Orders, and they are never dispatched to an
implementer. An entry already passed on with the same words does not go into the inbox again. The decision
maker's answer is handed to the picking Run in the next round's `carry-over.md`.

**3. The Kernel judges whether a draft is acceptable; it does not rely on the picking Run to police itself**
(the Kernel operation `intake_orders`, which only picking Runs can use):

- The Kernel reads the drafts itself (in a way that guards against files being swapped, with a size limit on
  each). It takes at most 3 per round and drops the rest.
- Each draft is checked once in the sandbox with the current version's `python3 -m sia.order`. The Kernel looks
  only at the exit code: 0 dispatchable, 3 not dispatchable, 2 unreadable. Any other exit code counts as "the
  command did not run". That is not the draft's fault: in that round no Order is made, and the Run ends as
  failed.
- The Kernel calls the check in the current version and keeps no copy of the rules itself: when the check is
  made stricter later, the Kernel does not need to change with it.
- Drafts from picking can only be `status: draft`; anything else is dropped. The Kernel records the source
  itself: before handing a draft to the check, the Kernel sets the draft's `source` field to `picking` (whatever
  the draft said), so the check always judges it as an Order from picking. The start of the Order's body also
  says which picking Run proposed it.
- The Kernel passes the draft's `serves` (the condition ids it serves, such as B2.3; the check verifies that they
  exist and are not withdrawn) through unchanged: it writes them on the first line of the Order's body as
  "服务条件：B2.3" ("Serves condition: B2.3"), and carries them into the next round's `recent-runs.md`.
- A draft with the same title as an open Order, or as a draft picking proposed before, is dropped (no proposing
  the same thing again unchanged).
- The reason for every dropped draft is recorded and can be seen in `sia status`.

**4. Acceptable drafts become Orders; by default the decision maker approves them.**

- By default nothing is approved automatically: each one goes into the decision maker's inbox (`sia inbox`).
  This Run does not wait and wraps up as usual. After the decision maker replies, the dispatcher carries it out
  (`picking.catch_up`, checked once per round): approved ones are locked and dispatched, rejected ones are closed
  with the reason written down.
- When `picking.auto_approve` is on in the Kernel config, at most `auto_approve_per_round` (default 2) are
  approved automatically per round. The rest go into the inbox as before.
- **Five kinds of matter are never approved automatically**: Kernel changes, loosening limits or permissions,
  credentials, publishing, and deleting data (the decision maker's triage rule L). The Kernel decides this
  category from the draft's words (a word list in `kernel/order_drafts.py`), not from what the draft says about
  itself. A draft with answers that were "inferred and not yet confirmed by anyone" is not approved automatically
  either.
- The judging looks at every section the implementer will follow (questions and answers, what to hand in,
  acceptance conditions, Line, dependencies, quoted references), not at "不含什么" ("Not included"). For drafts
  from picking it also does not look at the original words (`raw_request`): those are copied from an item in
  goal.md (the current version's check verifies that they equal the original), and those items often contain the
  word "内核" ("Kernel"). Counting them would make automatic approval meaningless. Drafts whose source is the
  Requester are judged with their original words, as before.

**5. Stop when it should, and wait for a person, using the dispatch gate (ADR-0021), not a separate mechanism.**
Two cases close the "picking" gate: 2 rounds in a row with no acceptable draft; 2 Orders in a row proposed by
picking that failed. As with the other gates: it only stops new picking Runs from starting, does not interrupt
work in progress, and other Orders are dispatched as usual; `sia status` shows one line,
"SIA 暂停自己选活：原因。……用 `sia unpause` 让它接着选" ("SIA has paused its own picking: reason. ... Use
`sia unpause` to let it pick again"); the decision maker is told once when it closes and once when it reopens;
`sia unpause` reopens it, and Runs that ended before the reopening no longer count. Whether to stop is worked out
from the records only; the state stores only the two things the gate already stores (when it was last reopened,
and what the decision maker has already been told). A wrong `picking` entry in the Kernel config also shows as
this gate, and it reopens by itself once the config is fixed.

**6. Off by default.** Unless the Kernel config has `"picking": {"enabled": true}`, there is no picking at all,
the same as before. It only works in a parallel `sia serve` (`parallel_attempts` greater than 1).

## Considered Options

- **Add a "picking" mode to the Workflow and let SIA's Workflow drive it:** the Workflow lives in the current
  version, and the Kernel cannot change it. And "whether to take it, whether to approve it" should not be SIA's
  own call in the first place. Rejected. What SIA can change is its rules documents and the check.
- **The picking Run makes no Run record, and the dispatcher calls an instance directly:** that would mean
  writing limits, stopping, accounting and running out of plan usage all over again, and it is easy to miss
  something. Rejected; reuse the supervisor and fork only at the one point of "whom to ask for the next step".
- **Drafts that are not approved automatically only get a label and wait for someone to run `sia approve`:** the
  decision maker would have to go and find them on GitHub. Taken instead: the inbox. An inbox item states the
  content and "why you are asked to approve", and each is answered on its own.
- **Let the picking Run mark the sensitive kinds itself:** a wrong mark or a missing mark lets it slip through.
  Rejected; the Kernel judges from the words.
- **Judging from the words will block things by mistake** (for example "delete the field nobody uses" is taken
  as deleting data). Accepted: a wrong block only means a person takes one more look; a miss is the real
  problem. And this is not the last line of defence: a candidate that touches Kernel files is still refused by
  the ownership check before it is swapped in, and credentials and pushing to outside are still blocked by the
  sandbox.
- **Count "Not included" too:** almost every Order says "不改内核" ("no Kernel changes"); counting all of them
  would make automatic approval meaningless. Not counted. If this tradeoff ever needs to change, only the one
  function that holds the word list changes.
- **A separate command for stopped picking (`sia resume-picking`) and a separate stored state:** the first
  version did this. The decision maker had to remember two resume commands and read two kinds of message.
  Rejected; it became one gate among the dispatch gates, and `kernel/gates.py` gained only a few lines for "this
  gate is not a particular program".
- **Make a matter that "needs the Kernel" into a labelled Order:** it would show up in the queue, sooner or later
  be approved as an ordinary Order and dispatched to an implementer, and the implementer cannot change the
  Kernel. Rejected; it goes into the decision maker's inbox.
- **The picking Run stops at "waiting for the decision maker" and wraps up only once answered:** the first
  version did this. When no one is watching, a Run would hang there waiting for a person. Rejected; drafts and
  questions stay in the inbox, the Run wraps up as usual, the dispatcher picks up the replies, and the next round
  hands them to the picking Run.
- **Pick the next batch only once the previous batch is done:** slots would sit empty for nothing. Rejected;
  replaced with a total limit (`max_open_items`): once it is reached, no picking for now.
- **Reopen by itself after a stop (for example, try again once a new version is swapped in):** what was asked for
  is "wait for a person". Rejected.

## Consequences

- New modules `kernel/picking.py` (the flow) and `kernel/order_drafts.py` (reading drafts, writing Order bodies,
  judging whether a person must approve). Existing files only get hooked in: `kernel/parallel.py` (asks whether
  to pick when there is no dispatchable Order; checks the decision maker's replies to picking drafts once per
  round; the line shown on reopening now comes from `gates`), `kernel/gates.py` (one more gate, "picking"),
  `kernel/supervisor.py` (a picking Run's next step does not ask the Workflow; one more section in `sia status`;
  `sia unpause` also reopens picking), `kernel/ownership.py` (registers this record). No new commands.
- Orders made by picking carry the label `sia-picked` and not `needs-triage`, so they do not get mixed up with
  the follow-ups the triage agent handles.
- The fake decision maker answers on the spot, so the inbox never really stops in tests and rehearsals.
- Not done: no picking when parallelism is 1; the Kernel does not check rule 5 of the picking rules (do not
  propose two Orders that change the same file at the same time), which still relies on the picking Run
  following the rules; the duplicate-title check only compares titles that are exactly the same.

## Appendix: waiting on Runs in progress does not count as an empty round (waiting_on)

In two cases a round proposes no Order, and in both it writes waiting_on in .sia/result.json besides note:

1. The files it would change are held by a Run in progress.
2. A Run in progress is already working on the condition that would move the goal forward (for example, the
   ability the goal needs next is being built by some Run), and proposing another Order would only duplicate it
   or jump ahead of it.

It is written as
`{"waiting_on": ["a-0174", ...]}` (the ids of the Runs in progress; in the material in-progress.md, it is the one
in parentheses after each Run).
When the listed Runs really are in progress (not yet ended: working, stopped halfway, waiting for the decision
maker, passed review but not swapped in yet), this round does not count as an empty round and does not close
the picking gate; no new round starts until all the listed Runs have ended, and once they have, one starts by
itself. If it is written but none of the listed Runs is in progress, it still counts as an empty round
(live Runs a-0173, a-0175, a-0177: the gate closed after two rounds and needed a person to reopen it).
The Kernel only checks whether the listed Runs are in progress. It does not judge which case applies; both cases
are handled the same way.

## Appendix: the goal repository (picking.goal_repo, 2026-12-11)

The owner uses only GitHub. The owner wants "一个能看、能定工厂目标的地方" ("a place where I can see and set the
factory's goal"), and wants picking (SIA's leader agent) to "问我、开单" ("ask me, open issues"). The goal
lives in a separate private repository (now `William2333ZZ/sia-goal`): `GOAL.md` on the `main` branch is the
goal; issues labelled `question` are picking's questions to the owner, and the owner answers by commenting on
them; `plan` is picking's next plan; `from-owner` is what the owner says to it.

Kernel config: `"picking": {"enabled": true, "goal_repo": "owner/repo"}`. Without it, everything is
exactly as before.

**Reading.** Each time a picking Run starts, the Kernel reads `GOAL.md` and all the issues there (closed ones
too) through the goal repository's desk (`desks.goal`: the same channel code as the project repository; if the
repository is not private, it does not write to it), and writes two more files in the material pack:

| File | Content |
| --- | --- |
| `planning/goal.md` | The text of `GOAL.md` as it is (at most 20,000 characters). If it cannot be read, or there is no such file, it says so |
| `planning/owner.md` | Three sections: issues the owner opened (open ones: title, body, the owner's comments); picking's questions to the owner (`question`, closed ones listed too, only the owner's comments); picking's plans (`plan`, only the owner's comments). The last line reports "另有 N 张单、M 条评论不是主人的账号写的" ("N more issues and M comments were not written by the owner's account") |

It is read in the dispatcher, with no repeated retries when the connection fails (as with
`desks.for_dispatch`). A failed read does not hold up the round: for whichever file could not be read, it hands
in the copy from the last successful read, and the start says that this round's read failed and when that copy
was read (Kernel store `state/goal-last-read.json`, written only on a successful read and ignored once the goal
repository changes). Only if it was never read successfully does the file just state the reason. The reason the
read failed is in this round's record (`picking.goal.problem`), in that round's summary in `sia status`, and in
the event `goal_repo_unreadable`.

**Whose words count as the owner's.** Only issues and comments written by the account that owns the repository
(the part of `goal_repo` before the slash, compared without case) count. What others wrote is not handed in;
only their number is reported. The Kernel's gh login is the owner's account, and what the Kernel writes there
also carries the owner's name. So: the Kernel never leaves comments there; the titles and bodies of `question`
and `plan` issues are always taken as written by the Kernel (repeating what the picking Run said) and do not
count as the owner's words; only the owner's comments under them count. This is told by label, not by the
numbers the Kernel recorded: if it crashes after making an issue and before recording its number, the issue left
behind is still recognised.

**Asking.** Each `needs_decision` a picking Run writes still goes into the decision maker's inbox, and also
becomes a `question` issue in the goal repository: the title is the question; the body has the options, which
Run asked, and how to answer. Only one issue is made per question, and the goal repository decides whether one
was already made: before making one, the Kernel lists the issues there. If there is a `question` issue written by
the owner's account with the same title as this question (whitespace merged, at most 200 characters, the same
function that makes titles), it uses that one. It does not look at the Kernel's records: if GitHub made the issue
but the reply was lost, or the Kernel crashed after making it and before recording it, the records do not have
that issue (review A1-A3). If the listing fails, no issue is made this round; the same goes when making it
fails (no connection, the repository is public). Both record the reason (`picking.goal.ask_problem`), and the
round goes on as usual; the issue is made when the same matter is raised again in a later round.

**Answering.** The owner's comment on the issue is the answer, and it shows in the next round's `owner.md`.
Closed questions are listed too, so "comment and then close the issue" loses nothing. In `carry-over.md`, one more
line goes under that matter: "也在目标仓库问了主人：#N" ("Also asked the owner in the goal repository: #N").

**Plan.** When each round wraps up, the Kernel rewrites that one `plan` issue with this round's summary (the text
of the "最近一轮" ("latest round") part of `sia status`). Which issue is again decided by the goal repository:
among the open `plan` issues written by the owner's account, the one recorded before comes first, otherwise the
newest; only if there is none is a new one opened. If the listing fails, only the recorded one is changed; if
none is recorded, none is opened this round. A failed write is recorded in `picking.goal.plan_problem`.

**Not done.** It does not change `GOAL.md`. It does not judge `GOAL.md` by who committed it: on GitHub the
committer often does not match the account (the current file does not), and only people the owner has given
access can write to `main` anyway. The owner's answer in the goal repository does not also answer the same item
in the decision maker's inbox. How the instance's rules (`docs/agents/picking-work.md` in the current version)
use these two files is for SIA to change itself.

### Considered Options

- **The owner's answers take the "reply handed to the next round" path** (`catch_up`, writing the answer back
  into the inbox or into an older round's record): each question would need its own GitHub check, and old records
  would have to change. Rejected; `owner.md` lists all issues once per round (closed ones too), and the answer is
  already stored on that GitHub issue.
- **Tell which issues the Kernel wrote by the numbers the Kernel recorded:** if it crashes between making the
  issue and recording the number, the issue is not recognised, and its body (words the picking Run wrote) would
  be taken as the owner's. Changed to telling by label.
- **Look at the authorAssociation GitHub gives (OWNER):** a repository owned by an organisation has no OWNER.
  Changed to comparing account names; in a repository owned by an organisation nobody counts as the owner, and it
  is better to take no words at all.
- **Hand in what others wrote, marked "not the owner's":** that would give anyone who can comment a way to write
  into picking's material. Rejected; only their number is reported.

### Known gaps

- The instances and the Kernel both use the owner's GitHub login (ADR-0010). What an instance with network
  access writes into the goal repository with that login cannot be told apart from what the owner wrote. This
  waits until instances no longer get the owner's login.
- Before switching back to an old Kernel that does not know `goal_repo`, first delete `picking.goal_repo` from
  the Kernel config: the old Kernel takes it as an unknown entry, and the picking gate closes because the config
  is wrong (review A5).
- The Kernel checks whether the repository is private once and keeps the answer for 60 seconds
  (`desks.PRIVATE_FOR_SECONDS`, the same as for the project repository): if the owner makes the repository public
  within those 60 seconds, the Kernel may still write to it once. This is the same as what master does for project
  repositories. Accepted (review A6).
