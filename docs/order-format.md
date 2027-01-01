# Format of an Order draft and when it can be dispatched

Work item #191 (step 1 of #178). The code is in [sia/order.py](../sia/order.py); cases are in [sia/tests/order_cases/](../sia/tests/order_cases/); the research behind it is in [order-intake.md](research/order-intake.md). Terms are in [GLOSSARY.md](../GLOSSARY.md).

## Fields

An Order is a JSON object. It must have these nine fields (each may be empty), and it may have the five optional fields `source`, `serves`, `labels`, `title`, and `why`. No other fields are allowed.

| Field | What it holds |
| --- | --- |
| `raw_request` | The Requester's own words: a non-empty string. |
| `qa` | Question and answer log: `[{question, answer, status}]`. `status` is `answered` (an `answer` is required), `inferred` (an inference, put it in the summary for the Requester to confirm), or `pending` (waiting for an answer). |
| `deliverable` | What to deliver. |
| `out_of_scope` | What is not included: a list of strings. |
| `acceptance` | Acceptance conditions: a list of strings, each an observable result. |
| `line` | The chosen Line, `{name, reason}`; `null` when no Line fits. |
| `depends_on` | Dependencies on other work: `[{ref, landed, evidence}]`, where `evidence` is the proof. |
| `references` | Other work items cited: `[{ref, content}]`, where `content` is the copied text. |
| `status` | `draft`, `ready`, or `blocked`. |
| `source` | Optional. Where the draft came from: `requester` (a Requester's Order; the default) or `picking` (proposed by a picking Run). |
| `labels` | Optional. Labels for the draft; currently only `["kernel-line"]` is allowed (#676). An Order with this label is done by the Kernel Line and still needs the decision maker's approval before dispatch. Picking rules for these Orders are in [picking-work.md](agents/picking-work.md) rule 12. |
| `serves` | Optional; required when `source` is `picking`. One condition ID from [docs/bootstrap-acceptance.md](bootstrap-acceptance.md), such as `B2.3`: the condition this Order changes. It is separate from the goal.md item number in `raw_request`: the item number says which item of section 3 the Order belongs to; `serves` says which condition it changes. |
| `title` | Optional; required when `source` is `picking`. One sentence saying what gets better for people using SIA after the Order is done. |
| `why` | Optional; required when `source` is `picking`. One paragraph saying what is wrong today and for whom; include counts when records have them. |

### `title` and `why` examples

`title` is for the decision maker and for people reading the result: say what gets better after the work, without files, functions, item numbers or evidence (those belong in `deliverable` and `references`).

Good `title` (passes `judge`):

- `SIA starts its work even when an old folder cannot be deleted`
- `On your own Lines SIA answers in one language`

Bad `title` (`judge` rejects these):

- `Make state cleanup before an agent starts tolerate a folder whose removal the operating system denies with PermissionError` — more than 70 characters (`title_too_long`)
- `Repair the stored mixed-language behaviour on a project's own Line package (see 实测1 and 实测2)` — more than 70 characters, contains parentheses and `实测` (the Chinese word for actually measured) (`title_too_long`, `title_bad_char`, `title_has_evidence`)

Good `why` (passes `judge`):

- `When an old work folder cannot be deleted, the next Run stops before it starts. The person who started it sees no result and has to delete the folder by hand.`

Bad `why` (`judge` rejects this):

- `The Run stops before it starts.
The person has to delete the folder by hand.` — has a line break (`why_multiline`)

`order.load(path)` reads an Order from a file; when a field is missing, has an unsupported name, or has the wrong type it raises `OrderError` and lists what is missing. `order.check_format(obj)` only returns the list of problems.

## Dispatch check

`order.judge(obj)` answers whether an Order can be dispatched and returns `Judgement(ok, reasons)`. When it cannot be dispatched, every reason is listed, and `explain()` gives a plain-language explanation.

| Reason code | When it appears |
| --- | --- |
| `no_deliverable` | `deliverable` is missing or blank. |
| `no_acceptance` | `acceptance` is missing, empty, or has no non-blank item. |
| `pending_question` | An item in `qa` has `status` `pending`. |
| `uncopied_reference` | `raw_request`, `qa`, `deliverable`, `out_of_scope`, `acceptance`, `title`, `why`, `line.reason`, or `depends_on` `evidence` mentions `#N`, or `references` lists an item (`ref` `10` and `#10` mean the same number), but its content is not copied into `references` with a non-blank `content`. The Station that takes the Order cannot read the other item. |
| `dependency_unconfirmed` | A `depends_on` item has no `landed`, or `landed` is `null`; it must be explicitly `true` or `false`. |
| `dependency_not_landed` | A `depends_on` item has `landed` `false`. |
| `no_line` | No Line is chosen, the chosen Line does not exist, or no reason is given. |
| `thin_deliverable` | `deliverable` is shorter than 10 characters after trimming. |
| `thin_acceptance` | An item in `acceptance` is shorter than 6 characters after trimming. This only catches the most obvious empty phrases. |
| `placeholder_reference` | An item in `references` has a non-blank `content` shorter than 10 characters; it looks like a placeholder (`omit`, `see above`). |
| `status_blocked` | `status` is `blocked`: the draft says it is stuck. |
| `kernel_names_file` | `source` is `picking`, `labels` contains `kernel-line`, and `deliverable` or `acceptance` names a file path such as `kernel/x.py`. A picking Run cannot read Kernel code, so such a draft states behavior and observable acceptance only. |
| `picking_not_draft` | `source` is `picking` but `status` is `ready` (a picking Run writes only `draft`; approval is the decision maker's). |
| `no_goal_ref` | `source` is `picking`, but `raw_request` has no goal.md item reference. The fixed form is `Picked by SIA: goal.md section N item M`, or `goal.md appendix item M`: the words `section N item M` or `appendix item M` come right after `goal.md` (digits; several items are written `items 1, 2`); a dotted form such as `3.2`, `§3`, and the appendix without an item number are not accepted. Copy that item's text after the reference. |
| `no_serves` | `source` is `picking`, and `serves` is missing, blank, or not a condition ID in docs/bootstrap-acceptance.md. |
| `serves_void` | `serves` names a condition that is void (its title contains `作废`, the Chinese word for void, or starts with `Void:`). |
| `empty_out_of_scope` | `source` is `picking`, and `out_of_scope` is empty (an empty list or only blank strings). A requester draft may leave it empty. |
| `goal_text_mismatch` | `source` is `picking`, and after the goal reference `goal.md section N item M` (section N item M) in `raw_request` there is not the text of that item (compared after removing whitespace; also reported if the item does not exist in goal.md). For the appendix form `goal.md appendix item M`, the text is the heading text of `### M.` in the appendix. If several item numbers are listed, each is checked. |
| `real_only_not_b28` | `source` is `picking`, and `serves` names a condition listed in the `Conditions that only a real run can meet` section (conditions that only a real run can satisfy) of docs/bootstrap-acceptance.md but is not `B2.8`. A second-class Order (a stored real improvement) only accepts `B2.8`. |
| `no_picked_reference` | `source` is `picking`, `serves` is `B2.8`, and `references` has no item with a `#N` ref and non-blank content. A second-class Order must copy in the stored work item it picks. |
| `no_priority` | `source` is `picking`, `serves` is `B2.8`, `references` has a `#N` item, but none of those items' content starts with `(p0)`, `(p1)`, or `(p2)` (a priority in brackets). A second-class Order must state the priority of the picked item. |
| `no_title` | `source` is `picking`, and `title` is missing or empty. Write one sentence on what gets better for people using SIA after the Order is done. |
| `no_why` | `source` is `picking`, and `why` is missing or empty. Write what is wrong today and for whom, with counts when records have them. |
| `title_multiline` | `title` has a line break. |
| `title_too_long` | `title` is longer than 70 characters in the stored string (padding counts). |
| `title_ends_full_stop` | `title` ends with `.` or `。` (the Chinese full stop) after trimming. |
| `title_bad_char` | `title` contains a backtick, `/`, `\`, `_`, `#`, `(`, or `)`. Use plain words; put files and item numbers in `deliverable`. |
| `title_dot_in_word` | A full stop (`.` or `。`, the Chinese full stop) in `title` is immediately followed by a letter or digit. Do not write file names or version numbers. |
| `title_has_evidence` | `title` contains `实测` (the Chinese word for actually measured). Put evidence in `deliverable` or `references`. |
| `why_multiline` | `why` has a line break. Write one paragraph. |
| `why_too_long` | `why` is longer than 400 characters in the stored string (padding counts). |
| `bad_format` | A field is missing, has an unsupported name, or has the wrong type. |

## What `judge` cannot check

- Whether a cited document or decision (for example, "follow rule B of `docs/agents/decision-policy.md`") copied its content. Only `#N` work item references are checked.
- Whether an acceptance condition is observable. `judge` only rejects the shortest conditions; a condition like `done well enough` is long enough but not observable.

The writer (the picking Run) is responsible for these.

This step only judges; it does not dispatch. Dispatching by Intake, and the Kernel's intake and reply channel, are later steps of #178.
