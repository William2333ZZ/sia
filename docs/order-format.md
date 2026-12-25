# Order 草稿的格式与可派判据

工作项 #191（#178 的第 1 步）。实现在 [sia/order.py](../sia/order.py)，案例见 [sia/tests/order_cases/](../sia/tests/order_cases/)，研究依据见 [order-intake.md](research/order-intake.md)。术语见 [GLOSSARY.md](../GLOSSARY.md)。

## 字段

一份 Order 是一个 JSON 对象，下面九个字段都必须出现（可以是空的），另有五个可选的 `source`、`serves`、`labels`、`title`、`why`，不能有别的字段。

| 字段 | 内容 |
| --- | --- |
| `raw_request` | Requester 的原话，非空字符串。 |
| `qa` | 问答记录 `[{question, answer, status}]`。status 取 `answered`（已答，必须有 answer）、`inferred`（推断，写进摘要请对方确认）、`pending`（待答）。 |
| `deliverable` | 要交什么。 |
| `out_of_scope` | 不含什么，字符串列表。 |
| `acceptance` | 验收条件，字符串列表，写成能观察到的结果。`judge` 只挡最明显的空话（见下），不判断“可观察”，那由写的人负责。 |
| `line` | 选的 Line `{name, reason}`；没有合适的 Line 写 `null`。 |
| `depends_on` | 前置依赖 `[{ref, landed, evidence}]`。`landed` 必须明确写 `true` 或 `false`。 |
| `references` | 引用的别的工作项 `[{ref, content}]`，`content` 是抄进来的内容。 |
| `status` | `draft`、`ready` 或 `blocked`。选活 Run 只能写 `draft`。 |
| `source`（可选） | 来源：`requester`（有 Requester 的需求，缺省）或 `picking`（选活 Run 自提）。来源是 `picking` 时，`raw_request` 固定写成“选活 Run 自提：goal.md 第三节第 2 条”（格式固定为“第N节第M条”或“附录第M条”，紧跟在 goal.md 后）并照抄那一条原文，`judge` 检查这个格式。 |
| `labels`（可选） | 给草稿带的标签，目前只许 `["kernel-line"]`（#676）：这张单由 Kernel Line 做，仍要决定方批准才派。选活提这类单的规矩见 [picking-work.md](agents/picking-work.md) 第 11 条。 |
| `serves`（可选；选活来源必填） | 这张单让 [验收清单](bootstrap-acceptance.md) 里哪个条件变化，一个编号，如 `B2.3`。`judge` 核对编号存在、未作废。与 `raw_request` 里的 goal.md 条号各管各的：条号说属于第三节六条里的哪一条，`serves` 说让哪个条件变化。 |
| `title`（可选；选活来源必填） | 做完以后对用 SIA 的人好在哪里，一句话。选活来源必须写且非空；写了就查：一行、最多 70 个字、不以句号结尾、不含反引号、`/`、`\`、`_`、`#`、`(`、`)`，句号后面不紧跟字母或数字，不含“实测”。 |
| `why`（可选；选活来源必填） | 今天哪里不行、对谁不行，记录里有次数就写次数。选活来源必须写且非空；写了就查：一段话（没有换行）、最多 400 个字。 |

### `title` 和 `why` 的例子

`title` 写给做决定的人和读结果的人看：说清做完以后什么变好，不写文件、函数、编号和证据（那些留在 `deliverable` 和 `references` 里）。

好的 `title`（过 `judge`）：

- `SIA starts its work even when an old folder cannot be deleted`
- `On your own Lines SIA answers in one language`

坏的 `title`（`judge` 会拦下）：

- `Make state cleanup before an agent starts tolerate a folder whose removal the operating system denies with PermissionError` —— 超过 70 个字（`title_too_long`）
- `Repair the stored mixed-language behaviour on a project's own Line package (see 实测1 and 实测2)` —— 超过 70 个字，含括号和“实测”（`title_too_long`、`title_bad_char`、`title_has_evidence`）

好的 `why`（过 `judge`）：

- `When an old work folder cannot be deleted, the next Run stops before it starts. The person who started it sees no result and has to delete the folder by hand.`

坏的 `why`（`judge` 会拦下）：

- `The Run stops before it starts.
The person has to delete the folder by hand.` —— 有换行（`why_multiline`）

`order.load(路径)` 从文件读出，缺字段、类型不对时报 `OrderError` 并列出缺什么；`order.check_format(对象)` 只返回问题列表。

## 可派判据

`order.judge(对象)` 回答“能不能派”，返回 `Judgement(ok, reasons)`；不能派时每一条原因都列出来，`explain()` 给出大白话。

| 原因代码 | 什么时候出现 |
| --- | --- |
| `no_deliverable` | 没写要交什么。 |
| `no_acceptance` | 验收条件缺失（空，或只有空白）。 |
| `pending_question` | `qa` 里还有待答问题。 |
| `uncopied_reference` | 原话、问答、要交什么、不含什么、验收条件、`title`、`why`、`line.reason`、`depends_on` 的 `evidence` 里写了 `#编号`，或 `references` 列了某项（`ref` 写 `10` 或 `#10` 都算同一编号），但没有把它的内容抄进 `references`。接单的站读不到那张单。 |
| `dependency_unconfirmed` | 写了前置依赖，但没写明它是否已换上（`landed` 缺失或为 `null`）。 |
| `dependency_not_landed` | 依赖明确写了还没换上。 |
| `no_line` | 没选 Line、选的 Line 不存在，或没写理由。 |
| `thin_deliverable` | `deliverable` 少于 10 个字。 |
| `thin_acceptance` | `acceptance` 里有一条少于 6 个字。只挡最明显的空话；“做得好”这类够长但不可观察的，`judge` 判断不了。 |
| `placeholder_reference` | `references` 里某项的 `content` 少于 10 个字，像占位（“略”“同上”）。 |
| `status_blocked` | `status` 是 `blocked`：草稿自己标明被卡住了。 |
| `kernel_names_file` | 来源是 `picking` 且 `labels` 含 `kernel-line`，但 `deliverable` 或 `acceptance` 写了文件路径（如 `kernel/x.py`）：选活读不到 Kernel 代码，这类草稿只写行为和可观察的验收。 |
| `picking_not_draft` | 来源是 `picking` 却写了 `ready`。 |
| `no_goal_ref` | 来源是 `picking`，但 `raw_request` 没有 goal.md 的节/条号。 |
| `no_serves` | 来源是 `picking`，但没写 `serves`，或写的编号在 `docs/bootstrap-acceptance.md` 里不存在。 |
| `serves_void` | 来源是 `picking`，`serves` 指向已作废的条件（标题含“作废”）。 |
| `empty_out_of_scope` | 来源是 `picking`，`out_of_scope` 为空（空列表，或只有空白）。 |
| `goal_text_mismatch` | 来源是 `picking`，`raw_request` 里“goal.md 第N节第M条”后面没有包含那一条的原文（去掉空白后比较；条目在 goal.md 里不存在也报）。“附录第M条”的原文是附录“### M.”的标题文字。 |
| `real_only_not_b28` | 来源是 `picking`，`serves` 指向验收清单“只能靠真实运行满足的条件”一节列出的编号，但不是 `B2.8`（第二类单只认 B2.8）。 |
| `no_picked_reference` | 来源是 `picking`，`serves` 是 `B2.8`（真实运行类条件），但 `references` 里没有带 `#编号` 的引用：第二类单要抄进所取的攒着的工作项。 |
| `no_priority` | 来源是 `picking`，`serves` 是 `B2.8`，`references` 里有带 `#编号` 的引用，但没有一条的内容以“（p0）”“（p1）”或“（p2）”开头：第二类单要写明所取工作项的优先级。 |
| `no_title` | 来源是 `picking`，但没写 `title` 或为空。写做完以后对用 SIA 的人好在哪里，一句话。 |
| `no_why` | 来源是 `picking`，但没写 `why` 或为空。写今天哪里不行、对谁不行，记录里有次数就写次数。 |
| `title_multiline` | `title` 有换行。写成一行。 |
| `title_too_long` | `title` 超过 70 个字。删短到 70 个字以内。 |
| `title_ends_full_stop` | `title` 以句号结尾。去掉结尾的句号。 |
| `title_bad_char` | `title` 含反引号、`/`、`\`、`_`、`#`、`(`、`)` 之一。用大白话写，文件和编号放进 `deliverable`。 |
| `title_dot_in_word` | `title` 里句号后面紧跟字母或数字。不要写文件名或版本号。 |
| `title_has_evidence` | `title` 含“实测”。证据放进 `deliverable` 或 `references`。 |
| `why_multiline` | `why` 有换行。写成一段话。 |
| `why_too_long` | `why` 超过 400 个字。删短到 400 个字以内。 |
| `bad_format` | 字段缺失或类型不对。 |

**`judge` 查不了的：** 对文档和决定的引用（如“按 docs/agents/decision-policy.md 规则 B 办”）有没有抄内容；验收条件是不是“可观察”。（`out_of_scope` 的非空、`serves`、goal.md 原文，选活来源的单现在都由 `judge` 查；来源是 requester 的 `out_of_scope` 格式上仍允许空。）这几条由写草稿的人（选活 Run）负责。

这一步只判断，不派单：由 Intake 真正派单、内核的收件与答复通道是 #178 的后续步骤。
