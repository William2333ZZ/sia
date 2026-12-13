# The seed has only the self-change line and the guards against breaking it; SIA grows the other abilities itself

The assessment system (ADR-0004) and the abilities are not all packed into the seed. They are spread across the two
gates of ADR-0003 (2026-12-09, the agent decided for the user, revised along with the seed direction).

**What the seed must have** (built by sessions outside SIA):
- The self-change line: take the next request to improve SIA itself, change the existing code in SIA's own part,
  review the change, and swap in the new version.
- Guards against breaking it:
  - a new version is first verified outside the running version and replaces it only if it passes; if
    verification fails, the old version stays as it was;
  - it can roll back to any old version;
  - every version swap comes with a change note in plain words.
- Limits and stop.
- The protected Kernel and its real isolation, including limits on reading (ADR-0006).
- A record of the whole delivery.
- The implementer and the reviewer as two separate instances, with the reviewer read-only on the implementation.
- A guard against a single call overspending.
- Only a thin boundary between fields and Workflows; keep the agent adapter boundary.
- The channel for Kernel change requests (ADR-0007).

**Taken out of the seed, for SIA to grow itself**: local web page deployment, a library of finished products and
reopening them, a clarifying process for requesters who do not know technology, the whole line for delivering
software to others, and connecting a second kind of agent.

**Test tasks**: through both gates, the decision maker (for now the agent, ADR-0007) writes and scores them outside
SIA. No separate test writer is built.

**Preconditions for the second gate**: a separate test writer, hidden test tasks, and automatic scoring in the
Kernel.

## Rules for writing and scoring tests (from the second gate on)

- The test writer uses an agent that SIA does not use inside. The seed uses only Claude Code inside, so the test
  writer uses Codex first, and dsh also works. The shortcut of "writing tests with the same kind of agent used
  inside" is not accepted.
- A test task has two parts: a request described in plain words, and an acceptance check that runs on its own. The
  test writer writes both parts, and they are stored in the protected Kernel; scoring also runs in the Kernel. SIA
  only hands in the finished product and takes no part in scoring.
- For hidden test tasks, SIA gets back only the overall result, not which task failed where.
- People spot-check only in ways that someone who does not know technology can also do: read one task's plain
  request, use the matching product by hand, and judge whether "they match".
- Where test tasks come from: at first from the test writer; once enough real requests pile up, they replace them
  step by step.

## To prepare

- Codex: there is no executable installed on this machine, but `~/.codex/auth.json` exists, which shows it was
  logged in before (checked on 2026-12-09). It must be installed before the second gate, and tested for whether it
  can run unattended.

## Revision history

- The previous version made "fully deliver a small outside piece of software" the first gate; it was withdrawn
  after the user's correction (see ADR-0003). This revision moves version switching, rollback, change notes and
  changing existing code from later stages into the seed, because the seed's very first step is changing itself:
  without these, one bad change and there is no SIA left.

## Consequences

- When a new version is verified, it must include a check that "the new version can still do one standard small
  self-change". Otherwise SIA could change itself into something that can never change itself again, and ordinary
  feature checks would not find it.
