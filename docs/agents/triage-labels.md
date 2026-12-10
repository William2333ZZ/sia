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

## 优先级标签

除上面五个分诊标签外，工作项还带一个优先级标签（工作项 #491）。选活按它排先后（见 [picking-work.md](picking-work.md) 第 8 条第 6、7 点）。

| 标签 | 含义 |
| ---- | ---- |
| `p0` | 挡着主线，或让 Run 白做 |
| `p1` | 结果会错、检查能被骗过、安全相关 |
| `p2` | 措辞、整理、可有可无 |

- 一张单只带一个优先级标签；没标的按 `p2` 算。
- 优先级由决定方定；分诊可以建议（见 [triage-role.md](triage-role.md) 的“优先级”一行），但不替决定方打标签。
