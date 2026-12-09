# Order 草稿的格式与可派判据

工作项 #191（#178 的第 1 步）。实现在 [sia/order.py](../sia/order.py)，案例见 [sia/tests/order_cases/](../sia/tests/order_cases/)，研究依据见 [order-intake.md](research/order-intake.md)。术语见 [GLOSSARY.md](../GLOSSARY.md)。

## 字段

一份 Order 是一个 JSON 对象，下面九个字段都必须出现（可以是空的），不能有别的字段。

| 字段 | 内容 |
| --- | --- |
| `raw_request` | Requester 的原话，非空字符串。 |
| `qa` | 问答记录 `[{question, answer, status}]`。status 取 `answered`（已答，必须有 answer）、`inferred`（推断，写进摘要请对方确认）、`pending`（待答）。 |
| `deliverable` | 要交什么。 |
| `out_of_scope` | 不含什么，字符串列表。 |
| `acceptance` | 验收条件，字符串列表，写成能观察到的结果。 |
| `line` | 选的 Line `{name, reason}`；没有合适的 Line 写 `null`。 |
| `depends_on` | 前置依赖 `[{ref, landed, evidence}]`。`landed` 必须明确写 `true` 或 `false`。 |
| `references` | 引用的别的工作项 `[{ref, content}]`，`content` 是抄进来的内容。 |
| `status` | `draft`、`ready` 或 `blocked`。 |

`order.load(路径)` 从文件读出，缺字段、类型不对时报 `OrderError` 并列出缺什么；`order.check_format(对象)` 只返回问题列表。

## 可派判据

`order.judge(对象)` 回答“能不能派”，返回 `Judgement(ok, reasons)`；不能派时每一条原因都列出来，`explain()` 给出大白话。

| 原因代码 | 什么时候出现 |
| --- | --- |
| `no_deliverable` | 没写要交什么。 |
| `no_acceptance` | 验收条件缺失（空，或只有空白）。 |
| `pending_question` | `qa` 里还有待答问题。 |
| `uncopied_reference` | 原话、问答、要交什么、不含什么、验收条件里写了 `#编号`（`references` 里的 `10` 与 `#10` 视为同一个），或 `references` 列了某项，但没有把它的内容抄进 `references`。接单的站读不到那张单。 |
| `dependency_unconfirmed` | 写了前置依赖，但没写明它是否已换上（`landed` 缺失或为 `null`）。 |
| `dependency_not_landed` | 依赖明确写了还没换上。 |
| `no_line` | 没选 Line、选的 Line 不存在，或没写理由。 |
| `bad_format` | 字段缺失或类型不对。 |

这一步只判断，不派单：由 Intake 真正派单、内核的收件与答复通道是 #178 的后续步骤。
