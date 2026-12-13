# The Kernel guards invariants, not methods; the decision maker sits outside the Kernel and deals with SIA through the Kernel's channel

The line between the Kernel and SIA's own part decides what SIA can later make of itself. Draw the Kernel too
large, and SIA cannot grow new abilities. Draw it too small, and it cannot hold. Our line: **the Kernel guards
only the invariants and the mechanisms that enforce them. It does not set the methods SIA uses to get its work
done.** (2026-12-09, proposed by the recorder, awaiting the proxy's review.)

**The Kernel** (SIA cannot change it):
- the launcher: the agents' launch arguments, the isolation rules, the read and write allowance lists;
- the isolation templates, and the tampering tests that check isolation;
- limits and billing;
- the stop switch;
- writing the delivery records;
- building, checking, swapping in and rolling back versions; the check includes the self-change check (the new
  version can still finish one standard self-change task);
- the test-task bank and the scoring runner;
- the goal;
- the channel to the decision maker.

**SIA's own part**:
- the domain, the Workflows, the roles and prompts, and the part of the agent adapters that says "how to give the
  task, how to read the result";
- SIA's own commands and tools;
- the content of change notes.

Extension points follow "may be added, but must pass the Kernel's tests", not "always forbidden". For example, to
connect a new kind of agent, SIA can write the adapter itself and pick one of the isolation templates the Kernel
provides. The Kernel first runs the tampering tests on it automatically, and turns it on only if they pass. If no
existing template fits (as with dsh, which needs a dedicated system user), it must go through a Kernel change
request.

**Kernel change request**: when SIA wants to change the Kernel, it writes a request in plain words (what to
change, why, what the risks are) and hands it to the decision maker through the Kernel's channel. Once it is
approved, a session outside SIA changes the Kernel and reruns all the tampering tests. SIA can never change the
Kernel directly. A request that involves spending money, publishing to the outside, or an action that cannot be
undone must be approved by the user in person.

**The decision maker sits outside the Kernel, in a layer of its own.** The decision maker is not code. It is a
person or a session outside SIA: today the user and the proxy share the role; later the proxy takes it. It
proposes or approves what to change, sets the test tasks and scores them (until an independent test setter
exists), receives change notes, and stops SIA. The Kernel only provides the channel between it and SIA, and makes
sure SIA cannot pose as the decision maker: the decision maker's input can come in only from places SIA cannot
write to. It is not put in the Kernel because the Kernel is code too, and outside sessions maintain it. If the
decision maker's power lived in the Kernel, "changing the Kernel" and "changing the decision maker" would be the
same thing. As a layer of its own, the decision maker can still stop SIA even when the Kernel goes wrong.

## Considered Options

- **A Kernel as large as possible, locking the Workflows too**: it holds, but SIA cannot grow new Workflows. That
  goes against the final goal.
- **A Kernel with only the stop switch**: too small. SIA could get around the limits, skip checks and rewrite
  records.
- **The decision maker as a module in the Kernel**: rejected, for the reason above.
