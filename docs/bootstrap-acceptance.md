# 自举验收清单

## 只能靠真实运行满足的条件

下列条件只有在真实运行里实际发生过才算满足，仓库里的代码、文档、测试都不能让它们由“不满足”或“查不了”变为满足：B1.6、B2.4、B2.8、B3.7、B4.7、B5.5、B6.4、B7.4、B8.4、B9.4 和整体闭合的 C1。**选活 Run 不为“让它们变满足”提单**；第二类单（攒着的真实改进）可以把 `serves` 写成 B2.8，含义见 [选活的规矩](agents/picking-work.md) 第 8 条；它们现在的状态只由决定方在仓库外核对后回填，需要说明的写进 `notes.json` 的 `needs_backfill`（见 [选活的规矩](agents/picking-work.md) 第 8 条）。

## 仓库内可满足、选活可以为它提单的条件

下列条件只靠改仓库就能由“不满足”变为满足，选活 Run 可以为它们提单（做条件本身要求的事）：B1.7、B2.9、B2.10。它们在各自的步骤里标题带“仓库内可满足”，不计入每步 3–6 个的数量，也不参与“最后一个是端到端”的判断（各步的端到端仍是 B1.6、B2.8）。以后决定方新增这类条件，也列在这一节，并同样在标题里标“仓库内可满足”。

[目标](goal.md) 第三节的六条（照主人 `GOAL.md` 的六项 Current priorities），每条怎么算做成、谁用什么命令查。编号稳定（B 大组号.序号；大组与第三节各条的对应见下面“对应关系”），选活草稿可以直接引用，例如“让 B1.3 由不满足变为满足”。编号只增不改；条件作废就在原处标“作废”（写在条件标题里），不复用编号。要在某条的端到端条件后面加普通条件时，先把原端到端条件标作废，再依次往后加新条件和新编号的端到端条件（最后一个未作废条件仍须是端到端）。数量（3–6 个）和“最后一个是端到端”只算未作废、且标题没标“仓库内可满足”的条件；全部编号（含作废的）仍须唯一、连续。

**对应关系**：第 1 条：B1、B5；第 2 条：B2；第 3 条：B6；第 4 条：B7；第 5 条：B8；第 6 条：B9。B3（自己选下一件事）、B4（自己改内核）不单独对应某一项优先，属于 GOAL.md 的“It also improves itself the same way”，条件照旧有效。B1 到 B4 的大组标题和条件是照改写前的第三节四条写的，编号只增不改，所以原样保留：B2 的标题“SIA 自己分诊后续单”现在对应第 2 条（由 Agent 批准 Order，例外才问主人）；B3.4 标题里的“四条”现在指第三节的各条。B5 到 B9 的条件只从 GOAL.md 的六项 Current priorities 和 What "done" looks like 的四点推出。

**“现在”怎么写**：只写在仓库里能证实的。写“满足”的附证据；证实不了的写“查不了：缺什么”，不猜。标为“查不了：缺内核…”的条件，由决定方在仓库之外核对并把结果回填；实例不要猜。盘点基于本文件提交时的仓库。

**回填（2026-12-10，内核 seed-launch-12）**：内核侧事实由决定方回填（决定方在仓库外核对）；本次只改各条件的“现在”，条件本身不动，需要重写的按上面的编号规矩作废并另起新编号。“查不了”不算“不满足”：选活 Run 不为“查不了”的条件提实现类的单（见 [选活的规矩](agents/picking-work.md) 第 8 条）。

**回填（2026-12-12，内核 seed-launch-46）**：这次回填的是 B5.1 到 B5.4、B6.1 到 B6.3、B7.2、B7.3、B8.1 到 B8.3、B9.1 到 B9.3 共 15 条，由决定方在仓库外核对；只改各条件的“现在”，条件本身、“怎么查”和编号不动。每条“现在”的写法：开头一个状态词，括号里写“2026-12-12 决定方回填，内核 seed-launch-46”和一句中文概括，后面是决定方答复的英文原文，逐字照抄。开头那个词的取法：答复明说 satisfied 的写“满足”；明说 not satisfied 的写“不满足”；答复是“已做出并有测试、真实里还没发生过”“已交付、还没有人真实用过”“重做还没换上所以谈不上”的，仍写“查不了”，冒号后写明缺的是真实发生的记录，不是缺内核代码。理由：这几条的“怎么查”要的是一次真实发生的记录，现在没有；写“不满足”会让以后的选活为已经做出来的东西再提实现的单，写“满足”又没有证据。B5.5、B6.4、B7.4、B8.4、B9.4 五条端到端条件这次没有回填。

**回填（2026-12-12，内核 seed-launch-57）**：这次改的是 B6.1、B6.2、B6.3 三条的“现在”，条件本身、“怎么查”和编号不动；上一段记的是 seed-launch-46 当时那次回填，原样留着。依据是决定方在目标仓库 3 号问题单下的一句答复，英文原文逐字照抄：The Kernel redesign (priority 3) is complete and in use since seed-launch-57. 这是 Kernel 一侧的事实，仓库里证实不了。答复只有这一句，没有逐条细节：哪一处是 Run 状态的唯一主人、共用的收尾在哪、换上后的复查做没做，都没有说，等决定方回填。开头那个词的取法：GOAL.md 第 3 项的原句是 The Kernel redesign (one owner for Run state, one ending for the three Lines)，括号里的两件事正是 B6.1 和 B6.2，答复说第 3 项 complete and in use，所以这两条写“满足”；B6.3 的“怎么查”要的是换上之后的复查记录，答复里没有，仍写“查不了”。B6.4 这次没有回填。

**回填（2026-12-13，第 529 次 Run 的记录）**：这次改的是 B4.1、B4.2、B4.3、B4.6 四条的“现在”，条件本身、“怎么查”和编号不动；B4.7 不动，前面几段回填原样留着。依据是内核递给选活的材料（`planning/recent-runs.md`）里第 529 次 Run 的记录，原文逐字照抄：第 529 次 Run「#792 [Kernel] 派活进程先换 Kernel 再读配置（#710 拆小重提的第 1 件，只做这一件）。要达到的行为：派活进程发现运行的 Kernel 已经换了（…」：已完成——Kernel 改动已经批准并换上（coordinator 于 2026-12-13T09:44:42+08:00 批准）：seed-launch-62-a1a4b56f → kl-a-0529-65b52c69。换上之前的现有检查里有 2 项在检查环境里旧 Kernel 也过不了（要真实登录等），没有算，要在有登录的地方另跑（事件 kernel_checks_not_runnable_here 里有名单）。新开工的 Run 用新 Kernel，派活进程下一轮自己换过去；之后是试用期，出问题由看护程序换回上一份好的。手动回去：`sia switch-kernel --back`。 记录照抄到此为止。为什么照这份记录写：决定方对这四条回填的答复（出自 `planning/carry-over.md`，四条的答复是同一段）要求照 #792 的 Run 的记录标，英文原文逐字照抄：Decision-maker: facts for this condition as of 2026-12-13. Run 499 installed a Kernel change built by a Run and approved by fingerprint. Since then Kernel Run 523 (#755) passed review on its third round but hit the 60-minute Run limit before closing; its change was carried in by hand (PR 791), so it does not count as a Run-landed Kernel change. The Kernel now runs far fewer tests before review (PR 795, live as seed-launch-61), so #792 is the next real attempt. Mark the condition from the record of #792's Run, not from this answer. 答复照抄到此为止。这是 Kernel 一侧的事实，仓库里证实不了；选活读不到 Kernel，记录是照抄的，没有自己核对。开头那个词的取法（照上面“现在”怎么写那一段：写满足的附证据，证实不了的写查不了并写明缺什么）：B4.1 的“怎么查”要的是取一个内核变更、看实现者是 Run 而非人的手工提交，这次正是，所以写“满足”；B4.2、B4.3、B4.6 的“怎么查”要的东西记录里只有一部分，仍写“查不了”，冒号后写明缺什么，括号里写明记录里有什么。记录没说的（跑了哪些检查、是哪一档批准）一律算缺，不猜。答复里提到的 #755 的改动是手工带进去的，不算这四条的证据。

**bootstrap-check 的口径**：它只自动查仓库内能证实的条件；没有检查函数的条件仍报“查不了”（退出码不为 0），并附上本清单“现在”的回填值，标明“回填，非自动检查”。

**命令**：`测试` 指在仓库根目录运行 `python3 -m unittest discover -s sia/tests -t .`。`sia status` 目前不存在（`sia/commands.py` 只登记了 `versions`、`board`、`lines`），凡引用它的条件都要先由内核或 `sia/commands.py` 提供。

## B1 无人值守时不失控

- **B1.1 单个 Run 内空转会收尾。** 实例连续 `MAX_IDLE_TURNS` 轮没说下一步，Run 按不通过收尾并写明原因。怎么查：`sia/workflow.py` 的 `MAX_IDLE_TURNS`，加 `sia/tests/test_workflow.py` 的相关测试。现在：满足（常量与收尾逻辑都在，测试通过）。
- **B1.2 单个 Run 内连续请求技能超过 `MAX_SKILL_REQUESTS` 次会收尾。** 怎么查：`sia/tests/test_workflow.py`、`sia/tests/test_wrapup_gates.py`。现在：满足（`sia/workflow.py` 有 `_skill_streak` 判断并收尾）。
- **B1.3 跨 Run 连续失败 5 次后不再派活。** 连续 5 个 Run 失败或作废后，调度停止派新活；`sia status` 显示“已暂停”和原因（哪几个 Run、几次）。怎么查：需要内核提供调度记录和 `sia status`。现在：满足（内核 seed-launch-10 已换上：按程序分开计，一家最近 5 次都没做成即暂停给它派新活；内核测试 tests/test_gates.py；真实运行里尚未触发过）。
- **B1.4 暂停后人能一步恢复，恢复前不会自己重新开跑。** 怎么查：需要内核提供恢复命令，并在记录里看到暂停到恢复之间没有新 Run 被派出。现在：满足（命令 `sia unpause`；内核测试 tests/test_gates.py；真实运行里尚未用过）。
- **B1.5 额度用尽时自己等，恢复后接着做。** 额度用尽时，进行中的 Run 不记成失败，不计入 B1.3 的连续失败数；额度恢复后同一件事继续。怎么查：需要内核提供额度状态和 Run 记录（该 Run 的状态不是 failed，且有“等额度”记录）。现在：满足（套餐撞限时该 Run 按叫停处理、不算失败，到点自动续做；内核测试 tests/test_gates.py；真实运行里尚未触发过）。
- **B1.6 端到端：无人干预下，真实遇到一次停下的情形并自己恢复。** 在一次真实运行里，人不动手，记录里依次出现：连续失败触发暂停（或额度用尽触发等待）→ 原因可由 `sia status` 读出 → 条件解除后续做并至少换上一件事。认定：取该时间段的 Run 记录，人的操作（批准、重排、手动重启）为 0 条才算；有任何一次手动干预就不算。现在：不满足（2026-12-10：真实运行里还没发生过一次停下并自己恢复）。
- **B1.7 仓库内可满足：bootstrap-check 的汇总行把三类分开计数，并给总数。** `sia bootstrap-check` 的每步汇总行把“自动查出满足 / 清单记录为满足（非自动检查）/ 不满足或查不了”分开计数，并在输出末尾给一行总数“N 个条件里满足 M 个（其中自动查出 a 个，清单记录 b 个）”。为什么：无人值守时“离闭环还差几条”要能一条命令读出；现在汇总行把清单记录为满足的都算进查不了，数字比实际少。怎么查：`sia/bootstrap_check.py` 的检查函数用一份夹具清单（一条自动查出满足、一条清单记录满足、一条清单记录不满足）跑一遍，看末行是否恰为“3 个条件里满足 2 个（其中自动查出 1 个，清单记录 1 个）”。现在：满足（2026-12-10：自动检查可查，在完整仓库里运行 B1.7 的检查函数为满足）。

## B2 SIA 自己分诊后续单

- **B2.1 分诊规则成文，案例与规则编号对得上。** 怎么查：`docs/agents/decision-policy.md` 存在；测试 `sia/tests/test_decision_policy.py`、`test_decision_cases_full.py` 通过。现在：满足（文件与测试都在）。
- **B2.2 作废：有读后续单就给结论的程序入口。** 原条件写“`sia/` 里有读后续单就给结论的程序入口”，与设计不符：分诊由内核起的一个独立 Agent 做，它读 `docs/agents/triage-role.md`，内核递材料并解析它的三行答复。由 B2.6 取代。怎么查：不再查。现在：作废。
- **B2.3 每次分诊都在工作项上留带规则编号和一句理由的评论。** 怎么查：取分诊期间的工作项评论，逐条检查有“决定、规则编号、理由”三项。现在：满足（2026-12-10：内核把每个分诊决定——决定、规则、理由——写成工作项上的评论；人答的带人写的说明）。
- **B2.4 只有例外才上交人，上交的单写明例外类别。** 怎么查：取被上交的单，看是否都写了是哪一类例外、规则为什么判不了；统计上交数占分诊总数的比例。现在：查不了：真实运行里分诊 Agent 还没有上交过一件（2026-12-10）。
- **B2.5 作废：端到端（旧）。** 要在后面加新条件，按编号规矩先作废；由 B2.8 取代。怎么查：不再查。现在：作废。
- **B2.6 内核有分诊 Agent，三档可配；“只给建议”档下每一项都留记录。** 分诊由内核起的独立 Agent 做，它读 `docs/agents/triage-role.md`，内核递材料并解析它的三行答复。三档：关 / 只给建议 / 放手。“只给建议”档下，每一项记录它的决定、决定方的决定、是否一致。怎么查：需要内核的分诊配置和每项的记录。现在：满足（2026-12-10：内核已换上分诊 Agent；正式运行里 labels 和 questions 两类都开在只给建议档；命令 `sia triage` 显示两类各自的一致率，labels 类到回填时真实记录 2 件）。
- **B2.7 真实材料下的分诊基准一致率有记录。** 怎么查：`sia/tests/triage_bench/` 与 `docs/research/triage-bench-*.md` 存在，后者写明一致率及算法。现在：满足（`sia/tests/triage_bench/` 与 `docs/research/triage-bench-1.md`、`-2.md`、`-3.md` 都已存在，各写明口径与一致/不一致归类；`docs/research/triage-rehearsal*.md` 是演练报告，不是基准）。
- **B2.8 端到端：无人干预下，SIA 自己提出一张后续单、自己分诊、并让它做成换上。** 认定：同一张后续单的记录里依次有“来源 Run 提出”“分诊评论（含规则编号）”“实现 Run 换上”，其间没有人的批准或改写；若被上交给人，则不算这一次。现在：不满足（2026-12-10：分诊还没有开到放手档）。
- **B2.9 仓库内可满足：带来源 Run 状态的“Run 中途提问”分诊基准有记录。** 条件：`sia/tests/triage_bench/` 下有一份提问类基准数据 `questions-runstate.json`，每条案例都带来源 Run 状态（`source_run_status`）和前提（`blocked_by`）各自的状态；`docs/research/triage-bench-questions-runstate.md` 写明“独立答对”的条数和比例，并与 `docs/research/triage-bench-questions.md`（没带 Run 状态的那一轮：14 条里独立答对 0 条；唯一答对的第 13 条是角色说明示例的原案，不算数，以该报告的结论为准）并列对比。为什么：现有基准没递 Run 状态，4 条“前提没换上”的真实答复它答不出，量不出角色说明本身的差距；提问类能否从“只给建议”往前走要靠这个数。怎么查：`sia/bootstrap_check.py` 的 B2.9 检查函数看数据文件和报告在不在、数据每条是否带两样状态、报告里有没有且只有一行固定格式的“本轮独立答对：N 条（P%）”（行首起，条数和比例同一行；上一轮的数字不算）并提到对比的那份报告；读不到 docs/ 时照 B2.7 报查不了。现在：满足（2026-12-10：自动检查可查，在完整仓库里运行 B2.9 的检查函数为满足；本轮独立答对：4 条（28.6%），上一轮 0 条；该单即 #402，第 174 次 Run 做成）。
- **B2.10 仓库内可满足：提问类分诊的角色说明补齐缺口后，再盲做一轮，独立答对高于上一轮。** 条件：`docs/agents/triage-role.md` 补齐 `docs/research/triage-bench-questions-runstate.md` 点出的缺口（该报告第 1、2、5 点）：已经派出去的实例遇到前提没换上时怎么收尾（含“放弃”这种决定的写法）；来源失败时“单还要不要做”与“实例已在做、问的是设计取舍”的区分；提问方是把关方时怎么答。再在不看答案的情况下盲做一轮。该报告第 3、4 点（只有决定方才有的具体内容、长内容放不下）不在这条里：那类本来就该上交给人，答“上交给人并写明请决定方提供什么”算对。为什么：提问类现在只给建议；要走到放手（B2.8），先得在不看答案的情况下答对更多；上一轮 4/14。怎么查：`sia/bootstrap_check.py` 的 B2.10 检查函数先看读不到 docs/ 时报查不了；再按 B2.9 的标准查新一轮的数据 `sia/tests/triage_bench/questions-runstate-2.json`：要打得开，是非空的案例列表，每条带 `source_run_status`，`blocked_by` 每项带 `status`（交个空文件或缺状态的数据会被打回）；再看报告 `docs/research/triage-bench-questions-runstate-2.md` 在不在；上一轮报告 `triage-bench-questions-runstate.md` 里要读得到有且只有一行“本轮独立答对：N 条（P%）”，读不到就报不满足（不再按 4 算）；本轮报告里有且只有一行固定格式的“本轮独立答对：N 条（P%）”（行首起），N 高于上一轮报告里读到的那个数（现在是 4）；有且只有一行“自信地答错方向：K 条”且 K 为 0；有且只有一行“新加示例里是基准题原案的：K 条”且 K 为 0（角色说明里新加的示例不许是基准题的原案）；有且只有一行“原案答对（不计入）：M 条”，把角色说明里已有示例恰是基准题原案、又答对的那些单列出来（照旧不计入 N，如上一轮的第 13 条）；读不到 docs/ 时照 B2.9 报查不了（要在完整仓库里查）。现在：满足（2026-12-10：角色说明已补第 1、2、5 点；新一轮数据 `questions-runstate-2.json` 和报告 `triage-bench-questions-runstate-2.md` 已在；本轮独立答对 5 条（35.7%），高于上一轮的 4 条；自信地答错方向 0 条；新加示例里是基准题原案的 0 条；原案答对（不计入）1 条。须如实注明三件事（另：这 14 条题目从此退役，不再作为提问类分诊的考题；下一轮必须换一批角色说明没照着改过的真实提问，来源是内核记录里 2026-12-09 之后决定方对 Run 中途提问的答复；本轮盲做的原始答复未留档，归类无法由第三方复核）：一，净增只有 1 条；二，这 1 条（第 11 条）带判断成分，由决定方（该条真实答复的作者）复核后判为实质一致；三，归类者和改角色说明的是同一方、考的是同一份题，成绩偏高，不能推广）。

## B3 SIA 自己选下一件事

- **B3.1 选活的规矩成文，条款可编号引用。** 怎么查：测试 `sia/tests/test_goal_doc.py`（`docs/agents/picking-work.md` 条款编号）通过。现在：满足。
- **B3.2 草稿可用命令判可派。** 怎么查：`python3 -m sia.order 草稿.json`，退出码 0 可派、3 不可派、2 读不了。现在：满足（`sia/order.py` 的 `judge`，测试 `sia/tests/test_order.py`）。
- **B3.3 有空位且队列为空时，会自己开选活 Run。** 怎么查：需要内核的调度记录，看到该时刻之后出现一个“选活”Run。现在：满足（2026-12-10：正式运行里第 164 次 Run 是内核在队列空且有空工位时自己起的选活 Run）。
- **B3.4 选活产出的草稿全部过 `judge`，每次最多 3 张，每张写明服务四条中的哪一条。** 怎么查：取选活 Run 的产出，逐张跑 B3.2 的命令，数张数，看“服务哪一条”。现在：满足（2026-12-10：第 172 次 Run 是内核自己起的选活 Run，交出 1 张草稿，写明 serves: B2.9，内核用运行版本的 judge 判为可派，建成 #402）。
- **B3.5 作废：端到端（旧）。** 后面要加“选活记录”条件，按编号规矩先作废；由 B3.7 取代。怎么查：不再查。现在：作废。
- **B3.6 每轮选活的记录留在内核里并递回下一轮。** 每轮选活的结论、交回的每张草稿各自的结果、留给下一轮的话，都记在内核记录里，并在下一轮的 `planning/recent-runs.md` 和 `planning/carry-over.md` 里递回。怎么查：取相邻两轮选活 Run，看上一轮的结论、草稿结果、“下一次再提”出现在下一轮的这两份材料里。现在：满足（2026-12-10：内核记录里有这三样，并在下一轮的 `planning/recent-runs.md`、`planning/carry-over.md` 里递回）。
- **B3.7 端到端：无人干预下，SIA 自己选出一件事，决定方批准后做成并换上，且该单写明它让某个 B 编号条件由不满足变为满足。** 认定：这张单的记录里有“选活 Run 提出”“批准”“换上”，换上后按该 B 编号的“怎么查”复查，结果确实由不满足变为满足。现在：满足（2026-12-10：#402 走完这条链——第 172 次 Run 选活提出，决定方批准，第 174 次 Run 做成，过把关和防砖化检查，换上第 133 版，#402 自动关闭；换上后 B2.9 由不满足变为满足）。

## B4 SIA 自己改内核

- **B4.1 内核变更由 SIA 的 Run 实现。** 怎么查：取一个内核变更，看实现者是 Run 而非人的手工提交。现在：满足（2026-12-13：第 529 次 Run 做成 #792 的 Kernel 改动，批准后换上，seed-launch-62-a1a4b56f → kl-a-0529-65b52c69；依据是内核递给选活的第 529 次 Run 的记录，仓库里证实不了）。
- **B4.2 内核变更换上前经过比普通变更更严的检查，检查有记录。** 怎么查：需要内核提供检查清单和每次的结果；内核变更的检查项是普通变更检查项的超集。现在：查不了：缺内核的检查清单，以及它是普通变更检查项的超集这一点的核对（2026-12-13，第 529 次 Run 的记录里有的：换上之前跑了现有检查；其中 2 项在检查环境里旧 Kernel 也过不了，没有算，名单在事件 kernel_checks_not_runnable_here 里；跑了哪些检查，记录没有说）。
- **B4.3 换上后出问题会自动退回。** 怎么查：在隔离环境里让一次内核变更故意出问题，看记录里出现自动退回、内核回到换上前的版本。现在：查不了：缺的是一次故意出问题、被自动退回、内核回到换上前版本的记录（2026-12-13，第 529 次 Run 的记录里有的：换上之后是试用期，出问题由看护程序换回上一份好的）。
- **B4.4 作废：内核变更的批准仍由人给。** 用户已决定改变，见 B4.6。怎么查：不再查。现在：作废。
- **B4.5 作废：端到端（旧）。** 其中“人批准”已改为“按当前档位批准”，由 B4.7 取代。怎么查：不再查。现在：作废。
- **B4.6 内核变更按当前档位批准，批准有记录。** 批准人是一个可换档的位置，三档：①决定方代理显式批准（现在）；②换上前的检查给出结论并记录，仍由决定方代理批准（对比是否一致）；③换上前的检查全过即视为批准。怎么查：取内核变更记录，逐条核对：每次变更的记录里有批准（哪一档、对哪个指纹、何时）；没有未经批准就换上的例子；实例和候选内核无法自己产生批准；“永不可自改清单”里的文件在任何一档都不会被自动批准。现在：查不了：缺的是这次批准是哪一档、历次内核变更的逐条核对，以及“实例和候选内核无法自己产生批准”“永不可自改清单里的文件不会被自动批准”两点的核对（2026-12-13，第 529 次 Run 的记录里有的：这次变更有批准——coordinator 于 2026-12-13T09:44:42+08:00 批准，换上的是 kl-a-0529-65b52c69）。
- **B4.7 端到端：一次真实的内核变更走完全程，再做一次故意出问题的，被自动退回。** 全程是：Run 实现、更严检查通过、按当前档位批准、换上。认定：两次的记录齐全，每次都有 B4.6 要求的批准记录，第二次退回后内核版本等于第一次换上后的版本。现在：不满足（2026-12-10：在做，未换上）。

## B5 无人值守时一直开着

对应第三节第 1 条里 B1 没覆盖的部分：always on（停下、崩溃、重启机器后自己再起来）和 the guard rolls back by itself。套餐窗口用尽后自己等并续做已在 B1.5。

- **B5.1 停下之后工厂自己再起来（after a stop）。** 工厂停下之后，不用人动手，自己再起来接着派活、续做停在半路的 Run。哪些停下算在内（例如人用 `sia stop` 叫停的算不算），仓库里查不到，由决定方回填时写明。怎么查：需要内核的运行记录：一次停下之后没有人的操作，记录里出现派活重新起来、停在半路的 Run 续做。现在：查不了：缺的是真实发生的记录，不是缺内核代码——已做出并有 Kernel 测试，真实运行里还没发生过（2026-12-12 决定方回填，内核 seed-launch-46；哪些停下算在内：进程崩溃、服务管理器停掉派活进程（SIGTERM）、GitHub 或网络步骤失败这三种算在内，原因消失后自己续做，每个 Run 最多 3 次；人叫停的——`sia stop`、Ctrl-C、关掉终端、`sia service uninstall`、看护程序停下或退回——不算，等人）。决定方答复原文：partly. Checked by the decision-maker outside the repository on 2026-12-12. Kernel in use: seed-launch-46. Since seed-launch-46 a Run stopped by a crash of its owner process, by the service manager stopping the dispatcher (SIGTERM), or by a failed GitHub or network step carries on by itself once the cause is gone, at most 3 times per Run (Kernel ADR-0033, Kernel tests). A stop by a person does NOT count and waits for a person: sia stop, Ctrl-C, a closed terminal, sia service uninstall, a guard stop or rollback. Not yet seen in a real run, so write: built and tested, no real occurrence recorded yet.
- **B5.2 崩溃之后工厂自己再起来（after a crash）。** 派活进程崩溃后，不用人动手，自己再起来接着做。怎么查：需要内核的运行记录；或在隔离环境里结束派活进程，看它自己再起来、停在半路的 Run 续做。现在：满足（2026-12-12 决定方回填，内核 seed-launch-46；只对派活进程满足，有一次真实发生：派活进程在系统的服务管理器下运行，空闲时被结束后同一秒内自己再起来，没有人动手；Run 做到一半时被结束、随后那个 Run 自己续做，还只有 Kernel 测试，没有真实发生过）。决定方答复原文：satisfied for the dispatcher, with one real occurrence. Checked by the decision-maker outside the repository on 2026-12-12. Kernel in use: seed-launch-46. The dispatcher runs under the operating system's service manager (launchd, installed 2026-12-11). At 00:27:34 on 2026-12-12 the decision-maker killed the dispatcher process (kill -9, pid 8470) while it was idle; the service manager started a new one (pid 10375) within the same second, no person involved. Not yet shown: a kill while a Run is in progress followed by that Run carrying on by itself (covered by Kernel tests only).
- **B5.3 重启机器之后工厂自己再起来（after a reboot）。** 机器重启后，不用人登录动手，工厂自己再起来接着做。怎么查：需要部署那台机器上的记录：一次重启之后没有人的操作，记录里出现派活重新起来。现在：不满足（2026-12-12 决定方回填，内核 seed-launch-46；没有试过重启：服务是按用户装的，主人登录时才起来，不是开机后登录前就起来；重启并登录之后自己起来是设计如此、没有验证过，没人登录时起来没有做）。决定方答复原文：not satisfied, not tested. Checked by the decision-maker outside the repository on 2026-12-12. Kernel in use: seed-launch-46. The service is a per-user launch agent: it starts at the owner's login, not at boot before login. No reboot has been exercised. Record as: starts by itself after reboot plus login (by design, unverified); starting with nobody logged in is not built.
- **B5.4 看护程序自己退回（the guard rolls back by itself）。** 换上的版本让工厂起不来或跑不下去时，看护程序不用人动手，自己退回到最近一份好的。怎么查：需要看护程序的记录：在隔离环境里让一次换上故意出问题，看记录里出现自动退回、退回后工厂照常派活。现在：查不了：缺的是真实发生的记录，不是缺内核代码——自动退回已做出并有 Kernel 测试，这段时间里没有真实退回过（2026-12-12 决定方回填，内核 seed-launch-46；看护程序让 seed-launch-45 和 seed-launch-46 过了试用期，两次都通过，记录里没有触发过；装上看护程序以来没有真实换上过坏的版本，所以没有真实的一次可引）。决定方答复原文：built and tested, no real rollback in this period. Checked by the decision-maker outside the repository on 2026-12-12. Kernel in use: seed-launch-46. The guard put seed-launch-45 and seed-launch-46 on probation and passed both; its record shows no trip. Automatic rollback is covered by Kernel tests (guard), but no real bad install has happened since the guard was installed, so there is no real occurrence to cite.
- **B5.5 端到端：连续一周无人操作的真实运行里，工厂停过又自己起来，并且一直在做事。** 认定：取这一周的全部记录，人的操作只有批准和被上交的例外；其间至少真实发生一次停下、崩溃或重启机器，之后工厂自己再起来并至少换上或交付一件事；其间有换上的版本出问题的，由看护程序自己退回，没有人动手。现在：查不了：缺内核的运行记录（由决定方在仓库外核对后回填）。

## B6 Kernel 重做

对应第三节第 3 条：The Kernel redesign（one owner for Run state, one ending for the three Lines）。

- **B6.1 Run 的状态只有一个主人（one owner for Run state）。** Run 的状态只由 Kernel 里的一处写，别处只读，不各记各的。怎么查：需要内核代码和它的测试：列出写 Run 状态的地方，只有一处。现在：满足（2026-12-12 决定方回填，内核 seed-launch-57；Kernel 重做已完成并在用；依据是决定方一句总的答复，没有逐条细节）。决定方答复原文：The Kernel redesign (priority 3) is complete and in use since seed-launch-57.
- **B6.2 三条 Line 共用一个收尾（one ending for the three Lines）。** GOAL.md 说的三条 Line 的 Run 结束时走同一段收尾，不各写一套。怎么查：需要内核代码和 Run 记录：三条 Line 各取一个结束的 Run，收尾走的是同一处。现在：满足（2026-12-12 决定方回填，内核 seed-launch-57；三条 Line 是：SIA 自己的 Line（改这份仓库，换上成新版本）、项目 Line（把活交付到外部项目的仓库）、Kernel Line（改 Kernel，按指纹批准）；Kernel 重做已完成并在用；依据是决定方一句总的答复，没有逐条细节）。决定方答复原文：The Kernel redesign (priority 3) is complete and in use since seed-launch-57.
- **B6.3 重做换上后，第三节第 1、2 条已经满足的条件照旧满足（so the above stands on solid ground）。** 怎么查：重做的 Kernel 换上后，把 B1、B2、B5 里换上前写“满足”的条件按各自的“怎么查”复查一遍，结果仍是满足。现在：查不了：缺的是重做换上之后的复查记录——重做已经换上，复查记录还没有回填（2026-12-12 决定方回填，内核 seed-launch-57；Kernel 重做已完成并在用；答复只有一句总的，没有说换上后的复查）。决定方答复原文：The Kernel redesign (priority 3) is complete and in use since seed-launch-57.
- **B6.4 端到端：重做后的 Kernel 在真实运行里换上，三条 Line 各有一个 Run 做完并走同一个收尾。** 认定：取换上之后的 Run 记录，三条 Line 各至少有一个 Run 结束，每个 Run 的状态自始至终只由那一个主人写，收尾走的是同一处；其间没有因为 Run 的状态对不上而要人动手修。现在：查不了：缺内核的运行记录（由决定方在仓库外核对后回填）。

## B7 SIA 的 Agent 用 pstack 的技能

对应第三节第 4 条：SIA's agents work with pstack skills。

- **B7.1 默认 Line 的动手方、把关方两站用上 pstack 的做法。** 修毛病的单，动手方按“先失败后通过”做并交回两段输出；每次审查，把关方的每条发现都要有跑出来的输出。怎么查：`sia/workflow.py` 的 `BUGFIX_IMPLEMENTER_RULE`、`PROVE_RULE`，加测试 `sia/tests/test_pstack_default_line.py`。现在：满足（两段做法和测试都在，决定记在 `docs/adr/1005-pstack-in-default-line.md`；真实 Run 里的效果仓库里查不到）。
- **B7.2 SIA 起的 Agent 实例加载了 pstack 的技能。** 怎么查：需要内核的实例启动配置或启动记录，看实例拿到的技能里有 pstack。现在：满足（2026-12-12 决定方回填，内核 seed-launch-46；只对 Claude Code 实例满足：Kernel 自己留一份只读的 pstack 0.15.51，起每个 Claude Code 实例时都加载，启动时核对版本和校验和，从 seed-launch-45 起在用；Codex 和 OpenCode 的实例不加载）。决定方答复原文：satisfied for Claude Code instances. Checked by the decision-maker outside the repository on 2026-12-12. Kernel in use: seed-launch-46. The Kernel keeps its own read-only copy of pstack 0.15.51 and loads it into every Claude Code instance it starts, with a version and checksum check at start (Kernel change merged as SIA PR 718, in use since seed-launch-45). Codex and OpenCode instances do not load it.
- **B7.3 默认 Line 以外，内核起的 Agent（批准 Order 的、选活的）也用 pstack 的技能。** 依据主人的原话“sia should have an agent approve the orders as potato use pstack”。怎么查：需要内核里这些 Agent 的提示和运行记录，看它们用了 pstack 的技能或做法。现在：不满足（2026-12-12 决定方回填，内核 seed-launch-46；批准 Order 的 Agent 和选活 Run 像每个 Claude Code 实例一样加载了 pstack，但它们的提示没有用 pstack 的任何技能或做法；批准 Order 的 Agent 现在只记录结论、还没有自己决定过一件，因为 Kernel 的内容筛查把几乎每张 Order 都送给人，更准的筛查正在做）。选活这一半已做（2026-12-12，工作项 #754：写进选活的规矩 `docs/agents/picking-work.md` 第 13 条，草稿里每条关于仓库现状的说法都要带在运行版本里跑出来的命令和输出）；剩下批准 Order 的 Agent 那一半在 Kernel、由决定方直接做，两半都做成才算满足。决定方答复原文：not satisfied. Checked by the decision-maker outside the repository on 2026-12-12. Kernel in use: seed-launch-46. The approving Agent (keeper) and the planning Run have pstack loaded like every Claude Code instance, but their prompts do not call any pstack skill or follow a pstack practice. The approving Agent currently only records verdicts (advise) and has decided nothing by itself because the Kernel's content screen sends almost every Order to a person; a more precise screen is being built and reviewed by the decision-maker.
- **B7.4 端到端：真实运行里，一张 Order 从批准到交付，经手的 Agent 都用了 pstack 的技能。** 认定：取这张 Order 的记录，批准它的 Agent、动手方、把关方各自的记录里都看得到用了 pstack 的技能或做法（例如修毛病的单的变更说明里有动手方交回的“先失败后通过”两段输出）。现在：查不了：缺内核的运行记录（由决定方在仓库外核对后回填）。

## B8 每个项目自己的 Line，一条命令接入

对应第三节第 5 条：Each project names its own Line; onboarding a project is one command。

- **B8.1 每个项目在自己的登记里写明走哪条 Line（Each project names its own Line）。** 怎么查：需要内核的项目登记：每个登记的项目有一栏写它走的 Line，改这一栏不影响别的项目。现在：满足（2026-12-12 决定方回填，内核 seed-launch-46；Kernel 里已有、还没有项目用过：每个登记的项目有一栏可选的 line，用 `sia project line <项目名> <Line>` 设，改它只动这一个项目；两个已登记的项目 console、harmony 都没设，都用默认 Line）。决定方答复原文：satisfied in the Kernel, unused so far. Checked by the decision-maker outside the repository on 2026-12-12. Kernel in use: seed-launch-46. Each registered project has an optional line field, set with: sia project line <project> <Line>; changing it touches only that project (Kernel change merged as SIA PR 723, Kernel tests). Neither registered project (console, harmony) has set one; both use the default.
- **B8.2 派给项目的 Order 走这个项目写明的那条 Line。** 怎么查：取该项目的 Run 记录，看 Run 走的 Line 的名字等于项目登记里写的那一条。现在：查不了：缺的是真实发生的记录，不是缺内核代码——已做出并有 Kernel 测试，真实运行里还没发生过（2026-12-12 决定方回填，内核 seed-launch-46；项目的 Run 走这个项目登记里写的那条 Line，有 Kernel 测试；还没有一个真实的 Run 走过这样写明的非默认 Line）。决定方答复原文：built and tested, no real occurrence. Checked by the decision-maker outside the repository on 2026-12-12. Kernel in use: seed-launch-46. A project Run takes the Line named in that project's registration (Kernel tests). No real Run has yet gone down a non-default Line named this way.
- **B8.3 接入一个新项目是一条命令（onboarding a project is one command）。** 一条命令做完接入要做的步骤，之后就能给这个项目下 Order，不用再手工补别的步骤。怎么查：在一个新的主目录里对一个新项目运行这条命令，随后直接给它下一张 Order，看这张 Order 被接走。现在：查不了：缺的是真实使用的记录，不是缺内核代码——已做出并有测试，还没有真实用过（2026-12-12 决定方回填，内核 seed-launch-46；命令是 `sia project onboard`，在 Kernel 里：登记项目、核对仓库是私有的、设好它的队列和 Line；还没有在一个真实的新项目上跑过并接着下一张真实的 Order）。决定方答复原文：built and tested, not yet used for real. Checked by the decision-maker outside the repository on 2026-12-12. Kernel in use: seed-launch-46. The command is: sia project onboard. It registers the project, checks the repository is private, sets its queue and Line. It has not yet been run on a real new project followed by a real Order.
- **B8.4 端到端：真实运行里，用一条命令接入一个新项目，派给它的一张 Order 走它自己的 Line 做成并交付。** 认定：取这个项目的记录，接入只有那一条命令，没有别的手工步骤；随后一张派给它的 Order 的 Run 走的是它写明的那条 Line，检查通过并交付。现在：查不了：缺内核的运行记录（`README.md` 记了一个外部项目带自己的 Line 包做完过真实的 Order，是不是一条命令接入的、记录在哪，仓库里查不到；由决定方在仓库外核对后回填）。

## B9 控制台成为入口

对应第三节第 6 条：The console becomes the front door: place an Order, answer a question, stop and resume。

- **B9.1 在控制台下一张 Order（place an Order）。** 在控制台下的 Order 进入队列，和别处下的一样被接走。怎么查：需要控制台和内核的记录：在控制台下一张单，队列里出现这张单。现在：查不了：缺的是真实使用的记录，不是缺功能——已交付，还没有人真实用过（2026-12-12 决定方回填，内核 seed-launch-46；控制台项目交付了一块“等你处理”面板，带一张表单，能在列出的仓库里提一张 Order；它只提单、不批准；还没有真实通过它下过一张 Order）。决定方答复原文：delivered, not yet exercised by a person. Checked by the decision-maker outside the repository on 2026-12-12. Kernel in use: seed-launch-46. The console project delivered a Waiting-on-you panel (sia-console issue 82, merged 2026-12-11 as its PR 85) with a form that files an Order in a listed repository. It files the issue but does not approve it. No Order has yet been placed through it for real.
- **B9.2 在控制台回答一个问题（answer a question）。** SIA 问人的问题出现在控制台上，在控制台写的答复交回提问的 Run。怎么查：需要控制台和内核的记录：一个等人回答的问题在控制台上答了，提问的 Run 收到这份答复。现在：查不了：缺的是真实使用的记录，不是缺功能——已交付，还没有人真实用过（2026-12-12 决定方回填，内核 seed-launch-46；同一块面板：列出 `sia inbox` 显示的内容，通过 `sia answer`、accept、reject 回答；只用假的 sia 测过）。决定方答复原文：delivered, not yet exercised by a person. Checked by the decision-maker outside the repository on 2026-12-12. Kernel in use: seed-launch-46. Same panel: it lists what sia inbox shows and answers through sia answer, accept and reject. Tested with a fake sia only.
- **B9.3 在控制台停下和恢复（stop and resume）。** 怎么查：需要控制台和内核的记录：在控制台叫停，正在做的 Run 停下；在控制台恢复，它们续做。现在：查不了：缺的是真实使用的记录，不是缺功能——已交付，还没有人真实用过（2026-12-12 决定方回填，内核 seed-launch-46；同一块面板：能停下，并对每个 Run 恢复或放弃，走的是 sia 命令行；只用假的 sia 测过）。决定方答复原文：delivered, not yet exercised by a person. Checked by the decision-maker outside the repository on 2026-12-12. Kernel in use: seed-launch-46. Same panel: Stop, and Resume or Abandon per Run, through the sia command line. Tested with a fake sia only.
- **B9.4 端到端：真实运行里，一个人只用控制台下一张 Order、回答一个问题、停下并恢复一次，这张 Order 做成并交付。** 认定：取这张 Order 的记录，下单、回答、停下、恢复四个操作都来自控制台，没有用命令行补；Order 做成并交付。现在：查不了：缺控制台和内核的运行记录（由决定方在仓库外核对后回填）。

## 整体闭合

各大组各自的最后一个条件（B1.6、B2.8、B3.7、B4.7、B5.5、B6.4、B7.4、B8.4、B9.4）都满足，仍不足以说“SIA 在自己改进自己”：它们可以分别在不同的时间、不同的事上各成一次，彼此没有串起来。还需要：

**现在（C1）：不满足（2026-12-10 按决定方在 #412 上的答复更正）。** 已有三条由选活提出并做成的链（#402、#415、#420），但其间有决定方手动恢复选活（sia unpause）和手动提单，24 小时窗口与人的操作计数未达最小判据，按字面不算满足。其中第一条由选活提出并做成的链（#402）的事实如下：链上四步：第 172 次 Run（内核自己起的选活 Run）提出 #402（serves: B2.9）→ 决定方批准 #402（批准时的说明由内核写进锁定的正文）→ 第 174 次 Run 做成 #402，过把关和防砖化检查 → 换上第 133 版，#402 自动关闭；换上后 B2.9 由不满足变为满足。如实注明：批准这一环由决定方（人的代理）做，分诊 Agent 只在“只给建议”档，选活没有开自动批准；所以这条链里的批准是人的代理给的，不是自动批准。

**最小判据（C1）**：在连续 24 小时的一次真实运行里，至少有一件事走完整条链——SIA 选活提出 → 自己分诊（若有后续单）→ Run 实现 → 检查 → 换上；换上的改动改的是 SIA 自己的代码、文档或内核，并且换上后本文某个条件由不满足变为满足；人的操作只有 B3.7 和 B4.6 要求的批准，以及被上交的例外；全程没有触发 B1.3 的暂停，或触发了但按 B1.6 自己恢复。认定：取这 24 小时的全部记录，数人的操作并逐条核对；出现批准和上交例外之外的任何一项人的操作，就不算。

**把握**：中等偏低。判据本身可观察、可数；但现在能证实“满足”的只有 B1.1 到 B1.5、B1.7、B2.1、B2.3、B2.6、B2.7、B2.9、B2.10、B3.1 到 B3.4、B3.6、B3.7、B4.1、B5.2、B6.1、B6.2、B7.1、B7.2、B8.1（B1.3 到 B1.5 是内核侧事实，由决定方回填，真实运行里都还没触发过；B5.2、B7.2、B8.1 这三条是决定方 2026-12-12 回填的内核侧事实，内核 seed-launch-46，仓库里证实不了；B6.1、B6.2 这两条也是决定方 2026-12-12 回填的内核侧事实，内核 seed-launch-57，依据是一句总的答复，仓库里证实不了；B4.1 的依据是内核递给选活的第 529 次 Run 的记录，2026-12-13，也是内核侧事实，仓库里证实不了），其余要么不满足、要么依赖内核记录而仓库里查不到。内核记录里有没有判据需要的字段，我没法证实，可能要内核先补。“24 小时”“换上的改动改的是自己”这两个取值是我的判断，不是决定方给的，决定方可以改。
