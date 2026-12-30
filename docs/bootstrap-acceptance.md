# Acceptance list

A picked Order names one condition here in its `serves` field. The numbers are stable: a condition that no longer holds
gets `Void:` before its title and keeps its number. Each condition stands on one line, so that `sia bootstrap-check` reads it.

`Now:` is `met`, `not met` or `cannot check`. What has not happened yet is `not met`. `cannot check` is for what may be met
already, with the proof where SIA cannot look. SIA asks its owner for that proof.

## 只能靠真实运行满足的条件

That heading says "conditions only a real run can meet". `sia/order.py` looks for those exact words, so they stay as
they are. No change to a file can meet these: B2.8 and B20.1. An Order that fixes a recorded fault serves B2.8.

## B2 SIA fixes its own faults

- **B2.8 SIA took up a fault from its own records, and the fix went in.** The records show the follow-up, the picked Order, its approval and the version that took it in, in that order. Now: not met. It has not happened here yet.

## B20 Orders finish

- **B20.1 A week of approved Orders ended in a merged change or in a reason the owner could act on.** The owner looks at the Runs of that week. Now: not met. This home has no week of Runs yet.

The owner adds conditions that a change to a file can meet, under a heading of their own, with numbers from B20 up. Some
lower numbers have a check built into `sia bootstrap-check` that is about something else. SIA may then pick work that
makes one of them true.
