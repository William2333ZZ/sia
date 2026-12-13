# ADR-0038: The Kernel reads both languages before it writes English

Status: proposed (2026-12-13). Slice S1 of the move to English. Code: `kernel/resuming.py` (`person_reason`),
`kernel/runs.py` (`end_segment`), `kernel/keeper.py` (`status_view`, `draft_in`, `screened_body`, `long_enough`),
`kernel/records.py` (`run_heading`), `kernel/picking.py`, `kernel/order_drafts.py`, `kernel/desks.py`,
`kernel/project_flow.py`, `kernel/merge.py`, `kernel/version_flow.py`, `kernel/limits.py` (`refusal_reason`),
`kernel/core_review.py` (`score`), `kernel/triage.py` (`parse_answer`, `IMITATES`, the warning words),
`kernel/order_drafts.py` and `kernel/workflow_host.py` (the warning words), `kernel/fake_agent.py`,
`kernel/self_check.py`, `kernel/calls.py`, `kernel/versions.py`, `kernel/line_packages.py`, `kernel/kernel_line.py`
(`SHAPE_REFUSED`, `ALWAYS_TESTS`). Tests: `tests/test_english_contracts.py`, `tests/test_screen_english.py`,
`tests/test_language.py` (the ratchet), `tests/fixtures/order_screen_probes.json`.

## Context

The owner decided that SIA works in English. The Kernel was written in Chinese, and 70 places match text against
text: words the Kernel writes and reads back later (33), words agents write that the Kernel parses (13), words in
people's Orders the Kernel screens (22), and two pins across the boundary with SIA's own part.

Three facts shape the order of work:

- The Kernel upgrades in place. Old records stay: Run states, inbox items, locked Order bodies, GitHub bodies.
- The guard can roll back to the previous Kernel at any time in the trial period. That Kernel reads only Chinese.
- A Run finishes on the Kernel copy it started with, so one dispatcher can see records two Kernels wrote.

The worst cases fail open when one side changes alone:

- A Run a person stopped is told apart by its reason's first words. A wrong read lets it carry on by itself.
- The project mark is compared byte for byte at every segment. A wrong read fails every project Run in flight.
- The keeper hid Kernel Line Runs by splitting `sia status` on the Run heading. A heading in other words, or a
  Run's own request that imitates one, showed fingerprints and approve commands to the keeper.

## Decision

1. **Expand, then contract.** This Kernel reads every stored or echoed contract in Chinese and in English. A
   contract that is stored, or read by another Kernel, keeps its Chinese written form here. Its written form
   turns English in one later step, after this Kernel has passed its trial period and is the rollback target.
   The person-stop reason waits longer: until no Kernel older than this one is kept as a rollback target.
2. **Structure before words, where a record has room.**
   - A person's stop is written as `stop_kind: person` beside its reason, and the kind replaces any kind left from
     an earlier stop. `decide` reads the kind, or either prefix. An older Kernel reading the new record still
     reads the Chinese reason. An English reason it cannot read falls to "the Kernel did not say why", which also
     waits for a person.
   - The keeper writes each Run's section of its `sia status` copy from the Run's record (`status_view`). Only the
     head is cut from the status text, before the first Run's heading. When that heading is missing, the head is
     left out.
   - Pairs written and read in one process share one constant or a boolean: the answer hand-back prefix, the
     in-progress state, the shape note's refusal tail, the Line package noun, the registered or remote check.
3. **In-process contracts are written in English now** where the text stands alone: the Run heading
   (`## Run N (id)`), the label approval's inbox `what`, and the self-change task's last line.
4. **Agents' answers are read in both languages.** English words ignore case; Chinese stays exact. The prompts
   that teach them belong to the prompt cut and must use the English words below.
5. **The Order screen only gets stricter.** English twins of every warning word, and each verb list paired with
   each object list across the languages ("raise 上限", "把 timeout 调长"). Triage's `IMITATES` adds the labels the
   Kernel's, the decision maker's, triage's and the keeper's voices write, in both languages, at a line start and
   closed by a colon or a dash, also in markup, numbered or with an aside; a line that only names the Kernel is
   left alone. Triage's English words do not match inside
   identifiers. No negation, exemption template or BASELINE word changed (ADR-0034).
6. **A ratchet.** `tests/test_language.py` caps the lines with Chinese per Kernel file. It runs on every Kernel
   candidate, so a Kernel Line Run cannot add Chinese. Slices lower the caps by hand.

## The English contract words

These are binding for the prompt cut and the later slices. Parsers accept both forms.

| contract | English |
|---|---|
| core review | `File:`, `Guarded:`, `1. holds:` / `broken:` / `unsure:`, `Checked:`, `Verdict: pass` / `Verdict: fail` |
| triage fields | `Decision:`, `Rules:` with `rule A`, `Reason:` |
| triage decisions | `approve`, `approve (only items 1, 3)`, `merge into #N`, `reject and close`, `reject and wait for #N`, `missing: a; b`, `escalate` |
| policy rule heading | `### A. ...` |
| keeper evidence | quoted text of at least 6 characters, blanks not counted; without Chinese also at least 4 words |
| self-change task | `[self-change task] file=X output=Y` |
| skill hint | `Use skill X:` |
| Order reference | `Order #N` at a line start |
| person stop prefix | `Stopped by the decision maker` |
| inbox `what` | `Order proposed by picking`, `label the Order ready-for-agent` |
| draft heading | `## Order draft (original)` |
| inbox lines | `Why you are asked to approve:`, `Picking Run's own note:` |
| approval note section | `## Note from the approval` |
| Run heading | `## Run N (id)` |
| refusal prefix | `SIA did not start: ` |

## All 70 cases after this change

"Reads" is what this Kernel accepts. "Writes" is what it writes. Case numbers follow the English plan.

| # | contract | reads | writes | later |
|---|---|---|---|---|
| A1 | Run heading in `sia status`, keeper copy | not parsed: sections come from records | English | - |
| A2 | draft heading in Order bodies | both | Chinese | English after the trial |
| A3 | why-approve line of a picked Order | both | Chinese | same |
| A4 | picking note line | both | Chinese | same |
| A5 | picked Order's inbox `what` | both | Chinese | same |
| A6 | picking's decision prefix | both | Chinese | same |
| A7 | label approval's `what` | one constant, compared in-process | English | - |
| A8 | spec / locked Order inbox `what`s | not matched | Chinese | display slice |
| A9 | answer hand-back prefix | one constant | Chinese | prompt cut |
| A10 | project mark for older Kernels | both | Chinese | English after the trial |
| A11 | approval note section | both | Chinese | same |
| A12 | person stop | `stop_kind: person` or either prefix | kind plus Chinese reason | English when no older Kernel is a rollback target |
| A13 | registered or remote check | a boolean | Chinese words | display slice |
| A14 | refusal prefix | both | Chinese | display slice |
| A15 | config-unread line | not a contract across processes | Chinese | display slice |
| A16 | guard crash text | compared with itself only | Chinese | display slice |
| A17 | overwrite placeholders | both | Chinese | English after the trial |
| A18 | work copy or Line package noun | passed in | Chinese | display slice |
| A19 | shape note refusal tail | one constant | Chinese | display slice |
| A20 | test-pick reasons | one constant each | Chinese | display slice |
| A21 | unit names and marks | one function on both trees | Chinese | display slice |
| A22 | left-behind reason | one constant | Chinese | display slice |
| A23 | trailing full stop trims | unchanged | - | display slices |
| A24 | gate character list | unchanged, kept exactly | - | never |
| A25 | continued-line mark | unchanged | - | never |
| A26 | 160-column rule | unchanged | - | - |
| A27 | core review version | changes here | - | drain approvals first |
| A28 | in-progress state | one constant | Chinese | prompt cut |
| A29 | remote check results | unchanged | Chinese | after SIA's own part reads English |
| A30 | baseline commit message | unchanged | Chinese | same |
| A31 | locked Order commit message | not parsed | Chinese | display slice |
| A32 | Kernel prefix of own commands | unchanged | Chinese | after SIA's own part changes |
| A33 | screen kind names | unchanged | Chinese | with the probe fixture |
| B1 | core review verdict | both | agents | prompt cut |
| B2 | core review item words | both, escaped | agents | prompt cut |
| B3 | `File:` | both | agents | prompt cut |
| B4 | `Guarded:` | both | agents | prompt cut |
| B5 | `Checked:` | both | agents | prompt cut |
| B6 | item count per file | unchanged | - | prompt cut keeps the asks |
| B7 | answer length cap | 12,000 characters, unchanged | - | the prompt cut that asks for English answers revisits it |
| B8 | triage answer | both | agents | SIA's own part teaches English |
| B9 | policy rule heading | already both | - | - |
| B10 | keeper evidence length | 6 characters as before; without Chinese also 4 words | - | - |
| B11 | self-change task | both | English | - |
| B12 | skill hint | both | Chinese | prompt cut |
| B13 | Order reference | both; English at a line start | old seeds: Chinese | read for good |
| C1 | Kernel tag | already both | - | - |
| C2 | Kernel words (evidence) | added English | - | - |
| C3 | negations | unchanged: softens | - | - |
| C4 | questions | added "why not", "should we not" | - | - |
| C5 | limits and permissions | added English | - | - |
| C6 | publishing | added English | - | - |
| C7 | credentials | added English | - | - |
| C8 | deleting data | added English | - | - |
| C9 | money | added English | - | - |
| C10 | repository visibility | added English | - | - |
| C11 | BASELINE | unchanged, frozen | - | - |
| C12 | exemption templates | unchanged: softens | - | needs measured English Orders |
| C13 | clause bounds | unchanged | - | - |
| C14 | Traditional map | unchanged in the screen | - | - |
| C15 | triage words | added English and Traditional, bounds that work next to Chinese | - | - |
| C16 | `IMITATES` | added the voices' labels, both languages, line start and colon | - | - |
| C17 | `fold`, `BLANKS` | unchanged | - | - |
| C18 | Kernel source words | added English and Traditional | - | - |
| C19 | strip set | unchanged | - | - |
| C20 | sentence bounds | added `. ! ?` before a blank | - | - |
| C21 | keeper policy examples | unchanged | - | prompt cut |
| C22 | screen probes | 321 to 418 | - | - |
| X1 | ADR-0023 character list | unchanged | - | never |
| X2 | exit code 71 words | unchanged | - | after SIA's own part changes |

In numbers: 19 contracts gained a reader for English (A2-A6, A10-A12, A14, A17, B1-B5, B8, B11-B13). Three are
written in English now (A1, A7, B11), and the person's stop also by kind. Nine stored ones keep writing Chinese
for the rollback (A2-A6, A10-A12, A17). Five keep Chinese because SIA's own part reads them (A29, A30, A32, X1, X2).
Thirteen screen rows only got stricter.

## Before this Kernel is switched in

- No Kernel change waits for a verdict (`kernel_approval.pending`), and `kernel_line.enabled` stays off until the
  trial period ends. A file left in `pending/` whose Run was approved and then abandoned has its verdict already:
  nothing reads it again, and it needs no `sia reject-kernel`.
- Approvals bound to an earlier `core_review.version()` are void: this change edits `kernel/core_review.py`.
- No Run is in flight, or each is stopped with `sia stop`.
- No Kernel after this one writes an English stored contract before this one has passed its trial period.

## Consequences

- A rollback from this Kernel lands on one that never sees English stored text, because this one writes none.
- A rollback from a later Kernel lands on this one, and this one reads what that one writes.
- English drafts trip the English warning words. Until English exemption templates are measured, more English
  drafts go to a person (ADR-0034).
- A Kernel Line Run cannot add a Chinese line to a Kernel file. Its new code is English.

## Glossary

Terms for every translation. Where README.md already uses one, README wins. Config keys and ids never change.

| Chinese | English | Chinese | English |
|---|---|---|---|
| 内核 | Kernel | 可改部分 | SIA's own part |
| 部门 | Agency | 产线 | Line |
| 站 | Station | 编排方案 | Workflow |
| 编排 | orchestration | 工作项, 单 | Order |
| 任务单 | locked Order | 规格 | spec |
| 草稿 | Order draft | 尝试 | Run |
| 席位 | seat | 工位 | slot |
| 决定方 | decision maker ("you" to the person) | 批准人 | approver |
| 主人 | owner | 需求方 | requester |
| 动手方 | implementer | 把关方 | reviewer |
| 选活 | picking | 看护 Agent | keeper |
| 看护程序 | guard | 分诊 | triage |
| 派活 | dispatch, dispatcher | 总控 | supervisor |
| 待办 | inbox item | 收件箱 | inbox |
| 批准 | approve | 锁定 | lock |
| 候选版本 | candidate | 运行版本 | current version |
| 版本库 | version store | 种子 | seed |
| 换上 | swap in | 换内核 | switch the Kernel |
| 试用期 | trial period | 心跳 | heartbeat |
| 回退 | roll back | 退回 (review) | send back |
| 叫停 | stop | 续做 | resume |
| 放弃 | abandon | 现场 | workspace |
| 暂停 | pause | 实现区 | work copy |
| 审查副本 | review copy | 基线 | baseline |
| 防砖化检查 | self-change check | 标准小自改 | standard self-change task |
| 静态把关 | static gate | 核心档 | core tier |
| 全范围 | scope all | 核心复审 | core review |
| 指纹 | fingerprint | 关闸 | close the Line |
| 排空 | drain | 上限 | limits |
| 兜底 | backstop | 额度 | plan usage (never dollars) |
| 凭据 | credentials | 登录 | login |
| 令牌 | token | 沙箱 | sandbox |
| 变更说明 | change note | 提问通道 | question channel |
| 长期目标 | goal | 考题 | test tasks |
| 上交给人 | escalate to a person | 合入, 落地 | merge, land |
