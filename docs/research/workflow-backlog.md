# workflow 积压后续单核实（#202）

只研究，不改代码。对象：积压的 20 张后续单（#166、#136、#116、#110、#106、#75、#74、#73、#72、#71、#60、#59、#58、#57、#56、#54、#48、#121、#63、#195），逐条对着当前运行版本（基线提交，`sia/workflow.py` 671 行、`sia/definition.py`）核实。

## 方法与口径

- 每条先读当前代码，再用 `decide` / `_walk` 写一小段历史复现（脚本放在 `.sia/`，不进仓库）。下面“依据”里的“复现”就是这类历史，输入写在括号里，输出是实际跑出来的。
- 四类：
  - **已不成立**：当前代码里没有这个问题，或前提已不存在。
  - **会出错**：仍成立，且按协议正常使用会得到错误的结果（丢信息、判错、提示误导到会做错事）。
  - **更严谨**：仍成立，但结果不会错，只是不够严、不够整齐、缺保护或缺测试。
  - **要内核**：成不成立取决于内核（`kernel/`，本仓库没有，沙箱读不到）的行为，SIA 这边无法单独确认。
- 全部 20 张的相关测试现状：`python3 -m unittest discover -s sia -t .` 334 个全部通过（核实前后一致）。
- 术语变化：原单里的 `closing`、`judge`、`_conclusions`、`_hand_back`、`_last_review` 在当前版本里分别是 `wrapup`、“审查类 Station（`node.reviews`）+ `reject_to`”、`_conclusion`、已不存在、已不存在。

## 汇总

| 类 | 条目 |
|---|---|
| 会出错 | #136-1、#74 |
| 要内核 | #48 主问题、#110-5b |
| 更严谨 | #166-1、#166-2、#110-3、#110-4、#73（动手方部分）、#72、#71、#60、#59、#58、#57（余项）、#56、#48 附带前四项、#121、#195-1、#195-2 |
| 已不成立 | #106、#48 附带最后一项（`assertIn("followups")` 太弱）、#116、#54、#110-1、#110-2、#110-5a、#75、#73（把关方部分）、#63、#57（判定部分） |

只提一张后续单（见文末），含 #136-1 和 #74 两处。

## 逐条

### #166 把关方 amend 通道

- **1. 没有工作项时只写 amend：更严谨。** 依据：`_amend_request`（workflow.py:161）`item` 为空返回 None；复现（`decide(handoff, review_copy, 把关方{amend}, item=None)`）得到 `implementer/fix`，报告为空；有 `item` 时同样的历史给出 `kernel amend`。原单描述属实。但这一轮没有做出任何判定（`_conclusion` 排除 amend-only 轮，不计退回次数），动手方空修一轮后重新交审，不会得出错误的通过/不通过；浪费一轮，且 amend 无处可落（没有任务单）。
- **2. amend 和 verdict 同时写：更严谨。** 依据：`_verdict`（workflow.py:575）只在 `"verdict" not in r` 时处理 amend；复现（`{amend, verdict:fail, report:R}`，有 item）得到 `implementer/fix` 附 R，amend 无反馈。判定本身照常生效，被丢掉的是一次写错了的请求；提示词已要求只含 amend。

### #136 收尾阶段把关方回复被当成审查结论

- **1. 收尾阶段写 verdict:pass 顶掉审查时的 followups：会出错。** 依据：`_review_turn`（workflow.py:153）只排除 `step` 以 `wrapup` 开头的记录；收尾里请求技能后的回复 step 是 `skill:<名>`，仍被当成审查结论，`_pending_followups`（:614）取最后一条 pass。复现：`handoff → review_copy → review{pass, followups:[A]} → 动手方 done → wrapup:ok{skill:code-review} → skill:code-review{verdict:pass}` 得到 `done ok`，A 被丢；最后一条带 `followups:[B]` 时只提 B。原单现象在当前版本仍然复现。把关方在收尾里调用 `code-review` 后顺手写 verdict 并不罕见（审查提示本身就是这么要求的），丢失没有任何提示，所以算会出错。

### #116 / #54 审查中请求技能后判 pass

- **已不成立。** 依据：`_conclusion`（workflow.py:146）已按“审查阶段的非技能轮、非 amend 轮”识别，`skill:<名>` 轮上的 verdict 算结论。复现（`review{skill:triage} → skill:triage{pass} → 动手方 done`）得到 `wrapup:ok`，不是 `wrapup:fail`；带 followups 时会提 followups；退回计数、`_pending_followups`、`_implementer` 的 done 检查三处用同一个 `_conclusion`。`test_workflow.py:234-241`、`test_decide_golden.py:127` 的 `_latest_review` 都已按这个口径。#116 里“要决定方先定”的取法问题已按“算结论”定下。

### #110 定义驱动的判定/闸门/收尾

- **1. 非判定节点的 reject_to / max_reworks 被静默忽略：已不成立。** 依据：`definition.check_executable`（definition.py:366）在 `decide` 开头（workflow.py:442）对非审查类 Station 节点的 `reject_to/max_reworks` 报错；自带的 `product-delivery.json` 的 review 节点 `station: review`（`node.reviews` 为真），确实会退回（复现：`definition.load` 后 review 节点 `reviews=True, reject_to=design`）。
- **2. 最后一个判定节点通过后跳过收尾：已不成立。** 依据：`_advance`（workflow.py:435）最后一个节点做完与超限退回都走 `_finish`，声明了 wrapup 就必须先收尾；`test_wrapup_gates.py` 的 `test_idle_exit_does_not_skip_a_declared_wrapup` 等覆盖。
- **3. 带参数闸门的交回目标不统一、ok:false 提示没说重新交出产物：更严谨。** 依据与复现：自定义 Line（甲出方案 → 乙是 `review_copy` 闸门）里，无参数闸门被拒，交给“历史里最后说话的角色”（`decide` workflow.py:461，得到 `甲/work`），带参数闸门被拒，交给 `g.role`（:424，得到 `乙/pr`）；两处规则确实不同。无参数闸门被拒后提示只有“内核的答复：…”，动手方只写 `{"handoff":"review"}` 没给产物，得到通用的“没有写下一步”提示（复现）。原单“缺参数时 `_hand_back`”那一支已不存在：参数来自已通过的上游产物，缺参数进不了闸门。没有错判：被拒的闸门不会被当作通过（#183 已封）；只是交回对象和提示不统一。“交回提出的节点”的含义本身要决定方定，不在本次动。
- **4. 收尾措辞写死“把关方/动手方”：更严谨。** 依据：`_reviewer_wrapup`（:670-671）“把关方审查通过，动手方已收尾。”、`_implementer`（:526）“通过，动手方已收尾”在自定义收尾角色“收尾员”下仍原样出现（复现：`wrapup{role:收尾员}` 的 done 摘要）。只影响文案；这些文字被 #63 的固定答案表钉住，改要决定方同意。
- **5a. 空的 submit_spec 不再发给内核：已不成立。** 复现（`decide(动手方{submit_spec:{}})`）得到 `kernel submit_spec spec={}`，和基线一致，没有静默吞掉；ADR-0017 讲的是 codex 第二智能体程序，与此无关，无需补记。
- **5b. `{"open_pr": {}}` 发 title=None、body=None：要内核。** 复现：`kernel open_pr title=None body=None`（`submit_tickets: {}` 同样发空参数）。内核是否校验、怎么回应，本仓库看不到；若内核拒绝，答复会交回动手方，只是多一次往返。

### #106 review_copy 连续失败没有上限

- **已不成立（SIA 一侧已封顶）。** 现状：`sia/workflow.py` 的 `decide` 对 `gate_refused` 已设上限（注释标 #106）：`refusals > MAX_RETURNS` 即按不通过收尾，`MAX_RETURNS = 2`，也就是第三次被拒就收尾，不再无限交回动手方。
- 内核答复的 `review_copy` 返回 `ok:false` 的三种情形：
  1. 实现区或把关区不再是内核建的那个目录（被换成符号链接或不再是目录）；
  2. 实现区里有不是普通文件、目录、符号链接的东西（复制时拒绝）；
  3. 复制或提交审查副本时出错（磁盘满、文件在复制途中被改动等）。
- 前两种是动手方造成的，改了才会好；只有第 3 种可能是一时的，而且很少见。内核不会因为“忙”或“稍后再试”拒绝。所以连续被拒通常说明实现区有问题。
- **结论：** `MAX_RETURNS=2` 不算紧，不另设常数。
- 出处：#467 上决定方贴的内核答复（2026-12-10，内核 seed-launch-17，读了 `kernel/workflow_host.py` 的 `build_review_copy`）。

### #75 退回上限测试没钉住边界

- **已不成立。** 依据：`test_workflow.py:224-231` 对 n=0…MAX_RETURNS 逐次断言：前 MAX_RETURNS 次不通过是 `fix`、第 MAX_RETURNS+1 次是 `wrapup:fail`；固定答案表有 `at_limit`/`limit` 用例（gen_decide_golden.py:98、110）。复现：连续 1、2、3、4 次不通过得到 fix、fix、wrapup:fail、wrapup:fail。原单提的 `…without_verdict_still_counts…` 测试已不在。

### #74 done-after-fail 的 wrapup:fail 缺 NOT_ADOPTED

- **会出错。** 依据：workflow.py:512-513 仍直接 `WRAPUP.format(...)`，不是 `_wrapup_prompt(..., False)`；复现（`review{fail} → 动手方 fix 轮 done`）得到的提示不含“没有换上”，其他不通过收尾都带。这条路径上审查副本里的 HEAD 是没被采用的候选，把关方可能以候选为现状提 issue（不通过收尾时的 NOT_ADOPTED 已把这条规矩落成检查，但这条路径漏了）。

### #73 把关方技能请求不计入退回上限

- **把关方部分：已不成立。** 依据：`_skill_streak`（:630）+ `MAX_SKILL_REQUESTS`（:41）审查阶段（:580）和收尾阶段（:655）都有连续上限，被拒的分工外技能也计入。复现：连续请求 `triage`，第 4 次得到 `wrapup:fail`。
- **动手方部分：更严谨。** `MAX_IDLE_TURNS` 只数空结果，动手方连续请求技能不被数；只剩内核资源上限。没有错判。

### #72 动手方 done 时“没有任何审查结论”

- **更严谨。** 依据：`_implementer`（:509）现在取 `_conclusion(e) or step=="review"` 的记录；`reviews` 为空而历史里有把关方轮次，只能是把关方没有 `step==review` 的记录——路由保证第一条把关方记录就是 review，走不到。保护靠路由，不靠代码。

### #71 “进入收尾”两处定义

- **更严谨。** 依据：`_conclusions` 已不存在；现在是 `_review_turn`（:153，`startswith("wrapup")`）和 `_wrapup`（:476，`startswith("wrapup:")`）两个写法。眼下结果一样（收尾阶段的把关方记录 step 都是 `wrapup:…`，`wrapup-followup`/`wrapup-op` 是内核记录，已被 `kernel` 排除）。

### #60 把核对/新发现下沉成 result.json 结构

- **更严谨（设计提议，不是缺陷）。** 依据：`_review_prompt`（:190-192）仍只用文字要求分两部分；`result.json` 没有 `prior_checks` 之类字段。要不要做、谁来读（复盘技能）需要决定方定。

### #59 第一次审查提示的固定文本比对

- **更严谨。** 依据：固定答案表按设计只钉路由、不含提示词（gen_decide_golden.py 说明“独立的措辞改动可以各自合并”）；`test_workflow.py:199` 仍只比较两条新代码产出的提示，`assertIn("逐条")` 等依赖措辞。没有错判，只是将来两条提示被同样改掉时测试发现不了。

### #58 复审提示的标签与注释

- **更严谨。** 依据：`_review_prompt`（:184、:189）注释仍写“也不提第几次”而标签是“上次的结论 {i}”，编号透露此前不通过的次数；`str(res.get("report") or e.get("output",""))` 在两者都空时产出空结论块。只影响提示文字。

### #57 不通过判定和 report 回退收成一处

- **判定部分：已不成立。** `_verdict` 的 `fails` 计数（:605）和 `_prior_reports`（:173）现在都用 `_conclusion(e)` 且 `verdict != "pass"`，口径一致（`_review_turn` 里已检查角色）。
- **余项：更严谨。** report 缺失时退回 output 的写法仍在两处（:179 用该条记录的 output，:609 用 `h[-1]` 的 output）；`_review_prompt` 的 `h` 仍有 `None` 默认值（:183）。

### #56 收尾阶段内核答复后不再带“没有换上”

- **更严谨。** 复现（`review{fail} → done → wrapup:fail{file_issue} → 内核 ok:false`）得到 `reviewer/work` “内核的答复：被拒”，不含“没有换上”。同一会话（`continue=True`）里仍看得到前面的提示，风险低，只有会话被重置/压缩才会暴露；#74 修好后是否一并带上由动手方定，不单列。

### #48 内核是否记下请求的 step；followups 重复提交

- **主问题：要内核。** 依据：`_pending_followups`（:622）用 `any(step == "wrapup-followup")` 判断是否已提，不再按条数扣除，且 followups 合成一张 issue，所以原单“逐条推进、第一条被反复提交”的说法已变；但仍依赖内核把请求的 step 原样记进历史（复现：内核记录 step 为 `file_issue` 时，把关方下一轮写 `{"done":true}` 仍会再提一次）。内核源码不可读，需要内核的维护者在 `tests/test_orchestration.py` 跑一次“判通过并带 followups”的完整流程确认。
- 附带各项（前四项都更严谨；与 #136-1 的区别见各项括号里的理由）：
  - 有待提 followup 时，把关方同一轮写的 `file_issue` 被丢掉（复现：返回 `wrapup-followup` 那张，把关方自己的请求没了；但它收到内核对那张 followup 的答复，能看出提的不是自己的，可重发，所以不算静默出错）。
  - 失败的 followup 被跳过不重试（复现：`wrapup-followup` 内核答复 ok:false 后把关方写 done 得到 `done ok`；把关方看得到失败答复）。
  - 判通过后动手方放弃时 followups 不提（复现：得到 `wrapup:fail`，不走 `_pending_followups`；这一项按不通过收尾、候选没有换上，审查时对候选提的 followups 未必适用于基线，不提是可接受的取舍，所以不算“会出错”；`verdict=="ok"` 才提）。
  - followups 的 title/body 没有类型校验（复现：`title: 5` 原样发给内核）。
  - `test_review_prompt_has_pass_criteria…` 的 `assertIn("followups")` 已拆成多条具体断言（test_workflow.py:305-308），这一项已不成立。

### #121 固定答案表测试的 _latest_review

- **更严谨。** 依据：`gen_decide_golden.py` 只用默认定义，没有自定义流程的历史，所以目前没有误判的用例；`test_decide_golden.py:127` 的 `_latest_review` 以 `step=="review"` 或把关方记录带 verdict 为准，将来加入 step 恰好叫 review 的 inspect/notes 历史时才会误判。纯测试辅助代码，不影响产品行为。

### #63 固定答案表

- **已不成立。** 依据：`sia/tests/gen_decide_golden.py`、`decide_golden.json`、`test_decide_golden.py` 已存在，覆盖单键、两键组合、内核答复 ok/ok:false、退回 1…MAX_RETURNS+1、收尾请求，并有 `test_routes_are_up_to_date` 兜底；334 个测试通过。

### #195 Line 加的要求的呈现；默认 Line 两份规矩文字

- **1. 非默认 Line 提示词里看不出哪些是这条 Line 加的：更严谨。** 依据：`_enter`（:393-395）`for c, _ in effective_criteria(...)` 丢掉来源标记；`sia/definitions/` 里没有任何 Line 给节点写 `criteria`（grep 为空），所以眼下没有实际影响；ADR-1002 只写“带上合起来的合格标准”，是否分层显示要决定方定。
- **2. DEFAULT_*_CRITERIA 与默认 Line 实际说明两份文字：更严谨。** 依据：`DEFAULT_REVIEW_CRITERIA`（:97）只被默认定义和 `sia lines` 用；把关方实际拿到的是 `ROLE_BRIEF[REVIEWER]` 和 `_review_prompt`，`_enter` 对默认定义不合并标准（ADR-1002 已写明“默认 Line 的说明不变”）。没有检查让两边一致；只影响改常量的人的预期，不改运行行为。

## 后续单（仅此一张）

标题：`workflow：收尾阶段把关方的回复不再当作审查结论；done-after-fail 的收尾提示补上“没有换上”`

要点按改动位置排序（都在 `sia/workflow.py` 及 `sia/tests/test_workflow.py`）：

1. **`_review_turn`（约 :153）/ `_pending_followups`（约 :614）——来自 #136-1。** 进入收尾（第一条 `step` 以 `wrapup:` 开头的记录）之后的把关方回复，不再算审查结论，不论其 step 是 `skill:<名>` 还是 `work`；取“进入收尾的位置”要和 `_wrapup`（:476）共用同一个判定，不要再写第二处（顺手解掉 #71）。
2. **`_implementer` 里 done-after-fail 分支（约 :512）——来自 #74。** 改用 `_wrapup_prompt(..., False)`，让这条不通过收尾带上“没有换上”说明。

**先写会失败的测试（改代码前，在 `sia/tests/test_workflow.py`）：**

- 测试 A（#136）：历史 `handoff → review_copy → review{pass, followups:[A], change_note 合格} → 动手方 done → wrapup:ok{skill:code-review} → skill:code-review{verdict:pass}`，断言 `decide` 给出 `file_issue`，title 为 A（当前得到 `done ok`）。
- 测试 B（#136 变体）：同上，但最后一条带 `followups:[B]`，断言提的仍是 A，不是 B（当前提 B）。
- 测试 C（#136 变体）：收尾里请求被拒的技能（`wrapup:ok{skill:"nope"}`），把关方随后的回复 step 为 `work`、写 `{verdict:pass}`，断言仍会提 A（当前得到 `done ok`，A 被丢）。注意不能用“内核答复之后”：默认 Line 判 ok 的收尾里，待提的 followups 会在把关方第一个非技能轮就先发给内核，之后 `_pending_followups` 已返回 None，那条路径改代码前就是对的。
- 测试 D（#74）：`review{fail} → 动手方（step=fix）{done}`，断言 `wrapup:fail` 的提示包含“没有换上”（当前不含）。
- 修好后重新生成固定答案表（`python3 -m sia.tests.gen_decide_golden`）并逐条看 diff；预计只有路由不变、提示词不进表，所以表不应变化；如变化要逐条解释。

验收：新增的 A–D 在修改前失败、修改后通过；`python3 -m unittest discover -s sia -t .` 全部通过。

**不单列的项：** #48 主问题要等内核的维护者答复（#106 已由 #467 上的内核答复了结，SIA 一侧已封顶）；#110-3 的“交回提出的节点”含义、#110-4 的措辞改动、#195-1 的分层显示都要决定方先定；其余“更严谨”各项只留在本研究记录里。
