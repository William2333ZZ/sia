# SIA is a standalone system; mixed kinds of agents are the end goal, and the seed uses only Claude Code

SIA is a standalone program that starts itself and runs its own agents. It is not a set of subagents living inside
one Claude Code session. SIA is developed by bootstrapping itself (ADR-0003).

Being made of several kinds of agents (Claude Code, Codex, dsh and the like) is still part of the end goal. But the
seed uses only Claude Code: the implementer and the reviewer are two separate Claude Code instances. Having a second
kind of agent do real work in SIA is something the seed grows on its own, and that is a true act of bootstrapping in
itself. For this, the seed keeps the agent adapter as a boundary.

## Revision history

- 2026-12-09 The first version required "the first version must connect at least two kinds of agents at once". The
  reason: with only one kind, the "agent" layer of abstraction is never tested.
- 2026-12-09 Revised, based on the user's own words: "SIA 内部由 Claude Code 动手，claude code 也负责把关，就是现在这样的"
  ("Inside SIA, Claude Code does the work and claude code also does the review, just as it is now"). After the
  revision, the seed does not require a second kind of agent to do key work. Two points take over the old reason:
  the agent adapter boundary stays; connecting a second kind of agent is listed as a candidate for the seed's
  bootstrapping. The cost is that the seed's implementer and reviewer use the same model and have the same blind
  spots. Spec #1 says how to lower this risk.

## Considered Options

- **Build it with subagents inside one Claude Code session**: rejected. Then SIA would no longer be something that
  can start on its own.
- **The seed connects both Claude Code and dsh**: the approach of this ADR's first version, withdrawn after the
  user's latest decision.
