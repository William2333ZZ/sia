# Rules go into structure and checks first, prose last; before a swap, the Kernel runs the candidate's own checks

The user's own request (2026-12-09, their words):
"我觉得你可收集以Lauren Tan的编程理念，然后来给 sia提要求，或者你现在设计的时候也考虑这个" ("I think you could
collect Lauren Tan's programming ideas and use them to set requirements for SIA, or also take them into account in
your design now"). The research and sources are in `docs/research/lauren-tan-engineering-philosophy.md`.

Decision (by the decision maker's proxy):

1. Each rule in **SIA** goes into the first layer that can carry it, in this order: change the structure, add a
   check, rely on verification, write prose. Prose written for instances (role descriptions, `CODING_STANDARDS.md`)
   covers only matters that need judgment, and stays very short; each rule says what guards it.
2. Before a swap, the **protected Kernel** runs, besides the **self-change check**, all of the **candidate**'s own
   checks in the sandbox, and the Kernel's own structure checks. If any one of them fails, there is no swap.
3. The seed version is a complete project: code, tests, glossary, decision records and specs are all in the
   version's file tree. The repository instances see in the work copy is that tree.
4. When the same kind of error happens a second time, the fix must land in the structure or check layer. One more
   reminder is not enough.

## Why

- **This is the other half of "trust Claude as you would trust a person."** The Workflow does not prescribe how to
  do the work (ADR-0012); it relies on the environment to stop mistakes. Trust comes from checks that can be
  repeated, not from reminders.
- **It matters most for a system that changes itself.** Prose written for instances belongs to **SIA's own part**:
  it gets changed, it gets over-applied, and it keeps growing. A check stays in force as long as something runs
  it. Today nothing makes the checks **SIA** adds itself run: before a swap, only "there is a change note" and one
  standard self-change task are checked. Item 2 makes the checks a gate. Then **SIA** has a way to keep its
  lessons, instead of making the same mistake again in every version.
- **Instances work from the repository in front of them.** Today the seed version has only a few source files
  under `sia/`. It has no tests, glossary, decision records or specs. So the "existing project" process
  (ADR-0008) has nothing to work with, and the reviewer's spec review has nothing to go by.

## Considered Options

- **Install Tan's skill library pstack for instances directly:** not installed. The user chose the "existing
  project" process of mattpocock-skills. Two processes side by side would break "one way to do each thing", and
  would also add to the instances' context load. Take in only the principles. (Changed on 2026-12-11 to install
  it: from then on the Kernel holds a copy of pstack and loads it into every Claude Code instance, see the "skill
  copies" section of ADR-0006. When and how the Workflow uses these skills is decided separately.)
- **Ban comments:** not copied as is. Tan's team has frameworks, types and lint to carry the constraints; **SIA**
  has none of these yet, and the notes in the Kernel still explain the boundaries to new instances. The only rule:
  comments state the lasting "why".
- **Checks only grow (a candidate cannot quietly weaken its own checks):** put off until after launch (Order #27).
  In the first version the **reviewer**'s review guards it: removing or loosening a check without a reason is a
  fail.
- **Use a model from another vendor for a second review:** put off (Order #27), to be weighed together with the
  plan for "Codex writes test tasks on its own". The user has decided that both instances in the first version
  are Claude Code.
- **Formal verification:** put off. The state changes of a Run are a good target for it later.

## Consequences

- Landed: `CODING_STANDARDS.md`; `tests/test_boundaries.py` turns the four boundary rules between the Kernel and
  SIA's own part into program checks.
- Items 2 and 3 are changes to the Kernel and the seed, done in Order #26. Which files belong to SIA's own part,
  and where they sit in the repository, is settled during implementation. The principle: each file has exactly
  one owner, and there are never two copies that drift apart.
- The candidate writes its own checks, and it can write them loosely. The first version accepts this, and relies
  on the **reviewer**'s review and Order #27 to close the gap.
- **SIA** changes versions without human review. Until the inner loop is shown not to produce bad changes, the
  **decision maker** looks at each version's change note, the changes and the instances' process records. Once
  the rollback rate is steady, SIA may run without stopping.
- ADR-0011 gets a matching addition: one Run works on one Order only.
