# Triage Labels

The skills speak in terms of five canonical triage roles. This file maps those roles to the actual label strings used in this repo's issue tracker.

| Label in mattpocock/skills | Label in our tracker | Meaning                                  |
| -------------------------- | -------------------- | ---------------------------------------- |
| `needs-triage`             | `needs-triage`       | Maintainer needs to evaluate this issue  |
| `needs-info`               | `needs-info`         | Waiting on reporter for more information |
| `ready-for-agent`          | `ready-for-agent`    | Fully specified, ready for an AFK agent  |
| `ready-for-human`          | `ready-for-human`    | Requires human implementation            |
| `wontfix`                  | `wontfix`            | Will not be actioned                     |

When a skill mentions a role (e.g. "apply the AFK-ready triage label"), use the corresponding label string from this table.

Edit the "Label in our tracker" column to match whatever vocabulary you actually use.

## Priority labels

Besides the five triage labels above, each issue also has one priority label (issue #491). Picking work uses the priority to decide order (see points 6 and 7 of rule 8 in [picking-work.md](picking-work.md)).

| Label | What it is for |
| ----- | -------------- |
| `p0` | Blocks the main line, or makes a Run do work that is thrown away |
| `p1` | Gives a wrong result, lets a check be fooled, or is about safety |
| `p2` | Wording, tidying up, or optional |

- An issue has one priority label. An issue with no priority label counts as `p2`.
- The decision maker sets the priority. Triage may suggest one (see the "Priority" line in [triage-role.md](triage-role.md)); the decision maker sets the label.

## Issues about a fault

The default Line treats an issue as a fault fix (issue #725, [ADR-1005](../adr/1005-pstack-in-default-line.md)) when it has the `bug` label, or when its body has a line of its own that says `类型：修毛病` or `Type: fix` (in any case). For such an issue, the implementer first has a check that fails because of the fault, then makes the fix. When handing the work to the reviewer, the implementer includes two outputs: the failure before the fix and the pass after it. Without both outputs, the reviewer does not pass the change.
