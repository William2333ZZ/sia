# 目标

**主人的目标以目标仓库里的 `GOAL.md` 为准。** 本文件是这份仓库里照它写的一份，用来给选活和 `judge` 提供可引用的条号（`judge` 只看得到仓库里的文件）。照的是主人在 2026-12-24 改过的那一版 `GOAL.md`；两者不一致时以 `GOAL.md` 为准。

SIA 选下一件事时读这份文档（规矩见 [选活的规矩](agents/picking-work.md)）。

## 一、用户的原话

- “不对，我的目标是自举形成sia超级智能部门”
- “它自己定、自己改”
- “我觉得编排不要太死板，就是把claude当作人来的这种信任”
- “我建议你再想想，可以懂技术来帮助部门设计流程，也可以不懂技术”
- “或者我制作成 产线，来产出结果，产线上 1 是流程 2 是智能体？”
- “你暂时不要做其他的吧，你先自举起来”
- “自我迭代就应该一直运行对吧”（2026-12-10）
- “first is make it as an auto software factory you do it with pstack always”（2026-12-11）
- “SIA is a kind of auto coding agent as potato use the bot, and sia should have an agent approve the orders as potato use pstack”（2026-12-11）
- “I also want somewhere to see and set the factory goal, maybe a github repo? and the sia leader agent should use as potato's agent ask me and make issues”（2026-12-11）

## 二、决定方对这些话的理解（不是原话）

下面带“GOAL.md 原文”字样的英文句子照抄自主人的 `GOAL.md`，中文是解释；不带的是决定方的理解。

**目标（GOAL.md 原文）：** SIA is an automatic software factory. A person states what they want; SIA plans it, builds it, checks it and delivers it, with nobody at the keyboard. It also improves itself the same way.

SIA 是一座自动的软件工厂：人说出要什么，SIA 自己计划、做、检查、交付，不用人守在键盘前；它也用同样的办法改进自己。

**做成的样子（GOAL.md 原文，What "done" looks like）：** For one week with nobody operating it:

- An Order placed by a person is picked up, worked by a Line, checked and delivered.（人下的 Order 被接走，由一条 Line 做完、检查、交付。）
- After a stop, a crash, a reboot or a used-up plan window, the factory starts again by itself.（停下、崩溃、重启机器或套餐窗口用尽之后，工厂自己再起来。）
- A person is asked only for decisions that are theirs to make, and can see why anything is stuck.（只有该人定的事才问人；哪里卡住了，人看得到原因。）
- A new project gets its own Line by one routine step.（新项目用一个例行步骤就有自己的 Line。）

**现在不做（GOAL.md 原文，Not now）：**

- New product features or new Lines that do not serve a priority above.（不服务于第三节某一条的新产品功能、新 Line。）
- Hardware, algorithm or research Lines.（硬件、算法、研究的 Line。）

**只有主人能改的底线（GOAL.md 原文，Limits only the owner can change）：** Loosening a safety limit, spending money, accounts and credentials, making a repository public.

放松安全上限、花钱、账号和凭据、把仓库公开，这四样只有主人能定。

**决定方的理解（不是原话，与 GOAL.md 不冲突的旧理解保留）：**

- 自举是路线本身：先让它能改进自己，能力从这里长出来；不插入与第三节各条无关的里程碑。
- 只把不变的底线写死（上限、叫停、换上前的审查和检查、记录），顺序和用什么技能交给 Agent。
- 懂技术或懂行的人设计 Line；不懂技术的人下 Order、验收 Deliverable。

## 三、当前阶段的唯一优先：照主人 GOAL.md 的七项 Current priorities，按顺序

共七条，按顺序。每条开头的英文是主人在 `GOAL.md` 里的原句，逐字照抄；后面的中文是解释。选活草稿引用某一条时，整条（英文加中文）照抄。

1. Keep running unattended: always on, self-resume, the guard rolls back by itself. 无人值守时一直运行：一直开着、停下后自己恢复、看护程序自己退回。
2. An Agent approves Orders; the owner is asked only for exceptions. 由一个 Agent 批准 Order，只有例外才问主人。
3. The Kernel redesign (one owner for Run state, one ending for the three Lines), so the above stands on solid ground. Kernel 重做：Run 的状态只有一个主人，三条 Line 共用一个收尾，让前两条站得稳。
4. SIA's agents work with pstack skills. SIA 的 Agent 用 pstack 的技能干活。
5. Each project names its own Line; onboarding a project is one command. 每个项目写明自己走哪条 Line；接入一个项目只要一条命令。
6. The console becomes the front door: place an Order, answer a question, stop and resume. 控制台成为入口：下 Order、回答问题、停下和恢复。
7. Easy for others to install and use. 方便其他人安装和使用：只照 README 就能装上，用一条命令接上自己的项目，下 Order 后拿到检查过的改动。

每条怎么算做成见 [验收清单](bootstrap-acceptance.md)，各条对应哪些 B 大组见清单的“Groups and the goal items”一段。

**决定方的理解（不是原话）：** 各条里靠改仓库能满足的条件都满足之后，SIA 不该空着，接着做攒着的真实改进，让环在真实工作上一直转；剩下的 B1.6、B2.4、B2.8 只有真实工作在流动时才可能发生。这些工作的批准仍由决定方做，直到分诊放手。

做成的样子（照 GOAL.md 的 What "done" looks like）：连续一周没有人操作，人下的 Order 被接走、由一条 Line 做完、检查并交付；停下、崩溃、重启机器或套餐窗口用尽之后工厂自己再起来；只有该人定的事才问人，哪里卡住了人看得到原因；新项目用一个例行步骤就有自己的 Line。

## 附录：离闭环还差什么

只依据仓库里查得到的；内核、看护程序和控制台那边的东西仓库里没有，写“查不到”。仓库里的文档记了内核一侧的事时，只当“记载”引用，不当已证实的事实。盘点基于基线提交。前七节与第三节七条一一对应；后面两节不带编号，是旧附录里不单独对应某一项优先的内容（属于 GOAL.md 的“It also improves itself the same way”）。

### 1. 无人值守时一直运行

- 已有：单个 Run 内的止损——空转上限 `MAX_IDLE_TURNS`、连续请求技能上限 `MAX_SKILL_REQUESTS`、闸门连续没办成就收尾（`sia/workflow.py`）。
- 已有（内核，2026-12-10 决定方回填，内核 seed-launch-12）：连续失败暂停、额度用尽自己等并续做、恢复命令 `sia unpause`，都已在内核换上；真实运行里还没有触发过额度用尽。2026-12-25 22:22 真实运行里连续 5 个 Cursor 的 Run 失败后 SIA 停止派活，`sia status` 写出是哪 5 个和原因；22:29 一条 `sia unpause` 恢复，其间没有新 Run 派出（B1.3、B1.4）。
- 已有（仓库里的记载，没法在仓库里证实）：`README.md` 写了看护程序（guard）在新 Kernel 试用期里“派活进程起不来或心跳停了，自动换回最近一份好的并告警”，目前只有 macOS 的安装办法；设计记在 ADR-0023。
- 没有：仓库里没有这些逻辑（`sia/` 里查不到），调度本身在内核。真实运行里还没发生过一次停下并自己恢复（B1.6）。
- 已有（内核，2026-12-12 决定方回填，内核 seed-launch-46）：派活进程在系统的服务管理器下运行（launchd，2026-12-11 装上）；2026-12-12 00:27:34 决定方在它空闲时结束了它，同一秒内它自己再起来一次，没有人动手（B5.2）。从 seed-launch-46 起，因为进程崩溃、服务管理器停掉派活进程（SIGTERM）、GitHub 或网络步骤失败而停下的 Run，原因消失后自己续做，每个 Run 最多 3 次；人叫停的（`sia stop`、Ctrl-C、关掉终端、`sia service uninstall`、看护程序停下或退回）不算，等人。这一段有 Kernel 测试。Real occurrences (2026-12-14, Order #883, Kernel record excerpts given by the decision-maker): Runs a-0481 and a-0497, each stopped by a failed GitHub step on 2026-12-12, were resumed by the Kernel five seconds later without a person. B5.1 is met: on 17 December 2026 at 15:19 the machine was restarted while Run a-0673 was at work; SIA came up by itself at 15:19:55, the Run went on at 15:19:57, stopped once more until GitHub could be reached, went on by itself at 15:21:27, and its change was switched on that evening（B5.1）。看护程序在位：seed-launch-45 和 seed-launch-46 都过了它的试用期；2026-12-14 在隔离环境（另起的一个 home）里的演练中，新版本的派活进程没有起来，看护程序自己退回到最近一份好的；在正式的 home 上还没有需要退回过；新版本的 Run 失败时它只告警、不退回，设计如此（B5.4）。
- 没有（同上）：开机后没人登录时不会起来（没做）：服务是按用户装的，主人登录时才起来；自 2026-12-13 起 8 次重启机器都是主人登录后 SIA 自己起来的，登录前不会起来（B5.3）。Run 做到一半时派活进程被结束、随后那个 Run 自己续做，还只有 Kernel 测试，没有真实发生过。

### 2. 由 Agent 批准 Order，例外才问主人

- 已有：收尾提示里让实例提改进、给分诊建议，Run 可以建议给自己提的后续单标 ready-for-agent，由分诊决定，分诊只把固定的几类上交给人（`sia/workflow.py`）；标签说明在 `docs/agents/triage-labels.md`；Order 可派判据 `sia/order.py` 的 `judge`。
- 已有：`docs/agents/decision-policy.md` 已成文（规则 A 到 M，其中规则 L 是必须上交给人的类别），案例数据在 `sia/tests/decision_cases.json`，由 `sia/tests/test_decision_policy.py` 核对；分诊角色说明在 `docs/agents/triage-role.md`。
- 已有：真实分诊基准 `sia/tests/triage_bench/` 与 `docs/research/triage-bench-summary.md`。
- 已有（内核，2026-12-10 回填）：分诊 Agent 已换上，labels 和 questions 两类都开在只给建议档（记录两边的决定和是否一致，命令 `sia triage` 可看一致率）；每个决定作为工作项评论留下。
- 已有（内核，2026-12-13 决定方回填）：批准 Order 的 Agent 开在自己动手档，每轮最多 2 张、每天最多 10 张；已自己批准 2 张 Order（#783、#788），两张都做成并换上；这一档下它判过 9 张，其中 7 张交给人；选活草稿的自动批准（`picking.auto_approve`）关着。这是 Kernel 一侧的事实，仓库里证实不了。
- 没有：分诊还没有开到放手档，真实运行里分诊 Agent 还没有上交过一件。
- 没有（内核，2026-12-13 决定方回填）：还不是只有例外才问主人，多数 Order 仍交给人。

### 3. Kernel 重做

- 已有：ADR 记了 Kernel 现在的边界和做法（ADR-0007、ADR-0014、ADR-0023）。
- 没有：这次重做（Run 的状态只有一个主人、三条 Line 共用一个收尾）在仓库里没有设计记录。
- 已有（内核，2026-12-12 决定方答复，内核 seed-launch-57 起）：重做已完成并在用（B6.1、B6.2）。决定方答复原文：The Kernel redesign (priority 3) is complete and in use since seed-launch-57. 答复只有这一句，没有逐条细节。GOAL.md 说的三条 Line 是 SIA 自己的 Line（改这份仓库，换上成新版本）、项目 Line（把活交付到外部项目的仓库）、Kernel Line（改 Kernel，按指纹批准）。
- 已有（内核，2026-12-25，清单里 B6.4 的“现在”抄进的记录，仓库里证实不了）：B6.4 is met. Three Runs on the Kernel after the redesign: a-0702 on SIA's own Line (version 289, 22 December 2026), a-0686 on the Kernel Line (17 December) and a-0602 on the console's Line `web` (14 December); one function writes how a Run ends (`end_segment`), all 235 Runs that ended since the redesign have exactly one ending, and one Run was given up by hand on 22 December (a-0632)（B6.4）。
- 已有（内核，2026-12-26，清单里 B6.3 的“现在”抄进的记录，仓库里证实不了）：决定方在 Kernel seed-launch-94 上把 B1、B2、B5 里重做前已满足的条件复查了一遍，仍都满足（B6.3）。内核代码不在这份仓库里。

### 4. SIA 的 Agent 用 pstack 的技能

- 已有：默认 Line 的动手方、把关方两站用上了 pstack 的做法——修毛病的单“先失败后通过”（`sia/kickoff.py` 的 `BUILDER_REPRO`）、审查时每条发现要有跑出来的输出（`REVIEWER_HEAD`）；测试 `sia/tests/test_kickoff.py`、`sia/tests/test_pstack_default_line.py`；决定记在 `docs/adr/1005-pstack-in-default-line.md`。
- 没有：别的 Line、Line 包、Station 库没有带这些做法（ADR-1005 写明只动默认 Line 的两站；同一份测试钉着 `sia/stations/` 下的文件不提 pstack）。
- 已有（内核，2026-12-12 决定方回填，内核 seed-launch-46）：每个 Claude Code 实例都加载 pstack 0.15.51——Kernel 自己留一份只读的，启动时核对版本和校验和，从 seed-launch-45 起在用（B7.2）。
- 没有（同上）：Codex 和 OpenCode 的实例不加载 pstack。
- 已有 (Kernel, 2026-12-14, Order #883, Kernel record excerpts given by the decision-maker; this repository cannot confirm them): the approving Agent's kickoff starts with the pstack `worker.md` line, and in round k-0033 (Kernel seed-launch-75-0f342572) its first tool call read that file; the picking Run's rules carry a pstack practice (`docs/agents/picking-work.md` 第 10 条, #754). Both halves are recorded, so B7.3 is met（B7.3）; the approving Agent has approved 2 Orders by itself, both built and switched on, and most Orders are still handed to a person (2026-12-13 决定方回填).

### 5. 每个项目自己的 Line，一条命令接入

- 已有（仓库里的记载，没法在仓库里证实）：`README.md` 和 `docs/build-your-own-line.md` 写了 `sia project onboard`（一条命令接上一个项目）和 `sia project line <项目名> <Line>`（项目在自己的登记里写走哪一条 Line）。
- 已有：编排一侧按 `project` 键给外部项目生成对象说明（`docs/target.md`、`sia/targets/project.json`）。
- 已有（内核，2026-12-12 决定方回填，内核 seed-launch-46）：`sia project line` 和 `sia project onboard` 在 Kernel 里已有并有测试：每个登记的项目有一栏可选的 line，改它只动这一个项目（B8.1）；项目的 Run 走登记里写的那条 Line（B8.2）；`sia project onboard` 登记项目、核对仓库是私有的、设好队列和 Line（B8.3）。这两条命令和项目登记都在内核，仓库里没有它们的代码。
- 已有（内核，2026-12-25，清单里 B8.3 的“现在”抄进的记录，仓库里证实不了）：在一台刚装好 SIA 的 Linux 电脑上、一个新的 home 里，一条命令接入了一个新项目，11 秒后下了它的第一张 Order，两分半钟后合并，由真实模型做成（B8.3）。
- 已有（内核，2026-12-14，清单里 Order #901 抄进的记录摘录，仓库里证实不了）：项目 console 的 Line 设成了 `web`（`sia project line console web`），Run a-0602（console#86）走了 Line `web` 并做成（B8.2）。另一个已登记的项目 harmony 还用默认 Line。

### 6. 控制台成为入口

- 已有：SIA 自己的页面走 `sia open`，显示 SIA console（另一个仓库的程序，决定记在 `docs/adr/README.md` 的 ADR-0044）。
- 已有（仓库里的记载）：`docs/build-your-own-line.md` 写了一个只读控制台，在控制台仓库里，不在这份仓库也不在 Kernel 里。
- 已有（控制台项目，2026-12-12 决定方回填，内核 seed-launch-46）：控制台项目已交付一块面板（2026-12-11 合并），能下 Order（在列出的仓库里提单，只提不批准）、回答问题、停下和恢复（对每个 Run 恢复或放弃），后三样走的是 sia 命令行（B9.1 到 B9.3）。控制台项目不在这份仓库里。
- 没有（同上）：这几样都只用假的 sia 测过，还没有人真实用过；还没有真实通过控制台下过一张 Order。`README.md` 记的这几件事现在走命令行（`order add`、`answer`、`stop`、`resume`）。

### 7. 方便其他人安装和使用

- 已有（仓库里的记载，没法在仓库里证实）：`README.md` 和 `README.zh-CN.md` 写了只照 README 就能装上的办法（`install.sh` 装在 `~/.local/share/sia`，不需要账号和模型）；`sia demo` 不需要模型和账号就能跑完一个小改动；`sia start` 一条命令接上自己的项目；`docs/operator-guide.md` 写了日常使用和升级，`install.sh` 的注释写升级用同一份脚本再跑一次、不碰已有的 home。
- 没有：仓库里没有别人只照 README 装上、看到它做并检查一个小改动的记录（B10.1）。
- 已有：新 home 里 SIA 自己那一部分的副本和取它的版本 356 比过了（2026-12-30），结果记在 B10.2。
- 没有：SIA 的 Agent 读的页面还不都能在别的 home 里用：`docs/agents/issue-tracker.md` 写了要操作的仓库 `William2333ZZ/sia`，`docs/agents/decision-policy.md` 规则 O 引用了人的原话，`docs/agents/lessons.md` 把这份 home 的 Order 当作规矩的由来（B10.3）。
- 没有：SIA 写给人的文字还不都是英文：`sia/targets/sia.json` 里 SIA 自己的变更说明标题、模板和提示是中文，`sia/change_note.py` 的标题和提示是中文，`sia/workflow.py` 的收尾文字也还有中文（B10.4）。
- 没有：不是主人的人用一条例行步骤更新 SIA 并保住 Order、项目和设置的记录（B10.5）；也不是主人的人只照 README 装上、接上自己的项目、下 Order 并拿到检查过的改动的端到端记录（B10.6）。

### SIA 自己选下一件事（不单独对应某一项优先）

- 已有：`docs/goal.md` 和 `docs/agents/picking-work.md`；`judge` 核对 `serves`、goal 原文和 `out_of_scope`；`sia bootstrap-check` 自动查仓库内能证实的验收条件。
- 已有（内核，2026-12-10 回填）：内核的选活 Run 已换上并打开（不自动批准）；正式运行里第 164 次 Run 是内核自己起的选活 Run。
- 已有（2026-12-10）：第一条由选活提出并做成的链（#402）：第 172 次 Run 交出 1 张草稿（serves: B2.9）并过 `judge`，决定方批准，第 174 次 Run 做成并换上第 133 版，B2.9 由不满足变为满足。批准由决定方做，选活没有开自动批准。
- 没有：自动批准；选活提出并做成的真实案例目前只有三件（#402、#415、#420），第 164 次 Run 没交草稿。

### SIA 自己改内核（不单独对应某一项优先）

- 已有：ADR 写了方向（ADR-0004、ADR-0006、ADR-0007、ADR-0019）。
- 已有（内核，2026-12-13，第 529 次 Run 的记录）：#792 的 Kernel 改动由 Run 实现，批准后换上（seed-launch-62-a1a4b56f → kl-a-0529-65b52c69）（B4.1）。这是 Kernel 一侧的事实，依据是内核递给选活的记录，仓库里证实不了。
- 已有（内核，2026-12-14，清单里 Order #901 抄进的演练记录，仓库里证实不了）：隔离环境里的演练中，故意起不来的 Kernel（bad-dispatcher-bcbf0a78）被看护程序自动退回到 master-9d3cf9c4，没有人动手（B4.3）。
- 已有（内核，2026-12-26，清单里 B4.7 的“现在”抄进的记录，仓库里证实不了）：在一个专门为它做的 home 里，一次 Kernel 变更走完全程，再做一次故意出问题的，12 分钟后被看护程序自己退回，回到第一次换上的那个版本；剧本扮演智能体，GitHub 是替身（B4.7）。在主人的 home 上只发生过前一半，例如 Run 597。
- 没有：内核代码不在这份仓库里；还缺更严的检查的清单与对照（B4.2）。
