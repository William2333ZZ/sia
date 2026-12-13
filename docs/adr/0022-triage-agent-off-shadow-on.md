# ADR-0022: The triage agent has three modes, off / shadow / on, and runs in shadow first

Status: accepted (bootstrap step two)

## Context

Most of the decision maker's inbox items are of two kinds: the reviewer suggests labelling a follow-up Order
ready-for-agent, and an instance asks a question in the middle of a Run.
SIA wrote its own decision rules (docs/agents/decision-policy.md, rules A-M) and a triage role description
(docs/agents/triage-role.md).
A review of 88 existing decisions in the live run showed that the rules reliably explain only about 30 of them. So
they cannot simply decide in a person's place.

## Decision

- The Kernel config `decision_maker.triage` has three modes, default `off`:
  - `off`: as today; the triage agent takes no part;
  - `shadow`: the triage agent first gives a decision, rules and a reason, shown next to that inbox item; the
    decision maker still makes the call;
    the Kernel records the decision maker's final decision and whether the two agree (kernel/channel/triage.json);
    `sia triage` shows the running agreement rate and the list of disagreements;
  - `on`: its decision takes effect at once (except for escalations); the decision maker can overrule it with
    `sia overrule <number> "reason"`.
- It handles only ready-for-agent approvals and instance questions. Specs, splitting Orders and changes to locked
  Orders still go straight to a person.
- The reply is always three lines: `决定：` ("Decision:") / `规则：规则 X、…` ("Rules: rule X, ...") / `理由：`
  ("Reason:"). For a question, the "Decision" line is the reply to the instance.
  If a line is missing, a cited letter is not in the rules, or the reply says "上交给人" ("escalate to a person")
  or cites rule L, the item goes to a person.
- The decision can also be:
  - `并入 #N` ("merge into #N"): N must be in the list of open Orders the Kernel hands over, and work on it must
    not have started; otherwise the item goes to a person.
    In on mode the Kernel carries it out: it appends this Order's body word for word to #N (if #N was locked, it
    is locked again on the appended text), then closes this Order with a note.
    In the shadow comparison it counts as "do".
  - `缺材料：<what is missing>` ("missing material:"): treated as an escalation; `sia triage` counts it apart from
    "上交给人" ("escalate to a person") and lists what was missing.
- Requeueing after a failure (rule F) does not go to the triage agent; it still goes to the decision maker's inbox.
- In on mode the Kernel hard-codes these cases to always go to a person: the Order's title or body, the reviewer's
  suggestion or the question as written literally mentions the Kernel, loosening limits or permissions,
  credentials, publishing or pushing outward, or deleting data, or has a line that looks like the Kernel or the
  decision maker speaking
  (at first the body was not screened, for fear that every item would be escalated; a review found that a body
  under a clean title could get around the screen. Checked against 42 approvals in the live run, screening the
  body too escalated only 2 more); a file path that the reviewer's suggestion says it will touch
  falls within the Kernel (`ownership.is_kernel`); the Order to approve was not filed by this Run;
  this Run has already given its limit of answers (`decision_maker.max_per_run`, default 10); the current version
  has no role description or decision rules.
- The triage agent is a separate session. It sees only the material the Kernel hands it and can write only to its
  own material directory. Its usage is charged to this Run.
  The sandbox has no GitHub login and no git remote, so the Kernel must hand over all the material (triage
  rehearsal, docs/research/triage-rehearsal.md:
  with the title alone it got only about half right, and lack of material was half the cause):
  1. the role description, the decision rules and the goal, taken from the current version;
  2. the original body of the Order in question; the reviewer's suggestion as written; the question as written;
  3. the kind of question (approve or not / question during a Run), marked by the Kernel;
  4. the state of the source Run (swapped in / failed / abandoned / in progress);
  5. the current list of open Orders (number, title, state); follow-up Orders the same source filed before.
  Facts such as the source's state always come from what the Kernel hands over, never from the reviewer's own
  account in its suggestion (in the rehearsal a suggestion said "the source has been swapped in" when it had not).
- The Kernel records every decision as a comment on the Order: those the triage agent made directly, and those
  the decision maker answered in the inbox with `sia accept/reject/answer`
  (with the note). A comment that cannot be posted goes on the catch-up list (ADR-0021), and the dispatcher posts
  it later itself.

## Consequences

- Follow-up Orders of outside projects (the `projects` mode, #594) are screened literally, body included, and
  escalated on a hit. SIA's own Orders still have only the title and the reviewer's suggestion screened
  (their bodies often say "does not touch the Kernel", so screening the body too would escalate nearly every one).
  The literal screen stops only what is said outright. The main defence is that, in the material, each line of an
  instance-written body starts with "│ ", and lines that pose as the Kernel speaking are stated not to count.
- After the triage agent approves, the lock step checks that the text is still the one it read. If it was changed
  in between, it is not locked; a new inbox item asks the decision maker to decide on the current text.
- The default is off, so switching the Kernel changes no behaviour. Moving to shadow only adds the triage agent's
  usage; it does not change who makes the call.
- A person decides when to move to on, based on the agreement rate and the list of disagreements in `sia triage`.
- In on mode the Kernel closes the Order on "不批准并关掉" ("reject and close"). If the Order is already closed
  when the decision is overruled, reopen it on GitHub first, then approve.
- Once a reply to a question is handed to the instance, it is used up and cannot be overruled. `sia triage` lists
  its reply side by side with the decision maker's, for a person to compare.

## Appendix: one-shot commands also go through the current Kernel

Switching the Kernel (ADR-0019) used to move only `serve` and its slots onto the current Kernel's code. One-shot
commands such as `status`, `inbox` and `accept`
still ran on the copy of the code where the entry point `bin/sia` lives: the live run's entry point sia-run
stayed at seed-launch-7, so after the switch to seed-launch-10
`sia status` was still old code and did not show the "total_usd has been removed" notice. Now, when the entry
point is not the current Kernel, the whole command is handed to the current Kernel's
`bin/sia` (hand_over in kernel/kernels.py). `switch-kernel` is not handed over: if the new Kernel is broken, you
must still be able to switch back from the entry point.
It is also not handed over while draining (the Kernel switch has not taken effect yet), the same as the
dispatcher.

## Appendix: separate modes for the two kinds

A real benchmark (docs/research/triage-bench-questions.md): of 14 real questions asked during Runs, the triage
agent answering blind got 0 right on its own (item 13 is the example case from the role description and does not
count).
The rest were escalations or missing material (none were confidently wrong). It scores much higher on whether to
approve follow-up Orders. So the two kinds get separate modes:
`decision_maker.triage` is written as `{"labels": mode, "questions": mode}`; labels is whether to approve
follow-up Orders, questions is questions during a Run;
each is off / shadow / on, both off by default. A single string sets both kinds to the same mode (for
compatibility). `sia triage` also splits the agreement rate and every count by kind.
Questions also get the source Run's state: which Run filed the Order in question and that Run's state, and for
each of its prerequisites (blocked_by) whether it is closed and the state of its latest Run. The most common reply
to real questions was "the prerequisite was not swapped in, this Order was dispatched too early, abandon", which
cannot be given without this material.

## Appendix: the approval note goes into the locked body

The implementer and the reviewer see only the locked body; they cannot read comments on the Order. In the live
run, the notes the decision maker wrote when approving follow-up Orders (#357 narrowed the scope,
#358 settled "the key is only the path", #363 added facts on the Kernel side) stayed only in comments and never
reached the implementer. Now, when an approval carries a note
(the decision maker's `sia accept N "note"`, the triage agent's approval in on mode, the approval of a picking
draft, or a `sia overrule` that changes the decision to approve),
the Kernel first writes the note as is into a last section of the body, "决定方批准时的说明" ("Note from the
approval"), saying who wrote it, syncs the body on GitHub, and then locks it.
An empty note adds nothing. Approving a split into locked Orders adds no note: that one note was said about the
whole batch and may not fit each Order.

## Appendix: notes and re-review for an amend; a warning first when an Order needs the Kernel's help

- When an amend to an Order within the same Run is approved, the decision maker's note goes as is into the
  Kernel's reply to the instance that asked for it, and into the relocked body
  (live run a-0157 / #363: the reviewer got only "已重新锁定" ("relocked") and not the decision maker's answer).
  Replies on the approval of a spec, a locked Order or a triage suggestion also carry the note.
- After an amend is approved, earlier review verdicts no longer count: the review copy must be reviewed again
  with code-review against the newly locked body and pass,
  before the Kernel accepts the Run as done (done_gate in kernel/workflow_host.py). The Kernel's reply states this
  step.
- #379: when a follow-up Order is filed, or an Order is locked or relocked, the Kernel scans the body. If it asks
  to change protected paths (ownership.is_kernel:
  kernel/, bin/, tests/, docs/adr/0001-0015 and so on), or asks to read the Kernel's source or to confirm under
  the real entry point, the Kernel comments on the Order,
  warns in the decision maker's report, and marks it on the inbox item awaiting approval. It only warns; it does
  not change the Order.

## Appendix: Kernel warnings reach the triage agent; the literal screen keeps samples; comparison results can be corrected

- At suggest_label, if the body carries a Kernel warning (#379), the warning goes as is into the triage agent's
  material (live run #403: it could not see the warning and suggested too wide a scope).
- Each hit of the literal screen records the word that hit and the sentence it is in: screen_hits in the triage
  record, with the latest listed at the end of `sia triage`;
  for picking drafts, in that picking Run's result (visible in the picking result of `sia status`), as the event
  screen_hit. The word list stays as it is for now; how to narrow it is decided once there are enough samples
  (live run #382 and #402 were two false blocks).
- `sia triage-note <number> agree|disagree "reason"`: the decision maker corrects the comparison result for one
  item (for example, a reject followed by a new replacement Order, so the decision was really the same).
  The statistics use the correction and mark it as corrected.

## Appendix: follow-up Orders of outside projects

For a project with its own queue (ADR-0027), the follow-up Orders its Runs filed used to go to a person every
time. On 2026-12-10 the user asked to give them to the triage agent too,
so there is a switch `decision_maker.triage.projects`: off / shadow / on, default off, one for the whole home
directory, not per project:

- `off`: as before, it suggests and a person decides; `shadow`: a person still decides, and `sia triage` counts
  project Orders separately;
- `on`: the same rules as for SIA's own Orders. `labels` must also be on for a decision to take effect directly;
  the cases hard-coded above to go to a person still go to a person.
- A single string (`"triage": "on"`) does not turn it on: `projects` must be written out.
- A project needs a goal: the decision maker writes it with `sia project goal <name> "..."`, and it is stored in
  the Kernel config (not read from the project repository: the implementer can change files there).
  The triage agent reads it, not SIA's goal, when it judges that project's Orders. For a project with no goal,
  `on` has no effect: a person decides, and `sia status` says so.
- In the material handed to the triage agent, each line of the Order body starts with "│ ", and lines posing as
  the Kernel or the decision maker are stated not to count. The same holds for SIA's own Orders.
- A suggestion recorded while the mode was shadow does not take effect on its own if the mode later changes to
  on; a person still decides.
- Questions during a project's Run, and new Orders that are not follow-ups, are decided by a person in every
  mode.
- The triage record holds `ref: "console#3"`, `project` and `repo`, with `issue` empty. To overrule, write
  `sia overrule console#3 "reason"`; it acts on the repository recorded when triage decided it.
