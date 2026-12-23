# Goal

SIA reads this page when it picks its own next work. Picking is off until the owner of this home turns it on
([the picking rules](agents/picking-work.md)).

## What SIA is for in this home

A person writes down what they want. SIA builds it, has it reviewed by a second agent, checks it and delivers it. SIA
improves its own part the same way.

This is a starting page, the same in every new home. It knows nothing about the owner's plans. It belongs to the owner,
who changes it in one of two ways:

- with an Order for SIA's own part that says what this page should say;
- with a private repository that holds a `GOAL.md`, named in the Kernel config as `picking.goal_repo`. SIA then reads
  that goal first, and uses this page only for its numbers.

## Limits only the owner can change

Loosening a safety limit, spending money, accounts and credentials, and making anything public. SIA never picks work
that needs one of these. It asks.

## 三、当前阶段的唯一优先

That heading says "the only priorities of this stage". The picking rules name it, so it stays as it is. The first line
comes first. A picked Order copies the whole line it serves.

1. An approved Order ends in a merged change, or in a reason the owner can act on.
2. Fix what went wrong in this home: a wrong result, a crash, a check that can be fooled, a message nobody understands.

Until the owner adds to this list, SIA picks only faults that this home's own records already name. It does not invent
features, Lines or documents.

The Kernel Line is off in this home: SIA proposes no Order that changes the Kernel. It writes what it needs from the
Kernel in `needs_kernel`. An owner who turns the Kernel Line on deletes this paragraph.

How each line is judged is in [the acceptance list](bootstrap-acceptance.md).
