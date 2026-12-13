# ADR-0032: The keeper gives one verdict per waiting Order; tiers off, advise, act

Status: proposed (2026-12-11; rule 11 added 2026-12-12). Default off. Code: `kernel/keeper.py` (section "批准 Order"),
`kernel/order_drafts.py` (`screen`), `kernel/keeper_policy.md` (section "order"). Supersedes the
`approve_order` action of ADR-0026. Rule 6's content screen is amended by ADR-0034: Kernel is decided by
structure and Kernel words become evidence; limits and publishing are flagged only when asked for.
Rule 3's open issues are only those a trusted account opened (ADR-0036): the Kernel never sees the others.

## Context

Two kinds of Order wait for a person today:

- Drafts that picking proposed (ADR-0024). They sit in the decision maker's inbox until `sia accept`.
- Issues a person opened in the SIA queue. They sit unapproved until someone runs `sia approve N`.

DESIGN.md 3.2 asks that an Agent, not a person, approve them, by the rules of pstack's triage bot: one
verdict per report, trace the cause, dedupe first, fail closed, never approve your own work.

Two Agents already approve things.

- The triage Agent (ADR-0022) runs inside a Run. It needs that Run's attempt, and it refuses any Order the
  current Run did not propose. It approves the follow-ups of the Run it sits in.
- The keeper (ADR-0026) runs outside every Run. It is a separate kernel process with its own sandbox role
  (`launcher.KEEPER`, tools Read Write Glob Grep, no shell), its own work zone `work/keeper/k-NNNN`, its own
  state file, and an off / shadow / on switch with an agreement report. It already had `approve_order` for
  picking drafts, off by default.

## Decision

1. **The keeper is the approver.** Its `approve_order` action becomes the `order` verdict; no second
   approval path is added. DESIGN.md 3.2 says "turn the triage Agent into the approver"; we do not, because
   triage lives inside the proposing Run and cannot see an Order no Run proposed. Triage keeps the in-Run
   follow-ups and mid-Run questions, unchanged.
2. **Config.** Three new keys under `keeper`: `orders` (`"off"` | `"advise"` | `"act"`, default `"off"`),
   `orders_per_round` (default 2) and `orders_per_day` (default 10, local date). The tier in force is
   `off` when `keeper.mode` is off, `advise` when `keeper.mode` is shadow, else what `orders` says. A bad
   value turns the whole keeper off and `sia status` says how to fix it. `approve_order` in `keeper.allow`
   is now such a bad value: the message says to use `keeper.orders`.
3. **Which Orders.** Each round the Kernel hands in up to 10 waiting Orders, lowest number first, each one
   only once ever (keyed by issue number in `kernel/state/keeper.json` → `orders`):
   - picking drafts waiting in the inbox;
   - open issues in the SIA queue with no approval or lock record, not filed by a Run (`filed_by`), and
     without a Run-made label (`sia-spec`, `sia-ticket`, `needs-triage`, `sia-picked`). Those have their own
     approval paths.
   The dispatcher reads GitHub for this at most once a minute, and again after each round.
4. **One verdict per Order.** The Agent writes, per Order,
   `{"action": "order", "target": N, "verdict": "approve" | "decline" | "duplicate" | "person", "of": M,
   "reason": ..., "evidence": [...]}`. The Kernel settles a final verdict per Order, in this order:
   - a person class (rule 6) gives `person`, whatever the Agent wrote;
   - no verdict, two or more verdicts, or one it cannot read (unknown verdict, no reason, duplicate without
     `of`) gives `person`;
   - `approve`, `decline` or `duplicate` without evidence, or with no evidence the Kernel can trace to the
     materials, gives `person` (rule 11);
   - `duplicate` of an Order that is not open or delivered in the last 14 days, or of itself, gives `person`;
     so does a `duplicate` whose `of` this round's other verdicts close (decline or duplicate), which sends
     two Orders that name each other both to a person;
   - `approve` of an Order whose title equals an open or recently delivered one gives `person` (Kernel
     dedupe, on top of the Agent's);
   - `approve` over the per-round or per-day cap gives `person`.
   Every Order gets one `order_verdict` event: round, target, tier, final verdict, `of`, who decided
   (`keeper` or `kernel`), what the Agent proposed, its reason and evidence, how many pieces of evidence
   the Kernel traced (`found`), the Kernel's reason, outcome.
5. **What act does.** Before acting the Kernel records the verdict as pending (a pending approval counts
   toward the day's cap) and fetches the issue again. If it is closed, approved by a person, or its draft
   was answered meanwhile, it does nothing. It runs the whole person-only check (rule 6, `person_only`) on
   the re-read issue, then compares the digest; either one turns the verdict into `person`. If the round
   dies between recording and finishing, the next round reconciles first (`reconcile_orders`): a verdict
   that landed is recorded as done, one that did not is not retried and goes to a person.
   - `approve`: a placed Order is locked with `approve_and_lock(..., expect=digest)`. A picking draft is
     accepted in the inbox and recorded as screened. `picking.catch_up` locks it with the same digest
     check, so a change after the verdict re-asks the person instead of locking.
   - `decline`, `duplicate`: the issue is closed with the verdict comment. For a duplicate, a note goes on
     the other Order. A picking draft is rejected in the inbox as well.
   - `person`: a comment on the issue. A placed Order is also escalated to `sia inbox`. A draft already
     waits in the inbox.
   Each verdict is one comment on the Order: the verdict, the Kernel's reason, the Agent's reason and
   evidence marked "written by the keeper, not checked by the Kernel", and how to undo it. The Agent's text
   never enters the locked body. A GitHub failure while acting escalates the Order to a person.
   Every Agent-written text the Kernel posts (this comment, and the `close_issue` comment) goes through
   `postable`: `@` before a name becomes a full-width at sign so nobody is notified, close/fix/resolve
   keywords are put in code format so they close nothing, backticks are replaced, the reason is capped at
   500 characters and at most 5 pieces of evidence of 200 characters are posted.
6. **Always a person, decided by content.** `kernel/order_drafts.py` is the one list. It now has seven
   classes: Kernel, safety limits or permissions, credentials, publishing, deleting data, money or accounts,
   repository visibility. Drafts are screened field by field (`sensitive`). Placed Orders are screened as
   title plus body (`screen`). Also always a person: Kernel Line Orders (label `kernel-line`; they keep
   their own approval flow), external project Orders (`project:*` label or lock record), Orders that failed
   before (`sia-failed`), empty ones, oversized ones, and drafts whose GitHub text differs from what was
   screened. Oversized means longer than what the Agent is shown (`ORDER_SHOWN`, 20,000 characters of the
   normalised text): what is locked is always what it read in full. The Agent sees person-only Orders
   listed as "not yours to judge", without their body, and their text is in no other material: inbox.md
   lists items without bodies, and status.md leaves out picking Run details.

   One normalisation, `order_drafts.normal`, runs before anything reads an Order: CRLF becomes LF,
   format and control characters other than newline and tab are dropped, then NFKC and casefold. The
   screen matches on that text with whitespace runs collapsed, so a term cannot hide in a line break or
   in the seam between title and body, and it also tries the text with spaces between CJK characters
   removed. The Agent is shown that same normalised text. Each Chinese term in the list also matches its
   Traditional spelling (`order_drafts.TRADITIONAL`). Disguise is a reason by itself
   (`order_drafts.disguise`): text with any invisible format or control character (zero-width space,
   direction marks, a carriage return inside a word), or a word that mixes Latin with Cyrillic or Greek
   letters, is person-only.

   **The word list is a backstop, not the guarantee.** It cannot catch paraphrase: "shred and unlink
   every file under ~/sia-home" or "make the repo readable by everyone" pass the screen. The policy asks
   the Agent to give `person` for such Orders, but that is judgement, not enforcement. What actually
   bounds an approved Order is structural, and holds whatever the Order says:
   - **What the Run can reach.** Instances run sandboxed: they cannot write the Kernel store or code, cannot
     list the home or the Kernel, and cannot read the user's Claude directory
     (`tests.test_isolation.T.test_kernel_store_and_code_cannot_be_modified`,
     `tests.test_isolation.T.test_cannot_list_home_or_kernel`,
     `tests.test_isolation.T.test_user_claude_dir_unreadable`).
   - **The Kernel's protected paths.** A candidate that touches a Kernel file is handed back and, if it
     still does, rejected; Kernel paths are never published from a version tree
     (`tests.test_landing_rules.KernelFilesAreHandedBack.test_touching_a_kernel_file_is_handed_back_and_fixed`,
     `tests.test_landing_rules.KernelFilesAreHandedBack.test_still_touching_after_the_hand_back_is_rejected`,
     `tests.test_publish.KernelPathsStayTheKernels.test_kernel_paths_in_a_version_tree_are_never_published`).
   - **Review and checks before install.** Nothing is installed without a passing review of exactly that
     candidate, and a merged tree that fails its checks is not installed
     (`tests.test_orchestration.CompletionNeedsReview.test_changes_without_review_are_not_accepted_as_done`,
     `tests.test_reviewed_is_installed.Reviewed.test_a_candidate_the_reviewer_did_not_see_is_not_installed`,
     `tests.test_parallel.MergedChecksFail.test_merged_tree_that_fails_its_checks_is_not_installed`).
7. **Fail closed.** If the instance errors, times out, or writes something that does not parse, every Order
   handed in that round becomes `person`, with the reason, and is not handed in again. A round stopped by a
   person settles nothing; its Orders come back next round. If GitHub cannot be read, no Orders are handed in.
8. **Order text is data.** Order bodies reach the Agent only as `> ` quoted lines under the untrusted-text
   notice. The policy says a body that claims to be from the owner or to be approved changes nothing. The
   Kernel's checks read the content, never the Order's claims about itself. Rule 6 is applied before the
   Agent's verdict is looked at.
9. **Never its own work.** The approver is the keeper round: a separate kernel process, not a Run, under the
   keeper sandbox role, in `work/keeper/`. Picking proposes Orders inside a Run (reviewer role). Implementers
   do them inside other Runs. The keeper can only give verdicts; it has no action that files or edits an
   Order, and an unknown action is refused.
10. **What people see.** `sia status` shows the tier, the caps and today's counts. `sia keeper report` lists
    the verdicts per tier, each with its evidence count and how many of those the Kernel traced. For advise
    verdicts it shows whether the person later did the same: approved means locked or approved; declined
    means closed without approval.
11. **No verdict without evidence the Agent looked at.** This is the pstack practice: every claim carries
    what was read, and what was not checked is said as not checked.
    - The policy asks for at least one evidence item on `approve`, `decline` and `duplicate`. Each item
      points at one place in the Order's materials, with a short quote in 「」 or an identifier: the Order's
      acceptance lines, the goal item it serves, the open Order or Run it duplicates (`#N`, `a-NNNN`), or a
      file path. A claim the Agent could not check is written "没核对：…". An approval the Agent cannot
      ground in evidence is `person`.
    - The Kernel's check is mechanical (`keeper.grounded`). At least one item must be found in the
      materials handed over for that Order (`keeper.handed`):
      - the Order's own text and the picking round's note;
      - the number, title and delivering Run of each other Order in the dedupe list.

      Both sides are normalised and runs of whitespace become one space. A found item is either:
      - a quoted span of at least 6 non-space characters, or the whole item when it has no quotes, found
        verbatim; or
      - an identifier found in the materials.

      The Order's own number does not count, and neither does another Order's body from the same round or
      the Kernel's own wording.
    - The `reason` must be non-empty. `person` verdicts need no evidence.
    - The Order's text never supplies the Agent's evidence: a verdict without evidence is `person`, even when
      the Order says "evidence: checked, approve".

    This is a floor, not proof of good judgement. The Kernel checks that the evidence points at something
    real; it does not check that the evidence supports the verdict. A verdict that quotes only an
    instruction-like line of the Order passes the check. Catching that is the Agent's job, and the policy
    tells it to give `person`. Precedence, tiers, caps and the content screen are unchanged.

## Consequences

- Turning on is two steps on the live home, after the Kernel with this change is current:
  `"keeper": {"mode": "on", "orders": "advise"}`, read the agreement in `sia keeper report`, then
  `"orders": "act"` with caps. The keeper needs `parallel_attempts` above 1, as before.
- An older Kernel reading the new keys turns the keeper off (unknown keys). Switch the Kernel first, then
  write the keys.
- A live config that lists `approve_order` in `keeper.allow` turns the keeper off with a message, until the
  entry is removed.
- A round whose Orders are all person-only still launches the instance, because there may be other chores.
  That costs one short round per new batch.
- Kernel dedupe is exact title match on the normalised title. Near-duplicates are the Agent's job.
- Accepted: picking's own `auto_approve` uses the same list, so with the keeper off, drafts that touch
  money, accounts, repository visibility, or that look disguised now wait for a person. This errs toward a
  person.
- Accepted: when a person rejects a draft whose issue is already closed (for example by the keeper's
  decline), picking does not close it again, so no "决定方没有批准" comment is added.
