# First version: swap versions one at a time, work in parallel inside a Run; running many waits until it works

The user asked (2026-12-09, their words):
"除此之后我觉得sia第一版本是不是就需要并行了，这个启动更快 或者说多开sia" ("Besides that, I think, doesn't SIA's first version
need to be parallel, so it starts faster, or run several SIAs").

Decision (the decision maker's delegate): the first version of **SIA** does only one Run at a time, makes only
one **candidate**, and checks and swaps it in once. Parallel work happens inside a Run: when the
**implementer** judges that some pieces of work do not touch each other, it can send out subagents itself to do
them separately (a built-in Claude Code ability; mattpocock-skills' implement-spec and code-review already work
this way). In the end they are combined into the same **candidate**, which then goes through the **reviewer** and
the Kernel's checks together. Whether to work in parallel, and in how many parts, is the **implementer**'s call.
The Kernel sets no rule for it.

Several Runs at the same time, and several **SIA**s at the same time, are both left out of the first version and
logged as to-dos for after it works end to end.

## Why

- **Swapping versions is serial by nature.** Every **candidate** is changed from some **current version**. If two
  Runs go at once, the one swapped in first makes the other's starting point out of date, and the other must be
  merged and checked again. Merging two self-changes made at the same time is the biggest source of "breaking
  itself", and what the first version must prove first is exactly that "changing itself does not break it".
- **Doing it delays getting it to work.** The Kernel would need a concurrent supervisor, a merge queue, spending
  across Runs, and stopping several Runs at once. None of that exists yet, and the user's priority is to get the
  flow working first.
- **Cheap parallel work is already at hand.** The instance's allowed tools include Skill and Agent. Subagents run
  in the same process as the main instance, under the same sandbox, and their spending counts toward the same
  call's limit. This parallel work needs nothing from the Kernel, and it fits "trust Claude like a person":
  whether to split the work is its own decision.
- **Building SIA is already parallel.** Today several sessions outside SIA work on different locked Orders at
  the same time, each in its own working copy. That speed is already gained.

## Considered Options

- **Parallel work at the Kernel level (several Runs at once, plus a merge queue):** postponed, for the reasons
  above. After it works end to end, **SIA** itself is the right one to propose it: it needs Kernel changes, so it
  goes through a Kernel change request.
- **Several SIAs, each changing the same copy of itself:** rejected. Each **SIA** has its own home directory and
  version store (the run lock is per home directory, so mechanically several can run already). Changing at the
  same time, each would change its own copy and fork into several different "selves". In the end someone would
  have to merge them, and that someone would be a developer again, which goes against the final goal.
- **Several SIAs, each doing the same improvement, keeping the best (a race):** postponed, promising. It needs no
  merge: one winner is picked by its **test tasks** score, and the rest are dropped and start again from the
  winner. The cost is spending several times as much, and the Kernel has to support "bring in a checked version
  from another SIA".
- **Several SIAs, each for a different project or area:** postponed until there is a second project. Then running
  several is right, and their version stores should be separate anyway.

## Consequences

- A Run does only one Order. Parallel work splits the parts of that Order that do not touch each other. Each part
  passes its own checks before they are combined. Putting several unrelated Orders into the same **candidate**
  means they are all thrown away together when the check fails, and can only be rolled back together (added
  2026-12-09; see ADR-0013 for why).
- When a Run works in parallel, whether the subagents' spending really counts toward the single call's limit has
  not been tested yet. The locked Order that connects real Claude Code (#15) checks it. If it does not hold, the
  Kernel has to count it separately.
- The total spending limit is kept per **SIA** home directory. Before running several in the future, there must
  first be one overall limit across all **SIA**s. Otherwise running several multiplies the limit by their number.

## Measured later (locked Order #15, 2026-12-09)

Subagents' spending counts toward the call's `total_cost_usd` (measured: holds), so the Kernel's accounts include
subagents. But a single `--max-budget-usd` cannot stop subagents overspending within one turn (measured: limit
$0.15, spent $0.27). See the "Measured" section at the end of ADR-0012 and how the Kernel counts.
