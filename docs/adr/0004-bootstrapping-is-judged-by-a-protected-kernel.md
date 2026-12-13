# Bootstrapping is assessed by a protected Kernel that SIA cannot change

When SIA changes itself, whether it "got better" is judged this way: a goal written by people sets the direction,
and the test tasks give the evidence. The goal, the test tasks and how they are scored, the way to roll back to an
old version, the stop switch and the limits all sit in the protected Kernel, out of reach of SIA's changes to
itself. Otherwise the easiest way to raise the score would be to make the test tasks easier or remove the stop
switch. (2026-12-09, the agent decided for the user: Q9 chose "goal + test tasks" and added the rules below.)

To swap in a new version, all of these must hold:

- before this round starts, it has declared "which gap in the goal it will close";
- after the change, it gives evidence that this gap really got smaller;
- both the public and the hidden test tasks are no worse than the previous version.

If not, it rolls back to the previous version on its own. Asking only for "no worse than the previous version"
would let it go round in circles and waste resources, so it must first declare the gap and then hand in evidence.

There are two groups of test tasks. Public test tasks are for everyday iteration. Hidden test tasks are ones SIA
normally cannot see; they are replaced from time to time, and they confirm that progress does not come from
learning the public test tasks by heart.

Each time the version is swapped, people get a change note in plain words (what changed, why, and what the
evidence is). No one reviewing does not mean no one knows.

When it reaches the limits (spend and time per round and in total), it stops on its own.

## Waiting for the user to confirm

- The actual numbers for the limits (spend per round, time per round, total spend): the user must set them. The
  recorder does not fill them in.

## Consequences

- Hidden test tasks must be replaced from time to time, but SIA must not take part. So the person or agent who
  writes and replaces them must be outside SIA. This is in tension with "no developer-side staff needed"; see the
  next round of questions.
- "Protected" must hold physically (SIA has no write access while it runs), not only by agreement. The exact way
  is a technical decision, settled before to-spec.
