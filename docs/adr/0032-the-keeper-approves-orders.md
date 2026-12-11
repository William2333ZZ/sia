# ADR-0032: The keeper gives one verdict per waiting Order; tiers off, advise, act

Status: proposed (2026-12-11). Default off. Code: `kernel/keeper.py` (section "批准 Order"),
`kernel/order_drafts.py` (`screen`), `kernel/keeper_policy.md` (section "order"). Supersedes the
`approve_order` action of ADR-0026.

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
   - no verdict, two or more verdicts, or one it cannot read (unknown verdict, no evidence for approve,
     decline or duplicate, duplicate without `of`) gives `person`;
   - `duplicate` of an Order that is not open or delivered in the last 14 days, or of itself, gives `person`;
   - `approve` of an Order whose title equals an open or recently delivered one gives `person` (Kernel
     dedupe, on top of the Agent's);
   - `approve` over the per-round or per-day cap gives `person`.
   Every Order gets one `order_verdict` event: round, target, tier, final verdict, `of`, who decided
   (`keeper` or `kernel`), what the Agent proposed, its reason and evidence, the Kernel's reason, outcome.
5. **What act does.** Before acting the Kernel fetches the issue again. If it is closed, or its draft was
   answered meanwhile, it does nothing. If its title, body or project labels changed since the round began,
   the verdict becomes `person`.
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
6. **Always a person, decided by content.** `kernel/order_drafts.py` is the one list. It now has seven
   classes: Kernel, safety limits or permissions, credentials, publishing, deleting data, money or accounts,
   repository visibility. Drafts are screened field by field (`sensitive`). Placed Orders are screened as
   title plus body (`screen`). Also always a person: Kernel Line Orders (label `kernel-line`; they keep
   their own approval flow), external project Orders (`project:*` label or lock record), Orders that failed
   before (`sia-failed`), empty or oversized ones, and drafts whose GitHub text differs from what was
   screened. The Agent sees these listed as "not yours to judge", without their body.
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
    the verdicts per tier. For advise verdicts it shows whether the person later did the same: approved means
    locked or approved; declined means closed without approval.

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
- Kernel dedupe is exact title match after whitespace and case folding. Near-duplicates are the Agent's job.
