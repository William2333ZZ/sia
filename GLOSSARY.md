# SIA

SIA (Super Intelligent Agency) is a general-purpose intelligent agency made of several agents working together, which deals
with people directly. Its goal is that people no longer need their own development staff.

## Language

**SIA**:
A general-purpose intelligent agency made of several **agents**. It takes work from people and delivers results. Each piece of
work belongs to a **domain** and is done by a **Workflow**.
_Avoid_: software outsourcing team, developer tool

**Agent**:
An autonomous agent that can finish a task on its own, at the size of ready-made products such as Claude Code and Codex. A
member of **SIA**.
_Avoid_: model, bot, subprocess

**Requester**:
The person who brings work to **SIA**. They need not be technical. They only state what they need, answer **SIA**'s questions
that clarify the need, and do the **acceptance** of the final result.
_Avoid_: user, customer, developer

**Product**:
What **SIA** hands to the **requester** in the software delivery **domain**: software that is already deployed and that the
**requester** can use directly.
_Avoid_: code, deliverable, output

**Acceptance**:
The **requester** judges by really using the **product** whether it meets the need. It is the last step people take part in;
technical decisions along the way are not approved by the **requester**.
_Avoid_: review, sign-off

**Bootstrapping**:
**SIA** finds problems itself, decides itself what to change, improves itself and swaps in its new version, with no person
proposing or approving anything along the way; people can only look and stop it at any time. It is not a phase after
**SIA** is built, but the way **SIA** comes into being: from the **seed**, through two **bootstrapping stages**, to this form.
_Avoid_: self-evolution, self-upgrade

**Seed**:
The smallest **SIA**, built from outside **SIA**: it can take "improve **SIA** itself" as a piece of work, finish it, verify it,
and swap in a new **version**. Every later ability (delivering software to the outside included) grows from it by itself.
_Avoid_: prototype, MVP, first version

**Bootstrapping stage**:
The two steps from the **seed** to **bootstrapping**; the next opens only when there is evidence that the one before is done:
one, a person or a proxy proposes an improvement to **SIA** itself, and **SIA** makes it itself, passes the **test tasks**, and
swaps in a new **version**; two, **SIA** decides itself what to change.
_Avoid_: milestone

**Version**:
One complete state of SIA's own part. A new **version** must first pass verification outside the running **version** before it
can replace it; if verification fails, the old **version** stays as it is and can be rolled back to at any time.

**Current version**:
The **version** in use now. Each Run starts from a fresh copy of it.
_Avoid_: live version, main version

**Candidate**:
A **version** a Run produced, waiting for verification. Only if verification passes does it replace the **current version**;
if not, it does not replace it, and the **current version** stays as it is.

**Self-change check**:
A fixed check the **protected Kernel** runs on a **candidate** before the swap: it has it do a standard small self-change task,
to prove it can still change itself. It keeps **SIA** from changing itself into something that can no longer change itself.
_Avoid_: smoke test, self-test

**Decision maker**:
The party outside **SIA** that proposes or approves what to change, answers the questions about needs and trade-offs **SIA**
raises in its work, sets and scores the **test tasks**, receives the **change notes**, and stops work. Today the user and a
proxy share this role; later a proxy takes it. It belongs neither to the **protected Kernel** nor to SIA's own part.
_Avoid_: admin, owner, approver

**Implementer**:
The **agent** instance inside **SIA** that makes the actual changes. It takes a piece of work as a trusted colleague would:
whether the task is big or small, whether to ask the **decision maker** first, which skills to use, in what order, it judges
for itself. A change is done only once the **reviewer** has passed it.

**Reviewer**:
The **agent** instance inside **SIA** that judges whether the **implementer**'s change can pass: it reviews on the **review
copy** the Kernel prepares, checks against the acceptance conditions of the locked Order, and looks for reasons it should
not pass. After judging it can look back, propose improvements, give triage suggestions, and write the **change note**. It is
independent of the **implementer**, reads the implementation only, and does not change it for the **implementer**.
_Avoid_: evaluator, inspector

**Kernel change request**:
A plain-language request to people that **SIA** files when it wants to change the **protected Kernel**: what it wants to
change, why, and what the risks are. **SIA** itself can never change the Kernel directly.
_Avoid_: privilege escalation, ticket

**Protected Kernel**:
The part **SIA**'s self-changes cannot reach. It guards invariants (no crossing the isolation, no going over the **limits**, no
skipping verification and records, people can stop it at any time), not particular ways of working. The **goal**, the **test
tasks** and how they are scored, swapping and rolling back **versions**, the stop switch and the **limits** are all in it.
_Avoid_: core, kernel code

**Goal**:
A few plain sentences written by people on "what **SIA** should finally become". It is the direction for deciding what to
change in **bootstrapping**. It belongs to the **protected Kernel**.
_Avoid_: vision, requirement

**Test tasks**:
A set of small needs used to check whether a version of **SIA** really improved. Each is a plain description of the need plus
an acceptance check that runs by itself. They are split into **public test tasks** and **hidden test tasks**. They belong to
the **protected Kernel**.
_Avoid_: tests, benchmark

**Test setter**:
The party outside **SIA** that writes and replaces the **test tasks** and scores them. It uses **agents** that **SIA** does not
use inside, and shares no memory or files with **SIA**.
_Avoid_: examiner, evaluator

**Public test tasks**:
**Test tasks** **SIA** can see and use again and again in its daily iterations.

**Hidden test tasks**:
**Test tasks** **SIA** normally cannot see, replaced from time to time, to confirm that progress does not come from learning
the **public test tasks** by heart.

**Change note**:
The plain-language note **SIA** gives people each time it swaps in a new version: what changed, why, and what the evidence is.
_Avoid_: log, release notes

**Limits**:
The cap on the money and time **SIA** may spend in each round and in total. When it is reached, SIA stops by itself. It
belongs to the **protected Kernel**.
_Avoid_: budget, quota

**Domain**:
A kind of work **SIA** takes on, which decides what result it delivers. Today there is only software delivery; later there may
be hardware, algorithms, research.
_Avoid_: business line, scenario

**Workflow**:
A way for **agents** to work together, which decides which roles there are and how they cooperate. It is independent of the
**domain**, and the two combine freely. It sets the roles and the hand-offs, not how each role works inside: agents get role
descriptions and judge how to work themselves; the bottom lines that must hold are enforced by the **protected Kernel**.
_Avoid_: pipeline, process, orchestration logic

**Review copy**:
A copy of the work copy that the **protected Kernel** prepares for the **reviewer**: it has only two commits, "baseline" and
"Order #N", with fixed author and time, and carries none of the **implementer**'s plan, self-explanations, commit messages,
PR description or Run number.
_Avoid_: review branch

**Question channel**:
The channel an agent uses to ask the **decision maker**: the agent writes the question in the agreed place in its own area and
ends its turn; the **protected Kernel** passes the question to the **decision maker**, then hands the answer back to the same
session.
